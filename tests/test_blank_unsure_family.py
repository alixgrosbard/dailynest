"""Unsure kid tags stay blank — never Family, never a guessed sibling.

Founder: name a kid only when the email/title names them, or a stated
grade/age fits exactly one registered kid. Otherwise Unknown. Family
only for an explicit whole-household claim. A school or camp already
in the title is enough "who".
"""

import os
import shutil
import sys
import tempfile
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import attribution_rules as ar
import oneshot_digest
from database import Database
from digest_sender import DigestSender

KIDS = [
    {'name': 'Jack', 'school': 'Ethical Culture Fieldston School', 'grade': 1},
    {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School', 'grade': -1},
]


def test_picture_day_family_becomes_unknown():
    parsed = {'events': [{
        'title': 'ECFS Picture Day', 'date': '2026-09-18', 'child': 'Family',
    }]}
    assert ar.blank_unsure_family(parsed, KIDS) == 1
    assert parsed['events'][0]['child'] == 'Unknown'


def test_families_are_reminded_is_not_whole_household():
    parsed = {'events': [{
        'title': 'ECFS Picture Day',
        'description': 'Families are reminded to wear navy.',
        'child': 'Family',
    }]}
    assert ar.blank_unsure_family(parsed, KIDS) == 1
    assert parsed['events'][0]['child'] == 'Unknown'


def test_family_picnic_stays_family():
    parsed = {'events': [{
        'title': 'ECFS Family picnic', 'date': '2026-09-08', 'child': 'Family',
    }]}
    assert ar.blank_unsure_family(parsed, KIDS) == 0
    assert parsed['events'][0]['child'] == 'Family'


def test_both_kids_named_stays_family():
    parsed = {'events': [{
        'title': 'Jack and Lucie skating', 'child': 'Family',
    }]}
    assert ar.blank_unsure_family(parsed, KIDS) == 0
    assert parsed['events'][0]['child'] == 'Family'


def test_unique_grade_family_becomes_lucie_not_blank():
    parsed = {'events': [{
        'title': 'ECFS: Pre-K Orientation', 'date': '2026-09-09',
        'child': 'Family',
    }]}
    out = oneshot_digest.apply_unsure_family_blank(parsed, KIDS)
    assert out['events'][0]['child'] == 'Lucie'


def test_guessed_sibling_on_schoolwide_row_is_blanked():
    parsed = {'events': [{
        'title': 'ECFS Picture Day', 'date': '2026-09-18', 'child': 'Jack',
    }]}
    out = oneshot_digest.apply_unsure_family_blank(parsed, KIDS)
    kid = (out['events'][0].get('child') or '').strip()
    assert kid.lower() in ('', 'unknown')


def test_named_kid_in_title_stays():
    parsed = {'events': [{
        'title': "Jack's baseball game", 'date': '2026-09-02', 'child': 'Jack',
    }]}
    out = oneshot_digest.apply_unsure_family_blank(parsed, KIDS)
    assert out['events'][0]['child'] == 'Jack'


def test_writer_prompt_says_unknown_not_family():
    text = oneshot_digest.build_oneshot_prompt(
        {'email': 'alixgrosbard@gmail.com'},
        KIDS,
        [{'gmail_id': 'g1', 'sender': 'school@ecfs.org',
          'subject': 'Welcome', 'date': 'Mon, 24 Aug 2026 12:00:00 -0400',
          'body': 'Picnic is September 8.'}],
        '2026-08-25')
    assert 'Unknown — never' in text or 'never Family' in text
    assert 'school, camp, or organization' in text
    assert 'blank beats the wrong name' in text


def test_explicit_family_helper():
    assert ar.is_explicit_family_audience('Family picnic', '', KIDS)
    assert ar.is_explicit_family_audience('both kids skate night', '', KIDS)
    assert ar.is_explicit_family_audience(
        'Welcome picnic', 'Families are invited to Sheep Meadow', KIDS)
    assert not ar.is_explicit_family_audience('ECFS Picture Day', '', KIDS)
    assert not ar.is_explicit_family_audience('Dear Families', '', KIDS)
    assert not ar.is_explicit_family_audience(
        'Families are reminded to wear uniforms', '', KIDS)
    assert not ar.is_explicit_family_audience(
        'Picture Day', 'Families are reminded to wear navy', KIDS)
    assert not ar.is_explicit_family_audience(
        'Uniforms', 'Families are asked to wear uniforms', KIDS)


def test_kid_named_in_the_detail_line_stays():
    parsed = {'events': [{
        'title': 'Fall baseball season begins',
        'description': 'Jack is on the roster.',
        'child': 'Jack',
    }]}
    out = oneshot_digest.apply_unsure_family_blank(parsed, KIDS)
    assert out['events'][0]['child'] == 'Jack'


def test_family_proof_in_the_quote_counts():
    assert ar.attribution_ok_for_child(
        'Family', 'Join us for family night Friday',
        'ECFS event', '', KIDS)
    assert not ar.attribution_ok_for_child(
        'Family', 'Families are reminded to wear uniforms',
        'Picture Day', '', KIDS)


def test_family_proof_in_source_subject_stays():
    parsed = {'events': [{
        'title': 'ECFS picnic',
        'child': 'Family',
        'source_subject': 'Join us for family night Friday',
    }]}
    assert ar.blank_unsure_family(parsed, KIDS) == 0
    assert parsed['events'][0]['child'] == 'Family'
    out = oneshot_digest.apply_unsure_family_blank(
        {'events': [{
            'title': 'ECFS picnic',
            'child': 'Family',
            'source_subject': 'Join us for family night Friday',
        }]}, KIDS)
    assert out['events'][0]['child'] == 'Family'


def test_nickname_in_the_detail_line_stays():
    kids = [
        {'name': 'Jack', 'nicknames': ['Jackie'], 'school': 'ECFS', 'grade': 1},
        {'name': 'Lucie', 'nicknames': [], 'school': 'ECFS', 'grade': -1},
    ]
    parsed = {'events': [{
        'title': 'Fall baseball season begins',
        'description': 'Jackie is on the roster.',
        'child': 'Jack',
    }]}
    out = oneshot_digest.apply_unsure_family_blank(parsed, kids)
    assert out['events'][0]['child'] == 'Jack'
    assert ar.attribution_ok_for_child(
        'Jack', '', 'Soccer', 'Jackie has practice Thursday', kids)


def test_attribution_ok_for_child_needs_proof():
    assert ar.attribution_ok_for_child('', 'anything', 'Picture Day', '', KIDS)
    assert ar.attribution_ok_for_child(
        'Jack', 'Jack has practice Thursday', 'Soccer', '', KIDS)
    assert not ar.attribution_ok_for_child(
        'Jack', 'Picture day is Friday', 'ECFS Picture Day', '', KIDS)
    assert ar.attribution_ok_for_child(
        'Lucie', 'Dear Pre-K families', 'Orientation', '', KIDS)
    assert ar.attribution_ok_for_child(
        'Family', 'Join us for family night', 'Family night', '', KIDS)
    assert ar.attribution_ok_for_child(
        'Family', 'Join us for family night', 'Picnic', '', KIDS)
    assert not ar.attribution_ok_for_child(
        'Family', 'Picture day is Friday', 'ECFS Picture Day', '', KIDS)


def _oneshot_sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + '/blank_unsure.db')
    uid = db.create_user('blankkid@example.com', 'g-blank', 'U User')
    db.add_child(uid, 'Jack', school='Ethical Culture Fieldston School',
                 grade=1)
    db.add_child(uid, 'Lucie', school='Ethical Culture Fieldston School',
                 grade=-1)
    s = DigestSender(gmail_client=MagicMock(), base_url='http://localhost:5000',
                     database=db, user_id=uid)
    s._oneshot_path = True
    return s, d


