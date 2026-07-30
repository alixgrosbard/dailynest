"""Four founder-flagged defects fixed overnight 2026-07-30.

Each was found during the 2026-07-29 dashboard audit and homepage review,
logged, and left unfixed at the time. Grouped in one file because they share
a shape: a surface telling a customer something the code does not do.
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

    Three times this session a guard passed or failed by matching the COMMENT
    that explained a removal rather than the code. A test that can be
    satisfied by its own changelog is not a test.
    """
    text = re.sub(r'\{#.*?#\}', '', text, flags=re.S)
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    text = re.sub(r'(?m)^\s*#.*$', '', text)
    return text


class TestTextingIsGatedToThePilot:
    """The dashboard told every customer she could text us. Sending is gated
    on SMS_ENABLED + the pilot allowlist; inbound 404s when off."""

    def test_row_and_blurb_are_both_behind_the_gate(self):
        html = _read('templates/home_v4.html')
        i = html.index('home4-smsblurb"')
        # Walk back to the nearest gate opener before the blurb.
        assert '{% if show_sms_section %}' in html[:i], \
            'the texting blurb is not behind show_sms_section'
        # Anchor on the LINK, not the bare fragment: the explanatory comment
        # above the row also mentions /settings/account#sms-optin.
        row = html.index('''<a href="{{ url_for('settings_account') }}#sms-optin"''')
        assert '{% if show_sms_section %}' in html[:row], \
            'the texting row is not behind show_sms_section'

    def test_dashboard_route_actually_supplies_the_flag(self):
        """Gating on a variable the route never passes would render the block
        never, which is a different bug wearing the same clothes."""
        src = _read('web_server.py')
        i = src.index("render_template('home_v4.html'")
        window = src[i:i + 2000]
        assert 'show_sms_section=' in window, \
            'home_v4 is gated on show_sms_section but the route does not pass it'

    def test_the_beta_photo_claim_is_gone(self):
        assert 'Sending photos of flyers is in beta' not in _read('templates/home_v4.html')


class TestTestDigestPromiseIsKeepable:
    def test_it_no_longer_promises_the_page_will_update(self):
        src = _no_comments(_read('web_server.py'))
        assert "This page will update when it's ready" not in src, (
            'the flash promises polling that home_v4.html cannot do; the '
            'digest_job UI lived in the retired dashboard_v3.html')

    def test_home_v4_still_has_no_polling(self):
        """If polling is ever restored, this test should fail and the copy can
        go back to promising it."""
        assert 'digest_job' not in _read('templates/home_v4.html')


class TestCancelIsFindableBeforeDelete:
    def test_cancel_card_exists_and_precedes_delete(self):
        html = _no_comments(_read('templates/settings_account.html'))
        cancel = html.find('Cancel my subscription')
        delete = html.find('Delete my account')
        assert cancel != -1, 'no cancel control on the account page'
        assert delete != -1
        assert cancel < delete, (
            'Delete appears before Cancel; a customer who wants to stop paying '
            'meets the irreversible option first')

    def test_cancel_posts_to_the_billing_portal(self):
        html = _no_comments(_read('templates/settings_account.html'))
        i = html.index('Cancel my subscription')
        assert "url_for('billing_portal')" in html[max(0, i - 600):i + 600]

    def test_partner_does_not_see_a_cancel_they_cannot_perform(self):
        html = _no_comments(_read('templates/settings_account.html'))
        i = html.index('Cancel my subscription')
        assert "user_role != 'partner'" in html[max(0, i - 800):i]


class TestHouseholdSettingsWriteWhereTheDigestReads:
    """The household digest run uses primary_user_id as the owning user for
    preferences and learned patterns (main.py run_digest_for_household). Three
    settings pages were reading and writing session['user_id'], so a PARTNER's
    edits landed on a row the digest never reads."""

    ROUTES = ('def settings_learning(', 'def settings_priorities(', 'def settings_senders(')

    @pytest.mark.parametrize('marker', ROUTES)
    def test_route_resolves_the_household_state_owner(self, marker):
        src = _read('web_server.py')
        i = src.index(marker)
        window = src[i:i + 3000]
        assert '_resolve_state_owner_uid' in window, (
            '%s still scopes to the logged-in user; a partner editing it writes '
            'to a row the household digest never reads' % marker)

    def test_the_helper_still_returns_the_primary_for_a_partner(self):
        """Guards the fix itself: if the helper stops resolving to the primary,
        all three routes silently regress."""
        src = _read('web_server.py')
        i = src.index('def _resolve_state_owner_uid(')
        body = src[i:i + 700]
        assert "role') == 'partner'" in body
        assert "primary_user_id" in body
