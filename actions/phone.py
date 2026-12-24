"""phone: read and control the user's Android phones, over USB or Wi-Fi."""
from __future__ import annotations

import re
import time

from core import confirm
from core.pc import android, operator, ui
from core.pc.host import fail
from core.pc.phone_ui import Phone

_READS = {"contacts", "sms", "calls", "notifications", "files", "waiting"}
_SETTINGS = {"wifi", "bluetooth", "mobile_data", "airplane", "dnd", "dark_mode", "location",
             "battery_saver", "auto_rotate", "volume", "brightness"}
_DIRECT = {"key", "tap", "swipe", "open_app", "close_app", "open_url", "screenshot",
           "get_file", "alarm", "timer"}
_phones: dict[str, Phone] = {}           # the last screen read, for press and set_text


def _gate(title: str, detail: str, run) -> str:
    return confirm.request(key=f"phone:{title}", title=title, detail=detail,
                           run=lambda: str(run()))


def _number(serial: str, who: str) -> tuple[str, str, str]:
    """(number, name, error) for a typed number or a contact's name."""
    if re.fullmatch(r"[\d+\s()-]{3,}", who):
        return re.sub(r"[^\d+]", "", who), who, ""
    found = android.contacts(serial, who)
    if not found:
        return "", "", f"no contact called '{who}' on the phone; give the number"
    if len({n for _name, n in found}) > 1:
        return "", "", "several contacts match, ask which: " + "; ".join(
            f"{n} {p}" for n, p in found[:6])
    return found[0][1], found[0][0], ""


def _careful(ph: Phone, node: dict, action: str):
    """Tap one control, after a yes if it has consequences."""
    step = {"do": "hold" if action == "hold" else "press",
            **operator.pin(node, ph._snap["nodes"])}
    app = ph.current_app()
    why = operator.risky(step, app, "", operator._around(ph._snap["nodes"]))
    if not why:
        return operator.perform(step, app, ph)
    detail, go = operator.ask_first(ph, step, app, why)
    return _gate(f"On the phone, {why}", detail, go)


def _do(p: dict, player, speak) -> str:
    def log(text):
        if player:
            try:
                player.write_log(f"[Phone] {text}")
            except Exception:
                pass

    def finished(text):
        log(text)
        if speak:
            speak(f"[PHONE TASK] {text}")
    mode = str(p.get("screen") or "").lower()
    hidden = {"hidden": True, "background": True, "visible": False}.get(mode)
    return operator.start(str(p.get("value") or ""), "", log, finished,
                          wait=min(60.0, float(p.get("wait") or 6)),
                          surface=Phone(str(p.get("phone") or ""), hidden))


