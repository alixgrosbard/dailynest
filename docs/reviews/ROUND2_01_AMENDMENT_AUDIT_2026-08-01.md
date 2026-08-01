# Round-2 review, Deliverable 1 of 5 — AMENDMENT AUDIT

Reviewer: independent, code-access, no prior project context beyond
`docs/reviews/EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md`.
Date of review: **2026-08-01** (the brief is dated 2026-07-29; three days and
~160 commits have passed, and that gap is itself a finding — see §0).
Branch reviewed: `overnight/judge-shipready`, HEAD `eb15318`.

Task per brief:114-119 — "for each of PLAN V2's 11 adopted findings and 2
corrections, judge whether the amendment ACTUALLY ANSWERS the round-1
refutation or merely rewords it. Cite file:line. Flag any amendment that is
unimplementable as written."

Verdict vocabulary used below:
- **ANSWERS** — the amendment closes the round-1 refutation and the code
  supports it.
- **REWORDS** — the prose changed, the refuted mechanism did not.
- **UNIMPLEMENTABLE** — cannot be executed as written against this repo/host.
- **OVERTAKEN** — already done, already dead, or already invalidated by events
  since the plan was written. This category did not exist in the brief; I added
  it because it turned out to be the single largest bucket.

---

## §0 THE FINDING THAT REFRAMES ALL THIRTEEN

**PLAN V2 is not the operative plan and has not been since 2026-07-30.**

`docs/THE_PLAN.md:1-10` declares itself the "Single entry point. Founder GO
2026-07-29; rewritten 2026-07-30 after Phase 1 shipped, because the first
version was stale within a day." It supersedes PLAN V2, and it contradicts
PLAN V2 on the two facts PLAN V2 calls binding.

**Contradiction 1 — the baseline.** PLAN V2:11-12 opens "Binding context
unchanged: honest founder-inbox number 30% window recall / 100% precision."
`docs/THE_PLAN.md:31-36`: "**The 30% number is RETIRED as uncalibrated.** It
came from sim_september grading raw `_parse_batch` output — a mirror of
production, not production... A new fleet recall number does not exist yet and
nothing is quoted until it does."

PLAN V2's entire W1 exists to make that number honest. The founder has already
concluded the number is not honest and stopped quoting it. W1 is therefore
solving a problem whose owner has moved on, using a re-baseline date (Aug 3)
that has passed with no re-baseline.

**Contradiction 2 — the founder decisions.** PLAN V2:232-240 lists F1 and F3 as
"required." `docs/THE_PLAN.md:216-220` records both as **decided against**:
"ads continue unchanged; auto-deploy off, manual batches." F3 (pause or
waitlist-route cold acquisition) — which PLAN V2:236-237 says "both independent
reviews now recommend" — was rejected. F1 was not just rejected but rendered
meaningless (§ADOPTED-7 below).

Everything after this section is an audit of a document the founder has already
partly replaced. I am completing the audit as asked, because roughly half of
PLAN V2's mechanisms survive into THE_PLAN unchanged and the same defects carry
over.

---

## §1 THE ELEVEN ADOPTED FINDINGS

### ADOPTED-1 — "Light the C1 columns cannot record drops" → INTAKE CENSUS
PLAN V2:22-25. Round-1 refutation: `processed_emails` holds only captured mail,
so lighting its disposition columns can never record a drop.

**Refutation is CORRECT and still correct at HEAD.** `database.py:1588-1607` is
the disposition-column migration, and its own comment (`database.py:1589-1597`)
concedes the point in the plan's favour: "processed_emails only ever holds
CAPTURED emails (the scanner writes a row solely for kept mail — dropped mail is
recorded in capture_log, not here...). Population is gated OFF by default via
SOURCE_LEDGER_ENABLED."

**Verdict: ANSWERS in round 1, then WITHDRAWN by round 2.** The census that
answered it was deferred by the plan's own amendment A (PLAN V2:185-193). See
ADOPTED-3 for what actually shipped instead and why it is weaker than claimed.

### ADOPTED-2 — "The T14 LUP-cron pattern does not isolate eval"
PLAN V2:26-31. Round-1 refutation: the cron HTTP-calls the web service, so the
work still executes in the prod worker.

