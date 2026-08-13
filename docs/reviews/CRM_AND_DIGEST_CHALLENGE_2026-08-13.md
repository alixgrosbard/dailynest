# Challenge: CRM prompt, prior strategy, and two hard-customer digests

**Date:** 2026-08-13. **Status:** review only. No lifecycle code was written.

This file exists because the founder asked the new team to (1) strongly
challenge assumptions, (2) look at Meg Vlasto and Becky Katz Davis's
customer-facing digests, and (3) implement a ChatGPT-drafted CRM prompt.
Item 3 is **stopped**. Items 1 and 2 are below.

---

## STOP: CRM implementation did not start

The prompt's own Step 1 is correct and I followed it:

> If you cannot access the Google Doc from your environment, STOP and tell
> me you need the final document pasted or uploaded. Do not implement from
> older repo handoffs and do not infer missing copy.

What happened:

- `https://docs.google.com/document/d/1-SyT9H5yLZcw4A-YGlu3qaAyXd9uBqbanSHdtR3ET-c`
  returns **401** from this environment (edit URL and export URL both).
- The file the prompt says to read first,
  `docs/handoffs/SESSION_HANDOFF_2026-08-12_crm-email-restart.md`,
  **does not exist in the repo.** ChatGPT cited a handoff that was never
  committed. Implementing "from the existing architecture" using a phantom
  file is how we get a second CRM that does not match what you approved.
- The only CRM spec in git is `docs/CRM_REDESIGN_2026-07.md` (July 28, still
  marked "for your approval," written against a 14-day trial that is now 30).
  Using that as a stand-in would violate Step 1.

**What I need from you to continue CRM work:** paste the Google Doc into
chat, or upload it. Until then, nothing in Steps 3–9 should be built.

---

## Challenge of the ChatGPT prompt

The prompt is a decent implementation checklist. It is not a product spec,
and several of its "non-negotiable" lines collide with the live product or
with each other. Treating it as a one-PR build is how the last team spent
a lot of money.

### 1. "Implement the entire lifecycle in one PR" is the wrong shape

The prompt asks for spec + templates + new durable send-state + suppression
engine + paused-cohort dry-run + Stripe ownership matrix + tests for 16
scenarios, in one reviewable PR, without activating sends.

That is a week of careful work sold as a paste. The existing drip system
already has `user_drips`, `CRM_EMAILS_PAUSED`, reconnect, trial-ending,
signup confirmation, fall-check, and two rescue emails. A greenfield
"lifecycle system" next to that is the duplicate CRM the prompt itself
warns against.

**Better shape, after the Google Doc is in git:** three PRs.

1. Spec file only (Step 1). Founder confirms the markdown matches the Doc.
2. Money-protection path: reconnect (3-email episode if that's what's in
   the Doc), trial-end / charge reminders, failed-card, cancel-save. Dry-run
   admin. Flag still off.
3. Onboarding / catch-up / school-year checkups, only after 2 is reviewable.

If the Doc disagrees with that order, the Doc wins on *copy*. Sequencing
is still an engineering call, because a catch-up blast to the paused cohort
is the one irreversible mistake in this project.

### 2. The prompt cites product behavior that is already built, off, or contradictory

