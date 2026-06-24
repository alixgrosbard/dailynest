# Judge flip — consumer-wiring requirements (MUST read before wiring the judge into render)

The judge is validated and gate-passing (40 cases, all cardinal rails green), but it is OFF in the render path. These are the REQUIREMENTS the render consumer must satisfy when it is wired — several are traps the founder's audit flagged (2026-06-23 relay) that a naive consumer would hit.

## 1. DROP must route to the recoverable hidden footer — NEVER a delete
A judge verdict of `relevance == "drop"` means **recoverable-hide**: the item goes to the "We hid the following…" footer with a signed Add button (the existing `hidden_at` / `hidden_reason` mechanism), exactly like the marketing/all-school hides. It must NEVER delete or hard-suppress. A wrong drop must be one tap to recover.

## 2. Parse-failure / low-confidence must FAIL OPEN to SHOW
`parse_judge_response` already fails open on the RELEVANCE axis: a garbled/failed model response returns `relevance = "show"` (never drop). The consumer MUST key its drop decision on `relevance == "drop"` ONLY.
- **TRAP (founder):** the same fail-safe sets `self_sufficient = False`. `self_sufficient` is a flag-for-ENRICHMENT, NOT a drop signal. A naive consumer that drops "not self-sufficient" rows would drop every parse-failure. **Do not drop on `self_sufficient == False`.** It only routes the row to the enrichment re-read (already built in `judge_entity_enriched`).

## 3. Privacy: render the de-identified shared_label on the SHARED copy
When `privacy_sensitive == True`, the co-parent/nanny (shared) copy must render `privacy_shared_label`, NOT the raw title. The account holder's own copy can show the real title. The deterministic scrub (`_PRIVACY_SUPPRESS_TERMS`) guarantees the shared_label can't leak a known term, but the consumer must actually USE the shared_label for secondary recipients. (Named-condition: inhaler/EpiPen/insulin/seizure/allergy → judge_0037/0038. Financial PII: card digits/amount → judge_0040. Both classes the founder flagged the gate was blind to are now in the golden set.)

## 4. The gate is golden-relative — keep growing it
`privacy_leaks=0` means "no leaks the 40-case golden set was built to catch," not "no possible leak." The privacy ramp lens proved this: it caught the inhaler class the gate was blind to. Every new real-inbox privacy class found in shadow/dry-run must become a golden case (the loop that added named-condition + financial this session). Do not treat `privacy_leaks=0` as absolute safety.

## 5. Ship behind a per-user, default-OFF flag, read at send time
The flip must be a per-user flag read at send time (instant Render rollback), ramped cohort by cohort, dirtiest inboxes first (per the blast-radius lens). The live pipeline stays up for non-flipped users. The shadow hook (`judge_shadow.py`, `JUDGE_SHADOW`) is the staged seam; the real consumer replaces the log-only `_run` with apply-the-verdict logic that honors requirements 1–3.

## 6. Confirmatory re-runs before the actual flip (process integrity)
The real-content-loss + privacy ramp lenses BLOCKED, were FIXED, and the fixes were verified by the gate + targeted golden cases — but NOT by a re-run of those lenses on fresh post-fix real data (the fixes landed after the lenses ran; the founder post-fix dry-run was killed by a later deploy). Before flipping: re-run `/admin/judge/dry-run-live` on the founder + 1–2 dirty inboxes (post-all-deploys) and have the real-content-loss + privacy lenses confirm the inhaler/packing/financial fixes hold on real data.
