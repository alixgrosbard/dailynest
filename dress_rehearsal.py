"""Dress rehearsal: build each family's letter an hour early, grade it,
fix what's wrong, then let the real send read the fixed store.

Founder, 2026-08-25: "test it after it ships so we're not surprised by
letter quality at the same time customers see it." Then 2026-08-26: "we
need a way for it to fix items so they don't persist into the next
Digest. Better yet it should be fixed before the Digest goes out. You can
start building an hour before send time so you have time."

So the rehearsal runs on each family's OWN clock, roughly an hour before
their send: write the letter for real (same engine, same inbox, same
model) with `persist=False`, grade the finished HTML with
`letter_grader`, repair the stored rows the findings point at
(`letter_repair` — recoverable hides only, never a delete), and email one
plain-English report card. The real send an hour later reads the repaired
store, so the fix lands in the letter the parent actually opens.

Nothing here sends to a customer. The rehearsal letter is thrown away;
only the repairs persist, and every repair is one tap recoverable from
the letter's own "Left out" footer.

Flag: DRESS_REHEARSAL_ENABLED (default OFF) for the scheduled run. The
repairs are separately gated on LETTER_REPAIR_ENABLED, so a rehearsal can
report proposed fixes for a while before it is allowed to make them.
SUNSET: retire when the ship gate (frozen-inbox exam) plus this rehearsal
are the only quality surfaces and the nightly spot-check is deleted — or
keep as the never-run kill switch.
"""

from __future__ import annotations

import os
import re
import threading
import hashlib
from datetime import datetime, timedelta, timezone

# A rehearsal is a full model call per family, so each batch is capped
# and ordered founder-first. The cap sizes ONE batch — it is applied
# after the who-is-due filter, never before it. Env may narrow, never
# widen.
DEFAULT_MAX_FAMILIES = 6
REHEARSAL_WINDOW_DAYS = 2

# How long before a family's own send time we rehearse. An hour is the
# founder's number: enough time to write the letter, grade it, repair the
# store, and have the real send read the repaired rows.
LEAD_MINUTES = 60
# The tick runs every 15 minutes, so accept a send landing anywhere in
# this band to avoid missing one between ticks.
LEAD_BAND_MINUTES = 20


