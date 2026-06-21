"""On-demand proof harness for the Stage 1a calendar-only dateless change.

Certifies a CONTENT-DROPPING resolver change, so it is deliberately dumb and
faithful:

  * READ-ONLY on real data. It only READS the user's stored extract
    observations; every resolve runs on an EPHEMERAL throwaway DB that is
    destroyed at the end of the run. The user's real radar store is never
    written.
  * NO special-casing. It runs the REAL resolve_things twice. The ONLY
    difference between the two runs is the real kill-switch env flag
    (RADAR_DATELESS_CALENDAR_ONLY) flipped on vs off. llm_call is None on BOTH
    runs so the resolver is deterministic and the flag is the sole variable —
    otherwise LLM randomness could create spurious on/off differences and
    pollute the recall diff.
  * Returns BOTH the dated-event recall diff (the hard pass/fail: by the
    date-immunity invariant the dated events must be IDENTICAL on vs off) and
    both fully rendered briefs (so the org-name-variant problem is eyeballable:
    a note dropped to the footer that obviously belongs to a camp that is
    already an event means the normalized-exact org match is too strict).

Fidelity note (disclosed, not hidden): the replay sources `(doc, things)` from
stored observations, which carry the extracted thing but not the source email's
subject/sender/date. Those feed the critic's marketing floor and the
reschedule/newer-source heuristics IDENTICALLY on both runs, so the on-vs-off
DELTA — the only thing this proof certifies — is faithful. The absolute briefs
may show slightly more than production (a lenient critic without sender), which
errs toward showing MORE, the safe direction for a recall check.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections import OrderedDict

FLAG = 'RADAR_DATELESS_CALENDAR_ONLY'
# The AI critic is stochastic and runs UPSTREAM of the dateless pass; left on,
# it could drop different things on the two runs and pollute the recall diff.
# Disabled IDENTICALLY on both runs so the dateless flag is the sole variable.
# This isolates the dateless pass (what we're certifying), not the critic; it
# errs toward showing MORE (no AI marketing drop), the safe direction.
CRITIC_FLAG = 'RADAR_CRITIC_ENABLED'


def _norm_title(t):
    return ' '.join(str(t or '').strip().lower().split())


def _dated_key_set(items):
    """The set of DATED commitments (events + dated deadlines) in a store.
    This is the recall surface: anything carrying a date. Keyed by
    (kind, normalized-title, date, end_date) — independent of the dateless
    pass, which by the date-immunity invariant must never change this set."""
    keys = set()
    for it in items:
        kind = it.get('kind')
        date = it.get('date')
        if kind in ('dated', 'deadline') and date:
            keys.add((kind, _norm_title(it.get('title')), date,
                      it.get('end_date') or ''))
    return keys


def _extracted_docs_from_observations(db, user_id):
    """Reconstruct resolve_things' input — [(doc, things)] — from the user's
    stored extract-path observations (doc_ref='extract'), grouped by source
    email. Read-only. One observation = one extracted thing; the group is that
    email's things list."""
    groups = OrderedDict()
    for o in (db.get_observations_for_user(user_id) or []):
        if (o.get('doc_ref') or '') != 'extract':
            continue
        thing = o.get('extracted')
        if not isinstance(thing, dict):
            continue
        sid = (o.get('source_email_id') or o.get('obs_id') or '').strip()
        if not sid:
            sid = o.get('obs_id') or str(uuid.uuid4())
        groups.setdefault(sid, []).append(thing)
    return [({'id': sid}, things) for sid, things in groups.items()]


