#web_search.py
import json
import sys
import threading
import time
from pathlib import Path

# ── Gemini grounding quota circuit breaker ────────────────────────────────────
# The google_search grounding tool has its own small quota, separate from plain
# generation.  Once it is spent every call returns 429 — so retrying it at the
# top of every search only adds a dead round-trip before the DDG fallback runs.
# After a quota error, skip Gemini entirely for a cooldown period.
_QUOTA_COOLDOWN_SEC  = 900          # 15 minutes
_quota_blocked_until = 0.0
_quota_lock          = threading.Lock()


def _gemini_available() -> bool:
    with _quota_lock:
        return time.monotonic() >= _quota_blocked_until


def _note_gemini_error(exc: Exception) -> None:
    """Trip the breaker when the error is a quota / rate-limit rejection."""
    global _quota_blocked_until
    msg = str(exc)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        with _quota_lock:
            already = time.monotonic() < _quota_blocked_until
            _quota_blocked_until = time.monotonic() + _QUOTA_COOLDOWN_SEC
        if not already:
            print(
                "[WebSearch] Gemini grounding quota exhausted — skipping it for "
                f"{_QUOTA_COOLDOWN_SEC // 60} min and serving results from DDG."
            )


class _QuotaCooldown(RuntimeError):
    """Raised instead of calling Gemini while the quota breaker is open."""


def _log_gemini_failure(context: str, exc: Exception) -> None:
    """Log a Gemini failure — silently when it is just the expected cooldown."""
    if isinstance(exc, _QuotaCooldown):
        return          # announced once when the breaker tripped; not a warning
    print(f"[WebSearch] \u26a0\ufe0f {context} failed ({exc}) — using DDG instead")


def _run_bounded(fn, timeout: float, label: str = "task"):
    """Run fn() in a daemon thread; return its result, or None if it overruns."""
    box = [None]

    def _run():
        try:
            box[0] = fn()
        except Exception as e:
            _log_gemini_failure(label, e)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        print(f"[WebSearch] {label} exceeded {timeout:.0f}s — moving on")
    return box[0]

def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = _get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _gemini_search(query: str) -> str:
    if not _gemini_available():
        raise _QuotaCooldown("Gemini grounding is in quota cooldown")

    from core import gemini

    # Grounded search reads a live page, so it gets a longer deadline than the
    # default — but it still HAS one, and it still walks the fallback ladder.
    try:
        response = gemini.call(query, tier=gemini.SEARCH,
                               config={"tools": [{"google_search": {}}]},
                               timeout_ms=15_000)
        if response is None:
            raise RuntimeError("every Gemini model on the ladder failed")
    except Exception as e:
        _note_gemini_error(e)
        raise

    text = ""
    for part in response.candidates[0].content.parts:
        if hasattr(part, "text") and part.text:
            text += part.text

    text = text.strip()
    if not text:
        raise ValueError("Gemini returned an empty response.")
    return text


def _get_ddgs():
    """
    Returns the DDGS class.  The package was renamed duckduckgo-search -> ddgs;
    the legacy package's endpoints are now rejected by DuckDuckGo (news() gets a
    403 Ratelimit, text() silently returns zero results), so warn loudly if we
    end up on it instead of failing in silence.
    """
    try:
        from ddgs import DDGS
        return DDGS
    except ImportError:
        from duckduckgo_search import DDGS
        print(
            "[WebSearch] ⚠️ Using the deprecated 'duckduckgo-search' package — "
            "DuckDuckGo blocks its endpoints, so every search will come back "
            "empty.  Fix with:  pip install -U ddgs"
        )
        return DDGS


def _ddg_search(query: str, max_results: int = 6) -> list[dict]:
    DDGS = _get_ddgs()
    results = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append({
                    "title":   r.get("title",  ""),
                    "snippet": r.get("body",   ""),
                    "url":     r.get("href",   ""),
                })
    except Exception as e:
        print(f"[WebSearch] ⚠️ DDG text() failed: {e}")
    return results


