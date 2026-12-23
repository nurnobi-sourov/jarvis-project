"""API key storage + connection test (panel Settings, 2026-12-23).

Keys live ONLY in config/api_keys.json (gitignored) or OS keychain
where available. Never in chat, never in git, never logged.
Panel can add/change/remove: empty field on save = remove that key.
"""
from __future__ import annotations
import json, urllib.request, urllib.error
from pathlib import Path

FIELDS = ("gemini_api_key", "openrouter_api_key", "nvidia_api_key",
          "anthropic_api_key", "openai_api_key", "custom_api_key",
          "custom_base_url", "custom_model", "custom_name")
_TEST_URLS = {
    "gemini_api_key": "https://generativelanguage.googleapis.com/v1beta/models",
    "openrouter_api_key": "https://openrouter.ai/api/v1/auth/key",
    "nvidia_api_key": "https://integrate.api.nvidia.com/v1/models",
    "anthropic_api_key": "https://api.anthropic.com/v1/models",
    "openai_api_key": "https://api.openai.com/v1/models",
}

def config_path(base=None):
    root = Path(base) if base else Path(__file__).resolve().parent.parent
    return root / "config" / "api_keys.json"

def save_keys(values: dict, base=None) -> dict:
    """Merge; empty string removes the key. Returns present-field names."""
    p = config_path(base); p.parent.mkdir(parents=True, exist_ok=True)
    try: data = json.loads(p.read_text(encoding="utf-8"))
    except Exception: data = {}
    for k in FIELDS:
        if k in values:
            v = str(values[k] or "").strip()
            if v: data[k] = v
            else: data.pop(k, None)
    p.write_text(json.dumps(data, indent=4), encoding="utf-8")
    try: p.chmod(0o600)
    except Exception: pass
    return {k: bool(data.get(k)) for k in FIELDS}

def status(base=None) -> dict:
    """Which providers are CONFIGURED (never the key values).

    Used by the live path and the panel so the user can see, in one
    place, which providers the model router may use — without any
    secret ever being printed, logged or spoken.
    """
    try:
        data = json.loads(config_path(base).read_text(encoding="utf-8"))
    except Exception:
        data = {}
    out: dict[str, bool] = {}
    for field in FIELDS:
        out[field] = bool(str(data.get(field) or "").strip())
    return out


def router_status(base=None) -> str:
    """One line: which optional providers the model router can use."""
    st = status(base)
    bits = ["gemini=on"]
    for field, label in (("openrouter_api_key", "openrouter"),
                         ("nvidia_api_key", "nvidia"),
                         ("anthropic_api_key", "claude"),
                         ("openai_api_key", "chatgpt"),
                         ("custom_api_key", "custom")):
        bits.append(f"{label}={'on' if st.get(field) else 'off'}")
    return "KEYS " + " ".join(bits)


def test_connection(field: str, key: str, base_url: str = "",
                    timeout_s: float = 10.0) -> tuple[bool, str]:
    """Ping provider models/auth endpoint. Never returns the key."""
    key = (key or "").strip()
    if not key:
        return False, "no key entered"
    url = _TEST_URLS.get(field) or (
        (base_url.rstrip("/") + "/models") if base_url else "")
    if not url:
        return False, "no test URL for this provider"
    headers = {"Authorization": f"Bearer {key}"}
    if field == "gemini_api_key":
        headers = {"x-goog-api-key": key}
    if field == "anthropic_api_key":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            return (200 <= r.status < 300), f"HTTP {r.status} — key works"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} — key rejected or no access"
    except Exception as e:
        return False, f"network error: {type(e).__name__}"
