"""Adult calendar invites never reach the letter; the feature has a switch.

FIX 1 (2026-09-01). `calendar_alert.annotate_emails` used to stamp a
[Calendar facts:] block onto EVERY Google Calendar notice, fleet-wide,
checking only the sender — so a parent's "1:1 with Sarah", LIRR, spin
class and dentist landed in the writer's evidence as kid facts. The 1.0
scanner tier already applied a kid-shape test (calendar_alert
.scanner_should_capture, imported by smart_scanner); the 2.0 writer
stamp did not. Now both read the same predicate by name, and the whole
feature sits behind CALENDAR_ALERTS_AS_SOURCE (kill switch, unset = ON;
0 = byte-identical pre-feature prompt and emails).
"""
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import calendar_alert as ca
import oneshot_digest
import letter_ledger_engine as lle

_ROOT = Path(__file__).resolve().parent.parent

TODAY = '2026-08-31'
CAL_SENDER = 'Google Calendar <calendar-notification@google.com>'
JACK_KIDS = [{'name': 'Jack'}]
ALIX = {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'}


def _em(subject, body='', sender=CAL_SENDER, gid='g1', date=TODAY):
    return {
        'id': gid, 'gmail_id': gid, 'sender': sender, 'subject': subject,
        'body': body, 'date': date, 'snippet': subject,
    }


def _stamped(em, children=None):
    return ca.annotate_emails([em], TODAY, children=children)[0]


ADULT_SUBJECTS = [
    '1:1 with Sarah @ Tue 10am',
    'SH LIRR @ Thu Jul 9, 2026 4pm - 5:50pm (EDT)',
    'spin class @ Mon 5pm',
    'Dentist @ Tue Sep 1, 2026 10am',
    'Standup @ Weekly from 9:30am to 9:45am on Monday',
    'Invitation: Sprint planning',
    'Peloton ride @ Sat 7am',
]

KID_SUBJECTS = [
    'jack class picnic @ Mon Sep 1, 2026 12pm',
    'Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
    'Piano lesson @ Weekly from 4pm to 4:30pm on Wednesday',
    'Invitation: School pickup change',
    'Camp Birchwood drop-off @ Mon Jun 29, 2026 8am',
    'Tutoring @ Every 2 weeks on Thursday',
    "Ellie's dentist appointment @ Tue Sep 8, 2026 3pm",
]


# ---------------------------------------------------------------------------
# (a) kid-shape gate on the writer stamp, fleet-wide, no roster needed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('subject', ADULT_SUBJECTS)
def test_adult_invite_is_not_annotated(subject):
    em = _em(subject, body='organizer notes')
    out = _stamped(em, children=JACK_KIDS)
    assert not out.get('_calendar_facts'), subject
    assert '[Calendar facts:]' not in (out.get('body') or ''), subject
    assert out['body'] == 'organizer notes'
    assert ca.facts_block(em, TODAY, children=JACK_KIDS) == ''


@pytest.mark.parametrize('subject', KID_SUBJECTS)
def test_kid_invite_is_annotated(subject):
    kids = [{'name': 'Jack'}, {'name': 'Ellie'}]
    em = _em(subject)
    out = _stamped(em, children=kids)
    assert out.get('_calendar_facts'), subject
    assert out['body'].startswith('[Calendar facts:]'), subject


def test_registered_kid_name_beats_adult_vocabulary():
    # "1:1" is adult-shaped, but a registered kid's name in the title wins.
    em = _em('Jack 1:1 reading with Ms. Lee @ Tue 10am')
    assert _stamped(em, children=JACK_KIDS).get('_calendar_facts')
    assert not _stamped(em, children=[{'name': 'Lucie'}]).get('_calendar_facts')


def test_registered_school_makes_a_bare_title_kid_shaped():
    kids = [{'name': 'Maya', 'school': 'PS 87'}]
    em = _em('PS 87 potluck @ Thu Sep 10, 2026 6pm')
    assert _stamped(em, children=kids).get('_calendar_facts')
    # Without the roster the same title has no kid hook.
    assert not _stamped(em, children=None).get('_calendar_facts')


def test_registered_activity_makes_a_bare_title_kid_shaped():
    kids = [{'name': 'Sam', 'activities': ['Rockets']}]
    em = _em('Rockets tryouts @ Sat Sep 12, 2026 9am')
    assert _stamped(em, children=kids).get('_calendar_facts')
    assert not _stamped(em, children=[{'name': 'Sam'}]).get('_calendar_facts')


def test_generic_school_words_alone_are_not_a_profile_hit():
    # "Middle School" on the roster must not make "School board meeting"
    # a kid invite via the profile — vocabulary decides, and the roster
    # phrase must actually appear.
    kids = [{'name': 'Sam', 'school': 'Middle School'}]
    assert not ca._profile_hits('Board meeting', kids)
    assert ca._profile_hits('Eisenhower open gym',
                            [{'name': 'Sam', 'school': 'Eisenhower Middle School'}])


def test_mixed_list_stamps_only_the_kid_invites_in_order():
    adult = _em('1:1 with Sarah @ Tue 10am', gid='a')
    kid = _em('Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday', gid='k')
    plain = {'id': 'p', 'sender': 'teacher@school.org', 'subject': 'hi', 'body': 'x'}
    out = ca.annotate_emails([adult, kid, plain], TODAY, children=JACK_KIDS)
    assert [e['id'] for e in out] == ['a', 'k', 'p']
    assert not out[0].get('_calendar_facts') and out[0]['body'] == ''
    assert out[1].get('_calendar_facts') and '2026-09-01' in out[1]['body']
    assert out[2] is plain


def test_writer_prompt_never_carries_an_adult_invite_as_facts():
    # WRITER_RULE itself names the "[Calendar facts:]" block, so look for
    # the stamped Title line, which only annotate_emails can write.
    adult = _em('1:1 with Sarah @ Tue 10am')
    p = oneshot_digest.build_oneshot_prompt(ALIX, JACK_KIDS, [adult], TODAY)
    assert 'Title: 1:1 with Sarah' not in p
    assert '[Calendar facts:]\nData only.' not in p
    kid = _em('jack class picnic @ Mon Sep 1, 2026 12pm')
    p = oneshot_digest.build_oneshot_prompt(ALIX, JACK_KIDS, [kid], TODAY)
    assert 'Title: jack class picnic' in p
    assert '[Calendar facts:]\nData only.' in p


def test_ledger_ops_prompt_never_carries_an_adult_invite_as_facts():
    adult = _em('SH LIRR @ Thu Jul 9, 2026 4pm - 5:50pm (EDT)')
    prompt = lle.build_ops_prompt(JACK_KIDS, [], [adult], TODAY)
    assert '[Calendar facts:]' not in prompt


# ---------------------------------------------------------------------------
# one comparator, by name, shared with the 1.0 scanner tier
# ---------------------------------------------------------------------------

def test_scanner_imports_the_shared_kid_shape_test_by_name():
    src = (_ROOT / 'smart_scanner.py').read_text(errors='ignore')
    assert 'import calendar_alert as _cal_alert' in src
    assert '_cal_alert.scanner_should_capture(' in src
    # No private copy of the vocabulary in the scanner.
    assert '_KID_SHAPED_RE' not in src


@pytest.mark.parametrize('subject', ADULT_SUBJECTS + KID_SUBJECTS)
def test_scanner_and_writer_stamp_agree(subject):
    kids = [{'name': 'Jack'}, {'name': 'Ellie'}]
    em = _em(subject)
    assert ca.scanner_should_capture(em, kids) == \
        ca.is_kid_shaped_calendar_notice(em, kids)


# ---------------------------------------------------------------------------
# (b) CALENDAR_ALERTS_AS_SOURCE kill switch: 0 = pre-feature bytes
# ---------------------------------------------------------------------------

def test_flag_is_registered_with_a_sunset():
    src = (_ROOT / 'web_server.py').read_text(errors='ignore')
    m = re.search(r'_KNOWN_FLAGS = \((.*?)\n\)\n', src, re.S)
    assert m
    assert "('CALENDAR_ALERTS_AS_SOURCE', 'killsw', None)" in m.group(1)
    idx = m.group(1).index("'CALENDAR_ALERTS_AS_SOURCE'")
    assert 'SUNSET' in m.group(1)[max(0, idx - 800):idx]


def test_unset_means_on(monkeypatch):
    monkeypatch.delenv('CALENDAR_ALERTS_AS_SOURCE', raising=False)
    assert ca.calendar_alerts_as_source_enabled()
    for v in ('0', 'false', 'no', 'off', ' OFF '):
        monkeypatch.setenv('CALENDAR_ALERTS_AS_SOURCE', v)
        assert not ca.calendar_alerts_as_source_enabled(), v


def test_off_leaves_every_email_untouched(monkeypatch):
    monkeypatch.setenv('CALENDAR_ALERTS_AS_SOURCE', '0')
    kid = _em('Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
              body='raw body')
    out = ca.annotate_emails([kid], TODAY, children=[{'name': 'Ellie'}])
    assert out == [kid]
    assert out[0]['body'] == 'raw body'
    assert ca.facts_block(kid, TODAY) == ''
    assert ca.extract_kid_events(kid, [{'name': 'Ellie'}], today=TODAY) == []
    assert not ca.scanner_should_capture(kid, [{'name': 'Ellie'}])
    assert ca.writer_rule() == ''
    assert ca.ledger_ops_rule() == ''


def test_off_prompt_is_byte_identical_to_the_pre_feature_prompt(monkeypatch):
    plain = {'id': 'p', 'sender': 'teacher@school.org', 'subject': 'Picnic',
             'body': 'Class picnic Tuesday at noon.', 'date': TODAY}
    monkeypatch.delenv('CALENDAR_ALERTS_AS_SOURCE', raising=False)
    on = oneshot_digest.build_oneshot_prompt(ALIX, JACK_KIDS, [plain], TODAY)
    monkeypatch.setenv('CALENDAR_ALERTS_AS_SOURCE', '0')
    off = oneshot_digest.build_oneshot_prompt(ALIX, JACK_KIDS, [plain], TODAY)
    assert ca.WRITER_RULE in on
    assert ca.WRITER_RULE not in off
    # The ONLY difference is the calendar sentence appended to rule 2.
    assert on.replace(' ' + ca.WRITER_RULE, '') == off
    # And rule 2 closes exactly as it did before the feature: no trailing space.
    assert '(a Tuesday class is never a Monday).\n' in off
    assert '(a Tuesday class is never a Monday). \n' not in off


def test_off_ledger_prompt_has_no_calendar_rule(monkeypatch):
    monkeypatch.setenv('CALENDAR_ALERTS_AS_SOURCE', '0')
    kid = _em('Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday')
    prompt = lle.build_ops_prompt([{'name': 'Ellie'}], [], [kid], TODAY)
    assert ca.LEDGER_OPS_RULE.strip() not in prompt
    assert '[Calendar facts:]' not in prompt
    assert '2026-09-01' not in prompt


def test_off_ledger_injects_nothing(monkeypatch):
    monkeypatch.setenv('CALENDAR_ALERTS_AS_SOURCE', '0')
    state = lle.blank_state('alixgrosbard@gmail.com')
    kid = _em('Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
              gid='cal-soccer')
    state, added = lle.inject_calendar_alert_rows(
        state, [kid], [{'name': 'Ellie'}], TODAY)
    assert added == []
    assert lle.open_entries(state) == []
