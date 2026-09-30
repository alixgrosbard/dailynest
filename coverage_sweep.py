"""Read-only investigation of legacy activity-coverage alerts.

Searches each affected family's Gmail under quiet-window, request-count, and
wall-clock bounds. Processing history is supporting evidence only: legacy
processed_emails and capture-log rows do not drive the active Digest 2.0
fetch path and cannot establish whether a delivered briefing missed content.

This tool never clears processing records or retires activity alerts. The
legacy execute argument and COVERAGE_SWEEP_EXECUTE flag remain readable for
caller compatibility, but cannot enable mutations. A search with no matching
messages is not enough to prove an alert wrong.

COVERAGE_SWEEP_ENABLED controls scheduling only. Work remains sequential so
this diagnostic cannot fan out across the service during family deliveries.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta

import pytz

from digest_qa_checks import (activity_is_camp_shaped, coverage_ack_key,
                              _CAMP_STOPWORDS)

# How far back in a family's own Gmail we look. An activity registered in
# spring is the ordinary case, so a short window would manufacture the exact
# false "there is nothing there" this module exists to disprove.
DEFAULT_LOOKBACK_DAYS = 365

# Hard bounds. Both are checked before EVERY Gmail call, not once at the top:
# a start check cannot stop a run that is already inside the loop.
DEFAULT_MAX_GMAIL_CALLS = 120
DEFAULT_MAX_SECONDS = 300

# Metadata hydrations per activity. Senders and subjects are the whole point
# of the report, and they cost one call each.
MAX_MATCHES_PER_ACTIVITY = 12

# Activity words that are the ACTIVITY, never a provider. "tennis" cannot be
# a sender; "Rockets" can. An activity whose every distinctive word is in here
# has no provider name to miss, which changes what its silence means.
_GENERIC_ACTIVITY_WORDS = {
    'football', 'soccer', 'baseball', 'basketball', 'softball', 'volleyball',
    'hockey', 'lacrosse', 'tennis', 'golf', 'swim', 'swimming', 'track',
    'cross', 'country', 'wrestling', 'gymnastics', 'cheer', 'cheerleading',
    'dance', 'ballet', 'tap', 'jazz', 'hip', 'hop', 'karate', 'judo',
    'taekwondo', 'martial', 'arts', 'fencing', 'rowing', 'crew', 'sailing',
    'skiing', 'skating', 'climbing', 'archery', 'chess', 'robotics', 'coding',
    'piano', 'violin', 'guitar', 'drums', 'band', 'orchestra', 'choir',
    'chorus', 'theater', 'theatre', 'drama', 'art', 'pottery', 'strength',
    'conditioning', 'fitness', 'training', 'practice', 'lessons', 'lesson',
    'tutoring', 'math', 'science', 'reading', 'writing', 'spanish', 'french',
    'scouts', 'scouting', 'youth', 'junior', 'league', 'team', 'travel',
    'rec', 'recreation', 'intramural', 'sports', 'sport', 'fall', 'winter',
    'spring',
}

_TRUTHY = ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# flags + the run-now token
# ---------------------------------------------------------------------------

def coverage_sweep_enabled() -> bool:
    return (os.environ.get('COVERAGE_SWEEP_ENABLED') or '').strip().lower() \
        in _TRUTHY


def execute_enabled() -> bool:
    """Read the legacy flag for compatibility; it cannot enable mutations."""
    return (os.environ.get('COVERAGE_SWEEP_EXECUTE') or '').strip().lower() \
        in _TRUTHY


def _marker_dir():
    """Where we remember the last honoured token. The Render disk when we
    have one, /tmp otherwise."""
    folder = '/tmp'
    try:
        import oneshot_digest
        folder = oneshot_digest.shadow_artifact_dir()
    except Exception:
        pass
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        folder = '/tmp'
    return folder


def _token_marker_path():
    """The pre-app_state dot-file. Read once, only to carry an old value
    into the table; nothing writes it any more."""
    return os.path.join(_marker_dir(), '.coverage_sweep_run_now')


_RUN_NOW_KEY = 'run_now:coverage_sweep'
_DAY_KEY = 'day_claim:coverage_sweep'


def pending_run_now_token():
    """The run-now token if it has NOT been honoured yet, else ''.

    COVERAGE_SWEEP_RUN_NOW is free text. Change it to any new value and the
    next tick sweeps. Peeking is split from consuming on purpose: the quiet
    window is checked between them, so a token set during the morning wave
    survives the refusal and fires overnight rather than being spent on a
    run that never happened.
    """
    token = (os.environ.get('COVERAGE_SWEEP_RUN_NOW') or '').strip()
    if not token:
        return ''
    try:
        import app_state
        app_state.migrate_legacy_file(_RUN_NOW_KEY, _token_marker_path())
        if app_state.get(_RUN_NOW_KEY) == token:
            return ''
    except Exception:
        pass
    return token


def _day_claim_path():
    """The pre-app_state dot-file for the day claim (migration read only)."""
    return os.path.join(_marker_dir(), '.coverage_sweep_day')


def claim_today(now_utc=None) -> bool:
    """Take today's sweep, once. False when it is already taken.

    The quiet band is six hours wide and the tick is twenty minutes, so
    without this one enabled flag would sweep eighteen times a night and mail
    eighteen reports. Claimed before the work starts, because a sweep still
    running is exactly what the next tick must not start again.
    """
    day = (now_utc or datetime.utcnow()).strftime('%Y-%m-%d')
    try:
        import app_state
        app_state.migrate_legacy_file(_DAY_KEY, _day_claim_path())
        # Atomic: of two ticks asking at once, only one is handed the day.
        return bool(app_state.claim(_DAY_KEY, day))
    except Exception:
        # Cannot remember it, so cannot promise once-a-day. Refusing here
        # would mean never sweeping at all, which is worse.
        return True


def consume_run_now(token) -> bool:
    """Remember `token` so the same value never fires twice, including across
    a restart. Returns False when we cannot remember it — then the caller must
    refuse rather than loop on every tick. Also False when another sweep
    already spent this very token, so only one of two racing sweeps runs."""
    if not token:
        return False
    try:
        import app_state
        return bool(app_state.claim(_RUN_NOW_KEY, str(token)))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# budget — one counter, checked before every call
# ---------------------------------------------------------------------------

class Budget:
    """Gmail-call and wall-clock ceiling for one sweep run."""

    def __init__(self, max_calls=None, max_seconds=None, now=None):
        self.max_calls = _env_int('COVERAGE_SWEEP_MAX_GMAIL_CALLS',
                                  max_calls or DEFAULT_MAX_GMAIL_CALLS, 1, 600)
        self.max_seconds = _env_int('COVERAGE_SWEEP_MAX_SECONDS',
                                    max_seconds or DEFAULT_MAX_SECONDS, 10, 900)
        self.calls = 0
        self.started = now if now is not None else time.monotonic()
        self.stopped_by = ''

    def _elapsed(self):
        return time.monotonic() - self.started

    def can_spend(self, n=1) -> bool:
        if self.calls + n > self.max_calls:
            self.stopped_by = (f'gmail call cap ({self.max_calls}) reached')
            return False
        if self._elapsed() >= self.max_seconds:
            self.stopped_by = (f'time limit ({self.max_seconds}s) reached')
            return False
        return True

    def spend(self, n=1):
        self.calls += n

    def exhausted(self) -> bool:
        return bool(self.stopped_by)


def _env_int(name, default, lo, hi):
    try:
        v = int((os.environ.get(name) or '').strip())
    except (TypeError, ValueError):
        v = int(default)
    return max(lo, min(v, hi))


# ---------------------------------------------------------------------------
# what to search for (pure)
# ---------------------------------------------------------------------------

def activity_tokens(activity):
    """Distinctive lowercase words in a typed activity name.

    Reuses the coverage check's own stopword list so "what we search for"
    tracks "what the check matches on" — two independent token sets would
    let the sweep prove a coverage question the check is not asking.
    """
    raw = re.split(r'[^a-z0-9]+', str(activity or '').lower())
    return [t for t in raw if len(t) >= 3 and t not in _CAMP_STOPWORDS]


def activity_is_generic(activity) -> bool:
    """True when every distinctive word is the activity itself, never a
    provider. "tennis" and "Strength and conditioning" are generic; "Rockets
    Baseball" and "Kappa Delta" are not. Silence means different things for
    the two, and the report has to say which."""
    toks = activity_tokens(activity)
    if not toks:
        return True
    return all(t in _GENERIC_ACTIVITY_WORDS for t in toks)


def required_tokens(activity):
    """Words a message must ALL contain to count as being about this activity.

    Generic words are dropped from the requirement when the name has a
    distinctive one, so "Milton Eagles Football" needs milton AND eagles and
    is not satisfied by every school newsletter that says football. A wholly
    generic name keeps its own words, because they are all it has.
    """
    toks = activity_tokens(activity)
    distinctive = [t for t in toks if t not in _GENERIC_ACTIVITY_WORDS]
    return distinctive or toks


def gmail_query(activity, days=DEFAULT_LOOKBACK_DAYS):
    """One Gmail query per activity: the typed phrase, or all of its required
    words. Gmail ANDs bare terms, so the second arm is the broader of the two
    and the phrase arm catches an exact provider name."""
    phrase = re.sub(r'[^\w\s&\'-]', ' ', str(activity or '')).strip()
    phrase = re.sub(r'\s+', ' ', phrase)
    req = required_tokens(activity)
    arms = []
    if phrase:
        arms.append(f'"{phrase}"')
    if req:
        arms.append('(' + ' '.join(req) + ')')
    if not arms:
        return ''
    return f'newer_than:{int(days)}d (' + ' OR '.join(arms) + ')'


def message_is_about(activity, sender, subject, snippet=''):
    """Does this message look like it is about the activity?

    Gmail searched bodies too, so a hit can be incidental. Requiring EVERY
    distinctive word in the sender, subject or snippet is what keeps Delta
    Airlines out of a "Kappa Delta" answer.

    A sender DOMAIN counts as a second arm, because a provider's own address
    ("kappadelta.org") is a stronger signal than any subject line — but it
    needs every distinctive word too. One is what makes delta.com look like a
    sorority.
    """
    req = required_tokens(activity)
    if not req:
        return False
    blob = ' '.join(str(x or '') for x in (sender, subject, snippet)).lower()
    if all(t in blob for t in req):
        return True
    dom = re.search(r'@([\w.\-]+)', str(sender or '').lower())
    if not dom:
        return False
    host = dom.group(1)
    named = [t for t in req if t not in _GENERIC_ACTIVITY_WORDS
             and len(t) >= 4]
    return bool(named) and all(t in host for t in named)


# ---------------------------------------------------------------------------
# the verdict (pure) — this is the decision the tests pin
# ---------------------------------------------------------------------------

VERDICTS = ('absent', 'found_and_ingested', 'found_and_dropped',
            'found_never_seen')


def classify_matches(matches, ingested_ids=None, dropped_ids=None):
    """One verdict for one (kid, activity), plus the ids an action would touch.

    matches      — [{'gmail_id','sender','subject','date'}] already filtered
                   by message_is_about.
    ingested_ids — gmail ids with a processed_emails row (we read them).
    dropped_ids  — gmail ids the scanner saw and DROPPED.

    Ingested wins over dropped when both are present. These are processing
    history categories, not proof that a delivered briefing omitted anything.
    """
    ingested_ids = set(ingested_ids or ())
    dropped_ids = set(dropped_ids or ())
    if not matches:
        return {'verdict': 'absent', 'forget_ids': [], 'senders': [],
                'n_matches': 0, 'n_ingested': 0, 'n_dropped': 0,
                'n_never_seen': 0}

    ids = [m.get('gmail_id') for m in matches if m.get('gmail_id')]
    ing = [g for g in ids if g in ingested_ids]
    drop = [g for g in ids if g not in ingested_ids and g in dropped_ids]
    never = [g for g in ids if g not in ingested_ids and g not in dropped_ids]

    if ing:
        verdict = 'found_and_ingested'
    elif drop:
        verdict = 'found_and_dropped'
    else:
        verdict = 'found_never_seen'

    senders = []
    for m in matches:
        s = (m.get('sender') or '').strip()
        if s and s not in senders:
            senders.append(s)
    return {'verdict': verdict,
            # Retained as evidence for callers that consume this legacy field.
            # The sweep no longer clears these records.
            'forget_ids': ing,
            'senders': senders[:6],
            'n_matches': len(ids),
            'n_ingested': len(ing),
            'n_dropped': len(drop),
            'n_never_seen': len(never)}


def action_for(verdict):
    """Legacy verdicts support investigation only, never automatic repair."""
    return 'report'


# ---------------------------------------------------------------------------
# who to sweep — read off the actual alerts, not a hardcoded list
# ---------------------------------------------------------------------------

_MSG_ACTIVITY_RE = re.compile(r'"([^"]+)"')
_MSG_KID_RE = re.compile(r'^\s*(.+?)\s+(?:is signed up for|does)\b')


def parse_coverage_finding(row):
    """Pull (kid, activity) back out of a coverage finding's own sentence.

    The finding persists as prose, so this is the only place the pair can come
    from. Returns None when the sentence does not carry both — a target we
    cannot name is one we must not act on.
    """
    msg = (row or {}).get('message') or ''
    kid = _MSG_KID_RE.match(msg)
    act = _MSG_ACTIVITY_RE.search(msg)
    if not kid or not act:
        return None
    kid_name = kid.group(1).strip()
    activity = act.group(1).strip()
    if not kid_name or not activity:
        return None
    return {'user_email': ((row or {}).get('user_email') or '').strip(),
            'kid': kid_name, 'activity': activity}


def sweep_targets(db, min_days=None, lookback_hours=30):
    """Every coverage alert that has been repeating, oldest first.

    Derived from the persisted findings and their sighting history rather than
    a list typed into this file, so it stays true as alerts come and go.
    COVERAGE_SWEEP_ACCOUNTS may only NARROW it.

    Age comes from the finding FINGERPRINT, which is a hash of the finding's
    own sentence — so flipping COVERAGE_ACTIVITY_MATCH_FIX rewords a non-camp
    finding and resets its counter to day one. Sweep first, or set
    COVERAGE_SWEEP_MIN_DAYS=0 for that run; otherwise the fortnight-old alerts
    look brand new and the sweep finds nothing to do.
    """
    if min_days is None:
        min_days = _env_int('COVERAGE_SWEEP_MIN_DAYS', 2, 0, 60)
    try:
        findings = db.get_recent_qa_findings(lookback_hours) or []
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] findings read failed: {e}")
        return []

    coverage = [f for f in findings
                if (f.get('check_id') or '') == 'camp_coverage_missing']
    if not coverage:
        return []

    history = {}
    try:
        import morning_report
        fps = {}
        for f in coverage:
            fp = morning_report._finding_fingerprint(f)
            if fp:
                fps[fp] = f
        if hasattr(db, 'get_finding_sighting_history'):
            history = db.get_finding_sighting_history(list(fps)) or {}
        for fp, f in fps.items():
            f['_fp'] = fp
            f['_days'] = int((history.get(fp) or {}).get('days', 0) or 0)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] age read failed: {e}")

    acked = set()
    try:
        if hasattr(db, 'get_coverage_acks'):
            acked = set((db.get_coverage_acks() or {}).keys())
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] ack read failed: {e}")

    narrow = None
    raw = (os.environ.get('COVERAGE_SWEEP_ACCOUNTS') or '').strip()
    if raw:
        narrow = {e.strip().lower() for e in raw.split(',') if e.strip()}

    seen, targets = set(), []
    for f in coverage:
        if int(f.get('_days', 0) or 0) < int(min_days):
            continue
        t = parse_coverage_finding(f)
        if not t or not t['user_email']:
            continue
        if narrow is not None and t['user_email'].lower() not in narrow:
            continue
        key = coverage_ack_key(t['user_email'], t['kid'], t['activity'])
        if not key or key in acked or key in seen:
            continue
        seen.add(key)
        t['days'] = int(f.get('_days', 0) or 0)
        t['fingerprint'] = f.get('_fp') or ''
        targets.append(t)

    targets.sort(key=lambda t: (-t['days'], t['user_email'], t['activity']))
    return targets


# ---------------------------------------------------------------------------
# Gmail — injectable so tests never touch the network
# ---------------------------------------------------------------------------

class SearchIncompleteError(RuntimeError):
    """The bounded search cannot support an absence verdict or a repair."""


def _default_search_runner(gmail_client, query, cap, budget):
    """List matching messages and hydrate Subject/From/Date only.

    Sequential by design. A thread pool here is the 2026-08-26 outage: one
    gunicorn worker, four threads, and a fan-out that took every one of them
    during the send wave.
    """
    svc = gmail_client.service
    if not budget.can_spend(1):
        raise SearchIncompleteError(budget.stopped_by)
    budget.spend(1)
    listing = svc.users().messages().list(
        userId='me', q=query, maxResults=cap).execute()
    out = []
    incomplete = bool(listing.get('nextPageToken'))
    for m in (listing.get('messages') or [])[:cap]:
        mid = m.get('id')
        if not mid:
            incomplete = True
            continue
        if not budget.can_spend(1):
            raise SearchIncompleteError(budget.stopped_by)
        budget.spend(1)
        rec = {'gmail_id': mid, 'sender': '', 'subject': '', 'date': '',
               'snippet': ''}
        try:
            meta = svc.users().messages().get(
                userId='me', id=mid, format='metadata',
                metadataHeaders=['Subject', 'From', 'Date']).execute()
            for h in (meta.get('payload') or {}).get('headers') or []:
                n = (h.get('name') or '').lower()
                if n == 'subject':
                    rec['subject'] = h.get('value', '')
                elif n == 'from':
                    rec['sender'] = h.get('value', '')
                elif n == 'date':
                    rec['date'] = h.get('value', '')
            rec['snippet'] = meta.get('snippet', '') or ''
            if not any(rec[k] for k in ('sender', 'subject', 'snippet')):
                raise SearchIncompleteError('message details were empty')
        except Exception as e:
            raise SearchIncompleteError('message details could not be read') from e
        out.append(rec)
    if incomplete:
        raise SearchIncompleteError('search has additional or unreadable results')
    return out


def _gmail_for(db, user_id):
    """A Gmail client for one user, or None. Same path every other in-app
    Gmail reader uses."""
    from auth import get_user_credentials
    from main import _build_gmail_client_from_creds
    creds = get_user_credentials(user_id)
    if not creds:
        return None
    return _build_gmail_client_from_creds(creds)


# ---------------------------------------------------------------------------
# per-family sweep
# ---------------------------------------------------------------------------

def sweep_user(db, user_email, targets, budget, days=DEFAULT_LOOKBACK_DAYS,
               execute=False, search_runner=None, gmail_client=None):
    """Read every flagged activity for one family; execute is ignored.

    Retaining the argument avoids breaking existing scheduler callers.
    """
    cards = []
    user = None
    user_lookup_failed = False
    try:
        user = db.get_user_by_email(user_email)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] user read failed for {user_email}: {e}")
        user_lookup_failed = True
    if not user:
        return [{'user_email': user_email, 'kid': t['kid'],
                 'activity': t['activity'], 'days': t.get('days', 0),
                 'verdict': 'checker_failed' if user_lookup_failed else 'no_account',
                 'action': 'report',
                 'note': ('DailyNest could not read its account records' if user_lookup_failed
                          else 'no account on file under that address'),
                 'senders': [], 'n_matches': 0, 'acted': False}
                for t in targets]

    user_id = user.get('id')

    ingested_lookup = set()
    dropped_lookup = set()
    history_read_failed = False
    try:
        for r in (db.get_capture_log_for_user(user_id, limit=2000) or []):
            gid = r.get('gmail_id')
            if not gid:
                continue
            if (r.get('verdict') or '') == 'captured':
                ingested_lookup.add(gid)
            else:
                dropped_lookup.add(gid)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] capture log read failed for {user_email}: {e}")
        history_read_failed = True

    client_error = ''
    if gmail_client is None and search_runner is None:
        try:
            gmail_client = _gmail_for(db, user_id)
        except Exception as e:
            print(f'[coverage-sweep] checker setup failed for {user_id}: {e}')
            client_error = 'DailyNest could not initialize the inbox checker'

    for t in targets:
        card = {'user_email': user_email, 'kid': t['kid'],
                'activity': t['activity'], 'days': t.get('days', 0),
                'generic': activity_is_generic(t['activity']),
                'camp_shaped': activity_is_camp_shaped(t['activity']),
                'senders': [], 'n_matches': 0, 'acted': False, 'note': ''}
        card['days_checked'] = days
        if client_error:
            card.update(verdict='checker_failed', action='report', note=client_error)
            cards.append(card)
            continue
        q = gmail_query(t['activity'], days=days)
        if not q:
            card.update(verdict='unsearchable', action='report',
                        note='nothing distinctive enough to search for')
            cards.append(card)
            continue
        if budget.exhausted() or not budget.can_spend(2):
            card.update(verdict='not_checked', action='report',
                        note=f'stopped early: {budget.stopped_by}')
            cards.append(card)
            continue
        card['query'] = q

        try:
            if search_runner is not None:
                raw = search_runner(q, MAX_MATCHES_PER_ACTIVITY, budget) or []
            elif gmail_client is not None:
                raw = _default_search_runner(
                    gmail_client, q, MAX_MATCHES_PER_ACTIVITY, budget) or []
            else:
                card.update(verdict='no_inbox', action='report',
                            note='no usable credentials were returned; the cause needs verification')
                cards.append(card)
                continue
        except SearchIncompleteError as e:
            card.update(verdict='search_incomplete', action='report', note=str(e))
            cards.append(card)
            continue
        except Exception as e:                        # noqa: BLE001 — fail-open
            print(f'[coverage-sweep] search failed for {user_id}: {type(e).__name__}: {e}')
            card.update(verdict='search_failed', action='report',
                        note='the inbox search failed before a complete result was available')
            cards.append(card)
            continue

        matches = [m for m in raw
                   if message_is_about(t['activity'], m.get('sender'),
                                       m.get('subject'), m.get('snippet'))]
        card['n_scanned'] = len(raw)
        if raw and not matches:
            card.update(verdict='search_incomplete', action='report',
                        note='Gmail found candidates whose relevance cannot be confirmed from message details')
            cards.append(card)
            continue

        # processed_emails is the authority on "we stored it"; the capture log
        # is a wider net that also holds drops.
        ing_ids = set(ingested_lookup)
        for m in matches:
            gid = m.get('gmail_id')
            if not gid or gid in ing_ids:
                continue
            try:
                if db.is_email_processed(gid, user_id):
                    ing_ids.add(gid)
            except Exception as e:
                print(f'[coverage-sweep] processing history read failed for {user_id}: {e}')
                history_read_failed = True

        if matches and history_read_failed:
            card.update(verdict='checker_failed', action='report',
                        note='matching mail was found, but DailyNest could not read its processing history',
                        n_matches=len(matches))
            cards.append(card)
            continue

        verdict = classify_matches(matches, ingested_ids=ing_ids,
                                   dropped_ids=dropped_lookup)
        card.update(verdict=verdict['verdict'],
                    action=action_for(verdict['verdict']),
                    senders=verdict['senders'],
                    n_matches=verdict['n_matches'],
                    n_ingested=verdict['n_ingested'],
                    n_dropped=verdict['n_dropped'],
                    n_never_seen=verdict['n_never_seen'],
                    forget_ids=verdict['forget_ids'])


        cards.append(card)

    return cards


def run_sweep(db, targets=None, days=DEFAULT_LOOKBACK_DAYS, execute=None,
              budget=None, search_runner=None, now_utc=None, force=False):
    """Sweep every flagged activity, one family at a time.

    Returns {'cards','skipped','budget','executed'}. `skipped` carries the
    reason when the clock refused, so a caller can leave a run-now token
    unspent for the next window.
    """
    # Legacy execution requests cannot authorize obsolete mutation paths.
    now = now_utc or datetime.utcnow()

    allowed, reason = _quiet_window(now)
    if not allowed and not force:
        return {'cards': [], 'skipped': reason, 'executed': False,
                'budget': {'calls': 0}}

    budget = budget or Budget()
    if targets is None:
        targets = sweep_targets(db)

    by_user = {}
    for t in (targets or []):
        by_user.setdefault(t['user_email'], []).append(t)

    cards = []
    for user_email in sorted(by_user):
        cards += sweep_user(db, user_email, by_user[user_email], budget,
                            days=days, execute=False,
                            search_runner=search_runner)

    return {'cards': cards, 'skipped': '', 'executed': False,
            'budget': {'calls': budget.calls,
                       'max_calls': budget.max_calls,
                       'max_seconds': budget.max_seconds,
                       'stopped_by': budget.stopped_by}}


def _quiet_window(now_utc):
    """Reuse the measured quiet band rather than inventing a second clock.
    Fail-open only if the helper itself is unavailable."""
    try:
        from digest_qa import quiet_window_state
        return quiet_window_state(now_utc)
    except Exception as e:                            # noqa: BLE001
        print(f"[coverage-sweep] quiet-window read failed, allowing: {e}")
        return True, 'quiet-window helper unavailable'


# ---------------------------------------------------------------------------
# the report — plain words, Eastern clock
# ---------------------------------------------------------------------------

def _et(now_utc=None):
    dt = now_utc or datetime.utcnow()
    if dt.tzinfo is None:
        dt = pytz.utc.localize(dt)
    return dt.astimezone(pytz.timezone('America/New_York'))


def _stamp(now_utc=None):
    """Eastern, spelled out. Anything the founder reads is her clock; UTC
    stays in the logs and the cron table."""
    dt = _et(now_utc)
    hour = dt.hour % 12 or 12
    return (f"{dt.strftime('%a %b')} {dt.day}, {hour}:{dt.strftime('%M')} "
            f"{dt.strftime('%p')} ET")


def _quiet_band_et(now_utc=None):
    """The allowed band in HER clock. Derived from the one set of hours in
    digest_qa rather than written out, because the offset moves twice a year
    and a sentence typed in August is wrong in November."""
    try:
        from digest_qa import (QUIET_WINDOW_START_HOUR_UTC,
                               QUIET_WINDOW_END_HOUR_UTC)
        base = (now_utc or datetime.utcnow()).replace(minute=0, second=0,
                                                      microsecond=0)
        lo = _et(base.replace(hour=QUIET_WINDOW_START_HOUR_UTC))
        hi = _et(base.replace(hour=QUIET_WINDOW_END_HOUR_UTC % 24))
        fmt = lambda d: f"{d.hour % 12 or 12} {d.strftime('%p').lower()}"
        return f"between {fmt(lo)} and {fmt(hi)} ET"
    except Exception:
        return 'overnight'


def _short(email):
    return (email or '').split('@')[0]


_VERDICT_LINE = {
    'absent': 'no matching messages found in the searched period',
    'found_and_ingested': 'matching mail has a processing record',
    'found_and_dropped': 'matching mail has a scanner exclusion record',
    'found_never_seen': 'matching mail has no processing record found by this check',
    'no_inbox': 'no usable inbox credentials returned',
    'no_account': 'no account found under this address',
    'checker_failed': 'DailyNest could not run the checker',
    'search_failed': 'the inbox search failed',
    'search_incomplete': 'the inbox search was incomplete',
    'unsearchable': 'activity name is not specific enough to search',
    'not_checked': 'not checked this run',
}


def build_report(result, now_utc=None):
    """Summarize evidence and failures by inbox without inferring lost mail."""
    cards = (result or {}).get('cards') or []
    skipped = (result or {}).get('skipped') or ''
    when = _stamp(now_utc)

    if skipped:
        print(f"[coverage-sweep] refused: {skipped}")
        return 'Activity-alert sweep: waited for a quiet hour', '\n'.join([
            f'Activity-alert sweep - {when}', '',
            'The check did not run because it was outside the allowed quiet hours.',
            f'It can run {_quiet_band_et(now_utc)}. Nothing changed.'])

    incomplete = [c for c in cards if c.get('verdict') not in VERDICTS]
    found = [c for c in cards if c.get('verdict') in VERDICTS
             and c.get('verdict') != 'absent']
    by_user = {}
    for card in cards:
        by_user.setdefault(card['user_email'], []).append(card)
    incomplete_inboxes = {c['user_email'] for c in incomplete}

    if incomplete:
        subject = (f'Activity check incomplete: '
                   f'{len(incomplete_inboxes)} inbox(es) need review')
        lead = ('DailyNest could not finish this check. These results do not '
                'establish that families are missing mail or need to reconnect Gmail.')
        next_step = ('Next step: Engineering must review the checker failures and '
                     'rerun the affected checks. No action is needed from you.')
    elif found:
        subject = f'Activity check: matching mail found for {len(found)} activity alert(s)'
        lead = ('Matching mail exists. A processing or exclusion record does not '
                'establish whether useful information was missing from a family briefing.')
        next_step = ('Next step: Engineering must compare the source messages with '
                     'the delivered briefings before calling this a missed-email defect.')
    else:
        subject = ('Activity check: no matching mail found'
                   if cards else 'Activity check: no alerts to check')
        lead = ('No matching messages were found by these searches. This does not '
                'prove that a provider never sent mail or that an activity alert is wrong.')
        next_step = ('Next step: Review the search terms before retiring any activity '
                     'alert. No action is needed from you.')

    mode = 'READ-ONLY CHECK: No changes were made.'
    lines = [f'Activity check - {when}', '', lead, '', mode, next_step, '',
             f'Inboxes checked or attempted: {len(by_user)}. '
             f'Activity checks incomplete: {len(incomplete)} of {len(cards)}.', '']

    # An inbox appears once even when it has several children and activities.
    # Common failures belong at the inbox level instead of repeating per child.
    for email in sorted(by_user, key=lambda e: (e not in incomplete_inboxes, e)):
        family_cards = by_user[email]
        lines.append(email)
        common_failure = (len({c.get('verdict') for c in family_cards}) == 1
                          and family_cards[0].get('verdict') not in VERDICTS)
        if common_failure:
            verdict = family_cards[0].get('verdict')
            lines.append('  Status: ' + _VERDICT_LINE.get(verdict, 'check incomplete'))
            notes = list(dict.fromkeys(c.get('note') for c in family_cards if c.get('note')))
            for note in notes:
                lines.append('  Detail: ' + note)
        for c in family_cards:
            detail = '' if common_failure else ': ' + _VERDICT_LINE.get(
                c.get('verdict'), 'check incomplete')
            lines.append(f"  {c['kid']} / \"{c['activity']}\"{detail}")
            if c.get('verdict') in VERDICTS:
                lines.append(f"    Matching messages: {c.get('n_matches', 0)}; "
                             f"search period: {c.get('days_checked', DEFAULT_LOOKBACK_DAYS)} days.")
            for sender in (c.get('senders') or [])[:3]:
                lines.append(f'    From: {sender}')
            if c.get('note') and not common_failure:
                lines.append('    ' + c['note'])
        lines.append('')

    b = (result or {}).get('budget') or {}
    lines.append(f"Gmail requests: {b.get('calls', 0)} "
                 f"(request limit: {b.get('max_calls', DEFAULT_MAX_GMAIL_CALLS)}). "
                 'Requests include searches and message-detail reads; this is not a message count.')
    if b.get('stopped_by'):
        lines.append(f"Stopped early: {b['stopped_by']}. Remaining checks are incomplete.")
    return subject, '\n'.join(lines)


def send_coverage_sweep(db, send_fn=None, notify=True, **kwargs):
    """Collect diagnostic results; email only when the caller requests it.

    Scheduled checks pass notify=False. The default preserves explicit
    manual report requests and the existing callable interface.
    """
    result = run_sweep(db, **kwargs)
    subject, text = build_report(result)
    result['subject'] = subject
    result['text'] = text

    # A zero-result sweep is useful in the log, but it gives the founder
    # nothing to decide or fix. Do not train her to ignore this subject by
    # sending a daily receipt that says "nothing to report."
    if not notify or not result.get('cards'):
        result['sent'] = False
        return result

    if send_fn is None:
        def send_fn(subj, body):
            # send_email, not sendgrid_send: that alias does not exist in
            # email_service, so this default sender raised ImportError and
            # the send is fail-open -- a report that never arrived read
            # exactly like a clean night. Same class as the two QA
            # reporting holes this file's own guard rails came from.
            from email_service import send_email
            to = (os.environ.get('NOTIFY_EMAIL')
                  or 'alixgrosbard@gmail.com')
            return send_email(to, subj, _render_html(body), body)

    try:
        delivery = send_fn(subject, text)
        result['sent'] = delivery is not False
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] report send failed: {e}")
        result['sent'] = False
    return result


def _render_html(text):
    """The same minimal ops shell the other founder reports use."""
    import html as _html
    rows = []
    for line in (text or '').split('\n'):
        stripped = line.strip()
        esc = _html.escape(line).replace('  ', '&nbsp;&nbsp;')
        if not stripped:
            rows.append('<div style="height:8px;"></div>')
        elif stripped == stripped.upper() and any(c.isalpha() for c in stripped):
            rows.append('<div style="font-weight:800;color:#1A1A1F;'
                        'margin-top:16px;">' + esc + '</div>')
        else:
            rows.append('<div style="color:#33322E;white-space:pre-wrap;">'
                        + esc + '</div>')
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">'
        '</head><body style="margin:0;padding:0;background:#FDF8F3;">'
        '<div style="max-width:640px;margin:0 auto;padding:24px;">'
        '<div style="background:#FFFFFF;border:1px solid #E4DCD0;'
        'border-radius:14px;padding:20px;font-family:Nunito,Arial,sans-serif;'
        'font-size:14px;line-height:1.55;">'
        + '\n'.join(rows) +
        '</div></div></body></html>')
