"""Quality comparisons for Digest 2.0 on Grok. Grok does not grade Grok.

Pass/fail is a frozen checklist against Alix's Aug 22 letter (the last
good 2.0 send before Anthropic shut the door) plus a junk trap pack.
Live model calls are opt-in (`XAI_API_KEY` + `--live`). Default tests
score canned parsed dicts so CI never spends.

Every live pack runs 3 times. All three must pass.

Two checklist rows were revised in Dec 2026 because they encoded writer
rules the product later reversed on purpose (see `CARDINAL_REVISIONS`).
Every missed row now carries a plain-English reason built only from
checklist labels, dates and keywords, never from letter text.
"""

from __future__ import annotations

import os
import re
from datetime import datetime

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

# CHECKLIST REVISIONS (Dec 2026, PR #729 review round 4). Two of the ten
# rows below were changed in place; the other eight are unchanged.
# Row 7 was an action for Lucie dated 2026-09-08 with keywords rsvp and
# picnic. It is now the same action with no date allowed ('undated').
# The source email says only "Please RSVP" and states no reply-by date.
# When the row was written (Aug 23, commit 6b97a822) code copied the
# event's day onto an undated RSVP. PR #704 (commit cfb40d4c) added to
# writer rule 1 that an RSVP with no stated due date has a null deadline,
# and PR #708 (commit 6fa49674) deleted the stamping code, so a letter
# that follows today's rules can never carry 2026-09-08 on that RSVP.
# Row 10 was an action for Family with keyword handbook. It now accepts
# Lucie or Unknown (no label). The sentence sits in an email addressed to
# "Dear Pre-K families" and Lucie is the Pre-K child. On Aug 23 writer
# rule 3 named the handbook as its example of a Family task ("a true
# household task (handbook, volunteer shift, background check), is
# Family"). Commit 3425cd8e (Aug 31, "Leave the kid blank unless we are
# sure") removed that sentence: name a kid only when the email names them
# or a grade fits one kid, if unsure use Unknown, never Family. The same
# commit added a last step to the real letter build
# (oneshot_digest.apply_unsure_family_blank) that turns a Family label on
# this very to-do into Unknown.
# Family was first accepted on this row as a harmless alternative. It was
# removed on the founder's instruction of Dec 3 2026, for two reasons.
# First, today's writer rule 3 allows Family only when the email is
# explicitly for the whole household, and this email is addressed to
# Pre-K families and the sentence is about Lucie's records. Second, in the
# letter customers actually get, the kid-label cleanup (kid_tag.py, applied
# by oneshot_digest._one_brain_audit_kid_pills and again by the renderer)
# turns a Family label on this to-do into no label, so a printed Family is
# never a correct outcome. A label of Family or Jack fails.
# `cardinal_before_revisions()` returns the Aug 23 rows, so a run can be
# scored both ways and the two results compared.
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
    {'kind': 'action', 'child': 'Lucie', 'date': None, 'undated': True,
     'needles': ('rsvp', 'picnic')},
    {'kind': 'action', 'child': 'Jack', 'date': None,
     'needles': ('soccer stars',)},
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-10',
     'needles': ('chess',)},
    {'kind': 'action', 'child': ('Lucie', 'Unknown'),
     'date': None, 'needles': ('handbook',)},
)

CARDINAL_REVISIONS = (
    {'row': 'picnic RSVP to-do',
     'was': {'kind': 'action', 'child': 'Lucie', 'date': '2026-09-08',
             'needles': ('rsvp', 'picnic')},
     'now': {'kind': 'action', 'child': 'Lucie', 'date': None,
             'undated': True, 'needles': ('rsvp', 'picnic')},
     'why': ('The email states no reply-by date, and the writer rules '
             'now say an RSVP with no stated due date has no deadline. '
             'A letter that prints the picnic day as the due date fails.')},
    {'row': 'handbook to-do',
     'was': {'kind': 'action', 'child': 'Family', 'date': None,
             'needles': ('handbook',)},
     'now': {'kind': 'action', 'child': ('Lucie', 'Unknown'),
             'date': None, 'needles': ('handbook',)},
     'why': ('The sentence is in a Pre-K families email about Lucie, and '
             'the writer rules say never Family unless the email is '
             'explicitly for the whole household. Lucie or no label '
             '(Unknown) pass; Family and Jack fail.')},
)


