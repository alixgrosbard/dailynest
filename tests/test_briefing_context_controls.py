import re
import uuid
import os

import pytest

from briefing_memory import apply_memory_decisions


def _source(source_id="context-mail", stamp="2026-09-12 09:00:00", mailbox="mailbox-a"):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": "Pickup policy: Aunt Maya may pick up Jack after school.",
    }


def _create_context(db, owner, context_id="ctx-pickup"):
    source = _source(mailbox=owner)
    db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [{
            "decision_key": context_id,
            "action": "create",
            "kind": "context",
            "context_id": context_id,
            "revision": 0,
            "fields": {"context_type": "pickup_policy",
                       "description": "Aunt Maya may pick up Jack after school."},
            "source_email_id": "context-mail",
            "source_mailbox_user_id": owner,
            "source_timestamp": "2026-09-12 09:00:00",
            "evidence_quote": "Pickup policy: Aunt Maya may pick up Jack after school.",
        }], [source], "context-build", acceptance_time="2026-09-14 03:00:00")


def test_context_hide_undo_is_exact_and_idempotent(temp_db):
    owner = temp_db.create_user("context-controls@example.com", "context-controls-google")
    _create_context(temp_db, owner)

    hidden = temp_db.hide_briefing_context(
        owner, "ctx-pickup", decision_id="hide-one",
        applied_at="2026-09-15 03:00:00")
    assert hidden["applied"][0]["applied_revision"] == 1
    assert hidden["applied"][0]["decision_id"] == "hide-one"
    repeated = temp_db.hide_briefing_context(
        owner, "ctx-pickup", decision_id="hide-one",
        applied_at="2026-09-15 03:01:00")
    assert repeated["reused"][0]["decision_id"] == "hide-one"
    assert temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "hidden"

    undone = temp_db.undo_briefing_context_hide(
        owner, "ctx-pickup", "hide-one", applied_at="2026-09-15 04:00:00")
    assert undone["applied"][0]["applied_revision"] == 2
    repeated_undo = temp_db.undo_briefing_context_hide(
        owner, "ctx-pickup", "hide-one", applied_at="2026-09-15 04:01:00")
    assert repeated_undo["reused"][0]["decision_id"] == "hide-one"
    assert temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "active"


def test_repeated_undo_reuses_canonical_undo_receipt(temp_db):
    owner = temp_db.create_user("context-undo-receipt@example.com", "context-undo-receipt-google")
    _create_context(temp_db, owner)
    temp_db.hide_briefing_context(owner, "ctx-pickup", decision_id="undo-receipt",
                                  applied_at="2026-09-15 03:00:00")
    first = temp_db.undo_briefing_context_hide(
        owner, "ctx-pickup", "undo-receipt", applied_at="2026-09-15 04:00:00")
    again = temp_db.undo_briefing_context_hide(
        owner, "ctx-pickup", "undo-receipt", applied_at="2026-09-15 05:00:00")
    assert {k: v for k, v in first["applied"][0].items() if k != "outcome"} == {
        k: v for k, v in again["reused"][0].items() if k != "outcome"}
    assert again["reused"][0]["applied_at"] == "2026-09-15 04:00:00"
    assert again["reused"][0]["applied_revision"] == 2
    assert again["reused"][0]["prior_lifecycle_status"] == "hidden"
    assert again["reused"][0]["applied_lifecycle_status"] == "active"


def test_distinct_active_hide_links_reuse_current_receipt(temp_db):
    owner = temp_db.create_user("context-hide-links@example.com", "context-hide-links-google")
    _create_context(temp_db, owner)
    first = temp_db.hide_briefing_context(owner, "ctx-pickup", decision_id="first-link",
                                          applied_at="2026-09-15 03:00:00")
    second = temp_db.hide_briefing_context(owner, "ctx-pickup", decision_id="second-link",
                                           applied_at="2026-09-15 03:01:00")
    assert {k: v for k, v in first["applied"][0].items() if k != "outcome"} == {
        k: v for k, v in second["reused"][0].items() if k != "outcome"}
    assert second["reused"][0]["decision_id"] == "first-link"
    with temp_db._connection() as conn:
        assert conn.execute(
            "SELECT count(*) FROM briefing_context_parent_decisions "
            "WHERE user_id=? AND context_id=?", (owner, "ctx-pickup")).fetchone()[0] == 1


