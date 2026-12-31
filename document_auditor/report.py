"""Explicit versioned report contract; no filenames, metadata or full page text."""
from collections import Counter
import hashlib
import json

from .comparison import Comparison, FindingStatus, FieldValue, DocumentStatus
from .contracts import MAX_FILE_BYTES, MAX_PAGES, MAX_TEXT_CHARS, MAX_VALUE_CHARS

SCHEMA_VERSION = 1
MAX_REPORT_BYTES = 16 * 1024 * 1024
DOWNLOAD_NAME = "document-audit.json"


class ReportLimitError(ValueError):
    pass


def _document(status: DocumentStatus, data: bytes, role: str) -> dict:
    digest = hashlib.sha256(data).hexdigest()
    if status.digest is not None and status.digest != digest:
        raise ValueError("report input mismatch")
    return {
        "role": role, "sha256": digest,
        "error": status.error.value if status.error else None,
        "unreadable_pages": list(status.unreadable_pages),
        "text_complete": status.error is None and not status.unreadable_pages,
    }


def _value(value: FieldValue) -> dict:
    return {
        "state": value.state.value, "normalized": value.normalized,
        "occurrences": [
            {"page": e.page, "raw": e.raw, "raw_length": e.raw_length, "truncated": e.truncated}
            for e in value.occurrences
        ],
    }


def encode_report(comparison: Comparison, reference: bytes, candidate: bytes) -> bytes:
    """Stable order and JSON encoding; fail closed rather than omit findings."""
    counts = Counter(f.status for f in comparison.findings)
    data = {
        "schema_version": SCHEMA_VERSION,
        "reference": _document(comparison.reference, reference, "reference"),
        "candidate": _document(comparison.candidate, candidate, "candidate"),
        "compatible": comparison.compatible,
        "definitive_result": comparison.definitive_result,
        "review_required": comparison.review_required,
        "unchanged_revision_changed_content": comparison.unchanged_revision_changed_content,
        "counts": {status.value: counts[status] for status in FindingStatus},
        "findings": [
            {"field": f.name, "status": f.status.value, "severity": f.severity.value,
             "reference": _value(f.reference), "candidate": _value(f.candidate)}
            for f in comparison.findings
        ],
        "limitations": {
            "scope": "Six line-start labels only; no OCR, layout or compliance approval.",
            "max_file_bytes": MAX_FILE_BYTES, "max_pages": MAX_PAGES,
            "max_text_chars": MAX_TEXT_CHARS, "max_value_chars": MAX_VALUE_CHARS,
        },
    }
    raw = json.dumps(data, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(raw) > MAX_REPORT_BYTES:
        raise ReportLimitError("report limit exceeded")
    return raw
