"""Android phones over adb: information and control.

adb only works after the user turns on USB debugging and accepts the prompt on
the phone, so a phone that is plugged in but not listed is reported as
"not authorised", never as missing.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from core.pc.host import MAC, WIN, Outcome, Result, fail, have, run

_KEYS = {"home": 3, "back": 4, "recent": 187, "power": 26, "wake": 224,
         "sleep": 223, "enter": 66, "delete": 67, "volume_up": 24,
         "volume_down": 25, "mute": 164, "play_pause": 85, "next": 87,
         "previous": 88, "camera": 27, "menu": 82, "search": 84, "answer": 5,
         "hang_up": 6, "end_call": 6, "tab": 61, "pause": 127, "play": 126,
         "stop": 86, "screenshot": 120, "assistant": 219}

HELP = ("On the phone: Settings > About phone > tap Build number 7 times, then "
        "Developer options > USB debugging on, then accept the prompt.")


def adb_path() -> str | None:
    found = have("adb")
    if found:
        return found
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    roots = [Path(sdk)] if sdk else []
    home = Path.home()
    roots += ([home / "Library/Android/sdk"] if MAC else
              [Path(os.environ.get("LOCALAPPDATA", home)) / "Android/Sdk"] if WIN else
              [home / "Android/Sdk"])
    for r in roots:
        exe = r / "platform-tools" / ("adb.exe" if WIN else "adb")
        if exe.is_file():
            return str(exe)
    return None


def parse_devices(text: str) -> list[dict]:
    out = []
    for line in (text or "").splitlines()[1:]:
        m = re.match(r"(\S+)\s+(device|unauthorized|offline|recovery)\b(.*)", line)
        if m:
            model = re.search(r"model:(\S+)", m.group(3))
            out.append({"serial": m.group(1),
                        "model": model.group(1).replace("_", " ") if model else "",
                        "state": {"device": "ready to control",
                                  "unauthorized": "waiting for the prompt on the phone"
                                  }.get(m.group(2), m.group(2))})
    return out


def devices() -> list[dict]:
    exe = adb_path()
    return one_each(parse_devices(run([exe, "devices", "-l"], 10).out)) if exe else []


_hardware: dict[str, str] = {}


def _own_serial(serial: str) -> str:
    """The phone's own serial number, also when it is linked over Wi-Fi."""
    m = re.match(r"adb-([^-]+)-\w+\._adb", serial)
    if m:
        return m.group(1)
    if ":" not in serial:
        return serial
    if serial not in _hardware:
        got = _sh(serial, "getprop", "ro.serialno", timeout=4).out.strip()
        if not got:
            return serial
        _hardware[serial] = got
    return _hardware[serial]


def one_each(found: list[dict]) -> list[dict]:
    """One entry per phone. The same phone on USB and Wi-Fi is not two phones;
    the link that works wins, USB first."""
    best: dict[str, dict] = {}
    for d in found:
        ready = d["state"] == "ready to control"
        d["hardware"] = _own_serial(d["serial"]) if ready else d["serial"]
        d["wifi"] = ":" in d["serial"] or "._adb" in d["serial"]
        old = best.get(d["hardware"])
        if old is None or (ready, not d["wifi"]) > (
                old["state"] == "ready to control", not old["wifi"]):
            best[d["hardware"]] = d
    return list(best.values())


def _target(which: str = "") -> tuple[str, str]:
    """(serial, error)."""
    if not adb_path():
        return "", "adb is not installed (Android platform-tools)"
    ready = [d for d in devices() if d["state"] == "ready to control"]
    if which:
        w = which.lower()
        ready = [d for d in ready
                 if w in d["serial"].lower() or w in d["model"].lower()]
    if not ready:
        return "", f"no phone is authorised for control. {HELP}"
    if len(ready) > 1:
        names = ", ".join(d["model"] or d["serial"] for d in ready)
        return "", f"several phones are ready ({names}); say which one"
    return ready[0]["serial"], ""


def _sh(serial: str, *args: str, timeout: float = 15) -> Result:
    """adb joins its arguments into one remote shell line, so each value is
    quoted for that shell."""
    import shlex
    return run([adb_path(), "-s", serial, "shell",
                " ".join(shlex.quote(a) for a in args)], timeout)


