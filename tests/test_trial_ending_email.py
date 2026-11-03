"""Trial-ending notice (2026-07-31).

The email that lands BEFORE the entitlement gate stops a digest, so the first
thing a customer notices is not the product going quiet.

The failure mode these tests exist to prevent is sending the WRONG VARIANT:
telling a customer who already has a card on file to "add a card to continue"
is false, reads as a scam or a billing error, and costs more trust than the
email buys. Every variant decision is pinned here in both directions.
"""

import os
from datetime import datetime, timedelta

import pytest

from database import Database
import drip_scheduler
from email_service import (build_trial_ending_email, trial_end_label,
                           trial_ending_email_enabled)


DAYTIME_NOW = datetime.now().replace(
    hour=10, minute=30, second=0, microsecond=0)


# ---------------------------------------------------------------- helpers

@pytest.fixture
def live(monkeypatch):
    """Both gates open: CRM pause off, trial-ending flag on."""
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '0')
    monkeypatch.setenv('TRIAL_ENDING_EMAIL_ENABLED', '1')
    # The extra Monday-Friday floor made every send here defer whenever the
    # suite ran late in the week or on a weekend (DAYTIME_NOW is "today" and
    # the three-days-later leg lands on a weekend). The 10:00-11:59 local
    # window these tests are about still applies; the weekday floor has its
    # own tests in test_rescue_email_timing.py.
    monkeypatch.setenv('RESCUE_EMAIL_TIME_GATE_ENABLED', '0')


class Recorder:
    """Stand-in for email_service.send_trial_ending_email."""

    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)

    @property
    def variants(self):
        return [c['variant'] for c in self.calls]


def make_user(db, email='mom@example.com', days_to_trial_end=4.0,
              subscription=None, customer=None, grandfathered=False,
              onboarding_complete=True, stopped=False, timezone=None,
              base_now=None):
    """Create a user positioned relative to her own trial end."""
    uid = db.create_user(email, f'g-{email}', 'Sarah Klein')
    ends = (base_now or DAYTIME_NOW) + timedelta(days=days_to_trial_end)
    db.update_user(uid, onboarding_complete=1 if onboarding_complete else 0,
                   grandfathered=1 if grandfathered else 0,
                   trial_ends_at=ends.isoformat(),
                   **({'timezone': timezone} if timezone else {}))
    if subscription or customer:
        db.update_user_billing(uid, stripe_customer_id=customer,
                               stripe_subscription_id=subscription)
    if stopped:
        db.set_digests_stopped(uid, True)
    return uid


def run(db, sender, now=None):
    return drip_scheduler.process_trial_ending_emails(
        db=db, now=now or DAYTIME_NOW, sender=sender)


# ------------------------------------------------- variant selection (core)

def test_no_card_user_gets_the_add_a_card_variant(temp_db, live):
    """The case the founder asked for: bailed at checkout, still getting
    digests, four days from the cutoff."""
    make_user(temp_db, days_to_trial_end=3.5)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['no_card']


def test_card_on_file_user_gets_the_courtesy_notice_not_the_card_ask(
        temp_db, live, monkeypatch):
    """She will be charged automatically. Asking her for a card would be a
    false statement about her own account."""
    monkeypatch.setattr(drip_scheduler, '_trial_ending_charge_label',
                        lambda sub_id: '$20 a month, billed annually as one payment of $240')
    make_user(temp_db, days_to_trial_end=3.5,
              subscription='sub_live', customer='cus_live')
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['card_on_file']
    assert rec.calls[0]['charge_label'] == '$20 a month, billed annually as one payment of $240'


def test_card_on_file_copy_never_asks_for_a_card(temp_db):
    email = build_trial_ending_email('card_on_file', 'Sarah', 'Friday, August 8',
                                     charge_label='$20 a month, billed annually as one payment of $240')
    blob = (email['subject'] + email['html_body'] + email['text_body']).lower()
    for forbidden in ('add a card', 'enter a credit card', 'add a payment method'):
        assert forbidden not in blob, f"card-on-file copy says {forbidden!r}"
    assert 'already have on file' in blob
    assert '$20 a month, billed annually as one payment of $240' in blob


