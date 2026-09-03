"""trial_card_required — the card-before-trial 50/50 experiment (2026-08-21).

WHY (founder, paid search): Google Search sends ~50 clicks/day and almost no
trials. Hypothesis: asking for a credit card on top of Gmail OAuth kills cold
traffic. The card stays IF it produces more paid subscribers — that is the
question this experiment answers. Site-side split, never two ad campaigns.

THE SPLIT. After Google auth succeeds (or after the in-app magic-link Gmail
connect), a NEW account is assigned one of two arms by a stable hash of its
user id, so the same human always lands in the same arm:

  card    — today's flow, unchanged. Card collected at Stripe Checkout /
            /billing/setup-required before the trial is active. No charge
            until day 30.
  no_card — payment collection is skipped. The 30-day trial runs on
            users.trial_ends_at alone (stamped at signup, same as the
            card-free trial). The card is asked for on day 30, when the
            billing gate + entitlement gate wall an expired no-card trial.
            Nobody is charged early: the add-card checkout pins Stripe's
            trial_end to the existing clock (billing._trial_end_timestamp).

The arm persists on users.trial_card_arm and, once a Stripe customer exists,
as customer metadata trial_card_required=card|no_card. Funnel timestamps
(assigned / gmail_connected / trial_started / card_collected / canceled /
paid) live in trial_experiment_log; /admin/trial-experiment counts them by
arm. NO auto-winner — the founder reads the numbers and decides.

KILL SWITCH: TRIAL_CARD_EXPERIMENT_ENABLED (default OFF, read at call time).
OFF = nobody is assigned, every stored no_card arm stops being honored, and
every new user is on today's card-first flow — a Render env flip, no deploy.
Stored arms and the log survive the flip so the data is not lost.

FORCE-NEXT: TRIAL_NO_CARD_NEXT (int, default 0, cap 20). When set to N, the
next N *new* eligible subjects skip the card, then the hash resumes. The
remaining count lives in SQLite so gunicorn workers and restarts share it.
Changing the env string ("" → "5") loads a fresh N; the same string on
restart does not refill. Unset/0 cancels leftover slots. Kill switch off
does not spend a slot. SUNSET: delete after the burst (or keep as the
knob for a later "next N").

FLIP PRECONDITION (same as CARD_FREE_TRIAL_ENABLED, enforced softly at the
onboarding call site): ENTITLEMENT_ENFORCEMENT_ENABLED must be ON, or a
no_card trial that lapses keeps receiving digests forever, free.

SUNSET: this is an experiment, not a feature. Retire when the founder picks
a winner: either delete the flag and the no_card branch (card wins) or make
no-card-first the only signup path (no_card wins). Either way the log table
stays as the record of the test.
"""

import hashlib
import os
from datetime import datetime

EXPERIMENT_NAME = 'trial_card_required'
ARM_CARD = 'card'
ARM_NO_CARD = 'no_card'


def _is_vip(email) -> bool:
    """vip_signups.is_vip, fail-open to False. A listed address is never a
    subject of this experiment (2026-09-02, see vip_signups.py)."""
    try:
        import vip_signups
        return vip_signups.is_vip(email)
    except Exception:                                  # noqa: BLE001
        return False


