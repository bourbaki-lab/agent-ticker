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


class TestReview4V103Regressions(unittest.TestCase):
    def test_p1_claude_folder_and_filename_emails_redacted_in_normal_mode(self):
        now = time.time()
        cases = [
            "/tmp/alice@corp.com",
            "/tmp/client-alice@corp.com-prod",
            "/tmp/work/bob.smith@example.co.kr_app",
        ]
        for cwd in cases:
            with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
                home = Path(td)
                proj = home / ".claude/projects/-tmp-email-test"
                proj.mkdir(parents=True)
                sess = proj / "11111111-2222-3333-4444-555555555555.jsonl"
                sess.write_text("\n".join([
                    json.dumps({"type": "user", "cwd": cwd, "message": {"role": "user", "content": "Check config"}}),
                    json.dumps({
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "stop_reason": "tool_use",
                            "content": [{
                                "type": "tool_use",
                                "name": "Read",
                                "input": {"file_path": f"{cwd}/secret-user@private.io.json"},
                            }],
                        },
                    }),
                ]) + "\n", encoding="utf-8")
                os.utime(sess, (now - 5, now - 5))

                with patch.object(collector, "HOME", home):
                    items = collector.collect_claude(now, lang="en", reasoning_mode=True)

                self.assertEqual(len(items), 1)
                for field in (items[0]["title"], items[0]["meta"], items[0]["action"].get("windowHint", "")):
                    self.assertNotIn("@", field, f"Email leaked into {field!r} for cwd={cwd!r}")
                    self.assertNotIn("corp.com", field)
                    self.assertNotIn("example.co.kr", field)
                    self.assertNotIn("private.io", field)

    def test_p1_completed_claude_session_never_hides_running_session_in_same_folder(self):
        now = time.time()
        done_uuid = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        run_uuid = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            proj = home / ".claude/projects/-tmp-same-folder"
            proj.mkdir(parents=True)

            # Completed session has NEWER mtime and identical folder/title
            f_done = proj / f"{done_uuid}.jsonl"
            f_done.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/same-folder", "message": {"role": "user", "content": "Done task"}}),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": "All done."}],
                    },
                }),
            ]) + "\n", encoding="utf-8")
            os.utime(f_done, (now - 5, now - 5))

            # Running session in the exact same folder has slightly older mtime
            f_run = proj / f"{run_uuid}.jsonl"
            f_run.write_text(json.dumps({
                "type": "user",
                "cwd": "/tmp/same-folder",
                "message": {"role": "user", "content": "Active task"},
            }) + "\n", encoding="utf-8")
            os.utime(f_run, (now - 30, now - 30))

            with patch.object(collector, "HOME", home):
                items = collector.collect_claude(now, lang="en", reasoning_mode=True)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "RUN")
        self.assertEqual(items[0]["action"]["sessionId"], run_uuid)

    def test_p2_hovering_removes_disabled_source_title_and_click_target_immediately(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const posted = [];
            const window = { webkit: { messageHandlers: { tickerAction: { postMessage(p) { posted.push(p); } } } } };
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        style: {}, classList: {toggle() {}, add() {}, remove() {}},
                        setAttribute() {}, addEventListener() {},
                        getBoundingClientRect: () => ({width: id === 'viewport' ? 1200 : 1600}),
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
        scenario = """
            window.AgentTicker.updateFeed({items: [
                {id: 'cl-1', source: 'claude', state: 'RUN', title: 'Secret Claude Task', action: {type: 'app', target: 'Claude'}},
                {id: 'sys-1', source: 'system', state: 'OK', title: 'CPU 20%', action: {type: 'app', target: 'Activity Monitor'}}
            ]});
            for (let i = 0; i < 40; i++) frame();

            // User hovers over the ticker (paused, velocity -> 0)
            window.AgentTicker.setHover(true);

            // Feed updates after disabling Claude source while user keeps hovering
            window.AgentTicker.updateFeed({items: [
                {id: 'sys-1', source: 'system', state: 'OK', title: 'CPU 20%', action: {type: 'app', target: 'Activity Monitor'}}
            ]});

            const s1AfterFeed = document.getElementById('set-1').innerHTML;

            // Also verify applyConfig({enabledSources}) immediately prunes while hovering
            window.AgentTicker.updateFeed({items: [
                {id: 'cl-2', source: 'claude', state: 'RUN', title: 'Another Claude Task', action: {type: 'app', target: 'Claude'}},
                {id: 'sys-1', source: 'system', state: 'OK', title: 'CPU 20%', action: {type: 'app', target: 'Activity Monitor'}}
            ]});
            window.AgentTicker.setHover(true);
            window.AgentTicker.applyConfig({ enabledSources: ['system'] });
            const s1AfterCfg = document.getElementById('set-1').innerHTML;

            JSON.stringify({
                hasClaudeAfterFeed: s1AfterFeed.includes('Secret Claude Task'),
                hasClaudeAfterCfg: s1AfterCfg.includes('Another Claude Task'),
                hasSysAfterCfg: s1AfterCfg.includes('CPU 20%')
            });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertFalse(res["hasClaudeAfterFeed"], "Disabled source must disappear immediately even while hovering")
        self.assertFalse(res["hasClaudeAfterCfg"], "applyConfig(enabledSources) must prune disabled source immediately")
        self.assertTrue(res["hasSysAfterCfg"])

    def test_p2_clicking_existing_item_still_displays_10s_urgent_alert(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const posted = [];
            const window = { webkit: { messageHandlers: { tickerAction: { postMessage(p) { posted.push(p); } } } } };
            const elements = new Map();
            const listeners = {};
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        style: {}, classList: {toggle() {}, add() {}, remove() {}},
                        setAttribute() {},
                        addEventListener(ev, fn) { (listeners[id + ':' + ev] = listeners[id + ':' + ev] || []).push(fn); },
                        getBoundingClientRect: () => ({width: id === 'viewport' ? 1200 : 2400}),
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
        scenario = """
            window.AgentTicker.updateFeed({items: [
                {id: 'a-1', source: 'codex', state: 'RUN', title: 'Existing item', action: {type: 'app', target: 'Codex'}}
            ]});
            for (let i = 0; i < 40; i++) frame();

            // Hover over existing item, 10s urgent alert arrives while hovering, then user clicks existing item
            window.AgentTicker.setHover(true);
            window.AgentTicker.updateFeed({items: [
                {id: 'urgent-10s', source: 'custom', state: 'ERR', title: '10s Critical Alert'},
                {id: 'a-1', source: 'codex', state: 'RUN', title: 'Existing item', action: {type: 'app', target: 'Codex'}}
            ]});

            // Click on existing item (idx 0 of currently rendered list)
            const fakeTarget = { closest: () => ({ getAttribute: () => '0' }) };
            (listeners['viewport:click'] || []).forEach(fn => fn({ target: fakeTarget }));

            const s1AfterClick = document.getElementById('set-1').innerHTML;
            const clickedTargets = posted.filter(p => p.cmd === 'openAction').map(p => p.action.target);
            JSON.stringify({
                clickedTargets,
                urgentDisplayedAfterClick: s1AfterClick.includes('10s Critical Alert'),
                transformAfterClick: document.getElementById('track').style.transform
            });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertEqual(res["clickedTargets"], ["Codex"], "Click must still open the clicked existing item")
        self.assertTrue(res["urgentDisplayedAfterClick"], "Queued 10s urgent alert must surface immediately upon click")
        self.assertEqual(res["transformAfterClick"], "translate3d(0px, 0, 0)")

    def test_p2_quota_refresh_failure_preserves_windows_so_0pct_clears_after_reset(self):
        t0 = 1_700_000_000.0
        reset_at = t0 + 1000.0
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            state = Path(td)
            cache_path = state / "quota-cache.json"
            # Initial cached 0% quota with resetsAt = t0 + 1000
            cache_path.write_text(json.dumps({
                "claude": {
                    "ts": t0,
                    "label": "CLAUDE",
                    "text": "0%/80%",
                    "minPct": 0,
                    "windows": {
                        "5h": {"rem": 0, "resetsAt": reset_at},
                        "7d": {"rem": 80, "resetsAt": t0 + 50000},
                    },
                },
            }), encoding="utf-8")

            # At t0 + 910 (TTL expired, BEFORE reset), OAuth refresh FAILS
            with patch.multiple(
                collector,
                HOME=Path.home(),
                STATE_DIR=state,
                QUOTA_CACHE_PATH=cache_path,
                CLAUDE_PASSIVE_QUOTA_PATH=state / "claude-quota.json",
            ), patch.object(collector, "_read_codex_quota_passive", return_value=None), \
               patch.object(collector, "_find_agy_bin", return_value=None), \
               patch.object(collector, "_read_claude_keychain_token", return_value="tok"), \
               patch.object(collector.urllib.request, "urlopen", side_effect=OSError("offline")):
                before_reset = collector.collect_quota(t0 + 910.0, lang="en", non_blocking=False)
                self.assertEqual(before_reset[0]["state"], "ERR")

                # At t0 + 1050 (AFTER reset_at, STILL offline and within fallback TTL), 0% must auto-clear to 100%/80% OK!
                after_reset = collector.collect_quota(t0 + 1050.0, lang="en", non_blocking=False)

            self.assertEqual(len(after_reset), 1)
            self.assertEqual(after_reset[0]["state"], "OK")
            self.assertIn("CLAUDE 100%/80%", after_reset[0]["title"])

    def test_p2_codex_1_run_1_done_1_aborted_shows_1_active_in_blind_mode_not_3(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            # 1 running, 1 done, 1 aborted in the exact same workspace
            f1 = day / "s-done.jsonl"
            f1.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "11111111-1111-1111-1111-111111111111", "cwd": "/tmp/ws-mix", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(f1, (now - 5, now - 5))

            f2 = day / "s-abort.jsonl"
            f2.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "22222222-2222-2222-2222-222222222222", "cwd": "/tmp/ws-mix", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "turn_aborted"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(f2, (now - 10, now - 10))

            f3 = day / "s-run.jsonl"
            f3.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "33333333-3333-3333-3333-333333333333", "cwd": "/tmp/ws-mix", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(f3, (now - 15, now - 15))

            with patch.object(collector, "HOME", home):
                en_items = collector.collect_codex(now, lang="en")
                ko_items = collector.collect_codex(now, lang="ko")

        self.assertEqual(len(en_items), 1)
        self.assertEqual(en_items[0]["state"], "RUN")
        self.assertEqual(en_items[0]["tag"], "CODEX")
        self.assertNotIn("3", en_items[0]["blindTitle"])
        self.assertNotIn("3건", ko_items[0]["blindTitle"])
        self.assertEqual(en_items[0]["action"]["sessionId"], "33333333-3333-3333-3333-333333333333")

    def test_p2_consecutive_feed_updates_never_leave_right_side_blank_gap(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) {
                        const el = {
                            _html: '',
                            style: {}, classList: {toggle() {}, add() {}, remove() {}},
                            setAttribute() {}, addEventListener() {},
                            querySelectorAll: () => [],
                            get innerHTML() { return this._html; },
                            set innerHTML(v) { this._html = String(v); },
                            // Simulate realistic layout width proportional to number of rendered ticker items
                            getBoundingClientRect() {
                                if (id === 'viewport') return { width: 1485 };
                                const count = (this._html.match(/class="ticker-item/g) || []).length;
                                return { width: count * 300 };
                            }
                        };
                        elements.set(id, el);
                    }
                    return elements.get(id);
                }
            };
            const setInterval = () => {};
            let rafs = [];
            function requestAnimationFrame(cb) { rafs.push(cb); }
        """
        scenario = """
            // Feed 1: short single item (300px vs 1485px viewport) -> renderImmediate
            window.AgentTicker.updateFeed({items: [{id: 'x-1', source: 'system', state: 'OK', title: 'CPU 10%'}]});
            // Feed 2 arrives IMMEDIATELY (before rAF fires) with same ID -> updateInPlaceIfSameIds
            window.AgentTicker.updateFeed({items: [{id: 'x-1', source: 'system', state: 'OK', title: 'CPU 11%'}]});
            // Measure width BEFORE rAF and AFTER rAF
            const widthBeforeRaf = document.getElementById('set-1').getBoundingClientRect().width;
            rafs.splice(0).forEach(cb => cb(16));
            const widthAfterRaf = document.getElementById('set-1').getBoundingClientRect().width;
            JSON.stringify({ widthBeforeRaf, widthAfterRaf, viewportWidth: 1485 });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertGreaterEqual(res["widthBeforeRaf"], 1485 + 200, "Must fill viewport synchronously with zero right-side gap")
        self.assertGreaterEqual(res["widthAfterRaf"], 1485 + 200, "Must stay filled after consecutive rAF updates")


if __name__ == "__main__":
    unittest.main()
