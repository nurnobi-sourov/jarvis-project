"""Real headless-Chrome check: DOM-core JS on a ChatGPT-style page.

Builds a local page with a contenteditable composer + Send button, injects
the exact SNAPSHOT_JS / act JS from actions.dom_core, types and sends, and
asserts the message landed. Needs chrome-headless-shell (playwright cache)
or google-chrome; prints SKIP and exits 0 when no browser is present.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from actions.dom_core import SNAPSHOT_JS, _act_js, find_best


def find_chrome():
    for name in ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    cache = Path.home() / ".cache/ms-playwright"
    for p in sorted(cache.glob("**/chrome-headless-shell")):
        return str(p)
    return None


def main() -> int:
    chrome = find_chrome()
    if not chrome:
        print("SKIP: no headless chrome found")
        return 0
    page = """<!doctype html><html><head><title>Chat</title></head><body>
<div id="log"></div>
<div contenteditable="true" aria-label="Ask ChatGPT"
     style="width:500px;height:60px;border:1px solid #999"></div>
<button id="send" style="width:90px;height:36px">Send</button>
<script>
document.getElementById('send').onclick = () => {
  const box = document.querySelector('[contenteditable]');
  document.getElementById('log').textContent =
    'SENT:' + box.textContent.trim();
};
</script>
<script>
const snap = JSON.parse(SNAPSHOT_PLACEHOLDER);
const box = snap.elements.find(e => e.label.includes('Ask ChatGPT'));
const btn = snap.elements.find(e => e.label === 'Send');
let out = {elements: snap.elements.length, box: !!box, btn: !!btn};
if (box && btn) {
  out.type = JSON.parse(TYPE_PLACEHOLDER(box.ref));
  out.click = JSON.parse(CLICK_PLACEHOLDER(btn.ref));
}
out.log = document.getElementById('log').textContent;
document.body.innerHTML += '<pre id="result">' +
  JSON.stringify(out) + '</pre>';
</script></body></html>"""
    # Inline the real JS: snapshot returns JSON string; act needs ref known
    # only at runtime, so embed act-JS builders as functions of ref.
    def act_fn(action, text=""):
        js = _act_js(0, action, text)
        # replace the baked ref 0 with the runtime parameter
        js = js.replace('"ref": 0', '"ref": REF')
        return "((REF) => " + js + ")"
    page = page.replace("SNAPSHOT_PLACEHOLDER", SNAPSHOT_JS)
    page = page.replace("TYPE_PLACEHOLDER(box.ref)",
                        act_fn("type", "hello jarvis") + "(box.ref)")
    page = page.replace("CLICK_PLACEHOLDER(btn.ref)",
                        act_fn("click") + "(btn.ref)")
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "chat.html"
        f.write_text(page)
        r = subprocess.run(
            [chrome, "--headless", "--disable-gpu", "--no-sandbox",
             "--virtual-time-budget=5000", "--dump-dom", f.as_uri()],
            capture_output=True, text=True, timeout=60)
    dom = r.stdout
    start = dom.rfind('id="result">')
    if start < 0:
        print("FAIL: no result in dumped DOM")
        print(dom[:2000], r.stderr[:1000])
        return 1
    payload = dom[start + len('id="result">'):].split("</pre>")[0]
    payload = (payload.replace("&quot;", '"').replace("&amp;", "&"))
    out = json.loads(payload)
    print("headless chrome result:", out)
    ok = (out.get("box") and out.get("btn")
          and out.get("log") == "SENT:hello jarvis")
    print("PASS headless chrome DOM core" if ok else "FAIL headless chrome")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
