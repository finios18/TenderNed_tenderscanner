"""Anonymous access to documents exposed by Mercell Source-to-Contract Today.

Uses the same read-only routes as the public website. Never logs in, expresses
interest, accepts invitations, or persists expiring signed download URLs.
"""
import re
from urllib.parse import urlsplit

import requests


API = "https://api.s2c.mercell.com/api/v1"
PUBLIC_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class PublicAccessDenied(RuntimeError):
    def __init__(self, reason, status=None):
        super().__init__(reason)
        self.reason, self.status = reason, status


class PublicRequestFailed(RuntimeError):
    pass


def tender_id(platform):
    for url in (platform.get("url"), platform.get("sender_url")):
        if not url:
            continue
        parsed = urlsplit(url)
        match = re.fullmatch(r"/today/(\d+)/?", parsed.path)
        if parsed.scheme == "https" and parsed.hostname == "s2c.mercell.com" and match:
            return int(match.group(1))
    return None


def _document_rows(value):
    found = {}
    def walk(node):
        if isinstance(node, dict):
            if type(node.get("DocumentId")) is int and node["DocumentId"] > 0 and isinstance(node.get("Name"), str):
                found[node["DocumentId"]] = node
            # Prefer original attachments over generated survey PDFs at equal
            # guide-title priority, and never fetch documents marked deleted.
            keys = sorted(node, key=lambda key: key != "DocumentRequirements")
            for key in keys:
                if not key.startswith("Deleted"):
                    walk(node[key])
        elif isinstance(node, list):
            for child in node:
                walk(child)
    walk(value)
    return list(found.values())


class PublicMercellClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.trust_env = False  # no ambient .netrc credentials
        self.session.headers.update({"User-Agent": PUBLIC_USER_AGENT,
                                     "Origin": "https://s2c.mercell.com",
                                     "Referer": "https://s2c.mercell.com/"})

    def close(self):
        self.session.close()

    def _get(self, url, params=None):
        try:
            response = self.session.get(url, params=params, timeout=(10, 60), allow_redirects=False)
        except requests.RequestException:
            raise PublicRequestFailed("Mercell-netwerkfout; openbare toegang niet vastgesteld") from None
        if response.status_code in {401, 403}:
            raise PublicAccessDenied("anonymous_access_denied", response.status_code)
        if response.status_code in {404, 410}:
            raise PublicAccessDenied("public_resource_unavailable", response.status_code)
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("Location", "")
            target = urlsplit(location)
            if target.hostname == "identity.s2c.mercell.com" or re.search(r"/(?:login|signin|authorize)(?:/|\?|$)", location, re.I):
                raise PublicAccessDenied("login_required", response.status_code)
            raise PublicRequestFailed("Onverwachte Mercell-doorverwijzing; toegang niet vastgesteld")
        if response.status_code != 200:
            raise PublicRequestFailed(f"Mercell HTTP {response.status_code}; toegang niet vastgesteld")
        return response

    def _json(self, route, **params):
        response = self._get(f"{API}/{route}", params=params)
        try:
            return response.json()
        except ValueError:
            raise PublicRequestFailed("Onverwachte Mercell-response; geen geldige JSON") from None

    def documents(self, tid):
        detail = self._json("PublishedTender/GetPublishedTenderDetails", tenderId=tid)
        if not isinstance(detail, dict) or detail.get("TenderId") != tid:
            raise PublicRequestFailed("Onverwachte Mercell-publicatiegegevens")
        requirements = self._json("PublishedTender/GetPublishedTenderRoundAndRequirementsData", tenderId=tid)
        if not isinstance(requirements, list):
            raise PublicRequestFailed("Onverwachte Mercell-documentlijst")
        # Only document objects returned by public routes; never guess document IDs.
        rows = _document_rows([detail.get("TenderDescriptionDocuments", []), requirements])
        documents = []
        for row in rows:
            did = row["DocumentId"]
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", row["Name"]).strip(". ") or "document"
            name = f"{did}_{name}"  # unique across rounds, and safe as a local filename
            extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            documents.append({"documentNaam": name, "typeDocument": {"code": extension},
                              "links": {"download": {"href": f"{API}/DefaultDocument/GetSignedUrlByDocumentId?documentId={did}"}},
                              "_mercell_document_id": did, "_source": "Mercell"})
        return documents

    def download(self, document_id):
        signed = self._json("DefaultDocument/GetSignedUrlByDocumentId", documentId=document_id)
        url = signed.get("Url") if isinstance(signed, dict) else None
        if not isinstance(url, str):
            raise PublicRequestFailed("Mercell gaf geen openbare documentlink")
        target = urlsplit(url)
        if target.scheme != "https" or not target.hostname or target.username or target.password or not (
                target.hostname.endswith(".blob.core.windows.net") or target.hostname == "api.s2c.mercell.com"):
            raise PublicRequestFailed("Onverwachte Mercell-documenthost")
        response = self._get(url)
        # Do not let a successful HTML login/error page be parsed as a document.
        if "text/html" in response.headers.get("Content-Type", "").lower():
            raise PublicAccessDenied("document_not_available_anonymously", 200)
        return response.content
