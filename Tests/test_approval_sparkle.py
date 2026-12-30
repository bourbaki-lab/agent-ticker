#!/usr/bin/env python3
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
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


class TestApprovalSparkle(unittest.TestCase):
    def test_antigravity_ask_question_and_plan_feedback_enter_approval_and_clear_on_reply(self):
        now = time.time()
        u_q = "11111111-2222-3333-4444-555555555551"
        u_p = "11111111-2222-3333-4444-555555555552"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state_dir = home / ".agent-ticker"

            # 1. ask_question waiting for user selection
            q_logs = home / f".gemini/antigravity/brain/{u_q}/.system_generated/logs"
            q_logs.mkdir(parents=True)
            qt = q_logs / "transcript.jsonl"
            qt.write_text("\n".join([
                json.dumps({"type": "USER_INPUT", "content": "Deploy production service"}),
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{
                        "name": "ask_question",
                        "args": {"questions": [{"question": "Which region should we deploy to first?"}]},
                    }],
                }),
            ]) + "\n", encoding="utf-8")
            os.utime(qt, (now - 15, now - 15))

            # 2. Plan artifact with RequestFeedback=True waiting on "Proceed" button
            p_logs = home / f".gemini/antigravity/brain/{u_p}/.system_generated/logs"
            p_logs.mkdir(parents=True)
            pt = p_logs / "transcript.jsonl"
            pt.write_text("\n".join([
                json.dumps({"type": "USER_INPUT", "content": "Design migration plan"}),
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{
                        "name": "write_file",
                        "args": {
                            "Path": "/tmp/plan.md",
                            "ArtifactMetadata": {"Summary": "Plan", "UserFacing": True, "RequestFeedback": True},
                        },
                    }],
                }),
                json.dumps({"type": "GENERIC", "status": "DONE", "content": "Created file."}),
                json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": []}),
            ]) + "\n", encoding="utf-8")
            os.utime(pt, (now - 20, now - 20))

            with patch.multiple(collector, HOME=home, STATE_DIR=state_dir, APPROVALS_PATH=state_dir / "approvals.json"):
                items = collector.collect_antigravity(now, lang="ko", reasoning_mode=True)

            by_sid = {it["action"]["sessionId"]: it for it in items}
            self.assertEqual(by_sid[u_q]["state"], "APPROVAL")
            self.assertEqual(by_sid[u_q]["tone"], "gold")
            self.assertEqual(by_sid[u_q]["icon"], "✦")
            self.assertEqual(by_sid[u_q]["meta"], "응답 대기")
            self.assertEqual(by_sid[u_q]["blindMeta"], "APPROVAL")
            self.assertIn("승인 대기", by_sid[u_q]["blindTitle"])
            self.assertNotIn("region", by_sid[u_q]["blindTitle"])

            self.assertEqual(by_sid[u_p]["state"], "APPROVAL")
            self.assertEqual(by_sid[u_p]["meta"], "계획 승인 대기")

            # Once user clicks Proceed (USER_INPUT), approval state clears immediately
            with open(pt, "a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "USER_INPUT", "content": "Proceed with the plan"}) + "\n")
            os.utime(pt, (now - 2, now - 2))

            with patch.multiple(collector, HOME=home, STATE_DIR=state_dir, APPROVALS_PATH=state_dir / "approvals.json"):
                items_after = collector.collect_antigravity(now, lang="ko", reasoning_mode=True)
            by_sid_after = {it["action"]["sessionId"]: it for it in items_after}
            self.assertEqual(by_sid_after[u_p]["state"], "RUN")

    def test_claude_interactive_tools_and_permission_hook_lifecycle(self):
        now = time.time()
        u_ask = "22222222-2222-3333-4444-555555555551"
        u_bash = "22222222-2222-3333-4444-555555555552"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state_dir = home / ".agent-ticker"
            proj = home / ".claude/projects/-tmp-app"
            proj.mkdir(parents=True)

            # 1. Passive AskUserQuestion followed by trailing last-prompt/custom-title/mode metadata
            f_ask = proj / f"{u_ask}.jsonl"
            f_ask.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/app-one", "message": {"role": "user", "content": "Setup auth"}}),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "stop_reason": "tool_use",
                        "content": [{
                            "type": "tool_use",
                            "name": "AskUserQuestion",
                            "input": {"questions": [{"question": "Use OAuth2 or passkeys?"}]},
                        }],
                    },
                }),
                json.dumps({"type": "last-prompt"}),
                json.dumps({"type": "mode", "mode": "normal"}),
            ]) + "\n", encoding="utf-8")
            os.utime(f_ask, (now - 10, now - 10))

            # 2. Bash tool awaiting PermissionRequest hook
            f_bash = proj / f"{u_bash}.jsonl"
            f_bash.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/secret-folder-path", "message": {"role": "user", "content": "Run migration"}}),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "stop_reason": "tool_use",
                        "content": [{"type": "tool_use", "name": "Bash", "input": {"description": "Apply DB schema"}}],
                    },
                }),
            ]) + "\n", encoding="utf-8")
            os.utime(f_bash, (now - 5, now - 5))

            with patch.multiple(collector, HOME=home, STATE_DIR=state_dir, APPROVALS_PATH=state_dir / "approvals.json"), \
                 patch.object(collector.time, "time", return_value=now):
                collector._record_hook_event("claude", {
                    "hook_event_name": "PermissionRequest",
                    "session_id": u_bash,
                    "cwd": "/tmp/secret-folder-path",
                    "tool_name": "Bash",
                })
                # Verify approvals.json is 0o600 and stores ZERO raw filesystem paths
                ap_path = state_dir / "approvals.json"
                self.assertEqual(stat.S_IMODE(ap_path.stat().st_mode), 0o600)
                self.assertNotIn("secret-folder-path", ap_path.read_text(encoding="utf-8"))

                items = collector.collect_claude(now, lang="ko", reasoning_mode=True)
                by_sid = {it["action"]["sessionId"]: it for it in items}
                self.assertEqual(by_sid[u_ask]["state"], "APPROVAL")
                self.assertEqual(by_sid[u_ask]["meta"], "응답 대기")
                self.assertEqual(by_sid[u_bash]["state"], "APPROVAL")
                self.assertEqual(by_sid[u_bash]["meta"], "승인 대기")

                # PostToolUse hook immediately clears approval back to RUN
                collector._record_hook_event("claude", {
                    "hook_event_name": "PostToolUse",
                    "session_id": u_bash,
                    "cwd": "/tmp/secret-folder-path",
                    "tool_name": "Bash",
                })
                items2 = collector.collect_claude(now, lang="ko", reasoning_mode=True)
                by_sid2 = {it["action"]["sessionId"]: it for it in items2}
                self.assertEqual(by_sid2[u_bash]["state"], "RUN")

    def test_codex_approval_events_and_grouped_worker_promotion(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        u_run = "33333333-2222-3333-4444-555555555551"
        u_app = "33333333-2222-3333-4444-555555555552"
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            state_dir = home / ".agent-ticker"
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            # Newer worker is normal RUN, slightly older sibling worker in same workspace is awaiting exec_approval_request
            s1 = day / "w-run.jsonl"
            s1.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": u_run, "cwd": "/tmp/shared-codex", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s1, (now - 3, now - 3))

            s2 = day / "w-approval.jsonl"
            s2.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": u_app, "cwd": "/tmp/shared-codex", "originator": "Codex Desktop"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "exec_approval_request", "reason": "Allow git push to remote?"}}),
            ]) + "\n", encoding="utf-8")
            os.utime(s2, (now - 12, now - 12))

            with patch.multiple(collector, HOME=home, STATE_DIR=state_dir, APPROVALS_PATH=state_dir / "approvals.json"), \
                 patch.object(collector.time, "time", return_value=now):
                items = collector.collect_codex(now, lang="ko", reasoning_mode=True)
                feed = collector.collect_all(["codex"], lang="ko", reasoning_mode=True)

            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["state"], "APPROVAL")
            self.assertEqual(items[0]["tone"], "gold")
            self.assertEqual(items[0]["tag"], "CODEX×2")
            self.assertEqual(items[0]["action"]["sessionId"], u_app, "Click must jump to the approval-waiting worker")
            self.assertEqual(feed["stats"]["approvals"], 1)

    def test_hook_installer_is_non_destructive_and_idempotent(self):
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            cl_dir = home / ".claude"
            cx_dir = home / ".codex"
            cl_dir.mkdir(parents=True)
            cx_dir.mkdir(parents=True)
            (cl_dir / "settings.json").write_text(json.dumps({
                "theme": "dark",
                "hooks": {
                    "PermissionRequest": [{"hooks": [{"type": "command", "command": "echo existing-claude"}]}],
                },
            }), encoding="utf-8")
            (cx_dir / "hooks.json").write_text(json.dumps({
                "hooks": {
                    "PermissionRequest": [{"hooks": [{"command": "echo existing-codex"}]}],
                },
            }), encoding="utf-8")

            with patch.multiple(collector, HOME=home, STATE_DIR=home / ".agent-ticker", APPROVALS_PATH=home / ".agent-ticker/approvals.json"):
                self.assertFalse(collector.get_approval_hooks_status()["installed"])
                st1 = collector.set_approval_hooks_installed(True)
                st2 = collector.set_approval_hooks_installed(True)  # idempotent second call
                self.assertTrue(st1["installed"])
                self.assertTrue(st2["installed"])

                cl_after = json.loads((cl_dir / "settings.json").read_text(encoding="utf-8"))
                self.assertEqual(cl_after["theme"], "dark")
                self.assertEqual(len(cl_after["hooks"]["PermissionRequest"]), 2)

                st_off = collector.set_approval_hooks_installed(False)
                self.assertFalse(st_off["installed"])
                cl_removed = json.loads((cl_dir / "settings.json").read_text(encoding="utf-8"))
                self.assertEqual(len(cl_removed["hooks"]["PermissionRequest"]), 1)
                self.assertIn("existing-claude", json.dumps(cl_removed))

    def test_ticker_html_renders_sparkling_approval_classes_badge_and_blind_safety(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        self.assertIn("@keyframes approval-capsule-glow", html)
        self.assertIn("@keyframes approval-shimmer-sweep", html)
        self.assertIn("@keyframes approval-beacon-twinkle", html)
        self.assertIn(".ticker-item.is-approval", html)

        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const classes = new Set();
            const document = {
                createElement() {
                    return { className: '', textContent: '', remove() {}, appendChild() {}, insertBefore() {} };
                },
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        _html: '',
                        style: {},
                        textContent: '',
                        classList: {
                            toggle(c, f) { if (f) classes.add(c); else classes.delete(c); },
                            add(c) { classes.add(c); },
                            remove(c) { classes.delete(c); },
                            contains(c) { return classes.has(c); }
                        },
                        setAttribute() {}, addEventListener() {},
                        get innerHTML() { return this._html; },
                        set innerHTML(v) { this._html = String(v); },
                        getBoundingClientRect: () => ({width: id === 'viewport' ? 1200 : 1800}),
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
            window.AgentTicker.applyConfig({ language: 'ko', blindMode: false });
            window.AgentTicker.updateFeed({items: [{
                id: 'cl-1', source: 'claude', tag: 'CLAUDE', state: 'RUN', tone: 'amber',
                title: 'billing-api ▸ Running tests', meta: '실행중',
                blindTitle: '클로드 세션 #1 실행 중', blindMeta: 'ACTIVE'
            }]});
            for (let i = 0; i < 40; i++) frame();

            // Escalate cl-1 to APPROVAL (with different ID or same ID) -> must render is-approval + sparkle prefix + left badge
            window.AgentTicker.updateFeed({items: [
                {
                    id: 'cl-approval', source: 'claude', tag: 'CLAUDE', state: 'APPROVAL', tone: 'gold', icon: '✦',
                    title: 'billing-api ▸ Allow database migration?', meta: '승인 대기',
                    blindTitle: '클로드 세션 #1 승인 대기 중', blindMeta: 'APPROVAL'
                }
            ]});
            const liveHtml = document.getElementById('set-1').innerHTML;
            const liveBadge = document.getElementById('left-label').textContent;
            const hasApprovalClass = classes.has('has-approval');
            const resetTransform = document.getElementById('track').style.transform;

            // Switch to Blind Mode -> must stay sparkling (.is-approval) while hiding secret title completely
            window.AgentTicker.applyConfig({ blindMode: true });
            const blindHtml = document.getElementById('set-1').innerHTML;
            const blindBadge = document.getElementById('left-label').textContent;

            JSON.stringify({ liveHtml, liveBadge, hasApprovalClass, resetTransform, blindHtml, blindBadge });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertIn("tone-gold is-approval", res["liveHtml"])
        self.assertIn("✦ CLAUDE", res["liveHtml"])
        self.assertIn("[승인 대기]", res["liveHtml"])
        self.assertEqual(res["liveBadge"], "✦ 승인 · 1")
        self.assertTrue(res["hasApprovalClass"])
        self.assertEqual(res["resetTransform"], "translate3d(0px, 0, 0)")

        # Blind Mode preserves sparkling .is-approval visual while strictly masking project & prompt
        self.assertEqual(res["blindBadge"], "BLIND")
        self.assertIn("tone-gold is-approval", res["blindHtml"])
        self.assertNotIn("billing-api", res["blindHtml"])
        self.assertNotIn("database migration", res["blindHtml"])
        self.assertIn("클로드 세션 #1 승인 대기 중", res["blindHtml"])


if __name__ == "__main__":
    unittest.main()