def cardinal_before_revisions():
    """The checklist as it was on Aug 23, before CARDINAL_REVISIONS."""
    out = []
    for spec in CARDINAL:
        for rev in CARDINAL_REVISIONS:
            if spec == rev['now']:
                spec = rev['was']
                break
        out.append(spec)
    return tuple(out)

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


_LABEL_SPLIT = re.compile(r'[&,/+\s]+')


def _label_names(label):
    """The set of names in a kid label, lower-cased. "Jack & Lucie",
    "Jack, Lucie", "Lucie and Jack" and "jack/lucie" all give
    {'jack', 'lucie'}. An empty label gives an empty set."""
    parts = _LABEL_SPLIT.split((label or '').strip().lower())
    return frozenset(p for p in parts if p and p != 'and')


def _kid_matches(row, want, exact=False):
    """Does the row's child label satisfy the checklist's child?

    Two rules, kept side by side on purpose. The lenient rule (exact=False)
    lets a combined label such as "Jack & Lucie" or "Jack, Lucie" count for
    a row that names one child. The Aug 23 checklist and the older letter
    path were scored that way, so it stays to reproduce earlier scores.
    The exact rule (exact=True) needs the label to name exactly the same
    children as the answer key, in any order and with any separator. The
    production path uses it, because a tag naming two children on a
    one-child item is a wrong tag for the parent reading it. A combined
    label passes under the exact rule only when the key lists it."""
    if exact:
        if not (want or '').strip():
            return True
        return _label_names(row.get('child')) == _label_names(want)
    got = (row.get('child') or '').strip().lower()
    want = (want or '').strip().lower()
    if not want:
        return True
    if got == want:
        return True
    return want in got.replace(',', ' ').split()


def _kid_ok(row, want, exact=False):
    """`want` is one label or a tuple/list of acceptable labels."""
    if isinstance(want, (tuple, list)):
        wants = list(want)
        if not wants:
            return True
        return any(_kid_matches(row, w, exact=exact) for w in wants)
    return _kid_matches(row, want, exact=exact)


def _row_date(row, kind):
    got = (row.get('date') if kind == 'event'
           else row.get('deadline')) or ''
    return str(got)[:10]


def _date_ok(row, want, kind, undated=False):
    if undated:
        return not _row_date(row, kind)
    if not want:
        return True
    return _row_date(row, kind) == want


def _needles_ok(blob, needles):
    return all(n.lower() in blob for n in needles)


def find_cardinal(parsed, spec, exact_kid=False):
    """First matching visible row, or None."""
    rows = (parsed.get('events') if spec['kind'] == 'event'
            else parsed.get('action_items')) or []
    for row in rows:
        if not isinstance(row, dict):
            continue
        blob = _blob(row)
        if not _needles_ok(blob, spec['needles']):
            continue
        if not _kid_ok(row, spec['child'], exact=exact_kid):
            continue
        if not _date_ok(row, spec['date'], spec['kind'],
                        undated=bool(spec.get('undated'))):
            continue
        return row
    return None


_KIND_WORD = {'action': 'to-do', 'event': 'event'}
_KIND_A = {'action': 'a to-do', 'event': 'an event'}


def _rows_of(parsed, kind):
    rows = (parsed.get('events') if kind == 'event'
            else parsed.get('action_items')) or []
    return [r for r in rows if isinstance(r, dict)]


