from pydantic import BaseModel, ConfigDict, Field
from typing import Optional

class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=6, max_length=128)

class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    plan: str
    is_admin: bool
    is_suspended: bool

class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    slug: str
    runtime: Optional[str]
    status: str
    host_port: Optional[int]
    restart_count: int
    auto_heal: bool

class DeployPaste(BaseModel):
    name: str
    language: str  # python | node
    code: str
    env_text: Optional[str] = ""
    auto_heal: Optional[bool] = True

class DeployGit(BaseModel):
    name: Optional[str] = None
    repo_url: str
    env_text: Optional[str] = ""
    auto_heal: Optional[bool] = True

class ConsoleCmd(BaseModel):
    cmd: str

class StdinInput(BaseModel):
    text: str = Field(max_length=8192)

class AdminSetPlan(BaseModel):
    plan: str  # free | pro
