# Round-2 review, Deliverable 3 of 5 — SEQUENCING CHECK

Task per brief:128-132 — "the plan runs Aug 8 / Aug 25-Sep 15 freezes. Verify
each workstream's items are actually shippable inside their window given the
greenlight gates (parser prompts, schema changes, customer copy all need founder
approval) — or name what silently slips."

**Review date 2026-08-01.** The plan was written 2026-07-29 and its 72-hour
opening (PLAN V2:164-176) therefore expired **today**. This deliverable can
score that window against what actually happened rather than estimate it.

Calendar in force:
- **Aug 8** (7 days out) — CA-affecting pipeline freeze.
- **~Aug 10** — CA school-mail flood.
- **Aug 25 – Sep 15** — fleet freeze (T20).
- **Sep 3–10** — NYC flood.

---

## §1 THE THREE STRUCTURAL FACTS THAT DETERMINE EVERY ANSWER BELOW

**Fact A — "Shipped" no longer means "live," and the plan is written as if it
does.** `render.yaml:11` `autoDeploy: false`; `render.yaml:5-10` "a merged fix is
NOT live until someone deploys it." Every PLAN V2 acceptance criterion phrased as
"ships" now decomposes into two events separated by an unbounded interval: merge
(a session can do it) and deploy (only the founder, by hand, in batches). The
plan never distinguishes them, so every date in it is a merge date being read as
a live date.

**Fact B — the freeze is a memo, exactly as W2 said it must not be.** PLAN V2:122-124
promised the tiers "written into DEPLOY_PROTOCOL.md AND enforced by
scripts/safe_push.sh reading those windows." `docs/DEPLOY_PROTOCOL.md` is 45
lines with no Aug 8, Aug 25, or Sep 15 and no freeze section.
`scripts/safe_push.sh` is 47 lines reading only the clock
(`scripts/safe_push.sh:21`, `:24-29`). With 7 days to the first freeze, T20
exists in no artifact that can enforce it. And per Deliverable 2 Hole 3, the
enforcement point the plan chose (`safe_push.sh`) now gates the wrong verb
anyway.

**Fact C — the founder is a single-threaded resource on both approval and
release.** R9 (`docs/handoffs/HANDOFF_2026-07-28_EVENING.md` §3) requires founder
greenlight for flag flips, deletions, parser-prompt changes, customer-facing
sends, schema changes, and data mutations. Under manual deploys she is also the
only path to production. PLAN V2 models her as an approver with instant response
and does not model her as a release bottleneck at all. Every item below queues
behind the same person, twice.

---

## §2 THE 72-HOUR OPENING, SCORED (2026-07-29 → 2026-08-01)

PLAN V2:205-211 cut the opening to five items. Actual outcomes:

| # | Item | Status at HEAD | Receipt |
|---|---|---|---|
| 1 | F3 ads pause/waitlist at hour 0 | **DECIDED AGAINST** | `docs/THE_PLAN.md:220` "ads continue unchanged" |
| 2 | Newest-first initial scan | **DONE** | `smart_scanner.py:2413` `is_catch_up = hours_back > NORMAL_WINDOW_HOURS and not prefer_newest`; slice `:2443` |
| 3 | Six "or Family" deletions after greenlight | **DONE, ahead of schedule** | `claude_parser.py:7354`, `:7371`, `:7384`, `:7393` all carry the corrected instruction; commits `332ea3d`/`461a778` |
| 4 | No-digest watchdog on the existing cron | **BUILT, ARMED-STATE CONTESTED** | `missed_digest_watchdog.py:23` "Ships dark"; `:69` flag read; `render.yaml:234-241` cron. `docs/THE_PLAN.md:56-87` says live; `CLAUDE.md` says awaiting flip. **UNPROVEN** |
| 5 | Public completeness copy corrections | **PARTIAL** | `faq.html`/`for_parents.html` clean; `templates/landing.html:695` `<h1>Never miss another <em>school deadline.</em></h1>` still live, plus `:3`, `:9`, `:15` title/og/twitter |

Three of five landed; one was reversed by the founder on better facts
(Deliverable 2, Hole 6); one is half-done with the loudest instance surviving.

**Also shipped inside the window, not in the plan:** W1(a) grader text parity —
`sim_september.py:904` `parser.prepare_email_body_for_prompt(em)`, truncation
flag `:910`/`:945`, fleet counter `:955-958`, grader caveat instruction
`:426-429`, old defect noted removed at `:507`. PLAN V2 scheduled this for hours
36–48 and it landed. The capture-log honesty work also landed
(`smart_scanner.py:2447-2451`, `:2488-2491`, `:2497-2503`, `:2505-2531`).

**Verdict on the opening:** the most successful part of PLAN V2, and it succeeded
mainly on items that needed no new schema and no new customer surface. That is
the pattern to extrapolate from — see Deliverable 4.

---

## §3 WORKSTREAM-BY-WORKSTREAM SHIPPABILITY

