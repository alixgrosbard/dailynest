"""Private 4G3A transport tests for writer-selected context display requests.

These tests stop at the untrusted response transport.  They deliberately do
not bind requests to durable rows or exercise rendering.
"""

import hashlib
import json
import types

import pytest

import oneshot_digest as od
import oneshot_source_binding as source_binding


class _Response:
    def __init__(self, payload):
        self.content = [types.SimpleNamespace(
            type="text", text=json.dumps(payload))]
        self.usage = types.SimpleNamespace(input_tokens=3, output_tokens=2)


class _Client:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                payload = outer.payloads.pop(0)
                if isinstance(payload, Exception):
                    raise payload
                return _Response(payload)

        self.messages = _Messages()


class APITimeoutError(Exception):
    """Provider timeout name recognized by the daily lean fallback."""


def _user():
    return {"id": "u1", "email": "parent@example.com", "display_name": "Pat"}


def _snapshot(*, empty=False):
    return {
        "manifest": {"input_digest": "digest-1"},
        "facts": [] if empty else [{
            "memory_ref": "mem-1", "item_id": "ctx-1", "revision": 4,
            "kind": "context", "fields": {"title": "Pickup policy"},
            "source": {"source_id": "old-source",
                       "source_mailbox_user_id": "parent@example.com"},
        }],
    }


def _email(gmail_id="source-1"):
    return {
        "gmail_id": gmail_id, "source_mailbox_user_id": "parent@example.com",
        "subject": "School note", "date": "2026-09-15",
        "body": "Please follow the pickup policy.",
    }


def _run_daily(client, *, emails=None, snapshot=None):
    return od._brief_daily(
        _user(), [{"name": "Sam"}], emails if emails is not None else [],
        "2026-09-15", client, "test-model", "u1", "", "test.4g3a",
        one_brain=True, memory_snapshot=snapshot)


def test_memory_prompt_advertises_optional_display_requests_but_no_memory_bytes_stay_unchanged():
    with_memory = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        memory_snapshot=_snapshot())
    without_memory = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True)

    assert "context_display_requests" in with_memory
    assert "context_display_requests" not in without_memory
    assert "_memory_context_display_requests" not in without_memory


def test_memory_prompt_separates_background_capture_from_daily_row_filtering():
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        memory_snapshot=_snapshot(empty=True))

    assert "MEMORY CAPTURE IS SEPARATE FROM DAILY ROW EDITING" in prompt
    assert "scope, conditions, exceptions, access instructions, and completed" in prompt
    assert "need not become an event, action, or display row" in prompt


def test_memory_prompt_keeps_useful_optional_background_without_promoting_it():
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        memory_snapshot=_snapshot(empty=True))

    assert "Optional or background" in prompt
    assert "source-backed facts still belong" in prompt
    assert "household or school coordination contacts" in prompt
    assert "access instructions and completed setup" in prompt
    assert "role-scoped background" in prompt
    assert "Do not turn optional or" in prompt
    assert "background facts into obligations" in prompt
    assert "Do not infer a family role, child, or" in prompt
    assert "program." in prompt
    assert "Preserve each" in prompt
    assert "condition, exception, routing contact" in prompt
    normalized = " ".join(prompt.split())
    assert "Classify optional or unrelated notices explicitly as ignored" not in normalized
    assert "optional or role-scoped notice with useful source-backed" in prompt
    assert "Skip only notices unrelated to household or kids' coordination" in prompt


def test_memory_prompt_requires_distinctive_source_evidence_identity():
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        memory_snapshot=_snapshot(empty=True))

    assert "`source_evidence.identity` must be a" in prompt
    assert "not a short event or task label" in prompt
    assert "choose enough words to identify the source" in prompt


def test_memory_only_guidance_does_not_change_ordinary_prompt():
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True)

    assert hashlib.sha256(prompt.encode()).hexdigest() == (
        "41e7cc5c97c0301d02ffdd061c88c00a598a5f69b524988ab3dd7b4e84e1d887")
    assert "optional or background source-backed facts" not in prompt


