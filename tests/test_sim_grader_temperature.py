"""Opus-class graders REJECT the `temperature` parameter (2026-07-26).

Root cause it guards: Amendment A1 moved the sim grader to Opus on 2026-07-25.
The grader is pinned to DEFAULT_GRADER_TEMPERATURE=0.0 for run-to-run
determinism. Opus-class models 400 on ANY temperature ('`temperature` is
deprecated for this model'), so every grade call started failing and the
scoreboard went dark. The fix omits the temperature kwarg for graders that
don't accept it, while leaving the Sonnet path (temperature=0.0) untouched so
determinism is preserved where the API still allows it.

These tests are network-free: `_default_grade_batch` takes an injectable fake
client that captures the create() kwargs, and the run-level tests inject the
grade_batch seam / patch config so no Anthropic call is made.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sim_september
from database import Database


# ---------------------------------------------------------------------------
# (a) _model_accepts_temperature classifies Opus vs everything else.
# ---------------------------------------------------------------------------
def test_model_accepts_temperature_rejects_opus_accepts_others():
    accepts = sim_september._model_accepts_temperature
    # Opus-class (any N-M) rejects temperature.
    assert accepts('claude-opus-4-7') is False
    assert accepts('claude-opus-4-8') is False
    assert accepts('CLAUDE-OPUS-5') is False
    assert accepts('claude-opus-4-7[1m]') is False
    # Everything else that still documents temperature accepts it.
    assert accepts('claude-sonnet-4-6') is True
    assert accepts('claude-haiku-4-5-20251001') is True
    assert accepts(None) is True  # nothing to reject on -> pass through as True
    assert accepts('') is True
    # Reasoning / Grok / GPT families 400 on temperature too.
    assert accepts('gpt-5.6-sol') is False
    assert accepts('grok-4.6') is False


# ---------------------------------------------------------------------------
# Fake anthropic client that captures the messages.create() kwargs so we can
# assert whether `temperature` was sent.
# ---------------------------------------------------------------------------
class _FakeResp:
    class _Block:
        text = '{"emails": []}'
    content = [_Block()]


class _CapturingClient:
    def __init__(self):
        self.captured_kwargs = None

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.captured_kwargs = kwargs
            return _FakeResp()

    @property
    def messages(self):
        return _CapturingClient._Messages(self)


_ENTRIES = [{'subject': 'Picture Day', 'sender': 'x@dalton.org',
             'body': 'Picture day Sept 12', 'extracted': {}}]


# ---------------------------------------------------------------------------
# (b) Opus grader: temperature is OMITTED from the API call entirely.
# ---------------------------------------------------------------------------
def test_default_grade_batch_omits_temperature_for_opus():
    client = _CapturingClient()
    # Caller decides: for Opus it passes temperature=None (the omit path).
    sim_september._default_grade_batch(
        _ENTRIES, 'claude-opus-4-7', client=client, temperature=None)
    assert 'temperature' not in client.captured_kwargs
    assert client.captured_kwargs['model'] == 'claude-opus-4-7'


# ---------------------------------------------------------------------------
# (c) Sonnet grader: temperature IS sent as 0.0 (determinism preserved).
# ---------------------------------------------------------------------------
def test_default_grade_batch_sends_temperature_for_sonnet():
    client = _CapturingClient()
    sim_september._default_grade_batch(
        _ENTRIES, 'claude-sonnet-4-6', client=client, temperature=0.0)
    assert client.captured_kwargs.get('temperature') == 0.0


# ---------------------------------------------------------------------------
# Run-level fixtures (mirror test_sim_grader_loudness.py).
# ---------------------------------------------------------------------------
@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.set_user_priorities(uid, priorities=['medical'],
                           watch_keywords=['piano'], skip_topics=['galas'])
    db.add_child(uid, name='Jack', school='Dalton School', grade=3)
    db.add_watched_sender(uid, 'newsletter@dalton.org', label='Dalton')
    return db, uid


_META = [
    {'id': 'm1', 'sender': 'newsletter@dalton.org',
     'subject': 'Picture Day Sept 12', 'snippet': 'Picture day', 'date': ''},
]
_FULL = {
    'm1': {'id': 'm1', 'sender': 'newsletter@dalton.org',
           'subject': 'Picture Day Sept 12',
           'body': 'Picture day is September 12 for all grades.'},
}


def _fake_fetch_metadata(query, cap):
    return list(_META)[:cap]


def _fake_fetch_full(scanner, ids):
    return [_FULL[i] for i in ids if i in _FULL]


def _fake_classify(scanner, meta):
    auto, verdicts = [], {}
    for m in meta:
        auto.append(m['id'])
        verdicts[m['id']] = ('captured', 'school_token', None,
                             m.get('sender'), m.get('subject'))
    return auto, [], verdicts


def _fake_parse(parser, chunk):
    events = []
    for i, em in enumerate(chunk, 1):
        if 'picture day' in (em.get('subject') or '').lower():
            events.append({
                'title': 'Picture Day', 'date': '2025-09-12',
                'child': 'Family', 'source_email_num': i,
                'source_subject': em.get('subject')})
    return {'events': events, 'action_items': []}


def _grade_ok(entries, model):
    emails = []
    for i, e in enumerate(entries, 1):
        ideal_events = []
        if 'picture day' in (e.get('subject') or '').lower():
            ideal_events = [{'title': 'Picture Day', 'date': '2025-09-12',
                             'kid': 'Family'}]
        emails.append({'email_index': i, 'ideal_events': ideal_events,
                       'ideal_tasks': [],
                       'findings': [{'class': 'OK', 'detail': 'ok'}]})
    return {'emails': emails}


def _run(db, uid, tmp_path, grade_batch, patch_config=None, monkeypatch=None):
    if patch_config is not None:
        import main
        base = main.load_config()

        def _patched():
            cfg = dict(base)
            claude = dict(cfg.get('claude', {}) or {})
            claude.update(patch_config)
            cfg['claude'] = claude
            return cfg
        monkeypatch.setattr(main, 'load_config', _patched)
    return sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )


# ---------------------------------------------------------------------------
# (b') Run-level: default Opus grader records grader_temperature_sent == None.
# ---------------------------------------------------------------------------
def test_run_with_opus_grader_records_temperature_omitted(real_db, tmp_path):
    db, uid = real_db
    result = _run(db, uid, tmp_path, _grade_ok)  # default grader is opus-4-7
    assert 'opus' in result['grader_model'].lower()
    assert result['grader_temperature_sent'] is None
    assert result['summary']['grader']['grader_temperature_sent'] is None


# ---------------------------------------------------------------------------
# (c') Run-level: a Sonnet grader records grader_temperature_sent == 0.0.
# ---------------------------------------------------------------------------
def test_run_with_sonnet_grader_records_temperature_sent(
        real_db, tmp_path, monkeypatch):
    db, uid = real_db
    result = _run(db, uid, tmp_path, _grade_ok,
                  patch_config={'sim_grader_model': 'claude-sonnet-4-6',
                                # keep the parser distinct so A1 fallback check
                                # doesn't reject (parser stays sonnet-4-6 too,
                                # but grader_fallback_model is unset, so fine).
                                'model': 'claude-sonnet-4-6'},
                  monkeypatch=monkeypatch)
    assert result['grader_model'] == 'claude-sonnet-4-6'
    assert result['grader_temperature_sent'] == 0.0
    assert result['summary']['grader']['grader_temperature_sent'] == 0.0


# ---------------------------------------------------------------------------
# (d) The exact 400 'temperature is deprecated' error still fails LOUD — the
#     loudness path is unaffected by this change.
# ---------------------------------------------------------------------------
def test_temperature_deprecated_400_still_fails_loud(real_db, tmp_path):
    db, uid = real_db

    def _raises_400(entries, model):
        raise RuntimeError(
            "Error code: 400 - {'type': 'invalid_request_error', "
            "'message': '`temperature` is deprecated for this model.'}")

    result = _run(db, uid, tmp_path, _raises_400)
    assert result['grading_status'] == 'failed'
    assert result['grade_batch_failures'] > 0
    assert 'temperature' in (result['grader_error'] or '')
    assert result['summary']['hit_rate_v2'] is None
    assert result['summary']['precision'] is None


# ---------------------------------------------------------------------------
# (e) Happy-path scoring math is unchanged by this commit.
# ---------------------------------------------------------------------------
def test_happy_path_scoring_unchanged(real_db, tmp_path):
    db, uid = real_db
    result = _run(db, uid, tmp_path, _grade_ok)
    assert result['grading_status'] == 'ok'
    assert result['grade_batch_failures'] == 0
    s = result['summary']
    assert s['grading_status'] == 'ok'
    assert s['should_have_ideal_items'] >= 1
    assert s['hit_rate_v2'] == 1.0