def _ddg_news(query: str, max_results: int = 8) -> list[dict]:
    """DDG news search — returns actual articles, not website homepages."""
    DDGS = _get_ddgs()
    results = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.news(query, max_results=max_results):
                results.append({
                    "title":   r.get("title",  ""),
                    "snippet": r.get("body",   ""),
                    "url":     r.get("url",    ""),
                    "source":  r.get("source", ""),
                })
    except Exception as e:
        print(f"[WebSearch] ⚠️ DDG news() failed ({e}) — falling back to text search")
    # Also covers the legacy-package case, where news() returns an empty list
    # instead of raising.
    if not results:
        results = _ddg_search(query, max_results=max_results)
    return results


def _clean_url(url: str) -> str:
    """Keep only scheme+host+short path. Search backends return redirect
    URLs with 100+ char tokens; feeding those to the Live model filled its
    context with gibberish and buried the actual answer (18-bag panel)."""
    url = (url or "").strip()
    if len(url) <= 90:
        return url
    from urllib.parse import urlparse
    try:
        u = urlparse(url)
        return f"{u.scheme}://{u.netloc}{u.path[:40]}"
    except Exception:
        return url[:90]


def _format_ddg(query: str, results: list[dict]) -> str:
    if not results:
        return f"No results found for: {query}"

    lines = [f"Search results for: {query}\n"]
    for i, r in enumerate(results, 1):
        if r.get("title"):   lines.append(f"{i}. {r['title'][:160]}")
        if r.get("snippet"): lines.append(f"   {r['snippet'][:320]}")
        if r.get("url"):     lines.append(f"   Source: {_clean_url(r['url'])}")
        lines.append("")
    return "\n".join(lines).strip()[:3000]


def _format_news(query: str, results: list[dict]) -> str:
    if not results:
        return f"No news found for: {query}"

    lines = [f"Latest news: {query}\n"]
    for i, r in enumerate(results, 1):
        title = r.get("title", "")
        if not title:
            continue
        src = f"  [{r['source']}]" if r.get("source") else ""
        lines.append(f"{i}. {title}{src}")
        if r.get("snippet"):
            lines.append(f"   {r['snippet'][:140]}")
        if r.get("url"):
            lines.append(f"   {r['url']}")
        lines.append("")
    return "\n".join(lines).strip()


# ── Briefing helper ────────────────────────────────────────────────────────────

def _gemini_headlines(n: int = 5) -> tuple[list[str], str]:
    """
    Fetches current headlines via Gemini grounded search.
    Optimised for speed: minimal prompt + strict token cap.
    Returns (headline_list, raw_text_for_display).
    """
    import re
    from core import gemini

    response = gemini.call(
        f"Current world news: {n} headlines. Numbered list, titles only.",
        tier=gemini.SEARCH,
        config={"tools": [{"google_search": {}}]},
        timeout_ms=30_000,
    )
    if response is None:
        return [], ""

    raw = ""
    for part in response.candidates[0].content.parts:
        if hasattr(part, "text") and part.text:
            raw += part.text

    headlines = []
    for line in raw.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        # Only accept lines that begin with a number — skips preamble/closing sentences
        if not re.match(r'^[\d]+[.\)\-]', line):
            continue
        clean = re.sub(r'^[\d]+[.\)\-]\s*', '', line)
        clean = re.sub(r'^\*+\s*',          '', clean).strip()
        if clean and len(clean) > 10:
            headlines.append(clean)

    return headlines[:n], raw.strip()


# ── Modes ──────────────────────────────────────────────────────────────────────

_STOCK_TICKERS = {
    "nvidia": "NVDA", "apple": "AAPL", "microsoft": "MSFT", "tesla": "TSLA",
    "amazon": "AMZN", "google": "GOOGL", "alphabet": "GOOGL", "meta": "META",
    "facebook": "META", "netflix": "NFLX", "amd": "AMD", "intel": "INTC",
    "openai": None, "bitcoin": "BTCUSD", "ethereum": "ETHUSD",
}


