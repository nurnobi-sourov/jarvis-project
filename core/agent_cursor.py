"""Thread-safe bridge from automation actions to the visible agent cursor."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from functools import wraps
from typing import Callable

_lock = threading.Lock()
_listener: Callable[[float, float, float, tuple[float, float] | None], None] | None = None
_activity_listener: Callable[[bool], None] | None = None
_activity_depth = 0
_detached_depth = 0

# Passed as `start` to say: animate from where the agent cursor already is.
AGENT_ONLY = ("agent", "only")


@contextmanager
def detached():
    """The agent works at its own spot while the user keeps the real pointer.

    Inside this block the overlay stops following the system pointer and is not
    clamped to the display that holds the JARVIS icon."""
    global _detached_depth
    with _lock:
        _detached_depth += 1
    try:
        yield
    finally:
        with _lock:
            _detached_depth -= 1


def is_detached() -> bool:
    return _detached_depth > 0


def set_listener(
    listener: Callable[[float, float, float, tuple[float, float] | None], None] | None,
    activity_listener: Callable[[bool], None] | None = None,
) -> None:
    global _listener, _activity_listener
    with _lock:
        _listener = listener
        _activity_listener = activity_listener
        active = _activity_depth > 0
    if active and activity_listener is not None:
        try:
            activity_listener(True)
        except Exception:
            pass


def begin_activity() -> None:
    """Keep the dedicated cursor visible for a complete automation action."""
    global _activity_depth
    with _lock:
        _activity_depth += 1
        notify = _activity_depth == 1
        listener = _activity_listener
    if notify and listener is not None:
        try:
            listener(True)
        except Exception:
            pass


def end_activity() -> None:
    """Release one automation action's cursor visibility lease."""
    global _activity_depth
    with _lock:
        if _activity_depth <= 0:
            return
        _activity_depth -= 1
        notify = _activity_depth == 0
        listener = _activity_listener
    if notify and listener is not None:
        try:
            listener(False)
        except Exception:
            pass


@contextmanager
def activity():
    begin_activity()
    try:
        yield
    finally:
        end_activity()


def track_activity(function):
    """Decorator for an automation handler that moves the pointer."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        with activity():
            return function(*args, **kwargs)
    return wrapped


def move_to(
    x: float,
    y: float,
    duration: float = 0.14,
    start: tuple[float, float] | None = None,
) -> None:
    """Ask the UI to animate the agent cursor; safe from worker threads."""
    with _lock:
        listener = _listener
        if _detached_depth > 0:
            start = AGENT_ONLY
    if listener is None:
        return
    try:
        listener(float(x), float(y), max(0.0, float(duration)), start)
    except Exception:
        pass
