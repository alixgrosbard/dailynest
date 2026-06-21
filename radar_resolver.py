"""Radar resolver — Stage 3 (Resolve) of the Radar rebuild (Task R1, fast route).

Cross-RUN entity resolution against the persistent ``radar_items`` store. The
existing pipeline (event_consolidation + Tier B semantic reconciliation) has
already grouped items WITHIN a run by the time this module sees ``parsed_data``;
the resolver's only job is identity ACROSS runs: today's re-extraction of a
known thing attaches to its existing radar item instead of creating a new row.

Design (spec: docs/superpowers/specs/2026-06-10-radar-architecture-design.md):
  * Every final parsed item becomes an immutable ``observation`` (provenance).
  * Deterministic attach first (kid + date + title overlap, or honoree-key match
    with reschedule semantics); LLM fallback (injected, Tier B call shape, ID
    handles only) ONLY for ambiguous leftovers; every attach gated by
    ``reconcile_guard.distinctive_conflict``.
  * Reschedule signal moves an item's date; otherwise first-seen date wins
    (kills the re-scan drift class). A date is never set to None by an attach.
  * Tier B-nested to-dos/brings (``_attached_actions`` / ``_attached_brings``)
    become FACETS on the parent item, never standalone items.
  * Never destroy: no deletes anywhere; history lives in observations.
  * Status sync mirrors the user's dismiss/hide/done verbs on the legacy
    tables onto radar items — conservative, any doubt -> stay active.

Accepted residual: same-day subset-title pairs ("Dance recital" vs "Dance
recital rehearsal") can still merge via the title-overlap rule — the smaller
title's tokens are a subset of the larger's, so overlap clears the threshold
and the distinctive-conflict guard has nothing to veto on. Known residual;
candidate for a token-superset heuristic later.

Pure of Flask and the Anthropic SDK: the caller injects ``llm_call`` (same
pattern as semantic_reconciliation) so tests stay hermetic.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime

# Reuse the proven helpers — don't fork the matching math silently.
from event_consolidation import (          # noqa: F401 (re-exported semantics)
    _RESCHEDULE_RE,
    _is_placeholder_title,
    _title_overlap,
    _title_tokens,
)
from logistics_grouping import (
    _GENERIC_EVENT_REF,
    _RSVP_IMPERATIVE_LEAD,
    _normalize_quotes,
    cross_bin_event_key,
    event_headline,
    event_key,
    is_calendar_boilerplate_title,
    is_detail_marker_lead,
    is_generic_event_title,
    is_logistic_lead,
    is_party_parent,
    promoted_party_title,
    rsvp_promoted_party_title,
    strip_clock_times,
)
from reconcile_guard import distinctive_conflict
from attribution_rules import distinctive_tokens
from semantic_reconciliation import _days_apart, _kid_compatible

PARSE_VERSION = 1
TITLE_OVERLAP_MIN = 0.6        # same threshold as event_consolidation
TODO_FUZZY_OVERLAP_MIN = 0.75  # containment overlap for dateless to-do twins
TODO_FUZZY_MIN_TOKENS = 3      # smaller side needs >=3 distinctive tokens
BRING_OVERLAP_MIN = 0.2        # looser floor for bring->facet target picking
HONOREE_WINDOW_DAYS = 45       # honoree-key attach only into near-term items
LLM_WINDOW_DAYS = 5            # +/- window for "plausible" LLM candidates
LLM_CONFIDENCE_MIN = 0.85      # same floor as semantic_reconciliation
FACET_MAX_CHARS = 90           # facets are short logistics, not instructions

_ISO_DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_TIME_RE = re.compile(r'\b(\d{1,2}:\d{2})')
# A clock time with an explicit AM/PM marker ("8:00 AM", "3 pm") — the signal
# that a facet candidate is really a standalone-shaped timed instruction.
_CLOCK_AMPM_RE = re.compile(r'\b\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?\b', re.I)

# Per-source-key field recipes — mirrors radar_export._RECIPES (parser items
# and DB rows drift on field names; read both, defensively).
#   (entity, title keys, date keys)
_SOURCES = (
    ('events', 'event', ('title',), ('date', 'start_time')),
    ('schedule_changes', 'event', ('change', 'title'), ('date', 'start_time')),
    ('action_items', 'todo', ('task', 'title'), ('deadline', 'date')),
    ('items_to_bring', 'bring', ('item', 'title'), ('date_needed', 'date')),
)


# --- field readers -----------------------------------------------------------

def _day(value):
    """'YYYY-MM-DD' day from a date-ish string, or None."""
    if not value:
        return None
    s = str(value).strip()[:10]
    return s if _ISO_DAY_RE.match(s) else None


def _time_of(entry, raw_date):
    t = entry.get('time') or entry.get('new_time')
    if t:
        return str(t)
    if isinstance(raw_date, str) and len(raw_date) > 10:
        m = _TIME_RE.search(raw_date[10:])
        if m:
            return m.group(1)
    return None


def _kid_of(entry):
    kid = entry.get('child') or entry.get('child_name')
    return (str(kid).strip() if kid is not None else '') or None


def _source_id_of(entry):
    sid = entry.get('source_email_id') or entry.get('gmail_id')
    return str(sid) if sid else None


def _subject_of(entry):
    return entry.get('source_subject') or entry.get('subject') or ''


def _source_date_of(entry):
    """The source email's sent/received date as a comparable string, or None.
    Drives the newer-source supersession heuristic — when a re-extraction
    carries a STRICTLY-newer source email than the one that set an item's
    date, the newer date wins even without a reschedule word. Reads the
    several field names parser entries / docs use; normalized to a 'YYYY-MM-DD'
    day when parseable (so a date-only vs RFC2822 compare is apples-to-apples),
    else the raw trimmed string."""
    for k in ('source_received_at', 'source_date', 'received_at',
              'email_date', 'sent_at', 'source_sent_at'):
        v = entry.get(k)
        if v and str(v).strip():
            return _normalize_source_date(v)
    return None


def _normalize_source_date(value):
    """A source-email date string -> a comparable 'YYYY-MM-DD' day when we can
    parse it (ISO or RFC2822), else the raw trimmed string. Comparisons only
    fire when BOTH sides normalize to a real ISO day (see _source_newer)."""
    s = str(value).strip()
    iso = _day(s)
    if iso:
        return iso
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        if dt is not None:
            return dt.date().isoformat()
    except (TypeError, ValueError):
        pass
    return s


def _source_newer(new_src, old_src):
    """True only when BOTH source dates are real ISO days AND the new one is
    strictly later. Any unparseable / missing side -> False (fail-closed to
    anti-drift: a missed move just shows the first-seen date; a wrong move
    would silently relocate a real event)."""
    if not new_src or not old_src:
        return False
    if not (_ISO_DAY_RE.match(str(new_src)) and _ISO_DAY_RE.match(str(old_src))):
        return False
    return str(new_src) > str(old_src)


def _norm(s):
    return ' '.join((s or '').lower().split())


def _now_iso():
    """A wall-clock ISO day, the change_log 'at' fallback when an observation
    carries no source-email date. Only used as a last resort — a real source
    date is always preferred so the brief's lookback is anchored to the email,
    not to when the resolver happened to run."""
    return datetime.utcnow().date().isoformat()


def _view(entry, source_key, entity, title_keys, date_keys):
    """Normalized read of one parsed_data entry. Raises ValueError on garbage
    (caller counts it as an error — a bad item never kills the run)."""
    if not isinstance(entry, dict):
        raise ValueError('not_a_dict')
    title = None
    for k in title_keys:
        v = entry.get(k)
        if v and str(v).strip():
            title = str(v).strip()
            break
    if not title:
        raise ValueError('no_title')
    raw_date = None
    for k in date_keys:
        if entry.get(k):
            raw_date = entry.get(k)
            break
    day = _day(raw_date)
    if entity == 'todo':
        kind = 'deadline' if day else 'dateless'
    else:
        kind = 'dated' if day else 'dateless'
    if source_key == 'schedule_changes':
        category = 'schedule_change'
    else:
        category = entry.get('activity_type') or None
    desc = entry.get('description')
    return {
        'entity': entity,
        'title': title,
        'day': day,
        'time': _time_of(entry, raw_date),
        'kid': _kid_of(entry),
        'category': category,
        'kind': kind,
        'description': str(desc).strip() if desc and str(desc).strip() else None,
        'source_id': _source_id_of(entry),
        'subject': _subject_of(entry),
        'source_date': _source_date_of(entry),
        'spans': entry.get('source_span') if 'source_span' in entry else None,
    }


# --- multi-kid title enrichment (defect C, 2026-06-11) ------------------------
# "...for Jack and Lucie's bus pickup (Bus #13)" carried ONE kid pill (Lucie)
# in the founder's June-11 preview. When a title/description names an
# "X and Y's" / "X & Y's" possessive pair where BOTH names exactly match
# registered kid first names (case-insensitive, word-boundary), the item's
# kids become the union of the matches. Conservative by construction: only
# exact registered first names, and only a 2-name match changes anything.

_MULTI_KID_POSSESSIVE = re.compile(
    r"\b([A-Za-z]+)\s+(?:and|&)\s+([A-Za-z]+)(?:'s\b|'(?=\s|$))")


def _load_kid_roster(db, user_id):
    """Registered kid FIRST names (lowercased set) for the multi-kid title
    enrichment. Loaded once per resolve_run; empty set on any failure (the
    enrichment simply never fires — fail-open to current behavior)."""
    roster = set()
    try:
        for c in (db.get_user_children(user_id) or []):
            name = (c.get('name') or '').strip()
            if name:
                roster.add(name.split()[0].lower())
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] kid roster load failed: {e}")
    return roster


def _extract_critic_roster(db, user_id):
    """Registered kids (name/school/camp/grade dicts) for the critic prompt —
    same shape radar_extract / radar_preview use. Fail-open to []."""
    roster = []
    try:
        for c in (db.get_user_children(user_id) or []):
            roster.append({
                'name': c.get('name'),
                'school': c.get('school'),
                'camp': c.get('camp'),
                'grade': c.get('current_grade') or c.get('grade'),
            })
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] critic roster load failed: {e}")
    return roster


def _enrich_multi_kids(view, roster):
    """Stamp view['kids_multi'] with the registered-name union when the
    title or description carries an 'X and Y's' pair of registered kid
    first names. No-op (key absent) otherwise."""
    if not roster:
        return
    found = []
    seen = set()
    for text in (view.get('title'), view.get('description')):
        if not text:
            continue
        for m in _MULTI_KID_POSSESSIVE.finditer(_normalize_quotes(text)):
            a, b = m.group(1), m.group(2)
            if a.lower() in roster and b.lower() in roster:
                for n in (a, b):
                    if n.lower() not in seen:
                        seen.add(n.lower())
                        found.append(n)
    if len(found) >= 2:
        view['kids_multi'] = found


def _view_kid_names(view):
    """All real kid names a view contributes: the extracted kid plus any
    multi-kid title matches. 'Family' is a routing label, not a kid."""
    names = []
    kid = view.get('kid')
    if kid and kid.lower() != 'family':
        names.append(kid)
    seen = {n.lower() for n in names}
    for n in (view.get('kids_multi') or []):
        if n and n.lower() not in seen:
            seen.add(n.lower())
            names.append(n)
    return names


# --- item-side helpers -------------------------------------------------------

def _item_kid(item):
    kids = item.get('kids') or []
    return kids[0] if kids else None


def _kind_compatible(entity, item):
    """Cross-run identity only matches like-with-like: event observations
    against event-shaped items, to-dos against to-do-shaped items. ('dateless'
    is shared — kind alone can't distinguish a dateless event from a dateless
    to-do, and the guard + overlap gates protect the overlap.)"""
    kind = item.get('kind')
    if entity == 'todo':
        return kind in ('deadline', 'dateless')
    return kind in ('dated', 'dateless')   # 'event' and 'bring'


# Calendar/RSVP boilerplate LEADS that should never be an item's canonical
# title when a real name exists (Gate 0 election rule, deletion-gate doc). The
# named promote helpers (rsvp_promoted_party_title) only fire on RSVP
# IMPERATIVES ("RSVP for X"), so thank-you / confirmation / reminder wrappers
# need this explicit drop. is_detail_marker_lead already covers "Reminder:" /
# "Note:" / "FYI"; this adds the RSVP/confirmation thank-you shapes.
_TITLE_BOILERPLATE_LEAD = re.compile(
    r"^\s*(?:thanks?\s+for\s+rsvp|thank\s+you\s+for\s+rsvp|"
    r"you'?re\s+confirmed|you\s+are\s+confirmed|rsvp\s+confirmed|"
    r"confirmation\s*[:\-]|your\s+rsvp\b|we'?ve\s+received\s+your\s+rsvp)",
    re.I)


def _is_boilerplate_title(title):
    """A calendar/RSVP boilerplate wrapper that should yield to a real name."""
    t = _normalize_quotes((title or '').strip())
    return bool(_TITLE_BOILERPLATE_LEAD.match(t)) or is_detail_marker_lead(t)


def _promote_title(title, is_event=True):
    """Promote an RSVP-imperative EVENT title to its clean party phrase via the
    SHARED helper ("RSVP for Daniel's 7th Birthday Party" -> "Daniel's 7th
    Birthday Party"); otherwise return the title unchanged. Gated on is_event
    (mirrors radar_brief, which only promotes kind=='dated'): a genuine to-do
    ("Reply to indicate the drop-off option for Benny's party") must keep its
    actionable text, never collapse to the bare party phrase. No new title
    logic."""
    if not is_event:
        return title or ''
    return rsvp_promoted_party_title(title) or (title or '')


def _elect_title(new_title, old_title, is_event=True):
    """Canonical-title election for a radar item (Gate 0, 2026-06-14). The
    consolidation passes being retired did collapse AND title promotion; the
    resolver must own the canonical name or it ships the spike's naming
    regression ("Thanks for RSVPing to Daniel's party" winning over "Daniel's
    7th Birthday Party").

    Deterministic rule, reusing the SHARED helpers (no new title logic beyond
    the boilerplate-lead list the gate doc prescribes):
      0) promote RSVP-imperatives to their party phrase;
      1) a non-placeholder beats a placeholder;
      2) a non-boilerplate name beats a calendar/RSVP/reminder wrapper;
      3) an honoree/proper-noun-bearing title is preferred;
      4) otherwise the richer (longer) wins.
    Returns the title to STORE. Titles are otherwise preserved verbatim, so
    enrichment ("... at Chelsea Piers") and instruction content are not lost."""
    new_t = _promote_title(new_title, is_event)
    old_t = _promote_title(old_title, is_event)
    new_ph, old_ph = _is_placeholder_title(new_t), _is_placeholder_title(old_t)
    if new_ph != old_ph:
        return old_t if new_ph else new_t
    new_bp, old_bp = _is_boilerplate_title(new_t), _is_boilerplate_title(old_t)
    if new_bp != old_bp:
        return old_t if new_bp else new_t
    new_h, old_h = bool(event_key(new_t)), bool(event_key(old_t))
    if new_h != old_h:
        return new_t if new_h else old_t
    return new_t if len(new_t or '') > len(old_t or '') else old_t


def _honoree_window_ok(item_day, today):
    """Honoree-key attaches only into a temporally-plausible item: dateless,
    or dated within HONOREE_WINDOW_DAYS of today. A stale June party item must
    never absorb a December observation about the same honoree (next year's
    party is a NEW event). Unparseable dates fail closed — a missed merge just
    shows two rows; a wrong merge buries one."""
    if item_day is None:
        return True
    apart = _days_apart(item_day, today)
    return apart is not None and apart <= HONOREE_WINDOW_DAYS


def _minutes_of_time(raw):
    """'14:50' / '2:50 PM' / '8 AM' -> minutes since midnight, or None."""
    if not raw:
        return None
    s = str(raw).strip()
    m = re.match(r'(\d{1,2})(?::(\d{2}))?', s)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    ap = re.search(r'([ap])\.?\s*m', s, re.I)
    if ap:
        if ap.group(1).lower() == 'p' and h < 12:
            h += 12
        elif ap.group(1).lower() == 'a' and h == 12:
            h = 0
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def _facet_rejected(parent_item, text):
    """Failure-3 shape guard (2026-06-10): facets are SHORT logistics ("wear
    Knicks gear"), never full standalone-shaped instructions. Reject (the
    caller resolves it as a standalone item instead — never nested, never
    dropped) when the candidate text:
      * exceeds FACET_MAX_CHARS, or
      * carries an explicit AM/PM clock time that differs from the parent's
        own time (or the parent has no time at all) — the real failure was a
        full 8:00 AM bus-pickup instruction nested under a 2:50 PM drop-off.
    A time that MATCHES the parent ("Arrive by 2:50 PM sharp" under the 2:50
    drop-off) is ordinary logistics and still nests."""
    t = (text or '').strip()
    if len(t) > FACET_MAX_CHARS:
        return True
    times = {_minutes_of_time(m.group(0)) for m in _CLOCK_AMPM_RE.finditer(t)}
    times.discard(None)
    if times:
        parent_min = _minutes_of_time((parent_item or {}).get('time'))
        if parent_min is None or any(tm != parent_min for tm in times):
            return True
    return False


def _bring_fold_blocked(item_title, bring_text):
    """Distinctive-conflict guard over a proposed bring->facet fold.

    A bring line usually carries no possessive party phrase ("gift for Tess"),
    so the guard's one-sided-honoree rule would veto nearly every fold. When
    exactly one side has an honoree key AND the keyless side plainly names that
    same honoree as a word, neutralize ONLY that rule: strip the possessive
    phrase and re-run the guard so the number / begins-vs-ends rules still
    apply. Every other verdict stands — a blocked bring becomes a standalone
    item, never a lost one."""
    a, b = item_title or '', bring_text or ''
    if not distinctive_conflict(a, b):
        return False
    hk_item, hk_bring = event_key(a), event_key(b)
    if (hk_item is None) != (hk_bring is None):
        name = hk_item or hk_bring
        keyed, keyless = (a, b) if hk_item else (b, a)
        if name in set(re.findall(r"[a-z]+", keyless.lower())):
            phrase = event_headline(keyed)
            stripped = re.sub(re.escape(phrase), ' ', keyed,
                              flags=re.I) if phrase else keyed
            return distinctive_conflict(stripped, keyless)
    return True


# --- decision recording ------------------------------------------------------

def _link(db, obs_id, item_id, decision, confidence, decided_by, guard_verdict):
    db.add_obs_link(link_id=str(uuid.uuid4()), obs_id=obs_id, item_id=item_id,
                    decision=decision, confidence=confidence,
                    decided_by=decided_by, guard_verdict=guard_verdict)


def _write_observation(db, user_id, entry, view, summary, doc_ref='body'):
    obs_id = str(uuid.uuid4())
    extracted = entry if isinstance(entry, dict) else {'item': str(entry)}
    db.add_observation(obs_id=obs_id, user_id=user_id,
                       source_email_id=view['source_id'], doc_ref=doc_ref,
                       extracted=extracted, spans=view['spans'],
                       parse_version=PARSE_VERSION)
    summary['observations'] += 1
    return obs_id


def _new_item(db, user_id, obs_id, view, active, summary,
              decided_by='deterministic', guard_blocked=False, kind=None):
    item_id = str(uuid.uuid4())
    kids = _view_kid_names(view) or None
    item_kind = kind or view['kind']
    end_date = _day(view.get('end_date'))
    init_title = _promote_title(view['title'], item_kind == 'dated')
    db.add_radar_item(item_id=item_id, user_id=user_id, kind=item_kind,
                      title=init_title, date=view['day'], time=view['time'],
                      end_date=end_date,
                      kids=kids, category=view['category'],
                      description=view.get('description'),
                      org=view.get('org'))
    # Bootstrap the date-source provenance so the newer-source supersession
    # heuristic is reconstructable ACROSS runs (the observation's `extracted`
    # carries no email date for the extract path — the date rides on the doc).
    # field='date_source' is INVISIBLE to the brief's change flag (which only
    # surfaces 'date'/'detail'); it's pure provenance, never a "change".
    if view['day'] and view.get('source_date'):
        try:
            db.update_radar_item_fields(item_id, change_log_entries=[{
                'field': 'date_source', 'to': view['day'],
                'source_obs': obs_id, 'at': view['source_date']}])
        except Exception as e:              # noqa: BLE001 — provenance only
            print(f"[radar-resolver] date_source bootstrap failed for "
                  f"{item_id}: {e}")
    _link(db, obs_id, item_id, 'new_item', 1.0, decided_by,
          'blocked' if guard_blocked else None)
    item = {'item_id': item_id, 'user_id': user_id, 'kind': item_kind,
            'title': init_title,
            'date': view['day'], 'time': view['time'], 'end_date': end_date,
            'kids': kids or [], 'facets': [], 'status': 'active',
            'category': view['category'],
            'description': view.get('description'),
            'org': view.get('org'),
            # The email that established the date — the newer-source heuristic's
            # comparison anchor for a later attach in the SAME run.
            '_date_source_at': (view.get('source_date') if view['day']
                                else None)}
    active.append(item)
    summary['items_created'] += 1
    return item


def _item_date_source_at(db, item):
    """The source-email date that currently SET this item's date, for the
    newer-source supersession heuristic. Read order:
      1. transient ``_date_source_at`` stamped within this run;
      2. the latest ``field='date'`` change_log entry's ``at`` (a prior
         supersession moved the date — that email is the authority);
      3. else the EARLIEST source-email date across the item's observations
         (the first-seen email that established the date).
    None when nothing is parseable (the heuristic then can't fire, which is
    the safe default). DB reads are guarded — provenance is best-effort."""
    cached = item.get('_date_source_at')
    if cached:
        return cached
    log = item.get('change_log')
    if isinstance(log, str):
        try:
            log = json.loads(log)
        except (ValueError, TypeError):
            log = None
    if isinstance(log, list):
        # Both a real move ('date') and the silent bootstrap ('date_source')
        # carry the email date that set the current date; the latest wins.
        date_ats = [e.get('at') for e in log
                    if isinstance(e, dict)
                    and e.get('field') in ('date', 'date_source')
                    and e.get('at')]
        if date_ats:
            return _normalize_source_date(date_ats[-1])
    # Fall back to the earliest observation source date (first-seen email).
    try:
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(item.get('user_id')
                                                            or '')} \
            if item.get('user_id') else None
    except Exception:                       # noqa: BLE001
        obs_by_id = None
    dates = []
    try:
        for link in db.get_obs_links_for_item(item.get('item_id')):
            if (link.get('decision') or '') == 'nest':
                continue
            obs = (obs_by_id or {}).get(link.get('obs_id'))
            if obs is None:
                obs = None
            ext = (obs or {}).get('extracted') if isinstance(obs, dict) else None
            if isinstance(ext, dict):
                sd = _source_date_of(ext)
                if sd and _ISO_DAY_RE.match(str(sd)):
                    dates.append(str(sd))
    except Exception:                       # noqa: BLE001 — best effort
        pass
    return min(dates) if dates else None


def _attach(db, item, obs_id, view, summary, decided_by, confidence,
            today=None):
    """Attach an observation to an existing item, enriching it. Never loses a
    date; FILLS IN a missing date (upgrading a dateless item's kind); moves an
    existing date on a reschedule signal in the new item's source subject OR
    when the new observation's source email is STRICTLY NEWER than the email
    that set the current date (re-scan drift otherwise keeps the first-seen
    date). Every genuine supersession (date move, changed logistic) appends an
    append-only ``change_log`` entry so the brief can SURFACE it."""
    updates = {}
    change_entries = []
    _title_is_event = (item.get('kind') == 'dated') or (view.get('kind') == 'dated')
    elected = _elect_title(view['title'], item.get('title'), _title_is_event)
    if elected != (item.get('title') or ''):
        updates['title'] = elected
    new_day, old_day = view['day'], _day(item.get('date'))
    if new_day and not old_day:
        # The item never had a date and the new observation does: fill it in
        # and upgrade the kind (dateless -> dated for event-shaped, dateless ->
        # deadline for action-shaped — exactly what the view computed). This is
        # NOT a change (no prior date to move from) — no change_log entry.
        updates['date'] = new_day
        if item.get('kind') == 'dateless':
            updates['kind'] = view['kind']
        item['_date_source_at'] = view.get('source_date')
        if view.get('source_date'):
            # Silent provenance (not a "change" — no prior date) so a later
            # newer-source compare works across runs.
            change_entries.append({
                'field': 'date_source', 'to': new_day,
                'source_obs': obs_id, 'at': view['source_date']})
    elif new_day and old_day and new_day != old_day:
        reschedule = bool(_RESCHEDULE_RE.search(view['subject'] or ''))
        newer = _source_newer(view.get('source_date'),
                              _item_date_source_at(db, item))
        if reschedule or newer:
            updates['date'] = new_day        # genuine supersession: new date wins
            change_entries.append({
                'field': 'date', 'from': old_day, 'to': new_day,
                'source_obs': obs_id,
                # Anchor the change to the email's date when known, else to the
                # run's `today` (production: the digest day; tests: deterministic)
                # so the brief's lookback is stable — never the wall clock.
                'at': view.get('source_date') or (str(today)[:10] if today
                                                  else _now_iso()),
                'reason': 'reschedule' if reschedule else 'newer_source'})
            item['_date_source_at'] = view.get('source_date')
        # else: no signal AND not newer -> keep first-seen date (anti-drift),
        # still attach the observation, NO change_log noise.
    if not item.get('time') and view['time']:
        updates['time'] = view['time']
    if not item.get('end_date') and _day(view.get('end_date')):
        updates['end_date'] = _day(view.get('end_date'))
    new_desc = (view.get('description') or '').strip()
    old_desc = (item.get('description') or '').strip()
    if new_desc and len(new_desc) > len(old_desc):
        updates['description'] = new_desc   # longest non-empty wins; an empty
                                            # description never overwrites
    new_names = _view_kid_names(view)
    if new_names:
        kids = list(item.get('kids') or [])
        seen = {k.lower() for k in kids}
        added = [n for n in new_names if n.lower() not in seen]
        if added:
            updates['kids'] = kids + added
    if updates or change_entries:
        db.update_radar_item_fields(
            item['item_id'],
            change_log_entries=(change_entries or None), **updates)
        item.update(updates)
        if change_entries:
            log = item.get('change_log')
            if isinstance(log, str):
                try:
                    log = json.loads(log)
                except (ValueError, TypeError):
                    log = []
            item['change_log'] = (log or []) + change_entries
            summary['changes_logged'] = \
                summary.get('changes_logged', 0) + len(change_entries)
    _link(db, obs_id, item['item_id'], 'attach', confidence, decided_by, 'passed')
    summary['items_attached'] += 1


_FACET_VALUE_RE = re.compile(r'\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?|\d{1,2}:\d{2}',
                             re.I)
_LEADING_DETAIL_PREFIX_RE = re.compile(
    r'^(?:new\s+|updated\s+|now\s+)', re.I)


def _facet_logistic_key(text):
    """A normalized 'subject' for a logistic facet: the text with clock times
    and standalone numbers stripped, change-prefixes ('now', 'new', 'updated')
    removed, lowercased. 'Bus pickup now 8:15' and 'Bus pickup at 8:00' share
    the key 'bus pickup at' — so a value change (time/location) on the same
    logistic is detectable. Empty when the text carries no clock/number value
    (nothing to have CHANGED)."""
    t = _normalize_quotes(text or '')
    if not _FACET_VALUE_RE.search(t):
        return ''
    stripped = _FACET_VALUE_RE.sub(' ', t)
    stripped = re.sub(r'\b\d+\b', ' ', stripped)
    stripped = _LEADING_DETAIL_PREFIX_RE.sub('', stripped.strip())
    stripped = re.sub(r'\b(?:now|new|updated)\b', ' ', stripped, flags=re.I)
    return ' '.join(stripped.lower().split())


def _add_facet(db, item, obs_id, text, summary):
    """Append a facet (nested sub-line) to an item; dedup on normalized text.

    Change-surfacing (2026-06-13): when the new facet is a RESTATEMENT of an
    existing logistic (same _facet_logistic_key) carrying a DIFFERENT value
    (e.g. 'Bus pickup now 8:15' vs the stored 'Bus pickup at 8:00'), the new
    facet still attaches (never lose visible text) AND a 'detail' change_log
    entry is recorded so the brief can flag 'New detail'. The old facet is
    kept too — the parent sees both lines; the flag draws the eye."""
    facets = list(item.get('facets') or [])
    if any(_norm(f.get('text')) == _norm(text)
           for f in facets if isinstance(f, dict)):
        _link(db, obs_id, item['item_id'], 'nest', 1.0, 'deterministic', None)
        return
    change_entries = None
    new_key = _facet_logistic_key(text)
    if new_key:
        for f in facets:
            if not isinstance(f, dict):
                continue
            old_text = f.get('text') or ''
            if _facet_logistic_key(old_text) == new_key \
                    and _norm(old_text) != _norm(text):
                change_entries = [{
                    'field': 'detail', 'from': old_text, 'to': text,
                    'source_obs': obs_id, 'at': _now_iso()}]
                break
    facets.append({'text': text, 'obs_id': obs_id})
    db.update_radar_item_fields(item['item_id'], facets=facets,
                                change_log_entries=change_entries)
    item['facets'] = facets
    if change_entries:
        log = item.get('change_log')
        if isinstance(log, str):
            try:
                log = json.loads(log)
            except (ValueError, TypeError):
                log = []
        item['change_log'] = (log or []) + change_entries
        summary['changes_logged'] = \
            summary.get('changes_logged', 0) + len(change_entries)
    _link(db, obs_id, item['item_id'], 'nest', 1.0, 'deterministic', None)
    summary['facets_added'] += 1


# --- deterministic matching --------------------------------------------------

def _identity(title, description=None):
    """The honoree-bearing identity of a row for the conflict guard: the
    title itself when it names the honoree, else the party phrase promoted
    from the description ("Event at The Dalton School..." whose description
    says "This is Benny's 7th Birthday Party" reads as the party), else the
    raw title."""
    t = title or ''
    if event_key(t):
        return t
    return promoted_party_title(description or '') or t


def _todo_containment(a, b):
    """Containment-style title overlap for dateless to-do twins (R4 fix 4):
    shared distinctive tokens relative to the SHORTER title, after the
    stopword strip. Jaccard misses the real-world pair ('Collect student
    signatures on teacher thank-you cards for class 1S' vs the reprinted-
    cards restatement) because extra detail tokens dilute the union; the
    shorter side being almost entirely contained in the longer is the
    signal. 0.0 when the shorter side has fewer than TODO_FUZZY_MIN_TOKENS
    distinctive tokens (tiny titles are too generic to prove identity)."""
    ta, tb = _title_tokens(a), _title_tokens(b)
    if min(len(ta), len(tb)) < TODO_FUZZY_MIN_TOKENS:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _deterministic_candidates(view, active, today):
    """(survivors, blocked_any): candidates matching the deterministic rules,
    guard-filtered. Order: title-overlap matches (best first), then honoree-key
    matches (window-gated: dateless items, or dated within HONOREE_WINDOW_DAYS
    of today). `blocked_any` is True when at least one rule-matching candidate
    was vetoed by the distinctive-conflict guard.

    Honoree keys are CROSS-BIN (title OR description — the real party event
    often only names the honoree in its description; R4 fix 1), and honoree
    matches run the guard over IDENTITIES with clock times stripped, so
    '10:30am' can't read as a session number against the party's '7th'.
    Overlap matches keep the raw-title guard (clock-time differences ARE a
    real split signal for same-day transport rows).

    Dateless to-do twins (R4 fix 4): a to-do observation where the view or
    the item lacks a date ALSO matches on containment-style overlap
    (>= TODO_FUZZY_OVERLAP_MIN after stopword strip) with the SAME kid —
    restatements of one task across emails ('reprinted thank-you cards')
    attach instead of duplicating; the richer text wins in _attach. Scoped
    to to-dos with a strict kid match; both-dated pairs on different days
    keep splitting (a real deadline difference is a split signal)."""
    hk = cross_bin_event_key(view['title'], view.get('description'))
    view_identity = _identity(view['title'], view.get('description'))
    view_is_parent = is_party_parent(view['title'],
                                     view.get('description') or '',
                                     view['day'] or '')
    view_kid_norm = (view['kid'] or 'Family').strip().lower()
    overlap_matches, fuzzy_matches, honoree_matches = [], [], []
    for item in active:
        if item.get('status') != 'active':
            continue
        if not _kind_compatible(view['entity'], item):
            continue
        if not _kid_compatible(view['kid'] or 'Family',
                               _item_kid(item) or 'Family'):
            continue
        score = _title_overlap(view['title'], item.get('title'))
        item_day = _day(item.get('date'))
        if item_day == view['day'] and score >= TITLE_OVERLAP_MIN:
            overlap_matches.append((score, item, False))
            continue
        if hk and cross_bin_event_key(item.get('title'),
                                      item.get('description')) == hk \
                and _honoree_window_ok(item_day, today):
            if view_is_parent and is_logistic_lead(item.get('title')):
                # The REAL party event never nests under an instruction row
                # ("Have child wear Knicks gear to ..."): it becomes its own
                # item so the consolidation pass can elect it parent and fold
                # the instructions beneath it instead.
                continue
            honoree_matches.append((score, item, True))
            continue
        if (view['entity'] == 'todo'
                and (view['day'] is None or item_day is None)
                and view_kid_norm == (_item_kid(item)
                                      or 'Family').strip().lower()):
            containment = _todo_containment(view['title'], item.get('title'))
            if containment >= TODO_FUZZY_OVERLAP_MIN:
                fuzzy_matches.append((containment, item, False))
    overlap_matches.sort(key=lambda p: -p[0])
    fuzzy_matches.sort(key=lambda p: -p[0])
    honoree_matches.sort(key=lambda p: -p[0])
    ordered, seen = [], set()
    for score, item, via_honoree in (overlap_matches + fuzzy_matches
                                     + honoree_matches):
        if id(item) not in seen:
            seen.add(id(item))
            ordered.append((score, item, via_honoree))
    survivors, blocked_any = [], False
    for score, item, via_honoree in ordered:
        if via_honoree:
            blocked = distinctive_conflict(
                strip_clock_times(_identity(item.get('title'),
                                            item.get('description'))),
                strip_clock_times(view_identity))
        else:
            blocked = distinctive_conflict(item.get('title'), view['title'])
        if blocked:
            blocked_any = True
            continue
        survivors.append((score, item))
    return survivors, blocked_any


# --- LLM fallback (injected) -------------------------------------------------

def _plausible_llm_candidates(view, active):
    out = []
    for item in active:
        if item.get('status') != 'active':
            continue
        if not _kind_compatible(view['entity'], item):
            continue
        if not _kid_compatible(view['kid'] or 'Family',
                               _item_kid(item) or 'Family'):
            continue
        item_day = _day(item.get('date'))
        if view['day'] and item_day:
            apart = _days_apart(view['day'], item_day)
            if apart is None or apart > LLM_WINDOW_DAYS:
                continue
        elif view['day'] or item_day:
            continue                       # one dated, one dateless: not plausible
        out.append(item)
    return out


def _parse_llm_raw(raw):
    """Tolerant of a dict (stub/SDK pre-parsed) or a JSON string (possibly
    fenced) — same contract as semantic_reconciliation._parse_raw."""
    if isinstance(raw, dict):
        return raw
    text = (raw or '').strip()
    if text.startswith('```'):
        text = text.strip('`')
        text = re.sub(r'^json\s*', '', text, flags=re.I)
    return json.loads(text)


def _llm_propose(llm_call, view, candidates, summary):
    """Ask the injected LLM attach-or-new for ONE ambiguous observation.
    Compact ID handles only (Tier B call shape) — the model never sees DB ids.
    Returns (candidate_item, confidence, answered): `answered` is True when the
    call succeeded (so a "new" verdict is attributed to the LLM, but a crashed
    call falls back to a deterministic new item)."""
    handles, payload = {}, []
    for i, item in enumerate(candidates):
        hid = f'c_{i}'
        handles[hid] = item
        payload.append({'id': hid, 'title': item.get('title') or '',
                        'date': _day(item.get('date')),
                        'kid': _item_kid(item) or 'Family'})
    compact = {
        'observation': {'id': 'obs_0', 'kind': view['kind'],
                        'title': view['title'], 'date': view['day'],
                        'kid': view['kid'] or 'Family'},
        'candidates': payload,
    }
    try:
        raw = llm_call(compact)
        summary['llm_used'] += 1
        data = _parse_llm_raw(raw)
        if (data.get('decision') or '').strip().lower() != 'attach':
            return None, None, True
        cand = handles.get(data.get('candidate'))
        conf = float(data.get('confidence') or 0)
        if cand is None or conf < LLM_CONFIDENCE_MIN:
            return None, None, True
        return cand, conf, True
    except Exception as e:                  # noqa: BLE001 — fail-open to new item
        print(f"[radar-resolver] llm fallback failed: {e}")
        return None, None, False


# --- bring folding -----------------------------------------------------------

def _bring_target(view, active, today):
    """The event-item a bring folds into. Preference order:
      1. honoree-key match (window-gated, same as _deterministic_candidates);
      2. highest title overlap above BRING_OVERLAP_MIN among same-date+kid
         candidates ("gift for Tess" lands on "Tess's party", not "Cara's");
      3. date+kid alone, but ONLY when there is a single such candidate.
    The caller still runs the distinctive-conflict guard before folding."""
    hk = event_key(view['title'])
    honoree_matches, date_kid = [], []
    for item in active:
        if item.get('status') != 'active':
            continue
        if item.get('kind') not in ('dated', 'dateless'):
            continue
        item_day = _day(item.get('date'))
        if hk and event_key(item.get('title')) == hk \
                and _honoree_window_ok(item_day, today):
            honoree_matches.append(item)
        if view['day'] and item_day and view['day'] == item_day \
                and _kid_compatible(view['kid'] or 'Family',
                                    _item_kid(item) or 'Family'):
            date_kid.append(item)
    if honoree_matches:
        return honoree_matches[0]
    scored = [(_title_overlap(view['title'], item.get('title')), item)
              for item in date_kid]
    scored = [(s, item) for s, item in scored if s > BRING_OVERLAP_MIN]
    if scored:
        scored.sort(key=lambda p: -p[0])
        return scored[0][1]
    if len(date_kid) == 1:
        return date_kid[0]
    return None


# --- per-entry processing ----------------------------------------------------

def _calendar_boilerplate_home(view, active):
    """The same-day same-kid DATED active item a whole-title calendar-
    boilerplate observation nests onto, or None."""
    if not view.get('day'):
        return None
    for item in active:
        if item.get('status') != 'active':
            continue
        if item.get('kind') != 'dated':
            continue
        if _day(item.get('date')) != view['day']:
            continue
        if not _kid_compatible(view.get('kid') or 'Family',
                               _item_kid(item) or 'Family'):
            continue
        return item
    return None


def _resolve_calendar_boilerplate(db, user_id, obs_id, view, active, summary):
    """An observation whose ENTIRE title is calendar-invite chrome ("Add the
    June 12 event to your calendar") is never a THING (2026-06-12 founder
    preview: it rendered as a standalone TOMORROW item). It nests as a facet
    onto a same-day same-kid dated item when one exists; otherwise it is
    stored and immediately dismissed (status_reason='calendar_boilerplate')
    — recoverable, never deleted, never rendered."""
    summary['calendar_boilerplate'] = summary.get('calendar_boilerplate', 0) + 1
    target = _calendar_boilerplate_home(view, active)
    if target is not None:
        _add_facet(db, target, obs_id, view['title'], summary)
        return target
    item = _new_item(db, user_id, obs_id, view, active, summary)
    try:
        db.update_radar_item_status(item['item_id'], 'dismissed',
                                    reason='calendar_boilerplate')
        item['status'] = 'dismissed'
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] boilerplate dismiss failed for "
              f"{item['item_id']}: {e}")
    return item


def _resolve_legal_boilerplate(db, user_id, obs_id, view, active, summary):
    """An observation whose title is a legal/terms-of-service clause ("Send
    written notice to opt out of the arbitration agreement...") is never a
    THING (2026-06-12 jpkafenbaum: a SchoolDoc email's ToS rendered as 14
    same-day to-dos). Stored and immediately dismissed
    (status_reason='legal_boilerplate') — recoverable, never deleted, never
    rendered. No facet-nesting: contract text adds nothing to a real item."""
    summary['legal_boilerplate'] = summary.get('legal_boilerplate', 0) + 1
    item = _new_item(db, user_id, obs_id, view, active, summary)
    try:
        db.update_radar_item_status(item['item_id'], 'dismissed',
                                    reason='legal_boilerplate')
        item['status'] = 'dismissed'
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] legal-boilerplate dismiss failed for "
              f"{item['item_id']}: {e}")
    return item


def _is_legal_boilerplate(title) -> bool:
    """Guarded wrapper so a family_filters import problem can never take the
    resolver down (fail-open: not boilerplate)."""
    try:
        from family_filters import is_legal_boilerplate_task
        return is_legal_boilerplate_task(title)
    except Exception:                       # noqa: BLE001 — fail-open
        return False


# --- dateless calendar-only routing (Stage 1a, 2026-06-21) -------------------
# Founder model: the digest is a CALENDAR. A dateless thing is never a
# standalone row. It nests under its real event (matched on org + compatible
# kid, UNIQUELY) or drops RECOVERABLY. Anything with a DATE is structurally
# immune from the drop — that immunity is the line that keeps "never silently
# drop a real date" intact.

def _norm_org(org):
    """Lowercased, trimmed, whitespace-collapsed org — used only to test
    presence (does this thing carry an org at all)."""
    s = re.sub(r'\s+', ' ', str(org or '').strip().lower())
    return s or None


def _org_same(a, b):
    """True when two org strings name the SAME real org/camp/school. Built on
    the ONE distinctive-token notion (attribution_rules.distinctive_tokens, which
    drops generic words incl. 'camp'/'school') plus reconcile_guard's
    distinctive_conflict — no fresh parallel stoplist (1b guardrail 1). Same iff
    they share a DISTINCTIVE name token (len>=4) AND carry no distinctive
    conflict (different week/session number, begins-vs-ends, program activity).

      'Camp Ramapo' <-> 'Ramapo Country Day Camp' -> share {ramapo}          -> SAME
      'Camp Ramapo' <-> 'Camp Ramaquois'          -> {ramapo} vs {ramaquois} -> DIFFERENT
      'Camp Vega Week 1' <-> 'Camp Vega Week 8'   -> share {vega} BUT week#  -> DIFFERENT
    """
    shared = set(distinctive_tokens(a)) & set(distinctive_tokens(b))
    if not any(len(t) >= 4 for t in shared):   # need a real shared name token
        return False
    return not distinctive_conflict(a or '', b or '')


def _event_elapsed(item, today):
    """True when a dated event is already over (its last day before today), so
    a late-arriving note should not nest under a finished event."""
    last = _day(item.get('end_date')) or _day(item.get('date'))
    t = _day(today) if today else None
    if not last or not t:
        return False
    return last < t


# --- universal multi-kid merge (Invariant #7, 2026-06-21) --------------------
# Events that are the SAME real-world event — same date, same org, differing
# ONLY by which kid (or a kid-less program-general row of the same thing) —
# collapse into ONE event with the union of kids and the cleanest non-kid title.
# Universal (camp / school / league / studio that sends per-kid emails); keyed
# on structure, never a hardcoded org/title. Over-merge is the danger, so it
# merges only when kid-stripped titles MATCH (or a side is program-general) and
# no distinctive_conflict survives — else it leaves them (under-merge is safe).

# Generic scheduling words: a title that is only org-name + these (after kid
# strip) is a "program-general" row (e.g. "Camp season dates", "Fall schedule").
_SCHEDULING_GENERIC = frozenset({
    'season', 'dates', 'date', 'starts', 'start', 'begins', 'begin', 'opening',
    'opens', 'open', 'welcome', 'schedule', 'kickoff', 'info', 'information',
    'overview', 'general', 'first', 'returns', 'resumes', 'reopens',
})


def _kid_first_names(db, user_id):
    out = set()
    try:
        for c in (db.get_user_children(user_id) or []):
            n = (c.get('name') or '').strip()
            if n:
                out.add(n.split()[0].lower())
    except Exception:                           # noqa: BLE001
        pass
    return out


def _strip_kids(title, kid_firsts):
    """Title with registered-kid first names (and possessives) removed —
    'Jack's Camp Ramapo Flex 6 session' -> 'Camp Ramapo Flex 6 session'. Casing
    preserved; layout punctuation trimmed."""
    s = title or ''
    for k in kid_firsts:
        s = re.sub(r"\b" + re.escape(k) + r"(?:'s|’s)?\b", ' ', s,
                   flags=re.I)
    return re.sub(r'\s+', ' ', s).strip(" -–—:·,&")


def _merge_core(title, kid_firsts):
    return re.sub(r'\s+', ' ', _strip_kids(title, kid_firsts).lower()).strip()


def _is_program_general(title, org, kid_firsts):
    """True when a title is just the org/program name + generic scheduling words
    (no distinctive activity of its own) — the camp's 'season dates' welcome row,
    a school's 'Fall schedule'. Keyed on structure (distinctive tokens minus the
    org's own tokens minus scheduling-generic == empty), never on the word
    'camp' or a title string."""
    core = _strip_kids(title, kid_firsts)
    toks = (set(distinctive_tokens(core)) - set(distinctive_tokens(org or ''))
            - _SCHEDULING_GENERIC)
    return len(toks) == 0


def _cluster_by_org(events):
    """Greedy org clusters (same distinctive-token org). Events with no org each
    stand alone (never merge — no strong key)."""
    clusters = []
    for e in events:
        if not _norm_org(e.get('org')):
            clusters.append([e])
            continue
        for c in clusters:
            if c and _org_same(e.get('org'), c[0].get('org')):
                c.append(e)
                break
        else:
            clusters.append([e])
    return clusters


def _do_multikid_merge(db, group, kid_firsts, summary):
    """Collapse a group of same-event-different-kid rows into one. Survivor =
    richest (most facets); union kids + facets; elect cleanest non-kid-specific
    title; losers -> dismissed 'merged_multikid:<id>' (recoverable) with their
    observations re-linked to the survivor (source coverage)."""
    group = sorted(group, key=lambda e: -len(e.get('facets') or []))
    survivor, losers = group[0], group[1:]
    cands = [_strip_kids(e.get('title') or '', kid_firsts) for e in group
             if not _is_program_general(e.get('title') or '', e.get('org'),
                                        kid_firsts)]
    cands = [c for c in cands if c]
    elected = (max(cands, key=len) if cands
               else (_strip_kids(survivor.get('title') or '', kid_firsts)
                     or survivor.get('title')))
    kids = []
    for e in group:
        for k in (e.get('kids') or []):
            if k and k not in kids:
                kids.append(k)
    facets = list(survivor.get('facets') or [])
    seen = {_norm(f.get('text')) for f in facets if isinstance(f, dict)}
    for e in losers:
        for f in (e.get('facets') or []):
            t = (f.get('text') if isinstance(f, dict)
                 else (f if isinstance(f, str) else ''))
            if t and _norm(t) not in seen:
                seen.add(_norm(t))
                facets.append({'text': str(t).strip(), 'obs_id': None})
    db.update_radar_item_fields(survivor['item_id'], title=elected,
                                kids=kids or None, facets=facets)
    survivor['title'], survivor['kids'], survivor['facets'] = elected, kids, facets
    for e in losers:
        db.update_radar_item_status(
            e['item_id'], 'dismissed', f"merged_multikid:{survivor['item_id']}")
        e['status'] = 'dismissed'
        try:                                    # re-link for source coverage
            for link in db.get_obs_links_for_item(e['item_id']):
                _link(db, link.get('obs_id'), survivor['item_id'], 'merge',
                      1.0, 'deterministic', 'merged_multikid')
        except Exception as le:                 # noqa: BLE001
            print(f"[radar-resolver] multikid relink failed: {le}")
    summary['multikid_merges'] = summary.get('multikid_merges', 0) + 1
    summary['multikid_absorbed'] = \
        summary.get('multikid_absorbed', 0) + len(losers)


def _merge_multikid_events(db, user_id, today, summary):
    """Universal multi-kid merge pass. Same date + same org-cluster, where the
    rows differ ONLY by kid (equal kid-stripped title) or a side is the
    program-general row -> one event, union kids. Leaves everything else
    (different activity, different week/session, ambiguous) as separate rows —
    under-merge is the safe degrade. Gated by RADAR_MULTIKID_MERGE (default on)."""
    if not _multikid_merge_enabled():
        return
    try:
        items = db.get_radar_items_for_user(user_id, status='active')
    except Exception as e:                      # noqa: BLE001
        print(f"[radar-resolver] multikid read failed: {e}")
        return
    events = [it for it in items
              if it.get('kind') == 'dated' and _day(it.get('date'))]
    kid_firsts = _kid_first_names(db, user_id)
    by_date = {}
    for e in events:
        by_date.setdefault(e.get('date'), []).append(e)
    for _date, evs in by_date.items():
        if len(evs) < 2:
            continue
        for cluster in _cluster_by_org(evs):
            if len(cluster) < 2:
                continue
            try:
                _merge_one_cluster(db, cluster, kid_firsts, summary)
            except Exception as e:              # noqa: BLE001 — never kill run
                summary['errors'] = summary.get('errors', 0) + 1
                print(f"[radar-resolver] multikid cluster failed: {e}")


def _merge_one_cluster(db, cluster, kid_firsts, summary):
    core_groups = {}
    general = []
    for e in cluster:
        title = e.get('title') or ''
        if _is_program_general(title, e.get('org'), kid_firsts):
            general.append(e)
        else:
            core_groups.setdefault(_merge_core(title, kid_firsts), []).append(e)
    if len(core_groups) == 1:
        # one real event in this cluster: its kid-variants + the program-general
        # rows all collapse together (the 'Camp season dates + Jack + Lucie' case).
        only_core, members = next(iter(core_groups.items()))
        foldable = [g for g in general
                    if not distinctive_conflict(
                        only_core, _merge_core(g.get('title') or '', kid_firsts))]
        group = members + foldable
        if len(group) >= 2:
            _do_multikid_merge(db, group, kid_firsts, summary)
        return
    # multiple distinct activities on the same day/org: merge each kid-variant
    # set on its own; leave program-general rows alone (ambiguous -> safe).
    for members in core_groups.values():
        if len(members) >= 2:
            _do_multikid_merge(db, members, kid_firsts, summary)


def _resolve_dateless_pile(db, user_id, today, summary):
    """Calendar-only POST-PASS (Stage 1a): after every event in the run exists,
    settle every remaining standalone DATELESS item. Each either nests under
    its covering event (org + compatible kid, UNIQUE, not elapsed) as facets
    (then status 'dismissed' — content preserved on the event), or drops
    RECOVERABLY to status 'hidden' (status_reason='dateless_uncovered') so the
    brief counts it into the recoverable hidden-footer line — never deleted,
    never a standalone row.

    Runs as a post-pass — not inline — so the covering set is COMPLETE; an
    inline decision would wrong-drop a note that arrived before its event in
    the same run. DATE-IMMUNITY INVARIANT: this pass selects ONLY kind=='dateless'
    items, so anything carrying a date is structurally untouchable here."""
    try:
        active = db.get_radar_items_for_user(user_id, status='active')
    except Exception as e:                      # noqa: BLE001 — fail-open
        print(f"[radar-resolver] dateless-pile read failed: {e}")
        return
    events = [i for i in active if i.get('kind') == 'dated' and _day(i.get('date'))]
    dateless = [i for i in active if i.get('kind') == 'dateless']
    for item in dateless:
        try:
            target = _covering_item_for_dateless(item, events, today)
            if target is not None:
                # Content moved onto the event -> 'dismissed' (nothing lost; it
                # is now nested context, so no footer entry is needed).
                _nest_item_as_facets(db, target, item, summary)
                db.update_radar_item_status(
                    item['item_id'], 'dismissed', 'nested_dateless')
                summary['dateless_nested'] = \
                    summary.get('dateless_nested', 0) + 1
            else:
                # No covering event -> 'hidden', NOT 'dismissed': the brief
                # COUNTS hidden items into the recoverable "items hidden, they
                # stay recoverable" footer line, so an uncovered-but-matters
                # item lands recoverably instead of vanishing.
                db.update_radar_item_status(
                    item['item_id'], 'hidden', 'dateless_uncovered')
                summary['dateless_dropped'] = \
                    summary.get('dateless_dropped', 0) + 1
        except Exception as e:                  # noqa: BLE001 — never kill run
            summary['errors'] = summary.get('errors', 0) + 1
            print(f"[radar-resolver] dateless settle failed for "
                  f"{item.get('item_id')}: {e}")


def _covering_item_for_dateless(item, events, today):
    """The dated event a standalone dateless ITEM nests under. Gates (1b
    guardrail 2), all stacked:
      1. SAME org by distinctive-token match (_org_same) — 'Camp Ramapo' and
         'Ramapo Country Day Camp' cluster together; 'Camp Ramaquois' stays apart.
      2. KID-COMPATIBLE — a Jack note never nests under Lucie's same-org camp.
      3. not elapsed — a late note never adopts a finished event.

    UNIQUENESS IS BY ORG, NOT BY EVENT. A real camp has MANY dated rows (theme
    days, sessions, carnival) — general camp context ('packing list', 'parent
    guide') legitimately matches all of them; that is NOT ambiguity. So when all
    survivors are the SAME camp (mutually _org_same), nest under the camp's
    ANCHOR (earliest dated event = the start). Only when survivors span 2+
    DIFFERENT camps is it genuine ambiguity -> drop (None), never guess. The
    Ramaquois guard still holds: a different camp shares no distinctive token, so
    it never enters the survivor set in the first place."""
    if not _norm_org(item.get('org')):       # no org -> no strong key -> drop
        return None
    note_kid = _item_kid(item) or 'Family'
    matches = [ev for ev in events
               if _org_same(item.get('org'), ev.get('org'))
               and _kid_compatible(note_kid, _item_kid(ev) or 'Family')
               and not _event_elapsed(ev, today)]
    if not matches:
        return None
    first = matches[0]
    if not all(_org_same(first.get('org'), ev.get('org')) for ev in matches[1:]):
        return None        # survivors span 2+ distinct camps -> ambiguous -> drop
    # one camp cluster: nest under the anchor — earliest dated event, with a
    # deterministic title tie-break.
    return min(matches, key=lambda e: ((e.get('date') or '9999-99-99'),
                                       (e.get('title') or '').lower()))


def _nest_item_as_facets(db, target, item, summary):
    """Fold a standalone dateless item INTO its covering event: the item's
    title + its own facets carry over as facet lines (deduped on normalized
    text). NO title election, NO date fill, NO kid union — the event's identity
    is authoritative, the dateless item is context. Facets are merged directly
    (no obs-link: a fold has no single source observation)."""
    facets = list(target.get('facets') or [])
    seen = {_norm(f.get('text')) for f in facets if isinstance(f, dict)}
    lines = []
    title = (item.get('title') or '').strip()
    if title:
        lines.append(title)
    for f in (item.get('facets') or []):
        text = (f.get('text') if isinstance(f, dict)
                else (f if isinstance(f, str) else ''))
        if text and str(text).strip():
            lines.append(str(text).strip())
    added = 0
    for text in lines:
        if _norm(text) in seen:
            continue
        seen.add(_norm(text))
        facets.append({'text': text, 'obs_id': None})
        added += 1
    if added:
        db.update_radar_item_fields(target['item_id'], facets=facets)
        target['facets'] = facets
        summary['facets_added'] = summary.get('facets_added', 0) + added


def _resolve_observation(db, user_id, obs_id, view, active, summary, llm_call,
                         today):
    """Find a home for one observation: deterministic attach -> guard -> LLM
    fallback -> new item. Returns the radar item the observation landed on.

    Dateless items that land standalone here are settled later by the
    calendar-only post-pass (_resolve_dateless_pile), which runs once the full
    covering set of events exists."""
    if is_calendar_boilerplate_title(view.get('title')):
        return _resolve_calendar_boilerplate(db, user_id, obs_id, view,
                                             active, summary)
    if _is_legal_boilerplate(view.get('title')):
        return _resolve_legal_boilerplate(db, user_id, obs_id, view,
                                          active, summary)
    survivors, blocked_any = _deterministic_candidates(view, active, today)
    if survivors:
        score, item = survivors[0]
        _attach(db, item, obs_id, view, summary, 'deterministic',
                round(score, 3) if score else 0.9, today=today)
        return item
    if blocked_any:
        summary['guard_blocks'] += 1
        return _new_item(db, user_id, obs_id, view, active, summary,
                         decided_by='deterministic', guard_blocked=True)
    if llm_call is not None:
        candidates = _plausible_llm_candidates(view, active)
        if candidates:
            cand, conf, answered = _llm_propose(llm_call, view, candidates,
                                                summary)
            if cand is not None:
                if distinctive_conflict(cand.get('title'), view['title']):
                    summary['guard_blocks'] += 1
                    return _new_item(db, user_id, obs_id, view, active, summary,
                                     decided_by='llm', guard_blocked=True)
                _attach(db, cand, obs_id, view, summary, 'llm', conf,
                        today=today)
                return cand
            if answered:                   # the LLM answered "new"
                return _new_item(db, user_id, obs_id, view, active, summary,
                                 decided_by='llm')
    return _new_item(db, user_id, obs_id, view, active, summary)


def _resolve_rejected_facet(db, user_id, obs_id, extracted, source_key,
                            entity, title_keys, date_keys, parent_item,
                            active, summary, llm_call, today, facet_text):
    """A facet candidate the shape guard rejected: resolve it as a STANDALONE
    item through the normal path (so daily re-runs attach instead of
    duplicating) — never nested, never dropped. The kid is inherited from the
    parent only when the nested dict carries none (it rode on the parent's
    email, so the attribution is the parent's)."""
    try:
        view = _view(extracted, source_key, entity, title_keys, date_keys)
    except ValueError:
        # Shouldn't happen (text was non-empty); last resort keeps the old
        # nest behavior rather than lose the line.
        _add_facet(db, parent_item, obs_id, facet_text, summary)
        return
    if not view['kid']:
        view['kid'] = _item_kid(parent_item)
    _resolve_observation(db, user_id, obs_id, view, active, summary,
                         llm_call, today)


def _process_nested(db, user_id, entry, parent_item, summary, active,
                    llm_call, today, doc_ref='body'):
    """Tier B nested to-dos/brings on an event dict become FACETS on the
    event's radar item — unless the shape guard says the candidate is really
    a standalone-shaped instruction (timed differently than the parent, or
    overlong), in which case it resolves as its own item. Never dropped."""
    parent_source = _source_id_of(entry)
    for att in (entry.get('_attached_actions') or []):
        if not isinstance(att, dict):
            continue
        text = (att.get('task') or att.get('title') or '').strip()
        if not text:
            continue
        obs_id = str(uuid.uuid4())
        db.add_observation(obs_id=obs_id, user_id=user_id,
                           source_email_id=_source_id_of(att) or parent_source,
                           doc_ref=doc_ref, extracted=att,
                           spans=att.get('source_span'),
                           parse_version=PARSE_VERSION)
        summary['observations'] += 1
        if _facet_rejected(parent_item, text):
            summary['facet_rejects'] += 1
            _resolve_rejected_facet(db, user_id, obs_id, att, 'action_items',
                                    'todo', ('task', 'title'),
                                    ('deadline', 'date'), parent_item,
                                    active, summary, llm_call, today, text)
        else:
            _add_facet(db, parent_item, obs_id, text, summary)
    for br in (entry.get('_attached_brings') or []):
        if isinstance(br, dict):
            text = (br.get('item') or br.get('title') or '').strip()
            extracted = br
        else:
            text = str(br).strip()
            extracted = {'item': text}
        if not text:
            continue
        obs_id = str(uuid.uuid4())
        db.add_observation(obs_id=obs_id, user_id=user_id,
                           source_email_id=parent_source, doc_ref=doc_ref,
                           extracted=extracted, spans=None,
                           parse_version=PARSE_VERSION)
        summary['observations'] += 1
        facet_text = f'Bring: {text}'
        if _facet_rejected(parent_item, facet_text):
            summary['facet_rejects'] += 1
            _resolve_rejected_facet(db, user_id, obs_id, extracted,
                                    'items_to_bring', 'bring',
                                    ('item', 'title'), ('date_needed', 'date'),
                                    parent_item, active, summary, llm_call,
                                    today, facet_text)
        else:
            _add_facet(db, parent_item, obs_id, facet_text, summary)


def _process_entry(db, user_id, source_key, entity, title_keys, date_keys,
                   entry, active, summary, llm_call, today, doc_ref='body',
                   roster=frozenset()):
    view = _view(entry, source_key, entity, title_keys, date_keys)
    _enrich_multi_kids(view, roster)
    obs_id = _write_observation(db, user_id, entry, view, summary, doc_ref)

    if entity == 'bring':
        target = _bring_target(view, active, today)
        if target is not None:
            if _bring_fold_blocked(target.get('title'), view['title']):
                # The bring names a DIFFERENT real-world instance than the
                # candidate (e.g. another honoree): standalone item, never
                # a buried facet on the wrong event.
                summary['guard_blocks'] += 1
                _new_item(db, user_id, obs_id, view, active, summary,
                          guard_blocked=True)
                return
            facet_text = f"Bring: {view['title']}"
            if _facet_rejected(target, facet_text):
                # Standalone-shaped (timed differently than the target, or
                # overlong): resolve as its own item through the normal
                # path — never a buried instruction, never dropped.
                summary['facet_rejects'] += 1
                _resolve_observation(db, user_id, obs_id, view, active,
                                     summary, llm_call, today)
                return
            _add_facet(db, target, obs_id, facet_text, summary)
            return
        # No home: a loose bring becomes its own item, honoring the computed
        # view kind (dated when date_needed names a day, else dateless).
        _new_item(db, user_id, obs_id, view, active, summary)
        return

    item = _resolve_observation(db, user_id, obs_id, view, active, summary,
                                llm_call, today)
    if source_key == 'events' and item is not None:
        _process_nested(db, user_id, entry, item, summary, active, llm_call,
                        today, doc_ref)


# --- post-resolution honoree consolidation (R4 fix 1, 2026-06-11) ------------

def _honoree_member_blocked(parent_identity, member_title, keyed):
    """distinctive_conflict between the parent and a proposed member, clock
    times stripped (a party time must not read as a session number). For a
    KEYLESS member the one-sided-honoree rule would veto every fold by
    construction (the member names no honoree — that's what keyless means),
    so the parent's own party phrase is stripped first and the remaining
    rules (numbers, begins-vs-ends) still apply."""
    a = strip_clock_times(parent_identity)
    b = strip_clock_times(member_title)
    if keyed:
        return distinctive_conflict(a, b)
    phrase = event_headline(a)
    stripped = re.sub(re.escape(phrase), ' ', a, flags=re.I) if phrase else a
    return distinctive_conflict(stripped, b)


def consolidate_honoree_items(db, user_id, today):
    """Same-date, same-honoree consolidation over the ACTIVE radar store —
    the resolver-side fix for the five-row Benny's-party preview (the new
    engine's copy of the production two-bin disease, cf.
    digest_sender._v2_fold_honoree_cross_bin).

    Buckets active same-date items by honoree key
    (logistics_grouping.cross_bin_event_key over title+description,
    quote-normalized). When a bucket contains a party-parent row
    (is_party_parent — or, fallback, the ONLY kid-less generic-titled row
    whose description names the honoree), the parent absorbs the rest:

      * each absorbed item's FULL title becomes a facet on the parent
        (deduped on normalized text), keeping provenance via a 'nest'
        obs link to the member's newest observation;
      * a member's own facets ride along (visible text is never lost);
      * absorbed items get status='dismissed',
        status_reason='folded_into:<parent_id>' — recoverable, never deleted;
      * the parent's generic title is promoted via promoted_party_title;
      * the parent's kids become the union of the bucket's kids.

    Guards: distinctive_conflict (clock times stripped) between the parent
    and every member; same date only; keyless rows only when they share the
    parent's source email, that email maps to exactly ONE honoree, and the
    text references the event generically (the 477ad57 rule); honoree window
    vs `today` (a stale party never absorbs next season's rows); other
    parent-shaped rows are never absorbed. Idempotent: a second run finds no
    members and changes nothing. Returns (folds, absorbed)."""
    folds = absorbed = 0
    try:
        items = db.get_radar_items_for_user(user_id, status='active')
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(user_id)}
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] consolidation read failed: {e}")
        return 0, 0

    recs_by_date = {}
    for it in items:
        d = _day(it.get('date'))
        if not d or not _honoree_window_ok(d, today):
            continue
        srcs, latest_obs = set(), None
        try:
            for link in db.get_obs_links_for_item(it.get('item_id')):
                obs = obs_by_id.get(link.get('obs_id'))
                if obs is None:
                    continue
                if latest_obs is None:
                    latest_obs = link.get('obs_id')   # links come newest-first
                sid = obs.get('source_email_id')
                if sid:
                    srcs.add(str(sid))
        except Exception as e:              # noqa: BLE001
            print(f"[radar-resolver] consolidation links failed for "
                  f"{it.get('item_id')}: {e}")
        title = it.get('title') or ''
        desc = it.get('description') or ''
        recs_by_date.setdefault(d, []).append({
            'item': it,
            'key': cross_bin_event_key(title, desc),
            'srcs': srcs,
            'obs_id': latest_obs,
            'is_parent': is_party_parent(title, desc, it.get('date') or ''),
        })

    for d, recs in recs_by_date.items():
        src_to_keys = {}
        for r in recs:
            if r['key']:
                for s in r['srcs']:
                    src_to_keys.setdefault(s, set()).add(r['key'])
        seen_keys = []
        for r in recs:
            if r['key'] and r['key'] not in seen_keys:
                seen_keys.append(r['key'])

        for h_key in seen_keys:
            keyed = [r for r in recs if r['key'] == h_key
                     and r['item'].get('status') == 'active']
            parent = next((r for r in keyed if r['is_parent']), None)
            if parent is None:
                # Fallback: the ONLY kid-less generic-titled row whose
                # description names the honoree (the venue placeholder shape).
                cands = [r for r in keyed
                         if not (r['item'].get('kids') or [])
                         and is_generic_event_title(r['item'].get('title') or '')
                         and event_key(r['item'].get('description') or '')
                         == h_key]
                if len(cands) == 1:
                    parent = cands[0]
            if parent is None:
                continue
            p_item = parent['item']
            p_title = p_item.get('title') or ''
            p_desc = p_item.get('description') or ''
            p_identity = _identity(p_title, p_desc)

            members = []
            for r in recs:
                if r is parent or r['item'].get('status') != 'active':
                    continue
                m_title = r['item'].get('title') or ''
                if r['key']:
                    if r['key'] != h_key or r['is_parent']:
                        continue
                    if _honoree_member_blocked(p_identity, m_title, True):
                        print(f"[radar-resolver] honoree fold guard blocked "
                              f"{m_title[:60]!r} vs {p_identity!r}")
                        continue
                else:
                    shared = r['srcs'] & parent['srcs']
                    if not any(src_to_keys.get(s) == {h_key} for s in shared):
                        continue
                    if not _GENERIC_EVENT_REF.search(_normalize_quotes(m_title)):
                        continue
                    if _honoree_member_blocked(p_identity, m_title, False):
                        continue
                members.append(r)
            if not members:
                continue

            facets = list(p_item.get('facets') or [])
            existing = {_norm(f.get('text')) for f in facets
                        if isinstance(f, dict)}
            kids = list(p_item.get('kids') or [])
            kid_seen = {k.lower() for k in kids}
            for m in members:
                mi = m['item']
                text = (mi.get('title') or '').strip()
                if text and _norm(text) not in existing:
                    facets.append({'text': text, 'obs_id': m['obs_id']})
                    existing.add(_norm(text))
                    if m['obs_id']:
                        _link(db, m['obs_id'], p_item['item_id'], 'nest',
                              1.0, 'deterministic', None)
                # A member's own facets ride along — never bury visible text.
                for f in (mi.get('facets') or []):
                    if not isinstance(f, dict):
                        continue
                    f_text = (f.get('text') or '').strip()
                    if f_text and _norm(f_text) not in existing:
                        facets.append({'text': f_text,
                                       'obs_id': f.get('obs_id')})
                        existing.add(_norm(f_text))
                for k in (mi.get('kids') or []):
                    if (k and k.lower() not in kid_seen
                            and k.lower() not in ('family', 'unknown',
                                                  'both')):
                        kids.append(k)
                        kid_seen.add(k.lower())
                db.update_radar_item_status(
                    mi['item_id'], 'dismissed',
                    reason=f"folded_into:{p_item['item_id']}")
                mi['status'] = 'dismissed'
                absorbed += 1

            updates = {'facets': facets}
            if kids != list(p_item.get('kids') or []):
                updates['kids'] = kids
            if is_generic_event_title(p_title):
                promoted = promoted_party_title(p_desc)
                if promoted:
                    updates['title'] = promoted
            try:
                db.update_radar_item_fields(p_item['item_id'], **updates)
                p_item.update(updates)
            except Exception as e:          # noqa: BLE001
                print(f"[radar-resolver] consolidation update failed for "
                      f"{p_item['item_id']}: {e}")
            folds += 1
            print(f"[radar-resolver] folded {len(members)} item(s) under "
                  f"{p_item.get('title', '')[:60]!r} "
                  f"(honoree={h_key} date={d})")
    return folds, absorbed


# --- event<->deadline double-emission fold (defect A, 2026-06-11) ------------

def _item_provenance(db, item, obs_by_id):
    """(source email ids, newest obs id) for one radar item, read off its
    obs links. Mirrors the read consolidate_honoree_items does."""
    srcs, latest_obs = set(), None
    try:
        for link in db.get_obs_links_for_item(item.get('item_id')):
            obs = obs_by_id.get(link.get('obs_id'))
            if obs is None:
                continue
            if latest_obs is None:
                latest_obs = link.get('obs_id')       # links come newest-first
            sid = obs.get('source_email_id')
            if sid:
                srcs.add(str(sid))
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-resolver] provenance read failed for "
              f"{item.get('item_id')}: {e}")
    return srcs, latest_obs


