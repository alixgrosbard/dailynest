# Round-2 review, Deliverable 4 of 5 — THE 20% QUESTION

Task per brief:133 — "if you could delete 20% of the plan to make the rest more
likely to land before Sep 3, what goes?"

Answering the question as asked: what goes, why it is safe to cut, and what the
freed capacity buys. Reviewed at HEAD `eb15318` on 2026-08-01, 33 days from
Sep 3.

**The selection principle** comes from Deliverable 3 §5, which is the only
empirical finding in this review about *throughput* rather than correctness: in
this repo, items ship in inverse proportion to the number of founder
serialization points they cross. Items with zero gates shipped 4 of 4 in the
72-hour window. Items needing copy approval plus a manual deploy shipped 1 of 5.
Items needing schema approval shipped 0 of 1.

So the cut is not "delete the expensive things." It is **delete everything that
consumes a founder gate without changing a rendered byte before Sep 3.** Founder
attention is the binding constraint; every deletion below buys some of it back.

---

## CUT 1 — The intake census, and the founder approval request attached to it

**Delete:** PLAN V2:88-99 (W1(b) as originally scoped) and PLAN V2:239-240 ("NEW:
approve the intake-census schema addition (two tables; R9 schema-change gate)").

**Why it is safe.** The plan already deferred the build in amendment A
(PLAN V2:185-193) but left the approval request standing, so the founder is still
being asked to greenlight two tables for work nobody intends to do before the
freeze. The pre-freeze substitute already shipped: capture-log verdicts at
`smart_scanner.py:2505-2531`, `metadata_failed` at `:2488-2491`, `body_failed` at
`:2712`/`:2734`/`:2746-2747`, per-scan stats at `:2497-2503`. Whatever the census
would have added, the substitute is what will exist through the flood.

**What it costs to cut:** nothing before Sep 3, because it was not going to exist
before Sep 3.

**Keep from it:** the one-line fix in Cut-savings §A below. Deleting the census
must not delete the honest admission that MAX_FETCH loss is unmeasured.

---

## CUT 2 — The entire lab track (W4) and the T14 design task that gates it

**Delete:** PLAN V2:139-146 (W4) and PLAN V2:148-154 (T14) from the pre-Sep-3
plan. Not from the repo — from the August plan and from any document the founder
reads this month.

**Why it is safe.** The plan already de-scheduled W4 (PARTIAL-3, PLAN V2:225-227)
but kept T14 alive as a design task, and then amendment D (PLAN V2:203-204)
*widened* T14 to gate "ALL fleet-scale scoreboard runs and any census-class write
experiment." That widening converts a deferred experiment into a **blocker on
work the plan still wants**, which is the worst of both: no experiment runs, and
the scoreboard is now also blocked, and a design task with no date sits on the
board generating the feeling of an open decision.

Its own candidates confirm there is nothing to decide in August. Candidate (2),
"wait for Postgres (October)", is governed by `web_server.py:32654-32658`:
"does not enable before the fall capture window closes (target: after the
September class audit is green, realistically October) and never without
Checkpoint 3 sign-off." Candidate (3) — supervised off-hours runs — spends the
scarce resource. There is no August answer, so there should be no August task.

**What it costs to cut:** the plan loses the ability to produce a fleet-scale
scoreboard number before Sep 3. Given `docs/THE_PLAN.md:31-36` has retired the
only number in existence, and `sim_september.py:717-718` refuses to state a
denominator on a truncated run (`window_total_available = 'unknown'`), the plan
did not have that ability anyway. Cutting it converts a silent inability into a
stated one.

---

## CUT 3 — F1, and the conditional structure PLAN V2 hangs on it

**Delete:** PLAN V2:50-52 (ADOPTED-7) and the F1 clause of PLAN V2:233-235.

**Why it is safe — F1 no longer names a real setting.** "Flip Render Auto-Deploy
to 'After CI Checks Pass'" presupposes auto-deploy. `render.yaml:11` is
`autoDeploy: false` and `render.yaml:5-10` records the founder call: "Pushing to
main no longer ships anything." "After CI Checks Pass" is a *mode of* auto-deploy.
There is nothing to flip.

