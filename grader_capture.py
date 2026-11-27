"""Save what each letter was built from, so the grader can check it.

The offline grader (``source_checked_grader.py``, PR 613) can only call a
letter clean when it knows every email the writer was handed. Old letters
never kept that list: on Oct 14 Astra could fully check 0 of 20, because a
letter's links show what it cited, not what it left out. Founder, Oct 15:
start saving it from tonight for four families, then grade those letters.

A live one-brain build for a family on ``CAPTURE_ACCOUNTS`` writes one JSON
file per build to the persistent disk:

- every email the writer read, with its text cut the way the writer cuts it
  at full size (attachment text included, since the reader appends it to the
  body). On a heavy day the writer plan may shorten some emails further or
  leave the least kid-relevant out; ``writer_plan`` records how many, and a
  letter with any shortened or left-out email cannot be fully checked;
- the gathered list before generated mail and round-ups were removed, so a
  dropped source is visible too;
- the Remember block and the open saved rows the build could carry;
- the rows the letter kept, hidden ones included, with their source ids.

The delivered letter is matched afterwards from Resend: it is the first
letter sent to that family after the capture's ``built_at`` (a retried build
writes a second file; the newest one before the send is the one that
shipped).

Disk only: never R2, Notion or Git, because these are customer emails.
Files older than ``KEEP_DAYS`` are deleted on the next write, and the
oldest files go first whenever the whole folder passes ``MAX_TOTAL_BYTES``
(the disk is shared with the database). Fail-open:
an error here is logged and the letter carries on untouched. No env var,
because the Render web service is at its 300-variable cap; the list below
is the switch, and emptying it stops all capture.

SUNSET: delete this module and its two call sites once the grader has a
frozen answer set that no longer needs new captures.
"""

import json
import os
import re
import secrets
import time
from datetime import datetime, timezone

CAPTURE_ACCOUNTS = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
})

KEEP_DAYS = 21
MAX_TOTAL_BYTES = 150 * 1024 * 1024
FORMAT_VERSION = 1

_NAME_RE = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{6}Z_[0-9a-f]{6}\.json$')
_ROW_KINDS = ('events', 'action_items', 'schedule_changes',
              'items_to_bring', 'coming_up')
_EMAIL_KEYS = ('id', 'threadId', 'message_id', 'in_reply_to', 'received_at',
               'date', 'sender', 'to', 'subject', 'snippet', 'has_pdf',
               'has_ics', 'has_docx', 'has_xlsx', 'has_image', 'ics_prose',
               # Whether every attachment was read: the letter standard's
               # missed-asks check cannot judge an email whose attachment
               # was never transcribed (letter_standard_report.py).
               'attachment_extraction_status', 'pdf_extraction_failed',
               'pdf_no_text')


def enabled_for(user_email):
    return (user_email or '').strip().lower() in CAPTURE_ACCOUNTS


def capture_root():
    db_path = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
    return os.path.join(os.path.dirname(db_path) or '/var/data',
                        'grader_captures')


_USER_ID_RE = re.compile(r'^[A-Za-z0-9-]{1,64}$')


def _user_dir(user_id):
    """The family's own folder. User ids are UUID strings in production
    (an int-only folder name failed every capture from Oct 15 to 17), so
    any id of letters, digits and dashes is accepted and anything else,
    a slash or a dot included, is refused so a path cannot leave the
    capture folder."""
    uid = str(user_id or '').strip()
    if not _USER_ID_RE.fullmatch(uid):
        raise ValueError('unusable user id')
    return os.path.join(capture_root(), uid)


def _email_record(email):
    if not isinstance(email, dict):
        return {'unreadable': True}
    rec = {k: email.get(k) for k in _EMAIL_KEYS if k in email}
    body = email.get('body') or ''
    try:
        import oneshot_digest as od
        text = od.trim_body(body, od._writer_body_cap(email),
                            od._writer_attach_cap(email))
    except Exception:
        text = body
    rec['writer_text'] = text
    rec['body_chars'] = len(body)
    rec['writer_text_cut'] = len(text) < len(body)
    return rec


def _gathered_record(email):
    if not isinstance(email, dict):
        return {'unreadable': True}
    return {k: email.get(k) for k in
            ('id', 'threadId', 'received_at', 'sender', 'subject')}


def _letter_rows(parsed):
    rows = {}
    for kind in _ROW_KINDS:
        items = (parsed or {}).get(kind) or []
        rows[kind] = [r for r in items if isinstance(r, dict)]
    return rows


