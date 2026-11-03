"""Fix a parked letter's rows before it mails (parked_letter_edit.py).

Becky's 12pm letter shipped two paragraph-length to-dos because the only
doors on a parked letter were discard (same code, same letter) and a raw
HTML box. Now the rows are saved next to the parked bytes, the review
email and a signed page carry Hide / Save title, and each edit re-renders
in place from the saved rows with no inbox and no model.
"""
import datetime as _dt
import json
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import parked_letter_edit as ple
import parked_letter_review as plr
from database import Database


# ------------------------------------------------------------ fixtures --

@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'edit.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'edit-secret')
    monkeypatch.delenv('PARKED_LETTER_EDIT_ENABLED', raising=False)
    monkeypatch.delenv('PARKED_LETTER_REVIEW_ENABLED', raising=False)
    monkeypatch.delenv('DIGEST_EDITOR_MODE', raising=False)
    return Database(db_path=path)


def _freeze_reason(release_at='2026-09-02T23:01:00+00:00'):
    import first_letter_freeze as flf
    return flf.REASON_PREFIX + '|' + json.dumps({'release_at': release_at})


# The build clock is today, like _day(): a fixed 2026-09-02 clock put _day(4)
# past that build's 60-day window on 2026-10-29 and the row stopped rendering.
def _build_clock():
    return datetime.combine(_dt.date.today(), datetime.min.time(),
                            tzinfo=timezone.utc).replace(hour=14, minute=5)


def _day(offset):
    return (_dt.date.today() + _dt.timedelta(days=offset)).isoformat()


def _parsed():
    return {
        'events': [{
            'title': 'First day at Riverside', 'date': _day(3), 'time': '',
            'child': 'Paisley', 'description': 'Doors open at 8.',
            'gmail_id': 'e-1', 'source_email_id': 'e-1',
            'source_subject': 'Welcome back', 'source_sender': 'Riverside <office@riverside.org>',
            'event_id': 'evt-1',
        }],
        'coming_up': [],
        'action_items': [
            {'task': 'Tip camp staff via the Grazzee app (Bunk 4, $40 each, '
                     'Bunk 7, $40 each) before Friday pickup',
             'deadline': f'{_day(2)} 23:59', 'urgency': 'medium', 'child': 'Millie',
             'gmail_id': 'a-1', 'source_email_id': 'a-1',
             'source_subject': 'Tipping', 'source_sender': 'Camp <hi@camp.org>',
             '_action_id': 'act-1'},
            {'task': 'Sign the media release form', 'deadline': f'{_day(4)} 23:59',
             'urgency': 'medium', 'child': 'Millie',
             'gmail_id': 'a-2', 'source_email_id': 'a-2',
             'source_subject': 'Forms', 'source_sender': 'School <office@school.org>',
             '_action_id': 'act-2'},
        ],
        'items_to_bring': [], 'schedule_changes': [],
        '_email_count': 7,
    }


def _park(db, email='becky@example.com', parsed=None, save=True):
    uid = db.create_user(email, 'g-' + email, 'Becky')
    hold_id = db.create_held_digest(
        uid, email, _freeze_reason(), '<html><!--dn-row-->old</html>',
        subject='Briefing', text_body='t', recipients=json.dumps([email]))
    if save:
        ple.save_rows(hold_id, parsed or _parsed(), 7, [email],
                      now_local=_build_clock().isoformat())
    return uid, hold_id


# ------------------------------------------------------------- signing --

def test_signed_url_verifies_and_a_wrong_token_does_not(db):
    url = ple.signed_rows_url('https://dailynest.io', 42, 'u1')
    assert url.startswith('https://dailynest.io/freeze/rows/42?t=')
    token = url.split('t=')[1]
    assert ple.verify_rows_token(42, 'u1', token)
    assert not ple.verify_rows_token(42, 'u2', token)
    assert not ple.verify_rows_token(43, 'u1', token)
    assert not ple.verify_rows_token(42, 'u1', '')


