# Camp reading — open issues & to-do (2026-06-03)

Camp link-fetch (`CAMP_LINK_FETCH_ENABLED`) went live today. Test sends + customer
digests surfaced a cluster of camp problems. Founder: "take another holistic look
at the logic." This is the running list.

## Confirmed symptoms (across 3 accounts)

1. **Packer Camp — items lose the camp label.** (danielle.alexandra.aaron@gmail.com)
   "Bring: Lunch in an insulated lunchbox" / "Bring: Medications, EpiPens, inhalers"
   rendered as orphan rows tagged only to the kid (Mila), with NO "Packer Summer
   Camp" context. The item carries `source_sender`/`source_subject_full` = Packer,
   but the row renderer never uses them; brings only get camp context by nesting
   under a same-day event, and no camp event was extracted to nest under.
   → Fix options: (a) render-fallback — show the source org on orphan bring/action
   rows; (b) structural — emit a "Packer Camp — First Day" event so brings nest.
   [Founder: "handle this later."]

2. **Ramapo (Alix) — only ONE session extracted; theme days + 2nd kid missing.**
   Test send showed ONLY "Lucie · Ramapo Camp starts (Jun 29) — Flex 6 session"
   (+1 more in overflow). The guide PDF WAS fetched (that's where "Flex 6" comes
   from — the per-kid session list at the bottom), so link-fetch worked. But the
   parser UNDER-EXTRACTED the 14.8K guide: it grabbed one session line and missed
   ALL 10 theme days (Jul 2–Aug 20, the July ones are inside the 60-day window so
   they SHOULD show) and the packing list. Completeness gap on a long guide.

3. **Ramapo (Alix) — both kids registered, only Lucie labeled.** Jack is also
   registered for Ramapo; the guide lists both kids' sessions, but only Lucie's
   was extracted/attributed. The camp item must cover BOTH kids.

4. **Ramapo (Rachel) — NOTHING about Ramapo appeared at all.** (rachel.senio@gmail.com)
   Worst case: no camp content surfaced. Likely causes to confirm: her Ramapo
   email was already in `processed_emails` (scanned before the flag → re-scan
   skips it), or the link-fetch didn't trigger, or extraction produced nothing.

## Suspected root causes (to verify)

- **Already-processed dedup:** camp emails scanned BEFORE the flag flip are in
  `processed_emails` → re-scans skip them → guide never link-fetched. Affects every
  existing customer whose camp guide already arrived. Recovery = forced re-scan /
  re-process (forward-to-self is the manual workaround).
- **Extraction completeness:** does the long camp guide (appended to the body)
  trigger the exhaustive newsletter pass (`_looks_like_newsletter`: 5+ Month-Day
  phrases + >2000 chars)? Camp date formats ("WEEK 1 June 29 … July 2", doubled
  words, "Thursday, July 2nd") may not match the date-phrase counter → exhaustive
  pass skipped → parser samples one date.
- **Multi-kid sessions:** per-kid session lists in one guide → need to extract +
  attribute an event PER registered kid.
- **Source labeling:** render-layer fallback to show source org on orphan items.

## ROOT-CAUSE AUDIT RESULTS (5-agent holistic audit, 20 root causes)

**Smoking gun (theme days vanish): middle-truncation.** `_format_emails_for_prompt`
(claude_parser.py:2688) cuts any body >12k to head(40%)+"[middle truncated]"+tail(60%).
The camp guide is ~16k; the theme-day + packing lists sit in the MIDDLE → deleted
before the parser sees them. Only the tail (per-kid session list) survived → that's
why "Ramapo Camp starts Jun 29 / Flex 6" came through and theme days didn't.
→ **FIXED (not deployed):** camp-augmented bodies (carry "--- LINKED CAMP CONTENT ---")
kept whole up to a 30k camp cap. `max_camp_body_length=30000`. test_camp_body_not_truncated.py (3 tests). Deterministic, only affects bodies with the marker.