def test_no_card_copy_never_claims_a_charge_is_coming(temp_db):
    for variant in ('no_card', 'no_card_final'):
        email = build_trial_ending_email(variant, 'Sarah', 'Friday, August 8')
        blob = (email['subject'] + email['html_body'] + email['text_body']).lower()
        assert 'add a card' in blob
        for forbidden in ('will be charged', 'gets charged', 'on file gets'):
            assert forbidden not in blob, f"{variant} copy says {forbidden!r}"


def test_card_on_file_variant_refuses_to_invent_an_amount():
    """A wrong number in a you-will-be-charged email is worse than no email."""
    with pytest.raises(ValueError):
        build_trial_ending_email('card_on_file', 'Sarah', 'Friday, August 8')


# ------------------------------------------------------------ eligibility

def test_grandfathered_user_is_never_told_her_trial_is_ending(temp_db, live):
    make_user(temp_db, days_to_trial_end=2, grandfathered=True)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


def test_incomplete_onboarding_is_skipped(temp_db, live):
    make_user(temp_db, days_to_trial_end=2, onboarding_complete=False)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


def test_trial_already_over_is_skipped(temp_db, live):
    make_user(temp_db, days_to_trial_end=-1)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


def test_trial_still_far_out_is_skipped(temp_db, live):
    make_user(temp_db, days_to_trial_end=9)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


def test_inactive_account_is_skipped(temp_db, live):
    uid = make_user(temp_db, days_to_trial_end=2)
    temp_db.update_user(uid, is_active=0)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


def test_stopped_digests_gets_no_sales_ask(temp_db, live):
    """She asked us to stop. Don't turn that into a pitch."""
    make_user(temp_db, days_to_trial_end=2, stopped=True)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


def test_stopped_digests_still_gets_the_billing_notice(temp_db, live, monkeypatch):
    """Different call: she is about to be charged. Silence there is worse."""
    monkeypatch.setattr(drip_scheduler, '_trial_ending_charge_label',
                        lambda sub_id: '$24 for the month')
    make_user(temp_db, days_to_trial_end=2, stopped=True,
              subscription='sub_live', customer='cus_live')
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['card_on_file']


def test_customer_id_without_subscription_is_ambiguous_and_sends_nothing(
        temp_db, live):
    """Neither variant is provably true for this row, so we say nothing
    rather than guess at someone's billing state."""
    make_user(temp_db, days_to_trial_end=2, customer='cus_orphan')
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


# ------------------------------------------------------ timing / once-ever

def test_timing_follows_trial_ends_at_not_signup_plus_thirty(temp_db, live):
    """A cohort on a shorter (or extended) trial must be measured from her
    own clock. This user's trial ends in 3 days even though she signed up
    seconds ago, and she gets the notice now."""
    make_user(temp_db, email='short@example.com', days_to_trial_end=3)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['no_card']

    # And the inverse: a user whose trial was extended a year out gets
    # nothing today, despite having signed up at the same moment.
    temp_db2 = temp_db
    make_user(temp_db2, email='extended@example.com', days_to_trial_end=365)
    rec2 = Recorder()
    run(temp_db2, rec2)
    assert rec2.calls == []


def test_never_sends_twice(temp_db, live):
    make_user(temp_db, days_to_trial_end=3.5)
    rec = Recorder()
    run(temp_db, rec)
    run(temp_db, rec)
    run(temp_db, rec)
    assert rec.variants == ['no_card']


def test_failed_send_is_not_stamped_so_it_retries(temp_db, live):
    make_user(temp_db, days_to_trial_end=3.5)

    def boom(**kwargs):
        raise RuntimeError('resend down')

    assert run(temp_db, boom).get('send_failed') == 1
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['no_card']


def test_overnight_deferral_keeps_trial_notice_unstamped(temp_db, live):
    """The daytime floor defers legacy mail without consuming its one shot."""
    make_user(temp_db, days_to_trial_end=3.5)
    overnight = DAYTIME_NOW.replace(hour=7, minute=30)
    rec = Recorder()
    result = run(temp_db, rec, now=overnight)
    assert result == {'deferred_time_window': 1}
    assert rec.calls == []
    user = temp_db.get_user_by_email('mom@example.com')
    assert user['trial_ending_email_sent_at'] is None
    assert user['trial_ending_final_email_sent_at'] is None


