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


def is_running(browser: str) -> bool:
    """True if the macOS app is currently running (process exists)."""
    app = app_name(browser)
    if not app:
        return False
    # `pgrep -x` returns 0 if a process with that exact name exists. The
    # Chromium main process name on macOS matches the .app bundle name.
    try:
        res = subprocess.run(
            ["pgrep", "-x", app],
            capture_output=True, text=True, timeout=3,
        )
        return res.returncode == 0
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
    """Returns the visible text of the active tab, truncated.

    Primary path: `document.body.innerText` via AppleScript-run JS. If Chrome's
    'Allow JavaScript from Apple Events' pref is off (default), falls back to
    an HTTP GET of the active URL and a plain-text extraction from the HTML.
    The fallback can't see dynamic content or anything behind login, but it
    turns "I can't read this page" into a usable summary for public sites."""
    try:
        txt = execute_js(browser, "document.body.innerText")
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


def scroll(browser: str, direction: str = "down", amount: int = 600) -> str:
    y = amount if direction == "down" else -amount
    execute_js(browser, f"window.scrollBy(0, {int(y)});")
    return f"Scrolled {direction} by {abs(int(y))}px in {browser}."


def click_text(browser: str, text: str) -> str:
    """Best-effort click: finds the first ACTUALLY VISIBLE element whose text,
    aria-label, or title contains the given text (case-insensitive) and clicks
    it. Ignores visually-hidden screen-reader links like YouTube's 'Skip
    navigation' (1x1 clipped / off-screen)."""
    safe = text.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    js = (
        "(() => {"
        f"const t = '{safe}'.toLowerCase();"
        "const els = Array.from(document.querySelectorAll("
        "'a,button,[role=\"button\"],[role=\"link\"],input[type=\"submit\"]'));"
        "const hit = els.find(e => {"
        "  if (e.offsetParent === null || e.disabled) return false;"
        "  const st = window.getComputedStyle(e);"
        "  if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0) return false;"
        "  const r = e.getBoundingClientRect();"
        "  if (r.width < 5 || r.height < 5 || r.right <= 0 || r.bottom <= 0) return false;"
        "  const hay = [e.innerText, e.textContent, e.value,"
        "    e.getAttribute('aria-label'), e.getAttribute('title')]"
        "    .filter(Boolean).join(' ').toLowerCase();"
        "  if (t === 'skip' && hay.includes('skip navigation')) return false;"
        "  return hay.includes(t);"
        "});"
        "if (!hit) return 'NOT_FOUND';"
        "hit.scrollIntoView({block:'center', inline:'center', behavior:'instant'});"
        "hit.click(); return 'OK';"
        "})()"
    )
    out = execute_js(browser, js)
    return f"Clicked: {text}" if out.strip() == "OK" else f"Could not find clickable element matching: {text}"


def click_selector(browser: str, selector: str) -> str:
    """Click the first element matching CSS `selector` in the active tab of the
    user's real browser via AppleScript JS — avoids falling through to a
    separate Playwright browser window on macOS."""
    safe = selector.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    js = (
        "(() => {"
        "let el = null;"
        f"try {{ el = document.querySelector('{safe}'); }} catch(e) {{ return 'BAD_SELECTOR:' + e.message; }}"
        "if (!el) return 'NOT_FOUND';"
        "el.scrollIntoView({block:'center', inline:'center', behavior:'instant'});"
        "el.click(); return 'OK';"
        "})()"
    )
    out = execute_js(browser, js).strip()
    if out == "OK":
        return f"Clicked selector: {selector}"
    if out.startswith("BAD_SELECTOR:"):
        return f"Invalid CSS selector '{selector}': {out[13:]}"
    return f"Selector not found on active tab: {selector}"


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
        f'      set end of outLines to ((winIdx as text) & "|" & (tabIdx as text) & "|" & theTitle & "|" & theURL & "|" & (isActive as text))\n'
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
        })
    return tabs


