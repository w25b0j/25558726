import hashlib
import hmac
import secrets
import time
import datetime
from collections import OrderedDict, deque
from threading import Lock
from ipaddress import ip_address
from fastapi import Request, HTTPException
from .config import settings

def hash_token(raw: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()

def new_session_token() -> str:
    return secrets.token_urlsafe(32)

def _scrypt(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt)}"

def verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$", 1)
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), digest)

# ---------- simple sliding-window rate limiter (per-process; fine for a single small VPS) ----------
# Bounded, thread-safe in-process limiter. The app is deliberately run as one Uvicorn
# worker; for multi-worker deployments use a shared store such as Redis.
_hits = OrderedDict()
_hits_lock = Lock()
_MAX_RATE_KEYS = 10000

def rate_limit(key: str, max_hits: int, window_seconds: int):
    now = time.time()
    with _hits_lock:
        dq = _hits.get(key)
        if dq is None:
            dq = deque()
            _hits[key] = dq
        else:
            _hits.move_to_end(key)
        cutoff = now - window_seconds
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= max_hits:
            raise HTTPException(429, "Too many requests — slow down and try again shortly.")
        dq.append(now)
        # Remove stale/oldest keys so attacker-controlled email/IP keys cannot grow forever.
        while len(_hits) > _MAX_RATE_KEYS:
            _hits.popitem(last=False)

def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    # Trust X-Real-IP only when the TCP peer is loopback (the backend is loopback-bound
    # and Nginx overwrites this header with $remote_addr). Never trust arbitrary XFF input.
    try:
        is_proxy = ip_address(peer).is_loopback
    except ValueError:
        is_proxy = False
    real_ip = (request.headers.get("x-real-ip") or request.headers.get("cf-connecting-ip") or "").strip()
    if is_proxy and real_ip:
        try:
            return str(ip_address(real_ip))
        except ValueError:
            pass
    return peer
