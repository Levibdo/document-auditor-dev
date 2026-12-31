"""Parent-side bounded transport and validation for Linux PDF extraction."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time

from .contracts import (
    MAX_FILE_BYTES, MAX_PAGES, MAX_TEXT_CHARS, MAX_VALUE_CHARS, WORKER_TIMEOUT_SECONDS,
    ExtractedDocument, ExtractionError, ExtractionFailure, ExtractionResult, PageText,
)

# JSON ensure_ascii=True may encode a Unicode supplementary character in 12 bytes.
MAX_REPLY_BYTES = (MAX_TEXT_CHARS + 2 * MAX_VALUE_CHARS) * 12 + 8_192
_CHUNK = 65_536
_ENTRY = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from document_auditor.worker import main; main()"
)


def _decode_reply(raw: bytes, digest: str) -> ExtractionResult:
    try:
        msg = json.loads(raw)
        if not isinstance(msg, dict):
            raise ValueError
        if set(msg) == {"error"}:
            return ExtractionFailure(ExtractionError(msg["error"]))
        if set(msg) != {"digest", "pages", "title", "author"}:
            raise ValueError
        if (msg["digest"] != digest or not isinstance(msg["pages"], list)
                or not 1 <= len(msg["pages"]) <= MAX_PAGES):
            raise ValueError
        pages = []
        for item in msg["pages"]:
            if not isinstance(item, dict) or set(item) != {"page", "text"}:
                raise ValueError
            pages.append(PageText(item["page"], item["text"]))
        return ExtractedDocument(digest, tuple(pages), msg["title"], msg["author"])
    except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
        return ExtractionFailure(ExtractionError.WORKER_FAILURE)


def _transport(process: subprocess.Popen, data: bytes, deadline: float) -> bytes | ExtractionFailure:
    """Pump pipes without buffering unbounded output or blocking on stdin."""
    assert process.stdin is not None and process.stdout is not None
    cursor = 0
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        for stream, event in ((process.stdin, selectors.EVENT_WRITE), (process.stdout, selectors.EVENT_READ)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, event)
        while selector.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                return ExtractionFailure(ExtractionError.TIME_LIMIT)
            if not (events := selector.select(left)):
                return ExtractionFailure(ExtractionError.TIME_LIMIT)
            for key, event in events:
                stream = key.fileobj
                if event == selectors.EVENT_WRITE:
                    try:
                        cursor += os.write(stream.fileno(), data[cursor:cursor + _CHUNK])
                    except BrokenPipeError:
                        selector.unregister(stream)
                        stream.close()
                        continue
                    except BlockingIOError:
                        continue
                    if cursor == len(data):
                        selector.unregister(stream)
                        stream.close()
                else:
                    try:
                        part = os.read(stream.fileno(), _CHUNK)
                    except BlockingIOError:
                        continue
                    if not part:
                        selector.unregister(stream)
                        stream.close()
                    else:
                        if len(output) + len(part) > MAX_REPLY_BYTES:
                            return ExtractionFailure(ExtractionError.RESOURCE_LIMIT)
                        output.extend(part)
    return bytes(output)


def extract_pdf(data: bytes) -> ExtractionResult:
    """Return bounded text, partial text or a safe typed error. Linux only."""
    if not isinstance(data, bytes) or not data.startswith(b"%PDF-"):
        return ExtractionFailure(ExtractionError.INVALID_PDF)
    if len(data) > MAX_FILE_BYTES:
        return ExtractionFailure(ExtractionError.FILE_LIMIT)
    if sys.platform != "linux":
        return ExtractionFailure(ExtractionError.WORKER_FAILURE)
    deadline = time.monotonic() + WORKER_TIMEOUT_SECONDS
    root = str(Path(__file__).resolve().parent.parent)
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", _ENTRY, root],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            cwd=root, close_fds=True,
        ) as child:
            try:
                reply = _transport(child, data, deadline)
                if isinstance(reply, ExtractionFailure):
                    return reply
                try:
                    code = child.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    return ExtractionFailure(ExtractionError.TIME_LIMIT)
                if code != 0:
                    error = ExtractionError.RESOURCE_LIMIT if code in (
                        -signal.SIGKILL, -signal.SIGXCPU,
                    ) else ExtractionError.WORKER_FAILURE
                    return ExtractionFailure(error)
                return _decode_reply(reply, hashlib.sha256(data).hexdigest())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
    except (OSError, ValueError):
        return ExtractionFailure(ExtractionError.WORKER_FAILURE)
