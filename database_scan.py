"""Opt-in persistent scan route; legacy tender_scan.py remains independently usable."""
import argparse
from datetime import date, datetime, timedelta
from email.message import EmailMessage
import hashlib
import json
import os
from pathlib import Path
import smtplib
import traceback
from ssl import create_default_context
from zoneinfo import ZoneInfo

from go_mail_report import create_mail_report
from scanner_config import apply_config, load_config
from scanner_database import DatabaseError, Store, connect_database
from publication_platform import external_platform
from tenpu_public import PublicTenpuClient


class IncompleteRetrieval(RuntimeError):
    pass


class IncompleteScan(RuntimeError):
    """Controlled operational message, safe for console and stored run status."""


def error_message(exc):
    if isinstance(exc, (IncompleteRetrieval, IncompleteScan, DatabaseError)):
        return str(exc)
    # Exception messages and source lines can contain credentials or request data.
    frames = traceback.extract_tb(exc.__traceback__)
    location = " > ".join(f"{Path(f.filename).name}:{f.lineno} ({f.name})" for f in frames)
    return f"Onverwachte fout ({type(exc).__name__})" + (f"; locatie: {location}" if location else "")


def log_event(event, **fields):
    print(json.dumps({"timestamp": datetime.now(ZoneInfo("Europe/Amsterdam")).isoformat(),
                      "event": event, **fields}, ensure_ascii=False), flush=True)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def selection_digest(config, scanner):
    return digest({"api": config["api"], "filters": config["filters"], "prompt": config["_prompt_text"],
                   "model": config["scan"].get("openai_model", scanner.OPENAI_MODEL_DEFAULT),
                   "ai": config["scan"]["analyze_openai"],
                   "zip_max_mb": config["scan"]["zip_max_mb"], "nested": config["scan"]["zip_follow_nested"],
                   "lead_document_keywords": scanner.AANBESTEDING_KEYWORDS,
                   "processor_version": 1 if config["scan"]["analyze_openai"] else 2})


def retrieval_window(first_date, retrieved_through, overlap_days, today):
    end = today - timedelta(days=1)
    start = first_date if retrieved_through is None else max(first_date, retrieved_through + timedelta(days=1-overlap_days))
    return start, end


