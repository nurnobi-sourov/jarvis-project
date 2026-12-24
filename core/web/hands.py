"""The hands: every action on a page, each one read back from the page.

Input goes through the browser itself, so sites see real clicks and keys while
the owner's own mouse and keyboard stay free. An action answers with what is
true afterwards, not with what was attempted.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from core.pc.host import Outcome
from core.web import guard, link as links
from core.web.brake import TOUCHES, Brake
from core.web.page import (ABOUT_ARGS, ABOUT_JS, CAPTCHA, SECRETS_JS, Look, _line, flatten, host_of,
                           mask, show_url, squash)

_BUSY_JS = """() => { const b = document.body; if (!b) return 'none';
 const spin = [...document.querySelectorAll('[aria-busy=true],[role=progressbar]:not([aria-valuenow])')]
   .some(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.top < innerHeight; });
 return document.readyState + '|' + document.querySelectorAll('*').length + '|' + b.innerText.length + '|' + (spin ? 'busy' : ''); }"""

_SCROLL_JS = """(el, [dx, dy, far]) => {
  const can = e => { const s = getComputedStyle(e); return dy ? e.scrollHeight > e.clientHeight + 2 && /(auto|scroll|overlay)/.test(s.overflowY)
    : e.scrollWidth > e.clientWidth + 2 && /(auto|scroll|overlay)/.test(s.overflowX); };
  let e = el; while (e && e !== document.body && e !== document.documentElement && !can(e)) e = e.parentElement || (e.getRootNode() || {}).host;
  if (!e || e === document.body || e === document.documentElement) {
    e = document.scrollingElement || document.documentElement;
    if (!(dy ? e.scrollHeight > innerHeight + 2 : e.scrollWidth > innerWidth + 2)) {
      const all = [...document.querySelectorAll('*')].filter(x => can(x) && x.clientHeight > 100)
        .sort((a, b) => b.clientHeight * b.clientWidth - a.clientHeight * a.clientWidth);
      if (all.length) e = all[0]; } }
  const t = e.scrollTop, l = e.scrollLeft, h = e.clientHeight || innerHeight, w = e.clientWidth || innerWidth;
  e.scrollBy({top: far ? dy * 1e7 : dy * h * 0.85, left: far ? dx * 1e7 : dx * w * 0.85, behavior: 'instant'});
  return [Math.round(e.scrollTop - t), Math.round(e.scrollLeft - l), e.scrollTop + e.clientHeight >= e.scrollHeight - 3, e.scrollTop <= 0];
}"""

_TEXT_JS = """() => { const rows = t => [...t.rows].map(r => [...r.cells].map(c => c.innerText.replace(/\\s+/g, ' ').trim()).join(' | ')).join('\\n');
  const tables = [...document.querySelectorAll('table')].filter(t => t.rows.length > 1 && !t.querySelector('table')).slice(0, 12).map(rows);
  return [document.body ? document.body.innerText : '', tables.join('\\n\\n')]; }"""


_TOUCHES = TOUCHES


@dataclass
class Event:
    kind: str                                # dialog, tab, download, chooser, crash, blocked
    text: str
    data: object = None


class Surface:
    """What the brain needs from a browser. All calls block."""
    kind = ""
    can_tabs = can_upload = can_shoot = True

    def look(self) -> Look: raise NotImplementedError
    def about(self, node: dict | None) -> dict: raise NotImplementedError
    def act(self, step: dict, node: dict | None, other: dict | None) -> Outcome: raise NotImplementedError
    def events(self) -> list[Event]: return []
    def shot(self) -> bytes | None: return None
    def read(self) -> str: return ""
    def front(self) -> None: pass
    def glance(self) -> Look: return self.look()
    def rest(self, on: bool) -> None: pass
    def lost(self) -> bool: return False
    def revive(self) -> bool: return False
    def resume(self) -> None: pass
    def holds(self) -> bool: return False    # something is held back from this page
    def left(self) -> int: return 0          # how much the last approved step sent
    def finish(self) -> None: pass
    def leave(self) -> bool: return False    # after a no; True: the page still holds something back


def _left_page(e: Exception) -> bool:
    """The control went away with its page: what was done has made it load anew."""
    return bool(re.search(r"Invalid frame in aria-ref|context was destroyed|frame (was|got) detached|Cannot find context|"
                          r"navigat", str(e), re.I))


async def _quietly(coro):
    try:
        await coro
    except Exception:
        pass


class Tabs(Surface):
    """Pages of a browser joined through Playwright."""

    def __init__(self, link: links.Link, trust: guard.Trust):
        self.link, self.trust = link, trust
        self.kind = link.kind
        self.page = None
        self.mine: dict[int, object] = {}    # tab number -> page, only this task's tabs
        self.theirs = None                   # the tab the owner had open, if we work in it
        self.secrets: set[str] = set()
        self._events: list[Event] = []
        self._count = 0
        self._files = len(link.files)
        self._answer: tuple[bool, str, str] | None = None    # OK or not, to this text, with these words
        self._resting = False                # the owner is at work in the page
        self.brake = Brake()
        self._others = set(link.context.pages)               # open before this task: not ours to judge
        self._sessions: list = []
        self._told: set[str] = set()
        self._over = False                   # the task is finished
        self._noted = 0
        self._bare = True                    # no secret field is filled in now
        self._inward: dict[str, bool] = {}
        self._waiting: dict = {}                # dialogs that wait on our pages
        self._sent_form = False              # this page is the answer to a posted form
        self._chooser = None
        self._tasks: set = set()
        self._hooked = self._on_page

        async def hook():
            self.link.context.on("page", self._hooked)
            # Without any listener Playwright answers every dialog of every tab, the
            # owner's own included. With this one they stay for the person to answer.
            self.link.context.on("dialog", self._keep)
            self.link.tabs = self
            if self.kind == "own":
                await self.link.context.route("**/*", self._brake)
                if not getattr(self.link, "sockets", False):
                    self.link.sockets = True                 # cannot be taken back, so once for all tasks
                    link_ = self.link
                    await self.link.context.route_web_socket("**/*", lambda ws: link_.tabs._socket(ws))
        self._do(hook(), 15)

    # ── plumbing ────────────────────────────────────────────────────────────
    def _do(self, coro, timeout: float = 60.0):
        return links.call(coro, timeout)

    def open(self, url: str = "about:blank") -> None:
        """A tab of its own, so nothing the owner has open is disturbed."""
        async def go():
            spare = [p for p in self.link.context.pages if p.url in ("about:blank", "chrome://newtab/")]
            page = spare[0] if self.kind == "own" and spare else await self.link.context.new_page()
            await self._join(page)
            if url != "about:blank":
                await self._goto(url)
        self._do(go(), 60)

    def use_front(self) -> str:
        """Work in the page the owner is looking at. '' when it was found."""
        pages = [p for p in self.link.context.pages if not p.is_closed()]
        front = _front_page(self.link.name)
        for page in pages:
            if front and page.url == front:
                self._do(self._join(page), 15)
                self.theirs = page
                return ""
        title = _front_title()
        async def titled():
            for p in pages:
                if title and (await p.title()) and title.startswith(squash(await p.title())[:60]):
                    return p
        page = self._do(titled(), 10) if title else None
        if page:
            self._do(self._join(page), 15)
            self.theirs = page
            return ""
        web = [p for p in pages if p.url.startswith("http")]
        if len(web) == 1:
            self._do(self._join(web[0]), 15)
            self.theirs = web[0]
            return ""
        return "I cannot tell which open tab is meant" if web else "no web page is open there"

    async def _join(self, page) -> int:
        for n, have in self.mine.items():
            if have is page:
                self.page = page
                return n
        self._count += 1
        self.mine[self._count] = self.page = page
        for event, handler in self._handlers():
            page.on(event, handler)
        self._others.discard(page)
        if self.kind != "own":               # only this task's tabs, not the owner's
            await page.route("**/*", self._brake)
            if page is not self.theirs:
                await page.route_web_socket("**/*", self._socket)
        try:                                 # a service worker would send behind the brake's back
            session = await self.link.context.new_cdp_session(page)
            await session.send("Network.enable")
            await session.send("Network.setBypassServiceWorker", {"bypass": True})
            self._sessions.append(session)
        except Exception as e:
            print(f"[Web] service workers stay on: {e}")
        return self._count

    def _handlers(self):
        if not hasattr(self, "_bound"):
            self._bound = (("dialog", self._dialog), ("filechooser", self._on_chooser), ("crash", self._on_crash),
                           ("response", self._on_response))
        return self._bound

    def _dialog(self, d):
        self._spawn(self._on_dialog(d))

    def _on_response(self, got):
        try:
            if got.request.is_navigation_request() and got.frame.parent_frame is None and not 300 <= got.status < 400 and got.status != 204:
                self.brake.arrived()
        except Exception:
            pass

    def _keep(self, d):
        """No one else answers it: it stays open for the owner, and is known."""
        if d.page in self.mine.values():
            self._waiting[d.page] = d

    def _on_crash(self, _page):
        self._events.append(Event("crash", "the tab crashed"))

    # ── the brake ───────────────────────────────────────────────────────────
    async def _brake(self, route):
        """See core.web.brake. Other handlers, of earlier tasks, are asked too."""
        try:
            why = await self._held(route.request)
        except Exception as e:
            why = f"cannot be examined ({type(e).__name__})" if route.request.method not in ("GET", "HEAD", "OPTIONS") else ""
        try:
            if why:
                await route.abort("aborted")
            else:
                await route.fallback()
        except Exception:
            pass

    async def _newborn(self, route):
        try:
            known = route.request.frame.page
        except Exception:                    # its page is only now being made
            known = None
        if known in self._others or known in self.mine.values() or known and route.request.method == "GET" and not route.request.is_navigation_request():
            return await _quietly(route.fallback())
        await self._brake(route)

    def _socket(self, ws) -> None:
        host, netloc = host_of(ws.url), urlsplit(ws.url).netloc
        near = self.page.url if self.page else ""
        if guard.is_local(host) and not self.trust.wrote(netloc) and urlsplit(near).netloc != netloc:
            return                           # not connected: the page sees a silent line
        server = ws.connect_to_server()

        def out(message):
            text = message if isinstance(message, str) else message.decode("utf-8", "ignore")
            now = self.link.tabs if getattr(self.link, "tabs", None) else self
            why, news = now.brake.message(ws.url, text, near)
            if why and news:
                now._events.append(Event("held", why))
            if not why:
                server.send(message)
        ws.on_message(out)

    async def _held(self, r) -> str:
        parts, host, moves = urlsplit(r.url), host_of(r.url), r.is_navigation_request()
        try:
            near, inner = r.frame.url, r.frame.parent_frame is not None
            if r.frame.page in self._others or (
                    self._over or self.link.tabs is not self) and r.frame.page not in self.mine.values():
                return ""                    # the owner's, or a later task's
        except Exception:                    # a page that is only now being made
            near, inner = "", False
        near = near if near.startswith("http") else self.page.url if self.page else ""
        if moves and not inner and self.page:
            self._sent_form = r.method == "POST"
        if parts.scheme in ("http", "https") and not self.trust.wrote(parts.netloc) and not (
                guard.is_local(host_of(near)) and urlsplit(near).netloc == parts.netloc) and (
                guard.is_local(host) or moves and not self.trust.named(host) and await self._leads_inside(host)):
            if moves and (not inner or guard.is_local(host)) and parts.netloc not in self._told:
                self._told.add(parts.netloc)
                self._events.append(Event("local", f"{parts.netloc} is inside this computer or network and the owner did not "
                                          f"name it, so {'a frame from there is left empty' if inner else 'it was not opened'}"))
            return "local"
        body = (r.post_data_buffer or b"").decode("utf-8", "ignore") if r.method not in ("GET", "HEAD", "OPTIONS") else ""
        why, news = self.brake.judge(r.method, r.url, near, body, moves, inner, r.resource_type == "ping")
        if why and news:
            self._events.append(Event("held", why))
        elif why and self.brake.doing in TOUCHES - {"type"} and self._noted != self.brake.turn:
            self._noted = self.brake.turn    # said once in a step
            self._events.append(Event("kept", why))
        return why

    async def _leads_inside(self, host: str) -> bool:
        if host not in self._inward:
            try:
                self._inward[host] = await asyncio.wait_for(
                    asyncio.get_running_loop().run_in_executor(None, guard.leads_inside, host), 4)
            except Exception:
                return False
        return self._inward[host]

    def _spawn(self, coro):
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_page(self, page):
        async def ours():
            try:
                opener = await page.opener()
            except Exception:
                return
            if page not in self.mine.values() and (opener is None or opener not in self.mine.values()):
                self._others.add(page)
            if self._resting or page in self._others or page in self.mine.values():
                return                       # the owner's own new tab
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            if not page.is_closed():
                n = await self._join(page)
                self._events.append(Event("tab", f"a new tab {n} opened: {show_url(page.url, self.secrets)[:150]}; now working there"))
        self._spawn(ours())

    async def _on_dialog(self, d, late=False):
        if self._resting:
            return                           # the owner answers it
        self._waiting.pop(d.page, None)
        answer, self._answer = self._answer, None
        text = mask(squash(d.message), self.secrets)[:600]
        if d.type == "beforeunload":
            text = "Leave this page? What was not saved is lost"
        try:
            if d.type == "alert":
                await d.accept()
                self._events.append(Event("dialog", f"the page said: \"{text}\" (closed)"))
            elif answer and (not answer[0] or answer[1] == text):
                await (d.accept(answer[2]) if answer[2] else d.accept()) if answer[0] else d.dismiss()
                self._events.append(Event("dialog", f"answered {'OK' if answer[0] else 'Cancel'} to: \"{text}\""))
            else:                            # a yes counts only for the words it was given to
                await d.dismiss()
                self._events.append(Event("asked", text, d.type))
        except Exception as e:
            if not late:                     # else the owner has answered it already
                self._events.append(Event("dialog", f"a dialog could not be answered: {e}"))

    def _on_chooser(self, chooser):
        self._chooser = chooser
        self._events.append(Event("chooser", "the page asks for a file: use upload on that button"))

    def events(self) -> list[Event]:
        got, self._events = self._events, []
        for f in self.link.files[self._files:]:
            if f["state"] == "inProgress":
                break
            self._files += 1
            got.append(Event("download", f"download {f['name']}: {f['state']}" +
                             (f", saved as {f['path']}" if f["path"] else ""), f))
        return got

    # ── eyes ────────────────────────────────────────────────────────────────
    async def _live(self):
        if self.page is None or self.page.is_closed():
            left = [p for p in self.mine.values() if not p.is_closed()]
            if left:
                self.page = left[-1]
            elif self.link.alive:
                await self._join(await self.link.context.new_page())
            else:
                raise links.NoBrowser("the browser was closed")
        return self.page

    async def _settle(self, limit: float = 6.0) -> None:
        """Until the page has loaded and stopped changing, or the time is up."""
        page, until = await self._live(), time.monotonic() + limit
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=limit * 1000)
        except Exception:
            pass
        last, calm = None, 0
        while time.monotonic() < until:
            try:
                now = await asyncio.wait_for(page.evaluate(_BUSY_JS), 2)
            except Exception:
                now = None
            calm = calm + 1 if now is not None and now == last and "busy" not in now else 0
            if calm >= 2 and (now or "").startswith(("complete", "interactive")):
                return
            last = now
            await asyncio.sleep(0.15)

    async def _secrets(self, page) -> bool:
        """Learn what secret fields hold, to blot it out. False if unsure."""
        sure = self._bare = True
        for frame in page.frames:
            try:
                got = await asyncio.wait_for(frame.locator("input,textarea").evaluate_all(SECRETS_JS, ABOUT_ARGS), 1.5)
                self.secrets.update(squash(v) for v in got if squash(v))
                self._bare = self._bare and not any(got)
            except Exception:
                if frame.url not in ("", "about:blank") and not frame.is_detached():
                    sure = False
        return sure

    async def _look(self) -> Look:
        page = await self._live()
        why = guard.refused_page(page.url, self.trust)
        if why:
            return Look(url=page.url, title="", problem=why)
        size = page.viewport_size or {}
        if not size:
            try:
                size = await asyncio.wait_for(page.evaluate(
                    "() => ({width: innerWidth, height: innerHeight})"), 3)
            except Exception:
                size = {"height": 800}
        tree, problem = [], ""
        for attempt in range(3):
            try:
                tree = await page.locator("html").aria_snapshot_json(mode="ai", boxes=True, timeout=12_000)
                break
            except Exception as e:
                problem = squash(str(e))[:160]
                await self._settle(2)
        else:
            return Look(url=page.url, shown=show_url(page.url, self.secrets), problem=f"the page cannot be read: {problem}")
        sure = await self._secrets(page)
        height = int(size.get("height") or 800)
        nodes = flatten(tree, page.url, self.secrets, not sure, height)
        nodes = [n for n in nodes if not n["frame"] or not guard.refused_page(n["frame"], self.trust)]
        await self._rich_text(nodes, sure)
        look = Look(url=page.url, title=mask(squash(await page.title()), self.secrets), nodes=nodes,
                    height=height, shown=show_url(page.url, self.secrets))
        look.links = {n["url"] for n in nodes if n["role"] == "link" and n["url"]}
        look.captcha = any(n["role"] == "iframe" and CAPTCHA.search(n["url"]) and
                           n["box"][2] > 100 and n["box"][3] > 50 and n["seen"] for n in nodes)
        for n, p in self.mine.items():
            if not p.is_closed():
                try:
                    title = await asyncio.wait_for(p.title(), 1)
                except Exception:
                    title = ""
                look.tabs.append({"n": n, "title": squash(title)[:80], "url": show_url(p.url, self.secrets)[:160], "here": p is page})
        return look

    async def _rich_text(self, nodes: list[dict], sure: bool) -> None:
        """What editors hold (mail, chats, documents); the snapshot leaves it out."""
        bare = [n for n in nodes if n["role"] in ("textbox", "combobox") and not n["text"] and
                n["ref"] and not n["secret"]][:20] if sure else []

        async def fill(n):
            try:
                n["text"] = mask(squash(await self._loc(n).evaluate(
                    "e => e.isContentEditable ? e.innerText : ''", timeout=1000))[:2000], self.secrets)
            except Exception:
                return
            if n["text"]:
                n["line"] = _line(n)
        await asyncio.gather(*map(fill, bare))

    def look(self, limit: float = 75) -> Look:
        async def go():
            await self._settle(min(6.0, limit / 3))
            return await self._look()
        return self._do(go(), limit)

    def glance(self) -> Look:
        """While the owner is at work; one of their dialogs may hold the page."""
        return self.look(10)

    def _loc(self, node: dict):
        return self.page.get_by_ref(node["ref"])

    def about(self, node: dict | None) -> dict:
        """What the page knows about a control, or about what has the focus."""
        async def go():
            page = await self._live()
            if node:
                return await self._loc(node).evaluate(ABOUT_JS, ABOUT_ARGS, timeout=4000)
            frame = page.main_frame
            for _ in range(5):               # follow the focus into frames
                handle = await frame.evaluate_handle(
                    "() => { let e = document.activeElement; while (e && e.shadowRoot && "
                    "e.shadowRoot.activeElement) e = e.shadowRoot.activeElement; return e || document.body; }")
                el = handle.as_element()
                inner = await el.content_frame() if el else None
                if not inner:
                    return await el.evaluate(ABOUT_JS, ABOUT_ARGS) if el else {}
                frame = inner
            return {}
        return self._clean(self._do(go(), 12) or {})

    def _clean(self, got: dict) -> dict:
        """No secret leaves in any of its parts."""
        def wash(v):
            return mask(v, self.secrets) if isinstance(v, str) else [wash(x) for x in v] if isinstance(v, list) else v
        return {k: v if k in ("print", "href", "frame", "type", "tag") else wash(v) for k, v in got.items()}

    def shot(self) -> bytes | None:
        async def go():
            page = await self._live()
            if not await self._secrets(page) or not self._bare:
                return None                  # a picture cannot be blotted out reliably
            return await page.screenshot(type="jpeg", quality=60, scale="css", timeout=6000)
        try:
            return self._do(go(), 9)
        except Exception:
            return None

    def read(self) -> str:
        """All text of the page and its frames, tables first as rows."""
        async def go():
            page = await self._live()
            if urlsplit(page.url).path.lower().endswith(".pdf"):
                return await self._pdf(page)
            await self._secrets(page)
            out = []
            for frame in page.frames[:25]:
                try:
                    text, tables = await asyncio.wait_for(frame.evaluate(_TEXT_JS), 6)
                except Exception:
                    continue
                if tables:
                    out.append(f"TABLES:\n{tables}")
                out.append(text)
            return mask("\n".join(out), self.secrets)
        return self._do(go(), 60)

    async def _pdf(self, page) -> str:
        import io
        got = await self.link.context.request.get(page.url, timeout=30_000)
        try:
            from pypdf import PdfReader
        except ImportError:
            try:
                from PyPDF2 import PdfReader
            except ImportError:
                return "(this is a PDF and no PDF reader is installed)"
        pages = PdfReader(io.BytesIO(await got.body())).pages[:60]
        return "\n".join(p.extract_text() or "" for p in pages)

    def front(self) -> None:
        async def go():
            await (await self._live()).bring_to_front()
        try:
            self._do(go(), 8)
        except Exception:
            pass

    def rest(self, on: bool) -> None:
        """While the owner works in the page, their dialogs and file windows are theirs."""
        if on == self._resting:
            return
        self._resting = self.brake.resting = on

        async def go():
            for page in self.mine.values():
                for event, handler in self._handlers():
                    if not page.is_closed():
                        (page.remove_listener if on else page.on)(event, handler)
                d = self._waiting.pop(page, None)
                if d and not on:             # it opened meanwhile and may still block the page
                    await self._on_dialog(d, late=True)
        try:
            self._do(go(), 8)
        except Exception:
            pass

    def finish(self) -> None:
        """The tabs stay open: the owner may want to see the result. If something
        was held back, the brake stays on for it, for the page may try again."""
        self.rest(True)
        self._over = self.brake.over = True

        async def go():
            try:
                self.link.context.remove_listener("page", self._hooked)
            except Exception:
                pass
            if self.brake.ever:
                if self not in self.link.holding:
                    self.link.holding.append(self)
                for page in self.mine.values():
                    if not page.is_closed():
                        page.on("domcontentloaded", self._reloaded)
                return
            for where in [self.link.context] if self.kind == "own" else [p for p in self.mine.values() if not p.is_closed()]:
                await where.unroute("**/*", self._brake)
        try:
            self._do(go(), 8)
        except Exception:
            pass

    def left(self) -> int:
        return self.brake.left

    def holds(self) -> bool:
        return bool(self.brake.refused)

    def _reloaded(self, _page) -> None:
        """After the task a page that was loaded anew no longer tries again."""
        async def forget():
            await asyncio.sleep(0.5)
            if self._over:
                self.brake.refused.clear()
        if self._over:
            self._spawn(forget())

    def leave(self) -> bool:
        """After a no: what the page still wants to send goes with the page. The
        owner's own tab is not touched; there the brake stays on."""
        if not self.brake.refused:
            return False

        async def go():
            mine = [self, *(t for t in self.link.holding if t is not self and t.theirs is None)]
            gone = [p for t in mine for p in t.mine.values() if not p.is_closed() and p is not t.theirs]
            # A request made while a page is being left stays paused in the browser,
            # unreported, and goes out when nobody intercepts any more, even after the
            # tab is closed. So a second layer refuses all, until the first is off.
            sinks = [s for p in gone for s in await self._sink(p)]
            if gone and not [p for p in self.link.context.pages if p not in gone]:
                await self._join(await self.link.context.new_page())
            for page in gone:
                await _quietly(page.goto("about:blank", timeout=5000))
            await asyncio.sleep(0.3)
            for t in mine:
                if t.theirs is not None and not t.theirs.is_closed():
                    for page in (p for p in gone if p in t.mine.values() and t.kind != "own"):
                        await page.unroute("**/*", t._brake)
                    continue                 # the owner's tab stays, and so does its brake
                for where in [t.link.context] if t.kind == "own" else [p for p in gone if p in t.mine.values()]:
                    await where.unroute("**/*", t._brake)
                if t in self.link.holding:
                    self.link.holding.remove(t)
            await asyncio.sleep(0.4 if sinks else 0)
            for page in gone:
                await _quietly(page.close())
        try:
            self._do(go(), 40)
            if self.theirs is None or self.theirs.is_closed():
                self.brake.refused.clear()
                return False
        except Exception:
            pass
        return True

    async def _sink(self, page) -> list:
        """From now on nothing at all leaves this page."""
        out = []
        for target in [page, *page.frames[1:]]:
            try:                             # frames of other sites are targets of their own
                session = await self.link.context.new_cdp_session(target)
            except Exception:
                continue

            def refuse(e, session=session):
                self._spawn(_quietly(session.send("Fetch.failRequest", {"requestId": e["requestId"], "errorReason": "Aborted"})))
            session.on("Fetch.requestPaused", refuse)
            await session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
            out.append(session)
        return out

    def resume(self) -> None:
        """Pick up again after finish()."""
        async def go():
            self.link.context.on("page", self._hooked)
            for where in [self.link.context] if self.kind == "own" else [p for p in self.mine.values() if not p.is_closed()]:
                await where.unroute("**/*", self._brake)
                await where.route("**/*", self._brake)
        self.link.tabs, self._over, self.brake.over = self, False, False
        self.rest(False)                     # first, for an open dialog blocks the rest
        self._do(go(), 15)

    # ── hands ───────────────────────────────────────────────────────────────
    def act(self, step: dict, node: dict | None, other: dict | None = None) -> Outcome:
        async def go():
            await self._live()
            if step["do"] in _TOUCHES or step["do"] in ("open", "new_tab", "back", "forward", "reload"):
                self.brake.step(step["do"], step.get("_pass") or "", step.get("_key"))
            say = step.get("dialog")         # OK only to the very words the owner has seen
            self._answer = (say == "accept", str(step.get("_asked") or ""), str(step.get("dialog_text") or "")) if say else None
            self._chooser = None
            # In the owner's browser only this task's tabs are watched. A tab that
            # is opened by this very press would send before it is known, so for
            # that moment new ones are watched too.
            wide = self.kind != "own" and step["do"] in TOUCHES - {"type", "hover"}
            if wide:
                await self.link.context.route("**/*", self._newborn)
            try:
                got = await getattr(self, f"_{step['do']}")(step, node, other)
                await asyncio.sleep(0.4 if wide else 0)
                return got
            finally:
                self._answer = None
                if wide:
                    await self.link.context.unroute("**/*", self._newborn)
        if not hasattr(self, f"_{step['do']}") or step["do"] not in ACTIONS:
            return Outcome(False, f"unknown action '{step['do']}'")
        try:
            return self._do(go(), 75)
        except TimeoutError:
            return Outcome(False, "the browser did not answer in time")
        except links.NoBrowser:
            raise
        except Exception as e:
            return Outcome(False, _why(e))

    async def _goto(self, url: str) -> Outcome:
        page = await self._live()
        try:
            got = await page.goto(url, wait_until="domcontentloaded", timeout=35_000)
        except Exception as e:
            if "Download is starting" in str(e) or "ERR_ABORTED" in str(e):
                return Outcome(True, "the address started a download or stayed on the page")
            return Outcome(False, _why(e))
        self.trust.been.add(host_of(page.url))
        if got and got.status >= 400:
            return Outcome(False, f"the site answered {got.status} for {show_url(url, self.secrets)}")
        return Outcome(True, f"opened {show_url(page.url, self.secrets)[:200]}", True)

    async def _open(self, step, node, other):
        if self.page is self.theirs:         # never take the owner's open page away
            await self._join(await self.link.context.new_page())
        return await self._goto(step["url"])

    async def _back(self, step, node, other):
        if self.page is self.theirs:
            return Outcome(False, _THEIRS)
        got = await self.page.go_back(wait_until="domcontentloaded", timeout=20_000)
        return Outcome(True, "went back", True) if got else Outcome(False, "there is no earlier page")

    async def _forward(self, step, node, other):
        if self.page is self.theirs:
            return Outcome(False, _THEIRS)
        got = await self.page.go_forward(wait_until="domcontentloaded", timeout=20_000)
        return Outcome(True, "went forward", True) if got else Outcome(False, "there is no later page")

    async def _reload(self, step, node, other):
        if self.page is self.theirs:
            return Outcome(False, _THEIRS)
        if self._sent_form:
            return Outcome(False, "reloading here would send the form a second time; open the address again instead")
        await self.page.reload(wait_until="domcontentloaded", timeout=30_000)
        return Outcome(True, "reloaded", True)

    async def _click(self, step, node, other):
        if "disabled" in node["states"]:
            return Outcome(False, "it is switched off (disabled); something else must be done first")
        loc = self._loc(node)
        if self.page is self.theirs and node["role"] == "link" and node["url"].startswith("http") and \
                host_of(node["url"]) != host_of(self.page.url):
            await self._join(await self.link.context.new_page())
            return await self._goto(node["url"])
        kw = {"timeout": 4000}
        if step.get("button") in ("right", "middle"):
            kw["button"] = step["button"]
        if step.get("double"):
            await loc.dblclick(**kw)
            return Outcome(True, "double-clicked")
        try:
            await loc.click(**kw)
        except Exception as e:
            if "outside of the viewport" in str(e) or "not stable" in str(e):
                await loc.click(timeout=5000, force=True)
            else:
                raise
        return Outcome(True, "clicked")

    async def _click_at(self, step, node, other):
        """For pages painted on a canvas. x and y run from 0 to 1000."""
        size = await self.page.evaluate("() => [innerWidth, innerHeight]")
        x, y = (max(0.0, min(1000.0, float(step.get(k) or 0))) / 1000 * s for k, s in zip("xy", size))
        await self.page.mouse.click(x, y, click_count=2 if step.get("double") else 1)
        return Outcome(True, f"clicked at {step.get('x')},{step.get('y')}")

    def at_point(self, step: dict) -> dict:
        async def go():
            size = await self.page.evaluate("() => [innerWidth, innerHeight]")
            x, y = (max(0.0, min(1000.0, float(step.get(k) or 0))) / 1000 * s for k, s in zip("xy", size))
            frame = self.page.main_frame
            for _ in range(5):
                handle = await frame.evaluate_handle(
                    "([x, y]) => { let e = document.elementFromPoint(x, y); while (e && e.shadowRoot) { const i = "
                    "e.shadowRoot.elementFromPoint(x, y); if (!i || i === e) break; e = i; } return e; }", [x, y])
                el = handle.as_element()
                if not el:
                    return {}
                inner = await el.content_frame()
                if not inner:
                    return await el.evaluate(ABOUT_JS, ABOUT_ARGS)
                spot = await el.evaluate("e => { const r = e.getBoundingClientRect(); return [r.x + e.clientLeft, r.y + e.clientTop]; }")
                x, y, frame = x - spot[0], y - spot[1], inner
            return {"opaque": True}
        return self._clean(self._do(go(), 10))

    async def _hover(self, step, node, other):
        await self._loc(node).hover(timeout=6000)
        return Outcome(True, "pointing at it")

    async def _value(self, loc) -> str:
        return await loc.evaluate("e => 'value' in e && !/^(LI|BUTTON)$/.test(e.tagName) ? e.value : e.innerText", timeout=4000)

    async def _type(self, step, node, other):
        loc, text = self._loc(node), str(step.get("text") or "")
        if node["role"] != "searchbox" and not step.get("_search"):
            self.brake.wrote(text)           # words of a search may travel
        kind = await loc.evaluate("e => [e.tagName, (e.type || '').toLowerCase(), e.isContentEditable, !!e.readOnly || !!e.disabled]", timeout=4000)
        if kind[3]:
            return Outcome(False, "this field cannot be written in; it may open a picker when clicked")
        if kind[0] == "SELECT":
            return await self._select({**step, "option": text}, node, other)
        if kind[1] in ("date", "time", "month", "week", "datetime-local"):
            await loc.fill(text, timeout=6000)
            got = await self._value(loc)
            return Outcome(got.startswith(text), f"holds {got or 'nothing'}", got.startswith(text))
        if kind[0] == "INPUT":
            text = text.strip("\r\n")
        if kind[0] not in ("INPUT", "TEXTAREA") and not kind[2]:
            inner = loc.locator("input:visible,textarea:visible,[contenteditable]:visible").first
            if await inner.count():
                loc = inner
            else:                            # a box that opens a field when pressed
                await loc.click(timeout=5000)
                await self.page.keyboard.insert_text(squash(text))
                return Outcome(True, "typed with the keyboard into what opened")
        # Fields that offer suggestions need real keys, and a moment for the list.
        offers = await loc.evaluate("e => e.getAttribute('role') === 'combobox' || !!e.getAttribute('aria-autocomplete') || "
                                    "!!e.getAttribute('list') || (e.tagName === 'INPUT' && e.getAttribute('autocomplete') === 'off')")
        slow = step.get("slow") or offers and len(text) < 80 or node["role"] in ("combobox", "searchbox") and len(text) < 80
        was = await self._value(loc) if step.get("append") else ""
        want = was + text
        if slow and not step.get("append"):
            await loc.fill("", timeout=6000)
            await self._write(loc, text, 35)
        elif step.get("append"):
            # No key means "to the end" on every system, so the caret is put there.
            await loc.focus(timeout=4000)
            await loc.evaluate("""e => { if ('value' in e) { try { e.setSelectionRange(e.value.length, e.value.length); }
                catch (_) { const v = e.value; e.value = ''; e.value = v; } }
                else { const s = getSelection(); s.selectAllChildren(e); s.collapseToEnd(); } }""")
            await self._write(loc, text)
        else:
            await loc.fill(text, timeout=6000)
        got = await self._value(loc)
        if not _same(want, got) and not slow and not step.get("append"):
            await loc.fill("", timeout=5000)
            await self._write(loc, text)
            got = await self._value(loc)
        shown = squash(got)[:200]
        if _same(want, got):
            until = time.monotonic() + 1.5
            while offers and time.monotonic() < until:
                await asyncio.sleep(0.15)
                if await self.page.locator("[role=option]:visible,[role=listbox] li:visible").count():
                    return Outcome(True, f"the field holds \"{shown}\" and suggestions are open: pick the right one", True)
            return Outcome(True, f"the field holds \"{shown}\"", True)
        if _loose(want) == _loose(got) and not re.search(r"\d[.,]\d", want):
            return Outcome(True, f"the site wrote it as \"{shown}\"", True)
        return Outcome(False, f"the field now holds \"{shown}\" instead of what was typed")

    async def _write(self, loc, text: str, delay: int = 15) -> None:
        """Key by key, but a line break is never an Enter: that would send."""
        await loc.focus(timeout=4000)
        for i, part in enumerate(re.split(r"\r\n|[\r\n]", text)):
            if i:
                await self.page.keyboard.press("Shift+Enter")
            await self.page.keyboard.type(part, delay=delay)

    async def _select(self, step, node, other):
        loc = self._loc(node)
        want = step.get("option") or step.get("text") or ""
        many = [str(w) for w in (want if isinstance(want, list) else [want])]
        if await loc.evaluate("e => e.tagName", timeout=4000) == "SELECT":
            have = await loc.evaluate("e => [...e.options].map(o => [o.label.trim(), o.value, o.disabled])")
            picks = []
            for w in many:
                hit = _best(w, [h[0] for h in have]) if w else None
                if hit is None:
                    hit = next((i for i, h in enumerate(have) if h[1] == w), None)
                if hit is None:
                    return Outcome(False, f"there is no option \"{w}\"; there are: " + " / ".join(h[0] for h in have[:40]))
                picks.append(hit)
            await loc.select_option(index=picks if len(picks) > 1 else picks[0], timeout=5000)
            try:
                got = await loc.evaluate("e => [...e.selectedOptions].map(o => o.label.trim())", timeout=4000)
            except Exception as e:
                if not _left_page(e):
                    raise
                return Outcome(True, f"selected {', '.join(have[i][0] for i in picks)}, and the page loaded anew: see there whether it counts")
            ok = got == [have[i][0] for i in sorted(picks)]
            return Outcome(ok, f"selected: {', '.join(got) or 'nothing'}", ok)
        for w in many:                       # a home-made list
            w = squash(w)
            if not await self._option(w):
                await loc.click(timeout=5000)
                await asyncio.sleep(0.4)
            option = await self._option(w)
            if not option:
                inner = loc if await loc.evaluate("e => e.tagName") == "INPUT" else loc.locator("input").first
                if await inner.count():
                    await inner.press_sequentially(w, delay=40, timeout=8000)
                    for _ in range(12):
                        await asyncio.sleep(0.25)
                        option = await self._option(w)
                        if option:
                            break
            if not option:
                return Outcome(True, f"opened the list but \"{w}\" is not in it yet: look at the choices")
            await option.click(timeout=5000)
            await asyncio.sleep(0.3)
        got = squash(await loc.evaluate("e => ('value' in e && e.value) || e.innerText || ''", timeout=3000))[:120] \
            if await loc.count() else ""
        ok = all(_loose(w) in _loose(got) for w in many)
        return Outcome(True, f"picked it; the control shows \"{got}\"", ok)

    async def _option(self, name: str):
        """The visible choice with this name, in the page or any frame."""
        for frame in self.page.frames:
            for role in ("option", "menuitem", "menuitemradio", "treeitem"):
                try:
                    seen = [(h, squash(await h.inner_text(timeout=1500))) for h in (await frame.get_by_role(role).all())[:200]
                            if await h.is_visible()]
                except Exception:
                    continue
                hit = _best(name, [text for _h, text in seen])
                if hit is not None:
                    return seen[hit][0]
        return None

    async def _check(self, step, node, other):
        loc, want = self._loc(node), step.get("on", True) not in (False, "false", "off", 0)

        async def state():
            return await loc.evaluate(
                "e => { const c = e.matches('input') ? e : e.querySelector('input[type=checkbox],input[type=radio]') || (e.control); "
                "const a = e.getAttribute('aria-checked') ?? e.getAttribute('aria-pressed') ?? e.getAttribute('aria-selected'); "
                "return a !== null && !(c && c === e) ? a === 'true' : c ? !!c.checked : null; }", timeout=4000)
        now = await state()
        if now is None:
            return Outcome(False, "this control has no on/off state: use click")
        if now == want and not (self.brake.may == "all" and step.get("_again")):
            return Outcome(True, f"it already was {'on' if want else 'off'}", True)
        try:
            await loc.click(timeout=4000)
        except Exception:
            await loc.evaluate("e => { const l = e.labels && e.labels[0]; (l || e).click(); }")
        for _ in range(8):
            await asyncio.sleep(0.15)
            try:
                if await state() == want:
                    return Outcome(True, f"it is {'on' if want else 'off'} now", True)
            except Exception as e:
                if not _left_page(e):
                    raise
                return Outcome(True, "pressed it, and the page loaded anew: see there whether it counts")
        return Outcome(False, f"it did not turn {'on' if want else 'off'}")

    async def _slide(self, step, node, other):
        loc, want = self._loc(node), float(step.get("value") if step.get("value") is not None else 0)
        read = "e => parseFloat(e.matches('input') ? e.value : e.getAttribute('aria-valuenow'))"
        if await loc.evaluate("e => e.matches('input[type=range],input[type=number]')", timeout=4000):
            await loc.fill(str(int(want) if want == int(want) else want), timeout=5000)
        else:
            await loc.focus(timeout=4000)
            last = None
            for _ in range(400):
                now = await loc.evaluate(read)
                if now != now or now == want or now == last:
                    break
                if last is not None and (last < want < now or now < want < last):
                    break
                last = now
                await loc.press("ArrowRight" if now < want else "ArrowLeft")
        got = await loc.evaluate(read)
        return Outcome(abs(got - want) < 1e-6, f"it stands at {got:g}", abs(got - want) < 1e-6)

    async def _drag(self, step, node, other):
        if not other:
            return Outcome(False, "say where to drop it: to")
        try:
            await self._loc(node).drag_to(self._loc(other), timeout=8000, steps=12)
        except TypeError:
            await self._loc(node).drag_to(self._loc(other), timeout=8000)
        return Outcome(True, "dragged and dropped")

    async def _upload(self, step, node, other):
        files = [str(f) for f in step["files"]]
        loc = self._loc(node)
        async def held(el):
            return await el.evaluate("e => [...(e.files || [])].map(f => f.name)")
        want = [Path(f).name for f in files]
        if await loc.evaluate("e => e.matches('input[type=file]')", timeout=4000):
            await loc.set_input_files(files, timeout=15_000)
            got = await held(loc)
            return Outcome(got == want or not got, f"holds {', '.join(got) or 'the site took it'}", got == want)
        async with self.page.expect_file_chooser(timeout=6000) as waiting:
            await loc.click(timeout=5000)
        chooser = await waiting.value
        if len(files) > 1 and not chooser.is_multiple():
            return Outcome(False, "this place takes one file at a time")
        await chooser.set_files(files, timeout=15_000)
        try:
            got = await held(chooser.element)
        except Exception:
            got = []
        self._events = [e for e in self._events if e.kind != "chooser"]
        return Outcome(True, f"handed over {', '.join(want)}", got == want)

    async def _keys(self, step, node, other):
        parts = guard.combo(step.get("keys"))
        combo = "+".join(parts).replace("ControlOrMeta", "Ctrl/Cmd")
        if not parts:
            return Outcome(False, "say which key: keys")
        if "ControlOrMeta" in parts[:-1] and parts[-1].lower() in tuple("qwtnposrl") or parts[-1] in ("F5", "F11") or \
                "Alt" in parts[:-1] and parts[-1] in ("F4", "ArrowLeft", "ArrowRight", "Home"):
            return Outcome(False, "that shortcut belongs to the browser window: use open, reload, back, new_tab, close_tab or save_page")
        if node:
            await self._loc(node).focus(timeout=4000)
        times = max(1, min(50, int(step.get("times") or 1)))
        for _ in range(times):
            await self.page.keyboard.press("+".join(parts))
        return Outcome(True, f"pressed {combo}" + (f" {times} times" if times > 1 else ""))

    async def _scroll(self, step, node, other):
        way = str(step.get("direction") or "down").lower()
        dx, dy = {"down": (0, 1), "up": (0, -1), "right": (1, 0), "left": (-1, 0),
                  "bottom": (0, 1), "top": (0, -1)}.get(way, (0, 1))
        far = way in ("top", "bottom")
        target = self._loc(node) if node else self.page.locator("body")
        moved = await target.evaluate(_SCROLL_JS, [dx, dy, far], timeout=5000)
        await asyncio.sleep(0.35)
        if not moved[0] and not moved[1]:
            await target.hover(timeout=2000, force=True) if node else None
            return Outcome(False, "it cannot scroll further that way")
        return Outcome(True, "scrolled" + (", this is the end" if moved[2] and dy > 0 else ""), True)

    async def _wait(self, step, node, other):
        text = str(step.get("text") or "")
        limit = max(1.0, min(30.0, float(step.get("seconds") or (15 if text else 2))))
        if not text:
            await asyncio.sleep(limit)
            return Outcome(True, "waited")
        until = time.monotonic() + limit
        while time.monotonic() < until:
            for frame in self.page.frames:
                try:
                    if await frame.get_by_text(text).first.is_visible():
                        return Outcome(True, f"\"{text}\" is there", True)
                except Exception:
                    pass
            await asyncio.sleep(0.3)
        return Outcome(False, f"\"{text}\" did not appear in {limit:.0f} seconds")

    async def _new_tab(self, step, node, other):
        await self._join(await self.link.context.new_page())
        return await self._goto(step["url"]) if step.get("url") else Outcome(True, "new tab", True)

    async def _switch_tab(self, step, node, other):
        page = self.mine.get(_int(step.get("tab")))
        if not page or page.is_closed():
            return Outcome(False, "there is no such tab")
        self.page = page
        return Outcome(True, f"now in tab {step['tab']}", True)

    async def _close_tab(self, step, node, other):
        n = _int(step.get("tab")) or next((k for k, p in self.mine.items() if p is self.page), 0)
        page = self.mine.get(n)
        if not page or page.is_closed():
            return Outcome(False, "there is no such tab")
        if page is self.theirs:
            return Outcome(False, "that is the tab the owner had open; it stays")
        await page.close()
        self.mine.pop(n, None)
        return Outcome(True, "closed", True)

    async def _save_page(self, step, node, other):
        folder = Path(links.os.environ.get("JARVIS_DOWNLOADS") or links.HOME / "Downloads")
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w .-]+", "", squash(step.get("name")) or squash(await self.page.title()))[:60].strip(" .") or "page"
        kind = "pdf" if str(step.get("as")).lower() == "pdf" else "png"
        path, n = folder / f"{name}.{kind}", 1
        while path.exists():
            n += 1
            path = folder / f"{name} {n}.{kind}"
        if kind == "pdf":
            await self.page.pdf(path=str(path), print_background=True)
        else:
            tall = await self.page.evaluate("() => document.documentElement.scrollHeight")
            await self.page.screenshot(path=str(path), full_page=tall < 15_000, timeout=20_000)
        return Outcome(path.stat().st_size > 0, f"saved {path}", path.stat().st_size > 0)

    def sign_in(self, host: str, username: str, password: str) -> Outcome:
        """Fill a saved sign-in in code; the password never reaches a model.
        Some sites ask for the name first and the password on the next page."""
        async def go():
            page = await self._live()
            self.secrets.add(squash(password))
            self.brake.step("sign_in", "all", "sign_in")
            sent_name = False
            for _ in range(3):
                if host_of(page.url) != host:
                    return Outcome(False, f"the page moved to {host_of(page.url)}, so nothing was filled in")
                box = page.locator("input[type=password]:visible").first
                name = page.locator('input[autocomplete="username"]:visible,input[type=email]:visible,'
                                    'input[name*="user" i]:visible,input[name*="email" i]:visible,'
                                    'input[name*="login" i]:visible,input[id*="user" i]:visible,'
                                    'input[id*="email" i]:visible,input[type=tel]:visible').first
                if not sent_name and await name.count():
                    await name.fill(username, timeout=5000)
                    sent_name = True
                    if not await box.count():
                        await name.press("Enter")
                        await self._settle(8)
                        continue
                if not await box.count():
                    return Outcome(False, "I found no password field here")
                await box.fill(password, timeout=5000)
                await box.press("Enter")
                await self._settle(10)
                still = await page.locator("input[type=password]:visible").count()
                return Outcome(not still, "the sign-in form is gone" if not still else
                               "the sign-in form is still there: the site did not accept it, or wants more", not still)
            return Outcome(False, "the sign-in page did not go on to the password")
        try:
            return self._do(go(), 60)
        except Exception as e:
            return Outcome(False, _why(e))

    def lost(self) -> bool:
        return not self.link.alive

    def revive(self) -> bool:
        """After a crashed tab: the same address in a new one."""
        url = self.page.url if self.page else ""

        async def go():
            old = self.page
            self.page = None
            for n, p in list(self.mine.items()):
                if p is old:
                    del self.mine[n]
            await self._join(await self.link.context.new_page())
            if url.startswith("http"):
                await self._goto(url)
        try:
            self._do(go(), 60)
            return True
        except Exception:
            return False


