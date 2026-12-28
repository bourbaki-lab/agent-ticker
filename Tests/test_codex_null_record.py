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


class TestCodexNullRecord(unittest.TestCase):
    def test_custom_headline_survives_null_codex_record(self):
        today = datetime(2025, 1, 15, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as directory:
            home = Path(directory)
            day = home / ".codex" / "sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            session = day / "session.jsonl"
            session.write_text('null\n{"type":"session_meta","payload":{}}\n', encoding="utf-8")
            os.utime(session, (today.timestamp(), today.timestamp()))
            feed = home / "custom.json"
            feed.write_text('[{"title":"Build ready"}]', encoding="utf-8")

            with patch.object(collector, "HOME", home), \
                    patch.object(collector, "CUSTOM_FEED_PATH", feed), \
                    patch.object(collector, "datetime") as clock, \
                    patch.object(collector.time, "time", return_value=today.timestamp()):
                clock.now.return_value = today
                snapshot = collector.collect_all(enabled_sources=["codex", "custom"])

        headlines = [(item["source"], item["title"]) for item in snapshot["items"]]
        self.assertIn(("custom", "Build ready"), headlines)
