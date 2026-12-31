# Architecture and implementation boundaries

Status: v0.1.0 MVP. Bounded extraction, domain comparison, local UI, report and container controls implemented and validated.

## Runtime design

The trusted orchestrator receives exactly two explicitly selected files as bytes, validates size and roles, and runs **one parser process per document**, sequentially. The domain operates only on validated extraction contracts; it does not import pypdf or UI libraries.

1. **Input boundary**: enforce 10 MiB/file before full buffering, accept exactly two PDFs, reject other actions and Origin/Host mismatches; fixed download filename.
2. **Extraction**: subprocess runs pypdf 7.4.2, strict reading with no crypto/image extras. It rejects encrypted/malformed/oversized PDFs. Use only page text and optional title/author, never evaluate actions, inspect attachments, follow links, use form fields or run OCR. SHA-256 calculated from original bytes. No user-controlled paths. Return page text with page number, or an enum failure, never a raw exception.
3. **Domain**: extract the six declared line-start labels, retain raw value/page evidence for each occurrence, validate according to RF03–05 and compare fixed-order field states. Non-readable pages, missing/ambiguous/invalid fields, or incompatible identity must prevent a definitive clean result.
4. **Report**: deterministic JSON and escaped human-readable results; no entire page text or original metadata by default. No persistent database or permanent document copy. No telemetry.
5. **UI**: loopback only, explicit request validation; the Python standard-library HTTP server avoids a third-party web framework. No external service; no claim of production readiness.

## Isolation controls

- Linux worker performs bounded input read and sets hard address-space and CPU limits before parser import/processing (target 256 MiB address space, 15 s wall time enforced by parent, CPU limit no higher than wall-clock target). No subprocess shell, no inherited sensitive environment or filesystem paths. Parent terminates failed/timed-out child, bounds stdout/stderr and verifies the returned data against the contract. Invalid or truncated output becomes worker_failure, never success.
- Use length-bounded structured transport, at most 50 pages, 500,000 extracted characters/document, 1,000 characters per metadata or individual field. A parser could allocate memory before returning text, so the physical worker limit is mandatory, not just an after-the-fact text check.
- Container: non-root, read-only root filesystem, capabilities dropped, no-new-privileges, dedicated bridge and mandatory application syscall filters (see below); no host mounts or access to Docker socket. A subprocess/resource limit alone is not a security sandbox. Verify network restrictions and resource behavior in integration and on Linux Mint. 
- Confirm temporary-data cleanup and do not log document content, names, paths, hashes, or metadata. Only safe error categories. No real documents in CI or Git.

## Dependency decision (2026-12-31)

pypdf 7.4.2: pure Python, BSD-3-Clause, Python >=3.10. Chosen rather than the older cloud-installed 6.21.4: upstream advisories GHSA-rv89-cpj4-746j and GHSA-q6rc-4jr6-xr5p identify memory consumption issues fixed by 7.4.2 and 7.3.1. Release wheel is hash-locked from PyPI provenance. The runtime installs only the wheel without extras; verify package metadata, pip check and pip-audit in CI. This reduces known risk but does not make arbitrary PDFs safe. Repeat review before release and include license text if distributing.

Sources: https://pypi.org/project/pypdf/7.4.2/ ; https://github.com/py-pdf/pypdf/security/advisories/GHSA-rv89-cpj4-746j ; https://github.com/py-pdf/pypdf/security/advisories/GHSA-q6rc-4jr6-xr5p

## Current executable verification

The contracts module is pure Python. Unit tests exercise page numbering, aggregate text limit, digest format, unreadable page state, failure model, metadata bound and repr privacy. CI runs on Python 3.12, verifies the pinned parser and its license and scans known dependency advisories. The extraction suite exercises real generated text/image-only PDFs, encrypted and malformed files, page limits, metadata and transport time/output caps on the pinned version. No real documents are read. Review-tool dependencies are separate from runtime; the authored source is MIT licensed.


## Comparison contract

The pure domain accepts only typed extraction results, never PDF bytes, filenames or metadata as field evidence. Labels match exactly at line start with ASCII case-insensitive spelling and a colon; only CR/LF separate lines. Raw evidence includes the full substring after the colon (including surrounding spaces), page number, length and a truncation flag. Values over 1,000 characters retain a bounded prefix and are invalid (duplicates remain ambiguous regardless of validity); no truncated value is normalized. Surrounding whitespace is trimmed for validation. Text collapses whitespace and uses NFC without case folding, translation or punctuation rewriting; non-whitespace control/surrogate characters are invalid.

Per-side states remain separate. Ambiguous takes precedence over invalid, then missing, then equality/change. Only a valid changed Revision has informational severity. An unchanged valid revision with another changed field is an explicit flag. Compatibility is true only for identical valid Document IDs, false for different valid IDs, otherwise unknown. A definitive result requires complete readable pages, compatible identity and six valid fields on both sides; it can still contain review findings. A failed extraction yields no field findings, explicit side error and required review. This is schema validation, not compliance approval. The result omits entire page text, filenames and metadata; repr hides raw values and digests. The report/UI layer must still escape all evidence and enforce response bounds.

Domain tests cover all twelve synthetic manifest scenarios using typed extraction results, plus boundary formats, duplicate provenance, precedence, privacy, invalid control characters and deterministic equality. Two integration tests generate actual PDFs and exercise extraction through comparison on the pinned parser. No new runtime dependency.

## Local interface and report

Runtime has no third-party web framework: Python HTTPServer processes one request at a time. It binds only loopback natively, or the container interface with a fixed loopback-only host mapping. Strict Host/Origin allowlist, no CORS/preflight support, no transfer encoding, no Expect, single Content-Length, exact API path. Browser posts a four-byte big-endian reference length followed by the two byte sequences (no filenames). Body is limited to two 10 MiB files plus framing; sizes and Content-Type are checked before buffering. A shared 10-second absolute header/upload deadline and a bounded response phase protect against slow clients, not general denial of service. No persistent report endpoint; the response is JSON with a fixed attachment name, no-store and restrictive CSP. The browser uses textContent only and limits on-screen evidence to 20 occurrences per side/field, retaining every bounded occurrence in JSON. Download is an explicit local browser action. JSON schema v1 contains role, digest for both original inputs including rejected PDFs, side error/completeness, ordered findings, summary counts and limitations; only field evidence, never filenames, metadata or entire page text. A 16 MiB response ceiling fails closed. No logs of requests, file contents or hashes.

Compose adds non-root UID/GID 10001, read-only filesystem, no capabilities, no-new-privileges, resource/PID ceilings, no mounts or volumes, dedicated IPv4 bridge network and host loopback mapping. A first CI run demonstrated that an internal-only bridge did not publish the host port. Instead the listener binds first, then loads a mandatory libseccomp filter denying new socket creation, connect and io_uring setup; the filter is inherited by subprocesses. The listening/accepted sockets remain usable for inbound HTTP. The Linux parser subprocess loads a mandatory system libseccomp syscall deny filter before parsing (socket creation/connect/send, process creation/exec and io_uring setup); filter failure becomes worker_failure. This complements parent transport and hard CPU/address-space limits. The dedicated presentation bridge has a default route; prevention of outbound application sockets depends on the mandatory listener/worker syscall filters, not the routing table. A new process launched separately by a Docker administrator is outside the application filter. The whole container still requires host trust. It is not a complete exploit sandbox. The OS package and image review is repeated in CI; see the release notes.
