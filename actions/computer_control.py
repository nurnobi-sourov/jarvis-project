#computer_control.py
import io
import json
import platform
import re
import string
import subprocess
import sys

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}
import time
import random
from pathlib import Path

from core.agent_cursor import track_activity as _track_cursor_activity

try:
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE    = 0.02
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import pyperclip
    _PYPERCLIP = True
except ImportError:
    _PYPERCLIP = False

def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


_BASE         = _base_dir()
_CONFIG_PATH  = _BASE / "config" / "api_keys.json"
_MEMORY_PATH  = _BASE / "memory" / "long_term.json"

def _load_config() -> dict:
    try:
        return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

def _platform_os() -> str:
    return {"Windows": "windows", "Darwin": "mac", "Linux": "linux"}.get(
        platform.system(), "linux"
    )

def _get_os() -> str:
    return _load_config().get("os_system", _platform_os()).lower()


def _get_api_key() -> str:
    return _load_config().get("gemini_api_key", "")

_SAFE_SCREENSHOT_ROOTS = (
    Path.home(),
)

def _safe_screenshot_path(requested: str | None) -> Path:
    fallback = Path.home() / "Desktop" / "jarvis_screenshot.png"
    if not requested:
        return fallback
    try:
        p = Path(requested).expanduser().resolve()
        for root in _SAFE_SCREENSHOT_ROOTS:
            if p.is_relative_to(root.resolve()):
                p.parent.mkdir(parents=True, exist_ok=True)
                return p
    except Exception:
        pass
    return fallback

def _require_pyautogui():
    if not _PYAUTOGUI:
        raise RuntimeError("PyAutoGUI not installed. Run: pip install pyautogui")

_FIRST_NAMES = [
    "Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Drew", "Quinn",
    "Avery", "Blake", "Cameron", "Dakota", "Emerson", "Finley", "Harper",
]
_LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller",
    "Davis", "Wilson", "Moore", "Taylor", "Anderson", "Thomas", "Jackson",
]
_DOMAINS = ["gmail.com", "yahoo.com", "outlook.com", "proton.me", "mail.com"]


def _random_data(data_type: str) -> str:
    dt = data_type.lower().strip()

    if dt == "first_name":
        return random.choice(_FIRST_NAMES)

    if dt == "last_name":
        return random.choice(_LAST_NAMES)

    if dt == "name":
        return f"{random.choice(_FIRST_NAMES)} {random.choice(_LAST_NAMES)}"

    if dt == "email":
        first = random.choice(_FIRST_NAMES).lower()
        last  = random.choice(_LAST_NAMES).lower()
        num   = random.randint(10, 999)
        return f"{first}.{last}{num}@{random.choice(_DOMAINS)}"

    if dt == "username":
        return f"{random.choice(_FIRST_NAMES).lower()}{random.randint(100, 9999)}"

    if dt == "password":
        chars = string.ascii_letters + string.digits + "!@#$%"
        raw   = (
            random.choice(string.ascii_uppercase)
            + random.choice(string.digits)
            + random.choice("!@#$%")
            + "".join(random.choices(chars, k=9))
        )
        return "".join(random.sample(raw, len(raw)))

    if dt == "phone":
        return f"+1{random.randint(200,999)}{random.randint(1_000_000, 9_999_999)}"

    if dt == "birthday":
        y = random.randint(1980, 2000)
        m = random.randint(1, 12)
        d = random.randint(1, 28)
        return f"{m:02d}/{d:02d}/{y}"

    if dt == "address":
        num    = random.randint(100, 9999)
        street = random.choice(["Main St", "Oak Ave", "Park Blvd", "Elm St", "Cedar Ln"])
        return f"{num} {street}"

    if dt == "zip_code":
        return str(random.randint(10000, 99999))

    if dt == "city":
        return random.choice(["New York", "Los Angeles", "Chicago", "Houston", "Phoenix"])

    return f"random_{data_type}_{random.randint(1000, 9999)}"

def _user_profile() -> dict:
    """Read identity fields from long-term memory."""
    try:
        if _MEMORY_PATH.exists():
            data     = json.loads(_MEMORY_PATH.read_text(encoding="utf-8"))
            identity = data.get("identity", {})
            return {k: v.get("value", "") for k, v in identity.items()}
    except Exception:
        pass
    return {}

