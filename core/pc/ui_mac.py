"""macOS backend for core.pc.ui: the Accessibility API plus per-process events.

Neither moves the user's pointer: AXPress and AXValue talk to the control
directly, and CGEventPostToPid delivers a click or a key to one application.
Needs the Accessibility permission for the program that runs Jarvis.
"""
from __future__ import annotations

import ctypes
import re
import time

import objc
from AppKit import (NSApplicationActivateIgnoringOtherApps, NSRunningApplication,
                    NSWorkspace)
from Foundation import NSBundle

_AS = "/System/Library/Frameworks/ApplicationServices.framework"
_fn: dict = {}
objc.loadBundleFunctions(NSBundle.bundleWithPath_(_AS), _fn, [
    ("AXUIElementCreateApplication", b"@i"),
    ("AXUIElementCopyAttributeValue", b"i@@o^@"),
    ("AXUIElementCopyMultipleAttributeValues", b"i@@Io^@"),
    ("AXUIElementSetAttributeValue", b"i@@@"),
    ("AXUIElementPerformAction", b"i@@"),
    ("AXUIElementCopyActionNames", b"i@o^@"),
    ("AXUIElementSetMessagingTimeout", b"i@f"),
])
_c = ctypes.CDLL(_AS + "/ApplicationServices")
_c.AXIsProcessTrusted.restype = ctypes.c_bool
_c.AXValueGetType.argtypes, _c.AXValueGetType.restype = [ctypes.c_void_p], ctypes.c_uint
_c.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
_c.AXValueGetValue.restype = ctypes.c_bool
_c.AXValueCreate.argtypes = [ctypes.c_uint, ctypes.c_void_p]
_c.AXValueCreate.restype = ctypes.c_void_p

PERMISSION = ("macOS has not allowed Jarvis to control apps. Turn it on in System "
              "Settings > Privacy & Security > Accessibility, then restart Jarvis")
_WANTED = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXEnabled",
           "AXPosition", "AXSize", "AXChildren", "AXHelp", "AXPlaceholderValue",
           "AXIdentifier", "AXSelected"]
_ACTIONABLE = {
    "AXButton": "button", "AXCheckBox": "checkbox", "AXRadioButton": "radio",
    "AXPopUpButton": "dropdown", "AXMenuButton": "menu button", "AXLink": "link",
    "AXTextField": "text field", "AXTextArea": "text area", "AXComboBox": "combo box",
    "AXSlider": "slider", "AXIncrementor": "stepper", "AXDisclosureTriangle": "expander",
    "AXTabGroup": "tabs", "AXCell": "cell", "AXRow": "row", "AXImage": "image",
    "AXStaticText": "text", "AXMenuItem": "menu item", "AXSwitch": "switch",
    "AXColorWell": "color", "AXDateField": "date field", "AXHeading": "heading"}
_QUIET = {"AXImage", "AXCell", "AXRow", "AXTabGroup"}   # listed only when named
TEXT_ROLES = {"text field", "text area", "combo box", "date field"}

_KEYCODES = {
    **{ch: code for ch, code in zip(
        "asdfhgzxcv", (0, 1, 2, 3, 4, 5, 6, 7, 8, 9))},
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36,
    "return": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43,
    "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "backspace": 51, "delete": 51, "escape": 53, "esc": 53, "f1": 122, "f2": 120,
    "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111, "home": 115, "pageup": 116,
    "forwarddelete": 117, "end": 119, "pagedown": 121, "left": 123, "right": 124,
    "down": 125, "up": 126}
_FLAGS = {"cmd": 1 << 20, "command": 1 << 20, "win": 1 << 20, "shift": 1 << 17,
          "alt": 1 << 19, "option": 1 << 19, "ctrl": 1 << 18, "control": 1 << 18}


def ready() -> str:
    return "" if _c.AXIsProcessTrusted() else PERMISSION


# ── Attribute access ────────────────────────────────────────────────────────

