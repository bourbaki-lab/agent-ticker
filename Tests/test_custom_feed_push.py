import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(TEST_DIR.parent / "Resources"), *sys.path]):
    import collector


class TestCustomFeedPush(unittest.TestCase):
    def test_push_preserves_entries_from_wrapped_feed(self):
        now = 1_700_000_000
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as directory:
            state = Path(directory)
            feed = state / "custom.json"
            feed.write_text('{"items":[{"id":"a","title":"First"}]}', encoding="utf-8")
            with patch.multiple(collector, STATE_DIR=state, CUSTOM_FEED_PATH=feed), \
                    patch.object(collector.time, "time", return_value=now):
                before = collector.collect_custom(now)
                self.assertEqual([(i["id"], i["title"]) for i in before], [("a", "First")])

                collector._upsert_custom_item({"id": "b", "title": "Second"})
                saved = json.loads(feed.read_text(encoding="utf-8"))
                entries = saved["items"] if isinstance(saved, dict) else saved
                after = collector.collect_custom(now)
                for label, items in [("file", entries), ("next collection", after)]:
                    with self.subTest(location=label):
                        self.assertCountEqual(
                            [(i["id"], i["title"]) for i in items],
                            [("a", "First"), ("b", "Second")],
                        )
