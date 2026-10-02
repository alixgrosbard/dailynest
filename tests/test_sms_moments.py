"""
Tests for the right-moment SMS (sms_moments.py + /admin/sms/moment-preview).

NEVER sends: sms_service.send_sms is monkeypatched in every tick test.
Covers the SMS PRD 3.1-3.3 contract:
  - prep-style qualifiers (precision: negatives must NOT match)
  - already-surfaced rule (no sent digest = no text; post-digest items skip)
  - copy shapes incl. first-text STOP suffix + 160-char fit
  - 20:00-20:29 window in the USER's tz; invalid tz = skip, never a default
  - idempotency claim (one per user per local day; second tick no-ops)
  - gates (flags, pilot allowlist, phone, opt-in)
  - tick circuit breaker
  - admin preview endpoint fail-closed on ADMIN_KEY
"""

import json
from datetime import datetime

import pytest
import pytz

import sms_moments
import sms_service


NY = pytz.timezone('America/New_York')
LA = pytz.timezone('America/Los_Angeles')

# A fixed evening in the send window, NY time. Tomorrow = 2026-07-10.
NOW_IN_WINDOW = NY.localize(datetime(2026, 7, 9, 20, 10))
NOW_BEFORE_WINDOW = NY.localize(datetime(2026, 7, 9, 19, 59))
NOW_AFTER_WINDOW = NY.localize(datetime(2026, 7, 9, 20, 30))
TOMORROW = '2026-07-10'

PILOT_EMAIL = 'alixgrosbard@gmail.com'


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setenv('SMS_MOMENTS_ENABLED', '1')


def _make_pilot_user(db, email=PILOT_EMAIL, tz='America/New_York'):
    uid = db.create_user(email, 'google-' + email, 'Alix')
    db.update_user(uid, onboarding_complete=1, timezone=tz)
    db.set_user_sms_optin(uid, '+12025550123')
    return uid


def _backdate(db, table, id_col, row_id, ts='2020-01-01 00:00:00'):
    """Make an item predate any digest (the surfaced rule compares strings)."""
    with db._connection() as conn:
        conn.execute(f"UPDATE {table} SET created_at = ? WHERE {id_col} = ?",
                     (ts, row_id))


def _add_surfaced_event(db, uid, title, kid=None, event_id='ev1'):
    db.add_pending_event(event_id=event_id, title=title,
                         start_time=TOMORROW, child_name=kid, user_id=uid)
    _backdate(db, 'pending_events', 'event_id', event_id)
    db.log_digest(1, 1, 'digest body', user_id=uid)


def _add_surfaced_action(db, uid, task, kid=None, item_id='ai1',
                         item_type='action'):
    db.add_action_item(item_id=item_id, task=task, user_id=uid,
                       deadline=TOMORROW, child_name=kid,
                       item_type=item_type)
    _backdate(db, 'action_items', 'item_id', item_id)
    db.log_digest(1, 1, 'digest body', user_id=uid)


# ---- qualifiers -----------------------------------------------------------

@pytest.mark.parametrize('title', [
    'Spirit Day at Lincoln Elementary',
    'Favorite Team Day at camp',
    'Pajama Day',
    'Crazy Hair Day',
    'Water Day - bring a towel',
    'Wear your class color',
    'Bring a snack to share',
    'Pack your swimsuit for the trip',
    'Show-and-tell Friday',
])
def test_gear_theme_positives(title):
    assert sms_moments.is_gear_theme(title) is True


@pytest.mark.parametrize('title', [
    "Ella's birthday party",
    'Camp Walden Session 2',
    'Field trip to the aquarium',
    '5th Grade Celebration',
    'Back to School Night',
    'Soccer practice',
])
def test_gear_theme_negatives(title):
    assert sms_moments.is_gear_theme(title) is False


@pytest.mark.parametrize('title', [
    'Early dismissal Friday',
    'Early pickup at noon',
    'Half-day for teacher conferences',
    'Late start Wednesday',
    'Noon dismissal',
])
def test_schedule_shift_positives(title):
    assert sms_moments.is_schedule_shift(title) is True


@pytest.mark.parametrize('title', [
    'Soccer practice',
    'School picnic',
    'Early bird registration ends',   # 'early' alone must not match
])
def test_schedule_shift_negatives(title):
    assert sms_moments.is_schedule_shift(title) is False


# ---- surfaced rule --------------------------------------------------------

def test_no_digest_ever_sent_means_nothing_qualifies():
    events = [{'title': 'Spirit Day', 'created_at': '2020-01-01 00:00:00',
               'child_name': '', 'event_id': 'e1'}]
    assert sms_moments.qualify_items(events, [], None) == []


def test_item_created_after_last_digest_is_excluded():
    events = [{'title': 'Spirit Day', 'created_at': '2026-07-09 18:00:00',
               'child_name': '', 'event_id': 'e1'}]
    items = sms_moments.qualify_items(events, [], '2026-07-09 11:00:00')
    assert items == []


def test_priority_order_form_before_gear():
    events = [{'title': 'Spirit Day', 'created_at': '2020-01-01 00:00:00',
               'child_name': 'Lucie', 'event_id': 'e1'}]
    actions = [{'task': 'Sign the permission slip',
                'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
                'item_id': 'a1', 'item_type': 'permission_slip'}]
    items = sms_moments.qualify_items(events, actions, '2026-01-01 00:00:00')
    assert [i['kind'] for i in items] == ['form_due', 'gear']


# ---- copy builder ---------------------------------------------------------

def test_copy_form_due():
    """No generic advice suffix (founder 2026-07-30). "Worth doing
    tonight" was wrong for any task you don't literally DO tonight
    ("Return Jack's library books" -- you leave them by the door tonight
    and return them tomorrow). The deadline alone is always true."""
    items = [{'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
              'text': "Sign Jack's aquarium permission slip", 'key': 'a1'}]
    assert sms_moments.build_moment_text(items) == (
        "Due tomorrow: Sign Jack's aquarium permission slip. - DailyNest")


def test_no_generic_advice_suffix_on_any_task_shape():
    """The regression guard for the whole class: whatever the verb, we
    never bolt on advice about when to do it."""
    for task in ("Return Jack's library books", 'Pay the tuition balance',
                 'RSVP for the class picnic', 'Email the teacher back',
                 'Sign the field trip form'):
        body = sms_moments.build_moment_text(
            [{'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
              'text': task, 'key': 'a1'}])
        assert body == f"Due tomorrow: {task}. - DailyNest", task
        assert 'worth' not in body.lower()


def test_copy_gear_with_kid():
    items = [{'kind': 'gear', 'priority': 1, 'kid': 'Lucie',
              'text': 'Favorite Team Day at camp', 'key': 'e1'}]
    assert sms_moments.build_moment_text(items) == (
        "Favorite Team Day at camp tomorrow! Lay out the team jersey "
        "for Lucie tonight. - DailyNest")


def test_copy_gear_without_kid():
    items = [{'kind': 'gear', 'priority': 1, 'kid': '',
              'text': 'Field Day gear check', 'key': 'e1'}]
    assert sms_moments.build_moment_text(items) == (
        "Lay out what's needed for Field Day gear check tomorrow."
        " - DailyNest")


def test_copy_pilot_night_one_regression():
    """The exact 2026-07-14 live text that Alix rejected:
    'Lay out what Jack,Lucie needs tonight. Water Day (Week 3) tomorrow.'
    Raw comma list, wrong verb, admin parenthetical, no gear suggestion."""
    items = [{'kind': 'gear', 'priority': 1, 'kid': 'Jack,Lucie',
              'text': 'Water Day (Week 3)', 'key': 'e1'}]
    assert sms_moments.build_moment_text(items) == (
        "Water Day tomorrow! Pack swimsuits and towels for Jack and "
        "Lucie tonight. - DailyNest")


