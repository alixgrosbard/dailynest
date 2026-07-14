"""HOME_V4 — the settings-first home that replaces the v3 dashboard render.

Covers: the default-OFF flag reader, the /dashboard route gate (flag off ->
dashboard_v3 unchanged; flag on OR ?home_v4=1 -> home_v4.html), the kid-card
content (name, grade, school, camp; missing-camp call to action), the digest +
"DailyNest & you" rows, and the household/role gating on Add-another-inbox and
Billing (same gates as dashboard_v3).

Route tests mirror tests/test_grade_advance.py: build a temp DB user, set the
session, call ws.dashboard() inside a test_request_context, assert on the HTML.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


# ---------------- flag reader (default OFF) ----------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    assert ws._home_v4_enabled() is False


def test_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('HOME_V4', v)
        assert ws._home_v4_enabled() is True


def test_flag_off_values(monkeypatch):
    for v in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv('HOME_V4', v)
        assert ws._home_v4_enabled() is False


# ---------------- route gate ----------------

def _make_user(temp_db, email='parent@example.com', gid='g-home-1',
               name='Alix', digest_time='07:00'):
    uid = temp_db.create_user(email, gid, name)
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        is_active=1, digest_time=digest_time,
                        display_name=name)
    return uid


def _render_dashboard(app, uid, query=''):
    from flask import session
    with app.test_request_context('/dashboard' + query):
        session['user_id'] = uid
        return ws.dashboard()


def test_flag_off_renders_dashboard_v3(app, temp_db, monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    html = _render_dashboard(app, uid)
    # v3 hero possessive + action pill row are unique to dashboard_v3.
    assert "Jack's week." in html
    assert 'Upload schedule PDF' in html
    # home_v4's greeting + closing line must NOT appear.
    assert 'where it belongs' not in html


def test_query_param_forces_home_v4(app, temp_db, monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db, name='Alix')
    temp_db.add_child(uid, 'Jack', grade=3, school='Riverside School',
                      camp='Ramapo')
    html = _render_dashboard(app, uid, query='?home_v4=1')
    # Greeting with the first name.
    assert 'Alix' in html
    # Kid card shows name, grade, school, camp.
    assert 'Jack' in html
    assert '3rd grade' in html
    assert 'Riverside School' in html
    assert 'Camp: Ramapo' in html
    assert 'Update school or camp' in html
    # Upload card link + timeline link + closing line.
    assert '/upload' in html
    assert 'Your family timeline' in html
    assert 'where it belongs' in html


def test_env_flag_on_renders_home_v4(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    html = _render_dashboard(app, uid)
    assert 'where it belongs' in html


# ---------------- kid-card content ----------------

def test_missing_camp_shows_add_it_line(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Mia', grade=1, school='Oak School')  # no camp
    html = _render_dashboard(app, uid)
    assert 'No camp yet, add it when you know' in html


def test_camp_present_hides_add_it_line(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Mia', grade=1, school='Oak School', camp='Walden')
    html = _render_dashboard(app, uid)
    assert 'No camp yet' not in html
    assert 'Camp: Walden' in html


def test_add_a_kid_row_present(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert '+ Add a kid' in html


# ---------------- household / role gating ----------------

def test_solo_primary_shows_add_another_inbox(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Scan a second parent\'s inbox' in html


def test_partner_hides_billing(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='partner@example.com', gid='g-partner')
    temp_db.update_user(uid, role='partner')
    html = _render_dashboard(app, uid)
    # Billing row hidden for partners; the billing_portal POST form must be gone.
    assert '>Billing<' not in html
    assert '/billing/portal' not in html


def test_primary_shows_billing(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Billing' in html
    assert '/billing/portal' in html


def test_paired_household_hides_add_another_inbox(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    # Primary + partner in the same household -> count == 2 -> pill hidden.
    primary = _make_user(temp_db, email='p1@example.com', gid='g-p1')
    partner = _make_user(temp_db, email='p2@example.com', gid='g-p2',
                         name='Ben')
    primary_user = temp_db.get_user(primary)
    hh_id = primary_user['household_id']
    temp_db.update_user(partner, household_id=hh_id, role='partner')
    html = _render_dashboard(app, primary)
    assert 'Scan a second parent\'s inbox' not in html


# ---------------- digest summary rows ----------------

def test_digest_time_rendered(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, digest_time='07:00')
    html = _render_dashboard(app, uid)
    assert '7:00 AM' in html
    assert 'Your digest arrives at' in html


# ==================================================================
# Home-polish follow-ups (founder home_v4 review). Four fixes:
#   1. Field order in the children templates.
#   2. child_history write-dedupe + retro endpoint + timeline render filter.
#   3. Learning-page watching-level empty state.
#   4. Settings <-> home visual consistency (back link when HOME_V4 on).
# ==================================================================

# ---------------- 1. field order ----------------

def _render_settings_children(app, uid, query=''):
    from flask import session
    with app.test_request_context('/settings/children' + query):
        session['user_id'] = uid
        session['email'] = 'parent@example.com'
        return ws.settings_children()


def test_children_field_order_school_grade_teacher(app, temp_db, monkeypatch):
    """The add form must present School -> Grade -> Teacher in that order,
    with Teacher directly under Grade (before the camps/programs block)."""
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    html = _render_settings_children(app, uid)
    # Locate the labels in the rendered add form.
    i_school = html.find('>School<')
    i_grade = html.find('>Grade<')
    i_teacher = html.find('>Teacher<')
    i_activities = html.find('>Activities<')
    assert -1 not in (i_school, i_grade, i_teacher, i_activities)
    # School before Grade before Teacher before Activities.
    assert i_school < i_grade < i_teacher < i_activities


def test_children_edit_form_teacher_under_grade(app, temp_db, monkeypatch):
    """The edit form (rendered when children exist) must also order
    School -> Grade -> Teacher, Teacher before the Activities field."""
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    html = _render_settings_children(app, uid)
    # The edit form uses id-suffixed labels; the plain add-form labels also
    # exist. Assert Teacher precedes Activities everywhere Grade appears.
    i_grade = html.find('>Grade')
    i_teacher = html.find('>Teacher<')
    i_activities = html.find('>Activities<')
    assert -1 not in (i_grade, i_teacher, i_activities)
    assert i_grade < i_teacher < i_activities


# ---------------- 2a. history write-dedupe ----------------

def test_history_write_dedupe_same_source_and_title(app, temp_db):
    """Re-running save_history_items with the same (source_email_id, title)
    inserts once, not twice — the resurfaced-undated-to-do bug."""
    uid = _make_user(temp_db)
    parsed = {
        'action_items': [
            {'task': 'Complete camper form', 'child': 'Jack',
             'deadline': '', 'gmail_id': 'msg-1'},
        ],
    }
    temp_db.save_history_items(uid, parsed)
    temp_db.save_history_items(uid, parsed)  # second digest run, same email
    rows = temp_db.get_child_history(uid, child_name='Jack')
    matching = [r for r in rows if r['title'] == 'Complete camper form']
    assert len(matching) == 1


def test_history_write_dedupe_blank_source_not_collapsed(app, temp_db):
    """Two undated items with a BLANK source_email_id must NOT collapse —
    a blank source can't prove they came from the same email."""
    uid = _make_user(temp_db)
    # Two clearly-different undated items with blank source: the exact-source
    # guard must not collapse them (and the fuzzy pass won't either, since the
    # titles share no words).
    temp_db.save_history_items(uid, {
        'action_items': [
            {'task': 'Return library books', 'child': 'Jack', 'deadline': '', 'gmail_id': ''},
        ],
    })
    temp_db.save_history_items(uid, {
        'action_items': [
            {'task': 'Sign permission slip', 'child': 'Jack', 'deadline': '', 'gmail_id': ''},
        ],
    })
    rows = temp_db.get_child_history(uid, child_name='Jack')
    titles = {r['title'] for r in rows}
    assert 'Return library books' in titles
    assert 'Sign permission slip' in titles