**Refutation CONFIRMED.** Every cron in `render.yaml` is a `python cron_*.py`
whose only job is to hit a URL on the web service — `dailynest-lup-aggregator`
(`render.yaml:141-142`), `dailynest-watchdog` (`render.yaml:234-235`, trigger
`https://dailynest.io/admin/watchdog/sweep`), `dailynest-digest-qa`
(`render.yaml:256-257`). The web service runs `gunicorn ... --workers 1`
(`render.yaml:32`). One worker, therefore no isolation.

The Render 1:1 disk constraint the plan cites is real and documented in the
repo: `render.yaml:37-41` — "this service has a persistent disk, and a disk can
only mount to one instance at a time."

**Verdict: ANSWERS.** Converting T14 from an assumption to a design task with
three named candidates is the right response, and the constraint is correctly
stated. **But candidate (2) is stale**: PLAN V2:152 says "wait for Postgres
(October)". Postgres did not wait. `database_pg.py` is **10,057 lines** at HEAD
and `dual_write.py:10` carries a `DUAL_WRITE_ENABLED` kill switch registered in
the flag table at `web_server.py:32659`. The largest structural change in the
repo landed during the plan's own freeze window and PLAN V2 does not mention it
once. See Deliverable 2, Hole 1.

**Citation drift:** PLAN V2:29 cites `render.yaml:113-137` for the LUP cron; the
block is at `render.yaml:141-166`. Substance correct, line numbers ~28 off.

### ADOPTED-3 — Pre-ledger ingestion loss, census keyed on Gmail list IDs
PLAN V2:32-37. Round-1 refutation: messages dying in metadata/body fetch with a
bare `continue` vanish before any ledger exists.

**Refutation was correct; the fix SHIPPED, in weakened form.** The bare
`continue` is gone: `smart_scanner.py:2447-2451` carries a "B4" comment
explicitly saying "every email that vanishes in this loop used to die on a bare
`continue`", and `smart_scanner.py:2488-2491` now appends to `metadata_failures`
before continuing. `body_failed` rows are written at `smart_scanner.py:2712`,
`:2734`, `:2746-2747`. Per-scan stats are structured at
`smart_scanner.py:2497-2503`: `{'listed', 'fetched', 'metadata_failed',
'body_failed', 'list_truncated'}`. The capture log is enabled by default
(`smart_scanner.py:184-186`, "Default ON").

**Two defects the plan's own acceptance criterion would not catch:**

1. **The `listed_only` verdict PLAN V2 amendment A demanded does not exist.**
   PLAN V2:189-191 specifies three verdicts: `'listed_only'` (ID listed, never
   fetched), `'metadata_failed'`, `'body_failed'`. Grepping the tree,
   `listed_only` appears nowhere in any `.py` file. What shipped instead is ONE
   summary row per scan (`smart_scanner.py:2505-2531`), and the code states the
   refusal outright at `smart_scanner.py:2508-2509`: "never a row per unfetched
   id, that would explode volume." That is a defensible engineering call, but
   the plan says the amendment was adopted and it was not.

2. **The recorded number is structurally incapable of measuring the loss.**
   `smart_scanner.py:2419` sets `fetch_limit = MAX_FETCH + 200` and
   `smart_scanner.py:2420` loops `while len(messages) < fetch_limit`. So
   `list_total` (`smart_scanner.py:2428`) can never exceed ~600. During a
   September flood, an inbox with 3,000 school messages and an inbox with 620
   both record `listed=600`. Worse: the print at `smart_scanner.py:2431` computes
   `more = ' (list may extend further)' if page_token else ''` — the one signal
   that distinguishes those two cases — and the **persisted** reason string at
   `smart_scanner.py:2522-2523` is `f'listed={list_total} fetched={len(messages)}'`,
   which drops it. The durable record is blind to the very magnitude it exists
   to report.

**Verdict: ANSWERS the bare-`continue` half, REWORDS the census half.**

### ADOPTED-4 — Coverage receipt would misstate coverage; renamed and staged
PLAN V2:38-42.

