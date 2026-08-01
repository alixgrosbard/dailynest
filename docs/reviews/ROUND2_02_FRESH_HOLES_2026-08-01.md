# Round-2 review, Deliverable 2 of 5 — FRESH HOLES

Task per brief:120-127 — "at least three material problems ROUND 1 DID NOT
RAISE. Round 1 focused on instrumentation and sequencing; look where it didn't."

Seven below. Holes 1–3 are the ones I would act on this week.

---

## HOLE 1 — PLAN V2's flagship customer-facing fix edits code that has not rendered to a customer since 2026-05-09

This is the most consequential thing I found, because it is the plan reproducing
the exact failure the plan was written to stop.

**What the plan promises.** PLAN V2:128-129, W3, under "Ships now":
"completeness closers replaced (digest_sender.py:324-337)". Round-2 amendment C
(PLAN V2:198-200) elevates it: "Removing false claims (closers, landing/faq
completeness promises, drip copy) still ships — **deleting a lie needs no
measurement**." That sentence is the justification for shipping it unverified.

**What the code says.** `digest_sender.py:324-342` is `DAILY_DIGEST_CLOSERS`, and
it carries a retirement comment at `:325-332` asserting the removed phrases were
"completeness claims rotating into REAL customer digests -- not marketing copy,
the product itself." I traced whether that is true.

Every reference to the daily closer libraries in the file:

```
324: DAILY_DIGEST_CLOSERS = (
343: DAILY_QUIET_CLOSERS = (
349: DAILY_HEAVY_CLOSERS = (
17263: def _v2_pick_closer(self, library, content_tone='baseline', salt='')
17276-17279:   (tone swap, inside _v2_pick_closer, only if the caller passed
               DAILY_DIGEST_CLOSERS)
17354: closer = self._v2_pick_closer(SATURDAY_RECAP_CLOSERS, salt='recap')
```

`_v2_pick_closer` has **exactly one call site**, `digest_sender.py:17354`, and it
passes `SATURDAY_RECAP_CLOSERS`. The tone swap at `:17276-17279` tests
`library is DAILY_DIGEST_CLOSERS`, which no caller ever satisfies. All three
daily closer tuples are **unreachable constants**.

The daily path says so itself. `_v2_compose_daily_headline`, docstring at
`digest_sender.py:16769-16791`: "Returns (coral_part, '') — the second slot is
preserved for caller compatibility but is now ALWAYS empty. **The italic-blue
closer slot was retired May 9 2026** in favor of a two-slot design (hero +
narrative) **with no closer rendered at all.**"

The safety net around it is dead too. `_v2_validate_parsed_hero`
(`digest_sender.py:16395-16433`) exists to block `'already handled'`,
`'sorted before coffee'`, `'all squared away'`, `'already on top of it'` when
actions are pending. Grepping the whole file, `_v2_validate_parsed_hero` appears
**once** — its own `def`. Zero callers. And the parser has been told to stop
producing the inputs: `claude_parser.py:8658` — "Hero/headline composition is now
state-driven and deterministic in the renderer... **Do not generate hero_coral or
hero_blue.**"

The v1 constants got the same 2026-07-29 scrub (`CLOSERS_MORNING` /
`CLOSERS_EVENING`, comment `digest_sender.py:1411-1421` listing removals:
"Nothing missed...", "All caught up...", "Nothing slipped. Nothing will."). Those
at least have a call site — `digest_sender.py:3770-3771` inside `_generate_html`
(def `:3428`), rendered at `:3788` — but the comment at
`digest_sender.py:1412-1414` concedes: "This v1 list is only reached when
`_generate_html_v2` raises and the renderer falls back."

**So the entire 2026-07-29 completeness-copy scrub touched: three unreachable
tuples, and one tuple that renders only on an exception path.**

**And the claims that DO survive were not removed.** Still in
`DAILY_DIGEST_CLOSERS`: `"Already handled."` (`digest_sender.py:336`),
`"Sorted before coffee."` (`:340`). Still in `DAILY_HEAVY_CLOSERS`:
`"Busy, but covered."` (`:353`) — semantically identical to the
`"We've got you covered."` the scrub deleted. If any of these tuples is ever
re-wired to the daily path, the completeness claim comes back with it.

