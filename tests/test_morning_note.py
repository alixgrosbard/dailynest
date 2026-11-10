"""The founder's morning note: one plain letter, every problem a Show me link.

Alix 2026-10-15: "i dont read any of my DailyNest business report emails",
"the one tonight is still flagging mistakes its making because there are no
camp emails. its october", and "i want it to read like my head engineer or
head of product telling me about the day's digests, what we're working on,
what we need to work on".
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest

import morning_note as mn

DAY = date(2026, 10, 14)


@pytest.fixture(autouse=True)
def _note_on(monkeypatch):
    monkeypatch.setenv("MORNING_NOTE", "1")
    monkeypatch.setenv("SECRET_KEY", "test-secret")


class FakeDB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript("""
            CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT);
            CREATE TABLE digest_history (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT,
                sent_at TIMESTAMP, resend_message_id TEXT, digest_content TEXT);
        """)
        self.qa = []

    @contextmanager
    def _connection(self):
        yield self.conn

    def add_letter(self, uid, email, html, receipt="r1", hour_utc=11):
        self.conn.execute("INSERT OR IGNORE INTO users VALUES (?,?)", (uid, email))
        sent = datetime(DAY.year, DAY.month, DAY.day, hour_utc, 2)
        cur = self.conn.execute(
            "INSERT INTO digest_history (user_id, sent_at, resend_message_id, digest_content) "
            "VALUES (?,?,?,?)", (uid, sent.strftime("%Y-%m-%d %H:%M:%S"), receipt, html))
        self.conn.commit()
        return cur.lastrowid

    def get_qa_findings(self, run_date):
        return list(self.qa)


# Real letters wrap See email in /track with the address URL-encoded in
# `next` (digest_sender.signed_track_url).
TRACKED_SEE_EMAIL = ("https://dailynest.io/track?u=u1&k=event&i=7&a=see_email&t=x&next="
                     "https%3A%2F%2Fdailynest.io%2Femail%2Fitem%2Fevent%2F7%3Fu%3Du1%26s%3Dg1%26t%3Da")
LETTER = (
    '<html><body><img src="https://dailynest.io/track/open?x=1">'
    '<div>Coterie auto-renew: 150 diapers <a href="' + TRACKED_SEE_EMAIL.replace("&", "&amp;")
    + '">See email</a></div>'
    "<a href='https://dailynest.io/reminder-memory/undo/3?t=z'>Not done? Undo</a>"
    '<div>Soccer <a href="https://mail.google.com/mail/u/0/#search/soccer">See email</a></div>'
    '<div>Recital <span aria-disabled="true" title="Original email unavailable">See email</span></div>'
    '<a href="https://dailynest.io/track?kind=event&id=7&a=done">Done</a>'
    '</body></html>')


def _ev(quality_findings=(), trends=None, editor=None, fix_check=None):
    return {
        "data": {"report_date": DAY.isoformat(),
                 "delivery": {"delivered": 54, "submitted": 54, "failed": 0},
                 "engagement": {}, "activation": {}, "finances": {}},
        "quality": {"status": "complete", "findings": list(quality_findings)},
        "decisions": {"status": "available", "items": [], "unresolved_board_count": 0},
        "repair": {"status": "unavailable"},
        "trends": trends or {"status": "complete", "checked": 56, "with_mistake": 43,
                             "week_avg_with_mistake": 40.0,
                             "kinds": [{"key": "wrong_date", "label": "Wrong date",
                                        "families": 1, "week_avg": 12.0}]},
        "work": {"status": "ok", "shipped": [], "next": [{"title": "Kid to-dos first",
                                                           "where": "being built"}]},
        "fix_check": fix_check or {},
        "letter_changes": {}, "editor": editor or {}, "standard": {}, "coverage": {},
    }


def test_switch_is_on_unless_turned_off(monkeypatch):
    monkeypatch.delenv("MORNING_NOTE", raising=False)
    assert mn.enabled()
    monkeypatch.setenv("MORNING_NOTE", "0")
    assert not mn.enabled()


def test_links_are_signed_and_expire():
    d = datetime.now(mn.ET).date().isoformat()
    t = mn.sign(d, "wrong_date", "show")
    assert mn.verify(d, "wrong_date", "show", 0, t)
    assert not mn.verify(d, "wrong_date", "letter", 0, t)       # bound to the page
    assert not mn.verify(d, "repeat", "show", 0, t)             # and the problem
    assert not mn.verify(d, "wrong_date", "show", 0, "0" * 32)
    old = (datetime.now(mn.ET).date() - timedelta(days=mn.LINK_DAYS + 1)).isoformat()
    assert not mn.verify(old, "wrong_date", "show", 0, mn.sign(old, "wrong_date", "show"))


def test_see_email_buttons_are_counted_by_where_they_lead():
    h = mn.link_health([{"email": "a@x.com", "html": LETTER}])
    assert (h["exact"], h["search"], h["off"], h["total"]) == (1, 1, 1, 3)
    assert h["families_with_off"] == 1


def test_camp_flags_only_count_in_summer():
    qa = [{"bucket": "novel", "check_id": "camp_coverage_missing", "user_email": "alix@x.com",
           "message": 'Jack is signed up for "Camp Ramapo", but no emails about it have come through'},
          {"bucket": "novel", "check_id": "content", "user_email": "jp@x.com",
           "message": "Today lists a Coterie diaper shipment as if it were a kid event."}]
    october = mn.build_problems(_ev(), qa, [], DAY)
    assert [p["label"] for p in october if p["source"] == "reviewer"] == [
        "Today lists a Coterie diaper shipment as if it were a kid event."]
    july = mn.build_problems(_ev(), qa, [], date(2026, 7, 14))
    assert len([p for p in july if p["source"] == "reviewer"]) == 2


def test_fact_mistakes_group_by_kind_and_point_at_the_letter_and_email():
    db = FakeDB()
    hid = db.add_letter("u1", "jp@x.com", LETTER, receipt="rcpt-1")
    letters = mn.letters_for_day(db, DAY)
    findings = [{"email": "jp@x.com", "category": "wrong_date", "summary": "Picnic moved to Oct 3",
                 "receipt_id": "rcpt-1",
                 "evidence": {"source_id": "g1", "source_mailbox_user_id": "u1"}}]
    problems = mn.build_problems(_ev(findings), [], letters, DAY)
    p = next(p for p in problems if p["id"] == "wrong_date")
    assert p["families"] == 1 and p["week_avg"] == 12.0
    ex = p["examples"][0]
    assert (ex["digest_history_id"], ex["source_id"], ex["mailbox"]) == (hid, "g1", "u1")


def test_a_small_wrong_count_is_refused_too():
    reply = json.dumps({"opening": "Fine.", "problems": [
        {"id": "wrong_date", "text": "Wrong dates hit 5 families."}]})
    note = _compose(lambda prompt: reply)
    assert note["problems"][0]["text"].startswith("Wrong date: 1 family yesterday")


def test_the_evening_check_is_found_under_either_date_label(monkeypatch):
    import app_state
    store = {"qa:never_received:2026-10-15": ["sarah@x.com"]}
    monkeypatch.setattr(app_state, "get_json", lambda key, default=None: store.get(key, default))
    db = FakeDB()
    db.get_qa_findings = lambda run: [{"bucket": "novel", "message": "x"}] if run == "2026-10-15" else []
    flags, never = mn._spot_check(db, "2026-10-14")
    assert never == ["sarah@x.com"] and flags
    store.clear()
    store["qa:never_received:2026-10-14"] = ["betty@x.com"]
    db.get_qa_findings = lambda run: []
    assert mn._spot_check(db, "2026-10-14")[1] == ["betty@x.com"]


def test_a_number_the_facts_do_not_hold_is_refused():
    allowed = mn._numbers_in({"a": 54, "b": [43, 56]})
    assert mn.numbers_ok("43 of 56 families", allowed)
    assert not mn.numbers_ok("71 families had a wrong date", allowed)


def _compose(writer, findings=None, qa=None):
    db = FakeDB()
    db.add_letter("u1", "jp@x.com", LETTER, receipt="rcpt-1")
    db.qa = qa or []
    return mn.compose(_ev(findings or [{"email": "jp@x.com", "category": "wrong_date",
                                        "summary": "Picnic moved to Oct 3", "receipt_id": "rcpt-1",
                                        "evidence": {"source_id": "g1",
                                                     "source_mailbox_user_id": "u1"}}]),
                      db, DAY.isoformat(), writer=writer)


def test_the_model_writes_the_prose_and_code_keeps_it_honest():
    reply = json.dumps({
        "subject": "Dates slipped for one family",
        "opening": "All 54 letters went out. 43 of 56 families had a mistake — a bit worse.",
        "problems": [{"id": "wrong_date", "text": "One family got a wrong date: jp's picnic."},
                     {"id": "made_up_id", "text": "Ignored."}],
        "working_on": "We're putting kid to-dos first.",
        "needs_work": "Dates, and 999 other things.",
        "decision": "Nothing needs you today.",
        "business": "Quiet day.",
    })
    note = _compose(lambda prompt: reply)
    assert note["written_by"] == "model"
    assert "—" not in note["opening"]                       # no em dashes
    assert [p["id"] for p in note["problems"]] == ["wrong_date"]  # unknown ids dropped
    assert note["needs_work"] == ""                               # 999 is not a fact
    assert note["subject"].startswith("DailyNest, Wed Oct 14: Dates slipped")


def test_an_invented_number_in_a_problem_falls_back_to_code_words():
    reply = json.dumps({"opening": "Fine.", "problems": [
        {"id": "wrong_date", "text": "Wrong dates hit 37 families."}]})
    note = _compose(lambda prompt: reply)
    assert note["problems"][0]["text"].startswith("Wrong date: 1 family yesterday")


def test_no_model_still_sends_a_whole_note():
    note = _compose(lambda prompt: None)
    assert note["written_by"] == "code"
    assert note["opening"].startswith("54 of 54 letters were delivered yesterday.")
    assert "Of 3 See email buttons, 1 opened the exact email" in note["opening"]
    assert note["problems"] and note["working_on"] and note["decision"]


def test_render_is_plain_with_one_show_me_per_problem():
    note = _compose(lambda prompt: None)
    subject, html, text = mn.render(note)
    assert html.count(">Show me</a>") == len(note["problems"])
    assert "Fix it" not in html
    assert "/note/2026-10-14/wrong_date?t=" in html
    assert "Show me: https://" in text


def test_show_pages_read_the_saved_note(monkeypatch):
    note = _compose(lambda prompt: None)
    store = {mn.NOTE_KEY % DAY.isoformat(): note}
    import app_state
    monkeypatch.setattr(app_state, "get_json", lambda key, default=None: store.get(key, default))
    page = mn.show_page(DAY.isoformat(), "wrong_date")
    assert "Picnic moved to Oct 3" in page and "See the original email" in page
    assert mn.show_page(DAY.isoformat(), "nope") is None
    assert mn.email_example(DAY.isoformat(), "wrong_date", 0)["source_id"] == "g1"
    assert mn.email_example(DAY.isoformat(), "wrong_date", 9) is None


def test_the_shown_letter_is_inert():
    h = mn.safe_letter_html(LETTER)
    assert "<img" not in h                                     # no open pixel
    assert "track?kind=event" not in h                         # Done does nothing
    assert "/track?" not in h                                  # no click counted as theirs
    assert "reminder-memory/undo" not in h                     # single quotes too
    # See email still opens, at its real address, unwrapped
    assert 'href="https://dailynest.io/email/item/event/7?u=u1&amp;s=g1&amp;t=a"' in h


def test_a_failed_note_sends_the_old_report(monkeypatch):
    import business_report as br
    monkeypatch.setattr(mn, "build_morning_note",
                        lambda db, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(br, "build_business_report", lambda db, **kw: ("old", "<p>old</p>", "old"))
    assert br._build_founder_email(object(), now=None) == ("old", "<p>old</p>", "old")


def test_switch_off_sends_the_old_report(monkeypatch):
    import business_report as br
    monkeypatch.setenv("MORNING_NOTE", "0")
    monkeypatch.setattr(br, "build_business_report", lambda db, **kw: ("old", "", ""))
    assert br._build_founder_email(object())[0] == "old"


# ---- delivery failures and the second pass (2026-11-10) -------------------

def _ev_with_delivery(rows):
    ev = _ev()
    ev["data"]["delivery"] = {"delivered": 53, "submitted": 54, "failed": len(rows),
                              "rows": rows}
    return ev


def test_a_bounced_letter_is_its_own_problem_and_sorts_first():
    db = FakeDB()
    hid = db.add_letter("u9", "bounce.mom@x.com", LETTER, receipt="rcpt-9")
    letters = mn.letters_for_day(db, DAY)
    findings = [{"email": "jp@x.com", "category": "wrong_date", "summary": "Picnic moved",
                 "receipt_id": "none", "evidence": {}}]
    ev = _ev_with_delivery([
        {"id": hid, "email": "bounce.mom@x.com", "delivery_status": "bounced"},
        {"id": 99, "email": "fine@x.com", "delivery_status": "delivered"}])
    ev["quality"] = {"status": "complete", "findings": findings}
    problems = mn.build_problems(ev, [], letters, DAY)
    assert problems[0]["id"] == "not_delivered"
    assert problems[0]["families"] == 1
    ex = problems[0]["examples"][0]
    assert ex["what"] == "The letter bounced and did not reach bounce.mom."
    assert ex["digest_history_id"] == hid
    f = mn.facts(ev, problems, {}, [], DAY.isoformat())
    assert f["letters"]["not_delivered_to"] == ["bounce.mom"]
    assert "bounce.mom's letter did not arrive." in mn.fallback_opening(f)


def test_second_pass_items_become_a_possibly_missed_problem(monkeypatch):
    import sys
    import types
    stub = types.ModuleType("missed_item_check")
    stub.note_examples = lambda db, day: {
        "checked": 40, "could_not_check": 2,
        "items": [{"email": "jp@x.com", "user_id": "u1", "title": "Picture day",
                   "date": "2026-10-20", "urgent": True, "quote": "Picture day is Oct 20",
                   "gmail_id": "g7", "subject": "Fall photos", "mode": "shadow",
                   "added": False}]}
    monkeypatch.setitem(sys.modules, "missed_item_check", stub)
    db = FakeDB()
    db.add_letter("u1", "jp@x.com", LETTER)
    letters = mn.letters_for_day(db, DAY)
    ev = _ev()
    ev["_db"] = db
    problems = mn.build_problems(ev, [], letters, DAY)
    p = next(x for x in problems if x["id"] == "possibly_missed")
    assert p["label"] == "Possibly left out of the letter (second pass, watching only)"
    assert problems[0]["id"] == "possibly_missed"
    ex = p["examples"][0]
    assert ex["what"] == ('"Picture day" on 2026-10-20 is in the email "Fall photos" '
                          "but was not in the letter.")
    assert (ex["source_id"], ex["mailbox"], ex["quote"]) == ("g7", "u1", "Picture day is Oct 20")
    stub_added = dict(stub.note_examples(None, None))
    stub_added["items"][0]["added"] = True
    stub.note_examples = lambda db, day: stub_added
    p2 = next(x for x in mn.build_problems(ev, [], letters, DAY) if x["id"] == "possibly_missed")
    assert p2["label"] == "Items the second pass found missing"
    assert p2["examples"][0]["what"].endswith("It was added before sending.")
    # compose() puts the counts in the facts without changing facts()'s signature
    note = mn.compose(ev, db, DAY.isoformat(), writer=lambda prompt: None)
    assert note["facts"]["second_pass_before_sending"] == {
        "letters_checked": 40, "could_not_check": 2, "possible_missed_items": 1}


def test_lookups_that_raise_leave_the_note_as_it_was(monkeypatch):
    import sys
    import types
    stub = types.ModuleType("missed_item_check")

    def boom(*a, **k):
        raise RuntimeError("model down")
    stub.note_examples = boom
    monkeypatch.setitem(sys.modules, "missed_item_check", stub)
    db = FakeDB()
    db.add_letter("u1", "jp@x.com", LETTER)
    letters = mn.letters_for_day(db, DAY)
    ev = _ev()
    ev["_db"] = db
    baseline = mn.build_problems(_ev(), [], letters, DAY)
    assert mn.build_problems(ev, [], letters, DAY) == baseline
    monkeypatch.setitem(sys.modules, "safety_net_alarms", types.ModuleType("safety_net_alarms"))
    note = mn.compose(_ev(), db, DAY.isoformat(), writer=lambda prompt: None)
    assert "second_pass_before_sending" not in note["facts"]
    assert "connected_inboxes_gone_quiet" not in note["facts"]