def _resolve_once(extracted_docs, user_email, kid_names, today, flag_on):
    """Run the REAL resolver on a throwaway DB with the dateless flag on/off.
    Returns (summary, items, brief, dropped_to_footer). Temp DB destroyed
    before returning. llm_call/critic_llm_call=None: deterministic, flag is the
    only variable."""
    from database import Database
    from radar_resolver import resolve_things
    from radar_brief import build_brief

    tmpdir = tempfile.mkdtemp(prefix='dlproof-')
    prev_flag = os.environ.get(FLAG)
    prev_critic = os.environ.get(CRITIC_FLAG)
    try:
        os.environ[FLAG] = '1' if flag_on else '0'
        os.environ[CRITIC_FLAG] = '0'        # deterministic both runs
        edb = Database(db_path=os.path.join(tmpdir, 'proof.db'))
        uid = f'proof-{uuid.uuid4().hex[:8]}'
        summary = resolve_things(edb, uid, user_email, extracted_docs, today,
                                 llm_call=None, critic_llm_call=None)
        active = edb.get_radar_items_for_user(uid, status='active')
        # the footer drops (only meaningful when the pass is on)
        all_items = edb.get_radar_items_for_user(uid)
        dropped = [
            {'title': i.get('title'), 'org': i.get('org'),
             'kids': i.get('kids') or []}
            for i in all_items
            if i.get('status') == 'hidden'
            and i.get('status_reason') == 'dateless_uncovered'
        ]
        events = [
            {'title': i.get('title'), 'org': i.get('org'), 'date': i.get('date')}
            for i in active if i.get('kind') == 'dated' and i.get('date')
        ]
        brief = build_brief(active, today, kid_names=kid_names)
        return {
            'flag_on': flag_on,
            'summary': {k: v for k, v in (summary or {}).items()
                        if not isinstance(v, (dict, list))},
            'active_count': len(active),
            'dated_keys': _dated_key_set(active),
            'events': events,
            'dropped_to_footer': dropped,
            'brief_html': brief.get('html', ''),
            'brief_subject': brief.get('subject', ''),
            'section_counts': brief.get('section_counts', {}),
        }
    finally:
        for k, prev in ((FLAG, prev_flag), (CRITIC_FLAG, prev_critic)):
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        shutil.rmtree(tmpdir, ignore_errors=True)


def run_dateless_proof(db, user, today=None):
    """The proof. Returns a result dict; never writes to the real store."""
    user_id = user.get('id')
    user_email = (user.get('email') or '').strip()
    if not user_id or not user_email:
        return {'error': 'missing user id or email'}

    if today is None:
        try:
            from time_utils import today_iso
            today = today_iso(user.get('timezone') or 'America/New_York')
        except Exception:
            import datetime as _dt
            today = _dt.date.today().isoformat()

    try:
        kid_names = [c.get('name') for c in (db.get_user_children(user_id) or [])
                     if c.get('name')]
    except Exception:
        kid_names = []

    extracted_docs = _extracted_docs_from_observations(db, user_id)
    n_docs = len(extracted_docs)
    n_things = sum(len(t) for _, t in extracted_docs)
    if not extracted_docs:
        return {'error': 'no extract observations for this user — nothing to '
                         'replay. Run the morning extract pipeline first.',
                'source_docs': 0}

    on = _resolve_once(extracted_docs, user_email, kid_names, today,
                       flag_on=True)
    off = _resolve_once(extracted_docs, user_email, kid_names, today,
                        flag_on=False)

    only_on = on['dated_keys'] - off['dated_keys']
    only_off = off['dated_keys'] - on['dated_keys']
    recall_identical = not only_on and not only_off

    return {
        'user_email': user_email,
        'today': today,
        'source_docs': n_docs,
        'source_things': n_things,
        'method': ('replayed stored extract-observations through the real '
                   'resolve_things twice on ephemeral DBs; only '
                   'RADAR_DATELESS_CALENDAR_ONLY differs. llm_call=None and AI '
                   'critic disabled on BOTH runs for determinism, so the '
                   'dateless pass is the sole variable. Read-only; temp DBs '
                   'destroyed.'),
        # THE hard pass/fail: dated events must be identical on vs off.
        'recall': {
            'identical': recall_identical,
            'dated_on': len(on['dated_keys']),
            'dated_off': len(off['dated_keys']),
            'only_on': sorted(f'{k[1]} ({k[2]})' for k in only_on),
            'only_off': sorted(f'{k[1]} ({k[2]})' for k in only_off),
            'verdict': ('PASS — date-immunity holds; no dated event changed by '
                        'the dateless pass' if recall_identical else
                        'FAIL — a dated event differs on vs off; the pass is '
                        'NOT date-immune'),
        },
        'on': {
            'active_count': on['active_count'],
            'summary': on['summary'],
            'section_counts': on['section_counts'],
            'events': on['events'],
            'dropped_to_footer': on['dropped_to_footer'],
            'brief_subject': on['brief_subject'],
        },
        'off': {
            'active_count': off['active_count'],
            'summary': off['summary'],
            'section_counts': off['section_counts'],
            'brief_subject': off['brief_subject'],
        },
        '_brief_html_on': on['brief_html'],
        '_brief_html_off': off['brief_html'],
    }
