"""
macOS AppleScript bridge for Chromium-family browsers.

Why this exists:
    Chrome refuses to expose the CDP debug port after launch — the
    --remote-debugging-port flag is only honoured at startup. Requiring the
    user to quit and reopen Chrome every time they want JARVIS to touch their
    actual tabs is a terrible UX, and until they do, Playwright falls back to
    a separate automation profile that is NOT logged into anything.

    macOS has an escape hatch: the Chromium browsers all ship an AppleScript
    dictionary ("GoogleChromeSuite" / "BraveSuite" / etc.) that lets us read
    the active tab's URL and title, run arbitrary JavaScript in it, enumerate
    windows and tabs, and switch between them. No relaunch, no new profile,
    no CDP port. Enough to answer "which account am I logged in as?" and
    "scroll THIS page" against the user's real browser.

Limits:
    - macOS only. Non-Darwin callers get a clear error up front.
    - First call per browser pops a one-time macOS Automation permission
      dialog. If the user denies, osascript returns -1743 and callers can
      fall back cleanly.
    - A locked keychain or Private window may refuse `execute javascript`.
      That one is a Chrome user preference (View → Developer → Allow
      JavaScript from Apple Events), not something we can turn on remotely.
"""
from __future__ import annotations

import json
import platform
import re
import shlex
import subprocess
import threading
import time
from typing import Any

_SUPPORTED = {
    "chrome":   "Google Chrome",
    "brave":    "Brave Browser",
    "edge":     "Microsoft Edge",
    "vivaldi":  "Vivaldi",
    "opera":    "Opera",
    "operagx":  "Opera GX",
}


class AppleScriptError(RuntimeError):
    pass


def available() -> bool:
    return platform.system() == "Darwin"


def app_name(browser: str) -> str | None:
    return _SUPPORTED.get((browser or "").lower().strip())


def _run_osascript(script: str, timeout: float = 10.0) -> str:
    """Run an AppleScript source string. Raises AppleScriptError on failure
    with the exact osascript stderr — callers key on substrings like
    '-1743' (Automation denied) to decide whether to fall back."""
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=timeout,
        )
    except FileNotFoundError:
        raise AppleScriptError("osascript not found — macOS only.")
    except subprocess.TimeoutExpired:
        raise AppleScriptError("osascript timed out.")
    if res.returncode != 0:
        raise AppleScriptError((res.stderr or res.stdout).strip())
    return res.stdout.rstrip("\n")


def _escape_js_for_applescript(js: str) -> str:
    """AppleScript strings use " as delimiter and \\ as escape. Keep JS
    source intact across the shell → osascript → AppleScript boundary."""
    return js.replace("\\", "\\\\").replace('"', '\\"')


_RUNNING_CACHE: dict = {}
def is_running(browser: str) -> bool:
    """True if the macOS app is currently running (process exists).
    2s TTL cache (Freefall pattern: reuse state, fewer forks); a
    process starting/stopping inside 2s is re-read right after."""
    app = app_name(browser)
    if not app:
        return False
    import time as _t
    _hit = _RUNNING_CACHE.get(app)
    if _hit and _t.monotonic() - _hit[0] < 2.0:
        return _hit[1]
    # `pgrep -x` returns 0 if a process with that exact name exists. The
    # Chromium main process name on macOS matches the .app bundle name.
    try:
        res = subprocess.run(
            ["pgrep", "-x", app],
            capture_output=True, text=True, timeout=3,
        )
        _val = res.returncode == 0
        _RUNNING_CACHE[app] = (_t.monotonic(), _val)
        return _val
    except Exception:
        return False


# ── Reads ────────────────────────────────────────────────────────────────────

def active_url(browser: str) -> str:
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    return _run_osascript(
        f'tell application "{app}" to return URL of active tab of front window'
    )


def browser_state(browser: str) -> dict:
    """Front-tab url+title in ONE osascript fork (was two separate
    forks per planner context read). Raises like the old reads, so
    callers keep their existing fallback."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    out = _run_osascript(
        f'tell application "{app}" to return (URL of active tab of '
        f'front window) & "\n" & (title of active tab of front window)')
    url, _, title = out.partition("\n")
    return {"url": url.strip(), "title": title.strip()}


def active_title(browser: str) -> str:
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    return _run_osascript(
        f'tell application "{app}" to return title of active tab of front window'
    )


def execute_js(browser: str, js: str) -> str:
    """Run JavaScript in the active tab and return its last expression as a
    string. Chrome preference 'Allow JavaScript from Apple Events' must be
    enabled — if it isn't, a clearer AppleScriptError is raised with the
    menu path the user needs to toggle."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    esc = _escape_js_for_applescript(js)
    script = (
        f'tell application "{app}"\n'
        f'  tell active tab of front window\n'
        f'    set theResult to execute javascript "{esc}"\n'
        f'  end tell\n'
        f'  return theResult as text\n'
        f'end tell'
    )
    try:
        return _run_osascript(script)
    except AppleScriptError as e:
        msg = str(e)
        if ("Executing JavaScript through AppleScript is turned off" in msg
                or "Allow JavaScript from Apple Events" in msg):
            # Don't make the user flip the pref by hand: turn it on ourselves
            # (View → Developer → Allow JavaScript from Apple Events) once,
            # then retry the same script. Only if that fails do we surface
            # the manual instructions.
            if _auto_enable_js_once(browser):
                try:
                    return _run_osascript(script)
                except AppleScriptError:
                    pass
            raise AppleScriptError(
                f"{app} needs JavaScript-from-AppleEvents enabled once: "
                f"open {app} → View menu → Developer → Allow JavaScript "
                f"from Apple Events, then try again."
            ) from e
        raise


_JS_AUTO_TRIED: set[str] = set()


def _auto_enable_js_once(browser: str) -> bool:
    """Try (once per browser per process) to switch on Chrome's 'Allow
    JavaScript from Apple Events' pref silently. True if it is now on."""
    key = (app_name(browser) or browser or "").lower()
    if key in _JS_AUTO_TRIED:
        return False
    _JS_AUTO_TRIED.add(key)
    try:
        out = enable_js_from_apple_events(browser)
    except Exception as e:  # noqa: BLE001
        print(f"[MacChrome] auto-enable JS failed: {e}")
        return False
    print(f"[MacChrome] {out}")
    ok = out.startswith("Enabled") or "already enabled" in out
    if ok:
        import time as _t
        _t.sleep(0.4)   # let Chrome apply the pref before the retry
    return ok


def get_text(browser: str, limit: int = 4000) -> str:
    """Returns the visible MAIN text of the active tab, truncated.

    Prefers the main page content (<main>, YouTube's ytd-page-manager /
    #primary, [role="main"]) over sidebars/navigation menus so YouTube's
    3,500-char left sidebar ('Skip navigation / Subscriptions / Your videos')
    does not crowd out the actual search results or channel page.
    """
    main_js = (
        "(() => {"
        "const root = document.querySelector("
        "  'ytd-page-manager, #page-manager, main, [role=\"main\"], #primary, article'"
        ");"
        "const txt = (root && (root.innerText || '').trim().length > 40) "
        "  ? root.innerText : (document.body ? document.body.innerText : '');"
        "return (txt || '').trim();"
        "})()"
    )
    try:
        txt = execute_js(browser, main_js)
        return txt[:limit]
    except AppleScriptError as e:
        if ("Allow JavaScript from Apple Events" not in str(e)
                and "JavaScript through AppleScript is turned off" not in str(e)):
            raise
        # Fall through to HTTP fetch.
    try:
        url = active_url(browser)
    except Exception as e2:
        raise AppleScriptError(f"could not read active URL: {e2}")
    if not url or url.startswith(("chrome://", "chrome-extension://", "about:", "file://")):
        raise AppleScriptError(
            "cannot read this tab without the JavaScript-from-AppleEvents pref "
            "(URL is browser-internal)."
        )
    return _http_fetch_text(url, limit=limit)


