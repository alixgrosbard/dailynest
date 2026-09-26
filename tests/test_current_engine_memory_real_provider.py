import dataclasses
import copy
import io
import json
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

import current_engine_memory_real_provider as real_provider
from current_engine_memory_real_provider import (
    GrokProviderLimits,
    MalformedProviderResponse,
    ProviderBudgetError,
    RelayHTTPError,
    RelayMessagesClient,
    _PipeRelay,
    _validate_effective_payload,
    validate_xai_endpoint,
)


def _request():
    return {
        "model": "grok-4.6",
        "max_tokens": 128,
        "messages": [{"role": "user", "content": "Return JSON."}],
    }


def test_provider_shaped_response_reaches_normal_response_interface():
    seen = []

    def transport(request):
        seen.append(request)
        return {
            "id": "msg_1",
            "type": "message",
            "content": [{"type": "text", "text": '{"events": []}'}],
            "usage": {"input_tokens": 7, "output_tokens": 3},
        }

    client = RelayMessagesClient(transport=transport)
    response = client.messages.create(**_request())

    assert response.content[0].text == '{"events": []}'
    assert response.usage.input_tokens == 7
    assert client.calls[0]["max_tokens"] == 128
    assert seen[0]["messages"] == _request()["messages"]


def test_endpoint_and_tools_are_rejected_before_transport():
    calls = []
    client = RelayMessagesClient(transport=lambda request: calls.append(request))

    with pytest.raises(RelayHTTPError, match="official xAI endpoint"):
        validate_xai_endpoint("https://example.invalid")
    with pytest.raises(RelayHTTPError, match="tools"):
        client.messages.create(**dict(_request(), tools=[]))

    assert calls == []


def test_wire_attempts_share_cumulative_budget():
    attempts = []

    def transport(request):
        attempts.append(request)
        return {"content": []}

    limits = GrokProviderLimits(max_wire_attempts=2)
    client = RelayMessagesClient(transport=transport, limits=limits)

    with pytest.raises(MalformedProviderResponse):
        client.messages.create(**_request())
    with pytest.raises(MalformedProviderResponse):
        client.messages.create(**_request())
    with pytest.raises(ProviderBudgetError, match="wire attempt budget"):
        client.messages.create(**_request())

    assert len(attempts) == 2
    assert client.budget.wire_attempts == 2


def test_transport_exception_makes_shared_relay_terminal_before_next_reservation():
    attempts = []

    def transport(request):
        attempts.append(request)
        raise RuntimeError("relay process failed")

    client = RelayMessagesClient(transport=transport)

    with pytest.raises(RuntimeError, match="relay process failed"):
        client.messages.create(**_request())
    with pytest.raises(ProviderBudgetError, match="transport unavailable"):
        client.messages.create(**_request())

    assert len(attempts) == 1
    assert client.budget.wire_attempts == 1
    assert client.budget.incomplete_reasons.count("transport_unavailable") == 1


def test_terminal_timeout_marks_shared_transport_unavailable_before_next_reservation():
    attempts = []

    def transport(request):
        attempts.append(request)
        raise TimeoutError("relay pipe read timed out")

    client = RelayMessagesClient(transport=transport)

    with pytest.raises(TimeoutError, match="timed out"):
        client.messages.create(**_request())
    with pytest.raises(ProviderBudgetError, match="transport unavailable"):
        client.messages.create(**_request())

    assert len(attempts) == 1
    assert client.budget.wire_attempts == 1
    assert "transport_unavailable" in client.budget.incomplete_reasons


def test_requested_token_and_input_limits_are_tightened_before_transport():
    calls = []
    client = RelayMessagesClient(
        transport=lambda request: calls.append(request),
        limits=GrokProviderLimits(max_output_tokens_per_attempt=4),
    )

    with pytest.raises(MalformedProviderResponse):
        client.messages.create(**dict(_request(), max_tokens=5))
    assert calls[0]["max_tokens"] == 4


def test_normal_writer_request_keeps_full_output_budget():
    from oneshot_digest import _oneshot_create_kwargs

    attempts = []
    client = RelayMessagesClient(
        transport=lambda request: attempts.append(request) or _ok_response())

    request = _oneshot_create_kwargs("grok-4.6", "Return JSON.")
    client.messages.create(**request)

    assert GrokProviderLimits().max_output_tokens_per_attempt == 16000
    assert request["max_tokens"] == 16000
    assert attempts[0]["max_tokens"] == 16000
    assert client.budget.requested_output_tokens == 16000
    assert client.comparison.requested_output_tokens == 16000


def test_fake_transport_raw_response_is_json_safe_and_never_contains_key(tmp_path):
    secret = "xai-secret-test-only"

    def transport(request):
        return {"content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": 1, "output_tokens": 1}}

    client = RelayMessagesClient(transport=transport, api_key=secret)
    client.messages.create(**_request())
    encoded = json.dumps(client.raw_responses)
    assert secret not in encoded
    assert secret not in json.dumps(client.calls)


