"""What may leave the browser because of a step the owner was not asked about.

Labels can lie, and a page can hang anything on any control. So the guard asks
by what a control is called, and this looks at what is really sent. After a
press only what is familiar passes: what the page did by itself before (the
same address with the same kind of contents), lookups, counters of visits. The
rest, to whatever site, is held back and becomes a question.

What was held stays held for the life of the page, whatever is done next:
many pages try again by themselves, also after the owner has said no.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, unquote_plus, urlsplit

from core.web.guard import plain
from core.web.page import host_of

TOUCHES = {"click", "click_at", "keys", "check", "select", "slide", "drag", "type", "upload", "hover"}

_ACTS = re.compile(r"[/=._-](orders?|place-?order|pay|payments?|purchase|check-?out|charge|send|transfer|withdraw|delete|remove|"
                   r"destroy|publish|submit|unsubscribe|subscribe|book|confirm|approve|cancel|trash|upgrade|billing|refund|donate)"
                   r"([/?&._-]|$)", re.I)
_PAYS = re.compile(r"[/=._-](orders?|place-?order|pay|payments?|purchase|check-?out|charge|billing)([/?&._-]|$)", re.I)
_MUTATES = re.compile(r'"(operationName|query)"\s*:\s*"\s*(mutation\b|\w*(create|place|send|submit|pay|delete|publish|remove|confirm|'
                      r'purchase|transfer|cancel|update)\w*")', re.I)
_ASKS = re.compile(r'"query"\s*:\s*"\s*(query\b|\{)|"operationName"\s*:\s*"((list|fetch|search|load|find|view|read)[a-z_]\w*|\w+query)"|'
                   r"friendly_name=\w+Query\b", re.I)
# Names under which a message travels in an address.
_SAYS = re.compile(r"^(m|msg|message|text|body|comment|content|note|reply|post|status|sms)$", re.I)
# Addresses of links that do something as soon as they are opened.
_VERB = re.compile(r"(/|[?&](action|do|op|cmd|mode|task)=)(delete|remove|trash|unsubscribe|cancel|destroy|log-?out|sign-?out|revoke|"
                   r"deactivate|approve|confirm|buy-?now|pay-?now|place-?order)(/?([?&#]|$))", re.I)
# Asked of the last part of an address only: /events/7/rsvp is no counter.
_LOOKS = re.compile(r"[/._-](search|query|queries|logs?|logging|track(ing)?|log_events?|analytics?|metrics?|collect|beacon|telemetry|rum|"
                    r"suggest(ions?)?|autocomplete|typeahead|filters?|list|stats?|ping|gen_204|views?|impressions?|csp|envelope|httpapi|heartbeat|feed|"
                    r"recommend(ations|ed)?|validate|prices?|quotes?|estimate|availability|slots|refresh|csrf|locale|consent|cookies?|"
                    r"drafts?|auto-?save)([/?&._-]|$)", re.I)


_COUNTERS = re.compile(r"(^|\.)(google-analytics\.com|googletagmanager\.com|doubleclick\.net|googlesyndication\.com|googleadservices\.com|"
                       r"segment\.(io|com)|sentry\.io|clarity\.ms|hotjar\.(com|io)|mixpanel\.com|amplitude\.com|fullstory\.com|"
                       r"nr-data\.net|newrelic\.com|datadoghq\.(com|eu)|bugsnag\.com|cloudflareinsights\.com|posthog\.com|"
                       r"optimizely\.com|scorecardresearch\.com|criteo\.(com|net)|taboola\.com|outbrain\.com|omtrdc\.net|demdex\.net|"
                       r"plausible\.io|rudderstack\.com|launchdarkly\.com|statsig(api)?\.(com|net)|braze\.(com|eu)|cookielaw\.org|"
                       r"onetrust\.com|quantserve\.com|adnxs\.com|branch\.io)$", re.I)
# What tells one action from another at an address that serves many.
_WHICH = re.compile(r"^(action|op|operation|operationname|method|_method|cmd|command|do|task|intent|event|type|kind|mutation|rpcids|"
                    r"fb_api_req_friendly_name|doc_id)$", re.I)


def looks(url: str) -> bool:
    """A lookup or a counter, by its address."""
    parts = urlsplit(url)
    last = parts.path.rstrip("/").rsplit("/", 1)[-1]
    return bool(_COUNTERS.search(host_of(url)) or _LOOKS.search(f"/{last}/"))


def _kinds(value, out: set, deep: int = 0) -> set:
    pairs = value.items() if isinstance(value, dict) else enumerate(value[:20]) if isinstance(value, list) else ()
    for k, v in pairs:
        if isinstance(k, str):
            out.add(k)
            if _WHICH.match(k) and not isinstance(v, (dict, list)):
                out.add(f"{k}={str(v)[:80]}")
            if k == "query" and isinstance(v, str):
                out.add(f"query={' '.join(v.split())[:160]}")
        if deep < 1:
            _kinds(v, out, deep + 1)
    return out


def shape(query: str, body: str) -> int:
    """What kind of request it is: its fields and the action it names, without
    the values that differ from one time to the next."""
    try:
        got = json.loads(body) if body else None
        kinds = _kinds(got, set()) if isinstance(got, (dict, list)) else {f"={body}"}
    except ValueError:
        form = dict(parse_qsl(body[:400_000], keep_blank_values=True)) if re.match(r"[\w.\[\]%-]+=", body) else None
        kinds = _kinds(form, set()) if form else {f"={body}"}
    return hash(frozenset(kinds | {f"?{k}" for k in _kinds(dict(parse_qsl(query, keep_blank_values=True)), set())}))


def _flat(text: str) -> str:
    """Without what encodings change: spaces, quotes, backslashes."""
    return re.sub(r"[\s\"'`\\]+", "", plain(text))


def _leaves(value, out: list[str], deep: int = 0) -> list[str]:
    if isinstance(value, dict):
        for v in value.values():
            _leaves(v, out, deep)
    elif isinstance(value, list):
        for v in value:
            _leaves(v, out, deep)
    elif value is not None and not isinstance(value, bool):
        text = str(value)
        out.append(text)
        if deep < 2 and text[:1] in "{[":    # a message packed inside a message
            try:
                _leaves(json.loads(text), out, deep + 1)
            except ValueError:
                pass
    return out


def contents(url: str, body: str) -> tuple[str, set[str]]:
    """(all that is said in any common encoding, its single values)."""
    raw = f"{url} {body}"
    leaves = [v for _k, v in parse_qsl(urlsplit(url).query)] + [v for _k, v in parse_qsl(body[:400_000])]
    try:
        _leaves(json.loads(body), leaves)
    except ValueError:
        pass
    unpacked = []
    for piece in re.findall(r"[A-Za-z0-9+/_-]{8,}", unquote_plus(raw))[:400]:
        try:
            got = base64.b64decode(piece.translate(str.maketrans("-_", "+/")) + "=" * (-len(piece) % 4), validate=True)
            unpacked.append(got.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    escaped = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), re.sub(r"\\[nrt]", " ", raw))
    return " ".join(map(_flat, [raw, unquote_plus(raw), escaped, *leaves, *unpacked])), {_flat(v) for v in leaves + unpacked + [body]}


@dataclass
class _Refused:
    key: object                              # what was pressed when it was held
    turn: int = 0                            # and in which step
    why: str = ""
    next: object = None                      # a later step whose question speaks of it too
    digests: set[int] = field(default_factory=set)
    shapes: set[int] = field(default_factory=set)


class Brake:
    def __init__(self):
        self.doing, self.may, self.key = "", "", None
        self.resting = False                 # the owner is at work, or the task is over
        self.left = 0                        # how much the approved step has really sent
        self.typed: list[str] = []
        self.over = False                    # the task is over
        self._asked = False                  # the new page is the answer to a lookup or a yes
        self._loaded: set[tuple] = set()     # what the page does by itself
        self._saves: set[tuple] = set()      # those it saves to while one writes
        self.refused: dict[tuple, _Refused] = {}
        self.turn = 0
        self.ever = False                    # something was held at some time

    def step(self, do: str, may: str = "", key=None) -> None:
        """A new step begins. `may` is guard.level's word, or "all" after a yes."""
        self.doing, self.may, self.key, self.left = do, may, key, 0
        self.turn += 1
        for was in self.refused.values():
            if was.next is not None and was.next == key:
                was.key, was.next = key, None

    def _refuse(self, where: tuple, digest: int, kind: int, why: str) -> None:
        was = self.refused.setdefault(where, _Refused(self.key))
        was.key, was.turn, was.why, self.ever = self.key, self.turn, why, True
        was.digests.add(digest)
        was.shapes.add(kind)

    def _pressed_again(self, was: _Refused) -> bool:
        """The same control was used once more: that is a wish, not a retry."""
        if self.resting or self.key is None or was.key != self.key or was.turn == self.turn or self.doing not in TOUCHES:
            return False
        was.turn = self.turn
        return True

    def arrived(self) -> None:
        """A new page answers. What it asks for while loading is its own."""
        if self.doing in TOUCHES:
            self._asked = self.may in ("reads", "looks", "all")
            self.doing, self.may = "arrived", ""

    def wrote(self, text: str) -> None:
        pieces = [text, *(line for line in str(text).splitlines() if len(line) >= 12)]
        for piece in pieces:
            flat = _flat(piece)[:200]
            if len(flat) >= 2 and flat not in self.typed:
                self.typed.append(flat)

    def carries(self, url: str, body: str) -> bool:
        if not self.typed:
            return False
        said, values = contents(url, body)
        return any(t in values or len(t) >= 5 and not re.fullmatch(r"[\d.,]{1,6}", t) and t in said for t in self.typed)

    def judge(self, method: str, url: str, near: str, body: str = "", moves: bool = False, inner: bool = False,
              ping: bool = False) -> tuple[str, bool]:
        """(why it is held or "", is it news). `near`: the page it comes from;
        `moves`: it opens a page; `inner`: in a frame of the page; `ping`: sent
        without waiting for an answer, as counters do."""
        parts, host = urlsplit(url), host_of(url)
        where, digest = (method, host, parts.path), hash((parts.query, body))
        quiet = method in ("GET", "HEAD", "OPTIONS")
        kind = shape(parts.query, body)
        was = self.refused.get(where)
        if was:
            # Once the task is over nobody is there to ask: nothing more goes there.
            again = digest in was.digests or not quiet and (kind in was.shapes or self.over) or self.carries(url, body)
            if self.may == "all" and not self.resting:
                if was.key == self.key:
                    del self.refused[where]
                    self._saves.add(where)
                    self.left += 1
                    return "", False
                if again:                    # an earlier message under another step's yes
                    was.next = self.key
                    return f"still holds back what an earlier step wanted to send to {host}", False
            elif again or not self.resting and self.doing not in TOUCHES - {"type"}:
                if self._pressed_again(was):
                    return was.why, True
                if not self.resting and self.key is not None and self.doing in TOUCHES - {"type"}:
                    was.next = self.key      # a yes to this very step, asked for next, covers it
                return ("tries again to send what was held back; it was not sent", False)
        if self.resting:
            return "", False
        why = self._why(method, parts, host, near, body, moves, inner, quiet, where, kind, ping)
        if self.may == "all":
            self.left += bool(why) or not quiet and not ping and not looks(url)
            return "", False
        if why:
            self._refuse(where, digest, kind, why)
        return why, bool(why)

    def _why(self, method, parts, host, near, body, moves, inner, quiet, where, kind, ping) -> str:
        may, url = self.may if self.may != "all" else "", parts.geturl()
        same = host.split(".")[-2:] == host_of(near).split(".")[-2:]
        carries = self.carries(url, body)
        order = f"sends an order to act to {host}"
        written = f"sends what was written to {host}"
        if self.doing not in TOUCHES:        # loading, or nothing was touched
            if not quiet and carries and not (self.doing == "arrived" and self._asked) and where not in self._saves:
                return written
            if not quiet:
                self._loaded.add((where, kind))
            return ""
        acts = method == "DELETE" or not _COUNTERS.search(host) and bool((_PAYS if may == "basket" else _ACTS).search(parts.path) or _MUTATES.search(body[:4000]))
        if quiet:
            if moves and not inner and _VERB.search(url):
                return f"opens an address that acts at once ({parts.path[-60:]})"
            if not carries or where in self._saves or may in ("reads", "looks"):
                return ""
            if self.doing == "type":
                self._saves.add(where)
                return ""
            if moves:                        # the same search, sorted or a page on
                return "" if same and self.carries(near, "") else written
            says = any(_SAYS.search(k) and self.carries("", v) for k, v in parse_qsl(parts.query))
            return written if not same or says or _ACTS.search(parts.path) else ""
        if moves:
            if inner and not same and not carries:
                return ""                    # an advertisement
            if not acts and (may == "reads" or may in ("turns", "basket") and not carries):
                return ""
            return f"sends a form to {host}"
        if acts:
            return order
        if self.doing == "type":
            self._saves.add(where)
            return ""
        if where in self._saves or may in ("reads", "looks", "fills", "turns"):
            return ""
        if carries:
            return "" if same and re.search(r"[/._-](drafts?|auto-?save)([/?&._-]|$)", parts.path, re.I) else written
        if method in ("PUT", "PATCH"):
            return order
        if ping or may == "basket" or (where, kind) in self._loaded or looks(url) or _ASKS.search(body[:4000]):
            return ""
        return f"sends something to {host}"

    def message(self, url: str, text: str, near: str) -> tuple[str, bool]:
        """The same for a lasting connection (web socket). Such pages talk all
        the time, so only what was written, and orders, are held."""
        parts, host = urlsplit(url), host_of(url)
        where, digest, kind = ("WS", host, parts.path), hash(text), shape("", text)
        carries = self.carries("", text)
        was = self.refused.get(where)
        if was and (digest in was.digests or carries or kind in was.shapes) and not (self.may == "all" and was.key == self.key):
            return (was.why, True) if self._pressed_again(was) else ("tries again to send what was held back; it was not sent", False)
        if self.may == "all" and not self.resting:
            self.left += carries
            return "", False
        if self.resting or self.doing not in TOUCHES:
            return "", False
        if self.doing == "type":
            if carries:
                self._saves.add(where)
            return "", False
        if carries and where not in self._saves and self.may == "" or _MUTATES.search(text[:4000]):
            self._refuse(where, digest, kind, f"sends what was written to {host}")
            return self.refused[where].why, True
        return "", False
