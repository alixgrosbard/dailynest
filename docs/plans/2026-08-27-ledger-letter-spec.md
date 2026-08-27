# The letter is a ledger, not an essay

**Status: SPEC ONLY. No code, no flag, before the 2.0 cutover completes
(target Sept 2) and school-start stabilizes. Founder direction 2026-08-27.
Revision 2, same day: holes below closed after Cursor's review — the frozen-
wrong-rows catch, the calendar-sliding correction, the round-up admission
rule, whole-list floors, identity, non-email ops, first-letter exception,
and the naming clash are theirs. The additive-only repair guardrail and the
primary-source (shape, not sender-list) framing are Claude's pushback on
that review. The next build BEFORE any of this is still missing dates.**

Naming: this is the **letter ledger**. It is unrelated to the existing
`family_ledger` (which records whether a family uses a school/camp). Never
abbreviate either to "ledger" in code.

## The problem, measured — not asserted

All from real letters on 2026-08-27:

1. **Same inbox, different letters.** Emily Schiller previewed twice,
   8 minutes apart, no code change: 16 rows vs 15, only 12 titles shared.
   Each run carried a real registration to-do the other never produced.
2. **Delivered differs from its own preview.** zrousou's live 7am had a
   TeamSnap row her graded shadow lacked; Alix's live 7am had a false Theme
   Day subject her graded shadow lacked.
3. **The letter cites events it did not render.** Jenna's first day of
   school existed only inside "add funds before the first day."