def test_stop_reason_max_tokens_is_truncation_and_cannot_be_success():
    client = RelayMessagesClient(transport=lambda request: {
        "content": [{"type": "text", "text": '{"events": []}'}],
        "stop_reason": "max_tokens",
        "usage": {"input_tokens": 1, "output_tokens": 4},
    })

    with pytest.raises(MalformedProviderResponse, match="truncated"):
        client.messages.create(**_request())
    assert "truncated" in client.budget.incomplete_reasons
    assert client.calls[0]["outcome"] == "truncated"


def test_pipe_write_is_nonblocking_and_uses_one_deadline_when_child_does_not_read():
    child = subprocess.Popen(
        ["/usr/bin/python3", "-c", "import time; time.sleep(2)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    relay = _PipeRelay(child, timeout=0.05)
    payload = {"messages": [{"role": "user", "content": "x" * 200000}],
               "timeout_seconds": 0.05}
    outcome = []

    def invoke():
        try:
            relay(payload)
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=invoke)
    started = time.monotonic()
    thread.start()
    thread.join(0.5)
    elapsed = time.monotonic() - started
    if thread.is_alive():
        child.terminate()
        thread.join(1)
    assert not thread.is_alive()
    assert elapsed < 0.5
    assert outcome and isinstance(outcome[0], TimeoutError)
    assert child.poll() is not None


def test_relay_effective_payload_rejects_reserved_extra_body_and_headers():
    with pytest.raises(RelayHTTPError, match="reserved"):
        _validate_effective_payload(
            dict(_request(), extra_body={"model": "other-model"}),
            approved_model="grok-4.6")
    with pytest.raises(RelayHTTPError, match="tools"):
        _validate_effective_payload(
            dict(_request(), extra_body={"tools": []}),
            approved_model="grok-4.6")
    with pytest.raises(RelayHTTPError, match="header"):
        _validate_effective_payload(
            dict(_request(), extra_headers={"X-Other": "value"}),
            approved_model="grok-4.6")
    effective = _validate_effective_payload(
        dict(_request(), extra_body={"reasoning_effort": "low"}),
        approved_model="grok-4.6")
    assert effective["reasoning_effort"] == "low"
    with pytest.raises(RelayHTTPError, match="reasoning effort"):
        _validate_effective_payload(
            dict(_request(), extra_body={"reasoning_effort": "extreme"}),
            approved_model="grok-4.6")


def test_actual_relay_loop_uses_nested_request_timeout(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({"content": [{"type": "text", "text": "ok"}]}).encode()

    class Opener:
        def open(self, _request, timeout):
            seen["timeout"] = timeout
            return Response()

    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("XAI_ENDPOINT", "https://api.x.ai/v1/messages")
    monkeypatch.setenv("XAI_MODEL", "grok-4.6")
    monkeypatch.setattr(real_provider.urllib.request, "build_opener",
                        lambda _handler: Opener())
    request = dict(_request(), endpoint=real_provider.XAI_ENDPOINT,
                   timeout_seconds=0.1)
    monkeypatch.setattr(real_provider.sys, "stdin",
                        io.StringIO(json.dumps({"request": request}) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(real_provider.sys, "stdout", output)

    real_provider._relay_http_main()

    assert seen["timeout"] == pytest.approx(0.1)
    assert json.loads(output.getvalue())["ok"] is True


@pytest.mark.parametrize("max_tokens, accepted", [(16000, True), (16001, False)])
def test_actual_relay_loop_enforces_output_ceiling(
        monkeypatch, max_tokens, accepted):
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({
                "content": [{"type": "text", "text": "ok"}],
            }).encode()

    class Opener:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            return Response()

    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("XAI_ENDPOINT", real_provider.XAI_ENDPOINT)
    monkeypatch.setenv("XAI_MODEL", "grok-4.6")
    monkeypatch.setattr(real_provider.urllib.request, "build_opener",
                        lambda _handler: Opener())
    request = dict(_request(), max_tokens=max_tokens,
                   endpoint=real_provider.XAI_ENDPOINT, timeout_seconds=0.1)
    monkeypatch.setattr(real_provider.sys, "stdin",
                        io.StringIO(json.dumps({"request": request}) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(real_provider.sys, "stdout", output)

    real_provider._relay_http_main()

    result = json.loads(output.getvalue())
    assert result["ok"] is accepted
    if not accepted:
        assert result["diagnostic"] == {"error_category": "request_rejected"}
    assert sent == ([dict(_request(), max_tokens=16000)] if accepted else [])


def test_actual_relay_loop_preserves_selected_six_hundred_second_timeout(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({"content": [{"type": "text", "text": "ok"}]}).encode()

    class Opener:
        def open(self, _request, timeout):
            seen["timeout"] = timeout
            return Response()

    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("XAI_ENDPOINT", "https://api.x.ai/v1/messages")
    monkeypatch.setenv("XAI_MODEL", "grok-4.6")
    monkeypatch.setattr(real_provider.urllib.request, "build_opener",
                        lambda _handler: Opener())
    request = dict(_request(), endpoint=real_provider.XAI_ENDPOINT,
                   timeout_seconds=600)
    monkeypatch.setattr(real_provider.sys, "stdin",
                        io.StringIO(json.dumps({"request": request}) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(real_provider.sys, "stdout", output)

    real_provider._relay_http_main()

    assert seen["timeout"] == pytest.approx(600)
    assert json.loads(output.getvalue())["ok"] is True


def test_provider_limits_allow_bounded_production_profile_and_reject_overages():
    limits = GrokProviderLimits(
        request_timeout_seconds=600, overall_deadline_seconds=1800)
    assert limits.request_timeout_seconds == 600
    assert limits.overall_deadline_seconds == 1800
    with pytest.raises(ValueError, match="request timeout"):
        GrokProviderLimits(request_timeout_seconds=600.1)
    with pytest.raises(ValueError, match="overall deadline"):
        GrokProviderLimits(overall_deadline_seconds=1800.1)
    with pytest.raises(RelayHTTPError, match="bounded ceiling"):
        real_provider._relay_timeout(600.1)


def test_comparison_terminal_timeout_is_one_shared_wire_attempt():
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-timeout-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-timeout@example.com",
                 "google_id": "timeout-google",
                 "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-timeout", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z",
            "subject": "School update", "sender": "school@example.com",
            "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }
    attempts = []

    def transport(request):
        attempts.append(request)
        raise TimeoutError("relay pipe read timed out")

    try:
        result = run_real_grok_comparison(fixture, task_root=root,
                                          transport=transport)
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)

    assert len(attempts) == 1
    assert result["provider"]["wire_attempts"] == 1
    assert len(result["arms"]["baseline"]["provider_calls"]) == 1
    assert result["arms"]["memory"]["provider_calls"] == []
    assert all(not arm["complete"] for arm in result["arms"].values())
    assert any("transport unavailable" in error
               for error in result["arms"]["memory"]["days"]["2026-09-15"]["errors"])


def test_actual_relay_loop_returns_sanitized_http_diagnostic(monkeypatch):
    class Opener:
        def open(self, _request, timeout):
            raise real_provider.urllib.error.HTTPError(
                real_provider.XAI_ENDPOINT, 429, "secret body", {},
                io.BytesIO(b"provider secret"))

    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("XAI_ENDPOINT", "https://api.x.ai/v1/messages")
    monkeypatch.setenv("XAI_MODEL", "grok-4.6")
    monkeypatch.setattr(real_provider.urllib.request, "build_opener",
                        lambda _handler: Opener())
    request = dict(_request(), endpoint=real_provider.XAI_ENDPOINT,
                   timeout_seconds=0.1)
    monkeypatch.setattr(real_provider.sys, "stdin",
                        io.StringIO(json.dumps({"request": request}) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(real_provider.sys, "stdout", output)

    real_provider._relay_http_main()

    result = json.loads(output.getvalue())
    assert result == {"ok": False, "diagnostic": {
        "error_category": "http", "http_status": 429}}
    assert "secret" not in output.getvalue()


def test_database_guard_rejects_outside_path_before_constructor_access(tmp_path):
    from current_engine_memory_real_provider import task_database_guard
    import database

    outside = tmp_path / "outside.db"
    with task_database_guard([Path("/private/tmp/dailynest-guard-root")]):
        with pytest.raises(ValueError, match="task-owned database"):
            database.Database(str(outside))

    allowed = tmp_path / "allowed"
    escaped = tmp_path / "escaped"
    allowed.mkdir()
    escaped.mkdir()
    (allowed / "link").symlink_to(escaped, target_is_directory=True)
    with task_database_guard([allowed]):
        with pytest.raises(ValueError, match="task-owned database"):
            database.Database(str(allowed / "link" / "run.db"))
    assert not (escaped / "run.db").exists()


def test_linux_or_macos_task_root_policy_is_narrow():
    from current_engine_memory_real_provider import validate_task_root

    assert validate_task_root(Path("/private/tmp/dailynest-example")) == Path(
        "/private/tmp/dailynest-example")
    with pytest.raises(ValueError, match="task-owned"):
        validate_task_root(Path("/tmp/existing"))
    with pytest.raises(ValueError, match="task-owned"):
        validate_task_root(Path("/private/tmp/other-example"))


def test_fake_transport_rehearses_both_arms_with_private_live_metadata(tmp_path):
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-test-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-replay@example.com",
                 "google_id": "real-replay-google",
                 "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [
            {"as_of": "2026-09-15", "sources": [{
                "gmail_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
                "source_timestamp": "2026-09-15T08:00:00Z",
                "subject": "School update", "sender": "school@example.com",
                "body": "Maya soccer practice is Tuesday at 4 PM.",
            }]},
            {"as_of": "2026-09-16", "sources": []},
        ],
    }
    payload = {
        "summary": "Maya has soccer practice.",
        "events": [{"title": "Soccer practice", "date": "2026-09-15",
                    "time": "4:00 PM", "child": "Maya", "source_email_num": 1,
                    "source_quote": "Maya soccer practice is Tuesday at 4 PM."}],
        "action_items": [], "schedule_changes": [], "items_to_bring": [],
        "coming_up": [],
    }

    def transport(request):
        return {"content": [{"type": "text", "text": json.dumps(payload)}],
                "usage": {"input_tokens": 10, "output_tokens": 20}}

    try:
        result = run_real_grok_comparison(fixture, task_root=root,
                                          transport=transport)
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    assert result["mode"] == "real_grok_private_rehearsal"
    assert result["quality_grade"] == "not_measured"
    assert set(result["arms"]) == {"baseline", "memory"}
    assert result["provider"]["wire_attempts"] > 0
    assert result["provider"]["credentials_in_parent_artifacts"] is False
    assert result["provider"]["transport_test"] is True
    assert result["provider"]["provider_attempted"] is False
    assert result["provider"]["budget_actor"] == "parent"
    for arm in result["arms"].values():
        assert arm["external_effects"]["provider"] is False
        assert arm["external_effects"]["provider_attempted"] is True
        assert arm["external_effects"]["provider_transport_test"] is True
        for day in arm["days"].values():
            assert day["evidence"]["provider_mode"] == "real_grok_private_rehearsal"
            assert "provider-raw" in " ".join(day["artifact_files"])
            # What the writer was asked is saved for the offline grader.
            assert "provider-requests" in " ".join(day["artifact_files"])
            assert set(day["run_health_reasons"]) | set(
                day["engine_reasons"]) == set(day["incomplete_reasons"])
            assert "provider_budget_or_transport" not in day["engine_reasons"]
        assert "quality_measurable" in arm
    assert set(result["quality_measurable_by_arm"]) == {"baseline", "memory"}


def _recorded_fixture():
    return {
        "user": {"email": "recorded@example.com", "google_id": "recorded-id",
                 "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z",
            "subject": "School update", "sender": "school@example.com",
            "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }


def _recorded_response():
    payload = {
        "summary": "Maya has soccer practice.",
        "events": [{"title": "Soccer practice", "date": "2026-09-15",
                    "time": "4:00 PM", "child": "Maya", "source_email_num": 1,
                    "source_quote": "Maya soccer practice is Tuesday at 4 PM."}],
        "action_items": [], "schedule_changes": [], "items_to_bring": [],
        "coming_up": [],
    }
    return {"content": [{"type": "text", "text": json.dumps(payload)}],
            "usage": {"input_tokens": 11, "output_tokens": 17}}


def _recorded_root(stem):
    return Path(tempfile.gettempdir()) / f"dailynest-{stem}-{uuid.uuid4().hex}"


def _remove_recorded_roots(root):
    for suffix in ("-baseline", "-memory"):
        shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)


def _capture_synthetic_baseline():
    seen = []
    root = _recorded_root("recorded-capture")

    def transport(request):
        seen.append(copy.deepcopy(request))
        return _recorded_response()

    try:
        result = real_provider.run_real_grok_comparison(
            _recorded_fixture(), task_root=root, transport=transport)
    finally:
        _remove_recorded_roots(root)
    count = result["provider"]["arms"]["baseline"]["wire_attempts"]
    assert count > 0
    return [{"system": request.get("system"), "messages": request["messages"],
             "raw_response": _recorded_response()} for request in seen[:count]]


def test_recorded_baseline_replays_without_baseline_wire_and_counts_memory_only():
    records = _capture_synthetic_baseline()
    seen = []
    root = _recorded_root("recorded-success")

    def transport(request):
        seen.append(request)
        return _recorded_response()

    try:
        result = real_provider.run_real_grok_comparison(
            _recorded_fixture(), task_root=root, transport=transport,
            recorded_baseline=records)
    finally:
        _remove_recorded_roots(root)

    assert result["mode"] == "recorded_baseline_real_grok_memory_rehearsal"
    assert result["provider"]["baseline_source"] == "recorded_prior_run"
    assert result["provider"]["same_run_paired_comparison"] is False
    assert result["provider"]["arms"]["baseline"]["wire_attempts"] == 0
    assert result["provider"]["arms"]["baseline"]["recorded_requests_matched"] == len(records)
    assert result["arms"]["baseline"]["provider_calls"] == []
    assert result["provider"]["wire_attempts"] == len(seen)
    assert result["provider"]["arms"]["memory"]["wire_attempts"] == len(seen)
    assert result["provider"]["usage"] == {
        "input_tokens": 11 * len(seen), "output_tokens": 17 * len(seen)}


def test_recorded_baseline_mismatch_stops_before_memory_provider_wire():
    records = _capture_synthetic_baseline()
    records[0]["messages"] = [{"role": "user", "content": "wrong request"}]
    seen = []
    root = _recorded_root("recorded-mismatch")
    try:
        with pytest.raises(real_provider.RecordedBaselineMismatch,
                           match="saved baseline requests did not match"):
            real_provider.run_real_grok_comparison(
                _recorded_fixture(), task_root=root,
                transport=lambda request: seen.append(request) or _recorded_response(),
                recorded_baseline=records)
    finally:
        _remove_recorded_roots(root)
    assert seen == []


def test_extra_recorded_baseline_response_stops_before_memory_provider_wire():
    records = _capture_synthetic_baseline()
    records.append(copy.deepcopy(records[-1]))
    seen = []
    root = _recorded_root("recorded-extra")
    try:
        with pytest.raises(real_provider.RecordedBaselineMismatch,
                           match="saved baseline requests did not match"):
            real_provider.run_real_grok_comparison(
                _recorded_fixture(), task_root=root,
                transport=lambda request: seen.append(request) or _recorded_response(),
                recorded_baseline=records)
    finally:
        _remove_recorded_roots(root)
    assert seen == []


def test_recorded_day_two_maps_only_regenerated_ids_and_row_order():
    old_ids = [f"00000000-0000-4000-8000-{n:012d}" for n in range(1, 6)]
    new_ids = [f"10000000-0000-4000-8000-{n:012d}" for n in range(1, 6)]
    old_reminder = "20000000-0000-4000-8000-000000000001"
    new_reminder = "30000000-0000-4000-8000-000000000001"

    def rows(ids):
        return [{"canceled": False, "child": "Maya", "date": "2026-09-17",
                 "item_id": item_id, "kind": "action", "linked_event_id": None,
                 "revision": 1, "source_timestamp": "2026-09-16T08:00:00Z",
                 "title": f"Reminder {index}"}
                for index, item_id in enumerate(ids)]

    def request(items, reminder):
        content = ("Intro\n" + real_provider._SHARED_STATE_MARKER +
                   json.dumps(items, sort_keys=True) + "\n" +
                   f"SOURCE stored item {reminder}: Bring a folder.\n")
        return {"system": "rules", "messages": [
            {"role": "user", "content": content}]}

    saved = request(rows(old_ids), old_reminder)
    current = request(list(reversed(rows(new_ids))), new_reminder)
    replacements = real_provider._recorded_day_two_id_map(saved, current)
    assert replacements is not None
    assert replacements[old_ids[0]] == new_ids[0]
    assert replacements[old_reminder] == new_reminder
    raw = {"content": [{"type": "text", "text": old_ids[0] + " " + old_reminder}]}
    remapped = real_provider._remap_recorded_ids(raw, replacements)
    assert remapped["content"][0]["text"] == new_ids[0] + " " + new_reminder

    changed = copy.deepcopy(current)
    changed["messages"][0]["content"] = changed["messages"][0]["content"].replace(
        "Bring a folder.", "Bring a coat.")
    assert real_provider._recorded_day_two_id_map(saved, changed) is None


def test_runner_rejects_non_task_owned_database_root_before_application_work():
    from current_engine_memory_real_provider import run_real_grok_comparison

    with pytest.raises(ValueError, match="task-owned"):
        run_real_grok_comparison({"user": {}, "children": [], "days": []},
                                 task_root=Path("/tmp/not-dailynest"),
                                 transport=lambda request: {})


class _FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def _ok_response():
    return {
        "content": [{"type": "text", "text": "ok"}],
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


def test_comparison_arm_budgets_are_independent_when_baseline_is_full():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=2, max_output_tokens_total=8,
        max_output_tokens_per_attempt=8, max_input_chars_total=100,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    transport = lambda request: _ok_response()
    baseline = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="baseline",
        comparison=comparison)
    memory = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="memory",
        comparison=comparison)

    baseline.messages.create(**dict(_request(), max_tokens=8))
    with pytest.raises(ProviderBudgetError, match="baseline"):
        baseline.messages.create(**dict(_request(), max_tokens=1))
    memory.messages.create(**dict(_request(), max_tokens=8))

    assert baseline.budget.requested_output_tokens == 8
    assert memory.budget.requested_output_tokens == 8
    assert comparison.requested_output_tokens == 16
    assert comparison.wire_attempts == 2


def test_asymmetric_arm_budgets_share_the_fixed_comparison_ceiling():
    clock = _FakeClock()
    base_limits = GrokProviderLimits(
        max_wire_attempts=12, max_output_tokens_total=32,
        max_output_tokens_per_attempt=8, max_input_chars_total=10000,
        overall_deadline_seconds=10)
    arm_outputs = {"baseline": 16, "memory": 48}
    assert real_provider.validate_arm_output_token_limits(
        base_limits, arm_outputs) == arm_outputs
    comparison = real_provider.ComparisonBudget(base_limits, clock=clock)
    transport = lambda request: _ok_response()
    baseline = RelayMessagesClient(
        transport=transport,
        limits=dataclasses.replace(base_limits, max_output_tokens_total=16),
        clock=clock,
        arm="baseline", comparison=comparison)
    memory = RelayMessagesClient(
        transport=transport,
        limits=dataclasses.replace(base_limits, max_output_tokens_total=48),
        clock=clock,
        arm="memory", comparison=comparison)

    baseline.messages.create(**dict(_request(), max_tokens=8))
    baseline.messages.create(**dict(_request(), max_tokens=8))
    with pytest.raises(ProviderBudgetError, match="baseline.*output token"):
        baseline.messages.create(**dict(_request(), max_tokens=1))
    for _ in range(6):
        memory.messages.create(**dict(_request(), max_tokens=8))

    assert baseline.budget.requested_output_tokens == 16
    assert memory.budget.requested_output_tokens == 48
    assert comparison.requested_output_tokens == 64
    with pytest.raises(ProviderBudgetError, match="output token"):
        memory.messages.create(**dict(_request(), max_tokens=1))
    assert len(baseline.calls) == 2
    assert len(memory.calls) == 6


def test_run_entrypoint_applies_asymmetric_limits_at_real_wire_boundary(monkeypatch):
    base_limits = GrokProviderLimits(
        max_wire_attempts=12, max_output_tokens_total=32,
        max_output_tokens_per_attempt=8, max_input_chars_total=10000,
        overall_deadline_seconds=10)
    mapping = {"baseline": 16, "memory": 48}
    attempts = []

    def transport(request):
        attempts.append(request)
        return _ok_response()

    def fake_replay(_fixture, **kwargs):
        assert kwargs["_provider_metadata"]["relay_wire_output_ceiling"] == 16000
        factory = kwargs["_provider_client_factory"]
        for arm, count in (("baseline", 2), ("memory", 6)):
            client = factory(arm=arm)
            for _ in range(count):
                client.messages.create(**dict(_request(), max_tokens=8))
        with pytest.raises(ProviderBudgetError, match="output token"):
            factory(arm="memory").messages.create(
                **dict(_request(), max_tokens=1))
        return {"complete": True}

    import current_engine_memory_replay as replay
    monkeypatch.setattr(replay, "run_offline_replay", fake_replay)
    result = real_provider.run_real_grok_comparison(
        {"days": [{"sources": [{
            "gmail_id": "id", "body": "body", "subject": "subject",
            "sender": "sender",
        }]}]},
        task_root=Path(tempfile.gettempdir()) /
        f"dailynest-asymmetric-map-{uuid.uuid4().hex}",
        transport=transport, limits=base_limits,
        arm_output_tokens_total_by_arm=mapping)

    assert len(attempts) == 8
    assert result["provider"]["arms"]["baseline"][
        "configured_ceilings"]["max_output_tokens_total"] == 16
    assert result["provider"]["arms"]["memory"][
        "configured_ceilings"]["max_output_tokens_total"] == 48
    assert result["provider"]["aggregate"][
        "configured_ceilings"]["max_output_tokens_total"] == 64
    assert result["provider"]["relay_wire_output_ceiling"] == 16000
    assert result["provider"]["incomplete_reasons"] == ["output_token_budget"]


@pytest.mark.parametrize("mapping", [
    {},
    {"baseline": 16},
    {"baseline": True, "memory": 48},
    {"baseline": 0, "memory": 64},
    {"baseline": -1, "memory": 65},
    {"baseline": 1.5, "memory": 63},
    {"baseline": 16, "memory": 48, "extra": 1},
    {"baseline": 32768, "memory": 32769},
])
def test_invalid_arm_output_mapping_is_rejected_before_relay(monkeypatch, mapping):
    limits = GrokProviderLimits()
    started = []
    monkeypatch.setattr(
        real_provider, "start_grok_relay",
        lambda **_kwargs: started.append(True) or pytest.fail("relay started"))
    with pytest.raises(ValueError, match="arm output"):
        real_provider.run_real_grok_comparison(
            {"days": [{"sources": [{
                "gmail_id": "id", "body": "body", "subject": "subject",
                "sender": "sender",
            }]}]},
            task_root=Path(tempfile.gettempdir()) / "dailynest-invalid-map-test",
            limits=limits,
            arm_output_tokens_total_by_arm=mapping,
        )
    assert started == []


def test_comparison_memory_budget_does_not_change_baseline_accounting():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=2, max_output_tokens_total=8,
        max_output_tokens_per_attempt=8, max_input_chars_total=100,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    transport = lambda request: _ok_response()
    baseline = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="baseline",
        comparison=comparison)
    memory = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="memory",
        comparison=comparison)

    memory.messages.create(**dict(_request(), max_tokens=8))
    assert baseline.budget.wire_attempts == 0
    assert baseline.budget.requested_output_tokens == 0
    baseline.messages.create(**dict(_request(), max_tokens=8))
    assert baseline.budget.wire_attempts == 1
    assert baseline.budget.requested_output_tokens == 8


def test_comparison_aggregate_accounting_is_exact_sum_and_bounded():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=3, max_output_tokens_total=8,
        max_output_tokens_per_attempt=8, max_input_chars_total=200,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    transport = lambda request: _ok_response()
    clients = [RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm=arm,
        comparison=comparison) for arm in ("baseline", "memory")]
    for client in clients:
        client.messages.create(**dict(_request(), max_tokens=3))
        client.messages.create(**dict(_request(), max_tokens=2))

    snapshot = comparison.snapshot()
    assert snapshot["wire_attempts"] == sum(c.budget.wire_attempts for c in clients)
    assert snapshot["requested_output_tokens"] == sum(
        c.budget.requested_output_tokens for c in clients)
    assert snapshot["input_chars"] == sum(c.budget.input_chars for c in clients)
    assert snapshot["wire_attempts"] <= comparison.limits.max_wire_attempts
    assert snapshot["requested_output_tokens"] <= comparison.limits.max_output_tokens_total
    assert snapshot["input_chars"] <= comparison.limits.max_input_chars_total


def test_comparison_deadline_can_stop_second_arm_with_local_budget_remaining():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=2, max_output_tokens_total=8,
        max_output_tokens_per_attempt=8, max_input_chars_total=100,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(
        limits, clock=clock, comparison_deadline_seconds=2)
    comparison.start()

    def transport(request):
        return _ok_response()

    baseline = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="baseline",
        comparison=comparison)
    memory = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="memory",
        comparison=comparison)
    baseline.messages.create(**_request())
    clock.advance(3)
    with pytest.raises(ProviderBudgetError, match="memory.*comparison"):
        memory.messages.create(**_request())
    assert baseline.budget.wire_attempts == 1
    assert memory.budget.wire_attempts == 0
    assert memory.budget.requested_output_tokens == 0
    assert memory.budget.remaining_output_tokens == 8


def test_arm_deadline_starts_lazily_after_earlier_arm_runs():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=2, max_output_tokens_total=8,
        max_output_tokens_per_attempt=8, max_input_chars_total=100,
        overall_deadline_seconds=5)
    comparison = real_provider.ComparisonBudget(limits, clock=clock,
                                                comparison_deadline_seconds=200)
    comparison.start()
    transport = lambda request: _ok_response()
    baseline = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="baseline",
        comparison=comparison)
    memory = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="memory",
        comparison=comparison)
    clock.advance(100)
    baseline.messages.create(**_request())
    assert baseline.budget.started_at == 100
    clock.advance(4)
    memory.messages.create(**_request())
    assert memory.budget.started_at == 104


