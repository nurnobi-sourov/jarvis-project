"""Regression tests: cursor lease, worker failure detection, planner speed/brain."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import agent_cursor
from core.worker import _verify, _looks_failed, _default_timeout_s
from core.planner import _select_declarations, _validate, _describe_catalogue


def test_cursor_activity_lease_notifies_once():
    seen = []
    agent_cursor.set_listener(lambda *a: None, seen.append)
    agent_cursor.begin_activity(); agent_cursor.begin_activity()
    agent_cursor.end_activity()
    assert seen == [True]
    agent_cursor.end_activity()
    assert seen == [True, False]
    agent_cursor.set_listener(None, None)


def test_failed_tool_result_is_not_done():
    for bad in ["Tool 'browser_control' failed: boom",
                "Action 'x' is not available.",
                "Element not found on screen: 'Save' (did NOT click).",
                "Error: permission denied", "exit=1\n--- stdout ---"]:
        ok, why = _verify(None, bad, "t", {})
        assert not ok, bad
    for good in ["Clicked (10, 20) [left]", "Done.", "exit=0\nok",
                 "Search results about error handling in Python"]:
        ok, _ = _verify(None, good, "t", {})
        assert ok, good


def test_default_timeouts_bounded():
    assert _default_timeout_s("browser_autopilot") == 600
    assert 60 <= _default_timeout_s("todo") <= 600


def _decls(n=70):
    out = [{"name": f"tool_{i}", "description": "unrelated thing " * 5,
            "parameters": {"type": "OBJECT", "properties": {}}} for i in range(n)]
    out += [{"name": name, "description": "browser web page click type",
             "parameters": {"type": "OBJECT", "properties": {"action": {}}}}
            for name in ("browser_control", "browser_autopilot", "web_search",
                         "shell", "computer_control")]
    return out


def test_planner_catalogue_is_filtered_but_keeps_core():
    sel = _select_declarations(_decls(), "open browser web page and click login")
    names = {d["name"] for d in sel}
    assert len(sel) < 40
    assert {"browser_control", "browser_autopilot", "web_search", "shell"} <= names
    assert len(_describe_catalogue(sel)) < len(_describe_catalogue(_decls()))


def test_planner_validate_keeps_clamped_timeout():
    plan = {"plan": [{"id": 1, "verb": "do thing", "tool": "shell",
                      "args": {}, "deps": [], "timeout_s": 99999}]}
    steps = _validate(plan, {"shell"})
    assert steps[0]["timeout_s"] == 900




def test_pending_tool_result_survives_user_repeat():
    """18-bag: search result in panel, user repeats, answer must not be lost."""
    from core import tool_fallback
    pending = [tool_fallback.clean_summary(
        "web_search",
        "Search results for: NVIDIA share price today\n"
        "3. NVIDIA Corporation - Stock Quote\n"
        "   Price 141.23 Change +0.30\n"
        "   Source: https://www.investing.com/equities/nvidia-corp"
        "?token=AcoMJ2TZ_NPeayq0DHA8JOY_a0y9MIFlUQgUyBFwqxozSqfwOydhWSF\n")]
    assert "141.23" in pending[0]
    assert "AcoMJ2TZ" not in pending[0]
    # silence or a short ack -> report; substantive answer -> don't
    assert tool_fallback.should_report(pending, "")
    assert tool_fallback.should_report(pending, "search korchi")
    assert not tool_fallback.should_report(
        pending, "Nvidia share price ekhon 141.23 dollar, ajke ektu bereche.")
    assert not tool_fallback.should_report([], "")


def test_stock_quote_fast_path_parsing():
    from actions.web_search import _stock_ticker, _parse_stooq_csv, _clean_url
    assert _stock_ticker("NVIDIA share price today") == "NVDA"
    assert _stock_ticker("current Nvidia stock price koto") == "NVDA"
    assert _stock_ticker("$TSLA stock price") == "TSLA"
    assert _stock_ticker("best pizza in Dhaka") is None
    out = _parse_stooq_csv(
        "Symbol,Date,Time,Open,High,Low,Close,Volume\n"
        "NVDA.US,2026-12-22,12:00:00,140.00,145.00,139.00,141.23,1000\n",
        "NVDA")
    assert out and "$141.23" in out and "2026-12-22" in out
    assert _parse_stooq_csv("Symbol,Date\nNVDA.US,N/D", "NVDA") is None
    assert len(_clean_url("https://example.com/" + "x" * 200)) <= 90


def test_incognito_script_actually_requests_incognito():
    """18-bag: incognito param was declared but never read; normal tab opened."""
    from actions._mac_chrome import _incognito_script
    script = _incognito_script("Google Chrome", "https://example.com")
    assert 'mode:"incognito"' in script
    assert "return mode of w" in script
    assert "https://example.com" in script
    # browser_control must read the flag (source-level guard, import is heavy)
    src = (Path(__file__).resolve().parent.parent
           / "actions" / "browser_control.py").read_text()
    assert 'params.get("incognito")' in src
    assert "new_incognito_window" in src


def test_cursor_panel_survives_chrome_frontmost():
    """Qt Tool = NSPanel hides on app deactivation unless told not to."""
    src = (Path(__file__).resolve().parent.parent / "ui.py").read_text()
    assert src.count("setHidesOnDeactivate_(False)") >= 2  # cursor + pill
    main_src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    # central lease: every tool (incl. web_search) shows the cursor
    assert "_cursor_lease" in main_src
    assert "_arm_fallback_watchdog" in main_src



def test_fast_intent_brain():
    """Obvious daily commands plan instantly, no LLM round-trip."""
    from core.fast_intent import fast_plan
    tools = {"browser_control", "web_search", "browser_autopilot"}
    plan = fast_plan("Nvidia share price koto", tools)
    assert plan[0]["tool"] == "web_search"
    plan = fast_plan("incognito kholo", tools)
    assert plan[0]["args"]["incognito"] is True
    plan = fast_plan("YouTube e MrBeast search koro", tools)
    assert plan[0]["args"]["engine"] == "youtube"
    assert "MrBeast" in plan[0]["args"]["query"]
    assert len(plan) == 1  # search-only must NOT play
    plan = fast_plan("YouTube e Khalid Farhan video chalao", tools)
    assert len(plan) == 2 and plan[1]["args"]["action"] == "click_video"
    plan = fast_plan("facebook kholo", tools)
    assert "facebook.com" in plan[0]["args"]["url"]
    plan = fast_plan("ajke weather kemon", tools)
    assert plan[0]["tool"] == "web_search"
    # Ambiguous / multi-step goals still go to the LLM planner.
    assert fast_plan("amar channel er jonno ekta plan banaw tarpor report dao", tools) is None
    assert fast_plan("something entirely open ended here please think", tools) is None
    # Missing tool -> no fast plan (never invent a route).
    assert fast_plan("incognito kholo", {"web_search"}) is None


def test_weather_currency_fast_paths():
    from actions.web_search import (_weather_city, _format_weather,
                                    _currency_pair, _format_currency)
    assert _weather_city("ajke weather kemon") == "Dhaka"
    assert _weather_city("weather in London") == "London"
    assert _weather_city("best pizza") is None
    out = _format_weather("Dhaka", {"temperature_2m": 23.2, "weather_code": 2})
    assert "23.2" in out and "partly cloudy" in out
    assert _currency_pair("dollar rate koto taka") == ("USD", "BDT")
    assert _currency_pair("hello there") is None
    assert "124.99" in _format_currency("USD", "BDT", {"BDT": 124.99})


def test_worker_failure_detection_brain():
    """Autopilot pauses/incomplete must count as failure -> repair/replan."""
    for bad in ["NEEDS_INPUT: which account?", "INCOMPLETE_CHECKPOINT: Paused after 36 steps",
                "Paused after 3 action(s) because unclear", "Search failed: boom",
                "No results found for: x", "CAPTCHA wall"]:
        ok, _ = _verify(None, bad, "t", {})
        assert not ok, bad


def test_rust_helper_python_fallback(tmp_path=None):
    """Rust helper absent -> Python scan returns same shape of results."""
    import tempfile, os
    from core.rust_helper import scan_files
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "sub"))
        open(os.path.join(d, "sub", "note.txt"), "w").write("hello Jarvis brain\n")
        open(os.path.join(d, "other.txt"), "w").write("nothing here\n")
        hits = scan_files(d, "jarvis brain")
        assert len(hits) == 1 and "note.txt" in hits[0] and "\t1\t" in hits[0]
        assert scan_files(d, "") == []


def test_autopilot_recovery_not_pause():
    """Loop/empty decision must trigger recovery, not instant NEEDS_INPUT."""
    src = (Path(__file__).resolve().parent.parent
           / "actions" / "browser_autopilot.py").read_text()
    assert "RECOVERY:" in src and "loop_recoveries" in src
    assert "decision_retries" in src
    prompt = (Path(__file__).resolve().parent.parent
              / "core" / "prompt.txt").read_text()
    assert "AGENT BRAIN" in prompt and "BANGLISH" in prompt

if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