def test_context_hide_is_owner_bound_and_old_undo_cannot_reverse_new_hide(temp_db):
    owner = temp_db.create_user("context-owner@example.com", "context-owner-google")
    other = temp_db.create_user("context-other@example.com", "context-other-google")
    _create_context(temp_db, owner)
    wrong_owner = temp_db.hide_briefing_context(
        other, "ctx-pickup", decision_id="foreign-hide",
        applied_at="2026-09-15 03:00:00")
    assert wrong_owner["rejected"][0]["reason"] == "context_not_found"

    temp_db.hide_briefing_context(owner, "ctx-pickup", decision_id="hide-old",
                                  applied_at="2026-09-15 03:00:00")
    temp_db.undo_briefing_context_hide(owner, "ctx-pickup", "hide-old",
                                       applied_at="2026-09-15 04:00:00")
    temp_db.hide_briefing_context(owner, "ctx-pickup", decision_id="hide-new",
                                  applied_at="2026-09-15 05:00:00")
    stale = temp_db.undo_briefing_context_hide(owner, "ctx-pickup", "hide-old",
                                               applied_at="2026-09-15 06:00:00")
    assert stale["rejected"][0]["reason"] == "stale_hide"
    assert temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "hidden"


def test_context_parent_decision_is_projected_without_legacy_event_action_dispatch(temp_db):
    owner = temp_db.create_user("context-projection@example.com", "context-projection-google")
    _create_context(temp_db, owner)
    temp_db.hide_briefing_context(owner, "ctx-pickup", decision_id="hide-projection",
                                  applied_at="2026-09-15 03:00:00")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    assert fact["kind"] == "context"
    assert fact["parent_decision"][0]["item_kind"] == "context"
    assert fact["parent_decision"][0]["decision_id"] == "hide-projection"


def test_context_signed_tokens_bind_kind_owner_item_operation_and_decision():
    from digest_sender import (
        signed_context_hide_url, signed_context_undo_url,
        verify_context_hide_token, verify_context_undo_token,
    )

    hide = signed_context_hide_url("https://dailynest.io", "owner", "ctx", "hide-id")
    undo = signed_context_undo_url("https://dailynest.io", "owner", "ctx", "hide-id")
    assert re.search(r"/briefing/context/ctx/hide\?", hide)
    assert verify_context_hide_token("owner", "ctx", "hide-id", hide.split("t=", 1)[1])
    assert verify_context_undo_token("owner", "ctx", "hide-id", undo.split("t=", 1)[1])
    assert not verify_context_undo_token("owner", "ctx", "other-hide", undo.split("t=", 1)[1])
    assert not verify_context_hide_token("owner", "ctx", "hide-id", undo.split("t=", 1)[1])


def test_private_context_renderer_has_source_and_hide_but_no_calendar_or_did_it(temp_db):
    owner = temp_db.create_user("context-render@example.com", "context-render-google")
    _create_context(temp_db, owner)
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    from digest_sender import DigestSender
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    rendered = sender._v2_render_context_row(fact)
    assert "Aunt Maya may pick up Jack" in rendered
    assert "See email" in rendered
    assert "Hide" in rendered
    assert "+Calendar" not in rendered
    assert "Did it" not in rendered