def _kid_sets_compatible(a_kids, b_kids):
    """Same kid, or one side has none. Both sides non-empty and disjoint is
    the split signal (two different kids' items must never fold)."""
    a = {str(k).lower() for k in (a_kids or []) if k}
    b = {str(k).lower() for k in (b_kids or []) if k}
    if not a or not b:
        return True
    return bool(a & b)


def _deadline_facet_text(deadline_title, day):
    """The folded deadline's facet line, derived from ITS date: 'RSVP by Sun
    Jun 14' for an RSVP-shaped task; 'Due Sun Jun 14: <task>' otherwise (the
    task text is never lost)."""
    label = day
    try:
        d = datetime.strptime(str(day).strip()[:10], '%Y-%m-%d').date()
        label = f"{d.strftime('%a')} {d.strftime('%b')} {d.day}"
    except (ValueError, TypeError):
        pass
    if _RSVP_IMPERATIVE_LEAD.match(_normalize_quotes(deadline_title or '')):
        return f'RSVP by {label}'
    return f'Due {label}: {deadline_title}'


def consolidate_event_deadline_twins(db, user_id):
    """Fold parser double-emissions of ONE dated action — the June-11 founder
    preview showed the same Camp Ramaquois RSVP twice: as a dated event
    ('RSVP for Preview Day on June 14th using the Preview Day link...',
    SUN JUN 14 · 10:45 AM) AND as a deadline to-do ('DUE SUN JUN 14 — RSVP
    for Camp Ramaquois Preview Day on June 14th'), same source email.
    `_kind_compatible` rightly blocks event<->deadline attach, so without
    this pass the pair lives forever as two rows.

    Post-resolution over the ACTIVE store (alongside
    consolidate_honoree_items): when a kind='deadline' item and a kind='dated'
    item share a source email AND a calendar date, with containment title
    overlap >= TITLE_OVERLAP_MIN (Jaccard misses the real pair at 5/13 — the
    event's extra detail tokens dilute the union; containment scores it 5/7),
    the DEADLINE folds into the dated event:

      * the deadline becomes a facet derived from its date ('RSVP by Sun
        Jun 14'), provenance kept via a 'nest' obs link;
      * the deadline's own facets and kids ride along (never lost);
      * the deadline item gets status='dismissed',
        status_reason='folded_into:<event_id>' — recoverable, never deleted.

    Guards: reconcile_guard.distinctive_conflict (clock times stripped) and
    same-kid-or-one-side-none. Idempotent on the active set; returns the
    number of deadlines folded."""
    folds = 0
    try:
        items = db.get_radar_items_for_user(user_id, status='active')
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(user_id)}
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] deadline-fold read failed: {e}")
        return 0

    by_day = {}
    for it in items:
        d = _day(it.get('date'))
        if d and it.get('kind') in ('dated', 'deadline'):
            by_day.setdefault(d, []).append(it)

    for d, day_items in by_day.items():
        dated = [it for it in day_items if it.get('kind') == 'dated']
        deadlines = [it for it in day_items if it.get('kind') == 'deadline']
        if not dated or not deadlines:
            continue
        prov = {it['item_id']: _item_provenance(db, it, obs_by_id)
                for it in day_items}
        for dl in deadlines:
            if dl.get('status') != 'active':
                continue
            dl_title = dl.get('title') or ''
            dl_srcs = prov[dl['item_id']][0]
            best = None
            for ev in dated:
                if ev.get('status') != 'active':
                    continue
                if not (dl_srcs & prov[ev['item_id']][0]):
                    continue
                if not _kid_sets_compatible(ev.get('kids'), dl.get('kids')):
                    continue
                score = _todo_containment(ev.get('title') or '', dl_title)
                if score < TITLE_OVERLAP_MIN:
                    continue
                if distinctive_conflict(
                        strip_clock_times(ev.get('title') or ''),
                        strip_clock_times(dl_title)):
                    print(f"[radar-resolver] deadline fold guard blocked "
                          f"{dl_title[:60]!r} vs {(ev.get('title') or '')[:60]!r}")
                    continue
                if best is None or score > best[0]:
                    best = (score, ev)
            if best is None:
                continue
            _, parent = best

            facets = list(parent.get('facets') or [])
            existing = {_norm(f.get('text')) for f in facets
                        if isinstance(f, dict)}
            dl_obs = prov[dl['item_id']][1]
            text = _deadline_facet_text(dl_title, dl.get('date'))
            if _norm(text) not in existing:
                facets.append({'text': text, 'obs_id': dl_obs})
                existing.add(_norm(text))
                if dl_obs:
                    _link(db, dl_obs, parent['item_id'], 'nest', 1.0,
                          'deterministic', None)
            # The deadline's own facets ride along — visible text never lost.
            for f in (dl.get('facets') or []):
                if not isinstance(f, dict):
                    continue
                f_text = (f.get('text') or '').strip()
                if f_text and _norm(f_text) not in existing:
                    facets.append({'text': f_text, 'obs_id': f.get('obs_id')})
                    existing.add(_norm(f_text))

            updates = {'facets': facets}
            kids = list(parent.get('kids') or [])
            kid_seen = {k.lower() for k in kids}
            for k in (dl.get('kids') or []):
                if (k and k.lower() not in kid_seen
                        and k.lower() not in ('family', 'unknown', 'both')):
                    kids.append(k)
                    kid_seen.add(k.lower())
            if kids != list(parent.get('kids') or []):
                updates['kids'] = kids
            try:
                db.update_radar_item_fields(parent['item_id'], **updates)
                parent.update(updates)
                db.update_radar_item_status(
                    dl['item_id'], 'dismissed',
                    reason=f"folded_into:{parent['item_id']}")
                dl['status'] = 'dismissed'
            except Exception as e:          # noqa: BLE001
                print(f"[radar-resolver] deadline fold update failed for "
                      f"{dl['item_id']}: {e}")
                continue
            folds += 1
            print(f"[radar-resolver] folded deadline {dl_title[:60]!r} into "
                  f"{(parent.get('title') or '')[:60]!r} (date={d})")
    return folds