**Refutation correct; the amendment is honest.** Staging "We looked at N
messages" behind the census, and the named-sender receipt behind reconciliation,
is the right sequencing. Round-2 amendment C (PLAN V2:198-201) hardens it
further: the line "stays INTERNAL until its counts reconcile."

**Verdict: ANSWERS.** This is one of the two cleanest amendments in the document.
It is also, by its own terms, now indefinitely blocked, because the census it
depends on was deferred by amendment A. Correct and inert.

### ADOPTED-5 — Forward-in is not safe on DNS setup alone
PLAN V2:43-46. Round-1 refutation, in four parts. All four **CONFIRMED at HEAD**:

- *Forward and grounding are independent flags.* `forward_in.py:60-65`
  `forward_in_enabled()` reads `FORWARD_IN_ENABLED`; `forward_in.py:68-79`
  `forward_in_grounding_enabled()` reads a **separate** `FORWARD_IN_GROUNDING_ENABLED`.
  Both default OFF. Nothing couples them — forward-in can be switched on with
  grounding off.
- *The gate is fail-open.* `forward_in._ground_forwarded_dates` wraps its whole
  body in `try/except` and returns 0 on any error (`forward_in.py:501-504`),
  documented at `forward_in.py:480-481`: "Fail-open: any error leaves the payload
  untouched (the item keeps its date rather than raise)." The module docstring
  states the posture as policy: `forward_in.py:26-28` "Fail-OPEN on processing."
- *Coverage is events/schedule-changes only.* `forward_in.py:487`
  `for key in ('events', 'schedule_changes'):`. The docstring concedes the gap at
  `forward_in.py:476-478`: "actions / items_to_bring are left untouched
  (deadlines aren't rendered as fabricated calendar dates)."
- *Original-date anchoring is shadow-only.* `forward_in.py:544-568`, comment
  `:545-546` "LOG disagreements only. **NEVER alters the payload.**" The anchor
  helper `_dr.anchor_for_forward` (`forward_in.py:557`) runs only inside that
  shadow block.

**Verdict: ANSWERS — and it is the single best amendment in PLAN V2.** Holding
forward-in OFF until a shared fail-closed contract covers every dated item type,
with a personal founder pilot first, is precisely right given the product law
that a wrong date is worse than a miss.

**One caveat the plan inherits without testing.** The plan's contract says "every
dated item type on that channel." The code's justification for excluding actions
(`forward_in.py:476-478`) is a claim about the renderer — that deadlines are not
rendered as calendar dates. I did not verify that claim end-to-end in
`digest_sender.py`, and per the brief's own trap list (brief:107-109, "comments
lie") it should not be taken on the docstring's word. **UNPROVEN**: whether an
action-item deadline can reach a customer's eye as a date. If it can, the
plan's admission contract has a hole in it on the day it ships.

### ADOPTED-6 — Per-recipient renders differ from the logged base render
PLAN V2:47-49. Round-1 refutation: the manifest must be generated per-recipient
from the exact payload handed to `send_email`.

**Refutation CONFIRMED, and it is worse than round 1 said.** Two independent
divergence sources:

1. `digest_sender.py:3090-3121` — the send loop re-renders per recipient when a
   name override exists: `html_to_send = self._generate_html(parsed_data,
   email_count)` at `:3101`. A full re-render, not a string substitution.
2. `digest_sender.py:21306-21327` — at the end of **every** render, the byte
   budget runs, then `_v2_compact_rerender_if_needed` (`:15484`, def) and
   `_v2_hard_fit_rerender_if_needed` (`:15545`, def). The comment at
   `digest_sender.py:21327-21332` says hard-fit "collapses far-future rows under
   a signpost." **Rows can be removed.** So two recipients of the same digest can
   legitimately receive different item sets, and the comment at
   `digest_sender.py:21305-21307` confirms the path runs per recipient.

There is also a silent-divergence class round 1 missed: `digest_sender.py:3104-3116`
catches **all** exceptions from the per-recipient render and falls back to the
base render with only a `print`. A recipient can silently receive a different
document than the one the system believes it sent them, with no durable record.

**Verdict: ANSWERS in round 1 — then round 2 RE-OPENS ITS OWN FIX.** PLAN V2:227-230
(PARTIAL-4) demotes the per-recipient manifest: "the resend_message_id join ships
first; the full HTML conservation check becomes the October-grade acceptance
criterion." The `resend_message_id` join is real (`database.py:3010` migration,
`database.py:7488-7510` writes it on `digest_history`), but a join keyed on one
message id per send **cannot** detect a hard-fit row collapse in one recipient's
copy unless each recipient's submitted payload is fetched and compared. Demoting
the per-recipient part demotes the only part that answered the refutation.

