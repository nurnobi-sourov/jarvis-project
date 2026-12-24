"""Round 2: reminders, bills, scams, search, backup, activity, undo, routines, calendar."""
import json
import plistlib
import threading
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from core import find, reminders as R, reminders_job as J, scam, when

NOW = datetime(2026, 12, 24, 13, 40)                      # a Thursday


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path / "jarvis"))
    return tmp_path


# ── Time in three languages ──────────────────────────────────────────────────

@pytest.mark.parametrize("said, want", [
    ("in 20 minutes", "12-24 14:00"), ("২০ মিনিট পর", "12-24 14:00"),
    ("adha ghonta por", "12-24 14:10"), ("der ghonta por", "12-24 15:10"),
    ("half an hour from now", "12-24 14:10"), ("1 hour 30 minutes later", "12-24 15:10"),
    ("tomorrow at 5pm", "12-25 17:00"), ("kal bikal 5 tay", "12-25 17:00"),
    ("কাল বিকেল পাঁচটায়", "12-25 17:00"), ("aj rate 10:30", "12-24 22:30"),
    ("পরশু দুপুর দেড়টায়", "12-26 13:30"), ("poune 6 tay", "12-24 17:45"),
    ("কাল সকাল সোয়া আটটায়", "12-25 08:15"), ("rat 1 tay", "12-25 01:00"),
    ("raat 12 tay", "12-25 00:00"), ("sokal at tay", "12-25 08:00"), ("at 5", "12-24 17:00"),
    ("08:00", "12-25 08:00"), ("next monday 3pm", "12-28 15:00"), ("noon", "12-25 12:00"),
    ("২৫ ডিসেম্বর সকাল ৯টা", "12-25 09:00"), ("৩১ তারিখ", "12-31 09:00"),
    ("25/12/2026 18:00", "12-25 18:00"), ("3 din por sokal 9 tay", "12-27 09:00"),
    ("proti shukrobar sokal 10 ta", "12-25 10:00 weekly:4"),
    ("প্রতিদিন রাত ৯টায়", "12-24 21:00 daily"), ("every 2 hours", "12-24 15:40 every:120m"),
    ("প্রতি মাসের ৫ তারিখ সকাল ১০টা", "01-05 10:00 monthly:5"),
])
def test_when(said, want):
    got = when.parse(said, NOW)
    assert f"{got.due:%m-%d %H:%M} {got.repeat}".strip() == want


@pytest.mark.parametrize("said", ["buy milk", "when I get home", "yesterday", "",
                                  "the interest rate is 5 percent"])
def test_no_time_is_not_a_guess(said):
    assert when.parse(said, NOW) is None


def test_over_and_impossible_times_are_refused():
    with pytest.raises(when.Past):
        when.parse("today at 9am", NOW)
    for bad in ("31 february", "25:70"):
        with pytest.raises(ValueError):
            when.parse(bad, NOW)
    assert when.parse("at 5", NOW).guessed and not when.parse("5 pm", NOW).guessed


# ── The engine ───────────────────────────────────────────────────────────────

def test_two_in_one_minute_are_two():
    a, b = (R.add(t, NOW + timedelta(minutes=1), now=NOW) for t in ("tea", "call"))
    assert a != b and len(R.claim(NOW + timedelta(minutes=1))) == 2


def test_shown_once_however_many_ask():
    for n in range(5):
        R.add(f"r{n}", NOW, now=NOW - timedelta(hours=1))
    got, threads = [], []
    for _ in range(8):
        th = threading.Thread(target=lambda: got.extend(R.claim(NOW)))
        th.start()
        threads.append(th)
    [t.join() for t in threads]
    assert sorted(i["text"] for i in got) == [f"r{n}" for n in range(5)]


def test_comes_back_until_answered():
    rid = R.add("pill", NOW, kind="must", now=NOW - timedelta(hours=1))
    assert R.claim(NOW)[0]["first"]
    assert not R.claim(NOW + timedelta(minutes=5))
    again = R.claim(NOW + timedelta(minutes=10))
    assert R.line(again[0]).startswith("Still open")
    R.close(rid, now=NOW + timedelta(minutes=11))
    assert not R.claim(NOW + timedelta(hours=2))
    assert [h["event"] for h in R.history(now=NOW + timedelta(hours=3))] == ["shown", "shown", "done"]


