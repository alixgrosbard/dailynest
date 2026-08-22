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


@pytest.fixture(autouse=True)
def _clean_flag():
    old = os.environ.pop(FLAG, None)
    yield
    if old is None:
        os.environ.pop(FLAG, None)
    else:
        os.environ[FLAG] = old


def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'trial_exp.db')
    from database import Database
    return Database()


def _mk_user(db, email=None, grandfathered=0, stripe_customer_id=None,
             trial_ends_at=None):
    uid = str(uuid.uuid4())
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
                      'paid_at', 'canceled_at'):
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
        route_start = src.index('def admin_trial_experiment')
        route = src[route_start:route_start + 4000]
        # The route is a read-only readout: it aggregates and renders, it
        # never writes a decision anywhere.
        for phrase in ('set_trial_card_arm', 'mark_trial_experiment_event',
                       'Customer.modify'):
            assert phrase not in route, (
                'the admin readout must be read-only — no auto-winner, '
                'the founder reads the counts and decides')

    def test_flag_is_registered(self):
        assert "'TRIAL_CARD_EXPERIMENT_ENABLED'" in _read('web_server.py')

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

    def test_postgres_mirror_exists(self):
        sql = _read('migrations/sql/0037_trial_card_experiment.sql')
        assert 'trial_card_arm' in sql
        assert 'trial_experiment_log' in sql
        mig = _read('migrations/versions/0037_trial_card_experiment.py')
        assert "revision: str = '0037'" in mig
        assert "down_revision: Union[str, Sequence[str], None] = '0036'" in mig


# ----------------------------------------------------- stripe webhooks


class TestWebhookStamps:
    """The experiment's paid / canceled / card numbers are stamped in the
    Stripe webhook handlers, not the module helpers. A regression here
    makes the 50/50 readout lie and Alix picks the wrong signup path.

    The checkout handler must NOT stamp trial_started_at: that claim
    belongs to the browser-return path, where the Google Ads conversion
    can actually fire. A webhook racing the redirect would eat it.
    """

    def _subject(self, tmp_path, stripe_customer_id=None):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        arm = trial_experiment.assign_on_gmail_connect(db, uid)
        assert arm in ('card', 'no_card')
        if stripe_customer_id:
            db.update_user_billing(uid, stripe_customer_id=stripe_customer_id)
        return db, uid, arm

    def _use_db(self, monkeypatch, db):
        import billing
        monkeypatch.setattr(billing, 'Database', lambda: db)
        monkeypatch.setattr(billing.referral_codes, 'referral_flow_enabled',
                            lambda: False)
        return billing

    def test_checkout_stamps_card_not_trial_started(self, tmp_path, monkeypatch):
        db, uid, arm = self._subject(tmp_path)
        billing = self._use_db(monkeypatch, db)
        stamped = []
        monkeypatch.setattr(
            trial_experiment, 'stamp_stripe_customer',
            lambda customer_id, a: stamped.append((customer_id, a)) or True)

        billing._on_checkout_completed({
            'id': 'cs_test_1',
            'client_reference_id': uid,
            'customer': 'cus_exp_1',
            'subscription': 'sub_exp_1',
        })

        log = db.get_trial_experiment_log(uid)
        assert log['card_collected_at'] is not None
        assert log['trial_started_at'] is None
        assert log['paid_at'] is None
        assert stamped == [('cus_exp_1', arm)]
        # Billing link still lands — experiment stamps must not break checkout.
        assert db.get_user(uid)['stripe_customer_id'] == 'cus_exp_1'

    def test_checkout_does_not_stamp_a_non_subject(self, tmp_path, monkeypatch):
        os.environ[FLAG] = '1'
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        billing = self._use_db(monkeypatch, db)
        stamped = []
        monkeypatch.setattr(
            trial_experiment, 'stamp_stripe_customer',
            lambda *a, **k: stamped.append(a) or True)

        billing._on_checkout_completed({
            'id': 'cs_test_2',
            'client_reference_id': uid,
            'customer': 'cus_plain',
            'subscription': 'sub_plain',
        })

        assert db.get_trial_experiment_log(uid) is None
        assert stamped == []

    def test_paid_at_only_on_trialing_to_active(self, tmp_path, monkeypatch):
        db, uid, _arm = self._subject(tmp_path, stripe_customer_id='cus_pay')
        billing = self._use_db(monkeypatch, db)

        billing._on_subscription_updated(
            {'id': 'sub_pay', 'customer': 'cus_pay', 'status': 'active'},
            previous_attributes={'default_payment_method': 'pm_new'})
        assert db.get_trial_experiment_log(uid)['paid_at'] is None

        billing._on_subscription_updated(
            {'id': 'sub_pay', 'customer': 'cus_pay', 'status': 'active'})
        assert db.get_trial_experiment_log(uid)['paid_at'] is None

        billing._on_subscription_updated(
            {'id': 'sub_pay', 'customer': 'cus_pay', 'status': 'active'},
            previous_attributes={'status': 'trialing'})
        assert db.get_trial_experiment_log(uid)['paid_at'] is not None

        # Once-only: a later conversion-shaped event cannot rewrite the clock.
        first = db.get_trial_experiment_log(uid)['paid_at']
        billing._on_subscription_updated(
            {'id': 'sub_pay', 'customer': 'cus_pay', 'status': 'active'},
            previous_attributes={'status': 'trialing'})
        assert db.get_trial_experiment_log(uid)['paid_at'] == first

    def test_cancel_stamps_canceled_at(self, tmp_path, monkeypatch):
        db, uid, _arm = self._subject(tmp_path, stripe_customer_id='cus_cx')
        billing = self._use_db(monkeypatch, db)
        monkeypatch.setattr(billing, '_deactivate_household', lambda *a, **k: None)

        billing._on_subscription_cancelled(
            {'id': 'sub_cx', 'customer': 'cus_cx'})

        assert db.get_trial_experiment_log(uid)['canceled_at'] is not None

    def test_checkout_stamp_failure_does_not_break_the_link(
            self, tmp_path, monkeypatch):
        """A Stripe metadata hiccup must never undo the checkout link."""
        db, uid, _arm = self._subject(tmp_path)
        billing = self._use_db(monkeypatch, db)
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