def test_arm_budget_exhaustion_identifies_arm_without_fake_wire_attempt():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=2, max_output_tokens_total=4,
        max_output_tokens_per_attempt=4, max_input_chars_total=1000,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    attempts = []
    client = RelayMessagesClient(
        transport=lambda request: attempts.append(request) or _ok_response(),
        limits=limits, clock=clock, arm="memory", comparison=comparison)
    client.messages.create(**dict(_request(), max_tokens=4))
    with pytest.raises(ProviderBudgetError, match="memory.*output token"):
        client.messages.create(**dict(_request(), max_tokens=1))
    assert len(attempts) == 1
    assert client.budget.wire_attempts == 1
    assert client.budget.incomplete_reasons == ["output_token_budget"]


def test_terminal_transport_failure_is_global_and_not_a_second_arm_call():
    clock = _FakeClock()
    limits = GrokProviderLimits(overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    attempts = []

    def transport(request):
        attempts.append(request)
        raise TimeoutError("relay pipe read timed out")

    transport_state = real_provider._TransportState()
    baseline = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="baseline",
        comparison=comparison, transport_state=transport_state)
    memory = RelayMessagesClient(
        transport=transport, limits=limits, clock=clock, arm="memory",
        comparison=comparison, transport_state=transport_state)
    with pytest.raises(TimeoutError):
        baseline.messages.create(**_request())
    with pytest.raises(ProviderBudgetError, match="global transport"):
        memory.messages.create(**_request())
    assert len(attempts) == 1
    assert memory.calls == []
    assert comparison.transport_unavailable is True


