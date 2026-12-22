"""Own-judgment round unit tests."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.advance_own import (classify_screen, recovery_decision, barge_in,
                              TaskMemory, parse_advance_own)
from actions.mac_ops import categorize, organize_plan, mac_ops
from actions.comms_draft import build_draft


def test_screen_states():
    assert classify_screen("Please sign in to continue")["state"] == "login_wall"
    assert classify_screen("I'm not a robot captcha")["blocked"]
    assert classify_screen("Enter verification code")["user_only"]
    assert classify_screen("We use cookies, accept all")["state"] == "cookie_popup"
    assert classify_screen("Python quit unexpectedly")["state"] == "crash_dialog"
    assert classify_screen("Welcome to the dashboard, revenue 5000")["state"] == "ok"
    assert recovery_decision("captcha", attempts=2)["action"] == "alternative_route"
    assert recovery_decision("otp code", attempts=0)["action"] == "stop_for_user"
    assert "enter_password" in classify_screen("login")["never"]


def test_barge_in():
    assert barge_in("thamo")["action"] == "stop"
    assert barge_in("thamo na, chaliye jao")["action"] != "stop"
    assert barge_in("na na age eta koro")["action"] == "redirect"
    assert barge_in("ager kajta continue koro")["action"] == "resume"
    assert barge_in("ekto wait koro")["action"] in ("pause", "queue_after_current")
    assert barge_in("youtube kholo", busy=False)["action"] == "normal_command"


def test_task_memory():
    with tempfile.TemporaryDirectory() as d:
        m = TaskMemory(str(Path(d) / "t.json"))
        m.start("youtube analytics sheet e bosao", ["open", "extract", "paste"])
        m.mark_verified("open")
        r = TaskMemory(str(Path(d) / "t.json")).resume_plan()
        assert r["ok"] and r["skip_verified"] == ["open"]
        assert r["do_next"] == ["extract", "paste"]
        assert "youtube" in m.resolve_pronoun("ota kholo")


def test_routing():
    assert parse_advance_own("client ke email draft likho")[0]["tool"] == "comms_draft"
    assert parse_advance_own("downloads folder organize koro")[0]["args"]["action"] == "organize"
    assert parse_advance_own("meeting agenda banaw")[0]["args"]["action"] == "meeting_agenda"
    assert parse_advance_own("git status check koro")[0]["args"]["action"] == "git_summary"
    assert parse_advance_own("email draft koro na") is None
    assert parse_advance_own("youtube kholo") is None
    for g in ("proposal doc outline banaw", "recent files dekhao",
              "invoice file khujo"):
        assert parse_advance_own(g), g


def test_mac_ops():
    assert categorize("a.png") == "Images"
    assert categorize("x.unknown") == "Others"
    with tempfile.TemporaryDirectory() as d:
        f = Path(d)
        (f / "a.png").write_text("x"); (f / "b.pdf").write_text("y")
        moves = organize_plan(f)
        assert len(moves) == 2
        assert {m[1].parent.name for m in moves} == {"Images", "Documents"}


def test_drafts_never_send():
    for a in ("email_draft", "meeting_agenda", "doc_outline", "followup_draft"):
        t = build_draft(a, "client proposal")
        assert "[" in t and "not sent" in t or "no invite" in t or a == "doc_outline"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
    print("ALL PASS")