# What the brain may ask for, and whether it needs a control on the page.
ACTIONS = {"open": False, "back": False, "forward": False, "reload": False, "click": True,
           "click_at": False, "hover": True, "type": True, "select": True, "check": True,
           "slide": True, "drag": True, "upload": True, "keys": False, "scroll": False,
           "wait": False, "new_tab": False, "switch_tab": False, "close_tab": False,
           "save_page": False}


def _int(v) -> int:
    try:
        return int(str(v).strip("[] "))
    except ValueError:
        return 0


def _loose(text) -> str:
    return re.sub(r"[\W_]+", "", guard.plain(text))


def _number(text: str) -> float | None:
    text = re.sub(r"(?i)\b(usd|bdt|eur|gbp|inr|tk|taka)\b|[$৳€£₹,\s]", "", guard.plain(text))
    return float(text) if re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)", text) else None


def _same(want: str, got: str) -> bool:
    """5 and $5.00 are the same amount, 50 and $5.00 are not."""
    if squash(want) == squash(got):
        return True
    a, b = _number(want), _number(got)
    signs = [set(re.findall(r"[$৳€£₹]", x)) for x in (want, got)]
    return a is not None and a == b and not str(want).strip().startswith("0") and \
        not (signs[0] and signs[1] and signs[0] != signs[1])


