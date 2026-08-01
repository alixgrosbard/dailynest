# Round-2B independent validation — Deliverable 1 of 5: AMENDMENT AUDIT

Reviewer: independent LLM, repo access only, no production access, no ADMIN_KEY.
Branch reviewed: `overnight/judge-shipready` @ `ee34a0e`. Date: 2026-08-01.
Document under review: `docs/reviews/PLAN_V2_2026-07-29.md`.
Brief: `docs/reviews/EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:116-119`.

Every claim below carries a `file:line` receipt from a file I opened, or is
labelled UNPROVEN. Production flag state is invisible from the repo and is
labelled UNPROVEN everywhere it matters (brief `:105-107`).

---

## The finding that reframes this entire audit

**PLAN V2 is not a plan awaiting execution. It is a three-day-old document that
has already been overtaken, and a newer document has explicitly claimed
authority over it.**

Three receipts:

1. **155 commits landed between 2026-07-29 and today.**
   `git log --since="2026-07-29" --oneline | wc -l` → `155`. PLAN V2 is dated
   2026-07-29 (`PLAN_V2_2026-07-29.md:1`). Roughly fifty commits a day have
   landed on top of it.

2. **A successor document exists and asserts supremacy.**
   `docs/THE_PLAN.md:3-7`: *"**Single entry point.** Founder GO 2026-07-29;
   rewritten 2026-07-30 after Phase 1 shipped, because the first version was
   stale within a day... Detail lives in the linked docs; **if they disagree,
   THIS doc wins and gets fixed.**"* THE_PLAN.md never references PLAN V2.
   Neither document references the other. Two governing plans are live
   simultaneously and neither knows about the other.

3. **PLAN V2's stated binding premise was retired one day after PLAN V2 was
   written.** PLAN V2 opens with *"Binding context unchanged: honest
   founder-inbox number 30% window recall / 100% precision"*
   (`PLAN_V2_2026-07-29.md:12-13`). `docs/THE_PLAN.md:31-36` says:
   *"**The 30% number is RETIRED as uncalibrated.** It came from sim_september
   grading raw `_parse_batch` output — a mirror of production, not production...
   A new fleet recall number does not exist yet and nothing is quoted until it
   does."*

So the honest framing of this audit is not "does amendment X answer refutation
Y in principle." It is: **amendment X was written, then code shipped; does the
shipped code do what the amendment promised?** That is the only question that
can still be wrong in a way that costs the founder anything. I audit it that
way. Where the answer is "the amendment was never built," I say so; where it is
"built, but not the thing the amendment said," I say that, because that is the
MISTAKES_LEDGER headline pattern (`docs/handoffs/MISTAKES_LEDGER_2026-07-28.md:16-20`)
reproducing itself inside the document written to stop it.

---

## Part A — the 11 ADOPTED findings

### ADOPTED #1 — "Light the C1 columns" replaced by an ingress-to-send conservation contract

> PLAN V2 `:21-24`. Round-1 refutation: `processed_emails` holds only captured
> mail, so lighting its disposition columns cannot record drops.

**Verdict: the refutation is CORRECT and the amendment ANSWERS it — but the
amendment was then abandoned and replaced by Round-2 Amendment A, which is a
weaker instrument that was built with a hole in it.**

The refutation is factually right. The disposition columns do exist
(`database.py:1599-1601`) and `mark_email_processed` accepts
`disposition=None, disposition_reason=None` (`database.py:5991-6036`), so
"the columns exist, dark" is accurate. `SOURCE_LEDGER_ENABLED` defaults OFF
(`smart_scanner.py:197-206`).

What actually shipped is the Round-2 Amendment A substitute (audited in Part C
below), not the "INGRESS-TO-SEND CONSERVATION CONTRACT" of `:24`. There is no
conservation contract in the tree. **UNPROVEN that one is planned:**
`docs/THE_PLAN.md` (235 lines, read in full) contains no ingress-to-send
conservation item.

### ADOPTED #2 — T14 "LUP-cron pattern" does not isolate eval; T14 becomes a design task

> PLAN V2 `:25-31`.

**Verdict: ANSWERS the refutation, and the refutation is CORRECT. Not built.
Still the single largest unmitigated operational risk in the plan.**

The refutation holds. The sim still executes inside the web service process:
`web_server.py:6921-6957` defines `_run_september_sim_job`, a daemon-thread
body that calls `sim_september.run_september_sim_multi` (`:6938`) /
`run_september_sim` (`:6942`) directly. The route sits at `web_server.py:6960+`.
The comment at `web_server.py:6904-6907` states the design explicitly:
*"This endpoint adds the key gate, the cap, and the 202 + daemon-thread +
result-file + poll plumbing (single-worker rule)."*

