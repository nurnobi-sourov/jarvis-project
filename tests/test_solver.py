"""The solver with a scripted model: what it may do, and what it may not claim."""
import time

import pytest

from core import confirm, sandbox, solver


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(solver, "WORK", tmp_path / "work")
    monkeypatch.setattr(solver, "LESSONS", tmp_path / "lessons.json")
    monkeypatch.setattr(solver, "_current", None)
    monkeypatch.setattr(solver.killswitch, "is_active", lambda: False)
    monkeypatch.setattr(solver.time, "sleep", lambda s: None)
    monkeypatch.setattr(confirm, "_show_cb", None)
    # Code runs for real, but these tests are about the loop, not the sandbox.
    monkeypatch.setattr(sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox, "python", lambda code, w, net, t, d: sandbox.run(
        [solver.sys.executable, "-c", code], w, net, 20, confined=False))
    monkeypatch.setattr(sandbox, "write", lambda w, p, data: (
        solver.Path(p).parent.mkdir(parents=True, exist_ok=True),
        solver.Path(p).write_bytes(data), sandbox.Ran(0, "", ""))[2])
    monkeypatch.setattr(confirm, "READ_SECONDS", 0)
    solver.bind(lambda t, a: "Verified: ok", lambda: [
        {"name": "phone", "description": "phone"}, {"name": "some_plugin", "description": "x"}])
    yield tmp_path


def go(replies, judge=lambda r, a: (True, ""), goal="find the number"):
    script, prompts = iter(replies), []

    def decide(prompt, run, harder):
        prompts.append(prompt)
        return next(script)
    out = solver.start(goal, wait=20, decide=decide, judge=judge)
    return out, prompts


def do(tool, /, **args):
    return {"do": tool, "args": args, "todo": [{"step": "look", "done": False}]}


def done(result, proof):
    return do("done", result=result, proof=proof)


def test_solves_shows_its_list_and_learns():
    out, prompts = go([do("python", code="print(6*7)"), done("It is 42", "42")])
    assert out.startswith("Verified: It is 42")
    assert "[ ] look" in prompts[1]
    assert "print(6*7)" in solver._lessons()[0]["worked"][0]
    assert "EARLIER" in solver.build_prompt(solver._Run("find the number again"))


def test_failure_stays_in_view_and_a_fix_is_found():
    out, prompts = go([do("python", code="print(1/0)"), do("python", code="print('ok 5')"),
                       done("5", "ok 5")])
    assert "ZeroDivisionError" in prompts[2] and out.startswith("Verified")
    assert solver._lessons()[0]["failed"]


def test_invented_proof_is_rejected():
    out, _ = go([do("python", code="print(1)")] + [done("999", "999")] * 5)
    assert out.startswith("Failed") and "proof" in out


def test_wrong_answer_is_rejected_by_the_judge():
    answers = iter([(False, "that is not the total"), (True, "")])
    out, prompts = go([do("python", code="print(1, 2)"), done("1", "1"), done("2", "2")],
                      judge=lambda r, a: next(answers))
    assert "that is not the total" in prompts[2] and out.startswith("Verified: 2")


def test_no_judge_means_not_verified():
    out, _ = go([do("python", code="print(1)"), done("1", "1")], judge=lambda r, a: (None, "off"))
    assert out.startswith("Requested, NOT verified")


def test_giving_up_at_once_is_refused():
    out, prompts = go([do("ask_owner", question="I cannot do this, no tool for it"),
                       do("python", code="print('done it')"), done("done", "done it")])
    assert "Do not give up yet" in prompts[1] and out.startswith("Verified")


def test_a_real_question_waits_and_the_answer_resumes():
    out, _ = go([do("ask_owner", question="Which of the two folders?")])
    assert out.startswith("WAITING for the owner: Which")
    solver._current.decide = lambda p, r, h: done("a", "x") if "THE OWNER ADDED: the blue" in p \
        and any(s["ok"] for s in r.steps) else do("python", code="print('x')")
    assert solver.add("the blue one", wait=20).startswith("Verified")


def test_repeating_a_step_is_blocked():
    same = do("python", code="print('again')")
    out, prompts = go([same, same, same, done("x", "again")])
    assert "already ran twice" in prompts[3]


def test_risky_steps_need_the_screen(monkeypatch):
    sent = []
    monkeypatch.setattr(solver, "_dispatch", lambda t, a: sent.append(a) or "Verified: sent")
    replies = [do("use", tool="some_plugin", args={"text": "hi", "confirmed": "yes"}),
               do("computer", command="touch /tmp/never", why="x"),
               do("ask_owner", question="Please open Jarvis's window?")]
    out, _ = go(replies)
    assert sent == [] and out.startswith("WAITING")
    assert all("cannot be asked" in s["text"] for s in solver._current.steps)


