"""HEALTHFORMS_UNSTICK — unstick the school health-forms wall-hold.

Incident (2026-06-30, rachel.senio + nehaleelaruch): a school health-forms email
(Magnus Health and the like) exploded into ~20 near-identical
"Log in to <portal> and complete/upload the <FORM> for <kid>" rows — one per
(form x kid), all due one day — that DIDN'T consolidate, and each rendered TWICE
(a to-do promoted into an event + its action twin). >= 6 same-source same-day rows
trip the pre-send wall-hold (digest_safety_gate.check_unfolded_source) and the
digest is HELD.

Two deterministic passes operate on the in-memory ``parsed_data`` in
``main.run_digest_for_user`` BEFORE the sender (the gate reads parsed_data at
digest_sender.py:1760; the held digests auto-rerun on deploy and re-parse, so a
parsed_data fix unsticks them):

  PART C — wire ``main._collapse_duplicate_actions_into_events`` (already written,
           never called): drops an action whose same-day / shared-token / kid-ok
           EVENT twin exists. For a promoted-to-do family this drops the action
           twin, leaving the promoted event — halving the cluster. For a
           TODO_SURFACE user (founder) no event is minted for a dated to-do, so
           there is no twin and the lone action correctly stays.

  PART A — MINT (this module, inside ``subsume_healthforms``): a real inbox
           (rachel, 2026-06-30) had a survivor for ONE kid (Emmie) but NOT the
           other (Myla: ~10 per-form rows, no summary), so PART B alone left
           Myla's cluster >= 6 and still held. For each (kid, day) group with
           >= 3 health-forms-shaped rows and NO existing survivor, mint one
           consolidated event ("Complete <kid>'s <portal> forms (<N>), due
           <date>") carrying the individual form names as ``_folded_lines``, then
           subsume the per-form rows under it exactly like PART B does.

  PART B — SUBSUMPTION (this module, ``subsume_healthforms``): when a per-kid
           CONSOLIDATED survivor exists for a (kid, day) — a row shaped
           "Complete <kid>'s ... requirements/forms: <comma list>" OR one carrying
           a folded member list (``_folded`` / ``_folded_lines``) — DROP the
           individual per-form EVENTS and ACTIONS for that same (kid, day) that
           the survivor subsumes. Keep the survivor.

So: kid WITH an existing survivor -> subsume under it (PART B); kid WITHOUT ->
mint one + subsume (PART A). Both collapse to ONE row per kid.

Both parts are gated behind ONE flag (:func:`enabled`): the user is in the
allowlist OR the env var ``HEALTHFORMS_UNSTICK`` is truthy (the fleet-ramp lever);
an env off-value (0/false/no/off) overrides the allowlist (one-switch rollback).
Read at call time. Fully fail-open: any exception leaves ``parsed_data``
unchanged. Gate-OFF is byte-identical.
"""
import os
import re


# Allowlist: the two held inboxes + the founder (for dry-run validation). The env
# var HEALTHFORMS_UNSTICK is the fleet-ramp lever — set it truthy to run for all.
HEALTHFORMS_UNSTICK_ALLOWLIST = frozenset({
    'rachel.senio@gmail.com',
    'nehaleelaruch@gmail.com',
    'alixgrosbard@gmail.com',
})


def enabled(user_email=None):
    """Is the health-forms unstick ON for this user?

    Default OFF. ON when the user is in HEALTHFORMS_UNSTICK_ALLOWLIST OR the env
    var HEALTHFORMS_UNSTICK is truthy (1/true/yes/on) — the fleet-ramp lever. An
    explicit off-value (0/false/no/off) OVERRIDES the allowlist and returns False,
    matching TODO_SURFACE / CAMP_DETECTION: a single Render env-var flip is the
    one-switch fleet rollback, allowlisted inboxes included. Read at call time so
    a flip takes effect on the next run with no redeploy. Fail-open: on any error
    returns False (leave parsed_data unchanged)."""
    try:
        v = (os.environ.get('HEALTHFORMS_UNSTICK') or '').strip().lower()
        if v in ('0', 'false', 'no', 'off'):
            return False
        if v in ('1', 'true', 'yes', 'on'):
            return True
        return (user_email or '').strip().lower() in HEALTHFORMS_UNSTICK_ALLOWLIST
    except Exception:
        return False


