"""DEFECT 2 (2026-07-28): drip 4 (day 14, receipt of value) rendered a stat
grid of raw numbers. The send gate (drip_scheduler) only guards digests_sent;
emails_processed and events_found are unguarded, so a low-signal inbox (the
co-parent whose spouse gets the school mail) could receive a grid of zeros on
the exact day the $240 card charge lands.

Fix (founder rule, Notion "Email drips" row 3): render the grid ONLY when
emails_processed >= 30 AND events_found >= 3. Below that, OMIT the grid
entirely — no filler like "a few emails", no softer wording; omission, not
substitution. The body must still stand up as a piece of writing without it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('SECRET_KEY', 'test')

from drip_emails import get_drip_email


class TestDrip4StatGridGate:
    ABOVE = {'digests_sent': 14, 'emails_processed': 210, 'events_found': 12,
             'action_items': 31}
    # Zero-signal co-parent inbox on charge day.
    ZERO = {'digests_sent': 14, 'emails_processed': 0, 'events_found': 0,
            'action_items': 0}
    # Just under both halves of the threshold.
    BELOW = {'digests_sent': 14, 'emails_processed': 29, 'events_found': 2,
             'action_items': 4}
    # Emails above but events below — must still omit (AND, not OR).
    HALF = {'digests_sent': 14, 'emails_processed': 120, 'events_found': 2,
            'action_items': 8}
    # Exactly at the threshold — inclusive, so the grid renders.
    AT = {'digests_sent': 14, 'emails_processed': 30, 'events_found': 3,
          'action_items': 5}

    def test_above_threshold_renders_grid(self):
        drip = get_drip_email(4, user_stats=self.ABOVE)
        assert 'scanned' in drip['html_body']
        assert '210' in drip['html_body']

    def test_exactly_at_threshold_renders_grid(self):
        # >= is inclusive: 30 emails and 3 events is enough.
        drip = get_drip_email(4, user_stats=self.AT)
        assert 'scanned' in drip['html_body']

    def test_zero_signal_renders_no_grid_and_no_zero_digits(self):
        drip = get_drip_email(4, user_stats=self.ZERO)
        html, text = drip['html_body'], drip['text_body']
        assert 'scanned' not in html
        assert 'scanned' not in text
        # No "0 emails scanned" style zero receipts.
        assert '0 emails' not in text
        assert '0 items' not in text
        assert '0 digests' not in text
        # No filler substitute — omission, not softer wording.
        for filler in ('a few', 'several', 'a handful', 'some emails'):
            assert filler not in html.lower(), filler
            assert filler not in text.lower(), filler

    def test_below_threshold_omits_grid(self):
        drip = get_drip_email(4, user_stats=self.BELOW)
        assert 'scanned' not in drip['html_body']
        assert 'scanned' not in drip['text_body']
        assert '29 emails' not in drip['text_body']

    def test_emails_above_but_events_below_still_omits_grid(self):
        # AND semantics: 120 emails but only 2 events -> no grid.
        drip = get_drip_email(4, user_stats=self.HALF)
        assert 'scanned' not in drip['html_body']
        assert 'scanned' not in drip['text_body']

    def test_body_still_stands_up_when_grid_omitted(self):
        # A coherent email without the grid: subject + sign-off + no dangling
        # promise of a tally that isn't shown.
        drip = get_drip_email(4, user_stats=self.ZERO)
        html, text = drip['html_body'], drip['text_body']
        assert drip['subject']
        assert 'DailyNest' in text
        assert 'Alix' in text
        assert "here's what we did together" not in text.lower()
        assert "here's what happened" not in html.lower()

    def test_missing_keys_treated_as_zero_omits_grid(self):
        # A stats dict missing the new keys must NOT render a grid.
        drip = get_drip_email(4, user_stats={'digests_sent': 14})
        assert 'scanned' not in drip['html_body']

    def test_none_stats_omits_grid(self):
        # Defensive: no stats at all -> no grid, no crash.
        drip = get_drip_email(4, user_stats=None)
        assert 'scanned' not in drip['html_body']
        assert drip['subject']
