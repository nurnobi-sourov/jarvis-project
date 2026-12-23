"""Window resize/arrange executor (Skydive-window round).

Skydive behaviour being matched: told a size, the window becomes exactly
that size, immediately, visibly, with minimal chatter. Here that means:
compute the exact rect on the PINNED display (icon's screen), set it via
System Events (Accessibility) with app-bounds fallback, READ IT BACK,
retry/correct once if off, and only then report done — with the verified
bounds in the result. If macOS/app minimum size refuses, report FAILED
with the actual bounds, never a false "50% korechi".

Runner is injectable so the whole set->verify->correct loop is unit
tested off-Mac with a fake osascript.
"""
from __future__ import annotations

import platform
import subprocess
import time

from core import window_layout as wl
from core.display_pin import Screen

_OS = platform.system()


def _osascript(script: str, timeout: float = 8.0) -> str:
    out = subprocess.run(["osascript", "-e", script], capture_output=True,
                         text=True, timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout or "osascript failed")
                           .strip()[:200])
    return (out.stdout or "").strip()


def _screen(runner) -> Screen | None:
    """Pinned display first (icon's screen = work screen); else Finder
    desktop bounds (main display); else None -> honest failure."""
    try:
        from core import display_pin as dp
        scr = dp.pinned_screen()
        if scr is not None:
            return scr
    except Exception:
        pass
    try:
        raw = runner('tell application "Finder" to get bounds of window '
                     'of desktop')
        parts = [int(float(p.strip())) for p in str(raw).split(",")]
        if len(parts) == 4 and parts[2] > parts[0]:
            return Screen(parts[0], parts[1], parts[2] - parts[0],
                          parts[3] - parts[1], "main")
    except Exception:
        pass
    return None


def _set_rect(runner, app: str, rect, window_index: int = 1,
              size_first: bool = False):
    """Set + read back, BOTH methods. Returns (actual|None, method, err).
    2026-12-23 intermittent 30%/40%: first method returning a clamped
    rect used to stop the search — now both methods run and the
    closest read-back wins."""
    errors, best, best_method = [], None, ""
    for method, script in (
            ("system-events", wl.applescript_set_and_read(
                app, rect, window_index, size_first=size_first)),
            ("app-bounds", wl.applescript_app_bounds(app, rect,
                                                     window_index))):
        try:
            raw = runner(script)
            if str(raw).startswith("ERR:"):
                errors.append(f"{method}:{raw}")
                continue
            actual = wl.parse_rect(raw)
            if actual:
                if wl.verify_bounds(actual, rect)["ok"]:
                    return actual, method, ""
                if best is None or _delta(actual, rect) < _delta(best, rect):
                    best, best_method = actual, method
            else:
                errors.append(f"{method}:unparsable {raw!r}")
        except Exception as e:  # noqa: BLE001 - report, try fallback
            errors.append(f"{method}:{e}")
    return best, best_method, "; ".join(errors)


def _delta(actual, target) -> int:
    return sum(abs(int(a) - int(b)) for a, b in zip(actual, target))


def resize_window(spec: dict, *, runner=None, screen: Screen | None = None,
                  sleep=time.sleep) -> str:
    """Resize ONE window to the spec, verified. Result strings start
    with 'Verified' only when read-back bounds match the target."""
    runner = runner or _osascript
    if _OS != "Darwin" and runner is _osascript:
        return "FAILED: window resize needs macOS (AppleScript)."
    scr = screen or _screen(runner)
    if scr is None:
        return ("FAILED: could not determine the pinned display size; "
                "window not resized.")
    rect = wl.layout_rect(scr, spec)
    # No app named: Chrome first (Jarvis orb/panel is often frontmost,
    # so "frontmost app" resized the wrong window intermittently),
    # then frontmost as fallback.
    apps = [spec["app"]] if spec.get("app") else ["Google Chrome", ""]
    actual, method, err = None, "", ""
    check = {"ok": False, "reason": "no read-back"}
    for attempt in range(4):
        if check["ok"]:
            break
        for app in apps:
            a, m, e = _set_rect(runner, app, rect,
                                size_first=bool(attempt % 2))
            err = e or err
            if a and (actual is None
                      or _delta(a, rect) < _delta(actual, rect)):
                actual, method = a, m
            check = wl.verify_bounds(actual, rect)
            if check["ok"]:
                break
        if not check["ok"] and attempt < 3:
            sleep(0.15)
    label = wl.describe(spec, rect)
    if check["ok"]:
        return (f"Verified window resize: {label}, actual "
                f"{actual[2]}x{actual[3]} at ({actual[0]},{actual[1]}) "
                f"via {method} on pinned display {scr.w}x{scr.h}.")
    if actual:
        return (f"FAILED: window resize {label} not exact — actual "
                f"{actual[2]}x{actual[3]} at ({actual[0]},{actual[1]}), "
                f"{check['reason']}. Quote actual bounds only; do not "
                f"invent a cause or ask permission to retry.")
    return f"FAILED: window resize {label} could not run ({err})."


