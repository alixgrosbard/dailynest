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

SQLite's `datetime('now', '-N days')` / `date('now', '-N days')` / `julianday(a) - julianday(b)`
idiom appears **dozens of times** across `database.py` and `web_server.py` — sliding-window
queries ("digests sent in the last 7 days", "dismissed in the last 90 days", hours-elapsed
calculations for reminder logic) are one of the most common query shapes in this codebase.
Representative examples:

- `web_server.py:2636` — `created_at > datetime('now', '-1 day')`
- `web_server.py:16432` — `created_at >= datetime('now', '-14 days')`
- `database.py:7794-7796` — `julianday('now') - julianday(created_at) <= 30/90/180` (LUP
  recency-decay tiers)
- `database.py:13613` — `(julianday('now') - julianday(created_at)) * 24.0` (hours-elapsed)

None of these have a syntactic Postgres equivalent — every one needs a per-call rewrite:
- `datetime('now', '-N days')` → `NOW() - INTERVAL 'N days'`
- `date('now', '-N days')` → `CURRENT_DATE - INTERVAL 'N days'`
- `julianday(a) - julianday(b)` → `EXTRACT(EPOCH FROM (a::timestamp - b::timestamp)) / 86400`

**This is the largest single line-item of translation effort in Phase 1** — not
conceptually hard, but it's dozens of individually-reviewed call sites, not a
find-and-replace, because the exact interval and unit (days vs hours) varies per site. Budget
real time for this and write a few regression tests per call site rather than trusting a
mechanical rewrite. (Note: raw counts of `strftime(`/`date(`/`datetime(` greps are noisy —
many hits in `web_server.py` are Python's `.strftime()` method or the `datetime(...)`
constructor, not SQL. Grep for the SQL-string context specifically, as done above, rather than
trusting a bare grep count.)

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
  before provisioning, per the brief; this is a paid resource I won't create silently).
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

### Phase 3 — Dual-write, SQLite still authoritative for reads

- Every write path (`database.py`'s public methods) writes to both stores.
- Run for a real observation window (days), verification pass from Phase 2 running
  continuously to catch drift.
- This is where any write path Phase 1's translation missed shows up as a diff, not a silent
  gap — that's the point of running it for days, not hours.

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

## 5. What's NOT done yet / where the next session picks up

1. **This document has not yet been reviewed by the advisor hub.** Per the brief, Phase 1 code
   should not start until that review happens — this is the single next concrete step.
2. No code has been written. No Postgres instance has been provisioned. No `requirements.txt`
   changes made.
3. Two open questions to raise with the advisor hub alongside the review, surfaced by the real
   row counts: (a) should `claude_calls` and `capture_log` get a retention/TTL policy before
   their shape is locked into a Postgres migration, given they're 58% of all rows in the
   database and have no purge logic today; (b) the `households` (54) vs `users` (51) count
   mismatch noted in §1 — worth a quick sanity check, likely benign (soft-deleted merge
   history) but not yet confirmed.
4. Once Phase 1 is approved and underway: provisioning Postgres itself is a founder-visible
   cost decision (per the brief) and still needs Alix/advisor-hub sign-off even after this
   plan is approved — approving the plan is not the same as approving the spend.
