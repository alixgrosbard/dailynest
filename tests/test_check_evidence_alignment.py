"""The second reader's evidence has to be THIS row's evidence.

Two defects, both found by a Cursor verification pass on 2026-08-27,
both in the same direction: the check acted on text that was never this
row's.

1. `source_email_num` is 1-based inside whatever list was briefed. A
   chunked gather (the May 1 first letter, the school lookback) briefed
   slices of 40 and never renumbered, so a row's number pointed at a
   different email — and because the quote haystack read that same wrong
   email, a fabricated quote verified and the acting hide ran on a real
   school day.
2. The excerpt collapsed whitespace on the RAW body, so a `>`-quoted
   reply tail and base64 blobs reached the checker as the sender's words.

The quote floor and the downgrade telemetry are the other two findings
from the same pass; they have their own files.
"""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


KIDS = [{'name': 'Cody', 'grade': '2', 'school': 'PS 87'}]

# The proven anchor. Email 3 is the real school day; email 1 is a
# grown-up party. A chunk-local number of 1 on the school row used to
# hand the checker the party's body.
WINDOW = [
    {'sender': 'social@ps87pta.org', 'subject': 'Parents Wine Auction',
     'body': ('Parents Wine Auction on the 12th. Adults only, black tie, '
              'bid generously for the library fund.')},
    {'sender': 'transport@ps87.org', 'subject': 'Bus routes for the fall',
     'body': 'Bus routes for the fall are posted on the parent portal.'},
    {'sender': 'office@ps87.org', 'subject': 'First day of 2nd grade',
     'body': ('Second grade begins Sep 9. Arrival is 8:15 in the yard. '
              'Grade 5 students enter through the side door.')},
]


class _Verdict:
    """Anthropic-shaped client returning a fixed verdict JSON."""

    def __init__(self, verdict_json='{"flag": []}'):
        self.prompts = []
        self.kwargs = []
        self.messages = self
        self._json = verdict_json

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        self.kwargs.append(kw)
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


def _payload(prompt):
    return json.loads(prompt[prompt.index('{"summary"'):])


def _school_row(email_num):
    return {
        'summary': '',
        'events': [{
            'title': 'First day of 2nd grade', 'date': '2026-09-09',
            'time': '', 'child': 'Cody', 'description': '',
            'source_subject': 'First day of 2nd grade',
            'source_email_num': email_num,
        }],
        'action_items': [],
    }


def _run(parsed, verdict='{"flag": []}', emails=None):
    client = _Verdict(verdict)
    flags = oneshot_digest.run_check(
        parsed, KIDS, '2026-09-01', client, 'claude-sonnet-4-6',
        user_id='u1', force_rubric=True, emails=emails)
    return flags, client


# ---------------------------------------------------------------------
# 1. The chunked-path misalignment
# ---------------------------------------------------------------------

def test_chunk_offset_lifts_numbers_into_the_whole_window(monkeypatch):
    """`_brief_gathered` slices the window; each slice numbers its own
    emails 1..n. Without the offset the union hands every consumer a
    number that means "nth email of some slice", which is nobody's
    index."""
    monkeypatch.setattr(oneshot_digest, 'DEEP_SCAN_CHUNK', 2)
    seen = []

    def _fake_chunk(user, children, emails, *a, **kw):
        seen.append([e['subject'] for e in emails])
        # A writer that always says "email 1 of what you gave me".
        return {'summary': '', 'events': [
            {'title': emails[0]['subject'], 'source_email_num': 1}],
            'action_items': []}

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', _fake_chunk)
    out = oneshot_digest._brief_gathered(
        {'display_name': 'Pat'}, KIDS, WINDOW, '2026-09-01',
        object(), 'm', 'u1')
    assert seen == [['Parents Wine Auction', 'Bus routes for the fall'],
                    ['First day of 2nd grade']]
    by_title = {e['title']: e['source_email_num'] for e in out['events']}
    # Chunk 2's row said 1; globally it is email 3.
    assert by_title['First day of 2nd grade'] == 3
    assert by_title['Parents Wine Auction'] == 1
    # And every number now names the email it actually came from.
    for title, num in by_title.items():
        assert WINDOW[num - 1]['subject'] == title