def test_copy_gear_suggestions():
    cases = [
        ('Pajama Day', 'Lay out pajamas'),
        ('Favorite Team Day', 'Lay out the team jersey'),
        ('Crazy Hat Day', 'Pick out a hat'),
    ]
    for title, expected in cases:
        items = [{'kind': 'gear', 'priority': 1, 'kid': 'Mia',
                  'text': title, 'key': 'e1'}]
        body = sms_moments.build_moment_text(items)
        assert f"{expected} for Mia tonight." in body, body
        assert body.startswith(title), body


def test_copy_two_kids_verb_agreement():
    items = [{'kind': 'gear', 'priority': 1, 'kid': 'Jack,Lucie',
              'text': 'Rainbow Spirit Day', 'key': 'e1'}]
    body = sms_moments.build_moment_text(items)
    assert 'Jack and Lucie need tonight' in body
    assert 'Jack,Lucie' not in body


def test_copy_three_kids_says_the_kids():
    items = [{'kind': 'schedule_shift', 'priority': 2,
              'kid': 'Jack,Lucie,Mia', 'text': 'Early dismissal',
              'key': 'e1'}]
    assert sms_moments.build_moment_text(items) == (
        "Early dismissal tomorrow for the kids. - DailyNest")


def test_strip_admin_parens_conservative():
    assert sms_moments._strip_admin_parens(
        'Water Day (Week 3)') == 'Water Day'
    assert sms_moments._strip_admin_parens(
        'Favorite Team Day (Theme Day Week 2)') == 'Favorite Team Day'
    # A meaningful parenthetical survives.
    assert sms_moments._strip_admin_parens(
        'Spirit Day (wear blue)') == 'Spirit Day (wear blue)'


def test_copy_schedule_shift():
    items = [{'kind': 'schedule_shift', 'priority': 2, 'kid': 'Mia',
              'text': 'Early pickup at noon', 'key': 'e1'}]
    assert sms_moments.build_moment_text(items) == (
        "Early pickup at noon tomorrow for Mia. - DailyNest")


def test_copy_two_items_names_both():
    """SUPERSEDES the 2026-07-12 count-the-rest design. Founder
    2026-07-28: "do not write things like 'plus 1 more' in the texts you
    send the night before. that is completely unhelpful." A count forces
    her to open the digest at 8pm, which defeats the text. Every item is
    named, in priority order, brand exactly once."""
    items = [{'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
              'text': "Sign Jack's aquarium slip", 'key': 'a1'},
             {'kind': 'gear', 'priority': 1, 'kid': 'Lucie',
              'text': 'Team Day at camp', 'key': 'e1'}]
    body = sms_moments.build_moment_text(items)
    assert body == ("Due tomorrow: Sign Jack's aquarium slip. "
                    "Team Day at camp tomorrow! Lay out the team "
                    "jersey for Lucie tonight. - DailyNest")
    assert 'more' not in body.lower()


def test_copy_consecutive_forms_for_two_kids_group_by_kid():
    """Founder 2026-08-04 (real Heather S. capture): a 4-form night for
    two kids -- Luca, Charles, Charles, Luca -- read as one
    undifferentiated paragraph under a repeated "Due tomorrow:" prefix.
    Fixed in two steps: pool under one prefix, then (founder follow-up:
    "is this the most helpful way to format this?") group BY KID so it
    reads "what do I need for Luca, what do I need for Charles" instead
    of an interleaved wall of text. Kid-group order follows first-seen
    order; items never reorder within their own kid's items."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Luca',
         'text': 'Complete Eye Examination Form on Magnus Health account '
                 'for Luca', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Charles',
         'text': "Complete 2026-2027 Ethical Culture Authorized Student "
                 "Pickup form for Charles", 'key': 'a2'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Charles',
         'text': "Submit Charles's Annual Physical Exam Form on Magnus "
                 "Health", 'key': 'a3'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Luca',
         'text': 'Log in to Magnus Health and update Vital Health Record '
                 'for Luca - next action date has already passed',
         'key': 'a4'},
    ]
    body = sms_moments.build_moment_text(items)
    assert body.startswith('Due tomorrow, Luca: ')
    assert body.count('Due tomorrow') == 1
    assert '—' not in body                  # house rule: no em-dashes
    # Luca's two items both land before Charles's label.
    luca_pos = body.index('Luca:')
    charles_pos = body.index('Charles:')
    eye_pos = body.index('Eye Examination Form')
    vital_pos = body.index('Vital Health Record')
    pickup_pos = body.index('Authorized Student Pickup form')
    physical_pos = body.index('Annual Physical Exam Form')
    assert luca_pos < eye_pos < vital_pos < charles_pos < pickup_pos < physical_pos
    assert body.count('DailyNest') == 1


def test_copy_consecutive_forms_same_kid_no_label():
    """A run of form_due items all for the SAME kid (or all blank) has
    only one group, so a kid label would add nothing -- stays the plain
    "Due tomorrow: X. Y." form."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Sign permission slip', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Pay lunch balance', 'key': 'a2'},
    ]
    body = sms_moments.build_moment_text(items)
    assert body.startswith('Due tomorrow: Sign permission slip. '
                           'Pay lunch balance.')
    assert 'Jack:' not in body


def test_copy_consecutive_forms_three_kids_group_in_order():
    """Grouping generalizes past two kids: three kids, each with one
    item, group in first-seen order with no leftover ungrouped items."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Mia',
         'text': 'Sign the field trip form', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Sam',
         'text': 'Pay the lunch balance', 'key': 'a2'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Ada',
         'text': 'Return the library book', 'key': 'a3'},
    ]
    body = sms_moments.build_moment_text(items)
    assert body.startswith('Due tomorrow, Mia: ')
    for label in ('Mia:', 'Sam:', 'Ada:'):
        assert label in body
    mia_pos = body.index('Mia:')
    sam_pos = body.index('Sam:')
    ada_pos = body.index('Ada:')
    field_pos = body.index('field trip form')
    lunch_pos = body.index('lunch balance')
    library_pos = body.index('library book')
    assert mia_pos < field_pos < sam_pos < lunch_pos < ada_pos < library_pos
    assert body.count('Due tomorrow') == 1
    assert '—' not in body


def test_copy_consecutive_forms_uneven_item_counts_per_kid():
    """One kid with three items, another with one -- items stay together
    under their own kid's label, in original relative order, and the
    heavier kid's group doesn't leak into the other's."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Priya',
         'text': 'Sign the permission slip', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Priya',
         'text': 'Pay the class fee', 'key': 'a2'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Priya',
         'text': 'Submit the health form', 'key': 'a3'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Theo',
         'text': 'Return the signed waiver', 'key': 'a4'},
    ]
    body = sms_moments.build_moment_text(items)
    priya_pos = body.index('Priya:')
    theo_pos = body.index('Theo:')
    slip_pos = body.index('permission slip')
    fee_pos = body.index('class fee')
    health_pos = body.index('health form')
    waiver_pos = body.index('signed waiver')
    assert priya_pos < slip_pos < fee_pos < health_pos < theo_pos < waiver_pos
    # Priya's three items are joined with single periods, no doubling.
    assert '..' not in body
    assert body.count('DailyNest') == 1


def test_copy_consecutive_forms_multi_kid_item_label_reads_naturally():
    """An item shared by two kids ('Jack,Lucie') groups as its own
    section labeled via the same _kid_phrase used everywhere else in
    this file ('Jack and Lucie'), not the raw comma-joined string, and
    is a separate group from a solo-Jack item even though 'Jack' is a
    substring of the shared key."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Sign the solo permission slip', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack,Lucie',
         'text': 'Submit the shared camp waiver', 'key': 'a2'},
    ]
    body = sms_moments.build_moment_text(items)
    assert 'Jack and Lucie: Submit the shared camp waiver.' in body
    assert 'Jack,Lucie' not in body      # never leaks the raw key
    assert body.startswith('Due tomorrow, Jack: '
                           'Sign the solo permission slip. '
                           'Jack and Lucie:')


def test_copy_consecutive_forms_blank_kid_group_has_no_label():
    """A form item with no kid at all (a personal errand of hers) groups
    on its own with NO label -- there's no name to say, and printing a
    blank/'None:' would be worse than the interleaved paragraph this
    whole fix exists to avoid."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': '',
         'text': 'Renew the parking permit', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Sign the field trip form', 'key': 'a2'},
    ]
    body = sms_moments.build_moment_text(items)
    assert 'None:' not in body
    assert ': :' not in body
    assert body.startswith('Due tomorrow: Renew the parking permit. Jack: '
                           'Sign the field trip form.')


