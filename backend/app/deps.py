import datetime
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session as DBSession
from .database import get_db
from . import models
from .security import hash_token

def get_current_user(request: Request, db: DBSession = Depends(get_db)) -> models.User:
    raw = request.cookies.get("lofi_session")
    if not raw:
        raise HTTPException(401, "Not signed in")
    sess = db.query(models.Session).filter_by(token_hash=hash_token(raw), revoked=False).first()
    if not sess or sess.expires_at < datetime.datetime.utcnow():
        raise HTTPException(401, "Session expired — sign in again")
    user = db.query(models.User).get(sess.user_id)
    if not user or user.is_suspended:
        raise HTTPException(403, "Account suspended")
    return user

def require_admin(user: models.User = Depends(get_current_user)) -> models.User:
    if not user.is_admin:
        raise HTTPException(403, "Admin only")
    return user
