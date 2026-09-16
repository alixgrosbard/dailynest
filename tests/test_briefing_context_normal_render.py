import copy
import json
import re
import sqlite3
import socket
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest

from oneshot_digest import render_oneshot_html


def _source(source_id, mailbox, body):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": "2026-09-12 09:00:00",
        "subject": "Pickup policy",
        "body": body,
    }


def _context(db, owner, context_id, source_id, description):
    source = _source(
        source_id, owner,
        f"Pickup policy: {description}",
    )
    result = db.apply_memory_decisions(
        owner,
        {"owner_id": owner, "facts": [], "manifest": {}},
        [{
            "decision_key": context_id,
            "action": "create",
            "kind": "context",
            "context_id": context_id,
            "revision": 0,
            "fields": {
                "title": "Pickup policy",
                "description": description,
            },
            "source_email_id": source_id,
            "source_mailbox_user_id": owner,
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
        }],
        [source],
        f"build-{context_id}",
        acceptance_time="2026-09-14 03:00:00",
    )
    assert result["applied"]


def _row(fact, section, **overrides):
    row = copy.deepcopy(fact)
    row["section"] = section
    row.update(overrides)
    return row


def _parsed(rows, one_brain=True):
    return {
        "summary": "",
        "events": [],
        "action_items": [],
        "schedule_changes": [],
        "items_to_bring": [],
        "coming_up": [],
        "_memory_context_rows": rows,
        **({"_one_brain_two_layer": True} if one_brain else {}),
    }


def _render(db, owner, parsed, *, strict_shadow=False):
    return render_oneshot_html(
        db,
        owner,
        parsed,
        base_url="https://dailynest.io",
        now=datetime(2026, 9, 15, 10, 0, 0),
        strict_shadow=strict_shadow,
    )


def _context_db_state(db, owner):
    with db._connection() as conn:
        return tuple(conn.execute(
            "SELECT count(*), coalesce(sum(revision), 0) "
            "FROM briefing_context_facts WHERE user_id=?", (owner,)
        ).fetchone()) + (conn.execute(
            "SELECT count(*) FROM briefing_context_parent_decisions "
            "WHERE user_id=?", (owner,)
        ).fetchone()[0],)


def _stable_render(value):
    value = re.sub(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        "<uuid>", value)
    return re.sub(r"([?&](?:t|d)=)[^&\" ]+", r"\1<token>", value)


def _no_context_fixture(*, one_brain, include_event_action=True):
    parsed = {
        "summary": "",
        "events": ([{
            "title": "Soccer practice", "date": "2026-09-15",
            "time": "4:00 PM", "child": "Jack", "location": "Field",
            "description": "Practice", "gmail_id": "fixture-event",
        }] if include_event_action else []),
        "action_items": ([{
            "task": "Pack cleats", "deadline": "2026-09-15",
            "child": "Jack", "gmail_id": "fixture-action",
        }] if include_event_action else []),
        "schedule_changes": [],
        "items_to_bring": [],
        "coming_up": [],
    }
    if one_brain:
        parsed["_one_brain_two_layer"] = True
    return parsed


