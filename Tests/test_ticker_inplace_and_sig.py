#!/usr/bin/env python3
import json
from pathlib import Path
import sys
import unittest

TEST_DIR = Path(__file__).resolve().parent
REPO_ROOT = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))
from test_ticker_wrap import run_javascript


class TestTickerInPlaceAndSignature(unittest.TestCase):
    def _run_ticker_scenario(self, scenario_js: str) -> dict:
        html = (REPO_ROOT / "Resources/ticker.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = r"""
            const posted = [];
            const window = {
                webkit: {
                    messageHandlers: {
                        tickerAction: { postMessage(p) { posted.push(p); } }
                    }
                }
            };

            function makeNode(tag, cls) {
                const attrs = {};
                const classes = new Set((cls || '').split(/\s+/).filter(Boolean));
                const node = {
                    tagName: (tag || 'SPAN').toUpperCase(),
                    parentNode: null,
                    children: [],
                    style: {},
                    textContent: '',
                    _listeners: {},
                    get className() { return Array.from(classes).join(' '); },
                    set className(v) {
                        classes.clear();
                        String(v || '').split(/\s+/).filter(Boolean).forEach(c => classes.add(c));
                    },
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
                    setAttribute(k, v) { attrs[k] = String(v); },
                    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
                    get firstChild() { return this.children[0] || null; },
                    appendChild(child) {
                        child.parentNode = this;
                        this.children.push(child);
                        return child;
                    },
                    insertBefore(child, ref) {
                        child.parentNode = this;
                        const idx = this.children.indexOf(ref);
                        if (idx >= 0) this.children.splice(idx, 0, child);
                        else this.children.unshift(child);
                        return child;
                    },
                    remove() {
                        if (!this.parentNode) return;
                        const i = this.parentNode.children.indexOf(this);
                        if (i >= 0) this.parentNode.children.splice(i, 1);
                        this.parentNode = null;
                    },
                    querySelector(sel) {
                        const clsName = sel.startsWith('.') ? sel.slice(1) : sel;
                        for (const ch of this.children) {
                            if (ch.classList.contains(clsName)) return ch;
                            const nested = ch.querySelector(sel);
                            if (nested) return nested;
                        }
                        return null;
                    },
                    querySelectorAll(sel) {
                        const out = [];
                        const clsName = sel.startsWith('.') ? sel.slice(1) : sel;
                        for (const ch of this.children) {
                            if (ch.classList.contains(clsName)) out.push(ch);
                            out.push(...ch.querySelectorAll(sel));
                        }
                        return out;
                    },
                    closest(sel) {
                        const clsName = sel.startsWith('.') ? sel.slice(1) : sel;
                        let cur = this;
                        while (cur) {
                            if (cur.classList && cur.classList.contains(clsName)) return cur;
                            cur = cur.parentNode;
                        }
                        return null;
                    },
                    addEventListener(ev, fn) {
                        (this._listeners[ev] = this._listeners[ev] || []).push(fn);
                    },
                    dispatch(ev, payload) {
                        (this._listeners[ev] || []).forEach(fn => fn(payload));
                    },
                    getBoundingClientRect() { return { width: 1600 }; }
                };
                // Parse rendered ticker-item markup into real child nodes when innerHTML is set on set-1 / set-2
                Object.defineProperty(node, 'innerHTML', {
                    get() { return this._html || ''; },
                    set(html) {
                        this._html = String(html || '');
                        this.children = [];
                        const parts = this._html.split('<span class="ticker-item ');
                        for (let i = 1; i < parts.length; i++) {
                            const chunk = parts[i].split('<span class="item-sep')[0];
                            const hdr = /^([^"]*)" data-idx="(\d+)" data-id="([^"]*)">([\s\S]*)$/.exec(chunk);
                            if (!hdr) continue;
                            const itemEl = makeNode('span', 'ticker-item ' + hdr[1]);
                            itemEl.setAttribute('data-idx', hdr[2]);
                            itemEl.setAttribute('data-id', hdr[3]);
                            const inner = hdr[4];
                            const subRe = /<span class="([^"]*)">([^<]*)<\/span>/g;
                            let sm;
                            while ((sm = subRe.exec(inner)) !== null) {
                                const sub = makeNode('span', sm[1]);
                                sub.textContent = sm[2];
                                itemEl.appendChild(sub);
                            }
                            this.appendChild(itemEl);
                        }
                    }
                });
                return node;
            }

            const elements = new Map();
            const document = {
                createElement(tag) { return makeNode(tag, ''); },
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) {
                        const n = makeNode('div', '');
                        n.id = id;
                        elements.set(id, n);
                    }
                    return elements.get(id);
                }
            };
            const setInterval = () => {};
            const requestAnimationFrame = () => {};
        """
        return json.loads(run_javascript(fixture + script + scenario_js))

    def test_inplace_update_creates_and_removes_meta_node(self):
        scenario = """
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'item-1', tag: 'NEWS', state: 'INFO', tone: 'amber',
                    title: 'Deploy started', meta: '', blindTitle: 'Job started', blindMeta: ''
                }]
            });
            const s1 = document.getElementById('set-1');
            const initialMeta = s1.querySelector('.item-meta');

            // Update same ID with a new non-empty meta
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'item-1', tag: 'NEWS', state: 'INFO', tone: 'amber',
                    title: 'Deploy started', meta: '2m', blindTitle: 'Job started', blindMeta: ''
                }]
            });
            const addedMeta = s1.querySelector('.item-meta');
            const addedMetaText = addedMeta ? addedMeta.textContent : null;

            // Clear meta again
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'item-1', tag: 'NEWS', state: 'INFO', tone: 'amber',
                    title: 'Deploy started', meta: '', blindTitle: 'Job started', blindMeta: ''
                }]
            });
            const removedMeta = s1.querySelector('.item-meta');
            JSON.stringify({
                initialHasMeta: initialMeta !== null,
                addedMetaText,
                removedHasMeta: removedMeta !== null
            });
        """
        res = self._run_ticker_scenario(scenario)
        self.assertFalse(res["initialHasMeta"])
        self.assertEqual(res["addedMetaText"], "[2m]")
        self.assertFalse(res["removedHasMeta"])

    def test_signature_updates_blind_fields_and_action_on_same_id(self):
        scenario = """
            window.AgentTicker.applyConfig({ blindMode: true });
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'custom-1', tag: 'PUSH', state: 'INFO', tone: 'green',
                    title: 'Release v1', meta: '1m',
                    blindTitle: 'Task A', blindMeta: 'OLD',
                    action: { type: 'url', target: 'https://example.com/1' }
                }]
            });
            // Change ONLY blindTitle, blindMeta, and action on the exact same ID
            window.AgentTicker.updateFeed({
                items: [{
                    id: 'custom-1', tag: 'PUSH', state: 'INFO', tone: 'green',
                    title: 'Release v1', meta: '1m',
                    blindTitle: 'Task B', blindMeta: 'NEW',
                    action: { type: 'url', target: 'https://example.com/2' }
                }]
            });
            const s1 = document.getElementById('set-1');
            const itemEl = s1.querySelector('.ticker-item');
            const titleText = itemEl.querySelector('.item-title').textContent;
            const metaText = itemEl.querySelector('.item-meta').textContent;

            // Simulate clicking the updated item to verify action was updated
            document.getElementById('viewport').dispatch('click', { target: itemEl });
            JSON.stringify({ titleText, metaText, posted });
        """
        res = self._run_ticker_scenario(scenario)
        self.assertEqual(res["titleText"], "Task B")
        self.assertEqual(res["metaText"], "[NEW]")
        actions = [p for p in res["posted"] if p.get("cmd") == "openAction"]
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"]["target"], "https://example.com/2")


if __name__ == "__main__":
    unittest.main()
