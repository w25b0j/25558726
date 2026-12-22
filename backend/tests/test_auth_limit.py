import os, subprocess, sys
from pathlib import Path

SCRIPT = """
from fastapi.testclient import TestClient
import main
def c(): return TestClient(main.app, base_url="https://t")
def body(n): return {"username": n, "password": "secret123"}
a = c()
assert a.post("/api/auth/signup", json=body("one")).json()["user"]["is_admin"]
assert a.get("/api/auth/me").status_code == 200
assert a.get("/api/auth/me").json()["plan"] == "pro"
assert c().post("/api/auth/signup", json=body("two")).json()["user"]["plan"] == "pro"
assert c().get("/api/auth/status").json()["signup_open"] is False
assert c().post("/api/auth/signup", json=body("three")).status_code == 403
assert c().post("/api/auth/signin", json=body("two")).status_code == 200
assert c().post("/api/auth/signin", json={"username": "one", "password": "wrongpass"}).status_code == 401
"""

def test_only_two_accounts(tmp_path):
    env = {**os.environ, "SECRET_KEY": "x" * 64, "INSTALL_ID": "a" * 32,
           "DATABASE_URL": f"sqlite:///{tmp_path}/t.db", "MAX_USERS": "2"}
    subprocess.run([sys.executable, "-c", SCRIPT], cwd=Path(__file__).parents[1], env=env, check=True)
