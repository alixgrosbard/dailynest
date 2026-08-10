"""COMPLETENESS_PASS_ATTRIBUTION_ENABLED — closes the lcfreeman gap.

Root cause (debug-traced 2026-08-10 on the real Piedmont Exedra specimen):
_extract_completeness_from_chunk's JSON schema never asked the model for a
`child` field at all, so every item it produced stamped
`_child_model_raw = ''` — not because the model abstained, but because it
was never asked. model_abstained correctly reads a genuinely-blank stamp
as "safe to promote", so sender-history/school-promotion happily promoted
this content to a registered kid it had nothing to do with. This flag lets
the completeness pass answer the same attribution question the main pass
already can, so a real abstention (Family/Unknown) can be recognized and
correctly withheld by the SAME promotion gate machinery, instead of the
question never being asked in the first place.

Network-free: mocks the Anthropic client, asserting on the actual prompt
text sent and the resulting item dict.
"""
import json
import types
from unittest.mock import MagicMock

import pytest

from claude_parser import ClaudeParser, stamp_attribution_provenance


def _resp(payload: dict):
    r = MagicMock()
    r.content = [types.SimpleNamespace(text=json.dumps(payload))]
    return r


@pytest.fixture
def parser(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    p = ClaudeParser(user_name="Alix",
                     known_children=[{'name': 'Isabelle'}, {'name': 'Charlie'}])
    p.client = MagicMock()
    return p


# ---------------------------------------------------------------------------
# The flag itself
# ---------------------------------------------------------------------------

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', raising=False)
    import claude_parser as cp
    assert cp._completeness_pass_attribution_enabled() is False


def test_flag_truthy_values(monkeypatch):
    import claude_parser as cp
    for v in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', v)
        assert cp._completeness_pass_attribution_enabled() is True


# ---------------------------------------------------------------------------
# OFF is byte-identical: no roster, no rule, no schema field
# ---------------------------------------------------------------------------

def test_off_prompt_has_no_attribution_content(parser, monkeypatch):
    monkeypatch.delenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', raising=False)
    parser.client.messages.create.return_value = _resp({
        "events": [], "action_items": [],
    })
    parser._extract_completeness_from_chunk(
        "body text", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    prompt = parser.client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'WHO THIS IS ABOUT' not in prompt
    assert 'Isabelle' not in prompt
    assert '"child"' not in prompt


def test_off_response_child_handling_unchanged(parser, monkeypatch):
    # Regression: existing behavior (defaulting an omitted child to
    # 'Unknown', preserving an explicit one) is untouched by this flag —
    # it only controls whether the PROMPT asks, not how the RESPONSE is
    # parsed.
    monkeypatch.delenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', raising=False)
    parser.client.messages.create.return_value = _resp({
        "events": [{"title": "X", "date": "2026-08-10"}],
        "action_items": [],
    })
    out = parser._extract_completeness_from_chunk(
        "body", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    assert out["events"][0]["child"] == "Unknown"


# ---------------------------------------------------------------------------
# ON: the prompt asks, and a real answer gets captured as provenance
# ---------------------------------------------------------------------------

def test_on_prompt_includes_roster_and_rule(parser, monkeypatch):
    monkeypatch.setenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', '1')
    parser.client.messages.create.return_value = _resp({
        "events": [], "action_items": [],
    })
    parser._extract_completeness_from_chunk(
        "body text", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    prompt = parser.client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'WHO THIS IS ABOUT' in prompt
    assert 'Isabelle' in prompt and 'Charlie' in prompt
    assert '"child"' in prompt


def test_on_no_known_children_leaves_prompt_unchanged(monkeypatch):
    monkeypatch.setenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', '1')
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    p = ClaudeParser(user_name="Alix", known_children=[])
    p.client = MagicMock()
    p.client.messages.create.return_value = _resp({"events": [], "action_items": []})
    p._extract_completeness_from_chunk(
        "body", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    prompt = p.client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'WHO THIS IS ABOUT' not in prompt
    assert '"child"' not in prompt


def test_on_model_abstains_with_family_and_provenance_is_captured(parser, monkeypatch):
    # The exact real-world shape: the model correctly says this is general
    # community content, not about a registered kid.
    monkeypatch.setenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', '1')
    parser.client.messages.create.return_value = _resp({
        "events": [], "action_items": [
            {"task": "Review traffic pattern change before school starts",
             "deadline": "2026-08-11", "urgency": "medium", "child": "Family"},
        ],
    })
    out = parser._extract_completeness_from_chunk(
        "body", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    item = out["action_items"][0]
    assert item["child"] == "Family"
    assert item["_child_model_raw"] == "Family"


def test_on_model_names_a_registered_kid(parser, monkeypatch):
    monkeypatch.setenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', '1')
    parser.client.messages.create.return_value = _resp({
        "events": [{"title": "Isabelle's recital", "date": "2026-08-10",
                    "child": "Isabelle"}],
        "action_items": [],
    })
    out = parser._extract_completeness_from_chunk(
        "body", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    assert out["events"][0]["child"] == "Isabelle"
    assert out["events"][0]["_child_model_raw"] == "Isabelle"


def test_on_omitted_child_still_defaults_to_unknown(parser, monkeypatch):
    # Even with the flag on, a model response that (despite being asked)
    # omits the field must still fall back exactly like before — fail-open,
    # never a hard requirement.
    monkeypatch.setenv('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', '1')
    parser.client.messages.create.return_value = _resp({
        "events": [{"title": "X", "date": "2026-08-10"}],
        "action_items": [],
    })
    out = parser._extract_completeness_from_chunk(
        "body", {"id": "m1", "subject": "s", "date": "2026-08-08"})
    assert out["events"][0]["child"] == "Unknown"
    assert out["events"][0]["_child_model_raw"] == ""


# ---------------------------------------------------------------------------
# The end-to-end payoff: model_abstained now correctly recognizes a
# completeness-pass abstention that used to be indistinguishable from a
# genuinely-unasked blank.
# ---------------------------------------------------------------------------

def test_model_abstained_recognizes_completeness_pass_family_when_flag_on():
    import attribution_rules as ar
    item = {'child': 'Family'}
    stamp_attribution_provenance(item)   # simulates the flag-on _stamp() call
    assert item['_child_model_raw'] == 'Family'
    assert ar.model_abstained(item) is True


def test_model_abstained_fails_open_when_flag_off_leaves_it_blank():
    import attribution_rules as ar
    item = {}   # no 'child' key at all — today's flag-off shape
    stamp_attribution_provenance(item)
    assert item['_child_model_raw'] == ''
    assert ar.model_abstained(item) is False