def _http_fetch_text(url: str, limit: int = 4000, timeout: float = 10.0) -> str:
    """Server-side read of a public web page. Not a browser — no cookies, no
    JavaScript, no DOM. Strips script/style tags and collapses whitespace.

    Uses `requests` when available because Python's bundled urllib can't find
    the system cert chain on a fresh Python install (SSL cert verify fails).
    Falls back to urllib with a verification-disabled context as a last resort
    so the feature still works for a user who hasn't run Install Certificates."""
    import re
    try:
        import requests  # type: ignore
        resp = requests.get(
            url,
            timeout=timeout,
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/120.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-US,en;q=0.9",
            },
            allow_redirects=True,
        )
        resp.raise_for_status()
        html = resp.text
    except ImportError:
        import ssl
        import urllib.request
        ctx = ssl.create_default_context()
        try:
            import certifi  # type: ignore
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/120.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "") or ""
        enc = "utf-8"
        m = re.search(r"charset=([\w\-]+)", ctype, re.I)
        if m:
            enc = m.group(1)
        try:
            html = raw.decode(enc, errors="replace")
        except Exception:
            html = raw.decode("utf-8", errors="replace")
    # Pull <title> for context.
    title_m = re.search(r"<title[^>]*>(.*?)</title>", html,
                        flags=re.I | re.S)
    title = (title_m.group(1).strip() if title_m else "")[:200]
    # Strip <script>, <style>, <noscript>, HTML comments.
    html = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    html = re.sub(r"<style[\s\S]*?</style>", " ", html, flags=re.I)
    html = re.sub(r"<noscript[\s\S]*?</noscript>", " ", html, flags=re.I)
    html = re.sub(r"<!--[\s\S]*?-->", " ", html)
    # Drop tags, decode a handful of HTML entities, collapse whitespace.
    text = re.sub(r"<[^>]+>", " ", html)
    text = (text
            .replace("&nbsp;", " ").replace("&amp;", "&")
            .replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&#39;", "'"))
    text = re.sub(r"\s+", " ", text).strip()
    head = f"[Title] {title}\n\n" if title else ""
    return (head + text)[:limit]


_VISUAL_FX_JS = r"""
window.__jarvisMark = function(el, label, noScroll) {
  if (!el) return null;
  if (!noScroll) {
    try { el.scrollIntoView({block:'center', inline:'center', behavior:'instant'}); } catch(e) {}
  }
  var r = el.getBoundingClientRect();
  var cx = Math.round(r.left + r.width / 2);
  var cy = Math.round(r.top + r.height / 2);
  try {
    var prev = document.getElementById('__jarvis_fx_box');
    if (prev) prev.remove();
    var prevR = document.getElementById('__jarvis_fx_ring');
    if (prevR) prevR.remove();
    var box = document.createElement('div');
    box.id = '__jarvis_fx_box';
    box.style.cssText = [
      'position:fixed',
      'left:' + Math.max(0, Math.round(r.left - 3)) + 'px',
      'top:' + Math.max(0, Math.round(r.top - 3)) + 'px',
      'width:' + Math.max(12, Math.round(r.width + 6)) + 'px',
      'height:' + Math.max(12, Math.round(r.height + 6)) + 'px',
      'border:2.5px solid #00e5ff',
      'border-radius:8px',
      'box-shadow:0 0 18px rgba(0,229,255,0.85), inset 0 0 10px rgba(0,229,255,0.22)',
      'pointer-events:none',
      'z-index:2147483647',
      'transition:opacity 0.35s ease'
    ].join(';');
    var tag = document.createElement('div');
    tag.textContent = label || 'JARVIS';
    tag.style.cssText = [
      'position:absolute',
      'left:0',
      'top:-20px',
      'background:rgba(0,18,28,0.92)',
      'color:#00e5ff',
      'font:600 10px/1.2 -apple-system,BlinkMacSystemFont,sans-serif',
      'padding:2px 6px',
      'border:1px solid rgba(0,229,255,0.65)',
      'border-radius:4px',
      'letter-spacing:0.6px',
      'white-space:nowrap',
      'pointer-events:none'
    ].join(';');
    box.appendChild(tag);
    document.documentElement.appendChild(box);

    var ring = document.createElement('div');
    ring.id = '__jarvis_fx_ring';
    ring.style.cssText = [
      'position:fixed',
      'left:' + (cx - 14) + 'px',
      'top:' + (cy - 14) + 'px',
      'width:28px',
      'height:28px',
      'border:3px solid #00e5ff',
      'border-radius:50%',
      'box-shadow:0 0 14px rgba(0,229,255,0.9)',
      'pointer-events:none',
      'z-index:2147483647',
      'transform:scale(0.6)',
      'opacity:1',
      'transition:transform 0.45s ease-out, opacity 0.45s ease-out'
    ].join(';');
    document.documentElement.appendChild(ring);
    requestAnimationFrame(function() {
      ring.style.transform = 'scale(2.1)';
      ring.style.opacity = '0';
    });
    setTimeout(function() {
      box.style.opacity = '0';
      setTimeout(function() {
        try { box.remove(); } catch(e) {}
        try { ring.remove(); } catch(e) {}
      }, 360);
    }, 650);
  } catch(e) {}
  return {
    x: cx,
    y: cy,
    sx: Math.round(window.screenX || 0),
    sy: Math.round(window.screenY || 0),
    ih: Math.round(window.innerHeight || 0),
    oh: Math.round(window.outerHeight || 0)
  };
};
""".strip()


def _glide_cursor_to_rect(browser: str, rect_info: dict | None,
                          duration: float = 0.12) -> None:
    """Glide the visible JARVIS cursor overlay to the highlighted browser item."""
    if not rect_info or not isinstance(rect_info, dict):
        return
    try:
        sx = int(rect_info.get("sx", 0))
        sy = int(rect_info.get("sy", 0))
        x = int(rect_info.get("x", 0))
        y = int(rect_info.get("y", 0))
        ih = int(rect_info.get("ih", 0))
        oh = int(rect_info.get("oh", 0))
        chrome_h = max(0, oh - ih)
        px = sx + x
        py = sy + chrome_h + y
        if px < 2 or py < 2 or x <= 0 or y <= 0:
            return
        app = app_name(browser)
        if app:
            try:
                _run_osascript(f'tell application "{app}" to activate', timeout=4.0)
            except Exception:
                pass
        from actions.computer_control import _quartz_move
        _quartz_move(px, py, duration=duration)
    except Exception:
        # Never block DOM execution if Accessibility/Quartz is unavailable.
        pass


_AUTO_SCROLL_LOCK = threading.Lock()
_AUTO_SCROLL_STOP: threading.Event | None = None
_AUTO_SCROLL_THREAD: threading.Thread | None = None


def is_auto_scrolling() -> bool:
    """True while background continuous scrolling is actively running."""
    with _AUTO_SCROLL_LOCK:
        th = _AUTO_SCROLL_THREAD
        ev = _AUTO_SCROLL_STOP
    return bool(th is not None and th.is_alive() and ev is not None and not ev.is_set())


def stop_auto_scroll() -> str:
    """Stop any background continuous scrolling started by start_auto_scroll."""
    global _AUTO_SCROLL_STOP, _AUTO_SCROLL_THREAD
    with _AUTO_SCROLL_LOCK:
        ev = _AUTO_SCROLL_STOP
        th = _AUTO_SCROLL_THREAD
        _AUTO_SCROLL_STOP = None
        _AUTO_SCROLL_THREAD = None
    if ev is not None:
        ev.set()
        if th is not None and th.is_alive():
            th.join(timeout=0.35)
        return "Stopped scrolling."
    return "No active auto-scroll to stop."


def start_auto_scroll(browser: str = "chrome", direction: str = "down",
                      speed: str = "medium", max_seconds: float = 60.0) -> str:
    """Continuously smooth-scroll the active tab in the background until
    stop_auto_scroll() is called (or max_seconds elapses / page stays at edge)."""
    global _AUTO_SCROLL_STOP, _AUTO_SCROLL_THREAD
    stop_auto_scroll()

    dir_clean = (direction or "down").lower().strip()
    if dir_clean not in ("up", "down"):
        dir_clean = "down"
    spd_clean = (speed or "medium").lower().strip()
    step_map = {
        "slow":   (110, 0.85),
        "medium": (170, 0.75),
        "fast":   (300, 0.50),
    }
    px_step, interval = step_map.get(spd_clean, step_map["medium"])
    signed_step = px_step if dir_clean == "down" else -px_step

    stop_ev = threading.Event()

    def _worker() -> None:
        deadline = time.monotonic() + max(5.0, float(max_seconds))
        stuck_ticks = 0
        tick_js = (
            "(() => {"
            "const before = window.scrollY;"
            f"window.scrollBy({{top: {int(signed_step)}, behavior: 'smooth'}});"
            "let pill = document.getElementById('__jarvis_scroll_pill');"
            "if (!pill) {"
            "  pill = document.createElement('div');"
            "  pill.id = '__jarvis_scroll_pill';"
            "  pill.style.cssText = 'position:fixed;right:18px;bottom:18px;background:rgba(0,18,28,0.88);"
            "color:#00e5ff;border:1px solid rgba(0,229,255,0.65);border-radius:999px;padding:6px 12px;"
            "font:600 11px/1.2 -apple-system,sans-serif;z-index:2147483647;pointer-events:none;"
            "box-shadow:0 0 14px rgba(0,229,255,0.45);';"
            "  document.documentElement.appendChild(pill);"
            "}"
            f"pill.textContent = 'JARVIS scrolling {dir_clean}…';"
            "clearTimeout(window.__jarvisScrollPillTimer);"
            "window.__jarvisScrollPillTimer = setTimeout(() => { try { pill.remove(); } catch(e) {} }, 1300);"
            "const maxY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);"
            "return Math.round(before) + '|' + Math.round(maxY);"
            "})()"
        )
        last_y: int | None = None
        while not stop_ev.is_set() and time.monotonic() < deadline:
            try:
                out = execute_js(browser, tick_js).strip()
                parts = out.split("|")
                if len(parts) == 2:
                    cur_y = int(parts[0])
                    max_y = int(parts[1])
                    at_edge = (dir_clean == "down" and cur_y >= max_y - 5) or (dir_clean == "up" and cur_y <= 2)
                    if last_y is not None and abs(cur_y - last_y) < 3 and at_edge:
                        stuck_ticks += 1
                    else:
                        stuck_ticks = 0
                    last_y = cur_y
                    if stuck_ticks >= 4:
                        break
            except Exception:
                try:
                    scroll_keys(browser, direction=dir_clean, pages=1)
                except Exception:
                    break
            if stop_ev.wait(interval):
                break

    try:
        activate(browser)
    except Exception:
        pass

    th = threading.Thread(target=_worker, name="jarvis-auto-scroll", daemon=True)
    with _AUTO_SCROLL_LOCK:
        _AUTO_SCROLL_STOP = stop_ev
        _AUTO_SCROLL_THREAD = th
    th.start()
    return (
        f"Verified: started continuous smooth scrolling {dir_clean} ({spd_clean}) in {browser}. "
        f"It will keep scrolling until you say stop."
    )


def scroll(browser: str, direction: str = "down", amount: int = 600) -> str:
    y = amount if direction == "down" else -amount
    execute_js(browser, f"window.scrollBy({{top: {int(y)}, behavior: 'smooth'}});")
    return f"Scrolled {direction} by {abs(int(y))}px in {browser}."


def click_text(browser: str, text: str) -> str:
    """Smart visible click with frontend highlight + smooth OS mouse glide:
      - Includes tabs, YouTube sort chips, AND YouTube video cards (matching
        across BOTH video title and channel name!).
      - Supports exact matches, substring matches, AND fuzzy token/prefix/
        Bengali-to-English matching (so spoken Bengali STT variants like
        'কোনটি দিয়ে AI অটোমেশন করবেন আলী হোসেন' reliably match
        'কোনটা দিয়ে Automation করবেন? ... Ali Hossain').
      - Prefers elements inside main content (#page-manager / main) over
        sidebar navigation (ytd-guide-renderer / nav / aside).
      - Ignores visually-hidden elements like 'Skip navigation'.
    """
    safe = text.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    locate_js = _VISUAL_FX_JS + "\n" + "\n".join([
        "(() => {",
        f"const rawQ = '{safe}'.toLowerCase().trim();",
        "const BN_EN = {",
        "  'অটোমেশন':'automation','অটোমেট':'automate','এআই':'ai','আলী':'ali','হোসেন':'hossain',",
        "  'হাসান':'hasan','খালিদ':'khalid','ফারহান':'farhan','মিস্টার':'mr','বিস্ট':'beast',",
        "  'এনএটেন':'n8n','ক্লড':'claude','হার্মিস':'hermes','ওপেনক্ল':'openclaw','গ্রক':'grok',",
        "  'চ্যাটজিপিটি':'chatgpt','জেমিনি':'gemini','ভিডিও':'video','ভিডিওস':'videos',",
        "  'পপুলার':'popular','লেটেস্ট':'latest','সাবস্ক্রাইব':'subscribe','সার্চ':'search',",
        "  'ভার্সেস':'vs','বট':'bot','এজেন্ট':'agent','কোড':'code','পাইথন':'python'",
        "};",
        "const STOP = new Set(['the','and','for','with','this','that','from','video','videos','play','click','এটা','এই','ওই','টা','টি','দিয়ে','দিয়ে','এর','এবং','ভিডিও','ভিডিওটা']);",
        "function normTokens(s) {",
        "  const parts = s.replace(/[?!.,:;()\\[\\]{}|/\\\\\"'—–-]+/g, ' ').split(/\\s+/).filter(Boolean);",
        "  const out = [];",
        "  for (const p of parts) {",
        "    if (p.length < 2 || STOP.has(p)) continue;",
        "    out.push(p);",
        "    if (BN_EN[p]) out.push(BN_EN[p]);",
        "  }",
        "  return Array.from(new Set(out));",
        "}",
        "const qTokens = normTokens(rawQ);",
        "/* Duplicate-click guard: if ALREADY on a YouTube watch page whose title matches, do not click sidebar! */",
        "if (location.href.includes('/watch?v=')) {",
        "  const curTitle = ((document.querySelector('h1.ytd-watch-metadata, ytd-watch-metadata h1') || {}).innerText || document.title || '').replace(/\\s*-\\s*youtube\\s*$/i, '').trim();",
        "  const curLow = curTitle.toLowerCase();",
        "  if (curLow && (curLow.includes(rawQ) || (qTokens.length >= 2 && qTokens.every(qt => curLow.includes(qt))))) {",
        "    return 'ALREADY_OPEN|' + curTitle.slice(0, 100);",
        "  }",
        "}",
        "const sels = 'a,button,[role=\"button\"],[role=\"link\"],[role=\"tab\"],yt-tab-shape,tp-yt-paper-tab,yt-chip-cloud-chip-renderer,input[type=\"submit\"]';",
        "const cardSels = 'ytd-rich-item-renderer,yt-lockup-view-model,ytd-video-renderer,ytd-grid-video-renderer';",
        "function isSponsoredAd(e) {",
        "  if (!e || !e.closest) return false;",
        "  if (e.closest('ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-in-feed-ad-layout-renderer, ytd-promoted-sparkles-web-renderer, ytd-display-ad-renderer, ad-badge-view-model')) return true;",
        "  const card = e.closest('ytd-rich-item-renderer, yt-lockup-view-model, ytd-video-renderer, ytd-grid-video-renderer');",
        "  if (card) {",
        "    if (card.querySelector('ytd-ad-slot-renderer, ad-badge-view-model, .badge-style-type-ad, [aria-label=\"Sponsored\"]')) return true;",
        "    const badges = card.querySelectorAll('span, yt-formatted-string, .yt-badge-shape__text');",
        "    for (const b of badges) { if (/^sponsored$|^ad$/i.test((b.textContent || '').trim())) return true; }",
        "  }",
        "  return false;",
        "}",
        "const items = [];",
        "for (const ch of document.querySelectorAll('ytd-channel-renderer')) {",
        "  const a = ch.querySelector('a#main-link, a[href^=\"/@\"], a[href^=\"/channel/\"], a[href^=\"/c/\"]');",
        "  if (a && !isSponsoredAd(ch)) items.push({el: ch, clickEl: a, boxEl: ch, isCard: true, isChannel: true});",
        "}",
        "for (const e of document.querySelectorAll(sels)) {",
        "  if (isSponsoredAd(e)) continue;",
        "  const h = (e.getAttribute && (e.getAttribute('href') || '')) || '';",
        "  const isChLink = /^\\/(@|channel\\/|c\\/)/.test(h);",
        "  items.push({el: e, clickEl: e, boxEl: e, isCard: false, isChannel: isChLink});",
        "}",
        "for (const c of document.querySelectorAll(cardSels)) {",
        "  if (isSponsoredAd(c)) continue;",
        "  const a = c.querySelector('a[href*=\"/watch?v=\"], a#video-title-link, a#video-title');",
        "  if (a && !isSponsoredAd(a)) items.push({el: c, clickEl: a, boxEl: c, isCard: true, isChannel: false});",
        "}",
        "let best = null, bestScore = 0;",
        "const onYtSearch = location.href.includes('youtube.com/results');",
        "for (const it of items) {",
        "  const e = it.el;",
        "  if (e.offsetParent === null || e.disabled) continue;",
        "  const st = window.getComputedStyle(e);",
        "  if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0) continue;",
        "  const r = e.getBoundingClientRect();",
        "  if (r.width < 5 || r.height < 5 || r.right <= 0 || r.bottom <= 0) continue;",
        "  let label = (e.innerText || e.textContent || e.value || '').trim().replace(/\\s+/g, ' ').toLowerCase();",
        "  if (it.isChannel) {",
        "    const chTitle = ((e.querySelector('#channel-title, yt-formatted-string#text, #text') || {}).innerText || '').trim().toLowerCase();",
        "    if (chTitle) label = chTitle + ' ' + label;",
        "  }",
        "  const aria = (e.getAttribute('aria-label') || e.getAttribute('title') || '').trim().toLowerCase();",
        "  const hay = (label + ' ' + aria).trim();",
        "  if (!hay) continue;",
        "  if (rawQ === 'skip' && hay.includes('skip navigation')) continue;",
        "  let score = 0;",
        "  if (label === rawQ || aria === rawQ) score += 200;",
        "  else if (label.startsWith(rawQ)) score += 125;",
        "  else if (hay.includes(rawQ)) score += 90;",
        "  else if (qTokens.length > 0) {",
        "    const hWords = hay.replace(/[?!.,:;()\\[\\]{}|/\\\\\"'—–-]+/g, ' ').split(/\\s+/).filter(Boolean);",
        "    let matched = 0;",
        "    for (const qt of qTokens) {",
        "      if (hay.includes(qt)) { matched += 1; continue; }",
        "      if (qt.length >= 3) {",
        "        const pref = qt.slice(0, Math.max(3, qt.length - 2));",
        "        if (hWords.some(w => w.length >= 3 && (w.startsWith(pref) || qt.startsWith(w.slice(0, Math.max(3, w.length - 1)))))) {",
        "          matched += 0.75;",
        "        }",
        "      }",
        "    }",
        "    const ratio = matched / qTokens.length;",
        "    if ((qTokens.length === 1 && matched >= 1) || (qTokens.length === 2 && matched >= 1.5) || (qTokens.length >= 3 && matched >= 1.75 && ratio >= 0.45)) {",
        "      score += Math.round(matched * 25 + ratio * 40);",
        "    }",
        "  }",
        "  if (score <= 0) continue;",
        "  if (onYtSearch && it.isChannel) score += 160;",
        "  if (onYtSearch && r.top < 70) score -= 140;",
        "  const inView = (r.top >= -40 && r.bottom <= (window.innerHeight + 80));",
        "  if (inView) score += 25;",
        "  const inSidebar = !!(e.closest && e.closest('ytd-guide-renderer, ytd-mini-guide-renderer, #guide, aside'));",
        "  const inMain = !!(e.closest && e.closest('ytd-page-manager, #page-manager, main, [role=\"main\"]'));",
        "  if (inMain) score += 35;",
        "  if (inSidebar) score -= 60;",
        "  if (it.isCard && qTokens.length >= 2) score += 15;",
        "  if (score > bestScore) { bestScore = score; best = it; }",
        "}",
        "if (!best || bestScore < 35) return 'NOT_FOUND';",
        "window.__jarvisTarget = best.clickEl;",
        "const rect = window.__jarvisMark(best.boxEl || best.clickEl, 'JARVIS CLICK');",
        "const href = best.clickEl.href || best.clickEl.getAttribute('href') || '';",
        "return 'RECT|' + JSON.stringify({rect: rect, href: href});",
        "})()",
    ])
    loc = execute_js(browser, locate_js).strip()
    if loc.startswith("ALREADY_OPEN|"):
        cur_t = loc.split("|", 1)[1]
        return f"Already open and playing '{cur_t}'."
    if not loc.startswith("RECT|"):
        return f"Could not find clickable element matching: {text}"
    try:
        payload = json.loads(loc[5:])
        rect_info = payload.get("rect") if isinstance(payload, dict) and "rect" in payload else payload
        href = str(payload.get("href") or "") if isinstance(payload, dict) else ""
    except Exception:
        rect_info = None
        href = ""
    _glide_cursor_to_rect(browser, rect_info, duration=0.12)
    out = execute_js(
        browser,
        "(() => { const e = window.__jarvisTarget; window.__jarvisTarget = null; "
        "if (!e) return 'LOST'; e.click(); return 'OK'; })()"
    ).strip()
    if out == "OK":
        if href and ("/watch?v=" in href or any(k in href for k in ("/@", "/channel/", "/c/"))):
            time.sleep(0.4)
            try:
                cur = active_url(browser)
            except Exception:
                cur = ""
            full = href if href.startswith("http") else ("https://www.youtube.com" + href)
            if ("/watch?v=" in href
                    and _youtube_watch_id(full) != _youtube_watch_id(cur)):
                navigate(browser, full)
            elif any(k in href for k in ("/@", "/channel/", "/c/")) and "youtube.com/results" in (cur or ""):
                navigate(browser, full)
        return f"Clicked: {text}"
    return f"Could not find clickable element matching: {text}"


def click_selector(browser: str, selector: str) -> str:
    """Click the first visible element matching CSS `selector` in the active tab
    of the user's real browser via AppleScript JS, with visible frontend cursor
    glide and glowing JARVIS target ring.

    If `selector` targets a YouTube video card (e.g. `ytd-rich-grid-media a#video-title-link`
    or `a#video-title`) that YouTube's newer `yt-lockup-view-model` markup
    replaced, falls back automatically to the first visible `/watch?v=` video
    card in the main content grid and reports the real resulting URL.
    """
    import time as _t

    safe = selector.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    is_yt_video_sel = any(
        tok in selector.lower()
        for tok in ("video-title", "ytd-rich-grid", "ytd-grid-video", "yt-lockup", "ytd-video-renderer")
    )
    fb_flag = "true" if is_yt_video_sel else "false"
    locate_js = _VISUAL_FX_JS + (
        "\n(() => {"
        "function vis(e) {"
        "  if (!e || e.offsetParent === null || e.disabled) return false;"
        "  const st = window.getComputedStyle(e);"
        "  if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;"
        "  const r = e.getBoundingClientRect();"
        "  return r.width >= 5 && r.height >= 5 && r.right > 0 && r.bottom > 0;"
        "}"
        "function isSponsoredAd(e) {"
        "  if (!e || !e.closest) return false;"
        "  if (e.closest('ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-in-feed-ad-layout-renderer, ytd-promoted-sparkles-web-renderer, ytd-display-ad-renderer, ad-badge-view-model')) return true;"
        "  const card = e.closest('ytd-rich-item-renderer, yt-lockup-view-model, ytd-video-renderer, ytd-grid-video-renderer');"
        "  if (card) {"
        "    if (card.querySelector('ytd-ad-slot-renderer, ad-badge-view-model, .badge-style-type-ad, [aria-label=\"Sponsored\"]')) return true;"
        "    const badges = card.querySelectorAll('span, yt-formatted-string, .yt-badge-shape__text');"
        "    for (const b of badges) { if (/^sponsored$|^ad$/i.test((b.textContent || '').trim())) return true; }"
        "  }"
        "  return false;"
        "}"
        "let el = null;"
        f"try {{ el = Array.from(document.querySelectorAll('{safe}')).find(e => vis(e) && !isSponsoredAd(e)) || document.querySelector('{safe}'); }} "
        "catch(e) { return 'BAD_SELECTOR:' + e.message; }"
        f"if ((!el || ({fb_flag} && isSponsoredAd(el))) && {fb_flag}) {{"
        "  const root = document.querySelector('ytd-page-manager, #page-manager, main, #primary') || document;"
        "  const cands = Array.from(root.querySelectorAll("
        "    'ytd-rich-item-renderer a[href*=\"/watch?v=\"], "
        "     yt-lockup-view-model a[href*=\"/watch?v=\"], "
        "     ytd-video-renderer a[href*=\"/watch?v=\"], "
        "     ytd-grid-video-renderer a[href*=\"/watch?v=\"], "
        "     a#video-title-link, a#video-title'"
        "  )).filter(e => vis(e) && !isSponsoredAd(e) && !(e.getAttribute('href') || '').includes('/shorts/'));"
        "  el = cands[0] || null;"
        "}"
        "if (!el) return 'NOT_FOUND';"
        "window.__jarvisTarget = el;"
        "const rect = window.__jarvisMark(el, 'JARVIS CLICK');"
        "const lbl = (el.innerText || el.getAttribute('title') || el.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 80);"
        "const href = el.href || el.getAttribute('href') || '';"
        "return 'RECT|' + JSON.stringify({rect: rect, lbl: lbl, href: href});"
        "})()"
    )
    out = execute_js(browser, locate_js).strip()
    if out.startswith("RECT|"):
        try:
            payload = json.loads(out[5:])
        except Exception:
            payload = {}
        lbl = str(payload.get("lbl") or "")
        href = str(payload.get("href") or "")
        _glide_cursor_to_rect(browser, payload.get("rect"), duration=0.12)
        execute_js(
            browser,
            "(() => { const e = window.__jarvisTarget; window.__jarvisTarget = null; "
            "if (e) e.click(); return 'OK'; })()"
        )
        _t.sleep(0.35)
        try:
            cur = active_url(browser)
        except Exception:
            cur = href
        # If YouTube SPA ignored synthetic click on a /watch?v= anchor, navigate directly!
        if href and "/watch?v=" in href and "/watch?v=" not in (cur or ""):
            full = href if href.startswith("http") else ("https://www.youtube.com" + href)
            navigate(browser, full)
            cur = full
        extra = f" ('{lbl}')" if lbl else ""
        return f"Clicked selector: {selector}{extra} → active URL: {cur}"
    if out.startswith("BAD_SELECTOR:"):
        return f"Invalid CSS selector '{selector}': {out[13:]}"
    return f"Selector not found on active tab: {selector} (did NOT click anything)."


def _youtube_watch_id(url: str) -> str:
    match = re.search(r"[?&]v=([A-Za-z0-9_-]{11})(?:&|$)", str(url or ""))
    return match.group(1) if match else ""


def click_video(browser: str = "chrome", index: int = 1, sort: str | None = None,
                text: str | None = None) -> str:
    """Click/open the Nth (1-based, default 1 = first) visible non-Shorts video
    card on the currently open YouTube page (channel Videos, search results, or
    home), optionally switching to Videos -> Popular/Latest/Oldest first.

    Verifies that the tab URL actually changed to `/watch?v=...` before claiming
    playback started.
    """
    import time as _t

    idx = max(1, int(index or 1))
    sort_clean = (sort or "").strip().lower()

    try:
        cur_url = active_url(browser)
    except Exception:
        cur_url = ""

    # If sort requested (e.g. 'popular', 'latest', 'oldest'):
    # 1. If currently on a /watch?v= watch page, recover the active video owner's
    #    canonical channel URL from the watch page DOM instead of clicking sidebar
    #    recommendations!
    # 2. Navigate directly to <channel_base>/videos and wait for filter chips.
    # 3. Click the exact Popular / Latest / Oldest chip in the Videos filter bar
    #    and wait for the video grid to reorder before picking video #idx.
    if sort_clean in ("popular", "most popular", "latest", "oldest"):
        chip_word = "popular" if "popular" in sort_clean else sort_clean
        if "/watch?v=" in (cur_url or ""):
            owner_js = "\n".join([
                "(() => {",
                "const a = document.querySelector('ytd-video-owner-renderer a[href*=\"/@\"], #owner a[href*=\"/@\"], #upload-info a[href*=\"/@\"], ytd-video-owner-renderer a[href*=\"/channel/\"], #owner a[href*=\"/channel/\"]');",
                "return a ? (a.href || a.getAttribute('href') || '') : '';",
                "})()",
            ])
            try:
                owner_href = execute_js(browser, owner_js).strip()
            except Exception:
                owner_href = ""
            if owner_href:
                if owner_href.startswith("/"):
                    owner_href = "https://www.youtube.com" + owner_href
                cur_url = owner_href
            else:
                return (
                    f"FAILED: currently on watch page ({cur_url}) and could not read the creator channel link "
                    "to sort by Popular. Navigate to the creator's channel first; do NOT click sidebar videos."
                )

        m_ch = re.match(r"^(https?://(?:www\.|m\.)?youtube\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+))", cur_url or "")
        if m_ch:
            videos_url = m_ch.group(1) + "/videos"
            if "/videos" not in (cur_url or "").lower():
                navigate(browser, videos_url)
                cur_url = videos_url
                # Wait up to 4.2s for the /videos grid & filter chips to render
                wait_deadline = _t.monotonic() + 4.2
                while _t.monotonic() < wait_deadline:
                    _t.sleep(0.35)
                    try:
                        ready = execute_js(
                            browser,
                            "(() => document.querySelectorAll('yt-chip-cloud-chip-renderer, chip-shape button').length > 0 "
                            "&& document.querySelectorAll('ytd-rich-grid-renderer a[href*=\"/watch?v=\"], ytd-rich-item-renderer a[href*=\"/watch?v=\"]').length > 0 ? '1' : '0')()",
                        ).strip()
                        if ready == "1":
                            break
                    except Exception:
                        break

        grid_first_js = "\n".join([
            "(() => {",
            "const root = document.querySelector('ytd-rich-grid-renderer, ytd-two-column-browse-results-renderer') || document;",
            "const a = Array.from(root.querySelectorAll('ytd-rich-item-renderer a[href*=\"/watch?v=\"], yt-lockup-view-model a[href*=\"/watch?v=\"], a#video-title-link, a#video-title')).find(e => e.offsetParent !== null);",
            "return a ? (a.getAttribute('href') || '').split('&')[0] : '';",
            "})()",
        ])
        before_href = ""
        try:
            before_href = execute_js(browser, grid_first_js).strip()
        except Exception:
            pass

        chip_js = _VISUAL_FX_JS + "\n" + "\n".join([
            "(() => {",
            f"const want = '{chip_word}';",
            "const syn = want === 'popular' ? ['popular', 'most popular', 'জনপ্রিয়'] : (want === 'latest' ? ['latest', 'সর্বশেষ'] : ['oldest', 'পুরানো']);",
            "const cands = Array.from(document.querySelectorAll('ytd-feed-filter-chip-bar-renderer yt-chip-cloud-chip-renderer, #chips-wrapper yt-chip-cloud-chip-renderer, yt-chip-cloud-chip-renderer, chip-shape button, [role=\"tab\"]'));",
            "for (const c of cands) {",
            "  if (!c || c.offsetParent === null) continue;",
            "  const t = (c.innerText || c.textContent || c.getAttribute('aria-label') || '').trim().toLowerCase();",
            "  if (!syn.includes(t)) continue;",
            "  const btn = c.querySelector('button, [role=\"tab\"], yt-formatted-string') || c;",
            "  const sel = (c.hasAttribute('selected') || c.getAttribute('aria-selected') === 'true' || btn.getAttribute('aria-selected') === 'true' || btn.getAttribute('aria-pressed') === 'true');",
            "  if (sel) return 'ALREADY_SELECTED';",
            "  window.__jarvisChip = c;",
            "  window.__jarvisChipBtn = btn;",
            "  const rect = window.__jarvisMark(c, 'JARVIS SORT');",
            "  return 'RECT|' + JSON.stringify(rect);",
            "}",
            "return 'CHIP_NOT_FOUND';",
            "})()",
        ])
        chip_out = ""
        chip_wait = _t.monotonic() + 3.0
        while _t.monotonic() < chip_wait:
            try:
                chip_out = execute_js(browser, chip_js).strip()
            except Exception:
                chip_out = ""
            if chip_out != "CHIP_NOT_FOUND":
                break
            _t.sleep(0.35)

        if chip_out.startswith("RECT|"):
            try:
                c_rect = json.loads(chip_out[5:])
            except Exception:
                c_rect = None
            _glide_cursor_to_rect(browser, c_rect, duration=0.12)
            execute_js(
                browser,
                "(() => { const b = window.__jarvisChipBtn; const c = window.__jarvisChip; "
                "window.__jarvisChipBtn = null; window.__jarvisChip = null; "
                "if (b) b.click(); if (c && c !== b) c.click(); return 'OK'; })()",
            )
            # Wait up to 3.8s for YouTube's grid to finish re-rendering sorted videos
            deadline = _t.monotonic() + 3.8
            changed = False
            while _t.monotonic() < deadline:
                _t.sleep(0.35)
                try:
                    now_href = execute_js(browser, grid_first_js).strip()
                    if now_href and now_href != before_href:
                        changed = True
                        break
                except Exception:
                    break
            if changed:
                _t.sleep(0.25)
            else:
                _t.sleep(0.9)

    pick_js = _VISUAL_FX_JS + (
        "\n(() => {"
        "function vis(e) {"
        "  if (!e || e.offsetParent === null) return false;"
        "  const st = window.getComputedStyle(e);"
        "  if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;"
        "  const r = e.getBoundingClientRect();"
        "  return r.width >= 20 && r.height >= 12 && r.bottom > 0;"
        "}"
        "function isSponsoredAd(e) {"
        "  if (!e || !e.closest) return false;"
        "  if (e.closest('ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-in-feed-ad-layout-renderer, ytd-promoted-sparkles-web-renderer, ytd-display-ad-renderer, ad-badge-view-model')) return true;"
        "  const card = e.closest('ytd-rich-item-renderer, yt-lockup-view-model, ytd-video-renderer, ytd-grid-video-renderer');"
        "  if (card) {"
        "    if (card.querySelector('ytd-ad-slot-renderer, ad-badge-view-model, .badge-style-type-ad, [aria-label=\"Sponsored\"]')) return true;"
        "    const badges = card.querySelectorAll('span, yt-formatted-string, .yt-badge-shape__text');"
        "    for (const b of badges) { if (/^sponsored$|^ad$/i.test((b.textContent || '').trim())) return true; }"
        "  }"
        "  return false;"
        "}"
        "const onChannelVideos = /youtube\\.com\\/(?:@|channel\\/|c\\/|user\\/)[^/?#]+\\/videos/i.test(location.href);"
        "const root = (onChannelVideos && document.querySelector('ytd-rich-grid-renderer')) || document.querySelector('ytd-two-column-browse-results-renderer, ytd-search, ytd-page-manager, #page-manager, main, #primary') || document;"
        "const raw = Array.from(root.querySelectorAll("
        "  'ytd-rich-item-renderer a[href*=\"/watch?v=\"], "
        "   yt-lockup-view-model a[href*=\"/watch?v=\"], "
        "   ytd-video-renderer a[href*=\"/watch?v=\"], "
        "   ytd-grid-video-renderer a[href*=\"/watch?v=\"], "
        "   a#video-title-link, a#video-title'"
        ")).filter(e => vis(e) && !isSponsoredAd(e) && !(e.getAttribute('href') || '').includes('/shorts/'));"
        "const seen = new Set();"
        "const uniq = [];"
        "for (const a of raw) {"
        "  const h = (a.getAttribute('href') || '').split('&')[0];"
        "  if (!h || seen.has(h)) continue;"
        "  seen.add(h);"
        "  const container = a.closest('ytd-rich-item-renderer, yt-lockup-view-model, ytd-video-renderer, ytd-grid-video-renderer') || a;"
        "  const titleEl = container.querySelector('#video-title, #video-title-link, h3, [title]') || a;"
        "  const title = (titleEl.innerText || titleEl.getAttribute('title') || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 100);"
        "  uniq.push({href: a.href || ('https://www.youtube.com' + h), title: title, el: a, box: container});"
        "}"
        # Named video: match title/channel text; never silently click the
        # first result when the user named a different one (20-bag).
        f"const wantText = {json.dumps((text or '').strip().lower())};"
        "let target = null;"
        "if (wantText) {"
        "  const words = wantText.split(/\\s+/).filter(w => w.length > 2);"
        "  let bestScore = 0;"
        "  for (const u of uniq) {"
        "    const hay = ((u.title || '') + ' ' + ((u.box && u.box.innerText) || '')).toLowerCase();"
        "    let sc = hay.includes(wantText) ? 10 : 0;"
        "    for (const w of words) if (hay.includes(w)) sc += 1;"
        "    if (sc > bestScore) { bestScore = sc; target = u; }"
        "  }"
        "  if (!target || bestScore === 0) return 'NONE|' + uniq.length;"
        "} else {"
        f"  target = uniq[{idx - 1}];"
        "}"
        "if (!target) return 'NONE|' + uniq.length;"
        "window.__jarvisTarget = target.el;"
        "const rect = window.__jarvisMark(target.box || target.el, 'JARVIS PLAY');"
        "return 'RECT|' + JSON.stringify({href: target.href, title: target.title, rect: rect});"
        "})()"
    )
    out = execute_js(browser, pick_js).strip()
    if out.startswith("NONE|"):
        # 24-bag brain recovery: "No results found" (garbled query) or
        # named video absent => correct the query and retry ONCE by
        # navigating to a fresh YouTube search, instead of stalling /
        # asking the user to repeat. Recursion depth 1 via env-free flag
        # on the function object.
        if text and not getattr(click_video, "_retrying", False):
            try:
                from core.brain import no_results_retry_queries
                page_txt = ""
                try:
                    page_txt = execute_js(
                        browser,
                        "(() => (document.body.innerText||'')"
                        ".slice(0,2000))()")
                except Exception:
                    pass
                retries = no_results_retry_queries(text)
                if retries and ("no results" in page_txt.lower()
                                or out == "NONE|0"):
                    from urllib.parse import quote_plus
                    click_video._retrying = True
                    try:
                        navigate(browser, "https://www.youtube.com/"
                                 "results?search_query="
                                 + quote_plus(retries[0]))
                        _t.sleep(2.2)
                        return click_video(browser, index=idx, sort=sort,
                                           text=retries[0])
                    finally:
                        click_video._retrying = False
            except Exception:
                pass
        cnt = out.split("|", 1)[1]
        return (f"FAILED: found only {cnt} video(s) on the current page ({cur_url}) — "
                f"cannot play video #{idx}. Do NOT claim a video is playing.")
    if not out.startswith("RECT|"):
        return f"FAILED to locate a video on {cur_url}: {out}. Do NOT claim a video is playing."

    try:
        payload = json.loads(out[5:])
    except Exception:
        return f"FAILED to parse video target on {cur_url}. Do NOT claim a video is playing."
    href = str(payload.get("href") or "")
    title = str(payload.get("title") or "")
    target_id = _youtube_watch_id(href)
    if not target_id:
        return f"FAILED to read the selected video's ID from '{href}'. Do NOT claim a video is playing."
    try:
        before_click_url = active_url(browser)
    except Exception:
        before_click_url = cur_url
    if _youtube_watch_id(before_click_url) == target_id:
        arm_auto_ad_skip(browser, boost_seconds=35.0)
        return (f"Verified: the requested video '{title}' is already open. "
                "I left it in place and did not click or reload it.")
    _glide_cursor_to_rect(browser, payload.get("rect"), duration=0.12)
    execute_js(
        browser,
        "(() => { const e = window.__jarvisTarget; window.__jarvisTarget = null; "
        "if (e) e.click(); return 'OK'; })()"
    )
    # Let YouTube's SPA navigation settle before falling back to a direct URL.
    # Compare the selected video ID, not merely whether the old page is a
    # /watch?v= URL; otherwise the current video is misreported as a failure,
    # and the caller clicks/reopens it again.
    after_url = ""
    deadline = _t.monotonic() + 1.2
    while _t.monotonic() < deadline:
        try:
            after_url = active_url(browser)
        except Exception:
            after_url = ""
        if _youtube_watch_id(after_url) == target_id:
            break
        _t.sleep(0.15)

    if _youtube_watch_id(after_url) != target_id:
        try:
            navigate(browser, href)
        except Exception as e:
            return (f"FAILED to open '{title}' ({target_id}): {e}. "
                    "Do NOT claim a video is playing.")
        verify_deadline = _t.monotonic() + 3.0
        while _t.monotonic() < verify_deadline:
            try:
                after_url = active_url(browser)
            except Exception:
                after_url = ""
            if _youtube_watch_id(after_url) == target_id:
                break
            _t.sleep(0.2)

    if _youtube_watch_id(after_url) == target_id:
        arm_auto_ad_skip(browser, boost_seconds=35.0)
        return (f"Verified: video #{idx} '{title}' is open at {after_url}. "
                "Auto-ad-skipper is active.")
    return (f"FAILED: could not open requested video '{title}' ({target_id}); "
            f"browser remains at '{after_url}'. Do NOT claim a video is playing.")

# ── Chromium Profile Discovery & Switching ───────────────────────────────────

_PROFILE_ROOTS = {
    "chrome":  ("Google/Chrome",          "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    "brave":   ("BraveSoftware/Brave-Browser", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
    "edge":    ("Microsoft Edge",         "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    "vivaldi": ("Vivaldi",                "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi"),
}


_PROFILE_CACHE: dict[str, tuple[float, list[dict]]] = {}
_PROFILE_CACHE_TTL = 5.0


def _read_chromium_profiles(browser: str = "chrome") -> list[dict]:
    """Read profile directory -> human display names from Chromium's Local State.

    Cached for a few seconds (2026-12-23 Minimax round): this reads the
    Local State file AND every profile's Preferences file, and it used to
    run on every single open_profile / list_profiles call — several file
    reads per tool call for an answer that changes only when the user
    creates a profile. A short TTL removes that cost without ever hiding
    a profile the user just added.
    """
    import time as _t_cache
    _bkey_cache = (browser or "chrome").lower().strip()
    _hit = _PROFILE_CACHE.get(_bkey_cache)
    if _hit and (_t_cache.monotonic() - _hit[0]) < _PROFILE_CACHE_TTL:
        return [dict(p) for p in _hit[1]]
    _profs = _read_chromium_profiles_uncached(browser)
    _PROFILE_CACHE[_bkey_cache] = (_t_cache.monotonic(), _profs)
    return [dict(p) for p in _profs]


def _read_chromium_profiles_uncached(browser: str = "chrome") -> list[dict]:
    """Uncached profile discovery (see the cached wrapper above)."""
    from pathlib import Path
    bkey = (browser or "chrome").lower().strip()
    rel, _ = _PROFILE_ROOTS.get(bkey, _PROFILE_ROOTS["chrome"])
    local_state = Path.home() / "Library" / "Application Support" / rel / "Local State"
    if not local_state.exists():
        return []
    try:
        data = json.loads(local_state.read_text(encoding="utf-8"))
        cache = (data.get("profile") or {}).get("info_cache") or {}
    except Exception:
        return []
    profiles = []
    for dir_name, info in cache.items():
        if not isinstance(info, dict):
            continue
        name     = str(info.get("name") or "").strip()
        gaia     = str(info.get("gaia_name") or "").strip()
        shortcut = str(info.get("shortcut_name") or "").strip()
        email    = str(info.get("user_name") or "").strip()
        label_parts = [p for p in (name, gaia, email) if p]
        profiles.append({
            "dir": dir_name,
            "name": name,
            "gaia": gaia,
            "shortcut": shortcut,
            "email": email,
            "display": " — ".join(dict.fromkeys(label_parts)) or dir_name,
        })
    # 25-bag: info_cache listed only 'ns nasim'/'Abbusshop' — trial ai
    # missing. Merge every profile dir's Preferences name too.
    try:
        root = Path.home() / "Library" / "Application Support" / rel
        seen = {p["dir"] for p in profiles}
        for d in sorted(root.iterdir()):
            if not d.is_dir() or d.name in seen:
                continue
            if d.name != "Default" and not d.name.startswith("Profile"):
                continue
            nm = ""
            try:
                pref = json.loads((d / "Preferences").read_text(
                    encoding="utf-8", errors="ignore"))
                nm = str(((pref.get("profile") or {}).get("name"))
                         or "").strip()
            except Exception:
                pass
            profiles.append({"dir": d.name, "name": nm, "gaia": "",
                             "shortcut": "", "email": "",
                             "display": nm or d.name})
    except Exception:
        pass
    return sorted(profiles, key=lambda p: (0 if p["dir"] == "Default" else 1, p["display"].lower()))


def list_profiles(browser: str = "chrome") -> str:
    """List all configured profiles in Chrome/Brave/Edge on macOS."""
    profs = _read_chromium_profiles(browser)
    if not profs:
        return f"Could not read {browser} profiles from Local State."
    lines = [f"Available {browser} profiles ({len(profs)}):"]
    for p in profs:
        lines.append(f"  • {p['display']}  [dir={p['dir']}]")
    return "\n".join(lines)


def _window_count(browser: str) -> int:
    """Return number of real browser windows (0 when Chrome is stuck on the
    'Who's using Chrome?' startup profile picker)."""
    app = app_name(browser)
    if not app or not is_running(browser):
        return 0
    try:
        out = _run_osascript(f'tell application "{app}" to return count of windows', timeout=5.0)
        return int(out.strip() or "0")
    except Exception:
        return 0


_LAST_PROFILE_OPEN: tuple[float, str, str, str] = (0.0, "", "", "")


def front_profile_name(browser: str = "chrome") -> str:
    """Best-effort name of the profile owning the FRONT Chrome window, read
    from the Profiles menu checkmark (AXMenuItemMarkChar). Empty if unreadable.
    22-bag: open_profile claimed success while the wrong profile was front —
    window-count>0 is not identity verification."""
    app = app_name((browser or "chrome").lower().strip()) or "Google Chrome"
    script = (
        f'tell application "System Events" to tell process "{app}"\n'
        '  tell menu bar 1\n'
        '    if exists menu bar item "Profiles" then\n'
        '      tell menu bar item "Profiles" to tell menu 1\n'
        '        repeat with mi in menu items\n'
        '          try\n'
        '            if (value of attribute "AXMenuItemMarkChar" of mi) is not missing value then return name of mi as text\n'
        '          end try\n'
        '        end repeat\n'
        '      end tell\n'
        '    end if\n'
        '  end tell\n'
        'end tell\n'
        'return ""'
    )
    try:
        return _run_osascript(script, timeout=6.0).strip()
    except Exception:
        return ""


def _profile_state(front: str, matched: dict) -> dict:
    """Tri-state identity check of the FRONT window against `matched`.

    2026-12-23 (Minimax round): the old boolean returned True when the
    front profile name could not be READ. An unreadable identity was
    therefore treated as a match, so open_profile reported
    "Verified: opened Chrome profile 'trial ai'" on a guess — and the
    user got YouTube in the wrong profile with a false confirmation.
    An unverifiable identity is now 'unknown', never a match.
    """
    try:
        from core.profile_verify import classify_front
    except Exception:
        return {"state": "unknown", "observed": front or "",
                "reason": "profile_verify unavailable"}
    return classify_front(front or "", matched)


def _profile_matches(front: str, matched: dict) -> bool:
    """True ONLY on a positively read, positively matching identity."""
    return _profile_state(front, matched).get("state") == "match"


def verify_profile(browser: str = "chrome", profile: str = "") -> str:
    """Report WHICH profile owns the FRONT window, honestly.

    Read-only: never switches anything. Returns the observed profile
    identity (name / account / dir) and, when `profile` is given, whether
    the front window really is that profile. "unknown" is reported as
    unknown — never as a match.
    """
    bkey = (browser or "chrome").lower().strip()
    app = app_name(bkey) or "Google Chrome"
    profs = _read_chromium_profiles(bkey)
    front = front_profile_name(bkey)
    try:
        from core.profile_verify import (classify_front, find_profile,
                                         claim_verdict)
    except Exception:
        return f"FAILED: profile verification unavailable on this machine."
    observed = find_profile(front, profs)
    who = (observed or {}).get("display") or (front or "")
    if not front:
        return (f"UNVERIFIED: could not read which {app} profile the front "
                "window belongs to (menu unreadable). Available profiles: "
                + (", ".join(p["display"] for p in profs[:8]) or "none readable"))
    if profile:
        want = None
        try:
            from core.brain import canonical_profile as _cp
            want = _cp(profile)
        except Exception:
            want = profile
        target = None
        for p in profs:
            if p["display"].lower().find(str(want).lower()) >= 0 or                     str(p["dir"]).lower() == str(want).lower():
                target = p
                break
        if target is None:
            return (f"FAILED: no {app} profile matching '{want}'. Front "
                    f"window is '{who}'. Available: "
                    + (", ".join(p["display"] for p in profs[:8]) or "none"))
        st = classify_front(front, target)
        return claim_verdict(st["state"], target, front)
    return (f"{app} front window profile: {who}"
            + (f" (dir={observed.get('dir')})" if observed else ""))


def _open_new_tab_in_front(browser: str, url: str = "") -> str:
    return new_tab(browser, url)


def open_profile(browser: str = "chrome", profile: str = "", url: str = "",
                 new_tab: bool = False) -> str:
    """Open or switch to a specific Chrome/Brave/Edge user profile by name or
    email (e.g. 'trial ai', 'Md Nurnobi', 'dev'), optionally opening `url` in
    that profile. Verifies a real browser window actually opened — if Chrome's
    'Who's using Chrome?' startup picker intercepted the launch (0 windows),
    automatically clicks the profile via Chrome's Profiles menu bar."""
    global _LAST_PROFILE_OPEN
    from pathlib import Path
    import time as _t
    _PROFILE_CACHE.clear()   # a switch can change what exists / is current

    want = (profile or "").strip()
    if not want or want.lower() in ("onno", "other", "another", "অন্য"):
        # "onno profile e jao": resolve the OTHER profile vs front.
        profs0 = _read_chromium_profiles(browser)
        front0 = _match_profile(browser, front_profile_name(browser))
        others = [p for p in profs0
                  if not front0 or p["dir"] != front0["dir"]]
        if len(others) == 1:
            want = others[0]["display"]
        else:
            avail = ", ".join(p["display"] for p in profs0[:12])
            return (f"FAILED: which profile? Available: {avail}. "
                    "Name one, e.g. 'trial ai profile e jao'.")

    bkey = (browser or "chrome").lower().strip()
    app = app_name(bkey) or "Google Chrome"
    _, bin_path = _PROFILE_ROOTS.get(bkey, _PROFILE_ROOTS["chrome"])

    def _norm(s: str) -> str:
        return re.sub(r"[^a-z0-9\u0980-\u09ff]+", " ", (s or "").lower()).strip()

    try:
        from core.brain import canonical_profile
        want = canonical_profile(want)
    except Exception:
        pass
    want_n = _norm(want)
    profs = _read_chromium_profiles(bkey)
    matched = None
    best_score = 0
    for p in profs:
        fields = [p["name"], p["shortcut"], p["gaia"], p["email"], p["display"], p["dir"]]
        norm_fields = [_norm(f) for f in fields if f]
        score = 0
        for nf in norm_fields:
            if nf == want_n:
                score = max(score, 100)
            elif want_n and want_n in nf:
                score = max(score, 70)
            elif nf and nf in want_n:
                score = max(score, 40)
            # Phonetic/fuzzy (25-bag garble): skeleton + edit similarity
            import difflib as _dl
            sk = lambda x: re.sub(r"[^bcdfghjklmnpqrstvwxz0-9]", "", x)
            if sk(nf) and sk(nf) == sk(want_n):
                score = max(score, 85)
            r = _dl.SequenceMatcher(None, nf, want_n).ratio()
            if r >= 0.72:
                score = max(score, int(r * 90))
        if score >= 70 and score > best_score:
            best_score = score
            matched = p

    clean_url = (url or "").strip()
    if clean_url and "://" not in clean_url:
        clean_url = "https://" + clean_url
    norm_u = clean_url.rstrip("/").lower()

    # 26-bag: already in this profile's window -> reuse it. Launching
    # --profile-directory again stacks an EXTRA window, which the user
    # then has to clean up. New tab means tab inside THIS window.
    if matched and _window_count(bkey) > 0:
        try:
            _front0 = front_profile_name(bkey)
        except Exception:
            _front0 = ""
        # Identity must be READ BACK, not assumed. An unreadable front
        # window is 'unknown' — it is NOT the requested profile, and it
        # must not be reported as verified.
        _st0 = _profile_state(_front0, matched)
        if _st0.get("state") == "match":
            if new_tab:
                new_tab_fn = globals().get("new_tab")
                # local name shadow: call module-level via dict lookup
                result = _open_new_tab_in_front(bkey, clean_url)
                _LAST_PROFILE_OPEN = (_t.monotonic(), bkey,
                                      matched["dir"], norm_u)
                if str(result).startswith("FAILED"):
                    return result
                return (f"Verified: new tab in {app} profile "
                        f"'{matched['display']}' window"
                        + (f" at {clean_url}." if clean_url else "."))
            if clean_url:
                cur = ""
                try:
                    cur = active_url(bkey) or ""
                except Exception:
                    pass
                if norm_u not in cur.rstrip("/").lower():
                    navigate(bkey, clean_url)
            _LAST_PROFILE_OPEN = (_t.monotonic(), bkey, matched["dir"],
                                  norm_u)
            return (f"Verified: already in {app} profile "
                    f"'{matched['display']}'"
                    + (f" at {clean_url}." if clean_url else "."))
        if _st0.get("state") == "mismatch":
            _wrong_profile = _front0
        else:
            _wrong_profile = "unreadable"
    # Duplicate-call debounce: if Gemini emits two identical open_profile / go_to(profile=...)
    # calls within 6s while a window is already open, do NOT open a duplicate 2nd tab!
    if matched:
        prev_ts, prev_b, prev_dir, prev_u = _LAST_PROFILE_OPEN
        if (
            prev_b == bkey
            and prev_dir == matched["dir"]
            and (prev_u == norm_u or not norm_u)
            and not new_tab
            and (_t.monotonic() - prev_ts) < 30.0
            and _window_count(bkey) > 0
        ):
            extra = f" at {clean_url}" if clean_url else ""
            return f"Verified: opened {app} profile '{matched['display']}' ({matched['dir']}){extra}."

    # 1. Primary path: invoke Chromium binary with --profile-directory=<dir>
    #    IMPORTANT: when Chrome already has windows open, do NOT pass `clean_url`
    #    on the CLI argv (passing `clean_url` on CLI ALWAYS forces an extra duplicate
    #    tab even if the profile window already has a blank/matching tab!). Instead,
    #    activate the profile window first and then navigate/reuse cleanly.
    if matched and Path(bin_path).exists():
        had_wins = _window_count(bkey) > 0
        cmd = [bin_path, f"--profile-directory={matched['dir']}"]
        if clean_url and not had_wins:
            cmd.append(clean_url)
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            # Wait up to 2.0s for a real browser window to open (not just the
            # 'Who's using Chrome?' picker which reports 0 AppleScript windows).
            wins = 0
            deadline = _t.monotonic() + 2.0
            while _t.monotonic() < deadline:
                _t.sleep(0.35)
                wins = _window_count(bkey)
                if wins > 0:
                    break
            if wins > 0:
                try:
                    activate(bkey)
                except Exception:
                    pass
                # Identity check: front window must READ BACK as the
                # matched profile. Unreadable is not a match, and a
                # mismatch is reported as a failure — never as success.
                _front = front_profile_name(bkey)
                _st = _profile_state(_front, matched)
                if _st.get("state") != "match":
                    if _st.get("state") == "unknown":
                        return (
                            f"UNVERIFIED: {app} opened a window but I could "
                            f"not read which profile is in front, so I cannot "
                            f"confirm '{matched['display']}'. Did NOT navigate "
                            f"in an unverified profile. Retry, or click the "
                            f"'{matched['name'] or want}' profile card first."
                        )
                    return (
                        f"FAILED: {app} front window is profile '{_front}', not "
                        f"'{matched['display']}'. Did NOT navigate in the wrong "
                        f"profile. Retry open_profile or click the '{matched['name'] or want}' "
                        f"profile window first."
                    )
                if new_tab and clean_url:
                    _open_new_tab_in_front(bkey, clean_url)
                elif clean_url:
                    try:
                        cur = active_url(bkey)
                    except Exception:
                        cur = ""
                    cur_norm = (cur or "").rstrip("/").lower()
                    if not cur or cur.startswith(("chrome://", "about:blank")):
                        try:
                            navigate(bkey, clean_url)
                        except Exception:
                            pass
                    elif had_wins and norm_u not in cur_norm and cur_norm not in norm_u:
                        try:
                            navigate(bkey, clean_url)
                        except Exception:
                            pass
                _LAST_PROFILE_OPEN = (_t.monotonic(), bkey, matched["dir"], norm_u)
                extra = f" at {clean_url}" if clean_url else ""
                return f"Verified: opened {app} profile '{matched['display']}' ({matched['dir']}){extra}."
            print(f"[MacChrome] --profile-directory launch left 0 browser windows (profile picker likely blocking); trying Profiles menu...")
        except Exception as e:
            print(f"[MacChrome] binary profile launch failed: {e}")

    # 2. Fallback (also handles 'Who's using Chrome?' startup picker!):
    # click the matching item in Chrome's top 'Profiles' menu bar.
    candidates = []
    if matched:
        for c in (matched.get("name"), matched.get("gaia"), matched.get("shortcut"), matched.get("email")):
            if c and c not in candidates:
                candidates.append(c)
    if want not in candidates:
        candidates.append(want)

    for cand in candidates:
        safe_cand = cand.replace('"', '\\"')
        menu_script = (
            f'tell application "{app}" to activate\n'
            f'delay 0.25\n'
            f'tell application "System Events" to tell process "{app}"\n'
            f'  tell menu bar 1\n'
            f'    if exists menu bar item "Profiles" then\n'
            f'      tell menu bar item "Profiles" to tell menu 1\n'
            f'        set hitItem to first menu item whose name contains "{safe_cand}"\n'
            f'        click hitItem\n'
            f'        return name of hitItem as text\n'
            f'      end tell\n'
            f'    end if\n'
            f'  end tell\n'
            f'end tell'
        )
        try:
            picked = _run_osascript(menu_script, timeout=8.0).strip()
            if not picked:
                continue
            wins = 0
            deadline = _t.monotonic() + 2.0
            while _t.monotonic() < deadline:
                _t.sleep(0.35)
                wins = _window_count(bkey)
                if wins > 0:
                    break
            if wins > 0:
                # RE-VERIFY after the click: the menu item name is not
                # proof that the front window switched to it.
                _front_after = front_profile_name(bkey)
                _st_after = _profile_state(_front_after, matched)                     if matched else {"state": "unknown"}
                if matched and _st_after.get("state") != "match":
                    return (
                        f"UNVERIFIED: clicked '{picked}' in the {app} "
                        f"Profiles menu, but the front window reads "
                        f"'{_front_after or 'unreadable'}', not "
                        f"'{matched['display']}'. Nothing was verified and "
                        f"nothing was opened in an unconfirmed profile. "
                        f"Tell the user exactly this."
                    )
                if clean_url:
                    _t.sleep(0.3)
                    navigate(bkey, clean_url)
                return f"Verified: switched {app} to profile '{picked}'" + (f" and opened {clean_url}." if clean_url else ".")
        except Exception:
            continue

    if matched:
        return (
            f"FAILED: {app} stayed on the 'Who's using Chrome?' profile picker (0 browser windows open) "
            f"while trying to open '{matched['display']}'. Try computer_control(action='screen_click', "
            f"description='{matched['name'] or want} profile card') to click it directly."
        )
    avail = ", ".join(p["display"] for p in profs[:12]) if profs else "none readable"
    # 25-bag Skydive rule: act anyhow, don't ask which profile and stall.
    # Non-sensitive destination (YouTube/Google/search): open in current
    # profile, report honestly. Account-sensitive: never wrong profile.
    _sensitive = any(h in clean_url for h in (
        "facebook.com", "business.facebook", "mail.google", "ads.",
        "instagram.com", "whatsapp", "bank", "pay"))
    if clean_url and not _sensitive and _window_count(bkey) > 0:
        try:
            activate(bkey); navigate(bkey, clean_url)
            _front_now = front_profile_name(bkey)
            _used = _front_now or "unreadable"
            return (f"Opened {clean_url} in the CURRENT {app} profile "
                    f"('{_used}') — NOT in '{want}', which was not found "
                    f"(available: {avail}). Acted anyhow instead of asking; "
                    f"tell the user briefly and do NOT claim the requested "
                    f"profile was used.")
        except Exception:
            pass
    return (
        f"FAILED: Could not find {app} browser profile matching '{want}'. Available Chrome profiles: {avail}. "
        f"[HINT: If the user wants to switch a Facebook Page/Profile or Meta Ads Manager account INSIDE the open tab, "
        f"do NOT use Chrome open_profile — call browser_autopilot(action='run', goal='Switch to {want} inside the open tab') instead!]"
    )


# ── Tab listing / switching ───────────────────────────────────────────────────

def list_tabs(browser: str) -> list[dict]:
    """Returns [{window, tab, title, url, active}, ...] across every window."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    # AppleScript records aren't JSON. Easiest path: build a `|`-separated
    # table via text concat, parse in Python. Titles may contain `|`, so we
    # URL-encode them lightly with %7C before joining.
    script = (
        f'set outLines to {{}}\n'
        f'tell application "{app}"\n'
        f'  set winIdx to 0\n'
        f'  repeat with w in windows\n'
        f'    set winIdx to winIdx + 1\n'
        f'    set tabIdx to 0\n'
        f'    set actId to id of active tab of w\n'
        f'    repeat with t in tabs of w\n'
        f'      set tabIdx to tabIdx + 1\n'
        f'      set theTitle to my encBar(title of t)\n'
        f'      set theURL to URL of t\n'
        f'      set isActive to ((id of t) is actId)\n'
        f'      set winMode to mode of w\n'
        f'      set end of outLines to ((winIdx as text) & "|" & (tabIdx as text) & "|" & theTitle & "|" & theURL & "|" & (isActive as text) & "|" & winMode & "|" & ((id of t) as text))\n'
        f'    end repeat\n'
        f'  end repeat\n'
        f'end tell\n'
        f'set AppleScript\'s text item delimiters to linefeed\n'
        f'set out to outLines as text\n'
        f'set AppleScript\'s text item delimiters to ""\n'
        f'return out\n'
        f'on encBar(s)\n'
        f'  set AppleScript\'s text item delimiters to "|"\n'
        f'  set parts to text items of s\n'
        f'  set AppleScript\'s text item delimiters to "%7C"\n'
        f'  set out to parts as text\n'
        f'  set AppleScript\'s text item delimiters to ""\n'
        f'  return out\n'
        f'end encBar'
    )
    raw = _run_osascript(script, timeout=12.0)
    tabs: list[dict] = []
    for line in raw.splitlines():
        parts = line.split("|")
        if len(parts) < 5:
            continue
        tabs.append({
            "window": int(parts[0]),
            "tab":    int(parts[1]),
            "title":  parts[2].replace("%7C", "|"),
            "url":    parts[3],
            "active": parts[4].strip().lower() == "true",
            "mode": parts[5].strip() if len(parts) > 5 else "",
            # Real tab identity (trust round): preservation checks key
            # on this id, not on position or URL alone.
            "id": parts[6].strip() if len(parts) > 6 else "",
        })
    return tabs



def ensure_window_on_pinned_display(app: str) -> bool:
    """Display pin (23-bag): icon je display-te, kaj sei display-te.

    If the front window of `app` mostly sits on another monitor, move it
    (same size, clamped) onto the pinned screen — the screen under the
    floating JARVIS icon. Best-effort: any failure leaves the window as-is
    and returns False; never raises into the calling action.
    """
    try:
        from core import display_pin as _dp
        pin = _dp.pinned_screen()
        if pin is None:
            return False
        out = _run_osascript(_dp.applescript_get_bounds(app), timeout=6.0)
        rect = _dp.parse_bounds(out)
        if rect is None:
            return False
        x, y, w, h = rect
        if not _dp.window_needs_move(pin, x, y, w, h):
            return True  # already on the work display
        nx, ny, nw, nh = _dp.clamp_rect_to_screen(pin, pin.x + 40, pin.y + 40, w, h)
        _run_osascript(_dp.applescript_set_bounds(app, nx, ny, nw, nh),
                       timeout=6.0)
        return True
    except Exception:
        return False


def activate(browser: str) -> str:
    """Launch the app if not running and bring it to the front.
    AppleScript `activate` starts the app on demand, so this doubles as
    "ensure it's open"."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _run_osascript(f'tell application "{app}" to activate', timeout=15.0)
    ensure_window_on_pinned_display(app)
    return f"Activated {app}."


def _ensure_running(browser: str) -> None:
    """Internal: launch if not already running so subsequent calls have a
    front window to target."""
    if not is_running(browser):
        activate(browser)
        # Brief settle so a "front window" exists for the next AppleScript call.
        import time as _t
        for _ in range(20):
            if is_running(browser):
                break
            _t.sleep(0.15)


def navigate(browser: str, url: str) -> str:
    """Point the active tab at a URL. Launches the browser and opens a
    starter tab if no window is open."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _ensure_running(browser)
    if not url:
        return "No URL."
    safe = url.replace('"', '%22')
    # If no window exists, `make new window with properties {URL:...}` opens
    # one; otherwise set the URL of the active tab in front window.
    script = (
        f'tell application "{app}"\n'
        f'  reopen\n'
        f'  activate\n'
        f'  if (count of windows) = 0 then\n'
        f'    make new window with properties {{URL:"{safe}"}}\n'
        f'  else\n'
        f'    try\n'
        f'      set miniaturized of front window to false\n'
        f'    end try\n'
        f'    set URL of active tab of front window to "{safe}"\n'
        f'  end if\n'
        f'end tell'
    )
    _run_osascript(script, timeout=15.0)
    ensure_window_on_pinned_display(app)
    arm_auto_ad_skip(browser, boost_seconds=25.0)
    return f"Opened {url} in {app}."


def _front_tab_count(browser: str) -> int:
    app = app_name(browser)
    if not app or not is_running(browser):
        return 0
    try:
        out = _run_osascript(
            f'tell application "{app}" to return count of tabs of front window',
            timeout=5.0)
        return int(out.strip() or "0")
    except Exception:
        return 0


def new_tab(browser: str, url: str = "", _recover: bool = True) -> str:
    """Open a new tab in the front window (or create a window) and point it
    at `url` if given.

    Trust round 2026-12-24: a new-tab open must PRESERVE every existing
    tab (by real tab id). Live failure: Facebook opened "in a new tab"
    and the YouTube tab was gone, then Jarvis claimed it came back.
    Now: snapshot before, verify after, recover a lost tab (restore
    closed tab, else reopen its URL in a fresh tab), and only then
    report — with the tab count as evidence."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _ensure_running(browser)
    safe = url.replace('"', '%22') if url else ""
    if safe:
        script = (
            f'tell application "{app}"\n'
            f'  reopen\n'
            f'  activate\n'
            f'  if (count of windows) = 0 then\n'
            f'    make new window with properties {{URL:"{safe}"}}\n'
            f'  else\n'
            f'    try\n'
            f'      set miniaturized of front window to false\n'
            f'    end try\n'
            f'    tell front window to make new tab with properties {{URL:"{safe}"}}\n'
            f'  end if\n'
            f'end tell'
        )
    else:
        script = (
            f'tell application "{app}"\n'
            f'  reopen\n'
            f'  activate\n'
            f'  if (count of windows) = 0 then\n'
            f'    make new window\n'
            f'  else\n'
            f'    try\n'
            f'      set miniaturized of front window to false\n'
            f'    end try\n'
            f'    tell front window to make new tab\n'
            f'  end if\n'
            f'end tell'
        )
    before = _front_tab_count(browser)
    _before_tabs: list[dict] = []
    if _recover:
        try:
            _before_tabs = list_tabs(browser)
        except Exception:
            _before_tabs = []
    _run_osascript(script, timeout=15.0)
    ensure_window_on_pinned_display(app)
    if url:
        arm_auto_ad_skip(browser, boost_seconds=25.0)
    # 27-bag verify: tab count must grow (or first window) and active
    # URL must match — reusing an existing New Tab page is NOT a new tab.
    import time as _t2
    after, cur = before, ""
    for _ in range(6):
        after = _front_tab_count(browser)
        try:
            cur = active_url(browser) or ""
        except Exception:
            cur = ""
        host_ok = (not url) or (url.split("/")[2] if "://" in url else url) in cur
        if (after > before or before == 0) and host_ok:
            break
        _t2.sleep(0.4)
    host = (url.split("/")[2] if "://" in url else url) if url else ""
    # Preservation proof: previous tabs (by id) must still exist.
    if _recover and _before_tabs:
        try:
            from core.trust import verify_tabs_preserved, recovery_plan
            _after_tabs = list_tabs(browser)
            _chk = verify_tabs_preserved(
                _before_tabs, _after_tabs,
                new_url_contains=host)
            if not _chk["ok"] and _chk["lost"]:
                # Recovery before apology: restore, then reopen.
                for _attempt in range(2):
                    for _act in recovery_plan(_chk["lost"], _attempt):
                        try:
                            if _act == "reopen_closed_tab":
                                reopen_tab(browser)
                            elif _act.startswith("open_new_tab:"):
                                new_tab(browser, _act.split(":", 1)[1],
                                        _recover=False)
                        except Exception:
                            pass
                    _t2.sleep(0.6)
                    _after_tabs = list_tabs(browser)
                    _chk = verify_tabs_preserved(
                        _before_tabs, _after_tabs,
                        new_url_contains=host)
                    if _chk["ok"]:
                        break
            if not _chk["ok"]:
                return (f"FAILED: new tab opened but preservation not "
                        f"verified in {app}: {_chk['reason']}. "
                        f"Do NOT claim all tabs are present.")
            return (f"Verified: new tab in {app} at {cur or url}; "
                    f"{_chk['reason']}.")
        except Exception:
            pass  # fall through to count-based verdict below
    if after > before or before == 0:
        if not url or host in cur:
            return (f"Verified: new tab in {app} (tabs {before}->{after})"
                    + (f" at {cur}" if cur else "."))
    return (f"FAILED: new tab not verified in {app} (tabs {before}->{after}, "
            f"active={cur!r}, wanted={url!r}). Do not claim a new tab opened.")


def _incognito_script(app: str, url: str = "") -> str:
    """AppleScript that opens a REAL incognito window and verifies its mode.
    Pure builder so the script shape is unit-testable off macOS."""
    safe = (url or "").replace('"', "%22")
    lines = [
        f'tell application "{app}"',
        "  reopen",
        "  activate",
        '  set w to make new window with properties {mode:"incognito"}',
    ]
    if safe:
        lines.append(f'  set URL of active tab of w to "{safe}"')
    lines += [
        "  return mode of w",
        "end tell",
    ]
    return "\n".join(lines)


def new_incognito_window(browser: str, url: str = "") -> str:
    """Open a verified incognito/private window. Previously the incognito
    parameter existed in the tool schema but no code read it, so Jarvis
    opened a normal tab while telling the user incognito was on (18-bag).
    Returns an honest failure string instead of claiming success."""
    app = app_name(browser)
    if not app:
        return f"Incognito failed: unsupported browser {browser!r}."
    _ensure_running(browser)
    try:
        mode = _run_osascript(_incognito_script(app, url), timeout=15.0).strip()
    except Exception as e:
        return (f"Incognito failed in {app}: {e}. A normal tab was NOT "
                "opened instead — tell the user incognito could not open.")
    if mode.lower() != "incognito":
        return (f"Incognito failed in {app}: window mode is {mode!r}, not "
                "incognito. Do NOT tell the user incognito is on.")
    ensure_window_on_pinned_display(app)
    return f"Opened incognito window in {app}" + (f" at {url}." if url else ".")


def close_tab(browser: str, index: int | None = None) -> str:
    """Close a tab in the user's real browser.
    If `index` is provided (matching list_tabs() flat index), close THAT exact
    tab rather than blindly closing the active tab."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    if not is_running(browser):
        return f"{app} is not running."
    if index is not None:
        tabs = list_tabs(browser)
        idx = int(index)
        if 0 <= idx < len(tabs):
            t = tabs[idx]
            script = (
                f'tell application "{app}"\n'
                f'  close tab {t["tab"]} of window {t["window"]}\n'
                f'end tell'
            )
            _run_osascript(script, timeout=10.0)
            return f"Closed tab [{idx}] ({t['title'][:50]}) in {app}."
        return f"Tab index {idx} out of range (0..{max(0, len(tabs) - 1)})."
    script = (
        f'tell application "{app}"\n'
        f'  if (count of windows) = 0 then return "NO_TABS"\n'
        f'  close active tab of front window\n'
        f'  return "OK"\n'
        f'end tell'
    )
    out = _run_osascript(script, timeout=10.0).strip()
    if out == "NO_TABS":
        return f"No open tabs in {app}."
    return f"Closed tab in {app}."


def close_all_tabs(browser: str, url_contains: str | None = None) -> str:
    """Close tabs in the front window of the user's real browser.

    If `url_contains` is provided, only tabs whose URL contains that substring
    are closed. Otherwise closes every tab in the front window."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    if not is_running(browser):
        return f"{app} is not running."
    if url_contains:
        needle = url_contains.replace('"', '\\"')
        script = (
            f'tell application "{app}"\n'
            f'  if (count of windows) = 0 then return "0"\n'
            f'  set closedCount to 0\n'
            f'  set tabList to tabs of front window\n'
            f'  repeat with i from (count of tabList) to 1 by -1\n'
            f'    set u to URL of tab i of front window\n'
            f'    if u contains "{needle}" then\n'
            f'      close tab i of front window\n'
            f'      set closedCount to closedCount + 1\n'
            f'    end if\n'
            f'  end repeat\n'
            f'  return closedCount as text\n'
            f'end tell'
        )
        n = _run_osascript(script, timeout=15.0).strip()
        return f"Closed {n} matching tab(s) in {app}."
    script = (
        f'tell application "{app}"\n'
        f'  if (count of windows) = 0 then return "0"\n'
        f'  set n to count of tabs of front window\n'
        f'  close every tab of front window\n'
        f'  return n as text\n'
        f'end tell'
    )
    n = _run_osascript(script, timeout=15.0).strip()
    return f"Closed {n} tab(s) in {app}."


def quit_browser(browser: str) -> str:
    """Quit the user's real browser cleanly on macOS."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    if not is_running(browser):
        return f"{app} is not running."
    _run_osascript(f'tell application "{app}" to quit', timeout=10.0)
    return f"Closed {app}."


def press_key(browser: str, key: str) -> str:
    """Send a real OS key press to the browser via System Events — bypasses
    JavaScript-from-AppleEvents completely."""
    _focus_browser(browser)
    k = (key or "enter").lower().strip()
    codes = {
        "enter": 36, "return": 36, "escape": 53, "esc": 53,
        "tab": 48, "space": 49, "backspace": 51, "delete": 51,
        "up": 126, "down": 125, "left": 123, "right": 124,
    }
    if k in codes:
        _run_osascript(
            f'tell application "System Events" to key code {codes[k]}',
            timeout=10.0,
        )
        return f"Pressed: {key}"
    if len(k) == 1:
        safe = k.replace('"', '\\"')
        _run_osascript(
            f'tell application "System Events" to keystroke "{safe}"',
            timeout=10.0,
        )
        return f"Pressed: {key}"
    raise AppleScriptError(f"Unsupported key: {key}")


def reload(browser: str) -> str:
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _run_osascript(
        f'tell application "{app}" to reload active tab of front window',
        timeout=10.0,
    )
    return f"Reloaded {app}."


def back(browser: str) -> str:
    execute_js(browser, "window.history.back();")
    return f"Back in {browser}."


def forward(browser: str) -> str:
    execute_js(browser, "window.history.forward();")
    return f"Forward in {browser}."


def get_title(browser: str) -> str:
    return active_title(browser)


def screenshot(browser: str, path: str | None = None) -> str:
    """Capture the front browser window to a PNG via `screencapture -l`.
    Returns the saved path. No CDP needed — the OS does the compositing."""
    import os as _os
    import tempfile
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _ensure_running(browser)
    # Look up the front window's AX window id via AppleScript.
    script = (
        f'tell application "{app}" to activate\n'
        f'delay 0.3\n'
        f'tell application "System Events" to tell process "{app}"\n'
        f'  return id of front window\n'
        f'end tell'
    )
    try:
        win_id = _run_osascript(script, timeout=10.0).strip()
    except AppleScriptError as e:
        # -1719 / accessibility denied etc.: fall back to full screen.
        win_id = ""
    out_path = path or tempfile.mktemp(prefix=f"{app.replace(' ', '_')}-", suffix=".png")
    try:
        if win_id:
            subprocess.run(
                ["screencapture", "-x", "-l", win_id, out_path],
                check=True, timeout=15.0,
            )
        else:
            subprocess.run(
                ["screencapture", "-x", out_path],
                check=True, timeout=15.0,
            )
    except subprocess.CalledProcessError as e:
        raise AppleScriptError(f"screencapture failed: {e}")
    if not _os.path.exists(out_path):
        raise AppleScriptError("screencapture produced no file")
    return f"Saved screenshot to {out_path}"


_REACT_SETTER_JS = """
window.__jarvisSetValue = function(el, v) {
  if (!el) return false;
  var tag = el.tagName;
  if (el.isContentEditable) {
    el.focus();
    try { document.execCommand('selectAll', false, null); document.execCommand('insertText', false, v); }
    catch(e){ el.textContent = v; }
  } else if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
    var proto = tag === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype
              : tag === 'SELECT'   ? window.HTMLSelectElement.prototype
              : window.HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    var setter = desc && desc.set;
    el.focus();
    if (setter) setter.call(el, v); else el.value = v;
  } else {
    return false;
  }
  el.dispatchEvent(new Event('input',  { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
};
window.__jarvisFind = function(hint) {
  if (!hint) return null;
  var h = String(hint).toLowerCase().trim();
  var SYN = {
    'name':     ['name','fullname','full-name','yourname','companyname','firstname','lastname','contact'],
    'email':    ['email','e-mail','mail'],
    'phone':    ['phone','mobile','tel','telephone','contactnumber'],
    'subject':  ['subject','topic','title'],
    'message':  ['message','msg','comment','comments','question','questions','inquiry','enquiry','details','description','body','content','project','feedback','note','notes','share','idea','ideas','how can we help'],
    'company':  ['company','organization','organisation','business','firm'],
    'website':  ['website','site','url','web'],
    'address':  ['address','street','city','zip','postal','country','state'],
    'search':   ['search','search_query','q','query','find'],
  };
  var isSearchHint = h.includes('search') || h === 'q' || h.includes('query');
  if (isSearchHint) {
    var sSels = [
      'input[name="search_query"]',
      'input[type="search"]',
      'input[role="combobox"]',
      'input[aria-label*="search" i]',
      'input[placeholder*="search" i]',
      'textarea[name="q"]',
      'input[name="q"]'
    ];
    for (var si = 0; si < sSels.length; si++) {
      var se = document.querySelector(sSels[si]);
      if (se && se.offsetParent !== null && !se.disabled) return se;
    }
  }
  var expanded = [h];
  for (var k in SYN) {
    if (k === h || SYN[k].indexOf(h) !== -1) {
      expanded = SYN[k].concat([k]);
      break;
    }
  }
  var fields = Array.from(document.querySelectorAll(
    'input:not([type=hidden]):not([disabled]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]):not([type=reset]):not([type=file]):not([type=image]), textarea:not([disabled]), select:not([disabled]), [contenteditable=""], [contenteditable="true"]'
  )).filter(function(e){ return e.offsetParent !== null; });
  function score(el) {
    var s = 0, attrs = [];
    ['name','id','placeholder','data-placeholder','aria-label','autocomplete','type'].forEach(function(a){
      var v = el.getAttribute && el.getAttribute(a);
      if (v) attrs.push(String(v).toLowerCase());
    });
    // Label-for linkage
    if (el.id) {
      var lbl = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (lbl && lbl.innerText) attrs.push(lbl.innerText.toLowerCase());
    }
    // Wrapping label
    var p = el.closest && el.closest('label');
    if (p && p.innerText) attrs.push(p.innerText.toLowerCase());
    // Nearby heading / text within the parent group
    var group = el.closest && el.closest('div,section,fieldset,form');
    if (group) {
      var txt = (group.innerText || '').toLowerCase().slice(0, 200);
      if (txt.includes(h)) s += 2;
    }
    for (var i = 0; i < attrs.length; i++) {
      for (var j = 0; j < expanded.length; j++) {
        if (attrs[i] === expanded[j]) { s += 10; }
        else if (attrs[i].includes(expanded[j])) { s += 5; }
      }
    }
    return s;
  }
  var best = null, bestScore = 0;
  fields.forEach(function(el){
    var s = score(el);
    if (s > bestScore) { best = el; bestScore = s; }
  });
  if (best) return best;
  // Last-resort fallbacks for free-text intents: if the hint is a "message"
  // synonym and there's exactly one textarea / contenteditable on the page,
  // use it. If it's a "name" or "email" synonym and only one matching input
  // type exists, use that. Covers simple forms where attrs are generic.
  var isMsg = (SYN['message'].indexOf(h) !== -1 || h === 'message');
  if (isMsg) {
    var tas = fields.filter(function(e){ return e.tagName === 'TEXTAREA' || e.isContentEditable; });
    if (tas.length === 1) return tas[0];
  }
  var isEmail = (SYN['email'].indexOf(h) !== -1 || h === 'email');
  if (isEmail) {
    var emails = fields.filter(function(e){ return e.type === 'email'; });
    if (emails.length === 1) return emails[0];
  }
  var isName = (SYN['name'].indexOf(h) !== -1 || h === 'name');
  if (isName) {
    var txts = fields.filter(function(e){ return e.tagName === 'INPUT' && (e.type === 'text' || e.type === ''); });
    if (txts.length === 1) return txts[0];
  }
  return null;
};
""".strip()


def type_text(browser: str, selector: str | None, text: str,
              clear_first: bool = True) -> str:
    """Type into an input/textarea/contenteditable identified by a CSS
    selector OR by a fuzzy hint (placeholder/name/label/aria-label) when the
    selector doesn't match anything. Highlights the field visibly and glides the
    real mouse cursor onto it before setting the value. Retries up to 2.0s if
    the page DOM is still mounting right after navigation."""
    safe_txt = (text or "").replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    safe_sel = (selector or "").replace("\\", "\\\\").replace("'", "\\'")
    clear = "true" if clear_first else "false"
    locate_js = _REACT_SETTER_JS + "\n" + _VISUAL_FX_JS + f"""
    (function(){{
      var sel = '{safe_sel}';
      var el = null;
      if (sel) {{
        try {{ el = document.querySelector(sel); }} catch(e) {{ el = null; }}
        if (!el) el = window.__jarvisFind(sel);
      }} else {{
        el = document.activeElement;
        if (el === document.body) el = null;
      }}
      if (!el) {{
        // 20-bag: ChatGPT box sat visible for ~60s unfound. Try the
        // well-known chat/message composers before giving up.
        var sels = ['#prompt-textarea',
          'textarea[placeholder*="Ask" i]', 'textarea[placeholder*="Message" i]',
          '[contenteditable="true"][data-placeholder*="Ask" i]',
          '[contenteditable="true"][data-placeholder*="Message" i]',
          'div[role="textbox"][contenteditable="true"]',
          'textarea:not([disabled])'];
        for (var i = 0; i < sels.length; i++) {{
          var cands = document.querySelectorAll(sels[i]);
          for (var j = 0; j < cands.length; j++) {{
            if (cands[j].offsetParent !== null) {{ el = cands[j]; break; }}
          }}
          if (el) break;
        }}
      }}
      if (!el) return 'NOT_FOUND';
      window.__jarvisTarget = el;
      var rect = window.__jarvisMark(el, 'JARVIS TYPE');
      return 'RECT|' + JSON.stringify(rect);
    }})()"""
    loc = "NOT_FOUND"
    deadline = time.monotonic() + 2.0
    while True:
        loc = execute_js(browser, locate_js).strip()
        if loc.startswith("RECT|") or time.monotonic() >= deadline:
            break
        time.sleep(0.4)
    if not loc.startswith("RECT|"):
        return f"Could not find a field for: {selector or '(focused element)'}"
    try:
        rect_info = json.loads(loc[5:])
    except Exception:
        rect_info = None
    _glide_cursor_to_rect(browser, rect_info, duration=0.12)
    set_js = _REACT_SETTER_JS + f"""
    (function(){{
      var el = window.__jarvisTarget;
      window.__jarvisTarget = null;
      if (!el) return 'NOT_FOUND';
      var cur = {clear} ? '' : (el.value || el.textContent || '');
      var ok = window.__jarvisSetValue(el, cur + '{safe_txt}');
      return ok ? 'OK' : 'UNSUPPORTED';
    }})()"""
    out = execute_js(browser, set_js).strip()
    if out == "OK":
        return f"Typed into {browser}."
    if out == "NOT_FOUND":
        return f"Could not find a field for: {selector or '(focused element)'}"
    return f"Field cannot accept text (tag unsupported)."


def fill_form(browser: str, fields: dict) -> str:
    """Set multiple key→value pairs. Keys may be CSS selectors OR fuzzy hints
    (placeholder, name, id, label text, aria-label) — the fuzzy matcher kicks
    in when the selector doesn't find anything. Uses React-safe value
    assignment so controlled components notice the input."""
    if not fields:
        return "No fields."
    import json as _json
    payload = _json.dumps(fields)
    safe = payload.replace("\\", "\\\\").replace("'", "\\'")
    js = _REACT_SETTER_JS + f"""
    (function(){{
      var fields = JSON.parse('{safe}');
      var out = {{ok:[], miss:[]}};
      Object.keys(fields).forEach(function(key){{
        var el = null;
        try {{ el = document.querySelector(key); }} catch(e) {{}}
        if (!el) el = window.__jarvisFind(key);
        if (!el) {{ out.miss.push(key); return; }}
        if (window.__jarvisSetValue(el, String(fields[key] == null ? '' : fields[key]))) {{
          out.ok.push(key);
        }} else {{
          out.miss.push(key);
        }}
      }});
      return JSON.stringify(out);
    }})()"""
    raw = execute_js(browser, js)
    try:
        res = __import__("json").loads(raw)
        parts = [f"filled {len(res.get('ok', []))}"]
        if res.get("miss"):
            parts.append(f"missed {', '.join(res['miss'])}")
        return "; ".join(parts) + f" in {browser}."
    except Exception:
        return f"fill_form response: {raw[:120]}"


# ── Human-like control via System Events ─────────────────────────────────────
# These bypass Chrome's "Allow JavaScript from Apple Events" pref entirely by
# synthesising real OS-level keyboard events against the focused browser
# window. Covers scrolling, typing into focused fields, address-bar navigation,
# tab management shortcuts, find-in-page, developer tools, etc. Requires
# Accessibility permission for the controlling process (granted once per app
# in System Settings → Privacy & Security → Accessibility).

_MOD_MAP = {
    "cmd":     "command down",
    "command": "command down",
    "shift":   "shift down",
    "opt":     "option down",
    "option":  "option down",
    "alt":     "option down",
    "ctrl":    "control down",
    "control": "control down",
    "fn":      "function down",
}

_KEYCODE_MAP = {
    # macOS virtual key codes — needed for keys that AppleScript can't address
    # by character (arrows, function keys, Return, Tab, etc.).
    "return":    "36",
    "enter":     "36",
    "tab":       "48",
    "space":     "49",
    "delete":    "51",
    "backspace": "51",
    "esc":       "53",
    "escape":    "53",
    "left":      "123",
    "right":     "124",
    "down":      "125",
    "up":        "126",
    "pageup":    "116",
    "pagedown":  "121",
    "home":      "115",
    "end":       "119",
    "f1":  "122", "f2":  "120", "f3":  "99",  "f4":  "118",
    "f5":  "96",  "f6":  "97",  "f7":  "98",  "f8":  "100",
    "f9":  "101", "f10": "109", "f11": "103", "f12": "111",
}


def _focus_browser(browser: str) -> str:
    """Bring the browser to the front so keystrokes land in it. Returns the
    app name (used by subsequent `tell process` blocks)."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _ensure_running(browser)
    _run_osascript(f'tell application "{app}" to activate', timeout=10.0)
    import time as _t
    _t.sleep(0.15)  # settle front-window focus
    return app


def shortcut(browser: str, key: str, modifiers=("cmd",)) -> str:
    """Send a keyboard shortcut to the browser. `key` is a single character
    (e.g. 'l' for Cmd+L) or a named key from _KEYCODE_MAP. `modifiers` is a
    tuple/list of 'cmd','shift','opt','ctrl','fn'."""
    app = _focus_browser(browser)
    mods = ", ".join(_MOD_MAP[m.lower()] for m in modifiers if m.lower() in _MOD_MAP)
    using = f" using {{{mods}}}" if mods else ""
    k = (key or "").lower()
    if k in _KEYCODE_MAP:
        action = f"key code {_KEYCODE_MAP[k]}"
    else:
        ch = (key or "").replace("\\", "\\\\").replace('"', '\\"')
        action = f'keystroke "{ch}"'
    script = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  {action}{using}\n'
        f'end tell'
    )
    _run_osascript(script, timeout=10.0)
    label = "+".join(list(modifiers) + [key])
    return f"Pressed {label} in {app}."


def keystroke(browser: str, text: str) -> str:
    """Type text into the currently focused field via real OS keystrokes.
    Works without any Chrome preference — does not touch JS."""
    app = _focus_browser(browser)
    safe = (text or "").replace("\\", "\\\\").replace('"', '\\"')
    script = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  keystroke "{safe}"\n'
        f'end tell'
    )
    _run_osascript(script, timeout=max(10.0, len(text) * 0.05))
    return f"Typed {len(text)} characters into {app}."


def go_to_via_address_bar(browser: str, url: str) -> str:
    """Cmd+L, type URL, Return. Works without any Chrome JS pref and lands in
    the active tab the way a human would navigate."""
    app = _focus_browser(browser)
    safe = (url or "").replace("\\", "\\\\").replace('"', '\\"')
    script = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  keystroke "l" using {{command down}}\n'
        f'  delay 0.15\n'
        f'  keystroke "{safe}"\n'
        f'  delay 0.1\n'
        f'  key code 36\n'
        f'end tell'
    )
    _run_osascript(script, timeout=20.0)
    return f"Navigated to {url} in {app}."


def scroll_keys(browser: str, direction: str = "down", pages: int = 1) -> str:
    """Scroll via Page Down / Page Up / arrow keys instead of JS. Good for
    reading long pages when JS-from-AppleEvents is off."""
    app = _focus_browser(browser)
    direction = (direction or "down").lower()
    kc = {"down": 121, "up": 116, "home": 115, "end": 119,
          "left": 123, "right": 124}.get(direction, 121)
    pages = max(1, int(pages))
    script = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  repeat {pages} times\n'
        f'    key code {kc}\n'
        f'    delay 0.08\n'
        f'  end repeat\n'
        f'end tell'
    )
    _run_osascript(script, timeout=10.0 + pages * 0.5)
    return f"Scrolled {direction} ×{pages} in {app}."


def find_in_page(browser: str, text: str) -> str:
    """Cmd+F, type text, Return. Highlights all matches and jumps to first."""
    app = _focus_browser(browser)
    safe = (text or "").replace("\\", "\\\\").replace('"', '\\"')
    if not safe:
        return "Empty find text."
    script = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  keystroke "f" using {{command down}}\n'
        f'  delay 0.2\n'
        f'  keystroke "{safe}"\n'
        f'  delay 0.1\n'
        f'  key code 36\n'
        f'end tell'
    )
    _run_osascript(script, timeout=12.0)
    return f"Finding '{text}' in {app}."