def _get(el, name):
    err, value = _fn["AXUIElementCopyAttributeValue"](el, name, None)
    return value if err == 0 else None


def _pair(value, kind: int):
    """(x, y) out of an AXValue holding a CGPoint (1) or a CGSize (2)."""
    if value is None:
        return None
    ptr = objc.pyobjc_id(value)
    buf = (ctypes.c_double * 2)()
    if _c.AXValueGetType(ptr) != kind or not _c.AXValueGetValue(ptr, kind, buf):
        return None
    return buf[0], buf[1]


def _axvalue(kind: int, a: float, b: float):
    ptr = _c.AXValueCreate(kind, (ctypes.c_double * 2)(a, b))
    return objc.objc_object(c_void_p=ctypes.c_void_p(ptr))


def _many(el) -> dict:
    err, values = _fn["AXUIElementCopyMultipleAttributeValues"](el, _WANTED, 0, None)
    if err or values is None:
        return {}
    out = {}
    for k, v in zip(_WANTED, values):
        # Missing attributes come back as an AXValue holding an error code.
        if k in ("AXPosition", "AXSize"):
            v = _pair(v, 1 if k == "AXPosition" else 2)
        elif type(v).__name__ == "AXValueRef" or "AXValue " in repr(v)[:12]:
            v = None
        out[k] = v
    return out


def _app(pid: int):
    el = _fn["AXUIElementCreateApplication"](pid)
    _fn["AXUIElementSetMessagingTimeout"](el, 3.0)
    return el


# ── Applications and windows ────────────────────────────────────────────────

def apps() -> list[dict]:
    from core.pc.host import run
    front = 0
    # NSWorkspace caches the front app without a run loop; lsappinfo does not.
    asn = run(["lsappinfo", "front"], 3).out.strip()
    if asn:
        m = re.search(r'"?pid"?\s*=\s*(\d+)',
                      run(["lsappinfo", "info", "-only", "pid", asn], 3).out)
        front = int(m.group(1)) if m else 0
    for _ in range(4):                   # under load the system may answer with nobody
        out = _visible(front)
        if out:
            break
        time.sleep(0.25)
    return out


def _visible(front: int) -> list[dict]:
    out = []
    for pid in _app_pids():
        a = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if a and a.activationPolicy() == 0:
            out.append({"name": str(a.localizedName()), "pid": pid, "front": pid == front,
                        "id": str(a.bundleIdentifier())})
    return out


def _app_pids() -> list[int]:
    """NSWorkspace misses apps started after it was first asked when nobody runs
    a run loop, so the window server's live list is added to it."""
    import os

    import Quartz as Q
    pids = {int(a.processIdentifier())
            for a in NSWorkspace.sharedWorkspace().runningApplications()}
    pids |= {int(w["kCGWindowOwnerPID"])
             for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionAll, 0) or ()}

    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    return sorted(p for p in pids if p > 0 and alive(p))


def windows() -> list[dict]:
    out = []
    for a in apps():
        for w in _get(_app(a["pid"]), "AXWindows") or ():
            if _get(w, "AXRole") != "AXWindow":          # Finder lists the desktop too
                continue
            pos, size = _pair(_get(w, "AXPosition"), 1), _pair(_get(w, "AXSize"), 2)
            if not pos or not size or size[0] < 40:
                continue
            out.append({"app": a["name"], "pid": a["pid"], "front": a["front"],
                        "title": str(_get(w, "AXTitle") or ""),
                        "x": int(pos[0]), "y": int(pos[1]),
                        "width": int(size[0]), "height": int(size[1]),
                        "minimized": bool(_get(w, "AXMinimized")), "ref": w})
    return out


def window_state(win: dict) -> dict:
    pos = _pair(_get(win["ref"], "AXPosition"), 1)
    size = _pair(_get(win["ref"], "AXSize"), 2)
    if not pos or not size:
        return {}
    return {"x": int(pos[0]), "y": int(pos[1]), "width": int(size[0]),
            "height": int(size[1]), "minimized": bool(_get(win["ref"], "AXMinimized"))}


