# Execution briefs — digest fix sprint, 2026-07-29

For Claude Sonnet/Opus executor sessions. Each brief is sized for ONE
session. Read before starting ANY brief:
docs/handoffs/HANDOFF_2026-07-28_EVENING.md (rules R1-R11 bind you),
docs/handoffs/MISTAKES_LEDGER_2026-07-28.md (the failure pattern you are
assumed to repeat until proven otherwise), docs/reviews/PLAN_V2_2026-07-29.md
(the governing plan, including its round-2 amendments).

NON-NEGOTIABLES FOR EVERY BRIEF
- Verify every file:line anchor in this doc before editing — other sessions
  move code daily. If an anchor is stale, grep for the quoted code.
- SHARED CHECKOUT: commit ONLY your brief's files, locally, on the current
  branch. NEVER git stash / reset / tree-wide checkout. You do NOT push;
  the hub session integrates and pushes via scripts/safe_push.sh.
- Done = the named acceptance ARTIFACT (a rendered digest, a measured
  count, an alert that fired, a diff shown), never green tests alone.
  Green tests are necessary, never sufficient (ledger M1/M2).
- Run the FULL test suite before your final commit; report the number.
- Prod flag state is unknowable locally (R10). Do not claim "X is on in
  prod" from code defaults.
- No new scanner tiers/filters/guards (moratorium). Every brief here
  removes or records behavior; if you find yourself adding a rule, stop.
- Log to the Notion Production Log AND tick/add the Roadmap row when your
  change reaches main (two-database rule) — coordinate with the hub since
  the hub pushes.

THE GOAL, so you can make judgment calls: honest recall on the founder
inbox is ~30%; the exit bar is 95% sustained. September's winnable game is
precision, honest dates, no silent losses, and converting misses into
captures. Wrong item > missing item is the trade rule: when in doubt,
abstain.

---

## B1 — Newest-first initial scan  [NO GREENLIGHT NEEDED — start first]

