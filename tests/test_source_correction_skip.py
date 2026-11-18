"""A bad citation no longer buys a second paid writer call."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od


def test_switch_default_on_and_off(monkeypatch):
    monkeypatch.delenv('SOURCE_CORRECTION_SKIP', raising=False)
    assert od.source_correction_skipped()
    for v in ('0', 'false', 'No', 'off'):
        monkeypatch.setenv('SOURCE_CORRECTION_SKIP', v)
        assert not od.source_correction_skipped()
    monkeypatch.setenv('SOURCE_CORRECTION_SKIP', '1')
    assert od.source_correction_skipped()


def _case():
    import json
    from types import SimpleNamespace
    import oneshot_source_binding as sb
    emails = [{'gmail_id': 'gmail-root-1', 'subject': 'September information',
               'sender': 'School Office <office@example.org>',
               'body': 'Picture Day is on 2026-09-18.'}]
    registry = sb.build_registry(emails, 'parent@example.com')
    root = next(e for e in registry.entries if not e.parent_ref)
    bad = {
        'events': [{'title': 'Stored event', 'source_kind': 'memory',
                    'item_id': 'missing-memory-id',
                    'source_email_id': 'missing-source'}],
        'action_items': [],
        'source_groups': [{
            'source_ref': root.source_ref,
            'events': [{'title': 'School pictures', 'date': '2026-09-18',
                        'source_evidence': {'identity': 'Picture Day',
                                            'date': '2026-09-18'}}],
            'action_items': []}],
    }
    resp = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    return emails, bad, resp, root


def _run(monkeypatch):
    emails, bad, resp, root = _case()
    calls = []

    def fake_create(_client, **kw):
        calls.append(kw)
        return resp  # an unusable retry: same invalid reply
    monkeypatch.setattr(od, '_messages_create', fake_create)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    parsed, used, used_data = od._normalize_and_bind_sources(
        bad, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', resp, 'test', True)
    return parsed, used, calls, root, resp


def test_default_makes_no_second_call_and_keeps_rows(monkeypatch):
    monkeypatch.delenv('SOURCE_CORRECTION_SKIP', raising=False)
    parsed, used, calls, root, resp = _run(monkeypatch)
    assert calls == []
    assert used is resp
    titles = sorted(r['title'] for r in parsed['events'])
    assert titles == ['School pictures', 'Stored event']
    valid = next(r for r in parsed['events'] if r['title'] == 'School pictures')
    invalid = next(r for r in parsed['events'] if r['title'] == 'Stored event')
    assert valid['source_email_id'] == 'gmail-root-1'
    assert valid['_source_binding_ref'] == root.source_ref
    assert not invalid.get('_source_binding_ref')


def test_switch_zero_restores_the_second_call(monkeypatch):
    monkeypatch.setenv('SOURCE_CORRECTION_SKIP', '0')
    parsed, used, calls, root, resp = _run(monkeypatch)
    assert len(calls) == 1
    assert 'COMPLETE JSON' in calls[0]['messages'][-1]['content']
    assert sorted(r['title'] for r in parsed['events']) == [
        'School pictures', 'Stored event']
