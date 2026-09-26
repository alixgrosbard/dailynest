"""WRONG_HIDE_AUDIT — the first instrument that measures what we MISS.

Every other quality surface asks "is something wrong in the letter."
This asks the opposite: of the rows we LEFT OUT, how many did a kid
actually need. In this system a miss is almost always a hide, so the
hidden pile is where the answer lives.

The properties that matter are the honesty ones: consent is a hard
boundary, a malformed answer can never flatter our score, the sample
never claims to be the pile, and the report says out loud that it
measures recorded hides only.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wrong_hide_audit as wha
import measurement_consent


KIDS = [{'name': 'Lucie', 'grade': 'Pre-K', 'school': 'ECFS'},
        {'name': 'Jack', 'grade': '1', 'school': 'ECFS'}]


def _pile():
    return {
        'events': [
            {'id': 'e1', 'title': 'Kindergarten Welcome Picnic',
             'child': '', 'date': '2026-09-08',
             'hidden_reason': 'judge_relevance',
             'description': 'Sheep Meadow, 5-6:30pm',
             'source_subject': 'Dear Pre-K and Kindergarten Families'},
            {'id': 'e2', 'title': 'Kalahari Water Park 30% off',
             'child': '', 'date': '2026-09-10',
             'hidden_reason': 'marketing_sender',
             'description': '', 'source_subject': 'Save big this fall'},
            {'id': 'e3', 'title': '5th Grade Celebration',
             'child': 'Jack', 'date': '2026-09-12',
             'hidden_reason': 'grade_mismatch',
             'description': '', 'source_subject': 'Grade 5 families only'},
        ],
        'actions': [
            {'id': 'a1', 'task': 'Submit Lucie physical form',
             'child': 'Lucie', 'deadline': '2026-09-01',
             'hidden_reason': 'judge_relevance',
             'description': 'Due before first day',
             'source_subject': 'ECFS health forms due'},
        ],
    }


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    monkeypatch.delenv('WRONG_HIDE_AUDIT_ENABLED', raising=False)
    monkeypatch.delenv('WRONG_HIDE_AUDIT_ACCOUNTS', raising=False)


# ---- flag + consent ----

def test_flag_default_off():
    assert wha.audit_enabled() is False


def test_consent_boundary_is_shared_not_reimplemented():
    """One definition of who consented, imported by name — the audit and
    the weekly number must never drift on the boundary."""
    assert wha.CONSENTED_ACCOUNTS is measurement_consent.CONSENTED_ACCOUNTS


def test_default_scope_is_exactly_the_consented_set():
    allowed, refused = wha.accounts_for(env_value='')
    assert set(allowed) == {
        e.lower() for e in measurement_consent.CONSENTED_ACCOUNTS}
    assert refused == []


def test_env_may_only_narrow():
    allowed, refused = wha.accounts_for(env_value='alixgrosbard@gmail.com')
    assert allowed == ['alixgrosbard@gmail.com']
    assert refused == []


def test_unconsented_address_is_refused_and_named():
    """Never silently included, never silently dropped."""
    allowed, refused = wha.accounts_for(
        env_value='alixgrosbard@gmail.com, stranger@example.com')
    assert allowed == ['alixgrosbard@gmail.com']
    assert refused == ['stranger@example.com']


# ---- sampling ----

def test_sample_is_stratified_so_a_loud_reason_cannot_crowd_others():
    pile = {'events': [
        {'id': f'j{i}', 'title': f'Judge row {i}', 'hidden_reason':
         'judge_relevance'} for i in range(30)
    ] + [{'id': 'g1', 'title': 'Grade row', 'hidden_reason':
          'grade_mismatch'}], 'actions': []}
    sampled, stats = wha.sample_hidden(pile, per_reason=3, total_cap=10)
    reasons = {s['reason'] for s in sampled}
    assert 'grade_mismatch' in reasons
    assert sum(1 for s in sampled if s['reason'] == 'judge_relevance') <= 3
    assert stats['total_hidden'] == 31


def test_stats_report_the_pile_not_the_sample():
    """'We audited 40 of 173' — never imply the sample is everything."""
    pile = {'events': [{'id': str(i), 'title': f'Row {i}',
                        'hidden_reason': 'judge_relevance'}
                       for i in range(50)], 'actions': []}
    sampled, stats = wha.sample_hidden(pile, per_reason=5, total_cap=5)
    assert len(sampled) == 5
    assert stats['sampled'] == 5
    assert stats['total_hidden'] == 50


def test_sampling_is_deterministic():
    a, _ = wha.sample_hidden(_pile())
    b, _ = wha.sample_hidden(_pile())
    assert [x['id'] for x in a] == [x['id'] for x in b]


def test_untitled_rows_are_skipped():
    sampled, stats = wha.sample_hidden(
        {'events': [{'id': 'x', 'title': '  ', 'hidden_reason': 'j'}],
         'actions': []})
    assert sampled == [] and stats['total_hidden'] == 0


# ---- the prompt ----

def test_prompt_never_reveals_why_we_hid_it():
    """The hide reason IS the reasoning under test — handing it over
    invites the model to ratify it."""
    rows, _ = wha.sample_hidden(_pile())
    prompt = wha.build_audit_prompt(rows, KIDS, '2026-08-27')
    assert 'judge_relevance' not in prompt
    assert 'grade_mismatch' not in prompt
    assert 'marketing_sender' not in prompt


def test_prompt_carries_roster_and_the_senders_words():
    rows, _ = wha.sample_hidden(_pile())
    prompt = wha.build_audit_prompt(rows, KIDS, '2026-08-27')
    assert 'Lucie — grade Pre-K — school ECFS' in prompt
    assert 'Dear Pre-K and Kindergarten Families' in prompt
    assert 'unclear' in prompt


# ---- parsing: a bad answer must never flatter the score ----

def _verdict_json(pairs):
    return json.dumps({'verdicts': [
        {'idx': i, 'verdict': v, 'why': 'x', 'quote': q}
        for i, (v, q) in enumerate(pairs)]})


def test_unknown_verdict_becomes_unclear_never_rightly_hidden():
    rows, _ = wha.sample_hidden(_pile())
    text = json.dumps({'verdicts': [
        {'idx': 0, 'verdict': 'looks_fine_to_me'}]})
    out = wha.parse_audit_response(text, rows)
    assert out[0]['verdict'] == 'unclear'


def test_missing_verdict_becomes_unclear():
    rows, _ = wha.sample_hidden(_pile())
    out = wha.parse_audit_response('{"verdicts": []}', rows)
    assert {r['verdict'] for r in out} == {'unclear'}
    assert len(out) == len(rows)


def test_unparseable_response_is_all_unclear_not_all_clean():
    rows, _ = wha.sample_hidden(_pile())
    out = wha.parse_audit_response('the model said something else', rows)
    assert all(r['verdict'] == 'unclear' for r in out)


def test_quote_backing_is_recorded_but_never_discards_the_finding():
    """An unverified wrongly_hidden claim is kept — dropping it would
    flatter our own number. It is counted apart instead."""
    rows = [{'kind': 'event', 'id': 'e1', 'title': 'Welcome Picnic',
             'child': '', 'date': '', 'reason': 'judge_relevance',
             'description': '', 'source_subject': 'Dear Pre-K Families'}]
    real = wha.parse_audit_response(
        _verdict_json([('wrongly_hidden', 'Dear Pre-K Families')]), rows)
    assert real[0]['verdict'] == 'wrongly_hidden'
    assert real[0]['quote_supported'] is True

    fake = wha.parse_audit_response(
        _verdict_json([('wrongly_hidden', 'this is clearly for Jack')]), rows)
    assert fake[0]['verdict'] == 'wrongly_hidden'   # kept
    assert fake[0]['quote_supported'] is False      # but flagged


# ---- the number ----

def test_rate_counts_only_decided_rows():
    verdicts = [
        {'verdict': 'wrongly_hidden', 'reason': 'judge_relevance',
         'quote_supported': True},
        {'verdict': 'rightly_hidden', 'reason': 'marketing_sender'},
        {'verdict': 'rightly_hidden', 'reason': 'marketing_sender'},
        {'verdict': 'unclear', 'reason': 'judge_relevance'},
    ]
    s = wha.summarize(verdicts, {'sampled': 4, 'total_hidden': 173})
    assert s['judged'] == 3                      # unclear excluded
    assert s['wrong_hide_rate'] == pytest.approx(1 / 3)
    assert s['counts']['unclear'] == 1
    assert s['total_hidden'] == 173


def test_rate_is_none_not_zero_when_nothing_was_decided():
    """A run that decided nothing must not read as a perfect score."""
    s = wha.summarize([{'verdict': 'unclear', 'reason': 'x'}], {})
    assert s['wrong_hide_rate'] is None
    assert s['judged'] == 0


def test_quote_backed_rate_reported_alongside_the_headline():
    verdicts = [
        {'verdict': 'wrongly_hidden', 'reason': 'j', 'quote_supported': True},
        {'verdict': 'wrongly_hidden', 'reason': 'j', 'quote_supported': False},
        {'verdict': 'rightly_hidden', 'reason': 'j'},
    ]
    s = wha.summarize(verdicts, {})
    assert s['wrong_hide_rate'] == pytest.approx(2 / 3)
    assert s['wrong_hide_rate_quote_backed'] == pytest.approx(1 / 3)
    assert s['wrongly_hidden_unbacked'] == 1


def test_summary_says_out_loud_what_it_cannot_see():
    """A row the writer never minted leaves no trace to sample. The
    number is a FLOOR on our miss rate, never the whole of it."""
    s = wha.summarize([], {})
    assert s['recorded_hides_only'] is True


def test_per_reason_breakdown_survives_to_the_report():
    verdicts = [
        {'verdict': 'wrongly_hidden', 'reason': 'grade_mismatch',
         'quote_supported': True},
        {'verdict': 'rightly_hidden', 'reason': 'marketing_sender'},
    ]
    s = wha.summarize(verdicts, {})
    assert s['by_reason']['grade_mismatch']['wrongly_hidden'] == 1
    assert s['by_reason']['marketing_sender']['rightly_hidden'] == 1
