# Digest Quality → A  (branch: feature/digest-quality-A)

Autonomous senior-engineer effort. **Real fixes, not patches.** Test-first, senior
review at each stage. **Nothing ships to `main`/prod** — this branch only — until the
founder says "ship it." Started 2026-06-07.

## North star
Make the daily digest worth opening: every real item present, correctly dated,
correctly attributed, with the warmth (teacher recap) intact. No silent drops, no
guessed dates, no vague filler crowding out real tasks.

## Root cause anchor — the Sarah Shugar "1S Update 6/5"
Two independent failures, fully diagnosed (see session notes):
1. **Recap vanished** — the newsletter's substance is in a 3 MB attached PDF. The
   attachment fetch failed silently (extractor *fails open* → ''), so the parser saw a
   logistics-only body and (correctly) emitted no `class_life` → no "From this week"
   magazine block. The recap is content-triggered (any day class_life exists, 7-day
   lookback), NOT Saturday-gated. Intermittent because the fragile step is the large
   fetch — worked prior weeks, failed this one.
2. **Monday to-dos dropped** — "reusable bag Monday", "Take-Home Folder back Monday"
   live in the plain body and were available, but the parser grabbed one representative
   item and stopped. General multi-item under-extraction, not teacher-specific.

## Stages (each: RED→GREEN→review→commit on branch)
- **S1** — Recap PDF-fetch silent-degradation fix (retry + failure signal + self-heal). [task #15]
- **S2** — General completeness second-pass: every imperative + every date, broad trigger. [task #16]
- **S3** — Prioritization / quality bar: compress vague/optional, lead with dated+imperative. [task #17]
- **S4** — Event-vs-todo typing + per-kid attribution. [task #18]
- **S5** — Undated-render surface, then re-enable the date-provenance guard. [task #19]

## Status log
- 2026-06-07: branch created off 4d542e9; plan written; starting S1.
