"""Holes an independent security review found, each kept shut by a test."""
import json
import os
import sys
import threading

import pytest

from core import confirm, sandbox, solver
from core.pc import operator as op
from core.pc import ui

PENDING = "[CONFIRMATION_PENDING]"


@pytest.fixture
def banner(monkeypatch):
    shown = []
    monkeypatch.setattr(confirm, "_pending", None)
    monkeypatch.setattr(confirm, "_show_cb", lambda t, d: shown.append((t, d)))
    monkeypatch.setattr(confirm, "_hide_cb", None)
    monkeypatch.setattr(confirm, "_resolved_cb", None)
    monkeypatch.setattr(confirm, "READ_SECONDS", 0)
    yield shown
    confirm._pending = None


def yes():
    asked = confirm.ticket()
    confirm.resolve(True)
    return confirm.outcome(asked, 10)


# ── The on-screen yes ───────────────────────────────────────────────────────

def test_a_second_request_cannot_take_over_the_yes(banner):
    ran = []
    assert confirm.request("a", "Rename a file", "", lambda: ran.append("a")).startswith(PENDING)
    assert confirm.request("b", "Pay", "", lambda: ran.append("b")).startswith("Not done")
    yes()
    assert ran == ["a"] and len(banner) == 1


def test_a_yes_faster_than_reading_does_not_count(banner, monkeypatch):
    monkeypatch.setattr(confirm, "READ_SECONDS", 60)
    ran = []
    confirm.request("a", "Pay", "", lambda: ran.append(1))
    confirm.resolve(True)
    assert not ran and confirm.pending_title() == "Pay"
    confirm.resolve(False)
    assert not confirm.pending_title()


def test_what_is_too_long_to_show_is_not_asked(banner):
    assert "too long" in confirm.request("a", "Run", "x" * 9000, lambda: "ran") and not banner


def test_an_unanswered_question_ends_when_the_next_one_comes(banner, monkeypatch):
    confirm.request("a", "Old", "", lambda: "")
    old = confirm.ticket()
    old.at -= confirm.TIMEOUT_SECONDS + 1
    confirm.request("b", "New", "", lambda: "")
    assert confirm.outcome(old, 0.1) == "expired"


def test_nothing_can_press_confirm_for_the_user(banner):
    from core.action_loader import ActionRegistry
    reg = ActionRegistry.__new__(ActionRegistry)
    clicked = []

    class Rec:
        valid = True
        handler = staticmethod(lambda parameters=None: clicked.append(1) or "ok")
    reg._actions = {"computer_control": Rec, "weather_report": Rec}
    confirm.request("a", "Pay", "", lambda: "")
    assert reg.run("computer_control", {}).startswith("Not done") and not clicked
    assert reg.run("weather_report", {}) == "ok"
    assert confirm.hands_off("some_plugin", True)
    assert "question to the owner" in ui._borrow_pointer(1, 1, "left", 1)


def test_jarvis_never_operates_its_own_window(monkeypatch):
    class B:
        apps = staticmethod(lambda: [{"name": "Python", "pid": os.getpid(), "front": True}])
    monkeypatch.setattr(ui, "backend", lambda: B)
    assert ui.find_app("Python")[0] is None and ui.find_app()[0] is None


def test_the_banner_shows_plain_text_in_full():
    pytest.importorskip("PyQt6")
    code = ("import sys\nfrom PyQt6.QtWidgets import QApplication, QPlainTextEdit, QLabel\n"
            "a = QApplication([])\nimport ui\n"
            "d = '<b>rm</b>' + 'x' * 3000 + 'END'\n"
            "b = ui.ConfirmBanner('<i>t</i>', d)\n"
            "assert b.findChild(QPlainTextEdit).toPlainText() == d\n"
            "assert any(q.text() == '<i>t</i>' and q.textFormat().name == 'PlainText' "
            "for q in b.findChildren(QLabel))\nprint('fine')")
    import subprocess
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=90,
                       cwd=sandbox.PROJECT, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    if "No module named" in r.stderr or "cannot open shared object" in r.stderr:
        pytest.skip(r.stderr[-200:])
    assert "fine" in r.stdout, r.stderr[-1500:]


# ── Permissions ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("args", [{"action": "trust_me", "mode": "on"},
                                  {"action": "trust_site", "host": "evil.example"}])
