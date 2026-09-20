# Postgres Migration Plan

**Status: REVIEWED AND APPROVED by the advisor hub, 2026-07-17. Phase 1 may begin.**

Verdict on the two open questions raised in §5:
- **`claude_calls` / `capture_log` retention:** real question (confirmed `capture_log` is
  actively written by the live scanner today, not dead Radar code — this isn't a legacy
  artifact). Decide it in parallel with Phase 1, don't let it block schema/tooling work.
  Advisor hub will bring this to Alix separately.
- **`households` (54) vs `users` (51) mismatch:** NOT benign. Traced it — 3 of the 4 orphan
  households have a `primary_user_id` pointing at a row that no longer exists in `users` at
  all, and 3 of those 4 still carry a live-looking `stripe_subscription_id`
  (`sub_1TYx5g...`, `sub_1TbmZD...`, `sub_1TmsIh...`, created May 25 / May 27 / June 23).
  This is the same class of bug as the Deepshikha incident (2026-07-15/16 fix in
  `billing.py:cancel_subscription_on_account_delete`) — these three predate that fix. Handed
  to Alix directly as an urgent action item (`docs/qa/NEEDS_FOUNDER.md`), not part of this
  migration's scope. The 4th orphan (`229de75f...`) is confirmed benign — a real active user
  (Karina Rousou) whose household was re-paired/merged, leaving a stale `stripe_subscription_id
  IS NULL` row behind. **Good general lesson for Phase 2's own orphan-scan (§2.2): this is a
  live example of exactly the SQLite-never-enforced-FK class of bug that scan is designed to
  catch — treat every orphan Phase 2 finds with this same level of scrutiny before assuming
  "probably benign."**

**Go-ahead for Phase 1:** proceed per §4 — Alembic, schema translation, connection pooling,
the upsert/date-function/timestamp translation work, Postgres-backed test path. Provisioning
the actual Postgres instance still needs a founder cost sign-off before it happens (per the
brief and per §5.4) — loop in the advisor hub when you're ready for that step, don't
provision silently. Phase 4's cutover flip remains gated on an explicit advisor-hub go-ahead,
unchanged from the brief.

**Phase 1 status as of 2026-07-17: underway, first slice verified working. Not complete —
see §5 for exactly what's done and §6 for the precise next step.** No Render Postgres has
been provisioned (still needs the cost sign-off above) — all verification so far is against
a local Postgres 16 instance for dev/testing, which is separate infrastructure and required
no sign-off to set up.

**Advisor hub directive, 2026-07-17 (second review pass):** synced with `main`
(`git pull` — was already at tip, commit `c3dc000`) before continuing, per instruction.
Directed work order, executing now: (1) FK orphan-scan, report before proceeding if alarming;
(2) test architecture refactor — parametrize shared test bodies across both backends, before
translating more methods; (3) relative-date SQL (§2.4) as one dedicated pass; (4) admin-route
triage as filler; (5) resume method translation (`pending_events`/`action_items`).
**Provisioning APPROVED** — cheapest Render Postgres tier, dev-only, to be provisioned and
logged below.

Two things worth noting immediately from the sync, both validating this migration's own
diagnosis rather than surprising it:

- **`main` now has a CI gate** (`.github/workflows/tests.yml`, commit `d763739`): full suite
  runs on every push, 65 pre-existing failures quarantined as visible `xfail` (ledger:
  `docs/qa/QUARANTINED_TESTS.md`), standing rule is zero new failing names. Confirmed locally
  post-pull: 5476 passed, 67 xfailed, 0 failed — genuinely green. Any future push from this
  migration work needs to keep that green.
