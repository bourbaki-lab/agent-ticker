#!/usr/bin/env python3
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "Resources"))
sys.path.insert(0, str(TEST_DIR))
import collector
from test_ticker_inplace_and_sig import TestTickerInPlaceAndSignature


class TestDoneAndApprovalBlink(unittest.TestCase):
    def test_fresh_vs_aged_done_flags_and_stable_ack_key_across_resume_mtime_touch(self):
        today = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        u_agy_fresh = "44444444-2222-3333-4444-555555555551"
        u_agy_aged = "44444444-2222-3333-4444-555555555552"
        u_cl_fresh = "44444444-2222-3333-4444-555555555553"
        u_cx_fresh = "44444444-2222-3333-4444-555555555554"

        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state_dir = home / ".agent-ticker"
            state_dir.mkdir(parents=True)

            # 1. Antigravity fresh DONE (30s ago) vs aged DONE (22m ago)
            for uid, age_sec, prompt in (
                (u_agy_fresh, 30, "Ship payment dashboard"),
                (u_agy_aged, 22 * 60, "Archive older logs"),
            ):
                logs = home / f".gemini/antigravity/brain/{uid}/.system_generated/logs"
                logs.mkdir(parents=True)
                tp = logs / "transcript.jsonl"
                tp.write_text("\n".join([
                    json.dumps({"type": "USER_INPUT", "content": prompt}),
                    json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": []}),
                ]) + "\n", encoding="utf-8")
                os.utime(tp, (now - age_sec, now - age_sec))

            # 2. Claude fresh DONE (45s ago)
            cl_proj = home / ".claude/projects/-tmp-report"
            cl_proj.mkdir(parents=True)
            cl_file = cl_proj / f"{u_cl_fresh}.jsonl"
            cl_file.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/report-service", "message": {"role": "user", "content": "Audit API"}}),
                json.dumps({
                    "type": "assistant",
                    "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "All good."}]},
                }),
            ]) + "\n", encoding="utf-8")
            os.utime(cl_file, (now - 45, now - 45))

            # 3. Codex fresh DONE (20s ago)
            cx_day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            cx_day.mkdir(parents=True)
            cx_file = cx_day / "done-worker.jsonl"
            cx_file.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": u_cx_fresh, "cwd": "/tmp/codex-app", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(cx_file, (now - 20, now - 20))

            # 4. Custom push DONE
            custom_path = state_dir / "custom.json"
            custom_path.write_text(json.dumps({
                "items": [{"id": "ci-done", "tag": "DEPLOY", "state": "DONE", "title": "Release finished", "expiresAt": now + 120}]
            }), encoding="utf-8")

            with patch.multiple(
                collector,
                HOME=home,
                STATE_DIR=state_dir,
                APPROVALS_PATH=state_dir / "approvals.json",
                CUSTOM_FEED_PATH=custom_path,
            ):
                agy_ko = {it["action"]["sessionId"]: it for it in collector.collect_antigravity(now, lang="ko")}
                agy_en = {it["action"]["sessionId"]: it for it in collector.collect_antigravity(now, lang="en")}
                cl_ko_1 = collector.collect_claude(now, lang="ko")
                cx_ko = collector.collect_codex(now, lang="ko")
                cu_ko = collector.collect_custom(now, lang="ko")

                # Simulate claude://resume opening the session: appends last-prompt & mode metadata and touches mtime!
                ack_before_resume = cl_ko_1[0]["ackKey"]
                with open(cl_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "last-prompt"}) + "\n")
                    f.write(json.dumps({"type": "mode", "mode": "normal"}) + "\n")
                os.utime(cl_file, (now - 1, now - 1))
                cl_ko_after_resume = collector.collect_claude(now, lang="ko")
                self.assertEqual(
                    cl_ko_after_resume[0]["ackKey"],
                    ack_before_resume,
                    "Opening session via claude://resume must NOT change ackKey or re-trigger blink",
                )

                # Simulate a genuinely new user prompt + completed assistant response -> ackKey MUST change!
                with open(cl_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "Second task"}}) + "\n")
                    f.write(json.dumps({
                        "type": "assistant",
                        "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Second report."}]},
                    }) + "\n")
                os.utime(cl_file, (now, now))
                cl_ko_new_turn = collector.collect_claude(now, lang="ko")
                self.assertNotEqual(cl_ko_new_turn[0]["ackKey"], ack_before_resume)

            self.assertEqual(agy_ko[u_agy_fresh]["state"], "DONE")
            self.assertTrue(agy_ko[u_agy_fresh]["freshDone"])
            self.assertTrue(agy_ko[u_agy_fresh]["ackKey"])
            self.assertEqual(agy_ko[u_agy_fresh]["meta"], "보고 완료 · 방금")
            self.assertEqual(agy_en[u_agy_fresh]["meta"], "Done · just now")

            self.assertEqual(agy_ko[u_agy_aged]["state"], "DONE")
            self.assertFalse(agy_ko[u_agy_aged]["freshDone"])
            self.assertEqual(agy_ko[u_agy_aged]["meta"], "22분 전")

            self.assertEqual(len(cx_ko), 1)
            self.assertTrue(cx_ko[0]["freshDone"])
            self.assertEqual(cx_ko[0]["meta"], "보고 완료 · 방금")

            self.assertEqual(len(cu_ko), 1)
            self.assertEqual(cu_ko[0]["tone"], "green")
            self.assertEqual(cu_ko[0]["icon"], "✓")
            self.assertTrue(cu_ko[0]["freshDone"])
            self.assertEqual(cu_ko[0]["meta"], "보고 완료")

    def test_read_head_tail_cache_isolation_and_invalidation(self):
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            fp = Path(td) / "session.jsonl"
            fp.write_text('{"n":1}\n{"n":2}\n', encoding="utf-8")
            _, t1 = collector.read_head_tail(str(fp))
            self.assertEqual(t1[-1], '{"n":2}')
            t1.append("mutated")
            _, t2 = collector.read_head_tail(str(fp))
            self.assertEqual(t2[-1], '{"n":2}')

            with open(fp, "a", encoding="utf-8") as f:
                f.write('{"n":3}\n')
            _, t3 = collector.read_head_tail(str(fp))
            self.assertEqual(t3[-1], '{"n":3}')

    def test_clicking_done_dismisses_it_immediately_and_text_node_click_works(self):
        helper = TestTickerInPlaceAndSignature()
        res = helper._run_ticker_scenario(r"""
            window.AgentTicker.applyConfig({ language: 'ko', blindMode: false });

            // 1. Fresh DONE item arrives -> blinks (.is-done-blink) & shows ✓ 완료 · 1 badge
            const doneFeed1 = {
                items: [{
                    id: 'cl-done-1', source: 'claude', tag: 'CLAUDE', state: 'DONE', tone: 'green', icon: '✓',
                    freshDone: true, ackKey: 'turnhash1',
                    title: 'secret-billing-repo', meta: '보고 완료 · 방금',
                    blindTitle: '클로드 세션 #1 완료', blindMeta: 'NOW',
                    action: { type: 'session', provider: 'claude', sessionId: '44444444-2222-3333-4444-555555555553', target: 'Claude' }
                }]
            };
            window.AgentTicker.updateFeed(doneFeed1);
            const firstNode = document.getElementById('set-1').children[0];
            const blinkingBeforeClick = firstNode.classList.contains('is-done-blink');
            const badgeBeforeClick = document.getElementById('left-label').textContent;

            // 2. Blind Mode preserves .is-done-blink while masking sensitive repo name
            window.AgentTicker.applyConfig({ blindMode: true });
            const blindHtml = document.getElementById('set-1').innerHTML;
            window.AgentTicker.applyConfig({ blindMode: false });

            // 3. Simulate WebKit Text-node click (nodeType === 3, no .closest on e.target!) on .item-title
            const itemNode = document.getElementById('set-1').children[0];
            const titleSpan = itemNode.querySelector('.item-title');
            const fakeTextNode = { nodeType: 3, parentElement: titleSpan };
            document.getElementById('viewport').dispatch('click', { target: fakeTextNode });

            // Immediately after click: DONE item is dismissed (replaced by calm STANDBY since it was the only item)
            const idAfterClick = document.getElementById('set-1').children[0].getAttribute('data-id');
            const anyBlinkAfterClick = document.getElementById('set-1').children[0].classList.contains('is-done-blink');
            const badgeAfterClick = document.getElementById('left-label').textContent;
            const openActions = posted.filter(p => p.cmd === 'openAction').length;

            // 4. Subsequent poll with same ackKey stays dismissed!
            window.AgentTicker.updateFeed({
                items: [{
                    ...doneFeed1.items[0],
                    meta: '보고 완료 · 1분 전'
                }]
            });
            const staysDismissedSameAck = document.getElementById('set-1').children[0].getAttribute('data-id') === 'standby';

            // 5. Newer completion (updated ackKey) reappears and blinks again!
            window.AgentTicker.updateFeed({
                items: [{
                    ...doneFeed1.items[0],
                    ackKey: 'turnhash2',
                    meta: '보고 완료 · 방금'
                }]
            });
            const reappearsOnNewTurn = document.getElementById('set-1').children[0].getAttribute('data-id') === 'cl-done-1';
            const reblinksOnNewTurn = document.getElementById('set-1').children[0].classList.contains('is-done-blink');

            // 6. Clicking an APPROVAL item stops its blinking immediately while keeping the item visible
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'cl-app-1', source: 'claude', tag: 'CLAUDE', state: 'APPROVAL', tone: 'gold', icon: '✦',
                    title: 'Allow migration?', meta: '승인 대기',
                    action: { type: 'app', target: 'Claude' }
                }]
            });
            const approvalBlinkBefore = document.getElementById('set-1').children[0].classList.contains('is-approval');
            document.getElementById('viewport').dispatch('click', { target: document.getElementById('set-1').children[0] });
            const approvalBlinkAfter = document.getElementById('set-1').children[0].classList.contains('is-approval');

            JSON.stringify({
                blinkingBeforeClick,
                badgeBeforeClick,
                blindHtml,
                idAfterClick,
                anyBlinkAfterClick,
                badgeAfterClick,
                openActions,
                staysDismissedSameAck,
                reappearsOnNewTurn,
                reblinksOnNewTurn,
                approvalBlinkBefore,
                approvalBlinkAfter
            });
        """)

        self.assertTrue(res["blinkingBeforeClick"])
        self.assertEqual(res["badgeBeforeClick"], "✓ 완료 · 1")
        self.assertIn("is-done-blink", res["blindHtml"])
        self.assertNotIn("secret-billing-repo", res["blindHtml"])
        self.assertEqual(res["idAfterClick"], "standby")
        self.assertFalse(res["anyBlinkAfterClick"])
        self.assertEqual(res["badgeAfterClick"], "LIVE")
        self.assertEqual(res["openActions"], 1)
        self.assertTrue(res["staysDismissedSameAck"])
        self.assertTrue(res["reappearsOnNewTurn"])
        self.assertTrue(res["reblinksOnNewTurn"])
        self.assertTrue(res["approvalBlinkBefore"])
        self.assertFalse(res["approvalBlinkAfter"])

    def test_fresh_done_surfaces_ahead_of_run_until_clicked_then_disappears(self):
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state_dir = home / ".agent-ticker"
            state_dir.mkdir(parents=True)
            fake_run = [{"id": "agy-run", "source": "antigravity", "tag": "AGY", "state": "RUN", "priority": 100, "ts": 200.0}]
            fake_done = [{
                "id": "cl-done", "source": "claude", "tag": "CLAUDE", "state": "DONE",
                "freshDone": True, "ackKey": "turn999", "priority": 55, "ts": 190.0,
            }]
            fake_quota = [{"id": "quota-summary", "source": "quota", "tag": "QUOTA", "state": "WARN", "priority": 88, "ts": 210.0}]
            with patch.multiple(collector, HOME=home, STATE_DIR=state_dir), \
                 patch.object(collector, "collect_antigravity", return_value=fake_run), \
                 patch.object(collector, "collect_claude", return_value=fake_done), \
                 patch.object(collector, "collect_quota", return_value=fake_quota):
                feed = collector.collect_all(["antigravity", "claude", "quota"], lang="ko")
            self.assertEqual([it["id"] for it in feed["items"]], ["cl-done", "agy-run", "quota-summary"])

        helper = TestTickerInPlaceAndSignature()
        res = helper._run_ticker_scenario(r"""
            window.AgentTicker.applyConfig({ language: 'ko', theme: 'glass-neon', blindMode: false });
            const feedPayload = {
                items: [
                    { id: 'agy-run', source: 'antigravity', tag: 'AGY', state: 'RUN', tone: 'cyan', title: 'Running task', meta: '실행중' },
                    { id: 'cl-done', source: 'claude', tag: 'CLAUDE', state: 'DONE', tone: 'green', icon: '✓',
                      freshDone: true, ackKey: 'turn999', title: 'Report ready', meta: '보고 완료 · 방금',
                      action: { type: 'app', target: 'Claude' } }
                ]
            };
            window.AgentTicker.updateFeed(feedPayload);
            const firstIdBeforeClick = document.getElementById('set-1').children[0].getAttribute('data-id');
            const badgeBeforeClick = document.getElementById('left-label').textContent;

            // Click the blinking DONE report at index 0 -> opens session & immediately removes cl-done from ticker
            document.getElementById('viewport').dispatch('click', { target: document.getElementById('set-1').children[0] });
            const idsImmediatelyAfterClick = Array.from(new Set(document.getElementById('set-1').children.map(c => c.getAttribute('data-id'))));
            window.AgentTicker.updateFeed(feedPayload);
            const idsAfterNextPoll = Array.from(new Set(document.getElementById('set-1').children.map(c => c.getAttribute('data-id'))));
            const badgeAfterAck = document.getElementById('left-label').textContent;
            JSON.stringify({ firstIdBeforeClick, badgeBeforeClick, idsImmediatelyAfterClick, idsAfterNextPoll, badgeAfterAck });
        """)
        self.assertEqual(res["firstIdBeforeClick"], "cl-done")
        self.assertEqual(res["badgeBeforeClick"], "LIVE · 1 · ✓1")
        self.assertEqual(res["idsImmediatelyAfterClick"], ["agy-run"])
        self.assertEqual(res["idsAfterNextPoll"], ["agy-run"])
        self.assertEqual(res["badgeAfterAck"], "LIVE · 1")


if __name__ == "__main__":
    unittest.main()
