"""Deterministic comparison of six explicitly supported label/value fields."""
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
import re
import unicodedata

from .contracts import (
    FIELD_NAMES, MAX_VALUE_CHARS, ExtractedDocument, ExtractionError,
    ExtractionFailure, ExtractionResult,
)

_LABEL = re.compile(
    r"^(" + "|".join(re.escape(name) for name in FIELD_NAMES) + r"):(.*)$",
    re.ASCII | re.IGNORECASE,
)
_NAMES = {name.lower(): name for name in FIELD_NAMES}
_CODE = re.compile(r"[A-Z0-9][A-Z0-9-]{0,39}")
_REVISION = re.compile(r"[0-9]{1,6}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NormalizedValue = str | int


class FieldState(StrEnum):
    VALID = "valid"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    INVALID = "invalid"


class FindingStatus(StrEnum):
    EQUAL = "equal"
    CHANGED = "changed"
    MISSING_REFERENCE = "missing_reference"
    MISSING_CANDIDATE = "missing_candidate"
    MISSING_BOTH = "missing_both"
    AMBIGUOUS = "ambiguous"
    INVALID = "invalid"


class Severity(StrEnum):
    NONE = "none"
    INFORMATIONAL = "informational"
    REVIEW = "review"


@dataclass(frozen=True, slots=True)
class Occurrence:
    page: int
    raw: str = field(repr=False)
    raw_length: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class FieldValue:
    state: FieldState
    occurrences: tuple[Occurrence, ...] = field(repr=False)
    normalized: NormalizedValue | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Finding:
    name: str
    status: FindingStatus
    severity: Severity
    reference: FieldValue = field(repr=False)
    candidate: FieldValue = field(repr=False)


@dataclass(frozen=True, slots=True)
class DocumentStatus:
    digest: str | None = field(repr=False)
    unreadable_pages: tuple[int, ...]
    error: ExtractionError | None = None


@dataclass(frozen=True, slots=True)
class Comparison:
    reference: DocumentStatus
    candidate: DocumentStatus
    findings: tuple[Finding, ...] = field(repr=False)
    compatible: bool | None
    definitive_result: bool
    review_required: bool
    unchanged_revision_changed_content: bool


def _normalize(name: str, raw: str) -> NormalizedValue | None:
    value = raw.strip()
    if name in ("Document ID", "Material Code"):
        return value if _CODE.fullmatch(value) else None
    if name == "Revision":
        return int(value) if _REVISION.fullmatch(value) else None
    if name == "Effective Date":
        if not _DATE.fullmatch(value):
            return None
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    # Reject non-whitespace control/surrogate characters rather than hiding them.
    if any(unicodedata.category(c) in {"Cc", "Cs"} and not c.isspace() for c in value):
        return None
    normalized = unicodedata.normalize("NFC", " ".join(value.split()))
    return normalized if len(normalized) <= MAX_VALUE_CHARS else None


def _field_value(name: str, occurrences: list[Occurrence]) -> FieldValue:
    evidence = tuple(occurrences)
    if len(evidence) > 1:
        return FieldValue(FieldState.AMBIGUOUS, evidence)
    if not evidence:
        return FieldValue(FieldState.MISSING, evidence)
    occurrence = evidence[0]
    if occurrence.truncated:
        return FieldValue(FieldState.INVALID, evidence)
    if not occurrence.raw.strip():
        return FieldValue(FieldState.MISSING, evidence)
    normalized = _normalize(name, occurrence.raw)
    if normalized is None:
        return FieldValue(FieldState.INVALID, evidence)
    return FieldValue(FieldState.VALID, evidence, normalized)


def extract_fields(document: ExtractedDocument) -> tuple[FieldValue, ...]:
    """Read only line-start ASCII labels; never guess from metadata or tables.

    Evidence is in original page/line order. Oversized raw values retain only
    the bounded prefix, original length and truncation flag; never normalize them.
    """
    if not isinstance(document, ExtractedDocument):
        raise TypeError("expected successful document extraction")
    occurrences: dict[str, list[Occurrence]] = {name: [] for name in FIELD_NAMES}
    for page in document.pages:
        # Treat only actual CR/LF as line delimiters, not embedded control chars.
        for line in page.text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            match = _LABEL.fullmatch(line)
            if match:
                name, raw = _NAMES[match[1].lower()], match[2]
                occurrences[name].append(Occurrence(
                    page.page, raw[:MAX_VALUE_CHARS], len(raw), len(raw) > MAX_VALUE_CHARS,
                ))
    return tuple(_field_value(name, occurrences[name]) for name in FIELD_NAMES)


def _compare_field(name: str, reference: FieldValue, candidate: FieldValue) -> Finding:
    states = (reference.state, candidate.state)
    if FieldState.AMBIGUOUS in states:
        status = FindingStatus.AMBIGUOUS
    elif FieldState.INVALID in states:
        status = FindingStatus.INVALID
    elif states == (FieldState.MISSING, FieldState.MISSING):
        status = FindingStatus.MISSING_BOTH
    elif reference.state == FieldState.MISSING:
        status = FindingStatus.MISSING_REFERENCE
    elif candidate.state == FieldState.MISSING:
        status = FindingStatus.MISSING_CANDIDATE
    elif reference.normalized == candidate.normalized:
        status = FindingStatus.EQUAL
    else:
        status = FindingStatus.CHANGED
    severity = (
        Severity.NONE if status == FindingStatus.EQUAL
        else Severity.INFORMATIONAL if name == "Revision" and status == FindingStatus.CHANGED
        else Severity.REVIEW
    )
    return Finding(name, status, severity, reference, candidate)


def _document_status(result: ExtractionResult) -> DocumentStatus:
    if isinstance(result, ExtractionFailure):
        return DocumentStatus(None, (), result.error)
    if isinstance(result, ExtractedDocument):
        return DocumentStatus(result.digest, result.unreadable_pages)
    raise TypeError("expected extraction result")


def compare_documents(reference: ExtractionResult, candidate: ExtractionResult) -> Comparison:
    """Compare successful parses or return an explicit non-definitive failure.

    A definitive result is complete for the schema, not approval of the PDF.
    Only revision changes are informational; unsupported or incomplete input
    always requires manual review. Identity is unknown if its fields are invalid.
    """
    left, right = _document_status(reference), _document_status(candidate)
    if not isinstance(reference, ExtractedDocument) or not isinstance(candidate, ExtractedDocument):
        return Comparison(left, right, (), None, False, True, False)

    findings = tuple(
        _compare_field(name, a, b)
        for name, a, b in zip(FIELD_NAMES, extract_fields(reference), extract_fields(candidate), strict=True)
    )
    identity = findings[0]
    compatible = (
        identity.status == FindingStatus.EQUAL
        if identity.status in (FindingStatus.EQUAL, FindingStatus.CHANGED)
        else None
    )
    definitive = (
        compatible is True
        and reference.text_complete and candidate.text_complete
        and all(f.status in (FindingStatus.EQUAL, FindingStatus.CHANGED) for f in findings)
    )
    unchanged_revision_changed_content = (
        findings[1].status == FindingStatus.EQUAL
        and any(f.status == FindingStatus.CHANGED for f in findings if f.name != "Revision")
    )
    review = not definitive or any(f.severity == Severity.REVIEW for f in findings)
    return Comparison(left, right, findings, compatible, definitive, review, unchanged_revision_changed_content)
