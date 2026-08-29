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
- which are actually read (the name as a quoted string, every helper, with
  the reading module's own reachability from an entry point checked — a
  read inside a module nothing imports is as dead as no read at all)
- which have a stated retirement condition
- when a live ``/admin/flags`` dump is handed in, which are on in production
- the REVERSE direction: names read via the flag idioms that are NOT on
  the admin page at all (``unregistered_env_reads`` / ``--report``) — a
  gap named in the 2026-08-28 review: this file used to check only
  "is a registered name read", never "is a read name registered".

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

# Deliberately inert, and the CODE says so. A name may only sit here when
# the owning module explains why it is not wired — never to silence a
# switch someone forgot to wire. Each record needs an owner, a reason, a
# removal condition, an expiry, and (once one exists) an issue/PR link —
# a bare reason string with no expiry is how an exemption outlives the
# thing it was written for (2026-08-28 review).
KNOWN_INERT = {
    'WEEKLY_NUMBER_RUNS': {
        'reason': (
            'weekly_number.configured_runs() returns 1 unconditionally; '
            'the median-of-N path is not wired.'
        ),
        'owner': 'hub',
        'removal_condition': (
            'the median-of-N path is wired, or the flag is deleted with '
            'the always-1 branch'
        ),
        'expiry': '2026-10-15',
        'issue': None,
    },
    'WRONG_HIDE_AUDIT_ENABLED': {
        'reason': (
            'wrong_hide_audit.py has sampling/prompt/parse/summary '
            'helpers, all tested, but no admin route or cron runs them '
            'end to end (2026-08-28 review). See the module docstring.'
        ),
        'owner': 'hub',
        'removal_condition': (
            'an admin route (read-only, per the module\'s NEVER ACTS '
            'guarantee) is wired and calls the full audit, or the flag '
            'and module are deleted if the P0 is dropped'
        ),
        'expiry': '2026-09-15',
        'issue': None,
    },
    'DUAL_WRITE_ENABLED': {
        'reason': (
            'dual_write.DualWriteDatabase is built and tested but nothing '
            'outside tests/ instantiates it yet (2026-08-28 review). Its '
            'own charter gates wiring on Checkpoint 3, not this pass.'
        ),
        'owner': 'hub',
        'removal_condition': (
            'Checkpoint 3 (per docs/postgres/CHARTER.md) wires a real '
            'Database call site through DualWriteDatabase'
        ),
        'expiry': '2026-11-01',
        'issue': None,
    },
}


def _validate_known_inert():
    """A record with no expiry, or an expiry that has already passed
    silently, is exactly how this list rots. Fail loud, not quiet."""
    import datetime
    today = datetime.date.today()
    problems = []
    for name, rec in KNOWN_INERT.items():
        if not isinstance(rec, dict):
            problems.append(f'{name}: not a record (owner/reason/expiry)')
            continue
        for field in ('reason', 'owner', 'removal_condition', 'expiry'):
            if not rec.get(field):
                problems.append(f'{name}: missing {field!r}')
        expiry = rec.get('expiry')
        if expiry:
            try:
                exp_date = datetime.date.fromisoformat(expiry)
            except ValueError:
                problems.append(f'{name}: expiry {expiry!r} is not YYYY-MM-DD')
            else:
                if exp_date < today:
                    problems.append(
                        f'{name}: expired {expiry} — re-justify with a new '
                        'expiry or wire/delete the flag')
    return problems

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
    'letter_ledger_engine.py', 'todo_promotion.py', 'todo_hygiene.py',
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


def _strip_comments(text):
    """Drop full-line `#` comments before searching for a quoted name.

    Keeps trailing/inline comments (`x = 1  # NAME mentioned here`) as a
    deliberate looseness — an inline comment beside real code is rarely
    the ONLY mention, and stripping mid-line risks eating real strings on
    a line with a `#` inside a string literal. What this closes is the
    common case: a flag whose last read was deleted but survives in a
    standalone comment or docstring paragraph above the code that used to
    read it (2026-08-28 review: 'comments count as reads' was a real gap).
    """
    return '\n'.join(
        line for line in text.splitlines()
        if not line.lstrip().startswith('#')
    )


