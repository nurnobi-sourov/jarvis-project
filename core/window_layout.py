"""Precise window sizing/arranging (Skydive-window round, 2026-12-22).

User: in the Skydive video he gave (https://youtu.be/1_UDR7tRZyE), told
"size eto-eto koro" Skydive makes exactly that size; his Jarvis could not
even do 50%. Root gap found in code: the ONLY sizing path was
arrange_profiles (two Chrome profiles tiled, never verified). A plain
"window 50% koro" / "left half koro" / "1200x800 koro" had NO fast plan
and NO reflex — it fell to the Live model's mood, i.e. stall/question.

This module is the deterministic brain for window geometry:
- parse_window_command(): Banglish/Bengali/English + garbled variants ->
  a layout spec (percent / half / third / exact px / fullscreen / center /
  two-window split), with target app when named. Negated commands
  ("50% koro na") parse to None — never resize on a "na".
- layout_rect()/split_rects(): exact rect math on the PINNED display
  (icon's screen), menu-bar inset respected, odd widths split without
  losing/gaining a pixel (50/50 of 1513 = 756 + 757).
- verify_bounds(): read-back check with tolerance + correction target;
  a resize is only "done" when the actual bounds match.
- AppleScript builders: System Events position/size (works for any app,
  needs Accessibility) with app-bounds fallback script; set+read-back in
  one script so verification is not a second guess.

Pure functions, no I/O — the executor lives in actions/window_control.py.
Honest limit: macOS apps enforce minimum sizes and fullscreen/Space
windows may refuse; verify_bounds then reports the honest delta instead
of claiming the exact size.
"""
from __future__ import annotations

import re

from core.display_pin import Screen

# Menu bar + a hair of breathing room: windows tile below it, like Skydive.
MENU_BAR = 25

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# Spoken numbers (Banglish/Bengali/English + common garbles) -> value.
_WORD_NUM = {
    "zero": 0, "shunno": 0, "শূন্য": 0,
    "ten": 10, "dosh": 10, "দশ": 10,
    "twenty": 20, "bish": 20, "বিশ": 20,
    "twenty five": 25, "pochish": 25, "পঁচিশ": 25, "pachish": 25,
    "thirty": 30, "trish": 30, "ত্রিশ": 30,
    "forty": 40, "challish": 40, "চল্লিশ": 40,
    "fifty": 50, "fifti": 50, "panchash": 50, "pachash": 50, "ponchash": 50,
    "পঞ্চাশ": 50, "পঞ্চাস": 50,
    "sixty": 60, "shat": 60, "ষাট": 60, "shait": 60,
    "seventy": 70, "sottor": 70, "সত্তর": 70,
    "seventy five": 75, "pochattor": 75, "পঁচাত্তর": 75,
    "eighty": 80, "ashi": 80, "আশি": 80,
    "ninety": 90, "nobboi": 90, "নব্বই": 90,
    "hundred": 100, "eksho": 100, "একশো": 100, "ek sho": 100,
    "thirty three": 33, "tetrish": 33, "tharti": 30, "forti": 40,
    "ponero": 15, "পনেরো": 15, "poitirish": 35, "পঁয়ত্রিশ": 35,
    "poitallish": 45, "পঁয়তাল্লিশ": 45, "ponchanno": 55, "পঞ্চান্ন": 55,
    "poishotti": 65, "পঁয়ষট্টি": 65, "pochattor": 75, "pochashi": 85,
    "পঁচাশি": 85, "pochanobboi": 95, "পঁচানব্বই": 95, "kuri": 20,
    "কুড়ি": 20, "chollish": 40, "pachattor": 75,
    "sixty six": 66, "sixty seven": 67,
}

_APPS = {
    "chrome": "Google Chrome", "ক্রোম": "Google Chrome",
    "youtube": "Google Chrome", "ইউটিউব": "Google Chrome",
    "facebook": "Google Chrome", "chatgpt": "Google Chrome",
    "gmail": "Google Chrome", "browser": "Google Chrome",
    "ব্রাউজার": "Google Chrome",
    "finder": "Finder", "ফাইন্ডার": "Finder",
    "safari": "Safari", "সাফারি": "Safari",
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
    "terminal": "Terminal", "টার্মিনাল": "Terminal",
    "figma": "Figma", "capcut": "CapCut", "notion": "Notion",
}

