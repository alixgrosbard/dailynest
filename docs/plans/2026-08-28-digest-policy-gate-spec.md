# Digest policy gate

## Goal

Decide which post-writer policy removes the most junk without deleting
important kid-related information. The comparison must isolate policy effects from model wobble and
must never send or persist customer-facing changes.

## One frozen run

For each family and night, the gate performs exactly:

1. one Gmail gather;
2. one Digest 2.0 writer call with `persist=False` and `check=False`;
3. one checker call over that exact written letter and Gmail evidence;
4. four deterministic policy applications to deep copies of the same letter
   and checker findings;
5. four renders through the live Digest 2.0 renderer in read-only mode.

No policy may call the writer or checker again.

## Policies

| Policy | Acting checker findings |
|---|---|
| `no_second_reader` | None |
| `as_shipped` | Every acting finding returned by the checker |
| `bulk_and_duplicates` | Only `marketing`, `newsletter_prose`, and `duplicate` findings that hide or fold |
| `protect_kid_info` | Same as `as_shipped`, except a hide or fold targeting protected kid information becomes report-only |

Every writer row is presumed protected. A checker label alone cannot remove
that protection. A row becomes eligible for removal only when it is stale or
already dismissed, is an exact duplicate with a non-dropped survivor, or has
both a removable junk label and independent deterministic non-kid evidence in
its own text. Registered child names, registered school
names, and row text or metadata protect school, childcare, after-school,
sports and leagues, arts, tutoring and clubs, camps, appointments, parties,
deadlines, forms, kid payments, schedule, location and cancellation changes,
and required gear or supplies. Ambiguous rows stay protected. This is an experiment-only classifier and does
not add a production removal rule.

## Family table

Each policy row reports:

- visible rows kept;
- rows dropped;
- protected kid-information rows lost, listed by title, child, and date;
- checker-identified junk rows still visible, listed by title, child, and date;
- junk rows removed;
- the rendered subject and HTML artifact name.

Rows are identified by their original `(kind, index)` position. Titles are
display text, not identity, so same-title siblings remain distinct.

## Nightly decision

Aggregate each policy across every conclusive family in the nightly batch.
An inconclusive family makes the night inconclusive.

For one night:

1. Exclude every policy that lost any protected kid-information row.
2. Among the remaining policies, find the unique policy that removed the most
   checker-identified junk.
3. If every policy lost protected kid information, return `guard_failed` and do not pick.
4. If the lead is tied, return `tie` and do not pick.

The gate names a winner only when the same unique policy wins on three
consecutive conclusive nights. Missing dates, different nightly winners,
ties, and guard failures all return no winner with a reason.

## Safety and operations

- `DIGEST_POLICY_GATE_ENABLED` defaults off and is read at call time.
- `DIGEST_POLICY_GATE_ACCOUNTS` may only narrow the live Digest 2.0 roster.
- The nightly batch runs sequentially inside the shared quiet-window gate.
- An atomic day claim prevents the in-process and external watchdogs from
  starting the same batch twice.
- Reports and rendered HTML live under the persistent disk only.
- The gate emails nobody and writes no customer tables.
- `/admin/digest-policy-gate` reads saved results or runs an authenticated
  manual comparison.

## Explicit non-goals

- This gate does not measure important kid mail the writer omitted.
- The checker is the source of the junk labels for this policy comparison; it
  is not declared ground truth for end-to-end Digest quality.
- This gate does not promote the letter ledger or change a customer send.
- This gate does not add a fifth policy or an ad hoc tie-break.