@pytest.mark.parametrize("cache_prefix", [False, True])
def test_memory_prompt_makes_display_only_filters_explicit(cache_prefix):
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        cache_prefix_override=cache_prefix, memory_snapshot=_snapshot(empty=True))

    normalized = " ".join(prompt.split())
    assert "memory capture, rule 1 and rule 4a are display-only filters" in normalized
    assert "do not discard useful household or school coordination context" in normalized
    assert "Do not infer a family role, child, or program" in normalized


def test_memory_prompt_keeps_promises_unresolved_without_completion_proof():
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        memory_snapshot=_snapshot(empty=True))

    normalized = " ".join(prompt.split())
    assert "A promise or pending form is not" in normalized
    assert "explicitly confirms completion" in normalized


def test_memory_prompt_requires_exact_operational_descriptions():
    prompt = od.build_oneshot_prompt(
        _user(), [], [], "2026-09-15", one_brain_override=True,
        memory_snapshot=_snapshot(empty=True))

    normalized = " ".join(prompt.split())
    normalized = normalized.lower()
    assert "operational descriptions and conditions must use exact self-contained source wording" in normalized
    assert "additional context field with a matching quote" in normalized
    assert "do not paraphrase conditions" in normalized


@pytest.mark.parametrize("cache_prefix", [False, True])
def test_memory_rule_thirteen_does_not_drop_useful_context(cache_prefix):
    prompt = od.build_oneshot_prompt(
        _user(), [], [_email()], "2026-09-15", one_brain_override=True,
        cache_prefix_override=cache_prefix, memory_snapshot=_snapshot(empty=True))

    normalized = " ".join(prompt.split())
    assert "ignored_email_nums only when it has no current or upcoming kid consequence" not in normalized
    assert "even when it has no current or upcoming kid consequence" in normalized
    assert "no useful household or kids' coordination context" in normalized
    assert "retained context" in normalized


@pytest.mark.parametrize(
    ("cache_prefix", "expected_hash"),
    [
        (False, "edd4ab5e0de8df71bd9d3ced6ee18e005687a0d663045abc98f250c66b303950"),
        (True, "cca380a7bc772f35a10ef12377c45f68e882a57c0499a8296543d1e10d0e1e70"),
    ],
)
def test_memory_contract_does_not_change_ordinary_prompt_bytes(
        cache_prefix, expected_hash):
    prompt = od.build_oneshot_prompt(
        _user(), [{"name": "Sam"}], [], "2026-09-15",
        one_brain_override=True, cache_prefix_override=cache_prefix)

    assert hashlib.sha256(prompt.encode()).hexdigest() == expected_hash


def test_brief_daily_normalizes_exclusive_existing_and_new_targets_with_server_scope():
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [
            {"section": "Today", "memory_ref": "mem-1", "revision": 4,
             "title": "Pickup policy", "fields": {"child": "Sam"}},
            {"section": "Tomorrow", "response_ref": "new-1",
             "fields": {"description": "Call the office"},
             "response_scope": "forged-scope"},
        ],
    }
    parsed, _resp, _data, _used_lean = _run_daily(
        _Client([payload]), emails=[_email()], snapshot=_snapshot())

    requests = parsed["_memory_context_display_requests"]
    assert [{key: value for key, value in item.items()
             if key != "response_scope"} for item in requests] == [
        {"section": "Today", "memory_ref": "mem-1", "revision": 4,
             "title": "Pickup policy", "fields": {"child": "Sam"}},
        {"section": "Tomorrow", "response_ref": "new-1",
             "fields": {"description": "Call the office"}},
    ]
    assert parsed["_memory_response_scope"].startswith("scope_")
    assert all(item["response_scope"] ==
               parsed["_memory_response_scope"] for item in requests)
    assert all("forged-scope" not in repr(item) for item in requests)