The worker is genuinely single: `render.yaml:32`
`gunicorn web_server:app --bind 0.0.0.0:10000 --workers 1 --timeout 600
--graceful-timeout 600`. And the Render 1:1 disk constraint the amendment cites
is real — `render.yaml` gives the disk only to the web service; every cron block
I read (`render.yaml:78-91`, `:94-111`, `:113-128`, `:131-150`) is an HTTP
trigger with `buildCommand: pip install requests` and no disk.

So M5 (`MISTAKES_LEDGER_2026-07-28.md:98-109` — the scoreboard run that 502'd
prod after 7 families) is **still live as a class**. Three days after the
amendment, none of the three candidates at `PLAN_V2:150-154` exists in code.
Candidate (3) — "single supervised off-hours runs under a hard no-deploy
window (R5 by hand)" — is a memo, and `MISTAKES_LEDGER:88-95` (M4) is the
project's own proof that memos of this exact shape fail twice before a
mechanism gets written.

**Flag: the amendment is honest but load-bearing and unstaffed.** Round-2
Amendment D widened T14's scope to gate "ALL fleet-scale scoreboard runs"
(`PLAN_V2:202-204`) — which means the plan now blocks its own W1 headline
deliverable behind a design task nobody has started.

### ADOPTED #3 — Pre-ledger ingestion loss; census must key on Gmail list IDs before the first metadata request

> PLAN V2 `:32-37`.

**Verdict: the refutation is CORRECT, the amendment ANSWERS it, and something
real shipped — but the shipped instrument understates the very loss it was
built to measure, and the understatement is invisible in the durable record.**

This is the most important technical finding in this audit.

What shipped (`smart_scanner.py:2390-2531`, commit `668b061`):

```
2398  MAX_FETCH = 400
2419  fetch_limit = MAX_FETCH + 200
2420  while len(messages) < fetch_limit:
      ...
2428  list_total = len(messages)
2429  truncated = list_total > MAX_FETCH
```

Then the durable record:

```
2497  self.last_scan_stats = {
2498      'listed': list_total,
2500      'metadata_failed': len(metadata_failures),
2502      'list_truncated': truncated,
2522   ... 'list_truncated', None,
2523   f'listed={list_total} fetched={len(messages)}')
2525  self.db.log_captures_batch(rows)
```

The bug: **`list_total` is itself capped.** The pagination loop stops at
`fetch_limit = 600` (`:2419-2420`). On a September flood day where the true
in-window count is 1,400, the capture_log row will durably record
`listed=600 fetched=400` — a measured loss of 200 against a true loss of 1,000.
The instrument built to end proxy-measurement is itself a proxy, off by up to
5× in exactly the scenario (the CA/NYC flood) it was built for.

The code knows this. The **stdout print** carries the caveat:

```
2433  f"[Scanner] MAX_FETCH TRUNCATION user={(self.user_id or '')[:8]} "
2434  f"fetched={MAX_FETCH} of>={list_total}{more} "
```

Note `of>=` and the `{more}` suffix. The durable capture_log row at `:2522-2523`
drops both. So the honest caveat lives only in a stdout line — the exact
artifact PLAN V2 W2 (`:114-116`) says must stop being the record of truth —
while the persisted, queryable, alertable number is the one without the caveat.

**This is an R11 violation ("skipped is not passed") inside the instrument
built to fix honesty.** `docs/handoffs/HANDOFF_2026-07-28_EVENING.md:106-144`
carries R11; `FULL_STACK_REVIEW_2026-07-28.md:85-88` lists two existing R11
violations. This is a third, newly created.

`metadata_failed` is recorded properly (`:2451`, `:2489`, `:2500`, `:2517`) and
body-fetch loss is recorded at `:2732`. Those two thirds of the amendment are
genuinely answered.

### ADOPTED #4 — Coverage receipt renamed and staged behind the census

> PLAN V2 `:38-42`.

**Verdict: ANSWERS the refutation. Correctly staged. Not shipped, and that is
the right outcome.**

I found no "We looked at N messages" string in `digest_sender.py`. Round-2
Amendment C hardened this further to INTERNAL-only until counts reconcile
(`PLAN_V2:197-201`). Both are the correct call and both are honoured by the
absence of the code. This is the one amendment where "nothing shipped" is a
pass.

### ADOPTED #5 — Forward-in stays OFF until a shared fail-closed date contract covers every dated item type

> PLAN V2 `:43-48`.

**Verdict: the refutation is CORRECT and the amendment ANSWERS it. Still not
enabled. But the amendment's acceptance condition remains unmet and the founder
has an OPEN action against it, which is a live collision.**

The two flags are genuinely independent:
`forward_in.py:60-66` `forward_in_enabled()` reads `FORWARD_IN_ENABLED`;
`forward_in.py:68-78` `forward_in_grounding_enabled()` reads
`FORWARD_IN_GROUNDING_ENABLED`. Two separate env vars, two separate gates —
so "DNS is set up, turn it on" would ship the channel with grounding off.
The refutation is exactly right.

The coverage gap is also real and still present. The grounding guard iterates
only two keys:

```
487  for key in ('events', 'schedule_changes'):
558      for _key in ('events', 'schedule_changes'):
```