# --- same-source same-day consolidation (defect 4 new engine, 2026-06-11) ----

def consolidate_same_source_items(db, user_id, today):
    """ONE email about one thing yields ONE radar item — even when honoree
    keys are absent everywhere.

    The 2026-06-11 10 PM founder preview still showed party leftovers as
    loose Today rows next to the consolidated party: "Event at The Dalton
    School - PE Center, 200 E 87th St" (kid-less AND desc-less, so the
    honoree fold can't see it at all), "Note: siblings cannot be
    accommodated...", and the drop-off DUE. consolidate_honoree_items only
    folds rows it can key (or whose description names the honoree).

    This pass buckets ACTIVE items by (source email, calendar day) — read
    off the obs links, same provenance idiom as the honoree pass — and runs
    each bucket through the SHARED one-thing classifier
    (logistics_grouping.classify_same_source_bucket — never forked, the
    same test the production render uses):

      * ONE-THING bucket -> merge into the classifier's anchor: each
        absorbed item's FULL title becomes a facet (dedup on normalized
        text), its own facets and kids ride along, provenance kept via a
        'nest' obs link; absorbed items get status='dismissed',
        status_reason='folded_into:<anchor>' — recoverable, never deleted;
        a generic anchor title promotes via promoted_party_title when its
        description names the party.
      * DISTINCT-EVENTS pile -> left ALONE (the brief's source banner is
        the display answer; consolidation must never collapse distinct
        things — founder invariant 6).

    Guards: reconcile_guard.distinctive_conflict (clock times stripped,
    one-sided-honoree rule for keyless members) between the anchor and
    every member; _kid_sets_compatible (two different kids' items never
    fold); honoree window vs `today`; same source email AND same day only.
    Runs AFTER the honoree + deadline-twin folds so their work is never
    redone. Idempotent: a second run finds single-item buckets and changes
    nothing. Returns (folds, absorbed)."""
    folds = absorbed = 0
    try:
        from logistics_grouping import classify_same_source_bucket
        items = db.get_radar_items_for_user(user_id, status='active')
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(user_id)}
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] source consolidation read failed: {e}")
        return 0, 0

    buckets = {}
    order = []
    prov = {}
    for it in items:
        d = _day(it.get('date'))
        if not d or not _honoree_window_ok(d, today):
            continue
        srcs, latest_obs = _item_provenance(db, it, obs_by_id)
        if not srcs:
            continue
        prov[it['item_id']] = (srcs, latest_obs)
        for s_id in srcs:
            key = (str(s_id), d)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(it)

    for key in order:
        src, d = key
        live, seen_ids = [], set()
        for it in buckets[key]:
            if it.get('status') != 'active' or it['item_id'] in seen_ids:
                continue
            seen_ids.add(it['item_id'])
            live.append(it)
        # A PILE (>= 3 live rows) is required. At exactly two rows the
        # one-thing call is genuinely ambiguous — the existing deadline-twin
        # contract ("Return the signed permission slip packet" never folds
        # into "Spring concert" on low overlap) stays authoritative for
        # pairs; this pass exists for the multi-row scatter.
        if len(live) < 3:
            continue
        cls = classify_same_source_bucket([
            {'text': it.get('title') or '',
             'clock': str(it.get('time') or '').strip(),
             'kind': 'event' if it.get('kind') == 'dated' else 'action'}
            for it in live])
        if not cls.get('one_thing'):
            continue                        # distinct things — never collapse
        _a_idx = cls.get('anchor')
        if not isinstance(_a_idx, int) or not (0 <= _a_idx < len(live)):
            continue                        # no valid anchor — never invert
        anchor = live[_a_idx]
        p_title = anchor.get('title') or ''
        p_desc = anchor.get('description') or ''
        p_identity = _identity(p_title, p_desc)

        facets = list(anchor.get('facets') or [])
        existing = {_norm(f.get('text')) for f in facets
                    if isinstance(f, dict)}
        kids = list(anchor.get('kids') or [])
        kid_seen = {k.lower() for k in kids}
        merged = 0
        for it in live:
            if it is anchor or it.get('status') != 'active':
                continue
            m_title = it.get('title') or ''
            if not _kid_sets_compatible(anchor.get('kids'), it.get('kids')):
                continue                    # two kids' items never fold
            if _honoree_member_blocked(p_identity, m_title,
                                       bool(event_key(m_title))):
                print(f"[radar-resolver] source fold guard blocked "
                      f"{m_title[:60]!r} vs {p_identity!r}")
                continue
            m_obs = prov.get(it['item_id'], (set(), None))[1]
            text = m_title.strip()
            if text and _norm(text) not in existing:
                facets.append({'text': text, 'obs_id': m_obs})
                existing.add(_norm(text))
                if m_obs:
                    _link(db, m_obs, anchor['item_id'], 'nest', 1.0,
                          'deterministic', None)
            # The member's own facets ride along — visible text never lost.
            for f in (it.get('facets') or []):
                if not isinstance(f, dict):
                    continue
                f_text = (f.get('text') or '').strip()
                if f_text and _norm(f_text) not in existing:
                    facets.append({'text': f_text, 'obs_id': f.get('obs_id')})
                    existing.add(_norm(f_text))
            for k in (it.get('kids') or []):
                if (k and k.lower() not in kid_seen
                        and k.lower() not in ('family', 'unknown', 'both')):
                    kids.append(k)
                    kid_seen.add(k.lower())
            try:
                db.update_radar_item_status(
                    it['item_id'], 'dismissed',
                    reason=f"folded_into:{anchor['item_id']}")
                it['status'] = 'dismissed'
            except Exception as e:          # noqa: BLE001
                print(f"[radar-resolver] source fold dismiss failed for "
                      f"{it['item_id']}: {e}")
                continue
            merged += 1
        if not merged:
            continue
        updates = {'facets': facets}
        if kids != list(anchor.get('kids') or []):
            updates['kids'] = kids
        if is_generic_event_title(p_title):
            promoted = promoted_party_title(p_desc)
            if promoted:
                updates['title'] = promoted
        try:
            db.update_radar_item_fields(anchor['item_id'], **updates)
            anchor.update(updates)
        except Exception as e:              # noqa: BLE001
            print(f"[radar-resolver] source fold update failed for "
                  f"{anchor['item_id']}: {e}")
        folds += 1
        absorbed += merged
        print(f"[radar-resolver] source-folded {merged} item(s) under "
              f"{(anchor.get('title') or '')[:60]!r} (src={src[:24]!r} "
              f"date={d})")
    return folds, absorbed


