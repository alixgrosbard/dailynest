"""Finding #5: Gmail files Evite/Paperless Post invites under Social, and the
scan query excluded -category:social, dropping them before classification.
The query now carves out known invite platforms."""
from smart_scanner import SmartScanner


def test_scan_query_carves_out_invite_platforms():
    q = SmartScanner._build_scan_query(1780000000)
    assert 'after:1780000000' in q
    assert '-category:social' in q
    assert 'from:paperlesspost.com' in q
    assert 'from:evite.com' in q
    # structure: in-window AND (not-social OR invite-sender)
    assert '(-category:social OR ' in q
