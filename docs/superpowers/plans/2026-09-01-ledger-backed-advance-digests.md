# Ledger backed advance Digests implementation plan

> Execute with the test driven development and verification skills. Keep the
> feature default off and founder only. Do not deploy, restart, change an
> environment variable, or send a customer email.

**Goal:** Replace the founder's daily full rewrite with a durable fact list,
render every due fact exactly once in chronological order, and require the
finished bytes to be built and parked hours before the scheduled send.

**Architecture:** Reuse the proven W3 letter ledger state and ops engine as the
content authority. Add a narrow live coordinator that owns atomic state,
source admission, and the due set. The current one brain renderer remains the
presentation layer, with a fail closed conservation contract. The current
advance build and exact snapshot releaser remain the delivery wrapper during
the founder rollout.

**Stack:** Python, pytest, SQLite and Postgres database adapters already in the
repository, existing Digest 2.0 writer and renderer, existing advance build
snapshot releaser.

## Task 1: Correct the hours early cohort contract

**Files:**

* Modify: `tests/test_freeze_cohort.py`
* Modify: `first_letter_freeze.py`

1. Add a failing test proving an established user in
   `FREEZE_COHORT_HOURS` gets `_freeze_park` on a `freeze_build` job.
2. Run only that test and observe the early send bug.
3. Change `maybe_mark_sender` so the same scope predicate used by eligibility
   also controls parking. Preserve the race guard for a user who is no longer
   first letter or cohort eligible.
4. Run freeze cohort and first letter freeze tests.

## Task 2: Make ledger output the complete chronological contract

**Files:**

* Modify: `tests/test_letter_ledger_engine.py`
* Modify: `letter_ledger_engine.py`
* Modify: `tests/test_one_brain_two_layer.py`
* Modify: `digest_sender.py`

1. Add failing tests that `to_parsed` selects the one brain chronological
   renderer, carries the due ledger ids, and preserves `See email` fields.
2. Add a failing renderer test that each ledger id appears once in HTML and in
   the renderer's emitted item list.
3. Stamp `_one_brain_two_layer`, `_letter_ledger_due_ids`, and each row's
   `_ledger_id` in `to_parsed`.
4. Add a non editorial `data-dn-ledger-id` attribute to emitted rows.
5. Run the targeted engine and renderer tests.

## Task 3: Admit direct calendar and published school facts upstream

**Files:**

* Modify: `tests/test_calendar_alert.py`
* Modify: `tests/test_letter_ledger_engine.py`
* Modify: `letter_ledger_engine.py`

1. Add failing end to end tests proving trusted kid calendar invitations,
   updates, recurrence, and cancellation facts enter the ledger once.
2. Add a failing test that calendar alert mail is not also offered to the ops
   writer after deterministic admission.
3. Add a failing test for published school calendar rows entering with source
   provenance and no validator selected child.
4. Add a generic source row admission function. Stable source identity and
   exact date keep repeated source reads idempotent. Ambiguity keeps both rows.
5. Wire existing calendar alert and school calendar sources through that
   function. Do not add PR 277 discovery code.
6. Run calendar, school calendar, and ledger engine tests.

## Task 4: Build the live ledger once, then apply changes

**Files:**

* Create: `letter_ledger_live.py`
* Create: `tests/test_letter_ledger_live.py`
* Modify: `scripts/flag_inventory.py`
* Modify: `CLAUDE.md`

1. Add failing flag tests for default off, built in founder scope, and an
   environment list that may narrow but never widen.
2. Add a failing seed then ops test. The first build may call the existing 2.0
   writer once. A later build must not call it and must preserve quiet rows
   byte for byte.
3. Add a failing source failure test. An unreadable mailbox must not overwrite
   prior state or claim an empty letter.
4. Add a failing empty proof test. A completed source read with zero rows must
   produce visible neutral copy and no blank letter.
5. Implement a separate live state directory under the persistent letter
   ledger disk. Use an interprocess file lock and atomic replace. Never share
   W3 shadow state with the live path.
6. Implement `build_letter` with one full seed once, then one evidence backed
   ops call only when new evidence or a repair exists. Admit direct sources,
   save the new state, and return the chronological parsed shape.