### W1(a) — Grader text parity + truncation metadata
**SHIPPED.** Evidence above. Not customer-facing, no R9 gate, no schema. It is the
cleanest execution in the plan and it is not a coincidence that it is also the
only W1 deliverable with none of the three friction sources.

### W1(b) — Intake census
**ALREADY SLIPPED, by the plan's own amendment.** PLAN V2:185-193 (amendment A)
defers it past the freeze; PLAN V2:239-240 still lists "approve the intake-census
schema addition (two tables; R9 schema-change gate)" as a required founder
decision. The plan simultaneously defers the thing and asks for approval to build
it — a contradiction that will read to the founder as an open ask.

The pre-freeze substitute shipped (capture-log verdicts, `smart_scanner.py:2505-2531`),
in the weakened form documented in Deliverable 1 ADOPTED-3: no `listed_only`
per-ID rows (refused at `smart_scanner.py:2508-2509`), and a magnitude that
saturates at ~600 (`smart_scanner.py:2419-2420`).

**Silently slips: everything gated on the census.** By PLAN V2:38-42 and :198-201
that is the "We looked at N messages" line and the named-sender coverage
receipt — i.e. all of W3's *additive* honesty, as opposed to its subtractive
part. Neither can ship before Postgres, and `web_server.py:32654-32658` puts
Postgres at "realistically October... never without Checkpoint 3 sign-off."
**Both of those W3 items are now FY-October items and nothing in PLAN V2 says
so.**

### W1(c) — Per-recipient send manifest
**Demoted by the plan (PARTIAL-4, PLAN V2:227-230), and the demotion is not
survivable on its own terms.** The `resend_message_id` half is real
(`database.py:3010`, `:3016`, written at `:7488-7510`). The per-recipient half
is the half that answered round 1, and per Deliverable 1 ADOPTED-6 the divergence
is genuine and can *remove rows*: `digest_sender.py:3090-3121` re-renders per
recipient, `:21306-21327` runs the byte budget then
`_v2_compact_rerender_if_needed` (`:15484`) and `_v2_hard_fit_rerender_if_needed`
(`:15545`), the latter collapsing far-future rows.

**Silently slips: conservation checking, to "October-grade."** Given W5's
acceptance criteria depend on final-render comparison, deferring the only
mechanism that proves what each recipient's final render *was* moves W5 with it.

### W2 — Recall arithmetic before Aug 8 (7 days)
Item by item:

| Item | Status | Blocker |
|---|---|---|
| Newest-first initial scan | DONE | — |
| Durable MAX_FETCH / metadata / body-failure records | DONE, magnitude-blind | Hole 5; `smart_scanner.py:2522-2523` drops `page_token` |
| Six "or Family" deletions | DONE | — |
| T16 canary (founder + 2-3 friendlies) BEFORE T11 | **UNPROVEN** — no artifact in-repo establishes a standing canary cohort | — |
| T11 new-sender capture through the AI gate | **Pre-committed no-go territory** | PLAN V2:118-120: canary-green by EOD Aug 6 or deferred past Sep 15. With T16 unproven on Aug 1, five days remain to stand up a canary AND get T11 green AND get it deployed manually. |
| Freeze written into DEPLOY_PROTOCOL.md + safe_push.sh | **NOT DONE** | Fact B |

**Prediction: T11 will hit its own no-go and defer past Sep 15.** That is the
plan working as designed — the pre-commitment is good engineering and I want to
be explicit that hitting it is a success, not a failure.

**Silently slips: the freeze mechanism itself.** It is the only W2 item with no
owner, no gate, and no deadline pressure, which is exactly why it will be the one
still undone on Aug 8. It is also ~an hour of work.

### W3 — Trust surfaces
Scored in full in Deliverable 2, Hole 1 and Hole 2. Summary against the plan's
own "Ships now" list (PLAN V2:128-131):

| Item | Status |
|---|---|
| Completeness closers replaced | Edited **unreachable** constants (`digest_sender.py:17354` is the only `_v2_pick_closer` call site and it passes `SATURDAY_RECAP_CLOSERS`; daily slot retired per `:16771-16773`) |
| Advisory grep gate | **NOT SHIPPED** — `tests/test_banned_copy_guard.py:49-52` covers only sorted/organized-by-kid |
| "Gets smarter" drip copy removed | **NOT SHIPPED**, and 2× the scoped surface (`drip_emails.py:596`, `:602`, `:725`, `:731`) |
| Report-a-miss footer link | **NOT SHIPPED** — zero references in `digest_sender.py`; route lives at `web_server.py:6505` |
| Public completeness promises corrected | **PARTIAL** — `templates/landing.html:695`, `:3`, `:9`, `:15` still live |

Every one of these is copy, needs R9 copy approval, and needs a manual deploy.
The plan treats copy as the cheap tier. In this repo copy is the tier with **two**
founder gates on it, which is why it has the worst completion rate of any
workstream.

