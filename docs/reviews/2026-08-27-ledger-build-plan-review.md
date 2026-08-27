# Cursor review: letter-ledger build plan

**Status:** review only. No engine code in this PR.

Reviewed 2026-08-27, 1:26pm ET, against
`origin/claude/dailynest-accuracy-plan-review-8sb99z` tip `67615f0b`:

- `docs/plans/2026-08-27-ledger-build-plan.md` (WHEN / order)
- `docs/plans/2026-08-27-ledger-letter-spec.md` (WHAT, rev 2)

Rev 2 already folded an earlier Cursor review. This note is the review
of the **build plan** plus the two new spec pieces (parent correction,
confidence tiers).

---

## Verdict for Alix

The idea is right. Stop rewriting the whole letter every morning. That
is why Jenna's first day of school was on the 8/26 letter and gone on
8/27.

**Do not glue "put the dates back" onto the notebook.** Dates can start
on today's letters, this week. The notebook still needs a name-tag for
every row first, and that is the slow careful part. If we wait for the
notebook to fix dates, football games stay undated for extra weeks.

Your account is still the right first live test. The 7-kept vs 1-wrong
trade is the right question. One tweak: a real new school email should
still be allowed to change a date you tapped. Your tap beats a guess,
not a new letter from the school.

The 2pm ET ship the plan is counting on is **not on the site yet**.
Health is still `8c4418f8` (homepage social links). Main has the junk
and round-up work; it has not bounced.

---

## W0 — contest (this is the one they asked)

The plan says missing-dates + repair lane are **one deliverable**,
because a notebook without repair would freeze blank dates.

That catch is still true. The sequencing is wrong.

Repair is a notebook verb. It needs yesterday's list, a stable row id,
and a real pointer to the original email. That is W2, the long pole.
Missing dates is a bug on **today's** engine. We already have
`_source_email_for` in `oneshot_digest.py`. A fill-empty-date pass can
ship behind a flag on the current writer without any notebook.

The plan's own table disagrees with itself:

- W0 "date fix ships behind a flag on the normal cadence"
- later "no ledger code in the live path before the Sept 2 cutover"

If W0 includes the repair lane, it is ledger code and cannot ship.
If W0 is just the date fill, it does not need the repair lane.

The spec header still says the next build **before** the notebook is
missing dates. The Roadmap row says the same. The build plan quietly
undoes both.

**Split:**

| Piece | When | What it is not |
|---|---|---|
| Date-fill on the current engine | Cursor, now, flagged | Not a repair lane. Fills empty date/time from that row's own email. |
| Repair lane | W3, with the engine | Same additive-only rule. Blocked on W2 identity. |

This still honors the original catch: W4 does not go live without the
repair lane. It just does not hold today's undated football games
hostage to the matcher.

---

## Confirm

- **Naming.** Letter ledger vs `family_ledger`. Never abbreviate either
  to "ledger" in code. Keep that line.
- **Additive-only repair.** Claude's pushback on the first review is
  right. Without it, "repair" is a daily rewrite wearing a badge.
- **Whole-list floors every render.** Diff-only check would have left
  Mark's four wrong-grade rows forever. Keep walking the whole list.
- **Identity is the hard problem.** Zero cross-kid merges is a blocking
  defect, not a tuning knob. Betty's three health forms are the test.
- **First letter stays today's engine.** Ledger starts at letter two.
- **Shadow before live. One brief, never two full writes.** Dual full
  letters is how we measured Emily 16-vs-15.
- **Alix-first W4, default-off flag.** Her offer is the compression.
- **7-saved-to-1-frozen as go/no-go.** Honest. Close-to-even goes back
  to design. Residual risk (confident, wrong, unnoticed) is named,
  not papered over.
- **W1–W3 offline during back-to-school.** Real compression. Do that.
- **Round-up shape test, not a sender list.** Right pushback.

---

## Other holes (plan + the two new spec pieces)

### 1. Parent correction is "never re-litigated" — too strong

`/fix-item` already writes SQLite (`update_item_attribution_and_date`).
The overnight fail is the writer (`re-judge, do not copy blindly`), not
a missing button.

A parent tap should beat a **model guess**. It should not beat a later
primary-source email with a verified quote ("game moved to Thursday").
Otherwise her tap on Monday freezes a schedule the school changed on
Tuesday.

Rank: parent tap > later cited school email > model. A later school
email that disagrees with her tap should update and mark "differs from
your edit," not silently freeze.

### 2. Confidence HIGH has nothing to bootstrap from

HIGH = "cited to a primary source, quote verified." Today:

- `CHECK_QUOTE_VERIFY` is **off** on the site
- `CHECK_UNCERTAIN_CLASS` is **off**
- `CHECK_RUBRIC_ENABLED` is **off**
- Writer stores `source_email_num`, which is an index hint, not a
  durable Gmail id (the May-1 chunk bug we just fixed for the checker)