# ---------------- 2b. retro dedupe endpoint ----------------

def _seed_duplicate_history(temp_db, uid):
    """Insert three exact-duplicate history rows from the same email by
    calling the raw INSERT (bypassing the write-side guard) so the retro
    endpoint has something to clean."""
    import uuid as _uuid
    with temp_db._connection() as conn:
        cur = conn.cursor()
        for _ in range(3):
            cur.execute(
                """INSERT INTO child_history
                   (id, user_id, child_name, item_type, title, detail,
                    item_date, source_email_id, memory_type)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(_uuid.uuid4()), uid, 'Jack', 'action',
                 'Complete camper form', '', '', 'msg-dup', 'transactional'),
            )
        conn.commit()


def test_retro_dedupe_dry_run_keeps_all(app, temp_db):
    uid = _make_user(temp_db)
    _seed_duplicate_history(temp_db, uid)
    res = temp_db.dedupe_child_history(user_id=uid, execute=False)
    assert res['duplicate_rows_found'] == 2  # 3 rows, keep 1, 2 dupes
    assert res['rows_deleted'] == 0
    # Nothing actually deleted on a dry run.
    rows = temp_db.get_child_history(uid, child_name='Jack')
    assert len([r for r in rows if r['title'] == 'Complete camper form']) == 3


def test_retro_dedupe_execute_keeps_oldest(app, temp_db):
    uid = _make_user(temp_db)
    _seed_duplicate_history(temp_db, uid)
    # Capture the oldest row id (created_at asc, id asc) before dedupe.
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT id FROM child_history
               WHERE user_id = ? AND source_email_id = 'msg-dup'
               ORDER BY created_at ASC, id ASC LIMIT 1""",
            (uid,),
        )
        oldest_id = cur.fetchone()[0]
    res = temp_db.dedupe_child_history(user_id=uid, execute=True)
    assert res['rows_deleted'] == 2
    rows = temp_db.get_child_history(uid, child_name='Jack')
    survivors = [r for r in rows if r['title'] == 'Complete camper form']
    assert len(survivors) == 1
    assert survivors[0]['id'] == oldest_id  # the ORIGINAL survives


