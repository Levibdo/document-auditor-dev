"""Validated data crossing the extraction boundary.

The parser is deliberately not imported by this module.
"""
from dataclasses import dataclass, field
from enum import StrEnum
import re

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAGES = 50
MAX_TEXT_CHARS = 500_000
MAX_VALUE_CHARS = 1_000
WORKER_TIMEOUT_SECONDS = 15
WORKER_MEMORY_BYTES = 256 * 1024 * 1024
MAX_CONCURRENT_AUDITS = 1
FIELD_NAMES = (
    "Document ID", "Revision", "Title", "Effective Date",
    "Material Code", "Storage Condition",
)


class ExtractionError(StrEnum):
    INVALID_PDF = "invalid_pdf"
    ENCRYPTED = "encrypted"
    FILE_LIMIT = "file_limit"
    PAGE_LIMIT = "page_limit"
    TEXT_LIMIT = "text_limit"
    TIME_LIMIT = "time_limit"
    RESOURCE_LIMIT = "resource_limit"
    WORKER_FAILURE = "worker_failure"


@dataclass(frozen=True, slots=True)
class PageText:
    page: int
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.page) is not int or not 1 <= self.page <= MAX_PAGES:
            raise ValueError("invalid page number")
        if not isinstance(self.text, str) or len(self.text) > MAX_TEXT_CHARS:
            raise ValueError("invalid page text")

    @property
    def readable(self) -> bool:
        return bool(self.text.strip())


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    """Successful parse, which may still contain unreadable pages."""
    digest: str = field(repr=False)
    pages: tuple[PageText, ...] = field(repr=False)
    title: str | None = field(default=None, repr=False)
    author: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.digest, str) or not re.fullmatch(r"[0-9a-f]{64}", self.digest):
            raise ValueError("invalid digest")
        if not isinstance(self.pages, tuple) or not 1 <= len(self.pages) <= MAX_PAGES:
            raise ValueError("invalid page collection")
        if any(not isinstance(p, PageText) for p in self.pages):
            raise ValueError("invalid page item")
        if tuple(p.page for p in self.pages) != tuple(range(1, len(self.pages) + 1)):
            raise ValueError("pages must be complete and sequential")
        if sum(len(p.text) for p in self.pages) > MAX_TEXT_CHARS:
            raise ValueError("document text limit exceeded")
        for metadata in (self.title, self.author):
            if metadata is not None and (
                not isinstance(metadata, str) or len(metadata) > MAX_VALUE_CHARS
            ):
                raise ValueError("invalid metadata")

    @property
    def unreadable_pages(self) -> tuple[int, ...]:
        return tuple(p.page for p in self.pages if not p.readable)

    @property
    def text_complete(self) -> bool:
        """Only text availability, not field or document conformance."""
        return not self.unreadable_pages


@dataclass(frozen=True, slots=True)
class ExtractionFailure:
    error: ExtractionError

    def __post_init__(self) -> None:
        if not isinstance(self.error, ExtractionError):
            raise ValueError("unknown extraction error")


ExtractionResult = ExtractedDocument | ExtractionFailure
