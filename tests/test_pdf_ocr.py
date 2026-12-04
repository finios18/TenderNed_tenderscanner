"""OCR failures must never be treated as successfully scanned partial text."""
from io import BytesIO
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from PyPDF2 import PdfWriter

import pdf_ocr


def blank_pdf(pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class OcrTests(unittest.TestCase):
    def test_all_pages_are_ocr_processed_in_order(self):
        calls = []
        def recognize(command, **kwargs):
            calls.append(command)
            self.assertTrue(Path(command[1]).is_file())
            Path(command[2] + ".txt").write_text(f"page {len(calls)} python", encoding="utf-8")
        with patch.object(pdf_ocr, "tesseract_command", return_value="tesseract"), \
                patch.object(pdf_ocr.subprocess, "run", side_effect=recognize):
            text = pdf_ocr.extract_pdf_ocr(blank_pdf(2))
        self.assertEqual(text, "page 1 python\n\npage 2 python")
        self.assertEqual(len(calls), 2)

    def test_failure_after_first_page_does_not_return_partial_text(self):
        calls = []
        def recognize(command, **kwargs):
            calls.append(command)
            if len(calls) == 2:
                raise subprocess.CalledProcessError(1, command)
            Path(command[2] + ".txt").write_text("partial text", encoding="utf-8")
        with patch.object(pdf_ocr, "tesseract_command", return_value="tesseract"), \
                patch.object(pdf_ocr.subprocess, "run", side_effect=recognize):
            with self.assertRaises(subprocess.CalledProcessError):
                pdf_ocr.extract_pdf_ocr(blank_pdf(2))

    def test_page_timeout_is_propagated_as_timeout(self):
        with patch.object(pdf_ocr, "tesseract_command", return_value="tesseract"), \
                patch.object(pdf_ocr.subprocess, "run", side_effect=subprocess.TimeoutExpired("tesseract", 45)):
            with self.assertRaises(TimeoutError):
                pdf_ocr.extract_pdf_ocr(blank_pdf())

    def test_total_deadline_prevents_starting_a_page(self):
        with patch.object(pdf_ocr, "tesseract_command", return_value="tesseract"), \
                patch.object(pdf_ocr.subprocess, "run") as run:
            with self.assertRaises(TimeoutError):
                pdf_ocr.extract_pdf_ocr(blank_pdf(), timeout_s=0)
        run.assert_not_called()
