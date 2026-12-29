#!/usr/bin/env python3
import http.client
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "Resources"))
import collector


class TestDaemonAndStabilityFixes(unittest.TestCase):
    def test_parse_feed_query_handles_sources_lang_and_compact(self):
        sources, lang, reasoning = collector._parse_feed_query(
            "/api/feed?sources=system,custom,invalid&lang=ko&compact=1",
            default_lang="en",
            default_reasoning=True,
        )
        self.assertEqual(sources, ["system", "custom"])
        self.assertEqual(lang, "ko")
        self.assertFalse(reasoning)

        sources2, lang2, reasoning2 = collector._parse_feed_query(
            "/api/feed",
            default_lang="en",
            default_reasoning=True,
        )
        self.assertIsNone(sources2)
        self.assertEqual(lang2, "en")
        self.assertTrue(reasoning2)

    def test_non_blocking_quota_returns_cached_immediately_without_stalling(self):
        now = time.time()
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            state = Path(td)
            cache_path = state / "quota-cache.json"
            # Expired cache entry (older than AGY_QUOTA_TTL)
            cache_path.write_text(json.dumps({
                "antigravity": {"ts": now - 9999, "label": "AGY", "text": "88%/95%", "minPct": 88}
            }), encoding="utf-8")

            triggered = []

            def fake_trigger(ts):
                triggered.append(ts)
                return True

            with patch.multiple(
                collector,
                HOME=state,
                STATE_DIR=state,
                QUOTA_CACHE_PATH=cache_path,
                CLAUDE_PASSIVE_QUOTA_PATH=state / "claude-quota.json",
            ), patch.object(collector, "_trigger_async_quota_refresh", side_effect=fake_trigger), \
               patch.object(collector, "_read_agy_quota", side_effect=AssertionError("must not block inline")), \
               patch.object(collector, "_read_claude_quota", side_effect=AssertionError("must not block inline")):
                t0 = time.monotonic()
                items = collector.collect_quota(now, lang="en", non_blocking=True)
                elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 0.5)
            self.assertEqual(len(triggered), 1)
            self.assertEqual(len(items), 1)
            self.assertIn("AGY 88%/95%", items[0]["title"])

    def test_live_http_api_feed_query_and_security_headers(self):
        with tempfile.TemporaryDirectory(dir=TEST_DIR) as td:
            state = Path(td) / ".agent-ticker"
            state.mkdir(parents=True)
            custom_path = state / "custom.json"
            custom_path.write_text(json.dumps([{
                "id": "c-1",
                "tag": "PUSH",
                "title": "Daemon query works",
                "meta": "now",
                "tone": "green",
                "expiresAt": time.time() + 3600,
            }]), encoding="utf-8")

            # Launch collector.py --serve on a free ephemeral port
            import socket
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]

            env = os.environ.copy()
            env["HOME"] = td
            proc = subprocess.Popen(
                [sys.executable, str(REPO_ROOT / "Resources/collector.py"), "--serve", str(port), "--lang", "en"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                # Wait up to 3s for /health
                ready = False
                for _ in range(30):
                    try:
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.0)
                        conn.request("GET", "/health")
                        resp = conn.getresponse()
                        if resp.status == 200:
                            ready = True
                            conn.close()
                            break
                        conn.close()
                    except OSError:
                        time.sleep(0.1)
                self.assertTrue(ready, "collector --serve did not become ready")

                # 1. Filtered /api/feed?sources=custom&lang=ko&compact=1
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
                conn.request("GET", "/api/feed?sources=custom&lang=ko&compact=1")
                resp = conn.getresponse()
                body = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(len(body["items"]), 1)
                self.assertEqual(body["items"][0]["id"], "c-1")

                # 2. Cross-origin request rejected with 403
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
                conn.request("GET", "/api/feed", headers={"Origin": "https://evil.example"})
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 403)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def test_swift_dock_geometry_and_config_private_permissions(self):
        harness = r'''
import AppKit
import Foundation

@main
struct StabilityTestMain {
    static func main() {
        // 1. Left-docked screen: bottomAboveDock and topBelowMenuBar must respect visibleFrame.minX / width
        var cfg = TickerConfig()
        cfg.inset = false
        cfg.theme = .slimAmber
        cfg.heightPreset = .standard

        let full = NSRect(x: 0, y: 0, width: 1920, height: 1080)
        let leftDockVisible = NSRect(x: 72, y: 0, width: 1848, height: 1055)
        cfg.position = .bottomAboveDock
        let rLeftBottom = TickerWindowController.computeFrame(for: cfg, frame: full, visibleFrame: leftDockVisible)
        precondition(rLeftBottom.minX == 72 && rLeftBottom.width == 1848 && rLeftBottom.minY == 0, "left dock bottomAboveDock failed: \(rLeftBottom)")

        cfg.position = .topBelowMenuBar
        let rLeftTop = TickerWindowController.computeFrame(for: cfg, frame: full, visibleFrame: leftDockVisible)
        precondition(rLeftTop.minX == 72 && rLeftTop.width == 1848 && rLeftTop.maxY == 1055, "left dock topBelowMenuBar failed: \(rLeftTop)")

        cfg.position = .bottomEdge
        let rFullEdge = TickerWindowController.computeFrame(for: cfg, frame: full, visibleFrame: leftDockVisible)
        precondition(rFullEdge.minX == 0 && rFullEdge.width == 1920 && rFullEdge.minY == 0, "bottomEdge should span full screen width: \(rFullEdge)")

        // Right-docked screen
        let rightDockVisible = NSRect(x: 0, y: 0, width: 1840, height: 1055)
        cfg.position = .bottomAboveDock
        let rRight = TickerWindowController.computeFrame(for: cfg, frame: full, visibleFrame: rightDockVisible)
        precondition(rRight.minX == 0 && rRight.width == 1840, "right dock failed: \(rRight)")

        // 2. Config.save(to:) must enforce 0o600 permissions on config.json and 0o700 on parent dir
        let outPath = CommandLine.arguments[1]
        let url = URL(fileURLWithPath: outPath)
        cfg.save(to: url)
        let attrs = try! FileManager.default.attributesOfItem(atPath: url.path)
        let perms = (attrs[.posixPermissions] as! NSNumber).intValue & 0o777
        precondition(perms == 0o600, "expected 0o600 on config.json, got \(String(perms, radix: 8))")

        let dirAttrs = try! FileManager.default.attributesOfItem(atPath: url.deletingLastPathComponent().path)
        let dirPerms = (dirAttrs[.posixPermissions] as! NSNumber).intValue & 0o777
        precondition(dirPerms == 0o700, "expected 0o700 on config dir, got \(String(dirPerms, radix: 8))")

        // 3. FeedFetchOptions immutable snapshot API exists and compiles cleanly
        let bridge = FeedBridge()
        bridge.updateOptions(FeedFetchOptions(sources: ["system"], lang: "en", reasoning: true))
        bridge.stop()

        print("STABILITY_SWIFT_OK")
    }
}
'''
        with tempfile.TemporaryDirectory() as td:
            driver = Path(td) / "driver.swift"
            binary = Path(td) / "driver"
            cfg_out = Path(td) / "private-dir" / "config.json"
            driver.write_text(harness, encoding="utf-8")
            arch = os.uname().machine
            compile_cmd = [
                "xcrun", "swiftc", "-swift-version", "5", "-O", "-warnings-as-errors",
                "-parse-as-library",
                "-target", f"{arch}-apple-macosx13.0",
                "-framework", "AppKit",
                "-framework", "WebKit",
                str(REPO_ROOT / "Sources/Config.swift"),
                str(REPO_ROOT / "Sources/TickerPanel.swift"),
                str(REPO_ROOT / "Sources/FeedBridge.swift"),
                str(driver),
                "-o", str(binary),
            ]
            cproc = subprocess.run(compile_cmd, capture_output=True, text=True)
            self.assertEqual(cproc.returncode, 0, cproc.stderr)
            rproc = subprocess.run([str(binary), str(cfg_out)], capture_output=True, text=True, timeout=10)
            self.assertEqual(rproc.returncode, 0, rproc.stderr)
            self.assertIn("STABILITY_SWIFT_OK", rproc.stdout)
            mode = stat.S_IMODE(cfg_out.stat().st_mode)
            self.assertEqual(mode, 0o600)

    def test_structural_guards_for_menu_delegate_cli_fallback_and_socket_timeout(self):
        ad = (REPO_ROOT / "Sources/AppDelegate.swift").read_text(encoding="utf-8")
        fb = (REPO_ROOT / "Sources/FeedBridge.swift").read_text(encoding="utf-8")
        col = (REPO_ROOT / "Resources/collector.py").read_text(encoding="utf-8")
        build_sh = (REPO_ROOT / "build.sh").read_text(encoding="utf-8")
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn("NSMenuDelegate", ad)
        self.assertIn("func menuWillOpen(_ menu: NSMenu)", ad)
        self.assertNotIn("rebuildMenu()", ad)
        self.assertIn("FeedFetchOptions", fb)
        self.assertIn("/api/feed", fb)
        self.assertIn("self.connection.settimeout(5.0)", col)
        self.assertIn("/Applications/AgentTicker.app", build_sh)
        self.assertIn("-Xlinker -weak_framework -Xlinker Translation", readme)
        self.assertIn("-framework ApplicationServices", readme)


if __name__ == "__main__":
    unittest.main()
