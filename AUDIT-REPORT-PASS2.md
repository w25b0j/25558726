# Correction pass 2 (2026-12-18)

## Mobile overlay
Element: `nav.bottom-dock`. The top bar's `nav{position:sticky;top:10px}` gave the fixed dock a `top` as well as a `bottom`, stretching it.
Browser test at 360/390/430px: original release FAILS (dock 785px tall); previous fixed ZIP and this one PASS.
The log and login modals were closed correctly by their `[hidden]` rules.

## Changes since the previous ZIP
- pip upgrade failure exits 41, requirements failure exits 42; both mark the project failed (no auto-retry).
- A project stays "building" until the start script prints `[lofi] starting app`, then becomes "running". Stop is available while building.
- Nested main.py/app.py/bot.py/run.py are preferred over other files; a requirements.txt next to a nested entrypoint is installed too.
- Restart no longer conflicts with the building state. The dashboard page is served with `Cache-Control: no-cache`.
- Node: same install and start commands, plus the start marker line.

Explicit start commands: Node `package.json` `scripts.start` is kept. There is no Python start-command setting in this project.

## Not tested (needs VPS / Docker daemon)
Real containers, pip/npm inside the runtime images, auto-heal, proxying, install.sh upgrade, a real Android phone.
Node has command-level and detection tests only; no real npm run.

## Limits
"running" means the app process was launched, not that it answers requests. A hung install stays "building" until you press Stop.
pip upgrade failure now blocks a deploy even if the bundled pip might have worked.