# --- status sync -------------------------------------------------------------

def _legacy_retired(db, user_id, obs, cache):
    """True/False when the observation maps to legacy rows and they are all/not
    all retired (dismissed/hidden/done); None when it cannot be mapped (no
    source id, no rows, no title match) — i.e. doubt."""
    if not isinstance(obs, dict):
        return None
    sid = obs.get('source_email_id')
    if not sid:
        return None
    if sid not in cache:
        try:
            cache[sid] = db.get_legacy_rows_for_source_email(user_id, sid)
        except Exception as e:              # noqa: BLE001
            print(f"[radar-resolver] legacy lookup failed for {sid}: {e}")
            cache[sid] = []
    rows = cache[sid]
    extracted = obs.get('extracted') or {}
    title = None
    if isinstance(extracted, dict):
        for k in ('title', 'task', 'change', 'item'):
            v = extracted.get(k)
            if v and str(v).strip():
                title = _norm(str(v))
                break
    if not title:
        return None
    matches = [r for r in rows if _norm(r.get('title')) == title]
    if not matches:
        return None
    return all(bool(r.get('retired')) for r in matches)


def sync_status_from_legacy(db, user_id):
    """Mirror the user's verbs on the OLD digest onto radar items: an active
    radar item whose linked observations ALL map to legacy rows that are now
    dismissed/hidden/done gets status='dismissed' (reason 'legacy_sync').
    Conservative by design: an unmappable observation (no source id, no legacy
    row, no title match) keeps the item active — never hide on a guess.
    Returns the number of items dismissed."""
    synced = 0
    try:
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(user_id)}
        items = db.get_radar_items_for_user(user_id, status='active')
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-resolver] status sync read failed: {e}")
        return 0
    cache = {}
    for item in items:
        try:
            # Nest links are facets (brings/logistics riding on the item) —
            # they map to no legacy row of their own and must not veto the
            # all-retired verdict for the item they decorate.
            links = [l for l in db.get_obs_links_for_item(item['item_id'])
                     if (l.get('decision') or '') != 'nest']
            if not links:
                continue
            verdicts = [
                _legacy_retired(db, user_id, obs_by_id.get(l.get('obs_id')),
                                cache)
                for l in links
            ]
            if verdicts and all(v is True for v in verdicts):
                db.update_radar_item_status(item['item_id'], 'dismissed',
                                            reason='legacy_sync')
                synced += 1
        except Exception as e:              # noqa: BLE001
            print(f"[radar-resolver] status sync failed for "
                  f"{item.get('item_id')}: {e}")
            continue
    return synced


