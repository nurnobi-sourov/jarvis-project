"""See and operate any application, without taking the user's pointer.

For each action the least intrusive way that works is used, in this order:

1. the control's own accessibility action (no pointer, no focus change)
2. a click or key sent to that one application (no pointer)
3. the real pointer or keyboard, for a moment, then put back; only when the
   caller allows it, and the result says it happened

The cyan JARVIS cursor is drawn at the spot being worked on, so the user sees a
second cursor working next to their own.
"""
from __future__ import annotations

import importlib
import threading
import time
from contextlib import contextmanager

from core import agent_cursor
from core.pc import displays
from core.pc.host import MAC, WIN, Outcome, fail

class _Snap:
    """The last list of controls read out. Numbers refer to it, so a background
    job keeps its own: the user's "press 3" and the job's "press 3" are about
    different lists."""

    def __init__(self):
        self._shared: dict = {"pid": 0, "app": "", "nodes": []}
        self._own = threading.local()

    def _now(self) -> dict:
        return getattr(self._own, "snap", None) or self._shared

    def __getitem__(self, key):
        return self._now()[key]

    def update(self, **kw):
        self._now().update(kw)

    @contextmanager
    def private(self, snap: dict):
        old = getattr(self._own, "snap", None)
        self._own.snap = snap
        try:
            yield
        finally:
            self._own.snap = old


_snap = _Snap()
_unanswered: dict = {}                   # a click that changed nothing: control -> time


def backend():
    name = "ui_mac" if MAC else "ui_win" if WIN else "ui_linux"
    return importlib.import_module(f"core.pc.{name}")


def _own_pid() -> int:
    import os
    return os.getpid()


# ── Finding apps and windows ────────────────────────────────────────────────

def match(items: list[dict], want: str, *keys) -> list[dict]:
    w = want.lower().strip()
    for test in (lambda v: v == w, lambda v: v.startswith(w), lambda v: w in v):
        hit = [i for i in items if any(test(str(i.get(k) or "").lower()) for k in keys)]
        if hit:
            return hit
    return []


def find_app(name: str = "") -> tuple[dict | None, str]:
    b = backend()
    running = [a for a in b.apps() if a["pid"] != _own_pid()]   # never its own window
    if not name:
        a = next((x for x in running if x["front"]), None)
        return a, "no app is in front"
    hit = match(running, name, "name", "id")
    return (hit[0], "") if hit else \
        (None, f"'{name}' is not running. Running: " + ", ".join(a["name"] for a in running))


def _display_of(win: dict, screens: list[dict]) -> dict | None:
    cx, cy = win["x"] + win["width"] // 2, win["y"] + win["height"] // 2
    return next((d for d in screens if d["x"] <= cx < d["x"] + d["width"]
                 and d["y"] <= cy < d["y"] + d["height"]), None)


def windows() -> list[dict]:
    screens = displays.read().items
    out = backend().windows()
    for w in out:
        d = _display_of(w, screens)
        w["display"] = d["index"] if d else 0
    return out


def find_window(want: str = "") -> tuple[dict | None, str]:
    """A window by app name or part of its title; the front one by default."""
    all_ = [w for w in windows() if w["pid"] != _own_pid()]
    if not want:
        w = next((x for x in all_ if x["front"] and not x["minimized"]), None)
        return w, "no window is in front"
    hit = match(all_, want, "app") or match(all_, want, "title")
    hit.sort(key=lambda w: w["minimized"])
    return (hit[0], "") if hit else (None, f"no window matches '{want}'")


# ── Window control ──────────────────────────────────────────────────────────

SPOTS = {                                   # x, y, width, height as fractions
    "full": (0, 0, 1, 1), "left": (0, 0, .5, 1), "right": (.5, 0, .5, 1),
    "top": (0, 0, 1, .5), "bottom": (0, .5, 1, .5), "center": (.15, .1, .7, .8),
    "top_left": (0, 0, .5, .5), "top_right": (.5, 0, .5, .5),
    "bottom_left": (0, .5, .5, .5), "bottom_right": (.5, .5, .5, .5),
    "left_third": (0, 0, 1 / 3, 1), "middle_third": (1 / 3, 0, 1 / 3, 1),
    "right_third": (2 / 3, 0, 1 / 3, 1)}