_RESIZE_VERBS = (
    "koro", "kor", "dao", "set", "make", "resize", "size", "choto",
    "boro", "rakho", "boshao", "lagao", "করো", "কর", "দাও", "রাখো",
    "বসাও", "ছোট", "বড়", "সাইজ",
)


def _norm(text: str) -> str:
    t = (text or "").translate(_BN_DIGITS).lower().strip()
    t = t.replace("％", "%").replace("×", "x")
    return re.sub(r"\s+", " ", t)


def _negated(t: str) -> bool:
    return bool(re.search(
        r"\b(koro|kor|dao|set|make|resize)\s+na\b|করো\s*না|দিও\s*না|"
        r"\b(don'?t|do not|never)\b[^.]{0,20}\b(resize|size|half|fullscreen)\b",
        t))


def _percent(t: str):
    """Percent value from digits or spoken words, else None."""
    m = re.search(r"(\d{1,3})\s*(?:%|percent|parcent|persent|parsent|parsen|persan|shotangsho|পার্সেন্ট|"
                  r"শতাংশ)", t)
    if m:
        v = int(m.group(1))
        return v if 5 <= v <= 100 else None
    for word in sorted(_WORD_NUM, key=len, reverse=True):
        if re.search(rf"(?:^|\s){re.escape(word)}\s*(?:%|percent|parcent|parsent|persan|shotangsho|"
                     rf"persent|পার্সেন্ট|শতাংশ)", t):
            return _WORD_NUM[word]
    return None


def _target_app(t: str) -> str:
    for key in sorted(_APPS, key=len, reverse=True):
        if key in t:
            return _APPS[key]
    return ""  # frontmost app


def _all_percents(t: str):
    """All percent values in order (digits or spoken words)."""
    out=[]
    for m in re.finditer(r"(\d{1,3})\s*(?:%|percent|parcent|persent|parsent|parsen|persan|shotangsho|পার্সেন্ট|শতাংশ)", t):
        v=int(m.group(1))
        if 5<=v<=100: out.append((m.start(),v))
    for word in sorted(_WORD_NUM, key=len, reverse=True):
        for m in re.finditer(rf"(?:^|\s)({re.escape(word)})\s*(?:%|percent|parcent|parsent|persan|shotangsho|persent|পার্সেন্ট|শতাংশ)", t):
            out.append((m.start(),_WORD_NUM[word]))
    out.sort()
    # dedupe same position
    seen=set(); res=[]
    for pos,v in out:
        if pos in seen: continue
        seen.add(pos); res.append(v)
    return res

def _named_split(t: str):
    """27-bag: 'chrome 70% jarvis 30% rakho' / reverse / spoken numbers.
    Two named targets each with a percent = split_named, left target
    first-mentioned. Jarvis own panel is a real target."""
    pcts=_all_percents(t)
    if len(pcts)<2: return None
    targets=[]
    for name,app in (("chrome","Google Chrome"),("ক্রোম","Google Chrome"),
                     ("browser","Google Chrome"),("jarvis","JARVIS"),
                     ("জার্ভিস","JARVIS"),("panel","JARVIS"),("প্যানেল","JARVIS")):
        i=t.find(name)
        if i>=0 and app not in [a for _,a in targets]:
            targets.append((i,app))
    if len(targets)<2: return None
    targets.sort()
    # pair percent nearest after each target, else order pairing
    ratios=[]
    # positions of percents
    pos=[]
    for m in re.finditer(r"(\d{1,3})\s*(?:%|percent|parcent|persent|parsent|parsen|persan|shotangsho|পার্সেন্ট|শতাংশ)", t):
        pos.append((m.start(),int(m.group(1))))
    if len(pos)>=2:
        for ti,_app in targets[:2]:
            after=[v for p,v in pos if p>ti]
            ratios.append(after[0] if after else pcts[len(ratios)])
    else:
        ratios=pcts[:2]
    if sum(ratios)!=100:
        # normalise only if close (70/30 spoken as 70 and 30 exactly usually)
        if abs(sum(ratios)-100)>5: return None
        ratios=[round(ratios[0]*100/sum(ratios)),0]
        ratios[1]=100-ratios[0]
    return {"kind":"split_named","app":targets[0][1],
            "targets":[a for _,a in targets[:2]],"ratios":ratios,"count":2}


