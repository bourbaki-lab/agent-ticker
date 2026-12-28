import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST_DIR.parent / "Resources"))
import collector


class TestCodexTurnAborted(unittest.TestCase):
    def test_freshly_aborted_turn_is_interrupted_and_inactive(self):
        today = datetime(2025, 1, 15, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as directory:
            home = Path(directory)
            day = home / ".codex" / "sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            session = day / "session.jsonl"
            session.write_text(
                '{"type":"event_msg","payload":{"type":"task_started"}}\n'
                '{"type":"event_msg","payload":{"type":"turn_aborted"}}\n',
                encoding="utf-8",
            )
            os.utime(session, (now, now))

            with patch.object(collector, "HOME", home), \
                    patch.object(collector, "datetime") as clock, \
                    patch.object(collector.time, "time", return_value=now):
                clock.now.return_value = today
                feed_en = collector.collect_all(enabled_sources=["codex"], lang="en")
                feed_ko = collector.collect_all(enabled_sources=["codex"], lang="ko")

        item_en, = feed_en["items"]
        self.assertEqual(
            (item_en["source"], item_en["state"], item_en["meta"], feed_en["stats"]["active"]),
            ("codex", "WARN", "Aborted · just now", 0),
        )
        item_ko, = feed_ko["items"]
        self.assertEqual(
            (item_ko["source"], item_ko["state"], item_ko["meta"], feed_ko["stats"]["active"]),
            ("codex", "WARN", "중단 · 방금", 0),
        )
