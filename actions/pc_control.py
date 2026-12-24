"""pc_control: change something on this computer, exactly and verifiably.

Every action answers "Verified:", "Requested, NOT verified:" or "Failed:".
Anything that cannot be undone, or could cut Jarvis off, waits for the owner's
CONFIRM on the HUD (core/confirm.py); the model cannot give that consent.
"""
from __future__ import annotations

from core import confirm
from core.agent_cursor import detached
from core.pc import audio, brightness, devices, displays, system, ui
from core.pc.host import Outcome, fail


def _on(p) -> bool:
    return str(p.get("value", "on")).strip().lower() in ("on", "true", "1", "yes", "enable")


def _num(p, key="value", default=None):
    raw = p.get(key)
    if raw in (None, ""):
        if default is None:
            raise ValueError(f"'{key}' needs a number")
        return default
    return float(str(raw).strip().rstrip("%"))


def _bool(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


def _gate(title: str, detail: str, run) -> str:
    if confirm.pending_title():
        return ("Failed: another confirmation is already on screen. Ask the user to "
                "answer that one first.")
    return confirm.request(key=f"pc:{title}", title=title, detail=detail,
                           run=lambda: str(run()))


def _resolution(p) -> Outcome:
    import re
    m = re.search(r"(\d{3,5})\s*[x×*, ]\s*(\d{3,5})(?:\D+([\d.]+)\s*hz)?",
                  str(p.get("value") or ""), re.I)
    named = {"4k": (3840, 2160), "2k": (2560, 1440), "1440p": (2560, 1440),
             "1080p": (1920, 1080), "full hd": (1920, 1080), "720p": (1280, 720)}
    size = named.get(str(p.get("value") or "").lower().strip())
    if m:
        size = int(m.group(1)), int(m.group(2))
    if not size:
        return fail("give a resolution such as 1920x1080")
    hz = float(m.group(3)) if m and m.group(3) else 0
    before, _ = displays.find(p.get("display") or "main")
    out = displays.set_mode(p.get("display") or "main", *size, hz)
    if out.ok and before:
        from core.undo import push_undo
        push_undo("display resolution", lambda: str(displays.set_mode(
            before["index"], before["width"], before["height"], before["hz"])))
    return out


def _menu(p) -> Outcome:
    path = [x.strip() for x in str(p.get("path") or p.get("value") or "").split(">")
            if x.strip()]
    from core.pc.operator import risky
    why = risky({"do": "menu", "path": path}) if path else ""
    if why:
        return _gate(f"{why} in {p.get('target') or 'the front app'}", "", lambda: ui.menu(
            path, p.get("target") or "")[1])
    return ui.menu(path, p.get("target") or "")[1]


def _press(p, **kw):
    """Buttons with consequences wait for the owner, whatever the model says."""
    app, name = p.get("target") or "", p.get("control")
    if app or not ui._snap["nodes"]:
        _nodes, err = ui.snapshot(app)
        if err:
            return fail(err)
    node, err = ui.find_node(name)
    if not node:
        return fail(err)
    from core.pc.operator import risky
    from core.pc import operator
    step, home = {"do": "press", **operator.pin(node, ui._snap["nodes"])}, ui.current_app()
    why = risky(step, home, "", operator._around(ui._snap["nodes"]))
    if why:
        # A yes to this control on this screen, nothing else.
        detail, go = operator.ask_first(
            _Clicks(kw), step, home, why) if kw else operator.ask_first(ui, step, home, why)
        return _gate(f"{why} in {home}", detail, go)
    return ui.press(node["i"], **kw)


class _Clicks:
    """core.pc.ui, but its press is a right or double click."""

    def __init__(self, kw):
        self.kw = kw

    def __getattr__(self, name):
        return getattr(ui, name)

    def snapshot(self, _app=""):
        return ui.snapshot(ui.current_app())

    def press(self, target):
        return ui.press(target, **self.kw)


def _typed(p):
    from core.pc.operator import risky
    text, app = str(p.get("value") or ""), p.get("target") or ""
    a, err = ui.find_app(app)
    if not a:
        return fail(err)
    why = risky({"do": "type", "text": text}, a["name"])
    return _gate(why, text, lambda: ui.type_text(text, a["name"])) if why else \
        ui.type_text(text, a["name"])


def _keys(p):
    from core.pc.operator import risky
    combo, app = str(p.get("value") or ""), p.get("target") or ""
    a, err = ui.find_app(app)
    if not a:
        return fail(err)
    why = risky({"do": "keys", "keys": combo}, a["name"])
    return _gate(f"{why} in {a['name']}", "", lambda: ui.press_key(combo, a["name"])) \
        if why else ui.press_key(combo, a["name"])


def _kill(p) -> str | Outcome:
    name = str(p.get("target") or p.get("value") or "")
    procs, err = system.check_kill(name)
    if err:
        return fail(err)
    return _gate(f"Force {name} to end", f"{len(procs)} processes. Unsaved work in it is "
                 "lost.", lambda: system.kill(system.check_kill(name)[0] or procs))


ACTIONS = {
    # displays
    "resolution": _resolution,
    "main_display": lambda p: displays.set_main(p.get("display") or p.get("value")),
    "arrange_display": lambda p: displays.place(p.get("display") or "other",
                                                str(p.get("value") or "").lower()),
    "mirror": lambda p: displays.mirror(_on(p)),
    "rotate": lambda p: displays.rotate(p.get("display") or "main", int(_num(p))),
    "brightness": lambda p: brightness.set_level(p.get("display") or "main", _num(p)),
    "contrast": lambda p: brightness.set_feature(p.get("display") or "main", "contrast",
                                                 int(_num(p))),
    "monitor_input": lambda p: brightness.set_feature(p.get("display") or "main", "input",
                                                      p.get("value")),
    # windows and apps
    "move_window": lambda p: ui.move_window(
        p.get("target") or "", p.get("display"),
        str(p.get("value") or "").lower().strip().replace(" ", "_"),
        p.get("x"), p.get("y"), p.get("width"), p.get("height")),
    "focus_window": lambda p: ui.window_do(p.get("target") or "", "focus"),
    "minimize_window": lambda p: ui.window_do(p.get("target") or "", "minimize"),
    "restore_window": lambda p: ui.window_do(p.get("target") or "", "restore"),
    "close_window": lambda p: ui.window_do(p.get("target") or "", "close"),
    "fullscreen_window": lambda p: ui.window_do(p.get("target") or "", "fullscreen"),
    "open_app": lambda p: ui.open_app(p.get("target") or str(p.get("value") or ""),
                                      _bool(p.get("background"))),
    "quit_app": lambda p: system.quit_app(p.get("target") or str(p.get("value") or "")),
    # inside any app, without the user's pointer
    "press": _press,
    "right_click": lambda p: _press(p, button="right"),
    "double_click": lambda p: _press(p, count=2),
    "set_text": lambda p: ui.set_text(p.get("control"), str(p.get("value") or ""),
                                      p.get("target") or ""),
    "type": _typed,
    "keys": _keys,
    "menu": _menu,
    "scroll": lambda p: ui.scroll(str(p.get("value") or "down"), 8, p.get("target") or ""),
    # sound
    "audio_output": lambda p: audio.use(p.get("target") or p.get("value"), "output"),
    "audio_input": lambda p: audio.use(p.get("target") or p.get("value"), "input"),
    "volume": lambda p: audio.set_level("output", _num(p)),
    "mic_volume": lambda p: audio.set_level("input", _num(p)),
    "mute": lambda p: audio.set_mute("output", _on(p)),
    "mic_mute": lambda p: audio.set_mute("input", _on(p)),
    # radios and devices
    "bluetooth": lambda p: devices.bluetooth_power(True) if _on(p) else _gate(
        "Turn Bluetooth off", "A Bluetooth keyboard, mouse or headset stops working.",
        lambda: devices.bluetooth_power(False)),
    "bluetooth_connect": lambda p: devices.bluetooth_link(
        p.get("target") or str(p.get("value") or ""), True),
    "bluetooth_disconnect": lambda p: devices.bluetooth_link(
        p.get("target") or str(p.get("value") or ""), False),
    "wifi": lambda p: system.wifi_power(True) if _on(p) else _gate(
        "Turn Wi-Fi off", "Jarvis may lose its connection and be unable to turn it back on.",
        lambda: system.wifi_power(False)),
    "wifi_join": lambda p: system.wifi_join(p.get("target") or "", str(p.get("value") or "")),
    "mouse_speed": lambda p: devices.set_mouse_speed(_num(p)),
    "natural_scroll": lambda p: devices.set_natural_scroll(_on(p)),
    "key_repeat": lambda p: devices.set_key_repeat(_num(p)),
    "keyboard_layout": lambda p: devices.set_layout(p.get("target") or p.get("value")),
    "eject": lambda p: devices.eject(p.get("target") or str(p.get("value") or "")),
    # power and housekeeping
    "keep_awake": lambda p: system.keep_awake(_num(p, default=60)),
    "sleep": lambda p: _gate("Put the computer to sleep", "Jarvis stops until you wake it.",
                             system.sleep_now),
    "log_out": lambda p: _gate("Log out", "Open apps close; unsaved work may be lost.",
                               system.log_out),
    "kill_process": _kill,
    "empty_bin": lambda p: _gate("Empty the bin", "The files are gone for good.",
                                 system.empty_bin),
}


def pc_control(parameters: dict | None = None, response=None, player=None,
               session_memory=None) -> str:
    p = dict(parameters or {})
    action = str(p.get("action") or "").strip().lower().replace(" ", "_").replace("-", "_")
    fn = ACTIONS.get(action)
    if fn is None:
        import difflib
        near = difflib.get_close_matches(action, ACTIONS, 4, 0.4)
        return f"Failed: unknown action '{action}'. " + (
            f"Closest: {', '.join(near)}" if near else f"Actions: {', '.join(ACTIONS)}")
    if player:
        try:
            player.write_log(f"[PC] {action} {p.get('target') or p.get('control') or ''} "
                             f"{p.get('value') if action not in ('wifi_join', 'type') else ''}")
        except Exception:
            pass
    try:
        with detached():
            return str(fn(p))
    except ValueError as e:
        return f"Failed: {e}"
    except Exception as e:
        import traceback
        traceback.print_exc()
        return f"Failed: {action}: {type(e).__name__}: {e}"


TOOL = {
    "name": "pc_control",
    "description": (
        "Precise control of this computer (Mac, Windows, Linux), with the new state read "
        "back. Displays: resolution, brightness per "
        "monitor, main, mirror, arrange. Windows: move to another monitor, place, size. "
        "Any app: press a button, fill a field, use a menu, WITHOUT moving the user's "
        "mouse, so the user can keep working. Sound devices and levels, Bluetooth, Wi-Fi, "
        "mouse speed, keyboard layout, keep awake, end a process. Phones have their own tool. Prefer "
        "it over computer_settings and computer_control whenever an action below fits. "
        "Only 'Verified:' means done. A CONFIRMATION_PENDING answer means not done yet. "
        "For a job of several steps inside apps use pc_operator."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": " | ".join(ACTIONS)},
            "target": {"type": "STRING", "description":
                       "App, window title, device, network or process name. Empty "
                       "means the app in front"},
            "control": {"type": "STRING", "description":
                        "For press/right_click/double_click/set_text: the control's name or "
                        "its number from pc_info(section='controls')"},
            "value": {"type": "STRING", "description":
                      "resolution '1920x1080' or '1920x1080 60hz'; brightness, volume 0-100; "
                      "mouse_speed 1-10; key_repeat ms; keep_awake minutes (0 ends it); "
                      "on/off; text; keys like 'cmd+s'; move_window place: full, left, "
                      "right, top, bottom, center, top_left, top_right, bottom_left, "
                      "bottom_right, left_third, middle_third, right_third; "
                      "arrange_display: left, right, above, below"},
            "display": {"type": "STRING", "description":
                        "Monitor: 1 is main, 2 the second; or main, other, left, right, name"},
            "path": {"type": "STRING", "description": "Menu path, e.g. 'File > Save As'"},
            "x": {"type": "INTEGER", "description": "Position inside the display"},
            "y": {"type": "INTEGER", "description": "Position inside the display"},
            "width": {"type": "INTEGER", "description": "Window width"},
            "height": {"type": "INTEGER", "description": "Window height"},
            "background": {"type": "BOOLEAN", "description":
                           "open_app without taking the user's focus"},
        },
        "required": ["action"],
    },
    "handler": pc_control,
}
