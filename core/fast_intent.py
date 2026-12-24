"""Deterministic fast-path brain for the commands the user gives every day.

WHY: the planner round-trip (Gemini SMART, up to ~20s on a bad ladder day)
was paid even for "Nvidia share price koto", "incognito kholo" or
"YouTube e MrBeast search koro" — goals whose correct tool is obvious.
Skydive-fast starts with not thinking when thinking adds nothing: match
the obvious patterns locally in microseconds, hand the worker a ready
plan, and reserve the LLM planner for genuinely open goals.

MATURITY RULE (20-bag): a compound goal is parsed WHOLE or not at all.
"Incognito khule ChatGPT te hello likhe send koro" must become
incognito(chatgpt.com) -> type -> Enter, with context carried across
clauses. The old parser matched incognito first and silently DROPPED the
rest of the goal — child-like behaviour. Now: every clause must parse,
context (incognito / Chrome profile / current site / typed text) is
tracked, known sites open by direct URL (never a Google search for the
site name), each step carries a verifier, and anything unparseable
returns None so the LLM planner owns the whole goal instead of half.

Patterns cover Bengali script, Banglish (romanised Bengali) and English,
because the user mixes all three in one sentence.
"""
from __future__ import annotations

import re

_FACT_WORDS = (
    "price", "share", "stock", "koto", "কত", "দাম", "প্রাইস", "শেয়ার",
    "news", "খবর", "weather", "আবহাওয়া", "temperature", "dollar rate",
    "ডলার", "exchange rate", "bitcoin", "crypto",
)
_INCOGNITO_WORDS = ("incognito", "ইনকগনিটো", "private window",
                    "private tab", "প্রাইভেট")
_YOUTUBE_WORDS = ("youtube", "yutub", "youtub", "ইউটিউব", "ইউটিউবে")
_PLAY_WORDS = ("play", "প্লে", "চালাও", "chalao", "chalaw", "chalu koro", "দেখাও",
               "dekhao", "শোনাও", "shonao")
_SEARCH_WORDS = ("search", "সার্চ", "খুঁজ", "khuj", "খোঁজ")
_OPEN_WORDS = ("open", "খোল", "খুল", "kholo", "khulo", "khul", "khule",
               "যাও", "jao", "নিয়ে যাও", "niye jao", "চালু", "chalu")
_PAUSE_WORDS = ("pause", "পজ", "থামাও", "thamao", "বন্ধ করো ভিডিও")
_RESUME_WORDS = ("resume", "abar chalao", "আবার চালাও", "play koro")
_SCROLL_WORDS = ("scroll", "স্ক্রল", "নিচে যাও", "niche jao",
                 "upore jao", "উপরে যাও")
_SKIP_AD_WORDS = ("skip ad", "অ্যাড স্কিপ", "ad skip", "স্কিপ করো অ্যাড")
_TYPE_WORDS = ("likho", "likhe", "likha", "type", "write",
               "লিখো", "লিখে", "লেখো", "টাইপ")
_SEND_WORDS = ("send koro", "send kore dao", "pathao", "pathiye dao",
               "enter dao", "press enter", "সেন্ড করো", "পাঠাও",
               "পাঠিয়ে দাও")

_SITE_URLS = {
    "facebook": "https://www.facebook.com", "ফেসবুক": "https://www.facebook.com",
    "messenger": "https://www.messenger.com",
    "gmail": "https://mail.google.com", "জিমেইল": "https://mail.google.com",
    "google": "https://www.google.com", "গুগল": "https://www.google.com",
    "chatgpt": "https://chatgpt.com", "chat gpt": "https://chatgpt.com",
    "চ্যাটজিপিটি": "https://chatgpt.com",
    "gemini": "https://gemini.google.com",
    "github": "https://github.com", "গিটহাব": "https://github.com",
    "instagram": "https://www.instagram.com", "ইনস্টাগ্রাম": "https://www.instagram.com",
    "whatsapp": "https://web.whatsapp.com", "হোয়াটসঅ্যাপ": "https://web.whatsapp.com",
    "youtube": "https://www.youtube.com", "ইউটিউব": "https://www.youtube.com",
    "drive": "https://drive.google.com", "ড্রাইভ": "https://drive.google.com",
    "notion": "https://www.notion.so",
    "canva": "https://www.canva.com",
    "ads manager": "https://adsmanager.facebook.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://x.com",
    "yutub": "https://www.youtube.com", "youtub": "https://www.youtube.com",
    "facebok": "https://www.facebook.com", "fecbook": "https://www.facebook.com",
    "chatgtp": "https://chatgpt.com", "gamil": "https://mail.google.com",
    "instgram": "https://www.instagram.com",
    "whats app": "https://web.whatsapp.com",
    "githb": "https://github.com",
    "daraz": "https://www.daraz.com.bd",
    "amazon": "https://www.amazon.com",
}
# Placeholder/aria hint for the main typing box per site (fuzzy matched).
_SITE_TYPE_HINT = {
    "chatgpt": "Ask ChatGPT", "chat gpt": "Ask ChatGPT",
    "চ্যাটজিপিটি": "Ask ChatGPT",
    "gemini": "Ask Gemini",
    "whatsapp": "Type a message", "হোয়াটসঅ্যাপ": "Type a message",
    "messenger": "Aa",
    "youtube": "Search", "ইউটিউব": "Search",
    "google": "Ask Google", "গুগল": "Ask Google",
}

