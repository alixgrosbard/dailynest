"""A dead Google token on the 2.0 path is a pause, not an hourly alarm.

alixanfang@gmail.com, 2026-09-02: her token row has no refresh_token, so
every build raised google-auth's "credentials do not contain the necessary
fields need to refresh the access token". The 2.0 fail-closed branch alarmed
the founder on every hourly retry instead of pausing the account like the
1.0 path does. Both tests fail on main before this fix.
"""
import main


REFRESH_ERR = ("RefreshError: The credentials do not contain the necessary "
               "fields need to refresh the access token. You must specify "
               "refresh_token, token_uri, client_id, and client_secret.")


def test_missing_refresh_token_is_a_reauth_error():
    assert main._is_reauth_error(RuntimeError(REFRESH_ERR)) is True
    assert main._is_reauth_error(RuntimeError('Transient token refresh error: x')) is False


def test_oneshot_fail_closed_pauses_instead_of_alerting(monkeypatch):
    calls = {'alert': 0, 'pause': 0}
    import oneshot_digest

    def fake_run(*a, **k):
        return {'error': REFRESH_ERR}

    def fake_alert(*a, **k):
        calls['alert'] += 1

    def fake_pause(db, user_id, user, job_id, exc, **kwargs):
        calls['pause'] += 1
        assert 'necessary fields' in str(exc)
        return None

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', fake_run)
    monkeypatch.setattr(oneshot_digest, 'maybe_alert_failclosed', fake_alert)
    monkeypatch.setattr(oneshot_digest, 'maybe_spawn_cutover_deep_scan',
                        lambda *a, **k: None, raising=False)
    monkeypatch.setattr(main, '_handle_reauth_pause', fake_pause)
    monkeypatch.setattr(oneshot_digest, 'first_letter_may1_enabled',
                        lambda: False, raising=False)
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda creds: object())

    class DB:
        def complete_digest_job(self, *a, **k):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None

    out = main._run_oneshot_live_digest(
        DB(), {'email': 'x@example.com', 'id': 'u1'}, 'u1', 'x@example.com',
        'job1', [], {})
    assert out is None
    assert calls == {'alert': 0, 'pause': 1}
