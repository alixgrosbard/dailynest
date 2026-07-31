"""tests/test_ua_check_endpoint.py

/auth/ua-check, added 2026-07-31 to diagnose a real report: the founder
tested a real Instagram ad on a real iPhone and the in-app-browser handoff
banner never appeared. The endpoint just echoes the caller's own
User-Agent plus inapp_browser.detect()'s classification of it, so opening
one URL from inside Instagram tells us the real string instead of a guess.

Also guards the bug this file's author almost shipped: an insert that
landed BEFORE `def auth_login()` briefly left @app.route('/auth/login')
decorating the wrong function, which would have taken the real login page
out of the routing table entirely. test_auth_login_still_routes exists
specifically to catch a repeat of that class of mistake.
"""
import web_server as ws


def _client():
    return ws.app.test_client()


def test_auth_login_still_routes():
    # The regression this file exists to prevent: a decorator landing on
    # the wrong function silently drops a route from Flask's map.
    r = _client().get('/auth/login')
    assert r.status_code == 200


def test_ua_check_echoes_a_normal_browser_as_not_inapp():
    r = _client().get('/auth/ua-check', headers={
        'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) '
                      'AppleWebKit/605.1.15 (KHTML, like Gecko) '
                      'Version/17.4 Mobile/15E148 Safari/604.1',
    })
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'is_inapp: False' in body
    assert "app_name: ''" in body


def test_ua_check_flags_an_instagram_shaped_ua():
    r = _client().get('/auth/ua-check', headers={
        'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) '
                      'AppleWebKit/605.1.15 (KHTML, like Gecko) '
                      'Mobile/15E148 Instagram 315.0.0.0.0 '
                      '(iPhone14,5; iOS 17_4; en_US; en-US; scale=3.00; '
                      '1170x2532; 500000000) NW/3',
    })
    body = r.get_data(as_text=True)
    assert 'is_inapp: True' in body
    assert "app_name: 'Instagram'" in body
    assert "platform: 'ios'" in body


def test_ua_check_reports_the_handoff_flag_state():
    # Whatever handoff_enabled() resolves to right now, the endpoint must
    # say so explicitly -- this is the whole point of the diagnostic.
    r = _client().get('/auth/ua-check', headers={'User-Agent': 'anything'})
    body = r.get_data(as_text=True)
    assert 'handoff_enabled:' in body


def test_ua_check_is_noindex():
    r = _client().get('/auth/ua-check', headers={'User-Agent': 'anything'})
    assert r.headers.get('X-Robots-Tag') == 'noindex, nofollow'


def test_ua_check_needs_no_auth():
    # No session, no cookies -- must not redirect to login.
    r = _client().get('/auth/ua-check')
    assert r.status_code == 200
