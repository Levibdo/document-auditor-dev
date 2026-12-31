"""One-request-at-a-time local HTTP service; not a public web server."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
from threading import Timer
from socketserver import TCPServer
import time

from .comparison import compare_documents
from .contracts import MAX_FILE_BYTES
from .extraction import extract_pdf
from .report import DOWNLOAD_NAME, ReportLimitError, encode_report
from .isolation import restrict_listener

PORT = 18008
MAX_BODY = 4 + 2 * MAX_FILE_BYTES
READ_SECONDS = 10
REQUEST_SECONDS = 48  # upload 10s + two sequential workers (30s) + response
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; "
       "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


class RequestError(Exception):
    def __init__(self, code: int, category: str):
        super().__init__(category)
        self.code, self.category = code, category


class LocalServer(HTTPServer):
    # A single active handler: no unbounded threads or queued parser processes.
    request_queue_size = 4

    def __init__(self, address: tuple[str, int], browser_port: int):
        super().__init__(address, Handler)
        self.expected_host = f"127.0.0.1:{browser_port or self.server_port}"
        self.expected_origin = f"http://{self.expected_host}"

    def server_bind(self):
        # HTTPServer normally calls getfqdn; no DNS lookup is needed.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]

    def handle_error(self, request, client_address):
        # Never emit a stack trace, a URL, a client address or document contents.
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "DocumentAuditor"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(READ_SECONDS)
        self._deadline = time.monotonic() + READ_SECONDS
        # Absolute hang protection even when a client trickles header bytes.
        self._timer = Timer(READ_SECONDS, self._abort)
        self._timer.daemon = True
        self._timer.start()

    def _abort(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self):
        self._timer.cancel()
        super().finish()

    def log_message(self, format, *args):
        pass

    def _respond(self, status: int, data: bytes, mime: str, *, download=False):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Connection", "close")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{DOWNLOAD_NAME}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _error(self, code: int, category: str):
        self._respond(code, json.dumps({"error": category}).encode("ascii"), "application/json")

    def send_error(self, code, message=None, explain=None):
        # Base handler can otherwise echo untrusted method/URI in an HTML error.
        self._error(code, "request_rejected")

    def _access(self, *, post=False):
        if self.headers.get_all("Host", []) != [self.server.expected_host]:
            raise RequestError(403, "local_access_only")
        origins = self.headers.get_all("Origin", [])
        if (post and origins != [self.server.expected_origin]) or (
            origins and origins != [self.server.expected_origin]
        ):
            raise RequestError(403, "origin_rejected")
        if self.headers.get_all("Transfer-Encoding", []) or self.headers.get_all("Expect", []):
            raise RequestError(400, "unsupported_framing")

    def do_GET(self):
        try:
            self._access()
            if self.path == "/health":
                self._respond(200, b'{"status":"ok"}', "application/json")
            elif self.path in STATIC:
                name, mime = STATIC[self.path]
                self._respond(200, (STATIC_DIR / name).read_bytes(), mime)
            else:
                raise RequestError(404, "not_found")
        except RequestError as exc:
            self._error(exc.code, exc.category)

    def _read_exact(self, count: int) -> bytes:
        result = bytearray()
        while len(result) < count:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise RequestError(408, "upload_timeout")
            self.connection.settimeout(remaining)
            part = self.rfile.read1(min(65536, count - len(result)))
            if not part:
                raise RequestError(400, "incomplete_upload")
            result.extend(part)
        return bytes(result)

    def _uploads(self) -> tuple[bytes, bytes]:
        lengths = self.headers.get_all("Content-Length", [])
        if not lengths:
            raise RequestError(411, "length_required")
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 10:
            raise RequestError(400, "invalid_length")
        total = int(lengths[0])
        if total > MAX_BODY:
            raise RequestError(413, "file_limit")
        if total < 14:
            raise RequestError(400, "two_pdfs_required")
        if self.headers.get_all("Content-Type", []) != ["application/octet-stream"]:
            raise RequestError(415, "unsupported_content_type")
        left_len = int.from_bytes(self._read_exact(4), "big")
        right_len = total - 4 - left_len
        if left_len > MAX_FILE_BYTES or right_len > MAX_FILE_BYTES:
            raise RequestError(413, "file_limit")
        if min(left_len, right_len) < 5:
            raise RequestError(400, "two_pdfs_required")
        return self._read_exact(left_len), self._read_exact(right_len)

    def do_POST(self):
        try:
            self._access(post=True)
            if self.path != "/api/compare":
                raise RequestError(404, "not_found")
            # Header and entire body share a 10s absolute deadline. Extend only
            # after both bounded uploads have been received.
            reference, candidate = self._uploads()
            self._timer.cancel()
            self._timer = Timer(REQUEST_SECONDS - READ_SECONDS, self._abort)
            self._timer.daemon = True
            self._timer.start()
            self.connection.settimeout(5)
            result = compare_documents(extract_pdf(reference), extract_pdf(candidate))
            report = encode_report(result, reference, candidate)
            self._respond(200, report, "application/json", download=True)
        except RequestError as exc:
            self._error(exc.code, exc.category)
        except ReportLimitError:
            self._error(422, "report_limit")
        except TimeoutError:
            self._error(408, "upload_timeout")
        except (MemoryError, ValueError):
            self._error(500, "audit_failed")


def main():
    parser = argparse.ArgumentParser(description="Local synthetic PDF comparison")
    parser.add_argument("--container", action="store_true", help="Only inside isolated Compose runtime")
    args = parser.parse_args()
    with LocalServer(("0.0.0.0" if args.container else "127.0.0.1", 8080 if args.container else PORT), PORT) as server:
        restrict_listener()
        server.serve_forever()


if __name__ == "__main__":
    main()