# --- shared post-resolution passes --------------------------------------------

def _post_resolution_passes(db, user_id, today, summary):
    """The shared tail of every resolve entry point: legacy status sync, then
    honoree / deadline-twin / same-source consolidations over the ACTIVE
    store. Each pass is independently fail-open into summary['errors']."""
    try:
        summary['status_synced'] = sync_status_from_legacy(db, user_id)
    except Exception as e:                  # noqa: BLE001
        summary['errors'] += 1
        print(f"[radar-resolver] status sync pass failed: {e}")
    # R4 fix 1 (2026-06-11): same-date honoree consolidation over the
    # final active store — five Benny's-party rows become one parent with
    # facets. Runs AFTER status sync so legacy-dismissed rows never fold.
    try:
        folds, absorbed = consolidate_honoree_items(db, user_id, today)
        summary['honoree_folds'] = folds
        summary['honoree_absorbed'] = absorbed
    except Exception as e:                  # noqa: BLE001
        summary['errors'] += 1
        print(f"[radar-resolver] honoree consolidation failed: {e}")
    # Defect A fix (2026-06-11): parser double-emission of one RSVP as a
    # dated event AND a deadline to-do (same source email, same date)
    # folds to one row — the deadline becomes a 'RSVP by Sun Jun 14'
    # facet on the event. Runs after the honoree pass so already-absorbed
    # rows never fold twice.
    try:
        summary['deadline_folds'] = \
            consolidate_event_deadline_twins(db, user_id)
    except Exception as e:                  # noqa: BLE001
        summary['errors'] += 1
        print(f"[radar-resolver] deadline-twin consolidation failed: {e}")
    # Defect 4, new engine (2026-06-11): same-source same-day one-thing
    # buckets merge into their anchor even when honoree keys are absent
    # (the desc-less Dalton venue row + siblings note + drop-off DUE).
    # Runs LAST so the honoree + deadline folds take precedence.
    try:
        s_folds, s_absorbed = consolidate_same_source_items(
            db, user_id, today)
        summary['source_folds'] = s_folds
        summary['source_absorbed'] = s_absorbed
    except Exception as e:                  # noqa: BLE001
        summary['errors'] += 1
        print(f"[radar-resolver] source consolidation failed: {e}")