WHY: an ad signup's FIRST digest is built from the OLDEST 400 of ~600
fetched messages; the newest ~200 (this week's actionable mail) are
dropped. The preview already does it right, so preview and first digest
contradict each other — the paid first impression is the stale one.

WHERE: main.py:4444 (run_initial_scan_for_user → scanner.scan(720));
smart_scanner.py:2319 (is_catch_up branch), :2325 (fetch_limit=600),
:2346 (messages[-400:] keeps the OLDEST slice); the correct behavior
already exists on the preview path: smart_scanner.py:480-506
(prefer_newest=True).

CHANGE: pass prefer_newest=True through the initial-scan path (expected
to be a one-argument change at the scan() call; trace the parameter all
the way down and confirm no other caller of scan(hours_back>24) wants
oldest-first). Do NOT touch MAX_FETCH or the daily-scan path (B4 owns
measurement of the cap).

TESTS: unit test pinning that a >24h initial scan keeps the NEWEST slice
when the fetch cap binds; regression test that the daily (24h) scan path
is byte-identical.

ACCEPTANCE ARTIFACT: for one real (or fixture) inbox with >600 messages
in 30 days, show before/after: the newest message date that survives the
slice. Before: ~week-old. After: today. Include in your report.

## B2 — Delete the six "or Family" parser-prompt contradictions
[BLOCKED: founder greenlight required (parser prompt, R9). Build nothing
until the hub confirms the greenlight is on record.]

WHY: the parser prompt states the correct rule once (child = the specific
kid, or omit when genuinely unknowable) and contradicts it six times in
schema examples ("child": "Child's name or Family"). This is the root of
the largest measured attribution class (wrong/catch-all Family labels).

WHERE (verify each): claude_parser.py:6154 ("or Family if uncertain"),
:6265, :6282, :6295, :6304 (schema examples), :6356 ('"Jack" or "Lucie"
or "Family"'). The correct rule lives at :6182-6196 — read it first; your
deletions must leave it the ONLY instruction.

CHANGE: delete/replace the six contradictions so every example models the
correct rule. Deletion only — do NOT add new instructions (moratorium).

TESTS: prompt-content guard test asserting the banned pattern
('"child": "Child\'s name or Family"' and 'or "Family"') appears ZERO
times in the assembled prompt.

ACCEPTANCE ARTIFACT (R2): before/after RENDERED digests for the founder
household + 2 friendlies (hub runs the renders with admin access):
ambiguous items go BLANK, known-kid items keep their kid. The sim is NOT
acceptance for this; the render is.

## B3 — No-digest watchdog on the existing sweep
[NO GREENLIGHT — founder-facing alert email only]

WHY: when a household's digest silently stops, nobody is told. Five
accounts are already dark. digest_jobs records every attempt; nothing
watches it.

WHERE: the EXISTING dailynest-watchdog cron (render.yaml:219) hits
/admin/watchdog/sweep every 10 minutes — find the sweep handler in
web_server.py and ADD a check to it; do NOT create a new cron or service.
Households' expected send time: users.digest schedule fields + timezone
(scheduler.py builds jobs from them — mirror its computation; per-user
timezones, remember partner-role members don't have their own digest,
see digest_qa.py:610-633 for the household-aware pattern).

CHANGE: each sweep, for each active household compute "expected send
time today in their timezone"; if now > expected + 30min AND digest_jobs
has no success row for today, alert NOTIFY_EMAIL via the existing
notifications.py path. DEDUP: at most ONE alert per household per day
(use digest_quality_events kind='digest_missed_alert' as the dedup
marker — no new table). Fail-soft everywhere; the sweep must never block.

TESTS: expected-time computation across timezones (the M3 lesson: pin to
the renderer's clock pattern, not date.today()); alert fires on a
missing-send fixture; dedup holds on the second sweep; partner-role
member does not false-alarm.

ACCEPTANCE ARTIFACT: a forced test alert email received (hub can trigger
with a fixture household), plus the sweep's JSON showing the check ran
for all households.

## B4 — Capture-log honesty: record the emails that vanish
[NO GREENLIGHT — no schema change; new verdict VALUES in an existing table]

WHY: emails die in the metadata loop and the body-fetch loop with a bare
`continue` — no record anywhere. And when a scan's listing exceeds the
fetch cap, the overflow count is a stdout print. The scoreboard and any
gap report are blind to both. This replaces the deferred "intake census"
(PLAN_V2 round-2 amendment A) at near-zero risk.

WHERE: capture_log table database.py:3004 (gmail_id, verdict, tier,
reason — everything needed already exists); writers db.log_capture
:13322 / log_captures_batch :13336; scanner flush _flush_capture_log
(smart_scanner.py:311-316, staging dict :1364); the bare continues in
the metadata loop ~:2353-2360 and body-fetch loop ~:2554-2566 (verify —
these anchors are from a 2026-07-28 review); the truncation print
~:2337.

CHANGE: (a) on metadata-fetch failure, write verdict='metadata_failed'
with the gmail_id + exception class in reason; (b) same for body-fetch →
'body_failed'; (c) when the listing overshoots the fetch cap, write ONE
summary row per scan: verdict='list_truncated', reason='listed=N
fetched=M' (do NOT write a row per unfetched ID — volume); (d) surface
the per-scan listed/fetched/failed counts in the scan's summary dict so
the nightly QA email can carry them later. Fail-soft: a capture_log
write failure must never affect the scan.

TESTS: each new verdict written on its fixture; scan outcome unchanged
when the log write raises; truncation row carries both counts.

ACCEPTANCE ARTIFACT: run one real scan (hub, off-hours) and show the
capture_log rows: zero silent losses — every listed-window loss has a
row or is counted in the truncation row.

## B5 — Honest-copy corrections  [BLOCKED: founder copy approval]
Prepare the DIFF now; ship after approval.

WHY: the digest closes with completeness claims 30% recall falsifies
("Nothing falling through." digest_sender.py:333, "All accounted for."
:334, "We've got you covered." :325); public pages promise it outright
(templates/landing.html:1185 "Nothing missed.", :1217 "Nothing slips",
templates/for_parents.html:10,14, templates/faq.html:31,82); Drip 8
claims learning ("gets smarter" drip_emails.py:622, "learns" :628) —
banned by founder decision, no guard test covers it.

CHANGE: (a) replace DAILY_DIGEST_CLOSERS' completeness claims with
coverage-honest, calm alternatives (voice: BRAND.md — calm capable
friend, no exclamation, no em-dashes); (b) fix the four public pages;
(c) delete/replace the two drip lines; (d) ADD the guard test: grep gate
banning "nothing missed|nothing slips|all caught up|falling through|
gets smarter|we learn" (case-insensitive) in customer-facing files —
extend tests/test_banned_copy_guard.py, note in a comment that the gate
is advisory until Render deploys gate on CI (F1).

DELIVERABLE FOR APPROVAL: a single before/after table of every changed
string, sent to the founder BEFORE any commit. Her approval is the gate.

ACCEPTANCE ARTIFACT: post-approval, a rendered digest showing a new
closer + the guard test green.

## B6 — Grader/parser text parity (T3)  [NO GREENLIGHT to BUILD;
runs happen under the off-hours protocol only]

WHY: the sim's grader reads body[:6000] head-only (sim_september.py:490)
while the parser reads 12000 head+tail (claude_parser.py:3624,
:7070-7090; up to 24-30k for camp). The grader names fewer ideal items →
recall inflates; parser-recovered late events get mis-graded EXTRA_ITEM.
Every published number carries this until fixed.

CHANGE: the grader receives EXACTLY the post-compaction text the parser
consumed (refactor the compaction into a shared helper both call — do
not duplicate the algorithm); add per-email truncated flag to the grade
entry; the grader must not score a truncated email OK without noting it.
Log both text lengths in the report.

TESTS: long-body fixture where the parser recovers a late event is NOT
graded MISSED_EVENT; truncated flag set correctly; grader text ==
parser text byte-for-byte on fixtures.

ACCEPTANCE ARTIFACT: one off-hours founder-inbox sim run (hub schedules
it; NEVER deploy during the run, R5) showing the new report fields;
publish the number beside the old one, no softening. Expect it to move —
in either direction. That movement IS the finding.

## B7 — Churn-interim data repairs  [BLOCKED: needs ADMIN_KEY session +
founder execute-approval per repair class]

Not a build brief — an operations run for a session the founder gives
the admin key. In order: (1) work the spot-check repair queue
(/admin/qa/findings, oldest first, verify each fix on the user's
rendered digest, then &repaired=<fingerprint>); (2) title-date
contradiction cleanup (#269: 19 rows, 9 accounts — locate the built
/admin/title-date-correct endpoint or rebuild per handoff §5 item 4;
DRY-RUN first, show the founder the diff, execute only on her yes);
(3) /admin/reattribute-all dry-run with current rules; show diff; her
yes; execute. Every mutation: dry-run → founder sees diff → execute →
verify on rendered digest → Production Log row.

## B8 — September content-class audit against last September's real emails
[NO GREENLIGHT to build the audit; any resulting parser-prompt fixes need
founder greenlight like B2 did; runs happen under the off-hours protocol]

WHY (founder direction 2026-07-29): September has SPECIFIC email classes a
parent cannot afford to miss. We must verify each against last September's
real corpus BEFORE this September, not discover gaps live.

THE FOUNDER'S CHECKLIST — for each class, answer: do we capture it, do we
extract it fully, does it render correctly, with a real example from the
Sept-2025 corpus as the receipt:
1. BEGINNING-OF-SCHOOL emails: "welcome back", teacher assignment ("her
   teacher is X"), classroom/room, supply lists. These also FEED the
   per-kid memory (kid_profiles.current_teacher — verify the signal is
   actually written).
2. PHASE-IN SCHEDULES: staggered starts, half-days by group/age, multi-day
   ramp calendars (the ECFS Pre-K phase-in class exists — verify it
   generalizes beyond the one school it was built for).
3. HOLIDAYS / DAYS OFF: school closures, early dismissals, professional
   development days, religious holidays — a no-school day is a schedule
   change a working parent plans around; verify they render as such, not
   as generic events.
4. ACTIVITY SIGN-UPS + SEASON STARTS: "baseball league starts Sep X,
   location/time", "ballet starts Oct X, Mondays 3:30pm" — the sign-up
   deadline (action) AND the season start (event) AND the recurring slot
   must all extract.
5. FIRST CLASS/SESSION OF EVERY PROGRAM: always mark it explicitly ("First
   ballet class") — parents plan differently for a first day. Check
   whether the parser/renderer distinguishes first occurrences at all.

METHOD: use the existing September sim corpus (sim_september.py fetches
the real Sept-2025 archive per user). Build a classifier pass that tags
each corpus email with the classes above (founder + 2-3 friendliest
inboxes), then compare what the CURRENT pipeline extracted vs what the
class demands. Output: a per-class scorecard (captured / extracted-fully /
rendered-right / FAILED, with real email examples), committed as
docs/qa/SEPTEMBER_CLASS_AUDIT_2026-08.md. That doc drives the Phase-2
recall fixes — evidence first, fixes second (moratorium: prompt/extraction
improvements, not new tiers).

ACCEPTANCE ARTIFACT: the scorecard doc, every claim carrying a real
corpus-email example, plus the top-5 gap list ranked by parent pain.

---

## Sequencing for parallel sessions (2-3 max, one shared checkout)

Session 1: B1 then B4 (same files — smart_scanner/main; serial in one
session avoids collisions).
Session 2: B3 (web_server sweep + tests; no overlap with session 1).
Session 3: B6 (sim_september + claude_parser compaction helper; touches
claude_parser — coordinate with B2's owner; B2 is blocked on greenlight
anyway, so B6 goes first).
B5 diff prep can ride in any session's downtime (templates + drip_emails
+ digest_sender closers — NOT while another session edits
digest_sender.py).
The hub integrates, pushes (safe_push, outside blackouts 06:30-08:30
AM/PM ET), verifies /health, and owns all Notion logging.

## What this buys, honestly

These briefs do NOT reach 95%. They make the number honest (B6), stop
the silent losses (B1/B4), make absence loud (B3), and stop the product
lying (B5) — the floor September stands on. The 95% route continues per
PLAN_V2: capture-log evidence steers the recall work, the lab track
informs October's thread-level wrap, and the four clean ≥95% weeks land
in the fall. Interim churn protection for existing users is B7 plus the
already-live repair queue.
