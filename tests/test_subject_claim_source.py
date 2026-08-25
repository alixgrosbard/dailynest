"""Hard claims in the subject/hero need a source. Unsure → a briefing count."""
import datetime as _dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_worth
import subject_voice as sv
from digest_sender import DigestSender


TUESDAY = _dt.datetime(2026, 8, 25, 7, 0)  # Tuesday
CHARLES_SUBJECT = "Charles's first day of camp is today"
CHARLES_ROW = {
    'kind': 'action',
    'text': ("Complete camper's medical/health forms and upload to "
             "CampInTouch portal (Forms & Documents section) before "
             "first day of camp"),
    'title': ("Complete camper's medical/health forms before first day"),
    'child_name': 'Charles',
    'date': '2026-08-24',
    'item_type': '',
}


def _sender(now=TUESDAY, n=3):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = 'parent@example.com'
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    s._v2_rendered_op_row_count = n
    return s


def test_unsourced_school_closed_goes_neutral():
    assert sv.should_use_neutral_subject('School closed today') is True
    s = _sender()
    assert s._sourced_or_neutral_subject(
        'School closed today') == 'Your Tuesday briefing: 3 things'


def test_calendar_stamped_closed_may_still_lead():
    item = {
        'text': 'Yom Kippur - school closed',
        'title': 'Yom Kippur - school closed',
        '_school_calendar': True,
        'source': 'school_calendar',
        '_school_calendar_kind': 'no_school',
        'source_subject': 'published school calendar',
        'date': '2026-08-25',
    }
    assert sv.should_use_neutral_subject('School closed today', item) is False
    s = _sender()
    s._v2_voice_lead_item = item
    assert s._sourced_or_neutral_subject('School closed today') == (
        'School closed today')
    sourced = sv.claim_item_for_subject('School closed today', [item])
    assert sourced is item


def test_relative_first_day_today_charles_stays_blocked():
    assert sv.looks_like_first_day_today_claim(CHARLES_SUBJECT)
    assert sv.should_use_neutral_subject(CHARLES_SUBJECT, CHARLES_ROW) is True
    s = _sender()
    s._v2_voice_lead_item = CHARLES_ROW
    assert s._sourced_or_neutral_subject(CHARLES_SUBJECT) == (
        'Your Tuesday briefing: 3 things')


def test_canceled_without_date_or_source_goes_neutral():
    item = {'title': 'Soccer practice canceled', 'text': 'Soccer practice canceled'}
    assert sv.should_use_neutral_subject('Soccer practice canceled', item) is True
    assert sv.should_use_neutral_subject('Soccer practice canceled') is True
    dated = {'title': 'Soccer canceled', 'date': '2026-08-25'}
    assert sv.should_use_neutral_subject('Soccer canceled', dated) is False
    sourced = {'title': 'Game canceled', 'gmail_id': 'abc123'}
    assert sv.should_use_neutral_subject('Game canceled', sourced) is False
    s = _sender()
    assert s._sourced_or_neutral_subject(
        'Soccer practice canceled') == 'Your Tuesday briefing: 3 things'


def test_one_thing_skips_unsourced_closed_claim():
    out = digest_worth.pick_one_thing(
        this_week=[{
            'title': 'School closed today',
            'date': '2026-08-25',
        }],
        today_iso='2026-08-25',
    )
    assert out is None


def test_neutral_briefing_subject_shape():
    assert sv.neutral_briefing_subject(TUESDAY, 3) == (
        'Your Tuesday briefing: 3 things')
    assert sv.neutral_briefing_subject(TUESDAY, 1) == (
        'Your Tuesday briefing: 1 thing')
    assert sv.neutral_briefing_subject(TUESDAY, 0) == 'Your Tuesday briefing'


def test_snack_is_not_a_hard_claim():
    assert sv.should_use_neutral_subject('Bring snack for 8U') is False


def test_first_day_today_without_a_date_uses_neutral():
    assert sv.should_use_neutral_subject(
        "Kid's first day of camp is today") is True


def test_real_first_day_today_with_date_stays():
    item = {
        'text': 'First day of camp',
        'date': '2026-08-25',
    }
    assert sv.should_use_neutral_subject(
        "Kid's first day of camp is today", item) is False


def test_item_that_sources_closed_day_finds_the_calendar_stamp():
    closed = {
        '_school_calendar_kind': 'no_school',
        'text': 'No School',
        'date': '2026-08-25',
    }
    snack = {'text': 'Bring snack', 'date': '2026-08-25'}
    assert sv.item_that_sources_subject(
        'School closed today', [snack, closed]) is closed
    assert sv.item_that_sources_subject(
        'School closed today', [snack]) is None
    assert sv.item_that_sources_subject('Bring snack for 8U', [snack]) is None
    assert sv.claim_item_for_subject(
        'Soccer is canceled today', [snack]) is None