def test_school_lookback_merge_lifts_numbers_past_the_window(monkeypatch):
    """The school retry briefs `extra` on its own (1..n) and the caller
    appends `extra` to `emails`, so those numbers have to be lifted past
    the window that already exists."""
    extra_mail = [{'sender': 'office@ps87.org', 'gmail_id': 'x9',
                   'subject': 'First day of 2nd grade',
                   'body': 'Second grade begins Sep 9.'}]

    def _fake_gathered(user, children, emails, *a, **kw):
        return {'summary': '', 'events': [
            {'title': 'First day of 2nd grade', 'date': '2026-09-09',
             'source_email_num': 1}], 'action_items': []}

    monkeypatch.setattr(oneshot_digest, '_brief_gathered', _fake_gathered)
    monkeypatch.setattr(oneshot_digest, 'gather_school_lookback_emails',
                        lambda *a, **kw: list(extra_mail))
    monkeypatch.setattr(oneshot_digest, 'children_have_listed_school',
                        lambda kids: True)
    monkeypatch.setattr(oneshot_digest, 'letter_has_school_item',
                        lambda p, k: bool(p.get('events')))
    parsed, emails = oneshot_digest.maybe_school_item_lookback(
        'u1', {'summary': '', 'events': [], 'action_items': []}, KIDS,
        list(WINDOW), '2026-09-01', object(), 'm',
        user={'display_name': 'Pat'}, school_retry_emails=list(extra_mail))
    num = parsed['events'][0]['source_email_num']
    assert num == 4, 'row must point past the three-email original window'
    assert emails[num - 1]['subject'] == 'First day of 2nd grade'


def test_wrong_email_body_never_becomes_this_rows_evidence(monkeypatch):
    """Belt and braces on top of the renumbering: a number that resolves
    to an email the row does not name gets NO excerpt at all. Wrong
    evidence is worse than none."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    _flags, client = _run(_school_row(1), emails=WINDOW)
    row = _payload(client.prompts[0])['events'][0]
    assert 'black tie' not in json.dumps(row)
    assert 'source_excerpt' not in row


def test_bogus_quote_from_an_unrelated_email_does_not_verify(monkeypatch):
    """The cardinal sin: the quote check BLESSED the misalignment. The
    haystack read the same wrong email, so a quote copied out of the
    wine auction verified and the hide executed on a real school day."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'First day of 2nd grade',
        'cls': 'adult', 'reason': 'grown-up party',
        'quote': 'Adults only, black tie'}]})
    flags, _c = _run(_school_row(1), verdict, emails=WINDOW)
    assert flags[0]['action'] == 'report'
    assert flags[0]['quote_downgrade_reason'] == 'not_in_evidence'
    # And the row survives untouched.
    parsed = _school_row(1)
    oneshot_digest.apply_check_actions(parsed, flags)
    assert '_check_hidden' not in parsed['events'][0]


def test_correctly_numbered_row_still_gets_its_own_excerpt(monkeypatch):
    """The guard must not cost a right answer: the same row with its
    real global number gets the real body."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    _flags, client = _run(_school_row(3), emails=WINDOW)
    row = _payload(client.prompts[0])['events'][0]
    assert 'Arrival is 8:15' in row['source_excerpt']


def test_a_string_typed_number_still_gets_its_evidence(monkeypatch):
    """The writer sometimes returns `"3"`. The established consumer
    coerces with `int()`; an `isinstance(num, int)` gate here would have
    silently skipped the evidence for those rows instead."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    _flags, client = _run(_school_row('3'), emails=WINDOW)
    row = _payload(client.prompts[0])['events'][0]
    assert 'Arrival is 8:15' in row['source_excerpt']


def test_offset_helper_leaves_unreadable_numbers_alone():
    parsed = {'events': [{'source_email_num': None},
                         {'source_email_num': 'abc'},
                         {'source_email_num': '2'},
                         {'title': 'no number at all'}],
              'action_items': [{'source_email_num': 1}]}
    oneshot_digest._offset_source_email_nums(parsed, 10)
    assert parsed['events'][0]['source_email_num'] is None
    assert parsed['events'][1]['source_email_num'] == 'abc'
    assert parsed['events'][2]['source_email_num'] == 12
    assert 'source_email_num' not in parsed['events'][3]
    assert parsed['action_items'][0]['source_email_num'] == 11
    # A zero offset (first chunk) is a no-op.
    oneshot_digest._offset_source_email_nums(parsed, 0)
    assert parsed['action_items'][0]['source_email_num'] == 11