def _type(text: str, interval: float = 0.01) -> str:
    _require_pyautogui()
    time.sleep(0.05)
    pyautogui.typewrite(text, interval=interval)
    return f"Typed: {text[:60]}{'…' if len(text) > 60 else ''}"


def _smart_type(text: str, clear_first: bool = True) -> str:
    _require_pyautogui()
    if clear_first:
        _clear_field()
        time.sleep(0.1)

    if len(text) > 20 and _PYPERCLIP:
        pyperclip.copy(text)
        time.sleep(0.1)
        paste_key = "command" if _get_os() == "mac" else "ctrl"
        pyautogui.hotkey(paste_key, "v")
        return f"Smart-typed (clipboard): {text[:60]}{'…' if len(text) > 60 else ''}"

    pyautogui.typewrite(text, interval=0.04)
    return f"Smart-typed: {text[:60]}{'…' if len(text) > 60 else ''}"


def _show_agent_cursor(x: float, y: float, duration: float = 0.14,
                       start: tuple[float, float] | None = None) -> None:
    try:
        from core.agent_cursor import move_to
        move_to(x, y, duration=duration, start=start)
    except Exception:
        pass


def _quartz_move(x: float, y: float, duration: float = 0.12) -> bool:
    """Smooth visible eased mouse movement on macOS via CoreGraphics Quartz."""
    if platform.system() != "Darwin":
        return False
    try:
        import Quartz
        cur = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        x0, y0 = float(cur.x), float(cur.y)
        _show_agent_cursor(x, y, duration, (x0, y0))
        steps = max(1, int(max(0.0, float(duration)) * 60))
        for i in range(1, steps + 1):
            u = i / steps
            t = (3 * u * u) - (2 * u * u * u)
            nx = x0 + (float(x) - x0) * t
            ny = y0 + (float(y) - y0) * t
            ev = Quartz.CGEventCreateMouseEvent(
                None, Quartz.kCGEventMouseMoved, (nx, ny), Quartz.kCGMouseButtonLeft
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            if steps > 1:
                time.sleep(max(0.005, float(duration) / steps))
        return True
    except Exception:
        return False


def _quartz_drag(x1: float, y1: float, x2: float, y2: float, duration: float = 0.45) -> bool:
    """Reliable left-button drag on macOS (Chrome sliders/scrubbers drop
    pyautogui.dragTo events unless kCGEventLeftMouseDragged is posted)."""
    if platform.system() != "Darwin":
        return False
    try:
        import Quartz
        _quartz_move(x1, y1, duration=0.15)
        _show_agent_cursor(x2, y2, duration, (x1, y1))
        down = Quartz.CGEventCreateMouseEvent(
            None, Quartz.kCGEventLeftMouseDown, (float(x1), float(y1)), Quartz.kCGMouseButtonLeft
        )
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        time.sleep(0.05)
        steps = max(8, int(max(0.1, float(duration)) * 60))
        for i in range(1, steps + 1):
            t = i / steps
            nx = float(x1) + (float(x2) - float(x1)) * t
            ny = float(y1) + (float(y2) - float(y1)) * t
            drag = Quartz.CGEventCreateMouseEvent(
                None, Quartz.kCGEventLeftMouseDragged, (nx, ny), Quartz.kCGMouseButtonLeft
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, drag)
            time.sleep(max(0.005, float(duration) / steps))
        up = Quartz.CGEventCreateMouseEvent(
            None, Quartz.kCGEventLeftMouseUp, (float(x2), float(y2)), Quartz.kCGMouseButtonLeft
        )
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
        return True
    except Exception:
        return False


def is_accessibility_trusted() -> bool | None:
    """Return True/False for macOS Accessibility permission, or None if unknown."""
    if platform.system() != "Darwin":
        return None
    try:
        import ctypes
        lib = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework"
                          "/ApplicationServices")
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(lib.AXIsProcessTrusted())
    except Exception:
        return None


