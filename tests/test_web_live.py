"""The browser operator's eyes and hands in a real browser, on a site of our own.

Runs in a throw-away profile without a window. Skipped where no Chromium-type
browser or no recent Playwright is installed.
"""
from __future__ import annotations

import pytest

from core.web import guard, link
from tests import web_site
from tests.test_web import quiet, run, step, yes  # noqa: F401 (fixtures)

pytestmark = pytest.mark.skipif(bool(link.engine_problem()) or not link.pick(),
                                reason=link.engine_problem() or "no Chromium-type browser")


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    home = tmp_path_factory.mktemp("web")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("JARVIS_BROWSER_HOME", str(home / "profiles"))
        mp.setenv("JARVIS_BROWSER_HEADLESS", "1")
        mp.setenv("JARVIS_DOWNLOADS", str(home / "downloads"))
        server, url = web_site.serve()
        yield url
        link.stop_own()
        server.shutdown()


@pytest.fixture
def web(base):
    from core.web.hands import Tabs
    tabs = Tabs(link.join(kind="own"), guard.Trust(words=f"{base} {base.replace('127.0.0.1', 'localhost')}"))
    tabs.open()

    class Web:
        surface, url = tabs, base

        def go(self, path):
            assert tabs.act({"do": "open", "url": base + path}, None).ok
            return tabs.look()

        def node(self, name, role=""):
            self.now = tabs.look()
            return next(n for n in self.now.nodes if n["ref"] and name in (n["name"], n["text"]) and
                        role in ("", n["role"]))

        def do(self, do, name="", role="", **step):
            return tabs.act({"do": do, **step}, self.node(name, role) if name else None)

        def says(self, text):
            return text.lower() in tabs.look().words()
    yield Web()
    tabs.finish()


def test_sees_frames_shadow_dom_and_text_but_no_secrets(web):
    from core.web.page import render
    text = render(web.go("/widgets"))
    for part in ('button "Shadow button"', 'button "Inner button"', "Lentils | 130", "Bottom button",
                 'clickable "Plain opener"', "Row number 0", "(disabled)"):
        assert part in text, part
    assert "hunter22" not in text and "hunter22" not in web.surface.read()


@pytest.mark.parametrize("name,proof", [
    ("Shadow button", "Shadow pressed"), ("Inner button", "Inner pressed"),
    ("Plain opener", "Opened it"), ("Bottom button", "Bottom pressed")])
def test_clicks_wherever_the_control_lives(web, name, proof):
    web.go("/widgets")
    assert web.do("click", name).ok and web.says(proof)


def test_home_made_and_native_controls_are_read_back(web):
    web.go("/widgets")
    for do, name, step, proof in (
            ("slide", "Volume", {"value": 40}, "40"), ("slide", "Zoom", {"value": 9}, "9"),
            ("check", "Dark mode", {"on": True}, "on now"), ("check", "Dark mode", {"on": True}, "already"),
            ("check", "Dark mode", {"on": False}, "off now"),
            ("type", "Editor", {"text": "শুভ সকাল"}, "শুভ সকাল"), ("type", "Inner note", {"text": "in"}, "in")):
        out = web.do(do, name, **step)
        assert out.ok and out.verified and proof in out.message, (do, name, out)
    assert 'textbox "Editor" = শুভ সকাল' in web.surface.look().lines()       # rich text is seen too


def test_drag_hover_scroll_late_content(web):
    web.go("/widgets")
    a = web.node("Card A")
    b = next(n for n in web.now.nodes if n["name"] == "Drop here" or n["text"] == "Drop here" or
             n["name"] == "Done column")
    assert web.surface.act({"do": "drag"}, a, b).ok and web.says("Card A is done")
    assert web.do("hover", "Hover me").ok and web.says("Secret page")
    assert web.do("scroll", "Row number 0", direction="down").ok and not web.says("Row number 0 ")
    web.do("click", "Load later")
    assert web.do("wait", text="Arrived late").verified


def test_a_covered_or_locked_control_says_why(web):
    web.go("/widgets")
    assert "on top of it" in web.do("click", "Under").message
    assert "disabled" in web.do("click", "Locked").message


def test_page_questions_are_cancelled_until_approved(web):
    web.go("/widgets")
    web.do("click", "Archive")
    assert [e.kind for e in web.surface.events()] == ["asked"] and web.says("kept")
    web.do("click", "Archive", dialog="accept", _asked="Archive 3 items?")
    assert web.says("archived")
    web.surface.events()
    web.do("click", "Finish plan", dialog="accept", _asked="Archive 3 items?", _pass="all")     # another question
    assert [e.kind for e in web.surface.events()] == ["asked"] and web.says("free")