def _quoted_in(name, text):
    return ("'%s'" % name) in text or ('"%s"' % name) in text


# Entry points the app actually runs from. A module not reachable from one
# of these (by static import, directly or transitively) never executes in
# the running product or a cron job — a flag read only inside such a module
# is dead in exactly the way PROMOTIONS_HARD_SUPPRESS_ENABLED was, even
# though the NAME appears in a real .py file (2026-08-28 review: the
# concrete miss was WRONG_HIDE_AUDIT_ENABLED, read only inside
# wrong_hide_audit.py, which nothing imports).
_ENTRY_MODULES = {'web_server', 'main'}

_IMPORT_RE = re.compile(
    r'^\s*(?:from\s+([A-Za-z_][\w]*)\s+import\b'
    r'|import\s+([A-Za-z_][\w]*)\b)', re.M)


def _module_name(rel):
    """repo-relative path -> the module name it would be imported as, or
    None for paths that are never imported by name (tests, scripts,
    migrations, non-.py)."""
    rel = rel.replace('\\', '/')
    if not rel.endswith('.py'):
        return None
    parts = rel.split('/')
    if parts[0] in ('tests', 'scripts', 'migrations'):
        return None
    if len(parts) == 1:
        return parts[0][:-3]
    return None  # nested packages aren't used top-level in this repo


def _entry_points(root=None):
    root = root or _ROOT
    names = set(_ENTRY_MODULES)
    for path in glob.glob(os.path.join(root, 'cron_*.py')):
        names.add(os.path.splitext(os.path.basename(path))[0])
    return names


def reachable_modules(sources, root=None):
    """BFS over static imports from the entry points. Static only — an
    importlib.import_module(dynamic_name) call is invisible to this, which
    is why it is a floor (a module CAN be more reachable than this says)
    and not a ceiling, same posture as the quoted-string read check."""
    mod_text = {}
    for rel, text in sources.items():
        m = _module_name(rel)
        if m:
            mod_text[m] = text
    seen = set()
    frontier = list(_entry_points(root))
    while frontier:
        name = frontier.pop()
        if name in seen:
            continue
        seen.add(name)
        text = mod_text.get(name)
        if text is None:
            continue
        for m in _IMPORT_RE.finditer(text):
            imported = m.group(1) or m.group(2)
            if imported in mod_text and imported not in seen:
                frontier.append(imported)
    return seen


def classify_path(rel, reachable=None):
    base = os.path.basename(rel)
    parts = rel.replace('\\', '/').split('/')
    if parts[0] == 'tests' or base.startswith('test_'):
        return 'test'
    if parts[0] == 'scripts':
        return 'script'
    if parts[0] == 'migrations':
        return 'migration'
    if base in _LETTER:
        return 'letter'
    if base in _CRM:
        return 'crm'
    if reachable is not None:
        mod = _module_name(rel)
        if mod is not None and mod not in reachable:
            return 'orphan_module'
    return 'other'


def attach_reads(flags, sources, reachable=None):
    for f in flags:
        hits = {'letter': [], 'crm': [], 'other': [], 'test': [],
                'script': [], 'migration': [], 'orphan_module': []}
        for rel, text in sources.items():
            if not _quoted_in(f['name'], _strip_comments(text)):
                continue
            hits[classify_path(rel, reachable)].append(rel)
        f['reads'] = {k: sorted(v) for k, v in hits.items()}
        f['product_reads'] = (
            hits['letter'] + hits['crm'] + hits['other']
        )
        f['any_read'] = bool(
            f['product_reads'] or hits['test'] or hits['script']
            or hits['migration'] or hits['orphan_module']
        )
        f['parent_could_notice'] = bool(hits['letter'] or hits['crm'])


