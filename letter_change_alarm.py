"""Automatic changes to letters: count every one, and shout when they spike.

Founder 2026-10-05, after the date check (date_proof.py) moved two January
ski lessons onto a past day and erased about 70 real dates between Sept 30
and Oct 4: "the quality checker should've noticed all of a sudden a ton of
date to be confirmed." Nothing did, because every quality check reads what a
letter PRINTS, and an erased date leaves nothing to read: the row simply
vanished. The only place the damage was written down was a log line.

So a step that changes a letter after the writer wrote it records what it
did here (one digest_quality_events row per letter build, kind
``letter_changes``). Two readers:

* ``run_alarm_tick`` (every 30 minutes): if today's ACTING changes cross the
  alarm line, the founder gets one email that same hour, once per day.
* ``evaluate`` feeds the morning Business Report, which leads with the alarm
  when there is one and always says how many dates were changed yesterday.

Alarm line, on purpose simple: a day is an alarm when one letter lost or
moved PER_LETTER_ALARM or more dates, or when the day's total is at least
ALARM_MIN_ROWS and SPIKE_FACTOR times the usual day (the last BASELINE_DAYS).
A step running in watch-only (shadow) mode changes nothing a parent sees, so
it is reported as "would have" and never sounds the alarm.

Kill switch LETTER_CHANGE_ALARM (unset = ON; ``0`` stops the email, the
report line stays). SUNSET: permanent; this is the tripwire for every future
step that edits a letter, not a rollout.
"""
import json
import os
from datetime import date, datetime, timedelta, timezone

KIND = 'letter_changes'
ALARM_MIN_ROWS = 10
SPIKE_FACTOR = 3
PER_LETTER_ALARM = 5
BASELINE_DAYS = 7
EXAMPLES_PER_LETTER = 5

_NAMES = {'date_check': 'the date check',
          'second_read': 'the second read of dates and times'}


