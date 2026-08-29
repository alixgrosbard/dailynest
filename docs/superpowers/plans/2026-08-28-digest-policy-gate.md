# Digest Policy Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a nightly, non-sending comparison that applies four deterministic post-writer policies to one frozen Digest letter and checker result, then names a winner only after three consecutive safe nights.

**Architecture:** Replace the old two-check `shadow_flag_ab` harness with a focused `digest_policy_gate` module. The module owns pure policy selection, row accounting, report persistence, the three-night decision, and a sequential quiet-window runner; `web_server.py` only exposes the authenticated endpoint and watchdog hook.

**Tech Stack:** Python 3.11, pytest, Flask, existing Digest 2.0 writer/checker/renderer, JSON artifacts on Render persistent disk.

**Spec:** `docs/plans/2026-08-28-digest-policy-gate-spec.md`

## Global Constraints

- Exactly one writer call and one checker call per family run.
- All policies receive deep copies of the same parsed letter and findings.
- Nothing sends, writes a customer table, or mutates the source account.
- An inconclusive family or night cannot produce a winner.
- Losing any protected kid information disqualifies a policy; no fallback tie-break is allowed.
- The live Digest renderer is used in read-only mode for every policy.
- New work remains default off and scoped through a narrow-only account list.

---

### Task 1: Pure four-policy evaluator

**Files:**
- Create: `digest_policy_gate.py`
- Create: `tests/test_digest_policy_gate.py`
- Delete: `shadow_flag_ab.py`
- Delete: `tests/test_shadow_flag_ab.py`

**Interfaces:**
- Consumes: `oneshot_digest.CHECK_ACTIONS`, `oneshot_digest.apply_check_actions`, registered-child matching, kid-care signals, `school_items_gap.school_tokens`, and `school_items_gap.is_schoolish`.
- Produces: `select_policy_flags(policy, findings, parsed, children) -> list[dict]`, `evaluate_policies(parsed, findings, children, render_policy) -> dict`, and `render_family_table(result) -> str`.

- [ ] **Step 1: Write failing tests for the four policy selections**

```python
def test_four_policies_use_one_frozen_finding_set():
    parsed = _letter(
        event=('First Day of School', 'Jack', '2026-09-08'),
        action=('Congressman internship', 'Millie', '2026-09-10'))
    findings = [
        _finding('event', 0, 'marketing', 'hide'),
        _finding('action', 0, 'marketing', 'hide'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    assert list(out['policies']) == list(gate.POLICY_ORDER)
    assert out['policies']['no_second_reader']['rows_dropped'] == 0
    assert out['policies']['as_shipped']['rows_dropped'] == 2
    assert out['policies']['bulk_and_duplicates']['rows_dropped'] == 2
    assert out['policies']['protect_kid_info']['rows_dropped'] == 1
    assert out['policies']['protect_kid_info']['protected_rows_lost'] == []
```

- [ ] **Step 2: Run the policy tests and verify RED**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py -k four_policies`

Expected: collection fails because `digest_policy_gate` does not exist.

- [ ] **Step 3: Implement minimal policy selection and deep-copy application**

```python
POLICY_ORDER = (
    'no_second_reader', 'as_shipped',
    'bulk_and_duplicates', 'protect_kid_info')

def select_policy_flags(policy, findings, parsed, children):
    normalized = normalize_findings(findings)
    if policy == 'no_second_reader':
        return []
    if policy == 'bulk_and_duplicates':
        return [f for f in normalized
                if f['cls'] in BULK_OR_DUPLICATE
                and f['action'] in DROP_ACTIONS]
    if policy == 'protect_kid_info':
        protected = protected_kid_refs(parsed, children, findings)
        return [f for f in normalized
                if not (f['action'] in DROP_ACTIONS
                        and row_ref(f) in protected)]
    if policy == 'as_shipped':
        return normalized
    raise ValueError(f'unknown policy: {policy}')
```

- [ ] **Step 4: Add failing row-accounting tests**

```python
def test_same_title_rows_are_counted_by_kind_and_index():
    parsed = _letter(events=[
        _event('Health form', 'Anne', '2026-09-01'),
        _event('Health form', 'John', '2026-09-01'),
    ])
    findings = [_finding('event', 1, 'duplicate', 'fold', keep='Health form')]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    dropped = out['policies']['as_shipped']['dropped_rows']
    assert dropped == [{'kind': 'event', 'index': 1, 'title': 'Health form',
                        'child': 'John', 'date': '2026-09-01'}]
```

- [ ] **Step 5: Implement row snapshots, protected-information loss, junk standing, and table rendering**

`evaluate_policies` must call `copy.deepcopy` for the parsed letter and flags,
apply the selected flags, invoke the injected renderer once, and compare each
original `(kind, index)` with `_check_hidden` on its copied row. It returns
literal row snapshots containing `kind`, `index`, `title`, `child`, and `date`.

- [ ] **Step 6: Run the evaluator tests and verify GREEN**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py`