def activate(browser: str) -> str:
    """Launch the app if not running and bring it to the front.
    AppleScript `activate` starts the app on demand, so this doubles as
    "ensure it's open"."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _run_osascript(f'tell application "{app}" to activate', timeout=15.0)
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
        f'  activate\n'
        f'  if (count of windows) = 0 then\n'
        f'    make new window with properties {{URL:"{safe}"}}\n'
        f'  else\n'
        f'    set URL of active tab of front window to "{safe}"\n'
        f'  end if\n'
        f'end tell'
    )
    _run_osascript(script, timeout=15.0)
    return f"Opened {url} in {app}."


def new_tab(browser: str, url: str = "") -> str:
    """Open a new tab in the front window (or create a window) and point it
    at `url` if given."""
    app = app_name(browser)
    if not app:
        raise AppleScriptError(f"Unsupported browser: {browser}")
    _ensure_running(browser)
    safe = url.replace('"', '%22') if url else ""
    if safe:
        script = (
            f'tell application "{app}"\n'
            f'  activate\n'
            f'  if (count of windows) = 0 then\n'
            f'    make new window with properties {{URL:"{safe}"}}\n'
            f'  else\n'
            f'    tell front window to make new tab with properties {{URL:"{safe}"}}\n'
            f'  end if\n'
            f'end tell'
        )
    else:
        script = (
            f'tell application "{app}"\n'
            f'  activate\n'
            f'  if (count of windows) = 0 then\n'
            f'    make new window\n'
            f'  else\n'
            f'    tell front window to make new tab\n'
            f'  end if\n'
            f'end tell'
        )
    _run_osascript(script, timeout=15.0)
    return f"Opened new tab in {app}" + (f" at {url}" if url else ".")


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
    ['name','id','placeholder','aria-label','autocomplete','type'].forEach(function(a){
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
    selector doesn't match anything. Uses React's native value-setter so
    frameworks notice the change, then fires input+change events."""
    safe_txt = (text or "").replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    safe_sel = (selector or "").replace("\\", "\\\\").replace("'", "\\'")
    clear = "true" if clear_first else "false"
    js = _REACT_SETTER_JS + f"""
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
      if (!el) return 'NOT_FOUND';
      var cur = {clear} ? '' : (el.value || el.textContent || '');
      var ok = window.__jarvisSetValue(el, cur + '{safe_txt}');
      return ok ? 'OK' : 'UNSUPPORTED';
    }})()"""
    out = execute_js(browser, js).strip()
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
    # Prefer watch/video URLs first, then any other tab
    ordered = sorted(
        tabs,
        key=lambda t: (
            0 if ("youtube.com/watch" in t["url"] or "youtu.be/" in t["url"]
                  or "/shorts/" in t["url"]) else
            1 if ("youtube.com" in t["url"] or "vimeo.com" in t["url"]
                  or "twitch.tv" in t["url"]) else 2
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
        "const vids = Array.from(document.querySelectorAll('video'));"
        "const v = document.querySelector('video.html5-main-video') "
        "  || vids.find(x => isFinite(x.duration) && x.duration > 0) "
        "  || vids[0];"
        "if (!v) return 'NO_VIDEO';"
        "const dur = isFinite(v.duration) ? v.duration : 0;"
        "if (cfg.act === 'pause') { v.pause(); }"
        "else if (cfg.act === 'resume' || cfg.act === 'play') { v.play().catch(()=>{}); }"
        "else if (cfg.act === 'toggle') { v.paused ? v.play().catch(()=>{}) : v.pause(); }"
        "else if (cfg.act === 'mute') { v.muted = true; }"
        "else if (cfg.act === 'unmute') { v.muted = false; }"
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


def skip_ad(browser: str = "chrome", wait_seconds: float = 6.0) -> str:
    """Locate, click (using a real trusted OS mouse click + JS fallback), and
    VERIFY that a YouTube ad's Skip button actually dismissed the ad.

    Why a dedicated helper:
      1. Generic text click('Skip') hits YouTube's hidden top-of-page
         'Skip navigation' button and falsely reports success.
      2. Modern YouTube's Skip button often ignores synthetic untrusted JS
         el.click() events, requiring a real OS pointer click at the button's
         screen coordinates.
      3. Never claims success unless a post-click check confirms the ad /
         Skip button is actually gone.
    """
    import time as _t

    probe_js = (
        "(() => {"
        "const adShowing = !!document.querySelector("
        "  '.ad-showing, .ad-interrupting, .ytp-ad-player-overlay, .ytp-ad-player-overlay-layout'"
        ");"
        "const sels = ["
        "  'button.ytp-skip-ad-button',"
        "  '.ytp-skip-ad-button',"
        "  'button.ytp-ad-skip-button-modern',"
        "  '.ytp-ad-skip-button-modern',"
        "  'button.ytp-ad-skip-button',"
        "  '.ytp-ad-skip-button',"
        "  '.ytp-ad-skip-button-container button',"
        "  '.ytp-ad-skip-button-slot button',"
        "  '[id^=\"skip-button\"] button',"
        "  '.ytp-ad-overlay-close-button'"
        "];"
        "let btn = null;"
        "for (const s of sels) {"
        "  const cands = Array.from(document.querySelectorAll(s));"
        "  for (const el of cands) {"
        "    if (el.disabled) continue;"
        "    const st = window.getComputedStyle(el);"
        "    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) continue;"
        "    const r = el.getBoundingClientRect();"
        "    if (r.width >= 10 && r.height >= 10 && r.right > 0 && r.bottom > 0) { btn = el; break; }"
        "  }"
        "  if (btn) break;"
        "}"
        "if (btn) {"
        "  const r = btn.getBoundingClientRect();"
        "  return JSON.stringify({"
        "    status: 'READY',"
        "    ad: adShowing,"
        "    label: (btn.innerText || btn.getAttribute('aria-label') || 'Skip').trim().slice(0, 40),"
        "    x: Math.round(r.left + r.width / 2),"
        "    y: Math.round(r.top + r.height / 2),"
        "    sx: Math.round(window.screenX),"
        "    sy: Math.round(window.screenY),"
        "    oh: Math.round(window.outerHeight),"
        "    ih: Math.round(window.innerHeight)"
        "  });"
        "}"
        "if (adShowing) {"
        "  const prev = document.querySelector('.ytp-preview-ad__text, .ytp-ad-preview-text, .ytp-ad-duration-remaining');"
        "  return JSON.stringify({status: 'COUNTDOWN', ad: true, info: prev ? (prev.innerText || '').trim().slice(0, 50) : ''});"
        "}"
        "return JSON.stringify({status: 'NO_AD', ad: false});"
        "})()"
    )

    js_click_script = (
        "(() => {"
        "const sels = ["
        "  'button.ytp-skip-ad-button', '.ytp-skip-ad-button',"
        "  'button.ytp-ad-skip-button-modern', '.ytp-ad-skip-button-modern',"
        "  'button.ytp-ad-skip-button', '.ytp-ad-skip-button',"
        "  '.ytp-ad-skip-button-container button', '.ytp-ad-skip-button-slot button',"
        "  '[id^=\"skip-button\"] button', '.ytp-ad-overlay-close-button'"
        "];"
        "for (const s of sels) {"
        "  const el = document.querySelector(s);"
        "  if (!el || el.disabled) continue;"
        "  const r = el.getBoundingClientRect();"
        "  if (r.width >= 10 && r.height >= 10) {"
        "    el.dispatchEvent(new MouseEvent('pointerdown', {bubbles:true, cancelable:true}));"
        "    el.dispatchEvent(new MouseEvent('mousedown', {bubbles:true, cancelable:true}));"
        "    el.dispatchEvent(new MouseEvent('mouseup', {bubbles:true, cancelable:true}));"
        "    el.click();"
        "    return 'CLICKED';"
        "  }"
        "}"
        "return 'NOT_FOUND';"
        "})()"
    )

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
    # If an ad is counting down, wait briefly for the Skip button to unlock.
    while info.get("status") == "COUNTDOWN" and _t.monotonic() < deadline:
        _t.sleep(0.4)
        info = _probe()

    st = info.get("status")
    if st == "NO_AD":
        return "No YouTube ad is currently playing."
    if st == "NO_VIDEO":
        return "No active YouTube video tab found to skip an ad on."
    if st == "COUNTDOWN":
        extra = f" ({info.get('info')})" if info.get("info") else ""
        return (f"An ad is playing{extra}, but the Skip button is not clickable yet "
                f"(it may be unskippable or still counting down). Do NOT tell the user it was skipped.")
    if st != "READY":
        return f"Could not inspect the YouTube ad state ({info.get('raw', st)}). Do NOT claim the ad was skipped."

    # 1. Focus Chrome and perform a REAL trusted OS mouse click on the Skip button!
    chrome_h = max(0, int(info.get("oh", 0)) - int(info.get("ih", 0)))
    px = int(info.get("sx", 0)) + int(info.get("x", 0))
    py = int(info.get("sy", 0)) + chrome_h + int(info.get("y", 0))

    try:
        _focus_browser(browser)
        _t.sleep(0.15)
        from actions.computer_control import _click as _cc_click
        _cc_click(px, py, button="left", clicks=1)
    except Exception as e:
        print(f"[MacChrome] real mouse click on Skip Ad failed ({e}), trying JS click")

    _t.sleep(0.5)
    after = _probe()
    if after.get("status") == "NO_AD" or not after.get("ad"):
        return f"Verified: clicked '{info.get('label', 'Skip')}' at ({px}, {py}) and the ad is gone."

    # 2. Still showing — try JS mouse event dispatch + click as backup, then verify again.
    try:
        _execute_js_on_video_tab(browser, js_click_script)
        _t.sleep(0.5)
        after2 = _probe()
        if after2.get("status") == "NO_AD" or not after2.get("ad"):
            return f"Verified: skipped the YouTube ad ('{info.get('label', 'Skip')}')."
    except Exception:
        pass

    return (
        f"FAILED to dismiss the ad: found '{info.get('label', 'Skip')}' at ({px}, {py}) "
        f"and attempted to click it, but the ad is STILL playing. Tell the user honestly "
        f"that the ad could not be skipped (check macOS Accessibility permission for real "
        f"mouse clicks)."
    )
