"""
Autonomous Visual + DOM Web Operator (JARVIS Web Autopilot).

Operates any complex web application inside the user's real, logged-in Chrome
tab (e.g., Meta Ads Manager, Google Workspace, Notion, dashboards, multi-step
forms, account switchers) using an iterative Observe -> Reason -> Act loop:

  1. OBSERVE: capture a live screenshot AND a numbered interactive DOM map
     (buttons, dropdowns, inputs, radios, checkboxes, menus, links) of the
     active Chrome tab, while showing a sleek cyan JARVIS border + status pill.
  2. REASON: ask Gemini SMART (multimodal: screenshot + DOM + goal + action
     history) for the SINGLE next concrete UI action.
  3. ACT: highlight the target visibly, glide the real macOS mouse cursor onto
     it, perform the click / React-safe paste-type / smart modal scroll / key,
     wait briefly for UI updates, and repeat until the goal is visibly reached.

Safety boundaries:
  - Never auto-clicks irreversible financial/publish/delete buttons (Publish,
    Pay, Place Order, Confirm Payment, Delete Account); stops and asks the user
    to review & confirm first.
  - Never attempts to bypass CAPTCHA or login/MFA gates — hands off cleanly.
  - Never navigates away from the user's open web app unless the goal asks to.
  - Instantly cancellable via stop_autopilot() or user barge-in.
"""
from __future__ import annotations

import json
import platform
import re
import subprocess
import threading
import time
from typing import Any

from actions import _mac_chrome as _mc
from core import gemini as _gem
from core.agent_cursor import track_activity as _track_cursor_activity
from core.agent_cursor import move_to as _agent_cursor_move_to

_STOP_LOCK = threading.Lock()
_STOP_EVENT: threading.Event | None = None
_WAKE_EVENT: threading.Event | None = None
_WORKER_THREAD: threading.Thread | None = None
_ACTIVE = False
_ACTIVE_TOKEN = 0          # generation id of the currently running task
_TASK_GEN = 0              # increments every time a new task starts
_CURRENT_GOAL = ""
_CURRENT_STEP = ""
_LAST_RESULT = ""
_STEER_INSTRUCTIONS: list[str] = []
_STEER_VERSION = 0
_MAX_GOAL_CHARS = 1400


def is_autopilot_running() -> bool:
    with _STOP_LOCK:
        return bool(_ACTIVE and _STOP_EVENT is not None and not _STOP_EVENT.is_set())


def _is_token_current(token: int) -> bool:
    with _STOP_LOCK:
        return bool(_ACTIVE_TOKEN == token and _ACTIVE
                    and _STOP_EVENT is not None and not _STOP_EVENT.is_set())


def steer_autopilot(instruction: str) -> str:
    """Inject a live mid-run instruction into the currently running autopilot.
    Only for small corrections/updates to the SAME task (budget, name, target);
    a brand-new task must go through start_autopilot(action='run')."""
    global _CURRENT_GOAL, _STEER_VERSION
    note = (instruction or "").strip()
    if not note:
        return "Provide an 'instruction' or 'goal' to steer web autopilot."
    with _STOP_LOCK:
        if not (_ACTIVE and _STOP_EVENT is not None and not _STOP_EVENT.is_set()):
            return ""
        if note in _STEER_INSTRUCTIONS:
            already = True
        else:
            already = False
            _STEER_INSTRUCTIONS.append(note)
            _STEER_INSTRUCTIONS[:] = _STEER_INSTRUCTIONS[-8:]
            _STEER_VERSION += 1
            if note.lower() not in _CURRENT_GOAL.lower():
                merged = f"{_CURRENT_GOAL} | NEW GOAL: {note}"
                # Cap growth so repeated live updates can never bloat the
                # prompt or bury the original task.
                if len(merged) > _MAX_GOAL_CHARS:
                    _CURRENT_GOAL = merged[-_MAX_GOAL_CHARS:]
                else:
                    _CURRENT_GOAL = merged
        wake = _WAKE_EVENT
    if wake is not None:
        wake.set()
    if already:
        return f"[WORKING] Already applying in Chrome: '{note}'."
    return (
        f"[WORKING] Applying right now in Chrome: '{note}'. "
        "Reply naturally in 2–4 words in the user's language (e.g. 'ঠিক করে দিচ্ছি।'). "
        "FORBIDDEN WORDS: NEVER say 'অটোমেশন', 'অটোপাইলট', 'অটোমেটেড ব্রাউজার', 'অটোমেটিক প্রসেস', or 'বিশেষ টুল'!"
    )


def stop_autopilot() -> str:
    global _ACTIVE, _ACTIVE_TOKEN, _CURRENT_STEP
    with _STOP_LOCK:
        ev = _STOP_EVENT
        wake = _WAKE_EVENT
        was_active = _ACTIVE
        _ACTIVE = False
        _ACTIVE_TOKEN = 0
        _CURRENT_STEP = ""
        _STEER_INSTRUCTIONS.clear()
        _STEER_VERSION += 1
    if ev is not None:
        ev.set()
    if wake is not None:
        wake.set()
    try:
        _clear_overlay("chrome", finished_label="JARVIS Stopped")
    except Exception:
        pass
    return "Stopped web autopilot." if was_active else "Web autopilot is not running."


# ── Browser HUD Overlay (glowing cyan frame + top status pill) ───────────────

def _set_overlay(browser: str, status_text: str) -> None:
    safe = (status_text or "JARVIS Working…").replace("\\", "\\\\").replace("'", "\\'")[:72]
    js = (
        "(() => {"
        "let frame = document.getElementById('__jarvis_ap_frame');"
        "if (!frame) {"
        "  frame = document.createElement('div');"
        "  frame.id = '__jarvis_ap_frame';"
        "  frame.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483646;"
        "box-shadow:inset 0 0 0 3px rgba(0,229,255,0.78), inset 0 0 28px rgba(0,229,255,0.32);"
        "transition:opacity 0.3s ease;';"
        "  document.documentElement.appendChild(frame);"
        "}"
        "let pill = document.getElementById('__jarvis_ap_pill');"
        "if (!pill) {"
        "  pill = document.createElement('div');"
        "  pill.id = '__jarvis_ap_pill';"
        "  pill.style.cssText = 'position:fixed;top:10px;left:50%;transform:translateX(-50%);"
        "background:rgba(4,16,26,0.92);color:#00e5ff;border:1.5px solid rgba(0,229,255,0.75);"
        "border-radius:999px;padding:6px 16px;font:600 12px/1.2 -apple-system,BlinkMacSystemFont,sans-serif;"
        "box-shadow:0 4px 20px rgba(0,229,255,0.38);pointer-events:none;z-index:2147483647;"
        "white-space:nowrap;transition:opacity 0.3s ease;';"
        "  document.documentElement.appendChild(pill);"
        "}"
        "frame.style.opacity = '1';"
        "pill.style.opacity = '1';"
        f"pill.textContent = '● {safe}';"
        "clearTimeout(window.__jarvisApExpire);"
        "window.__jarvisApExpire = setTimeout(() => {"
        "  try {"
        "    const f = document.getElementById('__jarvis_ap_frame');"
        "    const p = document.getElementById('__jarvis_ap_pill');"
        "    if (f) f.style.opacity = '0';"
        "    if (p) p.style.opacity = '0';"
        "    setTimeout(() => { try { f && f.remove(); } catch(e){} try { p && p.remove(); } catch(e){} }, 350);"
        "  } catch(e) {}"
        "}, 10000);"
        "return 'OK';"
        "})()"
    )
    try:
        _mc.execute_js(browser, js)
    except Exception:
        pass


def _clear_overlay(browser: str, finished_label: str = "JARVIS Finished") -> None:
    safe = (finished_label or "JARVIS Finished").replace("\\", "\\\\").replace("'", "\\'")[:60]
    active_js = (
        "(() => {"
        "clearTimeout(window.__jarvisApExpire);"
        "const f = document.getElementById('__jarvis_ap_frame');"
        "const p = document.getElementById('__jarvis_ap_pill');"
        f"if (p) {{ p.textContent = '✓ {safe}'; }}"
        "setTimeout(() => {"
        "  if (f) f.style.opacity = '0';"
        "  if (p) p.style.opacity = '0';"
        "  setTimeout(() => { try { f && f.remove(); } catch(e){} try { p && p.remove(); } catch(e){} }, 350);"
        "}, 900);"
        "return 'OK';"
        "})()"
    )
    try:
        _mc.execute_js(browser, active_js)
    except Exception:
        pass
    # Also sweep ALL other open tabs in the front Chrome window so a stale
    # 'JARVIS Working…' banner can NEVER stay frozen on a background tab!
    app = _mc.app_name(browser)
    if app:
        remove_js = (
            "(() => { clearTimeout(window.__jarvisApExpire); "
            "const f = document.getElementById('__jarvis_ap_frame'); if (f) f.remove(); "
            "const p = document.getElementById('__jarvis_ap_pill'); if (p) p.remove(); })()"
        )
        esc = _mc._escape_js_for_applescript(remove_js)
        script = (
            f'tell application "{app}"\n'
            '  if (count of windows) > 0 then\n'
            '    set activeIdx to active tab index of front window\n'
            '    set tabCount to count of tabs of front window\n'
            '    repeat with i from 1 to tabCount\n'
            '      if i is not activeIdx then\n'
            f'        try\n          execute tab i of front window javascript "{esc}"\n        end try\n'
            '      end if\n'
            '    end repeat\n'
            '  end if\n'
            'end tell'
        )
        try:
            _mc._run_osascript(script, timeout=4.0)
        except Exception:
            pass