def test_missed_while_off_is_said_and_only_once():
    R.add("pill", NOW, repeat="daily", now=NOW - timedelta(hours=1))
    got = R.claim(NOW + timedelta(days=3, hours=1))
    assert len(got) == 1 and "Missed while" in R.line(got[0]) and "3 earlier" in R.line(got[0])
    assert sum(h["event"] == "missed" for h in R.history(days=9, now=NOW + timedelta(days=4))) == 3


def test_unanswered_repeat_never_covers_the_next_time():
    R.add("pill", NOW, repeat="every:25m", now=NOW - timedelta(hours=1))
    R.claim(NOW), R.claim(NOW + timedelta(minutes=10)), R.claim(NOW + timedelta(minutes=20))
    assert R.listing()[0]["ring"] == "2026-12-24 14:05:00"


def test_repeats():
    d = datetime(2027, 1, 31, 9)
    assert R.next_after(d, "monthly:31", d) == datetime(2027, 2, 28, 9)
    assert R.next_after(datetime(2027, 2, 28, 9), "monthly:31", d) == datetime(2027, 3, 31, 9)
    assert R.next_after(datetime(2028, 2, 29), "yearly:02-29", d) == datetime(2029, 2, 28)
    assert R.next_after(NOW, "weekly:0,3", NOW) == NOW + timedelta(days=4)
    assert R.next_after(NOW, "every:3d", NOW + timedelta(days=7)) == NOW + timedelta(days=9)


def test_early_warnings_and_events():
    R.add("meeting", NOW + timedelta(hours=2), leads="15", kind="event", now=NOW)
    early = R.claim(NOW + timedelta(hours=1, minutes=45))
    assert "In 15 minutes" in R.line(early[0])
    assert R.claim(NOW + timedelta(hours=2))[0]["status"] == "done"


def test_answer_in_the_window():
    rid = R.add("x", datetime.now() - timedelta(minutes=1), now=NOW)
    item = R.claim()[0]
    assert R.show(item, lambda *a: "") == "" and R.get(rid)["status"] == "open"
    R.show(item, lambda *a: "later")
    assert R.get(rid)["ring"] > item["ring"][:0] + f"{datetime.now():%Y-%m-%d %H:%M}"
    R.edit(rid, due=datetime.now() - timedelta(seconds=1))
    R.show(R.claim()[0], lambda *a: "done")
    assert R.get(rid)["status"] == "done"


def test_a_late_window_cannot_close_the_next_dose():
    rid = R.add("pill", datetime.now() - timedelta(minutes=1), repeat="daily", now=NOW)
    item = R.claim()[0]
    R.close(rid)                                          # answered by voice
    nxt = R.get(rid)["due"]
    R.show(item, lambda *a: "done")
    assert R.get(rid)["due"] == nxt


def test_stand_in_is_quiet_while_jarvis_runs():
    R.add("x", datetime.now() - timedelta(minutes=1), now=NOW)
    R.beat()
    assert R.stand_in(lambda *a: "", 0.01) == 0
    R.rest()
    assert R.stand_in(lambda *a: "", 0.01) == 1


def test_enter_never_means_done():
    source = Path(R.__file__).read_text(encoding="utf-8")
    assert '{"Later", "Done"}' in source and "default button 1" in source
    assert "--default-cancel" in source


def test_background_jobs_are_well_formed_and_never_quiet(monkeypatch):
    p = Path("/tmp/a & b/stand_in.py")
    assert plistlib.loads(J.mac_plist("/py", p))["ProgramArguments"] == ["/py", "-I", str(p)]
    ET.fromstring(J.windows_xml("C:/py/python.exe", p).split("\n", 1)[1])
    units = J.linux_units("/py", p)
    assert "Persistent=true" in units["jarvis-reminders.timer"]
    assert J.ensure() == ""                               # a test home: nothing is installed
    monkeypatch.setattr(J, "_put_in", lambda: "")
    monkeypatch.setattr(J, "remove", lambda: None)
    J.switch(False)
    monkeypatch.setattr(J.os, "environ", {})
    monkeypatch.setattr(J.reminders, "folder", lambda: R.Path(p.parent.parent / "none"))
    monkeypatch.setattr(J, "_off", lambda: Path(__file__))
    assert "switched the background job off" in J.ensure()
    monkeypatch.setattr(J, "_off", lambda: Path("/none"))
    assert J.ensure() == J.NEWS


