from pathlib import Path
import json
import pytest

from scripts.classroom_sandbox import CAPTURE_RECIPIENT, ClassroomSandbox, run_sandbox


def test_sandbox_runs_production_fetch_and_capture_only(tmp_path):
    result = run_sandbox(tmp_path)
    manifest = result["manifest"]
    assert manifest["boundaries"] == {
        "prod_writes": False, "gmail_delivery": False,
        "provider_credentials": False, "resend_delivery": False,
    }
    assert manifest["stages"]["production_fetch"] is True
    assert manifest["stages"]["gmail_get_calls"] == 4
    assert 1 <= manifest["stages"]["model_calls"] <= 3
    assert manifest["stages"]["capture_calls"] == 2
    assert manifest["assertions"]["second_opening_omitted"] is True
    assert manifest["assertions"]["logistics_preserved"] is True
    assert result["captured"][0]["to"] == CAPTURE_RECIPIENT


def test_fetch_uses_real_gmail_detail_method(tmp_path):
    sandbox = ClassroomSandbox(tmp_path)
    emails = sandbox.fetch_source_window()
    assert sandbox.gmail.service.get_calls == ["teacher-1", "teacher-2", "logistics-1", "welcome-1"]
    assert all(item["body"] for item in emails)


def test_live_model_is_explicit_and_default_is_bounded(tmp_path):
    with pytest.raises(ValueError, match="live-model"):
        run_sandbox(tmp_path, live_model=True)


def test_manifest_is_replayable_json_and_sources_are_synthetic(tmp_path):
    result = run_sandbox(tmp_path)
    saved = json.loads((Path(tmp_path) / "manifest.json").read_text())
    assert saved == result["manifest"]
    assert all(source.startswith("synthetic-") for source in saved["fixture_source_ids"])