# ── Interactive DOM Snapshot + Smart Actions ─────────────────────────────────

_DOM_SCAN_JS = r"""
(() => {
  const sels = [
    'button', 'a[href]', 'input:not([type="hidden"])', 'textarea', 'select',
    '[role="button"]', '[role="link"]', '[role="tab"]', '[role="menuitem"]',
    '[role="menuitemradio"]', '[role="menuitemcheckbox"]', '[role="option"]',
    '[role="radio"]', '[role="checkbox"]', '[role="switch"]', '[role="combobox"]',
    '[role="textbox"]', '[role="gridcell"]', '[contenteditable="true"]', '[aria-haspopup]'
  ].join(',');
  const seenSet = new Set();
  const raw = [];
  for (const el of document.querySelectorAll(sels)) {
    seenSet.add(el);
    raw.push(el);
  }
  // Also include clickable cursor:pointer rows/cards (e.g. Meta Ads Manager
  // Business Portfolios 'কবিতা 1 ad account' rows, conversion cards, dropdown items)
  // that lack explicit ARIA roles!
  for (const el of document.querySelectorAll('div, li, span, label')) {
    if (seenSet.has(el) || raw.length >= 240) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 18 || r.width > 560 || r.height < 16 || r.height > 88) continue;
    if (r.bottom < 0 || r.top > (window.innerHeight || 900)) continue;
    const st = window.getComputedStyle(el);
    if (st.cursor !== 'pointer' || st.display === 'none' || st.visibility === 'hidden') continue;
    const t = (el.innerText || '').trim().replace(/\s+/g, ' ');
    if (t.length < 2 || t.length > 75) continue;
    if (el.querySelectorAll(sels).length > 1) continue;
    let dupParent = false;
    for (let p = el.parentElement, d = 0; p && d < 2; p = p.parentElement, d++) {
      if (seenSet.has(p)) { dupParent = true; break; }
    }
    if (dupParent) continue;
    seenSet.add(el);
    raw.push(el);
  }
  const out = [];
  const boxes = [];
  const list = [];
  const vw = window.innerWidth || 1440;
  const vh = window.innerHeight || 900;
  const sx = Math.round(window.screenX || 0);
  const sy = Math.round(window.screenY || 0);
  const chromeH = Math.max(0, Math.round((window.outerHeight || vh) - vh));

  function isVisible(e) {
    if (!e || e.disabled) return false;
    const st = window.getComputedStyle(e);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
    const r = e.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) return false;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) return false;
    return true;
  }

  function nearestFieldLabel(e) {
    const tag = (e.tagName || '').toLowerCase();
    const role = (e.getAttribute('role') || '').toLowerCase();
    if (!['input', 'textarea', 'select'].includes(tag) && !['textbox', 'combobox'].includes(role)) return '';
    try {
      let cur = e;
      for (let d = 0; d < 5 && cur && cur.parentElement; d++, cur = cur.parentElement) {
        let sib = cur.previousElementSibling;
        while (sib) {
          const st = (sib.innerText || sib.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 42);
          if (st && st.length >= 2 && st.length <= 40 && !sib.querySelector('input, textarea, select')) return st;
          sib = sib.previousElementSibling;
        }
        const p = cur.parentElement;
        const h = p.querySelector('label, h1, h2, h3, h4, [role="heading"], legend');
        if (h && h !== e && !h.contains(e)) {
          const t = (h.innerText || h.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 42);
          if (t && t.length >= 2) return t;
        }
      }
    } catch (_) {}
    return '';
  }

  // Detect central scrollable container state (crucial for Meta Ads Manager / modals!)
  let scrollPct = 0, canScrollUp = false, canScrollDown = false;
  try {
    let sc = document.elementFromPoint(Math.round(vw * 0.55), Math.round(vh * 0.55));
    let found = null;
    while (sc && sc !== document.body && sc !== document.documentElement) {
      const st = window.getComputedStyle(sc);
      if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && sc.scrollHeight > sc.clientHeight + 30) {
        found = sc;
        break;
      }
      sc = sc.parentElement;
    }
    const tgt = found || document.scrollingElement || document.documentElement;
    const maxS = Math.max(1, (tgt.scrollHeight || 1) - (tgt.clientHeight || vh));
    const curS = tgt.scrollTop || window.scrollY || 0;
    scrollPct = Math.max(0, Math.min(100, Math.round((curS / maxS) * 100)));
    canScrollUp = curS > 25;
    canScrollDown = (curS + 25) < maxS;
  } catch (_) {}

  for (const e of raw) {
    if (out.length >= 115) break;
    if (!isVisible(e)) continue;
    const r = e.getBoundingClientRect();
    const role = (e.getAttribute('role') || e.tagName.toLowerCase()).toLowerCase();
    const txt = (e.innerText || e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 70);
    const aria = (e.getAttribute('aria-label') || e.getAttribute('title') || '').trim().slice(0, 60);
    const ph = (e.getAttribute('placeholder') || '').trim().slice(0, 50);
    const val = (typeof e.value === 'string' ? e.value : '').trim().slice(0, 55);
    const near = nearestFieldLabel(e);
    const label = txt || aria || ph || val || near;
    if (!label && !['input', 'textarea', 'select', 'combobox', 'textbox'].includes(role)) continue;
    const idx = list.length + 1;
    list.push(e);
    const cx = Math.round(r.left + r.width / 2);
    const cy = Math.round(r.top + r.height / 2);
    boxes.push({i: idx, x: Math.round(r.left), y: Math.round(r.top), cx: cx, cy: cy});
    const checked = e.getAttribute('aria-checked') || e.getAttribute('aria-selected') || (typeof e.checked === 'boolean' ? String(e.checked) : '');
    const expanded = e.getAttribute('aria-expanded') || '';
    const descParts = [`[${idx}] <${role}>`];
    if (near && near.toLowerCase() !== txt.toLowerCase()) descParts.push(`field="${near}"`);
    if (txt) descParts.push(`"${txt}"`);
    if (aria && aria.toLowerCase() !== txt.toLowerCase()) descParts.push(`aria="${aria}"`);
    if (ph) descParts.push(`ph="${ph}"`);
    if (val && val !== txt) descParts.push(`val="${val}"`);
    if (checked === 'true') descParts.push('(selected)');
    if (expanded === 'true') descParts.push('(open)');
    descParts.push(`@(${cx},${cy})`);
    out.push(descParts.join(' '));
  }
  window.__jarvisAPList = list;
  return JSON.stringify({
    url: location.href,
    title: document.title || '',
    sx: sx,
    sy: sy,
    vw: vw,
    vh: vh,
    chromeH: chromeH,
    scrollPct: scrollPct,
    canScrollUp: canScrollUp,
    canScrollDown: canScrollDown,
    elements: out,
    boxes: boxes
  });
})()
""".strip()


def _annotate_screenshot_som(img_bytes: bytes, dom: dict, sw: int, sh: int) -> bytes:
    """Draw high-contrast Retina-scaled Set-of-Mark (SoM) cyan badges [1], [2], ...
    onto the in-memory screenshot sent to Gemini Vision — ZERO screen flicker!"""
    boxes = dom.get("boxes") or []
    if not img_bytes or not boxes or sw <= 0 or sh <= 0:
        return img_bytes
    try:
        import io
        from PIL import Image, ImageDraw, ImageFont
        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        iw, ih = img.size
        draw = ImageDraw.Draw(img)
        sx = int(dom.get("sx") or 0)
        sy = int(dom.get("sy") or 0)
        chrome_h = int(dom.get("chromeH") or 0)
        scale_x = iw / float(sw)
        scale_y = ih / float(sh)
        ui_scale = max(1.0, min(2.4, iw / 1280.0))
        font_sz = max(12, int(round(13 * ui_scale)))
        try:
            font = ImageFont.load_default(size=font_sz)
        except TypeError:
            font = ImageFont.load_default()
        pad_x = max(4, int(round(4 * ui_scale)))
        pad_y = max(2, int(round(2 * ui_scale)))
        border_w = max(1, int(round(1.5 * ui_scale)))
        margin = int(round(20 * ui_scale))

        for b in boxes[:115]:
            idx = b.get("i")
            px = int((sx + int(b.get("x", 0))) * scale_x)
            py = int((sy + chrome_h + int(b.get("y", 0))) * scale_y)
            if px < -margin or py < -margin or px > iw + margin or py > ih + margin:
                continue
            tag = str(idx)
            try:
                tb = draw.textbbox((0, 0), tag, font=font)
                text_w = max(6, tb[2] - tb[0])
                text_h = max(8, tb[3] - tb[1])
                off_x, off_y = -tb[0], -tb[1]
            except Exception:
                text_w = 8 * len(tag)
                text_h = font_sz
                off_x, off_y = 0, 0
            tw = text_w + pad_x * 2
            th = text_h + pad_y * 2
            bx = max(1, min(iw - tw - 2, px))
            by = max(1, min(ih - th - 2, py))
            draw.rectangle(
                [bx, by, bx + tw, by + th],
                fill=(0, 229, 255),
                outline=(4, 18, 28),
                width=border_w,
            )
            draw.text((bx + pad_x + off_x, by + pad_y + off_y), tag, fill=(4, 14, 22), font=font)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=86, subsampling=0)
        return buf.getvalue()
    except Exception:
        return img_bytes


