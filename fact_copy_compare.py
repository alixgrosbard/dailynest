"""Side by side: the letter a family got, and the fact-copy shadow letter
built from the same sources, every fact listed for an independent reviewer.

Slice 2 of the letter accuracy rebuild. SHADOW ONLY: reads a grader
capture (grader_capture.py) and the delivered letter (Resend HTML, or the
send-time copy labelled as such), writes nothing to any customer table and
mails nobody.

Two things here, kept apart:

* ``inventory(capture)`` says whether a capture is COMPLETE. It is
  complete only when it lists every eligible message, attachment, invite
  and failed input, and the context available at send time, with nothing
  cut. A format-1 capture never keeps original attachment bytes and never
  records where the Gmail gather stopped, so it is always labelled
  incomplete, with every reason named. An incomplete capture is never a
  clean letter; it is ungraded.
* ``comparison_page(...)`` lays the two letters next to each other and
  lists every date, time, place, kid and to-do each one printed, with
  empty columns for the reviewer. No model grades anything here, and the
  page never fills those columns.
"""
from __future__ import annotations

import html as _html
import json
import re
from datetime import date, datetime, timedelta
from typing import List, Optional

import attachment_text

FORMAT_KNOWN = (1,)
_ATTACH_FLAGS = ('has_pdf', 'has_image', 'has_docx', 'has_xlsx')


# ------------------------------------------------------------- inventory


def inventory(capture: dict) -> dict:
    """What the capture holds and every reason it is not complete."""
    reasons: List[str] = []
    emails = [e for e in (capture.get('emails') or [])]
    rows = []
    unreadable = 0
    for rec in emails:
        if not isinstance(rec, dict) or rec.get('unreadable'):
            unreadable += 1
            rows.append({'id': '', 'status': 'unreadable record'})
            continue
        text = str(rec.get('writer_text') or '')
        has_attach_text = attachment_text.has_attachment_text(text)
        flags = [f for f in _ATTACH_FLAGS if rec.get(f)]
        notes = []
        if rec.get('writer_text_cut'):
            notes.append('text cut before the writer read it')
        if flags and not has_attach_text:
            notes.append('attachment not transcribed: ' + ', '.join(
                f.replace('has_', '') for f in flags))
        if flags or has_attach_text:
            notes.append('original attachment bytes not kept')
        if rec.get('has_ics') and not str(rec.get('ics_prose') or '').strip():
            notes.append('invite attached but not read')
        rows.append({
            'id': str(rec.get('id') or ''),
            'received_at': rec.get('received_at') or rec.get('date') or '',
            'sender': rec.get('sender') or '', 'subject': rec.get('subject') or '',
            'body_chars': rec.get('body_chars'),
            'attachments': flags + (['ics'] if rec.get('has_ics') else []),
            'notes': notes,
        })
    if capture.get('format') not in FORMAT_KNOWN:
        reasons.append(f'unknown capture format {capture.get("format")!r}')
    if unreadable:
        reasons.append(f'{unreadable} email record(s) unreadable')
    cut = sum(1 for r in rows if 'text cut before the writer read it' in r.get('notes', []))
    if cut:
        reasons.append(f'{cut} email(s) cut before the writer read them')
    untrans = sum(1 for r in rows if any(n.startswith('attachment not transcribed')
                                         for n in r.get('notes', [])))
    if untrans:
        reasons.append(f'{untrans} attachment(s) never transcribed')
    with_attach = sum(1 for r in rows if 'original attachment bytes not kept' in r.get('notes', []))
    if with_attach:
        reasons.append(f'{with_attach} email(s) with attachments: original bytes '
                       'not kept beside the transcription (format 1 never keeps them)')
    invites = sum(1 for r in rows if 'invite attached but not read' in r.get('notes', []))
    if invites:
        reasons.append(f'{invites} invite(s) attached but not read')

    gathered = capture.get('gathered')
    filtered = []
    if gathered is None:
        reasons.append('the gathered list (before filtering) was not recorded')
    else:
        read_ids = {r['id'] for r in rows if r.get('id')}
        for g in gathered:
            if isinstance(g, dict) and str(g.get('id') or '') not in read_ids:
                filtered.append({'id': str(g.get('id') or ''),
                                 'sender': g.get('sender') or '',
                                 'subject': g.get('subject') or ''})
    # Format 1 records the list the gather returned, not where it stopped.
    reasons.append('where the Gmail gather stopped (page or size limits) is not recorded')

    plan = capture.get('writer_plan')
    if isinstance(plan, dict):
        for key, label in (('shortened', 'shortened by the writer plan'),
                           ('dropped', 'left out by the writer plan')):
            n = plan.get(key)
            if isinstance(n, (int, float)) and n > 0:
                reasons.append(f'{int(n)} email(s) {label}')
    elif plan is None:
        reasons.append('the writer plan (what was shortened or left out) was not recorded')

    for key, label in (('remember_block', 'the memory block'),
                       ('open_actions', 'the open saved to-dos'),
                       ('open_events', 'the open saved events')):
        if key not in capture:
            reasons.append(f'{label} at send time was not recorded')
    return {
        'status': 'complete' if not reasons else 'incomplete',
        'reasons': reasons,
        'letter_day': capture.get('letter_day') or '',
        'built_at': capture.get('built_at') or '',
        'code': capture.get('code') or '',
        'path': capture.get('path') or '',
        'emails_read': len(rows),
        'filtered_before_writer': filtered,
        'emails': rows,
    }


