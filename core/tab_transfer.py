"""Cross-profile tab transfer (2026-12-23 user request).

User opened many tabs in the WRONG Chrome profile and wants the same
arrangement in another profile/account: "ei profile-er sob tab trial ai
profile-e niye jao", "sob tab onno profile e shift koro sajiye". The
tabs were already closed, so recently-closed recovery matters too.

Pure decision logic here (parse / plan / verify / gates); the macOS
executor lives in actions/_mac_chrome.transfer_tabs. Rules that must
never regress:
- Order is preserved exactly (pinned first when pinned state is known).
- Destination is READ BACK and verified before any "done" claim.
- Source tabs are NEVER closed before destination verification, and
  only closed at all when the user explicitly said so (default: keep
  source, report that it was kept). Closing is destructive; copying
  is not.
- Internal pages (chrome://, about:, extensions) cannot be recreated
  in another profile — skipped and reported, never silently dropped.
- Negation ("shift koro na") is not a transfer command.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

_TAB_WORD = re.compile(r"\b(tab|tabs|ট্যাব|ট্যাবগুলো|ট্যাবগুলা)\b", re.I)
_TRANSFER_VERB = re.compile(
    r"(niye\s*jao|niye\s*jan|নিয়ে\s*যাও|shift|শিফট|move|transfer|"
    r"soriye|soraw|sorao|সরিয়ে|সরাও|pathiye\s*dao|পাঠিয়ে\s*দাও|"
    r"copy\s*kore|কপি\s*করে|rekhe\s*dao|রেখে\s*দাও|bosao|বসাও|"
    r"sajiye|sajaw|সাজিয়ে|সাজাও|khule\s*dao|খুলে\s*দাও)", re.I)
_PROFILE_WORD = re.compile(r"(profile|প্রোফাইল|account|অ্যাকাউন্ট)", re.I)
_RECENT = re.compile(
    r"(recently\s*closed|bondho\s*(kore\s*)?(felchi|felechi|korechi|"
    r"hoye\s*geche|tab)|বন্ধ\s*(করে\s*)?(ফেলছি|ফেলেছি|করেছি)|"
    r"ferot\s*ano|ফেরত\s*আনো|restore|reopen|abar\s*kholo|"
    r"আবার\s*খোলো|hariye|হারিয়ে)", re.I)
_NEGATED = re.compile(
    r"((shift|move|transfer|soriye|soraw|niye|নিয়ে|সরিয়ে|শিফট)"
    r"[^.]{0,20}\bna\b|(সরিও|নিও|শিফট\s*করো)\s*না|"
    r"do\s*not\s*(move|shift|transfer)|don'?t\s*(move|shift|transfer))",
    re.I)
_CLOSE_SOURCE = re.compile(
    r"((ager|source|ei\s*profile|purono|আগের|এই\s*প্রোফাইল)[^.]{0,30}"
    r"(bondho|close|বন্ধ)|bondho\s*kore\s*(dio|dao|felo|felba)\b|"
    r"বন্ধ\s*করে\s*(দিও|দাও|ফেল)|close\s*(the\s*)?(source|old|ager))",
    re.I)
_KEEP_SOURCE = re.compile(
    r"(bondho\s*koro\s*na|বন্ধ\s*করো\s*না|rekhe\s*dao|রেখে\s*দাও|"
    r"keep\s*(the\s*)?(source|old)|muche\s*felo\s*na|মুছে\s*ফেলো\s*না)",
    re.I)
_ONNO = re.compile(r"\b(onno|anya|other|another|notun|new|অন্য|নতুন)\b", re.I)
_EI = re.compile(r"\b(ei|this|current|ekhonkar|এই|বর্তমান)\b", re.I)

# "<name> profile-e/te" destination or "<name> profile theke" source.
_DEST_RE = re.compile(
    r"([a-z0-9][a-z0-9 ._-]{0,28}?)\s+(?:profile|প্রোফাইল|account|"
    r"অ্যাকাউন্ট)\s*(?:e|te|a|এ|তে|য়)\b", re.I)
_SRC_RE = re.compile(
    r"([a-z0-9][a-z0-9 ._-]{0,28}?)\s+(?:profile|প্রোফাইল|account|"
    r"অ্যাকাউন্ট)\s*(?:theke|থেকে|from)\b", re.I)
# "profile trial ai te" prefix form.
_DEST_PREFIX_RE = re.compile(
    r"(?:profile|প্রোফাইল)\s+([a-z0-9][a-z0-9 ._-]{0,28}?)\s+"
    r"(?:e|te|a|এ|তে)\b", re.I)
_STOP_NAMES = {"ei", "onno", "anya", "other", "another", "notun", "new",
               "sob", "shob", "all", "the", "a", "amar", "আমার", "এই",
               "অন্য", "নতুন", "current", "ekhonkar", "tab", "tabs"}


def _clean_name(name: str) -> str:
    n = re.sub(r"\s+", " ", (name or "").strip(" ._-")).strip()
    # Drop leading command filler the regex may have swallowed.
    words = n.split()
    while words and words[0].lower() in (
            "sob", "shob", "all", "tab", "tabs", "gula", "gulo",
            "গুলো", "গুলা", "amar", "আমার", "jarvis", "please", "ektu",
            "একটু", "the", "ei", "onno", "change", "switch", "koro",
            "kor", "kholo", "profile", "প্রোফাইল"):
        words = words[1:]
    n = " ".join(words)
    if n.lower() in _STOP_NAMES or len(n) < 2:
        return ""
    try:
        from core.brain import canonical_profile
        n = canonical_profile(n)
    except Exception:
        pass
    return n


_NAME_BREAK = {"tab", "tabs", "ট্যাব", "gula", "gulo", "গুলো", "গুলা",
               "sob", "shob", "সব", "shesh", "শেষ", "theke", "থেকে",
               "profile", "প্রোফাইল", "e", "te", "ta", "টা", "kore",
               "করে", "felchi", "bondho", "বন্ধ", "ano", "আনো", "dao",
               "দাও", "khule", "খুলে", "shift", "শিফট", "onno", "অন্য",
               "ei", "এই", "gula", "ferot", "ফেরত", "niye", "নিয়ে",
               "jao", "যাও", "sajiye", "সাজিয়ে", "move", "transfer",
               "koro", "kor", "kholo", "খোলো", "switch", "change", "dao"}


def _names_before(low: str, suffix: str) -> list[str]:
    """Profile names immediately before 'profile <suffix>' — at most
    3 words, stopping at command words, so 'shesh 10 ta tab trial ai
    profile e' yields 'trial ai', not the whole sentence."""
    out = []
    pat = re.compile(r"(?:profile|প্রোফাইল|account|অ্যাকাউন্ট)"
                     r"\s*[-]?\s*(?:" + suffix + r")\b", re.I)
    for m in pat.finditer(low):
        words = re.findall(r"[a-z0-9\u0980-\u09ff._-]+", low[:m.start()])
        cand: list[str] = []
        for w in reversed(words[-3:]):
            if w in _NAME_BREAK or w.isdigit():
                break
            cand.insert(0, w)
        out.append(" ".join(cand))
    return out