def _best(want: str, have: list[str]) -> int | None:
    """The one option meant: by exact text, else the only one that begins with
    or contains it as whole words. Male is not Female, 1 is not 10."""
    def words(t):
        return " ".join(re.findall(r"[^\W_]+(?:[.,]\d+)*", guard.plain(t))) or guard.plain(t)
    w, all_ = words(want), [words(h) for h in have]
    for test in (lambda h: h == w, lambda h: h.startswith(w + " "), lambda h: f" {w} " in f" {h} "):
        hits = [i for i, h in enumerate(all_) if w and test(h)]
        if len({all_[i] for i in hits}) == 1:
            return hits[0]
        if hits:
            return None
    return None


_THEIRS = "this is the tab the owner had open; it is not led away. Open the address in a new tab"


def _why(e: Exception) -> str:
    """Playwright's long log as the one reason that helps."""
    text = str(e)
    found = re.search(r"(<[^\n]{0,160}>)[^\n]{0,60} intercepts pointer events", text)
    if found:
        return f"something lies on top of it: {found.group(1)}. Close that first"
    for sign, words in (("element is not visible", "it is there but not visible"),
                        ("element is not enabled", "it is switched off (disabled); something else must be done first"),
                        ("ERR_NAME_NOT_RESOLVED", "there is no such site"),
                        ("ERR_INTERNET_DISCONNECTED", "there is no internet connection"),
                        ("ERR_CERT", "the site's certificate is not valid, so it was not opened"),
                        ("ERR_CONNECTION", "the site does not answer"),
                        ("Target closed", "the tab was closed"),
                        ("has been closed", "the tab was closed"),
                        ("not found in the current page snapshot", "it is not on the page any more")):
        if sign in text:
            return words
    if "Timeout" in text:
        last = [x.strip(" -") for x in text.splitlines() if x.strip().startswith("-")]
        return "it did not react in time" + (f" ({last[-1][:100]})" if last else "")
    return squash(text.split("Call log")[0])[:200]


def _front_page(browser: str) -> str:
    """The address of the owner's front tab, where the system can tell."""
    if links.OS != "Darwin" or links.sealed():
        return ""
    try:
        from actions import _mac_chrome as mc
        return mc.active_url(browser)
    except Exception:
        return ""


def _front_title() -> str:
    if links.sealed():
        return ""
    try:
        from core.pc import ui
        window, _why_not = ui.find_window()
        return squash((window or {}).get("title"))
    except Exception:
        return ""
