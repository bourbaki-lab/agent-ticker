#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "Resources"))
import collector


class TestCLISupport(unittest.TestCase):
    def test_antigravity_collects_both_app_and_cli_and_cli_only(self):
        now = 1_800_000_000.0
        app_uuid = "11111111-1111-4111-8111-111111111111"
        cli_uuid = "22222222-2222-4222-8222-222222222222"

        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            # CLI-only first (no desktop brain directory yet)
            cli_tr = home / ".gemini/antigravity-cli/brain" / cli_uuid / ".system_generated/logs/transcript.jsonl"
            cli_tr.parent.mkdir(parents=True)
            cli_tr.write_text(
                json.dumps({"type": "USER_INPUT", "content": "Investigate parser benchmark"}) + "\n"
                + json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "thinking": "Profiling tokenizer allocation hotspots across input chunks.",
                    "tool_calls": [{"name": "run_command", "arguments": {"toolSummary": "Run benchmark"}}],
                }) + "\n",
                encoding="utf-8",
            )
            os.utime(cli_tr, (now - 1, now - 1))

            with patch.object(collector, "HOME", home):
                cli_only = collector.collect_antigravity(now, lang="en", reasoning_mode=True)

            self.assertEqual(len(cli_only), 1)
            self.assertEqual(cli_only[0]["tag"], "AGY CLI")
            self.assertEqual(cli_only[0]["state"], "RUN")
            self.assertTrue(cli_only[0]["reasoning"])
            self.assertEqual(cli_only[0]["action"]["provider"], "antigravity-cli")
            self.assertEqual(cli_only[0]["action"]["surface"], "cli")
            self.assertEqual(cli_only[0]["action"]["sessionId"], cli_uuid)
            self.assertIn("Terminal", cli_only[0]["action"]["fallbacks"])

            # Now add desktop app session alongside CLI session
            app_tr = home / ".gemini/antigravity/brain" / app_uuid / ".system_generated/logs/transcript.jsonl"
            app_tr.parent.mkdir(parents=True)
            app_tr.write_text(
                json.dumps({"type": "USER_INPUT", "content": "Desktop refactor task"}) + "\n",
                encoding="utf-8",
            )
            os.utime(app_tr, (now, now))

            with patch.object(collector, "HOME", home):
                both = collector.collect_antigravity(now, lang="en", reasoning_mode=True)

            self.assertEqual(len(both), 2)
            tags = {it["tag"]: it for it in both}
            self.assertIn("AGY", tags)
            self.assertIn("AGY CLI", tags)
            self.assertEqual(tags["AGY"]["action"]["surface"], "desktop")
            self.assertEqual(tags["AGY"]["action"]["target"], "Antigravity")
            self.assertEqual(tags["AGY CLI"]["action"]["surface"], "cli")

    def test_claude_distinguishes_desktop_and_cli_sessions(self):
        now = 1_800_000_000.0
        desk_uuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        cli_uuid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            proj = home / ".claude/projects/-tmp-demo-app"
            proj.mkdir(parents=True)

            f_desk = proj / f"{desk_uuid}.jsonl"
            f_desk.write_text(
                json.dumps({"type": "custom-title", "customTitle": "Shared Repo", "cwd": "/tmp/demo-app", "entrypoint": "claude-desktop"}) + "\n"
                + json.dumps({"type": "user", "entrypoint": "claude-desktop"}) + "\n",
                encoding="utf-8",
            )
            os.utime(f_desk, (now, now))

            f_cli = proj / f"{cli_uuid}.jsonl"
            f_cli.write_text(
                json.dumps({"type": "custom-title", "customTitle": "Shared Repo", "cwd": "/tmp/demo-app", "entrypoint": "sdk-cli"}) + "\n"
                + json.dumps({"type": "user", "entrypoint": "sdk-cli"}) + "\n",
                encoding="utf-8",
            )
            os.utime(f_cli, (now - 2, now - 2))

            with patch.object(collector, "HOME", home):
                items = collector.collect_claude(now, lang="en", reasoning_mode=True)

            self.assertEqual(len(items), 2)
            by_tag = {it["tag"]: it for it in items}
            self.assertIn("CLAUDE", by_tag)
            self.assertIn("CLAUDE CLI", by_tag)
            self.assertEqual(by_tag["CLAUDE"]["action"]["surface"], "desktop")
            self.assertEqual(by_tag["CLAUDE"]["action"]["target"], "Claude")
            self.assertEqual(by_tag["CLAUDE CLI"]["action"]["surface"], "cli")
            self.assertEqual(by_tag["CLAUDE CLI"]["action"]["sessionId"], cli_uuid)
            self.assertIn("Terminal", by_tag["CLAUDE CLI"]["action"]["fallbacks"])

    def test_codex_distinguishes_desktop_and_cli_and_groups_cli_workers(self):
        today = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
        now = today.timestamp()
        desk_uuid = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
        cli_uuid_1 = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        cli_uuid_2 = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"

        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            home = Path(td)
            day = home / ".codex/sessions" / today.strftime("%Y/%m/%d")
            day.mkdir(parents=True)

            d1 = day / "rollout-desk.jsonl"
            d1.write_text(
                json.dumps({"type": "session_meta", "payload": {"id": desk_uuid, "cwd": "/tmp/proj-x", "originator": "Codex Desktop", "source": "vscode"}}) + "\n"
                + json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n",
                encoding="utf-8",
            )
            os.utime(d1, (now, now))

            c1 = day / "rollout-cli-1.jsonl"
            c1.write_text(
                json.dumps({"type": "session_meta", "payload": {"id": cli_uuid_1, "cwd": "/tmp/proj-x", "originator": "codex_cli_rs", "source": "cli"}}) + "\n"
                + json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n",
                encoding="utf-8",
            )
            os.utime(c1, (now - 1, now - 1))

            c2 = day / "rollout-cli-2.jsonl"
            c2.write_text(
                json.dumps({"type": "session_meta", "payload": {"id": cli_uuid_2, "cwd": "/tmp/proj-x", "originator": "codex_exec", "source": "exec"}}) + "\n"
                + json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n",
                encoding="utf-8",
            )
            os.utime(c2, (now - 2, now - 2))

            with patch.object(collector, "HOME", home), patch.object(collector, "datetime") as clock:
                clock.now.return_value = today
                items = collector.collect_codex(now, lang="en", reasoning_mode=True)

            self.assertEqual(len(items), 2)
            by_surface = {it["action"]["surface"]: it for it in items}
            self.assertIn("desktop", by_surface)
            self.assertIn("cli", by_surface)
            self.assertEqual(by_surface["desktop"]["tag"], "CODEX")
            self.assertEqual(by_surface["desktop"]["action"]["target"], "Codex")
            self.assertEqual(by_surface["cli"]["tag"], "CODEX CLI×2")
            self.assertEqual(by_surface["cli"]["action"]["sessionId"], cli_uuid_1)
            self.assertIn("Terminal", by_surface["cli"]["action"]["fallbacks"])

    def test_swift_routes_cli_surface_to_running_terminal_first(self):
        ad = (REPO_ROOT / "Sources/AppDelegate.swift").read_text(encoding="utf-8")
        self.assertIn('action["surface"]', ad)
        self.assertIn('if surface == "cli"', ad)
        self.assertIn("activateRunningApp(", ad)


if __name__ == "__main__":
    unittest.main()