def test_copy_form_group_interrupted_by_other_kind_still_pools_locally():
    """A form/gear/form sequence pools the two SEPARATE single-form runs
    independently rather than merging across the gear item in between."""
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Sign permission slip', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Pay lunch balance', 'key': 'a2'},
        {'kind': 'gear', 'priority': 1, 'kid': 'Lucie',
         'text': 'Team Day at camp', 'key': 'e1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Lucie',
         'text': 'Submit field trip waiver', 'key': 'a3'},
    ]
    body = sms_moments.build_moment_text(items)
    assert body.count('Due tomorrow:') == 2
    assert 'Sign permission slip. Pay lunch balance.' in body
    assert 'Team Day at camp tomorrow!' in body
    assert 'Due tomorrow: Submit field trip waiver.' in body


def test_copy_three_items_names_all_three():
    items = [{'kind': 'form_due', 'priority': 0, 'kid': '',
              'text': f'Task number {n}', 'key': f'a{n}'} for n in range(3)]
    body = sms_moments.build_moment_text(items)
    for n in range(3):
        assert f'Task number {n}' in body
    assert 'plus' not in body.lower()
    assert body.count('DailyNest') == 1


def test_copy_first_ever_appends_stop():
    items = [{'kind': 'gear', 'priority': 1, 'kid': '',
              'text': 'Water Day', 'key': 'e1'}]
    body = sms_moments.build_moment_text(items, first_ever=True)
    assert body.endswith(' Reply STOP to opt out.')
    assert len(body) <= 160


def test_copy_fits_160_with_long_title():
    items = [{'kind': 'gear', 'priority': 1, 'kid': 'Alexandra-Josephine',
              'text': 'Spirit Week Superhero Costume Extravaganza Day for '
                      'the Whole Lower School Community Celebration',
              'key': 'e1'}]
    body = sms_moments.build_moment_text(items, first_ever=True)
    assert len(body) <= 160
    assert body.endswith(' Reply STOP to opt out.')


def test_copy_multi_item_names_everything_even_past_one_segment():
    """SUPERSEDES the fits-160 guarantee for multi-item nights. Naming
    every item can exceed one SMS segment; the phone concatenates, and a
    longer complete text beats a short useless one (founder 2026-07-28).
    No truncation, no counting, no ellipsis, brand exactly once."""
    items = [{'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
              'text': 'Pay $326.09 ECFS tuition balance for Jack Grosbard '
                      'at ecfs.myschoolapp.com', 'key': 'a1'},
             {'kind': 'form_due', 'priority': 0, 'kid': 'Lucie',
              'text': "Contact Adelaide's Camp Vega Big Sister, Avery "
                      "Jacobs, if she hasn't reached out", 'key': 'a2'},
             {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
              'text': 'Review ECFS account statement carefully', 'key': 'a3'}]
    body = sms_moments.build_moment_text(items)
    assert 'Pay $326.09' in body
    assert 'Avery' in body
    assert 'account statement' in body
    assert 'plus' not in body.lower()
    assert '...' not in body
    assert body.count('DailyNest') == 1
    # First-ever still carries the compliance suffix, intact, at the end.
    body_first = sms_moments.build_moment_text(items, first_ever=True)
    assert body_first.endswith(' Reply STOP to opt out.')


def test_copy_truncation_never_lands_inside_parenthetical():
    """The Magnus Health case: a long parenthetical forms list must be cut
    BEFORE the paren opens, not mid-list."""
    items = [{'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
              'text': "Complete Jack's Magnus Health records for ECFS "
                      "(Vital Health Record, Prescription Medication Form, "
                      "Inhaler Prescription Form, Allergy/Diabetes/Seizure "
                      "Action Plans, Consent to Treatment, OTC Medication "
                      "Form)", 'key': 'a1'}]
    body = sms_moments.build_moment_text(items)
    assert len(body) <= 160
    assert body.count('(') == body.count(')')   # no dangling paren
    assert body.startswith("Due tomorrow: Complete Jack's "
                           "Magnus Health records for ECFS...")


def test_copy_strips_em_dashes_and_newlines():
    items = [{'kind': 'gear', 'priority': 1, 'kid': '',
              'text': 'Water — Day\nbring a towel', 'key': 'e1'}]
    body = sms_moments.build_moment_text(items)
    assert '—' not in body
    assert '\n' not in body


def test_copy_empty_items_is_empty():
    assert sms_moments.build_moment_text([]) == ''


# ---- window + timezone ----------------------------------------------------

def test_window_boundaries():
    assert sms_moments.in_send_window(NOW_IN_WINDOW) is True
    assert sms_moments.in_send_window(
        NY.localize(datetime(2026, 7, 9, 20, 0))) is True
    assert sms_moments.in_send_window(
        NY.localize(datetime(2026, 7, 9, 20, 29))) is True
    assert sms_moments.in_send_window(NOW_BEFORE_WINDOW) is False
    assert sms_moments.in_send_window(NOW_AFTER_WINDOW) is False


def test_local_now_invalid_tz_is_none():
    assert sms_moments._local_now('Not/AZone') is None
    assert sms_moments._local_now('') is None
    assert sms_moments._local_now(None) is None


def test_local_now_converts_between_zones():
    # 20:10 NY is 17:10 LA — an LA user is NOT in their window yet.
    la_local = sms_moments._local_now('America/Los_Angeles', NOW_IN_WINDOW)
    assert la_local.hour == 17
    assert sms_moments.in_send_window(la_local) is False


# ---- evaluate_user gates --------------------------------------------------

def test_open_beta_any_opted_in_user_passes_pilot_gate(temp_db):
    """Open beta (2026-07-18): consent IS membership — a non-allowlist
    user who opted in clears every gate (silent night only for lack of
    qualifying items)."""
    uid = temp_db.create_user('other@example.com', 'g-other', 'Other')
    temp_db.update_user(uid, timezone='America/New_York',
                        onboarding_complete=1)
    temp_db.set_user_sms_optin(uid, '+12025550199')
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['gates']['in_pilot'] is True
    assert ev['skip_reason'] == 'no_qualifying_items'


def test_evaluate_skips_without_optin(temp_db):
    uid = temp_db.create_user(PILOT_EMAIL, 'g-alix', 'Alix')
    temp_db.update_user(uid, timezone='America/New_York')
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False
    assert ev['skip_reason'] in ('gate:has_phone', 'gate:opted_in')


def test_evaluate_skips_on_invalid_timezone(temp_db):
    uid = _make_pilot_user(temp_db, tz='Mars/OlympusMons')
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False
    assert ev['skip_reason'] == 'gate:timezone_valid'


def test_evaluate_skips_when_flag_off(temp_db, monkeypatch):
    monkeypatch.delenv('SMS_MOMENTS_ENABLED', raising=False)
    uid = _make_pilot_user(temp_db)
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False
    assert ev['skip_reason'] == 'gate:moments_enabled'


def test_evaluate_previews_items_with_flags_off(temp_db, monkeypatch):
    """The PRD's verify-then-flip order: the preview must show tonight's
    items + exact copy while BOTH send flags are still off (would_send
    stays False — that's the tick's business, not the preview's)."""
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    monkeypatch.delenv('SMS_MOMENTS_ENABLED', raising=False)
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Favorite Team Day at camp',
                        kid='Lucie')
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False
    assert ev['skip_reason'] == 'gate:sms_enabled'
    assert len(ev['items']) == 1
    assert 'Lucie' in ev['body']


