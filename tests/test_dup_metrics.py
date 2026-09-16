"""dup_metrics — the DEDUP_CROSS_DATE_GUARD flip condition, measurable in
BOTH directions (september_class_audit.compute_dup_metrics, 2026-07-30).

Before this block the audit could show "did the grid days come back" but was
blind to the guard's residual risk: a near-date twin whose both dates read
as grounded (date_in_source's relative-token path) makes the guard ABSTAIN,
so a possibly wrong-dated duplicate survives to the digest. The census
counts surviving same-email similar-title pairs — with the parser's OWN
Strategy-1 comparator, imported, never reimplemented — bucketed same-date /
cross-date / undated. cross_date_pairs is the number a guard flip must not
silently inflate.

Also pinned: the comparator extraction (_dedup_normalize_title /
_dedup_titles_similar moved from closures to module level) changed NO
behavior — the audit and the dedup literally share one implementation.

No flag on any of this: it is the measurement instrument (admin-only,
read-only, deterministic, no model calls).
"""
import datetime
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import claude_parser
import september_class_audit as sca
from claude_parser import (ClaudeParser, _dedup_normalize_title,
                           _dedup_titles_similar)
from tests.phasein_fixture import MODEL_RESPONSE, SPECIMEN_EMAIL
# Reusing the existing offline audit harness (fixtures import by name).
from tests.test_september_class_audit import _run, real_db  # noqa: F401

GUARD = 'DEDUP_CROSS_DATE_GUARD'


# ---------------------------------------------------------------------------
# the extracted comparator IS the dedup's comparator (no drift possible)
# ---------------------------------------------------------------------------

def test_extracted_normalize_behavior_unchanged():
    # The exact transformations the old closure applied, pinned.
    assert _dedup_normalize_title('Pre-K Transition — Group A (8:45–10:00am)') \
        == 'pre k transition a 8 45 10 00am'
    assert _dedup_normalize_title('3B -- Library Day') == 'library day'
    assert _dedup_normalize_title('Grade 5 Field Trip!') == '5 field trip'
    assert _dedup_normalize_title('') == ''


def test_extracted_similarity_behavior_unchanged():
    n = _dedup_normalize_title
    # substring
    assert _dedup_titles_similar(n('Spring Concert'), n('Spring Concert'))
    # >= 60% overlap of the shorter word set
    assert _dedup_titles_similar(
        n('Kindergarten Phase-In - Group A'),
        n('Kindergarten Phase-In - Group B'))
    # under the floor
    assert not _dedup_titles_similar(n('Picture Day'), n('Spring Concert'))
    # Original-closure quirk preserved VERBATIM: '' is a substring of
    # everything, so an empty normalized title matches anything. The
    # extraction's contract is behavior-unchanged, quirks included.
    assert _dedup_titles_similar('', n('Picture Day'))


def test_census_counts_exactly_what_strategy_one_would_match():
    """Parity: a pair the census counts is a pair Strategy 1 (guard off)
    merges, and a pair it ignores survives dedup as two rows."""
    twin = [
        {'title': 'Kindergarten Phase-In - Group A', 'date': '2026-09-10',
         'gmail_id': 'm'},
        {'title': 'Kindergarten Phase-In - Group B', 'date': '2026-09-11',
         'gmail_id': 'm'},
    ]
    distinct = [
        {'title': 'Picture Day', 'date': '2026-09-10', 'gmail_id': 'm'},
        {'title': 'Spring Concert', 'date': '2026-09-11', 'gmail_id': 'm'},
    ]
    p = ClaudeParser.__new__(ClaudeParser)
    p.timezone = 'America/New_York'
    os.environ.pop(GUARD, None)
    assert sca.compute_dup_metrics(twin)['cross_date_pairs'] == 1
    assert len(p._dedupe_events([dict(e) for e in twin])) == 1
    assert sca.compute_dup_metrics(distinct)['cross_date_pairs'] == 0
    assert len(p._dedupe_events([dict(e) for e in distinct])) == 2


# ---------------------------------------------------------------------------
# compute_dup_metrics — pure unit behavior
# ---------------------------------------------------------------------------

def test_buckets_same_cross_undated():
    evs = [
        {'title': 'Soccer Practice', 'date': '2026-09-10', 'gmail_id': 'm'},
        {'title': 'Soccer Practice!', 'date': '2026-09-10', 'gmail_id': 'm'},
        {'title': 'Soccer Practice (bring cleats)', 'date': '2026-09-12',
         'gmail_id': 'm'},
        {'title': 'Soccer Practice signup', 'date': None, 'gmail_id': 'm'},
    ]
    m = sca.compute_dup_metrics(evs)
    assert m['events_counted'] == 4
    assert m['emails_with_pairs'] == 1
    assert m['same_date_pairs'] == 1     # the 09-10 twins
    assert m['cross_date_pairs'] == 2    # each 09-10 row vs the 09-12 row
    assert m['undated_pairs'] == 3       # the dateless row vs each dated one
    per = m['per_email']['m']
    assert per['events'] == 4
    assert {e['bucket'] for e in per['examples']} == {
        'same_date_pairs', 'cross_date_pairs', 'undated_pairs'}


def test_cross_email_pairs_never_counted():
    evs = [
        {'title': 'Spring Concert', 'date': '2026-09-10', 'gmail_id': 'a'},
        {'title': 'Spring Concert', 'date': '2026-09-12', 'gmail_id': 'b'},
    ]
    m = sca.compute_dup_metrics(evs)
    assert m['same_date_pairs'] == 0
    assert m['cross_date_pairs'] == 0
    assert m['emails_with_pairs'] == 0