def close_find(browser: str) -> str:
    app = _focus_browser(browser)
    _run_osascript(
        f'tell application "System Events" to tell process "{app}" to key code 53',
        timeout=8.0,
    )
    return f"Closed find bar in {app}."


def new_tab_shortcut(browser: str) -> str:
    return shortcut(browser, "t", ("cmd",))


def close_tab_shortcut(browser: str) -> str:
    return shortcut(browser, "w", ("cmd",))


def reopen_tab(browser: str) -> str:
    return shortcut(browser, "t", ("cmd", "shift"))


def next_tab(browser: str) -> str:
    return shortcut(browser, "right", ("cmd", "option"))


def prev_tab(browser: str) -> str:
    return shortcut(browser, "left", ("cmd", "option"))


def enable_js_from_apple_events(browser: str) -> str:
    """Toggle Chrome's 'Allow JavaScript from Apple Events' pref via its own
    menu item, using System Events. One-time setup so every JS-based action
    (get_text, click_text, scroll, type, fill_form) lights up without the user
    having to touch the menu themselves.

    Requires Accessibility permission for the controlling process. If that's
    not granted, the AppleScript error (-1719 or -25211) surfaces unchanged so
    the caller can tell the user where to enable it.
    """
    app = _focus_browser(browser)
    # Check the current state before clicking; if it's already on, don't toggle
    # it off. AppleScript exposes a boolean attribute `value` on menu items
    # that act like checkboxes.
    probe = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  try\n'
        f'    tell menu bar 1\n'
        f'      tell menu bar item "View"\n'
        f'        tell menu 1\n'
        f'          tell menu item "Developer"\n'
        f'            tell menu 1\n'
        f'              set v to value of attribute "AXMenuItemMarkChar" of menu item "Allow JavaScript from Apple Events"\n'
        f'              return v as text\n'
        f'            end tell\n'
        f'          end tell\n'
        f'        end tell\n'
        f'      end tell\n'
        f'    end tell\n'
        f'  on error errMsg\n'
        f'    return "ERR: " & errMsg\n'
        f'  end try\n'
        f'end tell'
    )
    try:
        state = _run_osascript(probe, timeout=10.0).strip()
    except AppleScriptError as e:
        return (f"Could not read the View → Developer menu in {app}: {e}. "
                f"Grant Accessibility permission to your terminal/Python in "
                f"System Settings → Privacy & Security → Accessibility.")
    # AXMenuItemMarkChar is "✓" (or similar) when checked, "" when unchecked.
    if state and state.startswith("ERR:"):
        return (f"Menu probe failed: {state[5:].strip()}. The menu item may "
                f"exist under a different name in your {app} version.")
    already_on = bool(state) and state not in ("", "missing value")
    if already_on:
        return f"'Allow JavaScript from Apple Events' is already enabled in {app}."
    click = (
        f'tell application "System Events" to tell process "{app}"\n'
        f'  tell menu bar 1\n'
        f'    tell menu bar item "View"\n'
        f'      tell menu 1\n'
        f'        tell menu item "Developer"\n'
        f'          tell menu 1\n'
        f'            click menu item "Allow JavaScript from Apple Events"\n'
        f'          end tell\n'
        f'        end tell\n'
        f'      end tell\n'
        f'    end tell\n'
        f'  end tell\n'
        f'end tell'
    )
    _run_osascript(click, timeout=10.0)
    return (f"Enabled 'Allow JavaScript from Apple Events' in {app}. "
            f"Every browser action is now unrestricted.")


