import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import briefing_memory_restart as restart
from briefing_checkpoints import CheckpointContext, Checkpoints, LeaseLostError
from database import Database


class FixedClock:
    def __init__(self, value=None):
        self.value = value or datetime(2026, 9, 15, 16, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += timedelta(seconds=seconds)


class LockEvents:
    """Synchronisation points around real SQLite BEGIN and UPDATE calls."""

    def __init__(self, *, holder="first", waiter="second", waiter_clock=None):
        self.holder = holder
        self.waiter = waiter
        self.waiter_clock = waiter_clock
        self.hold_enabled = False
        self.held = False
        self.begin_attempts = []
        self._lock = threading.Lock()
        self.mutation_started = threading.Event()
        self.waiter_begin = threading.Event()
        self.release = threading.Event()

    def before_execute(self, label, sql, connection_id):
        if str(sql).strip().upper() != "BEGIN IMMEDIATE":
            return
        with self._lock:
            self.begin_attempts.append(
                (label, threading.get_ident(), connection_id))

    def trace_begin(self, label, sql):
        """Signal from sqlite's trace callback while the lock is retained."""
        if (str(sql).strip().upper() == "BEGIN IMMEDIATE" and
                label == self.waiter and self.mutation_started.is_set() and
                not self.waiter_begin.is_set()):
            self.waiter_begin.set()

    def hold_mutation(self, label):
        if (label != self.holder or not self.hold_enabled or self.held):
            return 0
        self.held = True
        self.mutation_started.set()
        if not self.release.wait(timeout=10):
            raise RuntimeError("test lock release was not signalled")
        return 0


class TracedCheckpoints(Checkpoints):
    """Keep sqlite3.Connection identity while observing actual executes."""

    def __init__(self, db_path, *, label, events, **kwargs):
        super().__init__(db_path, **kwargs)
        self.label = label
        self.events = events

    def _connect(self):
        events = self.events
        label = self.label

        class TracedConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                events.before_execute(label, sql, id(self))
                return super().execute(sql, parameters)

        conn = sqlite3.connect(self.db_path, timeout=10, factory=TracedConnection)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.set_trace_callback(lambda sql: events.trace_begin(label, sql))
        conn.create_function("dn_test_hold_mutation", 0,
                             lambda: events.hold_mutation(label))
        return conn


def _source(stamp="2026-09-13 09:00:00",
            body="Pickup policy: Call Maya at side door"):
    return {
        "gmail_id": "pickup-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": body,
    }


def _stage(tmp_path, *, clock=None, lease_seconds=3600, store_cls=Checkpoints,
           store_kwargs=None):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    source = _source("2026-09-12 09:00:00")
    db.apply_memory_decisions(
        user_id,
        {"owner_id": user_id, "facts": [], "manifest": {}},
        [{
            "kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed-context", "revision": 0,
            "fields": {"context_type": "pickup", "instructions": "Call Maya"},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"instructions": source["body"]},
        }], [source], "seed-build", acceptance_time="2026-09-12 12:00:00",
    )
    user = db.get_user(user_id)
    kwargs = dict(enabled=True, lease_seconds=lease_seconds)
    if clock is not None:
        kwargs["clock"] = clock
    if store_kwargs:
        kwargs.update(store_kwargs)
    store = store_cls(str(db.db_path), **kwargs)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "worker-a", input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1",
    )
    assert claim.acquired
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    return db, user_id, context, user["household_id"]


def _writer(snapshot, frozen_sources):
    fact = snapshot["facts"][0]
    source = frozen_sources[0]
    return {
        "summary": "Pickup is covered.", "events": [], "action_items": [],
        "_memory_decisions": {"mutations": [{
            "kind": "context", "memory_ref": fact["memory_ref"],
            "action": "update", "revision": fact["revision"],
            "reason": "The policy is updated.",
            "fields": {"instructions": "Call Maya at side door"},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"instructions": source["body"]},
        }]},
    }


def _forbidden_writer(*_args):
    raise AssertionError("writer was rerun after the response was frozen")