class _ReadOnlyCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _ReadOnlyConnection:
    _READ_ONLY_PRAGMAS = frozenset({
        "foreign_key_list", "index_info", "index_list", "table_info",
        "table_xinfo",
    })
    _WRITE_ACTIONS = frozenset(
        getattr(sqlite3, name) for name in (
            "SQLITE_INSERT", "SQLITE_UPDATE", "SQLITE_DELETE",
            "SQLITE_CREATE_INDEX", "SQLITE_CREATE_TABLE",
            "SQLITE_CREATE_TEMP_INDEX", "SQLITE_CREATE_TEMP_TABLE",
            "SQLITE_CREATE_TEMP_TRIGGER", "SQLITE_CREATE_TEMP_VIEW",
            "SQLITE_CREATE_TRIGGER", "SQLITE_CREATE_VIEW",
            "SQLITE_DROP_INDEX", "SQLITE_DROP_TABLE",
            "SQLITE_DROP_TEMP_INDEX", "SQLITE_DROP_TEMP_TABLE",
            "SQLITE_DROP_TEMP_TRIGGER", "SQLITE_DROP_TEMP_VIEW",
            "SQLITE_DROP_TRIGGER", "SQLITE_DROP_VIEW", "SQLITE_ALTER_TABLE",
            "SQLITE_REINDEX", "SQLITE_ANALYZE", "SQLITE_ATTACH",
            "SQLITE_DETACH", "SQLITE_PRAGMA", "SQLITE_VACUUM",
        ) if hasattr(sqlite3, name))

    def __init__(self, connection, attempts):
        self._connection = connection
        self._attempts = attempts
        self._connection.set_authorizer(self._authorize)

    def _authorize(self, action, arg1, arg2, database_name, source):
        if (action == getattr(sqlite3, "SQLITE_PRAGMA", -1)
                and str(arg1 or "").lower() in self._READ_ONLY_PRAGMAS):
            return sqlite3.SQLITE_OK
        if action in self._WRITE_ACTIONS:
            self._attempts.append({
                "action": action,
                "arg1": arg1,
                "arg2": arg2,
                "database": database_name,
                "source": source,
            })
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def execute(self, sql, *args):
        return self._connection.execute(sql, *args)

    def executemany(self, sql, *args):
        return self._connection.executemany(sql, *args)

    def cursor(self, *args, **kwargs):
        return _ReadOnlyCursor(self._connection.cursor(*args, **kwargs))

    def executescript(self, script):
        return self._connection.executescript(script)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def test_public_one_brain_dispatch_renders_bound_contexts_in_writer_order(temp_db):
    owner = temp_db.create_user("normal-context@example.com", "normal-context-google")
    _context(temp_db, owner, "ctx-first", "mail-first", "Maya may pick up Jack.")
    _context(temp_db, owner, "ctx-second", "mail-second", "Maya may pick up Jack.")
    facts = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"]
    by_id = {fact["item_id"]: fact for fact in facts if fact["kind"] == "context"}
    state_before = _context_db_state(temp_db, owner)

    html, text, _ = _render(temp_db, owner, _parsed([
        _row(by_id["ctx-first"], "Today"),
        _row(by_id["ctx-second"], "Later"),
    ]))

    assert html.count('data-dn-context-id="ctx-first"') == 1
    assert html.count('data-dn-context-id="ctx-second"') == 1
    assert html.index("ctx-first") < html.index("ctx-second")
    assert text.count("Pickup policy") == 2
    assert "See email" in html and "Hide" in html
    assert "See email: https://dailynest.io/email/" in text
    assert "Hide: https://dailynest.io/briefing/context/" in text
    assert "+Calendar" not in html + text
    assert "Did it" not in html + text
    assert _context_db_state(temp_db, owner) == state_before


def test_public_legacy_dispatch_renders_explicit_context_without_event_layout_change(temp_db):
    owner = temp_db.create_user("normal-legacy-context@example.com", "normal-legacy-context-google")
    _context(temp_db, owner, "ctx-legacy", "mail-legacy", "Call the school office.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]

    html, text, _ = _render(temp_db, owner, _parsed(
        [_row(fact, "Tomorrow")], one_brain=False))

    assert 'data-dn-context-id="ctx-legacy"' in html
    assert "Pickup policy" in html and "Call the school office." in html
    assert "TOMORROW" in text
    assert "Pickup policy" in text and "Call the school office." in text
    assert "+Calendar" not in html + text
    assert "Did it" not in html + text


def test_bound_context_does_not_change_event_and_action_controls(temp_db):
    owner = temp_db.create_user("normal-controls-context@example.com", "normal-controls-context-google")
    _context(temp_db, owner, "ctx-controls", "mail-controls", "Keep this context.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    parsed = _parsed([_row(fact, "Today")])
    from oneshot_digest import persist_one_brain_letter
    persisted = persist_one_brain_letter(
        temp_db, owner, {
            "events": [{
                "title": "Soccer practice", "date": "2026-09-15",
                "time": "4:00 PM", "child": "Jack", "location": "Field",
                "description": "Practice", "gmail_id": "controls-mail",
            }],
            "action_items": [{
                "task": "Pack cleats", "deadline": "2026-09-15",
                "child": "Jack", "gmail_id": "controls-mail",
            }],
            "_one_brain_two_layer": True,
        },
        "https://dailynest.io",
    )
    parsed["events"] = persisted["events"]
    parsed["action_items"] = persisted["action_items"]

    html, text, _ = _render(temp_db, owner, parsed)

    assert "+Calendar" in html
    assert html.count("+Calendar") == 2
    assert html.index("+Calendar") < html.index("See email") < html.index("Hide")
    assert "Soccer practice" in text and "Pack cleats" in text
    context_html = html[html.index('data-dn-context-id="ctx-controls"'):]
    assert "Did it" not in context_html


def test_context_source_proof_failure_preserves_wording_but_only_disables_see_email(temp_db):
    owner = temp_db.create_user("normal-proof-context@example.com", "normal-proof-context-google")
    _context(temp_db, owner, "ctx-proof", "mail-proof", "Maya may pick up Jack.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(
        fact,
        "Today",
        fields={
            **fact["fields"],
            "description": "Maya may pick up Jill.",
        },
    )

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Maya may pick up Jill." in html + text
    assert 'aria-disabled="true"' in html
    assert 'href="https://dailynest.io/email/mail-proof?' not in html
    assert "/briefing/context/ctx-proof/hide?" in html


def test_mixed_source_context_proof_preserves_wording_and_disables_see_email(temp_db):
    owner = temp_db.create_user("normal-mixed-context@example.com", "normal-mixed-context-google")
    _context(temp_db, owner, "ctx-mixed", "mail-mixed", "Maya may pick up Jack.")
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT evidence_records_json FROM briefing_context_facts "
            "WHERE user_id=? AND context_id=?", (owner, "ctx-mixed"),
        ).fetchone()
        evidence = json.loads(row[0])
        evidence["description"]["source_email_id"] = "other-source"
        conn.execute(
            "UPDATE briefing_context_facts SET evidence_records_json=? "
            "WHERE user_id=? AND context_id=?",
            (json.dumps(evidence), owner, "ctx-mixed"),
        )
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]

    html, text, _ = _render(temp_db, owner, _parsed([_row(fact, "Today")]))

    assert "Maya may pick up Jack." in html + text
    assert 'href="https://dailynest.io/email/mail-mixed?' not in html
    assert 'aria-disabled="true"' in html
    assert "/briefing/context/ctx-mixed/hide?" in html