_FILLER = re.compile(
    r"\b(jarvis|please|plz|koro|kor|koren|dao|de|daw|koto|ki|ke|e|te|"
    r"ta|ti|ekta|ekhon|ajke|ajker|current|today|now|search|khujo|khuj|"
    r"dekho|dekhao|bolo|bol|janaw|janao|open|kholo|khulo|khule|play|chalao|"
    r"youtube|yutub|video|videos|latest|popular|prothom|first|shesh|er|profile|kore|khule|chalaw|chalao|ta|search)\b|"
    r"(জারভিস|প্লিজ|করো|কর|দাও|কত|কি|কে|তে|টা|একটা|এখন|আজকে|আজকের|"
    r"সার্চ|খুঁজো|খুঁজ|দেখো|দেখাও|বলো|জানাও|খোলো|খুলো|খুলে|প্লে|চালাও|"
    r"ইউটিউব|ইউটিউবে|ভিডিও|এর|র|ে|লিখে|দিয়ে|সর্বশেষ|প্রথম|জনপ্রিয়)",
    re.IGNORECASE,
)

_CLAUSE_SPLIT = re.compile(
    r"\s*(?:,?\s*(?:tarpor|tar pore|erpor|er pore|and then|then|"
    r"তারপর|এরপর|তার পরে|এর পরে)\s+|;\s*)",
    re.IGNORECASE,
)


def _clean_query(goal: str) -> str:
    q = _FILLER.sub(" ", goal or "")
    q = re.sub(r"[?!।,;:]+", " ", q)
    return re.sub(r"\s+", " ", q).strip(" -")


def _domain(url: str) -> str:
    m = re.search(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1) if m else ""


class _Plan:
    """Accumulates steps with sequential deps + carried context."""

    def __init__(self, have):
        self.have = have
        self.steps: list[dict] = []
        self.incognito = False        # pending: merge into next navigation
        self.profile: str | None = None
        self.site: str | None = None  # current site name (context)
        self.last_typed: str = ""
        self.last_query: str = ""
        self.new_tab = False  # 26-bag: "notun tab-e X kholo" = new TAB
        # inside same profile window, never extra window/tab pile

    def add(self, verb, tool, args, verify=None):
        if not self.have(tool):
            raise _NoPlan
        sid = len(self.steps) + 1
        self.steps.append({
            "id": sid, "verb": verb, "tool": tool, "args": args,
            "deps": [sid - 1] if sid > 1 else [],
            "verify": verify, "timeout_s": None,
        })
        return self.steps[-1]

    def flush_incognito(self):
        """Emit a bare incognito step if no navigation absorbed it."""
        if self.incognito:
            self.incognito = False
            self.add("open incognito window", "browser_control",
                     {"action": "new_tab", "incognito": True,
                      "browser": "chrome"},
                     verify={"kind": "result_contains",
                             "text": "incognito"})

    def navigate(self, verb, url, site=None):
        args = {"action": "go_to", "url": url, "browser": "chrome"}
        if self.incognito:
            args["incognito"] = True
            self.incognito = False
            verb = verb + " (incognito)"
        if self.profile:
            args["profile"] = self.profile
        if self.new_tab:
            args["new_tab"] = True
            self.new_tab = False
            verb = verb + " (new tab, same profile window)"
        self.site = site or self.site
        return self.add(verb, "browser_control", args,
                        verify={"kind": "url_contains",
                                "text": _domain(url)})


class _NoPlan(Exception):
    pass


def _site_in(low: str) -> str | None:
    """Longest known-site name present in the clause."""
    hits = [name for name in _SITE_URLS if name in low]
    return max(hits, key=len) if hits else None


