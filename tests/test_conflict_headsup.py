"""Conflict heads-up: display-only, founder-only, OFF = byte-identical."""
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import conflict_heads_up as ch
import oneshot_digest
from tests.test_oneshot_digest import CHILDREN, EMAILS


SEPT8 = [
    {'title': "Jack's baseball", 'date': '2026-09-08', 'time': '3:30',
     'child': 'Jack'},
    {'title': "Lucie's gymnastics", 'date': '2026-09-08', 'time': '3:30-4:30',
     'child': 'Lucie'},
]


def test_sept8_wednesday_330_is_one_conflict():
    hits = ch.find_time_overlaps(SEPT8)
    assert len(hits) == 1
    a, b = hits[0]
    titles = {a['title'], b['title']}
    assert "Jack's baseball" in titles
    assert "Lucie's gymnastics" in titles


def test_back_to_back_is_not_a_conflict():
    events = [
        {'title': 'Piano', 'date': '2026-09-08', 'time': '3:00-3:30'},
        {'title': 'Soccer', 'date': '2026-09-08', 'time': '3:30-4:30'},
    ]
    assert ch.find_time_overlaps(events) == []


def test_two_source_twin_is_not_a_conflict():
    events = [
        {'title': 'Picture day Friday', 'date': '2026-09-08', 'time': '3:30'},
        {'title': 'Picture Day', 'date': '2026-09-08', 'time': '3:30 PM'},
    ]
    assert ch.find_time_overlaps(events) == []


def test_unknown_time_is_not_a_conflict():
    events = [
        {'title': 'Baseball', 'date': '2026-09-08', 'time': '3:30'},
        {'title': 'Gymnastics', 'date': '2026-09-08', 'time': ''},
    ]
    assert ch.find_time_overlaps(events) == []


def test_env_may_only_narrow(monkeypatch):
    monkeypatch.setenv('CONFLICT_HEADSUP_ENABLED', '1')
    assert ch.enabled_for('alixgrosbard@gmail.com') is True
    assert ch.enabled_for('jpkafenbaum@gmail.com') is False
    monkeypatch.setenv('CONFLICT_HEADSUP_ACCOUNTS', 'jpkafenbaum@gmail.com')
    assert ch.enabled_for('alixgrosbard@gmail.com') is False
    monkeypatch.setenv('CONFLICT_HEADSUP_ACCOUNTS', 'alixgrosbard@gmail.com')
    assert ch.enabled_for('alixgrosbard@gmail.com') is True


def test_flag_off_prompt_byte_identical(monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    profile = {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'}
    a = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15', extra_rules='')
    b = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    assert a == b
    assert '"conflicts"' not in a
    assert 'overlapping times' not in a


def test_flag_on_adds_conflicts_schema(monkeypatch):
    monkeypatch.setenv('CONFLICT_HEADSUP_ENABLED', '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'},
        CHILDREN, EMAILS, '2026-08-15')
    assert '"conflicts"' in prompt
    assert 'overlapping times' in prompt


def test_normalize_drops_empty_summaries():
    out = ch.normalize_conflicts([
        {'summary': '', 'date': '2026-09-08'},
        {'summary': 'Jack baseball overlaps Lucie gymnastics',
         'date': '2026-09-08', 'time_window': '3:30', 'children': ['Jack', 'Lucie']},
        'not a dict',
    ])
    assert len(out) == 1
    assert out[0]['children'] == ['Jack', 'Lucie']


def test_callout_renders_pullquote_when_flag_on(monkeypatch):
    monkeypatch.setenv('CONFLICT_HEADSUP_ENABLED', '1')
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=MagicMock(), user_id='u1')
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    html = s._v2_conflict_callout({
        'conflicts': [{
            'summary': "Wednesday Sept 8 — Jack's baseball (3:30) overlaps "
                       "Lucie's gymnastics (3:30–4:30).",
        }],
    })
    assert 'Heads up' in html
    assert 'Jack' in html
    assert 'border-left:3px solid' in html
    assert html.count('<a ') == 0  # no buttons on the callout


def test_callout_empty_when_flag_off(monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=MagicMock(), user_id='u1')
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    html = s._v2_conflict_callout({
        'conflicts': [{'summary': 'should not render'}],
    })
    assert html == ''