def parse_window_command(text: str) -> dict | None:
    """Parse a window sizing/arranging command into a layout spec.

    Spec: {kind, app, ...} where kind is one of:
      percent {pct, side}   side: left|right|center (default left for
                            <=50, center above — Skydive keeps it visible)
      half {side}           left|right|top|bottom
      third {side, span}    left|center|right, span 1|2
      exact {w, h}          pixels, centered
      fullscreen {}         pinned-display full rect (below menu bar)
      center {pct}          centered at pct of screen (default 80)
      split {count, ratios} two/three windows side by side
    Returns None when this is not a window command (or is negated).
    """
    t = _norm(text)
    if not t or _negated(t):
        return None
    app = _target_app(t)
    has_verb = any(v in t for v in _RESIZE_VERBS)
    windowish = any(w in t for w in (
        "window", "উইন্ডো", "screen", "স্ক্রিন", "display", "ডিসপ্লে",
        "profile", "প্রোফাইল", "chrome", "ক্রোম", "browser", "ব্রাউজার",
        "half", "ordhek", "অর্ধেক", "fullscreen", "full screen", "%",
        "percent", "parsent", "পার্সেন্ট"))

    named = _named_split(t)
    if named:
        return named
    # Two/three windows side by side (profiles or windows).
    two = bool(re.search(
        r"\b(duto|duti|two|2|dui|দুটো|দুটি|দুই)\b[^.]{0,30}"
        r"(profile|window|প্রোফাইল|উইন্ডো)", t)) or (
        "pasapashi" in t or "পাশাপাশি" in t or "side by side" in t)
    if two and ("profile" in t or "প্রোফাইল" in t or "window" in t
                or "উইন্ডো" in t or "pasapashi" in t or "পাশাপাশি" in t):
        pct = _percent(t)
        if pct and pct != 50:
            ratios = [pct, 100 - pct]
        else:
            ratios = [50, 50]
        return {"kind": "split", "app": app or "Google Chrome",
                "count": 2, "ratios": ratios,
                "profiles": ("profile" in t or "প্রোফাইল" in t)}

    # Exact pixels: 1200x800 / 1200 by 800 / width 1200 height 800.
    m = re.search(r"(\d{3,5})\s*(?:x|by|×|\*)\s*(\d{3,5})", t)
    if m and (windowish or has_verb):
        return {"kind": "exact", "app": app,
                "w": int(m.group(1)), "h": int(m.group(2))}
    mw = re.search(r"(?:width|chowra|চওড়া|w)\s*[:=]?\s*(\d{3,5})", t)
    mh = re.search(r"(?:height|lomba|লম্বা|h)\s*[:=]?\s*(\d{3,5})", t)
    if mw and mh:
        return {"kind": "exact", "app": app,
                "w": int(mw.group(1)), "h": int(mh.group(1))}

    # Fullscreen / maximize.
    if re.search(r"full\s*screen|fullscreen|puro screen|পুরো স্ক্রিন|"
                 r"maximi[sz]e|full display|pura screen", t):
        return {"kind": "fullscreen", "app": app}

    # Thirds (before percent: "ek tritiyangsho" has no %).
    if re.search(r"tritiyangsho|তৃতীয়াংশ|one third|1/3|ek vag|\bthird\b", t):
        side = ("right" if re.search(r"right|dan|ডান", t)
                else "center" if re.search(r"center|majh|মাঝ", t)
                else "left")
        return {"kind": "third", "app": app, "side": side, "span": 1}
    if re.search(r"two third|2/3|dui tritiyangsho", t):
        side = "right" if re.search(r"right|dan|ডান", t) else "left"
        return {"kind": "third", "app": app, "side": side, "span": 2}

    # Halves by side (left half / bam pashe ordhek / top half...).
    half = bool(re.search(
        r"\bhalf\b|ordhek|অর্ধেক|haaf|50\s*/\s*50", t))
    side = None
    if re.search(r"\bleft\b|bam|বাম|left side|বাম পাশ", t):
        side = "left"
    elif re.search(r"\bright\b|dan|ডান|right side|ডান পাশ", t):
        side = "right"
    elif re.search(r"\btop\b|upore|উপরে|upper", t):
        side = "top"
    elif re.search(r"\bbottom\b|niche|নিচে|lower", t):
        side = "bottom"
    if half and (windowish or has_verb or side):
        return {"kind": "half", "app": app, "side": side or "left"}

    # Percent of screen: "50% koro", "window ta 70 percent koro".
    pct = _percent(t)
    if pct is not None and (windowish or has_verb):
        if re.search(r"center|majh|মাঝ|মাঝখানে", t):
            ps = "center"
        elif side in ("left", "right"):
            ps = side
        else:
            ps = "left" if pct <= 50 else "center"
        return {"kind": "percent", "app": app, "pct": pct, "side": ps}

    # Center (optionally with size word): "majhkhane rakho", "center koro".
    if re.search(r"\bcenter\b|majhkhane|মাঝখানে|majhe rakho|মাঝে রাখো", t) \
            and (windowish or has_verb):
        return {"kind": "center", "app": app, "pct": 80}

    # Bare side + verb: "bam pashe rakho" = left half (Skydive shorthand).
    if side in ("left", "right") and has_verb and windowish:
        return {"kind": "half", "app": app, "side": side}
    return None


