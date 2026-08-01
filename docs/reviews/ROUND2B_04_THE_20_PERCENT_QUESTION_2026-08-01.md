# Round-2B independent validation — Deliverable 4 of 5: THE 20% QUESTION

Brief requirement: *"if you could delete 20% of the plan to make the rest more
likely to land before Sep 3, what goes?"*
(`docs/reviews/EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:132-133`)

Sep 3 is **33 days** from today. Per §S0 of Deliverable 3 that is at most 33
founder-attended deploy slots, minus the Aug 25 – Sep 15 fleet freeze, minus the
Aug 8 CA-pipeline freeze. Realistically: **7 unconstrained slots before Aug 8,
then emergencies only.**

I am reading "the plan" as PLAN V2 as amended, since the brief directs review at
it — while noting (Deliverable 1, and `docs/THE_PLAN.md:3-7`) that a successor
document has already superseded it in practice.

---

## The deletion rule I am applying

Not "cut the least valuable 20%." Cut **the items that consume the scarce
resource without being able to finish inside the window**, because those are the
ones that make everything else late. The scarce resource here is not engineering
hours — 155 commits landed in three days
(`git log --oneline --since="2026-07-29" | wc -l`). It is **founder attention and
deploy slots**, and every item below spends one or both.

A second filter, from the plan's own rule set: an item that cannot produce
*delivered-bytes* evidence before Sep 3 cannot change a customer outcome before
Sep 3, no matter how correct it is.

---

## DELETE 1 — T14 eval isolation, and everything gated behind it

**What it is:** `PLAN_V2:167-175`, a design task with three candidates (R2 backup
restore / wait for Postgres / interim supervised off-hours runs).

**Why it goes:** it is the plan's widest dependency and its least finishable
item. Round-2 amendment D (`:202-204`) made it gate *"ALL fleet-scale scoreboard
runs and any census-class write experiment."* Candidate (2) is Postgres, frozen
until October by recorded decision (`EXECUTION_PLAN_SEPTEMBER.md:150-153`).
Candidate (1) needs an eval worker built against a nightly restore. Candidate (3)
is not a build at all — it is a human agreeing to sit up late.

It is unstarted, unowned, and absent from `docs/THE_PLAN.md`'s Phase 2 list
entirely (`:180-208`). Meanwhile the code that exists —
`web_server.py:6904-6957`, running in the single worker (`render.yaml:32`
`--workers 1`) — is exactly the pattern PLAN V2 ADOPTED #2 (`:24-30`) already
refuted.

**Delete the task; keep candidate (3) as a one-line rule, not a project.** That
rule already exists in prose at `docs/THE_PLAN.md:98-100`: the simulator *"Runs
inside the prod worker, so supervised off-hours only."* Nothing more is needed
before October.

**What deleting it unblocks:** the moment T14 stops being a gate, amendment D
stops blocking the MAX_FETCH cap raise (`PLAN_V2:194-196`) and T17's weekly number
(`EXECUTION_PLAN_SEPTEMBER.md:147-149`) stops being conditioned on a task nobody
owns. Both become ordinary decisions the founder can make in a morning.

---

## DELETE 2 — The intake census, permanently, not "deferred"

**What it is:** `PLAN_V2:88-97` W1(b) — `scan_run` + `scan_message` tables, one row
per Gmail list ID before metadata retrieval, seven terminal states, run-level
reconciliation that *"FAILS loudly."*

**Why it goes:** round-2 A already deferred it past the freeze
(`:184-186`), which pushes it into the Aug 25 – Sep 15 window, which means it
lands in October. "Deferred" is the expensive version of "deleted": the item keeps
its place in the dependency graph while contributing nothing. It is currently
blocking two customer-visible honesty surfaces (*"We looked at N messages"* and the
named-sender coverage receipt, `PLAN_V2:130-132`) and one acceptance rule (the true
scoreboard, `:104-106`) — see Deliverable 3 §S3 for how that composes into "no
number all window."

**Its pre-freeze substitute already shipped and is good enough.** Round-2 A's
capture_log extension is real code: metadata failures recorded at
`smart_scanner.py:2489`, body failures at `:2732`, per-scan listed-vs-fetched
counters at `:2497-2502`, batched write at `:2525` into
`database.py:14158-14178`, table at `database.py:3230`. That covers the loss
classes the census was designed to name.

**What deleting it unblocks:** W1's acceptance rule can be rewritten against what
exists, so an honest number can be published in August instead of never. And R9
(founder schema-change approval) stops being on the critical path.

