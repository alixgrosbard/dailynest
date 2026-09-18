"""A published-school-calendar row must not carry a "See email" that
searches Gmail for the words "published school calendar".

Rows seeded from a school calendar (school_calendar.py) carry
`source_subject='published school calendar'`, `source='school_calendar'`
and no gmail id, and `digest_sender._v2_source_url` turned that literal
into `mail.google.com/...#search/subject:(published school calendar)`.
Confirmed in Rachel Senio's delivered letter, night of 2026-09-01.
Such a row renders its description line and no See email link; a row
that carries a calendar URL must not disguise that URL as an email.
"""
import os
import shutil
import sys
import tempfile
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from digest_sender import DigestSender


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + '/schoolcal_link.db')
    uid = db.create_user('schoolcal@example.com', 'g-schoolcal', 'Cal User')
    s = DigestSender(gmail_client=MagicMock(), base_url='http://localhost:5000',
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


def _calendar_row(**kw):
    row = {
        'title': 'No School: Labor Day',
        'date': '2026-09-07',
        'time': '',
        'child': 'Family',
        'location': 'Munsey Park',
        'description': 'Published school calendar',
        'source_subject': 'published school calendar',
        'source_email_num': None,
        'gmail_id': '',
        'source': 'school_calendar',
        '_school_calendar': True,
        '_school_calendar_kind': 'closure',
    }
    row.update(kw)
    return row


def test_the_literal_subject_is_not_an_email():
    from digest_sender import _is_school_calendar_source
    assert _is_school_calendar_source('published school calendar')
    assert _is_school_calendar_source('Published School Calendar')
    assert _is_school_calendar_source('', {'_school_calendar': True})
    assert _is_school_calendar_source('', {'source': 'school_calendar'})
    assert _is_school_calendar_source('', {'source_kind': 'school_calendar'})
    assert not _is_school_calendar_source('Bell schedule', {})
    assert not _is_school_calendar_source('', None)


def test_source_url_never_searches_gmail_for_the_literal(sender):
    row = _calendar_row()
    assert sender._v2_source_url('', row['source_subject'], item=row) == ''
    # The literal alone, with no row in hand, is enough.
    assert sender._v2_source_url('', 'published school calendar') == ''
    # A marker without the literal subject is enough too.
    assert sender._v2_source_url('', '', item={'source': 'school_calendar'}) == ''


def test_source_url_does_not_disguise_calendar_as_email(sender):
    row = _calendar_row(source_url='https://school.example.org/calendar')
    assert sender._v2_source_url('', row['source_subject'], item=row) == ''
    assert sender._v2_source_link_label(row) == 'See source'
    # A non-http value is not a link.
    row = _calendar_row(source_url='javascript:alert(1)')
    assert sender._v2_source_url('', row['source_subject'], item=row) == ''


def test_an_ordinary_row_does_not_mislabel_subject_search_as_exact_email(sender):
    url = sender._v2_source_url('', 'Field trip permission slip',
                                item={'title': 'Field trip'})
    assert url == ''
    assert sender._v2_source_link_label({'title': 'Field trip'}) == 'See email'


@pytest.mark.parametrize('variant', ['prod', 'new'])
def test_a_calendar_row_renders_no_see_email(sender, variant):
    sender._render_variant = variant
    html = sender._v2_render_event_row(_calendar_row())
    assert 'mail.google.com' not in html
    assert 'See email</a>' not in html
    if variant == 'new':
        assert 'See source</span>' in html
    assert 'published%20school%20calendar' not in html
    assert 'Labor Day' in html


@pytest.mark.parametrize('variant', ['prod', 'new'])
def test_a_calendar_row_with_a_url_never_mislabels_calendar_as_email(sender, variant):
    sender._render_variant = variant
    html = sender._v2_render_event_row(
        _calendar_row(source_url='https://school.example.org/calendar'))
    assert 'mail.google.com' not in html
    assert 'See email</a>' not in html
    if variant == 'new':
        assert 'See source</span>' in html
    assert 'See calendar' not in html
    assert 'school.example.org' not in html
