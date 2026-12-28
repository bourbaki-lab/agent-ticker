import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Resources"))
import collector


class TestCustomPriority(unittest.TestCase):
    def test_refresh_preserves_valid_items_with_nonnumeric_custom_priority(self):
        other = {"source": "codex", "title": "Other", "priority": 50}
        with patch.object(collector, "CUSTOM_FEED_PATH", spec=Path) as feed, \
                patch.object(collector, "collect_codex", return_value=[other]):
            feed.is_file.return_value = True
            feed.is_symlink.return_value = False
            feed.read_text.return_value = (
                '[{"title":"One","priority":85},{"title":"Two","priority":"high"}]'
            )
            snapshot = collector.collect_all(enabled_sources=["codex", "custom"])

        titles = {(item["source"], item["title"]) for item in snapshot["items"]}
        self.assertIn(("custom", "One"), titles)
        self.assertIn(("codex", "Other"), titles)
