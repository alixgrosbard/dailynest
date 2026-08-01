# Round-2B independent validation — Deliverable 5 of 5: FINAL VERDICT

Brief requirement: *"RUN / AMEND (with the specific amendments) / REJECT (with
the replacement), and what YOU would do in the next 72 hours if this were your
company, given ads are live and CA floods in ~12 days."*
(`docs/reviews/EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:134-136`)

The brief was written 2026-07-29. Today is 2026-08-01. Its *"~12 days"* is now
**~9 days**.

---

## VERDICT: **REJECT**, with the replacement below.

Not because PLAN V2's analysis is wrong. Most of it is right, and several of its
adopted findings are the sharpest thinking in the repository — ADOPTED #1 (the
conservation contract, `PLAN_V2:20-23`), #3 (pre-ledger ingestion loss, `:31-36`),
and #6 (per-recipient renders diverge from the logged base render, `:49-51`) each
identified a real defect that still exists in the tree today.

I reject it on three grounds, in ascending order of seriousness.

### Ground 1 — It is not the live plan, and it does not know that

`docs/THE_PLAN.md:3-7`:
> **Single entry point.** Founder GO 2026-07-29; rewritten 2026-07-30 after Phase
> 1 shipped, because the first version was stale within a day... Detail lives in
> the linked docs; **if they disagree, THIS doc wins and gets fixed.**

I read both documents in full. `docs/THE_PLAN.md` (235 lines) never mentions PLAN
V2. `docs/reviews/PLAN_V2_2026-07-29.md` (240 lines) never mentions THE_PLAN.
Neither can be reconciled against the other because neither knows the other
exists.

They disagree on PLAN V2's binding premise. `PLAN_V2:11-12`: *"Binding context
unchanged: honest founder-inbox number 30% window recall / 100% precision."*
`docs/THE_PLAN.md:31-36`: *"**The 30% number is RETIRED as uncalibrated.** It came
from sim_september grading raw `_parse_batch` output — a mirror of production, not
production... A new fleet recall number does not exist yet and nothing is quoted
until it does."*