def _stock_ticker(query: str) -> str | None:
    """Ticker for a share/stock-price query, else None. Explicit $NVDA or
    'NVDA stock' wins; known company names map directly."""
    import re
    q = (query or "").lower()
    if not any(w in q for w in ("stock", "share", "ticker", "nasdaq", "nyse")):
        return None
    m = re.search(r"\$([A-Za-z]{1,5})\b", query or "")
    if m:
        return m.group(1).upper()
    for name, ticker in _STOCK_TICKERS.items():
        if name in q:
            return ticker
    m = re.search(r"\b([A-Z]{2,5})\b", query or "")
    return m.group(1) if m else None


def _parse_stooq_csv(csv_text: str, ticker: str) -> str | None:
    """Parse stooq quote CSV into a one-line answer. Pure/testable."""
    lines = [ln.strip() for ln in (csv_text or "").splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    cols = lines[1].split(",")
    if len(cols) < 7 or cols[6] in ("N/D", ""):
        return None
    symbol, date, _time, open_, _high, _low, close = cols[:7]
    try:
        close_f, open_f = float(close), float(open_)
    except ValueError:
        return None
    change = close_f - open_f
    pct = (change / open_f * 100) if open_f else 0.0
    return (f"{ticker} stock price: ${close_f:,.2f} "
            f"({change:+.2f}, {pct:+.2f}% vs open ${open_f:,.2f}) "
            f"as of {date}. Source: stooq.com quote for {symbol}.")


def _stock_quote(query: str) -> str | None:
    """Fast direct quote (<~2s) instead of Gemini-grounded search (up to
    30s, then stale DDG snippets — the 18-bag Nvidia failure)."""
    ticker = _stock_ticker(query)
    if not ticker:
        return None
    # Yahoo chart API first (fast, no key); stooq CSV as backup. Both are
    # hard-bounded so a dead source cannot stall the answer.
    try:
        import requests
        ysym = ticker.replace("USD", "-USD") if ticker.endswith("USD") and len(ticker) > 5 else ticker
        r = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ysym}",
            params={"interval": "1d", "range": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=4,
        )
        if r.ok:
            meta = (r.json()["chart"]["result"][0] or {}).get("meta") or {}
            price = meta.get("regularMarketPrice")
            if price:
                pct = meta.get("regularMarketChangePercent")
                pct_txt = f" ({pct:+.2f}% today)" if isinstance(pct, (int, float)) else ""
                return (f"{ticker} stock price: ${float(price):,.2f}{pct_txt}. "
                        f"Source: Yahoo Finance quote for {ticker}.")
    except Exception as e:
        print(f"[WebSearch] Yahoo quote failed ({e}) — trying stooq")
    try:
        import requests
        sym = ticker.lower() if ticker.endswith("USD") and len(ticker) > 5 else ticker.lower() + ".us"
        r = requests.get(
            "https://stooq.com/q/l/",
            params={"s": sym, "f": "sd2t2ohlcv", "h": "", "e": "csv"},
            timeout=3,
        )
        if r.ok:
            return _parse_stooq_csv(r.text, ticker)
    except Exception as e:
        print(f"[WebSearch] stock quote failed ({e}) — falling back to search")
    return None


# ── Weather / currency fast paths ────────────────────────────────────────────
# Same lesson as the stock quote: a direct API answer in ~1s beats a
# grounded-search round trip (up to 15s) plus stale snippets. No API key.

_WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
        45: "fog", 48: "fog", 51: "light drizzle", 53: "drizzle",
        55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
        80: "rain showers", 81: "rain showers", 82: "violent rain showers",
        95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def _weather_city(query: str) -> str | None:
    """City for a weather query, else None. Defaults to Dhaka — the user
    asks 'ajke weather kemon' far more often than he names a city."""
    q = (query or "").lower()
    if not any(w in q for w in ("weather", "আবহাওয়া", "temperature",
                                "তাপমাত্রা", "বৃষ্টি", "brishti", "rain")):
        return None
    import re
    m = re.search(r"(?:weather|temperature|আবহাওয়া|তাপমাত্রা)\s+(?:in|at|of|e|te)?\s*"
                  r"([A-Za-z\u0980-\u09FF]{3,20})", query or "", re.IGNORECASE)
    if m and m.group(1).lower() not in ("kemon", "ki", "today", "ajke",
                                        "কেমন", "কী", "আজকে"):
        return m.group(1)
    return "Dhaka"