**Why this is a fresh hole and not a nitpick.** `docs/handoffs/MISTAKES_LEDGER_2026-07-28.md`
identifies the house failure pattern as fixes aimed one layer from where output
is produced, validated against a proxy. `HANDOFF_2026-07-28_EVENING.md` §3 makes
it binding rule **R2 — RENDER IS THE ACCEPTANCE TEST** and **R7 — TRACE FROM THE
RENDERED BYTES BACKWARDS**. PLAN V2 adopts that framing throughout and then, in
the one workstream it declares needs no measurement, edits a constant instead of
a rendered byte. "Deleting a lie needs no measurement" (PLAN V2:199) is the
precise sentence that let this through: it is true that deleting a lie needs no
*accuracy* measurement, and false that it needs no verification that you deleted
the thing customers read.

**What I cannot tell you.** Whether a completeness claim reaches a customer today
from some *other* producer in the 20k-line renderer. **UNPROVEN.** I established
what the plan's target does (nothing) and did not enumerate every string in the
send path. That enumeration is the work W3 should have done and did not.

**Cost to fix: hours.** Render one real digest for a real household, read the
bytes, grep the bytes — not the source — for the completeness vocabulary. Then
put the phrase list into `tests/test_banned_copy_guard.py` beside
`_BANNED_PHRASES` (`:49-52`).

---

## HOLE 2 — The rest of the "deleting a lie" workstream also did not ship, and the plan under-counted its own surface

Same workstream, three more targets. I checked each.

**(a) Drip copy — NOT REMOVED, and there are two copies, not one.**
PLAN V2:130 says "'gets smarter' drip copy removed (drip_emails.py:622,:628)."
At HEAD:
- `drip_emails.py:596` — `"smarter every time you tap it.\n\n"` inside `_drip_8`
  (def `:585`).
- `drip_emails.py:725` — the identical string inside `_drip_10` (def `:711`).
- `drip_emails.py:602` and `:731` — `"DISMISS - Not relevant? Tap it. DailyNest
  learns what to keep out of your digest next time."`

Both claims are live in both drips. The plan named one drip and one line pair;
the surface is twice that size. Whether these currently send depends on
`CRM_EMAILS_PAUSED` (`drip_scheduler.py:47`, `:86`, `:205`) — **UNPROVEN**, prod
env per brief:105-106. But "paused" is not "removed," and the plan promised
removed.

**(b) Public completeness promises — PARTIALLY removed, with the loudest one
still live.** PLAN V2:135-137 names `landing.html:1185`, `:1217`,
`for_parents.html`, `faq.html`. Good news first: `faq.html` and
`for_parents.html` now contain **zero** matches for "Nothing"/"nothing", and
`landing.html:1185`/`:1217` are now timeline-mockup markup. Those were cleaned.

Still live on the landing page:
- `templates/landing.html:695` — `<h1>Never miss another <em>school
  deadline.</em></h1>` (the `preview_r2` hero variant).
- `templates/landing.html:3` — page `<title>`, `preview_r2` branch: "Never miss
  another school deadline. DailyNest."
- `templates/landing.html:9` — `og_title`, same string.
- `templates/landing.html:15` — `twitter_title`, same string.

"Never miss another school deadline" is a stronger completeness promise than any
phrase the scrub deleted, it is the **H1 on an ad landing variant** while
`docs/THE_PLAN.md:31-36` says no fleet recall number exists, and it is in the
Open Graph and Twitter card metadata, so it is what gets rendered in every social
and messaging-app preview of the site. Note that `tests/test_banned_copy_guard.py`
already scans `templates/landing.html` (`_SURFACES`, `:32`) — the file is under
guard, the phrase list just does not include this class.

**(c) The report-a-miss footer — NOT SHIPPED.** PLAN V2:129-130 lists it under
"Ships now". The route exists (`web_server.py:6505`,
`@app.route('/report-mistake', ...)`; the plan's `:5632` has drifted). Grepping
`digest_sender.py` for `report-mistake`, `report_mistake`, `expected something`,
`I expected` returns **nothing**. The digest still has no way for a parent to
say "you missed something," which means the plan's own recall-improvement loop
has no input channel from customers.

**Aggregate:** of W3's four "Ships now" items, one landed (part of the public
copy), one is unreachable (closers, Hole 1), one is untouched and twice as large
as scoped (drips), one does not exist (footer). W3 is the workstream PLAN V2
declared the safest and cheapest. It is the workstream with the worst completion
rate.