# ── The tool ─────────────────────────────────────────────────────────────────

def test_reminder_tool():
    from actions.reminder import reminder
    out = reminder({"message": "osudh", "when": "protidin rat 9 tay", "kind": "medicine"})
    assert out.startswith("Verified") and "9:00 PM" in out and "every day" in out
    assert "Nothing was marked" in reminder({"action": "done", "message": "osudh"}) or \
        datetime.now().hour >= 19
    three = reminder({"message": "drops", "time": "08:00, 14:00 and 22:00", "repeat": "daily"})
    assert three.count("#") == 3
    assert "Which one" in reminder({"action": "cancel", "message": "drops"})
    assert reminder({"message": "x"}).startswith("Failed")
    reminder({"message": "ask about money", "person": "Karim"})
    reminder({"message": "ওষুধ খাওয়া", "when": "in 2 hours"})
    assert "Which one" in reminder({"action": "done", "message": "osudh khaoa"})   # two fit
    reminder({"message": "গাছে পানি", "when": "in 2 hours"})
    assert "is done" in reminder({"action": "done", "message": "pani"})
    assert "answered DONE" in reminder({"action": "history", "message": "pani"})
    assert "Everything on record" in reminder({"action": "history", "message": "medicine"})
    assert reminder({"message": "y", "when": "every day at 21:00", "time": "21:00"}).count("#") == 1
    assert R.for_person("করিম ভাই") and R.for_person("Karim bhai")[0]["text"] == "ask about money" and not R.for_person("Rahim")


# ── Bills and promises ───────────────────────────────────────────────────────

@pytest.fixture
def stores(tmp_path):
    from core import commitments, finance
    finance.connect(tmp_path / "f.sqlite")
    commitments.connect(tmp_path / "c.sqlite")
    yield finance, commitments
    for m in (finance, commitments):
        m._DB.close()
        m._DB = m._DB_PATH = None


def test_paid_bill_comes_back(stores):
    f, _c = stores
    b = f.add_bill("Net", 1000, "2027-01-31", recurring="monthly", currency="BDT")
    assert f.pay_bill(b) == "2027-02-28" and f.pay_bill(b) is False
    nxt = next(r for r in f.bill_record("net") if not r["paid"])
    assert f.pay_bill(nxt["id"]) == "2027-03-31"          # the 31st is not forgotten
    assert f.usual_currency() == "BDT"


def test_subscriptions_move_on(stores):
    f, _c = stores
    f.add_subscription("N", 5, next_charge="2026-10-31")
    f.roll_subscriptions(date(2026, 12, 24))
    assert f.active_subscriptions()[0]["next_charge"] == "2026-12-31"


def test_duties_speak_up_and_settle(stores):
    from core import duties
    f, c = stores
    bill = f.add_bill("Net", 1000, date.today().isoformat(), recurring="monthly", currency="BDT")
    promise = c.add_commitment("call ammu", due_ts=(datetime.now() + timedelta(hours=5)).timestamp())
    sources = (duties._bills, duties._promises)
    assert duties.gather(sources) == 2 and duties.gather(sources) == 0
    row = {r["key"]: r for r in R.listing()}
    R.close(row[f"promise:{promise}"]["id"])              # answered in the window
    duties.gather(sources)
    assert not c.list_open()
    f.pay_bill(bill)                                      # paid by another way
    duties.gather(sources)
    assert R.get(row[f"bill:{bill}"]["id"])["status"] == "cancelled"


def test_promises_in_bengali_keep_their_time():
    from core import commitments as c
    for said in ("ami kal bikal 5 tay ammu ke call korbo", "আমি কাল বিকেল ৫টায় আম্মুকে ফোন করব",
                 "I'll call mom tomorrow at 5pm"):
        got = c.extract_from_text(said, NOW)
        assert datetime.fromtimestamp(got[0].due_ts) == datetime(2026, 12, 25, 17)
    assert not c.extract_from_text("ami ki korbo?", NOW)


