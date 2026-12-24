"""Windows backend for core.pc.ui: UI Automation patterns and window messages.

InvokePattern, ValuePattern and posted messages reach one window; the system
pointer stays put. A program running as administrator refuses all of them
unless Jarvis runs as administrator too.
"""
from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
_PROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.GetWindow.restype = w.HWND
user32.GetForegroundWindow.restype = w.HWND
user32.ChildWindowFromPointEx.restype = w.HWND
user32.ChildWindowFromPointEx.argtypes = [w.HWND, w.POINT, w.UINT]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowPos.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]

_ACTIONABLE = {
    "Button": "button", "CheckBox": "checkbox", "RadioButton": "radio",
    "ComboBox": "dropdown", "SplitButton": "menu button", "Hyperlink": "link",
    "Edit": "text field", "Document": "text area", "Slider": "slider",
    "Spinner": "stepper", "TabItem": "tab", "ListItem": "row", "DataItem": "row",
    "TreeItem": "row", "MenuItem": "menu item", "Text": "text", "Image": "image"}
_QUIET = {"Image", "ListItem", "DataItem", "TreeItem"}
TEXT_ROLES = {"text field", "text area", "dropdown"}


def ready() -> str:
    try:
        import comtypes
        comtypes.CoInitialize()                  # each worker thread needs its own
        import pywinauto                         # noqa: F401
        return ""
    except ImportError as e:
        return f"missing package: {e.name}. Run: pip install pywinauto comtypes"
    except OSError:
        return ""                                # already initialised another way