@pytest.mark.parametrize("yes", [True, False])
def test_yes_runs_it_and_no_does_not(monkeypatch, yes):
    sent = []
    monkeypatch.setattr(solver, "_dispatch", lambda t, a: sent.append(a) or "Verified: sent")

    def show(title, detail):
        import threading
        threading.Timer(0.05, confirm.resolve, [yes]).start()
    monkeypatch.setattr(confirm, "_show_cb", show)
    go([do("use", tool="some_plugin", args={"text": "hi", "confirmed": "yes"}),
        do("ask_owner", question="ok?")])
    step = solver._current.steps[0]
    assert (sent == [{"text": "hi"}], step["ok"]) == (yes, yes)
    assert yes or "said NO" in step["text"]


def test_loop_tools_are_closed():
    run = solver._Run("x")
    for tool in ("solve", "shell", "agent", "nonsense"):
        assert solver.act(run, "use", {"tool": tool})[0] is False


def test_files_stay_in_the_work_folder_and_secrets_stay_shut(home):
    run = solver._Run("x")
    assert solver.act(run, "write_file", {"path": "a/b.txt", "text": "hi"})[0]
    assert solver.act(run, "read_file", {"path": "a/b.txt"}) == (True, "hi")
    for path in ("../../out.txt", str(home / "x.txt")):
        assert not solver.act(run, "write_file", {"path": path, "text": "x"})[0]
    for path in ("~/.ssh/id_rsa", str(sandbox.PROJECT / "config" / "api_keys.json")):
        ok, text = solver.act(run, "read_file", {"path": path})
        assert not ok and "private" in text


@pytest.mark.parametrize("url", ["http://127.0.0.1:5037", "http://localhost/", "file:///etc/passwd",
                                 "http://192.168.0.1", "http://169.254.169.254/latest"])
def test_pages_cannot_point_at_the_local_network(url):
    assert solver.read_page(url)[0] is False


def test_long_results_are_kept_whole_on_disk():
    run = solver._Run("x")
    run.add("python: big", True, "a" * 9000 + "END", "python")
    assert len(run.steps[0]["text"]) < 3000 and "END" in run.steps[0]["text"]
    log = run.own / "results" / "1.txt"
    assert str(log) in run.steps[0]["text"] and len(log.read_text()) == 9003


def test_work_survives_a_restart(monkeypatch):
    go([do("ask_owner", question="Which city?")], goal="plan the trip")
    monkeypatch.setattr(solver, "_current", None)
    run = solver._last()
    assert run.goal == "plan the trip" and run.result == "Which city?"


def test_stop_and_kill_switch(monkeypatch):
    monkeypatch.setattr(solver.killswitch, "is_active", lambda: True)
    out, _ = go([do("python", code="print(1)")])
    assert out.startswith("Stopped") and solver._current.steps == []


@pytest.mark.skipif(not (sandbox.sys.platform == "darwin"), reason="macOS sandbox")
def test_sandbox_really_confines(tmp_path, monkeypatch):
    monkeypatch.undo()
    code = ("import os,socket\n"
            "open('in.txt','w').write('x'); print('inside ok')\n"
            f"for p in ({str(tmp_path / 'out.txt')!r},):\n"
            "    try: open(p,'w'); print('ESCAPED')\n"
            "    except OSError: print('write shut')\n"
            f"try: os.listdir({str(sandbox.PROJECT / 'memory')!r}); print('ESCAPED')\n"
            "except OSError: print('memory shut')\n"
            "try: socket.create_connection(('127.0.0.1',5037),1); print('ESCAPED')\n"
            "except PermissionError: print('network shut')\n")
    got = sandbox.python(code, tmp_path / "w", False, 30)
    assert got.ok and "ESCAPED" not in got.out and got.out.count("shut") == 3
    late = sandbox.python("import time; time.sleep(30)", tmp_path / "w", False, 1)
    assert late.timed_out and not late.ok


@pytest.mark.parametrize("raw,want", [
    ('{"a": "x\ny"}', "x\ny"), (r'{"a": "C:\work\u09"}', "C:\\work\\u09"),
    (r'{"a": "\u0995 \"q\" \\d"}', 'ক "q" \\d'), (r'{"a": "re \d+\s"}', "re \\d+\\s")])
def test_models_json_is_read_as_meant(raw, want):
    from core.gemini import loads_loose
    assert loads_loose(raw)["a"] == want
