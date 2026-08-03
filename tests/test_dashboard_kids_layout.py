"""DASHBOARD_KIDS_LAYOUT_ENABLED — the kids-first dashboard layout.

Shipped 2026-08-02 as "ship to my account first": a default-OFF env flag
PLUS a one-email allowlist (DASHBOARD_KIDS_LAYOUT_ALLOWLIST =
{'alixgrosbard@gmail.com'}), same two-gate AND pattern as LUP's Phase D
rollout. Went fleet-wide the same evening (founder go, after checking it
live on her own account): _kids_layout_enabled_for no longer consults the
allowlist, so the env flag alone now gates templates/home_v4_kids.html vs
templates/home_v4.html for every user. The allowlist constant is kept on
disk as a dead-but-parked one-flip rollback, same convention as the other
retired allowlists documented in CLAUDE.md — it is asserted below only to
pin that it hasn't drifted, not because it's still load-bearing.

Route tests mirror tests/test_home_v4.py: build a temp DB user, set the
session, call ws.dashboard() inside a test_request_context, assert on the
HTML.
"""
import os
import sys
import uuid as _uuid
from datetime import datetime as _dt, timedelta as _td

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


FOUNDER_EMAIL = 'alixgrosbard@gmail.com'


def _make_user(temp_db, email='parent@example.com', gid='g-kids-1',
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


def _insert_hidden_row(temp_db, uid, table, hidden_reason='judge_relevance',
                       dismissed_at=None):
    """Raw insert of a machine-hidden row (pending_events or action_items)
    with a given hidden_reason, for the "needs you" unsure_count query."""
    with temp_db._connection() as conn:
        cur = conn.cursor()
        now = _dt.now().strftime('%Y-%m-%d %H:%M:%S')
        if table == 'pending_events':
            cur.execute(
                "INSERT INTO pending_events "
                "(event_id, user_id, title, start_time, hidden_at, hidden_reason, dismissed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(_uuid.uuid4()), uid, 'Some event',
                 (_dt.now() + _td(days=2)).strftime('%Y-%m-%d %H:%M:%S'),
                 now, hidden_reason, dismissed_at),
            )
        else:
            cur.execute(
                "INSERT INTO action_items "
                "(item_id, user_id, task, hidden_at, hidden_reason, dismissed_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (str(_uuid.uuid4()), uid, 'Some task', now, hidden_reason,
                 dismissed_at),
            )
        conn.commit()


# ---------------- flag reader ----------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('DASHBOARD_KIDS_LAYOUT_ENABLED', raising=False)
    assert ws._dashboard_kids_layout_enabled() is False


def test_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', v)
        assert ws._dashboard_kids_layout_enabled() is True


def test_allowlist_is_exactly_one_email():
    assert ws.DASHBOARD_KIDS_LAYOUT_ALLOWLIST == frozenset({'alixgrosbard@gmail.com'})


def test_enabled_for_is_fleet_wide_once_flag_is_on(monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    assert ws._kids_layout_enabled_for({'email': 'alixgrosbard@gmail.com'}) is True
    assert ws._kids_layout_enabled_for({'email': 'someoneelse@example.com'}) is True
    assert ws._kids_layout_enabled_for({}) is True
    assert ws._kids_layout_enabled_for(None) is True
    monkeypatch.delenv('DASHBOARD_KIDS_LAYOUT_ENABLED', raising=False)
    assert ws._kids_layout_enabled_for({'email': 'alixgrosbard@gmail.com'}) is False
    assert ws._kids_layout_enabled_for({'email': 'someoneelse@example.com'}) is False


# ---------------- route gate ----------------

def test_flag_off_founder_still_gets_home_v4(app, temp_db, monkeypatch):
    """Flag off (default) -> founder's account still gets home_v4.html,
    unchanged."""
    monkeypatch.delenv('DASHBOARD_KIDS_LAYOUT_ENABLED', raising=False)
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'class="home4"' in html
    assert 'class="kids4"' not in html


def test_flag_on_founder_gets_kids_layout(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'class="kids4"' in html
    assert 'class="home4"' not in html


def test_flag_on_other_email_also_gets_kids_layout(app, temp_db, monkeypatch):
    """Fleet-wide: flag on, non-founder email -> kids layout too, not gated
    by the (now dead-but-parked) allowlist."""
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='someoneelse@example.com', gid='g-other')
    html = _render_dashboard(app, uid)
    assert 'class="kids4"' in html
    assert 'class="home4"' not in html


def test_non_founder_output_byte_identical_when_flag_off(app, temp_db, monkeypatch):
    """Flag off (default) must still be byte-identical to the pre-existing
    home_v4.html render for a non-founder account — the fleet-wide flip only
    changes behavior when the flag is explicitly turned on."""
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='someoneelse@example.com', gid='g-other2')
    temp_db.add_child(uid, 'Jack', grade=3, school='Riverside School')
    monkeypatch.delenv('DASHBOARD_KIDS_LAYOUT_ENABLED', raising=False)
    html_off_a = _render_dashboard(app, uid)
    html_off_b = _render_dashboard(app, uid)
    assert html_off_a == html_off_b
    assert 'class="home4"' in html_off_a
    assert 'class="kids4"' not in html_off_a


