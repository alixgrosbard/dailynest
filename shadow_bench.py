"""THE OVERNIGHT VARIANT LAB (2026-08-29).

The founder's question, in her words: "we can't test on paying customers.
Can you figure out a way to try various things, run shadow tests overnight
and wake up with a recommendation?"

WHAT THIS IS. Once a night, inside the quiet window, for a small set of
CONSENTING accounts, this writes one letter and then renders it several
different ways -- with the pre-send checker on, off, and two middle
policies -- and reports what each policy costs and buys. It emails one
plain-English recommendation and nothing else.

WHY IT EXISTS. On 2026-08-28 a five-family shadow test found two real
school days ("First Day at Sacred Heart", "first day of school (PS 198)")
present in Thursday's delivered letter and absent from Friday's, with 59
acting check findings on that family and no way to say which one did it.
Five stages all get a vote on removing a row and no single surface says
what each one costs. This is that surface.

WHAT IT IS NOT. It is not a filter, a rule, or a stage. Nothing here runs
in a send path, nothing writes a customer table, nothing is emailed to a
customer. It reads mail and writes files.

THE MEASUREMENT IS ISOLATED ON PURPOSE. One Gmail fetch and ONE writer call
per family; every variant is rendered from that SAME writer output. So a
difference between two variants is the checker policy and nothing else --
never the writer's own run-to-run wobble, which is what made "did today's
merges help?" unanswerable by hand.

COST. Two model calls per family per night (one writer, one checker),
whatever the variant count. Three families is ~6 calls a night.

THE ONE THING THAT MUST NOT BREAK: this must never be able to change what
a parent receives. It is import-isolated from every send path, pinned by a
test, and every entry point is gated on SHADOW_BENCH_ENABLED plus the
consent frozenset below.
"""

import copy
import json
import os
import re
import time
from datetime import datetime, timezone

# WHO THIS MAY READ. Founder directive 2026-08-29: *"dont just test on my
# account, you need to run shadow tests on others."* One family's inbox
# cannot answer a question about the fleet -- the 2026-08-28 five-family
# test found the school-day loss on FRANCES, not on the founder, and a
# founder-only lab would have reported a clean night.
#
# The scope is the families already on Digest 2.0 (oneshot_digest.LIVE_
# ALLOWLIST) -- the same nine whose letters this lab reasons about, and the
# same set Cursor rendered admin previews for on 2026-08-28. It is a NAMED
# list, never "every customer": the boundary is that somebody chose each
# address, not that a run happens to be read-only.
#
# What keeps this safe is not the size of the list, it is that a run cannot
# reach a parent: persist=False, no customer table written, one report email
# and it goes to the founder. Those are pinned by test, not by care.
#
# SHADOW_BENCH_ACCOUNTS may only NARROW this; an address outside it is
# refused and NAMED in the run, never silently admitted.
try:
    from oneshot_digest import LIVE_ALLOWLIST as BENCH_ALLOWLIST
except Exception:      # pragma: no cover - import-time safety only
    BENCH_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