# --- extracted-thing resolution (extract-powered pipeline, 2026-06-12) --------

def _facet_day_label(day):
    """'Sun Jun 14' from 'YYYY-MM-DD'; falls back to the raw value."""
    try:
        d = datetime.strptime(str(day).strip()[:10], '%Y-%m-%d').date()
        return f"{d.strftime('%a')} {d.strftime('%b')} {d.day}"
    except (ValueError, TypeError):
        return str(day)


def _thing_view(thing, doc):
    """A radar_extract thing -> the resolver's normalized view. dated things
    are event-shaped; deadline/dateless things are to-do-shaped. Multiple
    kids ride through kids_multi so _view_kid_names unions them."""
    title = str(thing.get('title') or '').strip()
    if not title:
        raise ValueError('no_title')
    kind = thing.get('kind')
    day = _day(thing.get('date'))
    if kind not in ('dated', 'deadline', 'dateless'):
        kind = 'dated' if day else 'dateless'
    if not day and kind in ('dated', 'deadline'):
        kind = 'dateless'
    kids = [str(k).strip() for k in (thing.get('kids') or [])
            if k and str(k).strip()]
    view = {
        'entity': 'event' if kind == 'dated' else 'todo',
        'title': title,
        'day': day,
        'time': (str(thing['time']).strip() if thing.get('time') else None),
        'kid': kids[0] if kids else None,
        'category': None,
        'kind': kind,
        'description': None,
        'source_id': (str(doc.get('id')) if doc.get('id') else None),
        'subject': doc.get('subject') or '',
        'source_date': (_normalize_source_date(doc.get('date'))
                        if doc.get('date') else None),
        'spans': thing.get('span'),
        'end_date': _day(thing.get('end_date')),
        'org': (str(thing.get('org')).strip() if thing.get('org') else None),
    }
    if len(kids) >= 2:
        view['kids_multi'] = kids
    return view