def _extract_type(clause: str, low: str):
    """Return (text, send) if clause is a typing instruction, else None."""
    if not any(w in low for w in _TYPE_WORDS):
        return None
    # Send intent only counts AFTER the type verb: a message that itself
    # contains "pathao" ("price list pathao likho") is not a send order.
    _vm = re.search(r"(?:likho|likhe|লিখো|লিখে|লেখো|type|write)",
                    low)
    _tail = low[_vm.end():] if _vm else low
    if _vm and _vm.group(0) in ("type", "write"):
        send = any(w in _tail for w in
                   ("send koro", "send kore dao", "press enter",
                    "enter dao"))
    else:
        send = any(w in _tail for w in _SEND_WORDS)
    text = ""
    # Quoted text wins: likho "hello world" / "hello" likho
    m = re.search(r"[\"'“](.+?)[\"'”]", clause)
    if m:
        text = m.group(1).strip()
    else:
        # "<text> likho/likhe send koro" — text before the type verb.
        m = re.match(
            r"^(.*?)\s+(?:likho|likhe|লিখো|লিখে|লেখো)(?:\s|$)(.*)$",
            clause, re.IGNORECASE)
        if m and m.group(1).strip():
            text = m.group(1).strip()
        else:
            # "likho <text>" / "type <text>" — text after the verb.
            m = re.search(
                r"(?:likho|likhe dao|likhe daw|type koro|type|write|"
                r"লিখো|লিখে দাও|লেখো|টাইপ করো)\s*[:\-]?\s*(.+)$",
                clause, re.IGNORECASE)
            if m:
                text = m.group(1).strip()
    if not text:
        return None
    # Strip routing words that are not part of the message.
    _sites = "|".join(re.escape(k) for k in
                      sorted(_SITE_URLS, key=len, reverse=True))
    for _ in range(8):  # "jarvis khule chatgpt te hello" -> "hello"
        text = re.sub(
            r"^(?:jarvis|please|plz|ekhon|ekhane|here|khule|kholo|khulo|"
            r"open|incognito|খুলে|খোলো|খুলো|"
            r"(?:" + _sites + r")\s+(?:খুলে|খোলো|khule|kholo|open|te|e|a|তে|এ))\s+",
            "", text, flags=re.IGNORECASE)
    if send:
        for w in ("send koro", "send kore dao", "press enter",
                  "enter dao", "pathiye dao", "সেন্ড করো", "পাঠিয়ে দাও"):
            if text.lower().endswith(w):
                text = text[: -len(w)].strip(" ,")
    # NOTE: do not strip send words from the message body itself
    # ("price list pathao likhe send koro" types the whole message).
    text = text.strip(" \"'“”")
    if not text or text.lower() in ("likho", "type", "write"):
        return None
    return text, send


def _window_args(spec: dict, text: str) -> dict:
    """browser_control args for a parsed window-layout spec. Verified
    result must contain 'Verified' — a resize claim without read-back
    bounds matching the target is a failure, not done (Skydive rule)."""
    action = "arrange_windows" if spec.get("kind") in ("split","split_named") \
        else "resize_window"
    args = {"action": action, "browser": "chrome", "text": text,
            "kind": spec.get("kind"), "app": spec.get("app") or ""}
    for k in ("pct", "side", "w", "h", "span", "ratios", "count", "targets"):
        if spec.get(k) is not None:
            args[k] = spec[k]
    return args