def _quartz_click(
    x: float,
    y: float,
    button: str = "left",
    clicks: int = 1,
    hold_s: float = 0.045,
) -> bool:
    """Reliable trusted OS click on macOS via CoreGraphics Quartz.

    Unlike pyautogui.click (which posts Down+Up with 0ms gap and no clickState),
    this hovers briefly, sets kCGMouseEventClickState, and holds the button for
    ~45ms so Chrome/YouTube's HTML5 player reliably registers a trusted click.
    """
    if platform.system() != "Darwin":
        return False
    try:
        import Quartz
        fx, fy = float(x), float(y)
        btn_l = (button or "left").lower()
        if btn_l == "right":
            down_t = Quartz.kCGEventRightMouseDown
            up_t = Quartz.kCGEventRightMouseUp
            btn_c = Quartz.kCGMouseButtonRight
        elif btn_l == "middle":
            down_t = Quartz.kCGEventOtherMouseDown
            up_t = Quartz.kCGEventOtherMouseUp
            btn_c = Quartz.kCGMouseButtonCenter
        else:
            down_t = Quartz.kCGEventLeftMouseDown
            up_t = Quartz.kCGEventLeftMouseUp
            btn_c = Quartz.kCGMouseButtonLeft

        # Ensure the pointer is positioned & hovering at target before pressing.
        mv = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (fx, fy), btn_c)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, mv)
        time.sleep(0.025)

        count = max(1, int(clicks))
        for c in range(1, count + 1):
            down = Quartz.CGEventCreateMouseEvent(None, down_t, (fx, fy), btn_c)
            Quartz.CGEventSetIntegerValueField(down, Quartz.kCGMouseEventClickState, c)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
            time.sleep(max(0.015, float(hold_s)))
            up = Quartz.CGEventCreateMouseEvent(None, up_t, (fx, fy), btn_c)
            Quartz.CGEventSetIntegerValueField(up, Quartz.kCGMouseEventClickState, c)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
            if c < count:
                time.sleep(0.04)
        return True
    except Exception:
        return False


def _click(x=None, y=None, button: str = "left", clicks: int = 1) -> str:
    _require_pyautogui()
    if x is not None and y is not None:
        xi, yi = int(x), int(y)
        moved = _quartz_move(xi, yi, duration=0.12)
        if not moved:
            try:
                cx, cy = pyautogui.position()
                _show_agent_cursor(xi, yi, 0.12, (cx, cy))
            except Exception:
                _show_agent_cursor(xi, yi, 0.12)
        if not _quartz_click(xi, yi, button=button, clicks=clicks):
            pyautogui.click(xi, yi, button=button, clicks=clicks)
        return f"{'Double-c' if clicks == 2 else 'C'}licked ({xi}, {yi}) [{button}]"
    pyautogui.click(button=button, clicks=clicks)
    return f"Clicked at current position [{button}]"


def _hotkey(*keys) -> str:
    _require_pyautogui()
    is_mac = (platform.system() == "Darwin")
    alias = {
        "cmd": "command" if is_mac else "win",
        "super": "command" if is_mac else "win",
        "meta": "command" if is_mac else "win",
        "alt": "option" if is_mac else "alt",
        "esc": "escape",
        "return": "enter",
        "del": "delete",
        "control": "ctrl",
    }
    norm = [alias.get(str(k).strip().lower(), str(k).strip().lower()) for k in keys if str(k).strip()]
    # On macOS, translate common Windows-style ctrl+a/c/v/x/z/l/t/w/f to command+...
    if is_mac and len(norm) == 2 and norm[0] == "ctrl" and norm[1] in ("a", "c", "v", "x", "z", "l", "t", "w", "f"):
        norm[0] = "command"
    pyautogui.hotkey(*norm)
    return f"Hotkey: {'+'.join(norm)}"


def _press(key: str) -> str:
    _require_pyautogui()
    pyautogui.press(key)
    return f"Pressed: {key}"


def _scroll(direction: str = "down", amount: int = 3) -> str:
    _require_pyautogui()
    vertical   = direction in ("up", "down")
    clicks     = amount if direction in ("up", "right") else -amount
    pyautogui.scroll(clicks) if vertical else pyautogui.hscroll(clicks)
    return f"Scrolled {direction} ×{amount}"


def _move(x: int, y: int, duration: float = 0.12) -> str:
    if _quartz_move(x, y, duration=duration):
        return f"Mouse → ({x}, {y})"
    _require_pyautogui()
    try:
        cx, cy = pyautogui.position()
        _show_agent_cursor(x, y, duration, (cx, cy))
    except Exception:
        _show_agent_cursor(x, y, duration)
    pyautogui.moveTo(x, y, duration=duration)
    return f"Mouse → ({x}, {y})"


