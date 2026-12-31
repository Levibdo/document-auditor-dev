"""HTTP and export boundaries with synthetic input; no live parser needed."""
import hashlib
import http.client
import json
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from document_auditor.comparison import compare_documents
from document_auditor.contracts import ExtractedDocument, ExtractionError, ExtractionFailure, PageText, MAX_FILE_BYTES
from document_auditor.report import encode_report, ReportLimitError
from document_auditor.web import LocalServer, MAX_BODY
from test_comparison import REFERENCE, lines


def extracted(data, value):
    return ExtractedDocument(hashlib.sha256(data).hexdigest(), (PageText(1, value),), "private-title", "private-author")


LEFT, RIGHT = b"%PDF-synthetic-left", b"%PDF-synthetic-right"
MARKER = '<img src=x onerror="window.pwned=1">'


def payload(left=LEFT, right=RIGHT):
    return len(left).to_bytes(4, "big") + left + right


class ReportTests(unittest.TestCase):
    def test_stable_report_roles_and_privacy(self):
        a = extracted(LEFT, lines(REFERENCE) + "\nUnrelated: secret-page-text")
        b = extracted(RIGHT, lines(REFERENCE | {"Title": MARKER}))
        result = compare_documents(a, b)
        report = encode_report(result, LEFT, RIGHT)
        self.assertEqual(report, encode_report(result, LEFT, RIGHT))
        data = json.loads(report)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["reference"]["role"], "reference")
        self.assertEqual(data["candidate"]["sha256"], hashlib.sha256(RIGHT).hexdigest())
        self.assertEqual(data["counts"]["changed"], 1)
        self.assertEqual(data["findings"][2]["candidate"]["occurrences"][0]["raw"], " " + MARKER)
        for private in (b"private-title", b"private-author", b"secret-page-text", LEFT, RIGHT):
            self.assertNotIn(private, report)
        self.assertTrue(data["review_required"])
        self.assertTrue(data["definitive_result"])

    def test_extraction_failure_has_digest_and_safe_error(self):
        result = compare_documents(ExtractionFailure(ExtractionError.ENCRYPTED), extracted(RIGHT, lines(REFERENCE)))
        data = json.loads(encode_report(result, LEFT, RIGHT))
        self.assertEqual(data["reference"]["sha256"], hashlib.sha256(LEFT).hexdigest())
        self.assertEqual(data["reference"]["error"], "encrypted")
        self.assertFalse(data["reference"]["text_complete"])
        self.assertFalse(data["definitive_result"])
        self.assertTrue(data["review_required"])
        self.assertEqual(data["findings"], [])

    def test_report_cap_and_mismatching_input(self):
        result = compare_documents(extracted(LEFT, lines(REFERENCE)), extracted(RIGHT, lines(REFERENCE)))
        with self.assertRaises(ValueError):
            encode_report(result, RIGHT, LEFT)
        with patch("document_auditor.report.MAX_REPORT_BYTES", 10):
            with self.assertRaises(ReportLimitError):
                encode_report(result, LEFT, RIGHT)