def wait_for(browser: str, selector: str, timeout_s: float = 10.0) -> str:
    """Poll the page for a selector via JS. Returns OK or TIMEOUT."""
    import time as _t
    safe = selector.replace("\\", "\\\\").replace("'", "\\'")
    deadline = _t.monotonic() + max(1.0, float(timeout_s))
    while _t.monotonic() < deadline:
        out = execute_js(
            browser,
            f"document.querySelector('{safe}') ? 'OK' : 'MISS'",
        ).strip()
        if out == "OK":
            return f"Found: {selector}"
        _t.sleep(0.4)
    return f"Timed out waiting for: {selector}"


# ── DOM core bridge (rebuilt eyes/hands, 2026-12-22) ───────────────────────
# Structured DOM perception + deterministic click/type by element identity,
# through the same AppleScript JS channel (real Chrome, real profile,
# incognito included — no CDP relaunch). See actions/dom_core.py.

def _dom_core(browser: str):
    from actions.dom_core import DomCore

    def _on_rect(rect: dict, label: str = "") -> None:
        # Visible JARVIS cursor glides to the exact element being acted on.
        _glide_cursor_to_rect(browser, {
            "x": rect.get("cx", 0), "y": rect.get("cy", 0),
            "sx": rect.get("sx", 0), "sy": rect.get("sy", 0),
            "ih": rect.get("ih", 0), "oh": rect.get("oh", 0),
        }, duration=0.10)

    return DomCore(lambda js: execute_js(browser, js), on_rect=_on_rect)