def test_comparison_result_exposes_arm_and_aggregate_accounting_without_bodies():
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-budget-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-budget@example.com",
                 "google_id": "budget-google", "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-budget", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z", "subject": "School update",
            "sender": "school@example.com", "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }
    try:
        result = run_real_grok_comparison(
            fixture, task_root=root, transport=lambda request: _ok_response(),
            limits=GrokProviderLimits(max_output_tokens_total=32,
                                      max_output_tokens_per_attempt=32))
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    assert set(result["provider"]["arms"]) == {"baseline", "memory"}
    assert result["provider"]["aggregate"]["wire_attempts"] == sum(
        result["provider"]["arms"][arm]["wire_attempts"]
        for arm in ("baseline", "memory"))
    encoded = json.dumps(result)
    assert "Maya soccer practice" not in encoded
    assert "xai-secret" not in encoded


def test_persisted_evidence_contains_arm_and_aggregate_budget_snapshots():
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-evidence-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-evidence@example.com",
                 "google_id": "evidence-google", "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-evidence", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z", "subject": "School update",
            "sender": "school@example.com", "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }
    try:
        result = run_real_grok_comparison(
            fixture, task_root=root, transport=lambda request: _ok_response(),
            limits=GrokProviderLimits(max_output_tokens_total=32,
                                      max_output_tokens_per_attempt=32))
        for arm, arm_result in result["arms"].items():
            evidence_path = Path(arm_result["task_root"]) / "artifacts" / (
                "2026-09-15-evidence.json")
            evidence = json.loads(evidence_path.read_text())
            status = evidence["provider_status"]
            assert status["arm"] == arm
            assert status["arm_accounting"]["arm"] == arm
            assert status["aggregate_accounting"]["wire_attempts"] >= status[
                "arm_accounting"]["wire_attempts"]
            for snapshot in (status["arm_accounting"],
                             status["aggregate_accounting"]):
                assert {"wire_attempts", "requested_output_tokens", "input_chars",
                        "elapsed_budget_state", "incomplete_reasons",
                        "configured_ceilings"} <= set(snapshot)
            assert "Maya soccer practice" not in json.dumps(status)
            assert "api_key" not in json.dumps(status).casefold()
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)