BENCH_DIR = os.environ.get(
    'SHADOW_BENCH_DIR',
    os.path.join(os.path.dirname(
        os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')),
        'shadow_bench'))

DEFAULT_DAYS = 2
# A night's run is capped so a bad window cannot turn into an unbounded
# model bill on the one gunicorn worker.
MAX_FAMILIES = 9


def bench_enabled():
    """Read at call time. Default OFF."""
    return (os.environ.get('SHADOW_BENCH_ENABLED', '') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def bench_scope():
    """The families tonight's run may touch. NARROW-ONLY."""
    raw = (os.environ.get('SHADOW_BENCH_ACCOUNTS', '') or '').strip()
    if not raw:
        return sorted(BENCH_ALLOWLIST), []
    asked = [a.strip().lower() for a in raw.split(',') if a.strip()]
    allowed = [a for a in asked if a in BENCH_ALLOWLIST]
    refused = [a for a in asked if a not in BENCH_ALLOWLIST]
    return sorted(set(allowed)), sorted(set(refused))


# ---------------------------------------------------------------------------
# The policies under test.
#
# Each is a rule for which of the checker's OWN findings get to act. The
# checker is run once and asked nothing different; only what we let it do
# changes. That keeps the comparison honest -- a variant can never "find"
# something another variant did not see.
# ---------------------------------------------------------------------------

# Classes a shape test can settle: this is bulk mail, or this is the same
# row twice. No judgment about whose child it is or whether it still matters.
JUNK_CLASSES = frozenset({'marketing', 'newsletter_prose', 'duplicate'})

VARIANTS = ('raw', 'shipped', 'junk_only', 'keep_school')

VARIANT_BLURB = {
    'raw': 'nobody re-reads the letter; every row the writer wrote ships',
    'shipped': 'the checker acting as it does today',
    'junk_only': 'the checker may only drop bulk mail and duplicate rows',
    'keep_school': 'as shipped, except it may never drop a school row',
}

# WHAT COUNTS AS A ROW A PARENT WOULD BE ANGRY TO LOSE.
#
# Rewritten 2026-08-29 after Cursor's adversarial review of PR #226, which
# probed the first version and found it wrong in BOTH directions at once:
#
#   too wide -- one generic admin word, with nothing school-shaped nearby,
#     counted as a lost school row: "Soccer conference championship",
#     "Camp orientation Saturday", "GYFL registration due", "Camp tuition
#     reminder", "Carpool for travel baseball". If `shipped` hides those
#     (and it should) `school_lost` ticks up and shipped looks worse than
#     it is -- the instrument lying in our favour, in the other direction.
#
#   too thin -- the rows the 2026-08-28 review actually cared about did not
#     match at all: delayed opening, snack duty, room parent signup, spirit
#     week / pajama day, PTO meeting, kindergarten picnic, after-school
#     pickup change, "Welcome picnic at PS 198" (a school by NAME, with the
#     word "school" nowhere in it).
#
# So: two tiers. A STRONG pattern is school-specific on its own. A GENERIC
# admin word (conference, orientation, registration, tuition, carpool, half
# day) only counts when something school-shaped sits next to it -- otherwise
# it is camp and travel-sports admin, which is a different question.
_SCHOOL_STRONG = (
    r'\bfirst day\b', r'\blast day\b',
    r'\bopen house\b', r'\bback[- ]to[- ]school night\b',
    r'\bcurriculum night\b', r'\bmeet the teacher\b',
    r'\bparent[- ]teacher\b',
    r'\bpermission slip\b', r'\bconsent form\b', r'\bhealth form\b',
    r'\bimmuni[sz]ation\b', r'\bphysical form\b', r'\bmedication form\b',
    r'\bsupply list\b', r'\bschool suppl',
    r'\bbus route\b', r'\bbus stop\b',
    r'\bdismissal\b', r'\bearly release\b', r'\bdelayed opening\b',
    r'\bdelayed start\b', r'\btwo[- ]hour delay\b',
    r'\bpicture day\b', r'\bphoto day\b', r'\bschool photo',
    r'\bpicture retake\b', r'\bretake day\b', r'\bphoto retake\b',
    r'\bfield trip\b', r'\bschool closed\b', r'\bno school\b',
    r'\bclass list\b', r'\bclassroom assignment\b',
    r'\bteacher assignment\b', r'\breport card\b',
    # The 8/28 misses. _KID_WEEK_KEEP_RE already knew most of these; the
    # first version reinvented a narrower school-only regex and lost them.
    r'\bpta\b', r'\bpto\b', r'\broom parent\b', r'\bsnack duty\b',
    r'\bspirit week\b', r'\bpajama day\b', r'\btheme day\b',
    r'\bafter[- ]school\b', r'\bafterschool\b',
    r'\bpre[- ]?k\b', r'\bkindergarten\b',
    r'\bhomeroom\b', r'\bschool nurse\b', r'\bschool picture',
)
_SCHOOL_STRONG_RE = re.compile('|'.join(_SCHOOL_STRONG), re.I)

# Words that are school admin ONLY when something school-shaped is nearby.
_SCHOOL_GENERIC_RE = re.compile(
    r'\bconference[s]?\b|\borientation\b|\bregistration\b|\benroll'
    r'|\btuition\b|\bcarpool\b|\bhalf day\b|\bpicnic\b|\bassembly\b'
    r'|\bvolunteer\b|\bsign[- ]?up\b|\bconcert\b|\bpicture[s]?\b', re.I)

# The anchor. "PS 198" and "P.S. 198" are schools by name with no school
# word in them -- the Frances case -- as are the common school suffixes.
_SCHOOL_ANCHOR_RE = re.compile(
    r'\bschool\b|\bgrade\b|\bteacher\b|\bclassroom\b'
    r'|\bpta\b|\bpto\b|\bkindergarten\b|\bpre[- ]?k\b'
    r'|\belementary\b|\bmiddle school\b|\bhigh school\b|\bacademy\b'
    r'|\bp\.?\s?s\.?\s?\d{1,3}\b', re.I)

# Bare `class` was an anchor in the first rewrite and had to go: "swim class
# registration" is not school (Cursor, PR #226). `classroom` stays, and a
# class LIST is a strong pattern in its own right.
#
# `academy` had the same problem for the same reason -- "soccer academy
# tuition" -- but it cannot simply be dropped, because plenty of real
# schools are named one. So instead of narrowing the anchor, the GENERIC
# tier now carries an activity veto: registration, tuition, sign-ups and
# picnics belonging to a sport, a studio or a camp are that thing's admin,
# not school. The veto never touches the STRONG tier, so a school's own
# picture day or early dismissal is safe however much soccer is in the
# same email.
_ACTIVITY_RE = re.compile(
    r'\bswim\w*|\bsoccer\b|\bbasketball\b|\bbaseball\b|\bsoftball\b'
    r'|\bhockey\b|\blacrosse\b|\bfootball\b|\btennis\b|\bgolf\b'
    r'|\bgymnastic\w*|\bdance\b|\bballet\b|\bkarate\b|\btaekwondo\b'
    r'|\bmartial arts\b|\byoga\b|\bpilates\b|\bcheer\b|\bcamp\b'
    r'|\bsleepaway\b|\btravel team\b|\bclub team\b|\bstudio\b', re.I)

_ACTION_WORD_RE = re.compile(
    r'\bform\b|\bsign\b|\bsubmit\b|\bdue\b|\bdeadline\b|\brsvp\b|'
    r'\breturn\b|\bbring\b|\bpay\b|\bupload\b', re.I)

# The commerce veto, NARROWED. The first version vetoed on bare `sale`,
# `buy`, `order now` and `unsubscribe`, and Cursor probed the cost:
# "Friday bake sale at dismissal", "School picture day: order now", "First
# day of school -- buy lunch on MySchoolBucks" and a plain unsubscribe
# FOOTER in the description all stopped counting as school rows. Those are
# the ones that lie in our favour -- shipped drops a real school row,
# school_lost stays 0, shipped looks clean.
#
# So it now matches only what is unambiguously a flyer, and it can never
# override a STRONG pattern: picture day is picture day whether or not the
# email also says "order now".
_COMMERCE_RE = re.compile(
    r'\b\d{1,3}%\s*off\b|\bfree shipping\b|\bcoupon\b|\bpromo code\b'
    r'|\bback[- ]to[- ]school sale\b|\bshop now\b|\bdoorbuster\b'
    r'|\bclearance\b|\blimited time offer\b', re.I)


def looks_school_critical(title, description=''):
    """Would a parent be angry if this row silently vanished?

    Generous on the school side, because the cost of one extra kept row is
    one extra line and the cost of a missed one is a child in the wrong
    place on the wrong morning. Strict about camp and travel-sports admin,
    because counting those as school losses would make the shipped policy
    look worse than it is.
    """
    text = f'{title or ""} {description or ""}'.strip()
    if not text:
        return False
    if _SCHOOL_STRONG_RE.search(text):
        return True
    if _COMMERCE_RE.search(text):
        return False
    if _ACTIVITY_RE.search(text):
        return False
    if _SCHOOL_GENERIC_RE.search(text) and _SCHOOL_ANCHOR_RE.search(text):
        return True
    return bool(_SCHOOL_ANCHOR_RE.search(text)
                and _ACTION_WORD_RE.search(text))


def _flag_cls(flag):
    return (str(flag.get('cls') or '')).strip().lower()


def _flag_action(flag):
    action = (str(flag.get('action') or '')).strip().lower()
    if action:
        return action
    try:
        import oneshot_digest
        return oneshot_digest.CHECK_ACTIONS.get(_flag_cls(flag), 'report')
    except Exception:
        return 'report'


def _flag_targets_school(flag, parsed):
    """Does this finding point at a row that looks school-critical?"""
    title = str(flag.get('title') or '')
    if looks_school_critical(title):
        return True
    idx = flag.get('idx')
    kind = (str(flag.get('kind') or '')).strip().lower()
    if not isinstance(idx, int):
        return False
    rows = (parsed.get('action_items') if kind == 'action'
            else parsed.get('events')) or []
    if 0 <= idx < len(rows):
        row = rows[idx] or {}
        return looks_school_critical(
            row.get('title') or row.get('item') or row.get('task') or '',
            row.get('description') or '')
    return False


def select_flags(flags, variant, parsed):
    """The findings this policy lets act. Everything else is report-only.

    Downgrading is deliberate rather than dropping: the finding still exists
    and is still counted, so the report can say what each policy DECLINED to
    do, not merely what it did.
    """
    flags = [f for f in (flags or []) if isinstance(f, dict)]
    if variant == 'raw':
        return []
    if variant == 'shipped':
        return list(flags)
    if variant == 'junk_only':
        return [f for f in flags if _flag_cls(f) in JUNK_CLASSES]
    if variant == 'keep_school':
        # 'undate' belongs here with hide and fold. A first day that keeps
        # its row but loses its date has not survived in any sense a parent
        # would recognise -- the date is the thing she plans around, and an
        # undated school morning rendering as Ongoing is exactly the failure
        # this policy exists to prevent (Cursor, PR #226).
        out = []
        for f in flags:
            if _flag_action(f) in ('hide', 'fold', 'undate') \
                    and _flag_targets_school(f, parsed):
                continue
            out.append(f)
        return out
    raise ValueError(f'unknown variant {variant!r}')


# ---------------------------------------------------------------------------
# Rendering one variant off a shared writer output.
# ---------------------------------------------------------------------------

def _row_title(row, kind):
    import oneshot_digest
    return oneshot_digest._item_title(row, kind)


def surviving_rows(parsed, flags):
    """The rows this variant's letter would actually show."""
    import oneshot_digest
    out = []
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for i, row in enumerate(parsed.get(key) or []):
            if oneshot_digest._row_is_hidden(row, kind, flags):
                continue
            out.append({
                'kind': kind,
                'idx': i,
                'title': _row_title(row, kind),
                'child': (row.get('child') or '').strip(),
                'date': (row.get('date') or row.get('deadline') or ''),
                'description': (row.get('description') or '')[:300],
            })
    return out


def render_variant(parsed, flags, variant):
    """Apply a policy to a COPY of the writer's letter. Never mutates the
    shared original -- every variant must start from the same bytes."""
    import oneshot_digest
    letter = copy.deepcopy(parsed)
    acting = select_flags(flags, variant, letter)
    applied = {}
    try:
        applied = oneshot_digest.apply_check_actions(letter, acting) or {}
    except Exception as e:
        print(f'[shadow-bench] apply skipped for {variant} (non-fatal): {e}')
    rows = surviving_rows(letter, acting)
    return {
        'variant': variant,
        'blurb': VARIANT_BLURB.get(variant, ''),
        'acting_findings': len(acting),
        'applied': applied,
        'rows': rows,
        'row_count': len(rows),
    }


def _row_key(row):
    return (row['kind'], row['idx'])


def _acting_removals(flags):
    """Every finding that would take a row off the letter, by (kind, idx).

    Counting "junk still standing" by TITLE was wrong twice over: a
    paraphrase misses, and two rows sharing a title are indistinguishable
    (Cursor, PR #226). Rows are addressed the way the rest of this file
    addresses them -- by index.
    """
    out = {}
    for f in flags or []:
        if not isinstance(f, dict):
            continue
        if _flag_action(f) not in ('hide', 'fold'):
            continue
        idx = f.get('idx')
        kind = (str(f.get('kind') or '')).strip().lower()
        if isinstance(idx, int) and kind in ('event', 'action'):
            out[(kind, idx)] = _flag_cls(f) or 'unclassified'
    return out


def score_variants(rendered, flags):
    """What each policy cost and bought, against the writer's own letter.

    Two things this deliberately measures, both added after Cursor's review:

      - a school row that KEPT its place but LOST its date counts as a
        loss. Undating a first day is not survival;
      - "junk still standing" means every row ANY acting finding would have
        removed and this policy kept -- not only the three shape classes.
        JUNK_CLASSES is what junk_only is allowed to ACT on; it was never
        the whole of what the checker calls junk (adult, civic,
        parent_admin and stale are the flights, the adult volunteer asks
        and the leftover camp dump), and scoring against the narrow set let
        junk_only win a night that still showed a parent garbage.
    """
    by_name = {r['variant']: r for r in rendered}
    base = by_name.get('raw')
    if base is None:
        return {}
    base_keys = {_row_key(r): r for r in base['rows']}
    removals = _acting_removals(flags)
    out = {}
    for name, r in by_name.items():
        kept = {_row_key(x): x for x in r['rows']}
        removed = [base_keys[k] for k in base_keys if k not in kept]
        school_lost = [x for x in removed
                       if looks_school_critical(x['title'], x['description'])]
        # Kept, but the day is gone.
        undated = []
        for k, row in kept.items():
            was = base_keys.get(k)
            if not was:
                continue
            if was.get('date') and not row.get('date') \
                    and looks_school_critical(row['title'],
                                              row['description']):
                undated.append(row)
        junk_kept = [x for k, x in kept.items() if k in removals]
        out[name] = {
            'rows': r['row_count'],
            'removed': len(removed),
            'removed_rows': removed,
            'school_lost': len(school_lost) + len(undated),
            'school_lost_rows': school_lost,
            'school_undated_rows': undated,
            'junk_kept': len(junk_kept),
            'junk_kept_classes': sorted({removals[k] for k in kept
                                         if k in removals}),
        }
    return out


# ---------------------------------------------------------------------------
# One family, one night.
# ---------------------------------------------------------------------------

def run_family(db, user_id, email, days=DEFAULT_DAYS, emails=None,
               writer_client=None, check_client=None, as_of=None):
    """One Gmail fetch, one writer call, one checker call, N variants.

    Never raises: a family that fails is reported as failed and the rest of
    the night continues.
    """
    import oneshot_digest
    today_iso = as_of or datetime.now().strftime('%Y-%m-%d')
    result = {'email': email, 'user_id': user_id, 'date': today_iso,
              'days': days}
    try:
        children = [c for c in (db.get_user_children(user_id) or [])
                    if c.get('name')]
        if emails is None:
            emails = oneshot_digest._fetch_window_emails(user_id, days) or []
        result['emails_read'] = len(emails)

        parsed = oneshot_digest.run_oneshot(
            db, user_id, days=days, emails=emails, client=writer_client)
        if not isinstance(parsed, dict) or parsed.get('error'):
            result['status'] = 'failed'
            result['error'] = (parsed or {}).get('error', 'writer returned nothing')
            return result

        flags = []
        try:
            if check_client is None:
                from llm_client import make_check_client
                check_client = make_check_client(timeout=180.0)
            flags = oneshot_digest.run_check(
                copy.deepcopy(parsed), children, today_iso, check_client,
                oneshot_digest.check_model_name(), user_id=user_id,
                caller='shadow_bench.check', force_rubric=True,
                emails=emails) or []
        except Exception as e:
            # No checker is a real answer, not a crash: every variant then
            # equals raw and the report says the checker could not be read.
            result['check_error'] = str(e)[:300]
            print(f'[shadow-bench] {email}: checker unavailable: {e}')

        result['findings'] = len(flags)
        counts = {}
        for f in flags:
            if isinstance(f, dict):
                c = _flag_cls(f) or 'unclassified'
                counts[c] = counts.get(c, 0) + 1
        result['finding_classes'] = counts

        rendered = [render_variant(parsed, flags, v) for v in VARIANTS]
        result['variants'] = rendered
        result['scores'] = score_variants(rendered, flags)
        result['status'] = 'ok'
        return result
    except Exception as e:
        result['status'] = 'failed'
        result['error'] = str(e)[:300]
        print(f'[shadow-bench] {email}: failed: {e}')
        return result


# ---------------------------------------------------------------------------
# The recommendation. Mechanical on purpose -- it states a rule and the
# numbers that satisfy it, so it can be checked rather than believed.
# ---------------------------------------------------------------------------

def recommend(results):
    """Pick the policy that loses no school row and removes the most junk."""
    ok = [r for r in results if r.get('status') == 'ok' and r.get('scores')]
    if not ok:
        return {'winner': None,
                'why': 'No family produced a letter tonight, so there is '
                       'nothing to compare.',
                'totals': {}}
    totals = {}
    for v in VARIANTS:
        totals[v] = {'rows': 0, 'removed': 0, 'school_lost': 0,
                     'junk_kept': 0, 'school_lost_rows': [],
                     'school_undated_rows': []}
        for r in ok:
            s = r['scores'].get(v)
            if not s:
                continue
            totals[v]['rows'] += s['rows']
            totals[v]['removed'] += s['removed']
            totals[v]['school_lost'] += s['school_lost']
            totals[v]['junk_kept'] += s['junk_kept']
            for row in s['school_lost_rows']:
                totals[v]['school_lost_rows'].append(
                    {'family': r['email'], **row})
            for row in s.get('school_undated_rows', []):
                totals[v]['school_undated_rows'].append(
                    {'family': r['email'], **row})

    safe = [v for v in VARIANTS if totals[v]['school_lost'] == 0]
    if not safe:
        # Every policy loses a school row, including the one that exists to
        # protect them. That is a finding about the guard, not a tie-break.
        winner = min(VARIANTS, key=lambda v: totals[v]['school_lost'])
        why = ('Every policy dropped at least one school row tonight, '
               'including the one built to protect them. That is the thing '
               'to look at, not the winner.')
        return {'winner': winner, 'why': why, 'totals': totals,
                'all_unsafe': True}

    # Among the safe ones, prefer the one keeping the least junk. 'raw' keeps
    # all of it by construction, so it wins only when nothing else is safe.
    winner = min(safe, key=lambda v: (totals[v]['junk_kept'],
                                      -totals[v]['removed']))
    why = (f"{winner} lost no school row across "
           f"{len(ok)} famil{'y' if len(ok) == 1 else 'ies'} and still "
           f"removed {totals[winner]['removed']} rows "
           f"({VARIANT_BLURB.get(winner, '')}).")
    return {'winner': winner, 'why': why, 'totals': totals,
            'families': len(ok)}


def _plain_report(results, rec, run_id):
    """Words Alix would say to a friend. No flag names, no file paths."""
    lines = []
    ok = [r for r in results if r.get('status') == 'ok']
    failed = [r for r in results if r.get('status') != 'ok']
    lines.append('We wrote each family one letter last night, then showed it '
                 'four different ways to see what the second reader costs.')
    lines.append('')
    if rec.get('winner'):
        lines.append(f"RECOMMENDATION: {rec['winner']}")
        lines.append(rec['why'])
    else:
        lines.append('No recommendation: ' + rec.get('why', 'nothing ran.'))
    lines.append('')
    totals = rec.get('totals') or {}
    if totals:
        lines.append('Across everyone:')
        lines.append('')
        lines.append(f"{'policy':<14}{'rows kept':>10}{'dropped':>9}"
                     f"{'school lost':>13}{'junk kept':>11}")
        for v in VARIANTS:
            t = totals.get(v)
            if not t:
                continue
            lines.append(f"{v:<14}{t['rows']:>10}{t['removed']:>9}"
                         f"{t['school_lost']:>13}{t['junk_kept']:>11}")
        lines.append('')
        for v in VARIANTS:
            lines.append(f"  {v}: {VARIANT_BLURB.get(v, '')}")
        lines.append('')

    lines.append('What "school lost" counts: a row that vanished, or one '
                 'that kept its place and lost its date. It is matched by '
                 'wording, so read the named rows -- not the number -- and '
                 'check them against the letters.')
    lines.append('')
    lost = []
    for v in VARIANTS:
        t = totals.get(v, {}) or {}
        for row in t.get('school_lost_rows', []):
            lost.append((v, row))
        for row in t.get('school_undated_rows', []):
            lost.append((v, dict(row, title=f"{row['title']} (lost its date)")))
    if lost:
        lines.append('School rows a policy would have dropped:')
        for v, row in lost[:25]:
            who = row.get('child') or 'no name'
            lines.append(f"  [{v}] {row['family']}: {row['title']} "
                         f"({who}, {row.get('date') or 'no date'})")
        if len(lost) > 25:
            lines.append(f'  ...and {len(lost) - 25} more.')
        lines.append('')

    for r in ok:
        cls = r.get('finding_classes') or {}
        lines.append(f"{r['email']}: read {r.get('emails_read', 0)} emails, "
                     f"the second reader flagged {r.get('findings', 0)}"
                     + (f" ({', '.join(f'{k} {v}' for k, v in sorted(cls.items()))})"
                        if cls else '') + '.')
        if r.get('check_error'):
            lines.append('   The second reader could not be reached, so every '
                         'policy is the same tonight.')
    for r in failed:
        lines.append(f"{r['email']}: no letter tonight ({r.get('error')}).")
    lines.append('')
    lines.append('Nothing was sent. Nothing was saved to anyone\'s account.')
    lines.append(f'Run {run_id}.')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# Artifacts + the nightly entry point.
# ---------------------------------------------------------------------------

def _bench_dir():
    os.makedirs(BENCH_DIR, exist_ok=True)
    return BENCH_DIR


def save_run(payload):
    """One JSON file per run on the persistent disk. Same posture as the
    2.0 shadow artifacts: disk only, never a customer table."""
    try:
        d = _bench_dir()
        path = os.path.join(d, f"{payload['run_id']}.json")
        with open(path, 'w') as fh:
            json.dump(payload, fh, default=str, indent=2)
        return path
    except Exception as e:
        print(f'[shadow-bench] could not save run (non-fatal): {e}')
        return None


def list_runs(limit=30):
    try:
        d = _bench_dir()
        names = sorted((n for n in os.listdir(d) if n.endswith('.json')),
                       reverse=True)
        return names[:limit]
    except Exception:
        return []


def load_run(name):
    try:
        path = os.path.join(_bench_dir(), os.path.basename(name))
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return None


def run_bench(db, days=DEFAULT_DAYS, accounts=None, notify=True,
              as_of=None):
    """One night. Returns the payload; writes it to disk; optionally emails
    the founder one recommendation."""
    allowed, refused = bench_scope()
    if accounts:
        asked = [a.strip().lower() for a in accounts if a and a.strip()]
        refused = sorted(set(refused) | {a for a in asked if a not in allowed})
        allowed = [a for a in allowed if a in asked]
    allowed = allowed[:MAX_FAMILIES]

    run_id = (as_of or datetime.now(timezone.utc).strftime('%Y-%m-%d_%H%M%S'))
    results = []
    for email in allowed:
        user = None
        try:
            user = db.get_user_by_email(email)
        except Exception as e:
            print(f'[shadow-bench] {email}: lookup failed: {e}')
        if not user:
            results.append({'email': email, 'status': 'skipped',
                            'error': 'no account'})
            continue
        if not user.get('is_active', 1):
            results.append({'email': email, 'status': 'skipped',
                            'error': 'account is off'})
            continue
        results.append(run_family(db, user['id'], email, days=days))

    rec = recommend(results)
    payload = {
        'run_id': run_id,
        'started_utc': datetime.now(timezone.utc).isoformat(),
        'days': days,
        'accounts': allowed,
        'refused_accounts': refused,
        'variants': list(VARIANTS),
        'results': results,
        'recommendation': rec,
        'persisted_anything': False,
        'sent_any_customer_email': False,
    }
    payload['report'] = _plain_report(results, rec, run_id)
    payload['artifact'] = save_run(payload)
    print('[shadow-bench] ' + payload['report'].replace('\n', ' | ')[:900])
    if notify:
        _email_founder(payload)
    return payload


def _email_founder(payload):
    """One email, to the founder only. Never to a customer."""
    try:
        import email_service
        to = (os.environ.get('NOTIFY_EMAIL') or 'alixgrosbard@gmail.com').strip()
        rec = payload.get('recommendation') or {}
        winner = rec.get('winner') or 'no winner'
        subject = f"Overnight letter test: {winner}"
        body = payload.get('report') or ''
        html = ('<pre style="font-family:ui-monospace,Menlo,monospace;'
                'font-size:13px;line-height:1.5;white-space:pre-wrap">'
                + (body.replace('&', '&amp;').replace('<', '&lt;')
                   .replace('>', '&gt;')) + '</pre>')
        # email_service.send_email, NOT the sendgrid_send alias: that name
        # does not exist in this module, and because the whole helper is
        # fail-open the report would have vanished into the except with the
        # run looking perfectly healthy in the logs.
        email_service.send_email(to=to, subject=subject, html_body=html,
                                 text_body=body)
        print(f'[shadow-bench] report emailed to {to}')
    except Exception as e:
        print(f'[shadow-bench] report email skipped (non-fatal): {e}')


# A night is claimed, not stamped. Three things had to be true at once and
# the first cut got all three wrong (Bugbot, PR #226):
#
#   1. The claim must be ATOMIC. The watchdog ticks from two places -- the
#      dailynest-watchdog cron every 10 minutes AND the in-process scheduler
#      every 5 -- so a read-then-write both see "no run yet", both start, and
#      the one gunicorn worker does two full Gmail-plus-model passes. That is
#      precisely the load this lab exists to keep away from the send window.
#   2. A FAILED night must be able to try again. Stamping before the run and
#      never clearing it means a timeout, a worker kill or an exception all
#      count as "ran": no artifact, no email, and no second attempt until
#      tomorrow.
#   3. But not forever. An attempt that fails the same way every ten minutes
#      until 08:00 is a model bill, not a retry.
#
# One mechanism answers all three: N attempt slots per day, each claimed with
# O_CREAT|O_EXCL (the same idiom as letter_ledger_engine.claim_day), plus a
# terminal `.done` marker written only after a run actually completes.
MAX_ATTEMPTS_PER_NIGHT = 2


def _today_utc():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


def _done_path(today):
    return os.path.join(_bench_dir(), f'{today}.done')


def _attempt_path(today, n):
    return os.path.join(_bench_dir(), f'{today}.attempt{n}')


def already_ran_today(today=None):
    """True once a run has COMPLETED today. An in-flight or failed attempt is
    not a completed run."""
    return os.path.exists(_done_path(today or _today_utc()))


def claim_attempt(today=None, max_attempts=MAX_ATTEMPTS_PER_NIGHT):
    """Claim one attempt slot for tonight, atomically.

    Returns the attempt number, or None when the night is finished or every
    slot is spoken for. Fails CLOSED: if the disk cannot be read or written
    we decline to run, because a lab that cannot claim cannot promise it is
    not running twice.
    """
    today = today or _today_utc()
    try:
        if already_ran_today(today):
            return None
        for n in range(1, max_attempts + 1):
            try:
                fd = os.open(_attempt_path(today, n),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                continue
            with os.fdopen(fd, 'w') as fh:
                fh.write(datetime.now(timezone.utc).isoformat())
            return n
        return None
    except Exception as e:
        print(f'[shadow-bench] could not claim a run slot, '
              f'so not starting (non-fatal): {e}')
        return None


# The attempt COUNTER and the in-flight LOCK are two different questions,
# and conflating them was the hole in the first fix: slots alone let the
# 5-minute tick claim attempt 2 while attempt 1 was still fetching Gmail, so
# the one worker ran two benches at once -- the very load the claim exists to
# prevent. The counter bounds how many times a night may be ATTEMPTED; the
# lock bounds how many may be RUNNING, and that is exactly one.
# Nine families, run strictly one at a time (never a thread fan-out -- one
# gunicorn worker), is up to ~40 minutes of Gmail and model calls. The stale
# window has to sit comfortably beyond a real night or a slow run would be
# declared dead and a second one started on top of it.
RUN_LOCK_STALE_SECONDS = 120 * 60


def _lock_path():
    return os.path.join(_bench_dir(), 'running.lock')


def acquire_run_lock():
    """Take the single in-flight lock. True only if we now hold it.

    A lock older than RUN_LOCK_STALE_SECONDS is assumed to belong to a worker
    that was killed before its release could run -- without that, one restart
    mid-bench would silence the lab permanently. Takeover is still safe under
    a race: both contenders may unlink (the loser's unlink simply fails) but
    only one can win the O_EXCL create that follows.
    """
    path = _lock_path()
    for _attempt in (1, 2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(path)
            except OSError:
                return False
            if age < RUN_LOCK_STALE_SECONDS:
                return False
            print(f'[shadow-bench] taking over a lock {int(age)}s old; a '
                  f'previous run was probably killed mid-flight')
            try:
                os.unlink(path)
            except OSError:
                pass
            continue
        except Exception as e:
            print(f'[shadow-bench] could not take the run lock, '
                  f'so not starting (non-fatal): {e}')
            return False
        with os.fdopen(fd, 'w') as fh:
            fh.write(f'{os.getpid()} {datetime.now(timezone.utc).isoformat()}')
        return True
    return False


def release_run_lock():
    try:
        os.unlink(_lock_path())
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f'[shadow-bench] could not release the run lock '
              f'(non-fatal, it will go stale): {e}')


def mark_done(today=None):
    """Write the terminal marker. Only a completed run may call this."""
    today = today or _today_utc()
    try:
        with open(_done_path(today), 'w') as fh:
            fh.write(datetime.now(timezone.utc).isoformat())
    except Exception as e:
        print(f'[shadow-bench] could not mark the night done '
              f'(non-fatal): {e}')


def spawn_bench(db, days=DEFAULT_DAYS, accounts=None, notify=True,
                attempt=None, today=None, holds_lock=False):
    """Run tonight's bench on a background daemon thread.

    NEVER inline on the caller's thread. The watchdog sweep runs on the one
    gunicorn worker and `cron_watchdog` times out at 60 seconds, while a
    bench night is a Gmail fetch plus two model calls per family -- minutes.
    Holding the worker for that, or having it killed mid-run, is the
    2026-08-26 outage this lab was built to avoid reproducing.

    `holds_lock` says the caller already took the in-flight lock and this
    thread now owns releasing it, whatever happens.
    """
    import threading
    today = today or _today_utc()

    def _go():
        try:
            run_bench(db, days=days, accounts=accounts, notify=notify)
            mark_done(today)
        except Exception as e:
            # The attempt slot stays claimed, so this failure costs one of
            # tonight's two tries and the next tick may use the other.
            print(f'[shadow-bench] attempt {attempt} failed (non-fatal): {e}')
        finally:
            if holds_lock:
                release_run_lock()

    try:
        threading.Thread(target=_go, daemon=True,
                         name=f'shadow-bench-{today}').start()
    except Exception as e:
        # The thread never started, so nothing will ever reach that finally.
        if holds_lock:
            release_run_lock()
        print(f'[shadow-bench] could not start the run thread: {e}')


def daily_tick(db, now_utc=None):
    """Called from the watchdog sweep. Returns a short reason string.

    Refuses outside the quiet window, because this spends model calls and a
    Gmail fetch on the one gunicorn worker -- the shape of job that took the
    site down during the 7am wave on 2026-08-26. Never blocks the sweep: the
    run itself goes to a background thread.
    """
    if not bench_enabled():
        return 'off'
    try:
        import digest_qa
        allowed, why = digest_qa.quiet_window_state(now_utc)
        if not allowed:
            return f'outside the quiet window: {why}'
    except Exception as e:
        return f'could not read the clock, so not starting: {e}'
    today = _today_utc()
    if already_ran_today(today):
        return 'already ran today'
    # Lock BEFORE slot: a slot is cheap to hold and impossible to hand back
    # cleanly, so taking one and then discovering a run is already in flight
    # would burn a night's try on nothing.
    if not acquire_run_lock():
        return 'a run is already in flight'
    try:
        attempt = claim_attempt(today)
    except Exception:
        release_run_lock()
        raise
    if attempt is None:
        release_run_lock()
        return 'no attempt left tonight'
    spawn_bench(db, attempt=attempt, today=today, holds_lock=True)
    return f'started (attempt {attempt})'