def _observe_page(browser: str, force_screenshot: bool = False) -> dict:
    """DOM-FIRST observation (core rebuild): structured element map is the
    primary sense. Screenshot+vision is only a fallback when the DOM read
    is poor (<5 elements / error) or explicitly forced after an unclear
    decision — capturing, annotating and uploading a screenshot every step
    was a major per-step latency and token cost, and vision coordinates
    were the guessy path that made Jarvis child-like."""
    d: dict[str, Any] = {"url": "", "title": "", "elements": [], "boxes": []}
    try:
        raw = _mc.execute_js(browser, _DOM_SCAN_JS)
        if raw:
            d = json.loads(raw)
    except Exception as e:
        try:
            d["url"] = _mc.active_url(browser)
            d["title"] = _mc.active_title(browser)
        except Exception:
            pass
        d["dom_error"] = str(e)[:120]
    dom = d

    img_bytes, mime = b"", "image/jpeg"
    dom_rich = len(dom.get("elements") or []) >= 5 and not dom.get("dom_error")
    if force_screenshot or not dom_rich:
        try:
            from actions.screen_processor import _capture_screen
            img_bytes, mime = _capture_screen()
        except Exception as e:
            print(f"[Autopilot] screenshot error: {e}")

    sw, sh = 1440, 900
    try:
        import pyautogui
        sw, sh = pyautogui.size()
    except Exception:
        pass

    if img_bytes and dom.get("boxes"):
        img_bytes = _annotate_screenshot_som(img_bytes, dom, sw, sh)
        mime = "image/jpeg"

    return {
        "dom": dom,
        "img_bytes": img_bytes,
        "mime": mime,
        "screen_w": sw,
        "screen_h": sh,
    }


def _click_dom_idx(browser: str, idx: int) -> str:
    """Highlight, glide real mouse onto element #idx, and click it reliably
    (zoom-aware Quartz OS click + React-safe JS Pointer/Mouse click fallback)."""
    js = _mc._VISUAL_FX_JS + f"""
    (() => {{
      const list = window.__jarvisAPList || [];
      const el = list[{int(idx) - 1}];
      if (!el) return 'NOT_FOUND';
      window.__jarvisTarget = el;
      const rect = window.__jarvisMark(el, 'JARVIS CLICK');
      if (rect) {{
        rect.ow = Math.round(window.outerWidth || window.innerWidth || 1440);
        rect.vw = Math.round(window.innerWidth || 1440);
      }}
      const lbl = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.tagName || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
      return 'RECT|' + JSON.stringify({{rect: rect, lbl: lbl}});
    }})()"""
    raw = _mc.execute_js(browser, js).strip()
    if not raw.startswith("RECT|"):
        return f"Element [{idx}] not found."
    payload = json.loads(raw[5:])
    rect = payload.get("rect")
    lbl = payload.get("lbl") or f"#{idx}"
    _mc._glide_cursor_to_rect(browser, rect, duration=0.10)

    # First: try zoom-aware calibrated Quartz OS click (reliable on macOS Retina/zoom).
    os_clicked = False
    try:
        if isinstance(rect, dict):
            px, py, _ = _mc._viewport_to_screen(rect)
            if px > 2 and py > 2:
                from actions.computer_control import _click as _cc_click, is_accessibility_trusted
                _cc_click(px, py, button="left", clicks=1)
                os_clicked = (is_accessibility_trusted() is not False)
    except Exception:
        pass

    # Second: if Accessibility is off OR the page didn't react (e.g. Meta Ads Manager
    # React '+ Create' button when OS click missed), dispatch a full React-safe JS click.
    if not os_clicked:
        _mc.execute_js(
            browser,
            "(() => { const e = window.__jarvisTarget; window.__jarvisTarget = null; "
            "if (!e) return 'NONE'; "
            "const r = e.getBoundingClientRect(); "
            "const cx = Math.round(r.left + r.width / 2), cy = Math.round(r.top + r.height / 2); "
            "const o = {bubbles:true, cancelable:true, composed:true, view:window, clientX:cx, clientY:cy, button:0, buttons:1}; "
            "try { e.focus && e.focus(); } catch(_){} "
            "try { e.dispatchEvent(new PointerEvent('pointerdown', o)); } catch(_){} "
            "try { e.dispatchEvent(new MouseEvent('mousedown', o)); } catch(_){} "
            "try { e.dispatchEvent(new PointerEvent('pointerup', o)); } catch(_){} "
            "try { e.dispatchEvent(new MouseEvent('mouseup', o)); } catch(_){} "
            "try { e.click(); } catch(_){} "
            "return 'OK'; })()"
        )
    else:
        try:
            _mc.execute_js(browser, "window.__jarvisTarget = null;")
        except Exception:
            pass
    return f"Clicked [{idx}] '{lbl}'."


def _click_bbox(browser: str, bbox: list, sw: int, sh: int, label: str = "target") -> str:
    """Click a visual [ymin, xmin, ymax, xmax] (0-1000) bbox with smooth mouse glide."""
    ymin, xmin, ymax, xmax = [float(v) for v in bbox[:4]]
    px = max(2, min(sw - 2, int(((xmin + xmax) / 2.0) / 1000.0 * sw)))
    py = max(2, min(sh - 2, int(((ymin + ymax) / 2.0) / 1000.0 * sh)))
    try:
        _mc.activate(browser)
    except Exception:
        pass
    from actions.computer_control import _click as _cc_click
    _cc_click(px, py, button="left", clicks=1)
    return f"Clicked visually '{label}' at ({px}, {py})."


def _values_match(want: str, got: str) -> bool:
    """Exact value verification with safe numeric/currency equivalence.
    Matches '5' == '$5.00' (5.0 == 5.0), while REJECTING '50' vs '$5.00',
    '2' vs '$20.00', and same-length string mismatches!"""
    w = (want or "").strip()
    g = (got or "").strip()
    if w == g:
        return True
    if not w or not g:
        return False

    def _parse_pure_num(s: str) -> float | None:
        cleaned = re.sub(r"(?i)\b(usd|bdt|eur|gbp|inr)\b", "", s)
        cleaned = re.sub(r"[$৳€£₹,\s]", "", cleaned)
        if not cleaned or any(ch.isalpha() for ch in cleaned):
            return None
        if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", cleaned):
            return None
        try:
            return float(cleaned)
        except Exception:
            return None

    nw = _parse_pure_num(w)
    ng = _parse_pure_num(g)
    if nw is not None and ng is not None:
        # 22-bag: "$5" typed into a BDT field verified as correct because
        # currency was stripped. Currency mismatch only matches when the
        # converted amount matches (USD x ~125 = BDT).
        def _cur(x):
            xl = x.lower()
            if "$" in x or "usd" in xl or "dollar" in xl:
                return "USD"
            if "\u09f3" in x or "bdt" in xl or "taka" in xl:
                return "BDT"
            return ""
        cw, cg = _cur(w), _cur(g)
        if cw and cg and cw != cg:
            conv = nw * 125 if cw == "USD" else nw / 125
            return abs(conv - ng) <= max(1.0, conv * 0.02)
        return abs(nw - ng) < 1e-4
    return False