**Why cutting it actively unblocks work.** PLAN V2:50-52 makes the copy grep gate
conditional on F1 — "ships in the same week the founder flips F1... until F1 is
flipped this is acknowledged as advisory only." That condition can never be met,
so by the plan's own logic the grep gate is permanently advisory and permanently
theater. Removing F1 removes the condition, and the gate becomes what it should
have been from the start: an ordinary blocking test in a suite that already has
the pattern (`tests/test_banned_copy_guard.py`, whose `_SURFACES` at `:31-44`
already includes `templates/landing.html` — only the phrase list at `:49-52` needs
extending).

Manual deploys make this *more* true, not less. A red test can no longer reach a
customer by accident; the only path to production is a deliberate human click. A
blocking test costs nothing and catches the class.

**What it costs to cut:** one item off the founder's decision list. That is the
point.

---

## CUT 4 — The "same pattern that made the blackout real" implementation of the freeze

**Delete:** the *mechanism* half of PLAN V2:122-124 — "enforced by
`scripts/safe_push.sh` reading those windows." **Keep the freeze.**

**Why.** `scripts/safe_push.sh:4-6` states its premise: "a push triggers a Render
deploy, a deploy restarts the single web worker." False since 2026-07-29
(`render.yaml:11`). The script gates `git push` (`:47`, `exec git push origin
HEAD:main`), which is now inert, while the operation that restarts the worker —
a human clicking Manual Deploy — has no gate. Extending a freeze into
`safe_push.sh` would block work from reaching `main`, where it sits harmlessly,
and would not block a single risky deploy. It buys a feeling of control and no
control, which is the definition of the theater the plan says it is against.

**Replace with, in the same hour:** the freeze tiers written as text into
`docs/DEPLOY_PROTOCOL.md` (which today contains no "Aug 8", no "Aug 25", no
"Sep 15", and whose `:8-9` "Every push to main restarts the ONE web worker" is
itself now false and should be corrected in the same edit). Text at the decision
point beats automation at the wrong point.

---

## CUT 5 — W5's four-week non-inferiority clock, as an August artifact

**Delete:** PLAN V2:156-162 from the pre-Sep-3 plan.

**Why it is safe.** It cannot start. It requires "four consecutive weeks of
final-render non-inferiority on current real inboxes" against a baseline;
`docs/THE_PLAN.md:31-36` retired the baseline; `docs/THE_PLAN.md:43-49` records
"Exit criteria: 0 of 6 met" and that the clock "has not started"; and per Cut 2
the instrument that would produce the comparison is blocked. PLAN V2:162 already
concedes "Completion date honestly UNPROVEN; not promised."

**Keep the contract itself**, permanently and in a separate document. The wrap
rule — new intelligence wraps the incumbent, never a cutover — is a standing
governance decision from `docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md`,
and it should not live inside a dated execution plan where it can expire with the
plan. That is how founder decisions get lost and re-derived wrong, which
`docs/handoffs/MISTAKES_LEDGER_2026-07-28.md` lists as a documented failure mode
of sessions in this repo.

---

## CUT 6 — F3, formally

**Delete:** PLAN V2:236-237.