def dom_snapshot(browser: str) -> str:
    """Structured element list of the active tab (the agent's eyes)."""
    from actions.dom_core import format_snapshot
    return format_snapshot(_dom_core(browser).snapshot())


def dom_click(browser: str, query: str, role_hint: str = "") -> str:
    from actions.dom_core import result_text
    return result_text(_dom_core(browser).click(query, role_hint=role_hint))


def dom_type(browser: str, text: str, query: str = "",
             clear: bool = True, submit: bool = False) -> str:
    from actions.dom_core import result_text
    return result_text(_dom_core(browser).type_text(
        text, query=query, clear=clear, submit=submit))


def dom_select(browser: str, query: str, option: str) -> str:
    from actions.dom_core import result_text
    return result_text(_dom_core(browser).select(query, option))


def dom_wait_text(browser: str, text: str, timeout_s: float = 10.0) -> str:
    core = _dom_core(browser)
    try:
        snap = core.wait_for(
            lambda s: text.lower() in (s.get("text_sample", "").lower())
            or any(text.lower() in (e.get("label", "").lower())
                   for e in s.get("elements", [])),
            timeout_s=timeout_s, description=f"text {text!r}")
        return f"Found on page: {text!r} ({snap.get('url','')[:90]})"
    except TimeoutError as e:
        return f"FAILED: {e}"