| Prompt says | What the code actually does today |
|---|---|
| Do not send a briefing immediately after signup | Already a flag: `FIRST_DIGEST_ON_SCHEDULE_ENABLED` (2026-08-04). Default **OFF**. When OFF, onboarding still fires `_fire_first_digest_async`, which can send an instant digest. I cannot see `/admin/flags`, so I do not know which world production is in. Implementing this "from scratch" would duplicate a flag. |
| Daily Digest stays free of marketing copy | Already a test (`test_digest_onboarding_copy_strip.py`) and a first-briefing banner that lives *inside* the digest. Keep that. Do not add a second stripper. |
| Gmail disconnect gets exactly 3 reconnect emails | Live code sends **one** per episode (`process_reauth_rescue`), gated on `REAUTH_RESCUE_ENABLED`, which defaults **OFF**. Three is a product change, not a bugfix. Three emails to a parent whose Gmail is broken can feel like spam from a product that just went silent. I would ship one, measure reconnect rate, then add 2 and 3 only if one is not enough. |
| Post-first-Digest education triggered by a successful scheduled Digest send | Agree on the intent. The prompt then says "do not treat a Resend message ID as proof of inbox delivery." Correct, and it leaves the trigger underspecified. `digest_jobs.status='success'` is also not inbox delivery (Resend accepted the payload). `digest_history` is the same. There is no honest "she opened it" signal we should use anyway (opens are a bad proxy; the July CRM doc already said so). **Recommendation:** trigger on `digest_history` row created for `trigger_source in (scheduled, catch_up)`, not on Resend IDs, and say so in the spec. That is "we sent the briefing at her time," which is the thing the education email is about. |
| Preserve Digest-button education: See original email, +Calendar, Hide | The live digest label is **"See email"**, not "See original email." Sample digest and the new-variant renderer use `+ Calendar`, `Hide`, `See email`. To-do rows also have **"Did it."** Edit and Who's got it were cut from the new variant. If the Google Doc says "See original email," that is a copy/product conflict. Flag it. Do not silently rename the button in the digest to match the email, and do not teach a label the digest does not show. |
| School-year checkups at beginning and end of year, not quarterly | A **fall-check email already exists** (`build_fall_check_email`, `/admin/fall-check-email`, `tests/test_fall_check_email.py`). Building a second "school-year checkup" without reading that code will double-email the roster ask. |
| 7-day reminder only if no payment method; 1-day only if card on file | This matches the July CRM T5 split and the already-built `send_trial_ending_email` variants (`no_card`, `no_card_final`, `card_on_file`). Those are gated on `TRIAL_ENDING_EMAIL_ENABLED` **and** `CRM_EMAILS_PAUSED`. Implementing them again is a rewrite of working, unflipped code. |
| Use real amounts, never hardcode promotional pricing | Already the rule in the trial-ending sender: if Stripe amount cannot be stated truthfully (discount, cancelled, non-USD, API error), it sends nothing. Keep that fail-closed behavior. |
| Texting CTA links to the Dashboard | Need the Doc to see which email. `/dashboard` vs `/settings` vs the texting signup page is a real product choice; the dashboard is not where she turns texting on. If the copy says Dashboard and the control lives elsewhere, that is a conflict to flag, not a CTA to "fix" by pointing at the wrong page. |
| Priority: account issue > billing > onboarding > retention | Good in the abstract. Dangerous as a hard suppress. A parent whose Gmail is disconnected **and** whose trial charges tomorrow needs both facts. Suppressing the charge notice because reconnect is "higher priority" is how she gets a $240 surprise while she thinks the product is dead. **Recommendation:** reconnect and billing may both send. Onboarding and retention suppress under either. Put that exception in the spec before anyone codes a priority stack. |
| Paused cohort gets a compressed catch-up; no retroactive Welcome / First Briefing | Right instinct. Still the highest-risk send in the prompt. Some of those people are inside 10 days of charge (the prompt even asks for a test of that). A "compressed catch-up" that includes feature education the day before a charge is the pairing the July CRM doc already rejected. Dry-run first is mandatory. I would also exclude anyone with `trial_ends_at` within 10 days from catch-up entirely, and only send them the billing email. |
| Avoid duplicate Stripe communications | This is the best line in the prompt, and it is incomplete without the Stripe dashboard. Stripe's default customer emails already cover receipts, failed payments, and often trial-end / upcoming invoice. I cannot see the live Stripe email settings from here. **Do not build M1/M2 (failed card) until someone opens Stripe → Settings → Customer emails and writes down what is already on.** If Stripe dunning is on, DailyNest should not send a second "your card didn't go through." Ownership is a founder call, not an inference. |
| New durable send-state table | We have `user_drips` (user, drip_number, scheduled_at, sent_at, status). Extending it (campaign, step, template version, suppression reason, provider id) is the right move. Creating `lifecycle_sends` next to it is the duplicate system. |
| Feature flag | `CRM_EMAILS_PAUSED` already exists, defaults ON, fail-safe (typos stay paused). Add new flags only for new behaviors (3-email reconnect, catch-up activation). Do not invent a second master switch. |
| Do not send a customer-facing Digest-delay email | Fine. Confirm the Doc does not contain one under another name ("your briefing is running late," "we're still scanning"). |

