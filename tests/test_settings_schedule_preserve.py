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


def _selected_time(html):
    """The value the browser would post for digest_time on an untouched form.

    A <select> with no selected option posts its first option, which is exactly
    the bug, so mirror that here rather than asserting on `selected` alone.
    """
    block = re.search(
        r'<select[^>]*name="digest_time".*?</select>', html, re.S)
    assert block, 'digest_time select not found'
    options = re.findall(r'<option value="([^"]*)"([^>]*)>', block.group(0))
    for value, attrs in options:
        if 'selected' in attrs:
            return value
    return options[0][0]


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


def test_listed_times_still_select_normally(app):
    for t in ('06:00', '07:00', '08:00', '12:00', '17:00',
              '18:00', '19:00', '20:00', '21:00'):
        html = _render(app, _user(digest_time=t))
        assert _selected_time(html) == t


def test_no_duplicate_option_for_a_listed_time(app):
    html = _render(app, _user(digest_time='19:00'))
    block = re.search(
        r'<select[^>]*name="digest_time".*?</select>', html, re.S).group(0)
    assert block.count('value="19:00"') == 1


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
        'digest_time': _selected_time(html),
        'timezone': _selected_zone(html),
        'digest_frequency': 'twice_daily',
        'saturday_recap_enabled': '1',
    })
    row = temp_db.get_user(uid)
    assert row['digest_time'] == '07:00,19:00'
    assert row['digest_frequency'] == 'twice_daily'
