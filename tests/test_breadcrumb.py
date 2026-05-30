"""Breadcrumb Part A: re-fetch aged-out source emails so the synthesis 'why'
can use the original/detailed email, and enrich_with_why now annotates
DB-resurfaced (coming_up) items too."""
import json

import main
import claude_parser
from claude_parser import ClaudeParser


class _Gmail:
    def __init__(self, boom=False):
        self.boom = boom
        self.calls = []

    def _get_email_details(self, mid):
        self.calls.append(mid)
        if self.boom:
            raise RuntimeError('boom')
        return {'id': mid, 'threadId': 't', 'subject': 's', 'sender': 'x', 'body': 'b'}


def test_refetch_pulls_aged_out_ids_from_all_lists():
    parsed = {
        'events': [{'title': 'R', 'gmail_id': 'aged'}],
        'coming_up': [{'title': 'C', 'source_email_id': 'aged2'}],   # resurfaced
        'action_items': [{'task': 'A', '_canonical_source_email_ids': ['aged3']}],
        'items_to_bring': [],
    }
    out = main._refetch_breadcrumb_emails(parsed, [{'id': 'have'}], _Gmail())
    assert {e['id'] for e in out} == {'have', 'aged', 'aged2', 'aged3'}


def test_refetch_skips_in_window_and_fails_open():
    g = _Gmail(boom=True)
    parsed = {'events': [{'title': 'E', 'gmail_id': 'have'},
                         {'title': 'R', 'gmail_id': 'aged'}],
              'coming_up': [], 'action_items': [], 'items_to_bring': []}
    out = main._refetch_breadcrumb_emails(parsed, [{'id': 'have'}], g)
    assert g.calls == ['aged']        # 'have' already in window -> not re-fetched
    assert out == [{'id': 'have'}]    # fetch failed -> fail-open to the scan set


def test_refetch_is_bounded():
    parsed = {'events': [{'title': str(i), 'gmail_id': f'g{i}'} for i in range(40)],
              'coming_up': [], 'action_items': [], 'items_to_bring': []}
    out = main._refetch_breadcrumb_emails(parsed, [], _Gmail(), limit=25)
    assert len(out) == 25


def _parser_with_response(monkeypatch, text):
    class _Resp:
        def __init__(self, t): self.content = [type('C', (), {'text': t})()]

    class _Msgs:
        def __init__(self, t): self._t = t
        def create(self, **k): return _Resp(self._t)

    class _Client:
        def __init__(self, t='{}', **kw): self.messages = _Msgs(t)

    monkeypatch.setattr(claude_parser.anthropic, 'Anthropic',
                        lambda **kw: _Client(text))
    return ClaudeParser(model='claude-sonnet-4-6')


def test_enrich_annotates_resurfaced_coming_up_item(monkeypatch):
    # A resurfaced give-cards item (coming_up, carries source_email_id) gets a
    # grounded 'why' from its origin email — the give-cards fix, end to end.
    parser = _parser_with_response(
        monkeypatch, json.dumps({"0": "In Room 1J by June 8."}))
    emails = [{'id': 'orig', 'threadId': 'O', 'subject': '1S Thank You Card',
               'body': 'Please drop cards in Room 1J by Monday, June 8.'}]
    parsed = {'events': [], 'action_items': [], 'items_to_bring': [],
              'coming_up': [{'title': 'Give cards to teachers (1J)',
                             'source_email_id': 'orig'}]}
    out = parser.enrich_with_why(parsed, emails)
    assert out['coming_up'][0].get('_why') == "In Room 1J by June 8."
