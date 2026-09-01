# Ledger backed advance Digests

**Status:** approved direction, implementation in progress. Default off. No
deployment or production configuration change is part of this work.

## The product decision

DailyNest will stop rewriting the whole family briefing every morning. The
existing Digest 2.0 writer remains the one editorial brain, but after the first
letter its job changes from writing a replacement letter to writing evidence
backed changes to a durable family fact list.

The customer letter is then a deterministic view of that list:

1. Read every connected family source.
2. Let one writer propose additions or corrections with source evidence.
3. Apply only changes that code can prove from that evidence.
4. Select every fact due for this letter.
5. Render every selected fact exactly once in chronological order.
6. Store the finished subject, HTML, and text hours before the send time.
7. At the send time, mail those stored bytes. Do not write or render again.

This is a replacement architecture for the letter, not another downstream
cleanup rule.

## Why this is the right boundary

The live 2.0 writer is often good. The recurring failure is that the system
asks it to reconstruct the entire week from a changing inbox slice and memory
prompt on every run. Reworded duplicates, forgotten school days, and blank
letters are predictable results of that design.

A permanent fact list changes the unit of work. A fact survives until new
primary evidence or a parent action changes it. The model no longer gets a
daily opportunity to forget everything it already knew.

## Sources

Gmail is one source, not the source. The admission boundary accepts evidence
from:

* primary email
* trusted Google Calendar invitations, updates, reminders, and cancellations
* connected household calendars
* published school and childcare calendars
* after school, sports, arts, tutoring, camp, medical, and other connected
  program sources

Machine generated mailbox summaries are never evidence. They may not add,
date, corroborate, or remove a row. A trusted kid calendar notification is a
direct calendar source, not a mailbox summary, and is admitted before roundup
exclusion so that classification cannot throw away the clearest event fact.

PR 277 is the open source collection work. This PR does not duplicate its
calendar or web discovery. It provides the stable fact admission seam that PR
277 can feed when it lands. Sources already available on current main feed the
same seam now.

## The one editorial brain

The existing 2.0 writer writes the first ledger once. On later runs it receives
the standing rows and only evidence not previously read. It may propose:

* add a new fact
* update a filled field when new primary evidence says it changed
* fill an empty field from that row's own evidence
* mark a fact completed or cancelled when primary evidence says so

Every acting change cites a source and a verbatim quote. Code verifies the
quote and source. A failed change leaves the existing row untouched.

No downstream model rereads the finished letter. Deterministic validation may
blank a child name the evidence does not prove. It never supplies or changes a
child name. Validation considers the row's stored source evidence as well as
the incoming title so a short display title cannot erase a proved child.

## Identity and deletion

Each fact receives a stable row id once. Ops address that id. Similar titles
are never enough to merge rows. If two rows might be duplicates, both remain
visible and the run records the uncertainty. A visible duplicate is safer than
a silently deleted health form, school date, or appointment.

Direct calendar identity cannot depend on the Gmail notification id because a
calendar provider may send a new reminder message for the same event. Prefer
the calendar event and recurrence identity. When that is unavailable, use the
normalized title plus the exact stated date, time, and location. A same-title
message on a different date is a separate visible fact unless the source
explicitly identifies it as an update. This keeps a reworded reminder from
resurrecting a parent-hidden row and keeps a later event from cancelling an
earlier one.

Rows are removed only by:

* explicit parent action
* a cited primary source that says the fact was cancelled, completed, or no
  longer applies
* deterministic aging after the fact is no longer useful

Nothing may disappear merely because today's writer did not mention it.

The parent action is a signed `Hide` link bound to the family and stable row
id. It changes that exact ledger row under the same interprocess lock as the
writer. Later model ops cannot undo it. The signed Undo link restores only a
row the parent dismissed, never a row settled by source evidence.

## Calendar facts

