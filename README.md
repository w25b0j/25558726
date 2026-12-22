> **Railway / Replit (no Docker):** start command is `python3 start.py`.
> Railway: deploy the repo (Dockerfile is used) and attach a Volume at `/data`, or data is lost on redeploy.
> Replit: import, press Run; for 24/7 publish as Reserved VM. Its published filesystem is not permanent.
> Hosted code is NOT isolated in this mode, so only run code you trust.

> **Latest changes** (these replace the older DuckDNS / nginx / Gmail OTP notes below)
> - Install: `sudo bash scripts/install.sh` (no questions). It prints the panel URL.
> - Panel URL again: `journalctl -u lofi-tunnel | grep trycloudflare`
> - Username + password login, max 2 accounts (`MAX_USERS`). First account is admin.
> - Each running project gets its own Cloudflare link. A VPS reboot gives new links.

# lofi — real code hosting platform

This replaces the earlier browser-only demo. Every action below actually happens on your VPS:
Docker containers run user code, SMTP sends real OTP emails, SQLite persists state across restarts,
and the admin panel reads live data from the database and Docker.

## Why this isn't a claude.ai Artifact anymore

The previous version lived at a `claude.ai/artifact/...` link. Those pages run in a locked-down
sandbox that is only allowed to load scripts from a handful of CDNs — it **cannot** call an API on
your own VPS. There is no way to make a claude.ai-hosted page talk to your backend. So `frontend/index.html`
here is a plain static file that your own nginx serves, right next to the API, on your own domain.

## Architecture

```
Browser ──HTTPS(443)──▶ nginx ──▶ FastAPI backend (127.0.0.1:8000 ONLY, systemd, no root/docker group)
  (duckdns, auto-renewed)            │
                                      ├─ SQLite (/var/lofi/lofi.db) — users, projects, sessions
                                      ├─ docker-socket-proxy (127.0.0.1:2375 ONLY) ──▶ /var/run/docker.sock
                                      │     pinned image, install-identity labels, no network API
                                      │        │
                                      │        └─▶ one container per project, on an isolated
                                      │            installer-owned bridge (ICC off, host INPUT blocked),
                                      │            non-root, cap_drop:ALL, cpu/mem/pids-capped;
                                      │            published ports bind to 127.0.0.1 only
                                      └─ /app/<slug>/ requests are reverse-proxied in-process to
                                         that container's mapped port (api/proxy.py) — no nginx
                                         reload needed per deploy
```

The backend runs directly on the VPS under systemd (not inside Docker), bound to `127.0.0.1` only
— nginx is the only thing that can reach it. It is **not** in the `docker` group and has no path to
`/var/run/docker.sock`; all container operations go through `docker-socket-proxy`, also bound to
`127.0.0.1` only. Its network-management API is disabled; the installer creates and labels the
dedicated network, and project containers cannot reach host services through their bridge.
Published project ports are loopback-only; nginx/backend reverse-proxy routing is the public path.
See **REPORT.md** for remaining Docker API and shared-kernel limitations; this is not a claim that
arbitrary user code is safe to run with zero risk.

## Configuration — automatic, asked once, never in source control

`scripts/install.sh` is idempotent. The **first time** it runs on a fresh VPS it interactively asks
for your Gmail App Password and DuckDNS token (hidden input, never echoed), then writes everything
— those plus a freshly generated `SECRET_KEY` — to `/opt/lofi/backend/.env`, `chmod 600`, owned by
the unprivileged `lofi` system user. Defaults are pre-filled for your values (press Enter to accept):

- Admin email: `sanojrdxw@gmail.com`
- Domain: `lofi-host.duckdns.org`
- SMTP: Gmail (`smtp.gmail.com:587`) — you'll be asked for the Gmail address and an
  [App Password](https://myaccount.google.com/apppasswords) (not your real Gmail password; Google
  requires 2-Step Verification to be on before it will issue one)