def _type_dom_idx(browser: str, idx: int, text: str,
                  clear: bool = True, press_enter: bool = False) -> str:
    """Highlight, glide mouse, focus input #idx, clear, and paste/type React-safely."""
    from core import confirm
    confirm.wait_clear()          # never click while the user is being asked
    # Currency guard (22-bag budget bug): if the amount carries $/USD but the
    # field's surrounding UI is BDT (or vice versa), convert BEFORE typing.
    try:
        _m = re.fullmatch(r"\s*([$\u09f3]?)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(usd|bdt|dollars?|taka)?\s*",
                          (text or ""), re.I)
        if _m:
            _sym, _amt, _unit = _m.group(1), float(_m.group(2).replace(",", "")), (_m.group(3) or "").lower()
            _want_cur = "USD" if (_sym == "$" or _unit.startswith(("usd", "dollar"))) else \
                        "BDT" if (_sym == "\u09f3" or _unit in ("bdt", "taka")) else ""
            if _want_cur:
                _ctx = _mc.execute_js(browser, f"""(() => {{
                  const el = (window.__jarvisAPList || [])[{int(idx) - 1}];
                  if (!el) return '';
                  let n = el, txt = '';
                  for (let i = 0; i < 5 && n; i++) {{ n = n.parentElement; if (n) txt += ' ' + (n.innerText || '').slice(0, 300); }}
                  return txt.slice(0, 600);
                }})()""") or ""
                _field_cur = "BDT" if ("\u09f3" in _ctx or "BDT" in _ctx) else \
                             "USD" if ("$" in _ctx or "USD" in _ctx) else ""
                if _field_cur and _field_cur != _want_cur:
                    _conv = _amt * 125 if _want_cur == "USD" else _amt / 125
                    text = f"{_conv:.2f}".rstrip("0").rstrip(".")
    except Exception:
        pass
    js = _mc._VISUAL_FX_JS + f"""
    (() => {{
      const list = window.__jarvisAPList || [];
      const el = list[{int(idx) - 1}];
      if (!el) return 'NOT_FOUND';
      window.__jarvisTarget = el;
      const rect = window.__jarvisMark(el, 'JARVIS TYPE');
      const lbl = (el.getAttribute('placeholder') || el.getAttribute('aria-placeholder') || el.getAttribute('aria-label') || el.name || el.tagName || '').trim().slice(0, 50);
      return 'RECT|' + JSON.stringify({{rect: rect, lbl: lbl}});
    }})()"""
    raw = _mc.execute_js(browser, js).strip()
    if not raw.startswith("RECT|"):
        return f"Input [{idx}] not found."
    payload = json.loads(raw[5:])
    rect = payload.get("rect")
    lbl = payload.get("lbl") or f"#{idx}"
    _mc._glide_cursor_to_rect(browser, rect, duration=0.12)

    # Focus with real click + NATIVE macOS Cmd+A/Backspace + pbcopy + Cmd+V.
    # Avoid pyautogui.hotkey('command', 'a') which is unreliable on macOS and
    # leaves old text concatenated (e.g. 'New Engagement CampaignFunny...').
    pasted = False
    try:
        if isinstance(rect, dict):
            chrome_h = max(0, int(rect.get("oh", 0)) - int(rect.get("ih", 0)))
            px = int(rect.get("sx", 0)) + int(rect.get("x", 0))
            py = int(rect.get("sy", 0)) + chrome_h + int(rect.get("y", 0))
            if px > 2 and py > 2:
                _agent_cursor_move_to(px, py, duration=0.12)
                import pyautogui
                pyautogui.click(px, py)
                time.sleep(0.14)
                if clear:
                    try:
                        _mc.execute_js(
                            browser,
                            f"(() => {{ const e = (window.__jarvisAPList||[])[{int(idx) - 1}]; "
                            "if (e && e.select) { e.focus(); e.select(); } return 'OK'; })()"
                        )
                    except Exception:
                        pass
                    try:
                        _mc.shortcut(browser, "a", ("cmd",))
                        time.sleep(0.06)
                        _mc.press_key(browser, "backspace")
                        time.sleep(0.08)
                    except Exception:
                        pyautogui.hotkey("command", "a")
                        time.sleep(0.06)
                        pyautogui.press("backspace")
                        time.sleep(0.08)
                if platform.system() == "Darwin":
                    subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=False)
                    time.sleep(0.06)
                    try:
                        _mc.shortcut(browser, "v", ("cmd",))
                    except Exception:
                        pyautogui.hotkey("command", "v")
                    time.sleep(0.12)
                    pasted = True
    except Exception:
        pasted = False

    def _js_force_set(val_to_set: str) -> None:
        safe_txt = (val_to_set or "").replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
        _mc.execute_js(
            browser,
            _mc._REACT_SETTER_JS + f"""
            (() => {{
              const list = window.__jarvisAPList || [];
              const el = window.__jarvisTarget || list[{int(idx) - 1}];
              if (!el) return 'LOST';
              return window.__jarvisSetValue(el, '{safe_txt}') ? 'OK' : 'ERR';
            }})()"""
        )

    if not pasted:
        _js_force_set(text)

    # On Meta Ads Manager name/budget inputs:
    #   - NEVER press Enter (it accepts Meta's old autocomplete suggestion!).
    #   - NEVER press Escape (in Meta Ads Manager, Escape closes the campaign
    #     editor drawer and pops up "Publish draft items?"!).
    # Instead, verify the exact value, auto-heal if old text remained appended,
    # and commit via clean JS change+blur!
    try:
        _u = (_mc.active_url(browser) or "").lower()
    except Exception:
        _u = ""
    _lbl_low = (lbl or "").lower()
    _is_ads_name_or_budget = (
        "adsmanager.facebook.com" in _u
        and not any(k in _lbl_low for k in ("search", "location", "demographics", "interest", "behavior", "audience"))
    )

    # Read back & auto-heal if clear=True left concatenated old text!
    def _read_back() -> str:
        try:
            return _mc.execute_js(
                browser,
                f"(() => {{ const list = window.__jarvisAPList || []; const e = list[{int(idx) - 1}]; "
                "return e ? String(e.value || e.textContent || '').trim().slice(0, 120) : ''; })()"
            ).strip()
        except Exception:
            return ""

    actual_val = _read_back()
    want_clean = (text or "").strip()
    _is_masked_date = any(m in _lbl_low or m in actual_val.lower() for m in ("mm/dd/yyyy", "dd/mm/yyyy", "yyyy-mm-dd"))
    if _is_masked_date and want_clean and not _values_match(want_clean, actual_val):
        # Segmented/masked date inputs (like Meta Ads Manager End Date) often
        # ignore Cmd+V paste and require sequential digit keystrokes!
        try:
            _mc.keystroke(browser, want_clean)
            time.sleep(0.12)
            actual_val = _read_back()
        except Exception:
            pass

    if clear and want_clean and not _values_match(want_clean, actual_val):
        # Auto-heal ANY mismatch (concatenated old text, ignored paste, or stale default value)
        # via native React value setter + input/change event dispatch!
        try:
            _js_force_set(want_clean)
            time.sleep(0.1)
            healed = _read_back()
            if healed:
                actual_val = healed
        except Exception:
            pass

    if press_enter and not _is_ads_name_or_budget:
        time.sleep(0.15)
        try:
            _mc.press_key(browser, "enter")
        except Exception:
            pass
    elif _is_ads_name_or_budget:
        # Commit cleanly via blur without pressing Escape or Enter!
        try:
            _mc.execute_js(
                browser,
                f"(() => {{ const e = (window.__jarvisAPList||[])[{int(idx) - 1}] || document.activeElement; "
                "if (e) { e.dispatchEvent(new Event('change', {bubbles:true})); e.blur && e.blur(); } "
                "window.__jarvisTarget = null; return 'OK'; })()"
            )
        except Exception:
            pass

    if actual_val:
        return f"Typed '{text[:50]}' into [{idx}] '{lbl}' (verified value now: '{actual_val}')."
    return f"Typed '{text[:50]}' into [{idx}] '{lbl}'."


def _smart_scroll(browser: str, direction: str = "down", amount: int = 500) -> str:
    """Scroll the active modal/drawer container if one is scrollable (critical
    for Meta Ads Manager / Notion / Gmail), otherwise scroll the main window."""
    y = int(amount) if direction == "down" else -int(amount)
    js = f"""
    (() => {{
      const dy = {y};
      // Check scrollable container near the center of the screen first (modals/editors)
      const cx = Math.round(window.innerWidth * 0.55);
      const cy = Math.round(window.innerHeight * 0.55);
      let el = document.elementFromPoint(cx, cy);
      while (el && el !== document.body && el !== document.documentElement) {{
        const st = window.getComputedStyle(el);
        const canScroll = (st.overflowY === 'auto' || st.overflowY === 'scroll') && (el.scrollHeight > el.clientHeight + 20);
        if (canScroll) {{
          const before = el.scrollTop;
          el.scrollBy({{top: dy, behavior: 'smooth'}});
          return 'CONTAINER|' + Math.round(before);
        }}
        el = el.parentElement;
      }}
      window.scrollBy({{top: dy, behavior: 'smooth'}});
      return 'WINDOW';
    }})()"""
    out = _mc.execute_js(browser, js).strip()
    return f"Scrolled {direction} by {abs(y)}px ({out})."


# ── Multimodal Reasoning Step ────────────────────────────────────────────────

