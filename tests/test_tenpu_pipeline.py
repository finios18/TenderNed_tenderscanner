import contextlib
from datetime import date
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import database_scan
from mercell_public import PublicAccessDenied
import tender_scan as scanner
from tenpu_public import PublicTenpuClient
from scanner_config import load_config
from test_tenpu_public import PLATFORM, public_data


ITEM = {"publicatieId": 452079, "publicatieDatum": "2026-12-03"}
DETAIL = {"aanbestedingNaam": "DAS Inhuur - ICT", "opdrachtgeverNaam": "Oorspronkelijke opdrachtgever",
          "sluitingsDatum": "2034-12-30", "urlTsenderNaam": "Tenpu", "urlDigitaalSysteem": PLATFORM["url"]}


class TenpuPipelineTests(unittest.TestCase):
    def run_case(self, *, cpv=True, keyword=False, web_keyword=False, title=None, denied=False, timeout=False):
        client = PublicTenpuClient()
        self.addCleanup(client.close)
        def rpc(name, args, mutation=False):
            data = public_data(name, args, mutation)
            if name == "getProcedureGeneralInformation" and web_keyword:
                data["qualifications"][0]["summary"] = "python voor de juiste doelgroep"
            return data
        client._rpc = Mock(side_effect=rpc)
        client.package = Mock(wraps=client.package)
        client.download = Mock(side_effect=PublicAccessDenied("test", 403)) if denied else Mock(return_value=b"%PDF-test")
        detail = {**DETAIL, **({"aanbestedingNaam": title} if title else {})}
        captured = []
        def analyze(**kwargs):
            captured.append(json.loads(Path(kwargs["pdf_path"]).read_text(encoding="utf-8")))
            return {"status": "OK", "analysis": {"decision": "GO"}}
        with tempfile.TemporaryDirectory() as directory, patch.object(scanner, "PdfParseSupervisor") as parser, \
                patch.object(scanner, "collect_all_cpv", return_value=(["79620000"], {"79620000"} if cpv else {"71000000"})), \
                patch.object(scanner, "CPV_WHITELIST", {"79620000"}), patch.object(scanner, "KEYWORDS", ["python"]), \
                patch.object(scanner, "analyze_leidraad_with_openai", side_effect=analyze) as ai, \
                contextlib.redirect_stdout(io.StringIO()):
            parser.return_value.parse.return_value = (False, "", True) if timeout else (True, "python document" if keyword else "algemene voorwaarden", False)
            report = scanner.scan_recent(publication_items=[ITEM], detail_loader=lambda _: detail, documents_loader=lambda _: [],
                download_dir=directory, throttle_s=0, analyze_openai=True, tenpu_client=client)
            packets = list(Path(directory).rglob("tenpu_assessment_package.txt"))
            selected = json.loads((Path(directory) / "geselecteerde_leidraden.json").read_text(encoding="utf-8"))
        return report, client, ai, captured, len(packets), selected

    def test_cpv_rejection_never_fetches_tenpu_or_calls_ai(self):
        report, client, ai, captured, packets, _ = self.run_case(cpv=False, keyword=True, web_keyword=True)
        client.package.assert_not_called()
        client.download.assert_not_called()
        ai.assert_not_called()
        self.assertEqual(packets, 0)
        self.assertEqual(report["results"], [])

    def test_keyword_in_other_qualification_cannot_trigger_ai(self):
        report, client, ai, captured, packets, _ = self.run_case()
        client.package.assert_called_once()
        client.download.assert_called_once()
        ai.assert_not_called()
        self.assertEqual(packets, 0)
        self.assertIn("no_content_keyword_match", {e["reason"] for e in report["events"]})

    def test_document_or_matched_web_keyword_allows_complete_scoped_package(self):
        for web in (False, True):
            with self.subTest(web_keyword=web):
                report, client, ai, captured, packets, selected = self.run_case(keyword=not web, web_keyword=web)
                ai.assert_called_once()
                self.assertEqual(packets, 1)
                payload = captured[0]
                self.assertEqual(payload["publication"]["organisation"], DETAIL["opdrachtgeverNaam"])
                self.assertEqual(payload["publication"]["submission_deadline"], "2034-12-30")
                self.assertEqual(payload["tenpu"]["qualification"]["id"], "1")
                self.assertNotIn("Finance", json.dumps(payload))
                self.assertEqual(len(payload["documents"]), 1)
                self.assertTrue(payload["documents"][0]["text"])
                self.assertEqual(selected["selections"][0]["document_type"], "txt")
                self.assertEqual(database_scan.outcome(report)[0]["analysis"]["decision"], "GO")

    def test_mismatch_and_no_access_skip_without_ai_or_scan_error(self):
        for args, reason in [({"title": "Onbekende kwalificatie"}, "tenpu_qualification_unmatched"),
                              ({"denied": True, "web_keyword": True}, "tenpu_access_denied")]:
            with self.subTest(reason=reason):
                report, client, ai, captured, packets, _ = self.run_case(**args)
                ai.assert_not_called()
                self.assertEqual(packets, 0)
                self.assertIn(reason, {e["reason"] for e in report["events"]})
                self.assertEqual(database_scan.outcome(report), (None, None))

    def test_unread_document_suppresses_ai_even_if_web_keyword_matches(self):
        report, client, ai, captured, packets, _ = self.run_case(web_keyword=True, timeout=True)
        ai.assert_not_called()
        self.assertEqual(packets, 0)
        self.assertIn("tenpu_incomplete_documents", {e["reason"] for e in report["events"]})
        self.assertIsNotNone(database_scan.outcome(report)[1])

    def test_ai_receives_internal_text_package_without_uploading_unrelated_files(self):
        client = Mock()
        client.responses.create.return_value = SimpleNamespace(output_text='{"decision":"GO"}')
        sdk = SimpleNamespace(OpenAI=Mock(return_value=client))
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"openai": sdk}), \
                patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), \
                patch.object(scanner, "build_tender_analysis_prompt", return_value="Beoordeel"):
            path = Path(directory) / "tenpu_assessment_package.txt"
            path.write_text('{"publication":{"organisation":"ROC"},"documents":[]}', encoding="utf-8")
            result = scanner.analyze_leidraad_with_openai(str(path), "1", "Titel", "ROC", "2026-12-03", [])
        self.assertEqual(result["status"], "OK")
        client.files.create.assert_not_called()
        content = client.responses.create.call_args.kwargs["input"][0]["content"]
        self.assertIn('"organisation":"ROC"', content[1]["text"])

    def test_database_reuses_one_client_and_finishes_skips_without_errors(self):
        root = Path(__file__).resolve().parents[1]
        config = load_config(root / "profiles/hob.json")
        config["scan"]["analyze_openai"] = False
        store = Mock()
        store.company_lock.return_value = contextlib.nullcontext()
        store.start_run.return_value = "test-run"
        store.company.return_value = {"retrieved_through": None, "last_completed_day": None}
        store.pending.return_value = [{"publication_id": str(i), "attempts": 0} for i in range(3)]
        store.unfinished_count.return_value = 0
        reports = [{"events": [{"reason": reason}], "results": []} for reason in
                   ("no_content_keyword_match", "tenpu_access_denied", "tenpu_qualification_unmatched")]
        with tempfile.TemporaryDirectory() as directory, patch.object(database_scan, "apply_config"), \
                patch.object(database_scan, "selection_digest", return_value="config"), \
                patch.object(database_scan, "retrieve_items", return_value=iter([])), \
                patch.object(database_scan, "PublicTenpuClient") as constructor, \
                patch.object(database_scan, "process_one", side_effect=reports) as process, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertTrue(database_scan.run_scan(Mock(), store, config, directory, date(2026, 12, 4)))
            saved = json.loads((Path(directory) / "database_run.json").read_text(encoding="utf-8"))
        constructor.assert_called_once()
        constructor.return_value.close.assert_called_once()
        self.assertTrue(all(call.kwargs["tenpu_client"] is constructor.return_value for call in process.call_args_list))
        self.assertEqual(saved["status"], "complete")
        self.assertIsNone(saved["error"])
        self.assertTrue(all(call.args[1:] == (None, None) for call in store.save_processing.call_args_list))
        self.assertNotIn("publication_retry_required", output.getvalue())
        self.assertIn("skipped_qualification_unmatched", output.getvalue())
