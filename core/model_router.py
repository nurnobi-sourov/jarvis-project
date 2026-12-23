"""Model/API router (user approved free testing, 2026-12-23).

Routing by task difficulty / decision level, not one model for all:
  voice/fast  -> Gemini Flash Live (existing, unchanged)
  easy        -> Gemini flash-lite ladder (core.gemini FAST)
  hard plan / recovery / business decision
              -> stronger Gemini tier (HARD ladder, same key),
                 then optional free providers if keys are configured
  later       -> Claude / ChatGPT slots (disabled until keys+approval)

Optional providers are OpenAI-compatible chat APIs, enabled ONLY by
env vars the user sets himself (never asked in chat):
  OPENROUTER_API_KEY   -> https://openrouter.ai/api/v1
                          model env OPENROUTER_MODEL (default a :free one)
  NVIDIA_API_KEY       -> https://integrate.api.nvidia.com/v1
                          model env NVIDIA_MODEL
  ANTHROPIC_API_KEY / OPENAI_API_KEY -> slots exist, disabled by
  default (JARVIS_ENABLE_PAID_MODELS=1 to arm; user said free now).

Honest free limits: free tiers are rate-limited and can 429; every
provider gets a cooldown on 429/5xx and the chain falls through.
No provider is required — with no extra keys, Gemini alone works.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request

_HARD = re.compile(
    r"\b(business|agency|strategy|plan|research|report|proposal|"
    r"recover|failed|stuck|debug|architecture|decide|decision|"
    r"channel grow|outreach|client|budget|campaign|complex|"
    r"পরিকল্পনা|ব্যবসা|রিপোর্ট)\b", re.I)
_EASY = re.compile(
    r"^\s*(hello|hi|hey|হ্যালো|ki obostha|kemon acho|thanks|"
    r"dhonnobad|open|kholo|play|chalao|pause|stop|thamo)\b", re.I)

PROVIDERS = (
    # name, env key, base url, default model, free?
    ("openrouter", "OPENROUTER_API_KEY",
     "https://openrouter.ai/api/v1",
     "meta-llama/llama-3.3-70b-instruct:free", True),
    ("nvidia", "NVIDIA_API_KEY",
     "https://integrate.api.nvidia.com/v1",
     "meta/llama-3.3-70b-instruct", True),
    ("custom", "CUSTOM_API_KEY", "", "", True),
    ("claude", "ANTHROPIC_API_KEY", "", "claude-sonnet-4-5", False),
    ("chatgpt", "OPENAI_API_KEY",
     "https://api.openai.com/v1", "gpt-5-mini", False),
)

_cooldown: dict[str, float] = {}
_lock = threading.Lock()


def difficulty(goal: str, *, recovery: bool = False,
               steps: int = 0) -> str:
    """easy | standard | hard — decision level of the task."""
    g = goal or ""
    if recovery or steps >= 5 or len(g) > 220 or _HARD.search(g):
        return "hard"
    if len(g) <= 60 and _EASY.search(g):
        return "easy"
    return "standard"


def gemini_tier(level: str) -> str:
    return {"easy": "fast", "standard": "smart",
            "hard": "hard"}.get(level, "smart")


def _config_keys() -> dict:
    """Panel Settings -> config/api_keys.json (values never logged)."""
    try:
        from pathlib import Path
        p = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        return {
            "OPENROUTER_API_KEY": d.get("openrouter_api_key", ""),
            "NVIDIA_API_KEY": d.get("nvidia_api_key", ""),
            "ANTHROPIC_API_KEY": d.get("anthropic_api_key", ""),
            "OPENAI_API_KEY": d.get("openai_api_key", ""),
            "OPENROUTER_MODEL": d.get("openrouter_model", ""),
            "NVIDIA_MODEL": d.get("nvidia_model", ""),
            "CUSTOM_API_KEY": d.get("custom_api_key", ""),
            "CUSTOM_BASE_URL": d.get("custom_base_url", ""),
            "CUSTOM_MODEL": d.get("custom_model", ""),
        }
    except Exception:
        return {}


def provider_chain(level: str, env: dict | None = None) -> list[dict]:
    """Ordered providers to try. Gemini always first (key exists);
    free externals only for hard, only if their env key is set;
    paid slots only if explicitly armed."""
    env = {**_config_keys(), **os.environ} if env is None else env
    chain = [{"name": "gemini", "tier": gemini_tier(level),
              "free": True}]
    if level != "hard":
        return chain
    for name, key_env, base, model, free in PROVIDERS:
        if not env.get(key_env):
            continue
        if not free and env.get("JARVIS_ENABLE_PAID_MODELS") != "1":
            continue
        if name == "custom" and not env.get("CUSTOM_BASE_URL"):
            continue
        chain.append({
            "name": name,
            "base": env.get("CUSTOM_BASE_URL") if name == "custom" else base,
            "free": free,
            "model": env.get(f"{name.upper()}_MODEL") or model,
            "key_env": key_env})
    return chain


def _cooling(name: str) -> bool:
    with _lock:
        return _cooldown.get(name, 0) > time.monotonic()


def note_failure(name: str, err: str) -> None:
    low = (err or "").lower()
    secs = 300 if ("429" in low or "rate" in low or "quota" in low) \
        else 120 if ("503" in low or "504" in low) else 60
    if name == "gemini":
        # Gemini is the default provider for EVERY tier. Parking it for
        # five minutes on one transient error silently disables planning
        # for the whole session, so its cooldown stays short and the chain
        # falls through to the next provider immediately.
        secs = min(secs, 20)
    with _lock:
        _cooldown[name] = time.monotonic() + secs


def _openai_compat(p: dict, prompt: str, timeout_s: float) -> str:
    key = os.environ.get(p["key_env"], "") or _config_keys().get(p["key_env"], "")
    body = json.dumps({
        "model": p["model"],
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        p["base"].rstrip("/") + "/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        data = json.loads(r.read().decode())
    return data["choices"][0]["message"]["content"]


def call_text(prompt: str, goal: str = "", *, recovery: bool = False,
              steps: int = 0, timeout_s: float = 30.0,
              gemini_call=None) -> tuple[str, str]:
    """Try chain in order; return (text, provider_used).
    gemini_call(prompt, tier)->str injected to avoid import cycles;
    defaults to core.gemini.text."""
    level = difficulty(goal or prompt, recovery=recovery, steps=steps)
    last_err = ""
    for p in provider_chain(level):
        if _cooling(p["name"]):
            continue
        try:
            if p["name"] == "gemini":
                if gemini_call is None:
                    from core import gemini as _g
                    gemini_call = lambda pr, tier: _g.text(  # noqa: E731
                        [pr], tier=tier, default="",
                        timeout_ms=int(timeout_s * 1000))
                out = gemini_call(prompt, p["tier"])
            elif p["name"] == "claude":
                continue  # slot only; Anthropic shape differs, later
            else:
                out = _openai_compat(p, prompt, timeout_s)
            if out and str(out).strip():
                return str(out), p["name"]
            last_err = "empty reply"
        except Exception as e:  # 429/5xx/network -> cooldown, fall through
            last_err = str(e)
            note_failure(p["name"], last_err)
    return "", f"none ({last_err[:80]})"


def call_json(prompt: str, goal: str = "", *, recovery: bool = False,
              steps: int = 0, timeout_s: float = 20.0,
              gemini_call=None) -> tuple[dict | None, str]:
    """JSON-producing call through the same provider chain.

    2026-12-23 Minimax round: `call_text` existed but nothing called it,
    so the router was described, never used — every plan still went to
    whichever Gemini tier the caller hard-coded, and the free providers
    were dead weight. This is the JSON entry point the planner uses, so
    the difficulty level actually decides the tier and the fallback
    chain actually runs.

    Returns (parsed_json_or_None, provider_used).
    """
    import json as _json
    level = difficulty(goal or prompt, recovery=recovery, steps=steps)
    last_err = ""
    for p in provider_chain(level):
        if _cooling(p["name"]):
            continue
        try:
            if p["name"] == "gemini":
                if gemini_call is None:
                    from core import gemini as _g
                    gemini_call = lambda pr, tier: _g.as_json(  # noqa: E731
                        [pr], tier=tier, default=None,
                        timeout_ms=int(timeout_s * 1000))
                out = gemini_call(prompt, p["tier"])
            elif p["name"] == "claude":
                continue
            else:
                out = _openai_compat(p, prompt, timeout_s)
            if isinstance(out, dict):
                return out, p["name"]
            if isinstance(out, str) and out.strip():
                try:
                    _txt = out.strip()
                    if _txt.startswith("```"):
                        _txt = _txt.strip("`")
                        _txt = _txt[4:] if _txt.lower().startswith("json") else _txt
                    parsed = _json.loads(_txt.strip())
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    return parsed, p["name"]
            last_err = "no usable JSON"
        except Exception as e:  # 429/5xx/network -> cooldown, fall through
            last_err = str(e)
            note_failure(p["name"], last_err)
    return None, f"none ({last_err[:80]})"


def status_line(env: dict | None = None) -> str:
    env = {**_config_keys(), **os.environ} if env is None else env
    bits = ["gemini(flash/hard)"]
    for name, key_env, _b, _m, free in PROVIDERS:
        bits.append(f"{name}={'on' if env.get(key_env) else 'off'}"
                    f"{'/free' if free else '/slot'}")
    return "ROUTER " + " ".join(bits)
