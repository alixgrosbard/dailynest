# The letter ledger — build plan

Companion to `2026-08-27-ledger-letter-spec.md` (the WHAT). This is the
WHEN, the WHO, and the exact order. Written 2026-08-27 after the founder
asked to move fast and offered her own account as the test bed.

Naming: **letter ledger**. Unrelated to the existing `family_ledger`
(school/camp usage). Never abbreviate either to "ledger" in code.

---

## Part 1 — Where we are, as of the 2pm ET ship

### What today's bundle changes (customer-visible)

| Change | Effect |
|---|---|
| `ROUNDUP_NOT_A_SOURCE` (state unconfirmed) | **CORRECTED 2026-08-27 18:50 UTC.** Overstated in the first draft. Cursor tested it (PR #184, draft, not merged) and found flipping it would NOT have stopped Theme Day: the undate logic only strips a date when the round-up email does not name the thing, and CC's brief explicitly named "Ramapo Camp Theme Day." Confirmed by diff: `roundup_source.py` has zero lines changed in today's ship, so this was true before today's deploy and remains true. It DOES cover the Sep 4 fabrication (round-up cited an unnamed thing). Theme Day itself is NOT fixed. Real fix still open: PR #183 "Hide the saved row when the letter hides it" (the store/hide split-brain), tested, not merged, not deployed. |
| `JUNK_FLOOR_BEATS_STORE=1` | Junk that reached the saved list stops being immortal. Heather's Nordstrom "Nordy Club" to-do, pilled on a 5-year-old, dies tomorrow. |
| `RETAIL_MARKETING_NEEDLES` | Nordstrom loyalty text now matches a needle at all (verified: nothing matched it before, so the flag alone would not have removed it). |
| New `SECRET_KEY` | Old exposed see-email login links stop working. |

### What today's bundle does NOT change

Detection only, no customer effect: `check_grade_band_mismatch` (finds
rows naming a grade band the pilled kid is not in — 4 true positives on
Mark Anfang's letter), `check_letter_was_built` (a failed build can no
longer grade as "clean"), the committed-token guard, the thread-local A/B
fix, `shadow_flag_ab.py`, `flag_rollout.py`, `wrong_hide_audit.py`.

### What is still broken after today

1. **No memory.** Every letter is re-derived from scratch each morning.
   **W1 RESULTS (2026-08-27, six families, delivered Aug 26 → Aug 27
   letters, nothing tapped in between):**

   | family | rows d1 | rows d2 | word-for-word | reworded | GONE |
   |---|---|---|---|---|---|
   | jenna | 22 | 16 | 11 | 3 | 7 (32%) |
   | markanfang | 20 | 19 | 6 | 8 | 6 (30%) |
   | ericacohn | 24 | 18 | 10 | 6 | 8 (33%) |
   | heathersoffer | 20 | 19 | 14 | 1 | 5 (25%) |
   | bettyojones | 31 | 24 | 14 | 8 | 7 (23%) |
   | allison | 15 | 15 | 12 | 0 | 3 (20%) |
   | **FLEET** | **132** | **111** | **67 (51%)** | **26 (20%)** | **36 (27%)** |

   **Fleet baseline: 27% of rows genuinely disappear per night, tight
   across all six families (20-33%), nothing tapped.** Two named losses
   worth flagging on their own: Betty's "Breck School: First Day of
   School" vanished (second family to lose a first-day-of-school row
   overnight, after Jenna's Munsey Park); and Betty's "Submit overdue
   health enrollment to Breck School" — the row we spent the morning
   confirming was CORRECT (three kids, three forms, not a duplicate) —
   disappeared on its own the very next night regardless.
2. **Dates falling off near-term events** (~10/letter; Mark's football
   Games 1–2 undated while Games 6–7 seven weeks out are dated; a
   medical imaging appointment with a time and no day).
3. **Writer runs at the provider's default sampling temperature** —
   `_model_rejects_temperature` matches every `grok-` model so
   `temperature` is stripped twice. Unproven whether xAI accepts
   `temperature=0`. Five-minute test, needs an owner.

### The overlap — and why it decides the order

Missing dates (2) and no memory (1) are **the same wound seen twice**.
A row loses its date on the day it is written; today, tomorrow's rewrite
might restore it or might drop the row entirely. Under the ledger, a
missing date persists until repaired. So:

- Ledger WITHOUT repair makes missing dates permanent. Cursor's catch.
- **CORRECTED 2026-08-27 (Cursor was right, Claude was wrong).** The first
  draft said dates and repair were "one deliverable." That conflated the
  FIX with the GUARANTEE IT STICKS. The date fix works on today's engine,
  ships this week, and helps ~10 rows per letter immediately. Only *keeping*
  it fixed needs the ledger's repair lane. Bundling them held football games
  undated for extra weeks for no benefit.
- **Therefore: dates ship NOW on today's engine (W0), independently. The
  repair lane is built later, inside the ledger (W3), and its job is to stop
  a fixed date from silently un-fixing itself.** Sequential, not fused.

Today's two flags overlap the ledger too, in the good direction: a
round-up can never enter the ledger, and a floor verdict becomes a
recorded op instead of a daily re-litigation.

---

## Part 2 — The correction that survives "what if we freeze a mistake?"

Founder, 2026-08-27: *"What if we lock in a row where there's a mistake?"*
Today, randomness is accidentally a safety net — a wrong row might be
rewritten differently tomorrow. Freezing removes that. Four defenses,
ranked honestly:

**A. Repair fills blanks only.** May fill an EMPTY field; may never
overwrite a filled one. Fixes "no date," not "wrong date." Necessary,
not sufficient. (Guardrail exists so "repair" cannot become a daily
re-derivation door.)

**B. Whole-list floors run every render, not just on the diff.** Junk
needles, adult-only, grade-band, weekday-mismatch, dedup. A mistake any
rule can name is caught on day 2, 3, 10. Misses what no rule anticipates.

**C. Parent correction is the highest authority. NEW — this is the piece
the spec was missing.** Today Hide and Dismiss both mean "go away";
neither means "this is wrong, here is the right answer." Nobody built
correction because a correction would be forgotten by morning anyway. In
a ledger it is load-bearing: a parent edit is the ONE thing that
overwrites a filled field, it outranks the model permanently, and it is
never re-litigated. `/fix-item` already exists as an affordance — this
makes it authoritative and durable.

**D. Confidence tiering. NEW.** Not every row freezes. A row cited to a
primary source (the school's own email, quote verified) is HIGH and
freezes. A row the checker flagged `uncertain`, or whose citation is
weak, is LOW and is re-derived daily until something confirms it.
**Freeze what we are sure of; keep re-examining what we are not.** This
is the direct answer to the founder's question and it changes the shape
of the build (see W2).

**Named risk, not papered over:** a confident, wrong, unflagged row
sourced from a real email, that the parent does not notice, becomes wrong
every morning instead of once. The go/no-go number in W4 is exactly this
trade — rows saved vs mistakes frozen.

---

## Part 3 — Timeline

Founder wants speed and offered her own account. The compression that
buys is real: **W1–W3 touch no live send at all** (offline analysis on
letters already in Resend), so they can run DURING back-to-school
without risking a single morning. Only W4 renders, and only for one
consenting account.

Dates assume start Thu 2026-08-28. "Wave" = the 2.0 cutover finishing
Sept 2; nothing customer-visible lands before it.

| | Window | Work | Touches live mail? | Exit criterion |
|---|---|---|---|---|
| **W0** | Aug 28 (today+1) | Missing-dates fix + repair lane, as ONE piece. Also: run the temperature test (5 min, needs `XAI_API_KEY`). | Date fix ships behind a flag on the normal cadence | Undated near-term rows measurably down on the next shadow batch |
| **W1** | Aug 28–29 | **Measure the amnesia across all 19 families**, not just Jenna. Day-over-day churn on delivered Resend HTML. Publish the fleet baseline. | No | A number: % rows surviving word-for-word, % reworded, % lost, per family |
| **W2** | Aug 29–Sep 2 | **Identity + confidence.** Stable row ids (mint once, carry across mornings — this is also why hides do not stick today). Matcher must pair "Hoops 101: Week 9 Ends" with "Hoops 101 Summer Camp: Week 9 Ends" WITHOUT pairing Betty's three children's health forms. Tier every row HIGH/LOW. | No — offline against letters we already have | Matcher scores ≥95% on the 19-letter corpus with ZERO cross-kid merges. Cross-kid merge is a blocking defect, not a tuning knob. |
| **W3** | Sep 2–5 | **Ledger engine, shadow only.** Take yesterday's ledger, apply the day's ops, render. Compare to the letter that actually shipped. One brief per day, never two full writes. | No — renders to disk, emails nobody | Runs 3 consecutive days without crashing; diffs are explainable |
| **W4** | Sep 5–12 | **Alix's account, live, behind a default-OFF flag.** Her letter comes from the ledger. Everyone else unchanged. | Yes — one account, hers, by her offer | **Go/no-go: rows saved vs mistakes frozen.** 7-saved-to-1-frozen ships. Close-to-even goes back to design. |
| **W5** | Sep 12–19 | Friendlies (Jordan, Becky, Lauren), then fleet on the same grade-then-promote cadence as the 2.0 cutover. | Yes, widening | Two clean weeks, no "where did X go" reports |

**Fastest honest date for Alix's own account on the ledger: ~Sept 5.**
Fleet: late September. The compression comes from W1–W3 being offline,
not from skipping proof.

### What could move it earlier

- W1 can start today; it is pure analysis and I can run it now.
- W2's matcher is the long pole and the one place I would NOT rush —
  a cross-kid merge sends one parent's form to another kid.

### What must not move

- No ledger code in the live path before the Sept 2 cutover completes.
- W4 does not start until W2's matcher passes with zero cross-kid merges.

---

## Part 4 — Immediate next actions

1. **Claude, today:** run W1 across all 19 families; publish the fleet
   amnesia baseline. Zero risk, pure measurement.
2. **Cursor, today:** review spec rev 2 + this plan. Confirm or contest
   W0 (dates + repair as one deliverable), and own the temperature test.
3. **Alix:** confirm W4 on your account is still a yes once you see the
   W1 number, and confirm the go/no-go trade in Part 2 is the right one
   to decide on.
4. **Board hygiene:** Cursor Tasks card for W0; Roadmap rows for W1–W5.