def move_window(want: str, display=None, spot: str = "", x=None, y=None,
                width=None, height=None) -> Outcome:
    win, err = find_window(want)
    if not win:
        return fail(err)
    b = backend()
    screens = displays.read().items
    here = _display_of(win, screens) or (screens[0] if screens else None)
    dest = here
    if display not in (None, ""):
        dest, err = displays.find(display)
        if not dest:
            return fail(err)
    if win["minimized"]:
        b.window_do(win, "restore")
        time.sleep(0.5)
    before = b.window_state(win)
    if spot:
        if spot not in SPOTS:
            return fail(f"unknown place '{spot}'. Known: {', '.join(SPOTS)}")
        fx, fy, fw, fh = SPOTS[spot]
        top = 30 if MAC else 0
        usable = dest["height"] - top
        x, y = dest["x"] + int(fx * dest["width"]), dest["y"] + top + int(fy * usable)
        width, height = int(fw * dest["width"]), int(fh * usable)
    elif x is None and y is None and width is None:
        if dest is here and display in (None, ""):
            return fail("say where: a display, a place such as left, or a size")
        # Same relative position, shrunk only if the new display is smaller.
        width = min(before["width"], dest["width"])
        height = min(before["height"], dest["height"])
        x = dest["x"] + min(max(0, before["x"] - here["x"]), dest["width"] - width)
        y = dest["y"] + min(max(0, before["y"] - here["y"]), dest["height"] - height)
    else:
        x = before["x"] if x is None else dest["x"] + int(x)
        y = before["y"] if y is None else dest["y"] + int(y)
        width, height = width and int(width), height and int(height)
    b.place_window(win, int(x), int(y), width, height)
    time.sleep(0.35)
    now = b.window_state(win)
    on = _display_of(now, screens) if now else None
    good = bool(on and on["index"] == dest["index"] and abs(now["x"] - x) <= 12
                and abs(now["y"] - y) <= 45
                and (not width or abs(now["width"] - width) <= 0.1 * width))
    from core.undo import push_undo
    push_undo(f"moved the {win['app']} window",
              lambda: (b.place_window(win, before["x"], before["y"], before["width"],
                                      before["height"]), "Window is back.")[1])
    size = f"{now['width']}x{now['height']}" if now else "unknown size"
    return Outcome(True, f"{win['app']} window is on display #{on['index'] if on else '?'} "
                   f"at {now.get('x')},{now.get('y')}, {size}", good)


def window_do(want: str, what: str) -> Outcome:
    win, err = find_window(want)
    if not win:
        return fail(err)
    b = backend()
    err = b.window_do(win, what)
    if err:
        return fail(err)
    time.sleep(0.6)
    label = f"{win['app']} window '{win['title'][:50]}'"
    if what == "focus":
        a, _ = find_app()
        return Outcome(True, f"{label} is in front", bool(a and a["pid"] == win["pid"]))
    now = b.window_state(win)
    good = {"minimize": bool(now.get("minimized")), "restore": now.get("minimized") is False,
            "close": not now, "fullscreen": bool(now)}[what]
    if what == "close" and not good:
        return Outcome(True, f"{label} is still open; it may be asking to save", False)
    word = {"minimize": "minimised", "restore": "restored", "close": "closed",
            "fullscreen": "switched full screen"}[what]
    return Outcome(True, f"{label} {word}", good)


def open_app(name: str, background: bool = False) -> Outcome:
    b = backend()
    err = b.open_app(name, background)
    if err:
        return fail(err)
    for _ in range(20):
        a, _ = find_app(name)
        if a:
            return Outcome(True, f"{a['name']} is running", True)
        time.sleep(0.4)
    return Outcome(True, f"asked the system to open {name}")


# ── Reading an app ──────────────────────────────────────────────────────────

def snapshot(app: str = "", limit: int = 400) -> tuple[list[dict], str]:
    """The app's controls, numbered from 1. The numbers stay valid until the
    next snapshot."""
    b = backend()
    err = b.ready()
    if err:
        return [], err
    a, err = find_app(app)
    if not a:
        return [], err
    nodes = b.tree(a["pid"], limit)
    for n, node in enumerate(nodes, 1):
        node["i"], node["pid"] = n, a["pid"]
    _snap.update(pid=a["pid"], app=a["name"], nodes=nodes)
    return nodes, ""


def current_app() -> str:
    return _snap["app"]


def line(n: dict) -> str:
    bits = [f"[{n['i']}] {n['role']}"]
    if n["name"]:
        bits.append(f"\"{n['name'][:90]}\"")
    if n["secret"]:
        bits.append("(password, hidden)")
    elif n["value"]:
        bits.append(f"= \"{n['value'][:90]}\"")
    if n["selected"]:
        bits.append("(selected)")
    if not n["enabled"]:
        bits.append("(disabled)")
    return " ".join(bits)