def _format_weather(city: str, current: dict) -> str | None:
    temp = (current or {}).get("temperature_2m")
    if temp is None:
        return None
    cond = _WMO.get(int(current.get("weather_code") or -1), "")
    return (f"Weather in {city}: {float(temp):.1f}°C"
            f"{', ' + cond if cond else ''} right now. "
            f"Source: Open-Meteo live forecast.")


def _weather(query: str) -> str | None:
    city = _weather_city(query)
    if not city:
        return None
    try:
        import requests
        g = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                         params={"name": city, "count": 1}, timeout=3)
        results = (g.json() or {}).get("results") or []
        if not results:
            return None
        lat, lon = results[0]["latitude"], results[0]["longitude"]
        name = results[0].get("name") or city
        r = requests.get("https://api.open-meteo.com/v1/forecast",
                         params={"latitude": lat, "longitude": lon,
                                 "current": "temperature_2m,weather_code",
                                 "timezone": "auto"}, timeout=3)
        return _format_weather(name, (r.json() or {}).get("current") or {})
    except Exception as e:
        print(f"[WebSearch] weather fast path failed ({e}) — falling back")
        return None


_CURRENCIES = {"dollar": "USD", "usd": "USD", "ডলার": "USD", "euro": "EUR",
               "eur": "EUR", "pound": "GBP", "gbp": "GBP", "taka": "BDT",
               "টাকা": "BDT", "bdt": "BDT", "rupee": "INR", "inr": "INR",
               "riyal": "SAR", "dirham": "AED"}


def _currency_pair(query: str) -> tuple[str, str] | None:
    q = (query or "").lower()
    if not any(w in q for w in ("rate", "রেট", "exchange", "koto taka",
                                "কত টাকা", "convert")):
        return None
    found = []
    for word, code in _CURRENCIES.items():
        if word in q and code not in found:
            found.append(code)
    if not found:
        return None
    base = found[0]
    target = found[1] if len(found) > 1 else ("BDT" if base != "BDT" else "USD")
    return (base, target) if base != target else None


def _format_currency(base: str, target: str, rates: dict) -> str | None:
    rate = (rates or {}).get(target)
    if not rate:
        return None
    return (f"1 {base} = {float(rate):,.2f} {target} today. "
            f"Source: ExchangeRate-API daily rate.")


def _currency(query: str) -> str | None:
    pair = _currency_pair(query)
    if not pair:
        return None
    base, target = pair
    try:
        import requests
        r = requests.get(f"https://open.er-api.com/v6/latest/{base}",
                         timeout=4)
        return _format_currency(base, target, (r.json() or {}).get("rates") or {})
    except Exception as e:
        print(f"[WebSearch] currency fast path failed ({e}) — falling back")
        return None


def _search(query: str) -> str:
    """Default search — stock quote fast path, Gemini grounded, DDG fallback."""
    quote = _stock_quote(query)
    if quote:
        return quote
    fast = _weather(query) or _currency(query)
    if fast:
        return fast
    try:
        return _gemini_search(query)[:3000]
    except Exception as e:
        _log_gemini_failure("Gemini search", e)
        results = _ddg_search(query)
        return _format_ddg(query, results)


def _news(query: str) -> str:
    """
    DDG first, Gemini as backup.

    The old version raced both backends in parallel and kept the first answer.
    That burned one google_search grounding call on *every* news request —
    including the startup briefing — even when DDG had already won the race.
    Grounding has a small quota, so it ran dry after a handful of launches and
    then 429'd for everything else (research/compare), which are the modes that
    actually need a synthesised answer.

    DDG news returns in well under a second and gives raw headlines, which is
    exactly what the briefing wants, so it goes first and Gemini is only touched
    when DDG comes back empty.
    """
    gemini_query = f"latest news today: {query}" if query else "top world news today"
    ddg_query    = query if query else "world news today"

    def _ddg_attempt() -> str:
        return _format_news(ddg_query, _ddg_news(ddg_query, max_results=8))

    text = _run_bounded(_ddg_attempt, timeout=5.0, label="DDG news")
    if text and len(text) > 60 and not text.startswith("No news found"):
        return text

    text = _run_bounded(
        lambda: _gemini_search(gemini_query), timeout=6.0, label="Gemini news"
    )
    if text and len(text) > 60:
        return text

    return f"No news found for: {query}"


