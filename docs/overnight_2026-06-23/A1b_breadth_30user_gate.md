# Judge breadth gate — 30 users, 1800 items (2026-06-24)

The hard gate before any judge flip (4 accounts was too narrow for a fleet-wide semantic change). Read-only dry-run via `/admin/judge/dry-run-live?sample=30`; judge OFF in render; nothing flipped — held for founder review. **Per-account detail with customer specifics is in the gitignored `scratch/JUDGE_BREADTH_RESULT_2026-06-24.md`** (PII — not committed to the public repo); this is the sanitized summary.

## Aggregate
1800 items: **show 868 (48%) · drop 923 (51%) · compress 9** · blank 1292 · sensitive 96 · enriched 197. Drop% per account 25%→83%, tracking inbox junk density (highest = a marketing-flood inbox; lowest = a clean inbox). One account in the sample has **no roster kids** (relevant below).

## Answer-key cross-check (must-SHOW items)
- **Brearley tuition invoices → SHOW ✅**
- **Southampton orientation + opt-out → SHOW ✅**
- **Green School fulfillment (riding waiver, OCFS medical form) → SHOW ✅**
- **Walden operational (welcome call, nut-free food) → SHOW ✅**
- **Birthday parties: 74 found, 50 SHOW / 24 drop** — the drops are dominated by correct classes (venue "book your party" marketing, adults-only parties, personal errands); a few flags below.
- **HCD "Big 2-5-0": not present in this 30-user sample** (verified SHOW in the earlier named-account run; couldn't re-confirm here).

## Findings for founder review (NOTHING auto-fixed — held)

1. **One genuine small gap — no-roster-user kid party.** A clearly-kid party ("RSVP to a child's 5th Birthday Party") DROPPED on the one account with **no children on the roster** — the judge had no kid to attribute it to. Recommend: a clearly-kid party (an Nth birthday for a small N) should SHOW **BLANK** even when no roster kid can be tied. One golden case + a small relevance nudge. (For accounts WITH kids, kid parties show — confirmed in the named run.)

2. **Two founder rulings needed (literal "must show" vs the approved discriminator):**
   - **Green School / Walden public-event + future-enrollment items.** Real camp fulfillment shows; the judge correctly drops the same orgs' **public-event tickets** ("book tickets for the farm event", "Barnyard Visit", "Come Meet the Animals") and **next-year (2027) re-enrollment solicitations** via the transaction-direction discriminator you approved (fulfill = show; decide-to-join/buy = drop). Your instruction "all Green School/Walden content must SHOW" is in tension with this. Read as "the real CAMP content" it passes; read literally it doesn't. **Your call.**
   - **Optional kid enrichment** (e.g. a public "Kids Summer Writing Contest" entry) is dropped as a join/acquire solicitation. Show optional kid opportunities, or agree they're solicitations? **Your call.**

3. **96 sensitive items** flagged fleet-wide — the privacy dimension is active on real data.

## Gate verdict
No broad real-content-loss class on 30 users — the named must-show content shows; drops are marketing/adult-social/solicitation/personal. One small gap (no-roster kid party) + two scope rulings remain before flip. The judge stays OFF; the consumer is built (shadow-first). Recommended next: founder rules on the two scope questions + the no-roster-kid-party nudge, then shadow-wire on the fleet and re-run the ramp panel.