@pytest.mark.parametrize("bad", [
    {"section": "Today", "memory_ref": "mem-1", "revision": True,
     "title": "bad"},
    {"section": "Today", "memory_ref": "mem-1", "revision": 0.0,
     "title": "bad"},
    {"section": "Today", "memory_ref": "mem-1", "revision": 4, "response_ref": "both",
     "title": "bad"},
    {"section": "Today", "response_ref": "new-1", "title": {"nested": "leak"}},
    {"section": "Today", "response_ref": "new-2", "title": "ok",
     "owner_id": "secret-owner"},
    {"section": "Today", "response_ref": "new-3", "title": "ok",
     "_memory_context_rows": [{"item_id": "forged"}]},
])
def test_brief_daily_rejects_malformed_requests_without_nested_payload_leaks(bad):
    payload = {
        "summary": "readable", "events": [], "action_items": [],
        "context_display_requests": [
            {"section": "Today", "response_ref": "good", "title": "Good"}, bad],
    }
    parsed, _resp, _data, _used_lean = _run_daily(
        _Client([payload]), snapshot=_snapshot())

    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == ["good"]
    errors = parsed["_memory_context_display_errors"]
    assert errors
    joined = repr(errors)
    assert "nested" not in joined
    assert "secret-owner" not in joined
    assert all(set(error) <= {
        "reason", "request_index", "memory_ref", "response_ref",
        "response_scope"} for error in errors)


def test_brief_daily_marks_malformed_container_explicitly():
    payload = {"summary": "ok", "events": [], "action_items": [],
               "context_display_requests": {"response_ref": "not-a-list"}}
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert parsed["_memory_context_display_requests"] == []
    assert parsed["_memory_context_display_errors"][0]["reason"] == \
        "malformed_request_container"


def test_display_transport_keeps_full_bounded_words_and_every_request():
    long_description = "x" * 4096
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [
            {"section": "Today", "response_ref": f"ref-{i}",
             "fields": {"description": long_description}}
            for i in range(103)
        ],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    requests = parsed["_memory_context_display_requests"]
    assert len(requests) == 103
    assert requests[0]["fields"]["description"] == long_description
    assert parsed["_memory_context_display_errors"] == []


def test_invalid_section_is_rejected_without_falling_back_to_a_section():
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [{
            "section": "Next week", "response_ref": "bad", "title": "No"
        }],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert parsed["_memory_context_display_requests"] == []
    assert parsed["_memory_context_display_errors"][0]["reason"] == \
        "invalid_section"


@pytest.mark.parametrize("section", [["Today"], {"section": "Today"}, None])
def test_non_scalar_or_missing_section_is_rejected_as_transport_error(section):
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [{
            "section": section, "response_ref": "bad", "title": "No"
        }],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert parsed["_memory_context_display_requests"] == []
    assert parsed["_memory_context_display_errors"][0]["reason"] == \
        "invalid_section"


def test_fields_title_is_preserved_as_readable_transport_wording():
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [{
            "section": "Today", "response_ref": "title-field",
            "fields": {"title": "Pickup policy"},
        }],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert parsed["_memory_context_display_requests"][0]["fields"] == {
        "title": "Pickup policy"
    }


def test_blank_optional_labels_keep_a_verified_context_field():
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [{
            "section": "Today", "memory_ref": "mem-1", "revision": 4,
            "title": "  ", "child": "", "fields": {"policy": "Use the east gate"},
        }],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert parsed["_memory_context_display_errors"] == []
    request, = parsed["_memory_context_display_requests"]
    assert request["section"] == "Today"
    assert request["memory_ref"] == "mem-1"
    assert request["revision"] == 4
    assert request["fields"] == {"policy": "Use the east gate"}
    assert "title" not in request and "child" not in request


