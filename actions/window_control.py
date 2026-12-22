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


def _set_rect(runner, app: str, rect, window_index: int = 1):
    """Set + read back. System Events first, app bounds fallback.
    Returns (actual_rect|None, method, error)."""
    errors = []
    for method, script in (
            ("system-events", wl.applescript_set_and_read(app, rect,
                                                          window_index)),
            ("app-bounds", wl.applescript_app_bounds(app, rect,
                                                     window_index))):
        try:
            raw = runner(script)
            if str(raw).startswith("ERR:"):
                errors.append(f"{method}:{raw}")
                continue
            actual = wl.parse_rect(raw)
            if actual:
                return actual, method, ""
            errors.append(f"{method}:unparsable {raw!r}")
        except Exception as e:  # noqa: BLE001 - report, try fallback
            errors.append(f"{method}:{e}")
    return None, "", "; ".join(errors)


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
    app = spec.get("app") or ""
    actual, method, err = _set_rect(runner, app, rect)
    check = wl.verify_bounds(actual, rect)
    if actual and not check["ok"]:
        # One correction pass: some apps clamp then accept on retry, and
        # position can shift when size changes first. Re-apply exact rect.
        sleep(0.2)
        actual2, method2, err2 = _set_rect(runner, app, rect)
        if actual2:
            actual, method = actual2, method2 or method
            check = wl.verify_bounds(actual, rect)
            err = err2 or err
    label = wl.describe(spec, rect)
    if check["ok"]:
        return (f"Verified window resize: {label}, actual "
                f"{actual[2]}x{actual[3]} at ({actual[0]},{actual[1]}) "
                f"via {method} on pinned display {scr.w}x{scr.h}.")
    if actual:
        return (f"FAILED: window resize {label} not exact — actual "
                f"{actual[2]}x{actual[3]} at ({actual[0]},{actual[1]}), "
                f"{check['reason']}. App minimum size or fullscreen/Space "
                f"may be refusing; not claiming done.")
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
        if actual and not check["ok"]:
            sleep(0.2)
            actual2, _m, _e = _set_rect(runner, app, rect, window_index=i)
            if actual2:
                actual = actual2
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
        for k in ("pct", "side", "w", "h", "span", "ratios", "count"):
            if params.get(k) is not None:
                spec[k] = params[k]
    if spec is None:
        return ("FAILED: could not parse a window size from that command; "
                "say e.g. 'window 50% koro', 'left half koro', "
                "'1200x800 koro'.")
    if params.get("app"):
        spec["app"] = params["app"]
    if spec["kind"] == "split":
        return arrange_windows(spec, runner=runner, screen=screen)
    return resize_window(spec, runner=runner, screen=screen)
