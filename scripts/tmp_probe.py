#!/usr/bin/env python3
"""Probe a page for calendar links (PDF / ICS / calendar-ids). One-off helper."""
import re
import sys
import html
import urllib.request

UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/126 Safari/537.36'
PAT = re.compile(r'calendar|20\s?26|26-?27|2627|important.?dates|closur|holiday|ics|ical',
                 re.I)


def probe(url):
    print('=== ' + url)
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        with urllib.request.urlopen(req, timeout=40) as r:
            body = r.read().decode('utf-8', 'replace')
            final = r.geturl()
    except Exception as e:
        print('   ERR %s' % e)
        return
    if final != url:
        print('   -> %s' % final)
    seen = set()
    for m in re.finditer(r'href=["\']([^"\']+)["\'][^>]*>(.{0,160}?)<', body, re.S):
        u = m.group(1)
        txt = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', html.unescape(m.group(2)))).strip()
        if not PAT.search(u + ' ' + txt):
            continue
        if u in seen:
            continue
        seen.add(u)
        print('   %-95s | %s' % (u[:95], txt[:70]))
    for cid in set(re.findall(r'data-calendar-ids=["\']([^"\']*)["\']', body)):
        print('   data-calendar-ids=%s' % cid)


if __name__ == '__main__':
    for a in sys.argv[1:]:
        probe(a)