**Keep exactly one thing from it:** the honest limitation sentence at
`PLAN_V2:191-193` — *"IDs beyond the pagination stop remain invisible until
Postgres; the listed-total makes the loss MEASURED, not fixed."* Move it into the
capture_log's own documentation, and fix the durable row so it stops overstating
itself: `:2522-2523` writes `listed={list_total}` where the stdout line at
`:2433-2434` correctly writes `of>={list_total}`. One character of honesty,
currently dropped.

---

## DELETE 3 — W4, the lab track, entirely (not "de-scheduled")

**What it is:** `PLAN_V2:158-166` — model-availability smoke test, parser
model-swap sim, thread-grouping shadow prototype.

**Why it goes:** round-2 Partial 3 (`:222-226`) de-scheduled it from August but
kept it *"on file as October decision support, runnable only under the off-hours
eval protocol."* That protocol is T14, which Delete 1 removes. So W4 is a project
whose only runway is a task that no longer exists.

More importantly the plan already knows its output is worthless for the decision
at hand. `docs/THE_PLAN.md:202-203`: *"Scores are directional input to an October
decision, never acceptance: **a 2025 replay cannot contain 2026 new-sender
behavior.**"* The flood is new senders (`THE_PLAN.md:194`). An instrument that
structurally cannot see the phenomenon is not decision support for a decision
about that phenomenon.

**What deleting it unblocks:** nothing mechanically — that is the point. It
frees the one resource the plan cannot manufacture: founder attention during
back-to-school. Reopen it Sep 16 with a clean brief.

---

## DELETE 4 — The CI grep gate and F1

**What it is:** `PLAN_V2:127-129` (advisory grep gate, blocking when F1 flips),
ADOPTED #7 (`:52-56`), and F1 in the founder-decisions block (`:232-234`).

**Why it goes:** two independent kill shots.