# Words that carry no signal for matching a per-form row to a survivor's list.
_STOP = {
    'complete', 'upload', 'login', 'log', 'into', 'and', 'the', 'for', 'your',
    'requirement', 'requirements', 'form', 'forms', 'record', 'records', 'action',
    'plan', 'plans', 'health', 'please', 'submit', 'review', 'with', 'from',
    'portal', 'account', 'online', 'website', 'system',
}


def _tok(s):
    """Distinctive lowercase word tokens (>= 4 chars, non-stopword)."""
    return {w for w in re.findall(r'[a-z]{4,}', (s or '').lower())
            if w not in _STOP}


# The per-form row signature: "log in to <portal> and (complete|upload) ...".
# Detect the PORTAL generically (any noun between "log in to" and "and") — NOT a
# "magnus" literal — so this generalizes to any health-forms portal.
_HEALTHFORM_RE = re.compile(
    r'\blog\s*in\s+to\b.*\b(?:complete|upload)\b', re.IGNORECASE)

# Markers that a row is genuinely a health-forms row (used ONLY on the secondary
# token-in-list path so a normal event that merely shares a word is never dropped).
_FORM_MARKER_RE = re.compile(
    r'\b(form|forms|record|records|action\s+plan|immuniz\w*|physical|consent|'
    r'authoriz\w*|paperwork|requirement|requirements|magnus)\b', re.IGNORECASE)

# The consolidated survivor title shape: a "... requirements/forms/paperwork ..."
# roundup that carries a colon-delimited comma LIST ("Complete Myla's Magnus
# requirements: Physical, Immunization, ...").
_SURVIVOR_LIST_RE = re.compile(
    r'\b(?:requirements?|forms?|paperwork|documents?|records?)\b'
    r'[^:]{0,40}:\s*\S+.*,', re.IGNORECASE)
_FORM_WORD_RE = re.compile(
    r'\b(requirements?|forms?|paperwork|documents?|records?|magnus|health)\b',
    re.IGNORECASE)


def _is_healthform_row(text):
    """True when `text` is the "log in to <portal> and complete/upload ..." shape
    — the genuinely-health-forms signature."""
    return bool(_HEALTHFORM_RE.search(text or ''))


# The MINT signature: the full "log in to <portal> and (complete|upload) [the]
# <FORM> (form|record|action plan)" shape, capturing BOTH the portal (non-greedy,
# up to the first " and ") and the form name (greedy, up to the LAST form-marker
# so multi-word names like "Immunization Record" survive intact). Generic portal
# detection — NOT a magnus literal.
_HEALTHFORM_EXTRACT_RE = re.compile(
    r'\blog\s*in\s+to\s+(?P<portal>.+?)\s+and\s+(?:complete|upload)\s+'
    r'(?:the\s+)?(?P<form>.+)\s+(?:forms?|records?|action\s+plans?)\b',
    re.IGNORECASE)


def _clean_portal(p):
    """Normalize a captured portal phrase to a short display name, or 'health'."""
    p = (p or '').strip()
    p = re.sub(r'^(?:the|your)\s+', '', p, flags=re.IGNORECASE)
    p = re.sub(r'\s+(?:portal|account|website|online|system|app)$', '', p,
               flags=re.IGNORECASE).strip()
    if not p or len(p) > 40:
        return 'health'
    return p


