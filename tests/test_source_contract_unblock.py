"""A source-contract review hold never blocks a family's next letters, and a
See email link proven bad is disabled before send instead of withholding the
letter (jfasbender, Oct 19 - Nov 1 2026: one over-long link, 13 days silent)."""
import json
from datetime import timedelta

import first_letter_freeze as flf

BASE = "https://dailynest.io"


def _db(tmp_path):
    from database import Database
    return Database(db_path=str(tmp_path / "d.db"))


def _park(db, uid, meta, status='held'):
    hid = db.replace_held_digest(uid, 'o@example.com', flf.REASON_PREFIX + '|' + json.dumps(meta),
                                 '<p>x</p>', subject='S', text_body='x',
                                 recipients=json.dumps(['o@example.com']),
                                 replace_reason_prefixes=(flf.REASON_PREFIX,))
    if status != 'held':
        assert db.transition_held_digest_status(hid, 'held', status)
    return hid


def test_a_waiting_source_contract_hold_is_retired_and_stops_blocking(tmp_path):
    db = _db(tmp_path)
    uid = db.create_user('o@example.com', 'g', 'O')
    hid = _park(db, uid, {'release_at': '2027-10-19T06:29:40+00:00', 'source_contract_hold': True})
    assert flf.open_freeze_hold(db, uid) is None
    assert db.get_held_digest(hid)['status'] == 'superseded'
    assert flf.skip_for_open_freeze(db, uid) is False


def test_an_ordinary_parked_letter_still_blocks(tmp_path):
    db = _db(tmp_path)
    uid = db.create_user('o@example.com', 'g', 'O')
    hid = _park(db, uid, {'release_at': '2026-11-02T12:01:00+00:00'})
    assert flf.open_freeze_hold(db, uid)['id'] == hid
    assert db.get_held_digest(hid)['status'] == 'held'


def test_a_releasing_source_contract_hold_is_left_alone(tmp_path):
    db = _db(tmp_path)
    uid = db.create_user('o@example.com', 'g', 'O')
    hid = _park(db, uid, {'release_at': '2027-10-19T06:29:40+00:00', 'source_contract_hold': True},
                status='releasing')
    row = flf.open_freeze_hold(db, uid)
    assert row is None or row['id'] == hid
    assert db.get_held_digest(hid)['status'] == 'releasing'


def test_an_over_long_see_email_link_is_disabled_and_the_letter_sends(tmp_path, monkeypatch):
    import email_service
    from digest_sender import DigestSender

    monkeypatch.setenv("DIGEST_SAFETY_GATE_ENABLED", "0")
    monkeypatch.setenv("QUIET_START_EMAIL", "0")
    db = _db(tmp_path)
    owner_id = db.create_user("owner@example.com", "g-owner", "Owner")
    sender = DigestSender(None, BASE, db, user_id=owner_id)
    sender._maybe_send_quiet_start = lambda _recipients: False
    long_href = BASE + "/email/abc?q=" + "a" * 13000
    bad = f'<p>Row</p><a href="{long_href}">See email</a>'
    monkeypatch.setattr(sender, "_generate_html", lambda parsed, count: bad)
    sent = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: sent.append(kwargs) or {"id": "r-1"})
    date = (sender._v2_now_local() + timedelta(days=1)).strftime("%Y-%m-%d")
    parsed = {"summary": "Tomorrow",
              "events": [{"title": "Tomorrow event", "date": date, "child": "Jack"}],
              "action_items": [], "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    sender.generate_and_send(["owner@example.com"], parsed, 1)
    assert sent, "the letter must send"
    html = sent[0].get('html_body') or sent[0].get('html') or ''
    assert long_href not in html
    assert 'Original email unavailable' in html
    assert getattr(sender, '_source_contract_hold_id', None) is None