**Why.** The founder already decided (`docs/THE_PLAN.md:220`, "ads continue
unchanged"), and per Deliverable 2 Hole 6 she decided on better facts than either
review had: `billing.py:46` `TRIAL_DAYS = 30`, changed 2026-07-30, one day after
PLAN V2 and the brief. The reviews' trial-burn argument was computed against 14
days. Ad click Aug 10 + 30 days = decision ~Sep 9, i.e. *after* CA volume
arrives, which inverts the argument.

Leaving F3 on the board as "required" means every future session re-litigates a
settled decision using stale arithmetic. Both reviews' F3 recommendation should
be marked **withdrawn on new facts**, in writing.

**Do not delete the underlying exposure.** Replace F3 with a narrower, factual
item: `entitlement.py:72` gates `ENTITLEMENT_ENFORCEMENT_ENABLED`, and `CLAUDE.md`
warns "enforcement must never be off while card-free is on." A 30-day card-free
trial with enforcement off, at $120/day of ad spend, is a real number nobody has
computed. Live flag state is **UNPROVEN** (brief:105-106). One question to the
founder replaces a strategy debate.

---

## WHAT THE CUTS BUY, AND WHERE IT GOES

Six deletions, removing four founder decisions (F1, F3, census schema approval,
the T14 design decision) and three engineering workstreams (census, lab track,
W5 clock) from the pre-Sep-3 window. By volume of plan text that is roughly the
20% the question asks for; by founder-attention it is considerably more.

Spend it on four things, all of which change rendered bytes and none of which
needs a new gate:

**A. Persist the `page_token` bit. One line.** `smart_scanner.py:2431` computes
`more = ' (list may extend further)' if page_token else ''` and uses it only in a
stdout print (`:2432-2437`). The durable row at `smart_scanner.py:2522-2523`
writes `f'listed={list_total} fetched={len(messages)}'` and drops it. Because
`fetch_limit = MAX_FETCH + 200` (`:2419`) caps `list_total` at ~600, a 600-message
inbox and a 6,000-message inbox are currently indistinguishable in the record.
Amendment B (PLAN V2:194-196) promises MAX_FETCH loss is "measured and alerted per
scan from day one"; this one line is the difference between that being true and
false during the flood. Highest value-per-character fix in the review.

**B. Verify the completeness copy against rendered bytes, then gate it.** Per
Deliverable 2 Hole 1, the 2026-07-29 scrub edited three unreachable tuples
(`digest_sender.py:324`, `:343`, `:349`; only call site `:17354` passes
`SATURDAY_RECAP_CLOSERS`; daily closer slot retired per `:16771-16773`) and one
exception-path tuple (`:1411-1421`, reached only per `:1412-1414`). Render one
real digest, grep the **bytes**, fix what is actually there, then extend
`tests/test_banned_copy_guard.py:49-52`. Do the same for
`templates/landing.html:695` / `:3` / `:9` / `:15` and
`drip_emails.py:596`/`:602`/`:725`/`:731`. **Batch all of it into ONE copy
approval and ONE deploy** — that is the Deliverable 3 §5 amendment, and it turns
five gate crossings into one.

**C. Write the freeze into `docs/DEPLOY_PROTOCOL.md`, and fix its two false
statements while there.** The tiers (Aug 8, Aug 25–Sep 15) are in no artifact.
While editing: `:8-9` "Every push to main restarts the ONE web worker" is false
under `render.yaml:11`, and Rule 7 `:42-44` "CI is a gate, not a suggestion"
contradicts `.github/workflows/tests.yml:1-18` ("a signal, not a brake"). An hour,
no gate, 7 days before the window.

**D. Ship the report-a-miss footer.** `digest_sender.py` contains zero references
to the route that exists at `web_server.py:6505`. It is the only customer input
channel into the recall loop the whole plan is about, it is small, and it slipped
precisely because it is small. Fold it into the same copy approval as B.

---

## THE ONE THING I WOULD NOT CUT

**The forward-in hold** (PLAN V2:43-46). It is the most disciplined judgment in
the document and the pressure to relax it will be highest exactly when the flood
starts and recall looks bad.

The refutation it rests on is fully confirmed at HEAD: two independent flags
(`forward_in.py:60-65`, `:68-79`, both default off), a fail-open gate
(`forward_in.py:501-504`, posture stated at `:26-28`), coverage limited to
`('events', 'schedule_changes')` (`forward_in.py:487`) with actions excluded
(`:476-478`), and original-date anchoring shadow-only (`:544-568`, "NEVER alters
the payload").

Given the product law that a confidently wrong date is worse than a miss, turning
on a parent-facing capture channel whose date gate fails **open** during the
highest-volume month of the year is the one change in this plan that could
produce a worse outcome than doing nothing. Keep the hold. Keep the personal
founder pilot before it. If anything, tighten it: the plan's contract says "every
dated item type on that channel," and the exclusion of action deadlines rests on
a docstring claim (`forward_in.py:476-478`) that deadlines are never rendered as
dates — a claim I did not verify and which the brief's own trap list
(brief:107-109, "comments lie") says should not be taken on trust. **UNPROVEN.**
Verify it before the contract is called complete.
