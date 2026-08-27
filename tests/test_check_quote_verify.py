"""CHECK_QUOTE_VERIFY + CHECK_UNCERTAIN_CLASS + source excerpts.

Three behaviors, one theme: the second reader's opinion becomes a
checkable claim.

- With the email window in hand and CHECK_ROW_EVIDENCE on, each payload
  row carries a bounded excerpt of its own source email.
- With CHECK_QUOTE_VERIFY on, an acting finding (relabel/undate/hide/
  fold) whose quote does not appear verbatim in the row's own evidence
  downgrades to report-only — the row stays as written.
- With CHECK_UNCERTAIN_CLASS on, `uncertain` demotes: the row stays in
  the letter, is only marked, and the subject pickers skip it. OFF, the
  class is never offered and a volunteered `uncertain` is report-only.
"""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from digest_sender import _subject_demoted


KIDS = [{'name': 'Cody', 'grade': '3', 'school': 'PS 87'}]

EMAILS = [
    {'sender': 'parks@nycgovparks.org',
     'subject': 'Adult volunteers needed — Parks stewardship',
     'body': ('We are recruiting adult volunteers for stewardship '
              'shifts at the park. Volunteer at Field Day and help '
              'keep our parks green. Adults only, gloves provided.')},
    {'sender': 'office@ps87.org',
     'subject': 'PS 87: field trip forms due Friday',
     'body': 'Please sign the permission slip for the zoo trip.'},
]

def _parsed():
    return {
        'summary': 'Two things.',
        'events': [{
            'title': 'Volunteer at Field Day',
            'date': '2026-08-27', 'time': '', 'child': 'Cody',
            'description': 'Shifts run 9-12; bring work gloves.',
            'source_subject': 'Adult volunteers needed — Parks stewardship',
            'source_email_num': 1,
        }],
        'action_items': [{
            'task': 'Sign permission slip',
            'deadline': '2026-08-28', 'child': 'Cody', 'urgency': 'high',
            'description': '',
            'source_subject': 'PS 87: field trip forms due Friday',
            'source_email_num': 2,
        }],
    }


class _Verdict:
    """Anthropic-shaped client returning a fixed verdict JSON."""

    def __init__(self, verdict_json):
        self.prompts = []
        self.messages = self
        self._json = verdict_json

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        block = MagicMock()
        block.type = 'text'
        block.text = self._json
        return block_resp(block)


def block_resp(block):
    resp = MagicMock()
    resp.content = [block]
    return resp


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    for var in ('CHECK_ROW_EVIDENCE', 'CHECK_QUOTE_VERIFY',
                'CHECK_UNCERTAIN_CLASS', 'CHECK_RUBRIC_ENABLED'):
        monkeypatch.delenv(var, raising=False)


def _run(verdict='{"flag": []}', emails=None, parsed=None):
    client = _Verdict(verdict)
    flags = oneshot_digest.run_check(
        parsed or _parsed(), KIDS, '2026-08-26', client,
        'claude-sonnet-4-6', user_id='u1', force_rubric=True,
        emails=emails)
    return flags, client.prompts[0]


def _payload(prompt):
    return json.loads(prompt[prompt.index('{"summary"'):])


# ---- flags default off ----

def test_flags_default_off():
    assert oneshot_digest.check_quote_verify_enabled() is False
    assert oneshot_digest.check_uncertain_class_enabled() is False


def test_quote_verify_chained_to_row_evidence(monkeypatch):
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    assert oneshot_digest.check_quote_verify_enabled() is False
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    assert oneshot_digest.check_quote_verify_enabled() is True


# ---- source excerpt ----