def _title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _pid(hwnd) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _tops() -> list[int]:
    found = []

    def each(hwnd, _l):
        style = user32.GetWindowLongPtrW(hwnd, -20)
        cloaked = w.DWORD()
        try:
            ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(
                w.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        except OSError:
            pass
        if user32.IsWindowVisible(hwnd) and not style & 0x80 and not cloaked.value \
                and _title(hwnd):
            found.append(hwnd)
        return True
    user32.EnumWindows(_PROC(each), 0)
    return found


def _process_name(pid: int) -> str:
    import psutil
    try:
        return re.sub(r"\.exe$", "", psutil.Process(pid).name(), flags=re.I)
    except psutil.Error:
        return str(pid)


def apps() -> list[dict]:
    front = _pid(user32.GetForegroundWindow())
    out: dict = {}
    for h in _tops():
        pid = _pid(h)
        out.setdefault(pid, {"name": _process_name(pid), "pid": pid,
                             "front": pid == front, "id": _title(h)})
    return list(out.values())


def windows() -> list[dict]:
    front = user32.GetForegroundWindow()
    out = []
    for h in _tops():
        win = {"app": _process_name(_pid(h)), "pid": _pid(h), "front": h == front,
               "title": _title(h), "ref": h}
        win.update(window_state(win))
        out.append(win)
    return out


def window_state(win: dict) -> dict:
    r = w.RECT()
    if not user32.GetWindowRect(w.HWND(win["ref"]), ctypes.byref(r)):
        return {}
    return {"x": r.left, "y": r.top, "width": r.right - r.left,
            "height": r.bottom - r.top,
            "minimized": bool(user32.IsIconic(w.HWND(win["ref"])))}


def place_window(win: dict, x: int, y: int, ww: int | None, hh: int | None) -> None:
    h = win["ref"]
    if user32.IsIconic(h) or user32.IsZoomed(h):
        user32.ShowWindow(h, 9)
        time.sleep(0.2)
    flags = 0x0004 | 0x0010 | (0 if ww and hh else 0x0001)   # no z-order, no activate
    user32.SetWindowPos(h, None, x, y, ww or 0, hh or 0, flags)
    if ww and hh:                       # a second pass settles mixed-DPI monitors
        user32.SetWindowPos(h, None, x, y, ww, hh, flags)


def window_do(win: dict, what: str) -> str:
    h = win["ref"]
    if what == "minimize":
        user32.ShowWindow(h, 7)
    elif what == "restore":
        user32.ShowWindow(h, 9)
    elif what == "fullscreen":
        user32.ShowWindow(h, 9 if user32.IsZoomed(h) else 3)
    elif what == "close":
        user32.PostMessageW(h, 0x0010, 0, 0)
    elif what == "focus":
        if user32.IsIconic(h):
            user32.ShowWindow(h, 9)
        # Windows only grants focus to the thread that had the last input.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.SetForegroundWindow(h)
        user32.keybd_event(0x12, 0, 2, 0)
    else:
        return f"unknown window action {what}"
    return ""


def activate(pid: int) -> None:
    for win in windows():
        if win["pid"] == pid:
            window_do(win, "focus")
            return


def open_app(name: str, background: bool) -> str:
    from core.pc.host import powershell
    # Start menu apps cover both classic programs and Store apps.
    r = powershell(r"""
$n=$env:JV_NAME
$a=@(Get-StartApps | Where-Object { $_.Name -eq $n })
if(-not $a){ $a=@(Get-StartApps | Where-Object { $_.Name.IndexOf($n,[StringComparison]::OrdinalIgnoreCase) -ge 0 } | Sort-Object { $_.Name.Length }) }
if($a){ Start-Process -FilePath 'explorer.exe' -ArgumentList ('shell:AppsFolder\' + $a[0].AppID); exit 0 }
$c=Get-Command $n -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if($c){ Start-Process -FilePath $c.Source; exit 0 }
[Console]::Error.WriteLine("no installed app matches '$n'"); exit 1
""", name=name)
    return "" if r.ok else r.why


def _root(hwnd):
    from pywinauto import Desktop
    return Desktop(backend="uia").window(handle=hwnd).wrapper_object()


def tree(pid: int, limit: int = 400, seconds: float = 6.0) -> list[dict]:
    end = time.monotonic() + seconds
    out: list[dict] = []
    front = user32.GetForegroundWindow()
    for hwnd in sorted((h for h in _tops() if _pid(h) == pid), key=lambda h: h != front):
        stack = [_root(hwnd)]
        try:
            window = " ".join((stack[0].element_info.name or "untitled").split())[:120]
        except Exception:
            window = "untitled"
        window += " (in front)" if hwnd == front else ""
        while stack and len(out) < limit and time.monotonic() < end:
            el = stack.pop()
            try:
                info = el.element_info
                kind, name = info.control_type, " ".join((info.name or "").split())[:160]
                r = info.rectangle
                kids = el.children()
            except Exception:               # the element vanished while reading
                continue
            if kind in _ACTIONABLE and (name or kind not in _QUIET) and \
                    (kind != "Text" or name) and r.width() > 0:
                secret = False
                try:
                    secret = bool(info.element.CurrentIsPassword)
                except Exception:
                    pass
                node = {"role": _ACTIONABLE[kind], "name": name, "secret": secret,
                        "enabled": bool(info.enabled), "selected": False,
                        "x": r.left, "y": r.top, "w": r.width(), "h": r.height(),
                        "pid": pid, "ref": el, "value": "", "window": window}
                if not secret and kind in ("Edit", "Document", "ComboBox", "Slider",
                                           "CheckBox"):
                    node["value"] = value_of(node)
                out.append(node)
            stack.extend(reversed(kids))
    return out


def _pattern(el, name: str):
    try:
        return getattr(el, name)
    except Exception:                       # pywinauto: NoPatternInterfaceError
        return None


def value_of(node: dict) -> str:
    el = node["ref"]
    for attr, field in (("iface_value", "CurrentValue"),
                        ("iface_range_value", "CurrentValue"),
                        ("iface_toggle", "CurrentToggleState")):
        p = _pattern(el, attr)
        if p is not None:
            try:
                return " ".join(str(getattr(p, field)).split())[:160]
            except Exception:
                continue
    return ""


def press(node: dict) -> str:
    el = node["ref"]
    for attr, method in (("iface_invoke", "Invoke"), ("iface_toggle", "Toggle"),
                         ("iface_selection_item", "Select"),
                         ("iface_expand_collapse", "Expand")):
        p = _pattern(el, attr)
        if p is not None:
            try:
                getattr(p, method)()
                return ""
            except Exception as e:
                return str(e)[:120]
    return "this control offers no press action"


def set_value(node: dict, text: str) -> str:
    el = node["ref"]
    ranged = _pattern(el, "iface_range_value")
    p = ranged or _pattern(el, "iface_value")
    if p is None:
        return "this control does not accept a value"
    try:
        p.SetValue(float(text) if ranged else text)
        return ""
    except Exception as e:
        return str(e)[:120]


def focus(node: dict) -> str:
    try:
        node["ref"].element_info.element.SetFocus()
        return ""
    except Exception as e:
        return str(e)[:120]


def menu(pid: int, path: list[str]) -> tuple[list[str], str]:
    tops = [h for h in _tops() if _pid(h) == pid]
    if not tops:
        return [], "the app has no window"
    root = _root(tops[0])
    for n, wanted in enumerate(path or [""]):
        items = [(i.element_info.name or "", i)
                 for i in root.descendants(control_type="MenuItem")]
        if not wanted:
            return [t for t, _ in items if t], ""
        t0 = wanted.lower().strip(" .…")
        hit = [i for t, i in items if re.split(r"\t|\.\.\.|…", t.lower())[0].strip() == t0] \
            or [i for t, i in items if t0 in t.lower()]
        if len(hit) != 1:
            return [t for t, _ in items if t], f"no single menu item '{wanted}'"
        expand = _pattern(hit[0], "iface_expand_collapse")
        if expand is not None and n < len(path):
            expand.Expand()
            time.sleep(0.3)
            if n == len(path) - 1:
                return [i.element_info.name for i in
                        hit[0].descendants(control_type="MenuItem")], ""
        else:
            return [], press({"ref": hit[0]})
    return [], ""


def pointer() -> tuple[float, float]:
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _deepest(pid: int, x: int, y: int):
    for h in _tops():
        r = w.RECT()
        user32.GetWindowRect(w.HWND(h), ctypes.byref(r))
        if _pid(h) != pid or not (r.left <= x < r.right and r.top <= y < r.bottom):
            continue
        while True:
            p = w.POINT(x, y)
            user32.ScreenToClient(w.HWND(h), ctypes.byref(p))
            child = user32.ChildWindowFromPointEx(h, p, 1 | 2)   # skip hidden, disabled
            if not child or child == h:
                return h, p
            h = child
    return None, None


def click_at(pid: int, x: float, y: float, button: str = "left", count: int = 1) -> str:
    h, p = _deepest(pid, int(x), int(y))
    if not h:
        return "that point is not inside a visible window of the app"
    down, up, key_flag = (0x204, 0x205, 2) if button == "right" else (0x201, 0x202, 1)
    pos = (p.y & 0xFFFF) << 16 | (p.x & 0xFFFF)
    for n in range(count):
        user32.PostMessageW(h, 0x203 if n and button == "left" else down, key_flag, pos)
        user32.PostMessageW(h, up, 0, pos)
        time.sleep(0.03)
    return ""


class _GUI(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND),
                ("hwndFocus", w.HWND), ("hwndCapture", w.HWND),
                ("hwndMenuOwner", w.HWND), ("hwndMoveSize", w.HWND),
                ("hwndCaret", w.HWND), ("rcCaret", w.RECT)]