def test_hide_deep_link_carries_the_row_key(db):
    url = ple.signed_rows_url('https://dailynest.io', 42, 'u1', hide_key='events:0:abcd1234')
    assert '&hide=events%3A0%3Aabcd1234' in url


def test_rows_signature_is_not_the_discard_signature(db):
    rows = ple.signed_rows_url('https://x', 7, 'u').split('t=')[1]
    discard = plr.signed_discard_url('https://x', 7, 'u').split('t=')[1]
    assert rows != discard


# ------------------------------------------------------------- storage --

def test_save_and_load_roundtrip_in_the_database_not_on_the_disk(db, tmp_path):
    import app_state
    ple.save_rows(5, _parsed(), 7, ['a@b.c'], now_local='2026-09-02T14:05:00+00:00')
    assert ple.has_saved_rows(5)
    assert app_state.get('parked_rows:5') is not None
    assert not (tmp_path / 'parked_rows').exists()
    saved = ple.load_rows(5)
    assert saved['email_count'] == 7
    assert saved['recipients'] == ['a@b.c']
    assert saved['parsed']['action_items'][1]['task'] == 'Sign the media release form'
    assert ple.load_rows(6) is None
    assert not ple.has_saved_rows('../etc')


def test_snapshot_is_json_safe_and_a_deep_copy(db):
    parsed = _parsed()
    parsed['events'][0]['when'] = _dt.date(2026, 9, 5)
    snap = ple.snapshot_parsed(parsed)
    snap['events'][0]['title'] = 'changed'
    assert parsed['events'][0]['title'] == 'First day at Riverside'
    assert snap['events'][0]['when'] == '2026-09-05'


# ---------------------------------------------------------------- rows --

def test_list_rows_walks_the_letter_in_order_and_skips_checker_hidden(db):
    parsed = _parsed()
    parsed['action_items'][1]['_check_hidden'] = True
    rows = ple.list_rows({'parsed': parsed})
    assert [r['title'][:12] for r in rows] == ['First day at', 'Tip camp sta']
    assert rows[0]['kind'] == 'events' and rows[0]['label'] == 'event'
    assert rows[1]['kind'] == 'action_items' and rows[1]['label'] == 'to-do'
    assert rows[0]['kid'] == 'Paisley' and rows[0]['store_id'] == 'evt-1'
    assert rows[1]['store_id'] == 'act-1'


def test_a_stale_key_never_resolves_to_a_different_row(db):
    saved = {'parsed': _parsed()}
    key_second = ple.list_rows(saved)[2]['key']
    ple.hide_row(saved, ple.list_rows(saved)[1]['key'])
    # The second to-do is now at index 0; the old key names index 1 with
    # the old fingerprint and must be refused, not applied to whatever
    # sits there now.
    assert ple.find_row(saved, key_second) is None
    assert ple.find_row(saved, 'nonsense') is None
    assert ple.find_row(saved, 'events:9:zzzz') is None


def test_hide_removes_the_row_and_refuses_the_last_one(db):
    saved = {'parsed': _parsed()}
    rows = ple.list_rows(saved)
    kind, row = ple.hide_row(saved, rows[1]['key'])
    assert kind == 'action_items' and row['task'].startswith('Tip camp')
    assert ple.visible_count(saved) == 2
    assert saved['edits'][0]['action'] == 'hide'
    ple.hide_row(saved, ple.list_rows(saved)[0]['key'])
    with pytest.raises(ValueError):
        ple.hide_row(saved, ple.list_rows(saved)[0]['key'])
    assert ple.visible_count(saved) == 1