@pytest.mark.parametrize(
    "claim, value",
    [
        ("owner_id", "wrong-owner"),
        ("kind", "event"),
        ("memory_ref", "mem-wrong"),
        ("context_id", "ctx-wrong"),
    ],
)
def test_tampered_context_identity_keeps_readable_text_without_signed_controls(
        temp_db, claim, value):
    owner = temp_db.create_user("normal-tamper-context@example.com", "normal-tamper-context-google")
    _context(temp_db, owner, "ctx-tamper", "mail-tamper", "Keep this approved wording.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(fact, "Today", title="Approved wording survives", **{claim: value})

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Approved wording survives" in html + text
    assert "Keep this approved wording." in html + text
    assert 'aria-disabled="true"' in html
    assert "/briefing/context/ctx-tamper/hide?" not in html
    assert "/briefing/context/ctx-wrong/hide?" not in html


@pytest.mark.parametrize("revision", [False, 0.0, "0"])
def test_non_integer_context_revision_is_not_a_bound_row(temp_db, revision):
    owner = temp_db.create_user("normal-revision-context@example.com", "normal-revision-context-google")
    _context(temp_db, owner, "ctx-revision", "mail-revision", "Keep this readable.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(fact, "Today", revision=revision)

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Keep this readable." not in html + text
    assert 'data-dn-context-id="ctx-revision"' not in html
    assert "/briefing/context/ctx-revision/hide?" not in html
    assert "Hide: https://dailynest.io/briefing/context/" not in text


@pytest.mark.parametrize("missing", ["item_id", "memory_ref"])
def test_missing_bound_context_identity_keeps_wording_without_capability(
        temp_db, missing):
    owner = temp_db.create_user("normal-missing-context@example.com", "normal-missing-context-google")
    _context(temp_db, owner, "ctx-missing", "mail-missing", "Readable without capability.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(fact, "Today")
    prepared.pop(missing)

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Readable without capability." in html + text
    assert "/briefing/context/ctx-missing/hide?" not in html
    assert "Hide: https://dailynest.io/briefing/context/" not in text


def test_hidden_context_with_forged_memory_ref_is_not_resurrected(temp_db):
    owner = temp_db.create_user("normal-hidden-ref-context@example.com", "normal-hidden-ref-context-google")
    _context(temp_db, owner, "ctx-hidden-ref", "mail-hidden-ref", "Do not resurrect this.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    temp_db.hide_briefing_context(
        owner, "ctx-hidden-ref", decision_id="hide-hidden-ref",
        applied_at="2026-09-15 12:00:00")
    prepared = _row(fact, "Today", memory_ref="mem-forged")

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Do not resurrect this." not in html + text
    assert 'data-dn-context-id="ctx-hidden-ref"' not in html


def test_resolved_context_is_not_resurrected_from_prepared_row(temp_db):
    owner = temp_db.create_user(
        "normal-resolved-context@example.com",
        "normal-resolved-context-google")
    _context(temp_db, owner, "ctx-resolved", "mail-resolved",
             "Already resolved context.")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f["kind"] == "context")
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE briefing_context_facts SET lifecycle_status=? "
            "WHERE user_id=? AND context_id=?",
            ("resolved", owner, "ctx-resolved"))

    html, text, _ = _render(temp_db, owner, _parsed([_row(fact, "Today")]))

    assert "Already resolved context." not in html + text
    assert 'data-dn-context-id="ctx-resolved"' not in html


@pytest.mark.parametrize("state", ["hidden", "stale"])
@pytest.mark.parametrize("claim, value", [
    ("owner_id", "forged-owner"),
    ("memory_ref", "forged-ref"),
    ("kind", "event"),
])
def test_known_context_state_wins_over_forged_identity_claims(
        temp_db, state, claim, value):
    owner = temp_db.create_user(
        f"normal-matrix-{state}-{claim}@example.com",
        f"normal-matrix-{state}-{claim}-google")
    _context(temp_db, owner, "ctx-matrix", "mail-matrix", "Never resurrect this.")
    before = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    original = next(f for f in before["facts"] if f["kind"] == "context")
    if state == "hidden":
        temp_db.hide_briefing_context(
            owner, "ctx-matrix", decision_id="hide-matrix",
            applied_at="2026-09-15 12:00:00")
    else:
        source = _source("mail-matrix-new", owner, "Pickup policy: New wording.")
        source["source_timestamp"] = "2026-09-15 09:00:00"
        updated = temp_db.apply_memory_decisions(
            owner, before, [{
                "decision_key": "update-matrix", "action": "update",
                "kind": "context", "context_id": "ctx-matrix",
                "memory_ref": original["memory_ref"],
                "revision": original["revision"],
                "fields": {"context_type": "pickup_policy",
                            "description": "New wording."},
                "source_email_id": source["gmail_id"],
                "source_mailbox_user_id": owner,
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
            }], [source], "update-matrix",
            acceptance_time="2026-09-15 12:00:00")
        assert updated["applied"]
        assert updated["applied"][0]["revision"] > original["revision"]
    prepared = _row(original, "Today", **{claim: value})

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Never resurrect this." not in html + text
    assert 'data-dn-context-id="ctx-matrix"' not in html


@pytest.mark.parametrize("state", ["stale", "hidden", "undone"])
def test_prepared_context_is_not_resurrected_after_newer_parent_state(temp_db, state):
    owner = temp_db.create_user(f"normal-state-{state}@example.com", f"normal-state-{state}-google")
    _context(temp_db, owner, "ctx-state", "mail-state", "Original approved wording.")
    before = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    original = next(f for f in before["facts"] if f["kind"] == "context")
    prepared = _row(original, "Today")

    if state == "stale":
        source = _source("mail-state-new", owner, "Pickup policy: Updated approved wording.")
        source["source_timestamp"] = "2026-09-15 09:00:00"
        updated = temp_db.apply_memory_decisions(
            owner, before, [{
                "decision_key": "ctx-state-update",
                "action": "update",
                "kind": "context",
                "context_id": "ctx-state",
                "memory_ref": original["memory_ref"],
                "revision": original["revision"],
                "fields": {"context_type": "pickup_policy",
                            "description": "Updated approved wording."},
                "source_email_id": source["gmail_id"],
                "source_mailbox_user_id": owner,
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
            }],
            [source],
            "ctx-state-update",
            acceptance_time="2026-09-15 12:00:00",
        )
        assert updated["applied"]
        assert updated["applied"][0]["revision"] > original["revision"]
    elif state == "hidden":
        temp_db.hide_briefing_context(
            owner, "ctx-state", decision_id="hide-state",
            applied_at="2026-09-15 12:00:00")
    else:
        temp_db.hide_briefing_context(
            owner, "ctx-state", decision_id="hide-state",
            applied_at="2026-09-15 12:00:00")
        temp_db.undo_briefing_context_hide(
            owner, "ctx-state", "hide-state",
            applied_at="2026-09-15 13:00:00")

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Original approved wording." not in html + text
    assert 'data-dn-context-id="ctx-state"' not in html


@pytest.mark.parametrize("one_brain", [True, False])
@pytest.mark.parametrize("include_event_action", [False, True])
def test_no_context_key_keeps_existing_public_render_shape(
        temp_db, one_brain, include_event_action):
    owner = temp_db.create_user(
        f"normal-empty-context-{one_brain}-{include_event_action}@example.com",
        f"normal-empty-context-{one_brain}-{include_event_action}-google")
    parsed = _no_context_fixture(
        one_brain=one_brain, include_event_action=include_event_action)

    baseline_html, baseline_text, baseline_subject = _render(
        temp_db, owner, copy.deepcopy(parsed))
    with_context_key_html, with_context_key_text, with_context_key_subject = _render(
        temp_db, owner, {**parsed, "_memory_context_rows": []})

    assert _stable_render(baseline_html) == _stable_render(with_context_key_html)
    assert _stable_render(baseline_text) == _stable_render(with_context_key_text)
    assert baseline_subject == with_context_key_subject
    assert "data-dn-context-id" not in baseline_html
    assert "memory_context" not in baseline_html + baseline_text


@pytest.mark.parametrize("one_brain", [True, False])
def test_strict_shadow_context_never_mints_mutation_hide_url(
        temp_db, one_brain):
    owner = temp_db.create_user(
        f"normal-strict-shadow-{one_brain}@example.com",
        f"normal-strict-shadow-{one_brain}-google")
    _context(temp_db, owner, "ctx-strict-shadow", "mail-strict-shadow",
             "Readable shadow wording.")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f["kind"] == "context")

    html, text, _ = _render(
        temp_db, owner, _parsed([_row(fact, "Today")], one_brain=one_brain),
        strict_shadow=True)

    assert "Readable shadow wording." in html + text
    assert "/email/mail-strict-shadow?" in html + text
    assert "/briefing/context/ctx-strict-shadow/hide?" not in html + text
    assert 'aria-disabled="true"' in html
    assert "Hide (unavailable)" in text


