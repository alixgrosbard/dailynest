"""CARD_FREE_TRIAL_ENABLED must move the CUSTOMER-FACING copy, not just the flow.

The flag was shipped 2026-07-30 changing only the mechanics: onboarding stopped
redirecting to Stripe. Every sentence on the site still said a credit card was
required, so the moment the founder flipped it in Render the product contradicted
itself on the homepage, the sign-in page, the FAQ, the terms, and, worst, on the
onboarding screen that had just become the LAST step ("Next: payment setup").

These tests bind the copy to the flag in BOTH directions. Card-free off must keep
the card-required wording, because the flag is a revenue mechanic that can be
flipped back and hardcoding "no card needed" would only move the lie.

Every assertion strips Jinja/HTML comments first. Three separate guard tests in
the 2026-07-30 session initially passed by matching the comment that explained
the change rather than the change itself. A test that can be satisfied by its own
changelog is not a test.
"""
import os
import re
import unittest
from datetime import datetime, timedelta

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates')

# Surfaces a prospect or a brand-new customer actually reads before/while paying.
CUSTOMER_SURFACES = [
    'landing.html',
    'login.html',
    'faq.html',
    'terms.html',
    'for_parents.html',
    'sample_digest.html',
    os.path.join('onboard', 'schedule.html'),
    # Added after the founder found this page live saying "Add a card to start
    # your free 30-day trial" while her trial was already running. It was missed
    # by the first sweep because it never uses the words "credit card required" —
    # which is why the claim list below is about MEANING, not one phrase.
    os.path.join('billing', 'setup_required.html'),
]

# Claims that are FALSE while the card-free trial is on. Two families:
# (1) "you must give us a card to begin", and (2) "your trial starts now / runs
# a fixed 30 days from today", which is wrong for anyone already mid-trial.
CARD_REQUIRED_CLAIMS = [
    r'credit card required',
    r'card is required',
    r'valid credit card',
    r'we collect payment info upfront',
    r"you'll be taken to stripe",
    r'next:\s*payment setup',
    r"your card isn't charged",
    r'add a card to start',
    r'add card and start free trial',
    r"we don't charge until day\s*\d+",
]


def _strip_comments(src: str) -> str:
    """Remove Jinja {# #} and HTML <!-- --> comments. Without this, a test can be
    satisfied by the prose explaining the change instead of the change."""
    src = re.sub(r'\{#.*?#\}', ' ', src, flags=re.S)
    src = re.sub(r'<!--.*?-->', ' ', src, flags=re.S)
    return src


def _read(name: str) -> str:
    with open(os.path.join(TEMPLATES, name), encoding='utf-8') as fh:
        return _strip_comments(fh.read())


# "No credit card required" CONTAINS "credit card required", so a naive substring
# scan flags the very copy we just wrote. Delete the negated forms before
# scanning for the positive claim. Caught by this suite failing on its own first
# run against already-correct templates.
_NEGATED = re.compile(
    r'\bno\s+(?:credit\s+)?card\b[^.<]{0,30}?\b(?:required|needed)\b'
    r'|\bno\s+credit\s+card\b[^.<]{0,30}?\b(?:is\s+)?(?:required|needed)\b'
    r'|\bno\s+credit\s+card\s+needed\b'
    r'|\bno\s+card\b',
    re.I)


def _drop_negations(text: str) -> str:
    return _NEGATED.sub(' ', text)


_TAG = re.compile(r'\{%-?\s*(if|elif|else|endif)\b([^%]*?)-?%\}', re.I)


def _card_free_branch(src: str) -> str:
    """The text that renders when card_free_on is TRUE.

    Jinja isn't executed here, so walk the {% if %}/{% elif %}/{% else %}/
    {% endif %} tags with a depth stack and emit only the branches that would
    run. For a conditional whose test mentions card_free_on we keep the if-branch
    and any elif that also mentions it, and drop the plain else. For any OTHER
    conditional we keep every branch, since we cannot evaluate it and it has
    nothing to do with this flag.

    The stack is the point. The first version of this helper scanned to the next
    literal '{% endif %}', which the setup-required page broke immediately: its
    card-free branch contains a nested inline {% if days_left == 0 %}...{% endif %},
    so the naive scan stopped at the INNER endif and silently examined the wrong
    text. A helper that quietly reads the wrong region makes the whole suite
    decorative.
    """
    out, last, stack = [], 0, []

    def emitting():
        return all(f['emit'] for f in stack)

    for m in _TAG.finditer(src):
        kind = m.group(1).lower()
        cond = m.group(2) or ''
        if emitting():
            out.append(src[last:m.start()])
        last = m.end()
        if kind == 'if':
            stack.append({'cf': 'card_free_on' in cond, 'emit': True})
        elif kind == 'elif' and stack:
            f = stack[-1]
            f['emit'] = (not f['cf']) or ('card_free_on' in cond)
        elif kind == 'else' and stack:
            f = stack[-1]
            f['emit'] = not f['cf']
        elif kind == 'endif' and stack:
            stack.pop()
    if emitting():
        out.append(src[last:])
    return ''.join(out)


