"""Why Stripe Checkout said "13 days free" under a "14-day free trial" headline.

CHARACTERIZATION, not a fix. Founder report 2026-07-30. These tests pin what
the two checkout call sites currently tell Stripe, so the finding survives and
so whichever way the fix goes, the change is visible as a diff here.

The number Stripe renders comes from HOW we grant the trial, and the two call
sites do it differently:

  POST /onboard/plan      -> create_checkout_session(... no existing_trial_ends_at)
                             -> subscription_data['trial_period_days'] = 14
                             -> Stripe renders "14 days free". Correct.
                             (this call site lived on /onboard/schedule until
                             the 2026-08-03 two-screen split)

  POST /billing/checkout  -> create_checkout_session(..., existing_trial_ends_at
                             = users.trial_ends_at)
                             -> subscription_data['trial_end'] = <timestamp>
                             -> Stripe renders WHOLE days remaining, so any
                                elapsed time at all reads as 13.

users.trial_ends_at is stamped at ACCOUNT CREATION (auth.py, right after the
OAuth callback creates the row), not at checkout, and auth.py's own comment
says the column is "for UI" because Stripe enforces the real trial. So the
elapsed time is measured from a clock the customer was never shown.

The pinning itself is right and must not be deleted: it is what stops a
card-free customer who adds a card on day 20 from being granted a SECOND full
trial on top of the one she has been using (see TestTrialEndPinning in
tests/test_card_free_copy.py). The open question is narrower -- whether the pin
should apply to a CARD-REQUIRED signup, whose stored clock never governed
anything -- and that is a founder call, not a test's call.
"""
from datetime import datetime, timedelta

import billing


def _stripe_visible_days(trial_end_ts):
    """What Stripe Checkout puts in front of the customer: whole days between
    now and trial_end."""
    return int((trial_end_ts - datetime.now().timestamp()) // 86400)


class TestTheFourteenPath:
    """No stored clock passed -> a flat trial_period_days grant."""

    def test_no_existing_clock_defers_to_the_full_cohort_grant(self):
        assert billing._trial_end_timestamp(None) is None

    def test_fourteen_is_the_number_that_grant_uses(self):
        assert billing.trial_days_for_cohort(None) == billing.TRIAL_DAYS == 14


class TestTheThirteenPath:
    """A stored clock passed -> an absolute trial_end, which Stripe floors."""

    def test_five_hours_after_signup_stripe_shows_13(self):
        signed_up = datetime.now() - timedelta(hours=5)
        stored = (signed_up + timedelta(days=14)).isoformat()
        ts = billing._trial_end_timestamp(stored)
        assert _stripe_visible_days(ts) == 13

    def test_it_only_reads_14_in_the_first_instants_after_signup(self):
        signed_up = datetime.now() - timedelta(seconds=30)
        stored = (signed_up + timedelta(days=14)).isoformat()
        assert _stripe_visible_days(billing._trial_end_timestamp(stored)) == 13

    def test_and_it_keeps_shrinking_with_the_delay_before_returning(self):
        """The customer who bails at Stripe and comes back on Thursday sees the
        gap widen. This is the part that is hardest to defend under a "14 days
        free" headline on the same screen."""
        signed_up = datetime.now() - timedelta(days=3, hours=2)
        stored = (signed_up + timedelta(days=14)).isoformat()
        assert _stripe_visible_days(billing._trial_end_timestamp(stored)) == 10

    def test_the_page_above_the_button_agrees_with_stripe(self):
        """_setup_required_trial_view computes the same 13 from the same
        column, so the card-FREE branches of setup_required.html are already
        self-consistent. It is the card-REQUIRED branch, which hardcodes
        "2 weeks free" and "we don't charge until day 14", that contradicts
        what Stripe then shows."""
        import web_server
        stored = (datetime.now() - timedelta(hours=5) + timedelta(days=14))
        view = web_server._setup_required_trial_view({'trial_ends_at': stored.isoformat()})
        assert view['state'] == 'active'
        assert view['days_left'] == 13


class TestWhatMustNotChange:
    """Guardrails on any fix to the above."""

    def test_an_expired_clock_still_bills_now_rather_than_regranting(self):
        assert billing._trial_end_timestamp(datetime.now() - timedelta(days=3)) == 0

    def test_zero_and_none_stay_distinct(self):
        """0 means 'her trial is over, bill now'. None means 'no clock, grant
        the normal trial'. Collapsing them silently hands a fresh free month to
        someone whose trial already lapsed."""
        assert billing._trial_end_timestamp(datetime.now() - timedelta(days=1)) == 0
        assert billing._trial_end_timestamp(None) is None

    def test_a_real_mid_trial_clock_is_still_pinned_not_restarted(self):
        ends = datetime.now() + timedelta(days=12)
        assert billing._trial_end_timestamp(ends) == int(ends.timestamp())