def test_retitle_cleans_and_refuses_a_too_short_title(db):
    saved = {'parsed': _parsed()}
    key = ple.list_rows(saved)[1]['key']
    kind, row, old = ple.retitle_row(saved, key, '  Tip camp staff  via   Grazzee — by Friday ')
    assert old.startswith('Tip camp staff via the Grazzee')
    assert row['task'] == 'Tip camp staff via Grazzee, by Friday'
    with pytest.raises(ValueError):
        ple.retitle_row(saved, ple.list_rows(saved)[1]['key'], 'no')


# ---------------------------------------------------------------- store --

class _FakeDb:
    def __init__(self):
        self.calls = []

    def mark_event_hidden(self, user_id, event_id, reason):
        self.calls.append(('event', user_id, event_id, reason))
        return True

    def mark_action_hidden(self, user_id, item_id, reason):
        self.calls.append(('action', user_id, item_id, reason))
        return True

    def update_pending_event_title(self, user_id, event_id, title):
        self.calls.append(('retitle-event', user_id, event_id, title))
        return True

    def update_action_item_task(self, user_id, item_id, task):
        self.calls.append(('retitle-action', user_id, item_id, task))
        return True


def test_store_hide_and_retitle_reach_the_right_store_row(db):
    fake = _FakeDb()
    p = _parsed()
    assert ple.store_hide(fake, 'u', 'events', p['events'][0])
    assert ple.store_hide(fake, 'u', 'action_items', p['action_items'][0])
    assert ple.store_retitle(fake, 'u', 'events', p['events'][0], 'New')
    assert ple.store_retitle(fake, 'u', 'action_items', p['action_items'][1], 'Newer')
    assert fake.calls == [
        ('event', 'u', 'evt-1', 'parked_edit'),
        ('action', 'u', 'act-1', 'parked_edit'),
        ('retitle-event', 'u', 'evt-1', 'New'),
        ('retitle-action', 'u', 'act-2', 'Newer'),
    ]
    # A row with no store id is a letter-only edit, not an error.
    assert ple.store_hide(fake, 'u', 'events', {'title': 'x'}) is False
    assert ple.store_hide(fake, 'u', 'schedule_changes', p['events'][0]) is False


def test_db_title_updates_skip_dismissed_rows(db):
    uid = db.create_user('t@example.com', 'g-t', 'T')
    db.add_pending_event('evt-9', 'Old title', '2026-09-10 09:00',
                         user_id=uid, child_name='Paisley')
    assert db.update_pending_event_title(uid, 'evt-9', 'New title')
    with db._connection() as conn:
        assert conn.execute("SELECT title FROM pending_events WHERE event_id='evt-9'"
                            ).fetchone()[0] == 'New title'
        conn.execute("UPDATE pending_events SET dismissed_at = CURRENT_TIMESTAMP "
                     "WHERE event_id='evt-9'")
    assert not db.update_pending_event_title(uid, 'evt-9', 'Third')
    assert not db.update_pending_event_title(uid, 'evt-9', '   ')
    assert not db.update_pending_event_title('someone-else', 'evt-9', 'Steal')


# ------------------------------------------------------ apply_edit e2e --

def test_hide_rerenders_in_place_on_the_same_hold(db):
    uid, hold_id = _park(db)
    key = [r for r in ple.list_rows(ple.load_rows(hold_id))
           if r['title'].startswith('Tip camp')][0]['key']
    out = ple.apply_edit(db, hold_id, 'hide', key)
    assert out['ok'] and out['hold_id'] == hold_id and out['row_count'] == 2
    hold = db.get_held_digest(hold_id)
    assert hold['status'] == 'held'
    assert 'Tip camp staff' not in hold['html']
    assert 'media release form' in hold['html']
    assert 'First day at Riverside' in hold['html']
    assert hold['html'] != '<html><!--dn-row-->old</html>'
    assert hold['text_body'] and 'Tip camp staff' not in hold['text_body']
    # The saved rows moved with it, so a second edit sees the new state.
    saved = ple.load_rows(hold_id)
    assert ple.visible_count(saved) == 2
    assert saved['edits'][0]['action'] == 'hide'
    # No second hold row was minted.
    assert len(db.list_held_digests(status='held', limit=50)) == 1