# ---------------------------------------------------------------------
# 2. The excerpt gets the same hygiene the writer's body gets
# ---------------------------------------------------------------------

_QUOTED = (
    'Sorry, ignore my last note.\n\n'
    'On Mon, Aug 3, 2026 at 9:02 AM Someone <s@ps87.org> wrote:\n'
    '> The kindergarten pool party is cancelled forever\n'
    '> and no refunds will be issued\n')

_B64 = 'Hello parents, picture day is Friday. ' + ('QUJDREVG' * 60)


def _pool_row():
    return {
        'summary': '',
        'events': [{
            'title': 'Pool party', 'date': '2026-08-10', 'time': '',
            'child': 'Cody', 'description': '',
            'source_subject': 'Pool party', 'source_email_num': 1,
        }],
        'action_items': [],
    }


def test_excerpt_drops_the_quoted_reply_tail(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    mail = [{'sender': 'a@ps87.org', 'subject': 'Pool party',
             'body': _QUOTED}]
    _flags, client = _run(_pool_row(), emails=mail)
    row = _payload(client.prompts[0])['events'][0]
    assert row['source_excerpt'] == 'Sorry, ignore my last note.'
    assert 'cancelled forever' not in row['source_excerpt']


def test_quote_from_a_stripped_tail_does_not_verify(monkeypatch):
    """The haystack used to read the raw body, so quoting text the writer
    was never shown verified the finding and the hide ran."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    mail = [{'sender': 'a@ps87.org', 'subject': 'Pool party',
             'body': _QUOTED}]
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Pool party', 'cls': 'stale',
        'reason': 'cancelled', 'quote': 'cancelled forever'}]})
    flags, _c = _run(_pool_row(), verdict, emails=mail)
    assert flags[0]['action'] == 'report'
    assert flags[0]['quote_downgrade_reason'] == 'not_in_evidence'


def test_excerpt_is_words_not_a_base64_blob(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    mail = [{'sender': 'a@ps87.org', 'subject': 'Pool party',
             'body': _B64}]
    _flags, client = _run(_pool_row(), emails=mail)
    excerpt = _payload(client.prompts[0])['events'][0]['source_excerpt']
    assert 'picture day is Friday' in excerpt
    assert 'QUJDREVGQUJDREVG' not in excerpt


def test_a_quote_the_checker_could_not_see_does_not_verify(monkeypatch):
    """The haystack is what we SHOWED, not the whole email. A quote from
    3,000 characters past the excerpt was never on the checker's page."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    far = ('Pool party details follow. ' + ('filler words here. ' * 200)
           + 'This event is for grown ups only.')
    mail = [{'sender': 'a@ps87.org', 'subject': 'Pool party', 'body': far}]
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Pool party', 'cls': 'adult',
        'reason': 'adults', 'quote': 'for grown ups only'}]})
    flags, client = _run(_pool_row(), verdict, emails=mail)
    assert 'for grown ups only' not in _payload(
        client.prompts[0])['events'][0]['source_excerpt']
    assert flags[0]['action'] == 'report'


def test_evidence_payload_has_a_total_budget(monkeypatch):
    """A first letter has no row cap and the check runs on the web
    worker, so the excerpt payload is bounded."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setattr(oneshot_digest, '_EVIDENCE_BUDGET_CHARS', 600)
    mail = [{'sender': f's{i}@ps87.org', 'subject': f'Notice {i}',
             'body': f'Notice {i}. ' + ('body text here. ' * 40)}
            for i in range(10)]
    parsed = {'summary': '', 'action_items': [], 'events': [
        {'title': f'Notice {i}', 'date': '2026-09-09', 'child': 'Cody',
         'description': f'detail {i}', 'source_subject': f'Notice {i}',
         'source_email_num': i + 1} for i in range(10)]}
    _flags, client = _run(parsed, emails=mail)
    rows = _payload(client.prompts[0])['events']
    with_excerpt = [r for r in rows if 'source_excerpt' in r]
    assert 0 < len(with_excerpt) < 10
    # Every row still carries its own words, budget or not.
    assert all('source_subject' in r and 'description' in r for r in rows)
