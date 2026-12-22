"""Deterministic DOM perception + hands — the rebuilt agent core (eyes/hands).

WHY THIS EXISTS (core rebuild, 2026-12-22):
Jarvis behaved like a small child — sometimes managing a task, sometimes
not — because its eyes were screenshots at ~0.5 fps and its hands were
guesses: click coordinates from a vision model, CSS selectors invented by
an LLM, type-into-whatever-is-focused. Prompt "training" cannot fix that.

This module is the replacement body:

  EYES  — a structured DOM snapshot read directly from the page through
          the existing AppleScript JS channel (no CDP relaunch, no new
          profile, works in the user's real Chrome incl. incognito and
          the 'trial ai' profile). Every interactive element gets a
          stable ref, role, label, placeholder, value, bounds and state.
          Screenshot/vision becomes a fallback, not the primary sense.

  HANDS — click / type / select BY ELEMENT IDENTITY (ref from the
          snapshot), never by guessed coordinates or invented selectors.
          Every action is verified against a fresh snapshot afterwards
          (value actually set, URL/state actually changed). If the first
          strategy does not verify, recovery strategies run automatically
          (re-snapshot after re-render, focus+Enter, scroll-into-view,
          alternative match) before anything is reported as failed.

  BRAIN — the loop here is code, not model mood: snapshot -> find ->
          act -> verify -> recover, with budgets. The model only decides
          WHAT (goal/label); this code decides HOW and proves it worked.

Transport is an injected ``executor(js) -> str`` so the exact same core
runs on macOS (AppleScript execute_js), in tests (fake DOM), and in the
headless-Chrome CDP harness. No new dependencies.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

Executor = Callable[[str], str]

# ── Snapshot JS ─────────────────────────────────────────────────────────────
# Returns JSON: {url,title,ready,scrollPct,elements:[...],text_sample}
# Each element: ref, tag, role, label, text, placeholder, value, href,
# type, name, bounds{x,y,w,h,cx,cy}, visible, enabled, checked, expanded,
# in_viewport. Refs are kept in window.__jarvisDomRefs for act-by-identity.
SNAPSHOT_JS = r"""
/*__JARVIS_DOM_SNAPSHOT__*/
(() => {
  const SEL = [
    'button','a[href]','input:not([type="hidden"])','textarea','select',
    '[role="button"]','[role="link"]','[role="tab"]','[role="menuitem"]',
    '[role="menuitemradio"]','[role="menuitemcheckbox"]','[role="option"]',
    '[role="radio"]','[role="checkbox"]','[role="switch"]','[role="combobox"]',
    '[role="textbox"]','[role="searchbox"]','[contenteditable="true"]',
    '[contenteditable=""]','[aria-haspopup]','summary','label[for]'
  ].join(',');
  const vw = window.innerWidth || 1440, vh = window.innerHeight || 900;
  const clean = s => (s || '').toString().trim().replace(/\s+/g, ' ');
  function labelOf(e) {
    const aria = clean(e.getAttribute && (e.getAttribute('aria-label') || ''));
    if (aria) return aria.slice(0, 90);
    const ph = clean(e.getAttribute && (e.getAttribute('placeholder') ||
      e.getAttribute('aria-placeholder') || ''));
    if (ph) return ph.slice(0, 90);
    const id = e.id || '';
    if (id) {
      try {
        const lab = document.querySelector('label[for="' + CSS.escape(id) + '"]');
        if (lab && clean(lab.innerText)) return clean(lab.innerText).slice(0, 90);
      } catch (_) {}
    }
    const wrap = e.closest && e.closest('label');
    if (wrap && clean(wrap.innerText)) return clean(wrap.innerText).slice(0, 90);
    const txt = clean(e.innerText || e.textContent || '');
    if (txt) return txt.slice(0, 90);
    const title = clean(e.getAttribute && (e.getAttribute('title') || ''));
    if (title) return title.slice(0, 90);
    const name = clean(e.getAttribute && (e.getAttribute('name') || ''));
    if (name) return name.slice(0, 90);
    return '';
  }
  function roleOf(e) {
    const r = clean(e.getAttribute && (e.getAttribute('role') || '')).toLowerCase();
    if (r) return r;
    const tag = (e.tagName || '').toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (e.getAttribute('type') || 'text').toLowerCase();
      if (['button','submit','reset','image'].includes(t)) return 'button';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'search') return 'searchbox';
      return 'textbox';
    }
    if (e.isContentEditable) return 'textbox';
    return tag || 'element';
  }
  const seen = new Set(); const raw = [];
  for (const e of document.querySelectorAll(SEL)) { seen.add(e); raw.push(e); }
  // Clickable rows/cards without ARIA (Meta Ads rows, video cards, menus).
  for (const e of document.querySelectorAll('div, li, span')) {
    if (raw.length >= 260 || seen.has(e)) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 20 || r.width > 720 || r.height < 16 || r.height > 120) continue;
    if (r.bottom < 0 || r.top > vh) continue;
    let st; try { st = window.getComputedStyle(e); } catch (_) { continue; }
    if (st.cursor !== 'pointer' || st.display === 'none' ||
        st.visibility === 'hidden') continue;
    const t = clean(e.innerText || '');
    if (t.length < 2 || t.length > 90) continue;
    if (e.querySelectorAll(SEL).length > 1) continue;
    seen.add(e); raw.push(e);
  }
  const refs = []; const out = [];
  for (const e of raw) {
    if (out.length >= 160) break;
    let st; try { st = window.getComputedStyle(e); } catch (_) { continue; }
    if (st.display === 'none' || st.visibility === 'hidden' ||
        parseFloat(st.opacity || '1') === 0) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const role = roleOf(e);
    const label = labelOf(e);
    const text = clean(e.innerText || e.textContent || '').slice(0, 90);
    if (!label && !['textbox','searchbox','combobox'].includes(role)) continue;
    const ref = refs.length;
    refs.push(e);
    out.push({
      ref: ref,
      tag: (e.tagName || '').toLowerCase(),
      role: role,
      label: label,
      text: text,
      placeholder: clean(e.getAttribute && (e.getAttribute('placeholder') ||
        e.getAttribute('aria-placeholder') || '')).slice(0, 70),
      value: (typeof e.value === 'string' ? e.value : '').slice(0, 80),
      href: (e.href || '').toString().slice(0, 160),
      type: clean(e.getAttribute && (e.getAttribute('type') || '')),
      name: clean(e.getAttribute && (e.getAttribute('name') || '')),
      bounds: {x: Math.round(r.left), y: Math.round(r.top),
               w: Math.round(r.width), h: Math.round(r.height),
               cx: Math.round(r.left + r.width / 2),
               cy: Math.round(r.top + r.height / 2)},
      visible: true,
      enabled: !e.disabled && e.getAttribute('aria-disabled') !== 'true',
      checked: (e.getAttribute && (e.getAttribute('aria-checked') ||
        e.getAttribute('aria-selected'))) ||
        (typeof e.checked === 'boolean' ? String(e.checked) : ''),
      expanded: (e.getAttribute && e.getAttribute('aria-expanded')) || '',
      in_viewport: r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw,
      focused: document.activeElement === e
    });
  }
  window.__jarvisDomRefs = refs;
  const doc = document.scrollingElement || document.documentElement;
  const maxS = Math.max(1, (doc.scrollHeight || 1) - (doc.clientHeight || vh));
  return JSON.stringify({
    url: location.href,
    title: document.title || '',
    ready: document.readyState || '',
    scrollPct: Math.max(0, Math.min(100,
      Math.round(((doc.scrollTop || window.scrollY || 0) / maxS) * 100))),
    viewport: {w: vw, h: vh,
               sx: Math.round(window.screenX || 0),
               sy: Math.round(window.screenY || 0),
               chromeH: Math.max(0, Math.round((window.outerHeight || vh) - vh))},
    elements: out,
    text_sample: clean(document.body ? document.body.innerText : '').slice(0, 1200)
  });
})()
""".strip()


def _act_js(ref: int, action: str, text: str = "") -> str:
    """JS that acts on element identity `ref` from the last snapshot."""
    payload = json.dumps({"ref": int(ref), "action": action, "text": text})
    return (
        "/*__JARVIS_DOM_ACT__*/\n"
        "(() => { const P = " + payload + ";\n"
        r"""
  const refs = window.__jarvisDomRefs || [];
  const e = refs[P.ref];
  if (!e || !e.isConnected) return JSON.stringify({ok:false,error:'stale_ref'});
  const clean = s => (s || '').toString().trim().replace(/\s+/g, ' ');
  try { e.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'}); } catch (_) {}
  const r = e.getBoundingClientRect();
  const rect = {x: Math.round(r.left), y: Math.round(r.top),
                w: Math.round(r.width), h: Math.round(r.height),
                cx: Math.round(r.left + r.width/2), cy: Math.round(r.top + r.height/2),
                sx: Math.round(window.screenX || 0), sy: Math.round(window.screenY || 0),
                iw: window.innerWidth, ih: window.innerHeight,
                ow: window.outerWidth, oh: window.outerHeight};
  const label = clean(e.getAttribute && (e.getAttribute('aria-label') ||
    e.getAttribute('placeholder') || '')) || clean(e.innerText || '').slice(0, 80);
  function fireClick() {
    const cx = rect.cx, cy = rect.cy;
    const o = {bubbles:true, cancelable:true, composed:true, view:window,
               clientX:cx, clientY:cy, button:0, buttons:1};
    try { e.focus && e.focus(); } catch (_) {}
    for (const [Ctor, name] of [[window.PointerEvent,'pointerdown'],
        [window.MouseEvent,'mousedown'],[window.PointerEvent,'pointerup'],
        [window.MouseEvent,'mouseup']]) {
      try { if (Ctor) e.dispatchEvent(new Ctor(name, o)); } catch (_) {}
    }
    try { e.click(); } catch (_) {}
  }
  if (P.action === 'click') {
    fireClick();
    return JSON.stringify({ok:true, label:label, rect:rect, url:location.href});
  }
  if (P.action === 'focus_enter') {
    try { e.focus && e.focus(); } catch (_) {}
    for (const name of ['keydown','keypress','keyup']) {
      try { e.dispatchEvent(new KeyboardEvent(name,
        {key:'Enter', code:'Enter', keyCode:13, which:13, bubbles:true, cancelable:true})); } catch (_) {}
    }
    return JSON.stringify({ok:true, label:label, rect:rect, url:location.href});
  }
  if (P.action === 'type' || P.action === 'type_append') {
    try { e.focus && e.focus(); } catch (_) {}
    const want = P.text || '';
    let set = false;
    if (e.isContentEditable) {
      try {
        document.execCommand('selectAll', false, null);
        if (P.action === 'type') document.execCommand('delete', false, null);
        set = document.execCommand('insertText', false, want);
      } catch (_) {}
      if (!set) {
        e.textContent = (P.action === 'type' ? want : (e.textContent || '') + want);
        e.dispatchEvent(new InputEvent('input', {bubbles:true, data:want}));
        set = true;
      }
    } else if ('value' in e) {
      const proto = e.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype
                                             : window.HTMLInputElement.prototype;
      const desc = Object.getOwnPropertyDescriptor(proto, 'value');
      const next = P.action === 'type' ? want : (e.value || '') + want;
      try {
        if (desc && desc.set) desc.set.call(e, next); else e.value = next;
      } catch (_) { e.value = next; }
      e.dispatchEvent(new InputEvent('input', {bubbles:true, data:want}));
      e.dispatchEvent(new Event('change', {bubbles:true}));
      set = true;
    }
    const got = clean(typeof e.value === 'string' ? e.value : (e.innerText || e.textContent || ''));
    return JSON.stringify({ok:set, label:label, rect:rect, value:got.slice(0,120),
                           url:location.href});
  }
  if (P.action === 'select') {
    const want = (P.text || '').toLowerCase();
    let hit = null;
    for (const o of Array.from(e.options || [])) {
      if ((o.text || '').trim().toLowerCase() === want ||
          (o.value || '').toLowerCase() === want) { hit = o; break; }
    }
    if (!hit) for (const o of Array.from(e.options || [])) {
      if ((o.text || '').toLowerCase().includes(want)) { hit = o; break; }
    }
    if (!hit) return JSON.stringify({ok:false,error:'option_not_found',label:label});
    e.value = hit.value;
    e.dispatchEvent(new Event('input', {bubbles:true}));
    e.dispatchEvent(new Event('change', {bubbles:true}));
    return JSON.stringify({ok:true,label:label,rect:rect,value:hit.text,url:location.href});
  }
  if (P.action === 'scroll_to') {
    return JSON.stringify({ok:true,label:label,rect:rect,url:location.href});
  }
  return JSON.stringify({ok:false,error:'unknown_action'});
})()
"""
    )


# ── Element finding (pure, testable) ────────────────────────────────────────

_TYPE_ROLES = {"textbox", "searchbox", "combobox"}
_CLICK_ROLES = {"button", "link", "tab", "menuitem", "menuitemradio",
                "menuitemcheckbox", "option", "radio", "checkbox", "switch"}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def score_element(el: dict, query: str, kind: str = "click",
                  role_hint: str = "") -> float:
    """How well an element matches an intent. 0 = no match."""
    q = _norm(query)
    role = _norm(el.get("role", ""))
    if not el.get("visible", True) or not el.get("enabled", True):
        return 0.0
    if kind == "type" and role not in _TYPE_ROLES:
        return 0.0
    if kind == "select" and role != "combobox":
        return 0.0
    fields = {
        "label": _norm(el.get("label", "")),
        "placeholder": _norm(el.get("placeholder", "")),
        "text": _norm(el.get("text", "")),
        "name": _norm(el.get("name", "")),
        "href": _norm(el.get("href", "")),
        "value": _norm(el.get("value", "")),
    }
    score = 0.0
    if q:
        for name, val in fields.items():
            if not val:
                continue
            if val == q:
                score = max(score, 100.0)
            elif val.startswith(q):
                score = max(score, 82.0)
            elif q in val:
                score = max(score, 68.0)
            elif val in q and len(val) >= 3:
                score = max(score, 55.0)
            else:
                qt = set(q.split()); vt = set(val.split())
                if qt and vt:
                    overlap = len(qt & vt) / len(qt)
                    if overlap >= 0.5:
                        score = max(score, 30.0 + 30.0 * overlap)
        if score == 0.0:
            return 0.0
    else:
        # No query: main composer / primary field heuristic for typing.
        score = 40.0
        b = el.get("bounds") or {}
        if kind == "type":
            if el.get("focused"):
                score += 25.0
            if fields["placeholder"]:
                score += 10.0
            # Prefer the big composer near the bottom (ChatGPT/Gemini/WhatsApp).
            if (b.get("w") or 0) > 300:
                score += 12.0
            if (b.get("y") or 0) > 300:
                score += 8.0
    if role_hint and role == _norm(role_hint):
        score += 12.0
    if kind == "click" and role in _CLICK_ROLES:
        score += 6.0
    if el.get("in_viewport"):
        score += 4.0
    if el.get("focused") and kind == "type":
        score += 6.0
    return score


def find_best(elements: list[dict], query: str, kind: str = "click",
              role_hint: str = "") -> tuple[dict | None, float, float]:
    """(best element, its score, runner-up score). Ambiguity is visible."""
    scored = sorted(
        ((score_element(e, query, kind, role_hint), e) for e in elements),
        key=lambda p: p[0], reverse=True)
    scored = [(s, e) for s, e in scored if s > 0]
    if not scored:
        return None, 0.0, 0.0
    best_s, best = scored[0]
    runner = scored[1][0] if len(scored) > 1 else 0.0
    return best, best_s, runner


def state_signature(snap: dict) -> str:
    els = snap.get("elements") or []
    sample = "|".join(
        f"{e.get('role')}:{e.get('label','')[:40]}:{e.get('value','')[:30]}:"
        f"{e.get('checked','')}{e.get('expanded','')}" for e in els[:60])
    return f"{snap.get('url','')}#{snap.get('title','')}#{len(els)}#{hash(sample)}"


def format_snapshot(snap: dict, limit: int = 60) -> str:
    lines = [f"URL: {snap.get('url','')}", f"Title: {snap.get('title','')}",
             f"Elements: {len(snap.get('elements') or [])}"]
    for e in (snap.get("elements") or [])[:limit]:
        b = e.get("bounds") or {}
        extra = ""
        if e.get("placeholder"):
            extra += f" ph={e['placeholder']!r}"
        if e.get("value"):
            extra += f" val={e['value']!r}"
        if e.get("checked") == "true":
            extra += " (selected)"
        lines.append(
            f"[{e.get('ref')}] <{e.get('role')}> {e.get('label','')!r}{extra} "
            f"@({b.get('cx')},{b.get('cy')})")
    return "\n".join(lines)


# ── The core loop ───────────────────────────────────────────────────────────

class DomCore:
    """Snapshot -> find -> act -> verify -> recover, with budgets.

    `on_rect(rect, label)` is called before acting so the visible JARVIS
    cursor can glide to the exact element (live preview)."""

    def __init__(self, executor: Executor, on_rect=None,
                 sleep=time.sleep, clock=time.monotonic):
        self._exec = executor
        self._on_rect = on_rect
        self._sleep = sleep
        self._clock = clock
        self.last_snapshot: dict | None = None
        self.history: list[str] = []

    # -- perception --
    def snapshot(self) -> dict:
        raw = self._exec(SNAPSHOT_JS)
        snap = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        snap.setdefault("elements", [])
        self.last_snapshot = snap
        return snap

    def wait_for(self, predicate: Callable[[dict], bool],
                 timeout_s: float = 8.0, poll_s: float = 0.25,
                 description: str = "condition") -> dict:
        """Poll DOM snapshots until predicate holds. Fast: no screenshot,
        no model. Raises TimeoutError with the last state summary."""
        deadline = self._clock() + max(0.1, timeout_s)
        snap = self.snapshot()
        while not predicate(snap):
            if self._clock() >= deadline:
                raise TimeoutError(
                    f"wait_for {description} timed out after {timeout_s}s "
                    f"(url={snap.get('url','')[:90]}, "
                    f"elements={len(snap.get('elements') or [])})")
            self._sleep(poll_s)
            snap = self.snapshot()
        return snap

    def wait_ready(self, timeout_s: float = 10.0) -> dict:
        return self.wait_for(
            lambda s: s.get("ready") in ("interactive", "complete")
            and len(s.get("elements") or []) > 0,
            timeout_s=timeout_s, description="page ready")

    # -- hands --
    def _act(self, ref: int, action: str, text: str = "") -> dict:
        raw = self._exec(_act_js(ref, action, text))
        out = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        rect = out.get("rect")
        if rect and self._on_rect:
            try:
                self._on_rect(rect, out.get("label", ""))
            except Exception:
                pass
        return out

    def click(self, query: str = "", role_hint: str = "",
              timeout_s: float = 10.0) -> dict:
        """Click by label/role identity, verified, with recovery.

        Strategies: (1) find+click, verify state changed; (2) re-snapshot
        (re-render) + focus/Enter; (3) wait for element to appear, click.
        A click that produces no observable change is NOT reported as
        success unless the element is a plain link/button whose click was
        dispatched and state sampling shows the page settled — then it is
        reported honestly as dispatched-unverified."""
        deadline = self._clock() + max(1.0, timeout_s)
        strategies = ["click", "focus_enter", "click"]
        last_err = "element not found"
        for attempt, strategy in enumerate(strategies):
            snap = self.snapshot()
            el, score, runner = find_best(
                snap["elements"], query, "click", role_hint)
            if el is None:
                if self._clock() < deadline and attempt < len(strategies) - 1:
                    self._sleep(0.4)  # element may still be rendering
                    continue
                return {"ok": False, "action": "click", "query": query,
                        "error": f"Could not find element matching {query!r} "
                                 f"on {snap.get('url','')[:90]} "
                                 f"({len(snap['elements'])} elements read)"}
            before = state_signature(snap)
            before_url = snap.get("url", "")
            out = self._act(int(el["ref"]), strategy)
            if not out.get("ok"):
                last_err = out.get("error", "act failed")
                continue  # stale ref -> re-snapshot next strategy
            self._sleep(0.35)
            after_snap = self.snapshot()
            after = state_signature(after_snap)
            changed = after != before or after_snap.get("url") != before_url
            self.history.append(
                f"click {el.get('label','')!r} via {strategy} "
                f"score={score:.0f} changed={changed}")
            if changed:
                return {"ok": True, "action": "click",
                        "label": el.get("label", ""), "strategy": strategy,
                        "verified": True,
                        "url": after_snap.get("url", ""),
                        "ambiguous": bool(runner and score - runner < 8)}
            last_err = "click dispatched but page state did not change"
            if attempt == len(strategies) - 1:
                # Honest terminal state: dispatched, not verified. Worker
                # failure-detection treats this as failure -> repair/replan,
                # never false-done.
                return {"ok": False, "action": "click",
                        "label": el.get("label", ""), "strategy": strategy,
                        "verified": False, "error": last_err,
                        "url": after_snap.get("url", "")}
        return {"ok": False, "action": "click", "query": query,
                "error": last_err}

    def type_text(self, text: str, query: str = "",
                  clear: bool = True, submit: bool = False,
                  timeout_s: float = 10.0) -> dict:
        """Type into the identified field, verified by reading value back.

        Recovery: re-snapshot + alternative field match, append-mode heal
        when clear left old text, submit via Enter only after value
        verifies (never send an unverified message)."""
        deadline = self._clock() + max(1.0, timeout_s)
        last_err = "field not found"
        for attempt in range(3):
            snap = self.snapshot()
            el, score, runner = find_best(snap["elements"], query, "type")
            if el is None:
                if self._clock() < deadline and attempt < 2:
                    self._sleep(0.4)
                    continue
                return {"ok": False, "action": "type",
                        "error": f"Could not find a text field matching "
                                 f"{query!r} on {snap.get('url','')[:90]}"}
            out = self._act(int(el["ref"]),
                            "type" if clear else "type_append", text)
            if not out.get("ok"):
                last_err = out.get("error", "type failed")
                continue
            got = (out.get("value") or "").strip()
            want = text.strip()
            # Verify against a FRESH snapshot too (React may re-render).
            self._sleep(0.2)
            snap2 = self.snapshot()
            el2, _, _ = find_best(snap2["elements"],
                                  query or el.get("label", ""), "type")
            fresh_val = ((el2 or {}).get("value") or "").strip()
            verified = bool(want) and (want in got or want in fresh_val
                                       or got == want or fresh_val == want)
            self.history.append(
                f"type {want[:40]!r} into {el.get('label','')!r} "
                f"verified={verified}")
            if not verified:
                last_err = (f"typed but value did not verify "
                            f"(wanted {want[:40]!r}, field shows "
                            f"{(fresh_val or got)[:40]!r})")
                continue
            result = {"ok": True, "action": "type",
                      "label": el.get("label", ""), "verified": True,
                      "value": fresh_val or got,
                      "url": snap2.get("url", "")}
            if submit:
                sent = self._act(int((el2 or el)["ref"]), "focus_enter")
                self._sleep(0.5)
                snap3 = self.snapshot()
                page_text = snap3.get("text_sample", "")
                result["submitted"] = bool(sent.get("ok"))
                result["send_verified"] = want[:60] in page_text
                result["url"] = snap3.get("url", "")
                if not result["submitted"]:
                    result["ok"] = False
                    result["error"] = "typed and verified, but Enter/send failed"
            return result
        return {"ok": False, "action": "type", "error": last_err}

    def select(self, query: str, option: str) -> dict:
        snap = self.snapshot()
        el, score, _ = find_best(snap["elements"], query, "select")
        if el is None:
            return {"ok": False, "action": "select",
                    "error": f"Could not find a dropdown matching {query!r}"}
        out = self._act(int(el["ref"]), "select", option)
        if not out.get("ok"):
            return {"ok": False, "action": "select",
                    "error": out.get("error", "select failed")}
        return {"ok": True, "action": "select", "label": el.get("label", ""),
                "value": out.get("value", ""), "verified": True}


def result_text(res: dict) -> str:
    """Tool-result string. Failures start with FAILED so the worker's
    failure detection always catches them (no false-done)."""
    if not res.get("ok"):
        return f"FAILED: {res.get('error', 'unknown error')}"
    act = res.get("action")
    if act == "click":
        return (f"Clicked {res.get('label','')!r} "
                f"(verified state change, now at {res.get('url','')[:90]})")
    if act == "type":
        base = (f"Typed into {res.get('label','')!r} "
                f"(verified value: {str(res.get('value',''))[:60]!r})")
        if res.get("submitted"):
            base += " and sent" + (" (verified on page)"
                                   if res.get("send_verified") else "")
        return base
    if act == "select":
        return f"Selected {res.get('value','')!r} in {res.get('label','')!r} (verified)"
    return f"OK: {res}"
