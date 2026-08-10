"""FAR-FUTURE YEAR GUARD: an undated recurring reference must not be
resolved forward into a confident far-future date.

Every fixture below is a REAL row measured in production on 2026-08-10,
not an invented example:
  - 'Camp Closed (no camp)' 2027-07-05, found in NINE separate accounts,
    from a July 4th closure written without a year in a camp guide.
  - 'Fishing (TBD - July/Aug)' 2027-07-01, whose own title admits the date
    is unknown while the row asserts July 1.
  - the LEGITIMATE far-future rows that must survive untouched, each of
    which names its year in the source: 'Journey to Poland in July 2027',
    '2027 DATES APEX 60 ANNOUNCED', 'Summer 2027 Early Bird'.

The guard's whole precision claim is that the second group says its year
out loud and the first group does not, so both halves are tested here.
"""
import datetime as _dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import date_provenance as dp


TODAY = _dt.date(2026, 8, 10)


def _run(events, emails, enabled=True, monkeypatch=None):
    parsed = {'events': events}
    if enabled:
        os.environ['FAR_FUTURE_YEAR_GUARD'] = '1'
    else:
        os.environ.pop('FAR_FUTURE_YEAR_GUARD', None)
    try:
        n = dp.demote_far_future_unyeared_dates(parsed, emails, today=TODAY)
    finally:
        os.environ.pop('FAR_FUTURE_YEAR_GUARD', None)
    return n, parsed['events']


# ---------------------------------------------------------------------------
# The flag
# ---------------------------------------------------------------------------

def test_flag_default_off():
    os.environ.pop('FAR_FUTURE_YEAR_GUARD', None)
    assert dp._far_future_year_guard_enabled() is False


def test_off_is_a_no_op():
    ev = {'title': 'Camp Closed (no camp)', 'date': '2027-07-05',
          'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 'Parent Guide',
           'body': 'Camp Closed July 5. See you at camp!'}]
    n, out = _run([ev], em, enabled=False)
    assert n == 0
    assert out[0]['date'] == '2027-07-05'        # untouched
    assert '_far_future_demoted' not in out[0]


# ---------------------------------------------------------------------------
# The defect: real production rows
# ---------------------------------------------------------------------------

def test_camp_closed_next_july_is_demoted():
    # The nine-account case. Source says "July 5" with no year.
    ev = {'title': 'Camp Closed (no camp)', 'date': '2027-07-05',
          'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': '2026 Ramapo Parent Guide',
           'body': 'Camp Closed July 5. Theme Day Thursdays all summer.'}]
    n, out = _run([ev], em)
    assert n == 1
    assert out[0]['date'] == ''                  # undated, not deleted
    assert out[0]['_far_future_demoted'] == 'year_absent'
    assert out[0]['title'] == 'Camp Closed (no camp)'   # item survives


def test_tbd_in_title_is_demoted_even_with_a_source():
    # 'Fishing (TBD - July/Aug)' dated 2027-07-01: the row contradicts itself.
    ev = {'title': 'Fishing (TBD - July/Aug)', 'date': '2027-07-01',
          'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 'June Cubmaster Bulletin',
           'body': 'Summer events: Fishing TBD, Firefly Walk TBD.'}]
    n, out = _run([ev], em)
    assert n == 1
    assert out[0]['date'] == ''
    assert out[0]['_far_future_demoted'] == 'tbd'


def test_tbd_fires_even_when_source_email_is_missing():
    # Self-contradiction is decidable from the item alone.
    ev = {'title': 'Community Fridge Service (TBD - Summer)',
          'date': '2027-07-01', 'gmail_id': 'gone'}
    n, out = _run([ev], [])
    assert n == 1
    assert out[0]['_far_future_demoted'] == 'tbd'


def test_start_time_field_is_also_cleared():
    ev = {'title': 'Camp Closed', 'start_time': '2027-07-05', 'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 'Guide', 'body': 'Camp Closed July 5.'}]
    n, out = _run([ev], em)
    assert n == 1
    assert out[0]['start_time'] == ''


# ---------------------------------------------------------------------------
# The precision half: legitimate far-future rows must SURVIVE
# ---------------------------------------------------------------------------

def test_year_named_in_subject_survives():
    # Real row: 'Masa l'Polin VII - Journey to Poland in July 2027'
    ev = {'title': "Masa l'Polin VII - Welcome Dinner in Krakow",
          'date': '2027-07-25', 'gmail_id': 'm1'}
    em = [{'id': 'm1',
           'subject': "Masa l'Polin VII - Journey to Poland in July 2027",
           'body': 'Trip begins with a welcome dinner in Krakow.'}]
    n, out = _run([ev], em)
    assert n == 0
    assert out[0]['date'] == '2027-07-25'


def test_year_named_in_body_survives():
    ev = {'title': 'Apex 60 Summer Finale Showcase', 'date': '2027-07-21',
          'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 'APPLY TODAY',
           'body': 'The 2027 dates have been announced.'}]
    n, out = _run([ev], em)
    assert n == 0


def test_near_future_is_never_touched():
    # Inside the horizon: not this guard's business, even with no year named.
    ev = {'title': 'Blue Day', 'date': '2026-08-13', 'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 'Week 7', 'body': 'Blue Day is Monday.'}]
    n, out = _run([ev], em)
    assert n == 0
    assert out[0]['date'] == '2026-08-13'


def test_unprovable_row_without_tbd_is_left_alone():
    # No source email and no self-contradiction -> err toward NOT stripping,
    # matching this module's standing bias.
    ev = {'title': 'Some far thing', 'date': '2027-07-05', 'gmail_id': 'gone'}
    n, out = _run([ev], [])
    assert n == 0
    assert out[0]['date'] == '2027-07-05'


def test_undated_row_is_ignored():
    ev = {'title': 'No date here', 'date': '', 'gmail_id': 'm1'}
    n, out = _run([ev], [{'id': 'm1', 'subject': 's', 'body': 'b'}])
    assert n == 0


def test_boundary_just_inside_horizon_survives():
    ev = {'title': 'Edge', 'date': (TODAY + _dt.timedelta(days=180)).isoformat(),
          'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 's', 'body': 'no year here'}]
    n, _ = _run([ev], em)
    assert n == 0


def test_boundary_just_past_horizon_is_demoted():
    ev = {'title': 'Edge', 'date': (TODAY + _dt.timedelta(days=181)).isoformat(),
          'gmail_id': 'm1'}
    em = [{'id': 'm1', 'subject': 's', 'body': 'no year here'}]
    n, _ = _run([ev], em)
    assert n == 1


def test_never_raises_on_malformed_input():
    os.environ['FAR_FUTURE_YEAR_GUARD'] = '1'
    try:
        assert dp.demote_far_future_unyeared_dates(None, None) == 0
        assert dp.demote_far_future_unyeared_dates(
            {'events': ['not-a-dict', None]}, []) == 0
    finally:
        os.environ.pop('FAR_FUTURE_YEAR_GUARD', None)