### 3. The prompt cannot see live flag state, and neither can I

`/admin/flags` is the source of truth. This environment has no `ADMIN_KEY`.
Any implementation that assumes `FIRST_DIGEST_ON_SCHEDULE_ENABLED` is off
(or on) is guessing. The first implementation task after the Doc is in git
is a flag inventory, not a new table.

---

## Challenge of yesterday's go-forward plan (mine)

`docs/GO_FORWARD_2026-08.md` was written before this prompt. Several of its
calls were wrong, or too confident.

1. **"Digest R&D is not the default job."** Wrong framing. Looking at Meg
   and Becky's actual briefing is the job. Adding the Nth scanner tier is
   the spiral. I collapsed those into one sentence. The founder asking for
   a hard-customer read in the same breath as CRM is the correction.
2. **"Postgres first."** Still true as infrastructure. It is not what she
   asked for today. Ranking it above CRM after she spent a day finalizing
   CRM with ChatGPT was me substituting my risk ranking for hers.
3. **"Don't unpause nurture."** Half right. Don't unpause the *current*
   drip 8, which still teaches Edit / Who's got it in the plain-text part.
   Do implement the approved sequence once the Doc is in git. The July 28
   pause was a means, not a religion.
4. **"Reconnect is a config flip."** Only if the Doc keeps one email per
   episode. The prompt wants three. That is not a flip. It is new state
   (attempt 1/2/3, episode id). I under-specified it.
5. **I wrote as if I knew production flag state.** I did not. Live commit
   equals `main` (`4300746`). That does not tell us which of the 30 default-off
   flags are on.

What I still stand behind:

- Do not implement CRM from inferred copy. (The prompt agrees. I stopped.)
- Do not unpause drip 8 as-is. HTML and text already disagree (see below).
- Failed-card email must not silently duplicate Stripe.
- Catch-up must be dry-run + explicit activation.
- One quality number from the digest Resend actually sent, not from a
  re-simulation.

---

## Live landmine already in the repo (independent of the Google Doc)

`drip_emails.py` `_drip_8` is internally inconsistent **today**:

- **HTML** teaches: See email, + Calendar, Hide. (This matches the live
  digest's new variant, except it says "Four are worth knowing about" and
  then lists three.)
- **Plain text** still teaches: Edit, Who's got it?, + Calendar, Dismiss,
  and "DailyNest gets smarter every time you tap it."

Those last three were removed from the digest. The July CRM doc was written
to kill this email. Unpausing CRM without rewriting drip 8 sends the lie
to anyone whose client shows plain text (and to anyone whose HTML is
clipped). This is a ship-blocker for any catch-up or resume, even before
the Google Doc arrives.

---

## Meg Vlasto and Becky Katz Davis — what I could and could not see

**I could not read today's delivered digests.** Resend MCP needs desktop
auth. `RESEND_API_KEY` is not in this environment. There is no local copy
of production `digest_history` HTML. Asking me to "run use cases on the
customer-facing digest" without Resend is asking me to grade a letter I
cannot open.

What follows is from the specimens these two accounts already forced into
the codebase. That is the honest substitute, and it is also the point:
these two are "hard" because they are the families the pipeline keeps
being wrong about in *specific, repeating ways*. If today's mail looks
clean, it is because those classes were patched. If it looks dirty, it is
because the patch was dark, or applied forward only, or never covered the
next sibling of the same class.

### Meg Vlasto (`meg.murphy07@gmail.com`)

**Family shape (from the 2026-08-03 roster note):** Louie (K), Charlie (3rd),
Eddie (6th). Charlie and Louie share "Ethical Culture Fieldston School";
Eddie is "Fieldston Lower/Middle" on the same `ecfs.org` domain. No
sender-kid bindings. Grade is the only tie-breaker. This is the hardest
attribution household in the product: one school, three grades, mail that
often names two kids or none.

