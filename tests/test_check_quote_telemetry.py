"""The downgrade log has to name WHICH failure it was.

"The model sent no quote" and "the quote is not in the evidence" used to
emit the identical line and the identical `quote_unverified=True`. The
flag's stated sunset condition is "the downgrade log showing only junk
findings withheld", which is unreadable from that. Worse: a model that
simply stops emitting `quote` disarms every acting finding and looks
exactly like a clean day.

Also here: the answer-token budget. Truncated JSON fails open to an empty
flag list — the whole check silently no-ops — and quoted findings are
much fatter, so a flat 2048 could not hold a long letter's verdict.
"""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

KIDS = [{'name': 'Cody', 'grade': '2', 'school': 'PS 87'}]

MAIL = [{'sender': 'p@parks.org', 'subject': 'Adult volunteers needed',
         'body': 'Adults only, gloves provided.'}]


class _Verdict:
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


@pytest.fixture
def _quote_on(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')


def _row(title='Volunteer at Field Day'):
    return {'summary': '', 'action_items': [], 'events': [{
        'title': title, 'date': '2026-09-09', 'child': 'Cody',
        'description': '', 'source_subject': 'Adult volunteers needed',
        'source_email_num': 1}]}


def _run(parsed, verdict, emails=MAIL):
    client = _Verdict(verdict)
    flags = oneshot_digest.run_check(
        parsed, KIDS, '2026-09-01', client, 'm', user_id='u1',
        force_rubric=True, emails=emails)
    return flags, client


def test_missing_quote_and_wrong_quote_read_differently(_quote_on, capsys):
    no_quote = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
        'cls': 'adult', 'reason': 'adults only'}]})
    flags, _c = _run(_row(), no_quote)
    out = capsys.readouterr().out
    assert flags[0]['quote_downgrade_reason'] == 'no_quote'
    assert 'reason=no_quote' in out
    assert 'reason=not_in_evidence' not in out

    bad = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
        'cls': 'adult', 'reason': 'adults only',
        'quote': 'this is definitely a grown up thing'}]})
    flags, _c = _run(_row(), bad)
    out = capsys.readouterr().out
    assert flags[0]['quote_downgrade_reason'] == 'not_in_evidence'
    assert 'reason=not_in_evidence' in out
    assert 'reason=no_quote' not in out


def test_run_counter_splits_acted_from_each_downgrade_reason(_quote_on):
    parsed = {'summary': '', 'action_items': [], 'events': [
        {'title': t, 'date': '2026-09-09', 'child': 'Cody',
         'description': '', 'source_subject': 'Adult volunteers needed',
         'source_email_num': 1}
        for t in ('Volunteer at Field Day', 'Wine Auction', 'Bus routes')]}
    verdict = json.dumps({'flag': [
        {'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
         'cls': 'adult', 'reason': 'r', 'quote': 'Adults only'},
        {'kind': 'event', 'idx': 1, 'title': 'Wine Auction',
         'cls': 'adult', 'reason': 'r'},
        {'kind': 'event', 'idx': 2, 'title': 'Bus routes',
         'cls': 'adult', 'reason': 'r', 'quote': 'nowhere in the row'},
    ]})
    _run(parsed, verdict)
    assert parsed['_check_quote_stats'] == {
        'acted': 1, 'no_quote': 1, 'not_in_evidence': 1}


def test_the_reason_reaches_the_ledger(_quote_on):
    """The sunset condition reads the quality ledger, not the log file."""
    import quality_os
    seen = []

    class _DB:
        def log_quality_event(self, **kw):
            seen.append(json.loads(kw['detail']))

    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
        'cls': 'adult', 'reason': 'r'}]})
    parsed = _row()
    flags, _c = _run(parsed, verdict)
    quality_os.record_check_flags(_DB(), 'u1', 'p@x.com', flags)
    assert seen[0]['quote_downgrade_reason'] == 'no_quote'


def test_persist_writes_the_quote_verify_row(monkeypatch):
    """The ledger row has to be WIRED, not merely writable. Nothing else
    calls `record_quote_verify_run`, so if `persist_parsed` stops doing
    it the counter exists and is never written."""
    db = MagicMock()
    db.get_user.return_value = {'email': 'p@x.com'}
    parsed = {'summary': '', 'events': [], 'action_items': [],
              '_check_quote_stats': {'acted': 2, 'no_quote': 3,
                                     'not_in_evidence': 1}}
    oneshot_digest.persist_parsed(
        db, 'u1', parsed, 'https://dailynest.io', hide_flags=[])
    rows = [json.loads(c.kwargs['detail'])
            for c in db.log_quality_event.call_args_list]
    quote_rows = [r for r in rows if r.get('class') == 'quote_verify']
    assert len(quote_rows) == 1
    assert quote_rows[0]['acted'] == 2
    assert quote_rows[0]['downgraded_no_quote'] == 3
    assert quote_rows[0]['downgraded_not_in_evidence'] == 1


def test_persist_is_silent_on_a_digest_the_quote_check_did_not_rule_on():
    db = MagicMock()
    db.get_user.return_value = {'email': 'p@x.com'}
    oneshot_digest.persist_parsed(
        db, 'u1', {'summary': '', 'events': [], 'action_items': []},
        'https://dailynest.io', hide_flags=[])
    rows = [json.loads(c.kwargs['detail'])
            for c in db.log_quality_event.call_args_list]
    assert not [r for r in rows if r.get('class') == 'quote_verify']


def test_no_run_stats_when_the_quote_check_is_off(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    parsed = _row()
    bad = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Volunteer at Field Day',
        'cls': 'adult', 'reason': 'r', 'quote': 'not there'}]})
    _run(parsed, bad)
    assert '_check_quote_stats' not in parsed


def test_answer_budget_scales_with_row_count(_quote_on):
    small = {'summary': '', 'action_items': [], 'events': [
        {'title': 'One', 'date': None, 'child': 'Cody'}]}
    client = _Verdict()
    oneshot_digest.run_check(small, KIDS, '2026-09-01', client, 'm',
                             force_rubric=True)
    assert client.kwargs[0]['max_tokens'] == 2048

    fat = {'summary': '', 'action_items': [], 'events': [
        {'title': f'Row {i}', 'date': None, 'child': 'Cody'}
        for i in range(60)]}
    client = _Verdict()
    oneshot_digest.run_check(fat, KIDS, '2026-09-01', client, 'm',
                             force_rubric=True)
    assert client.kwargs[0]['max_tokens'] > 2048


def test_answer_budget_unchanged_with_the_quote_check_off():
    fat = {'summary': '', 'action_items': [], 'events': [
        {'title': f'Row {i}', 'date': None, 'child': 'Cody'}
        for i in range(60)]}
    client = _Verdict()
    oneshot_digest.run_check(fat, KIDS, '2026-09-01', client, 'm',
                             force_rubric=True)
    assert client.kwargs[0]['max_tokens'] == 1024