**Forward-in.** PLAN V2:131-135 gates the footer invitation on forward-in going
live behind a fail-closed contract plus a founder pilot. `docs/THE_PLAN.md:222-224`
lists "forward-in setup steps" as still **Open**. Both flags remain default-off
(`forward_in.py:64`, `:78`) and the grounding gate still covers only
events/schedule_changes (`forward_in.py:487`) and is fail-open (`:501-504`).
Building the shared fail-closed admission contract the plan requires is not a
freeze-window task. **Silently slips: forward-in, past Sep 15.** I regard this as
correct and would not accelerate it.

### W4 — Lab track
**Correctly de-scheduled** (PARTIAL-3, PLAN V2:225-227). Gated behind T14, which
is a design task with no date. Nothing to check. No objection.

### T14 — Eval isolation
**Blocked, with one candidate quietly overtaken.** Candidate (1) is the R2 backup
restore; candidate (2) "wait for Postgres (October)" — and Postgres has already
partly arrived, as 10,057 lines of `database_pg.py` plus `dual_write.py` on the
branch, governed to October by `web_server.py:32654-32658`. Candidate (3) —
supervised off-hours runs under a hard no-deploy window — is the only one
available before Sep 15, and it is the one that consumes founder attention, which
Fact C says is the scarcest resource in the plan.

Amendment D (PLAN V2:203-204) then widens T14 to gate "ALL fleet-scale scoreboard
runs and any census-class write experiment." **Silently slips: every fleet-scale
number, through the entire flood.** That is a defensible safety posture, but it
means the plan cannot produce the very scoreboard W1 exists to produce, during
the only period that matters. The plan does not connect these two of its own
clauses.

### W5 — The wrap
**Cannot start, and cannot be scheduled.** Four consecutive weeks of final-render
non-inferiority against a baseline that `docs/THE_PLAN.md:31-36` has retired, with
`docs/THE_PLAN.md:43-49` recording "Exit criteria: 0 of 6 met" and the clock "has
not started." PLAN V2:162 already says the completion date is "honestly UNPROVEN;
not promised," which is the right disclosure. Four weeks from any start after
Sep 15 lands in mid-October at the earliest.

---

## §4 WHAT SILENTLY SLIPS — THE LIST

Ordered by how quietly it goes.

1. **The freeze mechanism (T20).** Never assigned, never dated, one hour of work,
   7 days from the window it governs. It slips by simply never being anyone's
   next task. `docs/DEPLOY_PROTOCOL.md` and `scripts/safe_push.sh` are the
   receipts.
2. **The completeness-copy scrub.** Already believed done. This is the worst kind
   of slip: it will be marked complete in a handoff, and the H1 at
   `templates/landing.html:695` will keep serving ad traffic. Nothing in the tree
   can detect it, because the grep gate that would have — the one W3 promised —
   is the item that did not ship.
3. **The intake census, and with it "We looked at N messages" and the coverage
   receipt.** Deferred to Postgres, i.e. October per
   `web_server.py:32654-32658`, while PLAN V2:239-240 still solicits approval for
   it as if it were imminent.
4. **The per-recipient manifest / conservation check.** Explicitly demoted to
   "October-grade," which also moves W5's acceptance evidence.
5. **The report-a-miss footer.** Small, unblocked, and the only customer input
   channel into the recall loop. It slips because it is small.
6. **T11 new-sender capture.** Will hit its pre-committed Aug 6 no-go. This one
   slips *loudly* and correctly.
7. **Forward-in.** Slips past Sep 15 by design. Correct.

---

## §5 THE SEQUENCING ERROR UNDERNEATH ALL OF THEM

PLAN V2 sequences by **risk** — cheap-and-safe first, expensive-and-risky later.
That is the right instinct and it produces the wrong order here, because it does
not model the two real constraints.

The observed completion pattern from §2 and §3 is stark:

- Items needing **no founder gate and no customer surface**: 4 of 4 shipped
  (newest-first, capture-log verdicts, grader parity, prompt deletions — the
  prompt deletion had a gate and cleared it in under a day because it was a
  single decision on a single artifact).
- Items needing **founder copy approval + manual deploy**: 1 of 5 shipped, and
  one of the four failures was aimed at dead code.
- Items needing **new schema + R9 approval**: 0 of 1, deferred to October.

The predictor of shipping in this repo is not cost or risk. It is **the number of
founder serialization points an item must cross.** PLAN V2 classifies W3 as the
cheap tier; W3 crosses two (approve the copy, deploy the copy) on every single
item, which is why it is the worst-performing workstream in the plan.

**The amendment that follows:** batch every remaining customer-copy change into
**one** approval artifact and **one** deploy, rather than five items each
crossing the gate separately. That is a sequencing change, costs nothing, and is
the single highest-leverage correction available before Aug 8. It is carried
forward into Deliverables 4 and 5.