7. Register and document `LETTER_LEDGER_LIVE_ENABLED` and its narrow account
   variable.
8. Run the new live tests and the W3 engine tests.

## Task 5: Enforce conservation on the bytes that can send

**Files:**

* Modify: `tests/test_one_brain_two_layer.py`
* Modify: `digest_sender.py`

1. Add a failing test that a due id missing from the actual emitted rows raises
   before any park or send.
2. Add a failing test that a repeated rendered id also raises.
3. Add a passing test for exact equality and for a proven empty letter.
4. Add a fail closed conservation check immediately after the base render and
   before quiet start, park, review, or email code.
5. Persist the manifest inside the freeze reason metadata for later delivered
   HTML verification.
6. Run renderer and send path tests.

## Task 6: Put the live ledger only on the advance build path

**Files:**

* Modify: `tests/test_oneshot_live.py` or the closest current live path test
* Create or modify: `tests/test_letter_ledger_live.py`
* Modify: `main.py`
* Modify: `digest_sender.py`

1. Add a failing test that flag off calls the existing 2.0 writer unchanged.
2. Add a failing test that a founder `freeze_build` calls the live ledger,
   requires `_freeze_park`, and parks the rendered snapshot.
3. Add a failing test that a scheduled or direct production job cannot invoke
   the ledger writer or reconstruct a letter at send time.
4. Select the live ledger in `_run_oneshot_live_digest` only after its narrow
   flag is true. Require the job to be `freeze_build` and require the sender
   park marker before rendering.
5. On this path, a park failure raises. It must never fall through and send
   hours early. Keep existing flag off failure behavior unchanged.
6. Label this stored row as an automatic advance snapshot. Do not add an
   approval or review dependency.
7. Run live path, freeze, sender, and duplicate send tests.

## Task 7: Prove the architecture and open a draft PR

**Files:**

* Modify: relevant docs only if verification changes the design

1. Run focused tests for the ledger, source admission, one brain renderer,
   advance build, exact snapshot release, and duplicate send protection.
2. Run the repository's required test suite from `CLAUDE.md`.
3. Run `git diff --check`, inspect the complete diff, and verify no secret or
   production configuration was added.
4. Ask Claude Fable to review the exact branch diff against the design and
   product rules. Challenge feedback that proposes a second reader, deletion,
   a human hold, or policy gate work. Fix valid findings with tests first.
5. Push the feature branch and open a draft PR. Do not merge it.
6. Update the existing Cursor Task and Roadmap with the PR and static test
   evidence. Do not write a Production Log shipped entry because nothing was
   merged or deployed.

## Fable review corrections

The implementation must also prove these cross-boundary invariants before the
draft PR is ready:

1. The live flag cannot enroll legacy first-letter or cohort candidates.
2. A parked automatic snapshot suppresses a send-time rebuild even when the
   legacy review flag is off.
3. The live flag requires the one-brain writer flag in code and in the flag
   registry.
4. Every live ledger row has a signed parent `Hide` and Undo action keyed to
   its stable row id.
5. Published source rows show their direct source and no fake Gmail link.
6. Automatic snapshots cannot be viewed or edited as review drafts, but an
   authenticated emergency discard can stop one before release.
7. Ledger cancellation capture cannot alter the legacy 1.0 scanner.
8. The default ledger day is the upcoming send slot's local calendar day.

## Fable release-safety corrections

The second review found boundary failures that must be fixed as architecture,
not as content patches:

1. Eligibility requires the account to be on the actual live Digest 2.0 path,
   and every advance job that cannot arm a snapshot fails closed.
2. Direct calendar facts use stable event identity. A new reminder message
   cannot resurrect a hidden row, and a same-title different-date fact cannot
   retarget a cancellation.
3. Snapshot lifecycle is an atomic claim with durable per-recipient outcomes.
   A primary success plus secondary failure moves to `released_partial`, and
   later passes retry only missing addresses with stable idempotency keys.
   Stale claims recover to the correct lifecycle after forty minutes. Discard
   may claim only `held` rows.
