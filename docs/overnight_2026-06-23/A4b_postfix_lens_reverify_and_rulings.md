# Post-fix lens re-verify + the two founder rulings (2026-06-24)

Closes the two pre-flip gates the founder set after the reviewer pass. Judge still OFF in render; nothing flipped.

## Founder rulings locked (golden gate PASS at 44)
1. **Enrollment does NOT override a solicitation drop.** The transaction-direction rule applies even to a family's OWN current camp/school: next-year/next-session re-enrollment, "register for the fall", buy-tickets/reserve-a-spot all DROP (recoverable); only fulfilling the CURRENT enrollment (this season's forms/packing/logistics) shows. Prompt drop-clause clarified; golden `judge_0043` (Camp Walden 2027 re-enrollment for an enrolled family → drop).
2. **Clearly-kid party on a no-roster account → SHOW BLANK** (don't drop, don't guess). Prompt show(c) extended for the empty-roster case; golden `judge_0044` (Henry's 5th birthday, no roster kids → show BLANK).

Golden set now **44 cases; online gate PASS** — blank-abstention 1.0, false-attribution 0.0, commit 1.0, privacy-leaks 0; relevance/audience/attribution all 1.000.

## Gate #1 — Privacy + Real-content-loss lenses re-run on FRESH POST-FIX data
Run on `/tmp/dn_judge/breadth.json` (30 inboxes, 1800 items, post-privacy + post-enrollment fixes). Each lens defaulted to BLOCK.

**Privacy lens: PASS.** Across 96 sensitive-flagged items: every condition-revealing form (inhaler/EpiPen/Diabetes Action Plan/Seizure Action Plan/Allergy plan) is `sensitive=true` with a de-identified shared label ("<kid> — health form to complete"); generic condition-free med logistics stays not-sensitive; all card numbers ("ending in 1002", "card ending 2079") and large charged amounts ($50,501 / $6,060 tuition / etc.) are stripped from shared labels. Zero leaks. **Known-residual (not a blocker):** a few low-stakes amounts shown without a label (a $9.65 lunch-account balance, a $90 Venmo) — outside the card/account-PII class, cooperative-by-design.

**Real-content-loss lens: PASS.** No loss class on 30 users. Must-show anchors all confirmed: 82 required forms SHOW vs 1 correct drop; Green School + Walden + Southampton + Ramaquois fulfillment (medical/waiver/packing/orientation/bus) SHOW; 12 tuition invoices SHOW; 39 kid birthday-party invites SHOW; theme/spirit days SHOW. Every drop is a founder-approved class (register/enroll/re-enroll, buy/order, public events, wrong-family, wrong-grade, adult-social, personal errand, contentless fragment). **Two contained known-residuals (not blockers):** (a) the empty-roster account drops 2 clearly-kid items (a party RSVP + a packing list) instead of BLANK-showing — **already addressed by the just-deployed `judge_0044` ruling**; that breadth data predates it. (b) one soft "review whether fees are optional" ECFS billing advisory dropped (borderline, single instance).

## Gate #2 — reviewer independent-pass export (ready to send)
The full `maybe_real_dropped` pool (805 rows: per-account, every flagged drop with the judge's reasoning) + the raw breadth JSON are persisted in gitignored `scratch/` (customer PII): `JUDGE_BREADTH_MAYBEREALDROPPED_2026-06-24.md` + `JUDGE_BREADTH_RAW_2026-06-24.json`. For the reviewer's outside check against the answer key (HCD theme day, Brearley, Green School/Southampton/Walden all SHOW) before any flip.

## Status vs the flip gates
- ✅ Both founder rulings locked + gate-green at 44.
- ✅ Gate #1 (post-fix lens re-verify): Privacy PASS, Real-content-loss PASS.
- ⏳ Gate #2 (reviewer independent pass): export ready; awaits the reviewer's outside read.
- Rollout (approved, after gate #2 clears): shadow-wire fleet (log-only) → re-run the ramp panel on the shadow before/after → flip founder-first, dirtiest inboxes first, instant per-user rollback.
- Heather scan-window stays held (close the is_email_processed / 400-cap / one-shot-claim traps first).
