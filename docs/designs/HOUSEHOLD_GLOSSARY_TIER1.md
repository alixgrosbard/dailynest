# Household Glossary, Tier 1: Anchor Documents + Explicit Facts

Founder-approved direction 2026-07-27. Spec written before build, gates on
paper first, same discipline as the date resolver. Architect review required
before any code.

## The insight this implements

The engine reads every email cold, as if it were the first from that school.
A household inbox is actually an accumulating body of knowledge, and certain
emails are written to BE the reference: the camp welcome packet, the
teacher's first-week note, the class roster, the phase-in schedule. A parent
keeps that email and returns to it all year. The engine should do the same:
recognize anchor documents, extract the explicit facts they state, and come
back to them when a later email is ambiguous.

Founder's canonical cases:
- Lucie's pre-K phase-in schedule (could state classroom + teacher; those
  facts should be usable the NEXT DAY, not after weeks of accumulation).
- The one camp email "at the beginning with everything in one place," the
  critical place to return to when the engine is unsure.
- Room 202 (Becky): prior emails established it as Millie's classroom; a
  later bare "Room 202" message should resolve to Millie instead of blank.

## Two evidence tiers, two speeds (the founder's correction, keep it)

- TIER 1 (this spec): EXPLICIT facts. An email directly states a mapping
  ("Lucie is in Room 204 with Ms. Rivera", a roster listing Jack in Blue
  Group). One clear statement suffices, exactly as it would for a human.
  Usable on the next day's scan via the existing nightly-aggregation
  cadence (same rhythm as sender_kid_bindings).
- TIER 2 (October flagship, separate spec): STATISTICAL co-occurrence
  ("Room 202 keeps appearing in emails that also name Millie"). Needs
  vote-count thresholds and a longer shadow. Only September deliverable
  for Tier 2 is silent co-occurrence logging.

The confidence bar differs by EVIDENCE TYPE, not by calendar date.

## What Tier 1 stores

New table `household_facts` (inline migration, house pattern):
- household_id, kid_name (canonical), term (normalized), term_type
  (classroom | teacher | group | bus | division | program | roster_name),
- evidence_email_id + evidence_span (the QUOTED sentence that stated it;
  no span, no fact — same grounding principle as the date gate),
- epoch (school year, e.g. "2026-27"; camp facts get "summer-2026"),
- status (active | demoted), created_at, confirmed_by_parent_at (nullable).

Anchor documents: a lightweight `is_anchor` marking on the processed email
(or capture_log) rather than a new store. Anchor signals: sender is a
teacher/class-parent/school/camp org, start-of-season timing, subject
patterns (welcome, roster, phase-in, "everything you need", first day),
and fact density (an email yielding 3+ explicit facts is an anchor by
behavior regardless of subject). Anchors are retained from pruning and are
the first place a future "when unsure, re-read" pass looks.

## How facts are used (ALL gates hard, none optional)

1. FILL-BLANK-ONLY. The glossary may only fill an attribution the parser
   left blank. It never overrides a kid the email names, and never narrows
   a school-wide/multi-kid item to one child.
2. CURRENT-EPOCH-ONLY. A fact is consulted only inside its school year.
   Epoch boundary (Aug 15) walls off last year's rooms and teachers. Camp
   epochs end Sep 1. No fact crosses its wall, ever.
3. DEMOTE-ON-CONTRADICTION. One sighting of the same term tied to a
   different kid demotes the fact to status=demoted permanently (parent
   can re-confirm it on the learning page; re-confirmation is the only
   path back).
4. VISIBLE AND CORRECTABLE. Facts render on the existing
   /settings/learning page pattern ("What DailyNest has learned"): plain
   language, one line per fact, evidence quote shown, one-tap correct or
   remove. A parent correction is ground truth and immediately wins.
5. MEASURED SEPARATELY. Every glossary-filled attribution carries a
   breadcrumb (_glossary_filled=true + fact id). The scoreboard reports
   inferred-pill accuracy as its own number; it can never hide inside the
   overall attribution score.
6. SHADOW-FIRST. Phase A logs facts and logs what it WOULD have filled,
   fills nothing (flag GLOSSARY_ENABLED default OFF; shadow logging always
   safe). Phase B fills blanks for the 5-friendly allowlist after the
   shadow shows correct would-have-filled decisions on real inboxes.
   Phase C fleet, only on green friendlies + founder go.

## Extraction mechanics (small, reuses what exists)

Fact extraction rides the EXISTING parse call: the parser prompt gains a
compact instruction to emit `household_facts` (term, term_type, kid,
quoted evidence sentence) when an email explicitly states a mapping. No
second AI pass, no new pipeline. The nightly aggregator job (same cron
family as sender-bindings) validates spans (the quoted sentence must exist
in the stored email body verbatim), normalizes terms, applies epoch, and
writes household_facts. Injection: the parse prompt gains a "what we know
about this family" block, capped small (top N facts by term relevance to
the email text), current epoch only.

## Explicitly out of scope for Tier 1

- Statistical inference (Tier 2, October).
- Re-reading full anchor documents at parse time (v2; anchors are marked
  and retained now so v2 has its corpus).
- Any use of facts to SUPPRESS or re-route emails. Facts only ever add
  attribution or title context, never remove content.
- Cross-household pooling of any kind. Facts are per-household, full stop.

## Why this is not Radar

Nothing is replaced. The parser, scanner, renderer, and dedup are
untouched except one prompt block in and one blank-fill after. With an
empty glossary the pipeline is byte-identical to today. Kill switch is one
env var. The playbook rule (rebuilds must beat live on real data before
cutover) is not triggered because there is no cutover.

## Timeline

- Now: architect review of this spec, then build Phase A (extraction +
  logging + learning-page rows), dark.
- Aug (early): shadow on founder + friendlies; camp anchors are live data.
- Aug 15: epoch boundary logic in place before school welcome emails land.
- Late Aug: Phase B fill-blanks for friendlies during phase-in season if
  shadow is green. Fleet on founder go.
- October: Tier 2 spec (statistical), fed by September co-occurrence logs.

## Acceptance (Phase A cannot advance without these)

- A synthetic phase-in email yields a classroom+teacher fact with a
  verbatim span, visible on the learning page.
- A fact whose quoted span does not appear in the source is REJECTED.
- A school-wide item is never narrowed by any fact (test pinned).
- An email naming a kid is never overridden (test pinned).
- Contradiction demotes and stays demoted (test pinned).
- Epoch wall: a "2025-26" fact is never consulted for a "2026-27" email
  (test pinned).
- Flag off: byte-identical pipeline (test pinned).
