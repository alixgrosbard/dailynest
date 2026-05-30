# First digest after onboarding + zero-kids nudge — design

**Date:** 2026-05-29
**Status:** shipped

## Problem

The first digest a new user ever saw was the **welcome digest**, fired at the
OAuth callback — *before* they added their kids. So the first impression was a
generic everything-summary with zero kid context, which read as "this is the
product." Separately, that welcome fire could **double-send** when the OAuth
callback ran twice (the recurring re-consent / browser-retry behavior): its
guards ("already has a digest?" + "one running?") were best-effort and raced.

## Decisions

1. **No immediate welcome.** Remove the OAuth-time fire entirely. Users who
   connect Gmail but never finish onboarding get the existing 24h rescue
   emails, not a hollow digest.
2. **First digest fires at end of onboarding** (`onboarding_complete` → 1, end
   of `/onboard/schedule`), for **all** users, pre-payment, via the rich path
   (30-day backfill + 24h digest). Kids are set by then → kid-aware first email.
3. **Atomic single-fire guard** replaces the best-effort dedup.
4. **Zero-kids users still get a digest**, plus a dismissable in-digest nudge to
   add kids (14-day snooze, mirrors the partner-nudge pattern).
5. **Rescue copy:** the incomplete-onboarding email no longer says "Your first
   digest is waiting" (nothing's generated until they finish) → reworded to
   "Finish setup and your first digest goes out within minutes." Abandoned-
   billing keeps the original (those users finished onboarding, so it's apt).

## Implementation

- **DB** (`database.py`): two nullable `users` columns inline in `_init_db()` —
  `first_digest_started_at`, `kids_nudge_dismissed_at`. `claim_first_digest()`
  (atomic `UPDATE … WHERE first_digest_started_at IS NULL`, returns
  `rowcount==1`) + `release_first_digest()` (reset to NULL on failure).
  `kids_nudge_dismissed_at` added to `update_user` allowed fields.
- **Helper** (`web_server.py`): `_fire_first_digest_async(user_id, source)` —
  claim → daemon thread → 30-day backfill (alert on fail) → digest (alert +
  release on fail). Replaces the duplicated welcome / grandfathered / billing
  send logic. Called from `/onboard/schedule` (all users) and `/billing/success`
  (no-ops via the claim). OAuth-callback fire removed.
- **Digest** (`digest_sender.py`): `_v2_render_add_kids_top_callout()` renders in
  the TIPS block when the household has 0 kids and the nudge isn't snoozed.
  `signed_nudge_dismiss_url` / `verify_nudge_dismiss_token` (HMAC over
  SECRET_KEY, same pattern as `signed_email_url`). Dismiss route
  `GET /digest/nudge/<nudge>/dismiss` sets `kids_nudge_dismissed_at`.
- **Email** (`email_service.py`): `_build_rescue_v2_html/_text` headline
  parameterized (defaults preserve abandoned-billing); incomplete-onboarding
  passes the reworded copy.

## Tests

`tests/test_first_digest.py` (18): claim atomicity + release; helper single-fire
across overlapping triggers; onboarding fires once (grandfathered → dashboard,
paid → Stripe); OAuth fires nothing; zero-kids callout renders / hidden-with-kids
/ snoozed / reappears-after-14d; signed dismiss token roundtrip + route; rescue
copy reworded (incomplete) vs preserved (billing).

Full suite: 713 passed (was 695), no new failures.
