"""Database-backed scheduling; GitHub credentials stay in repository/Environment secrets."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from database_scan import error_message, is_due, run_scan
from scanner_config import load_config, validate_config
from scanner_database import DatabaseError, Store, connect_database


def pending_request(row):
    return row["requested_at"] is not None and (row["handled_at"] is None or row["requested_at"] > row["handled_at"])


def due(row, state, now):
    if pending_request(row):
        return True
    definition = row["definition"]
    return (now.strftime("%H:%M") >= definition["run_time"]
            and is_due(definition["config"], state, now.date()))


def run_company(connection, company_id, now, output_dir):
    store = Store(connection)
    # Also serialize reading settings / acknowledging requests, around run_scan's own lock.
    with store.company_lock("managed:" + company_id):
        row = store.one("SELECT * FROM scanner.settings WHERE company_id=%s", (company_id,))
        if row is None:
            raise DatabaseError("Bedrijfsconfiguratie niet gevonden")
        definition = row["definition"]
        config = validate_config(definition["config"], prompt_text=definition["prompt"])
        if config["id"] != company_id:
            raise ValueError("Bedrijfs-ID komt niet overeen met configuratie")
        state = store.one("SELECT * FROM scanner.companies WHERE company_id=%s", (company_id,))
        # run_scan also checks selection changes and schedule under the company lock.
        if not due(row, state or {"last_completed_day": None}, now):
            print("Bedrijf is nog niet aan de beurt")
            return False
        previous_recipient = os.environ.get("MAIL_TO")
        try:
            os.environ["MAIL_TO"] = definition["recipient"]
            import tender_scan
            completed = run_scan(tender_scan, store, config, output_dir, now.date(),
                                 scheduled=not pending_request(row), send_email=definition["send_email"],
                                 github_url=os.environ.get("RUN_URL", ""))
            if completed and pending_request(row):
                connection.execute("UPDATE scanner.settings SET handled_at=%s WHERE company_id=%s",
                                   (row["requested_at"], company_id))
            return completed
        finally:
            if previous_recipient is None:
                os.environ.pop("MAIL_TO", None)
            else:
                os.environ["MAIL_TO"] = previous_recipient


def seed_sql():
    """Reviewable initial import; never overwrite existing managed settings."""
    statements = ["BEGIN;"]
    for path in sorted(Path("profiles").glob("*.json")):
        config = load_config(path)
        prompt = config.pop("_prompt_text")
        config["prompt_file"] = "__managed__"
        cid = config["id"]
        definition = {"name": "HoB" if cid == "hob" else cid.replace("-", " ").title(),
                      "run_time": "02:15" if cid == "hob" else "07:15",
                      # No guessed recipient or accidental mail on initial import.
                      "send_email": False, "recipient": "", "prompt": prompt, "config": config}
        literal = json.dumps(definition, ensure_ascii=False).replace("'", "''")
        statements.append(f"SELECT scanner.validate_definition('{cid}', '{literal}'::jsonb);")
        statements.append(f"INSERT INTO scanner.settings(company_id,definition) VALUES ('{cid}','{literal}'::jsonb) ON CONFLICT DO NOTHING;")
        statements.append(f"INSERT INTO scanner.settings_history(company_id,revision,definition) SELECT company_id,revision,definition FROM scanner.settings WHERE company_id='{cid}' ON CONFLICT DO NOTHING;")
    statements.append("COMMIT;")
    return "\n".join(statements) + "\n"


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--company")
    group.add_argument("--list", action="store_true")
    group.add_argument("--seed-sql", type=Path)
    parser.add_argument("--output-dir", default="recent_downloads")
    args = parser.parse_args()
    if args.seed_sql:
        args.seed_sql.write_text(seed_sql(), encoding="utf-8")
        return 0
    try:
        with connect_database() as connection:
            if args.list:
                connection.execute("INSERT INTO scanner.scheduler_health(singleton) VALUES(true) ON CONFLICT(singleton) DO UPDATE SET checked_at=now()")
                now = datetime.now(ZoneInfo("Europe/Amsterdam"))
                rows = connection.execute("SELECT s.*, c.last_completed_day FROM scanner.settings s LEFT JOIN scanner.companies c USING(company_id) ORDER BY s.company_id").fetchall()
                ids = [row["company_id"] for row in rows if due(row, row, now)]
                if len(ids) > 256:
                    raise ValueError("Maximaal 256 bedrijven per workflow")
                if os.environ.get("GITHUB_OUTPUT"):
                    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                        output.write("companies=" + json.dumps(ids) + "\n")
                print(f"{len(ids)} bedrijven beschikbaar voor de planner")
            else:
                run_company(connection, args.company, datetime.now(ZoneInfo("Europe/Amsterdam")), args.output_dir)
        return 0
    except Exception as exc:
        print(error_message(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
