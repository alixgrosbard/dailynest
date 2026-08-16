"""Greeting name hygiene — the "Hey ypearse" class (2026-08-16).

users.display_name is copied verbatim from Google's OAuth profile at signup,
falling back to the raw email localpart when Google returns no name
(auth.py:379). ypearse@gmail.com signed up 2026-08-10 with no usable profile
name, so display_name = 'ypearse' and the narrative prompt told the model
'Address them as "ypearse"' — the summary opened "Hey ypearse, ...". The
HTML narrative already stripped that salutation (_strip_salutation), but the
inbox-preview PREHEADER and the text/plain intro shipped it raw: the
customer's Gmail list view literally previewed "Hey ypearse, the big news
today is..." (real sends 2026-08-11/12, verified against digest_history).

Three pins:
 1. _strip_salutation handles a lowercase junk name (the regex is
    IGNORECASE; this locks that in).
 2. The preheader and the text/plain intro strip the salutation, same as
    the HTML narrative always has.
 3. /admin/set-display-name exists, dry-runs by default, and actually
    updates the stored name — there is no customer Settings field and was
    no admin surface, so "just edit the stored name" was impossible.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from digest_sender import DigestSender, _strip_salutation


# --- 1. the helper itself ---------------------------------------------------

def test_strip_salutation_lowercase_junk_name():
    assert _strip_salutation(
        'Hey ypearse, the big news today is the contract.'
    ) == 'the big news today is the contract.'


def test_strip_salutation_exclamation_variant():
    out = _strip_salutation(
        'Hey ypearse! With the first day of school landing on Wednesday, '
        'this week is a big one.')
    assert out.startswith('With the first day')


def test_strip_salutation_only_salutation_becomes_empty():
    assert _strip_salutation('Hey ypearse!') == ''


def test_strip_salutation_noop_without_salutation():
    t = 'Two permission slips are due Friday.'
    assert _strip_salutation(t) == t


# --- 2. text/plain intro ----------------------------------------------------

def _bare_sender():
    s = DigestSender.__new__(DigestSender)
    s.user_id = None
    s.db = None
    s.base_url = 'https://dailynest.io'
    return s


def _parsed(summary):
    return {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'reminders': [], 'coming_up': [],
            'summary': summary}


def test_text_intro_strips_salutation():
    text = _bare_sender()._generate_text(
        _parsed('Hey ypearse, two permission slips are due Friday.'), 1)
    assert 'Hey ypearse' not in text
    assert 'two permission slips are due Friday.' in text


def test_text_intro_salutation_only_falls_back():
    text = _bare_sender()._generate_text(_parsed('Hey ypearse!'), 1)
    assert 'Hey ypearse' not in text
    assert 'No updates today.' in text


# --- 3. preheader through the REAL v2 render --------------------------------

def test_preheader_strips_salutation_full_render():
    from database import Database
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=d + '/t.db')
        uid = db.create_user('ypearse@gmail.com', 'g-y', 'ypearse')
        s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                         database=db, user_id=uid)
        parsed = {
            'events': [
                {'title': 'Meet the Teacher', 'date': '2099-12-30',
                 'child': 'Joshua', 'source_email_id': 'g1'},
            ],
            'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
            'coming_up': [], 'class_life': [],
            'summary': ("Hey ypearse, the big news today is that Joshua's "
                        "Thunder United contract was completed."),
        }
        html = s._generate_html_v2(parsed, email_count=2)
        # The exact string the 2026-08-11/12 sends shipped in the hidden
        # preview div must never render again.
        assert 'Hey ypearse' not in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --- 4. /admin/set-display-name ----------------------------------------------

@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    uid = db.create_user('ypearse@gmail.com', 'g-y', 'ypearse')
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _stored_name(db_path):
    from database import Database
    db = Database(db_path)
    return (db.get_user_by_email('ypearse@gmail.com') or {}).get(
        'display_name')


def test_set_display_name_404_without_key(client, seeded_db):
    r = client.get('/admin/set-display-name/ypearse@gmail.com?name=Yvonne')
    assert r.status_code == 404


def test_set_display_name_dry_run_default(client, seeded_db, admin_key):
    db_path, _uid = seeded_db
    r = client.get(
        f'/admin/set-display-name/ypearse@gmail.com'
        f'?key={admin_key}&name=Yvonne')
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert body['before_display_name'] == 'ypearse'
    assert body['would_set_to'] == 'Yvonne'
    # Nothing written on a dry run.
    assert _stored_name(db_path) == 'ypearse'


def test_set_display_name_execute_applies(client, seeded_db, admin_key):
    db_path, _uid = seeded_db
    r = client.get(
        f'/admin/set-display-name/ypearse@gmail.com'
        f'?key={admin_key}&name=Yvonne%20Pearse&execute=1')
    assert r.status_code == 200
    body = r.get_json()
    assert body['status'] == 'ok'
    assert body['after_display_name'] == 'Yvonne Pearse'
    # The greeting takes the FIRST token.
    assert body['greeting_now_reads'] == 'Good morning, Yvonne'
    assert _stored_name(db_path) == 'Yvonne Pearse'


def test_set_display_name_missing_name_400(client, seeded_db, admin_key):
    r = client.get(
        f'/admin/set-display-name/ypearse@gmail.com?key={admin_key}')
    assert r.status_code == 400


def test_set_display_name_unknown_user_404(client, admin_key):
    r = client.get(
        f'/admin/set-display-name/nobody@x.com?key={admin_key}&name=Ann')
    assert r.status_code == 404
