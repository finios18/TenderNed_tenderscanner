"""Exercise the actual non-AI document pipeline without network or AI calls."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import database_scan
import tender_scan
from go_mail_report import create_mail_report


class FilterMailPipelineTests(unittest.TestCase):
    def test_only_cpv_and_keyword_matches_are_reported_even_without_a_guide(self):
        for cpv_match, keyword_match in [(True, True), (False, True), (True, False)]:
            with self.subTest(cpv=cpv_match, keyword=keyword_match), tempfile.TemporaryDirectory() as folder, \
                    patch.object(tender_scan, "PdfParseSupervisor"), \
                    patch.object(tender_scan, "CPV_WHITELIST", {"79620000"}), \
                    patch.object(tender_scan, "collect_all_cpv", return_value=(
                        ["79620000"] if cpv_match else ["71000000"],
                        {"79620000"} if cpv_match else {"71000000"})), \
                    patch.object(tender_scan, "download_bytes", return_value=b"pdf"), \
                    patch.object(tender_scan, "process_document_blob", return_value=("OK", ["python"] if keyword_match else [])), \
                    patch.object(tender_scan, "analyze_leidraad_with_openai") as ai, \
                    contextlib.redirect_stdout(io.StringIO()):
                report = tender_scan.scan_recent(
                    publication_items=[{"publicatieId": "123", "publicatieDatum": "2026-12-13"}],
                    detail_loader=lambda _: {"aanbestedingNaam": "Data-inhuur", "opdrachtgeverNaam": "Gemeente"},
                    documents_loader=lambda _: [{"documentNaam": "Bijlage.pdf", "typeDocument": {"code": "pdf"},
                                                 "links": {"download": {"href": "/test"}}}],
                    download_dir=folder, throttle_s=0, analyze_openai=False)
                expected = cpv_match and keyword_match
                self.assertEqual(len(report["filter_matches"]), int(expected))
                stored = json.loads((Path(folder) / "current_scan_results.json").read_text(encoding="utf-8"))
                self.assertEqual(stored, report["filter_matches"])
                result, retry = database_scan.outcome(report, ai_enabled=False)
                self.assertIsNone(retry)
                self.assertEqual(result is not None, expected)
                mail = create_mail_report(stored, folder, ai_enabled=False)
                self.assertEqual(mail["count"], int(expected))
                ai.assert_not_called()