def _research(query: str) -> str:
    """
    Deep dive — asks Gemini for a comprehensive answer with context.
    Falls back to a wider DDG fetch.
    """
    research_query = (
        f"Comprehensive, detailed explanation of: {query}. "
        "Include background context, key facts, current state, and important nuances."
    )
    try:
        return _gemini_search(research_query)
    except Exception as e:
        _log_gemini_failure("Gemini research", e)
        results = _ddg_search(query, max_results=10)
        return _format_ddg(query, results)


def _price(query: str) -> str:
    """Product price lookup — searches for current market prices."""
    quote = _stock_quote(query if any(
        w in query.lower() for w in ("stock", "share")) else f"{query} stock")
    if quote:
        return quote
    price_query = f"current price of {query} — how much does it cost today"
    try:
        return _gemini_search(price_query)
    except Exception as e:
        _log_gemini_failure("Gemini price", e)
        results = _ddg_search(f"{query} price buy", max_results=6)
        return _format_ddg(query, results)


def _compare(items: list[str], aspect: str) -> str:
    query = (
        f"Compare {', '.join(items)} in terms of {aspect}. "
        "Give specific facts and data."
    )
    try:
        return _gemini_search(query)
    except Exception as e:
        _log_gemini_failure("Gemini compare", e)

    all_results: dict[str, list] = {}
    for item in items:
        try:
            all_results[item] = _ddg_search(f"{item} {aspect}", max_results=3)
        except Exception:
            all_results[item] = []

    lines = [f"Comparison — {aspect.upper()}", "─" * 40]
    for item in items:
        lines.append(f"\n▸ {item}")
        for r in all_results.get(item, [])[:2]:
            if r.get("snippet"):
                lines.append(f"  • {r['snippet']}")
            if r.get("url"):
                lines.append(f"    {r['url']}")
    return "\n".join(lines)


# ── Public entry point ─────────────────────────────────────────────────────────

def web_search(
    parameters:     dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    query  = params.get("query", "").strip()
    mode   = params.get("mode",  "search").lower().strip()
    items  = params.get("items", [])
    aspect = params.get("aspect", "general").strip() or "general"

    if not query and not items:
        return "Please provide a search query."

    if items and mode not in ("compare",):
        mode = "compare"

    if player:
        player.write_log(f"[Search:{mode}] {query or ', '.join(items)}")

    print(f"[WebSearch] 🔍 mode={mode!r}  query={query!r}")

    try:
        if mode == "compare" and items:
            return _compare(items, aspect)
        if mode == "news":
            return _news(query)
        if mode == "research":
            return _research(query)
        if mode == "price":
            return _price(query)
        return _search(query)

    except Exception as e:
        print(f"[WebSearch] ❌ All backends failed: {e}")
        return f"Search failed: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "web_search",
    "description": "Searches the web. Use for ANY question about current facts, events, prices, or topics — always prefer this over guessing. Modes: 'search' (default), 'news' (latest headlines on a topic), 'research' (deep comprehensive answer), 'price' (product cost lookup), 'compare' (side-by-side comparison of items).",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {
                "type": "STRING",
                "description": "Search query or topic"
            },
            "mode": {
                "type": "STRING",
                "description": "search | news | research | price | compare"
            },
            "items": {
                "type": "ARRAY",
                "items": {
                    "type": "STRING"
                },
                "description": "Items to compare (compare mode)"
            },
            "aspect": {
                "type": "STRING",
                "description": "Comparison aspect: price | specs | reviews | features"
            }
        },
        "required": [
            "query"
        ]
    },
    "handler": web_search,
}
