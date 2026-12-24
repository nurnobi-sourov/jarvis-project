"""The owner's own open tab on a Mac, when their browser is not shared.

macOS lets a program run script in a Chromium tab, with the owner's sign-ins
there. It is the weaker way in: clicks are made by script, frames of other
sites, uploads and dragging are out of reach, and it says so. The tab is
addressed by its id, so the owner can switch tabs without the work landing in
the wrong one.
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Callable
from urllib.parse import urlsplit

from core.pc.host import Outcome
from core.web import guard, link as links
from core.web.hands import _TEXT_JS, _THEIRS, Event, Surface, Tabs, _best, _same
from core.web.page import (ABOUT_ARGS, ABOUT_JS, CAPTCHA, SECRET_CSS, SECRETS_JS, Look, flatten, host_of, mask,
                           show_url, squash)

# Constant script; everything variable arrives as an argument.
_SCRIPT = '''on run argv
 set what to item 1 of argv
 set wanted to item 2 of argv
 set extra to item 3 of argv
 tell application "%s"
  if what is "front" then
   set t to active tab of front window
   return (id of t as text)
  end if
  if what is "new" then
   set t to make new tab at end of tabs of front window with properties {URL:extra}
   return (id of t as text)
  end if
  repeat with w in windows
   repeat with t in tabs of w
    if (id of t as text) is wanted then
     if what is "js" then return (execute t javascript extra) as text
     if what is "url" then
      set URL of t to extra
      return "ok"
     end if
     if what is "back" then
      go back t
      return "ok"
     end if
     if what is "forward" then
      go forward t
      return "ok"
     end if
     if what is "reload" then
      reload t
      return "ok"
     end if
     if what is "state" then return (loading of t as text) & "|" & (URL of t)
    end if
   end repeat
  end repeat
 end tell
 return "no such tab"
end run'''

_EYES = r"""
(css => { const M = window.__jv = window.__jv && window.__jv.isConnected !== false ? window.__jv : {n: 0, by: new Map(), of: new WeakMap()};
 const s = v => String(v || '').replace(/\s+/g, ' ').trim();
 const ref = e => { let r = M.of.get(e); if (!r) { r = 'e' + (++M.n); M.of.set(e, r); } M.by.set(r, e); return r; };
 const R = {A: e => e.hasAttribute('href') ? 'link' : '', BUTTON: () => 'button', SELECT: () => 'combobox', TEXTAREA: () => 'textbox', IMG: () => 'img', TABLE: () => 'table', TR: () => 'row',
  TD: () => 'cell', TH: () => 'columnheader', SUMMARY: () => 'button', OPTION: () => 'option', DIALOG: () => 'dialog', FORM: () => 'form', P: () => 'paragraph', LI: () => 'listitem', IFRAME: () => 'iframe',
  INPUT: e => ({checkbox: 'checkbox', radio: 'radio', range: 'slider', number: 'spinbutton', search: 'searchbox', submit: 'button', button: 'button', reset: 'button', image: 'button', file: 'button', hidden: ''})[e.type] ?? 'textbox'};
 const role = e => s(e.getAttribute('role')).split(' ')[0] || (/^H[1-6]$/.test(e.tagName) ? 'heading' : (R[e.tagName] || (() => ''))(e)) || (e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable) ? 'textbox' : 'generic');
 const lab = e => { const l = e.labels && e.labels[0]; if (!l) return ''; const c = l.cloneNode(true); c.querySelectorAll('select,textarea,input,button,script').forEach(x => x.remove()); return s(c.textContent); };
 const FROMTEXT = /^(button|link|heading|option|tab|menuitem|menuitemcheckbox|menuitemradio|treeitem|switch|checkbox|radio|cell|columnheader)$/;
 const name = (e, r) => s(e.getAttribute('aria-label')) || s((e.getAttribute('aria-labelledby') || '').split(' ').map(i => i && (document.getElementById(i) || {}).innerText || '').join(' ')) ||
  lab(e) || (/^(submit|button|reset)$/.test(e.type || '') && e.tagName === 'INPUT' ? s(e.value) : '') || (FROMTEXT.test(r) ? s(e.innerText).slice(0, 200) : '') || s(e.getAttribute('alt')) || s(e.placeholder) || s(e.getAttribute('title'));
 let count = 0;
 const walk = (e, ox, oy) => { if (++count > 9000) return null;
  const st = getComputedStyle(e); if (st.display === 'none' || st.visibility === 'hidden' || e.getAttribute('aria-hidden') === 'true') return null;
  const b = e.getBoundingClientRect(), r = role(e), n = {role: r, name: r === 'generic' ? s(e.getAttribute('aria-label')) : name(e, r), ref: ref(e), box: {x: b.x + ox, y: b.y + oy, width: b.width, height: b.height}, children: []};
  const a = k => e.getAttribute('aria-' + k);
  if (e.disabled || a('disabled') === 'true') n.disabled = true; if (e.required || a('required') === 'true') n.required = true; if (a('invalid') === 'true') n.invalid = true;
  if (e.checked || a('checked') === 'true') n.checked = true; if (a('selected') === 'true') n.selected = true; if (a('expanded')) n.expanded = a('expanded') === 'true';
  if (st.cursor === 'pointer') n.cursor = 'pointer'; if (r === 'link') n.url = e.href;
  if (e.tagName === 'SELECT') { n.children = [...e.options].map(o => ({role: 'option', name: s(o.label), selected: o.selected})); return n; }
  if (/^(textbox|searchbox|spinbutton|slider|combobox)$/.test(r)) { let v = 'value' in e ? e.value : a('valuenow') || e.innerText; try { if (e.matches(css) && v) v = '(filled in, hidden)'; } catch (_) {} n.text = s(v); if ('value' in e || r === 'textbox') return n; }
  if (e.tagName === 'IFRAME') { let d = null; try { d = e.contentDocument; } catch (_) {} n.baseURI = e.src; if (d && d.body) { const k = walk(d.body, b.x + ox, b.y + oy); if (k) n.children = [k]; } else n.children = ['(this frame belongs to another site and cannot be read this way)']; return n; }
  if (FROMTEXT.test(r) && !e.querySelector('a[href],button,input,select,textarea')) return n;
  for (const c of (e.shadowRoot ? [...e.shadowRoot.childNodes] : e.tagName === 'SLOT' ? e.assignedNodes() : e.childNodes)) { if (c.nodeType === 3) { const t = s(c.data); if (t) n.children.push(t); } else if (c.nodeType === 1 && !/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(c.tagName)) { const k = walk(c, ox, oy); if (k) n.children.push(k); } }
  if (n.children.length && n.children.every(c => typeof c === 'string')) { n.text = n.children.join(' '); n.children = []; }
  if (r === 'generic' && !n.name && !n.text && n.children.length === 1 && n.cursor !== 'pointer') return n.children[0]; return n; };
 M.by.clear(); if (!M.wrapped) { M.wrapped = {confirm: window.confirm, alert: window.alert, prompt: window.prompt}; M.said = []; M.answer = null;
  window.alert = m => { M.said.push(['dialog', s(m)]); }; window.confirm = m => { const a = M.answer !== null && M.answer === s(m).slice(0, 600); M.answer = null; M.said.push([a ? 'dialog' : 'asked', s(m)]); return a; };
  window.prompt = m => { M.said.push(['asked', s(m)]); return null; }; }
 return JSON.stringify({url: location.href, title: document.title, height: innerHeight, tree: document.body ? walk(document.body, 0, 0) : null}); })(%s)"""

_EL = "(window.__jv && window.__jv.by.get(%s))"

_CLICK = r"""((e, how, ok) => { if (!e || !e.isConnected) return 'gone'; if (e.disabled) return 'disabled'; e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
 const r = e.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2, d = e.ownerDocument; let top = e.getRootNode().elementFromPoint ? e.getRootNode().elementFromPoint(x, y) : null;
 if (top && how !== 'hover' && !(top === e || e.contains(top) || top.contains(e) || (e.labels && [...e.labels].some(l => l.contains(top))))) return 'covered by ' + top.tagName.toLowerCase() + ' ' + (top.id || '') + ' ' + String(top.innerText || '').slice(0, 60);
 window.__jv.answer = ok; const t = top && e.contains(top) ? top : e, o = {bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, view: d.defaultView, button: how === 'right' ? 2 : 0};
 const go = (C, n) => t.dispatchEvent(new C(n, {...o, pointerType: 'mouse', isPrimary: true, pointerId: 1}));
 go(PointerEvent, 'pointerover'); go(MouseEvent, 'mouseover'); t.dispatchEvent(new MouseEvent('mouseenter', {...o, bubbles: false})); go(PointerEvent, 'pointermove'); go(MouseEvent, 'mousemove');
 if (how === 'hover') return 'ok'; go(PointerEvent, 'pointerdown'); go(MouseEvent, 'mousedown'); if (e.focus) e.focus(); go(PointerEvent, 'pointerup'); go(MouseEvent, 'mouseup');
 if (how === 'right') go(MouseEvent, 'contextmenu'); else { t.click(); if (how === 'double') { t.click(); go(MouseEvent, 'dblclick'); } } window.__jv.answer = null; return 'ok'; })(%s, %s, %s)"""

_TYPE = r"""((e, text, add) => { if (!e || !e.isConnected) return ['gone', '']; if (!('value' in e) && !e.isContentEditable) e = e.querySelector('input,textarea,[contenteditable]') || e;
 if (e.disabled || e.readOnly) return ['locked', '']; e.focus(); const W = e.ownerDocument.defaultView;
 if (e.isContentEditable) { const g = W.getSelection(); g.selectAllChildren(e); if (add) g.collapseToEnd(); e.ownerDocument.execCommand('insertText', false, text); return ['ok', e.innerText]; }
 if (!('value' in e)) return ['nofield', '']; const P = e.tagName === 'TEXTAREA' ? W.HTMLTextAreaElement : W.HTMLInputElement;
 e.dispatchEvent(new KeyboardEvent('keydown', {bubbles: true, key: text.slice(-1)})); Object.getOwnPropertyDescriptor(P.prototype, 'value').set.call(e, (add ? e.value : '') + text);
 e.dispatchEvent(new InputEvent('input', {bubbles: true, composed: true, data: text, inputType: 'insertText'})); e.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true, key: text.slice(-1)}));
 e.dispatchEvent(new Event('change', {bubbles: true})); return ['ok', e.value]; })(%s, %s, %s)"""

_PICK = r"""((e, i) => { e.selectedIndex = i; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); return e.selectedOptions[0] ? e.selectedOptions[0].label : ''; })(%s, %d)"""

_KEYS_JS = r"""((e, key, mods) => { e = e || document.activeElement || document.body; if (e.focus) e.focus(); const o = {key, code: key, bubbles: true, cancelable: true, composed: true, ...mods};
 const go = e.dispatchEvent(new KeyboardEvent('keydown', o)); if (key === 'Enter') { e.dispatchEvent(new KeyboardEvent('keypress', {...o, keyCode: 13, which: 13})); if (go && e.form && e.tagName === 'INPUT') e.form.requestSubmit(); else if (go && /^(BUTTON|A)$/.test(e.tagName)) e.click(); }
 e.dispatchEvent(new KeyboardEvent('keyup', o)); return 'ok'; })(%s, %s, %s)"""

_SCROLL = r"""((e, dx, dy, far) => { while (e && e !== document.body && !(e.scrollHeight > e.clientHeight + 2 && /(auto|scroll)/.test(getComputedStyle(e).overflowY))) e = e.parentElement;
 if (!e || e === document.body) { e = document.scrollingElement; if (e.scrollHeight <= innerHeight + 2) e = [...document.querySelectorAll('*')].filter(x => x.scrollHeight > x.clientHeight + 2 && x.clientHeight > 100 && /(auto|scroll)/.test(getComputedStyle(x).overflowY)).sort((a, b) => b.clientHeight - a.clientHeight)[0] || e; }
 const t = e.scrollTop, l = e.scrollLeft; e.scrollBy({top: dy * (far ? 1e7 : e.clientHeight * 0.85), left: dx * (far ? 1e7 : e.clientWidth * 0.85), behavior: 'instant'}); return [e.scrollTop - t, e.scrollLeft - l]; })(%s, %d, %d, %s)"""


class ScriptTab(Surface):
    """A tab reached by running script in it. `send(what, tab, given)` is the way there."""
    kind = "tab"
    can_tabs = can_upload = can_shoot = False

    def __init__(self, send: Callable[[str, str, str], str], tab: str, trust: guard.Trust):
        self.send, self.tab, self.trust = send, tab, trust
        self.mine: list[str] = []            # tabs this task opened
        self._events: list[Event] = []
        self.secrets: set[str] = set()

    def _js(self, script: str):
        got = self.send("js", self.tab, "JSON.stringify(" + script + ")")
        if got == "no such tab":
            raise links.NoBrowser("the tab I was working in was closed")
        try:
            return json.loads(got)
        except ValueError:
            return None

    def _settle(self, limit: float = 7.0) -> None:
        until, last, calm = time.monotonic() + limit, None, 0
        while time.monotonic() < until and calm < 2:
            try:
                now = self._js("[document.readyState, document.querySelectorAll('*').length, "
                               "document.body ? document.body.innerText.length : 0, location.href]")
            except links.NoBrowser:
                raise
            except Exception:
                now = None
            calm = calm + 1 if now and now == last and now[0] == "complete" else 0
            last = now
            time.sleep(0.12)

    def look(self) -> Look:
        self._settle()
        got = None
        for _ in range(3):
            got = self._js("0 || " + _EYES % json.dumps(SECRET_CSS))
            if got:
                break
            time.sleep(0.6)
        if not got:
            return Look(problem="this tab cannot be read; it may be a page of the browser itself")
        got = json.loads(got) if isinstance(got, str) else got
        why = guard.refused_page(got["url"], self.trust)
        if why:
            return Look(url=got["url"], problem=why)
        held = self._js(f"({SECRETS_JS})([...document.querySelectorAll('input,textarea')], {json.dumps(ABOUT_ARGS)})")
        self.secrets.update(squash(v) for v in held or [] if squash(v))
        nodes = flatten(got["tree"] or [], got["url"], self.secrets, held is None, got["height"])
        look = Look(got["url"], mask(squash(got["title"]), self.secrets), nodes, height=got["height"],
                    shown=show_url(got["url"], self.secrets))
        look.links = {n["url"] for n in nodes if n["role"] == "link" and n["url"]}
        look.captcha = any(n["role"] == "iframe" and CAPTCHA.search(n["url"]) and n["box"][3] > 50 for n in nodes)
        look.tabs = [{"n": 1, "title": look.title, "url": look.shown, "here": True}]
        for kind, text in self._js("window.__jv.said.splice(0)") or []:
            self._events.append(Event(kind, text if kind == "asked" else f"the page said: \"{text}\""))
        return look

    def events(self):
        got, self._events = self._events, []
        return got

    def about(self, node):
        el = _EL % json.dumps(node["ref"]) if node else "document.activeElement"
        got = self._js(f"({ABOUT_JS})({el}, {json.dumps(ABOUT_ARGS)})")
        if not got:
            raise RuntimeError("the control is gone")
        return Tabs._clean(self, got)

    def at_point(self, step):
        return {}

    def read(self) -> str:
        text, tables = self._js(f"({_TEXT_JS})()") or ("", "")
        return mask((f"TABLES:\n{tables}\n" if tables else "") + text, self.secrets)

    def finish(self):
        try:                                 # give the page its own dialogs back
            self._js("window.__jv && window.__jv.wrapped ? (Object.assign(window, window.__jv.wrapped), delete window.__jv, 1) : 0")
        except Exception:
            pass

    def lost(self) -> bool:
        return self.send("state", self.tab, "") == "no such tab"

    def act(self, step, node, other=None) -> Outcome:
        do = step["do"]
        el = _EL % json.dumps(node["ref"]) if node else "null"
        try:
            if do in ("open", "new_tab"):
                url = step.get("url") or "about:blank"
                # The tab the owner had open is theirs: another address gets a tab of its own.
                if do == "new_tab" or self.tab not in self.mine:
                    self.tab = self.send("new", "", url)
                    self.mine.append(self.tab)
                else:
                    self.send("url", self.tab, url)
                time.sleep(0.6)
                self._settle(15)
                now = str(self._js("location.href"))
                self.trust.been.add(host_of(now))
                return Outcome(True, f"opened {show_url(now, self.secrets)[:200]}", host_of(now) == host_of(url))
            if do in ("back", "forward", "reload"):
                if self.tab not in self.mine:
                    return Outcome(False, _THEIRS)
                self.send(do, self.tab, "")
                time.sleep(0.6)
                return Outcome(True, do)
            if do == "click" and self.tab not in self.mine and node["role"] == "link" and \
                    node["url"].startswith("http") and host_of(node["url"]) != host_of(str(self._js("location.href"))):
                return self.act({"do": "new_tab", "url": node["url"]}, None)
            if do in ("click", "hover"):
                how = "hover" if do == "hover" else "double" if step.get("double") else step.get("button") or "left"
                got = self._js(_CLICK % (el, json.dumps(how), json.dumps(step.get("_asked") if step.get("dialog") == "accept" else None)))
                return Outcome(True, "clicked" if do == "click" else "pointing at it") if got in ("ok", None) else Outcome(False, {
                    "gone": "it is not on the page any more",
                    "disabled": "it is switched off (disabled); something else must be done first"}.get(got, f"it is {got}"))
            if do == "type":
                state, got = self._js(_TYPE % (el, json.dumps(str(step.get("text") or "")), json.dumps(bool(step.get("append"))))) or ("", "")
                if state != "ok":
                    return Outcome(False, "this cannot be written in; click it first, it may open a field")
                want = str(step.get("text") or "")
                fine = _same(want, got) or bool(step.get("append")) and squash(got).endswith(squash(want))
                return Outcome(fine, f"the field holds \"{squash(got)[:200]}\"", fine)
            if do == "select":
                want = str(step.get("option") or step.get("text") or "")
                have = self._js(f"(e => e && e.tagName === 'SELECT' ? [...e.options].map(o => o.label.trim()) : null)({el})")
                if have is None:
                    self._js(_CLICK % (el, '"left"', "null"))
                    return Outcome(True, f"opened the list; click \"{want}\" in it")
                i = _best(want, have)
                if i is None:
                    return Outcome(False, f"there is no option \"{want}\"; there are: " + " / ".join(have[:40]))
                got = self._js(_PICK % (el, i))
                return Outcome(got.strip() == have[i], f"selected: {got}", got.strip() == have[i])
            if do == "check":
                want = step.get("on", True) not in (False, "false", "off", 0)
                state = f"(e => e.matches('input') ? e.checked : e.getAttribute('aria-checked') === 'true')({el})"
                if self._js(state) != want:
                    self._js(f"(({el}).click(), 1)")
                    time.sleep(0.3)
                ok = self._js(state) == want
                return Outcome(ok, f"it is {'on' if want == ok else 'off'} now", ok)
            if do == "slide":
                got = self._js(_TYPE % (el, json.dumps(str(step.get("value"))), "false"))
                ok = bool(got) and str(got[1]) == str(step.get("value"))
                return Outcome(ok, f"it stands at {got[1] if got else 'the old value'}", ok)
            if do == "keys":
                parts = guard.combo(step.get("keys"))
                if not parts:
                    return Outcome(False, "say which key: keys")
                key = " " if parts[-1] == "Space" else parts[-1]
                mods = {"shiftKey": "Shift" in parts[:-1], "altKey": "Alt" in parts[:-1], "metaKey": "ControlOrMeta" in parts[:-1]}
                for _ in range(max(1, min(50, int(step.get("times") or 1)))):
                    self._js(_KEYS_JS % (el, json.dumps(key), json.dumps(mods)))
                return Outcome(True, f"sent {step.get('keys')} to the page")
            if do == "scroll":
                way = str(step.get("direction") or "down")
                dx, dy = {"up": (0, -1), "top": (0, -1), "left": (-1, 0), "right": (1, 0)}.get(way, (0, 1))
                got = self._js(_SCROLL % (el, dx, dy, json.dumps(way in ("top", "bottom")))) or [0, 0]
                return Outcome(any(got), "scrolled" if any(got) else "it cannot scroll further that way", any(got))
            if do == "wait":
                text, until = str(step.get("text") or ""), time.monotonic() + min(30.0, float(step.get("seconds") or (15 if step.get("text") else 2)))
                while time.monotonic() < until:
                    if text and self._js(f"document.body.innerText.includes({json.dumps(text)})"):
                        return Outcome(True, f"\"{text}\" is there", True)
                    time.sleep(0.4)
                return Outcome(not text, "waited" if not text else f"\"{text}\" did not appear")
        except links.NoBrowser:
            raise
        except Exception as e:
            return Outcome(False, squash(str(e))[:200])
        return Outcome(False, f"'{do}' does not work in a tab I only reach by script; {links.how_to_share()}")


def attach(browser: str, run) -> ScriptTab | None:
    """The owner's front tab, or a new one beside it. None when it is no way in."""
    if links.OS != "Darwin" or links.sealed():
        return None
    from actions import _mac_chrome as mc
    app = mc.app_name(browser)
    if not app or not mc.is_running(browser):
        return None

    def send(what: str, tab: str, given: str) -> str:
        got = subprocess.run(["osascript", "-e", _SCRIPT % app, what, tab, given],
                             capture_output=True, text=True, timeout=25)
        if got.returncode:
            raise RuntimeError(got.stderr.strip()[-300:])
        return got.stdout.rstrip("\n")
    try:
        front = send("front", "", "")
        send("js", front, "1")
    except Exception as e:
        # Whether programs may run script in the owner's browser is their
        # setting. It is explained, never switched on from here.
        if "JavaScript" in str(e):
            run.say(f"I could work in your own {app} tab if you switch on View > Developer > "
                    "Allow JavaScript from Apple Events")
        return None
    tab = ScriptTab(send, front, run.trust)
    if not run.plan.get("open_page"):
        url, _why = guard.address(run.plan["start"], run.trust) if run.plan.get("start") else ("", "")
        if not url:
            from urllib.parse import quote_plus
            url = "https://www.google.com/search?q=" + quote_plus(run.plan.get("search") or run.goal[:200])
        tab.act({"do": "new_tab", "url": url}, None)
    return tab