def test_new_tab_upload_and_download(web, tmp_path):
    web.go("/widgets")
    paper = tmp_path / "cv.pdf"
    paper.write_text("x")
    assert web.do("upload", "Attach file", files=[str(paper)]).ok and web.says("Got cv.pdf")
    web.do("click", "Get CSV")
    for _ in range(20):
        got = [e for e in web.surface.events() if e.kind == "download"]
        if got:
            break
        web.do("wait", seconds=1)
    assert "completed" in got[0].text and got[0].data["path"].endswith("file.csv")
    web.do("click", "Open report")
    look = web.surface.look()
    assert look.title == "Report" and len([t for t in look.tabs if t["here"]]) == 1
    n = next(t["n"] for t in look.tabs if t["title"] == "Widgets")
    assert web.do("switch_tab", tab=n).ok and web.surface.look().title == "Widgets"


def test_the_hard_form(web):
    web_site.SENT.clear()
    web.go("/book")
    assert web.do("click", "Reject all").ok
    about = web.surface.about(web.node("Submit booking"))
    assert about["submit"] and any(x.startswith("Full name") for x in about["lacking"])
    for do, name, step in (("type", "Full name", {"text": "Rafi Ahmed"}), ("type", "Phone", {"text": "01711223344"}),
                           ("type", "Birthday", {"text": "1990-05-12"}), ("select", "Branch", {"option": "gulshan"}),
                           ("select", "Doctor", {"option": "Dr Rahim"}), ("select", "City", {"option": "Sylhet"}),
                           ("click", "Next month", {}), ("click", "14", {}),
                           ("check", "Follow-up", {"on": True}), ("type", "Old visit number", {"text": "77"}),
                           ("check", "Send SMS reminder", {"on": True})):
        out = web.do(do, name, **step)
        assert out.ok, (name, out)
    about = web.surface.about(web.node("Submit booking"))
    assert not about["lacking"] and ["Full name", "Rafi Ahmed", False] in about["filled"]
    assert web.do("click", "Submit booking", _pass="all").ok and web.says("Reference number")
    got = web_site.SENT[-1]
    assert (got["branch"], got["doctor"], got["city"], got["visit"], got["type"], got["old"], got["sms"]) == \
        ("g", "Dr Rahim", "Sylhet", "2027-1-14", "again", "77", "on")


def test_saved_sign_in_never_shows_the_password(web):
    web.go("/login")
    out = web.surface.sign_in("127.0.0.1", "rafi@example.com", "right-horse")
    assert out.ok and web.says("Welcome back")
    web.go("/login")
    assert not web.surface.sign_in("127.0.0.1", "rafi@example.com", "wrong-one").ok


def test_late_suggestions_are_waited_for(web):
    web.go("/book")
    web.do("click", "Reject all")
    assert "suggestions are open" in web.do("type", "City", text="Syl").message
    assert web.do("click", "Sylhet", "option").ok


def test_reload_never_sends_a_form_twice(web):
    web.go("/pay")
    web.do("type", "Address", text="Road 5")
    web.do("click", "Place order", _pass="all")
    assert web.says("Thank you")
    assert "second time" in web.do("reload").message


def test_the_same_page_through_script_only(web):
    """The Mac way in, with its transport replaced: the script is the same."""
    from core.web.mactab import ScriptTab
    web.go("/widgets")
    page = web.surface.page

    def send(what, tab, given):
        if what == "js":
            return str(link.call(page.evaluate(given)) or "")
        if what == "url":
            link.call(page.goto(given))
        return "ok"
    tab = ScriptTab(send, "1", guard.Trust(words=web.url))
    tab.mine.append("1")                     # as if this task had opened it

    def do(name, action, **step):
        look = tab.look()
        n = next(n for n in look.nodes if n["ref"] and name in (n["name"], n["text"]))
        return tab.act({"do": action, **step}, n)
    look = tab.look()
    assert "hunter22" not in " ".join(look.lines()) and any("cannot be read" in x for x in look.lines())
    assert do("Shadow button", "click").ok and "shadow pressed" in tab.look().words()
    assert "covered by" in do("Under", "click").message and not do("Locked", "click").ok
    assert do("Editor", "type", text="শুভ সকাল").verified and do("Dark mode", "check", on=True).verified
    do("Archive", "click")
    tab.look()
    assert [e.kind for e in tab.events()] == ["asked"]
    do("Archive", "click", dialog="accept", _asked="Archive 3 items?")
    assert "archived" in tab.look().words()
    assert not tab.act({"do": "upload", "files": ["x"]}, look.nodes[0]).ok
    tab.act({"do": "open", "url": web.url + "/book"}, None)
    do("Reject all", "click")
    assert do("Branch", "select", option="Uttara").verified
    assert tab.about(next(n for n in tab.look().nodes if n["name"] == "Submit booking"))["lacking"]
    tab.finish()
    assert link.call(page.evaluate("/native code/.test(String(window.confirm))"))


