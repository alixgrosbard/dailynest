"""The second read of a family's opening letters, on the one-brain engine.

Founder 2026-09-09, reading Emily Arsenault's first letter: "please analyze
why the first pass left out so many details", "The first 2 items are
repetitive", "You repeat date and time in the context", and then "Add the
second read back in if you recommend it. Make sure it looks for what I
corrected in this one."

The careful second read built on 2026-08-27 never ran on the one-brain
engine (the letter is finalised and returned before it), and it could only
ever HIDE rows. This read looks for what she corrected, and only that:

  MISSING   kid items the emails state and the letter does not -- added,
            with the email's own words as proof (a quote that is not in the
            cited email is refused, the way the every-morning checker
            refuses an unproven hide);
  DETAILS   a time, place, deadline or what-to-bring the emails state for a
            row that lacks it -- appended to that row, same proof;
  TWINS     two rows that are one real-world thing -- the fuller one stays,
            the other goes to the Hidden footer with one-tap undo.

It never removes a row for any other reason, never touches a row's kid,
never holds a send, and fails open: a slow or dead reader costs nothing but
this read. It runs on a family's first FIRST_LETTERS_DEEP_COUNT letters
(2), once per letter, on a live build only. Every run is logged, clean
ones included, and the founder gets one plain-English note per letter.

Kill switch FIRST_LETTERS_SECOND_READ, unset = ON. SUNSET: keep the rule;
retire the switch after two clean weeks of new signups.
"""
import json
import os
import re
from datetime import datetime

FLAG = 'FIRST_LETTERS_SECOND_READ'
# This reader is the CHECKER house on a 180s client, not the writer's, so
# it takes a smaller bite than the writer's 40 whole emails: 20 emails of
# at most 8,000 characters, and every call is planned by the writer's own
# character budget (oneshot_digest.plan_writer_chunks), so a day of long
# newsletters is more calls, never one 800k-character call that times out
# and silently costs a new family twelve minutes (2026-10-04).
# 8,000 is a CEILING, not a promise: the planner's ladder may lower it,
# and on the heaviest first letter (160 emails all long) it lands at the
# writer's own 2,500 floor so the read still fits eight calls. The
# alternative, more calls, was refused on purpose: this reader runs
# sequentially on a 180s client, so eight calls is already a 24-minute
# worst case on a fail-open path, and twelve would be 36.
CHUNK = 20                 # emails per model call
BODY_CHARS = 8000          # per-email prose cap for this reader only
MAX_EMAILS = 160           # ranked by kid relevance; eight calls at most
MAX_TOKENS = 4000
ADDED_MARK = '_second_read_added'
TWIN_REASON = 'second_read_twin'

_PROMPT = """You are the second reader of a brand-new family's FIRST DailyNest
briefing. Today is {today}. The letter below was written from the emails
below. Your only job is to find what the writer LEFT OUT or DOUBLED. You do
not judge tone and you never remove anything except an exact twin.

KIDS ON FILE:
{kids}

Find, in this order:
1. MISSING: a kid item in the EMAILS that is not in the LETTER -- an event,
   a to-do, a deadline, a form, a payment for these kids, a schedule detail
   (first day, dismissal time, bus, supply list, pickup rules). Dated in the
   future or undated only; a thing that already happened before {today} with
   nothing left to do is not missing. Each addition needs: kind ("event" or
   "action"), title (short header naming the school/program), date
   (YYYY-MM-DD or ""), time ("" if none), location, description (one short
   bullet, never the date or time again), child (a kid on file, or ""),
   source_email_num, source_quote (5-12 words copied EXACTLY from that email).
2. DETAILS: a letter row that lacks a time, place, deadline or what-to-bring
   that an email states. Give row (its id like E3 or A2), detail (one short
   phrase), source_email_num, source_quote (exact words).
3. TWINS: two letter rows that are ONE real-world thing (an event and its
   reminder, two wordings, an event and a to-do that only says "attend it").
   Give keep (the fuller row id) and drop (the other). A form and a
   different form, or two dates, are two rows.

Cautions: a kid's first name can also be a month or a word ("August" the
kid vs "in August"); only the child counts. Marketing, receipts, adult
programming, another family's kids: not missing. Never invent a date.

Answer with ONE JSON object and nothing else:
{{"additions": [...], "details": [...], "twins": [{{"keep": "E1", "drop": "A4"}}]}}

--- LETTER ---
{letter}

--- EMAILS ({n} total) ---
{emails}
"""


