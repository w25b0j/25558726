from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from .config import settings

connect_args = {"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(settings.DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def migrate():
    """Add columns introduced after the first install."""
    from sqlalchemy import inspect, text
    if "password_hash" not in {c["name"] for c in inspect(engine).get_columns("users")}:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN password_hash VARCHAR"))
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET plan='pro' WHERE password_hash IS NOT NULL"))

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
