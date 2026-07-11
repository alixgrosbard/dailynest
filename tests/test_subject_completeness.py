"""FIX 3 — the mechanical subject lead never ends mid-phrase.

A real digest shipped "Louie: Dress camper in pajamas (and optionally...." — an
ellipsis inside an unclosed parenthetical. Under CONTENT_QUALITY_FIXES the
mechanical subject path (_v2_subject_lead) applies the preheader completeness
rules: no ellipsis, no unclosed '(', drop the parenthetical when it can't fit.
Flag OFF is byte-identical to the prior truncate_at_word behavior. The voice
subject path is unaffected (it's no-ellipsis by contract).
"""
import datetime as _dt

import pytest

from digest_sender import DigestSender


FOUNDER = 'alixgrosbard@gmail.com'
TODAY = _dt.datetime(2026, 6, 13, 8, 0)
TODAY_STR = '2026-06-13'


@pytest.fixture(autouse=True)
def _mechanical_only(monkeypatch):
    # Exercise the mechanical lead, not the assistant-voice path.
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
    monkeypatch.setenv('SUBJECT_LEAD_ENABLED', 'on')


def _sender(email=FOUNDER, now=TODAY):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    return s


# A single long-parenthetical event today, so the mechanical lead must clip it.
# Not a gear/packing instruction (those are vetoed from the subject lead), so it
# survives to the truncation step where the completeness fix applies.
LONG_PAREN_EVENT = {
    'events': [{
        'title': ('Pajama Day celebration (and optionally a stuffed animal '
                  'for the afternoon sleepover party in the gym)'),
        'date': TODAY_STR,
        'child': 'Louie',
        'source_sender': 'Summer at ECFS <summercamp@ecfs.org>',
    }],
    'action_items': [],
}


def _subj(sender, parsed):
    sender._generate_html_v2(parsed, 1)
    return sender._generate_subject_v2(parsed)


def test_flag_on_no_ellipsis_no_unclosed_paren(monkeypatch):
    monkeypatch.setenv('CONTENT_QUALITY_FIXES', '1')
    s = _sender()
    subj = _subj(s, LONG_PAREN_EVENT)
    assert '…' not in subj and '...' not in subj, subj
    # Parentheses balanced (the truncated aside is dropped entirely).
    assert subj.count('(') == subj.count(')'), subj
    # The clean lead survives; the amputated parenthetical is gone.
    assert 'Pajama Day celebration' in subj
    assert 'optionally' not in subj


def test_flag_off_byte_identical_legacy(monkeypatch):
    monkeypatch.delenv('CONTENT_QUALITY_FIXES', raising=False)
    s = _sender()
    subj = _subj(s, LONG_PAREN_EVENT)
    # Legacy truncate_at_word appends the ellipsis (the pre-fix behavior).
    assert '…' in subj, subj


def test_short_subject_untouched_by_flag(monkeypatch):
    monkeypatch.setenv('CONTENT_QUALITY_FIXES', '1')
    parsed = {
        'events': [{
            'title': 'Picture day',
            'date': TODAY_STR,
            'child': 'Louie',
            'source_sender': 'School <office@school.org>',
        }],
        'action_items': [],
    }
    s = _sender()
    subj = _subj(s, parsed)
    assert 'Picture day' in subj
    assert '…' not in subj and '...' not in subj