def test_empty_and_malformed_input_is_calm():
    assert sca.compute_dup_metrics([])['events_counted'] == 0
    assert sca.compute_dup_metrics(None)['events_counted'] == 0
    m = sca.compute_dup_metrics([None, 'junk', {'title': 'x'}])
    assert m['events_counted'] == 1
    assert m['emails_with_pairs'] == 0


def test_examples_are_bounded():
    evs = [{'title': 'Camp Update', 'date': f'2026-09-{d:02d}',
            'gmail_id': 'm'} for d in range(1, 10)]
    m = sca.compute_dup_metrics(evs)
    assert m['cross_date_pairs'] == 36   # C(9,2) — all similar, all differ
    assert len(m['per_email']['m']['examples']) == 5


# ---------------------------------------------------------------------------
# both directions of the guard flip, measured
# ---------------------------------------------------------------------------

def _near_date_twin():
    """The guard's residual-risk shape: one email, two similar-title rows on
    different dates, BOTH dates grounded in the email's own text — the guard
    abstains, so both survive. If one of those dates is actually wrong, this
    is a wrong-dated duplicate reaching the digest; cross_date_pairs is
    where it must show up."""
    d1 = (datetime.date.today() + datetime.timedelta(days=10)).isoformat()
    d2 = (datetime.date.today() + datetime.timedelta(days=11)).isoformat()
    events = [
        {'title': 'Kindergarten Phase-In - Group A', 'date': d1,
         'gmail_id': 'm-twin', 'child': 'Family'},
        {'title': 'Kindergarten Phase-In - Group B', 'date': d2,
         'gmail_id': 'm-twin', 'child': 'Family'},
    ]
    email = {
        'id': 'm-twin',
        'sender': 'Lower School Office <office@school.org>',
        'subject': 'Kindergarten phase-in schedule',
        'body': f'Group A: {d1}\nGroup B: {d2}\n',
        'date': datetime.date.today().isoformat(),
    }
    return events, email


def test_guard_off_twin_merges_and_census_shows_none(monkeypatch):
    monkeypatch.delenv(GUARD, raising=False)
    events, email = _near_date_twin()
    p = ClaudeParser.__new__(ClaudeParser)
    p.timezone = 'America/New_York'
    out = p._dedupe_events([dict(e) for e in events], [email])
    assert len(out) == 1                     # today's merge (one day LOST)
    m = sca.compute_dup_metrics(out)
    assert m['cross_date_pairs'] == 0


def test_guard_on_surviving_twin_lands_in_cross_date_pairs(monkeypatch):
    """The flip's residual risk is VISIBLE: guard ON, both grounded rows
    survive, and the census reports exactly one cross-date near-pair."""
    monkeypatch.setenv(GUARD, '1')
    events, email = _near_date_twin()
    p = ClaudeParser.__new__(ClaudeParser)
    p.timezone = 'America/New_York'
    out = p._dedupe_events([dict(e) for e in events], [email])
    assert len(out) == 2                     # guard abstained
    m = sca.compute_dup_metrics(out)
    assert m['cross_date_pairs'] == 1
    assert m['same_date_pairs'] == 0
    ex = m['per_email']['m-twin']['examples'][0]
    assert ex['bucket'] == 'cross_date_pairs'
    assert sorted(ex['titles']) == ['Kindergarten Phase-In - Group A',
                                    'Kindergarten Phase-In - Group B']


# ---------------------------------------------------------------------------
# the 13-row founder specimen through the canonical parse path (guard OFF)
# ---------------------------------------------------------------------------

class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _parse_specimen():
    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            if 'EMAILS TO ANALYZE' not in prompt:
                return _FakeResp()
            return _FakeResp(MODEL_RESPONSE)

    parser = ClaudeParser(
        user_name='Alix', known_children=[{'name': 'Lucie'}],
        user_email='alixgrosbard@gmail.com', timezone='America/New_York')
    parser.as_of_date = min(
        event['date'][:10] for event in MODEL_RESPONSE['events'])
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    return parser.parse_emails([dict(SPECIMEN_EMAIL)])


def test_specimen_guard_off_census_shows_the_collapse(monkeypatch):
    """Guard OFF on the 13-row specimen: the date-blind merge already ATE
    the near-twins (13 -> 6 survivors), so the census reads low — few
    survivors, no same-date pairs, two residual cross-date lunch-row pairs.
    This is the OFF-side baseline the guard flip gets compared against."""
    for flag in (GUARD, 'PHASE_IN_GROUP_SCOPE', 'PHASE_IN_DAY_COLLAPSE'):
        monkeypatch.delenv(flag, raising=False)
    out = _parse_specimen()
    m = sca.compute_dup_metrics(out['events'])
    assert m['events_counted'] == 6
    assert m['emails_with_pairs'] == 1
    assert m['same_date_pairs'] == 0
    assert m['cross_date_pairs'] == 2
    assert m['undated_pairs'] == 0


# ---------------------------------------------------------------------------
# payload integration — the audit result carries the census + the flag echo
# ---------------------------------------------------------------------------

def test_audit_payload_carries_dup_metrics_and_flag_echo(real_db, tmp_path,
                                                         monkeypatch):
    monkeypatch.delenv(GUARD, raising=False)
    result = _run(real_db, tmp_path)
    dm = result['dup_metrics']
    assert isinstance(dm, dict)
    for key in ('events_counted', 'emails_with_pairs', 'same_date_pairs',
                'cross_date_pairs', 'undated_pairs', 'per_email'):
        assert key in dm
    assert result['flags']['dedup_cross_date_guard'] is False


def test_flag_echo_tracks_env_at_run_time(real_db, tmp_path, monkeypatch):
    monkeypatch.setenv(GUARD, '1')
    result = _run(real_db, tmp_path)
    assert result['flags']['dedup_cross_date_guard'] is True