def _mint_survivors(parsed_data, existing_keys):
    """PART A: for each (kid, day) group of >= 3 health-forms-shaped rows that has
    NO existing survivor, mint one consolidated event and append it to
    parsed_data['events']. Yields ``(minted_row, kid_display, day, tokens)`` for
    each minted survivor so the caller can register + subsume under it.

    Strict (kid, day) keying — a group never spans two kids or two due-dates. Only
    rows matching the full mint signature (portal + form marker) count toward a
    group, so a normal event is never swept into a mint."""
    groups = {}
    for list_key, day_field, text_field in (
            ('events', 'date', 'title'),
            ('coming_up', 'start_time', 'title'),
            ('action_items', 'deadline', 'task'),
            ('items_to_bring', 'date_needed', 'item')):
        for r in (parsed_data.get(list_key) or []):
            if not isinstance(r, dict):
                continue
            text = r.get(text_field) or ''
            m = _HEALTHFORM_EXTRACT_RE.search(text)
            if not m:
                continue
            day = (r.get(day_field) or '')[:10]
            if not day:
                continue
            kid = _kid_of(r)
            key = (kid.lower(), day)
            g = groups.setdefault(key, {
                'kid': kid, 'day': day, 'rows': 0, 'portal': None,
                'forms': [], 'forms_seen': set(), 'gmail_id': '',
                'source_email_id': '', 'event_id': '',
                'source_subject': '', 'source_sender': '',
            })
            g['rows'] += 1
            if g['portal'] is None:
                g['portal'] = _clean_portal(m.group('portal'))
            form = (m.group('form') or '').strip()
            if form and form.lower() not in g['forms_seen']:
                g['forms_seen'].add(form.lower())
                g['forms'].append(form)
            # Carry source/event provenance from a representative row (prefer an
            # event row that already has a persisted event_id).
            if not g['gmail_id']:
                g['gmail_id'] = (r.get('gmail_id') or r.get('source_email_id') or '')
                g['source_email_id'] = (r.get('source_email_id') or r.get('gmail_id') or '')
                g['source_subject'] = r.get('source_subject') or r.get('source_subject_full') or ''
                g['source_sender'] = r.get('source_sender') or ''
            if not g['event_id'] and r.get('event_id'):
                g['event_id'] = r.get('event_id')

    minted_out = []
    for key, g in groups.items():
        if g['rows'] < 3 or key in existing_keys:
            continue
        kid = g['kid']
        day = g['day']
        portal = g['portal'] or 'health'
        forms = g['forms']
        n = len(forms) or g['rows']
        kid_poss = f"{kid}'s " if kid and kid.lower() != 'family' else ''
        minted = {
            'title': f"Complete {kid_poss}{portal} forms ({n}), due {day}",
            'date': day,
            'start_time': day,
            'all_day': True,
            'child': kid,
            'child_name': kid,
            'gmail_id': g['gmail_id'],
            'source_email_id': g['source_email_id'],
            'source_subject': g['source_subject'],
            'source_sender': g['source_sender'],
            '_folded_lines': [f'{f} form' for f in forms],
            '_healthforms_minted': True,
        }
        if g['event_id']:
            minted['event_id'] = g['event_id']
        parsed_data.setdefault('events', []).append(minted)
        tokens = set()
        for f in forms:
            tokens |= _tok(f)
        minted_out.append((minted, kid, day, tokens))
    return minted_out


def _kid_of(row):
    return (row.get('child') or row.get('child_name') or '').strip()


def _folded_texts(row):
    """Text of a survivor's folded member rows / facet lines, for token cover."""
    out = []
    for f in (row.get('_folded') or []):
        if isinstance(f, dict):
            out.append(f.get('title') or f.get('task') or '')
    for ln in (row.get('_folded_lines') or []):
        if isinstance(ln, str):
            out.append(ln)
        elif isinstance(ln, dict):
            out.append(ln.get('text') or '')
    return out


