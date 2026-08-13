"""CONTEXT_BULLETS_ENABLED — the why line we already show, as facts.

Gold: Ethical Culture Welcome Picnic. The email never says Lucie. It
says Pre-K and Kindergarten families, Tuesday September 8 5-6:30pm,
Sheep Meadow. A calendar a parent trusts shows those as bullets, plus
Possibly for: Lucie when the pill is blank.

OFF = the existing paragraph. Camp walls stay on CAMP_LOGISTICS_BULLETS.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from context_bullets import extract_context_bullets, enabled
from digest_sender import DigestSender


FLAG = 'CONTEXT_BULLETS_ENABLED'

PICNIC_KIDS = [
    {'name': 'Lucie', 'current_grade': 'Pre-K', 'grade': -1},
    {'name': 'Jack', 'current_grade': '1st', 'grade': 1},
]

PICNIC_DESC = (
    'Dear Pre-K and Kindergarten Families, '
    'Tuesday September 8 5-6:30pm Sheep Meadow.'
)

PICNIC_ITEM = {
    'title': 'Welcome Picnic',
    'description': PICNIC_DESC,
    'child': 'Unknown',
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv('CAMP_LOGISTICS_BULLETS', raising=False)
    yield


def test_flag_default_off():
    assert enabled() is False


def test_picnic_extracts_when_where_who_and_possibly_for():
    bullets = extract_context_bullets(PICNIC_ITEM, children=PICNIC_KIDS)
    assert 'Tuesday September 8 5-6:30pm' in bullets
    assert 'Sheep Meadow' in bullets
    assert any('Pre-K and Kindergarten' in b for b in bullets)
    assert 'Possibly for: Lucie' in bullets
    assert not any('Jack' in b for b in bullets)


def test_possibly_for_skipped_when_pill_already_names_the_kid():
    item = dict(PICNIC_ITEM, child='Lucie')
    bullets = extract_context_bullets(item, children=PICNIC_KIDS)
    assert 'Possibly for: Lucie' not in bullets
    assert 'Sheep Meadow' in bullets


def test_two_kids_in_band_gets_no_possibly_for():
    kids = [
        {'name': 'Lucie', 'current_grade': 'Pre-K', 'grade': -1},
        {'name': 'Jack', 'current_grade': 'Kindergarten', 'grade': 0},
    ]
    bullets = extract_context_bullets(PICNIC_ITEM, children=kids)
    assert not any(b.startswith('Possibly for:') for b in bullets)
    assert 'Sheep Meadow' in bullets


def test_flag_off_picnic_stays_paragraph(monkeypatch):
    html = DigestSender._v2_why_subtitle(PICNIC_ITEM, children=PICNIC_KIDS)
    assert '<ul' not in html
    assert '<li' not in html
    assert 'Dear Pre-K and Kindergarten Families' in html


def test_flag_on_picnic_renders_bullets(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    html = DigestSender._v2_why_subtitle(PICNIC_ITEM, children=PICNIC_KIDS)
    assert '<ul' in html
    assert html.count('<li') >= 3
    assert 'Tuesday September 8 5-6:30pm' in html
    assert 'Sheep Meadow' in html
    assert 'Possibly for: Lucie' in html
    # The salutation chrome does not dump as a run-on sentence.
    assert 'Dear Pre-K and Kindergarten Families, Tuesday' not in html


def test_one_fact_stays_paragraph(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    item = {'title': 'Picture day', 'description': 'Wear navy.',
            'child': 'Unknown'}
    html = DigestSender._v2_why_subtitle(item)
    assert '<ul' not in html
    assert 'Wear navy' in html


def test_camp_wall_unchanged_when_only_camp_flag_on(monkeypatch):
    """CONTEXT off, CAMP on: school picnic stays a paragraph; camp still
    bullets. The two flags do not steal each other's rows."""
    monkeypatch.setenv('CAMP_LOGISTICS_BULLETS', '1')
    picnic = DigestSender._v2_why_subtitle(PICNIC_ITEM, children=PICNIC_KIDS)
    assert '<ul' not in picnic
    camp = {
        '_why': (
            'Send child to camp on first day with 1 large labeled Ziploc bag. '
            'Bus 13: pick-up 8:00 AM at 79th St. & Columbus. '
            'Set up the portal app.'
        ),
        'source_sender': 'office@maplewoodcamp.com',
        'title': 'Maplewood Country Day Camp',
    }
    camp_html = DigestSender._v2_why_subtitle(camp)
    assert '<ul' in camp_html
    assert camp_html.count('<li') == 3
