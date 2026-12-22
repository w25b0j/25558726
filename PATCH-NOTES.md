# LOFI Hosting patch notes

## Logs terminal UI and application stdin

- Replaced the small inline log view with a responsive modal that matches the requested reference: light title bar, terminal-style dark output area, live status, Clear/Copy/Close controls, and a fixed input composer.
- The composer posts text to `/api/projects/{project_id}/stdin`; it does not execute commands on the VPS host.
- Added a project-ownership-checked FastAPI endpoint for stdin forwarding.
- Project containers are now created with stdin kept open (`stdin_open=True`, `tty=False`) so interactive Python/Node programs can receive input.
- Added an 8 KiB input limit and explicit errors for stopped/missing containers.
- Kept the existing purple LOFI dashboard theme and existing authentication/admin routes.

## Validation performed for this patch

- Python `compileall`: passed.
- Frontend JavaScript `node --check`: passed.
- Existing full backend test suite could not be run in this environment because the Docker Python SDK dependency is not installed and package downloads are blocked by unavailable DNS/network access.
- The stdin path has not yet been exercised against a real Docker daemon or on the user's VPS. Verify it with a harmless interactive test program before relying on it.

## Still not included in this patch

- Full visual customization controls in the admin panel.
- End-to-end Node runtime crash diagnosis on the VPS.
- Full browser/mobile visual regression and real-container integration testing.


## Follow-up runtime and compatibility patch

- Node upload detection now handles `.js`, `.mjs`, `.cjs`, nested entrypoints, scoped imports, dynamic imports, and package manifests.
- When a single-file Node upload has no `package.json`, a minimal manifest is generated from detected bare imports; existing manifests are validated and preserved.
- Node containers now install dependencies from `package.json` (including development dependencies required by common start/build scripts), prefer `npm ci` when a lockfile exists, and honor `scripts.start` before falling back to the detected entrypoint.
- Automatic recovery is bounded to five attempts between manual starts, including failed restart attempts, to prevent endless restart loops.
- Backend Pydantic pins were updated for the Python 3.14 compatibility failure encountered on the target VPS.
- Network-guard expected rules now compare numeric `lofi` UID and normalized REJECT target/flags, matching iptables output on the target VPS.
- Added focused Node detection regression tests.

## Validation status

- Backend Python compileall: passed.
- Frontend JavaScript syntax check: passed.
- Network guard `bash -n`: passed.
- Node import detection tests: passed in isolated temporary projects.
- Full pytest suite: not run successfully in this environment because the Docker Python SDK (`docker`) is not installed here.
- npm dependency installation and real Docker container startup: not exercised here; must be verified on the VPS.
- AI provider integration is not included in this patch. A real AI repair assistant requires a configured provider/API key and should not be faked with static responses.

## LOFI 24/7 visual and runtime enhancement

- Reworked the dashboard hero with the LOFI 24/7 HOSTING PANEL identity and a refined glass/purple visual system.
- Added responsive hosting-tool tiles, a safe-area-aware floating mobile dock, and a branded footer. Quick actions are wired to existing upload, paste, GitHub, apps, logs, and admin features; no fake feature buttons were added.
- Added iOS-inspired touch feedback, smooth scrolling, larger touch targets, translucent surfaces, and reduced-motion support.
- Node dependency preparation now merges statically detected missing imports into an existing package manifest without replacing existing scripts or pinned dependency versions. A marker makes the runtime use `npm install` to reconcile an existing lockfile after this safe manifest augmentation; otherwise `npm ci` remains preferred.
- Python dependency preparation now merges import-detected third-party modules into `requirements.txt` while preserving existing pinned lines. Pip continues to install requirements inside the isolated project container at startup.
- Added regression tests for Node manifest augmentation and Python requirements augmentation.

## Validation for this enhancement

- Focused runtime detection tests: 4 passed.
- Python compileall: passed.
- Frontend JavaScript syntax check: passed.
- Network guard shell syntax check: passed.
- Real npm/pip package downloads, Docker startup, and mobile browser visual regression were not run in this build environment; verify on the VPS before production use.


## Final static-audit correction

- Node dependency installation explicitly includes development dependencies (`--include=dev`) for projects whose start/build scripts depend on packages such as tsx or transpilers.
- This was identified during the final source audit; real npm installation still requires network access and Docker runtime testing.
