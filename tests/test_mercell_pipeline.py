import contextlib
from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import database_scan as db
from mercell_public import PublicAccessDenied
from scanner_config import load_config
import tender_scan as scanner


ROOT = Path(__file__).resolve().parents[1]
ITEM = {"publicatieId": 450356, "publicatieDatum": "2026-11-22"}
DETAIL = {"aanbestedingNaam": "Brokerdienstverlening", "opdrachtgeverNaam": "RUG",
          "urlTsenderNaam": "Mercell", "urlTsenderWebsite": "https://s2c.mercell.com/today/245853"}


def document(did, name="Leidraad.pdf"):
    return {"documentNaam": name, "typeDocument": {"code": "pdf"}, "_mercell_document_id": did,
            "_source": "Mercell", "links": {"download": {"href": "https://api.s2c.mercell.com/public-link"}}}


class MercellPipelineTests(unittest.TestCase):
    def test_public_download_enters_normal_pipeline_and_partial_denial_suppresses_ai(self):
        for denied in (False, True):
            with self.subTest(denied=denied), tempfile.TemporaryDirectory() as directory, \
                    patch.object(scanner, "PdfParseSupervisor") as parser, \
                    patch.object(scanner, "PublicMercellClient") as client, \
                    patch.object(scanner, "collect_all_cpv", return_value=(["79620000"], {"79620000"})), \
                    patch.object(scanner, "CPV_WHITELIST", {"79620000"}), \
                    patch.object(scanner, "download_bytes", side_effect=AssertionError("Wrong downloader")), \
                    patch.object(scanner, "analyze_leidraad_with_openai", return_value={"status": "OK", "analysis": {"decision": "GO"}}) as ai, \
                    contextlib.redirect_stdout(io.StringIO()):
                client.return_value.documents.return_value = [document(1), document(2, "Bijlage.pdf")]
                client.return_value.download.side_effect = [b"PDF", PublicAccessDenied("anonymous_access_denied", 403)] if denied else [b"PDF", b"PDF"]
                parser.return_value.parse.return_value = (True, "detachering", False)
                report = scanner.scan_recent(publication_items=[ITEM], detail_loader=lambda _: DETAIL,
                    documents_loader=lambda _: [], download_dir=directory, throttle_s=0, analyze_openai=True)
                client.return_value.documents.assert_called_once_with(245853)
                self.assertEqual(client.return_value.download.call_count, 2)
                client.return_value.close.assert_called_once()
                if denied:
                    ai.assert_not_called()
                    self.assertEqual(report["results"], [])
                    self.assertEqual(report["external_publications"][0]["document_status"], "mercell_access_denied")
                    self.assertEqual(db.outcome(report), (None, None))
                    self.assertNotIn("no_content_keyword_match", {e["reason"] for e in report["events"]})
                else:
                    ai.assert_called_once()
                    self.assertEqual(db.outcome(report)[0]["analysis"]["decision"], "GO")
                    self.assertEqual(report["external_publications"][0]["document_status"], "mercell_public_documents")

    def test_access_denial_finishes_database_run_without_error_or_retry(self):
        config = load_config(ROOT / "profiles/hob.json")
        config["scan"]["analyze_openai"] = False
        store = Mock()
        store.company_lock.return_value = contextlib.nullcontext()
        store.start_run.return_value = "test-run"
        store.company.return_value = {"retrieved_through": None, "last_completed_day": None}
        store.pending.return_value = [{"publication_id": "450356", "attempts": 0}]
        store.unfinished_count.return_value = 0
        external = {"publication_id": "450356", "platform": "Mercell", "url": DETAIL["urlTsenderWebsite"],
                    "document_status": "mercell_access_denied"}
        report = {"events": [{"reason": "mercell_access_denied"}], "results": [], "external_publications": [external]}
        with tempfile.TemporaryDirectory() as directory, patch.object(db, "apply_config"), \
                patch.object(db, "selection_digest", return_value="config"), \
                patch.object(db, "retrieve_items", return_value=iter([])), \
                patch.object(db, "process_one", return_value=report), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertTrue(db.run_scan(Mock(), store, config, directory, date(2026, 12, 4)))
            run = json.loads((Path(directory) / "database_run.json").read_text(encoding="utf-8"))
            saved = json.loads((Path(directory) / "external_publications.json").read_text(encoding="utf-8"))
        self.assertEqual(run["status"], "complete")
        self.assertIsNone(run["error"])
        self.assertEqual(saved["publications"], [external])
        self.assertEqual(store.save_processing.call_args.args[1:], (None, None))
        self.assertIn("skipped_no_access", output.getvalue())
        self.assertNotIn("publication_retry_required", output.getvalue())
