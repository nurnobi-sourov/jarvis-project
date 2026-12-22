"""Deterministic fast-path brain for the commands the user gives every day.

WHY: the planner round-trip (Gemini SMART, up to ~20s on a bad ladder day)
was paid even for "Nvidia share price koto", "incognito kholo" or
"YouTube e MrBeast search koro" — goals whose correct tool is obvious.
Skydive-fast starts with not thinking when thinking adds nothing: match
the obvious patterns locally in microseconds, hand the worker a ready
1-step plan, and reserve the LLM planner for genuinely open goals.

Patterns cover Bengali script, Banglish (romanised Bengali) and English,
because the user mixes all three in one sentence. Matching is
conservative: anything ambiguous returns None and the LLM planner runs
exactly as before. A fast path must never be *wrong* — only absent.
"""
from __future__ import annotations

import re

# Words that mark a question about current facts -> web_search, never a
# browser tab (Google-in-incognito CAPTCHA wall, 17bag/18-bag).
_FACT_WORDS = (
    "price", "share", "stock", "koto", "কত", "দাম", "প্রাইস", "শেয়ার",
    "news", "খবর", "weather", "আবহাওয়া", "temperature", "dollar rate",
    "ডলার", "exchange rate", "bitcoin", "crypto",
)
_INCOGNITO_WORDS = ("incognito", "ইনকগনিটো", "private window",
                    "private tab", "প্রাইভেট")
_YOUTUBE_WORDS = ("youtube", "ইউটিউব", "ইউটিউবে")
_PLAY_WORDS = ("play", "প্লে", "চালাও", "chalao", "chalaw", "দেখাও",
               "dekhao", "শোনাও", "shonao")
_SEARCH_WORDS = ("search", "সার্চ", "খুঁজ", "khuj", "খোঁজ")
_OPEN_WORDS = ("open", "খোল", "খুল", "kholo", "khulo", "khul", "যাও",
               "jao", "নিয়ে যাও", "niye jao", "চালু", "chalu")
_PAUSE_WORDS = ("pause", "পজ", "থামাও", "thamao", "বন্ধ করো ভিডিও")
_SCROLL_WORDS = ("scroll", "স্ক্রল", "নিচে যাও", "niche jao")
_SKIP_AD_WORDS = ("skip ad", "অ্যাড স্কিপ", "ad skip", "স্কিপ করো অ্যাড")

_SITE_URLS = {
    "facebook": "https://www.facebook.com", "ফেসবুক": "https://www.facebook.com",
    "gmail": "https://mail.google.com", "জিমেইল": "https://mail.google.com",
    "google": "https://www.google.com", "গুগল": "https://www.google.com",
    "chatgpt": "https://chatgpt.com",
    "github": "https://github.com", "গিটহাব": "https://github.com",
    "instagram": "https://www.instagram.com", "ইনস্টাগ্রাম": "https://www.instagram.com",
    "whatsapp": "https://web.whatsapp.com", "হোয়াটসঅ্যাপ": "https://web.whatsapp.com",
    "youtube": "https://www.youtube.com", "ইউটিউব": "https://www.youtube.com",
    "drive": "https://drive.google.com", "ড্রাইভ": "https://drive.google.com",
    "notion": "https://www.notion.so",
    "canva": "https://www.canva.com",
}

# Filler stripped from extracted queries (Banglish + Bengali + English).
_FILLER = re.compile(
    r"\b(jarvis|please|plz|koro|kor|koren|dao|de|daw|koto|ki|ke|e|te|"
    r"ta|ti|ekta|ekhon|ajke|ajker|current|today|now|search|khujo|khuj|"
    r"dekho|dekhao|bolo|bol|janaw|janao|open|kholo|khulo|play|chalao|"
    r"youtube|video|videos)\b|"
    r"(জারভিস|প্লিজ|করো|কর|দাও|কত|কি|কে|তে|টা|একটা|এখন|আজকে|আজকের|"
    r"সার্চ|খুঁজো|খুঁজ|দেখো|দেখাও|বলো|জানাও|খোলো|খুলো|প্লে|চালাও|"
    r"ইউটিউব|ইউটিউবে|ভিডিও|এর|র|লিখে|দিয়ে)",
    re.IGNORECASE,
)