First, **F1 is void.** It asks the founder to flip Render Auto-Deploy to "After CI
Checks Pass." `render.yaml:11` is `autoDeploy: false` — auto-deploy was turned off
entirely on 2026-07-30 (`docs/THE_PLAN.md:219` *"auto-deploy off, manual
batches"*). The setting PLAN V2 wants changed no longer governs anything.
`CLAUDE.md`: *"Pushing to `main` ships nothing."*

Second, **the gate cannot see its target.** `grep -n "gets smarter" drip_emails.py`
returns nothing, while the phrase ships from `drip_emails.py:595-596` and
`:724-725` — it spans a Python implicit string-concatenation boundary. A
line-oriented grep is the wrong instrument for this class, and
`tests/test_banned_copy_guard.py:55-58` (`_read` returns source with newlines
intact) inherits the same defect. Full argument in Deliverable 2, H2.

**Replace both, in about an hour, with the thing that actually works:** extend
`tests/test_banned_copy_guard.py` to **render each drip** through
`drip_emails.get_drip_email` (`:55`) and assert on the rendered string. That is the
same discipline `MISTAKES_LEDGER_2026-07-28.md:180-184` adopted for digests —
trace from the rendered bytes backwards. It catches the split literal, it catches
the next copy-paste of `_drip_10`, and it needs no founder click.

---

## DELETE 5 — The 72-hour opening as a document

**What it is:** `PLAN_V2:206-215`, recut by round-2 E to five items (`:206-212`).

**Why it goes:** three of its five steps are already resolved the other way, and
following it literally wastes the most expensive hours in the calendar.

- *"(1) F3 ads pause/waitlist decision at hour 0"* — decided.
  `docs/THE_PLAN.md:219`: *"ads continue unchanged."* Both independent reviews
  recommended a pause; the founder ruled against both. Hour 0 would be spent
  re-litigating a closed call.
- *"(2) newest-first initial scan"* — **already shipped.**
  `smart_scanner.py:2439-2443` implements the `prefer_newest` branch;
  `docs/THE_PLAN.md:62` records it live.
- *"(3) the six Family prompt deletions after greenlight"* — greenlight granted
  (`THE_PLAN.md:214`), and the change was made — but as a reword, not a deletion.
  Four sites survive: `claude_parser.py:7354`, `:7371`, `:7384`, `:7393`, inside the
  JSON schema template the model copies. This is the only item of the five worth
  any of the 72 hours, and it needs *finishing*, not starting.
- *"(4) no-digest watchdog"* — **already shipped and wired.**
  `missed_digest_watchdog.py:61-70`, mounted at `web_server.py:435-444` and
  `:18748`, driven by `cron_watchdog.py:47-48`/`:57`, scheduled
  `render.yaml:235-239` `*/10 * * * *`. (It has a real defect — `:182-186` treats
  any successful job as today's send, so a `twice_daily` user's missed second send
  is invisible against `scheduler.py:497-511` — but that is a bug to fix, not a
  project to start.)
- *"(5) public completeness copy corrections after copy approval"* — approval
  granted (`THE_PLAN.md:215`); the copy is still live at
  `templates/landing.html:695`. Also worth doing, also five minutes.

**Delete the schedule, keep the two live items.** A 72-hour plan written against
a decision set that changed the next day is not a plan; it is a source of
confidently-wrong instructions, which is the exact failure class the product
itself is built to avoid.

---

## What the 20% adds up to, and what survives

Deleted: T14 (and D's gate), the intake census, W4, the CI grep gate + F1, and
the 72-hour opening. By line count of `docs/reviews/PLAN_V2_2026-07-29.md` that is
roughly 45 of 240 lines — **~19%**. By founder-attention cost it is considerably
more, because four of the five carried a founder decision.

What survives is short enough to hold in one head:

1. **Finish the "or Family" deletion** — four sites, `claude_parser.py:7354`,
   `:7371`, `:7384`, `:7393`. Greenlight already granted. Verify on delivered bytes,
   not on the diff.
2. **Delete the four banned-copy sites** — `drip_emails.py:595-596`, `:602-603`,
   `:724-725`, `:731-732` — and add the render-based guard from Delete 4. No
   approval needed; `PLAN_V2:198-200` already says so.
3. **Correct the public completeness copy** — `templates/landing.html:695` and the
   sibling pages. Approval already granted.
4. **Re-apply the six safety passes to per-recipient renders** —
   `digest_sender.py:3090-3103` currently bypasses `:2876`, `:2921`, `:2939`,
   `:2957`, `:3051`. This is not in PLAN V2's surviving scope; it should be. See
   Deliverable 2 H1. It is the only item on this list where the failure mode is a
   confidently-wrong digest reaching a co-parent.
5. **Ship the report-a-miss footer link** — the route exists at
   `web_server.py:6505-6560`; `digest_sender.py` has zero references to it. Every
   customer miss is currently invisible, and each one is a free recall test case.
6. **Fix the watchdog's second-send blindness** — `missed_digest_watchdog.py:182-186`
   vs `scheduler.py:497-511`.
7. **Write the freeze into `docs/DEPLOY_PROTOCOL.md` and delete its two false
   sentences** (`:8`, and rule 7 at `:42-44`). Not into `safe_push.sh`, which
   guards an action that ships nothing (`render.yaml:11`).
8. **Decide MAX_FETCH before Aug 10**, as a founder call with the measured
   listed-vs-fetched delta in front of her — not as an item blocked behind a task
   nobody owns.

Eight items. Six are deletions or one-line changes. All eight can be verified on
delivered bytes, which is the capability this team has already demonstrated once
(`docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`) and applied to exactly one
class.

---

## The one thing I would NOT delete, and would fund harder

**Forward-in.** `docs/THE_PLAN.md:185-189` puts it under *"CAPTURE LOOP (makes
September survivable **regardless of recall**)"* and reports the machinery
verified receiving with *"the public-address hop... the remaining step."*

That framing is correct and it is the most valuable sentence in either plan. Every
other item on this list moves recall by some unmeasured amount. Forward-in changes
the failure mode: a parent who notices something missing can put it into the
system herself. In a flood week, against a pipeline whose true fleet recall is
currently unknown by the founder's own admission
(`docs/THE_PLAN.md:31-36` — *"A new fleet recall number does not exist yet"*), a
manual capture channel is worth more than any parser change that could plausibly
ship before Aug 8.

PLAN V2 treats it only as a safety caveat (ADOPTED #5, `:41-46`) and never as a
scheduled deliverable. The safety concern is legitimate and verifiable —
`forward_in.py:60-66` and `:68-78` are genuinely independent flags, the gate is
fail-open at `:188`, `:281`, `:325`, `:354`, `:357`, `:549`, and grounding covers
only `('events', 'schedule_changes')` (`:487`, `:558`) while dated action items at
`:680-690` get no grounding at all. That is a real hole and it is also a bounded
one: close the grounding gap for dated action items, keep the founder-pilot
requirement, and ship it. It is the highest-leverage item available before the
flood and neither plan has it on a date.
