"""Read public Tenpu source material and match qualifications locally, without AI."""
from copy import deepcopy
import json
from pathlib import Path
import re
import tempfile
import unicodedata
from urllib.parse import urlsplit

import requests

from mercell_public import PublicAccessDenied, PublicRequestFailed, PUBLIC_USER_AGENT


API = "https://app.tenpu.eu/api/trpc/"


class QualificationMismatch(RuntimeError):
    pass


def procedure_id(platform):
    for url in (platform.get("url"), platform.get("sender_url")):
        if not url:
            continue
        parsed = urlsplit(url)
        match = re.fullmatch(r"/public/tender/([a-z_]+)/(\d+)(?:/(?:general|documents))?/?", parsed.path)
        if parsed.scheme == "https" and parsed.hostname == "app.tenpu.eu" and match:
            return match.group(2)
    return None


def normalized_title(title):
    return "".join(c for c in unicodedata.normalize("NFKC", title).casefold() if c.isalnum())


def choose_qualification(general, title):
    qualifications = general.get("qualifications") or []
    if not isinstance(qualifications, list) or any(not isinstance(q, dict) or not isinstance(q.get("title"), str) or "id" not in q for q in qualifications):
        raise PublicRequestFailed("Onverwachte Tenpu-kwalificatiegegevens")
    if not qualifications and general.get("procedureType") != "DPS":
        return None
    matches = [q for q in qualifications if normalized_title(q.get("title", "")) == normalized_title(title)]
    if len(matches) != 1:
        raise QualificationMismatch("Kwalificatie niet eenduidig gekoppeld aan de TenderNed-titel; overgeslagen")
    return deepcopy(matches[0])


class PublicTenpuClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({"User-Agent": PUBLIC_USER_AGENT})
        self.cache = {}
        self.files = tempfile.TemporaryDirectory(prefix="tenderscan-tenpu-")

    def close(self):
        self.session.close()
        self.files.cleanup()

    def _request(self, method, url, **kwargs):
        try:
            response = self.session.request(method, url, timeout=(10, 60), allow_redirects=False, **kwargs)
        except requests.RequestException:
            raise PublicRequestFailed("Tenpu-netwerkfout; openbare toegang niet vastgesteld") from None
        if response.status_code in {401, 403, 404, 410}:
            raise PublicAccessDenied("tenpu_anonymous_access_unavailable", response.status_code)
        if response.status_code in {301, 302, 303, 307, 308}:
            if re.search(r"/(?:auth|login|signin)(?:/|\?|$)", response.headers.get("Location", ""), re.I):
                raise PublicAccessDenied("tenpu_login_required", response.status_code)
            raise PublicRequestFailed("Onverwachte Tenpu-doorverwijzing")
        if response.status_code != 200:
            raise PublicRequestFailed(f"Tenpu HTTP {response.status_code}; toegang niet vastgesteld")
        return response

    def _rpc(self, name, args, mutation=False):
        key = (name, json.dumps(args, sort_keys=True))
        if not mutation and key in self.cache:
            return deepcopy(self.cache[key])
        payload = {"json": args}
        response = self._request("POST" if mutation else "GET", API + "public." + name,
                                 **({"json": payload} if mutation else {"params": {"input": json.dumps(payload)}}))
        try:
            data = response.json()
            if "error" in data:
                error = data["error"]["json"].get("data", {})
                if error.get("code") in {"UNAUTHORIZED", "FORBIDDEN", "NOT_FOUND"}:
                    raise PublicAccessDenied("tenpu_anonymous_access_unavailable", error.get("httpStatus"))
                raise PublicRequestFailed("Tenpu API-fout; inhoud niet volledig beschikbaar")
            result = data["result"]["data"]["json"]
        except (ValueError, KeyError, TypeError):
            raise PublicRequestFailed("Onverwachte Tenpu-response") from None
        if not mutation:
            self.cache[key] = deepcopy(result)
        return result

    def _documents(self, pid, qualification):
        rows, seen, page, expected = [], set(), 1, None
        while page <= 1000:
            data = self._rpc("getPaginatedProcedureDocuments", {"id": pid, "page": page, "pageSize": 10})
            try:
                pagination, files = data["pagination"], data["files"]
                total = pagination["totalCount"]
                if not isinstance(files, list) or type(total) is not int or (expected is not None and total != expected):
                    raise ValueError()
                expected = total
                for file in files:
                    fid = file["id"]
                    if not isinstance(fid, str) or not fid.isdigit() or fid in seen or not isinstance(file["name"], str):
                        raise ValueError()
                    seen.add(fid)
                    scope = file.get("qualificationId")
                    if scope is None or (qualification and str(scope) == str(qualification["id"])):
                        rows.append(file)
                if not pagination["hasNextPage"]:
                    if len(seen) != expected:
                        raise ValueError()
                    break
                if not files:
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise PublicRequestFailed("Onvolledige of gewijzigde Tenpu-documentlijst") from None
            page += 1
        else:
            raise PublicRequestFailed("Tenpu-paginalimiet bereikt")
        documents = []
        for file in rows:
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", file["name"]).strip(". ") or "document"
            name = file["id"] + "_" + name
            documents.append({"documentNaam": name, "typeDocument": {"code": name.rsplit(".", 1)[-1].lower()},
                              "links": {"download": {"href": API + "public.downloadPublicProcedureFile"}},
                              "_tenpu_procedure_id": pid, "_tenpu_file_id": file["id"], "_source": "Tenpu"})
        return documents

    def package(self, platform, title):
        pid = procedure_id(platform)
        general = self._rpc("getProcedureGeneralInformation", {"id": pid})
        if not isinstance(general, dict):
            raise PublicRequestFailed("Onverwachte Tenpu-proceduregegevens")
        qualification = choose_qualification(general, title)
        listed = self._rpc("getProcedureQuestionnaires", {"id": pid})
        try:
            listed = listed["questionnaires"]
            if not isinstance(listed, list) or any(not isinstance(q, dict) for q in listed):
                raise ValueError()
            selected = [q for q in listed if (q.get("qualification") is None and (qualification is None or q.get("lotContext") is None)) or (
                qualification and normalized_title(q["qualification"]["title"]) == normalized_title(qualification["title"]))]
            if qualification and sum(q.get("qualification") is not None for q in selected) != 1:
                raise QualificationMismatch("Kwalificatievragenlijst niet eenduidig gekoppeld; overgeslagen")
            questionnaires = []
            for entry in selected:
                qid = entry["id"]
                full = self._rpc("getProcedureQuestionnaire", {"procedureId": pid, "questionnaireId": qid})["questionnaire"]
                questions = []
                for row in full["tableRows"]:
                    if row["type"] != "question":
                        continue
                    question = self._rpc("getProcedureQuestion", {"procedureId": pid, "questionnaireId": qid,
                                                                  "questionId": row["questionId"]})["question"]
                    if not isinstance(question.get("description"), str):
                        raise ValueError()
                    questions.append({"id": question["id"], "title": question["title"],
                                      "classification": question.get("classification"), "knockout": row.get("KO"),
                                      "description": question["description"]})
                questionnaires.append({"id": qid, "title": full["title"], "qualification": entry.get("qualification"),
                                       "questions": questions})
        except (KeyError, TypeError, ValueError):
            raise PublicRequestFailed("Onvolledige Tenpu-vragenlijst; geen beoordeling mogelijk") from None
        # Do not include the other qualifications, even in keyword-searchable metadata.
        context = {"procedure_id": pid, "source_url": platform["url"],
                   "general": {key: general.get(key) for key in ("organizationName", "summary", "deadlineDate", "procedureType")},
                   "qualification": {key: qualification.get(key) for key in ("id", "title", "summary", "mainClassificationCode")} if qualification else None,
                   "questionnaires": questionnaires}
        text = "\n".join([general.get("summary") or "", (qualification or {}).get("title", ""),
                          (qualification or {}).get("summary") or ""] +
                         [q["title"] + "\n" + q["description"] for form in questionnaires for q in form["questions"]])
        return {"documents": self._documents(pid, qualification), "context": context, "text": text}

    def download(self, pid, fid):
        if not str(pid).isdigit() or not str(fid).isdigit():
            raise PublicRequestFailed("Ongeldige Tenpu-bestandsidentificatie")
        cached = Path(self.files.name) / f"{pid}-{fid}.bin"
        if cached.exists():
            return cached.read_bytes()
        signed = self._rpc("downloadPublicProcedureFile", {"procedureId": str(pid), "fileId": str(fid)}, mutation=True)
        url = signed.get("url") if isinstance(signed, dict) else None
        if not isinstance(url, str):
            raise PublicRequestFailed("Tenpu gaf geen documentlink")
        host = urlsplit(url)
        if host.scheme != "https" or not host.hostname or not host.hostname.endswith(".blob.core.windows.net") or host.username or host.password:
            raise PublicRequestFailed("Onverwachte Tenpu-downloadhost")
        response = self._request("GET", url)
        if "text/html" in response.headers.get("Content-Type", "").lower():
            raise PublicAccessDenied("tenpu_document_not_public", 200)
        cached.write_bytes(response.content)
        return response.content


def assessment_package(output_dir, publication, context, documents, keywords, inventory):
    """Called only after CPV and relevant-content keyword matches."""
    sources = []
    for document in documents:
        if document.get("read_status") != "OK":
            raise PublicRequestFailed("Tenpu-beoordelingspakket bevat ongelezen documenten")
        path = document.get("text_path")
        if not path or not Path(path).is_file():
            raise PublicRequestFailed("Tenpu-documenttekst ontbreekt")
        sources.append({"name": document["title"], "text": Path(path).read_text(encoding="utf-8"),
                        "source_url": context["source_url"], "local_filename": Path(document["path"]).name})
    payload = {"publication": publication, "tenpu": context, "documents": sources,
               "unread_document_types": [d for d in inventory if d["type"].lower() not in {"pdf", "docx", "zip"}]}
    path = Path(output_dir) / "tenpu_assessment_package.txt"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"name": "Tenpu beoordelingspakket", "path": str(path), "document_type": "txt",
            "score": 0, "title_hits": ["algemene stukken en gekoppelde kwalificatie"],
            "keyword_hits": keywords, "source": "Tenpu", "read_status": "OK"}