def test_qualify_dedupes_duplicate_titles():
    events = [{'title': 'Water Day', 'created_at': '2020-01-01 00:00:00',
               'child_name': '', 'event_id': 'e1'},
              {'title': 'Water Day.', 'created_at': '2020-01-01 00:00:00',
               'child_name': '', 'event_id': 'e2'}]
    items = sms_moments.qualify_items(events, [], '2026-01-01 00:00:00')
    assert len(items) == 1


def test_qualify_collapses_same_email_fragments():
    """The 2026-06-14 backtest failure: one tuition email shredded into
    three 'tasks' ('Pay...', 'Alternatively, mail a check...', 'Review the
    statement...'). Same source email -> ONE item in the text."""
    actions = [
        {'task': 'Pay $326.09 ECFS tuition balance for Jack',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1'},
        {'task': 'Alternatively, mail a check payable to Ethical Culture '
                 'Fieldston School with Lucie\'s name on the check',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a2', 'item_type': 'action', 'source_email_id': 'em1'},
        {'task': 'Review ECFS account statement carefully before paying',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a3', 'item_type': 'action', 'source_email_id': 'em1'},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert len(items) == 1
    assert items[0]['text'].startswith('Pay $326.09')


def test_qualify_collapses_action_and_event_for_same_thing():
    """The 2026-07-08 backtest failure: Favorite Team Day arrived as an
    action AND an event from different rows — the text named it twice."""
    actions = [
        {'task': 'Dress Lucie in her favorite team jersey, shirt, or hat '
                 'for Favorite Team Day at Ramapo Country Day Camp',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1'},
    ]
    events = [
        {'title': 'Favorite Team Day (Theme Day Week 2)',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack,Lucie',
         'event_id': 'e1', 'source_email_id': 'em2'},
    ]
    items = sms_moments.qualify_items(events, actions, '2026-01-01 00:00:00')
    assert len(items) == 1
    assert items[0]['kind'] == 'form_due'   # the actionable phrasing wins


def test_qualify_skips_connective_fragments():
    """'Alternatively, mail a check...' is parser shrapnel from a sibling
    instruction, never a standalone task (2026-07-12 backtest re-review:
    the fragments came from DIFFERENT emails, so source grouping alone
    missed them)."""
    actions = [
        {'task': 'Alternatively, mail a check payable to Ethical Culture '
                 'Fieldston School',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1'},
        {'task': 'Also, remember to bring a towel',
         'created_at': '2020-01-01 00:00:00', 'child_name': '',
         'item_id': 'a2', 'item_type': 'action', 'source_email_id': 'em2'},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert items == []


def test_qualify_collapses_same_thread_different_emails():
    """Billing reminder threads spread one obligation across messages —
    the 2026-06-14 ECFS tuition wall had four distinct source emails."""
    actions = [
        {'task': 'Pay $326.09 ECFS tuition balance for Jack',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1',
         'thread_id': 'thread-ecfs'},
        {'task': 'Review ECFS account statement carefully before paying',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a2', 'item_type': 'action', 'source_email_id': 'em2',
         'thread_id': 'thread-ecfs'},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert len(items) == 1
    assert items[0]['text'].startswith('Pay $326.09')


def test_qualify_null_threads_do_not_group():
    """Legacy rows have NULL thread_id — two unrelated items with empty
    threads must both survive."""
    actions = [
        {'task': "Sign Jack's aquarium permission slip",
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1',
         'thread_id': None},
        {'task': 'Return the library books to the front office',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a2', 'item_type': 'action', 'source_email_id': 'em2',
         'thread_id': None},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert len(items) == 2


def test_qualify_keeps_distinct_items_from_distinct_emails():
    actions = [
        {'task': "Sign Jack's aquarium permission slip",
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1'},
    ]
    events = [
        {'title': 'Pajama Day', 'created_at': '2020-01-01 00:00:00',
         'child_name': 'Lucie', 'event_id': 'e1',
         'source_email_id': 'em2'},
    ]
    items = sms_moments.qualify_items(events, actions, '2026-01-01 00:00:00')
    assert len(items) == 2


def test_per_kid_twins_on_one_thread_both_survive():
    """2026-08-11 live defect: ONE Jr Olympics email gave Lucie the white
    team and Jack the green team. Both rows carried the same thread_id and
    near-identical titles, so the thread rule and the 0.6 overlap rule each
    independently deleted Jack — the morning report and the night's text
    named one child of two."""
    actions = [
        {'task': 'Dress Lucie in WHITE for Jr Olympics at Ramapo Country '
                 'Day Camp (Team Woody)',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a1', 'item_type': 'action',
         'source_email_id': 'em1', 'thread_id': 'thread-jr-olympics'},
        {'task': 'Dress Jack in GREEN for Jr Olympics at Ramapo Country '
                 'Day Camp (Team Buzz)',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
         'item_id': 'a2', 'item_type': 'action',
         'source_email_id': 'em2', 'thread_id': 'thread-jr-olympics'},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert [i['kid'] for i in items] == ['Lucie', 'Jack']
    body = sms_moments.build_moment_text(items)
    assert 'WHITE' in body and 'GREEN' in body


def test_per_kid_twins_from_one_email_both_survive():
    """Same class, single source email (the rule-1 half of the same
    defect): two kids, two colors, one message."""
    actions = [
        {'task': 'Send Maya in her red team shirt for Field Day',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Maya',
         'item_id': 'a1', 'item_type': 'action',
         'source_email_id': 'em1', 'thread_id': 'th1'},
        {'task': 'Send Owen in his blue team shirt for Field Day',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Owen',
         'item_id': 'a2', 'item_type': 'action',
         'source_email_id': 'em1', 'thread_id': 'th1'},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert len(items) == 2


def test_generic_kid_label_still_collapses_into_named_twin():
    """The kid guard must not become a dedup hole. Family/Unknown/blank
    name no child, so a generic twin of a named item is still ONE
    obligation and still collapses (it may well BE that child)."""
    for label in ('Family', 'Unknown', '', 'Both'):
        actions = [
            {'task': 'Pay the $326.09 ECFS balance for Jack',
             'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack',
             'item_id': 'a1', 'item_type': 'action',
             'source_email_id': 'em1', 'thread_id': 'th-ecfs'},
            {'task': 'Pay the $326.09 ECFS balance',
             'created_at': '2020-01-01 00:00:00', 'child_name': label,
             'item_id': 'a2', 'item_type': 'action',
             'source_email_id': 'em2', 'thread_id': 'th-ecfs'},
        ]
        items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
        assert len(items) == 1, label


def test_overlapping_kid_lists_still_collapse():
    """'Jack,Lucie' overlaps 'Lucie' — that is the same event said twice,
    not one obligation per child. Unchanged behavior."""
    actions = [
        {'task': 'Dress Lucie in her favorite team jersey for Favorite '
                 'Team Day at Ramapo Country Day Camp',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a1', 'item_type': 'action', 'source_email_id': 'em1'},
    ]
    events = [
        {'title': 'Favorite Team Day (Theme Day Week 2)',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Jack,Lucie',
         'event_id': 'e1', 'source_email_id': 'em2'},
    ]
    items = sms_moments.qualify_items(events, actions, '2026-01-01 00:00:00')
    assert len(items) == 1


def test_same_kid_shredded_task_still_collapses():
    """One kid, one obligation shredded across a thread: still one item.
    The guard only fires when the two rows name DIFFERENT children."""
    actions = [
        {'task': 'Dress Lucie in WHITE for Jr Olympics at Ramapo Country '
                 'Day Camp (Team Woody)',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'Lucie',
         'item_id': 'a1', 'item_type': 'action',
         'source_email_id': 'em1', 'thread_id': 'th1'},
        {'task': 'Dress Lucie in WHITE for Jr Olympics at Ramapo Country '
                 'Day Camp',
         'created_at': '2020-01-01 00:00:00', 'child_name': 'lucie',
         'item_id': 'a2', 'item_type': 'action',
         'source_email_id': 'em2', 'thread_id': 'th1'},
    ]
    items = sms_moments.qualify_items([], actions, '2026-01-01 00:00:00')
    assert len(items) == 1


def test_copy_long_task_leads_with_deadline():
    """Long tasks garbled with mid-sentence 'tonight' (2026-06-21 backtest:
    '...verify your cell number tonight. It's due...'). Lead with the
    deadline instead."""
    items = [{'kind': 'form_due', 'priority': 0, 'kid': 'Lucie',
              'text': 'Watch for Ramapo Camp transportation test text '
                      'message and notify camp if not received',
              'key': 'a1'}]
    body = sms_moments.build_moment_text(items)
    assert body.startswith('Due tomorrow: Watch for Ramapo')
    assert 'tonight. It' not in body


def test_evaluate_no_items_is_silent_night(temp_db):
    uid = _make_pilot_user(temp_db)
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False
    assert ev['skip_reason'] == 'no_qualifying_items'


def test_evaluate_full_path_would_send(temp_db):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Favorite Team Day at camp',
                        kid='Lucie')
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is True
    assert ev['in_window_now'] is True
    assert ev['tomorrow'] == TOMORROW
    assert 'Lucie' in ev['body']
    assert ev['first_ever'] is True
    assert ev['body'].endswith(' Reply STOP to opt out.')


def test_evaluate_respects_existing_claim(temp_db):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    temp_db.claim_sms_moment(uid, '2026-07-09')
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False
    assert ev['skip_reason'] == 'already_claimed_today'


def test_evaluate_dismissed_item_does_not_qualify(temp_db):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET dismissed_at = "
                     "CURRENT_TIMESTAMP WHERE event_id = 'ev1'")
    user = temp_db.get_user(uid)
    ev = sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW)
    assert ev['would_send'] is False


# ---- idempotency ----------------------------------------------------------

def test_claim_is_once_per_day(temp_db):
    uid = _make_pilot_user(temp_db)
    assert temp_db.claim_sms_moment(uid, '2026-07-09') is True
    assert temp_db.claim_sms_moment(uid, '2026-07-09') is False
    # A new local day claims fresh.
    assert temp_db.claim_sms_moment(uid, '2026-07-10') is True


def test_stamp_and_count(temp_db):
    uid = _make_pilot_user(temp_db)
    temp_db.claim_sms_moment(uid, '2026-07-09')
    assert temp_db.count_sent_sms_moments(uid) == 0
    temp_db.stamp_sms_moment(uid, '2026-07-09', 'sent')
    assert temp_db.count_sent_sms_moments(uid) == 1
    row = temp_db.get_sms_moment(uid, '2026-07-09')
    assert row['status'] == 'sent'
    assert row['sent_at'] is not None


# ---- the tick -------------------------------------------------------------

def _capture_sends(monkeypatch):
    sends = []

    def _fake_send(to, body, db=None, user_tz='America/New_York',
                   force=False):
        sends.append({'to': to, 'body': body, 'user_tz': user_tz,
                      'force': force})
        return {'sent': True}

    monkeypatch.setattr(sms_moments.sms_service, 'send_sms', _fake_send)
    return sends


def test_tick_flags_off_sends_nothing(temp_db, monkeypatch):
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    sends = _capture_sends(monkeypatch)
    result = sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert result['aborted'] == 'flags_off'
    assert sends == []


def test_tick_sends_in_window_and_stamps(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Favorite Team Day at camp',
                        kid='Lucie')
    sends = _capture_sends(monkeypatch)
    result = sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert len(sends) == 1
    assert sends[0]['to'] == '+12025550123'
    assert sends[0]['user_tz'] == 'America/New_York'
    assert sends[0]['force'] is False          # quiet hours NEVER bypassed
    assert 'Lucie' in sends[0]['body']
    assert result['sent'] == [(PILOT_EMAIL, 'sent')]
    assert temp_db.count_sent_sms_moments(uid) == 1


def test_tick_is_idempotent_same_evening(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sends = _capture_sends(monkeypatch)
    sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    second = sms_moments.run_moment_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 20, 20)))
    assert len(sends) == 1                     # no double text
    assert (PILOT_EMAIL, 'already_claimed_today') in second['skipped']


def test_tick_outside_window_sends_nothing(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sends = _capture_sends(monkeypatch)
    result = sms_moments.run_moment_tick(temp_db, NOW_BEFORE_WINDOW)
    assert sends == []
    assert (PILOT_EMAIL, 'outside_window') in result['skipped']
    # Nothing was claimed — the 19:45 tick can still send tonight.
    assert temp_db.get_sms_moment(uid, '2026-07-09') is None


def test_tick_wrong_timezone_user_not_in_window(temp_db, monkeypatch):
    # LA user at 19:45 NY time is 16:45 local — must NOT send.
    _make_pilot_user(temp_db, tz='America/Los_Angeles')
    sends = _capture_sends(monkeypatch)
    result = sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert sends == []


def test_tick_circuit_breaker(temp_db, monkeypatch):
    monkeypatch.setattr(sms_moments, 'TICK_MAX_SENDS', 5)
    for n in range(6):
        uid = _make_pilot_user(temp_db, email=f'beta{n}@example.com')
        _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='K',
                            event_id=f'ev{n}')
    sends = _capture_sends(monkeypatch)
    result = sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert sends == []                         # abort = NOTHING sends
    assert result['aborted'].startswith('circuit_breaker_')


def test_tick_only_texts_opted_in_users(temp_db, monkeypatch):
    """The tick iterates the opt-in query, never the whole user table:
    an active user WITHOUT consent gets nothing even in the open beta."""
    uid = temp_db.create_user('noconsent@example.com', 'g-nc', 'NoConsent')
    temp_db.update_user(uid, timezone='America/New_York',
                        onboarding_complete=1)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='K')
    sends = _capture_sends(monkeypatch)
    sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert sends == []


def test_window_correct_on_dst_transition_day():
    # US DST fall-back day 2026-11-01: 20:10 wall clock is still 20:10
    # local — the window check uses wall-clock minutes, which is exactly
    # what "before bedtime" means regardless of UTC offset.
    fall_back_evening = NY.localize(datetime(2026, 11, 1, 20, 10))
    assert sms_moments.in_send_window(fall_back_evening) is True
    spring_fwd = pytz.timezone('America/New_York').localize(
        datetime(2026, 3, 8, 20, 10))
    assert sms_moments.in_send_window(spring_fwd) is True


# ---- backtest ---------------------------------------------------------------

def test_backtest_finds_past_would_have_texted_night(temp_db):
    uid = _make_pilot_user(temp_db)
    # An event 3 days ago (relative to real now) that was gear-qualifying.
    from datetime import datetime as _dt, timedelta as _td
    import pytz as _pytz
    tz = _pytz.timezone('America/New_York')
    past_target = (_dt.now(tz) - _td(days=3)).strftime('%Y-%m-%d')
    temp_db.add_pending_event(event_id='past1', title='Spirit Day',
                              start_time=past_target, child_name='Lucie',
                              user_id=uid)
    _backdate(temp_db, 'pending_events', 'event_id', 'past1')
    result = sms_moments.backtest_user(temp_db, temp_db.get_user(uid),
                                       days=14)
    assert result['ok'] is True
    assert result['days'] == 14
    assert result['nights_with_text'] == 1
    assert result['silent_nights'] == 13
    hit = [e for e in result['evenings'] if e['would_text']][0]
    assert hit['covers'] == past_target
    assert 'Lucie' in hit['body']


def test_backtest_all_silent_when_no_items(temp_db):
    uid = _make_pilot_user(temp_db)
    result = sms_moments.backtest_user(temp_db, temp_db.get_user(uid),
                                       days=7)
    assert result['nights_with_text'] == 0
    assert result['silent_nights'] == 7


def test_backtest_days_clamped(temp_db):
    uid = _make_pilot_user(temp_db)
    assert sms_moments.backtest_user(
        temp_db, temp_db.get_user(uid), days=90)['days'] == 30
    assert sms_moments.backtest_user(
        temp_db, temp_db.get_user(uid), days='junk')['days'] == 14


def test_backtest_invalid_timezone(temp_db):
    uid = _make_pilot_user(temp_db, tz='Bad/Zone')
    result = sms_moments.backtest_user(temp_db, temp_db.get_user(uid))
    assert result['ok'] is False
    assert result['error'] == 'invalid_timezone'


# ---- morning report ---------------------------------------------------------

MORNING = NY.localize(datetime(2026, 7, 9, 8, 30))


def _capture_emails(monkeypatch):
    sent = []

    class _FakeEmailService:
        @staticmethod
        def send_email(to, subject, html_body, **kw):
            sent.append({'to': to, 'subject': subject, 'html': html_body, **kw})
            return {'id': 'recap-provider-id'}

    import sys
    monkeypatch.setitem(sys.modules, 'email_service', _FakeEmailService)
    return sent


def test_morning_report_emails_founder_once(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Favorite Team Day at camp',
                        kid='Lucie')
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert result['emailed'] == [PILOT_EMAIL]
    assert len(sent) == 1
    assert sent[0]['to'] == PILOT_EMAIL
    assert sent[0]['subject'] == 'Review 1 SMS draft before 8pm ET'
    assert 'Favorite Team Day' in sent[0]['html']
    lock = temp_db.get_lifecycle_send(
        sms_moments.FOUNDER_RECAP_USER, sms_moments.DAILY_RECAP_CAMPAIGN,
        sms_moments.DAILY_RECAP_PURPOSE, '2026-07-09')
    assert lock['send_status'] == 'sent'
    assert lock['provider_message_id'] == 'recap-provider-id'


def test_morning_report_silent_night_does_not_email(temp_db, monkeypatch):
    _make_pilot_user(temp_db)
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert sent == []
    assert result['emailed'] == []
    assert ('*', 'no_texts_to_review') in result['skipped']


def test_morning_report_empty_scan_does_not_consume_day(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    sent = _capture_emails(monkeypatch)
    sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert temp_db.get_sms_moment(uid, '2026-07-09', 'daily_recap') is None
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    later = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert later['emailed'] == [PILOT_EMAIL]
    assert len(sent) == 1


@pytest.mark.parametrize('failed_result', [False, None, {}, {'error': 'unavailable'}])
def test_morning_report_unconfirmed_send_retries_frozen_payload(
        temp_db, monkeypatch, failed_result):
    import sys
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sent = _capture_emails(monkeypatch)
    calls = []
    sender = sys.modules['email_service'].send_email

    def fail_once(*args, **kwargs):
        calls.append((args, kwargs))
        return failed_result if len(calls) == 1 else sender(*args, **kwargs)

    monkeypatch.setattr(sys.modules['email_service'], 'send_email', fail_once)
    first = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert first['emailed'] == []
    assert ('*', 'email_failed') in first['skipped']
    row = temp_db.get_lifecycle_send(
        '__founder_sms_recap__', 'founder_sms_recap', 'daily_recap', '2026-07-09')
    assert row['send_status'] == 'failed'
    assert row['provider_message_id'] is None
    # A later tick must use the original recipient and rendered report even
    # when settings and current qualifying items have changed.
    monkeypatch.setenv('NOTIFY_EMAIL', 'changed@example.com')
    with temp_db._connection() as conn:
        conn.execute('DELETE FROM pending_events WHERE user_id = ?', (uid,))
    second = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert second['emailed'] == [PILOT_EMAIL]
    assert len(sent) == 1
    assert sent[0]['to'] == PILOT_EMAIL
    assert 'Spirit Day' in sent[0]['html']
    assert calls[0] == calls[1]
    assert calls[0][1]['idempotency_key']
    third = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert third['emailed'] == []
    assert len(calls) == 2


def test_morning_report_concurrent_ticks_send_once(temp_db, monkeypatch):
    import sys
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sent = _capture_emails(monkeypatch)
    sender = sys.modules['email_service'].send_email
    entered, release = Event(), Event()

    def blocked_sender(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return sender(*args, **kwargs)

    monkeypatch.setattr(sys.modules['email_service'], 'send_email', blocked_sender)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(sms_moments.run_morning_report_tick, temp_db, MORNING)
        assert entered.wait(5)
        try:
            second = sms_moments.run_morning_report_tick(temp_db, MORNING)
            assert second['emailed'] == []
        finally:
            release.set()
        assert first.result()['emailed'] == [PILOT_EMAIL]
    assert len(sent) == 1
    assert sent[0]['idempotency_key']


def test_morning_report_crashed_claim_retries_same_provider_request(
        temp_db, monkeypatch):
    import sys
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    _capture_emails(monkeypatch)
    accepted = {}
    attempts = []

    def uncertain_provider(**kwargs):
        attempts.append(kwargs)
        key = kwargs['idempotency_key']
        if key not in accepted:
            accepted[key] = kwargs
            raise TimeoutError('response lost after provider acceptance')
        assert accepted[key] == kwargs
        return {'id': 'accepted-before-timeout'}

    monkeypatch.setattr(sys.modules['email_service'], 'send_email', uncertain_provider)
    assert sms_moments.run_morning_report_tick(temp_db, MORNING)['emailed'] == []
    # Model a process crash while the send was in flight. Existing DB claim
    # logic must reclaim it without changing the frozen provider request.
    with temp_db._connection() as conn:
        conn.execute("UPDATE lifecycle_sends SET send_status='claimed', "
                     "created_at='2020-01-01T00:00:00' "
                     "WHERE campaign='founder_sms_recap'")
    retry = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert retry['emailed'] == [PILOT_EMAIL]
    assert len(attempts) == 2
    assert len(accepted) == 1
    row = temp_db.get_lifecycle_send(
        '__founder_sms_recap__', 'founder_sms_recap', 'daily_recap', '2026-07-09')
    assert row['provider_message_id'] == 'accepted-before-timeout'


def test_morning_report_failed_queue_never_replays_after_window(
        temp_db, monkeypatch):
    import sys
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    _capture_emails(monkeypatch)
    monkeypatch.setattr(sys.modules['email_service'], 'send_email', lambda **kw: False)
    sms_moments.run_morning_report_tick(temp_db, MORNING)
    sent = _capture_emails(monkeypatch)
    sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 12, 0)))
    sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 10, 8, 30)))
    assert sent == []
    row = temp_db.get_lifecycle_send(
        '__founder_sms_recap__', 'founder_sms_recap', 'daily_recap', '2026-07-09')
    assert row['send_status'] == 'failed'


@pytest.mark.parametrize('status,reason', [
    ('sent', 'already_sent_today'), ('claimed', 'legacy_recap_unconfirmed'),
    ('failed', 'legacy_recap_unconfirmed')])
def test_morning_report_respects_legacy_send_without_calling_unknown_sent(
        temp_db, monkeypatch, status, reason):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    temp_db.claim_sms_moment(uid, '2026-07-09', 'daily_recap')
    temp_db.stamp_sms_moment(uid, '2026-07-09', status, 'daily_recap')
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert sent == []
    assert ('*', reason) in result['skipped']


def test_morning_report_all_timezones_in_one_email(temp_db, monkeypatch):
    """ET + PT land in the same 8:30am ET recap — not two emails."""
    et = _make_pilot_user(temp_db, email=PILOT_EMAIL, tz='America/New_York')
    pt = _make_pilot_user(temp_db, email='west@example.com',
                          tz='America/Los_Angeles')
    _add_surfaced_event(temp_db, et, 'Spirit Day', kid='K', event_id='ev-et')
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert len(sent) == 1
    assert result['emailed'] == [PILOT_EMAIL]
    html = sent[0]['html']
    assert PILOT_EMAIL in html
    assert 'west@example.com' not in html
    assert 'Spirit Day' in html
    assert 'Silent night' not in html
    assert sent[0]['subject'] == 'Review 1 SMS draft before 8pm ET'
    # A later tick (Pacific's old 8am window) must not send again.
    later = sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 11, 30)))
    assert later['emailed'] == []
    assert ('*', 'already_sent_today') in later['skipped']
    assert len(sent) == 1


