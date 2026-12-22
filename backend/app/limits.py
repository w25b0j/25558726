from fastapi import HTTPException
from sqlalchemy.orm import Session as DBSession
from . import models
from .config import settings

def check_project_limit(db: DBSession, user: models.User):
    limit = settings.PRO_PROJECT_LIMIT if user.plan == "pro" else settings.FREE_PROJECT_LIMIT
    count = db.query(models.Project).filter_by(owner_id=user.id).count()
    if count >= limit:
        raise HTTPException(402, f"{user.plan} plan limit reached ({limit} projects). Ask an admin to upgrade your plan.")
