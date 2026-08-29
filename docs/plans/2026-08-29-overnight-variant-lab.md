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
| `shipped` | the checker acting as it does today |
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

Rewritten after Cursor's adversarial review of PR #226, which probed the
first version and found it wrong in **both directions at once**.

**Too wide.** One generic admin word with nothing school-shaped nearby
counted as a lost school row — "Soccer conference championship", "Camp
orientation Saturday", "GYFL registration due", "Carpool for travel
baseball". If `shipped` hides those (and it should) `school_lost` ticks up
and shipped looks worse than it is.

**Too thin.** The rows the 2026-08-28 review actually cared about did not
match at all: delayed opening, snack duty, room parent signup, spirit week,
PTO meeting, kindergarten picnic, after-school pickup, and "Welcome picnic
at PS 198" — a school by NAME with the word "school" nowhere in it.

So it is now two tiers. A **strong** pattern is school-specific on its own.
A **generic** admin word (conference, orientation, registration, tuition,
carpool, half day, picnic) counts only with a school anchor beside it —
including `P.S. 198`-shaped names.

The commerce veto is **narrowed and subordinate**. The first version vetoed
on bare `sale`, `buy`, `order now` and `unsubscribe`, which quietly dropped
"Friday bake sale at dismissal", "School picture day: order now", "First day
of school — buy lunch on MySchoolBucks", and any row carrying an unsubscribe
footer in its description. Those are the ones that lie in our favour: shipped
drops a real school row, `school_lost` stays 0, shipped looks clean. It now
matches only unambiguous flyer language, and it can never override a strong
pattern — picture day is picture day whether or not the email says "order
now".

Every one of Cursor's 24 probes is pinned as a test, verbatim, so the next
rewrite has to clear the same bar.

## What "lost" and "junk" mean

**A school row that keeps its place and loses its date counts as lost.**
`keep_school` originally withheld only `hide` and `fold`, so `undate` still
stripped the day: a first day "survived", `school_lost` stayed 0, and the
recommendation could crown `keep_school` on a night when the date — the
thing she plans around — was gone. That is how a dated school morning
becomes Ongoing.

**"Junk still standing" means every row any acting finding would have
removed**, not only the three shape classes. `JUNK_CLASSES` is what
`junk_only` is allowed to ACT on; it was never the whole of what the checker
calls junk (`adult`, `civic`, `parent_admin`, `stale` are the flights, the
adult volunteer asks and the leftover camp dump). Scored against the narrow
set, `junk_only` could win a night that still showed a parent garbage. Rows
are counted by index, never by title — a paraphrase misses and twins are
indistinguishable.

**The report says what the number is not.** The named rows are the ones that
matched wording, not the ones a parent would miss. The recommendation is a
starting point for reading the letters, not a letter grade.

## What it cannot do

- No send path imports it — pinned by a test that greps `main.py`,
  `digest_sender.py`, `oneshot_digest.py`, `scheduler.py`, `email_service.py`,
  `digest_recovery.py` and `letter_ledger_engine.py`. OFF is byte-identical
  by construction, not by flag discipline.
- Nothing persists to a customer table. Nothing is emailed to a customer.
- The scope is a NAMED list, never "every customer". Founder, 2026-08-29:
  *"dont just test on my account, you need to run shadow tests on others."*
  One inbox cannot answer a fleet question — the 2026-08-28 test found the
  school-day loss on **Frances**, not on the founder, so a founder-only lab
  would have reported a clean night. `SHADOW_BENCH_ACCOUNTS` may only NARROW
  the frozenset; an address outside it is refused and named in the run, never
  silently admitted.
- What makes reading nine inboxes safe is not the size of the list and not
  that a run happens to be read-only: it is that a run cannot reach a parent.
  `persist=False`, no customer table written, and the single report email
  goes to the founder — pinned by test, including one that asserts the only
  address the lab ever writes to is hers.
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

## NOT shipped alongside — and why

`qc_quality_review.ai_editor_review` (the "second AI pass") has been dying on
**every** run since it shipped with `Messages.create() got an unexpected
keyword argument 'temperature'`, so it has never once returned a decision.
The one-line fix is written and parked on `claude/editor-temperature-fix-parked`.

**It is deliberately not in this PR.** Prod logs show the editor running
during the 23:00 UTC wave — real customer sends — which means
`DIGEST_EDITOR_MODE` is set to something other than `off`. Whether the fix
would change a customer's letter depends on WHICH non-off value it is
(`shadow` applies nothing; `founder-live` and `fleet` apply), and that cannot
be read from code: `/admin/flags` is the only honest source.

So the fix would revive a dormant row-hiding stage on live letters with no
measurement behind it — precisely the move the 2026-08-29 freeze exists to
stop. It waits until the lab has a number and someone decides whether that
stage should exist at all.
