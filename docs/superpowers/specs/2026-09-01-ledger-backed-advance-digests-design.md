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
date, corroborate, or remove a row.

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
child name.

## Identity and deletion

Each fact receives a stable row id once. Ops address that id. Similar titles
are never enough to merge rows. If two rows might be duplicates, both remain
visible and the run records the uncertainty. A visible duplicate is safer than
a silently deleted health form, school date, or appointment.

Rows are removed only by:

* explicit parent action
* a cited primary source that says the fact was cancelled, completed, or no
  longer applies
* deterministic aging after the fact is no longer useful

Nothing may disappear merely because today's writer did not mention it.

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
links use their own visible source label when available.

## Build early and send exact bytes

The writer and renderer run inside the existing advance build window, hours
before the family's scheduled slot. The completed subject, HTML, text, source
cursor, ledger version, and conservation manifest are stored together.

The scheduled send path has one job: release that immutable snapshot. It does
not call the writer, checker, or renderer. There is no approval step, waiting
room, or human hold. An emergency discard is a recovery control, not part of
normal delivery.

The current advance build implementation remains the delivery wrapper during
the founder rollout. This work fixes its established cohort bug so an early
cohort build cannot send immediately instead of parking for its scheduled
slot.

## Rollout boundary

`LETTER_LEDGER_LIVE_ENABLED` is default off and founder only. An environment
account list can narrow the built in founder scope and can never widen it.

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
* Flag off: run the existing path unchanged.

## Non goals

* No change to PR 227 or its measurement policy.
* No merge, deployment, restart, environment change, or customer send.
* No duplicate implementation of PR 277 source discovery.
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

