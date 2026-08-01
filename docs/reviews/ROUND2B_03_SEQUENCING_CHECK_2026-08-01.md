# Round-2B independent validation — Deliverable 3 of 5: SEQUENCING CHECK

Brief requirement: *"the plan runs Aug 8 / Aug 25-Sep 15 freezes. Verify each
workstream's items are actually shippable inside their window given the
greenlight gates (parser prompts, schema changes, customer copy all need
founder approval) — or name what silently slips."*
(`docs/reviews/EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:127-131`)

Today is **2026-08-01**. The CA-pipeline freeze is **Aug 8** — seven days.
The CA mail flood is **~Aug 10** (`EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:28`).
The fleet freeze is **Aug 25 – Sep 15** (`docs/EXECUTION_PLAN_SEPTEMBER.md:155-157`).

The answer to the brief's question is not the one the question anticipates.
**Founder greenlight is not the binding constraint.** Most of the approvals
PLAN V2 waits on were granted on 2026-07-30 and PLAN V2 does not know it. What
actually slips is bounded by three things the plan never costed: a freeze with
no enforcement mechanism, a release channel that is a 30-minute human-attended
window, and a dependency graph in which the plan's headline deliverable is
gated behind a task nobody has started.

---

## S0 — First, the capacity arithmetic nobody wrote down

Every item below competes for the same channel. Its width:

**Push windows.** `scripts/safe_push.sh:24-29` refuses 06:30-08:30 and
18:30-20:30 ET. Four hours a day unpushable, enforced by a script that exits 1
(`:42`).

**Deploy windows.** `render.yaml:11` is `autoDeploy: false`. `docs/THE_PLAN.md:118-120`:
*"the hub tells the founder when a batch is ready and what is in it; she deploys
manually, ideally ~8:30-9am ET (after morning sends, before ad spend ramps)."*

So the release channel is **one ~30-minute founder-attended slot per day**. Not
a CI pipeline, not a merge queue — a person, once a day, at a fixed hour.

**Between now and the Aug 8 freeze: at most 7 such slots.** Between Aug 8 and
Aug 25: emergencies only. Between Aug 25 and Sep 15: none.

`docs/THE_PLAN.md:121-123` adds the reason this cannot be widened: *"the
persistent disk holding SQLite can only attach to one instance, so Render must
stop the old instance before starting the new one... the health check 'shortens
the bad window, it does not eliminate it.' **True fix: the Postgres migration**."*
And Postgres cutover is frozen until October by explicit decision —
`docs/EXECUTION_PLAN_SEPTEMBER.md:150-153`: *"prod cutover remains FROZEN until
October (dual-write burn-in + founder-gated flip don't fit inside the freeze
calendar). Decision recorded; no session self-authorizes an earlier cutover."*

**Against that channel, the observed production rate is 155 commits in three
days** (`git log --oneline --since="2026-07-29" | wc -l` → 155). The plan has no
mechanism to convert that rate into seven deploys safely, and §S1 shows the
mechanism it promised does not exist.

---

## S1 — The freeze itself does not ship. T20 is undone with seven days left.

PLAN V2 W2 (`:122-124`):
> Freeze becomes a mechanism, not a memo: the Aug 8 / Aug 25-Sep 15 tiers are
> written into DEPLOY_PROTOCOL.md AND enforced by `scripts/safe_push.sh` reading
> those windows (same pattern that made the blackout real).

Neither half exists.

**The memo half.** `docs/DEPLOY_PROTOCOL.md` is 44 lines; I read all of them.
Seven rules, none of them a freeze tier. `grep -n "Aug 8\|Aug 25\|Sep 15\|freeze\|FREEZE"`
against it returns nothing. Rule 4 (`:26-28`) is the only date-sensitivity in the
file and it points the other way — *"a live customer-facing defect... ships
immediately."*

**The mechanism half is worse than absent — it is aimed at the wrong action.**
`scripts/safe_push.sh` is 47 lines. Its stated premise (`:4-6`):
> a push triggers a Render deploy, a deploy restarts the single web worker, and
> a restart during the digest send window can cost real customers their digest.

