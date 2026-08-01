# Round-2 review, Deliverable 5 of 5 — FINAL VERDICT

Task per brief:134-136 — "RUN / AMEND (with the specific amendments) / REJECT
(with the replacement), and what YOU would do in the next 72 hours if this were
your company, given ads are live and CA floods in ~12 days."

Reviewed at `overnight/judge-shipready`, HEAD `eb15318`, on **2026-08-01**. The
brief was written 2026-07-29, so "~12 days" is now ~9: CA floods ~Aug 10, the
CA-affecting freeze is Aug 8, seven days out.

---

# VERDICT: **AMEND**

Not RUN, because one amendment is unimplementable against the current host
configuration, the plan's stated baseline has been retired by the founder, both
of its required founder decisions have been decided the other way, and its
cheapest workstream edits code that has not rendered to a customer since May.

Not REJECT, because the plan's core judgments are sound and several are better
than the track record in `docs/handoffs/MISTAKES_LEDGER_2026-07-28.md` would
predict. The forward-in hold (PLAN V2:43-46) is correct and important. The
staging of the coverage receipt behind the census (PLAN V2:38-42) is correct. The
Resend correction (PLAN V2:71-79) is honestly self-limited to "submitted payload,
never what the customer saw." The wrap-not-cutover contract (PLAN V2:53-57)
conforms to a standing founder decision. The 72-hour opening largely executed.
Replacing a document with this much right in it would cost more than fixing it.

**The plan's failure mode is not dishonesty and not bad judgment. It is cadence.**
PLAN V2 plans at a weekly rhythm in a repo that moves hourly, and it contains no
rule for what to do when the plan and the tree disagree. Every material defect
below is a version of that.

---

## THE SEVEN AMENDMENTS

### Amendment 1 — Retire PLAN V2 as a live document; fold the survivors into `docs/THE_PLAN.md`
`docs/THE_PLAN.md:1-10` already declares itself the "Single entry point... Founder
GO 2026-07-29; rewritten 2026-07-30 after Phase 1 shipped, because the first
version was stale within a day." Two plan documents are live and they contradict
each other on the baseline (PLAN V2:11 vs `docs/THE_PLAN.md:31-36`) and on the
founder decisions (PLAN V2:232-240 vs `docs/THE_PLAN.md:216-220`).

`MISTAKES_LEDGER_2026-07-28.md` lists founder decisions being lost across sessions
and re-derived wrong as a documented failure pattern. Two contradicting plans is
the mechanism that produces it. Keep one. The survivors worth carrying over are
the forward-in hold, the coverage-receipt staging, the wrap contract, and the
"submitted payload, not what the customer saw" language.

### Amendment 2 — Delete F1; ship the copy grep gate now as a blocking test
`render.yaml:11` is `autoDeploy: false`. "After CI Checks Pass" is a mode of
auto-deploy; it does not exist to be flipped. PLAN V2:50-52 makes the grep gate
conditional on that flip, so as written the gate is permanently advisory —
permanently the theater the plan says it opposes.

Manual deploys make a blocking test *safer* to add, not riskier: a red test can no
longer reach a customer by accident. Extend `tests/test_banned_copy_guard.py:49-52`;
`_SURFACES` at `:31-44` already covers `templates/landing.html`.

While there, fix `.github/workflows/tests.yml:1-18`, which still asserts "Render
auto-deploys on push to `main` independently of GitHub Actions." It no longer
does.

