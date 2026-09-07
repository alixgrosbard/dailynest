#!/usr/bin/env python3
"""Measure every /admin/flags switch before anyone deletes one.

WHY THIS EXISTS

There are hundreds of on/off switches against a freeze that said stop adding
them. Almost none has been turned off and deleted. A first scan that looked
only for ``os.environ.get`` reported 71 dead switches; nearly all were wrong,
because the code also reads them through helpers (``env_flag('X')``,
``_lk_on('X')``, ``_env_int('X', ...)``).

This file is the measurement. It does not delete anything. It answers:

- which switches are registered
- which are actually read (the name as a quoted string, every helper)
- which have a stated retirement condition
- when a live ``/admin/flags`` dump is handed in, which are on in production

A switch that is ON in production cannot just be deleted. Making it
permanent is a real change and needs its own test.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from collections import Counter

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

# Deliberately inert, and the CODE says so. Same list as PR 214's honesty
# test. A name may only sit here when the owning module explains why it is
# not wired — never to silence a switch someone forgot to wire.
KNOWN_INERT = {
    'WEEKLY_NUMBER_RUNS': (
        'weekly_number.configured_runs() returns 1 unconditionally; '
        'the median-of-N path is not wired.'
    ),
}

# Files whose reads can change what a parent sees (the letter, a CRM email,
# an SMS). Used to split "a parent could notice" from "admin/ops only".
_LETTER = {
    'digest_sender.py', 'oneshot_digest.py', 'oneshot_cutover.py',
    'oneshot_prompt_variants.py', 'claude_parser.py', 'smart_scanner.py',
    'main.py', 'digest_worth.py', 'digest_safety_gate.py',
    'clue_attribution.py', 'context_bullets.py', 'missing_dates.py',
    'roundup_source.py', 'judge_sweep.py', 'judgment_layer.py',
    'judge_consumer.py', 'family_filters.py', 'membership_org_filter.py',
    'civic_content.py', 'grade_utils.py', 'attribution_rules.py',
    'invite_card.py', 'camp_week_authority.py', 'letter_ledger.py',
    'letter_ledger_engine.py', 'letter_ledger_live.py',
    'todo_promotion.py', 'todo_hygiene.py',
    'date_sanity.py', 'date_provenance.py', 'date_span_admission.py',
    'event_consolidation.py', 'description_hygiene.py',
    'conflict_heads_up.py', 'school_calendar.py', 'digest_recovery.py',
    'oneshot_qa.py', 'oneshot_xai_compare.py', 'llm_client.py',
}
_CRM = {
    'drip_emails.py', 'drip_scheduler.py', 'lifecycle.py', 'billing.py',
    'founder_checkin.py', 'email_service.py', 'notifications.py',
    'referral_codes.py', 'partner_deals.py', 'calendar_connect.py',
    'inapp_browser.py',
}

ENTRY_RE = re.compile(
    r"\(\s*'(?P<name>[A-Z][A-Z0-9_]{3,})'\s*,\s*"
    r"'(?P<kind>bool|killsw|int|enum)'\s*,\s*"
    r"(?P<chain>None|'[A-Z][A-Z0-9_]+')\s*\)",
)

SUNSET_RE = re.compile(r'SUNSET:\s*(.+?)(?:\n\s*\n|\Z)', re.S | re.I)


def registry_block(src=None):
    if src is None:
        src = open(os.path.join(_ROOT, 'web_server.py'), errors='ignore').read()
    m = re.search(r'_KNOWN_FLAGS = \((.*?)\n\)\n', src, re.S)
    if not m:
        raise SystemExit('_KNOWN_FLAGS not found in web_server.py')
    return src, m.group(1)


def parse_registry(src=None):
    """Each registered switch plus the comment sitting above it."""
    _src, block = registry_block(src)
    flags = []
    last = 0
    for m in ENTRY_RE.finditer(block):
        preamble = block[last:m.start()]
        comment = _comment_text(preamble)
        chain_raw = m.group('chain')
        chain = None if chain_raw == 'None' else chain_raw.strip("'")
        sunset = _first_sunset(comment)
        flags.append({
            'name': m.group('name'),
            'kind': m.group('kind'),
            'chain': chain,
            'comment': comment,
            'sunset_in_registry': sunset,
        })
        last = m.end()
    return flags


def _comment_text(preamble):
    lines = []
    for raw in preamble.splitlines():
        s = raw.strip()
        if s.startswith('#'):
            lines.append(s.lstrip('#').strip())
    return ' '.join(lines).strip()


def _first_sunset(text):
    if not text:
        return ''
    m = SUNSET_RE.search(text)
    if not m:
        return ''
    return re.sub(r'\s+', ' ', m.group(1)).strip()


def python_sources(root=None, registry_src=None):
    """Every .py, with the registry block itself removed from web_server.py.

    Scripts and tests count as reads — three BACKFILL_* flags are wired only
    from scripts/. The registry block is stripped so a name is not 'read'
    just because it is registered.
    """
    root = root or _ROOT
    _src, block = registry_block(registry_src)
    out = {}
    for path in glob.glob(os.path.join(root, '**', '*.py'), recursive=True):
        rel = os.path.relpath(path, root)
        if rel.startswith(('.git', 'node_modules', '.venv', 'venv',
                           '__pycache__')):
            continue
        try:
            text = open(path, errors='ignore').read()
        except OSError:
            continue
        if os.path.basename(rel) == 'web_server.py' or rel == 'web_server.py':
            text = text.replace(block, '', 1)
        out[rel] = text
    return out


def _quoted_in(name, text):
    return ("'%s'" % name) in text or ('"%s"' % name) in text


def classify_path(rel):
    base = os.path.basename(rel)
    parts = rel.replace('\\', '/').split('/')
    if parts[0] == 'tests' or base.startswith('test_'):
        return 'test'
    if parts[0] == 'scripts':
        return 'script'
    if base in _LETTER:
        return 'letter'
    if base in _CRM:
        return 'crm'
    return 'other'


def attach_reads(flags, sources):
    for f in flags:
        hits = {'letter': [], 'crm': [], 'other': [], 'test': [], 'script': []}
        for rel, text in sources.items():
            if not _quoted_in(f['name'], text):
                continue
            hits[classify_path(rel)].append(rel)
        f['reads'] = {k: sorted(v) for k, v in hits.items()}
        f['product_reads'] = (
            hits['letter'] + hits['crm'] + hits['other']
        )
        f['any_read'] = bool(
            f['product_reads'] or hits['test'] or hits['script']
        )
        f['parent_could_notice'] = bool(hits['letter'] or hits['crm'])


def attach_docs(flags, root=None):
    root = root or _ROOT
    claude = ''
    claude_path = os.path.join(root, 'CLAUDE.md')
    if os.path.isfile(claude_path):
        claude = open(claude_path, errors='ignore').read()
    # The per-flag ledger moved out of CLAUDE.md into docs/FLAGS.md 2026-09-07
    # (codebase cleanup item 1.6) -- CLAUDE.md had grown to 24,600 words of
    # this prose alone. Scan both: a flag's SUNSET: note can live in either
    # file depending on when it was written.
    flags_md_path = os.path.join(root, 'docs', 'FLAGS.md')
    if os.path.isfile(flags_md_path):
        claude += '\n' + open(flags_md_path, errors='ignore').read()
    rollout = set()
    rollout_path = os.path.join(root, 'flag_rollout.py')
    if os.path.isfile(rollout_path):
        txt = open(rollout_path, errors='ignore').read()
        rollout = set(re.findall(r"'([A-Z][A-Z0-9_]{3,})'", txt))
        # flag_rollout mentions flag names in prose; keep only those that
        # are actually registered, attached below.
    for f in flags:
        name = f['name']
        f['in_flip_plan'] = name in rollout
        f['sunset_in_claude'] = ''
        if name in claude:
            idx = claude.find(name)
            window = claude[max(0, idx - 200):idx + 1800]
            f['sunset_in_claude'] = _first_sunset(window)
        f['has_sunset'] = bool(
            f.get('sunset_in_registry') or f.get('sunset_in_claude')
        )


def overlay_prod(flags, prod):
    """prod is the JSON object from GET /admin/flags (the `flags` map)."""
    blob = prod.get('flags', prod) if isinstance(prod, dict) else {}
    for f in flags:
        st = blob.get(f['name'])
        f['prod'] = st
        f['prod_bucket'] = _prod_bucket(f, st)


def _prod_bucket(f, st):
    if not st:
        return 'missing_from_dump'
    kind = f['kind']
    if kind == 'int':
        return 'int'
    if kind == 'enum' or 'effective_value' in st:
        return 'enum'
    on = bool(st.get('on'))
    effective = bool(st.get('effective'))
    isset = bool(st.get('set'))
    if on and not effective:
        return 'chained_ineffective'
    if kind == 'killsw':
        if isset and not on:
            return 'killsw_turned_off'
        if not isset and on:
            return 'killsw_default_on'
        if isset and on:
            return 'killsw_forced_on'
        return 'killsw_other'
    # bool
    if not isset and not on:
        return 'bool_dark'
    if isset and on and effective:
        return 'bool_flipped_on'
    if isset and not on:
        return 'bool_set_off'
    return 'bool_other'


def wave_for(f):
    """Cheapest and safest first. None of these is a delete order without
    Alix — they are a proposed *talk* order."""
    if f['name'] in KNOWN_INERT:
        return 9, 'inert_on_purpose'
    if not f['any_read']:
        return 0, 'dead_row'
    reads = f.get('reads') or {}
    if not f['product_reads'] and reads.get('script'):
        # One-shot backfills. Not dead — they are how those jobs run.
        return 6, 'ops_script_only'
    if not f['product_reads'] and f['any_read']:
        return 0, 'tests_only'
    bucket = f.get('prod_bucket') or 'unmeasured'
    if f.get('in_flip_plan') and bucket in (
            'bool_dark', 'missing_from_dump', 'unmeasured'):
        return 8, 'waiting_in_flip_plan'
    if bucket == 'bool_dark':
        return 1, 'dark_never_on'
    if bucket == 'bool_set_off':
        return 1, 'explicitly_off'
    if bucket == 'chained_ineffective':
        return 2, 'on_but_parent_off'
    if bucket == 'killsw_turned_off':
        return 2, 'killswitch_parked_off'
    if bucket in ('killsw_default_on', 'killsw_forced_on'):
        return 3, 'killswitch_already_the_default'
    if bucket == 'bool_flipped_on':
        if f.get('has_sunset'):
            return 4, 'on_in_prod_has_sunset'
        return 5, 'on_in_prod_no_sunset'
    if bucket in ('enum', 'int'):
        return 6, 'not_an_on_off'
    if bucket in ('unmeasured', 'missing_from_dump'):
        return 7, 'prod_unmeasured'
    return 7, bucket


def attach_waves(flags):
    for f in flags:
        n, label = wave_for(f)
        f['wave'] = n
        f['wave_label'] = label


def summarize(flags):
    c = Counter(f['wave_label'] for f in flags)
    kinds = Counter(f['kind'] for f in flags)
    sunset = Counter(bool(f['has_sunset']) for f in flags)
    notice = Counter(bool(f['parent_could_notice']) for f in flags)
    return {
        'n': len(flags),
        'by_wave': dict(c),
        'by_kind': dict(kinds),
        'has_sunset': int(sunset[True]),
        'no_sunset': int(sunset[False]),
        'parent_could_notice': int(notice[True]),
        'ops_only': int(notice[False]),
        'dead': [f['name'] for f in flags if f['wave_label'] == 'dead_row'],
        'tests_only': [
            f['name'] for f in flags if f['wave_label'] == 'tests_only'
        ],
        'ops_script_only': [
            f['name'] for f in flags if f['wave_label'] == 'ops_script_only'
        ],
    }


def render_markdown(flags, extra_note=''):
    s = summarize(flags)
    lines = []
    a = lines.append
    a('# Switch inventory — 28 Aug 2026')
    a('')
    a('Measured first. Nothing in this file is a delete.')
    a('')
    a('## The number')
    a('')
    a(f"**{s['n']}** switches are on the admin page.")
    a('')
    a(f"- **{s['parent_could_notice']}** can change a letter or a parent email.")
    a(f"- **{s['ops_only']}** are admin / ops / measurement.")
    a(f"- **{s['has_sunset']}** have a written retirement condition. "
      f"**{s['no_sunset']}** do not.")
    a(f"- Kind split: {s['by_kind']}")
    a('')
    if extra_note:
        a(extra_note)
        a('')
    dark_n = s['by_wave'].get('dark_never_on', 0)
    dark_notice = sum(1 for f in flags
                      if f['wave_label'] == 'dark_never_on'
                      and f['parent_could_notice'])
    dark_ops = dark_n - dark_notice
    on_sun = s['by_wave'].get('on_in_prod_has_sunset', 0)
    on_no = s['by_wave'].get('on_in_prod_no_sunset', 0)
    a('## What to do next')
    a('')
    a('1. Merge PR 214 (the dead promotions switch + the honesty test).')
    a(f'2. Look at the {dark_n} never-on switches. The {dark_ops} that cannot '
      f'change a letter are the cheapest to take out. The {dark_notice} that '
      'could change a letter still need a yes, even though they have never been on.')
    a(f'3. Do not mass-delete the {on_sun + on_no} that are already on '
      f'({on_sun} with a retirement note, {on_no} without). Making those '
      'permanent is a real change.')
    a(f'4. Write retirement notes for the {on_no} that are on with none, '
      'before anyone proposes deleting them.')
    a('')
    a('## What the first scan got wrong')
    a('')
    a('A scan that looked only for `os.environ.get` claimed 71 dead switches. '
      'Almost all were false. The code reads them several ways. This inventory '
      'counts a switch as read when its **name appears as a quoted string** '
      'anywhere outside the admin-page list itself — the same floor as the '
      'new honesty test (PR 214).')
    a('')
    a('## Proposed order (cheapest and safest first)')
    a('')
    a('Ask Alix before removing anything a parent could notice. A switch that '
      'is already ON cannot just be deleted — making it permanent is a real '
      'change and needs its own test.')
    a('')
    a('The "parent could notice" column is a file-based guess (letter and '
      'email modules vs the rest). Double-check the actual switch before '
      'taking one out — a few admin-looking names still change a letter.')
    a('')
    a('| Wave | What | Count | Parent could notice? |')
    a('|---|---|---|---|')
    labels = [
        (0, 'dead_row',
         'On the admin page, nothing in the code reads it. Flipping it in Render does nothing.'),
        (0, 'tests_only',
         'Only a test mentions it. No live product path.'),
        (1, 'dark_never_on',
         'Default off, and production has never turned it on. Deleting removes a path that has never run.'),
        (1, 'explicitly_off',
         'Someone set it off on purpose. Do not make the on-path permanent.'),
        (2, 'on_but_parent_off',
         'Marked on, but a parent switch is off, so it currently does nothing.'),
        (2, 'killswitch_parked_off',
         'A default-on switch that was turned off. Leave it — that off is a decision.'),
        (3, 'killswitch_already_the_default',
         'Already the normal behavior (default on). Making it permanent only removes the emergency off.'),
        (4, 'on_in_prod_has_sunset',
         'On in production, and someone wrote when it may be retired. Still a real change to make permanent.'),
        (5, 'on_in_prod_no_sunset',
         'On in production, no written retirement. Leave until we write one.'),
        (6, 'not_an_on_off',
         'A number or a three-way choice, not a simple on/off.'),
        (6, 'ops_script_only',
         'Only a one-shot script reads it (backfills). Keep — that is the job switch.'),
        (7, 'prod_unmeasured',
         'Could not see production. Do not guess.'),
        (8, 'waiting_in_flip_plan',
         'Dark, but it is on the ordered flip list. Do not delete — it is next to turn on.'),
        (9, 'inert_on_purpose',
         'Registered so the admin page shows the intent; the code itself says it is not wired.'),
    ]
    by = {f['wave_label']: [] for f in flags}
    for f in flags:
        by.setdefault(f['wave_label'], []).append(f)
    for _n, label, expl in labels:
        rows = by.get(label) or []
        if not rows and label not in s['by_wave']:
            continue
        notice = sum(1 for f in rows if f['parent_could_notice'])
        a(f"| {_n} | {expl} **({label})** | {len(rows)} | "
          f"{notice} of {len(rows)} |")
    a('')
    a('## Wave 0 — do these first (a parent cannot notice)')
    a('')
    dead = [f for f in flags if f['wave_label'] in (
        'dead_row', 'tests_only')]
    if not dead:
        a('None on this measurement, other than any already in flight in PR 214.')
        a('')
    else:
        a('PR 214 already removes the promotions switch that had been doing '
          'nothing for weeks, and adds a test so the class cannot come back '
          'quietly. Anything else in this list is the same class.')
        a('')
        for f in dead:
            a(f"- `{f['name']}` ({f['kind']}, {f['wave_label']})"
              + ('; inert: ' + KNOWN_INERT[f['name']]
                 if f['name'] in KNOWN_INERT else ''))
        a('')
    a('## Wave 1 — dark in production (never turned on)')
    a('')
    a('Default off, and production has not turned it on. Deleting the switch '
      'means deleting the on-path that has never run. A parent would not '
      'notice *today*. We still check before removing one that is waiting '
      'to be turned on.')
    a('')
    dark = [f for f in flags if f['wave_label'] == 'dark_never_on']
    dark.sort(key=lambda f: (not f['parent_could_notice'], f['name']))
    _table(a, dark)
    a('')
    a('## Also wave 1 — set off on purpose. Do not delete.')
    a('')
    a('Someone turned these off in production. That is a decision. '
      '`DIGESTS_PAUSED` is the "stop every letter" switch; it belongs here.')
    a('')
    off = [f for f in flags if f['wave_label'] == 'explicitly_off']
    off.sort(key=lambda f: f['name'])
    _table(a, off)
    a('')
    a('## Wave 3 — already the normal behavior (default-on kill switches)')
    a('')
    a('These are on because that is the default, or because they were forced '
      'on. Making them permanent does not change what a parent sees *if* we '
      'keep the on-path. It only removes the ability to turn them off without '
      'a deploy. Ask before that. Ones a parent could notice are listed first.')
    a('')
    ks = [f for f in flags
          if f['wave_label'] == 'killswitch_already_the_default']
    ks.sort(key=lambda f: (not f['parent_could_notice'], f['name']))
    _table(a, ks)
    a('')
    a('## Wave 4 — on in production, retirement written')
    a('')
    a('Making any of these permanent is a real product change: we lose the '
      'off switch. Each one needs its own test that the on-path is the only '
      'path, and a yes from Alix. Do not mass-delete.')
    a('')
    on_sun = [f for f in flags if f['wave_label'] == 'on_in_prod_has_sunset']
    on_sun.sort(key=lambda f: (not f['parent_could_notice'], f['name']))
    _table(a, on_sun)
    a('')
    a('## Wave 5 — on in production, no retirement written')
    a('')
    a('Write the retirement condition before anyone proposes deleting these.')
    a('')
    on_no = [f for f in flags if f['wave_label'] == 'on_in_prod_no_sunset']
    on_no.sort(key=lambda f: (not f['parent_could_notice'], f['name']))
    _table(a, on_no)
    a('')
    a('## The rest')
    a('')
    rest = [f for f in flags if f['wave'] >= 2 and f['wave_label'] not in (
        'killswitch_already_the_default',
        'on_in_prod_has_sunset',
        'on_in_prod_no_sunset',
        'dark_never_on',
        'explicitly_off',
        'dead_row',
        'tests_only',
        'ops_script_only',
    )]
    _table(a, rest)
    a('')
    a('## How to re-run')
    a('')
    a('```')
    a('python3 scripts/flag_inventory.py \\')
    a('  --prod /path/to/admin_flags.json \\')
    a('  --out docs/FLAG_INVENTORY_2026-08-28.md')
    a('```')
    a('')
    a('`--prod` is the JSON from `GET /admin/flags`. Without it, production '
      'on/off is marked unmeasured and we do not guess.')
    a('')
    return '\n'.join(lines) + '\n'


def _table(a, rows):
    if not rows:
        a('_None in this measurement._')
        return
    a('| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |')
    a('|---|---|---|---|---|---|')
    for f in rows:
        sunset = 'yes' if f.get('has_sunset') else 'no'
        notice = 'yes' if f.get('parent_could_notice') else 'no'
        plan = 'yes' if f.get('in_flip_plan') else ''
        prod = f.get('prod_bucket') or 'unmeasured'
        a(f"| `{f['name']}` | {f['kind']} | {prod} | {sunset} | {notice} | {plan} |")


def build(root=None, prod=None):
    root = root or _ROOT
    src_path = os.path.join(root, 'web_server.py')
    src = open(src_path, errors='ignore').read()
    flags = parse_registry(src)
    sources = python_sources(root, src)
    attach_reads(flags, sources)
    attach_docs(flags, root)
    if prod is not None:
        overlay_prod(flags, prod)
    else:
        for f in flags:
            f['prod'] = None
            f['prod_bucket'] = 'unmeasured'
    attach_waves(flags)
    return flags


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--prod', help='JSON from GET /admin/flags')
    p.add_argument('--out', help='Write markdown here')
    p.add_argument('--json', dest='json_out', help='Write machine JSON here')
    args = p.parse_args(argv)
    prod = None
    extra = ''
    if args.prod:
        prod = json.load(open(args.prod))
        extra = ('Production on/off is from a live `/admin/flags` read on '
                 '28 Aug 2026, after health matched `5e4d1f46` (the then-live '
                 'commit).')
    else:
        extra = ('Production on/off was **not** handed to this run. '
                 'Do not guess which switches are on.')
    flags = build(prod=prod)
    md = render_markdown(flags, extra_note=extra)
    summary = summarize(flags)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or '.',
                    exist_ok=True)
        open(args.out, 'w').write(md)
    if args.json_out:
        slim = []
        for f in flags:
            slim.append({
                'name': f['name'],
                'kind': f['kind'],
                'chain': f['chain'],
                'wave': f['wave'],
                'wave_label': f['wave_label'],
                'prod_bucket': f.get('prod_bucket'),
                'has_sunset': f['has_sunset'],
                'parent_could_notice': f['parent_could_notice'],
                'in_flip_plan': f['in_flip_plan'],
                'any_read': f['any_read'],
                'product_reads': f['product_reads'],
                'sunset_in_registry': f.get('sunset_in_registry') or '',
                'sunset_in_claude': f.get('sunset_in_claude') or '',
            })
        open(args.json_out, 'w').write(json.dumps(
            {'summary': summary, 'flags': slim}, indent=2) + '\n')
    print('n', summary['n'])
    print('by_wave', json.dumps(summary['by_wave'], sort_keys=True))
    print('dead', summary['dead'])
    print('tests_only', summary['tests_only'])
    print('ops_script_only', summary['ops_script_only'])
    print('has_sunset', summary['has_sunset'], 'no_sunset', summary['no_sunset'])
    print('parent_could_notice', summary['parent_could_notice'])
    if args.out:
        print('wrote', args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
