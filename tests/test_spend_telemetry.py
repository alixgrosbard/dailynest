"""Tests for the AI-cost accounting rewrite (cost plan Step G).

Covers claude_usage.py (provider inference, usage normalization, job
context, log/log_failure), oneshot_digest._messages_create's new
failure-logging wrap, database.py's claude_calls schema + rollup/daily
queries, llm_pricing.py's pure pricing math, spend_report.py's report
builders, and the privacy-copy vendor disclosures.

Uses a temp-file SQLite Database via DATABASE_PATH (the idiom every
tests/test_admin_*.py file uses), since claude_usage.log()/log_failure()
construct `Database()` with no args internally (lazy import).
"""

import json
import os
import sys
import threading
import time

import pytest
from tests.neutral_db import session as neutral_session

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_usage
import llm_pricing
import spend_report
from database import Database


@pytest.fixture(autouse=True)
def _clear_call_timer():
    """begin_call() state is thread-local and other tests in a wider run
    (e.g. an oneshot test that drives _messages_create) can leave a
    started clock behind on this thread; the one-shot timer test must not
    depend on run order."""
    claude_usage._local.call_started = None
    claude_usage._local.job = None
    yield
    claude_usage._local.call_started = None
    claude_usage._local.job = None


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'spend_test.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    return Database(db_path=path)


def _rows(db_instance, days=7):
    return db_instance.get_claude_spend_rollup(days=days)


# ---------------------------------------------------------------------------
# infer_provider
# ---------------------------------------------------------------------------

def test_infer_provider_grok():
    assert claude_usage.infer_provider('grok-4.6') == 'xai'
    assert claude_usage.infer_provider('grok') == 'xai'


def test_infer_provider_openai():
    assert claude_usage.infer_provider('gpt-5.6-sol') == 'openai'
    assert claude_usage.infer_provider('o1-preview') == 'openai'
    assert claude_usage.infer_provider('o3-mini') == 'openai'
    assert claude_usage.infer_provider('o4-mini') == 'openai'
    assert claude_usage.infer_provider('chatgpt-4o-latest') == 'openai'


def test_infer_provider_claude():
    assert claude_usage.infer_provider('claude-sonnet-4-6') == 'anthropic'
    assert claude_usage.infer_provider('claude-opus-4-7') == 'anthropic'


def test_infer_provider_unknown():
    assert claude_usage.infer_provider('') == ''
    assert claude_usage.infer_provider(None) == ''
    assert claude_usage.infer_provider('llama-3') == ''


# ---------------------------------------------------------------------------
# usage_fields
# ---------------------------------------------------------------------------

class _AnthropicUsage:
    def __init__(self):
        self.input_tokens = 100
        self.output_tokens = 50
        self.cache_read_input_tokens = 20
        self.cache_creation_input_tokens = 5


def test_usage_fields_anthropic_shaped():
    fields = claude_usage.usage_fields(_AnthropicUsage())
    assert fields['input_tokens'] == 100
    assert fields['output_tokens'] == 50
    assert fields['cache_read_tokens'] == 20
    assert fields['cache_write_tokens'] == 5
    assert fields['reasoning_tokens'] == 0
    assert fields['billed_usd'] is None


class _XaiUsage:
    """Anthropic-shaped usage object with xAI's extra billed-cost field
    riding pydantic v2's model_extra, matching the doc's described
    shape for the /v1/messages door."""
    def __init__(self):
        self.input_tokens = 10
        self.output_tokens = 5
        self.model_extra = {'cost_in_usd_ticks': 37756000}


def test_usage_fields_xai_billed_cost():
    fields = claude_usage.usage_fields(_XaiUsage())
    assert fields['billed_usd'] == pytest.approx(0.0037756, rel=1e-6)


class _Details:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _OpenAIUsage:
    def __init__(self):
        self.prompt_tokens = 200
        self.completion_tokens = 80
        self.prompt_tokens_details = _Details(cached_tokens=40)
        self.completion_tokens_details = _Details(reasoning_tokens=15)


def test_usage_fields_openai_shaped():
    fields = claude_usage.usage_fields(_OpenAIUsage())
    assert fields['input_tokens'] == 200
    assert fields['output_tokens'] == 80
    assert fields['cache_read_tokens'] == 40
    assert fields['reasoning_tokens'] == 15
    assert fields['billed_usd'] is None


class _BareUsage:
    def __init__(self):
        self.input_tokens = 7
        self.output_tokens = 3


def test_usage_fields_bare_object():
    fields = claude_usage.usage_fields(_BareUsage())
    assert fields['cache_read_tokens'] == 0
    assert fields['cache_write_tokens'] == 0
    assert fields['billed_usd'] is None


def test_usage_fields_none():
    fields = claude_usage.usage_fields(None)
    assert fields['input_tokens'] == 0
    assert fields['billed_usd'] is None


