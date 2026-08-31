#!/usr/bin/env python3
"""Render the 'days off we hold for them' page body for every family, from prod rows."""
import json
import datetime as dt
from collections import OrderedDict

import school_calendar as sc

TODAY = dt.date(2026, 8, 31)
KIND_LABEL = {
    'no_school': 'off',
    'half_day': 'half day',
    'pd_day': 'off, staff day',
    'conference': 'off, conferences',
    'first_last_day': 'first/last day',
}

events = json.load(open('/tmp/events.json'))
children = json.load(open('/tmp/children.json'))

by_key = OrderedDict()
for e in events:
    by_key.setdefault(e['school_key'], {'name': e['school_name'], 'rows': []})['rows'].append(e)


def fmt(d):
    return dt.date.fromisoformat(d).strftime('%-d %b %y')


def line(e):
    label = KIND_LABEL.get(e['kind'], e['kind'])
    span = fmt(e['date'])
    last = e['date']
    if e.get('end_date') and e['end_date'] != e['date']:
        span += '\u2013' + fmt(e['end_date'])
        last = e['end_date']
    s = '- %s \u00b7 %s (%s)' % (span, e['title'], label)
    if dt.date.fromisoformat(last) < TODAY:
        s += ' ~~past~~'
    return s


def body_for(email, kids):
    """kids = list of children rows for this family."""
    seen = OrderedDict()
    for k in kids:
        key = sc.school_key(k.get('school'))
        if not key or key not in by_key:
            continue
        seen.setdefault(key, by_key[key])
    if not seen:
        return None, 0
    total = sum(len(v['rows']) for v in seen.values())
    out = ['## The days off we hold for them', '']
    out.append('Closures only \u2014 no concerts, picture days or open houses. '
               'Past dates are struck through and never render. **%d dates.**' % total)
    for key, v in seen.items():
        out.append('')
        out.append('**%s**' % v['name'])
        for e in sorted(v['rows'], key=lambda r: (r['date'], r['title'])):
            out.append(line(e))
    return '\n'.join(out), total


fams = OrderedDict()
for c in children:
    fams.setdefault(c['email'], []).append(c)

if __name__ == '__main__':
    import sys
    only = sys.argv[1:] 
    for email, kids in fams.items():
        if only and email not in only:
            continue
        b, n = body_for(email, kids)
        if not b:
            continue
        print('===== %s  (%d dates)' % (email, n))
        print(b)
        print()