def test_public_context_render_is_sql_read_only_and_transport_free(
        temp_db, monkeypatch):
    owner = temp_db.create_user(
        "normal-read-only-context@example.com",
        "normal-read-only-context-google")
    _context(temp_db, owner, "ctx-read-only", "mail-read-only",
             "Read-only context wording.")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f["kind"] == "context")
    state_before = _context_db_state(temp_db, owner)
    db_bytes_before = Path(temp_db.db_path).read_bytes()
    original_connection = temp_db._connection
    sqlite_attempts = []

    @contextmanager
    def read_only_connection():
        with original_connection() as connection:
            yield _ReadOnlyConnection(connection, sqlite_attempts)

    monkeypatch.setattr(temp_db, "_connection", read_only_connection)

    transport_attempts = []

    class TransportBlocked(RuntimeError):
        pass

    def deny_transport(name):
        def blocked(*args, **kwargs):
            transport_attempts.append(name)
            raise TransportBlocked(name)
        return blocked

    monkeypatch.setattr(socket, "create_connection",
                        deny_transport("socket.create_connection"))
    monkeypatch.setattr(socket.socket, "connect",
                        deny_transport("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex",
                        deny_transport("socket.socket.connect_ex"))
    monkeypatch.setattr(socket.socket, "sendto",
                        deny_transport("socket.socket.sendto"))
    monkeypatch.setattr(socket.socket, "send",
                        deny_transport("socket.socket.send"))
    monkeypatch.setattr(socket.socket, "sendall",
                        deny_transport("socket.socket.sendall"))
    monkeypatch.setattr(urllib.request, "urlopen",
                        deny_transport("urllib.request.urlopen"))
    try:
        import requests
    except ImportError:
        requests = None
    if requests is not None:
        monkeypatch.setattr(
            requests.sessions.Session, "request",
            deny_transport("requests.sessions.Session.request"))

    html, text, _ = _render(
        temp_db, owner, _parsed([_row(fact, "Today")]))

    assert "Read-only context wording." in html + text
    assert sqlite_attempts == []
    assert transport_attempts == []
    assert _context_db_state(temp_db, owner) == state_before
    assert Path(temp_db.db_path).read_bytes() == db_bytes_before
