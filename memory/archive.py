"""Everything that was ever said, searchable.

long_term.json holds chosen facts and recent_context.json the last few turns.
Whatever fell between the two used to be gone. Here every turn is kept, one
encrypted row each, and searched locally: no model, no network.

Search works across scripts. Speech arrives in Bengali letters one day and Latin
letters the next, so each word is also indexed by its consonants: কবিতা, kobita
and Kabita all become "kbt".
"""
from __future__ import annotations

import math
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta

from memory import memory_manager as mm

MAX_TURNS = 60_000
_lock = threading.RLock()
_db: sqlite3.Connection | None = None
_db_path = None
_rows: list[tuple[int, float, str, str]] = []        # id, time, role, text
_terms: list[Counter] = []

_STOP = set("the a an is are was were be to of in on at for and or it its this that you i "
            "me my we he she they do did does what when where who which how about can "
            "could would will please tell remember said say jarvis ami tumi amar tomar "
            "amake tomake ki ki? ta te er ke e o ar na ha je jonno koro kore bolo chilo ache "
            "আমি তুমি আমার তোমার আমাকে তোমাকে কি কী টা তে এর কে ও আর না যে জন্য করো করে বলো "
            "ছিল আছে এই সেই".split())
_BN = {"ক": "k", "খ": "k", "গ": "g", "ঘ": "g", "ঙ": "n", "ং": "n", "চ": "k", "ছ": "k",
       "জ": "j", "ঝ": "j", "য": "j", "ঞ": "n", "ট": "t", "ঠ": "t", "ড": "d", "ঢ": "d",
       "ণ": "n", "ত": "t", "ৎ": "t", "থ": "t", "দ": "d", "ধ": "d", "ন": "n", "প": "p",
       "ফ": "f", "ব": "b", "ভ": "b", "ম": "m", "র": "r", "ল": "l", "শ": "s", "ষ": "s",
       "স": "s", "হ": "h", "ড়": "r", "ঢ়": "r", "য়": ""}


def skeleton(word: str) -> str:
    """The consonants of a word in one alphabet, or '' when too little is left."""
    word = unicodedata.normalize("NFC", word.lower())
    if any("\u0980" <= c <= "\u09ff" for c in word):
        word = word.replace("ড\u09bc", "ড়").replace("ঢ\u09bc", "ঢ়").replace("য\u09bc", "য়")
        out = "".join(_BN.get(c, "") for c in word)
    else:
        for a, b in (("chh", "k"), ("ch", "k"), ("c", "k"), ("sh", "s"), ("ph", "f"), ("bh", "b"),
                     ("kh", "k"), ("gh", "g"), ("th", "t"), ("dh", "d"), ("jh", "j"),
                     ("x", "ks"), ("q", "k"), ("z", "j"), ("v", "b"),
                     ("w", "")):
            word = word.replace(a, b)
        out = re.sub(r"[^bdfghjklmnprst]", "", word)
    out = re.sub(r"(.)\1+", r"\1", out)
    return out if len(out) >= 2 else ""


def terms(text: str) -> Counter:
    got: Counter = Counter()
    for w in re.findall(r"[\w\u0980-\u09ff]+", str(text).lower()):
        if len(w) < 2 or w in _STOP:
            continue
        got[w] += 1
        s = skeleton(w)
        if s:
            got["~" + s] += 1
    return got


def _bm25(query: str, docs: list[Counter]) -> dict[int, float]:
    q = terms(query)
    if not q or not docs:
        return {}
    seen: Counter = Counter()
    for d in docs:
        seen.update(t for t in q if t in d)
    average = sum(sum(d.values()) for d in docs) / len(docs) or 1.0
    out = {}
    for i, d in enumerate(docs):
        score, size = 0.0, sum(d.values())
        for t in q:
            if t in d:
                idf = math.log(1 + (len(docs) - seen[t] + 0.5) / (seen[t] + 0.5))
                weight = 1.0 if t[0] != "~" else 0.6 if len(t) > 3 else 0.25  # sound-alike
                score += weight * idf * d[t] * 2.2 / (
                    d[t] + 1.2 * (0.25 + 0.75 * size / average))
        if score > 0:
            out[i] = score
    return out


def rank(query: str, texts: list[str]) -> dict[int, float]:
    return _bm25(query, [terms(t) for t in texts])


# ── Store ───────────────────────────────────────────────────────────────────

def _seal(text: str) -> bytes:
    blob = text.encode("utf-8")
    try:
        from core import secrets
        return secrets.encrypt_bytes(blob) or blob
    except Exception:
        return blob


def _unseal(blob: bytes) -> str | None:
    from core import secrets
    if secrets.is_encrypted(blob):
        blob = secrets.decrypt_bytes(blob)
    return blob.decode("utf-8", "replace") if blob is not None else None


