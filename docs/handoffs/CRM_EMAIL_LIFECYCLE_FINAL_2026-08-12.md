FOUNDER-APPROVED SOURCE OF TRUTH. This file supersedes earlier CRM/email lifecycle handoffs where they conflict. Do not alter copy, triggers, suppression rules, or lifecycle behavior without explicit founder approval.

Saved 2026-08-13 from the Google Doc
https://docs.google.com/document/d/1-SyT9H5yLZcw4A-YGlu3qaAyXd9uBqbanSHdtR3ET-c
(CMO working draft • August 12, 2026 • Editable launch copy).

Copy below is transcribed as approved, with three founder-approved nits applied 2026-08-13:
- Email 2 / Email 6: button labels are **See email** and **+ Calendar** (match the live digest, not "See the original email" / "+Calendar").
- Email 5: "four things" (the email has four bullets, not five).
- Section 8: do not send a generic monthly newsletter; Email 16 stays a 4–6 week value receipt.

Do not "improve" other wording in this file.

Conflicts with live product (Stripe-owned mail, already-built senders, drip 8 HTML vs text, Email 3 CTA vs texting-on-dashboard) are listed in `docs/reviews/CRM_AND_DIGEST_CHALLENGE_2026-08-13.md`. Flag those in the implementation PR. Do not silently change this copy or the product to make them match.

Money-protection implementation (Emails 7–9, 14–15, 21–24) is in `lifecycle.py`, gated on `CRM_MONEY_PROTECTION_ENABLED` (default OFF). See `docs/handoffs/CRM_MONEY_PROTECTION_IMPL_2026-08-13.md`.

---

# DailyNest Email Lifecycle System

CMO working draft • August 12, 2026 • Editable launch copy

Current decisions reflected here: exactly 3 Gmail-disconnect emails, then stop; no digest-delay email; the first briefing arrives at the customer’s first scheduled digest time, not immediately after signup.

Purpose. Put the entire lifecycle in one place so DailyNest can restart customer communications without dumping a backlog of “welcome” emails on people who joined during the pause.

## 1. How the restart works

DailyNest should run two onboarding tracks: one for future new customers and one compressed catch-up track for customers who already onboarded while the drip was paused.

### Track A — Future new customers

- Day 0: Welcome / what happens now.
- After first scheduled digest: How to get the most from your briefing.
- Day 4: Text things to DailyNest.
- Day 9: Share DailyNest / add another inbox.
- Day 16: 60-second account checkup.
- Roughly Day 23: Trial value recap.
- 7 days before trial end: payment-method reminder, only if no card is on file.
- 1 day before charge: billing reminder.
- Then move to paid retention.

Only the welcome email is purely time-based. The second email waits until the customer has actually received a scheduled briefing.

### Track B — Customers who joined during the pause

Do not drop them into Day 9 or Day 16 based on signup date. They never received the earlier education, so that would feel arbitrary. Instead, start them with a compressed catch-up email based on what they have actually done.

- Restart Day 0: “A few DailyNest things you may have missed.”
- +4 days: texting email, only if they have not activated or used texting.
- +9 days: household sharing / second inbox, only if not already configured.
- +16 days: account checkup.
- Then move them into normal retention.

Exceptions: if trial ends within 10 days, send the catch-up once and then prioritize trial/billing emails. If Gmail is disconnected, suppress lifecycle email entirely and send only the 3 reconnect emails.

## 2. Send hierarchy

1. Account/service issue
2. Billing/trial deadline
3. Onboarding
4. Retention / feature education

A lower-priority email is suppressed while a higher-priority state is active. Example: a disconnected customer should not receive a feature email about texting; they should receive the reconnect sequence only.

## 3. New-customer onboarding

### EMAIL 1 — Welcome

**Trigger:** Onboarding completed
**Send:** Immediately

**Subject:** You’re all set with DailyNest

Hi {{first_name}},

DailyNest is set up and ready to go.

Your first briefing will arrive at your next scheduled delivery time. From there, DailyNest will keep turning school and activity emails into one clear briefing.

A few things worth knowing:

• DailyNest has read-only access to Gmail, and your data is never sold.
• Your briefing time can be changed anytime in your Dashboard. You can also pause Digests when you’re on vacation, add recipients, and more.
• If something doesn’t look right, just reply to any DailyNest email. A real person will help.

That’s it. We’ll take it from here.

The DailyNest team

**CTA:** View my DailyNest settings

### EMAIL 2 — After the first briefing

**Trigger:** First successful scheduled digest
**Send:** About 2–4 hours after it arrives

