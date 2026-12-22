import os
import shutil
import psutil
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session as DBSession
from app.database import get_db
from app import models, schemas, docker_runner
from app.deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])

@router.get("/users")
def list_users(admin: models.User = Depends(require_admin), db: DBSession = Depends(get_db)):
    users = db.query(models.User).order_by(models.User.id).all()
    out = []
    for u in users:
        out.append({**schemas.UserOut.model_validate(u).model_dump(),
                     "project_count": db.query(models.Project).filter_by(owner_id=u.id).count()})
    return out

@router.post("/users/{user_id}/suspend")
def suspend(user_id: int, admin: models.User = Depends(require_admin), db: DBSession = Depends(get_db)):
    u = db.query(models.User).get(user_id)
    if not u:
        raise HTTPException(404, "No such user")
    if u.id == admin.id:
        raise HTTPException(400, "Cannot suspend yourself")
    u.is_suspended = not u.is_suspended
    db.commit()
    return {"ok": True, "is_suspended": u.is_suspended}

@router.post("/users/{user_id}/plan")
def set_plan(user_id: int, body: schemas.AdminSetPlan, admin: models.User = Depends(require_admin), db: DBSession = Depends(get_db)):
    if body.plan not in ("free", "pro"):
        raise HTTPException(400, "plan must be 'free' or 'pro'")
    u = db.query(models.User).get(user_id)
    if not u:
        raise HTTPException(404, "No such user")
    u.plan = body.plan
    db.commit()
    return {"ok": True, "plan": u.plan}

@router.get("/projects")
def list_all_projects(admin: models.User = Depends(require_admin), db: DBSession = Depends(get_db)):
    rows = db.query(models.Project).order_by(models.Project.id.desc()).all()
    return [{"id": p.id, "name": p.name, "slug": p.slug, "status": p.status,
             "owner_email": p.owner.email if p.owner else None, "runtime": p.runtime} for p in rows]

@router.delete("/projects/{project_id}")
def admin_delete_project(project_id: int, admin: models.User = Depends(require_admin), db: DBSession = Depends(get_db)):
    with docker_runner.deployment_lock:
        p = db.query(models.Project).get(project_id)
        if not p:
            raise HTTPException(404, "No such project")
        if p.container_id:
            docker_runner.remove_container(p.container_id)
        data_root = os.getenv("LOFI_DATA_DIR", "/var/lofi/projects")
        shutil.rmtree(os.path.join(data_root, p.slug), ignore_errors=True)
        db.delete(p)
        db.commit()
        return {"ok": True}

@router.get("/server-stats")
def server_stats(admin: models.User = Depends(require_admin), db: DBSession = Depends(get_db)):
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.3),
        "mem_percent": psutil.virtual_memory().percent,
        "disk_percent": psutil.disk_usage("/").percent,
        "total_users": db.query(models.User).count(),
        "total_projects": db.query(models.Project).count(),
        "running_projects": db.query(models.Project).filter_by(status="running").count(),
    }