def _parse_clause(plan: _Plan, clause: str) -> None:
    """Parse one clause into steps; raise _NoPlan if not understood."""
    g = clause.strip(" ,.")
    if not g:
        return
    low = g.lower()

    # Window sizing clause (Skydive-window): "50% koro", "left half koro",
    # "1200x800 koro", "fullscreen koro" — deterministic, verified.
    try:
        from core.window_layout import parse_window_command as _pwc
        _spec = _pwc(g)
    except Exception:
        _spec = None
    if _spec and not (plan.site is None and _site_in(low)
                      and any(w in low for w in _OPEN_WORDS)
                      and _spec.get("kind") != "split"
                      and "window" not in low and "উইন্ডো" not in low):
        plan.flush_incognito()
        plan.add("resize window exact", "browser_control",
                 _window_args(_spec, g),
                 verify={"kind": "result_contains", "text": "Verified"})
        return

    # Chrome profile context: "profile trial ai te ..." prefix form.
    m0 = re.search(r"^profile\s+([a-z0-9][a-z0-9 ._-]{0,60}?)\s+(?:e|te|a)\b",
                   low)
    if m0:
        plan.profile = m0.group(1).strip()
        g = g[m0.end():].strip(" ,")
        low = g.lower()
        if not g:
            return
    # Chrome profile context: "trial ai profile e ..." (not a site name).
    m = re.search(r"([a-z0-9][a-z0-9 ._-]{0,60}?)\s+profile\s*(?:e|te|a|এ|তে)?\b",
                  low)
    if m and m.group(1).strip() not in _SITE_URLS and \
            m.group(1).strip().split()[-1] not in (
                "amar", "my", "tomar", "nijer", "আমার", "তোমার"):
        _prof = m.group(1).strip()
        for _ in range(6):
            _prof = re.sub(r"^(jarvis|please|plz|ekhon|youtube|facebook|"
                           r"chatgpt|gmail|google|kholo|khule|open|"
                           r"notun tab|new tab|e|te|a)\s+", "", _prof)
        try:
            from core.brain import canonical_profile as _cp
            _prof = _cp(_prof)
        except Exception:
            pass
        plan.profile = _prof
        # 26-bag: "youtube kholo trial ai profile e..." — site/verb words
        # stripped from the profile name belong to the command, restore.
        _stripped = m.group(1).strip()[:len(m.group(1).strip())-len(_prof)].strip()
        g = (_stripped + " " + g[:m.start()] + " " + g[m.end():]).strip(" ,")
        low = g.lower()
        if not g:
            return

    # New-tab context (26-bag): may combine with profile+site in one
    # clause. Previously the new_tab branch returned early and dropped
    # the site/profile, or go_to dropped the new-tab intent entirely.
    if re.search(r"\b(new tab|notun tab|নতুন ট্যাব|arekta tab|"
                 r"extra tab)\b", low) and not re.search(
            r"\b(close|kete dao|bondho koro|বন্ধ করো)\b", low):
        plan.new_tab = True
        g = re.sub(r"\b(ekta |arekta )?(new tab|notun tab|নতুন ট্যাব|"
                   r"extra tab)(?:\s*(?:e|te|a|এ|তে))?\b", " ", g,
                   flags=re.IGNORECASE)
        g = re.sub(r"\s+", " ", g).strip(" ,")
        low = g.lower()
        if not g or re.fullmatch(r"(jarvis|please|plz|kholo|open|koro|খোলো|করো|\s|,)+",
                                 g, re.IGNORECASE):
            args = {"action": "new_tab", "browser": "chrome"}
            if plan.profile:
                args["profile"] = plan.profile
            plan.new_tab = False
            plan.add("new tab (same profile window)", "browser_control",
                     args, verify={"kind": "result_contains",
                                   "text": "Verified"})
            return
    # Incognito context: may combine with the rest of the clause.
    if any(w in low for w in _INCOGNITO_WORDS):
        plan.incognito = True
        for w in _INCOGNITO_WORDS:
            g = re.sub(re.escape(w), " ", g, flags=re.IGNORECASE)
        # Only mode/window words: stripping verbs like "koro" would break
        # a following "send koro" in the same clause (20-bag compound).
        g = re.sub(r"\b(mode|window|মোড)\b", " ", g, flags=re.IGNORECASE)
        if re.fullmatch(r"(kholo|khulo|khule|open|on|koro|tab|"
                        r"খোলো|খুলে|করো|\s|,)+", g.strip(), re.IGNORECASE):
            g = ""
        g = re.sub(r"\s+", " ", g).strip(" ,")
        low = g.lower()
        if not g:
            return  # bare incognito; flushed/merged later

    # Typing (possibly with a site to go to first).
    typed = _extract_type(g, low)
    if typed:
        text, send = typed
        site = _site_in(low)
        # Navigate only when the site is a destination ("chatgpt te ...",
        # "chatgpt khule ..."), not when it is part of the message text
        # ("hello chatgpt likho" types into the current page).
        dest = site and re.search(
            re.escape(site) + r"\s*(?:te|e|a|তে|এ|kholo|khule|open|খুলে|খোলো|খুলো)(?:\s|$)", low)
        if dest and plan.site != site:
            plan.navigate(f"open {site}", _SITE_URLS[site], site=site)
        else:
            plan.flush_incognito()
        hint = _SITE_TYPE_HINT.get(plan.site or (site if dest else "") or "", "")
        # DOM core: type by element identity, verified value read-back.
        args = {"action": "dom_type", "text": text, "browser": "chrome"}
        if hint:
            args["selector"] = hint
        plan.add(f"type: {text[:40]}", "browser_control", args,
                 verify={"kind": "result_contains", "text": "Typed"})
        plan.last_typed = text
        if send:
            plan.add("send message", "browser_control",
                     {"action": "press", "key": "Enter",
                      "browser": "chrome"},
                     verify={"kind": "page_contains",
                             "text": text[:40]})
        return

    # Send-only clause ("send koro" after a previous type clause).
    if any(w in low for w in _SEND_WORDS) and len(g) < 40:
        plan.flush_incognito()
        verify = ({"kind": "page_contains", "text": plan.last_typed[:40]}
                  if plan.last_typed else None)
        plan.add("send message", "browser_control",
                 {"action": "press", "key": "Enter", "browser": "chrome"},
                 verify=verify)
        return

    # YouTube: search-only vs play vs open vs play-visible.
    if any(w in low for w in _YOUTUBE_WORDS):
        query = _clean_query(g)
        sort = ("popular" if "popular" in low or "জনপ্রিয়" in low else
                "latest" if "latest" in low or "সর্বশেষ" in low else None)
        if any(w in low for w in _PLAY_WORDS):
            if query:
                args = {"action": "search", "engine": "youtube",
                        "query": query, "browser": "chrome"}
                if plan.profile:
                    args["profile"] = plan.profile
                if plan.new_tab:
                    args["new_tab"] = True
                    plan.new_tab = False
                if plan.incognito:
                    args["incognito"] = True
                    plan.incognito = False
                plan.add("search YouTube", "browser_control", args,
                         verify={"kind": "url_contains",
                                 "text": "youtube.com"})
                plan.site = "youtube"
                plan.last_query = query
            else:
                plan.flush_incognito()
            cargs = {"action": "click_video", "index": 1,
                     "browser": "chrome"}
            if query:
                cargs["text"] = query
            if sort:
                cargs["sort"] = sort
            plan.add("play video", "browser_control", cargs,
                     verify={"kind": "url_contains", "text": "/watch"})
            return
        if any(w in low for w in _SEARCH_WORDS) and query:
            args = {"action": "search", "engine": "youtube",
                    "query": query, "browser": "chrome"}
            if plan.profile:
                args["profile"] = plan.profile
            if plan.incognito:
                args["incognito"] = True
                plan.incognito = False
            plan.add("search YouTube", "browser_control", args,
                     verify={"kind": "url_contains",
                             "text": "youtube.com"})
            plan.site = "youtube"
            plan.last_query = query
            return
        plan.navigate("open YouTube", _SITE_URLS["youtube"],
                      site="youtube")
        return

    # Play the visible/first video (already on a results/channel page).
    if any(w in low for w in _PLAY_WORDS) and (
            "video" in low or "ভিডিও" in low) and len(g) < 60:
        _q = _clean_query(g)
        if _q and _q.lower() not in ("video",):
            args = {"action": "search", "engine": "youtube",
                    "query": _q, "browser": "chrome"}
            if plan.profile:
                args["profile"] = plan.profile
            if plan.incognito:
                args["incognito"] = True
                plan.incognito = False
            plan.add("search YouTube", "browser_control", args,
                     verify={"kind": "url_contains",
                             "text": "youtube.com"})
            plan.site = "youtube"
            plan.last_query = _q
            _sort = ("popular" if "popular" in low else
                     "latest" if "latest" in low else None)
            cargs = {"action": "click_video", "index": 1,
                     "text": _q, "browser": "chrome"}
            if _sort:
                cargs["sort"] = _sort
            plan.add("play video", "browser_control", cargs,
                     verify={"kind": "url_contains", "text": "/watch"})
            return
        plan.flush_incognito()
        sort = ("popular" if "popular" in low else
                "latest" if "latest" in low else None)
        cargs = {"action": "click_video", "index": 1, "browser": "chrome"}
        if plan.last_query:
            cargs["text"] = plan.last_query
        if sort:
            cargs["sort"] = sort
        plan.add("play video", "browser_control", cargs,
                 verify={"kind": "url_contains", "text": "/watch"})
        return

    # Current facts / prices / news / weather -> web_search, never a tab.
    if any(w in low for w in _FACT_WORDS):
        plan.flush_incognito()
        mode = "news" if any(w in low for w in ("news", "খবর")) else "search"
        plan.add("search current facts", "web_search",
                 {"query": g, "mode": mode},
                 verify={"kind": "result_not_empty"})
        return

    # Known site: open / go / search-for-it all mean direct URL.
    site = _site_in(low)
    if site and (any(w in low for w in _OPEN_WORDS)
                 or any(w in low for w in _SEARCH_WORDS)
                 or re.search(re.escape(site) + r"\s*(?:te|e|a|তে|এ)\b", low)
                 or _clean_query(g).lower() in ("", site)):
        plan.navigate(f"open {site}", _SITE_URLS[site], site=site)
        # Tail clause in the same breath ("ChatGPT khule scroll koro")
        # must not be dropped (core rebuild audit).
        if any(w in low for w in _SCROLL_WORDS):
            direction = "up" if ("upore" in low or "উপরে" in low) else "down"
            plan.add(f"scroll {direction}", "browser_control",
                     {"action": "scroll", "direction": direction,
                      "browser": "chrome"})
        return

    # Explicit URL.
    m = re.search(r"https?://\S+|www\.\S+", g)
    if m:
        url = m.group(0)
        if not url.startswith("http"):
            url = "https://" + url
        plan.navigate("open URL", url)
        return

    # "MrBeast search kore chalao" (no YouTube named): search + PLAY means
    # YouTube search then click_video — never drop the play tail.
    if any(w in low for w in _SEARCH_WORDS) and \
            any(w in low for w in _PLAY_WORDS):
        query = _clean_query(g)
        if query:
            args = {"action": "search", "engine": "youtube",
                    "query": query, "browser": "chrome"}
            if plan.profile:
                args["profile"] = plan.profile
            if plan.incognito:
                args["incognito"] = True
                plan.incognito = False
            plan.add("search YouTube", "browser_control", args,
                     verify={"kind": "url_contains", "text": "youtube.com"})
            plan.site = "youtube"
            plan.last_query = query
            plan.add("play video", "browser_control",
                     {"action": "click_video", "index": 1,
                      "text": query, "browser": "chrome"},
                     verify={"kind": "url_contains", "text": "/watch"})
            return

    # Generic search: Google-in-browser only if Google named, else tool.
    if any(w in low for w in _SEARCH_WORDS):
        query = _clean_query(g)
        if not query:
            raise _NoPlan
        if "google" in low or "গুগল" in low:
            args = {"action": "search", "engine": "google",
                    "query": query, "browser": "chrome"}
            if plan.incognito:
                args["incognito"] = True
                plan.incognito = False
            plan.add("search Google", "browser_control", args,
                     verify={"kind": "url_contains", "text": "google."})
        else:
            plan.flush_incognito()
            plan.add("search", "web_search",
                     {"query": query, "mode": "search"},
                     verify={"kind": "result_not_empty"})
        return

    # Instant browser verbs.
    if any(w in low for w in _SKIP_AD_WORDS):
        plan.flush_incognito()
        plan.add("skip ad", "browser_control",
                 {"action": "skip_ad", "browser": "chrome"})
        return
    if any(w in low for w in _PAUSE_WORDS):
        plan.flush_incognito()
        plan.add("pause video", "browser_control",
                 {"action": "seek_video", "playback_action": "pause",
                  "browser": "chrome"})
        return
    if any(w in low for w in _RESUME_WORDS) and len(g) < 40:
        plan.flush_incognito()
        plan.add("resume video", "browser_control",
                 {"action": "seek_video", "playback_action": "resume",
                  "browser": "chrome"})
        return
    if any(w in low for w in _SCROLL_WORDS) and len(g) < 60:
        plan.flush_incognito()
        direction = "up" if ("upore" in low or "উপরে" in low
                             or "scroll up" in low) else "down"
        plan.add(f"scroll {direction}", "browser_control",
                 {"action": "scroll", "direction": direction,
                  "browser": "chrome"})
        return
    if re.search(r"\b(close|kete dao|bondho koro|বন্ধ করো|কেটে দাও)\b", low) \
            and ("tab" in low or "ট্যাব" in low):
        plan.flush_incognito()
        plan.add("close tab", "browser_control",
                 {"action": "close_tab", "browser": "chrome"})
        return
    if re.search(r"\b(new tab|notun tab|নতুন ট্যাব)\b", low):
        args = {"action": "new_tab", "browser": "chrome"}
        if plan.incognito:
            args["incognito"] = True
            plan.incognito = False
        plan.add("new tab", "browser_control", args)
        return
    if re.search(r"\b(back|pichone jao|পিছনে যাও)\b", low) and len(g) < 40:
        plan.flush_incognito()
        plan.add("go back", "browser_control",
                 {"action": "back", "browser": "chrome"})
        return
    if re.search(r"\b(reload|refresh)\b", low) and len(g) < 40:
        plan.flush_incognito()
        plan.add("reload page", "browser_control",
                 {"action": "reload", "browser": "chrome"})
        return
    m = re.search(r"(.+?)\s+(?:tab|ট্যাব)(?:e|te|a|এ|তে)?\s*"
                  r"(?:jao|open|kholo|switch|যাও|খোলো)", low)
    if m:
        plan.flush_incognito()
        plan.add("switch tab", "browser_control",
                 {"action": "switch_tab",
                  "title_contains": m.group(1).strip(),
                  "browser": "chrome"})
        return

    raise _NoPlan