**When the product is doing a good job for Meg, you will see:**

1. **Enrolled camp kept, unenrolled packet out.** Camp Takajo visiting day
   stays. The ECFS Summer Family Packet (pajama day, Olympics dress, the
   packet's own visiting day) does not sit in the body as if her kids
   attend that camp. That packet was a July 11 spot-check miss: seven
   visible rows from one unenrolled source, including an Olympics row
   labeled Eddie. The product is working when Takajo is present and the
   packet is either absent or in the Hidden footer, not in Today.
2. **The title's kids beat the email's guess.** "Register Charlie and/or
   Louie for ECFS fall after school programs" must not say Eddie. That
   happened on 2026-07-31: the model stamped Eddie at email scope because
   "Fieldston Middle" appeared elsewhere in the body. The product is
   working when the row says Charlie and Louie, or says nothing, never
   the sibling who is not in the headline.
3. **Charlie has his own rows.** The 21-day note on file was "Charlie:
   ZERO solo items." A 3rd grader at the same school as a kindergartner
   and a 6th grader will be starved if grade-routing is weak. The product
   is working when Charlie appears on 3rd-grade mail, not only on
   all-school mail labeled Family.
4. **Names on the pills.** Delivered-byte census, 2026-07-30 7am send:
   25 rows, 23 named, 1 Family, 1 unlabeled. That is coverage, not
   correctness — but a Meg digest with a pile of blank pills is the
   product declining to do the job she can see in one glance.

**When it is doing a bad job:** unenrolled program pageantry in the body;
a confident Eddie (or Louie) label on a Charlie headline; Charlie missing
entirely; adult socials pinned on Eddie via `evidence='inferred'` (bar/bat
mitzvah invites for a 6th grader can be correct; inferred adult socials
are not).

**Use case to run once Resend is connected:** last 7 delivered Meg
digests. For each row, ask only: (a) is this something her kids actually
do, (b) is the kid on the pill the kid in the title/body, (c) would a
parent of a 3rd grader miss Charlie. Do not grade prose quality.

### Becky Katz Davis (`beckykatzdavis@gmail.com`)

**Family shape:** at least Oliver and Millie (GYFL, SMNS, fencing, playdates).
She is in the original LUP and dashboard v3 allowlists, which means she has
been a friendly tester long enough for every render bug to find her.

**When the product is doing a good job for Becky, you will see:**

1. **The section header matches the date.** A GYFL item labeled "Tomorrow
   Oliver" must not sit under Today. That leak (2026-07-06) is the trust
   killer: she learns the headers lie, then she stops skimming.
2. **One playdate, one day.** Aug 19 and Aug 20 both labeled "SMNS 2s
   Playground Playdate for Millie" was the same event restated, not two
   events. The product is working when that collapses to one row, and
   still showing both days when they are genuinely two consecutive
   no-school days or two distinct events.
3. **Dead deadlines do not look live.** A July 26 event whose description
   still says "RSVP by June 28" reads as something she must do. The
   product is working when that sentence is gone and "See email" still
   has the original.
4. **A name on the fencing camp.** The spot-check rubric's Becky case was
   a fencing-camp item with no child attached, so it looked like it might
   not be hers. Unlabeled is better than the wrong kid; unlabeled on a
   camp her kid attends is still a miss she can see.
5. **The subject is a complete sentence.** Her Gmail preview once showed
   "making sure Oliver has a REAL" — a truncated subject. That is not a
   scanning error. It is the product looking broken before she opens it.

**When it is doing a bad job:** Today/Tomorrow mixups; duplicate adjacent
days; stale RSVP copy; blank pills on enrolled programs; a "quiet" digest
whose body still has actions (the 2026-07-12 false-quiet spot-check).

**Use case to run once Resend is connected:** last 7 delivered Becky
digests. For each: (a) every Today row's date is today in her timezone,
(b) no two adjacent days carrying the same title unless they are truly
two days, (c) no past-tense deadline in the visible description, (d)
Oliver/Millie appear when the source names them.

### What "good scanning and choosing" actually means

From these two households, the product is doing a good job when all four
are true at once:

1. **It kept the enrolled life** (Takajo, SMNS, GYFL, Fieldston grade-level
   mail) and **did not promote the adjacent unenrolled life** (ECFS summer
   packet, Art Farm if they don't go, adult civic, marketing).
2. **The kid on the row is a kid named in the item, or the row is unlabeled.**
   Never a sibling inferred from the school domain.
3. **The date in the header, the date on the row, and the date in the
   sentence agree**, and none of them are a leftover from last month.
4. **Anything it hid is still in the Hidden footer**, not deleted at the
   scanner. Scanner-tier drops (the September audit's silent class) are
   the product doing a *confident* bad job, which is worse than a messy
   visible row.

If a digest fails (1) Meg will not convert a friend. If it fails (2) she
will not trust a named claim again. If it fails (3) she will open Gmail
"just to check." If it fails (4) we will never hear about it, which is
how the last team spent four months patching.

I am not willing to say Meg or Becky's *current* digest is good or bad
without the Resend HTML. The specimens say the product is capable of all
four, and capable of failing all four, in the same week, for the same
family.

---

## Google Doc is now in git (2026-08-13)

Saved as `docs/handoffs/CRM_EMAIL_LIFECYCLE_FINAL_2026-08-12.md`. Copy was
not rewritten. Implementation still has not started.

Conflicts that are now visible in the approved text (flag in the first
implementation PR; do not silently "fix" either side):

- Email 2 teaches "See the original email" and "+Calendar". The digest
  button is "See email" and "+ Calendar".
- Email 3 CTA "links to Dashboard". Texting is turned on elsewhere.
- Email 5 says "five things" and lists four bullets.
- Emails 7–9 (reconnect x3) replace the live one-email reconnect, which
  is still off. Subject is also a tone shift from the live "Your
  DailyNest digest is paused. One click brings it back."
- Signoff is "The DailyNest team". Existing customer mail is signed Alix.
- Section 8 says do not send a monthly newsletter, then Email 16 is
  "Your {{month}} with DailyNest" every 4–6 weeks.
- Emails 13 and 16 need metrics we can actually prove. If
  `reminders_sent` cannot be counted from customer-visible records, omit
  the line (the Doc already says that).
- Emails 20–23 likely duplicate Stripe receipts and dunning. Inventory
  Stripe Customer emails before building them.
- Emails 10–12 overlap the live incomplete-onboarding / abandoned-billing
  rescues. Extend those, do not run both.
- Hierarchy as written: a disconnected customer gets reconnect only, so
  she will **not** get the 7-day / 1-day charge notice until she
  reconnects. Implement as written if Alix confirms; otherwise allow
  billing + reconnect together.

## Split the work across Cursor sessions

Yes. One Cursor agent, one job, one PR. Two agents editing
`web_server.py` / `drip_scheduler.py` at once is how this repo gets
hurt. Cloud agents also cannot log into Notion or Resend; that login
is Cursor desktop → Settings → MCP.

**Do not continue CRM sending work on the strategy/spec branch.**

| # | Job | Branch / PR |
|---|---|---|
| 1 | Orientation, challenge, save the Doc, approved copy nits | `cursor/go-forward-strategy-a28c` — [PR #4](https://github.com/alixgrosbard/dailynest/pull/4). Docs only. Stop. |
| 2 | Last 7 Meg Vlasto and Becky Katz Davis delivered briefings | Cursor desktop + Resend. Read-only. No branch. |
| 3 | Emails 7–9, 14–15, 21–24. Flag off. No catch-up | **This PR (#5).** |
| 4 | Onboarding + catch-up dry-run (Emails 1–6, 10–12) | New branch after this PR is reviewable. Not in parallel with 3. |
| 5 | Retention Emails 13, 16–20 | After metrics exist. |
| 6 | Postgres rehearsal | Separate on purpose. Do not mix with email. |
