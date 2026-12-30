#!/usr/bin/env python3
import json
from pathlib import Path
import sys
import unittest

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))
from test_ticker_wrap import run_javascript


class TestSettingsRender(unittest.TestCase):
    def _eval_settings(self, payload: dict) -> dict:
        html = (REPO_ROOT / "Resources/settings.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = { webkit: { messageHandlers: { settingsAction: { postMessage() {} } } } };
            function makeEl(tag, id) {
                const classes = new Set();
                const el = {
                    tagName: (tag || 'DIV').toUpperCase(),
                    id: id || '',
                    style: {},
                    children: [],
                    textContent: '',
                    value: '',
                    disabled: false,
                    clientWidth: 560,
                    clientHeight: 162,
                    _innerHTML: '',
                    get innerHTML() { return this._innerHTML; },
                    set innerHTML(v) {
                        this._innerHTML = String(v);
                        if (this._innerHTML === '') this.children = [];
                    },
                    set className(v) {
                        classes.clear();
                        String(v).split(/\\s+/).filter(Boolean).forEach(c => classes.add(c));
                    },
                    get className() { return Array.from(classes).join(' '); },
                    classList: {
                        add(c) { classes.add(c); },
                        remove(c) { classes.delete(c); },
                        toggle(c, force) {
                            if (force === undefined) {
                                if (classes.has(c)) classes.delete(c); else classes.add(c);
                            } else if (force) {
                                classes.add(c);
                            } else {
                                classes.delete(c);
                            }
                        },
                        contains(c) { return classes.has(c); }
                    },
                    appendChild(child) { this.children.push(child); return child; },
                    addEventListener() {}
                };
                return el;
            }
            const elements = new Map();
            const document = {
                createElement(tag) { return makeEl(tag, ''); },
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, makeEl('div', id));
                    return elements.get(id);
                }
            };
        """
        scenario = f"""
            window.TickerSettings.render({json.dumps(payload)});
            JSON.stringify({{
                themeCount: document.getElementById('theme-grid').children.length,
                sourceCount: document.getElementById('source-chips').children.length,
                toggleCount: document.getElementById('toggles-seg').children.length,
                transRowDisplay: document.getElementById('trans-row').style.display,
                transBarChildren: document.getElementById('trans-status-bar').children.length,
                monitorCount: document.getElementById('monitor-stage').children.length
            }});
        """
        return json.loads(run_javascript(fixture + script + scenario))

    def _base_payload(self, **cfg_overrides) -> dict:
        cfg = {
            "language": "auto",
            "effectiveLanguage": "en",
            "theme": "slim-amber",
            "position": "bottomAboveDock",
            "heightPreset": "medium",
            "speed": 1.0,
            "opacity": 0.96,
            "blindMode": False,
            "reasoningMode": True,
            "translateReasoning": False,
            "translationStatus": "needs_download",
            "clickThrough": False,
            "visible": True,
            "inset": False,
            "selectedScreens": ["Built-in Retina Display#1"],
            "enabledSources": ["antigravity", "claude", "codex", "quota", "system", "custom"],
            "launchAtLogin": False,
        }
        cfg.update(cfg_overrides)
        return {
            "screens": [
                {"key": "Built-in Retina Display#1", "name": "Built-in Retina Display", "x": 0, "y": 0, "w": 1512, "h": 982, "isPrimary": True}
            ],
            "config": cfg,
        }

    def test_default_en_config_renders_all_themes_and_sources_without_crash(self):
        # Regression test for ReferenceError: Can't find variable: lang when translateReasoning is false
        res = self._eval_settings(self._base_payload(effectiveLanguage="en", translateReasoning=False, translationStatus="needs_download"))
        self.assertEqual(res["themeCount"], 4)
        self.assertEqual(res["sourceCount"], 6)
        self.assertEqual(res["toggleCount"], 7)
        self.assertEqual(res["monitorCount"], 1)
        self.assertEqual(res["transRowDisplay"], "none")
        self.assertEqual(res["transBarChildren"], 0)

    def test_default_ko_config_shows_download_pack_prompt_and_renders_all_controls(self):
        res = self._eval_settings(self._base_payload(effectiveLanguage="ko", translateReasoning=False, translationStatus="needs_download"))
        self.assertEqual(res["themeCount"], 4)
        self.assertEqual(res["sourceCount"], 6)
        self.assertEqual(res["transRowDisplay"], "flex")
        self.assertEqual(res["transBarChildren"], 2)  # status text + download button

    def test_en_config_with_translation_enabled_shows_status_row(self):
        res = self._eval_settings(self._base_payload(effectiveLanguage="en", translateReasoning=True, translationStatus="installed"))
        self.assertEqual(res["themeCount"], 4)
        self.assertEqual(res["sourceCount"], 6)
        self.assertEqual(res["transRowDisplay"], "flex")
        self.assertEqual(res["transBarChildren"], 1)


if __name__ == "__main__":
    unittest.main()
