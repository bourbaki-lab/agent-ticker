import json
import unittest
from pathlib import Path
from unittest.mock import patch

from Resources import collector
from test_ticker_wrap import run_javascript


class TestBlindHeadline(unittest.TestCase):
    def test_url_only_blind_headline_hides_normal_headline(self):
        title = "Project Cedar acquisition"
        with patch.object(collector, "CUSTOM_FEED_PATH", spec=Path) as feed:
            feed.is_file.return_value = True
            feed.is_symlink.return_value = False
            feed.read_text.return_value = json.dumps([
                {"title": title, "blindTitle": "https://example.org"}
            ])
            items = collector.collect_custom(now=1)

        html = (Path(__file__).resolve().parents[1] / "Resources/ticker.html").read_text()
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        classList: {add() {}, remove() {}, toggle() {}},
                        setAttribute() {}, addEventListener() {}
                    });
                    return elements.get(id);
                }
            };
            function requestAnimationFrame() {}
            function setInterval() {}
        """
        scenario = """
            window.AgentTicker.updateFeed({items: collectedItems});
            const strip = document.getElementById("set-1");
            const normal = strip.innerHTML;
            window.AgentTicker.applyConfig({blindMode: true});
            JSON.stringify([normal, strip.innerHTML]);
        """
        normal, blind = json.loads(run_javascript(
            fixture + script + "const collectedItems = " + json.dumps(items) + ";" + scenario
        ))
        self.assertIn(title, normal)
        self.assertNotIn(title, blind, "Blind mode exposed the normal custom headline")
