"""Regression checks for PDFs with text, drawings only, and broken content."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PyPDF2 import PdfWriter
from PyPDF2.generic import DictionaryObject, NameObject, DecodedStreamObject

import tender_scan as scanner


def pdf_bytes(with_text=False):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    page = writer.pages[0]
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 10 100 Td (python detachering) Tj ET" if with_text
                     else b"0 0 100 100 re S")
    page[NameObject("/Contents")] = writer._add_object(content)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class PdfExtractionTests(unittest.TestCase):
    def test_zero_byte_documents_skip_parser_and_remove_stale_text(self):
        for extension in ("pdf", "docx"):
            with self.subTest(extension=extension), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / f"document.{extension}"
                ocr_path = Path(str(path) + ".ocr.txt")
                text_path = Path(str(path) + ".text.txt")
                ocr_path.write_text("old OCR", encoding="utf-8")
                text_path.write_text("old text", encoding="utf-8")
                parser = Mock()
                self.assertEqual(scanner.process_document_blob(
                    b"", str(path), parser, text_output_path=str(text_path)), ("EMPTY", []))
                parser.parse.assert_not_called()
                self.assertEqual(path.stat().st_size, 0)
                self.assertFalse(ocr_path.exists())
                self.assertFalse(text_path.exists())

    def test_text_pdf_still_matches_keywords(self):
        ok, text = scanner.try_extract_pdf_text(pdf_bytes(with_text=True))
        self.assertTrue(ok)
        self.assertIn("python", text)
        self.assertIn("detachering", text)

    def test_drawing_only_pdf_needs_no_slow_fallback(self):
        with patch("PyPDF2.PdfReader", side_effect=AssertionError("Unexpected fallback")) as fallback:
            ok, text = scanner.try_extract_pdf_text(pdf_bytes())
        self.assertTrue(ok)
        self.assertFalse(text.strip())
        fallback.assert_not_called()

    def test_pdfium_failure_uses_legacy_extractor(self):
        with patch("pypdfium2.PdfDocument", side_effect=RuntimeError("Failed to open")):
            ok, text = scanner.try_extract_pdf_text(pdf_bytes(with_text=True))
        self.assertTrue(ok)
        self.assertIn("python", text)

    def test_broken_pdf_remains_a_failure(self):
        self.assertEqual(scanner.try_extract_pdf_text(b"not a PDF"), (False, ""))

    def test_no_text_is_distinguished_from_parse_failure_and_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            for parsed, status in [((True, " \n", False), "NO_TEXT"),
                                   ((False, "", False), "FAIL"),
                                   ((False, "", True), "TIMEOUT")]:
                with self.subTest(status=status):
                    parser = Mock()
                    parser.parse.return_value = parsed
                    self.assertEqual(scanner.process_document_blob(
                        b"test", str(Path(directory) / "document.pdf"), parser), (status, []))

    def test_ocr_text_is_saved_and_used_for_keyword_matching(self):
        parser = Mock()
        parser.parse.side_effect = [(True, "", False), (True, "Inhuur python developer", False)]
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "document.pdf")
            status, hits = scanner.process_document_blob(b"test", path, parser)
            self.assertEqual(status, "OK")
            self.assertIn("python", hits)
            self.assertEqual(Path(path + ".ocr.txt").read_text(encoding="utf-8"), "Inhuur python developer")
            parser.parse.assert_called_with(b"test", label="", ocr=True)

    def test_failed_or_timed_out_ocr_is_never_a_negative_keyword_result(self):
        with tempfile.TemporaryDirectory() as directory:
            for ocr_result, status in [((False, "partial", False), "OCR_FAIL"),
                                       ((False, "partial", True), "OCR_TIMEOUT")]:
                with self.subTest(status=status):
                    path = str(Path(directory) / "document.pdf")
                    Path(path + ".ocr.txt").write_text("old OCR", encoding="utf-8")
                    parser = Mock()
                    parser.parse.side_effect = [(True, "", False), ocr_result]
                    self.assertEqual(scanner.process_document_blob(b"test", path, parser), (status, []))
                    self.assertFalse(Path(path + ".ocr.txt").exists())

    def test_existing_text_layer_does_not_run_ocr(self):
        parser = Mock()
        parser.parse.return_value = (True, "python", False)
        with tempfile.TemporaryDirectory() as directory:
            status, hits = scanner.process_document_blob(b"test", str(Path(directory) / "document.pdf"), parser)
        self.assertEqual(status, "OK")
        self.assertEqual(parser.parse.call_count, 1)

    def test_empty_docx_does_not_attempt_pdf_ocr(self):
        parser = Mock()
        parser.parse.return_value = (True, "", False)
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(scanner.process_document_blob(b"test", str(Path(directory) / "document.docx"), parser),
                             ("NO_TEXT", []))
        self.assertEqual(parser.parse.call_count, 1)
