import datetime
import re
from threading import Lock
from fastapi import APIRouter, Depends, Request, Response, HTTPException
from sqlalchemy.orm import Session as DBSession
from app.database import get_db
from app import models, schemas
from app.security import rate_limit, client_ip, new_session_token, hash_token, hash_password, verify_password
from app.config import settings
from app.deps import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])

_signup_lock = Lock()

def _start_session(db, response, user):
    raw = new_session_token()
    db.add(models.Session(
        token_hash=hash_token(raw), user_id=user.id,
        expires_at=datetime.datetime.utcnow() + datetime.timedelta(hours=settings.SESSION_TTL_HOURS)))
    db.commit()
    response.set_cookie("lofi_session", raw, httponly=True, secure=settings.ENV == "production",
                        samesite="lax", max_age=settings.SESSION_TTL_HOURS * 3600)
    return {"ok": True, "user": schemas.UserOut.model_validate(user)}

def _account_count(db):
    return db.query(models.User).filter(models.User.password_hash.isnot(None)).count()

@router.get("/status")
def status(db: DBSession = Depends(get_db)):
    return {"signup_open": _account_count(db) < settings.MAX_USERS, "max_users": settings.MAX_USERS}

@router.post("/signup")
def signup(body: schemas.Credentials, request: Request, response: Response, db: DBSession = Depends(get_db)):
    rate_limit(f"signup:{client_ip(request)}", max_hits=10, window_seconds=300)
    name = body.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", name):
        raise HTTPException(400, "Username: 3-32 letters, numbers, _ . -")
    with _signup_lock:
        count = _account_count(db)
        if count >= settings.MAX_USERS:
            raise HTTPException(403, f"Signup closed: only {settings.MAX_USERS} users allowed")
        if db.query(models.User).filter_by(email=name).first():
            raise HTTPException(409, "Username already taken")
        user = models.User(email=name, password_hash=hash_password(body.password), is_admin=count == 0, plan="pro")
        db.add(user)
        db.commit()
        if count == 0:  # first account inherits projects from the old email logins
            old = [u.id for u in db.query(models.User).filter(models.User.password_hash.is_(None))]
            if old:
                db.query(models.Project).filter(models.Project.owner_id.in_(old)).update(
                    {"owner_id": user.id}, synchronize_session=False)
                db.commit()
    return _start_session(db, response, user)

@router.post("/signin")
def signin(body: schemas.Credentials, request: Request, response: Response, db: DBSession = Depends(get_db)):
    rate_limit(f"signin:{client_ip(request)}", max_hits=10, window_seconds=300)
    name = body.username.strip().lower()
    rate_limit(f"signin-user:{name}", max_hits=10, window_seconds=300)
    user = db.query(models.User).filter_by(email=name).first()
    if not user or not user.password_hash or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong username or password")
    if user.is_suspended:
        raise HTTPException(403, "This account has been suspended")
    return _start_session(db, response, user)

@router.post("/logout")
def logout(request: Request, response: Response, db: DBSession = Depends(get_db)):
    raw = request.cookies.get("lofi_session")
    if raw:
        sess = db.query(models.Session).filter_by(token_hash=hash_token(raw)).first()
        if sess:
            sess.revoked = True
            db.commit()
    response.delete_cookie("lofi_session")
    return {"ok": True}

@router.get("/me", response_model=schemas.UserOut)
def me(user: models.User = Depends(get_current_user)):
    return user