def capture_emails(capture: dict) -> List[dict]:
    """The emails the writer read, in the shape the fact-copy path takes."""
    out = []
    for rec in capture.get('emails') or []:
        if not isinstance(rec, dict) or rec.get('unreadable'):
            continue
        em = dict(rec)
        em['gmail_id'] = str(rec.get('id') or rec.get('gmail_id') or '')
        em['body'] = rec.get('writer_text') or ''
        if not em.get('date'):
            em['date'] = rec.get('received_at') or ''
        out.append(em)
    return out


# --------------------------------------------------------- delivered letter


def delivered_for_capture(db, user_id: str, capture: dict, fetch_fn=None) -> dict:
    """The first letter sent to this family after the capture was built
    (within 30 hours), as Resend HTML. ``source`` says where the bytes came
    from: ``resend`` is what shipped; ``stored_fallback`` is our send-time
    copy and is labelled as not what shipped; ``missing`` means we could
    not see it."""
    from delivered_letter_history import digest_rows_in_window, fetch_delivered_html
    built = str(capture.get('built_at') or '')
    try:
        start = datetime.fromisoformat(built.replace('Z', '+00:00'))
    except ValueError:
        return {'html': '', 'source': 'missing', 'why': 'capture has no build time'}
    lo = start.strftime('%Y-%m-%d %H:%M:%S')
    hi = (start + timedelta(hours=30)).strftime('%Y-%m-%d %H:%M:%S')
    try:
        rows = digest_rows_in_window(db, user_id, lo, hi)
    except Exception as exc:  # noqa: BLE001
        return {'html': '', 'source': 'missing', 'why': f'history unreadable: {exc}'}
    if not rows:
        return {'html': '', 'source': 'missing', 'why': 'no letter sent after this build'}
    first = rows[0]
    html, source = fetch_delivered_html(first.get('resend_message_id'),
                                        first.get('digest_content'),
                                        fetch_resend_fn=fetch_fn)
    return {'html': html, 'source': source, 'sent_at': first.get('sent_at'),
            'subject': first.get('subject') or '',
            'why': '' if source == 'resend' else (
                'send-time copy, not the Resend HTML that shipped'
                if source == 'stored_fallback' else 'no HTML found')}


# ------------------------------------------------------------- the page

_HREF_RE = re.compile(r'''(href|action)\s*=\s*("[^"]*"|'[^']*')''', re.I)
_PIXEL_RE = re.compile(r'<img\b[^>]*(?:/track|/open|pixel)[^>]*>', re.I)


def inert(html: str) -> str:
    """A letter with every link and form target removed. A delivered
    letter carries live signed links for that family (hide, done, undo,
    unsubscribe, weather ZIP); a page saved for review must not let whoever
    reads it act on her account."""
    out = _HREF_RE.sub(lambda m: f'{m.group(1)}="#"', html or '')
    return _PIXEL_RE.sub('', out)


def family_handle(email: str) -> str:
    """A short stable handle for file names and logs, never the address."""
    import hashlib
    return 'f' + hashlib.sha256((email or '').strip().lower().encode()).hexdigest()[:8]


