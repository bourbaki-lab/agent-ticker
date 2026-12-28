#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST_DIR.parent / "Resources"))
import collector


class TestReasoningStream(unittest.TestCase):
    def test_extract_reasoning_redacts_secrets_and_strips_filler(self):
        raw = "Okay, hmm, let me check /Users/alice/My Secret/vault.db with sk-proj-secret1234567890abcd.\nVerifying mutex lock ordering before commit."
        out = collector.extract_reasoning_snippet(raw, 44)
        self.assertNotIn("sk-proj", out)
        self.assertNotIn("vault.db", out)
        self.assertNotIn("My Secret", out)
        self.assertLessEqual(len(out), 44)
        self.assertIn("Verifying mutex lock", out)

    def test_extract_reasoning_prefers_bold_summary_heading(self):
        raw = "Some background context here.\n**Validating concurrent flock writes**\nMore text."
        out = collector.extract_reasoning_snippet(raw, 40)
        self.assertEqual(out, "Validating concurrent flock writes")

    def test_antigravity_live_reasoning_and_blind_isolation(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            logs = home / ".gemini/antigravity/brain/conv-reason-1/.system_generated/logs"
            logs.mkdir(parents=True)
            tfile = logs / "transcript.jsonl"
            tfile.write_text("\n".join([
                json.dumps({"type": "USER_INPUT", "content": "Fix payment settlement race condition"}),
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "thinking": "Hmm, checking lock ordering in settlement ledger with key sk-proj-9999999999999999.",
                    "tool_calls": [{"name": "run_command", "args": {"toolSummary": "Run lock test"}}],
                }),
            ]), encoding="utf-8")
            os.utime(tfile, (now, now))

            with patch.object(collector, "HOME", home):
                live = collector.collect_antigravity(now, lang="en", reasoning_mode=True)
                compact = collector.collect_antigravity(now, lang="en", reasoning_mode=False)

        self.assertEqual(len(live), 1)
        item = live[0]
        self.assertTrue(item["reasoning"])
        self.assertEqual(item["icon"], "💭")
        self.assertIn("checking lock ordering", item["title"].lower())
        self.assertNotIn("sk-proj", item["title"])
        self.assertEqual(item["blindMeta"], "THINKING")
        self.assertNotIn("settlement", item["blindTitle"].lower())
        self.assertNotIn("lock", item["blindTitle"].lower())

        self.assertFalse(compact[0]["reasoning"])
        self.assertEqual(compact[0]["icon"], "●")

    def test_codex_reasoning_summary_and_interim_agent_thought(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            s1 = day / "r1.jsonl"
            s1.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "aaaa0000-0000-0000-0000-000000000001", "cwd": "/tmp/physics-lab"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "response_item", "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": "**Cross-checking fluid shear equations**"}]}}),
            ]), encoding="utf-8")
            s2 = day / "r2.jsonl"
            s2.write_text("\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "aaaa0000-0000-0000-0000-000000000002", "cwd": "/tmp/math-notes"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "AgentMessage", "content": [{"type": "Text", "text": "264개 중 224개 검산 완료, 잔여 계수 확인 중입니다."}]}}}),
            ]), encoding="utf-8")
            os.utime(s1, (now, now))
            os.utime(s2, (now - 5, now - 5))

            with patch.object(collector, "HOME", home), \
                    patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_codex(now, lang="ko", reasoning_mode=True)

        self.assertEqual(len(items), 2)
        by_prefix = {it["title"].split(" ▸ ")[0]: it for it in items}
        self.assertTrue(by_prefix["physics-lab"]["reasoning"])
        self.assertIn("Cross-checking fluid shear", by_prefix["physics-lab"]["title"])
        self.assertEqual(by_prefix["physics-lab"]["blindMeta"], "THINKING")
        self.assertTrue(by_prefix["math-notes"]["reasoning"])
        self.assertIn("224개 검산 완료", by_prefix["math-notes"]["title"])

    def test_claude_midturn_reasoning_and_blind_isolation(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            proj = home / ".claude/projects/-tmp-study"
            proj.mkdir(parents=True)
            s = proj / "c1.jsonl"
            s.write_text("\n".join([
                json.dumps({"type": "user", "cwd": "/tmp/study"}),
                json.dumps({"type": "custom-title", "customTitle": "회로 억제 분석"}),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "stop_reason": None,
                        "content": [
                            {"type": "thinking", "thinking": ""},
                            {"type": "text", "text": "결정적 단서가 나왔습니다. 다른 설명이 가능한지 확인 중입니다."},
                            {"type": "tool_use", "name": "Bash", "input": {"description": "Check circuit log"}},
                        ],
                    },
                }),
            ]), encoding="utf-8")
            os.utime(s, (now, now))

            with patch.object(collector, "HOME", home):
                items = collector.collect_claude(now, lang="ko", reasoning_mode=True)

        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertTrue(it["reasoning"])
        self.assertEqual(it["icon"], "💭")
        self.assertIn("결정적 단서가 나왔습니다", it["title"])
        self.assertEqual(it["blindMeta"], "THINKING")
        self.assertNotIn("단서", it["blindTitle"])
        self.assertNotIn("회로", it["blindTitle"])
        self.assertIn("다른 설명이 가능한지", it["title"])

    def test_extract_reasoning_joins_sentences_and_avoids_premature_chop_and_empty_parens(self):
        raw = (
            "강의 원고 2건 (/Users/alice/docs/a.md)과 검산 프로그램 (/Users/alice/docs/b.py)을 작성했습니다. "
            "이제 핵심 계수와 경계 조건을 교차 검증하며 잔여 오류를 확인하고 있습니다."
        )
        out = collector.extract_reasoning_snippet(raw)
        self.assertNotIn("/Users/", out)
        self.assertNotIn("( )", out)
        self.assertNotIn("()", out)
        self.assertGreater(len(out), 55)
        self.assertLessEqual(len(out), collector.REASONING_SNIPPET_MAX)
        self.assertIn("강의 원고 2건", out)
        self.assertIn("핵심 계수와 경계 조건", out)


if __name__ == "__main__":
    unittest.main()
