"""When a title names a date, that date beats the one we inferred.

Founder spot check 2026-07-28, allisonrothbart: an item dated Thu Aug 13
whose own title read "Plan and pack pajamas for camper for Friday July 10th".
Its source was a "Special Events Calendar + Important Summer Dates" email
listing many dates at once, and the item was wired to the wrong one. With the
date its own words name, the item is in the past and drops out of the digest.

The title is verbatim from the sender. Our date is an inference over an email
full of dates. The sender wins.

Explicit calendar dates only. A weekday or a relative phrase is ambiguous and
does not out-rank an assigned date -- that is what the separate weekday
reconciler is for.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claude_parser as cp  # noqa: E402

C = cp._title_date_contradiction


class TestFounderAnchor:
    def test_pajama_item_is_redated_to_the_date_its_title_names(self):
        got, cue = C('Plan and pack pajamas for camper for Friday July 10th '
                     "(Jammin' in our Jammies dress-up day)", '2026-08-13')
        assert got == '2026-07-10'
        assert cue == 'md_name'

    def test_the_corrected_date_is_in_the_past_so_it_leaves_the_digest(self):
        # The whole point: with the right date this never reaches her.
        got, _ = C('Plan and pack pajamas for camper for Friday July 10th',
                   '2026-08-13')
        assert got < '2026-07-28'


class TestNearestYearNotNextOccurrence:
    """date_resolver rolls a bare month/day FORWARD to its next occurrence,
    which would have re-dated the pajama item to 2027-07-10: a worse
    hallucination than the one being fixed. Caught before shipping."""

    def test_recent_past_date_stays_in_the_current_year(self):
        assert C('Pack pajamas for July 10th', '2026-08-13')[0] == '2026-07-10'

    def test_forward_across_a_new_year_still_rolls_forward(self):
        assert C('Return Monday January 3', '2026-12-28')[0] == '2027-01-03'

    def test_backward_across_a_new_year(self):
        assert C('Deposit due December 20', '2027-01-05')[0] == '2026-12-20'


class TestAgreementIsLeftAlone:
    def test_matching_date_is_not_a_contradiction(self):
        assert C('Attend Camp Performance on August 14th',
                 '2026-08-14') == (None, '')

    def test_no_date_in_title(self):
        assert C('Camp Week 7 Ends', '2026-08-14') == (None, '')
        assert C('Wacky Tacky Day', '2026-08-13') == (None, '')


class TestAmbiguousCuesDoNotOutrankTheAssignedDate:
    def test_weekday_alone_is_ignored(self):
        assert C('Theme Day on Thursday', '2026-08-13') == (None, '')

    def test_relative_phrase_is_ignored(self):
        assert C('Dress-up day tomorrow', '2026-08-13') == (None, '')


class TestFailOpen:
    def test_empty_inputs(self):
        assert C('', '2026-08-13') == (None, '')
        assert C(None, '2026-08-13') == (None, '')
        assert C('July 10th', '') == (None, '')
        assert C('July 10th', None) == (None, '')

    def test_garbage_anchor_does_not_raise(self):
        assert C('July 10th', 'not-a-date') == (None, '')


class TestFlagAndWiring:
    def test_defaults_on(self, monkeypatch):
        monkeypatch.delenv('TEXT_DATE_AUTHORITY', raising=False)
        assert cp._text_date_authority_enabled() is True

    def test_kill_switch(self, monkeypatch):
        for off in ('0', 'false', 'no', 'off'):
            monkeypatch.setenv('TEXT_DATE_AUTHORITY', off)
            assert cp._text_date_authority_enabled() is False

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'claude_parser.py')).read()

    def test_reuses_the_existing_resolver_rather_than_new_matching(self):
        # Convergence Plan moratorium: reuse, do not add a rule.
        assert 'import date_resolver as _dr' in self._src()
        assert '_dr.resolve_reference(' in self._src()

    def test_records_what_it_changed(self):
        src = self._src()
        assert "'_date_corrected_from'" in src
        assert "'_date_authority'" in src

    def test_applies_to_events_and_actions(self):
        src = self._src()
        assert "('events', 'date')" in src
        assert "('action_items', 'deadline')" in src

    def test_is_fail_open(self):
        assert 'text date authority failed' in self._src()
