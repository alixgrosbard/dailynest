"""Account diagnostics (account_diagnostics.py): verdict lines, the
user-not-found path, exactly-once claims, and the no-secrets guarantee."""

import account_diagnostics as ad


QUEUED = 'carraway.heather@gmail.com'


def _seed_user(db, email=QUEUED):
    uid = db.create_user(email, f'g-{email}', 'Heather C')
    return uid


def _seed_failing_jobs(db, uid, n=3, error='Gmail token refresh failed: invalid_grant'):
    for _ in range(n):
        job_id = db.create_digest_job(uid, trigger_source='scheduled')
        db.complete_digest_job(job_id, status='failed', error=error)


def _seed_token_row(db, uid):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
            "VALUES (?, ?, ?)",
            (uid, 'SECRET_ACCESS_TOKEN_VALUE_xyz', 'SECRET_REFRESH_TOKEN_abc'))


class TestVerdicts:
    def test_failing_jobs_verdict_names_the_error(self, temp_db):
        uid = _seed_user(temp_db)
        _seed_token_row(temp_db, uid)
        _seed_failing_jobs(temp_db, uid)
        diag = ad.gather_account_diagnostic(temp_db, QUEUED)
        assert diag['user_found']
        assert 'failing since' in diag['verdict']
        assert 'invalid_grant' in diag['verdict']

    def test_no_jobs_verdict_blames_scheduler(self, temp_db):
        uid = _seed_user(temp_db)
        _seed_token_row(temp_db, uid)
        diag = ad.gather_account_diagnostic(temp_db, QUEUED)
        assert 'No digest jobs' in diag['verdict']
        assert "scheduler isn't picking her up" in diag['verdict']

    def test_inactive_account_verdict(self, temp_db):
        uid = _seed_user(temp_db)
        temp_db.update_user(uid, is_active=0)
        diag = ad.gather_account_diagnostic(temp_db, QUEUED)
        assert 'inactive' in diag['verdict']

    def test_missing_token_verdict(self, temp_db):
        uid = _seed_user(temp_db)
        job_id = temp_db.create_digest_job(uid, trigger_source='scheduled')
        temp_db.complete_digest_job(job_id, status='success')
        diag = ad.gather_account_diagnostic(temp_db, QUEUED)
        assert 'token' in diag['verdict'].lower()
        assert diag['token_row_exists'] is False

    def test_user_not_found_lists_variants(self, temp_db):
        diag = ad.gather_account_diagnostic(temp_db, QUEUED)
        assert not diag['user_found']
        assert 'User not found' in diag['verdict']
        assert 'heather.carraway@gmail.com' in diag['verdict']

    def test_variant_lookup_matches_swapped_local_part(self, temp_db):
        _seed_user(temp_db, email='heather.carraway@gmail.com')
        diag = ad.gather_account_diagnostic(temp_db, QUEUED)
        assert diag['user_found']
        assert diag['matched_email'] == 'heather.carraway@gmail.com'


class TestEmailComposition:
    def test_verdict_leads_the_body(self, temp_db):
        uid = _seed_user(temp_db)
        _seed_failing_jobs(temp_db, uid)
        subject, body = ad.compose_diagnostic_email(
            ad.gather_account_diagnostic(temp_db, QUEUED))
        assert subject == f'Account diagnostic: {QUEUED}'
        assert body.startswith('VERDICT:')

    def test_body_carries_the_trail(self, temp_db):
        uid = _seed_user(temp_db)
        _seed_token_row(temp_db, uid)
        _seed_failing_jobs(temp_db, uid)
        _, body = ad.compose_diagnostic_email(
            ad.gather_account_diagnostic(temp_db, QUEUED))
        assert 'DIGEST JOBS' in body
        assert 'failed' in body
        assert 'scheduled' in body
        assert 'GOOGLE TOKEN' in body
        assert 'PROCESSED EMAILS' in body

    def test_email_contains_no_token_values(self, temp_db):
        uid = _seed_user(temp_db)
        _seed_token_row(temp_db, uid)
        _seed_failing_jobs(temp_db, uid)
        _, body = ad.compose_diagnostic_email(
            ad.gather_account_diagnostic(temp_db, QUEUED))
        assert 'SECRET_ACCESS_TOKEN_VALUE_xyz' not in body
        assert 'SECRET_REFRESH_TOKEN_abc' not in body
        assert 'row exists: yes' in body

    def test_not_found_email_reports_rather_than_guesses(self, temp_db):
        subject, body = ad.compose_diagnostic_email(
            ad.gather_account_diagnostic(temp_db, QUEUED))
        assert 'User not found' in body
        assert 'USER\n' not in body  # no fabricated user section


class TestProcessor:
    def test_sends_once_then_skips(self, temp_db, monkeypatch):
        uid = _seed_user(temp_db)
        _seed_failing_jobs(temp_db, uid)
        monkeypatch.setattr(ad, 'DIAGNOSTIC_QUEUE', (('d-1', QUEUED),))
        sent = []
        s1 = ad.process_queued_diagnostics(
            db=temp_db, send=lambda subj, body: (sent.append((subj, body)) or {'id': 'test-receipt'}))
        s2 = ad.process_queued_diagnostics(
            db=temp_db, send=lambda subj, body: (sent.append((subj, body)) or {'id': 'test-receipt'}))
        assert s1['sent'] == 1 and s2['sent'] == 0 and s2['skipped'] == 1
        assert len(sent) == 1
        assert sent[0][0] == f'Account diagnostic: {QUEUED}'
        assert 'invalid_grant' in sent[0][1]

    def test_user_not_found_still_sends_report(self, temp_db, monkeypatch):
        monkeypatch.setattr(ad, 'DIAGNOSTIC_QUEUE', (('d-2', QUEUED),))
        sent = []
        s = ad.process_queued_diagnostics(
            db=temp_db, send=lambda subj, body: (sent.append(body) or {'id': 'test-receipt'}))
        assert s['sent'] == 1
        assert 'User not found' in sent[0]

    def test_claim_namespace_does_not_collide_with_test_sends(self, temp_db):
        # A code test send claim on the same key string must not block the
        # diagnostic ('diag:' prefix) and vice versa.
        assert temp_db.claim_code_test_send('k-x', QUEUED) is True
        assert temp_db.claim_code_test_send('diag:k-x', QUEUED) is True

    def test_send_error_contained(self, temp_db, monkeypatch):
        _seed_user(temp_db)
        monkeypatch.setattr(ad, 'DIAGNOSTIC_QUEUE',
                            (('d-3a', QUEUED), ('d-3b', QUEUED)))
        calls = []

        def boom(subj, body):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('resend down')
            return {'id': 'test-receipt'}

        s = ad.process_queued_diagnostics(db=temp_db, send=boom)
        assert s['errors'] == 1 and s['sent'] == 1