def alarm_enabled():
    raw = (os.environ.get('LETTER_CHANGE_ALARM') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _bucket(change):
    """A dropped detail is not a moved date. ``now`` empty means a date
    was erased. Anything else that changed a date or a time is a move."""
    reason = str(change[4] or '')
    now = change[3]
    if reason.startswith('drop_detail') or now in ('(dropped)', '(detail dropped)'):
        return 'dropped'
    if now:
        return 'moved'
    return 'removed'


def record(db, user_id, user_email, changer, mode, changes, live=True):
    """Write what one letter build changed. ``changes`` is a list of
    (kind, title, was, now, reason, where); ``now`` None means the date was
    erased. A dropped detail sentence is counted on its own, not as a
    moved date. Writes nothing when nothing changed. Fail-open."""
    changes = [c for c in (changes or []) if c]
    if not changes or db is None or not hasattr(db, 'log_quality_event'):
        return False
    moved = sum(1 for c in changes if _bucket(c) == 'moved')
    dropped = sum(1 for c in changes if _bucket(c) == 'dropped')
    removed = len(changes) - moved - dropped
    payload = {
        'changer': changer,
        'mode': 'act' if mode == 'act' else 'shadow',
        'live': bool(live),
        'moved': moved,
        'removed': removed,
        'dropped': dropped,
        'examples': [{'title': str(c[1])[:60], 'was': c[2], 'now': c[3]}
                     for c in changes[:EXAMPLES_PER_LETTER]],
    }
    try:
        db.log_quality_event(user_id=user_id, user_email=user_email,
                             kind=KIND, detail=json.dumps(payload, sort_keys=True),
                             severity='info')
        return True
    except Exception as exc:  # noqa: BLE001
        print(f'[letter-changes] record skipped (non-fatal): {exc}')
        return False


def _parse_ts(raw):
    try:
        return datetime.strptime(str(raw)[:19], '%Y-%m-%d %H:%M:%S').replace(
            tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _rows(db, start, end):
    """Live letter_changes rows created in [start, end) (UTC datetimes)."""
    if not hasattr(db, 'get_quality_events_for_days'):
        return []
    days, d = [], start.date()
    while d <= end.date():
        days.append(d.isoformat())
        d += timedelta(days=1)
    out = []
    for row in db.get_quality_events_for_days(days, [KIND]) or []:
        ts = _parse_ts(row.get('created_at'))
        if ts is None or not (start <= ts < end):
            continue
        try:
            detail = json.loads(row.get('detail') or '{}')
        except (TypeError, ValueError):
            continue
        if not detail.get('live', True):
            continue
        out.append(dict(detail, user_id=row.get('user_id'),
                        user_email=row.get('user_email')))
    return out


def summarize(rows):
    """Totals per (changer, mode)."""
    out = {}
    for r in rows:
        key = (r.get('changer') or 'unknown', r.get('mode') or 'act')
        s = out.setdefault(key, {'moved': 0, 'removed': 0, 'dropped': 0,
                                 'letters': 0, 'families': set(), 'worst': None,
                                 'examples': []})
        n = (int(r.get('moved') or 0) + int(r.get('removed') or 0)
             + int(r.get('dropped') or 0))
        s['moved'] += int(r.get('moved') or 0)
        s['removed'] += int(r.get('removed') or 0)
        s['dropped'] += int(r.get('dropped') or 0)
        s['letters'] += 1
        s['families'].add(r.get('user_id'))
        if s['worst'] is None or n > s['worst'][0]:
            s['worst'] = (n, r.get('user_email') or r.get('user_id') or '')
        for ex in r.get('examples') or []:
            if len(s['examples']) < 5:
                s['examples'].append(ex)
    return out


def evaluate(db, start, end):
    """Summary and alarm verdict for [start, end), against the
    BASELINE_DAYS before it. Fail-open: an unreadable store reads as
    'unavailable', never as 'no changes'."""
    try:
        today = summarize(_rows(db, start, end))
        base_rows = _rows(db, start - timedelta(days=BASELINE_DAYS), start)
    except Exception as exc:  # noqa: BLE001
        print(f'[letter-changes] read failed (fail-open): {exc}')
        return {'status': 'unavailable'}
    base = summarize(base_rows)
    alarms = []
    for (changer, mode), s in sorted(today.items()):
        if mode != 'act':
            continue
        total = s['moved'] + s['removed'] + s.get('dropped', 0)
        b = base.get((changer, mode)) or {}
        usual = (int(b.get('moved') or 0) + int(b.get('removed') or 0)
                 + int(b.get('dropped') or 0)) / BASELINE_DAYS
        worst_n, worst_who = s['worst'] or (0, '')
        name = _NAMES.get(changer, changer)
        if worst_n >= PER_LETTER_ALARM:
            alarms.append(f'{name} changed {worst_n} dates in one letter '
                          f'({worst_who}).')
        if total >= ALARM_MIN_ROWS and total >= SPIKE_FACTOR * usual:
            alarms.append(f'{name} changed {total} dates in {s["letters"]} '
                          f'letters, against about {round(usual)} on a usual day.')
    return {'status': 'complete', 'summary': today, 'alarms': alarms}


def lines(result):
    """Business Report lines. Always says something."""
    if not isinstance(result, dict) or result.get('status') != 'complete':
        return ["We couldn't count the automatic changes to letters this time."]
    out = [f'ALARM: {a} Check those letters today.' for a in result['alarms']]
    summary = result.get('summary') or {}
    if not summary:
        out.append('No automatic step moved or erased a date in any letter.')
        return out
    for (changer, mode), s in sorted(summary.items()):
        name = _NAMES.get(changer, changer).capitalize()
        verb = 'changed' if mode == 'act' else 'would have changed (watch-only, letters untouched)'
        dropped = int(s.get('dropped') or 0)
        detail = (f', {dropped} detail{"s" if dropped != 1 else ""} dropped'
                  if dropped else '')
        out.append(f'{name} {verb} {s["moved"] + s["removed"] + dropped} dates in '
                   f'{s["letters"]} letters for {len(s["families"])} families: '
                   f'{s["moved"]} moved, {s["removed"]} erased{detail}.')
        for ex in s['examples'][:3]:
            out.append(f'  e.g. "{ex.get("title")}" {ex.get("was")} -> '
                       f'{ex.get("now") or "no date"}')
    return out


def run_alarm_tick(db, now=None):
    """Email the founder once per UTC day when today's changes cross the
    alarm line. Returns a small status dict."""
    if not alarm_enabled():
        return {'status': 'disabled'}
    now = now or datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    result = evaluate(db, start, now + timedelta(seconds=1))
    if result.get('status') != 'complete' or not result['alarms']:
        return {'status': result.get('status'), 'alarms': 0}
    key = f'letter_change_alarm:{start.date().isoformat()}'
    try:
        if not db.claim_app_state(key, 'sent'):
            return {'status': 'already_sent', 'alarms': len(result['alarms'])}
    except Exception as exc:  # noqa: BLE001
        print(f'[letter-changes] claim failed, not sending: {exc}')
        return {'status': 'claim_failed'}
    body = '\n'.join(
        ['An automatic step is changing a lot of dates in letters today.', '']
        + lines(result)
        + ['', 'If this is wrong, stop the second read from changing letters '
           '(set DATE_SECOND_READ to shadow) and turn the date check back to '
           'watch-only (unset LETTER_DATE_PROOF), then read the delivered letters.'])
    try:
        from notifications import send_alert_email
        send_alert_email('[DailyNest] Letters are having dates changed or erased',
                         body, db=db, kind='incident', incident_key=key)
    except Exception as exc:  # noqa: BLE001
        print(f'[letter-changes] alarm email failed: {exc}')
        return {'status': 'send_failed', 'alarms': len(result['alarms'])}
    print(f'[letter-changes] ALARM sent: {result["alarms"]}')
    return {'status': 'sent', 'alarms': len(result['alarms'])}
