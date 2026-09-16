"""Where we TELL a customer to go to cancel or change her plan.

Founder, 2026-07-30: "It's all in Dashboard (not settings)." That is a fact
about the product, not a preference. On the live customer home (home_v4.html)
Billing is a row on the dashboard itself that POSTs straight to the Stripe
portal (url_for('billing_portal')), and Recipients / Arrives at / Senders sit
next to it. There is no settings page that owns cancellation, so "cancel
anytime from Settings" sent her looking for a screen that does not exist.

Scope note: this guards the words we use to DIRECT someone, not links. A real
<a href="/settings/..."> is untouched by this file, and several legitimately
remain.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

# The surfaces that talk about cancelling or switching a plan.
_SURFACES = [
    'templates/landing.html',
    'templates/billing/setup_required.html',
    'templates/onboard/schedule.html',
    'templates/onboard/plan.html',
    'templates/onboard/start.html',
    'templates/pair.html',
    'templates/faq.html',
    'templates/terms.html',
]

# "from Settings", "in Settings", "from your Settings page" ... as a
# destination for a billing action. Case-insensitive: the lowercase form is
# what shipped on the landing page.
_MISDIRECT = re.compile(
    r'(cancel|switch|manage|change)[^.<>]{0,40}\b(from|in)\s+(your\s+)?settings\b',
    re.IGNORECASE)


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _strip_jinja_comments(src):
    return re.sub(r'\{#.*?#\}', ' ', src, flags=re.S)


_TAG = re.compile(r'\{%-?\s*(if|elif|else|endif)\b([^%]*?)-?%\}', re.I)


def _branch(src, want_card_free):
    """The text that renders for a given value of card_free_on.

    Walks {% if %}/{% elif %}/{% else %}/{% endif %} with a depth stack, so a
    nested unrelated conditional inside a card_free_on branch (setup_required
    has one) can't end the scan early. Conditionals that don't mention the flag
    keep every branch, since we can't evaluate them and they aren't the subject.

    Deliberately a mirror of _card_free_branch in tests/test_card_free_copy.py,
    generalized to answer for BOTH flag states. That file only ever needed the
    card-free side; the reversal made the card-required side the one that
    ships, so it needs the same scrutiny.
    """
    out, last, stack = [], 0, []

    def emitting():
        return all(f['emit'] for f in stack)

    for m in _TAG.finditer(src):
        kind, cond = m.group(1).lower(), (m.group(2) or '')
        if emitting():
            out.append(src[last:m.start()])
        last = m.end()
        if kind == 'if':
            cf = 'card_free_on' in cond
            stack.append({'cf': cf, 'emit': (not cf) or want_card_free})
        elif kind == 'elif' and stack:
            f = stack[-1]
            f['emit'] = (not f['cf']) or (want_card_free and 'card_free_on' in cond)
        elif kind == 'else' and stack:
            f = stack[-1]
            f['emit'] = (not f['cf']) or (not want_card_free)
        elif kind == 'endif' and stack:
            stack.pop()
    if emitting():
        out.append(src[last:])
    return ''.join(out)


def _card_free_branch(src):
    return _branch(src, want_card_free=True)


def _card_required_branch(src):
    return _branch(src, want_card_free=False)


@pytest.mark.parametrize('surface', _SURFACES)
def test_no_surface_sends_a_customer_to_settings_to_cancel(surface):
    hits = _MISDIRECT.findall(_read(surface))
    assert hits == [], (
        f'{surface} tells a customer to cancel/switch from Settings. '
        f'Billing lives on the dashboard: {hits}')


@pytest.mark.parametrize('surface', _SURFACES)
def test_no_hardcoded_campaign_charge_date(surface):
    """A charge date baked into a pricing line is a promise that goes stale on
    a schedule. "$0 charged until June 9" sat on the landing page's closer for
    the whole summer after the May Mother's Day cohort. State a duration."""
    src = _read(surface)
    found = re.findall(
        r'(?:charged|charge|free)\s+(?:until|through|before)\s+'
        r'(January|February|March|April|May|June|July|August|September|'
        r'October|November|December)\s+\d', src, re.IGNORECASE)
    assert found == [], f'{surface} hardcodes a charge date: {found}'


class TestOnboardStartPromisesNothingItCannotKeep:
    """The kids step requires name, school and grade (see
    test_onboard_required_fields.py). The welcome screen immediately before it
    used to say the rest was optional and that kids could be added later."""

    def test_does_not_call_the_rest_optional(self):
        src = _read('templates/onboard/start.html').lower()
        assert 'the rest is optional' not in src
        assert 'you can add your kids and preferences later' not in src

    def test_does_not_claim_a_single_form(self):
        src = _read('templates/onboard/start.html').lower()
        assert 'one quick form' not in src


class TestBillingIsReachableFromTheDashboard:
    """The copy above is only true because of this. If the Billing row ever
    leaves home_v4, the copy has to change with it."""

    def test_home_v4_has_a_billing_row_posting_to_the_stripe_portal(self):
        src = _read('templates/home_v4.html')
        assert "url_for('billing_portal')" in src
        i = src.index("url_for('billing_portal')")
        assert 'Billing' in src[i:i + 400]
        assert 'cancel' in src[i:i + 400].lower()


