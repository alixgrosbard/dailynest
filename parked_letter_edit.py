"""Fix a parked letter's rows before it mails (founder 2026-09-02).

The pre-build parks a family's finished letter hours before their slot and
mails those exact bytes at send time. Until now the only ways to change a
parked letter were to discard it (a rebuild runs the same code and makes
the same letter) or to hand-edit the raw HTML. Becky's 12pm letter went
out with two paragraph-length to-dos because there was no third door.

This is the third door. When a letter parks, the rows the renderer was
handed are saved next to the parked bytes (one `app_state` row per hold,
`parked_rows:<hold_id>`, in the database; it used to be a JSON file under
`parked_rows/` on the Render disk). The review
email and a signed page then offer real buttons: hide this row, fix this
title. Each edit re-renders the letter from the SAVED rows with the same
renderer the build used, pinned to the build's own clock, with no inbox
fetch and no model call, and stores the new bytes IN PLACE on the same
hold, so the release time and every signed link stay valid.

A hidden row is also hidden in the family's store (reason 'parked_edit'),
so it lands in the Hidden footer with one tap back, is not re-injected by
the today-row safety net, and does not ride tomorrow's Remember block. A
fixed title is written to the store too, so tomorrow's letter carries the
fix. Nothing is deleted.

A letter parked before this shipped has no saved rows; the page says so
and offers discard. Advance ledger snapshots are never editable here.

PARKED_LETTER_EDIT_ENABLED is a kill switch (unset = ON). It gates saving
the rows and the buttons; nothing changes for a family unless a person
clicks. SUNSET: retire when the Ledger's own review replaces it.
"""
import copy
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone

BASE_URL = 'https://dailynest.io'
ROW_KINDS = ('events', 'action_items', 'schedule_changes', 'items_to_bring')
KIND_LABEL = {
    'events': 'event',
    'action_items': 'to-do',
    'schedule_changes': 'change',
    'items_to_bring': 'bring',
}
HIDE_REASON = 'parked_edit'
MAX_TITLE_CHARS = 160
MIN_TITLE_CHARS = 3


