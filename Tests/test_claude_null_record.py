import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST_DIR.parent / "Resources"))
import collector


class TestClaudeNullRecord(unittest.TestCase):
    def test_custom_headline_survives_null_claude_record(self):
        now = 1_735_689_600
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as directory:
            home = Path(directory)
            project = home / ".claude" / "projects" / "sample"
            project.mkdir(parents=True)
            session = project / "session.jsonl"
            session.write_text("null\n", encoding="utf-8")
            os.utime(session, (now, now))
            feed = home / "custom.json"
            feed.write_text('[{"title": "Build ready"}]', encoding="utf-8")

            with patch.object(collector, "HOME", home), \
                    patch.object(collector, "CUSTOM_FEED_PATH", feed), \
                    patch.object(collector.time, "time", return_value=now):
                snapshot = collector.collect_all(enabled_sources=["claude", "custom"])

        headlines = [(item["source"], item["title"]) for item in snapshot["items"]]
        self.assertIn(("custom", "Build ready"), headlines)
