"""Phase-in GROUP SCOPING — September fall-readiness, phase-in class defect 1.

THE SPECIMEN (real founder email, 2026-07-16, mcremin@ecfs.org "Pre-K Group A
Transition 2026 Schedule"): the body states "Your child is in *GROUP A.*" and
the attached PDF carries the day-by-day transition grid for BOTH groups.
Production extracted the grid well — but emitted "Pre-K Transition – Lunch for
Group B only" for this GROUP A family. A row scoped to a group the family is
not in is a WRONG item (founder's rule: wrong item worse than missing item).

WHAT THIS MODULE DOES (flag PHASE_IN_GROUP_SCOPE, default OFF, read at call
time — user_config.env_flag idiom):

  For each source email whose BODY unambiguously assigns THIS family a group
  ("Your child is in GROUP A"), every extracted event/action from that email
  whose text is scoped EXCLUSIVELY to other group(s) is HIDDEN — recoverably
  (hidden_reason + _filter_reason = 'other_group'): the row lands in the
  digest's "we hid these" footer with an Add-back link, never a silent
  delete (house rule: removal must be recoverable).

  DELIBERATELY NO REFRAME. An earlier draft rewrote "Lunch for Group B only"
  into "No lunch for Group A"; principal review reproduced in-domain inputs
  where the blind "No "-prefix inverted meaning ("No lunch for Group B only"
  -> "No no lunch for Group A" — Group A actually HAS lunch that day). A
  generated sentence is the wrong-item class; hide-with-reason is the safe
  default and the parent can recover the original row from the footer.

  Rows naming the family's group, several groups including ours, the whole
  group, or no group at all are NEVER touched. No family group detected, or
  two conflicting assignments in one body -> the pass does nothing (fail-open).

Scope: events + action_items only. schedule_changes are deliberately exempt —
closures/no-school days apply to everyone and must never be group-filtered.

The helpers here (mentioned_groups, series_stem) are also the ONE
implementation used by claude_parser._dedupe_events' phase-in day collapse
(defect 2) and september_class_audit's phase-in demand scorer (defect 3), so
the three layers cannot drift apart on what "a group mention" means.

Fully fail-open: any error keeps the item, never raises into the pipeline.
"""

import re

# Single-token group labels we recognize. Letters A-H covers school cohorts
# without swallowing prose ("group i" / "group x" are left alone on purpose);
# digits 1-9 cover "Group 1/2" schemes.
_GROUP_TOKEN = r'[a-h1-9]'

# "Group A", "Groups A & B", "Group A and B", "group A/B", "Groups A, B"
_GROUP_PHRASE_RE = re.compile(
    r'\bgroups?\s+(' + _GROUP_TOKEN +
    r'(?:\s*(?:&|\+|/|,|and)\s*' + _GROUP_TOKEN + r')*)\b',
    re.IGNORECASE)

# Whole-population markers — a row carrying one applies to OUR group too.
_ALL_MARKERS_RE = re.compile(
    r'\b(?:whole\s+group|all\s+groups|everyone|for\s+all|all\s+(?:students'
    r'|children|kids|families|campers))\b',
    re.IGNORECASE)

# Family-group assignment in the email body. Precision-first: the sentence
# must speak about YOUR child/student/son/daughter and place them IN a group.
_FAMILY_GROUP_RES = (
    re.compile(
        r"\byour\s+(?:child|student|son|daughter)(?:'s)?"
        r"[^.!?\n]{0,60}?\b(?:in|to)\b[^.!?\n]{0,30}?"
        r'\bgroup[:\s]+(' + _GROUP_TOKEN + r')\b',
        re.IGNORECASE),
    re.compile(
        r"\byour\s+(?:child|student|son|daughter)(?:'s)?"
        r"[^.!?\n]{0,60}?\bgroup\s+assignment\s+is[:\s]+("
        + _GROUP_TOKEN + r')\b',
        re.IGNORECASE),
)


def group_scope_enabled() -> bool:
    """PHASE_IN_GROUP_SCOPE — default OFF, read at call time so a Render env
    flip takes effect on the next parse, no redeploy. OFF = byte-identical."""
    from user_config import env_flag
    return env_flag('PHASE_IN_GROUP_SCOPE', default_on=False)


def _clean_body(body: str) -> str:
    """Markdown/emphasis noise out of the way: 'in *GROUP A.*' -> 'in GROUP A.'"""
    b = (body or '').replace('*', ' ').replace('_', ' ')
    return re.sub(r'[ \t]+', ' ', b)