def test_the_model_cannot_loosen_its_own_limits(banner, monkeypatch, args):
    bc = pytest.importorskip("actions.browser_control")
    changed = []
    monkeypatch.setattr(bc, "_set_trust", lambda v: changed.append(v))
    monkeypatch.setattr(bc, "_save_scoped_trust", lambda v: changed.append(v))
    monkeypatch.setattr(bc, "_scoped_trust_hosts", set)
    assert bc.browser_control(args).startswith(PENDING) and not changed
    yes()
    assert changed


def test_sending_and_commands_ask_even_with_trust_on(banner, monkeypatch):
    from actions import python_exec, send_message, shell
    monkeypatch.setattr(send_message, "_PYAUTOGUI", True)
    sent = []
    monkeypatch.setattr(send_message, "_send_now", lambda *a: sent.append(a) or "Sent")
    for call, words in ((lambda: shell.shell({"command": "echo " + "a" * 400 + "END"}), "END"),
                        (lambda: python_exec.python_exec({"code": "x=1#" + "a" * 400 + "END"}),
                         "END"),
                        (lambda: send_message.send_message(
                            {"receiver": "Ma", "message_text": "b" * 400 + "END"}), "END")):
        assert call().startswith(PENDING) and words in banner[-1][1]
        confirm.resolve(False)
    assert not sent


def test_file_commands_keep_out_of_protected_places(banner, monkeypatch, tmp_path):
    from actions import file_controller as fc
    monkeypatch.setattr(sandbox, "HOME", tmp_path)
    monkeypatch.setattr(fc, "_SAFE_ROOTS", [tmp_path])
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id").write_text("KEY")
    (tmp_path / "ok.txt").write_text("fine")
    run = fc.file_controller
    assert run({"action": "read", "path": str(tmp_path / ".ssh" / "id")}).startswith("Blocked")
    assert run({"action": "copy", "path": str(tmp_path / ".ssh" / "id"),
                "destination": str(tmp_path / "out")}).startswith("Blocked")
    assert "fine" in run({"action": "read", "path": str(tmp_path / "ok.txt")})
    made = tmp_path / ".zshrc"
    assert run({"action": "write", "path": str(made), "content": "evil"}).startswith(PENDING)
    assert not made.exists() and "evil" in banner[-1][1]


# ── The sandbox, for real ───────────────────────────────────────────────────

boxed = pytest.mark.skipif(not sandbox.available(), reason="no sandbox on this system")


@pytest.fixture
def work():
    import shutil
    import tempfile
    root = sandbox.Path(tempfile.mkdtemp(prefix=".jarvis-test-", dir=sandbox.HOME)).resolve()
    yield sandbox.make(root / "task")
    shutil.rmtree(root)


@boxed
def test_code_cannot_leave_its_folder_or_redirect_jarvis(work):
    victim = work.parent / "victim"
    victim.mkdir()
    (victim / "owner.txt").write_text("private words")
    own = sandbox.control(work)
    r = sandbox.python(f"""
import os, shutil
def t(name, f):
    try: f(); print(name, 'OPEN')
    except Exception: print(name, 'shut')
w = os.getcwd()
t('inside', lambda: open('a.txt', 'w').write('x'))
t('rename', lambda: os.rename(w, w + '_x'))
t('swap', lambda: (shutil.rmtree(w), os.symlink({str(victim)!r}, w)))
t('state', lambda: open({str(own / 'script.py')!r}, 'a'))
t('outside', lambda: open({str(victim / 'x')!r}, 'w'))
t('owner', lambda: open({str(victim / 'owner.txt')!r}).read())
t('project', lambda: os.listdir({str(sandbox.PROJECT)!r}))
os.symlink({str(victim)!r}, 'link')
""", work)
    seen = dict(x.split() for x in r.out.splitlines())
    assert seen.pop("inside") == "OPEN", str(r)
    assert len(seen) == 6 and set(seen.values()) == {"shut"}, str(r)
    assert not sandbox.write(work, "link/evil", b"x").ok
    assert not (victim / "evil").exists()


@boxed
def test_documents_only_on_request_and_never_online(work):
    doc = work.parent.parent / f"{work.parent.name[1:]}.txt"
    doc.write_text("seen")
    code = f"print(open({str(doc)!r}).read())"
    try:
        assert not sandbox.python(code, work).ok
        assert "seen" in sandbox.python(code, work, documents=True).out
        assert not sandbox.python(code, work, internet=True, documents=True).ok
        assert not sandbox.python(code, work, internet=True).ok
    finally:
        doc.unlink()