def test_morning_report_once_per_day(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sent = _capture_emails(monkeypatch)
    first = sms_moments.run_morning_report_tick(temp_db, MORNING)
    second = sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 11, 5)))
    assert len(first['emailed']) == 1
    assert len(sent) == 1
    assert ('*', 'already_sent_today') in second['skipped']
    assert second['emailed'] == []


def test_morning_report_afternoon_never_sends(temp_db, monkeypatch):
    """A restart at 3pm (or 10:37pm, which is what happened on
    2026-08-27) must not mail a preview of tonight's texts. The recap
    says 'flag it before tonight'; after the window that is a lie."""
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 15, 5)))
    assert sent == []
    assert result['emailed'] == []
    assert ('*', 'after_recap_window') in result['skipped']
    assert sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 22, 37)))['emailed'] == []


def test_morning_report_late_skip_does_not_spend_tomorrows_check(
        temp_db, monkeypatch):
    """The window check runs BEFORE the claim, so an afternoon tick
    leaves the day unclaimed and the next morning still gets its one
    recap."""
    _make_pilot_user(temp_db)
    sent = _capture_emails(monkeypatch)
    sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 15, 5)))
    assert sent == []
    result = sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 10, 8, 30)))
    assert sent == []
    assert result['emailed'] == []
    assert ('*', 'no_texts_to_review') in result['skipped']


