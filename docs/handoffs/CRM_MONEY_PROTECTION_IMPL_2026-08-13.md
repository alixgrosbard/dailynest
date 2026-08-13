# CRM money-protection implementation (2026-08-13)

**This PR is session 3 only.** Do not add onboarding Emails 1–6, catch-up,
retention 13/16–20, drip unpause, or Postgres rehearsal here. Those are
later sessions on later branches. Two agents must not edit
`web_server.py` / `drip_scheduler.py` at once.

| Session | Job | Where |
|---|---|---|
| 1 | Spec + challenge (docs only) | [PR #4](https://github.com/alixgrosbard/dailynest/pull/4) — `cursor/go-forward-strategy-a28c` |
| 2 | Last 7 Meg / Becky digests | Cursor desktop + Resend. Read-only. No branch. |
| 3 | Emails 7–9, 14–15, 21–24 | **This PR (#5).** Flag off. No catch-up. |
| 4 | Onboarding + catch-up dry-run | New branch after this PR is reviewable. Not in parallel with 3. |
| 5 | Retention 13, 16–20 | After metrics exist. |
| 6 | Postgres rehearsal | Separate on purpose. |

Built from the founder-approved spec
`docs/handoffs/CRM_EMAIL_LIFECYCLE_FINAL_2026-08-12.md`.

**Not in this change:** onboarding Emails 1–6, catch-up Email 6, retention 13/16–20, drip 8 unpause, production deploy, flag flip.

Flag: `CRM_MONEY_PROTECTION_ENABLED`, default OFF, read at call time.
Rollback = unset the env var. No catch-up send. No production activation.

Sunset: retire the flag (make this the only path, delete the one-email
reconnect send) once ON two clean weeks with no duplicate sends and a
recorded Stripe-dunning ownership decision.

## How to flip (later, founder call)

1. Inventory Stripe Customer emails (failed payment, receipts, cancel).
   Emails 21–23 likely duplicate Stripe dunning. Decide DailyNest vs Stripe
   **before** flipping; implementing both is the default-OFF risk, not a
   reason to skip the code.
2. Confirm `STRIPE_PRICE_ID` is the live annual (or monthly) list price.
   Email 14 will **skip** rather than invent `$240`.
3. Set `CRM_MONEY_PROTECTION_ENABLED=1` on the **web** service only.
   Do **not** set `CRM_EMAILS_PAUSED=0`. Do **not** set
   `REAUTH_RESCUE_ENABLED` or `TRIAL_ENDING_EMAIL_ENABLED` — this flag
   replaces those two paths.
4. Re-check `/health` after the env-var restart; deploys are manual and
   an env save may or may not pick up branch tip.
5. Watch `lifecycle_sends` (`send_status='sent'`) and Resend. A Resend id
   is not inbox-delivery proof; it is the audit trail.

Do **not** send the pause-cohort catch-up (Email 6). Do **not** unpause
nurture. Drip 8 HTML vs text is still a ship-blocker for any nurture
resume (HTML teaches See email / + Calendar / Hide; plain text still
teaches Edit / Who's got it / Dismiss).

## Architecture

Extends existing senders. No parallel CRM mailer.

| Piece | Where |
|---|---|
| Copy + processors | `lifecycle.py` |
| Unique send log | `lifecycle_sends` (`user_id, campaign, step, episode_id`) |
| Reconnect episode | `users.reconnect_episode_id` |
| Payment episode | `users.payment_dunning_episode_id` / `_started_at` |
| Hourly bundle | `lifecycle.process_money_protection` (APScheduler) |
| Reconnect dispatch | `drip_scheduler.process_reauth_rescue` phase 2 + `main._maybe_send_reauth_email` |
| Trial dispatch | `drip_scheduler.process_trial_ending_emails` (exempt from CRM pause when this flag is on) |
| Stripe | `billing.handle_webhook`: `invoice.payment_failed`, `invoice.paid`, `customer.subscription.deleted` |

When the flag is **off**, existing one-email reconnect (`REAUTH_RESCUE_ENABLED`)
and old trial-ending (`TRIAL_ENDING_EMAIL_ENABLED` + `CRM_EMAILS_PAUSED`) are
unchanged.

## Hierarchy exception (founder-agreed)

The spec said: if Gmail is disconnected, suppress lifecycle and send only
the 3 reconnect emails. **Billing/trial still send during a disconnect.**
A charge tomorrow is still her problem. Onboarding and retention stay
suppressed (those modules are not wired here).

## Emails

| # | Campaign / step | Trigger | Delay | Who | CTA | DailyNest vs Stripe |
|---|---|---|---|---|---|---|
| 7 | `reconnect` / `reconnect_1` | Gmail auth dead (`reauth_required_at`) | Immediate (in-pipeline + hourly) | Paused, active | Reconnect Gmail → `/auth/google?force_consent=1` | DailyNest only |
| 8 | `reconnect` / `reconnect_2` | Still paused | +2 days after #7 | Same episode | same | DailyNest only |
| 9 | `reconnect` / `reconnect_3` | Still paused | +5 days after #8 | Same episode, then **stop** | same | DailyNest only |
| 14 | `trial` / `trial_14_no_card` | `trial_ends_at` in 7 days | Window `(now, now+7d]` | No `stripe_subscription_id`. Skip grandfathered / inactive. Skip if list price unreadable. | Add payment method → `/billing/setup-required` | DailyNest. Amount from Stripe `Price.retrieve(STRIPE_PRICE_ID)`, never hardcoded |
| 15 | `trial` / `trial_15_card` | `trial_ends_at` in 1 day | Window `(now, now+1d]` | Has subscription. Real charge label required (same helper as the old courtesy notice). Stamps `trial_ending_courtesy_sent_at` | Manage membership → `/settings/account` | DailyNest. Amount from her live subscription |
| 21 | `payment_failure` / `payment_21` | `invoice.payment_failed` | Immediate | Mapped via Stripe customer | Update payment → `/settings/account` | **Conflict:** Stripe Customer dunning may also send. Inventory before flip |
| 22 | `payment_failure` / `payment_22` | Hourly sweep | +3 days after #21 if episode still open | `payment_dunning_episode_id` set; not yet #23 | same | same conflict |
| 23 | `payment_failure` / `payment_23` | `invoice.payment_failed` with `next_payment_attempt` null | Immediate (after #21 if this is also the first failure) | Last Stripe retry | same | same conflict |
| 24 | `cancellation` / `cancel_24` | `customer.subscription.deleted` | Immediate, **before** household deactivate | One per subscription id | Tell us why → `/settings/account?why=1` | **Conflict:** Stripe may send its own cancel receipt |

`invoice.paid` / `invoice.payment_succeeded` clears the dunning episode so
#22 cannot fire after a recovered card. Clearing a stamp is not a customer
email and runs even when the flag is off.

## Reconnect episodes

- `mark_reauth_required` mints `reconnect_episode_id` if empty.
- Real reconnect (`clear_reauth`) clears pause + email stamp + episode id.
  A later disconnect is a new episode (3 emails again).
- Admin unpause (`keep_email_stamp=True`) clears only `reauth_required_at`.
  Episode id stays so a still-dead token cannot restart email 1.

## Idempotency

Unique `(user_id, campaign, step, episode_id)`. A `sent` row blocks a
duplicate job. A `failed` / `claimed` row is retried in place. Resend
`Idempotency-Key` is `lc:{user_id}:{campaign}:{step}:{episode_id}`.

## What this does not do

- Emails 1–6, 10–12, 13, 16–20
- Catch-up for the paused cohort
- Unpausing `CRM_EMAILS_PAUSED`
- Wiring `/settings/account?why=1` as a real one-question form (CTA is
  the account page; the form can come later)
- Postgres method translation in `database_pg.py` (dual-write is OFF;
  Alembic 0029 exists so schema drift stays green)