### ADOPTED-7 — "A CI grep gate is theater while CI does not gate deploys"
PLAN V2:50-52. The amendment: the grep gate ships in the same week the founder
flips Render Auto-Deploy to "After CI Checks Pass" (F1); until then, advisory.

**UNIMPLEMENTABLE AS WRITTEN.** `render.yaml:11` is `autoDeploy: false`, with the
rationale at `render.yaml:5-10`: "Founder call 2026-07-29: deploys are MANUAL.
Pushing to main no longer ships anything... THIS ALSO MEANS: a merged fix is NOT
live until someone deploys it." `docs/THE_PLAN.md:110-122` gives the reason —
"ad clicks were landing on 502s during deploys."

"After CI Checks Pass" is a mode of *auto-deploy*. With auto-deploy off there is
no push-triggered deploy for CI to gate. F1 as written no longer names a setting
that exists in the founder's configuration. Therefore the grep gate's stated
unblocking condition **can never be satisfied**, and PLAN V2's own framing makes
it permanently theater.

The CI workflow still says so itself, and is now stale in the opposite
direction: `.github/workflows/tests.yml:1-18` — "It deliberately does NOT gate
deploys: Render auto-deploys on push to `main` independently of GitHub
Actions... For now this is a signal, not a brake." Render no longer auto-deploys
on push at all.

**And the gate has not shipped in any form.** `tests/test_banned_copy_guard.py`
is the only copy gate in the tree. Its `_BANNED_PHRASES` (`:49-52`) are
`'sorted by kid'`, `'sorted by child'`, `'organized by kid'`, `'organized by
child'`. No completeness language is covered.

**Verdict: UNIMPLEMENTABLE.** The correct amendment is the inverse of what the
plan says: with manual deploys, a red CI run cannot reach customers by accident,
so the grep gate should ship *now* as a normal blocking test in the suite. The
plan gated it on a click that has been made obsolete.

### ADOPTED-8 — No "winner gets cut over"; the wrap contract
PLAN V2:53-57.

**Verdict: ANSWERS, on paper.** The language conforms to
`docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md`. But the acceptance
criterion — "four weeks of final-render non-inferiority on CURRENT real inboxes"
— is presently unmeasurable, and the plan does not say so. `docs/THE_PLAN.md:43-49`
records "Exit criteria: 0 of 6 met" and the retirement of the only recall number
in existence (`:31-36`). You cannot demonstrate four weeks of non-inferiority
against a baseline you have retired. The wrap contract is correct and currently
inoperable. See Deliverable 2, Hole 5.

### ADOPTED-9 — "No digest" as highest-severity class; watchdog at +30 min
PLAN V2:58-61.

**Refutation correct, and the fix is BUILT.** `missed_digest_watchdog.py` exists;
`render.yaml:234-241` provisions `dailynest-watchdog` on `*/10 * * * *` hitting
`/admin/watchdog/sweep`; the out-of-process rationale is documented at
`render.yaml:228-233` (the May 2 scheduler-wedge incident).

**But it is DARK and its live state is contested.** `missed_digest_watchdog.py:23`
— "Ships dark: MISSED_DIGEST_ALERT_ENABLED"; `missed_digest_watchdog.py:69` reads
the env var, default OFF; `web_server.py:439` reads it at call time.
`docs/THE_PLAN.md:56-87` lists the watchdog among Phase 1 items shipped **live**.
`CLAUDE.md` lists `MISSED_DIGEST_ALERT_ENABLED` among "Flags built and awaiting a
founder flip as of 2026-07-30."

