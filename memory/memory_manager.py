import json
import os
import re
import shutil
import time
from datetime import datetime
from threading import RLock
from pathlib import Path
import sys


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR         = get_base_dir()
MEMORY_PATH      = BASE_DIR / "memory" / "long_term.json"
# Written next to long_term.json during the first encrypted save. Kept for a
# conservative TTL so a keychain lockout doesn't cost the user their memory —
# worst case they can copy it back to long_term.json by hand.
BACKUP_PATH      = BASE_DIR / "memory" / "long_term.plaintext.bak"
# The last good copy, refreshed before every save.
PREVIOUS_PATH    = BASE_DIR / "memory" / "long_term.previous.json"
_lock            = RLock()
MAX_VALUE_LENGTH = 500

# ── Why there are two very different numbers here ────────────────────────────
#
# There used to be one: MEMORY_MAX_CHARS = 2200, applied to the whole store. It
# was a *storage* limit, and it existed only because the entire memory was
# pasted into the system prompt on every connect — so growing the memory grew
# every single request. When it filled, _trim_to_limit() deleted the oldest
# entries and printed one line to a console nobody reads. A memory described as
# "deeply remembers projects, preferences and personal context" was in practice
# two pages long, and quietly forgot your sister's name after a few weeks.
#
# Storage and prompt budget are now separate concerns:
#
#   MEMORY_MAX_CHARS  — a runaway guard, not a feature limit. Nothing normal
#                       reaches it; a bug writing in a loop does.
#   PROMPT_CORE_CHARS — what actually rides in the system prompt every session.
#                       Smaller than the old whole-memory dump, so sessions
#                       start *faster* than before, not slower.
#
# Everything above the core stays on disk and is fetched on demand by the
# recall_memory tool — see search_memory() and format_memory_for_prompt().
MEMORY_MAX_CHARS  = 200_000
PROMPT_CORE_CHARS = 3600
PROMPT_INDEX_CHARS = 1000
# Budget for the lessons block injected into every prompt. Closes the reflection
# feedback loop: the daily reflection pass wrote `learned/<date>` entries but
# nothing ever read them back — lessons were orphaned. 700 chars holds roughly
# the 8-14 most recent bullets without dominating the system prompt.
PROMPT_LESSONS_CHARS = 700
PROMPT_LESSONS_MAX   = 12
# Most entries any one category may contribute to the core block, so a person
# with forty stored preferences still gets their sister into the prompt.
PROMPT_MAX_PER_CATEGORY = 14
# Recent session summaries + live conversation continuity. Previously session
# summaries were written to disk but never injected into the prompt, so every
# fresh session forgot what happened last time.
PROMPT_SESSIONS_CHARS = 1500
PROMPT_SESSIONS_MAX   = 5
RECENT_CONTEXT_PATH   = BASE_DIR / "memory" / "recent_context.json"
_RECENT_CONTEXT_MAX_TURNS = 30
_RECENT_CONTEXT_TURN_CHARS = 700

def _empty_memory() -> dict:
    return {
        "identity":      {},
        "preferences":   {},
        "projects":      {},
        "relationships": {},
        "wishes":        {},
        "notes":         {},
        "learned":       {},
    }

