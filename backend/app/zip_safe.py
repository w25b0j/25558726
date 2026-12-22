import os
import zipfile
from fastapi import HTTPException

MAX_UNCOMPRESSED_MB = 300
MAX_FILES = 5000

def safe_extract(zip_path: str, dest_dir: str):
    os.makedirs(dest_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        if len(infos) > MAX_FILES:
            raise HTTPException(400, "ZIP has too many files")
        total = 0
        dest_real = os.path.realpath(dest_dir)
        for info in infos:
            total += info.file_size
            if total > MAX_UNCOMPRESSED_MB * 1024 * 1024:
                raise HTTPException(400, "ZIP is too large when uncompressed (possible zip bomb)")
            name = info.filename
            if name.startswith("/") or name.startswith("\\") or ":" in name:
                raise HTTPException(400, f"Unsafe path in ZIP: {name}")
            target = os.path.realpath(os.path.join(dest_dir, name))
            if not (target == dest_real or target.startswith(dest_real + os.sep)):
                raise HTTPException(400, f"Path traversal attempt in ZIP: {name}")
        z.extractall(dest_dir)
    return dest_dir
