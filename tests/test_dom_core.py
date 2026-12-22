"""DOM core (eyes/hands) tests: fake-DOM scenarios + real headless Chrome.

The fake executor speaks the same marker protocol as the real JS, so the
Python loop (find -> act -> verify -> recover) is exercised end-to-end.
The Chrome test runs the actual SNAPSHOT_JS/_act_js in a real browser
engine when one is available, and skips cleanly when it is not.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from actions.dom_core import (  # noqa: E402
    DomCore, SNAPSHOT_JS, _act_js, find_best, result_text, score_element,
)


def _el(ref, role, label, **kw):
    d = {"ref": ref, "tag": kw.pop("tag", "button"), "role": role,
         "label": label, "text": kw.pop("text", label),
         "placeholder": kw.pop("placeholder", ""), "value": kw.pop("value", ""),
         "href": kw.pop("href", ""), "type": "", "name": "",
         "bounds": {"x": 10, "y": kw.pop("y", 100), "w": kw.pop("w", 200),
                    "h": 40, "cx": 110, "cy": 120},
         "visible": True, "enabled": True, "checked": "", "expanded": "",
         "in_viewport": True, "focused": kw.pop("focused", False)}
    d.update(kw)
    return d


class FakePage:
    """Simulates the JS side: snapshot + act-by-ref with real state."""

    def __init__(self, elements, url="https://chatgpt.com/", title="ChatGPT"):
        self.elements = elements
        self.url = url
        self.title = title
        self.text = ""
        self.clicks = []
        self.stale_once = False
        self.appear_after = 0  # snapshots before elements become visible
        self.snapshots = 0
        self.on_click = {}     # label -> fn(page)

    def executor(self, js):
        if "__JARVIS_DOM_SNAPSHOT__" in js:
            self.snapshots += 1
            els = [] if self.snapshots <= self.appear_after else self.elements
            for i, e in enumerate(els):
                e["ref"] = i
            return json.dumps({
                "url": self.url, "title": self.title, "ready": "complete",
                "scrollPct": 0, "elements": els, "text_sample": self.text})
        if "__JARVIS_DOM_ACT__" in js:
            m = re.search(r"const P = (\{.*?\});", js, re.S)
            p = json.loads(m.group(1))
            if self.stale_once:
                self.stale_once = False
                return json.dumps({"ok": False, "error": "stale_ref"})
            el = self.elements[p["ref"]]
            rect = {"cx": 110, "cy": 120, "sx": 0, "sy": 0, "iw": 1440,
                    "ih": 900, "ow": 1440, "oh": 980}
            if p["action"] in ("click", "focus_enter"):
                self.clicks.append(el["label"])
                fn = self.on_click.get(el["label"])
                if fn:
                    fn(self)
                return json.dumps({"ok": True, "label": el["label"],
                                   "rect": rect, "url": self.url})
            if p["action"] in ("type", "type_append"):
                el["value"] = (p["text"] if p["action"] == "type"
                               else el["value"] + p["text"])
                return json.dumps({"ok": True, "label": el["label"],
                                   "rect": rect, "value": el["value"],
                                   "url": self.url})
            if p["action"] == "select":
                el["value"] = p["text"]
                return json.dumps({"ok": True, "label": el["label"],
                                   "rect": rect, "value": p["text"],
                                   "url": self.url})
        raise AssertionError(f"unexpected JS: {js[:80]}")


def _chat_page():
    els = [
        _el(0, "button", "New chat"),
        _el(1, "textbox", "Ask ChatGPT", tag="div",
            placeholder="Ask ChatGPT", y=760, w=700),
        _el(2, "button", "Send prompt"),
    ]
    page = FakePage(els)

    def _send(pg):
        # Enter in composer / send button posts the message.
        pg.text += " " + els[1]["value"]
        els[1]["value"] = ""
    page.on_click["Send prompt"] = _send
    page.on_click["Ask ChatGPT"] = _send  # focus_enter on composer
    return page


def test_click_verified_by_state_change():
    page = _chat_page()
    page.on_click["New chat"] = lambda pg: setattr(pg, "url",
                                                   "https://chatgpt.com/new")
    core = DomCore(page.executor, sleep=lambda s: None)
    res = core.click("New chat")
    assert res["ok"] and res["verified"], res
    assert result_text(res).startswith("Clicked")


def test_click_no_change_is_honest_failure_not_false_done():
    page = _chat_page()  # Send with empty composer changes nothing
    core = DomCore(page.executor, sleep=lambda s: None)
    res = core.click("Send prompt")
    assert not res["ok"] and not res["verified"], res
    assert result_text(res).startswith("FAILED")


def test_click_recovers_from_stale_ref():
    page = _chat_page()
    page.stale_once = True
    page.on_click["New chat"] = lambda pg: setattr(pg, "title", "New")
    core = DomCore(page.executor, sleep=lambda s: None)
    res = core.click("New chat")
    assert res["ok"], res


def test_click_waits_for_element_to_render():
    page = _chat_page()
    page.appear_after = 2
    page.on_click["New chat"] = lambda pg: setattr(pg, "title", "New")
    core = DomCore(page.executor, sleep=lambda s: None)
    assert core.click("New chat")["ok"]


def test_type_into_composer_verified_and_sent():
    page = _chat_page()
    core = DomCore(page.executor, sleep=lambda s: None)
    res = core.type_text("hello", query="Ask ChatGPT", submit=True)
    assert res["ok"] and res["verified"] and res["submitted"], res
    assert res["send_verified"], res
    assert "hello" in page.text
    assert result_text(res).startswith("Typed")


def test_type_second_message_same_field():
    page = _chat_page()
    core = DomCore(page.executor, sleep=lambda s: None)
    assert core.type_text("hello", query="Ask ChatGPT", submit=True)["ok"]
    res = core.type_text("I'm just exploring your capabilities",
                         query="Ask ChatGPT", submit=True)
    assert res["ok"] and res["send_verified"], res


def test_type_missing_field_fails_honestly():
    page = FakePage([_el(0, "button", "OK")], url="https://example.com")
    core = DomCore(page.executor, sleep=lambda s: None)
    res = core.type_text("hello", query="Ask ChatGPT")
    assert not res["ok"] and result_text(res).startswith("FAILED")


def test_main_composer_heuristic_no_query():
    els = [_el(0, "textbox", "Search", placeholder="Search", w=200, y=20),
           _el(1, "textbox", "Ask anything", placeholder="Ask anything",
               w=700, y=760)]
    best, score, _ = find_best(els, "", "type")
    assert best["label"] == "Ask anything", (best, score)


def test_scoring_exact_beats_substring_and_disabled_never():
    els = [_el(0, "button", "Send prompt now"),
           _el(1, "button", "Send"),
           _el(2, "button", "Send", enabled=False)]
    best, _, _ = find_best(els, "Send", "click")
    assert best["ref"] == 1
    assert score_element(els[2], "Send", "click") == 0.0


def test_select_option():
    els = [_el(0, "combobox", "Country", tag="select")]
    page = FakePage(els, url="https://example.com/form")
    core = DomCore(page.executor, sleep=lambda s: None)
    res = core.select("Country", "Bangladesh")
    assert res["ok"] and res["value"] == "Bangladesh"


def test_wait_for_condition_and_timeout():
    page = _chat_page()
    page.appear_after = 2
    core = DomCore(page.executor, sleep=lambda s: None)
    snap = core.wait_for(lambda s: len(s["elements"]) > 0, timeout_s=5)
    assert snap["elements"]
    page2 = FakePage([], url="https://example.com")
    core2 = DomCore(page2.executor, sleep=lambda s: None)
    try:
        core2.wait_for(lambda s: len(s["elements"]) > 0, timeout_s=0.2,
                       poll_s=0.05)
        raise AssertionError("should have timed out")
    except TimeoutError as e:
        assert "timed out" in str(e)


def test_worker_deterministic_recovery_routes_to_dom_core():
    from core.worker import TaskWorker, _args_key
    w = TaskWorker.__new__(TaskWorker)
    w._notify = lambda m: None
    step = {"id": 1, "tool": "browser_control", "verb": "type: hello"}
    args = {"action": "type", "text": "hello", "selector": "Ask ChatGPT"}
    out = w._deterministic_recovery(step, args, "Could not find",
                                    {_args_key("browser_control", args)})
    assert out["action"] == "dom_type" and out["selector"] == "Ask ChatGPT"
    step2 = {"id": 2, "tool": "browser_control", "verb": "click Save"}
    out2 = w._deterministic_recovery(
        step2, {"action": "click", "text": "Save"}, "not found", set())
    assert out2["action"] == "dom_click"
    # Never repeat an already-attempted recovery.
    assert w._deterministic_recovery(
        step2, {"action": "click", "text": "Save"}, "x",
        {_args_key("browser_control", out2)}) is None
    # Non-browser tools: no deterministic rewrite.
    assert w._deterministic_recovery(
        {"id": 3, "tool": "web_search", "verb": "s"}, {}, "x", set()) is None


def test_fast_plan_type_uses_dom_core():
    from core.fast_intent import fast_plan
    plan = fast_plan("Incognito khule ChatGPT te hello likhe send koro",
                     {"browser_control", "web_search"})
    actions = [s["args"].get("action") for s in plan]
    assert "dom_type" in actions, actions


def test_fast_plan_never_drops_tail_clause():
    from core.fast_intent import fast_plan
    plan = fast_plan("ChatGPT khule scroll koro",
                     {"browser_control", "web_search"})
    assert [s["args"].get("action") for s in plan] == ["go_to", "scroll"], plan
    plan2 = fast_plan("MrBeast search kore chalao",
                      {"browser_control", "web_search"})
    assert [s["args"].get("action") for s in plan2] == \
        ["search", "click_video"], plan2


def test_unknown_verifier_fails_and_browser_timeout_bounded():
    from core.worker import _verify, _default_timeout_s
    ok, why = _verify({"kind": "nonsense"}, "Clicked", "browser_control", {})
    assert not ok and "unknown verifier" in why
    assert _default_timeout_s("browser_control") == 90.0
    assert _default_timeout_s("browser_autopilot") == 600.0


def _find_chrome():
    for name in ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    cache = os.path.expanduser("~/.cache/ms-playwright")
    if os.path.isdir(cache):
        for root, _dirs, files in os.walk(cache):
            for f in files:
                if f in ("chrome-headless-shell", "chrome", "headless_shell"):
                    return os.path.join(root, f)
    return None


def test_real_chrome_dom_snapshot_click_type():
    chrome = _find_chrome()
    if not chrome:
        print("SKIP real-chrome test: no Chrome/Chromium found")
        return
    # Act JS with ref bound in-page (refs only exist after snapshot runs).
    act_type = _act_js(0, "type", "hello jarvis").replace(
        '"ref": 0', '"ref": window.__refs.composer')
    act_click = _act_js(0, "click").replace(
        '"ref": 0', '"ref": window.__refs.send')
    html = """<!doctype html><html><head><title>Fixture</title></head><body>
    <button id="new">New chat</button>
    <div id="composer" contenteditable="true" role="textbox"
         aria-placeholder="Ask ChatGPT" style="width:700px;height:60px"></div>
    <button id="send">Send prompt</button>
    <div id="log"></div>
    <script>
    document.getElementById('send').addEventListener('click', () => {
      const c = document.getElementById('composer');
      document.getElementById('log').textContent = 'SENT:' + c.innerText;
      c.innerText = '';
    });
    </script>
    <script>
    const snap = JSON.parse((__SNAPSHOT__));
    const composer = snap.elements.find(e => e.placeholder === 'Ask ChatGPT');
    const send = snap.elements.find(e => e.label === 'Send prompt');
    window.__refs = {composer: composer.ref, send: send.ref,
                     count: snap.elements.length};
    document.title = 'SNAP:' + snap.elements.length + ':' +
      snap.elements.map(e => e.role + '=' + e.label).join('|');
    const typed = JSON.parse((__ACT_TYPE__));
    const clicked = JSON.parse((__ACT_CLICK__));
    document.title += ' TYPED:' + typed.ok + ':' + typed.value +
      ' CLICKED:' + clicked.ok;
    </script></body></html>"""
    html = html.replace("__SNAPSHOT__", SNAPSHOT_JS)
    html = html.replace("__ACT_TYPE__", act_type)
    html = html.replace("__ACT_CLICK__", act_click)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "fixture.html")
        with open(path, "w") as f:
            f.write(html)
        out = subprocess.run(
            [chrome, "--headless", "--no-sandbox", "--disable-gpu",
             "--virtual-time-budget=3000", "--dump-dom", f"file://{path}"],
            capture_output=True, text=True, timeout=60)
    dom = out.stdout
    assert "SNAP:" in dom, dom[:500] + out.stderr[:300]
    assert "textbox=Ask ChatGPT" in dom, dom[:800]
    assert "button=Send prompt" in dom, dom[:800]
    assert "button=New chat" in dom, dom[:800]
    assert "TYPED:true:hello jarvis" in dom, dom[:1200]
    assert "CLICKED:true" in dom, dom[:1200]
    assert "SENT:hello jarvis" in dom, dom[:1200]


if __name__ == "__main__":
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"{len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
