#!/usr/bin/env python3
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Resources"))
import collector


class TestCollectorCore(unittest.TestCase):
    def test_privacy_redaction(self):
        cases = [
            ("API key sk-proj-1234567890abcdefghij leak test", "sk-proj"),
            ("Token ghp_abcdef1234567890ABCDEF123456 check", "ghp_"),
            ("Path /Users/alice/secret/env.json read", "/Users/"),
            ("Email user@example.com send", "@example.com"),
            ("Link https://secret.internal/api?token=abc check", "https://"),
            ("Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.sig test", "eyJhbG"),
            ("<USER_REQUEST>actual task headline</USER_REQUEST>", "<USER_REQUEST>"),
            ("-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n-----END RSA PRIVATE KEY-----", "BEGIN RSA"),
            ("Path /Users/alice/Library/Application Support/SecretApp/vault.db open", "SecretApp"),
        ]
        for raw, forbidden in cases:
            out = collector.redact_and_compress(raw, 28)
            self.assertNotIn(forbidden, out, f"Leaked {forbidden!r} in {out!r}")
            self.assertLessEqual(len(out), 28, f"Too long ({len(out)}): {out!r}")

    def test_headline_compression(self):
        long_kr = "증권거래소 가면 뉴스자막처럼 아래에 계속 슬라이드로 흐르는 한줄짜리 전광판을 개인 맥 모니터에서 구현하고 싶습니다"
        out = collector.redact_and_compress(long_kr, 28)
        self.assertGreaterEqual(len(out), 8)
        self.assertLessEqual(len(out), 28)

    def test_live_collection_schema(self):
        t0 = time.perf_counter()
        snap = collector.collect_all(lang="en")
        dt_ms = (time.perf_counter() - t0) * 1000
        self.assertIsInstance(snap, dict)
        self.assertIn("items", snap)
        self.assertGreaterEqual(len(snap["items"]), 1)
        for it in snap["items"]:
            for key in ("id", "tag", "state", "tone", "icon", "title", "meta", "blindTitle", "blindMeta"):
                self.assertIn(key, it)
            self.assertNotIn("/Users/", it["title"])
            max_len = 120 if it.get("reasoning") else 64
            self.assertLessEqual(len(it["title"]), max_len)
            self.assertTrue(it["title"] and it["blindTitle"])
        self.assertLess(dt_ms, 5000.0)


if __name__ == "__main__":
    unittest.main()
