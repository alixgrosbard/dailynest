# W3 — the letter ledger's shadow engine

Companion to `2026-08-27-ledger-letter-spec.md` (the WHAT) and
`2026-08-27-ledger-build-plan.md` (the WHEN/WHO). This is what W3
actually shipped. Naming: **letter ledger**, never abbreviated, and
unrelated to `family_ledger`.

W1 measured the problem: **27% of rows vanish overnight** across six
families with nothing tapped. W2 (`letter_ledger.py`) built row identity.
W3 is the engine that uses it: take yesterday's ledger, apply today's
changes, render, and compare against the letter that actually shipped.

## What it does, and what it is not allowed to do

`letter_ledger_engine.py`. Renders to disk. Emails nobody. Writes nothing
to any customer table — its whole state is one JSON file per family under
the persistent disk, the same posture as the 2.0 shadow artifacts.
Alix's account only, behind `LETTER_LEDGER_SHADOW_ENABLED` (default OFF).
Nothing in a send path imports it, which is why OFF is byte-identical by
construction — and there is a test that greps the send-path modules to
keep it that way.

## One model call a day

    day 1   no ledger yet -> ONE full brief (today's engine, unchanged),
            and its rows open the ledger. The spec's first-letter
            exception: the ledger starts at letter two.
    day 2+  ONE ops call. The model sees the standing list and only the
            mail the ledger has not read, and answers with ops.

Never two full writes in one day. Two full writes from one inbox eight
minutes apart is how 16-rows-vs-15 got measured in the first place.

And on a day with no new mail and nothing left to repair, **there is no
model call at all**. Code already knows the answer is "nothing changed",
which is also what makes the spec's invariant true by construction rather
than by hope: across days with no new mail the fact list is identical,
because on those days nothing was asked.

A row gets **one** repair attempt in its life, not one a morning. Its
evidence is fixed when the row is minted — the same bounded slice of the
same email — so an email that could not supply the date today cannot
supply it tomorrow, and asking again every morning is money spent to be
told the same thing.

## The two lanes

**Lane 1 NEW** — `add` / `update` / `remove` / `complete` from mail
nobody has read yet.

**Lane 2 REPAIR** — fill a gap in a row from the row's OWN original
email, a bounded excerpt of which the ledger stored when the row was
minted (so repair never re-fetches a mailbox). **Additive-only: it may
fill an EMPTY field, never overwrite a filled one.** Without that line
repair becomes a daily re-derivation door and the wobble we are killing
walks back in wearing a repair badge.

## Precedence, in code

    parent correction  >  the model's inference
    NEW primary mail   >  parent correction

`parent_correct()` is the one thing that overwrites a filled field, and
no later inference undoes it. Fresh school mail still wins — but never
silently: the row records that her fix was superseded, and the field
leaves `corrected_fields`, so the letter can say it changed.

**Honest scope note:** nothing in W3 reads a dismissal out of the
customer's tables, because W3 writes to none of them and cannot map a
shadow row onto a stored one. `parent_correct` exists and is tested
because the precedence it establishes is what W4 turns on.

## Admission — a quote is necessary, not sufficient

Every acting op cites a verbatim quote, and CODE checks it appears in
exactly the evidence the model was shown (the cited email for Lane 1;
the row's own stored excerpt for Lane 2). Floor: 5 normalized characters,
or 3 with a digit, so `Pre-K` / `Sep 11` verify and two characters of
noise does not. And the citation must be PRIMARY — `roundup_source.is_roundup`
mail can neither add, date, nor corroborate a row. Shape test, not a
sender list.

A verified quote proves the email says those words. It does **not** prove
the email is about the row an op names, and that gap is the one place a
real row can be killed on evidence unrelated to it — any five characters
lifted out of any new email would otherwise settle any open row,
permanently. So anything touching an existing row also has to clear
`email_is_about_row`: the row's OWN email, or mail carrying half the row's
identity-bearing words, rounded up, counted over the subject and body
only. Rounding down let a three-word title clear on one shared word, and
the word was "school"; counting the sender made every row about every
message from the school office.

**An op that cannot prove itself is SKIPPED and yesterday's row ships
unchanged.** Degrade to stale, never to rewritten. Every refusal is named
in the run's JSON report, because the refusals are the interesting half.

## The thing that must not break

A wrong match deletes a real row and nothing brings it back. So **this
engine never folds rows.** There is no merge op. Ops address rows by the
id the ledger already gave them, so an op can never wander onto a
look-alike — an unknown id is refused, not resolved onto whichever row
looks closest. An `add` that resembles an open row is still an add,
flagged for the whole-list dedup floor, because a visible duplicate is
recoverable and a silent fold is not.

Both named cases have their own pinned tests: Betty's three children each
holding a Breck health form under one title, and Alix's four Pre-K Whole
Group days sharing a title AND a kid. Both survive a full day cycle
intact — **and both are also run end to end through the real 2.0
renderer**, because "the engine does not fold" is not the whole promise:
the ledger's rows still pass through `digest_sender`'s own duplicate
folding on the way to a letter, so a row carried faithfully here could
still be deleted one layer down. Three forms render as three with the
right child on each; four Pre-K days render as four.

One thing that fold DOES catch, seen while testing: two genuinely
different rows on the same date with similar titles ("Pre-K Orientation
for Parents" and "Pre-K Transition, Whole Group 8:45 am") are folded by
the renderer. That is existing 2.0 behaviour and correct-ish on a real
letter where those carry different dates, but it is worth knowing that
under the ledger a folded row stays on the list and reappears the next
morning — flicker rather than loss. Watch for it in the shadow reports.

Suppression of a settled row reuses W2's `settled_blocks`, which is EXACT
(same title, same kid, same date) and never treats a shared source email
as evidence on its own — the matcher's looseness is safe for diffing and
lethal as a silencing rule.

## Reading the output

`/admin/letter-ledger` lists the runs and prints where the list stands.
Each run writes two files: the rendered HTML letter, and a JSON report
carrying the ops applied, every refusal with its reason, and the diff
against the letter that actually shipped.

Every difference gets a reason, because "explainable" is the exit
criterion. Three are worth acting on: a ledger row the live letter dropped
while it is still ahead (that is the 27%, and the whole reason this engine
exists); a ledger row whose date has passed (the live letter was right to
drop it — bookkeeping, not a finding); and a shipped row the ledger has
SETTLED, which is the same 27% seen from the other end — she dealt with it
and the live letter, having no memory, wrote it again.

Two things Cursor's Bugbot caught on PR #210, both real and both fixed:
the prompt showed 3000 characters of an email while verification searched
1400, so a model quoting a real sentence from the back half of a long
school mail had its op refused — one constant now feeds both; and the
admin run button skipped the day's claim, so a second click bought a
second Gmail fetch, a second model call and a race for the ledger file —
the claim moved inside `spawn_shadow_day`, which every path goes through,
with `&force=1` left for a deliberate re-run.

**One confound, named rather than hidden.** The shipped letter went
through the pre-send checker, which can hide a row. The ledger's letter
does not — that would be a second model call, and W3 spends one. So a row
on the ledger and absent from the shipped letter is either a row the live
engine forgot (the 27% this exists to measure) or a row it wrote and the
checker hid. The comparison cannot separate those, and the reason text
says so rather than reporting every one as amnesia. If the shadow numbers
end up hinging on it, the answer is to run the check on the ledger letter
too — a decision for W4, where a second call buys a real letter.

`scripts/letter_ledger_replay.py --all --from A --to B` runs that
child-change measurement across families. It lives in the repo rather than
in a session transcript because without a way to re-run it nobody can tell
whether a fix worked. Read-only, serial, and capped — one Resend fetch per
letter, and a per-family loop fanning out against an external API is what
took the site down on 26 August.

The shipped letter comes from **Resend HTML** (`resend_grader`), with the
send-time stored copy as the honest fallback. A letter we could not read
is reported as unread, never graded as an empty letter.

## What the first real run found

Run over Alix's two real delivered letters (Resend HTML, 2026-08-26 →
2026-08-27) with `scripts/letter_ledger_replay.py`.

A delivered letter is not the anonymous text it looks like: every
affordance link (+ Calendar, Hide, Did it) names the row's `kind` and
stored `id`. So for any row present in both mornings there is nothing to
infer — it is the same row, and we can read what changed. That is the
first non-circular day-over-day measurement we have had.

| by stored row id | |
|---|---|
| rows that name themselves | 16 → 20 (3 and 1 did not) |
| same row, both mornings | 12 |
| **gone overnight** | **4 of 16 (25%)** |
| new | 8 |
| **same row, different child** | **5** |
| same row, retitled | 2 |

25% gone lines up with W1's 27% fleet baseline, so her account is typical
on the amnesia axis. The finding W1's number could not see is the second
bold row.

### Five rows changed which child they belong to overnight

Same database id, nothing tapped in between:

- ECFS: Fall After School Programming — Lucie → Jack
- School closed, Yom Kippur — Lucie → Family
- Submit parent photo ID form for ECFS building access — Lucie → Jack
- ECFS: First day of school — Lucie → Jack
- ECFS: Link Family Program picnic — Lucie → Jack

Both children attend ECFS, so on a school-wide row neither pill is
provably the wrong answer — which is why this needed stating carefully.
The finding is not "the letter picked the wrong kid". It is that **the
same stored row wears a different child's name each morning**, and it was
invisible while a title-based measurement counted those as
disappearances. The two retitles are benign: a clock appended, a time
range reformatted.

### It is not her account — it is the fleet

Same measurement across three multi-kid households, 26 → 27 August, all by
stored row id:

| family | survived the night | changed child | gone |
|---|---|---|---|
| alixgrosbard | 12 | 5 | 4 |
| bettyojones | 22 | 2 | 9 |
| markanfang | 9 | 2 | 11 |
| **total** | **43** | **9 (20%)** | **24** |

**One surviving row in five changes which child it belongs to overnight,
with nothing tapped.** ("Nothing tapped" is not my assumption: it is the
stated condition of W1's baseline, measured over this same 26 → 27 August
window and these same families.) And the other two families make the finding worse,
not milder, because their flips are not school-wide rows where either
label is arguable:

- Betty: "Fusion Soccer: U12 Navy 1 vs. CC United" — **Mary, then John**
- Betty: "Minnetonka Tennis Club: Junior evaluation 5 pm" — Mary, then blank
- Mark: "GCDS-Juilliard Collaborative" — **Taylor, then Jay**
- Mark: "No school, Labor Day" — Family, then Jay

A soccer game and a music collaborative belong to one child. One of those
two mornings told the parent the wrong one. And a school closure that
belongs to the whole family got pinned onto a single kid.

Read the `gone` column carefully rather than as an amnesia rate: this
comparison does not exclude rows whose date simply passed, so 24 of 67 is
an upper bound, not the 27% figure. The child-change column has no such
caveat — a row that survived the night and changed child is unambiguous.

### It also calibrates W2's matcher against ground truth

The same night, measured the way the live ledger will have to do it —
by title, because a shadow row has no stored id to match on — says 5 gone
where the truth is 4. One row over-reported out of 16, and the
disagreement is fully explained: three rows carried no id at all, and the
Pre-K Whole Group cluster (four near-identical titles, one child) got
paired one-to-one by title in a different order than the ids did. The
matcher errs toward reporting a difference rather than asserting a match,
which is the safe direction, and this is the first evidence of how much
that costs: about one row in sixteen.

## How the three mornings happen

Once the flag is on, they run themselves. `daily_tick` rides the watchdog
sweep, which already fires every few minutes from two independent
processes, and takes one turn per family per day. Three gates: the flag,
the clock, and whether today is already done.

**The clock gate is not optional.** A run spends a model call and a Gmail
fetch on the single gunicorn worker — the exact shape of job that took the
site down during the 7am ET wave on 2026-08-26. It reuses
`digest_qa.quiet_window_state` (02:00–08:00 UTC) rather than keeping a
second clock.

The day is **claimed atomically before the run starts**
(`O_CREAT|O_EXCL`), because the sweep fires from two independent
processes — the `dailynest-watchdog` cron every 10 minutes and the
in-process scheduler every 5 — so checking the history and then spawning
is a read-then-write across processes that both sides can win. A missed
morning is a gap in a shadow report; a doubled morning is two model calls
and a clobbered ledger.

A consequence worth stating plainly: at 02:30 UTC her 11:00 letter does not
exist yet, so the comparison reads the most recent delivered letter,
usually yesterday morning's, and the report names which morning it read.
Comparing against yesterday's is honest; reporting "no letter" would not
be.

## Exit criterion, and where it stands

Three consecutive days without crashing, every diff explainable.

Proven offline end-to-end — a seed day, a quiet day and a change day —
against the real 2.0 renderer, with `letter_grader` reading the rendered
letter back. 85 tests, most of them refusals, and the full suite green:
**15,055 passed, none failed**. (In a bare container 26 fail for missing
optional dependencies — apscheduler, psycopg2, Pillow,
google-auth-httplib2 — and pass once those are installed.)

**Not yet done: the three real mornings.** They need the code merged, one
batched deploy in a quiet window, and `LETTER_LEDGER_SHADOW_ENABLED=1`.
Nothing else — the daily tick above then takes one turn a morning and
writes an HTML letter and a JSON report per day to
`/admin/letter-ledger`.

## Sunset

`LETTER_LEDGER_SHADOW_ENABLED` is the W3 test harness. It retires when
W4's live flag replaces it — or is deleted outright if the go/no-go (rows
saved vs mistakes frozen; 7-to-1 ships, close-to-even goes back to
design) sends the design back.


## What the 2026-09-02 founder shadow found (graded D), and what changed

One forced Alix-only run on the merged PR #294 code: 51 ledger rows
against 30 shipped; 14 published-school-calendar rows through June 2027;
an OTC medication form and a 20-minute reading task weeks past their
dates; an H&M delivery, Cocoon swag/profile tasks, a Moke rental and a
GOAT delivery estimate; several HIGH carried rows whose evidence was one
of our own letters; twin baseball pickup reminders; and no Homecoming.

Five classes, each now code in the engine and each pinned in
`tests/test_letter_ledger_shadow_d_fixes.py`:

| what the letter did | why | now |
|---|---|---|
| printed June 2027 | "due" meant "open" | 60-day due window (`DUE_HORIZON_DAYS`); the tail stays on the ledger as CARRIED rows and becomes due when the window reaches it; the diff never counts a carried row as a loss |
| kept an expired form | only events aged; "an overdue task remains open" had no end | a to-do ages after row hygiene's 3-day grace, imported by name |
| showed a delivery estimate | no deterministic floor for parent-life admin | `parent_life_findings`: deliveries, orders, rentals, swag; never on a row naming a registered kid, school-shaped, or carrying kid vocabulary |
| cited our own letter as evidence | the round-up detector waves our sender through, and a forward carries a different outer sender | `is_own_letter` by shape; `is_primary` refuses it; the shadow drops it from the window; `demote_own_letter_evidence` runs every morning |
| rendered a twin twice | the engine never folds and conservation forbids the renderer's fold | `same_source_twins`: same email, kid, date, kind, same-thing titles, not task-vs-subject; newer twin floored naming the survivor; Undo immunizes |

And the two-day memory: a run that missed a night lost that night's mail
(now `incremental_fetch_days`, every night since the last run plus one,
minimum 7, one rule for shadow and live), and a shadow seeded from a
two-day window never learned the season (an opening ledger now reads
back to May 1 like a real first letter). Legacy state is set aside, never
deleted, with `/admin/letter-ledger/run?…&rebuild=1&execute=1` (bypasses the day claim like `&force=1`; the May-1 opening seed is a chunked brief, so that first morning is several capped calls, not one).

Not addressed here: the school-calendar web fetcher's second review
before any account beyond Alix, and a hand-graded frozen-wrong column on
three clean nights — the 7-to-1 number is still unmeasured.


## The first rebuilt shadow (2026-09-02, graded C+), and what changed

Rebuilt from May 1 on the fixes above: 370 emails, 13 minutes, 37 open
rows (26 due, 11 carried), Homecoming present, June 2027 gone. Six
blocking items; five are now engine code, one needs the run's JSON:

| what the letter did | why | now |
|---|---|---|
| two August 5 forms at the top | aging ran before the seed existed | age again after seeding and admission |
| Yom Kippur / Indigenous Peoples' Day twice | email row and calendar row were two rows | `_published_twin`: the calendar attaches to the email row; a writer add of a calendar fact corroborates it |
| picnic, basketball class, Harvest Festival missing | the delivered letter had them from the STORE; the shadow seeded from mail alone and the cap dropped 49 emails | `seed_from_store` opens the ledger from the family's durable rows (LOW, no evidence, See email kept) |
| 13 minutes per family | May-1 gather (9 min of Gmail) + 8 capped chunks | a family with a store opens from store + a 7-day brief; May-1 only for a family with no store |
| recall number untrustworthy | delivered HTML repeats rows and appends clocks | `dedupe_shipped` + `display_title`; raw and folded counts reported |
| undated generic baseball row | unknown without the op log | open — read the run JSON |