At W4 start, almost every row would be LOW → daily re-derive → the
notebook does nothing. Need a bootstrap before freeze, for example:
resolvable `source_email_id` + not `is_roundup` + checker did not flag
the row = HIGH. Mint citations on the first snapshot. Do not wait for
the quote-verify flag.

### 3. Repair must not fill kid

Lane 2 currently "may fill an EMPTY field (missing date, missing kid)."
Filling kid is how Charlie became Louie. The door-blank rule exists so
we do not guess. Repair may fill date, time, location. **Never child.
Never title.** Title-fill is a rewrite.

### 4. W1 will overcount if it matches on titles

The plan's own Hoops 101 example ("Hoops 101: Week 9 Ends" vs "Hoops
101 Summer Camp: Week 9 Ends") is a reword, not a loss. Title-only
churn on Jenna (n=1, ≈30%) is a signal, not a fleet number.

Publish three columns, from **Resend HTML** (not the text dump, not
`digest_history`): exact-title survived / fingerprint survived / gone.
Say which list "19 families" is. Live allowlist is 9. Cutover page
said 35 on 2.0. 19 is unexplained.

W1 without a matcher is still worth doing. Just do not pretend it is
the W2 matcher.

### 5. W3 must score ledger-vs-yesterday, not ledger-vs-today's wobble

Until W4, the live path still rewrites. Diffs against the shipped
letter will mix live wobble into "ledger errors." Exit criterion:
the notebook kept yesterday's facts. The live letter is diagnostic
only.

### 6. W2 "≥95%" is not a number yet

Precision? Recall? Pairing F1? A 95% recall matcher that silently
folds 5% of distinct events is the defect you named. Write: zero
silent folds on the gold set; a visible duplicate is the fallback.
Gold set needs a human pass on those 19 letters, kid-tagged.

Identity keys must be **Gmail thread / message id + kid + date
window + fingerprint**. Not `source_email_num`.

### 7. Floor-once vs unhide

A floor recorded once is how Nordstrom stops resurrecting. Unhide
must also be recorded and beat that floor, or she taps Add and it
vanishes again the next morning. Spell that out with parent
authority.

### 8. Sept 5 assumes the cutover is fine. It is halted.

Live: `ONESHOT_CUTOVER_WAVES_ENABLED` is explicitly off. The
overnight move halted on "5 of 5 broken." 27 families still on 1.0.

Alix is already on 2.0, so **W4 can still happen**. W5 (friendlies,
then fleet) cannot until waves are unhalted. Say that. Do not
promise late-September fleet on a halted line.

Do not snapshot a ledger until round-up dates are refused, or
scrub round-up-sourced dates on the first snapshot. Otherwise Theme
Day freezes.

### 9. Part 1 "where we are" is the pile, not the site

Checked 1:26pm ET, `curl https://dailynest.io/health` → `8c4418f8`.
`ROUNDUP_NOT_A_SOURCE` effective **false**. `JUNK_FLOOR_BEATS_STORE`
is not even registered on that SHA (it exists on `main` as
`037903c7`, not bounced). The needles floor that **is** live is
`ONESHOT_JUNK_NEEDLES_FLOOR`, and stored rows still beat it until
the store-beats flag ships.

Heather's Nordstrom to-do does not die tomorrow unless that bounce
happens.

---

## Temperature test — owned, unrun

Plan asked Cursor to own this today.

This cloud box has no `XAI_API_KEY`. The 2pm bounce has not happened.
Could not prove it. That is not "never proved it" — it is parked on
the Roadmap row "Turn down the letter’s randomness."

What we do know without the key:

- Writer **never attempts** `temperature=0` for any `grok-` model.
  `_model_rejects_temperature` in `oneshot_digest.py` matches every
  `grok-` name, and `llm_client._Messages.create` pops it again
  before the call. Two strip sites.
- xAI docs say temperature 0–2 is a valid field. They also say it
  **may not work well with reasoning models**. `grok-4.6` is one.
  Accepting the field ≠ honoring it.

The test, from any box that holds the live key, after the bounce:

1. One `messages.create` via the Anthropic-compat client we actually
   use (`base_url` from `llm_client.anthropic_base_url()`, model
   `grok-4.6`, `temperature=0`, tiny prompt).
2. If it 400s: keep both strips. Write the error on the Roadmap row.
   Stop shrugging.
3. If it 200s: **two identical calls**. If the text differs,
   pinning does not kill Emily's 16-vs-15. The notebook is still
   the answer. A 200 is not a ship.

Do not ship the one-line pin from docs. Ship it from two matching
replies.

---

## What Alix needs to say yes/no to

1. **Split W0?** Dates now, on today's engine. Repair stays with
   the notebook. (Cursor: yes, split.)
2. **W4 on her account still a yes** once she sees the W1 number?
3. **Go/no-go is 7 kept to 1 wrong?** (Cursor: yes, with the school-
   email-can-still-move-a-tapped-date tweak.)

Claude still owns W1 (fleet forgetting, Resend HTML, not titles
only). Cursor owns the date-fill build once she signs the split,
and the temperature test once a box with the live key exists.
