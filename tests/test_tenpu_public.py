from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

import requests

from mercell_public import PublicAccessDenied, PublicRequestFailed
from tenpu_public import PublicTenpuClient, QualificationMismatch, choose_qualification, procedure_id


PLATFORM = {"url": "https://app.tenpu.eu/public/tender/dps/1412"}
GENERAL = {"procedureType": "DPS", "organizationName": "DAS beheerder", "summary": "Algemene toelating",
           "qualifications": [{"id": "1", "title": "DAS Inhuur - ICT", "summary": "Beheer van systemen"},
                              {"id": "2", "title": "DAS Inhuur - Finance", "summary": "python alleen voor Finance"}]}
FORMS = {"questionnaires": [{"id": "10", "title": "Algemeen", "qualification": None},
                            {"id": "11", "qualification": {"title": "DAS Inhuur - ICT"}},
                            {"id": "12", "qualification": {"title": "DAS Inhuur - Finance"}}]}


def public_data(name, args, mutation=False):
    if name == "getProcedureGeneralInformation":
        return deepcopy(GENERAL)
    if name == "getProcedureQuestionnaires":
        return deepcopy(FORMS)
    if name == "getProcedureQuestionnaire":
        return {"questionnaire": {"title": "Bronvragen", "tableRows": [
            {"type": "question", "questionId": args["questionnaireId"], "KO": True}]}}
    if name == "getProcedureQuestion":
        return {"question": {"id": args["questionId"], "title": "Eis", "description":
            "python alleen in Finance-vraag" if args["questionnaireId"] == "12" else "Geldige bewijsstukken"}}
    if name == "getPaginatedProcedureDocuments":
        return {"files": [{"id": "21", "name": "Algemeen.pdf"},
                          {"id": "22", "name": "Finance.pdf", "qualificationId": "2"}],
                "pagination": {"totalCount": 2, "hasNextPage": False}}
    raise AssertionError(name)


class TenpuPublicTests(unittest.TestCase):
    def setUp(self):
        self.client = PublicTenpuClient()
        self.addCleanup(self.client.close)

    def test_exact_normalized_match_only_and_unknown_or_ambiguous_is_skipped(self):
        self.assertEqual(choose_qualification(GENERAL, " DAS INHUUR — ICT ")["id"], "1")
        for title in ("ICT", "DAS Inhuur", "DAS Inhuur - Juristen"):
            with self.assertRaises(QualificationMismatch):
                choose_qualification(GENERAL, title)
        general = deepcopy(GENERAL)
        general["qualifications"].append(deepcopy(general["qualifications"][0]))
        with self.assertRaises(QualificationMismatch):
            choose_qualification(general, "DAS Inhuur - ICT")

    def test_other_qualifications_never_enter_keyword_text_or_document_set(self):
        self.client._rpc = Mock(side_effect=public_data)
        package = self.client.package(PLATFORM, "DAS Inhuur - ICT")
        self.assertNotIn("python", package["text"])
        self.assertNotIn("Finance", json.dumps(package["context"]))
        self.assertEqual([d["_tenpu_file_id"] for d in package["documents"]], ["21"])
        question_calls = [c.args[1] for c in self.client._rpc.call_args_list if c.args[0] == "getProcedureQuestion"]
        self.assertEqual({c["questionnaireId"] for c in question_calls}, {"10", "11"})

    def test_mismatch_stops_before_document_or_questionnaire_requests(self):
        self.client._rpc = Mock(side_effect=public_data)
        with self.assertRaises(QualificationMismatch):
            self.client.package(PLATFORM, "Onbekende kwalificatie")
        self.assertEqual([c.args[0] for c in self.client._rpc.call_args_list], ["getProcedureGeneralInformation"])

    def test_common_metadata_and_questions_are_fetched_once_across_qualifications(self):
        def request(method, url, **kwargs):
            args = json.loads(kwargs["params"]["input"])["json"]
            name = url.rsplit("public.", 1)[-1]
            response = Mock(status_code=200, headers={})
            response.json.return_value = {"result": {"data": {"json": public_data(name, args)}}}
            return response
        self.client.session.request = Mock(side_effect=request)
        self.client.package(PLATFORM, "DAS Inhuur - ICT")
        self.client.package(PLATFORM, "DAS Inhuur - Finance")
        calls = self.client.session.request.call_args_list
        for name in ("getProcedureGeneralInformation", "getProcedureQuestionnaires", "getPaginatedProcedureDocuments"):
            self.assertEqual(sum(c.args[1].endswith(name) for c in calls), 1)
        general_questions = [c for c in calls if c.args[1].endswith("getProcedureQuestion") and
                             json.loads(c.kwargs["params"]["input"])["json"]["questionnaireId"] == "10"]
        self.assertEqual(len(general_questions), 1)

    def test_document_downloads_are_cached_without_persisting_signed_urls(self):
        signed = Mock(status_code=200, headers={})
        signed.json.return_value = {"result": {"data": {"json": {"url": "https://x.blob.core.windows.net/test?sig=temporary"}}}}
        blob = Mock(status_code=200, headers={"Content-Type": "application/pdf"}, content=b"%PDF-test")
        self.client.session.request = Mock(side_effect=[signed, blob])
        self.assertEqual(self.client.download("1412", "21"), b"%PDF-test")
        self.assertEqual(self.client.download("1412", "21"), b"%PDF-test")
        self.assertEqual(self.client.session.request.call_count, 2)
        self.assertNotIn("temporary", json.dumps(self.client.cache))
        self.assertEqual([p.read_bytes() for p in Path(self.client.files.name).iterdir()], [b"%PDF-test"])

    def test_no_access_and_schema_or_network_failures_are_distinguished(self):
        for status in (401, 403, 404):
            self.client.session.request = Mock(return_value=Mock(status_code=status))
            with self.assertRaises(PublicAccessDenied):
                self.client._rpc("getProcedureGeneralInformation", {"id": "1412"})
        self.client.session.request = Mock(side_effect=requests.Timeout)
        with self.assertRaises(PublicRequestFailed):
            self.client._rpc("getProcedureGeneralInformation", {"id": "1412"})
        self.client.session.request = Mock(return_value=Mock(status_code=200, json=Mock(return_value={"changed": "schema"})))
        with self.assertRaises(PublicRequestFailed):
            self.client._rpc("getProcedureGeneralInformation", {"id": "1412"})

    def test_pagination_must_be_complete_and_unique(self):
        self.client._rpc = Mock(side_effect=[
            {"files": [{"id": "1", "name": "A.pdf"}], "pagination": {"totalCount": 2, "hasNextPage": True}},
            {"files": [{"id": "1", "name": "A.pdf"}], "pagination": {"totalCount": 2, "hasNextPage": False}}])
        with self.assertRaises(PublicRequestFailed):
            self.client._documents("1412", None)

    def test_routes_only_accept_public_tenpu_procedures(self):
        self.assertEqual(procedure_id(PLATFORM), "1412")
        self.assertIsNone(procedure_id({"url": "https://app.tenpu.eu.attacker.test/public/tender/dps/1412"}))
