"""Tests for the synthesis "why" pass (2026-05-30).

The safety-critical property is the grounding gate: a "why" is kept ONLY when
it's a verbatim substring of the source email, so it can never be hallucinated.
Anthropic is fully mocked so these run offline.
"""
import json

import claude_parser
from claude_parser import ClaudeParser
from digest_sender import DigestSender


def test_why_subtitle_renders_only_when_present():
    html = DigestSender._v2_why_subtitle({"_why": "Starts 2:00 PM at 109 W 27th St."})
    assert "Starts 2:00 PM at 109 W 27th St." in html
    assert html.startswith("<div")
    # absent / empty -> nothing rendered (byte-identical to today)
    assert DigestSender._v2_why_subtitle({}) == ""
    assert DigestSender._v2_why_subtitle({"_why": ""}) == ""


class _FakeResp:
    def __init__(self, text):
        self.content = [type("C", (), {"text": text})()]


class _FakeMessages:
    def __init__(self, text):
        self._text = text

    def create(self, **kwargs):
        return _FakeResp(self._text)


class _FakeClient:
    def __init__(self, text="{}", **kwargs):
        self.messages = _FakeMessages(text)


def _parser_with_response(monkeypatch, text):
    monkeypatch.setattr(claude_parser.anthropic, "Anthropic",
                        lambda **kw: _FakeClient(text))
    return ClaudeParser(model="claude-sonnet-4-6")


# --- grounding gate (pure) ---------------------------------------------

def test_why_is_grounded_facts_must_match_but_phrasing_is_free():
    body = "The party begins at 2:00 PM at 109 W 27th St. Bring $5 for admission."
    # natural paraphrase whose facts are all in the email -> grounded
    assert ClaudeParser._why_is_grounded("Starts 2:00 PM at 109 W 27th St.", body)
    assert ClaudeParser._why_is_grounded("Bring $5 for admission.", body)
    # fabricated dollar amount -> dropped
    assert not ClaudeParser._why_is_grounded("Costs $50 at the door.", body)
    # fabricated place name (2-word proper noun not in email) -> dropped
    assert not ClaudeParser._why_is_grounded("Meet at Lincoln Center.", body)
    # degenerate
    assert not ClaudeParser._why_is_grounded("at", body)
    assert not ClaudeParser._why_is_grounded("", body)


# --- enrich_with_why (mocked model) ------------------------------------

def test_enrich_keeps_grounded_drops_invented(monkeypatch):
    body = "The party begins at 2:00 PM at 109 W 27th St. Please RSVP by Friday."
    emails = [{"id": "e1", "subject": "Party", "body": body}]
    parsed = {
        "events": [{"title": "Mia's party", "gmail_id": "e1",
                    "date": "2026-05-31", "child": "Lucie"}],
        "action_items": [{"task": "RSVP", "gmail_id": "e1",
                          "deadline": "", "child": "Family"}],
    }
    # idx 0 = event (facts in email), idx 1 = action (invented amount)
    canned = json.dumps({
        "0": "Starts 2:00 PM at 109 W 27th St.",
        "1": "Costs $50 at the door.",
    })
    out = _parser_with_response(monkeypatch, canned).enrich_with_why(parsed, emails)

    assert out["events"][0]["_why"] == "Starts 2:00 PM at 109 W 27th St."
    assert "_why" not in out["action_items"][0]   # invented fact -> dropped, never shown
    s = out["_synthesis_stats"]
    assert (s["items_with_source"], s["why_proposed"], s["why_kept"],
            s["why_dropped_ungrounded"]) == (2, 2, 1, 1)


def test_enrich_is_annotate_only_never_drops_items(monkeypatch):
    body = "Field Day is at 9 AM on the south lawn."
    emails = [{"id": "e1", "subject": "Field Day", "body": body}]
    parsed = {"events": [
        {"title": "Field Day", "gmail_id": "e1", "date": "2026-06-05", "child": "Jack"},
        {"title": "No-source event", "gmail_id": "zzz", "date": "2026-06-06", "child": "Jack"},
    ]}
    out = _parser_with_response(monkeypatch, json.dumps({"0": "Meet at Lincoln Center."})).enrich_with_why(parsed, emails)
    # same number of items in, same out — synthesis never removes anything
    assert len(out["events"]) == 2
    assert "_why" not in out["events"][0]   # fabricated name -> dropped
    assert "_why" not in out["events"][1]   # no source -> never touched


def test_enrich_fail_open_on_model_error(monkeypatch):
    body = "Something at noon."
    emails = [{"id": "e1", "subject": "x", "body": body}]
    parsed = {"events": [{"title": "Thing", "gmail_id": "e1", "date": "2026-06-01"}]}

    class _BoomMessages:
        def create(self, **k):
            raise RuntimeError("api down")
    class _BoomClient:
        def __init__(self, **k):
            self.messages = _BoomMessages()
    monkeypatch.setattr(claude_parser.anthropic, "Anthropic", lambda **kw: _BoomClient())
    out = ClaudeParser(model="claude-sonnet-4-6").enrich_with_why(parsed, emails)
    # fail-open: items intact, no _why, no crash
    assert len(out["events"]) == 1
    assert "_why" not in out["events"][0]
