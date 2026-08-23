"""trial_card_required — the card-before-trial 50/50 experiment (2026-08-21).

What this pins:

  1. The kill switch. TRIAL_CARD_EXPERIMENT_ENABLED is default OFF; while
     off, nobody new is assigned an arm and an already-assigned no_card
     user stops skipping the card (user_skips_card=False), which is the
     spec's "force everyone back to card without a deploy."
  2. Sticky assignment. Same user id → same arm forever: the hash is
     deterministic, the DB UPDATE only lands on an empty column, and a
     re-run of assign_on_gmail_connect returns the stored arm untouched.
  3. Eligibility. Grandfathered accounts and accounts that already have a
     Stripe customer are customers, not subjects — never assigned.
  4. Once-only funnel stamps. mark_trial_experiment_event's IS NULL guard
     means the second stamp of any timestamp returns False — that False is
     what keeps the Google Ads trial-start conversion at exactly one per
     subject (a no_card user adding a card on day 28 cannot re-fire it).
  5. The admin readout aggregates by arm with no winner-picking logic.
  6. The billing gate lets a RUNNING no-card trial through and re-walls it
     the moment trial_ends_at passes or the kill switch flips off.
  7. Stripe metadata carries trial_card_required=<arm> (mocked; the helper
     is best-effort and swallows Stripe errors).
"""
import os
import sys
import uuid
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import trial_experiment


FLAG = 'TRIAL_CARD_EXPERIMENT_ENABLED'


NEXT = 'TRIAL_NO_CARD_NEXT'


@pytest.fixture(autouse=True)
def _clean_flag():
    old = os.environ.pop(FLAG, None)
    old_next = os.environ.pop(NEXT, None)
    yield
    if old is None:
        os.environ.pop(FLAG, None)
    else:
        os.environ[FLAG] = old
    if old_next is None:
        os.environ.pop(NEXT, None)
    else:
        os.environ[NEXT] = old_next


def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'trial_exp.db')
    from database import Database
    return Database()


def _mk_user(db, email=None, grandfathered=0, stripe_customer_id=None,
             trial_ends_at=None, user_id=None):
    uid = user_id or str(uuid.uuid4())
    email = email or f'{uid[:8]}@example.com'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active, "
            "grandfathered, stripe_customer_id, trial_ends_at) "
            "VALUES (?, ?, ?, 1, ?, ?, ?)",
            (uid, email, 'g-' + uid, grandfathered, stripe_customer_id,
             trial_ends_at))
        conn.commit()
    return uid


# ---------------------------------------------------------------- module


class TestKillSwitch:
    def test_default_is_off(self):
        assert trial_experiment.experiment_enabled() is False

    def test_on_values(self):
        for v in ('1', 'true', 'YES', 'on'):
            os.environ[FLAG] = v
            assert trial_experiment.experiment_enabled() is True
        os.environ[FLAG] = '0'
        assert trial_experiment.experiment_enabled() is False

    def test_stored_no_card_arm_stops_being_honored_when_off(self):
        """The spec's kill-switch clause: flipping the flag off forces an
        already-assigned no_card user back onto the card wall."""
        user = {'id': 'u1', 'trial_card_arm': 'no_card'}
        os.environ[FLAG] = '1'
        assert trial_experiment.user_skips_card(user) is True
        os.environ[FLAG] = '0'
        assert trial_experiment.user_skips_card(user) is False

    def test_measurement_survives_the_flip(self):
        """in_experiment stays True with the switch off so funnel
        timestamps keep filling in for existing subjects."""
        user = {'id': 'u1', 'trial_card_arm': 'card'}
        assert trial_experiment.in_experiment(user) is True

    def test_card_arm_never_skips_card(self):
        os.environ[FLAG] = '1'
        assert trial_experiment.user_skips_card(
            {'id': 'u1', 'trial_card_arm': 'card'}) is False


class TestArmHash:
    def test_deterministic(self):
        uid = 'some-user-id'
        arms = {trial_experiment.arm_for_user_id(uid) for _ in range(20)}
        assert len(arms) == 1

    def test_roughly_fifty_fifty(self):
        arms = [trial_experiment.arm_for_user_id(f'user-{i}')
                for i in range(2000)]
        no_card = arms.count('no_card')
        # 2000 draws; a fair coin lands in [900, 1100] with p > 0.9999.
        assert 900 < no_card < 1100

    def test_only_two_arms(self):
        assert set(trial_experiment.arm_for_user_id(f'u{i}')
                   for i in range(50)) <= {'card', 'no_card'}


