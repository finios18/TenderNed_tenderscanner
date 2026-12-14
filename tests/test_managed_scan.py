from datetime import datetime
import os
import unittest
from unittest.mock import patch, MagicMock
from zoneinfo import ZoneInfo

import managed_scan as managed
from scanner_config import load_config, validate_config


class ManagedScheduleTests(unittest.TestCase):
    def row(self):
        config = load_config("profiles/hob.json")
        prompt = config.pop("_prompt_text")
        config["prompt_file"] = "__managed__"
        return {"company_id": "hob", "requested_at": None, "handled_at": None,
                "definition": {"name": "HoB", "run_time": "07:15", "recipient": "test@example.com",
                               "send_email": False, "prompt": prompt, "config": config}}

    def now(self, day=13, hour=8, minute=0):
        return datetime(2026, 12, day, hour, minute, tzinfo=ZoneInfo("Europe/Amsterdam"))

    def test_schedule_time_completed_day_and_catchup(self):
        row = self.row()
        state = {"last_completed_day": self.now(6).date()}
        self.assertFalse(managed.due(row, state, self.now(hour=7, minute=14)))
        self.assertTrue(managed.due(row, state, self.now(hour=7, minute=15)))
        self.assertFalse(managed.due(row, {"last_completed_day": self.now().date()}, self.now()))
        self.assertTrue(managed.due(row, state, self.now(14)))

    def test_manual_request_bypasses_time_and_pause_but_handled_request_does_not(self):
        row = self.row()
        row["definition"]["config"]["schedule"]["enabled"] = False
        row["requested_at"] = self.now()
        self.assertTrue(managed.due(row, {"last_completed_day": self.now().date()}, self.now(hour=1)))
        row["handled_at"] = row["requested_at"]
        self.assertFalse(managed.due(row, {"last_completed_day": None}, self.now()))

    def test_database_prompt_uses_existing_validator_without_file_access(self):
        row = self.row()
        config = validate_config(row["definition"]["config"], prompt_text="Custom GO criteria")
        self.assertEqual(config["_prompt_text"], "Custom GO criteria")
        self.assertNotIn("_prompt_text", row["definition"]["config"])
        config["retrieval"]["overlap_days"] = 31
        config.pop("_prompt_text")
        with self.assertRaises(ValueError):
            validate_config(config, prompt_text="GO")

    def run_with(self, completed=True, exception=None):
        row = self.row(); row["requested_at"] = self.now()
        store = MagicMock()
        store.one.side_effect = [row, {"last_completed_day": self.now().date()}]
        connection = MagicMock()
        with patch.object(managed, "Store", return_value=store), \
             patch.object(managed, "run_scan", return_value=completed, side_effect=exception) as run, \
             patch.dict(os.environ, {"MAIL_TO": "old@example.com"}):
            if exception:
                with self.assertRaises(RuntimeError):
                    managed.run_company(connection, "hob", self.now(), "output")
            else:
                managed.run_company(connection, "hob", self.now(), "output")
            self.assertEqual(os.environ["MAIL_TO"], "old@example.com")
            if not exception:
                self.assertFalse(run.call_args.kwargs["scheduled"])
                self.assertFalse(run.call_args.kwargs["send_email"])
        return connection

    def test_request_acknowledged_only_after_success(self):
        self.assertTrue(self.run_with().execute.called)
        self.assertFalse(self.run_with(completed=False).execute.called)
        self.assertFalse(self.run_with(exception=RuntimeError("failure")).execute.called)

    def test_seed_sql_does_not_overwrite_or_enable_email(self):
        sql = managed.seed_sql()
        self.assertIn("ON CONFLICT DO NOTHING", sql)
        self.assertIn('"send_email": false', sql)
        self.assertIn("scanner.validate_definition", sql)


if __name__ == "__main__":
    unittest.main()
