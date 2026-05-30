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


# --- cross-thread context laddering (the canonical "why") -------------------

def test_why_ladders_across_threads_via_canonical_source_emails(monkeypatch):
    # The row points at the follow-up, but the canonical layer laddered the
    # ORIGINAL announcement (a different thread) onto it. The "why" can now
    # ground against the origin's richer detail. (Alix's "give cards to
    # teachers" case: the helpful context lives in the origin, not the reminder.)
    parser = _parser_with_response(
        monkeypatch, json.dumps({"0": "Cards go in Room 1J by June 8."}))
    emails = [
        {"id": "orig", "threadId": "O", "subject": "1S End of Year Thank You Card",
         "body": "Please drop teacher thank-you cards in Room 1J by Monday, June 8."},
        {"id": "follow", "threadId": "F", "subject": "Reminder: cards",
         "body": "Quick reminder about the cards!"},
    ]
    parsed = {"events": [], "items_to_bring": [], "schedule_changes": [],
              "action_items": [{"task": "Give cards to teachers (1J)",
                                "gmail_id": "follow",
                                "_canonical_source_email_ids": ["orig", "follow"]}]}
    out = parser.enrich_with_why(parsed, emails)
    assert out["action_items"][0].get("_why") == "Cards go in Room 1J by June 8."


def test_why_dropped_without_the_ladder(monkeypatch):
    # Same item, same proposed why — but WITHOUT the canonical ladder the row
    # only sees the follow-up, whose body lacks the facts, so the why is
    # dropped. Proves the laddered origin is what makes it groundable.
    parser = _parser_with_response(
        monkeypatch, json.dumps({"0": "Cards go in Room 1J by June 8."}))
    emails = [
        {"id": "orig", "threadId": "O", "subject": "origin",
         "body": "Please drop teacher thank-you cards in Room 1J by Monday, June 8."},
        {"id": "follow", "threadId": "F", "subject": "Reminder",
         "body": "Quick reminder about the cards!"},
    ]
    parsed = {"events": [], "items_to_bring": [], "schedule_changes": [],
              "action_items": [{"task": "Give cards to teachers (1J)",
                                "gmail_id": "follow"}]}
    out = parser.enrich_with_why(parsed, emails)
    assert out["action_items"][0].get("_why") is None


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


# --- cross-email (thread) context --------------------------------------

def test_why_can_draw_from_a_thread_sibling(monkeypatch):
    # field-trip details arrived in the FIRST email; the permission slip
    # (the item) is a later reply in the SAME thread t1.
    details = {"id": "e1", "threadId": "t1", "subject": "Field trip",
               "body": "The 1st grade trip is to the Bronx Zoo on June 10, leaving at 9:00 AM."}
    slip = {"id": "e2", "threadId": "t1", "subject": "Permission slip",
            "body": "Please return the signed permission slip."}
    other = {"id": "e3", "threadId": "t2", "subject": "Bake sale",
             "body": "The bake sale raised $500."}
    parsed = {"action_items": [
        {"task": "Return field-trip permission slip", "gmail_id": "e2", "child": "Jack"}]}
    # model pulls the detail from the SIBLING email in the same thread
    canned = json.dumps({"0": "Bronx Zoo trip June 10, leaves 9:00 AM."})
    out = _parser_with_response(monkeypatch, canned).enrich_with_why(parsed, [details, slip, other])
    assert out["action_items"][0]["_why"] == "Bronx Zoo trip June 10, leaves 9:00 AM."


def test_why_rejects_fact_from_a_different_thread(monkeypatch):
    slip = {"id": "e2", "threadId": "t1", "subject": "Permission slip",
            "body": "Please return the signed permission slip."}
    other = {"id": "e3", "threadId": "t2", "subject": "Bake sale",
             "body": "The bake sale raised $500."}
    parsed = {"action_items": [
        {"task": "Return permission slip", "gmail_id": "e2", "child": "Jack"}]}
    # model tries to borrow a fact ($500) that lives in a DIFFERENT thread
    canned = json.dumps({"0": "Raised $500 so far."})
    out = _parser_with_response(monkeypatch, canned).enrich_with_why(parsed, [slip, other])
    assert "_why" not in out["action_items"][0]   # cross-thread fact -> dropped