Two project documents disagree about whether the alarm for the highest-severity
failure class is armed. Per brief:105-106 and R10, I cannot resolve this from the
repo. **UNPROVEN — and the fact that it is unprovable from two authoritative docs
is itself the finding.** This is the exact shape of MISTAKES_LEDGER M1: a proxy
(the flag exists, the cron exists) standing in for the thing itself (an alert
fired).

**Verdict: ANSWERS in design, UNPROVEN in operation.**

### ADOPTED-10 — Inbox-health truth: persist real scan timestamps
PLAN V2:62-65. Round-1 point: "last worked" derived from token `updated_at` is
false reassurance.

**Partially addressed.** `smart_scanner.py:338-341` now documents a
`last_scan_stats` dict and `:2497-2503` populates it, which is the substance of
what the amendment wanted. **UNPROVEN**: whether `inbox_health.py` (129 lines)
was changed to read it rather than token `updated_at` — I confirmed the stats
structure exists and is written, but did not trace a consumer in
`inbox_health.py`, so I will not assert either way. The amendment is *possible*
as written; whether it is done is not established.

**Verdict: PARTIALLY ANSWERS; consumer side UNPROVEN.**

### ADOPTED-11 — The 72-hour opening sequence
PLAN V2:66-68, detailed at :164-176, cut to five items at :205-211.

**Verdict: OVERTAKEN — and this is the amendment that has aged best in substance
and worst in relevance.** Almost all of it executed within 24 hours of the plan
being written:

- *Newest-first initial scan* — SHIPPED. `smart_scanner.py:2413`
  `is_catch_up = hours_back > NORMAL_WINDOW_HOURS and not prefer_newest`, with
  `prefer_newest` plumbed at `:2367-2370`, `:345`, `:353`, `:364` and set true on
  the preview path at `:579`. The oldest-keeping slice `messages[-MAX_FETCH:]`
  now applies only to genuine catch-up (`:2441`) versus `messages[:MAX_FETCH]`
  (`:2443`, `:2445`).
- *The six "or Family" contradictions* — ALREADY DELETED before the plan's
  deadline. `grep -c 'or Family' claude_parser.py` = 7, and every survivor is
  either a comment about the deletion (`claude_parser.py:1566`, `:2424`) or the
  **corrected** instruction: `claude_parser.py:7354`, `:7371`, `:7384`, `:7393`
  all now read `"child": "Child's name, or Family (ONLY genuinely whole-family),
  or Unknown (about a kid but can't tell which)"`, plus a do-not-invent rule at
  `:8648`. Commits `332ea3d` / `461a778`, 2026-07-29.