def info(which: str = "") -> str:
    if not which:
        ready = [d["serial"] for d in devices() if d["state"] == "ready to control"]
        if len(ready) > 1:
            return "\n".join(info(s) for s in ready)
    serial, err = _target(which)
    if err:
        return f"Phone: COULD NOT READ ({err})"
    get = lambda p: _sh(serial, "getprop", p).out.strip()      # noqa: E731
    batt = _sh(serial, "dumpsys", "battery").out
    level = re.search(r"level: (\d+)", batt)
    status = re.search(r"status: (\d)", batt)
    size = re.search(r"(\d+x\d+)", _sh(serial, "wm", "size").out)
    df = _sh(serial, "df", "-k", "/data").out.splitlines()
    free = ""
    if len(df) > 1 and len(df[-1].split()) >= 4 and df[-1].split()[3].isdigit():
        free = f", {int(df[-1].split()[3]) / 1e6:.0f} GB free"
    charging = " (charging)" if status and status.group(1) in "25" else ""
    return (f"Phone {get('ro.product.manufacturer')} {get('ro.product.model')}: "
            f"battery {level.group(1) + '%' if level else 'unknown'}{charging}, "
            f"Android {get('ro.build.version.release')}, "
            f"screen {size.group(1) if size else 'unknown'}{free}.")


def apps(which: str = "") -> str:
    serial, err = _target(which)
    if err:
        return f"Phone: COULD NOT READ ({err})"
    names = sorted(re.findall(r"package:(\S+)",
                              _sh(serial, "pm", "list", "packages", "-3").out))
    return f"{len(names)} installed apps: " + ", ".join(names)


def _front_app(serial: str) -> str:
    m = re.search(r"(?:mCurrentFocus|topResumedActivity).*?\s([\w.]+)/",
                  _sh(serial, "dumpsys", "activity", "activities").out)
    return m.group(1) if m else ""