# Config keys read from the environment that are NOT feature flags — API
# credentials, connection strings, per-service IDs, the deploy pointer.
# The reverse scan below finds every ALL_CAPS name passed to the flag-read
# idioms; this is the exception list so a secret or an ordinary setting is
# not reported as an "unregistered flag" (2026-08-28 review point: the
# audit checked registered names for a reader, never checked code for an
# unregistered switch). Extend this list by hand when the scan finds a
# real false positive — never to silence a genuine unregistered flag.
NON_FLAG_CONFIG_KEYS = {
    'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'XAI_API_KEY',
    'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'OAUTH_REDIRECT_URI',
    'SECRET_KEY', 'ADMIN_KEY', 'ENCRYPTION_KEY',
    'STRIPE_SECRET_KEY', 'STRIPE_PRICE_ID', 'STRIPE_WEBHOOK_SECRET',
    'STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID', 'STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID',
    'STRIPE_REFERRAL_COUPON_ID',
    'RESEND_API_KEY', 'DATABASE_PATH', 'NOTION_API_KEY', 'NOTIFY_EMAIL',
    'DATABASE_URL', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY',
    'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY', 'R2_BUCKET', 'R2_ENDPOINT',
    'TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_FROM_NUMBER',
    'BRIEFING_TRIGGER_URL', 'BLOG_DRAFTER_TRIGGER_URL',
    'PUBLISH_REMINDER_TRIGGER_URL', 'LUP_AGGREGATOR_TRIGGER_URL',
    'REGRESSION_CHECKS_TRIGGER_URL', 'SENDER_BINDINGS_TRIGGER_URL',
    'WEEKLY_NUMBER_TRIGGER_URL', 'PYTHON_VERSION', 'PORT',
    'PRESEND_REVIEW_MODEL', 'CHECK_OPENAI_MODEL',
    'FIRST_LETTERS_DEEP_MODEL', 'JUDGE_SHADOW_MODEL',
}

_ENV_READ_RE = re.compile(
    r"(?:os\.environ\.get|env_flag|_env_int|_lk_on)\(\s*"
    r"['\"]([A-Z][A-Z0-9_]{3,})['\"]")


def unregistered_env_reads(sources, registered_names):
    """ALL_CAPS names passed to the common env-read idioms that are
    neither registered in _KNOWN_FLAGS nor in NON_FLAG_CONFIG_KEYS.

    Floor, not ceiling: only catches these four call shapes, keyed on
    literal string arguments (a name built from a variable is invisible,
    same limitation as the forward scan has on dynamic reads)."""
    found = {}
    for rel, text in sources.items():
        if rel.startswith(('tests/', 'scripts/')) or rel.split('/')[0] in (
                'tests', 'scripts'):
            continue
        for m in _ENV_READ_RE.finditer(_strip_comments(text)):
            name = m.group(1)
            if name in registered_names or name in NON_FLAG_CONFIG_KEYS:
                continue
            found.setdefault(name, set()).add(rel)
    return {name: sorted(rels) for name, rels in found.items()}


def attach_docs(flags, root=None):
    root = root or _ROOT
    claude = ''
    claude_path = os.path.join(root, 'CLAUDE.md')
    if os.path.isfile(claude_path):
        claude = open(claude_path, errors='ignore').read()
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
    if not f['product_reads']:
        if reads.get('script'):
            # One-shot backfills. Not dead — they are how those jobs run.
            return 6, 'ops_script_only'
        if reads.get('migration'):
            # Named inside a migrations/*.py file. Often just a docstring
            # note about the flag a related script reads (verify by hand —
            # this bucket does not distinguish real code from prose).
            return 6, 'migration_only'
        if reads.get('orphan_module'):
            # Real code, in a real module, that nothing imports from an
            # entry point. Setting this in Render runs nothing — same
            # class as PROMOTIONS_HARD_SUPPRESS_ENABLED, just one hop
            # further away (2026-08-28: WRONG_HIDE_AUDIT_ENABLED).
            return 0, 'orphan_module_only'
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
        'migration_only': [
            f['name'] for f in flags if f['wave_label'] == 'migration_only'
        ],
        'orphan_module_only': [
            f['name'] for f in flags
            if f['wave_label'] == 'orphan_module_only'
        ],
    }


