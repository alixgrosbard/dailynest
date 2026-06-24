# Camp-Format Readiness — reading camp/program/school updates in ANY format

**Date:** 2026-06-23
**Why now:** Camp starts ~June 29. Camps send schedules in wildly different formats. We must read them all — not just Ramapo's — with time to test. This doc is the format map, the drafted (gated, inert) fix, and the test matrix to run before the date.
**Status:** Fix drafted on branch `docs/reviews-2026-06-14`, **inert** (env flag `CAMP_GUIDE_V2` default OFF). Read-only admin instrument added. **No customer impact. No deploy/flag-flip without founder go.**

---

## 1. The problem isn't Ramapo — it's FORMAT

Tuning to Ramapo's exact layout is a treadmill: the next camp ships a different shell. What varies is the *packaging*, not the content. Four axes:

| Axis | Variants we must survive |
|---|---|
| **Where the info lives** | email body · behind a link (PDF / Google Doc / parent portal) · attachment (.docx/.pdf/.xlsx/image) |
| **How it's shaped** | tidy table/grid · prose paragraphs · bulleted list |
| **Who sends it** | Constant Contact · CampMinder · CampInTouch · Sawyer · Mailchimp · plain Gmail from the director |
| **Who it's addressed to** | "Dear families" (all-camp) · personalized per-camper |

**Already format-agnostic (built, the right way):**
- **Scanner Tier 1.5** force-includes camp emails *before* any drop tier → no camp email is silently dropped, any format. (Ingestion ~solved, verified on 3 accounts.)
- **link_fetcher** follows *any* content link into PDF/Word/Excel/image/HTML (Constant Contact rs6.net redirects, CampMinder, CampInTouch, Sawyer), SSRF + byte-cap guarded.
- **recover_camp_dates / recover_camp_guide_events** deterministically pull dated events out of camp mail regardless of wording; first/last-day read line-locally.
- **Attribution ruling baked in:** camp-wide content → all enrolled kids (no phantom addressee).

**The one real gap = axis #2, TABLES.** When a schedule table is flattened to plain text, the date↔activity alignment breaks. The model re-pairs by guessing; the ±180-char pairing window can straddle two adjacent rows and *validate* a mis-pair; and guide-extracted dates are marked `_recovered_from='camp_guide'` so they **bypass the grounding verifier** — a wrong date is then trusted blindly and poisons the snap/reconcile downstream. **This is the Water Day mis-date** (stamped on the wrong row). It is a *table* bug, so it will hit every camp that sends a grid — not a Ramapo bug.

---

## 2. The drafted fix — `CAMP_GUIDE_V2` (gated, default OFF, inert until tested)

Two changes, both inert until the env flag flips, so current behavior is **byte-identical** today (76 existing camp tests + 7 new V2 tests green with the flag off):

1. **Table-aware extractor prompt** (`_GUIDE_EXTRACT_PROMPT_V2`, `claude_parser.py`). Tells the model the guide may be a flattened table, to pair a date *only* with the event sharing its row/line, and to **OMIT a date it can't confidently pair** — "a missing event is recoverable, a wrong date is not." Strictly more careful; can't add noise.