class TestWillSkipCard:
    """The copy-only predictor for a user not yet assigned (the email-first
    funnel renders /onboard/plan before Gmail connect / assignment)."""

    def test_prediction_matches_the_later_assignment(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        predicted = trial_experiment.will_skip_card(db.get_user(uid))
        arm = trial_experiment.assign_on_gmail_connect(db, uid)
        assert predicted == (arm == 'no_card')

    def test_follows_the_stored_arm_when_present(self):
        os.environ[FLAG] = '1'
        assert trial_experiment.will_skip_card(
            {'id': 'u', 'trial_card_arm': 'no_card'}) is True
        assert trial_experiment.will_skip_card(
            {'id': 'u', 'trial_card_arm': 'card'}) is False

    def test_never_predicts_for_ineligible_users(self):
        os.environ[FLAG] = '1'
        # Find an id whose hash says no_card, then show customer status
        # still wins over the prediction.
        uid = next(f'u{i}' for i in range(100)
                   if trial_experiment.arm_for_user_id(f'u{i}') == 'no_card')
        assert trial_experiment.will_skip_card(
            {'id': uid, 'stripe_customer_id': 'cus_1'}) is False
        assert trial_experiment.will_skip_card(
            {'id': uid, 'grandfathered': 1}) is False

    def test_kill_switch_wins(self):
        os.environ[FLAG] = '0'
        assert trial_experiment.will_skip_card(
            {'id': 'u', 'trial_card_arm': 'no_card'}) is False


class TestStoredArm:
    def test_none_for_missing_or_garbage(self):
        assert trial_experiment.stored_arm(None) is None
        assert trial_experiment.stored_arm({'id': 'x'}) is None
        assert trial_experiment.stored_arm(
            {'id': 'x', 'trial_card_arm': 'banana'}) is None

    def test_reads_both_arms(self):
        assert trial_experiment.stored_arm(
            {'trial_card_arm': 'card'}) == 'card'
        assert trial_experiment.stored_arm(
            {'trial_card_arm': ' NO_CARD '}) == 'no_card'


# ------------------------------------------------------------------- db


class TestAssignment:
    def test_new_user_is_assigned_and_logged(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        arm = trial_experiment.assign_on_gmail_connect(db, uid)
        assert arm in ('card', 'no_card')
        assert arm == trial_experiment.arm_for_user_id(uid)
        assert db.get_user(uid)['trial_card_arm'] == arm
        log = db.get_trial_experiment_log(uid)
        assert log['arm'] == arm
        assert log['assigned_at'] is not None
        assert log['gmail_connected_at'] is not None
        assert log['trial_started_at'] is None
        assert log['card_collected_at'] is None

    def test_assignment_is_sticky(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        first = trial_experiment.assign_on_gmail_connect(db, uid)
        # Force the opposite arm onto the row via the module's own setter:
        # it must refuse because the column is already set.
        other = 'card' if first == 'no_card' else 'no_card'
        assert db.set_trial_card_arm(uid, other) is False
        assert trial_experiment.assign_on_gmail_connect(db, uid) == first
        assert db.get_user(uid)['trial_card_arm'] == first

    def test_kill_switch_blocks_new_assignment(self, tmp_path):
        os.environ[FLAG] = '0'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        assert trial_experiment.assign_on_gmail_connect(db, uid) is None
        assert db.get_user(uid)['trial_card_arm'] is None
        assert db.get_trial_experiment_log(uid) is None

    def test_grandfathered_and_existing_customers_are_not_subjects(
            self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        gf = _mk_user(db, grandfathered=1)
        cust = _mk_user(db, stripe_customer_id='cus_123')
        assert trial_experiment.assign_on_gmail_connect(db, gf) is None
        assert trial_experiment.assign_on_gmail_connect(db, cust) is None

    def test_assignment_never_raises(self, tmp_path):
        os.environ[FLAG] = '1'
        db = MagicMock()
        db.get_user.side_effect = RuntimeError('db down')
        assert trial_experiment.assign_on_gmail_connect(db, 'u1') is None

    def test_bad_arm_is_refused(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        assert db.set_trial_card_arm(uid, 'banana') is False


class TestFunnelStamps:
    def test_each_stamp_is_once_only(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        trial_experiment.assign_on_gmail_connect(db, uid)
        for field in ('trial_started_at', 'card_collected_at',
                      'paid_at', 'canceled_at', 'expired_at'):
            assert db.mark_trial_experiment_event(uid, field) is True
            assert db.mark_trial_experiment_event(uid, field) is False

    def test_unknown_field_is_refused(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        assert db.mark_trial_experiment_event(uid, 'arm') is False
        assert db.mark_trial_experiment_event(
            uid, 'x; DROP TABLE users') is False

    def test_record_trial_started_gates_the_conversion(self, tmp_path):
        """True exactly once per subject — that True is the Google Ads
        trial-start conversion; False on the day-28 card add."""
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        trial_experiment.assign_on_gmail_connect(db, uid)
        user = db.get_user(uid)
        assert trial_experiment.record_trial_started(db, user) is True
        assert trial_experiment.record_trial_started(db, user) is False

    def test_non_subjects_never_stamp(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        user = db.get_user(uid)
        assert trial_experiment.record_trial_started(db, user) is False
        assert trial_experiment.record_event(
            db, user, 'card_collected_at') is False


def _ids_for_arm(arm, n):
    found = []
    i = 0
    while len(found) < n:
        uid = f'force-id-{i}'
        if trial_experiment.arm_for_user_id(uid) == arm:
            found.append(uid)
        i += 1
        if i > 5000:
            raise AssertionError(f'could not find {n} ids hashing to {arm}')
    return found


class TestForceNext:
    """Founder 2026-08-22: the next N new signups skip the card, then
    the coin flip comes back. Remaining is SQLite — a restart does not
    refill, and the kill switch does not spend a slot."""

    def test_next_five_skip_the_card_even_when_hash_says_card(self, tmp_path):
        os.environ[FLAG] = '1'
        os.environ[NEXT] = '5'
        db = _fresh_db(tmp_path)
        card_ids = _ids_for_arm('card', 6)
        arms = []
        for uid in card_ids:
            _mk_user(db, user_id=uid, email=f'{uid}@example.com')
            arms.append(trial_experiment.assign_on_gmail_connect(db, uid))
        assert arms[:5] == ['no_card'] * 5
        assert arms[5] == 'card'
        assert db.get_trial_force_remaining() == 0
        for uid in card_ids[:5]:
            assert db.get_trial_experiment_log(uid)['forced_no_card'] == 1
        assert db.get_trial_experiment_log(card_ids[5])['forced_no_card'] == 0

    def test_same_env_on_restart_does_not_refill(self, tmp_path):
        os.environ[FLAG] = '1'
        os.environ[NEXT] = '5'
        db = _fresh_db(tmp_path)
        uid = _ids_for_arm('card', 1)[0]
        _mk_user(db, user_id=uid, email=f'{uid}@example.com')
        assert trial_experiment.assign_on_gmail_connect(db, uid) == 'no_card'
        assert db.get_trial_force_remaining() == 4
        trial_experiment.sync_force_quota(db)
        assert db.get_trial_force_remaining() == 4

    def test_unset_cancels_leftover_slots(self, tmp_path):
        os.environ[FLAG] = '1'
        os.environ[NEXT] = '3'
        db = _fresh_db(tmp_path)
        uid = _ids_for_arm('card', 1)[0]
        _mk_user(db, user_id=uid, email=f'{uid}@example.com')
        trial_experiment.assign_on_gmail_connect(db, uid)
        assert db.get_trial_force_remaining() == 2
        os.environ.pop(NEXT, None)
        trial_experiment.sync_force_quota(db)
        assert db.get_trial_force_remaining() == 0

    def test_kill_switch_does_not_spend_a_slot(self, tmp_path):
        os.environ[FLAG] = '0'
        os.environ[NEXT] = '5'
        db = _fresh_db(tmp_path)
        trial_experiment.sync_force_quota(db)
        assert db.get_trial_force_remaining() == 5
        uid = _mk_user(db)
        assert trial_experiment.assign_on_gmail_connect(db, uid) is None
        assert db.get_trial_force_remaining() == 5

    def test_ineligible_users_do_not_spend_a_slot(self, tmp_path):
        os.environ[FLAG] = '1'
        os.environ[NEXT] = '5'
        db = _fresh_db(tmp_path)
        trial_experiment.sync_force_quota(db)
        gf = _mk_user(db, grandfathered=1)
        cust = _mk_user(db, stripe_customer_id='cus_1')
        assert trial_experiment.assign_on_gmail_connect(db, gf) is None
        assert trial_experiment.assign_on_gmail_connect(db, cust) is None
        assert db.get_trial_force_remaining() == 5

    def test_copy_predictor_sees_remaining_slots(self, tmp_path):
        os.environ[FLAG] = '1'
        os.environ[NEXT] = '5'
        db = _fresh_db(tmp_path)
        uid = _ids_for_arm('card', 1)[0]
        _mk_user(db, user_id=uid, email=f'{uid}@example.com')
        user = db.get_user(uid)
        assert trial_experiment.will_skip_card(user) is False
        assert trial_experiment.will_skip_card(user, db) is True
        assert trial_experiment.assign_on_gmail_connect(db, uid) == 'no_card'

    def test_cap_is_twenty(self):
        os.environ[NEXT] = '999'
        assert trial_experiment.force_next_n() == 20
        os.environ[NEXT] = '-3'
        assert trial_experiment.force_next_n() == 0
        os.environ.pop(NEXT, None)
        assert trial_experiment.force_next_n() == 0


class TestFunnelReadout:
    def test_counts_by_arm(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        started = []
        # Assign until both arms have at least 2 subjects.
        while True:
            uid = _mk_user(db)
            arm = trial_experiment.assign_on_gmail_connect(db, uid)
            started.append((uid, arm))
            arms = [a for _, a in started]
            if arms.count('card') >= 2 and arms.count('no_card') >= 2:
                break
        # Stamp trial_started on one user per arm.
        stamped = set()
        for uid, arm in started:
            if arm not in stamped:
                db.mark_trial_experiment_event(uid, 'trial_started_at')
                stamped.add(arm)
        rows = {r['arm']: r for r in db.get_trial_experiment_funnel()}
        assert set(rows) == {'card', 'no_card'}
        for arm in ('card', 'no_card'):
            assert rows[arm]['assigned'] >= 2
            assert rows[arm]['gmail_connected'] == rows[arm]['assigned']
            assert rows[arm]['trial_started'] == 1
            assert rows[arm]['paid'] == 0
            assert rows[arm]['expired'] == 0


class TestRetention:
    """The number the test is judged on: of people whose free month is
    over, who paid. Vanishing (no card, no cancel webhook) must count as
    not-stayed, not as missing data."""

    def _started(self, db, ends_in_days):
        uid = _mk_user(
            db,
            trial_ends_at=(datetime.now() + timedelta(days=ends_in_days)
                           ).isoformat())
        trial_experiment.assign_on_gmail_connect(db, uid)
        db.mark_trial_experiment_event(uid, 'trial_started_at')
        return uid, db.get_user(uid)['trial_card_arm']

    def test_sweep_stamps_expired_when_the_month_is_over(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, _ = self._started(db, -1)
        assert trial_experiment.sweep_expired_trials(db) == 1
        log = db.get_trial_experiment_log(uid)
        assert log['expired_at'] is not None
        assert log['paid_at'] is None
        assert trial_experiment.sweep_expired_trials(db) == 0

    def test_sweep_leaves_people_still_in_the_month_alone(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, _ = self._started(db, 10)
        assert trial_experiment.sweep_expired_trials(db) == 0
        assert db.get_trial_experiment_log(uid)['expired_at'] is None

    def test_sweep_does_not_mark_someone_who_already_paid(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, _ = self._started(db, -1)
        db.mark_trial_experiment_event(uid, 'paid_at')
        assert trial_experiment.sweep_expired_trials(db) == 0
        assert db.get_trial_experiment_log(uid)['expired_at'] is None

    def test_late_card_after_expiry_still_counts_as_stayed(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, arm = self._started(db, -1)
        trial_experiment.sweep_expired_trials(db)
        db.mark_trial_experiment_event(uid, 'paid_at')
        rows = {r['arm']: r for r in db.get_trial_experiment_retention()}
        assert rows[arm]['paid'] == 1
        assert rows[arm]['ended'] == 1
        assert rows[arm]['stay_rate_pct'] == 100.0

    def test_vanished_no_card_pulls_the_stay_rate_down(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, arm = self._started(db, -1)
        trial_experiment.sweep_expired_trials(db)
        rows = {r['arm']: r for r in db.get_trial_experiment_retention()}
        assert rows[arm]['expired'] == 1
        assert rows[arm]['paid'] == 0
        assert rows[arm]['stay_rate_pct'] == 0.0

    def test_still_in_trial_does_not_pull_the_rate_down(self, tmp_path):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, arm = self._started(db, 10)
        rows = {r['arm']: r for r in db.get_trial_experiment_retention()}
        assert rows[arm]['still_in_trial'] == 1
        assert rows[arm]['ended'] == 0
        assert rows[arm]['stay_rate_pct'] is None

    def test_kill_switch_does_not_stop_the_sweep(self, tmp_path):
        """Measurement survives the flip — same rule as the other stamps."""
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid, _ = self._started(db, -1)
        os.environ[FLAG] = '0'
        assert trial_experiment.sweep_expired_trials(db) == 1
        assert db.get_trial_experiment_log(uid)['expired_at'] is not None


# ---------------------------------------------- paid_at webhook race


class TestPaidStampRace:
    """Stripe can say someone paid before we have saved their customer
    id. Stay-rate must still record the stay — checkout.session.completed
    and /billing/success stamp paid_at once the user id is known, and
    the other two handlers recover via the checkout session if they
    arrived first."""

    def _subject(self, tmp_path, arm='no_card'):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        assert db.set_trial_card_arm(uid, arm)
        return db, uid

    def test_helper_stamps_only_when_sub_is_already_active(self, tmp_path):
        db, uid = self._subject(tmp_path)
        import billing
        user = db.get_user(uid)
        assert billing.stamp_trial_paid_if_active(
            db, user, {'id': 'sub_1', 'status': 'trialing'}) is False
        assert db.get_trial_experiment_log(uid)['paid_at'] is None
        assert billing.stamp_trial_paid_if_active(
            db, user, {'id': 'sub_1', 'status': 'active'}) is True
        assert db.get_trial_experiment_log(uid)['paid_at'] is not None
        # once-only
        assert billing.stamp_trial_paid_if_active(
            db, user, {'id': 'sub_1', 'status': 'active'}) is False

    def test_checkout_completed_stamps_paid_when_sub_is_active(
            self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        monkeypatch.setattr(billing.referral_codes, 'referral_flow_enabled',
                            lambda: False)
        monkeypatch.setattr(
            billing.stripe.Subscription, 'retrieve',
            lambda *a, **k: {'id': 'sub_new', 'status': 'active'})
        monkeypatch.setattr(
            billing.stripe.Customer, 'modify', lambda *a, **k: None)
        monkeypatch.setattr(
            billing.meta_capi, 'send_event', lambda *a, **k: True)

        billing._on_checkout_completed({
            'id': 'cs_1',
            'client_reference_id': uid,
            'customer': 'cus_new',
            'subscription': 'sub_new',
        })
        log = db.get_trial_experiment_log(uid)
        assert log['paid_at'] is not None
        assert log['card_collected_at'] is not None
        assert db.get_user(uid)['stripe_customer_id'] == 'cus_new'

    def test_checkout_completed_does_not_stamp_paid_on_trialing(
            self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        monkeypatch.setattr(billing.referral_codes, 'referral_flow_enabled',
                            lambda: False)
        monkeypatch.setattr(
            billing.stripe.Subscription, 'retrieve',
            lambda *a, **k: {'id': 'sub_new', 'status': 'trialing'})
        monkeypatch.setattr(
            billing.stripe.Customer, 'modify', lambda *a, **k: None)
        monkeypatch.setattr(
            billing.meta_capi, 'send_event', lambda *a, **k: True)

        billing._on_checkout_completed({
            'id': 'cs_1',
            'client_reference_id': uid,
            'customer': 'cus_new',
            'subscription': 'sub_new',
        })
        log = db.get_trial_experiment_log(uid)
        assert log['paid_at'] is None
        assert log['card_collected_at'] is not None

    def test_subscription_created_recovers_user_before_customer_is_linked(
            self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        listed = MagicMock()
        listed.data = [{
            'client_reference_id': uid,
            'subscription': 'sub_new',
            'customer': 'cus_new',
        }]
        monkeypatch.setattr(
            billing.stripe.checkout.Session, 'list',
            lambda *a, **k: listed)

        billing._on_subscription_created({
            'id': 'sub_new',
            'customer': 'cus_new',
            'status': 'active',
        })
        assert db.get_trial_experiment_log(uid)['paid_at'] is not None
        assert db.get_user(uid)['stripe_customer_id'] == 'cus_new'

    def test_invoice_paid_recovers_user_before_customer_is_linked(
            self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        listed = MagicMock()
        listed.data = [{
            'client_reference_id': uid,
            'subscription': 'sub_new',
            'customer': 'cus_new',
        }]
        monkeypatch.setattr(
            billing.stripe.checkout.Session, 'list',
            lambda *a, **k: listed)

        billing._on_invoice_paid({
            'customer': 'cus_new',
            'subscription': 'sub_new',
            'amount_paid': 999,
        })
        assert db.get_trial_experiment_log(uid)['paid_at'] is not None
        assert db.get_user(uid)['stripe_customer_id'] == 'cus_new'

    def test_zero_dollar_invoice_still_does_not_count_as_paid(
            self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        listed = MagicMock()
        listed.data = [{
            'client_reference_id': uid,
            'subscription': 'sub_new',
            'customer': 'cus_new',
        }]
        monkeypatch.setattr(
            billing.stripe.checkout.Session, 'list',
            lambda *a, **k: listed)

        billing._on_invoice_paid({
            'customer': 'cus_new',
            'subscription': 'sub_new',
            'amount_paid': 0,
        })
        assert db.get_trial_experiment_log(uid)['paid_at'] is None

    def test_trialing_create_does_not_stamp_even_after_recover(
            self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        listed = MagicMock()
        listed.data = [{
            'client_reference_id': uid,
            'subscription': 'sub_new',
            'customer': 'cus_new',
        }]
        monkeypatch.setattr(
            billing.stripe.checkout.Session, 'list',
            lambda *a, **k: listed)

        billing._on_subscription_created({
            'id': 'sub_new',
            'customer': 'cus_new',
            'status': 'trialing',
        })
        assert db.get_trial_experiment_log(uid)['paid_at'] is None
        # Did not even need to recover — trialing short-circuits first.
        assert db.get_user(uid)['stripe_customer_id'] is None


class TestWebhookStamps:
    """Paid-at races live in TestPaidStampRace. These pin the other
    webhook stamps the 50/50 readout is judged on.

    checkout.session.completed must stamp card_collected_at and must NOT
    stamp trial_started_at: that claim belongs to the browser-return
    path, where the Google Ads conversion can actually fire. A webhook
    racing the redirect would eat it.

    canceled_at is only written from subscription.deleted. A stamp
    exception must never undo the checkout link.
    """

    def _subject(self, tmp_path, arm='no_card', stripe_customer_id=None):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        assert db.set_trial_card_arm(uid, arm)
        if stripe_customer_id:
            db.update_user_billing(uid, stripe_customer_id=stripe_customer_id)
        return db, uid

    def _quiet_checkout(self, monkeypatch, billing, sub_status='trialing'):
        monkeypatch.setattr(billing.referral_codes, 'referral_flow_enabled',
                            lambda: False)
        monkeypatch.setattr(
            billing.stripe.Subscription, 'retrieve',
            lambda *a, **k: {'id': 'sub_exp', 'status': sub_status})
        monkeypatch.setattr(
            billing.stripe.Customer, 'modify', lambda *a, **k: None)
        monkeypatch.setattr(
            billing.meta_capi, 'send_event', lambda *a, **k: True)

    def test_checkout_stamps_card_not_trial_started(self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path)
        import billing
        self._quiet_checkout(monkeypatch, billing)

        billing._on_checkout_completed({
            'id': 'cs_test_1',
            'client_reference_id': uid,
            'customer': 'cus_exp_1',
            'subscription': 'sub_exp',
        })

        log = db.get_trial_experiment_log(uid)
        assert log['card_collected_at'] is not None
        assert log['trial_started_at'] is None
        assert log['paid_at'] is None
        assert db.get_user(uid)['stripe_customer_id'] == 'cus_exp_1'

    def test_checkout_does_not_stamp_a_non_subject(self, tmp_path, monkeypatch):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        import billing
        self._quiet_checkout(monkeypatch, billing)

        billing._on_checkout_completed({
            'id': 'cs_test_2',
            'client_reference_id': uid,
            'customer': 'cus_plain',
            'subscription': 'sub_plain',
        })

        assert db.get_trial_experiment_log(uid) is None

    def test_cancel_stamps_canceled_at(self, tmp_path, monkeypatch):
        db, uid = self._subject(tmp_path, stripe_customer_id='cus_cx')
        import billing
        monkeypatch.setattr(billing, '_deactivate_household', lambda *a, **k: None)
        monkeypatch.setattr(
            'lifecycle.on_subscription_cancelled', lambda *a, **k: None)

        billing._on_subscription_cancelled(
            {'id': 'sub_cx', 'customer': 'cus_cx'})

        assert db.get_trial_experiment_log(uid)['canceled_at'] is not None

    def test_checkout_stamp_failure_does_not_break_the_link(
            self, tmp_path, monkeypatch):
        """A Stripe metadata hiccup must never undo the checkout link."""
        db, uid = self._subject(tmp_path)
        import billing
        self._quiet_checkout(monkeypatch, billing)
        monkeypatch.setattr(
            trial_experiment, 'stamp_stripe_customer',
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('stripe down')))

        billing._on_checkout_completed({
            'id': 'cs_test_3',
            'client_reference_id': uid,
            'customer': 'cus_ok',
            'subscription': 'sub_ok',
        })

        assert db.get_user(uid)['stripe_customer_id'] == 'cus_ok'


# ----------------------------------------------------------- billing gate


class TestBillingGate:
    def _user(self, arm, ends_in_days):
        return {
            'id': 'u1',
            'trial_card_arm': arm,
            'grandfathered': 0,
            'stripe_customer_id': None,
            'trial_ends_at': (
                datetime.now() + timedelta(days=ends_in_days)
            ).isoformat(),
        }

    def test_running_no_card_trial_passes_the_gate(self):
        os.environ[FLAG] = '1'
        from auth import _no_card_trial_open
        assert _no_card_trial_open(self._user('no_card', 10)) is True

    def test_expired_trial_hits_the_card_wall(self):
        """Day 30: trial_ends_at in the past → back to the billing gate.
        That IS the no_card arm's card ask."""
        os.environ[FLAG] = '1'
        from auth import _no_card_trial_open
        assert _no_card_trial_open(self._user('no_card', -1)) is False

    def test_kill_switch_re_walls_no_card_users(self):
        os.environ[FLAG] = '0'
        from auth import _no_card_trial_open
        assert _no_card_trial_open(self._user('no_card', 10)) is False

    def test_card_arm_still_hits_the_card_wall(self):
        os.environ[FLAG] = '1'
        from auth import _no_card_trial_open
        assert _no_card_trial_open(self._user('card', 10)) is False

    def test_missing_trial_end_fails_closed(self):
        os.environ[FLAG] = '1'
        from auth import _no_card_trial_open
        u = self._user('no_card', 10)
        u['trial_ends_at'] = None
        assert _no_card_trial_open(u) is False


# ------------------------------------------------------- stripe metadata


class TestStripeMetadata:
    def test_stamps_the_arm(self):
        fake_stripe = MagicMock()
        with patch.dict(sys.modules, {'stripe': fake_stripe}):
            ok = trial_experiment.stamp_stripe_customer('cus_1', 'no_card')
        assert ok is True
        fake_stripe.Customer.modify.assert_called_once_with(
            'cus_1', metadata={'trial_card_required': 'no_card'})

    def test_refuses_garbage(self):
        assert trial_experiment.stamp_stripe_customer(None, 'card') is False
        assert trial_experiment.stamp_stripe_customer('cus_1', 'x') is False

    def test_swallows_stripe_errors(self):
        fake_stripe = MagicMock()
        fake_stripe.Customer.modify.side_effect = RuntimeError('stripe down')
        with patch.dict(sys.modules, {'stripe': fake_stripe}):
            assert trial_experiment.stamp_stripe_customer(
                'cus_1', 'card') is False


# ----------------------------------------------------- wiring assertions


def _read(path):
    root = os.path.join(os.path.dirname(__file__), '..')
    with open(os.path.join(root, path)) as f:
        return f.read()


class TestWiring:
    def test_assignment_is_wired_into_both_connect_paths(self):
        src = _read('auth.py')
        assert src.count('assign_on_gmail_connect') >= 2, (
            'arm assignment must run after the OAuth callback AND after '
            'the in-app magic-link connect')

    def test_admin_readout_exists_and_picks_no_winner(self):
        src = _read('web_server.py')
        assert '/admin/trial-experiment' in src
        assert 'get_trial_experiment_funnel' in src
        assert 'get_trial_experiment_retention' in src
        route_start = src.index('def admin_trial_experiment')
        route = src[route_start:route_start + 8000]
        for phrase in ('set_trial_card_arm', 'Customer.modify'):
            assert phrase not in route, (
                'the admin readout must be read-only — no auto-winner, '
                'the founder reads the counts and decides')
        assert 'After the free month' in route
        assert 'stay rate' in route.lower()
        assert 'skip the card' in route
        assert 'sync_force_quota' in route

    def test_hourly_expired_sweep_is_wired(self):
        src = _read('web_server.py')
        assert 'sweep_expired_trials' in src
        assert 'trial_experiment_expired_sweep' in src

    def test_real_charges_stamp_paid_zero_invoices_do_not(self):
        src = _read('billing.py')
        start = src.index('def _on_invoice_paid')
        body = src[start:start + 1800]
        assert "record_event(db, user, 'paid_at')" in body
        assert 'amount_paid' in body
        assert '_user_for_stripe_customer' in body
        created = src[src.index('def _on_subscription_created'):
                      src.index('def _on_subscription_created') + 1600]
        assert "status == 'active'" in created
        assert "record_event(db, user, 'paid_at')" in created
        assert '_user_for_stripe_customer' in created
        checkout = src[src.index('def _on_checkout_completed'):
                       src.index('def _on_checkout_completed') + 4500]
        assert 'stamp_trial_paid_if_active' in checkout
        success = _read('web_server.py')
        route = success[success.index('def billing_success'):
                        success.index('def billing_success') + 6000]
        assert 'stamp_trial_paid_if_active' in route

    def test_flag_is_registered(self):
        src = _read('web_server.py')
        assert "'TRIAL_CARD_EXPERIMENT_ENABLED'" in src
        assert "'TRIAL_NO_CARD_NEXT'" in src

    def test_heroes_drop_card_required_during_the_test(self):
        """Every public template that says "Card required" must branch on
        the experiment flag so both arms see the same promise."""
        for path in ('templates/_signup_offer_line.html',
                     'templates/pricing.html',
                     'templates/login.html',
                     'templates/signup/start.html'):
            src = _read(path)
            if 'Card required' in src:
                assert 'trial_card_experiment_on' in src, (
                    f'{path} still shows "Card required" without an '
                    f'experiment branch')

    def test_day30_wall_copy_is_arm_aware(self):
        """A no_card subject at /billing/setup-required is a customer whose
        trial is running (or just ended), not a signup who bailed at Stripe.
        The route must pass an arm-aware card_free_on so the template's
        honest trial-running / trial-expired copy renders instead of
        "you won't be charged for 30 days"."""
        src = _read('web_server.py')
        start = src.index('def billing_setup_required')
        route = src[start:start + 3000]
        assert 'user_skips_card' in route
        assert "card_free_on=" in route

    def test_abandoned_billing_rescue_skips_no_card_subjects(self):
        """The 24h "finish checkout" email matches no_card subjects by
        design (onboarding complete, no Stripe customer) while their trial
        runs. The processor must skip them — without stamping sent_at, so
        a killed experiment re-walls them and the email can become true."""
        src = _read('drip_scheduler.py')
        start = src.index('def process_abandoned_billing_emails')
        body = src[start:start + 6000]
        skip_at = body.index('user_skips_card')
        assert 'for user in eligible_users' in body[:skip_at], (
            'the arm check must be per-user, inside the send loop')
        window = body[skip_at:skip_at + 600]
        assert 'continue' in window
        assert 'mark' not in window.split('continue')[0], (
            'skip must NOT stamp abandoned_billing_email_sent_at')

    def test_plan_render_predicts_the_arm_for_email_first(self):
        """/onboard/plan renders before Gmail connect on the email-first
        path, so the copy branch must use will_skip_card (predicted arm),
        not user_skips_card (persisted only)."""
        src = _read('web_server.py')
        start = src.index("render_template(\n        'onboard/plan.html'")
        window = src[max(0, start - 1500):start]
        assert 'will_skip_card' in window
        assert 'will_skip_card(user, db)' in window

    def test_postgres_mirror_exists(self):
        sql = _read('migrations/sql/0037_trial_card_experiment.sql')
        assert 'trial_card_arm' in sql
        assert 'trial_experiment_log' in sql
        mig = _read('migrations/versions/0037_trial_card_experiment.py')
        assert "revision: str = '0037'" in mig
        assert "down_revision: Union[str, Sequence[str], None] = '0036'" in mig
        exp = _read('migrations/sql/0039_trial_experiment_expired.sql')
        assert 'expired_at' in exp
        mig39 = _read('migrations/versions/0039_trial_experiment_expired.py')
        assert "revision: str = '0039'" in mig39
        assert "down_revision: Union[str, Sequence[str], None] = '0038'" in mig39
        nxt = _read('migrations/sql/0040_trial_experiment_force_next.sql')
        assert 'trial_experiment_meta' in nxt
        assert 'forced_no_card' in nxt
        mig40 = _read('migrations/versions/0040_trial_experiment_force_next.py')
        assert "revision: str = '0040'" in mig40
        assert "down_revision: Union[str, Sequence[str], None] = '0039'" in mig40