def signature(nodes: list[dict]) -> int:
    return hash(tuple((n["role"], n["name"], n["value"], n["selected"], n["enabled"])
                      for n in nodes))


def find_node(target, snap: dict | None = None) -> tuple[dict | None, str]:
    """A control of the last snapshot. An int is always a list number. Text is a
    name first ("9" is the key labelled 9) and a number only if nothing has it."""
    snap = snap or _snap
    nodes = snap["nodes"]
    text = str(target if target is not None else "").strip()
    numbered = isinstance(target, int) or text.startswith("[")
    text = text.strip("[]")
    if text.isdigit() and (numbered or not any(n["name"] == text for n in nodes)):
        n = int(text)
        return (nodes[n - 1], "") if 1 <= n <= len(nodes) else \
            (None, f"there is no control number {n}")
    if not text:
        return None, "say which control"
    hit = match([n for n in nodes if n["role"] != "text"], text, "name") or \
        match(nodes, text, "name", "value") or \
        [n for n in nodes if n["role"] == text.lower()]
    if not hit:
        return None, f"no control named '{text}' in {snap['app']}"
    exact = [n for n in hit if n["name"].lower() == text.lower()]
    pool = exact or hit
    if len({(n["role"], n["name"]) for n in pool}) > 1:
        return None, "several controls match: " + "; ".join(line(n) for n in pool[:8])
    return pool[0], ""


# ── Acting ──────────────────────────────────────────────────────────────────

def _show(node: dict) -> tuple[int, int]:
    x, y = node["x"] + node["w"] // 2, node["y"] + node["h"] // 2
    agent_cursor.move_to(x, y, 0.2)
    return x, y


def _changed(before: int, pid: int, tries: int = 5) -> bool:
    b = backend()
    for _ in range(tries):
        time.sleep(0.25)
        if signature(b.tree(pid, 400, 2.0)) != before:
            return True
    return False


def _borrow_pointer(x: int, y: int, button: str, count: int) -> str:
    """Click with the real pointer and put it straight back."""
    from core import confirm
    if confirm.pending_title():
        return "a question to the owner is on screen; nothing may click now"
    b = backend()
    home = b.pointer()
    try:
        if MAC:
            from actions.computer_control import _quartz_click
            if not _quartz_click(x, y, button, count):
                return "the click could not be sent"
            import Quartz as Q
            Q.CGWarpMouseCursorPosition(home)
            Q.CGAssociateMouseAndMouseCursorPosition(True)
        else:
            import pyautogui
            pyautogui.click(x, y, clicks=count, button=button)
            pyautogui.moveTo(*home)
        return ""
    except Exception as e:
        return str(e)[:150]


def press(target, app: str = "", allow_pointer: bool = True, button: str = "left",
          count: int = 1) -> Outcome:
    if app or not _snap["nodes"]:
        _nodes, err = snapshot(app)
        if err:
            return fail(err)
    node, err = find_node(target)
    if not node:
        return fail(err)
    if not node["enabled"]:
        return fail(f"{line(node)} is disabled")
    b, pid = backend(), node["pid"]
    before = signature(b.tree(pid, 400, 2.0))
    with agent_cursor.detached():
        x, y = _show(node)
        label = node["name"] or node["role"]
        if button == "left" and count == 1 and not b.press(node):
            return Outcome(True, f"pressed '{label}' in {_snap['app']}",
                           _changed(before, pid))
        # A click can work without anything visible changing (copy, like, add to
        # cart), so a second one is never sent on Jarvis's own account. Asked
        # again for the same control, it uses the real pointer.
        again = (pid, label, x, y, button, count)
        insisted = time.monotonic() - _unanswered.pop(again, -1e9) < 60
        if not insisted and not b.click_at(pid, x, y, button, count):
            if _changed(before, pid, 3):
                return Outcome(True, f"clicked '{label}' in {_snap['app']}", True)
            _unanswered[again] = time.monotonic()
            return Outcome(True, f"clicked '{label}' in {_snap['app']}, but nothing visible "
                           "changed. Check first; pressing it again uses the real pointer")
        if not allow_pointer:
            return fail(f"'{label}' only reacts to the real pointer")
        b.activate(pid)
        time.sleep(0.3)
        err = _borrow_pointer(x, y, button, count)
        if err:
            return fail(err)
        return Outcome(True, f"clicked '{label}' in {_snap['app']} (your pointer was "
                       "borrowed for a moment)", _changed(before, pid))