def dress_rehearsal_enabled() -> bool:
    v = (os.environ.get('DRESS_REHEARSAL_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _max_families() -> int:
    try:
        n = int((os.environ.get('DRESS_REHEARSAL_MAX') or '').strip())
    except (TypeError, ValueError):
        return DEFAULT_MAX_FAMILIES
    return max(1, min(n, 25))


def rehearsal_pool(db=None) -> list:
    """Every family we may rehearse, founder first. NOT capped.

    The pool is whoever is really on 2.0. Env DRESS_REHEARSAL_ACCOUNTS
    may only NARROW it.

    This is what `due_now` scans. Capping here instead would mean only
    the alphabetically-first few families were ever candidates for the
    clock check, so everyone below them in the alphabet could never be
    found due however close their send was.
    """
    pool = []
    try:
        import oneshot_qa
        pool = list(oneshot_qa.live_roster_emails(db) or [])
    except Exception:
        pool = []
    if not pool:
        try:
            import oneshot_digest
            pool = sorted(oneshot_digest.LIVE_ALLOWLIST)
        except Exception:
            return []

    raw = (os.environ.get('DRESS_REHEARSAL_ACCOUNTS') or '').strip()
    if raw:
        wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
        pool = [e for e in pool if (e or '').lower() in wanted]

    founder = 'alixgrosbard@gmail.com'
    return sorted(pool, key=lambda e: ((e or '').lower() != founder, e))


def rehearsal_roster(db=None) -> list:
    """One batch of the pool, founder first. Used by the run-now trigger
    and the on-demand hatch, which rehearse whoever they are handed
    rather than whoever is close to their send."""
    return rehearsal_pool(db)[:_max_families()]


def _marker_dir():
    """Where we remember what we have already done. On the Render disk
    when we have one, /tmp otherwise."""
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
    """The pre-app_state dot-file for the run-now token. Read once, only to
    carry an old value into the table; nothing writes it any more."""
    return os.path.join(_marker_dir(), '.dress_rehearsal_run_now')


def _claim_marker_path():
    """The pre-app_state dot-file listing sends already rehearsed. Read
    once, only to carry them into the table."""
    return os.path.join(_marker_dir(), '.dress_rehearsal_claimed')


_RUN_NOW_KEY = 'run_now:dress_rehearsal'
_CLAIM_KEY_PREFIX = 'day_claim:dress_rehearsal:'
_CLAIMS_MIGRATED_KEY = 'migrated:dress_rehearsal_claims'
# One claim row is written per rehearsal send (~50 a day), so old ones are
# swept out, at most once a day. A claim only matters while its send time is
# still ahead or just past; two weeks is far beyond that.
_PRUNE_DAY_KEY = 'day_claim:dress_rehearsal_prune'
CLAIM_KEEP_DAYS = 14


def run_now_requested() -> bool:
    """Did someone ask for a run right now?

    DRESS_REHEARSAL_RUN_NOW is a free-text token. Change it to any new
    value in the Render dashboard and the next tick rehearses the whole
    roster immediately, whatever the clock says. The token we honoured is
    remembered in the database (app_state), so the SAME value never fires
    twice — a restart does not spend a second run.
    """
    token = (os.environ.get('DRESS_REHEARSAL_RUN_NOW') or '').strip()
    if not token:
        return False
    try:
        import app_state
        app_state.migrate_legacy_file(_RUN_NOW_KEY, _token_marker_path())
        if app_state.get(_RUN_NOW_KEY) == token:
            return False
        return bool(app_state.claim(_RUN_NOW_KEY, token))
    except Exception:
        # If we cannot remember it, refuse rather than loop on every tick.
        return False


_WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


def send_schedule_for(db, user):
    """The clock the real send actually reads.

    `scheduler._schedule_household_digest` builds every digest cron off
    the HOUSEHOLD row, not the user row. The two can disagree — a
    partner's own row is never synced to the household, and only the
    primary's is copied across on boot. Timing a rehearsal off the user
    row can therefore be hours wrong for the letter it is rehearsing.

    Returns (digest_time, timezone, frequency, days), falling back to the
    user row whenever the household is missing or unreadable.
    """
    user = user or {}
    household = None
    hh_id = user.get('household_id')
    if db is not None and hh_id:
        try:
            household = db.fetch_household(hh_id)
        except Exception:
            household = None
    src = household or user
    return (
        src.get('digest_time') or user.get('digest_time') or '',
        src.get('timezone') or user.get('timezone') or 'America/New_York',
        src.get('digest_frequency') or 'daily',
        src.get('digest_days') or 'everyday',
    )


def _sends_on(day, frequency, days):
    key = _WEEKDAYS[day.weekday()]
    if frequency == 'weekly':
        return key == (days if days in _WEEKDAYS else 'mon')
    if days == 'weekdays':
        return key in ('mon', 'tue', 'wed', 'thu', 'fri')
    return True


def next_send_at(user, now=None, db=None):
    """When this account's next letter actually goes out, in their own
    timezone. None when we cannot tell — and an unknown time is never
    treated as due.
    """
    now = now or datetime.now(timezone.utc)
    raw_time, tz_name, frequency, days = send_schedule_for(db, user)
    # Twice-daily stores "07:00,19:00"; the cron's primary job is the first.
    raw = (raw_time or '').split(',')[0].strip()
    if not raw:
        return None
    try:
        import pytz
        tz = pytz.timezone(tz_name)
    except Exception:
        return None
    try:
        hh, mm = (int(x) for x in raw.split(':')[:2])
    except (TypeError, ValueError):
        return None
    try:
        local_now = now.astimezone(tz)
        import digest_recovery
        target = digest_recovery.localize_wall(
            tz, local_now.date(), hh, mm)
        if target < local_now:
            target = digest_recovery.localize_wall(
                tz, local_now.date() + timedelta(days=1), hh, mm)
        # A weekday-only or weekly household gets no letter on the days
        # in between, so there is nothing there to rehearse.
        for _ in range(7):
            if _sends_on(target, frequency, days):
                return target
            target = digest_recovery.localize_wall(
                tz, target.date() + timedelta(days=1), hh, mm)
        return None
    except Exception:
        return None


def minutes_until_send(user, now=None, db=None):
    """How many minutes until this account's next scheduled letter."""
    now = now or datetime.now(timezone.utc)
    target = next_send_at(user, now=now, db=db)
    if target is None:
        return None
    try:
        return int((target - now).total_seconds() // 60)
    except Exception:
        return None


def _claim_key(email, target):
    return f"{(email or '').strip().lower()}|{target.strftime('%Y-%m-%dT%H:%M')}"


def _migrate_legacy_claims(app_state):
    """Carry the sends the old dot-file says were rehearsed into the table,
    once, so a send rehearsed before this shipped is not rehearsed again."""
    if app_state.get(_CLAIMS_MIGRATED_KEY) is not None:
        return
    try:
        with open(_claim_marker_path(), encoding='utf-8') as f:
            keys = [line.strip() for line in f if line.strip()]
    except Exception:
        keys = []
    for key in keys:
        app_state.claim(_CLAIM_KEY_PREFIX + key, '1')
    app_state.set(_CLAIMS_MIGRATED_KEY, '1')


def _prune_old_claims(app_state):
    """Delete rehearsal claims older than CLAIM_KEEP_DAYS, once a day.

    Never lets a failure reach the caller: a rehearsal must not be stopped
    by housekeeping. The day is claimed first, so a prune that fails waits
    for tomorrow rather than retrying on every claim.
    """
    try:
        today = datetime.utcnow().strftime('%Y-%m-%d')
        if app_state.claim(_PRUNE_DAY_KEY, today):
            app_state.prune(_CLAIM_KEY_PREFIX, CLAIM_KEEP_DAYS)
    except Exception:
        pass


def claim_rehearsal(email, target):
    """Take this family's next send, once. False if it is already taken.

    A 40-minute band and a 15-minute tick means the same family sits in
    the band for three ticks in a row, and a batch of rehearsals runs
    longer than the gap between ticks — so without this the same letter
    is written three times and three report cards go out. Claimed when
    handed out rather than when finished, because a rehearsal still
    running is exactly what the next tick must not start again.
    """
    key = _claim_key(email, target)
    try:
        import app_state
        _migrate_legacy_claims(app_state)
        _prune_old_claims(app_state)
        # One row per send, taken atomically: of two ticks asking at once,
        # only one is handed the family.
        return bool(app_state.claim(_CLAIM_KEY_PREFIX + key, '1'))
    except Exception:
        # Cannot remember it, so cannot promise it runs once. Refusing
        # here would mean never rehearsing at all, which is worse.
        return True


_in_flight = threading.Event()


def rehearsal_in_flight() -> bool:
    return _in_flight.is_set()


def due_now(db, emails=None, now=None, lead=LEAD_MINUTES,
            band=LEAD_BAND_MINUTES, claim=True):
    """Who is about an hour out from their letter right now.

    Scans the WHOLE pool and caps afterwards. The cap sizes one batch;
    it must never decide who is a candidate, or families further down the
    alphabet can never be found due.

    `claim=False` for a read-only look: the default takes each family's
    send so the next tick cannot start it a second time.
    """
    now = now or datetime.now(timezone.utc)
    # Every tick runs in its own thread and a batch outlasts the gap
    # between ticks, so without this the batches stack on top of each
    # other and compete for the same one worker.
    if claim and rehearsal_in_flight():
        return []
    pool = emails if emails is not None else rehearsal_pool(db)
    out = []
    for em in pool:
        if len(out) >= _max_families():
            break
        try:
            user = db.get_user_by_email(em)
        except Exception:
            continue
        if not user:
            continue
        target = next_send_at(user, now=now, db=db)
        if target is None:
            continue
        mins = int((target - now).total_seconds() // 60)
        if not (lead - band <= mins <= lead + band):
            continue
        if claim and not claim_rehearsal(em, target):
            continue
        out.append(em)
    return out


def _roster_names(db, user_id) -> list:
    try:
        kids = db.get_user_children(user_id) or []
    except Exception:
        return []
    names = []
    for k in kids:
        first = ((k.get('name') or '').strip().split() or [''])[0]
        if first:
            names.append(first)
    return names


def rehearse_one(db, email, days=REHEARSAL_WINDOW_DAYS, repair=None):
    """Write one family's letter for real, grade it, repair the store.

    The rehearsal letter itself is thrown away (`persist=False`, never
    sent). What persists is the repairs — recoverable hides and cleared
    kid labels on the stored rows the findings point at — so the real
    send an hour later builds from a fixed store.

    `repair=None` follows LETTER_REPAIR_ENABLED; pass False to grade
    without touching anything. Never raises.
    """
    out = {'email': email, 'ok': False, 'subject': '', 'rows': 0,
           'fails': 0, 'warns': 0, 'findings': [], 'error': '',
           'artifact': '', 'fixed': [], 'fix_planned': 0,
           'fix_done': 0, 'repaired': False, 'fix_skipped': []}
    try:
        user = db.get_user_by_email(email)
    except Exception as e:
        out['error'] = f'lookup failed: {e}'
        return out
    if not user:
        out['error'] = 'no account'
        return out

    try:
        import oneshot_digest
        from letter_grader import grade_letter

        # A second reading that failed looks exactly like a clean one, so
        # clear the marker first and read it after: whatever is there
        # belongs to THIS letter.
        try:
            oneshot_digest.clear_check_outage()
        except Exception:
            pass
        parsed = oneshot_digest.run_oneshot_digest(
            db, user['id'], days=days, persist=False,
            caller_prefix='oneshot_digest.rehearsal')
        if not parsed or parsed.get('error'):
            out['error'] = str((parsed or {}).get('error') or 'no letter')
            return out
        html, _text, subject = oneshot_digest.render_oneshot_html(
            db, user['id'], parsed)
        if not (html or '').strip():
            out['error'] = 'empty letter'
            return out
        out['subject'] = subject or ''
        try:
            out['artifact'] = oneshot_digest.save_shadow_artifact(
                email, f'[rehearsal] {subject or ""}', html) or ''
        except Exception:
            pass
        graded = grade_letter(
            subject or '', html, roster=_roster_names(db, user['id']))
        out.update({
            'ok': True,
            'rows': graded['rows'],
            'fails': graded['fails'],
            'warns': graded['warns'],
            'findings': graded['findings'],
        })
        try:
            outage = oneshot_digest.last_check_outage()
        except Exception:
            outage = None
        if outage:
            out['check_outage'] = outage.get('reason', '')

        # Fix it now, so the real send an hour later reads clean rows.
        try:
            import letter_repair
            fix = letter_repair.repair_letter(
                db, user['id'], graded['findings'], execute=repair)
            out['fixed'] = fix['results']
            out['fix_planned'] = len(fix['plan'])
            out['fix_done'] = sum(1 for r in fix['results'] if r['done'])
            out['repaired'] = fix['executed']
            out['not_fixable'] = fix['not_fixable_here']
            out['fix_skipped'] = fix.get('skipped') or []
        except Exception as e:
            out['fix_error'] = str(e)[:200]
    except Exception as e:
        out['error'] = str(e)[:300]
    return out


_PLAIN = {
    'subject_matches_body': "the subject promised something the letter "
                            "doesn't show",
    'preheader_matches_body': "the grey preview line promised something the "
                              "letter doesn't show",
    'duplicate_rows': 'the same thing is listed twice',
    'repeat_row_id': 'one saved thing is printed as two rows',
    'broken_title': 'a row title has stylesheet text in it',
    'date_contradiction': "one thing is both dated and in 'date to confirm'",
    'wrong_kid_pill': "a row is tagged with the wrong kid",
    'truncated_titles': 'a line is cut off mid-sentence',
    'adult_content': 'a grown-up item got in',
    'sales_ask': 'an ask to buy or donate, listed like a task',
    'bullet_repeats_title': 'a line under a row just says the title again',
    'bullets_repeat_each_other': 'two lines under a row say the same thing',
    'row_contradicts_itself': 'a row argues with itself',
}

_FIX_WORDS = {
    'fold': 'moved the extra copy to Left out',
    'hide': 'moved it to Left out',
    'relabel': "cleared the kid's name (blank beats wrong)",
}


def _first_name(email):
    local = (email or '').split('@')[0]
    return re.split(r'[._+-]', local)[0].title() or 'this family'


def _fixer_lines(card):
    """Everything the fixer did or could not do, for one family.

    A fixer that plans nothing used to print nothing, which reads
    exactly like a fixer with nothing to do. It is the same silent
    fail-open that hid the crashed checker and the model outage, and it
    hid this one for every run since the fixer shipped. So a refusal is
    a line, and a crash is a line.
    """
    out = []
    if card.get('fix_error'):
        out.append(f"COULD NOT FIX ANYTHING: {card['fix_error'][:120]}")
    for fix in card.get('fixed') or []:
        did = _FIX_WORDS.get(fix['action'], fix['action'])
        if fix['done']:
            out.append(f"FIXED: {did} ({fix['title'][:60]})")
        elif fix.get('note') == 'dry run':
            out.append(f"WOULD FIX: {did} ({fix['title'][:60]})")
        else:
            out.append(f"COULD NOT FIX: {did} — {fix.get('note', '')}")
    for miss in card.get('fix_skipped') or []:
        what = _PLAIN.get(miss.get('check'), miss.get('check', ''))
        out.append(f"COULD NOT FIX: {what} ({miss.get('title', '')[:50]}) "
                   f"— {miss.get('why', '')}")
    return out


def build_report(cards, today_label=''):
    """One plain-English report card. Returns (subject, text)."""
    ran = [c for c in cards if c['ok']]
    broke = [c for c in cards if not c['ok']]
    dirty = sorted(
        [c for c in ran if c['fails']], key=lambda c: -c['fails'])
    clean = [c for c in ran if not c['fails']]

    if any(c.get('check_outage') for c in cards):
        subject = ("Tomorrow's letters: nobody double-checked them "
                   "(the helper is down)")
    elif broke:
        subject = (f"Tomorrow's letters: {len(broke)} would not write"
                   f"{' · ' + str(len(dirty)) + ' need a look' if dirty else ''}")
    elif dirty:
        subject = (f"Tomorrow's letters: {len(dirty)} need a look, "
                   f"{len(clean)} clean")
    elif ran:
        subject = f"Tomorrow's letters: all {len(ran)} clean"
    else:
        subject = "Tomorrow's letters: nothing to rehearse"

    lines = []
    if today_label:
        lines.append(f'Practice run for {today_label}. Nobody was sent '
                     'anything.')
    else:
        lines.append('Practice run. Nobody was sent anything.')
    lines.append('')

    if broke:
        lines.append('COULD NOT WRITE A LETTER')
        for c in broke:
            lines.append(f"  {_first_name(c['email'])}: {c['error']}")
        lines.append('')

    # A dead second reader is not a per-letter nit; it means nobody read
    # any of these letters. It leads, above the individual findings.
    outages = [c for c in cards if c.get('check_outage')]
    if outages:
        lines.append('NOBODY DOUBLE-CHECKED THESE LETTERS')
        lines.append('  The helper that re-reads each letter could not '
                     'run, so these were written and never checked.')
        lines.append(f"  Reason: {outages[0]['check_outage'][:200]}")
        if 'credit' in (outages[0]['check_outage'] or '').lower() \
                or 'billing' in (outages[0]['check_outage'] or '').lower():
            lines.append('  This one is a money errand, not a bug: put '
                         'credit on the ChatGPT account and the reader '
                         'starts on the next letter.')
        lines.append(f"  Affected: "
                     f"{', '.join(_first_name(c['email']) for c in outages)}")
        lines.append('  The automatic checks below still ran — they need '
                     'no AI at all.')
        lines.append('')

    if dirty:
        lines.append('NEEDS A LOOK')
        for c in dirty:
            lines.append(f"  {_first_name(c['email'])} "
                         f"({c['rows']} things in the letter):")
            for f in c['findings']:
                if f['severity'] != 'fail':
                    continue
                what = _PLAIN.get(f['check'], f['check'])
                lines.append(f"    - {what} — {f['detail'][:150]}")
            fixer = _fixer_lines(c)
            if not fixer:
                # A bad letter with no fixer line reads like the fixer was
                # never asked. Say which it is.
                fixer = ['NOTHING THE FIXER CAN MOVE: these need a person.']
            lines += ['    ' + ln for ln in fixer]
        lines.append('')

    if clean:
        lines.append('LOOKED FINE')
        for c in clean:
            warn = f", {c['warns']} small thing(s)" if c['warns'] else ''
            lines.append(f"  {_first_name(c['email'])}: "
                         f"{c['rows']} things{warn}")
        lines.append('')

    small = [c for c in ran if c['warns'] and not c['fails']]
    if small:
        lines.append('SMALL STUFF')
        for c in small:
            for f in c['findings']:
                if f['severity'] == 'fail':
                    continue
                what = _PLAIN.get(f['check'], f['check'])
                lines.append(f"  {_first_name(c['email'])}: {what} — "
                             f"{f['detail'][:120]}")
        lines.append('')

    # A letter with no fails can still have a fixer that crashed or
    # refused, and that used to print nowhere at all.
    quiet = [c for c in ran if not c['fails'] and _fixer_lines(c)]
    if quiet:
        lines.append('THE FIXER')
        for c in quiet:
            lines.append(f"  {_first_name(c['email'])}:")
            lines += ['    ' + ln for ln in _fixer_lines(c)]
        lines.append('')

    fixed_total = sum(c.get('fix_done', 0) for c in ran)
    planned = sum(c.get('fix_planned', 0) for c in ran)
    stuck = sum(len(c.get('fix_skipped') or []) for c in ran)
    crashed = [c for c in ran if c.get('fix_error')]
    if crashed:
        lines.append(f'The fixer itself broke on '
                     f'{len(crashed)} letter(s), so nothing was fixed there. '
                     'That is a bug, not a quiet night.')
    if planned and not any(c.get('repaired') for c in ran):
        lines.append(f'{planned} thing(s) could be fixed automatically, '
                     'but fixing is still switched off, so nothing moved.')
    elif not planned and (stuck or crashed):
        lines.append(f'Nothing was fixed this run. {stuck} thing(s) were '
                     'found that the fixer would not move on its own; the '
                     'reason is next to each one above.')
    elif fixed_total:
        lines.append(f'{fixed_total} thing(s) fixed before the real letters '
                     'go out. Each one is still one tap away in '
                     '"Left out" if we got it wrong.')

    lines.append('This is a practice run, not the real send. The real '
                 'letters go out at their usual time.')
    return subject, '\n'.join(lines)


def run_dress_rehearsal(db, emails=None, days=REHEARSAL_WINDOW_DAYS,
                        now=None, repair=None):
    """Rehearse the roster and return {'subject','text','cards'}."""
    now = now or datetime.now(timezone.utc)
    roster = emails if emails is not None else rehearsal_roster(db)
    # Log each card as it lands. The report card is emailed once, at the
    # end of the roster, so without this a single slow family leaves no
    # evidence that the earlier ones were fine.
    cards = []
    _in_flight.set()
    try:
        for em in roster:
            card = rehearse_one(db, em, days=days, repair=repair)
            cards.append(card)
            print(f"[dress-rehearsal] {_first_name(em)}: "
                  f"{'ok' if card['ok'] else 'FAILED ' + card['error']} "
                  f"rows={card['rows']} fails={card['fails']} "
                  f"warns={card['warns']} fixed={card['fix_done']}"
                  f"{' CHECK-DOWN' if card.get('check_outage') else ''}")
    finally:
        _in_flight.clear()
    subject, text = build_report(cards, now.strftime('%A, %B %-d')
                                if hasattr(now, 'strftime') else '')
    return {'subject': subject, 'text': text, 'cards': cards}


def send_dress_rehearsal(db, emails=None, days=REHEARSAL_WINDOW_DAYS,
                         now=None, repair=None, sender=None):
    """Rehearse, then email the founder the report card. Fail-open."""
    result = run_dress_rehearsal(db, emails=emails, days=days, now=now,
                                 repair=repair)
    import founder_notify
    if not founder_notify.dress_rehearsal_needs_email(result):
        founder_notify.note_quiet('dress_rehearsal_clean', result['subject'])
        result['quiet'] = True
        return result
    to = (os.environ.get('NOTIFY_EMAIL')
          or 'alixgrosbard@gmail.com').strip() or 'alixgrosbard@gmail.com'
    text = founder_notify.with_why(
        result['text'], founder_notify.dress_rehearsal_why(result))
    try:
        html = _render_html(text)
        issue_parts = []
        for card in result.get('cards') or []:
            if not card.get('ok') or card.get('check_outage'):
                issue_parts.append('{}:{}'.format(
                    card.get('email') or '?',
                    '|'.join(sorted(
                        str(f.get('check') or f.get('detail') or '')
                        for f in card.get('findings') or []
                        if f.get('severity') == 'fail'))
                    or str(card.get('error') or card.get('check_outage') or 'failed')))
        issue_fingerprint = hashlib.sha256(
            '|'.join(sorted(issue_parts)).encode('utf-8')).hexdigest()[:16]
        from founder_ops import send_founder_alert
        outcome = send_founder_alert(
            result['subject'], text, recipient=to, db=db, html_body=html,
            kind='dress_rehearsal',
            incident_key='dress-rehearsal:' + str(
                (now or datetime.now(timezone.utc)).date()) + ':' +
                issue_fingerprint,
            sender=sender, now=now)
        if isinstance(outcome, dict):
            result.update(outcome)
        if isinstance(outcome, dict) and outcome.get('status') == 'submitted':
            result['sent_to'] = to
        elif isinstance(outcome, dict) and outcome.get('status') == 'queued':
            result['queued_to'] = to
        elif isinstance(outcome, dict):
            result['send_error'] = outcome.get('error') or outcome.get('status')
        result['text'] = text
    except Exception as e:
        result['send_error'] = str(e)[:200]
    return result


def _render_html(text):
    import html as _html

    rendered = []
    for line in (text or '').split('\n'):
        stripped = line.strip()
        esc = _html.escape(line)
        if stripped in ('COULD NOT WRITE A LETTER', 'NEEDS A LOOK',
                        'LOOKED FINE', 'SMALL STUFF', 'THE FIXER',
                        'NOBODY DOUBLE-CHECKED THESE LETTERS'):
            rendered.append(
                f'<div style="font-weight:800;color:#1A1A1F;'
                f'margin-top:16px;letter-spacing:0.4px;">{esc}</div>')
        elif not stripped:
            rendered.append('<div style="height:8px;"></div>')
        else:
            rendered.append(
                f'<div style="color:#33322E;white-space:pre-wrap;">'
                f'{esc}</div>')
    body = '\n'.join(rendered)
    return (
        '<div style="background:#FDF8F3;padding:28px;">'
        '<div style="max-width:620px;margin:0 auto;background:#ffffff;'
        'border:1px solid #E4DCD0;border-radius:12px;padding:24px 26px;'
        "font-family:Nunito,-apple-system,Helvetica,Arial,sans-serif;"
        'font-size:14px;line-height:1.55;">'
        f'{body}</div></div>'
    )