def test_oneshot_pill_school_family_is_blank():
    s, d = _oneshot_sender()
    try:
        pill, _title = s._v2_resolve_pill(
            {'child': 'Family'}, 'ECFS Picture Day')
        assert pill is None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_pill_family_from_subject_stays():
    s, d = _oneshot_sender()
    try:
        pill, _title = s._v2_resolve_pill(
            {'child': 'Family',
             'source_subject': 'Join us for family night Friday'},
            'ECFS picnic')
        assert pill == 'Family'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_pill_unknown_is_blank():
    s, d = _oneshot_sender()
    try:
        pill, _title = s._v2_resolve_pill(
            {'child': 'Unknown'}, 'ECFS Picture Day')
        assert pill is None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_pill_named_lucie_on_prek_stays():
    s, d = _oneshot_sender()
    try:
        pill, _title = s._v2_resolve_pill(
            {'child': 'Lucie'}, 'ECFS: Pre-K Orientation')
        assert pill == 'Lucie'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_off_family_still_renders_family():
    s, d = _oneshot_sender()
    try:
        s._oneshot_path = False
        pill, _title = s._v2_resolve_pill(
            {'child': 'Family'}, 'ECFS Picture Day')
        assert pill == 'Family'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_child_match_tokens_accepts_comma_nicks_and_skips_junk():
    """Parent-typed nicknames arrive as a list or a comma string."""
    assert ar._child_match_tokens(
        {'name': 'Jack Grosbard', 'nicknames': 'Jackie, J, JJ'}) == [
            'Jack', 'Jackie', 'JJ']
    assert ar._child_match_tokens(
        {'name': 'Jack', 'nicknames': ['Jack', 'Jackie']}) == ['Jack', 'Jackie']
    assert ar._child_match_tokens('not a child') == []
    assert ar._child_match_tokens(None) == []