### Amendment 3 — Re-verify the completeness-copy scrub against rendered bytes, and batch the remainder into ONE approval
The 2026-07-29 scrub edited unreachable code. `_v2_pick_closer`
(`digest_sender.py:17263`) has exactly one call site, `:17354`, and it passes
`SATURDAY_RECAP_CLOSERS`; `DAILY_DIGEST_CLOSERS` (`:324`), `DAILY_QUIET_CLOSERS`
(`:343`) and `DAILY_HEAVY_CLOSERS` (`:349`) are unreachable; the daily closer slot
was retired 2026-05-09 per `digest_sender.py:16771-16773` ("no closer rendered at
all"); the guard `_v2_validate_parsed_hero` (`:16395`) has zero callers. The v1
list (`:1411-1421`) is reached only on an exception path, per its own comment at
`:1412-1414`.

Meanwhile `"Already handled."` survives at `:336`, `"Busy, but covered."` at
`:353`, `<h1>Never miss another <em>school deadline.</em></h1>` at
`templates/landing.html:695` (plus `:3`, `:9`, `:15` — title, Open Graph, Twitter
card), and "smarter every time you tap it" at `drip_emails.py:596` **and** `:725`
with "learns what to keep out" at `:602` and `:731` — twice the surface
PLAN V2:130 scoped.

Two changes to the plan: (a) acceptance for any copy change is a grep of the
**rendered bytes**, per binding rules R2 and R7, not a reading of the constant;
(b) batch every remaining copy item — closers, landing H1 and meta, drips,
report-a-miss footer — into **one** founder approval and **one** manual deploy.
Per Deliverable 3 §5, items in this repo ship in inverse proportion to founder
gate crossings; this converts five crossings into one.

### Amendment 4 — Move the freeze from `safe_push.sh` to the deploy decision
Delete "enforced by `scripts/safe_push.sh` reading those windows"
(PLAN V2:122-124). Keep the freeze.

`scripts/safe_push.sh:4-6` premises itself on "a push triggers a Render deploy" —
false since `render.yaml:11`. It gates `git push` (`:47`), now inert, while the
human Manual Deploy click that actually restarts the single worker
(`render.yaml:32`, `--workers 1`; disk constraint `render.yaml:37-41`) has no gate
at all. Extending a freeze into the push blocks the safe action and leaves the
dangerous one untouched.

Write the tiers as text into `docs/DEPLOY_PROTOCOL.md`, which today contains no
"Aug 8", no "Aug 25", no "Sep 15". Correct its two false statements in the same
edit: `:8-9` ("Every push to main restarts the ONE web worker") and Rule 7
`:42-44` ("CI is a gate, not a suggestion"), which contradicts
`.github/workflows/tests.yml:1-18`.

### Amendment 5 — Persist the `page_token` bit so amendment B is true
PLAN V2:194-196 promises the MAX_FETCH delta is "measured and alerted per scan
from day one." It is measured but not sized. `smart_scanner.py:2419`
`fetch_limit = MAX_FETCH + 200` and `:2420`'s loop cap `list_total` (`:2428`) at
~600, so a 600-message inbox and a 6,000-message inbox both record
`listed=600, fetched=400`. The distinguishing bit is computed at
`smart_scanner.py:2431` (`more = ' (list may extend further)' if page_token`) and
used only in a stdout print (`:2432-2437`); the durable reason at
`smart_scanner.py:2522-2523` drops it.

One line. It is the difference between the flood's capture loss being measured
and merely being logged, and the plan has already committed not to raise the cap
until T14 lands (PLAN V2:195-196), which per Deliverable 3 is nowhere before
Sep 15.

### Amendment 6 — Mark F3 withdrawn on new facts, and replace it with the entitlement question
`docs/THE_PLAN.md:220` records "ads continue unchanged." That decision is better
than both reviews' recommendation, because both computed the trial-burn argument
against a 14-day trial (brief:21) and `billing.py:46` is now `TRIAL_DAYS = 30`,
changed 2026-07-30 — the day after PLAN V2 and the brief. Ad click Aug 10 + 30
days ≈ Sep 9 decision, i.e. after volume arrives, which inverts the argument.

Say "withdrawn on new facts" in writing, or every future session re-litigates it
with stale arithmetic. Replace it with a narrower question: `entitlement.py:72`
gates `ENTITLEMENT_ENFORCEMENT_ENABLED`, and `CLAUDE.md` warns "enforcement must
never be off while card-free is on." A 30-day card-free trial with enforcement
off at $120/day of spend is a number nobody has computed. Live flag state is
**UNPROVEN** (brief:105-106) — it is a question for the founder, not a claim.

### Amendment 7 — State that executing this plan breaches the moratorium, and put a counter in
`docs/THE_PLAN.md:150-158` concedes Phase 1 "added roughly 17 new flags/guards and
deleted none... the plan's own counter would call this a breach."
`docs/THE_PLAN.md:43-49` scores exit criterion 4 as having "went the WRONG WAY."
Every remaining PLAN V2 workstream adds gates: the census, the grep gate, the
watchdog flag, forward-in's fail-closed contract. And per
`docs/reviews/FULL_STACK_REVIEW_2026-07-28.md:47-48` the A4 automated counter does
not exist, so exit criterion 4 is unmeasurable and the regression will be
invisible.

A plan whose successful completion guarantees the regression of one of its own
six exit criteria, with the detector unbuilt, must say so in its own text.

---

## WHAT I WOULD DO IN THE NEXT 72 HOURS

My company, my money, ads live at $120/day, CA floods in ~9 days, freeze in 7.
Sequenced by what changes a rendered byte, and by what crosses the fewest founder
gates.

**Hour 0 — one message to the founder, four items, no strategy debate.**
Not a plan review. Four asks:
1. Is `MISSED_DIGEST_ALERT_ENABLED` on in Render? Two project documents disagree —
   `docs/THE_PLAN.md:56-87` says the watchdog is live, `CLAUDE.md` lists the flag
   as awaiting a flip. This is the alarm for the highest-severity failure class
   (PLAN V2:58-61) and I cannot resolve it from the repo (R10).
2. Are `CARD_FREE_TRIAL_ENABLED` and `ENTITLEMENT_ENFORCEMENT_ENABLED` both on?
   `CLAUDE.md` says enforcement must never be off while card-free is on, and the
   trial is now 30 days (`billing.py:46`).
3. Approval for **one** batched copy change (item at hour 12).
4. F1 and the census-schema approval are **withdrawn** — she does not need to
   think about either again.

Everything else in this list needs no gate.

**Hours 0–4 — the one-line capture fix, and read one real digest.**
Persist `page_token` presence into `smart_scanner.py:2522-2523` (Amendment 5).
Then, separately and more importantly: render one real household's digest and
read the bytes. Not the constants. Per R7 and Deliverable 2 Hole 1, nobody in
this project has confirmed what completeness language actually reaches a customer
today — the last scrub proved only that unreachable tuples changed. This is a
half-day and it is the highest-information action available.

**Hours 4–12 — assemble ONE copy patch from what the bytes actually said.**
Whatever the render shows, plus `templates/landing.html:695`/`:3`/`:9`/`:15`
(the H1 and the Open Graph / Twitter card that every social preview of an ad
landing page uses), plus `drip_emails.py:596`/`:602`/`:725`/`:731`, plus the
report-a-miss footer linking `web_server.py:6505` — which has zero references in
`digest_sender.py` today and is the only customer input channel into the recall
loop the entire plan is about. One diff, one approval, one deploy.

**Hours 12–16 — the grep gate, blocking.**
Extend `tests/test_banned_copy_guard.py:49-52` with the completeness vocabulary
found in the rendered bytes. `_SURFACES` (`:31-44`) already includes
`templates/landing.html`. Blocking, not advisory (Amendment 2). This is what
stops the hour-4 finding from silently returning, and it is the only durable
artifact produced in the whole 72 hours.

**Hours 16–20 — write the freeze down.**
The Aug 8 and Aug 25–Sep 15 tiers into `docs/DEPLOY_PROTOCOL.md`, plus the
`/admin/deploy-readiness` view described in Deliverable 2 Hole 3: freeze-window
state, `git rev-parse origin/main` versus the SHA at `/health`, in-flight
`scan_jobs`/`digest_jobs` per `DEPLOY_PROTOCOL.md:20-24`, and the CI conclusion
for that SHA. That is what makes CI decision-relevant without F1, and it puts the
control at the verb that actually restarts the worker.

**Hours 20–48 — the canary, because T11's no-go depends on it.**
PLAN V2:118-120 pre-commits T11 to canary-green by EOD Aug 6 or deferred past
Sep 15. Whether a standing canary cohort exists is **UNPROVEN** from the repo. On
Aug 1 that leaves five days. Either stand up founder + 2–3 friendlies with a real
final-render comparison now, or invoke the no-go early and stop spending
attention on T11. Invoking it early is a good outcome; the pre-commitment is the
best process artifact in the plan.

**Hours 48–72 — deploy the batch, then verify against production, not against
the diff.**
One manual deploy outside 06:30–08:30 and 18:30–20:30 ET. Then
`curl https://dailynest.io/health` and compare the returned SHA to
`git rev-parse origin/main` — `render.yaml:5-10` is explicit that a merged fix is
not live until someone deploys it, and this is the step that has historically
been skipped. Then re-read one real sent digest and confirm the copy actually
changed for a customer.

**What I would NOT do in these 72 hours:** enable forward-in
(`forward_in.py:60-79` — two independent flags, a fail-open gate at `:501-504`,
coverage limited to events/schedule_changes at `:487`); build any census table;
run any fleet-scale eval; touch `dual_write.py` or `database_pg.py`; or reopen
the ads decision.

---

## THE ONE SENTENCE I WOULD PUT AT THE TOP OF THE AMENDED PLAN

*Every acceptance criterion in this plan is a grep of production bytes or a
statement labelled UNPROVEN — because the last plan's cheapest, safest, most
obviously-correct change edited a tuple that no customer has seen since May 9,
and nothing in the process caught it for three days.*

That is the finding I would want the founder to carry out of this review. Not
that PLAN V2 is wrong — most of it is right — but that a plan which adopts
"RENDER IS THE ACCEPTANCE TEST" as a binding rule and then exempts its own
copy work from it will reproduce the ledger it was written to close.
