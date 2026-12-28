#!/usr/bin/env python3
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestOnDeviceTranslation(unittest.TestCase):
    def test_swift_helpers_and_privacy_gates(self):
        harness = r'''
import Foundation

@main
struct TranslatorTestMain {
    static func main() {
        // 1. Prefix splitting preserves workspace prefix
        let (p1, b1) = ReasoningTranslator.splitPrefix("ai-archive ▸ Checking lock ordering across modules")
        precondition(p1 == "ai-archive ▸ ", "unexpected prefix: \(p1)")
        precondition(b1 == "Checking lock ordering across modules", "unexpected body: \(b1)")

        let (p2, b2) = ReasoningTranslator.splitPrefix("Timing check reveals a 1.56-second deficit")
        precondition(p2 == "", "expected empty prefix")
        precondition(b2 == "Timing check reveals a 1.56-second deficit")

        // 2. Language detection translates multi-word English phrases, skips Korean & bare slugs
        precondition(ReasoningTranslator.needsKoreanTranslation("Timing check reveals a 1.56-second deficit in the video track"))
        precondition(ReasoningTranslator.needsKoreanTranslation("Upload and schedule all"))
        precondition(ReasoningTranslator.needsKoreanTranslation("Clean up tunnel and"))
        precondition(!ReasoningTranslator.needsKoreanTranslation("agent-ticker"))
        precondition(!ReasoningTranslator.needsKoreanTranslation("corpus-memory-layer"))
        precondition(!ReasoningTranslator.needsKoreanTranslation("강의 원고 2건과 검산 프로그램을 작성했습니다"))
        precondition(!ReasoningTranslator.needsKoreanTranslation("AuthMiddleware 락 순서를 교차 검증하고 있습니다"))
        precondition(!ReasoningTranslator.needsKoreanTranslation("Run test"))

        // 2b. Item eligibility covers both live reasoning and agent DONE/IDLE headlines, but excludes quota/system
        precondition(ReasoningTranslator.isTranslatableItem(["source": "antigravity", "reasoning": false]))
        precondition(ReasoningTranslator.isTranslatableItem(["source": "claude", "reasoning": false]))
        precondition(ReasoningTranslator.isTranslatableItem(["source": "codex", "reasoning": false]))
        precondition(ReasoningTranslator.isTranslatableItem(["source": "custom", "reasoning": true]))
        precondition(!ReasoningTranslator.isTranslatableItem(["source": "quota", "reasoning": false]))
        precondition(!ReasoningTranslator.isTranslatableItem(["source": "system", "reasoning": false]))

        // 3. Ellipsis normalization and restoration
        let (clean1, hadEll1) = ReasoningTranslator.normalizeForTranslation("Checking parser allocation hotspots…")
        precondition(clean1 == "Checking parser allocation hotspots" && hadEll1)
        precondition(ReasoningTranslator.restoreEllipsis("파서 할당 병목 확인 중", hadEllipsis: true) == "파서 할당 병목 확인 중…")
        precondition(ReasoningTranslator.restoreEllipsis("파서 할당 병목 확인 완료.", hadEllipsis: true) == "파서 할당 병목 확인 완료.")

        // 4. Blind Mode & English target language bypass translation completely
        let tr = ReasoningTranslator()
        let sample = #"{"items":[{"id":"agy-1","reasoning":true,"title":"Checking concurrent feed locking across monitors"}]}"#
        precondition(tr.applyTranslations(toFeedJSON: sample, enabled: true, blindMode: true, targetLang: "ko") == sample)
        precondition(tr.applyTranslations(toFeedJSON: sample, enabled: true, blindMode: false, targetLang: "en") == sample)
        precondition(tr.applyTranslations(toFeedJSON: sample, enabled: false, blindMode: false, targetLang: "ko") == sample)
        print("TRANSLATOR_UNIT_OK")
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
                "-Xlinker", "-weak_framework", "-Xlinker", "SwiftUI",
                "-Xlinker", "-weak_framework", "-Xlinker", "Translation",
                str(REPO_ROOT / "Sources/ReasoningTranslator.swift"),
                str(driver),
                "-o", str(binary),
            ]
            cproc = subprocess.run(compile_cmd, capture_output=True, text=True)
            self.assertEqual(cproc.returncode, 0, cproc.stderr)
            rproc = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(rproc.returncode, 0, rproc.stderr)
            self.assertIn("TRANSLATOR_UNIT_OK", rproc.stdout)

    def test_weak_link_and_macos15_ci_compatibility_guards(self):
        build_sh = (REPO_ROOT / "build.sh").read_text(encoding="utf-8")
        ci_yml = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        translator_swift = (REPO_ROOT / "Sources/ReasoningTranslator.swift").read_text(encoding="utf-8")

        self.assertIn("-Xlinker -weak_framework -Xlinker Translation", build_sh)
        self.assertIn("-Xlinker -weak_framework -Xlinker SwiftUI", build_sh)
        self.assertIn("-Xlinker -weak_framework -Xlinker Translation", ci_yml)
        self.assertIn("-Xlinker -weak_framework -Xlinker SwiftUI", ci_yml)
        self.assertIn("#if canImport(Translation)", translator_swift)
        self.assertIn("@available(macOS 15.0, *)", translator_swift)
        self.assertIn("lastAutoRecheckAt", translator_swift)
        self.assertIn("batchWatchdog", translator_swift)
        # Ensure we only use macOS 15 standard APIs so macos-15 GitHub Actions CI compiles cleanly
        self.assertNotIn("installedSource:", translator_swift)


if __name__ == "__main__":
    unittest.main()
