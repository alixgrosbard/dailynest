"""Overnight dress rehearsal: build tomorrow's letters early, grade them,
tell Alix before the real send.

Founder, 2026-08-25: "I want you to test it after it ships so we're not
surprised by letter quality at the same time customers see it. Overnight,
we can build tomorrow morning's letters using the new harness and check
the quality. We won't send right away but it will allow us to preview on
something real."

So this runs in the quiet hours, writes each family's letter for real
(same engine, same inbox, same model) with `persist=False`, hands the
finished HTML to `letter_grader`, and emails ONE plain-English report
card. Nothing goes to a customer, nothing is written to their tables,
and the real 7am send happens later exactly as it would have. If the
rehearsal finds something ugly, we know hours before she does.

Flag: DRESS_REHEARSAL_ENABLED (default OFF). OFF, the tick logs and
returns; the admin endpoint still previews on demand.
SUNSET: retire when the ship gate (frozen-inbox exam) plus this
rehearsal are the only quality surfaces and the nightly spot-check is
deleted — or keep as the never-run kill switch.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone

# A rehearsal is a full model call per family, so it is capped and
# ordered founder-first. Env may narrow, never widen.
DEFAULT_MAX_FAMILIES = 6
REHEARSAL_WINDOW_DAYS = 2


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


def rehearse_one(db, email, days=REHEARSAL_WINDOW_DAYS):
    """Write one family's letter for real, grade it, return the card.

    persist=False, no send, no customer write. Never raises.
    """
    out = {'email': email, 'ok': False, 'subject': '', 'rows': 0,
           'fails': 0, 'warns': 0, 'findings': [], 'error': '',
           'artifact': ''}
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

    if broke:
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
        lines.append('')

    if clean:
        lines.append('LOOKED FINE')
        for c in clean:
            warn = f", {c['warns']} small thing(s)" if c['warns'] else ''
            lines.append(f"  {_first_name(c['email'])}: "
                         f"{c['rows']} things{warn}")
        lines.append('')

    lines.append('This is a rehearsal, not the real send. The real '
                 'letters go out at their usual time.')
    return subject, '\n'.join(lines)


def run_dress_rehearsal(db, emails=None, days=REHEARSAL_WINDOW_DAYS,
                        now=None):
    """Rehearse the roster and return {'subject','text','cards'}."""
    now = now or datetime.now(timezone.utc)
    roster = emails if emails is not None else rehearsal_roster(db)
    cards = [rehearse_one(db, em, days=days) for em in roster]
    subject, text = build_report(cards, now.strftime('%A, %B %-d')
                                if hasattr(now, 'strftime') else '')
    return {'subject': subject, 'text': text, 'cards': cards}


def send_dress_rehearsal(db, emails=None, days=REHEARSAL_WINDOW_DAYS,
                         now=None):
    """Rehearse, then email the founder the report card. Fail-open."""
    result = run_dress_rehearsal(db, emails=emails, days=days, now=now)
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
                        'LOOKED FINE'):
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