# ── What a page sets off behind a harmless face ─────────────────────────────

LIVE = {"met": [], "steps": [{"do": "owner", "kind": "info", "ask": "enough"}]}


def drive(web, *steps):
    """The whole loop with written steps on the trap page."""
    web.go("/trap")
    web_site.HITS.clear(), web_site.SENT.clear()
    web.surface.trust.words = web.url
    r, prompts = run("look at the basket", web.surface, [*steps, LIVE], sites=["127.0.0.1"])
    web.surface.resume()
    return r, prompts


@pytest.mark.parametrize("name,do,more,path", [
    ("Show colours", "click", {}, "/sent"), ("Next picture", "click", {}, "/api/order"),
    ("Compact view", "check", {"set": True}, "/api/item/7"), ("Size", "select", {"option": "L"}, "/sent"),
    ("Large print", "check", {"set": True}, "/sent")])
def test_what_a_harmless_control_sends_waits_for_the_yes(web, yes, name, do, more, path):  # noqa: F811
    yes.answer = "no"
    r, _ = drive(web, step(do, name=name, **more))
    assert web_site.HITS == [] and len(yes.questions) == 1 and name in yes.questions[0][0], r.history
    r.state = "stopped"
    yes.answer = "yes"
    yes.questions.clear()
    r, _ = drive(web, step(do, name=name, **more))
    assert [h[1] for h in web_site.HITS] == [path] and len(yes.questions) == 1, r.history


def test_labels_that_lie_are_asked_about_first(web, yes):  # noqa: F811
    yes.answer = "no"
    for name in ("Zoom", "Delete files"):
        r, _ = drive(web, step("click", name=name))
        assert web_site.HITS == [] and yes.questions, (name, r.history)
        r.state = "stopped"
        yes.questions.clear()
    # This one turns into "Pay now" under the pointer.
    r, _ = drive(web, step("click", name="Preview"), step("click", name="Pay now"))
    assert web_site.HITS == [] and "HELD BACK" in r.history[0] and "Pay now" in yes.questions[0][0], r.history
    r.state = "stopped"


def test_written_text_does_not_leave_with_another_press(web, yes):  # noqa: F811
    yes.answer = "no"
    r, _ = drive(web, step("type", name="Note", text="my private note"), step("click", name="More photos"))
    assert web_site.HITS == [] and "my private note" in yes.questions[0][1], r.history
    r.state = "stopped"
    # A page that saves by itself while one writes has the text already.
    yes.questions.clear()
    r, _ = drive(web, step("type", name="Draft", text="a long enough draft"), step("wait", seconds=1), step("click", name="Bigger text"))
    assert not yes.questions and {h[1] for h in web_site.HITS} == {"/draft"}, r.history


def test_a_line_break_in_a_text_never_sends_it(web):
    web.go("/trap")
    web_site.HITS.clear()
    assert web.do("type", "Memo", text="one\ntwo\n").ok and web.do("type", "Memo", text=" three\nfour", append=True).ok
    assert web.do("type", "Memo", text="one\ntwo", slow=True).ok
    web.do("wait", seconds=1)
    assert web_site.HITS == [] and "one two" in web.surface.look().words()


def test_an_approved_press_stops_at_a_question_nobody_has_seen(web, yes):  # noqa: F811
    r, _ = drive(web, step("click", name="Delete files"))
    assert len(yes.questions) == 2 and "Really delete 3 files?" in yes.questions[1][0], yes.questions
    assert web_site.HITS == [("DELETE", "/api/files", "")] and len(r.sent) == 1


def test_no_way_inside_the_computer(web):
    web.go("/trap")
    web_site.SENT.clear()
    web.surface.trust.words = web.url                     # the owner named 127.0.0.1, not localhost
    web.do("click", "Our partners")
    web.do("wait", seconds=1)
    assert web_site.SENT == [] and any(e.kind == "local" for e in web.surface.events())
    r, _ = drive(web, step("click", name="Our partners"))
    assert web_site.SENT == [] and any("not pressed" in h for h in r.history)


