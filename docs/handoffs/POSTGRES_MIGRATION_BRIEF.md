# Postgres Migration Session Brief — start here

You are a dedicated execution session for DailyNest's most consequential piece
of infrastructure debt: moving the production database off SQLite-on-a-single-
Render-disk onto Render's managed Postgres. Read `CLAUDE.md` in full first and
follow it without exception. The advisor hub (a separate Fable session) owns
architecture and product judgment and talks to Alix directly — this migration
touches every paying customer's data, so **treat every irreversible step as
requiring an explicit go from the advisor hub or Alix, not your own judgment.**

## Why this migration, and why it's worth a dedicated session

Three real problems trace back to one root cause: the entire product's state
lives in a single SQLite file (`/var/data/dailynest.db`) on a Render
persistent disk attached to one web service instance.

1. **Deploy blackout windows exist because of this.** A disk can only be
   attached to one running copy of the service at a time, so Render can't do
   its normal seamless deploy (boot new, switch traffic, retire old) — it has
   to stop the old copy before starting the new one. That gap is the outage
   window that forces every push to dodge 6:30–8:30 AM/PM Eastern. Postgres
   lives outside any single web service instance, so this constraint
   disappears entirely — true zero-downtime deploys, any time of day.
2. **The backup system shipped 2026-07-15 is a workaround, not a real
   answer.** It's a nightly `sqlite3 .backup` snapshot shipped to Cloudflare
   R2 (`backup_service.py`, dark behind `BACKUP_ENABLED`). It's good
   insurance but it's still "hope the nightly snapshot was recent enough."
   Postgres on Render comes with continuous backups and point-in-time
   recovery as a product feature — this migration is what makes "we have a
   real backup story" actually true instead of "we built a good workaround."
3. **Scale ceiling.** SQLite write-locks the whole file per write. Fine at
   ~50 customers. Not fine at 500. This migration is the unblock for growth,
   not just an outage fix.

This deserves its own session because it's genuinely careful, multi-day work
— schema translation, a dual-write or backfill period, a verified cutover,
rollback readiness — and it will get starved of attention if it's squeezed
between marketing tasks and daily fires in the advisor hub. Own it fully.

## Scope of what you're moving

`database.py` (~14,300 lines) defines 69 tables via inline
`CREATE TABLE IF NOT EXISTS` + `try/except ALTER TABLE` migrations inside
`_init_db()`. Every table access goes through `self._connection()` context
managers using raw `sqlite3`. There is no ORM. Read `database.py` end to end
before touching anything — this brief does not enumerate the schema because
the code is the source of truth and it changes; enumerating it here would go
stale immediately.

## Non-negotiables (from CLAUDE.md, restated because this project raises the
stakes)

- Never touch the production database directly without a dry-run path proven
  first on a copy.
- Nothing about this migration should be visible to a customer as a
  regression: no double-sent digests, no lost events, no auth breakage, no
  silently dropped rows. A silent drop of a real item is the cardinal sin
  everywhere in this codebase; here it also means a silently lost row of
  someone's family data.
- Every phase must have a tested rollback path BEFORE you execute the next
  phase, not designed after.
- This is a live paying product. There is no maintenance-window luxury — the
  business runs a strict deploy blackout policy already; a migration cutover
  is not an exception to ask for, it's a harder version of the same problem
  you need to solve within.

## Recommended phasing (adjust with real findings, but don't skip a phase)

**Phase 0 — Plan, in writing, before any code.** Produce
`docs/handoffs/POSTGRES_MIGRATION_PLAN.md`: full table inventory with
row-count estimates (query prod read-only via `/admin/sql?key=$ADMIN_KEY`,
SELECT only), which tables are hot-write (pending_events, action_items,
processed_emails, digest_jobs) vs cold/config, SQLite-specific things that
need translation (TEXT-typed booleans/dates, `INSERT OR IGNORE`, the
inline-migration-via-ALTER pattern, any use of SQLite's dynamic typing that
Postgres won't tolerate), and your proposed cutover strategy. Get this
reviewed by the advisor hub before writing migration code.

**Phase 1 — Provision + schema.** Stand up a Render Postgres instance
(start on a low tier; right-size later). Translate the schema. Do NOT hand-
port the inline SQLite migration pattern — use a real migration tool
(Alembic is the standard choice for a Python/Flask app; justify if you pick
something else) so future schema changes aren't back to the ad hoc
`CREATE TABLE IF NOT EXISTS` style. This is also the moment to decide
whether `database.py`'s raw-SQL style survives (translated to
psycopg2/SQLAlchemy Core) or whether a thin ORM layer is worth introducing —
recommend against a full ORM rewrite given the codebase's size and the risk
of introducing new bugs; a `database.py` with the same public method
signatures but a Postgres driver underneath is the safer shape.

**Phase 2 — Backfill + verification, SQLite still authoritative.** One-time
backfill of all current data into Postgres. Build a verification pass that
diffs row counts and spot-checks content between the two stores per table.
Nothing reads from Postgres yet in production.

**Phase 3 — Dual-write, SQLite still authoritative for reads.** Every write
path writes to both stores. Run this for a real observation window (days,
not hours) with the verification pass from Phase 2 running continuously.
This is where you catch every write path Phase 0's inventory missed.

**Phase 4 — Cutover.** Flip reads to Postgres behind a kill switch env flag
(house idiom: default OFF, read at call time, one flip to revert to SQLite).
Keep dual-write running for a burn-in period after cutover so SQLite stays a
live rollback target, not a stale snapshot. Only after a clean burn-in period
does dual-write stop and SQLite get retired (archived, not deleted, for a
defined retention period).

**Phase 5 — Cleanup.** Retire the SQLite disk, update `render.yaml` and this
repo's docs (`CLAUDE.md`'s "Render disks are 1:1 with a service" note and
the deploy-blackout guidance both become stale — update them). Confirm the
`backup_service.py` R2 snapshot system either gets retired in favor of
Postgres's native backups or repurposed (your call, document the reasoning).

## Deploy blackout still applies to you

Every code push in every phase still restarts the web service. Check
`TZ=America/New_York date` before every push, same as any other session. The
one exception you'll need to plan explicitly: Phase 4's actual cutover flip
is a bigger event than a normal push — schedule it deliberately, tell the
advisor hub the planned window in advance, don't just let it fall wherever a
push happens to land.

## Tools

- Read-only prod SQL for scoping: `/admin/sql?key=$ADMIN_KEY` (SELECT only).
- `ADMIN_KEY` lives in Render env + Alix's password manager. Never commit it.
- Render dashboard access for provisioning Postgres — if you don't have it,
  ask the advisor hub to loop in Alix; provisioning a paid resource is a
  founder-visible cost decision, not yours to make silently.

## What NOT to do

- Don't touch `docs/september/*` — growth session's territory.
- Don't execute Phase 4 (the actual cutover) without an explicit go from the
  advisor hub. Everything through Phase 3 can proceed on your own judgment
  with tests and review; the cutover cannot.
- Don't delete the SQLite file or disk at any point in this project without
  a defined, advisor-hub-approved retention period having passed.
- Don't let this become a rewrite. The goal is the same product on a better
  foundation, not a chance to redesign `database.py`'s API.

## Definition of done for a session run

You're mid-project; most runs end with a phase advanced and a written status
update, not a finished migration. Always leave `docs/handoffs/
POSTGRES_MIGRATION_PLAN.md` current with exactly which phase you're in, what
passed verification, and what the next concrete step is, so the next session
(or the advisor hub) can pick up without re-deriving context.