A trusted kid related calendar invitation or alert in the inbox is a direct
fact source. Current deterministic parsing preserves its stated title, date,
time, location, recurrence, and cancellation state. It may blank an unproved
child name and may not select a different child.

Published school calendar facts enter through the same source interface. Two
sources with different scopes both survive. For example, school closed for a
week and childcare open for part of that week are two facts, not a conflict to
collapse.

## Rendering and conservation

The current one brain chronological renderer is the presentation layer. It
receives ledger rows and does not run relevance, size, duplicate, child, or
label policy.

Every build creates a manifest:

* due ledger row ids
* rendered row ids
* missing ids
* repeated ids

The build is valid only when every due id rendered exactly once. A failed
manifest creates no sendable snapshot. An empty letter is valid only when the
source read completed and the snapshot carries explicit proven empty copy.
This avoids the blank letter and `NEVER_CLAIM_DAY_CLEAR` collision.

`See email` remains on every mail sourced row. Calendar and published source
links use their own visible source label when available. A published calendar
row never gets a Gmail subject-search link and is never labeled `See email`.

## Build early and send exact bytes

The writer and renderer run inside the existing advance build window, hours
before the family's scheduled slot. The completed subject, HTML, text, source
cursor, ledger version, and conservation manifest are stored together.
The ledger day comes from that upcoming slot in the family's timezone, not the
server's UTC date or the early build date. Relative labels such as Today and
Tomorrow therefore describe the day the parent receives the letter.

Parent Hide and Undo history is not evidence ingestion history. It cannot move
the source cursor forward or shrink a recovery fetch after an outage.

The scheduled send path has one job: release that immutable snapshot. It does
not call the writer, checker, or renderer. There is no approval step, waiting
room, or human hold. An emergency discard is a recovery control, not part of
normal delivery. The legacy admin list shows automatic snapshot metadata so an
operator can identify and discard the right build, but it never exposes the
snapshot body to the legacy view or edit tools. An authenticated discard may
supersede one as an emergency kill switch before the timed releaser claims it.

Snapshot release is an atomic database claim, not a read followed by a send.
Only one worker may move a snapshot from held to releasing. Each recipient has
a durable delivery record and a stable provider idempotency key. The primary
household address is always included and attempted first. If it succeeds while a secondary address
fails, the snapshot becomes `released_partial`; later passes retry only the
missing address and never resend the primary. Delivery history is written once
after primary delivery using an atomic hold-to-history link, so a crash between
the history insert and local progress update cannot count one letter twice. A
bounded retry budget ends in an alerted terminal state. A provider call whose
outcome cannot be proved is marked uncertain and is never retried blindly.

A stale release claim is recoverable only after forty minutes, which is beyond
the measured twenty-four-minute send tail. Partial claims recover back to the
partial lifecycle, not to the original held state. Discard may win only while
the snapshot is still held. These rules prevent double delivery, false
release, and a discard that claims to stop bytes already being sent.

Automatic snapshots have a six-hour maximum delivery lag. Bad or stale timing
metadata expires with a founder alert instead of sending an old letter. Admin
and signed safety-release routes cannot release an automatic snapshot before
its scheduled slot.

At the scheduled slot, an already recorded delivery is a duplicate skip. A
missing required snapshot is a fail-closed send failure and a founder alert,
never permission to rebuild or send fresh bytes.

The current advance build implementation remains the delivery wrapper during
the founder rollout. This work fixes its established cohort bug so an early
cohort build cannot send immediately instead of parking for its scheduled
slot.

## Rollout boundary

`LETTER_LEDGER_LIVE_ENABLED` is default off and founder only. It also requires
`ONESHOT_ONE_BRAIN_TWO_LAYER`, because the ledger may seed only from the one
editorial brain. The admin flag registry exposes that prerequisite. An
environment account list can narrow the built in founder scope and can never
widen it.

