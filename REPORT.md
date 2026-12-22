# LOFI Hosting — independent review and correction report

**Status: not production-verified.** This package has had another source-level review and local checks. It has **not** been installed on the user's VPS, tested against a real Docker daemon, exercised through a public browser, or verified with the user's Gmail/DuckDNS/Let's Encrypt accounts. Do not interpret passing local tests as proof of production security.

## Review scope

Reviewed the delivered project structure, frontend JavaScript/CSS, FastAPI routes, authentication and OTP handling, SQLAlchemy models, Docker runner, runtime Dockerfiles, ZIP/Git import, reverse proxy, WebSocket logs, installer, uninstaller, systemd units, firewall guard, Nginx template, backup/restore, configuration validator, and README.

## Corrections made in this review

### Frontend and GUI

- Removed all `innerHTML`, `outerHTML`, and `insertAdjacentHTML` use from the dashboard. User-controlled project names, status values, owner emails, and links are now inserted through DOM nodes and `textContent`; links are URL-parsed and limited to HTTP(S), with `rel="noopener noreferrer"`.
- Replaced the blocking Admin alert with an in-page Admin panel showing server stats, users, plan controls, suspension controls, and projects with admin deletion.
- Made the plan button informative, added visible project-list error states, and prevented repeated project actions while a request is in progress.
- Fixed checkbox sizing (the global input width had made the auto-heal checkbox stretch across the card), styled selects, and added visible keyboard-focus outlines.
- Log loading now waits for the initial log response before opening the WebSocket and reconnects when a stream closes while the panel remains open.

### Backend and application behavior

- Project containers previously ran as UID 10001 while project files were owned by the `lofi` host account. That could prevent Node from writing `node_modules` and Python from installing packages into system site-packages. Containers now run as the unprivileged `lofi` service UID/GID; Python packages install into a writable temporary target and Node installs into the writable project mount. Neither runtime runs as root.
- Runtime dependency commands now use `set -eu`, so a failed `pip`/`npm` install does not get ignored before the app is launched.
- Changed the Node base image from Node 20 to Node 22 LTS.
- Docker SDK now negotiates the daemon API version lazily instead of forcing API 1.41 or requiring the proxy during module import.
- Auto-heal now revisits stale `building` and retryable `crashed` projects, retries after Docker-proxy failures, and does not restart manually stopped or auto-heal-disabled projects. Docker status checks no longer kill the background loop on common connection exceptions.
- Bounded WebSocket log queues and added a stop signal on disconnect. Docker reads have a finite timeout so a disconnected client cannot leave an unbounded worker indefinitely.
- Project creation now removes a newly created database record if source-file creation/move fails. Failed redeploys clear stale container metadata.
- Project HTTP proxy responses stream upstream chunks rather than buffering the entire response in memory.
- ZIP uploads with a single enclosing project folder are flattened before runtime detection.
- Projects without a configured domain now receive a relative app URL rather than the invalid `SERVER_IP` placeholder.
- Invalid paste-language values and malformed domain names are rejected.
- SMTP configuration is checked before creating an OTP row. If mail delivery fails, the undelivered OTP row is removed so a user is not stuck behind a resend cooldown.

### Security and operational scripts

- Rate limiting is now thread-safe and bounded in memory. It ignores untrusted `X-Forwarded-For`; it accepts `X-Real-IP` only when the backend connection peer is loopback. Nginx overwrites `X-Real-IP` with `$remote_addr`.
- `/var/lofi` is root-owned/grouped to `lofi` with mode `2770`; the projects root is `700`; the SQLite database is `600`; the backend systemd unit has `UMask=0077`. This prevents unrelated local accounts from reading the SQLite database, including plaintext project environment variables.
- The SMTP password is no longer passed as a Python process argument by the validation script. The DuckDNS token is sent to curl through config stdin instead of appearing in the curl command line.
- The installer resolves its own project root, so it does not depend on the shell's current working directory.
- The firewall validator now checks the installation-specific `LOFI_IN_*` and `LOFI_OUT_*` chains. It also inspects only project containers with this installation's ID label.
- The firewall guard refuses to add its expected rule to an existing installation-named chain if that chain already contains unexpected rules.
- Backup uses SQLite's online backup API for a consistent database snapshot. Restore snapshots the current config/database/projects first and rolls back if replacement or the backend health check fails; it also preserves whether the backend was active before restore.
- Existing DuckDNS config/cron remains separate from LOFI's own updater. Nginx pre-install state and HTTPS configuration are preserved as described in the installer/uninstaller logic.

## Security limitations that remain

1. **Docker API is still a high-impact privilege boundary.** The proxy still permits broad container operations through `CONTAINERS=1`, `POST=1`, and `DELETE=1`. Docker's category-level proxy ACL cannot enforce a narrow allow-list of individual create-container fields. A compromised backend could misuse container creation options. The backend is trusted by this design; this is not a hardened broker for hostile multi-tenant code.
2. **Containers share the host kernel.** No gVisor, Firecracker, microVM, or user-namespace remapping is configured. Do not use this as a zero-trust execution environment for arbitrary hostile workloads.
3. **No per-project disk quota is enforced.** CPU, memory, PID, upload-size, ZIP-expansion, and project-count limits exist, but a running app can still write substantial data into its project mount or container writable layer and exhaust VPS storage.
4. **Project network egress is not restricted.** Projects can make outbound network requests. The bridge-to-host guard and disabled inter-container communication do not constitute a full egress policy.
5. **The `/app/<slug>/` proxy is HTTP-only.** It does not forward WebSocket connections opened by a hosted user's own app (e.g. Socket.IO). The dashboard's own `/ws/.../logs` stream is separate.
6. **Rate limiting is in-process and single-worker.** It is suitable only for the shipped single-Uvicorn-worker configuration. Multiple workers or multiple backend instances need a shared limiter such as Redis.
7. **SQLite schema changes are not migrated by Alembic.** `create_all()` creates missing tables but does not migrate existing columns. Keep backups before upgrades.
8. **Environment variables are stored in the SQLite database in plaintext.** File permissions protect the DB from unrelated local users, but anyone with sufficient backend/database access can read them.
9. **Payments are not implemented.** Admins assign `free`/`pro` plans manually.