def experiment_enabled() -> bool:
    """TRIAL_CARD_EXPERIMENT_ENABLED — default OFF, read at call time.

    This is both the launch flag and the kill switch: unset/0 forces every
    new signup onto today's card-first flow and stops honoring stored
    no_card arms, without a deploy.
    """
    return (os.environ.get('TRIAL_CARD_EXPERIMENT_ENABLED') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


NEXT_FLAG = 'TRIAL_NO_CARD_NEXT'
NEXT_CAP = 20


def force_next_token() -> str:
    """Raw TRIAL_NO_CARD_NEXT env string. Same string on restart = no refill."""
    return (os.environ.get(NEXT_FLAG) or '').strip()


def force_next_n() -> int:
    """How many new subjects should skip the card in the current burst."""
    raw = force_next_token()
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return 0
    if n < 0:
        return 0
    return min(n, NEXT_CAP)


def sync_force_quota(db) -> None:
    """Apply TRIAL_NO_CARD_NEXT once per distinct env string. Never raises."""
    try:
        db.sync_trial_force_quota(force_next_token(), force_next_n())
    except Exception as e:                             # noqa: BLE001
        print(f"[TrialExperiment] force-quota sync failed (non-fatal): {e}")


def arm_for_user_id(user_id) -> str:
    """Deterministic 50/50: stable hash of the user id, salted with the
    experiment name so a future experiment on the same ids reshuffles.
    The same human (same account) always gets the same arm."""
    digest = hashlib.sha256(
        f'{EXPERIMENT_NAME}:{user_id}'.encode('utf-8')).hexdigest()
    return ARM_NO_CARD if int(digest, 16) % 2 else ARM_CARD


def stored_arm(user):
    """The persisted arm on the user row, or None."""
    if not user:
        return None
    arm = (user.get('trial_card_arm') or '').strip().lower()
    return arm if arm in (ARM_CARD, ARM_NO_CARD) else None


def in_experiment(user) -> bool:
    """True once an arm is persisted. Deliberately NOT gated on the kill
    switch: a subject stays a subject for MEASUREMENT (their funnel rows
    keep filling in) even if the switch is flipped mid-test. Only
    BEHAVIOR (user_skips_card) obeys the switch."""
    return stored_arm(user) is not None


def user_skips_card(user) -> bool:
    """Does this user take the no-card path right now?

    Kill switch wins: with TRIAL_CARD_EXPERIMENT_ENABLED off this returns
    False for everyone — including already-assigned no_card users, who then
    hit today's card wall (that IS "force everyone back to card")."""
    return experiment_enabled() and stored_arm(user) == ARM_NO_CARD


def will_skip_card(user, db=None) -> bool:
    """user_skips_card, extended to a user who is not ASSIGNED yet.

    The email-first funnel renders /onboard/plan BEFORE Gmail connect, so a
    future no_card subject has no stored arm at that render and would read
    card-required copy ("your card isn't charged until day 30") about a card
    form she will never meet. The hash is deterministic on the user id, so
    the arm she WILL get at connect is already knowable — predict it, do not
    persist it (assignment stays at the Gmail-connect moment, where
    gmail_connected_at belongs). When a force-next burst still has slots,
    predict no-card (the next connects spend those slots). Copy-only:
    every behavioral branch keys on user_skips_card and a PERSISTED arm."""
    if not experiment_enabled() or not user:
        return False
    arm = stored_arm(user)
    if arm:
        return arm == ARM_NO_CARD
    # Mirror assign_on_gmail_connect's eligibility: a customer or a
    # grandfathered account will never be assigned, so predict nothing.
    if user.get('grandfathered') or user.get('stripe_customer_id'):
        return False
    if _is_vip(user.get('email')):
        return False
    try:
        if db is not None:
            sync_force_quota(db)
            if db.get_trial_force_remaining() > 0:
                return True
        return arm_for_user_id(user['id']) == ARM_NO_CARD
    except Exception:                                  # noqa: BLE001
        return False


def assign_on_gmail_connect(db, user_id):
    """Assign an arm at the Gmail-connect moment. Returns the arm or None.

    Called right after tokens are stored, from:
      - auth.handle_oauth_callback (new + adopted accounts), and
      - auth._handle_connect_callback (the in-app magic-link connect).

    Eligibility is the guard, not the call site: an existing arm is sticky
    (never reshuffled), a Stripe customer or grandfathered account is a
    customer not a subject, and while the kill switch is off nobody new
    enters. gmail_connected_at is stamped either way for subjects, because
    a no_card user can reconnect Gmail later without re-entering.

    Never raises — assignment must not be able to break a login.
    """
    try:
        user = db.get_user(user_id)
        if not user:
            return None
        existing = stored_arm(user)
        if existing:
            # Sticky. Just make sure the connect moment is on the log.
            db.mark_trial_experiment_event(user_id, 'gmail_connected_at')
            return existing
        if not experiment_enabled():
            return None
        if user.get('grandfathered') or user.get('stripe_customer_id'):
            return None
        if _is_vip(user.get('email')):
            # A VIP signup (vip_signups.py) is not a subject: she must meet
            # checkout at signup so her promo code has somewhere to land.
            print(f"[TrialExperiment] user={user_id} is a VIP signup; not assigned")
            return None
        sync_force_quota(db)
        hashed = arm_for_user_id(user_id)
        arm, forced = db.assign_trial_card_arm(user_id, hashed)
        if not arm:
            return None
        extra = ' forced_no_card' if forced else ''
        print(f"[TrialExperiment] assigned user={user_id} arm={arm}{extra}")
        return arm
    except Exception as e:                            # noqa: BLE001
        print(f"[TrialExperiment] assignment failed (non-fatal) "
              f"user={user_id}: {e}")
        return None


def stamp_stripe_customer(customer_id, arm) -> bool:
    """Write trial_card_required=<arm> onto the Stripe customer's metadata.

    Called wherever a Stripe customer first gets linked to a user (the
    /billing/success sync link and the checkout.session.completed webhook).
    Idempotent — Customer.modify merges the one key. Best-effort: a Stripe
    hiccup must never break the checkout return or the webhook."""
    if not customer_id or arm not in (ARM_CARD, ARM_NO_CARD):
        return False
    try:
        import stripe
        stripe.Customer.modify(
            customer_id, metadata={EXPERIMENT_NAME: arm})
        print(f"[TrialExperiment] stamped customer={customer_id} "
              f"{EXPERIMENT_NAME}={arm}")
        return True
    except Exception as e:                            # noqa: BLE001
        print(f"[TrialExperiment] customer metadata stamp failed "
              f"(non-fatal) customer={customer_id}: {e}")
        return False


def record_trial_started(db, user) -> bool:
    """Stamp trial_started_at once. Returns True only on the FIRST stamp.

    That once-only return is what keeps the Google Ads trial-start
    conversion at exactly one per subject: the card arm stamps at
    /billing/success, the no_card arm stamps at the no-card finalize (or
    the post-onboarding magic-link connect), and a no_card user adding a
    card on day 28 gets False here so /billing/success cannot re-fire."""
    try:
        if not in_experiment(user):
            return False
        return bool(db.mark_trial_experiment_event(
            user['id'], 'trial_started_at'))
    except Exception as e:                            # noqa: BLE001
        print(f"[TrialExperiment] trial_started stamp failed (non-fatal): {e}")
        return False


def record_event(db, user, field) -> bool:
    """Stamp one funnel timestamp (card_collected_at / canceled_at /
    paid_at / gmail_connected_at / expired_at) for an experiment subject.
    Idempotent, never raises."""
    try:
        if not in_experiment(user):
            return False
        return bool(db.mark_trial_experiment_event(user['id'], field))
    except Exception as e:                            # noqa: BLE001
        print(f"[TrialExperiment] {field} stamp failed (non-fatal): {e}")
        return False


def _parse_trial_end(raw):
    """users.trial_ends_at as a naive local datetime, or None."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None) if raw.tzinfo else raw
    try:
        s = str(raw).strip().replace('Z', '+00:00')
        end = datetime.fromisoformat(s)
        if end.tzinfo is not None:
            end = end.replace(tzinfo=None)
        return end
    except Exception:
        return None


def trial_clock_passed(user, now=None) -> bool:
    """True once this user's free month is over."""
    now = now or datetime.now()
    end = _parse_trial_end((user or {}).get('trial_ends_at'))
    return bool(end and now >= end)


def record_expired_if_due(db, user) -> bool:
    """Stamp expired_at if the free month is over and they never paid
    and never canceled. False if they stayed, quit, or are still in it.

    A later card (and paid_at) can still land after this — paid wins in
    the stay-rate readout."""
    try:
        if not in_experiment(user) or not trial_clock_passed(user):
            return False
        log = db.get_trial_experiment_log(user['id'])
        if not log or not log.get('trial_started_at'):
            return False
        if log.get('paid_at') or log.get('canceled_at'):
            return False
        return bool(db.mark_trial_experiment_event(user['id'], 'expired_at'))
    except Exception as e:                            # noqa: BLE001
        print(f"[TrialExperiment] expired stamp failed (non-fatal): {e}")
        return False


def sweep_expired_trials(db, now=None) -> int:
    """Hourly: mark every open trial whose month has ended.

    Measurement-only. Runs even if the kill switch is off, so flipping
    the test off mid-month does not lose the stay-rate. Never raises."""
    now = now or datetime.now()
    stamped = 0
    try:
        for row in db.list_trial_experiment_open_trials():
            user = db.get_user(row['user_id'])
            if not user:
                continue
            # Inject the log's user_id onto the user dict so a missing
            # id key cannot skip a real subject.
            if trial_clock_passed(user, now=now):
                if db.mark_trial_experiment_event(row['user_id'], 'expired_at'):
                    stamped += 1
                    print(f"[TrialExperiment] expired user={row['user_id']} "
                          f"arm={row.get('arm')}")
        if stamped:
            print(f"[TrialExperiment] expired sweep stamped {stamped}")
    except Exception as e:                            # noqa: BLE001
        print(f"[TrialExperiment] expired sweep failed (non-fatal): {e}")
    return stamped