# ---------------------------------------------------------------------------
# thread-local job context + timing
# ---------------------------------------------------------------------------

def test_bind_job_and_current_job():
    assert claude_usage.current_job() == {}
    with claude_usage.bind_job('job-1', attempt=2, source_kind='scheduled'):
        job = claude_usage.current_job()
        assert job == {'job_id': 'job-1', 'attempt': 2,
                        'source_kind': 'scheduled'}
    assert claude_usage.current_job() == {}


def test_begin_call_elapsed_is_one_shot():
    assert claude_usage.elapsed_ms_since_begin() is None
    claude_usage.begin_call()
    time.sleep(0.01)
    elapsed = claude_usage.elapsed_ms_since_begin()
    assert elapsed is not None and elapsed >= 0
    # One-shot: reading it again with no new begin_call() is None again.
    assert claude_usage.elapsed_ms_since_begin() is None


# ---------------------------------------------------------------------------
# log()
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, model, usage=None):
        self.model = model
        self.usage = usage


def test_log_stores_served_model_and_provider_when_remapped(db):
    resp = _Resp('grok-4.6', usage=_BareUsage())
    claude_usage.log(resp, 'oneshot_digest.brief', model='claude-sonnet-4-6',
                      user_id=None)
    rows = _rows(db)
    assert len(rows) == 1
    row = rows[0]
    assert row['model'] == 'grok-4.6'
    assert row['provider'] == 'xai'
    # requested_model isn't in the rollup projection; check the raw table.
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT model, requested_model, provider FROM claude_calls')
        r = cur.fetchone()
        assert r[0] == 'grok-4.6'
        assert r[1] == 'claude-sonnet-4-6'
        assert r[2] == 'xai'


def test_log_legacy_positional_signature_still_works(db):
    resp = _Resp('claude-sonnet-4-6', usage=_BareUsage())
    # Exactly the ~30-call-site shape: log(response, caller, model, user_id)
    claude_usage.log(resp, 'claude_parser', 'claude-sonnet-4-6', None)
    rows = _rows(db)
    assert len(rows) == 1
    assert rows[0]['caller'] == 'claude_parser'