## Local checks actually run for this review

| Check | Result |
|---|---|
| Python recursive compilation (`compileall`) | Passed |
| Backend pytest suite | Not independently verified in this correction environment: collection requires the declared Docker Python SDK, which could not be installed because network/DNS access was unavailable. |
| Frontend JavaScript syntax (`node --check`) | Passed |
| Frontend unsafe HTML sink scan | Passed: no `innerHTML`, `outerHTML`, or `insertAdjacentHTML` found |
| Bash syntax for all shipped shell scripts | Passed |
| Generated Nginx site template with the configured hostname | Passed `nginx -t` using an isolated test config |
| FastAPI application import and route registration | Passed with in-memory SQLite and the temporary Docker SDK stub; 27 routes registered |
| ZIP integrity | Passed after packaging |
| Full clean `pip install -r backend/requirements.txt` | **Not run**. Attempting to fetch the missing `docker==7.1.0` test dependency failed because DNS/network access is unavailable in this environment |
| `systemd-analyze verify` | **Blocked by sandbox**: this environment does not have the VPS's `docker.service`, installed `/opt/lofi` paths, or `/usr/local/sbin` executables. The reported missing-unit/path errors are environment limitations, not a successful unit verification. |
| Browser rendering / desktop-mobile screenshot | **Not completed**: Chromium navigation was blocked by the sandbox and a local Playwright attempt timed out; only JS syntax and static GUI regression checks passed |
| Real Docker deployment, Nginx reload, firewall behavior, SMTP, DuckDNS, HTTPS renewal, VPS reboot, and restore on a disposable server | **Not run** |

## Required VPS verification before public use

1. Take a VPS snapshot and a manual backup before installing/upgrading.
2. Verify the existing processes/listeners on ports `3000` and `5643` before and after installation; they must remain unchanged.
3. Run `sudo /usr/local/sbin/lofi-validate-config` and resolve every FAIL. Review WARN messages.
4. Confirm `sudo nginx -t`, HTTPS redirect, certificate chain, and `certbot renew --dry-run`.
5. Confirm `docker-proxy` is bound only to `127.0.0.1:2375`; ports `8000`, `2375`, and `20000–20999` must not be publicly reachable.
6. Deploy one small Python project and one small Node project. Confirm both install dependencies, write only to their project storage, bind through the reverse proxy, and can be stopped/restarted.
7. Test GitHub import and ZIP import with both flat ZIPs and ZIPs containing one enclosing folder.
8. Test project ownership with two separate accounts, including attempts to view, stop, restart, and delete another user's project.
9. Open the Admin panel in a real mobile and desktop browser; test plan changes, suspension, and admin project deletion.
10. Open and close log panels repeatedly; verify the log stream reconnects and no stale WebSocket sessions accumulate.
11. Kill a test project container and verify auto-heal; also verify manual Stop is not undone by auto-heal.
12. Create a backup, restore it on a disposable test instance, and verify the database, environment file permissions, project files, and backend health.
13. Reboot the VPS and verify backend, Docker proxy, Nginx, HTTPS, project recovery, and the existing DuckDNS updater.

**Final assessment:** this package is materially improved and local checks pass, but it is not yet approved as hardened public multi-tenant hosting. The Docker API privilege boundary, shared-kernel isolation, missing disk quota, and absence of live VPS verification are material limitations. Use only with trusted project owners until those are addressed.

- **Existing DuckDNS cron compatibility**: validation now checks user crontabs as well as root's crontab. This matters because the pre-existing updater on this VPS was scheduled under the administrator account, not root. The installer also refuses an incomplete DuckDNS config or a hostname that does not match the domain maintained by the preserved updater.

- **Fixed a critical same-origin credential leak in hosted apps**: the `/app/<slug>/` proxy no longer forwards incoming dashboard `Cookie` or `Authorization` headers to project code, and it strips project `Set-Cookie`, `Clear-Site-Data`, `Refresh`, and `Alt-Svc` response headers. Project responses receive a CSP sandbox without `allow-same-origin`, plus frame/nosniff/referrer protections. This gives hosted app documents an opaque origin rather than the dashboard's origin. It may limit app features that depend on cookies, same-origin storage, or top-level navigation; the trade-off is intentional.

- **Uninstaller proxy ownership check**: the uninstaller now requires both the installation ID and `io.lofi.component=docker-proxy` before removing the named proxy container.

- **Host package safety**: the apt install step now uses `--no-upgrade`, avoiding unnecessary upgrades/restarts of already-installed host services while still installing missing dependencies.

- **Local proxy routing**: Docker SDK and project HTTP proxy requests now bypass environment HTTP proxy settings, preventing loopback traffic from being sent to a configured external proxy.

- **Lazy Docker client initialization**: API negotiation is deferred until the first Docker operation. A temporary proxy-not-ready failure is not cached, so subsequent requests retry after the Docker proxy becomes available; the FastAPI app itself can import/start without a live Docker proxy.

- **Startup/event-loop resilience**: Docker availability checks and auto-heal reconciliation now run in worker threads. A slow Docker API negotiation or daemon restart no longer blocks FastAPI startup, health checks, or login requests.
