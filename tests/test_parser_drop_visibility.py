"""V1 (audit 2026-05-29): a parser batch that errors or returns truncated
JSON must not vanish SILENTLY. Before, both paths dropped a whole ~10-email
batch with only a stdout print and no durable record, so a parent could get a
digest missing a permission slip / RSVP and nobody would know. The fix records
the dropped Gmail ids on parser._dropped_email_ids and emits a greppable
[parser] DROPPED_BATCH / TRUNCATED_BATCH marker. (Split-retry recovery is a
documented follow-up.)
"""
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from claude_parser import ClaudeParser


def _make_parser():
    # ANTHROPIC_API_KEY is a dummy in the test env; the client is never
    # actually called (we stub _parse_batch / messages.create).
    return ClaudeParser(model='claude-sonnet-4-6')


def test_batch_exception_records_dropped_ids_not_silent(monkeypatch):
    p = _make_parser()

    def boom(batch):
        raise ValueError('transient API error')

    monkeypatch.setattr(p, '_parse_batch', boom)
    emails = [
        {'id': 'm1', 'subject': 'Permission slip', 'sender': 's', 'body': 'short'},
        {'id': 'm2', 'subject': 'RSVP', 'sender': 's', 'body': 'short'},
    ]
    result = p.parse_emails(emails)
    # The run completes (digest still sends) ...
    assert isinstance(result, dict)
    # ... but the drop is now DURABLE, not silent.
    assert set(p._dropped_email_ids) == {'m1', 'm2'}


def test_truncated_json_records_dropped_ids(monkeypatch):
    p = _make_parser()
    # Stub the model call to return truncated (invalid) JSON with the
    # max_tokens stop reason — the real-world truncation case. A SINGLE email
    # that overruns can't be split further, so the split-retry floor records
    # it as dropped (finding #8).
    resp = MagicMock()
    content = MagicMock()
    content.text = '{"events": [{"title": "Field tri'  # cut off mid-JSON
    resp.content = [content]
    resp.stop_reason = 'max_tokens'
    p.client = MagicMock()
    p.client.messages.create.return_value = resp

    out = p._parse_batch([
        {'id': 'mX', 'subject': 'Newsletter', 'sender': 'news@ecfs.org',
         'body': 'lots of content', 'date': '2026-05-29'},
    ])
    # Degrades gracefully to an empty (valid) result (all list keys empty) ...
    assert all(out.get(k) == [] for k in ClaudeParser._BATCH_LIST_KEYS)
    # ... and the single-email overflow is recorded, not silent.
    assert 'mX' in p._dropped_email_ids


def test_clean_run_records_no_drops(monkeypatch):
    p = _make_parser()

    def ok(batch):
        return {'events': [], 'action_items': [],
                'schedule_changes': [], 'items_to_bring': []}

    monkeypatch.setattr(p, '_parse_batch', ok)
    p.parse_emails([{'id': 'm1', 'subject': 's', 'sender': 'x', 'body': 'short'}])
    assert p._dropped_email_ids == []