def test_log_no_usage_records_ok_no_usage(db):
    resp = _Resp('claude-sonnet-4-6', usage=None)
    claude_usage.log(resp, 'briefing', model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT outcome, input_tokens FROM claude_calls')
        r = cur.fetchone()
        assert r[0] == 'ok_no_usage'
        assert r[1] == 0


def test_log_never_raises_on_db_failure(monkeypatch):
    class _BoomDatabase:
        def __init__(self, *a, **kw):
            raise RuntimeError('db unavailable')

    import database
    monkeypatch.setattr(database, 'Database', _BoomDatabase)
    resp = _Resp('claude-sonnet-4-6', usage=_BareUsage())
    # Must not raise.
    claude_usage.log(resp, 'briefing', model='claude-sonnet-4-6')


# ---------------------------------------------------------------------------
# log_failure()
# ---------------------------------------------------------------------------

class _FakeAPITimeoutError(Exception):
    pass


class _FakeRateLimitError(Exception):
    pass


def test_log_failure_timeout(db):
    exc = _FakeAPITimeoutError('the request timed out')
    claude_usage.log_failure(exc, 'oneshot_digest.call_failed',
                              model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT outcome, error_class, input_tokens, billed_usd '
                    'FROM claude_calls')
        r = cur.fetchone()
        assert r[0] == 'timeout'
        assert r[1] == '_FakeAPITimeoutError'
        assert r[2] == 0
        assert r[3] is None


def test_log_failure_rate_limited(db):
    exc = _FakeRateLimitError('slow down')
    claude_usage.log_failure(exc, 'oneshot_digest.call_failed',
                              model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT outcome, error_class FROM claude_calls')
        r = cur.fetchone()
        assert r[0] == 'rate_limited'
        assert r[1] == '_FakeRateLimitError'


def test_log_failure_generic_error(db):
    exc = ValueError('boom')
    claude_usage.log_failure(exc, 'oneshot_digest.call_failed',
                              model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT outcome FROM claude_calls')
        assert cur.fetchone()[0] == 'error'


def test_log_failure_never_stores_exception_message(db):
    secret = 'the parent said their kid has a peanut allergy'
    exc = ValueError(secret)
    claude_usage.log_failure(exc, 'oneshot_digest.call_failed',
                              model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT * FROM claude_calls')
        cols = [c[0] for c in cur.description]
        row = dict(zip(cols, cur.fetchone()))
        for v in row.values():
            assert secret not in str(v)


def test_log_failure_picks_up_bound_job(db):
    with claude_usage.bind_job('job-42', attempt=2, source_kind='catch_up'):
        claude_usage.log_failure(ValueError('x'), 'oneshot_digest.call_failed',
                                  model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT job_id, attempt, source_kind FROM claude_calls')
        r = cur.fetchone()
        assert r[0] == 'job-42'
        assert r[1] == 2
        assert r[2] == 'catch_up'


def test_log_failure_never_raises_on_db_failure(monkeypatch):
    class _BoomDatabase:
        def __init__(self, *a, **kw):
            raise RuntimeError('db unavailable')

    import database
    monkeypatch.setattr(database, 'Database', _BoomDatabase)
    claude_usage.log_failure(ValueError('x'), 'oneshot_digest.call_failed',
                              model='claude-sonnet-4-6')


# ---------------------------------------------------------------------------
# oneshot_digest._messages_create wrap
# ---------------------------------------------------------------------------

def test_messages_create_logs_failure_and_reraises(db):
    import oneshot_digest

    class _RaisingClient:
        def __init__(self):
            self.messages = self

        def create(self, **kw):
            raise _FakeAPITimeoutError('timed out')

    with pytest.raises(_FakeAPITimeoutError):
        oneshot_digest._messages_create(
            _RaisingClient(), model='claude-sonnet-4-6', max_tokens=8)

    rows = _rows(db)
    assert len(rows) == 1
    assert rows[0]['caller'] == 'oneshot_digest.call_failed'
    assert rows[0]['failed_calls'] == 1


def test_messages_create_success_no_failure_row_and_sets_up_duration(db):
    import oneshot_digest

    class _OkClient:
        def __init__(self):
            self.messages = self

        def create(self, **kw):
            time.sleep(0.01)
            return _Resp('claude-sonnet-4-6', usage=_BareUsage())

    out = oneshot_digest._messages_create(
        _OkClient(), model='claude-sonnet-4-6', max_tokens=8)
    assert isinstance(out, _Resp)
    # No failure row yet — the success path logs via the caller's own
    # _log_oneshot_call, not _messages_create itself.
    assert _rows(db) == []

    # Simulate what a real caller does next: log the successful response.
    # elapsed_ms_since_begin() should have a value from _messages_create's
    # own begin_call(), proving duration flows through.
    claude_usage.log(out, 'oneshot_digest.brief', model='claude-sonnet-4-6')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT duration_ms FROM claude_calls')
        duration_ms = cur.fetchone()[0]
        assert duration_ms is not None
        assert duration_ms >= 0


def test_messages_create_temperature_retry_still_works():
    """The existing TypeError/temperature retry must be untouched."""
    import oneshot_digest

    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            if 'temperature' in kw:
                raise TypeError(
                    "Messages.create() got an unexpected keyword "
                    "argument 'temperature'")
            return 'ok'

    client = _Client()
    out = oneshot_digest._messages_create(
        client, model='claude-sonnet-4-6', temperature=0, max_tokens=8)
    assert out == 'ok'
    assert len(client.calls) == 2


def test_messages_create_cloudflare_blip_logs_the_failed_attempt(
        db, monkeypatch):
    """The one-shot Cloudflare 520 retry (main, 2026-09-15) and the
    failed-call telemetry (Step G) have to compose: the first attempt is
    a real failed call and gets its row, the retry then succeeds and adds
    no failure row."""
    import oneshot_digest

    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            if len(self.calls) == 1:
                raise Exception(
                    "Error code: 520 - {'error_code': 520, 'zone': "
                    "'api.x.ai', 'retryable': True, 'retry_after': 60, "
                    "'cloudflare': True}")
            return 'ok'

    waits = []
    monkeypatch.setattr(
        oneshot_digest.time, 'sleep', lambda s: waits.append(s))
    client = _Client()
    out = oneshot_digest._messages_create(
        client, model='grok-4.6', max_tokens=8)
    assert out == 'ok'
    assert len(client.calls) == 2
    assert waits == [60]
    rows = _rows(db)
    assert len(rows) == 1
    assert rows[0]['caller'] == 'oneshot_digest.call_failed'
    assert rows[0]['failed_calls'] == 1


def test_messages_create_cloudflare_blip_twice_logs_both_attempts(
        db, monkeypatch):
    import oneshot_digest

    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            raise Exception(
                "Error code: 520 - {'error_code': 520, 'zone': 'api.x.ai', "
                "'retryable': True, 'retry_after': 60, 'cloudflare': True}")

    monkeypatch.setattr(oneshot_digest.time, 'sleep', lambda s: None)
    with pytest.raises(Exception):
        oneshot_digest._messages_create(
            _Client(), model='grok-4.6', max_tokens=8)
    rows = _rows(db)
    assert sum(r['failed_calls'] for r in rows) == 2


# ---------------------------------------------------------------------------
# llm_pricing.estimate_usd / cost_basis / classify_caller
# ---------------------------------------------------------------------------

def test_estimate_usd_grok_cache_inside_input():
    # xAI: cache tokens are inside input_tokens, priced at cached_input.
    usd = llm_pricing.estimate_usd(
        'grok-4.6', input_tokens=1_000_000, output_tokens=0,
        cache_read_tokens=200_000)
    # 800k uncached @ $2.00/M + 200k cached @ $0.50/M
    expected = (800_000 / 1e6) * 2.00 + (200_000 / 1e6) * 0.50
    assert usd == pytest.approx(expected)


def test_estimate_usd_claude_cache_separate_from_input():
    # Anthropic: cache tokens are NOT subtracted from input_tokens.
    usd = llm_pricing.estimate_usd(
        'claude-sonnet-4-6', input_tokens=1_000_000, output_tokens=0,
        cache_read_tokens=200_000)
    expected = (1_000_000 / 1e6) * 3.0 + (200_000 / 1e6) * 0.30
    assert usd == pytest.approx(expected)


def test_estimate_usd_unknown_model_is_none():
    assert llm_pricing.estimate_usd('some-mystery-model-9000', 100, 50) is None


def test_estimate_usd_dated_snapshot_prefix_match():
    usd = llm_pricing.estimate_usd(
        'claude-sonnet-4-6-20260101', input_tokens=1_000_000, output_tokens=0)
    assert usd == pytest.approx(3.0)


def test_cost_basis_unknown_never_returns_zero():
    row = {'calls': 3, 'billed_calls': 0, 'billed_usd': None,
           'model': 'no-such-model', 'input_tokens': 100, 'output_tokens': 50}
    usd, basis = llm_pricing.cost_basis(row)
    assert usd is None
    assert basis == 'unknown'
    assert usd != 0


def test_cost_basis_billed():
    row = {'calls': 2, 'billed_calls': 2, 'billed_usd': 0.05,
           'model': 'grok-4.6', 'input_tokens': 100, 'output_tokens': 50}
    usd, basis = llm_pricing.cost_basis(row)
    assert usd == 0.05
    assert basis == 'billed'


def test_known_model_timeout_cost_is_unknown():
    """Reviewer's exact repro: a failed call names a model we HAVE a
    price for, but reported zero usage and no bill — must never
    estimate to $0."""
    row = {'model': 'grok-4.6', 'provider': 'xai', 'calls': 1,
           'failed_calls': 1, 'input_tokens': 0, 'output_tokens': 0,
           'billed_calls': 0, 'billed_usd': None}
    spend = spend_report.build_admin_spend([row])
    assert spend['rows'][0]['cost_usd'] is None
    assert spend['rows'][0]['basis'] == 'unknown'
    assert spend['rows'][0]['unknown_calls'] == 1
    assert spend['unknown_calls'] == 1
    assert spend['incomplete'] is True
    assert spend['total_usd'] == 0.0
    assert spend['provider_subtotals'][0]['basis_summary'] == 'unknown'


def test_mixed_row_prices_the_measured_calls_and_counts_the_rest_unknown():
    row = {'model': 'grok-4.6', 'provider': 'xai', 'calls': 3,
           'failed_calls': 1, 'billed_calls': 0, 'billed_usd': None,
           'input_tokens': 1000, 'output_tokens': 200, 'unknown_calls': 1}
    breakdown = llm_pricing.cost_breakdown(row)
    expected = llm_pricing.estimate_usd('grok-4.6', 1000, 200)
    assert breakdown['unknown_calls'] == 1
    assert breakdown['incomplete'] is True
    assert breakdown['basis'] == 'estimate'
    assert breakdown['usd'] == pytest.approx(expected)


def test_partially_billed_row_prices_billed_plus_estimate_not_billed():
    row = {'model': 'grok-4.6', 'provider': 'xai', 'calls': 2,
           'billed_calls': 1, 'billed_usd': 0.05, 'unknown_calls': 0,
           'unbilled_input_tokens': 1000, 'unbilled_output_tokens': 100,
           'unbilled_cache_read_tokens': 0, 'unbilled_cache_write_tokens': 0,
           'unbilled_reasoning_tokens': 0}
    breakdown = llm_pricing.cost_breakdown(row)
    expected_estimate = llm_pricing.estimate_usd('grok-4.6', 1000, 100)
    assert breakdown['basis'] == 'billed-partial'
    assert breakdown['usd'] == pytest.approx(0.05 + expected_estimate)

    spend = spend_report.build_admin_spend([row])
    assert spend['provider_subtotals'][0]['basis_summary'] == 'mixed'


def test_partially_billed_row_with_unknown_call_is_partial_in_subtotal():
    row = {'model': 'grok-4.6', 'provider': 'xai', 'calls': 3,
           'billed_calls': 1, 'billed_usd': 0.05, 'unknown_calls': 1,
           'unbilled_input_tokens': 500, 'unbilled_output_tokens': 50}
    spend = spend_report.build_admin_spend([row])
    subtotal = spend['provider_subtotals'][0]
    assert subtotal['basis_summary'] == 'partial'
    assert subtotal['unknown_calls'] == 1


def test_cost_breakdown_derives_unknown_when_rollup_column_is_absent():
    # No 'unknown_calls' key at all — the fallback path for a hand-built
    # row or one from before the SQL column shipped.
    row = {'model': 'grok-4.6', 'provider': 'xai', 'calls': 2,
           'billed_calls': 0, 'billed_usd': None, 'failed_calls': 1,
           'input_tokens': 500, 'output_tokens': 100}
    breakdown = llm_pricing.cost_breakdown(row)
    assert breakdown['unknown_calls'] == 1


def test_all_billed_row_is_billed_and_complete():
    row = {'model': 'grok-4.6', 'provider': 'xai', 'calls': 2,
           'billed_calls': 2, 'billed_usd': 0.10, 'input_tokens': 100,
           'output_tokens': 50}
    breakdown = llm_pricing.cost_breakdown(row)
    assert breakdown['basis'] == 'billed'
    assert breakdown['unknown_calls'] == 0
    assert breakdown['incomplete'] is False
    assert breakdown['usd'] == pytest.approx(0.10)


def test_cost_basis_estimate():
    row = {'calls': 2, 'billed_calls': 0, 'billed_usd': None,
           'model': 'claude-sonnet-4-6', 'input_tokens': 1_000_000,
           'output_tokens': 0}
    usd, basis = llm_pricing.cost_basis(row)
    assert usd == pytest.approx(3.0)
    assert basis == 'estimate'


@pytest.mark.parametrize('caller,expected', [
    ('oneshot_digest.call_failed', 'letter'),
    ('claude_parser', 'letter'),
    ('smart_scanner', 'letter'),
    ('parser_batch', 'letter'),
    ('digest_policy_gate.check', 'experiment'),
    ('resend_grader', 'experiment'),
    ('september_class_audit', 'experiment'),
    ('digest_spotcheck.review', 'experiment'),  # 'spotcheck' wins
    ('oneshot_digest.check', 'checker'),  # checker precedes letter
    ('invite_card.ocr', 'image'),
    ('first_letter_may1', 'first_letter'),
    ('school_lookback', 'first_letter'),
    ('briefing_generator', 'letter'),  # 'brief' is a letter needle
    ('blog_drafter', 'internal'),
    ('', 'internal'),
])
def test_classify_caller_representative(caller, expected):
    assert llm_pricing.classify_caller(caller) == expected


# ---------------------------------------------------------------------------
# get_claude_spend_rollup / get_claude_spend_daily
# ---------------------------------------------------------------------------

def test_rollup_and_daily_with_legacy_and_failed_rows(db):
    # A "legacy" row written before this shipped: NULL outcome, NULL
    # provider, no new columns at all — must count as ok / provider ''.
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO claude_calls (caller, model, input_tokens, "
            "output_tokens) VALUES (?, ?, ?, ?)",
            ('claude_parser', 'claude-sonnet-4-6', 10, 5))
        conn.commit()

    db.record_claude_call(
        'oneshot_digest.brief', 'grok-4.6', input_tokens=100,
        output_tokens=50, provider='xai', outcome='ok', billed_usd=0.01)
    db.record_claude_call(
        'oneshot_digest.call_failed', 'claude-sonnet-4-6', provider='xai',
        outcome='timeout')

    rollup = _rows(db)
    by_caller = {r['caller']: r for r in rollup}

    legacy = by_caller['claude_parser']
    assert legacy['provider'] == ''
    assert legacy['ok_calls'] == 1
    assert legacy['failed_calls'] == 0

    ok_row = by_caller['oneshot_digest.brief']
    assert ok_row['provider'] == 'xai'
    assert ok_row['billed_usd'] == pytest.approx(0.01)
    assert ok_row['billed_calls'] == 1

    failed_row = by_caller['oneshot_digest.call_failed']
    assert failed_row['failed_calls'] == 1
    assert failed_row['ok_calls'] == 0
    assert failed_row['billed_usd'] is None

    daily = db.get_claude_spend_daily(days=7)
    assert len(daily) == 3
    for row in daily:
        assert len(row['day']) == 10  # 'YYYY-MM-DD'
    total_calls = sum(r['calls'] for r in daily)
    assert total_calls == 3


def test_rollup_and_daily_expose_unknown_and_unbilled_columns(db):
    """End-to-end: one real ok call plus one no-usage failure, through
    the actual SQL, not a hand-built row."""
    db.record_claude_call('oneshot_digest.brief', 'grok-4.6',
                           input_tokens=100, output_tokens=50,
                           provider='xai', outcome='ok')
    claude_usage.log_failure(RuntimeError('boom'),
                              'oneshot_digest.call_failed',
                              model='grok-4.6')

    rollup = _rows(db)
    by_caller = {r['caller']: r for r in rollup}
    ok_row = by_caller['oneshot_digest.brief']
    assert ok_row['unknown_calls'] == 0
    assert ok_row['unbilled_input_tokens'] == 100

    failed_row = by_caller['oneshot_digest.call_failed']
    assert failed_row['unknown_calls'] == 1

    daily = db.get_claude_spend_daily(days=7)
    daily_by_caller = {r['caller']: r for r in daily}
    assert daily_by_caller['oneshot_digest.brief']['unbilled_input_tokens'] == 100
    assert daily_by_caller['oneshot_digest.call_failed']['unknown_calls'] == 1


def test_count_letters_sent_by_day(db):
    with neutral_session(db) as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO digest_history (user_id, sent_at) "
                    "VALUES (NULL, datetime('now'))")
        cur.execute("INSERT INTO digest_history (user_id, sent_at) "
                    "VALUES (NULL, datetime('now'))")
        conn.commit()
    letters = db.count_letters_sent_by_day(days=7)
    assert sum(letters.values()) == 2


# ---------------------------------------------------------------------------
# spend_report.build_report / build_admin_spend / render_html
# ---------------------------------------------------------------------------

def _daily_row(day, provider, caller, model, calls=1, ok_calls=1,
               failed_calls=0, timeout_calls=0, input_tokens=1000,
               output_tokens=500, cache_read_tokens=0, reasoning_tokens=0,
               billed_usd=None, billed_calls=0):
    return {
        'day': day, 'provider': provider, 'caller': caller, 'model': model,
        'calls': calls, 'ok_calls': ok_calls, 'failed_calls': failed_calls,
        'timeout_calls': timeout_calls, 'input_tokens': input_tokens,
        'output_tokens': output_tokens, 'cache_read_tokens': cache_read_tokens,
        'cache_write_tokens': 0, 'reasoning_tokens': reasoning_tokens,
        'billed_usd': billed_usd, 'billed_calls': billed_calls,
    }


def test_build_report_per_provider_totals_and_unknown():
    rows = [
        _daily_row('2026-09-01', 'xai', 'oneshot_digest.brief', 'grok-4.6',
                   input_tokens=1_000_000, output_tokens=100_000),
        _daily_row('2026-09-01', '', 'claude_parser', 'no-such-model'),
        _daily_row('2026-09-02', 'xai', 'oneshot_digest.brief', 'grok-4.6',
                   input_tokens=1_000_000, output_tokens=100_000),
    ]
    letters_by_day = {'2026-09-01': 5, '2026-09-02': 0}
    report = spend_report.build_report(rows, letters_by_day, days=7)

    assert 'xai' in report['provider_totals']
    xai_total = report['provider_totals']['xai']
    assert xai_total['calls'] == 2
    assert xai_total['estimate_usd'] is not None and xai_total['estimate_usd'] > 0

    legacy_total = report['provider_totals']['legacy (unknown)']
    assert legacy_total['calls'] == 1
    assert legacy_total['unknown_calls'] == 1
    assert legacy_total['estimate_usd'] is None

    # 0 letters that day -> estimate_per_letter_usd is None, never a
    # division by zero.
    assert report['per_day']['2026-09-02']['estimate_per_letter_usd'] is None
    # 5 letters -> a real per-letter figure.
    per_letter = report['per_day']['2026-09-01']['estimate_per_letter_usd']
    assert per_letter is not None and per_letter > 0

    # buckets: 'letter' bucket carries the oneshot_digest.brief calls.
    assert 'letter' in report['buckets']


def test_per_letter_counts_a_fully_billed_writer_call():
    # Reviewer repro (PR #429 re-review): a writer call the provider
    # billed in full used to contribute $0 to cost-per-letter because
    # the numerator summed only the list-price estimate for UNBILLED
    # calls. Billed dollars are real dollars; they belong in the numerator.
    row = {
        'day': '2026-09-15', 'provider': 'xai', 'caller': 'oneshot_digest',
        'model': 'grok-4.6', 'calls': 1, 'ok_calls': 1,
        'billed_calls': 1, 'billed_usd': 0.12,
        'input_tokens': 10000, 'output_tokens': 1000, 'unknown_calls': 0,
    }
    report = spend_report.build_report([row], {'2026-09-15': 1}, 1)
    day = report['per_day']['2026-09-15']
    assert day['estimate_per_letter_usd'] == pytest.approx(0.12)
    assert day['known_usd'] == pytest.approx(0.12)
    assert day['unknown_calls'] == 0
    assert day['incomplete'] is False
    # Two letters -> the billed charge is spread across them.
    report2 = spend_report.build_report([row], {'2026-09-15': 2}, 1)
    assert report2['per_day']['2026-09-15']['estimate_per_letter_usd'] == pytest.approx(0.06)


def test_per_letter_mixes_billed_and_estimated_without_double_counting():
    # Same day: one writer call billed by the provider at $0.12, a second
    # writer row the provider did NOT bill, priced off list at grok-4.6
    # rates (10k in / 1k out = $0.026), and one image read that failed
    # with no usage (unknown charge). Numerator = billed 0.12 + estimate
    # 0.026; the unknown call adds no dollars but marks the day incomplete.
    billed = {
        'day': '2026-09-15', 'provider': 'xai', 'caller': 'oneshot_digest',
        'model': 'grok-4.6', 'calls': 1, 'ok_calls': 1,
        'billed_calls': 1, 'billed_usd': 0.12,
        'input_tokens': 10000, 'output_tokens': 1000, 'unknown_calls': 0,
    }
    estimated = {
        'day': '2026-09-15', 'provider': 'xai', 'caller': 'oneshot_digest.brief',
        'model': 'grok-4.6', 'calls': 1, 'ok_calls': 1,
        'billed_calls': 0, 'billed_usd': None,
        'input_tokens': 10000, 'output_tokens': 1000, 'unknown_calls': 0,
    }
    unknown_image = {
        'day': '2026-09-15', 'provider': 'xai', 'caller': 'sms_ocr',
        'model': 'grok-4.6', 'calls': 1, 'ok_calls': 0, 'failed_calls': 1,
        'timeout_calls': 1, 'billed_calls': 0, 'billed_usd': None,
        'input_tokens': 0, 'output_tokens': 0, 'unknown_calls': 1,
    }
    expected_est = llm_pricing.estimate_usd('grok-4.6', 10000, 1000)
    assert expected_est == pytest.approx(0.026)

    report = spend_report.build_report(
        [billed, estimated, unknown_image], {'2026-09-15': 2}, 1)
    day = report['per_day']['2026-09-15']
    assert day['known_usd'] == pytest.approx(0.12 + expected_est)
    assert day['estimate_per_letter_usd'] == pytest.approx((0.12 + expected_est) / 2)
    assert day['unknown_calls'] == 1
    assert day['incomplete'] is True

    # Provider/grand totals agree with the per-letter numerator: billed
    # and estimated parts are disjoint (no call is in both).
    gt = report['grand_total']
    assert gt['billed_usd'] == pytest.approx(0.12)
    assert gt['estimate_usd'] == pytest.approx(expected_est)
    assert gt['unknown_calls'] == 1
    assert gt['incomplete'] is True

    html = spend_report.render_html(report)
    assert 'floor; incomplete' in html


def test_per_letter_includes_a_billed_first_letter_call():
    # Codex re-review of 50a63855: classify_caller is exclusive, so a
    # first-letter caller (oneshot_digest.may1, first_double_check#N) is
    # NOT inside the 'letter' bucket. The figure is labelled "ordinary +
    # first letters combined", so first_letter must be in the numerator.
    assert llm_pricing.classify_caller('oneshot_digest.may1') == 'first_letter'
    row = {
        'day': '2026-09-15', 'provider': 'xai',
        'caller': 'oneshot_digest.may1', 'model': 'grok-4.6',
        'calls': 1, 'ok_calls': 1, 'billed_calls': 1,
        'billed_usd': 0.12, 'input_tokens': 10000, 'output_tokens': 1000,
        'unknown_calls': 0,
    }
    day = spend_report.build_report([row], {'2026-09-15': 1}, 1)['per_day']['2026-09-15']
    assert day['estimate_per_letter_usd'] == pytest.approx(0.12)
    assert day['known_usd'] == pytest.approx(0.12)
    assert day['incomplete'] is False

    # An ordinary letter call the same day adds to it exactly once.
    ordinary = dict(row, caller='oneshot_digest')
    day2 = spend_report.build_report(
        [row, ordinary], {'2026-09-15': 2}, 1)['per_day']['2026-09-15']
    assert day2['known_usd'] == pytest.approx(0.24)
    assert day2['estimate_per_letter_usd'] == pytest.approx(0.12)


def test_per_letter_counts_an_unknown_cost_first_letter_call():
    row = {
        'day': '2026-09-15', 'provider': 'xai',
        'caller': 'oneshot_digest.first_double_check#1', 'model': 'grok-4.6',
        'calls': 1, 'ok_calls': 0, 'failed_calls': 1, 'timeout_calls': 1,
        'billed_calls': 0, 'billed_usd': None,
        'input_tokens': 0, 'output_tokens': 0, 'unknown_calls': 1,
    }
    assert llm_pricing.classify_caller(row['caller']) == 'first_letter'
    day = spend_report.build_report([row], {'2026-09-15': 1}, 1)['per_day']['2026-09-15']
    assert day['unknown_calls'] == 1
    assert day['incomplete'] is True
    assert day['estimate_per_letter_usd'] == 0.0


def test_per_letter_with_only_unknown_calls_is_zero_and_incomplete():
    # A day whose only relevant call has an unknown charge must not
    # read as a free letter without a warning.
    unknown = {
        'day': '2026-09-15', 'provider': 'xai', 'caller': 'oneshot_digest',
        'model': 'grok-4.6', 'calls': 1, 'ok_calls': 0, 'failed_calls': 1,
        'billed_calls': 0, 'billed_usd': None,
        'input_tokens': 0, 'output_tokens': 0, 'unknown_calls': 1,
    }
    report = spend_report.build_report([unknown], {'2026-09-15': 1}, 1)
    day = report['per_day']['2026-09-15']
    assert day['estimate_per_letter_usd'] == 0.0
    assert day['incomplete'] is True
    assert day['unknown_calls'] == 1
    html = spend_report.render_html(report)
    assert 'floor; incomplete' in html


def test_build_report_buckets_sum_to_grand_total_estimate():
    rows = [
        _daily_row('2026-09-01', 'xai', 'oneshot_digest.brief', 'grok-4.6'),
        _daily_row('2026-09-01', 'openai', 'digest_spotcheck.review',
                   'gpt-5.6-terra'),
    ]
    report = spend_report.build_report(rows, {}, days=7)
    grand_estimate = report['grand_total']['estimate_usd']
    bucket_sum = sum(
        (b.get('estimate_usd') or 0.0)
        for providers in report['buckets'].values()
        for b in providers.values())
    assert bucket_sum == pytest.approx(grand_estimate)


def test_daily_report_counts_no_usage_failures_as_unknown_not_zero():
    rows = [_daily_row('2026-09-05', 'xai', 'oneshot_digest.brief',
                        'grok-4.6', calls=1, ok_calls=0, failed_calls=1,
                        input_tokens=0, output_tokens=0, billed_usd=None,
                        billed_calls=0)]
    report = spend_report.build_report(rows, {}, days=7)
    day_bucket = report['by_provider_day']['xai']['2026-09-05']
    assert day_bucket['unknown_calls'] == 1
    # The only call that day is unknown-priced, so the bucket has
    # nothing priced at all -> estimate_usd is None, not 0.0.
    assert day_bucket['estimate_usd'] is None

    html_out = spend_report.render_html(report)
    assert ('incomplete' in html_out) or ('unknown' in html_out)
    assert '$0.00' not in html_out


def test_render_html_shows_unknown_never_zero_dollars():
    rows = [_daily_row('2026-09-01', '', 'claude_parser', 'no-such-model')]
    report = spend_report.build_report(rows, {}, days=7)
    html_out = spend_report.render_html(report)
    assert 'unknown' in html_out
    assert ('\\$' + '0.000') not in html_out


def test_build_admin_spend_rows_and_totals():
    rows = [
        {'provider': 'xai', 'caller': 'oneshot_digest.brief',
         'model': 'grok-4.6', 'calls': 2, 'failed_calls': 0,
         'input_tokens': 1_000_000, 'output_tokens': 100_000,
         'cache_read_tokens': 0, 'cache_write_tokens': 0,
         'reasoning_tokens': 0, 'ok_calls': 2, 'billed_usd': None,
         'billed_calls': 0},
        {'provider': '', 'caller': 'claude_parser', 'model': 'no-such-model',
         'calls': 1, 'failed_calls': 1, 'input_tokens': 10,
         'output_tokens': 5, 'cache_read_tokens': 0, 'cache_write_tokens': 0,
         'reasoning_tokens': 0, 'ok_calls': 0, 'billed_usd': None,
         'billed_calls': 0},
    ]
    spend = spend_report.build_admin_spend(rows, window_days=7)
    assert spend['total_calls'] == 3
    assert spend['unknown_calls'] == 1
    assert spend['failed_calls'] == 1
    assert spend['total_usd'] > 0
    providers = {p['provider'] for p in spend['provider_subtotals']}
    assert 'xai' in providers


# ---------------------------------------------------------------------------
# Privacy copy
# ---------------------------------------------------------------------------

def test_privacy_page_names_all_vendors():
    path = os.path.join(os.path.dirname(__file__), '..',
                         'templates', 'privacy.html')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    for vendor in ('xAI', 'Anthropic', 'OpenAI', 'Resend', 'Twilio', 'Stripe'):
        assert vendor in text, f'{vendor} missing from privacy.html'
    assert 'Anthropic does not retain API inputs' not in text
