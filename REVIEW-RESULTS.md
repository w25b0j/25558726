# LOFI Hosting New GUI — three-pass review (2026-12-18)

## Overall verdict
**Not yet verified as fully working or production-ready. Do not deploy blindly.**
This is a source/package review, not a live VPS test. No application source logic was changed in this review because no specific runtime defect was reproduced with sufficient evidence.

## Pass 1 — package and hygiene
- ZIP archive integrity: PASS (`testzip()` returned no corrupt member).
- Project layout contains frontend, FastAPI backend, Docker runtime Dockerfiles, Nginx template, installer, backup/restore, validation and network guard scripts.
- No `.env` or obvious live credential file was found in the archive.
- Removed generated Python `__pycache__`, `.pyc`, and pytest cache artifacts from this reviewed package. These are not source deliverables and should be generated on the target host.
- Original application files retained unchanged.

## Pass 2 — syntax and static checks
- Python `compileall`: PASS.
- `bash -n` on all 7 shipped shell scripts: PASS.
- Frontend inline JavaScript `node --check` with Node 22: PASS.
- ZIP integrity after repackaging: PASS.
- Full pytest collection in this audit environment: BLOCKED because the Docker Python SDK (`docker.errors`) is not installed. A later attempt with a minimal temporary stub did not complete within the execution window; therefore no pytest pass count is claimed here.
- Browser/Chromium rendering and Android device checks: NOT RUN.

## Pass 3 — architecture, security and deployment readiness
The package includes a real FastAPI backend and Docker-based project runner; it is not just a static GUI. However, the following remain unverified or are known limitations:

1. Docker API proxy still grants high-impact container operations (`CONTAINERS=1`, `POST=1`, `DELETE=1`). A compromised backend could misuse container creation options.
2. Project containers share the host kernel; no gVisor, Firecracker, or microVM isolation is configured. Do not treat this as hardened execution for hostile public workloads.
3. No per-project disk quota is enforced; storage exhaustion remains possible.
4. Project network egress is not restricted.
5. Hosted `/app/<slug>/` proxy is HTTP-only and does not proxy WebSockets for hosted user applications.
6. Rate limiting is in-process and intended for the single-worker deployment.
7. SQLite `Base.metadata.create_all()` does not migrate existing columns. A schema change may require a deliberate migration; preserve and inspect the existing database before upgrade.
8. Project environment variables are stored in plaintext in SQLite. Database file permissions reduce local exposure but do not encrypt these values.
9. Payments are not implemented; plan changes are manual through admin controls.
10. `running` indicates the application process launched; it is not a full application readiness probe.
11. Real Docker builds, pip/npm inside containers, Gmail OTP, public HTTPS, certificate renewal, reboot recovery, restore, multi-user authorization and Android browser layout have not been tested against the target VPS.

## Existing VPS deployment cautions
- Preserve `/opt/lofi/backend/.env`, `/var/lofi/lofi.db`, `/var/lofi/projects`, `/opt/duckdns/config`, and current TLS certificates.
- Keep a separate rollback copy of the old code before replacement.
- Deploy frontend and backend as a coordinated release; copying only the HTML is insufficient.
- Check database schema compatibility before replacing backend code.
- Preserve unrelated listeners on ports 3000 and 5643.
- Keep Docker API proxy bound to loopback and retain existing installation-specific network/firewall protections.
- Do not expose this as hardened multi-tenant hosting for arbitrary untrusted users until the isolation limitations are addressed.

## Final verdict
**Package is syntactically clean, but end-to-end working status is UNKNOWN.**
The reviewed ZIP is suitable for staging and controlled VPS validation, not for claiming production readiness. Required next step is a staged deployment with backups and live tests on the actual VPS.