def test_morning_report_subject_counts_already_sent_texts(temp_db,
                                                          monkeypatch):
    """A parent whose text already went out still shows in the body, so
    the subject has to count them. On 2026-08-27 the subject said
    '1 text queued' over a body carrying five."""
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    # Their evening claim is already spent for this local day.
    temp_db.claim_sms_moment(uid, '2026-07-09', sms_moments.PURPOSE, '[]')
    temp_db.stamp_sms_moment(uid, '2026-07-09', 'sent', sms_moments.PURPOSE)
    sent = _capture_emails(monkeypatch)
    sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert len(sent) == 1
    assert sent[0]['subject'] == 'Review 1 SMS draft before 8pm ET'
    assert 'Spirit Day' in sent[0]['html']
    assert 'Silent night' not in sent[0]['html']


def test_morning_report_before_8am_et_noop(temp_db, monkeypatch):
    _make_pilot_user(temp_db)
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 7, 30)))
    assert sent == []
    assert result['emailed'] == []
    assert ('*', 'before_recap_hour') in result['skipped']


def test_morning_report_late_morning_still_sends(temp_db, monkeypatch):
    """Missed the 8am tick — 9:01 ET still sends the day's one recap."""
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(
        temp_db, NY.localize(datetime(2026, 7, 9, 9, 1)))
    assert len(sent) == 1
    assert result['emailed'] == [PILOT_EMAIL]


