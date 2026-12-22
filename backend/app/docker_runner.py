import socket
import logging
import os
import re
import threading
import docker
from docker.errors import NotFound, APIError
from fastapi import HTTPException
from .config import settings

log = logging.getLogger("lofi.docker")

# SECURITY: the backend process never holds /var/run/docker.sock itself (the "lofi" system
# user is not in the docker group). The proxy's network API is disabled; the installer owns
# network creation and project containers use one fixed network. The Docker container API
# remains privileged and is a residual risk documented in REPORT.md.
# Local Docker API traffic must never be sent through an HTTP_PROXY configured on the VPS.
_no_proxy = {part.strip() for part in os.environ.get("NO_PROXY", "").split(",") if part.strip()}
_no_proxy.update({"127.0.0.1", "localhost"})
os.environ["NO_PROXY"] = ",".join(sorted(_no_proxy))
os.environ["no_proxy"] = os.environ["NO_PROXY"]

class LazyDockerClient:
    """Negotiate the daemon API on first use, not at module import/startup.

    This lets FastAPI remain available while Docker/dockerd/docker-proxy is still starting.
    If negotiation fails, no client is cached and the next operation retries.
    """
    def __init__(self):
        self._client = None
        self._lock = threading.Lock()

    def _get(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    instance = docker.DockerClient(
                        base_url=settings.DOCKER_HOST, version="auto", timeout=60
                    )
                    instance.api.trust_env = False
                    self._client = instance
        return self._client

    @property
    def api(self):
        return self._get().api

    @property
    def containers(self):
        return self._get().containers

    def ping(self):
        return self._get().ping()

client = LazyDockerClient()
deployment_lock = threading.RLock()

# Namespaced by this installation's id (install.sh builds images with this same tag) so that a
# second, independent lofi install on the same host — or this install's own uninstaller — can
# never touch another installation's runtime images.
BASE_IMAGE = {
    "python": f"lofi-python-base-{settings.INSTALL_ID}:latest",
    "node": f"lofi-node-base-{settings.INSTALL_ID}:latest",
}
CONTAINER_PORT = 8080  # every app listens on this inside the container; PORT env tells it to

def ensure_network() -> str:
    """Return the installer-created network name without granting network API access."""
    return settings.DOCKER_NETWORK

def ping() -> bool:
    """Used at backend startup and by validate-config.sh to fail with a clear message if the
    docker-socket-proxy isn't reachable, instead of a confusing error on the first deploy."""
    try:
        return bool(client.ping())
    except Exception as e:
        log.error(f"docker proxy unreachable at {settings.DOCKER_HOST}: {e}")
        return False

def find_free_port(excluded: set[int] | None = None) -> int:
    excluded = excluded or set()
    for p in range(settings.PORT_RANGE_START, settings.PORT_RANGE_END + 1):
        if p in excluded:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
            except OSError:
                continue
            else:
                return p
    raise HTTPException(500, "No free ports left in PORT_RANGE")

def app_cpus() -> str | None:
    """Leave core 0 for the system whenever the VPS has more than one."""
    n = os.cpu_count() or 1
    return f"1-{n - 1}" if n > 1 else None

def _run_cmd(runtime: str, entrypoint: str) -> list:
    if runtime == "python":
        # Project containers run as the unprivileged lofi host UID so /app is writable.
        # Install Python packages into a writable ephemeral target, never system site-packages.
        return ["sh", "-c",
                'set -eu; mkdir -p "$HOME"; V="${LOFI_VENV:-/tmp/lofi-venv}"; '
                '[ -x $V/bin/python ] || python3 -m venv $V; '
                'D=$(dirname -- "$1"); R=""; [ -f requirements.txt ] && R="-r requirements.txt"; '
                '[ "$D" != . ] && [ -f "$D/requirements.txt" ] && R="$R -r $D/requirements.txt"; '
                'if [ -n "$R" ]; then '
                '$V/bin/python -m pip install --no-cache-dir --upgrade pip '
                '|| { echo "[lofi] ERROR: pip upgrade failed (see output above)"; exit 41; }; '
                '$V/bin/python -m pip install --no-cache-dir $R '
                '|| { echo "[lofi] ERROR: requirements install failed (see output above)"; exit 42; }; fi; '
                'export PATH="$V/bin:$PATH"; '
                'echo "[lofi] starting app"; exec $V/bin/python -- "$1"',
                "lofi-entrypoint", entrypoint]
    return ["sh", "-c",
            'set -eu; mkdir -p "$HOME" /tmp/lofi-npm-cache; '
            'if [ -f package.json ]; then '
            'if [ -f package-lock.json ] && [ ! -f .lofi-auto-deps.json ]; then npm ci --include=dev --prefix /app --no-audit --no-fund --cache /tmp/lofi-npm-cache; '
            'else npm install --include=dev --prefix /app --no-audit --no-fund --cache /tmp/lofi-npm-cache; fi; '
            'if node -e "const p=require(\'/app/package.json\');process.exit(p.scripts && p.scripts.start ? 0 : 1)"; then '
            'echo "[lofi] starting app"; exec npm --prefix /app run start; fi; fi; '
            'echo "[lofi] starting app"; exec node "$1"',
            "lofi-entrypoint", entrypoint]

def _safe_entrypoint(project_dir: str, entrypoint: str) -> str:
    if not isinstance(entrypoint, str) or not entrypoint or os.path.isabs(entrypoint):
        raise HTTPException(400, "Invalid project entrypoint")
    root = os.path.realpath(project_dir)
    target = os.path.realpath(os.path.join(root, entrypoint))
    if os.path.commonpath((root, target)) != root or not os.path.isfile(target):
        raise HTTPException(400, "Project entrypoint must be a file inside the project directory")
    return os.path.relpath(target, root)

def _is_port_conflict(error: APIError) -> bool:
    message = str(getattr(error, "explanation", "") or error).lower()
    return "port is already allocated" in message or "address already in use" in message

def run_container(project_dir: str, runtime: str, entrypoint: str, slug: str, env_vars: dict) -> tuple:
    image = BASE_IMAGE.get(runtime)
    if image is None:
        raise HTTPException(400, f"Unsupported runtime {runtime}")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug or ""):
        raise HTTPException(400, "Invalid project slug")
    entrypoint = _safe_entrypoint(project_dir, entrypoint)
    env = dict(env_vars or {})
    env["PORT"] = str(CONTAINER_PORT)
    with deployment_lock:
        attempted = set()
        while True:
            host_port = find_free_port(attempted)
            attempted.add(host_port)
            created_id = None
            try:
                # Use the low-level container API directly. docker-py's high-level
                # containers.run() first calls images.get(), which requires enabling the
                # Docker IMAGES API category (and that category also permits image pulls).
                # Runtime images are built locally by install.sh, so no image API permission
                # is needed at runtime.
                host_config = client.api.create_host_config(
                    binds={project_dir: {"bind": "/app", "mode": "rw"}},
                    port_bindings={f"{CONTAINER_PORT}/tcp": ("127.0.0.1", host_port)},
                    mem_limit=f"{settings.CONTAINER_MEM_MB}m",
                    nano_cpus=int(settings.CONTAINER_CPU_QUOTA * 1_000_000_000),
                    pids_limit=settings.CONTAINER_PIDS_LIMIT,
                    # keep the panel, tunnels and SSH responsive while apps are busy
                    cpu_shares=128,
                    cpuset_cpus=app_cpus(),
                    memswap_limit=f"{settings.CONTAINER_MEM_MB * 2}m",
                    oom_score_adj=800,
                    log_config={"type": "json-file", "config": {"max-size": "5m", "max-file": "2"}},
                    cap_drop=["ALL"],
                    security_opt=["no-new-privileges"],
                    network_mode=ensure_network(),
                )
                created = client.api.create_container(
                    image=image,
                    command=_run_cmd(runtime, entrypoint),
                    name=f"lofi-{slug}",
                    volumes=["/app"],
                    working_dir="/app",
                    environment={**env, "HOME": "/tmp/lofi-home", "TMPDIR": "/tmp"},
                    user=f"{os.getuid()}:{os.getgid()}",
                    # Keep stdin open so the dashboard's terminal input can be forwarded
                    # to interactive scripts (input(), readline(), Node readline, etc.).
                    stdin_open=True,
                    tty=False,
                    labels={"io.lofi.component": "project", "io.lofi.installation": settings.INSTALL_ID},
                    ports=[f"{CONTAINER_PORT}/tcp"],
                    host_config=host_config,
                )
                created_id = created["Id"]
                client.api.start(created_id)
                return created_id, host_port
            except APIError as error:
                if created_id:
                    try:
                        client.api.remove_container(created_id, force=True)
                    except Exception:
                        log.exception("Failed to remove a container after deployment error")
                if not _is_port_conflict(error):
                    raise