def test_retitle_rerenders_with_the_new_words(db):
    uid, hold_id = _park(db)
    key = [r for r in ple.list_rows(ple.load_rows(hold_id))
           if r['title'].startswith('Tip camp')][0]['key']
    out = ple.apply_edit(db, hold_id, 'title', key, title='Tip camp staff via the Grazzee app')
    assert out['ok']
    html = db.get_held_digest(hold_id)['html']
    assert 'Tip camp staff via the Grazzee app' in html
    assert 'Bunk 7' not in html


def test_rerender_makes_no_model_call_and_no_gmail(db, monkeypatch):
    import llm_client
    def _boom(*a, **k):
        raise AssertionError('model call during a parked re-render')
    monkeypatch.setattr(llm_client, 'make_client', _boom)
    monkeypatch.setenv('DIGEST_EDITOR_MODE', 'shadow')
    uid, hold_id = _park(db)
    key = ple.list_rows(ple.load_rows(hold_id))[0]['key']
    out = ple.apply_edit(db, hold_id, 'hide', key)
    assert out['ok'] and 'First day at Riverside' not in db.get_held_digest(hold_id)['html']


def test_rerender_uses_the_build_clock_not_now(db):
    """The saved letter carries the clock the build used; the re-render
    pins it so Today / Tomorrow framing cannot drift across midnight."""
    uid, hold_id = _park(db)
    seen = {}
    real = ple.rerender

    def spy(db_, hold, saved, base_url=ple.BASE_URL):
        seen['now_local'] = saved.get('now_local')
        return real(db_, hold, saved, base_url=base_url)
    import digest_sender
    orig = digest_sender.DigestSender.generate_and_send

    def capture(self, *a, **k):
        seen['clock'] = getattr(self, '_v2_local_now_cache', None)
        seen['no_model'] = getattr(self, '_no_model_render', False)
        seen['read_only'] = getattr(self, '_oneshot_read_only', False)
        return orig(self, *a, **k)
    digest_sender.DigestSender.generate_and_send = capture
    try:
        ple.rerender(db, db.get_held_digest(hold_id), ple.load_rows(hold_id))
    finally:
        digest_sender.DigestSender.generate_and_send = orig
    assert seen['clock'] == _build_clock()
    assert seen['no_model'] is True and seen['read_only'] is True


def test_edit_refuses_a_released_hold_and_a_letter_without_saved_rows(db):
    uid, hold_id = _park(db, save=False)
    with pytest.raises(RuntimeError) as e:
        ple.apply_edit(db, hold_id, 'hide', 'events:0:x')
    assert 'before row editing existed' in str(e.value)
    uid2, hold2 = _park(db, email='meg@example.com')
    db.update_held_digest_status(hold2, 'released')
    with pytest.raises(RuntimeError) as e:
        ple.apply_edit(db, hold2, 'hide', 'events:0:x')
    assert 'no longer parked' in str(e.value)


def test_edit_refuses_an_advance_snapshot(db):
    import first_letter_freeze as flf
    uid = db.create_user('l@example.com', 'g-l', 'L')
    hold_id = db.create_held_digest(
        uid, 'l@example.com',
        flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({'release_at': '2026-09-03T11:01:00+00:00'}),
        '<html>x</html>', subject='s', text_body='t', recipients='[]')
    ple.save_rows(hold_id, _parsed(), 1, ['l@example.com'])
    hold, saved, why = ple.editable(db, hold_id)
    assert saved is None and 'not one a person may edit' in why


def test_kill_switch_stops_edits_and_row_saving(db, monkeypatch):
    monkeypatch.setenv('PARKED_LETTER_EDIT_ENABLED', '0')
    assert not ple.edit_enabled()
    uid, hold_id = _park(db)
    with pytest.raises(RuntimeError):
        ple.apply_edit(db, hold_id, 'hide', ple.list_rows(ple.load_rows(hold_id))[0]['key'])
    assert db.get_held_digest(hold_id)['html'] == '<html><!--dn-row-->old</html>'