---

## HOLE 3 — The deploy-safety mechanism now guards a causal chain that no longer exists, while the real deploy risk is ungated

Round 1 raised "red commits still deploy to the fleet" and PLAN V2 answered with
F1. Neither noticed that the founder's 2026-07-29 decision inverted the entire
safety model and invalidated the machinery both documents rely on.

**The mechanism.** `scripts/safe_push.sh` blocks pushes during 06:30–08:30 and
18:30–20:30 ET (`:24-29`, `in_blackout()`), with `FORCE_BLACKOUT_PUSH=1` as the
override (`:32`). Its stated premise, `scripts/safe_push.sh:4-6`: "a push
triggers a Render deploy, a deploy restarts the single web worker, and a restart
during the digest send window can cost real customers their digest."

**That premise is false as of 2026-07-29.** `render.yaml:11` `autoDeploy: false`;
`render.yaml:5-10` "Pushing to main no longer ships anything."

So `safe_push.sh` blocks a *push* — an operation that is now inert — while the
operation that actually restarts the worker (a human clicking Manual Deploy in
the Render dashboard) has **no gate at all**. The repo's most-cited safety
control is guarding the wrong verb. `render.yaml:37-41` confirms the danger is
undiminished: the persistent disk "can only mount to one instance at a time, so
Render must stop the old instance before starting the new one. That means this
shortens the bad window, it does not eliminate it."

**`docs/DEPLOY_PROTOCOL.md` is stale in the same way, and self-contradictory in
another.** `:8-9` — "Every push to main restarts the ONE web worker." False.
`:13-14` (Rule 1) frames blackouts around pushes. And Rule 7 (`:42-44`) — "CI is
a gate, not a suggestion" — is directly contradicted by
`.github/workflows/tests.yml:1-18`: "It deliberately does NOT gate deploys...
For now this is a signal, not a brake."

**Why this matters for PLAN V2 specifically.** W2 (PLAN V2:122-124) says: "Freeze
becomes a mechanism, not a memo: the Aug 8 / Aug 25-Sep 15 tiers are written into
DEPLOY_PROTOCOL.md AND enforced by scripts/safe_push.sh reading those windows
(same pattern that made the blackout real)."

Three problems, all verified:
1. **The tiers are in neither.** `docs/DEPLOY_PROTOCOL.md` is 45 lines and
   contains no "Aug 8", no "Aug 25", no "Sep 15", no freeze section.
   `scripts/safe_push.sh` is 47 lines and reads only the clock (`:21`,
   `H=$(TZ=America/New_York date +%H%M)`). T20 remains unwritten, seven days
   before the CA freeze it describes.
2. **The pattern being copied no longer works.** "Same pattern that made the
   blackout real" — the blackout is no longer real, because it gates a push that
   no longer deploys.
3. **Extending it would make things worse.** A freeze enforced at `git push`
   under manual deploys does not stop a risky deploy; it stops work from
   reaching `main`, where it would sit harmlessly. It penalizes the safe action
   and leaves the dangerous one untouched.

**The correct control, which neither review proposed:** the freeze belongs at the
deploy decision, not the push. Concretely — a `/admin/deploy-readiness` check the
founder loads before clicking Manual Deploy, reporting (a) the freeze window
state, (b) `git rev-parse origin/main` vs the SHA at `/health`, (c) in-flight
`scan_jobs`/`digest_jobs` per `DEPLOY_PROTOCOL.md:20-24`, (d) the CI conclusion
for that SHA. That converts CI from advisory to decision-relevant **without**
needing F1, which is the amendment PLAN V2 could not implement (see Deliverable
1, ADOPTED-7).

---

## HOLE 4 — The scoreboard samples oldest-first: the measuring instrument still has the bug production just fixed

PLAN V2's W2 headline capture fix is newest-first initial scan, and it shipped
(`smart_scanner.py:2413`, `:2443`). W1 is "TRUE SCOREBOARD." Neither review
checked whether the scoreboard reads the same slice of mail production does.

