"""The fleet-wide cleanup of "See email" links minted before the gate.

WHY THIS EXISTS
---------------
`SOURCE_LINK_CONTENT_GATE` (2026-09-01) stops a wrong link at SEND time:
a button ships only when the email it points at contains the row's own
distinctive words. It does not touch what is already stored, and it
cannot: measured on the third live morning (2026-09-04), **49% of linked
rows were store-carried** -- the email is not in the window the letter
read, so the gate has no text to check and leaves the link alone. Those
rows are copied forward by conserve every morning, so a wrong id minted
in August is still opening a stranger's mail today.

The repair for that already exists and is proven -- `/admin/source-links`
with `repair=1&content=1` fetches each linked email's text and asks the
same question the letter asks -- but it is ONE FAMILY PER REQUEST and
needs a hand on the admin key. Founder, 2026-09-04, asked to hand over
that key so somebody else could click it 48 times. Nobody should hold a
key to run a loop; the box can run the loop.

WHAT IT DOES
------------
One family at a time, inside the existing quiet window, riding the
watchdog sweep that is already scheduled: read the rows that carry a
link, fetch each distinct linked email's text, and CLEAR the link on any
row the email does not support. The row is never deleted and its words
are never changed -- a cleared link degrades to a Gmail subject search,
which is where the button pointed before we ever guessed.

The decisions are `source_link_repair.plan_content_repairs`, the same
function the admin endpoint calls, so this adds no new judgement: it adds
a schedule, a budget, and a place to resume from.

BOUNDED, BECAUSE THIS SHAPE OF JOB TOOK THE SITE DOWN
-----------------------------------------------------
2026-08-26: a per-family Gmail job on the one gunicorn worker during the
7am ET wave. Every guard that came out of that day applies here.

  * Never starts outside `digest_qa.quiet_window_state` (reused, not a
    second clock).
  * One family at a time, in one thread. Never a fan-out.
  * A Gmail-call cap and a wall-clock bound, both checked BEFORE every
    call rather than once at the top.
  * One run per night however often the tick fires.
  * A cursor kept in the database (app_state), so a run that stops on budget
    resumes at the next family tomorrow instead of starting over.

FINITE ON PURPOSE
-----------------
This is remediation for links minted before the gate, not a standing
job. When every family has been read once it stops, logs that it is
done, and sends nothing further. SUNSET: delete the module and its flags
once the fleet pass has completed and one morning's letters grade clean
off delivered HTML.

FLAGS
-----
  SOURCE_LINK_CLEANUP_ENABLED   master switch, default OFF.
  SOURCE_LINK_CLEANUP_EXECUTE   may CLEAR a link. Default OFF = the run
                                reports every link it would clear and
                                changes nothing. Read that first.
                                Deliberately NOT chained, so the manual
                                endpoint's own execute flag stays honest.
  SOURCE_LINK_CLEANUP_ACCOUNTS  comma-separated; may only NARROW the
                                fleet. Empty = every active family.
  SOURCE_LINK_CLEANUP_RUN_NOW   free-text token, the DRESS_REHEARSAL
                                idiom: peeked before the clock test and
                                spent only after it passes, so a token
                                set at noon fires overnight instead of
                                being eaten by a run that never happened.
  SOURCE_LINK_CLEANUP_MAX_GMAIL_CALLS / _MAX_SECONDS / _MAX_IDS_PER_USER
                                the budget, for an emergency, not tuning.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime

import db_portable

# Measured on the first live pass (2026-09-05): 600 reads covered 8
# families of 89, which is eleven nights of drip. Founder the same night:
# "i dont want to review it. i want you to fix it." So the nightly budget
# is sized to finish the fleet in a night or two, not a fortnight. Still
# one family at a time, still one thread, still a hard stop.
DEFAULT_MAX_GMAIL_CALLS = 2000
DEFAULT_MAX_SECONDS = 2400

# And never past this hour, whatever the budget says. quiet_window_state
# is a START check with no deadline, so a run that begins late in the band
# could otherwise walk into the 07:15 SQLite backup and the 7am ET wave.
# This is the deadline that check does not have.
HARD_STOP_UTC_HOUR = 7
DEFAULT_MAX_IDS_PER_USER = 200

# `created_at` is when a row was first STORED and conserve carries a row
# forward for months, so a short window silently skips exactly the old
# wrong ids this exists to clean up. Same 365 the repair endpoint uses.
LOOKBACK_DAYS = 365

_TRUTHY = ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# flags
# ---------------------------------------------------------------------------

def cleanup_enabled() -> bool:
    return (os.environ.get('SOURCE_LINK_CLEANUP_ENABLED') or '') \
        .strip().lower() in _TRUTHY


def execute_enabled() -> bool:
    """May the run actually clear a link? Default OFF = report only."""
    return (os.environ.get('SOURCE_LINK_CLEANUP_EXECUTE') or '') \
        .strip().lower() in _TRUTHY


def narrowed_accounts():
    """The comma list, lowercased. Empty tuple = the whole fleet."""
    raw = (os.environ.get('SOURCE_LINK_CLEANUP_ACCOUNTS') or '').strip()
    if not raw:
        return ()
    return tuple(sorted({
        part.strip().lower() for part in raw.split(',') if part.strip()
    }))


def _env_int(name, default, lo, hi):
    try:
        value = int((os.environ.get(name) or '').strip())
    except (TypeError, ValueError):
        return default
    return max(lo, min(value, hi))


# ---------------------------------------------------------------------------
# markers on the persistent disk
# ---------------------------------------------------------------------------

def _marker_dir():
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
    return os.path.join(_marker_dir(), '.source_link_cleanup_run_now')


def _day_claim_path():
    """The pre-app_state dot-file for the day claim (migration read only)."""
    return os.path.join(_marker_dir(), '.source_link_cleanup_day')


_RUN_NOW_KEY = 'run_now:source_link_cleanup'
_DAY_KEY = 'day_claim:source_link_cleanup'


def _cursor_path():
    """The pre-app_state cursor file. Read once, only to carry an old
    cursor into the table; nothing writes it any more."""
    return os.path.join(_marker_dir(), '.source_link_cleanup_cursor.json')


_CURSOR_KEY = 'cursor:source_link_cleanup'


def pending_run_now_token():
    """The run-now token if it has NOT been honoured yet, else ''."""
    token = (os.environ.get('SOURCE_LINK_CLEANUP_RUN_NOW') or '').strip()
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


def consume_run_now(token) -> bool:
    """Remember `token` so the same value never fires twice, across a
    restart included. False when it cannot be remembered -- then the
    caller must refuse rather than loop on every tick. Also False when
    another run already spent this very token."""
    if not token:
        return False
    try:
        import app_state
        return bool(app_state.claim(_RUN_NOW_KEY, str(token)))
    except Exception:
        return False


def claim_today(now_utc=None) -> bool:
    """Take tonight's run, once. False when it is already taken.

    The quiet band is six hours and the tick is minutes, so without this
    one enabled flag would sweep dozens of times a night and mail dozens
    of reports. Claimed before the work starts, because a run still
    going is exactly what the next tick must not start again.
    """
    day = (now_utc or datetime.utcnow()).strftime('%Y-%m-%d')
    try:
        import app_state
        app_state.migrate_legacy_file(_DAY_KEY, _day_claim_path())
        return bool(app_state.claim(_DAY_KEY, day))
    except Exception:
        # Cannot remember it, so cannot promise once-a-night. Refusing
        # here would mean never running at all, which is worse.
        return True


def read_cursor(executing=False):
    """Read fleet progress, including sources already checked in large families.

    `executing` is what THIS run is allowed to do. A family read by a
    report-only pass has had nothing fixed, so it must not count as done
    for a pass that can act -- otherwise flipping EXECUTE on skips
    everyone the dry run already walked and they keep their wrong links
    forever. Turning execute on therefore starts the pass over; turning
    it back off does not (an executed family really is finished).
    """
    try:
        import app_state
        app_state.migrate_legacy_json_file(_CURSOR_KEY, _cursor_path())
        data = app_state.get_json(_CURSOR_KEY)
        if isinstance(data, dict):
            done = data.get('done')
            seen = data.get('seen')
            was_executed = bool(data.get('executed'))
            if executing and not was_executed:
                return {'done': [], 'completed_at': '', 'executed': False,
                        'seen': {}}
            return {
                'done': [str(u) for u in done] if isinstance(done, list) else [],
                'completed_at': str(data.get('completed_at') or ''),
                'executed': was_executed,
                'seen': {
                    str(user_id): [str(marker) for marker in markers]
                    for user_id, markers in seen.items()
                    if isinstance(markers, list)
                } if isinstance(seen, dict) else {},
            }
    except Exception:
        pass
    return {'done': [], 'completed_at': '', 'executed': False, 'seen': {}}


def write_cursor(cursor) -> bool:
    try:
        import app_state
        app_state.set_json(_CURSOR_KEY, cursor)
        return True
    except Exception:
        return False


def reset_cursor() -> bool:
    """Start a fresh pass over the fleet."""
    return write_cursor({'done': [], 'completed_at': '', 'executed': False,
                         'seen': {}})


# ---------------------------------------------------------------------------
# budget -- one counter, checked before every call
# ---------------------------------------------------------------------------

class Budget:
    """Gmail-call and wall-clock ceiling for one night's run."""

    def __init__(self, max_calls=None, max_seconds=None, now=None,
                 clock=None):
        self.max_calls = _env_int('SOURCE_LINK_CLEANUP_MAX_GMAIL_CALLS',
                                  max_calls or DEFAULT_MAX_GMAIL_CALLS,
                                  1, 6000)
        self.max_seconds = _env_int('SOURCE_LINK_CLEANUP_MAX_SECONDS',
                                    max_seconds or DEFAULT_MAX_SECONDS,
                                    10, 5400)
        self.calls = 0
        self.started = now if now is not None else time.monotonic()
        # Wall clock, separate from the monotonic one, only so the hard
        # stop can be tested without waiting for 7am.
        self.clock = clock or (lambda: datetime.utcnow())
        self.stopped_by = ''

    def _elapsed(self):
        return time.monotonic() - self.started

    def can_spend(self, n=1) -> bool:
        if self.calls + n > self.max_calls:
            self.stopped_by = f'read cap ({self.max_calls} emails) reached'
            return False
        if self._elapsed() >= self.max_seconds:
            self.stopped_by = f'time limit ({self.max_seconds}s) reached'
            return False
        try:
            if self.clock().hour >= HARD_STOP_UTC_HOUR:
                self.stopped_by = 'the quiet window is ending'
                return False
        except Exception:
            pass
        return True

    def spend(self, n=1):
        self.calls += n

    def exhausted(self) -> bool:
        return bool(self.stopped_by)


