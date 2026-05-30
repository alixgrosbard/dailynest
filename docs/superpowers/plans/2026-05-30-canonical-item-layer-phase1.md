# Canonical-Item Layer — Phase 1 (Foundation) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## ✅ Execution status (2026-05-30) — Phase 1 foundation + cheap fixes shipped to `main` (NOT pushed)

Done & engineering-reviewed (suite: **794 passed, 11 xfailed, 19 pre-existing failures**):
- **Foundation** (Tasks 1–7): additive columns, thread_id persistence (incl. newsletter pass +
  `_stamp_source_ids`), all 10 persist call sites threaded, red/xfail harness. 3-lens review: **CLEAN**.
- **Cheap fix S4** (founder-gated): grade-guard on resurfaced Coming Up events. Review: **CLEAN**.
- **Cheap fix S3** (founder-gated): suppress resurfaced dismissed items. Review caught a **BLOCKER**
  (thread-arm silently dropped recurring next-occurrences that share a thread) — **fixed**: now
  matches on `(kid + normalized_title + same DATE)` only, never thread-alone.

### Review findings carried forward (NOT yet actioned)

1. **PRE-EXISTING today-dup bug (separate fix, do NOT bolt onto this batch).** The TODAY SAFETY NET
   (`digest_sender.py` ~4579-4682) re-injects today events by `event_id` only; unlike actions
   (post-net `_v2_dedup_actions` pass at ~4691) events get NO post-net dedup, and `_v2_dedup_events`
   (STEP 2) drops a drifted twin WITHOUT registering it in `_v2_intentionally_dropped_event_ids`, so
   the net resurrects it → today renders A and B. **Affects ALL users; not introduced by S3/S4.**
   Preferred fix = option (a): register STEP 2's dropped event_ids into the intentional-drops set so
   the net won't resurrect them. **Do NOT** add a dedup pass *after* the safety net (option b) — it
   undermines the net's "last word / never drop today" guarantee (the #1-fear section). Deserves its
   own focused, carefully-reviewed change.
2. **#17 re-classified.** The safety net has TWO distinct concerns: (a) the Phase-2 merged-sibling
   re-injection (genuinely needs canonical bundles → Phase 2), AND (b) the pre-existing standalone
   today-event-dup above (does NOT need the matcher). The original "no standalone pre-matcher fix"
   rationale was wrong for (b).
3. **Phase-2 seams (LOW, from foundation review).** thread_id/event_group_id are NOT backfilled on
   the dedup/recovery early-return paths (`add_pending_event`/`add_action_item`); columns are
   tri-valued (`''`/NULL/real). Phase 2 must `(thread_id or '')`-normalize at read time and decide
   whether the dedup early-return should backfill identity onto the matched row.
4. **S4 transparency asymmetry (LOW).** The parse-time guard keeps hidden items in `_hidden_events`
   sidecars so they render in the digest's "we hid…" footer; S4 just drops resurfaced
   grade-mismatches from `coming_up` with no footer entry. Acceptable for the founder-gated cheap fix;
   reconsider if/when promoted past the founder.

**Goal:** Lay all the durable plumbing for the canonical-item layer — additive identity columns, real `thread_id` persistence, and a red/xfail merge-vs-split test harness — without changing one byte of what any customer's digest renders or what the LLM extracts.

**Architecture:** Four additive columns (`thread_id`, `event_group_id`, `canonical_key`, `canonical_id`) on `pending_events` + `action_items` via the existing inline `_init_db()` ALTER idiom. The Gmail `threadId` (already returned by `gmail_client._get_email_details`) is stamped onto each parsed item in `claude_parser.parse_emails` and threaded through every `add_pending_event` / `add_action_item` persist call site as a new `thread_id=` kwarg. `event_group_id` plumbing is laid end-to-end (column + DB param + call-site passthrough) but stays NULL in Phase 1 — the LLM prompt field that fills it is deferred to Phase 2 where the matcher consumes it (see **Scope & deviations**). A new red test file pins the Phase-2 merge-vs-split contract as `@pytest.mark.xfail(strict=True)` against a not-yet-existing `canonical_assembly.group_facets_into_canonical`.

**Tech Stack:** Python 3, Flask, SQLite (file-backed in tests via the `temp_db` fixture), `pytest==8.1.1` (invoke `python3 -m pytest`), Anthropic SDK (mocked in `tests/conftest.py`).

---

## Scope & deviations (read before starting)

This Phase 1 is **strictly additive and ships zero live-behavior change**:

- New columns are NULL on every existing row; nothing reads them.
- `thread_id` persistence only *fills a new column* — no read path, no render path, no extraction-prompt change.
- **Deliberate deviation from the spec's literal Step 1:** the spec bundles the `event_group_id` *LLM prompt field* into Phase 1. We **defer the prompt change to Phase 2.** Reason: adding a field to the extraction JSON template is the one change that touches live extraction for all ~47 paying customers on their next scan (prompt drift risk), and `event_group_id` isn't *consumed* until the Phase 2 matcher — so it should land and be validated *with* that matcher. Phase 1 lays the full plumbing (column + DB params + call-site passthrough, value `None` until Phase 2) so Phase 2 is a clean add. The red harness supplies `event_group_id` by hand to pin the contract.
- **No edits to dedup/recovery branches.** `add_pending_event` (dedup fast-path return @4162, recovery @4209) and `add_action_item` (Stage-1 @4435, Stage-2 @4464) return an existing row's id without an INSERT. We do NOT backfill the new columns there. This is correct: rows written *after* Phase 1 get `thread_id` on their first INSERT, and a later dedup hit returns that same already-populated row. Only rows created *before* Phase 1 keep NULL `thread_id`; those are handled by the Phase 2 off-peak backfill endpoint (spec §5 Step 2), not here.
- **No render changes.** Do not touch `digest_sender.py`, templates, or the dashboard.

All line numbers below were verified against `main` on 2026-05-30. If a line has drifted, re-anchor by the quoted symbol, not the number.

## Engineering-team verification protocol (REQUIRED at every step)

Per standing instruction: **after every task** (and before its commit is treated as final), an engineering-team review runs — it re-reads the diff, runs the applicable tests, and adversarially pokes for unintended consequences. Concretely, during execution, after each task's tests are green:

1. Run the task's own tests **and** the full suite delta (`python3 -m pytest -q` — baseline is **775 passed, 2 xfailed, 19 pre-existing failures** in `test_digest.py`/`test_web.py` that are unrelated render/Flask-fixture failures; your changes must not change that 19, must not reduce the 775, and must add the new greens + xfails).
2. Dispatch a 3-lens adversarial review (a Workflow or 3 parallel review agents): **(a) correctness** — does the diff do exactly what the task says, columns/placeholders/tuple counts aligned? **(b) blast radius** — can this change anything a customer sees or anything the extraction emits? any hot-path/perf/lock risk? **(c) regression** — re-run the full suite, confirm baseline intact, hunt for any test that *should* have caught a break but didn't.
3. Resolve every CRITICAL/HIGH finding before moving on. Log MEDIUM/LOW in the task notes.

Do not advance to the next task with an unresolved CRITICAL/HIGH finding.

## File structure

| File | Create/Modify | Responsibility |
|---|---|---|
| `database.py` | Modify | `_init_db()` adds 4 columns ×2 tables (Task 1); `add_pending_event` + `add_action_item` accept + persist `thread_id`/`event_group_id` (Tasks 2-3). |
| `claude_parser.py` | Modify | `parse_emails` merge loop stamps `item['thread_id']` from the source email (Task 4). |
| `main.py` | Modify | `_stamp_source_ids` mirror stamp (Task 4); every `add_pending_event`/`add_action_item` persist call site passes `thread_id=`/`event_group_id=` (Tasks 5-6). |
| `tests/test_canonical_columns.py` | Create | GREEN: columns exist + `thread_id`/`event_group_id` round-trip on both tables (Tasks 1-3). |
| `tests/test_canonical_thread_stamp.py` | Create | GREEN: parser stamps `thread_id`; action/bring persist helper passes the kwargs (Tasks 4-5). |
| `tests/test_canonical_assembly.py` | Create | RED/xfail: the merge-vs-split contract for Phase 2's `group_facets_into_canonical` (Task 7). |

---

### Task 1: Additive identity columns on `pending_events` + `action_items`

**Files:**
- Modify: `database.py` — insert at the blank line `database.py:1852` (between the `priority` ALTER block ending @1851 and the `# ============ LUP Phase B.0` comment @1853).
- Test: `tests/test_canonical_columns.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_canonical_columns.py`:

```python
"""Phase 1 canonical-item layer: additive identity columns + persistence.

These columns are inert in Phase 1 (nothing reads them); the tests assert the
schema migration ran and the two write helpers persist thread_id/event_group_id.
"""
import uuid


def _columns(temp_db, table):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(f"PRAGMA table_info({table})")
        return {row[1] for row in cur.fetchall()}


_CANON_COLS = {"thread_id", "event_group_id", "canonical_key", "canonical_id"}


def test_canonical_columns_exist_on_pending_events(temp_db):
    assert _CANON_COLS <= _columns(temp_db, "pending_events")


def test_canonical_columns_exist_on_action_items(temp_db):
    assert _CANON_COLS <= _columns(temp_db, "action_items")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /Users/alixanfang/Documents/GitHub/dailynest-main && python3 -m pytest tests/test_canonical_columns.py -v`
