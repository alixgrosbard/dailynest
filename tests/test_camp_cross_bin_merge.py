"""Monday-safe camp tidiness fix (2026-06-27).

FIX A — cross-bin same-source camp merge (event_consolidation). A single camp
email whose content spans today+tomorrow parses into rows in different date bins;
the same-DATE camp gate splits it and the camp shows twice. Relax the date gate
ONLY for same-gmail_id rows, keep the distinctive_conflict guard, gate on
CAMP_PREP_FOLD (default-OFF).

FIX B — cap the synthesized _why subtitle to one sentence (digest_sender render),
so an unfolded camp event can't render a wall of prose. Default-safe; reverts
under the existing LOGISTICS_FOLD_DISABLED kill switch.
"""
import os

import event_consolidation as ec
from digest_sender import DigestSender


def _camp_row(title, date, gmail_id, child='Bodie',
              sender='office@walden.campminder.com'):
    return {
        'title': title,
        'date': date,
        'start_time': date,
        'activity_type': 'camp',
        'source_email_id': gmail_id,
        'source_sender': sender,
        'child': child,
        'child_name': child,
        'description': title,
    }


# --- FIX A ----------------------------------------------------------------

def test_three_dated_events_one_newsletter_all_survive(monkeypatch):
    # RED-TEAM REPRO: three distinct DATED events from ONE camp newsletter (same
    # gmail_id) must each stay a separate dated row. None may be folded away.
    monkeypatch.setenv('CAMP_PREP_FOLD', '1')
    visiting = _camp_row('Visiting Day', '2026-07-10', 'news1')
    colorwar = _camp_row('Color War', '2026-07-15', 'news1')
    talent = _camp_row('Talent Show', '2026-07-17', 'news1')
    # No pair merges.
    assert ec._same_event(visiting, colorwar) is False
    assert ec._same_event(colorwar, talent) is False
    assert ec._same_event(visiting, talent) is False
    pd = {'events': [visiting, colorwar, talent], 'coming_up': []}
    assert ec.consolidate_event_lists(pd) == 0
    dates = sorted(r['date'] for r in pd['events'])
    assert dates == ['2026-07-10', '2026-07-15', '2026-07-17']


def test_dateless_logistics_folds_under_dated_event(monkeypatch):
    # A dateless "what to bring" row folds under the dated first-day event from the
    # same email; the survivor keeps the dated event's real date.
    monkeypatch.setenv('CAMP_PREP_FOLD', '1')
    first_day = _camp_row(
        'Camp Walden first day',
        '2026-06-25', 'msg1')
    first_day['description'] = ('Camp Walden first day is June 25. Buses load at '
                               '8am at the JCC lot and return by 4pm.')
    bring = _camp_row('What to bring to camp', '', 'msg1')
    bring['description'] = 'Pack a nut-free lunch, labeled water bottle, sunscreen.'
    assert ec._same_event(first_day, bring) is True
    pd = {'events': [first_day, bring], 'coming_up': []}
    removed = ec.consolidate_event_lists(pd)
    assert removed == 1
    assert len(pd['events']) == 1
    assert pd['events'][0]['date'] == '2026-06-25'


def test_dated_event_title_wins_base_over_longer_dateless_prep(monkeypatch):
    # The dated event keeps its title as the visible base even when a dateless prep
    # row has a longer title; the prep folds as a sub-line.
    monkeypatch.setenv('CAMP_PREP_FOLD', '1')
    first_day = _camp_row('First day of camp', '2026-06-29', 'msg1')
    bring = _camp_row('Pack a nut-free lunch and a labeled water bottle', '', 'msg1')
    pd = {'events': [first_day, bring], 'coming_up': []}
    assert ec.consolidate_event_lists(pd) == 1
    survivor = pd['events'][0]
    assert survivor['title'] == 'First day of camp'
    assert survivor['date'] == '2026-06-29'
    folded = ' '.join(survivor.get('_folded_lines') or [])
    assert 'Pack a nut-free lunch' in folded


def test_base_selection_unchanged_when_flag_off(monkeypatch):
    # Flag OFF: the dated+dateless rows don't even merge, so nothing folds (legacy).
    monkeypatch.delenv('CAMP_PREP_FOLD', raising=False)
    first_day = _camp_row('First day of camp', '2026-06-29', 'msg1')
    bring = _camp_row('Pack a nut-free lunch and a labeled water bottle', '', 'msg1')
    pd = {'events': [first_day, bring], 'coming_up': []}
    assert ec.consolidate_event_lists(pd) == 0
    assert {r['title'] for r in pd['events']} == {
        'First day of camp', 'Pack a nut-free lunch and a labeled water bottle'}