That premise died on 2026-07-30. `render.yaml:11` `autoDeploy: false`. `CLAUDE.md`
states it flatly: *"Pushing to `main` ships nothing."* The script's last line is
`:47` `exec git push origin HEAD:main` — it gates an action with no customer
consequence. Meanwhile the action that *does* restart the worker, Manual Deploy
in the Render dashboard, passes through no script, no clock check, and no
window.

Writing the freeze tiers into `safe_push.sh` as W2 instructs would therefore
produce a gate that **blocks pushes throughout the freeze while permitting
deploys throughout the freeze.** The same defect is visible in
`docs/DEPLOY_PROTOCOL.md:8` — *"Every push to main restarts the ONE web worker"* —
a false sentence sitting at the top of the document W2 wants to extend.

**T20 also carries a founder action that has no evidence of being taken.**
`docs/EXECUTION_PLAN_SEPTEMBER.md:155-157` ends *"Founder ack once."*
`docs/THE_PLAN.md:214-219` lists everything the founder has decided; T20 is not
among the Done items and not among the Open items (`:221-224`). It is not
pending. It is unmentioned.

**Consequence:** the Aug 8 and Aug 25 dates are calendar entries in two review
documents. Nothing in the repository will refuse anything on those dates. Every
sequencing claim downstream of "the freeze protects X" is unbacked.

**UNPROVEN:** whether the founder has verbally acked T20. Not derivable from
source; `docs/THE_PLAN.md` is the decisions ledger and it is silent.

---

## S2 — W2's own gate cannot operate: T16 does not exist, and the deadline is five days out

PLAN V2 W2 (`:118-121`):
> T16 canary (founder + 2-3 friendlies) stands up **BEFORE** T11; T11 ships only
> canary-green by **EOD Aug 6**, else deferred past Sep 15; acceptance for every
> W2 item includes one founder-plus-friendly FINAL-RENDER comparison, not sim
> output alone.

T16 is `docs/EXECUTION_PLAN_SEPTEMBER.md:143-146`: *"founder household + 2–3
friendlies; any pipeline change soaks one full digest cycle there before fleet.
**No full staging before October.**"*

Searched for it. `grep -rn "canary" --include=*.py .` returns seven hits, none of
them a cohort mechanism: `todo_promotion.py:132`/`:135` (a retired rollback
constant), `reconcile_guard.py:45`/`:113` (comments about a merge case),
`scripts/send_sms_beta_announcement.py:9`/`:45` and
`scripts/send_household_announcement.py:40` (a `--limit` flag on one-shot
announcement scripts). **There is no canary allowlist, no canary flag, no
soak-before-fleet gate.**

And `docs/THE_PLAN.md` — the live plan — never uses the word. `grep -n "canary\|T16\|T11" docs/THE_PLAN.md`
returns exactly one line, `:194`, and it is about T11 alone:
> New-sender capture hardening (T11) belongs here — the flood is new senders, and
> replayed history structurally cannot contain them.

So the two plans give T11 two incompatible treatments. PLAN V2: gated behind a
canary that does not exist, hard-deadlined EOD Aug 6, else **deferred past Sep 15**.
THE_PLAN: an unscheduled Phase-2 item under "RECALL CLIMB, STEERED BY EVIDENCE"
(`:190-196`), no gate, no date.