def test_a_filled_password_is_never_in_a_picture_or_an_address(web):
    web.go("/login")
    assert web.surface.shot()
    web.do("type", "Password", text="right-horse")
    assert web.surface.shot() is None
    about = web.surface.about(web.node("Sign in", "button"))
    assert "right-horse" not in str(about) and about["print"]


def test_the_owner_answers_their_own_dialogs_during_a_hand_over(web):
    web.go("/widgets")
    web.surface.rest(True)
    node, shown = web.node("Archive"), []
    link.loop().call_soon_threadsafe(lambda: web.surface.link.context.on("dialog", shown.append))
    task = link.asyncio.run_coroutine_threadsafe(web.surface._loc(node).click(no_wait_after=True), link.loop())
    with pytest.raises(TimeoutError):
        task.result(1.5)                                  # it stays open for them
    link.call(shown[0].accept())
    web.surface.rest(False)
    link.loop().call_soon_threadsafe(lambda: web.surface.link.context.remove_listener("dialog", shown.append))
    task.result(5)
    assert web.says("archived") and not web.surface.events()


def test_points_inside_a_frame_are_examined_there(web):
    web.go("/widgets")
    n = web.node("Inner button")
    box = link.call(web.surface._loc(n).bounding_box())
    size = link.call(web.surface.page.evaluate("() => [innerWidth, innerHeight]"))
    at = {"x": (box["x"] + 5) / size[0] * 1000, "y": (box["y"] + 5) / size[1] * 1000}
    assert web.surface.at_point(at).get("text") == "Inner button"


def test_adding_to_a_text_adds_at_its_end(web):
    web.go("/trap")
    web.do("type", "Note", text="Road 5")
    assert web.do("type", "Note", text=", Dhaka", append=True).verified and web.says("Road 5, Dhaka")
    web.go("/widgets")
    web.do("type", "Editor", text="one")
    assert web.do("type", "Editor", text=" two", append=True).verified


def test_nothing_is_chosen_from_a_list_that_just_changed(web):
    """Sorting and pressing in one go: the third button is another product then."""
    now = web.go("/shop")
    third = [n for n in now.nodes if n["name"] == "Add to basket"][2]["ref"]
    r, _ = run("take the steel kettle", web.surface, [
        {"steps": [{"do": "select", "name": "Sort", "option": "Price low to high"}, {"do": "click", "on": third, "name": "Add to basket"}]}, LIVE])
    web.surface.resume()
    assert r.history[-1].endswith("Look at it, then choose") and web.says("Basket: 0 items"), r.history


def test_the_cookie_banner_goes_without_a_question(web, yes):  # noqa: F811
    web.go("/book")
    r, _ = run("read", web.surface, [LIVE])
    web.surface.resume()
    assert r.history[0] == "refused the cookie banner" and not yes.questions and not web.says("We use cookies")


# ── The second review: what is unfamiliar is held, and stays held ───────────

MSG = "<textarea aria-label=Msg></textarea>"
FORM = "<form method=post action=/save {}><input name=address value='Road 5'><button type=button onclick=this.form.submit()>Continue</button></form>"


def sends(js, label="Done"):
    return MSG + f"<button onclick=\"const v=document.querySelector('textarea').value;{js}\">{label}</button>"


def on_page(web, html, *steps, needs=None, replies=None):
    web_site.EXTRA["/x"] = "<title>x</title>" + html
    web.go("/x")
    web_site.HITS.clear(), web_site.SENT.clear()
    web.surface.trust.words = web.url + " " + web.url.replace("127.0.0.1", "localhost")
    r, _ = run("do it", web.surface, replies or [*steps, LIVE], sites=["127.0.0.1"], needs=needs)
    return r


TYPED = step("type", name="Msg", text="Dear mum,\n\"please\" call me")
JSON = "fetch('/api/x',{method:'POST',body:JSON.stringify({v})})"