def stop_container(container_id: str):
    try:
        c = client.containers.get(container_id)
        c.stop(timeout=10)
    except NotFound:
        pass

def start_container(container_id: str):
    try:
        c = client.containers.get(container_id)
        c.start()
    except NotFound:
        raise HTTPException(404, "Container no longer exists — redeploy")

def remove_container(container_id: str):
    try:
        c = client.containers.get(container_id)
        c.stop(timeout=5)
        c.remove(force=True)
    except NotFound:
        pass

def is_running(container_id: str) -> bool:
    try:
        c = client.containers.get(container_id)
        c.reload()
        return c.status == "running"
    except Exception as exc:
        # Connection errors are not always wrapped as docker.errors.APIError by docker-py.
        # Returning False keeps the auto-heal loop alive during daemon/proxy outages.
        log.warning("container status check failed for %s: %s", container_id[:12], type(exc).__name__)
        return False

def build_state(container_id: str) -> str:
    """running = app launched; building = installing; failed = pip error; dead = exited."""
    try:
        c = client.containers.get(container_id)
        c.reload()
        if c.status != "running":
            return "failed" if c.attrs.get("State", {}).get("ExitCode") in (41, 42) else "dead"
        return "running" if b"[lofi] starting app" in c.logs(stdout=True, stderr=True) else "building"
    except NotFound:
        return "dead"
    except Exception as exc:
        log.warning("build state check failed: %s", type(exc).__name__)
        return "building"

