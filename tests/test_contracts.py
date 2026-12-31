import unittest

from document_auditor.contracts import (
    ExtractedDocument, ExtractionError, ExtractionFailure, FIELD_NAMES,
    MAX_PAGES, MAX_TEXT_CHARS, MAX_VALUE_CHARS, PageText,
)

DIGEST = "a" * 64


class ContractTests(unittest.TestCase):
    def test_page_bounds_and_type(self):
        for page in (0, -1, MAX_PAGES + 1, True, 1.0, "1"):
            with self.subTest(page=page), self.assertRaises(ValueError):
                PageText(page, "Synthetic")
        self.assertEqual(PageText(MAX_PAGES, "").page, MAX_PAGES)

    def test_text_bounds_and_type(self):
        self.assertEqual(len(PageText(1, "a" * MAX_TEXT_CHARS).text), MAX_TEXT_CHARS)
        for text in (None, b"x", "a" * (MAX_TEXT_CHARS + 1)):
            with self.subTest(kind=type(text)), self.assertRaises(ValueError):
                PageText(1, text)

    def test_readable_and_unreadable(self):
        self.assertTrue(PageText(1, "Title: Synthetic").readable)
        for text in ("", " \t\n", "\u00a0"):
            with self.subTest(text=text):
                self.assertFalse(PageText(1, text).readable)

    def test_partial_document_not_complete(self):
        doc = ExtractedDocument(DIGEST, (PageText(1, "Title: Synthetic"), PageText(2, "")))
        self.assertEqual(doc.unreadable_pages, (2,))
        self.assertFalse(doc.text_complete)

    def test_all_readable_is_text_complete_only(self):
        doc = ExtractedDocument(DIGEST, (PageText(1, "Synthetic"),))
        self.assertTrue(doc.text_complete)
        self.assertEqual(doc.unreadable_pages, ())

    def test_nonsequential_and_missing_pages_rejected(self):
        cases = (
            (), (PageText(2, ""),), (PageText(1, ""), PageText(1, "")),
            (PageText(1, ""), PageText(3, "")), ["invalid"], ("invalid",),
        )
        for pages in cases:
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                ExtractedDocument(DIGEST, pages)

    def test_invalid_digest(self):
        for digest in ("", "g" * 64, "A" * 64, "a" * 63, None):
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                ExtractedDocument(digest, (PageText(1, ""),))

    def test_document_text_limit(self):
        with self.assertRaises(ValueError):
            ExtractedDocument(DIGEST, (PageText(1, "x" * MAX_TEXT_CHARS), PageText(2, "x")))

    def test_metadata_limit_and_type(self):
        for title in ("x" * (MAX_VALUE_CHARS + 1), 3):
            with self.subTest(title_type=type(title)), self.assertRaises(ValueError):
                ExtractedDocument(DIGEST, (PageText(1, ""),), title=title)

    def test_repr_does_not_disclose_inputs(self):
        doc = ExtractedDocument(DIGEST, (PageText(1, "Private marker"),), "Title marker", "Author marker")
        for marker in (DIGEST, "Private marker", "Title marker", "Author marker"):
            self.assertNotIn(marker, repr(doc))
        self.assertNotIn("Private marker", repr(doc.pages[0]))

    def test_failure_requires_known_enum(self):
        self.assertEqual(ExtractionFailure(ExtractionError.INVALID_PDF).error, ExtractionError.INVALID_PDF)
        with self.assertRaises(ValueError):
            ExtractionFailure("anything")

    def test_field_schema_order(self):
        self.assertEqual(len(FIELD_NAMES), 6)
        self.assertEqual(FIELD_NAMES[0], "Document ID")
        self.assertEqual(FIELD_NAMES[-1], "Storage Condition")


if __name__ == "__main__":
    unittest.main()
