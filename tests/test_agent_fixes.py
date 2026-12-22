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
    assert _default_timeout_s("browser_autopilot") == 900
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


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
