"""Runs the real Node start script locally, with /app mapped to a temp folder."""
import os, shutil, subprocess
import pytest
from app import docker_runner

pytestmark = pytest.mark.skipif(not shutil.which("npm"), reason="needs node and npm")

def run(tmp_path, entry):
    cmd = docker_runner._run_cmd("node", entry)
    cmd[2] = cmd[2].replace("/app", str(tmp_path))
    env = {**os.environ, "HOME": str(tmp_path / "home")}
    return subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)

@pytest.mark.parametrize("entry,code", [("index.js", "console.log('hello')"),
                                        ("main.mjs", "import os from 'node:os'; console.log('hello')")])
def test_plain_entrypoint(tmp_path, entry, code):
    (tmp_path / entry).write_text(code)
    out = run(tmp_path, entry)
    assert out.returncode == 0 and "hello" in out.stdout, out.stderr

def test_package_json_install_and_start_script(tmp_path):
    dep = tmp_path / "dep"; dep.mkdir()
    (dep / "package.json").write_text('{"name":"dep","version":"1.0.0"}')
    (dep / "index.js").write_text("module.exports='from-dep'")
    (tmp_path / "package.json").write_text('{"name":"a","version":"1.0.0","dependencies":{"dep":"file:./dep"},"scripts":{"start":"node run.js"}}')
    (tmp_path / "run.js").write_text("console.log(require('dep'))")
    (tmp_path / "index.js").write_text("console.log('wrong file')")
    out = run(tmp_path, "index.js")
    assert out.returncode == 0 and "from-dep" in out.stdout and "wrong file" not in out.stdout, out.stderr