def test_final_nudge_needs_the_first_notice_and_a_days_gap(temp_db, live):
    """A user who first becomes eligible with one day left gets the 4-day
    notice once, and never both emails in the same pass."""
    make_user(temp_db, days_to_trial_end=0.5)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['no_card']


def test_final_nudge_sends_a_day_out_after_the_first_notice(temp_db, live):
    make_user(temp_db, days_to_trial_end=4)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['no_card']

    # Three days later the same trial clock now ends in one day.
    run(temp_db, rec, now=DAYTIME_NOW + timedelta(days=3))
    assert rec.variants == ['no_card', 'no_card_final']


def test_card_added_between_the_two_sends_cancels_the_final_nudge(temp_db, live):
    """The explicit requirement: state is re-read at send time, so someone who
    acts on the first email is not nagged by the second."""
    uid = make_user(temp_db, days_to_trial_end=4)
    rec = Recorder()
    run(temp_db, rec)
    assert rec.variants == ['no_card']

    temp_db.update_user_billing(uid, stripe_customer_id='cus_new',
                                stripe_subscription_id='sub_new')
    run(temp_db, rec, now=DAYTIME_NOW + timedelta(days=3))
    assert rec.variants == ['no_card'], "she added a card and still got nagged"


def test_final_nudge_never_goes_to_a_card_on_file_customer(temp_db, live,
                                                           monkeypatch):
    """Direct pin of the variant rule, independent of the send sequence."""
    user = {'stripe_subscription_id': 'sub_x', 'stripe_customer_id': 'cus_x'}
    assert drip_scheduler._trial_ending_variant(user, final=False) == 'card_on_file'
    assert drip_scheduler._trial_ending_variant(user, final=True) is None


# ------------------------------------------------------------ kill switches

def test_crm_pause_makes_the_whole_thing_a_no_op(temp_db, monkeypatch):
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '1')
    monkeypatch.setenv('TRIAL_ENDING_EMAIL_ENABLED', '1')
    make_user(temp_db, days_to_trial_end=2)
    rec = Recorder()
    assert run(temp_db, rec) == {'skipped_crm_paused': True}
    assert rec.calls == []


def test_crm_pause_default_is_paused(temp_db, monkeypatch):
    """No env var set at all still means paused, same as every other
    lifecycle email."""
    monkeypatch.delenv('CRM_EMAILS_PAUSED', raising=False)
    monkeypatch.setenv('TRIAL_ENDING_EMAIL_ENABLED', '1')
    make_user(temp_db, days_to_trial_end=2)
    rec = Recorder()
    assert run(temp_db, rec) == {'skipped_crm_paused': True}


def test_flag_defaults_off(temp_db, monkeypatch):
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '0')
    monkeypatch.delenv('TRIAL_ENDING_EMAIL_ENABLED', raising=False)
    assert trial_ending_email_enabled() is False
    make_user(temp_db, days_to_trial_end=2)
    rec = Recorder()
    assert run(temp_db, rec) == {'skipped_disabled': True}
    assert rec.calls == []


# ------------------------------------------------------ the charge label

class _FakeSub(dict):
    pass


def _stub_stripe(monkeypatch, payload):
    import stripe

    class _Sub:
        @staticmethod
        def retrieve(sub_id):
            if isinstance(payload, Exception):
                raise payload
            return _FakeSub(payload)

    monkeypatch.setattr(stripe, 'Subscription', _Sub)


def _price(amount=24000, interval='year', currency='usd'):
    return {'items': {'data': [{'price': {
        'unit_amount': amount, 'currency': currency,
        'recurring': {'interval': interval}}}]}}


def test_charge_label_reads_the_real_subscription(monkeypatch):
    """Monthly frame first, real total named (founder pricing rule
    2026-07-31). Both halves are load-bearing: the frame because $240 as an
    opening number reads as expensive, the total because this is a notice
    about a charge that is actually going to land. See
    tests/test_pricing_monthly_frame.py."""
    _stub_stripe(monkeypatch, {'status': 'trialing', **_price()})
    assert drip_scheduler._trial_ending_charge_label('sub_1') == (
        '$20 a month, billed annually as one payment of $240')

    _stub_stripe(monkeypatch, {'status': 'trialing',
                               **_price(amount=2400, interval='month')})
    assert drip_scheduler._trial_ending_charge_label('sub_1') == '$24 for the month'


