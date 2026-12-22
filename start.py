"""One-command start for Railway / Replit:  python3 start.py"""
import os, platform, secrets, shutil, stat, sys, urllib.request
from pathlib import Path

root = Path(__file__).resolve().parent
base = Path(os.getenv("LOFI_BASE") or ("/data" if os.path.isdir("/data") else root / "data"))
for sub in ("projects", "tunnels", "logs", "bin"):
    (base / sub).mkdir(parents=True, exist_ok=True)

# Older releases installed packages on the volume; remove them to free space.
for old in base.glob("homes/*/venv"):
    shutil.rmtree(old, ignore_errors=True)

def saved(name, make):
    f = base / name
    if not f.exists():
        f.write_text(make())
        f.chmod(0o600)
    return f.read_text().strip()

os.environ.setdefault("SECRET_KEY", saved("secret", lambda: secrets.token_hex(32)))
os.environ.setdefault("INSTALL_ID", saved("install-id", lambda: secrets.token_hex(16)))
os.environ.update(RUNNER="process", LOFI_BASE=str(base), LOFI_DATA_DIR=str(base / "projects"),
                  LOFI_TUNNEL_DIR=str(base / "tunnels"), DATABASE_URL=f"sqlite:///{base}/lofi.db")

if not shutil.which("cloudflared"):
    target = base / "bin" / "cloudflared"
    if not target.exists():
        arch = "arm64" if platform.machine() in ("aarch64", "arm64") else "amd64"
        tmp = target.with_suffix(".tmp")
        urllib.request.urlretrieve(
            f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}", tmp)
        tmp.chmod(tmp.stat().st_mode | stat.S_IEXEC)
        tmp.rename(target)
    os.environ["PATH"] = f"{base / 'bin'}:{os.environ['PATH']}"

os.chdir(root / "backend")
sys.path.insert(0, str(root / "backend"))
from app.database import SessionLocal, Base, engine
from app import models
Base.metadata.create_all(bind=engine)
db = SessionLocal()
db.query(models.Project).update({"restart_count": 0})  # a redeploy is not a crash
db.commit(); db.close()
import uvicorn
uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