def is_due(config, state, today):
    schedule = config["schedule"]
    start = date.fromisoformat(schedule["start_date"])
    last = state["last_completed_day"]
    if not schedule["enabled"] or today < start:
        return False
    interval = schedule["interval_days"]
    current_slot = start + timedelta(days=((today - start).days // interval) * interval)
    # Retry missed slots without shifting the next regular scan day.
    return last is None or last < current_slot


def strict_json(scanner, url, params=None):
    data = scanner.get_json(url, params=params)
    if data is None:
        raise IncompleteRetrieval("TenderNed-aanroep mislukt; ophaalvoortgang wordt niet verplaatst")
    return data


def publication_day(scanner, item):
    value = item.get("publicatieDatum") or item.get("datum") or item.get("publicationDate")
    try:
        parsed = scanner.parse_dt(value)
    except (ValueError, TypeError):
        parsed = None
    if parsed is None:
        raise IncompleteRetrieval("Publicatie zonder geldige publicatiedatum")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(ZoneInfo("Europe/Amsterdam"))
    return parsed.date()


def retrieve_items(scanner, start, end, max_pages):
    """Require stable totalElements and unique IDs; never treat API errors as empty pages."""
    seen, expected = set(), None
    for page in range(max_pages):
        params = scanner.build_tenderned_list_params(page=page, size=50)
        params.update(publicatieDatumPreset="AGP", publicatieDatumVanaf=start.isoformat(),
                      publicatieDatumTot=end.isoformat(), sort="tappublicatiedatum")
        data = strict_json(scanner, scanner.TNS_BASE, params)
        if not isinstance(data, dict) or not isinstance(data.get("content"), list):
            raise IncompleteRetrieval("Onverwachte lijstresponse van TenderNed")
        total = data.get("totalElements")
        if type(total) is not int or total < 0:
            raise IncompleteRetrieval("totalElements ontbreekt of is ongeldig; volledigheid kan niet worden vastgesteld")
        if expected is not None and total != expected:
            raise IncompleteRetrieval("Resultaataantal veranderde tijdens paginering; probeer opnieuw")
        expected = total
        items = data["content"]
        if len(items) > 50:
            raise IncompleteRetrieval("Onverwachte paginagrootte")
        for item in items:
            if not isinstance(item, dict):
                raise IncompleteRetrieval("Ongeldige publicatie in lijst")
            pid = str(item.get("publicatieId") or item.get("id") or "")
            if not pid.isdigit() or pid in seen:
                raise IncompleteRetrieval("Ontbrekende of dubbele publicatie-ID tijdens paginering")
            if not start <= publication_day(scanner, item) <= end:
                raise IncompleteRetrieval("TenderNed gaf een publicatie buiten het gevraagde datumvenster")
            seen.add(pid)
            if len(seen) > expected:
                raise IncompleteRetrieval("Meer publicaties dan totalElements")
            yield pid, item
        if len(seen) == expected:
            return
        if not items or data.get("last") is True:
            raise IncompleteRetrieval("Pagina's eindigen vóór het verwachte resultaataantal")
    raise IncompleteRetrieval("Paginalimiet bereikt vóór alle publicaties zijn opgehaald")


def metadata(scanner, publication_id, item):
    detail = strict_json(scanner, f"{scanner.TNS_BASE}/{publication_id}")
    if not isinstance(detail, dict) or not detail:
        raise IncompleteRetrieval("Onverwachte detailresponse")
    platform = external_platform(item, detail)
    if platform:
        log_event("external_platform_detected", publication_id=str(publication_id), **platform)
    # Rejected CPV publications do not need document lists.
    _, cpv = scanner.collect_all_cpv(item, detail)
    documents = []
    if cpv & scanner.CPV_WHITELIST:
        data = strict_json(scanner, f"{scanner.TNS_BASE}/{publication_id}/documenten")
        documents = data if isinstance(data, list) else data.get("documenten") if isinstance(data, dict) else None
        if not isinstance(documents, list) or any(not isinstance(doc, dict) for doc in documents):
            raise IncompleteRetrieval("Onverwachte documentenresponse")
    return {"item": item, "detail": detail, "documents": documents}


def outcome(report, ai_enabled=True):
    reasons = {event["reason"] for event in report["events"]}
    if reasons & {"mercell_access_denied", "tenpu_access_denied", "tenpu_qualification_unmatched"}:
        # A partial document set must not produce an assessment or a retry loop.
        return None, None
    terminal = {"cpv_no_match", "no_content_keyword_match", "unsupported_document_type",
                "nested_zip_disabled", "zip_no_supported_documents", "openai_no_go", "openai_maybe", "openai_disabled",
                "no_documents_available", "no_leidraad",
                "external_documents_required",
                "mercell_no_public_documents", "external_platform_unsupported",
                "tenpu_incomplete_documents",
                "pdf_no_extractable_text", "docx_no_extractable_text", "empty_document"}
    # An empty, successfully retrieved document list or an unmatched guide title
    # is a reported skip, not a technical failure that retrying can resolve.
    # Changed metadata/documents still trigger processing via the fingerprint.
    # Technical failures and incomplete documents win over a negative keyword/CPV result.
    incomplete = reasons - terminal
    if incomplete:
        return None, ", ".join(sorted(incomplete))
    if not ai_enabled and report.get("filter_matches"):
        result = report["filter_matches"][0]
        if result.get("status") != "FILTER_MATCH" or not result.get("matched_cpv_codes") or not result.get("keyword_hits"):
            return None, "Ongeldig filterresultaat"
        return result, None
    results = report["results"]
    if results:
        result = results[0]
        analysis = result.get("analysis")
        decision = str(analysis.get("decision", "")).strip().upper() if isinstance(analysis, dict) else ""
        if result.get("status") != "OK" or decision not in {"GO", "MAYBE", "NO_GO"}:
            return None, "Ongeldig AI-oordeel"
        result["analysis"]["decision"] = decision
        return result, None
    if not reasons:
        return None, "Publicatie zonder vastgestelde verwerkingsuitkomst"
    return None, None


def process_one(scanner, config, row, output_dir, tenpu_client=None):
    payload = row["payload"]
    settings = config["scan"]
    return scanner.scan_recent(
        publication_items=[payload["item"]],
        detail_loader=lambda _: payload["detail"], documents_loader=lambda _: payload["documents"],
        download_dir=str(output_dir), throttle_s=settings["throttle"],
        zip_max_mb=settings["zip_max_mb"], zip_follow_nested=settings["zip_follow_nested"],
        analyze_openai=settings["analyze_openai"],
        openai_model=settings.get("openai_model", scanner.OPENAI_MODEL_DEFAULT), tenpu_client=tenpu_client)


def smtp_settings():
    names = ("SMTP_SERVER", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "MAIL_TO")
    if any(not os.environ.get(name) for name in names):
        raise ValueError("SMTP_SERVER, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD en MAIL_TO zijn vereist voor e-mail")
    port = int(os.environ["SMTP_PORT"])
    if not 1 <= port <= 65535:
        raise ValueError("Ongeldige SMTP_PORT")
    return port


def deliver_mail(store, batch, output_dir, github_url, ai_enabled=True):
    port = smtp_settings()
    report = create_mail_report(batch["results"], output_dir, github_url, ai_enabled=ai_enabled)
    message = EmailMessage()
    message["Subject"] = report["subject"]
    message["From"] = os.environ["SMTP_USERNAME"]
    message["To"] = batch["recipient"]
    message["Message-ID"] = f"<tenderscanner-{batch['batch_id']}@tenderscanner.local>"
    message.set_content((Path(output_dir) / "mail_summary.txt").read_text(encoding="utf-8"))
    attachment = Path(report["attachments"]) if report["attachments"] else None
    if attachment is not None:
        message.add_attachment(attachment.read_bytes(), maintype="text", subtype="html", filename=attachment.name)
    context = create_default_context()
    factory = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    # Login/connection failure occurs before the sending marker, and is safe to retry.
    kwargs = {"context": context} if port == 465 else {}
    with factory(os.environ["SMTP_SERVER"], port, timeout=60, **kwargs) as smtp:
        if port != 465:
            smtp.starttls(context=context)
        smtp.login(os.environ["SMTP_USERNAME"], os.environ["SMTP_PASSWORD"])
        store.mail_status(batch["batch_id"], "sending")
        refused = smtp.send_message(message)
        if refused:
            raise IncompleteScan("Niet alle ontvangers hebben het bericht geaccepteerd; controleer mailbatch")
        store.mail_status(batch["batch_id"], "sent")


def run_scan(scanner, store, config, output_dir, today, scheduled=False, send_email=False, github_url=""):
    if "retrieval" not in config or "schedule" not in config:
        raise ValueError("Database-scans vereisen retrieval en schedule in het profiel")
    if config["scan"]["analyze_openai"] and not os.environ.get("OPENAI_API_KEY"):
        raise ValueError("OPENAI_API_KEY ontbreekt")
    if send_email:
        smtp_settings()
    apply_config(scanner, config)
    company_id, selection_hash = config["id"], selection_digest(config, scanner)
    with store.company_lock(company_id):
        first_date = date.fromisoformat(config["retrieval"]["first_publication_date"])
        state = store.company(company_id, first_date, selection_hash)
        if scheduled and not is_due(config, state, today):
            print("Bedrijf is vandaag niet aan de beurt")
            return False
        start, end = retrieval_window(first_date, state["retrieved_through"], config["retrieval"]["overlap_days"], today)
        if first_date > end:
            print("Nog geen volledige kalenderdag beschikbaar vanaf first_publication_date")
            return False
        run_id = store.start_run(company_id, start, end, github_url)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        results, issues, external_publications = [], [], []
        tenpu_client = PublicTenpuClient()
        retrieval_complete = False
        status, error, stage = "running", None, "retrieval"
        log_event("scan_started", run_id=str(run_id), company_id=company_id,
                  window_from=str(start), window_through=str(end),
                  zip_max_mb=config["scan"]["zip_max_mb"])
        try:
            if start <= end:
                for pid, item in retrieve_items(scanner, start, end, config["scan"]["pages"]):
                    payload = metadata(scanner, pid, item)
                    fingerprint = digest({"selection": selection_hash, "publication": payload})
                    store.save_publication(company_id, pid, fingerprint, selection_hash, payload)
                store.advance_retrieval(company_id, end)
            retrieval_complete = True
            stage = "processing"
            log_event("retrieval_complete", run_id=str(run_id))
            for row in store.pending(company_id, selection_hash):
                log_event("publication_started", run_id=str(run_id),
                          publication_id=row["publication_id"], attempts=row["attempts"])
                diagnostics = []
                processing_decision = "filtered_out"
                try:
                    # Refresh incomplete metadata/doc lists before a retry, including old publications.
                    if row["attempts"]:
                        payload = metadata(scanner, row["publication_id"], row["payload"]["item"])
                        fingerprint = digest({"selection": selection_hash, "publication": payload})
                        store.save_publication(company_id, row["publication_id"], fingerprint, selection_hash, payload)
                        row.update(payload=payload, fingerprint=fingerprint)
                    report = process_one(scanner, config, row, output_dir / "publications" / row["publication_id"], tenpu_client=tenpu_client)
                    external_publications.extend(report.get("external_publications", []))
                    result, retry_reason = outcome(report, ai_enabled=config["scan"]["analyze_openai"])
                    reasons = {event["reason"] for event in report["events"]}
                    if reasons & {"mercell_access_denied", "tenpu_access_denied"}:
                        processing_decision = "skipped_no_access"
                    elif "tenpu_qualification_unmatched" in reasons:
                        processing_decision = "skipped_qualification_unmatched"
                    elif "external_platform_unsupported" in reasons:
                        processing_decision = "skipped_unsupported_platform"
                    elif "mercell_no_public_documents" in reasons:
                        processing_decision = "skipped_no_public_documents"
                    if retry_reason:
                        diagnostics = [{key: event.get(key, "") for key in
                                        ("reason", "document_name", "document_type", "detail")}
                                       for event in report["events"]]
                except Exception as exc:
                    result, retry_reason = None, error_message(exc)
                store.save_processing(row, result, retry_reason)
                if result:
                    results.append(result)
                if retry_reason:
                    issue = {"publication_id": row["publication_id"], "reason": retry_reason,
                             "diagnostics": diagnostics}
                    issues.append(issue)
                    log_event("publication_retry_required", run_id=str(run_id), **issue)
                else:
                    log_event("publication_complete", run_id=str(run_id),
                              publication_id=row["publication_id"],
                              decision=("filter_match_not_ai_assessed" if result.get("status") == "FILTER_MATCH"
                                        else result["analysis"]["decision"]) if result else processing_decision)
            (output_dir / "current_scan_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            remaining = store.unfinished_count(company_id, selection_hash)
            stage = "mail" if send_email else "report"
            if send_email:
                # Prepared batches from earlier attempts are sent before new batches.
                # At most one batch per execution; remaining queued GO's are picked up next run.
                batch = store.prepare_mail(company_id, selection_hash, os.environ["MAIL_TO"])
                deliver_mail(store, batch, output_dir, github_url, ai_enabled=config["scan"]["analyze_openai"])
                if store.outstanding_mail_count(company_id, selection_hash):
                    raise IncompleteScan("Er staan nog resultaten klaar voor een volgende mailbatch")
            else:
                create_mail_report(results, output_dir, github_url, ai_enabled=config["scan"]["analyze_openai"])
            if remaining:
                stage = "processing"
                raise IncompleteScan(f"{remaining} publicaties wachten op herverwerking; "
                                     "zie publication_retry_required en database_run.json / processing_issues")
            stage = "finalize"
            store.complete_day(company_id, today)
            store.finish_run(run_id, "complete")
            status = "complete"
            log_event("scan_complete", run_id=str(run_id), analyzed=len(results))
            return True
        except Exception as exc:
            # Store a controlled error; do not persist potentially secret-bearing exception text.
            error = error_message(exc)
            status = "incomplete" if retrieval_complete else "failed"
            log_event("scan_failed", run_id=str(run_id), stage=stage, status=status,
                      error=error, processing_issue_count=len(issues))
            store.finish_run(run_id, status, error)
            raise
        finally:
            tenpu_client.close()
            (output_dir / "external_publications.json").write_text(json.dumps({
                "run_id": run_id, "publications": external_publications,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            (output_dir / "database_run.json").write_text(json.dumps({
                "run_id": run_id, "company_id": company_id, "window_from": str(start), "window_through": str(end),
                "retrieval_complete": retrieval_complete, "processing_issues": issues,
                "status": status, "stage": stage, "error": error,
                "zip_max_mb": config["scan"]["zip_max_mb"],
            }, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--output-dir", default="recent_downloads")
    parser.add_argument("--check-connection", action="store_true")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        with connect_database() as connection:
            if args.check_connection:
                try:
                    for table in ("companies", "runs", "publications", "notifications", "mail_batches"):
                        # Fixed internal table names; never supplied by the user.
                        connection.execute(f"SELECT * FROM scanner.{table} LIMIT 0")
                except Exception:
                    raise DatabaseError("DB_SCHEMA: verbinding geslaagd, maar scannertabellen of leesrechten ontbreken. Controleer de SQL-migratie en rolrechten.") from None
                print("Databaseverbinding en leesrechten op scannertabellen gecontroleerd")
                return 0
            import tender_scan
            did_run = run_scan(tender_scan, Store(connection), config, args.output_dir,
                               datetime.now(ZoneInfo("Europe/Amsterdam")).date(),
                               scheduled=os.environ.get("RESPECT_SCHEDULE", "false").lower() == "true",
                               send_email=os.environ.get("SEND_EMAIL", "false").lower() == "true",
                               github_url=os.environ.get("RUN_URL", ""))
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                    output.write(f"did_run={str(did_run).lower()}\n")
        return 0
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else error_message(exc)
        print(message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