def test_arm_input_character_exhaustion_is_identified_without_wire_attempt():
    clock = _FakeClock()
    request = _request()
    input_chars = real_provider._input_chars(request)
    limits = GrokProviderLimits(
        max_wire_attempts=3, max_output_tokens_total=16,
        max_output_tokens_per_attempt=16, max_input_chars_total=input_chars,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    attempts = []
    client = RelayMessagesClient(
        transport=lambda value: attempts.append(value) or _ok_response(),
        limits=limits, clock=clock, arm="baseline", comparison=comparison)
    client.messages.create(**request)
    with pytest.raises(ProviderBudgetError, match="baseline.*input character"):
        client.messages.create(**request)
    assert len(attempts) == 1
    assert client.budget.wire_attempts == 1
    assert client.budget.incomplete_reasons == ["input_character_budget"]
    assert comparison.input_chars == input_chars


def test_arm_wire_attempt_exhaustion_is_identified_without_wire_attempt():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=1, max_output_tokens_total=16,
        max_output_tokens_per_attempt=16, max_input_chars_total=1000,
        overall_deadline_seconds=10)
    comparison = real_provider.ComparisonBudget(limits, clock=clock)
    comparison.start()
    attempts = []
    client = RelayMessagesClient(
        transport=lambda value: attempts.append(value) or _ok_response(),
        limits=limits, clock=clock, arm="memory", comparison=comparison)
    client.messages.create(**_request())
    with pytest.raises(ProviderBudgetError, match="memory.*wire attempt"):
        client.messages.create(**_request())
    assert len(attempts) == 1
    assert client.budget.wire_attempts == 1
    assert client.budget.incomplete_reasons == ["wire_attempt_budget"]
    assert comparison.wire_attempts == 1


