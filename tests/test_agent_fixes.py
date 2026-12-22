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


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