**Subject:** A few things you can do with your DailyNest briefing

Hi {{first_name}},

Now that you’ve received your first DailyNest briefing, here are the buttons worth knowing in the Digest:

See email
Need more context? Open the source email directly from the item in your Digest.

+ Calendar
Tap “+ Calendar” to add an event from your Digest to your calendar.

Hide
Tap “Hide” when something isn’t useful so it stops appearing in your Digest.

Something look wrong? Just reply to the briefing. A real person reads those replies.

The DailyNest team

**CTA:** View my DailyNest

### EMAIL 3 — Texting

**Trigger:** Day 4 after onboarding
**Suppress if:** Customer has already successfully used texting

**Subject:** The stuff that never makes it to Gmail

Hi {{first_name}},

Not everything kid-related arrives by email.

A screenshot from the class WhatsApp.
A flyer on the school door.
A text from another parent.
Something you suddenly remember at 10:30 p.m.

You can send those things to DailyNest too.

Text a screenshot, photo or quick note, and DailyNest can pull the useful information into the same system as your school emails.

The DailyNest team

**CTA:** Set up texting (links to Dashboard)

### EMAIL 4 — Household

**Trigger:** Day 9 after onboarding
**Suppress if:** Relevant household capabilities are already fully configured

**Subject:** Share the load

Hi {{first_name}},

DailyNest doesn’t have to be a one-parent operation.

You can send the same DailyNest briefing to a partner or other caregiver so everyone is looking at the same information.

And if kid-related email goes to another parent’s Gmail too, that inbox can be connected separately so DailyNest can use information from both.

Two different things:

Receive the briefing: no Gmail connection required.
Add another inbox: that person needs to connect their Gmail.

Less “I thought you saw that email.”

The DailyNest team

**CTA:** Set up my household

### EMAIL 5 — Account checkup

**Trigger:** Day 16 after onboarding

**Subject:** A 60-second DailyNest checkup

Hi {{first_name}},

Now that DailyNest has been running for a couple of weeks, it’s worth checking four things:

• Are all the right children listed?
• Are the important school and activity senders showing up?
• Is the briefing arriving at the right time?
• Should anyone else receive it?

It takes about a minute.

The DailyNest team

**CTA:** Check my DailyNest

## 4. Paused-cohort catch-up

### EMAIL 6 — Catch-up email

**Trigger:** CRM restart day for active pause-cohort customers who have already received at least one briefing
**Suppress if:** Disconnected Gmail, canceled account, or payment problem

**Subject:** A few DailyNest things you may have missed

Hi {{first_name}},

We paused our onboarding emails for a few weeks while we made some updates, so you may have started using DailyNest without getting the usual tips.

Here are the most useful things to know:

Your briefing is yours to control.
See email, hide things that aren’t useful, and change your delivery time anytime.

You can text DailyNest too.
Send a screenshot, flyer, photo or quick reminder when kid information comes from somewhere other than Gmail.

You can share the load.
Add someone to receive the same briefing, or connect another parent’s Gmail if important information goes there too.

And if anything ever looks wrong, reply to a DailyNest email. A real person will see it.

We’ll send a few short tips over the next couple of weeks, then get out of your inbox.

The DailyNest team

**CTA:** View my DailyNest

Implementation note: After this, send Email 3 at +4 days if texting is unused, Email 4 at +9 days if household setup is incomplete, and Email 5 at +16 days. Do not send Emails 1–2 retroactively. If the trial ends within 10 days, send this catch-up email once, skip the remaining onboarding tips, and prioritize trial/billing communications.

## 5. Gmail disconnection — exactly 3 emails

### EMAIL 7 — Reconnect #1

**Trigger:** DailyNest determines Gmail authorization is no longer working
**Send:** Immediately

**Subject:** DailyNest needs your Gmail reconnected

Hi {{first_name}},

DailyNest can no longer access {{inbox_email}}, so new email from that inbox isn’t being included.

Reconnect Gmail to restore coverage.

It should only take a minute.

The DailyNest team

**CTA:** Reconnect Gmail

### EMAIL 8 — Reconnect #2

**Send:** 2 days later if still disconnected

**Subject:** Your Gmail is still disconnected from DailyNest

Hi {{first_name}},

A quick reminder that DailyNest still can’t access {{inbox_email}}.

Until it’s reconnected, information arriving in that inbox won’t be available to DailyNest.

The DailyNest team

**CTA:** Reconnect Gmail

### EMAIL 9 — Reconnect #3

