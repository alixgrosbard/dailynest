# Camp-readiness matrix — team handoff

**Date:** 2026-06-23
**Goal:** Before camp starts (~June 29), confirm across real families that the **digest actually includes the first day of camp + theme days**, and find/fix the format gaps that stop it. Camps send in every format; we tune the pipeline to be format-blind, not Ramapo-shaped.

## Run it in one command (no URL copy/paste)

```
ADMIN_KEY=<key>  python3 scripts/collect_camp_matrix.py            # read-only
ADMIN_KEY=<key>  python3 scripts/collect_camp_matrix.py --send     # + faithful digest previews to PREVIEW_TO
```
Fill the two `<...>` emails in `MATRIX` (top of the script) first, or pass `--config <json>`. Output lands per family in `scratch/camp_matrix_<date>/` (gitignored — customer PII, do not commit). The admin key comes from the env only.

What it collects per family: `list` (what camp mail we ingested + real senders), `sweep` (dates we pull per camp email, deterministic/fast), `lookback` (dry-run — camp mail just outside the scan window), `dump_<sender>` (per-guide table/theme-day extraction), and with `--send` a `digest_preview` (the family's real digest delivered ONLY to PREVIEW_TO).

## The two-column bar (read the results this way)

| | Extracted? (`sweep`/`dump`) | In the digest? (`digest_preview`) |
|---|---|---|
| First day of camp | | |
| Theme days (Ramapo-style guide) | | |

- **Extracted + in digest** → works.
- **Extracted, not in digest** → render/survival fix (byte-cap / fold / judge).
- **Not extracted** → parser/format fix — unless it's not ingested at all, then it's the scan-window gap (Front A).

## Findings so far (real accounts, 2026-06-23)

- **Front A — scan-window (biggest).** A camp the family attends NOW can be entirely absent because its one logistics email predates our 24h/30d scan windows. Heather is at **Spring Lake now** (zero mail ingested) but we have **Future Stars** (her August camp) → a true scan-window absence. Fix design: `docs/CAMP_SCANWINDOW_GAP_2026-06-23.md` (raise the `camp-lookback` 45-day ceiling, open `execute=1` to vetted customers, auto-trigger when a known camp goes quiet).
- **Front A-bis — sender-name filtering is the WRONG lens (not a gap).** `&sender=ramapo` returned no match on the founder's account, but Ramapo items DO appear in her digest — so Ramapo IS ingested; its mail just comes from a sender that doesn't contain the literal string "ramapo" (Constant Contact / CampMinder / a person's name). The `sender=` substring filter misses it; **`&list=1` surfaces the real sender.** The collection script runs `list` FIRST for exactly this reason — never trust a guessed sender filter to decide a camp is missing. (This is why Spring Lake's absence had to be confirmed via the full list, not the filter.)
- **Front B — extraction quality.** Neha/Southampton is inline-body and reads fine (got June 27/28 even with a "THIS WEEKEND" subject, because the body also had absolute dates). Gaps are quality: raw-subject title with a relative phrase frozen in, only one of two orientation days from the backstop, no time/slot from the per-group table.
- **Front C — link noise.** link_fetcher followed a Google Maps link (Allison) and a "you're being redirected" page (Heather) → junk fetches. No bad data; worth a candidate-link filter.
- **Front D — table mis-pairing.** Ramapo's linked-guide table flattens and mis-pairs date↔event (the Water Day class). Fix drafted + INERT behind `CAMP_GUIDE_V2`; confirm same-line holds on the real Ramapo dump before flipping. Design: `docs/CAMP_FORMAT_READINESS_2026-06-23.md`.

## What's shipped (all read-only or inert — no customer impact)

- `/admin/camp-format-dump/<email>` — guide-table view + inline-body view + `&list=1` discovery.
- `/admin/camp-format-sweep/<email>` — batch deterministic date extraction across camp mail.
- `CAMP_GUIDE_V2` — table-robust pairing fix, **default OFF** (flip only after the Ramapo dump confirms it).

## Open decisions for the team
1. Front A is above the table/quality fixes — do the lookback-ceiling raise + per-customer dry-run verification first.
2. Confirm `CAMP_GUIDE_V2` against the real Ramapo dump, then flip founder-first.
3. The render-wiring of the judge stays parked until camp dates are solid (separate, gated).