def test_explicit_null_display_container_is_not_treated_as_omission():
    payload = {"summary": "ok", "events": [], "action_items": [],
               "context_display_requests": None}
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert parsed["_memory_context_display_requests"] == []
    assert parsed["_memory_context_display_errors"][0]["reason"] == \
        "malformed_request_container"


def test_daily_marks_conflicting_same_target_repeats_without_dropping_either():
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [
            {"section": "Today", "response_ref": "same", "title": "First"},
            {"section": "Today", "response_ref": "same", "title": "Second"},
            {"section": "Today", "response_ref": "other", "title": "First"},
            {"section": "Today", "response_ref": "other", "title": "First"},
        ],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot())

    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == [
                "same", "same", "other", "other"]
    assert len(parsed["_memory_context_display_conflicts"]) == 1
    assert parsed["_memory_context_display_conflicts"][0]["reason"] == \
        "conflicting_duplicate_display_request"
    assert parsed["_memory_context_display_conflicts"][0]["response_scope"] == \
        parsed["_memory_response_scope"]


def _citation_repair_payloads(display_requests):
    email = _email()
    registry = source_binding.build_registry([email], _user()["email"],
                                             mailbox_user_id="u1")
    source_ref = registry.entries[0].source_ref
    bad = {
        "summary": "ok", "events": [{"title": "Pickup",
                                        "source_kind": "email",
                                        "source_ref": "bogus-ref"}],
        "action_items": [],
        "context_display_requests": [{
            "section": "Today", "response_ref": "old", "title": "Old"
        }],
    }
    corrected = {
        "summary": "ok", "events": [], "action_items": [],
        "source_groups": [{
            "source_ref": source_ref,
            "events": [{
                "title": "Pickup",
                "source_evidence": {
                    "identity": "Please follow the pickup policy"
                },
            }],
            "action_items": [],
        }],
        "context_display_requests": display_requests,
    }
    return email, bad, corrected


def test_source_correction_retry_keeps_unchanged_display_transport():
    email, bad, corrected = _citation_repair_payloads([{
        "section": "Today", "response_ref": "old", "title": "Old"
    }])
    parsed, _resp, _data, _used_lean = _run_daily(
        _Client([bad, corrected]), emails=[email], snapshot=_snapshot())

    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == ["old"]


@pytest.mark.parametrize("replacement", [
    [],
    [{"section": "Tomorrow", "response_ref": "new", "title": "New"}],
])
def test_source_correction_retry_falls_back_when_display_is_deleted_or_changed(
        replacement):
    email, bad, corrected = _citation_repair_payloads(replacement)
    parsed, _resp, used_data, _used_lean = _run_daily(
        _Client([bad, corrected]), emails=[email], snapshot=_snapshot())

    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == ["old"]
    assert used_data == bad


def test_empty_memory_snapshot_still_transports_new_request():
    payload = {
        "summary": "ok", "events": [], "action_items": [],
            "context_display_requests": [{
            "section": "Later", "response_ref": "new-empty", "fields": {"policy": "Call first."}
        }],
    }
    parsed, *_ = _run_daily(_Client([payload]), snapshot=_snapshot(empty=True))

    assert parsed["_memory_context_display_requests"][0]["response_ref"] == \
        "new-empty"


def test_daily_lean_retry_keeps_request_from_selected_response_only(monkeypatch):
    monkeypatch.setenv("ONESHOT_LEAN_FALLBACK", "1")
    emails = [{**_email(f"source-{i}"), "body": "word " * 2000}
              for i in range(80)]
    first = APITimeoutError("timed out")
    payload = {
        "summary": "ok", "events": [], "action_items": [],
        "context_display_requests": [{
            "section": "Today", "response_ref": "retry-only", "title": "Kept"
        }],
    }
    parsed, _resp, _data, used_lean = _run_daily(
        _Client([first, payload]), emails=emails, snapshot=_snapshot())

    assert used_lean is True
    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == ["retry-only"]