def test_transport_returning_after_deadline_is_terminal_and_incomplete():
    clock = _FakeClock()
    limits = GrokProviderLimits(
        max_wire_attempts=2, max_output_tokens_total=16,
        max_output_tokens_per_attempt=16, max_input_chars_total=1000,
        overall_deadline_seconds=5)
    comparison = real_provider.ComparisonBudget(
        limits, clock=clock, comparison_deadline_seconds=5)
    comparison.start()

    def late_transport(request):
        clock.advance(6)
        return _ok_response()

    client = RelayMessagesClient(
        transport=late_transport, limits=limits, clock=clock, arm="memory",
        comparison=comparison)
    with pytest.raises(TimeoutError, match="deadline"):
        client.messages.create(**_request())
    assert client.calls[0]["outcome"] == "timeout"
    assert client.budget.wire_attempts == 1
    assert comparison.wire_attempts == 1
    assert "transport_unavailable" in client.budget.incomplete_reasons
    assert "comparison_deadline" in comparison.incomplete_reasons
    with pytest.raises(ProviderBudgetError, match="global transport"):
        client.messages.create(**_request())


def test_terminal_relay_cleanup_is_called_once_with_fake_process(monkeypatch):
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-cleanup-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-cleanup@example.com",
                 "google_id": "cleanup-google", "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-cleanup", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z", "subject": "School update",
            "sender": "school@example.com", "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }
    class FakeProcess:
        def poll(self):
            return None

    process = FakeProcess()
    cleanup_calls = []

    def fake_start(**_kwargs):
        relay = real_provider._PipeRelay(process, timeout=0.01)

        def fail_write(_payload, _deadline):
            raise TimeoutError("forced pipe write failure")

        relay._write = fail_write
        return process, relay

    monkeypatch.setattr(real_provider, "start_grok_relay", fake_start)
    monkeypatch.setattr(
        real_provider, "close_grok_relay",
        lambda value: cleanup_calls.append(value) or {
            "exited": True, "terminated": True})
    try:
        result = run_real_grok_comparison(fixture, task_root=root)
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    assert result["provider"]["incomplete_reasons"]
    assert cleanup_calls == [process]


