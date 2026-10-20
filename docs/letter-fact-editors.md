# Every place that can change a fact in a one-brain letter

> **Every flag value in this file is the CODE default (what the code does when the variable is unset), not what is live on Render.** Live state is only on `/admin/flags`, which was not read for this map. Do not quote this file as live state.

Step 1 of [Make DailyNest Digests accurate and dependable](https://app.notion.com/p/3fe4f2f99ec581c8a329c143be742faa) (Astra's consolidated plan, Oct 19): *map every place that can change a fact, record the before and after, and identify its current purpose.* This file is the map. `fact_change_ledger.py` is the recorder (see the end of this file). Read beside `docs/letter-accuracy-root-cause.md`, "Where a fact is born and rewritten".

**What counts.** A function is listed when, on the live one-brain path (`oneshot_digest.run_oneshot_digest` through `digest_sender` render and send), it can add a row, drop or hide a row, or change a date, time, place, kid, amount, condition or title. Source-link changes are listed too, because the link field also changes the printed org prefix and the See email button. A function that only reads, logs or scores is not listed.

**What this is not.** It maps code at `5b35146` (main, Oct 19) plus this branch's recorder calls. It does not say what is live. Every gate below is the **code default** when the variable is unset; nobody read `/admin/flags` for this file. It removes and changes no rule. The plan's step 5 says nothing is retired until a replacement passes the original cases and an approved pilot.

**Replacement owners**, from the plan's "Engineering map" table (pinned at `18a252ad`). Short names used below:

| Code | Proposed responsible part |
|---|---|
| **INTAKE** | Source inventory and supported candidate intake |
| **FACT** | A supported fact record and explicit update resolver |
| **MATCH** | Per-family item matching and explicit update reconciliation |
| **STATE** | Lasting item state plus timely reminder selection |
| **MEANING** | Source-backed meaning and relevance selection |
| **RENDER** | One renderer and output consistency check using the accepted records |
| **CONTRACT** | The same evidence and consistency contract for every added item |
| **KEEP** | A protection the plan keeps (account isolation, source-link proof, safety, delivery, size). Not a fact editor to retire. |

A row owned by an "inferred" owner (*italic*) is my reading of which part takes it over; the plan's table names the mechanism groups, not every function.

**Row shape.** An event carries `title`, `date` (`YYYY-MM-DD` or `YYYY-MM-DD HH:MM`), `time` (display text), `end_date`, `end_time`, `location`, `child`, `description`, plus source fields (`gmail_id`, `source_email_id`, `source_subject`, `source_sender`, `source_quote`, `source_mailbox_user_id`). A to-do carries `task`, `deadline`, `child`, `urgency`, `description`, `related_event_title/date`. **There is no amount field and no condition field.** A price or an "only if" lives inside the title or the description text, so any step that rewrites those words can change an amount or a condition. `_state_status` (canceled / active) exists only when the briefing-state pilot is on.

## 1. The writer and what feeds it

| Ledger step | Function | Can change | Gate (code default) | Built for | Owner |
|---|---|---|---|---|---|
| (input) | `_augment_gathered_emails` (link follow), `_writer_source_emails` (drops our own mail and round-ups), `calendar_alert.annotate_emails` via `_stamp_calendar_facts`, `emails[:120]`, `cap_brief_emails`, `plan_writer_chunks` | Not rows. What the writer sees: drops emails, shortens bodies and attachment text, writes calendar facts into bodies | Calendar stamp `CALENDAR_ALERTS_AS_SOURCE` unset = on; chunk/cap no flag | Meg Roth's 17 calls (Sep 2); PR #578/#581 timeouts (Oct 4); kid calendar notices (Sep 2) | INTAKE |
| `writer` | `_brief_daily` / `_brief_gathered`, `build_oneshot_prompt`, one model call per chunk | Every row and every field. Lean retry on timeout re-sends the newest 60 emails cut to 1,200 characters (`ONESHOT_LEAN_FALLBACK` unset = on) | The one-brain path itself: `ONESHOT_ONE_BRAIN_TWO_LAYER`, **off in code**, narrowed by `_ACCOUNTS` (CLAUDE.md says widened to every 2.0 family Sep 3; not verified here) | Aug 29 design; Sep 3 widening | FACT (picks and frames), MEANING |
| `writer` | `_normalize_and_bind_sources` → `expand_source_groups` | Can split one grouped row into several; a second model call corrects bad citations | `DIGEST_CONTROLS_V2` unset = on | Source binding work, Oct | INTAKE / KEEP |
| `writer` | `_union_parsed(..., finalize=True)` | Runs **`finalize_one_brain_letter` inside the writer step** on chunked, May-1, lookback and rescue letters, with no judge. The finalizer then runs again later, so those letters are finalized two or three times | No flag | Chunk union | MATCH |
| `writer` | `validate_parsed_notes / _highlights / _receipts` | Strip `sunday_planning`, `day_highlight`, `already_handled` metadata (not facts) | No flag | Sunday planning (Sep 11), day highlights (Sep 18) | RENDER |
| bypassed | `recover_unfinished_signups`, `recover_rsvp_asks`, `recover_standing_class_events`; `_relabel_unique_grade_child`, `_stamp_implied_action_deadlines`, `_promote_blob_titles` | Would add rows / set kid / set deadline / retitle | **Bypassed on one-brain**: `if not one_brain` in `_brief_daily` and `_brief_chunk`; `_normalize_parsed` returns early for one-brain before them | 1.0 / early 2.0 | n/a |

## 2. Between the writer and the finalizer

In the order `run_oneshot_digest` calls them on the live one-brain branch.

| Ledger step | Function | Can change | Gate (code default) | Built for | Owner |
|---|---|---|---|---|---|
| `school_calendar.published_days` | `recover_published_school_days` → `school_calendar.merge_published_school_days`, `merge_stored_school_days` | **Adds** event rows (title, date, end_date, child, `location` = school name, no email link). Stamps existing rows `_school_calendar` and sets their `source`, `source_subject`, `location`. Can **drop** a saved "briefing copy" of a shared date | `SCHOOL_CALENDAR_SPINE`, `SCHOOL_CALENDAR_FLEET` unset = on; preset merge no flag. Only account-screenshot presets inject here (`_screenshot_preset`) | Emily Arsenault's first letter had almost no school dates (Sep 9); cross-account leak #648 fixed in PR 668 | INTAKE (calendar as a fetched source) |
| `school_start_lookback` | `maybe_school_item_lookback` (fresh writer brief over Sep 1 then May 1 mail, `_merge_school_lookback` re-finalizes) | **Adds** rows; grows the email list | Always on the May-1 first letter; daily needs `ONESHOT_FIRST_LETTER_MAY1` (off in code), the season, a known school, no start row, and a once-per-season claim | First letter May 1 (Aug 24); Meg Roth's hour-long hunt (Sep 1-2) | INTAKE + CONTRACT |
| bypassed | second `recover_published_school_days` after the lookback | | **Bypassed**: `if not one_brain` | | n/a |
| `empty_letter_rescue` | `ensure_one_brain_letter_has_row`: `rescue_empty_letter` (May-1 gather + writer, re-finalizes), `stamp_stored_school_days`, `recover_published_school_days` again, `stored_letter_recovery.review_stored_candidates` (writer re-review of stored rows, up to 64 fetches), `hold_if_still_empty` | **Adds** rows to a zero-row letter; stamps calendar rows; can drop a saved copied-date row; sets `summary`; refuses the send when still empty | No flag | felicia.me3 empty letter (Aug 31); skreismann's blank letter (Sep 3); PR #609 (Oct 5) | INTAKE + CONTRACT; the "never mail a blank letter" hold is KEEP |
| dead code | `fill_empty_letter_from_store` | | **Not called** anywhere outside tests; replaced by `review_stored_candidates`. CLAUDE.md still describes it as live | | n/a |
| `source.attach_from_store` | `attach_source_from_store(require_exact=True)` | Source link fields only (`gmail_id`, `source_email_id`, `source_subject`, `source_sender`, `source_mailbox_user_id`, `_stored_control_*`); can blank them | `SOURCE_LINK_PROOF` unset = on | Lauren's wrong See email links (Aug 31) | KEEP (source-link proof) |
| `source.restored_memory` | `day_highlights.validate_restored_memory_highlights`; `require_restored_memory` → `_ship_without_proven_links` | Pops `day_highlight` on memory rows; the binding failure only logs | `DIGEST_CONTROLS_V2` unset = on | | KEEP |
| `source.attach_from_emails` | `attach_source_from_emails(require_subject_proof=True)` | Source link and sender. **`source_sender` drives the org prefix the renderer puts on the title**, so this indirectly changes the printed title | `SOURCE_LINK_PROOF` unset = on | Lauren (Aug 31); quote arm Sep 1 | KEEP |
| `source.content_gate` | `_gate_source_links` → `source_link_repair.enforce_link_support` | Clears the link and sender when the email lacks the row's words, which also removes the org prefix. Never drops a row | `SOURCE_LINK_PROOF`, `SOURCE_LINK_CONTENT_GATE` unset = on | lcfreeman's party linked to an enrichment newsletter (Sep 1) | KEEP |
| `source.series_metadata` | `validate_source_series_metadata` | Nulls `source_series_key` / `series_key_evidence` unless the key is in the source body. Feeds series controls, not row facts | No flag | Unsure | STATE |
| `amendments` | `reconcile_source_backed_schedule_amendments` | Event `date` and `time` to the amended clock; replaces all source fields; can append to `description`; sets `_state_item_id`; **drops** twins sharing that id; queues `_state_updates` | Only when `briefing_upgrades.changes_enabled_for_user`: `BRIEFING_CHANGES_ENABLED` (**off in code**) and the address in its allowlist | Unsure; tests use a soccer kickoff moved 7pm→5pm | FACT (explicit supersede) |
| `carry_forward` | `carry_forward.carry_forward` (+ `ai_filter` model veto) | **Adds** dated open event rows from the last delivered letter in their stored words (title, date, time, end_date, child, location, description, source). To-dos and undated events are not carried | `CARRY_FORWARD_ENABLED` unset = on for everyone | Memory pivot (Sep 29); to-dos excluded (Oct 1); AI filter after Rachel's replay (Oct 2) | STATE |
| `reminder_memory` | `reminder_memory.apply` | **Adds** a stored to-do; tags `_asked_again`, `_memory_line`, `_looks_done`; reorders To do; with auto-close, **drops** done to-dos. On a live build `settle_shipped` marks to-dos done in the store first | `REMINDER_MEMORY_ENABLED` unset = on, **founder account only** (hardcoded allowlist); `REMINDER_MEMORY_AUTO_CLOSE` off | Founder (Oct 1) | STATE |
| `dates.date_proof` | `_prove_one_brain_dates` → `date_proof.prove_letter_dates` | Event `date`, `end_date`, `end_time`; to-do `deadline`; undating sets `_check_undated` | `LETTER_DATE_PROOF` unset = **shadow** (logs only); `1` acts | Lindsay Britt's Noble Knights' Day, jkorver's form (Sep 30); moved to shadow after ~70 erased dates (Oct 5) | FACT |
| `dates.date_second_read` | `date_second_read.read_letter` | Acting: `fill_date`, `set_end` (`end_date`), `set_time` (`time`, clock on `date`). Watch-only, never applied: `correct_date`, `drop_detail`. Never drops a row | `DATE_SECOND_READ` unset = **act**, live builds only | 11 families with a wrong date on Oct 14 (Oct 15); tightened issue 672 (Oct 18) | FACT |
| `dates.letter_date_repair` | `letter_date_repair.repair_letter_dates` | **Deletes a to-do** whose window has closed; moves a deadline to the cued date; sets `end_date`; edits "through" text and cuts invented day tails in `title` and `description` | **No flag**; runs whenever parent protection is readable, including shadow and preview builds. Not counted by `letter_change_alarm` | Closed raffle turn-in shown as due, issue 655 / PR #661 (Oct 17) | FACT |
| `dates.stated_time` | `stated_time.repair_stated_times` | Event `time` (fills "time to confirm" from a stated clock, re-attaches a dropped zone, converts to the family zone) and the `date` clock, which can cross midnight | **No flag**. Not counted by `letter_change_alarm`. Its skip test uses `_parent_decision_id`, not `parent_fixed_rows` (unsure whether that is the same protection) | Bode's 1:00 PM PST shown as ET, PR #659 (Oct 17) | FACT |

## 3. The finalizer, `finalize_one_brain_letter`

In call order. `refold_letter_rows` (section 4) repeats only `todo_currency`, the label strip, the paraphrase fold and the judge.

| Ledger step | Function | Can change | Gate (code default) | Built for | Owner |
|---|---|---|---|---|---|
| `finalize.todo_currency` | `_apply_todo_currency` → `todo_currency.apply` | **Drops** to-dos a later email closed or that were optional; rewrites `task` (restores "must", a colour word), clears `description`, rewrites a price in the text, sets `optional` | No flag; needs the judge context (emails), so never on a strict shadow | #651 / #660, confirmed asks still printed, stale prices, dropped conditions (Oct 17) | STATE (completion) + FACT (supersede) |
| `finalize.child_normalize_and_weekday_undate` | `_one_brain_strip_internal_title_labels` | `title` / `task` ("Now 30 days out:" removed) | No flag | Nora Murphy (Oct 4) | RENDER |
| same | `_normalize_child_one_brain`, `_editorial_layer` | `child` (Family / both → Family; non-roster → Unknown); layer | No flag | Aug 29 design | MEANING |
| same | `weekday_mismatch_findings` + undate loop | Sets `date` / `deadline` to None when the stated weekday contradicts the day | No flag | 43 rows in one day saying "Tuesday" on a Monday (Aug 21) | FACT |
| `finalize.exact_twin_fold` | exact-twin loop (`_one_brain_provable_twin_identity`, `_one_brain_same_fact_key`, `_one_brain_same_source_group`, `_merge_one_brain_provable_twins`) | **Drops** twins; the survivor fills every empty field from the twin (date, time, place, kid, link) and merges the description | No flag | Two chunks re-emitting remembered rows (Alix, Sep 2); a triple permission slip | MATCH |
| `finalize.game_grouping` | `_one_brain_group_game_occurrences` | **Drops** duty / generic game rows into one anchor; joins their text into the anchor's `description`; can fill time, place, end when every row agrees | No flag | Unsure (tests use invented teams, Oct) | MATCH |
| `finalize.paraphrase_fold` | `_one_brain_fold_paraphrase_twins`: `row_hygiene.drop_canceled_originals`, published-span drop (`school_calendar._published_span_covering_rows`), `carried_rewrite_pairs` → `_merge_carried_rewrite`, calendar-scope grouping, `row_hygiene.fold_duplicates` / `are_duplicates` → `_one_brain_merge_twin`, `fold_events_into_todos` | **Drops** a live event beside its cancellation, a covered span row, a writer rewrite of a carried row (the carried row takes the writer's title), paraphrase twins, an event that is its own to-do. Survivors take empty fields, a wider time range, a named kid over Family, merged detail | No flag (`ROW_HYGIENE_ENABLED` does not gate this path) | 7 of 8 letters said one fact twice (Sep 3); Homecoming canceled beside Homecoming (Sep 26); carried rows beside their rewrite (Oct 4) | MATCH |
| `finalize.same_fact_judge` | `_one_brain_judge_same_fact` → `same_fact_judge.apply` | **Hides** a twin (`duplicate_fold`, stored hidden at persist); survivor takes place, time, dates, link, kid, detail. For an event and its to-do it can instead make the to-do the event's gray prep line (`_judged_prep`) | `SAME_FACT_JUDGE_ENABLED` unset = **every family**; needs the judge context | Becky's two dental rows, PS 267 repeats (Oct 4) | MATCH |
| `finalize.kid_tags` | `_one_brain_audit_kid_pills` → `kid_tag.audit_letter` / `decide` | `child` to blank, Family, or "A,B"; never fills a single name; keeps `_kid_tag_was`. Skips curated rows and parent retags | No flag | Meg Vlasto's "Yom Kippur" pilled Eddie (Sep 21); Homecoming class code (Sep 22) | MEANING |
| `finalize.parent_life_floor` | `_one_brain_apply_parent_life_floor` | **Hides** rows (`parent_life`, stored hidden) | `ONE_BRAIN_PARENT_LIFE_FLOOR` unset = on | Rosenbergs' Paris hotel, three letters (Sep 6); tightened Sep 8, Sep 19 | MEANING |
| `finalize.creator_pitch_floor` | `_one_brain_apply_creator_pitch_floor` | **Hides** rows (`creator_pitch`, stored hidden) | `ONESHOT_CREATOR_PITCH_FLOOR` unset = on | A creator mum's first letter, 16 of 24 to-dos were pitches (Sep 7) | MEANING |
| `finalize.standing_rule_floor` | `_one_brain_apply_standing_rule_floor` | **Hides** undated to-dos (`standing_rule`, stored hidden) | `STANDING_GUIDANCE_FLOOR` unset = on | Ashley Deitch cancelled (Sep 28) | MEANING / STATE |
| (not recorded) | `sunday_planning.finalize_receipts` | Drops older `already_handled` receipts; no event or to-do row | Block gated by `SUNDAY_PLANNING` unset = on | Sunday planning (Sep 11) | RENDER |

## 4. After the finalizer, up to persist

| Ledger step | Function | Can change | Gate (code default) | Built for | Owner |
|---|---|---|---|---|---|
| `first_letter_second_read` | `first_letter_read.second_read` | **Adds** quote-verified rows; appends detail to `description`; **hides** twins (`second_read_twin`, class `duplicate`, **not** stored hidden) | `FIRST_LETTERS_SECOND_READ` unset = on; first `FIRST_LETTERS_DEEP_COUNT` (2) letters of a family, live builds | Emily Arsenault's first letter (Sep 9) | CONTRACT |
| `amendments.reread` | second `reconcile_source_backed_schedule_amendments` | As in section 2 | Same pilot gate plus `persist and first_double_check` | | FACT |
| `late_dates.*` | second `_prove_one_brain_dates` (no fetch; second read only for rows not yet read) | As in section 2 | As in section 2 | Rows added after the finalizer get the same check | FACT |
| `refold.*` | `refold_letter_rows`: todo currency, label strip, paraphrase fold, judge | As in section 3 | As in section 3 | Jen Himmel and Erica Cohn, rows minted after the finalizer shipped beside their twins (Sep 20) | MATCH |
| `kid_tags.late` | `_one_brain_audit_kid_pills` again | As in section 3 | No flag | Covers rows the second read and empty fill added | MEANING |
| `account_boundary` | `_letter_or_account_refusal` → `account_boundary.carry_source_owner`, `refusal_for_foreign_mailbox` | **Drops** a row that claims another account's mailbox, then **refuses the whole letter** (`ACCOUNT_ISOLATION_REFUSAL`) | No flag | Plan rule 4; #648 / PR 668 (Oct 17-19) | KEEP |
| `writer_state_updates` | `apply_writer_state_updates(apply_updates=True)` | Store: applies `_state_updates`. Letter: overwrites event date, time, end, kid from the stored row; rolls a rejected amendment back to the stored title, description, date, time, kid, source, or **drops** it; **drops** to-dos marked done; sets `_state_status` | `BRIEFING_UPGRADES_ENABLED` / `BRIEFING_CHANGES_ENABLED` plus allowlists, **both off in code** (no-op) | Briefing-state pilot; unsure of the incident | STATE |
| `persist` | `persist_one_brain_letter` (incl. `apply_saved_parent_decisions`, `carry_stored_source`, stored-series match) | Letter: a parent's saved correction changes `child` and `date`/`deadline` (clears `time`); source fields from the stored row; `done`/`dismissed_at`; kid from the stored row; stored `end_time`. Never drops on a write failure | Controls via `digest_controls_config.enabled` (on); rest no flag | Parent controls; "a failed write must not remove a row" | STATE |
| `persist` | `_persist_one_brain_hidden`, `_hide_folded_store_twins` | Store only: stores floor and judge hides; stored twin hides only with `FOLD_HIDES_STORED_TWINS` (**off in code**) | | Paris hotel riding Remember (Sep 6); a no-undo stored hide lost an item (Oct 5) | STATE |
| `persist` | `item_identity.after_persist` → `one_id_one_row` | Store: alias → canonical links, alias hidden (`same_item`). Letter: **drops** rows that resolve to one canonical id; the survivor takes the twin's fields | `ITEM_IDENTITY_ENABLED` unset = **founder pilot** | Repeats Oct 6-9 were two stored rows for one item (#632, Oct 10) | MATCH / STATE (another session owns item identity) |
| (store only) | `_store_one_brain_date_corrections`, `_commit_todo_currency` | Store: second-read filled dates; done / rewritten to-dos | As their letter-side steps | | FACT / STATE |
| `writer_state_updates.after` | `apply_writer_state_updates(apply_updates=False)` | Same letter overwrites as above, no new state writes | Off in code | | STATE |

**The pregraded branch** (a new family's already-graded first letter, `parsed=`): `recover_published_school_days` (if the calendar is live), `ensure_one_brain_letter_has_row`, `validate_source_series_metadata`, amendments, `_prove_one_brain_dates(second_read=False)`, `finalize_one_brain_letter`, account refusal, state updates, persist. It **skips** `attach_source_from_store`, `attach_source_from_emails`, the content gate, carry-forward, reminder memory, the school lookback, the opening-letter second read, the late date pass, the refold and the late kid audit. The ledger labels it `pregraded`.

## 5. Render and send (`digest_sender`)

The renderer works on copies and does not write the store, but `absorb_twin`, `drop_calendar_copies` and the undated-closure date fill mutate shared row dicts in memory, so a change can leak between the HTML, the text twin and the subject of the same send.

| Function | Can change what prints | Gate (code default) | Built for | Owner |
|---|---|---|---|---|
| `_one_brain_resolve_undated` → `letter_standard.fold_undated_into_dated`, `fold_undated_closure_into_calendar` | **Drops** an undated event into its dated twin (survivor takes detail, time, place, end, kid); an undated closure **takes `date` / `end_date`** from the stored calendar | `UNDATED_FOLD` unset = on | Alix's EC Halloween Costume Swap (Oct 6) | MATCH / FACT |
| `one_brain_render_projection` | Leaves out hidden, done, dismissed rows and rows past the 30/60/90-day horizon | No flag | Adaptive Coming Up (Aug 16) | RENDER |
| `_one_brain_conform_to_standard` | Leaves out past events, earlier-today events, an evening letter's today rows, a to-do more than 3 days overdue (`row_hygiene.is_stale_todo`) or whose window closed (`letter_date_repair.window_has_closed`) | `LETTER_STANDARD_ENFORCE` unset = on | 29 of 128 evening letters listed that morning's events (Sep 21-27); #661 (Oct 17) | RENDER / STATE |
| `letter_standard.one_fact_one_row`: `drop_canceled_originals`, `drop_calendar_copies` (×2; the email row **takes the calendar row's kid**), `drop_duplicate_calendar_spans`, `drop_days_inside_published_span`, `drop_superseded_times`, `merge_consecutive_closure_days` (copy with new `end_date`), `fold_undated_into_dated`, `fold_same_fact` (survivor takes detail, schedule fields, kid), `collapse_weekly_series` and `fold_same_todo_dates` (copy with "Every Sunday through…" / "Also due…" in `description`) | **Drops** rows; changes kid, end date, description on survivors or copies | `LETTER_STANDARD_ENFORCE`, `WEEKLY_REPEAT_FOLD` unset = on; the rest no flag | Sep 26 Homecoming; Sep 30 repeats replay; Oct 3-4 breaks; Oct 9 weekly repeats; answer key (Oct 2) | MATCH |
| `event_context.build_context_rows` + layout v2 | A prep to-do becomes the gray line under its event and **stops being its own row**; real asks move to To do | `TODO_LAYOUT_V2` unset = on | Ashley Deitch (Sep 28-29); early-prep rule (Oct 6) | RENDER |
| `letter_fit.render_mode` / `plan_deferrals` | Compacts far rows; **leaves out** the farthest obligation-free rows ("N more things further out") | `ONE_BRAIN_FIT_LETTER` unset = on | Meg Vlasto's clipped 107 KB letter (Sep 20) | RENDER (size: KEEP) |
| `todo_cap.most_urgent_v2` | **Leaves out** to-dos past the five most urgent (never one due today, tomorrow, overdue, or from new mail) | `TODO_CAP` unset = on, count 5 | Ashley Deitch's 18 to-dos (Sep 28); Lucie's sign-ups cut (Oct 10-11) | STATE (reminder selection) |
| `schedule_change_lead.pull_to_top` | Reorders only; never drops | `SCHEDULE_CHANGE_FIRST` unset = on | Jen Himmel (Oct 1) | RENDER |
| `_v2_one_brain_row` | Prints `child` as given (Family / Both hidden unless the words say the household); "To do:" prefix; date/time joined as "X to Y"; `description_hygiene.strip_when_echo` drops words that repeat the header date and time; adds "Canceled", "Changed since your edit", the gray context line | `ONE_BRAIN_WHEN_ECHO_STRIP` unset = on | Emily Arsenault (Sep 9) | RENDER |
| `_apply_letter_standard` → `letter_standard.enforce` / `repair` | **After render, in the HTML**: cuts rows breaking a hard rule (past, canceled, repeat, already happened), blanks a kid pill, rewrites the subject and preheader. Kept only if it breaks fewer rules | `LETTER_STANDARD_ENFORCE` unset = on | Letter standard (Sep 27 on) | RENDER |
| `_generate_subject_impl`, opener blocks (day highlights, since yesterday, tomorrow prep, Sunday planning, week view) | Read the projection, not the folded rows, so they can name a row the fold dropped. No fact edits | Various; day highlights and week view off in code | | RENDER |
| `digest_safety_gate.evaluate_and_act` | **Nothing.** Logs findings; the caller ignores its return | | | KEEP |

**Bypassed on one-brain**, with the line that proves it:

| Mechanism | Evidence |
|---|---|
| `_v2_bucket_items` (incl. the `ROW_HYGIENE_ENABLED` pass) and `_v2_apply_evening_letter` | `_generate_html_v2` returns into `_generate_html_v2_one_brain` before the bucket call (`if parsed_data.get('_one_brain_two_layer')`) |
| `todo_hygiene`, `todo_promotion` | After that same early return |
| `_post_render_autofix` → `digest_autofix.apply_autofixes` | Returns the HTML unchanged on one-brain |
| `_post_render_contract_check` (assembly contract) | Returns unchanged on one-brain |
| `run_check` / `apply_check_actions`, `run_pre_send_deep_review`, `school_guard_flags`, `curated_guard_flags`, `apply_unsure_family_blank`, `persist_parsed`, `_apply_oneshot_attribution_fixes`, `conserve_open_items`, `seed_coming_up_from_store` | All after the one-brain `return parsed` in `run_oneshot_digest` |
| `kid_tag.decide` at render via `_v2_resolve_pill` | Called only by the old row renderers (`_v2_render_action_row`, `_v2_render_event_row`); `_v2_one_brain_row` never calls it. **CLAUDE.md says the renderer re-applies the kid rule; on one-brain it does not.** The only kid rule is the finalizer audit, and render-time folds can still change the kid afterwards |

## 6. What this map turned up

1. **The kid rule is not re-applied at render on one-brain** (section 5). Two render steps change `child` after the last audit: `drop_calendar_copies` and `fold_same_fact` / `absorb_twin`.
2. **`letter_date_repair` and `stated_time` have no flag** and are not counted by `letter_change_alarm`, though one deletes to-dos and edits titles and the other moves a clock across midnight. The alarm built after the Sep 30 date damage cannot see them.
3. **The finalizer runs two or three times** on chunked, May-1, lookback and rescue letters (inside `_union_parsed`, without the judge), so its folds act on writer output before carry-forward and the date steps run.
4. **The pregraded first letter skips every source-link proof step and the date second read** (section 4).
5. **Amount and condition have no field.** A price or an "only if" changes whenever a step rewrites `task`, `title` or `description` (`todo_currency`, `letter_date_repair`, the folds' detail merge, `collapse_weekly_series`).
6. `fill_empty_letter_from_store` is dead code that CLAUDE.md still describes as live.
7. Second-read twins are hidden in the letter but not stored hidden (class `duplicate` is not in `_ONE_BRAIN_FLOOR_CLASSES`), so tomorrow's memory can offer them again.

None of these was changed here.

## 7. The fact change ledger

`fact_change_ledger.py`, flag **`FACT_CHANGE_LEDGER`, off by default, read at call time**, registered on `/admin/flags`.

- The build calls `_fact_ledger.observe('<step>', parsed)` after each recorded step above (the "Ledger step" column), including between the finalizer's own sub-steps and inside `_prove_one_brain_dates`. The renderer records one more step, `render.printed`: the rows the last fit pass actually emitted.
- For every row it copies `title`, `task`, `date`, `end_date`, `time`, `end_time`, `deadline`, `location`, `child`, `amount`, `status`, `description`, `layer` and the source fields, and the hidden marker. Values are compared IN FULL; only the shown excerpt is shortened (it starts just before the first character that differs), and each change carries a hash of both full values. It follows a row by the same object, then a stored id, then the same words, then the only reworded row of that kind citing the same email. It writes `added`, `dropped`, `hidden`, `changed` or `replaced` with the field's before and after, per ledger row id (`r1`, `r2`...). **A match on words alone is following, not proof of identity:** the same words from a DIFFERENT email is reported as `replaced` (a new row id that names the one it replaces), never as a change to the old row.
- At the end of the build, and again after render, it saves one page per stage to the shadow folder (`save_shadow_artifact`), readable under `/admin/oneshot-shadows`. Nothing is emailed; no customer table is written.
- `run_oneshot_digest` is the one entry point (shared with source capture, PR 686). Every path through it calls the build (`_run_oneshot_digest_impl`) through `_impl_in_ledger_scope`, which restores whatever ledger was open before, in a `finally`. A build that returns early or raises never leaves its ledger open for the next family's finalize in the same thread.
- Off: `start` returns `None` and every `observe` returns at its first line. On or off, the letter, its rows and its stored records are the same bytes (`tests/test_fact_change_ledger.py`).

**This is a partial record, and it says so** (`complete: false` and a `not_recorded` list in the saved JSON, and a `PARTIAL RECORD` first line wherever it is printed). **What it does not see yet:** the render's internal passes are recorded as one step (`render.printed`), because the renderer works on per-pass copies and re-renders up to eight times; `letter_standard.repair` cuts rows in the final HTML after that point; the writer's own internal changes (source-group expansion, the citation-fixing call, the chunk union's inner finalize) are inside the `writer` step; and a render is matched to its build by the same `parsed` object, so a caller that copies `parsed` before rendering gets no `render.printed` step.

`python scripts/fact_ledger_replay.py` runs it over every case in `tests/fixtures/letter_facts/cases.json` and prints, per case, which step changed which fact.
