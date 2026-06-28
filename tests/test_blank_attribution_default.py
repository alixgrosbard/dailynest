"""CHANGE 2 substrate: the parser defaults the can't-tell case to 'Unknown',
not 'Family'. 'Family' must mean genuine whole-family content. 'Unknown' is an
existing token treated == 'Family' by every reader, so this is invisible until
the render flag flips. The deterministic all-school router still mints 'Family'.
"""

import json
import types
from unittest.mock import MagicMock

import pytest

from claude_parser import ClaudeParser


def _resp(payload: dict):
    r = MagicMock()
    r.content = [types.SimpleNamespace(text=json.dumps(payload))]
    return r


@pytest.fixture
def parser(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    p = ClaudeParser(user_name="Alix")
    return p


class TestCompletenessDefault:
    def test_omitted_child_defaults_to_unknown(self, parser):
        parser.client = MagicMock()
        parser.client.messages.create.return_value = _resp({
            "events": [{"title": "Order duffel bag", "date": "2026-07-06"}],
            "action_items": [{"task": "Pay balance", "deadline": "2026-07-01"}],
        })
        out = parser._extract_completeness_from_chunk(
            "body", {"id": "m1", "subject": "Camp", "sender": "camp@x.org"})
        assert out["events"][0]["child"] == "Unknown"
        assert out["action_items"][0]["child"] == "Unknown"

    def test_explicit_child_preserved(self, parser):
        parser.client = MagicMock()
        parser.client.messages.create.return_value = _resp({
            "events": [{"title": "X", "date": "2026-07-06", "child": "Jack"}],
            "action_items": [],
        })
        out = parser._extract_completeness_from_chunk(
            "body", {"id": "m1", "subject": "s", "sender": "camp@x.org"})
        assert out["events"][0]["child"] == "Jack"

    def test_explicit_family_preserved(self, parser):
        parser.client = MagicMock()
        parser.client.messages.create.return_value = _resp({
            "events": [{"title": "X", "date": "2026-07-06", "child": "Family"}],
            "action_items": [],
        })
        out = parser._extract_completeness_from_chunk(
            "body", {"id": "m1", "subject": "s", "sender": "camp@x.org"})
        assert out["events"][0]["child"] == "Family"
