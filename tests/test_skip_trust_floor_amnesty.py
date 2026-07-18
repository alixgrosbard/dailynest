"""FIX A (September audit finding #1) — Tier 5 learned-skip trust floor +
back-to-school amnesty.

A new-school / aftercare domain that got skip-learned from spring promo mail
stays fresh through October (a correct July rejection re-arms the 90-day TTL),
so September's phase-in / class-list mail from it is dropped BEFORE the AI ever
sees the new school-year context. Two layers close this:

  1. Trust floor — never enforce a skip whose domain matches a registered
     school / aftercare / activity / camp token for this user. Routes the email
     to the AI instead. Includes lowering the school-token gate 4 -> 3 with
     domain-label word-boundary matching so 'PS 9' -> 'ps9' families get a
     token (ps9.org matches, shops9inc.com does not).

  2. Back-to-school amnesty — dark behind SKIP_AMNESTY_ENABLED (default OFF).
     When ON and today is Aug 15 - Sep 30, treat ALL skip bindings as stale so
     the fall's first email from every domain gets one AI re-evaluation.

Flag OFF outside the window (or unset) => behavior byte-identical to today.
"""
from datetime import date
from unittest.mock import MagicMock, patch

import smart_scanner as ss
from smart_scanner import SmartScanner


# ---------------------------------------------------------------------------
# Helper units: window boundaries, token compression gate, domain matching.
# ---------------------------------------------------------------------------
def test_amnesty_window_boundaries():
    # Aug 14 OUT, Aug 15 IN, whole September IN, Oct 1 OUT.
    assert ss._in_back_to_school_window(date(2026, 8, 14)) is False
    assert ss._in_back_to_school_window(date(2026, 8, 15)) is True
    assert ss._in_back_to_school_window(date(2026, 9, 1)) is True
    assert ss._in_back_to_school_window(date(2026, 9, 30)) is True
    assert ss._in_back_to_school_window(date(2026, 10, 1)) is False
    # Mid-summer / mid-winter clearly out.
    assert ss._in_back_to_school_window(date(2026, 7, 20)) is False
    assert ss._in_back_to_school_window(date(2026, 12, 1)) is False


def test_ps9_compresses_to_three_char_token():
    # The len>=4 gate excluded 'PS 9' entirely; the new >=3 gate keeps it.
    assert SmartScanner._compress_school_string('PS 9') == 'ps9'
    assert len('ps9') == 3


def test_domain_matches_token_word_boundary_for_short_form():
    m = SmartScanner._domain_matches_token
    # 3-char form matches at domain-label boundaries...
    assert m('ps9.org', 'ps9') is True
    assert m('mail.ps9.org', 'ps9') is True
    # Hyphen is a boundary on the RAW domain (principal gate 2026-07-18):
    # hyphenated PS-school domains are a real subclass of finding #1.
    assert m('ps9-brooklyn.org', 'ps9') is True
    # Compound label, no separator: deliberate false-negative tradeoff.
    assert m('ps9brooklyn.org', 'ps9') is False
    # ...but NOT spuriously inside an unrelated domain.
    assert m('shops9inc.com', 'ps9') is False
    # Longer forms keep permissive substring behavior.
    assert m('brooklynfriends.org', 'brooklynfriends') is True
    assert m('news.brooklynfriendsschool.org', 'brooklynfriends') is True


# ---------------------------------------------------------------------------
# Loop-level harness.
# ---------------------------------------------------------------------------
def _scanner(learned_bindings):
    """SmartScanner wired to a mock db whose list_learned_senders returns the
    given rows, with a real user_id so the Tier 5 branch runs."""
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
        s.client = MagicMock()
    s.user_id = 'u-1'
    db = MagicMock()
    db.list_learned_senders.return_value = learned_bindings
    db.get_blocked_senders.return_value = []
    db.get_blocked_domains.return_value = []
    s.db = db
    return s


def _fresh_skip(domain):
    # last_seen "now" so _is_skip_binding_fresh is True (skip would enforce).
    from datetime import datetime
    return [{'domain': domain, 'classification': 'skip', 'confidence': 3,
             'last_seen': datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}]


