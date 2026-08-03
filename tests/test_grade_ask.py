"""Missing-grades collection flow (roadmap item 3, 2026-08-03).

Covers: the signed one-tap token (round-trip, tamper, 30-day expiry,
future-ts forgery), the public /grade/set/<child_id> two-step write path
(GET renders a confirm page and never writes — scanners/prefetchers walk
links but don't POST; only the confirm page's POST writes; ownership +
K-12 validation; idempotent double-tap; a conflicting link SHOWS the
stored value on the confirm page and the human's explicit choice wins),
the one-shot users.grade_ask_sent_at migration + atomic claim, the three
admin surfaces (preview never sends, cohort query correctness, send
dry-run default + execute-once), and the GRADE_PROMPT_CARD_ENABLED
dashboard card (default OFF, dismissable).

BUILT TO APPROVAL: nothing here sends without /admin/send-grade-ask
&execute=1, and these tests pin that the preview and dry-run paths never
touch the send function.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import pytest

import grade_ask as ga
import web_server as ws


# ---------------- flag reader (default OFF) ----------------

def test_card_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('GRADE_PROMPT_CARD_ENABLED', raising=False)
    assert ga.grade_prompt_card_enabled() is False


def test_card_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', v)
        assert ga.grade_prompt_card_enabled() is True


def test_card_flag_off_values(monkeypatch):
    for v in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', v)
        assert ga.grade_prompt_card_enabled() is False


# ---------------- signed token ----------------

def _parts(url):
    """Extract query params from a signed URL."""
    from urllib.parse import urlparse, parse_qs
    q = parse_qs(urlparse(url).query)
    return {k: v[0] for k, v in q.items()}


def test_url_raw_by_default_escaped_only_on_request():
    # The default MUST be raw: the fixup page renders these through Jinja,
    # which autoescapes, so a pre-escaped URL would become &amp;amp; and
    # every correction pill would lose its params.
    raw = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2')
    assert '&amp;' not in raw and '&g=2' in raw
    esc = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                  html_escaped=True)
    assert '&amp;g=2' in esc
    # Both forms carry the same signature — escaping is presentation only.
    assert _parts(raw)['t'] == _parts(esc.replace('&amp;', '&'))['t']


def test_token_round_trip():
    url = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2')
    p = _parts(url)
    assert '/grade/set/c1' in url
    assert ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                     p['ts'], p['t']) is True


def test_token_fix_mode_round_trip():
    url = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', 'K', mode='fix')
    p = _parts(url)
    assert ga.verify_grade_set_token('u1', 'c1', 'K', 'fix',
                                     p['ts'], p['t']) is True


def test_token_tamper_rejected():
    url = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2')
    p = _parts(url)
    # Different grade, kid, user, or mode — all must fail.
    assert not ga.verify_grade_set_token('u1', 'c1', '5', 'ask', p['ts'], p['t'])
    assert not ga.verify_grade_set_token('u1', 'c2', '2', 'ask', p['ts'], p['t'])
    assert not ga.verify_grade_set_token('u2', 'c1', '2', 'ask', p['ts'], p['t'])
    # An ask token can never be replayed as a fix token (the overwrite mode).
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'fix', p['ts'], p['t'])
    # Garbage token.
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask', p['ts'], 'x' * 32)


def test_token_expiry_30_days():
    now = int(time.time())
    fresh_ts = now - 29 * 24 * 3600
    stale_ts = now - 31 * 24 * 3600
    fresh = _parts(ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                           ts=fresh_ts))
    stale = _parts(ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                           ts=stale_ts))
    assert ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                     fresh['ts'], fresh['t'], now=now)
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                         stale['ts'], stale['t'], now=now)


def test_token_future_ts_rejected():
    # A ts minted more than the skew window in the future is a forgery
    # attempt to extend expiry — reject even with a valid signature.
    now = int(time.time())
    future_ts = now + 3 * 24 * 3600
    p = _parts(ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                       ts=future_ts))
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                         p['ts'], p['t'], now=now)


def test_token_malformed_inputs():
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask', 'NaN', 'tok')
    assert not ga.verify_grade_set_token('', 'c1', '2', 'ask', '1', 'tok')
    assert not ga.verify_grade_set_token('u1', 'c1', '13', 'ask', '1', 'tok')
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'nope', '1', 'tok')
    # Mint-side refusal on bad inputs -> dead pill, never a mis-signed one.
    assert ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '13') == ''
    assert ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                   mode='nope') == ''
    assert ga.signed_grade_set_url('https://x.io', '', 'c1', '2') == ''


# ---------------- migration ----------------

def test_migration_columns_exist(temp_db):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT grade_ask_sent_at, grade_prompt_dismissed_at "
                    "FROM users LIMIT 1")


def test_mark_grade_ask_sent_is_one_shot(temp_db):
    uid = temp_db.create_user('p@example.com', 'g-ga-1', 'Pat')
    assert temp_db.mark_grade_ask_sent(uid) is True
    # Second claim must fail — the atomic WHERE IS NULL guard.
    assert temp_db.mark_grade_ask_sent(uid) is False


# ---------------- helpers ----------------

def _make_user(temp_db, email='parent@example.com', gid='g-ga-u1',
               name='Laura'):
    uid = temp_db.create_user(email, gid, name)
    # grandfathered=1 skips onboarding_required's billing gate (same as
    # tests/test_home_v4.py's user factory).
    temp_db.update_user(uid, onboarding_complete=1, is_active=1,
                        grandfathered=1, display_name=name,
                        digest_time='07:00')
    return uid


def _link(user_id, child_id, grade_key, mode='ask', ts=None):
    return ga.signed_grade_set_url('', user_id, child_id, grade_key,
                                   mode=mode, ts=ts)


def _open(client, user_id, child_id, grade_key, mode='ask', ts=None):
    """GET the confirm page. NEVER writes (that is the whole point)."""
    return client.get(_link(user_id, child_id, grade_key, mode=mode, ts=ts))


def _tap(client, user_id, child_id, grade_key, mode='ask', ts=None):
    """Full human path: open the confirm page, then press its button.
    The POST is what writes."""
    from urllib.parse import urlparse, parse_qs
    url = _link(user_id, child_id, grade_key, mode=mode, ts=ts)
    got = client.get(url)
    if got.status_code != 200:
        return got
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    return client.post(f'/grade/set/{child_id}', data=q)


def _child(temp_db, uid, child_id):
    return next(c for c in temp_db.get_user_children(uid)
                if c['id'] == child_id)


# ---------------- prefetch containment (BLOCKING, security review) -------
# The first cut wrote on GET, and Flask auto-adds HEAD to a bare
# @app.route, so a link scanner walking the 13 pills set grade=0 (K, first
# in document order) and stamped grade_confirmed_at. That was sticky: the
# parent's real tap was then refused by the ask-mode guard, the grade
# mismatch guard went live against a grade nobody chose, and the September
# auto-advance skipped the kid for 305 days as 'parent_confirmed_this_season'.
# Vectors are real (Outlook/M365 Safe Links, corporate gateways, unfurlers)
# because this product encourages forwarding to a co-parent.

def test_get_never_writes(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = _open(client, uid, cid, '2')
    assert resp.status_code == 200
    assert "Eleanor is starting" in resp.get_data(as_text=True)
    assert _child(temp_db, uid, cid)['grade'] is None


def test_head_never_writes(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = client.head(_link(uid, cid, 'K'))
    assert resp.status_code == 200
    assert _child(temp_db, uid, cid)['grade'] is None


def test_scanner_walking_every_pill_writes_nothing(app, client, temp_db):
    # The exact incident shape: a scanner fetches all 13 links.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    for key in ga.GRADE_KEYS:
        assert client.get(_link(uid, cid, key)).status_code == 200
        assert client.head(_link(uid, cid, key)).status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] is None
    assert not c.get('grade_confirmed_at')
    # And the parent's real tap afterwards still works, unrefused.
    assert _tap(client, uid, cid, '1').status_code == 200
    assert _child(temp_db, uid, cid)['grade'] == 1


def test_get_does_not_stamp_grade_confirmed(app, client, temp_db):
    # The stamp suppresses the September auto-advance for 305 days, so it
    # must only ever mean "a human confirmed".
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    _open(client, uid, cid, '2')
    assert not _child(temp_db, uid, cid).get('grade_confirmed_at')


def test_post_does_stamp_grade_confirmed(app, client, temp_db):
    # And it MUST stamp on the human POST: the email asks for the FALL
    # grade, so an unstamped value would be bumped again in September.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    _tap(client, uid, cid, '2')
    assert _child(temp_db, uid, cid).get('grade_confirmed_at')


# --- Review S1: a SAME-VALUE human confirmation must stamp too. ----------
# update_child's stamp is change-gated (database.py:5002-5014), so the
# already-set branch's "Yes, that's right" tap recorded nothing — and the
# live producer is real: an admin fills a cohort grade via
# /admin/set-child-grade WITHOUT &confirm_season=1 (its default), the
# parent confirms the same grade from the email, and the next September
# batch bumps the kid a grade high for the year.

def test_confirm_anyway_same_value_stamps(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor', grade=4)
    assert not _child(temp_db, uid, cid).get('grade_confirmed_at')
    resp = _tap(client, uid, cid, '4')  # already-set branch, confirm anyway
    assert resp.status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 4  # unchanged
    assert c.get('grade_confirmed_at'), \
        'same-value confirmation recorded nothing'


def test_live_producer_sequence_admin_fill_then_parent_confirm(
        app, client, temp_db, monkeypatch):
    # The exact sequence the reviewer proved, end-to-end against the REAL
    # planner: admin sets the grade tonight (confirm_season defaults OFF,
    # no stamp), parent taps the same grade next week, and the September
    # batch must SKIP — not bump the kid to 5th.
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    # Admin fill, default params (no &confirm_season=1).
    r = client.get('/admin/set-child-grade/parent@example.com'
                   '?key=k-test&name=Eleanor&grade=4')
    assert r.status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 4
    assert not c.get('grade_confirmed_at')
    # Without the S1 fix the planner would advance this kid.
    plan_before = temp_db.plan_grade_advance_for_child(c)
    assert plan_before['skipped'] is False and plan_before['new_grade'] == 5
    # Parent confirms the SAME grade from the email.
    assert _tap(client, uid, cid, '4').status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 4
    plan_after = temp_db.plan_grade_advance_for_child(c)
    assert plan_after['skipped'] is True
    assert plan_after['skip_reason'] == 'parent_confirmed_this_season'


def test_post_still_verifies_the_token(app, client, temp_db):
    # The POST is not a trusted channel just because it is a POST.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = client.post(f'/grade/set/{cid}', data={
        'u': uid, 'g': '2', 'm': 'ask', 'ts': str(int(time.time())),
        't': 'x' * 32})
    assert resp.status_code == 400
    assert _child(temp_db, uid, cid)['grade'] is None


def test_inactive_account_link_cannot_write(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    temp_db.update_user(uid, is_active=0)
    assert _open(client, uid, cid, '2').status_code == 404
    assert _child(temp_db, uid, cid)['grade'] is None


def test_public_write_is_rate_limited(app, client, temp_db):
    # One worker serves live traffic; each write is a DB write + ~20KB
    # render. A link-holder must not get an unbounded loop.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    codes = [_tap(client, uid, cid, '2').status_code for _ in range(20)]
    assert 429 in codes, 'public grade write has no rate limit'


def test_rate_limit_refusal_allocates_nothing():
    # A refused request must not grow the bucket maps (the allocate-on-
    # refusal leak from the SMS handoff).
    ws._grade_route_hits.clear()
    ws._grade_route_process_hits[:] = []
    for _ in range(ws._GRADE_ROUTE_MAX_PER_KID_HOUR['write']):
        assert ws._grade_route_allowed('u1', 'c1', kind='write') is True
    before = len(ws._grade_route_hits['write:u1:c1'])
    for _ in range(50):
        assert ws._grade_route_allowed('u1', 'c1', kind='write') is False
    assert len(ws._grade_route_hits['write:u1:c1']) == before


def test_get_path_is_rate_limited_too(app, client, temp_db):
    # Review note: the first cut guarded only the POST while the comment
    # above the limiter named the GET threat (3 queries + a full render per
    # hit on one worker). The view budget is looser than the write budget
    # so a scanner walking 13 pills can't lock the parent out, but it is
    # finite.
    ws._grade_route_hits.clear()
    ws._grade_route_process_hits[:] = []
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    codes = [_open(client, uid, cid, '2').status_code for _ in range(80)]
    assert 429 in codes, 'GET confirm page has no rate limit'
    # The write budget must be untouched by view traffic: a parent can
    # still confirm after a scanner burned the view budget.
    assert ws._grade_route_allowed(uid, cid, kind='write') is True


# ---------------- public write route ----------------

def test_tap_sets_both_grade_fields(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = _tap(client, uid, cid, '2')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Got it' in html and 'Eleanor' in html and '2nd grade' in html
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 2
    assert c['current_grade'] == '2nd grade'


def test_tap_kindergarten(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Sawyer')
    resp = _tap(client, uid, cid, 'K')
    assert resp.status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 0
    assert c['current_grade'] == 'kindergarten'


def test_double_tap_idempotent(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    assert _tap(client, uid, cid, '3').status_code == 200
    resp2 = _tap(client, uid, cid, '3')
    assert resp2.status_code == 200
    assert 'Got it' in resp2.get_data(as_text=True)
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 3


def test_conflict_is_shown_then_the_later_human_tap_wins(app, client, temp_db):
    # Precedence inverted after review: the old rule refused the parent's
    # tap when a value was already stored, which meant an earlier
    # unverified write out-ranked a later human one. Now the confirm page
    # STATES what we hold, and a human who presses through wins.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor', grade=4)
    page = _open(client, uid, cid, '2')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'We have 4th grade on file right now' in html
    assert 'Yes, change it' in html
    assert _child(temp_db, uid, cid)['grade'] == 4  # still not written
    assert _tap(client, uid, cid, '2').status_code == 200
    assert _child(temp_db, uid, cid)['grade'] == 2


def test_fix_mode_overwrites(app, client, temp_db):
    # The confirmation page IS the explicit correction surface.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor', grade=4)
    resp = _tap(client, uid, cid, '2', mode='fix')
    assert resp.status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 2
    assert c['current_grade'] == '2nd grade'


def test_confirmation_page_carries_fixup_rows(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    temp_db.add_child(uid, 'Tatum')
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    # Only the token's kid gets a correction row (scoping fix); siblings
    # are neither shown nor made writable.
    assert 'Eleanor' in html
    assert 'Tatum' not in html
    assert 'm=fix' in html
    # Jinja escapes the URL exactly once — a pre-escaped URL would arrive
    # as &amp;amp; and every correction pill would lose its params.
    assert '&amp;amp;' not in html


def test_fixup_links_actually_work_when_followed(app, client, temp_db):
    # End-to-end on the correction surface: follow a link off the rendered
    # page (not a minted one) and confirm the write lands. This is what
    # catches a double-escaped href, which no unit test of the minter can.
    import re
    from html import unescape
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    links = re.findall(r'href="([^"]*/grade/set/[^"]*m=fix[^"]*)"', html)
    assert len(links) == len(ga.GRADE_KEYS) - 1, \
        'expected one correction link per grade except the one just set'
    # Pick the pill for 5th grade so the change is unambiguous.
    target = [unescape(u) for u in links if 'g=5' in unescape(u)]
    assert target, 'no 5th-grade correction pill'
    # The href must resolve (this is what catches a double-escaped URL) and
    # land on the confirm page, which does NOT write...
    from urllib.parse import urlparse, parse_qs
    page = client.get(target[0])
    assert page.status_code == 200
    assert _child(temp_db, uid, cid)['grade'] == 2
    # ...and its button, which does.
    q = {k: v[0] for k, v in parse_qs(urlparse(target[0]).query).items()}
    assert client.post(f'/grade/set/{cid}', data=q).status_code == 200
    assert _child(temp_db, uid, cid)['grade'] == 5


def test_confirm_page_states_what_we_have_not_what_she_did(app, client,
                                                          temp_db):
    # A forwarded copy can land a stranger on this page, so it must not
    # accuse her of a set she may never have made.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor', grade=0)
    html = _open(client, uid, cid, '2').get_data(as_text=True)
    assert 'We have Kindergarten on file right now' in html
    assert "It's saved as" not in html


def test_tampered_link_friendly_400(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    url = ga.signed_grade_set_url('', uid, cid, '2')
    resp = client.get(url.replace('&g=2&', '&g=5&'))
    assert resp.status_code == 400
    assert 'expired' in resp.get_data(as_text=True)
    assert _child(temp_db, uid, cid)['grade'] is None


def test_expired_link_friendly_400(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = _tap(client, uid, cid, '2',
                ts=int(time.time()) - 31 * 24 * 3600)
    assert resp.status_code == 400
    assert _child(temp_db, uid, cid)['grade'] is None


def test_foreign_users_child_404(app, client, temp_db):
    uid = _make_user(temp_db)
    other = _make_user(temp_db, email='other@example.com', gid='g-ga-u2',
                       name='Meg')
    other_cid = temp_db.add_child(other, 'Louie')
    # Valid signature for uid, but the kid belongs to `other`.
    resp = _tap(client, uid, other_cid, '2')
    assert resp.status_code == 404
    assert _child(temp_db, other, other_cid)['grade'] is None


# --- SHOULD-FIX 2: one token must not escalate to the whole household ----

def test_fixup_surface_is_scoped_to_the_token_kid(app, client, temp_db):
    # One ask token for Eleanor used to mint 36 fix links across 3 kids and
    # disclose every sibling's stored grade.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    sib = temp_db.add_child(uid, 'Tatum', grade=5)
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    assert 'Eleanor' in html
    assert 'Tatum' not in html, 'sibling disclosed on the fixup page'
    assert str(sib) not in html, 'sibling fix links minted from one token'
    # The just-set grade renders as a filled, non-tappable pill, so the
    # row carries one fewer link than there are grades.
    assert html.count('m=fix') == len(ga.GRADE_KEYS) - 1


# --- SHOULD-FIX 3: the 30-day TTL must be a ceiling, not renewable -------

def test_fix_tokens_inherit_the_original_mint_ts(app, client, temp_db):
    import re
    from html import unescape
    from urllib.parse import urlparse, parse_qs
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    old_ts = int(time.time()) - 29 * 24 * 3600
    html = _tap(client, uid, cid, '2', ts=old_ts).get_data(as_text=True)
    urls = [unescape(u) for u in
            re.findall(r'href="([^"]*/grade/set/[^"]*m=fix[^"]*)"', html)]
    assert urls
    for u in urls:
        got = int(parse_qs(urlparse(u).query)['ts'][0])
        assert got == old_ts, 'fix token renewed the 30-day window'


# ---------------- display casing (prod has "Scarlett jablow") ----------------

def test_display_first_name_casing():
    assert ga.display_first_name('scarlett jablow') == 'Scarlett'
    assert ga.display_first_name('jack') == 'Jack'
    assert ga.display_first_name('McKenna Smith') == 'McKenna'
    assert ga.display_first_name('  Eleanor  ') == 'Eleanor'
    assert ga.display_first_name('') == ''
    assert ga.display_first_name(None) == ''


def test_lowercase_stored_name_displays_cased_stored_value_untouched(
        app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'scarlett jablow')
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    assert 'Scarlett is in' in html or 'Scarlett' in html
    # The STORED name is never touched.
    assert _child(temp_db, uid, cid)['name'] == 'scarlett jablow'


# ---------------- email builder ----------------

def test_email_copy_single_kid():
    from email_service import build_grade_ask_email
    subject, html, text = build_grade_ask_email('Laura', [
        {'name': 'Eleanor',
         'links': [('K', 'https://x/1'), ('1st', 'https://x/2')]},
    ])
    assert subject == 'What grade is Eleanor starting this fall?'
    assert 'Eleanor is starting' in html
    assert 'Tap the grade Eleanor starts this fall.' in html
    assert 'https://x/1' in html and 'https://x/2' in html
    assert 'Hi Laura' in html
    for banned in ('—', '&mdash;', '$', '/month'):
        assert banned not in html, f'banned string {banned!r} in email copy'
    assert 'reply' in text


def test_email_copy_multi_kid_one_email():
    from email_service import build_grade_ask_email
    subject, html, _ = build_grade_ask_email('Laura', [
        {'name': 'Eleanor', 'links': [('K', 'https://x/1')]},
        {'name': 'Sawyer', 'links': [('K', 'https://x/2')]},
        {'name': 'Tatum', 'links': [('K', 'https://x/3')]},
    ])
    assert subject == 'What grade is each kid starting this fall?'
    for kid in ('Eleanor', 'Sawyer', 'Tatum'):
        assert f'{kid} is starting' in html
    assert 'Eleanor, Sawyer, or Tatum' in html
    assert 'Tap the grade each of them starts this fall.' in html


# --- BLOCKING 1: the ask must name the FALL grade, everywhere. ---
# The ask goes out in early August, before target-geo schools start, so
# "this school year" can honestly be answered with the year that just
# ENDED. And the answer sticks: the write stamps grade_confirmed_at, and
# plan_grade_advance_for_child skips a kid confirmed within 305 days
# ('parent_confirmed_this_season'), so a low August answer suppresses the
# September correction and the kid sits one grade low until June.

@pytest.mark.parametrize('kids', [
    [{'name': 'Eleanor', 'links': [('K', 'https://x/1')]}],
    [{'name': 'Eleanor', 'links': [('K', 'https://x/1')]},
     {'name': 'Sawyer', 'links': [('K', 'https://x/2')]}],
])
def test_email_never_says_this_school_year(kids):
    from email_service import build_grade_ask_email
    subject, html, text = build_grade_ask_email('Laura', kids)
    for blob, where in ((subject, 'subject'), (html, 'html'), (text, 'text')):
        low = blob.lower()
        assert 'this school year' not in low, \
            f'{where} asks for the CURRENT year; must ask for the FALL grade'
        assert 'currently in' not in low, f'{where} asks for the current grade'
    assert 'this fall' in subject.lower()
    assert 'this fall' in html.lower()
    assert 'fall' in text.lower()


def test_pill_header_carries_the_fall_framing():
    # The header a skimmer reads at the moment of the tap.
    from email_service import build_grade_ask_email
    _s, html, _t = build_grade_ask_email('Laura', [
        {'name': 'Eleanor', 'links': [('K', 'https://x/1')]}])
    assert 'Eleanor is starting&hellip;' in html
    assert 'Eleanor is in&hellip;' not in html


def test_dashboard_card_asks_for_the_fall_grade(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    assert 'starting this fall' in html
    assert 'this school year' not in html.lower()


# --- BLOCKING 3: K-12 picker needs an escape hatch. ---
# GRADE_KEYS is K..12, but the product's own vocabulary (GRADE_LABELS)
# includes Pre-K / preschool / not-in-school-yet and the advance planner
# handles those negative grades. With the 305-day confirm lock, a guessed
# "K" is worse than no tap.

def test_email_has_not_in_school_escape_hatch_in_the_html_body():
    from email_service import build_grade_ask_email
    _s, html, text = build_grade_ask_email('Laura', [
        {'name': 'Eleanor', 'links': [('K', 'https://x/1')]}])
    assert 'Not in school yet?' in html
    assert '/settings/children' in html
    # Text part too, but the HTML assertion above is the one that matters.
    assert 'Not in school yet?' in text


def test_confirmation_page_has_escape_hatch(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    assert 'Not in school yet?' in html


def test_dashboard_card_has_escape_hatch(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    assert 'Not in school yet?' in _render_dashboard(app, uid)


# --- Outlook: &nbsp; between pills (Word engine drops inline-block). ---

def test_pills_separated_by_nbsp_for_outlook():
    from email_service import build_grade_ask_email
    _s, html, _t = build_grade_ask_email('Laura', [
        {'name': 'Eleanor',
         'links': [('K', 'https://x/1'), ('1st', 'https://x/2')]}])
    assert '</a>&nbsp;<a' in html


# --- Tap targets: a mis-tap on this row WRITES a grade. ---

def test_email_pill_meets_min_tap_target():
    from email_service import _grade_pill_link
    pill = _grade_pill_link('https://x/1', 'K')
    # 12px top + 12px bottom + 20px line-height = 44px content box, plus
    # 1px borders = ~46px, over the 44px iOS / 48dp Android minimums.
    assert 'padding:12px 15px' in pill
    assert 'line-height:20px' in pill


def test_builder_fails_loud_on_empty_kid_rows():
    # Review note: the docstring claimed PURE BUILDER but the empty-input
    # path raised a bare IndexError from deep inside the name-joiner.
    from email_service import build_grade_ask_email
    for bad in ([], None, [{'name': '', 'links': []}]):
        with pytest.raises(ValueError):
            build_grade_ask_email('Laura', bad)


# ---------------- admin: preview ----------------

def test_preview_404_without_key(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    assert client.get('/admin/preview-grade-ask?email=x@y.z').status_code == 404
    assert client.get(
        '/admin/preview-grade-ask?key=wrong&email=x@y.z').status_code == 404


def test_preview_404_when_admin_key_unset(app, client, temp_db, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert client.get(
        '/admin/preview-grade-ask?key=&email=x@y.z').status_code == 404


def test_preview_returns_html_never_sends(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append((a, kw)))
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/preview-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 200
    assert resp.mimetype == 'text/html'
    html = resp.get_data(as_text=True)
    assert 'Eleanor is starting' in html
    assert '/grade/set/' in html and 'm=ask' in html
    assert sends == []  # preview NEVER sends


def test_preview_partial_household_asks_only_missing_kids(app, client,
                                                          temp_db,
                                                          monkeypatch):
    # A partial-cohort parent (some kids graded, some not) is asked ONLY
    # about the missing-grade kids, never the whole roster.
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    temp_db.add_child(uid, 'Lucie')
    resp = client.get(
        '/admin/preview-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Lucie is starting' in html
    assert 'Jack is starting' not in html
    assert 'for Lucie' in html  # the "missing for X" sentence names only her


def test_preview_errors_when_no_missing_grades(app, client, temp_db,
                                               monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor', grade=2)
    resp = client.get(
        '/admin/preview-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 400


# ---------------- admin: cohort ----------------

def test_cohort_lists_only_missing_grade_parents(app, client, temp_db,
                                                 monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    u1 = _make_user(temp_db, email='missing@example.com', gid='g1')
    temp_db.add_child(u1, 'Eleanor')
    temp_db.add_child(u1, 'Sawyer')
    u2 = _make_user(temp_db, email='complete@example.com', gid='g2')
    temp_db.add_child(u2, 'Jack', grade=3)
    u3 = _make_user(temp_db, email='partial@example.com', gid='g3')
    temp_db.add_child(u3, 'Louie', grade=0)
    temp_db.add_child(u3, 'Charlie')
    resp = client.get('/admin/grade-ask-cohort?key=k-test')
    assert resp.status_code == 200
    data = resp.get_json()
    emails = [r['email'] for r in data['rows']]
    assert 'missing@example.com' in emails
    assert 'partial@example.com' in emails
    assert 'complete@example.com' not in emails
    assert data['parents'] == 2
    assert data['kids_missing_grade'] == 3  # Eleanor, Sawyer, Charlie
    assert data['partial_households'] == 1


# --- SHOULD-FIX 4: an opted-out parent is not in the cohort and is not sent

def test_cohort_excludes_unsubscribed(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    u1 = _make_user(temp_db, email='ok@example.com', gid='gu1')
    temp_db.add_child(u1, 'Eleanor')
    u2 = _make_user(temp_db, email='optedout@example.com', gid='gu2')
    temp_db.add_child(u2, 'Sawyer')
    temp_db.mark_user_unsubscribed(u2)
    data = client.get('/admin/grade-ask-cohort?key=k-test').get_json()
    emails = [r['email'] for r in data['rows']]
    assert 'ok@example.com' in emails
    assert 'optedout@example.com' not in emails
    assert data['excluded_unsubscribed'] == 1


def test_send_refuses_an_unsubscribed_parent(app, client, temp_db,
                                             monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append(kw))
    uid = _make_user(temp_db, email='optedout@example.com', gid='gu3')
    temp_db.add_child(uid, 'Eleanor')
    temp_db.mark_user_unsubscribed(uid)
    resp = client.get('/admin/send-grade-ask?key=k-test'
                      '&email=optedout@example.com&execute=1')
    assert resp.status_code == 403
    assert sends == []
    assert temp_db.get_user(uid).get('grade_ask_sent_at') is None


def test_cohort_404_without_key(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    assert client.get('/admin/grade-ask-cohort').status_code == 404


# ---------------- admin: send (dry-run default, execute-once) ----------------

def test_send_dry_run_default_sends_nothing(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append((a, kw)))
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['mode'] == 'dry_run'
    assert data['to'] == 'parent@example.com'
    assert data['kids_missing_grade'] == ['Eleanor']
    assert sends == []
    # Dry run must not stamp the one-shot column.
    assert temp_db.get_user(uid).get('grade_ask_sent_at') is None


def test_send_execute_sends_once_then_409(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append(kw) or {'id': 'r1'})
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp.status_code == 200
    assert resp.get_json()['mode'] == 'sent'
    assert len(sends) == 1
    assert sends[0]['to'] == 'parent@example.com'
    assert temp_db.get_user(uid).get('grade_ask_sent_at') is not None
    # A parent is NEVER asked twice.
    resp2 = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp2.status_code == 409
    assert len(sends) == 1


def test_any_send_failure_releases_the_claim(app, client, temp_db,
                                             monkeypatch):
    # Review S3: release is UNCONDITIONAL, made safe by the stable
    # Idempotency-Key below (Resend dedups a same-key retry, so releasing
    # after an ambiguous post-acceptance failure cannot double-deliver).
    # The earlier exception taxonomy was a landmine: a Resend
    # duplicate-blocked error subclasses RuntimeError, so the "pre-send
    # only" release condition would have released exactly the
    # customer-already-has-it case it existed to hold.
    monkeypatch.setenv('ADMIN_KEY', 'k-test')

    class _ConnErr(Exception):
        pass

    for exc in (RuntimeError('RESEND_API_KEY not set'),
                _ConnErr('connection reset by peer')):
        def _boom(*a, _exc=exc, **kw):
            raise _exc
        monkeypatch.setattr('email_service.send_email', _boom)
        uid = _make_user(temp_db, email=f'p-{type(exc).__name__}@example.com',
                         gid=f'g-{type(exc).__name__}')
        temp_db.add_child(uid, 'Eleanor')
        resp = client.get(
            f'/admin/send-grade-ask?key=k-test'
            f'&email=p-{type(exc).__name__}@example.com&execute=1')
        assert resp.status_code == 500
        assert resp.get_json()['claim_released'] is True
        assert temp_db.get_user(uid).get('grade_ask_sent_at') is None


def test_send_carries_a_stable_idempotency_key(app, client, temp_db,
                                               monkeypatch):
    # The key is per-user AND folds in a hash of the actual payload
    # (redteam follow-up, 2026-08-03): a same-payload retry must still
    # recognize itself as the same send (Resend dedups), while a retry
    # whose payload changed (e.g. it straddled the ts hour-bucket) must
    # get a DIFFERENT key so Resend just sends it fresh instead of 409ing
    # forever under a key tied to a payload that no longer matches.
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    seen = []
    monkeypatch.setattr(
        'email_service.send_email',
        lambda *a, **kw: seen.append(kw.get('idempotency_key')) or {'id': 'r'})
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp.status_code == 200
    assert len(seen) == 1
    assert seen[0].startswith(f'grade-ask/{uid}/')
    assert len(seen[0]) == len(f'grade-ask/{uid}/') + 16


def test_idempotency_key_changes_when_the_payload_does(app, client, temp_db,
                                                        monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    seen = []
    monkeypatch.setattr(
        'email_service.send_email',
        lambda *a, **kw: seen.append(kw.get('idempotency_key')) or {'id': 'r'})
    uid1 = _make_user(temp_db, email='a@example.com', gid='g-a')
    temp_db.add_child(uid1, 'Eleanor')
    uid2 = _make_user(temp_db, email='b@example.com', gid='g-b')
    temp_db.add_child(uid2, 'Zeke')
    client.get('/admin/send-grade-ask?key=k-test&email=a@example.com&execute=1')
    client.get('/admin/send-grade-ask?key=k-test&email=b@example.com&execute=1')
    assert len(seen) == 2
    assert seen[0] != seen[1], \
        'different kid name/child_id must mint a different payload hash'


def test_kid_names_are_escaped_into_the_email(monkeypatch):
    # Names are customer-supplied and land in HTML by f-string with no
    # autoescaping. An apostrophe is common; a bracket would break markup.
    from email_service import build_grade_ask_email
    subject, html, text = build_grade_ask_email("O'Brien", [
        {'name': "Ele<script>anor", 'links': [('K', 'https://x/1')]}])
    assert '<script>' not in html
    assert 'Ele&lt;script&gt;anor' in html
    assert 'O&#x27;Brien' in html or 'O&#39;Brien' in html
    # Plain text keeps the readable form, and the Subject is a header, not
    # HTML — and carries no newlines.
    assert "O'Brien" in text
    assert '\n' not in subject and '\r' not in subject


def test_send_refuses_when_no_missing_grades(app, client, temp_db,
                                             monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor', grade=1)
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp.status_code == 400


# ---------------- dashboard prompt card ----------------

def _render_dashboard(app, uid, query=''):
    from flask import session
    with app.test_request_context('/dashboard' + query):
        session['user_id'] = uid
        return ws.dashboard()


CARD_MARKER = 'starting this fall?'


# --- BLOCKING 2: the card must live in the template that ACTUALLY renders.
# dashboard() renders home_v4_kids.html whenever DASHBOARD_KIDS_LAYOUT_ENABLED
# is on (fleet-wide since commit acad7ea). The first cut put the card only in
# home_v4.html, so flipping GRADE_PROMPT_CARD_ENABLED would have shown the
# fleet nothing. Both templates now include one shared partial.

def test_card_renders_in_the_kids_layout(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    # Confirm we really are on the kids template, then that the card is there.
    assert 'kids4' in html, 'expected the kids-first layout to be rendering'
    assert CARD_MARKER in html
    assert 'Eleanor' in html
    assert 'Not now' in html


def test_card_off_by_default_in_the_kids_layout(app, temp_db, monkeypatch):
    monkeypatch.delenv('GRADE_PROMPT_CARD_ENABLED', raising=False)
    monkeypatch.setenv('HOME_V4', '1')
    monkeypatch.setenv('DASHBOARD_KIDS_LAYOUT_ENABLED', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    assert 'kids4' in html
    assert CARD_MARKER not in html


def test_both_home_templates_include_the_shared_partial():
    # One copy of the copy. Two inline blocks would drift, and the fall-grade
    # wording is the thing that must not drift (see BLOCKING 1).
    import os as _os
    root = _os.path.join(_os.path.dirname(__file__), '..', 'templates')
    for name in ('home_v4.html', 'home_v4_kids.html'):
        with open(_os.path.join(root, name)) as f:
            assert 'partials/grade_prompt_card.html' in f.read(), \
                f'{name} does not include the grade prompt partial'


def test_dashboard_card_off_by_default(app, temp_db, monkeypatch):
    monkeypatch.delenv('GRADE_PROMPT_CARD_ENABLED', raising=False)
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    assert CARD_MARKER not in html


def test_dashboard_card_on_with_missing_grade(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    assert CARD_MARKER in html
    assert 'Eleanor' in html
    assert '/set-grade' in html
    assert 'Not now' in html


def test_dashboard_card_absent_when_all_grades_set(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor', grade=2)
    html = _render_dashboard(app, uid)
    assert CARD_MARKER not in html


def test_dashboard_card_respects_dismiss(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    assert CARD_MARKER in _render_dashboard(app, uid)
    temp_db.mark_grade_prompt_dismissed(uid)
    assert CARD_MARKER not in _render_dashboard(app, uid)


def test_dismiss_route_stamps(app, temp_db):
    # test_request_context + direct view call, mirroring test_grade_advance
    # (this suite's client/session_transaction pairing is documented flaky).
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/grade-prompt/dismiss', method='POST'):
        session['user_id'] = uid
        resp = ws.grade_prompt_dismiss()
    assert resp.status_code in (301, 302)
    assert temp_db.get_user(uid).get('grade_prompt_dismissed_at') is not None


def test_card_tap_writes_grade_and_returns_to_dashboard(app, temp_db):
    from flask import session
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    with app.test_request_context(
            f'/settings/children/{cid}/set-grade', method='POST',
            data={'grade': '2', 'return_to': 'dashboard'}):
        session['user_id'] = uid
        resp = ws.settings_set_child_grade(cid)
    assert resp.status_code in (301, 302)
    assert '/dashboard' in resp.headers['Location']
    assert _child(temp_db, uid, cid)['grade'] == 2


# --- Review S2: the card's write path must fill BOTH grade fields. -------
# settings_set_child_grade wrote only the INTEGER; judge_consumer and
# digest_sender's QC or-chain `grade or current_grade` (or the reverse), so
# grade==0 falls through and a Kindergartener collected via the card stayed
# invisible to the judge — the exact inertness this feature exists to end.

def _card_set(app, temp_db, uid, cid, grade_val):
    from flask import session
    with app.test_request_context(
            f'/settings/children/{cid}/set-grade', method='POST',
            data={'grade': str(grade_val)}):
        session['user_id'] = uid
        ws.settings_set_child_grade(cid)


def test_card_write_fills_current_grade_too(app, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    _card_set(app, temp_db, uid, cid, 0)  # Kindergarten — the falsy int
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 0
    assert c['current_grade'] == 'kindergarten', \
        'grade==0 with empty current_grade is invisible to the or-chain consumers'
    _card_set(app, temp_db, uid, cid, 2)
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 2
    assert c['current_grade'] == '2nd grade'


def test_card_write_kindergartener_visible_to_judge_roster(app, temp_db):
    # End-to-end through the actual consumer expression the reviewer cited
    # (judge_consumer: str(grade or current_grade or '')).
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Louie')
    _card_set(app, temp_db, uid, cid, 0)
    c = _child(temp_db, uid, cid)
    roster_grade = str(c.get('grade') or c.get('current_grade') or '')
    assert roster_grade == 'kindergarten', \
        'judge roster still sees an empty grade for a card-collected Kindergartener'


def test_card_write_negative_grades_safe(app, temp_db):
    # -3 ('not in school yet') maps to NO guard token — writing one would
    # be a false claim the mismatch guard acts on. -1 maps to 'pre-k'.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Baby')
    _card_set(app, temp_db, uid, cid, -3)
    c = _child(temp_db, uid, cid)
    assert c['grade'] == -3
    assert not c.get('current_grade')
    _card_set(app, temp_db, uid, cid, -1)
    c = _child(temp_db, uid, cid)
    assert c['grade'] == -1
    assert c['current_grade'] == 'pre-k'


def test_kid_rows_are_byte_stable_across_rebuilds_with_the_same_ts(temp_db):
    # Redteam finding (2026-08-03): without an explicit, stable ts, every
    # rebuild of the ask email mints a fresh time.time() into each signed
    # link, so a retry after an ambiguous send failure produces a DIFFERENT
    # payload under the SAME Resend idempotency key. Resend then 409s the
    # retry as invalid_idempotent_request, and the route would misreport
    # that as a delivered email -- the parent can never actually be sent
    # to. ts is now computed once per route call and threaded through, so
    # two builds with the same ts must be byte-identical.
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    children = temp_db.get_user_children(uid)
    ts = int(time.time())
    rows_a = ws._grade_ask_kid_rows(uid, children, 'https://dailynest.io', ts=ts)
    rows_b = ws._grade_ask_kid_rows(uid, children, 'https://dailynest.io', ts=ts)
    assert rows_a == rows_b


def test_kid_rows_differ_without_a_pinned_ts(temp_db, monkeypatch):
    # The failure mode itself, reproduced directly: two calls with NO ts
    # pinned (the pre-fix call shape) mint different signed URLs because
    # signed_grade_set_url defaults ts to time.time().
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    children = temp_db.get_user_children(uid)
    real_time = time.time
    ticks = iter([1000000000.0, 1000000001.0])
    monkeypatch.setattr(ga.time, 'time', lambda: next(ticks, real_time()))
    rows_a = ws._grade_ask_kid_rows(uid, children, 'https://dailynest.io')
    rows_b = ws._grade_ask_kid_rows(uid, children, 'https://dailynest.io')
    assert rows_a != rows_b