# ── Scams ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "your bKash account is blocked, share the OTP to reactivate",
    "আপনার বিকাশ একাউন্ট বন্ধ হয়ে যাবে, পিন নম্বর দিন",
    "bhai vul kore apnar number e 5000 taka chole geche, please ferot pathan",
    "Congratulations! You won the lottery. Pay the processing fee",
    "ঘরে বসে আয় করুন প্রতিদিন ২০০০ টাকা", "http://bkash-offer.com/win", "https://faceb00k-login.com",
    "http://facebook.com@evil.example/x", "Install bkash_update.apk",
])
def test_scams_are_seen(text):
    assert scam.check(text).level == scam.HIGH


@pytest.mark.parametrize("text", [
    "Your OTP is 482913. Do not share it with anyone. -bKash", "আপনার ওটিপি 482913। কাউকে বলবেন না।",
    "Meeting at 5pm tomorrow, bring the report", "ভাই কালকে খেলতে আসবি?",
    "https://www.facebook.com/groups/123", "I read it on pineapple.com",
    "Can you send me the code for the login page?",
])
def test_ordinary_messages_are_left_alone(text):
    assert scam.check(text).level == scam.NONE


def test_scam_tool_never_says_safe():
    from actions.scam_check import scam_check
    assert "NOT proof" in scam_check({"text": "hello"})


# ── Search ───────────────────────────────────────────────────────────────────

def test_search_goes_deep_reads_inside_and_admits_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(find.platform, "system", lambda: "Linux")
    root = tmp_path / "files"
    for n in range(700):                                  # the old search gave up at 500
        (root / f"d{n:03}").mkdir(parents=True)
    (root / "d699" / "Bari_Vara Chukti.txt").write_text("agreement with মালিক", encoding="utf-8")
    assert [p.name for p in find.search("chukti bari", root=root).files] == ["Bari_Vara Chukti.txt"]
    assert find.search(content="মালিক", root=root).files
    assert not find.search("nothing-like-it", root=root).unseen
    assert "time ran out" in find.search("x", root=root, seconds=0).unseen[0]


# ── Backup ───────────────────────────────────────────────────────────────────

def test_backup_keeps_everything(tmp_path):
    from core import backup as bk
    src, usb = tmp_path / "src", tmp_path / "usb"
    src.mkdir(), usb.mkdir()
    (src / "a.txt").write_text("one")
    assert bk.run([src], usb).copied == 1 and bk.run([src], usb).same == 1
    (src / "a.txt").write_text("two!")
    bk.run([src], usb)
    (src / "a.txt").unlink()
    bk.run([src], usb)
    assert sorted(p.read_text() for p in usb.rglob("a.txt")) == ["one", "two!"]
    back = bk.restore("a.txt", usb, tmp_path / "back")
    assert len(back) == 2 and not (src / "a.txt").exists()


def test_backup_reports_what_failed(tmp_path, monkeypatch):
    from core import backup as bk
    src, usb = tmp_path / "src", tmp_path / "usb"
    src.mkdir(), usb.mkdir()
    (src / "a.txt").write_text("one")
    monkeypatch.setattr(bk.shutil, "copy2", lambda a, b: Path(b).write_text("bad"))
    r = bk.run([src], usb)
    assert r.copied == 0 and "differs" in r.failed[0] and not bk.last()["complete"]
    assert not list(usb.rglob("a.txt*"))


# ── Trust: activity, secrets, undo ───────────────────────────────────────────

def test_activity_tells_failures_and_hides_secrets(tmp_path):
    from actions.activity import activity
    from core import journal
    old = journal._DIR
    try:
        journal.connect(tmp_path / "j")
        journal.write("voice_tool_call", tool="credential", args={"password": "hunter2"})
        journal.write("voice_tool_result", tool="credential", result="Failed: locked")
        journal.write("voice_tool_call", tool="open_app", args={"app": "Notes"})
        out = activity({})
        assert "[FAILED]" in out and "NO KNOWN END" in out
        assert "hunter2" not in next((tmp_path / "j").iterdir()).read_text()
        assert "nothing was recorded" in activity({"day": "2020-01-01"})
    finally:
        journal._DIR = old