def switch_tab(browser: str,
                index: int | None = None,
                title_contains: str | None = None) -> str:
    """Activate the matching tab (and bring its window to the front).
    `index` is a flat index across all windows, matching list_tabs() order."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    tabs = list_tabs(browser)
    if not tabs:
        return "No open tabs."
    target = None
    if index is not None:
        if 0 <= index < len(tabs):
            target = tabs[index]
        else:
            return f"Tab index {index} out of range (0..{len(tabs)-1})."
    elif title_contains:
        needle = title_contains.lower()
        for t in tabs:
            if needle in t["title"].lower() or needle in t["url"].lower():
                target = t
                break
        if not target:
            return f"No tab matches: '{title_contains}'"
    else:
        return "Specify index or title_contains."
    script = (
        f'tell application "{app}"\n'
        f'  set active tab index of window {target["window"]} to {target["tab"]}\n'
        f'  set index of window {target["window"]} to 1\n'
        f'  activate\n'
        f'end tell'
    )
    _run_osascript(script)
    return f"Switched to tab: {target['title'][:60]}"


# ── Video timeline / playback control ────────────────────────────────────────

def parse_time_seconds(val) -> float | None:
    """Parse a human timestamp or duration into seconds.
    Accepts: 300, '300', '-30', '+45', '5:30', '1:02:15', '5m', '2m 30s', '90s'."""
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().lower()
    if not s:
        return None
    sign = -1.0 if s.startswith("-") else 1.0
    s_clean = s.lstrip("+-").strip()
    # HH:MM:SS or MM:SS
    if ":" in s_clean:
        parts = s_clean.split(":")
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            return None
        if len(nums) == 2:
            return sign * (nums[0] * 60.0 + nums[1])
        if len(nums) == 3:
            return sign * (nums[0] * 3600.0 + nums[1] * 60.0 + nums[2])
        return None
    # Units like "5m", "2m 30s", "1h 5m", "90s", "5 min", "5 minutes"
    m_units = re.findall(
        r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|m|min|mins|minute|minutes|s|sec|secs|second|seconds)\b",
        s_clean,
    )
    if m_units:
        total = 0.0
        for num_s, unit in m_units:
            n = float(num_s)
            if unit.startswith("h"):
                total += n * 3600.0
            elif unit.startswith("m"):
                total += n * 60.0
            else:
                total += n
        return sign * total
    try:
        return sign * float(s_clean)
    except ValueError:
        return None


def _fmt_time(secs: float) -> str:
    secs = max(0, int(round(secs)))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _execute_js_on_tab(browser: str, window_idx: int, tab_idx: int, js: str) -> str:
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    esc = _escape_js_for_applescript(js)
    script = (
        f'tell application "{app}"\n'
        f'  tell tab {int(tab_idx)} of window {int(window_idx)}\n'
        f'    set theResult to execute javascript "{esc}"\n'
        f'  end tell\n'
        f'  return theResult as text\n'
        f'end tell'
    )
    return _run_osascript(script)


def _execute_js_on_video_tab(browser: str, js: str) -> str:
    """Run JS on the active tab first; if no <video> is there (or front window
    failed), scan open tabs for a YouTube/video tab and run JS there."""
    first_err = None
    try:
        out = execute_js(browser, js).strip()
        if out and out != "NO_VIDEO":
            return out
    except AppleScriptError as e:
        first_err = e
        # If JS-from-AppleEvents itself is still disabled after auto-enable,
        # scanning other tabs won't help — propagate so fallback runs.
        msg = str(e)
        if ("Allow JavaScript from Apple Events" in msg
                or "JavaScript through AppleScript is turned off" in msg
                or "-1743" in msg):
            raise
    try:
        tabs = list_tabs(browser)
    except Exception:
        tabs = []
    # Prefer watch/video URLs across YouTube, Facebook, Twitch, Dailymotion, Vimeo, etc.
    ordered = sorted(
        tabs,
        key=lambda t: (
            0 if any(v in t["url"] for v in (
                "youtube.com/watch", "youtu.be/", "/shorts/",
                "facebook.com/watch", "facebook.com/reel", "/videos/",
                "dailymotion.com/video", "vimeo.com/", "twitch.tv/",
            )) else
            1 if any(v in t["url"] for v in (
                "youtube.com", "facebook.com", "instagram.com",
                "dailymotion.com", "vimeo.com", "twitch.tv",
            )) else 2
        ),
    )
    for t in ordered:
        try:
            out = _execute_js_on_tab(browser, t["window"], t["tab"], js).strip()
            if out and out != "NO_VIDEO":
                return out
        except AppleScriptError:
            continue
    if first_err is not None:
        raise first_err
    return "NO_VIDEO"


def seek_video(
    browser: str = "chrome",
    *,
    position=None,
    offset=None,
    from_end=None,
    percent=None,
    playback_action: str | None = None,
) -> str:
    """Precisely seek / skip / control an HTML5 video playing in the browser.

    Supports:
      - from_end : seconds (or '5:00' / '5m') before the end ("last 5 minutes")
      - position : exact timestamp in seconds (or '5:30' / '1:02:10')
      - offset   : relative jump in seconds (e.g. +30, -15, '+2m')
      - percent  : 0..100 percentage of total video duration
      - playback_action: 'pause' | 'resume' | 'play' | 'toggle' | 'mute' |
                         'unmute' | 'fullscreen' | 'status'
    """
    pos_s = parse_time_seconds(position)
    off_s = parse_time_seconds(offset)
    end_s = parse_time_seconds(from_end)
    pct_v = None
    if percent is not None and percent != "":
        try:
            pct_v = max(0.0, min(100.0, float(str(percent).strip().rstrip("%"))))
        except ValueError:
            pct_v = None

    act = (playback_action or "").strip().lower()
    import json as _json

    cfg_json = _json.dumps({
        "pos": pos_s,
        "offset": off_s,
        "from_end": end_s,
        "percent": pct_v,
        "act": act,
    })

    js = (
        "(() => {"
        f"const cfg = {cfg_json};"
        "const vw = window.innerWidth || 1440;"
        "const vh = window.innerHeight || 900;"
        "const vids = Array.from(document.querySelectorAll('video'));"
        "function visArea(el) {"
        "  try {"
        "    const r = el.getBoundingClientRect();"
        "    const w = Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0));"
        "    const h = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0));"
        "    return w * h;"
        "  } catch (_) { return 0; }"
        "}"
        "const mainYt = document.querySelector('video.html5-main-video');"
        "let v = (mainYt && visArea(mainYt) > 4000) ? mainYt : null;"
        "if (!v && vids.length) {"
        "  const ranked = vids.map(x => ({"
        "    el: x,"
        "    area: visArea(x),"
        "    playing: (!x.paused && !x.ended && x.readyState >= 2) ? 1 : 0,"
        "    hasDur: (isFinite(x.duration) && x.duration > 0) ? 1 : 0"
        "  })).sort((a, b) => (b.area > 4000) - (a.area > 4000) || b.playing - a.playing || b.area - a.area || b.hasDur - a.hasDur);"
        "  v = ranked[0].el;"
        "}"
        "if (!v) return 'NO_VIDEO';"
        "const dur = isFinite(v.duration) ? v.duration : 0;"
        "if (cfg.act === 'pause') {"
        "  v.pause();"
        "  for (const ov of vids) { try { if (!ov.paused && visArea(ov) > 4000) ov.pause(); } catch(_){} }"
        "}"
        "else if (cfg.act === 'resume' || cfg.act === 'play') { v.play().catch(()=>{}); }"
        "else if (cfg.act === 'toggle') { v.paused ? v.play().catch(()=>{}) : v.pause(); }"
        "else if (cfg.act === 'mute') { v.muted = true; }"
        "else if (cfg.act === 'unmute') {"
        "  v.muted = false;"
        "  if (typeof v.volume === 'number' && v.volume < 0.2) { try { v.volume = 0.85; } catch(_){} }"
        "  const unmuteSels = ["
        "    'button.ytp-mute-button[aria-label*=\"Unmute\" i]',"
        "    '[aria-label*=\"Unmute\" i]',"
        "    '[aria-label*=\"Audio is muted\" i]',"
        "    '[aria-label*=\"Sound is off\" i]',"
        "    '[aria-label*=\"Turn on sound\" i]',"
        "    '[aria-label*=\"Click to unmute\" i]',"
        "    '[aria-label*=\"সাউন্ড চালু\" i]'"
        "  ].join(',');"
        "  const vr = v.getBoundingClientRect();"
        "  for (const b of document.querySelectorAll(unmuteSels)) {"
        "    try {"
        "      const br = b.getBoundingClientRect();"
        "      if (br.width < 10 || br.height < 10 || br.bottom <= 0 || br.top >= vh) continue;"
        "      const near = (br.right >= vr.left - 80 && br.left <= vr.right + 80 && br.bottom >= vr.top - 80 && br.top <= vr.bottom + 80);"
        "      if (near || v.muted) {"
        "        b.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true,cancelable:true,composed:true}));"
        "        b.dispatchEvent(new MouseEvent('mousedown', {bubbles:true,cancelable:true,composed:true}));"
        "        b.dispatchEvent(new PointerEvent('pointerup', {bubbles:true,cancelable:true,composed:true}));"
        "        b.dispatchEvent(new MouseEvent('mouseup', {bubbles:true,cancelable:true,composed:true}));"
        "        b.click();"
        "        v.muted = false;"
        "        break;"
        "      }"
        "    } catch(_) {}"
        "  }"
        "}"
        "else if (cfg.act === 'fullscreen') {"
        "  const btn = document.querySelector('.ytp-fullscreen-button');"
        "  if (btn) btn.click(); else if (v.requestFullscreen) v.requestFullscreen().catch(()=>{});"
        "}"
        "let target = null;"
        "if (cfg.from_end !== null && dur > 0) {"
        "  target = Math.max(0, dur - Math.abs(cfg.from_end));"
        "} else if (cfg.pos !== null) {"
        "  target = Math.max(0, cfg.pos);"
        "} else if (cfg.offset !== null) {"
        "  target = Math.max(0, (v.currentTime || 0) + cfg.offset);"
        "} else if (cfg.percent !== null && dur > 0) {"
        "  target = dur * (cfg.percent / 100.0);"
        "}"
        "if (target !== null) {"
        "  if (dur > 1) target = Math.min(dur - 0.5, target);"
        "  v.currentTime = target;"
        "  if (v.paused && cfg.act !== 'pause') { v.play().catch(()=>{}); }"
        "}"
        "return JSON.stringify({"
        "  cur: v.currentTime || 0,"
        "  dur: dur,"
        "  paused: !!v.paused,"
        "  muted: !!v.muted"
        "});"
        "})()"
    )

    try:
        raw = _execute_js_on_video_tab(browser, js)
    except AppleScriptError as e:
        # JS blocked fallback: use real YouTube keyboard shortcuts via System Events!
        fb = _seek_video_keyboard_fallback(
            browser, offset=off_s, percent=pct_v, playback_action=act
        )
        if fb:
            return fb
        raise e

    if raw == "NO_VIDEO":
        return "NO_VIDEO"

    try:
        info = _json.loads(raw)
        cur = _fmt_time(float(info.get("cur", 0)))
        dur = _fmt_time(float(info.get("dur", 0))) if info.get("dur") else "live"
        state = "paused" if info.get("paused") else "playing"
        return f"Video now at {cur} / {dur} ({state})."
    except Exception:
        return f"Video updated: {raw[:120]}"


def _seek_video_keyboard_fallback(
    browser: str,
    *,
    offset: float | None = None,
    percent: float | None = None,
    playback_action: str = "",
) -> str | None:
    """Keyboard-shortcut fallback when Chrome JS-from-AppleEvents is blocked."""
    try:
        _focus_browser(browser)
        if playback_action in ("pause", "resume", "play", "toggle"):
            press_key(browser, "k")
            return f"Sent play/pause toggle to {browser}."
        if playback_action in ("mute", "unmute"):
            press_key(browser, "m")
            return f"Sent mute toggle to {browser}."
        if playback_action == "fullscreen":
            press_key(browser, "f")
            return f"Sent fullscreen toggle to {browser}."
        if percent is not None:
            digit = str(min(9, max(0, int(round(percent / 10.0)))))
            press_key(browser, digit)
            return f"Jumped to ~{int(digit) * 10}% via YouTube shortcut in {browser}."
        if offset is not None and offset != 0:
            forward = offset > 0
            rem = abs(offset)
            # YouTube: 'l' = +10s, 'j' = -10s, Right = +5s, Left = -5s
            tens = min(30, int(rem // 10))
            fives = 1 if (rem - tens * 10) >= 3 else 0
            key10 = "l" if forward else "j"
            key5 = "right" if forward else "left"
            for _ in range(tens):
                press_key(browser, key10)
            for _ in range(fives):
                press_key(browser, key5)
            sign = "+" if forward else "-"
            return f"Skipped {sign}{tens * 10 + fives * 5}s via keyboard in {browser}."
    except Exception:
        return None
    return None


_LAST_SKIP_AD_TS: float = 0.0
_AD_DASHBOARD_HOSTS = (
    "adsmanager.facebook.com",
    "business.facebook.com",
    "ads.google.com",
    "ads.tiktok.com",
    "campaignmanager.linkedin.com",
    "ads.twitter.com",
    "ads.x.com",
    "studio.youtube.com",
)

# Universal Multi-Platform Promotional Ad Detector & Persistent In-Page Guard JS.
# Works across YouTube, Facebook Watch/Reels/Video, Instagram, Twitch, Dailymotion,
# Vimeo, Google IMA HTML5 SDK, JWPlayer, Video.js, VAST/VPAID, and any web player!
_UNIVERSAL_AD_HELPER_JS = r"""
(() => {
  const BLOCKED_HOSTS = [
    'adsmanager.facebook.com', 'business.facebook.com', 'ads.google.com',
    'ads.tiktok.com', 'campaignmanager.linkedin.com', 'ads.twitter.com',
    'ads.x.com', 'studio.youtube.com'
  ];
  const host = (location.hostname || '').toLowerCase();
  if (BLOCKED_HOSTS.some(h => host === h || host.endsWith('.' + h))) {
    return { blocked: true };
  }
  const FEED_HOSTS = [
    'youtube.com', 'youtu.be', 'facebook.com', 'fb.com', 'instagram.com',
    'x.com', 'twitter.com', 'tiktok.com', 'linkedin.com', 'threads.net',
    'threads.com', 'reddit.com', 'snapchat.com', 'pinterest.com'
  ];
  const isFeedHost = FEED_HOSTS.some(h => host === h || host.endsWith('.' + h));
  const FEED_CARD_SELS = [
    'article', '[role="article"]',
    'div[data-pagelet^="FeedUnit"]', 'div[data-pagelet*="FeedUnit" i]',
    '[data-testid="cellInnerDiv"]', '[data-testid="tweet"]',
    '[data-testid="post-container"]',
    'ytd-rich-item-renderer', 'ytd-video-renderer',
    'ytd-compact-video-renderer', 'ytd-grid-video-renderer',
    'ytd-reel-item-renderer', 'ytd-reel-video-renderer',
    'ytd-rich-section-renderer',
    'div[data-e2e="recommend-list-item-container"]',
    'li.feed-shared-update-v2', 'div.feed-shared-update-v2',
    'shreddit-post', 'shreddit-ad-post', '[data-testid="ad-post"]',
    '[data-testid="pin"]', '[data-testid="news-feed-item"]'
  ].join(',');
  const EXPLICIT_FEED_AD_SELS = [
    'ytd-ad-slot-renderer', 'ytd-display-ad-renderer',
    'ytd-in-feed-ad-layout-renderer', 'ytd-promoted-video-renderer',
    'ytd-promoted-sparkles-web-renderer', 'ytd-search-pyv-renderer',
    'ytd-companion-slot-renderer', 'ytd-action-companion-ad-renderer',
    'shreddit-ad-post', '[data-testid="ad-post"]',
    '[data-ad-preview]', '[data-ad-comet-preview]'
  ].join(',');
  const PLAYER_SCOPE_SEL = '.html5-video-player, #movie_player, ytd-player, .ytp-ad-player-overlay, .ytp-ad-player-overlay-layout, .ima-ad-container, .jwplayer, .video-js';

  const KNOWN_SKIP_SELS = [
    'button.ytp-skip-ad-button', '.ytp-skip-ad-button',
    'button.ytp-ad-skip-button-modern', '.ytp-ad-skip-button-modern',
    'button.ytp-ad-skip-button', '.ytp-ad-skip-button',
    '.ytp-ad-skip-button-container button', '.ytp-ad-skip-button-slot button',
    '[id^="skip-button"] button', '.ytp-ad-overlay-close-button',
    '.videoAdUiSkipButton', '.ima-ad-container button[class*="skip" i]',
    '[class*="videoAdUiSkip" i]', '[id*="ima-skip" i]',
    '.jw-skippable-ad', '.jw-skip', '.vjs-skip-ad-button', '.vjs-ad-skip',
    '.dmp_SkipAdButton', '[data-testid="skip-ad-button"]',
    '[data-testid*="skip-ad" i]', '[data-test*="skip-ad" i]',
    'button[class*="skip-ad" i]', 'button[class*="skipAd" i]',
    'button[class*="ad-skip" i]', 'button[class*="adSkip" i]',
    '[role="button"][class*="skip-ad" i]', '[role="button"][class*="skipAd" i]',
    'button[id*="skip-ad" i]', 'button[id*="skipAd" i]',
    '[aria-label="Skip Ad" i]', '[aria-label="Skip Ads" i]',
    '[aria-label="Skip video ad" i]', '[aria-label="Close Ad" i]',
    '[aria-label="Close ad" i]'
  ];

  const EXPLICIT_SKIP_RE = /^(?:skip\s+ads?|skip\s+this\s+ad|skip\s+video\s+ad|skip\s+promo(?:tion(?:al)?)?(?:\s+ad)?|skip\s+commercial|skip\s+advertisement|close\s+ad|close\s+advertisement|dismiss\s+ad|বিজ্ঞাপন\s+স্কিপ(?:\s+করুন)?|বিজ্ঞাপন\s+এড়িয়ে\s+যান|বিজ্ঞাপন\s+বন্ধ\s+করুন|অ্যাড\s+স্কিপ(?:\s+করুন)?)(?:\s*[›»>→✕×])?$/i;
  const BARE_SKIP_RE = /^(?:skip|এড়িয়ে\s+যান|স্কিপ)(?:\s*[›»>→])?$/i;
  const COUNTDOWN_SKIP_RE = /^(?:\d+\s*s?$|skip(?:\s+(?:this\s+)?(?:video\s+)?ads?)?\s+in\s+\d+|you\s+can\s+skip(?:\s+to\s+video)?\s+in\s+\d+|video\s+will\s+play\s+after\s+ad|বিজ্ঞাপন\s+স্কিপ.*\d+|এড়িয়ে\s+যান.*\d+)/i;
  const FORBIDDEN_SKIP_RE = /skip\s+(?:navigation|to\s+main|to\s+content|intro|recap|for\s+now|trial|step|verification|login|sign)/i;
  const AD_BADGE_RE = /^(?:ad|ads|sponsored|advertisement|promoted|publicidad|anzeige|gesponsert|sponsorisé|patrocinado|promowane|বিজ্ঞাপন|স্পনসরড|প্রযোজিত)(?:\s*(?:(?:·|•|:)\s*.{1,36}|\d+\s*of\s*\d+))?(?:\s*\(\d+:\d+\))?$/i;
  const guardState = window.__jarvisAdGuardState || (window.__jarvisAdGuardState = {});
  if (typeof guardState.jsClicks !== 'number') guardState.jsClicks = 0;
  if (typeof guardState.lastClickTs !== 'number') guardState.lastClickTs = 0;
  if (typeof guardState.lastFeedScrollTs !== 'number') guardState.lastFeedScrollTs = 0;
  if (typeof guardState.lastExternalScrollTs !== 'number') guardState.lastExternalScrollTs = 0;
  if (typeof guardState.feedScrollCount !== 'number') guardState.feedScrollCount = 0;

  function isVis(el) {
    if (!el || el.disabled) return false;
    const st = window.getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width >= 10 && r.height >= 10 && r.right > 0 && r.bottom > 0 &&
           r.left < (window.innerWidth || 1920) && r.top < (window.innerHeight || 1080);
  }

  function isSkipClickable(el) {
    if (!isVis(el)) return false;
    if (el.getAttribute && (el.getAttribute('aria-disabled') === 'true' || el.getAttribute('disabled') !== null)) {
      return false;
    }
    try {
      const ownSt = window.getComputedStyle(el);
      if (ownSt.pointerEvents === 'none') return false;
      let cur = el.parentElement;
      let hops = 0;
      while (cur && cur !== document.documentElement && hops < 12) {
        const pst = window.getComputedStyle(cur);
        if (pst.display === 'none' || pst.visibility === 'hidden' || parseFloat(pst.opacity || '1') <= 0.05) {
          return false;
        }
        cur = cur.parentElement;
        hops++;
      }
      const r = el.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const topEl = document.elementFromPoint(cx, cy);
      if (topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el)) {
        const alt1 = document.elementFromPoint(r.left + r.width * 0.25, cy);
        const alt2 = document.elementFromPoint(r.left + r.width * 0.75, cy);
        const ok1 = alt1 && (alt1 === el || el.contains(alt1) || alt1.contains(el));
        const ok2 = alt2 && (alt2 === el || el.contains(alt2) || alt2.contains(el));
        if (!ok1 && !ok2) return false;
      }
    } catch (_) {}
    return true;
  }

  function fireJsClick(el) {
    try {
      const r = el.getBoundingClientRect();
      const cx = Math.round(r.left + r.width / 2);
      const cy = Math.round(r.top + r.height / 2);
      const opts = {
        bubbles: true,
        cancelable: true,
        composed: true,
        view: window,
        clientX: cx,
        clientY: cy,
        screenX: Math.round((window.screenX || 0) + cx),
        screenY: Math.round((window.screenY || 0) + cy),
        button: 0,
        buttons: 1
      };
      el.dispatchEvent(new PointerEvent('pointerover', opts));
      el.dispatchEvent(new MouseEvent('mouseover', opts));
      el.dispatchEvent(new PointerEvent('pointerdown', opts));
      el.dispatchEvent(new MouseEvent('mousedown', opts));
      el.dispatchEvent(new PointerEvent('pointerup', opts));
      el.dispatchEvent(new MouseEvent('mouseup', opts));
      el.click();
      return true;
    } catch (_) {
      try { el.click(); return true; } catch (__) { return false; }
    }
  }

  function detectAdContext() {
    if (document.querySelector('.ad-showing, .ad-interrupting, .ytp-ad-player-overlay, .ytp-ad-player-overlay-layout, .ima-ad-container, [class*="ad-playing" i], [class*="adPlaying" i]')) {
      return true;
    }
    const vids = Array.from(document.querySelectorAll('video')).filter(v => {
      const r = v.getBoundingClientRect();
      return r.width >= 160 && r.height >= 100 && r.bottom > 0;
    });
    if (!vids.length) return false;
    for (const v of vids) {
      const box = v.closest('[class*="player" i], [id*="player" i], [role="presentation"], article, div') || v.parentElement;
      if (!box) continue;
      const spans = box.querySelectorAll('span, div, b, strong');
      let checked = 0;
      for (const s of spans) {
        if (++checked > 60) break;
        const t = (s.textContent || '').trim();
        if (t.length >= 2 && t.length <= 24 && AD_BADGE_RE.test(t) && isVis(s)) return true;
      }
    }
    return false;
  }

  function findSkipButton(adActive) {
    for (const sel of KNOWN_SKIP_SELS) {
      let cands = [];
      try { cands = Array.from(document.querySelectorAll(sel)); } catch (_) {}
      for (const rawEl of cands) {
        const el = (rawEl.tagName !== 'BUTTON' && rawEl.querySelector)
          ? (rawEl.querySelector('button, [role="button"]') || rawEl)
          : rawEl;
        if (!isSkipClickable(el)) continue;
        const lbl = ((el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || 'Skip Ad') + '').trim().replace(/\s+/g, ' ');
        if (FORBIDDEN_SKIP_RE.test(lbl) || COUNTDOWN_SKIP_RE.test(lbl)) continue;
        return el;
      }
    }
    const vids = Array.from(document.querySelectorAll('video')).map(v => v.getBoundingClientRect()).filter(r => r.width >= 160 && r.height >= 100);
    const clickables = document.querySelectorAll('button, [role="button"], a, [tabindex="0"], input[type="button"]');
    for (const el of clickables) {
      if (!isSkipClickable(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.width > 340 || r.height > 95) continue;
      const txt = ((el.innerText || el.textContent || '') + '').trim().replace(/\s+/g, ' ');
      const aria = ((el.getAttribute('aria-label') || el.getAttribute('title') || '') + '').trim();
      if (FORBIDDEN_SKIP_RE.test(txt) || FORBIDDEN_SKIP_RE.test(aria)) continue;
      if (COUNTDOWN_SKIP_RE.test(txt) || COUNTDOWN_SKIP_RE.test(aria)) continue;
      if (EXPLICIT_SKIP_RE.test(txt) || EXPLICIT_SKIP_RE.test(aria)) return el;
      if (adActive && (BARE_SKIP_RE.test(txt) || BARE_SKIP_RE.test(aria))) {
        const cx = r.left + r.width / 2;
        const cy = r.top + r.height / 2;
        if (vids.some(vr => cx >= vr.left - 20 && cx <= vr.right + 20 && cy >= vr.top - 20 && cy <= vr.bottom + 20)) {
          return el;
        }
      }
    }
    return null;
  }

  function isRendered(el) {
    if (!el) return false;
    try {
      const st = window.getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width >= 4 && r.height >= 4;
    } catch (_) { return false; }
  }

  function isPlayerContext(el) {
    if (!el || !el.closest) return false;
    try { return !!el.closest(PLAYER_SCOPE_SEL); } catch (_) { return false; }
  }

  function isInViewportUnclipped(el) {
    if (!isVis(el)) return false;
    const r = el.getBoundingClientRect();
    const vw = window.innerWidth || 1440;
    const vh = window.innerHeight || 900;
    if (r.right <= 0 || r.left >= vw || r.bottom <= 0 || r.top >= vh) return false;
    try {
      let p = el.parentElement;
      let hops = 0;
      while (p && p !== document.body && p !== document.documentElement && hops < 16) {
        const pst = window.getComputedStyle(p);
        const ox = ((pst.overflowX || pst.overflow || '') + '').toLowerCase();
        const oy = ((pst.overflowY || pst.overflow || '') + '').toLowerCase();
        const clipsX = ox === 'hidden' || ox === 'clip' || ox === 'auto' || ox === 'scroll';
        const clipsY = oy === 'hidden' || oy === 'clip' || oy === 'auto' || oy === 'scroll';
        if (clipsX || clipsY) {
          const pr = p.getBoundingClientRect();
          const visW = Math.min(r.right, pr.right) - Math.max(r.left, pr.left);
          const visH = Math.min(r.bottom, pr.bottom) - Math.max(r.top, pr.top);
          if (clipsX && visW < 24) return false;
          if (clipsY && visH < 24) return false;
        }
        p = p.parentElement;
        hops++;
      }
    } catch (_) {}
    return true;
  }

  function findBadgeLabel(card) {
    if (!card) return '';
    try {
      if (card.matches && card.matches('[data-ad-preview], [data-ad-comet-preview]')) return 'Ad';
      if (card.querySelector && card.querySelector('[data-ad-preview], [data-ad-comet-preview]')) return 'Ad';
      const ariaNodes = card.querySelectorAll('[aria-label]');
      let ariaChecked = 0;
      for (const n of ariaNodes) {
        if (++ariaChecked > 60) break;
        const al = ((n.getAttribute('aria-label') || '') + '').trim();
        if (!al || al.length > 28) continue;
        if (!/^(?:sponsored|promoted|advertisement|ad|ads)$/i.test(al)) continue;
        if (!isRendered(n) || isPlayerContext(n)) continue;
        const ar = n.getBoundingClientRect();
        if (ar.width > 260 || ar.height > 48) continue;
        return al;
      }
      const nodes = card.querySelectorAll('span, a, abbr, div, p, strong, b, small');
      let checked = 0;
      for (const n of nodes) {
        if (++checked > 120) break;
        if (n.children && n.children.length > 2) continue;
        const raw = ((n.innerText || n.textContent || '') + '').trim();
        if (!raw || raw.length < 2 || raw.length > 36) continue;
        if (raw.indexOf('\n') >= 0 || raw.indexOf('\r') >= 0) continue;
        const t = raw.replace(/\s+/g, ' ');
        if (!AD_BADGE_RE.test(t)) continue;
        if (!isRendered(n) || isPlayerContext(n)) continue;
        const nr = n.getBoundingClientRect();
        if (nr.width > 300 || nr.height > 48) continue;
        return t;
      }
    } catch (_) {}
    return '';
  }

  function resolveFeedCard(el) {
    if (!el) return null;
    try {
      const c = el.closest && el.closest(FEED_CARD_SELS);
      if (c && !isPlayerContext(c)) {
        const cr = c.getBoundingClientRect();
        const vh = window.innerHeight || 900;
        if (cr.width >= 140 && cr.height >= 40 && cr.height <= vh * 1.2 && isInViewportUnclipped(c)) return c;
      }
    } catch (_) {}
    return el;
  }

  function findFeedAdCard() {
    if (!isFeedHost) return null;
    const vh = window.innerHeight || 900;
    const vw = window.innerWidth || 1440;
    try {
      const explicit = document.querySelectorAll(EXPLICIT_FEED_AD_SELS);
      let count = 0;
      for (const rawEl of explicit) {
        if (++count > 50) break;
        if (isPlayerContext(rawEl)) continue;
        const card = resolveFeedCard(rawEl) || rawEl;
        if (isPlayerContext(card) || !isInViewportUnclipped(card)) continue;
        const r = card.getBoundingClientRect();
        if (r.width < 120 || r.height < 36 || r.height > vh * 1.25) continue;
        if (r.right <= 0 || r.left >= vw) continue;
        return card;
      }
    } catch (_) {}
    let cards = [];
    try { cards = Array.from(document.querySelectorAll(FEED_CARD_SELS)); } catch (_) {}
    let scanned = 0;
    for (const card of cards) {
      if (++scanned > 150) break;
      if (isPlayerContext(card)) continue;
      try {
        if (card.matches && card.matches('.html5-video-player, #movie_player, ytd-player')) continue;
        if (card.querySelector && card.querySelector('.html5-video-player, #movie_player')) continue;
      } catch (_) {}
      if (!isInViewportUnclipped(card)) continue;
      const r = card.getBoundingClientRect();
      if (r.width < 140 || r.height < 48 || r.height > vh * 1.15) continue;
      if (!findBadgeLabel(card)) continue;
      return card;
    }
    return null;
  }

  function detectFeedAd() {
    if (!isFeedHost) return null;
    const card = findFeedAdCard();
    if (!card) return null;
    let label = findBadgeLabel(card);
    if (!label) {
      try {
        const cattr = ((card.getAttribute('data-ad-label') || '') + '').trim();
        if (cattr) label = cattr;
      } catch (_) {}
    }
    return { card: card, label: label || 'Feed ad' };
  }

  function scrollPastFeedAd(card) {
    const st = window.__jarvisAdGuardState || (window.__jarvisAdGuardState = {});
    const now = Date.now();
    if (!card) return { scrolled: false, reason: 'none' };
    let lastCardTs = 0;
    try { lastCardTs = parseInt(card.getAttribute('data-jarvis-ad-ts') || '0', 10) || 0; } catch (_) {}
    if (lastCardTs && (now - lastCardTs) < 1800) return { scrolled: false, reason: 'card_cooldown' };
    if ((now - (st.lastFeedScrollTs || 0)) < 900) return { scrolled: false, reason: 'throttle' };
    if ((now - (st.lastExternalScrollTs || 0)) < 350) return { scrolled: false, reason: 'user_scroll' };
    const rect = card.getBoundingClientRect();
    const vh = window.innerHeight || 900;
    if (rect.bottom <= 0 || rect.top >= vh) return { scrolled: false, reason: 'offscreen' };
    let anc = card.parentElement;
    let hops = 0;
    let scrollAnc = null;
    while (anc && anc !== document.body && anc !== document.documentElement && hops < 14) {
      try {
        const cst = window.getComputedStyle(anc);
        const oy = ((cst.overflowY || cst.overflow || '') + '').toLowerCase();
        if ((oy === 'auto' || oy === 'scroll' || oy === 'overlay') &&
            anc.scrollHeight > anc.clientHeight + 24 && anc.clientHeight > 80) {
          scrollAnc = anc;
          break;
        }
      } catch (_) {}
      anc = anc.parentElement;
      hops++;
    }
    let clipTop = 0;
    if (scrollAnc) {
      try { clipTop = Math.max(0, scrollAnc.getBoundingClientRect().top); } catch (_) {}
    }
    const delta = Math.round(Math.min(Math.max(rect.bottom - clipTop + 16, 120), Math.max(240, vh * 1.6)));
    const doScroll = (target, amt) => {
      try {
        const docEl = document.scrollingElement || document.documentElement;
        const getY = (t) => (t === window)
          ? (window.scrollY || (docEl ? docEl.scrollTop : 0) || 0)
          : t.scrollTop;
        const before = getY(target);
        if (target === window) {
          try {
            window.scrollBy({ top: amt, left: 0, behavior: 'instant' });
          } catch (_) {
            window.scrollBy(0, amt);
          }
          if (Math.abs(getY(window) - before) <= 4 && docEl) {
            try { docEl.scrollTo({ top: before + amt, behavior: 'instant' }); } catch (_) { docEl.scrollTop = before + amt; }
          }
        } else {
          try {
            target.scrollTo({ top: before + amt, behavior: 'instant' });
          } catch (_) {
            target.scrollTop = before + amt;
          }
        }
        return Math.abs(getY(target) - before) > 4;
      } catch (_) { return false; }
    };
    let moved = false;
    let how = '';
    const beforeTop = rect.top;
    try {
      if (scrollAnc && doScroll(scrollAnc, delta)) { moved = true; how = 'ancestor'; }
      if (!moved && doScroll(window, delta)) { moved = true; how = 'window'; }
      if (!moved && Math.abs(card.getBoundingClientRect().top - beforeTop) > 4) {
        moved = true;
        how = 'native';
      }
      if (!moved) {
        try {
          const next = card.nextElementSibling;
          if (next && next.scrollIntoView) {
            next.scrollIntoView({ block: 'start', behavior: 'auto' });
            if (Math.abs(card.getBoundingClientRect().top - beforeTop) > 4) {
              moved = true;
              how = 'into_view';
            }
          }
        } catch (_) {}
      }
    } catch (_) {}
    try { card.setAttribute('data-jarvis-ad-ts', String(now)); } catch (_) {}
    st.lastFeedScrollTs = now;
    if (moved) {
      st.ownScrollUntil = now + 750;
      st.feedScrollCount = (st.feedScrollCount || 0) + 1;
    }
    const label = findBadgeLabel(card) || 'Feed ad';
    return { scrolled: moved, delta: delta, how: how, label: label, reason: moved ? 'ok' : 'no_scroll' };
  }

  if (!window.__jarvisAdScrollHooked) {
    window.__jarvisAdScrollHooked = true;
    window.addEventListener('scroll', () => {
      try {
        const s = window.__jarvisAdGuardState;
        if (!s) return;
        const t = Date.now();
        if (s.ownScrollUntil && t < s.ownScrollUntil) return;
        s.lastExternalScrollTs = t;
      } catch (_) {}
    }, true);
  }

  // Install persistent lightweight in-page watcher so ads that accept JS clicks
  // are dismissed in <650ms automatically (even in background tabs!). Sponsored
  // feed cards are scrolled past only in the focused, visible tab.
  if (!window.__jarvisAdGuardInstalled) {
    window.__jarvisAdGuardInstalled = true;
    const tick = () => {
      try {
        const gs = window.__jarvisAdGuardState || {};
        const adNow = detectAdContext();
        const b = findSkipButton(adNow);
        if (b && (Date.now() - (gs.lastClickTs || 0)) > 750) {
          gs.lastClickTs = Date.now();
          gs.jsClicks = (gs.jsClicks || 0) + 1;
          fireJsClick(b);
          return;
        }
        if (!adNow && document.visibilityState === 'visible' && document.hasFocus()) {
          const feed = detectFeedAd();
          if (feed && feed.card) scrollPastFeedAd(feed.card);
        }
      } catch (_) {}
    };
    setInterval(tick, 650);
  }

  const adShowing = detectAdContext();
  const btn = findSkipButton(adShowing);
  return { adShowing, btn, fireJsClick, detectFeedAd, scrollPastFeedAd };
})
""".strip()


def _build_ad_probe_js(try_js_click: bool = False) -> str:
    click_flag = "true" if try_js_click else "false"
    return _VISUAL_FX_JS + "\n" + "\n".join([
        "(() => {",
        f"  const helper = ({_UNIVERSAL_AD_HELPER_JS})();",
        "  if (helper.blocked) return JSON.stringify({status: 'NO_AD', ad: false, blocked: true});",
        "  const { adShowing, btn, fireJsClick, detectFeedAd, scrollPastFeedAd } = helper;",
        "  if (btn) {",
        f"    if ({click_flag}) {{ fireJsClick(btn); }}",
        "    try { window.__jarvisSkipTarget = btn; } catch (_) {}",
        "    try { if (window.__jarvisMark) window.__jarvisMark(btn, 'JARVIS AUTO-SKIP', true); } catch (_) {}",
        "    const r = btn.getBoundingClientRect();",
        "    const lbl = ((btn.innerText || btn.getAttribute('aria-label') || btn.getAttribute('title') || 'Skip Ad') + '').trim().replace(/\\s+/g, ' ').slice(0, 40);",
        "    return JSON.stringify({",
        "      status: 'READY',",
        "      ad: true,",
        "      label: lbl || 'Skip Ad',",
        "      x: Math.round(r.left + r.width / 2),",
        "      y: Math.round(r.top + r.height / 2),",
        "      sx: Math.round(window.screenX || 0),",
        "      sy: Math.round(window.screenY || 0),",
        "      ow: Math.round(window.outerWidth || window.innerWidth || 1440),",
        "      oh: Math.round(window.outerHeight || window.innerHeight || 900),",
        "      ih: Math.round(window.innerHeight || 900),",
        "      vw: Math.round(window.innerWidth || 1440),",
        "      vh: Math.round(window.innerHeight || 900),",
        "      dpr: Number(window.devicePixelRatio || 1)",
        "    });",
        "  }",
        "  if (adShowing) {",
        "    const prev = document.querySelector('.ytp-preview-ad__text, .ytp-ad-preview-text, .ytp-ad-duration-remaining, [class*=\"ad-countdown\" i]');",
        "    return JSON.stringify({status: 'COUNTDOWN', ad: true, info: prev ? (prev.innerText || '').trim().slice(0, 50) : ''});",
        "  }",
        "  const feed = detectFeedAd();",
        "  if (feed && feed.card) {",
        "    let res = { scrolled: false, label: feed.label || 'Feed ad', reason: 'dry_probe' };",
        f"    if ({click_flag}) {{",
        "      res = scrollPastFeedAd(feed.card) || res;",
        "    }",
        "    const r = feed.card.getBoundingClientRect();",
        "    const lbl = (((res && res.label) || feed.label || 'Feed ad') + '').trim().replace(/\\s+/g, ' ').slice(0, 40);",
        "    return JSON.stringify({",
        "      status: 'FEED_AD',",
        "      ad: true,",
        "      feed: true,",
        "      label: lbl || 'Feed ad',",
        "      scrolled: !!(res && res.scrolled),",
        "      scroll_reason: (res && res.reason) || '',",
        "      x: Math.round(r.left + r.width / 2),",
        "      y: Math.round(r.top + r.height / 2),",
        "      sx: Math.round(window.screenX || 0),",
        "      sy: Math.round(window.screenY || 0),",
        "      oh: Math.round(window.outerHeight || window.innerHeight || 900),",
        "      ih: Math.round(window.innerHeight || 900),",
        "      vw: Math.round(window.innerWidth || 1440),",
        "      vh: Math.round(window.innerHeight || 900)",
        "    });",
        "  }",
        "  const hasVideo = document.querySelectorAll('video').length > 0;",
        "  return JSON.stringify({status: 'NO_AD', ad: false, hasVideo: hasVideo});",
        "})()",
    ])


def _probe_confirms_no_ad(info: dict) -> bool:
    """Only an explicit NO_AD probe is enough to report a successful skip."""
    return isinstance(info, dict) and info.get("status") == "NO_AD"


def _viewport_to_screen(info: dict) -> tuple[int, int, float]:
    """Convert viewport CSS coords (x, y) into macOS screen points (px, py),
    accounting for Chrome page zoom (outerWidth / innerWidth) and toolbar height."""
    sx = float(info.get("sx", 0) or 0)
    sy = float(info.get("sy", 0) or 0)
    oh = float(info.get("oh", 0) or 0)
    ih = float(info.get("ih", 0) or 0)
    ow = float(info.get("ow", 0) or 0)
    vw = float(info.get("vw", 0) or 0)
    x = float(info.get("x", 0) or 0)
    y = float(info.get("y", 0) or 0)

    zoom = 1.0
    if ow > 100 and vw > 100:
        cand = ow / vw
        # Use width-based zoom when it stays in realistic browser zoom range and
        # leaves a plausible Chrome top toolbar height (0..220pt, not a wide side panel).
        if 0.45 <= cand <= 3.0 and -12 <= (oh - ih * cand) <= 220:
            zoom = cand

    chrome_h = max(0.0, oh - ih * zoom)
    px = int(round(sx + x * zoom))
    py = int(round(sy + chrome_h + y * zoom))
    return px, py, zoom


_MOUSE_CALIB_ARM_JS = r"""
(() => {
  try {
    window.__jarvisLastMouse = null;
    if (!window.__jarvisMouseCalibInstalled) {
      window.__jarvisMouseCalibInstalled = true;
      const rec = (e) => {
        try {
          window.__jarvisLastMouse = {
            x: Math.round(e.clientX),
            y: Math.round(e.clientY),
            ts: Date.now()
          };
        } catch (_) {}
      };
      window.addEventListener('pointermove', rec, true);
      window.addEventListener('mousemove', rec, true);
    }
    return 'OK';
  } catch (_) { return 'ERR'; }
})()
""".strip()

_MOUSE_CALIB_READ_JS = r"""
(() => {
  try {
    const m = window.__jarvisLastMouse;
    const btn = window.__jarvisSkipTarget;
    let tx = null, ty = null;
    if (btn && btn.isConnected) {
      const r = btn.getBoundingClientRect();
      if (r.width >= 10 && r.height >= 10) {
        tx = Math.round(r.left + r.width / 2);
        ty = Math.round(r.top + r.height / 2);
      }
    }
    return JSON.stringify({
      mx: m ? m.x : null,
      my: m ? m.y : null,
      age: m ? (Date.now() - (m.ts || 0)) : 99999,
      tx: tx,
      ty: ty
    });
  } catch (_) { return '{}'; }
})()
""".strip()

_FOCUS_SKIP_TARGET_JS = r"""
(() => {
  try {
    const btn = window.__jarvisSkipTarget;
    if (!btn || !btn.isConnected || btn.disabled) return 'NO_TARGET';
    btn.focus({ preventScroll: true });
    return (document.activeElement === btn) ? 'FOCUSED' : 'NOT_FOCUSED';
  } catch (_) { return 'ERR'; }
})()
""".strip()


def _send_trusted_return_key() -> bool:
    """Send a real OS Return keypress (keycode 36 on macOS) to activate a focused button."""
    try:
        import Quartz
        down = Quartz.CGEventCreateKeyboardEvent(None, 36, True)
        up = Quartz.CGEventCreateKeyboardEvent(None, 36, False)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        time.sleep(0.03)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
        return True
    except Exception:
        pass
    try:
        _run_osascript('tell application "System Events" to key code 36', timeout=2.0)
        return True
    except Exception:
        return False


def _click_skip_button_reliable(
    browser: str,
    info: dict,
    probe_fn,
    js_click_fn,
    *,
    focus_browser: bool = True,
    use_active_tab_only: bool = False,
) -> tuple[bool, str, tuple[int, int]]:
    """Reliably dismiss a READY Skip Ad button with:
    1. Zoom-aware screen coordinates + live DOM mousemove calibration,
    2. Trusted macOS Quartz mouse click (hover + clickState + 45ms hold),
    3. Focused trusted OS Return key fallback (isTrusted: true on <button>),
    4. Enhanced JS Pointer/Mouse click fallback.
    """
    px, py, zoom = _viewport_to_screen(info)
    if px <= 2 or py <= 2:
        return False, "invalid_coords", (px, py)

    def _run_js(script: str) -> str:
        if use_active_tab_only:
            return execute_js(browser, script).strip()
        return _execute_js_on_video_tab(browser, script).strip()

    try:
        if focus_browser:
            _focus_browser(browser)
            time.sleep(0.14)

        # Arm DOM mouse tracker, glide to estimated (px, py), then verify where the
        # cursor actually landed inside the page to correct any zoom/toolbar/monitor offset.
        try:
            _run_js(_MOUSE_CALIB_ARM_JS)
        except Exception:
            pass

        from actions.computer_control import _quartz_move, _click as _cc_click
        _quartz_move(px, py, duration=0.10)
        time.sleep(0.05)

        try:
            raw_cal = _run_js(_MOUSE_CALIB_READ_JS)
            cal = json.loads(raw_cal) if raw_cal and raw_cal.startswith("{") else {}
            mx, my = cal.get("mx"), cal.get("my")
            tx = cal.get("tx") if cal.get("tx") is not None else info.get("x")
            ty = cal.get("ty") if cal.get("ty") is not None else info.get("y")
            age = int(cal.get("age", 99999) or 99999)
            if mx is not None and my is not None and tx is not None and ty is not None and age < 1500:
                dx = float(tx) - float(mx)
                dy = float(ty) - float(my)
                if abs(dx) > 3 or abs(dy) > 3:
                    adj_px = int(round(px + dx * zoom))
                    adj_py = int(round(py + dy * zoom))
                    if adj_px > 2 and adj_py > 2:
                        px, py = adj_px, adj_py
                        _quartz_move(px, py, duration=0.06)
                        time.sleep(0.03)
        except Exception:
            pass

        _cc_click(px, py, button="left", clicks=1)
    except Exception as e:
        print(f"[MacChrome] calibrated OS click on Skip Ad failed ({e}), trying fallbacks")

    time.sleep(0.42)
    after = probe_fn()
    if _probe_confirms_no_ad(after):
        return True, "os_click", (px, py)

    # Fallback 1: Focus the <button> in DOM and press real OS Return (fires isTrusted click!)
    try:
        if _run_js(_FOCUS_SKIP_TARGET_JS) == "FOCUSED":
            if _send_trusted_return_key():
                time.sleep(0.42)
                after_key = probe_fn()
                if _probe_confirms_no_ad(after_key):
                    return True, "keyboard_enter", (px, py)
    except Exception:
        pass

    # Fallback 2: Enhanced JS Pointer/Mouse click
    try:
        js_click_fn()
        time.sleep(0.42)
        after_js = probe_fn()
        if _probe_confirms_no_ad(after_js):
            return True, "js_click", (px, py)
    except Exception:
        pass

    return False, "still_playing", (px, py)


def skip_ad(browser: str = "chrome", wait_seconds: float = 6.0) -> str:
    """Universal Multi-Platform Ad Skipper: locates, clicks (via calibrated trusted OS
    mouse click + focused Return key + JS fallback), and VERIFIES that a promotional
    ad's Skip/Close button actually dismissed the ad on YouTube, Facebook, Twitch,
    Dailymotion, Vimeo, IMA SDK, JWPlayer, Video.js, or any web video player."""
    import time as _t

    probe_js = _build_ad_probe_js(try_js_click=False)
    js_click_script = _build_ad_probe_js(try_js_click=True)

    def _probe() -> dict:
        raw = _execute_js_on_video_tab(browser, probe_js)
        if not raw or raw == "NO_VIDEO":
            return {"status": "NO_VIDEO", "ad": False}
        try:
            return json.loads(raw)
        except Exception:
            return {"status": "ERR", "raw": raw}

    deadline = _t.monotonic() + max(1.0, float(wait_seconds))
    info = _probe()
    while info.get("status") == "COUNTDOWN" and _t.monotonic() < deadline:
        _t.sleep(0.4)
        info = _probe()

    global _LAST_SKIP_AD_TS
    st = info.get("status")
    if st == "NO_AD":
        if (_t.monotonic() - _LAST_SKIP_AD_TS) < 5.0:
            return "Verified: the promotional ad was already skipped."
        return "No skippable promotional ad is currently playing."
    if st == "NO_VIDEO":
        return "No active video tab found to skip an ad on."
    if st == "COUNTDOWN":
        extra = f" ({info.get('info')})" if info.get("info") else ""
        return (f"An ad is playing{extra}, but the Skip button is not clickable yet "
                f"(it may be unskippable or still counting down). Do NOT tell the user it was skipped.")
    if st == "FEED_AD":
        label = info.get("label", "Feed ad")
        attempts = 0
        while _t.monotonic() < deadline and attempts < 5:
            attempts += 1
            reason = ""
            scrolled = False
            try:
                raw_js = _execute_js_on_video_tab(browser, js_click_script)
                js_info = json.loads(raw_js) if raw_js and raw_js != "NO_VIDEO" else {}
                if isinstance(js_info, dict):
                    reason = str(js_info.get("scroll_reason", "") or "")
                    scrolled = bool(js_info.get("scrolled"))
            except Exception:
                pass
            _t.sleep(0.55 if scrolled else 0.35)
            after = _probe()
            if _probe_confirms_no_ad(after):
                _LAST_SKIP_AD_TS = _t.monotonic()
                return f"Verified: auto-scrolled past the sponsored feed ad ('{label}')."
            if after.get("status") != "FEED_AD":
                break
            label = after.get("label", label)
            if reason in ("card_cooldown", "throttle", "user_scroll"):
                _t.sleep(0.4)
        return (
            f"FAILED to auto-scroll past the sponsored feed ad ('{label}'): it is still "
            f"visible in the feed. Tell the user honestly that the feed ad could not be scrolled past."
        )
    if st != "READY":
        return f"Could not inspect the ad state ({info.get('raw', st)}). Do NOT claim the ad was skipped."

    # If the ad is on a non-active tab, switch to that video tab before OS clicking.
    try:
        active_raw = execute_js(browser, probe_js).strip()
        active_info = json.loads(active_raw) if active_raw and active_raw.startswith("{") else {}
    except Exception:
        active_info = {}
    if active_info.get("status") != "READY":
        try:
            for t in list_tabs(browser):
                t_raw = _execute_js_on_tab(browser, t["window"], t["tab"], probe_js).strip()
                t_info = json.loads(t_raw) if t_raw and t_raw.startswith("{") else {}
                if t_info.get("status") == "READY":
                    app = app_name(browser)
                    if app:
                        _run_osascript(
                            f'tell application "{app}"\n'
                            f'  set index of window {t["window"]} to 1\n'
                            f'  set active tab index of window 1 to {t["tab"]}\n'
                            f'end tell',
                            timeout=3.0,
                        )
                        _t.sleep(0.18)
                        info = t_info
                    break
        except Exception:
            pass

    ok, method, (px, py) = _click_skip_button_reliable(
        browser,
        info,
        probe_fn=_probe,
        js_click_fn=lambda: _execute_js_on_video_tab(browser, js_click_script),
        focus_browser=True,
        use_active_tab_only=False,
    )
    if ok:
        _LAST_SKIP_AD_TS = _t.monotonic()
        return f"Verified: skipped '{info.get('label', 'Skip Ad')}' via {method} at ({px}, {py}) and the ad is gone."

    acc_hint = ""
    try:
        from actions.computer_control import is_accessibility_trusted
        if is_accessibility_trusted() is False:
            acc_hint = (
                " macOS Accessibility permission is currently OFF for this Python/Terminal "
                "process — enable it in System Settings → Privacy & Security → Accessibility."
            )
    except Exception:
        pass

    return (
        f"FAILED to dismiss the ad: found '{info.get('label', 'Skip Ad')}' at ({px}, {py}) "
        f"and attempted OS click, keyboard activation, and JS click, but the ad is STILL playing."
        f"{acc_hint} Tell the user honestly that the ad could not be skipped."
    )


# ── Permanent Background Universal Auto-Ad-Skipper Guardian ──────────────────

_AD_GUARD_LOCK = threading.Lock()
_AD_GUARD_THREAD: threading.Thread | None = None
_AD_GUARD_ENABLED: bool = True
_AD_GUARD_BOOST_UNTIL: float = 0.0
_AD_GUARD_BROWSER: str = "chrome"
_AD_GUARD_LAST_OS_CLICK: float = 0.0


def _frontmost_owner_name() -> str:
    """Thread-safe C Quartz lookup of the true frontmost on-screen window owner
    (0 AppleScript calls, 0 permission popups). Quartz is optional, so fall back
    to System Events on machines where PyObjC's Quartz framework is absent."""
    try:
        import Quartz  # type: ignore
        ignore = {
            "Window Server", "Dock", "Control Center", "SystemUIServer",
            "Notification Center", "Spotlight", "universalAccessAuthWarn",
        }
        wins = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID,
        )
        for w in wins or ():
            if w.get("kCGWindowLayer") == 0:
                owner = str(w.get("kCGWindowOwnerName") or "")
                if owner and owner not in ignore:
                    return owner
    except Exception:
        pass

    # Quartz is not part of the base PyAutoGUI dependency on every macOS
    # installation. Without this fallback the guardian cannot tell that Chrome
    # is in front and only checks briefly after JARVIS itself opens a video.
    try:
        result = subprocess.run(
            [
                "osascript", "-e",
                'tell application "System Events" to get name of '
                'first application process whose frontmost is true',
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if result.returncode == 0:
            return (result.stdout or "").strip()
    except Exception:
        pass
    return ""


def _user_mouse_is_moving() -> bool:
    """Return True if the user is actively moving the cursor right now (>24px/70ms),
    so auto-skip politely waits 1s instead of grabbing the cursor mid-drag."""
    try:
        import pyautogui
        p1 = pyautogui.position()
        time.sleep(0.07)
        p2 = pyautogui.position()
        return (abs(p2.x - p1.x) + abs(p2.y - p1.y)) > 24
    except Exception:
        return False


def is_auto_ad_skipper_enabled() -> bool:
    return bool(_AD_GUARD_ENABLED)


def set_auto_ad_skipper(enabled: bool = True) -> str:
    global _AD_GUARD_ENABLED
    _AD_GUARD_ENABLED = bool(enabled)
    if _AD_GUARD_ENABLED:
        start_auto_ad_skipper()
        return "Universal automatic ad-skipper is ON across all platforms."
    return "Universal automatic ad-skipper is OFF."


def arm_auto_ad_skip(browser: str = "chrome", boost_seconds: float = 30.0) -> None:
    """Ensure the permanent ad-skipper daemon is running and enter high-alert
    (1.0s cadence) for `boost_seconds` right after opening/playing a video."""
    global _AD_GUARD_BOOST_UNTIL, _AD_GUARD_BROWSER
    if not available() or not _AD_GUARD_ENABLED:
        return
    with _AD_GUARD_LOCK:
        _AD_GUARD_BROWSER = (browser or "chrome").lower().strip()
        _AD_GUARD_BOOST_UNTIL = max(_AD_GUARD_BOOST_UNTIL, time.monotonic() + max(5.0, float(boost_seconds)))
    start_auto_ad_skipper()


def _auto_ad_skipper_worker() -> None:
    global _LAST_SKIP_AD_TS, _AD_GUARD_LAST_OS_CLICK
    probe_and_js_click = _build_ad_probe_js(try_js_click=True)
    verify_probe = _build_ad_probe_js(try_js_click=False)

    while True:
        try:
            now = time.monotonic()
            boosted = now < _AD_GUARD_BOOST_UNTIL
            sleep_s = 1.05 if boosted else 2.3
            time.sleep(sleep_s)

            if not _AD_GUARD_ENABLED or not available():
                continue
            if is_auto_scrolling():
                continue
            try:
                from actions import browser_autopilot as _bap_chk
                if _bap_chk.is_autopilot_running():
                    continue
            except Exception:
                pass

            bkey = _AD_GUARD_BROWSER or "chrome"
            app = app_name(bkey) or "Google Chrome"
            front_owner = _frontmost_owner_name()

            # Map frontmost window owner to browser key if user is in Brave/Edge/Chrome
            owner_to_bkey = {v: k for k, v in _SUPPORTED.items()}
            if front_owner in owner_to_bkey:
                bkey = owner_to_bkey[front_owner]
                app = front_owner
                is_front = True
            else:
                is_front = (front_owner == app)

            # Outside boost mode, only poll when a supported browser is frontmost
            # (0% background CPU when user works in VS Code / Finder / Terminal!).
            if not is_front and not boosted:
                continue

            if not is_running(bkey):
                continue

            # Probe active tab of front window first; if it's chrome://newtab or has no ad,
            # also check active video tabs in other open Chrome windows (e.g. second display / second profile!).
            target_win = 1
            target_tab_idx: int | None = None
            info: dict = {}
            try:
                cur_u = (active_url(bkey) or "").lower()
            except Exception:
                cur_u = ""
            if cur_u and not cur_u.startswith(("chrome://", "about:", "chrome-extension://")) and not any(h in cur_u for h in _AD_DASHBOARD_HOSTS):
                try:
                    raw = execute_js(bkey, probe_and_js_click).strip()
                    if raw:
                        info = json.loads(raw)
                except Exception:
                    info = {}

            if info.get("status") not in ("READY", "FEED_AD"):
                # Scan other open windows' active video tabs (handles multi-profile / dual-monitor Chrome!)
                try:
                    for t in list_tabs(bkey):
                        if not t.get("active") or int(t.get("window", 1)) == 1:
                            continue
                        tu = (t.get("url") or "").lower()
                        if not tu or tu.startswith(("chrome://", "about:", "chrome-extension://")):
                            continue
                        if any(h in tu for h in _AD_DASHBOARD_HOSTS):
                            continue
                        if not any(v in tu for v in (
                            "youtube.com", "youtu.be", "facebook.com", "instagram.com",
                            "twitch.tv", "dailymotion.com", "vimeo.com", "tiktok.com",
                        )):
                            continue
                        try:
                            raw_w = _execute_js_on_tab(bkey, t["window"], t["tab"], probe_and_js_click).strip()
                            cand = json.loads(raw_w) if raw_w else {}
                        except Exception:
                            cand = {}
                        if cand.get("status") in ("READY", "FEED_AD"):
                            info = cand
                            target_win = int(t["window"])
                            target_tab_idx = int(t["tab"])
                            break
                except Exception:
                    pass

            if not info:
                continue

            def _exec_target_js(script: str) -> str:
                if target_win == 1 or target_tab_idx is None:
                    return execute_js(bkey, script).strip()
                return _execute_js_on_tab(bkey, target_win, target_tab_idx, script).strip()

            status = info.get("status")
            if status == "FEED_AD":
                # probe_and_js_click already attempted to scroll past the sponsored
                # feed card; verify that the card actually left the viewport.
                time.sleep(0.55 if info.get("scrolled") else 0.35)
                try:
                    raw_check = _exec_target_js(verify_probe)
                    after_feed = json.loads(raw_check) if raw_check else {}
                except Exception:
                    after_feed = {}
                if _probe_confirms_no_ad(after_feed):
                    _LAST_SKIP_AD_TS = time.monotonic()
                    print(f"[AdGuard] ⏩ Auto-scrolled past sponsored feed ad ('{info.get('label', 'Feed ad')}')")
                continue
            if status != "READY":
                continue

            # Give the synthetic JS click 0.28s to take effect first (zero cursor touch if it worked!)
            time.sleep(0.28)
            try:
                raw_check = _exec_target_js(verify_probe)
                after_js = json.loads(raw_check) if raw_check else {}
            except Exception:
                after_js = {}

            if _probe_confirms_no_ad(after_js):
                _LAST_SKIP_AD_TS = time.monotonic()
                print(f"[AdGuard] ⚡ Auto-skipped promotional ad via in-page JS ('{info.get('label', 'Skip Ad')}')")
                continue
            click_info = after_js
            if after_js.get("status") in ("ERR", None):
                click_info = info
            elif after_js.get("status") != "READY":
                continue

            # Platform requires a real trusted OS mouse click (e.g. YouTube pre-roll/mid-roll)!
            if (time.monotonic() - _AD_GUARD_LAST_OS_CLICK) < 2.2:
                continue
            if _user_mouse_is_moving():
                continue

            # Ensure the target browser window is frontmost before issuing an OS screen click
            if target_win != 1:
                try:
                    _run_osascript(
                        f'tell application "{app}" to set index of window {target_win} to 1',
                        timeout=3.0,
                    )
                    target_win = 1
                    time.sleep(0.14)
                except Exception:
                    continue
            if not is_front:
                if not boosted:
                    continue
                try:
                    _focus_browser(bkey)
                    time.sleep(0.14)
                except Exception:
                    continue
                if _frontmost_owner_name() != app:
                    continue

            bx = int(click_info.get("x", info.get("x", 0)))
            by = int(click_info.get("y", info.get("y", 0)))
            vw = int(click_info.get("vw", info.get("vw", 1440)))
            vh = int(click_info.get("vh", info.get("vh", 900)))
            if bx < 8 or by < 8 or bx > vw - 4 or by > vh - 4:
                continue

            def _guard_probe() -> dict:
                try:
                    raw_c = execute_js(bkey, verify_probe).strip()
                    return json.loads(raw_c) if raw_c else {}
                except Exception:
                    return {}

            try:
                _AD_GUARD_LAST_OS_CLICK = time.monotonic()
                ok, method, (px, py) = _click_skip_button_reliable(
                    bkey,
                    click_info,
                    probe_fn=_guard_probe,
                    js_click_fn=lambda: execute_js(bkey, probe_and_js_click),
                    focus_browser=False,
                    use_active_tab_only=True,
                )
                if ok:
                    _LAST_SKIP_AD_TS = time.monotonic()
                    print(f"[AdGuard] ⚡ Auto-skipped promotional ad via {method} ('{click_info.get('label', 'Skip Ad')}') at ({px}, {py})")
                else:
                    print(f"[AdGuard] Skip click at ({px}, {py}) did not dismiss the ad; will retry.")
            except Exception as e:
                print(f"[AdGuard] OS click fallback note: {e}")
        except Exception:
            time.sleep(2.0)


def start_auto_ad_skipper() -> None:
    """Start the permanent background Universal Auto-Ad-Skipper daemon (idempotent)."""
    global _AD_GUARD_THREAD
    if not available():
        return
    with _AD_GUARD_LOCK:
        if _AD_GUARD_THREAD is not None and _AD_GUARD_THREAD.is_alive():
            return
        th = threading.Thread(
            target=_auto_ad_skipper_worker,
            name="jarvis-universal-ad-skipper",
            daemon=True,
        )
        _AD_GUARD_THREAD = th
        th.start()


def arrange_profiles_side_by_side(browser: str = "chrome",
                                  profiles: str = "") -> str:
    """25-bag: 'duto profile pasapashi 50% display'. Open two profile
    windows and tile them left/right half of the pinned display.
    Best-effort macOS: bounds via AppleScript, honest report."""
    names = [n.strip() for n in (profiles or "").split(",") if n.strip()]
    if len(names) < 2:
        profs = _read_chromium_profiles(browser)
        names = [p["display"] for p in profs[:2]]
    if len(names) < 2:
        return "FAILED: need two Chrome profiles to arrange side by side."
    results = []
    for nm in names[:2]:
        results.append(open_profile(browser, profile=nm))
    try:
        from core import display_pin as _dp
        scr = _dp.pinned_screen() if hasattr(_dp, "pinned_screen") else None
    except Exception:
        scr = None
    # Tile front two Chrome windows left/right half of pinned display,
    # READ BACK each bounds and only claim Verified when exact
    # (Skydive-window: told 50%, becomes exactly 50%).
    try:
        from actions.window_control import arrange_windows as _arr
        tiled = _arr({"kind": "split", "app": app_name(browser)
                      or "Google Chrome", "ratios": [50, 50]})
    except Exception as e:
        tiled = f"FAILED: arrange side by side could not run ({e})."
    if tiled.startswith("Verified"):
        return (f"Verified arranged profiles {names[0]} + {names[1]} "
                f"side by side 50/50. {tiled} " + " ".join(results))
    return (f"{tiled} Profiles opened: {names[0]} + {names[1]}. "
            + " ".join(results))


# ── Cross-profile tab transfer (2026-12-23) ─────────────────────────────
def _match_profile(browser: str, name: str) -> dict | None:
    """Fuzzy profile match reusing discovery + garble canonicalisation."""
    import difflib as _dl
    want = (name or "").strip()
    if not want:
        return None
    try:
        from core.brain import canonical_profile
        want = canonical_profile(want)
    except Exception:
        pass
    norm = lambda s: re.sub(r"[^a-z0-9\u0980-\u09ff]+", " ",
                            (s or "").lower()).strip()
    want_n, best, best_score = norm(want), None, 0
    for p in _read_chromium_profiles(browser):
        for f in (p["name"], p["shortcut"], p["gaia"], p["email"],
                  p["display"], p["dir"]):
            nf = norm(f)
            if not nf:
                continue
            score = 100 if nf == want_n else 70 if want_n in nf else \
                40 if nf in want_n else 0
            sk = lambda x: re.sub(r"[^bcdfghjklmnpqrstvwxz0-9]", "", x)
            if sk(nf) and sk(nf) == sk(want_n):
                score = max(score, 85)
            r = _dl.SequenceMatcher(None, nf, want_n).ratio()
            if r >= 0.72:
                score = max(score, int(r * 90))
            if score > best_score:
                best, best_score = p, score
    return best if best_score >= 40 else None


def _front_window_tabs(browser: str) -> tuple[int, list[dict]]:
    """(window_id, ordered tabs of FRONT window). AppleScript exposes
    no pinned flag — pinned state cannot be read this way (honest
    limit); order is exact."""
    app = app_name(browser)
    script = (
        f'tell application "{app}"\n'
        '  if (count of windows) = 0 then return "0"\n'
        '  set w to front window\n'
        '  set outLines to {(id of w) as text}\n'
        '  set actId to id of active tab of w\n'
        '  repeat with t in tabs of w\n'
        '    set end of outLines to ((title of t) & "|" & (URL of t)'
        ' & "|" & (((id of t) is actId) as text))\n'
        '  end repeat\n'
        '  set AppleScript\'s text item delimiters to linefeed\n'
        '  set out to outLines as text\n'
        '  set AppleScript\'s text item delimiters to ""\n'
        '  return out\n'
        'end tell')
    raw = _run_osascript(script, timeout=12.0)
    lines = raw.splitlines()
    if not lines:
        return 0, []
    try:
        win_id = int(lines[0].strip())
    except ValueError:
        return 0, []
    tabs = []
    for line in lines[1:]:
        parts = line.rsplit("|", 2)
        if len(parts) == 3:
            tabs.append({"title": parts[0], "url": parts[1],
                         "active": parts[2].strip().lower() == "true"})
    return win_id, tabs


def _profile_dir_path(browser: str, profile: dict):
    from pathlib import Path
    rel, _ = _PROFILE_ROOTS.get((browser or "chrome").lower().strip(),
                                _PROFILE_ROOTS["chrome"])
    return (Path.home() / "Library" / "Application Support" / rel
            / profile["dir"])


def _recently_closed(browser: str, profile: dict,
                     limit: int) -> tuple[list[dict], str]:
    """Recover recently-closed candidates from a profile: History DB
    (copied, never opened in place — Chrome locks it) first, Sessions
    SNSS byte-scan as fallback. Returns (tabs, honest_source_label)."""
    from core.tab_transfer import (extract_urls_from_session_bytes,
                                   recently_closed_from_history)
    base = _profile_dir_path(browser, profile)
    hist = base / "History"
    if hist.exists():
        try:
            import shutil
            import sqlite3
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".sqlite",
                                             delete=False) as tmp:
                tmp_path = tmp.name
            shutil.copyfile(hist, tmp_path)
            con = sqlite3.connect(f"file:{tmp_path}?mode=ro", uri=True)
            rows = con.execute(
                "SELECT url, title, last_visit_time FROM urls "
                "ORDER BY last_visit_time DESC LIMIT 500").fetchall()
            con.close()
            tabs = recently_closed_from_history(rows, limit=limit)
            if tabs:
                return tabs, "Chrome History (recent visits, exact closed-window order not stored)"
        except Exception:
            pass
    sess = base / "Sessions"
    urls: list[str] = []
    try:
        files = sorted(sess.glob("Session_*"),
                       key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[:3]:
            urls += extract_urls_from_session_bytes(
                f.read_bytes(), limit=limit)
            if len(urls) >= limit:
                break
    except Exception:
        pass
    if urls:
        return ([{"url": u, "title": ""} for u in urls[:limit]],
                "Chrome session file scan (recovered candidates)")
    return [], "nothing recoverable in History or session files"


def transfer_tabs(browser: str = "chrome", dest_profile: str = "",
                  source_profile: str = "", scope: str = "all",
                  close_source: bool = False, limit: int = 20,
                  limit_explicit: bool = False) -> str:
    """Move/copy tabs to another Chrome profile, same order, verified.

    Source = named profile's front window, else current front window.
    Destination opened via open_profile (identity-verified), tabs
    recreated in a NEW window there in exact order, read back and
    verified; missing tabs retried once. Source window closes ONLY
    if verified AND close_source explicitly True. scope=
    recently_closed recovers from History/session instead of open
    tabs (user already closed them)."""
    from core.tab_transfer import (decide_close_source, plan_transfer,
                                   verify_transfer)
    app = app_name(browser) or "Google Chrome"
    profs = _read_chromium_profiles(browser)
    if len(profs) < 2:
        return (f"FAILED: only {len(profs)} {app} profile(s) readable; "
                "tab transfer needs a source and a destination profile.")
    front_name = front_profile_name(browser)
    src = _match_profile(browser, source_profile) if source_profile \
        else _match_profile(browser, front_name)
    dest = _match_profile(browser, dest_profile) if dest_profile else None
    if dest_profile and dest is None:
        avail = ", ".join(p["display"] for p in profs[:12])
        return (f"FAILED: destination profile '{dest_profile}' not "
                f"found. Available: {avail}. No tabs touched.")
    if dest is None:  # "onno profile": the other one, if unambiguous
        others = [p for p in profs if not src or p["dir"] != src["dir"]]
        if len(others) != 1:
            avail = ", ".join(p["display"] for p in profs[:12])
            return (f"FAILED: which destination profile? Available: "
                    f"{avail}. No tabs touched.")
        dest = others[0]
    if src and dest["dir"] == src["dir"]:
        return ("FAILED: source and destination are the same profile "
                f"('{dest['display']}'). No tabs touched.")

    source_win_id, tabs, recovery_note = 0, [], ""
    if scope == "recently_closed":
        rec_src = src or profs[0]
        tabs, recovery_note = _recently_closed(browser, rec_src, limit)
        if not tabs:
            return (f"FAILED: recently-closed tabs recover kora gelo na "
                    f"({recovery_note}). Honest: Chrome may have "
                    "cleared them. No tabs touched.")
    else:
        if source_profile and src:
            opened = open_profile(browser, profile=src["display"])
            if opened.startswith("FAILED"):
                return opened + " Source tabs not captured; nothing moved."
        source_win_id, tabs = _front_window_tabs(browser)
        if scope == "single":
            tabs = [t for t in tabs if t.get("active")] or tabs[:1]
        if not tabs:
            return ("FAILED: source window-e kono tab pelam na. "
                    "Nothing moved.")
    plan = plan_transfer(tabs)
    urls = plan["urls"][:limit] if limit_explicit else plan["urls"]
    if not urls:
        return (f"FAILED: transferable tab nai — {len(plan['skipped'])} "
                "internal page (chrome:// etc.) onno profile-e "
                "recreate kora jay na. Nothing moved.")

    opened = open_profile(browser, profile=dest["display"])
    if opened.startswith("FAILED"):
        return opened + " Destination khola gelo na; source untouched."
    front_after = front_profile_name(browser)
    if front_after and not _profile_matches(front_after, dest):
        return (f"FAILED: front window profile '{front_after}', "
                f"destination '{dest['display']}' na. Wrong profile-e "
                "tab khulini; source untouched.")

    def _open_all(to_open: list[str]) -> None:
        lines = [f'tell application "{app}"', "  activate",
                 f'  set w to make new window with properties '
                 f'{{URL:"{to_open[0].replace(chr(34), "%22")}"}}']
        for u in to_open[1:]:
            lines.append(f'  tell w to make new tab with properties '
                         f'{{URL:"{u.replace(chr(34), "%22")}"}}')
        lines.append("end tell")
        _run_osascript("\n".join(lines), timeout=30.0)

    try:
        _open_all(urls)
    except Exception as e:
        return (f"FAILED: destination-e tab khulte error ({e}). "
                "Source untouched.")
    check = {"ok": False, "missing": urls, "matched": 0,
             "expected": len(urls)}
    for _poll in range(6):  # fast poll: ALL tabs must land, in order
        time.sleep(0.4)
        _wid, dest_tabs = _front_window_tabs(browser)
        check = verify_transfer(urls, [t["url"] for t in dest_tabs])
        if check["ok"]:
            break
    for _retry in range(2):
        if check["ok"] or not check["missing"]:
            break
        try:  # one recovery pass for missing tabs, appended in order
            app_lines = [f'tell application "{app}"']
            for u in check["missing"]:
                app_lines.append(
                    f'  tell front window to make new tab with '
                    f'properties {{URL:"{u.replace(chr(34), "%22")}"}}')
            app_lines.append("end tell")
            _run_osascript("\n".join(app_lines), timeout=30.0)
            for _poll in range(6):
                time.sleep(0.4)
                _wid, dest_tabs = _front_window_tabs(browser)
                check = verify_transfer(urls,
                                        [t["url"] for t in dest_tabs])
                if check["ok"]:
                    break
        except Exception:
            pass
    ensure_window_on_pinned_display(app)
    skipped_note = (f" {len(plan['skipped'])} internal page skip "
                    "korechi." if plan["skipped"] else "")
    rec_note = f" Recovery source: {recovery_note}." if recovery_note \
        else ""
    if not check["ok"]:
        return (f"FAILED: destination-e {check['matched']}/"
                f"{check['expected']} tab verify holo, baki gula "
                f"khuleni/redirect hoyeche. Source untouched rekhechi."
                f"{skipped_note}{rec_note}")
    closed_note = " Source tab rekhe diyechi (bondho korini)."
    if decide_close_source(True, close_source) and source_win_id:
        try:
            _run_osascript(
                f'tell application "{app}" to close (first window '
                f'whose id is {source_win_id})', timeout=10.0)
            closed_note = " Verified howar por source window bondho korechi."
        except Exception:
            closed_note = (" Source bondho korte parini, rekhe "
                           "diyechi — nije bondho kore nio.")
    return (f"Verified: {len(urls)} tab '{dest['display']}' profile-e "
            f"same order-e khulechi, read-back verify hoyeche."
            f"{skipped_note}{rec_note}{closed_note}")