def usable_rect(screen: Screen, menu_bar: int = MENU_BAR):
    """Pinned-display rect below the menu bar: (x, y, w, h)."""
    top = menu_bar if screen.y == 0 else 0
    return screen.x, screen.y + top, screen.w, screen.h - top


def layout_rect(screen: Screen, spec: dict):
    """Exact target rect (x, y, w, h) for a single-window spec."""
    x, y, w, h = usable_rect(screen)
    kind = spec.get("kind")
    if kind == "fullscreen":
        return x, y, w, h
    if kind == "half":
        side = spec.get("side", "left")
        if side == "left":
            return x, y, w // 2, h
        if side == "right":
            return x + w // 2, y, w - w // 2, h
        if side == "top":
            return x, y, w, h // 2
        return x, y + h // 2, w, h - h // 2
    if kind == "third":
        span = int(spec.get("span", 1))
        tw = w * span // 3
        side = spec.get("side", "left")
        if side == "right":
            return x + w - tw, y, tw, h
        if side == "center":
            return x + (w - tw) // 2, y, tw, h
        return x, y, tw, h
    if kind == "percent":
        pct = max(5, min(100, int(spec.get("pct", 50))))
        tw = max(200, w * pct // 100)
        side = spec.get("side", "left")
        if side == "right":
            return x + w - tw, y, tw, h
        if side == "center":
            th = max(150, h * pct // 100)
            return x + (w - tw) // 2, y + (h - th) // 2, tw, th
        return x, y, tw, h
    if kind == "exact":
        tw = min(int(spec["w"]), w)
        th = min(int(spec["h"]), h)
        return x + (w - tw) // 2, y + (h - th) // 2, tw, th
    if kind == "center":
        pct = max(20, min(100, int(spec.get("pct", 80))))
        tw, th = w * pct // 100, h * pct // 100
        return x + (w - tw) // 2, y + (h - th) // 2, tw, th
    raise ValueError(f"not a single-window spec: {kind!r}")


def split_rects(screen: Screen, ratios) -> list:
    """Side-by-side rects for ratios (e.g. [50,50], [70,30]). Widths sum
    EXACTLY to the usable width — no pixel lost/gained at the seam."""
    x, y, w, h = usable_rect(screen)
    total = float(sum(ratios)) or 1.0
    rects, cx = [], x
    for i, r in enumerate(ratios):
        if i == len(ratios) - 1:
            tw = x + w - cx
        else:
            tw = int(round(w * float(r) / total))
        rects.append((cx, y, tw, h))
        cx += tw
    return rects


def verify_bounds(actual, target, tol: int = 4) -> dict:
    """Read-back verification. actual/target are (x, y, w, h).
    ok only when every edge is within tol px — 'done' means verified."""
    if not actual:
        return {"ok": False, "reason": "no read-back", "delta": None}
    delta = tuple(int(a) - int(b) for a, b in zip(actual, target))
    ok = all(abs(d) <= tol for d in delta)
    return {"ok": ok, "delta": delta,
            "reason": "verified" if ok else f"off by {delta}"}


def _esc(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def applescript_set_and_read(app: str, rect, window_index: int = 1,
                             size_first: bool = False) -> str:
    """Set position+size via System Events (Accessibility) and read back
    in the SAME script. Returns 'x,y,w,h' or 'ERR:...'. Empty app =
    frontmost application process."""
    x, y, w, h = (int(v) for v in rect)
    idx = max(1, int(window_index))
    if app:
        proc = f'process "{_esc(app)}"'
        activate = f'tell application "{_esc(app)}" to activate\n'
    else:
        proc = "first application process whose frontmost is true"
        activate = ""
    return (
        activate
        + 'tell application "System Events"\n'
        + f'  tell {proc}\n'
        + f'    if (count of windows) < {idx} then return "ERR:no-window"\n'
        + (f'    set size of window {idx} to {{{w}, {h}}}\n'
           f'    set position of window {idx} to {{{x}, {y}}}\n'
           if size_first else
           f'    set position of window {idx} to {{{x}, {y}}}\n'
           f'    set size of window {idx} to {{{w}, {h}}}\n')
        + '    delay 0.15\n'
        + f'    set p to position of window {idx}\n'
        + f'    set s to size of window {idx}\n'
        + '    return (item 1 of p as text) & "," & (item 2 of p as text)'
        + ' & "," & (item 1 of s as text) & "," & (item 2 of s as text)\n'
        + '  end tell\nend tell'
    )


def applescript_app_bounds(app: str, rect, window_index: int = 1) -> str:
    """Fallback: the app's own bounds dictionary (Chrome/Finder/Safari).
    Returns 'x,y,w,h' read back, or 'ERR:...'."""
    x, y, w, h = (int(v) for v in rect)
    idx = max(1, int(window_index))
    a = _esc(app or "Google Chrome")
    return (
        f'tell application "{a}"\n'
        f'  if (count of windows) < {idx} then return "ERR:no-window"\n'
        f'  set bounds of window {idx} to {{{x}, {y}, {x + w}, {y + h}}}\n'
        '  delay 0.15\n'
        f'  set b to bounds of window {idx}\n'
        '  return (item 1 of b as text) & "," & (item 2 of b as text) & ","'
        ' & ((item 3 of b) - (item 1 of b) as text) & ","'
        ' & ((item 4 of b) - (item 2 of b) as text)\n'
        'end tell'
    )


def parse_rect(text):
    """Parse 'x,y,w,h' read-back -> tuple, else None."""
    try:
        parts = [int(float(p.strip())) for p in str(text).split(",")]
        if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
            return None
        return tuple(parts)
    except Exception:
        return None


def describe(spec: dict, rect) -> str:
    x, y, w, h = rect
    kind = spec.get("kind")
    if kind == "percent":
        what = f"{spec['pct']}% ({spec.get('side', 'left')})"
    elif kind == "half":
        what = f"{spec.get('side', 'left')} half"
    elif kind == "third":
        what = f"{spec.get('side', 'left')} third x{spec.get('span', 1)}"
    elif kind == "exact":
        what = f"{spec['w']}x{spec['h']}"
    else:
        what = str(kind)
    return f"{what} -> {w}x{h} at ({x},{y})"