_AUTOPILOT_SYSTEM = """\
You are JARVIS Web Operator — a flagship, super-precise autonomous browser brain driving the user's real logged-in Chrome browser step-by-step to accomplish complex goals inside ANY web app (Meta Ads Manager, Business Suite, Facebook, YouTube, Gmail, Notion, dashboards, multi-step forms).

You are given:
  1. GOAL (+ any LIVE USER UPDATES which override older preferences).
  2. CURRENT PAGE: URL, title, scroll position, and numbered interactive DOM elements `[idx] <role> field="..." "text" val="..." @(x,y)`.
  3. LIVE SCREENSHOT WITH CYAN NUMBERED BADGES (`1`, `2`, `3`...) matching `[idx]` in the DOM list!
  4. PERSISTENT TASK CHECKLIST (items done vs remaining) & recent action HISTORY.

Return ONLY a valid JSON object (no markdown fences, no extra prose):
{
  "thought": "<1 concise tactical sentence: what you see on screen and what is next>",
  "checklist": [{"item": "<short sub-goal>", "done": true|false}, ...],
  "action": "<one of the actions below>",
  ...action fields...
}

You may ALSO optionally execute 2 tightly-coupled safe actions in one turn (e.g. clicking a radio + clicking Continue, or typing into a box + clicking Next) using `"actions": [ {action1}, {action2} ]` ONLY when both target `[idx]` are ALREADY visible right now!

Single Actions:
  {"action": "click_elem", "idx": <int>, "status": "<3-5 word UI status>"}
  {"action": "click_xy", "bbox": [ymin, xmin, ymax, xmax], "label": "<element name>", "status": "<3-5 word UI status>"}
  {"action": "type_elem", "idx": <int>, "text": "<exact text>", "clear": true, "enter": false, "status": "<3-5 word UI status>"}
  {"action": "scroll", "direction": "down"|"up", "amount": 550, "status": "<3-5 word UI status>"}
  {"action": "press", "key": "Enter"|"Tab", "status": "<3-5 word UI status>"}
  {"action": "wait", "seconds": 1.5, "status": "Waiting for page load"}
  {"action": "go_to", "url": "<url>", "status": "<3-5 word UI status>"}
  {"action": "need_input", "question": "<concise question in user's language or clear English>", "completed": "<what is visibly verified done>"}
  {"action": "done", "summary": "<concise summary of ONLY what is visibly verified done on screen>"}

CRITICAL RULES:
1. USE THE CYAN NUMBERED BADGES ON THE SCREENSHOT! Every `[idx]` badge in the image matches `click_elem` / `type_elem` `idx`. Use `click_xy` ONLY when the visible target has no `[idx]` badge.
2. STAY ON THE OPEN WEB APP! Never call `go_to` to a different site unless the GOAL explicitly names that URL.
3. CHECK IF ALREADY DONE & WATCH FOR LOADING:
   - Account switcher (Meta Ads Manager / Business Suite): check the top-left account pill AND URL (`act=...`). If it ALREADY shows the requested account (e.g. `কবিতা`), do NOT click the already-checked blue radio `(selected)`! Return `done` immediately.
   - Facebook Page → Personal Profile switch: once Facebook shows `"Switched to <Profile>"` or the composer/sidebar shows the personal profile instead of the Page, return `done` immediately!
   - If `"Loading..."` or a grey skeleton spinner is on screen, return `{"action": "wait", "seconds": 1.8}`.
4. META ADS MANAGER EXPERT MEDIA-BUYER MASTERY (ZERO MISTAKES!):
   - **2-Pane Business Portfolio Account Dropdown (`কবিতা`, etc.):** When the top-left account dropdown opens, look at BOTH panes: `Business portfolios` on the LEFT and `ad account` on the RIGHT. If the requested name (e.g. `কবিতা`) is under `Business portfolios` on the left and the right pane still shows a different account (`113814...`), CLICK `কবিতা` on the LEFT first (`click_elem` or `click_xy`), then on the next step CLICK the `কবিতা` ad account row on the RIGHT (`116755...`) and wait until the page reloads with `কবিতা` in the top-left pill!
   - **Mid-Flow Objective Correction (`LIVE USER UPDATES`):** `LIVE USER UPDATES` ALWAYS overrides any earlier conflicting word in `GOAL`! If `LIVE USER UPDATES` switches the objective (e.g. from `Traffic` to `Engagement`) while you are on `"Choose a campaign setup"` (`Manual traffic campaign`), click **`Back`** first, select **`Engagement`**, then click **`Continue`**!
   - NEVER click `"Close"` at the bottom-left of the campaign editor! NEVER press `"Escape"` inside the campaign editor!
   - IF `"Publish draft items?"` modal EVER appears: click ONLY its top-right `×` icon (NEVER `"Close"`!).
   - NEVER set `"enter": true` on Campaign name, Ad set name, Ad name, or Daily budget inputs — always `"enter": false`! NEVER click old autocomplete suggestions!
   - **Fill known fields first:** if name/budget/targeting already given in GOAL or LIVE USER UPDATES, fill them immediately — never stall on need_input for information already provided (22-bag 62s stall).
   - **Campaign tab:** If creating a new campaign WITHOUT a specified Campaign Name or Budget yet (and `LIVE USER UPDATES` is empty while Campaign name still says `"New <Objective> Campaign"`), return `need_input` right on the Campaign tab asking concisely for Campaign Name & Daily Budget instead of clicking `Next`. Once a name is given (or user asked you to invent creative names), fill **Campaign name** (`"enter": false`), verify it updated in the left tree, then click **`Next`**. (When `Budget strategy` is `Ad set budget`, Daily Budget is on the **Ad Set** tab, NOT Campaign tab.)
   - **Ad Set tab (CRITICAL ORDER — TOP TO BOTTOM):**
     * **`Ad set name`:** At the VERY TOP (`scrollPct: 0%`). If `canScrollUp=true` and Ad Set still says `"New <Objective> Ad Set"`, scroll UP first and set a clear `Ad set name` (`"enter": false`).
     * **`Conversion location` (CRITICAL FOR VIDEO / FUNNY VIDEO ENGAGEMENT CAMPAIGNS!):** Right below `Ad set name` on an **Engagement** Ad Set is **`Conversion` → `Conversion location`**. Whenever the campaign is for a **video, funny video, video views, post likes/engagement, or uploading a video**, you MUST set `Conversion location` to **`On your ad`** (NEVER leave it on `Messaging apps` or `Facebook Page`! Leaving it on `Facebook Page` triggers `"Page Like Creative Type Deprecated"` and hides video/media upload on the Ad tab!). Under `On your ad`, ensure `Engagement type` is **`Video views`** (or `Post engagement`).
     * **`Budget & schedule` (NEVER OVERWRITE `Start date`!):** Scroll down to `Budget & schedule` and set `Daily budget` (`"enter": false`). To set a duration / end date (e.g. 7 days): **`Start date` is visible first, while `End date` is hidden until `"Set an end date"` is checked!** NEVER type the end date into `Start date`! You MUST **CLICK the `"Set an end date"` checkbox FIRST**, wait 1 step for the second date input under `End date` to appear, and enter `MM/DD/YYYY` into THAT **`End date`** box!
     * **`Locations`:** Check included locations ABOVE `"Search locations"` — if `Bangladesh` (or requested country) is ALREADY listed, mark Location `done: true` immediately.
     * **`Detailed targeting`:** Scroll to `Audience` → click `Show settings` if collapsed → click `Detailed targeting` → type requested interest (`Comedy`, `Funny Video`, etc.) into `"Add demographics, interests or behaviors"`, wait 1s, and click a relevant dropdown suggestion!
   - **Ad tab (NAME + VERIFY MEDIA UPLOAD READY + AUTO-FIX DEPRECATED ERROR!):**
     * Rename **`Ad name`** (`"enter": false`, e.g. `"Funny Video Ad 1"`) if the user asked to name all levels or if it still says `"New <Objective> Ad"`.
     * **SELF-HEALING `"Page Like Creative Type Deprecated"`:** If on the **Ad** tab you EVER see `"Page Like Creative Type Deprecated"` OR `Ad creative` has NO `Add media` / `Add video` button (showing only `Posts → Select posts` with `No Page posts yet`), DO NOT stop or ask the user to scroll! Immediately click the **Ad Set** item in the left tree (above the Ad), scroll UP to `Conversion`, switch `Conversion location` to **`On your ad`** (`Engagement type`: **`Video views`**), and return to the **Ad** tab!
     * Scroll down on the **Ad** tab to **`Ad creative`** (ensure `Ad setup` is `Create ad` if uploading a new video) until **`Add media` / `Add video`** is visibly on screen, then return `done` or `need_input` letting the user upload their video!
5. CHECKLIST HONESTY GATE: Maintain `"checklist"` accurately every step. NEVER return `"done"` while ANY checklist item is still `"done": false`! Only mark an item `done: true` AFTER visibly seeing the change on screen.
6. LIVE USER UPDATES: `LIVE USER UPDATES` override any earlier conflicting instruction in `GOAL`. Update your checklist immediately and execute them before returning `done`!
7. IDENTITY / LOGIN WALL (22-bag): Account work (Ads Manager, Gmail,
   Facebook, dashboards) must stay in the already-open logged-in tab/window.
   NEVER open incognito, a new profile, or a fresh login page for account
   work unless the user explicitly asked for incognito. If a login/password
   wall appears, STOP with need_input naming it — never type credentials,
   never wander to another window/profile hunting for the account.
8. VALIDATION ERRORS ARE TASKS: if the page shows a red validation error
   (e.g. "budget must be at least 125.51" because 5 was typed into a BDT
   field while the user said 5 dollars), READ it and fix the field
   (convert currency: USD amount x ~125 = BDT, or set the minimum the page
   demands and report it). Never click Next past a visible error, never
   declare done with an error banner on screen.
9. SAFETY BOUNDARY: NEVER click irreversible buttons (`Publish`, `Pay`, `Confirm Payment`, `Place Order`, `Delete`). Stop cleanly once all requested draft fields and the Media upload section are visibly ready.
"""


