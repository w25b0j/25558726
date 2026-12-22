import os
import re
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # core
    SECRET_KEY: str = os.getenv("SECRET_KEY", "")
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./lofi.db")
    ENV: str = os.getenv("ENV", "production")

    MAX_USERS: int = int(os.getenv("MAX_USERS", "2"))

    # plan limits
    FREE_PROJECT_LIMIT: int = int(os.getenv("FREE_PROJECT_LIMIT", "3"))
    PRO_PROJECT_LIMIT: int = int(os.getenv("PRO_PROJECT_LIMIT", "20"))

    # per-container resource caps
    CONTAINER_MEM_MB: int = int(os.getenv("CONTAINER_MEM_MB", "256"))
    CONTAINER_CPU_QUOTA: float = float(os.getenv("CONTAINER_CPU_QUOTA", "0.5"))  # cpu cores
    CONTAINER_PIDS_LIMIT: int = int(os.getenv("CONTAINER_PIDS_LIMIT", "64"))
    UPLOAD_MAX_MB: int = int(os.getenv("UPLOAD_MAX_MB", "50"))
    PORT_RANGE_START: int = int(os.getenv("PORT_RANGE_START", "20000"))
    PORT_RANGE_END: int = int(os.getenv("PORT_RANGE_END", "20999"))

    # auth
    SESSION_TTL_HOURS: int = 24 * 7

    # The backend never touches /var/run/docker.sock directly. It talks to a locked-down
    # docker-socket-proxy (started by install.sh) that only exposes the container operations
    # this app actually needs — see docker_runner.py and REPORT.md section 1.
    DOCKER_HOST: str = os.getenv("DOCKER_HOST", "tcp://127.0.0.1:2375")
    DOCKER_NETWORK: str = os.getenv("DOCKER_NETWORK", "lofi-apps")

    # Written by install.sh from /etc/lofi/install-id. Used to label every project container
    # (alongside io.lofi.component=project) and to namespace the two runtime base images, so
    # an uninstall — or a second, independent lofi installation on the same host — can never
    # touch this installation's containers, images, network, or docker-socket-proxy by mistake.
    INSTALL_ID: str = os.getenv("INSTALL_ID", "")

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()

if not settings.SECRET_KEY:
    raise RuntimeError("SECRET_KEY is not set — generate one with: python3 -c \"import secrets;print(secrets.token_hex(32))\" and put it in .env")
if not re.fullmatch(r"[0-9a-f]{32}", settings.INSTALL_ID):
    raise RuntimeError("INSTALL_ID must be the 32-character lowercase hex id written by scripts/install.sh.")
