import re
import shutil
import subprocess
from fastapi import HTTPException

ALLOWED_RE = re.compile(r"^https://github\.com/[\w.\-]+/[\w.\-]+(\.git)?/?$")

def safe_clone(repo_url: str, dest_dir: str):
    repo_url = repo_url.strip()
    if not ALLOWED_RE.match(repo_url):
        raise HTTPException(400, "Only public https://github.com/<owner>/<repo> URLs are allowed")
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", repo_url, dest_dir],
            capture_output=True, text=True, timeout=60,
            env={"GIT_TERMINAL_PROMPT": "0"},  # never hang waiting for credentials (blocks private-repo cloning, by design)
        )
    except subprocess.TimeoutExpired:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(400, "Clone timed out")
    if proc.returncode != 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(400, f"Clone failed: {proc.stderr.strip()[:300]}")
    shutil.rmtree(f"{dest_dir}/.git", ignore_errors=True)
    return dest_dir