def explain_miss(parsed, spec, exact_kid=False):
    """Why a checklist row was not found. Built only from the checklist's
    own labels, dates and keywords plus the kind and child label of rows;
    never a letter row's title, task or description."""
    parsed = parsed or {}
    kind = spec['kind']
    other = 'event' if kind == 'action' else 'action'
    word = _KIND_WORD[kind]
    needles = spec['needles']
    undated = bool(spec.get('undated'))
    want_date = 'no date' if (undated or not spec.get('date')) \
        else spec['date']
    want_child = spec['child']
    if isinstance(want_child, (tuple, list)):
        want_child = ' or '.join(want_child)

    same = [r for r in _rows_of(parsed, kind)
            if _needles_ok(_blob(r), needles)]
    for r in same:
        if _kid_ok(r, spec['child'], exact=exact_kid) and not _date_ok(
                r, spec['date'], kind, undated=undated):
            return ('%s has the keywords and the child, but its date '
                    'is %s and the checklist wants %s' % (
                        _KIND_A[kind], _row_date(r, kind) or 'none',
                        want_date))
    for r in same:
        if not _kid_ok(r, spec['child'], exact=exact_kid):
            return ('%s has the keywords, but its child is %s and the '
                    'checklist wants %s' % (
                        _KIND_A[kind],
                        (r.get('child') or '').strip() or 'blank',
                        want_child))
    if any(_needles_ok(_blob(r), needles) for r in _rows_of(parsed, other)):
        return 'no %s has the keywords, %s does' % (word, _KIND_A[other])
    blobs = [_blob(r) for k in ('event', 'action')
             for r in _rows_of(parsed, k)]
    never = [n for n in needles if not any(n.lower() in b for b in blobs)]
    out = 'no row has all the keywords'
    if never:
        out += ' (never seen: %s)' % ', '.join(never)
    return out


def miss_label(m):
    child = m.get('child')
    if isinstance(child, (tuple, list)):
        child = '/'.join(child)
    if m.get('undated'):
        date_part = 'must be undated'
    elif m.get('date'):
        date_part = m['date']
    else:
        date_part = 'no date'
    label = '%s %s %s [%s]' % (
        m.get('kind'), child, date_part,
        ', '.join(m.get('needles') or ()))
    if 'why' in m:
        label += ': %s' % m['why']
    return label


def score_keep(parsed, cardinal=None, exact_kid=False):
    missed = []
    specs = cardinal or CARDINAL
    for spec in specs:
        if find_cardinal(parsed, spec, exact_kid=exact_kid) is None:
            missed.append({
                'child': spec['child'],
                'kind': spec['kind'],
                'date': spec['date'],
                'undated': bool(spec.get('undated')),
                'needles': spec['needles'],
                'why': explain_miss(parsed, spec, exact_kid=exact_kid),
            })
    return {
        'pass': not missed,
        'missed': missed,
        'kept': len(specs) - len(missed),
        'cardinal': len(specs),
        'kid_match': 'exact' if exact_kid else 'combined label counts',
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


def summarize_run(parsed, cardinal=None, junk_needles=None,
                  exact_kid=False):
    keep = score_keep(parsed, cardinal=cardinal, exact_kid=exact_kid)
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
        'n_actions_before_cap': (parsed or {}).get('_actions_before_cap'),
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
    before_cap = len(parsed.get('action_items') or [])
    parsed = oneshot_digest._cap_action_items(parsed)
    parsed['_actions_before_cap'] = before_cap
    parsed['_model'] = model
    parsed['_email_count'] = len(emails)
    return parsed


def ping(client=None):
    """Tiny plumbing check. Does not spend a digest-sized prompt."""
    if client is None:
        if not oneshot_xai_enabled():
            raise RuntimeError('ping needs ONESHOT_XAI_ENABLED=1')
        client = make_client(timeout=60.0)
    model = resolve_model('claude-sonnet-4-6')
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
                lines.append('    missed %s' % miss_label(m))
            for h in (r.get('junk') or {}).get('hits') or []:
                lines.append('    junk [%s] %s' % (
                    h['needle'], h.get('title') or ''))
            if not r.get('pass'):
                for line in r.get('preview') or []:
                    lines.append('    %s' % line)
    lines.append('OVERALL: ' + ('PASS' if report.get('pass') else 'FAIL'))
    return '\n'.join(lines)
