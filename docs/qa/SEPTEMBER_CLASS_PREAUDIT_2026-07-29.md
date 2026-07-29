# September content-class PRE-audit — code-level, 2026-07-29 (brief B8, deliverable 1)

Scope: the five September email classes from the founder's checklist
(docs/execution/SONNET_BRIEFS_2026-07-29.md, B8). This is the CODE-LEVEL
pass — what exists, file:line, and the likely gap — done before any corpus
run. The corpus-backed scorecard (deliverable 2's harness output) lands
separately as docs/qa/SEPTEMBER_CLASS_AUDIT_2026-08.md once the hub runs it
with ADMIN_KEY. Every claim below is from reading the code on this branch
(overnight/judge-shipready @ 3f597ad); nothing here is a prod observation
(R10) and nothing here proposes a new tier/filter (moratorium — these are
findings, not fixes).

Line anchors verified 2026-07-29 on this branch. Other sessions move code
daily — grep the quoted code if an anchor is stale.

---

## Class 1 — Beginning-of-school / teacher-assignment emails

WHAT EXISTS

- Extraction schema: `kid_profile_signals` in the parser prompt
  (claude_parser.py:6319-6328) with `child / school / teacher / grade /
  classroom / activities / source_email_num`.
- Prompt rules: "KID PROFILE SIGNAL rules" (claude_parser.py:6654-6666).
  Explicitly covers the newsletter-signature case ("Sincerely, Mrs. Shugar —
  1st Grade Teacher" → emit teacher+grade).
- THE WRITER, traced end-to-end (the brief's specific question — signals ARE
  written, on two paths):
  - Scheduled digest path: main.py:4007-4023 iterates
    `parsed_data['kid_profile_signals']` → `db.update_kid_profile(...)`.
  - Initial-scan path: main.py:4589-4603, same loop.
  - DB write: database.py:11583 `update_kid_profile` — writes
    `current_teacher` at database.py:11659 (update) and :11687 (insert), with
    multi-kid fan-out (:11608-11623) and canonical-name dedup (:11627).
- Readers: claude_parser.py:8367-8388 (learned teacher names feed sender→kid
  attribution), web_server.py:3197-3198 (kid timeline header). Supply lists
  ride the generic `items_to_bring` array (claude_parser.py:6300-6308).

LIKELY GAPS

- **GAP 1a (the big one): the "your child's teacher is X" phrasing never
  writes.** Both persist loops SKIP signals whose child is
  family/unknown/both/blank (main.py:4009, main.py:4591). The NO-FABRICATION
  rule (claude_parser.py:6182-6192) — correctly — forbids the parser from
  naming a kid the email doesn't name, so a teacher-assignment email that
  says "your child's teacher is Ms. Chen" (the MOST common September
  phrasing; these are mail-merged and rarely name the kid in the body) emits
  `child: "Unknown"` → the signal is silently discarded → `current_teacher`
  is never written. Even a single-kid family hits this: the no-fabrication
  rule explicitly bans inferring the only kid (claude_parser.py:6185-6187).
  The write path exists but is likely dead for exactly the email class that
  matters in September. Corpus run must measure: of Sept-2025
  teacher-assignment emails, how many named the kid in the body?
- GAP 1b: no beginning-of-school-specific prompt rule (rules 2i/2j cover
  invitations/reminders; nothing models "welcome back" packets). Whether
  supply lists reliably become `items_to_bring` rows is unmeasured.
- GAP 1c: instrument blindness — sim_september.py collects ONLY events +
  actions (sim_september.py:799-800); `kid_profile_signals` extraction has
  never been graded by anything. The B8 harness fixes this.

## Class 2 — Phase-in schedules (staggered starts, half-days by group)

WHAT EXISTS

- Rule 7 "extract every dated bullet" (claude_parser.py:6118-6125) + the
  worked six-bullet example (:6168-6178).
- Rule 7b GROUP-SPLIT EVENTS (claude_parser.py:6134-6167): "Group A on
  Thursday, Group B on Monday" → one event per group with the group label in
  the title. This is the closest thing to phase-in-by-group modeling, and it
  is generic (colors/letters/sections/reading groups), not ECFS-specific.
- The "ECFS Pre-K handling" the brief asks about is NOT an extraction rule —
  it is the grade-mismatch guard's sibling rescue (grade_utils.py:851-886,
  2026-07-18 Lucie incident): a phase-in item grade-tagged onto the wrong
  sibling is REATTRIBUTED to the sibling whose grade matches instead of
  being hidden. `_ENTRY_LEVEL_TOKENS` (grade_utils.py:200) rescues
  pre-k/kindergarten/nursery unconditionally; digit grades need same-school
  proof (:863-870, Samantha R. anchor). Kill switch
  `GRADE_SIBLING_RESCUE_ENABLED` (:203-208).

DOES IT GENERALIZE?

- Partially. The rescue generalizes across schools (nothing ECFS-specific in
  the code path), BUT the entry-token set is closed: NYC `3K`/`4K`/`UPK`
  program names are deliberately excluded from grade normalization
  (grade_utils.py:503-519 — 3K registers as -2, and negative ints normalize
  to None at :~165-175). Net effect: preschool-only families are fail-open
  (guard never activates — safe), but a mixed family (3K kid + graded
  sibling) getting a "3K Phase-In Week" title gets NO rescue if the item is
  mis-attributed to the graded sibling — though it also won't be
  grade-hidden unless the title names a normalizable grade. Risk is
  mis-attribution surviving, not hiding.
- **GAP 2a: extraction of the ramp itself is unverified.** Phase-in
  schedules commonly arrive as HTML TABLES (day × group × time grid).
  Rule 7 models bulleted lists; whether html2text renders a grid into
  something the model extracts per-day (and with the right per-day TIMES —
  each ramp day often has a different pickup time) has no fixture and no
  corpus receipt. #270's nested-table crash class shows tables are already a
  known weak seam.
- GAP 2b: nothing represents the ramp as ONE coherent "phase-in schedule";
  each day is an island event. Acceptable if all days extract; silently
  lossy if only some do (parent sees day 1 and 3, misses day 2 — worse than
  missing all, because it reads as complete).

## Class 3 — Holidays / PD days / closures

WHAT EXISTS

- A dedicated `schedule_changes` array with `type:
  half_day/early_dismissal/closure/delay/other` (claude_parser.py:6289-6298)
  and prompt guideline 3 "Flag any schedule changes prominently"
  (claude_parser.py:6710).
- Render: red-flag block at the TOP of the digest, today+future with NO
  upper date bound (digest_sender.py:12606-12619 bucketing,
  :16812 `_v2_render_schedule_changes_block`), persisted durably as
  pending_events rows with `memory_type='schedule_change'`
  (digest_sender.py:16826) so they re-surface on later days.
- Schedule changes are the protected item class: the hide-guard treats a
  filtered schedule change as near-cardinal (claude_parser.py:661-692), and
  they were added to lookback coverage 2026-07-17 (claude_parser.py:4419).

LIKELY GAP

- **GAP 3a: which array a closure lands in is model discretion — and the
  prompt's own worked example pushes closures into EVENTS.** Rule 7's
  six-bullet example (claude_parser.py:6168-6177) instructs extracting
  "Memorial Day, School Closed" as one of six EVENTS ("Do not skip
  closures"). No prompt rule says a no-school day/PD day/holiday closure
  MUST be a schedule_change. A closure extracted only as an event renders as
  a generic Coming Up row (60-day window, database.py:6518
  `get_week_ahead_events`) — visible, but without the red-flag treatment,
  the "affects pickup/dropoff" framing, or top placement a working parent
  plans around. The cross-dedup in `_v2_bucket_items` (B-11) only helps when
  the model emitted BOTH. Corpus question for the harness: of Sept-2025
  closure mentions, what fraction extracted as schedule_change vs
  event-only vs missed?
- GAP 3b: newsletter year-calendar dumps ("2025-26 calendar attached: ...
  Sep 25 Rosh Hashanah, no school...") — closures listed far ahead inside a
  long list compete with rule 7's extract-everything and the 60-day event
  window; behavior unmeasured.

## Class 4 — Activity sign-ups + season starts

WHAT EXISTS

- Sign-up deadline → action item with `deadline` + urgency rubric
  (claude_parser.py:6275-6287, rubric :6668-6705; "fall semester
  registration seen in the spring" is modeled at :6693).
- Season start → event; ACTION-EVENT LINKING via `related_event_title`
  (claude_parser.py:6278) ties "register by Fri" to "season starts Sep 9"
  when both come from one email.
- The activity itself → `entities` type=activity ("ongoing recurring
  practices/clubs/lessons", claude_parser.py:6389-6391) →
  `kid_profiles.current_activities` (database.py:11641-11665).

LIKELY GAPS

- **GAP 4a: the recurring slot is not modeled anywhere.** Rule 4
  (claude_parser.py:6110): recurring mentions produce ONE event for the next
  occurrence only. No recurrence field exists on the event schema or on
  `pending_events` (no recurrence column in database.py). "Ballet, Mondays
  3:30, starts Oct 6" yields an Oct 6 event; the Mondays-3:30 slot survives
  only if the model happens to put it in the description, and after Oct 6
  passes nothing regenerates the next occurrence. The parent's weekly
  planning fact is structurally droppable. (Fixing this is a data-model
  decision, not a prompt tweak — flagging for the architect, not building.)
- GAP 4b: the camp date-mining guards treat "registration/enrollment" dates
  as excluded money-vocabulary (claude_parser.py:1450-1453, :1871,
  `_CAMP_FEE_RE` :2446-2450). The prompt also routes sports/arts CAMPS to
  activity_type='camp' (:6245, :6251). A September "fall soccer clinic —
  register by 9/5" that classifies as camp could have its deadline touched
  by camp-specific suppression paths. Needs a corpus receipt before calling
  it real — the guards are scoped to camp milestone-mining, not the main
  action-item path, so this may be a non-gap.
- GAP 4c: nothing enforces or measures the THREE-part completeness the
  founder's checklist demands (deadline action AND start event AND slot)
  from a single email. `related_event_title` is optional and unmeasured.
  The harness scores each part separately.

## Class 5 — First class/session of every program

WHAT EXISTS

- `memory_type='milestone'` on events (claude_parser.py:6365-6371) names
  "first day of kindergarten" and "first time on a sports team" — so the
  parser CAN mark first occurrences when the email frames them.
- Camps only: explicit first-day title MINTING — "First Day of Camp -
  {name}" (claude_parser.py:1589-1604, :917), plus verified known-camp first
  days that override extraction (claude_parser.py:2183-2233).

LIKELY GAP

- **GAP 5a: milestone status changes storage, not the digest.** memory_type
  is persisted (digest_sender.py:3096-3120) and feeds the kid timeline and
  camp subject-lead tiering (digest_sender.py:5294, :5324), but a milestone
  event's digest ROW renders identically to a durable one — no "First ballet
  class" marking, no badge. And the title-minting that guarantees "First Day
  of Camp" phrasing exists ONLY on the camp path; no equivalent for school-
  year programs. So: does ANY code distinguish first occurrences? Yes —
  camps (title level) and the milestone flag (storage level). Does the
  parent SEE "first" marked for ballet/baseball? Only if the source email's
  own wording said "first" and the model kept it in the title. Unmeasured.
- GAP 5b: nothing infers "this Oct 6 event IS the first session" from
  "season starts Oct 6" when the email doesn't use the word "first" —
  that's an understanding-leap feature (Phase 2 shadow track), not a prompt
  patch.

---

## Top-5 gaps ranked by parent pain

1. **GAP 1a — teacher assignments never write to memory** for the dominant
   "your child's teacher is X" phrasing (write-gate at main.py:4009/:4591 ×
   no-fabrication rule). Fully silent loss of the moat feature (pillar 3) at
   the exact moment of year it fires; also degrades attribution for the rest
   of the year (claude_parser.py:8367 reads what never got written).
2. **GAP 3a — closures render as generic events at model discretion.** The
   red-flag surface exists and is durable, but the prompt's own worked
   example routes closures to events. A no-school day is the single
   highest-stakes planning item for a working parent; it shows up, but not
   as the schedule alarm the product built for it.
3. **GAP 4a — the recurring slot is structurally unmodeled.** "Mondays
   3:30pm" has no schema home; survives only as incidental description text.
   Every activity email in September carries one.
4. **GAP 2a — phase-in grids are format-fragile and fixture-free.** Partial
   extraction of a ramp (2 of 4 days) reads as complete to the parent —
   a wrong-picture failure, worse than absence. No test covers a day×group×
   time table through html2text.
5. **GAP 5a — first-session marking is camp-only.** Lowest acute pain (the
   event itself still shows), but it's the checklist item the founder called
   out explicitly, and the milestone machinery already exists — the gap is
   rendering + non-camp title minting.

Special-case flags for the architect (per B8's "no new special cases"):
- The camp-only first-day minting (class 5) and the closed
  `_ENTRY_LEVEL_TOKENS` set (class 2) are both existing per-domain special
  cases whose generalization the checklist implicitly asks for. Generalizing
  either is prompt/data-model work needing founder greenlight (R9), not a
  harness-session edit.

## What the corpus run must answer (harness, deliverable 2)

Per class, on the founder + 2-3 friendliest Sept-2025 inboxes: how many
emails carry the class (AI tag pass); of those, captured vs dropped by the
scanner; of captured, did the pipeline extract what the class demands
(teacher signal that would actually WRITE, all ramp dates, closure as
schedule_change vs event-only, deadline+start+slot triple, first-session
marking); with real subject-line receipts for every FAILED row. Output:
docs/qa/SEPTEMBER_CLASS_AUDIT_2026-08.md.