`forward_in.py:487` and `:558`. Meanwhile dated **action items** are persisted
on the same channel at `forward_in.py:680-690` with no equivalent date-grounding
pass. So a forwarded email producing a dated action item bypasses the guard
entirely. The amendment's phrase "covers every dated item type on that channel"
(`PLAN_V2:46-47`) is therefore not yet satisfiable — the code to satisfy it does
not exist.

Fail-open is confirmed throughout: `forward_in.py:188`, `:281`, `:325`, `:354`,
`:357`, `:549`.

**Live collision:** `docs/THE_PLAN.md:222` lists under FOUNDER DECISIONS →
**Open**: *"(2) forward-in setup steps"*. The founder is being queued to do
setup for a channel PLAN V2 `:43-48` says must stay off until an unbuilt
contract lands. Nothing in the repo reconciles these. If she completes the DNS
steps and someone flips `FORWARD_IN_ENABLED`, the exact refuted scenario ships.

### ADOPTED #6 — Manifest must be generated per-recipient from the exact payload handed to send_email

> PLAN V2 `:49-51`.

**Verdict: the refutation is CORRECT — and materially WORSE than round 1
described. The amendment answers it in words, was then demoted by Round-2
Amendment 4, and the underlying defect is now unowned.**

Confirmed with receipts. The base render is built once:

```
2851  base_html = self._generate_html(parsed_data, email_count)
```

Then a chain of correctness passes is applied **to `base_html` only**:

```
2876  base_subject, base_html = self._apply_editor_surface_verdicts(
2877      base_subject, base_html)
2921  base_subject = self._review_subject_headline(base_subject, base_html, ...)
2939  _fixed_html, _applied = _af.apply_autofixes(base_html)
2957  base_html, base_subject = self._assembly_contract_check(
2958      base_html, base_subject, base_text, parsed_data)
3051  _rc_violations = _dl.lint_digest_html(base_html, _rc_ctx)
```

Then inside the per-recipient send loop, for any recipient with a name
override:

```
3101  html_to_send = self._generate_html(parsed_data, email_count)
3102  text_to_send = self._generate_text(parsed_data, email_count)
3103  subject_to_send = self._generate_subject(parsed_data)
```

`digest_sender.py:3099-3103`. That is a **raw re-render**. Nothing between
`:3103` and the `sendgrid_send` call at `:3266` re-applies the editor-surface
verdicts, the autofixer, the assembly contract check, or the render lint. I read
`:3088-3266` continuously to confirm; the only intervening work is the
unsubscribe target, the idempotency key (`:3313-3345`), and the byte-size print
(`:3252-3260`).

Round 1 said the per-recipient render "differs from the logged base render."
It is worse than that: **the per-recipient render differs from the base render
in that it has not passed the safety checks the base render passed.** A
co-parent or sitter with a name on file receives HTML that skipped the digest's
own quality gates.

And the logging confirms only the base is recorded:

```
3328  email_count, items_count, base_html,
```

Finally, the Resend join the amendment depends on exists for **one** recipient:

```
3283  if send_count == 0 and isinstance(resend_response, dict):
3284      primary_resend_id = resend_response.get('id') or None
3286      if primary_resend_id:
3288          primary_resend_id_to_log = primary_resend_id
3331  resend_message_id=locals().get('primary_resend_id_to_log'),
```

`digest_sender.py:3283-3288`, `:3331`. So "reconciled against the Resend
submitted payload via resend_message_id" (`PLAN_V2:103-104`) is **structurally
impossible for every recipient after the first** — no id is stored for them.
The amendment as written is UNIMPLEMENTABLE without a schema change nobody has
scoped.

Round-2 Amendment 4 (`PLAN_V2:227-230`) then demoted the manifest from blocking
and pushed the conservation check to "October-grade." Net effect: a real,
newly-visible send-path defect has been downgraded to an October nice-to-have
by the same document that discovered it.

**Flag: UNIMPLEMENTABLE AS WRITTEN.**

### ADOPTED #7 — CI grep gate is theater until F1 flips Render Auto-Deploy

> PLAN V2 `:52-56`.

**Verdict: the refutation was correct when written. The amendment is now VOID —
F1 does not exist as an action, because auto-deploy has already been turned off
entirely. The amendment ties the grep gate's enforcement to a founder click that
can never happen.**

`render.yaml:11` — `autoDeploy: false`.
`CLAUDE.md` (project instructions, "How deploys work"): *"DEPLOYS ARE MANUAL
(founder call 2026-07-29). Pushing to `main` ships nothing."*
`docs/THE_PLAN.md:219` confirms under FOUNDER DECISIONS → Done:
*"auto-deploy off, manual batches."*

So there is no auto-deploy to re-point at "After CI Checks Pass." PLAN V2 `:52`
still lists F1 as a live founder action and `:233-234` repeats it. **Both are
stale.** And the amendment's logic inverts: with manual deploys, a CI gate on
push is *less* relevant, while the real release action — Manual Deploy in the
Render dashboard — has **no gate at all**. The plan does not mention this.

