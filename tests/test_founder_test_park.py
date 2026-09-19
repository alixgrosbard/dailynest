"""The founder's test door for the parked-letter editor (2026-09-02).

`/admin/freeze/build?user=alixgrosbard@gmail.com&founder_test=1&execute=1`
builds her real letter and parks it so she can try the review email, the
rows page, Hide and Save title on a real letter. A test park is looked at
and edited, never mailed: the releaser retires it at its slot, and it
never blocks her real next letter from being built.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import first_letter_freeze as flf
import parked_letter_review as plr
from database import Database

FOUNDER = 'alixgrosbard@gmail.com'


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'ft.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'ft-secret')
    monkeypatch.setenv('FIRST_LETTER_FREEZE', '1')
    monkeypatch.delenv('PARKED_LETTER_EDIT_ENABLED', raising=False)
    flf._founder_test_users.clear()
    return Database(db_path=path)


def _reason(founder_test=True, release_at=None):
    release_at = release_at or (datetime.now(timezone.utc) + timedelta(hours=10)).isoformat()
    return flf.REASON_PREFIX + '|' + json.dumps(
        {'release_at': release_at, 'founder_test': founder_test})


class _Sender:
    pass


def test_only_the_founder_can_request_a_test(db):
    alix = {'id': 'u-alix', 'email': FOUNDER}
    meg = {'id': 'u-meg', 'email': 'meg@example.com'}
    assert flf.request_founder_test(alix) is True
    assert flf.request_founder_test(meg) is False
    assert 'u-alix' in flf._founder_test_users
    assert 'u-meg' not in flf._founder_test_users


def test_marked_founder_build_parks_as_a_test_and_spends_the_marker(db, monkeypatch):
    uid = db.create_user(FOUNDER, 'g-alix', 'Alix')
    user = db.get_user(uid)
    # Past her first letters and not in a cohort: an ordinary freeze
    # build refuses to park.
    monkeypatch.setattr(flf, 'within_first_letters', lambda *a, **k: False)
    monkeypatch.setattr(flf, 'in_cohort', lambda *a, **k: False)
    s = _Sender()
    assert flf.maybe_mark_sender(s, db, user, 'job-1', trigger_source='freeze_build') is False
    assert not hasattr(s, '_freeze_park')
    flf.request_founder_test(user)
    s = _Sender()
    assert flf.maybe_mark_sender(s, db, user, 'job-2', trigger_source='freeze_build') is True
    assert s._freeze_park['founder_test'] is True
    assert s._freeze_park['release_at']
    # The marker is spent: a retry of a killed test build cannot park,
    # and arm_sender_for_job then refuses the early send.
    s2 = _Sender()
    assert flf.maybe_mark_sender(s2, db, user, 'job-3', trigger_source='freeze_build') is False
    with pytest.raises(RuntimeError):
        flf.arm_sender_for_job(s2, db, user, 'job-3', trigger_source='freeze_build')


def test_test_hold_is_reviewable_but_never_blocks_the_real_letter(db):
    uid = db.create_user(FOUNDER, 'g-alix', 'Alix')
    hold_id = db.create_held_digest(uid, FOUNDER, _reason(), '<html>t</html>',
                                    subject='s', text_body='t', recipients='[]')
    assert flf.is_founder_test_hold(_reason())
    assert not flf.is_founder_test_hold(_reason(founder_test=False))
    assert flf.is_reviewable_freeze_hold(_reason())
    assert flf.open_freeze_hold(db, uid)['id'] == hold_id
    assert flf.skip_for_open_freeze(db, uid, job_id=None) is False
    # A real parked letter still suppresses a rebuild.
    db.update_held_digest_status(hold_id, 'superseded')
    db.create_held_digest(uid, FOUNDER, _reason(founder_test=False), '<html>r</html>',
                          subject='s', text_body='t', recipients='[]')
    assert flf.skip_for_open_freeze(db, uid, job_id=None) is True


def test_review_email_labels_the_test_letter(db):
    uid = db.create_user(FOUNDER, 'g-alix', 'Alix')
    db.create_held_digest(uid, FOUNDER, _reason(), '<html>t</html>',
                          subject='s', text_body='t', recipients='[]')
    report = plr.build_report(db)
    letter = report['letters'][0]
    assert letter['test_park'] is True
    assert 'TEST, never mails' in letter['localpart']
    assert letter['release_et'].startswith('retires ')
    assert 'TEST, never mails' in plr.render_html(report)


# --------------------------------------------------------------- route --

@pytest.fixture
def client(db, monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'k')
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def test_founder_test_build_bypasses_only_the_scheduling_refusals(client, db, monkeypatch):
    uid = db.create_user(FOUNDER, 'g-alix', 'Alix')
    # She has today's letter and is past her first letters: an ordinary
    # build refuses on both counts.
    import digest_recovery as dr
    monkeypatch.setattr(dr, 'has_letter_today', lambda *a, **k: True)
    monkeypatch.setattr(flf, 'within_first_letters', lambda *a, **k: False)
    r = client.get(f'/admin/freeze/build?key=k&user={FOUNDER}')
    assert r.status_code == 409
    r = client.get(f'/admin/freeze/build?key=k&user={FOUNDER}&founder_test=1')
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['status'] == 'dry_run' and body['founder_test'] is True
    # Execute marks her and dispatches one build.
    dispatched = []
    monkeypatch.setattr(flf, '_dispatch', lambda db_, user_id: dispatched.append(user_id) or 'job-9')
    r = client.get(f'/admin/freeze/build?key=k&user={FOUNDER}&founder_test=1&execute=1')
    assert r.status_code == 200 and r.get_json()['job_id'] == 'job-9'
    assert dispatched == [uid]
    assert uid in flf._founder_test_users


def test_founder_test_is_refused_for_anyone_else_and_when_quiet(client, db, monkeypatch):
    db.create_user('meg@example.com', 'g-meg', 'Meg')
    r = client.get('/admin/freeze/build?key=k&user=meg@example.com&founder_test=1')
    assert r.status_code == 403
    db.create_user(FOUNDER, 'g-alix', 'Alix')
    import digest_recovery as dr
    monkeypatch.setattr(dr, '_intentionally_quiet', lambda *a, **k: 'digests stopped')
    r = client.get(f'/admin/freeze/build?key=k&user={FOUNDER}&founder_test=1')
    assert r.status_code == 409
    assert 'intentionally quiet' in ' '.join(r.get_json()['reasons'])


def test_releaser_retires_a_due_test_park_and_mails_nothing(db, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    uid = db.create_user(FOUNDER, 'g-alix', 'Alix')
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    due = db.create_held_digest(uid, FOUNDER, _reason(release_at=past), '<html>due</html>',
                                subject='s', text_body='t', recipients=json.dumps([FOUNDER]))
    later = db.create_held_digest(uid, 'x@example.com', _reason(release_at=future),
                                  '<html>later</html>', subject='s', text_body='t',
                                  recipients=json.dumps(['x@example.com']))
    sends = []
    monkeypatch.setattr(web_server, '_send_held_digest_snapshot',
                        lambda hold, recipients, **kwargs: sends.append(hold['id']) or (list(recipients), []))
    web_server._release_expired_review_holds()
    assert sends == []
    assert db.get_held_digest(due)['status'] == 'superseded'
    assert db.get_held_digest(later)['status'] == 'held'