def render_markdown(flags, extra_note='', reverse=None):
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
        (0, 'orphan_module_only',
         'Read by real code, but nothing imports that module from an '
         'entry point (web_server.py, main.py, a cron_*.py). Setting it '
         'in Render runs nothing, same as a fully dead row — the code '
         'just has one more hop of distance.'),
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
        (6, 'migration_only',
         'Only mentioned inside migrations/*.py. Often just a docstring '
         'note about a flag a real script reads elsewhere — check by '
         'hand before assuming it is wired.'),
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
        'dead_row', 'tests_only', 'orphan_module_only')]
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
        'migration_only',
        'orphan_module_only',
    )]
    _table(a, rest)
    a('')
    a('## Read in code, but not on the admin page')
    a('')
    a('The other direction: names passed to `os.environ.get(...)`, '
      '`env_flag(...)`, `_env_int(...)` or `_lk_on(...)` that are NOT in '
      '`_KNOWN_FLAGS` and not in this file\'s `NON_FLAG_CONFIG_KEYS` '
      'exception list. **Not individually verified** — this is a raw '
      'scan, the same floor-not-ceiling caveat as everything else here. '
      'Some of these are real unregistered flags (Render can set them and '
      'the fleet changes, with `/admin/flags` unable to say so); some are '
      'ordinary settings this file\'s exception list has not learned yet. '
      'Check each by hand before registering or excepting it.')
    a('')
    if reverse:
        a(f'**{len(reverse)}** names found.')
        a('')
        a('| Name | Seen in |')
        a('|---|---|')
        for name in sorted(reverse):
            rels = reverse[name]
            shown = ', '.join(f'`{r}`' for r in rels[:3])
            if len(rels) > 3:
                shown += f', +{len(rels) - 3} more'
            a(f'| `{name}` | {shown} |')
    else:
        a('_Not run this pass — pass `--report` on the CLI, or call '
          '`unregistered_env_reads` directly._')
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
    reachable = reachable_modules(sources, root)
    attach_reads(flags, sources, reachable)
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
    p.add_argument('--prod-note', help=(
        'What to say about the --prod dump\'s provenance (when it was '
        'read, what commit was live). REQUIRED with --prod — there is no '
        'default, because a hardcoded default here is exactly how the '
        '2026-08-28 doc ended up claiming a specific date and commit SHA '
        'for a LATER live read that was neither: the note must describe '
        'THIS run\'s dump, never be copied from a previous one.'))
    p.add_argument('--out', help='Write markdown here')
    p.add_argument('--json', dest='json_out', help='Write machine JSON here')
    p.add_argument('--report', action='store_true',
                    help='also run the reverse scan (env reads not on the '
                         'admin page) and include it in --out / print it')
    args = p.parse_args(argv)
    prod = None
    extra = ''
    if args.prod:
        if not args.prod_note:
            raise SystemExit(
                '--prod requires --prod-note describing when this dump '
                'was taken and, if known, what commit was live. Do not '
                'reuse a note written for a different run.')
        prod = json.load(open(args.prod))
        extra = 'Production on/off: ' + args.prod_note
    else:
        extra = ('Production on/off was **not** handed to this run. '
                 'Do not guess which switches are on.')
    known_inert_problems = _validate_known_inert()
    if known_inert_problems:
        print('KNOWN_INERT problems:', file=sys.stderr)
        for p_ in known_inert_problems:
            print(' ', p_, file=sys.stderr)
    flags = build(prod=prod)
    reverse = None
    if args.report:
        src = open(os.path.join(_ROOT, 'web_server.py'), errors='ignore').read()
        sources = python_sources(_ROOT, src)
        registered = {f['name'] for f in flags}
        reverse = unregistered_env_reads(sources, registered)
    md = render_markdown(flags, extra_note=extra, reverse=reverse)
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
    print('migration_only', summary['migration_only'])
    print('orphan_module_only', summary['orphan_module_only'])
    if reverse is not None:
        print('unregistered_env_reads', len(reverse), sorted(reverse)[:20])
    if args.out:
        print('wrote', args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