def test_context_renderer_uses_owned_source_only_and_preserves_all_fields(temp_db):
    owner = temp_db.create_user("context-render-proof@example.com", "context-render-proof-google")
    source = _source(source_id="context-proof-mail", mailbox=owner)
    quote = ("Pickup policy. Instructions: call school. Policy: Maya may pick up. "
             "Contact: 555-0100.")
    source["body"] = quote
    temp_db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [{
            "decision_key": "ctx-proof", "action": "create", "kind": "context",
            "context_id": "ctx-proof", "revision": 0,
            "fields": {"title": "Pickup policy", "description": "Maya may pick up.",
                       "instructions": "Call school.", "policy": "Maya may pick up.",
                       "contact": "555-0100"},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": owner,
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": quote,
        }], [source], "ctx-proof-build", acceptance_time="2026-09-14 03:00:00")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    from digest_sender import DigestSender
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    rendered = sender._v2_render_context_row(fact)
    assert all(value in rendered for value in (
        "Maya may pick up.", "Call school.", "555-0100"))
    assert 'href="https://dailynest.io/email/context-proof-mail?' in rendered


def test_context_renderer_disables_mixed_or_unavailable_source_proof(temp_db):
    owner = temp_db.create_user("context-render-mixed@example.com", "context-render-mixed-google")
    _create_context(temp_db, owner, "ctx-mixed")
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT evidence_records_json FROM briefing_context_facts "
            "WHERE user_id=? AND context_id=?", (owner, "ctx-mixed")).fetchone()
        import json
        evidence = json.loads(row[0])
        evidence["description"]["evidence_status"] = "unavailable"
        conn.execute(
            "UPDATE briefing_context_facts SET evidence_records_json=? "
            "WHERE user_id=? AND context_id=?",
            (json.dumps(evidence), owner, "ctx-mixed"))
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    from digest_sender import DigestSender
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    rendered = sender._v2_render_context_row(fact)
    assert 'aria-disabled="true"' in rendered
    assert 'href="https://dailynest.io/email/' not in rendered


def test_context_renderer_resolves_accepted_name_proof_key(temp_db):
    owner = temp_db.create_user("context-render-name@example.com", "context-render-name-google")
    source = _source(source_id="context-name-mail", mailbox=owner)
    source["body"] = "Family pickup note. Aunt Maya may pick up Jack after school."
    temp_db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [{
            "decision_key": "ctx-name", "action": "create", "kind": "context",
            "context_id": "ctx-name", "revision": 0,
            "fields": {"name": "Family pickup note",
                       "instructions": "Aunt Maya may pick up Jack after school."},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": owner,
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
        }], [source], "ctx-name-build", acceptance_time="2026-09-14 03:00:00")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)._v2_render_context_row(fact)
    assert 'href="https://dailynest.io/email/context-name-mail?' in rendered


def test_context_renderer_uses_authorized_co_parent_source_mailbox(temp_db):
    owner = temp_db.create_user("context-render-primary@example.com", "context-render-primary-google")
    partner = temp_db.create_user("context-render-partner@example.com", "context-render-partner-google")
    household = temp_db.get_user(owner)["household_id"]
    temp_db.update_user(partner, household_id=household, role="partner")
    source = _source("context-coparent-mail", mailbox=partner)
    temp_db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [{
            "decision_key": "ctx-coparent", "action": "create", "kind": "context",
            "context_id": "ctx-coparent", "revision": 0,
            "fields": {"description": "Aunt Maya may pick up Jack after school."},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": partner,
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
        }], [source], "ctx-coparent-build", acceptance_time="2026-09-14 03:00:00")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)._v2_render_context_row(fact)
    assert 'href="https://dailynest.io/email/context-coparent-mail?u=' + partner in rendered