**What silently slips:** T11 is the single item both documents agree the flood
most needs — `docs/THE_PLAN.md:194` says the flood *is* new senders, and
`EXECUTION_PLAN_SEPTEMBER.md:113-119` scopes it with a hard acceptance bar
(*"new-sender in-window capture ≥90% on the corpus with marketing false-keep rate
unchanged"*). Building T16, standing up a cohort, running one full digest cycle,
and shipping T11 canary-green inside five days, through at most five deploy
slots, is not a schedule. It is a formality that will be waived. The plan's own
alternative — defer past Sep 15 — means **the flood is met with today's
new-sender capture**, which is the thing the plan was written to prevent.

Note also which lesson T11's guard encodes: `EXECUTION_PLAN_SEPTEMBER.md:114-118`
insists on *"never a bare keyword/domain auto-include (B-13/945 lesson)."* Shipping
T11 in a hurry, uncanaried, into the flood is precisely how that lesson gets
re-learned. Waiving the gate is not the cheap option.

---

## S3 — W1's headline deliverable is forbidden by W1's own acceptance rule for the entire back-to-school window

PLAN V2 `:104-106`:
> **No number is published as "the true scoreboard" until (a)+(b)+(c) reconcile.**
> Interim numbers publish with named blind axes.

Status of the three parts, as amended by round 2:

**(a) Parser-text parity + truncation metadata — SHIPPED.** Verified:
`sim_september.py:904` `graded_body, body_truncated = parser.prepare_email_body_for_prompt(em)`,
consuming the same method the parser uses (`claude_parser.py:8148`), with the
truncated flag threaded at `:910` and surfaced at `:940-945` and `:955-958`. This
is the one W1 deliverable that is genuinely done and genuinely correct.

**(b) Intake census — DEFERRED PAST THE FREEZE by PLAN V2's own round-2
amendment A** (`:184-194`): *"THE INTAKE CENSUS IS DEFERRED past the freeze. No
new tables under the Aug-8 clock."*

**(c) Per-recipient send manifest — DEMOTED TO OCTOBER by round-2 Partial 4**
(`:227-230`): *"demoted from blocking the interim scoreboard... the full HTML
conservation check becomes the **October-grade** acceptance criterion."*

Compose those three. (b) is post-freeze, (c) is October, and the rule says no
scoreboard number until all three reconcile. **PLAN V2 therefore prohibits
publishing a true scoreboard number at any point in August or early September.**
That is not a slip caused by execution risk; it is the arithmetic of the plan's
own amendments, and no line in the document acknowledges it.

The escape hatch — *"interim numbers publish with named blind axes"* — is then
closed from the other side by round-2 amendment D (`:202-204`):
> T14 SCOPE CORRECTED: eval isolation (or its interim supervised off-hours
> protocol) gates **ALL fleet-scale scoreboard runs** and any census-class write
> experiment.

T14 is unstarted. What exists in `web_server.py:6904-6957` is the single-worker
in-process sim runner — `:6904-6907` says so in its own comment (*"202 +
daemon-thread + result-file + poll plumbing (single-worker rule)"*), `:6912-6919`
`_sim_results_dir()`, `:6921-6957` `_run_september_sim_job(...)` calling
`run_september_sim_multi` (`:6938`) / `run_september_sim` (`:6942`) — running
inside the one gunicorn worker (`render.yaml:32` `--workers 1 --timeout 600
--graceful-timeout 600`). That is the pattern PLAN V2 ADOPTED #2 (`:24-30`) already
refuted. `docs/THE_PLAN.md:98-100` concedes it: the simulator *"Runs inside the
prod worker, so supervised off-hours only."*

And T14 has no owner and no date in either plan. It is absent from
`docs/THE_PLAN.md`'s Phase 2 list (`:180-208`) entirely.

**What silently slips:** the weekly fleet number (T17,
`EXECUTION_PLAN_SEPTEMBER.md:147-149`, explicitly conditioned — *"T14 makes it
safe"*), and with it the plan's entire claim to be measurement-led. The founder
enters the flood with no fleet recall figure. `docs/THE_PLAN.md:31-36` already
retired the old one: *"**The 30% number is RETIRED as uncalibrated**... A new
fleet recall number does not exist yet and nothing is quoted until it does."*
Nothing in the schedule produces the replacement before Sep 15.

---

## S4 — MAX_FETCH is frozen behind the same unstarted task, nine days before the flood

Round-2 amendment B (`PLAN_V2:194-196`):
> MAX_FETCH=400 is a PRODUCT RISK, not a log line. The listed-vs-fetched delta is
> measured and alerted per scan from day one; **RAISING the cap is blocked on the
> eval/worker isolation story** (do not repeat 2026-06-01).

`smart_scanner.py:2398` `MAX_FETCH = 400`. The pagination loop stops at
`fetch_limit = MAX_FETCH + 200` (`:2419-2420`), computes `list_total = len(messages)`
(`:2428`) and `truncated = list_total > MAX_FETCH` (`:2429`).

The blocker is T14, which §S3 shows is unstarted and unowned. So the cap holds
through the flood by default rather than by decision. A cap that is adequate in
July is a different instrument in a week when every school in California mails at
once — the truncation branch at `:2439-2443` chooses `messages[-MAX_FETCH:]` under
`prefer_newest`, which bounds the damage but does not remove it.

**The "alerted" half is also unbuilt.** The measurement is real:
`smart_scanner.py:2497-2502` populates `self.last_scan_stats` with `'listed'`,
`'metadata_failed'`, `'list_truncated'`. But nothing consumes it as an alert. And
the durable row is lossier than the stdout line: the print at `:2433-2434` carries
`fetched={MAX_FETCH} of>={list_total}{more}` — the `of>=` and the `{more}` suffix
both encode that `list_total` is itself a floor — while the capture_log row written
at `:2522-2523` reduces to `f'listed={list_total} fetched={len(messages)}'`, dropping
the floor marker. The durable record reads as exact when the number is a lower
bound. Under R11 (*skipped is not passed*) that is a instrument that overstates its
own certainty.

**What silently slips:** the word "alerted" in amendment B. The delta is
measured, logged, and unwatched.

---

## S5 — The greenlight gates the brief asks about are mostly already granted, and PLAN V2 is waiting on approvals that no longer exist

This is where the brief's framing needs correcting with receipts.

PLAN V2's founder-decisions block (`:232-240`) lists seven asks. Judged against
`docs/THE_PLAN.md:214-224`, the live decisions ledger, written 2026-07-30:

| PLAN V2 ask | Actual state | Receipt |
|---|---|---|
| **F1** Render Auto-Deploy → "After CI Checks Pass" | **VOID.** Auto-deploy turned OFF entirely. The click does not exist. | `render.yaml:11`; `THE_PLAN.md:219` *"auto-deploy off, manual batches"* |
| **F3** ads pause / waitlist-route | **DECIDED AGAINST both reviews.** | `THE_PLAN.md:219` *"ads continue unchanged"* |
| Copy approvals (closers, public pages, drips) | **GRANTED.** | `THE_PLAN.md:215` *"copy approvals"* under **Done** |
| Parser-prompt greenlight (#266 + completeness) | **GRANTED.** | `THE_PLAN.md:214` *"parser-prompt greenlight"* under **Done** |
| TEXT_DATE_AUTHORITY state confirmation | not in either ledger | — |
| T20 freeze ack | not in either ledger (see §S1) | — |
| Approve intake-census schema (R9 gate) | **MOOT** — census deferred past the freeze by round-2 A | `PLAN_V2:184-186` |

Five of seven are void, decided, or granted. **PLAN V2's opening 72-hour
sequence still spends hour 0 on one of them.** `PLAN_V2:206-208` and the round-2
recut at `:206-212`: *"(1) F3 ads pause/waitlist decision at hour 0."* A team
executing PLAN V2 literally would open the window re-litigating a closed
decision, then queue behind a founder click (F1) that was removed.

The gates that *are* actually open are a different list —
`docs/THE_PLAN.md:221-224`:
> **Open:** (1) set `KID_NAME_STOPWORDS_DERIVED=1`; (2) forward-in setup steps;
> (3) the 10 stale items — recoverable hide or leave; (4) preheader ellipsis
> contract; (5) whether a two-day closure should eventually render as one ranged
> row (product call, not a defect).

PLAN V2 mentions none of these five. Item (2) is the only overlap in substance —
PLAN V2 ADOPTED #5 (`:41-46`) covers forward-in safety — and it is also the item
`docs/THE_PLAN.md:185-189` puts on the critical path for surviving September:
> **CAPTURE LOOP** (makes September survivable regardless of recall). Forward-in
> finished and piloted by the founder... the public-address hop is the remaining
> step.

**So the real approval bottleneck for the flood is a DNS/address step on
forward-in**, and it appears in PLAN V2 only as a safety caveat, never as a
scheduled deliverable with an owner and a date.

**What silently slips:** nothing, because of approvals. The slippage is caused by
PLAN V2 tracking a stale approval set. The cost is misdirected hours at the most
expensive moment in the calendar.

---

## S6 — The deploy-model change silently redefines every "ships by" date in the plan

PLAN V2 was written 2026-07-29 against push-deploys. Its 72-hour opening
(`:206-215`) is scheduled in hours — *"Hours 0-12"*, *"12-36"*, *"36-48"*,
*"48-60"*, *"60-72"* — which only makes sense if merging is shipping.

It is not. `CLAUDE.md`, under **How deploys work**:
> **THIS MEANS: a merged fix is NOT live until someone deploys it.** Never call
> something "live" because it was pushed. `curl https://dailynest.io/health`
> returns the deployed commit SHA — check it against `git rev-parse origin/main`
> before reporting anything as shipped to customers. It is routine for prod to run
> hours behind `main`; that is the policy working, not a fault.

Apply that to the hour-by-hour plan. `PLAN_V2:213-215`:
> 60-72: digest-stopped watchdog; **public completeness copy corrected** (founder
> copy approval); ads resume/pause decision made from the manually reviewed
> canary, not the old sim score.

A copy correction merged at hour 72 is not customer-visible until the next
founder deploy slot. The public completeness promise on
`templates/landing.html:695` — `<h1>Never miss another <em>school deadline.</em></h1>` —
keeps running against live ad traffic until a human clicks Manual Deploy. Same for
every W3 item.

The compounding effect is worse than a fixed lag. Because there is one slot a day
and 155 commits landed in the last three days, work necessarily **batches**. A
freeze on Aug 8 against that rate produces exactly one shape: an enormous batch
deployed Aug 7 — the largest, least-soaked release of the cycle, landing
72 hours before the flood, with no staging (`EXECUTION_PLAN_SEPTEMBER.md:146`
*"No full staging before October"*) and no canary (§S2).

**What silently slips:** the meaning of "ships now." W3's *"Ships now"* heading
(`PLAN_V2:127`) is unachievable as written for any customer-visible item;
correctly stated it is "merges now, ships at the founder's next deploy."

---

## S7 — Two items in W3 marked "Ships now" have not shipped, and one of them regressed

`PLAN_V2:127-131` puts four things under **Ships now**. Checked each:

1. **Completeness closers replaced** (`digest_sender.py:324-337`) — **SHIPPED.**
   `digest_sender.py:325-333` carries the RETIRED comment naming the three
   removed strings, and the v1 fallback paths are scrubbed too (`:1411-1421`,
   `:1433-1438`). Correct and verifiable.

2. **Advisory grep gate** — **NOT SHIPPED, AND UNBUILDABLE AS SPECIFIED.** See
   Deliverable 2 H2: the banned phrase spans a Python string-literal boundary
   (`drip_emails.py:595-596`, `:724-725`), so `grep -n "gets smarter" drip_emails.py`
   returns nothing while the phrase ships. `tests/test_banned_copy_guard.py:49-52`
   has no rule for this class, and `_read` (`:55-58`) preserves newlines, so adding
   the phrase to `_BANNED_PHRASES` would not catch it either. The enforcement
   half was additionally conditioned on F1, which §S5 shows is void.

3. **"Gets smarter" drip copy removed** (`drip_emails.py:622,:628`) — **NOT
   SHIPPED, AND THE VIOLATION DOUBLED.** PLAN V2 cites two sites; there are now
   four, across two functions (`_drip_8` at `:585`, `_drip_10` at `:711`):
   `:595-596`, `:602-603`, `:724-725`, `:731-732`. Whoever added `_drip_10` copied
   the block. This item required no measurement and no approval — round-2 C
   (`:198-200`) says so explicitly: *"deleting a lie needs no measurement"* — and
   it still did not happen in three days and 155 commits.

4. **Report-a-miss footer link** (*"the /report-mistake route exists,
   web_server.py:5632"*) — **NOT SHIPPED.** The route exists but has moved to
   `web_server.py:6505-6560`; the cited line is stale. More to the point, there
   are **zero references to it in `digest_sender.py`**, so the footer link — the
   customer-facing half, the only half that matters — was never built.

Three of four "Ships now" items did not ship in the three days since the plan was
written, under no approval gate and no freeze. That is the most direct available
evidence about what this schedule will actually deliver.

---

## S8 — What silently slips, per workstream

| Workstream | Item | Stated window | Actual | What slips silently |
|---|---|---|---|---|
| W1 | (a) grader text parity | pre-freeze | **SHIPPED** (`sim_september.py:904-910`) | — |
| W1 | (b) intake census | pre-freeze | deferred by round-2 A (`:184-186`) | The conservation contract, the plan's *"single highest-value change"* (`:20-23`) |
| W1 | (c) per-recipient manifest | pre-freeze | demoted to October (`:227-230`) | The co-parent safety gap (Deliverable 2 H1) stays open through the flood |
| W1 | published true scoreboard | pre-freeze | **structurally impossible** — §S3 | The plan's headline claim; no fleet number exists all window |
| W2 | newest-first initial scan | 72h | **SHIPPED** (`smart_scanner.py:2439-2443`) | — |
| W2 | durable MAX_FETCH / metadata / body records | 72h | durable **yes** (`:2489`, `:2732`, `:2522-2523`); **alertable no** | The word "alerted"; the delta is measured and unwatched |
| W2 | raise MAX_FETCH | blocked on T14 | T14 unstarted, unowned | The cap holds through the flood by default, not decision |
| W2 | six "or Family" prompt deletions | 72h, post-greenlight | greenlight **granted** (`THE_PLAN.md:214`); **4 of 6 sites survive** as a reword — `claude_parser.py:7354`, `:7371`, `:7384`, `:7393` | `THE_PLAN.md:67` files it *"deleted \| none \| live"*. A partial change recorded as complete |
| W2 | T16 canary before T11, T11 by EOD Aug 6 | Aug 6 | T16 does not exist in code | T11 ships uncanaried or defers past Sep 15 — either way the flood meets today's new-sender capture |
| W2 | freeze as mechanism | pre-Aug 8 | T20 undone; `safe_push.sh` gates a no-op | The freeze has no enforcement at all — §S1 |
| W3 | closers | now | **SHIPPED** | — |
| W3 | grep gate | now | cannot see the copy — §S7.2 | A green gate over a live violation |
| W3 | drip copy | now | **regressed 2 → 4 sites** | Founder directive `HANDOFF_2026-07-28_EVENING.md:155` unenforced |
| W3 | report-a-miss footer | now | route only; zero `digest_sender.py` refs | Every miss stays invisible; the recall test-case pipeline never starts |
| W3 | public completeness copy | immediate, post-approval | approval **granted**; `templates/landing.html:695` still live | A false promise runs against paid traffic |
| W3 | "We looked at N" | with census | census deferred | Correctly staged. Only correctly-sequenced staged item in the plan |
| W4 | lab track | de-scheduled (`:222-226`) | consistent with `THE_PLAN.md:197-203` | — |
| W5 | the wrap | October, *"UNPROVEN"* | honestly labelled | — |
| T14 | eval isolation | design task | unstarted, unowned, absent from `THE_PLAN.md` | Blocks W1's number, W2's cap raise, W4, and T17 — the plan's widest single dependency |

---

## S9 — The one sequencing fact that dominates all others

The freeze is nine days from the flood, the release channel is one human-attended
slot a day, and the gate that is supposed to protect the window
(`scripts/safe_push.sh`) points at an action that no longer ships anything
(`render.yaml:11`).

Under those conditions the schedule does not fail loudly on Aug 8. It fails the
way `docs/handoffs/MISTAKES_LEDGER_2026-07-28.md:16-20` describes: quietly, with
green checks. `safe_push.sh` will exit 0. CI will pass —
`.github/workflows/tests.yml:3-8` states outright *"It deliberately does NOT gate
deploys"*, and `:10-14` describes quarantining *"~65 known-red tests"* as
`@pytest.mark.xfail(strict=False)` while `grep -rn "xfail" tests/ | wc -l` returns
**87**. The banned-copy guard will pass over four live violations. The census will
report improved coverage. And the founder will deploy one very large batch on the
morning of Aug 7 into the busiest mail week of her year.

**The minimum change that makes any of the rest of this schedule meaningful:**
move the freeze gate off `safe_push.sh` and onto the deploy. There is no script
between the founder and Manual Deploy, so the mechanism has to be procedural —
a one-line, dated freeze section at the top of `docs/DEPLOY_PROTOCOL.md` that the
hub reads aloud when it says "this batch is ready," plus deleting the two false
sentences in that file (`:8` and rule 7 at `:42-44`) so the document stops
describing a deploy model that ended on 2026-07-30. That is an hour of work and
it is the difference between a freeze and a date on a page.