def _thing_facet_texts(thing):
    """The facets a thing carries AT CREATION: its location ('At <loc>'),
    every details[] text, and the RSVP property ('RSVP by Sun Jun 14' when
    dated, 'RSVP' when merely required). Never the thing's own title."""
    facets = []
    loc = (str(thing.get('location') or '')).strip()
    if loc:
        facets.append(f'At {loc}')
    for d in (thing.get('details') or []):
        if isinstance(d, dict):
            text = str(d.get('text') or '').strip()
        else:
            text = str(d or '').strip()
        if text:
            facets.append(text)
    rsvp = thing.get('rsvp')
    if isinstance(rsvp, dict):
        by = _day(rsvp.get('by'))
        if by:
            facets.append(f'RSVP by {_facet_day_label(by)}')
        elif rsvp.get('required'):
            facets.append('RSVP')
    return facets


def _critic_enabled():
    """The critic gate. ON by default for the extract-powered path (founder-
    only today); env flag RADAR_CRITIC_ENABLED is a cheap kill switch read at
    call time (a Render flip takes effect on the next run, no redeploy)."""
    v = os.environ.get('RADAR_CRITIC_ENABLED')
    if v is None:
        return True
    return v.strip().lower() in ('1', 'true', 'yes', 'on')


def _dateless_calendar_only_enabled():
    """The calendar-only dateless-settle gate (Stage 1a). ON by default for the
    extract path; env RADAR_DATELESS_CALENDAR_ONLY is the kill switch, read at
    call time so a Render flip rolls back to the old 'On your plate' behavior on
    the next run with no redeploy."""
    v = os.environ.get('RADAR_DATELESS_CALENDAR_ONLY')
    if v is None:
        return True
    return v.strip().lower() in ('1', 'true', 'yes', 'on')


