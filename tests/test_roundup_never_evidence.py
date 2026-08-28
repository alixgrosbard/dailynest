"""A machine-written round-up is never primary evidence.

The 2026-08-26 ship only undated a round-up that did NOT name the row.
Alix 2026-08-27: Google Labs CC named a Theme Day that was not happening
and that named claim kept its date. This flag closes that carve-out:
if the only source is a round-up, the row loses its date and its kid
pill. The row stays. A parent forwarding one to save@ is still trusted.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import pytest

import oneshot_digest
import roundup_source as rs
from test_roundup_source import (
    ROUNDUP_BODY, ROUNDUP_EMAIL, SELF, _findings, _named_row, _shipped_row,
)


# Shape of the 2026-08-27 CC brief: same machine signals as the 08/25
# body, plus a confident named Theme Day claim (the live miss) and
# other families' children the assistant had no business naming.
THEME_DAY_BODY = (
    ROUNDUP_BODY
    + "\n    * **Ramapo:** Lucie has Theme Day today "
    "[View email](https://gmail.app.goo.gl/?link=https%3A//mail.google.com/"
    "mail/)\n"
    "    * **Keza:** soccer pickup at 3\n"
    "    * **Zoe:** dentist Thursday\n"
    "    * **Oscar:** picture day forms\n"
)

THEME_DAY_EMAIL = dict(
    ROUNDUP_EMAIL,
    gmail_id='3e0ec72a973a',
    subject='\U0001f48c Your Day Ahead 08/27/2026',
    date='2026-08-27',
    body=THEME_DAY_BODY,
)


def _theme_row():
    return {
        'title': 'Ramapo Country Day Camp: Theme Day',
        'date': '2026-08-27',
        'child': 'Lucie',
        'gmail_id': '3e0ec72a973a',
        'source_subject': 'Your Day Ahead 08/27/2026',
    }


@pytest.fixture
def both_on(monkeypatch):
    monkeypatch.setenv('ROUNDUP_NOT_A_SOURCE', '1')
    monkeypatch.setenv('ROUNDUP_NEVER_EVIDENCE', '1')


@pytest.fixture
def parent_only(monkeypatch):
    monkeypatch.setenv('ROUNDUP_NOT_A_SOURCE', '1')
    monkeypatch.delenv('ROUNDUP_NEVER_EVIDENCE', raising=False)


def test_it_is_still_recognised_as_a_roundup():
    assert rs.is_roundup(THEME_DAY_EMAIL, SELF) is True


def test_the_theme_day_claim_is_named_in_the_body():
    assert rs.source_names_row(
        THEME_DAY_BODY, 'Ramapo Country Day Camp: Theme Day') is True


def test_parent_flag_alone_lets_a_named_theme_day_keep_its_date(parent_only):
    """The live miss: ROUNDUP_NOT_A_SOURCE keeps named claims."""
    out = _findings({'events': [_theme_row()], 'action_items': []},
                    emails=(THEME_DAY_EMAIL,))
    assert out == []


def test_named_theme_day_is_not_a_dated_row(both_on):
    parsed = {'events': [_theme_row()], 'action_items': []}
    out = _findings(parsed, emails=(THEME_DAY_EMAIL,))
    assert len(out) == 1
    assert out[0]['action'] == 'undate'
    assert out[0]['blank_child'] is True
    assert out[0]['source_named_row'] is True
    oneshot_digest.apply_check_actions(parsed, out)
    row = parsed['events'][0]
    assert len(parsed['events']) == 1
    assert not row.get('date')
    assert row.get('child') in ('', None)
    assert row.get('title') == 'Ramapo Country Day Camp: Theme Day'


def test_unnamed_ramapo_still_undates_and_now_blanks_the_kid(both_on):
    parsed = {'events': [_shipped_row()], 'action_items': []}
    out = _findings(parsed)
    assert len(out) == 1
    oneshot_digest.apply_check_actions(parsed, out)
    assert not parsed['events'][0].get('date')
    assert parsed['events'][0].get('child') in ('', None)


def test_a_school_newsletter_is_untouched(both_on):
    news = {
        'gmail_id': 'n-1',
        'sender': 'news@ecfs.org',
        'subject': 'Fieldston Weekly — August 27',
        'body': (
            '**Monday:** assembly\n**Tuesday:** trip\n'
            '**Wednesday:** picture day\n**Thursday:** early close\n'
            '**Friday:** field day\n**Saturday:** open house\n'
            'Theme Day for Pre-K is Friday in the yard.\n'
        ),
    }
    assert rs.is_roundup(news, SELF) is False
    row = {'title': 'Theme Day', 'date': '2026-08-28', 'child': 'Lucie',
           'gmail_id': 'n-1'}
    assert _findings({'events': [row]}, emails=(news,)) == []
    assert row['date'] == '2026-08-28'
    assert row['child'] == 'Lucie'


def test_a_forwarded_roundup_is_still_the_channel_she_chose(both_on):
    forwarded = dict(
        THEME_DAY_EMAIL,
        gmail_id='fwd-theme',
        subject='Fwd: Your Day Ahead 08/27/2026',
    )
    assert rs.is_roundup(forwarded, SELF) is False
    row = _theme_row()
    row['gmail_id'] = 'fwd-theme'
    assert _findings({'events': [row]}, emails=(forwarded,)) == []
    assert row['date'] == '2026-08-27'


def test_never_evidence_alone_does_nothing(monkeypatch):
    """Chained: the new flag without the parent is a no-op."""
    monkeypatch.delenv('ROUNDUP_NOT_A_SOURCE', raising=False)
    monkeypatch.setenv('ROUNDUP_NEVER_EVIDENCE', '1')
    out = _findings({'events': [_theme_row()], 'action_items': []},
                    emails=(THEME_DAY_EMAIL,))
    assert out == []


def test_corroboration_still_saves_a_real_date(both_on):
    original = {
        'gmail_id': 'ramapo-theme-01',
        'sender': 'info@ramapocountydaycamp.com',
        'subject': 'Theme Day is today',
        'body': 'Lucie has Theme Day at Ramapo Country Day Camp on '
                'Thursday, August 27.',
    }
    parsed = {'events': [_theme_row()], 'action_items': []}
    out = _findings(parsed, emails=(THEME_DAY_EMAIL, original))
    assert out == []
    assert parsed['events'][0]['date'] == '2026-08-27'
    assert parsed['events'][0]['child'] == 'Lucie'


def test_named_kept_still_counted_when_never_evidence_is_off(
        parent_only, capsys):
    """Parent ON, never OFF: named gymnastics is counted, not stripped."""
    parsed = {'events': [_shipped_row(), _named_row()]}
    out = _findings(parsed)
    assert len(out) == 1
    assert out[0]['title'] == 'Ramapo Country Day Camp: last day'
    assert parsed['events'][1]['date'] == '2026-09-04'


def test_flag_is_registered_and_chained():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py'), encoding='utf-8').read()
    assert ("('ROUNDUP_NEVER_EVIDENCE', 'bool', "
            "'ROUNDUP_NOT_A_SOURCE')") in src
