# LOFI Hosting — Final Source Audit

## Release contents
This report describes the source tree in this ZIP. The archive hash is supplied in the assistant response; it is not embedded here because a ZIP cannot contain its own final hash.

## Changes in this final pass
- Added `viewport-fit=cover` so mobile safe-area insets are available on supported browsers.
- Increased reserved page space below mobile content so the fixed bottom dock does not cover the last controls/cards.
- Added minimum touch target sizing to dock controls.
- Added dynamic viewport-height fallback for the mobile log dialog.
- Added static regression checks for safe-area, bottom-dock spacing, touch targets, and dynamic modal sizing.
- Preserved the existing Python/Node runtime handling, authentication, API routes, and installer behavior.

## Checks executed in this environment
- ZIP integrity: passed.
- Python `compileall`: passed.
- Shell syntax (`bash -n` for every `scripts/*.sh`): passed.
- Frontend inline JavaScript syntax: checked separately with Node.js.
- Dependency-free mobile CSS contract tests and Node runtime detection tests: run separately; results reported with this release.

## Not verified
- Full backend test suite: cannot be collected because the environment does not have the Docker Python SDK (`docker.errors`).
- Playwright browser tests: Playwright Python package exists, but Chromium executable is not installed; visual/click tests cannot run here.
- Real Docker daemon, image builds, pip/npm registry installs, container startup, live crash recovery, Android browser behavior, SMTP/OTP, and VPS deployment.

## Deployment warning
This is a source-level corrected ZIP, not a production certification. Back up the current VPS release and app data before deploying. Preserve the existing `.env`, DuckDNS config/token, database, TLS certificates, firewall rules, and unrelated services. Validate on the VPS before switching traffic.

---
# GUI refresh (2026-12-18)
- Only `frontend/index.html` styling changed (new stylesheet, theme-color / iOS web-app meta tags, font link). HTML structure, element IDs, JS and the bottom dock layout are unchanged.
- `backend/tests/test_mobile_css_contract.py` rewritten to check the same intents (modals hidden at start, no desktop sidebar, safe-area padding, dvh) against the new CSS.
- Executed: `pytest -q` 71 passed (includes Chromium tests at 360/390/430px with mocked API). Screenshots checked at 390px and 1280px with mocked data.
- Not executed: Docker, real deploys, real phone/iOS Safari, install.sh.
