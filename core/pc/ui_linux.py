"""Linux backend for core.pc.ui: AT-SPI for controls, wmctrl/xdotool for windows.

AT-SPI works on X11 and Wayland without moving the pointer. Placing windows
needs X11, because Wayland does not let one program move another's window.
"""
from __future__ import annotations

import os
import re
import time

from core.pc.host import have, run, spawn

_ACTIONABLE = {
    "push button": "button", "button": "button", "toggle button": "button",
    "check box": "checkbox", "radio button": "radio", "combo box": "dropdown",
    "link": "link", "entry": "text field", "password text": "text field",
    "text": "text area", "slider": "slider", "spin button": "stepper",
    "page tab": "tab", "list item": "row", "table cell": "row", "tree item": "row",
    "menu item": "menu item", "menu": "menu item", "check menu item": "menu item",
    "label": "text", "static": "text", "icon": "image"}
_QUIET = {"image", "row"}
TEXT_ROLES = {"text field", "text area"}


def _atspi():
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    return Atspi


def ready() -> str:
    try:
        _atspi().get_desktop(0).get_child_count()
        return ""
    except Exception as e:
        return (f"AT-SPI is not available ({e}). Install python3-gi and "
                "gir1.2-atspi-2.0, and turn on accessibility support")


def _applications():
    desk = _atspi().get_desktop(0)
    for n in range(desk.get_child_count()):
        try:
            a = desk.get_child_at_index(n)
            if a is not None:
                yield a
        except Exception:
            continue


def _active_pid() -> int:
    if not have("xdotool"):
        return 0
    r = run(["xdotool", "getactivewindow", "getwindowpid"], 3)
    return int(r.out.strip()) if r.ok and r.out.strip().isdigit() else 0


def apps() -> list[dict]:
    front = _active_pid()
    out: dict = {}
    if not ready():
        for a in _applications():
            pid = a.get_process_id()
            if a.get_child_count():
                out[pid] = {"name": a.get_name(), "pid": pid, "front": pid == front,
                            "id": a.get_name()}
    for win in windows():
        out.setdefault(win["pid"], {"name": win["app"], "pid": win["pid"],
                                    "front": win["pid"] == front, "id": win["app"]})
    return list(out.values())


def parse_wmctrl(text: str) -> list[dict]:
    """`wmctrl -lpGx`: id desk pid x y w h class host title"""
    out = []
    for line in text.splitlines():
        p = line.split(None, 9)
        if len(p) < 9 or p[1] == "-1":                       # -1 = desktop, panel
            continue
        out.append({"ref": p[0], "pid": int(p[2]), "x": int(p[3]), "y": int(p[4]),
                    "width": int(p[5]), "height": int(p[6]),
                    "app": p[7].split(".")[-1], "title": p[9] if len(p) > 9 else "",
                    "minimized": False, "front": False})
    return out


def windows() -> list[dict]:
    if not have("wmctrl"):
        return []
    items = parse_wmctrl(run(["wmctrl", "-lpGx"], 5).out)
    active = run(["xdotool", "getactivewindow"], 3).out.strip() if have("xdotool") else ""
    for i in items:
        i["front"] = active.isdigit() and int(active) == int(i["ref"], 16)
        i["minimized"] = _hidden(i["ref"])
    return items


def _hidden(ref: str) -> bool:
    return bool(have("xprop")) and "_NET_WM_STATE_HIDDEN" in run(
        ["xprop", "-id", ref, "_NET_WM_STATE"], 3).out


def window_state(win: dict) -> dict:
    return next((w for w in windows() if w["ref"] == win["ref"]), {})


def place_window(win, x, y, w, h) -> None:
    run(["wmctrl", "-i", "-r", win["ref"], "-b", "remove,maximized_vert,maximized_horz"], 5)
    run(["wmctrl", "-i", "-r", win["ref"], "-e",
         f"0,{x},{y},{w or -1},{h or -1}"], 5)


def window_do(win: dict, what: str) -> str:
    cmd = {"minimize": ["xdotool", "windowminimize", win["ref"]],
           "restore": ["wmctrl", "-i", "-a", win["ref"]],
           "focus": ["wmctrl", "-i", "-a", win["ref"]],
           "close": ["wmctrl", "-i", "-c", win["ref"]],
           "fullscreen": ["wmctrl", "-i", "-r", win["ref"], "-b", "toggle,fullscreen"],
           }.get(what)
    if not cmd:
        return f"unknown window action {what}"
    r = run(cmd, 5)
    return "" if r.ok else r.why


def activate(pid: int) -> None:
    for win in windows():
        if win["pid"] == pid:
            window_do(win, "focus")
            return


def open_app(name: str, background: bool) -> str:
    from pathlib import Path
    want = name.lower().strip()
    roots = [Path.home() / ".local/share/applications", Path("/usr/share/applications"),
             Path("/var/lib/flatpak/exports/share/applications"),
             Path("/var/lib/snapd/desktop/applications")]
    entries = []
    for root in roots:
        for f in root.glob("*.desktop") if root.is_dir() else ():
            m = re.search(r"^Name=(.+)$", f.read_text(errors="replace"), re.M)
            label = (m.group(1) if m else f.stem).lower()
            if want == label or want == f.stem.lower():
                entries.insert(0, f)
            elif want in label:
                entries.append(f)
    if entries and have("gtk-launch"):
        r = run(["gtk-launch", entries[0].stem], 8)
        return "" if r.ok else r.why
    exe = have(want.replace(" ", "-")) or have(want)
    if exe and spawn([exe]):
        return ""
    return f"no installed app matches '{name}'"