def test_excerpt_attached_from_source_email(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    _flags, prompt = _run(emails=EMAILS)
    rows = _payload(prompt)['events']
    assert 'stewardship' in rows[0]['source_excerpt']
    assert len(rows[0]['source_excerpt']) <= 280
    acts = _payload(prompt)['action_items']
    assert 'permission slip' in acts[0]['source_excerpt']


def test_no_excerpt_without_emails_or_flag(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    _flags, prompt = _run(emails=None)
    assert 'source_excerpt' not in _payload(prompt)['events'][0]
    monkeypatch.delenv('CHECK_ROW_EVIDENCE')
    _flags, prompt = _run(emails=EMAILS)
    assert 'source_excerpt' not in _payload(prompt)['events'][0]


def test_excerpt_helper_windows_on_title_token():
    body = ('x ' * 500) + 'the stewardship shift is adults only' + (' y' * 500)
    out = oneshot_digest._evidence_excerpt(body, 'Stewardship shift')
    assert 'stewardship' in out
    assert len(out) <= 280


# ---- quote verification ----

_HIDE_GOOD_QUOTE = json.dumps({'flag': [{
    'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
    'cls': 'adult', 'reason': 'adults-only parks shift',
    'quote': 'Adult volunteers needed'}]})

_HIDE_BAD_QUOTE = json.dumps({'flag': [{
    'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
    'cls': 'adult', 'reason': 'adults-only parks shift',
    'quote': 'this event is for grown ups only trust me'}]})

_HIDE_NO_QUOTE = json.dumps({'flag': [{
    'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
    'cls': 'adult', 'reason': 'adults-only parks shift'}]})


def test_verified_quote_acts(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    flags, prompt = _run(_HIDE_GOOD_QUOTE, emails=EMAILS)
    assert '"quote": str' in prompt
    assert flags[0]['action'] == 'hide'
    assert 'quote_unverified' not in flags[0]


def test_fabricated_quote_downgrades_to_report(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    flags, _p = _run(_HIDE_BAD_QUOTE, emails=EMAILS)
    assert flags[0]['action'] == 'report'
    assert flags[0]['severity'] == 'report'
    assert flags[0]['quote_unverified'] == 'unfound'
    # And the row is untouched by apply_check_actions.
    parsed = _parsed()
    oneshot_digest.apply_check_actions(parsed, flags)
    assert '_check_hidden' not in parsed['events'][0]


def test_missing_quote_downgrades(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    flags, _p = _run(_HIDE_NO_QUOTE, emails=EMAILS)
    assert flags[0]['action'] == 'report'
    # 'missing' and 'unfound' are different failures: a model that
    # stops emitting quotes must not read like junk findings withheld.
    assert flags[0]['quote_unverified'] == 'missing'


def test_quote_verify_off_never_downgrades(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    flags, prompt = _run(_HIDE_BAD_QUOTE, emails=EMAILS)
    assert '"quote": str' not in prompt
    assert flags[0]['action'] == 'hide'
    # A volunteered quote with the flag off must not ride the flag dict:
    # pre-flag main never carried the key.
    assert 'quote' not in flags[0]


def test_quote_normalization_survives_case_and_whitespace():
    assert oneshot_digest._quote_verified(
        'ADULT   Volunteers\nNeeded', ['Adult volunteers needed — Parks'])
    # Below the 8-char floor a quote proves nothing.
    assert not oneshot_digest._quote_verified('shrt', ['shrt'])


# ---- uncertain class ----

_UNCERTAIN = json.dumps({'flag': [{
    'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
    'cls': 'uncertain', 'reason': 'no clear kid connection'}]})


def test_uncertain_demotes_and_row_survives(monkeypatch):
    monkeypatch.setenv('CHECK_UNCERTAIN_CLASS', '1')
    flags, prompt = _run(_UNCERTAIN)
    assert 'uncertain' in prompt
    assert flags[0]['action'] == 'demote'
    assert flags[0]['severity'] == 'report'
    parsed = _parsed()
    applied = oneshot_digest.apply_check_actions(parsed, flags)
    row = parsed['events'][0]
    assert row['_check_uncertain'] == 'no clear kid connection'
    assert '_check_hidden' not in row
    assert row['child'] == 'Cody'
    assert applied.get('demote') == 1
    # The subject pickers skip it; a shallow bucket copy keeps the mark.
    assert _subject_demoted(row) is True
    assert _subject_demoted(dict(row)) is True


def test_uncertain_off_is_report_only(monkeypatch):
    flags, prompt = _run(_UNCERTAIN)
    assert 'Exception to the unsure rule' not in prompt
    # The ACTION is neutralised, not the class: pre-flag main kept the
    # model's class and resolved it to report, and the ledger honestly
    # records that the model reached for `uncertain` — flip-time signal.
    assert flags[0]['cls'] == 'uncertain'
    assert flags[0]['action'] == 'report'
    parsed = _parsed()
    oneshot_digest.apply_check_actions(parsed, flags)
    assert '_check_uncertain' not in parsed['events'][0]


def test_subject_demoted_default_false():
    assert _subject_demoted({'title': 'x'}) is False
    assert _subject_demoted(None) is False


# ---- Cursor review holes (2026-08-27) ----

def test_string_email_num_still_gets_excerpt(monkeypatch):
    """The writer returns source_email_num as a STRING often enough that
    an isinstance(int) check silently dropped the evidence."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    parsed = _parsed()
    parsed['events'][0]['source_email_num'] = '1'
    _flags, prompt = _run(emails=EMAILS, parsed=parsed)
    assert 'stewardship' in _payload(prompt)['events'][0]['source_excerpt']


def test_string_email_num_verifies_quote_against_body(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    parsed = _parsed()
    parsed['events'][0]['source_email_num'] = '1'
    # Quote lives only in the email BODY, so passing needs the source
    # lookup to survive the string number.
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
        'cls': 'adult', 'reason': 'adults only',
        'quote': 'Adults only, gloves provided'}]})
    flags, _p = _run(verdict, emails=EMAILS, parsed=parsed)
    assert flags[0]['action'] == 'hide'


def test_uncertain_row_never_leads_one_thing(monkeypatch):
    """The 'One thing today:' opener is the biggest line in the letter —
    the subject guard alone was not enough (Cursor review)."""
    import digest_worth
    uncertain = {'task': 'Volunteer at Field Day', 'deadline': '2026-08-26',
                 'child': '', 'urgency': 'high',
                 '_check_uncertain': 'no clear kid connection'}
    certain = {'task': 'Sign permission slip', 'deadline': '2026-08-26',
               'child': 'Cody', 'urgency': 'high'}
    pick = digest_worth.pick_one_thing(
        actions=[uncertain, certain], this_week=[],
        schedule_changes=[], coming_up=[], today_iso='2026-08-26')
    assert pick and 'permission slip' in pick['title'].lower()
    # And when the only candidate is uncertain, there is no one thing —
    # better silent than leading with a row we cannot place.
    pick = digest_worth.pick_one_thing(
        actions=[uncertain], this_week=[],
        schedule_changes=[], coming_up=[], today_iso='2026-08-26')
    assert not pick
