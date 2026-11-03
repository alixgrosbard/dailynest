"""Defect 4 (2026-06-10 QA spot-check): event rows missing the '+ Calendar' button.

Two June 21 events rendered without the + Calendar affordance while sibling
rows had it. Root cause: _gcal_url raises on a malformed optional field (e.g. a
non-string end_date — AttributeError, which the inner except (ValueError,
IndexError) does not catch), the row renderer's outer try swallows it, cal_url
stays '', and the button silently disappears.

Rule: the gcal URL mostly needs title+date — a bad optional field must degrade
to a minimal title+date link, never drop the affordance. When it genuinely
can't be built, a greppable log line records the drop.
"""
import os
import shutil
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender, _gcal_url


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def test_event_row_with_bad_end_date_still_has_calendar_button():
    """The June 21 sighting shape: optional field garbage, no stored id."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row({
            'title': 'Summer Solstice Festival', 'date': '2026-06-21',
            'child': 'Jack', 'end_date': 123,  # non-string garbage
        })
        assert '+ Calendar' in row, 'a bad optional field must not drop the button'
        assert 'calendar.google.com' in row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_event_row_with_non_string_description_still_has_calendar_button():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row({
            'title': 'Beach Day', 'date': '2026-06-21', 'child': 'Lucie',
            'description': {'unexpected': 'shape'},
        })
        assert '+ Calendar' in row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gcal_url_builder_never_raises_on_garbage_optionals():
    url = _gcal_url(title='Beach Day', start='2026-06-21', end=123,
                    description=['x'], all_day=False)
    assert url.startswith('https://calendar.google.com/calendar/render?')
    assert 'Beach+Day' in url or 'Beach%20Day' in url


def test_gcal_url_garbage_end_yields_well_formed_all_day_dates():
    """Follow-up (2026-06-10): coercing end=123 to the string '123' stopped the
    AttributeError but produced dates=20260621/123 — a MALFORMED all-day range
    Google rejects, while the primary build 'succeeded' so the clean minimal
    retry never fired. A garbage end must be treated as None: single-day
    all-day range start/start+1."""
    url = _gcal_url(title='Summer Solstice Festival', start='2026-06-21',
                    end=123, all_day=True)
    assert 'dates=20260621%2F20260622' in url, url
    assert '123' not in url.split('dates=')[1].split('&')[0]


def test_gcal_url_garbage_end_on_timed_event_falls_back_to_one_hour():
    url = _gcal_url(title='Pool Party', start='2026-06-21 15:00',
                    end='garbage 99:99', all_day=False)
    assert 'dates=20260621T150000%2F20260621T160000' in url, url


def test_gcal_url_valid_string_end_still_used():
    """Guard the fix's scope: a real YYYY-MM-DD end must keep working.

    The stored end is the last day; Google's all-day end is exclusive, so a
    Jun 21-23 book fair links 20260621/20260624 (it used to link .../0623,
    which made Google show only Jun 21-22)."""
    url = _gcal_url(title='Book Fair', start='2026-06-21', end='2026-06-23',
                    all_day=True)
    assert 'dates=20260621%2F20260624' in url, url


def test_gcal_url_end_on_or_before_start_is_one_day():
    url = _gcal_url(title='Picture Day', start='2026-06-21', end='2026-06-21',
                    all_day=True)
    assert 'dates=20260621%2F20260622' in url, url
    url = _gcal_url(title='Picture Day', start='2026-06-21', end='2026-06-20',
                    all_day=True)
    assert 'dates=20260621%2F20260622' in url, url


def test_gcal_url_preserves_iso_offset_instants():
    url = _gcal_url(
        title='Community picnic',
        start='2026-10-04T11:00:00-04:00',
        end='2026-10-04T15:00:00-04:00',
        all_day=False,
    )

    assert parse_qs(urlparse(url).query)['dates'] == [
        '20261004T150000Z/20261004T190000Z'
    ]


def test_gcal_url_preserves_distinct_iso_offsets_across_clock_change():
    url = _gcal_url(
        title='Overnight event',
        start='2026-11-01T01:30:00-04:00',
        end='2026-11-01T01:30:00-05:00',
        all_day=False,
    )

    assert parse_qs(urlparse(url).query)['dates'] == [
        '20261101T053000Z/20261101T063000Z'
    ]


def test_gcal_url_keeps_legacy_single_digit_space_hours():
    url = _gcal_url(
        title='Community picnic',
        start='2026-10-04 9:00',
        end='2026-10-04 13:30',
        all_day=False,
    )

    assert parse_qs(urlparse(url).query)['dates'] == [
        '20261004T090000/20261004T133000'
    ]


def test_gcal_url_malformed_end_keeps_valid_iso_start_and_one_hour_fallback():
    url = _gcal_url(
        title='Community picnic',
        start='2026-10-04T11:00:00-04:00',
        end='2026-10-04Tnot-a-time',
        all_day=False,
    )

    assert parse_qs(urlparse(url).query)['dates'] == [
        '20261004T150000Z/20261004T160000Z'
    ]


def test_event_row_without_id_keeps_inline_calendar_link():
    """No id anywhere + no DB row to look up: the inline cal_url must carry."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row({
            'title': 'Pool Party', 'date': '2026-06-21 15:00', 'child': 'Jack',
        })
        assert '+ Calendar' in row
        assert 'calendar.google.com' in row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