def control(action: str, which: str = "", value: str = "", x=None, y=None,
            x2=None, y2=None) -> Outcome:
    serial, err = _target(which)
    if err:
        return fail(err)
    if action == "key":
        code = _KEYS.get(value.lower().strip().replace(" ", "_"))
        if code is None:
            return fail(f"unknown phone key '{value}'. Keys: {', '.join(_KEYS)}")
        r = _sh(serial, "input", "keyevent", str(code))
        return Outcome(r.ok, f"pressed {value} on the phone" if r.ok else r.why)
    if action == "tap":
        r = _sh(serial, "input", "tap", str(int(x)), str(int(y)))
        return Outcome(r.ok, f"tapped {x},{y} on the phone" if r.ok else r.why)
    if action == "swipe":
        r = _sh(serial, "input", "swipe", *(str(int(v)) for v in (x, y, x2, y2)), "300")
        return Outcome(r.ok, "swiped on the phone" if r.ok else r.why)
    if action == "type":
        if not value.isascii():
            return fail("adb can only type plain English letters on a phone")
        r = _sh(serial, "input", "text", value.replace("%", "%%").replace(" ", "%s"))
        return Outcome(r.ok, "typed on the phone" if r.ok else r.why)
    if action == "open_app":
        pkgs = re.findall(r"package:(\S+)", _sh(serial, "pm", "list", "packages").out)
        want = re.sub(r"\W", "", value.lower())
        hits = [p for p in pkgs if p == value] or \
            [p for p in pkgs if want and want in p.lower().split(".")] or \
            [p for p in pkgs if want and want in re.sub(r"\W", "", p.lower())]
        if not hits:
            return fail(f"no app matching '{value}' on the phone")
        if len(hits) > 1:
            return fail(f"several apps match '{value}': {', '.join(hits[:6])}")
        _sh(serial, "monkey", "-p", hits[0], "-c",
            "android.intent.category.LAUNCHER", "1")
        time.sleep(1.5)
        seen = _front_app(serial)
        return Outcome(True, f"opened {hits[0]} on the phone", seen == hits[0])
    if action == "open_url":
        if not re.match(r"https?://", value):
            return fail("give a full http(s) address")
        r = _sh(serial, "am", "start", "-a", "android.intent.action.VIEW", "-d", value)
        return Outcome(r.ok and "Error" not in r.out, "opened the link on the phone"
                       if r.ok else r.why)
    if action == "screenshot":
        dest = Path.home() / "Pictures" / f"phone_{time.strftime('%Y%m%d_%H%M%S')}.png"
        dest.parent.mkdir(exist_ok=True)
        remote = "/sdcard/jarvis_shot.png"
        _sh(serial, "screencap", "-p", remote)
        r = run([adb_path(), "-s", serial, "pull", remote, dest], 30)
        _sh(serial, "rm", remote)
        good = r.ok and dest.is_file() and dest.stat().st_size > 1000
        return Outcome(good, f"saved the phone screen to {dest}" if good else r.why, good)
    if action == "send_file":
        src = Path(value).expanduser()
        if not src.is_file():
            return fail(f"no such file: {src}")
        r = run([adb_path(), "-s", serial, "push", src, "/sdcard/Download/"], 300)
        size = _sh(serial, "stat", "-c", "%s", f"/sdcard/Download/{src.name}").out.strip()
        return Outcome(r.ok, f"copied {src.name} to the phone's Download folder"
                       if r.ok else r.why, size == str(src.stat().st_size))
    if action == "call":
        number = re.sub(r"[^\d+*#]", "", value)
        if len(number) < 3:
            return fail("give a phone number")
        r = _sh(serial, "am", "start", "-a", "android.intent.action.CALL",
                "-d", f"tel:{number}")
        time.sleep(1.5)
        ringing = re.search(r"mCallState=[12]", _sh(serial, "dumpsys",
                                                    "telephony.registry").out)
        if ringing:
            return Outcome(True, f"calling {number}", True)
        return Outcome(r.ok and "Error" not in r.out, f"started a call to {number}"
                       if r.ok else r.why)
    if action == "close_app":
        hits = [p for p in re.findall(r"package:(\S+)", _sh(serial, "pm", "list",
                                                           "packages").out)]
        from core.pc.phone_ui import pick_app
        pkg, err = pick_app(value, {p: p for p in hits})
        if err:
            return fail(err)
        _sh(serial, "am", "force-stop", pkg)
        return Outcome(True, f"closed {value} on the phone",
                       not _sh(serial, "pidof", pkg).out.strip())
    if action == "get_file":
        dest = Path.home() / "Downloads" / Path(value).name
        if not value.startswith("/") or dest.exists():
            return fail(f"{dest} already exists" if dest.exists() else
                        "give the full path on the phone, like /sdcard/Download/a.pdf")
        r = run([adb_path(), "-s", serial, "pull", value, dest], 300)
        size = _sh(serial, "stat", "-c", "%s", value).out.strip()
        good = r.ok and dest.is_file()
        return Outcome(good, f"copied to {dest}" if good else r.why,
                       good and size == str(dest.stat().st_size))
    if action in ("alarm", "timer"):
        base = ("am", "start", "-a", f"android.intent.action.SET_{action.upper()}",
                "--ez", "android.intent.extra.alarm.SKIP_UI", "true")
        if action == "alarm":
            m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", value.strip())
            if not m or int(m[1]) > 23 or int(m[2]) > 59:
                return fail("give the alarm time as 24-hour HH:MM")
            args = ("--ei", "android.intent.extra.alarm.HOUR", m[1],
                    "--ei", "android.intent.extra.alarm.MINUTES", m[2])
        else:
            if not value.strip().isdigit():
                return fail("give the timer length in seconds")
            args = ("--ei", "android.intent.extra.alarm.LENGTH", value.strip())
        r = _sh(serial, *base, *args)
        good = r.ok and "Error" not in r.out + r.err
        return Outcome(good, f"{action} for {value} handed to the phone's clock" if good
                       else (r.out + r.err)[-200:])
    return fail(f"unknown phone action '{action}'")


# ── Screen state ────────────────────────────────────────────────────────────

def wake(serial: str) -> str:
    """Screen on and swiped open. Returns why not, or ''. A PIN or pattern stays
    the owner's: it is never asked for, stored or typed."""
    if "mWakefulness=Awake" not in _sh(serial, "dumpsys", "power").out:
        _sh(serial, "input", "keyevent", "224")
        time.sleep(0.8)
    locked = lambda: re.search(r"(isKeyguardShowing|mDreamingLockscreen)=true",  # noqa: E731
                               _sh(serial, "dumpsys", "window").out)
    if locked():
        _sh(serial, "wm", "dismiss-keyguard")
        time.sleep(1.0)
        if locked():
            return "the phone is locked; unlock it once with your PIN or finger"
    return ""


# ── Reading what is on it ───────────────────────────────────────────────────

class Unreadable(RuntimeError):
    """The phone did not give the data. That is not the same as having none."""


