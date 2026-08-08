"""FIX 3 (September audit finding #5) — MAX_FETCH truncation visibility +
oldest-first on catch-up.

Gmail's messages.list returns newest-first. messages[:MAX_FETCH] silently
discarded the oldest remainder — no log line, no capture_log row — so a 48-72h
September catch-up on a heavy inbox lost precisely the oldest tail the catch-up
existed to recover.

Fix:
  - a loud '[Scanner] MAX_FETCH TRUNCATION' log line whenever the list overruns
    the cap (fetched vs list total);
  - on a CATCH-UP scan (hours_back beyond the normal 24h window) keep the OLDEST
    MAX_FETCH messages so the at-risk tail survives; normal scans keep newest.
"""
from unittest.mock import MagicMock, patch

from smart_scanner import SmartScanner


# MAX_FETCH is a local const in _fetch_email_metadata (default 600 as of
# 2026-08-08, overridable via SCAN_MAX_FETCH); keep this in sync.
MAX_FETCH = 600


def _scanner():
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
        s.client = MagicMock()
    s.service = MagicMock()
    return s


def _wire_list(service, total):
    """Wire messages().list() to return `total` messages, NEWEST-FIRST, paged
    at 200. IDs encode age: 'm00000' is newest, higher index is older. Wire
    messages().get() to echo a minimal metadata payload for any id."""
    pages = []
    ids = [f"m{n:05d}" for n in range(total)]  # newest-first
    for i in range(0, total, 200):
        chunk = ids[i:i + 200]
        nxt = f"tok{i}" if i + 200 < total else None
        pages.append({'messages': [{'id': x} for x in chunk],
                      'nextPageToken': nxt})

    calls = {'i': 0}

    def _list(userId, q, maxResults, pageToken=None):
        # The Social-exclusion telemetry count issues its own one-shot
        # positive 'category:social' list; it must NOT consume a page.
        if 'category:social' in q and '-category:social' not in q:
            resp = MagicMock()
            resp.execute.return_value = {'resultSizeEstimate': 0}
            return resp
        resp = MagicMock()
        resp.execute.return_value = pages[calls['i']]
        calls['i'] += 1
        return resp
    service.users().messages().list.side_effect = _list

    def _get(userId, id, format, metadataHeaders):
        resp = MagicMock()
        resp.execute.return_value = {
            'snippet': '', 'labelIds': [],
            'payload': {'headers': [
                {'name': 'From', 'value': f'{id}@x.com'},
                {'name': 'Subject', 'value': id},
                {'name': 'Date', 'value': ''},
            ]},
        }
        return resp
    service.users().messages().get.side_effect = _get


def test_truncation_logs_when_over_cap(capsys):
    s = _scanner()
    _wire_list(s.service, total=MAX_FETCH + 150)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=24)
    out = capsys.readouterr().out
    assert 'MAX_FETCH TRUNCATION' in out
    assert len(meta) == MAX_FETCH


def test_no_truncation_log_under_cap(capsys):
    s = _scanner()
    _wire_list(s.service, total=MAX_FETCH - 50)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=72)
    out = capsys.readouterr().out
    assert 'MAX_FETCH TRUNCATION' not in out
    assert len(meta) == MAX_FETCH - 50


def test_catch_up_keeps_oldest_tail(capsys):
    """A catch-up scan (hours_back=72) truncating past the cap keeps the OLDEST
    messages. Oldest = highest index id ('m00549' ... down to 'm00150')."""
    total = MAX_FETCH + 150
    s = _scanner()
    _wire_list(s.service, total=total)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=72)
    ids = {m['id'] for m in meta}
    assert len(ids) == MAX_FETCH
    # The oldest message must survive; the newest must be dropped.
    assert f"m{total - 1:05d}" in ids      # oldest kept
    assert 'm00000' not in ids             # newest dropped
    out = capsys.readouterr().out
    assert 'oldest-first' in out


def test_normal_scan_keeps_newest_head(capsys):
    """A normal 24h scan truncating past the cap keeps the NEWEST messages."""
    total = MAX_FETCH + 150
    s = _scanner()
    _wire_list(s.service, total=total)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=24)
    ids = {m['id'] for m in meta}
    assert len(ids) == MAX_FETCH
    assert 'm00000' in ids                 # newest kept
    assert f"m{total - 1:05d}" not in ids  # oldest dropped
    out = capsys.readouterr().out
    assert 'newest-first' in out
