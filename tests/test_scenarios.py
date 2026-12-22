"""Simulated task scenarios: compound goals must plan whole, execute in
order, and verify — the 20-bag maturity bar. A fake browser state machine
runs the deterministic plan; no Mac/Gemini needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.fast_intent import fast_plan
from core.planner import _validate, _auto_verify
from core.worker import _verify, _looks_failed

TOOLS = {"browser_control", "web_search", "browser_autopilot"}


class FakeBrowser:
    """Minimal state: current url, incognito, typed text, sent messages."""
    def __init__(self):
        self.url = "about:blank"
        self.incognito = False
        self.profile = None
        self.typed = ""
        self.sent = []
        self.playing = False
        self.scrolled = 0

    def run(self, tool, args):
        assert tool in ("browser_control", "web_search"), tool
        if tool == "web_search":
            return "NVDA $141.44 (live quote)"
        a = args.get("action")
        if args.get("incognito"):
            self.incognito = True
        if args.get("profile"):
            self.profile = args["profile"]
        if a == "go_to":
            self.url = args["url"]
            return f"Opened {self.url}" + (" incognito" if self.incognito else "")
        if a == "new_tab":
            return "Opened incognito window in Google Chrome" if args.get("incognito") else "New tab"
        if a == "search":
            eng = args.get("engine", "google")
            self.url = (f"https://www.youtube.com/results?search_query={args['query']}"
                        if eng == "youtube" else f"https://www.google.com/search?q={args['query']}")
            return f"Searched {eng}: {args['query']}"
        if a == "click_video":
            self.url = "https://www.youtube.com/watch?v=abc123"
            self.playing = True
            return "Verified: video open at " + self.url
        if a in ("type", "dom_type"):
            self.typed = args["text"]
            return "Typed into chrome. (verified value)"
        if a == "press" and args.get("key") == "Enter":
            if self.typed:
                self.sent.append(self.typed)
            return "Pressed: Enter"
        if a == "scroll":
            self.scrolled += 1
            return "Scrolled down"
        if a == "seek_video":
            return "Paused"
        if a == "close_tab":
            return "Closed tab"
        return f"Unknown action {a}"


def execute(goal):
    plan = fast_plan(goal, TOOLS)
    assert plan, f"no fast plan for: {goal}"
    plan = _validate({"plan": plan}, TOOLS)
    fb = FakeBrowser()
    for step in plan:
        result = fb.run(step["tool"], step["args"])
        assert not _looks_failed(result), (goal, step, result)
        # url/page verifiers checked against fake state, result ones directly
        v = step.get("verify") or {}
        if v.get("kind") == "url_contains":
            assert v["text"] in fb.url, (goal, step, fb.url)
        elif v.get("kind") == "page_contains":
            assert v["text"] in " ".join(fb.sent), (goal, step, fb.sent)
        else:
            ok, why = _verify(v or None, result, step["tool"], step["args"])
            assert ok, (goal, step, why)
    return fb, plan


def test_scenario_incognito_chatgpt_type_send():
    """The exact 20-bag compound task that took ~3 minutes and lost context."""
    fb, plan = execute("incognito khule ChatGPT te hello likhe send koro")
    assert fb.incognito and fb.url == "https://chatgpt.com"
    assert fb.sent == ["hello"]
    assert len(plan) == 3  # merged incognito+nav, type, send — nothing dropped


def test_scenario_chatgpt_second_message():
    fb, _ = execute(
        "ChatGPT kholo tarpor I'm just exploring your capabilities likhe send koro")
    assert fb.url == "https://chatgpt.com"
    assert fb.sent == ["I'm just exploring your capabilities"]


def test_scenario_profile_youtube_latest():
    fb, plan = execute(
        "trial ai profile e YouTube khule MrBeast er latest video chalao")
    assert fb.profile == "trial ai" and fb.playing
    assert "/watch" in fb.url
    assert plan[1]["args"].get("sort") == "latest"
    assert plan[1]["args"].get("text") == "MrBeast"


def test_scenario_open_scroll_and_price():
    fb, _ = execute("facebook kholo tarpor scroll koro")
    assert "facebook.com" in fb.url and fb.scrolled == 1
    fb, plan = execute("Nvidia share price koto")
    assert plan[0]["tool"] == "web_search" and fb.url == "about:blank"


def test_scenario_known_site_never_google_searched():
    fb, plan = execute("chatgpt search koro")
    assert fb.url == "https://chatgpt.com"
    assert all(s["args"].get("engine") != "google" for s in plan)


def test_scenario_half_understood_goal_goes_to_planner_whole():
    # Never drop the tail: unparseable clause -> no fast plan at all.
    assert fast_plan("facebook kholo tarpor amar channel er report banaw",
                     TOOLS) is None
    assert fast_plan("amar channel er jonno ekta plan banaw tarpor report dao",
                     TOOLS) is None


def test_scenario_type_without_site_uses_current_page():
    fb, plan = execute("hello chatgpt likho")
    assert fb.typed == "hello chatgpt" and fb.url == "about:blank"
    assert len(plan) == 1


def test_auto_verify_attached_by_planner():
    assert _auto_verify("browser_control",
                        {"action": "go_to", "url": "https://chatgpt.com"}) == \
        {"kind": "url_contains", "text": "chatgpt.com"}
    assert _auto_verify("browser_control", {"action": "type", "text": "hi"}) == \
        {"kind": "result_contains", "text": "Typed"}
    assert _auto_verify("browser_control", {"action": "click_video"}) == \
        {"kind": "url_contains", "text": "/watch"}
    steps = _validate({"plan": [{"id": 1, "verb": "open", "tool": "browser_control",
                                 "args": {"action": "go_to",
                                          "url": "https://example.com"},
                                 "deps": []}]}, TOOLS)
    assert steps[0]["verify"]["text"] == "example.com"


def test_failure_strings_never_done():
    for bad in ["FAILED: could not open video", "BLOCKED generic type",
                "Could not find a field for: Ask ChatGPT",
                "Unknown action.", "Empty search query.",
                "No open tabs.", "PARTIAL: 1/3 verified"]:
        assert _looks_failed(bad), bad
        ok, _ = _verify(None, bad, "browser_control", {})
        assert not ok, bad


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
