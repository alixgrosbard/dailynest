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

def test_flag_defaults_on(monkeypatch):
    # SHIPPED 2026-07-15 (founder go): default is the new home for everyone.
    monkeypatch.delenv('HOME_V4', raising=False)
    assert ws._home_v4_enabled() is True


def test_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('HOME_V4', v)
        assert ws._home_v4_enabled() is True


def test_kill_switch_values(monkeypatch):
    for v in ('0', 'false', 'no', 'off'):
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


def test_kill_switch_renders_dashboard_v3(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '0')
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


def test_disconnected_customer_sees_force_consent_reconnect(app, temp_db,
                                                             monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='family@example.com')
    temp_db.mark_reauth_required(uid)

    html = _render_dashboard(app, uid)

    assert 'family@example.com' in html
    assert 'approve Gmail access' in html
    # 2026-11-01: the button is the same signed, account-bound link the
    # warning emails use, so Google opens for THIS account. The generic
    # sign-in route is only the fallback when no link can be minted.
    assert 'href="/renew-gmail/' in html
    assert 'href="/auth/google?force_consent=1"' not in html
    assert 'password' not in html.lower()


def test_healthy_customer_does_not_see_reconnect_notice(app, temp_db,
                                                         monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='healthy@example.com')

    html = _render_dashboard(app, uid)

    assert 'DailyNest needs Gmail access again' not in html
    assert 'href="/auth/google?force_consent=1"' not in html
    assert 'href="/renew-gmail/' not in html


# ---------------- texting row (2026-07-29 fix) ----------------
# Founder: a friend on the live dashboard "wasn't able to click on it to
# sign up." The row was a dead <div> — no href, cursor:default — a
# leftover from before the opt-in page existed, and it was never wired up
# once /settings/account#sms-optin shipped. This hits EVERY customer:
# home_v4.html is the live /dashboard template, not a preview.