def test_retro_dedupe_endpoint_key_gated(app, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret-key')
    client = app.test_client()
    # No key -> 404 (fail closed).
    assert client.get('/admin/history-dedupe').status_code == 404
    # Wrong key -> 404.
    assert client.get('/admin/history-dedupe?key=nope').status_code == 404
    # Right key -> 200 dry run.
    r = client.get('/admin/history-dedupe?key=secret-key')
    assert r.status_code == 200
    assert r.get_json()['executed'] is False


# ---------------- 2c. timeline render filter ----------------

def test_timeline_excludes_undated_actions(app, temp_db):
    """/history (via get_child_history exclude_undated_actions) must drop
    undated action rows but keep dated actions and undated events."""
    uid = _make_user(temp_db)
    temp_db.save_history_items(uid, {
        'action_items': [
            {'task': 'Undated todo', 'child': 'Jack', 'deadline': '', 'gmail_id': 'm1'},
            {'task': 'Dated todo', 'child': 'Jack', 'deadline': '2026-08-01', 'gmail_id': 'm2'},
        ],
        'events': [
            {'title': 'Undated event', 'child': 'Jack', 'date': '', 'gmail_id': 'm3'},
        ],
    })
    filtered = temp_db.get_child_history(uid, child_name='Jack',
                                         exclude_undated_actions=True)
    titles = {r['title'] for r in filtered}
    assert 'Undated todo' not in titles      # dropped
    assert 'Dated todo' in titles            # kept (has a date)
    assert 'Undated event' in titles         # kept (not an action)
    # Default (no flag) still returns everything.
    unfiltered = temp_db.get_child_history(uid, child_name='Jack')
    assert 'Undated todo' in {r['title'] for r in unfiltered}


def test_history_stats_excludes_undated_actions(app, temp_db):
    uid = _make_user(temp_db)
    temp_db.save_history_items(uid, {
        'action_items': [
            {'task': 'Undated todo', 'child': 'Jack', 'deadline': '', 'gmail_id': 'm1'},
        ],
        'events': [
            {'title': 'Real event', 'child': 'Jack', 'date': '2026-08-01', 'gmail_id': 'm3'},
        ],
    })
    stats = temp_db.get_history_stats(uid)
    # Only the event is counted; the undated action is excluded.
    assert stats['total'] == 1
    assert stats['by_type'].get('action', 0) == 0


# ---------------- 3. learning watching-level empty state ----------------

def _render_settings_learning(app, uid):
    from flask import session
    with app.test_request_context('/settings/learning'):
        session['user_id'] = uid
        return ws.settings_learning()


def test_learning_watching_state_observed_only(app, temp_db, monkeypatch):
    """A user with only observed patterns sees the watching copy + count,
    not the 'Nothing yet' empty state."""
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    for i, fv in enumerate(['fundraising', 'gala', 'pta-newsletter']):
        temp_db.insert_learned_pattern(uid, 'activity_type', fv, state='observed')
    html = _render_settings_learning(app, uid)
    assert "We're watching 3 patterns" in html
    assert 'patterns only act after they prove themselves' in html
    assert 'Nothing yet' not in html
    # Up to 5 observed feature_value names render as pills.
    assert 'fundraising' in html
    assert 'gala' in html


def test_learning_true_empty_state_when_no_patterns(app, temp_db, monkeypatch):
    """No patterns at all -> the original 'Nothing yet' empty state."""
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    html = _render_settings_learning(app, uid)
    assert 'Nothing yet' in html
    assert "We're watching" not in html


# ---------------- 4. settings <-> home consistency ----------------

def test_settings_shows_home_link_when_home_v4_on(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_settings_children(app, uid)
    # The '<- Home' back link (from the shared partial) points to /dashboard.
    assert 'Home' in html
    assert url_for_dashboard_in(html)


def test_settings_no_home_link_when_home_v4_off(app, temp_db, monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    html = _render_settings_children(app, uid)
    # Partial suppressed -> no '<- Home' arrow link. (Back to Settings-style
    # links may still exist; the specific "&larr; Home" must not.)
    assert '&larr; Home' not in html
    assert '← Home' not in html


def url_for_dashboard_in(html):
    """The shared partial's back link targets the dashboard route."""
    return '/dashboard' in html


# ==================================================================
# Item 2 SCOPE EXPANSION — deeper timeline rot (founder's second look).
#   (a) render order: recent past first, future never leads.
#   (b) cross-kid Family/kid twin dedupe (retro).
#   (c) marketing / raw-dump junk purge (retro). Anchor: Camp Flog Gnaw.
#   (d) far-future action sanity (retro + write). Anchor: 2027 goggles to-do.
#   (e) hide mirroring on the write path.
# ==================================================================

import uuid as _uuid
from datetime import datetime as _dt, timedelta as _td


def _insert_history_row(temp_db, uid, child_name, item_type, title,
                        item_date='', source_email_id='', source_sender='',
                        memory_type='durable'):
    """Raw child_history insert, bypassing save_history_items' write guards
    so the retro hygiene sweep has realistic rot to clean."""
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO child_history
               (id, user_id, child_name, item_type, title, detail,
                item_date, source_email_id, source_sender, memory_type)
               VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?)""",
            (str(_uuid.uuid4()), uid, child_name, item_type, title,
             item_date, source_email_id, source_sender, memory_type),
        )
        conn.commit()


# ---------------- 2a. render order (past-first) ----------------

def test_timeline_order_past_first_future_never_leads(app, temp_db):
    """timeline_order must return recent PAST first and push future rows to
    the end — a 2027 row must never be the first item."""
    uid = _make_user(temp_db)
    today = _dt.now()
    past_recent = (today - _td(days=5)).strftime('%Y-%m-%d')
    past_old = (today - _td(days=200)).strftime('%Y-%m-%d')
    future = (today + _td(days=500)).strftime('%Y-%m-%d')  # ~2027
    _insert_history_row(temp_db, uid, 'Jack', 'event', 'Old past thing',
                        item_date=past_old, source_email_id='e1')
    _insert_history_row(temp_db, uid, 'Jack', 'event', 'Recent past thing',
                        item_date=past_recent, source_email_id='e2')
    _insert_history_row(temp_db, uid, 'Jack', 'event', 'Far future thing',
                        item_date=future, source_email_id='e3')
    ordered = temp_db.get_child_history(uid, child_name='Jack',
                                        timeline_order=True)
    titles = [r['title'] for r in ordered]
    assert titles[0] == 'Recent past thing'          # most-recent past leads
    assert titles.index('Recent past thing') < titles.index('Old past thing')
    assert titles[-1] == 'Far future thing'          # future never leads


# ---------------- 2b. cross-kid Family/kid twin dedupe ----------------

def test_hygiene_cross_kid_family_twin(app, temp_db):
    """Same event minted as both Family and a specific kid from one email ->
    keep the kid row, drop the Family twin."""
    uid = _make_user(temp_db)
    _insert_history_row(temp_db, uid, 'Family', 'event', 'Move & Groove Showcase',
                        item_date='2026-06-01', source_email_id='ev-1')
    _insert_history_row(temp_db, uid, 'Jack', 'event', 'Move & Groove Showcase',
                        item_date='2026-06-01', source_email_id='ev-1')
    res = temp_db.hygiene_child_history(user_id=uid, execute=False)
    assert res['cross_kid_family_twin']['count'] == 1
    # Execute: the Family twin is gone, the Jack row survives.
    temp_db.hygiene_child_history(user_id=uid, execute=True)
    rows = temp_db.get_child_history(uid)
    kids = {r['child_name'] for r in rows if r['title'] == 'Move & Groove Showcase'}
    assert kids == {'Jack'}


# ---------------- 2c. marketing / raw-dump junk purge ----------------

def test_hygiene_marketing_purge_camp_flog_gnaw(app, temp_db):
    """The anchor case: a music festival from a marketing sender on a kid's
    timeline gets purged."""
    uid = _make_user(temp_db)
    _insert_history_row(
        temp_db, uid, 'Jack', 'event', 'Camp Flog Gnaw Carnival',
        item_date='2026-11-14', source_email_id='mkt-1',
        source_sender='noreply@email.goldenvoice.com')  # marketing subdomain
    # A legit school event from a .org must be untouched.
    _insert_history_row(
        temp_db, uid, 'Jack', 'event', 'Field Day',
        item_date='2026-06-10', source_email_id='sch-1',
        source_sender='teacher@ps234.org')
    res = temp_db.hygiene_child_history(user_id=uid, execute=False)
    assert res['marketing_sender']['count'] == 1
    temp_db.hygiene_child_history(user_id=uid, execute=True)
    titles = {r['title'] for r in temp_db.get_child_history(uid)}
    assert 'Camp Flog Gnaw Carnival' not in titles
    assert 'Field Day' in titles


def test_hygiene_raw_dump_title_purge(app, temp_db):
    """A bracketed raw calendar-dump title is junk regardless of sender."""
    uid = _make_user(temp_db)
    _insert_history_row(
        temp_db, uid, 'Jack', 'event',
        '[Rising Ballers-Game Lab] Mon 3:45pm - Jack Grosbard',
        item_date='2026-05-01', source_email_id='rd-1')
    # A title that merely contains brackets mid-string is NOT junk.
    _insert_history_row(
        temp_db, uid, 'Jack', 'event', 'Field Day [rain date TBD]',
        item_date='2026-06-10', source_email_id='rd-2')
    res = temp_db.hygiene_child_history(user_id=uid, execute=False)
    assert res['raw_dump_title']['count'] == 1
    temp_db.hygiene_child_history(user_id=uid, execute=True)
    titles = {r['title'] for r in temp_db.get_child_history(uid)}
    assert not any(t.startswith('[Rising Ballers') for t in titles)
    assert 'Field Day [rain date TBD]' in titles


# ---------------- 2d. far-future action sanity ----------------

def test_hygiene_far_future_action_purge_goggles(app, temp_db):
    """The anchor case: a to-do dated 2027 is a parse error, not a memory."""
    uid = _make_user(temp_db)
    far = (_dt.now() + _td(days=420)).strftime('%Y-%m-%d')  # >10 months out
    near = (_dt.now() + _td(days=30)).strftime('%Y-%m-%d')
    _insert_history_row(temp_db, uid, 'Jack', 'action',
                        'Send child with goggles', item_date=far,
                        source_email_id='ff-1', memory_type='transactional')
    # A near-future action and a far-future EVENT must both survive.
    _insert_history_row(temp_db, uid, 'Jack', 'action', 'Pack lunch',
                        item_date=near, source_email_id='ff-2',
                        memory_type='transactional')
    _insert_history_row(temp_db, uid, 'Jack', 'event', 'Summer camp 2027',
                        item_date=far, source_email_id='ff-3')
    res = temp_db.hygiene_child_history(user_id=uid, execute=False)
    assert res['far_future_action']['count'] == 1
    temp_db.hygiene_child_history(user_id=uid, execute=True)
    titles = {r['title'] for r in temp_db.get_child_history(uid)}
    assert 'Send child with goggles' not in titles
    assert 'Pack lunch' in titles
    assert 'Summer camp 2027' in titles       # far-future EVENT is legit


def test_write_path_refuses_far_future_action(app, temp_db):
    """save_history_items must not write an action dated >10 months out."""
    uid = _make_user(temp_db)
    far = (_dt.now() + _td(days=420)).strftime('%Y-%m-%d')
    temp_db.save_history_items(uid, {
        'action_items': [
            {'task': 'Far future todo', 'child': 'Jack', 'deadline': far,
             'gmail_id': 'w-1'},
        ],
    })
    titles = {r['title'] for r in temp_db.get_child_history(uid)}
    assert 'Far future todo' not in titles


# ---------------- 2e. hide mirroring (write path) ----------------

def test_write_path_skips_marketing_sender_twin(app, temp_db):
    """save_history_items must not write a timeline twin for an item whose
    source sender is a marketing/bulk sender."""
    uid = _make_user(temp_db)
    temp_db.save_history_items(uid, {
        'events': [
            {'title': 'Camp Flog Gnaw Carnival', 'child': 'Jack',
             'date': '2026-11-14', 'gmail_id': 'w-mkt-1',
             'source_sender': 'noreply@email.goldenvoice.com'},
            {'title': 'Real school event', 'child': 'Jack',
             'date': '2026-06-10', 'gmail_id': 'w-sch-1',
             'source_sender': 'teacher@ps234.org'},
        ],
    })
    titles = {r['title'] for r in temp_db.get_child_history(uid)}
    assert 'Camp Flog Gnaw Carnival' not in titles   # marketing twin skipped
    assert 'Real school event' in titles             # legit kept


def test_history_hygiene_endpoint_key_gated(app, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret-key')
    client = app.test_client()
    assert client.get('/admin/history-hygiene').status_code == 404
    assert client.get('/admin/history-hygiene?key=nope').status_code == 404
    r = client.get('/admin/history-hygiene?key=secret-key')
    assert r.status_code == 200
    assert r.get_json()['executed'] is False


# ---------------- 2f. catalog explosion ----------------

def test_hygiene_catalog_explosion_ymca(app, temp_db):
    """The anchor case: one after-school catalog email spawned 50+ rows, each
    an enrollment option ('If enrolling in YMCA Swim...'). Option rows are
    deleted; a few genuine rows from the same source are listed (not deleted)
    under catalog_ambiguous for review."""
    uid = _make_user(temp_db)
    src = '19ea4e7d4afc0ddb'
    # 48 catalog-option rows from the one email...
    activities = ['Swim', 'Basketball', 'Art', 'Chess', 'Soccer', 'Dance',
                  'Coding', 'Pottery']
    for i in range(48):
        act = activities[i % len(activities)]
        _insert_history_row(
            temp_db, uid, 'Jack', 'action',
            f'If enrolling in YMCA {act} class {i}, bring supplies',
            item_date='', source_email_id=src, memory_type='transactional')
    # ...plus 3 genuine (non-conditional) rows from the SAME email.
    for t in ['YMCA membership renewal due', 'Pickup time is 5:30pm',
              'Parent orientation night']:
        _insert_history_row(temp_db, uid, 'Jack', 'action', t,
                            item_date='2026-09-01', source_email_id=src,
                            memory_type='transactional')
    res = temp_db.hygiene_child_history(user_id=uid, execute=False)
    assert res['catalog_explosion']['count'] == 48       # options flagged
    assert res['catalog_ambiguous']['count'] == 3        # rest listed, not deleted
    temp_db.hygiene_child_history(user_id=uid, execute=True)
    rows = temp_db.get_child_history(uid, limit=200)
    titles = [r['title'] for r in rows]
    assert not any(t.startswith('If enrolling in YMCA') for t in titles)  # options gone
    assert 'YMCA membership renewal due' in titles       # ambiguous kept
    assert 'Parent orientation night' in titles


def test_hygiene_catalog_threshold_not_tripped_under_15(app, temp_db):
    """A source with <=15 rows is NOT treated as a catalog explosion even if
    some titles look conditional — small counts are normal digests."""
    uid = _make_user(temp_db)
    src = 'small-email'
    for i in range(10):
        _insert_history_row(
            temp_db, uid, 'Jack', 'action',
            f'If enrolling in swim {i}, bring goggles',
            item_date='', source_email_id=src, memory_type='transactional')
    res = temp_db.hygiene_child_history(user_id=uid, execute=False)
    assert res['catalog_explosion']['count'] == 0