@unittest.skipUnless(sys.platform == "linux", "Linux syscall filter")
class ListenerFilterTests(unittest.TestCase):
    def test_socket_and_connect_denied_after_bind(self):
        code = """
import errno, socket
from document_auditor.isolation import restrict_listener
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
restrict_listener()
for operation in (socket.socket, lambda: sock.connect(('127.0.0.1', 9))):
    try:
        operation()
    except PermissionError as exc:
        assert exc.errno == errno.EPERM
    else:
        raise AssertionError('outbound socket operation allowed')
sock.close()
"""
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer(("127.0.0.1", 0), 0)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = cls.server.expected_origin

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def post(self, body=None, headers=None):
        return self.request("POST", "/api/compare", payload() if body is None else body,
                            {"Origin": self.origin, "Content-Type": "application/octet-stream"} | (headers or {}))

    def test_static_health_and_security_headers(self):
        code, headers, body = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Document Auditor", body)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.request("GET", "/health")[0], 200)
        self.assertEqual(self.request("GET", "/app.js")[0], 200)
        self.assertEqual(self.request("GET", "/style.css")[0], 200)
        self.assertEqual(self.request("GET", "/?anything")[0], 404)

    def test_host_origin_and_cross_origin_rejected(self):
        for headers in ({"Host": "evil.invalid"}, {"Origin": "http://evil.invalid"},
                        {"Origin": "null"}, {"Origin": ""}):
            with self.subTest(headers=headers):
                self.assertEqual(self.post(headers=headers)[0], 403)
        self.assertEqual(self.request("POST", "/api/compare", payload(), {"Content-Type": "application/octet-stream"})[0], 403)
        self.assertEqual(self.request("GET", "/", headers={"Host": "evil.invalid"})[0], 403)
        self.assertNotEqual(self.request("OPTIONS", "/api/compare")[0], 200)

    def test_framing_and_body_limits_before_parsing(self):
        with patch("document_auditor.web.extract_pdf") as parser:
            self.assertEqual(self.post(body=b"", headers={"Content-Length": str(MAX_BODY + 1)})[0], 413)
            self.assertEqual(self.post(body=b"", headers={"Content-Length": "-1"})[0], 400)
            self.assertEqual(self.post(headers={"Content-Type": "multipart/form-data"})[0], 415)
            self.assertEqual(self.post(headers={"Transfer-Encoding": "chunked"})[0], 400)
            self.assertEqual(self.post(headers={"Expect": "100-continue"})[0], 400)
            self.assertEqual(self.post(body=(MAX_FILE_BYTES + 1).to_bytes(4, "big") + b"%PDF-xx%PDF-xx")[0], 413)
            self.assertEqual(self.post(body=(0).to_bytes(4,"big") + RIGHT)[0], 400)
            parser.assert_not_called()

    def test_duplicate_headers_rejected_before_parsing(self):
        for header, value, expected in [("Host", self.server.expected_host, 403),
                                         ("Origin", self.origin, 403),
                                         ("Content-Length", str(len(payload())), 400)]:
            with self.subTest(header=header), patch("document_auditor.web.extract_pdf") as parser:
                c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
                try:
                    c.putrequest("POST", "/api/compare", skip_host=True)
                    for key, val in {"Host": self.server.expected_host, "Origin": self.origin, "Content-Length": str(len(payload())), "Content-Type": "application/octet-stream"}.items():
                        c.putheader(key, val)
                    c.putheader(header, value)
                    c.endheaders(payload())
                    self.assertEqual(c.getresponse().status, expected)
                    parser.assert_not_called()
                finally:
                    c.close()

    def test_compare_then_no_retained_result(self):
        with patch("document_auditor.web.extract_pdf", side_effect=[extracted(LEFT, lines(REFERENCE)), extracted(RIGHT, lines(REFERENCE | {"Title": MARKER}))]) as parser:
            code, headers, raw = self.post()
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="document-audit.json"')
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual([x.args[0] for x in parser.call_args_list], [LEFT, RIGHT])
        self.assertEqual(json.loads(raw)["findings"][2]["candidate"]["normalized"], MARKER)
        self.assertEqual(self.request("GET", "/api/compare")[0], 404)
        self.assertNotIn(MARKER.encode(), self.request("GET", "/")[2])

    def test_failure_report_not_empty_equal(self):
        with patch("document_auditor.web.extract_pdf", side_effect=[ExtractionFailure(ExtractionError.INVALID_PDF), extracted(RIGHT, lines(REFERENCE))]):
            code, _, raw = self.post()
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertFalse(data["definitive_result"])
        self.assertTrue(data["review_required"])
        self.assertEqual(data["reference"]["error"], "invalid_pdf")

    def test_report_overflow_fails_closed(self):
        with patch("document_auditor.web.extract_pdf", side_effect=[extracted(LEFT, lines(REFERENCE)), extracted(RIGHT, lines(REFERENCE))]), patch("document_auditor.report.MAX_REPORT_BYTES", 10):
            code, _, raw = self.post()
        self.assertEqual(code, 422)
        self.assertEqual(json.loads(raw), {"error": "report_limit"})


if __name__ == "__main__":
    unittest.main()