**Send:** 5 days after Email 8 if still disconnected

**Subject:** Last reminder to reconnect DailyNest

Hi {{first_name}},

One last reminder: {{inbox_email}} is still disconnected from DailyNest.

We won’t keep emailing you about it.

Whenever you’re ready, reconnect Gmail and DailyNest can start using new school and activity email from that inbox again.

The DailyNest team

**CTA:** Reconnect Gmail

Implementation note: After this email, stop. If the customer later reconnects, lifecycle communications may resume.

## 6. Incomplete signup

### EMAIL 10 — Gmail not connected

**Trigger:** Account created but Gmail connection not completed
**Send:** About 2 hours later

**Subject:** Finish setting up DailyNest

Hi {{first_name}},

You started setting up DailyNest but haven’t connected Gmail yet.

That’s the step that lets DailyNest find school and activity email and turn it into your daily briefing.

Pick up where you left off.

The DailyNest team

**CTA:** Continue setup

### EMAIL 11 — Gmail not connected follow-up

**Send:** Next morning if still incomplete

**Subject:** Still want to try DailyNest?

Hi {{first_name}},

If you’d still like to try DailyNest, your setup is waiting.

Connect Gmail, finish the few setup steps, and your first briefing will arrive at your next scheduled delivery time.

The DailyNest team

**CTA:** Finish setting up DailyNest

Implementation note: Then stop.

### EMAIL 12 — Gmail connected, onboarding unfinished

**Trigger:** Gmail connected but required onboarding unfinished
**Send:** About 2 hours later

**Subject:** You’re almost done setting up DailyNest

Hi {{first_name}},

Gmail is connected. There are just a couple of setup steps left before DailyNest can start sending your briefing.

Pick up exactly where you left off.

The DailyNest team

**CTA:** Finish setup

Implementation note: One send only; do not build a long abandonment series.

## 7. Trial conversion

### EMAIL 13 — Trial value recap

**Trigger:** About 7–10 days before trial ends

**Subject:** Your first few weeks with DailyNest

Hi {{first_name}},

You’ve had DailyNest running for a few weeks now.

So far, your DailyNest briefings have included:

