"""PILL_EVIDENCE_BAR retirement gate (spec §6, 2026-08-03).

The 238-row QA hand-read measured 71.4% of 'inferred' pills CORRECT, so the
blanket inferred=>pill-less demotion is un-shippable (labels are rescue
credentials now — stripping them fleet-wide is a visibility regression). The
narrow replacement for the same founder policy is ADULT_GUESS_UNLABEL.

Because the retirement is founder-visible (her 2026-07-08 policy), it is NOT
a hard delete: it is keyed to the replacement flag's effective state, so the
OFF state (prod today) is byte-identical and the blanket bar only goes inert
when the replacement actually arms. The :9182 shadow counter keeps firing in
every state — the instrument that produced the 71.4% number stays.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import digest_sender as ds


FLAGS = ('PILL_EVIDENCE_BAR', 'UNKNOWN_PILLLESS_ENFORCED',
         'BLANK_ATTRIBUTION_ENABLED', 'PROGRAM_PREFIX_ENABLED',
         'ADULT_GUESS_UNLABEL', 'JUDGE_RELEVANCE_RAILS_ENABLED')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)
    yield


def _bar_chain_on(monkeypatch):
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    monkeypatch.setenv('BLANK_ATTRIBUTION_ENABLED', '1')
    monkeypatch.setenv('UNKNOWN_PILLLESS_ENFORCED', '1')
    monkeypatch.setenv('PILL_EVIDENCE_BAR', '1')


def test_not_retired_by_default():
    assert ds._pill_evidence_bar_retired() is False


def test_not_retired_when_replacement_flag_set_without_rails(monkeypatch):
    # ADULT_GUESS_UNLABEL is chained to the rails; ineffective = not retired.
    monkeypatch.setenv('ADULT_GUESS_UNLABEL', '1')
    assert ds._pill_evidence_bar_retired() is False


def test_retired_when_replacement_armed(monkeypatch):
    monkeypatch.setenv('ADULT_GUESS_UNLABEL', '1')
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')
    assert ds._pill_evidence_bar_retired() is True


def test_off_state_bar_behavior_unchanged(monkeypatch):
    # Prod today: replacement dark -> the bar behaves exactly as before.
    _bar_chain_on(monkeypatch)
    assert ds._pill_evidence_bar_enabled() is True


def test_armed_replacement_makes_the_blanket_bar_inert(monkeypatch):
    _bar_chain_on(monkeypatch)
    monkeypatch.setenv('ADULT_GUESS_UNLABEL', '1')
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')
    assert ds._pill_evidence_bar_enabled() is False


def test_shadow_counter_keeps_firing_when_retired(monkeypatch):
    """The instrument stays: with the bar retired (env even set), a rendered
    inferred kid pill still logs the would-demote quality event."""
    _bar_chain_on(monkeypatch)
    monkeypatch.setenv('ADULT_GUESS_UNLABEL', '1')
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')

    events = []

    class _DB:
        def log_quality_event(self, **kw):
            events.append(kw)

    sender = ds.DigestSender.__new__(ds.DigestSender)
    sender.db = _DB()
    sender.user_id = 'u1'
    item = {'child': 'Eddie', '_attribution_evidence': 'inferred',
            'source_sender': 'news@example.org'}
    label, title = sender._v2_resolve_pill(item, 'Yogalates')
    # Retired: the pill is NOT demoted...
    assert label == 'Eddie'
    # ...and the would-demote instrument still recorded the decision.
    assert any(e.get('detail') == 'would-demote:inferred' for e in events)
