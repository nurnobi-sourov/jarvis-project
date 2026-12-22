"""Display pinning: the screen the JARVIS icon sits on is the work screen.

23-bag round requirement (user, 2026-12-22): he uses 2 displays (others
2-3). The floating icon lives on one display, but Jarvis opened windows /
worked on the other, so he had to drag windows to the recording screen.
Rule: icon je display-te thakbe, Jarvis always sei display-tei kaj korbe.
Drag the icon to another display and the work display changes with it.
Single icon only (no duplicate per display, per user).

This module is pure geometry + a process-wide registry, so it is fully
unit/fuzz testable without Qt or macOS. The UI (ui.py pill) reports the
icon position and the real screen list; action modules ask here where
windows must go and whether a window rect needs moving.

Coordinate convention: global desktop coordinates, origin top-left of the
primary display, y down — same as Qt QScreen.geometry() and macOS
AppleScript window bounds {x1, y1, x2, y2}. Screens left/above the primary
have negative coordinates; all math here handles that.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class Screen:
    x: int
    y: int
    w: int
    h: int
    name: str = ""

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def overlap_area(self, rx: float, ry: float, rw: float, rh: float) -> float:
        ox = max(0.0, min(self.right, rx + rw) - max(self.x, rx))
        oy = max(0.0, min(self.bottom, ry + rh) - max(self.y, ry))
        return ox * oy


def screen_for_point(screens, px, py):
    """Screen containing (px, py); nearest screen if the point is in a gap
    (displays arranged with dead space) so pinning never returns None when
    screens exist."""
    screens = list(screens or [])
    if not screens:
        return None
    for s in screens:
        if s.contains(px, py):
            return s
    def dist2(s):
        dx = max(s.x - px, 0, px - (s.right - 1))
        dy = max(s.y - py, 0, py - (s.bottom - 1))
        return dx * dx + dy * dy
    return min(screens, key=dist2)


def screen_for_rect(screens, rx, ry, rw, rh):
    """Screen a window mostly lives on (largest overlap); None if no overlap."""
    best, best_area = None, 0.0
    for s in screens or []:
        a = s.overlap_area(rx, ry, rw, rh)
        if a > best_area:
            best, best_area = s, a
    return best


def clamp_rect_to_screen(screen: Screen, rx, ry, rw, rh, margin: int = 8):
    """Move (never resize, unless bigger than the screen) a window rect so it
    sits fully inside `screen`. Returns (x, y, w, h) ints."""
    w = int(min(rw, max(200, screen.w - 2 * margin)))
    h = int(min(rh, max(150, screen.h - 2 * margin)))
    x = int(min(max(rx, screen.x + margin), screen.right - margin - w))
    y = int(min(max(ry, screen.y + margin), screen.bottom - margin - h))
    return x, y, w, h


def centered_rect(screen: Screen, rw, rh):
    w = int(min(rw, screen.w))
    h = int(min(rh, screen.h))
    return screen.x + (screen.w - w) // 2, screen.y + (screen.h - h) // 2, w, h


def clamp_point_to_screen(screen: Screen, px, py, margin: int = 2):
    return (min(max(px, screen.x + margin), screen.right - 1 - margin),
            min(max(py, screen.y + margin), screen.bottom - 1 - margin))


def window_needs_move(screen: Screen, rx, ry, rw, rh, min_visible: float = 0.6) -> bool:
    """True when less than `min_visible` of the window area is on the pinned
    screen — i.e. it effectively opened on another display."""
    area = max(1.0, float(rw) * float(rh))
    return (screen.overlap_area(rx, ry, rw, rh) / area) < min_visible


def applescript_set_bounds(app_name: str, x, y, w, h) -> str:
    """AppleScript that moves/resizes the front window of `app_name` to the
    given global bounds. Bounds are ints we computed — no user text enters
    the script except the app name, which is escaped."""
    app = str(app_name).replace("\\", "\\\\").replace('"', '\\"')
    return (
        f'tell application "{app}"\n'
        f'  if (count of windows) > 0 then\n'
        f'    set bounds of front window to {{{int(x)}, {int(y)}, '
        f'{int(x) + int(w)}, {int(y) + int(h)}}}\n'
        f'  end if\n'
        f'end tell'
    )


def applescript_get_bounds(app_name: str) -> str:
    app = str(app_name).replace("\\", "\\\\").replace('"', '\\"')
    return (
        f'tell application "{app}"\n'
        f'  if (count of windows) > 0 then return bounds of front window\n'
        f'  return ""\n'
        f'end tell'
    )


def parse_bounds(text):
    """Parse AppleScript bounds output 'x1, y1, x2, y2' -> (x, y, w, h)."""
    try:
        parts = [int(float(p.strip())) for p in str(text).split(",")]
        if len(parts) != 4:
            return None
        x1, y1, x2, y2 = parts
        if x2 <= x1 or y2 <= y1:
            return None
        return x1, y1, x2 - x1, y2 - y1
    except Exception:
        return None


# ── Process-wide registry ────────────────────────────────────────────────────
# UI thread writes (icon dragged / shown), action threads read. One lock,
# tiny state: screen list + pinned screen + icon centre.

_lock = threading.Lock()
_screens: list[Screen] = []
_pinned: Screen | None = None
_icon_xy: tuple[float, float] | None = None


def set_screens(screens) -> None:
    """Register the real display list (from Qt). Keeps the pin if it still
    exists; otherwise re-pins from the last icon position / first screen."""
    global _screens, _pinned
    with _lock:
        _screens = [s for s in (screens or []) if s and s.w > 0 and s.h > 0]
        if _pinned is not None and _pinned in _screens:
            return
        if _icon_xy is not None and _screens:
            _pinned = screen_for_point(_screens, *_icon_xy)
        elif _screens:
            _pinned = _screens[0]
        else:
            _pinned = None


def set_icon_position(px, py) -> Screen | None:
    """Icon moved/shown at global (px, py) centre. Re-pins the work display
    to the screen under the icon. Returns the pinned screen."""
    global _pinned, _icon_xy
    with _lock:
        _icon_xy = (float(px), float(py))
        if _screens:
            _pinned = screen_for_point(_screens, px, py)
        return _pinned


def pinned_screen() -> Screen | None:
    with _lock:
        return _pinned


def all_screens() -> list[Screen]:
    with _lock:
        return list(_screens)


def icon_position():
    with _lock:
        return _icon_xy


def reset_for_tests() -> None:
    global _screens, _pinned, _icon_xy
    with _lock:
        _screens, _pinned, _icon_xy = [], None, None
