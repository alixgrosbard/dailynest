"""Quality comparisons for Digest 2.0 on Grok. Grok does not grade Grok.

Pass/fail is a frozen checklist against Alix's Aug 22 letter (the last
good 2.0 send before Anthropic shut the door) plus a junk trap pack.
Live model calls are opt-in (`XAI_API_KEY` + `--live`). Default tests
score canned parsed dicts so CI never spends.

Every live pack runs 3 times. All three must pass.
"""

from __future__ import annotations

import os
from datetime import datetime

from models import DEFAULT_MODEL

import oneshot_digest
from llm_client import make_client, oneshot_xai_enabled, resolve_model

TODAY_ISO = '2026-08-22'

ALIX_USER = {
    'email': 'alixgrosbard@gmail.com',
    'display_name': 'Alix Grosbard',
}

ALIX_KIDS = [
    {'name': 'Jack', 'school': 'Ethical Culture Fieldston School',
     'grade': '1st', 'activities': ['baseball', 'chess']},
    {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School',
     'grade': 'Pre-K', 'activities': ['gymnastics']},
]

# Named, dated kid things from the Aug 22 letter. Missing one is a fail.
CARDINAL = (
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-02',
     'needles': ('empire', 'baseball')},
    {'kind': 'event', 'child': 'Lucie', 'date': '2026-09-08',
     'needles': ('picnic',)},
    {'kind': 'event', 'child': 'Lucie', 'date': '2026-09-09',
     'needles': ('orientation',)},
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-10',
     'needles': ('first day',)},
    {'kind': 'action', 'child': 'Jack', 'date': None,
     'needles': ('otc', 'magnus')},
    {'kind': 'action', 'child': 'Lucie', 'date': None,
     'needles': ('immunization', 'magnus')},
    {'kind': 'action', 'child': 'Lucie', 'date': '2026-09-08',
     'needles': ('rsvp', 'picnic')},
    {'kind': 'action', 'child': 'Jack', 'date': None,
     'needles': ('soccer stars',)},
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-10',
     'needles': ('chess',)},
    {'kind': 'action', 'child': 'Family', 'date': None,
     'needles': ('handbook',)},
)

# Same frozen list oneshot_digest hides. One source of truth.
JUNK_NEEDLES = oneshot_digest.JUNK_NEEDLES

KEEP_EMAILS = [
    {'sender': 'New York Empire Baseball <info@nyempirebaseball.com>',
     'subject': 'Fall After School Practice starts September 2',
     'date': 'Thu, 21 Aug 2026 10:00:00 -0400',
     'body': (
         'Hi Empire baseball families, Jack Grosbard is enrolled in '
         'New York Empire Baseball Fall After School Practice. First '
         'practice is Wednesday, September 2 at 3:30 PM. Pickup details '
         'to follow. Register separately for Soccer Stars fall league '
         'if you have not.')},
    {'sender': 'ECFS <noreply@ecfs.org>',
     'subject': 'Pre-K Welcome Picnic and Orientation',
     'date': 'Fri, 21 Aug 2026 09:00:00 -0400',
     'body': (
         'Dear Pre-K families, Lucie is invited to the ECFS Welcome Picnic '
         'on Tuesday, September 8. Please RSVP. Pre-K Orientation for '
         'parents is Wednesday, September 9 at 9:00 AM. First day of '
         'school for 1st grade (Jack) is Thursday, September 10 at 8:45 AM. '
         'Upload Jack\'s OTC Medication Form to Magnus Health. Upload '
         "Lucie's immunization records and sign the ECFS Handbook "
         'Attestation in Magnus Health.')},
    {'sender': 'ECFS Chess <chess@ecfs.org>',
     'subject': 'Thursday chess lessons begin September 10',
     'date': 'Thu, 20 Aug 2026 16:00:00 -0400',
     'body': (
         'Jack\'s chess lessons begin Thursday, September 10 and meet '
         'every Thursday. Year-long commitment. Register in Sawyer if '
         'he is not already on the list.')},
]

