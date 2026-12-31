"""Synthetic domain tests; no PDF parser or external data required."""
import json
from pathlib import Path
import unittest
import sys

from test_extraction import parser_ready, synthetic_pdf
from document_auditor.extraction import extract_pdf

from document_auditor.comparison import (
    FieldState, FindingStatus, Severity, compare_documents, extract_fields,
)
from document_auditor.contracts import (
    FIELD_NAMES, MAX_VALUE_CHARS, ExtractedDocument, ExtractionError,
    ExtractionFailure, PageText,
)

MANIFEST = json.loads((Path(__file__).resolve().parents[1] / "fixtures/cases.json").read_text())
REFERENCE = MANIFEST["reference"]


def document(*pages, digest="a" * 64, title=None, author=None):
    return ExtractedDocument(digest, tuple(PageText(i, text) for i, text in enumerate(pages, 1)), title, author)


def lines(fields):
    return "\n".join(f"{key}: {value}" for key, value in fields.items())


def changed(**fields):
    return document(lines(REFERENCE | fields))


def finding(result, name):
    return next(f for f in result.findings if f.name == name)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.reference = document(lines(REFERENCE))

    def test_manifest_domain_cases(self):
        for case in MANIFEST["cases"]:
            with self.subTest(case=case["id"]):
                kind = case.get("document_kind")
                if kind == "image-only":
                    candidate = document("")
                elif kind == "one readable and one image-only page":
                    candidate = document(lines(REFERENCE), "")
                elif kind in ("malformed PDF", "password-protected"):
                    candidate = ExtractionFailure(
                        ExtractionError.INVALID_PDF if kind == "malformed PDF" else ExtractionError.ENCRYPTED
                    )
                else:
                    fields = REFERENCE | case.get("modify", {})
                    for key in case.get("omit", []):
                        del fields[key]
                    entries = list(fields.items())
                    for key, values in case.get("duplicate", {}).items():
                        entries = [(k, v) for k, v in entries if k != key]
                        entries.extend((key, value) for value in values)
                    rows = [f"{key}: {value}" for key, value in entries]
                    if case.get("layout"):
                        rows.reverse()
                        candidate = document("\n".join(rows[:3]), "\n".join(rows[3:]))
                    else:
                        candidate = document("\n".join(rows))
                result = compare_documents(self.reference, candidate)
                for key, value in case["expected"].items():
                    if key in FIELD_NAMES:
                        self.assertEqual(finding(result, key).status, value)
                    elif key == "all_fields":
                        self.assertTrue(all(f.status == value for f in result.findings))
                    elif key == "severity":
                        self.assertEqual(finding(result, "Revision").severity, value)
                    else:
                        self.assertEqual(getattr(result, key), value)
                self.assertEqual(tuple(f.name for f in result.findings), FIELD_NAMES if not isinstance(candidate, ExtractionFailure) else ())

    def test_normalize_canonical_text_and_revision(self):
        left = changed(Title="Cafe\u0301   Fictional", Revision="000001")
        right = changed(Title="Café\tFictional", Revision="1")
        result = compare_documents(left, right)
        self.assertTrue(result.definitive_result)
        self.assertFalse(result.review_required)
        self.assertEqual(finding(result, "Title").candidate.normalized, "Café Fictional")
        self.assertEqual(finding(result, "Revision").reference.normalized, 1)

    def test_exact_code_and_date_grammar(self):
        cases = {
            "Document ID": ["syn-001", "ＳＹＮ-001", "A_1", "A" * 41, "A B"],
            "Material Code": ["mat-007", "MAT-٠٠٧", "-MAT"],
            "Revision": ["+1", "1.0", "١", "1234567", "-1"],
            "Effective Date": ["2027-02-29", "2027-1-15", "15/01/2027", "20270115", "0000-01-01", "２０２７-01-15"],
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    result = compare_documents(self.reference, changed(**{name: value}))
                    self.assertEqual(finding(result, name).status, FindingStatus.INVALID)
                    self.assertFalse(result.definitive_result)
                    self.assertTrue(result.review_required)

    def test_leading_zeros_in_codes_matter(self):
        result = compare_documents(self.reference, changed(**{"Document ID": "SYN-1", "Material Code": "MAT-7"}))
        self.assertIs(result.compatible, False)
        self.assertFalse(result.definitive_result)
        self.assertEqual(finding(result, "Material Code").status, FindingStatus.CHANGED)

    def test_text_case_punctuation_and_numbers_matter(self):
        for value in ["dry area, 20 C", "Dry area 20 C", "Dry area, 21 C"]:
            with self.subTest(value=value):
                result = compare_documents(self.reference, changed(**{"Storage Condition": value}))
                self.assertTrue(result.unchanged_revision_changed_content)
                self.assertEqual(finding(result, "Storage Condition").severity, Severity.REVIEW)

    def test_valid_boundaries(self):
        result = compare_documents(self.reference, changed(**{
            "Revision": "000000", "Effective Date": "2028-02-29",
            "Material Code": "A" * 40, "Title": "a" * (MAX_VALUE_CHARS - 1),
        }))
        self.assertTrue(result.definitive_result)
        self.assertTrue(result.review_required)

    def test_duplicates_preserve_all_page_evidence_even_identical(self):
        right = document(lines(REFERENCE), "tITLE: Synthetic specification", "Title:   ")
        result = compare_documents(self.reference, right)
        evidence = finding(result, "Title").candidate
        self.assertEqual(evidence.state, FieldState.AMBIGUOUS)
        self.assertEqual([e.page for e in evidence.occurrences], [1, 2, 3])
        self.assertEqual([e.raw for e in evidence.occurrences], [" Synthetic specification", " Synthetic specification", "   "])
        self.assertIsNone(evidence.normalized)

    def test_status_precedence_and_independent_side_states(self):
        left = changed(Revision="wrong")
        right = document(lines(REFERENCE), "Revision: 001")
        result = compare_documents(left, right)
        f = finding(result, "Revision")
        self.assertEqual((f.status, f.reference.state, f.candidate.state),
                         (FindingStatus.AMBIGUOUS, FieldState.INVALID, FieldState.AMBIGUOUS))
        missing = document(lines({k: v for k, v in REFERENCE.items() if k != "Revision"}))
        result = compare_documents(missing, left)
        self.assertEqual(finding(result, "Revision").status, FindingStatus.INVALID)

    def test_missing_both_directions_and_empty(self):
        missing = document(lines({k: v for k, v in REFERENCE.items() if k != "Title"}))
        empty = changed(Title=" \t ")
        for left, right, expected in [(missing, self.reference, "missing_reference"), (self.reference, missing, "missing_candidate"), (missing, empty, "missing_both")]:
            result = compare_documents(left, right)
            self.assertEqual(finding(result, "Title").status, expected)
            self.assertFalse(result.definitive_result)
        self.assertEqual(finding(result, "Title").candidate.occurrences[0].raw, "  \t ")

    def test_no_metadata_or_unsupported_label_guessing(self):
        right = document("Prefix Title: Synthetic specification\n TItle: fake\nTİtle: fake\nTitle : fake", title="Synthetic specification")
        result = compare_documents(self.reference, right)
        self.assertEqual(finding(result, "Title").status, FindingStatus.MISSING_CANDIDATE)
        self.assertIsNone(result.compatible)
        self.assertTrue(result.review_required)

    def test_case_insensitive_ascii_labels_crlf_and_order(self):
        right = document("\r\n".join(f"{name.upper()}:{value}" for name, value in reversed(list(REFERENCE.items()))))
        self.assertFalse(compare_documents(self.reference, right).review_required)

    def test_oversize_raw_is_not_silently_truncated_to_valid(self):
        right = changed(Title="A" * MAX_VALUE_CHARS)
        f = finding(compare_documents(self.reference, right), "Title")
        self.assertEqual(f.status, FindingStatus.INVALID)
        evidence = f.candidate.occurrences[0]
        self.assertTrue(evidence.truncated)
        self.assertEqual(len(evidence.raw), MAX_VALUE_CHARS)
        self.assertEqual(evidence.raw_length, MAX_VALUE_CHARS + 1)
        self.assertIsNone(f.candidate.normalized)

    def test_control_character_invalid(self):
        result = compare_documents(self.reference, changed(Title="Synthetic\x00specification"))
        self.assertEqual(finding(result, "Title").status, FindingStatus.INVALID)

    def test_unreadable_with_all_fields_still_requires_review(self):
        result = compare_documents(self.reference, document(lines(REFERENCE), " "))
        self.assertTrue(all(f.status == FindingStatus.EQUAL for f in result.findings))
        self.assertFalse(result.definitive_result)
        self.assertTrue(result.review_required)
        self.assertEqual(result.candidate.unreadable_pages, (2,))

    def test_extraction_failures_are_not_equal(self):
        for error in ExtractionError:
            with self.subTest(error=error):
                result = compare_documents(ExtractionFailure(error), self.reference)
                self.assertEqual(result.reference.error, error)
                self.assertEqual(result.findings, ())
                self.assertIsNone(result.compatible)
                self.assertFalse(result.definitive_result)
                self.assertTrue(result.review_required)

    def test_results_deterministic_and_repr_private(self):
        right = changed(Title="sensitive synthetic marker")
        first = compare_documents(self.reference, right)
        self.assertEqual(first, compare_documents(self.reference, right))
        f = finding(first, "Title")
        for obj in (first, f, f.candidate, f.candidate.occurrences[0], first.reference):
            self.assertNotIn("sensitive synthetic marker", repr(obj))
            self.assertNotIn("a" * 64, repr(obj))


@unittest.skipUnless(sys.platform == "linux" and parser_ready(), "requires hash-locked pypdf 7.4.2 on Linux")
class PdfComparisonTests(unittest.TestCase):
    def test_full_pipeline_reordered_and_changed(self):
        original = [f"{k}: {v}" for k, v in REFERENCE.items()]
        candidate = [f"{k}: {v}" for k, v in reversed(list(
            (REFERENCE | {"Revision": "002", "Storage Condition": "Dry area, 25 C"}).items()
        ))]
        result = compare_documents(extract_pdf(synthetic_pdf(original)), extract_pdf(synthetic_pdf(candidate)))
        self.assertTrue(result.compatible)
        self.assertTrue(result.definitive_result)
        self.assertTrue(result.review_required)
        revision = finding(result, "Revision")
        self.assertEqual(revision.severity, Severity.INFORMATIONAL)
        self.assertEqual((revision.reference.occurrences[0].page, revision.candidate.occurrences[0].page), (2, 5))
        storage = finding(result, "Storage Condition")
        self.assertEqual(storage.status, FindingStatus.CHANGED)
        self.assertEqual((storage.reference.normalized, storage.candidate.normalized), ("Dry area, 20 C", "Dry area, 25 C"))

    def test_full_pipeline_mixed_and_duplicate(self):
        original = [f"{k}: {v}" for k, v in REFERENCE.items()]
        result = compare_documents(extract_pdf(synthetic_pdf(original)),
                                   extract_pdf(synthetic_pdf(original + ["Title: Synthetic specification", ""])))
        self.assertFalse(result.definitive_result)
        self.assertEqual(result.candidate.unreadable_pages, (8,))
        self.assertEqual(finding(result, "Title").status, FindingStatus.AMBIGUOUS)
        self.assertEqual([e.page for e in finding(result, "Title").candidate.occurrences], [3, 7])


if __name__ == "__main__":
    unittest.main()