def tail_logs(container_id: str, lines: int = 200) -> str:
    try:
        c = client.containers.get(container_id)
        return c.logs(tail=lines, stdout=True, stderr=True).decode("utf-8", "ignore")
    except NotFound:
        return "(container not found)"
    except Exception as exc:
        log.warning("container log read failed for %s: %s", container_id[:12], type(exc).__name__)
        return "(logs temporarily unavailable)"

def stream_logs(container_id: str, stop_event=None):
    """Yield log chunks; Docker API timeout bounds idle reads during WS disconnects."""
    c = client.containers.get(container_id)
    stream = c.logs(stream=True, follow=True, stdout=True, stderr=True, tail=0)
    try:
        for chunk in stream:
            if stop_event is not None and stop_event.is_set():
                break
            yield chunk.decode("utf-8", "ignore")
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            close()

def send_stdin(container_id: str, text: str) -> None:
    """Send text to the main process stdin; never executes a host-shell command."""
    if not isinstance(text, str) or not text:
        raise HTTPException(400, "Input cannot be empty")
    if len(text.encode("utf-8")) > 8192:
        raise HTTPException(413, "Input is too large (maximum 8 KB)")
    try:
        container = client.containers.get(container_id)
        container.reload()
        if container.status != "running":
            raise HTTPException(409, "Project is not running")
        # Docker's attach endpoint is part of the already-enabled CONTAINERS API.
        # stdin_open=True is set when the project container is created.
        attached = client.api.attach_socket(
            container_id,
            params={"stdin": 1, "stream": 1, "stdout": 0, "stderr": 0},
        )
        raw_socket = getattr(attached, "_sock", None)
        if raw_socket is None:
            raw_socket = getattr(getattr(attached, "_response", None), "raw", None)
            raw_socket = getattr(getattr(raw_socket, "_fp", None), "fp", None)
            raw_socket = getattr(getattr(raw_socket, "raw", None), "_sock", None)
        if raw_socket is None:
            close = getattr(attached, "close", None)
            if callable(close):
                close()
            raise HTTPException(502, "Docker stdin channel is unavailable")
        try:
            raw_socket.sendall((text + "\n").encode("utf-8"))
        finally:
            close = getattr(attached, "close", None)
            if callable(close):
                close()
    except NotFound:
        raise HTTPException(404, "Project container was not found")
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("stdin send failed for %s: %s", container_id[:12], type(exc).__name__)
        raise HTTPException(502, "Could not send input to the running process")

def stats(container_id: str) -> dict:
    """Real CPU%/memory from the Docker stats API (single sample, non-streaming)."""
    try:
        c = client.containers.get(container_id)
        s = c.stats(stream=False)
        cpu_delta = s["cpu_stats"]["cpu_usage"]["total_usage"] - s["precpu_stats"]["cpu_usage"]["total_usage"]
        sys_delta = s["cpu_stats"].get("system_cpu_usage", 0) - s["precpu_stats"].get("system_cpu_usage", 0)
        n_cpus = s["cpu_stats"].get("online_cpus") or len(s["cpu_stats"]["cpu_usage"].get("percpu_usage", [1]))
        cpu_pct = (cpu_delta / sys_delta) * n_cpus * 100 if sys_delta > 0 else 0.0
        mem_mb = s["memory_stats"].get("usage", 0) / (1024 * 1024)
        return {"cpu_percent": round(cpu_pct, 1), "mem_mb": round(mem_mb, 1)}
    except Exception as exc:
        log.warning("container stats unavailable for %s: %s", container_id[:12], type(exc).__name__)
        return {"cpu_percent": 0.0, "mem_mb": 0.0}

def health_check(host_port: int, timeout: float = 4.0) -> bool:
    """HTTP apps: a real GET must succeed. Non-HTTP apps (bots etc.) just need the process alive —
    callers fall back to is_running() when this returns False and the project has no web server."""
    try:
        import urllib.request
        urllib.request.urlopen(f"http://127.0.0.1:{host_port}/", timeout=timeout)
        return True
    except Exception:
        return False

def purge(slug):
    """Docker containers keep nothing outside the project folder."""

if os.getenv("RUNNER") == "process":  # Railway / Replit: no Docker available
    from .process_runner import (ping, run_container, is_running, stop_container, remove_container,
                                 start_container, tail_logs, build_state, stream_logs, send_stdin, stats, purge)