class TestScheduleScreenAgreesWithItsOwnHandler:
    """onboard/plan.html's card_free_on branches must describe what
    web_server.onboard_plan actually does next, in BOTH flag states.

    This box (and the class name) predates the 2026-08-03 two-screen split --
    it lived on onboard/schedule.html when that route did everything from
    picking a time to redirecting to Stripe. The box moved to onboard/plan.html
    along with the rest of the plan/payment logic; the class name is kept
    because the property under test (the box agrees with its handler) did not
    change.

    Asked directly during review: "if that flag ever flips back on, that screen
    would say 'Next: payment setup' while the handler returns straight to the
    dashboard with no Stripe." Checked, and that is not what the template does
    -- the card-free branch already says "Next: your first briefing / This is
    the last step. No card, no payment screen." The branches are correctly
    paired to the handler in both directions.

    So they are PINNED here rather than deleted. Deleting them would destroy
    the one-flip rollback that is the entire reason CARD_FREE_TRIAL_ENABLED
    exists, and the founder has already reversed this decision once.
    """

    def _src(self):
        # Comments MUST be stripped first. Every claim below is also discussed
        # in a {#- -#} note right above the code it describes, so a scan of the
        # raw source finds the explanation before the copy and asserts about
        # the wrong text.
        return _strip_jinja_comments(_read('templates/onboard/plan.html'))

    def test_both_branches_of_the_next_step_box_still_exist(self):
        src = self._src()
        assert 'Next: your first briefing' in src, 'card-free branch went missing'
        assert 'Next: payment setup' in src, 'card-required branch went missing'

    def test_the_no_stripe_promise_renders_only_when_the_flag_is_on(self):
        """"No card, no payment screen" must never render while the handler is
        still redirecting to Stripe."""
        assert 'No card, no payment screen' in _card_free_branch(self._src())
        assert 'No card, no payment screen' not in _card_required_branch(self._src())

    def test_the_stripe_promise_renders_only_when_the_flag_is_off(self):
        assert 'Next: payment setup' in _card_required_branch(self._src())
        assert 'Next: payment setup' not in _card_free_branch(self._src())

    def test_last_step_is_only_claimed_when_it_is_the_last_step(self):
        """With the flag off, Stripe follows this screen. "Last step" and
        "Next: payment setup" were rendering about 150px apart."""
        assert 'Last step' in _card_free_branch(self._src())
        assert 'Last step' not in _card_required_branch(self._src())

    def test_neither_branch_promises_a_setup_shorter_than_it_is(self):
        """Name, school and grade are required on the children screen before
        this one, in both flag states."""
        src = self._src().lower()
        assert 'the only step we actually need' not in src

    def test_the_handler_still_has_both_paths(self):
        """The template's two branches are only correct because the route has
        two exits. If one ever goes, this file should fail."""
        src = _read('web_server.py')
        # Anchor prefix only: since 2026-08-21 the condition continues with
        # `or trial_experiment.user_skips_card(user)` (the trial_card_required
        # no_card arm shares this branch), and the branch grew a conversion
        # stamp, so the windows widened with it.
        helper_i = src.index('def _post_signup_landing():')
        helper = src[helper_i:helper_i + 600]
        assert "return url_for('welcome')" in helper
        assert "return url_for('dashboard', first_digest='1')" in helper
        i = src.index('if card_free_trial_enabled()')
        window = src[i:i + 2600]
        assert 'redirect(_post_signup_landing())' in window
        assert 'create_checkout_session' in src[i + 2600:i + 5000]

    def test_the_first_digest_fires_before_stripe_either_way(self):
        """The fact that makes "Your first briefing is already on its way"
        true on /billing/setup-required. It is called unconditionally, outside
        both the card-free branch and the grandfathered branch."""
        src = _read('web_server.py')
        i = src.index('if card_free_trial_enabled()')
        before = src[:i]
        j = before.rindex('_fire_first_digest_async(user_id)')
        between = before[j:]
        assert 'card_free_trial_enabled' not in between.replace(
            'from billing import card_free_trial_enabled', ''), \
            'the unconditional first-digest fire moved inside a flag branch'


class TestSetupRequiredDoesNotDenyAStartedTrial:
    """Everyone who reaches /billing/setup-required has already had a briefing
    sent (web_server.py:3109) and is already on a running trial clock
    (users.trial_ends_at, stamped at account creation, which /billing/checkout
    pins Stripe to). The card-REQUIRED branch used to tell her none of that had
    happened yet."""

    def _card_required_text(self):
        src = _strip_jinja_comments(_read('templates/billing/setup_required.html'))
        return _card_required_branch(src).lower()

    def test_it_does_not_claim_the_trial_has_not_started(self):
        text = self._card_required_text()
        assert 'add a card to start your free' not in text
        assert "we don't charge until day 30" not in text

    def test_it_names_no_day_count_that_stripe_can_contradict(self):
        """Stripe renders whole days remaining against a clock that started at
        signup, so it shows 29 on day one. A hardcoded 30 on this page is a
        contradiction the customer sees one click apart."""
        text = self._card_required_text()
        assert not re.search(r'\b30[- ]day', text), text
        assert '30 days free' not in text
