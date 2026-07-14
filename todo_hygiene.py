"""To-do hygiene for the undated 'On your list' surface (founder-ordered
2026-07-12, items 7 + 9). Two rules, ONE env flag (TODO_HYGIENE_ENABLED,
default OFF), each a RECOVERABLE hide so a wrongly-hidden row still lives in the
family timeline:

  Item 7 — PAST-EVENT EXPIRY. An undated to-do whose moment has passed must
    leave the list. Two triggers:
      (a) its related_event_title matches a pending_events row for the user
          whose date is in the past, OR
      (b) the task text carries an unambiguous ABSOLUTE date that is >1 day
          past.
    Persisted rows -> db.mark_action_hidden(reason 'expired_moment'); in-memory
    rows just drop from the render list.

  Item 9 — EVENT-DERIVABLE FOLD. An undated prepare-for-X to-do ('pack/wear/
    bring themed outfit for Theme Day') whose X fuzzy-matches (>=50% token
    overlap) the title of >=1 FUTURE dated pending_event for the same user is
    folded (reason 'derivable_from_events') — its substance belongs on the
    event row. Conservative: the matched event title must look camp/school
    theme-ish (contains day|week|spirit|theme|dress) so a genuine standalone
    prep task ('pack Epipen for camp') is never folded.

Everything is deterministic + fully fail-open: any error leaves parsed_data
untouched and never raises into the digest pipeline. Gate default OFF =
byte-identical to today.
"""
import os
import re
from datetime import datetime, date

# Reuse the existing date grounding helpers so date parsing stays one idiom.
from date_provenance import _explicit_date_present  # noqa: F401 (kept for parity)


def _enabled() -> bool:
    """TODO_HYGIENE_ENABLED — default OFF, truthy idiom, read at CALL TIME so a
    Render env flip takes effect on the next digest with no redeploy. ONE flag
    gates all three founder-ordered rules (items 7, 8, 9); item 8 (admin-residue
    veto) lives in todo_promotion but is part of the same quiet-the-surface
    push. OFF = byte-identical to today."""
    try:
        from user_config import env_flag
        return env_flag('TODO_HYGIENE_ENABLED', default_on=False)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Date parsing — an ABSOLUTE date the parent could read off the task text.
# Deliberately narrow: only unambiguous forms, never a bare weekday or relative
# term (those can't be resolved without an anchor and risk a wrong expiry).
# ---------------------------------------------------------------------------
_MONTHS = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2, 'march': 3, 'mar': 3,
    'april': 4, 'apr': 4, 'may': 5, 'june': 6, 'jun': 6, 'july': 7, 'jul': 7,
    'august': 8, 'aug': 8, 'september': 9, 'sep': 9, 'sept': 9, 'october': 10,
    'oct': 10, 'november': 11, 'nov': 11, 'december': 12, 'dec': 12,
}
# 'June 7', 'Jun. 7th', 'July 19, 2026'
_MONTH_DAY_RE = re.compile(
    r'\b(' + '|'.join(_MONTHS.keys()) + r')\.?\s+'
    r'(\d{1,2})(?:st|nd|rd|th)?'
    r'(?:,?\s+(\d{4}))?\b',
    re.IGNORECASE,
)
# ISO 'YYYY-MM-DD'
_ISO_RE = re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b')
# Numeric 'M/D' or 'M/D/YYYY' (also '-' separators). Requires a slash/dash so a
# bare '7' never parses.
_NUMERIC_RE = re.compile(
    r'\b(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?\b')


def _absolute_dates_in_text(text, ref_year=None):
    """Return a list of date objects for every UNAMBIGUOUS absolute date in
    `text`. Year defaults to `ref_year` (the send year) when the source omits
    it. Empty on no match. Never raises."""
    out = []
    t = text or ''
    ry = ref_year or date.today().year
    try:
        for m in _MONTH_DAY_RE.finditer(t):
            mon = _MONTHS.get(m.group(1).lower())
            day = int(m.group(2))
            yr = int(m.group(3)) if m.group(3) else ry
            try:
                out.append(date(yr, mon, day))
            except ValueError:
                pass
        for m in _ISO_RE.finditer(t):
            try:
                out.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            except ValueError:
                pass
        for m in _NUMERIC_RE.finditer(t):
            mo, dy = int(m.group(1)), int(m.group(2))
            yr_raw = m.group(3)
            if yr_raw:
                yr = int(yr_raw)
                if yr < 100:
                    yr += 2000
            else:
                yr = ry
            if 1 <= mo <= 12 and 1 <= dy <= 31:
                try:
                    out.append(date(yr, mo, dy))
                except ValueError:
                    pass
    except Exception:
        return []
    return out