def parse_tab_transfer(text: str) -> dict | None:
    """Parse a cross-profile tab-transfer command, else None.

    Returns {source, dest, scope, close_source, limit} where source /
    dest may be "" meaning current profile / the other profile (the
    executor resolves those against real profiles, never guesses a
    name). scope: all | single | recently_closed.
    """
    raw = (text or "").strip()
    if not raw or len(raw) > 400:
        return None
    try:
        from core.brain import repair_command
        t = repair_command(raw)
    except Exception:
        t = raw
    low = t.lower()
    if _NEGATED.search(low):
        return None
    if not _TAB_WORD.search(low):
        return None
    if not _PROFILE_WORD.search(low):
        return None
    recent = bool(_RECENT.search(low))
    if not _TRANSFER_VERB.search(low) and not recent:
        return None
    # Plain "tab bondho koro" / "profile kholo" are not transfers.
    if re.search(r"\btab\s*bondho\s*koro\b|ট্যাব\s*বন্ধ\s*করো", low) \
            and not recent and not _ONNO.search(low):
        return None

    source = ""
    srcs = [s for s in (_clean_name(x) for x in
                        _names_before(low, r"theke|থেকে|from")) if s]
    if srcs:
        source = srcs[0]
    dest = ""
    # Destination = LAST "<name> profile-e" that is not the source part.
    dests = [d for d in (_clean_name(x) for x in
                         _names_before(low, r"e|te|a|এ|তে|য়")) if d]
    if dests:
        dest = dests[-1]
    if not dest:
        m2 = _DEST_PREFIX_RE.search(low)
        if m2:
            dest = _clean_name(m2.group(1))
    if dest and source and dest.lower() == source.lower():
        return None  # same profile named both sides: not a transfer

    scope = "recently_closed" if recent else "all"
    if re.search(r"\b(ei|this)\s+(tab|ট্যাব)\b|\b(single|ekta|একটা)\s+"
                 r"(tab|ট্যাব)\b", low) and not re.search(
                     r"\b(sob|shob|all|সব)\b", low):
        scope = "single"
    limit = 20
    m3 = re.search(r"(?:shesh|last|শেষ)\s*(\d{1,3})\s*(?:ta|টা)?\s*"
                   r"(?:tab|ট্যাব)", low) or re.search(
                       r"(\d{1,3})\s*(?:ta|টা)\s*(?:tab|ট্যাব)", low)
    if m3:
        limit = max(1, min(100, int(m3.group(1))))
    close_source = bool(_CLOSE_SOURCE.search(low)) \
        and not _KEEP_SOURCE.search(low)
    return {"source": source, "dest": dest, "scope": scope,
            "close_source": close_source, "limit": limit,
            "limit_explicit": bool(m3),
            "other_profile": bool(_ONNO.search(low))}


