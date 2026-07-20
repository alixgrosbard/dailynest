# Back-to-School Meta Plan 2026

One plan above all the plans. Written 2026-07-20. Owner: the hub session.
Everything below either has a date, a gate, or an owner. If it has none of
those, it does not belong here.

## The bet, in one line

We win September by being the only product that can PROVE it catches school
email correctly while the parent does nothing. Everything below serves that
sentence, per docs/MARKET_RESEARCH_MEMO_2026-07.md (R1: proven accuracy is
both the biggest risk and the open wedge).

## The five workstreams

### W1. Accuracy (the product bet) — hub + agent team
The convergence plan (docs/CONVERGENCE_PLAN.md) is the engine. September
expression of it:
- Weekly number every Monday: median of 3 sim runs with spread, window-level
  recall + shipped precision + tray rate. First published number Mon Jul 21.
- Baseline as of Jul 20: ~37.5% window recall on the founder Sept-2025
  window, precision 50%, wrong dates 0 live (1 caught in replay).
- Date resolver: shadow on friendlies now (flag pending Render re-auth) →
  promote to deciding on friendlies when shadow shows no lost real dates →
  fleet ramp target week of Aug 10.
- Quote-strip guard + containment: dark, flip gates in task #254 (replayed
  proof: net phantom and net wrong-kid at-or-below baseline). Target flip:
  before Aug 15, friendlies first.
- Reply-thread, invitation-confirmation, portal-pointer miss candidates
  (task #253): class diagnosis by Jul 27.
- Temperature experiment (steadier parsing): founder go pending, run when
  approved, decision by Aug 8 so any prod change soaks pre-September.
- EXIT TARGET for campaign copy: 4 consecutive green weeks means we can
  publish the number in marketing by late August. If the number is not
  strong by Aug 15, the campaign leads with the do-nothing wedge and drops
  the accuracy claim. The number never gets rounded up. Decision point D5.

### W2. Capture surfaces — hub + SMS session
- Forwarding (save@dailynest.io): BLOCKED on the founder's Google Group
  pending-messages check (decision D1). Then end-to-end test, then the
  homepage card + user education (task #201). Target live: Jul 31.
- SMS photo capture: live for founder; open to Becky + JP now; decide
  fleet-wide September posture by Aug 15 (with Twilio cost check).
- Recurrence ("soccer Wednesdays"): design approved, build is the next
  major engineering block after the resolver ramp. Target: dark by Aug 8,
  founder canary, fleet by Aug 22. September mail is full of recurring
  activities; this is a September-critical feature.
- Image OCR flip (GMAIL_INLINE_IMAGE_OCR): cost estimate to founder by
  Jul 25, her call (D3).

### W3. Infrastructure — Postgres session + hub
- Set B safeguards (deploy-only-on-green + staging service): blocked on
  Render connector re-auth (D0, one click). Then hub executes both same day.
  CI queue reliability must be verified before deploy-on-green flips.
- Postgres cutover: HARD GATE Aug 25. Cut over before Aug 25 or frozen to
  October (already in the convergence plan). Progress: 62/364 methods.
- Deploy freeze: NO structural or risky pushes Aug 25 - Sep 30. Only
  measured, flag-gated fixes tied to observed failures. Blackout windows
  remain in force always.
- Backups: proven end-to-end (restore drill passed). Standing.

### W4. Growth and comms — founder + campaign session
- Homepage relaunch: approved by founder, shipping from its own session.
  Must keep: household "scan both inboxes" story, assistive-not-agentic
  framing, trust block with named specifics (R2/R3).
- Fall school-check email (kid names, grades, schools): staged; sends only
  on founder greenlight (D2). Target: this week.
- Grade advance: Aug 18, automated, already built.
- Listicle + press pitches ("best back-to-school apps"): batch 1 sends
  week of Aug 4 (press outreach plan is drafted in the repo). Founder
  approves the send list (D4).
- Referral flow flip (REFERRAL_FLOW_ENABLED): only after the quality gate
  is green AND founder go (D6). Not before Aug 22.
- Pricing: hold $240, add the anchor framing on the pricing page, A/B the
  $16-per-month framing during September traffic (R5). Copy task, week of
  Aug 11.
- Campaign peak: Aug 25 - Sep 8 (peak of both pain and purchase intent).

### W5. Trust and safety net — hub
- Per-inbox health disclosure: dark, flip with a small canary mid-August
  so paired households never get a silently-incomplete digest in September.
- Retention/subprocessor disclosure page (Brief E item N4): draft to
  founder by Aug 1, her numbers, ships with homepage.
- September watchdogs already live: school-shaped drop watchdog, regression
  checks cron, morning report.

## The founder decision calendar

- D0 NOW: re-authorize the Render connector (claude.ai/customize/connectors).
  Unblocks Set B safeguards + resolver shadow flag. One click.
- D1 NOW: Google Group pending-messages check (checklist card 1). Unblocks
  the forwarding launch.
- D2 THIS WEEK: fall-check email greenlight (preview will be sent first).
- D3 by Jul 25: image OCR on or off (cost sheet will be one paragraph).
- D4 week of Aug 4: approve press/listicle send list.
- D5 Aug 15: accuracy claim in campaign copy, yes or no, based solely on
  the weekly numbers.
- D6 Aug 22: referral flow flip, only if quality gate green.
- D7 Aug 25: Postgres cutover go or freeze to October.

## Kill criteria (agreed in advance so nobody argues in September)

- Wrong-date incident reaching a customer: freezes all ramps until root
  cause + regression test ship.
- Weekly number flat or falling for 2 consecutive weeks: plan goes under
  founder review (convergence stall clause).
- Any September structural change request: the answer is no (deploy freeze).

## Cadence

- Monday: weekly number + one-paragraph founder report (plain English).
- Daily: nightly spot-check triage agent (00:15 UTC) + morning report.
- Every founder-visible flip: named in that day's report, never silent.