def set_text(target, text: str, app: str = "", submit: bool = False) -> Outcome:
    """Replace the content of a field, and read it back."""
    if app or not _snap["nodes"]:
        _nodes, err = snapshot(app)
        if err:
            return fail(err)
    node, err = find_node(target)
    if not node:
        return fail(err)
    b, pid = backend(), node["pid"]
    label = node["name"] or node["role"]
    if node["secret"]:
        return fail("that is a password field; the user should type it")
    want = " ".join(text.split())[:160]
    with agent_cursor.detached():
        _show(node)
        err = b.set_value(node, text)
        got = b.value_of(node)
        if err or got != want:
            b.focus(node)
            # Without the select-all, typing would add to the old text.
            err = b.key(pid, "cmd+a" if MAC else "ctrl+a") or b.type_text(pid, text)
            if err == "NEEDS_FOCUS":
                err = _type_focused(pid, node, text)
            time.sleep(0.3)
            got = b.value_of(node)
        if err:
            return fail(f"{label}: {err}")
        good = got == want
        if submit and good:
            press_key("enter", _snap["app"])
    return Outcome(True, f"'{label}' now contains \"{got[:80]}\"", good)


def _type_focused(pid: int, node: dict | None, text: str) -> str:
    """Last resort: bring the app forward and paste through the clipboard."""
    b = backend()
    b.activate(pid)
    time.sleep(0.4)
    if node:
        b.focus(node)
    try:
        import pyautogui
        import pyperclip
        old = pyperclip.paste()
        pyperclip.copy(text)
        mod = "command" if MAC else "ctrl"
        if node:
            pyautogui.hotkey(mod, "a")
        pyautogui.hotkey(mod, "v")
        time.sleep(0.3)
        pyperclip.copy(old)
        return ""
    except Exception as e:
        return str(e)[:150]


def type_text(text: str, app: str = "") -> Outcome:
    """Type where the app's caret is."""
    a, err = find_app(app)
    if not a:
        return fail(err)
    b = backend()
    before = signature(b.tree(a["pid"], 400, 2.0))
    err = b.type_text(a["pid"], text)
    if err == "NEEDS_FOCUS":
        err = _type_focused(a["pid"], None, text)
    return fail(err) if err else Outcome(
        True, f"typed {len(text)} characters into {a['name']}", _changed(before, a["pid"], 3))


def press_key(combo: str, app: str = "") -> Outcome:
    a, err = find_app(app)
    if not a:
        return fail(err)
    b = backend()
    err = b.key(a["pid"], combo)
    if err == "NEEDS_FOCUS":
        b.activate(a["pid"])
        time.sleep(0.3)
        try:
            import pyautogui
            pyautogui.hotkey(*[k.strip() for k in combo.lower().split("+")])
            err = ""
        except Exception as e:
            err = str(e)[:150]
    return fail(err) if err else Outcome(True, f"pressed {combo} in {a['name']}")


def menu(path: list[str], app: str = "") -> tuple[list[str], Outcome]:
    b = backend()
    err = b.ready()
    a, err2 = find_app(app)
    if err or not a:
        return [], fail(err or err2)
    names, err = b.menu(a["pid"], path)
    if err:
        extra = f". There are: {', '.join(names[:30])}" if names else ""
        return names, fail(err + extra)
    if names:
        return names, Outcome(True, f"{a['name']} menu {' > '.join(path) or 'bar'}: "
                              + ", ".join(names), True)
    return [], Outcome(True, f"chose {' > '.join(path)} in {a['name']}")


def scroll(direction: str, amount: int = 5, app: str = "") -> Outcome:
    win, err = find_window(app)
    if not win:
        return fail(err)
    b = backend()
    x, y = win["x"] + win["width"] // 2, win["y"] + win["height"] // 2
    lines = amount if direction == "up" else -amount
    with agent_cursor.detached():
        agent_cursor.move_to(x, y, 0.2)
        err = b.scroll(win["pid"], x, y, lines)
        if err == "NEEDS_POINTER":
            return press_key("pageup" if direction == "up" else "pagedown", win["app"])
    return fail(err) if err else Outcome(True, f"scrolled {direction} in {win['app']}")


def close() -> None:
    """Nothing to release on this computer; a phone surface has a hidden screen."""
