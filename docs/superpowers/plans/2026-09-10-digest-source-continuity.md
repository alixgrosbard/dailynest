# Digest source continuity implementation plan

> **For agentic workers:** Use superpowers:subagent-driven-development. Implementers write focused tests; parent independently reviews code and runs verification before publication.

**Goal:** Preserve the original email for every email-derived Digest item and make stored repairs work when an item-bound link is opened.

**Architecture:** Keep the existing single editorial writer. Carry server-owned source references through that writer, normalization, chunk union, persistence and rendering. Resolve signed item links through the exact owned stored row. Retain forwarded email content because its internal ID is not a Gmail message ID. Native-email retention is a separate default-OFF capture feature pending explicit privacy and release approval; it saves encrypted intake snapshots only for actual saved items, keyed to the state owner, source mailbox and Gmail message ID.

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
- [x] Run focused integrated tests; compare any full-suite failures to the unchanged baseline. Execute PostgreSQL migrations in a test database before claiming PG coverage. Verified for the frozen tree against abd010ef; integration of newer main and review of the resulting tree remain release work.
- [ ] Update PR and existing Notion card/source page with exact evidence and remaining limits, keeping production log unchanged before merge.
- [ ] Present concrete release approval only when ready. After authorized deploy, verify deployment safety, intended production SHA, actual flags and authenticated source viewing. Delivered HTML remains unmeasured unless actually retrieved.

## Task 6: Keep selected native originals available after mailbox loss

**Owner/files:** durable_controls owns native_sources.py, database.py/database_pg.py/dual_write.py, migration 0048, web_server.py viewer, privacy wording and storage/viewer tests. source_links owns trusted intake snapshots and selected-item capture in oneshot_digest.py. This work has begun; it is not live.

**Interface:** db.save_native_source(owner, source_id, mailbox, subject, sender, body, raw_html='', truncated=False) requires an existing exact source-backed event/action. db.get_native_source(owner, source_id, mailbox) rechecks active accounts, current household authorization and exact saved-item source identity. First intake snapshot is immutable. Capture uses NATIVE_SOURCE_RETENTION_ENABLED, default OFF; reads may serve already-retained copies after authorization.

- [x] Inspect privacy and retention contracts. The existing policy promised no stored email bodies, so prepare accurate disclosure in the same change and keep native capture disabled pending approval.
- [x] Implement encrypted item-backed storage, exact mailbox isolation, fresh authorization on each read and owner/mailbox account-deletion cleanup. Do not archive the whole inbox or manufacture source text from generated items.
- [x] Prefer current Gmail content; use only the verified saved snapshot on deletion/disconnection. Label saved/truncated copies and disclose that original attachment files are not retained. Escape text and sandbox HTML.
- [x] Test source-ID collisions across mailboxes, membership changes, ciphertext transplant, account deletion, default-OFF capture, actual encryption, viewer fallback and current-Gmail preference on SQLite and PostgreSQL.
- [x] Wire snapshots from before writer truncation through validated source references. After successful persistence, verify the stored owner/mailbox/source triple before archiving. Enabled capture failures must block send rather than silently promise an original that was not saved. Parent reviewed the implementation and independently exercised integrated source/archive tests.
- [x] Verify a fresh PostgreSQL upgrade from the initial schema through 0048 and rerun integrated source-retention checks after intake wiring lands. The fresh migration passed; the combined household, May1, storage, viewer, forwarded-source and schema suite passed 168 tests with actual SQLite and PostgreSQL. Main persistence regression suites passed 45 tests separately.
- [ ] Obtain explicit approval of the saved-copy disclosure and retention activation before changing the live capture flag. This is separate from merging the code. Do not claim native permanence for all users while capture is off.

## Task 7: Preserve the actual mailbox through household intake

**Owner/files:** durable_controls owns main.py household executor/intake transport and the optional live-source-loader seam inside the existing one-shot claim/gather branch; source_links owns source binding and private snapshot transport. The parent reviews integration independently.

- [x] Stamp each scanned message with its actual member mailbox before household deduplication or extraction; never stamp a merged partner message as the primary's inbox. Mailbox-local ID collisions remain distinct, including identical shortened bodies with different original content.
- [x] Carry the selected source's mailbox through parser/persistence and through the live one-shot household path, including failed-extraction behavior. Legacy unknown ownership remains unknown until proven. Parent independently reviewed the source, viewer, archive and mailbox integration.
- [x] Exercise primary and partner original viewing, missing/revoked mailbox credentials, and current membership changes without falling back to another inbox.