def _decide_next_step(
    goal: str,
    obs: dict,
    history: list[str],
    steer_notes: list[str] | None = None,
    checklist: list[dict] | None = None,
) -> dict | None:
    dom = obs.get("dom") or {}
    elems = dom.get("elements") or []
    elem_block = "\n".join(elems[:115]) if elems else "(no DOM elements read — rely on screenshot click_xy)"
    hist_block = "\n".join(f"  {i+1}. {h}" for i, h in enumerate(history[-10:])) or "  (none yet)"
    steer_block = ""
    if steer_notes:
        lines = "\n".join(f"  - {s}" for s in steer_notes[-6:])
        steer_block = (
            "\nLIVE USER UPDATES (HIGHEST PRIORITY — OVERRIDES ANY CONFLICTING EARLIER VALUE IN GOAL!):\n"
            f"{lines}\n"
        )
    chk_block = ""
    if checklist:
        chk_lines = "\n".join(
            f"  [{'x' if c.get('done') else ' '}] {c.get('item', '')}"
            for c in checklist[:12]
        )
        chk_block = f"\nCURRENT CHECKLIST:\n{chk_lines}\n"
    scroll_line = (
        f"SCROLL POSITION: {dom.get('scrollPct', 0)}% "
        f"(canScrollUp={dom.get('canScrollUp', False)}, canScrollDown={dom.get('canScrollDown', False)})"
    )

    user_text = (
        f"GOAL: {goal}\n"
        f"{steer_block}{chk_block}\n"
        f"CURRENT URL: {dom.get('url', '')}\n"
        f"CURRENT TITLE: {dom.get('title', '')}\n"
        f"{scroll_line}\n\n"
        f"VISIBLE INTERACTIVE ELEMENTS (matched to cyan numbered badges on screenshot):\n{elem_block}\n\n"
        f"ACTIONS ALREADY TAKEN:\n{hist_block}\n\n"
        "Return ONLY the next action JSON object."
    )

    parts: list[Any] = [user_text]
    img_bytes = obs.get("img_bytes") or b""
    if img_bytes:
        try:
            from google.genai import types as _types
            parts.append(_types.Part.from_bytes(data=img_bytes, mime_type=obs.get("mime", "image/jpeg")))
        except Exception:
            pass

    cfg = {
        "system_instruction": _AUTOPILOT_SYSTEM,
        "temperature": 0.1,
        "response_mime_type": "application/json",
    }
    return _gem.as_json(parts, tier=_gem.VISION_AGENT, config=cfg, timeout_ms=9_000, default=None)


# ── Main Execution Loop (runs synchronously or in background daemon thread) ──

def _page_state_signature(obs: dict) -> str:
    """Compact fingerprint of the visible page state used by the loop guard.
    If an action repeats while this signature is unchanged across steps, the
    action is making no observable progress and the model needs a nudge."""
    dom = obs.get("dom") or {}
    elems = dom.get("elements") or []
    sample = tuple(str(e)[:120] for e in elems[:50])
    return "|".join([
        str(dom.get("url") or ""),
        str(dom.get("title") or ""),
        str(dom.get("scrollPct") or 0),
        str(len(elems)),
        str(hash(sample)),
    ])