- DuckDNS token — from the top of [duckdns.org](https://www.duckdns.org) after you log in

**Every later run** (reinstall, redeploy, server reboot) finds `.env` already there and skips the
prompts entirely — nothing asks for credentials twice. The file is never written to `backend/.env`
inside the git-tracked project folder, never logged, and `.gitignore` excludes `.env` so it can't
land on GitHub by accident. Without SMTP configured, `/api/auth/request-otp` fails with a clear `503` before creating an OTP record rather than pretending to send anything (`backend/app/otp_mail.py`).

When this installer manages DuckDNS itself, its uniquely named `lofi-duckdns-update.timer` refreshes the DNS record every 5 minutes. If `/opt/duckdns/config` already exists, the install reuses that configuration and leaves its existing updater/cron and any generic DuckDNS systemd units untouched.

## Install, upgrade, uninstall — one command each

Targets Ubuntu 22.04, 24.04, and 26.04 LTS. `install.sh` checks `/etc/os-release` and your
`python3` version first and stops with a clear message rather than guessing on anything else; on
an untested-but-Ubuntu release it warns and continues, since the package names used here
(`nginx`, `certbot`, `python3-venv`, Docker's own install script) have been stable across these
releases. `python3-dev`/`build-essential` are installed up front as a defensive measure, in case
a very new default Python on 26.04 doesn't yet have a prebuilt `pydantic-core` wheel available and
pip needs to compile it.

**Install** (fresh VPS, run as root — e.g. `sudo bash scripts/install.sh` from the `administrator`
account on a box like `85.190.99.79`):
```bash
unzip lofi-final.zip && cd lofi-platform
sudo bash scripts/install.sh
```

**Upgrade** (same command — re-running is always safe):
```bash
sudo bash scripts/install.sh
```
`install.sh` is designed to be safely rerun: it recognizes its own already-running `lofi-backend` and
`docker-proxy` (by an installation ID in `/etc/lofi/install-id` plus Docker labels) instead of
treating their occupied ports as conflicts, reuses the saved `.env` without re-prompting, and —
whenever `.env` already exists, meaning this is an upgrade rather than a first install — takes an
automatic safety backup (`lofi-backup`) before changing anything.

**Uninstall** (keeps your backups, your existing `/opt/duckdns` setup, and ports 3000/5643 exactly
as they were):
```bash
sudo /usr/local/sbin/lofi-uninstall
```

### What a single `install.sh` run does

Pre-flight port checks (accepts 8000/2375 only when their listeners match this installation;
never touches 3000/5643), packages, Docker, the restricted docker-socket-proxy (pinned by image
digest, not the mutable `latest` tag), runtime base images, the venv, prompts for secrets **once**
on a true first run, systemd services (enabled **and started**, with a real health-check retry
loop), its Nginx site only when no pre-existing `lofi.conf` exists; it snapshots the original available/enabled state for uninstall and preserves an existing HTTPS configuration on upgrades, HTTPS via
Let's Encrypt **automatically once DNS has propagated** (checked against your server's public IP),
renewal via `certbot.timer`, and a daily backup cron. It ends by running `lofi-validate-config` and
printing a clear pass/fail summary — not a blanket "it works".

### DuckDNS: migrates your existing setup, never replaces it

If `/opt/duckdns/config` already exists (as described for this VPS: updater at
`/opt/duckdns/update.sh`, cron `*/5 * * * * /opt/duckdns/update.sh`), `install.sh` detects it,
reads its `TOKEN=` value straight from that file, and **reuses it instead of prompting you for a
new one** — the value is never printed, logged, or written anywhere except straight into the same
protected `.env` (mode 600) everything else lives in. It also does **not** install a second,
competing updater timer: your existing cron keeps doing that job exactly as it did before. If no
such setup is found, `install.sh` falls back to asking for a DuckDNS token once, the same as
before, and installs its own `lofi-duckdns-update.timer`.

If DNS wasn't ready on the first run, once `dig +short lofi-host.duckdns.org` shows this server's
IP:
```bash
sudo certbot --nginx -d lofi-host.duckdns.org --non-interactive --agree-tos -m sanojrdxw@gmail.com --redirect
```

### Firewall

If `ufw` is active, `install.sh` only **reports** that (and reminds you to allow 80/443) — it
never changes firewall rules itself. Automating that on a remote VPS risks locking you out over
SSH, which is a worse failure than asking you to run one `ufw allow` command yourself.

## VPS checks still required

The local package checks are listed in `REPORT.md`. The following require a real VPS, Docker
daemon, DNS/HTTPS, and configured Gmail/DuckDNS credentials; they have not been verified here:

1. **Register/login** — open the site, enter your email, confirm the OTP email arrives, enter it.
   `curl -i -c c.txt -b c.txt -X POST https://yourdomain/api/auth/request-otp -H 'content-type: application/json' -d '{"email":"you@example.com"}'`
2. **Python deploy** — paste a tiny Flask app (`app.run(host="0.0.0.0", port=int(os.environ["PORT"]))`),
   click Start, confirm `docker ps` on the VPS shows `lofi-<slug>` running, and the `/app/<slug>/` URL responds.
3. **Node deploy** — same with a minimal Express app listening on `process.env.PORT`.
4. **GitHub import** — a small public repo; confirm `requirements.txt`/`package.json` deps are detected
   before you click Start (nothing is installed until then).
5. **Env vars** — set `FOO=bar`, deploy a script that prints `os.environ["FOO"]`, check the logs.
6. **Logs** — open the Logs panel, confirm real stdout/stderr streams over the websocket
   (`wscat -c wss://yourdomain/ws/projects/<id>/logs` with the session cookie also works).
7. **Stop/restart** — stop one project, confirm a second project keeps running (`docker ps`).
8. **Auto-heal** — `docker kill lofi-<slug>` manually; within ~20s it should restart and
   `restart_count` should increment (`auto_heal_loop` in `main.py`).
9. **Refresh persistence** — reload the dashboard; projects and their real status (queried from
   Docker, not cached) should still be there.
10. **Admin** — log in as `ADMIN_EMAIL`, open Admin, confirm it lists real users/projects and that
    suspending a user blocks their next login (`is_suspended` check in `deps.py`).
11. **Limits** — on a free account, try deploying a 4th project; expect HTTP 402 from `limits.py`.
12. **Isolation** — confirm the project port appears as `127.0.0.1:<port>` in `docker inspect`,
    `NETWORKS=0` on the proxy, and the host firewall rule on `br-lofi`. Do not treat Docker as a
    VM boundary; see REPORT.md.

## What's deliberately simplified (said plainly, not hidden)

- **Console commands** are a fixed allow-list (`status`, `packages`, `restart`, `stop`) — per your
  own spec, point 6: *"Do not expose unrestricted VPS root access."* A real shell was not built.
- **Payments are disabled**, as point 9 asks — an admin sets a user's plan to `pro` by hand in the
  admin panel. Wire up Razorpay/Stripe yourself when you're ready; I won't invent a fake checkout.
- **Env vars are stored in SQLite in plaintext**, readable by whoever can read that file on the VPS
  (normal Linux file permissions protect it, same as a `.env` file would be). A real secrets
  manager (Vault, SOPS) is a reasonable next step if you need more than that.
- **Postgres migration**: `DATABASE_URL` already works with any SQLAlchemy URL — point it at
  Postgres and install `psycopg2-binary` when you outgrow SQLite. No schema migration tool
  (Alembic) is wired up yet; `Base.metadata.create_all` only creates missing tables, it won't
  alter existing ones.
- The reverse proxy (`api/proxy.py`) streams ordinary HTTP responses but does **not** forward
  WebSocket traffic from inside a user's own app (e.g. a Socket.IO app they deploy). Hosted app
  responses are sandboxed with an opaque browser origin; dashboard cookies/authorization headers
  are not forwarded, and app cookies are not allowed to modify dashboard cookies. This can limit
  apps that rely on same-origin storage or cookies. WebSocket app proxying is separate work.
- **No per-project disk quota is enforced.** CPU, memory, PID, upload-size, ZIP-expansion, and
  project-count limits exist, but a project can still write enough data to exhaust VPS storage.
- **Container isolation is real but not total** — see REPORT.md for the specific line
  between what's mitigated (no raw docker socket on the backend, no inter-container traffic,
  project code runs as the unprivileged `lofi` UID/GID so the mounted project directory is writable,
  capabilities dropped, resource-capped, every project container and runtime image
  labeled/tagged with this installation's own id so cleanup can never touch another install's
  resources) and what isn't (shared kernel, no gVisor/Firecracker/VM-level sandboxing, no
  user-namespace remapping — deliberately, because enabling it requires restarting the Docker
  daemon host-wide, which would also stop whatever you already run on ports 3000/5643). One named
  residual gap: docker-proxy's `IMAGES=1`+`POST=1` together could in principle allow pulling an
  arbitrary image if the backend were ever tricked into asking for one — nothing in the current
  code path does that (base images are fixed, hardcoded, built once), but it's an architectural
  gap, not a solved one. The `:ro` flag on the Docker socket mount is *not* what restricts the API
  — that's entirely the proxy's allow-list; `:ro` only stops the proxy from replacing the socket
  file itself.

