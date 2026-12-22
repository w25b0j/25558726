import os
from pathlib import Path
from starlette.requests import Request

os.environ.setdefault("SECRET_KEY", "test-only-secret")
os.environ.setdefault("INSTALL_ID", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")

from app import security
from api.proxy import project_request_headers, project_response_headers

ROOT = Path(__file__).resolve().parents[2]


def make_request(peer, headers):
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": "/", "raw_path": b"/",
        "query_string": b"", "headers": raw_headers, "client": (peer, 12345),
        "server": ("127.0.0.1", 8000),
    }
    return Request(scope)


def test_client_ip_ignores_spoofable_forwarded_for_from_external_peer():
    req = make_request("198.51.100.8", {
        "x-forwarded-for": "203.0.113.9", "x-real-ip": "203.0.113.10"
    })
    assert security.client_ip(req) == "198.51.100.8"


def test_client_ip_accepts_real_ip_only_from_loopback_proxy():
    req = make_request("127.0.0.1", {
        "x-forwarded-for": "198.51.100.99", "x-real-ip": "203.0.113.10"
    })
    assert security.client_ip(req) == "203.0.113.10"


def test_rate_limiter_storage_is_bounded():
    security._hits.clear()
    for index in range(security._MAX_RATE_KEYS + 25):
        security.rate_limit(f"key-{index}", 2, 60)
    assert len(security._hits) <= security._MAX_RATE_KEYS


def test_frontend_does_not_use_html_string_injection_sinks():
    html = (ROOT / "frontend" / "index.html").read_text()
    assert "innerHTML" not in html
    assert "outerHTML" not in html
    assert "insertAdjacentHTML" not in html
    assert "textContent=p.name" in html or "title.textContent=p.name" in html



def test_installer_resolves_project_root_from_its_own_location():
    source = (ROOT / "scripts" / "install.sh").read_text()
    assert 'SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"' in source
    assert 'cd "$PROJECT_ROOT"' in source




def test_restore_has_pre_restore_rollback_snapshot():
    source = (ROOT / "scripts" / "restore.sh").read_text()
    assert 'cp -a /opt/lofi/backend/.env "$STAGE/rollback/.env"' in source
    assert 'cp -a /var/lofi/lofi.db "$STAGE/rollback/lofi.db"' in source
    assert 'cp -a /var/lofi/projects "$STAGE/rollback/projects"' in source


def test_backend_service_uses_private_umask_for_database_and_secrets():
    service = (ROOT / "scripts" / "lofi-backend.service").read_text()
    assert "UMask=0077" in service

def test_installer_restricts_data_root_to_lofi_group():
    source = (ROOT / "scripts" / "install.sh").read_text()
    assert 'chmod 2770 "$DATA_DIR"' in source
    assert 'chmod 700 "$DATA_DIR/projects"' in source
    assert 'chmod 600 "$DATA_DIR/lofi.db"' in source


def test_validator_checks_installation_owned_firewall_chains_and_containers():
    source = (ROOT / "scripts" / "validate-config.sh").read_text()
    assert 'IN_CHAIN="LOFI_IN_${RULE_SUFFIX}"' in source
    assert 'iptables -w -C "$IN_CHAIN" -j DROP' in source
    assert 'label=io.lofi.installation=${INSTALL_ID}' in source
    assert 'iptables -w -C INPUT -i br-lofi -j DROP' not in source


def test_firewall_guard_refuses_unexpected_rules_in_owned_chain():
    source = (ROOT / "scripts" / "protect-host-network.sh").read_text()
    assert 'already exists with unexpected rules' in source
    assert 'refusing to append or trust it' in source


def test_auto_heal_retries_crashed_and_stale_building_projects():
    source = (ROOT / "backend" / "main.py").read_text()
    assert 'models.Project.status.in_(["running", "building", "crashed"])' in source
    assert 'if not p.auto_heal:' in source
    assert 'p.status = "crashed"' in source