def test_morning_report_does_not_block_evening_send(temp_db, monkeypatch):
    """The daily recap claim is its own purpose — the evening text for
    the same local day must still go out."""
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    _capture_emails(monkeypatch)
    sms_moments.run_morning_report_tick(temp_db, MORNING)
    sends = _capture_sends(monkeypatch)
    sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert len(sends) == 1


def test_morning_report_flags_off_noop(temp_db, monkeypatch):
    monkeypatch.delenv('SMS_MOMENTS_ENABLED', raising=False)
    _make_pilot_user(temp_db)
    sent = _capture_emails(monkeypatch)
    result = sms_moments.run_morning_report_tick(temp_db, MORNING)
    assert sent == []
    assert result['ran'] is False


def test_tick_send_failure_stamps_failed(temp_db, monkeypatch):
    uid = _make_pilot_user(temp_db)
    _add_surfaced_event(temp_db, uid, 'Spirit Day', kid='Lucie')
    monkeypatch.setattr(
        sms_moments.sms_service, 'send_sms',
        lambda *a, **k: {'sent': False, 'error': 'boom'})
    result = sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    row = temp_db.get_sms_moment(uid, '2026-07-09')
    assert row['status'] == 'failed'
    assert result['sent'] == []
    # The claim stands — we do NOT retry tonight (no retry loops on a
    # channel that costs money; tomorrow is a fresh day).
    assert temp_db.claim_sms_moment(uid, '2026-07-09') is False


# ---- brand as signature, news first (founder 2026-07-28) ------------------

def test_brand_is_a_signature_not_a_prefix():
    """A lock screen truncates ~100 chars, so the opening words must be
    the news. The brand still appears, for the majority who never save
    the contact and to keep toll-free traffic identifiable."""
    items = [{'kind': 'gear', 'priority': 1, 'kid': 'Lucie',
              'text': 'Water Day', 'key': 'e1'}]
    body = sms_moments.build_moment_text(items)
    assert not body.startswith('DailyNest:')
    assert body.startswith('Water Day tomorrow!')
    assert body.endswith(' - DailyNest')


def test_brand_appears_exactly_once_on_multi_item_nights():
    """The multi-item tail already names DailyNest; the signature would
    say it twice."""
    items = [{'kind': 'gear', 'priority': 1, 'kid': '', 'text': 'Water Day',
              'key': 'e1'},
             {'kind': 'form_due', 'priority': 0, 'kid': '',
              'text': 'Sign the slip', 'key': 'a1'}]
    body = sms_moments.build_moment_text(items)
    assert body.count('DailyNest') == 1


def test_every_shape_still_fits_one_segment():
    shapes = [
        {'kind': 'gear', 'priority': 1, 'kid': 'Jack,Lucie',
         'text': 'Favorite Team Day (Theme Day Week 2)', 'key': 'e1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': "Complete Jack's Magnus Health records for ECFS "
                 "(Vital Health Record, Prescription Medication Form)",
         'key': 'a1'},
        {'kind': 'schedule_shift', 'priority': 2, 'kid': 'Mia',
         'text': 'Early pickup at noon', 'key': 'e2'},
    ]
    for shape in shapes:
        for first in (False, True):
            body = sms_moments.build_moment_text([shape], first_ever=first)
            assert len(body) <= 160, (len(body), body)


# ---------------------------------------------------------------------------
# Founder 2026-10-02: "SMS 8pm texts say 'unknown' too often. It reads
# clunky." A generic kid label is no name and never prints as one.
# ---------------------------------------------------------------------------

def test_generic_kid_label_never_prints_in_a_single_text():
    for label in ('Unknown', 'unknown', 'Family', 'Both', 'Unknown,Family'):
        gear = sms_moments.build_moment_text(
            [{'kind': 'gear', 'priority': 1, 'kid': label,
              'text': 'Pajama Day', 'key': 'e1'}])
        assert gear == ('Lay out pajamas for Pajama Day tomorrow.'
                        ' - DailyNest'), label
        shift = sms_moments.build_moment_text(
            [{'kind': 'schedule_shift', 'priority': 2, 'kid': label,
              'text': 'Early dismissal', 'key': 'e2'}])
        assert shift == 'Early dismissal tomorrow. - DailyNest', label
        plain = sms_moments.build_moment_text(
            [{'kind': 'gear', 'priority': 1, 'kid': label,
              'text': 'Spirit Day', 'key': 'e3'}])
        assert plain == ("Lay out what's needed for Spirit Day tomorrow."
                         " - DailyNest"), label


def test_generic_label_mixed_with_a_name_keeps_only_the_name():
    body = sms_moments.build_moment_text(
        [{'kind': 'gear', 'priority': 1, 'kid': 'Jack,Unknown',
          'text': 'Spirit Day', 'key': 'e1'}])
    assert body == ('Spirit Day tomorrow! Lay out what Jack needs tonight.'
                    ' - DailyNest')


