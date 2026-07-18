"""Finding #5: Gmail files Evite/Paperless Post invites under Social, and the
scan query excluded -category:social, dropping them before classification.
The query now carves out known invite platforms.

September audit ("Social-category exclusion" pair): Gmail also files
school-community platforms (ParentSquare, ClassDojo, ClassTag, TalkingPoints,
Band, etc.) under Social. Their fall onboarding / class-list mail was fetched
by nothing — no capture_log row, invisible to every net. The carve-out now
includes those school-community platforms too, while STILL excluding retail
Social-tab volume."""
from unittest.mock import MagicMock, patch

from smart_scanner import SmartScanner


def _scanner():
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
        s.client = MagicMock()
    s.service = MagicMock()
    s.user_id = 'u123'
    return s


def test_scan_query_carves_out_invite_platforms():
    q = SmartScanner._build_scan_query(1780000000)
    assert 'after:1780000000' in q
    assert '-category:social' in q
    assert 'from:paperlesspost.com' in q
    assert 'from:evite.com' in q
    # structure: in-window AND (not-social OR invite-sender)
    assert '(-category:social OR ' in q


def test_scan_query_carves_out_school_community_platforms():
    """The new fix: school-community platforms Gmail files under Social are
    now fetched, so a fall class-list / 'Ms. Rivera posted...' email survives
    to the cascade + AI instead of being dropped at the query."""
    q = SmartScanner._build_scan_query(1780000000)
    assert 'from:parentsquare.com' in q
    assert 'from:classdojo.com' in q
    assert 'from:classtag.com' in q
    assert 'from:talkingpoints.org' in q
    assert 'from:band.us' in q


def test_scan_query_still_excludes_retail_social():
    """Negative: we did NOT drop -category:social wholesale. Retail/social-media
    mail (a Facebook notification, a retailer's Social-tab blast from a domain
    NOT in the carve-out) is still excluded — the exclusion clause remains and
    only the carved-out platforms bypass it."""
    q = SmartScanner._build_scan_query(1780000000)
    assert '-category:social' in q
    # A retail domain is not carved out.
    assert 'from:oldnavy.com' not in q
    assert 'from:facebookmail.com' not in q
    # The carve-out is an OR *inside* the social clause, not a blanket removal.
    assert q.count('-category:social') == 1


def test_carveout_domains_deduped_and_include_both_sets():
    domains = SmartScanner._social_fetch_carveout_domains()
    # No duplicates.
    assert len(domains) == len(set(domains))
    # Both invite and school-platform sets present.
    assert 'evite.com' in domains
    assert 'parentsquare.com' in domains


def test_social_excluded_count_queries_and_is_fail_open():
    """The visibility count issues a category:social list scoped to mail NOT in
    the carve-out, and never raises."""
    s = _scanner()
    resp = MagicMock()
    resp.execute.return_value = {'resultSizeEstimate': 42}
    s.service.users().messages().list.return_value = resp

    s._log_social_excluded_count(1780000000)  # must not raise

    # Inspect the query the count used.
    _, kwargs = s.service.users().messages().list.call_args
    q = kwargs['q']
    assert 'category:social' in q
    assert 'after:1780000000' in q
    # It excludes the carve-out platforms (we only want the STILL-dropped tail).
    assert '-(' in q
    assert 'parentsquare.com' in q


def test_social_excluded_count_swallows_errors():
    """A Gmail API error in the telemetry path must never break the scan."""
    s = _scanner()
    s.service.users().messages().list.side_effect = RuntimeError('boom')
    # Fail-open: returns None, no exception.
    assert s._log_social_excluded_count(1780000000) is None
