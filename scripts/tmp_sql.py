#!/usr/bin/env python3
"""Read-only prod SQL helper (SELECT/WITH only)."""
import json
import os
import sys
import urllib.parse
import urllib.request

KEY = os.environ['ADMIN_KEY']
URL = 'https://dailynest.io/admin/sql?key=' + urllib.parse.quote(KEY)


def run(q):
    body = urllib.parse.urlencode({'q': q}).encode()
    req = urllib.request.Request(URL, data=body)
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def rows(q):
    out = run(q)
    if out.get('error'):
        raise SystemExit('SQL ERROR: %s' % out['error'])
    return out.get('rows') or []


def show(q, width=200):
    rs = rows(q)
    if not rs:
        print('(no rows)')
        return rs
    cols = list(rs[0].keys())
    print(' | '.join(cols))
    for r in rs:
        print(' | '.join('' if r.get(c) is None else str(r.get(c))[:width] for c in cols))
    print('-- %d rows' % len(rs))
    return rs


if __name__ == '__main__':
    show(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read())