The live household and new-user dual-trial paths now supply a mailbox-aware loader inside the existing May1 gather branch, so a short current window cannot falsely complete a first deep scan. Live failures release the claim for retry; trial gathers never spend it. With capture enabled, an ambiguous mailbox or an old legacy survivor with no verified mailbox fails closed; this change does not invent ownership for historical rows.

## Final frozen-tree evidence before the next main integration

The full suite completed with 17 failures, 17,737 passes, 624 skips, 58 expected failures and 10 unexpected passes in 663.94 seconds. The parent compared the exact failure IDs against unchanged abd010ef: all 17 were identical baseline failures, with none added by this tree. The parent also independently passed 157 integrated source, archive, household and viewer tests with actual SQLite and PostgreSQL on the fresh 0048 schema. Confidence is high in these recorded results. Suites overlap and are not additive; the full suite is not green.

All current-source, signed-viewer, encrypted-original and mailbox implementation tasks above are implemented and parent-reviewed. The latest Claude review of the older f66a0ebb tree has been reviewed, but the new tree still needs external review. Main has since advanced to a commit beginning 8fcea; its integration and renewed verification are pending after the current commit. These results do not cover that future combined tree.

Historical repairs are separate from the code release. The additional batch of 126 source-only repairs committed successfully, and independent read-only verification after the separate homepage deployment confirmed all corrected sources and every non-source field unchanged at 11:05:55pm ET on September 10. Including the three earlier repairs, this effort has repaired 129 source links. A total of 273 candidate items have now received full evidence review; two more PDF-supported repairs are approved but not executed. Fifty originals recovered from partner inboxes remain unproven and require the mailbox schema plus item-specific proof before repair. Confidence is high in these parent-verified counts. Remaining historical work stays unchecked because not all history is fixed.

Code remains frozen for parent review. This task has made no merge to main, deployment, live flag change or customer send. Native retained-original capture remains default OFF, with privacy disclosure and activation awaiting explicit release approval. Release, final-tree review and universal historical verification remain open.

## Earlier integration checkpoint after current-main merge

The local combined SQLite/PostgreSQL database suites passed 1,145 checks with nine failures; all nine IDs and errors reproduced on unchanged current main abd010ef. Schema migration 0047 now executes its frozen SQL file using the repository convention: all five schema-drift checks pass, and the SQL-file schema matched the prior inline migration in a fresh PostgreSQL upgrade. These verified local results do not imply a live deployment or a green full suite.

## Parent verification checkpoint (September 10, 2026, 9:55 p.m. ET)

- New source registry, signed item links, forwarded retention and controls were independently reviewed and exercised together. Integrated source/control suites passed; the expanded first-letter run retained the unchanged wall-clock baseline failure.
- Actual PostgreSQL upgrade through migration 0047 and new source-storage behavior passed. Nine existing database failures reproduced independently on the unchanged e088 baseline.
- Current main advanced to abd010efba4f1ab52fbe8151d80e35bba60430c7. Import verified exact Git objects and complete ancestry; integration and renewed validation remain before release readiness.
- Historical inventory includes all active linked and missing-source rows. Full original MIME review is complete for the previously flagged groups; missing-source candidate recovery remains underway. Access failures are diagnosed separately from wrong links. All customer evidence remains private outside Git.
- No merge to main, deployment, live flag changes or customer sends occurred.

## Classroom-opening integration checkpoint (September 11, 2026)

Integrated main d357b2d78ca385c362fb405a72568963d3da77e0 without committing. Its classroom-opening migration 0047 and SQL remain unchanged. The unpublished source migrations now follow it in order: 0048 submitted originals and mailbox columns, 0049 native originals, and 0050 durable control identity. Earlier migration numbers above describe historical test checkpoints, not the current release chain.

The combined brief preserves exact item source binding and resolves classroom openings from the text actually shown to the writer, including a lean retry. The source, classroom, viewer, control and household suites passed 209 tests with actual SQLite and PostgreSQL. Five schema-drift checks and two cross-feature storage/receipt checks passed separately. Fresh PostgreSQL 0001-to-0050 and existing-main 0047-to-0050 upgrades both passed in isolated local databases. These are local integration results, not a deployment or a green full-suite claim.