def test_undo_survives_a_restart(tmp_path, monkeypatch):
    from core import undo

    def restart():
        monkeypatch.setattr(undo, "_stack", [])
        monkeypatch.setattr(undo, "_loaded", False)
    restart()
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    b.write_text("x")
    undo.push_undo("renamed a", lambda: "", {"do": "move", "at": str(b), "to": str(a)})
    c = tmp_path / "c.txt"
    c.write_text("mine")
    undo.push_undo("created c", lambda: "", {"do": "remove", "at": str(c)})
    restart()
    c.write_text("the owner wrote more")
    assert "changed since" in undo.undo_last() and c.exists()
    assert "back in" in undo.undo_last() and a.exists()


# ── Phone, routines, calendar ────────────────────────────────────────────────

def test_who_is_waiting():
    from core.pc.android import unanswered
    now = 1_800_000_000.0
    ms = lambda h: str(int((now - h * 3600) * 1000))  # noqa: E731
    sms = [dict(address="+8801711111111", date=ms(5), type="1", body="kobe asbi?"),
           dict(address="01722222222", date=ms(9), type="1", body="hi"),
           dict(address="01722222222", date=ms(8), type="2", body="hello"),
           dict(address="bKash", date=ms(1), type="1", body="Cash in")]
    calls = [dict(number="01733333333", type="3", date=ms(3)),
             dict(number="01744444444", type="3", date=ms(4)),
             dict(number="+8801744444444", type="2", date=ms(2))]
    got = [t for _a, t in unanswered(sms, calls, [], {"1711111111": "Ammu"}, now)]
    assert got == ["Ammu (SMS): kobe asbi?", "1733333333 (missed call)"]


def test_routine():
    from actions.routine import routine
    routine({"action": "save", "name": "Good morning", "steps": "1. weather\n2. open YouTube"})
    out = routine({"action": "run", "name": "morning"})
    assert "1. weather\n2. open YouTube" in out
    assert "Verified" in routine({"action": "schedule", "name": "morning", "when": "daily at 8am"})
    assert R.listing()[0]["kind"] == "routine"
    routine({"action": "delete", "name": "good morning"})
    assert not R.listing()


def test_calendar_without_a_mac(monkeypatch):
    from actions import _mac_apps as cal
    from core.gatekeeper import detect_conflict
    monkeypatch.setattr(cal, "available", lambda: False)
    day = datetime.now() + timedelta(days=2)
    cal.calendar_create_event("Dentist", f"{day:%Y-%m-%d} 15:00", location="Banani")
    got = cal.calendar_list_events(5)
    assert got[0]["location"] == "Banani"
    assert detect_conflict(got, f"{day:%Y-%m-%d} 15:30") and \
        not detect_conflict(got, f"{day:%Y-%m-%d} 17:00")


def test_mac_calendar_script(monkeypatch):
    from actions import _mac_apps as cal
    sent = []
    monkeypatch.setattr(cal, "available", lambda: True)
    monkeypatch.setattr(cal, "_run", lambda s, timeout=0: sent.append(s) or
                        "A|B\x1f2026-12-25 15:00\x1f2026-12-25 16:00\x1f\x1fHome")
    assert cal.calendar_list_events(3)[0]["start"] == "2026-12-25 15:00"
    cal.calendar_create_event("x", "2027-02-28 10:00")
    for s in sent:                                        # the 31st must not spill over
        assert s.index("set day of startD to 1") < s.index("set month of startD")


def test_every_new_tool_loads():
    from core.action_loader import discover_actions
    folder = Path(__file__).resolve().parent.parent / "actions"
    names = {d["name"] for d in discover_actions(folder).get_tool_declarations()}
    assert {"reminder", "scam_check", "backup", "activity", "routine"} <= names
    json.dumps(sorted(names))


# ── Found by the independent review: each of these once went wrong in silence ────────────────