_NEGATED_ACTION = re.compile(
    r"\b(kholo|khulo|khule|open|close|bondho|chalao|chalaw|play|"
    r"send|pathao|delete|scroll|click|type|likho|search|jao)\b"
    r"[^.,;]{0,24}?\b(na|nah)\b"
    r"|(খোলো|খুলো|খুলে|চালাও|বন্ধ\s*করো|পাঠাও|লিখো|যাও)\s*না"
    r"|\b(don't|do not|never)\s+(open|close|play|send|delete|click|"
    r"type|search|scroll)\b",
    re.IGNORECASE)


def _has_negated_action(goal: str) -> bool:
    """Audit P0-5: "facebook kholo na" OPENED Facebook. A negated
    action anywhere means the fast path must not run at all — the
    planner/model owns the whole sentence. Quoted message text is
    stripped first: typing "kholo na" into a chat is not a negation
    of the typing itself."""
    g = re.sub(r"[\"'“][^\"'”]{0,200}[\"'”]", " ", goal or "")
    return bool(_NEGATED_ACTION.search(g))


def _plan_covers_goal(goal: str, steps: list[dict]) -> bool:
    """Whole-or-none tail check: every known site named in the goal
    must appear in the plan, or the tail was silently dropped
    ("facebook kholo ar gmail kholo" opened only Facebook)."""
    low = (goal or "").lower()
    actions = [str(st.get("args", {}).get("action", ""))
               for st in steps]
    # A named click/scroll/close tail must be in the plan, not dropped
    # ("facebook khule amar profile e click koro" only opened Facebook).
    if re.search(r"\b(click|ক্লিক)\b", low) and not any(
            a in ("click", "dom_click", "smart_click", "click_video")
            for a in actions):
        return False
    if any(w in low for w in _SCROLL_WORDS) and "scroll" not in actions:
        return False
    # Quoted message text must be typed whole, not mangled into a
    # navigation ("'facebook kholo na' likho" typed only "na").
    for quoted in re.findall(r"[\"'“]([^\"'”]{2,200})[\"'”]", goal or ""):
        typed = " ".join(str(st.get("args", {}).get("text", ""))
                         for st in steps)
        if quoted.strip().lower() not in typed.lower():
            return False
    # Sites inside a typing instruction are message text, not targets.
    if any(w in low for w in _TYPE_WORDS):
        return True
    named = {name for name in _SITE_URLS
             if re.search(r"\b" + re.escape(name) + r"\b", low)}
    # youtube/yutub etc. collapse to one destination.
    dests = {_SITE_URLS[n] for n in named}
    if len(dests) <= 1:
        return True
    planned = " ".join(
        str(st.get("args", {}).get("url", "")) + " " +
        str(st.get("verb", "")) for st in steps).lower()
    return all(_domain(u) in planned for u in dests)