class TestCardFreeCopy(unittest.TestCase):

    def test_no_surface_claims_a_card_is_required_when_card_free_is_on(self):
        """The whole point. With the flag on, not one customer surface may say
        we need a card."""
        offenders = []
        for name in CUSTOMER_SURFACES:
            rendered = _drop_negations(_card_free_branch(_read(name)).lower())
            for claim in CARD_REQUIRED_CLAIMS:
                if re.search(claim, rendered):
                    offenders.append(f'{name}: {claim}')
        self.assertEqual(
            [], offenders,
            'These surfaces still demand a credit card while CARD_FREE_TRIAL_ENABLED '
            'is on:\n  ' + '\n  '.join(offenders))

    def test_every_surface_still_has_the_card_required_wording_for_rollback(self):
        """Honest in both directions: flipping the flag back must restore the
        card-required copy rather than leave 'no card needed' behind."""
        # Reuse CARD_REQUIRED_CLAIMS rather than a second hand-written list.
        # The two drifted the moment setup_required.html was added: its
        # card-required branch says "Add a card to start your free 30-day trial",
        # which the duplicate list did not know about, so the test reported a
        # correct file as broken. One list, checked in both directions.
        missing = []
        for name in CUSTOMER_SURFACES:
            src = _read(name).lower()
            if 'card_free_on' not in src:
                continue
            # Drop the negated forms first, so "No credit card required" in the
            # card-free branch cannot satisfy the card-required requirement.
            hay = _drop_negations(src)
            if not any(re.search(c, hay) for c in CARD_REQUIRED_CLAIMS):
                missing.append(name)
        self.assertEqual(
            [], missing,
            'These gate on card_free_on but kept no card-required branch, so a '
            'rollback would silently keep claiming no card is needed: ' + str(missing))

    def test_onboarding_last_step_does_not_promise_a_stripe_screen(self):
        """The highest-intent screen in the funnel. Under card-free it is the
        final step, so promising a payment screen next is false exactly where a
        surprise is most expensive."""
        rendered = _card_free_branch(_read(os.path.join('onboard', 'schedule.html'))).lower()
        self.assertNotIn('taken to stripe', rendered)
        self.assertNotIn('payment setup', rendered)

    def test_the_gate_is_a_flag_read_not_a_hardcode(self):
        """If someone later "simplifies" this by deleting the conditionals, the
        copy stops tracking the flag and this suite goes quiet. Pin the mechanism."""
        for name in ('login.html', 'faq.html', 'terms.html'):
            self.assertIn('card_free_on', _read(name),
                          f'{name} no longer reads the flag')


class TestTrialEndPinning(unittest.TestCase):
    """A card added mid-trial must not restart the free period."""

    def _fn(self):
        from billing import _trial_end_timestamp
        return _trial_end_timestamp

    def test_no_existing_trial_defers_to_the_normal_grant(self):
        self.assertIsNone(self._fn()(None))
        self.assertIsNone(self._fn()(''))

    def test_mid_trial_pins_to_the_existing_clock(self):
        ends = datetime.now() + timedelta(days=12)
        got = self._fn()(ends)
        self.assertIsNotNone(got)
        self.assertNotEqual(0, got)
        self.assertEqual(int(ends.timestamp()), got)

    def test_iso_string_is_accepted(self):
        """trial_ends_at comes back from SQLite as text on some paths."""
        ends = datetime.now() + timedelta(days=9)
        self.assertEqual(int(ends.timestamp()), self._fn()(ends.isoformat()))

    def test_expired_trial_bills_now_and_is_not_confused_with_no_trial(self):
        """0 and None must stay distinct: 'her trial is over' can never be
        re-read as 'give her a fresh one'."""
        got = self._fn()(datetime.now() - timedelta(days=3))
        self.assertEqual(0, got)
        self.assertIsNotNone(got)

    def test_inside_stripes_48h_floor_bills_now(self):
        self.assertEqual(0, self._fn()(datetime.now() + timedelta(hours=12)))

    def test_garbage_degrades_to_the_normal_grant(self):
        self.assertIsNone(self._fn()('not a date'))


class TestAbandonedBillingSuppressed(unittest.TestCase):
    """Under card-free, every new signup matches the abandoned-checkout query
    (onboarding complete, 24h old, no stripe_customer_id). Sending it would tell
    a customer who is already receiving digests that she is 'a card-entry away'
    from her first one."""

    def setUp(self):
        self._prev = os.environ.get('CARD_FREE_TRIAL_ENABLED')

    def tearDown(self):
        if self._prev is None:
            os.environ.pop('CARD_FREE_TRIAL_ENABLED', None)
        else:
            os.environ['CARD_FREE_TRIAL_ENABLED'] = self._prev

    def test_processor_is_a_noop_when_card_free_is_on(self):
        os.environ['CARD_FREE_TRIAL_ENABLED'] = '1'
        import drip_scheduler

        touched = []

        class _Boom:
            def get_abandoned_billing_eligible_users(self):
                touched.append('queried')
                raise AssertionError('must not query while card-free is on')

        drip_scheduler.process_abandoned_billing_emails(db=_Boom())
        self.assertEqual([], touched)

    def test_source_guards_before_it_queries(self):
        """The guard must sit above the DB read, not filter results after."""
        import inspect
        import drip_scheduler
        src = inspect.getsource(drip_scheduler.process_abandoned_billing_emails)
        src = re.sub(r'#.*', '', src)
        src = re.sub(r'(""").*?\1', ' ', src, flags=re.S)
        guard = src.find('card_free_trial_enabled')
        query = src.find('get_abandoned_billing_eligible_users')
        self.assertNotEqual(-1, guard, 'no card-free guard in the processor')
        self.assertNotEqual(-1, query)
        self.assertLess(guard, query, 'card-free guard runs after the query')


if __name__ == '__main__':
    unittest.main()