def _move_relative(dx: int, dy: int, duration: float = 0.25) -> str:
    _require_pyautogui()
    cx, cy = pyautogui.position()
    w, h = pyautogui.size()
    nx = max(1, min(w - 2, int(cx) + int(dx)))
    ny = max(1, min(h - 2, int(cy) + int(dy)))
    return _move(nx, ny, duration=duration)


def _mouse_position() -> str:
    _require_pyautogui()
    cx, cy = pyautogui.position()
    w, h = pyautogui.size()
    return f"Mouse at ({int(cx)}, {int(cy)}) on {w}x{h} screen"


def _drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.45) -> str:
    if _quartz_drag(x1, y1, x2, y2, duration=duration):
        return f"Dragged ({x1},{y1}) → ({x2},{y2})"
    _require_pyautogui()
    _show_agent_cursor(x2, y2, duration, (x1, y1))
    pyautogui.moveTo(x1, y1, duration=0.2)
    pyautogui.dragTo(x2, y2, duration=duration, button="left")
    return f"Dragged ({x1},{y1}) → ({x2},{y2})"


def _clipboard_get() -> str:
    if _PYPERCLIP:
        return pyperclip.paste()
    _hotkey("ctrl", "c")
    time.sleep(0.2)
    return "(copied — pyperclip unavailable for read)"


def _clipboard_paste(text: str) -> str:
    if _PYPERCLIP:
        pyperclip.copy(text)
        time.sleep(0.1)
        _require_pyautogui()
        paste_key = "command" if _get_os() == "mac" else "ctrl"
        pyautogui.hotkey(paste_key, "v")
        return f"Pasted: {text[:60]}{'…' if len(text) > 60 else ''}"
    return "pyperclip not available"


def _screenshot(save_path: str | None = None) -> str:
    _require_pyautogui()
    path = _safe_screenshot_path(save_path)
    img  = pyautogui.screenshot()
    img.save(str(path))
    return f"Screenshot saved: {path}"


def _clear_field() -> str:
    _require_pyautogui()
    select_key = "command" if _get_os() == "mac" else "ctrl"
    pyautogui.hotkey(select_key, "a")
    time.sleep(0.1)
    pyautogui.press("delete")
    return "Field cleared"