def edit_enabled() -> bool:
    """Kill switch, unset = ON. Read at call time."""
    raw = (os.environ.get('PARKED_LETTER_EDIT_ENABLED') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


# ------------------------------------------------------------ signing --

def _secret() -> bytes:
    return os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')


def _sig(hold_id, user_id) -> str:
    payload = f"freeze_rows:{hold_id}:{user_id}".encode('utf-8')
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()[:32]


def signed_rows_url(base_url, hold_id, user_id, hide_key=None) -> str:
    """Tamper-proof link to the rows page for one parked letter. Binds
    (hold_id, user_id) to SECRET_KEY; no credential rides in the inbox.
    `hide_key` deep-links to the confirm step for one row."""
    if not hold_id or not user_id:
        return ''
    url = f"{(base_url or BASE_URL).rstrip('/')}/freeze/rows/{hold_id}?t={_sig(hold_id, user_id)}"
    if hide_key:
        from urllib.parse import quote
        url += f"&hide={quote(str(hide_key), safe='')}"
    return url


def verify_rows_token(hold_id, user_id, token) -> bool:
    if not hold_id or not user_id or not token:
        return False
    return hmac.compare_digest(_sig(hold_id, user_id), str(token))


# ------------------------------------------------------------- storage --

ROWS_PREFIX = 'parked_rows:'
BACKUP_PREFIX = 'parked_rows_backup:'
# Rows and refold backups older than this are dropped opportunistically by
# save_rows. A parked letter mails within a day; nothing reads these later.
PRUNE_AFTER_DAYS = 30


def _key(hold_id) -> str:
    # int() so a hold id can never become part of another key.
    return f'{ROWS_PREFIX}{int(hold_id)}'


def _legacy_path(hold_id) -> str:
    """Where a letter parked before the rows moved into the database kept
    them on the persistent disk. Read once, only to carry an old file across;
    nothing writes it any more."""
    db_path = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
    root = os.path.dirname(db_path) or '/var/data'
    return os.path.join(root, 'parked_rows', f'{int(hold_id)}.json')


def _stored_text(hold_id):
    """The stored rows text for one hold, carrying a legacy file across first
    when the table has no row yet. None when there is nothing. A database
    that cannot be reached raises."""
    import app_state
    key = _key(hold_id)
    raw = app_state.get(key)
    if raw is None:
        app_state.migrate_legacy_json_file(key, _legacy_path(hold_id))
        raw = app_state.get(key)
    return raw


def snapshot_parsed(parsed) -> dict:
    """A JSON-safe deep copy of the rows the renderer was handed. Taken
    BEFORE the render so a re-render replays the same input; the render
    mutates titles in place (kid-name strip, shortening) and replaying an
    already-mutated copy would apply those passes twice."""
    return json.loads(json.dumps(parsed or {}, default=str))


def save_rows(hold_id, parsed, email_count, recipients, now_local=None,
              edits=None) -> str:
    """Write the saved rows for one hold. Returns the key. A write failure
    propagates, exactly as a failed file write did; the park's caller treats
    it as non-fatal."""
    import app_state
    payload = {
        'hold_id': int(hold_id),
        'saved_at': datetime.now(timezone.utc).isoformat(),
        'email_count': int(email_count or 0),
        'recipients': list(recipients or []),
        'now_local': now_local,
        'edits': list(edits or []),
        'parsed': parsed if isinstance(parsed, dict) else {},
    }
    key = _key(hold_id)
    app_state.set(key, json.dumps(payload, sort_keys=True, default=str))
    _prune_old()
    return key


def _prune_old():
    """Drop rows and backups not written for PRUNE_AFTER_DAYS. A prune
    failure never fails a save."""
    for prefix in (ROWS_PREFIX, BACKUP_PREFIX):
        try:
            import app_state
            app_state.prune(prefix, PRUNE_AFTER_DAYS)
        except Exception as exc:  # noqa: BLE001
            print(f'[parked-edit] prune of {prefix}* skipped (non-fatal): {exc}')


def load_rows(hold_id):
    try:
        raw = _stored_text(hold_id)
        if raw is None:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) and isinstance(
            data.get('parsed'), dict) else None
    except Exception as exc:  # noqa: BLE001 - unreadable reads as "no rows"
        if not isinstance(exc, (ValueError, TypeError)):
            print(f'[parked-edit] saved rows unreadable for hold {hold_id}: {exc}')
        return None


def has_saved_rows(hold_id) -> bool:
    try:
        return _stored_text(hold_id) is not None
    except Exception:  # noqa: BLE001 - bad id or unreachable database
        return False


# ---------------------------------------------------------------- rows --

def _title_of(kind, row) -> str:
    if kind == 'action_items':
        return (row.get('task') or row.get('title') or '').strip()
    return (row.get('title') or row.get('task') or '').strip()


def _set_title(kind, row, title):
    if kind == 'action_items' and 'task' in row:
        row['task'] = title
        if 'title' in row:
            row['title'] = title
    else:
        row['title'] = title


def _date_of(kind, row) -> str:
    return str(row.get('date') or row.get('deadline') or row.get('start_time') or '')[:16]


def _kid_of(row) -> str:
    return str(row.get('child') or row.get('child_name') or row.get('kid') or '').strip()


def _hidden(row) -> bool:
    try:
        from oneshot_digest import _row_marked_hidden
        return _row_marked_hidden(row)
    except Exception:  # noqa: BLE001
        return bool(isinstance(row, dict) and row.get('_check_hidden'))


def _store_id(kind, row):
    if kind == 'action_items':
        return row.get('_action_id') or row.get('item_id')
    if kind == 'events':
        return row.get('event_id') or row.get('_event_id')
    return None