The legacy first-letter flag and the live-ledger flag own separate candidate
sets. A live flag cannot dispatch a legacy first-letter family, and a legacy
flag cannot activate the ledger. Candidate selection, eligibility, and sender
parking must agree before any build runs early.

Founder rollout is limited to accounts with one scheduled Digest slot. The
current snapshot key is one per family and day, so comma-separated multi-slot
accounts remain on the existing path until snapshot identity is explicitly
per slot. Silently pretending the current schema supports multiple slots would
make one build suppress or replace another.

Flag off is the current path. Flag on for the founder changes both the content
source and the timing contract:

* the letter comes from the fact ledger
* the build must be an advance build
* the finished bytes must be parked successfully
* the scheduled job must never reconstruct the letter

No production flag changes happen in this PR. First proof is private founder
shadow output, followed by an exact stored bytes versus delivered HTML check.
No customer behavior is called changed until the deployed commit, live flags,
job logs, and delivered HTML prove it.

## Failure directions

* Unproved op: keep the old row.
* Ambiguous duplicate: keep both rows.
* Unproved child: blank the child.
* Unreadable source: keep prior rows and report the source failure.
* Conservation mismatch: do not create a sendable snapshot.
* Snapshot missing at send time: do not silently rewrite the letter.
* Concurrent releasers: one atomic claimant sends; every other worker exits.
* Partial provider failure: persist each recipient's result and retry only the
  missing addresses with their existing idempotency keys.
* Unknown provider result: mark that recipient uncertain and alert; never
  blindly resend it.
* Stale automatic snapshot: expire and alert instead of sending it late.
* Parent dismissal: settle only that stable row id; later inference cannot
  restore it.
* Parent action during a build: durably queue it, apply it on the next locked
  build, and acknowledge it only after the ledger state is saved.
* Multiple daily slots: remain on the existing path until snapshots are keyed
  per slot.
* Flag off: run the existing path unchanged.

## Non goals

* No change to PR 227 or its measurement policy.
* No merge, close, replacement, or fleet rollout of PR 251. This founder-only
  architecture reuses the advance wrapper already on current main; the open
  fleet-wide timing proposal remains a separate decision.
* No replacement of PR 277 source discovery. Its connected-calendar and web
  collection work can feed this architecture's fact-admission seam later.
* No merge, deployment, restart, environment change, or customer send.
* No human review queue.
* No new family assignment model or validator.

## Acceptance proof

The implementation is ready for a draft PR when tests prove:

1. Flag off never imports or calls the live ledger path.
2. The first build seeds once and later builds use ops, not full rewrites.
3. A quiet day carries every row word for word.
4. Calendar alerts and published school dates survive into the due set.
5. Roundup email cannot create or change a row.
6. A validator may blank but never choose a child.
7. The chronological renderer emits every due ledger id exactly once.
8. An empty proven letter renders visible copy even with
   `NEVER_CLAIM_DAY_CLEAR` on.
9. An established advance build parks instead of sending early.
10. The scheduled path sends stored bytes and never calls the writer.
11. The live flag cannot dispatch a legacy first-letter or cohort account.
12. The one-brain flag is a required and visible prerequisite.
13. A signed parent dismissal removes one stable row and can be undone.
14. Published source links never masquerade as email links.
15. The ledger day matches the upcoming local send slot across UTC midnight.
16. A repeated calendar reminder keeps one stable identity and stays hidden
    after a parent dismissal.
17. Same-title events on different dates cannot cancel or overwrite each
    other without explicit source identity.
18. Release uses an atomic claim and a stable provider idempotency key, with
    safe recovery after partial failure or a stale claim.
19. A missing scheduled snapshot fails closed and alerts, while an already
    released snapshot is a duplicate skip.
20. Multi-slot accounts remain outside this rollout.
21. Parent actions do not advance the source cursor.
22. Automatic snapshot metadata is listed for emergency discard while its
    subject and body remain unavailable to legacy review and edit routes.
23. A primary success plus secondary failure never resends the primary and
    writes delivery history only once.