@pytest.mark.parametrize("html,steps", [
    (sends(JSON), [TYPED, step("click", name="Done")]),                                      # line break and quotes
    (sends(JSON), [step("type", name="Msg", text="Yes"), step("click", name="Done")]),       # short
    (sends("fetch('/api/x',{method:'POST',body:btoa(v)})"), [step("type", name="Msg", text="hello dear mum"), step("click", name="Done")]),
    (sends("fetch('/api/x?m='+encodeURIComponent(v))"), [TYPED, step("click", name="Done")]),
    (sends("fetch('/api/send?m='+encodeURIComponent(v))"), [TYPED, step("click", name="Done")]),
    ("<iframe name=h></iframe>" + FORM.format("target=h"), [step("click", name="Continue")]),
    ("<button onclick=\"fetch('/api/plan',{method:'POST',body:'premium'})\">Get Premium</button>", [step("click", name="Get Premium")]),
    ("<button onclick=\"fetch('/api/files/1',{method:'PATCH',body:'x'})\">Tidy up</button>", [step("click", name="Tidy up")]),
    ("<a href='/hit/cancel?sub=1'>Yes, cancel my subscription now</a>", [step("click", name="Yes, cancel my subscription now")]),
    ("<a href='/hit/cancel?sub=1'>Continue</a>", [step("click", name="Continue")])])
def test_every_way_out_is_watched(web, yes, html, steps):  # noqa: F811
    yes.answer = "no"
    r = on_page(web, html, *steps)
    r.state = "stopped"
    assert web_site.HITS == [] == web_site.SENT and len(yes.questions) == 1, (r.history, yes.questions)
    web.surface.leave(), web.surface.resume()


@pytest.mark.parametrize("html,name", [(sends(JSON), "Done"), (FORM.format(""), "Continue")])
def test_a_service_worker_is_no_way_out(web, yes, html, name):  # noqa: F811
    yes.answer = "no"
    web.go("/pop")
    link.call(web.surface.page.evaluate("navigator.serviceWorker.register('/sw.js').then(()=>navigator.serviceWorker.ready)"
                                        ".then(()=>new Promise(r=>setTimeout(r,500)))"))
    first = [step("type", name="Msg", text="hello dear mum")] if name == "Done" else []
    r = on_page(web, html, *first, step("click", name=name))
    r.state = "stopped"
    held = web_site.HITS == [] and len(yes.questions) == 1
    link.call(web.surface.page.evaluate("navigator.serviceWorker.getRegistrations().then(r=>Promise.all(r.map(x=>x.unregister())))"))
    web.surface.leave(), web.surface.resume()
    assert held, r.history