def fast_plan(goal: str, tool_names: set[str] | None = None) -> list[dict] | None:
    """Ready plan for an obvious (possibly compound) goal, else None.

    `tool_names`, when given, gates each route: a fast plan is only
    returned when its tools actually exist in this install. Every clause
    must parse — a half-understood goal goes to the LLM planner whole.
    """
    g = (goal or "").strip()
    if not g or len(g) > 400:
        return None
    if _has_negated_action(g):
        return None  # negated command: never fast-path the opposite
    try:  # Hardware questions and settings: read the machine, never the web
        from core.pc.intent import parse as _pc_parse
        _pc = _pc_parse(g)
        if _pc and (tool_names is None or _pc[0] in tool_names):
            return [{"id": 1, "verb": "check this computer" if _pc[0] == "pc_info"
                     else "control this computer", "tool": _pc[0], "args": _pc[1],
                     "deps": [], "timeout_s": None,
                     "verify": {"kind": "result_not_empty"} if _pc[0] == "pc_info"
                     else {"kind": "result_contains", "text": "Verified:"}}]
    except Exception as _pc_err:
        print(f"[FastIntent] pc intent note: {_pc_err}")
    try:  # 25-bag garble: Child AI/Jal.A/Advertisers -> trial ai
        from core.brain import repair_command, wants_two_profile_split
        g = repair_command(g)
        # Cross-profile tab transfer (2026-12-23): deterministic, brain
        # reflex runs it even if the Live model only talks.
        # Own-judgment round: file/code ops + drafting workflows,
        # deterministic brain-reflex (model mood cannot stall them).
        from core.advance_own import parse_advance_own
        _ao = parse_advance_own(g)
        if _ao and (tool_names is None
                    or _ao[0]["tool"] in tool_names):
            return _ao
        from core.tab_transfer import parse_tab_transfer
        _tt = parse_tab_transfer(g)
        if _tt:
            return [{"id": 1, "verb": "transfer tabs to profile",
                     "tool": "browser_control",
                     "args": {"action": "transfer_tabs",
                              "browser": "chrome",
                              "profile": _tt["dest"],
                              "source": _tt["source"],
                              "scope": _tt["scope"],
                              "close_source": _tt["close_source"],
                              "limit": _tt["limit"],
                              "limit_explicit": _tt["limit_explicit"]},
                     "deps": [], "timeout_s": None,
                     "verify": {"kind": "result_contains",
                                "text": "Verified"}}]
        from core.tab_transfer import parse_profile_switch
        _ps = parse_profile_switch(g)
        if _ps is not None:
            return [{"id": 1, "verb": "switch chrome profile",
                     "tool": "browser_control",
                     "args": {"action": "open_profile",
                              "browser": "chrome",
                              "profile": _ps["profile"]},
                     "deps": [], "timeout_s": None,
                     "verify": {"kind": "result_contains",
                                "text": "Verified"}}]
        if wants_two_profile_split(g):
            return [{"id": 1, "verb": "arrange two profiles 50/50",
                     "tool": "browser_control",
                     "args": {"action": "arrange_profiles",
                              "browser": "chrome",
                              "profile": "trial ai,ns nasim"},
                     "deps": [], "timeout_s": None,
                     "verify": {"kind": "result_contains",
                                "text": "Verified"}}]
    except Exception:
        pass
    # Negated gated actions ("send koro na", "publish koro na") belong to
    # the planner/orchestrator — a fast plan must never press Enter here.
    if re.search(r"\b(send|pathao|publish|post|delete|payment)\b"
                 r"[^.]{0,24}\bna\b|পাঠাও\s*না|সেন্ড\s*করো\s*না",
                 g.lower()):
        return None
    # Conditional goals belong to the LLM planner.
    if re.search(r"\b(if|jodi|যদি)\b", g.lower()):
        return None

    def have(tool: str) -> bool:
        return tool_names is None or tool in tool_names

    plan = _Plan(have)
    # Compound "youtube khule left half koro": open THEN exact resize,
    # whole goal, no dropped tail.
    try:
        from core.window_layout import parse_window_command as _pwc2
        _wspec = _pwc2(g)
    except Exception:
        _wspec = None
    if _wspec and _wspec.get("kind") != "split":
        _site = _site_in(g.lower())
        if _site and any(w in g.lower() for w in _OPEN_WORDS) \
                and "tarpor" not in g.lower() and "তারপর" not in g:
            try:
                plan.navigate(f"open {_site}", _SITE_URLS[_site],
                              site=_site)
                plan.add("resize window exact", "browser_control",
                         _window_args(_wspec, g),
                         verify={"kind": "result_contains",
                                 "text": "Verified"})
                return plan.steps
            except _NoPlan:
                return None
    # "X kholo ar Y kholo": a conjunction between two site commands is
    # a clause boundary, not filler to drop with the tail.
    g = re.sub(r"\b(kholo|khulo|open|chalao|close|bondho koro)\s+"
               r"(?:ar|ebong|and|আর|এবং)\s+",
               r"\1 tarpor ", g, flags=re.IGNORECASE)
    try:
        for clause in _CLAUSE_SPLIT.split(g):
            if clause and clause.strip():
                _parse_clause(plan, clause)
        plan.flush_incognito()
    except _NoPlan:
        return None
    if plan.steps and not _plan_covers_goal(g, plan.steps):
        return None  # tail would be dropped: planner owns it whole
    return plan.steps or None