**Rachel "nothing": already-processed + aged out.** A camp guide scanned BEFORE the
flag flip is marked processed; the next scan's 24h Gmail window no longer returns it,
so it's never re-fetched with camp content (smart_scanner _fetch_email_metadata 24h
window). Hits every existing customer whose guide already arrived. → needs an OPS
BACKFILL (re-fetch camp-sender emails once with the flag on), not just code.

**Jack missing: camp→kid matcher bails on multi-kid.** `_match_camp` returns a kid only
when EXACTLY ONE kid matches the camp; when BOTH kids are registered for the same camp
it rejects → no per-kid event. → split into one event per registered kid.

**Packer no label: source attribution not carried onto augmented content.** The
"--- LINKED CAMP CONTENT ---" block doesn't update source_sender/subject, and the row
renderer never uses them. → render fallback on orphan brings + carry source metadata.

**Secondary:** `_looks_like_newsletter` date-regex doesn't count camp formats ("WEEK 1
June 29…July 2", "Thursday July 2nd") so the exhaustive chunked pass never fires;
augment exceptions swallowed to stdout (silent failures).

## RANKED FIX PLAN
Deterministic + testable (can ship after TDD): (1) **middle-truncation [DONE]**;
(2) camp→kid multi-kid split (attribution_rules._match_camp); (3) newsletter-gate +
camp-gate regex for camp date formats; (4) orphan-bring source label (digest_sender);
(5) dedup before fetch + structured logging of augment failures.
Needs LIVE parser run (no local API key): per-kid CHILD-ENUMERATION prompt rule,
camp-format worked example in the newsletter prompt, source-metadata extraction.
OPS BACKFILL (recovers existing customers incl. Rachel): one-time re-fetch + re-parse
of camp-sender emails already in processed_emails, with the flag on.

## Build progress (2026-06-03, branch only, NOT deployed)
- **Truncation fix — DONE + wired + tested.** Camp-augmented bodies kept whole to 30k
  (claude_parser._format_emails_for_prompt + max_camp_body_length). test_camp_body_not_truncated.py.
- **Camp-date regex — VERIFIED NOT BROKEN (no fix).** Tested `_looks_like_newsletter` on the
  real guide: 35 Month-Day hits → fires True. The audit's "regex misses camp formats" was wrong;
  did NOT add a fix that isn't needed.
- **Don't-flood / day-vs-sleepaway display — LOGIC BUILT + tested, NOT wired.**
  `DigestSender._v2_defer_day_camp_flood(events, camp_types, today)`: DAY camp far-future events
  capped per camp (nearest N shown, rest DEFERRED to the recoverable "+N more" timeline — never
  dropped); SLEEPAWAY never capped (few dates, lead time); non-camp untouched. Keyed on the kid's
  `programs` {name,type}. test_camp_flood_deferral.py (5 tests). Wiring into the all-users render
  (build camp_types from children.programs → call on coming_up → fold deferred into overflow) is
  the reviewed, ship-gated step.

## Still to do (sequenced)
1. **Confirm extraction on the real guide** — re-process the Ramapo guide (forward-to-self or ops
   backfill) so it re-augments with the flag+truncation fix; verify theme days now flow. (Foundation
   gate before wiring the display window.)
2. Wire the don't-flood window into the render (after #1 confirms dates flow).
3. Multi-kid per-session events (Jack) — parser CHILD-ENUMERATION; needs live parser run.
4. Ops backfill — re-process camp guides already in processed_emails (recovers Rachel + all).
5. Packer source-label on orphan brings [founder: later].

## Status
Audit done; truncation fix wired+tested; don't-flood logic built+tested (unwired). Sequenced above. The 30-day-window / day-vs-sleepaway idea = a DISPLAY/scoping layer
on top of extraction (extraction is the actual miss); camp-TYPE is captured but not yet
wired to date behavior. Nothing deploys without founder "ship it".