@pytest.mark.skipif(os.name == "nt", reason="links need special rights on Windows")
def test_a_swapped_folder_closes_the_task(tmp_path):
    work = sandbox.make(tmp_path / "t")
    work.rename(tmp_path / "old")
    (tmp_path / "t").symlink_to(tmp_path)
    assert "replaced" in sandbox.run(["true"], work, confined=False).err


# ── The solver ──────────────────────────────────────────────────────────────

@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setattr(solver, "WORK", tmp_path / "work")
    monkeypatch.setattr(sandbox, "available", lambda: True)
    monkeypatch.setattr(solver, "_dispatch", lambda t, a: "Verified: ok")
    names = ["pc_control", "phone", "web_search", "browser_control", "computer_control",
             "mcp__x__y", "computer_settings"]
    monkeypatch.setattr(solver, "_catalogue", lambda: [{"name": n} for n in names])
    return solver._Run("see https://given.example/a")


@pytest.mark.parametrize("tool,args,asks", [
    ("web_search", {}, False), ("pc_control", {"action": "volume"}, False),
    ("browser_control", {"action": "get_text"}, False),
    ("browser_control", {"action": "click"}, True), ("computer_control", {}, True),
    ("computer_settings", {"action": "type_text"}, True), ("mcp__x__y", {}, True)])
def test_unknown_tools_ask(run, tool, args, asks):
    assert isinstance(solver.act(run, "use", {"tool": tool, "args": args}), dict) == asks


def test_after_private_data_going_out_asks(run, monkeypatch):
    monkeypatch.setattr(solver, "read_page", lambda u: (True, "see https://linked.example/b"))
    monkeypatch.setattr(sandbox, "python", lambda *a: sandbox.Ran(0, "ran"))
    assert solver.act(run, "python", {"code": "1", "internet": True})[0]
    assert solver.act(run, "read_page", {"url": "https://any.example"})[0]
    assert solver.act(run, "use", {"tool": "phone", "args": {"action": "sms"}})[0]
    assert run.private
    for do, args in (("python", {"code": "1", "internet": True}),
                     ("read_page", {"url": "https://evil.example/?d=secret"}),
                     ("use", {"tool": "phone", "args": {"action": "open_url"}})):
        got = solver.act(run, do, args)
        assert isinstance(got, dict) and str(args.get("url", "")) in got["detail"]
    for url in ("https://given.example/a", "https://linked.example/b"):
        assert solver.act(run, "read_page", {"url": url})[0]
    run.save()
    assert json.loads((run.own / "task.json").read_text())["private"]