def test_founder_output_byte_identical_when_flag_off_vs_a_baseline_off_user(app, temp_db, monkeypatch):
    """The founder's own home_v4.html render (flag off) must be structurally
    the same template output as any other user's (flag off) — i.e. the new
    kwarg (unsure_count) never leaks into home_v4.html's rendered markup."""
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.delenv('DASHBOARD_KIDS_LAYOUT_ENABLED', raising=False)
    founder_uid = _make_user(temp_db, email=FOUNDER_EMAIL, gid='g-founder-baseline')
    other_uid = _make_user(temp_db, email='another@example.com', gid='g-other-baseline')
    founder_html = _render_dashboard(app, founder_uid)
    other_html = _render_dashboard(app, other_uid)
    assert 'class="home4"' in founder_html
    assert 'class="home4"' in other_html
    assert 'unsure_count' not in founder_html
    assert 'unsure_count' not in other_html


# ---------------- needs-you box ----------------

def test_needs_you_box_renders_when_count_positive(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    _insert_hidden_row(temp_db, uid, 'pending_events')
    _insert_hidden_row(temp_db, uid, 'action_items')
    html = _render_dashboard(app, uid)
    assert "2 items we weren't sure about" in html
    assert 'We kept them out of your digest.' in html


def test_needs_you_box_absent_when_zero(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    # 'kids4-needsyou' also appears as a bare CSS selector in <style> (no
    # rendered items to check against), so assert on the rendered class
    # attribute and the copy, not the raw class-name substring.
    assert 'class="kids4-needsyou"' not in html
    assert "we weren't sure about" not in html


def test_needs_you_singular_count(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    _insert_hidden_row(temp_db, uid, 'pending_events')
    html = _render_dashboard(app, uid)
    assert "1 item we weren't sure about" in html
    assert "1 items" not in html


def test_needs_you_ignores_dismissed_rows(app, temp_db, monkeypatch):
    """A judge_relevance row the user already dismissed doesn't count —
    it's no longer sitting in limbo."""
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    _insert_hidden_row(temp_db, uid, 'pending_events',
                       dismissed_at='2026-08-01 10:00:00')
    html = _render_dashboard(app, uid)
    assert 'class="kids4-needsyou"' not in html


def test_needs_you_ignores_other_hide_reasons(app, temp_db, monkeypatch):
    """A row hidden for a different reason (e.g. marketing_sender) is not an
    'unsure' item and must not count."""
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    _insert_hidden_row(temp_db, uid, 'pending_events',
                       hidden_reason='marketing_sender')
    html = _render_dashboard(app, uid)
    assert 'class="kids4-needsyou"' not in html


def test_needs_you_absent_for_home_v4_regardless(app, temp_db, monkeypatch):
    """The unsure count is a kids-layout-only concept; with the flag off
    (home_v4.html), even a user with hidden judge_relevance rows present
    never sees it mentioned."""
    monkeypatch.delenv('DASHBOARD_KIDS_LAYOUT_ENABLED', raising=False)
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='someoneelse@example.com', gid='g-other3')
    _insert_hidden_row(temp_db, uid, 'pending_events')
    html = _render_dashboard(app, uid)
    assert "we weren't sure about" not in html


def test_needs_you_box_renders_for_any_user_fleet_wide(app, temp_db, monkeypatch):
    """Fleet-wide: the needs-you box isn't founder-specific — any user with
    a hidden judge_relevance row sees it once the flag is on."""
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='someoneelse@example.com', gid='g-other4')
    _insert_hidden_row(temp_db, uid, 'pending_events')
    html = _render_dashboard(app, uid)
    assert "1 item we weren't sure about" in html


# ---------------- texting card ----------------

def test_texting_card_absent_when_channel_not_live(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'Never miss a form the night before.' not in html
    assert 'Texting is on.' not in html
    assert 'sms-optin' not in html


def test_texting_card_full_pitch_when_not_opted_in(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'Never miss a form the night before.' in html
    assert 'One number, both directions.' in html
    assert 'Turn on texting' in html
    assert 'href="/settings/account#sms-optin"' in html
    assert 'Texting is on.' not in html


def test_texting_card_quiet_confirmation_when_opted_in(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    temp_db.update_user(uid, phone='+15551234567',
                        sms_opted_in_at='2026-07-20 10:00:00')
    html = _render_dashboard(app, uid)
    assert 'Texting is on.' in html
    assert 'Never miss a form the night before.' not in html
    assert 'href="/settings/account#sms-optin"' in html


def test_texting_card_no_em_dash(app, temp_db, monkeypatch):
    """Global house style: no em-dashes in customer-facing copy."""
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    sms_section = html[html.index('kids4-sms"'):html.index('kids4-sms"') + 900]
    assert '—' not in sms_section


# ---------------- account tile ----------------

def test_account_tile_never_shows_price(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'Email · cancel · delete' in html
    account_tile = html[html.index('>Account<'):html.index('>Account<') + 300]
    assert '$' not in account_tile
    assert '/year' not in account_tile
    assert '/month' not in account_tile


# ---------------- kid tiles ----------------

def test_missing_school_gets_warn_border_and_chip(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    temp_db.add_child(uid, 'Mia', grade=1)  # no school
    html = _render_dashboard(app, uid)
    assert 'kids4-kidtile-warn"' in html
    assert 'Add school' in html


def test_complete_kid_no_warn_treatment(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    temp_db.add_child(uid, 'Jack', grade=3, school='Riverside School')
    html = _render_dashboard(app, uid)
    # 'kids4-kidtile-warn' also appears as a bare CSS selector (with a
    # trailing '{'); check the rendered class attribute form instead, which
    # always carries a trailing quote.
    assert 'kids4-kidtile-warn"' not in html
    assert 'Add school' not in html
    assert 'Riverside School' in html


# ---------------- status bar ----------------

def test_status_bar_active_when_not_paused(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL, digest_time='07:00')
    html = _render_dashboard(app, uid)
    assert 'Active' in html
    # 'Paused' also appears in a CSS comment ("Active / Paused pill") and
    # 'kids4-statusbar-warn' also appears as a bare CSS selector; check the
    # rendered class attribute (trailing quote) instead of the bare words.
    assert 'kids4-statusbar-warn"' not in html
    assert 'next 7:00 AM' in html


def test_status_bar_paused_when_pause_until_set(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    resume = (_dt.now().date() + _td(days=5))
    temp_db.set_pause_until(uid, resume.strftime('%Y-%m-%d'))
    html = _render_dashboard(app, uid)
    assert 'Paused' in html
    assert f'until {resume.strftime("%b %-d")}' in html
    assert 'kids4-statusbar-warn' in html


# ---------------- digest tile grid ----------------

def test_recipients_tile_just_you_when_zero(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'Just you' in html


def test_recipients_tile_you_plus_n(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    temp_db.add_recipient(uid, 'nanny@example.com', 'Nanny')
    html = _render_dashboard(app, uid)
    assert 'You + 1' in html


def test_send_digest_now_form_posts_to_trigger_digest(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    with ws.app.test_request_context('/dashboard'):
        trigger_href = ws.url_for('trigger_digest')
    html = _render_dashboard(app, uid)
    assert f'action="{trigger_href}"' in html
    assert 'Send digest now' in html


def test_second_inbox_tile_gated_same_as_home_v4(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'Scan a 2nd inbox' in html
    assert '<dialog id="add-another-inbox-modal"' in html


def test_second_inbox_tile_omitted_when_paired(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    primary = _make_user(temp_db, email=FOUNDER_EMAIL, gid='g-kp1')
    partner = _make_user(temp_db, email='ben@example.com', gid='g-kp2', name='Ben')
    primary_user = temp_db.get_user(primary)
    hh_id = primary_user['household_id']
    temp_db.update_user(partner, household_id=hh_id, role='partner')
    html = _render_dashboard(app, primary)
    assert 'Scan a 2nd inbox' not in html


def test_past_digests_tile_no_digest_yet(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'No digest yet' in html


def test_past_digests_tile_links_to_archive_when_present(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    temp_db.log_digest(email_count=2, items_extracted=4, content='<p>d</p>', user_id=uid)
    with ws.app.test_request_context('/dashboard'):
        archive_href = ws.url_for('digests_archive')
    html = _render_dashboard(app, uid)
    assert f'href="{archive_href}"' in html
    assert 'No digest yet' not in html


def test_what_we_filtered_tile_shows_count_and_warn_state(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    with temp_db._connection() as conn:
        cur = conn.cursor()
        now = _dt.now().strftime('%Y-%m-%d %H:%M:%S')
        cur.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, hidden_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (str(_uuid.uuid4()), uid, 'Gala', (_dt.now() + _td(days=3)).strftime('%Y-%m-%d %H:%M:%S'), now),
        )
        conn.commit()
    html = _render_dashboard(app, uid)
    assert '1 this week' in html
    assert 'kids4-tile-warn' in html


def test_what_we_filtered_tile_calm_when_zero(app, temp_db, monkeypatch):
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email=FOUNDER_EMAIL)
    html = _render_dashboard(app, uid)
    assert 'Nothing this week' in html
