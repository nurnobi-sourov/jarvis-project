"""The eyes: a page as a list of nodes, and as text for a model.

A node is one thing a person could point at or read. `ref` addresses it until
the page changes. What the owner typed into secret fields is removed here,
before any text can reach a model, a log or the screen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

MAX_CHARS = 26_000
ACTIVE = {"button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch",
          "slider", "spinbutton", "menuitem", "menuitemcheckbox", "menuitemradio", "tab",
          "option", "treeitem", "gridcell", "listbox", "iframe"}
FIELDS = {"textbox", "searchbox", "combobox", "spinbutton", "slider"}
LOUD = {"alert", "alertdialog", "dialog", "status"}
_STATES = ("checked", "selected", "expanded", "pressed", "disabled", "required", "invalid",
           "readonly", "active", "level")
HIDDEN = "(filled in, hidden)"

# Fields whose content is never read, shown or typed by a model.
SECRET_CSS = (
    'input[type=password],input[autocomplete*="password" i],input[autocomplete="one-time-code" i],'
    'input[autocomplete^="cc-" i],input[name*="cvv" i],input[name*="cvc" i],'
    'input[name*="cardnumber" i],input[name*="card_number" i],input[name*="card-number" i],'
    'input[name*="passwd" i],input[id*="otp" i],input[name*="otp" i]')
SECRET_NAME = re.compile(
    r"pass ?(word|code|phrase)|\bpwd\b|\botp\b|one.?time|verification code|security code|"
    r"\bcv[vc]2?\b|card number|\b(debit|credit) card\b|\bexpiry\b|\b(m|t|a)?pin\b(?! ?code)|"
    r"\bssn\b|secret|recovery (code|key|phrase)|seed phrase|"
    r"পাসওয়ার্ড|পাসওয়ার্ড|পিন|ওটিপি|গোপন|কার্ড নম্বর|যাচাইকরণ কোড", re.I)
CAPTCHA = re.compile(r"(recaptcha|hcaptcha|turnstile|challenges\.cloudflare|arkoselabs|"
                     r"funcaptcha|geetest|captcha)", re.I)


def squash(text) -> str:
    return " ".join(str(text or "").split())


@dataclass
class Look:
    """One look at one page."""
    url: str = ""
    title: str = ""
    nodes: list[dict] = field(default_factory=list)
    tabs: list[dict] = field(default_factory=list)
    height: int = 800                        # of the visible part
    links: set[str] = field(default_factory=set)
    problem: str = ""
    captcha: bool = False
    shown: str = ""                          # the address as it may be told

    def __post_init__(self):
        self.shown = self.shown or show_url(self.url)

    @property
    def host(self) -> str:
        return host_of(self.url)

    def node(self, ref: str) -> dict | None:
        ref = str(ref or "").strip("[]() ").removeprefix("ref=")
        return next((n for n in self.nodes if n["ref"] == ref), None) if ref else None

    def lines(self) -> set[str]:
        return {n["line"] for n in self.nodes}

    def words(self) -> str:
        """Everything readable, for matching quoted proof."""
        return squash(" ".join(f"{n['name']} {n['text']}" for n in self.nodes)).lower()


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".").removeprefix("www.")
    except ValueError:
        return ""


_TOKENS = re.compile(r"(?i)([?&#;][\w.-]*(?:pass|pwd|pw|token|otp|code|secret|key|auth|sess|sid|sig|card|cvv|cvc)[\w.-]*=)[^&#;]+")


def show_url(url: str, secrets: set[str] = frozenset()) -> str:
    """An address for a model, a log or the screen: no passwords or tokens."""
    from urllib.parse import unquote_plus
    url = _TOKENS.sub(r"\1...", str(url or ""))
    return url if mask(unquote_plus(url), secrets) == unquote_plus(url) else url.split("?")[0] + "?..."


def mask(text: str, secrets: set[str]) -> str:
    """Remove known secret values wherever they turn up again, such as after
    "show password" was pressed."""
    if not text or not secrets:
        return text
    if squash(text) in secrets:
        return HIDDEN
    for s in secrets:
        if len(s) >= 4 and s in text:
            text = text.replace(s, HIDDEN)
    return text


def flatten(tree, base: str = "", secrets: set[str] = frozenset(), blind: bool = False,
            height: int = 800) -> list[dict]:
    """Playwright's snapshot tree as a flat list in reading order. `blind`:
    secret fields could not be checked, so no field shows its value."""
    out: list[dict] = []

    def add(node: dict, ctx: int, frame: str, box, base: str, inrow: bool):
        if isinstance(node, str):
            text = mask(squash(node), secrets)
            if text:
                out.append(_node("text", "", text, {}, "", box, ctx, frame))
            return
        role = node.get("role", "generic")
        name, text = squash(node.get("name")), squash(node.get("text"))
        kids = node.get("children") or []
        if not frame:                        # boxes inside a frame count from the frame
            b = node.get("box") or {}
            box = (b.get("x", 0), b.get("y", 0), b.get("width", 0), b.get("height", 0))
        states = {k: node[k] for k in _STATES if node.get(k) not in (None, False, "") or
                  k == "expanded" and node.get(k) is False}
        if role in FIELDS:
            secret = bool(SECRET_NAME.search(name))
            if text and (secret or blind or text in secrets):
                text = HIDDEN
        else:
            secret = False
        name, text = mask(name, secrets), mask(text, secrets)
        url = urljoin(base, node["url"]) if node.get("url") else ""
        if role == "iframe":
            base = node.get("baseURI") or base
            url = base
        plain = role in ("generic", "document", "group", "rowgroup", "list", "main", "navigation", "banner",
                         "contentinfo", "region", "article", "section", "table", "listitem",
                         "paragraph", "none", "presentation", "complementary", "search", "form")
        if role == "row" and kids and all(isinstance(k, dict) and not k.get("children")
                                          for k in kids):
            text = mask(" | ".join(squash(k.get("name") or k.get("text")) or "-"
                                   for k in kids), secrets)
            out.append(_node("row", "", text, {}, node.get("ref", ""), box, ctx, frame))
            return
        # A pointer over plain markup is a home-made button.
        clickable = plain and node.get("cursor") == "pointer" and not inrow
        if not plain or name or text or clickable:
            if plain and not clickable and role != "listitem":
                role = "text"
            if clickable and not name:       # its text is what it is called
                name, text = text or mask(_said(kids)[:120], secrets), ""
            entry = _node("clickable" if clickable else role, name, text, states,
                          node.get("ref", ""), box, ctx, frame, url, secret)
            out.append(entry)
        if role in ("dialog", "alertdialog", "form"):
            ctx = len(out)
        if role == "combobox" and kids and all(isinstance(k, dict) and k.get("role") == "option"
                                               for k in kids):
            chosen = [squash(k.get("name")) for k in kids if k.get("selected")]
            rest = [squash(k.get("name")) for k in kids]
            out[-1]["options"] = rest
            out[-1]["text"] = ", ".join(chosen)
            out[-1]["line"] = _line(out[-1])
            return
        for k in kids:
            inner = frame
            if role == "iframe":
                inner = url or "frame"
            add(k, ctx, inner, box, base, clickable or inrow)

    for root in tree if isinstance(tree, list) else [tree]:
        add(root, 0, "", (0, 0, 0, 0), base, False)
    for n in out:
        top, tall = n["box"][1], n["box"][3]
        n["seen"] = top + tall > 0 and top < height
    return out


def _said(kids) -> str:
    return squash(" ".join(k if isinstance(k, str) else
                           f"{k.get('name') or ''} {k.get('text') or ''} "
                           f"{_said(k.get('children') or [])}" for k in kids))


def _node(role, name, text, states, ref, box, ctx, frame, url="", secret=False) -> dict:
    n = {"role": role, "name": name, "text": text, "states": states, "ref": ref, "box": box,
         "ctx": ctx, "frame": frame, "url": url, "secret": secret, "seen": True}
    n["line"] = _line(n)
    return n


def _line(n: dict) -> str:
    """The node without its number, so two looks can be compared."""
    if n["role"] == "text":
        return squash(f"{n['name']} {n['text']}")[:400]
    parts = [n["role"]]
    if n["name"]:
        parts.append(f'"{n["name"][:160]}"')
    if n["text"]:
        parts.append(f"= {n['text'][:300]}" if n["role"] in FIELDS else f"- {n['text'][:400]}")
    elif n["role"] in ("textbox", "searchbox", "spinbutton"):
        parts.append("(empty)")
    marks = []
    for k, v in n["states"].items():
        if k == "level" or k == "active":
            continue
        marks.append("collapsed" if k == "expanded" and v is False else
                     k if v is True else f"{k}={v}")
    if n["role"] in ("checkbox", "switch", "radio") and "checked" not in n["states"]:
        marks.append("not checked")
    if marks:
        parts.append(f"({', '.join(marks)})")
    if n.get("options"):
        shown = n["options"][:40]
        more = len(n["options"]) - len(shown)
        parts.append("options: " + " / ".join(shown) + (f" / ... {more} more" if more else ""))
    if n["role"] == "iframe":
        parts.append(f"from {host_of(n['url']) or 'this site'}")
    return " ".join(parts)


def render(look: Look, budget: int = MAX_CHARS) -> str:
    """The page for a model. If it does not fit, what is on screen, every field,
    message and heading stays, and the text says how much was left out."""
    nodes = look.nodes
    rank = []
    for i, n in enumerate(nodes):
        top = n["box"][1]
        near = n["seen"] or -look.height < top < 2 * look.height
        first = 0 if n["seen"] or n["role"] in LOUD or "invalid" in n["states"] else \
            1 if n["role"] in FIELDS or n["role"] == "heading" else \
            2 if near else 3 if n["role"] in ACTIVE or n["role"] == "clickable" else 4
        rank.append((first, i))
    keep, used = set(), 0
    for _first, i in sorted(rank):
        cost = len(nodes[i]["line"]) + 12
        if used + cost > budget:
            continue
        used += cost
        keep.add(i)
    out, below, frame = [], False, ""
    for i, n in enumerate(nodes):
        if i not in keep:
            continue
        if n["frame"] != frame:
            frame = n["frame"]
            out.append(f"--- inside a frame from {host_of(frame) or 'this site'}" if frame
                       else "--- back in the page")
        if not below and not n["seen"] and n["box"][1] >= look.height:
            below = True
            out.append("--- further down, not on screen yet (can be used all the same)")
        after = nodes[i + 1] if i + 1 < len(nodes) else None
        if n["role"] == "text" and after and after["name"] == n["line"]:
            continue                         # a label, said again by its field
        # Short plain text keeps its number: it can be dragged, dropped on, pointed at.
        usable = n["ref"] and n["role"] != "row" and (n["role"] != "text" or len(n["line"]) < 60)
        out.append(f"[{n['ref']}] {n['line']}" if usable else n["line"])
    if len(keep) < len(nodes):
        out.append(f"--- {len(nodes) - len(keep)} more items did not fit here: use find or read")
    return "\n".join(out) or "(nothing readable on this page)"


def difference(before: Look, after: Look, most: int = 12) -> str:
    """What an action changed, which is the only honest feedback on it."""
    if before.url.split("#")[0] != after.url.split("#")[0]:
        new = [n["line"] for n in after.nodes if n["role"] in LOUD or n["role"] == "heading"][:5]
        return f"now at {after.shown[:200]} \"{after.title[:80]}\"" + \
            (": " + " | ".join(new) if new else "")
    old, now = before.lines(), after.lines()
    came = [n["line"] for n in after.nodes if n["line"] not in old]
    went = [n["line"] for n in before.nodes if n["line"] not in now]
    came = list(dict.fromkeys(came))
    if not came and not went:
        return "nothing on the page changed"
    loud = [c for c in came if c.startswith(tuple(LOUD)) or "invalid" in c]
    came = loud + [c for c in came if c not in loud]
    text = ""
    if came:
        text = "appeared: " + " | ".join(c[:160] for c in came[:most])
        if len(came) > most:
            text += f" | ... {len(came) - most} more"
    if went:
        text += ("; " if text else "") + "gone: " + " | ".join(w[:80] for w in went[:4])
        if len(went) > 4:
            text += f" | ... {len(went) - 4} more"
    return text


def signature(look: Look) -> int:
    return hash((look.url, tuple(n["line"] for n in look.nodes)))


def tight(text: str) -> str:
    """For comparing long quotes: a page is read in pieces, and where they are
    joined spaces, quote marks and footnote numbers differ."""
    return re.sub(r"\[\w{1,3}\]|[\s\"'“”‘’\u00ad\u200b]+", "", str(text or "").lower())


def proven(quote: str, look: Look) -> bool:
    """The quoted proof has to be on the page right now, word for word."""
    want = squash(quote).lower().strip("\"'“”")
    want = re.sub(r"^\[\w+\]\s*", "", want)
    if not want or want == HIDDEN.lower():
        return False
    for n in look.nodes:
        for have in (n["name"], n["text"], n["line"]):
            have = have.lower()
            if have and (want == have or len(want) >= 4 and want in have):
                return True
    if len(want) >= 6 and want in f"{look.title} {look.shown}".lower():
        return True
    return len(want) >= 8 and (want in look.words() or len(tight(want)) >= 12 and tight(want) in tight(look.words()))


def find(look: Look, words: str, most: int = 15) -> list[str]:
    """Every line that holds the words, on or off screen."""
    want = [w for w in re.findall(r"\w+", words.lower())]
    hits = [n for n in look.nodes if want and all(w in n["line"].lower() for w in want)]
    return [f"[{n['ref']}] {n['line'][:200]}" if n["ref"] else n["line"][:200]
            for n in hits[:most]]


_LIKE = ("role", "name", "frame")


def _alike(node: dict, look: Look) -> list[dict]:
    return [n for n in look.nodes if n["ref"] and all(n[k] == node[k] for k in _LIKE)]


def beside(node: dict, look: Look) -> str:
    """What tells one "Add to basket" from the next: the words just before it,
    up to the next control of the same kind; else those just after it."""
    at = next((i for i, n in enumerate(look.nodes) if n is node or n["ref"] and n["ref"] == node["ref"]), None)
    if at is None:
        return ""

    def words(nodes, most):
        out = []
        for n in nodes:
            if all(n[k] == node[k] for k in _LIKE) or len(out) == most or n["frame"] != node["frame"]:
                break
            if n["role"] not in FIELDS and n["role"] not in ("button", "checkbox", "radio", "switch", "iframe", "img"):
                out.append(squash(f"{n['name']} {n['text']}")[:80])
        return [x for x in out if x]
    before = words(reversed(look.nodes[max(0, at - 12):at]), 3)[::-1]
    return " | ".join(before or words(look.nodes[at + 1:at + 12], 3))


_MONEY = re.compile(r"[$৳€£₹¥]\s?\d|\d[\d.,]*\s?(taka|tk|bdt|usd|eur|gbp|inr|rs|dollars?|euros?|টাকা)(?!\w)|\b(tk|bdt|usd|eur|inr|rs)\.?\s?\d", re.I)
_TOTAL = re.compile(r"\btotal\b|\bto pay\b|amount due|মোট", re.I)


def ground(node: dict | None, look: Look) -> list[str]:
    """What a person would look at before pressing: the headings above, the
    words beside it and the amounts nearby. A yes is given for these too."""
    at = next((i for i, n in enumerate(look.nodes) if node and n["ref"] and n["ref"] == node["ref"]), len(look.nodes))
    heads = [i for i, n in enumerate(look.nodes) if n["role"] == "heading"]
    keep = {*heads[:1], *[i for i in heads if i < at][-2:]}
    money = [i for i, n in enumerate(look.nodes) if _MONEY.search(n["line"]) or _TOTAL.search(n["line"]) and re.search(r"\d", n["line"])]
    keep |= set(sorted(money, key=lambda i: abs(i - at))[:8])
    out = [squash(f"{look.nodes[i]['name']} {look.nodes[i]['text']}")[:160] for i in sorted(keep) if i != at]
    near = beside(node, look) if node else ""
    return list(dict.fromkeys([*out, *([near] if near else [])]))


def kin(node: dict, look: Look) -> list[str]:
    """What stands beside each control that looks like this one."""
    return [beside(n, look) for n in _alike(node, look)[:40]]


_ONWARD = re.compile(r"\W*((load|show|see|view|more|get)( \w+)? (more|all|next)( \w+){0,2}|more( results| items| products)?|next( page)?|"
                     r"older( posts)?|(আরও|আরো).{0,15}|পরের পাতা|পরবর্তী)\W*", re.I)


def onward(look: Look) -> str:
    """The control behind which a list goes on, if there is one."""
    return next((f"[{n['ref']}] {n['name']}" for n in look.nodes if n["role"] in ("button", "link", "clickable") and n["ref"] and
                 "disabled" not in n["states"] and _ONWARD.fullmatch(n["name"])), "")


def again(node: dict, look: Look) -> dict | None:
    """The same control on a fresh look: by number if it still is what it was,
    else by role and name. Of several alike only the one with the same words
    beside it counts: a list may have been sorted or filled anew meanwhile, and
    the third button is then another product."""
    same = _alike(node, look)
    if node.get("alike", 1) > 1 or len(same) > 1:
        if "beside" in node:
            same = [n for n in same if beside(n, look) == node["beside"]]
        if len(same) > 1:
            same = [same[node["twin"]]] if len(same) == node.get("twins") else []
    return pin(same[0], look) if same else None


def pin(node: dict, look: Look) -> dict:
    """Remember enough about a control to know it again."""
    same, here = _alike(node, look), beside(node, look)
    twins = [n for n in same if beside(n, look) == here]
    at = next((i for i, n in enumerate(twins) if n["ref"] == node["ref"]), 0)
    return {**node, "alike": len(same), "beside": here, "twins": len(twins), "twin": at}


# ── What only the page itself can tell about one element ────────────────────

# Arguments: [SECRET_CSS, SECRET_NAME's pattern]. It is asked right before a touch.
ABOUT_JS = r"""
(el, [css, secretName]) => {
  const t = (el.tagName || '').toLowerCase();
  const s = v => String(v || '').replace(/\s+/g, ' ').trim();
  const lab = e => { const l = e.labels && e.labels[0]; if (!l) return ''; const c = l.cloneNode(true); c.querySelectorAll('select,textarea,input,button,script').forEach(x => x.remove()); return s(c.textContent); };
  const by = e => (e.getAttribute('aria-labelledby') || '').split(' ').map(i => i && (document.getElementById(i) || {}).innerText || '').join(' ');
  const hintOf = e => [e.getAttribute('name'), e.id, typeof e.className === 'string' ? e.className : '', e.getAttribute('data-testid'),
    e.getAttribute('data-icon'), ...[...e.querySelectorAll('i[class], use')].slice(0, 4).map(x => x.getAttribute('class') || x.getAttribute('href'))]
    .map(s).filter(Boolean).join(' ').slice(0, 300);
  const nameOf = e => s(lab(e) || e.getAttribute('aria-label') || e.placeholder || by(e) || e.name || e.id || e.type).slice(0, 80);
  const btn = el.closest ? el.closest('button,input[type=submit],input[type=image],[role=button],a') || el : el;
  const up = (e, test, most) => { for (let i = 0; e && i < most; i++) { if (e.nodeType === 1 && test(e)) return e; e = e.parentElement || (e.getRootNode() || {}).host; } return null; };
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const HOLDS = 'input,select,textarea,[contenteditable=""],[contenteditable=true],[role=combobox],[role=textbox]';
  const isField = e => e.type !== 'hidden' && !/^(submit|button|image|reset)$/.test(e.type || '') && (vis(e) || e.type === 'file' || e.type === 'radio' || e.type === 'checkbox');
  const raw = e => e.type === 'checkbox' || e.type === 'radio' ? (e.checked ? 'yes' : '') : e.type === 'file' ? [...e.files].map(f => f.name + ' ' + f.size).join(', ') :
    e.tagName === 'SELECT' ? [...e.selectedOptions].map(o => s(o.label)).join(', ') : String('value' in e ? e.value : e.innerText || '');
  const form = el.form || btn.form || (el.closest && el.closest('form'));
  const dialog = up(el, e => /^(dialog|alertdialog)$/.test(e.getAttribute('role') || '') || e.tagName === 'DIALOG', 60);
  // Without a form: the nearest part of the page around it that holds written text.
  const near = form || up(el, e => e !== document.body && e !== document.documentElement && e !== el && [...e.querySelectorAll(HOLDS)].some(x => isField(x) && s(raw(x))), 9) || dialog;
  const box = near || document.body, wide = !near;      // else all text written on the page
  const submitter = form && form.querySelector('button[type=submit],input[type=submit],input[type=image],button:not([type])');
  const re = new RegExp(secretName, 'i');
  const secret = e => { try { return e.matches(css) || re.test([nameOf(e), e.name, e.id].join(' ')); } catch (_) { return true; } };
  const fields = box ? [...box.querySelectorAll(HOLDS)].filter(isField).slice(0, 120) : [];
  const filled = [], lacking = []; let all = '';
  for (const e of fields) {
    const v = raw(e), n = nameOf(e), hid = secret(e), group = e.type === 'radio' && e.name ? fields.some(o => o.type === 'radio' && o.name === e.name && o.checked) : false;
    all += '\u0001' + n + '\u0002' + v;
    if (s(v) && !(wide && /^(SELECT|checkbox|radio)$/.test(e.tagName === 'SELECT' ? 'SELECT' : e.type || ''))) filled.push([n, hid ? '(filled in, hidden)' : v.length > 2000 ? v.slice(0, 2000) + ' [... ' + (v.length - 2000) + ' more characters]' : v, hid]);
    const bad = (e.willValidate && e.validity && !e.validity.valid) || e.getAttribute('aria-invalid') === 'true';
    const need = e.required || e.getAttribute('aria-required') === 'true';
    if ((need && !s(v) && !group) || (bad && !(e.type === 'radio' && group))) lacking.push(n + (e.validationMessage ? ': ' + e.validationMessage : s(v) ? ': marked as wrong' : ': empty'));
  }
  for (const h of form ? form.querySelectorAll('input[type=hidden]') : []) all += '\u0001' + h.name + '\u0002' + h.value;
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57; for (let i = 0; i < all.length; i++) { const c = all.charCodeAt(i); h1 = Math.imul(h1 ^ c, 2654435761); h2 = Math.imul(h2 ^ c, 1597334677); }
  const texts = fields.filter(e => !/^(checkbox|radio|file)$/.test(e.type || '') && e.tagName !== 'SELECT');
  const search = e => e.type === 'search' || e.getAttribute('role') === 'searchbox' || /^(q|s|query|search)$/i.test(e.name || '') || /^\W*(search|find|খুঁজ|অনুসন্ধান|সার্চ)/i.test(nameOf(e));
  const banner = up(el, e => /cookie|consent|gdpr/i.test([e.id, typeof e.className === 'string' ? e.className : '', e.getAttribute('aria-label')].join(' ')) ||
    /^(dialog|alertdialog)$/.test(e.getAttribute('role') || '') || /^(fixed|sticky)$/.test(getComputedStyle(e).position), 25);
  const link = el.closest && el.closest('a[href]');
  // Who one writes to often stands in plain text on top of the part around the text box.
  const tops = [], own = s(btn.innerText);
  if (filled.length) for (let e = btn.parentElement, i = 0; e && i < 25 && tops.length < 6; i++, e = e.parentElement || (e.getRootNode() || {}).host) {
    const l = s(String(e.innerText || '').split('\n').find(x => s(x))).slice(0, 80);
    if (l && l !== own && !tops.includes(l)) tops.push(l);
  }
  return { tops,
    tag: t, type: s(el.type).toLowerCase(), role: s(el.getAttribute && el.getAttribute('role')), hint: hintOf(btn), text: s(btn.innerText || (/^(submit|button|reset)$/.test(btn.type || '') ? btn.value : '')).slice(0, 300),
    called: HOLDS.split(',').slice(0, 3).includes(t) && !/^(submit|button|image|reset)$/.test(el.type || '') ? [nameOf(el)] : [btn.getAttribute('aria-label'), btn.getAttribute('title'), btn.getAttribute('alt'), by(btn), ...[...btn.querySelectorAll('svg title, svg[aria-label], img[alt]')].slice(0, 4).map(x => x.getAttribute('aria-label') || x.getAttribute('alt') || x.textContent)].map(s).filter(Boolean),
    submit: !!form && /^(submit|image)$/.test(btn.type || '') && /^(button|input)$/i.test(btn.tagName), inform: !!form,
    submitter: submitter ? s(submitter.innerText || submitter.value || submitter.getAttribute('aria-label')) || hintOf(submitter) : '',
    searchform: !!form && texts.length > 0 && texts.length <= 2 && texts.every(e => search(e) || !s(raw(e))) && texts.some(search) && !fields.some(secret),
    search: search(el), suggests: el.getAttribute && (el.getAttribute('aria-expanded') === 'true' || !!el.getAttribute('aria-activedescendant')),
    method: form ? s(form.method).toLowerCase() : '', wide, around: near ? s((dialog || near).innerText).slice(0, 4000) : '', box: dialog ? 'dialog' : form ? 'form' : '',
    banner: banner ? s(banner.innerText).slice(0, 3000) : '', filled, print: (h1 >>> 0) + '-' + (h2 >>> 0) + '-' + all.length, lacking: [...new Set(lacking)].slice(0, 20), secret: secret(el), editable: !!el.isContentEditable,
    href: link ? link.href : '', frame: location.href, login: !!form && [...form.querySelectorAll('input[type=password]')].filter(vis).length === 1, name: nameOf(el)
  };
}
"""
ABOUT_ARGS = [SECRET_CSS, SECRET_NAME.pattern]

# Values of secret fields, by kind or by what they are called, to blot them out.
SECRETS_JS = """(els, [css, name]) => { const re = new RegExp(name, 'i'); return els.filter(e => { try { const l = e.labels && e.labels[0];
 return e.matches(css) || re.test([l ? l.textContent : '', e.getAttribute('aria-label'), e.placeholder, e.name, e.id].join(' ')); } catch (_) { return true; } })
 .filter(e => !/^(checkbox|radio|submit|button|file|image|reset)$/.test(e.type || '')).map(e => e.value || ''); }"""
