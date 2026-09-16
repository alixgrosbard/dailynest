"""tests/test_health_never_redirects.py

Incident, 2026-07-31: production went down for roughly half an hour. Render's
own health prober was hitting /health and getting a 301 back instead of a
200/503, which Render treats as a failed instance -- the service cycled
"Instance failed" / "Service recovered" / exit 137 every few minutes while
memory stayed flat under 40% the whole time (ruling out OOM as a red
herring).

Root cause: _redirect_join_subdomain (web_server.py) 301-redirects any GET
whose Host header contains "join.dailynest.io" to the same path on
dailynest.io. join.dailynest.io is still CNAMEd to this exact service (see
CLAUDE.md), and Render's internal health check appears to present that host,
so every single check got redirected instead of answered.

The fix exempts /health from host-based redirect logic entirely, on the
general principle that a health endpoint must never conditionally redirect
on Host -- regardless of whether this specific mechanism is ever proven to
be Render's exact behavior. This file pins that exemption so it can't quietly
regress the next time someone touches the join-subdomain redirect or adds a
new host-based rule.
"""
import web_server as ws


_APP_CONFIG_BEFORE_FIXTURE = {
    key: ws.app.config.get(key)
    for key in ('TESTING', 'SECRET_KEY', 'SERVER_NAME')
}


def _client():
    return ws.app.test_client()


def test_app_fixture_restores_all_mutated_global_config(app):
    """The shared app fixture must not poison later host-based requests."""
    assert app.config['SERVER_NAME'] == 'localhost'


def test_app_fixture_config_is_restored_before_health_checks():
    for key, value in _APP_CONFIG_BEFORE_FIXTURE.items():
        assert ws.app.config.get(key) == value


def test_health_never_redirects_for_join_subdomain_host():
    r = _client().get('/health', headers={'Host': 'join.dailynest.io'})
    assert r.status_code != 301
    assert r.status_code in (200, 503)


def test_health_never_redirects_for_the_real_host():
    r = _client().get('/health', headers={'Host': 'dailynest.io'})
    assert r.status_code != 301
    assert r.status_code in (200, 503)


def test_health_body_is_the_real_check_not_a_redirect_page():
    r = _client().get('/health', headers={'Host': 'join.dailynest.io'})
    assert r.status_code != 301
    assert 'Location' not in r.headers
    body = r.get_json()
    assert body is not None
    assert 'status' in body


def test_join_subdomain_redirect_still_works_for_everything_else():
    # The exemption must be scoped to /health specifically -- the original
    # retirement-of-the-waitlist-host behavior has to survive untouched.
    r = _client().get('/some-page', headers={'Host': 'join.dailynest.io'})
    assert r.status_code == 301
    assert r.headers['Location'] == 'https://dailynest.io/some-page'


def test_join_subdomain_redirect_preserves_query_string():
    r = _client().get('/some-page?a=1&b=2', headers={'Host': 'join.dailynest.io'})
    assert r.status_code == 301
    assert r.headers['Location'] == 'https://dailynest.io/some-page?a=1&b=2'