def test_context_renderer_keeps_old_field_proof_after_metadata_only_source_update(
        temp_db):
    owner = temp_db.create_user("context-render-metadata@example.com",
                                "context-render-metadata-google")
    old = _source("context-metadata-old", mailbox=owner,
                  stamp="2026-09-12 09:00:00")
    old["body"] = "Pickup policy: Aunt Maya may pick up Jack after school."
    create = {
        "decision_key": "ctx-metadata", "action": "create", "kind": "context",
        "context_id": "ctx-metadata", "revision": 0,
        "fields": {"title": "Pickup policy",
                    "description": "Aunt Maya may pick up Jack after school."},
        "source_email_id": old["gmail_id"],
        "source_mailbox_user_id": owner,
        "source_timestamp": old["source_timestamp"],
        "evidence_quote": old["body"],
    }
    temp_db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}},
        [create], [old], "ctx-metadata-create",
        acceptance_time="2026-09-14 03:00:00")
    before = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    fact = next(f for f in before["facts"] if f["kind"] == "context")
    newer = _source("context-metadata-new", mailbox=owner,
                    stamp="2026-09-15 12:00:00")
    newer["body"] = "Pickup policy metadata refreshed."
    metadata_update = {
        "decision_key": "ctx-metadata-update", "action": "update", "kind": "context",
        "context_id": "ctx-metadata", "memory_ref": fact["memory_ref"],
        "revision": fact["revision"], "fields": {"context_type": "pickup_policy"},
        "source_email_id": newer["gmail_id"],
        "source_mailbox_user_id": owner,
        "source_timestamp": newer["source_timestamp"],
        "evidence_quote": newer["body"],
    }
    updated = temp_db.apply_memory_decisions(
        owner, before, [metadata_update], [newer], "ctx-metadata-update",
        acceptance_time="2026-09-15 12:01:00")
    assert updated["applied"][0]["revision"] == 1

    current = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f["kind"] == "context")
    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db,
                            user_id=owner)._v2_render_context_row(current)
    assert "Aunt Maya may pick up Jack after school." in rendered
    assert 'href="https://dailynest.io/email/context-metadata-old?' in rendered
    assert "context-metadata-new" not in rendered


def test_context_source_link_survives_same_id_action_collision(temp_db):
    owner = temp_db.create_user("context-render-collision@example.com", "context-render-collision-google")
    _create_context(temp_db, owner, "same-literal-id")
    temp_db.add_action_item("same-literal-id", "Unrelated action", user_id=owner)
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"]
                if f.get("kind") == "context")
    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)._v2_render_context_row(fact)
    assert 'href="https://dailynest.io/email/context-mail?' in rendered


def test_context_renderer_preserves_approved_content_when_identity_missing(temp_db):
    owner = temp_db.create_user("context-render-approved@example.com", "context-render-approved-google")
    _create_context(temp_db, owner, "ctx-approved")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"]
                if f.get("kind") == "context")
    approved = dict(fact)
    approved["item_id"] = "missing-context"
    approved["title"] = "Approved note wording"
    approved["child"] = "Jack"
    approved["fields"] = dict(fact["fields"], instructions="Call the school office.", child="Jack")
    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)._v2_render_context_row(approved)
    assert "Approved note wording" in rendered
    assert "Aunt Maya may pick up Jack after school." in rendered
    assert "Call the school office." in rendered
    assert 'aria-disabled="true"' in rendered
    assert "briefing/context/missing-context/hide" not in rendered


@pytest.mark.parametrize("identity_key,identity_value", [
    ("owner_id", "another-owner"),
    ("memory_ref", "mem_not-this-context"),
    ("item_kind", "event"),
])
def test_context_renderer_disables_capabilities_for_explicit_conflicting_identity(
        temp_db, identity_key, identity_value):
    owner = temp_db.create_user("context-render-conflict@example.com",
                                "context-render-conflict-google")
    _create_context(temp_db, owner, "ctx-conflicting-identity")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f.get("kind") == "context")
    supplied = dict(fact)
    supplied[identity_key] = identity_value
    supplied["title"] = "Approved wording survives"
    supplied["fields"] = dict(fact["fields"],
                               instructions="Keep these instructions visible.")

    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db,
                            user_id=owner)._v2_render_context_row(supplied)

    assert "Approved wording survives" in rendered
    assert "Keep these instructions visible." in rendered
    assert 'aria-disabled="true"' in rendered
    assert "briefing/context/ctx-conflicting-identity/hide" not in rendered


