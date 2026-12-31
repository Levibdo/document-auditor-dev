"""Opt-in actual Chromium test against disposable Compose demo, synthetic files only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright, expect
from test_extraction import synthetic_pdf
from test_comparison import REFERENCE

ORIGIN = "http://127.0.0.1:18008"
MARKER = "<img src=x onerror=window.pwned=1>"


def pdf(fields):
    return synthetic_pdf([f"{name}: {value}" for name, value in fields.items()])


def main():
    a = pdf(REFERENCE)
    b = pdf(REFERENCE | {"Title": MARKER, "Revision": "002"})
    with sync_playwright() as p:
        executable = os.environ.get("CHROMIUM_PATH") or shutil.which("google-chrome") or shutil.which("chromium")
        browser = p.chromium.launch(executable_path=executable, headless=True)
        try:
            page = browser.new_page(viewport={"width": 1200, "height": 1000}, accept_downloads=True)
            errors, external = [], []
            page.on("pageerror", lambda err: errors.append(str(err)))
            def boundary(route):
                if route.request.url.startswith(ORIGIN + "/"):
                    route.continue_()
                else:
                    external.append(route.request.url)
                    route.abort()
            page.route("**/*", boundary)
            page.goto(ORIGIN + "/")
            expect(page.get_by_role("heading", name="Document Auditor")).to_be_visible()
            expect(page.locator("#results")).to_be_hidden()
            page.locator("#reference").set_input_files({"name": "private-reference.pdf", "mimeType": "application/pdf", "buffer": a})
            page.locator("#candidate").set_input_files({"name": "private-candidate.pdf", "mimeType": "application/pdf", "buffer": b})
            page.get_by_role("button", name="Compare documents").click()
            expect(page.locator("#verdict")).to_have_text("Review required — differences found", timeout=45000)
            expect(page.get_by_text(MARKER, exact=True)).to_be_visible()
            assert not page.evaluate("Boolean(window.pwned)")
            assert page.locator("#findings img").count() == 0
            expect(page.locator("#findings article")).to_have_count(6)
            title = page.locator("#findings article").nth(2)
            title.locator("details").nth(1).locator("summary").click()
            expect(title.locator("details").nth(1).get_by_text("Page 3:", exact=False)).to_be_visible()
            with page.expect_download() as download_info:
                page.get_by_role("button", name="Download JSON").click()
            download = download_info.value
            assert download.suggested_filename == "document-audit.json"
            raw = download.path().read_bytes()
            data = json.loads(raw)
            assert data["reference"]["sha256"] == hashlib.sha256(a).hexdigest()
            assert data["candidate"]["sha256"] == hashlib.sha256(b).hexdigest()
            assert data["counts"]["changed"] == 2
            assert data["findings"][2]["candidate"]["normalized"] == MARKER
            assert b"private-candidate.pdf" not in raw and b"private-reference.pdf" not in raw
            download.delete()
            if path := os.environ.get("SMOKE_SCREENSHOT"):
                page.screenshot(path=path, full_page=True)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("button", name="Clear", exact=True).click()
            expect(page.locator("#results")).to_be_hidden()
            page.locator("#reference").set_input_files({"name":"corrupt.pdf","mimeType":"application/pdf","buffer":b"%PDF-invalid"})
            page.locator("#candidate").set_input_files({"name":"synthetic.pdf","mimeType":"application/pdf","buffer":b})
            page.get_by_role("button", name="Compare documents").click()
            expect(page.locator("#verdict")).to_contain_text("manual review required", timeout=45000)
            expect(page.locator("#notes")).to_contain_text("reference extraction failed: invalid_pdf")
            page.reload()
            expect(page.locator("#results")).to_be_hidden()
            assert not errors, errors
            assert not external, external
        finally:
            browser.close()
    print("Chromium: upload, comparison, untrusted text, download, mobile, clear, corrupt input, reload and local-only requests — PASS")


if __name__ == "__main__":
    main()