{{verified_items_in_briefings}} events and to-dos
{{#if reminders_sent}}{{reminders_sent}} reminders sent{{/if}}
{{#if briefing_recipients}}{{briefing_recipients}} people receiving your briefing{{/if}}

Your trial continues through {{trial_end_date}}.

No action needed if you’d like to keep DailyNest.

The DailyNest team

**CTA:** View my account

Implementation note: Use only metrics DailyNest can definitively support from customer-visible records.

### EMAIL 14 — Payment-method reminder

**Trigger:** 7 days before trial ends, only if no payment method is on file

**Subject:** Add a payment method to keep DailyNest

Hi {{first_name}},

A billing heads-up:

Your DailyNest free trial ends on {{trial_end_date}}.

If you’d like to keep DailyNest after the trial, add a payment method before then. Your membership is {{billing_amount}} for {{billing_period_description}}, with the first charge on {{charge_date}}.

If you don’t want to continue, no action is needed.

Your trial will end and you won’t be charged.

The DailyNest team

**CTA:** Add payment method

### EMAIL 15 — One-day billing notice

**Trigger:** 1 day before charge, only if a payment method is on file

**Subject:** Your DailyNest membership starts tomorrow

Hi {{first_name}},

Your DailyNest free trial ends tomorrow.

Amount: {{billing_amount}}
Charge date: {{charge_date}}
Membership: {{billing_period_description}}

No action is needed to continue.

You can manage or cancel your membership online anytime before the charge.

The DailyNest team

**CTA:** Manage membership

## 8. Paid-customer retention

Do not send a generic monthly newsletter. Retention should mostly happen because the product works. Email 16 is a 4–6 week value receipt (not a newsletter), suppressed if another lifecycle or service email recently went out.

### EMAIL 16 — Monthly / periodic value receipt

**Send:** About every 4–6 weeks for healthy paid customers

**Subject:** Your {{month}} with DailyNest

Hi {{first_name}},

A quick look at DailyNest this month:

{{verified_items_in_briefings}} events and to-dos appeared in your briefings
{{#if reminders_sent}}{{reminders_sent}} reminders sent{{/if}}
{{#if briefing_recipients}}{{briefing_recipients}} people receive your briefing{{/if}}

{{personalized_feature_line}}

That’s it. Back to your regularly scheduled lack of inbox management.

The DailyNest team

**CTA:** {{personalized_cta}}

Implementation note: Use one personalized feature line only: texting if unused; add recipient if not shared; connect another inbox if applicable; or “Everything looks good. No homework from us.”

### EMAIL 17 — School-year checkup

**Send:** Send at the beginning and end of the school year, replacing—not stacking with—the periodic value email.

**Subject:** Has anything changed?

Hi {{first_name}},

Kids have an annoying habit of changing schools, teams, teachers, camps and schedules.

At the start and end of the school year, it’s worth giving DailyNest a quick check:

• Children
• Important senders
• Connected inboxes
• Briefing recipients
• Delivery time

If nothing changed, you’re done.

The DailyNest team

**CTA:** Check my setup

## 9. Renewal

### EMAIL 18 — 30-day renewal notice

**Trigger:** 30 days before annual renewal

**Subject:** Your DailyNest membership renews on {{renewal_date}}

Hi {{first_name}},

A heads-up that your DailyNest membership is scheduled to renew on {{renewal_date}}.

Renewal amount: {{renewal_amount}}
Membership period: {{renewal_period}}

No action is needed to continue.

You can review or cancel your membership anytime before renewal.

The DailyNest team

**CTA:** Manage membership

### EMAIL 19 — 7-day renewal reminder

**Trigger:** 7 days before annual renewal

**Subject:** DailyNest renews next week

Hi {{first_name}},

Your DailyNest membership renews on {{renewal_date}} for {{renewal_amount}}.

If you’d like to keep DailyNest, there’s nothing to do.

If not, you can manage your membership online before renewal.

The DailyNest team

**CTA:** Manage membership

### EMAIL 20 — Renewal success

**Trigger:** Successful renewal charge

**Subject:** Your DailyNest membership renewed

Hi {{first_name}},

Your DailyNest membership has renewed.

Amount: {{amount_charged}}
Membership through: {{next_renewal_date}}

Thanks for trusting DailyNest with a small but relentless part of family life.

The DailyNest team

**CTA:** View billing

## 10. Payment failure

### EMAIL 21 — Payment failed

**Trigger:** Payment failure
**Send:** Immediately

**Subject:** We couldn’t renew your DailyNest membership

Hi {{first_name}},

We weren’t able to process the payment for your DailyNest membership.

Update your payment method to keep your account active.

The DailyNest team

**CTA:** Update payment

### EMAIL 22 — Payment still failing

**Send:** +3 days if still failing

**Subject:** Please update your DailyNest payment method

Hi {{first_name}},

We still haven’t been able to process payment for DailyNest.

Update your payment method to avoid an interruption to your membership.

The DailyNest team

**CTA:** Update payment

### EMAIL 23 — Final payment notice

**Send:** Based on actual Stripe/account grace-period logic

**Subject:** Your DailyNest membership needs attention

Hi {{first_name}},

We still haven’t been able to process your DailyNest payment.

If payment isn’t updated by {{service_end_date}}, your membership will end.

The DailyNest team

**CTA:** Update payment

## 11. Cancellation

### EMAIL 24 — Cancellation confirmation

**Trigger:** Subscription canceled
**Send:** Immediately

**Subject:** Your DailyNest membership has been canceled

Hi {{first_name}},

Your DailyNest membership has been canceled.

You’ll continue to have access through {{access_end_date}}.

After that, DailyNest will stop processing new information for your account.

If you’re willing, we’d love to know why you canceled. One question, no survey maze.

Thanks for giving DailyNest a try.

The DailyNest team

**CTA:** Tell us why

Implementation note: Do not send an automatic discount-heavy win-back sequence.

## 12. Launch checklist

- Create an explicit cohort flag or equivalent logic for customers onboarded during the pause.
- On restart day, send Email 6 only to eligible pause-cohort customers who already received at least one briefing.
- Suppress pause-cohort catch-up for disconnected, canceled, or payment-problem accounts. If the trial ends within 10 days, send the catch-up once, then skip the remaining onboarding tips and prioritize trial/billing communications.
- Future signups start with Email 1 after onboarding completion.
- Email 2 fires only after the first successful scheduled digest, never immediately after signup.
- Reconnect sequence is exactly 3 emails and then stops.
- No digest-delay email exists.
- Billing templates pull the actual customer-specific amount and dates from subscription records rather than hard-coded promotional pricing.
- All lower-priority lifecycle emails are suppressed when a higher-priority service or billing state is active.
- All lifecycle sends are recorded with campaign, step, trigger, template version, send status, provider ID, and suppression reason.

DailyNest • Email Lifecycle System • August 2026