def arrange_windows(spec: dict, *, runner=None,
                    screen: Screen | None = None, sleep=time.sleep) -> str:
    """Tile 2+ windows of the app side by side at exact ratios, each
    verified. Window 1 = leftmost ratio, window 2 = next, etc."""
    runner = runner or _osascript
    if _OS != "Darwin" and runner is _osascript:
        return "FAILED: window arrange needs macOS (AppleScript)."
    scr = screen or _screen(runner)
    if scr is None:
        return "FAILED: could not determine the pinned display size."
    ratios = spec.get("ratios") or [50, 50]
    rects = wl.split_rects(scr, ratios)
    app = spec.get("app") or "Google Chrome"
    done, failed = [], []
    for i, rect in enumerate(rects, start=1):
        actual, method, err = _set_rect(runner, app, rect, window_index=i)
        check = wl.verify_bounds(actual, rect)
        for _pass in range(3):
            if check["ok"]:
                break
            sleep(0.15)
            a2, _m, _e = _set_rect(runner, app, rect, window_index=i,
                                   size_first=bool(_pass % 2))
            if a2 and (actual is None
                       or _delta(a2, rect) < _delta(actual, rect)):
                actual = a2
            check = wl.verify_bounds(actual, rect)
        if check["ok"]:
            done.append(f"window {i} {actual[2]}x{actual[3]} "
                        f"at ({actual[0]},{actual[1]})")
        else:
            failed.append(f"window {i} ({check['reason']}"
                          f"{'; ' + err if err else ''})")
    ratio_s = "/".join(str(r) for r in ratios)
    if not failed:
        return (f"Verified arrange side by side {ratio_s}: "
                + "; ".join(done)
                + f" on pinned display {scr.w}x{scr.h}.")
    return (f"FAILED: arrange side by side {ratio_s} incomplete — "
            f"done: {'; '.join(done) or 'none'}; failed: "
            f"{'; '.join(failed)}. Not claiming done.")


def window_control(params: dict, *, runner=None,
                   screen: Screen | None = None) -> str:
    """Tool entry: params carry either a spoken command (text/query) or
    explicit spec fields (kind/pct/side/w/h/ratios/app)."""
    params = params or {}
    spec = None
    text = (params.get("text") or params.get("query")
            or params.get("command") or "")
    if text:
        spec = wl.parse_window_command(str(text))
    if spec is None and params.get("kind"):
        spec = {"kind": params["kind"], "app": params.get("app") or ""}
        for k in ("pct", "side", "w", "h", "span", "ratios", "count", "targets"):
            if params.get(k) is not None:
                spec[k] = params[k]
    if spec is None:
        return ("FAILED: could not parse a window size from that command; "
                "say e.g. 'window 50% koro', 'left half koro', "
                "'1200x800 koro'.")
    if params.get("app"):
        spec["app"] = params["app"]
    if spec["kind"] == "split_named":
        return arrange_named(spec, runner=runner, screen=screen)
    if spec["kind"] == "split":
        return arrange_windows(spec, runner=runner, screen=screen)
    return resize_window(spec, runner=runner, screen=screen)

# ── Named split incl. Jarvis own panel (27-bag) ─────────────────────
_OWN_WINDOW_HANDLER = None

def register_own_window_handler(fn):
    """main.py registers ui.request_window_rect so Jarvis can resize
    its OWN panel in-process (AppleScript/frontmost resized Chrome)."""
    global _OWN_WINDOW_HANDLER
    _OWN_WINDOW_HANDLER = fn

def arrange_named(spec, *, runner=None, screen=None, sleep=time.sleep,
                  own_handler=None) -> str:
    runner = runner or _osascript
    if _OS != "Darwin" and runner is _osascript and own_handler is None:
        return "FAILED: window arrange needs macOS (AppleScript)."
    scr = screen or _screen(runner)
    if scr is None:
        return "FAILED: could not determine the pinned display size."
    ratios = spec.get("ratios") or [70, 30]
    targets = spec.get("targets") or ["Google Chrome", "JARVIS"]
    rects = wl.split_rects(scr, ratios)
    handler = own_handler or _OWN_WINDOW_HANDLER
    done, failed = [], []
    for target, rect in zip(targets, rects):
        if target == "JARVIS":
            if handler is None:
                failed.append("JARVIS panel: no own-window handler")
                continue
            try:
                actual = handler(rect)
            except Exception as e:
                failed.append(f"JARVIS panel: {e}")
                continue
        else:
            actual, _m, err = _set_rect(runner, target, rect)
            if not wl.verify_bounds(actual, rect)["ok"]:
                sleep(0.15)
                a2, _m, err = _set_rect(runner, target, rect, size_first=True)
                if a2 and (actual is None or _delta(a2, rect) < _delta(actual, rect)):
                    actual = a2
        check = wl.verify_bounds(actual, rect)
        if check["ok"]:
            done.append(f"{target} {actual[2]}x{actual[3]} at ({actual[0]},{actual[1]})")
        else:
            failed.append(f"{target} actual={actual} target={rect} {check['reason']}")
    ratio_s = "/".join(str(r) for r in ratios)
    if not failed:
        return (f"Verified arrange {'+'.join(targets)} {ratio_s}: "
                + "; ".join(done) + f" on pinned display {scr.w}x{scr.h}.")
    return (f"FAILED: arrange {ratio_s} incomplete — done: "
            f"{'; '.join(done) or 'none'}; failed: {'; '.join(failed)}. "
            "Quote these actual bounds only; do not invent a cause, "
            "do not ask permission to retry.")
