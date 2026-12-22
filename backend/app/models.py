import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from .database import Base

def now():
    return datetime.datetime.utcnow()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)  # holds the username
    password_hash = Column(String, nullable=True)
    plan = Column(String, default="free")  # free | pro
    is_admin = Column(Boolean, default=False)
    is_suspended = Column(Boolean, default=False)
    created_at = Column(DateTime, default=now)
    projects = relationship("Project", back_populates="owner", cascade="all,delete")

class Session(Base):
    __tablename__ = "sessions"
    id = Column(Integer, primary_key=True)
    token_hash = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=now)
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, default=False)

class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"))
    owner = relationship("User", back_populates="projects")
    name = Column(String, nullable=False)
    slug = Column(String, unique=True, index=True)
    runtime = Column(String)  # python | node
    entrypoint = Column(String)
    source_type = Column(String)  # upload | paste | zip | git
    source_ref = Column(String)  # original filename / repo url
    env_vars = Column(Text, default="{}")  # JSON string, never logged in plaintext
    status = Column(String, default="created")  # created|building|running|stopped|crashed|failed
    container_id = Column(String, nullable=True)
    host_port = Column(Integer, nullable=True)
    restart_count = Column(Integer, default=0)
    auto_heal = Column(Boolean, default=True)
    created_at = Column(DateTime, default=now)
    started_at = Column(DateTime, nullable=True)
    deployments = relationship("Deployment", back_populates="project", cascade="all,delete")

class Deployment(Base):
    __tablename__ = "deployments"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"))
    project = relationship("Project", back_populates="deployments")
    status = Column(String)  # queued|building|success|failed
    log = Column(Text, default="")
    created_at = Column(DateTime, default=now)
    finished_at = Column(DateTime, nullable=True)
