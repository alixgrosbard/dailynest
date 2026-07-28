# Trace brief — why live fixes are not stopping their defect classes

For a fresh executor session. Read `docs/handoffs/EXECUTION_HANDOFF_2026-07-28.md`
first; rules R1 (receipts), R7 (trace from the rendered bytes backwards) and
R10 (flag truth only from production) govern everything here.

## The situation, in one paragraph

Production's `/admin/flags` shows the fixes for three defect classes are ON:
`FACT_PRESERVING_TRUNCATION` (truncation), the full attribution chain
`PROGRAM_PREFIX_ENABLED` → `BLANK_ATTRIBUTION_ENABLED` →
`UNKNOWN_PILLLESS_ENFORCED` (catch-all "Family" labels), and
`DATE_PROVENANCE_ENABLED` fleet-wide (fabricated dates). Yet all three
defect classes appeared in real customer digests dated 2026-07-27. For each
class, determine WHICH of exactly three explanations is true:

- **STALE ROW** — the bad row was created before the fix was active; the fix
  works but never re-touches stored data.
- **NARROW SCOPE** — the fix works but covers less than its description
  claims (a regex that doesn't match this shape, a cap that still cuts).
- **UNCOVERED PATH** — the text/date reaches the customer through a code
  path the fix never runs on.

The verdict per trace is one of those three words, with the receipt.

## Ground rules

- DIAGNOSE ONLY. No fixes, no flag changes, no data cleanup, no pushes.
  Each trace ends in a verdict + a proposed fix stated per R3 (class,
  add-or-delete, what deletion pays for an addition). The founder decides.
- Every claim carries its receipt: the command, the query output, or the
  rendered bytes. Anything unproven is labeled "unverified".
- Prod admin endpoints require ADMIN_KEY, supplied at launch by the hub or
  founder. Never commit it, never echo it into files.
- Start by fetching `/admin/flags?key=...` and paste the relevant entries
  into your report header (R10). All three fixes must show
  `effective: true` at trace time; if one doesn't, stop and report.

## The universal discriminator

For RENDER-stage fixes (traces B and C): re-render the SAME user TODAY via
`/admin/render-digest/<email>?key=...` (async: trigger, then poll with
`&poll=1`). If today's render is CORRECT, the Jul-27 defect predates the
fix being active → lean STALE ROW (confirm with the row's created_at). If
today's render is STILL WRONG with the flag effective, it is NARROW SCOPE
or UNCOVERED PATH → walk the code to say which.

For the PARSE-stage fix (trace A): re-rendering proves nothing; the strip
runs at extraction. Discriminate on the stored row's metadata and on
whether NEW rows (created while the flag was effective) still carry
unverifiable dates.

## Trace A — fabricated date with the date guard live

Anchor: user `jessanfang@gmail.com`, event
`e1c764c2-7542-4f4a-be24-712f41fac1ef`, title "Complete and return the
Return Travel Information form …", stored date **2026-08-15**, while the
title itself says closing day is **August 13**. Source email
`19f7cae43c59f498`. Found by `/admin/camp-milestone-provenance?user=all`
("date not grounded in source subject+body — strip_guessed_dates would
strip it").

1. Pull the stored row (`/admin/inspect-emails` for that user/sender, or
   the narrowest read-only surface available). Record: `created_at`,
   `date_authority` (expect NULL per mistakes-ledger M7 — confirm),
   `hidden_at`, source ids.
2. Answer: was this row created BEFORE or AFTER `DATE_PROVENANCE_ENABLED`
   was effective? Render env history isn't in git; if the set-date can't be
   established, bound it: count rows fleet-wide with milestone-shaped
   titles and ungrounded dates, split by created_at week. If ungrounded
   dates STOP appearing after some date, that's the flag's activation
   boundary. If they CONTINUE to now → the guard has a scope/path gap even
   for new parses; find where `strip_guessed_dates` is called and which
   mint path skipped it.
3. SECOND ANCHOR (founder-added): user `allisonrothbart@gmail.com`, the
   August camp cluster from the Jul-27 spot-check. Three sibling items from
   the same Hampton Country Day Camp stream: an **Aug 13** item telling
   Chloe and Daniel to pack pajamas for a dress-up day the item itself says
   is "Friday July 10th" (17 days in the PAST — mistakes-ledger M7's
   anchor; the title-date fix `533ca35` claims to catch exactly this
   shape, so verify whether this row predates it or escapes it), an
   **Aug 15** "First Day of Hampton Country Day Camp", and an **Aug 21**
   "Last Day of Camp". For each: pull the stored row, record
   `created_at` + `date_authority`, and answer whether the stored date is
   grounded in the source email (same predicate as anchor 1). The ledger
   M7 note says August "first day of camp" items whose titles name no date
   "still get arbitrary dates" — this cluster is the live test of that
   claim. (The Aug 21 item also has NO kid name while its siblings say
   Chloe · Daniel — note it, but that belongs to trace C's report, not
   this one.)
4. Quantify the stale pool: how many stored, future-dated, visible items
   fleet-wide carry a date the grounding predicate would strip? (The
   provenance endpoint checks 14 days; widen via its `days` param if
   supported, and report the 18 "unfetchable source" skips as their own
   bucket — unverifiable is a finding, not a pass.)
4. Verdict + proposal. If STALE ROW dominates: the proposal is a one-time
   guarded cleanup of stored ungrounded dates (dry-run counts first,
   founder approves execute; precedent: the fleet date-reconcile of
   2026-07). If NARROW/UNCOVERED: name the mint path and the smallest
   change, per R3.

## Trace B — truncation with the fact-preserving trim live

Anchor: user `anne.s.bruder@gmail.com`, digest of Jul 27, item rendering as
"Review UWS Flagship facility rules via the Parent Portal before the
first…" (ends in an ellipsis → renderer-cut, Class B per task #267).

1. Run the discriminator: re-render her today. Find the same item (it may
   have aged out; if so pick ANY current item of hers whose description
   ends in an ellipsis). Does the rendered line now preserve the trailing
   fact (the date/noun after "the first")?
2. If TODAY IS CORRECT: lean STALE… but for a render-stage fix "stale" is
   impossible on a re-render — a correct render today means the Jul-27
   digest predated the flag being set. Say so, and confirm no OTHER
   ellipsis-cut lines in today's renders drop a trailing fact (spot-check
   2-3 more users' renders).
3. If TODAY IS STILL CUT: locate the call site that produced this exact
   line. Candidates from task #267: `truncate_clean(_lead_text, 180)` at
   digest_sender.py:8465/8467 (the site `FACT_PRESERVING_TRUNCATION` is
   supposed to upgrade — verify the flag branch actually wraps BOTH :8465
   and :8467), sublines (no cap by design), schedule-change lines
   (`SCHEDULE_CHANGE_TRUNCATION_GUARD` is separately live). Reproduce the
   cut locally by calling the exact helper with the stored text and both
   flag states, and name NARROW SCOPE (260 still too short / fact-regex
   misses this shape) or UNCOVERED PATH (this line never goes through the
   upgraded helper).
4. While in there: `SUMMARY_TRUNCATION_GUARD_ENABLED` is NOT in the
   /admin/flags registry. The founder says it IS set in Render. Do not
   assert its state (R10); instead check behavior: does today's rendered
   summary/preheader for a user with a long summary end in a complete
   sentence? Report behavior, labeled as behavior.

## Trace C — catch-all "Family" with the attribution chain live

Anchors, both from the Jul-27 spot-check: `anne.s.bruder@gmail.com`,
Aug 20 event "Ramapo Green Out" labelled **Family** while every sibling
Ramapo item is Caroline's; and (ledger M1's anchor) `beckykatzdavis@gmail.com`
"Elite Chess & Sabre Fencing Summer Camp - Last Day", which the ledger says
was verified BLANK after commit 885f89a — the hub's local stub disagreed,
so this trace also settles that open contradiction.

1. Discriminator: re-render BOTH users today. For each anchor item record
   the pill actually rendered: a kid's name, "Family", or no pill.
2. Pull each stored row's `child` / `child_name` value.
3. Walk `_v2_resolve_pill` (digest_sender.py ~8187-8339) for each title
   WITH the production flag states, and say which branch fired. Key
   question for the Ramapo item: does `family_label_is_really_unsure`
   (attribution_rules.py:2904) demote "Ramapo Green Out"? Its single-kid-
   activity regex must match ("camp"-adjacent vocab) AND the whole-household
   regex must NOT. Show the regex evaluation on the actual title string —
   that is the receipt.
4. Classify: STALE ROW (stored 'Family' from a pre-fix parse, and the
   renderer honors stored values), NARROW SCOPE (the demotion regexes
   don't cover this shape — likely for holiday/community-shaped titles, by
   design per the red-team's claim-1(d)), or UNCOVERED PATH.
5. Separately note the founder-rule tension, do NOT fix it: "Green Out"
   is KNOWABLE as Caroline's from sibling items; the correct output is her
   name, not blank. Blank-vs-Family is trace C's question; named-vs-blank
   is task #266 + the sender-binding work. Keep them apart in the report.

## Report format (one page per trace)

VERDICT: STALE ROW / NARROW SCOPE / UNCOVERED PATH
RECEIPTS: the renders, rows, and regex evaluations that prove it
PROPOSED FIX: stated per R3 (class, add/delete, payment), awaiting greenlight
UNVERIFIED: anything you could not prove, stated plainly

No fix ships from this brief. The founder reads three verdicts and decides.