4. **The preheader is the model's leftover summary**, written before hides
   and folds (Blair's medical deadline; 5 of 13 one night).
5. **Root:** the writer re-derives the whole letter from the raw window
   every morning, at default sampling temperature. Yesterday's letter is
   handed in as a hint and then rewritten anyway — the weak version of this
   idea already exists and is why soccer can vanish.

## The principle

**Yesterday's sent letter is the baseline. The model's job is (a) what
changed and (b) repairing what was incomplete — and nothing else.** A fact
on the ledger stays word-for-word until an op, with provenance, changes it.

## The two model lanes

**Lane 1 — NEW: ops from new mail only.** `add` / `update` / `remove` /
`complete`, each citing the email and a verbatim quote.

**Lane 2 — REPAIR: fix incomplete rows from their OWN original email.**
Cursor's catch: "only read new mail" freezes a row that is already missing
its date (the biggest live miss class, ~10/letter, incl. a medical
appointment with a time and no day). Repair re-reads the row's cited source
and fills gaps. **Guardrail (Claude): repair is additive-only — it may fill
an EMPTY field (missing date, missing kid), it may never overwrite a filled
one.** Without that line, "repair" becomes a daily re-derivation door and
the wobble we are killing walks back in wearing a repair badge. Changing a
filled field requires a Lane-1 op from new mail, or a human tap.

## Admission rules — what may create or date a row

A quote is necessary but NOT sufficient (Cursor: Theme Day was IN the
letter; a quote from Google CC's brief would have passed). Admission
requires a **primary source**: mail that is not a machine-derived summary
of the parent's own mailbox. The test is `roundup_source.is_roundup` — a
SHAPE detector (brief-subject + assistant-marker + backlinks), deliberately
not a sender list, because the founder's standing objection to needle lists
applies to sender lists equally. Round-up-shaped mail can neither add, date,
nor corroborate a row. `save@` forwards and SMS stay `user_submitted` and
are untouched.

## Correction and confidence (added after the founder's "what if we lock in
## a mistake?" — the two defenses the first draft lacked)

**Parent correction outranks the model's inference — but not fresh primary
mail.** Hide and Dismiss both mean "go away"; neither means "this is wrong,
here is the right answer." A parent edit is the ONE thing that may overwrite
a FILLED field on the model's say-so, and no later model op may undo it.
`/fix-item` exists as an affordance today but is not durable, because a
correction would be forgotten by morning anyway. Under the ledger it becomes
load-bearing.

**Precedence, exactly (Cursor 2026-08-27 — "your tap beats a guess, not a new
letter from school"):**

    parent correction  >  the model's inference
    NEW primary mail   >  parent correction

If the school emails a NEW date after she corrected one, the school wins:
the row takes the new date and the letter must SAY it changed and that her
earlier fix was superseded — a silent overwrite of a human's correction is
its own betrayal. A repeat of the SAME fact she already corrected is not new
mail and does not reopen it.

**Not every row freezes — rows carry confidence.** HIGH (cited to a primary
source, quote verified) freezes and is carried word-for-word. LOW (checker
said `uncertain`, weak or missing citation) is re-derived daily until
something confirms it. Freeze what we are sure of; keep re-examining what we
are not. Named risk, not papered over: a confident-but-wrong, unflagged row
from a real email that the parent never notices becomes wrong every morning
instead of once. The shadow go/no-go measures exactly that trade — rows
saved vs mistakes frozen.

## Non-email ops (code, not model)

- Parent taps ("did it", Hide, unhide) — provenance: user action.
- Calendar aging: a date passing retires/moves a row. **The renderer slides
  buckets; the model never rewrites a row because Thursday became today.**
- School-calendar publications (`school_calendars`) — provenance: calendar.
- Floor verdicts (below) — provenance: the named floor. A floor verdict is
  recorded as an op ONCE and not re-litigated daily, which is also how
  hides finally stick (the Nordstrom resurrection dies here).

## Checking: diff check is EXTRA, not instead

The model checker reviews the day's ops (small, each with evidence). The
deterministic whole-list floors — junk needles, adult-only, grade-band,
weekday-mismatch — keep walking the ENTIRE ledger every render. Cursor's
point stands as written: diff-only review would have left Mark's four
wrong-grade rows in place forever, because no op would ever touch them.

## Identity — the actual hard problem

How the system decides "soccer signup" and "Fall soccer registration" are
one row is the whole design; without it we re-invent duplicates and silent
folds. Requirements, learned from tonight's failures:

- **Stable row ids, minted once, carried across mornings.** Fresh ids every
  morning are why hides do not stick today.
- Matching keys on **source thread + kid + date-window + event fingerprint**
  — never title similarity alone. (Title-only matching pattern-matched
  Betty's three children's health forms into "one duplicate" this morning;
  identity must know the kid and, when known, the grade.)
- An ambiguous match is an `add`, flagged for the whole-list dedup floor —
  a visible duplicate is recoverable; a silent fold of a real row is not.

## Invariants (each becomes a pinned test)

- Same day, same inputs, re-run → **byte-identical letter**.
- Across days with no new mail: the **fact list** is identical; buckets,
  subject, and the one-thing line slide by code (Cursor's correction — the
  rendered email changes daily even when no fact does).
- A row's filled fields never change without a Lane-1 op citing primary
  mail or a human action.
- An op with an unverifiable quote is SKIPPED and yesterday's list ships
  unchanged — degrade to stale, never to rewritten.
- Nothing appears in subject/summary/preheader that is not a rendered row.
- A removed row is recoverable (Hidden footer). North star holds.

## First letter

Day one (new family, May-1 lookback) is today's engine, unchanged. The
ledger starts at letter two. The first morning is never "only the changes."

## Rollout shape (when built)

Shadow = take yesterday's ledger, apply the day's ops, compare against the
live letter. **One brief, never two full writes** — dual full letters is
how we measured 16-vs-15 in the first place. Founder-first, one default-OFF
flag, promoted on stability. SUNSET at birth: flag retires when the ledger
is the only writer path.

## Non-goals / open items

- No code before the cutover completes. No flag now.
- **Temperature pin is separate, cheap, and needs an owner and a date:**
  one `grok-4.6` call with `temperature=0` from any machine holding
  `XAI_API_KEY` settles it in five minutes. "Could not prove it this
  morning" must not quietly become "never proved it." If accepted, ship the
  one-line pin in the next bundle; if rejected, record that on the ROADMAP
  row so the variance number stays honest.