def place_window(win: dict, x: int, y: int, w: int | None, h: int | None) -> None:
    put = _fn["AXUIElementSetAttributeValue"]
    if _get(win["ref"], "AXFullScreen"):
        put(win["ref"], "AXFullScreen", False)
        time.sleep(1.0)
    # Apps apply a move and a resize asynchronously, and a resize sent too early
    # is computed from the old display. So settle, check, and repeat if needed.
    for _ in range(3):
        put(win["ref"], "AXPosition", _axvalue(1, x, y))
        time.sleep(0.15)
        if w and h:
            put(win["ref"], "AXSize", _axvalue(2, w, h))
            time.sleep(0.2)
        now = window_state(win)
        if now and abs(now["x"] - x) < 4 and abs(now["y"] - y) < 4 and \
                (not w or abs(now["width"] - w) < 4):
            return


def window_do(win: dict, what: str) -> str:
    put = _fn["AXUIElementSetAttributeValue"]
    if what in ("minimize", "restore"):
        err = put(win["ref"], "AXMinimized", what == "minimize")
    elif what == "fullscreen":
        err = put(win["ref"], "AXFullScreen", not _get(win["ref"], "AXFullScreen"))
    elif what == "close":
        button = _get(win["ref"], "AXCloseButton")
        if button is None:
            return "this window has no close button"
        err = _fn["AXUIElementPerformAction"](button, "AXPress")
    elif what == "focus":
        put(win["ref"], "AXMinimized", False)
        err = _fn["AXUIElementPerformAction"](win["ref"], "AXRaise")
        activate(win["pid"])
    else:
        return f"unknown window action {what}"
    return "" if err == 0 else f"the app refused (AX error {err})"


def activate(pid: int) -> None:
    a = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if a:
        a.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        _fn["AXUIElementSetAttributeValue"](_app(pid), "AXFrontmost", True)


def open_app(name: str, background: bool) -> str:
    from core.pc.host import run
    r = run(["open", *(["-g"] if background else []), "-a", name], 20)
    return "" if r.ok else r.why


# ── The element tree ────────────────────────────────────────────────────────

def _text(v) -> str:
    if v is None or isinstance(v, bool):
        return ""
    return " ".join(str(v).split())[:160] if isinstance(v, (str, int, float)) else ""


def tree(pid: int, limit: int = 400, seconds: float = 6.0) -> list[dict]:
    """Controls of the app's windows, sheets and open menus, in reading order."""
    root = _app(pid)
    found = _walk(root, limit, seconds)
    if len(found) < 8:
        # Chromium and Electron build their tree only when asked to.
        for flag in ("AXManualAccessibility", "AXEnhancedUserInterface"):
            _fn["AXUIElementSetAttributeValue"](root, flag, True)
        time.sleep(0.7)
        found = _walk(root, limit, seconds)
    return found


def _walk(root, limit: int, seconds: float) -> list[dict]:
    end = time.monotonic() + seconds
    out: list[dict] = []
    win = _get(root, "AXFocusedWindow") or _get(root, "AXMainWindow")
    tops = [win] if win is not None else []
    tops += [w for w in _get(root, "AXWindows") or () if w != win]
    for n, t in enumerate(tops):
        window = f"{_text(_get(t, 'AXTitle')) or 'untitled'}" + ("" if n else " (in front)")
        stack = [(t, 0)]
        while stack and len(out) < limit and time.monotonic() < end:
            el, depth = stack.pop()
            a = _many(el)
            role = a.get("AXRole")
            kids = a.get("AXChildren") or ()
            if role in _ACTIONABLE:
                secret = a.get("AXSubrole") == "AXSecureTextField"
                value = "" if secret else _text(a.get("AXValue"))
                name = (_text(a.get("AXTitle")) or _text(a.get("AXDescription"))
                        or _text(a.get("AXPlaceholderValue")) or _text(a.get("AXHelp"))
                        or _text(a.get("AXIdentifier")))
                if role == "AXStaticText":
                    name, value = value or name, ""
                size = a.get("AXSize") or (0, 0)
                pos = a.get("AXPosition") or (0, 0)
                if (name or value or role not in _QUIET) and \
                        (role != "AXStaticText" or name) and size[0] > 0:
                    out.append({
                        "role": _ACTIONABLE[role], "name": name, "value": value,
                        "enabled": a.get("AXEnabled") is not False, "secret": secret,
                        "selected": bool(a.get("AXSelected")), "x": int(pos[0]),
                        "y": int(pos[1]), "w": int(size[0]), "h": int(size[1]),
                        "pid": 0, "ref": el, "window": window})
            if depth < 40:
                stack.extend((k, depth + 1) for k in reversed(list(kids)))
    return out


