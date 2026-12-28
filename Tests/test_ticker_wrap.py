import ctypes as C
import json
from pathlib import Path
import unittest


def run_javascript(script):
    """Evaluate the ticker in the macOS system JavaScript engine, in process."""
    js = C.CDLL("/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore")
    ptr = C.c_void_p

    def bind(name, result, *args):
        fn = getattr(js, name)
        fn.argtypes = args
        fn.restype = result
        return fn

    create = bind("JSGlobalContextCreate", ptr, ptr)
    release = bind("JSGlobalContextRelease", None, ptr)
    string = bind("JSStringCreateWithUTF8CString", ptr, C.c_char_p)
    drop = bind("JSStringRelease", None, ptr)
    evaluate = bind("JSEvaluateScript", ptr, ptr, ptr, ptr, ptr, C.c_int, C.POINTER(ptr))
    stringify = bind("JSValueToStringCopy", ptr, ptr, ptr, C.POINTER(ptr))
    capacity = bind("JSStringGetMaximumUTF8CStringSize", C.c_size_t, ptr)
    copy = bind("JSStringGetUTF8CString", C.c_size_t, ptr, ptr, C.c_size_t)

    ctx = create(None)
    source = string(script.encode())
    try:
        error = ptr()
        value = evaluate(ctx, source, None, None, 1, C.byref(error))
        result = stringify(ctx, error.value or value, None)
        try:
            buf = C.create_string_buffer(capacity(result))
            copy(result, buf, len(buf))
            message = buf.value.decode()
        finally:
            drop(result)
        if error.value:
            raise RuntimeError(message)
        return message
    finally:
        drop(source)
        release(ctx)


class TestTickerWrap(unittest.TestCase):
    def test_latest_feed_remains_visible_across_wrap(self):
        html = (Path(__file__).resolve().parents[1] / "Resources/ticker.html").read_text()
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        fixture = """
            const window = {};
            const elements = new Map();
            const document = {
                addEventListener() {},
                getElementById(id) {
                    if (!elements.has(id)) elements.set(id, {
                        style: {}, classList: {toggle() {}}, addEventListener() {},
                        getBoundingClientRect: () => ({width: id === 'viewport' ? 100 : 340}),
                        querySelectorAll: () => []
                    });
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
            function feed(id) { window.AgentTicker.updateFeed({items: [{id, title: id}]}); }
            function visible() {
                return document.getElementById('set-1').innerHTML.match(/data-id="([^"]+)"/)[1];
            }
            feed('A');
            // At 68 px/s, one second puts the ticker past 40 px in its 340 px strip.
            for (let i = 0; i < 21; i++) frame();
            feed('B');
            feed('A');
            const before = visible();
            // Advance another 4.5 seconds, crossing the first wrap exactly once.
            for (let i = 0; i < 90; i++) frame();
            const after = visible();
            feed('A');
            JSON.stringify([before, after, visible()]);
        """
        observed = json.loads(run_javascript(fixture + script + scenario))
        self.assertEqual(observed, ["A", "A", "A"], "before wrap, after wrap, after repeated A")