def detect_family_group(body: str):
    """The single group letter/digit the body assigns THIS family, or None.

    None when: no assignment sentence, or two sentences assign DIFFERENT
    groups (ambiguous — e.g. a forwarded thread with both kids' letters).
    Uppercase normalized ('a' -> 'A')."""
    try:
        b = _clean_body(body)
        found = set()
        for rx in _FAMILY_GROUP_RES:
            for m in rx.finditer(b):
                found.add(m.group(1).upper())
        if len(found) == 1:
            return found.pop()
        return None
    except Exception:
        return None


# Medical contexts where "group A" is a pathogen/blood label, not a cohort:
# "Group A strep" (school health notices mention it) and "blood group A".
_MED_BEFORE_RE = re.compile(r'(?:\bblood|\btype)\s*$', re.IGNORECASE)
_MED_AFTER_RE = re.compile(r'^\s*(?:strep|streptococc)', re.IGNORECASE)


def mentioned_groups(text: str):
    """(set of uppercase group tokens mentioned, has_all_marker bool).

    'Group A & B (shortened day)' -> ({'A','B'}, False)
    'Whole Group (8:45-11:00am)'  -> (set(), True)
    'Lunch for everyone'          -> (set(), True)
    'Picture Day'                 -> (set(), False)
    'Group A strep going around'  -> (set(), False)   # pathogen, not cohort
    """
    try:
        t = text or ''
        groups = set()
        for m in _GROUP_PHRASE_RE.finditer(t):
            if (_MED_BEFORE_RE.search(t[:m.start()])
                    or _MED_AFTER_RE.search(t[m.end():])):
                continue
            for tok in re.findall(r'\b(' + _GROUP_TOKEN + r')\b',
                                  m.group(1), re.IGNORECASE):
                groups.add(tok.upper())
        return groups, bool(_ALL_MARKERS_RE.search(t))
    except Exception:
        return set(), False


_PAREN_RE = re.compile(r'\([^)]*\)')
_TIME_RE = re.compile(
    r'\b\d{1,2}:\d{2}\s*(?:am|pm)?\b|\b\d{1,2}\s*(?:am|pm)\b', re.IGNORECASE)


def series_stem(title: str) -> str:
    """The series identity of a phase-in row title: parentheticals, group
    phrases, whole-group markers, and clock times stripped; punctuation
    folded. 'Pre-K Transition — Group A (8:45–10:00am)' -> 'pre k transition'.
    Used by the day-grid series detection in claude_parser._dedupe_events."""
    t = (title or '').lower()
    t = _PAREN_RE.sub(' ', t)
    t = _GROUP_PHRASE_RE.sub(' ', t)
    t = _ALL_MARKERS_RE.sub(' ', t)
    t = _TIME_RE.sub(' ', t)
    t = re.sub(r'[^\w\s]', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def _item_text(item) -> str:
    """The text a group mention can live in, per item kind."""
    return ' '.join(str(item.get(f) or '') for f in
                    ('title', 'task', 'change', 'item', 'description'))


# ---------------------------------------------------------------------------
# Day-grid series helpers (defect 2 — used by claude_parser._dedupe_events
# behind PHASE_IN_DAY_COLLAPSE, default OFF)
# ---------------------------------------------------------------------------

_STEM_STOPWORDS = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at',
                   'to', 'for', 'with', 'is'}


def _stems_similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    wa = set(a.split()) - _STEM_STOPWORDS
    wb = set(b.split()) - _STEM_STOPWORDS
    if not wa or not wb:
        return False
    shorter = min(len(wa), len(wb))
    return len(wa & wb) >= max(2, shorter * 0.6)


def detect_day_grid_series(events) -> int:
    """Find same-email DAY-GRID SERIES: >=3 events from ONE email whose
    series_stem()s are similar and whose dates span >=2 distinct days — the
    phase-in / staggered-start shape where one email legitimately mints many
    similar-titled rows across days. Stamps '_day_grid_series' (a transient
    underscore key, same idiom as _camp_tier_source) on every member so
    _dedupe_events can (a) ABSTAIN from cross-day merges inside the series —
    each day is a real row, deleting one is a silent omission — and
    (b) collapse same-day generic/specific twins group-aware. Returns the
    number of events stamped. Pure + fail-open."""
    from collections import defaultdict
    by_gid = defaultdict(list)
    for ev in (events or []):
        gid = ev.get('gmail_id') or ev.get('source_email_id') or ''
        if gid and isinstance(ev, dict):
            by_gid[gid].append(ev)
    stamped = 0
    for gid, evs in by_gid.items():
        if len(evs) < 3:
            continue
        stems = [series_stem(ev.get('title') or '') for ev in evs]
        n = len(evs)
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(n):
            for j in range(i + 1, n):
                if _stems_similar(stems[i], stems[j]):
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[max(ri, rj)] = min(ri, rj)
        clusters = defaultdict(list)
        for i in range(n):
            clusters[find(i)].append(i)
        for root, idxs in clusters.items():
            if len(idxs) < 3:
                continue
            days = {(evs[i].get('date') or '')[:10]
                    for i in idxs if (evs[i].get('date') or '')[:10]}
            if len(days) < 2:
                continue
            for i in idxs:
                evs[i]['_day_grid_series'] = f'{gid}:{root}'
                stamped += 1
    return stamped


