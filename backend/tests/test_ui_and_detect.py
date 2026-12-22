from pathlib import Path
from app import detect

def test_python_project_with_static_js(tmp_path):
    (tmp_path/"main.py").write_text("import config\nimport flask\n")
    (tmp_path/"config.py").write_text("")
    (tmp_path/"app.js").write_text("")
    assert detect.detect_runtime(str(tmp_path)) == "python"
    found = detect.scan_python_imports(str(tmp_path))
    assert "config" not in found and "flask" in {f.lower() for f in found}

def test_dock_does_not_inherit_topbar_position():
    html = (Path(__file__).parents[2]/"frontend/index.html").read_text()
    assert "nav:not(.bottom-dock){position:sticky" in html