@pytest.mark.parametrize("said, want", [
    ("every day at 8am and 8pm", "24 20:00 daily, 25 08:00 daily"),
    ("প্রতিদিন সকাল ৮টা এবং রাত ৮টায়", "24 20:00 daily, 25 08:00 daily"),
    ("sokal 8 tay ar rat 8 tay protidin", "24 20:00 daily, 25 08:00 daily"),
    ("8am, 2pm", "24 14:00, 25 08:00"), ("every night at 10", "24 22:00 daily"),
    ("every morning at 6", "25 06:00 daily"), ("every other day 21:00", "24 21:00 every:2d"),
    ("every mon, wed, fri 21:00", "25 21:00 weekly:0,2,4"), ("every sat 10am", "26 10:00 weekly:5"),
    ("8 ghonta por por", "24 21:40 every:480m"), ("ek din por por rat 9 tay", "24 21:00 every:2d"),
    ("kal 5.30 tay", "25 17:30"), ("5.30 pm", "24 17:30"), ("friday next week 5pm", "01 17:00"),
    ("1 hour before 5pm", "24 16:00"), ("tomorrow 5-6pm", "25 17:00"),
])
def test_every_time_that_was_said(said, want):
    got = when.parse(said, NOW)
    assert ", ".join(f"{g.due:%d %H:%M} {g.repeat}".strip() for g in [got, *got.more]) == want
    assert not got.left


def test_how_long_counts_from_the_first_time():
    assert when.parse("every day at 8am for 7 days", NOW).until == "2026-12-31"
    assert when.parse("every day at 9pm for 7 days", NOW).until == "2026-12-30"
    assert when.parse("every day at 9pm until 5 january", NOW).until == "2027-01-05"


def test_what_is_not_understood_is_never_set():
    from actions.reminder import reminder
    for p in ({"time": "21:00", "repeat": "twice a day"}, {"time": "21:00", "repeat": "fortnightly"},
              {"when": "at 8, 14 and 20"}, {"when": "every other monday 9am"},
              {"when": "daily 9pm", "until": "the course is over"}):
        assert reminder({"message": "pill", **p}).startswith("Failed"), p
    assert not R.listing()
    out = reminder({"message": "pill", "time": "08:00, 20:00", "repeat": "twice a day",
                    "until": "7 days"})
    assert out.count("#") == 2 and out.count("until 20") == 2


def test_a_weekly_one_asks_until_its_next_time():
    rid = R.add("weekly pill", NOW, repeat="weekly:3", kind="must", now=NOW - timedelta(hours=1))
    at, shown = NOW, 0
    while at < NOW + timedelta(days=6):
        shown += len(R.claim(at))
        at += timedelta(minutes=10)
    assert R.get(rid)["due"] == f"{NOW:%Y-%m-%d %H:%M:%S}" and 30 < shown < 70
    R.claim(NOW + timedelta(days=7, minutes=1))
    assert "unanswered" in [h["event"] for h in R.history(30, NOW + timedelta(days=8))]


def test_done_for_the_time_before_is_kept_apart():
    from actions.reminder import reminder
    now = datetime.now().replace(microsecond=0)
    rid = R.add("pill", now - timedelta(days=1, hours=-5), repeat="daily", now=now - timedelta(days=2))
    R.claim(now - timedelta(hours=18))
    R.edit(rid, due=now + timedelta(hours=5))
    assert "never answered" in reminder({"action": "done", "id": rid})
    assert reminder({"action": "done", "id": rid, "ahead": False}).startswith("Verified")
    assert R.get(rid)["due"] == f"{now + timedelta(hours=5):%Y-%m-%d %H:%M:%S}"
    assert "No earlier time is open" in reminder({"action": "done", "id": rid})


def test_a_late_done_does_not_eat_the_next_dose():
    rid = R.add("pill", NOW, repeat="daily", now=NOW - timedelta(hours=1))
    R.claim(NOW)
    R.close(rid, now=NOW + timedelta(days=1, seconds=2))
    assert R.claim(NOW + timedelta(days=1, seconds=5))[0]["due"].startswith("2026-12-25 13:40")


def test_only_the_named_one_is_closed():
    from actions.reminder import reminder
    reminder({"message": "Pay Net bill", "when": "in 2 hours"})
    out = reminder({"action": "done", "message": "AC bill"})
    assert out.startswith("Which one") and R.listing()


def test_edit_keeps_what_was_not_said():
    from actions.reminder import reminder
    R.add("doctor", datetime(2099, 1, 5, 15))
    assert "5 January 2099, 4:00 PM" in reminder({"action": "edit", "id": 1, "time": "16:00"})
    reminder({"message": "team", "when": "every monday 9am"})
    out = reminder({"action": "edit", "message": "team", "when": "friday 10am"})
    assert "every Friday" in out and "10:00 AM" in out