def value_of(node: dict) -> str:
    return _text(_get(node["ref"], "AXValue"))


def press(node: dict) -> str:
    err, names = _fn["AXUIElementCopyActionNames"](node["ref"], None)
    names = list(names or ())
    for action in ("AXPress", "AXConfirm", "AXOpen", "AXPick", "AXShowMenu"):
        if action in names:
            err = _fn["AXUIElementPerformAction"](node["ref"], action)
            # -25204: the app is busy with a modal it just opened. It did act.
            return "" if err in (0, -25204) else f"AX error {err}"
    if node["role"] in ("row", "cell"):
        if _fn["AXUIElementSetAttributeValue"](node["ref"], "AXSelected", True) == 0:
            return ""
    return "this control offers no press action"


def set_value(node: dict, text: str) -> str:
    value: object = text
    if node["role"] in ("slider", "stepper"):
        value = float(text)
    err = _fn["AXUIElementSetAttributeValue"](node["ref"], "AXValue", value)
    return "" if err == 0 else f"AX error {err}"


def focus(node: dict) -> str:
    err = _fn["AXUIElementSetAttributeValue"](node["ref"], "AXFocused", True)
    return "" if err == 0 else f"AX error {err}"


# ── Menus ───────────────────────────────────────────────────────────────────

def _menu_children(el):
    kids = list(_get(el, "AXChildren") or ())
    if len(kids) == 1 and _get(kids[0], "AXRole") == "AXMenu":
        kids = list(_get(kids[0], "AXChildren") or ())
    return kids


def menu(pid: int, path: list[str]) -> tuple[list[str], str]:
    """Follow `path` from the menu bar. A leaf is pressed; a branch is listed."""
    bar = _get(_app(pid), "AXMenuBar")
    if bar is None:
        return [], "this app has no menu bar"
    here = _menu_children(bar)
    for n, wanted in enumerate(path):
        w = wanted.lower().strip().rstrip(".…")
        named = [(str(_get(k, "AXTitle") or ""), k) for k in here]
        hit = [k for t, k in named if t.lower().rstrip(".…") == w] or \
              [k for t, k in named if w and w in t.lower()]
        if len(hit) != 1:
            return [t for t, _ in named if t], f"no single menu item '{wanted}'"
        kids = _menu_children(hit[0])
        if n == len(path) - 1 and not kids:
            if _get(hit[0], "AXEnabled") is False:
                return [], f"'{wanted}' is greyed out"
            err = _fn["AXUIElementPerformAction"](hit[0], "AXPress")
            return [], "" if err in (0, -25204) else f"AX error {err}"
        here = kids
    return [str(_get(k, "AXTitle") or "") for k in here if _get(k, "AXTitle")], ""


# ── Events sent to one process ──────────────────────────────────────────────

def pointer() -> tuple[float, float]:
    import Quartz as Q
    p = Q.CGEventGetLocation(Q.CGEventCreate(None))
    return p.x, p.y


