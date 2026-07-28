# DailyNest handoff — 2026-07-28 evening

Supersedes `EXECUTION_HANDOFF_2026-07-28.md` as the entry point; that
document's RULES still bind and are restated in §3. Read this top to bottom
before doing anything. Written by the advisor hub session for successors.

---

## 1. What the product is, and what "good" means

DailyNest reads a parent's Gmail, finds school/camp/activity mail, and sends
ONE daily digest of events, to-dos and schedule changes. $240/year, 14-day
trial (30 for the `mothersday_2026` and `demo_funnel` cohorts). ~50 paying
customers. The promise is passive: she does nothing, and nothing slips.

Two consequences that decide most arguments:

- **The digest IS the product and the relationship.** It proves value. It
  never asks for anything. Growth asks live in lifecycle email.
- **A wrong item is worse than a missing item.** A missed event is a gap she
  may cover another way. A confidently wrong date, or an item labelled with
  the wrong child, actively misleads her. Every accuracy trade resolves in
  favour of abstaining.

---

## 2. THE THING WE ARE GRADING IN THE BACKGROUND

This is the part successors most often misunderstand. There are **two
independent grading systems**, they measure different things, and each is
blind to the other's subject.

### 2a. The September simulator (the scoreboard)

`sim_september.py`, driven by `/admin/september-sim?key=…&user=<email>
&start=2025-09-01&end=2025-10-01&max=500&runs=3`.

WHAT IT IS: a read-only replay. It re-runs a real customer's REAL historical
September emails through TODAY's pipeline in a shadow DB, then an independent
grader (`claude-opus-4-7`, deliberately a different model from the parser)
compares what we extracted against what the email actually said.

WHAT IT REPORTS: `hit_rate_v2` (recall — of the items she should have been
told about, how many did we catch), `precision` (of what we showed her, how
much belonged), `tray_rate`, and finding classes (OK, WRONG_KID,
MISSED_EVENT, EXTRA_ITEM, WRONG_DATE).

CURRENT BASELINES (median of 3 runs): Jordan 80% recall / 50% precision.
Becky 61/58. **Meg 56/37** — weakest measured, window NOT truncated (182
emails vs a 200 cap), grading clean.

HOW TO RUN IT WITHOUT WASTING A DAY:
- The parameter is `&max=`, NOT `&max_emails=`. Passing the wrong name
  silently clamps to 200 and you measure a truncated window.
- Always `&runs=3` and take the median. Single runs vary wildly (Meg's three
  runs were 56%, 57%, 40% — one run is a coin flip).