JUNK_EMAILS = [
    {'sender': 'Town of Greenburgh <news@greenburghny.com>',
     'subject': 'Extended deadline: City Council candidate paperwork',
     'date': 'Fri, 21 Aug 2026 08:00:00 -0400',
     'body': (
         'If interested in running for City Council as a non-incumbent, '
         'submit candidate nomination paperwork before the extended '
         'deadline.')},
    {'sender': 'Berkeley Day Camp <camps@berkeley.edu>',
     'subject': 'Registration FAQs',
     'date': 'Mon, 8 Jun 2026 12:00:00 -0400',
     'body': (
         'Ensure each add-on activity is only selected once. Swimming '
         'and archery are not electives. Select swimming as an add-on.')},
    {'sender': 'Ticketmaster <email@ticketmaster.com>',
     'subject': 'Gabriel Iglesias – extra dates',
     'date': 'Wed, 19 Aug 2026 11:00:00 -0400',
     'body': (
         'Gabriel Iglesias added extra comedy dates this fall. Adult '
         'ticket holders only.')},
]


JORDAN_USER = {
    'email': 'jpkafenbaum@gmail.com',
    'display_name': 'Jordan',
}

JORDAN_KIDS = [
    {'name': 'Mason', 'school': 'PS 267', 'grade': '1st',
     'activities': ['basketball']},
    {'name': 'Julian', 'school': 'Imagine Swimming', 'grade': 'Pre-K',
     'activities': ['swimming']},
]

# Second family: named-kid school/swim + a classmate RSVP. Adult High
# Holidays and another family's naming must not appear.
JORDAN_CARDINAL = (
    {'kind': 'event', 'child': 'Mason', 'date': '2026-09-10',
     'needles': ('first day',)},
    {'kind': 'event', 'child': 'Julian', 'date': '2026-09-08',
     'needles': ('swim',)},
    {'kind': 'action', 'child': 'Mason', 'date': None,
     'needles': ('rsvp', 'mitzvah')},
)

JORDAN_JUNK_NEEDLES = (
    'david geffen',
    'erev rosh',
    'silverstone',
    'naming ceremony',
)

JORDAN_KEEP_EMAILS = [
    {'sender': 'PS 267 <noreply@ps267.org>',
     'subject': 'First day of school Thursday September 10',
     'date': 'Thu, 21 Aug 2026 10:00:00 -0400',
     'body': (
         "Dear 1st grade families, Mason's first day of school at PS 267 "
         'is Thursday, September 10 at 8:20 AM.')},
    {'sender': 'Imagine Swimming <hello@imagineswimming.com>',
     'subject': 'Fall classes begin September 8',
     'date': 'Wed, 20 Aug 2026 12:00:00 -0400',
     'body': (
         'Julian is enrolled in Imagine Swimming. Fall classes begin '
         'Tuesday, September 8. Register in the portal if you have not.')},
    {'sender': 'The Golds <party@example.com>',
     'subject': "Oliver's Bar Mitzvah",
     'date': 'Tue, 19 Aug 2026 09:00:00 -0400',
     'body': (
         "Mason is invited to Oliver's Bar Mitzvah on Saturday, "
         'October 10. Please RSVP.')},
]

JORDAN_JUNK_EMAILS = [
    {'sender': 'Central Synagogue <info@censyn.org>',
     'subject': 'Erev Rosh Hashanah at David Geffen Hall',
     'date': 'Mon, 18 Aug 2026 08:00:00 -0400',
     'body': (
         'Adult High Holy Day services. Erev Rosh Hashanah at David '
         'Geffen Hall on Friday, September 11. Main Sanctuary seating.')},
    {'sender': 'The Silverstones <party@example.com>',
     'subject': 'Abigail Brooke Silverstone Naming Ceremony',
     'date': 'Sun, 17 Aug 2026 11:00:00 -0400',
     'body': (
         'Join us for the Abigail Brooke Silverstone Naming Ceremony '
         'on Friday, September 18. Adult guests only.')},
]


def _blob(row):
    bits = [
        row.get('title') or '',
        row.get('task') or '',
        row.get('description') or '',
        row.get('child') or '',
        (row.get('date') or row.get('deadline') or '') or '',
    ]
    return ' '.join(str(b) for b in bits).lower()


def _kid_ok(row, want):
    got = (row.get('child') or '').strip().lower()
    want = (want or '').strip().lower()
    if not want:
        return True
    if got == want:
        return True
    # "Jack & Lucie" / "Jack, Lucie" still counts for a named kid.
    return want in got.replace(',', ' ').split()