- *Grader text parity* (W1(a), scheduled at hours 36-48) — SHIPPED.
  `sim_september.py:904` `graded_body, body_truncated = parser.prepare_email_body_for_prompt(em)`;
  the per-email `truncated` flag at `:910` and `:945`; the fleet counter at
  `:955-958`; the grader is instructed to caveat truncated bodies at `:426-429`;
  and the old defect is documented as removed at `:507` ("The old head-only
  body[:6000]").
- *F3 ads decision at hour 0* — MADE, **against** the plan.
  `docs/THE_PLAN.md:220` "ads continue unchanged."
- *Public completeness copy corrections* — PARTIAL, see Deliverable 2, Hole 2.

---

## §2 THE TWO CORRECTIONS

### CORRECTED-1 — "Resend HTML retrieval is UNPROVEN" → demonstrated live
PLAN V2:71-79 and restated at :218-221.

**The correction is fair and the plan's self-limiting language is exactly right.**
The join column exists: `database.py:3010` adds `resend_message_id` to
`digest_history`, indexed at `:3016`, written by the send recorder at
`database.py:7488-7510` whose docstring (`:7497`) says "the Resend API id
returned by send_email." A second table `email_events` also keys on it
(`database.py:1832`, index `:1845`, comment `:1826`).

The live retrieval demonstration itself is **UNPROVEN from the repo** — it was a
session action against a third-party API, and per brief:138 I mark it so rather
than accept it. But PLAN V2 already discloses this and already restricts the
claim to "submitted payload verification, never what the customer saw"
(PLAN V2:78-79). That is honest.

**Verdict: ANSWERS.** The best-argued paragraph in the document. Note it is
partly undercut by PARTIAL-4 (see ADOPTED-6): proving the submitted payload is
only worth something if the payload proved is the *per-recipient* one.

### CORRECTED-2 — "Parser model swap compatibility UNPROVEN" → 15-min smoke test
PLAN V2:80-82.

**Verdict: ANSWERS, trivially.** Prefixing an experiment with an availability
check is correct and cheap. Round-2 PARTIAL-3 (PLAN V2:225-227) then
de-schedules the whole lab track from August, which makes this amendment moot
for the window under review. No objection.

---

## §3 CITATION HYGIENE

PLAN V2:8 claims "Every amendment below was verified against the repo before
adoption." I tested that claim on the citations, and it holds up better than the
line numbers suggest.

**Line drift is pervasive but not fabrication.** PLAN V2:23 cites
`database.py:1401-1420` for the processed_emails point; at HEAD those lines are a
`children.class_identifier → grade` migration and the real block is at
`database.py:1588-1607`. I checked the plan-time blob with
`git show 9086f14:database.py` and the citation **was correct when written** —
roughly 187 lines of migrations landed underneath it. Same class of drift on
`render.yaml:113-137` → `:141-166`, `render.yaml:219` → `:234`,
`web_server.py:5632` → `:6505` (`/report-mistake`), `database.py:520` → `:653`
(WAL, `PRAGMA journal_mode=WAL`), `database.py:3004` → `:3230` (capture_log
DDL; `:3004` is now the resend migration), `drip_emails.py:622/:628` → `:596/:602`.

**One substantive citation error, in the plan's favour and against it.**
PLAN V2:130 cites `drip_emails.py:622,:628` as if there were one offending drip.
There are **two**: "smarter every time you tap it" appears at
`drip_emails.py:596` (inside `_drip_8`, def at `:585`) **and** at
`drip_emails.py:725` (inside `_drip_10`, def at `:711`); "DailyNest learns what
to keep out" appears at `:602` and `:731`. The plan under-counted the surface it
promised to clean, and neither copy has been removed. See Deliverable 2, Hole 2.

**Verdict on the hygiene claim: SUBSTANTIATED.** Drift from a fast-moving tree is
not the same as citing code you did not read, and I found no citation whose
substance was wrong at plan-write time. Credit where due — this is better
sourcing than the round-1 brief's own trap list would predict.

---

## §4 SUMMARY TABLE

| # | Finding | Verdict |
|---|---|---|
| A1 | C1 columns can't record drops → census | ANSWERS, then withdrawn by amendment A |
| A2 | LUP-cron doesn't isolate → T14 design task | ANSWERS; candidate (2) overtaken by `database_pg.py` |
| A3 | Pre-ledger loss → census on list IDs | ANSWERS the `continue`; REWORDS the census |
| A4 | Coverage receipt overstates → staged | ANSWERS (correct and inert) |
| A5 | Forward-in unsafe on DNS alone | **ANSWERS — best amendment in the plan** |
| A6 | Per-recipient renders differ | ANSWERS, then re-opened by PARTIAL-4 |
| A7 | CI grep gate is theater until F1 | **UNIMPLEMENTABLE** (`render.yaml:11`) |
| A8 | No cutover language; wrap contract | ANSWERS on paper; unmeasurable today |
| A9 | No-digest = highest severity | ANSWERS in design; armed-state UNPROVEN |
| A10 | Inbox-health truth | Partially answers; consumer UNPROVEN |
| A11 | 72-hour opening | OVERTAKEN — mostly executed, F3 reversed |
| C1 | Resend retrieval | ANSWERS |
| C2 | Model-swap smoke test | ANSWERS (then de-scheduled) |

Score: 6 clean ANSWERS, 2 answers undone by the plan's own round-2 amendments,
1 UNIMPLEMENTABLE, 2 UNPROVEN in operation, 1 REWORDS, 1 OVERTAKEN.

The document is substantially more honest than the track record in
`docs/handoffs/MISTAKES_LEDGER_2026-07-28.md` would predict. Its failure mode is
not dishonesty. It is that **PLAN V2 plans at a slower cadence than this repo
changes**, and it never says what to do when the plan and the tree disagree.
