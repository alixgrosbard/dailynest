"""The onboarding step indicators must agree with the actual chain.

The chain is THREE screens: /onboard/children -> /onboard/schedule ->
/onboard/plan (the plan/payment step split out of the schedule screen
2026-08-03). `web_server.onboard_children_continue` redirects straight to
`onboard_schedule` (co-parent screen moved to post-payment, 2026-07-30), and
`onboard_schedule` now redirects to `onboard_plan` instead of ending the
funnel itself.

These assert on the template SOURCE rather than a rendered route: all three
screens are behind @login_required and the numbers are static text, so the
source is the thing that can drift. Any future step added or removed has to
touch this file, which is the point.
"""

import os
import re

TEMPLATES = os.path.join(os.path.dirname(__file__), '..', 'templates', 'onboard')

# The chain, in order. (template filename, 1-based position)
CHAIN = [('children.html', 1), ('schedule.html', 2), ('plan.html', 3)]


def _source(name):
    with open(os.path.join(TEMPLATES, name), encoding='utf-8') as f:
        return f.read()


def _step_indicator(name):
    m = re.search(r'<div class="step-indicator">(.*?)</div>', _source(name),
                  re.S)
    assert m, f'{name} has no step-indicator div'
    return m.group(1).strip()


def _position_and_total(label):
    """Pull (position, total) out of an 'N of M' style indicator."""
    m = re.search(r'(\d+)\s*of\s*(\d+)', label)
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


class TestChainCountIsConsistent:
    def test_every_chain_screen_claims_the_same_total(self):
        totals = {name: _position_and_total(_step_indicator(name))[1]
                  for name, _ in CHAIN}
        assert len(set(totals.values())) == 1, (
            f'chain screens disagree on the total: {totals}')

    def test_total_equals_the_number_of_chain_screens(self):
        for name, _ in CHAIN:
            _, total = _position_and_total(_step_indicator(name))
            assert total == len(CHAIN), (
                f'{name} claims {total} steps, chain has {len(CHAIN)}')

    def test_each_screen_claims_its_own_position(self):
        for name, expected_pos in CHAIN:
            pos, _ = _position_and_total(_step_indicator(name))
            assert pos == expected_pos, (
                f'{name} claims position {pos}, expected {expected_pos}')

    def test_no_step_number_is_skipped(self):
        positions = sorted(_position_and_total(_step_indicator(n))[0]
                           for n, _ in CHAIN)
        assert positions == list(range(1, len(CHAIN) + 1)), (
            f'step numbers are not contiguous: {positions}')

    def test_last_chain_screen_is_labelled_last(self):
        assert 'Last step' in _step_indicator(CHAIN[-1][0])


class TestOffChainScreen:
    """recipients.html is still reachable by deep link, so it keeps its
    indicator — but it must not claim a slot in the two-screen chain."""

    def test_recipients_claims_no_chain_position(self):
        pos, total = _position_and_total(_step_indicator('recipients.html'))
        assert pos is None and total is None, (
            'recipients.html is off-chain and must not claim "N of M"')

    def test_recipients_still_marked_optional(self):
        assert 'Optional' in _step_indicator('recipients.html')


class TestBackLinksFollowTheChain:
    def test_schedule_back_goes_to_the_kids_screen(self):
        src = _source('schedule.html')
        assert "url_for('onboard_children')" in src
        assert "url_for('onboard_recipients')" not in src, (
            'schedule.html Back must not send the parent to the off-chain '
            'co-parent screen')