def _survivor_info(row):
    """Return ``(kid, day, tokens)`` when `row` is a consolidated health-forms
    survivor, else ``None``.

    A survivor is recognised by its LIST / FACET shape (never a portal literal):
      - a title shaped "... requirements/forms/paperwork ...: <comma list>", OR
      - a row carrying a folded member list (``_folded`` / ``_folded_lines``)
        whose members are themselves health-forms rows,
    AND the title must carry a forms/requirements word so a normal consolidated
    event is never mistaken for a survivor. ``tokens`` is the set of distinctive
    form-name tokens the survivor covers (from its list + folded members)."""
    if not isinstance(row, dict):
        return None
    title = row.get('title') or ''
    day = (row.get('date') or row.get('start_time') or '')[:10]
    if not day:
        return None
    has_form_word = bool(_FORM_WORD_RE.search(title))
    is_list_title = bool(_SURVIVOR_LIST_RE.search(title))
    folded_texts = _folded_texts(row)
    folded_health = any(_is_healthform_row(t) for t in folded_texts)
    if not ((is_list_title and has_form_word) or (folded_health and has_form_word)):
        return None
    tokens = set()
    if ':' in title:
        for part in re.split(r'[,;]', title.split(':', 1)[1]):
            tokens |= _tok(part)
    for t in folded_texts:
        tokens |= _tok(t)
    return _kid_of(row), day, tokens


def subsume_healthforms(parsed_data):
    """MINT missing per-kid survivors (PART A), then drop the per-form EVENTS +
    ACTIONS that each per-kid survivor (existing or minted) subsumes (PART B).
    Returns the count removed. Mutates `parsed_data` in place.

    GUARDS: keyed STRICTLY on (child_name, due-date) — a survivor only subsumes
    rows for the EXACT same kid and the EXACT same day. Two kids stay two rows;
    two due-dates stay two rows. A row is dropped only when it is genuinely the
    health-forms shape (the "log in to <portal> and complete/upload" signature),
    or when its distinctive form-name token appears in the survivor's list AND it
    still carries a health-forms marker — so a normal event is never dropped.
    Fail-open: any exception leaves `parsed_data` untouched."""
    try:
        if not isinstance(parsed_data, dict):
            return 0
        # 1. Locate EXISTING survivors across the event lists.
        survivor_ids = set()
        surv_by_key = {}
        for list_key in ('events', 'coming_up'):
            for row in (parsed_data.get(list_key) or []):
                info = _survivor_info(row)
                if not info:
                    continue
                kid, day, tokens = info
                survivor_ids.add(id(row))
                surv_by_key.setdefault((kid.lower(), day), set()).update(tokens)
        # 2. PART A — mint a survivor for any (kid, day) health-forms cluster that
        # has >= 3 rows and no existing survivor. Register each minted survivor
        # (its _folded_lines aren't "log in" shaped, so _survivor_info won't
        # re-detect it — we key it in directly here).
        for minted, kid, day, tokens in _mint_survivors(parsed_data, set(surv_by_key)):
            survivor_ids.add(id(minted))
            surv_by_key.setdefault((kid.lower(), day), set()).update(tokens)
        if not surv_by_key:
            return 0

        removed = 0
        for list_key, day_field, text_field in (
                ('events', 'date', 'title'),
                ('coming_up', 'start_time', 'title'),
                ('action_items', 'deadline', 'task'),
                ('items_to_bring', 'date_needed', 'item')):
            rows = parsed_data.get(list_key)
            if not rows:
                continue
            kept = []
            for r in rows:
                if id(r) in survivor_ids or not isinstance(r, dict):
                    kept.append(r)
                    continue
                day = (r.get(day_field) or '')[:10]
                key = (_kid_of(r).lower(), day)
                surv_tokens = surv_by_key.get(key)
                if surv_tokens is None:
                    kept.append(r)          # no survivor for this exact kid+day
                    continue
                text = r.get(text_field) or ''
                subsumed = False
                if _is_healthform_row(text):
                    subsumed = True         # genuinely the health-forms shape
                else:
                    rt = _tok(text)
                    if rt and (rt & surv_tokens) and _FORM_MARKER_RE.search(text):
                        subsumed = True     # its form token is in the survivor list
                if subsumed:
                    removed += 1
                    continue
                kept.append(r)
            parsed_data[list_key] = kept
        return removed
    except Exception as e:
        print(f"[healthforms-unstick] subsume skipped (non-fatal): {e}")
        return 0
