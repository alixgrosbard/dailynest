"""Founder-flagged defects fixed 2026-07-29/30.

Each was found in the dashboard audit and homepage review, logged, and left
unfixed at the time. Grouped here because they share one shape: a surface
telling a customer something the code does not do.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _no_comments(text):
    """Strip Jinja, HTML and Python comments.

    Three times in one session a guard passed or failed by matching the COMMENT
    that explained a removal rather than the code. A test that can be satisfied
    by its own changelog is not a test.
    """
    text = re.sub(r'\{#.*?#\}', '', text, flags=re.S)
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    text = re.sub(r'(?m)^\s*#.*$', '', text)
    return text


ROW_ANCHOR = '#sms-optin" class="home4-row"'


class TestTextingFollowsTheChannel:
    """Texting is open to EVERY customer (2026-07-30, founder), matching the
    dashboard opt-in card. Every surface that still offers it asks the same
    question first: is the channel live. Gating on a cohort was wrong, since
    sms_moments.user_in_pilot has returned True for everyone since the 07-18
    open beta. Ungating entirely would be worse: it promises texts nobody
    receives when SMS_ENABLED is off, which is the 2026-07-13 defect where
    opting in produced a welcome text and then silence.

    2026-08-03: the onboarding opt-in card was cut from onboarding entirely
    (two-screen split). It is not lost, just relocated -- it already has a
    full opt-in card on the live dashboard (home_v4_kids.html), reachable
    post-signup once there is more trust. See TestOnboardingHasNoTextingCard
    below for the guard that it stays gone.
    """

    def test_dashboard_row_and_blurb_follow_the_channel(self):
        html = _read('templates/home_v4.html')
        blurb = html.index('home4-smsblurb"')
        assert '{% if sms_channel_live %}' in html[:blurb], \
            'the texting blurb does not follow the channel flag'
        row = html.index(ROW_ANCHOR)
        assert '{% if sms_channel_live %}' in html[:row], \
            'the texting row does not follow the channel flag'

    @pytest.mark.parametrize('marker', ["render_template('home_v4.html'"])
    def test_route_actually_supplies_the_flag(self, marker):
        """Gating on a variable a route never passes renders the block never,
        which is a different bug wearing the same clothes."""
        src = _read('web_server.py')
        i = src.index(marker)
        assert 'sms_channel_live=' in src[i:i + 2200], \
            'gated on sms_channel_live but %s does not pass it' % marker

    def test_the_stale_beta_photo_claim_is_gone(self):
        assert 'Sending photos of flyers is in beta' not in _read('templates/home_v4.html')


class TestOnboardingHasNoTextingCard:
    """The SMS opt-in card left onboarding entirely 2026-08-03 (split into
    /onboard/schedule + /onboard/plan). Home_v4_kids.html already offers the
    same opt-in post-signup, so nothing was lost, just relocated to a moment
    with more trust."""

    def test_neither_onboarding_screen_offers_texting(self):
        for tpl in ('templates/onboard/schedule.html', 'templates/onboard/plan.html'):
            src = _read(tpl)
            # No opt-in form on either screen, in either signup flow.
            assert 'sms_beta_optin' not in src, tpl
            assert 'sms_beta_phone' not in src, tpl
            # The SIGNUP_V2 last step (2026-09-02) carries a one-line
            # "texting is included, set it up next" note and no form; the
            # opt-in itself lives on /welcome. The legacy screen stays bare.
            if '{% if signup_v2_on %}' in src:
                src = src[src.index('\n{% else %}\n'):]
            assert 'sms_channel_live' not in src, tpl

    def test_neither_route_passes_the_flag(self):
        src = _read('web_server.py')
        for fn in ('def onboard_schedule():', 'def onboard_plan():'):
            i = src.index(fn)
            # Bounded to a generous window rather than the next `def`, since
            # onboard_plan is a long function; sms_channel_live is nowhere in
            # either one regardless.
            assert 'sms_channel_live' not in src[i:i + 6000], fn


class TestTestDigestPromiseIsKeepable:
    def test_it_no_longer_promises_the_page_will_update(self):
        src = _no_comments(_read('web_server.py'))
        assert "This page will update when it's ready" not in src, (
            'the flash promises polling that home_v4.html cannot do; the '
            'digest_job UI lived in the retired dashboard_v3.html')

    def test_home_v4_still_has_no_polling(self):
        """If polling is ever restored this fails, and the copy can go back to
        promising it."""
        assert 'digest_job' not in _read('templates/home_v4.html')


class TestTheTwoExitsStayApart:
    """Both controls now say "cancel" (founder 2026-07-30), so the ordering and
    the descriptions are the only things keeping them apart."""

    def test_subscription_cancel_precedes_the_destructive_one(self):
        html = _no_comments(_read('templates/settings_account.html'))
        sub = html.find('Cancel my subscription')
        acct = html.find('Cancel account')
        assert sub != -1, 'no subscription-cancel control on the account page'
        assert acct != -1, 'no account-cancel control on the account page'
        assert sub < acct, (
            'the irreversible "Cancel account" appears before "Cancel my '
            'subscription"; a customer who only wants to stop paying meets the '
            'destructive option first')

    def test_the_destructive_control_is_the_last_card_on_the_page(self):
        html = _no_comments(_read('templates/settings_account.html'))
        acct = html.rindex('Cancel account')
        assert 'danger-zone' in html[:acct]
        assert '<div class="card' not in html[acct:], \
            'another card renders below Cancel account; it must stay last'

    def test_it_still_says_plainly_that_it_deletes_everything(self):
        """The label is gentler than the action, so the body copy carries the
        weight. If that sentence goes, the page is misleading."""
        html = _no_comments(_read('templates/settings_account.html'))
        i = html.index('Cancel account')
        window = html[i:i + 900]
        assert 'cannot be undone' in window
        assert 'deletes everything' in window

    def test_cancel_subscription_posts_to_the_billing_portal(self):
        html = _no_comments(_read('templates/settings_account.html'))
        i = html.index('Cancel my subscription')
        assert "url_for('billing_portal')" in html[max(0, i - 600):i + 600]

    def test_partner_does_not_see_a_subscription_they_cannot_cancel(self):
        html = _no_comments(_read('templates/settings_account.html'))
        i = html.index('Cancel my subscription')
        assert "user_role != 'partner'" in html[max(0, i - 800):i]


class TestHouseholdSettingsWriteWhereTheDigestReads:
    """run_digest_for_household uses primary_user_id as the owning user for
    preferences and learned patterns. Three settings pages read and wrote
    session['user_id'], so a PARTNER's edits landed on a row the digest never
    reads."""

    ROUTES = ('def settings_learning(', 'def settings_priorities(', 'def settings_senders(')

    @pytest.mark.parametrize('marker', ROUTES)
    def test_route_resolves_the_household_state_owner(self, marker):
        src = _read('web_server.py')
        i = src.index(marker)
        assert '_resolve_state_owner_uid' in src[i:i + 3000], (
            '%s still scopes to the logged-in user; a partner editing it writes '
            'to a row the household digest never reads' % marker)

    def test_the_helper_still_returns_the_primary_for_a_partner(self):
        """Guards the fix itself: if the helper stops resolving to the primary,
        all three routes silently regress."""
        src = _read('web_server.py')
        i = src.index('def _resolve_state_owner_uid(')
        body = src[i:i + 700]
        assert "role') == 'partner'" in body
        assert 'primary_user_id' in body
