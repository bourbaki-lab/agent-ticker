import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(TEST_DIR.parent / "Resources"), *sys.path]):
    import collector


class TestCustomPushIdentity(unittest.TestCase):
    def test_same_second_pushes_without_ids_survive_until_expiry(self):
        now = 1_700_000_000
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as directory:
            state = Path(directory)
            with patch.multiple(collector, STATE_DIR=state, CUSTOM_FEED_PATH=state / "custom.json"), \
                    patch.object(collector.time, "time", return_value=now):
                alpha = collector._upsert_custom_item({"title": "Alpha", "ttlSeconds": 60})
                beta = collector._upsert_custom_item({"title": "Beta", "ttlSeconds": 60})
                feed = collector.collect_custom(now + 59)

        with self.subTest(check="returned IDs"):
            self.assertNotEqual(alpha["id"], beta["id"])
        with self.subTest(check="feed before expiry"):
            self.assertCountEqual(
                [(item["id"], item["title"]) for item in feed],
                [(alpha["id"], "Alpha"), (beta["id"], "Beta")],
            )
