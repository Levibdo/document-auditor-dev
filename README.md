# Document Auditor

**v0.1.0 — portfolio MVP.** Bounded PDF extraction, deterministic comparison, local browser UI and JSON export; validated on Linux Mint with synthetic documents.

Manual comparison of revised PDF documents is time-consuming and can overlook missing fields and altered values. This portfolio MVP compares two explicitly selected, locally processed text PDFs of the same fictional technical document, flag discrepancies, and provide page-level evidence. It is an assistive review tool, not a legal, regulatory, or quality approval system.

## Implemented scope
- Bounded PDF text and metadata extraction with 1-based page references.
- Explicit field schema and deterministic comparison of a reference and candidate revision.
- Missing, changed, ambiguous and invalid fields, alongside equal values and informational revision changes.
- Local read-only results and downloadable structured JSON, with no server-side document storage.
- Synthetic fixtures, automated tests, and manual Linux Mint validation.

See [requirements](docs/requirements.md), [synthetic cases](fixtures/cases.json) and [development plan](docs/development-plan.md).

Python 3.12; pypdf 7.4.2 is pinned with the official wheel hash. See [architecture](docs/architecture.md).

Verification of contracts, synthetic PDF extraction and comparison:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --require-hashes -r requirements.lock
.venv/bin/python -m unittest discover -s tests -v
```

The extractor returns typed page text or an explicit error; a document with unreadable pages is incomplete. The worker has hard CPU/address-space limits and a bounded parent transport. This is not a complete sandbox; the Compose runtime adds least privilege and a dedicated network with host-loopback port mapping. System libseccomp blocks new sockets and outbound connects in the listener and additionally blocks process creation in the parser. The domain preserves each occurrence and page, including duplicates; invalid or incomplete fields never produce a definitive clean result. A valid revision-only change is informational. Different valid document IDs are incompatible. See below for the isolated local demo.

No OCR, semantic AI review, signature verification, generic layout analysis, image comparison, or compliance certification in the MVP. Scanned, unreadable and unsupported documents require manual review. No real or company documents may be uploaded to cloud or committed. Development was AI-assisted, with owner-led local validation and review.

## Local demo (Linux, Docker Compose)

Check that port 18008 and a Docker network are available before starting; do not stop unrelated services. From the repository:

```bash
docker compose config -q
docker compose up -d --build --wait
docker compose ps
```

Type `http://127.0.0.1:18008/` directly in the browser (no query string). Select two synthetic PDFs in reference/candidate order. The browser sends their bytes only to the local server; it clears file inputs after each attempt. The six-field result shows raw field values and page numbers (up to 20 occurrences per side/field on screen; all bounded evidence in the JSON). Download creates a local file named `document-audit.json`. The report contains extracted field values and SHA-256 fingerprints: handle it as sensitive if you ever use authorized real documents. No original names, full page text or PDF metadata are included. Clear removes the current browser result; a deliberately saved download remains on disk.

```bash
docker compose stop
```

No volume, host mount, public service, authentication, or persistence is required. The native development command `.venv/bin/python -m document_auditor.web` binds only to 127.0.0.1:18008; Linux requires the system libseccomp.so.2; do not install anything globally for this project. Prefer Compose for validation. The server is deliberately single-request and not suitable for production or arbitrary untrusted PDFs.

The CI tests compare in-memory generated PDFs in Chromium and verify container policy. The CI separately checks Python dependencies, the built container image, real synthetic PDF comparisons, and the browser interface.

### Synthetic demo fixtures

Generate five original PDFs using only the standard library in a new private
directory outside the repository (never use real documents):

```bash
python3 scripts/generate_demo.py "$HOME/.config/portfolio/document-auditor/synthetic-demo"
```

Compare `reference.pdf` with each candidate. Equal: no review; changed: storage
condition requires review, revision is informational; missing or unreadable:
incomplete and manual review required. The generator refuses nonempty directories
and existing files. No synthetic binaries are committed.

## Verification and limitations

The reviewed development snapshot passed 57 automated tests, 12 end-to-end
synthetic PDF scenarios and a Chromium browser smoke test. All four manual
comparison scenarios passed on Linux Mint 22.2, including JSON export, clearing,
reload, unchanged input digests, local access and worker socket denial.
See [validation and release notes](docs/release-readiness.md). The workflows in
this repository independently repeat the automated checks.

Future work may include additional schemas and carefully reviewed OCR or
layout extraction. They are not implemented. This is a local educational
review aid, not a production service or a complete security sandbox.

## License

Project source: [MIT](LICENSE). External dependencies retain their own
licenses; see [third-party notices](docs/third-party.md). This is a source-only
distribution, not an image or dependency bundle.
