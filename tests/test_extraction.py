import hashlib
import importlib.metadata
import io
import sys
import unittest
from unittest.mock import patch

from document_auditor.contracts import (
    MAX_FILE_BYTES, MAX_PAGES, ExtractedDocument, ExtractionError, ExtractionFailure,
)
from document_auditor.extraction import _decode_reply, extract_pdf

DIGEST = "a" * 64


def synthetic_pdf(texts: list[str]) -> bytes:
    """Small deterministic original PDF fixture, no third-party assets."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + b" ".join(
            f"{4 + 2*i} 0 R".encode() for i in range(len(texts))
        ) + f"] /Count {len(texts)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(texts):
        stream = (
            b"BT /F1 12 Tf 40 100 Td (" + text.encode("ascii").replace(
                b"\\", b"\\\\"
            ).replace(b"(", b"\\(").replace(b")", b"\\)") + b") Tj ET"
        ) if text else b"q 1 0 0 1 40 100 cm BI /W 1 /H 1 /CS /G /BPC 8 ID \x80 EI Q"
        objects.extend((
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 3 0 R >> >> /Contents {5+2*i} 0 R >>".encode(),
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
        ))
    objects.append(b"<< /Title (Synthetic example) /Author (Synthetic fixture) >>")
    raw = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(raw))
        raw.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(raw)
    raw.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        raw.extend(f"{offset:010} 00000 n \n".encode())
    raw.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R /Info {len(objects)} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(raw)


class ReplyTests(unittest.TestCase):
    def test_bad_reply(self):
        for raw in (
            b"not json", b"[]", b'{"digest":"wrong","pages":[],"title":null,"author":null}',
            b'{"error":"unknown"}', b'{"error":"invalid_pdf","extra":true}',
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_decode_reply(raw, DIGEST), ExtractionFailure(ExtractionError.WORKER_FAILURE))

    def test_valid_error(self):
        self.assertEqual(_decode_reply(b'{"error":"encrypted"}', DIGEST), ExtractionFailure(ExtractionError.ENCRYPTED))

    def test_parent_size_and_type(self):
        self.assertEqual(extract_pdf(b"not pdf"), ExtractionFailure(ExtractionError.INVALID_PDF))
        self.assertEqual(extract_pdf(b"%PDF-" + b"x" * MAX_FILE_BYTES), ExtractionFailure(ExtractionError.FILE_LIMIT))
        self.assertEqual(extract_pdf("file.pdf"), ExtractionFailure(ExtractionError.INVALID_PDF))


@unittest.skipUnless(sys.platform == "linux", "Linux worker")
class TransportTests(unittest.TestCase):
    def test_deadline_terminates_worker(self):
        with patch("document_auditor.extraction._ENTRY", "import time; time.sleep(5)"), patch(
            "document_auditor.extraction.WORKER_TIMEOUT_SECONDS", 0.2
        ):
            self.assertEqual(extract_pdf(b"%PDF-"), ExtractionFailure(ExtractionError.TIME_LIMIT))

    def test_output_ceiling(self):
        with patch("document_auditor.extraction._ENTRY", "import sys; sys.stdout.write('x'*8192)"), patch(
            "document_auditor.extraction.MAX_REPLY_BYTES", 1024
        ):
            self.assertEqual(extract_pdf(b"%PDF-"), ExtractionFailure(ExtractionError.RESOURCE_LIMIT))

    def test_worker_hard_limits_applied_before_parse(self):
        entry = (
            "import sys; sys.path.insert(0,sys.argv[1]); import resource; "
            "from document_auditor import worker; "
            "from document_auditor.contracts import WORKER_MEMORY_BYTES,WORKER_TIMEOUT_SECONDS; "
            "def check(data):\n"
            " assert resource.getrlimit(resource.RLIMIT_AS)==(WORKER_MEMORY_BYTES,)*2\n"
            " assert resource.getrlimit(resource.RLIMIT_CPU)==(WORKER_TIMEOUT_SECONDS,)*2\n"
            " assert resource.getrlimit(resource.RLIMIT_CORE)==(0,0)\n"
            " return {'error':'encrypted'}\n"
            "worker.parse_bytes=check; worker.main()"
        ).replace("; def check", "\ndef check")
        with patch("document_auditor.extraction._ENTRY", entry):
            self.assertEqual(extract_pdf(b"%PDF-"), ExtractionFailure(ExtractionError.ENCRYPTED))

    def test_worker_socket_and_process_creation_denied(self):
        entry = (
            "import sys; sys.path.insert(0,sys.argv[1]); import errno, socket, os; "
            "from document_auditor import worker; "
            "def check(data):\n"
            " for attempt in (socket.socket, socket.socketpair, os.fork):\n"
            "  try: attempt()\n"
            "  except PermissionError as e: assert e.errno==errno.EPERM\n"
            "  else: raise AssertionError('worker restriction failed')\n"
            " return {'error':'encrypted'}\n"
            "worker.parse_bytes=check; worker.main()"
        ).replace("; def check", "\ndef check")
        with patch("document_auditor.extraction._ENTRY", entry):
            self.assertEqual(extract_pdf(b"%PDF-"), ExtractionFailure(ExtractionError.ENCRYPTED))

    def test_worker_filter_failure_fails_closed(self):
        entry = (
            "import sys; sys.path.insert(0,sys.argv[1]); from document_auditor import worker; "
            "def fail(): raise RuntimeError('filter unavailable')\n"
            "worker.restrict_worker=fail; worker.parse_bytes=lambda data: {'error':'encrypted'}; worker.main()"
        ).replace("; def fail", "\ndef fail")
        with patch("document_auditor.extraction._ENTRY", entry):
            self.assertEqual(extract_pdf(b"%PDF-"), ExtractionFailure(ExtractionError.WORKER_FAILURE))

    def test_worker_nonzero_exit_is_safe(self):
        with patch("document_auditor.extraction._ENTRY", "raise RuntimeError('synthetic private marker')"):
            self.assertEqual(extract_pdf(b"%PDF-"), ExtractionFailure(ExtractionError.WORKER_FAILURE))


def parser_ready() -> bool:
    try:
        return importlib.metadata.version("pypdf") == "7.4.2"
    except importlib.metadata.PackageNotFoundError:
        return False


@unittest.skipUnless(sys.platform == "linux" and parser_ready(), "requires hash-locked pypdf 7.4.2 on Linux")
class PdfIntegrationTests(unittest.TestCase):
    def test_text_metadata_digest_and_page_reference(self):
        pdf = synthetic_pdf(["Document ID: SYN-001", "Revision: 002"])
        result = extract_pdf(pdf)
        self.assertIsInstance(result, ExtractedDocument)
        self.assertEqual(result.digest, hashlib.sha256(pdf).hexdigest())
        self.assertEqual(result.title, "Synthetic example")
        self.assertEqual(result.author, "Synthetic fixture")
        self.assertEqual([p.page for p in result.pages], [1, 2])
        self.assertIn("SYN-001", result.pages[0].text)
        self.assertIn("002", result.pages[1].text)
        self.assertTrue(result.text_complete)

    def test_no_extractable_text(self):
        result = extract_pdf(synthetic_pdf([""]))
        self.assertIsInstance(result, ExtractedDocument)
        self.assertEqual(result.unreadable_pages, (1,))
        self.assertFalse(result.text_complete)

    def test_mixed_readability(self):
        result = extract_pdf(synthetic_pdf(["Title: Synthetic", ""]))
        self.assertIsInstance(result, ExtractedDocument)
        self.assertEqual(result.unreadable_pages, (2,))
        self.assertFalse(result.text_complete)

    def test_corrupt(self):
        self.assertEqual(extract_pdf(b"%PDF-1.4\nnot a valid PDF"), ExtractionFailure(ExtractionError.INVALID_PDF))

    def test_page_limit(self):
        self.assertEqual(extract_pdf(synthetic_pdf([""] * (MAX_PAGES + 1))), ExtractionFailure(ExtractionError.PAGE_LIMIT))

    def test_excess_extracted_text_fails_closed(self):
        result = extract_pdf(synthetic_pdf(["A" * 10001] * MAX_PAGES))
        self.assertIsInstance(result, ExtractionFailure)
        # Either the explicit aggregate cap or an earlier hard resource cap is valid.
        self.assertIn(result.error, (ExtractionError.TEXT_LIMIT, ExtractionError.RESOURCE_LIMIT, ExtractionError.TIME_LIMIT))

    def test_encrypted(self):
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter()
        writer.append_pages_from_reader(PdfReader(io.BytesIO(synthetic_pdf(["Synthetic"]))))
        writer.encrypt("synthetic-test-only", algorithm="RC4-128")
        data = io.BytesIO()
        writer.write(data)
        self.assertEqual(extract_pdf(data.getvalue()), ExtractionFailure(ExtractionError.ENCRYPTED))


if __name__ == "__main__":
    unittest.main()