def test_context_renderer_keeps_prose_when_explicit_kind_conflicts(temp_db):
    owner = temp_db.create_user("context-render-kind-conflict@example.com",
                                "context-render-kind-conflict-google")
    _create_context(temp_db, owner, "ctx-kind-conflict")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f.get("kind") == "context")
    supplied = dict(fact, kind="event", title="Approved despite kind conflict")
    supplied["fields"] = dict(fact["fields"],
                               instructions="Keep this approved instruction.")

    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db,
                            user_id=owner)._v2_render_context_row(supplied)

    assert "Approved despite kind conflict" in rendered
    assert "Keep this approved instruction." in rendered
    assert 'aria-disabled="true"' in rendered
    assert "briefing/context/ctx-kind-conflict/hide" not in rendered


def test_context_renderer_preserves_content_when_item_identity_is_missing(temp_db):
    owner = temp_db.create_user("context-render-no-id@example.com",
                                "context-render-no-id-google")
    _create_context(temp_db, owner, "ctx-no-id")
    fact = next(f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f.get("kind") == "context")
    supplied = dict(fact)
    supplied.pop("item_id", None)
    supplied.pop("memory_ref", None)
    supplied["title"] = "Readable without identity"
    supplied["fields"] = dict(fact["fields"],
                               instructions="Do not drop the approved note.")

    from digest_sender import DigestSender
    rendered = DigestSender(None, "https://dailynest.io", temp_db,
                            user_id=owner)._v2_render_context_row(supplied)

    assert "Readable without identity" in rendered
    assert "Do not drop the approved note." in rendered
    assert 'aria-disabled="true"' in rendered
    assert "briefing/context/" not in rendered


def test_context_route_get_is_read_only_and_post_is_signed_mutation(app, client):
    from database import Database
    from digest_sender import signed_context_hide_url, signed_context_undo_url

    db = Database()
    owner = db.create_user("context-route@example.com", "context-route-google")
    _create_context(db, owner)
    hide_url = signed_context_hide_url("http://localhost", owner,
                                      "ctx-pickup", "route-hide")
    path = hide_url.replace("http://localhost", "")
    assert client.get(path).status_code == 200
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "active"
    assert client.post(path).status_code == 200
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "hidden"

    undo_url = signed_context_undo_url("http://localhost", owner,
                                       "ctx-pickup", "route-hide")
    undo_path = undo_url.replace("http://localhost", "")
    assert client.get(undo_path).status_code == 200
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "hidden"
    assert client.post(undo_path).status_code == 200
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["status"] == "active"


def test_context_route_rejects_cross_owner_kind_and_invalid_tokens(app, client):
    from database import Database
    from digest_sender import signed_context_hide_url, signed_dismiss_url

    db = Database()
    owner = db.create_user("context-route-owner@example.com", "context-route-owner-google")
    other = db.create_user("context-route-other@example.com", "context-route-other-google")
    _create_context(db, owner, "route-context")
    path = signed_context_hide_url("http://localhost", owner, "route-context", "route-id").replace(
        "http://localhost", "")
    assert client.get(path.replace(f"u={owner}", f"u={other}")).status_code == 404
    assert client.get(path.replace("route-context", "missing-context")).status_code == 404
    event_token = signed_dismiss_url("http://localhost", owner, "route-context")
    assert client.get(path.split("?", 1)[0] + "?" + event_token.split("?", 1)[1]).status_code == 404
    assert client.get(path.rsplit("t=", 1)[0] + "t=%E2%98%83").status_code == 404
    assert client.post(path).status_code == 200
    assert client.post(path).status_code == 200