def _open() -> sqlite3.Connection:
    """Opened next to long_term.json, so tests never touch the real one."""
    global _db, _db_path
    path = mm.RECENT_CONTEXT_PATH.with_name("archive.sqlite")
    if _db is None or _db_path != path:
        path.parent.mkdir(parents=True, exist_ok=True)
        _db, _db_path = sqlite3.connect(path, check_same_thread=False), path
        _db.execute("PRAGMA journal_mode=WAL")
        _db.execute("CREATE TABLE IF NOT EXISTS turns "
                    "(id INTEGER PRIMARY KEY, ts REAL NOT NULL, role TEXT, body BLOB)")
        _db.commit()
        _rows.clear()
        _terms.clear()
        if not _db.execute("SELECT 1 FROM turns LIMIT 1").fetchone():
            _db.executemany(             # first start: keep what is still in the tail
                "INSERT INTO turns(ts, role, body) VALUES(?,?,?)",
                [(float(t.get("ts") or 0), t["role"], _seal(t["text"]))
                 for t in mm.load_recent_turns()])
            _db.commit()
        for i, ts, role, body in _db.execute(
                "SELECT id, ts, role, body FROM turns ORDER BY ts, id"):
            text = _unseal(body)
            if text:                     # unreadable rows stay on disk, unindexed
                _rows.append((i, ts, role, text))
                _terms.append(terms(text))
    return _db


def append(role: str, text: str, ts: float | None = None) -> None:
    text = " ".join(str(text or "").split())[:4000]
    if not text:
        return
    ts = time.time() if ts is None else ts
    with _lock:
        db = _open()
        cur = db.execute("INSERT INTO turns(ts, role, body) VALUES(?,?,?)",
                         (ts, role, _seal(text)))
        db.commit()
        _rows.append((cur.lastrowid, ts, role, text))
        _terms.append(terms(text))
        if len(_rows) > MAX_TURNS:
            old = [r[0] for r in _rows[:1000]]
            db.execute(f"DELETE FROM turns WHERE id IN ({','.join('?' * len(old))})", old)
            db.commit()
            del _rows[:1000], _terms[:1000]


def _show(row) -> dict:
    return {"id": row[0], "ts": row[1], "text": row[3],
            "when": datetime.fromtimestamp(row[1]).strftime("%Y-%m-%d %H:%M"),
            "who": "User" if row[2] == "user" else "JARVIS"}


def search(query: str, limit: int = 5, since: float = 0, until: float = 9e12) -> list[dict]:
    """Best matching turns, best first. What the user said counts more than what
    Jarvis answered, and newer counts slightly more than older."""
    with _lock:
        _open()
        # The question being asked right now must not come back as its own answer.
        fresh = time.time() - 60
        now, scored = time.time(), []
        for i, s in _bm25(query, _terms).items():
            _id, ts, role, _text = _rows[i]
            if since <= ts <= until and ts < fresh:
                age = max(0.0, now - ts) / 86400
                scored.append((s * (1.25 if role == "user" else 1.0)
                               * (0.7 + 0.3 / (1 + age / 30)), i))
        scored.sort(reverse=True)
        best = scored[0][0] if scored else 0
        return [_show(_rows[i]) for s, i in scored[:limit] if s >= best * 0.35]


def day(date: str, limit: int = 60) -> list[dict]:
    """What was said on one day, in order. `date` is YYYY-MM-DD."""
    start = datetime.strptime(date, "%Y-%m-%d")
    lo, hi = start.timestamp(), (start + timedelta(days=1)).timestamp()
    with _lock:
        _open()
        return [_show(r) for r in _rows if lo <= r[1] < hi][-limit:]


def names(query: str):
    """Matches the words themselves, with a possessive or case ending, and not
    a longer word around them: forgetting "cat" leaves "application" alone."""
    words = r"\s+".join(re.escape(w) for w in query.lower().split())
    letter = r"[\w\u0980-\u09ff]"
    return re.compile(rf"(?<!{letter}){words}(?:['’]?s|er|r|ke|te|ra|der|ের|র|কে|তে|রা|দের)?"
                      rf"(?!{letter})", re.I)


def forget(query: str = "", ids: list[int] | None = None) -> int:
    """Remove turns that contain the exact words, or the given ids."""
    want = " ".join(query.lower().split())
    hit = names(want) if want else None
    if not want and not ids:
        return 0
    with _lock:
        db = _open()
        drop = {r[0] for r in _rows
                if (hit and hit.search(r[3])) or (ids and r[0] in ids)}
        db.executemany("DELETE FROM turns WHERE id = ?", [(i,) for i in drop])
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        keep = [(r, t) for r, t in zip(_rows, _terms) if r[0] not in drop]
        _rows[:], _terms[:] = [k[0] for k in keep], [k[1] for k in keep]
        return len(drop)


def stats() -> dict:
    with _lock:
        _open()
        return {"turns": len(_rows), "since": _show(_rows[0])["when"] if _rows else ""}
