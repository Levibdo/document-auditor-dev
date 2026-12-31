"""Trusted entry point for a bounded Linux PDF parser subprocess."""
from __future__ import annotations

import hashlib
import io
import importlib.metadata
import json
import logging
import resource
import sys

from .isolation import restrict_worker

from .contracts import (
    MAX_FILE_BYTES, MAX_PAGES, MAX_TEXT_CHARS, MAX_VALUE_CHARS,
    WORKER_MEMORY_BYTES, WORKER_TIMEOUT_SECONDS, ExtractionError,
)


def _failure(error: ExtractionError) -> dict:
    return {"error": error.value}


def parse_bytes(data: bytes) -> dict:
    """Only called in the worker, after hard resource limits are applied."""
    if importlib.metadata.version("pypdf") != "7.4.2":
        return _failure(ExtractionError.WORKER_FAILURE)
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if len(data) > MAX_FILE_BYTES:
        return _failure(ExtractionError.FILE_LIMIT)
    if not data.startswith(b"%PDF-"):
        return _failure(ExtractionError.INVALID_PDF)
    try:
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            return _failure(ExtractionError.ENCRYPTED)
        count = len(reader.pages)
        if count > MAX_PAGES:
            return _failure(ExtractionError.PAGE_LIMIT)
        if count < 1:
            return _failure(ExtractionError.INVALID_PDF)
        pages = []
        chars = 0
        for index, page in enumerate(reader.pages, 1):
            text = page.extract_text()
            if not isinstance(text, str):
                return _failure(ExtractionError.INVALID_PDF)
            chars += len(text)
            if chars > MAX_TEXT_CHARS:
                return _failure(ExtractionError.TEXT_LIMIT)
            pages.append({"page": index, "text": text})
        metadata = reader.metadata
        def bounded_metadata(key: str) -> str | None:
            if metadata is None:
                return None
            value = metadata.get(key)
            # Do not coerce arbitrary PDF objects or resolve extra data.
            return str(value) if isinstance(value, str) and len(value) <= MAX_VALUE_CHARS else None
        return {
            "digest": hashlib.sha256(data).hexdigest(),
            "pages": pages,
            "title": bounded_metadata("/Title"),
            "author": bounded_metadata("/Author"),
        }
    except MemoryError:
        return _failure(ExtractionError.RESOURCE_LIMIT)
    except (PdfReadError, ValueError, TypeError, KeyError, IndexError, OSError):
        return _failure(ExtractionError.INVALID_PDF)
    except Exception:
        # Parser/library implementation exceptions must not leak data or traceback.
        return _failure(ExtractionError.WORKER_FAILURE)


def main() -> None:
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (WORKER_MEMORY_BYTES, WORKER_MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (WORKER_TIMEOUT_SECONDS, WORKER_TIMEOUT_SECONDS))
        restrict_worker()
        logging.disable(logging.CRITICAL)
        data = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
        result = parse_bytes(data)
        sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        sys.stdout.flush()
    except MemoryError:
        sys.stdout.write('{"error":"resource_limit"}')
    except Exception:
        sys.stdout.write('{"error":"worker_failure"}')


if __name__ == "__main__":
    main()
