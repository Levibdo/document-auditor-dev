# Validation and release notes — v0.1.0

## Reviewed development snapshot (2026-12-31)

- 57 automated tests passed; 12 synthetic PDF scenarios exercised through the
  real container HTTP API; Chromium browser smoke test passed.
- Dependency audit and image scan passed on the reviewed build: 40 inventoried
  packages and no known vulnerabilities reported by Trivy at that time.
  Scans are point-in-time results, not a guarantee of security.
- Linux Mint 22.2 manual validation: equal, changed, missing, unreadable PDFs;
  JSON exports, clearing and reload. All five input digests remained unchanged.
- Loopback HTTP 200, unauthorized Host and Origin HTTP 403, parser socket
  denial (EPERM), non-root UID/GID, read-only root, dropped capabilities,
  no-new-privileges and no mounts. Container stopped and port released.

## Reproduce the local check

Follow the README with original synthetic material only. Verify port 18008
is free; do not stop unrelated services. Generate fixtures in a new directory
outside the repository. Compare each candidate against the reference.
Confirm the results, page evidence and JSON download, then clear/reload.
Stop only this Compose project using `docker compose stop`.

## Scope and release boundary

Source only: no real documents, user downloads, local screenshots, images,
dependency binaries or private development history. The checks are repeated
by this repository's CI. The tool is not a legal or quality approval system,
nor a production service or full exploit sandbox. No OCR, semantic analysis,
generic layouts or image comparison. The bridge has a route; mandatory
application syscall filters restrict new outbound sockets, not every process
a Docker administrator might launch.