def row_key(kind, idx, row) -> str:
    """Stable enough to survive one email: position plus a fingerprint of
    the row's own words. A key whose fingerprint no longer matches the row
    at that position is refused, so a stale link never hides the wrong
    row after an earlier edit shifted the list."""
    digest = hashlib.sha1(
        f"{_title_of(kind, row)}|{_date_of(kind, row)}|{_kid_of(row)}".encode('utf-8')
    ).hexdigest()[:8]
    return f"{kind}:{idx}:{digest}"


def list_rows(saved) -> list:
    """Every row the parent would see, in letter order."""
    out = []
    parsed = (saved or {}).get('parsed') or {}
    for kind in ROW_KINDS:
        for idx, row in enumerate(parsed.get(kind) or []):
            if not isinstance(row, dict) or _hidden(row):
                continue
            out.append({
                'key': row_key(kind, idx, row),
                'kind': kind,
                'label': KIND_LABEL.get(kind, kind),
                'title': _title_of(kind, row),
                'kid': _kid_of(row),
                'date': _date_of(kind, row),
                'store_id': _store_id(kind, row),
            })
    return out


def find_row(saved, key):
    """(kind, idx, row) for a key, or None when it does not match a row."""
    try:
        kind, idx, _digest = str(key or '').split(':', 2)
        idx = int(idx)
    except ValueError:
        return None
    if kind not in ROW_KINDS:
        return None
    rows = ((saved or {}).get('parsed') or {}).get(kind) or []
    if not 0 <= idx < len(rows):
        return None
    row = rows[idx]
    if not isinstance(row, dict) or _hidden(row):
        return None
    if row_key(kind, idx, row) != key:
        return None
    return kind, idx, row


def visible_count(saved) -> int:
    return len(list_rows(saved))


def hide_row(saved, key):
    """Remove one row from the saved rows. Returns (kind, row)."""
    found = find_row(saved, key)
    if not found:
        raise LookupError('that row is not in the letter any more')
    kind, idx, row = found
    if visible_count(saved) <= 1:
        raise ValueError('that is the last row; discard the letter instead')
    del saved['parsed'][kind][idx]
    saved.setdefault('edits', []).append({
        'at': datetime.now(timezone.utc).isoformat(), 'action': 'hide',
        'kind': kind, 'title': _title_of(kind, row)})
    return kind, row


def clean_title(title) -> str:
    t = str(title or '').replace('—', ', ').replace('--', ', ')
    t = re.sub(r'\s+', ' ', t)
    t = re.sub(r'\s+([,;:.!?])', r'\1', t).strip()
    return t[:MAX_TITLE_CHARS].strip()


def retitle_row(saved, key, title):
    """Replace one row's title. Returns (kind, row, old_title)."""
    new = clean_title(title)
    if len(new) < MIN_TITLE_CHARS:
        raise ValueError('that title is too short')
    found = find_row(saved, key)
    if not found:
        raise LookupError('that row is not in the letter any more')
    kind, _idx, row = found
    old = _title_of(kind, row)
    _set_title(kind, row, new)
    saved.setdefault('edits', []).append({
        'at': datetime.now(timezone.utc).isoformat(), 'action': 'title',
        'kind': kind, 'title': old, 'new_title': new})
    return kind, row, old


# ---------------------------------------------------------------- store --

def store_hide(db, user_id, kind, row) -> bool:
    """Hide the matching store row so the Hidden footer, the safety net
    and tomorrow's Remember block all agree with the letter. Never raises."""
    rid = _store_id(kind, row)
    if not (db and user_id and rid):
        return False
    try:
        if kind == 'events':
            return bool(db.mark_event_hidden(user_id, rid, HIDE_REASON))
        if kind == 'action_items':
            return bool(db.mark_action_hidden(user_id, rid, HIDE_REASON))
    except Exception as e:  # noqa: BLE001
        print(f"[parked-edit] store hide skipped (non-fatal): {e}")
    return False