def _checked(r: Result) -> str:
    if not r.ok or re.search(r"Error while accessing|SecurityException|Permission Denial",
                             r.out[:2000] + r.err):
        raise Unreadable(r.why if not r.ok else (r.err or r.out).strip()[:150])
    return r.out


def _rows(serial: str, uri: str, fields: str, sort: str = "", where: str = "") -> list[dict]:
    """A content provider as dicts. Values may hold commas and line breaks, so a
    row is split at the known field names, not at commas."""
    args = ["content", "query", "--uri", uri, "--projection", fields]
    if sort:
        args += ["--sort", sort]
    if where:
        args += ["--where", where]
    text = _checked(_sh(serial, *args, timeout=25))
    names = fields.split(":")
    out = []
    for block in re.split(r"(?m)^Row: \d+ ", text)[1:]:
        m = re.match(", ".join(f"{re.escape(n)}=(.*?)" for n in names) + r"\s*\Z", block, re.S)
        if m:
            out.append(dict(zip(names, (v.strip() for v in m.groups()))))
    return out


def _when(ms: str) -> str:
    return time.strftime("%d %b %H:%M", time.localtime(int(ms) / 1000)) if ms.isdigit() else ""


def contacts(serial: str, name: str = "") -> list[tuple[str, str]]:
    from memory.archive import skeleton
    rows = {(r["display_name"], re.sub(r"[\s-]", "", r["data1"])) for r in _rows(
        serial, "content://com.android.contacts/data/phones", "display_name:data1")}
    if name:
        low, sound = name.lower(), skeleton(name.split()[0])
        near = {r for r in rows if low in r[0].lower()}
        rows = near or {r for r in rows if len(sound) >= 3 and
                        sound in [skeleton(w) for w in r[0].split()]}
    return sorted(rows)


def notifications(serial: str) -> list[dict]:
    """What the shade shows, newest last."""
    text = _sh(serial, "dumpsys", "notification", "--noredact", timeout=20)
    text = _checked(text)
    text = text.split("mSnoozeHelper")[0]
    out = []
    for block in text.split("NotificationRecord(")[1:]:
        pkg = re.search(r"pkg=(\S+)", block)
        get = lambda k: (re.search(rf"android\.{k}=(?:String|SpannableString|"  # noqa: E731
                                   rf"SpannableStringBuilder) \((.*?)\)\n", block, re.S)
                         or [None, ""])[1].strip()
        title, body = get("title"), get("bigText") or get("text")
        if pkg and (title or body):
            item = {"app": pkg.group(1), "title": title, "text": body}
            if item not in out:
                out.append(item)
    return out


_CHATS = {"com.whatsapp": "WhatsApp", "com.whatsapp.w4b": "WhatsApp", "org.telegram.messenger":
          "Telegram", "com.facebook.orca": "Messenger", "com.imo.android.imoim": "imo",
          "com.viber.voip": "Viber", "org.thoughtcrime.securesms": "Signal",
          "com.instagram.android": "Instagram", "com.discord": "Discord"}


def _tail(number: str) -> str:
    """The digits that stay the same with and without a country code."""
    return re.sub(r"\D", "", number)[-10:]


def unanswered(texts: list[dict], calls: list[dict], shade: list[dict], names: dict[str, str],
               now: float, days: int = 7) -> list[tuple[float, str]]:
    """(since, line) for everyone whose last word had no answer, longest wait first."""
    since, out = (now - days * 86400) * 1000, []
    last: dict[str, dict] = {}
    for r in sorted(texts, key=lambda r: int(r["date"] or 0)):
        last[_tail(r["address"])] = r
    talked: dict[str, int] = {}
    for c in calls:
        if c["type"] == "2" or c["type"] == "1":
            talked[_tail(c["number"])] = max(talked.get(_tail(c["number"]), 0), int(c["date"]))
    for who, r in last.items():
        # Companies write from a name or a short number; nobody waits there.
        if r["type"] != "1" or len(who) < 10 or int(r["date"]) < since \
                or talked.get(who, 0) > int(r["date"]):
            continue
        out.append((int(r["date"]) / 1000, f"{names.get(who, r['address'])} (SMS): "
                                           f"{' '.join(r['body'].split())[:120]}"))
    missed: dict[str, list[int]] = {}
    for c in calls:
        who, at = _tail(c["number"]), int(c["date"])
        if c["type"] in ("3", "5") and len(who) >= 10 and at >= since \
                and talked.get(who, 0) < at and not (
                    last.get(who, {}).get("type") == "2" and int(last[who]["date"]) > at):
            missed.setdefault(who, []).append(at)
    for who, ats in missed.items():
        times = f", {len(ats)} times" if len(ats) > 1 else ""
        out.append((max(ats) / 1000, f"{names.get(who, who)} (missed call{times})"))
    for n in shade:
        if n["app"] in _CHATS and n["title"] and n["title"].lower() != _CHATS[n["app"]].lower():
            out.append((now, f"{n['title']} ({_CHATS[n['app']]}, unread): {n['text'][:120]}"))
    return sorted(out)