24. A stale or malformed automatic snapshot expires and cannot be manually
    released early.
25. A parent action that collides with a build survives in a durable queue and
    is applied after the next successful state save.
26. An unreadable roundup detector fails the live build closed instead of
    admitting machine-generated summary mail.
27. Every published school row preserves its direct source URL.
28. A trusted kid calendar notice survives even when a mailbox-summary
    classifier would exclude generated mail.
29. The primary household address cannot be omitted by a stale recipient
    snapshot, and crash retries cannot create a second history row.
30. The ordinary flag-off 2.0 path repeats its duplicate-send check immediately
    before provider delivery, so overlapping writers cannot both mail.
31. A malformed, structurally garbled, or token-truncated ops response fails
    the advance build without saving ledger state or consuming unread source
    mail.
32. Failure to inspect advance jobs cannot abort an ordinary flag-off scheduled
    send, while the live advance path still fails closed on the same uncertainty.
33. If a process dies after the primary recipient succeeds, stale-claim recovery
    reads durable recipient outcomes, preserves partial release, and retries only
    the unsent co-recipient.
34. A trusted kid calendar notice whose detailed parser crashes survives as a
    conservative undated row carrying only source-stated facts, including a
    cancellation marker when present.
35. A stale initial claim with only a co-recipient delivered recovers to held,
    retries only the primary, skips the successful co-recipient, and writes
    history once the primary succeeds.
36. The calendar title fallback runs only after a parser exception. A deliberate
    empty result remains unread and cannot be minted into a row by a second
    admission branch.

## Final review adjudication

Valid review findings changed architectural boundaries rather than adding
content-specific cleanup rules. The implementation now has durable
per-recipient delivery state, bounded stale-snapshot behavior, strict source
admission, direct published-source provenance, collision-safe parent actions,
transactional delivery history, and proof that a discarded advance snapshot
is replaced on the same scheduler tick.

Three proposed failures were rejected after tracing the actual path and adding
proof where useful:

* The one-brain renderer returns before legacy trim, folding, stale, and
  duplicate cleanup code, so those components cannot delete ledger rows.
* A flag-off advance build failing closed is the intended early-send safety
  boundary; it preserves normal scheduled sends and prevents an advance job
  from mailing immediately.
* Discard already triggers replacement through the freeze candidate loop. A
  test now proves that the same tick creates and dispatches the replacement.

The legacy safety-gate collision was valid and is fixed. Automatic snapshots
bypass that human-review lifecycle, cannot be auto-released by it, and remain
timed transport records only.

Fable's exact-head release review found four additional valid boundary holes.
They are fixed at the shared contracts: the ordinary path regained its final
duplicate check; malformed or truncated ops cannot spend the evidence cursor;
flag-off sends tolerate an unavailable advance-job lookup; and stale release
recovery derives its lifecycle from durable per-recipient delivery state. The
review's broader claim that an unparseable calendar time disappears was not
correct: ordinary unparseable time text already becomes an undated row. A real
neighboring failure did exist when the detailed parser raised, so the source
admission seam now preserves a conservative undated row rather than retrying
until the mailbox lookback expires. These changes add no content-specific rule,
second reader, deletion authority, or human hold.

Fable's second exact-head review found two additional contract gaps and two
missing mirrors. The production configuration kept the legacy freeze switch on,
so an ordinary scheduled job still queried its job row merely to prove it was
ordinary. Dispatchers now carry their known trigger into the pipeline; scheduled
and recovery jobs do not make that optional read, while a known advance build
still fails closed if it cannot park. A valid JSON envelope containing only
garbled operation members could also consume new evidence. The live coordinator
now rejects every structurally invalid member before applying any operation or
saving state. The reverse partial-delivery crash is pinned end to end, and the
calendar fallback is both directly pinned and limited to parser exceptions.
None of these changes adds interpretation, deletion, or send-time rebuilding.
