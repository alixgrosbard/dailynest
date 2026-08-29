# The overnight variant lab

**2026-08-29.** Founder: *"we can't test on paying customers. can you figure
out a way to try various things, run shadow tests overnight and wake up with
a recommendation?"*

## The problem it exists to solve

On 2026-08-28 a five-family shadow test found two real school days —
"First Day at Sacred Heart" and "first day of school (PS 198)" — present in
Thursday's delivered letter and absent from Friday's. That family had 59
acting check findings. Nobody could say which one did it, or whether the
day's merges had helped or hurt.

Five stages get a vote on removing a row (writer, checker, judge, editor,
floors) and no single surface says what each one costs. Two things made the
question unanswerable by hand:

1. **The writer is not deterministic.** Two runs of the same inbox produce
   different letters, so a before/after comparison measures the writer's
   wobble as much as the change.
2. **Nobody could try a policy without shipping it**, because every knob is
   a Render env var that applies to real customers.

## What it does

Once a night, inside the 02:00–08:00 UTC quiet window, for the accounts on
the existing consent list (founder + two who consented 2026-08-03):

1. One Gmail fetch.
2. **One** writer call.
3. **One** checker call.
4. That same written letter is then rendered four ways, each a rule about
   which of the checker's own findings may act:

| policy | what it means |
|---|---|
| `raw` | nobody re-reads the letter |
| `shipped` | exactly what customers get today |
| `junk_only` | may drop only bulk mail and duplicate rows |
| `keep_school` | as shipped, except it may never drop a school row |

Because every variant renders from the **same writer output**, a difference
between two of them is the policy and nothing else. That is the whole point.

5. It scores each: rows kept, rows dropped, **school rows lost** (named), and
   junk rows still standing.
6. It emails the founder one plain-English recommendation — the policy that
   lost no school row and still removed the most — and writes a JSON artifact
   to the persistent disk.

Two model calls per family per night, whatever the variant count.

## The school guard

`looks_school_critical` is deliberately generous: first/last day, open house,
conferences, forms, registration, bus, dismissal, picture day (and retake
day — Alix lost that one on the 28th), supply lists, class lists.

It carries one negative guard that matters more than the positives: anything
reading as commerce (`40% off`, `sale`, `shop`, `coupon`) is **not** a school
row, however many school words it contains. Without it, "Back to school sale"
would be protected, the school-lost count would be inflated with junk, and
the shipped policy would look worse than it is. **An instrument that lies in
our favour is worse than no instrument.**

## What it cannot do

- No send path imports it — pinned by a test that greps `main.py`,
  `digest_sender.py`, `oneshot_digest.py`, `scheduler.py`, `email_service.py`,
  `digest_recovery.py` and `letter_ledger_engine.py`. OFF is byte-identical
  by construction, not by flag discipline.
- Nothing persists to a customer table. Nothing is emailed to a customer.
- Consent is the hard boundary. `SHADOW_BENCH_ACCOUNTS` may only NARROW the
  frozenset; an address outside it is refused and named in the run, never
  silently admitted.
- It refuses to start outside the quiet window, because it spends a model
  call and a Gmail read on the one gunicorn worker — the shape of job that
  took the site down during the 7am wave on 2026-08-26.

## Flag

`SHADOW_BENCH_ENABLED`, default OFF, read at call time, registered in
`/admin/flags`. Read results at `/admin/shadow-bench`; run one on demand with
`&run=1&execute=1` (dry by default).

**SUNSET:** this is a decision instrument, not a rollout. Delete it the week
a checker policy is chosen and made unconditional — a standing lab would mean
the decision was never made.

## Shipped alongside

`qc_quality_review.ai_editor_review` — the "second AI pass" — had been dying
on **every** run with `Messages.create() got an unexpected keyword argument
'temperature'` since it shipped, so it had never once returned a decision.
The nightly QA reviewers already carry a shared retry for exactly this
(`digest_spotcheck._create_dropping_rejected_temperature`); the editor now
uses it too. Separately, 2.0 still forces `apply=False` on that editor, so
this fix makes the pass *work*, not *act* — that second gate is a deliberate
product decision and is untouched here.
