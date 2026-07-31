"""Opening and saving the delivery-schedule page must not change a setting
she didn't touch.

The live bug: a twice-daily customer stores digest_time as a comma pair
("07:00,19:00"). The settings <select> listed nine bare HH:MM options, so the
pair matched none of them, nothing got `selected`, and the browser displayed the
FIRST option (6:00 AM). The next time she saved anything on that page -- a
timezone change, the Saturday recap toggle -- the form posted 06:00 and
scheduler.py derived the evening send as hour+8. Her 7 AM / 7 PM silently became
6 AM / 2 PM. She never chose it and never saw it happen.

The class is wider than the pair: ANY stored value the control cannot represent
gets silently rewritten, which includes a time set by hand from
/admin/digest/reschedule and a timezone outside the six listed.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


def _render(app, user):
    from flask import render_template
    with app.test_request_context('/settings/schedule'):
        return render_template('settings_schedule.html', user=user)


def _field(html, name):
    """The value the browser would post for `name` on an untouched form.

    The control is now <input type="time">, so this reads its value attribute.
    While it was a <select>, an unmatched value selected nothing and the browser
    posted the FIRST option -- which is the bug these tests exist for, so the
    helper deliberately models what gets POSTED, not what is marked selected.
    """
    m = re.search(r'<input[^>]*name="%s"[^>]*>' % re.escape(name), html)
    assert m, f'{name} input not found'
    v = re.search(r'value="([^"]*)"', m.group(0))
    return v.group(1) if v else ''


def _selected_time(html):
    """What the whole form posts for the digest time, pair included."""
    morning = _field(html, 'digest_time')
    if 'name="digest_time_evening"' in html and 'twice daily' in html:
        return f"{morning},{_field(html, 'digest_time_evening')}"
    return morning


def _selected_zone(html):
    block = re.search(r'<select[^>]*name="timezone".*?</select>', html, re.S)
    assert block, 'timezone select not found'
    options = re.findall(r'<option value="([^"]*)"([^>]*)>', block.group(0))
    for value, attrs in options:
        if 'selected' in attrs:
            return value
    return options[0][0]


def _user(**over):
    base = {
        'id': 'u1', 'email': 'p@example.com', 'display_name': 'P',
        'digest_time': '07:00', 'timezone': 'America/New_York',
        'digest_frequency': 'daily', 'digest_days': 'everyday',
        'saturday_recap_enabled': 1, 'onboarding_complete': 1, 'is_active': 1,
    }
    base.update(over)
    return base


# ---------------- the reported bug ----------------

def test_twice_daily_pair_is_what_the_form_would_post(app):
    """The regression. Before the fix this returned '06:00'."""
    html = _render(app, _user(digest_time='07:00,19:00',
                              digest_frequency='twice_daily'))
    assert _selected_time(html) == '07:00,19:00'


def test_twice_daily_pair_is_shown_in_readable_form(app):
    html = _render(app, _user(digest_time='07:00,19:00',
                              digest_frequency='twice_daily'))
    assert '7:00 AM, 7:00 PM' in html


# ---------------- the wider class ----------------

def test_hand_set_offbeat_time_survives_a_render(app):
    """/admin/digest/reschedule accepts any HH:MM, so this state is reachable."""
    html = _render(app, _user(digest_time='07:30'))
    assert _selected_time(html) == '07:30'


def test_any_time_renders_as_itself(app):
    for t in ('00:00', '06:00', '06:15', '07:00', '12:00', '19:00',
              '21:45', '23:59'):
        html = _render(app, _user(digest_time=t))
        assert _selected_time(html) == t


def test_unlisted_timezone_is_not_silently_reset_to_eastern(app):
    """Arizona. Six zones are listed and Phoenix is not one of them."""
    html = _render(app, _user(timezone='America/Phoenix'))
    assert _selected_zone(html) == 'America/Phoenix'


def test_listed_timezone_still_selects_normally(app):
    html = _render(app, _user(timezone='America/Los_Angeles'))
    assert _selected_zone(html) == 'America/Los_Angeles'


def test_missing_digest_time_falls_back_to_a_listed_default(app):
    html = _render(app, _user(digest_time=None))
    assert _selected_time(html) == '07:00'


# ---------------- server side: absent means unchanged ----------------

def _seed(temp_db, email, **fields):
    """A user who clears @onboarding_required, so a POST reaches the handler.

    grandfathered satisfies the billing gate; without it the decorator
    redirects to /billing/setup-required and every assertion below would pass
    vacuously because nothing was ever written.
    """
    uid = temp_db.create_user(email, 'g-' + email, 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1, **fields)
    return uid


def _post(app, uid, data):
    from flask import session
    with app.test_request_context('/settings/digest', method='POST',
                                  data=data):
        session['user_id'] = uid
        resp = ws.settings_digest()
        location = getattr(resp, 'location', '') or ''
        assert 'setup-required' not in location and 'onboard' not in location, \
            f'POST never reached the handler, bounced to {location}'
        return resp


def test_post_without_digest_time_keeps_the_stored_time(app, temp_db):
    """A form that omits the field must not reset her to the 07:00 default."""
    uid = _seed(temp_db, 'absent@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily')
    _post(app, uid, {'saturday_recap_enabled': '1'})
    assert temp_db.get_user(uid)['digest_time'] == '07:00,19:00'


def test_post_without_timezone_keeps_the_stored_zone(app, temp_db):
    uid = _seed(temp_db, 'tz@example.com', timezone='America/Phoenix')
    _post(app, uid, {'digest_time': '07:00'})
    assert temp_db.get_user(uid)['timezone'] == 'America/Phoenix'


def test_empty_digest_time_is_treated_as_absent(app, temp_db):
    uid = _seed(temp_db, 'blank@example.com', digest_time='08:00')
    _post(app, uid, {'digest_time': '   ', 'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '08:00'


def test_an_absent_field_does_not_snap_an_off_grid_time(app, temp_db):
    """Absent must mean untouched, which means NOT rounded either. Routing an
    absent field through the snapping path would move a 07:12 customer to 07:00
    on a save she never made -- the same silent reschedule, one layer down."""
    uid = _seed(temp_db, 'absent-offgrid@example.com', digest_time='07:12')
    _post(app, uid, {'saturday_recap_enabled': '1'})
    assert temp_db.get_user(uid)['digest_time'] == '07:12'


def test_junk_does_not_snap_an_off_grid_time_either(app, temp_db):
    uid = _seed(temp_db, 'junk-offgrid@example.com', digest_time='07:12')
    _post(app, uid, {'digest_time': 'lunchtime',
                     'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '07:12'


def test_a_real_change_still_saves(app, temp_db):
    """The guard must not make the page read-only."""
    uid = _seed(temp_db, 'change@example.com', digest_time='07:00')
    _post(app, uid, {'digest_time': '19:00', 'timezone': 'America/Chicago'})
    row = temp_db.get_user(uid)
    assert row['digest_time'] == '19:00'
    assert row['timezone'] == 'America/Chicago'


def test_round_trip_of_a_twice_daily_pair_preserves_both_sends(app, temp_db):
    """End to end: render the page, post back exactly what the browser would."""
    uid = _seed(temp_db, 'rt@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily')
    html = _render(app, temp_db.get_user(uid))
    _post(app, uid, {
        'digest_time': _field(html, 'digest_time'),
        'digest_time_evening': _field(html, 'digest_time_evening'),
        'timezone': _selected_zone(html),
        'digest_frequency': 'twice_daily',
        'saturday_recap_enabled': '1',
    })
    row = temp_db.get_user(uid)
    assert row['digest_time'] == '07:00,19:00'
    assert row['digest_frequency'] == 'twice_daily'


# ---------------- any time, not one of nine ----------------

def test_she_can_save_a_time_that_was_never_on_the_list(app, temp_db):
    uid = _seed(temp_db, 'six-thirty@example.com', digest_time='07:00')
    _post(app, uid, {'digest_time': '06:30', 'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '06:30'


def test_onboarding_accepts_a_time_that_was_never_on_the_list(app, temp_db):
    from flask import session
    uid = temp_db.create_user('onb@example.com', 'g-onb', 'P')
    with app.test_request_context('/onboard/schedule', method='POST', data={
            'digest_frequency': 'daily', 'digest_time': '08:30',
            'timezone': 'America/Denver'}):
        session['user_id'] = uid
        ws.onboard_schedule()
    assert temp_db.get_user(uid)['digest_time'] == '08:30'


def test_junk_posted_to_settings_does_not_move_her(app, temp_db):
    """An <input> can't enforce a format the way a <select> did, so the server
    has to. Junk keeps her CURRENT time, it does not reset her to 07:00."""
    uid = _seed(temp_db, 'junk@example.com', digest_time='06:30')
    _post(app, uid, {'digest_time': 'lunchtime',
                     'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '06:30'


def test_out_of_range_posted_to_settings_does_not_move_her(app, temp_db):
    uid = _seed(temp_db, 'range@example.com', digest_time='19:30')
    _post(app, uid, {'digest_time': '25:99', 'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '19:30'


def test_junk_posted_to_onboarding_lands_on_the_default(app, temp_db):
    """No prior time to fall back to, so a new signup gets 07:00, never junk."""
    from flask import session
    uid = temp_db.create_user('junk-onb@example.com', 'g-junk-onb', 'P')
    with app.test_request_context('/onboard/schedule', method='POST', data={
            'digest_frequency': 'daily', 'digest_time': 'whenever',
            'timezone': 'America/New_York'}):
        session['user_id'] = uid
        ws.onboard_schedule()
    assert temp_db.get_user(uid)['digest_time'] == '07:00'


def test_a_stored_time_survives_the_scheduler_parse(app, temp_db):
    """Whatever settings stores, scheduler.py must be able to build a cron
    from it -- that parse raises on anything but HH:MM."""
    uid = _seed(temp_db, 'parse@example.com', digest_time='07:00')
    for posted in ('06:30', '23:59', '00:00', 'junk', '7:00 PM', '  08:05 '):
        _post(app, uid, {'digest_time': posted,
                         'timezone': 'America/New_York'})
        stored = temp_db.get_user(uid)['digest_time']
        for part in stored.split(','):
            hour, minute = map(int, part.split(':'))
            assert 0 <= hour <= 23 and 0 <= minute <= 59


def test_switching_off_twice_daily_does_not_leave_half_a_pair(app, temp_db):
    """The evening field is still in the DOM when she changes the dropdown."""
    uid = _seed(temp_db, 'halfpair@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily')
    _post(app, uid, {'digest_time': '07:00', 'digest_time_evening': '19:00',
                     'digest_frequency': 'daily',
                     'timezone': 'America/New_York'})
    row = temp_db.get_user(uid)
    assert row['digest_frequency'] == 'daily'
    assert row['digest_time'] == '07:00'


def test_a_twice_daily_customer_can_move_both_of_her_times(app, temp_db):
    uid = _seed(temp_db, 'movepair@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily')
    _post(app, uid, {'digest_time': '06:30', 'digest_time_evening': '20:00',
                     'digest_frequency': 'twice_daily',
                     'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '06:30,20:00'


# ---------------- the input can always hold what we stored ----------------

def test_a_malformed_stored_time_still_renders_a_usable_field(app):
    """An <input type="time"> shows EMPTY for anything it can't parse, and the
    field is required -- so a bad stored value would render a blank box that
    blocks a save she only came here to make."""
    for stored in ('7:0', 'garbage', '25:00', '', '07:00:00'):
        html = _render(app, _user(digest_time=stored))
        value = _field(html, 'digest_time')
        hour, minute = map(int, value.split(':'))
        assert 0 <= hour <= 23 and 0 <= minute <= 59
        assert len(value) == 5


def test_a_well_formed_time_is_shown_unchanged(app):
    """The safety net must not quietly restyle a value that was already fine."""
    for stored in ('06:15', '07:00', '23:59'):
        html = _render(app, _user(digest_time=stored))
        assert _field(html, 'digest_time') == stored


# =====================================================================
# THE COUPLING TEST
# =====================================================================
#
# Fix 1 (the settings page can't rewrite an unrepresentable value) and Fix 3
# (pick your own time) MUST ship together, and this is the test that says so.
#
# Prod today has zero exposed rows -- 54 active users, every stored time one of
# the nine preset options -- but that is only because the <select> made any
# other value impossible. The picker is what creates the exposure. Ship the
# picker without Fix 1 and the FIRST customer to choose an off-preset time
# becomes the first victim, silently moved to 06:00 the next time she opens
# settings and flips a checkbox.
#
# These render the real page and post back exactly what the browser would send
# on a save where she never touched the time field. If either half is reverted,
# they fail.

def _save_without_touching_the_time(app, temp_db, uid, extra=None):
    """Render settings, then submit the form as the browser would when she
    changed something else. The time field is still posted -- that is the whole
    mechanism -- so this is the honest simulation, not a shortcut."""
    html = _render(app, temp_db.get_user(uid))
    data = {
        'digest_time': _field(html, 'digest_time'),
        'timezone': _selected_zone(html),
        'digest_frequency': 'daily',
        'saturday_recap_enabled': '1',
    }
    data.update(extra or {})
    _post(app, uid, data)
    return temp_db.get_user(uid)['digest_time']


def test_an_off_preset_time_survives_a_save_she_didnt_make(app, temp_db):
    """06:45 is reachable the moment the picker ships. Open settings, toggle
    the Saturday recap, save. Her digest time must not move."""
    uid = _seed(temp_db, 'coupling@example.com', digest_time='06:45')
    assert _save_without_touching_the_time(app, temp_db, uid) == '06:45'


def test_an_off_grid_time_survives_a_save_she_didnt_make(app, temp_db):
    """07:12 predates the half-hour rule. Opening the page is not consent to
    be rounded -- only a deliberate edit may move her."""
    uid = _seed(temp_db, 'offgrid@example.com', digest_time='07:12')
    assert _save_without_touching_the_time(app, temp_db, uid) == '07:12'


def test_off_grid_survives_repeated_saves(app, temp_db):
    """A drift that takes two saves to appear is still a drift."""
    uid = _seed(temp_db, 'offgrid2@example.com', digest_time='07:12')
    for _ in range(3):
        assert _save_without_touching_the_time(app, temp_db, uid) == '07:12'


def test_every_preset_survives_a_save_she_didnt_make(app, temp_db):
    uid = _seed(temp_db, 'presets@example.com', digest_time='07:00')
    for stored in ('06:00', '07:00', '08:00', '12:00', '17:00', '18:00',
                   '19:00', '20:00', '21:00', '06:30', '20:30'):
        temp_db.update_user(uid, digest_time=stored)
        assert _save_without_touching_the_time(app, temp_db, uid) == stored


def test_a_twice_daily_pair_survives_a_save_she_didnt_make(app, temp_db):
    uid = _seed(temp_db, 'pairsave@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily')
    html = _render(app, temp_db.get_user(uid))
    _post(app, uid, {
        'digest_time': _field(html, 'digest_time'),
        'digest_time_evening': _field(html, 'digest_time_evening'),
        'timezone': _selected_zone(html),
        'digest_frequency': 'twice_daily',
        'saturday_recap_enabled': '1',
    })
    assert temp_db.get_user(uid)['digest_time'] == '07:00,19:00'


# ---------------- half hours only, at the route ----------------

def test_a_deliberate_edit_snaps_to_the_half_hour(app, temp_db):
    """The client step= is a hint. A crafted POST has to be snapped here."""
    uid = _seed(temp_db, 'snap@example.com', digest_time='07:00')
    _post(app, uid, {'digest_time': '06:12', 'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '06:00'


def test_a_deliberate_edit_off_an_off_grid_value_also_snaps(app, temp_db):
    """Once she touches it, she's choosing under the new rule."""
    uid = _seed(temp_db, 'snap2@example.com', digest_time='07:12')
    _post(app, uid, {'digest_time': '08:20', 'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_time'] == '08:30'


def test_onboarding_snaps_every_choice(app, temp_db):
    from flask import session
    for posted, expected in (('07:12', '07:00'), ('07:20', '07:30'),
                             ('07:15', '07:00'), ('23:50', '23:30')):
        uid = temp_db.create_user(f'snap-{posted}@example.com',
                                  f'g-snap-{posted}', 'P')
        with app.test_request_context('/onboard/schedule', method='POST',
                                      data={'digest_frequency': 'daily',
                                            'digest_time': posted,
                                            'timezone': 'America/New_York'}):
            session['user_id'] = uid
            ws.onboard_schedule()
        assert temp_db.get_user(uid)['digest_time'] == expected


def test_the_picker_is_constrained_to_half_hours(app):
    """step=1800 is what limits the iOS wheel to :00 and :30."""
    html = _render(app, _user(digest_time='07:00'))
    m = re.search(r'<input[^>]*name="digest_time"[^>]*>', html)
    assert 'step="1800"' in m.group(0)


def test_the_wheel_is_constrained_even_for_an_off_grid_customer(app):
    """30-minute increments for EVERYONE. What she has stored doesn't change
    what the picker offers."""
    html = _render(app, _user(digest_time='07:12'))
    m = re.search(r'<input[^>]*name="digest_time"[^>]*>', html)
    assert 'step="1800"' in m.group(0)
    assert 'value="07:12"' in m.group(0)      # still shows her real setting


def test_the_evening_field_is_constrained_too(app):
    html = _render(app, _user(digest_time='07:00,19:00',
                              digest_frequency='twice_daily'))
    m = re.search(r'<input[^>]*name="digest_time_evening"[^>]*>', html)
    assert 'step="1800"' in m.group(0)


def test_a_normal_customer_gets_a_normally_validated_form(app):
    """The escape hatch below must not leak onto the screen everyone sees."""
    for stored in ('06:00', '07:00', '06:30', '19:00', '23:30'):
        html = _render(app, _user(digest_time=stored))
        assert 'novalidate' not in html, stored


def test_an_off_grid_customer_is_not_locked_out_of_her_own_settings(app):
    """A value violating step fails HTML constraint validation and blocks the
    WHOLE form, so a 07:12 customer could not save a timezone change until she
    changed her time. Same trap as the bug this page started with. Only that
    case drops client-side validation, and she still sees the same wheel."""
    html = _render(app, _user(digest_time='07:12'))
    assert 'novalidate' in html


def test_the_escape_hatch_covers_an_off_grid_evening(app):
    html = _render(app, _user(digest_time='07:00,19:12',
                              digest_frequency='twice_daily'))
    assert 'novalidate' in html


def test_an_off_grid_evening_is_ignored_when_she_is_not_twice_daily(app):
    """The evening field is hidden and unused then, so it must not drag a
    normal customer onto the escape hatch."""
    html = _render(app, _user(digest_time='07:00'))
    assert 'novalidate' not in html