def phone(parameters: dict | None = None, response=None, player=None, speak=None,
          session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower().replace(" ", "_")
    which, value = str(p.get("phone") or ""), str(p.get("value") or "").strip()
    try:
        return str(_run(action, which, value, p, player, speak))
    except android.Unreadable as e:
        return f"Phone: COULD NOT READ ({e})"
    except (TypeError, ValueError) as e:
        return f"Failed: {action} got a value it cannot use ({e})."


def _run(action, which, value, p, player, speak):
    if action == "do":
        return _do(p, player, speak) if value else fail("say what to do on the phone")
    if action == "info":
        return android.info(which)
    if action == "apps":
        return android.apps(which)
    if action in _READS:
        return android.read(action, which, value, int(p.get("count") or 10))
    if action == "connect":
        return android.link(value)
    if action == "pair":
        return android.link(value, str(p.get("code") or ""))
    serial, err = android._target(which)
    if err:
        return fail(err)
    if action in _SETTINGS:
        def go():
            return android.setting(action, value, which)
        cuts = (action == "wifi" and value.lower() == "off") or \
            (action == "airplane" and value.lower() == "on")
        if cuts and (":" in serial or "_adb" in serial):
            return _gate(f"Turn phone {action} {value}", "Jarvis controls this phone over "
                         "Wi-Fi and will lose it until you reconnect.", go)
        return go()
    if action in ("screen", "press", "hold", "set_text", "scroll"):
        ph = _phones.setdefault(serial, Phone(serial))
        if action == "screen":
            nodes, err = ph.snapshot()
            return fail(err) if err else f"On the phone ({ph.current_app()}):\n" + \
                "\n".join(ui.line(n) for n in nodes[:150])
        if not ph._snap["nodes"] or not str(p.get("control") or "").strip().isdigit():
            ph.snapshot()                # a number refers to the list that was read out
        if action == "scroll":
            return ph.scroll(value or "down")
        want = p.get("control") or value
        node, err = ph.find_node(want)
        if not node:
            return fail(err)
        if action == "set_text":
            return ph.set_text(node["i"], value)

        return _careful(ph, node, action)
    if action == "key" and value.lower() == "enter":
        return _gate("Press Enter on the phone", "In a chat this sends the message.",
                     lambda: android.control("key", serial, value))
    if action == "tap":
        ph = _phones.setdefault(serial, Phone(serial))
        nodes, err = ph.snapshot()
        x, y = int(p.get("x") or -1), int(p.get("y") or -1)
        under = [n for n in nodes if n["x"] <= x <= n["x"] + n["w"]
                 and n["y"] <= y <= n["y"] + n["h"]]
        if under:                        # the smallest one there is what a finger hits
            return _careful(ph, min(under, key=lambda n: n["w"] * n["h"]), action)
        return _gate(f"Tap the phone at {x},{y}", "Jarvis cannot tell what is there.",
                     lambda: android.control("tap", serial, value, x, y))
    if action in _DIRECT:
        return android.control(action, serial, value, p.get("x"), p.get("y"),
                               p.get("x2"), p.get("y2"))
    if action == "send_file":
        return _gate(f"Copy {value.rsplit('/', 1)[-1]} to the phone", value,
                     lambda: android.control("send_file", serial, value))
    if action in ("call", "message", "whatsapp"):
        number, name, err = _number(serial, str(p.get("to") or (value if action == "call"
                                                               else "")).strip())
        if err:
            return fail(err)
        if action == "call":
            return _gate(f"Call {name} from the phone", number,
                         lambda: android.control("call", serial, number))
        if not value:
            return fail("say what to write")
        app = "WhatsApp" if action == "whatsapp" else "SMS"
        url = android.message_link("whatsapp" if action == "whatsapp" else "sms", number, value)

        def send():
            ph = Phone(serial, None)
            try:
                opened = ph.open_link(url)
                if not opened.ok:
                    return opened
                for _ in range(8):
                    nodes, _err = ph.snapshot()
                    button = next((n for n in nodes if n["role"] != "text field" and re.match(
                        r"send\b", n["name"].lower()) and n["enabled"]), None)
                    ready = any(n["role"] == "text field" and value in n["value"]
                                for n in nodes)
                    if button and ready:
                        out = ph.press(button["i"])
                        nodes, _err = ph.snapshot()
                        gone = not any(n["role"] == "text field" and value in n["value"]
                                       for n in nodes)
                        shown = any(value[:60] in n["name"] for n in nodes)
                        out.message = f"{app} message to {name}"
                        out.verified = gone and shown
                        return out
                    time.sleep(0.8)
                return fail(f"{app} opened, but its Send button did not appear; nothing sent")
            finally:
                ph.close()
        return _gate(f"Send {app} to {name}", f"{number}\nText: {value}", send)
    return fail(f"unknown phone action '{action}'")


TOOL = {
    "name": "phone",
    "description": (
        "Full control of the user's Android phone(s) from this computer. 'do' hands over a "
        "whole job in any app (\"open YouTube and play X\", \"turn on hotspot\"): Jarvis "
        "sees the phone's controls, taps, types any language, checks the result, and works "
        "on a hidden second screen while the user is using the phone. Also direct: info, "
        "apps, screen, notifications, sms, calls, contacts, files; waiting (who is still "
        "waiting for the user's answer: texts, missed calls, unread chats); open_app, close_app, "
        "open_url, press, hold, set_text, scroll, key, tap, swipe, screenshot; call, "
        "message, whatsapp; wifi, bluetooth, mobile_data, airplane, dnd, dark_mode, "
        "location, battery_saver, auto_rotate, volume, brightness; alarm, timer; send_file, "
        "get_file; pair, connect (Wi-Fi). Sending, calling and deleting wait for an "
        "on-screen yes. iPhones cannot be controlled this way."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "One of the actions named above"},
            "value": {"type": "STRING", "description":
                      "do: the full task with every detail. message/whatsapp: the text. "
                      "Settings: on, off or 0-100. open_app/close_app: app name. open_url: "
                      "address. set_text: the text. scroll: down, up, left, right. key: home, "
                      "back, recent, play_pause, next, hang_up... alarm: HH:MM. timer: "
                      "seconds. sms/contacts: words to look for. files: folder. send_file/"
                      "get_file: path. pair/connect: ip:port"},
            "phone": {"type": "STRING", "description": "Which phone, by model, if several"},
            "to": {"type": "STRING", "description": "Contact name or number for call, "
                                                    "message, whatsapp"},
            "control": {"type": "STRING", "description": "For press, hold, set_text: the "
                                                         "control's name or its number from "
                                                         "action screen"},
            "screen": {"type": "STRING", "description": "For do: hidden or visible. Leave out "
                                                        "to decide by whether the phone is "
                                                        "in use"},
            "code": {"type": "STRING", "description": "For pair: the 6-digit code"},
            "count": {"type": "INTEGER", "description": "How many entries to read"},
            "x": {"type": "INTEGER"}, "y": {"type": "INTEGER"},
            "x2": {"type": "INTEGER"}, "y2": {"type": "INTEGER"},
        },
        "required": ["action"],
    },
    "handler": phone,
}