def store_retitle(db, user_id, kind, row, title) -> bool:
    rid = _store_id(kind, row)
    if not (db and user_id and rid):
        return False
    try:
        if kind == 'events' and hasattr(db, 'update_pending_event_title'):
            return bool(db.update_pending_event_title(user_id, rid, title))
        if kind == 'action_items' and hasattr(db, 'update_action_item_task'):
            return bool(db.update_action_item_task(user_id, rid, title))
    except Exception as e:  # noqa: BLE001
        print(f"[parked-edit] store retitle skipped (non-fatal): {e}")
    return False


# -------------------------------------------------------------- render --

def _pinned_clock(saved):
    raw = (saved or {}).get('now_local')
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else None


def rerender(db, hold, saved, base_url=BASE_URL):
    """The same renderer the build used, over the saved rows, with no
    inbox and no model. Returns (html, text, subject)."""
    from digest_sender import DigestSender
    from oneshot_format import stamp_live_format
    parsed = copy.deepcopy(saved['parsed'])
    sender = DigestSender(None, base_url, db, user_id=hold['user_id'])
    sender._oneshot_path = True
    sender._oneshot_read_only = True
    sender._no_model_render = True
    stamp_live_format(sender)
    clock = _pinned_clock(saved)
    if clock is not None:
        sender._v2_local_now_cache = clock
    try:
        recipients = json.loads(hold.get('recipients') or '[]')
    except (TypeError, ValueError):
        recipients = []
    recipients = [r for r in (recipients or []) if r] or [hold.get('user_email') or '']
    count = saved.get('email_count') or parsed.get('_email_count', 0) or 0
    out = sender.generate_and_send(recipients, parsed, int(count), dry_run=True)
    if not isinstance(out, dict) or not (out.get('html') or '').strip():
        raise RuntimeError('re-render produced no letter')
    subject = out.get('subject') or hold.get('subject') or 'Your DailyNest digest'
    try:
        subject = sender._thread_unique_subject(subject, force=True)
    except Exception:  # noqa: BLE001
        pass
    return out['html'], out.get('text') or '', subject


# ---------------------------------------------------------------- edit --

def editable(db, hold_id):
    """(hold, saved, reason) — hold and saved are None when not editable."""
    import first_letter_freeze as flf
    hold = db.get_held_digest(hold_id) if hold_id else None
    if not hold:
        return None, None, 'no such parked letter'
    if hold.get('status') != 'held':
        return hold, None, f"this letter is marked \"{hold.get('status')}\" and is no longer parked"
    if not flf.is_reviewable_freeze_hold(hold.get('reasons')):
        return hold, None, 'this letter is not one a person may edit'
    saved = load_rows(hold_id)
    if not saved:
        return hold, None, ('this letter was parked before row editing existed; '
                            'discard it to rebuild, or hand-edit the HTML')
    return hold, saved, ''


def _refold_inventory(saved):
    """Compact row facts for an authenticated operator, without recipients."""
    out = []
    for row in list_rows(saved):
        _kind, _idx, fact = find_row(saved, row['key'])
        item = {k: row[k] for k in ('kind', 'title', 'date')}
        item['time'] = str(fact.get('time') or '')
        item['fact_sha256'] = hashlib.sha256(json.dumps(
            fact, sort_keys=True, default=str).encode('utf-8')).hexdigest()
        out.append(item)
    return out


def _clear_game_fold_guards(parsed):
    """Drop the one-brain duplicate-pass marker before rows are persisted."""
    for row in (parsed or {}).get('events') or []:
        if isinstance(row, dict):
            row.pop('_one_brain_game_fold_guard', None)