def test_a_failed_rerender_changes_nothing(db, monkeypatch):
    uid, hold_id = _park(db)
    monkeypatch.setattr(ple, 'rerender', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    key = ple.list_rows(ple.load_rows(hold_id))[0]['key']
    with pytest.raises(RuntimeError):
        ple.apply_edit(db, hold_id, 'hide', key)
    assert db.get_held_digest(hold_id)['html'] == '<html><!--dn-row-->old</html>'
    assert ple.visible_count(ple.load_rows(hold_id)) == 3


# ------------------------------------------------- the park saves rows --

def test_park_saves_the_rows_next_to_the_bytes(db, monkeypatch):
    """The real park branch: a sender armed with _freeze_park stores the
    hold AND a rows file for it, from the pre-render snapshot."""
    from digest_sender import DigestSender
    from oneshot_format import stamp_live_format
    uid = db.create_user('felicia@example.com', 'g-f', 'Felicia')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._oneshot_path = True
    stamp_live_format(s)
    s._freeze_park = {'release_at': '2026-09-02T23:01:00+00:00'}
    parsed = _parsed()
    assert s.generate_and_send(['felicia@example.com'], parsed, 7) is True
    assert getattr(s, '_freeze_parked', False) is True
    hold = db.list_held_digests(status='held', limit=5)[0]
    saved = ple.load_rows(hold['id'])
    assert saved and saved['email_count'] == 7
    assert saved['recipients'] == ['felicia@example.com']
    assert saved['now_local'] and datetime.fromisoformat(saved['now_local']).tzinfo
    # Snapshot is the input BEFORE the render touched titles.
    assert saved['parsed']['action_items'][0]['task'].startswith(
        'Tip camp staff via the Grazzee app (Bunk 4')
    assert len(ple.list_rows(saved)) == 3


def test_park_with_the_switch_off_saves_nothing(db, monkeypatch):
    monkeypatch.setenv('PARKED_LETTER_EDIT_ENABLED', '0')
    from digest_sender import DigestSender
    from oneshot_format import stamp_live_format
    uid = db.create_user('felicia@example.com', 'g-f', 'Felicia')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._oneshot_path = True
    stamp_live_format(s)
    s._freeze_park = {'release_at': '2026-09-02T23:01:00+00:00'}
    assert s.generate_and_send(['felicia@example.com'], _parsed(), 7) is True
    hold = db.list_held_digests(status='held', limit=5)[0]
    assert not ple.has_saved_rows(hold['id'])


# ------------------------------------------------------ review email --

def test_review_email_carries_fix_rows_and_a_hide_link_per_flagged_row(db):
    uid, hold_id = _park(db)
    # Make the parked HTML the real render so the review reads real rows.
    key = ple.list_rows(ple.load_rows(hold_id))[2]['key']
    ple.apply_edit(db, hold_id, 'title', key, title='Sign the media release form')
    report = plr.build_report(db, now=datetime(2026, 9, 2, 12, 0, tzinfo=timezone.utc))
    letter = report['letters'][0]
    assert letter['rows_url'].startswith('https://dailynest.io/freeze/rows/')
    html = plr.render_html(report)
    text = plr.render_text(report)
    assert 'Fix rows' in html and 'fix rows (hide / rename)' in text
    assert 'Discard and rebuild' in html
    for f in letter['flags']:
        # A flagged row whose title matches exactly one saved row gets a link.
        assert f['hide_url'].startswith('https://dailynest.io/freeze/rows/')
        assert '&hide=' in f['hide_url']


def test_review_email_without_saved_rows_has_no_buttons(db):
    uid, hold_id = _park(db, save=False)
    report = plr.build_report(db, now=datetime(2026, 9, 2, 12, 0, tzinfo=timezone.utc))
    letter = report['letters'][0]
    assert letter['rows_url'] == ''
    assert all(f['hide_url'] == '' for f in letter['flags'])
    assert 'Fix rows' not in plr.render_html(report)


# --------------------------------------------------------------- route --

@pytest.fixture
def client(db, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def test_route_404s_without_a_valid_token(client, db):
    uid, hold_id = _park(db)
    assert client.get(f'/freeze/rows/{hold_id}').status_code == 404
    assert client.get(f'/freeze/rows/{hold_id}?t=nope').status_code == 404
    assert client.post(f'/freeze/rows/{hold_id}', data={'t': 'nope', 'action': 'hide'}).status_code == 404
    assert db.get_held_digest(hold_id)['html'] == '<html><!--dn-row-->old</html>'


def test_route_lists_every_row_and_get_never_changes_anything(client, db):
    uid, hold_id = _park(db)
    url = ple.signed_rows_url('', hold_id, uid).split('dailynest.io')[-1]
    page = client.get(url)
    assert page.status_code == 200
    body = page.get_data(as_text=True)
    assert 'Tip camp staff' in body and 'media release form' in body
    assert 'Save title' in body and 'Hide' in body
    key = ple.list_rows(ple.load_rows(hold_id))[1]['key']
    confirm = client.get(url + '&hide=' + key)
    assert confirm.status_code == 200
    assert 'Yes, hide it' in confirm.get_data(as_text=True)
    assert db.get_held_digest(hold_id)['html'] == '<html><!--dn-row-->old</html>'


def test_route_post_hides_and_renames_in_place(client, db):
    uid, hold_id = _park(db)
    token = ple.signed_rows_url('', hold_id, uid).split('t=')[1]
    rows = ple.list_rows(ple.load_rows(hold_id))
    r = client.post(f'/freeze/rows/{hold_id}',
                    data={'t': token, 'k': rows[1]['key'], 'action': 'hide'})
    assert r.status_code == 200
    assert 'Done: hid' in r.get_data(as_text=True)
    hold = db.get_held_digest(hold_id)
    assert hold['status'] == 'held' and 'Tip camp staff' not in hold['html']
    rows = ple.list_rows(ple.load_rows(hold_id))
    r = client.post(f'/freeze/rows/{hold_id}',
                    data={'t': token, 'k': rows[1]['key'], 'action': 'title',
                          'title': 'Sign the media form'})
    assert 'Done: renamed' in r.get_data(as_text=True)
    assert 'Sign the media form' in db.get_held_digest(hold_id)['html']
    # A stale key from an old email is refused, letter untouched.
    before = db.get_held_digest(hold_id)['html']
    r = client.post(f'/freeze/rows/{hold_id}',
                    data={'t': token, 'k': rows[0]['key'] + 'x', 'action': 'hide'})
    assert 'Could not do that' in r.get_data(as_text=True)
    assert db.get_held_digest(hold_id)['html'] == before


def test_route_with_switch_off_changes_nothing(client, db, monkeypatch):
    monkeypatch.setenv('PARKED_LETTER_EDIT_ENABLED', '0')
    uid, hold_id = _park(db)
    token = ple.signed_rows_url('', hold_id, uid).split('t=')[1]
    r = client.post(f'/freeze/rows/{hold_id}',
                    data={'t': token, 'k': 'events:0:x', 'action': 'hide'})
    assert r.status_code == 200 and 'switched off' in r.get_data(as_text=True)
    assert db.get_held_digest(hold_id)['html'] == '<html><!--dn-row-->old</html>'


# ---------------------------------------------------- model gates --

def test_no_model_render_short_circuits_the_post_render_model_calls(db):
    from digest_sender import DigestSender
    uid = db.create_user('g@example.com', 'g-g', 'G')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._no_model_render = True
    assert s._post_render_subject_review('Subject', '<p>x</p>', {}) == 'Subject'
    assert s._v2_coherence_review('Subject') == ''


# ------------------------------------------------- legacy file / pruning --

def _legacy_file(tmp_path, hold_id, payload):
    folder = tmp_path / 'parked_rows'
    folder.mkdir(exist_ok=True)
    path = folder / f'{hold_id}.json'
    path.write_text(json.dumps(payload))
    return path


def test_a_legacy_file_is_carried_into_the_table_once(db, tmp_path):
    import app_state
    payload = {'hold_id': 9, 'email_count': 3, 'recipients': ['a@b.c'],
               'now_local': None, 'edits': [], 'parsed': _parsed()}
    path = _legacy_file(tmp_path, 9, payload)
    assert app_state.get('parked_rows:9') is None
    assert ple.has_saved_rows(9)
    assert json.loads(app_state.get('parked_rows:9')) == payload
    # From here the table is the truth: a later change to the old file is not
    # read again, and nothing writes the file.
    path.write_text(json.dumps({'parsed': {'events': []}, 'hold_id': 9}))
    saved = ple.load_rows(9)
    assert saved['email_count'] == 3 and saved['parsed']['events']
    assert json.loads(path.read_text())['parsed'] == {'events': []}


def test_an_unreadable_legacy_file_reads_as_no_rows(db, tmp_path):
    (tmp_path / 'parked_rows').mkdir()
    (tmp_path / 'parked_rows' / '4.json').write_text('{ not json')
    assert ple.load_rows(4) is None
    (tmp_path / 'parked_rows' / '5.json').write_text('["a list"]')
    assert ple.load_rows(5) is None


def test_a_database_that_cannot_be_read_reads_as_no_rows(db, monkeypatch):
    import app_state

    def boom(*a, **k):
        raise RuntimeError('database offline')
    monkeypatch.setattr(app_state, 'get', boom)
    assert ple.load_rows(1) is None
    assert ple.has_saved_rows(1) is False


def test_a_failed_save_raises_like_a_failed_file_write(db, monkeypatch):
    import app_state

    def boom(*a, **k):
        raise RuntimeError('database offline')
    monkeypatch.setattr(app_state, 'set', boom)
    with pytest.raises(RuntimeError):
        ple.save_rows(1, _parsed(), 1, ['a@b.c'])


def test_the_park_survives_a_failed_row_save(db, monkeypatch):
    # digest_sender wraps save_rows in try/except; a database error must not
    # stop the park, exactly as a full disk never did.
    import app_state

    def boom(*a, **k):
        raise RuntimeError('database offline')
    monkeypatch.setattr(app_state, 'set', boom)
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'digest_sender.py'), encoding='utf-8').read()
    i = src.index('_ple.save_rows(')
    assert 'except Exception as _ple_err' in src[i:i + 600]


def test_save_prunes_old_rows_and_backups_but_never_fails_the_save(db, monkeypatch):
    import app_state
    app_state.set('parked_rows:1', '{}')
    app_state.set('parked_rows_backup:1:20260101T000000000000Z', '{}')
    app_state.set('unrelated:1', 'keep')
    with db._connection() as conn:
        conn.execute("UPDATE app_state SET updated_at='2026-01-01 00:00:00' "
                     "WHERE key != 'unrelated:1'")
    ple.save_rows(2, _parsed(), 1, ['a@b.c'])
    assert app_state.get('parked_rows:1') is None
    assert app_state.get('parked_rows_backup:1:20260101T000000000000Z') is None
    assert app_state.get('parked_rows:2') is not None
    assert app_state.get('unrelated:1') == 'keep'

    def boom(*a, **k):
        raise RuntimeError('prune down')
    monkeypatch.setattr(app_state, 'prune', boom)
    ple.save_rows(3, _parsed(), 1, ['a@b.c'])
    assert app_state.get('parked_rows:3') is not None