4. The scheduled job checks recorded delivery before reporting a missing
   snapshot. An actual missing snapshot fails closed and alerts the founder.
5. Multi-slot accounts stay outside the live rollout until snapshot keys are
   per slot.
6. Child validation uses the row's stored source evidence as well as its short
   display title.
7. The admin list exposes automatic snapshot identity for emergency discard,
   but legacy review and editing cannot access its bytes.
8. Parent Hide and Undo entries never advance the evidence fetch cursor.
9. Early rendering anchors relative dates to the scheduled delivery day in the
   family's timezone.
10. Every stored snapshot records its evidence cursor, ledger version, and
    conservation manifest so its inputs and output can be audited together.

## Final Fable review work

1. Reject proposed deletion paths only after tracing the exact return path.
   Prove the one-brain renderer exits before legacy trim, fold, stale, and
   duplicate cleanup.
2. Keep flag-off advance-build failure closed. It is a timing safety contract,
   not a customer-path regression.
3. Prove a discarded snapshot is rebuilt and dispatched by the same freeze
   tick.
4. Separate automatic timed snapshots from safety-gate holds so no human hold
   or safety auto-release can enter the path.
5. Persist recipient delivery state, retry only missing secondary recipients,
   write history once after primary delivery, and terminate with an alert after
   the retry budget.
6. Expire malformed or more-than-six-hour-late automatic snapshots. Block
   manual and signed early release of timed snapshots.
7. Fail strict live builds closed when roundup classification or source
   eligibility cannot be read.
8. Preserve direct source URLs on published school rows.
9. Queue signed parent Hide and Undo actions durably when the family writer is
   locked, then acknowledge them only after the next state save.
10. Admit trusted kid calendar notices before mailbox-summary exclusion.
    Roundups still never reach the writer or evidence cursor.
11. Always place the household address first and link each held snapshot to
    one history row in the same database transaction.
12. Keep retryable primary delivery alive even when a secondary address has
    reached a terminal state. Never retry an old unknown provider outcome
    beyond the conservative idempotency safety window.
13. Flush the ledger file before atomic replacement, and preserve click order
    when an Undo follows a Hide queued during a build.

## Exact-head Fable release review

1. Restore the final duplicate-send check immediately before provider delivery
   on the ordinary flag-off 2.0 path. Keep the existing early check as a cheap
   guard, but do not treat it as concurrency protection.
2. Treat a token-truncated response, missing JSON object, or non-list `ops` as a
   failed build. Do not save the ledger or mark source mail read.
3. Fail open only for advance-job lookup failure on an ordinary automatic-off
   send. Live advance and freeze-enabled paths remain fail closed.
4. Recover a stale initial release claim from durable per-recipient state. If
   the primary already succeeded, return to partial release so same-day
   supersession cannot abandon a co-recipient.
5. Challenge the proposed calendar failure with a direct test. Ordinary
   unparseable time text already produces an undated row. Add the missing hard
   parser-exception fallback at the source seam, preserving only the trusted
   title, explicit child, source identity, and cancellation state.
6. Re-run focused and full tests, then ask Fable to review the new exact head.

## Second exact-head Fable review

1. Carry the trigger source already known by scheduled, catch-up, recovery,
   manual, admin, and advance dispatchers into the pipeline. Use a database
   lookup only as compatibility fallback for callers that did not create the
   job in memory.
2. Prove a known ordinary job never reads the optional advance job row even
   when the legacy freeze switch is on. A known advance job retains the
   fail-closed park requirement.
3. Validate the entire ops list before application. Empty is valid; every
   non-empty member must be an object with one supported operation verb.
   Structurally garbled output fails the whole build before state save or
   evidence-cursor movement. Evidence-level refusals remain normal and stale.
4. Pin the reverse release crash: co-recipient sent, primary failed, process
   dies. Recovery returns to held, skips the successful co-recipient, retries
   only the primary, and writes one history row after primary success.
5. Limit the conservative calendar fallback to an actual parser exception.
   Add a direct safe-field test and prove an intentional empty parse result is
   not consumed.
6. Run focused and full tests, then return the exact new head to Fable for the
   final static verdict before private shadow proof.