def tree(pid: int, limit: int = 400, seconds: float = 6.0) -> list[dict]:
    A = _atspi()
    end = time.monotonic() + seconds
    out: list[dict] = []
    for app in _applications():
        if app.get_process_id() != pid:
            continue
        stack, window = [app], ""
        while stack and len(out) < limit and time.monotonic() < end:
            el = stack.pop()
            try:
                raw, name = el.get_role_name(), " ".join((el.get_name() or "").split())[:160]
                role = _ACTIONABLE.get(raw)
                kids = [el.get_child_at_index(i) for i in range(min(el.get_child_count(), 300))]
                states = el.get_state_set()
                if raw in ("frame", "dialog", "window"):   # walked depth first
                    window = (name or "untitled") + (
                        " (in front)" if states.contains(A.StateType.ACTIVE) else "")
                if role and states.contains(A.StateType.SHOWING) and \
                        (name or role not in _QUIET) and (role != "text" or name):
                    comp = el.get_component_iface()
                    box = comp.get_extents(A.CoordType.SCREEN) if comp else None
                    node = {"role": role, "name": name, "value": "",
                            "enabled": states.contains(A.StateType.SENSITIVE),
                            "selected": states.contains(A.StateType.SELECTED)
                            or states.contains(A.StateType.CHECKED),
                            "secret": raw == "password text", "pid": pid, "ref": el,
                            "window": window,
                            "x": box.x if box else 0, "y": box.y if box else 0,
                            "w": box.width if box else 0, "h": box.height if box else 0}
                    if not node["secret"]:
                        node["value"] = value_of(node)
                    out.append(node)
            except Exception:                 # the element vanished while reading
                continue
            stack.extend(k for k in reversed(kids) if k is not None)
    return out


def value_of(node: dict) -> str:
    A, el = _atspi(), node["ref"]
    try:
        if node["role"] in TEXT_ROLES and el.get_text_iface():
            n = A.Text.get_character_count(el)
            return " ".join(A.Text.get_text(el, 0, min(n, 160)).split())
        if node["role"] in ("slider", "stepper") and el.get_value_iface():
            return f"{A.Value.get_current_value(el):g}"
    except Exception:
        pass
    return ""


def press(node: dict) -> str:
    A, el = _atspi(), node["ref"]
    try:
        if el.get_action_iface() and A.Action.get_n_actions(el):
            return "" if A.Action.do_action(el, 0) else "the app refused the action"
    except Exception as e:
        return str(e)[:120]
    return "this control offers no press action"


def set_value(node: dict, text: str) -> str:
    A, el = _atspi(), node["ref"]
    try:
        if node["role"] in ("slider", "stepper"):
            return "" if A.Value.set_current_value(el, float(text)) else "refused"
        if el.get_editable_text_iface():
            return "" if A.EditableText.set_text_contents(el, text) else "refused"
    except Exception as e:
        return str(e)[:120]
    return "this control does not accept text"


def focus(node: dict) -> str:
    try:
        return "" if _atspi().Component.grab_focus(node["ref"]) else "refused"
    except Exception as e:
        return str(e)[:120]


def menu(pid: int, path: list[str]) -> tuple[list[str], str]:
    items = [n for n in tree(pid) if n["role"] == "menu item"]
    for wanted in path:
        w = wanted.lower().strip(" .…")
        hit = [n for n in items if n["name"].lower().strip(" .…") == w] or \
              [n for n in items if w in n["name"].lower()]
        if len(hit) != 1:
            return [n["name"] for n in items], f"no single menu item '{wanted}'"
        err = press(hit[0])
        if err:
            return [], err
        time.sleep(0.3)
        items = [n for n in tree(pid) if n["role"] == "menu item"]
    return [n["name"] for n in items] if not path else [], ""


def pointer() -> tuple[float, float]:
    m = re.findall(r"[XY]=(\d+)", run(["xdotool", "getmouselocation", "--shell"], 3).out)
    return (float(m[0]), float(m[1])) if len(m) == 2 else (0.0, 0.0)


def click_at(pid, x, y, button="left", count=1) -> str:
    return "NEEDS_POINTER"         # X11 and Wayland tie every click to a pointer


def type_text(pid: int, text: str) -> str:
    return "NEEDS_FOCUS"           # most toolkits ignore synthetic XSendEvent keys


def key(pid: int, combo: str) -> str:
    return "NEEDS_FOCUS"


def scroll(pid, x, y, lines) -> str:
    return "NEEDS_POINTER"


def capture(pid: int) -> bytes | None:
    if os.environ.get("WAYLAND_DISPLAY"):
        return None
    win = next((w for w in windows() if w["pid"] == pid), None)
    if not win:
        return None
    try:
        import mss
        import mss.tools
        with mss.mss() as s:
            shot = s.grab({"left": win["x"], "top": win["y"],
                           "width": win["width"], "height": win["height"]})
            return mss.tools.to_png(shot.rgb, shot.size)
    except Exception:
        return None
