"""26-bag regressions + context layers + model router + API settings."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from core.fast_intent import fast_plan
from core.intent_notify import understand_intent
from core.answer_relevance import anchor, check_answer
from core.context_layers import assemble, clean_default, fresh_conversation
from core.model_router import difficulty, provider_chain, call_text, status_line

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_new_tab_same_profile_both_orders():
    for g in ("trial ai profile-e ekta notun tab-e YouTube kholo",
              "youtube kholo trial ai profile e notun tab e"):
        plan = fast_plan(g)
        assert plan and len(plan) == 1, (g, plan)
        a = plan[0]["args"]
        assert a["profile"] == "trial ai" and a["new_tab"] is True
        assert "youtube.com" in a["url"]


def test_bare_new_tab_in_profile_and_bare_switch():
    plan = fast_plan("trial ai profile e notun tab kholo")
    assert plan[0]["args"]["action"] == "new_tab"
    assert plan[0]["args"]["profile"] == "trial ai"
    plan = fast_plan("trial ai profile e jao")
    assert plan[0]["args"]["action"] == "open_profile"


def test_greeting_is_conversation_not_unknown_project():
    for g in ("ki obostha tumar", "kiya hota tumhara", "kemon acho"):
        assert understand_intent(g)["domain"] == "conversation", g


def test_greeting_answer_not_drift():
    v = check_answer(anchor("kiya hota tumhara"),
                     "খুব ভালো আছি, ধন্যবাদ। আপনার কী খবর?")
    assert v["deliver"], v


def test_context_layers_precedence_and_scrub():
    out = assemble("Rules. trial ai profile line\nBe helpful.",
                   "User likes Bangla.", "User: hello")
    assert out.index("DEFAULT") < out.index("DYNAMIC USER") \
        < out.index("CONVERSATION")
    assert "trial ai" not in clean_default("trial ai x\nkeep")
    assert "latest" in out.lower()


def test_conversation_stale_dropped():
    rows = [("user", "old topic", 0), ("user", "new ask", 10_000)]
    out = fresh_conversation(rows, now=10_100, max_age_s=3600)
    assert "old topic" not in out and "new ask" in out


def test_router_difficulty_and_free_chain():
    assert difficulty("hello") == "easy"
    assert difficulty("channel grow business plan research") == "hard"
    assert difficulty("x", recovery=True) == "hard"
    env = {"OPENROUTER_API_KEY": "x", "NVIDIA_API_KEY": "y",
           "ANTHROPIC_API_KEY": "z"}
    names = [p["name"] for p in provider_chain("hard", env)]
    assert names == ["gemini", "openrouter", "nvidia"], names
    env["JARVIS_ENABLE_PAID_MODELS"] = "1"
    assert "claude" in [p["name"] for p in provider_chain("hard", env)]
    assert provider_chain("easy", env)[0]["tier"] == "fast"


def test_router_fallback_on_429():
    calls = []

    def fake_gemini(prompt, tier):
        calls.append(tier)
        raise RuntimeError("429 quota")

    out, who = call_text("hard business plan", gemini_call=fake_gemini)
    # No external keys in test env config -> honest none, gemini tried hard
    assert calls == ["hard"] and out == "" and who.startswith("none")


def test_api_keys_settings_visible():
    ui = (ROOT / "ui.py").read_text()
    assert "API KEYS" in ui and "openrouter_api_key" in ui
    assert "nvidia_api_key" in ui and "anthropic_api_key" in ui
    assert "EchoMode.Password" in ui  # masked fields
    main = (ROOT / "main.py").read_text()
    assert "(quiet) {instruction" not in main  # no raw internal leak
    assert "internal=True" in main


def test_version_bumped():
    from core.version import JARVIS_VERSION
    assert JARVIS_VERSION == "2026.12.23.7"


def test_api_keys_save_remove_and_test_shape(tmp_path=None):
    import tempfile
    from core.api_keys import save_keys, test_connection
    with tempfile.TemporaryDirectory() as d:
        st = save_keys({"openrouter_api_key": "x", "custom_name": "Groq",
                        "custom_base_url": "https://api.groq.com/openai/v1",
                        "custom_api_key": "y"}, base=d)
        assert st["openrouter_api_key"] and st["custom_api_key"]
        st = save_keys({"openrouter_api_key": ""}, base=d)  # remove
        assert not st["openrouter_api_key"] and st["custom_api_key"]
    ok, msg = test_connection("openrouter_api_key", "")
    assert not ok and "no key" in msg
    ui = (ROOT / "ui.py").read_text()
    assert "TEST CONNECTION" in ui and "custom_api_key" in ui
    assert "config/api_keys.json" in (ROOT / ".gitignore").read_text()
