"""One Cloudflare quick tunnel per running project.
The URL lives as long as the project runs. cloudflared is detached and its pid saved,
so a backend restart (KillMode=process) keeps the same URL."""
import json, logging, os, re, shutil, signal, subprocess, threading

log = logging.getLogger("lofi.tunnel")
DIR = os.getenv("LOFI_TUNNEL_DIR", "/var/lofi/tunnels")
URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
_lock = threading.Lock()
_children = {}

def _path(slug, ext):
    return os.path.join(DIR, f"{slug}.{ext}")

def _read(slug):
    try:
        with open(_path(slug, "json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None

def _alive(info):
    child = _children.get(info["pid"])
    if child is not None and child.poll() is not None:
        return False
    try:
        with open(f"/proc/{info['pid']}/cmdline", "rb") as f:
            cmd = f.read().split(b"\0")
    except OSError:
        return False
    return f"http://127.0.0.1:{info['port']}".encode() in cmd

def url(slug):
    info = _read(slug)
    if not info or not _alive(info):
        return None
    try:
        with open(_path(slug, "log"), errors="ignore") as f:
            found = URL_RE.search(f.read(65536))
    except OSError:
        return None
    return found.group(0) if found else None

def stop(slug):
    info = _read(slug)
    if info and _alive(info):
        try:
            os.kill(info["pid"], signal.SIGTERM)
        except OSError:
            pass
    if info and info["pid"] in _children:
        try:
            _children.pop(info["pid"]).wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    for ext in ("json", "log"):
        try:
            os.remove(_path(slug, ext))
        except OSError:
            pass

def start(slug, port):
    binary = shutil.which("cloudflared")
    if not binary:
        log.error("cloudflared is not installed")
        return
    os.makedirs(DIR, exist_ok=True)
    with open(_path(slug, "log"), "wb") as out:
        p = subprocess.Popen(
            [binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
            stdout=out, stderr=out, start_new_session=True,
            env={**os.environ, "HOME": DIR})
    _children[p.pid] = p
    with open(_path(slug, "json"), "w") as f:
        json.dump({"pid": p.pid, "port": port}, f)

def sync(wanted):
    """wanted = {slug: host_port} of running projects."""
    with _lock:
        os.makedirs(DIR, exist_ok=True)
        known = {n[:-5] for n in os.listdir(DIR) if n.endswith(".json")}
        for slug in known - set(wanted):
            stop(slug)
        for slug, port in wanted.items():
            info = _read(slug)
            if info and info["port"] == port and _alive(info):
                continue
            stop(slug)
            start(slug, port)
            return  # one new tunnel per pass: Cloudflare rate-limits bursts