def _prune(now, keep=None):
    """Delete captures past KEEP_DAYS, leftover .tmp files, then the oldest
    captures until the whole folder is under MAX_TOTAL_BYTES. The file just
    written (``keep``) is never the one removed."""
    cutoff = now - KEEP_DAYS * 86400
    files = []
    try:
        root = capture_root()
        for uid in os.listdir(root):
            folder = os.path.join(root, uid)
            if not os.path.isdir(folder):
                continue
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                st = os.stat(path)
                stale_tmp = (name.endswith('.json.tmp')
                             and st.st_mtime < now - 3600)
                if stale_tmp or (_NAME_RE.fullmatch(name)
                                 and st.st_mtime < cutoff):
                    os.remove(path)
                elif _NAME_RE.fullmatch(name):
                    files.append((st.st_mtime, st.st_size, path))
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total <= MAX_TOTAL_BYTES:
                break
            if path == keep:
                continue
            os.remove(path)
            total -= size
    except OSError as e:
        print(f'[grader-capture] prune skipped: {e}')


def capture(user_id, user_email, today_iso, *, emails, gathered=None,
            remember='', open_actions=None, open_events=None, parsed=None,
            path='', caller=''):
    """Write one build's inputs and kept rows. Returns the file name, or
    None when the family is not on the list or anything fails."""
    try:
        if not user_id or not enabled_for(user_email):
            return None
        now = time.time()
        stamp = datetime.fromtimestamp(now, timezone.utc)
        name = (f"{stamp.strftime('%Y-%m-%dT%H%M%SZ')}_"
                f"{secrets.token_hex(3)}.json")
        record = {
            'format': FORMAT_VERSION,
            'user_id': str(user_id),
            'letter_day': today_iso,
            'built_at': stamp.isoformat(),
            'code': os.environ.get('RENDER_GIT_COMMIT', ''),
            'path': path,
            'caller': caller,
            'writer_plan': (parsed or {}).get('_writer_plan'),
            'emails': [_email_record(e) for e in (emails or [])],
            'gathered': (None if gathered is None
                         else [_gathered_record(e) for e in gathered]),
            'remember_block': remember or '',
            'open_actions': list(open_actions or []),
            'open_events': list(open_events or []),
            'letter_rows': _letter_rows(parsed),
            'summary': (parsed or {}).get('summary') or '',
        }
        folder = _user_dir(user_id)
        os.makedirs(folder, exist_ok=True)
        final = os.path.join(folder, name)
        tmp = final + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump(record, fh, default=str, ensure_ascii=False)
            os.replace(tmp, final)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        _prune(now, keep=final)
        n_rows = sum(len(v) for v in record['letter_rows'].values())
        print(f'[grader-capture] user={user_id} day={today_iso} '
              f'emails={len(record["emails"])} rows={n_rows} file={name}')
        return name
    except Exception as e:
        print(f'[grader-capture] skipped (non-fatal): {e}')
        return None


def list_captures(user_id, limit=200):
    """Newest first: name, built_at, letter_day, counts. Never raises."""
    out = []
    try:
        folder = _user_dir(user_id)
        names = sorted((n for n in os.listdir(folder) if _NAME_RE.fullmatch(n)),
                       reverse=True)[:limit]
    except (OSError, ValueError, TypeError):
        return out
    for name in names:
        entry = {'file': name}
        try:
            with open(os.path.join(folder, name), encoding='utf-8') as fh:
                rec = json.load(fh)
            entry.update({
                'built_at': rec.get('built_at'),
                'letter_day': rec.get('letter_day'),
                'path': rec.get('path'),
                'code': rec.get('code'),
                'emails': len(rec.get('emails') or []),
                'gathered': (None if rec.get('gathered') is None
                             else len(rec.get('gathered'))),
                'rows': sum(len(v) for v in
                            (rec.get('letter_rows') or {}).values()),
            })
        except (OSError, ValueError) as e:
            entry['error'] = f'unreadable: {e}'
        out.append(entry)
    return out


def read_capture(user_id, name):
    """The raw JSON text of one capture for this user, or None. Refuses any
    name we did not write, so a path can never leave the user's folder."""
    base = os.path.basename(name or '')
    if not _NAME_RE.fullmatch(base):
        return None
    try:
        with open(os.path.join(_user_dir(user_id), base),
                  encoding='utf-8') as fh:
            return fh.read()
    except (OSError, ValueError, TypeError):
        return None