def letter_rows(html: str, letter_day: str) -> List[dict]:
    import letter_standard
    if not html:
        return []
    try:
        day = date.fromisoformat(str(letter_day)[:10])
    except ValueError:
        day = None
    parsed = letter_standard.parse(html, letter_day=day)
    return list(parsed.get('rows') or [])


def _evidence_for(row: dict, fact_parsed: Optional[dict]) -> str:
    if not fact_parsed:
        return ''
    title = re.sub(r'\s+', ' ', str(row.get('title') or '')).strip().casefold()
    pool = list(fact_parsed.get('events') or []) + list(fact_parsed.get('action_items') or [])
    best = None
    for r in pool:
        t = re.sub(r'\s+', ' ', str(r.get('title') or r.get('task') or '')).strip().casefold()
        if t and (t == title or t in title):
            best = r
            break
    if not best:
        return ''
    bits = []
    for f in best.get('_facts') or []:
        mark = ' (blanked at the pre-send check)' if f.get('blanked') else ''
        bits.append(f'{f["field"]} [{f["role"]}] from {f["source"]}: '
                    f'"{str(f.get("quote") or "")[:160]}"{mark}')
    for b in best.get('_blanked') or []:
        bits.append(f'blanked {b.get("field") or b.get("role")}: {b.get("reason")}')
    return '\n'.join(bits)


_STYLE = """
body{font-family:Nunito,Arial,sans-serif;background:#FDF8F3;color:#1A1A1F;margin:16px}
h1{font-family:Fraunces,Georgia,serif;font-size:22px}
.box{background:#fff;border:1px solid #E4DCD0;border-radius:12px;padding:12px;margin:12px 0}
.pair{display:flex;gap:12px;flex-wrap:wrap}
.pair>div{flex:1 1 420px;min-width:300px}
iframe{width:100%;height:900px;border:1px solid #E4DCD0;border-radius:12px;background:#fff}
table{border-collapse:collapse;width:100%;font-size:13px;background:#fff}
th,td{border:1px solid #E4DCD0;padding:6px;vertical-align:top;text-align:left}
th{background:#F5EEE4}
td.grade{min-width:90px}
pre{white-space:pre-wrap;margin:0;font-size:12px}
.warn{color:#9A3B1E;font-weight:700}
"""


