# DailyNest Customer CRM: Redesign for Review

**Prepared for Alix. Date: July 28, 2026. Status: for your approval.**

This is the whole customer email flow, rewritten. Read it top to bottom. Nothing here has been sent. Nothing here changes until you say go.

---

## 1. What's wrong today, in plain English

The emails we send after someone signs up were written for a version of DailyNest that no longer exists. Two of the five teach buttons we removed (between them, the old Edit, Who's got it, and Dismiss controls). One pointed people at a mailbox that wasn't real. The two-week email lands on the same day the card gets charged $240 and never once mentions the charge, which is the fastest way to earn a chargeback. And then the whole thing just stops. After day 14, a paying customer never hears from us again. If Google quietly drops the connection and her digests stop arriving, we don't tell her. She assumes it's broken, and she cancels. That last one is almost certainly costing us customers right now, silently.

So here's the change. We pause the old sequence (already done, tonight). We rebuild it around the trial, which is the only window that decides anything. **Note added 2026-07-30: the trial is now 30 days, not 14** (founder), so every day-offset in this document was computed against the wrong length and needs recomputing before the sequence resumes. T5, the trial-ending charge notice, was specced for two days before the charge, which is day 28 rather than day 12. Drip 4 ("Your first two weeks") was written as the receipt-of-value moment ON charge day and now lands halfway through the trial. We go quiet for happy paying customers, because the digest itself is the relationship and another email is the opposite of what we sell. And we build the money-protection emails that don't exist yet: the reconnect notice, the renewal heads-up, the failed-payment recovery, and the cancel-save. Fewer emails, each one earning its place.

The rule every email in this document has to pass: it either **proves the product works**, **removes something blocking that proof**, or **protects the money**. If it does none of those three, it doesn't ship.

---

## 2. What's paused right now, and what still sends

Tonight's change (`CRM_EMAILS_PAUSED`, on by default) stopped the nurture sequence and the seasonal blast. It did **not** touch anything a customer actually needs. Customers are not in silence. They still get the product and every message tied to a real event.

| Still sending (untouched) | Paused tonight |
|---|---|
| The daily digest (the product itself) | The 5-email nurture sequence (welcome, how-to, share-the-load, forward-a-PDF, two-weeks) |
| Abandoned-billing rescue (24h after onboarding, never paid) | The seasonal summer-camp blast |
| Incomplete-onboarding rescue (signed in, never finished setup) | |
| Forward-in confirmations (she forwarded a PDF, we reply) | |
| Household / co-parent invites (she invited someone) | |
| The pre-signup demo funnel (before anyone is a customer) | |

The short version for you: **a customer who is using DailyNest normally sees no change at all.** The only thing that stopped is the marketing-shaped follow-up, which was broken anyway.

### One thing that was already silent, before tonight

The reconnect notice is **not** sending, and it wasn't before the pause either. This is the most expensive thing in this document, so read it twice.

When Google drops a customer's connection, here is what happens today. We detect it within the hour. We pause her digest so we stop retrying. We email **you** an alert. We send **her** nothing. Her digests just stop arriving. She has no idea why, and nothing tells her it's fixable in one click.

The email that fixes this is already written, already branded, and its subject line is "Your DailyNest digest is paused. One click brings it back." It has been sitting behind an off-by-default switch (`REAUTH_RESCUE_ENABLED`) this whole time. Verified tonight: `reauth_rescue_enabled()` returns False, so phase 2 of the sweep returns before sending anything.

That means a customer whose connection broke gets silence, then a $240 renewal, then cancels. We would read that as churn. It isn't. It's a switch.

Turning it on is decision 1 below.

---

## 3. The lifecycle map

Every moment a customer could be in, what we send, when, and who gets it. Read the "who" column carefully. Most emails are suppressed for most people. That's the point.

### Trial (day 0 to 14): where the decision happens

| # | Moment | Job | When | Who gets it | Who does NOT |
|---|---|---|---|---|---|
| T1 | Welcome | Prove | 2h after first digest | Everyone who finished onboarding and got a first digest | Stalled onboarding (they get a rescue instead), grandfathered |
| T2 | How to read your digest | Prove | Day 2 | Same as T1 | Same |
| T3 | Day-7 check-in | Prove | Day 7 | Same as T1 | Anyone below the signal threshold sees the no-numbers version, never a padded one |
| T4 | Share with a co-parent | Prove | Day 10 | T1 audience with **zero** recipients added | Anyone who already added a recipient (they get T4-alt) |
| T4-alt | You already shared it | Prove | Day 10 | T1 audience who **has** a recipient | Everyone else |
| T5 | Trial ending + first charge | Protect | 2 days before the REAL charge date, computed per user (see note) | Everyone on a live trial who hasn't cancelled | Already-cancelled, grandfathered |

> **Trial length is not always 14 days. Do not hardcode a day number.**
> `billing.py:200` sets `trial_days = 30` for the `mothersday_2026` and `demo_funnel` cohorts, and 14 for everyone else. A fixed day-12 send would fire 18 days early for those two cohorts and would name the wrong charge date.
> T5 must fire relative to the actual charge date (`subscription.trial_end`, or the stored `users.trial_ends_at`), not a day offset. This is not hypothetical: until 2026-07-16 this same assumption charged demo-funnel signups on day 14 of a promised 30-day trial.

### Onboarding didn't finish: rescue, not nurture

| # | Moment | Job | When | Who |
|---|---|---|---|---|
| R1 | You signed in but didn't finish setup | Unblock | 24h after Google sign-in, setup not submitted | Signed in, `onboarding_complete = 0`, once |
| R2 | You're set up but didn't add a card | Unblock | 24h after onboarding, no Stripe customer | Finished onboarding, never checked out, once |

*(R1 and R2 already exist and already send. Listed here so the map is complete. Copy in section 4 for reference; unchanged.)*

### Paid and healthy: near silence, on purpose

| # | Moment | Job | When | Who |
|---|---|---|---|---|
| P1 | Renewal heads-up | Protect | 7 days before the annual renewal charge | Active paid, annual, one year in |
| P2 | Watched-senders tune-up | Prove | ~Day 28 (once, still in-trial-adjacent) | Active, low sender coverage. Built last. |

A healthy paying customer gets T1 through T5 in the trial, then P1 once a year, and P2 once if their setup looks thin. That's under 10 lifecycle emails in a year. Everything else they get from us is the digest they're paying for.

### The connection broke: the silent-churn fix

| # | Moment | Job | When | Who |
|---|---|---|---|---|
| C1 | Reconnect your inbox | Protect | Detected within the hour of the Google connection dropping | Any active user in the dead-token state, once per episode |

*(C1 exists in code as the reauth reconnect email. It is gated behind `REAUTH_RESCUE_ENABLED`. Turning that on is a decision in section 7. This is the biggest silent leak.)*

### The money hit a wall: recovery

| # | Moment | Job | When | Who |
|---|---|---|---|---|
| M1 | Payment didn't go through | Protect | On Stripe's first failed-payment event | Any customer whose renewal or charge failed |
| M2 | Last try before we pause | Protect | On Stripe's final failed-payment event | Same, if still unpaid |

### They're leaving, or already left

| # | Moment | Job | When | Who |
|---|---|---|---|---|
| X1 | Before you go | Protect | Immediately after they click cancel | Anyone who cancels |
| X2 | Win-back | Protect | Only when there's a real reason (a fix shipped) | Lapsed, hand-picked. Copy already locked; not reworked here. |

---

## 4. The emails, in full

Voice: calm, capable friend. Short sentences. Contractions. No em-dashes. No buzzwords. Signed *Alix* like a note, not a newsletter.

Dynamic values are marked `{like_this}` with a note on what they resolve to and when the email is skipped.

---

### T1: Welcome (Prove). *keeps the current copy, it's good*

Fires 2h after the first digest. `{time_phrase}` resolves to the user's own digest time (for example "7 AM if you haven't changed it"), or "your scheduled time" if we can't read it.

**Subject:** Welcome to DailyNest
**Preview:** Your first digest covered the last 30 days of your inbox.

> Welcome to DailyNest.
>
> We just sent your first digest. Your first scan covered the last 30 days of your inbox.
>
> After this, you'll get a new digest each day at **{time_phrase}**.
>
> You can change the delivery time, add your kids' names, school or grade, or anything else in settings.
>
> Alix

---

### T2: How to read your digest (Prove). *rewritten to match the real product*

This is the email that most needs fixing. The old one taught three buttons we cut. The digest is something a busy parent **reads**, not a dashboard she works. So this email teaches reading it, and names only the controls that actually exist: the contextual primary button on an item, **Did it**, **Hide**, **+ Calendar** on events, and **See email**.

Fires day 2.

**Subject:** How to read your digest
**Preview:** It's built to be read in about a minute. Here's the map.

> You've gotten a couple of digests now. Here's how to read one in about a minute.
>
> **Top to bottom is by day.** Today's things sit at the top. What's coming sits under it. You can stop reading the moment nothing below needs you.
>
> **Each item tells you the one thing to do.** If there's a form, the button takes you to it. If there's an RSVP, the button replies. You don't have to figure out the next step. It's already on the item.
>
> **Three small buttons live under each item:**
>
> - **Did it.** Tap it when it's handled and it drops off. Nothing to track twice.
> - **Hide.** Not yours to worry about? Tap it and it's gone from your digest.
> - **See email.** Opens the original in Gmail when you want the full thing.
>
> **Events have one more: + Calendar.** One tap sends it to Google Calendar. No copying, no typing.
>
> That's the whole thing. Read down, tap what's yours, close it.
>
> Want to fine-tune what shows up? You can edit your kids' names and schools, choose which senders to watch, and change your digest time in settings.
>
> Alix

*(The three settings links resolve to `/settings/children`, `/settings/senders`, and `/settings`. Rendered as a small linked list, same as today.)*

---

### T3: Day-7 check-in (Prove). *resurrected from Notion, threshold rule kept*

Halfway through the trial. Shows what DailyNest has done, but only when there's enough to be worth showing. The threshold rule from Notion stays: if the inbox produced real signal we show the numbers, otherwise we **omit them entirely** and never pad with filler like "a few."

Fires day 7. `{digests}`, `{emails}`, `{items}` resolve to real counts. **Show the numbers only when `emails >= 30` AND `events >= 3`.** Below that, send the no-numbers version.

**Subject:** One week in
**Preview:** A quick look at what DailyNest has pulled out so far.

**With signal (at or above threshold):**

> One week in.
>
> Here's what DailyNest has done for you so far.
>
> - {digests} digests delivered
> - {emails} emails read
> - {items} things pulled out and put in front of you
>
> Correct anything we get wrong and the fix sticks.
>
> If a digest ever looks off, just reply. It comes straight to me.
>
> Alix

**Below signal (no numbers):**

> One week in.
>
> DailyNest has been quietly reading your school inbox so you don't have to. It pulls the dates, the forms, and the things that need a reply into one place, out of the pile of everything else.
>
> Correct anything we get wrong and the fix sticks. And if a digest ever looks off, just reply. It comes straight to me.
>
> Alix

---

### T4: Share with a co-parent (Prove). *the founder's own edited copy from Notion*

This is the "Edited - needs sync" row that never reached code. Using your edit. Only goes to people who haven't added anyone yet.

Fires day 10. Suppressed entirely if the user has any active recipient (those people get T4-alt).

**Subject:** The easiest thing you'll do all week
**Preview:** Add the other person who does pickup. They get the same digest.

> If someone else in your house does pickup, permission slips, or the dentist run, add them to your digest.
>
> They get the same morning email you do. Same dates, same forms, same reminders. Nobody has to be the one who remembers to tell the other one.
>
> They don't need an account. They don't need to sign up for anything. You just add their email.
>
> Add whoever helps you carry it.
>
> Alix

*(CTA button: "Add a recipient" to `/settings/recipients`.)*

---

### T4-alt: You already shared it (Prove)

For the users who already added someone. Confirms they did the smart thing, and nudges them toward the one control that pays it off.

Fires day 10. Only when the user has an active recipient.

**Subject:** You already did the smart thing
**Preview:** One more trick now that your digest is shared.

> You've already added someone to your digest. That's the thing most people forget to do, so you're ahead.
>
> Now that it's shared, the next time something's not yours to cover, hand it off. Assign an item to them and it's clearly theirs. No group text, no "did you see the email."
>
> That's the whole point of sharing it. One digest, no dropped balls.
>
> Alix

---

### T5: Trial ending and first charge (Protect). *new; the missing charge notice*

Right now the two-week email lands the day the card is charged and never mentions money. That's a chargeback waiting to happen. This email fires **two days before** the charge, names the amount and the date plainly, and gives a one-tap way out. Naming the charge before it hits is what a trustworthy subscription does.

Fires day 12 (2 days before charge). `{renewal_date}` resolves to the charge date in the user's timezone (for example "July 30"). `{amount}` resolves to "$240 for the year" or "$20 this month" by their plan. Suppressed if already cancelled or grandfathered.

**Subject:** Your trial ends {renewal_date}
**Preview:** Your card will be charged {amount}. Here's exactly when, and how to stop it.

> Your free trial ends on **{renewal_date}**. On that day your card is charged **{amount}**, and DailyNest keeps going without a gap.
>
> I wanted you to hear that from me before it happens, not find it on a statement.
>
> If DailyNest has earned a spot in your morning, you don't have to do anything. It'll just keep arriving.
>
> If it hasn't, you can cancel in one tap and you won't be charged. No note required, no hard feelings.
>
> Either way, thank you for giving it two weeks.
>
> Alix

*(Two clear links: "Keep DailyNest" to the dashboard, and "Cancel my trial" to the Stripe customer portal. The cancel link has to be as easy as the keep link. Hiding it is what breaks trust.)*

---

### R1: Incomplete onboarding (Unblock). *exists, unchanged, listed for completeness*

Already sending. Signed in with Google, never finished setup. One send, 24h after sign-in.

**Subject (live, verified):** Your DailyNest setup is two minutes away

> *The body below is a paraphrase for reading purposes. The live copy is in `email_service.py:552` and is NOT changed by this document.*
>
> You connected your Gmail yesterday but didn't finish setting up. Your first digest is waiting on that last step.
>
> It takes about a minute. Tell us your kids' names and when you want the digest, and it starts arriving.
>
> Alix

---

### R2: Abandoned billing (Unblock). *exists, unchanged, listed for completeness*

Already sending. Finished setup, never added a card. One send, 24h after onboarding.

**Subject (live, verified):** Your DailyNest setup is one card-entry away

> *The body below is a paraphrase for reading purposes. The live copy is in `email_service.py:518` and is NOT changed by this document.*
>
> You're all set up. The last step is adding a card to start your free trial. You won't be charged for 14 days, and you can cancel any time before then.
>
> Add a card and your first digest goes out today.
>
> Alix

---

### P1: Renewal heads-up (Protect). *new; nothing like this exists*

Once a year, a week before the annual charge renews. Same principle as T5: name the charge before it lands. This is the difference between a renewal and a surprise.

Fires 7 days before the annual renewal. `{renewal_date}` resolves to the renewal date. `{amount}` resolves to their annual price. Only for active annual customers. Skipped for monthly (too frequent to be worth an email) and for anyone already cancelled.

**Subject:** Your DailyNest renews {renewal_date}
**Preview:** Same plan, {amount} for the year. Nothing to do unless you want to change it.

> Quick heads-up. Your DailyNest renews on **{renewal_date}** for **{amount}**, same as last year.
>
> There's nothing to do. It'll keep arriving every morning like it has been.
>
> If you want to change your plan or step away, you can do that any time before then, no note needed.
>
> Thanks for a year of letting me watch your inbox for you.
>
> Alix

*(One link: "Manage subscription" to the portal.)*

---

### P2: Watched-senders tune-up (Prove). *resurrected from Notion, built last*

Once, for customers whose digest is running thin because we're not watching enough of the right senders. Only fires when their coverage genuinely looks low. This is the last thing to build; it needs a real "is coverage thin" signal so it doesn't fire on healthy accounts.

Fires ~day 28. Only when the user's watched-sender coverage is below a set bar. `{sender_hint}` optionally names a sender we noticed but aren't watching yet; the sentence that uses it is dropped when we have no hint.

**Subject:** Is your digest missing anything?
**Preview:** A one-minute check to make sure we're watching the right senders.

> Your digest is only as complete as the senders we're watching. If something from school or an activity isn't showing up, it's usually because that sender isn't on your watch list yet.
>
> Take a look at who we're watching. If you spot a school, a coach, or a group that's missing, add them and they'll start flowing into your digest. {sender_hint}
>
> One minute now saves you a missed permission slip later.
>
> Alix

*(One link: "Check my senders" to `/settings/senders`. `{sender_hint}` resolves to a sentence like "We noticed emails from {sender} that you might want us to watch." and is omitted when there's no candidate.)*

---

### C1: Reconnect your inbox (Protect). *exists in code, gated off; turning it on is the single biggest fix here*

When Google drops the connection, the digests just stop and today nobody tells her. She thinks the product died. This email, already built as the reauth reconnect note, tells her within the hour and gives her a one-click fix. It's gated behind `REAUTH_RESCUE_ENABLED`, which is off. **This is the one I'd turn on first.**

Fires within the hour of the connection dropping, once per episode. `{first_name}` resolves to the display name, or "there."

**Subject (live, verified, ships as-is):** Your DailyNest digest is paused. One click brings it back.
**Preview:** Google dropped the connection. One tap fixes it.

> **Nothing below needs writing or building.** This email already exists in `email_service.py:730`, branded and tested. The body shown here is a paraphrase of it. Decision 1 is a switch, not a build, so it can go live today with no code change at all.
>
> An earlier draft of this document proposed a different subject, "DailyNest needs you to reconnect." I dropped it in favour of the live one. The shipped line leads with what happened to *her* and the fact that it's one click; the alternative leads with what *we* need from her, which is the wrong way round for a customer who has been sitting in unexplained silence.

> Hi {first_name},
>
> Your digests have paused. Google dropped DailyNest's connection to your inbox, which happens every so often after a password change or a security check. It's not you and it's not broken.
>
> One tap reconnects it and your digest picks right back up.
>
> If you have a second, do it now so you don't miss tomorrow's.
>
> Alix

*(One button: "Reconnect DailyNest." This is the highest-value email in the whole document because it catches churn that's happening invisibly.)*

---

### M1: Payment didn't go through (Protect). *new; no failed-payment email exists today*

When a renewal charge fails, Stripe retries a few times over about two weeks and then gives up. Today the customer hears nothing and just loses the product. This tells her early, while it's an easy fix.

Fires on Stripe's first `invoice.payment_failed`. `{amount}` resolves to the failed amount. `{update_link}` resolves to the Stripe portal.

**Subject:** Your card didn't go through
**Preview:** A quick fix so your digest doesn't stop.

> Your card didn't go through for **{amount}** this time. It's usually an expired card or a new one your bank issued.
>
> Updating it takes about thirty seconds, and your digest keeps arriving like nothing happened.
>
> We'll try the card again over the next few days, so there's no rush, but the sooner it's fixed the less you have to think about it.
>
> Alix

*(One button: "Update my card" to `{update_link}`.)*

---

### M2: Last try before we pause (Protect). *new*

Stripe's final failed attempt. Last chance before the subscription lapses. Direct, still warm.

Fires on the final failed attempt (Stripe's last retry before it marks the subscription unpaid). Same `{amount}` / `{update_link}`.

**Subject:** Last try on your card
**Preview:** Update it today to keep your digest going.

> We've tried your card a few times and it still isn't going through. This is the last one before your DailyNest pauses.
>
> If you want to keep it, update your card today and nothing stops. If you'd rather step away, you don't have to do anything and it'll wind down on its own.
>
> Either way, no hard feelings. Just didn't want it to disappear on you without a word.
>
> Alix

*(One button: "Update my card" to `{update_link}`.)*

---

### X1: Before you go (Protect). *new; the cancel-save*

The moment someone clicks cancel is the one moment they're paying full attention. A short, honest note here saves some of them, and the ones it doesn't save leave feeling respected. No begging, no discount fire-sale. One genuine offer to make it right.

Fires right after a cancel. `{first_name}` resolves to the display name or "there."

**Subject:** Before you go
**Preview:** If something was off, I'd rather fix it than lose you.

> Hi {first_name},
>
> You cancelled, and that's completely fine. I just wanted to say one thing before your digests stop.
>
> If DailyNest was missing things, or getting the wrong kid, or just not saving you enough time to be worth it, I'd genuinely like to know. Reply to this and it comes straight to me. Sometimes it's a two-minute fix on our end.
>
> And if it just wasn't for you, no worries at all. Thanks for giving it a try.
>
> Alix

*(No CTA button. The reply is the CTA. This is a note, not a funnel step.)*

---

### X2: Win-back (Protect). *already locked, not reworked*

The existing win-back note. Copy is locked in founder voice and I'm not touching it. It only goes out when there's a real reason (a fix shipped that addresses why they left), to a hand-picked list. Listed here so the map is complete.

---

## 5. What we will NOT send, and why

Volume discipline is a feature for people whose whole reason for buying is less email. Here's what I'm deliberately leaving out.

- **No generic monthly newsletter.** The digest is the daily touch. A monthly "here's what's new at DailyNest" competes with our own promise.
- **No re-engagement drip for quiet-but-paying customers.** If she's paying and not complaining, the product is working. Poking her invites her to reconsider the subscription. Silence is the win.
- **No feature-announcement blasts.** New features show up in the digest where they're used. We don't announce plumbing.
- **No "you haven't opened your digest in a while" nudge.** Opens are a bad proxy for value; plenty of parents skim the preview and never open. Nagging on a bad signal costs trust.
- **No seasonal marketing blasts as a default.** The summer-camp blast can exist as a one-time, armed-by-hand send, but it's not part of the standing flow. It stays off unless you turn it on for a specific season.
- **No stacking the charge notice onto a favor.** See decision 1. We don't pair "your card was charged" with "now go do something for us."

---

## 6. Build order and rough effort

Money-protection first, because those are the ones that don't exist and the ones that lose real dollars.

| Order | What | Effort | Why first |
|---|---|---|---|
| 1 | **Turn on C1 (reconnect).** It's already built. This is a config flip plus a watch. | Tiny (flip `REAUTH_RESCUE_ENABLED`, watch a day) | Biggest silent leak, zero build |
| 2 | **M1 + M2 (failed payment).** Add `invoice.payment_failed` handling to the webhook, two new emails. | Small-to-medium | Renewals fail silently today; this is lost revenue |
| 3 | **P1 (renewal heads-up).** A scheduled check 7 days before annual renewal, one email. | Small | Prevents surprise-charge chargebacks on renewal |
| 4 | **T5 (trial-end + charge).** Fix the day-14 problem: move it 2 days earlier, name the charge. | Small | Prevents the first-charge chargeback, the most common one |
| 5 | **X1 (cancel-save).** Fire one email on cancel. | Small | Recovers a slice of churn, costs one email |
| 6 | **T2 rewrite + T1/T3/T4/T4-alt.** Rebuild the trial nurture on real controls. Then un-pause. | Medium | The trial is where conversion happens; worth doing right |
| 7 | **P2 (watched-senders).** Needs a real "coverage is thin" signal before it can fire safely. | Medium | Lowest urgency, highest risk of misfiring, so last |

Nothing un-pauses until its copy is approved and its send conditions are built. The pause flag stays the master switch: we bring emails back deliberately, one group at a time, not all at once. (Note the resume caveat already in the code: a backlog of overdue drips would all fire on un-pause, so we expire or reschedule the backlog before flipping it.)

---

## 7. Decisions I need from you

**1. Does the "$240 charged" acknowledgment ride inside the co-parent ask, or stand alone?**
My recommendation: **stand alone.** That's why T5 (charge notice) and T4 (co-parent ask) are two separate emails on two different days in this document. Pairing a charge with a favor is the exact "here's your homework" move you just pulled out of the digest. The charge notice should ask for nothing except your attention, and offer an easy out. Keep them apart.

**2. Turn on the reconnect email (C1) now, or wait?**
My recommendation: **turn it on now, watch it for a day.** It's already built and tested, it's the biggest silent leak, and it only fires when the connection is genuinely dead, so there's almost no downside. This is the highest-value, lowest-effort move in the whole plan.

**3. Renewal heads-up: annual only, or monthly too?**
My recommendation: **annual only.** A $240 annual charge is a real surprise worth warning about. A $20 monthly charge doesn't need a monthly email; that would be nagging. Monthly customers still get M1/M2 if a charge actually fails, which is the case that matters.

**4. Reconcile the Notion database, or retire it?**
My recommendation: **retire it as a control surface.** See section 8.

---

## 8. What happens to the Notion "Email drips" database

Right now that database lies. It documents an April campaign that was never built, marks rows "Synced" that have no code behind them, and holds one edit of yours ("needs sync") that never reached production. Anyone reading it would believe things about our emails that aren't true.

Two options.

**Option A: reconcile it to reality.** Rewrite every row to match this document exactly, delete the phantom campaign rows, mark the resurrected ones. Keep it as the editing surface where you tweak copy and Claude syncs to code.

**Option B: retire it as a control surface.** Stop treating it as the source of truth. This document (and the code) becomes the source of truth. The database gets archived so it stops misleading anyone.

**My recommendation: Option B, retire it.** The sync-from-Notion idea was a nice thought, but in practice the database drifted from the code the moment the code moved, and a control surface that lies is worse than no control surface. The emails now live in code, reviewed here, changed by editing the copy directly. If you want a place to draft copy before it ships, a plain doc works better than a database pretending to be wired up. I'd archive the "Email drips" database with a note pointing at this file, and pull the co-parent edit you made (already captured as T4 above) into code as part of the build.

If you'd rather keep Option A, that's fine, but then the rule has to be that no email ships without its Notion row matching, and someone has to own that. In practice that someone is you, and I don't think it's worth your time.

---

*End of document. Nothing here is live. Say which decisions you want and I'll build in the order above, money-protection first.*