def _freeze_response(monkeypatch, db, context, user_id, sources, writer=_writer):
    def interrupt_before_apply(*_args, **_kwargs):
        raise RuntimeError("interrupt after response freeze")

    monkeypatch.setattr(restart, "_apply_one", interrupt_before_apply)
    with pytest.raises(RuntimeError, match="interrupt after response freeze"):
        restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            writer, acceptance_time="2026-09-15 16:00:00",
        )
    monkeypatch.undo()


def _install_context_trigger(path):
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TRIGGER dn_test_hold_context_update "
            "AFTER UPDATE OF revision ON briefing_context_facts "
            "BEGIN SELECT dn_test_hold_mutation(); END"
        )


def _install_event_trigger(path):
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TRIGGER dn_test_hold_event_update "
            "AFTER UPDATE OF revision ON briefing_item_state "
            "BEGIN SELECT dn_test_hold_mutation(); END"
        )


def _event_stage(tmp_path, *, clock=None, lease_seconds=3600,
                 store_cls=Checkpoints, store_kwargs=None):
    db = Database(db_path=str(tmp_path / "event-memory.db"))
    user_id = db.create_user("event@example.com", "google-event")
    old_source = {
        "gmail_id": "old-mail", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-04 12:00:00",
        "body": "Practice is September 24 from 6 PM to 8 PM",
        "_schedule_field_evidence": {
            "start_time": "Practice is September 24 from 6 PM to 8 PM",
            "end_time": "Practice is September 24 from 6 PM to 8 PM",
        },
    }
    db.add_pending_event(
        "practice", "Practice", "2026-09-24 18:00:00",
        end_time="2026-09-24 20:00:00", user_id=user_id,
        source_email_id="old-mail",
    )
    with db._connection() as conn:
        conn.execute(
            "UPDATE pending_events SET source_mailbox_user_id=? "
            "WHERE event_id=? AND user_id=?",
            ("mailbox-a", "practice", user_id),
        )
    assert db.register_briefing_item_source(
        user_id, "event", "practice", old_source)
    user = db.get_user(user_id)
    kwargs = dict(enabled=True, lease_seconds=lease_seconds)
    if clock is not None:
        kwargs["clock"] = clock
    if store_kwargs:
        kwargs.update(store_kwargs)
    store = store_cls(str(db.db_path), **kwargs)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "worker-a", input_manifest={"source": "new-mail"},
        pipeline_version="briefing-pipeline-v1",
    )
    assert claim.acquired
    return db, user_id, CheckpointContext(store, claim.build_id, claim.lease_token)


def _event_writer(snapshot, frozen_sources):
    fact = snapshot["facts"][0]
    source = frozen_sources[0]
    quote = source["body"]
    return {
        "summary": "Practice moved.", "events": [], "action_items": [],
        "_memory_decisions": {"mutations": [{
            "kind": "event", "memory_ref": fact["memory_ref"],
            "item_id": "practice", "action": "update",
            "revision": fact["revision"], "reason": "new schedule confirmed",
            "values": {
                "start_time": "2026-09-24 18:30:00",
                "end_time": "2026-09-24 20:30:00",
            },
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": quote,
            "field_quotes": {"start_time": quote, "end_time": quote},
        }]},
    }


def _receipt_count(path, build_id):
    with sqlite3.connect(path) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id = ?",
            (build_id,),
        ).fetchone()[0]


