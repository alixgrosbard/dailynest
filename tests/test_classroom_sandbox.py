from pathlib import Path
import json
import pytest

from scripts.classroom_sandbox import CAPTURE_RECIPIENT, BoundedModelClient, ClassroomSandbox, run_sandbox


def test_sandbox_runs_production_fetch_and_capture_only(tmp_path):
    result = run_sandbox(tmp_path)
    manifest = result["manifest"]
    assert manifest["boundaries"] == {
        "prod_writes": False, "gmail_delivery": False,
        "provider_credentials": False, "resend_delivery": False,
    }
    assert manifest["stages"]["production_fetch"] is True
    assert manifest["stages"]["gmail_get_calls"] == 7
    assert 1 <= manifest["stages"]["model_calls"] <= 3
    assert manifest["stages"]["capture_calls"] == 2
    assert manifest["assertions"]["second_opening_omitted"] is True
    assert manifest["assertions"]["first_opening_rendered"] is True
    assert manifest["assertions"]["logistics_preserved"] is True
    assert manifest["assertions"]["source_binding_fallback_calls"] == 0
    assert manifest["assertions"]["classroom_group_counts"] == {"Maya": 2, "Leo": 1}
    assert manifest["assertions"]["receipts_persisted"] is True
    assert result["captured"][0]["to"] == CAPTURE_RECIPIENT


def test_fetch_uses_real_gmail_detail_method(tmp_path):
    sandbox = ClassroomSandbox(tmp_path)
    emails = sandbox.fetch_source_window()
    assert len(sandbox.gmail.service.get_calls) == 7
    assert all(item["body"] for item in emails)


def test_live_model_is_explicit_and_default_is_bounded(tmp_path):
    with pytest.raises(ValueError, match="live-model"):
        run_sandbox(tmp_path, live_model=True)


def test_manifest_is_replayable_json_and_sources_are_synthetic(tmp_path):
    result = run_sandbox(tmp_path)
    saved = json.loads((Path(tmp_path) / "manifest.json").read_text())
    assert saved == result["manifest"]
    assert all(source.startswith("synthetic-") for source in saved["fixture_source_ids"])


def test_provider_failures_are_counted_before_invocation_and_stop_at_three(tmp_path):
    class Failing:
        def __init__(self):
            self.messages = self
            self.invocations = 0
        def create(self, **kwargs):
            self.invocations += 1
            raise RuntimeError("provider down")
    provider = Failing()
    bounded = BoundedModelClient(provider, tmp_path, max_calls=3)
    for _ in range(3):
        with pytest.raises(RuntimeError, match="provider down"):
            bounded.create(model="fixture")
    with pytest.raises(RuntimeError, match="call budget"):
        bounded.create(model="fixture")
    assert provider.invocations == 3
    assert len(bounded.calls) == 3


def test_capture_transport_rejects_real_recipient():
    from scripts.classroom_sandbox import CaptureTransport
    with pytest.raises(PermissionError):
        CaptureTransport()(to="person@example.com", subject="x", html_body="", text_body="")


def test_sandbox_refuses_existing_database_path(tmp_path):
    (Path(tmp_path) / "sandbox.sqlite3").write_bytes(b"existing")
    with pytest.raises(FileExistsError, match="already exists"):
        ClassroomSandbox(tmp_path)
