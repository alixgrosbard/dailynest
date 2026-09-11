# Digest source continuity implementation plan

> **For agentic workers:** Use superpowers:subagent-driven-development. Implementers write focused tests; parent independently reviews code and runs verification before publication.

**Goal:** Preserve the original email for every email-derived Digest item and make stored repairs work when an item-bound link is opened.

**Architecture:** Keep the existing single editorial writer. Carry server-owned source references through that writer, normalization, chunk union, persistence and rendering. Resolve signed item links through the exact owned stored row. Retain forwarded email content because its internal ID is not a Gmail message ID.

**Tech Stack:** Python, Flask, SQLite, existing PostgreSQL migration mirror, Gmail API, existing encryption utilities.

**Spec:** User request in PR #372: every item has + Calendar, See email, Hide; Did it appears only in To do. Fix future and historical email links for all users, including missing source IDs. Text is an explicit non-email exception.

## Global constraints

- No second editorial writer, semantic post-filter, hidden-row queue or customer-specific rescue logic.
- Source references come from fetched inputs and exact stored rows, never untrusted model Gmail IDs.
- Attachments, ICS and linked content retain their parent email source.
- Forwarded email remains email evidence; SMS and actual calendar/manual origins are explicit.
- Heuristic audit flags and subject matches are candidate discovery, never repair authority.
- Production data edits require reviewed original evidence, exact ownership and row compare-and-swap, private before records, quiet-window checks and independent readback.
- No customer sends, merge, deploy or live flag changes in implementation work. Release approval follows concrete review and verification.

## Task 1: Preserve current email provenance

**Owner/files:** source_links; oneshot_digest.py, oneshot_source_binding.py, focused source binding tests.

**Interface:** build_registry(emails, household_scope) holds opaque refs and server-owned root message/account/channel. validate_row_binding(raw_row, registry, kind) produces trusted binding only from known source-local evidence. stamp_validated_binding(normalized_row, binding) copies trusted source aliases. Internal API refinements must be communicated before cross-file integration.

- [x] Add failing tests for two identical subjects, short paraphrased titles, attachment/ICS/linked-page roots, foreign refs, chunk-local numbering, MEMORY item IDs, and missing citations.
- [x] Include extracted source parts in fetched email inputs. Render source-scoped decisions and exact evidence in the existing writer prompt under the existing controls switch.
- [x] Validate and stamp before union; preserve the chosen binding through persistence. MEMORY resolves exact stored item identity. No reconstruction from final wording for bound rows.
- [x] Permit one correction retry in the same writer path. An invalid email citation after retry fails the job without persisting an uncited row or sending a misleading link.
- [x] Verify focused tests and disabled-switch compatibility; parent reviews the diff and independently runs source/persistence regressions.

## Task 2: Make links follow exact stored items

**Owner/files:** digest_controls; digest_sender.py, web_server.py, signing/resolution helper if needed, endpoint/render tests.

**Interface:** signed item source URL binds user, kind, durable item ID and original source. Resolver uses exact owned stored row and current source; original binding is traceability, not an equality condition that prevents repairs.

- [x] Add failing tests where two rows share X and only one is repaired to Y; verify each new URL follows its own row.
- [x] Add tamper, cross-user, deleted-row, synthetic-origin and durable-control-row tests.
- [x] Route valid signed legacy See email trackers through exact row resolution. Invalid trackers must never mint authenticated source links.
- [x] Keep direct historical /email URLs exact because they contain no item identity. Remove unreliable subject-search and hardcoded first-account shortcuts from exact-source behavior.
- [x] Integrate forwarded source viewer with Task 3 getter, using escaped stored content and exact owner authorization.
- [x] Parent independently verifies endpoint and rendering tests, including control labels and To do-only completion.

## Task 3: Retain forwarded email originals

**Owner/files:** durable_controls; database.py, forward_in.py, submitted_sources.py if useful, matching database migrations, storage/forwarding tests.

**Interface:** db.save_submitted_source(...) retains normalized original content under state-owner/source ID plus submitting account; db.get_submitted_source(user_id, source_id) returns source_kind, subject, sender and body only for that owner. Exact signatures are sent to the route implementer before integration.

- [x] Inspect existing encryption and account-deletion patterns; use the existing key and fail explicitly when source retention cannot succeed.
- [x] Add storage round-trip, cross-user isolation, encrypted-at-rest, user deletion and ingestion-before-item tests.
- [x] Retain the normalized forward before extracted rows can reference it. Do not log message bodies or call Gmail for fwd IDs.
- [x] Add schema initialization and PostgreSQL mirror using the next unused migration number.
- [x] Parent reviews storage, lifecycle and forwarding regressions independently.

## Task 4: Expand and finish historical evidence work

**Owner/files:** parent operations; reviewed private helpers outside git.

- [x] Review read-only all-item inventory helper; require missing IDs and active NULL users, exact same-user evidence isolation and private files.
- [x] Run a new frozen production inventory including linked and unlinked event/action rows and explicit source markers.
- [x] Diagnose unreadable sources by provider/account/error category; inspect full attachment evidence for flagged rows.
- [ ] Recover candidate originals using exact same-user source history and bounded inbox search. Inspect original substance, occurrence and child before accepting a repair.
- [ ] Write hash-bound reviewed dispositions. Apply only exact approved source-field replacements with transaction-wide rollback on conflict/quiet-window closure.
- [ ] Independently read back every changed source and unchanged non-source content; rerun current coverage.
- [ ] Distinguish repaired current rows, repairable historical trackers, and irrecoverable ambiguous direct links. Never report unresolved rows as fixed or clear links based only on a heuristic.

## Task 5: Review and release readiness

- [ ] Review all Claude notes against final implementation and request review on the final PR tree.
- [ ] Run focused integrated tests; compare any full-suite failures to the unchanged baseline. Execute PostgreSQL migrations in a test database before claiming PG coverage.
- [ ] Update PR and existing Notion card/source page with exact evidence and remaining limits, keeping production log unchanged before merge.
- [ ] Present concrete release approval only when ready. After authorized deploy, verify deployment safety, intended production SHA, actual flags and authenticated source viewing. Delivered HTML remains unmeasured unless actually retrieved.

## Parent verification checkpoint (September 10, 2026, 9:55 p.m. ET)

- New source registry, signed item links, forwarded retention and controls were independently reviewed and exercised together. Integrated source/control suites passed; the expanded first-letter run retained the unchanged wall-clock baseline failure.
- Actual PostgreSQL upgrade through migration 0047 and new source-storage behavior passed. Nine existing database failures reproduced independently on the unchanged e088 baseline.
- Current main advanced to abd010efba4f1ab52fbe8151d80e35bba60430c7. Import verified exact Git objects and complete ancestry; integration and renewed validation remain before release readiness.
- Historical inventory includes all active linked and missing-source rows. Full original MIME review is complete for the previously flagged groups; missing-source candidate recovery remains underway. Access failures are diagnosed separately from wrong links. All customer evidence remains private outside Git.
- No merge to main, deployment, live flag changes or customer sends occurred.
