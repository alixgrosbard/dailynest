# W0 — Near-term events are losing their dates

**Owner: Cursor.** Ships on today's engine, independently of the ledger.
**Not** a ledger prerequisite and **not** to be bundled with one.

---

## The bug, in one line

The nearest events are the ones most likely to arrive with no date, while
the same series seven weeks out is dated correctly.

## Real evidence — Mark Anfang, delivered 2026-08-27

From the letter he actually received:

| row | date shown |
|---|---|
| `Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)` | **none** |
| `East River Medical Imaging Appointment` | **none** (has a clock time) |
| `Scarsdale Raider Football: Week 2 Game vs. John Jay East Fishkill (Away)` | Saturday, September 19 |
| `Scarsdale Raider Football: Game 6 at Yonkers Brave (Away)` | Saturday, October 17 |

Same team, same source mail, same season. Game 1 is undated; Games 2 and
6 are dated. Whatever produces the October date is not producing the
September one.

Measured across the six-family corpus: roughly **10 undated rows per
letter**, concentrated in the near term.

## Why this one is worth Cursor's time now

A parent can act on "Saturday September 19." She cannot act on a football
game with no day. Undated near-term rows are the difference between a
briefing and a list — and they are the rows most likely to be *this week*.

It is also the fix with the shortest path to a parent noticing, because
~10 rows per letter is not a rare edge case.

---

## Scope

**In:** near-term events (roughly today → +14 days) arriving with no date
when the source mail contains one.

**Out, explicitly:**

- **Do not invent a date.** A row with no date anywhere in its source mail
  must stay undated. An undated row is a mild annoyance; a *wrong* date
  sends a mother to a field on the wrong Saturday. Yesterday's fabricated
  Sep 4 Ramapo date is the standing example of the cost.
- **Do not bundle the repair lane.** "Keep a fixed date fixed across
  mornings" belongs to the ledger (W3). Fusing them was my error on
  2026-08-27; Cursor was right that it would hold football games undated
  for extra weeks for no benefit. Ship the fix; the guarantee comes later.
- **No new scanner tier.** The convergence-plan moratorium still holds.

## Where to start looking

Not prescribing the fix — you know this code better. But the shape of the
evidence says the extraction has the date and the row loses it, rather
than the date never being found:

1. Does the source mail for Game 1 actually carry a date? Pull it and
   read it before assuming a model failure. If the schedule arrived as a
   table or an attachment, this is an extraction question. If it arrived
   as prose the model read, it is a rendering or normalisation question.
2. Compare the Game 1 row's stored fields against Game 6's. Same
   producer, one has a date, one does not — the diff between those two
   rows is the fastest route to the cause.
3. Check whether a relative reference ("this Saturday", "opening
   weekend") is being dropped where an absolute one survives. That would
   explain near-term-only, which is the striking part of the pattern.

## Definition of done

- A flag, default OFF, read at call time, registered in `/admin/flags`,
  OFF byte-identical, with a stated sunset. House rule.
- Tests pinning the four rows in the table above: Games 1 and 2 and the
  imaging appointment gain their real dates; nothing gains a date its
  source mail does not contain.
- One test that a row with genuinely no date anywhere stays undated.
- Measured on the next shadow batch: undated near-term rows down from the
  ~10/letter baseline. State the new number.

## What this does not fix

Rows vanishing overnight (27% per night). That is the ledger, in
progress on Alix's account. This is a different wound.

---

*Plan by Claude, 2026-08-28. Build by Cursor. Sequence and reasoning:
`docs/plans/2026-08-27-ledger-build-plan.md`, Part 1 "The overlap".*
