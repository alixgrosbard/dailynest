# Event Consolidation — design spec (2026-06-05)

## Problem
The same real-world event explodes into multiple `pending_events` rows that the
current dedup misses, because dedup requires **same title + same day + same kind**
and **camp is exempted from collapse entirely** (`main.py:2340`, to protect
legitimately-distinct theme days). Confirmed live:

- **Ramapo June-29 first day → 6 rows:** "Jack and Lucie — Ramapo Summer Camp"
  (Family event) + "Ramapo Country Day Camp" (Family event) + "Lucie — Ramapo Camp
  starts" (Lucie event) + "Camp bus 13" (Jack event) + 2 packing-list `Bring` rows
  (Family + Lucie). One real thing, six rows.
- **Russell's 7th Birthday Party → 3 rows:** one Paperless Post invite re-scanned
  3× on 6/4 (created 04:15 → 15:59 → 20:12), the parser's date **drifting later
  each scan** (6/4 correct → 6/6 → 6/7). The digest showed the 6/6 one as
  "Tomorrow" — a **wrong date** (P0 bar violation).
- Earlier: "1C Family Friday" thin-Family row vs richer Myla row.

## Approach
A **same-event consolidation** pass at canonical assembly, allowed to reach into
camp/party rows (a carve-out from the blanket camp exemption, scoped so it can
NEVER merge different-date theme days).

### A. Grouping — what counts as "the same event"
Group rows that share **all** of:
- **Same source identity** — same sender domain (or same reply-thread / `event_group_id`), AND
- **Same event identity** — same camp (camp-sender/`_camp_sender_key`) OR a high
  title-token overlap after normalization, AND
- **Same date OR same kid-set facet** — same `start_time[:10]` (the camp first-day
  pile) OR clearly-the-same-party across kids.

DIFFERENT-date camp rows (theme days, sessions, closures) are NEVER grouped — they
stay separate. This preserves exactly what the camp exemption protects.

### B. Merge result — one rich row (founder: "one item")
Keep ONE survivor per group:
- Prefer the richest event (longest description / most detail), kid-set = union
  (Family if multiple kids), `_recovered_from`/`activity_type='camp'` preserved.
- **Fold** the bus row + packing `Bring` rows of the same group into the survivor's
  **description** as sub-lines (e.g. "Bus 13 pick-up 8:00 AM @ 79th & Columbus" /
  "Bring: 2 bathing suits, 2 towels, sunscreen, water bottle, labeled Ziploc").
  Folded rows are removed from their own sections (not dropped — they ARE the
  survivor now).
- First-day label (`enrich_camp_title`) applies to the survivor.

### C. Date resolution when a group has CONFLICTING dates
Default: **earliest / first-seen** date wins (the first extraction is closest to
the source; later re-scans of reminder emails drift). Russell → 6/4, drop 6/6 + 6/7.

**EXCEPTION (founder's caveat) — genuine reschedule:** if a LATER row's source
subject/body carries a **high-precision date-change signal**, take the LATER date:
`_RESCHEDULE_RE` = `reschedul|new date|date (has )?changed|moved to|now (on|being held)|postponed|updated? (the )?date|new time`.
Precision over recall: a bare "Re:"/"Reminder" is NOT a reschedule. When the signal
is present we trust the newer email's date; otherwise earliest wins.

## Bars
- **Never silently drop:** every grouped row is either the survivor or folded INTO
  the survivor (its content preserved). Nothing vanishes.
- **Never a wrong date:** earliest-wins kills the re-scan drift; the reschedule
  exception catches genuine changes. When a group's dates conflict AND no
  reschedule signal explains it, we keep the earliest and never fabricate.
- **Camp value preserved:** different-date theme days never merge.

## Verification (real data, before/after)
- `alixgrosbard`: Ramapo Jun-29 6 rows → 1 rich "First day of Ramapo Country Day
  Camp" row with bus + packing folded; Russell 3 rows → 1 at Jun 4. Via a real
  send (`send-digest?to=`) since render-digest skips canonical assembly.
- Confirm zero new test failures; theme days (Water Day, Wacky Day, etc.) stay
  separate.

## Build plan (TDD, incremental, hold for ship)
1. `_RESCHEDULE_RE` + a pure `resolve_event_date(rows)` helper — unit-test drift
   (earliest) vs reschedule (later).
2. Grouping + survivor-selection helper (pure) — unit-test Ramapo 6→1, Russell
   3→1, theme-days-stay-separate, cross-kid union.
3. Fold bus/packing into the survivor description — unit-test render.
4. Wire into canonical assembly after extraction, before the camp-exempt collapse.
5. Real-send verify on alix; then ship on founder go.