def _window_at(pid: int, x: float, y: float) -> int:
    import Quartz as Q
    for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, 0) or ():
        b = w.get("kCGWindowBounds") or {}
        if w.get("kCGWindowOwnerPID") == pid and b.get("X", 0) <= x < b.get("X", 0) + \
                b.get("Width", 0) and b.get("Y", 0) <= y < b.get("Y", 0) + b.get("Height", 0):
            return int(w["kCGWindowNumber"])
    return 0


def click_at(pid: int, x: float, y: float, button: str = "left", count: int = 1) -> str:
    """A click delivered to one app; the system pointer stays where it is."""
    import Quartz as Q
    win = _window_at(pid, x, y)
    if not win:
        return "that point is not inside a visible window of the app"
    down, up, b = ((Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp,
                    Q.kCGMouseButtonRight) if button == "right" else
                   (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft))
    for n in range(1, count + 1):
        for kind in (down, up):
            ev = Q.CGEventCreateMouseEvent(None, kind, (x, y), b)
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, n)
            Q.CGEventSetIntegerValueField(ev, 91, win)   # window under the pointer
            Q.CGEventSetIntegerValueField(ev, 92, win)   # ...that can handle it
            Q.CGEventPostToPid(pid, ev)
            time.sleep(0.03)
    return ""


def _insert(pid: int, text: str) -> bool:
    """Insert at the caret through accessibility: works while the app is in the
    background, where key events are often dropped."""
    root = _app(pid)
    el = _get(root, "AXFocusedUIElement")
    if el is None or _get(el, "AXRole") not in ("AXTextArea", "AXTextField"):
        fields = [n for n in tree(pid, 200, 2.0) if n["role"] in TEXT_ROLES]
        if len(fields) != 1:
            return False
        el = fields[0]["ref"]
    if _get(el, "AXSubrole") == "AXSecureTextField":
        return False
    before = str(_get(el, "AXValue") or "")
    if _fn["AXUIElementSetAttributeValue"](el, "AXSelectedText", text):
        return False
    time.sleep(0.1)
    now = str(_get(el, "AXValue") or "")
    return now != before and text in now


def type_text(pid: int, text: str) -> str:
    import Quartz as Q
    if _insert(pid, text):
        return ""
    for ch in text:
        if ch in "\n\t":
            key(pid, "enter" if ch == "\n" else "tab")
            continue
        for is_down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(None, 0, is_down)
            Q.CGEventSetFlags(ev, 0)
            Q.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
            Q.CGEventPostToPid(pid, ev)
        time.sleep(0.008)
    return ""


def key(pid: int, combo: str) -> str:
    import Quartz as Q
    parts = [p.strip().lower() for p in combo.replace("++", "+=").split("+") if p.strip()]
    flags = 0
    for p in parts[:-1]:
        if p not in _FLAGS:
            return f"unknown modifier '{p}'"
        flags |= _FLAGS[p]
    if not parts or parts[-1] not in _KEYCODES:
        return f"unknown key '{combo}'"
    for is_down in (True, False):
        ev = Q.CGEventCreateKeyboardEvent(None, _KEYCODES[parts[-1]], is_down)
        Q.CGEventSetFlags(ev, flags)
        Q.CGEventPostToPid(pid, ev)
        time.sleep(0.02)
    return ""


def scroll(pid: int, x: float, y: float, lines: int) -> str:
    import Quartz as Q
    ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 1, lines)
    Q.CGEventSetLocation(ev, (x, y))
    Q.CGEventPostToPid(pid, ev)
    return ""


def capture(pid: int) -> bytes | None:
    """PNG of the app's front window, or None without Screen Recording."""
    import Quartz as Q
    if not Q.CGPreflightScreenCaptureAccess():
        return None
    from core.pc.host import run
    for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, 0) or ():
        if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer") == 0:
            import os
            import tempfile
            fd, path = tempfile.mkstemp(suffix=".png")
            os.close(fd)
            try:
                run(["screencapture", "-x", "-o", "-l", w["kCGWindowNumber"], path], 10)
                with open(path, "rb") as f:
                    return f.read() or None
            finally:
                os.unlink(path)
    return None