def collapse_same_day_pair(a, b):
    """Two SAME-DAY rows of one day-grid series: return the merged row when
    one row's group scope COVERS the other's (whole-group/'A & B' covers
    'A'; a no-group row reads as whole-group), else None (disjoint groups —
    'Orange' vs 'Blue' — are two real rows and must both survive).

    The SPECIFIC row wins (named groups beat whole-group; fewer groups beat
    more; a clock time beats none; then longer title) and the generic row's
    parenthetical note ('shortened day, no lunch') folds into the survivor's
    description, so the family's one row per day carries the specific time
    PLUS the relevant generic fact. Never returns a row with less
    information than the specific input row."""
    da, db = (a.get('date') or '')[:10], (b.get('date') or '')[:10]
    if not da or da != db:
        return None
    ga, all_a = mentioned_groups(_item_text(a))
    gb, all_b = mentioned_groups(_item_text(b))
    a_is_all = all_a or not ga
    b_is_all = all_b or not gb
    if not a_is_all and not b_is_all and not (ga <= gb or gb <= ga):
        return None

    def _spec(ev, gs, is_all):
        text = str(ev.get('title') or '') + ' ' + str(ev.get('date') or '')
        return (0 if is_all else 1,
                -len(gs) if gs else 0,
                1 if _TIME_RE.search(text) else 0,
                len(ev.get('title') or ''))

    keep, fold = ((a, b) if _spec(a, ga, a_is_all) >= _spec(b, gb, b_is_all)
                  else (b, a))
    merged = dict(keep)
    chunks = re.findall(r'\(([^)]*)\)', str(fold.get('title') or ''))
    note = '; '.join(c.strip() for c in chunks if c.strip())
    if not note:
        # No parenthetical: fold the title's DISTINCT tail so it reads as a
        # note, not a second title — "Pre-K Transition – No lunch for
        # Group A" under a "Pre-K Transition — ..." row folds to
        # "No lunch for Group A".
        ft = str(fold.get('title') or '').strip()
        kt = str(keep.get('title') or '').strip()
        i = 0
        for a_ch, b_ch in zip(ft, kt):
            if a_ch != b_ch:
                break
            i += 1
        tail = ft[i:].lstrip(' -–—:;,.').strip()
        note = tail if len(tail) >= 4 else ft
    have = (str(merged.get('title') or '') + ' '
            + str(merged.get('description') or '')).lower()
    if note and note.lower() not in have:
        desc = str(merged.get('description') or '').strip()
        merged['description'] = ((desc.rstrip('.') + '. ') if desc else '') + note
    return merged


def apply_group_scope(all_results, emails):
    """The pass. Mutates all_results in place; returns {'hidden': n}.
    Never raises (fail-open per item)."""
    counts = {'hidden': 0}
    try:
        fam_by_gid = {}
        for em in (emails or []):
            gid = em.get('id')
            if not gid:
                continue
            fam = detect_family_group(em.get('body') or em.get('snippet') or '')
            if fam:
                fam_by_gid[gid] = fam
        if not fam_by_gid:
            return counts

        for key, dst in (('events', '_hidden_events'),
                         ('action_items', '_hidden_actions')):
            items = all_results.get(key)
            if not isinstance(items, list) or not items:
                continue
            kept = []
            hidden = []
            for it in items:
                try:
                    gid = it.get('gmail_id') or it.get('source_email_id') or ''
                    fam = fam_by_gid.get(gid)
                    if not fam:
                        kept.append(it)
                        continue
                    groups, has_all = mentioned_groups(_item_text(it))
                    if not groups or has_all or fam.upper() in groups:
                        kept.append(it)
                        continue
                    # Exclusively another group's row -> the Hidden footer.
                    hid = dict(it)
                    # hidden_reason: the in-memory key this module's callers
                    # and the camp-guard idiom read. _filter_reason: the key
                    # main.py's hidden-row persistence loop actually writes
                    # to the DB (mark_event_hidden / mark_action_hidden) —
                    # without it the row would persist as reason 'unknown'
                    # and no recurrence check could find it.
                    hid['hidden_reason'] = 'other_group'
                    hid['_filter_reason'] = 'other_group'
                    hidden.append(hid)
                    counts['hidden'] += 1
                except Exception:
                    kept.append(it)   # fail-open: any doubt keeps the item
            if hidden:
                all_results[key] = kept
                all_results.setdefault(dst, []).extend(hidden)
    except Exception as e:
        print(f'[group-scope] pass failed open: {e}')
    return counts