def test_concurrent_replay_of_frozen_response_reuses_one_context_receipt(
        tmp_path, monkeypatch):
    clock = FixedClock()
    db, user_id, original_context, _ = _stage(
        tmp_path, clock=clock, lease_seconds=3600)
    sources = [_source()]
    _freeze_response(monkeypatch, db, original_context, user_id, sources)

    events = LockEvents()
    events.hold_enabled = True
    store_one = TracedCheckpoints(
        str(db.db_path), label="first", events=events, enabled=True,
        lease_seconds=3600, clock=clock)
    store_two = TracedCheckpoints(
        str(db.db_path), label="second", events=events, enabled=True,
        lease_seconds=3600, clock=clock)
    context_one = CheckpointContext(
        store_one, original_context.build_id, original_context.lease_token)
    context_two = CheckpointContext(
        store_two, original_context.build_id, original_context.lease_token)
    _install_context_trigger(db.db_path)

    def replay(context):
        return restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            _forbidden_writer, acceptance_time="2026-09-15 17:00:00",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(replay, context_one)
        assert events.mutation_started.wait(timeout=10)
        second_future = pool.submit(replay, context_two)
        assert events.waiter_begin.wait(timeout=10)
        events.release.set()
        first = first_future.result(timeout=30)
        second = second_future.result(timeout=30)

    assert {item[0] for item in events.begin_attempts} == {"first", "second"}
    assert len({item[1] for item in events.begin_attempts}) >= 2
    assert len({item[2] for item in events.begin_attempts}) >= 2
    assert len(first["memory"]["applied"]) == 1
    assert len(second["memory"]["reused"]) == 1
    assert (first["memory"]["applied"][0]["context_id"] ==
            second["memory"]["reused"][0]["context_id"])
    assert (first["memory"]["applied"][0]["decision_key"] ==
            second["memory"]["reused"][0]["decision_key"])
    assert _receipt_count(db.db_path, original_context.build_id) == 1
    snapshot = db.get_briefing_memory_snapshot(user_id, "2026-09-15")
    fact = next(item for item in snapshot["facts"] if item["kind"] == "context")
    assert fact["revision"] == 1
    assert fact["fields"]["instructions"] == "Call Maya at side door"


@pytest.mark.parametrize("lease_state", ["expired", "replaced", "terminal"])
@pytest.mark.parametrize("phase", ["before_application", "after_success"])
def test_non_live_lease_cannot_apply_or_reuse_frozen_response(
        tmp_path, monkeypatch, lease_state, phase):
    clock = FixedClock()
    db, user_id, context, household_id = _stage(
        tmp_path, clock=clock, lease_seconds=5)
    sources = [_source()]
    if phase == "after_success":
        restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            _writer, acceptance_time="2026-09-15 16:00:00",
        )
        assert _receipt_count(db.db_path, context.build_id) == 1
        with sqlite3.connect(db.db_path) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM briefing_checkpoints "
                "WHERE build_id=? AND stage_key=?",
                (context.build_id, restart.SUMMARY_STAGE),
            ).fetchone()[0] == 1
    else:
        _freeze_response(monkeypatch, db, context, user_id, sources)

    if lease_state == "terminal":
        context.store.finish(context.build_id, context.lease_token, "completed")
    else:
        clock.advance(60)
        if lease_state == "replaced":
            replacement = context.store.claim(
                household_id, "2026-09-15T07:00:00-04:00", "daily", 1,
                "worker-b", input_manifest={"source": "pickup-mail"},
                pipeline_version="briefing-pipeline-v1",
            )
            assert replacement.acquired

    calls = []

    def writer_must_not_run(*args):
        calls.append(args)
        return _forbidden_writer(*args)

    with pytest.raises(LeaseLostError):
        restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            writer_must_not_run, acceptance_time="2026-09-15 18:00:00",
        )
    assert calls == []
    expected_receipts = 1 if phase == "after_success" else 0
    assert _receipt_count(db.db_path, context.build_id) == expected_receipts
    snapshot = db.get_briefing_memory_snapshot(user_id, "2026-09-15")
    fact = next(item for item in snapshot["facts"] if item["kind"] == "context")
    assert fact["revision"] == (1 if phase == "after_success" else 0)


