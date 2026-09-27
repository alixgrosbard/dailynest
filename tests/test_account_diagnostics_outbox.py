import account_diagnostics as ad


def test_collection_failure_releases_lease_and_can_retry(temp_db, monkeypatch):
    monkeypatch.setattr(ad, 'DIAGNOSTIC_QUEUE', (('retry-collect', 'nobody@example.com'),))
    calls = []

    def fail_once(db, email):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('read failed')
        return {'queried_email': email, 'user_found': False,
                'variants_tried': [], 'verdict': 'User not found',
                'user': {}, 'household': {}, 'jobs': [],
                'last_digest_sent_at': None, 'token_row_exists': False,
                'token_updated_at': None, 'processed_30d': 0}

    monkeypatch.setattr(ad, 'gather_account_diagnostic', fail_once)
    first = ad.process_queued_diagnostics(
        temp_db, send=lambda *_: {'id': 'test-receipt'})
    assert first['errors'] == 1
    second = ad.process_queued_diagnostics(
        temp_db, send=lambda *_: {'id': 'test-receipt'})
    assert second['sent'] == 1
    assert len(calls) == 2


def test_queued_report_retries_without_recollecting(temp_db, monkeypatch):
    monkeypatch.setattr(ad, 'DIAGNOSTIC_QUEUE', (('durable', 'nobody@example.com'),))
    gathers = []
    monkeypatch.setattr(
        ad, 'gather_account_diagnostic',
        lambda db, email: gathers.append(email) or {
            'queried_email': email, 'user_found': False, 'variants_tried': [],
            'verdict': 'User not found', 'user': {}, 'household': {},
            'jobs': [], 'last_digest_sent_at': None, 'token_row_exists': False,
            'token_updated_at': None, 'processed_30d': 0})
    attempts = []

    def flaky(subject, body):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError('provider down')
        return {'id': 'test-receipt'}

    first = ad.process_queued_diagnostics(temp_db, send=flaky)
    assert first['errors'] == 1
    second = ad.process_queued_diagnostics(temp_db, send=flaky)
    assert second['sent'] == 1
    assert len(gathers) == 1
    assert len(attempts) == 2


def test_historical_diagnostic_claim_is_not_recollected_or_replayed(
        temp_db, monkeypatch):
    key = 'legacy-june'
    monkeypatch.setattr(ad, 'DIAGNOSTIC_QUEUE', ((key, 'nobody@example.com'),))
    assert temp_db.claim_code_test_send(f'diag:{key}', 'nobody@example.com')
    monkeypatch.setattr(
        ad, 'gather_account_diagnostic',
        lambda *_: (_ for _ in ()).throw(AssertionError('must not gather')))
    out = ad.process_queued_diagnostics(
        temp_db, send=lambda *_: (_ for _ in ()).throw(
            AssertionError('must not send')))
    assert out['skipped'] == 1
    assert out['sent'] == 0


def test_historical_render_claim_is_not_recollected_or_replayed(
        temp_db, monkeypatch):
    key = 'legacy-render-june'
    monkeypatch.setattr(ad, 'RENDER_PROBE_QUEUE',
                        ((key, 'nobody@example.com'),))
    assert temp_db.claim_code_test_send(f'diag:{key}', 'nobody@example.com')
    monkeypatch.setattr(
        ad, 'gather_render_probe',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError('must not probe')))
    out = ad.process_queued_render_probes(
        temp_db, send=lambda *_: (_ for _ in ()).throw(
            AssertionError('must not send')))
    assert out['skipped'] == 1
    assert out['sent'] == 0
