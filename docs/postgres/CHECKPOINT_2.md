# Checkpoint 2 — Condition 1 answer (pre-execute), then rehearsal results

Per Checkpoint 1's verdict: PASS with three conditions. This file opens with Condition 1,
resolved before the rehearsal execute runs, per the hub's explicit instruction ("Answer with
evidence in the Checkpoint 2 report; if (c), fix before execute"). The full Checkpoint 2
report (row-count parity, skip log, both databases enumerated by the same queries) gets
appended below once the actual `--execute` rehearsal happens.

## Condition 1: the 19 orphaned `digest_parents.user_account_id` references

**Question:** the hub's independent scan found 19 orphaned `user_account_id` references in
`digest_parents` that the script's skip log doesn't show as a distinct reason (its
digest_parents skips are 24, all reason `user_id`). Three options: (a) the script validates
user_account_id and those 19 overlap the 24 user_id skips, (b) Postgres carries no FK on
user_account_id so they insert harmlessly, (c) the real run fails on those 19 mid-table.

**Answer: (a).** The script validates `user_account_id`, and every one of those 19 rows is
already inside the 24 `user_id` skips. Evidence below rules out (b) and (c) directly, then
proves (a) rather than assuming it.

**Ruling out (b) — the FK is real and enforced.** Queried `information_schema` against dev
Postgres directly:

```sql
SELECT conname, confrelid::regclass FROM pg_constraint
WHERE conrelid = 'digest_parents'::regclass AND contype = 'f';
```

Returns two distinct constraints: `digest_parents_user_id_fkey` and
`digest_parents_user_account_id_fkey`, both referencing `users.id`. Both are picked up by
`_pg_foreign_keys()` in `scripts/postgres_backfill.py` (verified — it returns both as separate
rows, not deduped or dropped). (b) is false.

**Ruling out (c) — a bad `user_account_id` gets skipped, not attempted.** Built a synthetic
SQLite test DB with one real user and one `digest_parents` row that has a VALID `user_id` but
an INVALID `user_account_id` (the exact shape Condition 1 asks about — a row that would NOT
be caught if the script only checked `user_id`). Ran the dry run against it:

```
rows: source=3 would_insert=2 skipped=1
```

Report detail for `digest_parents`:
```
skip_reasons: {'user_account_id -> users.id does not resolve': 1}
skip_log[0]: {'fk_column': 'user_account_id', 'fk_value': '<bad-uuid>', 'reason': 'user_account_id -> users.id does not resolve'}
```

The row was correctly skipped and correctly attributed to `user_account_id`, not silently
inserted and not attempted-then-failed. (c) is false — nothing in this shape reaches the
insert statement.

**Confirming (a) with evidence, not inference.** The remaining question: in real production,
do the 19 `user_account_id`-bad rows overlap the 24 `user_id`-bad rows, or are some of them
additional rows the script's reported skip count would have missed?

Read the per-row check in `run_backfill()` (`scripts/postgres_backfill.py:304-315`): for each
row, it loops over every FK column on the table and only sets `bad_fk` (and `break`s) on a
column whose value fails to resolve. A column that resolves fine is simply skipped over — the
loop keeps going to the next FK column. This means order of FK columns only matters for rows
where **both** columns are bad (determines which single reason gets recorded); for a row where
only one column is bad, that column's reason is always the one recorded, regardless of check
order. The synthetic test above is a direct instance of this: `user_id` resolved fine, the loop
moved on, found `user_account_id` bad, and reported that.

Given that mechanism, if production had even one `digest_parents` row with a valid `user_id`
but a bad `user_account_id`, the real dry run's `skip_reasons` for `digest_parents` would show
at least one `user_account_id -> users.id does not resolve` entry. It doesn't — the real dry
run (pasted earlier this checkpoint sequence) reported all 24 digest_parents skips under the
single reason `user_id -> users.id does not resolve`, zero under `user_account_id`.

Therefore: zero production rows have valid `user_id` + bad `user_account_id`. Every row with a
bad `user_account_id` also has a bad `user_id` (or both are bad and `user_id` is the reason
reported). The 19 `user_account_id` orphans are a full subset of the 24 `user_id` orphans —
not 19 additional, uncounted rows. Total digest_parents skip count of 24 already covers all of
them. No script change needed.

**Net effect on the rehearsal:** none. The 2,447 figure from the original dry run already
accounts for every one of these 19 rows (they were already being skipped, just filed under the
`user_id` reason since that's also broken on the same rows). Nothing to fix before execute.

---

## Rehearsal execute — pending

Not yet run. Per Condition 3, this needs a founder-triggered quiet window outside the
6:30-8:30 AM/PM ET digest-send windows. Once Alix triggers it, this section gets the row-count
parity report, the skip log diff against the dry run's prediction, and both databases
enumerated by the same queries per the charter's Checkpoint 2 definition.