Expected: all evaluator tests pass.

- [ ] **Step 7: Commit the evaluator**

```bash
git add digest_policy_gate.py tests/test_digest_policy_gate.py \
  shadow_flag_ab.py tests/test_shadow_flag_ab.py
git commit -m "feat: compare four digest policies on one letter"
```

### Task 2: Night history and fixed decision rule

**Files:**
- Modify: `digest_policy_gate.py`
- Modify: `tests/test_digest_policy_gate.py`

**Interfaces:**
- Consumes: family results from `evaluate_policies`.
- Produces: `summarize_night(day, results) -> dict`, `decide_winner(nights, required_nights=3) -> dict`, `save_night(report, root=None) -> str`, and `load_nights(root=None, limit=30) -> list[dict]`.

- [ ] **Step 1: Write failing tests for the precommitted gate**

```python
def test_same_safe_junk_leader_wins_three_consecutive_nights():
    nights = [
        _night('2026-08-28', leader='bulk_and_duplicates'),
        _night('2026-08-29', leader='bulk_and_duplicates'),
        _night('2026-08-30', leader='bulk_and_duplicates'),
    ]
    assert gate.decide_winner(nights) == {
        'winner': 'bulk_and_duplicates',
        'status': 'winner',
        'nights': ['2026-08-28', '2026-08-29', '2026-08-30'],
    }

def test_every_policy_losing_protected_information_returns_guard_failed():
    out = gate.summarize_night('2026-08-28', [
        _family_result(all_policies_protected_loss=True)])
    assert out['night_winner'] is None
    assert out['night_status'] == 'guard_failed'
```

- [ ] **Step 2: Run the decision tests and verify RED**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py -k 'winner or guard_failed or consecutive'`

Expected: failures because the history functions do not exist.

- [ ] **Step 3: Implement aggregation, tie refusal, and consecutive-date validation**

The nightly winner is the unique zero-protected-loss policy with the greatest
`junk_removed` total across conclusive families. `decide_winner` examines the
latest three reports only, rejects gaps with `status='nonconsecutive'`, and
requires the same non-null `night_winner` on every night.

- [ ] **Step 4: Add failing atomic-persistence tests**

```python
def test_save_night_round_trips_without_partial_file(tmp_path):
    report = {'day': '2026-08-28', 'results': [], 'summary': {}}
    path = gate.save_night(report, root=tmp_path)
    assert gate.load_nights(root=tmp_path) == [report]
    assert not list(tmp_path.glob('*.tmp'))
    assert path.endswith('2026-08-28.json')
```

- [ ] **Step 5: Implement atomic JSON persistence and history loading**

Write to `<day>.json.tmp`, then use `os.replace` to publish `<day>.json`.
Malformed files are returned as inconclusive entries, never silently skipped.

- [ ] **Step 6: Run history tests and verify GREEN**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py`

- [ ] **Step 7: Commit the decision gate**

```bash
git add digest_policy_gate.py tests/test_digest_policy_gate.py
git commit -m "feat: require three safe policy nights"
```

### Task 3: One-writer, one-checker runtime and nightly tick

**Files:**
- Modify: `digest_policy_gate.py`
- Modify: `tests/test_digest_policy_gate.py`
- Modify: `web_server.py`

**Interfaces:**
- Consumes: `oneshot_digest._fetch_window_emails`, `run_oneshot_digest`, `run_check`, `render_oneshot_html`, `oneshot_qa.live_roster_emails`, and `digest_qa.quiet_window_state`.
- Produces: `run_for_email`, `run_batch`, `daily_tick`, and `spawn_night`.

- [ ] **Step 1: Write the failing call-count test**

```python
def test_family_run_calls_writer_and_checker_exactly_once():
    calls = {'writer': 0, 'checker': 0, 'render': 0}

    result = gate.run_for_email(
        _db(), 'parent@example.com',
        fetch_emails=lambda uid, days: [_mail()],
        writer=_counting_writer(calls), checker=_counting_checker(calls),
        renderer=_counting_renderer(calls))

    assert result['conclusive'] is True
    assert calls == {'writer': 1, 'checker': 1, 'render': 4}
```

- [ ] **Step 2: Run the runtime test and verify RED**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py -k exactly_once`

- [ ] **Step 3: Implement the injected runtime seams and sequential batch**

The production defaults fetch mail once, call the writer with
`persist=False, check=False, emails=emails`, call `run_check` once with
`force_rubric=True, emails=emails`, then pass frozen values to
`evaluate_policies`. One family's exception produces an inconclusive family
result and does not stop later families.

- [ ] **Step 4: Write failing quiet-window and duplicate-claim tests**

```python
def test_daily_tick_starts_only_once_inside_quiet_window(monkeypatch, tmp_path):
    monkeypatch.setenv('DIGEST_POLICY_GATE_ENABLED', '1')
    started = []
    assert gate.daily_tick(_db(), now_utc=QUIET, root=tmp_path,
                           spawn=lambda *a, **k: started.append(1))['started']
    assert not gate.daily_tick(_db(), now_utc=QUIET, root=tmp_path,
                               spawn=lambda *a, **k: started.append(1))['started']
    assert started == [1]
