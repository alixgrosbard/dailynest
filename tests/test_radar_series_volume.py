"""Tests for the universal series/volume rule (#2, founder 2026-06-21).

Rule: "does each item carry a distinct action for its date?" YES -> keep the row
standalone; NO -> compress. Applied at the facet level: (A) de-boilerplate —
drop facets that recur across sibling rows and carry no action/datum; (B)
actionable-first ordering so the per-row cap surfaces the action items. Keyed on
the structural action test, NOT on "camp"/"theme" — generalization tests use a
school spirit week and a weekly game schedule.
"""

import radar_brief as B


def _rows(*facetlists):
    # each facetlist -> a row whose item carries those facet texts
    out = []
    for i, fl in enumerate(facetlists):
        out.append({'item': {'title': f'Row {i}',
                             'facets': [{'text': t} for t in fl]}})
    return out


def _texts(row):
    return row['facet_texts']


class TestActionTest:
    def test_action_vs_reference(self):
        assert B._carries_action('Wear red, white & blue')
        assert B._carries_action('Submit the bus form')
        assert B._carries_action('Bring a packed lunch')
        assert not B._carries_action(
            'Further descriptions are in the weekly newsletter')
        assert not B._carries_action('2026 Parent Guide')


class TestDeBoilerplate:
    def test_repeated_actionless_no_digit_line_is_dropped(self):
        # the camp case: the same "see the newsletter" line on every theme day.
        rows = _rows(
            ['Wear red white and blue', 'See the weekly newsletter for details'],
            ['Wear your favorite team jersey', 'See the weekly newsletter for details'],
            ['Wear wacky clothes', 'See the weekly newsletter for details'],
        )
        B._dedup_facets_against_rows(rows)
        for r in rows:
            assert 'See the weekly newsletter for details' not in _texts(r)
        # the per-day ACTION survives on each
        assert any('red white' in t for t in _texts(rows[0]))
        assert any('jersey' in t for t in _texts(rows[1]))

    def test_repeated_fact_with_digits_is_kept(self):
        # a shared ADDRESS/TIME (has digits) is a fact, not boilerplate -> kept.
        rows = _rows(
            ['At 600 Saddle River Road'],
            ['At 600 Saddle River Road'],
            ['At 600 Saddle River Road'],
        )
        B._dedup_facets_against_rows(rows)
        assert all('600 Saddle River Road' in ' '.join(_texts(r)) for r in rows)

    def test_repeated_action_is_kept(self):
        # a recurring ACTION (carries an action) is never suppressed.
        rows = _rows(['Bring a water bottle'], ['Bring a water bottle'],
                     ['Bring a water bottle'])
        B._dedup_facets_against_rows(rows)
        assert all('water bottle' in ' '.join(_texts(r)) for r in rows)

    def test_unique_actionless_line_is_kept(self):
        # only REPEATED action-less lines are boilerplate; a one-off is kept.
        rows = _rows(['A unique informational note'], ['Something else'])
        B._dedup_facets_against_rows(rows)
        assert 'A unique informational note' in _texts(rows[0])


class TestActionableFirstOrdering:
    def test_action_items_sort_before_reference(self):
        rows = _rows([
            '2026 Parent Guide',
            'Submit the medical form',
            'Camp handbook overview',
            'Pack a labeled backpack',
        ])
        B._dedup_facets_against_rows(rows)
        out = _texts(rows[0])
        # the two action lines come first, in stable order
        assert out[0].startswith('Submit') and out[1].startswith('Pack')
        # reference lines after
        assert out[2:] == ['2026 Parent Guide', 'Camp handbook overview']


class TestGeneralizesBeyondCamp:
    def test_school_spirit_week_keeps_each_days_action(self):
        rows = _rows(
            ['Wear pajamas', 'Posted on the school portal'],
            ['Wear school colors', 'Posted on the school portal'],
            ['Crazy hair day — style your hair', 'Posted on the school portal'],
        )
        B._dedup_facets_against_rows(rows)
        # the repeated portal-reference line is gone, each spirit action stays
        for r in rows:
            assert 'Posted on the school portal' not in _texts(r)
        assert any('pajamas' in t for t in _texts(rows[0]))
        assert any('school colors' in t for t in _texts(rows[1]))