## Configuration validation & backups

```bash
sudo /usr/local/sbin/lofi-validate-config
```
Checks required values, attempts a real SMTP login and DuckDNS update, and checks runtime config.
Those external checks require valid credentials/network access; it does not prove production
readiness.

```bash
sudo /usr/local/sbin/lofi-backup                 # .env + database + project source -> tar.gz, mode 600
sudo /usr/local/sbin/lofi-restore <archive.tgz>   # validates paths, snapshots current state, then restores with rollback
```
A daily backup at 03:00 is scheduled automatically by `install.sh` (root crontab), keeping the
newest 7 archives in `/var/lofi/backups` and pruning older ones. The backup does **not** include
Docker images/containers (those rebuild from `docker/*.Dockerfile` + the project source, which
*is* backed up) — only state that can't be regenerated.

```bash
sudo /usr/local/sbin/lofi-uninstall
```
Stops and removes lofi's own services, containers, network, and nginx site — asks for a typed
`YES` first. Always keeps: `/var/lofi/backups`, `/etc/letsencrypt`, `/opt/duckdns` (if you had an
existing setup), and ports 3000/5643, untouched throughout.

## Project layout

```
backend/app/       config, database, models, security, OTP/SMTP, Docker runner, zip/git safety, detection
backend/api/        auth, projects, admin, websocket logs, the /app/<slug>/ proxy
backend/tests/     focused deployment-safety unit tests
docker/              Dockerfiles for the backend image and the two runtime base images
nginx/               reverse proxy + TLS config
scripts/             install.sh, uninstall.sh, systemd units, duckdns-update.sh, validate-config.sh,
                     backup.sh, restore.sh, protect-host-network.sh (installed to /usr/local/sbin
                     as lofi-validate-config / lofi-backup / lofi-restore / lofi-uninstall /
                     lofi-network-guard by install.sh — invoke them by those names after install)
frontend/            the static dashboard (served by the backend itself, see main.py)
```
