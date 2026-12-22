"""Real-browser layout tests with a mocked API. Needs playwright + chromium."""
import json
from pathlib import Path
import pytest
sync_api = pytest.importorskip("playwright.sync_api")
HTML = (Path(__file__).parents[2]/"frontend/index.html").read_text()
USER = {"id": 1, "email": "a@b.c", "plan": "free", "is_admin": True}
APP = {"id": 1, "name": "demo", "slug": "demo", "runtime": "python", "status": "running", "url": None}

def handle(route):
    path = route.request.url.split("lofi.test")[1]
    if path == "/":
        return route.fulfill(body=HTML, content_type="text/html")
    data = USER if "auth/me" in path else [APP] if path == "/api/projects" else {"log": "hi"}
    route.fulfill(body=json.dumps(data), content_type="application/json")

@pytest.mark.parametrize("width", [360, 390, 430])
def test_dock_compact_modals_closed_controls_clickable(width):
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 800})
        page.route("**/*", lambda r: handle(r) if "lofi.test" in r.request.url else r.abort())
        page.goto("http://lofi.test/")
        page.wait_for_selector("#list [data-a=logs]")
        dock = page.locator(".bottom-dock").bounding_box()
        assert dock["height"] < 90 and dock["y"] > 680
        assert not page.locator("#logModal").is_visible()
        assert not page.locator("#login").is_visible()
        # the centre of the screen must not be covered by any overlay
        assert not page.evaluate("!!document.elementFromPoint(innerWidth/2, innerHeight/2).closest('.bottom-dock,.log-modal,.login,.toast')")
        page.click("#tabs [data-t=paste]", timeout=3000)
        page.click("#list [data-a=logs]", timeout=3000)
        assert page.locator("#logModal").is_visible()
        page.click("#logClose", timeout=3000)
        assert not page.locator("#logModal").is_visible()
        in_view = "s => { const r = document.querySelector(s).getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0 }"
        page.click("[data-dock=apps]", timeout=3000)
        page.wait_for_function(in_view, arg="#list")
        page.click("[data-dock=home]", timeout=3000)
        page.wait_for_function("scrollY < 5")
        page.click("#tabs [data-t=up]")
        with page.expect_file_chooser(timeout=3000):
            page.click("[data-dock=create]", timeout=3000)
        page.click("[data-dock=logs]", timeout=3000)
        assert page.locator("#logModal").is_visible()
        page.click("#logClose", timeout=3000)
        assert not page.locator("#logModal").is_visible()
        browser.close()
