"""A phone's screen as the operator sees it: named controls, not pixels.

Two drivers with the same methods:
  _Fast  the uiautomator2 helper, run from the phone's temp folder (nothing is
         installed). Reads the screen in a quarter second, types any language,
         and can open a hidden second screen, so Jarvis works in an app while
         the owner keeps using the phone.
  _Plain adb alone. Slower, English letters only, on the visible screen.
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from core.pc import android, ui
from core.pc.host import Outcome, fail, run

_ROLES = (("EditText", "text field"), ("AutoComplete", "text field"), ("Switch", "switch"),
          ("CheckBox", "checkbox"), ("RadioButton", "radio button"), ("Button", "button"),
          ("SeekBar", "slider"), ("Spinner", "menu"), ("Image", "image"),
          ("TextView", "text"), ("WebView", "web page"))
# What people call an app and what its package is called rarely agree.
ALIASES = {
    "messenger": "com.facebook.orca", "facebook": "com.facebook.katana",
    "fb": "com.facebook.katana", "whatsapp": "com.whatsapp", "instagram":
    "com.instagram.android", "insta": "com.instagram.android", "telegram":
    "org.telegram.messenger", "imo": "com.imo.android.imoim", "youtube":
    "com.google.android.youtube", "gmail": "com.google.android.gm", "chrome":
    "com.android.chrome", "maps": "com.google.android.apps.maps", "google maps":
    "com.google.android.apps.maps", "play store": "com.android.vending", "photos":
    "com.google.android.apps.photos", "tiktok": "com.zhiliaoapp.musically", "x":
    "com.twitter.android", "twitter": "com.twitter.android", "settings":
    "com.android.settings", "bkash": "com.bKash.customerapp", "nagad": "com.konasl.nagad",
    "google": "com.google.android.googlequicksearchbox", "drive":
    "com.google.android.apps.docs", "keep": "com.google.android.keep", "spotify":
    "com.spotify.music", "netflix": "com.netflix.mediaclient", "linkedin":
    "com.linkedin.android", "meet": "com.google.android.apps.tachyon"}


# ── Reading ─────────────────────────────────────────────────────────────────

def parse(xml: str) -> list[dict]:
    """Screen dump to the operator's node list. A tappable row without a name of
    its own takes the words inside it; an icon falls back to its resource id."""
    xml = xml[xml.find("<?xml"):] if "<?xml" in xml else xml
    end = xml.rfind("</hierarchy>")
    try:
        root = ET.fromstring(xml[:end + 12] if end > 0 else xml)
    except ET.ParseError:
        return []
    out: list[dict] = []

    def words(el) -> list[str]:
        got = []
        for c in el.iter():
            t = (c.get("text") or c.get("content-desc") or "").strip()
            if t and t not in got:
                got.append(t)
        return got

    def walk(el, covered: bool):
        m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", el.get("bounds") or "")
        here = covered
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            cls = (el.get("class") or "").rsplit(".", 1)[-1]
            role = next((r for k, r in _ROLES if k in cls), "")
            tap = el.get("clickable") == "true" or el.get("long-clickable") == "true" \
                or el.get("checkable") == "true"
            field = role == "text field"
            text, desc = (el.get("text") or "").strip(), (el.get("content-desc") or "").strip()
            secret = el.get("password") == "true"
            hint = (el.get("hint") or "").strip()
            name = (desc or hint) if field else (text or desc)
            if tap and not name and not field:
                name = " | ".join(words(el))[:120]
            if not name:
                rid = (el.get("resource-id") or "").rsplit("/", 1)[-1]
                name = rid.replace("_", " ") if (tap or field) else ""
            shown = x2 > x1 and y2 > y1
            if shown and (tap or field or (name and not covered)):
                out.append({
                    "i": len(out) + 1, "name": name[:200],
                    "role": role if role not in ("", "text", "image") or not tap else "button",
                    "value": "" if secret or not field else text, "secret": secret,
                    "selected": "true" in (el.get("checked"), el.get("selected")),
                    "enabled": el.get("enabled") != "false", "x": x1, "y": y1,
                    "w": x2 - x1, "h": y2 - y1, "pid": 0, "ref": None})
                out[-1]["role"] = out[-1]["role"] or "text"
                here = covered or (tap and not field)   # its words are already in the name
        for c in el:
            walk(c, here)
    walk(root, False)
    return out


# ── Drivers ─────────────────────────────────────────────────────────────────

class _Plain:
    hidden = False

    def __init__(self, serial: str):
        self.serial = serial

    def sh(self, *args, timeout=15):
        return android._sh(self.serial, *[str(a) for a in args], timeout=timeout)

    def dump(self) -> str:
        return run([android.adb_path(), "-s", self.serial, "exec-out", "uiautomator",
                    "dump", "/dev/tty"], 20).out

    def tap(self, x, y, hold=False):
        self.sh("input", *(("swipe", x, y, x, y, 700) if hold else ("tap", x, y)))

    def swipe(self, x1, y1, x2, y2):
        self.sh("input", "swipe", x1, y1, x2, y2, 350)

    def key(self, code: int):
        self.sh("input", "keyevent", code)

    def fill(self, node: dict, text: str) -> str:
        if not text.isascii():
            return ("typing this language needs the phone helper: "
                    "pip install uiautomator2")
        self.tap(node["x"] + node["w"] // 2, node["y"] + node["h"] // 2)
        time.sleep(0.4)
        self.sh("input", "keyevent", "KEYCODE_MOVE_END")
        if node["value"]:
            self.sh("input", "keyevent", *["67"] * min(len(node["value"]), 250))
        self.sh("input", "text", text.replace("%", "%%").replace(" ", "%s"))
        return ""

    def launch(self, component: str) -> str:
        r = self.sh("am", "start", "-n", component)
        return "" if r.ok and "Error" not in r.out + r.err else (r.out + r.err)[-200:]

    def link(self, url: str) -> str:
        r = self.sh("am", "start", "-a", "android.intent.action.VIEW", "-d", url)
        return "" if r.ok and "Error" not in r.out + r.err else (r.out + r.err)[-200:]

    def shot(self) -> bytes | None:
        try:
            got = subprocess.run([android.adb_path(), "-s", self.serial, "exec-out",
                                  "screencap", "-p"], capture_output=True, timeout=20).stdout
            return got if got[:4] == b"\x89PNG" else None
        except (OSError, subprocess.SubprocessError):
            return None

    def close(self):
        pass


class _Fast(_Plain):
    def __init__(self, serial: str, hidden: bool):
        super().__init__(serial)
        import os
        from pathlib import Path

        import uiautomator2
        exe = android.adb_path()
        folder = str(Path(exe).parent)
        if folder not in os.environ.get("PATH", ""):
            os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + folder
        helper = Path(uiautomator2.__file__).parent / "assets" / "u2.apk"
        size = self.sh("stat", "-c", "%s", "/data/local/tmp/u2.apk").out.strip()
        if helper.is_file() and size != str(helper.stat().st_size):
            # The library's own copy step fails on some phones; adb's does not.
            run([exe, "-s", serial, "push", helper, "/data/local/tmp/u2.apk"], 60)
        self.d = uiautomator2.connect(serial)
        self.screen, self.hidden = 0, False
        if hidden:
            try:
                self.screen = self.d.create_virtual_display(
                    "jarvis", ime_policy=uiautomator2.DISPLAY_IME_POLICY_HIDE
                    if hasattr(uiautomator2, "DISPLAY_IME_POLICY_HIDE") else 1)
                self.hidden = True
            except Exception as e:           # Android 13 and older, or refused
                print(f"[Phone] no hidden screen here ({e}); using the visible one")
        self.on = self.d.display(self.screen) if self.screen else self.d

    def dump(self) -> str:
        return self.on.dump_hierarchy()

    def tap(self, x, y, hold=False):
        if hold:
            self.on.long_click(x, y)
        else:
            self.on.click(x, y)

    def swipe(self, x1, y1, x2, y2):
        self.on.swipe(x1, y1, x2, y2, steps=25)

    def key(self, code: int):
        if self.screen:
            self.sh("input", "-d", self.screen, "keyevent", code)
        else:
            super().key(code)

    def fill(self, node: dict, text: str) -> str:
        cx, cy = node["x"] + node["w"] // 2, node["y"] + node["h"] // 2

        def here(el) -> bool:
            b = el.info["bounds"]
            return b["left"] <= cx <= b["right"] and b["top"] <= cy <= b["bottom"]
        for find in ({"focused": True, "className": "android.widget.EditText"},
                     {"className": "android.widget.EditText"}, {"focused": True}):
            els = self.on(**find)
            for n in range(min(els.count, 12)):
                if here(els[n]):
                    els[n].set_text(text)
                    return ""
            if "focused" in find:
                self.tap(cx, cy)
                time.sleep(0.5)
        return "the text field did not take the text"

    def _start(self, *args) -> str:
        where = ("--display", self.screen) if self.screen else ()
        r = self.sh("am", "start", *where, *args)
        return "" if r.ok and "Error" not in r.out + r.err else (r.out + r.err)[-200:]

    def launch(self, component: str) -> str:
        return self._start("-n", component)

    def link(self, url: str) -> str:
        return self._start("-a", "android.intent.action.VIEW", "-d", url)

    def shot(self) -> bytes | None:
        return None if self.screen else super().shot()

    def close(self):
        if self.screen:
            try:
                self.d.release_virtual_display(self.screen)
            finally:
                self.screen = 0


# ── The surface the operator works on ───────────────────────────────────────

class Phone:
    """Same calls as core.pc.ui, for one phone."""

    def __init__(self, which: str = "", hidden: bool | None = False):
        self.which, self.want_hidden = which, hidden
        self._snap: dict = {"pid": 0, "app": "", "nodes": []}
        self._app, self._now = "", []
        self._driver = None
        self._launch: dict[str, str] = {}
        self._lock = threading.RLock()

    def _open(self):
        """(driver, error). Opened on first use, inside the worker thread."""
        with self._lock:
            if self._driver:
                return self._driver, ""
            serial, err = android._target(self.which)
            if err:
                return None, err
            err = android.wake(serial)
            if err:
                return None, err
            hidden = self.want_hidden
            if hidden is None:               # only when the owner is using the phone
                hidden = not re.search(r"launcher|home", android._front_app(serial), re.I)
            try:
                self._driver = _Fast(serial, hidden)
            except Exception as e:
                if not isinstance(e, ImportError):
                    print(f"[Phone] helper unavailable: {type(e).__name__}: {e}")
                self._driver = _Plain(serial)
            return self._driver, ""

    @property
    def hidden(self) -> bool:
        return bool(self._driver and self._driver.hidden)

    # reading
    def snapshot(self, _app: str = "", limit: int = 400) -> tuple[list[dict], str]:
        d, err = self._open()
        if not d:
            return [], f"missing package or phone: {err}"
        nodes = self._look()[:limit]
        self._snap = {"pid": 1, "app": self._app, "nodes": nodes}
        return nodes, "" if nodes else "the phone screen shows nothing readable"

    def _look(self) -> list[dict]:
        """The screen now. Kept apart from the numbered list in _snap, so that a
        batch of steps keeps meaning the list it was chosen from."""
        xml = self._driver.dump()
        pkgs = re.findall(r'package="([^"]+)"', xml)
        self._app = max(set(pkgs) - {"com.android.systemui"} or {""}, key=pkgs.count)
        self._now = parse(xml)
        return self._now

    def _current(self, node: dict) -> dict | None:
        """Where that same control is now; tapping an old position could hit
        something else entirely."""
        same = [n for n in self._now if (n["name"], n["role"]) == (node["name"], node["role"])]
        return min(same, key=lambda n: abs(n["x"] - node["x"]) + abs(n["y"] - node["y"]),
                   default=None)

    def _fresh(self, node: dict) -> tuple[dict | None, str]:
        """Look at the phone now, not at what was read before: anything may have
        moved since, and another button may be where this one was."""
        d, err = self._open()
        if not d:
            return None, err
        self._look()
        now = self._current(node) if self._app == self._snap["app"] else None
        return now, "" if now else "the screen changed and that control is gone; look again"

    def current_app(self) -> str:
        return self._snap["app"]

    def find_node(self, target):
        return ui.find_node(target, self._snap)

    def backend(self):
        return self

    def apps(self) -> list[dict]:
        names = {p: a for a, p in reversed(ALIASES.items())}
        return [{"name": names.get(p, p), "pid": 0, "front": p == self._snap["app"]}
                for p in self._launchable()]

    def capture(self, _pid=0) -> bytes | None:
        return self._driver.shot() if self._driver else None

    def _launchable(self) -> dict[str, str]:
        if not self._launch and self._driver:
            out = self._driver.sh("cmd", "package", "query-activities", "--brief", "-a",
                                  "android.intent.action.MAIN", "-c",
                                  "android.intent.category.LAUNCHER").out
            for comp in re.findall(r"^\s*([\w.]+/[\w.$]+)\s*$", out, re.M):
                self._launch.setdefault(comp.split("/")[0], comp)
        return self._launch

    # acting
    def _settle(self, before: int, tries: int = 6) -> bool:
        for _ in range(tries):
            time.sleep(0.35)
            if ui.signature(self._look()) != before:
                return True
        return False

    def open_app(self, name: str, background: bool = False) -> Outcome:
        d, err = self._open()
        if not d:
            return fail(err)
        pkg, err = pick_app(name, self._launchable())
        if err:
            return fail(err)
        why = d.launch(self._launchable()[pkg])
        if why:
            return fail(f"the phone did not start {name}: {why}")
        for _ in range(12):
            time.sleep(0.5)
            self.snapshot()
            if self._app == pkg:
                for _ in range(6):               # still filling in its first screen
                    seen = ui.signature(self._now)
                    time.sleep(0.4)
                    self.snapshot()
                    if self._now and ui.signature(self._now) == seen:
                        break
                return Outcome(True, f"{name} is open on the phone", True)
        if d.hidden and android._front_app(d.serial) == pkg:
            # Some apps refuse a second screen and jump to the main one.
            d.close()
            self._driver, self.want_hidden = None, False
            self.snapshot()
            return Outcome(True, f"{name} only runs on the visible screen, working there",
                           self._snap["app"] == pkg)
        return Outcome(True, f"started {name}, but it is not showing yet")

    def open_link(self, url: str) -> Outcome:
        d, err = self._open()
        if not d:
            return fail(err)
        if not re.match(r"(https?|geo|market|tel|mailto|smsto|whatsapp|vnd\.youtube):", url):
            return fail("not a link the phone can open")
        before = ui.signature(self._now)
        why = d.link(url)
        return fail(why) if why else Outcome(True, "opened the link", self._settle(before))

    def press(self, target, *_a, hold: bool = False, **_k) -> Outcome:
        node, err = self.find_node(target)
        if not node:
            return fail(err)
        if not node["enabled"]:
            return fail(f"'{node['name']}' is disabled")
        node, err = self._fresh(node)
        if not node:
            return fail(err)
        before = ui.signature(self._now)
        self._driver.tap(node["x"] + node["w"] // 2, node["y"] + node["h"] // 2, hold)
        return Outcome(True, f"tapped '{node['name'] or node['role']}'", self._settle(before))

    def set_text(self, target, text: str, *_a, **_k) -> Outcome:
        node, err = self.find_node(target)
        if not node:
            return fail(err)
        if node["secret"]:
            return fail("that is a password field; the owner has to fill it in")
        if node["role"] != "text field":
            return fail(f"'{node['name']}' is not a text field; tap it first, then look again")
        node, err = self._fresh(node)
        if not node:
            return fail(err)
        why = self._driver.fill(node, text)
        if why:
            return fail(why)
        time.sleep(0.3)
        nodes = self._look()
        good = any(n["role"] == "text field" and n["value"].strip() == text.strip()
                   for n in nodes)
        return Outcome(True, "filled in the text", good)

    def type_text(self, text: str, app: str = "") -> Outcome:
        fields = [n for n in self._snap["nodes"] if n["role"] == "text field"
                  and not n["secret"]]
        return self.set_text(fields[0]["i"], text) if len(fields) == 1 else \
            fail("say which text field with set_text")

    def press_key(self, combo: str, app: str = "") -> Outcome:
        code = android._KEYS.get(combo.lower().strip().replace(" ", "_"))
        if code is None:
            return fail(f"unknown phone key '{combo}'")
        before = ui.signature(self._now)
        self._driver.key(code)
        return Outcome(True, f"pressed {combo}", self._settle(before))

    def menu(self, path, app=""):
        return [], fail("phones have no menu bar; tap the three-dots button")

    def scroll(self, direction: str, amount: int = 5, app: str = "") -> Outcome:
        d, err = self._open()
        if not d:
            return fail(err)
        if not self._snap["nodes"]:
            self.snapshot()
        w = max([n["x"] + n["w"] for n in self._snap["nodes"]] or [1080])
        h = max([n["y"] + n["h"] for n in self._snap["nodes"]] or [2000])
        cx, cy = w // 2, h // 2
        ends = {"down": (cx, h * 7 // 10, cx, h * 3 // 10),
                "up": (cx, h * 3 // 10, cx, h * 7 // 10),
                "right": (w * 8 // 10, cy, w * 2 // 10, cy),
                "left": (w * 2 // 10, cy, w * 8 // 10, cy)}.get(direction)
        if not ends:
            return fail("scroll down, up, left or right")
        before = ui.signature(self._now)
        d.swipe(*ends)
        moved = self._settle(before, 3)
        return Outcome(True, f"scrolled {direction}" if moved else
                       "nothing moved; this is the end of the list", moved)

    def close(self) -> None:
        with self._lock:
            if self._driver:
                self._driver.close()
                self._driver = None


def pick_app(name: str, launch: dict[str, str]) -> tuple[str, str]:
    """(package, error)."""
    low = " ".join(name.lower().split())
    if name in launch:
        return name, ""
    if ALIASES.get(low) in launch:
        return ALIASES[low], ""
    want = re.sub(r"\W", "", low)
    if not want:
        return "", "say which app"
    hits = [p for p in launch if want in p.lower().split(".")] or \
        [p for p in launch if want in re.sub(r"\W", "", p.lower())]
    # The phone maker's own app is meant when a plain word like "calculator" fits several.
    if len(hits) > 1:
        own = [p for p in hits if re.match(
            r"com\.(android|google|sec|samsung|coloros|oneplus|miui|heytap|oppo|vivo)\b", p)]
        hits = own if len(own) == 1 else hits
    if not hits:
        return "", f"no app matching '{name}' on the phone"
    if len(hits) > 1:
        return "", f"several apps match '{name}': {', '.join(sorted(hits)[:8])}"
    return hits[0], ""
