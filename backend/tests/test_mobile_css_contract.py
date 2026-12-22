from pathlib import Path
import re

HTML = (Path(__file__).parents[2] / "frontend" / "index.html").read_text(encoding="utf-8")

def test_login_overlay_starts_hidden_until_auth_check_finishes():
    assert re.search(r'<div\s+class="login"\s+id="login"\s+hidden>', HTML)
    assert '[hidden]{display:none!important}' in HTML  # global rule beats .login{display:grid}


def test_desktop_sidebar_requires_real_desktop_pointer():
    # Android Chrome's "Desktop site" can report a wide viewport. Keep touch devices
    # on the compact bottom dock rather than turning it into a full-height sidebar.
    assert '@media(min-width:960px)' not in HTML  # the dock never becomes a full-height sidebar
    assert 'bottom:max(12px,var(--sab))' in HTML


def test_log_modal_is_hidden_on_initial_render():
    assert re.search(r'<div\s+class="log-modal"\s+id="logModal"\s+hidden>', HTML)
    assert '[hidden]{display:none!important}' in HTML


def test_mobile_layout_reserves_safe_area_and_dock_space():
    assert 'viewport-fit=cover' in HTML
    assert 'padding-bottom:calc(112px + var(--sab))' in HTML
    assert '--sab:env(safe-area-inset-bottom,0px)' in HTML
    assert 'min-height:44px' in HTML


def test_log_modal_uses_dynamic_viewport_on_mobile():
    assert 'max-height:92dvh' in HTML