def test_charge_label_refuses_when_no_charge_is_actually_coming(monkeypatch):
    for payload in (
        {'status': 'canceled', **_price()},
        {'status': 'trialing', 'cancel_at_period_end': True, **_price()},
        {'status': 'trialing', 'discount': {'coupon': 'free-year'}, **_price()},
        {'status': 'trialing', **_price(currency='gbp')},
        {'status': 'trialing', **_price(interval='week')},
        {'status': 'trialing'},
    ):
        _stub_stripe(monkeypatch, payload)
        assert drip_scheduler._trial_ending_charge_label('sub_1') is None, payload


def test_charge_label_is_none_on_a_stripe_error(monkeypatch):
    _stub_stripe(monkeypatch, RuntimeError('stripe down'))
    assert drip_scheduler._trial_ending_charge_label('sub_1') is None


def test_card_on_file_send_is_skipped_when_the_amount_is_unknowable(
        temp_db, live, monkeypatch):
    monkeypatch.setattr(drip_scheduler, '_trial_ending_charge_label',
                        lambda sub_id: None)
    make_user(temp_db, days_to_trial_end=2,
              subscription='sub_x', customer='cus_x')
    rec = Recorder()
    run(temp_db, rec)
    assert rec.calls == []


# ------------------------------------------------------------------- copy

@pytest.mark.parametrize('variant', ['no_card', 'no_card_final', 'card_on_file'])
def test_copy_has_no_em_dashes_and_no_emoji(variant):
    email = build_trial_ending_email(
        variant, 'Sarah', 'Friday, August 8',
        charge_label='$20 a month, billed annually as one payment of $240' if variant == 'card_on_file' else None)
    for part in (email['subject'], email['html_body'], email['text_body']):
        assert '—' not in part
        assert '&mdash;' not in part
        assert not any(ord(ch) > 0x2500 for ch in part)


@pytest.mark.parametrize('variant', ['no_card', 'no_card_final', 'card_on_file'])
def test_copy_names_the_real_end_date(variant):
    email = build_trial_ending_email(
        variant, 'Sarah', 'Friday, August 8',
        charge_label='$20 a month, billed annually as one payment of $240' if variant == 'card_on_file' else None)
    assert 'Friday, August 8' in email['html_body']
    assert 'Friday, August 8' in email['text_body']


def test_no_card_copy_states_the_price():
    """Both cadences, monthly frame, no annual total. She has no card, so no
    charge is coming and there is no real number to be honest about; "$240"
    here would only make the same price read as expensive."""
    email = build_trial_ending_email('no_card', 'Sarah', 'Friday, August 8')
    assert '$9.99 a month, billed annually' in email['html_body']
    assert '$12.99 a month' in email['html_body']
    assert '240' not in email['html_body']


def test_trial_end_label_renders_in_the_customers_timezone():
    """A naive UTC trial end late in the day is still the PREVIOUS day in
    Los Angeles, and the copy must name the day her digests actually stop."""
    utc_end = datetime(2026, 8, 8, 3, 0, 0)
    assert trial_end_label(utc_end) == 'Saturday, August 8'
    assert trial_end_label(utc_end, 'America/Los_Angeles') == 'Friday, August 7'


def test_cta_urls_point_at_real_routes():
    """The no-card CTA must land on the add-card page, the card-on-file CTA on
    the page that hosts the Manage-subscription form (/billing/portal is
    POST-only and cannot be linked from an email)."""
    from email_service import (TRIAL_ENDING_ADD_CARD_URL,
                               TRIAL_ENDING_MANAGE_URL)
    assert TRIAL_ENDING_ADD_CARD_URL.endswith('/billing/setup-required')
    assert TRIAL_ENDING_MANAGE_URL.endswith('/settings/account')

    ask = build_trial_ending_email('no_card', 'Sarah', 'Friday, August 8')
    assert TRIAL_ENDING_ADD_CARD_URL in ask['html_body']
    notice = build_trial_ending_email('card_on_file', 'Sarah', 'Friday, August 8',
                                      charge_label='$20 a month, billed annually as one payment of $240')
    assert TRIAL_ENDING_MANAGE_URL in notice['html_body']
    assert TRIAL_ENDING_ADD_CARD_URL not in notice['html_body']
