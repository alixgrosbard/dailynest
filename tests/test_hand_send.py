"""A letter mailed by hand goes THROUGH the app, so nobody gets two.

Carly Braathen, 2026-09-07 (Labor Day), her first morning. Her 7am build
was still writing at 8:28am ET, so an agent hand-built a clean letter and
mailed it straight through the Resend API. Nothing wrote a digest_history
row. Every same-day guard reads that table, so the app believed she had
never been mailed: the watchdog restarted her stuck build twice, the third
try finished in 17 minutes and mailed her a second, weaker letter at
2:20pm ET.

hand_send.send_hand_letter mails exact HTML through the normal path and
writes the row every guard reads. hand_send.record_external_letter is the
repair when a letter already went out some other way.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_recovery
import hand_send
from database import Database

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = '<html><body><p>Labor Day: no school. Backpack Reading tomorrow.</p></body></html>'
SUBJECT = 'Labor Day — no school today · Backpack Reading starts tomorrow'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'hand.db'))


def _family(db, email='carlykbraathen@gmail.com', tz='America/Chicago',
            digest_time='07:00'):
    uid = 'u-' + email.split('@')[0]
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, google_id, email, is_active, timezone, "
            "digest_time) VALUES (?, ?, ?, 1, ?, ?)",
            (uid, 'g-' + uid, email, tz, digest_time))
    return db.get_user(uid)


def _age_job(db, job_id, minutes):
    when = (datetime.now(timezone.utc) - timedelta(minutes=minutes)
            ).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute("UPDATE digest_jobs SET created_at = ? WHERE id = ?",
                     (when, job_id))


def _status(db, job_id):
    with db._connection() as conn:
        row = conn.execute("SELECT status FROM digest_jobs WHERE id = ?",
                           (job_id,)).fetchone()
    return row[0] if row else None


def _history(db, uid):
    with db._connection() as conn:
        return conn.execute(
            "SELECT id, sent_at, digest_state, subject FROM digest_history "
            "WHERE user_id = ? ORDER BY id", (uid,)).fetchall()


class FakeSend:
    """Stands in for web_server._send_held_digest_snapshot."""

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def __call__(self, hold, recipients):
        self.calls.append((hold, list(recipients)))
        if self.fail:
            return [], [{'to': r, 'error': 'resend down'} for r in recipients]
        return list(recipients), []


def _now():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------ the hole

def test_guards_are_blind_to_a_letter_sent_outside_the_app(db, monkeypatch):
    """THE ANCHOR. A letter that bypassed the app leaves no history row,
    so the app is certain the family has not been mailed and its own
    build sends a second one. This is what happened to Carly."""
    import main
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    user = _family(db)
    # (an agent mails her through Resend here; the app never hears)
    assert digest_recovery.has_letter_today(db, user, _now()) is False
    job = db.create_digest_job(user['id'], trigger_source='scheduled')
    assert main._already_sent_recently(db, user['id'], job, user['email']) is False


# ------------------------------------------------------- the front door

def test_hand_send_writes_the_row_every_guard_reads(db, monkeypatch):
    import main
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    user = _family(db)
    stuck = db.create_digest_job(user['id'], trigger_source='scheduled')
    _age_job(db, stuck, 45)                 # the 7am build, still grinding

    send = FakeSend()
    out = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)

    assert out['status'] == 'sent'
    assert out['sent_to'] == [user['email']]
    rows = _history(db, user['id'])
    assert len(rows) == 1
    assert rows[0][2] == 'hand_sent'
    assert rows[0][3] == SUBJECT
    assert _status(db, out['job_id']) == 'success'

    # every same-day guard now sees the letter
    assert digest_recovery.has_letter_today(db, user, _now()) is True
    # the build still in flight skips at its own send point ...
    assert main._already_sent_recently(db, user['id'], stuck, user['email']) is True
    # ... and if it had been left to the watchdog, it resolves as sent
    # instead of being retried into a second letter.
    later = db.create_digest_job(user['id'], trigger_source='scheduled')
    _age_job(db, later, 45)
    assert db.expire_stale_digest_jobs() == []
    assert _status(db, later) == 'success'


def test_the_send_goes_through_the_normal_exact_bytes_path(db):
    """Same hold-shaped send a released freeze uses: co-parent footers and
    Resend idempotency come for free, and the HTML is untouched."""
    user = _family(db)
    send = FakeSend()
    hand_send.send_hand_letter(db, user, SUBJECT, HTML, text='plain', send=send)
    (hold, recipients), = send.calls
    assert hold['html'] == HTML
    assert hold['text_body'] == 'plain'
    assert hold['subject'] == SUBJECT
    assert hold['user_id'] == user['id']
    assert hold['id'].startswith(f"hand/{user['id']}/")
    assert recipients == [user['email']]


def test_second_hand_send_same_slot_is_refused_unless_repeat(db):
    user = _family(db)
    send = FakeSend()
    assert hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)['status'] == 'sent'

    again = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)
    assert again['status'] == 'refused'
    assert 'already has' in again['reason']
    assert len(send.calls) == 1, 'a refused send must not reach Resend'
    assert len(_history(db, user['id'])) == 1

    third = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send,
                                       repeat=True)
    assert third['status'] == 'sent'
    assert len(send.calls) == 2
    first_id, second_id = send.calls[0][0]['id'], send.calls[1][0]['id']
    assert first_id != second_id, (
        'a deliberate second copy needs its own idempotency key or Resend '
        'silently drops it')


def test_co_parents_get_the_letter_and_holder_only_narrows(db):
    user = _family(db)
    db.add_recipient(user['id'], 'dad@example.com', name='Dad')
    send = FakeSend()
    out = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)
    assert out['sent_to'] == [user['email'], 'dad@example.com']

    user2 = _family(db, 'solo@example.com')
    db.add_recipient(user2['id'], 'nanny@example.com', name='Nanny')
    out2 = hand_send.send_hand_letter(db, user2, SUBJECT, HTML, send=send,
                                      holder_only=True)
    assert out2['sent_to'] == [user2['email']]


def test_a_failed_send_records_nothing(db):
    """No letter reached her: no history row (or the real build would be
    blocked and she would get nothing), job marked failed."""
    user = _family(db)
    out = hand_send.send_hand_letter(db, user, SUBJECT, HTML,
                                     send=FakeSend(fail=True))
    assert out['status'] == 'failed'
    assert _history(db, user['id']) == []
    assert _status(db, out['job_id']) == 'failed'
    assert digest_recovery.has_letter_today(db, user, _now()) is False


def test_send_honours_stopped_paused_and_off_but_not_a_dead_gmail_token(
        db, monkeypatch):
    user = _family(db)
    send = FakeSend()
    for reason in ('holder stopped digests', 'vacation pause',
                   'digests paused', 'account off'):
        monkeypatch.setattr(digest_recovery, '_intentionally_quiet',
                            lambda *a, _r=reason: _r)
        out = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)
        assert out['status'] == 'refused', reason
        assert reason in out['reason']
    assert send.calls == []

    # The letter is already written; a dead Gmail token is no reason to
    # withhold it.
    monkeypatch.setattr(digest_recovery, '_intentionally_quiet',
                        lambda *a: 'needs to reconnect Gmail')
    out = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)
    assert out['status'] == 'sent'


def test_plan_is_read_only(db):
    user = _family(db)
    p = hand_send.plan(db, user, SUBJECT, HTML)
    assert p['would_refuse'] is False
    assert p['recipients'] == [user['email']]
    assert p['html_bytes'] == len(HTML)
    assert _history(db, user['id']) == []
    with db._connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM digest_jobs").fetchone()[0]
    assert n == 0


# ------------------------------------------------------------ the repair

def test_record_external_letter_backdates_and_resolves_the_stuck_build(db):
    """Carly's shape, repaired: her 12:00 UTC build is still 'running',
    the hand letter went out at 12:28 through Resend directly. Recording
    it at 12:28 makes the watchdog mark the build sent instead of
    retrying it, and every guard sees a letter."""
    user = _family(db)
    stuck = db.create_digest_job(user['id'], trigger_source='scheduled')
    _age_job(db, stuck, 60)
    went = (_now() - timedelta(minutes=32)).replace(microsecond=0)

    out = hand_send.record_external_letter(
        db, user, SUBJECT, sent_at=went.isoformat().replace('+00:00', 'Z'),
        note='sent by an agent through Resend')

    assert out['status'] == 'recorded'
    assert out['sent_at_utc'] == went.strftime('%Y-%m-%d %H:%M:%S')
    rows = _history(db, user['id'])
    assert len(rows) == 1
    assert str(rows[0][1])[:19] == went.strftime('%Y-%m-%d %H:%M:%S')
    assert rows[0][2] == 'external_send'
    assert digest_recovery.has_letter_today(db, user, _now()) is True
    assert db.expire_stale_digest_jobs() == []
    assert _status(db, stuck) == 'success'
    assert _status(db, out['job_id']) == 'success'


def test_record_external_rejects_a_bad_timestamp(db):
    user = _family(db)
    out = hand_send.record_external_letter(db, user, SUBJECT,
                                           sent_at='yesterday-ish')
    assert out['status'] == 'error'
    assert _history(db, user['id']) == []


def test_record_external_without_a_time_means_now(db):
    user = _family(db)
    out = hand_send.record_external_letter(db, user, SUBJECT)
    assert out['status'] == 'recorded'
    stamp = datetime.strptime(out['sent_at_utc'], '%Y-%m-%d %H:%M:%S')
    assert abs((datetime.utcnow() - stamp).total_seconds()) < 120


# ------------------------------------------------ Bugbot on PR #352

def test_two_slot_family_gets_a_fresh_resend_key_per_slot(db):
    """A 7am + 7pm family: the morning hand letter and the evening one
    must NOT share a Resend idempotency key, or the evening send is a
    silent replay of the morning bytes that the app then records as a
    second delivered letter."""
    import pytz
    user = _family(db, digest_time='07:00,19:00')
    tz = pytz.timezone('America/Chicago')
    morning = tz.localize(datetime(2026, 9, 7, 7, 30)).astimezone(timezone.utc)
    evening = tz.localize(datetime(2026, 9, 7, 19, 30)).astimezone(timezone.utc)
    send = FakeSend()
    a = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send, now=morning)
    assert a['status'] == 'sent'
    # the rows are stamped by the real clock; file them under the morning
    stamp = morning.strftime('%Y-%m-%d %H:%M:%S')
    db.set_digest_history_sent_at(a['history_id'], stamp)
    db.backdate_digest_job(a['job_id'], stamp)
    # the evening slot has no letter yet, so a second hand send is allowed ...
    assert hand_send.plan(db, user, SUBJECT, HTML, now=evening)['would_refuse'] is False
    b = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send, now=evening)
    assert b['status'] == 'sent'
    # ... and it goes out under its own key
    ids = [hold['id'] for hold, _ in send.calls]
    assert len(ids) == 2 and ids[0] != ids[1], ids
    # a same-slot retry keeps the SAME key (Resend folds a true repeat)
    again = hand_send.hand_hold(user, SUBJECT, HTML, now=morning)
    assert again['id'] == ids[0]


def test_recording_last_slots_letter_does_not_serve_todays_slot(db):
    """Recording yesterday's letter after today's send time must leave
    today's guards saying 'no letter yet' -- the job row is filed under
    the slot the letter belonged to, not the slot the record was typed in."""
    import pytz
    user = _family(db)
    tz = pytz.timezone('America/Chicago')
    went = tz.localize(datetime(2026, 9, 6, 7, 5)).astimezone(timezone.utc)
    now = tz.localize(datetime(2026, 9, 7, 9, 0)).astimezone(timezone.utc)
    out = hand_send.record_external_letter(
        db, user, SUBJECT, sent_at=went.isoformat(), now=now)
    assert out['status'] == 'recorded'
    with db._connection() as conn:
        row = conn.execute(
            "SELECT created_at, completed_at, status FROM digest_jobs WHERE id = ?",
            (out['job_id'],)).fetchone()
    assert str(row[0])[:19] == went.strftime('%Y-%m-%d %H:%M:%S')
    assert str(row[1])[:19] == went.strftime('%Y-%m-%d %H:%M:%S')
    assert row[2] == 'success'
    # yesterday's slot: served. today's slot: still owed.
    assert digest_recovery.has_letter_today(db, user, went + timedelta(minutes=30)) is True
    assert digest_recovery.has_letter_today(db, user, now) is False


def test_both_backends_can_backdate_a_job_row():
    for name in ('database.py', 'database_pg.py'):
        src = open(os.path.join(ROOT, name), encoding='utf-8').read()
        assert 'def backdate_digest_job(self, job_id, stamp: str)' in src, name
        assert 'UPDATE digest_jobs SET created_at' in src, name


def test_delivered_but_unrecorded_is_never_a_success(db, monkeypatch):
    """Resend took the letter, the history write died: the guards are
    blind (Carly again), so the answer is loud, the job is 'failed' with
    the repair door in it, and the status is not 'sent'."""
    user = _family(db)
    calls = {'n': 0}

    def boom(*a, **k):
        calls['n'] += 1
        raise RuntimeError('disk full')
    monkeypatch.setattr(db, 'log_digest', boom)
    out = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=FakeSend())
    assert out['status'] == 'sent_unrecorded'
    assert out['history_id'] is None
    assert out['sent_to'] == [user['email']]
    assert calls['n'] == 3                      # it tried, then said so
    assert _status(db, out['job_id']) == 'failed'
    with db._connection() as conn:
        err = conn.execute("SELECT error FROM digest_jobs WHERE id = ?",
                           (out['job_id'],)).fetchone()[0]
    assert 'record-letter-sent' in err and 'DELIVERED' in err


def test_no_job_is_left_running_while_the_letter_is_in_flight(db):
    """A 'running' admin job that a crash orphans mid-send is a job the
    watchdog retries as a FULL digest -- a second, different letter. So
    the job row is opened and closed only after Resend has answered."""
    user = _family(db)
    seen = {}

    def send(hold, recipients, **kwargs):
        seen['job_at_send'] = db.get_latest_digest_job(user['id'])
        return list(recipients), []
    out = hand_send.send_hand_letter(db, user, SUBJECT, HTML, send=send)
    assert out['status'] == 'sent'
    assert seen['job_at_send'] is None
    assert _status(db, out['job_id']) == 'success'


def test_parse_sent_at_reads_the_shapes_people_type():
    assert hand_send.parse_sent_at('2026-09-07T12:28:54Z') == '2026-09-07 12:28:54'
    assert hand_send.parse_sent_at('now') == hand_send.parse_sent_at('')
    assert hand_send.parse_sent_at('NOW') is not None
    assert hand_send.parse_sent_at('2026-09-07T12:28:54+00:00') == '2026-09-07 12:28:54'
    assert hand_send.parse_sent_at('2026-09-07 12:28') == '2026-09-07 12:28:00'
    assert hand_send.parse_sent_at('2026-09-07T08:28:54-04:00') == '2026-09-07 12:28:54'
    assert hand_send.parse_sent_at('2026-09-07 12:28:54') == '2026-09-07 12:28:54'
    assert hand_send.parse_sent_at('nope') is None


def test_both_backends_can_redate_a_history_row():
    """Measurement-parity: the dark Postgres twin carries the same door."""
    for name in ('database.py', 'database_pg.py'):
        src = open(os.path.join(ROOT, name), encoding='utf-8').read()
        assert 'def set_digest_history_sent_at(self, history_id, sent_at: str)' in src, name
        assert 'UPDATE digest_history SET sent_at' in src, name


def test_the_rule_is_written_down_for_every_agent():
    for name in ('AGENTS.md', 'CLAUDE.md'):
        text = open(os.path.join(ROOT, name), encoding='utf-8').read()
        assert 'Never mail a customer outside the app' in text, name
        assert '/admin/send-letter' in text, name
        assert '/admin/record-letter-sent' in text, name


# --------------------------------------------------------------- the doors

@pytest.fixture
def client(monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


KEY = 'test-admin-key'


@pytest.fixture
def wired(db, monkeypatch):
    import web_server
    user = _family(db)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    send = FakeSend()
    monkeypatch.setattr(web_server, '_send_held_digest_snapshot', send)
    return user, send


def _post(client, body, key=KEY):
    url = '/admin/send-letter' + (f'?key={key}' if key else '')
    return client.post(url, json=body)


def test_send_letter_needs_the_key(client, wired):
    user, _ = wired
    body = {'user': user['email'], 'subject': SUBJECT, 'html': HTML}
    assert _post(client, body, key='').status_code == 404
    assert _post(client, body, key='nope').status_code == 404


def test_send_letter_wants_json_and_all_three_fields(client, wired):
    user, _ = wired
    r = client.post(f'/admin/send-letter?key={KEY}',
                    data={'user': user['email']})
    assert r.status_code == 415
    r = _post(client, {'user': user['email'], 'subject': SUBJECT})
    assert r.status_code == 400
    r = _post(client, {'user': 'nobody@example.com', 'subject': SUBJECT,
                       'html': HTML})
    assert r.status_code == 404


def test_send_letter_is_a_dry_run_by_default(client, wired, db):
    user, send = wired
    r = _post(client, {'user': user['email'], 'subject': SUBJECT, 'html': HTML})
    assert r.status_code == 200
    body = r.get_json()
    assert body['status'] == 'dry_run'
    assert body['would_refuse'] is False
    assert body['recipients'] == [user['email']]
    assert send.calls == []
    assert _history(db, user['id']) == []


def test_send_letter_execute_sends_once_then_refuses(client, wired, db):
    user, send = wired
    body = {'user': user['email'], 'subject': SUBJECT, 'html': HTML,
            'execute': True}
    r = _post(client, body)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['status'] == 'sent'
    assert len(send.calls) == 1
    assert len(_history(db, user['id'])) == 1

    r = _post(client, body)
    assert r.status_code == 409
    assert r.get_json()['status'] == 'refused'
    assert len(send.calls) == 1

    body['repeat'] = True
    r = _post(client, body)
    assert r.status_code == 200
    assert len(send.calls) == 2


def test_send_letter_reports_a_failed_send(client, wired, db):
    user, send = wired
    send.fail = True
    r = _post(client, {'user': user['email'], 'subject': SUBJECT,
                       'html': HTML, 'execute': True})
    assert r.status_code == 502
    assert r.get_json()['status'] == 'failed'
    assert _history(db, user['id']) == []


def test_send_letter_delivered_but_unrecorded_is_a_500(client, wired, db, monkeypatch):
    user, send = wired
    # type(db): on Postgres `Database()` is a PostgresDatabase.
    monkeypatch.setattr(type(db), 'log_digest',
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db')))
    r = _post(client, {'user': user['email'], 'subject': SUBJECT,
                       'html': HTML, 'execute': True})
    assert r.status_code == 500
    body = r.get_json()
    assert body['status'] == 'sent_unrecorded'
    assert body['next_step'] == '/admin/record-letter-sent'


def test_record_letter_sent_door(client, wired, db):
    user, _ = wired
    stuck = db.create_digest_job(user['id'], trigger_source='scheduled')
    _age_job(db, stuck, 60)
    went = (_now() - timedelta(minutes=30)).strftime('%Y-%m-%dT%H:%M:%SZ')

    r = client.get(f'/admin/record-letter-sent?key={KEY}&user={user["email"]}'
                   f'&subject=x&sent_at={went}')
    assert r.status_code == 200
    assert r.get_json()['status'] == 'dry_run'
    assert r.get_json()['guards_saw_a_letter_before'] is False
    assert _history(db, user['id']) == []

    r = client.get(f'/admin/record-letter-sent?key={KEY}&user={user["email"]}'
                   f'&subject=x&sent_at={went}&execute=1')
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['status'] == 'recorded'
    assert body['guards_see_a_letter_now'] is True
    assert len(_history(db, user['id'])) == 1
    assert db.expire_stale_digest_jobs() == []
    assert _status(db, stuck) == 'success'


def test_record_letter_sent_rejects_a_bad_time_and_needs_the_key(client, wired):
    user, _ = wired
    r = client.get(f'/admin/record-letter-sent?user={user["email"]}&execute=1')
    assert r.status_code == 404
    r = client.get(f'/admin/record-letter-sent?key={KEY}&user={user["email"]}'
                   f'&sent_at=tuesday&execute=1')
    assert r.status_code == 400