def test_texting_row_is_a_real_link_to_the_optin_page(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    # Texting is gated on the channel being live (SMS_ENABLED)
    # rather than a cohort, since 2026-07-30.
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'cursor: default' not in html.split('Texting')[0][-400:] \
        or '/settings/account#sms-optin' in html
    assert 'href="/settings/account#sms-optin"' in html


def test_texting_row_shows_on_when_already_opted_in(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    # Texting is gated on the channel being live (SMS_ENABLED)
    # rather than a cohort, since 2026-07-30.
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db)
    temp_db.update_user(uid, phone='+15551234567',
                        sms_opted_in_at='2026-07-20 10:00:00')
    html = _render_dashboard(app, uid)
    assert 'href="/settings/account#sms-optin"' in html
    assert 'home4-row-value">On</span>' in html


def test_texting_row_has_no_value_badge_when_not_opted_in(app, temp_db,
                                                          monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    # Texting is gated on the channel being live (SMS_ENABLED)
    # rather than a cohort, since 2026-07-30.
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    row_start = html.index('sms-optin')
    row_html = html[row_start:row_start + 300]
    assert 'home4-row-value">On</span>' not in row_html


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


def test_add_another_inbox_modal_is_actually_in_the_dom(app, temp_db, monkeypatch):
    """The button alone isn't enough: the prior test only checked the label
    text, so it would still pass even if the modal partial's include were
    missing entirely -- a real gap in coverage, since exactly that was
    suspected during a 2026-07-29 live audit (it turned out the include IS
    present; this pins it so a future regression can't hide the same way).
    """
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert '<dialog id="add-another-inbox-modal"' in html
    assert 'action="/household/invite"' in html or "url_for('household_invite')" not in html


def test_add_another_inbox_button_handles_already_open_dialog(app, temp_db, monkeypatch):
    """2026-07-29: a live click on this button appeared to do nothing (no
    backdrop, no dialog, no error shown to the user). The bare
    `m.showModal()` call had no guard against the dialog already being open
    -- calling showModal() on an already-open <dialog> throws
    InvalidStateError, uncaught, which silently aborts the whole inline
    handler with nothing visible to the user or in this test harness.
    Hardened to close-then-reopen instead of throwing, and to log instead of
    silently no-op if the element is ever missing."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert "if(m.open){m.close();}" in html
    assert "console.error('[add-another-inbox]" in html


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
    assert 'Billing &amp; cancel' in html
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
    """A fresh account with no upcoming events renders the status-line
    fallback, which names the next digest time."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, digest_time='07:00')
    html = _render_dashboard(app, uid)
    assert '7:00 AM' in html
    assert 'Your next digest arrives at 7:00 AM' in html
    # The digest "Arrives at" summary row also renders the time.
    assert 'Arrives at' in html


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
    monkeypatch.setenv('HOME_V4', '0')
    uid = _make_user(temp_db)
    html = _render_settings_children(app, uid)
    # Partial suppressed -> no '<- Home' arrow link. (Back to Settings-style
    # links may still exist; the specific "&larr; Home" must not.)
    assert '&larr; Home' not in html
    assert '← Home' not in html


def url_for_dashboard_in(html):
    """The shared partial's back link targets the dashboard route."""
    return '/dashboard' in html


# ---------------- settings hub retired (member-experience review) ------------
# The generic settings hub is gone. The member home is the only hub; each
# remaining setting has its own dedicated page. /settings survives ONLY as a
# redirect so existing links (digest-email footers, older templates) keep
# working. The delivery-schedule editor and the account controls each moved
# to their own destination page.

def _render_settings_schedule(app, uid, query=''):
    from flask import session
    with app.test_request_context('/settings/schedule' + query):
        session['user_id'] = uid
        return ws.settings_schedule()


def _render_settings_account(app, uid, query=''):
    from flask import session
    with app.test_request_context('/settings/account' + query):
        session['user_id'] = uid
        return ws.settings_account()


def test_settings_redirects_to_dashboard(app, temp_db, monkeypatch):
    """The retired hub is a 302 to the home, not a rendered page."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    from flask import session
    with app.test_request_context('/settings'):
        session['user_id'] = uid
        resp = ws.settings()
    assert resp.status_code == 302
    assert '/dashboard' in resp.headers.get('Location', '')


def test_schedule_page_renders_editor(app, temp_db, monkeypatch):
    """The delivery-schedule editor lives on its own page, posting to
    settings_digest."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_settings_schedule(app, uid)
    assert 'Delivery schedule' in html
    assert 'Save schedule' in html
    assert 'digest_time' in html
    assert 'saturday_recap_enabled' in html
    # Form still targets the existing settings_digest handler.
    with app.test_request_context('/settings/schedule'):
        assert ws.url_for('settings_digest') in html


def test_account_page_renders_info_and_delete(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_settings_account(app, uid)
    assert 'Your account' in html
    assert 'Account info' in html
    assert 'Cancel account' in html


def test_account_delete_uses_flow_when_enabled(app, temp_db, monkeypatch):
    """DELETION_FLOW_ENABLED on -> the delete control links to the retention
    flow, not the legacy immediate-POST form."""
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setattr('deletion_flow.deletion_flow_enabled', lambda: True)
    uid = _make_user(temp_db)
    html = _render_settings_account(app, uid)
    with app.test_request_context('/settings/account'):
        assert ws.url_for('account_delete_flow') in html


def test_account_delete_uses_legacy_form_when_disabled(app, temp_db, monkeypatch):
    """DELETION_FLOW_ENABLED off -> the legacy immediate-delete POST form."""
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setattr('deletion_flow.deletion_flow_enabled', lambda: False)
    uid = _make_user(temp_db)
    html = _render_settings_account(app, uid)
    with app.test_request_context('/settings/account'):
        assert ws.url_for('account_delete') in html


def test_account_sms_card_hidden_by_default(app, temp_db, monkeypatch):
    """SMS pilot card stays dark unless the flag+pilot gate opens (or preview)."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_settings_account(app, uid)
    assert 'Text reminders' not in html


def test_account_sms_card_shows_with_preview(app, temp_db, monkeypatch):
    """?sms_preview=1 forces the SMS card (founder QA / carrier screenshot)."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_settings_account(app, uid, query='?sms_preview=1')
    assert 'Text reminders' in html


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


# ==================================================================
# Member home v5 — proof strip, status line, kid avatars/palette,
# milestone chip, orphan rows, partner double-count guard, zero-kids.
# ==================================================================

def _insert_event(temp_db, uid, title, start_time, child_name=None,
                  created_at=None, hidden_at=None, dismissed_at=None):
    """Raw pending_events insert so the test controls start_time,
    created_at, hidden_at, dismissed_at precisely (bypasses the
    add_pending_event dedup + canonicalization)."""
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cols = ['event_id', 'user_id', 'title', 'start_time', 'child_name']
        vals = [str(_uuid.uuid4()), uid, title, start_time, child_name]
        if created_at is not None:
            cols.append('created_at'); vals.append(created_at)
        if hidden_at is not None:
            cols.append('hidden_at'); vals.append(hidden_at)
        if dismissed_at is not None:
            cols.append('dismissed_at'); vals.append(dismissed_at)
        cur.execute(
            f"INSERT INTO pending_events ({', '.join(cols)}) "
            f"VALUES ({', '.join(['?'] * len(vals))})",
            vals,
        )
        conn.commit()


def _insert_action(temp_db, uid, task, deadline=None, child_name=None,
                   created_at=None, hidden_at=None, dismissed_at=None, done=0):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cols = ['item_id', 'user_id', 'task', 'child_name', 'done']
        vals = [str(_uuid.uuid4()), uid, task, child_name, done]
        if deadline is not None:
            cols.append('deadline'); vals.append(deadline)
        if created_at is not None:
            cols.append('created_at'); vals.append(created_at)
        if hidden_at is not None:
            cols.append('hidden_at'); vals.append(hidden_at)
        if dismissed_at is not None:
            cols.append('dismissed_at'); vals.append(dismissed_at)
        cur.execute(
            f"INSERT INTO action_items ({', '.join(cols)}) "
            f"VALUES ({', '.join(['?'] * len(vals))})",
            vals,
        )
        conn.commit()


def _now_str(days=0):
    return (_dt.now() + _td(days=days)).strftime('%Y-%m-%d %H:%M:%S')


# ---------------- proof strip ----------------

def test_proof_strip_renders_numbers_for_seeded_account(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    # 3 processed emails in-window.
    with temp_db._connection() as conn:
        cur = conn.cursor()
        for i in range(3):
            cur.execute(
                "INSERT INTO processed_emails (email_id, user_id, processed_at) "
                "VALUES (?, ?, ?)",
                (f'msg-{i}', uid, _now_str(-1)),
            )
        conn.commit()
    # 2 live surfaced items, 1 hidden, 1 cleared (all in-window).
    _insert_event(temp_db, uid, 'Water Day', _now_str(3), child_name='Jack',
                  created_at=_now_str(-1))
    _insert_action(temp_db, uid, 'Sign form', created_at=_now_str(-1))
    _insert_event(temp_db, uid, 'Gala noise', _now_str(4),
                  created_at=_now_str(-1), hidden_at=_now_str(-1))
    _insert_action(temp_db, uid, 'Old task',
                   created_at=_now_str(-2), dismissed_at=_now_str(-1))
    html = _render_dashboard(app, uid)
    assert '3</b> emails read this week' in html.replace('<b>3', '3')
    assert 'emails read this week' in html
    assert 'surfaced' in html
    assert 'hidden for you' in html
    assert 'cleared' in html
    # The "see everything" link points at the hidden-items page.
    assert '/digest/hidden' in html
    # Not the first-run copy.
    assert 'Your first digest is on its way' not in html


def test_proof_strip_first_run_no_numbers(app, temp_db, monkeypatch):
    """emails_read == 0 -> the warm first-run line, no number row."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Your first digest is on its way' in html
    assert 'emails read this week' not in html


def test_proof_strip_counts_exclude_out_of_window(app, temp_db, monkeypatch):
    """Emails older than 7 days don't count toward emails_read."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO processed_emails (email_id, user_id, processed_at) "
            "VALUES (?, ?, ?)",
            ('old-msg', uid, _now_str(-30)),  # 30 days ago
        )
        conn.commit()
    html = _render_dashboard(app, uid)
    # Out-of-window email -> still first-run (0 in-window).
    assert 'Your first digest is on its way' in html


# ---------------- status line ----------------

def test_status_line_event_tomorrow(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    _insert_event(temp_db, uid, 'Water Day', _now_str(1), child_name='Jack',
                  created_at=_now_str(-1))
    html = _render_dashboard(app, uid)
    assert 'Water Day tomorrow.' in html


def test_status_line_nothing_upcoming(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, digest_time='07:00')
    temp_db.add_child(uid, 'Jack', grade=3)
    html = _render_dashboard(app, uid)
    assert 'Nothing needs you today. Your next digest arrives at 7:00 AM.' in html


def test_status_line_clear_until_for_both_kids(app, temp_db, monkeypatch):
    """A future event several days out shared by two kids -> 'Clear until
    <day>. <title> for both kids.'"""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    temp_db.add_child(uid, 'Lucie', grade=1)
    day = _now_str(3)
    # One school-wide event tagged to both kids (comma-joined child_name),
    # the shape the router splits on.
    _insert_event(temp_db, uid, 'Water Day', day, child_name='Jack,Lucie',
                  created_at=_now_str(-1))
    html = _render_dashboard(app, uid)
    assert 'Clear until' in html
    assert 'for both kids.' in html


def test_status_line_forms_sentence_is_cut(app, temp_db, monkeypatch):
    """The 'N forms whenever you can.' tag-along was CUT at founder
    direction 2026-07-19 ("19 forms whenever you can" incident). Open
    action items must never surface in the status line."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    _insert_event(temp_db, uid, 'Water Day', _now_str(3), child_name='Jack',
                  created_at=_now_str(-1))
    _insert_action(temp_db, uid, 'Sign permission slip',
                   deadline=(_dt.now() + _td(days=5)).strftime('%Y-%m-%d'),
                   created_at=_now_str(-2))
    _insert_action(temp_db, uid, 'Send in snack money',
                   created_at=_now_str(-2))
    html = _render_dashboard(app, uid)
    assert 'whenever you can' not in html
    assert 'Clear until' in html


def test_status_line_unparseable_date_gets_generic_lead(app, temp_db, monkeypatch):
    """An unparseable start_time on the next event renders the generic
    lead, never a broken or empty status line."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, digest_time='07:00')
    temp_db.add_child(uid, 'Jack', grade=3)
    # "soon" sorts after ISO digits, so it passes the start_time >= now SQL
    # filter but fails datetime parsing.
    _insert_event(temp_db, uid, 'Mystery event', 'soon', child_name='Jack',
                  created_at=_now_str(-1))
    html = _render_dashboard(app, uid)
    assert 'Nothing needs you today.' in html
    assert 'whenever you can' not in html


# ---------------- kid avatar + grade pill (palette) ----------------

def test_kid_avatar_and_grade_pill_palette(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    from digest_sender import KID_PILL_PALETTE
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3, school='Riverside School')
    html = _render_dashboard(app, uid)
    # First registered kid -> palette index 0.
    first_bg = KID_PILL_PALETTE[0]['bg']
    first_fg = KID_PILL_PALETTE[0]['fg']
    # Rendered avatar span + palette color present.
    assert 'class="home4-kid-av"' in html
    assert first_bg in html
    assert first_fg in html
    # Grade pill carries the same tint.
    assert '3rd grade' in html
    assert 'class="grade"' in html


# ---------------- milestone chip ----------------

def test_no_milestone_chip_without_structured_date(app, temp_db, monkeypatch):
    """A kid with a free-text camp but no structured first/last-day event
    gets NO countdown chip."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3, camp='Camp Ramapo June 25 - Aug 14')
    html = _render_dashboard(app, uid)
    # The rendered chip span (class="home4-kid-chip") is absent; the CSS
    # rule .home4-kid-chip in <style> is not, so match the rendered form.
    assert 'class="home4-kid-chip"' not in html
    assert 'day of camp in' not in html


def test_milestone_chip_renders_with_structured_event(app, temp_db, monkeypatch):
    """A structured 'Last day of camp' pending event for the kid -> the chip
    renders with a day countdown."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3, camp='Ramapo')
    _insert_event(temp_db, uid, 'Last day of camp', _now_str(10),
                  child_name='Jack', created_at=_now_str(-1))
    html = _render_dashboard(app, uid)
    assert 'class="home4-kid-chip"' in html
    assert 'Last day of camp in 10 days' in html


# ---------------- orphan rows ----------------

def test_orphan_rows_present_with_counts(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    # One hidden item in-window.
    _insert_event(temp_db, uid, 'Gala', _now_str(4),
                  created_at=_now_str(-1), hidden_at=_now_str(-1))
    # Some LUP observed patterns -> "watching N".
    for fv in ['fundraising', 'gala']:
        temp_db.insert_learned_pattern(uid, 'activity_type', fv, state='observed')
    html = _render_dashboard(app, uid)
    assert 'Hidden items' in html
    assert '1 this week' in html
    assert "What we've learned" in html
    assert 'watching 2' in html


def test_learning_row_empty_state_no_patterns(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Just getting to know your family' in html


def test_past_digests_row_hidden_when_none(app, temp_db, monkeypatch):
    """No digest history -> the Past digests row is suppressed."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Past digests' not in html


def test_senders_row_present_and_links(app, temp_db, monkeypatch):
    """The "DailyNest & you" group surfaces Senders & detection — the one real
    settings surface the home didn't otherwise reach."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/dashboard'):
        senders_href = ws.url_for('settings_senders')
    html = _render_dashboard(app, uid)
    assert 'Senders we watch' in html
    assert senders_href in html


def test_past_digests_row_shows_no_count(app, temp_db, monkeypatch):
    """With digest history, the Past digests row renders (linking to the most
    recent digest) but carries NO count — the row links to only that single
    digest, so a count would over-promise an archive that doesn't exist."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    for _ in range(3):
        temp_db.log_digest(email_count=2, items_extracted=4,
                           content='<p>d</p>', user_id=uid)
    html = _render_dashboard(app, uid)
    assert 'Past digests' in html
    # The row must not carry a numeric count value next to the label.
    row = html.split('Past digests', 1)[1].split('</a>', 1)[0]
    assert 'home4-row-value' not in row


def test_arrives_at_row_links_to_schedule_page(app, temp_db, monkeypatch):
    """The "Arrives at" row lands on the dedicated schedule page, not the
    retired generic hub."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/dashboard'):
        schedule_href = ws.url_for('settings_schedule')
    html = _render_dashboard(app, uid)
    schedule_row = html.split('Arrives at', 1)[0].rsplit('<a ', 1)[-1]
    assert schedule_href in schedule_row


def test_your_account_row_present_and_links(app, temp_db, monkeypatch):
    """The "DailyNest & you" group carries a "Your account" row -> the new
    account destination page."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/dashboard'):
        account_href = ws.url_for('settings_account')
    html = _render_dashboard(app, uid)
    assert 'Your account' in html
    assert account_href in html


def test_home_has_no_generic_settings_link(app, temp_db, monkeypatch):
    """No row on the home points at the retired generic /settings hub."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/dashboard'):
        settings_href = ws.url_for('settings')
    html = _render_dashboard(app, uid)
    # The redirect route still exists (so url_for resolves), but nothing on
    # the home should link straight at it.
    assert f'href="{settings_href}"' not in html


def test_nav_has_no_settings_link(app, temp_db, monkeypatch):
    """base.html nav is Dashboard / Timeline only — the Settings item is gone."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/dashboard'):
        settings_href = ws.url_for('settings')
    html = _render_dashboard(app, uid)
    # Neither the desktop nav nor the mobile menu carries a Settings link.
    assert '>Settings<' not in html
    assert f'href="{settings_href}" role="menuitem"' not in html


def test_hidden_page_session_shows_restore_dismissed_link(app, temp_db, monkeypatch):
    """The /digest/hidden page grew a quiet "restore something you dismissed"
    link when settings_dismissed lost its hub entry point. It renders only on
    the logged-in path (settings_dismissed needs a session)."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    from flask import session
    with app.test_request_context('/digest/hidden'):
        session['user_id'] = uid
        html = ws.hidden_items_review_route()
    assert 'dismissed yourself' in html
    assert '/settings/dismissed' in html


def test_hidden_page_email_token_hides_restore_dismissed_link(app, temp_db, monkeypatch):
    """The emailed-token path has no session, so it must NOT show the
    login-only restore-dismissed link."""
    import hmac, hashlib, os as _os
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    secret = _os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    sig = hmac.new(secret, f'hidden_review:{uid}'.encode('utf-8'),
                   hashlib.sha256).hexdigest()[:32]
    with app.test_request_context(f'/digest/hidden?u={uid}&t={sig}'):
        html = ws.hidden_items_review_route()
    assert isinstance(html, str)
    assert 'dismissed yourself' not in html
    assert '/settings/dismissed' not in html


# ---------------- texting + recipients ----------------

def test_texting_is_invisible_when_the_channel_is_off(app, temp_db, monkeypatch):
    """Texting is open to EVERY customer (2026-07-30, founder), matching
    onboarding, but only when the channel is actually live. With SMS_ENABLED
    unset we must not promise texts nobody will receive — the 2026-07-13
    defect, where opting in produced a welcome text and then silence."""
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'One number, both directions.' not in html
    assert 'we text you the night before' not in html
    assert 'sms-optin' not in html


def test_texting_row_in_beta(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    # Texting is gated on the channel being live (SMS_ENABLED)
    # rather than a cohort, since 2026-07-30.
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'In Beta' in html
    assert 'One number, both directions.' in html
    assert 'we text you the night before' in html
    assert 'the evening before' not in html
    # Texting is LIVE in beta, not forthcoming — "Arriving this summer" was
    # still on the dashboard weeks after launch.
    assert 'Arriving this summer' not in html
    # And we must not claim we answer questions: a plain-text question
    # currently returns "I can't answer questions quite yet" (c944ff2), so
    # advertising an answer here would be a false capability claim.
    assert 'answers from your family' not in html


def test_recipients_add_someone_cue_always(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    # Zero recipients.
    html0 = _render_dashboard(app, uid)
    assert 'add someone' in html0
    # One recipient -> cue persists.
    temp_db.add_recipient(uid, 'nanny@example.com', 'Nanny')
    html1 = _render_dashboard(app, uid)
    assert 'You + 1 &middot; add someone' in html1 or 'You + 1 · add someone' in html1


# ---------------- partner double-count guard ----------------

def test_partner_proof_counts_read_household_state(app, temp_db, monkeypatch):
    """A partner's proof strip reads the PRIMARY's state (state_owner_uid),
    so household counts don't double or vanish."""
    monkeypatch.setenv('HOME_V4', '1')
    primary = _make_user(temp_db, email='p1@example.com', gid='g-pp1')
    partner = _make_user(temp_db, email='p2@example.com', gid='g-pp2', name='Ben')
    primary_user = temp_db.get_user(primary)
    hh_id = primary_user['household_id']
    temp_db.update_user(partner, household_id=hh_id, role='partner')
    # Seed the PRIMARY with in-window emails; partner has none of their own.
    with temp_db._connection() as conn:
        cur = conn.cursor()
        for i in range(4):
            cur.execute(
                "INSERT INTO processed_emails (email_id, user_id, processed_at) "
                "VALUES (?, ?, ?)",
                (f'hh-msg-{i}', primary, _now_str(-1)),
            )
        conn.commit()
    html = _render_dashboard(app, partner)
    # Partner sees the primary's 4 emails (not first-run, not double).
    assert 'emails read this week' in html
    assert 'Your first digest is on its way' not in html
    # Partner still has billing hidden (regression guard).
    assert '/billing/portal' not in html


# ---------------- zero-kids state ----------------

def test_zero_kids_renders_add_kid_only(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Your family' in html
    assert '+ Add a kid' in html
    # No kid cards -> no rendered avatar span (the CSS rule is still in
    # <style>, so match the rendered class attribute form).
    assert 'class="home4-kid-av"' not in html


# ==================================================================
# Vacation pause + Report a mistake — new home rows (2026-07-15).
# ==================================================================

from datetime import datetime as _dt2, timedelta as _td2


def test_pause_row_renders_default_label(app, temp_db, monkeypatch):
    """Not paused -> the row reads 'Pause digests' with no value."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Pause digests' in html
    assert 'Paused until' not in html
    # Row links to the pause page.
    assert '/settings/pause' in html


def test_pause_row_shows_paused_until_when_future(app, temp_db, monkeypatch):
    """A future pause_until -> the row shows 'Paused until <date>'."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    resume = (_dt2.now().date() + _td2(days=7))
    temp_db.set_pause_until(uid, resume.strftime('%Y-%m-%d'))
    html = _render_dashboard(app, uid)
    assert 'Paused until' in html
    assert resume.strftime('%b %-d') in html


def test_pause_row_ignores_past_date(app, temp_db, monkeypatch):
    """A stale past pause_until reads as not-paused (matches the scheduler)."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    past = (_dt2.now().date() - _td2(days=3))
    temp_db.set_pause_until(uid, past.strftime('%Y-%m-%d'))
    html = _render_dashboard(app, uid)
    assert 'Paused until' not in html


def test_report_mistake_row_present(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Report a mistake' in html
    assert '/report-mistake' in html