def enabled() -> bool:
    return (os.environ.get(FLAG, '') or '').strip().lower() \
        not in ('0', 'false', 'no', 'off')


# ------------------------------------------------------------ payload

def _row_id(kind, i):
    return ('E' if kind == 'event' else 'A') + str(i + 1)


def letter_lines(parsed):
    """The letter as the reader sees it: one numbered line per visible row."""
    out = []
    for kind, key, title_key, date_key in (
            ('event', 'events', 'title', 'date'),
            ('action', 'action_items', 'task', 'deadline')):
        for i, row in enumerate(parsed.get(key) or []):
            if not isinstance(row, dict) or row.get('_check_hidden'):
                continue
            bits = [f'{_row_id(kind, i)} {kind.upper()}',
                    str(row.get(date_key) or '').strip() or 'undated']
            if row.get('time'):
                bits.append(str(row['time']))
            bits.append(str(row.get(title_key) or '').strip())
            if row.get('child'):
                bits.append(f"[{row['child']}]")
            if row.get('location'):
                bits.append(f"@ {row['location']}")
            if row.get('description'):
                bits.append(f"- {str(row['description']).strip()[:160]}")
            out.append(' | '.join(bits))
    return '\n'.join(out) or '(empty letter)'


def _kid_names(children):
    names = []
    for c in children or []:
        n = str((c or {}).get('name') or '').strip()
        if n:
            names.append(n)
    return names


def kid_lines(children):
    lines = []
    for c in children or []:
        c = c or {}
        bits = [str(c.get('name') or '').strip()]
        for k in ('grade', 'school', 'camp'):
            if c.get(k):
                bits.append(f'{k}: {c[k]}')
        if bits[0]:
            lines.append('- ' + ', '.join(bits))
    return '\n'.join(lines) or '- (none on file)'


def rank_emails(emails, children):
    """Most kid-relevant first, capped, original order kept inside the cap."""
    try:
        import oneshot_digest as od
        kid_names = [n.lower() for n in _kid_names(children)]
        tokens = []
        for c in children or []:
            for k in ('school', 'camp'):
                v = str((c or {}).get(k) or '').strip().lower()
                if len(v) >= 3:
                    tokens.append(v)
        scored = [(od._kid_relevance_score(e, kid_names, tokens), i, e)
                  for i, e in enumerate(emails or []) if isinstance(e, dict)]
        keep = sorted(scored, key=lambda t: (-t[0], t[1]))[:MAX_EMAILS]
        keep.sort(key=lambda t: t[1])
        return [e for _, _, e in keep]
    except Exception:
        return list(emails or [])[:MAX_EMAILS]


def email_blocks(emails):
    import oneshot_digest as od
    blocks = []
    for i, em in enumerate(emails, 1):
        body = od.trim_body(
            em.get('body') or '',
            min(BODY_CHARS, od._writer_body_cap(em)),
            od._writer_attach_cap(em))
        blocks.append(
            f"--- EMAIL {i} ---\n"
            f"From: {em.get('sender') or em.get('from') or ''}\n"
            f"Date: {em.get('date') or ''}\n"
            f"Subject: {em.get('subject') or ''}\n"
            f"Body:\n{body}")
    return '\n\n'.join(blocks)