def test_gathered_union_preserves_same_local_ref_in_distinct_server_scopes():
    payloads = [
        {"summary": "one", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Today", "response_ref": "ctx1", "title": "Same wording"
         }]},
        {"summary": "two", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Tomorrow", "response_ref": "ctx1", "title": "Same wording"
         }]},
    ]
    parsed = od._brief_gathered(
        _user(), [{"name": "Sam"}], [_email("source-1"), _email("source-2")],
        "2026-09-15", _Client(payloads), "test-model", "u1",
        one_brain=True, chunk_size=1, memory_snapshot=_snapshot())

    requests = parsed["_memory_context_display_requests"]
    assert len(requests) == 2
    assert {item["response_scope"] for item in requests}.__len__() == 2
    assert all(item["response_ref"] == "ctx1" for item in requests)


def test_gathered_union_keeps_scoped_display_errors_alongside_valid_chunks():
    payloads = [
        {"summary": "one", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Today", "response_ref": "bad", "owner_id": "leak",
             "title": "reject"
         }]},
        {"summary": "two", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Later", "response_ref": "good", "title": "Keep"
         }]},
    ]
    parsed = od._brief_gathered(
        _user(), [{"name": "Sam"}], [_email("source-1"), _email("source-2")],
        "2026-09-15", _Client(payloads), "test-model", "u1",
        one_brain=True, chunk_size=1, memory_snapshot=_snapshot())

    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == ["good"]
    errors = parsed["_memory_context_display_errors"]
    assert len(errors) == 1
    assert errors[0]["reason"] == "forbidden_metadata"
    assert "leak" not in repr(errors)
    assert errors[0]["response_scope"].startswith("scope_")


def test_gathered_union_keeps_distinct_same_wording_response_refs():
    payloads = [
        {"summary": "one", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Today", "response_ref": "ctx-a", "title": "Same wording"
         }]},
        {"summary": "two", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Today", "response_ref": "ctx-b", "title": "Same wording"
         }]},
    ]
    parsed = od._brief_gathered(
        _user(), [{"name": "Sam"}], [_email("source-1"), _email("source-2")],
        "2026-09-15", _Client(payloads), "test-model", "u1",
        one_brain=True, chunk_size=1, memory_snapshot=_snapshot())

    assert [item["response_ref"] for item in
            parsed["_memory_context_display_requests"]] == ["ctx-a", "ctx-b"]
    assert parsed.get("_memory_context_display_conflicts") is None


def test_gathered_union_preserves_conflict_marker_even_without_surviving_request():
    payloads = [
        {"summary": "one", "events": [], "action_items": [],
         "context_display_requests": [
             {"section": "Today", "response_ref": "ctx", "title": "First"},
             {"section": "Today", "response_ref": "ctx", "title": "Second"},
         ]},
        {"summary": "two", "events": [], "action_items": [],
         "context_display_requests": [{
             "section": "Later", "response_ref": "clean", "title": "Keep"
         }]},
    ]
    parsed = od._brief_gathered(
        _user(), [{"name": "Sam"}], [_email("source-1"), _email("source-2")],
        "2026-09-15", _Client(payloads), "test-model", "u1",
        one_brain=True, chunk_size=1, memory_snapshot=_snapshot())

    assert parsed["_memory_context_display_conflicts"]
    assert parsed["_memory_context_display_conflicts"][0]["response_ref"] == \
        "ctx"


def test_no_memory_daily_output_has_no_display_transport_keys():
    parsed, *_ = od._brief_daily(
        _user(), [{"name": "Sam"}], [], "2026-09-15", _Client([{
            "summary": "plain", "events": [], "action_items": []
        }]), "test-model", "u1", "", "test.no-memory", one_brain=True)

    assert "_memory_context_display_requests" not in parsed
    assert "_memory_context_display_errors" not in parsed