def test_snooze_tells_the_real_time_and_works_for_events():
    from actions.reminder import reminder
    now = datetime.now()
    rid = R.add("drops", now - timedelta(minutes=1), repeat="every:30m", now=now - timedelta(hours=1))
    assert "its own next time" in reminder({"action": "snooze", "id": rid, "when": "in 2 hours"})
    ev = R.add("meeting", now - timedelta(minutes=1), kind="event", now=now - timedelta(hours=1))
    R.claim(now)
    assert R.get(ev)["status"] == "done"
    assert reminder({"action": "snooze", "id": ev}).startswith("Verified")
    assert any(i["id"] == ev for i in R.claim(now + timedelta(minutes=11)))


def test_reminders_follow_their_stores(stores):
    from core import duties
    f, c = stores
    day = date.today() + timedelta(days=5)
    bill = f.add_bill("Net", 1000, day.isoformat(), currency="BDT")
    f.add_subscription("Netflix", 5, next_charge=day.isoformat())
    promise = c.add_commitment("call", due_ts=(datetime.now() + timedelta(hours=5)).timestamp())
    both = (duties._bills, duties._promises)
    duties.gather(both)
    row = {r["key"]: r for r in R.listing()}
    moved = datetime.combine(day - timedelta(days=2), datetime.min.time()).replace(hour=20)
    R.edit(row[f"bill:{bill}"]["id"], due=moved)               # the owner moved the reminder
    f._DB.execute("DELETE FROM subscriptions")
    c._DB.execute("UPDATE commitments SET due_ts=due_ts+345600")
    duties.gather(both)
    now = {r["key"]: r for r in R.listing()}
    assert now[f"bill:{bill}"]["due"] == f"{moved:%Y-%m-%d %H:%M:%S}"
    assert not any(k.startswith("sub:") for k in now)
    assert now[f"promise:{promise}"]["due"] > f"{datetime.now() + timedelta(days=4):%Y-%m-%d}"


def test_a_failed_background_job_leaves_nothing(monkeypatch, tmp_path):
    gone = []
    monkeypatch.setattr(J.os, "environ", {})
    monkeypatch.setattr(J.reminders, "folder", lambda: tmp_path)
    monkeypatch.setattr(J, "_put_in", lambda: (tmp_path / "stand_in.py").touch() or "refused")
    monkeypatch.setattr(J, "remove", lambda: gone.append((tmp_path / "stand_in.py").unlink()))
    assert "could not be set up: refused" in J.ensure() and gone
    J.refresh()
    assert len(gone) == 1


@pytest.mark.parametrize("text", [
    "Don't worry sir, please give me the OTP that came to your phone",
    "Sir do not share this with anyone else, just tell me the OTP",
    "OTP কাউকে বলবেন না, শুধু আমাকে দিন", "Send me the 6 digit number you just received",
    "আপনার ছেলে থানায়, ৫০ হাজার টাকা পাঠান",
])
def test_requests_behind_a_warning_are_seen(text):
    assert scam.check(text).level == scam.HIGH


@pytest.mark.parametrize("text", [
    "Congratulations on your new baby!", "তাড়াতাড়ি আয়, মা ডাকছে", "https://www.amazon.in/x",
    "https://www.amazon.co.uk/x", "https://google.co.in/maps", "https://telegram.me/x",
    "bKash never asks for your PIN or OTP.", "Never share your PIN, OTP or password with anyone.",
    "Your code is 123456. Do not share it with anyone, not even our staff.",
    "পিন বা ওটিপি কাউকে বলবেন না।", "OTP kauke bolben na",
])
def test_warnings_and_good_news_are_left_alone(text):
    assert scam.check(text).level == scam.NONE


def test_a_relative_who_lost_the_phone():
    for text in ("ma, amar phone nosto hoye geche, ei number e taka pathao",
                 "মা, আমার ফোন নষ্ট হয়ে গেছে, এই নাম্বারে টাকা পাঠাও"):
        assert scam.check(text).level != scam.NONE


