import unittest
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from publication_platform import external_platform
import database_scan
import tender_scan
from mercell_public import PublicAccessDenied


class PlatformTests(unittest.TestCase):
    def test_mercell_from_verified_tenderned_fields(self):
        result = external_platform({}, {"isGeimporteerd": True, "urlTsenderNaam": "Mercell",
                                   "urlTsenderWebsite": "https://s2c.mercell.com/today/245853",
                                   "urlDigitaalSysteem": "https://s2c.mercell.com/today/245853"})
        self.assertEqual(result["platform"], "Mercell")
        self.assertEqual(result["url"], "https://s2c.mercell.com/today/245853")
        self.assertTrue(result["is_imported"])

    def test_list_fallback_and_domain_detection_without_sender_name(self):
        result = external_platform({"urlTsenderWebsite": "https://S2C.MERCELL.COM/today/1"}, {})
        self.assertEqual(result["platform"], "Mercell")

    def test_other_platform_is_preserved(self):
        result = external_platform({}, {"isGeimporteerd": True, "urlTsenderNaam": "CTM",
                                       "urlDigitaalSysteem": "https://example.test/tender/1"})
        self.assertEqual(result["platform"], "CTM")

    def test_native_tenderned_is_not_external(self):
        self.assertIsNone(external_platform({}, {}))
        self.assertIsNone(external_platform({}, {"urlTsenderNaam": "TenderNed",
                                                "urlDigitaalSysteem": "https://www.tenderned.nl/aankondigingen/1"}))

    def test_unknown_import_retains_explicit_unknown_status(self):
        self.assertEqual(external_platform({}, {"isGeimporteerd": True})["platform"], "Onbekend extern platform")

    def test_similar_domain_is_not_mercell_and_unsafe_urls_are_ignored(self):
        result = external_platform({}, {"urlDigitaalSysteem": "https://mercell.com.example.test/today/1"})
        self.assertNotEqual(result["platform"], "Mercell")
        for url in ("javascript:alert(1)", "file:///tmp/test", "https://user:pass@mercell.com/a", "https://["):
            with self.subTest(url=url):
                result = external_platform({}, {"urlTsenderNaam": "Mercell", "urlTsenderWebsite": url})
                self.assertEqual(result["url"], "")


class PlatformPipelineTests(unittest.TestCase):
    def test_api_identification_does_not_change_fingerprint_payload_or_skip_document_list(self):
        detail = {"isGeimporteerd": True, "urlTsenderNaam": "Mercell",
                  "urlTsenderWebsite": "https://s2c.mercell.com/today/245853"}
        scanner = SimpleNamespace(TNS_BASE="https://example.test", CPV_WHITELIST={"79620000"},
                                  collect_all_cpv=Mock(return_value=([], {"79620000"})),
                                  get_json=Mock(side_effect=[detail, []]))
        item = {"publicatieId": 450356}
        with contextlib.redirect_stdout(io.StringIO()) as output:
            payload = database_scan.metadata(scanner, "450356", item)
        self.assertEqual(payload, {"item": item, "detail": detail, "documents": []})
        self.assertEqual(scanner.get_json.call_count, 2)
        self.assertIn("external_platform_detected", output.getvalue())
        self.assertIn("Mercell", output.getvalue())

    def test_external_empty_list_is_actionable_and_not_a_keyword_rejection(self):
        detail = {"aanbestedingNaam": "Brokerdienstverlening", "opdrachtgeverNaam": "RUG",
                  "isGeimporteerd": True, "urlTsenderNaam": "Mercell",
                  "urlTsenderWebsite": "https://s2c.mercell.com/today/245853"}
        item = {"publicatieId": 450356, "publicatieDatum": "2026-11-22"}
        for documents in ([], [{"documentNaam": "Bijlage.pdf", "typeDocument": {"code": "pdf"},
                                "links": {"download": {"href": "/test"}}}]):
            with self.subTest(documents=bool(documents)), tempfile.TemporaryDirectory() as directory, \
                    patch.object(tender_scan, "PdfParseSupervisor"), \
                    patch.object(tender_scan, "PublicMercellClient") as mercell, \
                    patch.object(tender_scan, "collect_all_cpv", return_value=(["79620000"], {"79620000"})), \
                    patch.object(tender_scan, "CPV_WHITELIST", {"79620000"}), \
                    patch.object(tender_scan, "download_bytes", return_value=b"pdf") as download, \
                    patch.object(tender_scan, "process_document_blob", return_value=("OK", [])), \
                    contextlib.redirect_stdout(io.StringIO()):
                mercell.return_value.documents.side_effect = PublicAccessDenied("anonymous_access_denied", 403)
                report = tender_scan.scan_recent(publication_items=[item], detail_loader=lambda _: detail,
                    documents_loader=lambda _: documents, download_dir=directory, throttle_s=0)
                reasons = {e["reason"] for e in report["events"]}
                platform = report["external_publications"][0]
                saved = json.loads((Path(directory) / "external_publications.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["publications"], report["external_publications"])
                self.assertEqual(platform["platform"], "Mercell")
                self.assertEqual(platform["url"], detail["urlTsenderWebsite"])
                if documents:
                    self.assertEqual(platform["document_status"], "tenderned_documents_available")
                    download.assert_called_once()
                    self.assertNotIn("external_documents_required", reasons)
                else:
                    self.assertEqual(platform["document_status"], "mercell_access_denied")
                    self.assertEqual(reasons, {"mercell_access_denied"})
                    self.assertEqual(database_scan.outcome(report), (None, None))
                    download.assert_not_called()
