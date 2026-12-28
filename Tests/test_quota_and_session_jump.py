#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "Resources"))
import collector


class TestQuotaAndSessionJump(unittest.TestCase):
    def test_parse_agy_usage_response(self):
        sample = (
            "Gemini Models\tWeekly Limit Remaining\t97%\t2027-01-04T11:19:11Z\n"
            "Gemini Models\tFive Hour Limit Remaining\t92%\t2026-12-28T16:08:06Z\n"
            "Claude and GPT models\tWeekly Limit Remaining\t100%\t\n"
        )
        parsed = collector._parse_agy_usage_response(sample)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["label"], "AGY")
        self.assertEqual(parsed["text"], "92%/97%")
        self.assertEqual(parsed["minPct"], 92)

    def test_passive_codex_and_claude_quota_and_low_alert_threshold(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            s = day / "rollout-1.jsonl"
            s.write_text(json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "primary": {"used_percent": 90.0, "window_minutes": 10080, "resets_at": int(now + 3600)},
                        "secondary": {"used_percent": 40.0, "window_minutes": 300, "resets_at": int(now + 1800)},
                    },
                },
            }) + "\n", encoding="utf-8")
            state_dir = home / ".agent-ticker"
            state_dir.mkdir(parents=True)
            cl_file = state_dir / "claude-quota.json"
            cl_file.write_text(json.dumps({"five_hour_used": 25.0, "seven_day_used": 50.0}), encoding="utf-8")
            os.utime(cl_file, (now, now))

            with patch.multiple(
                collector,
                HOME=home,
                STATE_DIR=state_dir,
                QUOTA_CACHE_PATH=state_dir / "quota-cache.json",
                CLAUDE_PASSIVE_QUOTA_PATH=cl_file,
            ), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_quota(now, lang="en")

        self.assertEqual(len(items), 1)
        q = items[0]
        self.assertEqual(q["tag"], "QUOTA")
        self.assertEqual(q["state"], "ERR")  # minPct = 10% (<15%) triggers red alert!
        self.assertEqual(q["tone"], "red")
        self.assertIn("CODEX 10%(7d)/60%(5h)", q["title"])
        self.assertIn("CLAUDE 75%/50%", q["title"])
        self.assertEqual(q["blindTitle"], q["title"])

    def test_session_actions_require_strict_uuid(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        valid_uuid = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            # Codex with valid UUID
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            s = day / "r1.jsonl"
            s.write_text(json.dumps({"type": "session_meta", "payload": {"id": valid_uuid, "cwd": "/tmp/demo-repo"}}) + "\n", encoding="utf-8")
            os.utime(s, (now, now))

            # Claude with valid UUID filename vs non-UUID filename
            cproj = home / ".claude/projects/-tmp-demo"
            cproj.mkdir(parents=True)
            c1 = cproj / f"{valid_uuid}.jsonl"
            c1.write_text(json.dumps({"type": "custom-title", "customTitle": "Valid UUID Session"}) + "\n", encoding="utf-8")
            os.utime(c1, (now, now))
            c2 = cproj / "not-a-uuid.jsonl"
            c2.write_text(json.dumps({"type": "custom-title", "customTitle": "Non UUID Session"}) + "\n", encoding="utf-8")
            os.utime(c2, (now - 10, now - 10))

            with patch.object(collector, "HOME", home), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                cx = collector.collect_codex(now, lang="en")
                cl = collector.collect_claude(now, lang="en")

        self.assertEqual(cx[0]["action"]["type"], "session")
        self.assertEqual(cx[0]["action"]["provider"], "codex")
        self.assertEqual(cx[0]["action"]["sessionId"], valid_uuid)

        self.assertEqual(cl[0]["action"]["type"], "session")
        self.assertEqual(cl[0]["action"]["provider"], "claude")
        self.assertEqual(cl[0]["action"]["sessionId"], valid_uuid)
        self.assertEqual(cl[1]["action"]["type"], "app")
        self.assertEqual(cl[1]["action"]["sessionId"], "")

    def test_swift_deeplink_uuid_guard_present(self):
        ad = (REPO_ROOT / "Sources/AppDelegate.swift").read_text(encoding="utf-8")
        self.assertIn("isStrictUUID", ad)
        self.assertIn("codex://threads/", ad)
        self.assertIn("claude://resume?session=", ad)
        self.assertIn('scheme == "http" || scheme == "https"', ad)


if __name__ == "__main__":
    unittest.main()