They disagree on both founder decisions PLAN V2 is waiting for. F1 asks for a
Render Auto-Deploy setting that no longer governs anything (`render.yaml:11`
`autoDeploy: false`; `THE_PLAN.md:219` *"auto-deploy off, manual batches"*). F3
asks for an ads pause the founder has ruled against (`THE_PLAN.md:219` *"ads
continue unchanged"*) — and PLAN V2's opening move is still *"(1) F3 ads
pause/waitlist decision at hour 0"* (`:207`).

Amending a document in this state produces a third governing plan. That is the
coordination failure `MISTAKES_LEDGER_2026-07-28.md:186-190` names as root cause
#4 — *"Decisions don't survive session boundaries... There is no single decisions
ledger the code is audited against"* — reproduced one level up, at the level of
the plans themselves.

### Ground 2 — Its own amendments make its headline deliverable impossible

PLAN V2's central promise is a true scoreboard. Its acceptance rule (`:104-106`):
*"No number is published as 'the true scoreboard' until (a)+(b)+(c) reconcile."*

Round 2 then deferred (b) past the freeze (`:184-186`) and demoted (c) to
*"October-grade"* (`:227-230`). Round-2 D (`:202-204`) additionally gated *"ALL
fleet-scale scoreboard runs"* behind T14, which is unstarted, unowned, and absent
from `THE_PLAN.md` entirely. Only (a) shipped — verifiably, at
`sim_september.py:904-910` against `claude_parser.py:8148`.

So the plan forbids publishing a number in August, forbids publishing one in
early September, and provides no path to one before October. The founder enters
the largest acquisition window of the year with paid traffic live and no fleet
recall figure — the exact condition the plan was commissioned to end. Full
derivation in Deliverable 3 §S3.

### Ground 3 — Its acceptance criteria reproduce the failure they were written to stop

`MISTAKES_LEDGER_2026-07-28.md:16-20` names the pattern: verify against a proxy,
report done, never check the customer's actual surface.

PLAN V2's criteria are specified against instruments, and five of them are
currently green over live defects:

- The **grep gate** returns clean (`grep -n "gets smarter" drip_emails.py` → no
  output) while the phrase ships from `drip_emails.py:595-596` and `:724-725`,
  split across a string-literal boundary.
- The **assembly contract check** passes (`digest_sender.py:2957`) — on the base
  render only. Any co-parent with a name on file gets a fresh render at `:3101`
  that skips it and the five other correctness passes.
- The **pill census** proves coverage (`docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`)
  while its own caveat concedes per-name correctness was not checked — and its
  headline movement is 9.4 points of rows from abstention to falsifiable claim,
  which under *"a confidently WRONG item is worse than a missing one"*
  (`EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:22-24`) is an unmeasured
  increase in the feared error class.
- **`safe_push.sh`** exits 0 (`:47`) while gating an action that ships nothing.
- The **token `updated_at`** says the inbox was checked recently
  (`main.py:385-394`) while `inbox_health.py:98` renders that to a parent whose
  scan may have been failing for days.

A plan cannot be amended out of this. The criteria have to be rewritten against
delivered bytes, which is a different document.

**What I am not saying:** the *engineering* is not the problem. Verified as
genuinely shipped and correct in this review: grader/parser byte parity
(`sim_september.py:904-910`), newest-first initial scan
(`smart_scanner.py:2439-2443`), completeness-closer removal
(`digest_sender.py:325-333`, `:1411-1421`, `:1433-1438`), capture_log
metadata/body failure recording (`:2489`, `:2732`), the watchdog's wiring
(`web_server.py:435-444`, `cron_watchdog.py:47-48`, `render.yaml:235-239`), and
delivered-bytes retrieval via Resend. This team ships. It is the plan and its
acceptance machinery that need replacing, not the execution.

---

## THE REPLACEMENT

One page. It replaces `docs/reviews/PLAN_V2_2026-07-29.md` and is written as an
amendment *to* `docs/THE_PLAN.md`, so there is one governing document, per its own
rule at `:3-7`.

### Rule 0 — one plan

Mark `docs/reviews/PLAN_V2_2026-07-29.md` **SUPERSEDED 2026-08-01** in its own
first line, with a pointer to `docs/THE_PLAN.md`. Move anything from it still
worth doing into THE_PLAN. Reviews stay as reviews; they stop being plans.

### Rule 1 — the acceptance test is the delivered bytes, for every customer-facing claim

Replace every instrument-based criterion. The capability already exists and is
proven — `docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json` was produced from
delivered bytes via `scripts/pill_census.py`, corroborated by the Resend retrieval
noted at `PLAN_V2:71-79`. It is applied to exactly one class (kid pills) and to
nothing else. Extend it: banned copy, closers, public promises, per-recipient
renders.

Concretely, three tests replace three green-but-blind gates:
- render each drip via `drip_emails.get_drip_email` (`:55`) and assert on the
  rendered string, not the source (kills the split-literal defeat);
- assert the six correctness passes ran on the payload handed to
  `sendgrid_send`, not on `base_html`;
- assert `templates/landing.html` and siblings carry no completeness promise, on
  the rendered page.

### Rule 2 — the freeze binds the deploy, not the push

Delete the two false sentences in `docs/DEPLOY_PROTOCOL.md` (`:8` *"Every push to
main restarts the ONE web worker"*, and rule 7 at `:42-44` *"CI is a gate"* —
contradicted by `.github/workflows/tests.yml:3-8`, whose own header says it
*"deliberately does NOT gate deploys"*, and by 87 `xfail` markers against the
*"~65"* the header claims). Add a dated freeze section at the top. Do **not** put
the tiers in `scripts/safe_push.sh` — it guards a push that ships nothing
(`render.yaml:11`).

### Rule 3 — the eight items, and nothing else, before Sep 15

From Deliverable 4. Six are deletions or one-line changes; all eight are
verifiable on delivered bytes.

1. Finish the "or Family" deletion — `claude_parser.py:7354`, `:7371`, `:7384`,
   `:7393`. Greenlight already granted (`THE_PLAN.md:214`).
2. Delete the four banned-copy sites — `drip_emails.py:595-596`, `:602-603`,
   `:724-725`, `:731-732` — plus the render-based guard.
3. Correct the public completeness copy — `templates/landing.html:695` and
   siblings. Approval already granted (`THE_PLAN.md:215`).
4. Re-apply the six safety passes to per-recipient renders —
   `digest_sender.py:3090-3103`.
5. Ship the report-a-miss footer link — route at `web_server.py:6505-6560`, zero
   references in `digest_sender.py`.
6. Fix the watchdog's second-send blindness — `missed_digest_watchdog.py:182-186`
   vs `scheduler.py:497-511`.
7. Freeze into `DEPLOY_PROTOCOL.md` (Rule 2).
8. Decide MAX_FETCH before Aug 10 as a founder call with the measured delta in
   hand — not blocked behind T14.

### Rule 4 — fund forward-in as the flood insurance

`docs/THE_PLAN.md:185-189` already frames it correctly: *"CAPTURE LOOP (makes
September survivable **regardless of recall**)."* Close the one real gap —
grounding covers only `('events', 'schedule_changes')` at `forward_in.py:487` and
`:558`, while dated action items at `:680-690` get none — keep the founder-pilot
requirement, finish the public-address hop, ship it. It is the only item that
changes the failure mode rather than the failure rate.

### Rule 5 — deleted outright

T14 as a project (keep "supervised off-hours only" as a one-line rule, already at
`THE_PLAN.md:98-100`); the intake census (its capture_log substitute shipped); W4
the lab track; the CI grep gate and F1; the 72-hour opening as a document.
Reopen after Sep 15.

### Rule 6 — pay the moratorium debt or retire the moratorium