# PS 9 (school) + a bare aftercare activity token. 'ps9' is in BOTH the
# school-token list (Tier 3 rescues its own domain) and the trust-floor set;
# 'sparrowclub' is in the trust-floor set ONLY (an activity, not a school),
# so a fresh-skipped sparrowclub.org exercises the Tier 5 trust floor directly
# — the exact aftercare/enrichment shape finding #1 calls out.
_CTX_SCHOOL = {
    'school_compressed_forms': ['ps9'],
    'trust_floor_forms': ['ps9', 'sparrowclub'],
    'safe_kid_name_pattern': None, 'common_kid_name_pattern': None,
    'school_strings_raw': ['PS 9'], 'activities': ['Sparrow Club'],
}
_CTX_EMPTY = {
    'school_compressed_forms': [], 'trust_floor_forms': [],
    'safe_kid_name_pattern': None, 'common_kid_name_pattern': None,
    'school_strings_raw': [], 'activities': [],
}


# ---------------------------------------------------------------------------
# Trust floor.
# ---------------------------------------------------------------------------
def test_ps9_school_domain_auto_includes_at_tier3():
    """The len>=3 gate fix means PS 9's own domain ps9.org now matches the
    school-token tier (Tier 3) and auto-includes even with a fresh skip — it
    never has to reach Tier 5. Pre-fix 'ps9' was excluded at the >=4 gate."""
    s = _scanner(_fresh_skip('ps9.org'))
    email = {'id': 'm1', 'sender': 'PS 9 <office@ps9.org>',
             'subject': 'Phase-in for Room 202',
             'snippet': 'A quick note about next week for your family.',
             'labelIds': []}
    with patch.object(SmartScanner, '_load_user_context', return_value=_CTX_SCHOOL):
        auto, needs = s._keyword_pre_filter([email])
    assert 'm1' in auto
    assert s._capture_verdicts['m1'][1] == 'school_token'


def test_trust_floor_bypasses_fresh_skip_for_registered_activity_domain():
    """An aftercare/enrichment domain (token in the trust-floor set but not a
    school) with a FRESH skip binding must NOT be dropped — the trust floor
    routes it to the AI. This is the aftercare shape Tier 3 can't rescue."""
    s = _scanner(_fresh_skip('sparrowclub.org'))
    email = {'id': 'm2', 'sender': 'Sparrow Club <hi@sparrowclub.org>',
             'subject': 'A note about next week',
             'snippet': 'Please read when you have a moment.',
             'labelIds': []}
    with patch.object(SmartScanner, '_load_user_context', return_value=_CTX_SCHOOL):
        auto, needs = s._keyword_pre_filter([email])
    assert email in needs
    assert 'm2' not in auto
    assert s._capture_verdicts['m2'][1] == 'skip_trust_floor'


def test_trust_floor_does_not_help_unrelated_domain_still_drops():
    """A non-registered domain with a fresh skip still drops — the trust floor
    only exempts registered-program domains."""
    s = _scanner(_fresh_skip('randompromo.com'))
    email = {'id': 'm3', 'sender': 'Deals <promo@randompromo.com>',
             'subject': 'A quiet note', 'snippet': 'just checking in',
             'labelIds': []}
    with patch.object(SmartScanner, '_load_user_context', return_value=_CTX_SCHOOL):
        auto, needs = s._keyword_pre_filter([email])
    assert email not in needs
    assert 'm3' not in auto
    assert s._capture_verdicts['m3'][1] == 'learned_skip'


def test_trust_floor_bypass_survives_promotions_hard_suppress():
    """A registered aftercare Mailchimp newsletter carrying CATEGORY_PROMOTIONS,
    fresh skip, promo hard-suppress ON for an allowlisted user: the trust-floor
    bypass must reach the AI, not be re-dropped by Tier 6."""
    s = _scanner(_fresh_skip('sparrowclub.org'))
    email = {'id': 'm4', 'sender': 'Sparrow Club <news@sparrowclub.org>',
             'subject': 'A note for the 2026-27 year',
             'snippet': 'Please read when you have a moment.',
             'labelIds': ['CATEGORY_PROMOTIONS']}
    with patch.object(SmartScanner, '_load_user_context', return_value=_CTX_SCHOOL), \
         patch('smart_scanner._promotions_hard_suppress_enabled', return_value=True), \
         patch.object(SmartScanner, '_user_in_promotions_allowlist', return_value=True):
        auto, needs = s._keyword_pre_filter([email])
    assert email in needs, 'trust-floor email was re-dropped by Tier 6'
    assert s._capture_verdicts['m4'][1] == 'skip_trust_floor'


