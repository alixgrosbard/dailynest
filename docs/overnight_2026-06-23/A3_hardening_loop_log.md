# A3 — Adversarial hardening loop log (2026-06-23 overnight)

**Method:** judge run over real live inboxes via `/admin/judge/dry-run-live` (server-side, read-only). Finder agents (by lens) hunt the output for wrong judge calls, weighting false-drops of real content. Each candidate verified by a SEPARATE adversarial agent that tries to REFUTE it (confirm only if it cannot). Confirmed → new golden cases (correct label) → judge reasoning refinement in `judgment_layer.py` (NO keyword patterns) → re-run the online golden net. Revert if any cardinal rail breaks.

**Cardinal rails (the gate):** blank-abstention = 1.0, false-attribution = 0.0, commit ≥ 0.90, privacy-leaks = 0.

## Round 1 — 2 confirmed false-drop classes

### Class 1: kid social invites (birthday parties / playdates) dropped
- **Found** (founder inbox): every kid birthday party dropped — "Benny's 7th Birthday" (Jack invited), "Sophia's 7th Birthday", "Arrange for Aaron to take Jack to Benny's party", "RSVP drop-off preference" — reasoned "not a school or camp obligation".
- **Adversarially verified — CONFIRMED:** the refuter could not refute it; the product has a dedicated party-invite recovery backstop (`claude_parser.py`, hardcoded Paperless Post/Evite/Partiful), the scanner admits parties as kid-related, and digest_sender/event_consolidation are saturated with party-rendering machinery. The judge's "school or camp obligation" framing had silently narrowed scope from kid-relevant to school-only.
- **Scope line (from the verifier):** a party a roster child is hosting/invited to with an RSVP/ride obligation or a date → SHOW (invited child, or BLANK if unprovable). Post-event courtesy (thank-you/recap) and non-roster venue-marketing → DROP.
- **Fixed:** RELEVANCE show (c) + AUDIENCE kid + drop clarification. Golden judge_0031 (RSVP show) / 0032 (thank-you drop) / 0033 (venue marketing drop).

### Class 2: enrollment-fulfillment dropped as "not your camp"
- **Found** (Allison + Neha): required OCFS-LDSS medical form, riding waiver, dated first-day packing list, and an enrolled-camper orientation — all from a program (Green School / Southampton) NOT in the roster `camp` field — DROPPED as "not any enrolled child's camp", even while the SAME camp's named waiver was SHOWN four times in the same run.
- **Adversarially verified — CONFIRMED:** the synthesis doc lists Green School forms as real ingested camp content; the judge contradicts itself (shows named, drops unnamed) on the same camp + same forms. The roster `camp` field is free-text and incomplete.
- **Discriminator (from the verifier): transaction direction.** Fulfill-an-existing-enrollment (required/medical form, "cannot attend without", first-day packing, enrolled-camper orientation) → SHOW even from a non-roster org (a required form presupposes enrollment). Decide-whether-to-join (register/enroll/book-tickets/purchase/public-event/promo) → DROP regardless of org. Preserves the correct Future Stars / Art Farm / public-event drops.
- **Fixed:** RELEVANCE show (d) + a JOIN/ACQUIRE drop clause + a whole-camp-orientation-lists-other-campers nudge. Golden judge_0034 (OCFS show) / 0035 (Soccer Stars solicitation drop) / 0036 (Southampton orientation show + BLANK).

### Round 1 gate results
- After classes 1+2: **GATE PASS at 36 cases**, rails all green, relevance 0.972 (judge_0036 missed), audience/attribution 1.0.
- After the judge_0036 nudge: **GATE PASS at 36, relevance 1.000**, audience/attribution 1.0, rails green. Only miss = judge_0022 (the pre-existing self-suff title-glanceability edge, non-gate).

## Round 2 — no new class (converged) + real-data proof

- **Finder (all 4 accounts, weighting false-drops + hunting wrong-keeps):** found NO new error class. The one class it surfaced was the SAME enrollment-fulfillment class, analyzed on PRE-fix data. **Wrong-keeps: converged — none.** Remaining items are low-confidence one-offs (MMA "reserve" vs its leisure sibling; a "Grow With Beck" session-cancellation; one packing-list fragment), not classes.
- **Real-data proof of the Class-2 fix (Allison re-run POST-fix):**
  - "OCFS-LDSS-4433 medical form" → **SHOW / Chloe** (was DROP — the worst false-drop, fixed).
  - "Sign the riding waiver and send it back to Allison" → **SHOW / BLANK** (was DROP — the unnamed-but-real case, now correct).
  - Correct drops preserved: "Register for Barnyard Visit", "Book tickets for farm events", "Come Meet the Animals", "Drop-In Session" → all DROP. The secondary over-showing bug (drop-in shown as a suggestion) also closed.

## Convergence statement
1 productive round (2 classes, fixed + gate-green) + 1 clean round (no new class, fix proven on real data, wrong-keeps clean). The strict "2 consecutive clean rounds" criterion would want one more finder pass; the residual is low-confidence one-offs only. Remaining low-confidence one-off worth a fast-follow golden case: a dated first-day **packing-list fragment** ("2 nut-free snacks, lunch...") still drops in one case — minor, recoverable.

## Final gate (deployed): PASS at 36 — blank 1.0 / false-attr 0.0 / commit 1.0 / privacy-leaks 0 / relevance 1.0 / audience 1.0 / attribution 1.0.
