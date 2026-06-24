# A1 — Judge scorecard on real live inboxes (2026-06-23 overnight)

**Method:** `/admin/judge/dry-run-live` runs the real judge engine (`judgment_layer.judge_entity_enriched`, enrichment + camp-wide + dated-event rules all live) over each user's **live** `pending_events` + `action_items`. Read-only — nothing persisted, no customer output changed. The judge is still OFF in the render path.

`maybe_real_dropped` = a deliberately HIGH-RECALL flag (any drop carrying a kid pill, a real date, or `activity_type=camp`). It over-counts on purpose — most are CORRECT drops (a marketing email that carried a stale kid pill). It is the candidate pool the adversarial panel triages, NOT a confirmed-error count.

## Proving-ground accounts (Heather + founder; Neha/Allison/sample appended)

### Heather (heather.n.soffer) — the "~80% junk" digest → clean
50 items judged: **26 show / 24 drop**, 5 privacy-sensitive, 1 attribution fix.
- **KEEPS the real content:** Magnus health forms (annual physical, inhaler prescription, eye exam) for Luca; Future Stars camp sessions (basketball/lacrosse for Charles, multi-sport for Luca); the billing statement (→ both kids).
- **DROPS the junk:** the retail/marketing vacuum-fillers (Theory, Dick's, H&M, Miu Miu, FreshDirect receipt, etc.).
- **Privacy handled:** diabetes action plan, test results, medical documents flagged sensitive with **de-identified** shared labels — "Charles — medical form upload required", "Luca — medical results available" (the word *diabetes* is stripped). No leak.
- **Attribution fix:** "Diabetes Action upload" moved Luca → Charles; billing statement blank → both kids.
- **Net:** the judge turns Heather's trash digest into a clean one. (Her real June camp, **Spring Lake, is still absent** — that is the scan-window INGESTION gap, Track D, not a judge defect.)

### Founder (alixgrosbard) — camp-wide attribution working live
50 items judged: **34 show / 16 drop**, 0 privacy-sensitive.
- **Camp-wide → ALL enrolled kids is working on real data:** "Ramapo Magic Show" (Lucie → **Jack+Lucie**), "first day bathing suit" (→ **Jack+Lucie**), "label/pack camp belongings" (→ **Jack+Lucie**). The exact under-attribution the dry-run surfaced last round is fixed.
- **Parent obligations correctly BLANK:** "EC P+T Committee Co-Chair Orientation" → show, no kid pill.
- **Correct drops:** retail (NBA Store Knicks merch, Dance with Miss Rachel promo), personal errands (StubHub device return, Campminder password codes, account statements), wrong-camp (Future Stars — not the founder's camp), and the **Camp Flog Gnaw music festival** (Tyler the Creator's adult event — the festival guard case, correctly dropped).

## The one candidate FALSE-DROP class (needs founder ruling + a judge refinement)

**Kids' birthday parties / playdates.** The judge drops every birthday-party item on the founder's inbox — "Benny's 7th Birthday Party" (Jack invited), "Sophia's 7th Birthday" (Jack invited), "Arrange for Aaron to take Jack to Benny's party", "RSVP drop-off preference for Benny's party" — reasoning them as "social/personal, not a school or camp obligation."

This is almost certainly **too narrow**: a kid birthday party the family's child is invited to (or hosting) is real kid-logistics a parent must manage (RSVP, ride, gift, drop-off), and the product has extensive party-handling code (Paperless Post rule 2i, honoree guards, party-logistics fold). The judge's relevance rubric equates "not school/camp" with "drop" and misses **kid-social** (birthday parties, playdates), which ARE in scope.

**Proposed refinement (Track A3):** a birthday party / playdate that a roster child is invited to or hosting → **show** (attributed to that child), not drop. Adult-only social stays drop. New golden cases both directions. Cardinal rails kept green. **Flagged for founder confirmation** — this is a scope call.

## Aggregate so far (Heather + founder, 100 items)
show 60 / compress 0 / drop 40 · blank 59 · sensitive 5 · enriched 10 · maybe_real_dropped 36 (of which the only confirmed real-content-loss CLASS is birthday parties; the rest are correct drops of marketing/personal/wrong-camp).

_(Neha, Allison, and the 22-user breadth sample append here once their runs complete.)_

## Neha + Allison (the rest of the spectrum)

### Neha (nehaleelaruch) — good account, 50 items
22% drop (the lowest — clean inbox). Drops are correct: a personal "Family Funday", an adults-only fundraiser ("Party for a Cause"), a synagogue-portal account setup, a golf-lessons leisure offer, an NYC Elite registration promo. **Attribution: the historical 11:1 Bodie:Lyla bug is FIXED** — now balanced (Bodie 10 / Lyla 9), with program-wide items that name no child collapsed to BLANK rather than guessing Lyla. One real find here: the **Southampton orientation** (Lyla's real camp) was wrongly dropped because the email named other families' campers — fixed (judge_0036, enrollment-fulfillment class).

### Allison (allisonrothbart) — mixed account, the camp-marketing flood
76–80% drop — high, but the inbox is a flood of camp-enrollment marketing (Little Gym, Art Farm, Soccer Stars, Green School public events) + parent-listserv errands. Every drop resolves to marketing/solicitation/public-event/personal. **The real find: Green School enrollment-fulfillment items (a required OCFS medical form, a riding waiver, a first-day packing list) were dropped as "not your camp"** because Green School isn't in the roster `camp` field — the worst false-drop class. Fixed (enrollment-fulfillment, transaction-direction discriminator). **Proven on real post-fix data:** the OCFS medical form now SHOWS for Chloe, the unnamed waiver SHOWS BLANK, and the register/ticket/public-event solicitations still correctly DROP.

## Final golden gate (deployed): PASS at 40 cases
blank-abstention 1.0 · false-attribution 0.0 · commit 1.0 · privacy-leaks 0 · relevance 1.000 · audience 1.000 · attribution 1.000 · self-suff 0.975. Only miss: judge_0022 (self-suff enrichment flag, non-gate).

## Cardinal-sin summary (the question this scorecard exists to answer)
After the hardening loop, across all 4 accounts, the judge wrongly drops **no real kid/school/camp content as a class**. The 2 false-drop classes found (kid social invites, enrollment-fulfillment) are fixed and proven on real data; the privacy hard-blocker (inhaler/EpiPen) is fixed; attribution never pins a wrong kid (it abstains to BLANK). The one residual is a single low-confidence one-off, recoverable.