Expected: both FAIL (the four columns don't exist yet).

- [ ] **Step 3: Write minimal implementation**

In `database.py`, at the blank line `:1852` (immediately after the `action_items` `priority` ALTER's `except sqlite3.OperationalError: pass` @1850-1851, before the LUP Phase B.0 comment @1853), insert:

```python

            # Canonical-item layer (Phase 1, 2026-05-30) — additive identity
            # columns on pending_events + action_items. thread_id (the Gmail
            # thread) + the parser-emitted event_group_id (Phase 2) seed a
            # durable cross-facet identity; canonical_key + canonical_id are
            # written by a later phase. All NULL on existing rows; nothing
            # reads them yet (ships nothing to render).
            for _canon_table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN thread_id TEXT")
                    print(f"[DB Migration] Added thread_id column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN event_group_id INTEGER")
                    print(f"[DB Migration] Added event_group_id column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN canonical_key TEXT")
                    print(f"[DB Migration] Added canonical_key column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN canonical_id TEXT")
                    print(f"[DB Migration] Added canonical_id column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
```

Notes: `cursor` is in scope throughout `_init_db()`. The table names are hardcoded literals (no injection). This mirrors the looped ALTER idiom already at `database.py:1429` and `:1533`. No `DEFAULT` (NULL on existing rows, matching how `activity_type` was added). No index needed (Phase 2 adds a covering index when it queries by these columns).

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_canonical_columns.py -v`
Expected: both PASS.

- [ ] **Step 5: Engineering-team verification** (see protocol). Run full suite; confirm 775 baseline intact + 2 new greens. Adversarial review of the migration block (idempotency on re-boot, no CREATE-TABLE edit, scope).

- [ ] **Step 6: Commit**

```bash
git add database.py tests/test_canonical_columns.py
git commit -m "canonical Phase 1: additive thread_id/event_group_id/canonical_key/canonical_id columns

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: Persist `thread_id` + `event_group_id` in `add_pending_event`

**Files:**
- Modify: `database.py:3955-3962` (signature), `:4173-4182` (INSERT).
- Test: `tests/test_canonical_columns.py` (extend)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_canonical_columns.py`:

```python
def test_add_pending_event_persists_thread_and_group(temp_db):
    uid = temp_db.create_user("canon-ev@x.com", "g-canon-ev", "CanonEv")
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(
        eid, "Spring Concert Canonical Test", "2026-06-01",
        user_id=uid, child_name="Jack",
        thread_id="thread-xyz", event_group_id=7,
    )
    ev = temp_db.get_pending_event(eid)
    assert ev is not None
    assert ev["thread_id"] == "thread-xyz"
    assert ev["event_group_id"] == 7
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_canonical_columns.py::test_add_pending_event_persists_thread_and_group -v`
Expected: FAIL with `TypeError: add_pending_event() got an unexpected keyword argument 'thread_id'`.

- [ ] **Step 3: Write minimal implementation**

(a) Signature — `database.py:3961-3962`, change:
```python
                          memory_type: str = 'durable',
                          activity_type: str = None,
                          priority: bool = False) -> str:
```
to:
```python
                          memory_type: str = 'durable',
                          activity_type: str = None,
                          priority: bool = False,
                          thread_id: str = '',
                          event_group_id: int = None) -> str:
```

(b) INSERT column list — `database.py:4173-4176`, change:
```python
                """INSERT OR IGNORE INTO pending_events
                   (event_id, user_id, title, description, start_time, end_time,
                    all_day, child_name, source_email_id, source_subject,
                    source_sender, memory_type, activity_type, priority)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
```
to:
```python
                """INSERT OR IGNORE INTO pending_events
                   (event_id, user_id, title, description, start_time, end_time,
                    all_day, child_name, source_email_id, source_subject,
                    source_sender, memory_type, activity_type, priority,
                    thread_id, event_group_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
```

(c) Values tuple — `database.py:4178-4182`, change the closing of the tuple:
```python
                (event_id, user_id, title, description, start_time, end_time,
                 1 if all_day else 0, child_name, source_email_id,
                 source_subject, source_sender,
                 memory_type if memory_type in ('transactional', 'durable', 'milestone', 'schedule_change') else 'durable',
                 activity_type, 1 if priority else 0)
```
to:
```python
                (event_id, user_id, title, description, start_time, end_time,
                 1 if all_day else 0, child_name, source_email_id,
                 source_subject, source_sender,
                 memory_type if memory_type in ('transactional', 'durable', 'milestone', 'schedule_change') else 'durable',
                 activity_type, 1 if priority else 0,
                 thread_id, event_group_id)
```

Counts: 16 columns / 16 `?` / 16 tuple entries. Do NOT touch the dedup fast-path (@4162) or recovery (@4184-4209) — they return an existing id by design.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_canonical_columns.py -v`
Expected: all PASS (the new one + Task 1's two).

- [ ] **Step 5: Engineering-team verification.** Full suite; confirm no `add_pending_event` caller broke (all existing callers omit the new kwargs → defaults apply). Adversarial: placeholder/tuple count alignment; confirm `get_pending_event` returns the new keys without a getter edit.

- [ ] **Step 6: Commit**

```bash
git add database.py tests/test_canonical_columns.py
git commit -m "canonical Phase 1: add_pending_event persists thread_id + event_group_id

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: Persist `thread_id` + `event_group_id` in `add_action_item`

**Files:**
- Modify: `database.py:4375-4380` (signature), `:4468-4477` (INSERT).
- Test: `tests/test_canonical_columns.py` (extend)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_canonical_columns.py`:

```python
def test_add_action_item_persists_thread_and_group(temp_db):
    uid = temp_db.create_user("canon-ai@x.com", "g-canon-ai", "CanonAi")
    iid = str(uuid.uuid4())
    temp_db.add_action_item(
        item_id=iid, task="Submit canonical test form", user_id=uid,
        deadline="2026-06-05", source_email_id="gmail-canon-3",
        thread_id="thread-abc", event_group_id=3,
    )
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT thread_id, event_group_id FROM action_items WHERE item_id = ?",
            (iid,),
        )
        row = cur.fetchone()
    assert row is not None
    assert row[0] == "thread-abc"
    assert row[1] == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_canonical_columns.py::test_add_action_item_persists_thread_and_group -v`
Expected: FAIL with `TypeError: add_action_item() got an unexpected keyword argument 'thread_id'`.

- [ ] **Step 3: Write minimal implementation**

(a) Signature — `database.py:4379-4380`, change:
```python
                        activity_type: str = None,
                        priority: bool = False) -> str:
```
to:
```python
                        activity_type: str = None,
                        priority: bool = False,
                        thread_id: str = '', event_group_id: int = None) -> str:
```

(b) INSERT — `database.py:4468-4476`, change:
```python
            cursor.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, deadline, urgency, child_name,
                    source_email_id, source_subject, item_type, activity_type,
                    priority)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (item_id, user_id, task, deadline, urgency, child_name,
                 source_email_id, source_subject, item_type, activity_type,
                 1 if priority else 0)
            )
```
to:
```python
            cursor.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, deadline, urgency, child_name,
                    source_email_id, source_subject, item_type, activity_type,
                    priority, thread_id, event_group_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (item_id, user_id, task, deadline, urgency, child_name,
                 source_email_id, source_subject, item_type, activity_type,
                 1 if priority else 0, thread_id, event_group_id)
            )
```

Counts: 13 columns / 13 `?` / 13 tuple entries. Do NOT touch Stage-1 (@4435) or Stage-2 (@4464) dedup returns. (Leave the stale docstring @4382 alone — unrelated to this change.)

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_canonical_columns.py -v`
Expected: all PASS.

- [ ] **Step 5: Engineering-team verification.** Full suite. Adversarial: confirm `test_action_item_fuzzy_dedup.py` still green (dedup paths untouched), tuple counts aligned.

- [ ] **Step 6: Commit**

```bash
git add database.py tests/test_canonical_columns.py
git commit -m "canonical Phase 1: add_action_item persists thread_id + event_group_id

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: Stamp `thread_id` onto each parsed item

**Files:**
- Modify: `claude_parser.py:335-342` (the `if source_email:` / `else` block in the `parse_emails` merge loop).
- Modify: `main.py:666-690` (`_stamp_source_ids`, dry-run/QA parity).
- Test: `tests/test_canonical_thread_stamp.py`

The source-email dict carries `'threadId'` (camelCase, from Gmail). We write it onto our item dicts as `'thread_id'` (snake_case) — the same key the persist sites will read. Keep the two casings distinct: camelCase only at the Gmail boundary.

- [ ] **Step 1: Write the failing test**

Create `tests/test_canonical_thread_stamp.py`:

```python
"""Phase 1: parse_emails stamps item['thread_id'] from the source email's
threadId, and the action/bring persist helper threads it into the DB call."""


def test_parse_emails_stamps_thread_id(monkeypatch):
    from claude_parser import ClaudeParser
    parser = ClaudeParser(model="claude-sonnet-4-6")

    def _fake_batch(self, emails):
        return {
            "events": [
                {"title": "Spring Concert", "date": "2026-06-01",
                 "child": "Family", "source_email_num": 1}
            ],
            "action_items": [], "schedule_changes": [], "items_to_bring": [],
        }

    monkeypatch.setattr(ClaudeParser, "_parse_batch", _fake_batch)
    # Neutralize any second model pass that runs inside parse_emails so the
    # test never makes a live call. (No-op if the method isn't invoked.)
    monkeypatch.setattr(
        ClaudeParser, "_extract_newsletter_dates",
        lambda self, *a, **k: [], raising=False,
    )

    emails = [{
        "id": "msg-1", "threadId": "thread-777",
        "subject": "Spring Concert", "sender": "office@school.edu",
        "body": "The spring concert is June 1.",
    }]
    out = parser.parse_emails(emails)
    assert out["events"], "fake event survived parse_emails validators"
    assert out["events"][0]["thread_id"] == "thread-777"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_canonical_thread_stamp.py::test_parse_emails_stamps_thread_id -v`
Expected: FAIL — `KeyError: 'thread_id'` (or the event survives but has no `thread_id`).
If instead the fake event is dropped (`out["events"]` empty), the validators rejected it: adjust the fake event to a clearly-valid future-dated school event, or monkeypatch the offending validator the same way. Do NOT weaken the assertion.

- [ ] **Step 3: Write minimal implementation**

(a) `claude_parser.py:335-342`, change:
```python
                        if source_email:
                            item['gmail_id'] = source_email.get('id', '')
                            item['source_sender'] = source_email.get('sender', '')
                            item['source_subject_full'] = source_email.get('subject', '')
                        else:
                            item['gmail_id'] = ''
                            item['source_sender'] = ''
                            item['source_subject_full'] = ''
```
to:
```python
                        if source_email:
                            item['gmail_id'] = source_email.get('id', '')
                            item['source_sender'] = source_email.get('sender', '')
                            item['source_subject_full'] = source_email.get('subject', '')
                            item['thread_id'] = source_email.get('threadId', '')
                        else:
                            item['gmail_id'] = ''
                            item['source_sender'] = ''
                            item['source_subject_full'] = ''
                            item['thread_id'] = ''
```

(b) `main.py:666-690` — in `_stamp_source_ids`, find the identical `item['gmail_id'] = source_email.get('id', '')` stamping (the dry-run parity path) and add the matching `item['thread_id'] = source_email.get('threadId', '')` (and `= ''` in its else). Read the function first; mirror exactly whatever shape it uses. This path is side-effect-free (QA/dry-run only) but kept in parity so the harness sees the same fields.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_canonical_thread_stamp.py::test_parse_emails_stamps_thread_id -v`
Expected: PASS.

- [ ] **Step 5: Engineering-team verification.** Full suite. Adversarial: confirm adding `item['thread_id']` to item dicts changes nothing downstream (digest_sender reads `threadId` off *email* objects, not items — grep to confirm no consumer keys off a missing `item['thread_id']`). Confirm the dry-run parity edit matches `_stamp_source_ids`' real structure.

- [ ] **Step 6: Commit**

```bash
git add claude_parser.py main.py tests/test_canonical_thread_stamp.py
git commit -m "canonical Phase 1: stamp thread_id onto parsed items (parser + dry-run parity)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 5: Thread `thread_id` + `event_group_id` through `run_digest_for_user` persist sites

**Files:**
- Modify: `main.py` — `_persist_and_filter_action_items` (action @420, bring @453); events @1129; hidden events @1186; hidden actions @1215; hidden brings @1241; schedule_changes @1330.
- Test: `tests/test_canonical_thread_stamp.py` (extend — covers the action/bring helper directly)

At each site, add two kwargs reading the stamped item dict: `thread_id=<var>.get('thread_id') or ''` and `event_group_id=<var>.get('event_group_id')`. `event_group_id` will be `None` in Phase 1 (no LLM field yet) — that's intended; the passthrough is what we're wiring.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_canonical_thread_stamp.py`:

```python
def test_persist_action_items_passes_thread_and_group():
    import main
    captured = []

    class _CaptureDB:
        def add_action_item(self, **kw):
            captured.append(kw)
            return f"id-{kw.get('task') or kw.get('item')}"

        def is_action_done(self, _aid):
            return False

        def is_action_dismissed(self, _aid):
            return False

    parsed = {
        "action_items": [
            {"task": "Submit form", "thread_id": "th-1", "event_group_id": 2}
        ],
        "items_to_bring": [
            {"item": "pajamas", "thread_id": "th-2", "event_group_id": 5}
        ],
    }
    main._persist_and_filter_action_items(
        _CaptureDB(), parsed, "u1", "https://dailynest.io"
    )
    by_task = {c.get("task"): c for c in captured}
    assert by_task["Submit form"]["thread_id"] == "th-1"
    assert by_task["Submit form"]["event_group_id"] == 2
    assert by_task["pajamas"]["thread_id"] == "th-2"
    assert by_task["pajamas"]["event_group_id"] == 5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_canonical_thread_stamp.py::test_persist_action_items_passes_thread_and_group -v`
Expected: FAIL — `KeyError: 'thread_id'` (the kwarg isn't passed yet).

- [ ] **Step 3: Write minimal implementation**

In `_persist_and_filter_action_items`, the action call site (`main.py:420-431`) — add after `priority=bool(item.get('priority')),`:
```python
                source_email_id=item.get('gmail_id') or '',
                source_subject=item.get('source_subject_full') or '',
                item_type='action',
                activity_type=_normalize_activity_type(item.get('activity_type')),
                priority=bool(item.get('priority')),
                thread_id=item.get('thread_id') or '',
                event_group_id=item.get('event_group_id'),
            )
```
The bring call site (`main.py:453-464`) — likewise add after its `priority=...,`:
```python
                item_type='bring',
                activity_type='admin',
                priority=bool(item.get('priority')),
                thread_id=item.get('thread_id') or '',
                event_group_id=item.get('event_group_id'),
            )