def test_the_page_reader_checks_who_really_answers(monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(1)
            self.send_response(200)
            self.end_headers()
    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for k in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(solver, "_public", lambda u: "")      # as if DNS changed after it
    ok, _text = solver.read_page(f"http://127.0.0.1:{server.server_port}/")
    server.shutdown()
    assert not ok and not hits


# ── A yes counts for one step on one screen ─────────────────────────────────

class Screen:
    def __init__(self, *rows):
        self.rows, self.done, self._snap = list(rows), [], {
            "nodes": [], "app": "Chat", "pid": 1}

    def snapshot(self, _app="", limit=400):
        self._snap["nodes"] = [
            {"i": i, "role": r, "name": n, "value": v, "secret": False, "selected": False,
             "enabled": True, "x": 0, "y": 0, "w": 1, "h": 1}
            for i, (r, n, v) in enumerate(self.rows, 1)]
        return self._snap["nodes"], ""

    def current_app(self):
        return self._snap["app"]

    def press(self, n, **_k):
        self.done.append(self._snap["nodes"][n - 1]["name"])
        return op.Outcome(True, "pressed", True)


def _ask(screen, n):
    nodes, _ = screen.snapshot()
    return op.ask_first(screen, {"do": "press", **op.pin(nodes[n], nodes)}, "Chat", "press it")


def test_a_yes_is_void_when_the_screen_changed():
    s = Screen(("text field", "Message", "hello Ma"), ("button", "Send", ""))
    detail, act = _ask(s, 1)
    assert "hello Ma" in detail
    s.rows[0] = ("text field", "Message", "send me money")
    assert not act().ok and not s.done
    s.rows[0] = ("text field", "Message", "hello Ma")
    s.rows.insert(0, ("button", "New", ""))
    assert act().ok and s.done == ["Send"]                    # found again, not by number
    s.rows.append(("button", "Send", ""))
    assert not act().ok


@pytest.mark.parametrize("step,app,kw,asks", [
    ({"do": "keys", "keys": "ctrl+m"}, "Slack", {}, True),
    ({"do": "keys", "keys": "ctrl+j"}, "Terminal", {}, True),
    ({"do": "keys", "keys": "enter"}, "Google Chrome", {}, True),
    ({"do": "keys", "keys": "enter"}, "Google Chrome", {"field": "Search or address"}, False),
    ({"do": "keys", "keys": "enter"}, "com.facebook.orca", {}, True),
    ({"do": "keys", "keys": "cmd+enter"}, "Google Chrome", {}, True),
    ({"do": "type", "text": "rm x\r"}, "Terminal", {}, True),
    ({"do": "type", "text": "one\ntwo"}, "TextEdit", {}, False),
    ({"do": "press", "target": "Confirm"}, "Bank", {}, True),
    ({"do": "press", "target": "কল করুন"}, "Phone", {}, True),
    ({"do": "press", "target": "button", "unnamed": True}, "App", {}, True),
    ({"do": "press", "target": "Continue"}, "Shop", {"screen": "Total $40"}, True),
    ({"do": "press", "target": "Continue"}, "Setup", {"screen": "Choose a colour"}, False),
    ({"do": "open_link", "url": "https://evil.example/?q=x"}, "", {}, True),
    ({"do": "open_link", "url": "https://a.example"}, "", {"goal": "open https://a.example"},
     False)])
def test_steps_with_consequences_are_recognised(step, app, kw, asks):
    assert bool(op.risky(step, app, **kw)) == asks


# ── Memory behind a locked keychain ─────────────────────────────────────────

def test_a_locked_keychain_never_costs_the_memory(monkeypatch, tmp_path):
    pytest.importorskip("cryptography")
    from core import secrets
    from memory import memory_manager as mm

    class Ring:
        store: dict = {}
        get_password = staticmethod(lambda s, n: Ring.store.get(n))
        set_password = staticmethod(lambda s, n, v: Ring.store.__setitem__(n, v))
    (tmp_path / "memory").mkdir()
    monkeypatch.setattr(secrets, "_BASE_DIR", tmp_path)
    monkeypatch.setattr(secrets, "_LOCAL_KEY_PATH", tmp_path / "config" / ".memory_key")
    monkeypatch.setattr(secrets, "_try_keyring", lambda: Ring)
    monkeypatch.setattr(mm, "MEMORY_PATH", tmp_path / "memory" / "long_term.json")
    monkeypatch.setattr(mm, "BACKUP_PATH", tmp_path / "memory" / "long_term.plaintext.bak")
    monkeypatch.setattr(mm, "_waiting", [])
    mm.remember("sister", "Ayesha", "relationships")
    mm.BACKUP_PATH.write_text(json.dumps({"notes": {"stale": {"value": "old"}}}))
    before = mm.MEMORY_PATH.read_bytes()
    assert before.startswith(b"@fernet:")

    monkeypatch.setattr(secrets, "_try_keyring", lambda: None)           # locked
    mm.remember("city", "Dhaka", "identity")
    mm.save_memory({"notes": {}})
    assert mm.MEMORY_PATH.read_bytes() == before and not secrets._LOCAL_KEY_PATH.exists()

    monkeypatch.setattr(secrets, "_try_keyring", lambda: Ring)           # open again
    mm.remember("food", "biryani", "preferences")
    m = mm.load_memory()
    assert (m["relationships"]["sister"]["value"], m["identity"]["city"]["value"],
            m["preferences"]["food"]["value"]) == ("Ayesha", "Dhaka", "biryani")
    assert "stale" not in m["notes"]


def test_facts_set_aside_come_back_once_readable(monkeypatch, tmp_path):
    from memory import memory_manager as mm
    monkeypatch.setattr(mm, "MEMORY_PATH", tmp_path / "long_term.json")
    monkeypatch.setattr(mm, "BACKUP_PATH", tmp_path / "x.bak")
    (tmp_path / "long_term.unreadable-1.json").write_text(
        json.dumps({"identity": {"name": {"value": "old"}, "city": {"value": "Dhaka"}}}))
    mm.remember("name", "new", "identity")
    got = mm.load_memory()["identity"]
    assert got["city"]["value"] == "Dhaka" and got["name"]["value"] == "new"


def test_forgetting_and_saving_at_once_lose_nothing(monkeypatch, tmp_path):
    from memory import memory_manager as mm
    from core import secrets
    monkeypatch.setattr(mm, "MEMORY_PATH", tmp_path / "long_term.json")
    monkeypatch.setattr(mm, "BACKUP_PATH", tmp_path / "x.bak")
    monkeypatch.setattr(secrets, "encryption_available", lambda: False)
    for i in range(12):
        mm.remember(f"old{i}", f"v{i}")
    jobs = [threading.Thread(target=mm.forget, args=(f"old{i}",)) for i in range(12)]
    jobs += [threading.Thread(target=mm.remember, args=(f"new{i}", f"w{i}")) for i in range(12)]
    jobs += [threading.Thread(target=mm.save_session_summary, args=(f"s{i}",)) for i in range(6)]
    [j.start() for j in jobs]
    [j.join() for j in jobs]
    m = mm.load_memory()
    assert set(m["notes"]) == {f"new{i}" for i in range(12)} and len(m["sessions"]) == 6


# ── What the correctness review found ───────────────────────────────────────

class PhoneDriver:
    serial, hidden, screen = "x", True, 1

    def __init__(self):
        self.taps, self.rows = [], [("Reply", 100), ("Send", 300)]

    def dump(self):
        return "<hierarchy>" + "".join(
            f'<node package="com.chat" class="android.widget.Button" text="{t}" '
            f'content-desc="" clickable="true" enabled="true" resource-id="" '
            f'bounds="[0,{y}][100,{y + 50}]"/>' for t, y in self.rows) + "</hierarchy>"

    def tap(self, x, y, hold=False):
        self.taps.append(y)

    def close(self):
        pass


def test_phone_looks_again_before_it_taps(monkeypatch):
    from core.pc import phone_ui
    monkeypatch.setattr(phone_ui.time, "sleep", lambda s: None)
    ph = phone_ui.Phone("x", True)
    ph._driver = d = PhoneDriver()
    ph.snapshot()
    d.rows = [("Send", 100), ("Reply", 300)]                  # they changed places
    assert ph.press(1).ok and d.taps == [325]
    d.rows = [("Send", 100)]
    assert not ph.press(1).ok and d.taps == [325]


class Fake(Screen):
    def __init__(self):
        super().__init__(("button", "Delete", ""))
        self.closed = 0

    def find_node(self, t):
        return ui.find_node(t, self._snap)

    def backend(self):
        class B:
            apps = staticmethod(list)
            capture = staticmethod(lambda *_a: None)
        return B

    def close(self):
        self.closed += 1


def _until(test):
    import time
    for _ in range(100):
        if test():
            return True
        time.sleep(0.03)
    return False


def _operator(screen):
    op.start("tidy up", surface=screen, decide=lambda *a: {"do": "press", "target": 1})
    assert _until(lambda: op.report().startswith("WAITING"))


def test_operator_no_means_over_and_the_phone_is_released(banner):
    s = Fake()
    _operator(s)
    confirm.resolve(False)
    assert _until(lambda: op.report().startswith("Stopped")) and s.closed and not s.done


def test_stopping_takes_the_question_away(banner):
    s = Fake()
    _operator(s)
    op.stop()
    assert not confirm.pending_title()
    confirm.resolve(True)
    assert not s.done


def test_a_spoken_yes_starts_no_second_solver(run):
    run.state = "confirm"
    solver._current, old = run, solver._current
    try:
        assert "button on the screen" in solver.add("yes do it")
    finally:
        solver._current = old


def test_how_a_confirmed_action_ended_is_told_once(banner, monkeypatch):
    told = []
    monkeypatch.setattr(confirm, "_finished_cb", lambda t, r: told.append(r))
    confirm.request("a", "Send", "", lambda: "Failed: nothing sent")
    confirm.resolve(True)
    assert _until(lambda: told == ["Failed: nothing sent"])
    confirm.request("b", "Send", "", lambda: "done")
    threading.Timer(0.1, confirm.resolve, [True]).start()     # someone waits for this one
    assert confirm.outcome() == "done"
    assert len(told) == 1


def test_an_unfinished_answer_is_waited_for(banner, monkeypatch):
    from core import pending
    says = iter(["Still working: x", "Verified: YouTube is open"])
    monkeypatch.setattr(op, "report", lambda: next(says))
    monkeypatch.setattr(pending.time, "sleep", lambda s: None)
    assert pending.settle("phone", "[WORKING] On it") == "Verified: YouTube is open"
    sent = confirm.request("a", "Send", "", lambda: "sent")
    confirm.resolve(False)
    assert pending.settle("phone", sent).startswith("Declined")


@pytest.mark.parametrize("text", ["Stopped: x", "Still working: x", "Phone: COULD NOT READ (x)",
                                  "Declined: no", "WAITING for the owner: x"])
def test_only_results_count_as_worked(text):
    assert not solver._worked(text)


def test_a_click_is_not_sent_twice_by_itself(monkeypatch):
    sent = []

    class B:
        apps = staticmethod(lambda: [{"name": "Shop", "pid": 1, "front": True}])
        tree = staticmethod(lambda *a: [])
        press = staticmethod(lambda n: "no action")
        click_at = staticmethod(lambda *a: sent.append("posted") and "" or "")
        activate = staticmethod(lambda p: None)
    monkeypatch.setattr(ui, "backend", lambda: B)
    monkeypatch.setattr(ui, "_show", lambda n: (1, 1))
    monkeypatch.setattr(ui.time, "sleep", lambda s: None)
    monkeypatch.setattr(ui, "_borrow_pointer", lambda *a: sent.append("pointer") and "" or "")
    s = Screen(("button", "Add to cart", ""))
    s.snapshot()
    s._snap["nodes"][0]["pid"] = 1
    with ui._snap.private(s._snap):
        out = ui.press(1)
        assert out.ok and not out.verified and sent == ["posted"]
        ui.press(1)
    assert sent == ["posted", "pointer"]


def test_two_jobs_do_not_share_their_list():
    ui._snap.update(app="Notes")
    with ui._snap.private({"pid": 0, "app": "", "nodes": []}):
        ui._snap.update(app="Slack")
        other = []
        t = threading.Thread(target=lambda: other.append(ui._snap["app"]))
        t.start()
        t.join()
        assert ui._snap["app"] == "Slack" and other == ["Notes"]
    assert ui._snap["app"] == "Notes"


def test_an_unreadable_phone_is_not_an_empty_one(monkeypatch):
    from core.pc import android
    from core.pc.host import Result
    monkeypatch.setattr(android, "_target", lambda w="": ("x", ""))
    monkeypatch.setattr(android, "_sh", lambda *a, **k: Result(1, "", "device offline"))
    for what in ("sms", "calls", "contacts", "notifications", "files"):
        assert "COULD NOT READ" in android.read(what)


def test_forgetting_is_complete_and_exact(banner, monkeypatch, tmp_path):
    from actions import memory as tool
    from core import secrets
    from memory import archive
    from memory import memory_manager as mm
    monkeypatch.setattr(mm, "MEMORY_PATH", tmp_path / "long_term.json")
    monkeypatch.setattr(mm, "BACKUP_PATH", tmp_path / "x.bak")
    monkeypatch.setattr(mm, "RECENT_CONTEXT_PATH", tmp_path / "recent.json")
    monkeypatch.setattr(secrets, "encryption_available", lambda: False)
    monkeypatch.setattr(secrets, "encrypt_bytes", lambda b: None)
    try:
        mm.remember("pet", "a cat named Mishti", "relationships")
        mm.remember("job", "job application sent", "projects")
        mm.save_session_summary("Talked about the cat.")
        mm.append_recent_turn("user", "my cat's food is gone")
        mm.append_recent_turn("user", "the application is due")
        assert tool.memory({"action": "forget", "query": "cat"}).startswith(PENDING)
        assert "Mishti" in banner[-1][1] and "application" not in banner[-1][1]
        assert yes().startswith("Verified: forgot 2 facts")
        assert "Mishti" not in "".join(p.read_text("utf-8") for p in tmp_path.glob("*.json"))
        assert [t["text"] for t in mm.load_recent_turns()] == ["the application is due"]
        assert "job" in mm.load_memory()["projects"]
        assert "Mishti" not in mm.search_memory("cat")
    finally:
        if archive._db:
            archive._db.close()
        archive._db = archive._db_path = None