def _refold_has_context(parsed):
    """Whether a renderer-visible event/task relationship is provable.

    Context is display-only.  The helper returns copies, so this check cannot
    change saved facts or move an action out of ``action_items``.
    """
    try:
        from digest_sender import DigestSender
        from event_context import build_context_rows
        events, _standalone_actions = build_context_rows(
            (parsed or {}).get('events') or [],
            (parsed or {}).get('action_items') or [],
            DigestSender._one_brain_row_is_visible)
        return any(event.get('_context_actions') for event in events)
    except Exception:  # noqa: BLE001
        # A parked-letter repair must remain conservative if the renderer's
        # display helper is unavailable or cannot prove the relationship.
        return False


def refold(db, hold_id, execute=False, expected_html_sha256=None,
           base_url=BASE_URL):
    """Preview or replace a held letter using only its saved duplicate rows.

    No inbox, model, send, or persistent hide. Execute requires a reviewed
    HTML hash; a conditional update prevents overwriting a release or edit.
    """
    if not edit_enabled():
        raise RuntimeError('row editing is switched off')
    hold, saved, why = editable(db, hold_id)
    if not saved:
        raise RuntimeError(why)
    if saved.get('hold_id') != int(hold_id) or _pinned_clock(saved) is None:
        raise RuntimeError('saved rows lack the matching hold or pinned build time')
    if not visible_count(saved):
        raise RuntimeError('the saved snapshot has no editable rows')
    original_html = hold.get('html') or ''
    original_hash = hashlib.sha256(original_html.encode('utf-8')).hexdigest()
    if execute:
        if not re.fullmatch(r'[0-9a-f]{64}', str(expected_html_sha256 or '')):
            raise ValueError('execute requires the preview original_html_sha256 hash')
        if not hmac.compare_digest(original_hash, expected_html_sha256):
            raise RuntimeError('the parked HTML changed; preview it again')
    import app_state
    key = _key(hold_id)
    original_rows_text = app_state.get(key)
    if original_rows_text is None or json.loads(original_rows_text) != saved:
        raise RuntimeError('the saved rows changed; preview it again')
    candidate = copy.deepcopy(saved)
    from oneshot_digest import (_one_brain_fold_paraphrase_twins,
                                _one_brain_group_game_occurrences)
    _one_brain_group_game_occurrences(candidate['parsed'])
    _one_brain_fold_paraphrase_twins(
        candidate['parsed'], db.get_user_children(hold['user_id']) or [])
    _clear_game_fold_guards(candidate['parsed'])
    before, after = visible_count(saved), visible_count(candidate)
    has_context = _refold_has_context(candidate['parsed'])
    result = {'ok': True, 'hold_id': int(hold_id), 'dry_run': not execute,
              'changed': False, 'original_html_sha256': original_hash,
              'before_rows': _refold_inventory(saved),
              'after_rows': _refold_inventory(candidate)}
    if after >= before and not has_context:
        return result
    if after < 1:
        raise RuntimeError('refold would leave no rows; nothing was changed')
    html, text, _subject = rerender(db, hold, candidate, base_url=base_url)
    rendered_count = html.count('<!--dn-row-->')
    if rendered_count != after or not text.strip():
        raise RuntimeError('the rendered rows do not match the saved rows; nothing was changed')
    changed = html != original_html or text != (hold.get('text_body') or '')
    result['changed'] = changed
    if not changed:
        return result
    result.update(html=html, text=text, rendered_row_count=rendered_count,
                  updated_html_sha256=hashlib.sha256(html.encode('utf-8')).hexdigest())
    if not execute:
        return result

    candidate.setdefault('edits', []).append({
        'at': datetime.now(timezone.utc).isoformat(), 'action': 'refold',
        'before': before, 'after': after, 'original_html_sha256': original_hash})
    candidate['saved_at'] = datetime.now(timezone.utc).isoformat()
    # Audit backup of the original bytes and snapshot, written BEFORE anything
    # changes and kept in app_state (not a file), so both surfaces can be
    # recovered together. A backup that cannot be written stops the refold.
    backup_key = (f"{BACKUP_PREFIX}{int(hold_id)}:"
                  f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}")
    app_state.set(backup_key, json.dumps({'hold': hold, 'saved': saved},
                                         sort_keys=True, default=str))
    candidate_text = json.dumps(candidate, sort_keys=True, default=str)
    # Order matters: the held letter is updated first, under a conditional
    # UPDATE that also re-reads the stored rows, and the rows are written only
    # after that commits. So the stored rows change only when the re-render and
    # the held_digests update both succeeded; any earlier failure leaves the
    # old rows untouched. If the rows write itself then fails, the held letter
    # is put back (conditionally, only while it still carries our bytes).
    with db._connection() as conn:
        cur = conn.execute(
            "UPDATE held_digests SET html=?, text_body=? WHERE id=? "
            "AND status='held' AND html=? "
            "AND COALESCE(subject,'')=? AND COALESCE(reasons,'')=? "
            "AND COALESCE(recipients,'')=? AND COALESCE(text_body,'')=?",
            (html, text, int(hold_id), original_html,
             hold.get('subject') or '', hold.get('reasons') or '',
             hold.get('recipients') or '', hold.get('text_body') or ''))
        if cur.rowcount != 1:
            raise RuntimeError('the letter changed or is no longer parked; preview it again')
        if app_state.get(key) != original_rows_text:
            raise RuntimeError('the saved rows changed; preview it again')
    try:
        app_state.set(key, candidate_text)
    except Exception:
        try:
            with db._connection() as conn:
                conn.execute(
                    "UPDATE held_digests SET html=?, text_body=? WHERE id=? "
                    "AND status='held' AND html=?",
                    (original_html, hold.get('text_body'), int(hold_id), html))
        except Exception as restore_err:  # noqa: BLE001
            print(f'[parked-refold] hold_id={int(hold_id)} could not put the '
                  f'held letter back; backup {backup_key}: {restore_err}')
        raise
    result['backup_key'] = backup_key
    print(f'[parked-refold] hold_id={int(hold_id)} rows={before}->{after}')
    return result