`docs/THE_PLAN.md:150-153`: *"Phase 1 added roughly 17 new flags/guards and deleted
none... the plan's own counter would call this a breach."* Either the three T10
deletions land this week, or the rule is honestly suspended until October. A rule
that is breached and acknowledged in the same paragraph is not governing anything,
and pretending otherwise costs credibility on the rules that *are* holding.

---

## WHAT I WOULD DO IN THE NEXT 72 HOURS

If this were my company: ads live, CA in ~9 days, one deploy slot a day
(`THE_PLAN.md:118-120`, ~8:30-9am ET), no staging
(`EXECUTION_PLAN_SEPTEMBER.md:146`).

I would spend the 72 hours on **things a customer can feel, that need no new
measurement, and that fit through three deploy slots.**

### Day 1 (Aug 1) — stop shipping false claims. All merged, all in one batch.

- Delete the four banned-copy sites (`drip_emails.py:595-596`, `:602-603`,
  `:724-725`, `:731-732`). Add the render-based guard. No approval needed —
  `PLAN_V2:198-200` already established that deleting a lie needs no measurement,
  and the founder directive is on file at
  `docs/handoffs/HANDOFF_2026-07-28_EVENING.md:155`.
- Correct `templates/landing.html:695` and the sibling completeness promises.
  Approval granted 2026-07-30.
- Finish the four surviving "or Family" sites in `claude_parser.py`. Greenlight
  granted. **Then check a delivered digest**, not the diff — `THE_PLAN.md:67`
  currently files this item as *"deleted | none | live"* and four sites survive,
  which is how a partial change becomes a closed one.
- Open the one question that has to be asked before the flood, in plain language:
  *"MAX_FETCH is 400 messages per scan. In flood week some inboxes will exceed
  that. Here is the measured listed-vs-fetched delta. Raise it, or accept the
  loss?"*

**Deploy the batch at the 8:30am slot on Day 2.** Verify from prod against
`/health`, per `CLAUDE.md`.

### Day 2 (Aug 2) — close the co-parent hole

`digest_sender.py:3090-3103` renders fresh HTML for any recipient with a name on
file and then sends it without the assembly contract check (`:2957`), the editor
surface verdicts (`:2876`), the subject review (`:2921`), the autofixer (`:2939`),
or the render lint (`:3051`). The account holder is protected; the co-parent and
the sitter are not.

The fix is structural, not additive: extract the six passes into one function and
call it once per rendered payload rather than once per digest. That is a refactor
inside one file with an existing test surface, and it removes a class rather than
adding a guard — which also pays down moratorium debt.

While in the file: ship the report-a-miss footer link. The route is live at
`web_server.py:6505-6560` and `digest_sender.py` has never referenced it. Every
miss a parent notices is currently invisible to the team, and each one is a free
recall test case — which matters more than usual right now, because the fleet
recall number does not exist (`THE_PLAN.md:31-36`).

### Day 3 (Aug 3) — make the freeze real, then stop adding

- `docs/DEPLOY_PROTOCOL.md`: delete `:8`, fix rule 7 (`:42-44`), add the Aug 8 and
  Aug 25–Sep 15 tiers at the top. Get the founder ack that T20 asked for
  (`EXECUTION_PLAN_SEPTEMBER.md:155-157`) and record it in `THE_PLAN.md`'s
  FOUNDER DECISIONS block, which is the decisions ledger.
- Fix `missed_digest_watchdog.py:182-186` — `_SENT_STATUSES` matched once marks the
  whole day sent, so a `twice_daily` user's missed evening digest never alerts
  (`scheduler.py:497-511` creates the second job; `:118` `h, m = parsed[0]` reads
  only the first time). "No digest" is the plan's own highest-severity class
  (`PLAN_V2:57-60`) and the watchdog is half-blind to it.
- Mark PLAN V2 superseded. One plan.
- **Then stop.** Everything from Aug 4 to Aug 8 goes to forward-in and to
  watching real digests. No new flags, no new guards, no new instruments.

### What I would explicitly NOT do in these 72 hours

- Not pause the ads. The founder decided (`THE_PLAN.md:219`) and both reviews were
  overruled. Re-opening it burns hour 0 on a closed question — and the honest case
  for pausing rested on the 30% number, which is retired.
- Not start T14, the intake census, or any lab-track run.
- Not raise MAX_FETCH without the founder's answer. Ask on Day 1, act when she
  replies.
- Not publish a recall number. There isn't one, and `THE_PLAN.md:36` already
  commits to *"nothing is quoted until it does"* exist. Hold that line.

---

## The single sentence

The plan is not too ambitious — it is aimed at instruments instead of at the email
a parent opens, and it is nine days from a flood with a freeze that nothing
enforces, a scoreboard its own amendments forbid it to publish, and four
founder-banned phrases queued to fire the moment `CRM_EMAILS_PAUSED` is turned off
(`drip_scheduler.py:37-40`). Delete the measurement projects, ship the six
deletions and two fixes a customer can feel, make the freeze bind the deploy
instead of the push, and go into September with fewer false claims and a working
capture channel rather than a better number nobody will have.
