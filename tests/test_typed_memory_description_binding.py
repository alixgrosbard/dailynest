import copy

import oneshot_digest as od


def _case(kind, *, description=None, receipt_description=None):
    item_id = f"synthetic-{kind}-1"
    ref = f"mem-{kind}-1"
    fact = {
        "kind": kind,
        "item_id": item_id,
        "memory_ref": ref,
        "revision": 2,
        "title": "Synthetic remembered item",
        "date": "2026-10-04",
        "time": "6:00 PM",
        "fields": {},
        "source": {},
    }
    if description is not None:
        fact["fields"]["description"] = description
    if receipt_description is not None:
        fact["source"]["stored_receipt"] = {
            "description": receipt_description,
        }
    row = {
        "source_kind": "memory",
        "_memory_ref": ref,
        "_state_item_id": item_id,
        "_memory_revision": 2,
        "description": "UNTRUSTED GENERATED DESCRIPTION",
    }
    if kind == "event":
        row.update({"title": "Synthetic remembered item", "date": "2026-10-04"})
        parsed = {"events": [row], "action_items": []}
    else:
        row.update({"task": "Synthetic remembered item", "deadline": "2026-10-04"})
        parsed = {"events": [], "action_items": [row]}
    return parsed, {"facts": [fact]}


def test_memory_binding_clears_untrusted_description_for_events_and_actions():
    for kind, key in (("event", "events"), ("action", "action_items")):
        parsed, snapshot = _case(kind)
        od._bind_typed_memory_rows(parsed, snapshot)
        assert "description" not in parsed[key][0]


def test_memory_binding_restores_description_only_from_trusted_storage():
    for kind, key in (("event", "events"), ("action", "action_items")):
        for field, expected in (
            ("fact", "VERIFIED FACT DESCRIPTION"),
            ("receipt", "VERIFIED RECEIPT DESCRIPTION"),
        ):
            parsed, snapshot = _case(
                kind,
                description=expected if field == "fact" else None,
                receipt_description=expected if field == "receipt" else None,
            )
            od._bind_typed_memory_rows(parsed, snapshot)
            assert parsed[key][0]["description"] == expected
