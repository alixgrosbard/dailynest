# VIP signup: Genna (Baron.genna@gmail.com) — read before touching anything on her account

**Founder, 2026-09-02:** "very important potential customer ... it's critical ... we have one shot with her."

This is not a normal signup. Treat every letter she gets as the product's job interview.
Any session (Claude, Cursor, Codex) that sees her name in a log, a parked-letter review,
a QA report, or a Stripe event should stop and read this file.

## Who she is to us

- A friend-of-the-founder prospect who was handed the `DAILYNEST-FRIENDS` code
  (Stripe promotion code on coupon `2oiDuE73`, "Friends of DailyNest", **100% off, forever**).
- She has not signed up yet as of this writing. Alix will tell her when.
- One shot. If her first two letters are wrong, she is gone and so is her word of mouth.

## What would have broken her signup (and the fix on this branch)

1. **No place to type the code.** The back-to-school sale (through 2026-09-15) auto-applies
   its coupon at checkout, and Stripe refuses a Checkout session that carries both an
   auto-applied coupon and the customer-typed code box. So until Sep 16 there is no box.
2. **The coin flip.** The card-before-trial experiment assigns half of new accounts to a
   no-card arm that never sees checkout until day 30. Her code would have had nowhere to go
   for a month, and she would get the "add a payment method" nag on day 26.

`vip_signups.py` fixes both for a named list only:
- `VIP_SIGNUP_EMAILS` (comma-separated) — a listed address is never an experiment subject
  (like a grandfathered account) so she always meets checkout at signup.
- `VIP_PROMO_CODE` — the Stripe promotion code string applied for her automatically at
  checkout, replacing the sale coupon. If it cannot be resolved she gets the code box instead.
- Unset = byte-identical for everyone. Both registered on `/admin/flags`.

**To turn on (Render env, web service):** `VIP_SIGNUP_EMAILS=baron.genna@gmail.com`,
`VIP_PROMO_CODE=DAILYNEST-FRIENDS`. Needs a deploy in a quiet window (02:00–08:00 UTC).

**If she signs up before this ships:** apply the coupon by hand in Stripe
(Customers → her subscription → add coupon `2oiDuE73`). Do it the same hour.

## What "perfect" means for her first two letters

Graded off the **Resend HTML** she actually receives, never the plain text, never a log line.

- Right kids on every row. No other family's child named. No high-school row on a little kid.
- No duplicate rows (same fact from two emails is one row).
- No stale summer to-dos (camp tipping, June registrations) in a September letter.
- Every dated row on the right day; no "Ongoing" row whose date sits in its description.
- Every "See email" button opens the email it claims to.
- The subject and the opening line match the body.

The first two letters are built early and parked (`FIRST_LETTER_FREEZE`, ON in prod). The
parked-letter review email lists their rows and flags. If a letter is wrong, use the signed
discard link in that email to rebuild it before its slot. Do not let a flagged letter ship
to her because "it sends either way."

## What to watch after she signs up

- Stripe: customer exists, subscription is trialing with the Friends coupon attached.
- Resend: the "You're set" email, then her first letter at her chosen slot.
- The founder check-in email (`FOUNDER_CHECKIN_ENABLED`) two hours after letter 1 and after
  letter 5, if that flag is on.
- The deep review of her first two letters (`FIRST_LETTERS_DEEP_COUNT`, default 2) should
  produce a founder report for each. If there is no report, the review did not run.

## Owner

Claude Code session `claude/genna-onboarding-experience-jbns9k` is watching Stripe and Resend
for her every six hours and will grade her letters as they land. Cursor Tasks card:
"Genna's signup: make sure her friends code works and she meets checkout".

SUNSET: delete this file and her address from `VIP_SIGNUP_EMAILS` once she is a paying
(well, free-forever) customer with five clean letters behind her.