```

Then the four sites inside `run_digest_for_user` (use the loop var shown):
- events @1129 (`event`): add `thread_id=event.get('thread_id') or '', event_group_id=event.get('event_group_id'),` after `priority=bool(event.get('priority')),`.
- hidden events @1186 (`h_event`): add `thread_id=h_event.get('thread_id') or '', event_group_id=h_event.get('event_group_id'),`.
- hidden actions @1215 (`h_act`): add `thread_id=h_act.get('thread_id') or '', event_group_id=h_act.get('event_group_id'),`.
- hidden brings @1241 (`h_bring`): add `thread_id=h_bring.get('thread_id') or '', event_group_id=h_bring.get('event_group_id'),`.
- schedule_changes @1330 (`sc`): add `thread_id=sc.get('thread_id') or '', event_group_id=sc.get('event_group_id'),` after `priority=bool(sc.get('priority')),`.

For each, read the exact call at edit time and append the two kwargs as the last arguments before the closing `)`. They are pure additions.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_canonical_thread_stamp.py -v`
Expected: all PASS.

- [ ] **Step 5: Engineering-team verification.** Full suite. Adversarial: confirm all 6 call sites edited (grep `add_pending_event(` / `add_action_item(` within `run_digest_for_user`'s line range and verify each now passes `thread_id=`); confirm no positional-arg drift; confirm these are additive (no read path → no render change). The inline event/schedule_change sites have no isolated unit test — the reviewer must eyeball each diff and confirm correctness; persistence itself is proven by Tasks 2-3.

- [ ] **Step 6: Commit**

```bash
git add main.py tests/test_canonical_thread_stamp.py
git commit -m "canonical Phase 1: thread thread_id/event_group_id through run_digest_for_user persist sites

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 6: Thread the kwargs through the twin scan paths

**Files:**
- Modify: `main.py` — `run_initial_scan_for_user` (event @1857, action @1893); `run_week_ahead_for_user` (action @2103).

So rows created by the initial scan and the week-ahead refresh also carry `thread_id` (otherwise those rows land with NULL and Phase 2 can't group them by thread). Pure additive passthrough, same pattern as Task 5.

- [ ] **Step 1: (no new unit test)** These sites are inside large scan orchestrators not unit-isolated here; correctness is mechanical (identical kwarg add) and verified by the engineering-team diff review + the Task 2-3 persistence proof. State this explicitly in the commit.

- [ ] **Step 2: Implement**

At each site append `thread_id=<var>.get('thread_id') or '', event_group_id=<var>.get('event_group_id'),` as the last kwargs:
- `run_initial_scan_for_user` event @1857 (`event`).
- `run_initial_scan_for_user` action @1893 (`item`).
- `run_week_ahead_for_user` action @2103 (`item`).

Read each call at edit time; append before the closing `)`.

- [ ] **Step 3: Run the full suite**

Run: `python3 -m pytest -q`
Expected: 775 baseline + all canonical greens pass; 19 pre-existing failures unchanged.

- [ ] **Step 4: Engineering-team verification.** Adversarial diff review of all 3 sites; grep to confirm no `add_pending_event(`/`add_action_item(` call in `main.py` was missed (every one that has a stamped source item should now pass `thread_id=`). Confirm additive-only.

- [ ] **Step 5: Commit**

```bash
git add main.py
git commit -m "canonical Phase 1: thread thread_id/event_group_id through initial-scan + week-ahead persist sites

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 7: Red/xfail harness — the merge-vs-split contract for Phase 2

**Files:**
- Test: `tests/test_canonical_assembly.py` (create)

These tests pin the **#1-risk** behavior (wrong-merge vs visible-duplicate) as executable specification *before* Phase 2 writes the matcher. They target a not-yet-existing pure function and are `@pytest.mark.xfail(strict=True)` — when Phase 2 ships it and they pass, pytest reports XPASS and **fails the run**, forcing whoever lands Phase 2 to consciously remove the markers. **Import `canonical_assembly` INSIDE each test body** (a module-top import would turn the whole file into a collection ERROR, not an xfail).

**The contract (Phase 2 must satisfy):**

```
canonical_assembly.group_facets_into_canonical(facets, registered_kids=frozenset())
    -> list[dict]
```
Input — each `facet` is a dict:
```
{
  'facet_id': str,            # durable row id (event_id / item_id)
  'facet_type': str,          # 'event' | 'action' | 'bring' | 'schedule_change'
  'title': str,               # raw title/task/item/change text
  'date': str,                # 'YYYY-MM-DD'
  'kid': str,                 # raw child name, or 'Family'/'Both'/'Unknown'
  'thread_id': str,           # '' if unknown
  'event_group_id': int | None,
  'dismissed': bool,          # this facet's own dismissed state
}
```
Output — each canonical item is a dict:
```
{
  'member_ids': [facet_id, ...],   # sorted; the facets that are ONE real thing
  'dismissed': bool,               # True iff ANY member facet is dismissed
  'anchor_date': str,              # 'YYYY-MM-DD'; a schedule-change date-move wins
  'kid_slug': str,                 # registered kid lowercased, else 'shared'
}
```
Rules being pinned (from spec §2): merge **events↔events** only when same `(kid_slug, anchor_date)` AND titles pass the existing similarity/possessor/grade/logistics guards; attach **cross-facet** (action/bring/schedule_change → event) only via shared `thread_id` or `event_group_id` (date-independent); everything else mints its own singleton (default split); `kid` collapses to `'shared'` for `Family`/`Both`/`Unknown`/any name not in `registered_kids`.

- [ ] **Step 1: Write the failing (xfail) tests**

Create `tests/test_canonical_assembly.py`:

```python
"""RED contract for the Phase 2 canonical merge-vs-split matcher.

All tests are xfail(strict=True): canonical_assembly.group_facets_into_canonical
does not exist on main. When Phase 2 implements it and these pass, pytest turns
XPASS into a hard failure, forcing removal of the xfail markers. Import the
module INSIDE each test so the absence is captured as the expected failure, not
a collection error.
"""
import pytest

_REASON = ("Phase 2 contract: canonical_assembly.group_facets_into_canonical not "
           "yet implemented. Pins merge-vs-split; default-split on ambiguity.")


def _group(facets, registered_kids=frozenset()):
    from canonical_assembly import group_facets_into_canonical
    return group_facets_into_canonical(facets, registered_kids=registered_kids)


def _f(fid, ftype, title, date, kid, thread, group=None, dismissed=False):
    return {"facet_id": fid, "facet_type": ftype, "title": title, "date": date,
            "kid": kid, "thread_id": thread, "event_group_id": group,
            "dismissed": dismissed}


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_pajama_three_facets_collapse_to_one(self=None):
    facets = [
        _f("e1", "event", "Oak Room pajama party", "2026-06-02", "Lucie", "thread-PJ"),
        _f("b1", "bring", "Coziest pajamas", "2026-06-02", "Lucie", "thread-PJ"),
        _f("s1", "schedule_change", "Early dismissal — pajama day", "2026-06-02", "Lucie", "thread-PJ"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    assert len(groups) == 1
    assert set(groups[0]["member_ids"]) == {"e1", "b1", "s1"}


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_two_distinct_same_day_parties_stay_split():
    facets = [
        _f("e1", "event", "Aurora's birthday party", "2026-06-06", "Lucie", "thread-A"),
        _f("e2", "event", "Charlie's birthday party", "2026-06-06", "Lucie", "thread-B"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    assert len(groups) == 2


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_library_vs_lunch_actions_stay_split():
    facets = [
        _f("a1", "action", "Bring library books", "2026-06-02", "Family", "thread-X"),
        _f("a2", "action", "Order hot lunch", "2026-06-02", "Family", "thread-Y"),
    ]
    groups = _group(facets)
    assert len(groups) == 2


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_all_school_event_across_two_emails_collapses():
    # Same all-school event, different threads, kid mis-attributed once.
    facets = [
        _f("e1", "event", "Field Day", "2026-06-05", "Maya", "thread-M"),
        _f("e2", "event", "Field Day", "2026-06-05", "Family", "thread-N"),
    ]
    groups = _group(facets, registered_kids=frozenset({"jack", "lucie"}))
    assert len(groups) == 1


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_resend_preserves_dismiss():
    facets = [
        _f("a1", "action", "Submit transportation form", "2026-06-05", "Family", "thread-T", dismissed=True),
        _f("a2", "action", "Submit transportation form", "2026-06-05", "Family", "thread-T", dismissed=False),
    ]
    groups = _group(facets)
    assert len(groups) == 1
    assert groups[0]["dismissed"] is True


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_schedule_change_moves_anchor_date_no_second_row():
    facets = [
        _f("e1", "event", "Spring concert", "2026-06-10", "Lucie", "thread-C"),
        _f("s1", "schedule_change", "Concert moved to June 12", "2026-06-12", "Lucie", "thread-C"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie"}))
    assert len(groups) == 1
    assert groups[0]["anchor_date"] == "2026-06-12"


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_multiday_fair_across_three_emails_collapses():
    facets = [
        _f("e1", "event", "Book Fair", "2026-06-08", "Family", "thread-F"),
        _f("b1", "bring", "Money for the book fair", "2026-06-09", "Family", "thread-F"),
        _f("a1", "action", "Volunteer at the book fair", "2026-06-10", "Family", "thread-F"),
    ]
    groups = _group(facets)
    assert len(groups) == 1
    assert set(groups[0]["member_ids"]) == {"e1", "b1", "a1"}


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_coverage_invariant_every_facet_in_exactly_one_group():
    facets = [
        _f("e1", "event", "Oak Room pajama party", "2026-06-02", "Lucie", "thread-PJ"),
        _f("b1", "bring", "Coziest pajamas", "2026-06-02", "Lucie", "thread-PJ"),
        _f("s1", "schedule_change", "Early dismissal", "2026-06-02", "Lucie", "thread-PJ"),
        _f("a1", "action", "Order hot lunch", "2026-06-02", "Family", "thread-Y"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    seen = [mid for g in groups for mid in g["member_ids"]]
    assert sorted(seen) == ["a1", "b1", "e1", "s1"]       # all present
    assert len(seen) == len(set(seen))                     # none duplicated


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_determinism_same_input_same_output():
    facets = [
        _f("e1", "event", "Book Fair", "2026-06-08", "Family", "thread-F"),
        _f("b1", "bring", "Money for the book fair", "2026-06-09", "Family", "thread-F"),
        _f("a1", "action", "Volunteer at the book fair", "2026-06-10", "Family", "thread-F"),
    ]
    first = _group(facets)
    second = _group(facets)
    assert first == second
```

- [ ] **Step 2: Run to verify they all xfail (not error, not pass)**

Run: `python3 -m pytest tests/test_canonical_assembly.py -v`
Expected: **9 xfailed** (each as expected-failure `ModuleNotFoundError: canonical_assembly`). NOT errors, NOT xpassed. If you see a collection ERROR, the import leaked to module top — move it inside `_group`.

- [ ] **Step 3: (no implementation)** Phase 2 implements `canonical_assembly.group_facets_into_canonical` to satisfy these.

- [ ] **Step 4: Engineering-team verification.** Adversarial review of the *fixtures themselves*: are the expected outcomes actually what the spec §2 rules dictate? (Especially #4 all-school collapse via title-similarity, and #6 anchor-date move.) Confirm `strict=True` everywhere and the import-inside-body pattern. Confirm the file adds exactly 9 xfailed to the suite count.

- [ ] **Step 5: Commit**

```bash
git add tests/test_canonical_assembly.py
git commit -m "canonical Phase 1: red/xfail merge-vs-split contract for Phase 2 matcher

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 8: Full-suite gate + final engineering-team review

**Files:** none (verification only)

- [ ] **Step 1: Run the full suite**

Run: `python3 -m pytest -q`
Expected: previous **775 passed** + new greens (Tasks 1-5: 2 columns + 2 persistence + 1 parser stamp + 1 helper passthrough = **6 new passing**) = **781 passed**, **11 xfailed** (2 pre-existing + 9 new), **19 failed** (unchanged pre-existing render/Flask failures). Confirm no green test regressed and no new failure appeared.

- [ ] **Step 2: Final engineering-team review (full Phase 1 diff).** Dispatch the 3-lens adversarial review over the *entire* Phase 1 diff (`git diff main~8..HEAD` or the branch range): correctness, blast radius (prove again: nothing reads the new columns; no render/extraction-prompt change shipped), regression. Resolve any CRITICAL/HIGH.

- [ ] **Step 3: STOP — do not push.** Report the green suite + the engineering-team verdict to Alix and ask whether to push to `main` (push = prod deploy; she controls deploys). After deploy, the agreed verification is a real self-send (`/admin/send-digest/<her-email>?key=&self=1`) plus a DB spot-check that new `pending_events`/`action_items` rows carry a non-NULL `thread_id` and unchanged digest output.

---

## Self-review (against the spec, completed inline)

- **Spec coverage:** Phase 1 = "persist thread_id + event_group_id; build the deterministic replay harness + adversarial fixtures; ships nothing to render." Covered: columns (T1), thread_id persistence end-to-end (T2-T6), event_group_id plumbing laid (T2-T6, value NULL — see deviation), harness + 7 adversarial fixtures + 2 invariants (T7). The `event_group_id` *LLM prompt field* is consciously deferred to Phase 2 (documented in Scope & deviations) — this is the one intentional gap, and it makes Phase 1 truly zero-live-behavior.
- **Placeholder scan:** none — every code step has verbatim before/after.
- **Type/name consistency:** item key is `thread_id` (snake) everywhere on our dicts; Gmail boundary key is `threadId` (camel). DB params `thread_id: str = ''`, `event_group_id: int = None` identical in both `add_*` methods. Contract function `group_facets_into_canonical(facets, registered_kids=frozenset())` used identically in all 9 tests via the `_group` helper.
- **Deterministic-replay note:** Phase 1's harness is the *unit-level* contract (pure fixtures + coverage + determinism). The spec's *real-DB replay* (loading a copy of the founder's `/var/data`) is an operational Phase 2/3 validation step, not a Phase 1 unit test — flagged here so it isn't lost.
