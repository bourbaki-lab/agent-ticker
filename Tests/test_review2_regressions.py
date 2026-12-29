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


class TestReview2Regressions(unittest.TestCase):
    def test_korean_particle_attached_email_phone_ip_and_secrets_are_redacted(self):
        cases = [
            ("alice.dev@example.com으로 결과 보내줘", ("alice", "example.com", "@")),
            ("담당자 010-1234-5678로 연락해 주세요", ("010", "1234", "5678")),
            ("01098765432에 문자 발송 완료", ("01098765432",)),
            ("서버 10.20.30.40:8080로 접속 확인", ("10.20.30.40", "8080")),
            ("키 sk-proj-1234567890abcdef1234를 교체", ("sk-proj", "abcdef1234")),
            ("주민번호 900101-1234567을 검증", ("900101", "1234567")),
        ]
        for raw, forbidden in cases:
            redacted = collector.redact_and_compress(raw, 80)
            for token in forbidden:
                self.assertNotIn(token, redacted, f"Leaked {token!r} from {raw!r} -> {redacted!r}")

    def test_claude_quota_failure_and_corrupt_cache_never_raise_keyerror(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            state = Path(td)
            cache_path = state / "quota-cache.json"
            # Legacy/corrupt cache entry missing the "label" field
            cache_path.write_text(json.dumps({
                "claude": {"ts": now - 9999, "text": "80%/90%", "minPct": 80},
                "antigravity": {"ts": now - 9999, "text": "92%/97%", "minPct": 92},
            }), encoding="utf-8")

            with patch.multiple(
                collector,
                HOME=Path.home(),  # exercise the OAuth failure branch while isolating files
                STATE_DIR=state,
                QUOTA_CACHE_PATH=cache_path,
                CLAUDE_PASSIVE_QUOTA_PATH=state / "claude-quota.json",
            ), patch.object(collector, "_read_codex_quota_passive", return_value=None), \
               patch.object(collector, "_find_agy_bin", return_value=None), \
               patch.object(collector, "_read_claude_keychain_token", return_value="fake-tok"), \
               patch.object(collector.urllib.request, "urlopen", side_effect=OSError("network down")):
                items = collector.collect_quota(now, lang="en", non_blocking=False)

            self.assertEqual(len(items), 1)
            self.assertIn("CLAUDE 80%/90%", items[0]["title"])
            self.assertIn("AGY 92%/97%", items[0]["title"])
            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["claude"].get("label"), "CLAUDE")

    def test_quota_disabled_in_config_skips_quota_in_cli_and_local_api(self):
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state = home / ".agent-ticker"
            state.mkdir(parents=True)
            (state / "config.json").write_text(json.dumps({
                "enabledSources": ["antigravity", "claude", "codex", "system", "custom"]
            }), encoding="utf-8")

            with patch.multiple(
                collector,
                HOME=home,
                STATE_DIR=state,
                CUSTOM_FEED_PATH=state / "custom.json",
            ), patch.object(collector, "collect_quota", side_effect=AssertionError("quota must not run when disabled")):
                feed = collector.collect_all(enabled_sources=None, lang="en")
            self.assertTrue(all(it.get("source") != "quota" for it in feed["items"]))

    def test_codex_in_progress_session_over_111s_not_falsely_marked_done(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            # 1. Running session silent for 115s (task_started, no task_complete)
            s_run = day / "run-silent.jsonl"
            s_run.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "11111111-2222-3333-4444-555555555551", "cwd": "/tmp/proj-run"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s_run, (now - 115, now - 115))

            # 2. Abandoned started session silent for 20m (must NOT be DONE)
            s_stale = day / "stale-started.jsonl"
            s_stale.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "11111111-2222-3333-4444-555555555552", "cwd": "/tmp/proj-stale"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s_stale, (now - 1200, now - 1200))

            # 3. Completed session 115s ago (explicit task_complete -> DONE)
            s_done = day / "explicit-done.jsonl"
            s_done.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "11111111-2222-3333-4444-555555555553", "cwd": "/tmp/proj-done"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s_done, (now - 115, now - 115))

            with patch.object(collector, "HOME", home), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_codex(now, lang="en")

            by_hint = {it["action"]["windowHint"]: it for it in items}
            self.assertEqual(by_hint["proj-run"]["state"], "RUN")
            self.assertEqual(by_hint["proj-done"]["state"], "DONE")
            if "proj-stale" in by_hint:
                self.assertNotEqual(by_hint["proj-stale"]["state"], "DONE")

            # Also verify standalone stale started session becomes IDLE, never DONE
            s_run.unlink()
            s_done.unlink()
            with patch.object(collector, "HOME", home), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                stale_only = collector.collect_codex(now, lang="en")
            self.assertEqual(len(stale_only), 1)
            self.assertEqual(stale_only[0]["state"], "IDLE")

    def test_codex_grouped_workers_click_action_jumps_to_running_worker_not_finished(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        done_uuid = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        run_uuid = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            # Finished worker has NEWER mtime than the still-running worker in the same workspace
            f_done = day / "worker-done.jsonl"
            f_done.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": done_uuid, "cwd": "/tmp/shared-ws", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(f_done, (now - 5, now - 5))

            f_run = day / "worker-run.jsonl"
            f_run.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": run_uuid, "cwd": "/tmp/shared-ws", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "response_item", "payload": {"type": "reasoning", "summary": [{"text": "Investigating lock contention in worker pool"}]}}),
            ]) + "\n", encoding="utf-8")
            os.utime(f_run, (now - 25, now - 25))

            with patch.object(collector, "HOME", home), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_codex(now, lang="en")

            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["tag"], "CODEX×2")
            self.assertEqual(items[0]["state"], "RUN")
            self.assertEqual(items[0]["action"]["sessionId"], run_uuid)

    def test_different_paths_with_same_folder_basename_are_not_merged(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        u1 = "11111111-1111-1111-1111-111111111111"
        u2 = "22222222-2222-2222-2222-222222222222"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            s1 = day / "work-app.jsonl"
            s1.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": u1, "cwd": "/tmp/work/app"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s1, (now - 10, now - 10))

            s2 = day / "personal-app.jsonl"
            s2.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": u2, "cwd": "/tmp/personal/app"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s2, (now - 20, now - 20))

            with patch.object(collector, "HOME", home), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_codex(now, lang="en")

            self.assertEqual(len(items), 2, "Distinct project paths sharing basename 'app' must NOT be merged")
            self.assertEqual({it["action"]["sessionId"] for it in items}, {u1, u2})

    def test_quota_past_resets_at_clears_zero_percent_alert(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            s = day / "rollout-expired-reset.jsonl"
            s.write_text(json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        # 5h window was 100% used (0% left), but resets_at ALREADY passed 120s ago!
                        "primary": {"used_percent": 100.0, "window_minutes": 300, "resets_at": int(now - 120)},
                        "secondary": {"used_percent": 35.0, "window_minutes": 10080, "resets_at": int(now + 3600)},
                    },
                },
            }) + "\n", encoding="utf-8")

            state = home / ".agent-ticker"
            state.mkdir(parents=True)
            with patch.multiple(
                collector,
                HOME=home,
                STATE_DIR=state,
                QUOTA_CACHE_PATH=state / "quota-cache.json",
                CLAUDE_PASSIVE_QUOTA_PATH=state / "claude-quota.json",
            ), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_quota(now, lang="en")

            self.assertEqual(len(items), 1)
            q = items[0]
            self.assertEqual(q["state"], "OK")
            self.assertEqual(q["tone"], "green")
            self.assertIn("CODEX 100%(5h)/65%(7d)", q["title"])

        # Claude & Antigravity reset checks
        cl = collector._format_claude_quota(
            100.0, 20.0, now=now,
            five_h_resets_at=now - 60,
            seven_d_resets_at=now + 3600,
        )
        self.assertEqual(cl["text"], "100%/80%")
        self.assertEqual(cl["minPct"], 80)

        agy = collector._parse_agy_usage_response(
            "Gemini Models\tFive Hour Limit Remaining\t0%\t2026-05-10T11:55:00Z\n"
            "Gemini Models\tWeekly Limit Remaining\t80%\t2026-05-15T12:00:00Z\n",
            now=now,
        )
        self.assertEqual(agy["text"], "100%/80%")
        self.assertEqual(agy["minPct"], 80)

    def test_urgent_alert_or_custom_push_displays_immediately_mid_scroll(self):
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
            function requestAnimationFrame(callback) { callbacks.push(callback); }
            function frame() {
                timestamp += 50;
                callbacks.splice(0).forEach(callback => callback(timestamp));
            }
        """
        scenario = """
            window.AgentTicker.updateFeed({items: [{id: 'base-1', source: 'system', state: 'OK', title: 'Base'}]});
            // Scroll well past 40px mid-strip (offsetX ~ 200px)
            for (let i = 0; i < 60; i++) frame();
            // Push a new urgent ERR alert mid-scroll: must render immediately without waiting for wrap
            window.AgentTicker.updateFeed({items: [
                {id: 'alert-99', source: 'quota', state: 'ERR', title: 'Low Quota'},
                {id: 'base-1', source: 'system', state: 'OK', title: 'Base'}
            ]});
            const hasAlertNow = document.getElementById('set-1').innerHTML.includes('data-id="alert-99"');
            const afterAlertTransform = document.getElementById('track').style.transform;

            // Advance mid-strip again and push a new short-TTL custom push notification
            for (let i = 0; i < 60; i++) frame();
            window.AgentTicker.updateFeed({items: [
                {id: 'push-77', source: 'custom', state: 'INFO', title: 'Breaking Push'},
                {id: 'alert-99', source: 'quota', state: 'ERR', title: 'Low Quota'},
                {id: 'base-1', source: 'system', state: 'OK', title: 'Base'}
            ]});
            const hasPushNow = document.getElementById('set-1').innerHTML.includes('data-id="push-77"');
            JSON.stringify({hasAlertNow, afterAlertTransform, hasPushNow});
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertTrue(res["hasAlertNow"], "New ERR alert must appear immediately without waiting for wrap")
        self.assertEqual(res["afterAlertTransform"], "translate3d(0px, 0, 0)")
        self.assertTrue(res["hasPushNow"], "New custom push must appear immediately without waiting for wrap")

    def test_urgent_alert_waits_while_hovering_then_flushes_on_mouse_leave(self):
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
            function requestAnimationFrame(callback) { callbacks.push(callback); }
            function frame() {
                timestamp += 50;
                callbacks.splice(0).forEach(callback => callback(timestamp));
            }
        """
        scenario = """
            window.AgentTicker.updateFeed({items: [{id: 'base-1', source: 'system', state: 'OK', title: 'Base'}]});
            for (let i = 0; i < 60; i++) frame();
            window.AgentTicker.setHover(true);
            window.AgentTicker.updateFeed({items: [
                {id: 'alert-hover', source: 'quota', state: 'ERR', title: 'Urgent'},
                {id: 'base-1', source: 'system', state: 'OK', title: 'Base'}
            ]});
            const duringHover = document.getElementById('set-1').innerHTML.includes('data-id="alert-hover"');
            window.AgentTicker.setHover(false);
            const afterLeave = document.getElementById('set-1').innerHTML.includes('data-id="alert-hover"');
            JSON.stringify({duringHover, afterLeave});
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertFalse(res["duringHover"], "Must not jump scroll strip under cursor while hovering")
        self.assertTrue(res["afterLeave"], "Must flush urgent alert immediately once hover ends")

    def test_missing_agy_bin_caches_negative_timestamp_and_corrupt_ts_never_crashes(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            state = Path(td)
            cache_path = state / "quota-cache.json"
            # Corrupt ts (null / string) and NaN-equivalent non-finite minPct
            cache_path.write_text(json.dumps({
                "antigravity": {"ts": None, "text": ""},
                "claude": {"ts": "not-a-number", "label": "CLAUDE", "text": "70%/80%", "minPct": "bad"},
            }), encoding="utf-8")

            with patch.multiple(
                collector,
                HOME=Path.home(),
                STATE_DIR=state,
                QUOTA_CACHE_PATH=cache_path,
                CLAUDE_PASSIVE_QUOTA_PATH=state / "claude-quota.json",
            ), patch.object(collector, "_read_codex_quota_passive", return_value=None), \
               patch.object(collector, "_find_agy_bin", return_value=None), \
               patch.object(collector, "_read_claude_keychain_token", return_value=None):
                items = collector.collect_quota(now, lang="en", non_blocking=False)

            self.assertEqual(len(items), 1)
            self.assertIn("CLAUDE 70%/80%", items[0]["title"])
            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            # Missing agy CLI must write negative cache entry with current timestamp so 15s background loop stops
            self.assertGreaterEqual(saved["antigravity"]["ts"], now - 1)
            self.assertEqual(saved["antigravity"]["label"], "AGY")
            self.assertEqual(saved["antigravity"]["text"], "")


if __name__ == "__main__":
    unittest.main()