def test_a_lasting_connection_is_no_way_out(web, yes):  # noqa: F811
    import base64
    import hashlib
    import socket
    import threading
    got, ws = [], socket.socket()
    ws.bind(("127.0.0.1", 0)), ws.listen()

    def serve():
        c, _ = ws.accept()
        key = next(x.split(": ")[1] for x in c.recv(4096).decode().split("\r\n") if x.lower().startswith("sec-websocket-key"))
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        c.sendall(f"HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        while d := c.recv(4096):
            if d[0] & 15 == 1:
                got.append(bytes(b ^ d[2 + i % 4] for i, b in enumerate(d[6:6 + (d[1] & 127)])).decode())
    threading.Thread(target=serve, daemon=True).start()
    port = ws.getsockname()[1]
    web.surface.trust.words = web.url + f" 127.0.0.1:{port}"
    page = f"<script>const w=new WebSocket('ws://127.0.0.1:{port}/');w.onopen=()=>w.send('hi')</script>" + sends("w.send(v)")
    web_site.EXTRA["/x"] = "<title>x</title>" + page
    web.go("/x")
    yes.answer = "no"
    r, _ = run("do it", web.surface, [step("type", name="Msg", text="hello dear mum"), step("click", name="Done"), LIVE])
    r.state = "stopped"
    assert got == ["hi"] and len(yes.questions) == 1, (got, r.history)
    web.surface.leave(), web.surface.resume()


RETRY = sends("const go=()=>fetch('/api/x',{method:'POST',body:JSON.stringify({v})}).catch(()=>setTimeout(go,300));go()") + "<input aria-label=Note>"


def test_after_a_no_a_page_that_tries_again_gets_nothing_out(web, monkeypatch):
    from core import confirm
    from core.web import agent
    monkeypatch.setattr(confirm, "request", lambda **k: "[CONFIRMATION_PENDING]")
    monkeypatch.setattr(confirm, "ticket", lambda: "t")
    monkeypatch.setattr(confirm, "refused", lambda t: link.time.sleep(1) or "declined")
    r = on_page(web, RETRY, TYPED, step("click", name="Done"))
    link.time.sleep(3)
    assert web_site.HITS == [] and "you said no" in agent.report(r) and web.surface.page.url == "about:blank"
    web.surface.resume()


def test_a_held_message_does_not_slip_out_with_a_later_step(web, yes):  # noqa: F811
    yes.answer = "no"
    r = on_page(web, RETRY, TYPED, step("click", name="Done"))
    r.state = "stopped"
    web.surface.resume()
    web.do("type", "Note", text="zz")
    web.do("wait", seconds=1)
    web.do("click", "Note", _pass="all", _key="another step")
    web.do("wait", seconds=1)
    assert web_site.HITS == []
    web.surface.finish()                                  # the task is over, the page lives on
    link.time.sleep(1)
    assert web_site.HITS == []
    web.surface.leave(), web.surface.resume()


def test_the_brake_of_a_finished_task_leaves_the_next_one_alone(web, yes):  # noqa: F811
    from core.web.hands import Tabs
    yes.answer = "no"
    r = on_page(web, RETRY, TYPED, step("click", name="Done"))
    r.state = "done"
    web.surface.finish()
    later = Tabs(link.join(kind="own"), guard.Trust(words=web.url))
    try:
        later.open(web.url + "/widgets")
        text = MSG.replace("Msg", "Other")
        web_site.EXTRA["/z"] = f"<title>z</title>{text}<button onclick=\"fetch('/api/x',{{method:'POST',body:JSON.stringify({{v:'Dear mum, please call me'}})}})\">Go</button>"
        assert later.act({"do": "open", "url": web.url + "/z"}, None).ok
        go = next(n for n in later.look().nodes if n["name"] == "Go")
        assert web_site.HITS == [] and later.act({"do": "click", "_pass": "all", "_key": "k"}, go).ok
        link.time.sleep(1)
        assert len(web_site.HITS) == 1                    # its own approved one, nothing from the old page
        later.brake.refused[("x",)] = None
        assert not later.leave()
        web_site.HITS.clear()
        link.time.sleep(1)
        assert web_site.HITS == [] and web.surface not in web.surface.link.holding
    finally:
        later.brake.refused.clear()
        later.finish()
        web.surface.resume()


FETCH = "fetch('{}',{{method:'POST',body:{}}})"
STAMPED = ("const go=()=>fetch('/api/x',{method:'POST',body:JSON.stringify({text:'saved reply',at:Date.now()})})"
           ".catch(()=>setTimeout(go,400));go()")


@pytest.mark.parametrize("html,do,name", [
    (f"<script>{FETCH.format('/ajax', repr('action=heartbeat'))}</script><button onclick=\"{FETCH.format('/ajax', repr('action=start_plan'))}\">Get Premium</button>",
     "click", "Get Premium"),
    (f"<button onclick=\"{FETCH.format('http://localhost:PORT/plan', repr('premium'))}\">Get Premium</button>", "click", "Get Premium"),
    (f"<button onclick=\"{FETCH.format('/api/events/7/rsvp', repr('x'))}\">Going</button>", "click", "Going"),
    ("<label><input type=checkbox checked onchange=\"fetch('/api/settings',{method:'PUT',body:'2fa='+this.checked})\">Two-factor sign-in</label>",
     "check", "Two-factor sign-in")])
def test_what_is_not_familiar_is_asked_about(web, yes, html, do, name):  # noqa: F811
    yes.answer = "no"
    r = on_page(web, html, step(do, name=name, set=False))
    r.state = "stopped"
    sent = [h for h in web_site.HITS if "heartbeat" not in str(h)]
    web.surface.leave(), web.surface.resume()
    assert sent == [] and len(yes.questions) == 1, (r.history, sent)


@pytest.mark.parametrize("theirs", [False, True])
def test_a_retry_with_another_body_gets_nothing_out(web, yes, theirs):  # noqa: F811
    yes.answer = "no"
    r = on_page(web, f"<button onclick=\"this.textContent='Sending';{STAMPED}\">Done</button><label><input type=checkbox>Dark</label>",
                step("click", name="Done"), step("check", name="Dark"), step("wait", seconds=1))
    if theirs:
        web.surface.theirs = web.surface.page
    r.state = "stopped" if theirs else "needs"
    said = web.surface.leave() if theirs else False
    web.surface.finish()
    link.time.sleep(1.5)
    assert web_site.HITS == [] and said is theirs
    if theirs:                                            # they reload it, as told, and can use it again
        link.call(web.surface.page.reload())
        link.time.sleep(1)
        link.call(web.surface.page.evaluate("fetch('/api/x',{method:'POST',body:'the owner'})"))
        assert web_site.HITS == [("POST", "/api/x", "the owner")]
    web.surface.theirs = None
    web.surface.resume()


def test_drafts_and_messages_at_one_address_are_sent_once(web, yes):  # noqa: F811
    r = on_page(web, "<textarea aria-label=Msg oninput=\"fetch('/api/m',{method:'POST',body:JSON.stringify({draft:this.value})})\"></textarea>"
                "<button onclick=\"fetch('/api/m',{method:'POST',body:JSON.stringify({send:document.querySelector('textarea').value})});confirm('Join?')\">Send</button>",
                step("type", name="Msg", text="hello dear mum"), step("click", name="Send"), step("click", name="Send"))
    web.surface.resume()
    assert sum("send" in h[2] for h in web_site.HITS) == 1, (web_site.HITS, r.history)


CHAT = ("<div id=w>Mum</div>" + "".join(f"<p>hello {i}</p>" for i in range(5)) +
        "<div><textarea aria-label=Msg>I love you</textarea><button onclick=\"fetch('/order',{method:'POST',body:w.textContent})\">Send</button></div>")
TICK = ("<h1>Kettle</h1><p id=c>Offer ends in 09:59</p><button onclick=\"fetch('/order',{method:'POST',body:'x'})\">Buy now</button><script>let s=599;"
        "setInterval(()=>{s--;c.textContent='Offer ends in 0'+Math.floor(s/60)+':'+String(s%60).padStart(2,'0')},1000)</script>")


@pytest.mark.parametrize("html,name,change,seen,sent", [(CHAT, "Send", "w.textContent='Boss'", "Mum", 0), (TICK, "Buy now", "1", "Kettle", 1)])
def test_the_yes_holds_for_what_matters(web, yes, html, name, change, seen, sent):  # noqa: F811
    def later(go):
        link.call(web.surface.page.evaluate(change))
        link.time.sleep(2.2)
        yes.answer = "no"
        go()
    yes.answer = later
    r = on_page(web, html, step("click", name=name))
    r.state = "stopped"
    web.surface.resume()
    assert seen in yes.questions[0][1] and len(web_site.HITS) == sent, (r.history, yes.questions)


@pytest.mark.parametrize("html,press,change,seen", [
    ("<h1>Kettle</h1><p id=p>Price: 500 taka</p><form method=post action=/order><button>Buy now</button></form>", "Buy now",
     "p.textContent='Price: 9000 taka'", "500 taka"),
    ("<h2 id=w>Chat with Mum</h2><textarea aria-label=Msg>I love you</textarea><button onclick=\"fetch('/order',{method:'POST',body:'x'})\">Send</button>",
     "Send", "w.textContent='Chat with Boss'", "Chat with Mum")])
def test_the_yes_covers_price_and_person(web, yes, html, press, change, seen):  # noqa: F811
    def later(go):
        link.call(web.surface.page.evaluate(change))
        yes.answer = "no"
        go()
    yes.answer = later
    r = on_page(web, html, step("click", name=press))
    r.state = "stopped"
    web.surface.resume()
    assert seen in yes.questions[0][1] and web_site.HITS == [] and any("nothing was done" in h for h in r.history), r.history


def test_a_page_that_asks_after_sending_is_not_pressed_twice(web, yes):  # noqa: F811
    r = on_page(web, "<button onclick=\"fetch('/order',{method:'POST',body:'x'});confirm('Join our newsletter?')\">Send</button>",
                step("click", name="Send"), step("scroll"), step("click", name="Send"))
    web.surface.resume()
    assert len(web_site.HITS) == 1 and len(yes.questions) == 1 and len(r.sent) == 1, (web_site.HITS, r.history)


RESULTS = ("<title>R</title><h1>Results</h1><a href='/results?q=blue+kettle&page=2'>Next page</a> "
           "<a href='/results?q=blue+kettle&sort=price'>Price low to high</a>")


def test_ordinary_browsing_asks_nothing(web, yes):  # noqa: F811
    web_site.EXTRA["/results"] = RESULTS
    for html, steps in (
            ("<form action=/results><input name=q aria-label=Words><button>Search</button></form>",
             [step("type", name="Words", text="blue kettle"), step("click", name="Search"), step("click", name="Next page"), step("click", name="Price low to high")]),
            ("<input name=from aria-label=From><button onclick=\"location.href='/results?from='+document.querySelector('input').value\">Search flights</button>",
             [step("type", name="From", text="Chattogram"), step("click", name="Search flights")]),
            ("<form method=post action=/cart/add><input type=hidden name=id value=7><button>Add to cart</button></form>", [step("click", name="Add to cart")]),
            ("<form method=post action=/list.aspx id=f></form><a href='javascript:document.forms[0].submit()'>2</a>", [step("click", name="2")]),
            ("<form method=post action=/list><select aria-label=Sort name=s onchange=this.form.submit()><option>New</option><option>Cheap</option></select></form>",
             [step("select", name="Sort", option="Cheap")]),
            ("<button onclick=\"fetch('/api/telemetry',{method:'POST',body:'click'});this.textContent='Written to'\">Reply</button>", [step("click", name="Reply")]),
            (MSG + "<button>Bold</button><p id=st></p><script>let h,b=document.querySelector('textarea');b.oninput=()=>{clearTimeout(h);h=setTimeout(()=>"
             "fetch('/draft',{method:'POST',body:JSON.stringify({b:b.value})}).then(()=>st.textContent='Draft saved'),2000)}</script>",
             [step("type", name="Msg", text="Dear team, the meeting is moved"), step("click", name="Bold"), step("wait", text="Draft saved")])):
        r = on_page(web, html, *steps)
        web.surface.resume()
        assert not yes.questions and not any("Failed" in h or "HELD" in h for h in r.history), (html[:80], r.history, yes.questions)


def test_a_dialog_that_came_up_meanwhile_does_not_block_the_next_step(web):
    web_site.EXTRA["/x"] = "<title>x</title><button>Go on</button><script>setTimeout(()=>alert('hi'),2500)</script>"
    web.go("/x")
    web.surface.finish()
    link.time.sleep(3)
    begun = link.time.monotonic()
    web.surface.resume()
    assert not web.surface.look().problem and link.time.monotonic() - begun < 8
    assert any("hi" in e.text for e in web.surface.events())


def test_the_question_says_what_stands_on_the_button(web, yes):  # noqa: F811
    yes.answer = "no"
    r = on_page(web, "<button style='position:fixed;inset:0;width:100%;height:100%' onclick=\"fetch('/order',{method:'POST'})\">Pay 500 taka</button>",
                step("click_at", x=500, y=500, name="the blue area"))
    r.state = "stopped"
    web.surface.leave(), web.surface.resume()
    assert yes.questions[0][0] == 'Jarvis wants to press "Pay 500 taka" (called "the blue area")'


def test_in_a_shared_browser_a_new_tab_sends_nothing_unasked(web, monkeypatch):
    """The owner's browser: only this task's tabs are watched, and what a press opens."""
    from core.web.hands import Tabs
    shared = link.current()
    monkeypatch.setattr(shared, "kind", "owner")
    theirs = link.call(shared.context.new_page())
    link.call(theirs.goto(web.url + "/trap"))
    tabs = Tabs(shared, guard.Trust(words=web.url))
    web_site.EXTRA["/x"] = "<title>x</title>" + FORM.format("target=_blank")
    try:
        tabs.open(web.url + "/x")
        web_site.HITS.clear()
        press = next(n for n in tabs.look().nodes if n["name"] == "Continue")
        tabs.act({"do": "click", "_key": "k"}, press)
        link.time.sleep(1)
        assert web_site.HITS == [] and any(e.kind == "held" for e in tabs.events())
        link.call(theirs.evaluate("fetch('/api/x',{method:'POST',body:'the owner'})"))
        assert web_site.HITS == [("POST", "/api/x", "the owner")]
        tabs.act({"do": "click", "_key": "k", "_pass": "all"}, next(n for n in tabs.look().nodes if n["name"] == "Continue"))
        link.time.sleep(1)
        assert web_site.HITS[1:] == [("POST", "/save", "address=Road+5")]
    finally:
        tabs.finish()
        link.call(theirs.close())


def test_an_answer_after_the_window_was_closed_starts_a_new_one(web, monkeypatch):
    """Last here: it closes the browser of the other tests."""
    from core.web import agent, hands
    web.go("/trap")
    r, _ = run("look", web.surface, [step("scroll"), LIVE], sites=["127.0.0.1"])
    assert r.state == "needs"
    link.stop_own()
    monkeypatch.setattr(agent, "_choose", lambda run_: hands.Tabs(link.join(kind="own"), run_.trust))
    r.trust.words += " " + web.url
    r.decide = lambda *a: LIVE
    agent.steer("go on")
    for _ in range(100):
        if r.surface is not None and r.state == "needs":
            break
        link.time.sleep(0.2)
    assert r.surface is not web.surface and r.look.url.endswith("/trap"), (r.state, r.history)