# ---------------------------------------------------------------------------
# Amnesty window on/off boundaries.
# ---------------------------------------------------------------------------
def _run_amnesty(email_domain, today, flag_on):
    # Resolve the real window verdict for `today` BEFORE patching the symbol
    # (patching with a self-referential side_effect would recurse).
    in_window = ss._in_back_to_school_window(today)
    s = _scanner(_fresh_skip(email_domain))
    email = {'id': 'mx', 'sender': f'New School <hi@{email_domain}>',
             'subject': 'Fall newsletter', 'snippet': 'a quiet note',
             'labelIds': []}
    with patch.object(SmartScanner, '_load_user_context', return_value=_CTX_EMPTY), \
         patch('smart_scanner._skip_amnesty_enabled', return_value=flag_on), \
         patch('smart_scanner._in_back_to_school_window', return_value=in_window):
        auto, needs = s._keyword_pre_filter([email])
    return s, email, auto, needs


def test_amnesty_on_inside_window_lets_email_reach_ai():
    s, email, auto, needs = _run_amnesty('brightside.co', date(2026, 8, 15), True)
    assert email in needs
    assert s._capture_verdicts['mx'][1] == 'skip_amnesty'


def test_amnesty_on_just_before_window_still_drops():
    # Aug 14 is out of the window -> fresh skip still enforced.
    s, email, auto, needs = _run_amnesty('brightside.co', date(2026, 8, 14), True)
    assert email not in needs
    assert s._capture_verdicts['mx'][1] == 'learned_skip'


def test_amnesty_on_after_window_still_drops():
    # Oct 1 is out of the window -> fresh skip still enforced.
    s, email, auto, needs = _run_amnesty('brightside.co', date(2026, 10, 1), True)
    assert email not in needs
    assert s._capture_verdicts['mx'][1] == 'learned_skip'


def test_amnesty_flag_off_inside_window_is_todays_behavior():
    # Flag OFF, even inside the window: fresh skip drops exactly as today.
    s, email, auto, needs = _run_amnesty('brightside.co', date(2026, 9, 1), False)
    assert email not in needs
    assert s._capture_verdicts['mx'][1] == 'learned_skip'


def test_stale_skip_still_falls_through_flag_off():
    """A STALE skip binding (old last_seen) already falls through to the AI in
    today's behavior, independent of amnesty. Confirms we didn't regress it."""
    s = _scanner([{'domain': 'stale.com', 'classification': 'skip',
                   'confidence': 3, 'last_seen': '2020-01-01 00:00:00'}])
    email = {'id': 'ms', 'sender': 'X <a@stale.com>', 'subject': 'hi',
             'snippet': '', 'labelIds': []}
    with patch.object(SmartScanner, '_load_user_context', return_value=_CTX_EMPTY), \
         patch('smart_scanner._skip_amnesty_enabled', return_value=False):
        auto, needs = s._keyword_pre_filter([email])
    assert email in needs


def test_ai_rejection_finalizes_trust_floor_capture_as_dropped(temp_db):
    """Principal gate 2026-07-18: a trust-floor/amnesty bypass verdict is
    PROVISIONAL. If the AI then rejects the email, the capture_log row must
    finalize as dropped (tier suffixed _ai_rejected) so the recall net
    (verdict='dropped') can see it. If the AI accepts, it stays captured
    with the bypass tier."""
    import smart_scanner as sm
    s = sm.SmartScanner.__new__(sm.SmartScanner)
    s.user_id = 'u-cap'
    s.db = temp_db
    s._capture_verdicts = {
        'rej': ('captured', 'skip_trust_floor', 'registered-program domain over skip', 'a@ps9.org', 'Promo'),
        'acc': ('captured', 'skip_amnesty', 'aug15-sep30 skip amnesty', 'b@ps9.org', 'Phase-In Schedule'),
        'det': ('dropped', 'vendor_denylist', 'denylist', 'c@x.com', 'Sale'),
    }
    s._capture_pending_ai = {'rej': ('a@ps9.org', 'Promo'),
                             'acc': ('b@ps9.org', 'Phase-In Schedule')}
    written_rows = []
    temp_db.log_captures_batch = lambda rows: written_rows.extend(rows) or len(rows)
    import unittest.mock as _m
    with _m.patch.object(sm, '_capture_log_enabled', return_value=True, create=True):
        s._flush_capture_log(kid_related_ids=['acc'])
    by_id = {r[2]: r for r in written_rows}
    assert by_id['rej'][5] == 'dropped'
    assert by_id['rej'][6] == 'skip_trust_floor_ai_rejected'
    assert by_id['acc'][5] == 'captured'
    assert by_id['acc'][6] == 'skip_amnesty'
    assert by_id['det'][5] == 'dropped'  # deterministic verdicts untouched
