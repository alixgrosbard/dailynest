# One-Shot Digest Experiment (2026-08-14)

## What this tests

The founder's quality bar, verbatim: *"someone going into Claude, asking it
to review their Gmail account and telling them what is important about their
kids. Claude would spit out something beautiful and accurate. That is the
quality we need every single day."*

The extraction pipeline has grown to dozens of modules (smart_scanner tiers,
a ~9,500-line parser prompt, judgment layer, dedup, folds, filters). This
experiment is the honest prototype of the alternative: **one Claude call**
over the user's raw email window, with a rule block under 60 lines, produces
the whole briefing. The brevity IS the experiment — if the short prompt can't
match the pipeline without growing back into a rule swamp, that's the
finding.

Everything lives in `oneshot_digest.py` plus one admin endpoint. Admin-only,
no customer-facing surface, no scheduler wiring, no DB writes.

## How to run it (once the API spend cap is raised)

The Anthropic API is hard-capped as of 2026-08-14 — every call fails until
the founder raises the limit. Once raised, run against the founder's own
account:

```
https://dailynest.io/admin/oneshot-preview?key=$ADMIN_KEY&user=alixgrosbard@gmail.com&days=7&render=1&compare=1
```

The Gmail + Claude work runs **off the web worker** (2026-08-14). The first
hit returns a wait page (`render=1`) or `{status: started, run_id, poll}`
(JSON) so `/health` keeps answering. The wait page refreshes itself. A
second click while a run is in flight reuses the same job — it does not
stack Claude calls. `&unsafe_sync=1` is the old blocking path; do not use
it on the live site.

- `render=1` — the one-shot result rendered through the REAL v2 digest
  template (same renderer as production), returned as an HTML page with a
  collapsible debug header. Drop it to get raw JSON instead.
- `compare=1` — side-by-side against what the current pipeline actually
  **stored** (`pending_events` / `action_items` created in the same window,
  dismissed rows excluded). This is the cheap comparator, labeled as such in
  the output — it is NOT a fresh pipeline extraction run, so it reflects the
  pipeline's full persist path including its filters and dedup.
- `days=N` — window width, 1–30 (default 7).

Cost per run: one Sonnet call over up to 120 emails × ~2,500 chars —
roughly 75–100k input tokens, ~$0.30–0.50 on `claude-sonnet-4-6`.

Remember: deploys are manual. This must be deployed before the URL works.

## What "wins" would justify migrating to one-shot architecture

1. **Capture parity on the graded set.** On the weekly-number graded
   accounts (`weekly_number.CONSENTED_ACCOUNTS`), the one-shot catches the
   same real kid items the graders marked as ideal — nothing a parent would
   miss. `only_in_pipeline` containing real items is a one-shot miss;
   containing junk is a one-shot win.
2. **Zero junk.** No marketing, receipts, adult/civic content, or duplicate
   rows in the one-shot output — the classes the pipeline needed dedicated
   modules (civic_content, membership_org_filter, judgment layer) to fight.
3. **Subjective quality.** The founder reads both renders blind and prefers
   the one-shot's titles, attribution, and summary. This is the bar the
   quote sets and no metric substitutes for it.

If all three hold across a few weeks of windows on 2–3 consenting accounts,
the pipeline's extraction stage is a candidate for replacement by one call
plus a thin persist/dedup layer (dismissal memory, hidden footer, and the
render path all stay — they are product surface, not extraction).

## Known limits

- **Context window vs. initial scans.** A 7-day window at 120 emails fits in
  one call. The signup initial scan (30 days, up to ~480 emails) does not —
  that path would need chunk-and-merge (N window-slices, one merge call).
  Future work, deliberately out of scope for the prototype.
- **The stored-rows comparator is asymmetric.** Stored rows reflect weeks of
  accumulated pipeline behavior (user dismissals excluded, hidden items
  excluded); the fairest read is on `only_in_*` lists, not raw counts. If a
  cleaner comparison is needed, run the full pipeline extraction on the same
  window by hand and diff.
- **No memory.** The one-shot has no dismissal history, no learned patterns,
  no sender bindings. Some of what those systems do (don't re-show what mom
  dismissed) is persist-layer work a one-shot architecture would keep.
- **Body trimming at ~2,500 chars** can cut the tail of a very long
  newsletter PDF. The pipeline's PDF/ics/docx extraction still runs (it's in
  `gmail_client._get_email_details`), so attachments are seen, just capped.
