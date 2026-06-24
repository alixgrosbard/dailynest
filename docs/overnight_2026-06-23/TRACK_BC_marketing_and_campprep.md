# Tracks B + C — staged behind default-OFF flags (2026-06-23 overnight)

Both ship as CODE to main but change NOTHING until the founder flips the flag. Recoverable-hide / fold-only — nothing deleted.

## Track B — camp-marketing guard (`CAMP_MARKETING_GUARD`, default-OFF)

**Commit:** `0dbada2` · **File:** `smart_scanner.py` (+ `tests/test_camp_marketing_guard.py`)

**Root cause (from CAMP_DIGEST_FINDINGS_SYNTHESIS):** the Tier 1.5 never-drop-a-camp-email force-include also force-includes camp-SHAPED marketing because it looks like camp. The identical "Week 1 Start, Theme: Time Machine" Art Farm promo appeared in BOTH Heather's and Allison's digests — one mass-marketing email force-included for everyone, bypassing every marketing drop tier.

**Fix (structural, no new keyword list — reuses the audited detectors):** a WEAK-trigger camp include (`'sender'`/`'logistics'`) that is ALSO a known marketing sender (`attribution_rules.is_marketing_sender`) or a promotional/registration subject (`family_filters._PROMO_TITLE_RE` / `_REGISTRATION_PROMO_RE` / `is_promotional_content`) now YIELDS to the normal drop tiers (recoverable) instead of bypassing them. A `'registered'`/detected camp (the family's actual enrolled camp) is precise and NEVER yields.

**Before/after evidence:**
- The Heather camp-lookback (Track D) independently confirmed the same over-inclusion: its candidate-camp filter flagged H&M, Miu Miu, Melissa Wood Health, and Canadian Insulin as "camp-related." Those are exactly the camp-shaped-but-marketing senders the guard yields.
- Test proof: `_is_camp_shaped_marketing` returns **False** for real camp ops (Ramapo transportation, Walden first-day, SLDC reminders) and **True** for a promo ("Summer Camp Registration Now Open — Save 20%").

**Must-keep (verified):** real camp operational mail (`office@ramapocamp.com` transportation, `office@campwalden.com` first day, `friends@sldc.com` reminders) is NOT flagged marketing → never yielded. Recoverable: a yielded email still flows through normal classification (school-token / AI), so a real camp mis-shaped as marketing gets a second chance; genuine marketing lands in the hidden footer.

**Scope note (north star):** the broad retail-promo / order-receipt class (Theory, Dick's, FreshDirect receipt) is intentionally LEFT TO THE JUDGE (Track A) rather than piling keywords into `attribution_rules.py`. The judge already drops those correctly on real data (see the scorecard — Heather's 24 marketing drops). Track B closes only the structural camp-force-include leak that the judge can't see (it never reaches the judge — it's dropped/included at scan time).

## Track C — camp-prep EVENT fold (`CAMP_PREP_FOLD`, default-OFF)

**Commit:** `0b37cfd` · **File:** `event_consolidation.py` (+ `tests/test_camp_prep_event_fold.py`)

**Root cause:** Neha's Camp Walden bus/welcome email exploded into ~6 standalone "Jun 25" Bodie EVENT rows. The prep instructions ("Hand EpiPen to counselor", "Send nut-free snacks", "Bring Montreal passport") are extracted WITHOUT the camp sender, so `_is_camp` is False for them; they then neither merge with the camp's first-day row (camp-vs-non-camp gate) nor with each other (disjoint distinctive tokens). `event_consolidation` never used `source_email_id` as a merge signal.

**Fix:** when two rows share the SAME source email + SAME day, the cluster is camp-related (one side camp), and at least one side is a prep-instruction (verb-led to-do), fold them → one item named for the camp + a `_folded_lines` checklist. Noun-led distinct events ("Visiting Day", "Talent Show") are not prep → untouched.

**Before/after (test-proven on the reproduced Neha case):**
- OFF: 6 separate "Jun 25" rows (current production).
- ON: 1 group → survivor titled "Camp Walden first day" with EpiPen / snacks / passport / backpack as checklist sub-lines (nothing lost).

**Must-keep (verified):** does not cross source emails, does not cross days, does not fold a non-camp cluster, and (under the over-merge guard) does not merge genuinely-distinct same-day events. 5 new tests; 53 existing consolidation tests green.

**Affected-user count:** _to be filled from the sample run — count of users with ≥3 same-camp same-source same-day event rows (the explosion signature)._

## Track B caveat (founder relay 2026-06-23): discriminate by ENROLLMENT + the cold-start gap

The guard already discriminates by enrollment in the safe direction: a `'registered'` (children.camp match) or Tier-1.5a DETECTED camp is NEVER yielded; only the WEAK `'sender'`/`'logistics'` triggers yield, and only when also marketing-shaped. So a known/enrolled camp is fully protected.

**COLD-START CAVEAT (must document before flipping):** for a BRAND-NEW user whose real camp has NOT yet been detected/registered, a genuine first-day/welcome email from a camp-shaped sender that ALSO trips the promo regex could be YIELDED to the drop tiers — i.e. the guard could cost a cold-start user their real first-day email until inbox-camp-detection catches up. It is RECOVERABLE (hidden footer), and most real first-day emails carry logistics signals rather than promo language, so the overlap is narrow — but the gap is real. Two mitigations for the build team:
1. Gate the yield on "user HAS at least one detected/registered camp" (don't yield for cold-start users at all — they have nothing to protect yet, and the force-include is their only recall).
2. Or require BOTH a marketing-sender AND a promo-subject (not either) before yielding, tightening precision.
The flag is default-OFF; do not ramp past the founder/dirty-inbox cohort until the cold-start gate is added.

## Track B EFFECTIVENESS FIX (2026-06-24, post-audit) — the guard was inert on the real leak

The audit caught that the guard was SAFE but INERT: it only caught promo-WORDED subjects, while the actual leak is CLEAN-titled camp-themed blasts from youth-activity vendors ("Week 1 Start, Theme: Time Machine" @ theartfarms.com, "Summer Camp: Space Explorers" @ mygym.com) — neither on the marketing-sender list nor promo-worded, so `_is_camp_shaped_marketing` returned False and the guard never fired. My original test used a promo-worded subject, so it passed without exercising the real leak.

**Fix (commit `11e48e0`, aligned to `docs/TRACK_B_EFFECTIVENESS_FIX_2026-06-24.md`):** a small confirmed-repeat-offender vendor set (`theartfarms.com`, `mygym.com`, `thelittlegym.com`, `mmanewyorkcity.com`) consulted ONLY by `_is_camp_shaped_marketing` (behind the flag). Verified on the EXACT leaking strings (now fire) + the must-keeps (a personal Walden bus forward and a real Green School "Camp Welcome ... register by 6/1" + forms are both spared — the trap). Platform domains (iclasspro/NYC Elite) deliberately excluded.

**Durable follow-up (the real fix):** the BROADCAST detector — a `(normalized_title, date)` that appears for ≥K distinct users for NONE of whom the sender is their enrolled/detected camp = broadcast marketing. No vendor list to grow; catches platform-sent promo + future vendors. A small nightly aggregation (mirror the `sender_bindings`/`learned_marketing` cron). This is the principled interim; the judge's relevance gate is the durable semantic fix. NOT built tonight — the vendor stopgap catches the named leakers now.