It does not. `sim_september.py:719-724`:

> "WHICH slice we examined: the live fetch keeps the OLDEST tail of the window
> (Gmail returns newest-first; `_live_fetch_metadata` does `messages[-cap:]`)
> then we take the head here, **so a truncated LIVE run over-samples the EARLY
> part of the window**."

followed by `window_selection = 'oldest_first'` (`sim_september.py:724`).

That is the *identical* defect — Gmail returns newest-first, code slices the
oldest tail — that B1 removed from production. The measurement instrument now
disagrees with the measured system about which mail it looks at.

Two consequences PLAN V2 does not anticipate:

1. **The B1 fix is unmeasurable by the instrument the plan uses to grade it.** A
   before/after run of the sim over a truncated window compares two oldest-first
   samples; the change it is grading only affects which messages survive
   newest-first. The plan's acceptance criterion for W2 items — sim output plus a
   final-render comparison (PLAN V2:120-121) — leans on a number that is
   structurally insensitive to the fix.
2. **The denominator is already unquotable and the plan quotes it anyway.**
   `sim_september.py:717-718`: `window_truncated = total_in_window >= max_emails`
   and `window_total_available = 'unknown' if window_truncated else
   total_in_window`. When truncated, the sim itself says the total is *unknown*.
   PLAN V2:11 still opens by treating "30% window recall" as binding context.
   `docs/THE_PLAN.md:31-36` retires it. The sim's own code agrees with THE_PLAN,
   not with PLAN V2.

Credit where due: `sim_september.py:710-716` is unusually candid — "This must be
LOUD... so nobody quotes a truncated recall as an inbox-level number." The
instrument warns about exactly the misuse the plan commits.

---

## HOLE 5 — The MAX_FETCH product risk cannot be sized, so amendment B's alert cannot do its job

PLAN V2:194-196 (amendment B) is emphatic: "MAX_FETCH=400 is a PRODUCT RISK, not
a log line. The listed-vs-fetched delta is measured and alerted per scan from day
one." Round 1 raised the cap; neither round checked whether the delta is
*computable*.

It is bounded, and the bound is below the flood. `smart_scanner.py:2398`
`MAX_FETCH = 400`; `smart_scanner.py:2419` `fetch_limit = MAX_FETCH + 200`;
`smart_scanner.py:2420` `while len(messages) < fetch_limit`. `list_total`
(`:2428`) therefore saturates at ~600. In September, a 600-message inbox and a
6,000-message inbox both report `listed=600, fetched=400` — a delta of 200 in
both cases, understating the second by an order of magnitude.

The single bit that would distinguish them is computed and then discarded.
`smart_scanner.py:2431`: `more = ' (list may extend further)' if page_token else
''` — used only in the stdout print (`:2432-2437`). The durable row written at
`smart_scanner.py:2522-2523` uses
`f'listed={list_total} fetched={len(messages)}'`. The `page_token` signal never
reaches the database.

Amendment B also says raising the cap "is blocked on the eval/worker isolation
story (do not repeat 2026-06-01)." The rationale comment at
`smart_scanner.py:2392-2397` records that incident and justifies 400 as "~240 for
the heaviest inbox we have" — a pre-flood figure. So the plan has committed to
(a) not raising the cap until T14 lands, and (b) T14 being a design task with no
date (PLAN V2:148-154). The cap is frozen through the flood by construction, and
the alert that was supposed to make that safe cannot report how unsafe it is
getting. **Persisting `page_token` presence into that reason string is a
one-line change** and it is the highest value-per-character fix I found.

---

## HOLE 6 — The 30-day trial silently invalidates the argument for F3, in the founder's favour

PLAN V2:236-237 makes F3 (pause or waitlist-route cold acquisition) a required
decision and notes "both independent reviews now recommend this." The underlying
argument, from `docs/reviews/FULL_STACK_REVIEW_2026-07-28.md:122-126`, is trial
timing: "A CA parent clicking an ad Aug 10 burns most of her trial on empty
digests, then hits keep-or-cancel as volume finally arrives."

That argument was computed against a 14-day trial — the number in the round-2
brief (brief:21, "$240/year, 14-day trial") and in every plan document.