def _parse_iso(s):
    try:
        return datetime.strptime((s or '')[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def _today():
    try:
        return date.today()
    except Exception:
        return None


def _norm_tokens(s):
    """Lowercased alphanumeric tokens with stopwords dropped."""
    words = re.findall(r"[a-z0-9]+", (s or '').lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 1}


_STOPWORDS = {
    'a', 'an', 'the', 'for', 'to', 'of', 'and', 'or', 'on', 'in', 'at', 'by',
    'with', 'each', 'your', 'her', 'his', 'their', 'this', 'that', 'is', 'are',
    'be', 'day', 'days',  # 'day' is theme-word noise for the token-overlap test
}


# ---------------------------------------------------------------------------
# Pending-event lookups (read-only, fail-open to []).
# ---------------------------------------------------------------------------
def _all_pending_events(db, user_id):
    """Every pending_event for the user with a start_time, dismissed/hidden
    excluded. Read-only; returns [] on any error."""
    rows = []
    try:
        with db._connection() as conn:
            import sqlite3
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT event_id, title, start_time, child_name
                   FROM pending_events
                   WHERE user_id = ?
                     AND dismissed_at IS NULL
                     AND hidden_at IS NULL
                     AND start_time IS NOT NULL AND start_time != ''""",
                (user_id,))
            rows = [dict(r) for r in cur.fetchall()]
    except Exception as e:
        print(f"[todo-hygiene] pending-event lookup failed (non-fatal): {e}")
        return []
    return rows


# ---------------------------------------------------------------------------
# Item 7 — past-event expiry.
# ---------------------------------------------------------------------------
def _norm_title(s):
    return ' '.join(re.findall(r"[a-z0-9]+", (s or '').lower()))


def _row_is_past_moment(row, events, today):
    """True when this undated to-do's moment has passed. (a) a linked event
    (related_event_title) whose date is < today, OR (b) an unambiguous absolute
    date in the task text that is >1 day past."""
    # (a) related_event_title -> a dated pending_event in the past.
    rel = _norm_title(row.get('related_event_title'))
    if rel:
        for e in events:
            if _norm_title(e.get('title')) == rel:
                ed = _parse_iso(e.get('start_time'))
                if ed is not None and ed < today:
                    return True
    # (b) an unambiguous absolute date in the task text, >1 day past.
    task = row.get('task') or row.get('title') or ''
    for d in _absolute_dates_in_text(task, ref_year=today.year):
        if (today - d).days > 1:
            return True
    return False


def apply_past_event_expiry(db, user_id, rows):
    """Item 7. Given the in-memory undated to-do `rows` (list of action dicts),
    hide the ones whose moment has passed and return the survivors. Persisted
    rows (carrying item_id) are recoverably hidden via
    db.mark_action_hidden(reason 'expired_moment'); in-memory-only rows just
    drop. Fail-open: on any error returns `rows` unchanged. NOTE: gate is
    checked by the caller (apply_todo_hygiene / the render belt-and-suspenders),
    so this stays a pure primitive."""
    try:
        today = _today()
        if today is None or not rows:
            return rows
        events = _all_pending_events(db, user_id)
        survivors = []
        for r in rows:
            try:
                if _row_is_past_moment(r, events, today):
                    _recover_hide(db, user_id, r, 'expired_moment')
                    continue
            except Exception:
                pass  # a malformed row is kept, never dropped by error
            survivors.append(r)
        return survivors
    except Exception:
        return rows


# ---------------------------------------------------------------------------
# Item 9 — event-derivable fold.
# ---------------------------------------------------------------------------
_PREP_VERB_RE = re.compile(
    r'\b(?:prepare|pack|wear|bring|dress|send)\b', re.IGNORECASE)
# The matched EVENT must look camp/school theme-ish so a genuine standalone prep
# task is never folded.
_THEME_EVENT_RE = re.compile(
    r'\b(?:day|week|spirit|theme|dress)\b', re.IGNORECASE)


def _token_overlap(a_tokens, b_tokens):
    """Fraction of the SMALLER token set that is shared. 0 when either empty."""
    if not a_tokens or not b_tokens:
        return 0.0
    inter = len(a_tokens & b_tokens)
    return inter / float(min(len(a_tokens), len(b_tokens)))


def apply_event_derivable_fold(db, user_id, rows):
    """Item 9. Fold an undated prepare-for-X to-do whose X fuzzy-matches
    (>=50% token overlap) the title of >=1 FUTURE dated pending_event for the
    same user, PROVIDED that event title is camp/school theme-ish. Recoverable
    hide (reason 'derivable_from_events'). Returns survivors. Fail-open."""
    try:
        today = _today()
        if today is None or not rows:
            return rows
        events = _all_pending_events(db, user_id)
        # Only FUTURE (or today) dated theme-ish events are fold anchors.
        anchors = []
        for e in events:
            ed = _parse_iso(e.get('start_time'))
            if ed is None or ed < today:
                continue
            title = e.get('title') or ''
            if not _THEME_EVENT_RE.search(title):
                continue
            anchors.append((_norm_tokens(title), e))
        if not anchors:
            return rows
        survivors = []
        for r in rows:
            try:
                task = r.get('task') or r.get('title') or ''
                if _PREP_VERB_RE.search(task):
                    task_tokens = _norm_tokens(task)
                    folded = False
                    for ev_tokens, _e in anchors:
                        if _token_overlap(task_tokens, ev_tokens) >= 0.5:
                            _recover_hide(db, user_id, r, 'derivable_from_events')
                            folded = True
                            break
                    if folded:
                        continue
            except Exception:
                pass
            survivors.append(r)
        return survivors
    except Exception:
        return rows


# ---------------------------------------------------------------------------
# Undated near-duplicate collapse (render-time fold, item 1 of the 2026-07-14
# cleanup). Among a user's OPEN undated actionable to-dos, a near-duplicate
# pair ("Submit required camper forms for Future Stars Southampton" /
# "Complete required pre-camp forms for Future Stars", same kid, same task) is
# folded to the RICHEST twin. The suppressed twins are NOT deleted or hidden in
# the DB — they're dropped from the render list only (same philosophy as the
# event-derivable fold + the expiry render-filter's in-memory drop), so no data
# loss and the Done page still works.
#
# Grouping rule (reuses the repo's Stage-2 add_action_item idiom): same kid (or
# both unattributed), >=40% token overlap after stopword strip, AND a shared
# DISTINCTIVE token (a program/camp word, i.e. a non-generic token) so two
# unrelated tasks that happen to share only filler ('submit the form' /
# 'submit the payment') never collapse.
# ---------------------------------------------------------------------------

# Generic to-do verbs/nouns that carry no distinctiveness — a shared token must
# be OUTSIDE this set for two rows to be considered the same task. (Stopwords
# above are dropped before tokenizing; this is the second, task-vocabulary
# layer.) Conservative: only words that recur across unrelated to-dos.
_GENERIC_TODO_TOKENS = {
    'form', 'forms', 'required', 'complete', 'submit', 'fill', 'pre', 'camp',
    'camper', 'sign', 'signup', 'register', 'registration', 'pay', 'payment',
    'return', 'send', 'bring', 'update', 'new', 'account', 'portal', 'info',
    'information', 'please', 'need', 'needed', 'check', 'review', 'confirm',
    'week', 'weeks', 'child', 'kid', 'school',
}


def _kid_key(row):
    """Normalized kid attribution for a to-do row, or '' when unattributed.
    Rows loaded from action_items carry the kid in child_name; parsed rows in
    child. Family/unknown collapses to '' so two unattributed twins can group."""
    raw = (row.get('child') or row.get('child_name') or '').strip().lower()
    if raw in ('', 'family', 'unknown'):
        return ''
    return raw


def _richness(row):
    """Comparable richness of a to-do row — higher wins within a duplicate
    group. A deadline/context sentence and a longer meaningful title beat a
    bare one; newest breaks a tie (handled by the caller via row order)."""
    task = (row.get('task') or row.get('title') or '')
    has_deadline = 1 if (row.get('deadline') or '').strip() else 0
    has_context = 1 if (row.get('context') or row.get('detail')
                        or row.get('note') or '').strip() else 0
    return (has_deadline + has_context, len(_norm_tokens(task)), len(task))


def _created_at(row):
    """Sortable created_at; '' sorts oldest so the newest row wins a tie."""
    return (row.get('created_at') or '')


def _rows_are_near_dup(a, b):
    """True when two undated to-do rows are the SAME task: same kid (or both
    unattributed), >=40% token overlap of the smaller set, AND at least one
    shared DISTINCTIVE (non-generic) token. Deterministic; never raises."""
    try:
        if _kid_key(a) != _kid_key(b):
            return False
        ta = _norm_tokens(a.get('task') or a.get('title') or '')
        tb = _norm_tokens(b.get('task') or b.get('title') or '')
        if not ta or not tb:
            return False
        shared = ta & tb
        if not shared:
            return False
        if len(shared) < max(2, min(len(ta), len(tb)) * 0.4):
            return False
        # A shared token must be distinctive (a program/camp name), not just
        # generic to-do vocabulary — otherwise 'submit the form' and 'submit the
        # payment' would collapse.
        if not (shared - _GENERIC_TODO_TOKENS):
            return False
        return True
    except Exception:
        return False


def apply_undated_dup_collapse(rows):
    """Item 1. Given the in-memory undated to-do `rows`, fold near-duplicate
    twins to the richest member of each group and return the survivors (render
    order preserved). Pure in-memory drop — no DB hide, no delete. Each fold is
    logged to stdout with both titles. Fail-open: on any error returns `rows`
    unchanged."""
    try:
        if not rows or len(rows) < 2:
            return rows
        n = len(rows)
        # Union-find over near-dup edges so a 3+ way variant cluster (the
        # 'Check Ramapo Camp portal' x4 case) collapses to one survivor.
        parent = list(range(n))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(i, j):
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[rj] = ri

        for i in range(n):
            for j in range(i + 1, n):
                if _rows_are_near_dup(rows[i], rows[j]):
                    union(i, j)

        groups = {}
        for i in range(n):
            groups.setdefault(find(i), []).append(i)

        keep = set()
        for members in groups.values():
            if len(members) == 1:
                keep.add(members[0])
                continue
            # Winner = richest; tie -> newest (highest created_at); final tie ->
            # lowest index (stable).
            winner = max(
                members,
                key=lambda i: (_richness(rows[i]), _created_at(rows[i]), -i))
            keep.add(winner)
            for i in members:
                if i == winner:
                    continue
                wt = (rows[winner].get('task') or rows[winner].get('title') or '')
                lt = (rows[i].get('task') or rows[i].get('title') or '')
                print(f"[todo-hygiene] undated dup-collapse: folded {lt!r} "
                      f"into {wt!r}")
        return [rows[i] for i in range(n) if i in keep]
    except Exception as e:
        print(f"[todo-hygiene] undated dup-collapse skipped (non-fatal): {e}")
        return rows


def collapse_undated_dups(rows):
    """Gate-checked render entry point for the undated near-duplicate collapse.
    Read at call time (TODO_HYGIENE_ENABLED). Fail-open: gate-off or any error
    returns `rows` unchanged (byte-identical to today)."""
    if not _enabled():
        return rows
    try:
        return apply_undated_dup_collapse(rows)
    except Exception:
        return rows


# ---------------------------------------------------------------------------
# Shared hide primitive + orchestration.
# ---------------------------------------------------------------------------
def _recover_hide(db, user_id, row, reason):
    """Recoverably hide the PERSISTED row (if it carries an item_id) so it stays
    in the timeline and can resurface via the hidden-items footer. In-memory-only
    rows have no item_id and are simply dropped by the caller. Fail-soft."""
    item_id = row.get('item_id') or row.get('id')
    if not item_id or db is None:
        return
    try:
        db.mark_action_hidden(user_id, item_id, reason)
    except Exception as e:
        print(f"[todo-hygiene] mark_action_hidden({reason}) skipped (non-fatal): {e}")


def apply_todo_hygiene(db, user_id, parsed_data):
    """Pipeline entry point. When TODO_HYGIENE_ENABLED is set, apply item 7
    (past-event expiry) then item 9 (event-derivable fold) to the assembled
    undated to-dos in parsed_data['action_items'], mutating the list in place.
    Dated rows are never touched. Fully fail-open + gate default OFF (no-op)."""
    if not _enabled():
        return
    try:
        actions = parsed_data.get('action_items') or []
        if not actions:
            return
        undated = [a for a in actions if isinstance(a, dict)
                   and not (a.get('deadline') or '').strip()]
        dated = [a for a in actions if a not in undated]
        if not undated:
            return
        undated = apply_past_event_expiry(db, user_id, undated)
        undated = apply_event_derivable_fold(db, user_id, undated)
        parsed_data['action_items'] = dated + undated
    except Exception as e:
        print(f"[todo-hygiene] apply_todo_hygiene skipped (non-fatal): {e}")


def filter_expired_past_events(db, user_id, rows):
    """Render-time belt-and-suspenders for item 7 ONLY (past-event expiry), used
    by the digest render filter. Gate-checked here so the render path is a
    one-liner. In-memory rows drop; persisted rows are also recoverably hidden.
    Fail-open: returns `rows` unchanged on gate-off or any error."""
    if not _enabled():
        return rows
    try:
        return apply_past_event_expiry(db, user_id, rows)
    except Exception:
        return rows