def test_two_distinct_dated_rows_same_email_never_merge(monkeypatch):
    # Two rows that BOTH carry distinct real dates never merge, even same-source.
    monkeypatch.setenv('CAMP_PREP_FOLD', '1')
    a = _camp_row('Camp Walden bus info', '2026-06-25', 'msg1')
    b = _camp_row('Camp Walden packing list', '2026-06-26', 'msg1')
    assert ec._same_event(a, b) is False


def test_different_email_camp_rows_stay_separate(monkeypatch):
    # Theme days / sessions arrive in DIFFERENT emails -> not same-source -> split.
    monkeypatch.setenv('CAMP_PREP_FOLD', '1')
    a = _camp_row('Camp Walden Tuesday theme day', '2026-06-25', 'msgA')
    b = _camp_row('Camp Walden Wednesday theme day', '2026-06-26', 'msgB')
    assert ec._same_event(a, b) is False
    pd = {'events': [a, b], 'coming_up': []}
    assert ec.consolidate_event_lists(pd) == 0
    assert len(pd['events']) == 2


def test_distinctive_conflict_still_splits_dateless_cross_bin(monkeypatch):
    # Cross-bin path (one dateless row), but a distinctive conflict (week 1 vs
    # week 2) -> the distinctive_conflict guard keeps them apart.
    monkeypatch.setenv('CAMP_PREP_FOLD', '1')
    a = _camp_row('Ramapo Camp Week 1 first day', '2026-06-25', 'msg9',
                  sender='office@ramapo.campminder.com')
    b = _camp_row('Ramapo Camp Week 2 packing list', '', 'msg9',
                  sender='office@ramapo.campminder.com')
    assert ec._same_event(a, b) is False


def test_flag_off_unchanged(monkeypatch):
    # Flag OFF: dateless + dated same-source camp rows do NOT merge (legacy).
    monkeypatch.delenv('CAMP_PREP_FOLD', raising=False)
    first_day = _camp_row('Camp Walden first day', '2026-06-25', 'msg1')
    bring = _camp_row('What to bring to camp', '', 'msg1')
    assert ec._same_event(first_day, bring) is False
    pd = {'events': [first_day, bring], 'coming_up': []}
    assert ec.consolidate_event_lists(pd) == 0
    assert len(pd['events']) == 2


def test_same_day_camp_merge_unaffected_by_flag(monkeypatch):
    # Same-camp same-day rows still merge regardless of CAMP_PREP_FOLD (legacy).
    monkeypatch.delenv('CAMP_PREP_FOLD', raising=False)
    monkeypatch.delenv('CONSOLIDATION_OVERMERGE_GUARD', raising=False)
    a = _camp_row("Bodie's first day", '2026-06-25', 'm1', child='Bodie')
    b = _camp_row("Lyla's first day", '2026-06-25', 'm2', child='Lyla')
    assert ec._same_event(a, b) is True


# --- FIX B ----------------------------------------------------------------

_WALL = (
    'Bus leaves at 8am from the JCC parking lot on Monday morning. '
    'Pack a nut-free lunch and a labeled water bottle for each day. '
    'Bring sunscreen already applied before drop-off. '
    'Wear closed-toe shoes for all camp activities.'
)


def test_long_why_capped_to_one_sentence_when_flag_on(monkeypatch):
    monkeypatch.setenv('CAMP_WHY_CAP_ENABLED', '1')
    html = DigestSender._v2_why_subtitle({'title': 'Camp Walden', '_why': _WALL})
    assert 'Bus leaves at 8am' in html
    assert 'Pack a nut-free lunch' not in html
    assert 'Wear closed-toe shoes' not in html


def test_long_why_uncapped_when_flag_off(monkeypatch):
    # Default-OFF: byte-identical to current prod (uncapped _why).
    monkeypatch.delenv('CAMP_WHY_CAP_ENABLED', raising=False)
    html = DigestSender._v2_why_subtitle({'title': 'Camp Walden', '_why': _WALL})
    assert 'Bus leaves at 8am' in html
    assert 'Pack a nut-free lunch' in html
    assert 'Wear closed-toe shoes' in html


def test_short_why_unchanged_with_flag_on(monkeypatch):
    monkeypatch.setenv('CAMP_WHY_CAP_ENABLED', '1')
    one = 'RSVP by Friday to reserve your camper a seat on the bus.'
    html = DigestSender._v2_why_subtitle({'title': 'Camp bus', '_why': one})
    assert 'RSVP by Friday to reserve your camper a seat on the bus.' in html
