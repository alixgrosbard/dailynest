# Camp readiness — Front A: the scan-window gap (a whole camp can be invisible)

**Date:** 2026-06-23
**Severity:** Highest of the camp-readiness fronts. Not a parsing bug — an *ingestion* gap. A camp the family attends can be entirely absent from the pipeline, so nothing downstream (detection, date extraction, judge, digest) ever runs on it.
**Status:** Diagnosed on real data via `/admin/camp-format-dump?list=1`. Fix NOT built — design only. No customer impact from this doc.

---

## The finding (real account)

Heather (heather.n.soffer) — kids are at **Spring Lake Day Camp now through August**, then 2 weeks of **Future Stars** at the end of summer.

Listing her last 120 processed emails: **Spring Lake appears nowhere.** Zero. What we *do* have is Future Stars (operational: "Updated schedule and billing statement", "Re: Camper Changes") — the **August** camp. So we're ingesting the camp that matters *later* and are blind to the camp that starts in *days*.

## Root cause

The scanner reads a **24-hour window daily** (30 days at onboarding). A camp sends its big logistics email — registration, welcome packet, schedule, what-to-bring, first-day — **once, weeks or months before camp starts.** That email lands *outside* every window we ever scan, so it's never ingested, camp detection never sees the sender, and its dates never reach `pending_events`.

**Why this is the common case, not an edge case:** the *current* camp's logistics mail is usually the *oldest* (sent in spring for a June start). The camp whose mail is recent enough to fall in our window is often the *later* one (Future Stars emailing now for August). So the camp we're most likely to miss is the one most likely to matter first. This will repeat across families — it's structural, not Heather-specific. See `memory/scan_window_24h_recall_gap.md`.

## What already exists (and its limits)

`/admin/camp-lookback` (web_server.py:17923, `camp_lookback.py`) is a one-time wider-window rescan built for exactly this: re-scan a wider window (deduped via `processed_emails`), run camp_detection on the richer history, let `recover_camp_dates` extract the guides' dates. **Good bones.** Two limits block it as the fix:

1. **Window capped at 45 days** (`days` clamp). A camp that emailed its welcome packet in March/April for a late-June start is *older than 45 days* — the recovery can't reach it. The cap was sized for "last couple weeks the daily scan missed," not "the spring logistics email."
2. **`execute=1` is founder-allowlisted** (`_RECALL_ACTION_ALLOWLIST`). The dry-run works for any user (safe, persists nothing), but actually *recovering* a customer's camp mail is founder-only today. So we can confirm Heather's gap but not fix it for her through this endpoint as-is.

## Recommended fix (design)

Three parts, smallest-first; each independently shippable, all behind the existing read-only/dry-run discipline:

1. **Raise the camp-season lookback ceiling.** Allow a deeper one-time window (e.g. up to 120 days) for the *camp-season* rescan specifically, so it reaches spring-sent logistics. Keep it one-time + claim-guarded + `processed_emails`-deduped (cost stays bounded — only genuinely-missed mail is newly ingested). Verify the dry-run on real accounts first (Heather at `days=120`).
2. **Make recovery usable for real customers, safely.** `execute=1` should run for a vetted customer set (not just the founder) — start with the camp test-matrix users (Heather, Neha, Allison), dry-run-verified per user before execute. Keep the cap + claim-guard so a runaway can't mass-mutate.
3. **Trigger, not just manual.** The durable version: when camp detection knows a family *has* a camp (registered `children.camp`, or a detected camp domain) but there's **no recent mail** from it, auto-queue a one-time deep lookback for that family ahead of camp season. Turns "founder remembers to run it" into "the system notices a camp went quiet and reaches back." Gate + log; recoverable-only.

## How to verify before/after (real data, no model cost)

- **Confirm the gap:** `/admin/camp-lookback?key=...&email=heather.n.soffer@gmail.com&days=45` (dry-run — does Spring Lake mail sit just outside the window?). If empty at 45, the logistics mail is older → motivates part 1.
- **Direct ground truth:** a Gmail search for "spring lake" in Heather's inbox (unbounded by window) tells never-emailed vs out-of-window decisively.
- **After a fix:** re-run `/admin/camp-format-dump?list=1` — Spring Lake should now appear in processed emails; then `/camp-format-sweep` to confirm we pull its dates.

## Sequence vs the other fronts
Front A (this) is **above** the table fix (CAMP_GUIDE_V2) and the extraction-quality work: if the mail never enters the pipeline, no parser improvement matters. Do the lookback-ceiling raise + dry-run verification across the matrix users first; the table/quality fixes apply to camps we *can* already see.