def _decode_memory_bytes(blob: bytes) -> dict | None:
    """Try encrypted-format first, then plaintext JSON. Returns None on both
    failing so the caller can fall back to the plaintext backup."""
    try:
        from core import secrets as _secrets  # lazy: avoids cycles at import time
        if _secrets.is_encrypted(blob):
            plain = _secrets.decrypt_bytes(blob)
            if plain is None:
                return None
            data = json.loads(plain.decode("utf-8"))
            return data if isinstance(data, dict) else None
    except Exception as e:
        print(f"[Memory] ⚠️ encrypted decode failed: {e}")
        return None
    try:
        data = json.loads(blob.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _sibling(path: Path, name: str) -> Path:
    """Tests and other profiles point MEMORY_PATH elsewhere; helpers follow it."""
    return MEMORY_PATH.with_name(path.name if not name else name)


def _read_store() -> tuple[dict | None, str]:
    """(memory, problem). A file that exists but cannot be read is a problem,
    never an empty memory: treating it as empty made the next save wipe it."""
    if not MEMORY_PATH.exists():
        previous = _sibling(PREVIOUS_PATH, "")
        if not previous.exists():
            return _empty_memory(), ""
    problem = ""
    for path in (MEMORY_PATH, _sibling(PREVIOUS_PATH, ""), BACKUP_PATH):
        try:
            data = _decode_memory_bytes(path.read_bytes()) if path.exists() else None
        except OSError as e:
            data, problem = None, str(e)
        if isinstance(data, dict):
            if path != MEMORY_PATH:
                print(f"[Memory] ⚠️ main file unreadable, using {path.name}")
            return {**_empty_memory(), **data}, ""
    return None, problem or "the memory file cannot be decoded"


def _locked() -> bool:
    """The memory is there but its key cannot be reached right now. Saving
    anything then would replace all of it with the little known in between."""
    try:
        from core import secrets as _secrets
        blob = MEMORY_PATH.read_bytes()
        return (_secrets.is_encrypted(blob) and _decode_memory_bytes(blob) is None
                and not _secrets.keychain_reachable())
    except (OSError, ImportError):
        return False


_waiting: list = []                  # changes to make once the memory opens again


def _change(fn):
    """Read, change and write as one step. `fn(memory)` returns whether anything
    changed. While the memory is locked the change waits instead."""
    with _lock:
        if _locked():
            _waiting.append(fn)
            print("[Memory] ⚠️ memory key not reachable; change kept until it is")
            if len(_waiting) == 1 and _trim_notifier:
                _trim_notifier("SYS: Memory is locked (keychain). New facts are kept and "
                               "saved as soon as it opens.")
            return load_memory()
        memory, _problem = _read_store()
        memory = memory if memory is not None else _empty_memory()
        changed = _recover(memory)
        for waiting in _waiting:
            changed = waiting(memory) or changed
        changed = fn(memory) or changed
        if changed:
            save_memory(memory)
        _waiting.clear()
        return memory


def _recover(memory: dict) -> bool:
    """Bring back facts from copies that could not be read when they were set
    aside. What is known now wins."""
    changed = False
    for path in sorted(MEMORY_PATH.parent.glob("long_term.unreadable-*.json")):
        try:
            old = _decode_memory_bytes(path.read_bytes())
        except OSError:
            continue
        if old is None:
            continue
        for cat, items in old.items():
            if isinstance(items, dict):
                mine = memory.setdefault(cat, {})
                for key, entry in items.items():
                    if isinstance(mine, dict) and key not in mine:
                        mine[key], changed = entry, True
            elif cat == "sessions" and isinstance(items, list):
                now = memory.get("sessions") or []
                extra = [s for s in items if s not in now]
                memory["sessions"], changed = (extra + now)[-_SESSION_MAX:], True
        os.replace(path, path.with_name(path.name.replace("unreadable", "recovered")))
    return changed


def load_memory() -> dict:
    with _lock:
        data, problem = _read_store()
    if data is None:
        print(f"[Memory] ⚠️ Load error: {problem}")
        return _empty_memory()
    return data


def _write_atomic(path: Path, blob: bytes) -> None:
    """A crash or a full disk leaves the old file whole, not half a new one."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def _all_entries(memory: dict) -> list[tuple]:
    entries = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append((cat, key, entry))
    return entries


# Set by main.py so a trim can reach the activity log. Deleting something a
# person told you and mentioning it only on stdout is how a memory loses trust.
_trim_notifier = None


def set_trim_notifier(fn) -> None:
    """Register a callable(str) that surfaces trims to the user."""
    global _trim_notifier
    _trim_notifier = fn


# Importance weights for trim scoring. Higher = harder to forget. Identity is
# given an outsized weight because losing someone's name is a trust-breaker —
# the trim loop also refuses to drop identity entries unless nothing else
# remains, which rarely happens before the 200 KB runaway guard trips. Learned
# lessons sit above notes because the reflection pass already filtered them.
_CATEGORY_WEIGHT = {
    "identity":      5.0,
    "relationships": 3.0,
    "projects":      3.0,
    "preferences":   2.0,
    "wishes":        2.0,
    "learned":       2.0,
    "notes":         1.0,
    "sessions":      0.5,
}

# Recency half-life in days: a 30-day-old entry is worth half a same-day one,
# a 60-day-old a quarter, and so on. This is why a fresh "notes" entry can
# outrank a stale "preferences" one — both freshness and category matter.
_RECENCY_HALFLIFE_DAYS = 30.0


def _days_ago(updated: str) -> float:
    if not updated:
        return 999.0
    try:
        d = datetime.strptime(updated, "%Y-%m-%d")
    except Exception:
        return 999.0
    delta = datetime.now() - d
    return max(0.0, delta.days + delta.seconds / 86400.0)


def _trim_score(cat: str, entry: dict) -> float:
    """Higher score = more important = less likely to be dropped.

    Pure chronological trim was flagged by the audit: it would drop a
    permanent fact like 'sister_name' before a transient 'notes' entry that
    happened to be newer. Scoring blends category weight with recency so the
    categories that actually matter in conversation are protected."""
    updated = entry.get("updated", "") if isinstance(entry, dict) else ""
    days = _days_ago(updated)
    recency = 1.0 / (1.0 + days / _RECENCY_HALFLIFE_DAYS)
    weight = _CATEGORY_WEIGHT.get(cat, 1.0)
    return weight * recency


def _trim_to_limit(memory: dict) -> dict:
    if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
        return memory
    entries = _all_entries(memory)
    # Two-pass drop: non-identity entries first (ascending by score, so the
    # cheapest ones leave), identity only if the runaway guard is still tripped
    # afterwards. A memory that has filled with 200 KB of bugged writes should
    # not drop the user's name before the garbage it is being drowned in.
    non_identity = [t for t in entries if t[0] != "identity"]
    non_identity.sort(key=lambda t: _trim_score(t[0], t[2]))
    identity = [t for t in entries if t[0] == "identity"]
    identity.sort(key=lambda t: _trim_score(t[0], t[2]))
    ordered = non_identity + identity

    dropped: list[str] = []
    for cat, key, _ in ordered:
        if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
            break
        del memory[cat][key]
        dropped.append(f"{cat}/{key}")
        print(f"[Memory] 🗑️  Trimmed {cat}/{key}")
    if dropped and _trim_notifier:
        try:
            _trim_notifier(
                f"SYS: Memory full — forgot {len(dropped)} lowest-value entries "
                f"({', '.join(dropped[:3])}{'…' if len(dropped) > 3 else ''})"
            )
        except Exception:
            pass
    return memory

def save_memory(memory: dict) -> None:
    if not isinstance(memory, dict):
        return
    memory = _trim_to_limit(memory)
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    plaintext = json.dumps(memory, indent=2, ensure_ascii=False).encode("utf-8")
    ciphertext: bytes | None = None
    try:
        from core import secrets as _secrets
        if _secrets.encryption_available():
            ciphertext = _secrets.encrypt_bytes(plaintext)
    except Exception as e:
        print(f"[Memory] ⚠️ encryption check failed: {e}")
        ciphertext = None
    with _lock:
        if ciphertext is not None:
            # First time we write encrypted output: preserve a plaintext snapshot
            # so a keychain lockout is recoverable. Subsequent saves overwrite
            # just the ciphertext file — we are NOT fanning out plaintext on
            # every save.
            if not BACKUP_PATH.exists() and MEMORY_PATH.exists():
                try:
                    existing = MEMORY_PATH.read_bytes()
                    # Only snapshot genuinely plaintext input, never an older
                    # ciphertext (would double-encrypt the recovery path).
                    try:
                        from core import secrets as _s2
                        is_enc = _s2.is_encrypted(existing)
                    except Exception:
                        is_enc = existing.startswith(b"@fernet:")
                    if not is_enc:
                        BACKUP_PATH.write_bytes(existing)
                except Exception as e:
                    print(f"[Memory] ⚠️ backup snapshot failed: {e}")
        if _locked():
            print("[Memory] ⚠️ not saved: the memory key is not reachable")
            return
        if MEMORY_PATH.exists():
            if _decode_memory_bytes(MEMORY_PATH.read_bytes()) is not None:
                shutil.copy2(MEMORY_PATH, _sibling(PREVIOUS_PATH, ""))
            else:
                # Unreadable now does not mean worthless: keep it for recovery.
                shutil.copy2(MEMORY_PATH, _sibling(
                    MEMORY_PATH, f"long_term.unreadable-{int(time.time())}.json"))
        _write_atomic(MEMORY_PATH, ciphertext if ciphertext is not None else plaintext)


def _truncate_value(val: str) -> str:
    if isinstance(val, str) and len(val) > MAX_VALUE_LENGTH:
        return val[:MAX_VALUE_LENGTH].rstrip() + "…"
    return val


def _normalize_for_dedup(val: str) -> str:
    """Case-fold + collapse whitespace so trivial variants of the same answer
    collide. Punctuation is kept because "blue, please" and "blue" are
    legitimately different."""
    return " ".join(str(val).strip().casefold().split())


def _same_topic(a: str, b: str) -> bool:
    """"color" and "favorite_color" are one fact; "home_city" and "office" are
    two, even when both are Dhaka."""
    a, b = set(str(a).lower().split("_")), set(str(b).lower().split("_"))
    return a <= b or b <= a


def _sibling_has_value(siblings: dict, normalized: str,
                       excluded_key: str | None = None) -> str | None:
    """Return the name of a sibling leaf already holding the same normalized
    value, or None. Used by _recursive_update to drop writes that would create
    a duplicate record under a different key within the same category."""
    for k, v in siblings.items():
        if k == excluded_key or not _same_topic(k, excluded_key or k):
            continue
        if not isinstance(v, dict):
            continue
        existing = v.get("value")
        if existing is None:
            continue
        if _normalize_for_dedup(existing) == normalized:
            return k
    return None


def _recursive_update(target: dict, updates: dict) -> bool:
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, dict) and "value" not in value:
            if key not in target or not isinstance(target[key], dict):
                target[key] = {}
                changed = True
            if _recursive_update(target[key], value):
                changed = True
        else:
            new_val  = _truncate_value(str(value["value"] if isinstance(value, dict) else value))
            existing = target.get(key, {})
            if isinstance(existing, dict) and existing.get("value") == new_val:
                continue   # exact same key+value already present; no-op.
            # Duplicate-across-keys check: if another sibling leaf already
            # stores the same normalized value, drop the write so the memory
            # does not accumulate parallel aliases ("favorite_color":"blue"
            # and "color":"blue"). The original key wins — timestamps are
            # not refreshed to avoid a write amplification loop.
            normalized = _normalize_for_dedup(new_val)
            dup = _sibling_has_value(target, normalized, excluded_key=key)
            if dup is not None:
                print(f"[Memory] ↷ duplicate skipped: {key}={new_val!r} already under {dup!r}")
                continue
            today = datetime.now().strftime("%Y-%m-%d")
            entry = {"value": new_val, "updated": today}
            if isinstance(existing, dict) and existing.get("value"):
                # A changed fact keeps its past, so "where did I live before?"
                # still has an answer.
                entry["was"] = ([{"value": existing["value"], "until": today}]
                                + list(existing.get("was") or []))[:5]
            target[key] = entry
            changed = True
    return changed


def update_memory(memory_update: dict) -> dict:
    if not isinstance(memory_update, dict) or not memory_update:
        return load_memory()
    return _change(lambda memory: _recursive_update(memory, memory_update))

def _entry_value(entry) -> str:
    """Accept both the {'value': ..., 'updated': ...} shape and a bare string,
    because early versions of the store wrote plain strings."""
    if isinstance(entry, dict):
        return str(entry.get("value", "") or "").strip()
    return str(entry or "").strip()


def _pretty(key: str) -> str:
    return key.replace("_", " ").strip()


# Identity is always in the prompt; these categories compete for the remaining
# budget by recency.
_CATEGORY_LABELS = {
    "preferences":   "Preferences",
    "projects":      "Active projects / goals",
    "relationships": "People in their life",
    "wishes":        "Wishes / plans",
    "notes":         "Notes",
}

_IDENTITY_FIELDS = ["name", "age", "birthday", "city", "job",
                    "language", "school", "nationality"]


def _collect_lessons(memory: dict | None) -> list[str]:
    """Flatten memory['learned'] into a newest-first list of lesson bullets.

    Each daily entry stores multiple lessons joined with '•' bullets (see
    core/reflection._write_lessons). We split them back out and keep insertion
    order within a day, with newer days first.
    """
    if not memory:
        return []
    learned = memory.get("learned") or {}
    if not isinstance(learned, dict) or not learned:
        return []
    # Sort days newest first. Days are ISO dates, so lexicographic == chronological.
    days = sorted(learned.keys(), reverse=True)
    out: list[str] = []
    for day in days:
        entry = learned[day]
        if not isinstance(entry, dict):
            continue
        value = str(entry.get("value", "") or "").strip()
        if not value:
            continue
        for line in value.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("•"):
                line = line[1:].strip()
            if line:
                out.append(line)
        if len(out) >= PROMPT_LESSONS_MAX * 2:
            break
    return out


def format_memory_for_prompt(memory: dict | None) -> str:
    """Build the memory block that goes into the system prompt.

    This used to dump everything. It now sends three things:

      1. IDENTITY  - always, in full. It is small, and it is wrong for the
         assistant to have to look up your name.
      2. RECENT    - the most recently updated entries from every other
         category, up to PROMPT_CORE_CHARS. Recency is the cheapest useful
         relevance signal available without embeddings.
      3. AN INDEX  - the *keys* of everything else, values omitted.

    Point 3 is what makes recall work at all. A model cannot decide to look
    something up if it does not know the thing exists: with only points 1 and 2,
    "who is Ayse?" would get "I don't know" while ayse_sister sat on disk
    unread. The index costs a few hundred characters and turns recall from a
    gamble into a lookup.

    Net effect on latency: this block is SMALLER than the old full dump, so
    every session connects with fewer tokens. Occasionally the model spends one
    extra round trip on recall_memory - covered by the acknowledgment it
    already speaks before any slow step."""
    if not memory:
        return ""

    core_lines: list[str] = []

    # 1. Identity - always, in full
    identity = memory.get("identity", {}) or {}
    for field in _IDENTITY_FIELDS:
        val = _entry_value(identity.get(field))
        if not val:
            continue
        if field == "language":
            # Labelled as an observation, not a setting. A bare "Language:
            # English" line written months ago reads like a standing order and
            # was one of the reasons a Turkish question came back in English.
            core_lines.append(
                f"Has spoken to you in: {val} (an observation about the past — "
                f"always answer in the language of their CURRENT message)")
        else:
            core_lines.append(f"{field.title()}: {val}")
    for key, entry in identity.items():
        if key in _IDENTITY_FIELDS:
            continue
        val = _entry_value(entry)
        if val:
            core_lines.append(f"{_pretty(key).title()}: {val}")

    # 2. Everything else, most recently updated first
    rest: list[tuple[str, str, str, str]] = []   # (updated, cat, key, value)
    for cat in _CATEGORY_LABELS:
        for key, entry in (memory.get(cat, {}) or {}).items():
            val = _entry_value(entry)
            if not val:
                continue
            updated = (entry.get("updated", "") if isinstance(entry, dict) else "") or "0000-00-00"
            rest.append((updated, cat, key, val))
    rest.sort(key=lambda t: t[0], reverse=True)

    used    = sum(len(l) + 1 for l in core_lines)
    shown: dict[str, list[str]] = {}
    overflow: dict[str, list[str]] = {}

    # Recency decides order, but no single category may take the whole budget.
    # Without the cap, someone with forty stored preferences gets a prompt that
    # is forty preferences and not one person's name — the categories that
    # matter most in conversation are also the ones that change least often, so
    # pure recency systematically buries them.
    per_cat_used: dict[str, int] = {}
    for _updated, cat, key, val in rest:
        line = f"  - {_pretty(key).title()}: {val}"
        if (per_cat_used.get(cat, 0) < PROMPT_MAX_PER_CATEGORY
                and used + len(line) + 1 <= PROMPT_CORE_CHARS):
            shown.setdefault(cat, []).append(line)
            per_cat_used[cat] = per_cat_used.get(cat, 0) + 1
            used += len(line) + 1
        else:
            overflow.setdefault(cat, []).append(_pretty(key))

    # The index is a table of contents, so it is interleaved across categories
    # rather than continuing in recency order. Sorted by recency it would list
    # twenty-four preferences before the first relationship, and the one entry
    # the index exists for — the old fact the model has no other way to know
    # about — would fall off the end.
    indexed: list[str] = []
    if overflow:
        cats  = [c for c in _CATEGORY_LABELS if overflow.get(c)]
        cursor = {c: 0 for c in cats}
        while cats:
            for cat in list(cats):
                i = cursor[cat]
                if i >= len(overflow[cat]):
                    cats.remove(cat)
                    continue
                indexed.append(overflow[cat][i])
                cursor[cat] = i + 1

    for cat, label in _CATEGORY_LABELS.items():
        if shown.get(cat):
            core_lines.append("")
            core_lines.append(f"{label}:")
            core_lines.extend(shown[cat])

    if not core_lines and not indexed:
        return ""

    out = [
        "[WHAT YOU KNOW ABOUT THIS PERSON — use naturally, never recite like a list]",
        *core_lines,
    ]

    # 3. The index of what is on disk but not in this prompt
    if indexed:
        budget, names = PROMPT_INDEX_CHARS, []
        for n in indexed:
            if budget - len(n) - 2 < 0:
                break
            names.append(n)
            budget -= len(n) + 2
        if names:
            out.append("")
            out.append(
                "[ALSO REMEMBERED — values not shown here. Call recall_memory "
                "with a keyword to read any of these before saying you do not know]"
            )
            out.append(", ".join(names)
                       + (f" (+{len(indexed) - len(names)} more)"
                          if len(indexed) > len(names) else ""))

    # 4. Previous session summaries — what the two of you actually did last
    # time. These used to be written to disk and then never read back.
    sessions = memory.get("sessions", [])
    if isinstance(sessions, list) and sessions:
        budget = PROMPT_SESSIONS_CHARS
        kept_sessions: list[str] = []
        for sess in reversed(sessions):
            if len(kept_sessions) >= PROMPT_SESSIONS_MAX:
                break
            if not isinstance(sess, dict):
                continue
            summary = str(sess.get("summary") or "").strip()
            if not summary:
                continue
            date = str(sess.get("date") or "").strip()
            line = f"• {date + ': ' if date else ''}{summary}"
            if len(line) > budget:
                if kept_sessions:
                    break
                line = line[:max(40, budget - 1)].rstrip() + "…"
            kept_sessions.append(line)
            budget -= len(line) + 1
        if kept_sessions:
            out.append("")
            out.append(
                "[RECENT SESSIONS — continuity from your previous conversations "
                "with this person]"
            )
            out.extend(kept_sessions)

    # 5. Lessons distilled by the daily reflection pass — things that went
    # wrong, things that worked, user corrections. Previously these were
    # written to disk but never read; this block closes the feedback loop.
    lessons = _collect_lessons(memory)
    if lessons:
        budget   = PROMPT_LESSONS_CHARS
        kept: list[str] = []
        for ls in lessons:
            if len(kept) >= PROMPT_LESSONS_MAX:
                break
            line = f"• {ls}"
            if budget - len(line) - 1 < 0:
                break
            kept.append(line)
            budget -= len(line) + 1
        if kept:
            out.append("")
            out.append(
                "[LESSONS FROM PAST SESSIONS — apply these quietly; do not "
                "recite them. Newest first]"
            )
            out.extend(kept)

    return "\n".join(out) + "\n"


# ── Recall ────────────────────────────────────────────────────────────────────

def _score(query_words: list[str], cat: str, key: str, value: str) -> int:
    """Cheap lexical relevance. No embeddings, no network, no model call - this
    runs in well under a millisecond, which is the entire point: recall must
    cost one model round trip, never two."""
    hay_key = _pretty(key).lower()
    hay_val = value.lower()
    score   = 0
    for w in query_words:
        if not w:
            continue
        if w == hay_key:
            score += 10
        elif w in hay_key:
            score += 6
        if w in hay_val:
            score += 3
        if w in cat:
            score += 1
    return score


def _all_facts(memory: dict) -> list[tuple[str, str, str]]:
    rows = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue                     # sessions are a list, handled below
        for key, entry in items.items():
            val = _entry_value(entry)
            if val:
                was = entry.get("was") if isinstance(entry, dict) else None
                if was:
                    val += " (before: " + "; ".join(
                        f"{w.get('value')} until {w.get('until')}" for w in was[:3]) + ")"
                rows.append((cat, key, val))
    sessions = memory.get("sessions", [])
    for n, sess in enumerate(sessions if isinstance(sessions, list) else []):
        summary = str(sess.get("summary") or "").strip() if isinstance(sess, dict) else ""
        if summary:
            rows.append(("sessions", str(sess.get("date") or f"session_{n + 1}"), summary))
    return rows


def search_memory(query: str, limit: int = 8) -> str:
    """Find stored facts and past conversation matching `query`. Backs the
    recall_memory tool. Works across scripts and small spelling differences.

    An empty query is treated as "show me everything you know", capped - the
    model asks that when the user says "what do you remember about me?"."""
    from memory import archive
    facts = _all_facts(load_memory())
    if not (query or "").strip():
        rows = facts
    else:
        words = [w for w in re.split(r"[^\w]+", query.lower()) if len(w) > 1]
        fuzzy = archive.rank(query, [f"{_pretty(k)} {_pretty(k)} {c} {v}" for c, k, v in facts])
        scored = [(_score(words, c, k, v) + fuzzy.get(i, 0.0), (c, k, v))
                  for i, (c, k, v) in enumerate(facts)]
        rows = [r for s, r in sorted(scored, key=lambda t: (-t[0], t[1][1])) if s > 0]
    limit = max(1, limit)
    lines = [f"{cat}/{_pretty(key)}: {val}" for cat, key, val in rows[:limit]]
    talk = archive.search(query, 5) if (query or "").strip() else []
    if not lines and not talk:
        return (f"Nothing stored about '{query}'." if query
                else "I have not stored anything about this person yet.")
    out = []
    if lines:
        out.append(f"Stored facts matching '{query}':" if query
                   else "Everything currently stored:")
        out += lines
        if len(rows) > limit:
            out.append(f"(+{len(rows) - limit} more — search with a narrower keyword)")
    if talk:
        out.append("From past conversations:")
        out += [f"{t['when']} {t['who']}: {t['text'][:260]}" for t in talk]
    return "\n".join(out)


def all_entries_for_ui() -> list[dict]:
    """Flat list for the memory panel: what JARVIS knows, and when it learned it.
    Sorted newest first so the panel opens on what changed most recently."""
    memory = load_memory()
    rows = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            val = _entry_value(entry)
            if not val:
                continue
            rows.append({
                "category": cat,
                "key":      key,
                "value":    val,
                "updated":  (entry.get("updated", "") if isinstance(entry, dict) else ""),
            })
    rows.sort(key=lambda r: (r["updated"] or "0000-00-00"), reverse=True)
    return rows

def remember(key: str, value: str, category: str = "notes") -> str:
    valid = {"identity", "preferences", "projects", "relationships", "wishes", "notes"}
    if category not in valid:
        category = "notes"
    update_memory({category: {key: {"value": value}}})
    return f"Remembered: {category}/{key} = {value}"


def forget(key: str, category: str = "notes") -> str:
    try:                             # or meaning-based recall would bring it back
        from core import vectors
        vectors.remove("memory", f"{category}/{key}")
    except Exception:
        pass
    gone = []

    def drop(memory: dict) -> bool:
        cat = memory.get(category)
        if isinstance(cat, dict) and key in cat:
            del cat[key]
            gone.append(key)
            return True
        return False
    _change(drop)
    if _locked():
        return f"Not yet forgotten: {category}/{key}; the memory is locked right now"
    return f"Forgotten: {category}/{key}" if gone else f"Not found: {category}/{key}"


forget_memory = forget


def forget_words(query: str) -> tuple[int, bool]:
    """Erase every fact, session summary and recent turn that holds these words.
    (how many, whether the store could be changed at all)."""
    from memory.archive import names
    hit, gone = names(query), []

    def drop(memory: dict) -> bool:
        gone.clear()
        for cat, items in memory.items():
            if isinstance(items, dict):
                for key in [k for k, v in items.items()
                            if hit.search(json.dumps(v, ensure_ascii=False))
                            or hit.search(str(k).replace("_", " "))]:
                    del items[key]
                    gone.append((cat, key))
            elif isinstance(items, list):
                left = [s for s in items if not hit.search(json.dumps(s, ensure_ascii=False))]
                gone.extend((cat, "") for _ in range(len(items) - len(left)))
                items[:] = left
        return bool(gone)
    with _lock:
        if _locked():
            return 0, False
        _change(drop)
        turns = load_recent_turns()
        left = [t for t in turns if not hit.search(t["text"])]
        if len(left) != len(turns):
            _write_private_json(RECENT_CONTEXT_PATH, {"turns": left, "updated_at": time.time()})
        if gone:                     # the older copy still holds what was erased
            _sibling(PREVIOUS_PATH, "").unlink(missing_ok=True)
    try:                             # or meaning-based recall would bring it back
        from core import vectors
        for cat, key in gone:
            if key:
                vectors.remove("memory", f"{cat}/{key}")
    except Exception as e:
        print(f"[Memory] ⚠️ vector note: {e}")
    return len(gone), True


# ── Session memory ─────────────────────────────────────────────────────────────

_SESSION_MAX = 90   # the prompt shows the last few; recall searches all of them


def save_session_summary(summary: str, language: str = "") -> None:
    """Append a short session summary to long_term.json['sessions']."""
    summary = (summary or "").strip()
    if not summary:
        return
    entry: dict = {
        "date":    datetime.now().strftime("%Y-%m-%d"),
        "summary": summary[:500],
    }
    if language:
        entry["language"] = language

    def add(memory: dict) -> bool:
        sessions = memory.get("sessions")
        memory["sessions"] = ((sessions if isinstance(sessions, list) else [])
                              + [entry])[-_SESSION_MAX:]
        return True
    _change(add)
    print(f"[Memory] 📝 Session saved ({entry['date']}): {summary[:60]}…")


def pop_last_session() -> dict | None:
    """
    Return AND remove the most recent session entry.
    Calling this consumes the entry so it is never repeated in future briefings.
    """
    if not MEMORY_PATH.exists():
        return None
    try:
        taken = []

        def pop(memory: dict) -> bool:
            sessions = memory.get("sessions")
            if isinstance(sessions, list) and sessions:
                taken.append(sessions.pop())
            return bool(taken)
        if _locked():
            return None
        _change(pop)
        return taken[-1] if taken else None
    except Exception as e:
        print(f"[Memory] ⚠️ pop_last_session error: {e}")
        return None


# ── Recent conversation continuity ────────────────────────────────────────────
#
# The Live session keeps its own short-term context, but a fresh launch or a
# dropped connection used to forget the last few exchanges entirely. These
# helpers persist a small tail of the conversation (encrypted when at-rest
# encryption is available) and format it for the system prompt so JARVIS can
# continue naturally without the user repeating themselves.

def _read_private_json(path: Path) -> dict | None:
    try:
        if not path.exists():
            return None
        blob = path.read_bytes()
        try:
            from core import secrets as _secrets
            if _secrets.is_encrypted(blob):
                plain = _secrets.decrypt_bytes(blob)
                if plain is None:
                    return None
                data = json.loads(plain.decode("utf-8"))
                return data if isinstance(data, dict) else None
        except Exception:
            pass
        data = json.loads(blob.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_private_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        plaintext = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        ciphertext: bytes | None = None
        try:
            from core import secrets as _secrets
            if _secrets.encryption_available():
                ciphertext = _secrets.encrypt_bytes(plaintext)
        except Exception:
            ciphertext = None
        if ciphertext is None and path.exists() and path.read_bytes().startswith(b"@fernet:"):
            return                   # locked: never put readable text over a sealed file
        _write_atomic(path, ciphertext if ciphertext is not None else plaintext)
    except Exception as e:
        print(f"[Memory] ⚠️ Recent context save failed: {e}")


def load_recent_turns() -> list[dict]:
    """Return persisted recent conversation turns (oldest first)."""
    with _lock:
        data = _read_private_json(RECENT_CONTEXT_PATH) or {}
    raw = data.get("turns") if isinstance(data, dict) else []
    out: list[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").lower().strip()
            text = str(item.get("text") or "").strip()
            if role not in ("user", "assistant") or not text:
                continue
            out.append({
                "role": role,
                "text": text[:_RECENT_CONTEXT_TURN_CHARS],
                "ts":   item.get("ts", 0),
            })
    return out[-_RECENT_CONTEXT_MAX_TURNS:]


def append_recent_turn(role: str, text: str) -> None:
    """Append one user/assistant turn to the persistent continuity tail."""
    role = "user" if str(role or "").lower().strip() == "user" else "assistant"
    text = str(text or "").strip()
    if not text:
        return
    text = text[:_RECENT_CONTEXT_TURN_CHARS]
    with _lock:
        _append_turn(role, text)


def _append_turn(role: str, text: str) -> None:
    turns = load_recent_turns()
    now = time.time()
    # Typed commands can also arrive back via input transcription; don't store
    # the same consecutive turn twice within a few seconds.
    if turns and turns[-1].get("role") == role:
        last_text = str(turns[-1].get("text") or "").strip()
        try:
            last_ts = float(turns[-1].get("ts") or 0.0)
        except (TypeError, ValueError):
            last_ts = 0.0
        if last_text == text and (now - last_ts) < 8.0:
            return
    turns.append({"role": role, "text": text, "ts": now})
    try:                             # the tail is short; the archive keeps it all
        from memory import archive
        archive.append(role, text, now)
    except Exception as e:
        print(f"[Memory] ⚠️ archive note: {e}")
    _write_private_json(RECENT_CONTEXT_PATH, {
        "turns": turns[-_RECENT_CONTEXT_MAX_TURNS:],
        "updated_at": now,
    })


def format_recent_context_for_prompt(turns: list[dict] | None = None,
                                     max_turns: int = 14,
                                     max_chars: int = 3200) -> str:
    """Render recent conversation turns as a compact system-prompt block."""
    if turns is None:
        turns = load_recent_turns()
    if not turns:
        return ""
    selected: list[str] = []
    used = 0
    for turn in reversed(turns[-max_turns:]):
        role = str(turn.get("role") or "").lower()
        text = " ".join(str(turn.get("text") or "").split())
        if not text:
            continue
        label = "User" if role == "user" else "JARVIS"
        line = f"{label}: {text[:500]}"
        if used + len(line) + 1 > max_chars:
            break
        selected.append(line)
        used += len(line) + 1
    if not selected:
        return ""
    selected.reverse()
    return (
        "[RECENT CONVERSATION — continuity from just before; use naturally, "
        "do not repeat it verbatim]\n"
        + "\n".join(selected) + "\n"
    )