def test_family_proof_in_evidence_or_quote_stays():
    for key in ('evidence', 'quote'):
        parsed = {'events': [{
            'title': 'ECFS picnic',
            'child': 'Family',
            key: 'Join us for family night Friday',
        }]}
        assert ar.blank_unsure_family(parsed, KIDS) == 0, key
        assert parsed['events'][0]['child'] == 'Family'


def test_last_stop_does_not_rerun_clue(monkeypatch):
    """580b9aae: unique grade already ran. Clue fill belongs earlier."""
    import clue_attribution

    def boom(*_a, **_k):
        raise AssertionError('clue fill ran at last stop')

    monkeypatch.setattr(clue_attribution, 'apply_to_item', boom)
    parsed = {'events': [{
        'title': 'ECFS Picture Day', 'date': '2026-09-18', 'child': 'Family',
    }]}
    out = oneshot_digest.apply_unsure_family_blank(parsed, KIDS)
    assert out['events'][0]['child'] == 'Unknown'


def _one_brain_sender():
    s = DigestSender(gmail_client=MagicMock(), base_url='http://localhost:5000',
                     database=None, user_id=None)
    s._use_v2_layout = True
    s._oneshot_read_only = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    return s


def test_one_brain_row_hides_catchall_family_pill():
    """Picture Day + 'Families are reminded' is not a household event."""
    html = _one_brain_sender()._v2_one_brain_row({
        'title': 'ECFS Picture Day',
        'date': '2026-09-18',
        'child': 'Family',
        'description': 'Families are reminded to wear navy.',
    }, 'event')
    assert 'dn-kid' not in html
    assert '>Family<' not in html


def test_one_brain_row_keeps_family_night_from_subject():
    """Proof can live only on the email subject — title is just the school."""
    html = _one_brain_sender()._v2_one_brain_row({
        'title': 'ECFS picnic',
        'date': '2026-09-08',
        'child': 'Family',
        'source_subject': 'Join us for family night Friday',
    }, 'event')
    assert 'dn-kid' in html
    assert '>Family<' in html


def test_one_brain_row_keeps_family_night_from_quote():
    html = _one_brain_sender()._v2_one_brain_row({
        'title': 'ECFS picnic',
        'date': '2026-09-08',
        'child': 'Family',
        'quote': 'Join us for family night Friday',
    }, 'event')
    assert 'dn-kid' in html
    assert '>Family<' in html


def test_coming_up_unique_grade_fills_and_catchall_blanks():
    """Last stop walks Coming Up too — events-only relabel used to miss it."""
    parsed = {
        'coming_up': [
            {'title': 'ECFS: Pre-K Orientation', 'child': 'Family'},
            {'title': 'ECFS Picture Day', 'child': 'Family'},
        ],
    }
    out = oneshot_digest.apply_unsure_family_blank(parsed, KIDS)
    assert out['coming_up'][0]['child'] == 'Lucie'
    kid = (out['coming_up'][1].get('child') or '').strip()
    assert kid.lower() in ('', 'unknown')