def test_run_result_attributes_input_budget_exhaustion_to_each_arm():
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-input-result-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-input-result@example.com",
                 "google_id": "input-result-google", "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-input-result", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z", "subject": "School update",
            "sender": "school@example.com", "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }
    try:
        result = run_real_grok_comparison(
            fixture, task_root=root, transport=lambda request: _ok_response(),
            limits=GrokProviderLimits(max_input_chars_total=1))
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    assert result["complete"] is False
    assert result["provider"]["wire_attempts"] == 0
    assert result["provider"]["incomplete_reasons_by_arm"] == {
        "baseline": ["input_character_budget"],
        "memory": ["input_character_budget"],
    }


def test_run_result_attributes_wire_budget_exhaustion_to_each_arm():
    from current_engine_memory_real_provider import run_real_grok_comparison

    root = Path(tempfile.gettempdir()) / (
        f"dailynest-real-provider-attempt-result-{uuid.uuid4().hex}")
    fixture = {
        "user": {"email": "offline-attempt-result@example.com",
                 "google_id": "attempt-result-google", "timezone": "America/New_York"},
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [{"as_of": "2026-09-15", "sources": [{
            "gmail_id": "mail-attempt-result", "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15T08:00:00Z", "subject": "School update",
            "sender": "school@example.com", "body": "Maya soccer practice is Tuesday at 4 PM.",
        }]}],
    }
    try:
        result = run_real_grok_comparison(
            fixture, task_root=root, transport=lambda request: _ok_response(),
            limits=GrokProviderLimits(max_wire_attempts=1))
    finally:
        for suffix in ("-baseline", "-memory"):
            shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    assert result["complete"] is False
    assert result["provider"]["wire_attempts"] == 2
    assert result["provider"]["incomplete_reasons_by_arm"] == {
        "baseline": ["wire_attempt_budget"],
        "memory": ["wire_attempt_budget"],
    }
