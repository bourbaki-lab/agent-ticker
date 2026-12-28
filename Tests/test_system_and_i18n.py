#!/usr/bin/env python3
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "Resources"))
import collector


class TestSystemAndOpenSourceHygiene(unittest.TestCase):
    def test_nfc_normalization_for_macos_nfd_hangul(self):
        nfd = unicodedata.normalize("NFD", "프로젝트테스트")
        self.assertGreater(len(nfd), len("프로젝트테스트"))
        cleaned = collector.clean_workspace_name(f"/tmp/{nfd}")
        self.assertEqual(cleaned, "프로젝트테스트")
        self.assertEqual(len(cleaned), 7)
        compressed = collector.redact_and_compress(nfd, 28)
        self.assertEqual(compressed, "프로젝트테스트")

    def test_custom_env_var_agent_roots(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"CODEX_HOME": td, "CLAUDE_CONFIG_DIR": td, "ANTIGRAVITY_APP_DATA_DIR": td}):
                self.assertEqual(collector._resolve_agent_root("CODEX_HOME", (".codex",)), Path(td))
                self.assertEqual(collector._resolve_agent_root("CLAUDE_CONFIG_DIR", (".claude",)), Path(td))
                self.assertEqual(collector._resolve_agent_root("ANTIGRAVITY_APP_DATA_DIR", (".gemini", "antigravity")), Path(td))

    def test_collect_system_local_mac_metrics(self):
        items = collector.collect_system(time.time(), lang="en")
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["tag"], "MAC")
        self.assertIn("CPU", it["title"])
        self.assertIn("RAM", it["title"])
        self.assertEqual(it["blindTitle"], it["title"])

    def test_bilingual_en_ko_standby_and_phases(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.multiple(collector, HOME=Path(td), STATE_DIR=Path(td) / ".agent-ticker",
                                CUSTOM_FEED_PATH=Path(td) / ".agent-ticker/custom.json"):
                en = collector.collect_all(["antigravity", "claude", "codex", "custom"], lang="en")
                ko = collector.collect_all(["antigravity", "claude", "codex", "custom"], lang="ko")
                self.assertIn("Monitoring", en["items"][0]["title"])
                self.assertIn("모니터링", ko["items"][0]["title"])
        self.assertEqual(collector.tool_name_to_phase("run_command", "en"), "Running command")
        self.assertEqual(collector.tool_name_to_phase("run_command", "ko"), "명령 실행")

    def test_antigravity_skips_non_object_jsonl(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            th = Path(td)
            log_dir = th / ".gemini/antigravity/brain/conv-null-1/.system_generated/logs"
            log_dir.mkdir(parents=True)
            (log_dir / "transcript.jsonl").write_text(
                "null\n[1,2,3]\n\"str\"\n" + json.dumps({"type": "USER_INPUT", "content": "Build ticker release"}) + "\n",
                encoding="utf-8",
            )
            with patch.object(collector, "HOME", th):
                items = collector.collect_antigravity(now, lang="en")
                self.assertEqual(len(items), 1)
                self.assertIn("Build ticker release", items[0]["title"])

    def test_no_hardcoded_developer_paths_or_lan_ips_in_repo(self):
        # Dynamically check that the current developer's home username and private LAN IPs are never hardcoded
        current_user = Path.home().name
        generic_placeholders = {"runner", "root", "user", "alice", "bob", "test", "demo", "mac", "admin"}
        personal_user_re = (
            re.compile(re.escape(current_user), re.IGNORECASE)
            if current_user and len(current_user) >= 4 and current_user.lower() not in generic_placeholders
            else None
        )
        hardcoded_user_path_re = re.compile(r"/Users/(?!alice\b|bob\b|user\b|test\b|demo\b|x\b|<)[A-Za-z0-9_-][A-Za-z0-9._-]+")
        lan_ip_re = re.compile(r"\b(?:192\.168|10\.\d{1,3})\.\d{1,3}\.\d{1,3}\b")

        scan_files = [
            REPO_ROOT / "build.sh",
            REPO_ROOT / "README.md",
            REPO_ROOT / "README.ko.md",
            REPO_ROOT / "SECURITY.md",
            REPO_ROOT / "CONTRIBUTING.md",
            REPO_ROOT / "LICENSE",
        ]
        for sub in ("Sources", "Resources", "Tests", "scripts", ".github"):
            d = REPO_ROOT / sub
            if d.is_dir():
                for p in d.rglob("*"):
                    if p.is_file() and not p.name.startswith("._"):
                        if p.suffix in (".swift", ".py", ".html", ".plist", ".sh", ".md", ".yml", ".json"):
                            scan_files.append(p)

        for path in scan_files:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            rel = str(path.relative_to(REPO_ROOT))
            if personal_user_re:
                self.assertIsNone(personal_user_re.search(text), f"Current developer username found in {rel}")
            self.assertIsNone(hardcoded_user_path_re.search(text), f"Hardcoded user home path found in {rel}")
            if not rel.startswith("Tests/"):
                self.assertIsNone(lan_ip_re.search(text), f"Private LAN IP found in {rel}")


if __name__ == "__main__":
    unittest.main()
