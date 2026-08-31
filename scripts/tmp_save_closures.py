#!/usr/bin/env python3
"""One-off helper for the 2026-27 school-closure backfill.

Usage: tmp_save_closures.py <exact children.school string> <json file> [--execute]
The JSON file is a list of {date,title,kind,end_date?} dicts.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

KEY = os.environ['ADMIN_KEY']
BASE = 'https://dailynest.io/admin/school-calendar/set-dates'


def main():
    school = sys.argv[1]
    path = sys.argv[2]
    execute = '--execute' in sys.argv
    dates = json.load(open(path))
    qs = urllib.parse.urlencode(
        {'key': KEY, 'school': school, **({'execute': '1'} if execute else {})})
    body = json.dumps({'school_name': school, 'dates': dates}).encode()
    req = urllib.request.Request(
        BASE + '?' + qs, data=body,
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=90) as r:
        out = json.load(r)
    print('school=%r key=%s n=%s stored=%s' % (
        out.get('school'), out.get('school_key'), out.get('n'),
        out.get('stored', False)))
    for p in out.get('preview') or []:
        print('   %s%s  %-14s %s' % (
            p['date'], ('..' + p['end_date']) if p.get('end_date') else '',
            p['kind'], p['title']))


if __name__ == '__main__':
    main()
