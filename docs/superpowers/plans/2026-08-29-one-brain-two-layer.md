# One Brain, Two Layers Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make the Digest 2.0 writer the sole editorial authority and render its complete output as Must know plus Worth knowing behind a default-off founder-only flag.

**Architecture:** Add a narrow feature boundary shared by writer, deterministic validation, and renderer. Preserve the current path byte-for-byte with the flag off. With the flag on, keep all writer-approved rows, apply only provable corrections, and use a pure two-section renderer that does not semantically reinterpret or trim content.

**Tech Stack:** Python, pytest, existing Digest 2.0 writer and HTML renderer, GitHub Actions.

---

### Task 1: Establish the flag and editorial-layer contract

**Files:**
* Create: `tests/test_one_brain_two_layer.py`
* Modify: `oneshot_digest.py`
* Modify: `web_server.py`
* Modify: `CLAUDE.md`

1. Write failing tests proving the flag is off for ordinary users, available only to the founder allowlist, and the old prompt is unchanged when off.
2. Write failing tests proving the new prompt covers all kid-information categories and requires `must_know` or `worth_knowing` for every row.
3. Run the focused tests and confirm failures are caused by the missing feature.
4. Add the smallest flag helper, registry entry, and time-limited flag documentation.
5. Add the conditional prompt schema and instructions.
6. Run focused tests to green.

### Task 2: Normalize without making editorial decisions

**Files:**
* Modify: `tests/test_one_brain_two_layer.py`
* Modify: `oneshot_digest.py`

1. Write failing tests proving writer layers survive normalization, invalid layers default to `worth_knowing`, and unsupported child names become unknown instead of another roster child.
2. Run the tests and confirm the expected failures.
3. Add one-brain normalization that preserves the layer and validates child names by exact roster evidence only.
4. Run the focused tests to green.

### Task 3: Remove acting post-writer interpretation

**Files:**
* Modify: `tests/test_one_brain_two_layer.py`
* Modify: `oneshot_digest.py`

1. Write failing integration tests with rows that legacy semantic checks would hide, relabel, cap, or re-inject.
2. Prove the tests fail on the existing mutation pipeline.
3. Route flag-on output through a deterministic-only finalizer: exact duplicate collapse, unsupported child removal, weekday/date correction, published school-calendar facts, and metadata attachment only.
4. Skip acting model checker/editor calls, recovery passes, semantic hides, caps, fuzzy folds, saved-row copyback, child-attribution reassignment, and post-render policy in this mode.
5. Persist affordance IDs without allowing store dedup or write failures to remove rows, while honoring a parent's own Done or Dismiss tap only on an exact stored-row match.
6. Keep cross-day continuity inside the writer by feeding it open to-dos and future stored kid facts, never by post-writer re-injection.
7. Bind Done, Hide, and calendar controls only when the returned store row exactly matches the writer row.
8. Keep the documented first-letter school retry, but merge its writer output through the exact-only one-brain finalizer.
9. Run focused and nearby Digest 2.0 tests to green.

### Task 4: Render exactly two complete layers

**Files:**
* Modify: `tests/test_one_brain_two_layer.py`
* Modify: `digest_sender.py`

1. Write failing renderer tests proving each unique writer row appears once under its selected heading and no row is rerouted by legacy buckets.
2. Write a failing 59-row test proving all titles remain and generated HTML is below the Gmail clipping threshold.
3. Implement a two-section render path using the existing row renderer and tracking manifest, with full Must know rows and dense Worth knowing rows.
4. Bypass learned hides, semantic sanity filters, legacy bucketing, reinjection, leftover fit, and 30-row whale cutting in this mode.
5. Run renderer and sender tests to green.

### Task 5: Prove flag-off parity and send-path safety

**Files:**
* Modify: `tests/test_one_brain_two_layer.py`
* Modify existing tests only when an existing contract needs a focused regression fixture.

1. Capture representative flag-off prompt, normalized payload, and HTML output and compare them with the unflagged path.
2. Verify deterministic safety checks can report findings but can never hold a one-brain letter, independent of the founder exemption.
3. Run all Digest 2.0, sender, flag-registry, and honesty tests.
4. Run the full test suite.

### Task 6: Review and handoff

**Files:**
* Modify: Cursor Tasks and Roadmap in Notion
* Do not modify: Production Log until merge and deployment evidence exist

1. Review the complete diff against the design and PR #227's unchanged state.
2. Prove strict-shadow policy-gate runs stay on the existing comparison renderer even when the founder's customer-architecture flag is enabled.
3. Commit, push, and open a draft PR with code-versus-production evidence clearly separated.
4. Update Cursor Tasks with the PR and test evidence. Move Roadmap to testing. Leave Production Log unchanged and record why.
5. Ask Claude Fable to review the exact base and head commits against this design.
6. Address all critical and important findings, rerun verification, push, and request re-review.
7. Report the draft PR number. Do not merge or deploy.
