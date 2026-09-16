"""The trial length must say the same thing everywhere.

Changed 14 -> 30 days on 2026-07-30 (founder). Python code calls
billing.trial_days_for_cohort, so it cannot drift. Static marketing and legal
pages carry the literal, and those are what actually went stale last time:
until 2026-07-16 the demo_funnel cohort was GRANTED 14 days against a promised
30 because a hand-copied conditional fell behind. This file is the same drift
guard by another means.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

# Every surface a customer or a court reads.
SURFACES = [
    'templates/landing.html',
    'templates/faq.html',
    'templates/for_parents.html',
    'templates/login.html',
    'templates/family_calendar.html',
    'templates/skylight.html',
    'templates/kids_schedule.html',
    'templates/class_chat.html',
    'templates/_signup_offer_line.html',
    'templates/sample_digest.html',
    'templates/terms.html',
    'templates/blog_post.html',
    'templates/billing/setup_required.html',
    # onboard/schedule.html carried this until the 2026-08-03 two-screen
    # split moved all trial/pricing copy onto onboard/plan.html.
    'templates/onboard/plan.html',
    # Added 2026-08-01 after a founder sweep ("double check it doesn't say
    # 14 days free anywhere") found 16 stale claims OUTSIDE the original
    # nine templates.
    'static/design-final-1.html',   # reachable at /static/... (Flask serves
    'static/design-final-2.html',   # /static/* directly, bypassing /v2's key)
    'README.md',                    # the product's own description
    'ads-strategy.md',              # copy that goes into live Google Ads
]

# Planning docs get the STALE check (a 14-day claim there would be copied
# into something live) but NOT the exact-number check: they legitimately
# propose promotional variants, e.g. growth-strategy.md's 60-day trial for
# a back-to-school bundle, which is a different offer, not a stale claim.
PLANNING_DOCS = [
    'growth-strategy.md',
    'social-strategy.md',
]

# Phrases that would state a trial length. Deliberately narrow: "the past 14
# days", "14-day cooldown" and similar are unrelated and must not trip this.
# Founder 2026-07-30: "You have to look for '2 weeks' in addition to '14 days'."
# A trial length can be stated in weeks as easily as days, and the first sweep
# only looked for days. Nothing was found stating the trial in weeks, but the
# pattern belongs in the guard so it cannot be introduced later.
STALE = re.compile(
    r'\b14[- ]day (?:free )?trial'
    r'|free (?:for )?14 days'
    r'|14 days free'
    r'|charge until day 14'
    r"|charged until (?:your )?14"
    r'|(?:two|2)[- ]weeks? (?:free )?trial'
    r'|(?:free )?trial (?:is |lasts )?(?:two|2) weeks'
    r'|free for (?:two|2) weeks'
    r'|(?:two|2) weeks free',
    re.I)


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


_JINJA_TAG = re.compile(r'\{%-?\s*(if|elif|else|endif)\b([^%]*?)-?%\}',
                        re.I)


def _legacy_plan_branch(src):
    """Return the rendered legacy branch of the two-mode plan template."""
    start = src.index('{% if signup_v2_on %}')
    depth = 1
    branch_start = None
    for match in _JINJA_TAG.finditer(src, start + len('{% if signup_v2_on %}')):
        kind = match.group(1).lower()
        if kind == 'if':
            depth += 1
        elif kind == 'endif':
            depth -= 1
            if depth == 0:
                if branch_start is None:
                    raise AssertionError('SIGNUP_V2 has no legacy else branch')
                return src[branch_start:match.start()]
        elif kind == 'else' and depth == 1:
            branch_start = match.end()
    raise AssertionError('unterminated SIGNUP_V2 branch')


def _trial_days():
    import billing
    return billing.trial_days_for_cohort(None)


def test_the_source_of_truth_is_thirty():
    assert _trial_days() == 30


def test_every_cohort_gets_the_same_length():
    """The cohort list survives for analytics, but it must no longer change the
    number: both campaigns promised 30 and everyone now gets 30."""
    import billing
    for cohort in (None, '', 'mothersday_2026', 'demo_funnel', 'unknown_cohort'):
        assert billing.trial_days_for_cohort(cohort) == 30, cohort


@pytest.mark.parametrize('rel', SURFACES + PLANNING_DOCS)
def test_no_surface_still_says_fourteen(rel):
    hit = STALE.search(_read(rel))
    assert hit is None, (
        '%s still states a 14-day trial (%r) while trial_days_for_cohort '
        'returns %d' % (rel, hit.group(0) if hit else '', _trial_days()))


@pytest.mark.parametrize('rel', SURFACES)
def test_any_stated_number_matches_the_source(rel):
    """Catches the inverse drift too: if the trial ever changes again, a page
    left saying 30 fails here rather than quietly lying."""
    days = _trial_days()
    src = _read(rel)
    for m in re.finditer(r'(\d+)[- ]day (?:free )?trial', src, re.I):
        assert int(m.group(1)) == days, (
            '%s says a %s-day trial but the source of truth is %d'
            % (rel, m.group(1), days))


class TestZeroDollarEmphasis:
    """Founder 2026-07-30: put the free month at the top of anywhere we list
    pricing. Reworded 2026-08-27 to "Pay nothing for 30 days" so the line
    matches the actual trial length, not a calendar month."""

    # The wording is per-surface because the CLAIM is per-surface.
    #
    # landing, pricing, and onboard/plan are pre-charge: 30 days really are
    # ahead of her.
    #
    # billing/setup_required is NOT: it is reached by someone who already
    # completed onboarding, already had her first briefing sent
    # (web_server.py:3109 fires it before the Stripe redirect), and is already
    # on a running trial clock that /billing/checkout pins Stripe to. On day 25
    # "pay nothing for 30 days" would be false. It says "$0 today" instead --
    # same rule, still the first number on the page, but a claim that holds for
    # everyone who actually sees it.
    PRICING_SURFACES = {
        'templates/landing.html': 'Pay nothing for 30 days',
        'templates/pricing.html': 'Pay nothing for 30 days',
        'templates/onboard/plan.html': 'Pay nothing for 30 days',
        'templates/billing/setup_required.html': 'You pay $0 today',
    }

    @pytest.mark.parametrize('rel', sorted(PRICING_SURFACES))
    def test_the_zero_line_is_present(self, rel):
        assert self.PRICING_SURFACES[rel] in _read(rel), \
            '%s lists pricing without the free-month line' % rel

    def test_setup_required_still_names_zero_dollars(self):
        """Mid-trial billing must keep a $0 claim that is true that day."""
        assert re.search(r'you pay \$0\b',
                         _read('templates/billing/setup_required.html'), re.I)

    def test_on_the_homepage_it_sits_above_the_price(self):
        src = _read('templates/landing.html')
        zero = src.index('Pay nothing for 30 days')
        price = src.index('id="lp-price-amount"')
        assert zero < price, (
            'the free-month line renders below the price; it is meant to be '
            'the first number a visitor sees')

    def test_on_onboarding_it_sits_above_the_cadence_choice(self):
        src = _legacy_plan_branch(_read('templates/onboard/plan.html'))
        zero = src.index('Pay nothing for 30 days')
        first_option = src.index('name="billing_cadence"')
        assert zero < first_option


def test_the_guard_would_catch_a_weeks_phrasing():
    """Meta-test. The 2026-07-30 gap was that the sweep looked only for days,
    so a page could have said "two weeks free trial" and passed. Prove the
    pattern now catches it, rather than trusting that it does."""
    for phrasing in ('2-week trial', 'two week free trial', 'free for two weeks',
                     '14-day free trial', '14 days free'):
        assert STALE.search(phrasing), 'guard misses %r' % phrasing


def test_the_guard_does_not_trip_on_unrelated_two_week_copy():
    """"Pause for 2 weeks" (vacation pause) and "an early dismissal mentioned
    in a thread from two weeks ago" (the about page story) are not trial
    claims. A guard that flags them gets switched off."""
    for benign in ('Pause for 2 weeks', 'a thread from two weeks ago',
                   'the past 14 days', '14-day cooldown',
                   "You've been on DailyNest for two weeks"):
        assert not STALE.search(benign), 'guard false-positives on %r' % benign
