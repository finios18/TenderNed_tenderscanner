import unittest
from unittest.mock import Mock

import requests

from mercell_public import PublicMercellClient, PublicAccessDenied, PublicRequestFailed, tender_id
import database_scan


def response(data=None, status=200, headers=None, content=b"document"):
    result = Mock(status_code=status, headers=headers or {}, content=content)
    result.json.return_value = data
    return result


class PublicMercellTests(unittest.TestCase):
    def setUp(self):
        self.client = PublicMercellClient()
        self.client.session.get = Mock()
        self.addCleanup(self.client.close)

    def test_only_source_to_contract_today_routes_are_supported(self):
        self.assertEqual(tender_id({"url": "https://s2c.mercell.com/today/245853"}), 245853)
        for url in ("http://s2c.mercell.com/today/1", "https://s2c.mercell.com.attacker.test/today/1",
                    "https://s2c.mercell.com/today/not-an-id", "https://app.tenpu.eu/public/tender/dps/1"):
            self.assertIsNone(tender_id({"url": url}))

    def test_public_document_list_includes_surveys_and_attachments_and_deduplicates(self):
        self.client.session.get.side_effect = [response({"TenderId": 1}), response([
                {"Rounds": [{"Surveys": [{"ExportDocuments": [{"DocumentId": 4, "Name": "Leidraad.pdf"}]}],
                         "DeletedDocumentRequirements": [{"DocumentId": 6, "Name": "Oud.pdf"}],
                         "DocumentRequirements": [{"DocumentId": 5, "Name": "../Bijlage.docx"},
                                                  {"DocumentId": 4, "Name": "Leidraad.pdf"}]}]}])]
        docs = self.client.documents(1)
        self.assertEqual(len(docs), 2)
        self.assertEqual({d["_mercell_document_id"] for d in docs}, {4, 5})
        self.assertTrue(all("/" not in doc["documentNaam"] for doc in docs))
        self.assertEqual(docs[0]["_mercell_document_id"], 5)
        self.assertEqual(docs[0]["_source"], "Mercell")
        self.assertFalse(self.client.session.trust_env)
        self.assertNotIn("Authorization", self.client.session.headers)

    def test_access_denial_and_login_are_normal_skips(self):
        for status in (401, 403, 404, 410):
            with self.subTest(status=status):
                self.client.session.get.return_value = response(status=status)
                with self.assertRaises(PublicAccessDenied):
                    self.client.documents(1)
        self.client.session.get.return_value = response(status=302, headers={"Location": "https://identity.s2c.mercell.com/login"})
        with self.assertRaisesRegex(PublicAccessDenied, "login_required"):
            self.client.documents(1)

    def test_service_failures_are_not_mislabeled_as_private(self):
        for status in (429, 500, 503):
            with self.subTest(status=status):
                self.client.session.get.return_value = response(status=status)
                with self.assertRaises(PublicRequestFailed):
                    self.client.documents(1)
        self.client.session.get.side_effect = requests.Timeout
        with self.assertRaises(PublicRequestFailed):
            self.client.documents(1)

    def test_empty_public_document_list_is_not_an_access_denial(self):
        self.client.session.get.side_effect = [response({"TenderId": 1}), response([])]
        self.assertEqual(self.client.documents(1), [])

    def test_unexpected_api_shape_is_not_an_empty_list(self):
        self.client.session.get.side_effect = [response({"TenderId": 1}), response({"changed": "schema"})]
        with self.assertRaises(PublicRequestFailed):
            self.client.documents(1)

    def test_signed_download_is_resolved_fresh_and_checked(self):
        url = "https://hubblobs.blob.core.windows.net/public/document?temporary-signature=test"
        self.client.session.get.side_effect = [response({"Url": url}), response(content=b"PK-test")]
        self.assertEqual(self.client.download(4), b"PK-test")
        self.assertEqual(self.client.session.get.call_args.args[0], url)
        self.assertFalse(self.client.session.get.call_args.kwargs["allow_redirects"])

    def test_signed_download_denied_or_login_html_never_becomes_document_text(self):
        url = "https://hubblobs.blob.core.windows.net/public/document"
        for final in (response(status=403), response(headers={"Content-Type": "text/html"}, content=b"login")):
            self.client.session.get.side_effect = [response({"Url": url}), final]
            with self.assertRaises(PublicAccessDenied):
                self.client.download(4)

    def test_download_cannot_target_an_unexpected_host(self):
        self.client.session.get.return_value = response({"Url": "https://127.0.0.1/private"})
        with self.assertRaises(PublicRequestFailed):
            self.client.download(4)
        self.assertEqual(self.client.session.get.call_count, 1)

    def test_denial_never_retries_or_uses_a_partial_ai_result(self):
        report = {"events": [{"reason": "mercell_access_denied"}, {"reason": "pdf_timeout"}],
                  "results": [{"status": "OK", "analysis": {"decision": "GO"}}]}
        self.assertEqual(database_scan.outcome(report), (None, None))
        for reason in ("mercell_no_public_documents", "external_platform_unsupported"):
            self.assertEqual(database_scan.outcome({"events": [{"reason": reason}], "results": []}), (None, None))
        self.assertIsNotNone(database_scan.outcome({"events": [{"reason": "mercell_request_failed"}], "results": []})[1])
