import os
import re
import json
from pathlib import Path

STD_PY = set("os sys re json time math random datetime asyncio collections itertools functools typing pathlib subprocess threading logging argparse base64 hashlib io shutil glob string uuid traceback urllib http socket ssl sqlite3 csv signal tempfile struct copy dataclasses enum abc contextlib platform queue unittest warnings zipfile gzip secrets statistics textwrap inspect importlib operator weakref gc ctypes decimal fractions html xml email smtplib select multiprocessing concurrent".split())
PY_MAP = {"cv2":"opencv-python","PIL":"Pillow","bs4":"beautifulsoup4","yaml":"pyyaml","dotenv":"python-dotenv","sklearn":"scikit-learn","pytgcalls":"py-tgcalls","telegram":"python-telegram-bot","discord":"discord.py","Crypto":"pycryptodome","serial":"pyserial","dateutil":"python-dateutil","jwt":"pyjwt","telethon":"telethon","pyrogram":"pyrogram","aiohttp":"aiohttp","yt_dlp":"yt-dlp","gtts":"gTTS","edge_tts":"edge-tts","pydub":"pydub","flask_cors":"flask-cors","pymongo":"pymongo","psycopg2":"psycopg2-binary","openai":"openai","anthropic":"anthropic"}
NODE_BUILTIN = set("assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs http http2 https module net os path perf_hooks process punycode querystring readline repl stream string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib test inspector".split())


def _walk_files(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {"node_modules", ".git", ".venv", "__pycache__"}]
        for name in files:
            yield Path(base) / name


def detect_runtime(root: str) -> str:
    names = {p.name for p in Path(root).iterdir()} if Path(root).exists() else set()
    if "package.json" in names:
        return "node"
    if names & {"requirements.txt", "main.py", "app.py", "bot.py"}:
        return "python"
    if any(p.suffix in (".js", ".mjs", ".cjs") for p in _walk_files(root)):
        return "node"
    if "requirements.txt" in names or any(p.suffix == ".py" for p in _walk_files(root)):
        return "python"
    return "python"


def find_entrypoint(root: str, runtime: str) -> str:
    rootp = Path(root)
    if runtime == "python":
        candidates = ["main.py", "app.py", "bot.py", "run.py"]
        suffixes = {".py"}
    else:
        candidates = ["index.js", "index.mjs", "index.cjs", "server.js", "server.mjs", "app.js", "main.js", "bot.js"]
        suffixes = {".js", ".mjs", ".cjs"}
        pkgfile = rootp / "package.json"
        if pkgfile.is_file():
            try:
                pkg = json.loads(pkgfile.read_text(encoding="utf-8"))
                for key in ("main", "module"):
                    value = pkg.get(key)
                    if isinstance(value, str) and (rootp / value).is_file():
                        return os.path.relpath(rootp / value, rootp)
            except (OSError, ValueError):
                raise ValueError("package.json is invalid JSON")
    for name in candidates:
        if (rootp / name).is_file():
            return name
    if runtime == "python":
        nested = sorted((len(p.relative_to(rootp).parts), candidates.index(p.name), str(p))
                        for p in _walk_files(root) if p.name in candidates)
        if nested:
            return os.path.relpath(nested[0][2], rootp)
    files = sorted((p for p in _walk_files(root) if p.suffix in suffixes), key=lambda p: (len(p.relative_to(rootp).parts), str(p)))
    if files:
        return os.path.relpath(files[0], rootp)
    raise FileNotFoundError("Could not find an entry point (Python: main.py/app.py; Node: package.json main or .js/.mjs/.cjs file)")


def scan_python_imports(root: str) -> set:
    found = set()
    local = {p.stem for p in _walk_files(root) if p.suffix == ".py"}
    local |= {part for p in _walk_files(root) if p.suffix == ".py" for part in p.relative_to(root).parts[:-1]}
    pat = re.compile(r"^[ \t]*(?:import[ \t]+([\w., \t]+)|from[ \t]+([\w.]+)[ \t]+import)", re.M)
    for path in _walk_files(root):
        if path.suffix != ".py": continue
        try: src = path.read_text(errors="ignore")
        except OSError: continue
        for m in pat.finditer(src):
            names = [m.group(2)] if m.group(2) else re.split(r",", m.group(1))
            for n in names:
                top = n.strip().split(".")[0].split()[0] if n.strip() else ""
                if top and top not in STD_PY and top not in local: found.add(PY_MAP.get(top, top.replace("_", "-")))
    return found


