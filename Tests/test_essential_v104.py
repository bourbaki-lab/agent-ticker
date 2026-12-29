#!/usr/bin/env python3
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "Resources"))
sys.path.insert(0, str(TEST_DIR))
import collector
from test_ticker_wrap import run_javascript


class TestEssentialV104(unittest.TestCase):
    def test_disabled_source_never_reexposed_by_cached_feed_repush_and_fast_toggle_recovers(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        _html: '',
                        style: {}, classList: {toggle() {}, add() {}, remove() {}},
                        setAttribute() {}, addEventListener() {},
                        get innerHTML() { return this._html; },
                        set innerHTML(v) { this._html = String(v); },
                        getBoundingClientRect() {
                            if (id === 'viewport') return { width: 1274 };
                            const count = (this._html.match(/class="ticker-item/g) || []).length;
                            return { width: count * 350 };
                        },
                        querySelectorAll: () => []
                    });
                    return elements.get(id);
                }
            };
            const setInterval = () => {};
            let callbacks = [], timestamp = 0;
            function requestAnimationFrame(cb) { callbacks.push(cb); }
            function frame() {
                timestamp += 50;
                callbacks.splice(0).forEach(cb => cb(timestamp));
            }
        """
        scenario = r"""
            const rawCachedPayload = {items: [
                {id: 'cl-1', source: 'claude', tag: 'CLAUDE', state: 'RUN', title: 'SecretClaudeProject'},
                {id: 'sys-1', source: 'system', tag: 'MAC', state: 'OK', title: 'CPU 15%'}
            ]};
            window.AgentTicker.applyConfig({ enabledSources: ['claude', 'system'] });
            window.AgentTicker.updateFeed(rawCachedPayload);

            // Disable Claude source, then simulate stale cached feed re-push (e.g. translation/blind callback)
            window.AgentTicker.applyConfig({ enabledSources: ['system'] });
            window.AgentTicker.updateFeed(rawCachedPayload);
            const afterStaleRepush = document.getElementById('set-1').innerHTML;

            // Rapidly re-enable Claude source and send the same payload -> must reappear immediately
            window.AgentTicker.applyConfig({ enabledSources: ['claude', 'system'] });
            window.AgentTicker.updateFeed(rawCachedPayload);
            const afterReenable = document.getElementById('set-1').innerHTML;

            // Scroll far right (offsetX ~ 1900px), hover, then disable Claude -> transform must clamp immediately
            for (let i = 0; i < 560; i++) frame();
            window.AgentTicker.setHover(true);
            window.AgentTicker.applyConfig({ enabledSources: ['system'] });
            const transformOnHoverShrink = document.getElementById('track').style.transform;
            const setWidthAfterShrink = document.getElementById('set-1').getBoundingClientRect().width;
            const m = /translate3d\(-([0-9.]+)px/.exec(transformOnHoverShrink);
            const offsetAfterShrink = m ? parseFloat(m[1]) : 0;

            JSON.stringify({
                leakedOnRepush: afterStaleRepush.includes('SecretClaudeProject'),
                recoveredOnReenable: afterReenable.includes('SecretClaudeProject'),
                visibleSpanAfterShrink: (setWidthAfterShrink * 2) - offsetAfterShrink
            });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertFalse(res["leakedOnRepush"], "Disabled source must never reappear on cached updateFeed repush")
        self.assertTrue(res["recoveredOnReenable"], "Re-enabled source must reappear without signature drop")
        self.assertGreaterEqual(res["visibleSpanAfterShrink"], 1274, "Hover shrink must leave 0px blank gap on right")

    def test_space_dot_and_intl_separated_phone_numbers_are_redacted(self):
        samples = [
            "연락처 010 1234 5678로 문자 주세요",
            "비상망 010.9876.5432 확인",
            "국제 +82 10-2345-6789 발신",
            "국제 +82 010 3333 4444 등록",
        ]
        for raw in samples:
            out = collector.redact_and_compress(raw, 80)
            self.assertNotRegex(out, r"\d{3,4}", f"Phone digits leaked in {raw!r} -> {out!r}")

    def test_antigravity_and_claude_120s_tool_execution_stay_run_and_full_uuid_ids(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        u_a = "12345678-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        u_b = "12345678-bbbb-4bbb-8bbb-bbbbbbbbbbbb"  # shares first 8 chars with u_a!

        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)

            # 1. Antigravity running tool silent for 125s
            agy_logs = home / f".gemini/antigravity/brain/{u_a}/.system_generated/logs"
            agy_logs.mkdir(parents=True)
            tpath = agy_logs / "transcript.jsonl"
            tpath.write_text("\n".join([
                json.dumps({"type": "USER_INPUT", "content": "Run full test suite"}),
                json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"toolSummary": "Running tests"}}]}),
            ]) + "\n", encoding="utf-8")
            os.utime(tpath, (now - 125, now - 125))

            # 2. Claude running tool + trailing system hook event silent for 125s
            cproj = home / ".claude/projects/-tmp-tool"
            cproj.mkdir(parents=True)
            cpath = cproj / f"{u_a}.jsonl"
            cpath.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/tool-app", "message": {"role": "user", "content": "Build binary"}}),
                json.dumps({"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "Bash", "input": {"description": "Long cargo build"}}]}}),
                json.dumps({"type": "system", "subtype": "hook_progress"}),
            ]) + "\n", encoding="utf-8")
            os.utime(cpath, (now - 125, now - 125))

            # 3. Two Codex sessions sharing the exact same first 8 UUID characters
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            for idx, (uid, ws_dir) in enumerate([(u_a, "/tmp/ws-one"), (u_b, "/tmp/ws-two")]):
                sf = day / f"s-{idx}.jsonl"
                sf.write_text("\n".join([
                    json.dumps({"type": "session_meta", "payload": {"id": uid, "cwd": ws_dir}}),
                    json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                ]) + "\n", encoding="utf-8")
                os.utime(sf, (now - 10 - idx, now - 10 - idx))

            with patch.object(collector, "HOME", home):
                agy_items = collector.collect_antigravity(now, lang="en")
                cl_items = collector.collect_claude(now, lang="en")
                cx_items = collector.collect_codex(now, lang="en")

        self.assertEqual(agy_items[0]["state"], "RUN")
        self.assertEqual(cl_items[0]["state"], "RUN")
        self.assertEqual(len({it["id"] for it in cx_items}), 2, "Sessions sharing 8-char UUID prefix must have distinct item IDs")


if __name__ == "__main__":
    unittest.main()