@pytest.fixture(params=(
    "sqlite",
    pytest.param("postgres", marks=pytest.mark.skipif(
        not os.environ.get("DAILYNEST_MEMORY_PG_ADMIN_DSN"),
        reason="set DAILYNEST_MEMORY_PG_ADMIN_DSN for real route cases")),
))
def route_memory_db(request, app, tmp_path, monkeypatch):
    """Run the signed context Flask routes against each real backend."""
    from database import Database
    if request.param == "sqlite":
        db = Database()
        yield db
        return

    from alembic import command
    from alembic.config import Config
    from database_pg import PostgresDatabase, _POOLS
    from tests.test_briefing_memory_persistence import (
        _REPO_ROOT, _drop_postgres_case, _fresh_postgres_case)

    name, dsn = _fresh_postgres_case()
    try:
        config = Config(os.path.join(_REPO_ROOT, "alembic.ini"))
        config.set_main_option("sqlalchemy.url", dsn)
        command.upgrade(config, "head")
        db = PostgresDatabase(dsn=dsn)
        import web_server
        monkeypatch.setattr(web_server, "Database", lambda: db)
        yield db
    finally:
        pool = _POOLS.pop(dsn, None)
        if pool is not None:
            pool.closeall()
        _drop_postgres_case(name)


def test_signed_context_routes_are_real_backend_scoped_and_idempotent(
        app, route_memory_db, monkeypatch):
    from digest_sender import (
        signed_context_hide_url, signed_context_undo_url,
        signed_dismiss_url)
    db = route_memory_db
    owner = db.create_user("route-real-owner@example.com", "route-real-owner-google")
    other = db.create_user("route-real-other@example.com", "route-real-other-google")
    _create_context(db, owner, "route-real-context")
    db.add_action_item("route-real-context", "Unrelated action", user_id=owner)
    action_before = db.get_action_item("route-real-context")
    def forbidden_generic_mutation(*args, **kwargs):
        raise AssertionError("context route dispatched to generic item mutation")
    for method in ("dismiss_event", "unhide_event", "mark_event_hidden",
                   "dismiss_action_item", "undismiss_action_item",
                   "mark_action_hidden"):
        if hasattr(type(db), method):
            monkeypatch.setattr(type(db), method, forbidden_generic_mutation)
    client = app.test_client()

    hide_one = signed_context_hide_url(
        "http://localhost", owner, "route-real-context", "route-real-hide-one")
    hide_one_path = hide_one.replace("http://localhost", "")
    assert client.get(hide_one_path).status_code == 200
    context = lambda: next(f for f in db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f.get("kind") == "context")
    assert context()["status"] == "active"
    assert client.post(hide_one_path).status_code == 200
    assert client.post(hide_one_path).status_code == 200

    undo_one = signed_context_undo_url(
        "http://localhost", owner, "route-real-context", "route-real-hide-one")
    undo_one_path = undo_one.replace("http://localhost", "")
    assert client.get(undo_one_path).status_code == 200
    assert context()["status"] == "hidden"
    assert client.post(undo_one_path).status_code == 200

    hide_two = signed_context_hide_url(
        "http://localhost", owner, "route-real-context", "route-real-hide-two")
    hide_two_path = hide_two.replace("http://localhost", "")
    assert client.post(hide_two_path).status_code == 200
    assert client.post(undo_one_path).status_code == 404
    assert context()["status"] == "hidden"

    assert client.get(hide_two_path.replace(f"u={owner}", f"u={other}")).status_code == 404
    event_token = signed_dismiss_url("http://localhost", owner, "route-real-context")
    assert client.get(hide_two_path.split("?", 1)[0] + "?" +
                      event_token.split("?", 1)[1]).status_code == 404
    assert client.get(hide_two_path.rsplit("t=", 1)[0] + "t=%E2%98%83").status_code == 404
    assert db.get_action_item("route-real-context") == action_before