def _focused(pid: int):
    for h in _tops():
        if _pid(h) == pid:
            g = _GUI()
            g.cbSize = ctypes.sizeof(g)
            if user32.GetGUIThreadInfo(user32.GetWindowThreadProcessId(h, None),
                                       ctypes.byref(g)):
                return g.hwndFocus or h
            return h
    return None


def type_text(pid: int, text: str) -> str:
    h = _focused(pid)
    if not h:
        return "the app has no window"
    raw = text.replace("\n", "\r").encode("utf-16-le")
    for i in range(0, len(raw), 2):
        user32.PostMessageW(h, 0x0102, int.from_bytes(raw[i:i + 2], "little"), 0)
        time.sleep(0.004)
    return ""


_VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B,
       "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25,
       "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
       "space": 0x20, **{f"f{n}": 0x6F + n for n in range(1, 13)}}


def key(pid: int, combo: str) -> str:
    name = combo.lower().strip()
    if name not in _VK:
        # Posted messages cannot carry Ctrl or Alt: the app reads the real state.
        return "NEEDS_FOCUS"
    h = _focused(pid)
    if not h:
        return "the app has no window"
    user32.PostMessageW(h, 0x100, _VK[name], 1)
    user32.PostMessageW(h, 0x101, _VK[name], 0xC0000001)
    return ""


def scroll(pid: int, x: float, y: float, lines: int) -> str:
    h, _p = _deepest(pid, int(x), int(y))
    if not h:
        return "that point is not inside a visible window of the app"
    wparam = ((lines * 120) & 0xFFFF) << 16
    user32.PostMessageW(h, 0x20A, wparam, (int(y) & 0xFFFF) << 16 | (int(x) & 0xFFFF))
    return ""


def capture(pid: int) -> bytes | None:
    import io

    from PIL import ImageGrab
    win = next((x for x in windows() if x["pid"] == pid and not x["minimized"]), None)
    if not win:
        return None
    img = ImageGrab.grab((win["x"], win["y"], win["x"] + win["width"],
                          win["y"] + win["height"]), all_screens=True)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
