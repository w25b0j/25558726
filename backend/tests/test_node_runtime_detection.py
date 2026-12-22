import json
from pathlib import Path

from app import detect


def test_single_file_mjs_generates_manifest_for_scoped_imports(tmp_path):
    (tmp_path / "upload.mjs").write_text(
        "import { makeWASocket } from '@whiskeysockets/baileys';\nimport pino from 'pino';\n"
    )
    assert detect.detect_runtime(str(tmp_path)) == "node"
    assert detect.find_entrypoint(str(tmp_path), "node") == "upload.mjs"
    deps = detect.prepare_node_project(str(tmp_path))
    assert deps == ["@whiskeysockets/baileys", "pino"]
    manifest = json.loads((tmp_path / "package.json").read_text())
    assert manifest["main"] == "upload.mjs"
    assert set(manifest["dependencies"]) == set(deps)


def test_nested_manifest_main_entrypoint_and_dependencies(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "server.mjs").write_text("console.log('ok')")
    (tmp_path / "package.json").write_text(json.dumps({
        "main": "src/server.mjs",
        "scripts": {"start": "node src/server.mjs"},
        "dependencies": {"express": "^4.0.0"},
        "devDependencies": {"tsx": "^4.0.0"},
    }))
    assert detect.find_entrypoint(str(tmp_path), "node") == "src/server.mjs"
    assert detect.dependencies(str(tmp_path), "node") == ["express", "tsx"]


def test_existing_package_manifest_is_preserved_and_missing_imports_are_added(tmp_path):
    manifest = {"name": "my-app", "scripts": {"start": "node app.js"}, "dependencies": {"pino": "^9.0.0"}}
    (tmp_path / "package.json").write_text(json.dumps(manifest))
    (tmp_path / "app.js").write_text("console.log('ok')")
    (tmp_path / "app.js").write_text("const express = require('express');\nimport pino from 'pino';\nimport kleur from 'kleur';")
    deps = detect.prepare_node_project(str(tmp_path))
    updated = json.loads((tmp_path / "package.json").read_text())
    assert updated["scripts"] == manifest["scripts"]
    assert updated["dependencies"]["pino"] == "^9.0.0"
    assert updated["dependencies"]["kleur"] == "*"
    assert set(deps) == {"express", "pino", "kleur"}
    assert (tmp_path / ".lofi-auto-deps.json").exists()


def test_python_imports_are_added_to_requirements_without_replacing_pins(tmp_path):
    (tmp_path / "main.py").write_text("import requests\nimport yaml\n")
    (tmp_path / "requirements.txt").write_text("requests==2.31.0\n")
    deps = detect.prepare_python_project(str(tmp_path))
    assert "requests==2.31.0" in deps
    assert "pyyaml" in deps
    assert (tmp_path / "requirements.txt").read_text().startswith("requests==2.31.0")
