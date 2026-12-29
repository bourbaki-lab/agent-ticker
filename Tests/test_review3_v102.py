#!/usr/bin/env python3
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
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


class TestReview3V102Regressions(unittest.TestCase):
    def test_blind_mode_raf_cannot_reexpose_unmasked_project_or_reasoning(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        style: {}, classList: {toggle() {}, add() {}, remove() {}}, addEventListener() {},
                        setAttribute() {},
                        // Make set-1 narrower than viewport so renderImmediate's rAF triggers html.repeat(...)
                        getBoundingClientRect: () => ({width: id === 'viewport' ? 1600 : 280}),
                        querySelectorAll: () => []
                    });
                    return elements.get(id);
                }
            };
            const setInterval = () => {};
            let rafQueue = [];
            function requestAnimationFrame(cb) { rafQueue.push(cb); }
        """
        scenario = """
            // 1. Initial render in LIVE mode with sensitive project & reasoning; rAF #1 is queued with unmasked HTML
            window.AgentTicker.updateFeed({items: [{
                id: 'codex-1', source: 'codex', tag: 'CODEX', state: 'RUN', tone: 'amber', reasoning: true,
                title: 'secret-billing-svc ▸ Checking Stripe webhook signing logic',
                meta: 'Thinking',
                blindTitle: 'Codex session #1 thinking',
                blindMeta: 'THINKING'
            }]});

            // 2. Before rAF #1 fires, user enables Blind Mode (renders blind HTML and queues rAF #2)
            window.AgentTicker.applyConfig({ blindMode: true });

            // 3. Fire ALL queued rAF callbacks in order (including stale rAF #1 from LIVE mode)
            const pending = rafQueue.splice(0);
            for (const cb of pending) cb(16);

            const s1 = document.getElementById('set-1').innerHTML;
            const s2 = document.getElementById('set-2').innerHTML;
            const badge = document.getElementById('left-label').textContent;
            JSON.stringify({ s1, s2, badge });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertEqual(res["badge"], "BLIND")
        for key in ("s1", "s2"):
            self.assertNotIn("secret-billing-svc", res[key], f"Blind Mode leaked project name into {key}")
            self.assertNotIn("Stripe", res[key], f"Blind Mode leaked reasoning into {key}")
            self.assertIn("Codex session #1 thinking", res[key])

    def test_claude_new_user_request_after_completed_turn_transitions_to_run_without_stale_reasoning(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            proj = home / ".claude/projects/-tmp-billing"
            proj.mkdir(parents=True)
            sess = proj / "11111111-2222-3333-4444-555555555555.jsonl"
            sess.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/billing", "message": {"role": "user", "content": "First task"}}),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "stop_reason": "end_turn",
                        "content": [
                            {"type": "thinking", "thinking": "Old completed turn reasoning should never reappear"},
                            {"type": "text", "text": "Finished first task."},
                        ],
                    },
                }),
                # User sends a brand-new follow-up request!
                json.dumps({"type": "user", "cwd": "/tmp/billing", "message": {"role": "user", "content": "Now refactor the cache layer"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(sess, (now - 10, now - 10))

            with patch.object(collector, "HOME", home):
                items = collector.collect_claude(now, lang="en", reasoning_mode=True)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "RUN")
        self.assertNotIn("Old completed turn reasoning", items[0]["title"])

    def test_codex_long_log_past_96kb_tail_still_reports_run_not_done(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            s = day / "long-turn.jsonl"
            lines = [
                json.dumps({"type": "session_meta", "payload": {"id": "11111111-2222-3333-4444-555555555555", "cwd": "/tmp/big-build"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]
            # Append >150 KB of tool outputs so task_started is pushed well outside the 96 KB tail
            pad = "x" * 2048
            for i in range(80):
                lines.append(json.dumps({"type": "response_item", "payload": {"type": "function_call_output", "output": f"step-{i}-{pad}"}}))
            s.write_text("\n".join(lines) + "\n", encoding="utf-8")
            # Silent for 3 minutes (>110s ACTIVE_WINDOW_SECONDS, <15m LONG_RUNNING_GRACE_SECONDS)
            os.utime(s, (now - 180, now - 180))

            with patch.object(collector, "HOME", home):
                items = collector.collect_codex(now, lang="en")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "RUN", "Long-log running Codex task must remain RUN, never flip to DONE")

    def test_running_worker_is_never_dropped_by_three_newer_completed_projects(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            # 3 newer completed projects
            for i in range(3):
                f = day / f"done-{i}.jsonl"
                f.write_text("\n".join([
                    json.dumps({"type": "session_meta", "payload": {"id": f"11111111-2222-3333-4444-55555555550{i}", "cwd": f"/tmp/done-proj-{i}"}}),
                    json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                    json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
                ]) + "\n", encoding="utf-8")
                os.utime(f, (now - 5 - i * 3, now - 5 - i * 3))

            # 1 slightly older STILL RUNNING project
            f_run = day / "active-worker.jsonl"
            f_run.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "cwd": "/tmp/active-proj"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(f_run, (now - 45, now - 45))

            # Also test Claude with 3 newer completed projects + 1 running project
            for i in range(3):
                cdir = home / f".claude/projects/-tmp-cdone-{i}"
                cdir.mkdir(parents=True)
                cf = cdir / f"22222222-2222-3333-4444-55555555550{i}.jsonl"
                cf.write_text("\n".join([
                    json.dumps({"type": "user", "cwd": f"/tmp/cdone-{i}", "message": {"role": "user", "content": "Done"}}),
                    json.dumps({"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Ok"}]}}),
                ]) + "\n", encoding="utf-8")
                os.utime(cf, (now - 5 - i * 3, now - 5 - i * 3))

            c_run_dir = home / ".claude/projects/-tmp-cactive"
            c_run_dir.mkdir(parents=True)
            cf_run = c_run_dir / "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee.jsonl"
            cf_run.write_text(json.dumps({"type": "user", "cwd": "/tmp/cactive", "message": {"role": "user", "content": "Working"}}) + "\n", encoding="utf-8")
            os.utime(cf_run, (now - 45, now - 45))

            with patch.object(collector, "HOME", home):
                codex_items = collector.collect_codex(now, lang="en")
                claude_items = collector.collect_claude(now, lang="en")

        self.assertEqual(len(codex_items), 3)
        self.assertEqual(codex_items[0]["state"], "RUN")
        self.assertEqual(codex_items[0]["action"]["sessionId"], "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

        self.assertEqual(len(claude_items), 3)
        self.assertEqual(claude_items[0]["state"], "RUN")
        self.assertEqual(claude_items[0]["action"]["sessionId"], "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee")

    def test_codex_new_task_clears_previous_turn_reasoning(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            s = day / "two-turns.jsonl"
            s.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "11111111-2222-3333-4444-555555555555", "cwd": "/tmp/demo-app"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "response_item", "payload": {"type": "reasoning", "summary": [{"text": "Previous turn analysis of database migration"}]}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
                # New turn starts before any new reasoning arrives
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s, (now - 5, now - 5))

            with patch.object(collector, "HOME", home):
                items = collector.collect_codex(now, lang="en", reasoning_mode=True)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "RUN")
        self.assertFalse(items[0]["reasoning"])
        self.assertNotIn("Previous turn analysis", items[0]["title"])

    def test_codex_resumed_session_created_three_days_ago_is_detected(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        three_days_ago = today - timedelta(days=3)
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            old_day = home / ".codex/sessions" / three_days_ago.strftime("%Y/%m/%d")
            old_day.mkdir(parents=True)
            s = old_day / "resumed-old.jsonl"
            s.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "33333333-2222-3333-4444-555555555555", "cwd": "/tmp/resumed-proj"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "primary": {"used_percent": 20.0, "window_minutes": 300, "resets_at": int(now + 3600)},
                        },
                    },
                }),
            ]) + "\n", encoding="utf-8")
            # Session created 3 days ago, resumed 10 seconds ago
            os.utime(s, (now - 10, now - 10))

            with patch.object(collector, "HOME", home):
                items = collector.collect_codex(now, lang="en")
                quota = collector._read_codex_quota_passive(now)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "RUN")
        self.assertEqual(items[0]["action"]["sessionId"], "33333333-2222-3333-4444-555555555555")
        self.assertIsNotNone(quota)
        self.assertIn("80%(5h)", quota["text"])

    def test_cached_quota_clears_expired_resets_at_and_rejects_future_ts(self):
        now = time.time()
        cached_entry = {
            "ts": now - 30,
            "label": "CLAUDE",
            "text": "0%/80%",
            "minPct": 0,
            "windows": {
                "5h": {"rem": 0, "resetsAt": now - 5},
                "7d": {"rem": 80, "resetsAt": now + 3600},
            },
        }
        norm = collector._normalize_cached_quota_entry(cached_entry, "CLAUDE", now=now)
        self.assertEqual(norm["text"], "100%/80%")
        self.assertEqual(norm["minPct"], 80)

        # Far-future clock-skew timestamp must NOT be considered fresh
        self.assertFalse(collector._is_cache_fresh({"ts": now + 99999, "text": "50%"}, now, 900.0))

    def test_urgent_err_sorts_first_and_same_id_err_escalation_surfaces_immediately(self):
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state = home / ".agent-ticker"
            state.mkdir(parents=True)
            fake_run = [{"id": "agy-1", "source": "antigravity", "tag": "AGY", "state": "RUN", "priority": 100, "ts": 100.0}]
            fake_err = [{"id": "quota-summary", "source": "quota", "tag": "QUOTA", "state": "ERR", "priority": 88, "ts": 90.0}]
            with patch.multiple(collector, HOME=home, STATE_DIR=state), \
                 patch.object(collector, "collect_antigravity", return_value=fake_run), \
                 patch.object(collector, "collect_quota", return_value=fake_err):
                feed = collector.collect_all(["antigravity", "quota"], lang="en")
            self.assertEqual(feed["items"][0]["id"], "quota-summary", "ERR alert must sort ahead of RUN items")

        # Same-ID escalation from OK -> ERR resets offsetX to 0 immediately when not hovering
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        style: {}, classList: {toggle() {}}, addEventListener() {},
                        getBoundingClientRect: () => ({width: id === 'viewport' ? 100 : 800}),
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
            window.AgentTicker.updateFeed({items: [{id: 'quota-summary', source: 'quota', state: 'OK', title: '80%'}]});
            for (let i = 0; i < 60; i++) frame();
            window.AgentTicker.updateFeed({items: [{id: 'quota-summary', source: 'quota', state: 'ERR', title: '5%'}]});
            document.getElementById('track').style.transform;
        """
        self.assertEqual(run_javascript(fixture + script + scenario), "translate3d(0px, 0, 0)")

    def test_swift_feedbridge_options_generation_invalidates_stale_inflight_fetches(self):
        harness = r'''
import Foundation

@main
struct FeedGenTestMain {
    static func main() {
        let fb = FeedBridge()
        let opt1 = FeedFetchOptions(sources: ["antigravity", "quota"], lang: "en", reasoning: true)
        fb.updateOptions(opt1)
        let g1 = fb.currentGeneration()
        precondition(fb.isGenerationCurrent(g1), "g1 should be current")

        // Identical options must NOT bump generation
        fb.updateOptions(opt1)
        precondition(fb.currentGeneration() == g1, "identical options should not bump generation")

        // Changing lang / sources / reasoning MUST bump generation and invalidate g1
        let opt2 = FeedFetchOptions(sources: ["antigravity"], lang: "ko", reasoning: false)
        fb.updateOptions(opt2)
        let g2 = fb.currentGeneration()
        precondition(g2 > g1, "generation must advance when options change")
        precondition(!fb.isGenerationCurrent(g1), "stale in-flight fetch generation g1 must be rejected")
        precondition(fb.isGenerationCurrent(g2), "new generation g2 must be current")

        fb.stop()
        precondition(!fb.isGenerationCurrent(g2), "stopped bridge must reject deliveries")
        print("FEED_GEN_OK")
    }
}
'''
        with tempfile.TemporaryDirectory() as td:
            driver = Path(td) / "driver.swift"
            binary = Path(td) / "driver"
            driver.write_text(harness, encoding="utf-8")
            arch = os.uname().machine
            compile_cmd = [
                "xcrun", "swiftc", "-swift-version", "5", "-O", "-warnings-as-errors",
                "-parse-as-library",
                "-target", f"{arch}-apple-macosx13.0",
                "-framework", "AppKit",
                str(REPO_ROOT / "Sources/Config.swift"),
                str(REPO_ROOT / "Sources/FeedBridge.swift"),
                str(driver),
                "-o", str(binary),
            ]
            cproc = subprocess.run(compile_cmd, capture_output=True, text=True)
            self.assertEqual(cproc.returncode, 0, cproc.stderr)
            rproc = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(rproc.returncode, 0, rproc.stderr)
            self.assertIn("FEED_GEN_OK", rproc.stdout)


if __name__ == "__main__":
    unittest.main()