def _waiting(serial: str) -> str:
    texts = _rows(serial, "content://sms", "address:date:type:body", "date DESC LIMIT 500")
    calls = _rows(serial, "content://call_log/calls", "number:type:date", "date DESC LIMIT 300")
    names = {_tail(number): name for name, number in contacts(serial)}
    got = unanswered(texts, calls, notifications(serial), names, time.time())
    limits = ("\n(Chat apps show only what is still unread in the notification shade; a chat that "
              "was opened but not answered is not visible to me.)")
    if not got:
        return "Nobody is waiting in SMS, calls or unread chats of the last 7 days." + limits
    return f"{len(got)} waiting for an answer, longest first:\n" + "\n".join(
        f"{time.strftime('%a %d %b %H:%M', time.localtime(at))} {text}" for at, text in got[:25]
    ) + limits


def notify(text: str) -> bool:
    """Show a line in the shade of every connected phone. Whether one took it."""
    took = False
    for d in one_each(devices()):
        if d["state"] == "ready to control":
            took |= _sh(d["serial"], "cmd", "notification", "post", "-S", "bigtext", "-t",
                        "Jarvis", "jarvis-reminder", text, timeout=8).ok
    return took


def read(what: str, which: str = "", query: str = "", count: int = 10) -> str:
    serial, err = _target(which)
    if err:
        return f"Phone: COULD NOT READ ({err})"
    try:
        return _read(serial, what, query, count)
    except Unreadable as e:
        return f"Phone: COULD NOT READ the {what} ({e})"


def _read(serial: str, what: str, query: str, count: int) -> str:
    if what == "waiting":
        return _waiting(serial)
    if what == "contacts":
        got = contacts(serial, query)
        if not got and query:
            return f"No contact like '{query}' on the phone."
        return f"{len(got)} contacts: " + "; ".join(f"{n} {p}" for n, p in got[:25])
    if what == "sms":
        rows = _rows(serial, "content://sms/inbox", "address:date:body", "date DESC LIMIT 200")
        q = query.lower()
        rows = [r for r in rows if not q or q in r["address"].lower() or q in r["body"].lower()]
        return "\n".join(f"{_when(r['date'])} {r['address']}: {r['body'][:300]}"
                         for r in rows[:count]) or "No matching text messages."
    if what == "calls":
        kind = {"1": "in", "2": "out", "3": "missed", "5": "rejected"}
        rows = _rows(serial, "content://call_log/calls", "number:name:type:date",
                     "date DESC LIMIT 50")
        return "\n".join(f"{_when(r['date'])} {kind.get(r['type'], '?')} "
                         f"{r['name'] if r['name'] not in ('', 'NULL') else r['number']}"
                         for r in rows[:count]) or "The call log is empty."
    if what == "notifications":
        rows = notifications(serial)
        return "\n".join(f"{r['app'].rsplit('.', 1)[-1]}: {r['title']} — {r['text'][:200]}"
                         for r in rows[-count:]) or "No notifications."
    if what == "files":
        folder = query or "/sdcard/Download"
        r = _sh(serial, "ls", "-la", folder)
        return r.out[:3000] if r.ok else f"Phone: COULD NOT READ ({r.why})"
    return f"Failed: cannot read '{what}'"


# ── Settings, each read back ────────────────────────────────────────────────

def _flag(serial, on, set_cmd, get_cmd, is_on, name) -> Outcome:
    r = _sh(serial, *set_cmd)
    for _ in range(8):
        time.sleep(0.5)
        if bool(is_on(_sh(serial, *get_cmd).out.lower())) == on:
            return Outcome(True, f"phone {name} is {'on' if on else 'off'}", True)
    return Outcome(r.ok, f"asked the phone to turn {name} {'on' if on else 'off'}"
                   if r.ok else r.why)