def scan_node_requires(root: str) -> set:
    found = set()
    pat = re.compile(r"(?:require\s*\(\s*|from\s*|import\s*\(\s*)['\"]([^'\"]+)['\"]")
    for path in _walk_files(root):
        if path.suffix not in {".js", ".mjs", ".cjs", ".ts", ".mts", ".cts"}: continue
        try: src = path.read_text(errors="ignore")
        except OSError: continue
        for m in pat.finditer(src):
            spec = m.group(1)
            if spec.startswith((".", "/", "node:")): continue
            parts = spec.split("/")
            name = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
            if name not in NODE_BUILTIN: found.add(name)
    return found


def dependencies(root: str, runtime: str) -> list:
    if runtime == "python":
        req = Path(root) / "requirements.txt"
        if req.is_file(): return [l.strip() for l in req.read_text(errors="ignore").splitlines() if l.strip() and not l.lstrip().startswith("#")]
        return sorted(scan_python_imports(root))
    pkg = Path(root) / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
            return sorted(set(data.get("dependencies", {})) | set(data.get("devDependencies", {})))
        except (OSError, ValueError):
            raise ValueError("package.json is invalid JSON")
    return sorted(scan_node_requires(root))


def prepare_node_project(root: str) -> list:
    """For uploaded single-file Node apps, create a real manifest from detected bare imports.
    Existing manifests are never overwritten."""
    rootp = Path(root)
    pkg = rootp / "package.json"
    detected = set(scan_node_requires(root))
    if pkg.exists():
        # Validate early, then merge statically detected bare imports that are absent
        # from the manifest. Preserve all user versions/scripts/metadata.
        try: data = json.loads(pkg.read_text(encoding="utf-8"))
        except (OSError, ValueError): raise ValueError("package.json is invalid JSON")
        if not isinstance(data, dict): raise ValueError("package.json must contain a JSON object")
        declared = set(data.get("dependencies", {})) | set(data.get("devDependencies", {})) | set(data.get("optionalDependencies", {}))
        missing = sorted(detected - declared)
        if missing:
            deps_map = data.setdefault("dependencies", {})
            if not isinstance(deps_map, dict): raise ValueError("package.json dependencies must be an object")
            for name in missing:
                deps_map[name] = "*"
            pkg.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            # Signals the runner to use npm install so package-lock.json is reconciled.
            (rootp / ".lofi-auto-deps.json").write_text(json.dumps(missing) + "\n", encoding="utf-8")
        return dependencies(root, "node")
    deps = sorted(detected)
    if deps:
        entry = find_entrypoint(root, "node")
        manifest = {"name": "lofi-uploaded-project", "version": "1.0.0", "private": True,
                    "main": entry, "dependencies": {name: "*" for name in deps}}
        pkg.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return deps


def prepare_python_project(root: str) -> list:
    """Ensure import-detected third-party Python packages are included in requirements.txt.

    Existing pinned requirement lines are preserved. Missing imports are appended by
    normalized distribution name so pip can install them inside the isolated runtime.
    """
    rootp = Path(root)
    req = rootp / "requirements.txt"
    detected = sorted(scan_python_imports(root))
    existing_lines = req.read_text(encoding="utf-8", errors="ignore").splitlines() if req.is_file() else []
    def norm(value: str) -> str:
        return re.split(r"[<>=!~;\[]", value.strip(), maxsplit=1)[0].strip().lower().replace("_", "-").replace(".", "-")
    declared = {norm(line) for line in existing_lines if line.strip() and not line.lstrip().startswith(("#", "-"))}
    missing = [name for name in detected if norm(name) not in declared]
    if missing:
        req.parent.mkdir(parents=True, exist_ok=True)
        req.touch(exist_ok=True)
        with req.open("a", encoding="utf-8") as f:
            if existing_lines and existing_lines[-1].strip(): f.write("\n")
            f.write("\n".join(missing) + "\n")
    return [line.strip() for line in req.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip() and not line.lstrip().startswith("#")] if req.is_file() else detected