# ── Planning ─────────────────────────────────────────────────────────────
_SKIP_SCHEMES = {"chrome", "chrome-extension", "about", "devtools",
                 "view-source", "javascript", "data", "blob", "edge",
                 "brave", "vivaldi", "opera", ""}


def transferable(url: str) -> tuple[bool, str]:
    u = (url or "").strip()
    if not u:
        return False, "empty"
    scheme = urlparse(u).scheme.lower()
    if scheme in ("http", "https", "file", "ftp"):
        return True, ""
    return False, f"internal:{scheme or 'none'}"


def plan_transfer(tabs: list[dict]) -> dict:
    """Ordered transfer plan. Pinned tabs first (stable), then the rest
    in exact original order, duplicates kept (arrangement is the
    point). Internal pages listed as skipped with reasons."""
    ordered = sorted(enumerate(tabs or []),
                     key=lambda p: (0 if p[1].get("pinned") else 1, p[0]))
    open_urls, skipped = [], []
    for _i, tab in ordered:
        url = str(tab.get("url") or "").strip()
        ok, why = transferable(url)
        if ok:
            open_urls.append(url)
        else:
            skipped.append({"url": url, "title": tab.get("title", ""),
                            "reason": why})
    return {"urls": open_urls, "skipped": skipped,
            "count": len(open_urls)}


def normalize_url(url: str) -> str:
    u = (url or "").strip()
    p = urlparse(u)
    if not p.scheme:
        return u.rstrip("/").lower()
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = p.path.rstrip("/") or "/"
    q = f"?{p.query}" if p.query else ""
    return f"{p.scheme.lower()}://{host}{path}{q}"


def _url_match(expected: str, actual: str) -> bool:
    """Exact normalized match, or redirect-tolerant: same host and the
    actual path starts with the expected path (login redirects etc.
    still prove the tab opened; a different host never matches)."""
    e, a = normalize_url(expected), normalize_url(actual)
    if e == a:
        return True
    pe, pa = urlparse(e), urlparse(a)
    if not pe.hostname or pe.hostname != pa.hostname:
        return False
    return pa.path.startswith(pe.path) or pe.path == "/"


def verify_transfer(expected: list[str], actual: list[str]) -> dict:
    """Destination read-back check: every expected URL present, in
    order (subsequence of the destination window's tabs)."""
    exp = list(expected or [])
    act = list(actual or [])
    pos, matched, missing = 0, 0, []
    for url in exp:
        found = None
        for j in range(pos, len(act)):
            if _url_match(url, act[j]):
                found = j
                break
        if found is None:
            missing.append(url)
        else:
            matched += 1
            pos = found + 1
    return {"ok": not missing and matched == len(exp),
            "matched": matched, "expected": len(exp),
            "missing": missing}


def decide_close_source(verified: bool, explicit_close: bool,
                        explicit_keep: bool = False) -> bool:
    """Source closes ONLY after destination verification AND explicit
    user instruction. Default (copy) keeps the source untouched."""
    return bool(verified and explicit_close and not explicit_keep)


# ── Recently-closed recovery (pure parts) ────────────────────────────────
def recently_closed_from_history(rows: list[tuple], limit: int = 20,
                                 exclude: set[str] | None = None
                                 ) -> list[dict]:
    """History rows (url, title, last_visit_time) -> recovery list.

    Honest semantics: Chrome History records visits, not the closed
    window's exact arrangement. Take the most recent distinct
    transferable URLs, return oldest->newest so the last-used tab
    lands rightmost, like it was."""
    exclude_n = {normalize_url(u) for u in (exclude or set())}
    seen: dict[str, dict] = {}
    for url, title, ts in rows or []:
        ok, _ = transferable(str(url or ""))
        if not ok:
            continue
        key = normalize_url(str(url))
        if key in exclude_n:
            continue
        prev = seen.get(key)
        if prev is None or (ts or 0) > prev["ts"]:
            seen[key] = {"url": str(url), "title": str(title or ""),
                         "ts": ts or 0}
    newest = sorted(seen.values(), key=lambda r: r["ts"],
                    reverse=True)[:max(1, limit)]
    return [{"url": r["url"], "title": r["title"]}
            for r in reversed(newest)]


