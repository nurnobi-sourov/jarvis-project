"""Cross-profile tab transfer (2026-12-23): parse/plan/verify/gates,
recently-closed recovery, executor wiring with fake AppleScript."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.tab_transfer import (decide_close_source,
                               extract_urls_from_session_bytes,
                               parse_tab_transfer, plan_transfer,
                               recently_closed_from_history,
                               verify_transfer)
from core.fast_intent import fast_plan


def test_parse_variants():
    a = parse_tab_transfer("ei profile-er sob tab trial ai profile-e niye jao")
    assert a["dest"] == "trial ai" and a["scope"] == "all"
    assert a["close_source"] is False
    b = parse_tab_transfer("sob tab onno profile e shift koro sajiye")
    assert b["dest"] == "" and b["other_profile"]
    c = parse_tab_transfer(
        "trial ai profile theke sob tab ns nasim profile e niye jao")
    assert c["source"] == "trial ai" and c["dest"] == "ns nasim"
    d = parse_tab_transfer("bondho kore felchi tab gula onno profile e ferot ano")
    assert d["scope"] == "recently_closed" and d["close_source"] is False
    e = parse_tab_transfer("sob tab child ai profile e niye jao ager gula bondho kore dio")
    assert e["dest"] == "trial ai" and e["close_source"] is True
    f = parse_tab_transfer("shesh 10 ta tab trial ai profile e khule dao")
    assert f["limit"] == 10 and f["limit_explicit"]
    assert parse_tab_transfer("সব ট্যাব অন্য প্রোফাইলে নিয়ে যাও")
    assert parse_tab_transfer("ei tab ta onno profile e khule dao")["scope"] == "single"


def test_parse_guards():
    assert parse_tab_transfer("sob tab shift koro na") is None
    assert parse_tab_transfer("tab bondho koro") is None
    assert parse_tab_transfer("trial ai profile e youtube kholo") is None
    assert parse_tab_transfer("duto profile pasapashi 50% display") is None
    assert parse_tab_transfer("youtube kholo") is None
    keep = parse_tab_transfer(
        "sob tab onno profile e shift koro, ager gula bondho koro na")
    assert keep["close_source"] is False


def test_plan_order_pinned_skip_dupes():
    tabs = [{"url": "https://a.com/1"}, {"url": "chrome://settings"},
            {"url": "https://b.com/", "pinned": True},
            {"url": "https://a.com/1"}, {"url": "about:blank"},
            {"url": "https://c.com/x"}]
    plan = plan_transfer(tabs)
    assert plan["urls"] == ["https://b.com/", "https://a.com/1",
                            "https://a.com/1", "https://c.com/x"]
    assert len(plan["skipped"]) == 2


def test_verify_order_redirect_missing():
    exp = ["https://a.com/1", "https://b.com/", "https://c.com/x"]
    assert verify_transfer(exp, exp)["ok"]
    assert verify_transfer(exp, ["https://newtab/", *exp])["ok"]
    assert verify_transfer(exp, [exp[1], exp[0], exp[2]])["ok"] is False
    assert verify_transfer(exp, exp[:2])["missing"] == [exp[2]]
    # redirect same host ok, different host never
    assert verify_transfer(["https://a.com/"],
                           ["https://a.com/login"])["ok"]
    assert not verify_transfer(["https://a.com/"],
                               ["https://evil.com/"])["ok"]


def test_close_gate():
    assert decide_close_source(True, True)
    assert not decide_close_source(False, True)   # unverified: never
    assert not decide_close_source(True, False)   # default copy
    assert not decide_close_source(True, True, explicit_keep=True)


def test_recently_closed_history():
    rows = [("https://a.com/", "A", 100), ("https://b.com/", "B", 300),
            ("https://a.com/", "A2", 200), ("chrome://history", "", 400),
            ("https://c.com/", "C", 50)]
    out = recently_closed_from_history(rows, limit=2)
    assert [t["url"] for t in out] == ["https://a.com/", "https://b.com/"]
    assert recently_closed_from_history([], limit=5) == []


def test_session_bytes_extract():
    data = (b"SNSS\x00https://example.com/page\x00junk "
            + "https://youtube.com/watch?v=1".encode("utf-16le")
            + b"\x00https://example.com/page")
    urls = extract_urls_from_session_bytes(data)
    assert "https://example.com/page" in urls
    assert urls.count("https://example.com/page") == 1


def test_fast_plan_and_reflex():
    plan = fast_plan("ei profile-er sob tab trial ai profile-e niye jao")
    assert plan[0]["args"]["action"] == "transfer_tabs"
    assert plan[0]["args"]["profile"] == "trial ai"
    assert plan[0]["verify"]["text"] == "Verified"
    from core.brain import reflex_decision
    assert reflex_decision(
        "sob tab onno profile e shift koro sajiye")["action"] == "execute_plan"


def test_executor_fake_applescript(monkeypatch=None):
    """Executor end-to-end with faked macOS layer: order preserved,
    source kept by default, closed only when explicit+verified."""
    import actions._mac_chrome as mc
    profs = [{"dir": "Default", "name": "ns nasim", "gaia": "",
              "shortcut": "", "email": "", "display": "ns nasim"},
             {"dir": "Profile 1", "name": "trial ai", "gaia": "",
              "shortcut": "", "email": "", "display": "trial ai"}]
    state = {"front": "ns nasim", "dest_tabs": [], "closed": []}
    src_tabs = [{"title": "A", "url": "https://a.com/1", "active": True},
                {"title": "S", "url": "chrome://settings", "active": False},
                {"title": "B", "url": "https://b.com/", "active": False}]
    orig = {k: getattr(mc, k) for k in
            ("_read_chromium_profiles", "front_profile_name",
             "open_profile", "_front_window_tabs", "_run_osascript",
             "ensure_window_on_pinned_display")}
    try:
        mc._read_chromium_profiles = lambda b="chrome": profs
        mc.front_profile_name = lambda b="chrome": state["front"]
        def fake_open(browser="chrome", profile="", url=""):
            state["front"] = profile
            return f"Verified: opened profile '{profile}'."
        mc.open_profile = fake_open
        def fake_front(browser="chrome"):
            if state["front"] == "trial ai":
                return 99, [{"title": "", "url": u, "active": False}
                            for u in state["dest_tabs"]]
            return 42, src_tabs
        mc._front_window_tabs = fake_front
        def fake_osa(script, timeout=10.0):
            if "make new window" in script:
                import re as _re
                state["dest_tabs"] = _re.findall(r'URL:"([^"]+)"', script)
            if "close (first window" in script:
                state["closed"].append(script)
            return ""
        mc._run_osascript = fake_osa
        mc.ensure_window_on_pinned_display = lambda app: True
        out = mc.transfer_tabs(dest_profile="trial ai")
        assert out.startswith("Verified: 2 tab"), out
        assert state["dest_tabs"] == ["https://a.com/1", "https://b.com/"]
        assert state["closed"] == []  # source kept by default
        state.update(front="ns nasim", dest_tabs=[])
        out2 = mc.transfer_tabs(dest_profile="trial ai", close_source=True)
        assert out2.startswith("Verified") and len(state["closed"]) == 1
        # same-profile and unknown dest are honest FAILED, untouched
        state.update(front="ns nasim", dest_tabs=[])
        assert mc.transfer_tabs(dest_profile="ns nasim").startswith("FAILED")
        assert mc.transfer_tabs(dest_profile="nope xyz").startswith("FAILED")
    finally:
        for k, v in orig.items():
            setattr(mc, k, v)


def test_any_percent_and_switch_and_gate():
    from core.window_layout import parse_window_command
    for pct in range(5, 101, 5):
        for tmpl in ("{}% koro", "window {} percent koro",
                     "{} parsent koro", "screen er {}% koro"):
            spec = parse_window_command(tmpl.format(pct))
            assert spec and spec["pct"] == pct, (tmpl, pct, spec)
    assert parse_window_command("window ta trish parsent koro")["pct"] == 30
    assert parse_window_command("poitallish percent koro")["pct"] == 45
    from core.tab_transfer import parse_profile_switch
    assert parse_profile_switch("trial ai profile e jao")["profile"] == "trial ai"
    assert parse_profile_switch("onno profile e switch koro")["profile"] == ""
    assert parse_profile_switch("ns nasim profile kholo")["profile"] == "ns nasim"
    from core.verify_gate import classify_result, speak_done_allowed
    assert not classify_result("")["done_allowed"]
    assert not classify_result("FAILED: nope")["done_allowed"]
    assert not classify_result("did something", tool="browser_control",
                               args={"action": "click"})["done_allowed"]
    assert classify_result("Verified: 7 tab")["done_allowed"]
    assert not speak_done_allowed("hoye geche", False)["done_allowed"]
    assert speak_done_allowed("hoye geche", True)["done_allowed"]
    # 6-7 tabs serial copy: exact order, all of them
    tabs = [{"url": f"https://s{i}.com/"} for i in range(7)]
    plan = plan_transfer(tabs)
    assert plan["urls"] == [t["url"] for t in tabs]
    assert verify_transfer(plan["urls"], plan["urls"])["ok"]
    assert not verify_transfer(plan["urls"], plan["urls"][:6])["ok"]