def test_unknown_forms_lead_unlabeled_and_never_say_unknown():
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Sign the field trip form for Jack', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Unknown',
         'text': 'Pay the lunch balance', 'key': 'a2'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Family',
         'text': 'RSVP for the class picnic', 'key': 'a3'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Lucie',
         'text': 'Return the library book', 'key': 'a4'},
    ]
    body = sms_moments.build_moment_text(items)
    assert 'nknown' not in body and 'Family' not in body
    assert body == ('Due tomorrow: Pay the lunch balance. RSVP for the class '
                    'picnic. Jack: Sign the field trip form. Lucie: Return '
                    'the library book. - DailyNest')


def test_all_generic_forms_are_one_plain_list():
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Unknown',
         'text': 'Pay the lunch balance', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': '',
         'text': 'Sign the photo release', 'key': 'a2'},
    ]
    body = sms_moments.build_moment_text(items)
    assert body == ('Due tomorrow: Pay the lunch balance. Sign the photo '
                    'release. - DailyNest')


# Founder 2026-10-02, round two: "Just don't say anything if we don't know
# the kid. Don't write family. Name the school or program."

_KIDS = [{'name': 'Jack', 'school': 'Ethical Culture Fieldston School'},
         {'name': 'Lucie', 'school': 'Riverside Elementary', 'camp': 'Camp Ramapo'}]


def _prog(item):
    return sms_moments.attach_programs([item], _KIDS)[0].get('program', '')


def test_program_from_the_familys_own_school_by_domain():
    assert _prog({'kind': 'gear', 'kid': 'Unknown', 'text': 'Pajama Day',
                  'sender': 'Front Office <office@news.ecfs.org>'}) == \
        'Ethical Culture Fieldston School'
    assert _prog({'kind': 'gear', 'kid': '', 'text': 'Water Day',
                  'sender': 'Camp Office <hello@campramapo.com>'}) == 'Camp Ramapo'


def test_program_from_an_org_display_name():
    assert _prog({'kind': 'form_due', 'kid': 'Family', 'text': 'Pay the dues',
                  'sender': 'Westside Soccer League <info@wsl.org>'}) == \
        'Westside Soccer League'


def test_no_program_from_a_person_or_a_bare_address():
    assert _prog({'kind': 'form_due', 'kid': '', 'text': 'Send the check',
                  'sender': 'David Cohen <dcohen@gmail.com>'}) == ''
    assert _prog({'kind': 'form_due', 'kid': '', 'text': 'Send the check',
                  'sender': 'dcohen@gmail.com'}) == ''
    assert _prog({'kind': 'form_due', 'kid': '', 'text': 'Send the check',
                  'sender': ''}) == ''


def test_no_program_when_the_title_already_names_it_or_a_kid_is_known():
    assert _prog({'kind': 'schedule_shift', 'kid': '',
                  'text': 'ECFS: early dismissal',
                  'sender': 'Office <office@ecfs.org>'}) == ''
    assert _prog({'kind': 'schedule_shift', 'kid': '',
                  'text': 'Camp Ramapo early pickup',
                  'sender': 'Camp Office <hello@campramapo.com>'}) == ''
    assert _prog({'kind': 'gear', 'kid': 'Jack', 'text': 'Pajama Day',
                  'sender': 'Office <office@ecfs.org>'}) == ''


def test_program_leads_each_kind_of_text():
    gear = {'kind': 'gear', 'priority': 1, 'kid': 'Unknown',
            'text': 'Pajama Day', 'key': 'e1', 'program': 'Riverside Elementary'}
    assert sms_moments.build_moment_text([gear]) == (
        'Lay out pajamas for Pajama Day at Riverside Elementary tomorrow.'
        ' - DailyNest')
    shift = {'kind': 'schedule_shift', 'priority': 2, 'kid': '',
             'text': 'Early dismissal', 'key': 'e2', 'program': 'Camp Ramapo'}
    assert sms_moments.build_moment_text([shift]) == (
        'Early dismissal at Camp Ramapo tomorrow. - DailyNest')
    form = {'kind': 'form_due', 'priority': 0, 'kid': 'Family',
            'text': 'Pay the lunch balance', 'key': 'a1',
            'program': 'Riverside Elementary'}
    assert sms_moments.build_moment_text([form]) == (
        'Due tomorrow: Pay the lunch balance for Riverside Elementary.'
        ' - DailyNest')


def test_program_groups_beside_kids_and_nothing_says_family():
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': 'Jack',
         'text': 'Sign the field trip form', 'key': 'a1'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Unknown',
         'text': 'Pay the lunch balance', 'key': 'a2',
         'program': 'Riverside Elementary'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Family',
         'text': 'RSVP for the picnic', 'key': 'a3'},
    ]
    body = sms_moments.build_moment_text(items)
    assert body == ('Due tomorrow: Pay the lunch balance for Riverside '
                    'Elementary. RSVP for the picnic. Jack: Sign the field '
                    'trip form. - DailyNest')


def test_same_program_forms_each_say_it():
    items = [
        {'kind': 'form_due', 'priority': 0, 'kid': '', 'key': 'a1',
         'text': 'Pay the lunch balance', 'program': 'Riverside Elementary'},
        {'kind': 'form_due', 'priority': 0, 'kid': 'Unknown', 'key': 'a2',
         'text': 'Sign the photo release', 'program': 'Riverside Elementary'},
    ]
    assert sms_moments.build_moment_text(items) == (
        'Due tomorrow: Pay the lunch balance for Riverside Elementary. Sign '
        'the photo release for Riverside Elementary. - DailyNest')


def test_founders_swim_class_example():
    """Founder 2026-10-02: 'It should be "pack swimsuits and towels for
    Imagine swim class".' No kid, no Family, the program inside the line."""
    for kid in ('', 'Unknown', 'Family'):
        item = {'kind': 'gear', 'priority': 1, 'kid': kid, 'key': 'e1',
                'text': 'Swim class', 'program': 'Imagine Swim'}
        assert sms_moments.build_moment_text([item]) == (
            'Pack swimsuits and towels for Imagine swim class tomorrow.'
            ' - DailyNest'), kid


def test_program_phrase_folds_shared_words():
    pp = sms_moments._program_phrase
    assert pp('Swim class', 'Imagine Swim') == 'Imagine swim class'
    assert pp('Water Day', 'Camp Ramapo') == 'Water Day at Camp Ramapo'
    assert pp('Water Day', '') == 'Water Day'


def test_known_kid_keeps_the_kid_and_skips_the_program():
    item = {'kind': 'gear', 'priority': 1, 'kid': 'Lucie', 'key': 'e1',
            'text': 'Swim class', 'program': 'Imagine Swim'}
    assert sms_moments.build_moment_text([item]) == (
        'Swim class tomorrow! Pack swimsuits and towels for Lucie tonight.'
        ' - DailyNest')


def test_swim_class_end_to_end_from_the_sender():
    item = {'kind': 'gear', 'priority': 1, 'kid': 'Unknown', 'key': 'e1',
            'text': 'Swim class', 'sender': 'Imagine Swim <hello@imagineswim.com>'}
    sms_moments.attach_programs([item], _KIDS)
    assert sms_moments.build_moment_text([item]) == (
        'Pack swimsuits and towels for Imagine swim class tomorrow.'
        ' - DailyNest')


def test_loose_brand_display_names_never_name_a_program():
    for sender in ('Target Customer Team <hello@target.com>',
                   'Aetna Health Services <no-reply@aetna.com>',
                   'Acme Inc <news@acme.com>'):
        assert _prog({'kind': 'gear', 'kid': '', 'text': 'Water Day',
                      'sender': sender}) == '', sender


def test_morning_preview_email_never_shows_unknown():
    ev = {'items': [{'kind': 'gear', 'text': 'Water Day', 'kid': 'Unknown'},
                    {'kind': 'gear', 'text': 'Hat Day', 'kid': 'Jack,Family'}],
          'body': 'x', 'would_send': True, 'tomorrow': '2026-10-03'}
    if not sms_moments._report_shows_text(ev):
        return
    html = sms_moments._morning_report_html(ev)
    assert 'Unknown' not in html and 'Family' not in html
    assert 'Hat Day (Jack)' in html