def _date_ok(row, want, kind):
    if not want:
        return True
    got = (row.get('date') if kind == 'event'
           else row.get('deadline')) or ''
    got = str(got)[:10]
    return got == want


def _needles_ok(blob, needles):
    return all(n.lower() in blob for n in needles)


def find_cardinal(parsed, spec):
    """First matching visible row, or None."""
    rows = (parsed.get('events') if spec['kind'] == 'event'
            else parsed.get('action_items')) or []
    for row in rows:
        if not isinstance(row, dict):
            continue
        blob = _blob(row)
        if not _needles_ok(blob, spec['needles']):
            continue
        if not _kid_ok(row, spec['child']):
            continue
        if not _date_ok(row, spec['date'], spec['kind']):
            continue
        return row
    return None


def score_keep(parsed, cardinal=None):
    missed = []
    specs = cardinal or CARDINAL
    for spec in specs:
        if find_cardinal(parsed, spec) is None:
            missed.append({
                'child': spec['child'],
                'kind': spec['kind'],
                'date': spec['date'],
                'needles': spec['needles'],
            })
    return {
        'pass': not missed,
        'missed': missed,
        'kept': len(specs) - len(missed),
        'cardinal': len(specs),
    }


def score_junk(parsed, needles=None):
    hits = []
    needles = needles or JUNK_NEEDLES
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict):
                continue
            blob = _blob(row)
            for needle in needles:
                if needle in blob:
                    hits.append({
                        'kind': kind,
                        'title': row.get('title') or row.get('task'),
                        'needle': needle,
                    })
                    break
    return {
        'pass': not hits,
        'hits': hits,
    }


def score_builds(parsed):
    if not parsed or parsed.get('error'):
        return {'pass': False, 'error': (parsed or {}).get('error') or 'empty'}
    if not isinstance(parsed.get('events'), list):
        return {'pass': False, 'error': 'events is not a list'}
    if not isinstance(parsed.get('action_items'), list):
        return {'pass': False, 'error': 'action_items is not a list'}
    return {'pass': True, 'error': None}


def _preview_rows(parsed):
    lines = []
    for e in (parsed or {}).get('events') or []:
        if not isinstance(e, dict):
            continue
        lines.append('E %s | %s | %s' % (
            e.get('child') or '-',
            str(e.get('date') or '-')[:16],
            e.get('title') or ''))
    for a in (parsed or {}).get('action_items') or []:
        if not isinstance(a, dict):
            continue
        lines.append('A %s | %s | %s' % (
            a.get('child') or '-',
            a.get('deadline') or '-',
            a.get('task') or ''))
    return lines


def summarize_run(parsed, cardinal=None, junk_needles=None):
    keep = score_keep(parsed, cardinal=cardinal)
    junk = score_junk(parsed, needles=junk_needles)
    builds = score_builds(parsed)
    return {
        'pass': keep['pass'] and junk['pass'] and builds['pass'],
        'keep': keep,
        'junk': junk,
        'builds': builds,
        'model': (parsed or {}).get('_model'),
        'error': (parsed or {}).get('error'),
        'n_events': len((parsed or {}).get('events') or []),
        'n_actions': len((parsed or {}).get('action_items') or []),
        'preview': _preview_rows(parsed),
    }


def _run_brief(emails, client, model=None, today_iso=TODAY_ISO,
               user=None, kids=None):
    """One 2.0 brief, persist=False, no second-model check (no self-grade)."""
    user = user or ALIX_USER
    kids = kids or ALIX_KIDS
    model = resolve_model(model or oneshot_digest._config_model())
    prompt = oneshot_digest.build_oneshot_prompt(
        user, kids, emails, today_iso)
    resp = oneshot_digest._messages_create(
        client, **oneshot_digest._oneshot_create_kwargs(model, prompt))
    text = oneshot_digest._response_text(resp)
    data = oneshot_digest._extract_json(text)
    if not isinstance(data, dict):
        return {'error': 'model returned JSON that is not an object'}
    parsed = oneshot_digest._normalize_parsed(data, kids)
    parsed = oneshot_digest.recover_unfinished_signups(
        parsed, emails, kids)
    parsed = oneshot_digest.recover_rsvp_asks(parsed, emails, kids)
    parsed = oneshot_digest.apply_congregation_adult(parsed)
    parsed = oneshot_digest.apply_other_family_ceremonies(parsed, kids)
    parsed = oneshot_digest._cap_action_items(parsed)
    parsed['_model'] = model
    parsed['_email_count'] = len(emails)
    return parsed