def test_journal_hides_every_way_to_say_password():
    from core.journal import hide
    for data in ({"#password": "hunter2"}, {"input[name=password]": "hunter2"},
                 {"Your Password": "hunter2"}, {"pwd": "hunter2"}, {"userPassword": "hunter2"},
                 {"fields": '{"Password": "hunter2"}'}, {"text": "hunter2", "description": "password field"},
                 {"fields": [{"label": "PIN", "value": "hunter2"}]}, {"পাসওয়ার্ড": "hunter2"}):
        assert "hunter2" not in str(hide(data)), data
    plain = {"shipping": "x", "pinned": "y", "max_tokens": 5, "text": "hello", "description": "note"}
    assert hide(plain) == plain


def test_undo_never_claims_what_it_did_not_do(tmp_path, monkeypatch):
    from core import undo
    monkeypatch.setattr(undo, "_stack", [])
    monkeypatch.setattr(undo, "_loaded", True)
    old, c = tmp_path / "old.txt", tmp_path / "c.txt"
    old.write_text("x"), c.write_text("mine")
    undo.push_undo("created old", lambda: "", {"do": "remove", "at": str(old)})
    undo.push_undo("created c", c.unlink, {"do": "remove", "at": str(c)})
    c.write_text("the owner wrote more")                  # in the same run as well
    assert undo.undo_last().startswith("NOT undone: created c") and c.exists()
    assert undo.undo_last().startswith("Undone: created old")   # the failed one is not in the way
    undo.push_undo("deleted t", lambda: undo.untrash(tmp_path / "no-such", 1),
                   {"do": "untrash", "to": str(tmp_path / "no-such"), "inode": 1})
    assert undo.undo_last().startswith("NOT undone: deleted t")


def test_backup_admits_what_it_could_not_open(tmp_path, monkeypatch):
    import os

    from actions import backup as tool
    from core import backup as bk
    src, usb = tmp_path / "src", tmp_path / "usb"
    (src / "locked").mkdir(parents=True), usb.mkdir()
    assert "no file" in bk.run([src], usb).stopped
    (src / "a.txt").write_text("one")
    if os.name == "posix" and os.getuid():
        (src / "locked").chmod(0)
        r = bk.run([src], usb)
        (src / "locked").chmod(0o700)
        assert "locked" in r.failed[0] and not bk.last()["complete"]
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(tool.Path, "home", lambda: tmp_path / "empty")
    assert tool.backup({"action": "run", "target": str(usb)}).startswith("Failed: no such folder")


def test_backup_never_touches_a_file_of_the_owner(tmp_path):
    from core import backup as bk
    src, usb = tmp_path / "src", tmp_path / "usb"
    src.mkdir(), usb.mkdir()
    (src / "a.doc").write_text("one"), (src / "a.doc.part").write_text("ONLY COPY")
    bk.run([src], usb)
    (src / "a.doc.part").unlink(), (src / "a.doc").write_text("two!")
    bk.run([src], usb)
    assert [p.read_text() for p in usb.rglob("a.doc.part")] == ["ONLY COPY"]
    assert not list(usb.rglob(bk.WORK))


def test_search_says_what_it_did_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(find.platform, "system", lambda: "Linux")
    for n in ("old.doc", "x.pages", "y.jpg"):
        (tmp_path / n).write_text("rent agreement")
    assert "3 pictures and files" in find.search(content="rent", root=tmp_path).unseen[0]
    for n in range(30):
        (tmp_path / f"n{n}.txt").write_text("x")
    got = find.search("n", ext="txt", root=tmp_path)
    assert got.total == 30 and len(got.files) == 20


def test_an_event_ends_after_it_starts():
    from actions.calendar_manager import _end
    assert _end("6pm", "2099-12-25 17:00") == "2099-12-25 18:00"
    assert _end("1am", "2099-12-25 23:00") == "2099-12-26 01:00"
    with pytest.raises(ValueError):
        _end("2099-12-25 16:00", "2099-12-25 17:00")


@pytest.mark.skipif(not (J.platform.system() == "Windows" and J.os.environ.get("CI")),
                    reason="registers a real task; only on the throw-away Windows machine of CI")
def test_windows_accepts_the_task(tmp_path):
    xml = tmp_path / "job.xml"
    xml.write_text(J.windows_xml(J.sys.executable, tmp_path / "none.py"), encoding="utf-16")
    made = J._run("schtasks", "/Create", "/TN", "Jarvis test", "/XML", str(xml), "/F")
    J._run("schtasks", "/Delete", "/TN", "Jarvis test", "/F")
    assert made.returncode == 0, made.stderr