def test_docker_sdk_uses_server_api_negotiation():
    source = (ROOT / "backend" / "app" / "docker_runner.py").read_text()
    assert 'version="auto"' in source
    assert 'version="1.41"' not in source


def test_frontend_disables_duplicate_start_during_build():
    html = (ROOT / "frontend" / "index.html").read_text()
    assert "else if(p.status==='building')" in html
    assert "pending.disabled=true" in html
    assert "if(p.status==='building')restartButton.disabled=true" in html


def test_restore_allows_only_relative_project_symlinks():
    source = (ROOT / "scripts" / "restore.sh").read_text()
    assert 'if member.issym()' in source
    assert 'target.is_absolute()' in source
    assert 'symlink escapes project root' in source
    assert 'symlink outside project source' in source




def test_project_proxy_never_forwards_dashboard_cookies_or_authorization():
    headers = project_request_headers({
        "host": "lofi-host.duckdns.org",
        "cookie": "lofi_session=secret-session-token",
        "authorization": "Bearer dashboard-token",
        "x-real-ip": "203.0.113.5",
        "accept": "text/html",
    })
    assert "cookie" not in {key.lower() for key in headers}
    assert "authorization" not in {key.lower() for key in headers}
    assert headers["accept"] == "text/html"

def test_project_proxy_sandboxes_html_and_strips_cookie_mutation_headers():
    headers = project_response_headers({
        "content-type": "text/html; charset=utf-8",
        "set-cookie": "lofi_session=attacker-value; Path=/",
        "clear-site-data": '"cookies"',
        "content-security-policy": "default-src 'self'",
    })
    lowered = {key.lower(): value for key, value in headers.items()}
    assert "set-cookie" not in lowered and "clear-site-data" not in lowered
    assert "sandbox allow-scripts" in lowered["content-security-policy"]
    assert "allow-same-origin" not in lowered["content-security-policy"]
    assert lowered["x-frame-options"] == "DENY"


def test_uninstaller_verifies_docker_proxy_component_label():
    source = (ROOT / "scripts" / "uninstall.sh").read_text()
    assert 'COMPONENT=$(docker inspect' in source
    assert '[ "$OWNER" = "$INSTALL_ID" ] && [ "$COMPONENT" = "docker-proxy" ]' in source



def test_installer_does_not_upgrade_existing_host_packages():
    source = (ROOT / "scripts" / "install.sh").read_text()
    assert 'apt-get install -y --no-upgrade' in source


def test_local_proxy_clients_do_not_use_environment_http_proxies():
    docker_source = (ROOT / "backend" / "app" / "docker_runner.py").read_text()
    proxy_source = (ROOT / "backend" / "api" / "proxy.py").read_text()
    assert 'instance.api.trust_env = False' in docker_source
    assert '"127.0.0.1", "localhost"' in docker_source
    assert 'trust_env=False' in proxy_source


def test_docker_client_is_lazy_so_backend_import_does_not_require_live_proxy():
    from unittest.mock import Mock, patch
    from app import docker_runner
    lazy = docker_runner.LazyDockerClient()
    with patch.object(docker_runner.docker, "DockerClient") as factory:
        assert factory.call_count == 0
        fake = Mock()
        factory.return_value = fake
        assert lazy.api is fake.api
        assert factory.call_count == 1
        assert fake.api.trust_env is False

def test_lazy_docker_client_retries_after_proxy_startup_failure():
    from unittest.mock import Mock, patch
    from app import docker_runner
    lazy = docker_runner.LazyDockerClient()
    with patch.object(docker_runner.docker, "DockerClient", side_effect=[RuntimeError("proxy not ready"), Mock()]) as factory:
        try:
            lazy.api
        except RuntimeError:
            pass
        assert lazy.api is not None
        assert factory.call_count == 2


def test_autoheal_docker_calls_run_off_the_async_event_loop():
    source = (ROOT / "backend" / "main.py").read_text()
    assert 'await asyncio.to_thread(auto_heal_once)' in source
    assert 'asyncio.create_task(docker_startup_check())' in source
    assert 'available = await asyncio.to_thread(docker_runner.ping)' in source
