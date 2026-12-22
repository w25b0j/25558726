"""Runs the real container start script on this machine (venv + pip need PyPI access)."""
import os, subprocess, sys
import pytest
from app import detect, docker_runner

def run(tmp_path, entry="main.py", venv=None):
    env = {**os.environ, "HOME": str(tmp_path/"home"), "LOFI_VENV": str(venv or tmp_path/"venv")}
    return subprocess.run(docker_runner._run_cmd("python", entry), cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=200)

@pytest.mark.parametrize("name", ["main.py", "app.py", "bot.py", "src/main.py"])
def test_entrypoints_without_requirements(tmp_path, name):
    (tmp_path/name).parent.mkdir(exist_ok=True)
    (tmp_path/name).write_text("print('hello')")
    (tmp_path/"aaa_helper.py").write_text("")
    assert detect.find_entrypoint(str(tmp_path), "python") == name
    out = run(tmp_path, name)
    assert out.returncode == 0 and "[lofi] starting app" in out.stdout and "hello" in out.stdout

def test_requirements_installed(tmp_path):
    (tmp_path/"requirements.txt").write_text("six\n")
    (tmp_path/"main.py").write_text("import six; print('ok')")
    out = run(tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr

def test_bad_requirement_exits_42_and_never_starts(tmp_path):
    (tmp_path/"requirements.txt").write_text("six==0.0.0.999\n")
    (tmp_path/"main.py").write_text("print('ran')")
    out = run(tmp_path)
    assert out.returncode == 42 and "starting app" not in out.stdout

def test_pip_upgrade_failure_exits_41(tmp_path):
    fake = tmp_path/"fake/bin"; fake.mkdir(parents=True)
    (fake/"python").write_text("#!/bin/sh\nexit 1\n"); (fake/"python").chmod(0o755)
    (tmp_path/"requirements.txt").write_text("six\n"); (tmp_path/"main.py").write_text("")
    out = run(tmp_path, venv=tmp_path/"fake")
    assert out.returncode == 41 and "pip upgrade failed" in out.stdout