def apply_edit(db, hold_id, action, key, title=None, base_url=BASE_URL) -> dict:
    """One edit, end to end: change the saved rows, mirror it to the store,
    re-render, store the new bytes on the SAME hold. Returns a summary or
    raises with a plain-English message."""
    if not edit_enabled():
        raise RuntimeError('row editing is switched off')
    hold, saved, why = editable(db, hold_id)
    if not saved:
        raise RuntimeError(why)
    user_id = hold.get('user_id')
    before = visible_count(saved)
    if action == 'hide':
        kind, row = hide_row(saved, key)
        stored = store_hide(db, user_id, kind, row)
        what = f"hid \"{_title_of(kind, row)}\""
    elif action == 'title':
        kind, row, old = retitle_row(saved, key, title)
        stored = store_retitle(db, user_id, kind, row, _title_of(kind, row))
        what = f"renamed \"{old}\" to \"{_title_of(kind, row)}\""
    else:
        raise ValueError('unknown action')
    html, text, subject = rerender(db, hold, saved, base_url=base_url)
    if '<!--dn-row-->' not in html and visible_count(saved) > 0:
        raise RuntimeError('the re-rendered letter had no rows; nothing was changed')
    ok = db.update_held_digest_content(hold_id, html=html, subject=subject,
                                       text_body=text)
    if not ok:
        raise RuntimeError('the letter is not parked any more (already released?)')
    save_rows(hold_id, saved['parsed'], saved.get('email_count'),
              saved.get('recipients'), now_local=saved.get('now_local'),
              edits=saved.get('edits'))
    print(f"[parked-edit] hold_id={hold_id} user={hold.get('user_email')} "
          f"{action} rows {before}->{visible_count(saved)} store={'yes' if stored else 'no'}")
    return {'ok': True, 'hold_id': int(hold_id), 'what': what,
            'store_updated': bool(stored), 'rows': list_rows(saved),
            'row_count': visible_count(saved), 'subject': subject}
