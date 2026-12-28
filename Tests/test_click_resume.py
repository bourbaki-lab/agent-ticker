#!/usr/bin/env python3
import json
from pathlib import Path
import sys
import unittest

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))
from test_ticker_wrap import run_javascript


class TestClickResume(unittest.TestCase):
    def test_clicking_item_immediately_resumes_scroll_and_clears_pause(self):
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const winHandlers = {};
            const window = {
                addEventListener(type, fn) { (winHandlers[type] ||= []).push(fn); }
            };
            const docHandlers = {};
            const elements = new Map();
            function makeEl(id) {
                const classes = new Set();
                const handlers = {};
                return {
                    id,
                    style: {},
                    classList: {
                        add(c) { classes.add(c); },
                        remove(c) { classes.delete(c); },
                        toggle(c, force) {
                            if (force === undefined) {
                                if (classes.has(c)) classes.delete(c); else classes.add(c);
                            } else if (force) {
                                classes.add(c);
                            } else {
                                classes.delete(c);
                            }
                        },
                        contains(c) { return classes.has(c); }
                    },
                    addEventListener(type, fn) { (handlers[type] ||= []).push(fn); },
                    dispatch(type, evt) { (handlers[type] || []).forEach(fn => fn(evt || {})); },
                    getBoundingClientRect: () => ({width: id === 'viewport' ? 100 : 340}),
                    querySelectorAll: () => []
                };
            }
            const document = {
                hidden: false,
                addEventListener(type, fn) { (docHandlers[type] ||= []).push(fn); },
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, makeEl(id));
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
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'codex-1',
                    title: 'Demo',
                    action: {type: 'session', provider: 'codex', sessionId: '11111111-2222-3333-4444-555555555555'}
                }]
            });
            for (let i = 0; i < 6; i++) frame();
            const vp = document.getElementById('viewport');
            const sh = document.getElementById('shell');
            const trackEl = document.getElementById('track');

            // Hover brakes to pause
            vp.dispatch('mouseenter');
            for (let i = 0; i < 20; i++) frame();
            const pausedWhileHover = sh.classList.contains('hovering');
            const transformWhenPaused = trackEl.style.transform;

            // Click an item: must IMMEDIATELY unpause and advance even without mouseleave
            vp.dispatch('click', {
                target: {
                    closest: () => ({ getAttribute: () => '0' })
                }
            });
            const hoveringRightAfterClick = sh.classList.contains('hovering');
            for (let i = 0; i < 10; i++) frame();
            const transformAfterClick = trackEl.style.transform;

            // Stray mouseenter before leaving stays suppressed so slide never re-freezes
            vp.dispatch('mouseenter');
            const hoveringWhileSuppressed = sh.classList.contains('hovering');

            // Exiting re-arms hover pause for next deliberate hover
            vp.dispatch('mouseleave');
            vp.dispatch('mouseenter');
            const hoveringAfterReenter = sh.classList.contains('hovering');

            // Native AppKit blur / setHover(false) clears hover reliably
            window.AgentTicker.setHover(false);
            const hoveringAfterNativeExit = sh.classList.contains('hovering');

            JSON.stringify({
                pausedWhileHover,
                hoveringRightAfterClick,
                movedAfterClick: transformAfterClick !== transformWhenPaused,
                hoveringWhileSuppressed,
                hoveringAfterReenter,
                hoveringAfterNativeExit
            });
        """
        res = json.loads(run_javascript(fixture + script + scenario))
        self.assertTrue(res["pausedWhileHover"])
        self.assertFalse(res["hoveringRightAfterClick"])
        self.assertTrue(res["movedAfterClick"])
        self.assertFalse(res["hoveringWhileSuppressed"])
        self.assertTrue(res["hoveringAfterReenter"])
        self.assertFalse(res["hoveringAfterNativeExit"])

    def test_swift_ticker_panel_has_native_mouse_exit_and_resume_guards(self):
        tp = (REPO_ROOT / "Sources/TickerPanel.swift").read_text(encoding="utf-8")
        self.assertIn("NSTrackingArea", tp)
        self.assertIn(".activeAlways", tp)
        self.assertIn("mouseExited", tp)
        self.assertIn("didActivateApplicationNotification", tp)
        self.assertIn("resumeAfterClick()", tp)


if __name__ == "__main__":
    unittest.main()
