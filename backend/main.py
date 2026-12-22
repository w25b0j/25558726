import asyncio
import json
import logging
import os
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.database import Base, engine, SessionLocal, migrate
from app import models, docker_runner, tunnel
from app.config import settings
from api import auth, projects, admin, ws, proxy

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("lofi")

Base.metadata.create_all(bind=engine)
migrate()

app = FastAPI(title="lofi", docs_url="/api/docs" if settings.ENV != "production" else None)

app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(admin.router)
app.include_router(ws.router)
app.include_router(proxy.router)  # keep last — catch-all path

@app.get("/api/health")
def health():
    return {"ok": True}

AUTO_HEAL_INTERVAL = 20  # seconds
AUTO_HEAL_MAX_ATTEMPTS = 5

def auto_heal_once():
    """One synchronous reconciliation pass; run it in a worker thread, never on the event loop."""
    db = SessionLocal()
    try:
        with docker_runner.deployment_lock:
            # Include stale "building" and retryable "crashed" rows. A backend restart
            # or temporary Docker-proxy outage must not strand a project permanently.
            candidates = db.query(models.Project).filter(
                models.Project.status.in_(["running", "building", "crashed"])
            ).all()
            for p in candidates:
                if p.status == "building" and p.container_id:
                    state = docker_runner.build_state(p.container_id)
                    if state != "dead":
                        p.status = state
                        continue
                if p.container_id and docker_runner.is_running(p.container_id):
                    if p.status != "running":
                        p.status = "running"
                    continue
                if not p.auto_heal:
                    if p.status != "crashed":
                        p.status = "crashed"
                    continue
                if p.restart_count >= AUTO_HEAL_MAX_ATTEMPTS:
                    p.status = "crashed"
                    log.error("auto-heal: stopping retries for %s after %s attempts", p.slug, p.restart_count)
                    continue
                p.restart_count += 1
                log.info("auto-heal: recovering %s (attempt %s/%s)", p.slug, p.restart_count, AUTO_HEAL_MAX_ATTEMPTS)
                try:
                    if p.container_id:
                        docker_runner.remove_container(p.container_id)
                    p.container_id = None
                    p.host_port = None
                    p.status = "building"
                    db.commit()
                    env = json.loads(p.env_vars) if p.env_vars else {}
                    data_root = os.getenv("LOFI_DATA_DIR", "/var/lofi/projects")
                    project_path = f"{data_root}/{p.slug}"
                    from app import detect
                    if p.runtime == "node":
                        detect.prepare_node_project(project_path)
                    else:
                        detect.prepare_python_project(project_path)
                    cid, port = docker_runner.run_container(
                        project_path, p.runtime, p.entrypoint, p.slug, env
                    )
                    p.container_id, p.host_port = cid, port
                    p.status = "building"
                except Exception as exc:
                    log.exception("auto-heal failed for %s: %s", p.slug, exc)
                    p.status = "crashed"
                db.commit()
    finally:
        db.close()

async def auto_heal_loop():
    while True:
        await asyncio.sleep(AUTO_HEAL_INTERVAL)
        try:
            # Docker SDK calls can block during daemon/proxy restarts; keep them off the
            # event loop so login, health checks, and the dashboard remain responsive.
            await asyncio.to_thread(auto_heal_once)
        except Exception as exc:
            log.exception("auto-heal loop iteration failed: %s", exc)

def tunnel_once():
    db = SessionLocal()
    try:
        rows = db.query(models.Project).filter_by(status="running").all()
        tunnel.sync({p.slug: p.host_port for p in rows if p.host_port})
    finally:
        db.close()

async def tunnel_loop():
    while True:
        try:
            await asyncio.to_thread(tunnel_once)
        except Exception as exc:
            log.exception("tunnel sync failed: %s", exc)
        await asyncio.sleep(3)

async def docker_startup_check():
    # Do not block ASGI startup while Docker is still starting after a VPS reboot.
    available = await asyncio.to_thread(docker_runner.ping)
    if not available:
        log.error(f"docker-socket-proxy not reachable at {settings.DOCKER_HOST} — "
                  "dashboard/login can still run; deploys will retry when the proxy is available. "
                  "Check: docker ps | grep docker-proxy and systemctl status docker")
    else:
        docker_runner.ensure_network()

@app.on_event("startup")
async def on_startup():
    asyncio.create_task(docker_startup_check())
    asyncio.create_task(auto_heal_loop())
    asyncio.create_task(tunnel_loop())

@app.middleware("http")
async def no_stale_dashboard(request, call_next):
    response = await call_next(request)
    if request.url.path in ("/", "/index.html"):
        response.headers["Cache-Control"] = "no-cache"
    return response

# serve the static frontend last so /api, /ws and /app routes above take priority
_frontend_dir = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.isdir(_frontend_dir):
    app.mount("/", StaticFiles(directory=_frontend_dir, html=True), name="frontend")
