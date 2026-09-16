"""COVERAGE SWEEP — answer the "we may be missing their emails" alerts.

The morning QA email opened with the same eight lines for up to fifteen days:
"Makhai is signed up for Milton Eagles Football, but no emails about it have
come through." Nobody could act on them, and nothing could ever retire them.

Two separate defects sit under that:

  1. The claim is not something the check can know. `check_camp_coverage`
     reads EXTRACTED rows in the next 60 days, filtered down to camp-SHAPED
     ones. It never touches an inbox, and a football or robotics row carries
     no camp word, so for a non-camp activity no row can match and the gap
     cannot close however correctly the pipeline behaves. Fixed at source
     behind COVERAGE_ACTIVITY_MATCH_FIX.

  2. Even when the honest answer is "there is no such mail", there was no way
     to say so. The only retirement was a positive fix signal anywhere on that
     customer's account, so which findings aged into the alarm section came
     down to whether anyone happened to touch that customer. Fixed behind
     FINDING_RESOLUTION_ENABLED.

This module is the part that establishes the TRUTH. For each flagged
(family, kid, activity) it searches that family's own Gmail over a year and
reports which of four states it is in:

    found_and_ingested  we read the mail and got nothing out of it. An
                        extraction gap. EXECUTE forgets those dedup rows so
                        the next scan re-reads them with current rules.
    found_and_dropped   the mail arrived and the classifier said no. Naming
                        the sender is the fix; a rescan is not run from here.
    found_never_seen    the mail predates anything we ever scanned. Needs a
                        wide-window rescan, which is a separate job.
    absent              a year of that inbox has nothing about it. The alert
                        is wrong. EXECUTE records the answer so it stops
                        being asked. The parent's typed activity is never
                        touched — their kid really does do the thing.

DRY RUN is the default. It reports every one of those verdicts and every
action it would take, and changes nothing.

Guard rails, because this shape of job took the site down on the morning of
2026-08-26: the web service runs ONE gunicorn worker with four threads, and a
per-family Gmail-and-model job saturated them during the 7am ET wave. So:
one family at a time and never a thread fan-out; a hard cap on Gmail calls and
a hard wall-clock bound, both checked before every call; and a refusal to
start outside `digest_qa.quiet_window_state`, the already-measured empty band.
A refusal does NOT consume the run-now token, so a token set at noon fires
overnight instead of being silently spent.

Flags: COVERAGE_SWEEP_ENABLED (default OFF) for the scheduled run,
COVERAGE_SWEEP_EXECUTE (default OFF) to let it act. SUNSET: this is a
remediation tool for a specific fortnight of alerts. Delete it once the
coverage check has run two clean weeks with no alert older than two days —
a standing sweep would mean the check is still lying.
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
    """COVERAGE_SWEEP_EXECUTE — default OFF, so the first run is a report."""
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
    return os.path.join(_marker_dir(), '.coverage_sweep_run_now')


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
        with open(_token_marker_path(), encoding='utf-8') as f:
            if f.read().strip() == token:
                return ''
    except Exception:
        pass
    return token


def _day_claim_path():
    return os.path.join(_marker_dir(), '.coverage_sweep_day')


def claim_today(now_utc=None) -> bool:
    """Take today's sweep, once. False when it is already taken.

    The quiet band is six hours wide and the tick is twenty minutes, so
    without this one enabled flag would sweep eighteen times a night and mail
    eighteen reports. Claimed before the work starts, because a sweep still
    running is exactly what the next tick must not start again.
    """
    day = (now_utc or datetime.utcnow()).strftime('%Y-%m-%d')
    path = _day_claim_path()
    try:
        with open(path, encoding='utf-8') as f:
            if f.read().strip() == day:
                return False
    except Exception:
        pass
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(day)
    except Exception:
        # Cannot remember it, so cannot promise once-a-day. Refusing here
        # would mean never sweeping at all, which is worse.
        pass
    return True


def consume_run_now(token) -> bool:
    """Remember `token` so the same value never fires twice, including across
    a restart. Returns False when we cannot remember it — then the caller must
    refuse rather than loop on every tick."""
    if not token:
        return False
    try:
        with open(_token_marker_path(), 'w', encoding='utf-8') as f:
            f.write(str(token))
        return True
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

    Ingested wins over dropped when both are present: the mail is arriving, so
    the gap is downstream of capture and re-reading it is the useful move.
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
            # Only re-read mail we actually stored. Forgetting an id with no
            # dedup row is a no-op dressed up as a fix.
            'forget_ids': ing,
            'senders': senders[:6],
            'n_matches': len(ids),
            'n_ingested': len(ing),
            'n_dropped': len(drop),
            'n_never_seen': len(never)}


def action_for(verdict):
    """What an EXECUTE does for a verdict. Exactly two verdicts act."""
    if verdict == 'absent':
        return 'ack'
    if verdict == 'found_and_ingested':
        return 'forget'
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

def _default_search_runner(gmail_client, query, cap, budget):
    """List matching messages and hydrate Subject/From/Date only.

    Sequential by design. A thread pool here is the 2026-08-26 outage: one
    gunicorn worker, four threads, and a fan-out that took every one of them
    during the send wave.
    """
    svc = gmail_client.service
    if not budget.can_spend(1):
        return []
    budget.spend(1)
    listing = svc.users().messages().list(
        userId='me', q=query, maxResults=cap).execute()
    out = []
    for m in (listing.get('messages') or [])[:cap]:
        mid = m.get('id')
        if not mid:
            continue
        if not budget.can_spend(1):
            break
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
        except Exception:
            pass
        out.append(rec)
    return out


def _gmail_for(db, user_id):
    """A Gmail client for one user, or None. Same path every other in-app
    Gmail reader uses."""
    try:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        creds = get_user_credentials(user_id, db)
        if not creds:
            return None
        return _build_gmail_client_from_creds(creds)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] gmail client failed for {user_id}: {e}")
        return None


# ---------------------------------------------------------------------------
# per-family sweep
# ---------------------------------------------------------------------------

def sweep_user(db, user_email, targets, budget, days=DEFAULT_LOOKBACK_DAYS,
               execute=False, search_runner=None, gmail_client=None):
    """Sweep every flagged activity for ONE family. Returns a list of cards."""
    cards = []
    user = None
    try:
        user = db.get_user_by_email(user_email)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[coverage-sweep] user read failed for {user_email}: {e}")
    if not user:
        return [{'user_email': user_email, 'kid': t['kid'],
                 'activity': t['activity'], 'days': t.get('days', 0),
                 'verdict': 'no_account', 'action': 'report',
                 'note': 'no account on file under that address',
                 'senders': [], 'n_matches': 0, 'acted': False}
                for t in targets]

    user_id = user.get('id')

    ingested_lookup = set()
    dropped_lookup = set()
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

    if gmail_client is None and search_runner is None:
        gmail_client = _gmail_for(db, user_id)

    for t in targets:
        card = {'user_email': user_email, 'kid': t['kid'],
                'activity': t['activity'], 'days': t.get('days', 0),
                'generic': activity_is_generic(t['activity']),
                'camp_shaped': activity_is_camp_shaped(t['activity']),
                'senders': [], 'n_matches': 0, 'acted': False, 'note': ''}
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
                            note='we cannot read this inbox right now')
                cards.append(card)
                continue
        except Exception as e:                        # noqa: BLE001 — fail-open
            card.update(verdict='search_failed', action='report',
                        note=f'{type(e).__name__}: {e}'[:200])
            cards.append(card)
            continue

        matches = [m for m in raw
                   if message_is_about(t['activity'], m.get('sender'),
                                       m.get('subject'), m.get('snippet'))]
        card['n_scanned'] = len(raw)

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
            except Exception:
                pass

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

        if execute and card['action'] == 'forget' and verdict['forget_ids']:
            try:
                n = db.forget_processed_email_ids(user_id,
                                                  verdict['forget_ids'])
                card['acted'] = True
                card['note'] = (f'cleared {n} read-receipt(s) so the next scan '
                                f're-reads that mail')
            except Exception as e:                    # noqa: BLE001 — fail-open
                card['note'] = f'could not clear read-receipts: {e}'[:200]
        elif execute and card['action'] == 'ack':
            try:
                ok = db.record_coverage_ack(
                    user_email, t['kid'], t['activity'],
                    reason=f'no mail about it in {days} days of the inbox',
                    days_checked=days)
                card['acted'] = bool(ok)
                card['note'] = ('answered: nothing in the inbox, so the alert '
                                'stops repeating')
            except Exception as e:                    # noqa: BLE001 — fail-open
                card['note'] = f'could not record the answer: {e}'[:200]

        cards.append(card)

    return cards


def run_sweep(db, targets=None, days=DEFAULT_LOOKBACK_DAYS, execute=None,
              budget=None, search_runner=None, now_utc=None, force=False):
    """Sweep every flagged activity, one family at a time.

    Returns {'cards','skipped','budget','executed'}. `skipped` carries the
    reason when the clock refused, so a caller can leave a run-now token
    unspent for the next window.
    """
    if execute is None:
        execute = execute_enabled()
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
                            days=days, execute=execute,
                            search_runner=search_runner)

    return {'cards': cards, 'skipped': '', 'executed': bool(execute),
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
    'absent': 'nothing about it in a year of that inbox',
    'found_and_ingested': 'we read that mail and got nothing out of it',
    'found_and_dropped': 'that mail arrived and we threw it away',
    'found_never_seen': 'that mail is older than anything we ever scanned',
    'no_inbox': 'we cannot read that inbox right now',
    'no_account': 'no account under that address',
    'search_failed': 'the search itself failed',
    'unsearchable': 'nothing specific enough to search for',
    'not_checked': 'not checked this run',
}


def build_report(result, now_utc=None):
    """One plain-English report. Returns (subject, text)."""
    cards = (result or {}).get('cards') or []
    skipped = (result or {}).get('skipped') or ''
    executed = bool((result or {}).get('executed'))
    when = _stamp(now_utc)

    if skipped:
        # The helper's own reason is written in UTC for a cron log. She reads
        # her own clock, so it is said again here rather than echoed.
        print(f"[coverage-sweep] refused: {skipped}")
        subject = 'Activity-alert sweep: waited for a quiet hour'
        return subject, '\n'.join([
            f'Activity-alert sweep - {when}', '',
            'I did not run. Letters were going out to families, and this job '
            'reads inboxes on the same machine that sends them.', '',
            f'It only runs {_quiet_band_et(now_utc)}, when nobody is getting '
            'a letter. The request is still queued, so it goes tonight. '
            'Nothing changed.'])

    missing = [c for c in cards
               if c.get('verdict') in ('found_and_ingested',
                                       'found_and_dropped',
                                       'found_never_seen')]
    nothing = [c for c in cards if c.get('verdict') == 'absent']
    unclear = [c for c in cards if c not in missing and c not in nothing]

    mode = 'I made the changes' if executed else 'DRY RUN - I changed nothing'
    if missing:
        subject = (f'Activity alerts: {len(missing)} real, '
                   f'{len(nothing)} nothing to find')
    elif nothing:
        subject = f'Activity alerts: all {len(nothing)} were nothing to find'
    else:
        subject = 'Activity alerts: nothing to report'

    lines = [f'Activity-alert sweep - {when}', '', mode, '']

    if missing:
        lines.append('MAIL IS ACTUALLY MISSING')
        for c in missing:
            lines.append(f"  - {_short(c['user_email'])}: {c['kid']} / "
                         f"\"{c['activity']}\" - "
                         f"{_VERDICT_LINE.get(c['verdict'], c['verdict'])} "
                         f"({c.get('n_matches', 0)} message(s) found)")
            for s in (c.get('senders') or [])[:3]:
                lines.append(f"      from {s}")
            if c.get('note'):
                lines.append(f"      {c['note']}")
        lines.append('')

    if nothing:
        lines.append('THE ALERT WAS WRONG - THERE IS NO MAIL TO FIND')
        for c in nothing:
            why = ('a school activity, not a provider who emails'
                   if c.get('generic') else 'no mail from them at all')
            tail = '' if c.get('acted') else ' (would answer it)'
            lines.append(f"  - {_short(c['user_email'])}: {c['kid']} / "
                         f"\"{c['activity']}\" - {why}{tail}")
        lines.append('')
        lines.append('  Their kid still does the thing, so I left what they '
                     'typed alone. I just answered the question so it stops '
                     'asking.')
        lines.append('')

    if unclear:
        lines.append('COULD NOT TELL')
        for c in unclear:
            lines.append(f"  - {_short(c['user_email'])}: {c['kid']} / "
                         f"\"{c['activity']}\" - "
                         f"{_VERDICT_LINE.get(c['verdict'], c['verdict'])}")
            if c.get('note'):
                lines.append(f"      {c['note']}")
        lines.append('')

    b = (result or {}).get('budget') or {}
    lines.append(f"Looked at {b.get('calls', 0)} messages' worth of inbox "
                 f"(cap {b.get('max_calls', 0)}).")
    if b.get('stopped_by'):
        lines.append(f"Stopped early: {b['stopped_by']}. The rest are still "
                     f"queued for the next run.")
    if not executed:
        lines.append('Nothing was changed. Turn the switch on and it will do '
                     'what is listed above.')

    return subject, '\n'.join(lines)


def send_coverage_sweep(db, send_fn=None, **kwargs):
    """Run the sweep and email the founder one report. Returns the result dict
    with the subject attached."""
    result = run_sweep(db, **kwargs)
    subject, text = build_report(result)
    result['subject'] = subject
    result['text'] = text

    # A zero-result sweep is useful in the log, but it gives the founder
    # nothing to decide or fix. Do not train her to ignore this subject by
    # sending a daily receipt that says "nothing to report."
    if not result.get('cards'):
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
            send_email(to, subj, _render_html(body), body)

    try:
        send_fn(subject, text)
        result['sent'] = True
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
