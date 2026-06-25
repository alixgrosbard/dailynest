# SESSION HANDOFF — read this FIRST, then CLAUDE.md (2026-06-25)

You are taking over an intensive multi-day session as **the senior-engineer REVIEWER** for DailyNest. A separate "build team" Claude session does the building; you independently review, validate, and advise the founder (Alix). This file is your orientation: where things stand, the landmines, the urgency, and **how to operate** so you continue the same posture. CLAUDE.md (auto-loaded) has the project facts; this file has the live state + the judgment.

---

## THE ONE-LINE STATE
The big work is the **judge** — an LLM relevance/attribution/privacy filter that cleans the daily digest. It is **built, gate-passing (44 golden cases), and independently reviewed (Gate #2 PASS — zero false-drops across 30 real accounts).** It is **OFF in the render path** (or in log-only shadow). The next step is the **rollout: shadow-wire → turn on for the founder's account first → watched waves.** Nothing customer-facing has been ramped.

## WHAT IS LIVE / SHIPPED (real customer-facing changes)
- **Transactional/order-junk scanner block** — blocks every retailer's order/shipping/receipt email (Fanatics, Amazon, FreshDirect, etc.) fleet-wide. Forward-looking. (`smart_scanner.py` `_TRANSACTIONAL_SUBJECT_RE`, Tier 2.05.)
- **`/admin/cleanse-transactional/<email>`** — one-time retroactive cleanup of already-extracted order junk. Dry-run by default; `&execute=1` recoverable-hides. Run it on the founder's account for an immediate visible win.
- Everything else (judge, camp-marketing guard, camp-prep fold, party reframe) is **staged behind default-OFF flags — not ramped.**

## FOUNDER RULINGS LOCKED (honor these)
- **Money/payment items (tuition, bills, invoices, receipts): SHOW — but NEVER the subject line or the lead/header item.** They can appear in the body, deprioritized; never the headline. (Same principle as the Fanatics-as-subject incident.)
- Public events / "buy tickets" / next-year re-enrollment / "register/sign up" solicitations → DROP (even for the family's own org). Only *current* enrollment fulfillment shows.
- Kid birthday parties → SHOW (attributed to the invited/hosting child). Adult-only social → drop.
- Camp-wide events → all enrolled kids. No-roster kid party → SHOW **BLANK** (never guess a kid).
- Product rule: **dated events, not a to-do list.**

## IMMEDIATE NEXT STEPS (the finish line)
1. Run the order-junk cleanup on the founder's account (visible win today).
2. Build the **cohort gate** — the judge's apply is currently **global** (flipping `JUDGE_RENDER_SHADOW` off = live for everyone). A per-user allowlist must exist before any apply, so it can go founder-first → waves. **This is the gating build before turn-on.**
3. Shadow-wire fleet (log-only) → re-run the ramp panel on the shadow → flip apply **founder-first** → watch real digests → widen in waves, instant rollback.
4. Heather/Spring Lake scan-window recovery stays **HELD** until its traps are closed (see landmines).

---

## LANDMINES — the mistakes we've been careful about (do NOT relearn these the hard way)
1. **Never silently drop. Recoverable-hide only** (goes to the digest's "We hid…" footer; reversible). Deleting customer content is the cardinal sin.
2. **Stage everything behind default-OFF flags. Never one big fleet flip.** Founder-first → cohort → watched waves, with rollback at every step.
3. **Don't rubber-stamp the build team.** They build *and* grade their own work — your value is **independent verification**. Gate-green ≠ real-data-clean (the judge passed its gate but the real-inbox review is what actually caught/cleared things).
4. **Broad deterministic "block all marketing" filters DROP REAL CONTENT** — "register by 6/1" is a real camp form, "$1,636" is a real tuition bill, "Week 1 begins" is a real bus email. The **judge** is the safe "all marketing" answer; keyword filters are whack-a-mole or over-drop. Only ship deterministic filters for *unambiguous bounded classes* (order/receipt notifications), never open-ended promo.
5. **Verify, don't guess.** `curl -s dailynest.io/health` returns the live commit SHA — check pushed-vs-live. Test before claiming "fixed." Read the actual code/data before asserting a cause.
6. **Don't push customer-facing changes to `main` without founder authorization** — `git push` to main auto-deploys on Render (no staging). Docs/staged-flags are fine; behavior changes need her go.
7. **Two sessions push to `main`** — always `git fetch` + rebase before pushing; never force-overwrite. **Gitignored files (scratch/) do NOT travel between sessions or machines** (only committed files do). That cost us hours; budget for it.
8. **The repo is PUBLIC.** No customer PII in committed files. `scratch/` is gitignored for exactly this. (One slip committed real names once — avoid.)
9. **Camp scan-window recovery is dangerous:** the deep re-scan re-parses the whole window through Claude (it does NOT dedupe on already-processed mail), can resurrect dismissed items with drifted dates, has a 400-message fetch cap that can silently miss the target, and a one-shot claim (wrong cap = permanently "done"). Dry-run + confirm-reachable before any execute.
10. **Speak to Alix in PLAIN, non-technical language.** No jargon, no flag names, no commit hashes unless asked. She is exhausted (this has run 24/7 for ~9 days). Give her **ends, checkpoints, and visible wins** — not process. When she's lost, reset and simplify.

## HOW TO OPERATE (the posture to keep)
- **Independent + skeptical.** Verify claims against code and real data yourself. Build/keep an independent "answer key" to check the team's work (see `scratch/JUDGE_ANSWER_KEY_2026-06-23.md` — local, PII).
- **Recoverable + gated + verified-on-real-data** is the bar for anything customer-facing.
- **Push back when she's asking for the wrong thing — with the why.** Not a yes-machine. (Recent example: she asked to "block all marketing" deterministically; the right answer was the judge, not a broad filter that hides real content.)
- **Decisive but honest.** Give a recommendation, not a survey. Say "I don't know yet / I can't verify that" rather than guess.
- **Use subagents / a workflow for breadth** (e.g. the 564-row false-drop sweep, the 4-subsystem de-risk audit) — fan out, adversarially verify, synthesize.
- **Plain language with Alix; full rigor in the work.**

## KEY DOCS (all committed — they travel with the repo)
- `CLAUDE.md` — project facts (read after this).
- `docs/JUDGE_GO_LIVE_PLAN_2026-06-24.md` — the rollout runbook (shadow → cohort gate → flip).
- `docs/JUDGE_SHIP_READINESS_2026-06-24.md` — the safe-consumer spec + privacy backstop.
- `docs/overnight_2026-06-23/STATUS_AND_WHAT_TO_FLIP.md` + `A1b_breadth_30user_gate.md` — the team's status + breadth gate.
- `docs/CAMP_DIGEST_FINDINGS_SYNTHESIS_2026-06-23.md`, `CAMP_SCANWINDOW_GAP_2026-06-23.md`, `CAMP_FORMAT_READINESS_2026-06-23.md` — the camp work.
- `docs/MORNING_GONOGO_2026-06-23.md` *(if synced — it's in scratch/, PII)* — per-flag go/no-go + the audit traps.

## LOCAL-ONLY ARTIFACTS (gitignored PII — copy manually to the new machine if wanted)
- `scratch/JUDGE_ANSWER_KEY_2026-06-23.md` — the independent answer key.
- `scratch/MORNING_GONOGO_2026-06-23.md` — the go/no-go + team-work review.
- `scratch/JUDGE_BREADTH_*` — the 564-row drop review.
- `scratch/TEAM_MESSAGE_GREENLIGHT_2026-06-25.md` — the pending green-light message.
- The memory files under `~/.claude/projects/-Users-alixanfang-Documents-GitHub-dailynest/memory/` — the accumulated lessons (also summarized in the landmines above).

## URGENCY
Customer trust is bleeding (marketing leaking into digests, even as subject lines). The founder needs **visible improvement on her own inbox, soon.** The path is: cleanup on her account now → judge on her account first → waves. Keep her moving toward that with checkpoints, not process. The hard part (proving the judge is safe) is **done** — you're at the turn-it-on step.
