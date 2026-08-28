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
construction rather than by test.

## One model call a day

    day 1   no ledger yet -> ONE full brief (today's engine, unchanged),
            and its rows open the ledger. The spec's first-letter
            exception: the ledger starts at letter two.
    day 2+  ONE ops call. The model sees the standing list and only the
            mail the ledger has not read, and answers with ops.

Never two full writes in one day. Two full writes from one inbox eight
minutes apart is how 16-rows-vs-15 got measured in the first place.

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
intact.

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

The shipped letter comes from **Resend HTML** (`resend_grader`), with the
send-time stored copy as the honest fallback. A letter we could not read
is reported as unread, never graded as an empty letter.

## What the first real run found

Run over Alix's two real delivered letters (Resend HTML, 2026-08-26 →
2026-08-27) with `scripts/letter_ledger_replay.py`:

| | rows |
|---|---|
| carried word-for-word | 8 |
| still there, but changed | 6 |
| **gone overnight** | **5 of 19 (26%)** |
| new in the second letter | 8 |

26% matches W1's 27% fleet baseline, so her account is typical. The
interesting half is the middle row, which W1's number did not have and
could not see: **four school-wide ECFS rows came back the next morning
wearing a different child's name — "First day of school" among them, Lucie
on the 26th and Jack on the 27th.** Checked against the raw pills, one per
row on each side, so this is a real flip and not pill ordering.

Both children attend ECFS, so neither pill is provably the wrong answer —
which is exactly why this needed saying carefully. The finding is not "the
letter picked the wrong kid"; it is that **the same row wears a different
child's name each morning**, with no tap in between, on rows that are
school-wide and arguably belong to neither child alone. That is instability
either way, and it was invisible while the 27% number counted these as
disappearances. The matcher refuses to pair a row across two children (the
Betty guard) and is right to; what was wrong was the report calling the
refusal a loss.

The other two are a title that grew a clock
("Mattheo's 8th Birthday Party" → "…Party 12 pm") and one Pre-K row whose
time range was rewritten.

Also visible in her real Aug 27 letter: "Future Stars Basketball Camp
9 am" rendered twice. Not this build's to fix; noted because the ledger
would have carried one row, not two.

## Exit criterion, and where it stands

Three consecutive days without crashing, every diff explainable. Proven
offline end-to-end (seed day, a quiet day, a change day) with the real
2.0 renderer and `letter_grader` reading the result back. The three real
mornings on Alix's account run once the flag is flipped.

## Sunset

`LETTER_LEDGER_SHADOW_ENABLED` is the W3 test harness. It retires when
W4's live flag replaces it — or is deleted outright if the go/no-go (rows
saved vs mistakes frozen; 7-to-1 ships, close-to-even goes back to
design) sends the design back.