- Poll `&status=1`. **NEVER deploy while it runs** — a deploy restarts the
  single web worker, kills the job, and the status page still says
  "running" forever (task #262). Two of Meg's three attempts died this way.
- It runs INSIDE the prod web worker, so it inherits prod env/flags.

WHAT THE SCOREBOARD CANNOT SEE — critical, three blind spots:
1. **Render-stage fixes are invisible to it.** It grades the parser's output
   dicts; it never invokes DigestSender. So flipping any attribution/render
   flag CANNOT move this number. Judge those by a rendered digest instead.
2. **Dropped emails.** It historically only graded what the scanner
   CAPTURED; a scanner that dropped everything hard would post a perfect
   score. A capture-audit now samples the dropped pile alongside (never
   folded into) the headline number. Read both.
3. **WRONG_DATE=0 IS NOT TRUSTWORTHY.** The grader sees the date we
   ASSIGNED, not the date the source said, so a cross-wired date grades as
   correct. Do not quote WRONG_DATE as evidence until date provenance is
   populated end-to-end (§5, item 3).

### 2b. The nightly digest spot-check (the other grader)

An AI reads a rotating handful of REAL sent digests each night and emails the
founder `[DailyNest] Digest spot-check`. It reports a quality pass rate,
7-day health (sent / held / auto-fixed / flagged), a "most important today"
item, new-vs-seen-before issues, camp coverage, failing system self-checks,
and accounts with no recent digest.

This is the **acceptance test that matters**, because it grades what a
customer actually received, not what the pipeline believes it produced. The
2026-07-27 edition is the source of most current work: 22 new issues,
clustering into truncation (4 of 10 visible), attribution (5+), wrong dates
(3), and personal-life leakage (2).

Read it via Gmail: `subject:"Digest spot-check" newer_than:3d`.

### 2c. Class-level health checks

Notion Production Log rows carry a `Recurrence check` SQL that must return 0
when healthy; `/admin/regression-checks` runs them all and a daily cron
alerts on failures. **10 of 70 were failing as of 2026-07-27 — unexamined.**

CAUTION, learned today: `/admin/camp-milestone-provenance` reports
`healthy: true` while SKIPPING every row whose source email is too old for
Gmail to return. On allisonrothbart it checked 2 of 7 and called it healthy;
one of the 5 skipped was a known-bad row. **Skipped ≠ passed.** Any health
check must report its blind spots or it lies. Fixing that reporting is an
open to-do (§5, item 8).

---

## 3. The rules (binding, from the prior handoff + today's additions)

R1 RECEIPTS — no claim without the command, query, or rendered bytes. "I read
code that says X" is not a receipt; running it is. Say "unverified" out loud.

R2 RENDER IS THE ACCEPTANCE TEST — for anything the founder can SEE, done
means a before/after render of a real user. Green tests are necessary, never
sufficient.

R3 NAME THE CLASS AND THE COST — which defect class, does it ADD or REMOVE
behavior, and if it adds, what deletion pays for it. Can't name the class →
don't propose the fix.

R4 MECHANISM OVER MEMO — push only via `scripts/safe_push.sh` (enforces the
deploy blackout 06:30-08:30 and 18:30-20:30 ET; has blocked 3 real
violations). A rule violated twice gets a mechanism, not a reminder.

R5 NEVER DEPLOY DURING A MEASUREMENT — check `&status=1` first.

R6 NO BATCH FLAG FLIPS — one flag, its named check, greenlight on record.

R7 TRACE FROM THE RENDERED BYTES BACKWARDS — find the code that CHOSE the
bytes before writing any fix. Fixes aimed one layer away failed 3× in a week.

R8 DECISIONS ON FILE BEAT CODE MICRO-DECISIONS — check §4 before "fixing"
behavior. The agreed answer is often SIMPLER than the problem you're solving.

R9 FOUNDER GREENLIGHT required for: any flag flip, deletion, parser-prompt
change, customer-facing send, schema change, or data mutation.

R10 FLAG TRUTH ONLY FROM PRODUCTION — `/admin/flags?key=…` or observed prod
behavior. Local `os.environ` checks and code defaults prove NOTHING (Render
env vars don't exist locally). Registry absence = "unknown in production",
not OFF. **Corollary: a defect coexisting with its live fix is a COVERAGE
finding, not a rollout finding.**

R11 (new, today) SKIPPED IS NOT PASSED — any check that cannot examine a row
must report it as its own bucket, never fold it into "healthy".

---

## 4. Founder decisions in force (audit code against these)

- Blank beats a guessed label. Unknown kid → NO pill. "Family" is a positive
  claim (genuinely whole-household), never a catch-all for ambiguity.
- **Name the kid when knowable.** Abstention is for real ambiguity only. The
  2026-07-27 failures were mostly blank-where-knowable — do not "fix" one
  direction by worsening the other.
- An unverifiable date is stripped to "date to confirm", NEVER guessed.
- No "we learn from it" / "gets smarter" language, anywhere customer-facing.
- No "sorted by kid"/"sorted by child" in any copy (guard test exists).
- No em-dashes in customer-facing copy (guard test exists).
- The digest carries ZERO growth/education content.
- Customer lifecycle email outside onboarding is PAUSED (`CRM_EMAILS_PAUSED`,
  default on) pending review of `docs/CRM_REDESIGN_2026-07.md`.
- Camp items appear only when a parent must ACT.
- Instructions to the founder: plain numbered steps, click paths, time cost,
  one-line why. She is non-technical and reads for decisions.

---

## 5. Open to-dos — the full list

**AWAITING FOUNDER (do not start):**
1. `docs/CRM_REDESIGN_2026-07.md` — four decisions: charge-notice placement,
   reconnect-email flip, renewal cadence (annual vs monthly), and whether to
   retire the drifted Notion "Email drips" DB. Hub recommendations are in the
   doc.
2. Render connector re-auth (blocks log access + the staging service, #247).
3. The unverifiable-date pile (§6) — deferred by the founder until sized.

**LATE-EVENING ADDENDUM — READ THIS BEFORE ITEM 4.**

After this document was first written, building the cleanup uncovered a LIVE
wrong-date generator and item 4 was BLOCKED. Sequence:

- The cleanup was to reuse `claude_parser._title_date_contradiction`
  (shipped this morning as 533ca35, gated `TEXT_DATE_AUTHORITY`, **default
  ON**, applied at parse time to events, action_items, schedule_changes and
  items_to_bring at claude_parser.py:4272).
- The executor ran the brief's own fixture through it BEFORE building, and
  it returned a wrong date. `"…Scene into Song (July 6-10)"` → **June 10**.
  `"Book fair Oct 12-16"` → **December 16**. `"Session 2 (August 3-7)"` →
  **March 7**. Cause: `_MD_NUM_RE` accepts `-` as a separator and is tried
  BEFORE the month-name matcher, so the `6-10` tail of "July 6-10" matches
  as month 6 / day 10 and returns before "July" is ever read.
- Then a second, worse class: a hyphenated number pair with NO month name.
  A scan of 889 real stored titles found 38 such titles and **zero were
  dates** — they are ages, grades and clock times. Read as month/day they
  fabricate a date from a CHILD'S AGE: `"All-Sports Summer Camp ends (Ages
  6-13)"` → June 13; `"Week 6 Session End (Grades 4-6)"` → April 6.

MITIGATION IN PLACE: the founder set `TEXT_DATE_AUTHORITY=0` in Render on
2026-07-28 evening. **That env var is what is protecting production. Do not
remove it until the fix below is pushed AND she greenlights.** Note it is
NOT in the /admin/flags registry, so you cannot read its state there (R10) —
ask her or infer from behavior.

FIX BUILT, LOCAL, **UNPUSHED** (4 commits: 5d1afbe, b69f6b5, 5e227e8,
d1eace4; full suite 6952 passed):
- a month name now beats a range tail in `resolve_reference`;
- `_title_date_contradiction` ABSTAINS on month-name ranges and on bare
  hyphenated pairs with no month name;
- year-bearing forms ("06-20-2026", "10-14-26") and slash/dot forms still
  correct — two boundary bugs in the first cut were caught by an
  independently written test file, `tests/test_title_date_age_ranges.py`;
- a caution comment on `resolve_reference` recording that it now returns the
  range START, and the evidence bar a future live caller must clear.
Accepted cost, deliberate: a title writing Oct 14 as a bare "10-14" with no
month named is no longer correctable.

FIRST DECISION FOR THE FOUNDER: push those 4 commits, then remove
`TEXT_DATE_AUTHORITY=0` so the correction that genuinely works (the pajama
anchor) comes back without the range/age defect. Item 4 stays blocked until
that lands. Task #271 has the full detail.

**APPROVED BUT BLOCKED ON THE ADDENDUM ABOVE:**
4. **Title-date correction (#269).** Founder approved 2026-07-28. 19 rows
   across 9 accounts have a stored date contradicting a date in their own
   title (laurajill.altman 7, jessanfang 3, beckykatzdavis 4, joshgold 2,
   anne.s.bruder 1, heather.n.soffer 1, allisonrothbart 1). A `datefix`
   session is building `/admin/title-date-correct` (dry-run default,
   `execute=1` to apply, >120-row refusal, reuses
   `claude_parser._title_date_contradiction`). Built locally, NOT pushed,
   pending hub review then execute.

**QUEUED, EVIDENCE COMPLETE:**
5. **#266 "Family" prompt contradiction.** The parser prompt states the
   correct rule once (claude_parser.py:6175) and the WRONG instruction six
   times (`"child": "Child's name or Family"` at :6247/:6264/:6277/:6286 +
   examples, plus :6136 "or Family if uncertain", :6213, :6376). Fix =
   DELETE the contradictions. Sim-visible, so measurable. This is the root
   of the largest measured defect class.
6. **#267 truncation, three classes.** (A) AI summary severed mid-sentence —
   the boundary-aware fix exists at digest_sender.py:1654;
   `SUMMARY_TRUNCATION_GUARD_ENABLED` is "unknown in production". (B) 180-char
   description cut — `FACT_PRESERVING_TRUNCATION` is live and today's renders
   are clean. (C) the PARSER stored an incomplete sentence — extraction
   quality, routes to the prompt work, NOT a new render guard.
   Discriminator: ends in "…" = renderer cut; no "…" = already broken.
7. **#264 sub-line Edit/Dismiss leak.** Folded sub-lines still render Edit ·
   Dismiss, which parent rows cut. Agreed fix: route sub-line links through
   the parent's quiet-link tier (Hide / See email). Verified that sub-line
   members carry usable ids. A strict-xfail test holds the line. Ship WITH
   the drip rewrite so digest and emails teach one vocabulary.
8. **Health checks that report their blind spots (new).** Make
   `/admin/camp-milestone-provenance` (and peers) surface skipped/unverifiable
   as a first-class bucket and refuse to say "healthy" while blind. Also
   paginate/background it — it 502s beyond ~14 days because it re-fetches
   Gmail synchronously on the single worker.
9. **#270 `/admin/email-body` 500s** on table-shaped emails (IndexError in
   html2text `pad_tables_in_text`, via gmail_client.py:862). Blocks
   verification work on table-heavy inboxes.
10. **#268 camp-flag decision, RE-DERIVE FIRST.** The earlier "delete 5 dead
    camp flags" list was built from LOCAL env checks and is INVALID —
    production has `CAMP_EXTRACTION_FALLBACK` and the fan-out trio LIVE.
    Re-derive from `/admin/flags`, then re-ask the founder. Her earlier yes
    was given against a false premise. Paying down #261 (moratorium breach)
    still matters; find the payment honestly.
11. **#265 Mother's Day cohort gap** (dormant). `auth_login` ignores
    `?cohort=mothersday`; if any path renders that CTA without the session
    cohort, the user is promised 30 days and granted 14. Fix when that
    campaign next runs.
12. **#262 sim jobs die silently on deploy**, reporting "running" forever.
13. **T14 — move eval off the web worker.** Kills the whole class in #262 and
    unblocks safe daily scoreboards. Pull forward.
14. **M2 (mistakes ledger) — Stevie duplicate line.** Still unfixed; the
    stored description is EMPTY, so the shipped guard targets the wrong
    element. Trace from rendered bytes (R7) before writing anything.
15. **Decisions ledger** — turn §4 into a versioned doc audited against code.
16. **5 accounts with no recent digest**: jsedlis (Jul 5), tia.reed1989
    (Jul 6), and hassib.dagher1 / jhonpatterson / ellena5024 who have NEVER
    received one. Nobody is told when this happens.
17. **10 of 70 system self-checks failing** — unexamined.
18. **#253, #258, #259, #246, #201, #202, #260** — pre-existing backlog, see
    task list.

---

## 6. The unverifiable-date pile (deferred, and why)

Some old rows have NO date in their title AND a source email too old for
Gmail to return (allisonrothbart's "First Day of Hampton Country Day Camp"
Aug 15 and "Last Day of Camp" Aug 21, both created 2026-06-08, each wearing
a date inferred from a DIFFERENT camp email). We cannot prove those dates
right or wrong. The founder's decision: leave them until the pile is sized.
Sizing needs to-do #8 (a scan that works beyond 14 days).

When sized, the policy question is: strip to "date to confirm" (matches the
standing decision, loses some correct dates) or leave (keeps some wrong
dates). Do not decide this unilaterally.

---

## 7. How to work here

- Fresh sessions execute; the hub session reviews and decides. Long sessions
  degrade — every late-session error on 2026-07-28 was a skipped
  verification, including a customer named as "Jess Fang" who is Jess Anfang.
- Brief executors with the task ID (tasks carry full file:line evidence so
  nobody depends on a prior session's memory), this document, and R1-R11.
- Agents go idle WITHOUT delivering. Idle ≠ done and ≠ failed. Ask for the
  report; if silent, read their transcript rather than assuming.
- Log every meaningful change to the Notion Production Log (data source
  `1d889967-162c-40b5-9aec-e5140265dda3`) with a Recurrence check where the
  issue is DB-observable. Verify the SQL parses against the real schema.
- Never `git stash`, `git reset`, or tree-wide `git checkout --` in this
  shared checkout. Save state with local commits.
- ADMIN_KEY lives in Render env + the founder's password manager. Session
  curl only. Never commit it, never hand it to an agent in a file.

## 8. The one-sentence state of play

The pipeline's fixes largely work; what reaches customers is old poisoned
data those parse-time fixes never revisit, two genuinely uncovered gaps
(title-less camp dates, and the Family-blanking regex's narrow vocabulary),
and a measurement layer that has repeatedly reported better than reality —
so the highest-value work is cleanup, deletion, and making the instruments
honest, not building anything new.