def test_context_parent_failure_rolls_back_caller_transaction(temp_db, monkeypatch):
    owner = temp_db.create_user("context-tx@example.com", "context-tx-google")
    _create_context(temp_db, owner)
    import briefing_memory
    connection = temp_db._get_connection()
    try:
        connection.execute("INSERT INTO pending_events (event_id,user_id,title,start_time) VALUES (?,?,?,?)",
                           ("unrelated", owner, "Unrelated", "2026-09-20"))
        original = briefing_memory._execute

        def fail_audit(conn, sql, params=()):
            if "INSERT INTO briefing_context_parent_decisions" in sql:
                raise RuntimeError("audit write failed")
            return original(conn, sql, params)

        monkeypatch.setattr(briefing_memory, "_execute", fail_audit)
        with pytest.raises(RuntimeError, match="audit write failed"):
            briefing_memory.hide_briefing_context(
                connection, owner, "ctx-pickup", decision_id="tx-hide",
                applied_at="2026-09-15 03:00:00")
        connection.commit()
        assert connection.execute(
            "SELECT lifecycle_status,revision FROM briefing_context_facts WHERE user_id=? AND context_id=?",
            (owner, "ctx-pickup")).fetchone() == ("active", 0)
        assert connection.execute(
            "SELECT title FROM pending_events WHERE event_id=?", ("unrelated",)).fetchone()[0] == "Unrelated"
    finally:
        connection.close()


def test_context_signatures_are_delimiter_safe():
    from digest_sender import signed_context_hide_url, verify_context_hide_token
    first = signed_context_hide_url("https://dailynest.io", "a", "b:c", "d")
    second = signed_context_hide_url("https://dailynest.io", "a:b", "c", "d")
    first_token = first.split("t=", 1)[1]
    second_token = second.split("t=", 1)[1]
    assert first_token != second_token
    assert verify_context_hide_token("a", "b:c", "d", first_token)
    assert not verify_context_hide_token("a:b", "c", "d", first_token)


def test_dual_write_mirrors_only_primary_context_parent_receipts(tmp_path, monkeypatch):
    from database import Database
    from dual_write import DualWriteDatabase

    primary = Database(db_path=str(tmp_path / "primary.db"))
    secondary = Database(db_path=str(tmp_path / "secondary.db"))
    owner = "mirror-context-owner"
    for db in (primary, secondary):
        with db._connection() as conn:
            conn.execute("INSERT INTO users (id,email,google_id) VALUES (?,?,?)",
                         (owner, owner + "@example.com", owner + "-google"))
    _create_context(primary, owner)
    _create_context(secondary, owner)
    monkeypatch.setenv("DUAL_WRITE_ENABLED", "1")
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    first = wrapper.hide_briefing_context(owner, "ctx-pickup",
                                          decision_id="mirror-hide",
                                          applied_at="2026-09-15 03:00:00")
    assert first["applied"]
    assert not wrapper.divergences
    repeated = wrapper.hide_briefing_context(owner, "ctx-pickup",
                                             decision_id="mirror-hide",
                                             applied_at="2026-09-15 03:01:00")
    assert repeated["reused"]
    assert not wrapper.divergences
    undone = wrapper.undo_briefing_context_hide(
        owner, "ctx-pickup", "mirror-hide", applied_at="2026-09-15 04:00:00")
    assert undone["applied"]
    assert not wrapper.divergences
    with secondary._connection() as conn:
        row = conn.execute(
            "SELECT lifecycle_status,revision FROM briefing_context_facts "
            "WHERE user_id=? AND context_id=?", (owner, "ctx-pickup")).fetchone()
        assert row == ("active", 2)


def test_dual_write_primary_rejection_does_not_call_secondary(tmp_path, monkeypatch):
    from database import Database
    from dual_write import DualWriteDatabase

    primary = Database(db_path=str(tmp_path / "primary-reject.db"))
    calls = []

    class Secondary:
        def hide_briefing_context(self, *args, **kwargs):
            calls.append((args, kwargs))

    owner = primary.create_user("mirror-reject@example.com", "mirror-reject-google")
    monkeypatch.setenv("DUAL_WRITE_ENABLED", "1")
    wrapper = DualWriteDatabase(primary, secondary_factory=Secondary)
    result = wrapper.hide_briefing_context(owner, "missing-context",
                                           decision_id="reject-hide",
                                           applied_at="2026-09-15 03:00:00")
    assert result["rejected"]
    assert calls == []