**The trial is 30 days.** `billing.py:46` `TRIAL_DAYS = 30`, returned by the
accessor at `billing.py:83`. `CLAUDE.md` dates the change 2026-07-30 — one day
*after* PLAN V2 was written, one day *after* the brief.

Redo the arithmetic. Ad click Aug 10 + 30 days = decision ~**Sep 9**. CA volume
arrives ~Aug 10 and NYC Sep 3–10. The parent now experiences roughly a month of
real school mail before keep-or-cancel, instead of hitting the decision at the
moment volume starts. The single strongest quantitative argument for F3
evaporated, and `docs/THE_PLAN.md:220` records the founder deciding "ads continue
unchanged."

**Two things follow, and they cut in opposite directions.**

*For the founder:* rejecting F3 was defensible on facts PLAN V2 did not have. Both
reviews' F3 recommendation should be considered withdrawn on those grounds. I am
saying so explicitly because a plan document that keeps listing F3 as an
outstanding required decision will keep generating pressure for a decision that
has already been correctly made.

*Against:* the exposure did not vanish, it moved and grew. `entitlement.py:72`
gates enforcement on `ENTITLEMENT_ENFORCEMENT_ENABLED`, and `CLAUDE.md` lists
both it and `CARD_FREE_TRIAL_ENABLED` as built-but-unflipped with the warning
that "enforcement must never be off while card-free is on." A 30-day card-free
trial without enforcement is 30 days of free service per ad click at $120/day of
spend. That is a business risk of a different shape than the one PLAN V2 modelled,
and no document I read models it. Live flag states are **UNPROVEN** (brief:105-106).

---

## HOLE 7 — The moratorium is being breached by the plan's own execution, and the plan has no mechanism to notice

PLAN V2 inherits the rule moratorium (brief:41-43, "no new guard without a
deletion") and W5 makes "no row-volume explosion" an acceptance criterion, but
the plan contains no counter and no paydown schedule.

`docs/THE_PLAN.md:150-158` is candid where PLAN V2 is silent: "Phase 1 added
roughly 17 new flags/guards and deleted none. Several are defensible... but the
plan's own counter would call this a breach."

The scale is visible in code. `web_server.py:32659` and the surrounding registry
tuple enumerate the quality flags exposed at `/admin/flags`. Round 1's diagnosis
(via `FULL_STACK_REVIEW_2026-07-28.md:46-47`) was "~64 `_enabled()` gates (vs the
plan's ~40 diagnosis)." `docs/THE_PLAN.md:43-49` scores exit criterion 4 — "Rule
count halved and frozen" — as having "went the WRONG WAY."

**The fresh part:** every remaining PLAN V2 workstream adds gates. W1(b) census =
new schema + gate. W3 = the grep gate. ADOPTED-9's watchdog =
`MISSED_DIGEST_ALERT_ENABLED`. Forward-in's contract = a fail-closed gate on top
of two existing flags (`forward_in.py:60`, `:68`). Executing PLAN V2 as written
moves exit criterion 4 further away, and because `FULL_STACK_REVIEW_2026-07-28.md:47-48`
records that "The A4 automated rule counter does not exist, so exit criterion 4
is unmeasurable," nobody will see it happen. A plan whose completion guarantees
the regression of one of its six exit criteria, with the detector for that
regression unbuilt, should say so out loud. PLAN V2 does not.

---

## Note on one hole the brief predicted that I could not substantiate

brief:126-127 suggests "the intake-census schema under SQLite write contention on
a single worker" and "the churn math of publishing an honest low number while ads
run."

On contention: PLAN V2's own CORRECTED-1 in the round-2 section (:214-217) already
rebuts it, and the rebuttal checks out — WAL is on (`database.py:653`,
`PRAGMA journal_mode=WAL`; the plan's `:520` has drifted), and the capture-log
writer already batches into a single transaction (`database.py:14159-14177`) with
30-day pruning (`database.py:14122`, `_prune_capture_log` at `:14130`). The plan
is right and the reviewer who raised it was wrong. I am not going to
manufacture a fresh hole out of a settled question.

On churn math: it is moot. `docs/THE_PLAN.md:31-36` retires the number and
PLAN V2:198-201 (amendment C) already forbids any scoreboard number on a customer
surface. There is no publication to compute churn against.