def plan_chunks(ranked, children=None):
    """The ranked emails as the lists each call reads: at most CHUNK
    emails and the writer's character budget per call, at most
    MAX_EMAILS // CHUNK calls. The writer's planner does the sizing
    (the 8,000-character reader cap is a ceiling it may lower, never
    raise), so there is one ladder, not two. A plan that fails returns []:
    the second read is fail-open and never calls by count."""
    import oneshot_digest as od
    ranked = [dict(em, _writer_body_cap=BODY_CHARS) if isinstance(em, dict)
              else em for em in (ranked or [])]
    if not ranked:
        return []
    try:
        ranked, bounds = od.plan_writer_chunks(
            ranked, CHUNK, max_chunks=max(1, MAX_EMAILS // CHUNK),
            caller='first_letter_read', children=children)
        return [ranked[a:b] for a, b in bounds if b > a]
    except Exception as e:  # noqa: BLE001
        # The second read is fail-open, so a plan that cannot be bounded
        # skips it. Slicing by count would ignore the character budget and
        # rebuild the oversized call the planner exists to prevent.
        print(f'[second-read] chunk plan failed ({e}); skipping the second '
              f'read rather than slicing by count')
        return []


def build_prompt(parsed, emails, children, today_iso):
    return _PROMPT.format(
        today=today_iso, kids=kid_lines(children),
        letter=letter_lines(parsed), n=len(emails),
        emails=email_blocks(emails))


# ------------------------------------------------------------ the call

def _ask(client, model, prompt):
    from digest_spotcheck import _extract_json
    resp = client.messages.create(
        model=model, max_tokens=MAX_TOKENS,
        messages=[{'role': 'user', 'content': prompt}])
    from llm_client import response_text
    text = response_text(resp)
    data = _extract_json(text)
    return data if isinstance(data, dict) else {}


# ------------------------------------------------------------ applying

def _quote_ok(quote, email):
    from oneshot_digest import _quote_verified
    return _quote_verified(quote, [email.get('subject') or '',
                                   email.get('body') or ''])


def _in_past(date_value, today_iso):
    d = str(date_value or '')[:10]
    if not d or not today_iso:
        return False
    try:
        return datetime.strptime(d, '%Y-%m-%d').date() < \
            datetime.strptime(str(today_iso)[:10], '%Y-%m-%d').date()
    except ValueError:
        return False


def _already_in_letter(parsed, kind, title, date_value):
    try:
        from row_hygiene import are_duplicates
    except Exception:
        are_duplicates = None
    from oneshot_digest import _one_brain_twin_title
    key = _one_brain_twin_title(title)
    rows_key = 'events' if kind == 'event' else 'action_items'
    for row in parsed.get(rows_key) or []:
        if not isinstance(row, dict):
            continue
        have = row.get('title') or row.get('task') or ''
        if _one_brain_twin_title(have) == key:
            return True
        if are_duplicates is not None:
            try:
                probe = ({'title': title, 'date': date_value} if kind == 'event'
                         else {'task': title, 'deadline': date_value})
                if are_duplicates(kind, row, probe):
                    return True
            except Exception:
                pass
    return False


def _find_row(parsed, rid):
    m = re.match(r'^([EA])(\d+)$', str(rid or '').strip().upper())
    if not m:
        return None, None, None
    kind = 'event' if m.group(1) == 'E' else 'action'
    rows = parsed.get('events' if kind == 'event' else 'action_items') or []
    idx = int(m.group(2)) - 1
    if not (0 <= idx < len(rows)) or not isinstance(rows[idx], dict):
        return None, None, None
    return kind, idx, rows[idx]


def apply_findings(parsed, findings, emails, children, today_iso):
    """Apply one chunk's findings. Returns a report dict of what changed."""
    report = {'added': [], 'details': [], 'twins': [], 'refused': []}
    kids_low = {n.lower() for n in _kid_names(children)}

    for add in (findings.get('additions') or []):
        if not isinstance(add, dict):
            continue
        kind = 'event' if str(add.get('kind') or '').lower() == 'event' else 'action'
        title = str(add.get('title') or '').strip()
        date_value = str(add.get('date') or '').strip()[:10]
        try:
            num = int(add.get('source_email_num') or 0)
        except (TypeError, ValueError):
            num = 0
        email = emails[num - 1] if 1 <= num <= len(emails) else None
        why = None
        if not title:
            why = 'no title'
        elif email is None:
            why = 'no source email'
        elif not _quote_ok(add.get('source_quote'), email):
            why = 'quote not in the cited email'
        elif _in_past(date_value, today_iso):
            why = 'already happened'
        elif _already_in_letter(parsed, kind, title, date_value):
            why = 'already in the letter'
        if why:
            report['refused'].append(f'{title or "(untitled)"}: {why}')
            continue
        child = str(add.get('child') or '').strip()
        if child and child.lower() not in kids_low:
            child = ''
        row = {
            'child': child,
            'time': str(add.get('time') or '').strip(),
            'location': str(add.get('location') or '').strip(),
            'description': str(add.get('description') or '').strip(),
            'source_email_num': num,
            'source_subject': email.get('subject') or '',
            'source_sender': email.get('sender') or email.get('from') or '',
            'gmail_id': email.get('gmail_id') or email.get('id') or '',
            'source_email_id': email.get('gmail_id') or email.get('id') or '',
            'source_quote': str(add.get('source_quote') or '').strip(),
            ADDED_MARK: True,
            '_origin': 'second_read',
        }
        if kind == 'event':
            row['title'] = title
            row['date'] = date_value
            parsed.setdefault('events', []).append(row)
        else:
            row['task'] = title
            row['deadline'] = date_value
            parsed.setdefault('action_items', []).append(row)
        report['added'].append(f'{kind}: {title}')

    for det in (findings.get('details') or []):
        if not isinstance(det, dict):
            continue
        kind, idx, row = _find_row(parsed, det.get('row'))
        detail = str(det.get('detail') or '').strip().rstrip('.')
        try:
            num = int(det.get('source_email_num') or 0)
        except (TypeError, ValueError):
            num = 0
        email = emails[num - 1] if 1 <= num <= len(emails) else None
        if row is None or not detail or email is None \
                or not _quote_ok(det.get('source_quote'), email):
            continue
        try:
            from description_hygiene import strip_when_echo
            date_value = row.get('date') if kind == 'event' else row.get('deadline')
            detail = strip_when_echo(detail, date_value, row.get('time'))
        except Exception:
            pass
        if not detail:
            continue
        have = str(row.get('description') or '').strip()
        if detail.lower() in have.lower():
            continue
        row['description'] = (have.rstrip('.') + '. ' if have else '') + detail + '.'
        report['details'].append(f'{det.get("row")}: {detail}')

    for twin in (findings.get('twins') or []):
        if not isinstance(twin, dict):
            continue
        kk, ki, keep = _find_row(parsed, twin.get('keep'))
        dk, di, drop = _find_row(parsed, twin.get('drop'))
        if keep is None or drop is None or keep is drop:
            continue
        if drop.get('_check_hidden') or drop.get(ADDED_MARK):
            continue
        d_keep = str(keep.get('date') or keep.get('deadline') or '')[:10]
        d_drop = str(drop.get('date') or drop.get('deadline') or '')[:10]
        if d_keep and d_drop and d_keep != d_drop:
            continue                          # two dates are two things
        k_keep = str(keep.get('child') or '').strip().lower()
        k_drop = str(drop.get('child') or '').strip().lower()
        if k_keep and k_drop and k_keep != k_drop:
            continue                          # two kids are two things
        drop['_check_hidden'] = TWIN_REASON
        drop['_check_cls'] = 'duplicate'
        parsed.setdefault('_one_brain_hidden', []).append({
            'kind': dk, 'title': drop.get('title') or drop.get('task') or '',
            'reason': TWIN_REASON, 'id': ''})
        report['twins'].append(
            f'{twin.get("drop")} folded into {twin.get("keep")}')
    return report


# ------------------------------------------------------------ the run

def second_read(db, parsed, emails, children, today_iso, user_id=None,
                user_email='', client=None, model=None, claim=None,
                notify=None):
    """Run the read on a live opening letter. Returns `parsed` (mutated in
    place and returned). Fail-open: any error returns the letter unchanged."""
    if not enabled() or not isinstance(parsed, dict):
        return parsed
    try:
        import oneshot_digest as od
        ordinal = (claim if claim is not None
                   else od._claim_opening_letter(db, user_id, user_email))
        if ordinal is None:
            return parsed
        if client is None:
            client = od._deep_review_client()
        if client is None:
            print(f'[second-read] {user_email or user_id}: no reader '
                  f'(fail-open, letter unchanged)')
            return parsed
        model = model or od.deep_review_model()
        ranked = rank_emails(emails, children)
        totals = {'added': [], 'details': [], 'twins': [], 'refused': []}
        chunks = plan_chunks(ranked, children)
        if ranked and not chunks:
            # Never a clean-looking "read 0 emails, found nothing" receipt
            # for a read that did not happen.
            print(f'[second-read] {user_email or user_id}: no bounded plan '
                  f'for {len(ranked)} emails (fail-open, letter unchanged)')
            return parsed
        chunks = chunks or [[]]
        for chunk in chunks:
            if not chunk:
                continue
            prompt = build_prompt(parsed, chunk, children, today_iso)
            findings = _ask(client, model, prompt)
            rep = apply_findings(parsed, findings, chunk, children, today_iso)
            for k in totals:
                totals[k].extend(rep[k])
        if totals['added'] or totals['details'] or totals['twins']:
            try:
                parsed = od.finalize_one_brain_letter(
                    parsed, children, today_iso=today_iso)
            except Exception as e:  # noqa: BLE001
                print(f'[second-read] re-finalize skipped: {e}')
        parsed['_second_read'] = {
            'ordinal': ordinal, 'model': model, 'emails': len(ranked),
            'added': len(totals['added']), 'details': len(totals['details']),
            'twins': len(totals['twins']), 'refused': len(totals['refused']),
        }
        print(f"[second-read] {user_email or user_id} letter {ordinal}: "
              f"added={len(totals['added'])} details={len(totals['details'])} "
              f"twins={len(totals['twins'])} refused={len(totals['refused'])} "
              f"emails={len(ranked)} reader={model}")
        # The second read has already applied its changes to the letter.  A
        # clean receipt, and a receipt that merely lists those changes, gives
        # the founder nothing to decide and duplicates the morning business
        # report.  Keep the explicit ``notify`` seam for an on-demand/manual
        # caller and stay silent for the live opening-letter path.
        if notify is not None:
            _report(notify, user_email or user_id or 'a new family', ordinal,
                    totals, model)
        return parsed
    except Exception as e:  # noqa: BLE001
        print(f'[second-read] failed open, letter unchanged: {e}')
        try:
            from oneshot_digest import record_check_outage, plain_check_error
            record_check_outage(plain_check_error(e))
        except Exception:
            pass
        return parsed


def _report(notify, who, ordinal, totals, model):
    """Render an explicitly requested manual note.

    The live path deliberately does not call this helper.  Keeping the
    callback-only seam makes focused tests and a manual diagnostic caller
    possible without reintroducing a routine founder email.
    """
    try:
        if notify is None:
            return
        n_add, n_det, n_twin = (len(totals['added']), len(totals['details']),
                                len(totals['twins']))
        if n_add or n_det or n_twin:
            subject = (f"{who}: second read of letter {ordinal} added "
                       f"{n_add}, filled {n_det}, folded {n_twin}")
        else:
            subject = f"{who}: second read of letter {ordinal} found nothing missing"
        lines = [f"Second read of {who}'s letter {ordinal} (reader: {model}).", '']
        for label, items in (('Added', totals['added']),
                             ('Details filled in', totals['details']),
                             ('Twins folded', totals['twins']),
                             ('Suggested but refused (no proof in the email)',
                              totals['refused'])):
            if items:
                lines.append(label + ':')
                lines.extend(f'- {x}' for x in items)
                lines.append('')
        notify(subject, '\n'.join(lines).strip())
    except Exception as e:  # noqa: BLE001
        print(f'[second-read] report not sent: {e}')
