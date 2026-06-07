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
- 2026-06-07: **S1a DONE** (commit f3b02d7) — PDF-fetch retry (3 attempts/backoff) +
  structured status {text,parts,errored,empty} + `pdf_extraction_failed`/`pdf_no_text`
  flags on the email dict + the existing "[Gmail] PDF extraction failed" log line for
  observability. 10 TDD tests, senior-reviewed (no blockers). This is the core fix for
  the recap silent-loss: transient large-attachment fetch failures no longer silently
  lose a newsletter, and when one does fail we now have a signal + a log.
  - **Honest caveat:** whether Sarah's 6/5 failure was transient (retry now fixes it) or
    a deeper consistent issue is unverified without prod logs. Evidence favors fetch-
    failure (the parser emitted ZERO PDF-derived content, not even partial), so the retry
    should catch it; the new log line will confirm on the next occurrence.
- 2026-06-07: **S1b DEFERRED** (new task) — a bounded cross-window retry queue for
  pdf-failed emails. Rationale for deferring: the scan has NO is_email_processed skip
  gate, so it already re-fetches every in-window email on every scan — a same-day
  transient failure is already retried. The only residual gap is a failure that persists
  the entire day until the email ages out of the 24h window. Narrow; lower priority than
  S2. Design noted in the S1b task.
- 2026-06-07: starting **S2** (general completeness pass) — the higher-leverage fix the
  founder emphasized ("can it be more general").
- 2026-06-07: **S2 DONE** (committed below) — generalized the events-only newsletter
  second-pass into a completeness pass that recovers EVERY dated event AND every
  actionable instruction, with relative-date resolution ("Monday" -> 2026-06-08), gated
  on a broadened `_looks_like_multi_item` (date-dense OR instruction-dense). Replaces the
  Sarah-Shugar-class miss (dropped the two Monday to-dos). Senior-reviewed; applied 3
  fixes from the review:
  * **Critical:** the verifier (`verify_extractions`) re-checks resolved dates against
    `body[:6000]` and would have dropped nearly every recovered item (the resolved date
    isn't verbatim in the body). Added `completeness_pass` to the same skip-the-truncated-
    -date-check path as `newsletter_pass` (keeps the proper-noun anti-hallucination guard).
  * **Precision:** require a concrete actionable verb (`_COMPLETENESS_STRONG_RE`) so chatty
    "please/remember" notes with nothing to do don't burn a Claude call.
  * **Dedup:** drop an action whose normalized task exactly equals an event title (the
    same thing emitted as both), conservatively.
  14 TDD tests; full suite 20 failed (baseline only) / 1815 passed — zero new failures.
  Deferred (non-blocking, from review): remove the now-superseded `_extract_newsletter_dates`
  /`_extract_dates_from_chunk` (still referenced by two tests incl. a baseline one).
- 2026-06-07: next — **S3** (prioritization/quality bar) so the recovered items lead and
  vague/optional ones compress.

## CHECKPOINT 1 (2026-06-07) — Sarah Shugar fully addressed
Both halves of the Sarah Shugar miss are fixed on this branch (S1a + S2), each TDD'd
and senior-reviewed, **zero new test failures, nothing deployed**. Branch pushed to
`origin/feature/digest-quality-A`.

S3–S5 remain. They each need a product/visual decision before I build, because they
trade off against the "never silently drop" bar and the digest's look — exactly the calls
that are yours, not mine:
- **S3 (quality bar):** the safe version is REORDER + COMPRESS (lead with dated+imperative,
  shrink vague/optional like "find a safe place for the math packet") — never drop. But
  "what counts as low-value" and how compressed it should look is a visual/product call.
  Decision needed: aggressiveness + whether compression is acceptable vs. just reordering.
- **S4 (event-vs-todo typing + attribution):** concrete correctness (e.g. "Fieldston Middle"
  tagged to all kids should be one kid). Lower product-risk; needs real fixtures. Good
  autonomous candidate if you want me to just go.
- **S5 (undated render + date guard):** build an undated-items surface in the v3 digest so a
  date-stripped item is visible (not dropped via the 3 droppers), THEN turn on the
  never-show-a-guessed-date guard. High value but touches the renderer (visual review) +
  persistence/query path.

Recommendation: let me take **S4** next autonomously (correctness, testable, low product-risk)
while you steer S3 and S5 when you're back.

## Post-checkpoint
- 2026-06-07: **DEPLOYED S1a + S2 to production** (founder go-ahead). Rebased onto latest
  main (a78142d), full suite clean (zero new failures), pushed -> live on 97f76b9, site
  healthy, Production Log entry filed. The completeness pass + PDF-fetch retry are now on
  for all users.
- 2026-06-07: **S4a DONE** (kid promotion / school routing) — `apply_school_routing` mirrors
  `apply_camp_routing`: routes a school-named item to the kid whose school it distinctively
  names, division-aware ("Fieldston Middle" -> Eddie, not the Fieldston Lower sibling),
  ALL-distinctive-tokens + len>=4 guards so it never false-matches, only overrides
  Family/Unknown (never clobbers a correct kid), and skips genuinely school-wide titles
  (is_all_school_title). 12 TDD tests; senior-reviewed — NO blockers, all mis-attribution
  vectors checked safe. Wired in the parser chain next to camp routing. On the branch (not
  yet deployed). Non-blocking follow-ups from review: (a) document "store the division in
  the school name"; (b) add school+camp routing to /admin/reattribute for retroactive fixes.
- 2026-06-07: **S4b DONE** (to-do -> event promotion). Founder direction: "we don't
  currently show to-dos, I want to prioritize important things as events" — confirmed the
  v2 digest renders events, not action items (NEEDS_YOU disabled), so extracted to-dos are
  invisible. New `todo_promotion.py`: an important (medium/high urgency) DATED to-do is
  surfaced as an event on its deadline date, deduped against existing events, carrying kid
  attribution + verifier-skip provenance. Wired after attribution routing; verifier
  protects `_promoted_from_todo` events (their resolved deadline isn't verbatim in the
  body). Senior-reviewed — no blockers; tightened the bar from "not low" to "medium/high"
  per the review to avoid flooding events with routine form to-dos. 9 TDD tests.
  **This makes the S2-recovered Monday to-dos (reusable bag, return the folder) actually
  appear** — they were being extracted but never shown. On the branch (not deployed).
  Knob to tune with founder: the medium/high importance bar (surface-more vs clutter-less).
- **S4 COMPLETE** (S4a kid-promotion + S4b to-do->event). DEPLOYED to prod (c6774a1).

## CHECKPOINT 2 (2026-06-07) — founder: "S4b, S3, S1b"
- **S4b tune** — loosened the promotion bar to surface broadly (promote dated to-dos unless
  explicitly low-urgency). Founder choice: surface-more.
- **S3 DONE** — within-day importance ordering (item_quality.py): days stay chronological,
  but within a day priority/must-do items lead and generic placeholder titles sink.
  Senior-reviewed, no blockers. 6 tests.
- **S1b DONE** — cross-window PDF-retry queue (pdf_retry_queue table + scanner hook). A
  newsletter whose PDF fails the whole scan is re-fetched on later scans (beyond the 24h
  window) until it succeeds (recovered + parsed, class_life restored) or hits a 3-attempt
  cap. Bounded (20 fetches/scan), idempotent, runs in the digest's background thread.
  Senior-reviewed, no blockers. 9 tests.
- S5 (undated render + date guard) remains — wants founder steer on the undated surface.