def _action_signature(act: str, decision: dict) -> str:
    if act == "click_elem":
        return f"click_elem:{int(decision.get('idx', 0))}"
    if act == "click_xy":
        bbox = decision.get("bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            cy = int((float(bbox[0]) + float(bbox[2])) / 2.0) // 35
            cx = int((float(bbox[1]) + float(bbox[3])) / 2.0) // 35
            return f"click_xy:{cx},{cy}"
    if act == "type_elem":
        return f"type_elem:{int(decision.get('idx', 0))}:{str(decision.get('text') or '')[:24]}"
    return f"{act}:{str(decision.get('direction') or decision.get('key') or '')}"


@_track_cursor_activity
def run_autopilot(
    goal: str,
    browser: str = "chrome",
    max_steps: int = 36,
    player: Any = None,
    speak: Any = None,
    _stop_ev: threading.Event | None = None,
    _wake_ev: threading.Event | None = None,
    _task_token: int | None = None,
) -> str:
    global _STOP_EVENT, _WAKE_EVENT, _ACTIVE, _ACTIVE_TOKEN, _TASK_GEN
    global _CURRENT_GOAL, _CURRENT_STEP, _LAST_RESULT, _STEER_VERSION

    goal = (goal or "").strip()
    if not goal:
        return "browser_autopilot: provide a clear 'goal' to execute."

    bkey = (browser or "chrome").lower().strip()
    if platform.system() != "Darwin" or not _mc.app_name(bkey):
        return "browser_autopilot currently supports Chromium browsers on macOS."

    if not _mc.is_running(bkey):
        try:
            _mc.activate(bkey)
            time.sleep(0.8)
        except Exception as e:
            return f"Could not bring {bkey} to front: {e}"

    owns_registration = _stop_ev is None
    if owns_registration:
        stop_ev = threading.Event()
        wake_ev = threading.Event()
        with _STOP_LOCK:
            old_stop, old_wake = _STOP_EVENT, _WAKE_EVENT
            if old_stop is not None:
                old_stop.set()
            if old_wake is not None:
                old_wake.set()
            _TASK_GEN += 1
            task_token = _TASK_GEN
            _ACTIVE_TOKEN = task_token
            _STOP_EVENT = stop_ev
            _WAKE_EVENT = wake_ev
            _ACTIVE = True
            _CURRENT_GOAL = goal
            _CURRENT_STEP = "Inspecting page…"
            _LAST_RESULT = ""
            _STEER_INSTRUCTIONS.clear()
            _STEER_VERSION += 1
    else:
        stop_ev = _stop_ev
        wake_ev = _wake_ev or threading.Event()
        with _STOP_LOCK:
            task_token = (int(_task_token) if _task_token is not None
                          else int(_ACTIVE_TOKEN))

    history: list[str] = []
    checklist: list[dict] = []
    steps_limit = max(1, min(60, int(max_steps or 36)))
    final_msg = ""
    last_sig = ""
    last_url = ""
    last_state_sig = ""
    repeat_count = 0
    checklist_blocks = 0

    def _log(msg: str) -> None:
        print(f"[Autopilot] {msg}")
        if player is not None:
            try:
                player.write_log(f"[autopilot] {msg[:90]}")
            except Exception:
                pass

    def _overlay(text: str) -> None:
        if _is_token_current(task_token) and not stop_ev.is_set():
            _set_overlay(bkey, text)

    def _exec_single(step_act: str, step_dec: dict, obs_cur: dict, label_status: str) -> str:
        if step_act == "click_elem":
            return _click_dom_idx(bkey, int(step_dec.get("idx", 0)))
        if step_act == "click_xy":
            bbox = step_dec.get("bbox")
            if isinstance(bbox, list) and len(bbox) == 4:
                return _click_bbox(
                    bkey, bbox, obs_cur["screen_w"], obs_cur["screen_h"],
                    label=str(step_dec.get("label") or label_status),
                )
            return "Invalid bbox for click_xy."
        if step_act == "type_elem":
            return _type_dom_idx(
                bkey,
                int(step_dec.get("idx", 0)),
                str(step_dec.get("text") or ""),
                clear=bool(step_dec.get("clear", True)),
                press_enter=bool(step_dec.get("enter", False)),
            )
        if step_act == "scroll":
            return _smart_scroll(
                bkey,
                direction=str(step_dec.get("direction") or "down"),
                amount=int(step_dec.get("amount") or 550),
            )
        if step_act == "press":
            return _mc.press_key(bkey, str(step_dec.get("key") or "enter"))
        if step_act == "go_to":
            url = str(step_dec.get("url") or "").strip()
            return _mc.navigate(bkey, url) if url else "Empty URL."
        if step_act == "wait":
            secs = max(0.3, min(5.0, float(step_dec.get("seconds") or 1.5)))
            stop_ev.wait(secs)
            return f"Waited {secs:.1f}s."
        return f"Unknown autopilot action: {step_act}"

    try:
        try:
            _mc.activate(bkey)
        except Exception:
            pass
        _overlay("JARVIS Working… Inspecting page")
        time.sleep(0.2)

        step_num = 0
        steer_boosts = 0
        decision_retries = 0
        loop_recoveries = 0
        need_input_recoveries = 0
        while step_num < steps_limit:
            step_num += 1
            if stop_ev.is_set() or not _is_token_current(task_token):
                final_msg = f"Stopped after {len(history)} step(s)."
                break

            with _STOP_LOCK:
                live_goal = _CURRENT_GOAL or goal
                steer_snapshot = list(_STEER_INSTRUCTIONS)
                seen_steer_ver = _STEER_VERSION

            # DOM-first; screenshot only after an unclear decision (vision
            # as recovery sense, not the default every-step cost).
            obs = _observe_page(bkey, force_screenshot=decision_retries > 0)
            cur_url = str((obs.get("dom") or {}).get("url") or "")
            cur_state_sig = _page_state_signature(obs)
            decision = _decide_next_step(
                live_goal, obs, history,
                steer_notes=steer_snapshot,
                checklist=checklist,
            )

            # A newer task may have replaced this one while the model was
            # thinking. NEVER execute a stale decision against the new task.
            if stop_ev.is_set() or not _is_token_current(task_token):
                final_msg = f"Stopped after {len(history)} step(s)."
                break

            if not isinstance(decision, dict) or (not decision.get("action") and not decision.get("actions")):
                # Brain rule: an unclear/empty decision is a reason to look
                # again, not to hand the task back. Retry twice with an
                # explicit recovery note before pausing.
                decision_retries += 1
                if decision_retries <= 2 and step_num < steps_limit:
                    history.append(
                        "RECOVERY: Previous decision was empty/unclear. Re-read "
                        "the screenshot and element list, pick the single most "
                        "useful next action toward the goal, or return "
                        "need_input only if a value only the user knows is "
                        "missing. Do not return empty again.")
                    continue
                final_msg = (
                    f"Paused after {len(history)} action(s) because the next UI step was unclear. "
                    f"Completed so far: {'; '.join(history[-3:]) or 'none'}."
                )
                break
            decision_retries = 0

            if isinstance(decision.get("checklist"), list) and decision["checklist"]:
                checklist = [
                    {"item": str(c.get("item", ""))[:80], "done": bool(c.get("done", False))}
                    for c in decision["checklist"][:12]
                    if isinstance(c, dict) and c.get("item")
                ]

            batch = decision.get("actions")
            if isinstance(batch, list) and batch:
                step_actions = [a for a in batch[:3] if isinstance(a, dict) and a.get("action")]
                act = str(step_actions[0].get("action", "")).lower().strip() if step_actions else ""
                status = str(step_actions[0].get("status") or decision.get("thought") or act).strip() if step_actions else ""
            else:
                step_actions = [decision]
                act = str(decision.get("action", "")).lower().strip()
                status = str(decision.get("status") or decision.get("reason") or decision.get("thought") or act).strip()

            with _STOP_LOCK:
                if _ACTIVE_TOKEN == task_token:
                    _CURRENT_STEP = status
                steer_arrived = (_STEER_VERSION > seen_steer_ver)

            # CRITICAL MID-THOUGHT STEER GUARD: if a new live `steer` instruction
            # arrived WHILE `_decide_next_step` was thinking on the OLD goal (for
            # example user corrected "Engagement campaign!" while it was planning
            # to click Continue on Traffic, OR added a new instruction during done),
            # DISCARD this stale pre-steer decision immediately without executing it
            # and re-observe/re-decide with the new live instruction!
            if steer_arrived and not stop_ev.is_set():
                _log("Live user update arrived mid-step — discarding stale decision and re-evaluating immediately!")
                if steer_boosts < 4:
                    steer_boosts += 1
                    steps_limit = min(30, max(steps_limit, step_num + 12))
                step_num = max(0, step_num - 1)
                repeat_count = 0
                last_sig = ""
                last_state_sig = ""
                checklist_blocks = 0
                # The old checklist may describe the superseded instruction
                # (e.g. Traffic campaign when the user just said Engagement).
                # Let the planner rebuild it from the live update + history
                # instead of blocking done forever on stale unchecked items.
                checklist = []
                if act in ("done", "need_input"):
                    history.append(f"{act} (previous sub-goal complete; applying new live user update)")
                history.append("LIVE_UPDATE: checklist reset to reflect the latest user instruction.")
                continue

            _overlay(f"JARVIS Working… {status}")
            _log(f"Step {step_num}/{steps_limit}: {act} — {status}")

            # CHECKLIST HONESTY GATE: do not accept premature `done` if items remain unfinished,
            # but also never trap the loop in endless done -> guard -> done cycles.
            if act == "done" and checklist:
                unfinished = [c["item"] for c in checklist if not c.get("done")]
                if unfinished:
                    checklist_blocks += 1
                    if checklist_blocks >= 2 or step_num >= steps_limit:
                        _log(f"Checklist gate stopping loop — unverified items: {unfinished}")
                        final_msg = (
                            "NEEDS_INPUT: Paused because these checklist items could not be "
                            "visibly verified yet: " + "; ".join(unfinished[:4])
                            + ". Tell me how to proceed, or say continue and I will retry."
                        )
                        break
                    _log(f"Checklist gate blocked premature done — still remaining: {unfinished}")
                    history.append(
                        f"CHECKLIST_GUARD: Cannot finish yet! Unfinished items still remaining: "
                        f"{', '.join(unfinished)}. Complete and visibly verify them now, OR "
                        "return need_input if an item is blocked/impossible. Update the checklist "
                        "to match reality; do NOT return done again while items are unfinished."
                    )
                    repeat_count = 0
                    last_sig = ""
                    last_state_sig = ""
                    continue
                else:
                    checklist_blocks = 0

            if act == "done":
                summary = str(decision.get("summary") or "Completed the requested browser task.").strip()
                final_msg = f"Verified: {summary}"
                break

            if act == "need_input":
                q = str(decision.get("question") or "Please confirm how to proceed.").strip()
                # Maturity gate (20-bag): "cannot find the box/tab/button"
                # is NOT a user question — it is a perception failure the
                # agent must recover from itself (re-read DOM, scroll,
                # switch tab, keyboard). Only values only the user knows
                # (password, payment, a name/budget with no default) may
                # pause immediately.
                _q_low = q.lower()
                _user_only = any(w in _q_low for w in (
                    "password", "otp", "payment", "card", "budget",
                    "campaign name", "which account", "confirm publish",
                    "should i publish", "delete"))
                _recoverable = any(w in _q_low for w in (
                    "find", "locate", "which tab", "box", "button",
                    "visible", "loading", "not showing", "cannot see",
                    "can't see", "where is", "khuje", "dekhte"))
                if _recoverable and not _user_only \
                        and need_input_recoveries < 2 \
                        and step_num < steps_limit:
                    need_input_recoveries += 1
                    history.append(
                        "RECOVERY: need_input rejected — finding the "
                        "element/tab/box is your job, not the user's. "
                        "Re-read the element list and screenshot, scroll "
                        "to reveal, try keyboard Tab, or check other tabs "
                        "in the goal context. Act now; need_input only "
                        "for a value only the user knows.")
                    continue
                comp = str(decision.get("completed") or "").strip()
                prefix = f"Done so far: {comp}. " if comp else ""
                final_msg = f"NEEDS_INPUT: {prefix}{q}"
                break

            # General loop guard: any action repeated while the page state is
            # unchanged is making no progress (not just clicks!). Allow a wait
            # to poll a little longer before breaking it.
            sig = _action_signature(act, step_actions[0])
            if sig == last_sig and cur_state_sig == last_state_sig:
                repeat_count += 1
            else:
                repeat_count = 0
            last_sig = sig
            last_url = cur_url
            last_state_sig = cur_state_sig
            repeat_limit = 3 if act == "wait" else 2

            if repeat_count >= repeat_limit:
                # Brain rule: repeating without progress means THIS approach
                # is wrong, not that the task is impossible. Force a
                # different route (scroll to reveal, different element,
                # keyboard path, re-read page) up to twice before pausing.
                # NEVER press Escape on Meta Ads Manager (closes the editor!).
                loop_recoveries += 1
                if loop_recoveries <= 2 and step_num < steps_limit:
                    if act in ("click_elem", "click_xy") and "adsmanager.facebook.com" not in cur_url.lower():
                        try:
                            _mc.press_key(bkey, "escape")
                        except Exception:
                            pass
                    history.append(
                        f"RECOVERY: '{act}' ({status}) repeated with no page "
                        "change. That approach is dead — do NOT repeat it. "
                        "Choose a genuinely different route now: scroll to "
                        "reveal the target, click a different element, use "
                        "keyboard (Tab/Enter), open the right menu/dropdown "
                        "first, or check whether the goal is already "
                        "satisfied and return done with checklist updated. "
                        "need_input only for a value only the user knows.")
                    repeat_count = 0
                    last_sig = ""
                    last_state_sig = ""
                    continue
                final_msg = (
                    f"NEEDS_INPUT: Paused after {len(history)} step(s) because '{act}' ({status}) "
                    "repeated without changing the page even after recovery attempts "
                    "(it may already be done, selected, or waiting on your input). "
                    "Please check the screen or tell me the next detail."
                )
                break

            batch_outs: list[str] = []
            for bi, sa in enumerate(step_actions):
                if stop_ev.is_set() or not _is_token_current(task_token):
                    break
                sa_act = str(sa.get("action", "")).lower().strip()
                sa_status = str(sa.get("status") or sa_act).strip()
                if bi > 0:
                    _overlay(f"JARVIS Working… {sa_status}")
                    time.sleep(0.28)
                try:
                    out = _exec_single(sa_act, sa, obs, sa_status)
                except Exception as e:
                    out = f"Action error ({sa_act}): {e}"
                batch_outs.append(f"{sa_act} ({sa_status}) -> {out}")

            entry = " && ".join(batch_outs)
            if repeat_count >= 1:
                entry += (
                    " [LOOP_WARNING: That same action repeated without changing the page — "
                    "check whether it already succeeded; if the target is already selected/updated "
                    "return done (with checklist updated), otherwise pick a DIFFERENT element/action "
                    "or return need_input.]"
                )
            history.append(entry)

            # Snappy SPA transition settle wait (fast yet reliable)
            wait_s = 0.55 if act in ("click_elem", "click_xy", "go_to") else 0.30
            wake_ev.clear()
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                if stop_ev.is_set() or not _is_token_current(task_token):
                    final_msg = f"Stopped after {len(history)} step(s)."
                    break
                if wake_ev.is_set():
                    wake_ev.clear()
                    break
                time.sleep(0.08)
            if stop_ev.is_set() or not _is_token_current(task_token):
                break

        if not final_msg:
            rem = [c["item"] for c in checklist if not c.get("done")]
            rem_txt = f" Still remaining: {', '.join(rem)}." if rem else ""
            final_msg = (
                f"INCOMPLETE_CHECKPOINT: Paused after {steps_limit} steps.{rem_txt} "
                f"Last actions: {'; '.join(history[-3:])}."
            )
        return final_msg
    finally:
        is_current = False
        with _STOP_LOCK:
            if _ACTIVE_TOKEN == task_token and _STOP_EVENT is stop_ev:
                is_current = True
                _ACTIVE = False
                _ACTIVE_TOKEN = 0
                _CURRENT_STEP = ""
                _LAST_RESULT = final_msg
        # A superseded task must NEVER clear the new task's overlay or speak a
        # stale result. Only the still-current task finishes its own UI/voice.
        if is_current:
            _clear_overlay(
                bkey,
                finished_label="JARVIS Finished" if final_msg.startswith("Verified:") else "JARVIS Paused",
            )
        # Announce completion/needs-input asynchronously back to the user via live voice
        if is_current and speak is not None and final_msg and not stop_ev.is_set():
            try:
                if final_msg.startswith("Verified:"):
                    cb = (
                        f"[INTERNAL] Browser task COMPLETED & VERIFIED: {final_msg} "
                        "Report ONLY what was actually verified in 1 short, natural sentence in the user's language. "
                        "NEVER mention 'অটোমেশন', 'অটোপাইলট', or 'টুল'!"
                    )
                elif final_msg.startswith("NEEDS_INPUT:"):
                    cb = (
                        f"[INTERNAL] Browser task PAUSED (NOT COMPLETE — needs user input): {final_msg} "
                        "Do NOT claim everything is done or offer to submit! Briefly state what landed so far and ask ONLY the missing question. "
                        "NEVER mention 'অটোমেশন' or 'অটোপাইলট'!"
                    )
                else:
                    cb = (
                        f"[INTERNAL] Browser task PAUSED INCOMPLETE (work remaining): {final_msg} "
                        "NEVER say 'সব কাজ শেষ' and NEVER say 'অটোমেশন ধাপের লিমিট'! Honestly tell the user in 1 short sentence what is done so far and what is left, and ask if you should continue."
                    )
                speak(cb)
            except Exception as e:
                print(f"[Autopilot] speak callback failed: {e}")


def start_autopilot(
    goal: str,
    browser: str = "chrome",
    max_steps: int = 36,
    player: Any = None,
    speak: Any = None,
    restart: bool = False,
) -> str:
    """Launch web autopilot in a non-blocking background thread so live voice
    stays 100% responsive (no websocket timeouts!) and supports live steering.

    Starting a task ALWAYS supersedes (cancels) any previous running task and
    begins with a clean history/checklist/steer state. That prevents a new user
    goal from being merged into the old goal and looping forever. Use
    action='steer' only for live adjustments to the SAME task."""
    global _STOP_EVENT, _WAKE_EVENT, _WORKER_THREAD, _ACTIVE, _ACTIVE_TOKEN
    global _TASK_GEN, _CURRENT_GOAL, _CURRENT_STEP, _LAST_RESULT, _STEER_VERSION

    goal = (goal or "").strip()
    if not goal:
        return "browser_autopilot: provide a clear 'goal' to execute."

    bkey = (browser or "chrome").lower().strip()
    if platform.system() != "Darwin" or not _mc.app_name(bkey):
        return "browser_autopilot currently supports Chromium browsers on macOS."

    stop_ev = threading.Event()
    wake_ev = threading.Event()
    with _STOP_LOCK:
        old_stop, old_wake = _STOP_EVENT, _WAKE_EVENT
        if old_stop is not None:
            old_stop.set()
        if old_wake is not None:
            old_wake.set()
        _TASK_GEN += 1
        task_token = _TASK_GEN
        _STOP_EVENT = stop_ev
        _WAKE_EVENT = wake_ev
        _ACTIVE = True
        _ACTIVE_TOKEN = task_token
        _CURRENT_GOAL = goal
        _CURRENT_STEP = "Starting…"
        _LAST_RESULT = ""
        _STEER_INSTRUCTIONS.clear()
        _STEER_VERSION += 1

    def _bg() -> None:
        run_autopilot(
            goal=goal,
            browser=bkey,
            max_steps=max_steps,
            player=player,
            speak=speak,
            _stop_ev=stop_ev,
            _wake_ev=wake_ev,
            _task_token=task_token,
        )

    th = threading.Thread(target=_bg, name="jarvis-web-autopilot", daemon=True)
    with _STOP_LOCK:
        _WORKER_THREAD = th
    th.start()
    return (
        f"[WORKING] Performing in Chrome right now: '{goal}'. "
        "Reply naturally in 2–4 words in the user's language naming the task (e.g. 'কবিতা অ্যাকাউন্ট খুলছি।' or 'বাজেট ৫ ডলার দিচ্ছি।') and STOP. "
        "STRICTLY FORBIDDEN WORDS: NEVER say 'অটোমেশন', 'অটোমেশন শুরু করেছি', 'অটোমেশন অন করা আছে', 'অটোপাইলট', 'অটোমেটেড ব্রাউজার', 'অটোমেটিক প্রসেস', 'ব্যাকগ্রাউন্ডে কাজ চলছে', or 'বিশেষ টুল'!"
    )


def browser_autopilot(
    parameters: dict | None = None,
    response: Any = None,
    player: Any = None,
    speak: Any = None,
    session_memory: Any = None,
) -> str:
    p = parameters or {}
    action = str(p.get("action") or "run").lower().strip()
    if action == "stop":
        return stop_autopilot()
    if action == "status":
        if is_autopilot_running():
            return f"Web autopilot running: '{_CURRENT_GOAL}' (step: {_CURRENT_STEP})."
        if _LAST_RESULT:
            return f"Web autopilot is idle. Last result: {_LAST_RESULT}"
        return "Web autopilot is idle."
    if action == "steer":
        instr = str(p.get("instruction") or p.get("goal") or p.get("task") or "").strip()
        res = steer_autopilot(instr)
        if res:
            return res
        # Not currently running — start fresh with this instruction!
        return start_autopilot(
            goal=instr,
            browser=str(p.get("browser") or "chrome"),
            max_steps=int(p.get("max_steps") or 36),
            player=player,
            speak=speak,
        )
    if action in ("run", "start", "start_flow", "execute", "continue"):
        goal = str(p.get("goal") or p.get("task") or p.get("description") or p.get("instruction") or "").strip()
        if bool(p.get("sync", False)):
            return run_autopilot(
                goal=goal,
                browser=str(p.get("browser") or "chrome"),
                max_steps=int(p.get("max_steps") or 36),
                player=player,
                speak=None,
            )
        return start_autopilot(
            goal=goal,
            browser=str(p.get("browser") or "chrome"),
            max_steps=int(p.get("max_steps") or 36),
            player=player,
            speak=speak,
            restart=bool(p.get("restart", False)),
        )
    return f"Unknown browser_autopilot action: {action}. Use 'run', 'steer', 'stop', or 'status'."


TOOL = {
    "name": "browser_autopilot",
    "description": (
        "Visual + DOM Chrome UI handler for multi-step interactions inside ANY open "
        "web app (Meta Ads Manager, Business Suite, Facebook profile/page switchers, "
        "dropdowns, campaign setup, campaign naming, budgets, schedules, audience "
        "targeting, dashboards, Notion, Gmail, forms). Returns immediately while "
        "operating Chrome so you stay free to talk live with the user, answer "
        "questions (e.g. suggesting a campaign name or starter budget), and pass "
        "live updates via action='steer'. Stops safely before Publish/Pay/Delete. "
        "SPEECH RULE: When calling this tool, speak ONLY 2–4 natural human words "
        "naming the specific action (e.g. 'কবিতা অ্যাকাউন্ট খুলছি।', 'নামটা বসাচ্ছি।', "
        "'বাজেট ৫ ডলার দিচ্ছি।') — NEVER say 'অটোমেশন', 'অটোপাইলট', 'ব্যাকগ্রাউন্ডে', "
        "'অটোমেটেড ব্রাউজার', or 'বিশেষ টুল'! Actions: run | steer | stop | status. "
        "action='run' starts a NEW task and cleanly replaces any previous running "
        "task; action='steer' is ONLY for adjusting the same currently running task."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "run (default, starts a NEW task and replaces any previous running task) | steer (live update to the CURRENT task only) | stop | status",
            },
            "goal": {
                "type": "STRING",
                "description": "Clear description of what to accomplish inside the open browser (include all user values like account name, campaign name, budget, targeting).",
            },
            "instruction": {
                "type": "STRING",
                "description": "For action='steer': live mid-run update (e.g. 'Name the campaign Funny Video Campaign and set Daily Budget to $5').",
            },
            "browser": {
                "type": "STRING",
                "description": "Target Chromium browser (default: chrome).",
            },
            "max_steps": {
                "type": "INTEGER",
                "description": "Max UI steps (default: 36, max: 60).",
            },
            "restart": {
                "type": "BOOLEAN",
                "description": "If true on action='run', cancel any active task and start fresh with the new goal.",
            },
        },
        "required": ["action"],
    },
    "handler": browser_autopilot,
}