```

- [ ] **Step 5: Implement default-off scope, atomic claim, and background batch**

`daily_tick` checks flag, shared quiet window, and the atomic day claim before
spawning one daemon thread. The thread runs families sequentially, saves the
night JSON, and saves each policy's HTML under the gate artifact directory.

- [ ] **Step 6: Add the watchdog hook with a failing integration test**

Patch `digest_policy_gate.daily_tick` in the watchdog test and assert
`run_watchdog_sweep()['digest_policy_gate']` contains its result while an
exception remains non-fatal.

- [ ] **Step 7: Run runtime and watchdog tests and verify GREEN**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py tests/test_missed_digest_watchdog.py`

- [ ] **Step 8: Commit the runtime**

```bash
git add digest_policy_gate.py tests/test_digest_policy_gate.py web_server.py
git commit -m "feat: run the digest policy gate nightly"
```

### Task 4: Admin report and flag registration

**Files:**
- Modify: `web_server.py`
- Modify: `tests/test_digest_policy_gate.py`
- Modify: `CLAUDE.md`
- Modify: `docs/plans/2026-08-28-digest-policy-gate-spec.md`

**Interfaces:**
- Consumes: `digest_policy_gate.load_nights`, `run_batch`, `save_night`, `render_report`, and `decide_winner`.
- Produces: authenticated `GET /admin/digest-policy-gate` and `_KNOWN_FLAGS` entry.

- [ ] **Step 1: Write failing endpoint tests**

```python
def test_admin_gate_hides_without_key(client):
    assert client.get('/admin/digest-policy-gate').status_code == 404

def test_admin_gate_returns_saved_tables(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setattr(gate, 'load_nights', lambda: [_saved_night()])
    response = client.get('/admin/digest-policy-gate?key=test-admin-key-only')
    assert response.status_code == 200
    assert response.json['decision']['status'] == 'insufficient_nights'
```

- [ ] **Step 2: Run endpoint tests and verify RED**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py -k admin_gate`

- [ ] **Step 3: Implement read and manual-run modes**

Without `run=1`, return saved nights plus the current decision. With `run=1`,
run the requested narrow email list synchronously, save the night, and return
the report. `text=1` returns the same family tables in plain text. Every mode
requires the admin key.

- [ ] **Step 4: Register and document the default-off flag**

Add `('DIGEST_POLICY_GATE_ENABLED', 'bool', None)` and document the gate in
`CLAUDE.md` as a reporter that never sends or alters a customer letter.

- [ ] **Step 5: Run endpoint and flag tests and verify GREEN**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py tests/test_admin_flags.py`

- [ ] **Step 6: Commit the admin surface**

```bash
git add web_server.py tests/test_digest_policy_gate.py CLAUDE.md \
  docs/plans/2026-08-28-digest-policy-gate-spec.md
git commit -m "feat: show the nightly digest policy gate"
```

### Task 5: Final verification and pull request

**Files:**
- Modify only if verification or review exposes a defect.

**Interfaces:**
- Consumes: every task above.
- Produces: pushed branch and GitHub pull request against `main`.

- [ ] **Step 1: Run focused verification**

Run: `python3 -m pytest -q tests/test_digest_policy_gate.py tests/test_school_items_gap.py tests/test_admin_flags.py`

- [ ] **Step 2: Run the full suite**

Run: `python3 -m pytest -q`

- [ ] **Step 3: Inspect the final diff and mutation checklist**

Run: `git diff --check && git status --short && git diff origin/main...HEAD --stat`

Confirm tests would fail for an extra writer call, an extra checker call, a
kid-information hide escaping the guard, an inconclusive night winning, a nonconsecutive
streak winning, a tied policy winning, or an unauthenticated report read.

- [ ] **Step 4: Request code review and resolve every critical or important finding**

Review `origin/main...HEAD` against
`docs/plans/2026-08-28-digest-policy-gate-spec.md`, then rerun the focused and
full test commands after any fix.

- [ ] **Step 5: Push and create the PR**

```bash
git push -u origin codex/nightly-policy-gate
gh pr create --base main --head codex/nightly-policy-gate \
  --title "Compare four Digest policies on the same letter" \
  --body-file /tmp/digest-policy-gate-pr.md
```

- [ ] **Step 6: Update the existing Cursor Tasks card**

Set Column `Merge`, Status `In progress`, Where it is
`Not merged — tested`, Please do `Merge it` if that property exists, and Link
to the PR. Do not create a Production Log row because the PR is not merged.