- **CI's first two runs caught a real concurrency bug in the exact pattern this migration is
  retiring** (commits `e13ad7b` and `c3dc000`): `_init_db`'s probe-then-ALTER inline migrations
  aren't atomic — two threads constructing `Database()` concurrently could both pass the probe
  and the second `ALTER TABLE ADD COLUMN` would die with "duplicate column name" (hit on
  `household_id`, then again on `org`, under CI's slower/more concurrent runners). Fixed with
  a process-wide `threading.Lock()` around all of `_init_db()` (`database.py:473-479` as of
  `c3dc000`), explicitly commented as interim armor that "retires when the Alembic versioned
  migrations... replace this whole block." This is direct, empirical confirmation of §2.1's
  finding (the inline `ALTER TABLE` pattern is fragile) from a source independent of this
  migration's own analysis — not a new gotcha to add, but real evidence the existing one
  matters in practice, not just in theory. Alembic's migrations run once, at deploy time,
  outside any request-concurrency window, so this whole race class doesn't exist in the target
  state; nothing to port into `database_pg.py` or its Alembic migrations.

**Advisor hub directive, 2026-07-18 — standing autonomy grant, replaces the per-step
checkpoint cadence above.** Full autonomy to proceed through the remaining plan phases end to
end without per-step approval. Report at **phase boundaries only**. **Escalate immediately
(don't proceed) on exactly four triggers, nothing else:**

1. Anything touching the LIVE database or live service.
2. Anything costing money beyond the dev instance.
3. Any schema decision that loses or transforms customer data in a non-reversible way.
4. Any finding that suggests live customer data is already wrong (the orphan-scan class).

Everything else — method translation, test architecture, the pattern catalog, the drift guard,
local Postgres environment changes, adding regression tests, local commits — is mine to decide
and do without checking in first. Standing operating constraints, unchanged by this grant:
local commits only, never push to `main`; secrets never in files, ever; the no-`git stash`
house rule (§0 below — now also in `CLAUDE.md`). Directed alongside the grant: UTC-anchor
every relative-date expression (already the standing rule per §2.4) and add a timezone-stress-
test acceptance criterion to the cutover checklist (done, §4). Practically: Phase 2's actual
backfill of real prod data trips trigger #1 the moment it reads live SQLite production data,
so autonomous work stays within Phase 1 (and Phase 2's *tooling*, not its *execution* against
real data) until that's explicitly cleared — this document should make that boundary obvious
to whoever picks it up next, not just to me.

---

## 0. How this document was built

Read `CLAUDE.md` and `docs/handoffs/POSTGRES_MIGRATION_BRIEF.md` in full first, per the
session brief. Schema ground truth came from two sources, cross-checked against each other:

1. `database.py`'s inline `CREATE TABLE IF NOT EXISTS` + `ALTER TABLE ADD COLUMN` statements
   (67 `CREATE TABLE` sites, 104 `ALTER TABLE` sites, across 14,359 lines).
2. A live `.schema` dump of the local dev database at `data/dailynest.db` (SQLite 3.51.0),
   which reflects every migration that has actually landed and run — this is more reliable
   than reading the inline migration code, since a migration's `try/except` guard can silently
   no-op if a prior version of the column already exists under a different assumption.

Both sources agree on **67 tables** (CLAUDE.md's "69 tables" in the brief is slightly stale —
current count is 67; not worth chasing the discrepancy further).

The dev DB itself is not useful for row-count estimates — it's a local sandbox with 0 rows in
every customer-data table (only `claude_calls` at 524 rows and `code_test_sends` at 8 rows,
both artifacts of local test runs). Real prod row counts came from `/admin/sql?key=$ADMIN_KEY`
(query saved at `docs/handoffs/postgres_migration_rowcount_query.sql`) — see §1 and §3.

**One gotcha hit while querying prod, worth flagging for whoever writes admin tooling next:**
`/admin/sql`'s docstring says `key` can be passed via GET query string or POST, but the code
actually reads `key` with `request.args.get('key')` — Flask's `request.args` is query-string
only, never the POST body. A `key=` sent in the POST form data is silently ignored and falls
through to the fail-closed 404. Cost me one failed attempt; not filing this as a bug fix since
it's out of this session's scope, just noting it so the next person hitting that route via
POST doesn't burn the same cycle.

**Standing git-safety rule, set 2026-07-18 (hub directive, "all sessions" — not migration-
specific, applies to any work in this checkout):** never `git stash`, `git reset`, or a
tree-wide `git checkout --` in this shared working directory. This checkout is being worked
concurrently by more than one session at a time — a stash-stack shift under concurrent
sessions briefly wiped another agent's uncommitted work the same evening this was set
(recovered fully, but it's why the rule exists). When state needs saving, make a **local
commit on the current branch** instead — commits are churn-proof under concurrent access,
stashes are not, and the hub owns integrating or reordering history before anything pushes.
If a genuinely clean tree is needed for a comparison test, ask the hub to coordinate a window
rather than assume it's safe to create one unilaterally. This session used `git stash -u`
twice before the rule existed (both times to check whether a test failure was pre-existing on
a clean tree) — no damage resulted either time, confirmed after the fact, but the practice
stops here. Worth a place in `CLAUDE.md` too, since it's a repo-wide policy, not particular to
this migration — flagged to the hub rather than added unilaterally, since project-wide
conventions aren't this document's call.

---

## 1. Full table inventory

Grouped by functional area. "Write freq." is a judgment call based on what triggers the
write (per-email = scales with inbox volume and is the highest-frequency category; per-digest
= once per user per send cadence, typically daily; per-user-action = driven by a human
clicking something; nightly-batch = one cron pass; admin/rare = founder tooling or one-off).

### Core account (cold — low write frequency, small row count)

| Table | Rows (prod, 2026-07-16) | One-liner | Write freq. |
|---|---|---|---|
| `users` | 51 | Account, OAuth ids, ~50 columns of accumulated flags/timestamps (see §2.1) | per-signup, occasional updates |
| `user_tokens` | 70 | Encrypted Google OAuth tokens, 1 row per user | per-token-refresh |
| `children` | 94 | Per-user kid profiles | rare (onboarding, edits) |
| `kid_profiles` | 109 | Richer per-kid state (school/teacher/grade/classroom) | per-email when new info found |
| `watched_senders` / `blocked_senders` / `blocked_domains` | 5 / 14 / 0 | User-driven sender allow/deny lists | rare, user-driven |
| `digest_recipients` | 20 | Co-parent/nanny recipients | rare, user-driven |
| `digest_parents` | 92 | Named "who" for item assignment (superset of recipients + primary users) | rare |
| `content_categories` | 0 | Per-user category toggles | rare |
| `households` / `household_invites` | 54 / 4 | Household billing/schedule + pairing invites | rare |
| `referrals` | 0 | Referrer → referred mapping | per-signup via referral |
| `waitlist` | 5 | Pre-launch signups | closed funnel, effectively frozen |
| `demo_funnel_leads` | 8 | Pre-signup demo/briefing funnel state | per-demo-signup |

51 `users` rows confirms the brief's "~50 customers" framing exactly. `households` (54) being
slightly higher than `users` (51) is a minor curiosity (likely historical soft-deleted
households from `/admin/household/merge`), not a red flag — worth a one-line sanity check in
Phase 2's verification pass, not worth chasing now.

### Digest pipeline — hot write (scales with email/inbox volume)

| Table | Rows (prod, 2026-07-16) | One-liner | Write freq. |
|---|---|---|---|
| `processed_emails` | 10,472 | Dedupe ledger — one row per Gmail message ID ever scanned per user | **per email, every scan** |
| `pending_events` | 5,582 | Extracted calendar events | per email with an event |
| `action_items` | 5,075 | Extracted tasks/RSVPs/permission slips | per email with an action |
| `child_history` | **36,241** | Permanent per-kid timeline | per meaningful item |
| `class_life_history` | 318 | Narrative "what's happening in {kid}'s class" entries | per email with a narrative signal |
| `extracted_entities` | 11,083 | People/orgs mentioned, for entity resolution | per email |
| `observations` | 1,174 | Radar-layer raw extraction record per email | **per email** |
| `capture_log` | **107,480** | Radar-layer per-email verdict/tier log | **per email** |
| `event_entities` / `entity_links` | 75 / 54 | Radar-layer consolidated event identity + links to items | per email that touches an entity |
| `radar_items` | 660 | Radar-layer canonical item state | per new/updated entity |
| `obs_links` | 1,766 | Links an observation to a radar item + decision | per email |
| `claude_calls` | **121,760** | Token/cost log for every Claude API call (scanner + parser + briefing) | **per Claude call — the single highest-volume table in prod** |
| `classification_outcomes` | 6,408 | Per-email classifier decision + eventual user action (LUP training signal) | per email |
| `sender_kid_signals` | 8,151 | Per-email sender→kid evidence (LUP/attribution) | per email with a kid signal |
| `sender_kid_bindings` | 13 | Aggregated sender→kid auto-bindings | nightly batch (cron) |
| `discovered_kids` / `discovery_telemetry` | 249 / 0 | New-kid-name detection pipeline | per email, telemetry per surfaced candidate |
| `learned_senders` / `learned_marketing_senders` | 20,217 / 249 | Per-user / global sender classification cache | per email (learned_senders), nightly (marketing) |
| `detected_camps` | 167 | Per-user per-domain camp detection | per scan pass |

`claude_calls` and `capture_log` are confirmed as the two largest tables in prod by a wide
margin — both are per-email logging tables with no retention/purge policy visible in the
schema (worth flagging to the advisor hub as a separate question: is unbounded growth on these
two intended, or do they need a TTL before this migration locks in their current shape?).
`child_history` at 36K rows is bigger than its "cold" framing in earlier drafts of this
analysis suggested — it's really a per-item append log, not a small reference table, and
should get the same backfill/verification treatment as the hot-write tables above rather than
being lumped in with `users`/`children`-style config tables.

### Digest send + user interaction (moderate — scales with users, not raw email volume)

| Table | Rows (prod, 2026-07-16) | One-liner | Write freq. |
|---|---|---|---|
| `digest_jobs` | 1,597 | Every digest attempt (manual/scheduled/catch-up) + pass/fail | per digest attempt (~1-2/user/day) |
| `digest_history` | 1,445 | Sent digest snapshot + Resend message id/opens | per digest send |
| `held_digests` | 93 | Digests held back by a quality gate | rare, exception path |
| `item_assignments` | 9 | Item → parent assignment | per user-driven assignment |
| `dismiss_signals` | 528 | Every dismiss (LUP training signal) | per dismiss |
| `editor_actions` | 0 | General editor action log (dismiss/reassign/etc.) | per user action |
| `attribution_corrections` | 130 | User-corrected attribution (kid/date/etc.) | per correction |
| `engagement_events` | 584 | Calendar-add / other positive signals | per user action |
| `affordance_clicks` | 1,201 | Every dashboard/digest affordance click | per click — could be high-volume |
| `filtered_items` | 0 | Items hidden by a filter, with the score that hid them | per filtered item per digest run |
| `learned_patterns` | 1,219 | LUP state machine — one row per (user, feature) pair | recomputed nightly per pattern + incremented per exposure/dismiss |
| `lup_aggregator_runs` | 2,977 | One row per user per nightly aggregator run | nightly batch |
| `email_events` | 17,230 | Resend webhook events (open/click/bounce) | per webhook delivery |
| `sms_optouts` / `sms_log` / `sms_moments` | 0 / 2 / 7 | New SMS feature — opt-outs, send log, "right moment" claims | per SMS send/opt-out |
| `scan_jobs` | 1 | Async inbox-scan job state | per manual/triggered scan |
| `user_drips` | 491 | Trial nurture drip state, 4ish rows/user | per signup, updated per send |
| `pdf_retry_queue` / `camp_backfill_queue` | 0 / 1,175 | Small retry/backfill queues | transient |
| `pending_form_submissions` | 0 | Short-lived signed-form token store | transient, self-expiring |

### Admin / founder tooling / QA (cold — low volume, not customer-data-critical)

| Table | Rows (prod, 2026-07-16) | One-liner |
|---|---|---|
| `admin_actions` | 5 | Audit log of admin endpoint calls |
| `qa_findings` / `digest_quality_events` | 328 / **22,526** | Nightly QA spot-check findings |
| `radar_compare_results` / `radar_run_snapshots` | 22 / 1,303 | Radar dry-run comparison snapshots |
| `briefing_snapshots` | 1,980 | Hourly Chief of Staff briefing rows |
| `draft_events` | 16 | Content pipeline (blog drafter) event log |
| `social_posts` | 0 | Social content tracking |
| `processed_stripe_events` | 147 | Stripe webhook dedupe |
| `code_test_sends` | 73 | Dev/test-only send dedupe |

`digest_quality_events` at 22,526 is the other table whose real size didn't match its "cold"
framing — it's a per-check-per-digest QA log (nightly spot-check × ~8 sampled digests × many
checks each, accumulated since it shipped), not a small admin table. Doesn't change its
priority for Phase 1/2 (still not customer-facing, still fine to backfill last), just worth
knowing before assuming "admin table" means "trivially small."

**67 tables total, matches both sources. 392,809 rows total across all tables as of
2026-07-16** — small in absolute terms for any Postgres instance; Phase 2's backfill is a
one-shot job measured in seconds to low minutes, not a chunked/sharded migration. The two
outsized tables (`claude_calls`, `capture_log`, ~230K rows combined — 58% of all rows in the
database) are exactly the two logging tables flagged above as needing a retention-policy
conversation with the advisor hub, independent of the migration itself.

---

## 2. SQLite-specific gotchas that need translation

### 2.1 The `users` table has absorbed 40 `ALTER TABLE ADD COLUMN` migrations

Since launch, `users` has grown from its original 10-column shape to ~50 columns via
incremental `ALTER TABLE users ADD COLUMN` calls (40 distinct `ADD COLUMN` statements found
in `database.py`, all wrapped in `try/except SELECT col` guards). This is the single largest
incremental-migration table and the best stress test for whatever migration tool Phase 1
picks — if Alembic can cleanly generate/apply a `users` migration, it can handle everything
else. Other tables with heavy incremental growth: `children` (10 added columns),
`pending_events` (8), `learned_patterns` / `action_items` (6 each).

**Recommendation:** Phase 1's first Alembic migration should generate the *final* shape of
each table directly (not replay 40 years of incremental history) — there's no reason to
reenact the incremental path in Postgres. Alembic's job going forward is to make *future*
schema changes structured; it doesn't need to model the SQLite past.

### 2.2 No foreign-key enforcement today — Postgres will enforce for real

`_get_connection()` / `_connection()` (`database.py:455-471`) never issue
`PRAGMA foreign_keys = ON`. SQLite defaults this off, so every `REFERENCES users(id)` clause
scattered through the schema is currently **decorative** — it documents intent but the engine
never rejects an orphaned insert or blocks a delete. Postgres enforces `REFERENCES` by
default. This is the single biggest risk in Phase 2 (backfill): if any historical row
references a `user_id` that no longer exists in `users` (e.g., from a hard-deleted test
account, an `/admin/household/merge` soft-delete edge case, or a partial write from a crashed
request), a straight `CREATE TABLE ... REFERENCES ...` + bulk load into Postgres will reject
that row instead of silently accepting it like SQLite did.

**Recommendation:** Phase 2's verification pass must include an orphan-scan (LEFT JOIN each
FK-bearing table against its parent, count NULLs) run against SQLite *before* designing the
Postgres constraints. Where orphans exist, decide row-by-row (default: keep the FK but make it
`NOT VALID` initially, or drop orphaned rows with a logged count) rather than let the bulk load
fail opaquely mid-transaction.

**Scan run 2026-07-18, per advisor hub directive — results in §5's "FK orphan-scan results"
subsection.** Short version: this was bigger than the single already-known
`households`/Stripe case. 16 of 42 FK relationships have real orphans, 33 distinct orphaned
`user_id`s total (not 3-4). Reported to the hub before proceeding to step 2, per directive.

### 2.3 `INSERT OR REPLACE` is not the same operation as Postgres upsert

4 sites use `INSERT OR REPLACE` (`database.py:1706`, `5417`, `7603`, and the pattern comment at
line 1705). SQLite's `INSERT OR REPLACE` **deletes the conflicting row and inserts a new one**
— it is not an in-place update. That matters if any deleted-and-reinserted row is the target
of a foreign key with cascade semantics, or if anything relies on the row's original
`rowid`/autoincrement identity surviving. None of the current 4 sites appear to have inbound FK
references pointing at them (`processed_emails`, `item_assignments` — both composite-PK
tables with no child tables referencing them), so a straight translation to
`INSERT ... ON CONFLICT (pk) DO UPDATE SET col = EXCLUDED.col` for each of the 4 should be
behavior-preserving, but confirm no downstream FK exists before assuming that.

The 5 sites already using `ON CONFLICT (...) DO UPDATE SET ... = excluded.col` (`database.py`
around lines 3659, 4855, 4878, 7881, 9085) are good news: SQLite's modern upsert syntax is
nearly identical to Postgres's. `excluded.col` in SQLite → `EXCLUDED.col` in Postgres works
unchanged (Postgres lower-cases unquoted identifiers, so the case difference doesn't matter).

The 23 `INSERT OR IGNORE` sites translate directly to
`INSERT ... ON CONFLICT (conflict_target) DO NOTHING` (Postgres requires a conflict target or
constraint name — SQLite's `OR IGNORE` doesn't need one, so each site needs its target
column(s) identified individually; usually it's the table's declared PK or UNIQUE
constraint).

### 2.4 Relative-date SQL functions used pervasively — none exist in Postgres

**Updated 2026-07-18 — dedicated translation pass complete, per hub directive. Every pattern
below is verified against real Postgres (local 18.4 and, for the parametrized-interval and
timezone-safety patterns, cross-checked through the actual `psycopg2` driver, not just typed
into `psql`), not theorized.**

SQLite's `datetime('now', '-N days')` / `date('now', '-N days')` / `julianday(a) - julianday(b)`
idiom appears **74 confirmed SQL-context call sites in `database.py` alone** (counted by
matching `(datetime|date|julianday)\('now'` and bare `julianday(` patterns, specifically
excluding Python's `.strftime()` method and `datetime(...)` constructor calls, which pollute a
naive grep — see the note at the end of this section). `web_server.py`'s admin-route
occurrences are tracked separately under §2.13 and not recounted here. Sliding-window queries
("digests sent in the last 7 days", "dismissed in the last 90 days", hours-elapsed
calculations for reminder logic) are one of the most common query shapes in this codebase.
Representative examples: `database.py:5396` (`datetime('now', '-20 hours')`),
`database.py:6314-6315` (`date('now')` / `date('now', '+61 days')`),
`database.py:7947-7949` (`julianday('now') - julianday(created_at) <= 30/90/180`, LUP
recency-decay tiers), `database.py:13838` (`(julianday('now') - julianday(created_at)) * 24.0`,
hours-elapsed).

**The load-bearing finding from this pass, more important than the syntax mapping itself:
Postgres's `NOW()`/`CURRENT_DATE`/`CURRENT_TIMESTAMP` are session-timezone-dependent; SQLite's
`datetime('now')`/`date('now')` are unconditionally UTC, always, regardless of server locale.**
Proven two ways, not assumed:
- Local Postgres (Homebrew `initdb` default) came up as `America/New_York`; the real Render
  dev instance is `UTC`. Two environments, two different answers to "what time is it right
  now" for the exact same query — a live works-on-my-machine trap, not a hypothetical one.
- Forced an extreme test session to `Pacific/Kiritimati` (UTC+14) and compared `CURRENT_DATE`
  against a UTC-forced equivalent: `CURRENT_DATE` returned a date a full calendar day ahead of
  the UTC-correct answer. `CURRENT_DATE` is exactly as session-timezone-dependent as `NOW()` —
  it doesn't get a pass just because it looks like a "just today" primitive.

**Fix applied to local dev/test Postgres** (defense in depth, not a substitute for the code
fix below): `ALTER DATABASE dailynest_dev/dailynest_test SET timezone TO 'UTC'`, matching the
real Render instance. **The actual fix, load-bearing, must live in the SQL itself**: never use
bare `NOW()` / `CURRENT_DATE` / `CURRENT_TIMESTAMP` in a translated query. Always force UTC
explicitly with `(NOW() AT TIME ZONE 'UTC')` as the base expression. Verified this is stable
regardless of session timezone (re-ran the `Pacific/Kiritimati` test forcing UTC explicitly —
matched the true UTC answer exactly, independent of the session setting). Relying on "the
server happens to be configured as UTC" is fragile — a future Render config change, a
different Postgres provider, or even a `SET timezone` a connection pool leaves dirty would
silently reintroduce this exact class of bug. Forcing it explicitly in the query removes the
dependency entirely.

**Verified translation catalog** (`?`/`%s` = a bound parameter; all confirmed against real
Postgres, the interval-parameter and date-arithmetic rows also confirmed through `psycopg2`
directly):

| SQLite pattern | Postgres translation | Notes |
|---|---|---|
| `datetime('now', ?)` (parametrized interval) | `(NOW() AT TIME ZONE 'UTC') + %s::interval` | **The bound parameter value is reused verbatim** — SQLite's signed interval strings (`'-20 hours'`, `'-7 days'`) are also valid Postgres interval literals. Zero Python-side value changes needed, only the SQL text and placeholder style. |
| `datetime('now', '-N unit')` (inlined, often via f-string) | `(NOW() AT TIME ZONE 'UTC') + INTERVAL '-N unit'` | Preserve the sign exactly — it's easy to flip `+`/`-` when rewriting by hand; a wrong sign silently queries the future instead of the past and every result set stays syntactically valid, so this class of bug won't show up as an error. |
| `date('now')` | `(NOW() AT TIME ZONE 'UTC')::date` | Never bare `CURRENT_DATE` — see the timezone finding above. |
| `date('now', '+N days')` / `date('now', '-N days')` (whole-day offset) | `(NOW() AT TIME ZONE 'UTC')::date + N` / `... - N` | **Integer arithmetic, not `+ INTERVAL`** — confirmed `date + integer` stays type `date` in Postgres, while `date + INTERVAL '...'` silently promotes the result to `timestamp` (confirmed by `pg_typeof()`), which can break comparisons against a `date`-typed or `date`-truncated column downstream. |
| `date(substr(col, 1, 10))` | unchanged | Postgres's function-call-style `date(text)` parses an ISO date substring identically to SQLite's — confirmed directly, no translation needed here (§2.9's `substr()` finding extends to this combined pattern too). |
| `julianday('now') - julianday(created_at)` (day-diff from now) | `EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 86400` | |
| `julianday(a) - julianday(b)` (two stored-column day-diff) | `EXTRACT(EPOCH FROM (a - b)) / 86400` | No UTC-forcing needed here — both sides are already-stored naive `TIMESTAMP` values, not session-dependent; only the literal "now" side needs it. |
| `(julianday('now') - julianday(created_at)) * 24.0` (hours-elapsed from now) | `EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 3600` | |
| `date(created_at) = date('now')` (is-today check) | `created_at::date = (NOW() AT TIME ZONE 'UTC')::date` | |
| `datetime(?, '+N minutes')` (parametrized interval, base is a stored value not 'now') | `%s::timestamp + INTERVAL 'N minutes'` | **Found 2026-07-20 translating `expire_stale_digest_jobs`.** The base is a bound parameter (a job's own `created_at`), not the literal `'now'` — so NO UTC-anchoring is needed here (that's only for "what time is it right now" queries); this is plain arithmetic on an already-stored timestamp, reusing the same parameter value. Don't reflexively wrap every relative-date-shaped expression in `NOW() AT TIME ZONE 'UTC'` — check whether the base is actually "now" first. |

**One more trap, found writing the regression test below, not in the SQL itself:**
`EXTRACT(EPOCH FROM ...)` returns Postgres `numeric`, which `psycopg2` maps to Python
`decimal.Decimal` — SQLite's equivalent arithmetic returns a plain `float`. Comparisons
(`<=`, `>=`) work fine mixing `Decimal` and `float`/`int`, but arithmetic (subtraction,
`abs()` against a float literal) raises `TypeError` without an explicit `float(...)` cast on
the Python side, or a `::float`/`::double precision` cast in the SQL. Most of the julianday
call sites in `database.py` do the comparison entirely in SQL (`WHEN julianday(...) <= 30`),
which is unaffected — but flag this for any translated method that fetches an hours-/days-
elapsed value and does further Python-side math on it.

**Proven with a standing regression suite, not just verified once by hand:**
`tests/test_relative_date_translation.py` — 7 tests encoding every row of the catalog above,
run against the real Render dev instance (not just local Postgres) as part of this pass. Two
of the seven exist specifically to prove the timezone-safety finding itself (an extreme
`Pacific/Kiritimati`, UTC+14, session setting), so a future Postgres version or config change
that quietly fixed (or broke further) the underlying timezone behavior would show up here
first, not as a silent production discrepancy.

**This pass is a translation reference, not a rewrite of all 74 sites** — those get translated
incrementally as each method moves into `database_pg.py` (§6's resumed method-translation
step), applying this catalog mechanically rather than re-deriving it per call site. The point
of doing this as one dedicated pass first was exactly to remove that ambiguity before it's
needed 74 times over.

**This is the largest single line-item of translation effort in Phase 1** — not conceptually
hard once the catalog above exists, but still dozens of individually-applied call sites, each
worth a quick sanity check against its specific interval/unit rather than trusting a blind
find-and-replace. (Note on counting: raw greps for `strftime(`/`date(`/`datetime(` are noisy —
many hits, especially in `web_server.py`, are Python's `.strftime()` method or the
`datetime(...)` constructor, not SQL. The 74-site count above specifically matched the
SQL-string context — `(datetime|date|julianday)('now'` — not a bare keyword grep.)

### 2.5 TEXT-typed timestamps are stored in at least three different formats today

`created_at`/`*_at` columns are declared `TIMESTAMP` but SQLite has no real timestamp type —
it's stored as TEXT, and this codebase writes it three different ways depending on the call
site:
1. `DEFAULT CURRENT_TIMESTAMP` → SQLite fills `'YYYY-MM-DD HH:MM:SS'` (UTC, no microseconds,
   space separator).
2. A bound Python `datetime.now()` object (e.g. `database.py:3665`, `5420`, `6270`) → sqlite3's
   default adapter serializes it as `'YYYY-MM-DD HH:MM:SS.ffffff'` (space separator, with
   microseconds, **local server time** — not `.utcnow()`).
3. An explicit `.isoformat()` string (e.g. `database.py:3959`, `4046`) → `'YYYY-MM-DDTHH:MM:SS.ffffff'`
   (T separator, with microseconds).

All three are naive (no timezone offset stored). In practice `datetime.now()` ≈ UTC only
because Render's runtime clock is UTC — a fragile assumption worth confirming, not
re-litigating.

**Recommendation:** Postgres's timestamp parser accepts all three text variants on `COPY`/
`INSERT`, so Phase 2's backfill can load them as-is without a normalization pass. Going
forward, once `database.py` is on psycopg2/SQLAlchemy Core, pass Python `datetime` objects
directly (native adapter, no string formatting ambiguity) rather than continuing the
three-format habit — that's a one-time cleanup opportunity during the Phase 1 rewrite, not a
prerequisite for it.

### 2.6 INTEGER-as-boolean columns: keep them INTEGER, do not "upgrade" to BOOLEAN

Dozens of columns (`onboarding_complete`, `is_active`, `all_day`, `confirmed`, `done`,
`sender_lock_applied`, `surfaced`, `saturday_recap_enabled`, `seen_first_saturday_recap`,
`parent_actionable`, etc.) are `INTEGER DEFAULT 0/1` used as booleans throughout the Python
code via `== 1` / truthiness checks, not Python `bool`. It would be tempting to "properly"
type these as Postgres `BOOLEAN` during translation — **don't**, unless every call site
touching each column is individually audited. Postgres `BOOLEAN` requires `true`/`false`/`1`/
`0` cast handling that doesn't always interoperate transparently with code written against
SQLite's "any INTEGER is truthy" model. Keep them `INTEGER` in Postgres. This preserves
behavior exactly and matches the brief's "don't let this become a rewrite" instruction.

### 2.7 Free-text TEXT columns that read like booleans but aren't

`receives_school_weekly_recap` (`database.py:884`) is declared TEXT and stores a survey free
-text answer (compared via `.strip().lower()` in `web_server.py:14462`, not a strict boolean)
— don't conflate this with the INTEGER-boolean pattern above. `pause_until` (`database.py:854`)
stores an ISO date string compared lexicographically. Both translate as plain `TEXT` in
Postgres with zero behavior change; flagging only so a future pass doesn't "fix" them into
something stricter and break the comparison logic.

### 2.8 Dozens of TEXT columns are actually JSON blobs

55 `json.dumps`/`json.loads` call sites in `database.py` alone (more in `web_server.py`).
Columns like `keywords`, `priorities`, `watch_keywords`, `skip_topics`, `allergies`,
`activities`, `nicknames`, `programs`, `kids`, `facets`, `matched_patterns`, `signals`,
`sample_subjects`, `source_email_ids`, `item_keys`, `change_log`, `extracted`, `spans`,
`raw_payload`, `recipients`, `result_summary`, `parameters` all hold JSON-serialized text,
read back with `json.loads`.

**Recommendation:** Load these as plain `TEXT` in Postgres for Phase 1-4 — zero behavior
change, the app already does its own serialize/deserialize. Do **not** upgrade to native
`JSONB` as part of this migration; that's a genuinely nice future enhancement (queryable JSON,
GIN indexes) but it's new functionality, not a like-for-like port, and the brief is explicit
that this migration isn't a rewrite opportunity.

### 2.9 `substr()` needs no translation — Postgres supports it natively

39 `substr()` call sites across both files. Postgres's `substr(string, start, length)` has the
same signature and 1-based indexing as SQLite's. No gotcha here — noting it only so it's not
mistakenly bundled into the date-function rewrite effort above.

### 2.10 Expression-based unique indexes are Postgres-compatible, but confirm immutability

Two functional unique indexes exist:
- `idx_pending_events_dedup` — `ON pending_events(user_id, substr(coalesce(start_time,''),1,10),
  lower(replace(replace(replace(title,'''',''),'"',''),'  ',' ')))`
- `idx_digest_parents_dedup` — `ON digest_parents(user_id, kind, COALESCE(email,
  LOWER(display_name)))`

Postgres supports expression indexes, but every function used in the expression must be
`IMMUTABLE` (Postgres enforces this; SQLite doesn't check). `lower`, `substr`, `coalesce`, and
`replace` are all immutable built-ins in Postgres, so both indexes should port unchanged — but
verify this explicitly during Phase 1's schema translation rather than assuming.

### 2.11 `sqlite_sequence` and `AUTOINCREMENT` don't exist in Postgres

`INTEGER PRIMARY KEY AUTOINCREMENT` (used on most single-column-PK tables — `digest_history`,
`admin_actions`, `learned_patterns`, `claude_calls`, etc.) maps to Postgres `GENERATED ALWAYS
AS IDENTITY` (preferred over legacy `SERIAL`). `sqlite_sequence` is a SQLite-internal system
table with no Postgres equivalent — it's dropped, not migrated. The **10 `cursor.lastrowid`
call sites** in `database.py` need translation to psycopg2's `cursor.fetchone()[0]` pattern
via `INSERT ... RETURNING id`, since psycopg2 doesn't populate `lastrowid`.

### 2.12 No connection pooling today — will be a real cost with Postgres, not just style

`Database._connection()` opens a brand-new `sqlite3.connect()` on every single call and closes
it when the context manager exits (`database.py:461-471`). For a local SQLite file this is
nearly free. For network Postgres, a fresh TCP connection + auth handshake per call is real,
measurable latency, especially since `web_server.py` is deployed as a **single gunicorn worker**
(`render.yaml:25` — `--workers 1`, `WEB_CONCURRENCY=1`) specifically because SQLite's disk-based
single-writer model doesn't tolerate concurrent workers today. That constraint disappearing is
one of the actual points of this migration (see brief's "scale ceiling" motivation) — but it
means Phase 1 should add connection pooling (`psycopg2.pool` or SQLAlchemy's engine pool) as
part of the driver swap, not as an afterthought, or the app will get slower before it gets more
scalable.

### 2.13 `web_server.py` bypasses `database.py` in ~35+ places — Phase 1 scope is bigger than `database.py` alone

The brief frames Phase 1 as "translate `database.py`, keep its public method signatures." In
practice, `web_server.py` has ~35 call sites (mostly `/admin/*` diagnostic and analytics
routes accumulated over many sessions — `inspect-emails`, `digest-audit`, `marketing-audit`,
etc.) that grab a raw connection and set `conn.row_factory = sqlite3.Row` directly, writing
inline SQL rather than calling a `database.py` method. These aren't part of the live
customer-facing write path (they're founder-facing admin/QA tooling), so they're lower
priority and can lag Phase 1-3, but they **will break** the moment SQLite is retired in Phase 5
if left untouched, and several of them contain the relative-date SQL patterns from §2.4.

**Recommendation:** Phase 1 covers `database.py`'s public API (the live product path).
Treat the `web_server.py` inline-SQL admin routes as a tracked Phase 1.5 cleanup list — audit
and translate each one before Phase 5 retires SQLite, but don't let it block the customer-
facing cutover in Phase 4.

### 2.14 Standalone `scripts/*.py` and a few root-level modules also open SQLite directly

`lup_aggregator.py`, `account_diagnostics.py`, `todo_hygiene.py`, `recall_review.py`,
`event_reconcile.py`, and ~20 files under `scripts/` (mostly one-shot backfill/diagnose/dry-run
scripts from past sessions, several already-run and historical) import `sqlite3` and/or read
`DATABASE_PATH` directly. `backup_service.py` additionally uses SQLite's `conn.backup()` online
backup API specifically — this one is addressed by the Phase 5 backup-story decision below,
not a translation task (it gets retired, not ported). Most of the `scripts/` files are inert
history at this point; worth a quick pass to confirm which ones are still invoked (cron
services call `cron_*.py` entry points, not these) before deciding whether to update, retire,
or ignore each one.

### 2.15 Test suite has no Postgres story yet

`tests/conftest.py:155` builds a `Database(db_path=<temp file>)` fixture — the entire test
suite (431 test files) runs against ephemeral SQLite files. Phase 1 needs either a local
Postgres test instance (Docker, or a lightweight embedded option) wired into `conftest.py`, or
a way to run the same test suite against both engines during the transition. This is real
Phase 1 work, not a footnote — a migration that isn't test-covered isn't verified.

### 2.16 Composite PRIMARY KEYs with a nullable component need to become UNIQUE constraints — found by actually testing the translation, not by reading

Discovered 2026-07-17 while writing `tests/test_database_pg.py` against a real local
Postgres: Postgres requires **every** column in a `PRIMARY KEY` to be `NOT NULL`, even in a
composite key. SQLite does not enforce this for multi-column keys — only a single-column
`INTEGER PRIMARY KEY` (the rowid alias) gets implicit `NOT NULL`; a composite
`PRIMARY KEY (a, b)` leaves both `a` and `b` nullable unless declared `NOT NULL` explicitly.

Four tables hit this: `processed_emails` (PK `(email_id, user_id)` — `user_id` is nullable for
"legacy single-user mode", per `database.py:5406-5421`), `pdf_retry_queue` and
`camp_backfill_queue` (both PK `(user_id, gmail_id)`, neither column declared `NOT NULL`), and
`detected_camps` (PK `(user_id, domain)`, `user_id` nullable). A literal translation of
`PRIMARY KEY (a, b)` would make Postgres reject any insert with a NULL in either column —
`processed_emails`'s legacy-mode path (a live code path, not dead code) does exactly that.

**Fix applied in `migrations/sql/0001_initial_schema.sql`:** all four tables' `PRIMARY KEY`
became `UNIQUE`, which preserves the actual SQLite behavior (each NULL is treated as distinct
for uniqueness purposes — never conflicts with another NULL — in both engines identically). No
other table has a foreign key referencing any of these four, so downgrading `PRIMARY KEY` to
`UNIQUE` is safe (confirmed by grep before making the change).

**Why this one wasn't in the original Phase 0 catalog:** it's not visible from reading the
schema — you have to actually try inserting a NULL into a translated composite-PK column and
watch Postgres reject it. This is exactly why §2's Phase 1 recommendation was to prove the
translation against a real Postgres instance with tests, not just read the DDL and assume it
carries over. It didn't, here. General lesson for whoever translates the remaining tables:
grep every `PRIMARY KEY (col_a, col_b, ...)` in the schema, check whether each component column
has an explicit `NOT NULL`, and downgrade to `UNIQUE` wherever one doesn't — done once,
completely, for the current 67-table schema (§1's inventory), so this shouldn't recur for
tables already migrated, but check again for any table added between now and Phase 2.

### 2.17 Postgres won't compare a TEXT column to a computed date/timestamp — SQLite's dynamic typing was doing that silently

Found translating `get_unconfirmed_events` and `get_week_ahead_events` (2026-07-18): `pending_events.start_time`
and `.end_time` are declared `TEXT`, not a real date/timestamp type (per §1's schema — they
hold free-form ISO-ish strings, sometimes date-only, sometimes date+time). SQLite's dynamic
typing lets a `TEXT` column compare against anything via implicit string/numeric coercion, so
`start_time >= date('now')` — comparing a TEXT column against a value SQLite's `date()`
function also returns as TEXT — has always just been a **plain string comparison** that
happens to sort correctly because both sides are zero-padded ISO-8601. Postgres refuses this
outright once the RHS becomes an actual `date` value: `operator does not exist: text >= date`.

**Fix:** cast the computed/RHS side to `::text`, not the stored column to `::date`. This is
the behavior-preserving choice, not just the easy one — casting `start_time::date` would
switch to a *real* date comparison, which behaves differently at the edges than SQLite's
string comparison ever did (e.g., time-of-day within `start_time` stops mattering after a
date cast, but never mattered before either since SQLite was comparing full strings against a
plain `YYYY-MM-DD` — actually THAT one bit is fine either way; the risk is unrelated columns
or invalid-but-non-crashing text values, which a date cast would error on but a text
comparison never did). `(NOW() AT TIME ZONE 'UTC')::date::text` reproduces the exact original
semantics with nothing left to reason about. Added to `database_pg.py`'s `get_unconfirmed_events`
and `get_week_ahead_events`.

### 2.18 `substr()` needs an explicit `::text` cast when its argument is a real TIMESTAMP column — refines §2.9, doesn't contradict it

Found translating `get_open_decisions`/`get_open_action_items` (2026-07-18): `substr(deadline, 1, 10)`
(where `deadline` is `TEXT`) needs no translation, exactly as §2.9 found. But the SAME query
also has `substr(created_at, 1, 10)`, and `created_at` is a real `TIMESTAMP` column (not
`TEXT`) — Postgres's `substr()` only accepts a text argument, and fails with `function
substr(timestamp without time zone, integer, integer) does not exist`. SQLite's dynamic
typing implicitly stringified the timestamp value for the call; Postgres requires the cast
explicitly: `substr(created_at::text, 1, 10)`. §2.9's original finding stands — it was
specifically about `substr()` on already-TEXT columns, and this doesn't change that — but
anyone applying it needs to check the argument's actual declared type per call site, not
assume every `substr(col, ...)` in the schema is the TEXT case. Both are found by testing
against real Postgres, not by re-reading the SQLite source and reasoning about it — the same
lesson §2.16 already drew, showing up a second time in the same session.

### 2.19 `COALESCE` across a TEXT column and a TIMESTAMP column needs an explicit `::text` cast on the timestamp side

Found translating `get_child_history`/`get_history_stats` (2026-07-20): both order by
`COALESCE(item_date, created_at)`, where `item_date` is `TEXT` and `created_at` is a real
`TIMESTAMP`. SQLite's dynamic typing lets `COALESCE` return either operand regardless of
declared type; Postgres's `COALESCE` requires all arguments to resolve to one common type and
fails outright — `COALESCE types text and timestamp without time zone cannot be matched` —
rather than silently coercing one side. Fix: cast the timestamp side, `COALESCE(item_date,
created_at::text)`. Confirmed directly against real Postgres before writing the method (same
discipline as §2.16's expression-index check), not assumed from the error message alone.
Same family as §2.17/§2.18 (a SQLite dynamic-typing convenience that Postgres's static typing
doesn't extend) but a distinct function (`COALESCE` vs a direct comparison/`substr()`) — worth
its own catalog entry since a search for "date comparison" or "substr" wouldn't surface it.
Check every `COALESCE(...)` call site that mixes a stored TEXT date-ish column with a real
TIMESTAMP column, not just the ones already flagged for `substr()`/direct comparison.

### 2.20 A few FKs are permanently, by-design orphan-producing — not a one-time historical artifact, a live functional break under real enforcement

Found translating `record_pause_alert`/`record_contract_alert`/`record_contract_alert_suppressed`
(2026-07-21): `held_digests.user_id REFERENCES users(id)`, but these three call sites write the
literal sentinel string `'system'` as `user_id` for fleet-wide throttle markers — no
corresponding `users` row exists, and none is ever intended to. §2.2 already flagged that FK
enforcement is off in SQLite (so this is silently harmless there); §5's FK orphan-scan found
16 *historical* orphan cases from real, one-time data anomalies. **This is a different, more
serious category: a structural pattern that recurs on every future pause-alert or
contract-alert write**, not a one-time backfill cleanup problem. Confirmed directly: inserting
this literal marker row against real Postgres raised a `ForeignKeyViolation` and would crash
the alerting path outright the first time either alert fires post-cutover — proven by test,
not assumed from reading the schema.

**Fix applied:** `migrations/versions/0005_held_digests_drop_user_fk.py` drops the
Postgres-side FK (`ALTER TABLE held_digests DROP CONSTRAINT held_digests_user_id_fkey`) —
the same move §2.16 already made for a different unenforceable-as-designed constraint. This
changes nothing about current behavior (SQLite never enforced it) and is fully reversible (the
constraint can be re-added if these markers are ever rewired to a real system-user row instead
of a sentinel string). Applied and verified against all three Postgres targets (local dev,
local test, the real Render dev instance).

**Worth a broader sweep before Phase 2's backfill, not just this one column:** any other
`user_id`/`*_id REFERENCES` column with a similar sentinel-value write pattern (grep
`database.py` for other hardcoded non-UUID/non-real-id string literals passed as a FK-target
column, the way `'system'` was here) should get the same treatment — the orphan-scan (§5)
only caught *historical* data-driven orphans, not code-driven ones like this, so it's not
guaranteed to have found every instance of this class.

**Second instance found, 2026-07-21 (later same day), a distinct sub-shape worth naming
separately: a genuine parent-child relationship whose one deletion path was never wired to
clean up the child row** — not a fabricated sentinel parent like the case above, but the same
practical result. `digest_parents.recipient_id REFERENCES digest_recipients(id)`, and
`delete_recipient` (`database.py:7744`) deletes the `digest_recipients` row with no
corresponding delete of the `digest_parents` row `ensure_recipient_parent` created for it.
Silently harmless in SQLite (the orphaned `digest_parents` row is invisible anyway —
`get_digest_parents`'s own `LEFT JOIN ... WHERE (p.kind != 'recipient' OR r.is_active = 1)`
evaluates `NULL != 1` as falsy against an unmatched join, so the row never renders in the
picker), but a real `ForeignKeyViolation` under Postgres — confirmed directly, this would
crash `delete_recipient` the moment ANY user removes a co-parent recipient, since every
recipient gets a `digest_parents` row via `add_recipient`'s `ensure_recipient_parent` call.
Fixed the same way: `migrations/versions/0006_digest_parents_drop_recipient_fk.py` drops the
FK rather than adding cleanup logic to `delete_recipient` — this migration project mirrors
`database.py`'s actual behavior (including its imperfections), it doesn't fix product bugs it
merely surfaces; see the `save_history_items` multi-kid-fanout finding in the `child_history`
batch for the same principle applied elsewhere. Applied and verified against all three
Postgres targets.

**Finding this twice in one day upgrades the "worth a broader sweep" note above from a nice-
to-have to something worth doing before Phase 2 actually starts**, not just before cutover —
a systematic pass looking for every `*_id REFERENCES` column whose only writer never has a
matching delete/cleanup path (not just sentinel-value writes) would catch this whole class
before the backfill has to discover it live.

**Did a partial version of that sweep same-day (2026-07-21), scoped to the highest-risk
category — every `user_id REFERENCES users(id)` column, since `delete_user` is the one place
`database.py` actually hard-deletes a row that dozens of tables reference.** Good news:
`delete_user` (`database.py:3582`) is already a deliberate, self-documenting cleanup path —
its own comment says "IMPORTANT: keep this list complete... Verified via: grep 'user_id.*
REFERENCES users'" — and a spot-check confirms it covers `watched_senders`, `digest_recipients`,
`digest_jobs`, `digest_history`, `pending_events`, `action_items`, `processed_emails`,
`child_history`, and 8 more tables by explicit name, plus `referrals`' two differently-named
columns as a special case. This is a different shape than the two bugs found today: both of
those had **zero** cleanup code anywhere for the child table; `delete_user` has an actively
maintained list precisely because someone already thought about this failure mode. Did not do
a column-by-column completeness audit of that list against the full 42-relationship schema
(that's a real remaining task, just a smaller and lower-urgency one now that the pattern is
confirmed to be handled deliberately rather than accidentally, unlike the two bugs above) —
worth a quick pass before Phase 2's backfill, but not urgent enough to block the current
method-translation cadence. The `held_digests`/`digest_parents` shape (a child row created by
one write path with literally no delete/cleanup path anywhere) remains the pattern most worth
hunting for specifically, since that's what both real findings had in common.

### 2.21 `ORDER BY created_at DESC, rowid DESC` has no direct Postgres equivalent — check the table's actual PK type per instance

Found translating `add_radar_run_snapshot`/`get_latest_radar_run_snapshot` (2026-07-22):
SQLite's implicit `rowid` column is used as a tiebreak after `created_at DESC` in 11 places in
`database.py` (mostly the still-untranslated radar-layer tables — `observations`, `obs_links`,
`radar_items`, plus `radar_run_snapshots`/`radar_compare_results`, which this batch touched).
`rowid` doesn't exist in Postgres, and unlike `cursor.lastrowid` (§2.11, which has a clean
`RETURNING id` substitute), there's no universal fix — it depends entirely on whether the
table's actual primary key is a real sequential value:

- **`radar_compare_results`** has `id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` — a
  true autoincrement column. `rowid DESC` translates directly and exactly to `id DESC`. No
  divergence.
- **`radar_run_snapshots`** has `snapshot_id TEXT PRIMARY KEY` — a UUID-like value with no
  ordering relationship to insertion order. No substitute exists. The tiebreak was dropped
  (`ORDER BY created_at DESC` alone). This is lower-risk than it sounds: Postgres's
  `TIMESTAMP` has microsecond precision (vs. SQLite's `CURRENT_TIMESTAMP`, second-granularity
  only), so genuine same-instant ties are far rarer in Postgres to begin with, and this table
  is an internal dev/QA comparison store, not customer-facing.

**Action for future batches**: before translating any `ORDER BY ... rowid DESC` site, check
that specific table's actual PK column type first — don't assume either resolution applies
without checking. This will come up ~9 more times once the radar-layer tables
(`observations`/`obs_links`/`radar_items`) are in scope.

### 2.22 SQLite's scalar `MAX(a, b)` doesn't exist in Postgres — `MAX()` there is aggregate-only

Found translating `update_discovered_kid_mention_count` (2026-07-22): `SET mention_count =
MAX(mention_count, ?)` relies on SQLite's `MAX()` accepting two or more scalar arguments and
returning the larger one (distinct from `MAX()` used as an aggregate over a `GROUP BY`).
Postgres's `MAX()` is aggregate-only — calling it with two plain scalar arguments fails
outright: `function max(integer, integer) does not exist`. Confirmed directly against real
Postgres, not assumed from the error message alone. Fix: Postgres's scalar two-or-more-argument
max is a different function entirely, `GREATEST(a, b)` (with `LEAST(a, b)` as the MIN
counterpart, not hit yet but worth knowing about). Grepped `database.py` for the same shape
(`MAX(col, ?)` / `MIN(col, ?)`) — this is the only site; not a widespread pattern, but worth
flagging since it's a genuinely different function family, not a syntax tweak, and a future
batch could easily hit a `MIN(a, b)` site and need the same fix.

### 2.23 A bare column reference inside `ON CONFLICT ... DO UPDATE SET` is genuinely ambiguous in Postgres when used in self-referential arithmetic — not just a style choice

Found translating `propagate_kid_correction` (2026-07-22): the `extracted_entities` upsert's
`SET mention_count = mention_count + 3` raised `psycopg2.errors.AmbiguousColumn: column
reference "mention_count" is ambiguous`. Confirmed directly, and confirmed the mechanism by a
minimal reproduction against a scratch table: inside an `ON CONFLICT DO UPDATE SET` clause,
Postgres implicitly exposes BOTH the target table's current row and the `excluded` pseudo-row
(the proposed insert values) in scope — and any bare, unqualified column name that exists on
both sides (which is every column that appears in the INSERT's column list) is ambiguous
between them, exactly like referencing a column shared by two joined tables without a table
prefix. The fix is to explicitly qualify the target-table side:
`mention_count = extracted_entities.mention_count + 3`.

**Easy to conflate with §2.3's `excluded.col` note — they are different gotchas.** §2.3 covers
the case `col = excluded.col` (or `col = EXCLUDED.col`) — the right-hand side is already fully
qualified there, so there's no ambiguity; that note is only about case-sensitivity
(`excluded` vs `EXCLUDED`, both work since Postgres lower-cases unquoted identifiers). §2.23 is
about a DIFFERENT shape: self-referential arithmetic reading the target table's CURRENT value
(`col = col + n`), where the bare `col` on the right needs the table-name qualifier because it
could otherwise resolve to `excluded.col` instead. Every `ON CONFLICT DO UPDATE SET` translated
so far in this project happened to only use the `col = excluded.col` shape (already safe) —
`propagate_kid_correction` is the first to need `col = col + n`, which is why this wasn't
caught earlier. **Action for future batches**: any `ON CONFLICT DO UPDATE SET` with
self-referential arithmetic (increment/decrement patterns, not just overwrite-with-excluded)
needs the target table name prefixed on the bare side.

### §2.24 A literal `%` inside a LIKE pattern must be doubled to `%%` whenever the query is executed WITH bound parameters — psycopg2 misreads it as a formatting directive

Found translating `list_camp_email_ids`/`list_camp_users`/`list_camp_emails_with_meta`
(2026-07-22): the shared `_CAMP_EMAIL_WHERE`/`_CAMP_PROCESSED_WHERE` SQL fragments contain
`LIKE '%camp%'`. Two of the three call sites pass a bound-parameter tuple (`cursor.execute(sql,
(user_id, user_id))`); those two failed at runtime with `tuple index out of range` — a Python
string-formatting error, not a Postgres one. Mechanism: psycopg2 splices `%s` placeholders into
the query text using Python's own `%`-style string substitution internally, but ONLY when a
params argument is actually passed to `execute()`. The instant params are passed, every other
literal `%` in the query text is also interpreted as a formatting token — an un-escaped `%camp%`
reads as `%c` (a directive) followed by stray text, and the substitution engine runs out of
tuple elements trying to satisfy phantom placeholders. The third call site
(`list_camp_users`, no params argument) was unaffected — with no params passed, psycopg2 never
attempts the substitution pass, so the raw `%camp%` reaches Postgres untouched and works fine as
a LIKE pattern. This is why the bug didn't surface in this project until now: every earlier
`LIKE '%...%'` query (e.g. `get_users_with_dead_tokens`'s `error LIKE '%re-authenticate%'`) is a
literal, no-params-passed query, so the collision never fired.

**The fix (`%%camp%%`) is safe on BOTH sides of the params/no-params split** — confirmed
directly, not just inferred: for a params-passed query, psycopg2's substitution unescapes
`%%` back down to a literal `%camp%` before it reaches Postgres, restoring the intended pattern.
For a no-params query, `%%camp%%` reaches Postgres literally un-substituted — but Postgres's
`LIKE` treats two consecutive `%` wildcards as functionally identical to one (both mean "match
any sequence, including empty"), so the doubled pattern still matches exactly the same rows.
Verified this equivalence directly against local Postgres 18.4 (`'campfire' LIKE '%%camp%%'`
returns true) before relying on it.

**Action for future batches:** any LIKE/ILIKE pattern with a literal `%` wildcard, in a query
that will EVER be called with a bound-parameters tuple, needs the wildcard doubled to `%%` —
even if today's call site happens to pass no params, since a future caller might. SQLite's `?`
paramstyle has no equivalent collision (its parameter binding doesn't reuse Python's `%`
operator), so this is Postgres/psycopg2-specific and invisible when only testing against
SQLite — exactly the kind of thing this catalog exists to catch before it reaches a live query
in anger.

### Named finding (not a translation issue): `get_hidden_judge_relevance_rows`'s action-items query is broken on BOTH backends — a pre-existing application bug, mirrored faithfully rather than fixed

Found writing the dual-backend test for this method (2026-07-22): its `action_items` query
selects a `source_sender` column. Checked both schemas directly (`PRAGMA table_info` on SQLite,
the Postgres migration SQL) — `action_items` has never had a `source_sender` column on EITHER
backend; only `pending_events` does (added by a 2026-ish `ALTER TABLE` migration that was never
mirrored onto `action_items`, apparently because action items don't carry a "sender" concept the
way calendar events do). The query raises on every call, is silently caught by the method's own
`try/except` fail-safe, and the function always returns an empty `actions` contribution — the
`events` half works fine and returns real rows. This reproduces byte-for-byte identically on
SQLite and Postgres, so it is NOT something this migration introduced or needs to translate
differently; it predates the migration entirely.

**Per this project's standing "mirror, don't fix" rule** (see the `get_pending_drips`
divergence, an earlier instance of the same principle): `database_pg.py`'s translation
reproduces the exact same query shape, including the same latent bug, rather than silently
fixing it as a side effect of migration work. The dual-backend test for this method
(`test_get_hidden_judge_relevance_rows`) asserts the ACTUAL current behavior (events-only, one
row) with a docstring explaining why, rather than the behavior a reader might assume was
intended. Fixing the real gap (adding `source_sender` to `action_items`, or dropping it from the
query) is a `database.py` product decision outside this migration's scope — flagged here for
whoever owns that surface, not silently patched.

### ✅ RESOLVED 2026-07-26 (was ⚠️ MUST-FIX-BEFORE-CUTOVER): `delete_user` is 100% broken under Postgres for every normal user — `households` is missing from its cleanup list, and real FK enforcement (§2.2) turns that gap into a hard failure

Found writing the dual-backend test for `delete_user` (2026-07-22) — this is the single most
severe finding of the whole Phase 1 effort so far, more actionable than a routine gotcha, so it
gets its own flagged entry rather than folding into the numbered catalog.

**The mechanism:** `create_user` auto-creates a 1-person `households` row for every new
signup (matching the multi-account household model — see this repo's root `CLAUDE.md`), whose
`households.primary_user_id` column is `TEXT NOT NULL REFERENCES users(id)` with no `ON DELETE`
clause. `delete_user`'s hard-coded `user_id_tables` list — the tables it walks and deletes
`WHERE user_id = ?` from before finally deleting the `users` row itself — has never included
`households`. Under SQLite (§2.2: FK enforcement is OFF by default, every `REFERENCES` clause in
this schema is decorative), this silently "succeeds": the user row disappears, the household row
is left behind, now pointing at a `user_id` that no longer exists. Under Postgres, `REFERENCES`
is enforced for real, so the final `DELETE FROM users WHERE id = %s` raises
`psycopg2.errors.ForeignKeyViolation` (SQLSTATE `23503`) — **every time**, for **any** user, not
an edge case. Confirmed directly against both local Postgres 18.4 and the real Render dev
instance.

**Why this is severe, not just another translation nuance:** every signed-up user has a
household (the backfill made this universal), so this isn't a rare interaction — it is *the*
normal case.

**Correction (2026-07-26), after the hub independently verified this finding and asked two
follow-up questions this doc originally answered imprecisely:**

1. **Does today's SQLite-backed production account deletion actually succeed?** Yes. `db =
   Database()` in `/account/delete` (`web_server.py:5558`) calls the real SQLite
   `database.py:delete_user`, and SQLite never enforces `REFERENCES` (§2.2) — the DELETE
   statements run clean, `cursor.rowcount > 0` on the final `users` delete, the method returns
   `True`, and the `try/except` around it (`web_server.py:5588-5593`) never fires FOR THIS
   REASON. **Self-service account deletion is NOT broken for real customers today.** It silently
   leaves an orphaned `households` row behind (a real, accumulating data-integrity artifact —
   dead `primary_user_id` pointing at a deleted user), but that's invisible today, not a live
   product failure. The "we hit an error, email us" flash message is a generic catch-all for
   ANY exception in that block (a genuinely unrelated DB error, a locked SQLite file, etc.) —
   it is not something the `households` gap currently triggers. This is a **cutover blocker**,
   not a **live incident**.
2. **Is `/admin/delete-user/<email>` a call site of `delete_user`, and could it 500 the
   worker?** This doc's earlier wording was wrong to call it a call site — **it isn't one.**
   `admin_delete_user` (`web_server.py:21431`) has its own separate, hand-rolled inline deletion
   block (`import sqlite3` + raw `db._connection()` + a DIFFERENT, independently-stale table
   list that still says `oauth_tokens`/`drip_log` — table names that were renamed to
   `user_tokens`/`user_drips` at some point and no longer exist; each DELETE is wrapped in
   `except sqlite3.OperationalError: pass`, so those two now silently no-op). This route also
   never touches `households`. Net effect: under today's SQLite production this endpoint always
   returns `200 {'status': 'deleted', ...}` — it does NOT 500 — while leaving MORE orphaned
   data than `delete_user` does (both `user_tokens`/`user_drips` rows AND the `households` row
   survive). Separately, even if it did raise: an uncaught exception in a Flask view returns a
   500 HTTP response for that one request via Werkzeug's WSGI-boundary handling — it does not
   crash or kill the gunicorn worker process; the worker keeps serving subsequent requests
   normally. This route is gated on `ADMIN_KEY` (fails closed, per this repo's standard admin
   pattern), so it isn't publicly reachable either way. This route is raw inline SQLite-specific
   code in `web_server.py`, entirely outside `database.py`/`database_pg.py` — it's part of the
   already-tracked §2.13 "`web_server.py` bypasses `database.py` in ~35+ places" scope, not
   something this Phase 1 method-translation pass touches. Fixing its stale table list and
   missing `households` cleanup is a separate, smaller, pre-existing cleanup item — flagged here
   for whoever picks up §2.13, not bundled into the `delete_user` product decision above.

**Deliberately NOT fixed here, per this project's mirror-don't-fix rule** — `database_pg.py`'s
`delete_user` reproduces `database.py`'s exact table list (including the missing `households`
entry) rather than silently patching in extra cleanup logic. The right fix is a genuine product
decision this migration shouldn't make unilaterally: does deleting a solo household's owner
delete the household row too? What happens to a *paired* household's primary user (does the
partner become primary, or does deletion get refused)? That's `database.py`/product-owner
territory, not a translation call.

**How the divergence is captured in tests:** `test_delete_user_removes_row_and_child_data` in
`tests/test_database_dual.py` branches per backend — SQLite asserts the current (silently
orphan-producing) success path, Postgres asserts `pytest.raises` on the FK violation — rather
than asserting a uniform outcome the method cannot actually deliver on both backends today. This
mirrors the same honesty principle as the `get_hidden_judge_relevance_rows` finding above and
the `get_pending_drips` divergence: the test documents reality, not intent.

**Product decision made (2026-07-26, by the hub) — ready to implement as its own change, NOT
bundled into this migration:**

- **Solo household (1 member):** `delete_user` also deletes the `households` row. It's an empty
  container at that point — no data loss.
- **Paired household (2 members):** the household row must NOT be deleted — the remaining
  member is a live paying customer whose data (kids, events, dismissals — everything scoped to
  `household_id`) lives there. Instead, reuse the EXISTING unpair semantics
  (`/admin/household/unpair`'s underlying logic in `web_server.py`/`database.py`): promote the
  remaining member to primary, repoint `households.primary_user_id` to them, and drop the
  billing tier back to `individual`. **Do not reinvent this path** — there must be exactly one
  code path for "a household loses a member," whether triggered by admin unpair or by user
  deletion.
- **Hard invariant to test for:** deleting a shared household out from under an active second
  parent must be IMPOSSIBLE. Whoever implements this needs a dedicated test pinning exactly
  that — a paired household's non-deleted member must retain their household, their kids, and
  their data after the other member calls `delete_user`.

This needs its own commit, its own review, and its own dual-backend tests — updating
`database.py` and `database_pg.py` together, since it's a real behavior change, not a
translation.

**Confirmed by direct reproduction (2026-07-26), not just code-reading, after the hub asked
this exact question a second time because the earlier phrasing read ambiguously:** built a
throwaway SQLite DB with the real `Database` class, called `create_user()` (which auto-creates
a 1-person household exactly like production), then called `delete_user()` — the exact call
`/account/delete` makes. Result: `delete_user()` returns `True`, raises nothing, the `users` row
is gone, and the `households` row survives with `primary_user_id` now pointing at a deleted
user. **Self-service account deletion succeeds today, for real customers, on SQLite-backed
production. It is not broken.** It silently leaks the orphan `households` row — invisible,
nobody currently notices, a real but low-urgency data-integrity artifact — which is a
cutover-blocker-priority issue, not a live incident or compliance problem. The "we hit an error,
email us" flash message some users may have seen is a generic catch-all for a DIFFERENT,
unrelated exception (a locked SQLite file, a disk error) — confirmed this by reading the route:
the `try/except` at `web_server.py:5588-5593` wraps ONLY the `delete_user()` call (the earlier
Stripe-cancel and Google-token-revoke steps each have their own separate `try/except` further up
the same function), and `grep -rn "PRAGMA foreign_keys"` across every `.py` file in this repo
returns zero matches — FK enforcement is never turned on anywhere, not just in the one
`_connection()` call site checked earlier, closing off any path by which this specific gap could
raise today. For PAIRED households specifically: the same no-FK-enforcement mechanism means a
delete would also succeed without raising there too (by the identical logic), but that exact
scenario was not separately reproduced here — worth confirming as part of implementing the
priority-3 fix below, not assumed by extrapolation from the solo case.

**RESOLVED (2026-07-26): implemented per the hub's product decision above, in both
`database.py` and `database_pg.py` together (a real behavior change, not a translation — its
own review, as requested).** `delete_user` now:

- **Solo household:** deletes the `households` row alongside the user.
- **Paired household:** never deletes the household row. If the departing user was primary,
  promotes the remaining active member (repoints `households.primary_user_id`, sets their
  `role = 'primary'`). Billing is deliberately left untouched — per the hub's answer to the
  clarifying question this fix surfaced (see below), `cancel_subscription_on_account_delete`
  (`billing.py:560`) already alerts the founder to review the tier by hand when a paired
  household loses a member, and auto-reverting it here would race ahead of that manual review.

**A genuine mid-implementation discovery, found by testing rather than assumed: the fix as
scoped by the original product decision wasn't sufficient on its own.** Checking every household
by `users.household_id` (the user's CURRENT household) missed a real, already-existing
production pattern: `_handle_pair_callback` (`auth.py:572`) calls `create_user()` for every new
invited partner — which auto-creates a SOLO household with them as primary — and THEN
immediately repoints them into the inviter's shared household via `update_user(household_id=
invite['household_id'], role='partner')`. The partner's original auto-created solo household is
never cleaned up; it sits abandoned, still `primary_user_id`-referencing them, forever. **Every
invited partner in production today carries one of these.** A first-pass implementation that
only looked at `users.household_id` still hit `ForeignKeyViolation` under Postgres for exactly
this — the ordinary, common case of a paired partner deleting their account — caught immediately
by the dual-backend test for that scenario failing on the Postgres side. Fixed by broadening the
lookup: `delete_user` now finds every `households` row where `primary_user_id = this user`
(via `SELECT id FROM households WHERE primary_user_id = ?`), not just their current one, and
applies the same solo-delete/paired-promote logic to each. This one query change handles both
the user's real current household AND any abandoned pairing-flow orphan in a single pass,
without touching `auth.py`'s pairing flow at all — a narrower, more defensive fix than also
patching the pairing flow to clean up after itself (which remains a real, smaller, independent
cleanup opportunity for whoever next touches `_handle_pair_callback`, not folded into this
change).

**Two clarifying questions asked and answered before writing any code** (both decisions
recorded here for the implementation's rationale, not left implicit): (1) who promotes the
remaining partner to primary when the departing user IS the primary — decided: build it as new,
tested logic in this fix, since no existing code path does this today (`/admin/household/unpair`
only handles removing a *non-primary* partner; it never repoints `primary_user_id`); (2) should
`delete_user` auto-revert the household's billing tier to `individual` — decided: no, leave it
untouched, since `cancel_subscription_on_account_delete` already has a deliberate,
founder-reviewed manual process for this exact scenario (a prior-incident-driven safety valve,
not an oversight) and automating it here would risk racing ahead of that review.

**Hard invariant, tested and confirmed on both backends plus the real Render dev instance:**
deleting a shared household out from under an active second parent is impossible —
`test_delete_user_paired_primary_leaves_partner_promoted` and
`test_delete_user_paired_partner_leaves_household_survives_untouched` (which specifically
builds its partner the same way `_handle_pair_callback` does in production, to actually exercise
the orphan-cleanup fix rather than a simplified test-only shape) both assert the household
survives, the correct member ends up primary, and the surviving member's kids/data are intact.
`test_delete_user_no_current_household_id_still_cleans_up_owned_household` confirms the
`primary_user_id`-keyed lookup (not `household_id`-keyed) actually matters — a user whose
`household_id` was nulled out still has their owned household found and cleaned up.

Full test suite: `test_database_dual.py` + `test_schema_drift.py` +
`test_relative_date_translation.py` all green against local Postgres 18.4 and the real Render
dev instance; the full local (SQLite) suite is green with zero regressions
(`tests/test_deletion_flow.py`'s existing 27 tests, which exercise `delete_user` from the real
`/account/delete` flow, all still pass unchanged).

---

## 3. Row counts — done

Alix provided the `ADMIN_KEY` directly in-session for this one read-only query. It was used
only for the query below and was not written to any file, script, or commit — it's not
retained anywhere in this repo. Real prod counts are folded into §1's tables above.

Query used (also saved at `docs/handoffs/postgres_migration_rowcount_query.sql` for reuse —
regenerate it if the table list in `database.py` changes):

```
curl -s -X POST "https://dailynest.io/admin/sql?key=$ADMIN_KEY" \
  --data-urlencode "q=$(cat docs/handoffs/postgres_migration_rowcount_query.sql)"
```

(Note the `key=` must be on the URL, not in the POST body — see the `/admin/sql` gotcha noted
in §0.)

**Implication for Phase 2:** total database size is 392,809 rows across 67 tables — comfortably
small. A one-shot dump-and-load backfill is fine; no chunking/sharding strategy is needed. The
verification pass (row-count diff + content spot-check) can run a full diff on every table,
not just a sample, given this size — sampling was a hedge for a scenario ("what if some table
is huge") that turned out not to apply. The two large tables (`claude_calls` ~122K,
`capture_log` ~107K rows) are still worth a retention-policy conversation with the advisor hub,
but that's independent of whether the migration itself can handle their current size (it can,
trivially).

---

## 4. Proposed cutover strategy

### Phase 1 — Provision + schema + migration tooling

- Render Postgres, lowest tier to start (founder cost decision — loop in Alix/advisor hub
  before provisioning, per the brief; this is a paid resource I won't create silently). **Done
  2026-07-18** — `dailynest_dev_pg`, Ohio region, dev-only. **Postgres version is now a pinned
  fact, not a footnote: the dev instance is 18.4, so 18.x is this project's target Postgres
  version going forward. The eventual production instance must be created as 18.x explicitly
  when that day comes — never "whatever Render defaults to" at creation time, since Render's
  default can drift between now and Phase 4.** Local dev/test Postgres upgraded from 16.14 to
  18.4 the same day to match (`brew install postgresql@18`, `dailynest_dev`/`dailynest_test`
  recreated on it, both migrations + the full dual-backend suite re-verified — see §5).
- **Alembic** for schema migrations going forward, per the brief's recommendation — standard
  choice for Flask, and it replaces the `try/except ALTER TABLE` idiom with real versioned
  migrations. First migration generates the *current* (final) shape of all 67 tables directly
  (§2.1 — don't replay SQLite's incremental history).
- `database.py` keeps its public method signatures; swap `sqlite3` for `psycopg2` (or
  SQLAlchemy Core — decide based on how much the parameter-style difference
  (`?` positional vs `%s`/named) touches call sites; either is fine, don't introduce a full
  ORM per the brief).
- Add connection pooling (§2.12) as part of this swap, not after.
- Translate the ~5 upsert sites, ~4 `INSERT OR REPLACE` sites, ~23 `INSERT OR IGNORE` sites
  (§2.3), and the relative-date SQL (§2.4) — this last one is the long pole, budget
  accordingly.
- Stand up a Postgres-backed test path (§2.15) so the translated `database.py` has real test
  coverage before Phase 2 touches any real data.
- Audit `web_server.py`'s ~35 inline-SQL admin routes (§2.13) — translate what's
  straightforward now, track the rest as a Phase 1.5 list.

### Phase 2 — Backfill + verification, SQLite still authoritative

- One-time backfill script: read every row from SQLite, write to Postgres, per table.
- Run the FK orphan-scan (§2.2) against SQLite *before* backfilling, decide row-by-row how to
  handle any orphans found, document the decision.
- Verification pass: per-table row-count diff (exact match required) + content spot-check.
  Given the real counts from §3 (392,809 rows total, largest table ~122K), a full field-by-
  field diff on every table is affordable — no sampling needed anywhere in this dataset.
- Nothing reads from Postgres in production yet.

**Started 2026-07-30, after explicit hub go-ahead** (this is the first Phase 2 work — the prior
autonomy grant covered Phase 1 only, and the hub separately confirmed on this date that backfill
itself, being read-only against SQLite, is safe to build and run anytime; Phase 3's dual-write is
the part gated on the September burn-in, see below).

**Orphan status, re-confirmed live by the hub on 2026-07-30 (the July 18 numbers were stale):**
`pending_events`, `action_items`, `digest_history`, `processed_emails`, and `watched_senders` are
now all at ZERO orphans. What remains: 22 `user_tokens` rows, 3 `children` rows, 2 `digest_jobs`
rows — roughly 1-2 distinct deleted users behind them, mostly dead encrypted-token rows for
accounts that no longer exist. **Decision: do not block backfill on this.** Backfill runs with
skip-and-log — every skipped row logged with table + user_id + the offending FK value, folded
into this script's own verification report rather than a separate manual step. The leftover rows
are dead data; cleanup happens later via a small, separately-approved script — not bundled into
backfill.

**Built: `scripts/postgres_backfill.py`.** Generic, schema-driven — derives table insert order via
topological sort over Postgres's real FK constraints (introspected from `information_schema`, not
hand-maintained) and skip-and-logs any row whose FK doesn't resolve, rather than hardcoding the
specific tables the July/July-30 scans happened to find. Every table's parent-key set
(`users.id`, `households.id`, `digest_parents.parent_id`, `radar_items.item_id`,
`observations.obs_id`) is read from SQLite up front, so dry-run's skip predictions are exact
without ever writing to Postgres — a row's FK validity is known before any INSERT is attempted,
not discovered by catching a runtime violation. `--execute` additionally wraps every insert in a
`SAVEPOINT` so anything the precheck didn't anticipate only drops that one row, never the whole
table's batch. IDENTITY columns (33 of them, all named `id`, replacing SQLite's
`INTEGER PRIMARY KEY AUTOINCREMENT`) are backfilled with the SQLite row's own id via
`INSERT ... OVERRIDING SYSTEM VALUE`, then each table's identity sequence is bumped to `MAX(id)`
once via `pg_get_serial_sequence` + `setval` — confirmed directly (not assumed) that skipping this
step leaves the sequence unmoved and a later default-id insert would collide. An independent
verification pass runs automatically after `--execute`: re-queries the ACTUAL Postgres row count
per table (not this script's own insert/skip counters) and compares against
`source_count - skipped_count`, non-zero-exiting on any shortfall — this is the plan's
"per-table row-count diff (exact match required)" step, run automatically rather than left as a
separate manual task someone has to remember.

**Tested locally, not yet run against real data.** Built a throwaway SQLite DB (via the real
`Database` class) with two paired users (one carrying the same abandoned-solo-household pattern
`delete_user`'s fix had to account for), a child, an orphaned `user_tokens` row (references a
`user_id` that doesn't exist), and two `claude_calls` rows (to exercise the IDENTITY-column path)
— ran dry-run and `--execute` against the local `dailynest_test` Postgres instance. Confirmed: the
topological order places every parent table before its dependents (asserted directly, not
eyeballed — `users` before `households`/`children`/`user_tokens`, `digest_parents` before
`item_assignments`, `radar_items`/`observations` before `obs_links`); the orphaned row was skipped
and logged, not inserted; both `claude_calls` rows landed with their original ids (1, 2) and the
sequence's `nextval()` correctly returned 3 afterward; the verification pass reported clean; and —
confirmed directly, not assumed — opening the SQLite source with `mode=ro` genuinely blocks a
write attempt at the driver level (`sqlite3.OperationalError: attempt to write a readonly
database`), not just "the code happens not to call .commit()." Local `dailynest_test` Postgres
data cleaned up after each test run.

**Practical execution path — recorded because it isn't obvious from the code alone:** this script
must run ON RENDER, not from a laptop — the production SQLite file only exists on the web
service's persistent disk (`/var/data/dailynest.db`), and there is no path from this working
environment to that disk or to the `ADMIN_KEY` (by design; never handed over, per house rule).
Also: `render.yaml`'s `autoDeploy: false` (the founder's 2026-07-29 call) means this script isn't
live anywhere until it's manually deployed — merging it to `main` is necessary but not sufficient.
The report file defaults to `/tmp/dailynest_backfill_reports/` (deliberately outside the git repo
— the skip log carries real `user_id`s once this runs for real; it must never be committed to git
as-is). **Not yet run against `dailynest_dev_pg` or any real data** — next step is deploying this
script and running it (dry-run first) against the real production SQLite file, targeting the
existing `dailynest_dev_pg` instance (confirmed clean — 0 rows in `users`/`households`/
`pending_events` as of this check — no prior test-run contamination to worry about) as the
rehearsal target, before any real production-tier Postgres instance is provisioned closer to
actual Phase 4 cutover.

### Phase 3 — Dual-write, SQLite still authoritative for reads

- Every write path (`database.py`'s public methods) writes to both stores.
- Run for a real observation window (days), verification pass from Phase 2 running
  continuously to catch drift.
- This is where any write path Phase 1's translation missed shows up as a diff, not a silent
  gap — that's the point of running it for days, not hours.

**Sequencing constraint from the hub, 2026-07-30, non-negotiable:** Phase 3 must NOT start
during the fall email crunch — back-to-school capture (CA ~Aug 10, NYC early September) is the
company's critical seasonal window, and dual-write means adding a second database to every
production write path, which is not an acceptable risk to introduce during it. Plan Phase 3 to
start only after the September burn-in is confirmed green. **The dual-write CODE can be built
now** (per the same go-ahead that authorized Phase 2) — it just must not be turned on (no live
double-write) until that window has passed. Whatever kill-switch/flag idiom gates this should
default OFF and stay OFF through back-to-school, same house pattern as
`MEMBERSHIP_ORG_FILTER_ENABLED`/`REFERRAL_FLOW_ENABLED` elsewhere in this codebase.

**Phase 3 shim built 2026-07-30 (dark, per the charter — not enabled).** `dual_write.py`:
`DualWriteDatabase` wraps a primary `Database` (SQLite, stays authoritative for every read) and
mirrors calls to a secondary `PostgresDatabase` only for methods in a curated `WRITE_METHODS`
allowlist, only when `DUAL_WRITE_ENABLED` (default OFF, read at call time) is on. With the switch
off this class is fully inert — no eager Postgres import, no connection ever opened, single
pass-through per call. Registered in `/admin/flags` (`_KNOWN_FLAGS` in `web_server.py`) as
`'bool'`/default-OFF, per the charter's Checkpoint 3 requirement — registering the name now is
prep, not activation.

**A real architectural finding, not assumed — surfaced before writing a single line of the
shim:** ~28 of `database.py`'s write methods generate their own primary key internally
(`str(uuid.uuid4())`, `INSERT ... RETURNING id`) with no way for a caller to supply one —
`create_user`, `add_child`, `create_entity`, `add_recipient`, `create_scan_job`,
`create_referral`, `create_digest_job`, `upsert_discovered_kid`, `upsert_extracted_entity`,
`update_kid_profile`, `upsert_class_life_entry`, `ensure_owner_parent`,
`ensure_recipient_parent`, `add_label_parent`, `create_held_digest`, `insert_household`,
`create_household_invite`, `add_to_waitlist`, `add_watched_sender`, `insert_briefing_snapshot`,
`insert_draft_event`, `log_admin_action`, `propagate_kid_correction`,
`resolve_classification_outcomes`, `save_history_items`, `start_aggregator_run`,
`upsert_demo_funnel_lead`, and the bootstrap-only `backfill_households`. Calling both backends'
versions of one of these independently would generate the SAME conceptual row TWO DIFFERENT ids
in the two stores — confirmed directly by reading `create_user`'s body
(`user_id = str(uuid.uuid4())`, no override parameter) rather than assumed from the method name.
`users.id` in particular is the FK target for nearly every other table, so getting this wrong
would corrupt referential integrity between the two stores in a way that wouldn't necessarily
raise an error immediately. **These ~28 methods are deliberately excluded from `WRITE_METHODS`**
— not forgotten. Before any can be safely dual-written, each needs an optional `id=` override
threaded through both `database.py` and `database_pg.py` (defaulting to today's auto-generate
behavior, so no existing single-backend call site is affected), plus the shim needs a per-method
rule for capturing the primary's generated id and passing it into the secondary call. That's
real, additional work — tracked here as an explicit follow-up, not attempted in this pass.

**How the initial `WRITE_METHODS` list (153 methods) was built — mechanically cross-checked
against real source, not hand-guessed:** every public `database.py` method was scanned for (a)
the id-generation pattern above (excluded) and (b) an actual `INSERT`/`UPDATE`/`DELETE`
statement in its body — catching methods that dodge the `get_`/`list_`/`is_`/`count_`/`fetch_`/
`find_` read-prefix heuristic despite being pure reads or computations (`gate_day_stats`,
`disengaged_winback_segment`, `verify_ownership`, `camp_dated_items_health`, and a dozen more
`has_*`/`*_sent_today`/`record_*_alert` methods that read or compute without writing) — then
cross-checked against `database_pg.py`'s actual method list. That cross-check caught a real,
useful gap: six very-recently-added `database.py` methods
(`add_judge_shadow_result`, `attribute_sms_items_to_kid`, `put_judge_cached_verdict`,
`record_finding_repaired`, `undo_sms_source`, `unhide_user_submitted_judge_drops`) don't have a
`database_pg.py` counterpart yet — excluded from `WRITE_METHODS` for now and flagged here as a
residual Phase 1 gap (not blocking Phase 3, but worth a small follow-up translation batch;
`database.py` keeps growing from other sessions' concurrent work, so this kind of gap will keep
recurring and is exactly what `test_dual_write.py::test_write_methods_exist_on_both_backends`
now catches automatically going forward, rather than needing another one-time manual audit).

**Tested:** `tests/test_dual_write.py` (10 tests, stub-based — flag off never touches the
secondary or even constructs it; flag on mirrors correctly and returns the primary's result; a
secondary failure is caught, logged to `.divergences`, and never raised to the caller; a
non-write method is never mirrored regardless of flag state; the secondary is constructed lazily
and only once; the full `WRITE_METHODS` set is cross-checked against the REAL `Database` and
`PostgresDatabase` classes as a standing regression guard, not a one-time check). Plus one real
integration smoke test (not stubs): seeded the same user id directly on both a real SQLite `Database`
and a real local Postgres `PostgresDatabase` (bypassing `create_user`, one of the excluded
id-generating methods, since this test needs a matching row on both sides first), wired the real
`DualWriteDatabase` around both with the flag on, called `mark_survey_answered`, and confirmed
both backends show the updated value with zero divergences logged.

**Not yet done, deliberately, per the charter:** no `Database()` call site in `web_server.py` has
been changed to actually construct a `DualWriteDatabase` — that wiring (hundreds of call sites)
is a separate, later step that only matters once the flag is meant to be flippable for real,
closer to Checkpoint 3. This session's scope was the shim mechanism itself, proven correct and
merged dark.

### Cutover checklist — acceptance criteria (added 2026-07-18, per hub directive)

Gates Phase 4, not a Phase in itself. Each criterion should be provable the same way
everything else this week has been — measured against the real target instance, not assumed
because local testing passed.

- **Connection pooling — measured, not assumed.** §2.12 predicted pooling would matter once
  Postgres was real network latency instead of a local Unix socket; the first real-instance
  test run confirmed it (dual-backend suite: ~2.4s local Unix-socket vs 26.59s against the
  real Render instance in Ohio — see §5's provisioning entry). **Acceptance criterion:**
  Postgres-parametrized tests in `tests/test_database_dual.py` must average **under 2 seconds
  per test** against the real target instance. Two data points now, both under threshold: 21
  methods (16 postgres-parametrized tests) at ~1.66s/test (2026-07-18, first measurement), 34
  methods (34 postgres-parametrized tests, pending_events/action_items batch added) at
  ~1.82s/test (2026-07-18, 62.02s / 34 — see §5). Trending toward the ceiling as the suite
  grows, worth watching rather than raising the threshold reactively — if the per-test average
  keeps climbing as more methods are added, that's a real signal to revisit pool sizing
  (`PG_POOL_MIN`/`PG_POOL_MAX` in `database_pg.py`), not just the number in this checklist.
  This is a pooling-health regression guard: a pool silently disabled or misconfigured (e.g.,
  falling back to a fresh TCP+auth handshake per call) would push this well past 2s/test, so a
  passing number is direct evidence pooling is actually doing its job, not just present in the
  code. Proposed threshold, not yet hub-reviewed — revisit as the test suite grows past the
  current 34-method slice, since more tests touching
  more tables changes the average in ways unrelated to pooling health.
- **UTC-anchoring — every relative-date expression, proven at an extreme timezone, not just
  the default one.** §2.4's timezone finding (Postgres's `NOW()`/`CURRENT_DATE` are session-
  timezone-dependent; SQLite's equivalents are unconditionally UTC) is exactly the kind of bug
  that passes every test run at a "normal" timezone and only shows up in production at the
  wrong hour of the wrong day. **Acceptance criterion:** `tests/test_relative_date_translation.py`
  (or its successor, if the translated-method test suites absorb these checks directly) must
  pass with the test session forced to a timezone offset that would expose the bug if it
  existed — `Pacific/Kiritimati` (UTC+14) is what caught it originally and is a fine standing
  choice, but any offset at least ±12h from UTC works; the point is picking an offset extreme
  enough that "happened to work by coincidence" isn't a passing explanation. Every translated
  method that touches a relative-date pattern (§2.4's catalog) must use the
  `(NOW() AT TIME ZONE 'UTC')` anchor, not bare `NOW()`/`CURRENT_DATE`/`CURRENT_TIMESTAMP` —
  this criterion exists to keep that true as translation continues past this session, not just
  to confirm it was true on 2026-07-18.
- **Schema parity** — table count, index count, and constraint types match between whatever's
  being cut over from and to, verified by direct introspection (as done for local-vs-Render
  in §5), not just "the migration ran without an error."
- **FK orphan-scan clean** (§2.2) — either zero orphans, or every orphan has a documented,
  hub-approved resolution (per §5's "FK orphan-scan results" and the `ON DELETE` proposal),
  before Phase 2's backfill runs against real data.
- **Full test suite green** on both backends, not just the migration-specific slice —
  `pytest tests/` (SQLite, the existing suite) and `pytest tests/test_database_dual.py` with
  `DATABASE_URL` pointed at the target Postgres instance, both exit 0.

### Phase 4 — Cutover (requires advisor hub go-ahead, not my call)

- Flip reads to Postgres behind a kill-switch env flag (house idiom: default OFF, read at call
  time, one flip reverts to SQLite) — same idiom as `MEMBERSHIP_ORG_FILTER_ENABLED` /
  `REFERRAL_FLOW_ENABLED` elsewhere in this codebase. Only flip this with an explicit go-ahead
  from the advisor hub — this is the one step in the whole project that isn't mine to call.
- Keep dual-write running through a burn-in period after cutover so SQLite stays a live
  rollback target, not a stale snapshot.
- Schedule the flip deliberately (brief's instruction) — this is a bigger event than a normal
  push, tell the advisor hub the planned window in advance.

### Phase 5 — Cleanup

- Retire the SQLite disk (after the advisor-hub-approved retention period — not deleted at
  cutover).
- Update `render.yaml`, and update this repo's `CLAUDE.md` sections that go stale: "Render
  disks are 1:1 with a service" note, the deploy-blackout guidance (Postgres removes the
  single-instance constraint that caused the blackout window in the first place — worth
  re-verifying the blackout policy is still needed at all once this ships).
- **`backup_service.py` recommendation:** retire it in favor of Postgres's native continuous
  backups + PITR, once Phase 4's burn-in proves those reliable. Reasoning: the R2 pipeline is
  built specifically around SQLite's `conn.backup()` online-backup API (§2.14) — it has no
  meaning once SQLite is gone, and re-purposing it (e.g., pointing it at a `pg_dump`) would
  just be reinventing what Render Postgres already provides as a product feature, which is the
  entire point of this migration per the brief's motivation #2. Don't repurpose; retire
  cleanly once burn-in is proven, document the retirement in the Production Log per usual
  protocol.
- Translate or retire the `web_server.py` admin-route stragglers and `scripts/` bypass files
  from §2.13/§2.14 that are still live.

---

## 5. Phase 1 progress log (2026-07-17)

### Local dev/test Postgres (not the Render prod instance — no cost, no sign-off needed)

- PostgreSQL 16.14 installed via Homebrew (`brew install postgresql@16`), running as a
  `brew services` background service.
- Two local databases: `dailynest_dev` (scratch/manual testing) and `dailynest_test`
  (what `tests/test_database_pg.py` runs against).
- This is developer tooling on the machine this session ran on, not shared infrastructure —
  whoever picks this up next on a different machine needs to redo this setup (5 minutes:
  `brew install postgresql@16 && brew services start postgresql@16 && createdb dailynest_dev
  && createdb dailynest_test`).

### Alembic — schema migration tooling

- `alembic.ini` + `migrations/env.py` at repo root, `DATABASE_URL` read from the environment
  at call time (house idiom, same as `ADMIN_KEY`/`DATABASE_PATH` elsewhere) — never
  hardcoded, never committed. `postgres://` is normalized to `postgresql://` for
  SQLAlchemy's URL parser (Render's `DATABASE_URL` uses the former).
- No ORM models — `target_metadata = None`, migrations are hand-written DDL via
  `op.execute()`. This matches the brief's explicit instruction against introducing an ORM.
- `migrations/versions/0001_initial_schema.py` — the first (and so far only) revision.
  Reads `migrations/sql/0001_initial_schema.sql` (the full 67-table DDL, translated from the
  live SQLite schema per §0/§1, with the gotcha fixes from §2 baked in — see that file's own
  header comment for the complete list of translation rules applied), splits it into
  individual statements (stripping `--` comments first — the file has a couple of
  documentation comments containing semicolons, which broke the split before this fix), and
  executes each via `op.execute()`. `downgrade()` drops exactly the tables this revision
  created (table-by-table, not `DROP SCHEMA CASCADE` — this will run against a shared Render
  Postgres instance eventually, not a throwaway schema).
- **Verified against `dailynest_dev`:** `alembic upgrade head` → 67 tables + `alembic_version`
  = 68 relations, 132 non-pkey indexes, zero errors. `alembic downgrade base` → back to 1
  table (`alembic_version`, correctly untouched — that's Alembic's own bookkeeping).
  `alembic upgrade head` again → back to 68. Full round-trip confirmed working, not just
  "ran once and looked okay."
- **One real bug caught by this verification, not by reading the DDL** (now §2.16 in the
  gotcha catalog): Postgres requires every column in a composite `PRIMARY KEY` to be `NOT
  NULL`; SQLite doesn't enforce this. Four tables (`processed_emails`, `pdf_retry_queue`,
  `camp_backfill_queue`, `detected_camps`) have a nullable component in their composite key —
  `processed_emails.user_id` nullable for "legacy single-user mode" is a live code path, not
  dead code. Fixed by changing those four tables' `PRIMARY KEY` to `UNIQUE` (preserves the
  actual SQLite behavior — NULLs never conflict with each other in either engine — without
  changing semantics). Confirmed via grep that no other table has a foreign key pointing at
  any of these four, so the downgrade from PK to UNIQUE is safe.

### `database_pg.py` — Postgres driver vertical slice

A **parallel** implementation, not a replacement — `database.py` (SQLite) stays untouched and
authoritative through Phase 3, nothing in production imports this new module. Built this way
specifically because Phase 3 (dual-write) needs both engines callable side by side; trying to
make one 14,359-line file conditionally support both drivers via `if`-branches everywhere
would be a much bigger, much riskier change than the brief's "don't let this become a
rewrite" instruction allows. The plan is for this file (renamed) to become `database.py`
itself once Phase 4/5 retire SQLite.

**50 of `database.py`'s 364 methods translated as of 2026-07-18** (updated from the original
21 — see the pending_events/action_items batch below). First 21 chosen to exercise every
upsert gotcha in §2.3 against a real Postgres, not just the easy plain-CRUD methods:

- Full `users` CRUD group: `create_user`, `get_user`, `get_user_by_email`,
  `get_user_by_google_id`, `update_user`, `update_user_billing`,
  `get_user_by_stripe_customer`, `get_active_users`.
- `get_active_households` + a partial `households` (`insert_household`, `fetch_household` —
  only what `create_user`'s side effect needs, not the full households API).
- Token management: `upsert_user_tokens` (the `ON CONFLICT ... DO UPDATE` case — SQLite's
  modern upsert syntax ports to Postgres almost verbatim), `get_user_tokens`,
  `delete_user_tokens`.
- Stripe webhook idempotency: `is_stripe_event_processed`, `mark_stripe_event_processed`
  (the `INSERT OR IGNORE` case — translates to `ON CONFLICT (event_id) DO NOTHING`).
- Processed-emails dedupe: `is_email_processed`, `mark_email_processed` (the `INSERT OR
  REPLACE` case — the trickiest of the three, and the one that surfaced §2.16's nullable-PK
  bug).

**Second batch, added 2026-07-18 (29 more methods, 50 total): the full read/lifecycle surface
of `pending_events` and `action_items`**, chosen because they're the two other hot-write core
tables (§1) and because several of their methods are exactly where §2.4's relative-date
catalog needed to prove itself against real translated code, not just standalone SQL:
`get_user_children` (partial `children` support, needed as a dependency — first real exercise
of §2.8's JSON-blob-as-TEXT columns), `count_pending_events_per_child`, `find_pending_event_id`,
`get_pending_event`, `get_unconfirmed_events`, `get_dismissed_titles`, `get_dismissed_items`,
`get_dismissed_items_detailed`, `get_imminent_dismissed_events`, `get_week_ahead_events`,
`confirm_event`, `is_event_confirmed`, `is_event_dismissed`, `dismiss_event`, `undismiss_event`,
`mark_event_hidden`, `unhide_event`, `is_event_hidden`, `get_action_item`,
`update_item_attribution_and_date`, `mark_action_done`, `mark_action_undone`, `is_action_done`,
`is_action_dismissed`, `dismiss_action_item`, `undismiss_action_item`, `get_done_actions`,
`get_open_decisions`, `get_open_action_items`, `mark_action_hidden`, `unhide_action`,
`is_action_hidden`.

**Update 2026-07-19: `add_pending_event` and `add_action_item` are now translated too** —
deferred out of the original batch specifically because of their dependency chain, then done
as their own dedicated pass, exactly as planned. **62 of `database.py`'s 364 methods
translated as of this update** (56 in `database_pg.py` + the earlier count — see that file's
own status footer for the authoritative number, obtained via `grep -c`, not hand-counted,
after this session's own arithmetic slip in the first count — see below).

Dependency chain translated first: `get_pending_or_dismissed_discovered_kid_names` (new),
`_resolve_to_existing_child` (the 4-tier kid-name resolver — exact match, first-token match,
keyword/nickname-column match, nickname dictionary with its pending/dismissed guard — pure
Python over already-translated reads, no new SQL), `_resolve_canonical_kid_name`,
`_canonicalize_for_write`. External pure-Python modules (`title_utils.clean_event_title`,
`kid_nicknames.find_class`, `activity_normalize.demote_overtagged_camp`) imported as-is —
confirmed no DB dependency before assuming that, not just assumed.

**`add_pending_event`'s `INSERT OR IGNORE` targets an EXPRESSION unique index
(`idx_pending_events_dedup`), not a plain column list** — the trickiest single translation
in this batch. Postgres's `ON CONFLICT` target must list the exact same expressions the index
was built on (verified directly against real Postgres — a scratch insert/conflict test —
*before* writing the method, not after debugging a failure). `_pending_events_date_sql`/
`_pending_events_title_sql` (the same pure SQL-fragment builders the SQLite schema's own index
definition uses) are imported and reused, called with `'%s'` instead of `'?'`. The re-scan
drift-dedup pass's relative-date query (`datetime('now', '-5 minutes')`) applies §2.4's
catalog directly. `add_action_item`'s four-stage dedup pipeline (exact-email, exact-twin,
amount-signature, fuzzy word-overlap) has no expression-index equivalent to worry about —
dedup there is entirely application-level Python-then-conditional-INSERT, so it translated
more directly once its helper functions (`_kid_scope_set`, `_extract_payment_amount`,
`_action_tasks_are_similar`, all pure) were confirmed reusable.

**12 new tests added**, specifically targeting dedup correctness (the actual risk in this
batch, not basic CRUD): same-date/similar-title collapse for events, different-date
non-collapse, kid-name canonicalization for both tables, and one test per `add_action_item`
dedup stage including the cross-kid guard (two different kids' same-amount same-day payments
must NOT merge despite matching on amount). All pass on both backends, both locally and
against the real Render instance, first run — the upfront expression-index verification
caught what would otherwise have been the batch's most likely failure point before it ever
became a failing test.

**Two new gotchas found by this batch, not by reading the source beforehand** — both added to
the catalog as §2.17 and §2.18: Postgres refuses to compare a `TEXT` column (`start_time`,
`end_time`) against a computed `date`/`timestamp` value, where SQLite's dynamic typing did
this silently as a string comparison; and `substr()` needs an explicit `::text` cast when its
argument is a real `TIMESTAMP` column (`created_at`), not just when it's already `TEXT`
(refines §2.9, doesn't contradict it). Both found by the translated tests actually failing
against real Postgres — this is now three sessions in a row (§2.16, §2.17, §2.18) where a
gotcha only surfaced from running real tests against real Postgres, not from careful reading
of the SQLite source beforehand. Worth internalizing as a standing expectation for the
remaining ~314 methods, not a surprising exception each time it happens again.

Architecture: one connection pool per DSN (`psycopg2.pool.ThreadedConnectionPool`, module-
level, shared across every `PostgresDatabase()` instance — addresses §2.12's connection-
pooling gap directly, not deferred). `_connection()` context manager mirrors `database.py`'s
shape (commit on success, rollback on error) but returns the connection to the pool instead
of closing it. `_dict_cursor()` helper mirrors the `conn.row_factory = sqlite3.Row` + `dict(row)`
pattern used throughout `database.py`, via `psycopg2.extras.RealDictCursor`. Pure-Python
helpers with no DB dependency (`_normalize_event_title`, `_events_are_similar`,
`_named_kid_hide_floor_enabled`, `_reason_is_floored`, `_names_exactly_one_registered_kid`,
plus `family_filters`'s noise-detection functions) are imported directly from `database.py`
rather than duplicated — translating a function that never touches `sqlite3` would just be
copy-pasting Python for no reason.

**`tests/test_database_dual.py` — 68 tests (34 test functions × 2 backends, covering the 50
translated methods — not every method needs its own test when several are exercised together,
e.g. one lifecycle test covers both `dismiss_event` and `undismiss_event`), all passing against
local Postgres 18.4 and the real Render dev instance**, including tests specifically targeting
non-obvious behavior rather than just happy-path CRUD: the `COALESCE(excluded.refresh_token,
...)` upsert clause that must not let a token refresh with no new refresh_token clobber the
old one; `INSERT OR REPLACE` → `ON CONFLICT DO UPDATE` updating fields in place rather than
raising a duplicate-key error; `mark_event_hidden` refusing to hide an already-dismissed row;
`get_unconfirmed_events`/`get_week_ahead_events`/`get_open_decisions`/`get_open_action_items`
all proving their date-window filters actually exclude out-of-range rows, not just include
everything. This file replaced an earlier Postgres-only file that could drift silently — see
the test-architecture-refactor entry below for why. It's intentionally **not** wired into the
default `pytest` run — it's an opt-in, separate verification path
(skips cleanly via `pytest.importorskip`/`pytest.skip` if no Postgres is reachable), since the
existing SQLite suite (tests/conftest.py) is what CI and every other session runs day to day.

**Confirmed zero regression to the existing SQLite suite:** ran `pytest tests/ --ignore=tests/
test_database_pg.py`, one pre-existing failure (`test_admin_delivery_audit.py::
test_classifications`) confirmed via `git stash` to fail identically on a clean tree —
unrelated to anything touched this session.

### `requirements.txt`

Added `psycopg2-binary==2.9.12`, `alembic==1.18.5`, `SQLAlchemy==2.0.51` (Alembic's own
dependency, not introduced as an app-level ORM — `target_metadata = None`, no models). Marked
in a comment as additive/not-yet-load-bearing: SQLite remains authoritative in prod through
Phase 3.

### FK orphan-scan results (2026-07-18, directive step 1) — bigger than the known case, reported before proceeding

Ran the orphan-scan §2.2 calls for, read-only via `/admin/sql` against prod. Query saved at
`docs/handoffs/postgres_migration_orphan_scan_query.sql` (per-relationship counts, all 42 FK
relationships in the schema) and `docs/handoffs/postgres_migration_orphan_users_query.sql`
(the distinct orphaned `user_id` values, for follow-up investigation).

**Headline: 16 of 42 FK relationships have real orphans. 33 distinct orphaned `user_id`s
total — not the 3-4 already known from the households finding.** Per-relationship counts,
non-zero only:

| Relationship | Orphan rows |
|---|---|
| `capture_log.user_id -> users.id` | 599 |
| `child_history.user_id -> users.id` | 164 |
| `user_drips.user_id -> users.id` | 118 |
| `user_tokens.user_id -> users.id` | 22 |
| `digest_parents.user_id -> users.id` | 19 |
| `radar_run_snapshots.user_id -> users.id` | 18 |
| `digest_parents.user_account_id -> users.id` | 14 |
| `blocked_senders.user_id -> users.id` | 10 |
| `learned_senders.user_id -> users.id` | 8 |
| `extracted_entities.user_id -> users.id` | 8 |
| `digest_parents.recipient_id -> digest_recipients.id` | 4 |
| `children.user_id -> users.id` | 3 |
| `households.primary_user_id -> users.id` | 3 |
| `digest_jobs.user_id -> users.id` | 2 |
| `item_assignments.user_id -> users.id` | 1 |
| `held_digests.user_id -> users.id` | 1 |

**Two distinct findings inside this, with different severity:**

1. **The `households.primary_user_id` orphans (3 rows) are the already-known, already-escalated
   case** from the first review pass (the Stripe-linked orphans, `docs/qa/NEEDS_FOUNDER.md`,
   already handed to Alix). Cross-referencing by `user_id`: one of those three
   (`58a0e2c7-960c-4d80-b7d0-6e5af41c4ce6`) is *also* the single `user_id` behind essentially
   all 599 `capture_log` orphans — same already-known user, just a much longer debris trail
   than the households finding alone suggested. Not new, but worth knowing the trail is
   longer than one row.
2. **~30 previously-unknown orphaned `user_id`s, overwhelmingly surfaced through
   `user_drips`/`user_tokens`/`child_history`/`blocked_senders`/`learned_senders`/
   `extracted_entities`, essentially never through billing-adjacent tables.** `user_drips` is
   trial-nurture-only (4 emails over a 14-day trial) — its presence for a given user is a
   strong signal they were still in trial, not a paying customer, when whatever deleted their
   `users` row ran. This reads structurally different from the Stripe-linked case: it looks
   like ordinary trial-signup churn (self-deleted, or admin/spam cleanup of never-converted
   trials) hitting a **broader gap than the single already-fixed
   `cancel_subscription_on_account_delete` bug** — whatever deletes a `users` row isn't
   cascading to *at least* 11 other tables (`user_tokens`, `user_drips`, `child_history`,
   `capture_log`, `digest_parents`, `blocked_senders`, `learned_senders`,
   `extracted_entities`, `digest_jobs`, `item_assignments`, `held_digests`). Could not confirm
   Stripe/billing status for these ~30 from the database alone — their `users` row (which held
   `stripe_customer_id`/`stripe_subscription_id`) no longer exists, and none of them show up
   via `households.primary_user_id` (the one table that would carry a live subscription
   forward), which is itself evidence against live-money exposure but not proof.

**A third, unrelated anomaly the scan surfaced:** three rows in `children` (ids
`5dfddda1-a09c-4956-a7f4-783b4f99ef87`, `b606515c-81b7-46e9-abcf-0c388560e267`,
`e83c17eb-a43d-4c57-b234-c58fd76e3cb2`, all `created_at` 2026-05-19 between 16:44 and 16:53)
have the **literal string `PASTE_USER_ID_HERE`** in their `user_id` column — not a UUID, a
template placeholder. Three inserts, 2-9 minutes apart, all on one afternoon back in May,
nothing since — reads as a one-off manual/test mistake (a copy-pasted `curl`/script command
with the placeholder never swapped for a real id) rather than an active bug pattern. Not
Stripe-linked, not touched further here — flagging for whoever owns `children`/onboarding
tooling to decide whether to just delete the three rows.

**Judgment call on escalation:** finding #1 needs no new action (already escalated). Finding
#3 (the placeholder) is minor and not money-related — noted, not escalated. **Finding #2 is
the one that doesn't fit neatly into "escalate like Stripe orphans" or "proceed, it's fine"**
— it doesn't look like live-money exposure based on the `user_drips`/no-`households` pattern,
but "doesn't look like it" from indirect DB evidence isn't the same as confirmed. Per the
directive to report before proceeding if anything looks alarming: reporting this now rather
than independently judging it clean enough to wave through, since a wrong call here is exactly
the kind of thing the directive exists to catch. Not proceeding to step 2 (test refactor)
until the hub weighs in on finding #2 specifically — everything else in this session's
directive list is unblocked and can proceed in the meantime if that's preferred.

**Hub resolution, 2026-07-18:** finding #1 folded into the existing escalated case's cleanup
(nothing further from this session). Finding #2 closes from the money side, not the DB
side — DB-side inference can't ever confirm-clear it, since the evidence needed (the deleted
`users` row's Stripe id) is exactly what's gone. Hub is running a Stripe-side reconciliation
(every active/trialing subscription matched back to a living user or household — the
Deepshikha-class audit, generalized) covering these 30 unknowns and any future ones; not this
session's work. Finding #3 (the placeholder rows) is the hub's own admin tooling — inspect,
delete, log, ignore here. **This session's two carry-forward obligations: the canonical
orphan list below, and treating the cascade gap as a permanent schema design input** (next
subsection) — cleanup of the 30 SQLite orphans themselves happens only after Stripe
reconciliation clears them, via a hub-reviewed dry-run-first script not yet written.

#### Canonical list — 33 orphaned `user_id`s and their table trails (2026-07-18)

For Stripe reconciliation and any future audit to work from. `n` = row count in that table.
The already-escalated user is marked; the placeholder row is marked and excluded from the
"needs Stripe reconciliation" count (30, not 31).

| `user_id` | Table trail |
|---|---|
| `58a0e2c7-960c-4d80-b7d0-6e5af41c4ce6` | **already escalated** — `households`(1), `capture_log`(599), `digest_jobs`(2), `digest_parents.user_id`(2), `digest_parents.user_account_id`(1), `held_digests`(1), `item_assignments`(1), `radar_run_snapshots`(18) |
| `86671fee-f62a-455d-8636-86d48674bd9b` | **already escalated** — `households`(1), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `aa135396-c20e-4c33-bac5-d555a813aed2` | **already escalated** — `households`(1), `blocked_senders`(10), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `6d2e208d-8856-4627-a31b-8dea4e71b86e` | `child_history`(133), `user_drips`(2), `user_tokens`(1) |
| `f730df1e-b45b-475b-b223-9e657218fa7e` | `child_history`(20), `user_drips`(4), `user_tokens`(1) |
| `6af44ad0-fdf3-41f2-a14c-e7a4c5e6f105` | `child_history`(11), `extracted_entities`(8), `learned_senders`(4), `user_drips`(4), `user_tokens`(1) |
| `11ab717d-cb92-4674-8a12-1929a5d2b04e` | `user_drips`(7), `user_tokens`(1), `digest_parents.user_id`(2), `digest_parents.user_account_id`(1) |
| `66c4c1ea-2ca6-4e8c-bad9-c18f2508990c` | `user_drips`(7), `user_tokens`(1), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `7c48dfeb-0c06-4ad6-a373-544d00504320` | `user_drips`(7), `user_tokens`(1), `learned_senders`(3), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `8a4268ed-b9af-4680-a316-dc9eeedf11e1` | `user_drips`(7), `user_tokens`(1) |
| `969dbffa-6181-45c8-aa39-365dd2eb3afc` | `user_drips`(7), `user_tokens`(1), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `a850365d-8b82-4ad5-ad50-197c56c88ca7` | `user_drips`(7), `user_tokens`(1) |
| `b1e91bcb-5072-4ba0-8882-9ceda0335372` | `user_drips`(7), `user_tokens`(1), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `d280cf16-98c7-46c6-b243-6c14f9b05f3d` | `user_drips`(7), `user_tokens`(1), `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `1352d698-305b-4095-8ba5-3a6518ce2ff6` | `user_drips`(6), `user_tokens`(1) |
| `292dbb93-30ed-4151-a83c-b456ac040f66` | `user_drips`(6) |
| `e68ee36e-7ddb-4edc-87d0-0907c01a8bdc` | `user_drips`(6), `user_tokens`(1), `learned_senders`(1) |
| `142f8de9-1536-4623-a20d-77dc56b6bdd1` | `user_drips`(5), `user_tokens`(1) |
| `a2ae97cc-e43c-44d9-b967-44128006f954` | `user_drips`(5), `user_tokens`(1) |
| `30971868-e4bf-4f6f-a27c-0b0ab9c4f5b9` | `user_drips`(4) |
| `5e146610-d277-4810-98e0-ee1955ea443b` | `user_drips`(4), `user_tokens`(1) |
| `68c0eea0-187b-4a34-a98a-a364049cac85` | `user_drips`(4), `user_tokens`(1) |
| `986eb06c-1d27-4d35-9c0c-1081a87a80c2` | `user_drips`(4), `user_tokens`(1) |
| `9fcd0ce2-c8a3-4c02-a8d9-4bc72c47607d` | `user_drips`(4), `user_tokens`(1) |
| `ee91b726-1221-4202-9b09-478f1989d135` | `user_drips`(4), `user_tokens`(1) |
| `54227041-eb3a-4b58-8d16-76b284016c88` | `user_tokens`(1) only |
| `9fa5aa9c-1ea2-42bd-a995-8cc493eb3ee9` | `user_tokens`(1) only |
| `8391c00c-4c8f-43fb-af7c-96a6a5adfaa0` | `digest_parents.user_id`(2), `digest_parents.user_account_id`(1) |
| `8891b313-19a3-4062-b7a9-a1ce1229794b` | `digest_parents.user_id`(2), `digest_parents.user_account_id`(1) |
| `94bcd024-72ac-4e53-a635-9bca74066567` | `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `eac41ea2-7479-4005-a164-7e7d4c585316` | `digest_parents.user_id`(1), `digest_parents.user_account_id`(1) |
| `ee1d7f53-233b-49ce-b793-9493aae9eb8a` | `digest_parents.user_id`(2), `digest_parents.user_account_id`(1) |
| `PASTE_USER_ID_HERE` | **not a real user — hub's admin tooling artifact, being deleted separately** — `children`(3) |

Query used: `docs/handoffs/postgres_migration_orphan_users_query.sql` (distinct ids) plus the
per-table breakdown re-run with `GROUP BY user_id, via` for the trail detail above (not
separately saved as a file — mechanical variant of the same query, reproducible from
§2.2/§1's table list if needed again).

#### Proposed `ON DELETE` behavior per user-keyed table — for hub review, not yet applied

The cascade gap this scan found (deletion reaches some tables, strands at least 11 others) is
the actual class-level finding. Per directive, this becomes a permanent schema design
decision for the Postgres migration rather than something every future deletion code path has
to remember by hand. **Proposal below — not yet applied to `migrations/sql/0001_initial_schema.sql`,
pending hub review**, since this changes constraint behavior (not just translation) and the
brief's spirit is "propose, don't unilaterally decide" for anything with real behavioral
consequence.

**`CASCADE`** — per-user operational/state data with no meaning once the user is gone, and no
audit-trail reason to keep it. The large majority of user-keyed tables: `user_tokens`,
`children`, `watched_senders`, `blocked_senders`, `blocked_domains`, `processed_emails`,
`pending_events`, `action_items`, `digest_history`, `digest_recipients`, `content_categories`,
`scan_jobs`, `learned_senders`, `discovered_kids`, `discovery_telemetry`, `user_drips`,
`digest_jobs`, `child_history`, `extracted_entities`, `kid_profiles`, `class_life_history`,
`pdf_retry_queue`, `radar_items`, `observations`, `capture_log`, `detected_camps`,
`radar_run_snapshots`, `held_digests`, `sms_moments`, `digest_parents.user_id` (the *owning*
account of a digest_parents row — distinct from `user_account_id` below),
`item_assignments.user_id`, `obs_links.obs_id`, `obs_links.item_id`,
`household_invites.inviter_user_id`, `household_invites.household_id`.

**`RESTRICT`** — exactly one table: **`households.primary_user_id`**. This is the flagship
recommendation from this scan. A household can carry a live Stripe subscription
(`stripe_subscription_id`) — CASCADE would silently delete that billing-relevant row the
instant its primary user is deleted, which is structurally the same failure mode as the
already-fixed `cancel_subscription_on_account_delete` bug, just one layer down (at the
database instead of the application). `RESTRICT` makes the database refuse the delete until
the application explicitly transfers primary-user status to a co-parent or tears the
household down (cancelling any subscription first) — turning "the app code must remember to
handle this" into "the database won't let you get it wrong," which is exactly what the
directive asked this migration to deliver.

**`SET NULL`** — soft/secondary links where the *row* should survive even if a specific user
reference goes stale, because the row still carries meaning without it: `referrals.referrer_user_id`
and `referrals.referred_user_id` (referral history/reward accounting should survive either
party's deletion), `digest_parents.user_account_id` (the row still represents a named person —
e.g. a co-parent — even if their own account is later removed; only `user_id`, the owning
account, cascades), `digest_parents.recipient_id` (same reasoning against
`digest_recipients`), `item_assignments.parent_id` and `item_assignments.assigned_by` (an
event/action losing its assignee should fall back to "unassigned," which this schema already
models via nullable `parent_id`, not lose the assignment row entirely).

This proposal covers all 42 FK relationships from §2.2's inventory. Awaiting hub sign-off
before amending the migration (likely as a new Alembic revision layered on top of `0001`,
not an edit to `0001` itself, since `0001` is already applied/verified against local Postgres
and Alembic revisions are meant to be additive, not rewritten in place).

### Test architecture refactor (2026-07-18, directive step 2) — done, this is the hub checkpoint

**Problem being fixed:** `tests/test_database_pg.py` (the file this session's first Phase 1
pass wrote) was a hand-authored Postgres-only test suite. Nothing forced it to actually agree
with what `database.py`'s own tests assert — it could drift silently as more methods got
translated, and nobody would notice until behavior actually diverged in a way a human happened
to catch. The directive: fix this now, at 21 methods, not after it's 300.

**What changed:** `tests/test_database_pg.py` is retired (deleted, not deprecated —
keeping both would recreate the exact drift risk this refactor exists to close).
`tests/test_database_dual.py` replaces it: the same 16 test bodies, rewritten to be
backend-agnostic and run against **both** `Database` (SQLite) and `PostgresDatabase`
(Postgres) via a single parametrized fixture (`@pytest.fixture(params=['sqlite', 'postgres'])`).
Every test now runs twice — `test_foo[sqlite]` and `test_foo[postgres]` — from one shared
body, so a translation bug that makes the two backends disagree fails the test, rather than
requiring a human to remember to check.

Design notes:
- The `postgres` parametrization is `pytest.mark.skipif`'d (not silently omitted) when no test
  Postgres is reachable — it shows up as `SKIPPED` in the run, not as a smaller test count
  with no explanation.
- Isolation strategy differs per backend by necessity (SQLite: fresh temp-file `Database` per
  test, discarded after; Postgres: `TRUNCATE ... CASCADE` before and after against the shared
  `dailynest_test` database) — this doesn't defeat the purpose of the refactor, since the
  *guarantee* (clean tables before/after each test) is identical even though the *mechanism*
  isn't; only the test bodies asserting behavior need to be shared, not the setup plumbing.
- One test (`test_email_dedup_replace_updates_fields`) needed a tiny backend-agnostic raw-fetch
  helper (`_fetch_one_dict`) instead of calling `database_pg.py`'s Postgres-only
  `_dict_cursor()` directly, since SQLite's `Database` class has no equivalent method — this
  is the only place the old file assumed Postgres-specific internals.

**Verified:** `pytest tests/test_database_dual.py -v` with no `DATABASE_URL` set — 16 passed
(`[sqlite]`), 16 skipped (`[postgres]`, cleanly, with reason shown). Same command with
`DATABASE_URL` pointed at local `dailynest_test` — **32 passed, 0 failed, 0 skipped.** Both
backends agree on every test. Full suite re-run (`pytest tests/`) to confirm no collateral
damage from the file swap: **5702 passed, 19 skipped, 66 xfailed, 1 xpassed, 0 failed, exit
0** — green, same as before the swap (the 1 xpass is unrelated to this session's work, some
other quarantined test started passing again elsewhere on `main`; not touched here, per the
ledger's own instructions that's a retire-when-convenient signal, not a build failure).

**This is the hub checkpoint requested** — summary above is what's changing hands.

### Admin-route triage (directive step 4, filler task — done while waiting on the full test run)

Per §2.13: `web_server.py` has raw-SQL admin routes that bypass `database.py` and will need
individual translation before Phase 5 retires SQLite. Re-counted precisely this pass (grepping
for the `conn.row_factory = sqlite3.Row` pattern and walking back to the nearest `@app.route`):
**63 raw-SQL sites across 41 distinct routes** (§2.13's original "~35" estimate was close but
`main` has grown a few more admin tools since Phase 0). Triaged by confidence, not
exhaustively verified — this is a 20-minute pass, not a full audit; re-check before actually
retiring anything in Phase 5.

**Confirmed load-bearing** (referenced in `CLAUDE.md`/`render.yaml`, or clearly an active
customer-facing or cron-triggered path):
- `/admin` (`admin_dashboard`) — the admin home page.
- `/admin/health` — standard health check, in `CLAUDE.md`'s Key URLs.
- `/admin/lup/run-aggregator` — cron-triggered (`dailynest-lup-aggregator`, confirmed in
  `render.yaml`).
- `/admin/lup/status`, `/admin/lup/backfill-taxonomy` — LUP tooling, actively documented in
  `CLAUDE.md`'s LUP session history.
- `/admin/inspect-emails`, `/admin/digest-audit`, `/admin/reattribute`,
  `/admin/reattribute-all`, `/admin/forget-emails` — explicitly documented in `CLAUDE.md`'s
  "Recent work" (B-14/17/20/21) as reusable operational tools, not one-off.
- `/admin/audit-evidence` — referenced by name in `render.yaml`'s build-command comment
  ("captures the last 25 commits... so `/admin/audit-evidence` can show real deploy history").
- `/settings/learning` — customer-facing (LUP "what DailyNest has learned" page, in
  `CLAUDE.md`'s project structure table).
- `/api/scan/start`, `/k/item/<item_id>/edit` — core customer-facing product routes (inbox
  scan trigger, kid-timeline item edit), not admin tooling at all despite the raw-SQL pattern.
- `/admin/survey-stats`, `/admin/survey-results`, `/admin/user-drips` — the school-recap
  survey and trial drip sequence are both still-active features (their columns/tables see
  ongoing writes per §1's row counts), so their admin/reporting views are presumed live.

**Likely dead / one-off** (naming strongly suggests a specific historical incident's cleanup
tool, not referenced anywhere, not an ongoing feature):
`/admin/correct-event-title`, `/admin/deep-rescan`, `/admin/date-reconcile`,
`/admin/collapse-overextraction`, `/admin/gap-report`, `/admin/grade-rescue-sweep`,
`/admin/cleanup-pending-events/<email>`, `/admin/clean-pending-event/<event_id>`,
`/admin/camp-cohort`, `/admin/dismiss-forensics`, `/admin/todo/classify-undated`,
`/admin/backfill-parent-actionable` (name matches a specific `ALTER TABLE ADD COLUMN
parent_actionable` migration — reads as that column's one-time backfill companion),
`/admin/rollout-announce` (matches the one-time `rollout_announce_sent_at` column — a
send-once announcement tool).

**Unclear, needs a closer look before Phase 5** (plausible ongoing use, not confirmed either
way in this pass): `/admin/encryption-evidence`, `/admin/household/schedule-drift`,
`/admin/recipient-delivery`, `/admin/recipient/unsubscribe`, `/admin/learned-senders/<email>`,
`/admin/pending-events/<email>`, `/admin/dedupe-timeline`, `/debug/check`
(`_user_email_history`), plus two unlabeled raw-SQL sites the backward-scan couldn't attribute
to a route cleanly (around `web_server.py:15808` and `18561` — likely helper functions called
from the admin dashboard's Content Pipeline card, not standalone routes; worth a direct read
rather than the grep-based approach used here).

**Not a Phase 1 blocker either way** — this triage exists so Phase 5's "translate or retire
the stragglers" step (§4) starts from a real list instead of an undifferentiated "~35 routes,
figure it out later." No routes touched or translated in this pass. **Per hub directive: the
8 "unclear" routes are parked for the hub's own morning review — not investigated further
here.**

### Provisioning — live (2026-07-18)

Arrived as a plain connection-string paste, exactly as planned (Render dashboard, not this
session's OAuth path — see the blast-radius note below, still relevant for future sessions).
**The connection string itself is not in this document and never will be** — set as a shell
`DATABASE_URL` env var only, per the hub's explicit instruction. Non-secret facts worth
recording: instance name `dailynest_dev_pg`, Render-managed, Ohio region, **Postgres 18.4** —
one major version ahead of the local dev/test setup (16.14) this session built and verified
everything against so far. Worth a deliberate note, not just a footnote: nothing in the
translated schema or `database_pg.py` uses version-specific Postgres features, so this
shouldn't matter, but it's now confirmed rather than assumed — see verification below.

**Verified against the real instance, not just assumed to work because local Postgres did:**
- `alembic upgrade head` — both migrations (`0001`, `0002`) applied cleanly, no errors.
- Table/index counts match local dev exactly: 69 tables, 139 non-pkey indexes, both sides.
- `pytest tests/test_database_dual.py` — all 32 tests pass (16 SQLite + 16 Postgres) against
  the real instance. Notably slower than local (26.6s vs ~4s) — real network round-trips to
  Ohio instead of a Unix socket to localhost, which is exactly the latency §2.12 flagged
  connection pooling as necessary for. Confirms that concern was real, not speculative.
- Test data (users/households/tokens/etc. written by the test run) truncated afterward — this
  is a shared dev instance, not a throwaway local database, so left clean rather than leaving
  32 tests' worth of debris for whoever looks at it next.

**Original blast-radius note, for context:** this session found an unauthenticated Render MCP
connector that could have provisioned directly, but flagged the concern before using it — an
account-level OAuth grant inside an execution session is more access than "create one
database" needs, and the hub agreed least-privilege wins. The plain-paste path used instead
avoided that entirely. Worth remembering as the default posture for any future
infrastructure-provisioning ask in this project, not just this one instance.

### `sms_pending_confirms` migration + schema drift guard (directive, 2026-07-18) — the next checkpoint

The one-table drift flagged in the test-architecture checkpoint (§5 above) was approved as
in-scope immediately, with an explicit class-fix requirement: don't just patch the one table,
build the regression guard so this can't silently recur.

**Migration:** `migrations/versions/0002_sms_pending_confirms.py` +
`migrations/sql/0002_sms_pending_confirms.sql`, same pattern as `0001` (table + its one index,
`idx_sms_pending_user_status`, which the first drift-check pass had also missed — caught by
diffing against the real commit's diff, not just the table's `CREATE TABLE` block). No
composite-PK gotcha here (§2.16 doesn't apply — `message_sid`/`user_id` are both plain
`NOT NULL`, PK is a single-column identity). Applied and verified against both local Postgres
databases (`dailynest_dev`, `dailynest_test`) — `alembic upgrade head` runs `0001 -> 0002`
cleanly, table + index land exactly as expected.

**Drift guard:** `tests/test_schema_drift.py`, two tests. Deliberately **static, not a live
Postgres apply** — CI (`.github/workflows/tests.yml`) has no Postgres service and the
workflow's own header says "no secrets are needed... runs fully mocked," so a guard requiring
live Postgres would either not run in CI at all or force a CI workflow change; neither is
worth it when a static parse of `migrations/sql/*.sql` gives the same answer. The two tests:
- `test_every_sqlite_table_has_an_alembic_migration` — the direction that actually happened.
  Builds a real `Database()` (temp file, so it reflects what `_init_db()` truly creates, not
  what the source code claims it creates), reads `sqlite_master` directly, and asserts every
  table name also appears in a `CREATE TABLE` somewhere under `migrations/sql/`.
- `test_no_orphaned_migrations` — the reverse direction, lower stakes (a migration for a table
  SQLite no longer has doesn't block a backfill, but is still worth knowing about).

**Proved the guard actually catches drift, not just a tautology that always passes:**
temporarily moved `0002_sms_pending_confirms.sql` out of the migrations directory and re-ran
the test — `test_every_sqlite_table_has_an_alembic_migration` failed with a clear message
naming the missing table. Restored the file, test passed again. This is the same discipline
as §2.16's downgrade-then-reupgrade check on the Alembic migration itself: don't trust a
regression test until you've watched it actually go red.

**Full suite re-run** after adding both new files (`tests/test_schema_drift.py` plus the
`0002` migration pair) — verifying no collateral damage, per the checkpoint pattern.

## 6. What's NOT done yet / where the next session picks up

**Status as of 2026-07-18 (autonomy grant):** Phase 0 approved 2026-07-17. The hub has since
granted standing autonomy to proceed through the remaining plan phases end to end, reporting
at phase boundaries rather than per-step — see the top-of-file directive log for the exact
terms and the four hard-escalation triggers (live DB/service, cost beyond the dev instance,
irreversible customer-data-losing schema decisions, evidence live customer data is already
wrong). Everything below is being worked continuously under that grant; this section is the
living resumption point, not a request queue.

**Note (2026-07-19): another concurrent session picked up this migration's conventions
without being asked.** Commit `601cced` (C1 source disposition ledger, unrelated feature
work) added three columns to `processed_emails` on the SQLite side — and the same session
also wrote `migrations/versions/0003_processed_emails_disposition.py` +
`migrations/sql/0003_processed_emails_disposition.sql` and updated `database_pg.py`'s
`mark_email_processed` to match, following this project's exact file-naming, `_statements()`
helper, and downgrade-drops-what-it-added patterns — including the same "not yet enforced by
`test_schema_drift.py`, which diffs table existence only, mirrored by convention" caveat this
document would have made itself. Also added matching dual-backend tests
(`test_disposition_written_when_passed_dual` etc.) in `tests/test_database_dual.py`. Verified
independently rather than trusted on sight: applied `0003` to all three Postgres targets (local
dev, local test, the real Render instance) and re-ran the full dual-backend suite — clean, 0
failures. Not this session's work, but confirmed correct and left in place. **Real gap this
surfaced, worth tracking:** `test_schema_drift.py` only diffs table *existence* between SQLite
and the Alembic migrations, not column-level parity within a table — a column added to an
existing table (like this one) wouldn't fail the guard the way a whole missing table would.
Both sessions independently noted this same gap rather than silently assuming column parity;
worth a real fix (diff `PRAGMA table_info` per table against each migration's column set) as
a future hardening pass, not urgent enough to interrupt the current batch for.

**Update 2026-07-20: the hub built that column-level guard.** `test_schema_drift.py` gained
`test_every_sqlite_column_has_an_alembic_migration` (the real fix the note above called for)
plus `test_known_column_divergences_are_still_real` (keeps the exceptions list honest — an
entry that's no longer real drift must be deleted, so the exceptions list can't quietly become
a place real drift hides). First run found two genuine pre-existing gaps, parked in
`_KNOWN_COLUMN_DIVERGENCES` so the guard could ship green: `users.sms_beta_announce_sent_at`
and `digest_history.subject`, both inline `ALTER TABLE` additions that never got mirrored into
the Postgres migration set. Closed same-day via `migrations/versions/0004_sms_beta_announce_
and_digest_subject.py` — both columns added, both exception entries deleted in the same
commit (the dict is now `{}`), applied and verified against all three Postgres targets (local
dev, local test, the real Render instance). The guard's four tests are now genuinely green,
not green-with-known-exceptions.

**Note on this session's own operational hazard, 2026-07-19/20:** a `git add` + `git commit`
got interleaved with a concurrent commit landing on this same shared working tree mid-sequence
— the first commit attempt silently committed nothing (git reported "no changes added"), even
though the file changes were correctly staged moments before. Diagnosed by confirming the file
content was still intact on disk (it was — nothing lost), then re-ran `git add && git commit`
chained as one command to close the race window, which succeeded cleanly. Worth keeping in
mind for future sessions in this checkout: even without `git stash` in the picture, add+commit
across two separate tool calls has a real (if narrow) race window when other sessions are
committing concurrently to the same tree. Chaining them (`git add ... && git commit ...`) is
cheap insurance and doesn't conflict with the no-stash house rule.

**Done as of 2026-07-20:** the full directed work order from the second hub review is
complete (§5). Since the autonomy grant: Postgres pinned to 18.x, cutover checklist's pooling
+ UTC-anchoring + timezone-stress criteria added (§4), provisioning landed and verified (§5),
`sms_pending_confirms` migration + schema drift guard shipped, the C1 disposition-ledger
migration (another session's parallel work, verified independently) applied,
`add_pending_event`/`add_action_item` plus their full dependency chain, and now the full
`children`/`kid_profiles` CRUD — **61 of 364 methods translated, up from 21 at the start of
this stretch.** The hub also extended `test_schema_drift.py` to column-level parity and closed
the two gaps it found (migration `0004` — see above); the guard is fully green with zero known
exceptions as of this update, not the "real gap tracked, not yet fixed" state this section
described as recently as the previous entry.

**Update 2026-07-20 (later same day): `processed_emails`'s remaining method
(`forget_processed_email_ids`) and the full `digest_jobs`/`digest_history` tables now
translated — 71 of 364 methods.** `digest_jobs`: `create_digest_job`, `complete_digest_job`,
`get_digest_job`, `expire_stale_digest_jobs` (the three-step watchdog recovery sequence —
success-check guard, auto-retry-once, give-up-and-alert), `get_latest_digest_job`,
`count_paused_digest_jobs_today`. `digest_history`: `log_digest`, `get_recent_digest_subjects`,
`get_user_digest_history`. Two things worth flagging beyond the method count itself:

- **A new relative-date shape, added to §2.4's catalog**: `expire_stale_digest_jobs`'s
  success-check guard uses `datetime(<param>, '+N minutes')` where the base is a bound
  parameter (the job's own `created_at`), not the literal `'now'` — no UTC-anchoring needed
  there, since it's arithmetic on an already-stored value rather than a "what time is it now"
  query. Translates to `%s::timestamp + INTERVAL 'N minutes'`, reusing the parameter. See the
  catalog table in §2.4 for the full row.
- **A deliberate simplification, not a behavior change:** both `forget_processed_email_ids`
  and `expire_stale_digest_jobs`'s trigger-source `IN (...)`/`NOT IN (...)` checks used
  SQLite's dynamic-placeholder-count string building (`','.join('?' for _ in chunk)`), which
  existed only to work around SQLite's one-`?`-per-value bound-variable limit (400-id
  chunking) or to fan a Python tuple out into `?, ?, ?`. Postgres's native array support
  (`= ANY(%s)`) takes the whole list/tuple as a single parameter, so both translate to one
  query with no chunking and no dynamic SQL-string construction. Confirmed behavior-identical
  by test, not just assumed.

Verified: `tests/test_database_dual.py` now has 74 test functions (148 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 159 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-20 (later still): `child_history` fully translated — 76 of 364 methods.**
`save_history_items` (the parser-output writer — memory_type tagging, multi-kid comma
fan-out, marketing-sender/far-future write-path guards), `dedupe_child_history` and
`hygiene_child_history` (retro cleanup/hygiene sweeps, five delete classes between them),
`get_child_history` (the `/history` page read path, including the `timeline_order`
past/future story-sort mode), and `get_history_stats`. This closes out every hot-write table
in §1's inventory except the radar-layer logging tables (`observations`, `capture_log`,
`claude_calls`, etc.) — those are lower priority (unbounded-growth logs, not customer-facing
state) and, per §1, one of the two candidates the hub already flagged as needing a
retention-policy conversation before their shape gets locked in by a migration anyway.

One new catalog entry, **§2.19**: `COALESCE(item_date, created_at)` — a TEXT column and a real
TIMESTAMP column — needs `COALESCE(item_date, created_at::text)` in Postgres. SQLite's
dynamic typing lets `COALESCE` return either side regardless of declared type; Postgres
requires a common type and errors outright (`COALESCE types text and timestamp without time
zone cannot be matched`) rather than coercing silently. Confirmed directly against real
Postgres before landing the fix, same discipline as §2.16/§2.17/§2.18.

One test-writing note worth keeping (not a translation bug, a real pre-existing quirk both
backends must reproduce identically): a multi-kid-fanout test for `save_history_items`
initially gave both kid clones the same `gmail_id`. `save_history_items`'s exact-dedup guard
(`user_id, source_email_id, title`) is **not** scoped by `child_name`, so the second clone was
silently skipped as an "already saved" twin of the first — meaning multi-kid events sharing
one source email only ever persist under the FIRST kid in the comma list, today, in
production, on SQLite. Confirmed this isn't a translation-introduced bug by reproducing it
against the unmodified `Database` class first. Left as-is (mirroring production behavior is
the job here, not fixing an unrelated bug); worth flagging to the hub separately as a possible
real product bug, not a migration concern.

Verified: `tests/test_database_dual.py` now has 86 test functions (172 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 183 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-21: `held_digests` fully translated — 95 of 364 methods.** The full pre-send
digest safety gate backing store: `create_held_digest`/`get_held_digest`/
`get_open_hold_for_user`/`list_held_digests`/`update_held_digest_status`,
`mark_hold_rerun_attempted`/`mark_hold_reminder_sent`, `get_holds_needing_resolved_followup`/
`mark_hold_resolved_followup_sent`, `get_stale_holds`, `update_held_digest_reasons`, and the
four throttle-marker families (`record_gate_alert`/`gate_alert_sent_today`,
`record_pause_alert`/`pause_alert_sent_today`, `record_contract_alert`/
`record_contract_alert_suppressed`/`contract_alert_sent_today`/
`count_contract_alerts_suppressed_since_last`). This closes out every hot-write table in §1's
inventory except the radar-layer logging tables.

Two things worth flagging beyond the method count:

- **`cur.lastrowid` translated for the first time** (`create_held_digest`) — `INSERT ...
  RETURNING id` + `cursor.fetchone()[0]`, exactly as §2.11 predicted before any of its 10
  call sites had actually been done. One down, nine to go across the rest of `database.py`.
- **New catalog entry, §2.20 — a real, live-breaking finding, not a style nit.** Three writes
  (`record_pause_alert`/`record_contract_alert`/`record_contract_alert_suppressed`) hardcode
  `user_id='system'`, a sentinel with no corresponding `users` row. `held_digests.user_id
  REFERENCES users(id)` is decorative in SQLite (§2.2), so this has always been silently fine
  there — but it's a **permanent, by-design pattern** (every future pause/contract alert
  repeats it), not a one-time historical orphan like the 16 cases §5's FK orphan-scan already
  found. Confirmed directly: this insert raises a real `ForeignKeyViolation` against Postgres
  and would have crashed the alerting path the first time either alert fired post-cutover.
  Fixed via `migrations/versions/0005_held_digests_drop_user_fk.py` (drops the FK — the same
  move §2.16 made for a different unenforceable-as-designed constraint), applied and verified
  against all three Postgres targets. Swept `database.py` for other sentinel-`user_id`
  patterns (`'admin'`, `'global'`, etc.) — found no other instances, but flagged in §2.20 that
  the orphan-scan only caught *historical* data-driven orphans, not this *code-driven* class,
  so it's not guaranteed to have found everything of this shape.

Verified: `tests/test_database_dual.py` now has 102 test functions (204 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 215 total, all green — against local
Postgres 18.4 and the real Render dev instance. One test-writing note: an early version of the
contract-alert throttle test derived timestamps by subtracting minutes from live wall-clock
`datetime.now(timezone.utc)` — this happened to run within minutes of a real UTC midnight, so
the derived "5 minutes ago" landed on the PREVIOUS calendar day and broke a same-day assertion
for a reason having nothing to do with the code under test. Fixed by anchoring to noon UTC on
the current day instead of live "now" — a lesson worth generalizing: any test asserting
same-UTC-day behavior should anchor away from midnight, not derive offsets from the actual
moment the test happens to run.

**Update 2026-07-21 (later same day): `affordance_clicks`, `item_assignments`,
`dismiss_signals`, and `engagement_events` fully translated — 105 of 364 methods.** This
closes out the full "digest send + user interaction" group except `learned_patterns`/LUP (its
own doc, `LUP.md`, deliberately not touched without reading it first) and a couple of small
admin-adjacent tables — and closes out every hot-write table in §1's inventory except the
radar-layer logging tables.

`affordance_clicks`: `record_affordance_click`, `get_affordance_click_counts`,
`get_affordance_click_rates`, `get_per_user_engagement` (the last one an admin-analytics
LEFT-JOIN query against `users`/`digest_history`/`affordance_clicks`, included here since it's
the natural read companion to the click-rate aggregate and introduced no new gotcha). `item_
assignments`: `set_item_assignment` (§2.3's `INSERT OR REPLACE` -> `ON CONFLICT (item_id,
item_kind) DO UPDATE`, its composite PK has no nullable component so §2.16 doesn't apply),
`get_item_assignment`, `get_assignments_for_items` (both joined against `digest_parents`).
`dismiss_signals`: `log_dismiss_signal`, `count_recent_dismisses_for_sender_domain` (the A1
dismiss-rule lookup). `engagement_events`: `log_engagement_event` — the second `cur.lastrowid`
site translated via `INSERT ... RETURNING id` (§2.11), after `create_held_digest`.

No new gotcha *shapes* this batch — every translation was a direct application of an
already-catalogued pattern (§2.3's upsert rule, §2.4's inlined-interval row for the two
whitelisted-`days_back` aggregate queries, §2.11's `lastrowid` rule). Worth noting as a
milestone in its own right: three batches in, the gotcha catalog is now stable enough that a
full table's worth of methods translated cleanly with zero new findings — a good sign for the
remaining ~259 methods, most of which are smaller and simpler than what's already done.

Verified: `tests/test_database_dual.py` now has 117 test functions (234 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 245 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-21 (later still): `watched_senders`, `blocked_senders`/`blocked_domains`,
`digest_recipients`, the rest of `digest_parents`, `content_categories`, and `referrals` fully
translated — 127 of 364 methods.** This closes out every remaining cold "core account" table
except the rest of `households`, and every hot-write table except the radar-layer logging
tables and `learned_patterns`/LUP.

`watched_senders`: `add_watched_sender` (§2.11's `lastrowid` rule, a 3rd site down),
`get_user_watched_senders`, `delete_watched_sender`. `blocked_senders`/`blocked_domains`:
`block_sender`/`block_domain` (§2.3's `INSERT OR IGNORE` -> `ON CONFLICT DO NOTHING` against
each table's `UNIQUE(user_id, ...)`), `unblock_sender`/`unblock_domain`,
`get_blocked_senders`/`get_blocked_domains`. `digest_recipients`: `add_recipient` (incl. its
`ensure_recipient_parent` side effect), `get_user_recipients`, `update_recipient`,
`delete_recipient`. `digest_parents`: `get_digest_parents`, `get_digest_parent`,
`ensure_recipient_parent`. `content_categories`: `set_content_categories`,
`get_user_content_categories`. `referrals`: `create_referral`, `get_user_referral_count`,
`get_referral_by_referred_user`, `mark_referral_converted`.

**A second real instance of §2.20's class, written up in full there** — `delete_recipient`
deletes a `digest_recipients` row without ever cleaning up the `digest_parents` row
`ensure_recipient_parent` created for it, silently orphaning (and hiding, via
`get_digest_parents`'s own filter) that row in SQLite, but raising a real
`ForeignKeyViolation` in Postgres the moment ANY user removes a co-parent — which every user
with a recipient can do. Fixed via `migrations/versions/
0006_digest_parents_drop_recipient_fk.py`, applied and verified against all three Postgres
targets. This is a genuine parent-child relationship (unlike `held_digests`' fabricated
sentinel), just one whose deletion path was never wired to clean up its own child row — same
fix, different root cause, worth distinguishing in the catalog entry. Also did a partial
follow-up sweep of every `user_id REFERENCES users(id)` column against `delete_user`'s cleanup
list (§2.20's "worth a broader sweep" note) — found that path is already a deliberately
maintained, self-documenting cleanup (not a bug), lowering urgency there, though a full
completeness audit of that specific list remains a real (lower-priority) follow-up.

Verified: `tests/test_database_dual.py` now has 136 test functions (272 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 283 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-21 (later still): the full LUP backing store translated — 141 of 364
methods.** Read `LUP.md` first, per this project's own convention, before touching anything
LUP-adjacent — summarized here: LUP is a trust-first dismiss-learning system (`Observed →
Candidate → Active` state machine per user per feature, with math protections, hysteresis
demotion, a sparse-user floor, an activation footer, and user-facing revoke — see the doc for
the full safety-net stack). The actual decision math lives in `lup_aggregator.py` (pure
Python, no DB access) and was NOT touched — only the backing-store CRUD/read surface in
`database.py` was translated: `learned_patterns` (`insert_learned_pattern`,
`get_active_patterns`/`get_candidate_patterns`/`get_observed_patterns`, `get_pattern`,
`update_pattern_state`, `mark_activation_footer_sent`, `revoke_pattern`,
`update_pattern_counters`, `update_pattern_evidence`), `lup_aggregator_runs`
(`start_aggregator_run`, `complete_aggregator_run`, `aggregator_user_completed_since`), and
`filtered_items` (`log_filtered_item`).

No new gotcha shapes — none of the three tables' `user_id` columns carry an FK (plain `TEXT`),
so §2.20's class doesn't apply here. One small, deliberate refinement over the established
upsert idiom: `insert_learned_pattern`/`start_aggregator_run` use `RETURNING id` directly on
the `INSERT ... ON CONFLICT DO NOTHING` and check `fetchone()` rather than `cursor.rowcount`
(`add_pending_event`'s idiom) — both need the row's id whether freshly inserted or
pre-existing, so this saves a round trip in the common case; documented in `database_pg.py`'s
footer as the reasoning, not a new pattern that needs its own catalog entry.

Verified: `tests/test_database_dual.py` now has 150 test functions (300 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 311 total, all green — against local
Postgres 18.4 and the real Render dev instance (ran the FULL file against Render this time,
not just the new batch's subset, given the LUP tables' relative sensitivity).

**Update 2026-07-21 (later still): the rest of `households`, the full `user_drips` table, and
`get_all_user_events` translated — 153 of 364 methods.** This closes out every table in §1's
core-account + digest-pipeline groups except `email_events` and the admin/QA/founder-tooling
tables.

`households`: `sync_household_schedule_from_primary` (the fix for the 2026-05-29 "6 AM instead
of 7 AM" bug — a household's schedule must mirror its primary's), `create_household_invite`/
`fetch_household_invite_by_token`/`mark_household_invite_accepted`, `count_household_members`/
`fetch_active_users_for_household`, `household_is_onboarded`, `fetch_household_recipients`.
Deliberately skipped `backfill_households`/`normalize_school_names` — both are one-time
`_init_db()`-boot-only migration helpers with no other caller, out of scope since
`database_pg.py` doesn't have (or need) an `_init_db()`-style bootstrap; Postgres schema comes
from Alembic instead. `user_drips`: `schedule_user_drips`, `get_pending_drips`,
`mark_drip_sent`. Plus `get_all_user_events`, a `pending_events` read for the `.ics` calendar
feed.

No new catalog entry needed, but a genuine, worth-documenting **behavior divergence** found
translating `get_pending_drips` (2026-07-21) — not a gotcha requiring a fix, the opposite: a
case where the Postgres translation is naturally MORE correct than the SQLite original.
SQLite's `scheduled_at <= ?` compares a stored, space-separated datetime string (SQLite's own
adapter format, `'2026-07-21 10:30:00'`) against a bound parameter built via
`current_time.isoformat()` (`'T'`-separated, `'2026-07-21T10:30:00'`) — a lexicographic TEXT
comparison between two *differently formatted* strings. Since `' '` (0x20) sorts before `'T'`
(0x54), every same-calendar-day row satisfies the comparison regardless of its actual
time-of-day — confirmed directly against real SQLite, a genuine latent bug in `database.py`
today. This does NOT reproduce in Postgres: `scheduled_at` is a real `TIMESTAMP` column, and
passing `current_time` as a native Python `datetime` (rather than a pre-formatted string, which
psycopg2 doesn't need) makes the comparison genuinely chronological. Worth flagging for Phase
3's dual-write validation, not for a fix here: the two backends can legitimately disagree on
which same-day drips are "due" at a given instant, and that's Postgres being right, not drift
to chase down.

Verified: `tests/test_database_dual.py` now has 165 test functions (330 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 341 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-21 (later still): `email_events` fully translated — 155 of 364 methods.**
`record_email_event` (the Resend webhook handler — idempotent on `resend_event_id`, matches
to a `digest_history` row by `resend_message_id` then a recipient-email+7-day-window fallback,
denormalizes first-open onto `digest_history.opened_at`/`opens_count`) and
`get_open_rate_metrics` (its natural analytics companion — reads only `digest_history`/`users`,
translated in the same batch rather than split across two). This closes out every table in
§1's core-account + digest-pipeline groups except the admin/QA/founder-tooling tables.

No new gotcha shapes — straight applications of §2.3 (`INSERT OR IGNORE` -> `ON CONFLICT
(resend_event_id) DO NOTHING`, targeting the column's `UNIQUE` constraint) and §2.4/§2.9
(inlined interval, `substr()` on an already-TEXT column). Worth noting: three batches running
now with zero new catalog entries (LUP, households/user_drips beyond the one documented
divergence, and this one) — a good sign the remaining ~209 methods should mostly be
mechanical from here, modulo whatever the admin/QA tables and the two flagged high-volume
logging tables turn up.

Verified: `tests/test_database_dual.py` now has 170 test functions (340 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 351 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22: reauth/vacation-pause/report-a-mistake, reengagement flows, waitlist,
draft_events/briefing_snapshots, admin_actions, code_test_sends, radar_run_snapshots/
radar_compare_results all translated — 188 of 364 methods, just over half.** This batch was
larger than the "admin/QA/founder-tooling" label suggested when first scoped — it turned out
to span far more of `database.py`'s middle section than expected (reauth, vacation pause,
report-a-mistake rate limiting, dead-token detection, unsubscribe, summer-camp blast,
incomplete-onboarding follow-up, waitlist CRUD, the Chief of Staff content pipeline + briefing
snapshots, admin action logging, code-test-send idempotency, and the radar comparator/snapshot
stores). Deliberately skipped `social_posts` — zero `database.py` methods touch it at all;
`web_server.py` reads/writes it via raw SQL directly (per §2.13's already-documented bypass
pattern), so there's nothing here to translate until that broader bypass gets addressed.

New catalog entry, **§2.21**: `ORDER BY created_at DESC, rowid DESC` has no direct Postgres
equivalent — `rowid` is SQLite-only and appears in 11 places in `database.py` (mostly the
still-untranslated radar-layer tables). The fix depends on the table's actual PK:
`radar_compare_results` has a real autoincrement `id`, so `rowid DESC` -> `id DESC` exactly;
`radar_run_snapshots`' PK is a TEXT `snapshot_id` with no ordering relationship to insertion
order, so the tiebreak was simply dropped (low-risk: Postgres's microsecond-precision
`TIMESTAMP` makes true ties far rarer than SQLite's second-granularity `CURRENT_TIMESTAMP` to
begin with, and this table isn't customer-facing). Full writeup in §2.21 above — this will
recur ~9 more times once `observations`/`obs_links`/`radar_items` are in scope, and each
instance needs its own PK check, not a blanket rule.

Verified: `tests/test_database_dual.py` now has 193 test functions (386 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 397 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `digest_quality_events`/`editor_actions` and the full
`qa_findings` + finding-fingerprint subsystem translated — 199 of 364 methods, ~55%.**
`log_quality_event`, `log_editor_action`, `quality_events_summary`,
`render_contract_events_last_24h`, `date_conflict_events_last_24h`; `record_qa_findings`/
`get_qa_findings`/`get_recent_qa_findings`; `record_finding_sighting`/
`get_finding_sighting_history`/`finding_fix_signals_since` (the repeat-offender loop-closure
system — sightings live inside `digest_quality_events` with `kind='finding_seen'`, no new
table needed, mirroring `database.py`'s own design).

No new gotcha shapes — one worth noting anyway since it's a DBAPI difference rather than a SQL
one: `conn.executemany()` (`record_qa_findings`) is a sqlite3-specific `Connection`
convenience method; psycopg2 only exposes `executemany` on the cursor, so this became
`cursor.executemany()`. Otherwise straight applications of §2.4 (inlined + parametrized
interval, date-range comparisons) and the `= ANY(%s)` simplification for a fixed 3-tuple
`IN (...)` in `finding_fix_signals_since`.

Verified: `tests/test_database_dual.py` now has 206 test functions (412 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 423 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Note on this session's own operational hazard, 2026-07-22:** a staged `git add` briefly
landed inside another concurrent session's commit (`a28917b`, an unrelated digest-rendering
change) before that session amended it away to `0465949` — the same class of add/commit race
this doc already documents from 2026-07-19/20, not a new failure mode. No data was lost either
time (verified file content intact on disk before re-committing); this session's actual work
landed cleanly as `112d975` under its own message. Worth restating the existing mitigation
since it recurred: chain `git add && git commit` as one command, and if a commit reports
"nothing to commit" unexpectedly, check whether your staged changes already rode along in
someone else's commit before assuming something was lost.

**Update 2026-07-22 (later still): `radar_items`, `observations`, and `obs_links` fully
translated — 211 of 364 methods, ~58%.** `add_radar_item`/`get_radar_item`/
`get_radar_items_for_user`/`update_radar_item_status`/`update_radar_item_fields` (incl. its
read-modify-write `change_log` append), `add_observation`/`get_observations_for_user`,
`add_obs_link`/`get_obs_links_for_item`/`get_source_ids_for_radar_items`.

§2.21 (the rowid-tiebreak finding) applied across the whole batch, confirming the pattern:
all three tables' PKs (`item_id`/`obs_id`/`link_id`) are `TEXT`, not sequential integers, so
every `ORDER BY created_at DESC, rowid DESC` became `ORDER BY created_at DESC` alone — no
substitute exists for any of them. `get_source_ids_for_radar_items`'s chunked `IN (?, ?, ...)`
(400-id SQLite batches) simplified to a single `= ANY(%s)` query, the same idiom used
throughout this project.

Verified: `tests/test_database_dual.py` now has 217 test functions (434 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 445 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `capture_log` fully translated — 219 of 364 methods, ~60%.**
`get_legacy_rows_for_source_email` (a `pending_events`/`action_items` read for
`radar_resolver`'s side-by-side period) plus the full `capture_log` surface: `log_capture`/
`log_captures_batch` (with the shared `_prune_capture_log` helper, which takes an already-open
connection so the insert and prune share one transaction), `get_dropped_capture_log_since`,
`get_capture_log_sender_domains`, `get_capture_log_for_user`, `get_scanner_seen_mail` (unions
`processed_emails` with `capture_log`). This was the single highest-volume table remaining
(~107K rows) — worth noting explicitly: the scale and batch-insert complexity did NOT produce
any new gotchas. Row count doesn't correlate with translation risk; it's a Phase 2 backfill
cost concern, not a Phase 1 correctness one.

§2.21 (rowid-tiebreak) confirmed a 4th time: `capture_log`'s PK (`log_id`) is `TEXT`, so every
`ORDER BY created_at DESC, rowid DESC` — including inside `_prune_capture_log`'s own "keep
newest N" subquery — became `ORDER BY created_at DESC` alone.

Verified: `tests/test_database_dual.py` now has 227 test functions (454 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 465 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `detected_camps` fully translated — 227 of 364 methods,
~62%.** `upsert_detected_camp`, `get_detected_camps`/`get_detected_camp_domains`,
`dismiss_detected_camp`, `camp_unhide_sweep` (FIX 2 — un-hides real camp logistics wrongly
hidden by the marketing-sender heuristic), `camp_dated_items_health` (FIX 5 — measures the
drop layer, not just detection), `detected_camps_cleanup` (FIX 4 — soft-dismisses denylisted
domains), `detected_camps_person_name_cleanup` (rewrites/dismisses person-named camp entries).

No new gotcha shapes. Three things worth noting for future reference: (1) `upsert_detected_camp`
mirrors the SQLite original's manual SELECT-then-branch exactly rather than switching to `ON
CONFLICT`, even though the table's `UNIQUE(user_id, domain)` would support it — this project
mirrors, it doesn't improve, unless a specific gotcha requires the change. (2)
`camp_unhide_sweep`'s `substr(...)` comparisons are TEXT-to-TEXT (a plain `'YYYY-MM-DD'` string
parameter, not a computed date/timestamp expression), so §2.17's cast rule doesn't apply here.
(3) `camp_dated_items_health` passes its `since` cutoff as a native Python `datetime` rather
than a pre-formatted string, avoiding the format-mismatch class that caused the
`get_pending_drips` divergence.

Verified: `tests/test_database_dual.py` now has 239 test functions (478 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 489 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): the full SMS surface translated — 246 of 364 methods,
~68%.** `sms_optouts` (`is_phone_opted_out`/`add_sms_optout`/`remove_sms_optout`), `sms_log`
(`log_sms`/`get_sms_log`), SMS opt-in on `users` (`set_user_sms_optin`/`clear_user_sms_optin`/
`get_sms_optin_users`), `sms_moments` (`claim_sms_moment`/`stamp_sms_moment`/`get_sms_moment`/
`count_sent_sms_moments`/`get_last_digest_sent_at`), `sms_pending_confirms`
(`add_sms_pending_confirm`/`get_newest_pending_confirm`/`mark_pending_confirm_consumed`), and
the two "moment candidate" reads against `pending_events`/`action_items`
(`get_moment_candidate_events`/`get_moment_candidate_actions`).

No new gotcha shapes — all four SMS tables already use a real autoincrement `id` in their own
`ORDER BY` clauses (never SQLite's `rowid`), so §2.21 doesn't apply anywhere here. Confirmed a
small, useful extension of §2.9 translating the moment-candidate reads: Postgres's
function-style `date(text)` parses and truncates a full `'YYYY-MM-DD HH:MM:SS'` string to just
the date identically to SQLite's `date()`, even without an explicit `substr()`
pre-truncation — verified directly against real Postgres, not assumed from the existing
`date(substr(...))` finding.

Verified: `tests/test_database_dual.py` now has 259 test functions (518 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 529 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `demo_funnel_leads` and two sender-lookup reads translated
— 257 of 364 methods, ~71%.** `upsert_demo_funnel_lead`/`get_demo_funnel_lead`/
`get_demo_funnel_lead_by_email`, the three `mark_demo_funnel_lead_*` lifecycle stamps
(briefing-sent, click, unsubscribed, converted — all idempotent, matching the SQLite
original's check-before-write guards), `get_demo_funnel_leads_due`, `list_demo_funnel_leads`,
plus `is_sender_blocked` and `get_active_senders_for_user` (both read against
`blocked_senders`/`blocked_domains`/`processed_emails`, already-translated tables). No new
gotcha shapes.

Verified: `tests/test_database_dual.py` now has 275 test functions (550 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 561 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `discovered_kids`/`discovery_telemetry` fully translated —
267 of 364 methods, ~73%.** `dismiss_grade_prompt`, `update_discovered_kid_mention_count`,
`get_discovery_signal_counts`, `list_pending_discovered_kids`, `mark_discovered_kid`,
`dismiss_all_discovered_kids`, `get_discovered_kid`, `purge_old_discovery_telemetry`,
`expire_old_discovered_kids`, `get_distinct_pending_child_names`.

New catalog entry, **§2.22**: SQLite's scalar `MAX(a, b)` (two-plus-argument form, distinct
from `MAX()` as an aggregate) doesn't exist in Postgres — `MAX()` there is aggregate-only, and
calling it with two plain scalars fails outright. Found translating
`update_discovered_kid_mention_count`'s `SET mention_count = MAX(mention_count, ?)`; fixed with
`GREATEST(a, b)` (untested `LEAST(a, b)` counterpart for MIN). Confirmed directly against real
Postgres, not assumed. Grepped for the same shape elsewhere — this is the only site in
`database.py`, but worth flagging since it's a distinct function family, not a syntax nit, in
case a `MIN(col, ?)` site turns up in the remaining ~97 methods.

Verified: `tests/test_database_dual.py` now has 290 test functions (580 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 591 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `learned_senders`, `learned_marketing_senders`, and the
`sender_kid_bindings` reads fully translated — 279 of 364 methods, ~77%.**
`upsert_learned_sender`/`get_learned_sender`/`list_learned_senders`/`delete_learned_sender`,
`list_sender_kid_bindings_grouped`/`get_user_corrected_bindings` (reads against
`sender_kid_bindings` — its writers, `auto_bind_sender_from_signals` and
`propagate_kid_correction`, are still pending), and the full `learned_marketing_senders` table
(`get_active_marketing_domains`/`get_cleared_marketing_domains`,
`upsert_learned_marketing_sender`, `clear_marketing_sender`, `activate_marketing_sender`,
`list_learned_marketing_senders`).

No new numbered gotcha, but one worth a note: `list_sender_kid_bindings_grouped`'s
`max(...)`/sort-by-timestamp logic explicitly casts `last_corrected_at`/`created_at` to
`str(...)` before comparing, since psycopg2's `RealDictCursor` returns native
`datetime.datetime` objects for `TIMESTAMP` columns (unlike SQLite's plain-string reads) —
mixing an `or ''` fallback with a real `datetime` would raise `TypeError` on comparison.
Same class of native-type awareness as `dedupe_child_history`'s sort earlier in this project,
applied proactively here rather than discovered by a failing test.

Verified: `tests/test_database_dual.py` now has 307 test functions (614 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 625 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22 (later still): `sender_kid_signals`' write paths and
`propagate_kid_correction` translated — 283 of 364 methods, ~78%.** `log_sender_kid_signals`,
`aggregate_sender_kid_signals` (recency-weighted per-domain rollup), `auto_bind_sender_from_
signals`, and `propagate_kid_correction` (the A3 Fix-It write-back: `extracted_entities`
decrement/boost, `learned_senders` bind, `sender_kid_bindings` routing prior).

New catalog entry, **§2.23** — caught by this batch's own test suite before it reached
Postgres in anger: `propagate_kid_correction`'s `extracted_entities` upsert used a bare
`mention_count = mention_count + 3` inside `ON CONFLICT DO UPDATE SET`, which Postgres rejects
outright as `AmbiguousColumn`. A bare column reference there is genuinely ambiguous between the
target table's current row and the implicit `excluded` pseudo-row — not a style nit. Fixed by
qualifying the target side explicitly: `extracted_entities.mention_count + 3`. Distinct from
§2.3's `excluded.col` note (that covers the RIGHT side of `col = excluded.col`, already
unambiguous) — §2.23 is specifically about self-referential arithmetic (`col = col + n`)
reading the target's CURRENT value. Confirmed the exact mechanism via a minimal scratch-table
reproduction, not just the error message. First `ON CONFLICT DO UPDATE` in this project to need
that shape; every earlier one only used the already-safe `col = excluded.col` form.

Verified: `tests/test_database_dual.py` now has 318 test functions (636 across both backends),
plus schema_drift's 4 and relative_date_translation's 7 — 647 total, all green — against local
Postgres 18.4 and the real Render dev instance.

**Update 2026-07-22: the rest of the `event_entities`/`entity_links`/`extracted_entities`
surface translated — 296 of database.py's 371 methods (~80%).** (`database.py`'s own method
count moved from 364 to 371 in the meantime — other sessions' unrelated feature work landing on
`main`, not scope creep in this migration.) This batch: `get_entities_for_user`, `create_entity`,
`accumulate_entity`, `update_entity_date`, `link_item_to_entity`, `set_entity_block_key`,
`get_links_for_entity` (the `event_entities`/`entity_links` Phase-0-rebuild table pair), plus
`upsert_extracted_entity`, `list_entities_for_child`, `count_entities_for_child` (the
`extracted_entities` sender-history-routing-prior table, already partly touched by
`propagate_kid_correction` in the previous batch). No new gotcha-catalog entry this batch — the
main thing worth flagging is a small, deliberate simplification: SQLite's
`link_item_to_entity` wraps its `canonical_id` back-pointer UPDATE in
`try/except sqlite3.OperationalError` to tolerate a "very old schema" where that column might
be absent; Postgres's `pending_events`/`action_items` always carry `canonical_id` per migration
`0001`, so the Postgres translation drops the try/except and updates unconditionally — mirrors
actual schema reality rather than a defensive branch that can never fire. 15 new test functions
(30 across both backends) added to `tests/test_database_dual.py`, covering: entity
creation/read/filtering, `accumulate_entity`'s union-kids-and-COALESCE-fill-nulls semantics
(including the "second date never overwrites the first" case), `update_entity_date`'s
overwrite + block_key re-derivation + empty-date no-op, `link_item_to_entity`'s
idempotent-create / already-linked / re-point-to-a-different-entity paths (verified against a
real `pending_events` row via the existing `_insert_event` helper), and
`upsert_extracted_entity`'s create-then-increment, invalid-input rejection, and multi-kid
comma-fanout paths. `event_entities` and `entity_links` added to `_PG_TRUNCATE_TABLES`.
Verified: 333 test functions (666 across both backends) plus schema_drift's 4 and
relative_date_translation's 7 — 677 total, all green — against local Postgres 18.4 and the real
Render dev instance; full local suite re-run clean (same 5 pre-existing unrelated
`test_design_refresh_variant.py` failures, confirmed via `git diff --stat` scoping to only this
batch's three files).

**Update 2026-07-22 (later same day): the full `scan_jobs` table translated — 301 of 371
methods (~81%).** `create_scan_job`, `update_scan_job`, `get_scan_job`,
`get_latest_scan_results`, `cleanup_scan_jobs`. Straightforward CRUD, no new gotcha — the one
relative-date shape (`cleanup_scan_jobs`'s `datetime('now', ?)` parametrized interval) is an
exact match for the already-catalogued §2.4 pattern (`(NOW() AT TIME ZONE 'UTC') + %s::interval`,
bound parameter string reused verbatim), same as `count_recent_dismisses_for_sender_domain`. 9
new test functions (18 across both backends), covering create/get, the three `update_scan_job`
status branches (`complete` sets results + completed_at, `failed` sets error + completed_at,
an in-progress status leaves completed_at NULL), `get_latest_scan_results`'s
most-recent-complete-with-results ordering (and that it correctly skips incomplete/resultless
jobs), and `cleanup_scan_jobs`'s age-based deletion. `scan_jobs` added to
`_PG_TRUNCATE_TABLES`. Verified: 342 test functions (684 across both backends) plus
schema_drift's 4 and relative_date_translation's 7 — 695 total, all green — against local
Postgres 18.4 and the real Render dev instance; full local suite re-run clean.

**Update 2026-07-22 (later still): the full `pdf_retry_queue` table translated — 305 of 371
methods (~82%).** `enqueue_pdf_retry`, `list_pdf_retry`, `bump_pdf_retry`, `dequeue_pdf_retry`.
No new gotcha — `INSERT OR IGNORE` maps to `ON CONFLICT (user_id, gmail_id) DO NOTHING` against
the table's existing `UNIQUE(user_id, gmail_id)` constraint (same pattern as every earlier
"idempotent enqueue" translation in this project); the one small mechanical note is that
SQLite's `conn.execute(...)` convenience calls (no explicit cursor) become `cursor =
conn.cursor(); cursor.execute(...)` since psycopg2 connections don't expose `execute` directly.
7 new test functions (14 across both backends): enqueue+list, idempotent-re-enqueue-does-not-
reset-attempts, missing-args no-op, the max-attempts cap filter, bump's attempts+last_attempt_at
update, and dequeue removal. `pdf_retry_queue` added to `_PG_TRUNCATE_TABLES`. Verified: 349
test functions (698 across both backends) plus schema_drift's 4 and relative_date_translation's
7 — 709 total, all green — against local Postgres 18.4 and the real Render dev instance; full
local suite re-run clean.

**Update 2026-07-22 (later still): the full `camp_backfill_queue` table plus the `list_camp_*`
reads and `backfill_child_programs_from_camp` translated — 313 of 371 methods (~84%).**
`list_camp_email_ids`, `list_camp_users`, `list_camp_emails_with_meta`, `enqueue_camp_backfill`,
`claim_camp_backfill_batch`, `mark_camp_backfill`, `camp_backfill_counts`,
`reset_camp_backfill`, `backfill_child_programs_from_camp`. New catalog entry, **§2.24** — a
real bug the local-Postgres verification step caught before this ever reached the real Render
instance: the shared `_CAMP_EMAIL_WHERE`/`_CAMP_PROCESSED_WHERE` SQL fragments contain `LIKE
'%camp%'`, and two of the three call sites pass a bound-parameter tuple. psycopg2 splices `%s`
placeholders into query text using Python's own `%`-formatting internally, but only when params
are actually passed — so an un-escaped literal `%` anywhere else in that same query text is also
misread as a formatting directive the instant params show up, failing with `tuple index out of
range`. Fixed by doubling to `%%camp%%`. Confirmed the fix is safe on both sides of the
params/no-params split: psycopg2 unescapes `%%` back to `%` when it does substitute, and when it
doesn't substitute (no params passed), Postgres's own `LIKE` treats two consecutive `%`
wildcards as equivalent to one, so the doubled pattern matches identically either way — verified
this equivalence directly against local Postgres rather than assuming it. This is the first
LIKE-with-literal-`%`-and-bound-params combination in the project; every earlier `LIKE
'%...%'` query happened to pass no params, so the collision never fired. See §2.24 for the full
writeup and the standing rule for future batches (double any `%` wildcard in a query that could
ever be called with bound params). 13 new test functions (26 across both backends): the
events+processed-emails UNION dedup for `list_camp_email_ids`, busiest-first ordering for
`list_camp_users`, gmail_id dedup for `list_camp_emails_with_meta`, the full
enqueue/claim/mark/counts/reset backfill-queue lifecycle (including the attempt-cap "stalled"
classification), and `backfill_child_programs_from_camp`'s CSV-to-programs conversion plus its
idempotent second-run no-op. `camp_backfill_queue` added to `_PG_TRUNCATE_TABLES`. Verified: 362
test functions (724 across both backends) plus schema_drift's 4 and relative_date_translation's
7 — 733 total, all green — against local Postgres 18.4 and the real Render dev instance; full
local suite re-run clean.

**Update 2026-07-22 (later still): the full `pending_form_submissions` table translated — 316
of 371 methods (~85%).** `stash_pending_form`, `consume_pending_form`,
`cleanup_expired_pending_forms`. No new gotcha — the one thing worth flagging is a straight
application of the already-known "psycopg2 returns a real `datetime` for TIMESTAMP columns,
SQLite returns the stored string" rule: `consume_pending_form`'s expiry check does a lexical
`created_at < cutoff_str` comparison (matching SQLite's own string-comparison approach, not a
SQL-side date function), so the Postgres translation explicitly `str()`-casts `row['created_at']`
before the comparison. Confirmed the resulting lexical comparison stays correct even with
Postgres's microsecond-precision suffix (a longer string with an identical prefix still sorts
after the plain cutoff, which is the correct direction). 7 new test functions (14 across both
backends): stash+consume round trip, single-use consumption, missing-token, the expiry path
(still deletes even when expired, single-use holds either way), the `None`-form_data default,
and the full `cleanup_expired_pending_forms` old-vs-fresh-row split. `pending_form_submissions`
added to `_PG_TRUNCATE_TABLES`. Verified: 736 test functions across both backends, plus
schema_drift's 4 and relative_date_translation's 7 — 747 total, all green — against local
Postgres 18.4 and the real Render dev instance; full local suite re-run clean.

**Update 2026-07-22 (later still): the full survey system translated — 319 of 371 methods
(~86%).** `mark_survey_answered`, `mark_survey_dismissed`, `get_survey_state` — the in-digest
school-recap survey, plain columns on `users` (no dedicated table). No new gotcha; entirely
already-catalogued patterns. 5 new test functions (10 across both backends): answer + state
round trip with a `days_per_kid` JSON blob, invalid-answer rejection, the no-`days_per_kid`
path, dismiss, and missing-user default state. No `_PG_TRUNCATE_TABLES` change needed (`users`
already truncated). Verified: 746 test functions across both backends, plus schema_drift's 4
and relative_date_translation's 7 — 757 total, all green — against local Postgres 18.4 and the
real Render dev instance; full local suite re-run clean.

**Update 2026-07-22 (later still): the full grade-advance system translated — 322 of 371
methods (~87%).** `advance_child_grade`, `plan_grade_advance_for_child`,
`execute_grade_advance_for_child`. `plan_grade_advance_for_child` is a PURE planner (no DB
access) shared verbatim in spirit between both backends — copied the exact same decision logic
so the dry-run preview and the real executor can never disagree, same rationale as the SQLite
docstring. Needed three new pure-helper imports from `database.py`
(`_grade_int_to_current_grade_text`, `_grade_int_to_current_grade_text_full`,
`grade_label_for`). One real fix worth flagging, caught by a dedicated regression test rather
than by inspection: the planner's internal `_recent()` idempotence check does
`(stamp or '').strip()` on `child.get('grade_advanced_at')` — fine under SQLite, where that
value is always a string, but the `child` dict this function receives can originate from a
Postgres dict-cursor row where TIMESTAMP columns come back as real `datetime` objects (the same
class of gotcha as `list_sender_kid_bindings_grouped`'s sort key and `consume_pending_form`'s
cutoff comparison, earlier in this project) — calling `.strip()` on a `datetime` raises
`AttributeError`. Fixed by coercing to `str()` first when the value isn't already a string.
Added a dedicated regression test (`test_plan_grade_advance_for_child_idempotent_with_real_db_
stamp`) that advances a real child row, re-fetches it (so `grade_advanced_at` is whatever type
the backend actually returns), and re-plans — this is the test that would have caught the bug
had it not been fixed proactively; confirmed it passes on both backends. 13 new test functions
(26 across both backends): grade increment + confirmed-stamp, top-grade and sentinel-negative
refusal, missing-child, the planner's normal-advance/skip-unknown-grade/skip-already-advanced/
nameless/at-top-grade paths, the executor applying a real plan and no-op'ing on
skipped/`None` plans, and the datetime-vs-string regression test above. No `_PG_TRUNCATE_TABLES`
change needed (`children` already truncated via `households`/`users` cascade). Verified: 772
test functions across both backends, plus schema_drift's 4 and relative_date_translation's 7 —
783 total, all green — against local Postgres 18.4 and the real Render dev instance; full local
suite re-run clean.

**Update 2026-07-22 (later still): the full critic/judge review + date-demotion/restore
surface translated — 332 of 371 methods (~90%).** `get_renderable_items_for_critic_sweep`,
`count_unreviewed_renderable_items`, `mark_event_critic_reviewed`, `mark_action_critic_reviewed`,
`mark_event_judge_reviewed`, `mark_action_judge_reviewed`, `demote_event_dateless`,
`restore_event_date`, `demote_action_dateless`, `restore_action_date`. No new gotcha — the one
thing worth confirming explicitly rather than assuming: `demote_event_dateless`'s CASE-guarded
stash (`demoted_start_time = CASE WHEN ... THEN start_time ELSE demoted_start_time END`) relies
on every SET right-hand side in a single UPDATE being evaluated against the PRE-update row, even
though the same statement's `start_time = ''` clears that column moments later. This is standard
SQL-spec behavior both engines implement identically (not a SQLite quirk this migration had to
work around), but it's exactly the kind of "seems too clever to just work" pattern this project
verifies rather than assumes — the round-trip demote-then-restore test (which would fail loudly
if Postgres evaluated SET clauses sequentially instead of atomically) passed clean on the first
try against both local and real Render Postgres. 14 new test functions (28 across both
backends): the critic-sweep bin-split and reviewed-row exclusion, the marker_col whitelist
rejection (a literal SQL-injection-shaped string, confirmed harmlessly rejected before it ever
reaches a query), zero-limit and judge-marker variants, the unreviewed count, both mark-reviewed
methods on both item kinds, the missing-row false path, and the full demote/restore round trip
for both events and actions (including the second-demote-doesn't-overwrite-the-stash case and
the noop-when-never-demoted case). No `_PG_TRUNCATE_TABLES` change needed (`pending_events`/
`action_items` already truncated). Verified: 800 test functions across both backends, plus
schema_drift's 4 and relative_date_translation's 7 — 811 total, all green — against local
Postgres 18.4 and the real Render dev instance; full local suite re-run clean.

**Update 2026-07-22 (later still): the full hidden-items surface translated — 337 of 371
methods (~91%).** `get_hidden_judge_relevance_rows`, `get_hidden_topics`,
`get_user_unhidden_topics`, `mass_unhide_topic_rematch`, `get_hidden_items_for_user_since`. Two
things worth flagging:

1. **Another §2.24 hit** — `get_hidden_topics`'s `hidden_reason LIKE 'judge_relevance:%'` runs
   with bound parameters, so the literal `%` needed doubling to `%%` (same fix, same mechanism,
   caught proactively this time by applying the standing rule rather than by a failing test).
2. **A named finding, not a translation bug**: `get_hidden_judge_relevance_rows`'s
   `action_items` query selects a `source_sender` column that table has never had on EITHER
   backend (only `pending_events` does) — confirmed via `PRAGMA table_info` and the Postgres
   migration SQL directly. The query always raises, is caught by the method's own fail-safe
   `try/except`, and the `actions` half of its return value is always empty — a pre-existing
   `database.py` bug, not something this migration introduced. Mirrored faithfully per this
   project's "mirror, don't fix" rule (see the `get_pending_drips` divergence, an earlier
   instance of the same principle) — see the new named-finding writeup right after §2.24 in
   this doc. The dual-backend test documents and asserts the actual (buggy) behavior with a
   docstring explaining why, rather than the behavior a reader might assume was intended.

7 new test functions (14 across both backends): judge-relevance rows (asserting the
events-only actual behavior above) and user-scoping, hidden-topics including
`:topic_rematch` children while excluding `family_noise`, user-recovered topics, the
mass-unhide dry-run-vs-execute round trip (confirming a plain `judge_relevance` hide survives
untouched while only `:topic_rematch` children get cleared), and the digest footer's
marketing/dismissed exclusion filter. No `_PG_TRUNCATE_TABLES` change needed. Verified: 814
test functions across both backends, plus schema_drift's 4 and relative_date_translation's 7 —
825 total, all green — against local Postgres 18.4 and the real Render dev instance; full local
suite re-run clean.

**Update 2026-07-22 (later still): the digest-scheduling/billing-eligibility/user-management
core translated — 350 of 371 methods (~94%).** `claim_first_digest`, `release_first_digest`,
`mark_roster_confirmed`, `unmark_roster_confirmed`, `delete_user`, `get_users_due_for_digest`,
`get_abandoned_billing_eligible_users`, `mark_abandoned_billing_email_sent`,
`mark_reauth_required`, `disengaged_winback_segment`, `get_digest_content`, `verify_ownership`,
`ensure_owner_parent`, `add_label_parent`. Three things worth flagging:

1. **A severe finding, flagged prominently above (not folded into the routine catalog)**:
   `delete_user` is completely broken under Postgres for every normal user, because its
   cleanup-table list has never included `households`, and every user has one. See the
   ⚠️ MUST-FIX-BEFORE-CUTOVER writeup right after §2.24/the hidden-judge-relevance named
   finding. Mirrored faithfully (same table list as `database.py`), not fixed — the dual-backend
   test documents the actual per-backend divergence (SQLite orphans silently, Postgres raises
   `ForeignKeyViolation`) rather than asserting a uniform success neither backend can honestly
   deliver.
2. **A second named-finding-style divergence, same class as `get_pending_drips`**:
   `get_abandoned_billing_eligible_users` compares a TIMESTAMP column to a Python
   `.isoformat()` cutoff string via lexical TEXT comparison under SQLite (no real date type),
   which can misjudge same-day time-of-day; under Postgres the same comparison parses the ISO
   string as a real timestamp and compares chronologically — more correct there, not a bug this
   migration needs to work around. Not fixed on the SQLite side; flagged for the same Phase 3
   dual-write validation as `get_pending_drips`.
3. **Another `str()`-cast fix for the "Postgres returns a real datetime" gotcha class**:
   `disengaged_winback_segment`'s sort key mixed `last_opened_at` (a real `datetime` under
   Postgres) with a `''` string fallback — `str()`-cast first, same fix shape as
   `list_sender_kid_bindings_grouped` and the grade-advance planner's `_recent()` check earlier
   in this project.

`delete_user`'s Postgres translation also needed a genuine SQL-dialect swap unrelated to the
above: SQLite's `sqlite_master` table-existence check becomes `information_schema.tables`
(Postgres's portable standard-SQL catalog view, already used elsewhere by
`test_schema_drift.py`). 24 new test functions (48 across both backends, except `delete_user`'s
one test which is intentionally backend-branching rather than parameterized identically):
first-digest claim/release atomicity, roster confirm/unmark, the delete-user divergence, digest
scheduling by time-of-day, the abandoned-billing eligibility filter (recent-signup and
already-paying exclusions), the win-back segment's zero-open-first ranking and email-exclusion
and inactive/non-paying exclusion, digest content fetch with user-scoping, table-ownership
verification (including the disallowed-table `ValueError`), and the owner/label
`digest_parents` row creation. No `_PG_TRUNCATE_TABLES` change needed. Verified: 837 test
functions across both backends (note: this count includes the backend-branching delete_user
test as one function, not two identical ones), plus schema_drift's 4 and
relative_date_translation's 7 — 873 total, all green — against local Postgres 18.4 and the real
Render dev instance; full local suite re-run clean.

**Update 2026-07-26: the originally-scoped Phase 1 method list is COMPLETE — 367 of
database.py's 377 methods (~97%).** `get_user_by_phone`, `upsert_discovered_kid`,
`record_claude_call`, `get_claude_spend_rollup`, `get_sender_history_entities`,
`upsert_class_life_entry`, `get_class_life_for_week`, `cleanup_old_records`, `gate_day_stats`,
`get_user_priorities`, `set_user_priorities`, `delete_reparse_targets`,
`log_attribution_correction`, `log_classification_outcome`, `resolve_classification_outcomes` —
the full remaining tail from the previous update. No new gotcha-catalog entries; every pattern
in this batch (`datetime('now', ?)`/`datetime('now', '-N days')` parametrized and inlined
intervals, `date('now', '-N days')` as a whole-day integer offset with a `::text` cast against
`substr(...)`-derived TEXT columns, `date(col) = ?` as `col::date = %s::date`, `INSERT OR
IGNORE` as `ON CONFLICT ... DO NOTHING`) was an application of an already-catalogued §2.4/§2.3
shape. One thing worth confirming rather than assuming:
`resolve_classification_outcomes` passes a raw Python `datetime` object (not `.isoformat()`) as
its cutoff parameter — checked directly that this does NOT hit the `get_pending_drips`/
`get_abandoned_billing_eligible_users` lexical-comparison trap, because SQLite's own (deprecated)
default datetime adapter produces a space-separated string matching `CURRENT_TIMESTAMP`'s own
format, and psycopg2 adapts a native `datetime` directly — both backends compare chronologically
correctly here. 37 new test functions (74 across both backends) covering every method above,
including `cleanup_old_records`'s future-vs-past event/action retention rules and its
scoped-vs-global (`user_id=None`) code paths, `gate_day_stats`'s per-status-bucket counts,
`delete_reparse_targets`'s confirmed/done protection guards, and `resolve_classification_outcomes`'s
confirmed/no_action/mixed bucketing. `claude_calls`, `classification_outcomes`,
`attribution_corrections`, and `class_life_history` added to `_PG_TRUNCATE_TABLES` — two of
this batch's own new tests (`test_record_claude_call_missing_caller_is_noop`,
`test_resolve_classification_outcomes_buckets_confirmed`) failed on first run against local
Postgres from cross-test row leakage before that fix, a reminder that a missing truncate-list
entry fails LOUD (wrong counts) rather than silently. Verified: 940 test functions across both
backends, plus schema_drift's 4 and relative_date_translation's 7 — 947 total, all green —
against local Postgres 18.4 and the real Render dev instance; full local suite re-run clean.

**Update 2026-07-26 (later same day): the 6 methods that landed mid-session are also
translated — 373 of database.py's 377 methods (~99%). Only the 5 permanently-unported
bootstrap methods remain; every real translatable method in `database.py` now has a
`database_pg.py` counterpart.** `set_preview_mode`, `clear_preview_mode`, `is_previewing`,
`list_previewing_users`, `record_texting_beta_request`, `detected_camps_restore`. Two things
worth flagging:

1. **A new Alembic migration was required, not just a method translation**: `record_texting_
   beta_request` creates its own table lazily, inline inside the method
   (`CREATE TABLE IF NOT EXISTS texting_beta_requests`, `database.py:4331-4338`) — the ONLY
   table in the entire codebase created this way; every other one goes through `_init_db()`.
   Grepped the whole class body to confirm this is genuinely singular before treating it as an
   edge case rather than a pattern needing a general fix. Added migration `0008` +
   `migrations/sql/0008_texting_beta_requests.sql` (same table, matching the SQLite DDL) and
   applied it to all three Postgres targets (local dev, local test, the real Render dev
   instance) — same "mirror the schema, don't invent new behavior" discipline as every prior
   migration this project has added.
2. **A real, narrow test-infrastructure gap this surfaced, fixed rather than worked around**:
   `test_schema_drift.py`'s `_live_sqlite_tables()` only instantiates `Database()` (which runs
   `_init_db()`) — it never calls `record_texting_beta_request()`, so it couldn't see the one
   lazily-created table, and `test_no_orphaned_migrations` flagged migration `0008` as a false
   positive (a migration for a table the guard couldn't observe existing on the SQLite side).
   Fixed by having `_live_sqlite_tables()` also call `record_texting_beta_request()` once with
   placeholder args, purely for its `CREATE TABLE IF NOT EXISTS` side effect — this makes the
   helper genuinely live up to its own stated purpose ("every table a fresh `Database()`
   actually creates... reflects what really gets created") rather than narrowing the test's
   detection power. Separately, the migration's own SQL used `CREATE TABLE IF NOT EXISTS`
   (mirroring SQLite's idempotent lazy-create) — the test's regex parser
   (`CREATE TABLE\s+(\w+)`) isn't `IF NOT EXISTS`-aware and captured the literal word `IF` as a
   phantom table name, breaking `test_no_orphaned_migrations` a second, different way. Grepped
   to confirm every other migration's `CREATE TABLE` statement omits `IF NOT EXISTS` (Alembic
   tracks applied revisions itself, so per-statement idempotency isn't needed there) and
   dropped it from `0008`'s SQL to match convention, rather than teaching the regex a new case
   for a pattern nothing else uses.

14 new test functions (28 across both backends): the full preview-mode lifecycle (set with an
explicit date, set with the `'always'` default, the started-at-stamps-once idempotence, both
expired/not-yet-expired date-comparison branches, the no-user/no-preview-set fail-closed paths,
and the review-surface listing), the texting-beta upsert-refreshes-not-duplicates behavior, and
`detected_camps_restore`'s dry-run-vs-execute round trip (confirming a plain-not-keepable row
stays dismissed while only the keepable one gets restored). `texting_beta_requests` added to
`_PG_TRUNCATE_TABLES`. Verified: `test_database_dual.py` + `test_schema_drift.py` (now
genuinely all green, not green-with-a-workaround) + `test_relative_date_translation.py` — 975
total, all green — against local Postgres 18.4 and the real Render dev instance; full local
suite re-run clean.

`_get_connection`/`_init_db` and `backfill_household_schedules`/`backfill_households`/
`normalize_school_names` remain deliberately unported — SQLite boot-only machinery with no
Postgres equivalent (schema comes from Alembic); this is the permanent, by-design remainder of
Phase 1's method-translation work, not a to-do.

**Known schema drift since the Phase 0 snapshot (2026-07-16), now closed:** `sms_pending_confirms`
(commit `6718462`) had no migration — fixed via `0002` + the drift guard test, see §5. The
guard is the permanent fix; watch for it firing again as `main` keeps moving fast (multiple
commits/day from other sessions), and remember it's a static check (`pytest tests/
test_schema_drift.py`, no live Postgres needed) — it only catches drift when actually run, so
running the full suite regularly (already the norm) is what keeps it live.

**Retired from this list (handled elsewhere, per the hub):** `claude_calls`/`capture_log`
retention (hub, in parallel); the original households/users mismatch (resolved, folded into
the Stripe reconciliation, §5); the `PASTE_USER_ID_HERE` rows (hub's own admin tooling); the
`ON DELETE` schema proposal (§4's cutover checklist area) is still awaiting hub sign-off
before being applied as a migration — not retired, just not actionable without that sign-off,
which isn't a self-directed decision under the autonomy grant's escalation triggers (it's a
non-reversible-schema-decision-adjacent call).