_URL_RE = re.compile(rb"https?://[^\x00-\x20\"'<>\\]{4,300}")


def extract_urls_from_session_bytes(data: bytes,
                                    limit: int = 100) -> list[str]:
    """Best-effort URL recovery from Chrome Sessions/Session_* (SNSS)
    bytes. The format is undocumented; URLs appear as UTF-8 and
    UTF-16LE strings. Order = file order, deduped. Caller must label
    this as recovered candidates, not a guaranteed arrangement."""
    if not data:
        return []
    found: list[tuple[int, str]] = []
    for m in _URL_RE.finditer(data):
        try:
            found.append((m.start(), m.group().decode("utf-8", "ignore")))
        except Exception:
            continue
    # UTF-16LE strings: h\x00t\x00t\x00p... decode each run properly
    # (stripping NULs globally merges adjacent UTF-8 URLs into garbage).
    for m in re.finditer(rb"(?:[\x20-\x7e]\x00){8,300}", data):
        try:
            text = m.group().decode("utf-16le", "ignore")
        except Exception:
            continue
        for um in re.finditer(r"https?://[^\s\"'<>\\]{4,300}", text):
            found.append((m.start(), um.group()))
    out, seen = [], set()
    for _pos, url in sorted(found):
        url = url.rstrip(").,;]")
        ok, _ = transferable(url)
        key = normalize_url(url)
        if ok and key not in seen:
            seen.add(key)
            out.append(url)
            if len(out) >= limit:
                break
    return out


# ── Profile switch (any profile -> any profile, easily) ─────────────────
_SWITCH_VERB = re.compile(
    r"(switch|change|jao|jan|যাও|kholo|খোলো|open|naw|নাও|bodlao|"
    r"বদলাও|bodle|বদলে|e\s*chole\s*jao)", re.I)


def parse_profile_switch(text: str) -> dict | None:
    """'trial ai profile e jao' / 'onno profile e switch koro' ->
    {profile} ('' = the other profile). Tab-transfer and two-profile
    split commands are NOT switches."""
    raw = (text or "").strip()
    if not raw or len(raw) > 200:
        return None
    try:
        from core.brain import repair_command, wants_two_profile_split
        t = repair_command(raw)
        if wants_two_profile_split(t) or parse_tab_transfer(t):
            return None
    except Exception:
        t = raw
    low = t.lower()
    if not _PROFILE_WORD.search(low) or not _SWITCH_VERB.search(low):
        return None
    # "trial ai profile e youtube kholo" = open site IN profile,
    # not a bare switch (25-bag regression guard).
    if re.search(r"\b(likhe|likho|লিখে|type|send|pathao|পাঠাও|search|"
                 r"chalao|video)\b", low):
        return None
    if re.search(r"\b(new tab|notun tab|নতুন ট্যাব|tab)\b", low):
        return None  # 26-bag: tab request in profile, not bare switch
    if re.search(r"\b(youtube|facebook|chatgpt|gmail|google|instagram|"
                 r"whatsapp|video|site|page|github|notion|gemini|youtube|yutub)\b", low):
        return None
    if re.search(r"(switch|change|jao|kholo|বদলাও|যাও|খোলো)[^.]{0,15}"
                 r"\bna\b|না$", low):
        return None
    names = [n for n in (_clean_name(x) for x in
                         _names_before(low, r"e|te|a|এ|তে|য়|kholo|খোলো|"
                                       r"switch|change|jao|যাও")) if n]
    if names:
        return {"profile": names[-1]}
    m = re.search(r"(?:profile|প্রোফাইল)\s+([a-z0-9][a-z0-9 ._-]{0,28}?)"
                  r"(?:\s+(?:e|te|switch|change|kholo|jao)\b|$)", low)
    if m and _clean_name(m.group(1)):
        return {"profile": _clean_name(m.group(1))}
    m = re.search(r"(?:switch|change|bodlao|বদলাও)\s+(?:koro\s+)?"
                  r"([a-z0-9][a-z0-9 ._-]{0,28})$", low)
    if m and _clean_name(m.group(1)) in ("koro", "kor", "dao"):
        m = None
    if m and _clean_name(m.group(1)):
        return {"profile": _clean_name(m.group(1))}
    if _ONNO.search(low):
        return {"profile": ""}
    return None
