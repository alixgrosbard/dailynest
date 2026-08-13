# CRM onboarding + catch-up (session 4, 2026-08-13)

**This PR is session 4.** Money-protection (session 3 / PR #5) stays on its
own branch; this branch sits on top of it so we reuse `lifecycle_sends`.

| Session | Job | Where |
|---|---|---|
| 3 | Emails 7–9, 14–15, 21–24 | PR #5. Flag off. Not shipped. |
| 4 | Emails 1–6, 10–12 | **This PR.** Flag off. Catch-up dry-run. |
| 5 | Retention 13, 16–20 | After metrics exist. Not here. |

Built from `docs/handoffs/CRM_EMAIL_LIFECYCLE_FINAL_2026-08-12.md`.

## Not shipped

Session 3 is **not on `main` and not live**. Prod `/health` was still
`4300746` when this was built. Do not flip either CRM flag. Do not unpause
`CRM_EMAILS_PAUSED`.

## Flags

- `CRM_ONBOARDING_LIFECYCLE_ENABLED` default OFF. Rollback = unset.
  Exempt from `CRM_EMAILS_PAUSED` (onboarding carve-out).
- `CRM_CATCHUP_EMAIL_ENABLED` default OFF, chained to the flag above.
  Email 6 **logs** who would get it whenever onboarding is on; it **sends**
  only when this second flag is on.

Sunset: retire the onboarding flag once ON two clean weeks with no duplicate
welcomes and a recorded catch-up send (or a decision to never send Email 6).
The catch-up flag can stay as a permanent "never catch-up" kill switch.

## How it maps onto live product

| Spec | What we wired | What we did not double |
|---|---|---|
| Email 1 welcome | `maybe_send_welcome` from `/onboard/plan` | Old `SIGNUP_CONFIRMATION_EMAIL` is skipped while this flag is on |
| Email 2 first briefing | Hourly, ≥2h after first `digest_history` row | — |
| Email 3 texting | Day 4; skip if `sms_opted_in_at` | — |
| Email 4 household | Day 9; skip if 2+ household members or a digest recipient | — |
| Email 5 checkup | Day 16; "four things" | — |
| Email 6 catch-up | Dry-run list of people who already got a briefing and never got Email 1 | No send without `CRM_CATCHUP_EMAIL_ENABLED` |
| Email 10–11 no Gmail | Email-first accounts with no `user_tokens`, 2h then +12h, then stop | — |
| Email 12 Gmail on, setup unfinished | Has tokens, `onboarding_complete=0`, 2h, one send | Old 24h incomplete-onboarding rescue is skipped while the flag is on |

Abandoned-billing (schedule done, no card) is **not** in 10–12. That processor
stays; card-free already no-ops it.

New customers get a clock (`users.onboarding_completed_at`) at Email 1.
Old customers have NULL there, so they cannot accidentally get Emails 2–5
from the new-customer path. They are the Email 6 cohort.

Disconnected Gmail (`reauth_required_at`) suppresses 1–6. Billing/trial from
session 3 still send during a disconnect.

## Do not

- Flip either flag.
- Unpause nurture.
- Send Email 6 to the pause cohort without a founder call.
- Build retention 13/16–20 here.
