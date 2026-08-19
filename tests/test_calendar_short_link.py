"""Shorten the +Calendar links (2026-06-05, founder size-reduction #2).

Each +Calendar link embedded the FULL Google Calendar URL (title/date/description)
a second time inside the tracked link's `next=` param -- ~776 chars x 15 = ~8KB of
the digest. The email already carries the event id and already redirects through
/track, so we drop the embedded `next` and rebuild the Google Calendar URL
server-side from the stored event at click time. The token is unchanged (it never
signed `next`), so click telemetry still verifies. Same destination for the user.
"""
from digest_sender import (signed_track_url, verify_track_token,
                            _gcal_url_for_event)
from urllib.parse import urlparse, parse_qs


def test_short_link_omits_next_but_token_still_verifies():
    # A realistic +Calendar destination (the real ones run ~400-700 chars).
    full = ('https://calendar.google.com/calendar/render?action=TEMPLATE'
            '&text=%5BLucie%5D+Ramapo+Country+Day+Camp&dates=20260629%2F20260630'
            '&details=' + 'Camp+starts+Monday.+Bus+13+pick-up+8AM.+' * 6)
    short = signed_track_url('https://dailynest.io', 'u1', 'event', 'e1',
                             'add_to_calendar', full, source='digest',
                             embed_dest=False)
    embedded = signed_track_url('https://dailynest.io', 'u1', 'event', 'e1',
                                'add_to_calendar', full, source='digest')
    q = parse_qs(urlparse(short).query)
    assert 'next' not in q                      # the giant URL is gone
    assert q['id'] == ['e1'] and q['aff'] == ['add_to_calendar']
    assert verify_track_token('u1', 'event', 'e1', 'add_to_calendar', q['t'][0])
    # the short link is far smaller than what ships in the email today
    assert len(short) < len(embedded)
    assert len(short) < 130


def test_default_still_embeds_next_for_backcompat():
    full = 'https://calendar.google.com/calendar/render?action=TEMPLATE&text=Foo'
    url = signed_track_url('https://dailynest.io', 'u1', 'event', 'e1',
                           'add_to_calendar', full, source='digest')
    q = parse_qs(urlparse(url).query)
    assert q.get('next') == [full]              # unchanged default behavior


def test_gcal_url_for_event_rebuilds_from_row():
    ev = {'title': 'Camp bus 13', 'start_time': '2026-06-29',
          'end_time': None, 'description': 'Bus 13 pick-up 8:00 AM',
          'all_day': 1, 'child_name': 'Jack'}
    url = _gcal_url_for_event(ev)
    assert url.startswith('https://calendar.google.com/calendar/render?')
    assert 'action=TEMPLATE' in url
    assert '20260629' in url                    # the date made it in
    assert 'Camp+bus+13' in url or 'Camp%20bus%2013' in url


def test_gcal_url_for_event_empty_returns_empty():
    assert _gcal_url_for_event({}) == ''
    assert _gcal_url_for_event(None) == ''


def test_track_endpoint_rebuilds_calendar_redirect(client, temp_db):
    # End-to-end: a short +Calendar link (no embedded URL) must 302 to the real
    # Google Calendar page, rebuilt server-side from the stored event.
    import uuid
    from urllib.parse import urlparse
    uid = temp_db.create_user('cal@x.com', 'g-cal', 'Cal')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(eid, 'Camp bus 13', '2026-06-29',
                              user_id=uid, child_name='Jack')
    url = signed_track_url('http://localhost', uid, 'event', eid,
                           'add_to_calendar',
                           'https://calendar.google.com/calendar/render?action=TEMPLATE',
                           embed_dest=False)
    p = urlparse(url)
    r = client.get(p.path + '?' + p.query, follow_redirects=False)
    assert r.status_code == 302
    loc = r.headers['Location']
    assert loc.startswith('https://calendar.google.com/calendar/render')
    assert '20260629' in loc        # rebuilt from the stored event's date


def test_track_allows_gmail_search_see_email_fallback(client):
    """See email with a subject but no Gmail id is a mail.google.com
    search. /track used to reject that host and dump every unmatched
    button on /dashboard — the same page for every row (lcfreeman
    2026-08-19)."""
    from urllib.parse import urlencode
    next_url = ('https://mail.google.com/mail/u/0/#search/'
                'subject%3A(Picture%20Day)')
    r = client.get('/track?' + urlencode({
        'u': 'u1', 'kind': 'event', 'id': 'e1', 'aff': 'see_email',
        'src': 'digest', 't': 'not-a-real-token', 'next': next_url,
    }), follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['Location'] == next_url


def test_track_still_blocks_unknown_external_hosts(client):
    from urllib.parse import urlencode
    r = client.get('/track?' + urlencode({
        'u': 'u1', 'kind': 'event', 'id': 'e1', 'aff': 'see_email',
        'src': 'digest', 't': 'x', 'next': 'https://evil.example/phish',
    }), follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['Location'] == '/dashboard'
