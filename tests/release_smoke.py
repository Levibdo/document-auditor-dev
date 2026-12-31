"""Real HTTP/container validation of every declared synthetic scenario."""
import hashlib
import http.client
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_extraction import synthetic_pdf
from test_comparison import MANIFEST, REFERENCE, FIELD_NAMES


def rows(fields):
    return [f"{key}: {value}" for key, value in fields.items()]


def candidate(case):
    kind = case.get("document_kind")
    if kind == "image-only":
        return synthetic_pdf([""])
    if kind == "one readable and one image-only page":
        return synthetic_pdf(rows(REFERENCE) + [""])
    if kind == "malformed PDF":
        return b"%PDF-1.4\ninvalid synthetic PDF"
    if kind == "password-protected":
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter()
        writer.append_pages_from_reader(PdfReader(io.BytesIO(synthetic_pdf(rows(REFERENCE)))))
        writer.encrypt("synthetic-test-only", algorithm="RC4-128")
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    fields = REFERENCE | case.get("modify", {})
    for name in case.get("omit", []):
        del fields[name]
    entries = list(fields.items())
    for key, values in case.get("duplicate", {}).items():
        entries = [(k, v) for k, v in entries if k != key]
        entries += [(key, value) for value in values]
    pages = [f"{k}: {v}" for k, v in entries]
    if case.get("layout"):
        pages.reverse()
    return synthetic_pdf(pages)


def compare(a, b):
    connection = http.client.HTTPConnection("127.0.0.1", 18008, timeout=50)
    try:
        connection.request("POST", "/api/compare", len(a).to_bytes(4, "big") + a + b,
                           {"Origin": "http://127.0.0.1:18008", "Content-Type": "application/octet-stream"})
        response = connection.getresponse()
        assert response.status == 200, response.status
        assert response.getheader("Content-Disposition") == 'attachment; filename="document-audit.json"'
        raw = response.read(16 * 1024 * 1024 + 1)
        assert len(raw) <= 16 * 1024 * 1024
        report = json.loads(raw)
        assert report["reference"]["sha256"] == hashlib.sha256(a).hexdigest()
        assert report["candidate"]["sha256"] == hashlib.sha256(b).hexdigest()
        assert report["schema_version"] == 1
        assert report["reference"]["text_complete"]
        assert report["reference"]["role"] == "reference"
        assert report["candidate"]["role"] == "candidate"
        assert sum(report["counts"].values()) == len(report["findings"])
        assert b"Synthetic fixture" not in raw  # PDF author metadata omitted
        return raw, report
    finally:
        connection.close()


def main():
    reference = synthetic_pdf(rows(REFERENCE))
    for case in MANIFEST["cases"]:
        payload = candidate(case)
        raw, report = compare(reference, payload)
        findings = {f["field"]: f for f in report["findings"]}
        for name, expected in case["expected"].items():
            if name in FIELD_NAMES:
                assert findings[name]["status"] == expected, (case["id"], name)
            elif name == "all_fields":
                assert tuple(findings) == FIELD_NAMES
                assert all(f["status"] == expected for f in findings.values())
            elif name == "severity":
                assert findings["Revision"]["severity"] == expected
            else:
                assert report[name] == expected, (case["id"], name)
        if case["id"] in {"corrupt", "encrypted"}:
            assert not findings and report["review_required"]
            assert report["candidate"]["error"] == {"corrupt":"invalid_pdf", "encrypted":"encrypted"}[case["id"]]
        elif case["id"] == "scanned":
            assert report["candidate"]["unreadable_pages"] == [1]
        elif case["id"] == "mixed":
            assert report["candidate"]["unreadable_pages"] == [7]
        elif case["id"] == "duplicate":
            occurrences = findings["Title"]["candidate"]["occurrences"]
            assert len(occurrences) == 2 and occurrences[0]["page"] != occurrences[1]["page"]
        elif case["id"] == "layout_reordered":
            assert findings["Document ID"]["reference"]["occurrences"][0]["page"] == 1
            assert findings["Document ID"]["candidate"]["occurrences"][0]["page"] == 6
        if case["id"] in {"identical", "changed"}:
            assert raw == compare(reference, payload)[0], "report not deterministic"
        print(f"PASS: {case['id']}")
    # A failed request cannot poison the following valid audit.
    assert compare(reference, reference)[1]["review_required"] is False
    print(f"PASS: {len(MANIFEST['cases'])} real PDF scenarios, deterministic JSON and recovery")


if __name__ == "__main__":
    main()
