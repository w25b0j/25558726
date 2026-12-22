import os
import re
import json
import shutil
import secrets
import datetime
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from sqlalchemy.orm import Session as DBSession
from app.database import get_db
from app import models, schemas, tunnel
from app.deps import get_current_user
from app.limits import check_project_limit
from app.zip_safe import safe_extract
from app.git_clone import safe_clone
from app import detect, docker_runner
from app.config import settings

router = APIRouter(prefix="/api/projects", tags=["projects"])
DATA_ROOT = os.getenv("LOFI_DATA_DIR", "/var/lofi/projects")
_PROJECT_LOCK = docker_runner.deployment_lock

def slugify(name: str, salt: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "app"
    return f"{base}-{salt}"

def parse_env(text: str) -> dict:
    out = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if re.match(r"^[A-Z_][A-Z0-9_]*$", k.strip()):
            out[k.strip()] = v.strip()
    return out

def safe_upload_filename(filename: str | None) -> str:
    name = os.path.basename((filename or "upload").replace("\\", "/"))
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name or "upload"

def project_dir(slug: str) -> str:
    return os.path.join(DATA_ROOT, slug)

def flatten_single_project_root(root: str) -> bool:
    """Flatten common ZIP exports that contain one enclosing project directory."""
    for metadata in ("__MACOSX",):
        candidate = os.path.join(root, metadata)
        if os.path.isdir(candidate) and not os.path.islink(candidate):
            shutil.rmtree(candidate, ignore_errors=True)
    for name in (".DS_Store",):
        candidate = os.path.join(root, name)
        if os.path.isfile(candidate) and not os.path.islink(candidate):
            os.remove(candidate)
    entries = os.listdir(root)
    directories = [name for name in entries if os.path.isdir(os.path.join(root, name))
                   and not os.path.islink(os.path.join(root, name))]
    harmless_files = {"README.md", "README", "LICENSE", "LICENSE.txt", "NOTICE"}
    other_files = [name for name in entries if name not in directories and name not in harmless_files]
    if len(directories) != 1 or other_files:
        return False
    inner = os.path.join(root, directories[0])
    children = os.listdir(inner)
    if any(os.path.exists(os.path.join(root, child)) for child in children):
        return False
    for child in children:
        os.replace(os.path.join(inner, child), os.path.join(root, child))
    os.rmdir(inner)
    return True

def url_for(project: models.Project) -> str | None:
    if project.status != "running" or not project.host_port:
        return None
    return tunnel.url(project.slug)  # None until Cloudflare has issued it

def out(project: models.Project) -> dict:
    d = schemas.ProjectOut.model_validate(project).model_dump()
    d["url"] = url_for(project)
    return d

@router.get("")
def list_projects(user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    with _PROJECT_LOCK:
        rows = db.query(models.Project).filter_by(owner_id=user.id).order_by(models.Project.id.desc()).all()
        for p in rows:
            if p.status == "building" and p.container_id:
                state = docker_runner.build_state(p.container_id)
                p.status = "crashed" if state == "dead" else state
                if p.status != "building":
                    dep = db.query(models.Deployment).filter_by(project_id=p.id, status="building").first()
                    if dep:
                        dep.status = "success" if state == "running" else "failed"
                        dep.finished_at = datetime.datetime.utcnow()
                        if state != "running":
                            dep.log = docker_runner.tail_logs(p.container_id, 40)[-2000:]
            if p.status == "running" and p.container_id and not docker_runner.is_running(p.container_id):
                p.status = "crashed"
        db.commit()
        return [out(p) for p in rows]

def _create_project(db, user, name, runtime, entrypoint, source_type, source_ref, env_text, auto_heal) -> models.Project:
    with _PROJECT_LOCK:
        check_project_limit(db, user)
        slug = slugify(name or "app", secrets.token_hex(3))
        p = models.Project(owner_id=user.id, name=name or slug, slug=slug, runtime=runtime,
                            entrypoint=entrypoint, source_type=source_type, source_ref=source_ref[:300],
                            env_vars=json.dumps(parse_env(env_text)), status="created", auto_heal=bool(auto_heal))
        db.add(p)
        db.commit()
        db.refresh(p)
        return p

@router.post("/deploy/paste")
def deploy_paste(body: schemas.DeployPaste, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    language = body.language.strip().lower()
    if language not in ("node", "python"):
        raise HTTPException(400, "language must be 'python' or 'node'")
    runtime = language
    entry = "index.js" if runtime == "node" else "main.py"
    p = _create_project(db, user, body.name, runtime, entry, "paste", "pasted code", body.env_text, body.auto_heal)
    d = project_dir(p.slug)
    try:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, entry), "w", encoding="utf-8") as code_file:
            code_file.write(body.code)
        deps = detect.prepare_node_project(d) if runtime == "node" else detect.prepare_python_project(d)
        return {"project": out(p), "detected_dependencies": deps}
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        db.delete(p)
        db.commit()
        raise

@router.post("/deploy/upload")
def deploy_upload(name: str = Form(""), env_text: str = Form(""), auto_heal: bool = Form(True),
                   file: UploadFile = File(...), user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    max_bytes = settings.UPLOAD_MAX_MB * 1024 * 1024
    if file.size and file.size > max_bytes:
        raise HTTPException(400, f"File exceeds {settings.UPLOAD_MAX_MB} MB limit")
    fname = safe_upload_filename(file.filename)
    suffix = os.path.splitext(fname)[1].lower()
    if len(suffix) > 16:
        suffix = ""
    tmp_slug = secrets.token_hex(4)
    d = project_dir(tmp_slug)
    os.makedirs(d, exist_ok=True)
    p = None
    try:
        raw = file.file.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise HTTPException(400, f"File exceeds {settings.UPLOAD_MAX_MB} MB limit")

        saved = os.path.join(d, f"upload{suffix}")
        with open(saved, "wb") as target:
            target.write(raw)

        is_zip = suffix == ".zip"
        if is_zip:
            safe_extract(saved, d)
            os.remove(saved)
            flatten_single_project_root(d)

        runtime = detect.detect_runtime(d)
        try:
            entry = detect.find_entrypoint(d, runtime)
        except FileNotFoundError as e:
            raise HTTPException(400, str(e))

        project_name = name or os.path.splitext(fname)[0]
        p = _create_project(db, user, project_name, runtime, entry,
                            "zip" if is_zip else "upload", fname, env_text, auto_heal)
        shutil.move(d, project_dir(p.slug))
        deps = detect.prepare_node_project(project_dir(p.slug)) if runtime == "node" else detect.prepare_python_project(project_dir(p.slug))
        return {"project": out(p), "detected_dependencies": deps}
    except Exception:
        if p is not None:
            db.delete(p)
            db.commit()
            shutil.rmtree(project_dir(p.slug), ignore_errors=True)
        raise
    finally:
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)

@router.post("/deploy/git")
def deploy_git(body: schemas.DeployGit, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    tmp_slug = secrets.token_hex(4)
    d = project_dir(tmp_slug)
    safe_clone(body.repo_url, d)
    runtime = detect.detect_runtime(d)
    try:
        entry = detect.find_entrypoint(d, runtime)
    except FileNotFoundError as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, str(e))
    name = body.name or body.repo_url.rstrip("/").split("/")[-1].replace(".git", "")
    p = None
    try:
        p = _create_project(db, user, name, runtime, entry, "git", body.repo_url, body.env_text, body.auto_heal)
        shutil.move(d, project_dir(p.slug))
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        if p is not None:
            db.delete(p)
            db.commit()
            shutil.rmtree(project_dir(p.slug), ignore_errors=True)
        raise
    deps = detect.prepare_node_project(project_dir(p.slug)) if runtime == "node" else detect.prepare_python_project(project_dir(p.slug))
    return {"project": out(p), "detected_dependencies": deps}

def _get_owned(db, user, project_id) -> models.Project:
    p = db.query(models.Project).filter_by(id=project_id).first()
    if not p or (p.owner_id != user.id and not user.is_admin):
        raise HTTPException(404, "Project not found")
    return p

@router.post("/{project_id}/start")
def start_project(project_id: int, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    with _PROJECT_LOCK:
        p = _get_owned(db, user, project_id)
        if p.status == "building":
            raise HTTPException(409, "A deployment is already in progress")
        if p.status == "running" and p.container_id and docker_runner.is_running(p.container_id):
            raise HTTPException(400, "Already running")
        p.status = "building"
        dep = models.Deployment(project_id=p.id, status="building")
        db.add(dep)
        db.commit()
        try:
            env = json.loads(p.env_vars) if p.env_vars else {}
            if p.container_id:
                docker_runner.remove_container(p.container_id)
                p.container_id = None
                p.host_port = None
                db.commit()
            if p.runtime == "node":
                detect.prepare_node_project(project_dir(p.slug))
            else:
                detect.prepare_python_project(project_dir(p.slug))
            cid, port = docker_runner.run_container(project_dir(p.slug), p.runtime, p.entrypoint, p.slug, env)
            p.restart_count = 0
            p.container_id, p.host_port, p.status, p.started_at = cid, port, "building", datetime.datetime.utcnow()
        except Exception as e:
            p.status = "failed"
            dep.status, dep.log, dep.finished_at = "failed", str(e)[:2000], datetime.datetime.utcnow()
            db.commit()
            raise HTTPException(500, f"Deploy failed: {e}")
        db.commit()
        return out(p)

@router.post("/{project_id}/stop")
def stop_project(project_id: int, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    with _PROJECT_LOCK:
        p = _get_owned(db, user, project_id)
        if p.container_id:
            docker_runner.stop_container(p.container_id)
        p.status = "stopped"
        db.commit()
        return out(p)

@router.post("/{project_id}/restart")
def restart_project(project_id: int, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    with _PROJECT_LOCK:
        p = _get_owned(db, user, project_id)
        if p.container_id:
            docker_runner.remove_container(p.container_id)
            p.container_id = None
            p.host_port = None
        p.restart_count += 1
        p.status = "stopped"
        db.commit()
        return start_project(project_id, user, db)

@router.delete("/{project_id}")
def delete_project(project_id: int, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    with _PROJECT_LOCK:
        p = _get_owned(db, user, project_id)
        if p.container_id:
            docker_runner.remove_container(p.container_id)
        shutil.rmtree(project_dir(p.slug), ignore_errors=True)
        docker_runner.purge(p.slug)
        db.delete(p)
        db.commit()
        return {"ok": True}

@router.get("/{project_id}/logs")
def get_logs(project_id: int, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    p = _get_owned(db, user, project_id)
    if not p.container_id:
        return {"log": "(not deployed yet)"}
    return {"log": docker_runner.tail_logs(p.container_id)}

@router.get("/{project_id}/stats")
def get_stats(project_id: int, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    p = _get_owned(db, user, project_id)
    if not p.container_id or p.status != "running":
        return {"cpu_percent": 0, "mem_mb": 0}
    return docker_runner.stats(p.container_id)

@router.post("/{project_id}/stdin")
def send_project_stdin(project_id: int, body: schemas.StdinInput,
                       user: models.User = Depends(get_current_user),
                       db: DBSession = Depends(get_db)):
    """Forward text to the project's main process stdin, not to a host shell."""
    p = _get_owned(db, user, project_id)
    if not p.container_id:
        raise HTTPException(409, "Project has not been started")
    docker_runner.send_stdin(p.container_id, body.text)
    return {"ok": True}

ALLOWED_CMDS = {"status", "restart", "stop", "packages"}

@router.post("/{project_id}/console")
def console(project_id: int, body: schemas.ConsoleCmd, user: models.User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """A fixed, safe command set — never a raw host shell."""
    p = _get_owned(db, user, project_id)
    cmd = body.cmd.strip().split()[0].lower() if body.cmd.strip() else ""
    if cmd == "status":
        return {"output": f"{p.name} · {p.status} · restarts: {p.restart_count}"}
    if cmd == "packages":
        deps = detect.dependencies(project_dir(p.slug), p.runtime)
        return {"output": "\n".join(deps) or "(no external packages)"}
    if cmd == "restart":
        restart_project(project_id, user, db)
        return {"output": "restarting…"}
    if cmd == "stop":
        stop_project(project_id, user, db)
        return {"output": "stopped."}
    if cmd in ("help", ""):
        return {"output": "available: status, packages, restart, stop"}
    raise HTTPException(400, f"unknown command: {cmd} (not a host shell — only {sorted(ALLOWED_CMDS)} are exposed)")