Compounding: `.github/workflows/tests.yml:3-8` still documents the old world
(*"It deliberately does NOT gate deploys: Render auto-deploys on push to `main`
independently of GitHub Actions"*), and `docs/DEPLOY_PROTOCOL.md:8` still
asserts *"Every push to main restarts the ONE web worker"* — false as of
`render.yaml:11`. Three artifacts describing three different deploy models.

Separately, the CI quarantine is degrading: `tests.yml:10-14` documents
*"The ~65 known-red tests are quarantined as `@pytest.mark.xfail(strict=False)`"*;
`grep -rn "xfail" tests/ | wc -l` → **87**. A 34% growth in the quarantine, with
the documented ceiling unchanged.

**Flag: VOID AS WRITTEN.**

### ADOPTED #8 — W5 wraps the incumbent, no cutover language

> PLAN V2 `:57-60`.

**Verdict: ANSWERS the refutation. Conforms to
`docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md`. Unfalsifiable from the
repo, and therefore costless to have adopted.**

This is a policy statement about October work that does not exist. The
`event_entities` foundation it names (`PLAN_V2:158`) is genuinely dark:
`database.py:3458` — *"nothing reads event_entities yet"*; table created at
`database.py:3467`, indices `:3490-3499`; `database.py:6417` — *"these methods
just read/write event_entities + entity_links. Nothing..."*.

The amendment is correct and I have no objection to it. I note only that
adopting a round-1 finding about a hypothetical October artifact costs nothing
and proves nothing about the plan's execution discipline. It should not be
counted alongside the amendments that require work.

### ADOPTED #9 — "No digest" becomes a highest-severity class; watchdog at +30 minutes

> PLAN V2 `:61-65`.

**Verdict: ANSWERS the refutation. BUILT and wired. But it has a coverage hole
the amendment's own wording ("each household's expected local send time") does
not survive, and the hole hits precisely the households most likely to notice.**

Built, and genuinely wired — this is not a stub:
- `missed_digest_watchdog.py:61` `ALERT_KIND = 'digest_missed_alert'`
- `:62` `GRACE_MINUTES = 30` (matches the amendment)
- `:64` `_SENT_STATUSES = ('success', 'duplicate_blocked')`
- `:67-70` `alerts_enabled()` reads `MISSED_DIGEST_ALERT_ENABLED`, default OFF
- `:73-122` `expected_send_local`
- `:159+` `_check_household`
- wired at `web_server.py:435-444`, route `web_server.py:18748`
  (`/admin/watchdog/sweep`), cron entry `cron_watchdog.py:47-48`, `:57`
- rides the existing sweep as the amendment specifies: `render.yaml:235-239`,
  `schedule: "*/10 * * * *"`, `startCommand: python cron_watchdog.py`

**The hole.** `expected_send_local` computes one time:

```
 74  """Today's expected FIRST send"""
 80  Mirrors scheduler.py exactly
118  h, m = parsed[0]
```

`missed_digest_watchdog.py:74`, `:80`, `:118`. But the scheduler registers a
**second** job for twice-daily households:

```
497  if digest_frequency == 'twice_daily':
498      if len(parsed_times) >= 2:
499          hour2, minute2 = parsed_times[1]
...
502  self.scheduler.add_job(... id=job_id_2,
507      name=f"Digest (2nd) for household {hh_id}", ...)
```

`scheduler.py:497-511`. And `_check_household` short-circuits on any success
since local midnight:

```
182  sent = db.has_digest_job_since(primary_uid, since_utc, statuses=_SENT_STATUSES)
185  if sent: return {'_skip': 'sent_today'}
```

`missed_digest_watchdog.py:182-186`. **Therefore: for a twice-daily household, a
successful morning digest permanently masks a missed evening digest.** The
watchdog returns `sent_today` and never evaluates the second window.

Twice-daily households still exist — commit `be0f34d` is titled *"schedule:
retire twice-daily for new signups, **keep it for whoever has it**"*. So this is
not a dead branch.

The docstring at `:80` claiming it *"Mirrors scheduler.py exactly"* is false
against `scheduler.py:497-511`. This is the brief's own trap #2 — comments lie
(`EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:106-108`) — reproduced in code
written after the trap was documented.

**Prod state UNPROVEN.** Code default is OFF (`:67-70`); `docs/THE_PLAN.md:65`
asserts the flag is live (*"| No-digest watchdog, +30min alert on the existing
sweep | MISSED_DIGEST_ALERT_ENABLED | live |"*) and `:57-58` claims *"13 flags
ON, verified from /admin/flags, not assumed."* I cannot verify `/admin/flags`
from the repo. I record the doc's claim and label the live state UNPROVEN per
brief `:105-107`.

**Second-order concern the amendment does not address:** this is a new guard
with no offsetting deletion under the rule moratorium
(`docs/CONVERGENCE_PLAN.md`, moratorium in force per `CLAUDE.md`), and it
duplicates the scheduler's time-parsing logic in a second file — a desync
waiting to happen, of which the twice-daily gap is already the first instance.
`docs/THE_PLAN.md:150-159` concedes the broader breach: *"Phase 1 added roughly
17 new flags/guards and deleted none."*

### ADOPTED #10 — Persist real inbox-health timestamps; token `updated_at` is false reassurance

> PLAN V2 `:63-65` (numbered 10 at `:63-65`, text at `PLAN_V2:63-65`/`:63`).
> Precisely: `PLAN_V2:63-65` in the ADOPTED list — "persist
> last_scan_started_at/completed_at, returned-ID count, per-inbox terminal
> status."

**Verdict: the refutation is CORRECT. The amendment ANSWERS it. NOT BUILT. The
false-reassurance code is still the live code.**

```
grep -n "last_scan_started_at\|last_scan_completed_at" database.py main.py \
     inbox_health.py smart_scanner.py
```
→ **zero matches.** Neither column exists anywhere.

The code the amendment says to replace is unchanged:

```
385  # Cheapest existing "last worked" signal (no new schema): the token
386  # row's updated_at is stamped on every successful save/refresh.
387  tok = db.get_user_tokens(member_row['id']) or {}
388  last_ok = tok.get('updated_at')
...
394  'last_success_at': last_ok,
```

`main.py:385-394`. And this value is rendered to the **customer**:
`inbox_health.py:40` `_humanize_last_checked(last_success_at)`, `:80`
`build_disclosure_line(failure)`, `:98` `build_disclosure_html(failures)`,
gated by `:20` `inbox_health_disclosure_enabled()`.

So a parent whose inbox has been failing for a week can be shown a recent
"last checked" time because her OAuth token refreshed successfully. That is a
customer-visible false claim, against the product law that a confident wrong
statement is worse than a missing one. It is unaddressed three days on and
appears nowhere in `docs/THE_PLAN.md`.

### ADOPTED #11 — The round-1 72-hour opening sequence is adopted as the execution order

> PLAN V2 `:66-68`.

**Verdict: superseded by Round-2 Amendment E before it was executed; audited
there (Part C). As a standalone amendment it is a scheduling statement with no
verifiable artifact.**

---

## Part B — the 2 CORRECTED overclaims

### CORRECTED #1 — "Delivered HTML is retrievable from Resend"

> PLAN V2 `:71-79`. The plan corrects the round-1 UNPROVEN, then concedes the
> deeper point (submitted payload ≠ what Gmail rendered) and rewrites all its
> language to "submitted payload verification."

**Verdict: the correction is SOUND and CORROBORATED, and the language discipline
it adopts is the single most intellectually honest move in the document.**

Corroborating artifact in the repo:
`docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`, a census explicitly measured
on **delivered bytes** — which requires exactly the Resend retrieval the round-1
reviewer could not verify. `docs/THE_PLAN.md:40-42` and `:98-101` reference the
same instrument (*"Delivered-bytes pill census"*, *"counts kid-label correctness
in DELIVERED..."*, script `scripts/pill_census.py`).

The join column is real: `digest_sender.py:3331`
`resend_message_id=locals().get('primary_resend_id_to_log')`.

Remaining honest caveat, which the plan itself states: retrieval covers the
**primary** recipient only (`digest_sender.py:3283-3288`, see ADOPTED #6).

### CORRECTED #2 — "Parser model swap: availability/schema compatibility UNPROVEN"

> PLAN V2 `:80-82`. Accepts the finding, adds a 15-minute smoke test before any
> sim run.

**Verdict: ANSWERS it, proportionately. Then Round-2 Amendment 3 de-scheduled
the whole lab track from August (`PLAN_V2:225-227`), making this moot for the
window under review.** No objection. `config.yaml` `claude.model` is
`claude-sonnet-4-6` per `CLAUDE.md`; whether a newer model is available to this
API key is UNPROVEN from the repo.

---

## Part C — the 5 Round-2 (Grok) amendments, 2 corrections, 2 partials

### ROUND-2 A — intake census deferred; extend the existing `capture_log` instead

> PLAN V2 `:185-193`.

**Verdict: ANSWERS the scheduling objection and was genuinely BUILT — but the
amendment's own honesty claim is itself an overclaim, and its file citation is
wrong.**

Built: `smart_scanner.py:2497-2531` (per-scan stats + batched capture_log
write), `:2732` (body-fetch loss), `database.py:14158-14178`
`log_captures_batch(rows)` — a single-transaction `executemany` with a per-user
prune, so the WAL/contention worry is correctly dismissed.

Two defects in the amendment text itself:

1. **Wrong citation.** The amendment says *"the EXISTING capture_log
   (database.py:3004 ...)"* (`PLAN_V2:188-189`). The table is created at
   `database.py:3230`. A 226-line drift in a three-day-old document, in the
   citation the amendment's whole substitute rests on.

2. **The honesty claim is false as built.** `PLAN_V2:192-193`: *"IDs beyond the
   pagination stop remain invisible until Postgres; **the listed-total makes the
   loss MEASURED, not fixed.**"* The listed-total does **not** make the loss
   measured — it makes a *lower bound* on the loss measured, and the durable
   record does not say so (`smart_scanner.py:2519-2523` writes
   `listed={list_total} fetched={len(messages)}` with no `>=`, while the stdout
   print at `:2433-2434` uses `of>=` and appends `{more}`). See ADOPTED #3.
   The amendment written to end proxy-measurement contains a proxy-measurement
   overclaim.

### ROUND-2 B — MAX_FETCH is a product risk; the delta is measured and alerted per scan from day one

> PLAN V2 `:194-196`.

**Verdict: MEASURED, yes. ALERTED, no. "From day one" is not met.**

Measured: `smart_scanner.py:2497-2503` sets `last_scan_stats` with `listed`,
`fetched`, `metadata_failed`, `body_failed`, `list_truncated`; consumed for
logging at `:403-411`; persisted at `:2519-2525`.

Alerted: I traced every consumer of `last_scan_stats`
(`grep -n "last_scan_stats" smart_scanner.py` → `:342`, `:403`, `:2497`,
`:2744`) and found **no alert path** — no email, no `NOTIFY_EMAIL` send, no
`digest_quality_events` write, no threshold comparison. The value is printed and
stored. `smart_scanner.py:2744` reads it back for a further log line.

"Measured and alerted per scan from day one" (`PLAN_V2:195`) is therefore half
true. The half that is missing is the half that wakes someone up during the CA
flood.

The second clause — *"RAISING the cap is blocked on the eval/worker isolation
story"* — is correct and self-consistent, and it means `MAX_FETCH = 400`
(`smart_scanner.py:2398`) is frozen until T14 lands, which nothing has started
(ADOPTED #2). **The plan has therefore locked the flood-day fetch cap behind a
design task with no owner, nine days before the flood.**

### ROUND-2 C — customer-facing honesty hard-capped; deleting a lie needs no measurement

> PLAN V2 `:197-201`.

**Verdict: the principle is RIGHT. Execution is PARTIAL, and the part that
shipped is the part that was easy. Two founder-banned classes are still live in
customer-facing surfaces.**

**Shipped (verified):** the completeness closers are genuinely gone.
`digest_sender.py:325-333` documents the removal in place —
*"RETIRED 2026-07-29 (founder-directed audit): 'We've got you covered.',
'Nothing falling through.', and 'All accounted for.' were completeness claims
rotating into REAL customer digests"*. The v1 fallback lists were scrubbed too:
`digest_sender.py:1411-1421` (CLOSERS_MORNING) and `:1432-1438`
(CLOSERS_EVENING). Both scrubs are real, not comments over live strings — I read
the surviving tuples at `:1423-1429` and `:1439-1448`.

**Dead code note:** `DAILY_DIGEST_CLOSERS` (`digest_sender.py:324`) has **no
live call site**. The only `_v2_pick_closer` invocation is
`digest_sender.py:17354`, passing `SATURDAY_RECAP_CLOSERS`. The daily libraries
are reachable only through the `content_tone` re-mapping inside `_v2_pick_closer`
(`:17276-17279`), which requires being called with `DAILY_DIGEST_CLOSERS` in the
first place — and nothing does. So the scrub of the daily list, while correct,
changed no delivered bytes.

**NOT shipped #1 — the CI grep gate.** `tests/test_banned_copy_guard.py:49-52`
still contains only:
```
_BANNED_PHRASES = [
    'sorted by kid', 'sorted by child',
    'organized by kid', 'organized by child',
]
```
No completeness-claim class, no "gets smarter" class. `FULL_STACK_REVIEW_2026-07-28.md:131-133`
identified exactly this gap; three days later it is unchanged.

**NOT shipped #2 — the founder-banned drip copy, and it DOUBLED.**
`HANDOFF_2026-07-28_EVENING.md:155` records the founder decision: *"No 'we learn
from it' / 'gets smarter' language, anywhere customer-facing."* PLAN V2 W3
`:128-129` lists this under **"Ships now"**.

It did not ship. It replicated:

```
595  "EDIT - When we tag the wrong kid or wrong date. DailyNest gets "
596  "smarter every time you tap it.\n\n"
602  "DISMISS - Not relevant? Tap it. DailyNest learns what to keep "
603  "out of your digest next time.\n\n"
```
`drip_emails.py:595-596`, `:602-603` — inside `_drip_8` (`:585`).

```
724  "EDIT - When we tag the wrong kid or wrong date. DailyNest gets "
725  "smarter every time you tap it.\n\n"
731  "DISMISS - Not relevant? Tap it. DailyNest learns what to keep "
732  "out of your digest next time.\n\n"
```
`drip_emails.py:724-725`, `:731-732` — inside `_drip_10` (`:711`).

Two banned phrases, now in two drips instead of one. PLAN V2 cites
`drip_emails.py:622,:628` — both stale.

**And here is the finding that makes the amendment structurally unsound:**
`grep -n "gets smarter" drip_emails.py` returns **nothing**. The phrase is split
across a Python string-literal concatenation boundary — `"...DailyNest gets "`
on one line, `"smarter every time..."` on the next. **A CI grep gate of the kind
PLAN V2 W3 specifies would pass this file while the banned phrase ships to
customers.** The gate the plan is counting on is defeated by the source
formatting of the exact copy it exists to police. This is the MISTAKES_LEDGER
proxy pattern in its purest form: a green check over a live violation.

**NOT shipped #3 — public completeness promises.** PLAN V2 `:135-137`:
*"Public completeness promises (landing.html:1185,:1217, for_parents.html,
faq.html) corrected immediately."* Both line citations are stale — `landing.html:1180-1190`
is a text-message mockup, `:1213-1222` is a timeline widget. The live claims are
elsewhere and still there:

```
695  <h1>Never miss another <em>school deadline.</em></h1>
```
`templates/landing.html:695`, plus `:3` (page title), `:9` (og:title), `:15`
(twitter:title), all carrying *"Never miss another school deadline"* /
*"Never forget picture day again"* / *"already handled"*.

"Never miss another school deadline" is a stronger completeness promise than any
of the digest closers that were removed, it is the H1 that paid Meta traffic
lands on (ads live since 2026-07-27), and it survived a scrub that PLAN V2 filed
under "immediately."

### ROUND-2 D — T14 scope corrected to gate ALL fleet-scale scoreboard runs

> PLAN V2 `:202-204`.

**Verdict: logically CORRECT, and it makes the plan self-blocking.** With
`web_server.py:6921-6957` unchanged and `render.yaml:32` still `--workers 1`,
this amendment means no fleet-scale number may be produced. PLAN V2 W1 exists to
produce a fleet-scale number. The plan gates its headline deliverable behind a
design task it also declares unstarted (`PLAN_V2:148-154`). Nobody reconciled
this.

### ROUND-2 E — the 72-hour opening cut to five items

> PLAN V2 `:205-211`.

Item-by-item against the tree:

| # | Item | Verdict | Receipt |
|---|---|---|---|
| 1 | F3 ads pause/waitlist decision at hour 0 | **DECIDED THE OTHER WAY** | `docs/THE_PLAN.md:219` — FOUNDER DECISIONS → Done: *"ads continue unchanged"* |
| 2 | Newest-first initial scan | **SHIPPED** | commit `723ee62`; `smart_scanner.py:353` (`prefer_newest` doc), `:2439-2443` (the `[-MAX_FETCH:]` vs `[:MAX_FETCH]` branch), `docs/THE_PLAN.md:62` |
| 3 | Six Family prompt deletions, accepted on founder+friendly FINAL RENDERS | **PARTIAL — reworded, not deleted; and the acceptance artifact shows no movement** | below |
| 4 | No-digest watchdog on the existing sweep | **SHIPPED with the twice-daily hole** | ADOPTED #9 |
| 5 | Public completeness copy corrections | **NOT SHIPPED** | `templates/landing.html:695`, `:3`, `:9`, `:15` |

**On item 3, in detail.** PLAN V2 says *deleted* (`:117-119`, `:207-208`).
`docs/THE_PLAN.md:67` records it as done: *"| Six 'or Family' parser-prompt
contradictions deleted | none | live |"*.

Four of the six are still there, reworded:

```
7354  "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
7371  "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
7384  "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
7393  "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
```
`claude_parser.py:7354`, `:7371`, `:7384`, `:7393`.

Two were genuinely fixed — e.g. `claude_parser.py:7245`: *"if the kid is not
determinable, omit 'child'."* That is the founder's decision on file
(`MISTAKES_LEDGER_2026-07-28.md:157-167`, M9: *"the agreed behaviour was never
'infer the right kid' — it was 'leave the label blank'"*). Good.

But the four survivors keep "Family" as an inline option **in the JSON schema
template the model copies from**, qualified by a parenthetical. A parenthetical
in a schema line is a weaker instruction than absence.

**And the acceptance artifact the amendment demanded shows it did not move the
class.** `docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`, measured on
delivered bytes across 10 users:

```
"shares": {"nopill": "13.0% -> 3.6%",
           "named":  "75.2% -> 84.3%",
           "family": "11.8% -> 12.0% (flat, as intended)"}
```

`FULL_STACK_REVIEW_2026-07-28.md:51-54` billed #266 as *"the highest-ROI single
change (hours, sim-visible, largest measured attribution class)."* The
delivered-bytes measurement says the Family class is **flat**. Either the change
did nothing to its target class, or the census cannot see its effect. The plan
does not say which, and `docs/THE_PLAN.md:67` records it as simply done.

**A further, unraised problem with that same artifact.** The census counts pill
**coverage**, not pill **correctness** — its own caveat says so:
*"Coverage proven; per-name correctness rides the nightly QA spot-check."* The
headline result moves 9.4 points of rows out of **blank** (a safe abstention,
and the founder's explicit decision for the uncertain case) into **named** (a
positive, falsifiable claim about which child an item belongs to). Under the
product law that a confidently wrong item is worse than a missing one, that
migration is a **risk increase** unless per-name accuracy is measured — and by
the artifact's own admission it is not. This is M6/M7
(`MISTAKES_LEDGER_2026-07-28.md:113-143`: metrics that cannot see their own
dominant failure mode) recurring, in the very measurement built to validate the
fix for M9.

### ROUND-2 CORRECTED 1 — "Census will lock or be silently truncated" overstated; WAL is on

**Verdict: the conclusion is right; the receipt is wrong.** WAL is on, but at
`database.py:653` (`conn.execute("PRAGMA journal_mode=WAL")`), not
`database.py:520` as `PLAN_V2:215` claims. `log_captures_batch`
(`database.py:14158-14178`) is a single-transaction `executemany`, so the
milliseconds claim is sound. A 133-line citation drift in a three-day-old
correction that exists specifically to be more rigorous than the reviewer.

### ROUND-2 CORRECTED 2 — Resend retrieval demonstrated live

**Verdict: SOUND**, corroborated by `docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`
(delivered-bytes measurement) and `docs/THE_PLAN.md:98-101`. See CORRECTED #1.

### ROUND-2 PARTIAL 3 — W4 lab track de-scheduled from August

**Verdict: correct call, and it holds.** Nothing in `docs/THE_PLAN.md` Phase 2
schedules a model-swap sim. `docs/THE_PLAN.md:198` keeps the thread/sender-day
grouping prototype on file, consistent with the amendment.

### ROUND-2 PARTIAL 4 — per-recipient manifest demoted

**Verdict: WRONG CALL, on evidence the plan did not have.** See ADOPTED #6: the
per-recipient path does not merely differ from the logged render, it **bypasses
the assembly contract check, the autofixer, the editor-surface verdicts and the
render lint** (`digest_sender.py:2876`, `:2939`, `:2957`, `:3051` applied to
`base_html` only; `:3099-3103` re-renders raw). Demoting the investigation that
would have surfaced this to "October-grade acceptance criterion" is the plan's
worst single decision.

---

## Scorecard

| Amendment | Answers the refutation? | Built? | Flag |
|---|---|---|---|
| A1 conservation contract | Yes (in words) | No — replaced by R2-A | Superseded |
| A2 T14 design task | Yes | No | Blocks W1 and W4; unowned |
| A3 pre-ledger census | Yes | Partly | Instrument understates its own metric |
| A4 coverage receipt staged | Yes | Correctly not shipped | — |
| A5 forward-in fail-closed | Yes | No | Collides with THE_PLAN.md:222 |
| A6 per-recipient manifest | Yes | No | **UNIMPLEMENTABLE AS WRITTEN** |
| A7 CI grep gate / F1 | Was yes | No | **VOID** — F1 no longer exists |
| A8 W5 wraps incumbent | Yes | N/A (October) | Costless adoption |
| A9 no-digest watchdog | Yes | Yes | Blind to 2nd send; docstring false |
| A10 inbox-health truth | Yes | **No** | False claim still customer-visible |
| A11 72h order | Superseded by R2-E | — | — |
| C1 Resend submitted-payload | Sound | Demonstrated | Primary recipient only |
| C2 model-swap smoke test | Sound | Moot (de-scheduled) | — |
| R2-A capture_log substitute | Yes | Yes | Wrong citation; overclaims honesty |
| R2-B MAX_FETCH alerting | Yes | Measured, **not alerted** | Cap frozen behind unowned T14 |
| R2-C honesty hard-cap | Yes | Partly | Grep gate defeated by line breaks |
| R2-D T14 scope widened | Yes | N/A | Makes the plan self-blocking |
| R2-E 72h cut to five | Yes | 2 of 5 | Item 1 decided the other way |
| R2-1 WAL | Right conclusion | — | Wrong line (653, not 520) |
| R2-2 Resend | Sound | — | — |
| R2-3 lab de-scheduled | Yes | Holds | — |
| R2-4 manifest demoted | **No** | — | Demotes a real send-path defect |

**Rewording vs answering:** 17 of the 20 amendments genuinely engage the
refutation rather than restating it. That is a real strength and I want it on the
record. The failure is not intellectual — it is that the document's *citations
rot within 72 hours* (`database.py:3004`→`3230`; `database.py:520`→`653`;
`drip_emails.py:622,628`→`595,602,724,731`; `landing.html:1185,1217`→`695`;
`web_server.py:5632`→`6505`) and that the amendments most expensive to build are
the ones still unbuilt while the cheap ones are recorded as complete.
