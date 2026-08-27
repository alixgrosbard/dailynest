"""A short quote can still be decisive.

`_norm_quote_text` strips punctuation, so an 8-character floor on the
NORMALIZED quote rejected 'Pre-K' (5), 'Sep 11' (6), 'Monday' (6) and
'Grade 5' (7) — every one of them verbatim in the evidence, and every
one of them the canonical proof for the two classes this check exists to
improve: a grade band for `wrong_kid` (the B-9 anchor) and a short date
for `date_suspect`. Measured 2026-08-27: a CORRECT wrong_kid finding
backed by 'Pre-K' downgraded, so the wrong sibling's pill stayed on the
row.

What the floor is actually protecting against is accident — a two- or
three-character quote appears in almost any text. So the rule is a
5-character floor (4 when the quote carries a digit) plus a word-or-
number requirement, not a longer floor.
"""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

KIDS = [{'name': 'Cody', 'grade': '2', 'school': 'PS 87'}]


class _Verdict:
    def __init__(self, verdict_json='{"flag": []}'):
        self.prompts = []
        self.messages = self
        self._json = verdict_json

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        block = MagicMock()
        block.type = 'text'
        block.text = self._json
        resp = MagicMock()
        resp.content = [block]
        return resp


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    for var in ('CHECK_ROW_EVIDENCE', 'CHECK_QUOTE_VERIFY',
                'CHECK_UNCERTAIN_CLASS', 'CHECK_RUBRIC_ENABLED'):
        monkeypatch.delenv(var, raising=False)


@pytest.mark.parametrize('quote, evidence', [
    ('Pre-K', 'Dear Pre-K and Kindergarten Families, join us Tuesday'),
    ('Grade 5', 'Grade 5 celebration is Friday in the auditorium'),
    ('Sep 11', 'Picture day is Sep 11 this year'),
    ('Monday', 'Permission forms are due Monday at 9am'),
])
def test_short_decisive_quotes_verify(quote, evidence):
    assert oneshot_digest._quote_verified(quote, [evidence]) is True


@pytest.mark.parametrize('quote', ['ok', '!!', 'K', '5', 'a b', 'ab', 'shrt'])
def test_noise_quotes_still_do_not_verify(quote):
    assert oneshot_digest._quote_verified(quote, [f'x {quote} y']) is False


def test_a_short_quote_still_has_to_be_in_the_evidence():
    assert oneshot_digest._quote_verified('Pre-K', ['Grade 5 party']) is False


def test_a_four_char_quote_needs_a_number_to_count():
    assert oneshot_digest._quote_verified('9/11', ['due 9/11 at noon']) is True
    assert oneshot_digest._quote_verified('okay', ['it is okay']) is False


def test_correct_wrong_kid_finding_acts_on_a_grade_band(monkeypatch):
    """The measured consequence: the wrong sibling's pill stayed on a
    row the checker had correctly caught, with the proof in hand."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    mail = [{'sender': 'office@ps87.org', 'subject': 'Welcome Picnic',
             'body': 'Dear Pre-K and Kindergarten Families, join us.'}]
    parsed = {'summary': '', 'action_items': [], 'events': [{
        'title': 'Welcome Picnic', 'date': '2026-09-08', 'child': 'Cody',
        'description': '', 'source_subject': 'Welcome Picnic',
        'source_email_num': 1}]}
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Welcome Picnic',
        'cls': 'wrong_kid', 'reason': 'Cody is in 2nd grade',
        'quote': 'Pre-K'}]})
    flags = oneshot_digest.run_check(
        parsed, KIDS, '2026-09-01', _Verdict(verdict), 'm', user_id='u1',
        force_rubric=True, emails=mail)
    assert flags[0]['action'] == 'relabel'
    oneshot_digest.apply_check_actions(parsed, flags)
    # A relabel blanks the pill and the row survives — never a hide.
    assert parsed['events'][0]['child'] == ''
    assert '_check_hidden' not in parsed['events'][0]
