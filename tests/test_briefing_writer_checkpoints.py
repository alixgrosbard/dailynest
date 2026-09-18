from datetime import datetime, timezone

import oneshot_digest
from briefing_checkpoints import CheckpointContext, Checkpoints
from database import Database


def _context(tmp_path):
    path = tmp_path / 'writer.db'
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        'family-a', datetime(2026, 9, 11, 15, tzinfo=timezone.utc),
        'daily', 1, 'writer', input_manifest={'v': 1},
        pipeline_version='writer-test-v1')
    assert claim.acquired
    return CheckpointContext(store, claim.build_id, claim.lease_token)


def test_completed_writer_chunk_is_reused(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(oneshot_digest, 'build_oneshot_prompt',
                        lambda *a, **k: 'prompt')
    monkeypatch.setattr(oneshot_digest, '_messages_create',
                        lambda *a, **k: calls.append('model') or {'ok': True})
    monkeypatch.setattr(oneshot_digest, '_extract_json_or_nudge',
                        lambda *a, **k: ({'summary': 'saved', 'events': [],
                                          'action_items': []}, a[3]))
    monkeypatch.setattr(oneshot_digest, '_normalize_parsed',
                        lambda data, children, one_brain=None,
                        memory_snapshot=None: dict(data))
    monkeypatch.setattr(oneshot_digest, 'attach_source_from_emails',
                        lambda parsed, emails, **kwargs: parsed)
    monkeypatch.setattr(oneshot_digest, '_log_oneshot_call', lambda *a, **k: None)
    ctx = _context(tmp_path)
    kwargs = dict(user={'id': 'u', 'email': 'x@example.org'}, children=[],
                  emails=[{'gmail_id': 'm1', 'body': 'hello'}],
                  today_iso='2026-09-11', client=object(), model='cheap',
                  user_id='u', checkpoint_context=ctx)
    first = oneshot_digest._brief_chunk(**kwargs)
    second = oneshot_digest._brief_chunk(**kwargs)
    assert first == second
    assert calls == ['model']


def test_writer_input_change_invalidates_checkpoint(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(oneshot_digest, 'build_oneshot_prompt', lambda *a, **k: 'p')
    monkeypatch.setattr(oneshot_digest, '_messages_create',
                        lambda *a, **k: calls.append('model') or {})
    monkeypatch.setattr(oneshot_digest, '_extract_json_or_nudge',
                        lambda *a, **k: ({'summary': 'ok'}, a[3]))
    monkeypatch.setattr(oneshot_digest, '_normalize_parsed',
                        lambda data, children, one_brain=None,
                        memory_snapshot=None: dict(data))
    monkeypatch.setattr(oneshot_digest, 'attach_source_from_emails',
                        lambda parsed, emails, **kwargs: parsed)
    monkeypatch.setattr(oneshot_digest, '_log_oneshot_call', lambda *a, **k: None)
    ctx = _context(tmp_path)
    base = dict(user={'id': 'u', 'email': 'x@example.org'}, children=[],
                today_iso='2026-09-11', client=object(), model='cheap',
                user_id='u', checkpoint_context=ctx)
    oneshot_digest._brief_chunk(emails=[{'gmail_id': 'm1', 'body': 'one'}], **base)
    oneshot_digest._brief_chunk(emails=[{'gmail_id': 'm1', 'body': 'two'}], **base)
    assert calls == ['model', 'model']
