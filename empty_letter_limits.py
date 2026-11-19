"""Stop paying again and again for the same empty-letter look-back.

When a family's letter comes up with zero rows, the build re-reads their
Gmail back to May 1 (hundreds of emails, several large paid writer calls
and paid picture reads). If that is still empty the letter is held and
never mailed, and the scheduler's catch-up loop then started a brand-new
build every 30 minutes, each one repeating the whole re-read. On Nov 14-15,
2026 one family was rebuilt about 25 times in 30 hours that way.

An empty letter is STILL never mailed. This module only limits the
spending:

* a look-back that found nothing is not repeated that local day
  (`rescue_done_today` / `mark_rescue_done`);
* catch-up may start one quick retry after the first held-empty build,
  then waits at least `RETRY_GAP_HOURS` between further tries and stops
  for the day after `MAX_EMPTY_BUILDS_PER_DAY` held builds
  (`record_hold` / `catch_up_must_wait`).

Every read fails OPEN (an unreadable marker means "run as before") and no
function here ever raises.

Kill switch `EMPTY_LETTER_RETRY_LIMITS`, read at call time. Unset = ON;
`0/false/no/off` = the old behaviour. Founder approved 2026-11-18.

SUNSET: permanent cost floor; retire the switch after two clean weeks with
no family left without a letter because of it, keep the rule.
"""
import json
import os
from datetime import datetime, timedelta, timezone

MAX_EMPTY_BUILDS_PER_DAY = 4
RETRY_GAP_HOURS = 3

_OFF = ('0', 'false', 'no', 'off')


def enabled():
    return (os.environ.get('EMPTY_LETTER_RETRY_LIMITS') or '').strip().lower() \
        not in _OFF


def _rescue_key(user_id, day_iso):
    return f'empty_letter:rescue_done:{user_id}:{day_iso}'


def _hold_key(user_id, day_iso):
    return f'empty_letter:holds:{user_id}:{day_iso}'


def rescue_done_today(user_id, day_iso):
    """True when the full look-back already ran for this family today."""
    try:
        import app_state
        return bool(app_state.get(_rescue_key(user_id, day_iso)))
    except Exception as exc:
        print(f'[empty-letter] rescue marker unreadable (running it): {exc}')
        return False


def mark_rescue_done(user_id, day_iso):
    try:
        import app_state
        app_state.set(_rescue_key(user_id, day_iso), '1')
    except Exception as exc:
        print(f'[empty-letter] could not remember the look-back ran: {exc}')


def _read_holds(user_id, day_iso):
    import app_state
    raw = app_state.get(_hold_key(user_id, day_iso))
    if not raw:
        return 0, None
    data = json.loads(raw)
    count = int(data.get('count') or 0)
    last = datetime.fromisoformat(str(data.get('last')))
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return count, last


def record_hold(user_id, day_iso, now_utc=None):
    """Count one more build held empty for this family today."""
    try:
        import app_state
        now = now_utc or datetime.now(timezone.utc)
        try:
            count, _last = _read_holds(user_id, day_iso)
        except Exception:
            count = 0
        app_state.set(_hold_key(user_id, day_iso), json.dumps(
            {'count': count + 1, 'last': now.isoformat()}))
    except Exception as exc:
        print(f'[empty-letter] could not record the held build: {exc}')


def catch_up_must_wait(user_id, day_iso, now_utc=None):
    """(wait, reason). Fails open to (False, '')."""
    try:
        if not enabled():
            return False, ''
        count, last = _read_holds(user_id, day_iso)
        if count <= 0 or last is None:
            return False, ''
        now = now_utc or datetime.now(timezone.utc)
        if count >= MAX_EMPTY_BUILDS_PER_DAY:
            return True, (f'{count} letters were already held empty today; '
                          f'not trying again until tomorrow')
        if count >= 2 and now - last < timedelta(hours=RETRY_GAP_HOURS):
            return True, (f'{count} letters held empty today, the last one '
                          f'under {RETRY_GAP_HOURS} hours ago; waiting')
        return False, ''
    except Exception as exc:
        print(f'[empty-letter] catch-up limit unreadable (allowing): {exc}')
        return False, ''