def comparison_page(*, family_label: str, inv: dict, delivered: dict,
                    shadow_html: str, fact_parsed: Optional[dict],
                    differences: List[dict], report: dict,
                    writer: Optional[dict] = None) -> str:
    """One HTML page. The grading columns are empty on purpose."""
    esc = _html.escape
    day = inv.get('letter_day') or ''
    usage = report.get('reader_usage') or {}
    left_out = ''.join(
        f"<li>{esc(x.get('kind') or '')}: {esc(x.get('what') or '')}"
        f"{(' (' + esc(str(x.get('date'))) + ')') if x.get('date') else ''}"
        f" &mdash; \"{esc(x.get('quote') or '')}\"</li>"
        for x in ((fact_parsed or {}).get('_reader_left_out') or []))
    if report.get('reader', 'off') == 'off':
        reader_line = 'off (copied changes and copied "done" stay open with a check line)'
    else:
        cost = usage.get('usd')
        reader_line = esc(
            f"{usage.get('model') or report.get('reader')} ({usage.get('vendor') or ''}), "
            f"writer {usage.get('writer_model') or '?'}; {report.get('reader_calls', 0)} call(s), "
            f"{report.get('reader_failed_calls', 0)} failed "
            f"({', '.join(report.get('reader_failures') or []) or 'none'}), "
            f"{report.get('reader_skipped_parts', 0)} skipped "
            f"({', '.join(report.get('reader_skip_reasons') or []) or 'none'}); "
            f"{usage.get('input_tokens', 0)} in / {usage.get('output_tokens', 0)} out tokens, "
            f"cost {'unknown' if cost is None else f'about ${cost:.3f} at list price'}; "
            f"check lines {report.get('check_lines', 0)}")
    d_rows = letter_rows(delivered.get('html') or '', day)
    s_rows = letter_rows(shadow_html or '', day)

    def _table_rows(which, rows, with_evidence):
        out = []
        for i, r in enumerate(rows, 1):
            evidence = _evidence_for(r, fact_parsed) if with_evidence else ''
            details = ' · '.join(r.get('details') or []) if isinstance(r.get('details'), list) else ''
            out.append(
                '<tr>'
                f'<td>{esc(which)} {i}</td><td>{esc(r.get("section") or "")}</td>'
                f'<td>{esc(r.get("kind") or "")}</td><td>{esc(r.get("title") or "")}</td>'
                f'<td>{esc(r.get("date") or "")}</td><td>{esc(r.get("end_date") or "")}</td>'
                f'<td>{esc(r.get("time") or "")}</td>'
                f'<td>{esc(details or r.get("description") or "")}</td>'
                f'<td>{esc(", ".join(r.get("kids") or []))}</td>'
                f'<td><pre>{esc(evidence)}</pre></td>'
                '<td class="grade"></td><td class="grade"></td><td class="grade"></td>'
                '</tr>')
        return ''.join(out)

    head = ('<tr><th>Row</th><th>Section</th><th>Kind</th><th>Title</th><th>Date</th>'
            '<th>Last day</th><th>Time</th><th>Place and detail as printed</th>'
            '<th>Kid</th><th>Span evidence (shadow only)</th>'
            '<th>Right / wrong (reviewer)</th><th>What the source says (reviewer)</th>'
            '<th>Reviewer note</th></tr>')
    reasons = ''.join(f'<li>{esc(r)}</li>' for r in inv.get('reasons') or [])
    filtered = ''.join(
        f'<li>{esc(f.get("subject") or "")} ({esc(f.get("sender") or "")})</li>'
        for f in inv.get('filtered_before_writer') or [])
    diffs = ''.join(f'<li>{esc(str(d.get("title") or ""))}: {esc(d.get("what") or "")}</li>'
                    for d in differences or [])
    delivered_note = (f'<span class="warn">{esc(delivered.get("why") or "")}</span>'
                      if delivered.get('source') != 'resend' else 'Resend HTML, as shipped')
    writer_line = esc(json.dumps(writer or {}))
    srcdoc_d = esc(inert(delivered.get('html') or '') or '<p>Not available.</p>', quote=True)
    srcdoc_s = esc(inert(shadow_html or '') or '<p>Not built.</p>', quote=True)
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Fact copy comparison</title><style>{_STYLE}</style></head><body>
<h1>Fact copy shadow vs the delivered letter</h1>
<div class="box"><b>{esc(family_label)}</b>, letter day {esc(day)}.
Capture built {esc(inv.get('built_at') or '')}, code {esc(inv.get('code') or '')}.
<br><b>Graded: no.</b> Nothing on this page has been graded. An ungraded letter is never a clean letter.
<br><b>Capture: {esc(inv.get('status') or '')}.</b> {inv.get('emails_read')} emails read by the writer.
<ul>{reasons}</ul>
<details><summary>{len(inv.get('filtered_before_writer') or [])} gathered email(s) not handed to the writer</summary><ul>{filtered}</ul></details>
</div>
<div class="box"><b>Delivered letter:</b> {delivered_note}
{(' sent ' + esc(str(delivered.get('sent_at') or ''))) if delivered.get('sent_at') else ''}.
<br><b>Shadow letter:</b> facts copied {report.get('facts_copied', 0)},
blanked {report.get('facts_blanked', 0)}, deadline unclear {report.get('deadline_unclear', 0)},
neutral notes {report.get('neutral_notes', 0)}, kept in history {report.get('history', 0)}.
Writer: {writer_line}
<br><b>Second reader:</b> {reader_line}
<br><b>The reader found, the writer left out</b> (reported, never added):
<ul>{left_out or '<li>none</li>'}</ul>
<b>Rows the renderer did not print as copied</b> (renderer passes, not this path):
<ul>{diffs or '<li>none</li>'}</ul></div>
<div class="pair"><div><h2>Delivered</h2><iframe sandbox srcdoc="{srcdoc_d}"></iframe></div>
<div><h2>Shadow (fact copy)</h2><iframe sandbox srcdoc="{srcdoc_s}"></iframe></div></div>
<h2>Every row, for the reviewer</h2>
<p>Mark each row right or wrong against the original email, not against the other letter.</p>
<table>{head}{_table_rows('Delivered', d_rows, False)}{_table_rows('Shadow', s_rows, True)}</table>
</body></html>"""


# ----------------------------------------------------- one family, end to end


def household_ids(db, user_id: str) -> List[str]:
    """Every account in this family's household (a paired partner's mail
    is the household's own, never another account's). Read-only."""
    try:
        with db._connection() as con:
            row = con.execute('SELECT household_id FROM users WHERE id = ?',
                              (user_id,)).fetchone()
            if not row or not row[0]:
                return [str(user_id)]
            ids = [str(r[0]) for r in con.execute(
                'SELECT id FROM users WHERE household_id = ?', (row[0],)).fetchall()]
        return ids or [str(user_id)]
    except Exception:  # noqa: BLE001
        return [str(user_id)]


def run_family(capture: dict, *, children: List[dict], user_id: str, tz_name: str,
               family_label: str, delivered: dict, writer_payload: Optional[dict] = None,
               client=None, model=None, household: Optional[List[str]] = None,
               reader=None, with_reader: bool = False, writer_model: str = '',
               before_call=None) -> dict:
    """Build the shadow letter from one capture and lay it beside the
    delivered one. ``writer_payload`` given: no model call (canned rows).
    ``reader``: the independent second reader (``fact_reader``), off
    unless given. Returns the two HTML pages plus the numbers; writes
    nothing."""
    import fact_copy
    inv = inventory(capture)
    day = inv['letter_day'] or date.today().isoformat()
    emails = capture_emails(capture)
    writer = {'vendor': 'canned', 'model': ''}
    if writer_payload is None:
        writer_payload = fact_copy.run_writer(children, emails, day, tz_name, user_id,
                                              client=client, model=model)
        writer = dict(writer_payload.get('_writer') or {})
        try:
            import llm_client
            writer['vendor'] = llm_client.writer_vendor()
        except Exception:
            pass
    reader_error = ''
    if with_reader and reader is None:
        # Built after the writer, so the vendor check reads the model that
        # actually wrote these rows (a canned file must say which model).
        import fact_reader
        actual = (writer.get('model') or writer_model
                  or (writer_payload.get('_writer') or {}).get('model') or 'unknown')
        try:
            reader = fact_reader.make_reader(writer_model=actual, user_id=user_id)
            reader.before_call = before_call
        except Exception as exc:  # noqa: BLE001
            reader_error = f'second reader not built: {exc}'[:300]
    if with_reader and reader is None:
        parsed = {'error': reader_error or 'second reader not built', 'error_code': 'reader'}
    else:
        parsed = fact_copy.build_letter(writer_payload, emails, children, user_id, tz_name, day,
                                        household_ids=household, reader=reader)
    if parsed.get('error'):
        shadow_html = ''
        diffs = [{'title': '(whole letter)', 'what': 'refused: ' + parsed['error']}]
        report = {}
    else:
        shadow_html = fact_copy.render_letter(parsed, children, day, tz_name)
        diffs = fact_copy.render_differences(parsed, shadow_html, day)
        report = fact_copy.facts_report(parsed)
    page = comparison_page(family_label=family_label, inv=inv, delivered=delivered,
                           shadow_html=shadow_html, fact_parsed=None if parsed.get('error') else parsed,
                           differences=diffs, report=report, writer=writer)
    return {'inventory': inv, 'shadow_html': shadow_html, 'page': page,
            'report': report, 'differences': diffs, 'parsed': parsed,
            'writer': writer, 'refused': bool(parsed.get('error')),
            'reader_error': reader_error}


# ------------------------------------------------- the shadow run on the box

PILOT_DAY = '2026-10-15'


def pick_capture(user_id: str, file: str = '', day: str = PILOT_DAY):
    """``(name, capture_dict)`` for this family: the named file, else the
    newest capture whose letter day is ``day``. ``(None, None)`` if none."""
    import grader_capture
    name = file
    if not name:
        for entry in grader_capture.list_captures(user_id):
            if str(entry.get('letter_day') or '') == day and not entry.get('error'):
                name = entry['file']
                break
    if not name:
        return None, None
    raw = grader_capture.read_capture(user_id, name)
    if raw is None:
        return None, None
    try:
        return name, json.loads(raw)
    except ValueError:
        return None, None


def shadow_for_family(db, email: str, *, file: str = '', day: str = PILOT_DAY,
                      execute: bool = False, writer_payload: Optional[dict] = None,
                      fetch_fn=None, with_reader: bool = False, before_call=None) -> dict:
    """One pilot family. Dry (``execute`` False): the capture's inventory
    only, no model call, nothing saved. Execute: one writer call, the
    shadow letter and the comparison page saved to the shadow folder.
    Never mails anyone, never writes a customer table."""
    import grader_capture
    email = (email or '').strip().lower()
    if not grader_capture.enabled_for(email):
        return {'user': email, 'error': 'not a capture family'}
    user = db.get_user_by_email_ci(email)
    if not user:
        return {'user': email, 'error': 'no such user'}
    name, capture = pick_capture(user['id'], file=file, day=day)
    if capture is None:
        return {'user': email, 'error': f'no capture for {file or day}',
                'blocked': 'no capture on disk for that day'}
    inv = inventory(capture)
    out = {'user': email, 'handle': family_handle(email), 'capture': name, 'letter_day': inv['letter_day'],
           'capture_status': inv['status'], 'capture_reasons': inv['reasons'],
           'emails_read': inv['emails_read'],
           'filtered_before_writer': len(inv['filtered_before_writer'])}
    if not execute:
        out['would'] = ('one writer call over the captured emails, then the '
                        'shadow letter and the comparison page saved to the '
                        'shadow folder; nothing mailed')
        return out
    children = [c for c in (db.get_user_children(user['id']) or []) if c.get('name')]
    tz_name = str(user.get('timezone') or 'America/New_York')
    delivered = delivered_for_capture(db, user['id'], capture, fetch_fn=fetch_fn)
    handle = family_handle(email)
    result = run_family(capture, children=children, user_id=str(user['id']),
                        tz_name=tz_name, family_label=handle,
                        delivered=delivered, writer_payload=writer_payload,
                        household=household_ids(db, str(user['id'])),
                        with_reader=with_reader, before_call=before_call)
    out['reader_error'] = result.get('reader_error') or ''
    out['reader_usage'] = dict(result['report'].get('reader_usage') or {})
    import oneshot_digest as od
    base = f'{handle}-factcopy@shadow.example'
    out['delivered_source'] = delivered.get('source')
    out['refused'] = result['refused']
    out['report'] = result['report']
    out['render_differences'] = result['differences']
    out['writer'] = result['writer']
    if result['shadow_html']:
        out['shadow_letter'] = od.save_shadow_artifact(
            base, f'[fact copy shadow] {inv["letter_day"]}', inert(result['shadow_html']))
    out['comparison'] = od.save_shadow_artifact(
        f'{handle}-factcompare@shadow.example',
        f'[fact copy comparison] {inv["letter_day"]}', result['page'])
    out['handle'] = handle
    print(f'[fact-copy] family={handle} day={inv["letter_day"]} '
          f'capture={inv["status"]} delivered={delivered.get("source")} '
          f'refused={result["refused"]} rows={result["report"].get("rows", 0)} '
          f'copied={result["report"].get("facts_copied", 0)} '
          f'blanked={result["report"].get("facts_blanked", 0)} '
          f'render_differences={len(result["differences"])}')
    return out


def log_summary(res: dict) -> str:
    """Counts only, never a row title or an email subject (house rule:
    customer content stays out of the logs)."""
    rep = res.get('report') or {}
    return (f"family={res.get('handle') or '?'} capture={res.get('capture_status')} "
            f"error={res.get('error') or ''} refused={res.get('refused')} "
            f"rows={rep.get('rows', 0)} copied={rep.get('facts_copied', 0)} "
            f"blanked={rep.get('facts_blanked', 0)} "
            f"render_differences={len(res.get('render_differences') or [])} "
            f"reader={rep.get('reader', 'off')} reader_calls={rep.get('reader_calls', 0)} "
            f"reader_failed={rep.get('reader_failed_calls', 0)} "
            f"reader_skipped={rep.get('reader_skipped_parts', 0)} "
            f"reader_usd={(rep.get('reader_usage') or {}).get('usd', 'n/a')} "
            f"reader_error={'yes' if res.get('reader_error') else 'no'} "
            f"saved={'yes' if res.get('comparison') else 'no'}")