def test_waiter_lease_expiring_while_blocked_on_begin_is_rejected_after_lock(
        tmp_path, monkeypatch):
    first_clock = FixedClock()
    db, user_id, original_context, _ = _stage(
        tmp_path, clock=first_clock, lease_seconds=30)
    sources = [_source()]
    _freeze_response(monkeypatch, db, original_context, user_id, sources)
    waiter_clock = FixedClock(first_clock.value)
    events = LockEvents(waiter_clock=waiter_clock)
    events.hold_enabled = True
    first_store = TracedCheckpoints(
        str(db.db_path), label="first", events=events, enabled=True,
        lease_seconds=30, clock=first_clock)
    waiter_store = TracedCheckpoints(
        str(db.db_path), label="second", events=events, enabled=True,
        lease_seconds=30, clock=waiter_clock)
    first_context = CheckpointContext(
        first_store, original_context.build_id, original_context.lease_token)
    waiter_context = CheckpointContext(
        waiter_store, original_context.build_id, original_context.lease_token)
    _install_context_trigger(db.db_path)

    def replay(context):
        return restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            _forbidden_writer, acceptance_time="2026-09-15 17:00:00",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(replay, first_context)
        assert events.mutation_started.wait(timeout=10)
        waiter_future = pool.submit(replay, waiter_context)
        assert events.waiter_begin.wait(timeout=10)
        # The trace callback fired while the holder still owns the lock. The
        # waiter clock now advances from this controller, before releasing it.
        waiter_clock.advance(60)
        events.release.set()
        first = first_future.result(timeout=30)
        with pytest.raises(LeaseLostError):
            waiter_future.result(timeout=30)

    assert len(first["memory"]["applied"]) == 1
    assert _receipt_count(db.db_path, original_context.build_id) == 1
    fact = next(item for item in db.get_briefing_memory_snapshot(
        user_id, "2026-09-15")["facts"] if item["kind"] == "context")
    assert fact["revision"] == 1


def test_lease_expiry_after_real_mutation_before_commit_rolls_back_receipt(
        tmp_path, monkeypatch):
    clock = FixedClock()
    db, user_id, original_context, _ = _stage(
        tmp_path, clock=clock, lease_seconds=30)
    sources = [_source()]
    _freeze_response(monkeypatch, db, original_context, user_id, sources)
    events = LockEvents(holder="only")
    events.hold_enabled = True
    store = TracedCheckpoints(
        str(db.db_path), label="only", events=events, enabled=True,
        lease_seconds=30, clock=clock)
    context = CheckpointContext(
        store, original_context.build_id, original_context.lease_token)
    _install_context_trigger(db.db_path)

    def run():
        return restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            _forbidden_writer, acceptance_time="2026-09-15 17:00:00",
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run)
        assert events.mutation_started.wait(timeout=10)
        clock.advance(60)
        events.release.set()
        with pytest.raises(LeaseLostError):
            future.result(timeout=30)

    assert _receipt_count(db.db_path, original_context.build_id) == 0
    fact = next(item for item in db.get_briefing_memory_snapshot(
        user_id, "2026-09-15")["facts"] if item["kind"] == "context")
    assert fact["revision"] == 0
    assert fact["fields"]["instructions"] == "Call Maya"