# ---------------------------------------------------------------------------
# who is in scope
# ---------------------------------------------------------------------------

def eligible_users(db, accounts=None):
    """Active families, in a stable order, narrowed by the env list.

    An address in the narrow list that is not an active family is simply
    not returned -- narrowing can only ever subtract.
    """
    narrow = set(accounts if accounts is not None else narrowed_accounts())
    try:
        users = db.get_active_users() or []
    except Exception as e:                                # noqa: BLE001
        print(f'[source-link-cleanup] could not read the family list: {e}')
        return []

    out = []
    for u in users:
        uid = u.get('user_id') or u.get('id')
        email = (u.get('email') or '').strip()
        if not uid or not email:
            continue
        if narrow and email.lower() not in narrow:
            continue
        out.append({'user_id': str(uid), 'email': email})
    out.sort(key=lambda r: r['email'].lower())
    return out


def next_targets(db, cursor=None, accounts=None):
    """The families this pass has not read yet, in order."""
    cursor = cursor if cursor is not None else read_cursor()
    done = set(cursor.get('done') or [])
    return [u for u in eligible_users(db, accounts=accounts)
            if u['user_id'] not in done]


# ---------------------------------------------------------------------------
# the rows a family has that carry a link
# ---------------------------------------------------------------------------

def linked_rows(db, user_id, days=LOOKBACK_DAYS):
    """Stored rows carrying a source email id, both kinds.

    Same shape `plan_content_repairs` expects: id, label, child_name,
    source_email_id, kind. The child name rides along because the link
    check stopped counting a row's own kid pill as evidence on
    2026-09-04 -- a class-wide reminder never says the kid's name.
    """
    cutoff = db_portable.utc_stamp(days=int(max(1, days)))
    rows = []
    try:
        import sqlite3 as _sqlite3
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT event_id AS id, title AS label, child_name,
                          source_email_id, source_subject
                     FROM pending_events
                    WHERE user_id = ? AND created_at >= ?""",
                (user_id, cutoff))
            rows += [dict(r, kind='event') for r in cur.fetchall()]
            cur.execute(
                """SELECT item_id AS id, task AS label, child_name,
                          source_email_id, source_subject
                     FROM action_items
                    WHERE user_id = ? AND created_at >= ?""",
                (user_id, cutoff))
            rows += [dict(r, kind='action') for r in cur.fetchall()]
    except Exception as e:                                # noqa: BLE001
        print(f'[source-link-cleanup] could not read rows for {user_id}: {e}')
        return []
    return [r for r in rows if (r.get('source_email_id') or '').strip()]


# ---------------------------------------------------------------------------
# one family
# ---------------------------------------------------------------------------

def _source_marker(source_id):
    """Persist progress without writing Gmail message IDs to the cursor."""
    return hashlib.sha256(str(source_id or '').encode('utf-8')).hexdigest()[:24]


def clean_user(db, user, body_reader, budget, execute=False,
               max_ids=None, days=LOOKBACK_DAYS, seen=None):
    """Read one family's linked emails and clear what they do not support.

    `body_reader(user_id)` returns a `body_for(gmail_id) -> (subject,
    body[, sender])` callable, or None when Gmail is unreachable for
    that family -- a dead token is a skip, never a failure that stops
    the pass.

    Every fetch is charged to `budget` BEFORE it happens, so a family
    with 200 links cannot spend the whole night on its own.
    """
    import source_link_repair as slr

    out = {
        'email': user['email'], 'user_id': user['user_id'],
        'rows': 0, 'checked': 0, 'supported': 0, 'unsupported': 0,
        'insufficient': 0, 'unreadable': 0, 'left_for_next_time': 0,
        'cleared': 0, 'examples': [], 'skipped': '', 'complete': False,
        'seen': list(seen or []),
    }

    all_rows = linked_rows(db, user['user_id'], days=days)
    out['rows'] = len(all_rows)
    seen_markers = set(str(marker) for marker in (seen or []))
    rows = [row for row in all_rows
            if _source_marker(row.get('source_email_id')) not in seen_markers]
    if not rows:
        out['complete'] = True
        return out

    # A family whose mailbox will not open is DONE for this pass, not
    # carried. There is nothing here to read, the reconnect episode is
    # already telling them so, and holding them in the queue would keep
    # the pass open forever and mail a report about it every night.
    reader = None
    try:
        reader = body_reader(user['user_id'])
    except Exception as e:                                # noqa: BLE001
        out['skipped'] = f'could not open their mailbox: {e}'
        out['complete'] = True
        return out
    if reader is None:
        out['skipped'] = 'no Gmail connection'
        out['complete'] = True
        return out

    starved = []
    attempted = []

    def _budgeted(gid):
        # plan_content_repairs catches everything its reader raises and
        # counts the row unreadable, so an exception cannot carry "we ran
        # out of night" back out. Record it instead: a starved family is
        # never marked done, however few of its rows we managed to read.
        if not budget.can_spend():
            starved.append(gid)
            return None
        budget.spend()
        attempted.append(gid)
        return reader(gid)

    cap = max_ids or _env_int('SOURCE_LINK_CLEANUP_MAX_IDS_PER_USER',
                              DEFAULT_MAX_IDS_PER_USER, 1, 500)
    actions, stats = slr.plan_content_repairs(rows, _budgeted, max_ids=cap)

    out['checked'] = stats.get('checked', 0)
    out['supported'] = stats.get('supported', 0)
    out['unsupported'] = stats.get('unsupported', 0)
    out['insufficient'] = stats.get('insufficient', 0)
    out['unreadable'] = stats.get('unreadable', 0)
    out['left_for_next_time'] = stats.get('out_of_scope', 0)
    seen_markers.update(_source_marker(gid) for gid in attempted)
    out['seen'] = sorted(seen_markers)

    acting = [a for a in actions if a.get('verdict') in slr.ACTING_VERDICTS]
    out['cleared'] = len(acting)
    for a in acting[:4]:
        out['examples'].append({
            'row': (a.get('label') or '')[:90],
            # `opens` is the subject the button actually opens today.
            'opened': (a.get('opens') or a.get('claimed') or '')[:90],
        })

    if acting:
        try:
            slr.apply_repairs(db, user['user_id'], actions, execute=execute)
        except Exception as e:                            # noqa: BLE001
            out['skipped'] = f'could not save the change: {e}'
            return out

    # Done only when every linked row was actually READ. A family cut off
    # by the per-family cap, or by the night's budget, stays in the queue
    # for tomorrow -- marking it done here is how a family would be
    # silently skipped forever.
    if starved:
        out['skipped'] = budget.stopped_by or 'ran out of time'
    out['complete'] = not starved and out['left_for_next_time'] == 0
    return out


# ---------------------------------------------------------------------------
# the night's run
# ---------------------------------------------------------------------------

def run_cleanup(db, body_reader, execute=None, accounts=None,
                budget=None, max_ids=None, days=LOOKBACK_DAYS,
                cursor=None, save_cursor=True):
    """Walk families until the budget is spent. Returns a result dict.

    Writes nothing unless `execute` (or the env flag) is on; the default
    run reports every link it would clear and changes nothing.
    """
    execute = execute_enabled() if execute is None else bool(execute)
    budget = budget if budget is not None else Budget()
    cursor = cursor if cursor is not None else read_cursor(executing=execute)
    # Stamped so the NEXT run can tell a report-only pass from one that
    # actually fixed the links it found.
    cursor['executed'] = bool(cursor.get('executed')) or execute

    targets = next_targets(db, cursor=cursor, accounts=accounts)
    result = {
        'executed': execute,
        'families': [],
        'families_left': len(targets),
        'stopped_by': '',
        'fleet_complete': False,
        'emails_read': 0,
    }

    if not targets:
        result['fleet_complete'] = True
        if not cursor.get('completed_at'):
            cursor['completed_at'] = datetime.utcnow().isoformat(
                timespec='seconds') + 'Z'
            if save_cursor:
                write_cursor(cursor)
        return result

    done = list(cursor.get('done') or [])
    seen_by_user = dict(cursor.get('seen') or {})
    for user in targets:
        if not budget.can_spend():
            break
        row = clean_user(db, user, body_reader, budget, execute=execute,
                         max_ids=max_ids, days=days,
                         seen=seen_by_user.get(user['user_id']))
        result['families'].append(row)
        if row.get('complete'):
            done.append(user['user_id'])
            seen_by_user.pop(user['user_id'], None)
        else:
            seen_by_user[user['user_id']] = list(row.get('seen') or [])
        if budget.exhausted():
            break

    cursor['done'] = done
    cursor['seen'] = seen_by_user
    if save_cursor:
        write_cursor(cursor)

    result['emails_read'] = budget.calls
    result['stopped_by'] = budget.stopped_by
    remaining = next_targets(db, cursor=cursor, accounts=accounts)
    result['families_left'] = len(remaining)
    result['fleet_complete'] = not remaining
    if result['fleet_complete'] and not cursor.get('completed_at'):
        cursor['completed_at'] = datetime.utcnow().isoformat(
            timespec='seconds') + 'Z'
        if save_cursor:
            write_cursor(cursor)
    return result


# ---------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------

def build_report(result):
    """Plain English. What was read, what would change, what is left."""
    fams = result.get('families') or []
    read = sum(f.get('checked', 0) for f in fams)
    clearing = sum(f.get('cleared', 0) for f in fams)
    executed = result.get('executed')

    # A receipt, not a decision. Founder 2026-09-05, on the first
    # report-only run: "i dont want to review it. i want you to fix it."
    # So the mail says what was fixed and never asks for a verdict.
    if executed:
        subject = ('Old digest links: fixed %d of %d checked'
                   % (clearing, read))
    else:
        subject = ('Old digest links: %d of %d would be cleared (nothing '
                   'changed yet)' % (clearing, read))

    lines = []
    if executed:
        lines.append('We checked %d old "See email" links and fixed the %d '
                     'that were opening the wrong message. Nothing needs '
                     'you.' % (read, clearing))
    else:
        lines.append('We checked %d old "See email" links. %d of them open '
                     'a message that does not mention what the row says.'
                     % (read, clearing))
        lines.append('Nothing was changed yet.')
    lines.append('')
    lines.append('A fixed link is not a deleted row. The row stays exactly '
                 'as it is and its button becomes a search for the subject, '
                 'which is where it pointed before we started guessing.')
    lines.append('')

    for f in fams:
        head = '%s: %d checked, %d %s' % (
            f.get('email', '?'), f.get('checked', 0), f.get('cleared', 0),
            'fixed' if executed else 'would clear')
        if f.get('skipped'):
            head += ' (stopped: %s)' % f['skipped']
        if f.get('left_for_next_time'):
            head += ' (%d links left for tomorrow)' % f['left_for_next_time']
        lines.append(head)
        for ex in f.get('examples') or []:
            lines.append('    "%s" was opening "%s"' %
                         (ex.get('row', ''), ex.get('opened', '')))
    lines.append('')
    lines.append('Examples only, so you can see the shape of it. There is '
                 'nothing here to approve.')
    lines.append('')

    if result.get('fleet_complete'):
        lines.append('Every family has now been read. Nothing is left, so '
                     'this stops here and you will not get another one.')
    else:
        lines.append('%d families still to read. The next one runs tomorrow '
                     'overnight.' % result.get('families_left', 0))
    if result.get('stopped_by'):
        lines.append('Tonight stopped early: %s.' % result['stopped_by'])

    return subject, '\n'.join(lines)


def _render_html(text):
    body = (text or '').replace('&', '&amp;').replace('<', '&lt;')
    return ('<div style="font-family:-apple-system,Segoe UI,sans-serif;'
            'white-space:pre-wrap;line-height:1.5">%s</div>' % body)


def send_cleanup_report(db, body_reader, send_fn=None, *, explicit=False,
                        **kwargs):
    """Run the pass and send only an explicit or material report.

    Intermediate progress and a successful automatic completion are recorded
    in the run result.  A failed or incomplete family remains an operational
    problem and still alerts the founder.  The manual caller can request the
    full report with ``explicit=True``.
    """
    result = run_cleanup(db, body_reader, **kwargs)
    if not result.get('families'):
        # Nothing was read -- either the fleet is done or the budget was
        # gone before the first family. Neither is worth an email.
        result['sent'] = False
        return result

    # Intermediate dry-run receipts created most of the founder's alert
    # volume while asking for no decision. Keep progress in the job result;
    # email only the one completion receipt or a run that stopped in error.
    has_failure = bool(
        result.get('stopped_by')
        or any(f.get('skipped') for f in result.get('families') or []))
    if not result.get('fleet_complete') and not has_failure:
        subject, text = build_report(result)
        result['subject'] = subject
        result['text'] = text
        result['sent'] = False
        return result

    subject, text = build_report(result)
    result['subject'] = subject
    result['text'] = text

    # Passing a sender is itself an explicit/manual request in the legacy
    # test and admin seams.  The scheduled watchdog leaves it unset.
    explicit = bool(explicit or send_fn is not None)
    if not explicit and not has_failure:
        result['sent'] = False
        result['reason'] = 'routine cleanup result recorded'
        return result

    to = (os.environ.get('NOTIFY_EMAIL') or 'alixgrosbard@gmail.com').strip() \
        or 'alixgrosbard@gmail.com'
    try:
        from founder_ops import send_founder_alert

        # Keep the old two-argument callback contract for focused/manual
        # callers while routing the actual production path through the
        # durable founder queue.
        sender = None
        if send_fn is not None:
            def sender(**payload):
                return send_fn(payload.get('subject') or subject,
                               payload.get('text_body') or text)
        issue_parts = []
        for family in result.get('families') or []:
            if family.get('skipped') or family.get('left_for_next_time'):
                issue_parts.append('{}:{}:{}'.format(
                    family.get('user_id') or family.get('email') or '?',
                    family.get('skipped') or '',
                    family.get('left_for_next_time') or 0))
        if result.get('stopped_by'):
            issue_parts.append('run:' + str(result['stopped_by']))
        fingerprint = hashlib.sha256(
            '|'.join(sorted(issue_parts)).encode('utf-8')).hexdigest()[:16]
        key_prefix = 'manual' if explicit else 'automatic'
        stamp = (datetime.utcnow().isoformat(timespec='microseconds')
                 if explicit else datetime.utcnow().strftime('%Y-%m-%d'))
        incident_key = 'source-link-cleanup:{}:{}:{}'.format(
            key_prefix, stamp, fingerprint)
        queued = send_founder_alert(
            subject, text, recipient=to, db=db, html_body=_render_html(text),
            kind='source_link_cleanup',
            incident_key=incident_key,
            sender=sender)
        if isinstance(queued, dict):
            result.update({k: v for k, v in queued.items()
                           if k not in ('subject', 'text')})
        status = queued.get('status') if isinstance(queued, dict) else None
        result['sent'] = status == 'submitted'
        if status != 'submitted':
            result['reason'] = 'founder alert ' + str(status or 'failed')
            if status == 'failed':
                result['send_error'] = str(queued.get('error') or
                                           'founder alert queue failed')
    except Exception as e:                                # noqa: BLE001
        print(f'[source-link-cleanup] report send failed: {e}')
        result['sent'] = False
    return result


# ---------------------------------------------------------------------------
# the tick -- what the watchdog sweep calls
# ---------------------------------------------------------------------------

def maybe_run(db, body_reader, now_utc=None, send_fn=None):
    """One tick. Returns a short dict saying what happened and why.

    Order matters: the token is PEEKED before the clock so a token set
    during the day is not eaten by a tick that the quiet window refuses,
    and it is SPENT only once the clock has let us through.
    """
    if not cleanup_enabled():
        return {'ran': False, 'reason': 'off'}

    token = pending_run_now_token()

    try:
        from digest_qa import quiet_window_state
        # (allowed, reason) -- a pure function of the clock.
        quiet, why = quiet_window_state(now_utc)
        quiet, why = bool(quiet), str(why or '')
    except Exception:
        quiet, why = False, 'could not read the quiet window'

    # The window is ABSOLUTE. The token is not a bypass -- it only lets a
    # second run happen on a night whose claim is already spent. This job
    # is the exact shape that took the site down during the 7am wave on
    # 2026-08-26, and a token set at noon must wait for the quiet band
    # rather than fire into it.
    if not quiet:
        return {'ran': False, 'reason': why or 'outside the quiet window'}

    if token and not consume_run_now(token):
        # Cannot remember it, so it would fire on every tick.
        return {'ran': False, 'reason': 'could not record the run-now token'}

    if not token and not claim_today(now_utc):
        return {'ran': False, 'reason': 'already ran tonight'}

    cursor = read_cursor(executing=execute_enabled())
    if not next_targets(db, cursor=cursor):
        return {'ran': False, 'reason': 'every family has been read'}

    result = send_cleanup_report(db, body_reader, send_fn=send_fn)
    print('[source-link-cleanup] families=%d read=%d cleared=%d left=%d%s'
          % (len(result.get('families') or []),
             result.get('emails_read', 0),
             sum(f.get('cleared', 0) for f in result.get('families') or []),
             result.get('families_left', 0),
             '' if result.get('executed') else ' (report only)'))
    result['ran'] = True
    return result