2. **Same-line pairing gate** (`_date_title_same_line`, applied in both add paths of `recover_camp_guide_events`). A flattened table keeps each row on its **own line** even when columns lose alignment, so requiring a distinctive title token to *share a line* with the date is far stronger than the windowed check. It is deliberately conservative:
   - `True` (token shares the date's line) → trust the pairing.
   - `False` (date present, never on a token's line) → flattened-table mis-alignment → **drop** (Water Day stamped on Carnival's row).
   - `None` (generic title, no distinctive token — e.g. "First Day of Camp"; or date absent) → **never drops** (protects real-but-generic rows).

**Kill switch / ramp:** `CAMP_GUIDE_V2` read at call time → a Render flip takes effect on the next scan, no redeploy. Off = today's behavior exactly.

**Honest caveat:** the same-line assumption *must be confirmed against real flattened guides first.* If a camp's extractor puts the date on one line and its event on the next, same-line would over-drop. That's what the instrument below is for — **do not flip the flag until the dump confirms the line structure.** If a camp flattens date-and-event onto separate lines, the V2 gate for that camp shifts to a nearest-date check instead (note it in the matrix).

---

## 3. The instrument — `/admin/camp-format-dump/<email>` (read-only, added this change)

We can't fix what we can't see. This route is the format microscope. Over the existing `camp-guide-debug` it adds: reads link **or** attachment guides; **dumps the full flattened text the parser actually sees**; per special shows the windowed verdict, the V2 same-line verdict, and the exact guide lines the date + each title token land on; and flags which specials V2 *would* drop.

```
/admin/camp-format-dump/<email>?key=...&sender=ramapo        # auto-pick newest (prefers 'guide')
/admin/camp-format-dump/<email>?key=...&gmail_id=<id>&full=1 # dump entire guide
```

One Gmail fetch + the linked-guide fetch + one model call. No DB writes, no send. Works on **any** sender, so the same instrument covers every camp and school. (Requires a live deploy to reach users' OAuth tokens — it's a read-only, admin-gated diagnostic, same class as the existing `camp-augment-test` / `camp-guide-debug`.)

---

## 4. The test matrix — run before June 29

For each camp/program/school the families actually receive, run the pipeline end-to-end and record the format + result. Candidate set (confirm per account; pull each account's detected-camp domains):

| Program | User(s) | Expected format to probe |
|---|---|---|
| Ramapo | alixgrosbard | linked PDF + **table** (known-broken; the Water Day anchor — the only camp with a verified-correct date to check the fix against) |
| Spring Lake Day Camp | heather soffer | TBD — dump first |
| Hampton Country Day (Southampton) | neha ruch, allison rothbart | TBD — dump first |
| Ramaquois, Vega, Future Stars, Mohawk, Chess Max | (per detected domains) | whatever they send — attachment vs body vs portal |
| School senders (.com + .org) | all | newsletters, prose schedules |

Ramapo is only the *anchor* (we know its right answer); **every program above gets dumped from day one** — the microscope is read-only and free to run.

**Per program, run in order and log the verdict:**
1. `/admin/camp-recall-audit` — was the camp email ingested (not dropped)?
2. `/admin/camp-format-dump/<email>?sender=<camp>` — see the flattened text; check each special's `same_line` and `v2_would_drop`; confirm the line structure matches the same-line assumption.
3. `/admin/gap-report?user=<email>` — any silent drop?
4. (after the judge is render-wired, later) judge dry-run — does it SHOW the camp update?

**Pass bar per program:** every dated camp event comes out with the **right date**, attributed to the enrolled kid(s), nothing silently dropped. Any wrong/missing date = a format gap to close *now*, while there's slack.

**Decision gate (whole matrix, not just Ramapo):** dump *every* program above first. Flip `CAMP_GUIDE_V2=1` only once the same-line assumption is confirmed **across the matrix** — Ramapo is the correctness anchor, but a camp whose extractor splits date and event onto separate lines would over-drop under same-line, so each program must be eyeballed before the flip. Where a program violates same-line, switch that path to a nearest-date check before ramping. Flip for the founder account first, re-run the matrix, then ramp.

---

## 5. What's NOT done here (and deliberately so)
- **Not deployed, not flag-flipped.** Branch only; awaits founder go to deploy the read-only instrument.
- **Not the durable cure for tables.** The truly format-proof fix is *structure-preserving* extraction (keep the table rows intact from link_fetcher onward) so pairing never has to be reconstructed. V2 is the safe, gated, testable step that closes the live bug now; structure-preservation is the follow-on once the matrix shows where flattening actually breaks.
- **Not a Render-wiring change.** The judge stays render-inert; this is purely the read path into camp content.
