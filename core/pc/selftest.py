"""Jarvis tests its own eyes and hands on this machine.

    python3 -m core.pc.selftest            read-only checks
    python3 -m core.pc.selftest --live     also changes settings and puts them back

PASS means the value was read, or a change was read back and then restored.
SKIP names what this machine lacks. The exit code is 1 if anything FAILs.
"""
from __future__ import annotations

import sys
import time

from core.pc import audio, brightness, devices, displays, inventory, system, ui
from core.pc.host import OS, Outcome


def _readers():
    must = {"displays": "displays", "system": "system", "storage": "storage"}
    for name, s in inventory.read_many(inventory.READERS).items():
        if s.error:
            yield name, "FAIL", s.error
        elif name in must and not s.items:
            yield name, "FAIL", "read, but found none"
        else:
            yield name, "PASS", inventory.describe(name, s).split(" Note:")[0][:150]


def _apps():
    err = ui.backend().ready()
    if err:
        yield "control of apps", "FAIL", err
        return
    ws = ui.windows()
    yield "windows", "PASS" if ws else "SKIP", f"{len(ws)} open"
    app = next((a for a in ui.backend().apps() if a["name"] in ("Finder", "explorer")), None)
    a = app or (ui.backend().apps() or [None])[0]
    if a:
        nodes, err = ui.snapshot(a["name"])
        yield "reading an app's controls", "PASS" if nodes else "FAIL", \
            f"{len(nodes)} in {a['name']} {err}"


def _round_trip(label, get, put, other):
    """Change, check, restore, check again."""
    old = get()
    if old is None:
        return label, "SKIP", "not available on this machine"
    changed: Outcome | None = None
    try:
        changed = put(other(old))
    finally:
        back = put(old)
    if not changed.ok:
        return label, "SKIP", changed.message
    good = changed.verified and back.verified
    return label, "PASS" if good else "FAIL", f"{changed} | restored: {back.verified}"


def _live():
    from core import undo
    saved = undo._stack[:]                      # tests must not fill the undo list
    yield _round_trip("speaker volume", lambda: audio.level("output")[0],
                      lambda v: audio.set_level("output", v), lambda v: v - 4 if v > 10 else v + 4)
    yield _round_trip("microphone level", lambda: audio.level("input")[0],
                      lambda v: audio.set_level("input", v), lambda v: v - 4 if v > 10 else v + 4)
    yield _round_trip("mouse speed", devices.mouse_speed, devices.set_mouse_speed,
                      lambda v: v + 1 if v < 10 else v - 1)
    yield _round_trip("scroll direction", devices.natural_scroll,
                      devices.set_natural_scroll, lambda v: not v)
    for d in displays.read().items:
        yield _round_trip(f"brightness of display #{d['index']}",
                          lambda n=d["index"]: brightness.get(n)[0],
                          lambda v, n=d["index"]: brightness.set_level(n, v),
                          lambda v: v - 10 if v > 30 else v + 10)
        out = displays.set_mode(d["index"], d["width"], d["height"], d["hz"])
        yield f"resolution call on display #{d['index']}", \
            "PASS" if out.verified else "SKIP" if not out.ok else "FAIL", str(out)
    on = system.keep_awake(1)
    off = system.keep_awake(0)
    yield "keep awake", "PASS" if on.verified and off.verified else "FAIL", str(on)
    with undo._lock:
        undo._stack[:] = saved


def checks(live: bool = False):
    for part in (_readers, _apps, *((_live,) if live else ())):
        try:
            yield from part()
        except Exception as e:
            yield part.__name__.strip("_"), "FAIL", f"{type(e).__name__}: {e}"


def summary(live: bool = False) -> str:
    rows = list(checks(live))
    bad = [r for r in rows if r[1] == "FAIL"]
    head = f"Self-test on {OS}: {sum(r[1] == 'PASS' for r in rows)} passed, " \
           f"{len(bad)} failed, {sum(r[1] == 'SKIP' for r in rows)} not available here."
    return head + "".join(f"\n{state} {name}: {detail}" for name, state, detail in rows
                          if state != "PASS")


def main() -> int:
    live = "--live" in sys.argv
    start, failed = time.time(), 0
    print(f"Jarvis PC self-test on {OS}{' (live)' if live else ''}")
    for name, state, detail in checks(live):
        failed += state == "FAIL"
        print(f"{state:5}{name:32}{detail}", flush=True)
    print(f"{'FAILED: ' + str(failed) if failed else 'All good'} in {time.time() - start:.1f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
