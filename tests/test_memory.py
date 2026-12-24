"""Memory must never lose what it was told."""
import json
import time

import pytest

from memory import archive, learn
from memory import memory_manager as mm


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(mm, "MEMORY_PATH", tmp_path / "long_term.json")
    monkeypatch.setattr(mm, "BACKUP_PATH", tmp_path / "long_term.plaintext.bak")
    monkeypatch.setattr(mm, "RECENT_CONTEXT_PATH", tmp_path / "recent.json")
    from core import secrets
    monkeypatch.setattr(secrets, "encryption_available", lambda: False)
    monkeypatch.setattr(secrets, "encrypt_bytes", lambda b: None)
    yield tmp_path
    if archive._db:
        archive._db.close()
    archive._db = archive._db_path = None


def say(role, text, days_ago=1.0):
    archive.append(role, text, time.time() - days_ago * 86400)


def test_damaged_file_never_wipes_memory(store):
    mm.remember("sister", "Ayesha", "relationships")
    mm.remember("city", "Dhaka", "identity")
    mm.MEMORY_PATH.write_bytes(b"{half a fi")
    assert mm.load_memory()["relationships"]["sister"]["value"] == "Ayesha"
    mm.remember("food", "biryani", "preferences")
    after = mm.load_memory()
    assert after["relationships"]["sister"]["value"] == "Ayesha"
    assert after["preferences"]["food"]["value"] == "biryani"
    assert list(store.glob("long_term.unreadable-*"))


def test_two_facts_with_one_value_are_both_kept():
    mm.remember("home_city", "Dhaka", "identity")
    mm.remember("office_location", "Dhaka", "identity")
    mm.remember("favorite_color", "blue", "preferences")
    mm.remember("color", "blue", "preferences")               # an alias, one fact
    m = mm.load_memory()
    assert "office_location" in m["identity"]
    assert list(m["preferences"]) == ["favorite_color"]


def test_changed_fact_remembers_what_it_was():
    mm.remember("city", "Khulna", "identity")
    mm.remember("city", "Dhaka", "identity")
    got = mm.search_memory("city")
    assert "Dhaka" in got and "before: Khulna" in got


def test_parallel_saves_all_survive():
    import threading
    ts = [threading.Thread(target=mm.remember, args=(f"fact{i}", f"value {i}"))
          for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(mm.load_memory()["notes"]) == 20


@pytest.mark.parametrize("query", ["kobita", "কবিতা", "Kabita ad account"])
def test_recall_crosses_scripts(query):
    say("user", "আমার মেটা অ্যাড অ্যাকাউন্টের নাম কবিতা")
    say("user", "play some music on youtube")
    assert "কবিতা" in archive.search(query)[0]["text"]
    assert "past conversations" in mm.search_memory(query)


def test_old_conversation_outlives_the_short_tail():
    say("user", "my passport is in the blue drawer", 40)
    for i in range(60):
        mm.append_recent_turn("user", f"unrelated talk {i}")
    assert len(mm.load_recent_turns()) == 30
    assert "blue drawer" in mm.search_memory("where is my passport")


def test_the_current_question_is_not_its_own_answer():
    archive.append("user", "where did I park the car")
    assert archive.search("where did I park the car") == []


def test_day_and_forget():
    say("user", "secret project falcon starts", 0.01)
    today = time.strftime("%Y-%m-%d", time.localtime(time.time() - 864))
    assert len(archive.day(today)) == 1
    assert archive.forget("falcon") == 1 and archive.day(today) == []


def test_archive_survives_restart():
    say("user", "wifi router is in the kitchen")
    archive._db.close()
    archive._db = None
    assert archive.search("router")


def test_learning_files_facts_and_refuses_secrets(monkeypatch):
    monkeypatch.setattr(learn, "_last_ts", 0)
    mm.append_recent_turn("user", "I moved to Sylhet, and my bank pin is 4821")
    seen = []

    def model(prompt):
        seen.append(prompt)
        return {"facts": [
            {"category": "identity", "key": "city", "value": "Lives in Sylhet"},
            {"category": "notes", "key": "bank_pin", "value": "4821"},
            {"category": "weird", "key": "Card Number", "value": "4111 1111 1111 1111"}],
            "unfinished": "book the bus"}
    assert learn.learn_now(model) == ["identity/city", "notes/unfinished_task"]
    assert "4821" not in json.dumps(mm.load_memory())
    assert learn.learn_now(model) == [] and len(seen) == 1       # nothing new to read


def test_no_model_means_the_turns_are_read_later(monkeypatch):
    monkeypatch.setattr(learn, "_last_ts", 0)
    mm.append_recent_turn("user", "my son is called Rafi")
    assert learn.learn_now(lambda p: None) == []
    got = learn.learn_now(lambda p: {"facts": [
        {"category": "relationships", "key": "son", "value": "Rafi"}]})
    assert got == ["relationships/son"]


def test_a_second_key_does_not_lock_out_old_memory(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    from core import secrets
    monkeypatch.undo()
    first, second = Fernet.generate_key(), Fernet.generate_key()
    blob = secrets._SENTINEL + Fernet(first).encrypt(b"hello")
    monkeypatch.setattr(secrets, "_memory_key", lambda: second)
    monkeypatch.setattr(secrets, "_read_local_key", lambda: first)
    assert secrets.decrypt_bytes(blob) == b"hello"