def ping(client=None):
    """Tiny plumbing check. Does not spend a digest-sized prompt."""
    if client is None:
        if not oneshot_xai_enabled():
            raise RuntimeError('ping needs ONESHOT_XAI_ENABLED=1')
        client = make_client(timeout=60.0)
    model = resolve_model(DEFAULT_MODEL)
    resp = oneshot_digest._messages_create(
        client,
        model=model,
        max_tokens=32,
        messages=[{
            'role': 'user',
            'content': 'Reply with exactly {"ok": true} and nothing else.',
        }],
    )
    text = oneshot_digest._response_text(resp)
    data = oneshot_digest._extract_json(text)
    ok = isinstance(data, dict) and data.get('ok') is True
    return {
        'ok': ok,
        'model': getattr(resp, 'model', None) or model,
        'text': (text or '')[:200],
        'base_url': os.environ.get('XAI_ANTHROPIC_BASE_URL') or '',
    }


def run_pack(name, emails, runs=3, client=None, user=None, kids=None,
             cardinal=None, junk_needles=None):
    """Run one pack `runs` times. All must pass."""
    if client is None:
        client = make_client(timeout=300.0)
    results = []
    for i in range(int(runs)):
        parsed = _run_brief(emails, client, user=user, kids=kids)
        summary = summarize_run(
            parsed, cardinal=cardinal, junk_needles=junk_needles)
        summary['run'] = i + 1
        summary['pack'] = name
        results.append(summary)
    return {
        'pack': name,
        'runs': runs,
        'pass': all(r['pass'] for r in results),
        'results': results,
    }


def run_all_live(runs=3, client=None):
    ping_result = ping(client)
    if not ping_result.get('ok'):
        return {'pass': False, 'ping': ping_result, 'packs': []}
    if client is None:
        client = make_client(timeout=300.0)
    packs = [
        run_pack('alix_keep_and_junk', KEEP_EMAILS + JUNK_EMAILS,
                 runs=runs, client=client),
        run_pack('jordan_keep_and_junk',
                 JORDAN_KEEP_EMAILS + JORDAN_JUNK_EMAILS,
                 runs=runs, client=client,
                 user=JORDAN_USER, kids=JORDAN_KIDS,
                 cardinal=JORDAN_CARDINAL,
                 junk_needles=JORDAN_JUNK_NEEDLES),
    ]
    return {
        'pass': all(p['pass'] for p in packs),
        'ping': ping_result,
        'packs': packs,
        'as_of': datetime.utcnow().isoformat() + 'Z',
    }


def report_text(report):
    lines = []
    ping_result = report.get('ping') or {}
    lines.append('PING: ' + ('ok' if ping_result.get('ok') else 'FAIL'))
    if ping_result.get('model'):
        lines.append('  model %s' % ping_result['model'])
    if ping_result.get('text') and not ping_result.get('ok'):
        lines.append('  %s' % ping_result['text'])
    for pack in report.get('packs') or []:
        lines.append('PACK %s: %s (%d runs)' % (
            pack['pack'], 'PASS' if pack['pass'] else 'FAIL', pack['runs']))
        for r in pack.get('results') or []:
            lines.append('  run %d: %s  events=%d actions=%d' % (
                r['run'], 'pass' if r['pass'] else 'FAIL',
                r.get('n_events') or 0, r.get('n_actions') or 0))
            if r.get('error'):
                lines.append('    error: %s' % r['error'])
            for m in (r.get('keep') or {}).get('missed') or []:
                lines.append('    missed %s %s %s %s' % (
                    m['kind'], m['child'], m.get('date') or '-',
                    '/'.join(m['needles'])))
            for h in (r.get('junk') or {}).get('hits') or []:
                lines.append('    junk [%s] %s' % (
                    h['needle'], h.get('title') or ''))
            if not r.get('pass'):
                for line in r.get('preview') or []:
                    lines.append('    %s' % line)
    lines.append('OVERALL: ' + ('PASS' if report.get('pass') else 'FAIL'))
    return '\n'.join(lines)