def _multikid_merge_enabled():
    """The multi-kid merge gate (Invariant #7). ON by default; env
    RADAR_MULTIKID_MERGE is the kill switch, read at call time."""
    v = os.environ.get('RADAR_MULTIKID_MERGE')
    if v is None:
        return True
    return v.strip().lower() in ('1', 'true', 'yes', 'on')


def _store_critic_rejected(db, user_id, thing, doc, reason, summary):
    """A critic-rejected thing is stored DISMISSED (recoverable + inspectable),
    consistent with _resolve_calendar_boilerplate / _resolve_legal_boilerplate
    — never silently dropped, never deleted. status_reason carries the verdict
    reason. Writes the immutable observation first (provenance), then the
    dismissed item."""
    try:
        view = _thing_view(thing, doc or {})
    except Exception:                       # noqa: BLE001 — bad thing, count it
        summary['errors'] += 1
        return
    obs_id = _write_observation(db, user_id, thing, view, summary,
                                doc_ref='extract')
    item = _new_item(db, user_id, obs_id, view, [], summary)
    sr = reason if str(reason).startswith(('critic_', 'legal_', 'festival')) \
        else f'critic_drop:{reason}'
    try:
        db.update_radar_item_status(item['item_id'], 'dismissed', reason=sr)
        item['status'] = 'dismissed'
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-resolver] critic-reject dismiss failed for "
              f"{item['item_id']}: {e}")


def resolve_things(db, user_id, user_email, extracted_docs, today,
                   llm_call=None, critic_llm_call=None):
    """Resolve radar_extract output into the radar store — the extract-
    powered pipeline's ONLY write path (read -> resolve -> render; the old
    parser's stored fragments never feed the radar for extract-powered
    accounts).

    ``extracted_docs``: list of (doc, things) pairs, where doc is the source
    email dict ({id, sender, subject, date, body}) and things is
    radar_extract.extract_document(...)['things'].

    Per thing: one immutable observation (doc_ref='extract'), then the SAME
    deterministic-attach -> guard -> LLM-fallback -> new-item path as
    resolve_run — daily re-extraction of an unchanged thing ATTACHES (title/
    date/kid identity), never duplicates. details[]/rsvp/location become
    facets at creation (deduped on normalized text, so re-runs are stable).
    A thing whose entire title is calendar boilerplate nests or is dismissed
    recoverably (_resolve_calendar_boilerplate). Ends with the shared
    post-resolution passes. Defensive: a bad thing increments errors, never
    kills the run. Returns a summary dict.

    UPSTREAM CRITIC (RADAR_CRITIC_ENABLED, default ON): before things become
    observations, each document's things run through radar_critic.review_things
    — deterministic family_filters floor, then one batched AI call per doc.
    DROP-verdict things are stored DISMISSED (status_reason='critic_drop:...'
    / 'legal_boilerplate' / 'festival' — recoverable + inspectable, never
    deleted); DEMOTE-verdict (or ungrounded-date) things are resolved dateless.
    Fail-open: a critic failure KEEPs everything (it reduces load, never blocks
    extraction). ``critic_llm_call`` is injected (hermetic tests); when None
    and the gate is on, the production client builder is used."""
    summary = {'observations': 0, 'items_created': 0, 'items_attached': 0,
               'facets_added': 0, 'facet_rejects': 0, 'llm_used': 0,
               'guard_blocks': 0, 'status_synced': 0,
               'honoree_folds': 0, 'honoree_absorbed': 0,
               'deadline_folds': 0, 'errors': 0,
               'dateless_nested': 0, 'dateless_dropped': 0,
               'multikid_merges': 0, 'multikid_absorbed': 0,
               'docs': 0, 'things': 0,
               'critic_dropped': 0, 'critic_demoted': 0,
               'critic_kept': 0, 'critic_errors': 0,
               'status': 'ok', 'user_email': user_email or '',
               'today': str(today or '')}
    critic_on = _critic_enabled()
    if critic_on and critic_llm_call is None:
        try:
            from radar_critic import build_critic_llm_call
            critic_llm_call = build_critic_llm_call()
        except Exception as e:              # noqa: BLE001 — floor-only
            print(f"[radar-resolver] critic llm unavailable "
                  f"(floor only): {e}")
            critic_llm_call = None
    roster = _extract_critic_roster(db, user_id) if critic_on else []
    try:
        active = db.get_radar_items_for_user(user_id, status='active')
        for item in active:
            if item.get('kids') is None:
                item['kids'] = []
            if item.get('facets') is None:
                item['facets'] = []
        for doc, things in (extracted_docs or []):
            summary['docs'] += 1
            things = list(things or [])
            # 1. Upstream critic: deterministic floor + one batched AI verdict
            #    per doc. Survivors (possibly date-demoted) go on to resolve;
            #    rejected things are stored dismissed (recoverable).
            rejected_pairs = []
            if critic_on:
                try:
                    from radar_critic import review_things
                    rev = review_things(things, doc or {}, roster,
                                        llm_call=critic_llm_call, today=today)
                    things = rev.get('kept') or []
                    reasons = rev.get('reasons') or {}
                    for rt in (rev.get('rejected') or []):
                        rejected_pairs.append(
                            (rt, reasons.get(id(rt), 'critic_drop')))
                    summary['critic_dropped'] += len(rev.get('rejected') or [])
                    summary['critic_errors'] += int(rev.get('errors') or 0)
                    summary['critic_demoted'] += sum(
                        1 for t in things
                        if str(reasons.get(id(t), '')).startswith(
                            'critic_demote'))
                    summary['critic_kept'] += len(things)
                except Exception as e:      # noqa: BLE001 — fail-open: keep all
                    summary['critic_errors'] += 1
                    print(f"[radar-resolver] critic pass failed (keeping "
                          f"all): {e}")
            for rt, reason in rejected_pairs:
                try:
                    _store_critic_rejected(db, user_id, rt, doc, reason,
                                           summary)
                except Exception as e:      # noqa: BLE001
                    summary['errors'] += 1
                    print(f"[radar-resolver] critic-reject store failed: {e}")
            for thing in things:
                try:
                    view = _thing_view(thing, doc or {})
                    summary['things'] += 1
                    obs_id = _write_observation(db, user_id, thing, view,
                                                summary, doc_ref='extract')
                    item = _resolve_observation(db, user_id, obs_id, view,
                                                active, summary, llm_call,
                                                today)
                    if item is not None:
                        for text in _thing_facet_texts(thing):
                            _add_facet(db, item, obs_id, text, summary)
                except Exception as e:      # noqa: BLE001
                    summary['errors'] += 1
                    print(f"[radar-resolver] thing failed: {e}")
        _post_resolution_passes(db, user_id, today, summary)
        # Multi-kid merge (Invariant #7, 2026-06-21): collapse same-day,
        # same-org events that differ only by kid (+ the program-general row)
        # into one event with the union of kids. Runs BEFORE the dateless settle
        # so shared context nests onto the ONE merged event, not split across
        # per-kid rows. Default-on; kill switch RADAR_MULTIKID_MERGE.
        _merge_multikid_events(db, user_id, today, summary)
        # Calendar-only settle (Stage 1a, 2026-06-21): once the full covering
        # set of events exists (post-consolidation + merge), nest every
        # remaining standalone dateless item under its event (org + compatible
        # kid, unique) or drop it recoverably. Extract-path only; default-on with
        # a Render kill switch (RADAR_DATELESS_CALENDAR_ONLY) for instant rollback.
        if _dateless_calendar_only_enabled():
            _resolve_dateless_pile(db, user_id, today, summary)
    except Exception as e:                  # noqa: BLE001
        summary['status'] = 'error'
        summary['error'] = str(e)
        print(f"[radar-resolver] resolve_things failed: {e}")
    return summary


# --- public entry ------------------------------------------------------------

def resolve_run(db, user_id, user_email, parsed_data, today, llm_call=None,
                doc_ref='body'):
    """Resolve one finished digest run's parsed_data into the radar store.

    Runs AFTER the existing pipeline (post event_consolidation + Tier B), so
    within-run grouping is done; this pass handles CROSS-RUN identity only.
    ``llm_call(compact) -> dict|json-str`` is optional and injected (no
    anthropic import here); when None, ambiguous leftovers become new items.

    ``doc_ref`` stamps every observation written by this run: 'body' for a
    fresh parse, 'store' when the caller is re-ingesting the durable store
    (coming_up / open action items) — Failure-1 fix, 2026-06-10.

    Defensive throughout: a bad item increments ``errors`` and never kills the
    run. Returns a summary dict.
    """
    summary = {'observations': 0, 'items_created': 0, 'items_attached': 0,
               'facets_added': 0, 'facet_rejects': 0, 'llm_used': 0,
               'guard_blocks': 0, 'status_synced': 0,
               'honoree_folds': 0, 'honoree_absorbed': 0,
               'deadline_folds': 0, 'errors': 0,
               'status': 'ok', 'user_email': user_email or '',
               'today': str(today or '')}
    try:
        active = db.get_radar_items_for_user(user_id, status='active')
        for item in active:
            if item.get('kids') is None:
                item['kids'] = []
            if item.get('facets') is None:
                item['facets'] = []
        pd = parsed_data if isinstance(parsed_data, dict) else {}
        roster = _load_kid_roster(db, user_id)
        for source_key, entity, title_keys, date_keys in _SOURCES:
            entries = pd.get(source_key)
            if not isinstance(entries, (list, tuple)):
                continue
            for entry in entries:
                try:
                    _process_entry(db, user_id, source_key, entity, title_keys,
                                   date_keys, entry, active, summary, llm_call,
                                   today, doc_ref, roster=roster)
                except Exception as e:      # noqa: BLE001
                    summary['errors'] += 1
                    print(f"[radar-resolver] entry failed in {source_key}: {e}")
        _post_resolution_passes(db, user_id, today, summary)
    except Exception as e:                  # noqa: BLE001
        summary['status'] = 'error'
        summary['error'] = str(e)
        print(f"[radar-resolver] resolve_run failed: {e}")
    return summary