def setting(name: str, value, which: str = "") -> Outcome:
    serial, err = _target(which)
    if err:
        return fail(err)
    on = str(value).lower() in ("on", "true", "1", "yes", "enable")
    word = "enable" if on else "disable"
    get = lambda ns, k: ("settings", "get", ns, k)                  # noqa: E731
    one = lambda t: t.strip() not in ("0", "null", "")              # noqa: E731
    flags = {
        "wifi": (("svc", "wifi", word), get("global", "wifi_on"), one),
        "bluetooth": (("cmd", "bluetooth_manager", word), get("global", "bluetooth_on"), one),
        "mobile_data": (("svc", "data", word), get("global", "mobile_data"), one),
        "airplane": (("cmd", "connectivity", "airplane-mode", word),
                     get("global", "airplane_mode_on"), one),
        "dnd": (("cmd", "notification", "set_dnd", "priority" if on else "off"),
                get("global", "zen_mode"), one),
        "dark_mode": (("cmd", "uimode", "night", "yes" if on else "no"),
                      ("cmd", "uimode", "night"), lambda t: "yes" in t),
        "battery_saver": (("cmd", "power", "set-mode", "1" if on else "0"),
                          get("global", "low_power"), one),
        "auto_rotate": (("settings", "put", "system", "accelerometer_rotation",
                         "1" if on else "0"), get("system", "accelerometer_rotation"), one),
        "location": (("cmd", "location", "set-location-enabled", str(on).lower()),
                     ("cmd", "location", "is-location-enabled"), lambda t: "true" in t),
    }
    if name in flags:
        return _flag(serial, on, *flags[name], name.replace("_", " "))
    try:
        percent = max(0, min(100, float(str(value).strip("% "))))
    except ValueError:
        return fail(f"give {name} a number from 0 to 100, or on/off")
    if name == "volume":
        top = re.search(r"\[\d+\.\.(\d+)\]", _sh(
            serial, "cmd", "media_session", "volume", "--stream", "3", "--get").out)
        if not top:
            return fail("this phone does not report its volume")
        want = round(percent / 100 * int(top.group(1)))
        _sh(serial, "cmd", "media_session", "volume", "--stream", "3", "--set", str(want))
        now = re.search(r"volume is (\d+)", _sh(
            serial, "cmd", "media_session", "volume", "--stream", "3", "--get").out)
        return Outcome(True, f"phone media volume is {percent:.0f}%",
                       bool(now) and int(now.group(1)) == want)
    if name == "brightness":
        _sh(serial, "settings", "put", "system", "screen_brightness_mode", "0")
        # The slider runs over a curve; the stored value is its square.
        want = max(1, round((percent / 100) ** 2 * 255))
        _sh(serial, "settings", "put", "system", "screen_brightness", str(want))
        now = _sh(serial, *get("system", "screen_brightness")).out.strip()
        return Outcome(True, f"phone brightness is {percent:.0f}%", now == str(want))
    return fail(f"unknown phone setting '{name}'. Known: {', '.join(flags)}, volume, brightness")


# ── Getting connected ───────────────────────────────────────────────────────

def link(address: str, code: str = "") -> Outcome:
    """Control over Wi-Fi: pair once with the code the phone shows, then connect."""
    exe = adb_path()
    if not exe:
        return fail("adb is not installed (Android platform-tools)")
    if not re.fullmatch(r"[\w.-]+(:\d{2,5})?", address or ""):
        return fail("give the address the phone shows under Wireless debugging, like "
                    "192.168.0.5:37123")
    if code:
        r = run([exe, "pair", address, re.sub(r"\D", "", code)], 30)
        good = "success" in (r.out + r.err).lower()
        return Outcome(good, "the phone is paired; now connect" if good else
                       (r.out + r.err).strip()[-200:], good)
    r = run([exe, "connect", address], 20)
    good = "connected to" in r.out.lower()
    return Outcome(good, f"connected to the phone at {address}" if good else
                   (r.out + r.err).strip()[-200:], good)


def message_link(kind: str, number: str, text: str) -> str:
    """Opens the chat with the words filled in. Sending is a separate press."""
    from urllib.parse import quote
    number = re.sub(r"[^\d+]", "", number)
    if kind == "whatsapp":
        digits = number.lstrip("+")
        if digits.startswith("01") and len(digits) == 11:
            digits = "88" + digits           # a Bangladeshi number written locally
        return f"https://wa.me/{digits}?text={quote(text)}"
    return f"smsto:{number}?body={quote(text)}"
