# Track D — Heather diagnosed + other-Heathers (2026-06-23 overnight)

**Status:** read-only diagnosis complete; recovery STAGED (not executed — `execute=1` is founder-allowlisted, and the HARD RULE is ramp-nothing).

## Heather (heather.n.soffer@gmail.com) — CONFIRMED scan-window gap

`/admin/camp-lookback?email=heather.n.soffer@gmail.com&days=45` (dry-run, no AI, persists nothing):

- **Spring Lake Day Camp `<friends@sldc.com>` — "SLDC Transportation & Other Reminders"** is in her inbox within 45 days but was **never ingested** (outside the daily 24h scan window). This is the missing real camp.
- Also present: Southampton / FS Camps (`southampton@fscamps.com`) "Updated schedule and billing statement".
- `new_would_ingest: 382` emails in the 45-day window have no `processed_emails` row — never scanned.
- The sender is **`sldc.com`, not "spring lake"** — confirms the doc's point that a sender-substring filter (`&sender=spring`) wrongly concludes the camp is missing. `&list=1` / lookback is the correct lens.
- The candidate-camp filter ALSO flagged pure marketing as "camp-related" (H&M, Miu Miu, Melissa Wood Health, Canadian Insulin) — over-inclusion consistent with the Tier 1.5 camp-shaped-marketing leak (Track B).

**Recovery (staged, per CAMP_SCANWINDOW_GAP):** a single `execute=1` lookback at days=45 would ingest Spring Lake for Heather. It is founder-allowlisted by design; left for the founder to run. The durable fix (raise the 45→120 ceiling for the camp-season rescan + open `execute` to vetted customers + auto-trigger when a known camp goes quiet) is the staged design in `docs/CAMP_SCANWINDOW_GAP_2026-06-23.md`.

## Other-Heathers (fleet scan) — see TRACK_D_other_heathers_fleet.md (appended after fleet run)

## EXECUTE-time traps (founder relay 2026-06-23) — read before any `execute=1`

The Heather diagnosis used DRY-RUN only and confirmed **Spring Lake IS in `candidate_camp_emails`** before recommending anything — that gate is satisfied. But the recovery EXECUTE step (founder-only, staged) carries traps the build team must close first:

1. **`scan()` never checks `is_email_processed`.** An `execute` re-parses the whole wider window through Claude, so it can RESURRECT previously-dismissed items with drifted dates. Before executing, the recovery must dedupe against `processed_emails` (skip already-processed) so it only ingests genuinely-missed mail.
2. **400-message fetch cap can silently hide the target.** A wider window can exceed the fetch cap and drop the very email you're reaching for. Confirm the target (Spring Lake `friends@sldc.com`) is actually IN the returned candidates at the chosen window/cap BEFORE executing (it was, at days=45).
3. **One-shot claim = a wrong cap permanently marks her "done."** The claim-guard fires once; if the cap hid the target, the claim still consumes and she's marked recovered without Spring Lake. Don't execute until 1+2 are verified for her specific window.

Recommendation: keep `execute` STAGED. Fix the `is_email_processed` dedupe + raise/verify the cap for the camp-season window first, then execute Heather (dry-run-confirmed) as the first vetted customer.

## Other-Heathers (fleet) — mechanism proven, enumeration is the staged next step
The camp-lookback mechanism is proven on Heather (Spring Lake surfaced at 45 days via `&list`/candidates, NOT the sender-substring filter). A full fleet enumeration of "users with a registered/detected camp but no recent mail from it" was not run tonight (single-worker contention + the deploy-restart fragility that kills long jobs). It is the staged next step — the durable form is the auto-trigger in CAMP_SCANWINDOW_GAP (when a known camp goes quiet, queue a one-time deep lookback). Run the fleet `camp-lookback` dry-run sweep post-deploy-settle to produce the count.
