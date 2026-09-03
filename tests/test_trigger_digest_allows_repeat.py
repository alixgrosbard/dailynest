"""The dashboard "send a digest now" button always sends (2026-09-02).

The founder clicked it at 2:54pm ET and got nothing: the duplicate-send
guard read "already has today's letter (sent 11:01)" and skipped a
deliberate manual send. A person's own click is a deliberate re-send;
the double-click cases are already caught by the route's own guards (a
send in the last five minutes, a job still running).
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_server as ws
from database import Database


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'trig.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    d = Database(db_path=path)
    monkeypatch.setattr(ws, 'Database', lambda *a, **k: d)
    ws.app.config['TESTING'] = True
    return d


def _user(db, hours_since_letter=None):
    uid = db.create_user('alix@example.com', 'g-alix', 'Alix')
    db.update_user(uid, onboarding_complete=1, grandfathered=1, is_active=1,
                   digest_time='07:00', display_name='Alix')
    if hours_since_letter is not None:
        sent = (datetime.now() - timedelta(hours=hours_since_letter)
                ).strftime('%Y-%m-%d %H:%M:%S')
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO digest_history (user_id, email_count, items_extracted, "
                "digest_content, sent_at) VALUES (?, 1, 1, 'x', ?)", (uid, sent))
    return uid


def _click(monkeypatch, uid):
    calls = []
    import main

    def fake_run(user_id, **kw):
        calls.append((user_id, kw))
        return None
    monkeypatch.setattr(main, 'run_digest_for_user', fake_run)

    class _SyncThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self._t, self._a, self._k = target, args, (kwargs or {})

        def start(self):
            self._t(*self._a, **self._k)
    monkeypatch.setattr(ws.threading, 'Thread', _SyncThread)
    from flask import session
    with ws.app.test_request_context('/trigger-digest', method='POST'):
        session['user_id'] = uid
        ws.trigger_digest()
    return calls


def test_a_click_hours_after_the_morning_letter_sends_anyway(db, monkeypatch):
    uid = _user(db, hours_since_letter=8)
    calls = _click(monkeypatch, uid)
    assert len(calls) == 1
    assert calls[0][0] == uid
    assert calls[0][1]['allow_repeat'] is True
    assert calls[0][1]['_job_trigger_source'] == 'manual'


def test_a_click_within_five_minutes_of_a_letter_is_still_refused(db, monkeypatch):
    uid = _user(db, hours_since_letter=0.02)
    assert _click(monkeypatch, uid) == []


def test_repeat_flag_short_circuits_the_duplicate_guard():
    import main
    assert main._already_sent_recently(
        None, 'u', 'j', 'alix@example.com', allow_repeat=True) is False