def _focus_window(title: str) -> str:
    os_name = _get_os()

    if os_name == "windows":
        try:
            script = f'(New-Object -ComObject WScript.Shell).AppActivate("{title}")'
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=5, **_WIN_HIDE,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except Exception as e:
            return f"focus_window (Windows) failed: {e}"

    if os_name == "mac":
        script = (
            f'tell application "System Events" to '
            f'set frontmost of (first process whose name contains "{title}") to true'
        )
        try:
            subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, timeout=5,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except Exception as e:
            return f"focus_window (macOS) failed: {e}"

    if os_name == "linux":
        try:
            result = subprocess.run(
                ["wmctrl", "-a", title],
                capture_output=True, timeout=5,
            )
            if result.returncode == 0:
                time.sleep(0.3)
                return f"Focused window: {title}"
        except FileNotFoundError:
            pass
        try:
            result = subprocess.run(
                ["xdotool", "search", "--name", title, "windowactivate"],
                capture_output=True, timeout=5,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except FileNotFoundError:
            return "focus_window (Linux) requires wmctrl or xdotool"
        except Exception as e:
            return f"focus_window (Linux) failed: {e}"

    return f"focus_window: unknown OS '{os_name}'"

def _each_screen():
    """(left, top, width, height, image) per monitor, the main one first, sized in
    the same points the pointer uses."""
    try:
        import mss
        from PIL import Image
        with mss.mss() as grab:
            screens = sorted(grab.monitors[1:], key=lambda m: (m["left"], m["top"]) != (0, 0))
            for m in screens:
                raw = grab.grab(m)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                if img.size != (m["width"], m["height"]):
                    img = img.resize((m["width"], m["height"]))
                yield m["left"], m["top"], m["width"], m["height"], img
        return
    except ImportError:
        pass
    _require_pyautogui()
    w, h = pyautogui.size()
    img = pyautogui.screenshot()
    yield 0, 0, w, h, img if img.size == (w, h) else img.resize((w, h))


def _screen_find(description: str) -> tuple[int, int] | None:
    api_key = _get_api_key()
    if not api_key:
        print("[ComputerControl] ⚠️ No API key for screen_find")
        return None

    try:
        from google import genai
        from google.genai import types as gtypes

        from core import gemini

        for left, top, w, h, img in _each_screen():
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            prompt = (
                f"Locate the UI element described as: '{description}' in this screenshot. "
                "Return ONLY its bounding box in normalized 0-1000 coordinates as: "
                "[ymin, xmin, ymax, xmax] (integers 0 to 1000). "
                "If the element is not clearly visible, reply: NOT_FOUND"
            )
            response = gemini.call(
                [gtypes.Part.from_bytes(data=buf.getvalue(), mime_type="image/png"), prompt],
                tier=gemini.FAST, timeout_ms=20_000,
            )
            if response is None:
                return None
            text = (response.text or "").strip()
            box = re.search(r"\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]", text)
            if "NOT_FOUND" in text.upper() or not box:
                continue
            ymin, xmin, ymax, xmax = (int(box.group(i)) for i in range(1, 5))
            cx = int(((xmin + xmax) / 2.0) * w / 1000.0)
            cy = int(((ymin + ymax) / 2.0) * h / 1000.0)
            return (left + max(1, min(w - 2, cx)), top + max(1, min(h - 2, cy)))

    except Exception as e:
        print(f"[ComputerControl] ⚠️ screen_find failed: {e}")

    return None

@_track_cursor_activity
def computer_control(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """
    Dispatch table for all computer control actions.

    parameters keys (all optional unless noted):
      action        : (required) one of the actions listed below
      text          : text to type or paste
      x, y          : screen coordinates
      button        : 'left' | 'right' (default: left)
      keys          : hotkey string, e.g. 'ctrl+c'
      key           : single key name, e.g. 'enter'
      direction     : 'up' | 'down' | 'left' | 'right'
      amount        : scroll amount (default: 3)
      seconds       : wait duration
      title         : window title fragment for focus_window
      description   : natural-language element description for screen_find/click
      type          : data type for random_data
      field         : memory field name for user_data
      clear_first   : bool, clear field before typing (default: true)
      path          : save path for screenshot (must be inside home dir)

    Actions:
      type          — type text at cursor
      smart_type    — clear field + type (clipboard-backed)
      click         — left click
      double_click  — double left click
      right_click   — right click
      move          — move mouse
      drag          — click-drag between two points
      hotkey        — key combination
      press         — single key
      scroll        — scroll the wheel
      copy          — read clipboard
      paste         — write + paste clipboard
      screenshot    — capture screen (safe path only)
      wait          — sleep N seconds
      clear_field   — select-all + delete
      focus_window  — bring window to foreground
      screen_find   — AI element finder (returns x,y)
      screen_click  — AI element finder + click
      random_data   — generate fake form data
      user_data     — pull real data from memory
    """
    params = parameters or {}
    action = params.get("action", "").lower().strip()

    if not action:
        return "No action specified for computer_control."

    if player:
        player.write_log(f"[Computer] {action}")

    print(f"[ComputerControl] ▶ {action}  {params}")

    try:

        if action == "type":
            return _type(params.get("text", ""))

        if action == "smart_type":
            return _smart_type(
                params.get("text", ""),
                clear_first=params.get("clear_first", True),
            )

        if action in ("click", "left_click", "double_click", "right_click"):
            btn = "right" if action == "right_click" else "left"
            clks = 2 if action == "double_click" else 1
            x, y = params.get("x"), params.get("y")
            desc = (params.get("description") or "").strip()
            if x is None and y is None and desc:
                coords = _screen_find(desc)
                if not coords:
                    return f"Element not found on screen: '{desc}' (did NOT click)."
                time.sleep(0.15)
                _click(coords[0], coords[1], btn, clks)
                return f"Clicked '{desc}' at {coords} [{btn}]"
            return _click(x, y, btn, clks)

        if action == "move":
            return _move(
                int(params.get("x", 0)),
                int(params.get("y", 0)),
                duration=float(params.get("duration", 0.25)),
            )

        if action in ("move_relative", "move_by"):
            return _move_relative(
                int(params.get("dx", 0)),
                int(params.get("dy", 0)),
                duration=float(params.get("duration", 0.25)),
            )

        if action in ("mouse_position", "get_mouse"):
            return _mouse_position()

        if action == "drag":
            return _drag(
                int(params.get("x1", 0)), int(params.get("y1", 0)),
                int(params.get("x2", 0)), int(params.get("y2", 0)),
                duration=float(params.get("duration", 0.45)),
            )

        if action == "hotkey":
            raw  = params.get("keys", "")
            keys = [k.strip() for k in raw.split("+")] if isinstance(raw, str) else raw
            return _hotkey(*keys)

        if action in ("press", "key", "press_key"):
            return _press(params.get("key") or params.get("text") or "enter")

        if action == "scroll":
            return _scroll(
                direction=params.get("direction", "down"),
                amount=int(params.get("amount", 3)),
            )

        if action == "copy":
            return _clipboard_get()

        if action == "paste":
            return _clipboard_paste(params.get("text", ""))

        if action == "screenshot":
            return _screenshot(params.get("path"))

        if action == "screen_find":
            coords = _screen_find(params.get("description", ""))
            return f"{coords[0]},{coords[1]}" if coords else "NOT_FOUND"

        if action == "screen_click":
            desc   = params.get("description", "")
            coords = _screen_find(desc)
            if coords:
                time.sleep(0.2)
                _click(x=coords[0], y=coords[1])
                return f"Clicked '{desc}' at {coords}"
            return f"Element not found on screen: '{desc}'"

        if action == "wait":
            secs = float(params.get("seconds", 1.0))
            secs = min(secs, 30.0)
            time.sleep(secs)
            return f"Waited {secs}s"

        if action == "clear_field":
            return _clear_field()

        if action == "focus_window":
            return _focus_window(params.get("title", ""))

        if action == "random_data":
            dt     = params.get("type", "name")
            result = _random_data(dt)
            print(f"[ComputerControl] 🎲 random {dt} → {result}")
            return result

        if action == "user_data":
            field   = params.get("field", "name")
            profile = _user_profile()
            value   = profile.get(field, "")
            if not value:
                value = _random_data(field)
                print(f"[ComputerControl] ⚠️ No '{field}' in memory, using random: {value}")
            return value

        return f"Unknown action: '{action}'"

    except Exception as e:
        print(f"[ComputerControl] ❌ {action}: {e}")
        return f"computer_control '{action}' failed: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "computer_control",
    "description": "Direct computer control with a visible dedicated JARVIS cursor overlay: move, click, double_click, right_click, drag, scroll, type, hotkeys, screenshots, and AI visual find/click on screen.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "move | move_relative | mouse_position | click | double_click | right_click | drag | scroll | type | smart_type | hotkey | press | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"
            },
            "text": {
                "type": "STRING",
                "description": "Text to type or paste"
            },
            "x": {
                "type": "INTEGER",
                "description": "X coordinate"
            },
            "y": {
                "type": "INTEGER",
                "description": "Y coordinate"
            },
            "x1": {
                "type": "INTEGER",
                "description": "Drag start X coordinate"
            },
            "y1": {
                "type": "INTEGER",
                "description": "Drag start Y coordinate"
            },
            "x2": {
                "type": "INTEGER",
                "description": "Drag end X coordinate"
            },
            "y2": {
                "type": "INTEGER",
                "description": "Drag end Y coordinate"
            },
            "dx": {
                "type": "INTEGER",
                "description": "Relative X pixel offset for move_relative"
            },
            "dy": {
                "type": "INTEGER",
                "description": "Relative Y pixel offset for move_relative"
            },
            "duration": {
                "type": "NUMBER",
                "description": "Cursor glide/drag duration in seconds (default: 0.12-0.30)"
            },
            "keys": {
                "type": "STRING",
                "description": "Key combination e.g. 'ctrl+c'"
            },
            "key": {
                "type": "STRING",
                "description": "Single key e.g. 'enter'"
            },
            "direction": {
                "type": "STRING",
                "description": "up | down | left | right"
            },
            "amount": {
                "type": "INTEGER",
                "description": "Scroll amount (default: 3)"
            },
            "seconds": {
                "type": "NUMBER",
                "description": "Seconds to wait"
            },
            "title": {
                "type": "STRING",
                "description": "Window title for focus_window"
            },
            "description": {
                "type": "STRING",
                "description": "Element description for screen_find/screen_click"
            },
            "type": {
                "type": "STRING",
                "description": "Data type for random_data"
            },
            "field": {
                "type": "STRING",
                "description": "Field for user_data: name|email|city"
            },
            "clear_first": {
                "type": "BOOLEAN",
                "description": "Clear field before typing (default: true)"
            },
            "path": {
                "type": "STRING",
                "description": "Save path for screenshot"
            }
        },
        "required": [
            "action"
        ]
    },
    "handler": computer_control,
}
