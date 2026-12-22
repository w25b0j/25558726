"""Docker-free runner for Railway / Replit: each project is a child process.
NOTE: no isolation. Hosted code runs as the same user as the panel."""
import os, shutil, signal, subprocess, sys, time
from collections import deque
import psutil
from fastapi import HTTPException

BASE = os.getenv("LOFI_BASE", "/data")
# Installed packages are rebuildable, so they stay on the container disk, not the volume.
VENVS = os.getenv("LOFI_VENVS", "/tmp/lofi-venvs")
_procs, _ps = {}, {}

def _log(cid):
    return os.path.join(BASE, "logs", cid + ".log")

def ping():
    return True

def run_container(project_dir, runtime, entrypoint, slug, env_vars):
    from . import docker_runner as d
    entry = d._safe_entrypoint(project_dir, entrypoint)
    port = d.find_free_port({p for _, p in _procs.values()})
    cid = "proc-" + slug
    remove_container(cid)
    cmd = [part.replace("/app", project_dir) for part in d._run_cmd(runtime, entry)]
    home = os.path.join(BASE, "homes", slug)
    os.makedirs(home, exist_ok=True)
    os.makedirs(os.path.dirname(_log(cid)), exist_ok=True)
    # clean environment: the panel's secrets are not handed to hosted code
    env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", **(env_vars or {}),
           "PORT": str(port), "HOME": home, "LOFI_VENV": os.path.join(VENVS, slug),
           "PYTHONUNBUFFERED": "1"}
    with open(_log(cid), "wb") as out:
        p = subprocess.Popen(cmd, cwd=project_dir, env=env, stdin=subprocess.PIPE,
                             stdout=out, stderr=out, start_new_session=True,
                             preexec_fn=lambda: os.nice(10))  # panel stays responsive
    _procs[cid] = (p, port)
    return cid, port

def is_running(cid):
    return cid in _procs and _procs[cid][0].poll() is None

def stop_container(cid):
    if cid not in _procs:
        return
    p = _procs[cid][0]
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            break
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

def remove_container(cid):
    stop_container(cid)
    _procs.pop(cid, None)

def purge(slug):
    """Delete everything a removed project left outside its source folder."""
    for path in (os.path.join(BASE, "homes", slug), os.path.join(VENVS, slug)):
        shutil.rmtree(path, ignore_errors=True)
    try:
        os.remove(_log("proc-" + slug))
    except FileNotFoundError:
        pass

def start_container(cid):
    raise HTTPException(404, "Process is gone, press Restart")

def tail_logs(cid, lines=200):
    try:
        with open(_log(cid), errors="ignore") as f:
            return "".join(deque(f, maxlen=lines))
    except OSError:
        return "(no logs yet)"

def build_state(cid):
    if not is_running(cid):
        code = _procs[cid][0].poll() if cid in _procs else None
        return "failed" if code in (41, 42) else "dead"
    return "running" if "[lofi] starting app" in tail_logs(cid, 2000) else "building"

def stream_logs(cid, stop_event=None):
    with open(_log(cid), errors="ignore") as f:
        f.seek(0, 2)
        while not (stop_event and stop_event.is_set()):
            chunk = f.read(8192)
            if chunk:
                yield chunk
            elif not is_running(cid):
                return
            else:
                time.sleep(0.5)

def send_stdin(cid, text):
    if not is_running(cid):
        raise HTTPException(409, "Project is not running")
    pipe = _procs[cid][0].stdin
    pipe.write((text + "\n").encode())
    pipe.flush()

def stats(cid):
    cpu = mem = 0.0
    if is_running(cid):
        try:
            root = psutil.Process(_procs[cid][0].pid)
            for proc in [root, *root.children(recursive=True)]:
                proc = _ps.setdefault(proc.pid, proc)
                cpu += proc.cpu_percent()
                mem += proc.memory_info().rss / 1048576
        except psutil.Error:
            pass
    return {"cpu_percent": round(cpu, 1), "mem_mb": round(mem, 1)}
