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
from datetime import datetime, timedelta, timezone

# A rehearsal is a full model call per family, so it is capped and
# ordered founder-first. Env may narrow, never widen.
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


def rehearsal_roster(db=None) -> list:
    """Who we rehearse, founder first, capped.

    The pool is whoever is really on 2.0 tomorrow morning. Env
    DRESS_REHEARSAL_ACCOUNTS may only NARROW that pool.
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
    pool = sorted(pool, key=lambda e: ((e or '').lower() != founder, e))
    return pool[:_max_families()]


def _token_marker_path():
    """Where we remember the last honoured run-now token. On the Render
    disk when we have one, /tmp otherwise."""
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
    return os.path.join(folder, '.dress_rehearsal_run_now')


def run_now_requested() -> bool:
    """Did someone ask for a run right now?

    DRESS_REHEARSAL_RUN_NOW is a free-text token. Change it to any new
    value in the Render dashboard and the next tick rehearses the whole
    roster immediately, whatever the clock says. The token we honoured is
    remembered on disk, so the SAME value never fires twice — a restart
    does not spend a second run.
    """
    token = (os.environ.get('DRESS_REHEARSAL_RUN_NOW') or '').strip()
    if not token:
        return False
    path = _token_marker_path()
    try:
        with open(path, encoding='utf-8') as f:
            if f.read().strip() == token:
                return False
    except Exception:
        pass
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(token)
    except Exception:
        # If we cannot remember it, refuse rather than loop on every tick.
        return False
    return True


def minutes_until_send(user, now=None):
    """How many minutes until this account's next scheduled letter.

    Reads `digest_time` in the account's own `timezone`, same as the
    scheduler. Returns None when we cannot tell — and an unknown time is
    never treated as due.
    """
    now = now or datetime.now(timezone.utc)
    raw = ((user or {}).get('digest_time') or '').split(',')[0].strip()
    if not raw:
        return None
    try:
        import pytz
        tz = pytz.timezone((user.get('timezone') or 'America/New_York'))
    except Exception:
        return None
    try:
        hh, mm = (int(x) for x in raw.split(':')[:2])
    except (TypeError, ValueError):
        return None
    try:
        local_now = now.astimezone(tz)
        target = local_now.replace(hour=hh, minute=mm, second=0,
                                   microsecond=0)
        if target < local_now:
            target = target + timedelta(days=1)
        return int((target - local_now).total_seconds() // 60)
    except Exception:
        return None


def due_now(db, emails=None, now=None, lead=LEAD_MINUTES,
            band=LEAD_BAND_MINUTES):
    """Who is about an hour out from their letter right now."""
    now = now or datetime.now(timezone.utc)
    out = []
    for em in (emails if emails is not None else rehearsal_roster(db)):
        try:
            user = db.get_user_by_email(em)
        except Exception:
            continue
        if not user:
            continue
        mins = minutes_until_send(user, now=now)
        if mins is None:
            continue
        if lead - band <= mins <= lead + band:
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
           'fix_done': 0, 'repaired': False}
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
            if c.get('fix_error'):
                lines.append(f"    COULD NOT FIX ANYTHING: "
                             f"{c['fix_error'][:120]}")
            for fix in c.get('fixed') or []:
                did = _FIX_WORDS.get(fix['action'], fix['action'])
                if fix['done']:
                    lines.append(f"    FIXED: {did} "
                                 f"({fix['title'][:60]})")
                elif fix.get('note') == 'dry run':
                    lines.append(f"    WOULD FIX: {did} "
                                 f"({fix['title'][:60]})")
                else:
                    lines.append(f"    COULD NOT FIX: {did} — "
                                 f"{fix.get('note', '')}")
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

    fixed_total = sum(c.get('fix_done', 0) for c in ran)
    planned = sum(c.get('fix_planned', 0) for c in ran)
    if planned and not any(c.get('repaired') for c in ran):
        lines.append(f'{planned} thing(s) could be fixed automatically, '
                     'but fixing is still switched off, so nothing moved.')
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
    for em in roster:
        card = rehearse_one(db, em, days=days, repair=repair)
        cards.append(card)
        print(f"[dress-rehearsal] {_first_name(em)}: "
              f"{'ok' if card['ok'] else 'FAILED ' + card['error']} "
              f"rows={card['rows']} fails={card['fails']} "
              f"warns={card['warns']} fixed={card['fix_done']}"
              f"{' CHECK-DOWN' if card.get('check_outage') else ''}")
    subject, text = build_report(cards, now.strftime('%A, %B %-d')
                                if hasattr(now, 'strftime') else '')
    return {'subject': subject, 'text': text, 'cards': cards}


def send_dress_rehearsal(db, emails=None, days=REHEARSAL_WINDOW_DAYS,
                         now=None, repair=None):
    """Rehearse, then email the founder the report card. Fail-open."""
    result = run_dress_rehearsal(db, emails=emails, days=days, now=now,
                                 repair=repair)
    to = (os.environ.get('NOTIFY_EMAIL')
          or 'alixgrosbard@gmail.com').strip() or 'alixgrosbard@gmail.com'
    try:
        from email_service import send_email
        html = _render_html(result['text'])
        send_email(to, result['subject'], html, text_body=result['text'])
        result['sent_to'] = to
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
                        'LOOKED FINE', 'SMALL STUFF',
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