def _clean_query(goal: str) -> str:
    q = _FILLER.sub(" ", goal or "")
    q = re.sub(r"[?!।,;:]+", " ", q)
    return re.sub(r"\s+", " ", q).strip(" -")


def _step(verb: str, tool: str, args: dict, verify: dict | None = None) -> dict:
    return {"id": 1, "verb": verb, "tool": tool, "args": args,
            "deps": [], "verify": verify, "timeout_s": None}


def fast_plan(goal: str, tool_names: set[str] | None = None) -> list[dict] | None:
    """Ready 1-step plan for an obvious goal, else None (LLM planner).

    `tool_names`, when given, gates each route: a fast plan is only
    returned when its tool actually exists in this install.
    """
    g = (goal or "").strip()
    if not g or len(g) > 220:
        return None
    low = g.lower()

    def have(tool: str) -> bool:
        return tool_names is None or tool in tool_names

    # Multi-step / conditional goals belong to the LLM planner.
    if any(w in low for w in (" then ", "তারপর", "tarpor", " and then ",
                              "এরপর", "erpor", " if ", "যদি", "jodi")):
        return None

    # 1) Incognito — explicit private mode only.
    if any(w in low for w in _INCOGNITO_WORDS) and have("browser_control"):
        return [_step("open incognito window", "browser_control",
                      {"action": "new_tab", "incognito": True,
                       "browser": "chrome"})]

    # 2) Current facts / prices / news / weather -> web_search tool.
    #    (Never a Google tab; the stock fast path inside web_search
    #    answers share prices in ~1s.)
    if any(w in low for w in _FACT_WORDS) and have("web_search"):
        mode = "news" if any(w in low for w in ("news", "খবর")) else "search"
        return [_step("search current facts", "web_search",
                      {"query": g, "mode": mode},
                      verify={"kind": "result_not_empty"})]

    # 3) YouTube: search-only vs play are different intents (prompt rule).
    if any(w in low for w in _YOUTUBE_WORDS) and have("browser_control"):
        query = _clean_query(g)
        if any(w in low for w in _PLAY_WORDS) and query:
            # Visible in the user's real browser: search, then click the
            # matching result. Two steps, no LLM round-trip between them.
            return [
                _step("search YouTube", "browser_control",
                      {"action": "search", "engine": "youtube",
                       "query": query, "browser": "chrome"}),
                {"id": 2, "verb": "play video", "tool": "browser_control",
                 "args": {"action": "click_video", "text": query,
                          "browser": "chrome"},
                 "deps": [1], "verify": None, "timeout_s": None},
            ]
        if any(w in low for w in _SEARCH_WORDS) and query:
            return [_step("search YouTube", "browser_control",
                          {"action": "search", "engine": "youtube",
                           "query": query, "browser": "chrome"})]
        if any(w in low for w in _OPEN_WORDS) or not query:
            return [_step("open YouTube", "browser_control",
                          {"action": "go_to", "url": _SITE_URLS["youtube"],
                           "browser": "chrome"})]
        return None

    # 4) Skip ad / pause / scroll — instant browser verbs.
    if have("browser_control"):
        if any(w in low for w in _SKIP_AD_WORDS):
            return [_step("skip ad", "browser_control",
                          {"action": "skip_ad", "browser": "chrome"})]
        if any(w in low for w in _PAUSE_WORDS):
            return [_step("pause video", "browser_control",
                          {"action": "seek_video",
                           "playback_action": "pause", "browser": "chrome"})]
        if any(w in low for w in _SCROLL_WORDS) and len(g) < 60:
            return [_step("scroll down", "browser_control",
                          {"action": "scroll", "direction": "down",
                           "browser": "chrome"})]

    # 5) Open a known site by name.
    if have("browser_control") and any(w in low for w in _OPEN_WORDS):
        for name, url in _SITE_URLS.items():
            if name in low:
                return [_step(f"open {name}", "browser_control",
                              {"action": "go_to", "url": url,
                               "browser": "chrome"})]

    # 6) Explicit URL.
    m = re.search(r"https?://\S+|www\.\S+", g)
    if m and have("browser_control"):
        url = m.group(0)
        if not url.startswith("http"):
            url = "https://" + url
        return [_step("open URL", "browser_control",
                      {"action": "go_to", "url": url, "browser": "chrome"})]

    return None