def test_concurrent_replay_of_frozen_response_reuses_one_event_receipt(
        tmp_path, monkeypatch):
    clock = FixedClock()
    db, user_id, original_context = _event_stage(
        tmp_path, clock=clock, lease_seconds=3600)
    sources = [{
        "gmail_id": "new-mail", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-13 12:00:00", "subject": "Practice moved",
        "body": "Practice is September 24 from 6:30 PM to 8:30 PM",
    }]
    _freeze_response(monkeypatch, db, original_context, user_id, sources,
                     writer=_event_writer)

    events = LockEvents()
    events.hold_enabled = True
    store_one = TracedCheckpoints(
        str(db.db_path), label="first", events=events, enabled=True,
        lease_seconds=3600, clock=clock)
    store_two = TracedCheckpoints(
        str(db.db_path), label="second", events=events, enabled=True,
        lease_seconds=3600, clock=clock)
    context_one = CheckpointContext(
        store_one, original_context.build_id, original_context.lease_token)
    context_two = CheckpointContext(
        store_two, original_context.build_id, original_context.lease_token)
    _install_event_trigger(db.db_path)

    def replay(context):
        return restart.run_memory_stage(
            db, context, user_id, "2026-09-15", sources, {"provider": "test"},
            _forbidden_writer, acceptance_time="2026-09-15 17:00:00",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(replay, context_one)
        assert events.mutation_started.wait(timeout=10)
        second_future = pool.submit(replay, context_two)
        assert events.waiter_begin.wait(timeout=10)
        events.release.set()
        first = first_future.result(timeout=30)
        second = second_future.result(timeout=30)

    labels = {item[0] for item in events.begin_attempts}
    assert labels == {"first", "second"}
    threads = {item[1] for item in events.begin_attempts}
    connections = {item[2] for item in events.begin_attempts}
    assert len(threads) >= 2
    assert len(connections) >= 2
    assert len(first["memory"]["applied"]) == 1
    assert len(second["memory"]["reused"]) == 1
    assert (first["memory"]["applied"][0]["decision_key"] ==
            second["memory"]["reused"][0]["decision_key"])
    assert _receipt_count(db.db_path, original_context.build_id) == 1
    event = db.get_pending_event("practice")
    assert event["start_time"] == "2026-09-24 18:30:00"
    assert event["end_time"] == "2026-09-24 20:30:00"
    with sqlite3.connect(db.db_path) as conn:
        state = conn.execute(
            "SELECT revision FROM briefing_item_state "
            "WHERE user_id=? AND item_kind='event' AND item_id=?",
            (user_id, "practice"),
        ).fetchone()
    assert state[0] == 1


def test_second_run_between_input_absence_and_freeze_keeps_canonical_response(
        tmp_path, monkeypatch):
    """An input-miss observation cannot turn a concurrent valid run into an orphan."""
    clock = FixedClock()
    db, user_id, original_context, _ = _stage(
        tmp_path, clock=clock, lease_seconds=3600)
    sources = [_source()]
    first_store = Checkpoints(str(db.db_path), enabled=True,
                              lease_seconds=3600, clock=clock)
    second_store = Checkpoints(str(db.db_path), enabled=True,
                               lease_seconds=3600, clock=clock)
    first_context = CheckpointContext(
        first_store, original_context.build_id, original_context.lease_token)
    second_context = CheckpointContext(
        second_store, original_context.build_id, original_context.lease_token)
    input_miss_seen = threading.Event()
    resume_first = threading.Event()
    gate_lock = threading.Lock()
    gate_used = False
    # The implementation batches INPUT_STAGE and RESPONSE_STAGE in one real
    # read transaction. Wrap that helper at its return boundary so the paused
    # run has observed an actual input miss, not a synthetic cache result.
    actual_saved_stages = restart._saved_stages_for_user

    def pause_after_real_input_miss(context, stage_keys, owner,
                                    expected_inputs=None):
        nonlocal gate_used
        saved = actual_saved_stages(context, stage_keys, owner, expected_inputs)
        if restart.INPUT_STAGE in stage_keys and restart.INPUT_STAGE not in saved:
            with gate_lock:
                should_pause = not gate_used
                gate_used = True
            if should_pause:
                input_miss_seen.set()
                assert resume_first.wait(timeout=10)
        return saved

    monkeypatch.setattr(restart, "_saved_stages_for_user",
                        pause_after_real_input_miss)

    def first_run():
        return restart.run_memory_stage(
            db, first_context, user_id, "2026-09-15", sources,
            {"provider": "test"}, _forbidden_writer,
            acceptance_time="2026-09-15 17:00:00",
        )

    def second_run():
        return restart.run_memory_stage(
            db, second_context, user_id, "2026-09-15", sources,
            {"provider": "test"}, _writer,
            acceptance_time="2026-09-15 17:00:00",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(first_run)
        assert input_miss_seen.wait(timeout=10)
        second_future = pool.submit(second_run)
        second = second_future.result(timeout=30)
        resume_first.set()
        first = first_future.result(timeout=30)

    assert len(second["memory"]["applied"]) == 1
    assert len(first["memory"]["reused"]) == 1
    assert (first["parsed"] == second["parsed"])
    assert (first["memory"]["reused"][0]["decision_key"] ==
            second["memory"]["applied"][0]["decision_key"])
    assert _receipt_count(db.db_path, original_context.build_id) == 1
