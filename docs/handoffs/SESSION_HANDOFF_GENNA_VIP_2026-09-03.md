# Session handoff: take over Genna's VIP signup (2026-09-03)

Paste to a new session: **"Take over Genna's watch. Read
docs/handoffs/SESSION_HANDOFF_GENNA_VIP_2026-09-03.md and
docs/handoffs/VIP_SIGNUP_GENNA_2026-09-02.md, then confirm you have the admin key."**

## The one-line version

Genna (Baron.genna@gmail.com) is a one-shot prospect with the `DAILYNEST-FRIENDS` code
(100% off forever). Alix has NOT told her to sign up yet. Your job: the moment she does,
make sure the code took, then read her first two letters before they send and fix anything
wrong. Grade what actually shipped off the Resend HTML.

## State as of this handoff

- **PR #318** (`claude/genna-onboarding-experience-jbns9k`) is open, not merged, not deployed.
  It adds `vip_signups.py`: a listed email skips the trial-card coin flip and gets the code
  applied at checkout. Without it, until Sep 16 there is NO promo-code box at checkout
  (the back-to-school coupon suppresses it) and half of new signups never see checkout for
  30 days. Tests green (see PR body).
- **Needs before she signs up:** merge #318, set Render env on the web service
  `VIP_SIGNUP_EMAILS=baron.genna@gmail.com` and `VIP_PROMO_CODE=DAILYNEST-FRIENDS`,
  deploy in a quiet window (02:00–08:00 UTC, check `/deploy-safety` first).
- **Fallback if she signs up first:** in Stripe, add coupon `2oiDuE73` (Friends of DailyNest)
  to her subscription by hand within the hour. The promo code is `promo_1TIhiEKHUpzKtnRHF9IHzIek`.
- **Nothing from her yet** in Stripe (customer search) or Resend (no email to her address)
  as of 2026-09-03 01:12 UTC.
- Cursor Tasks card: "Genna's signup: make sure her friends code works and she meets checkout"
  (page `3cf4f2f9-9ec5-817f-8358-e560c6f65d8f`), Lane Site, In progress.

## Watches the OLD session left running (delete them so you don't double up)

Both are Routines on this account; the old session cannot see the admin key, so retire them
with `delete_trigger` once yours are armed:
- `trig_018mLhzYnBRkUgvx3QDSyFuv` — "Check on Genna's signup" (fires 07:14 UTC, re-arms every 6h)
- `trig_01Q7h7HunNqL7MQhXV9YjqE9` — "Grade Sep 3 morning letters for Genna go/no-go" (12:15 UTC once)

Re-create the 6-hour Genna check in YOUR session with `send_later`, and honour the promise
to Alix: a plain go / no-go on letting Genna in, by 9am ET on Sep 3, graded off that morning's
delivered letters (Becky's noon letter on Sep 2 still had stale camp to-dos, a June
registration dated Sep 9, SAT/internship rows on a little kid, another family's child named,
and an "Ongoing" party with its date in the description; duplicates were fixed).

## With the admin key: what to do the moment she signs up

Sign-up signal: Resend email "You're set. First briefing on its way." to her address, or a
Stripe customer with her email, or the "New signup" founder alert.

1. **Stripe:** confirm a subscription exists and carries coupon `2oiDuE73`. If not, add it.
2. **Kids and school:** `/admin/pending-events/<email>?key=…` and the account status
   (`/admin/account-status?key=…&email=…`) to see the roster she typed. Wrong school name or
   missing kid means every letter will be wrong; tell Alix same day.
3. **First letter:** a signup's first digest fires right after onboarding (dual 1.0/2.0,
   graded). Pull it from Resend `get-email` and read the HTML part. Grade against the
   checklist in the VIP doc.
4. **Letters 2 and 3 are parked early** (`FIRST_LETTER_FREEZE`, ON in prod, count 2).
   Read them before their slot: `/admin/freeze?key=…` lists parked letters,
   `/admin/freeze/view?key=…&id=…` shows one. Fix rows with:
   - `/admin/hide-item?key=…` (hide a junk row, recoverable)
   - `/admin/edit-item?key=…` or `/admin/correct-event-title?key=…` (title / kid / date)
   - `/admin/add-event?key=…` (add a missing row; becomes a curated floor row)
   - `/admin/freeze/discard` (POST) then `/admin/freeze/build?key=…&user=EMAIL&execute=1`
     to rebuild and re-park. Dry run first without `execute`.
   Read each route's docstring in `web_server.py` for exact params before calling it.
5. **Deep review reports:** `FIRST_LETTERS_DEEP_COUNT` (default 2) should email Alix a
   report for each of her first two letters. No report = it did not run; say so.
6. **After each send:** re-grade from Resend HTML. Message Alix only when a letter is
   graded or something is wrong. Keep the 6-hour check-in armed until two clean letters.

## Rules that bite here

- Grade the Resend HTML, never the plain text, never a log line.
- Never deploy inside a send window. `curl https://dailynest.io/deploy-safety`.
- Reply to Alix in under 60 words, 4 lines, ELI5, no flag names or file paths.
- Update Cursor Tasks as state changes; write a Production Log row when #318 ships.
