"""A letter a person mails by hand goes THROUGH the app, so the app knows.

Carly Braathen, 2026-09-07 (Labor Day), her first morning as a customer.
Her 7am build was still writing at 8:28am ET, so an agent hand-built a
clean letter and mailed it straight through the Resend API. Nothing wrote
a digest_history row. Every guard that stops a second letter -- the
dup-send guard in main.py, the watchdog success-check, the catch-up loop,
recovery -- reads THAT table, so the app believed she had never been
mailed: the watchdog restarted her stuck build twice (three hours each),
the third try finished in 17 minutes and mailed her a second, weaker
letter at 2:20pm ET.

Two doors, both behind the admin key:

  send_hand_letter        Mail finished HTML through the normal send path
                          (same co-parent footers, same Resend idempotency
                          as a released hold), write the digest_history row
                          a normal send writes, and close a digest_jobs row,
                          so every guard sees the letter the moment it goes.
                          Refuses when the family already has this slot's
                          letter unless repeat=True.

  record_external_letter  A letter that ALREADY went out outside the app.
                          Writes the history row after the fact, with the
                          real sent_at, so the guards catch up. This is the
                          repair for a rule already broken, not the plan.

The rule itself lives in AGENTS.md and CLAUDE.md: never mail a customer
outside the app.
"""
import uuid
from datetime import datetime, timezone

HAND_SENT_STATE = 'hand_sent'
EXTERNAL_SEND_STATE = 'external_send'

# Reasons from digest_recovery._intentionally_quiet that a hand send must
# honour. 'needs to reconnect Gmail' is deliberately NOT here: the letter
# is already written, so a dead Gmail token is no reason to withhold it.
_HONOURED_QUIET = ('account off', 'digests paused', 'vacation pause',
                   'holder stopped digests')


def _now(now=None):
    now = now or datetime.now(timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def recipients_for(db, user, holder_only=False):
    """The household address first, then every active co-parent / nanny,
    exactly as a normal send addresses the letter. Fail-open to the
    holder alone."""
    out = [str(user.get('email') or '').strip()]
    seen = {out[0].lower()}
    if holder_only:
        return out
    try:
        for r in (db.get_user_recipients(user['id']) or []):
            em = str((r or {}).get('email') or '').strip()
            if em and em.lower() not in seen:
                seen.add(em.lower())
                out.append(em)
    except Exception as e:  # noqa: BLE001
        print(f"[hand-send] recipient read failed (holder only): {e}")
    return out


def _quiet_reason(db, user):
    try:
        import digest_recovery
        reason = digest_recovery._intentionally_quiet(db, user) or ''
    except Exception:  # noqa: BLE001
        return ''
    return reason if reason in _HONOURED_QUIET else ''


def _slot_key(user, now=None):
    """The send slot this letter belongs to, as a compact UTC stamp of the
    slot window's start (digest_recovery.slot_window_start_utc). Falls
    back to the family's local day when the slot cannot be read."""
    try:
        import digest_recovery
        since = digest_recovery.slot_window_start_utc(user, _now(now))
        return str(since).replace('-', '').replace(':', '').replace(' ', 'T')
    except Exception:  # noqa: BLE001
        pass
    try:
        import digest_recovery
        return _now(now).astimezone(digest_recovery._tz(user)).strftime('%Y%m%d')
    except Exception:  # noqa: BLE001
        return _now(now).strftime('%Y%m%d')


def hand_hold(user, subject, html, text=None, repeat=False, now=None):
    """A hold-shaped dict for web_server._send_held_digest_snapshot, which
    is the one send path for exact bytes. Its idempotency key is built
    from this id, so two hand sends of the same family for the same SEND
    SLOT collapse at Resend (a retry after a lost history write mails
    nothing twice) unless `repeat` mints a fresh id. Keyed by slot, not
    calendar day, because a 7am + 7pm family may legitimately get a hand
    letter in each slot (Bugbot on PR #352): a day-keyed id would make
    the evening send a silent Resend replay of the morning one."""
    hold_id = f"hand/{user['id']}/{_slot_key(user, now)}"
    if repeat:
        hold_id += '/' + uuid.uuid4().hex[:8]
    return {
        'id': hold_id,
        'user_id': user['id'],
        'user_email': user.get('email'),
        'html': html,
        'text_body': text or None,
        'subject': subject,
    }


def plan(db, user, subject, html, repeat=False, holder_only=False, now=None):
    """What a send would do, and whether it would be refused. Read-only."""
    import digest_recovery
    now = _now(now)
    already = digest_recovery.has_letter_today(db, user, now)
    quiet = _quiet_reason(db, user)
    refusals = []
    if already and not repeat:
        refusals.append("already has this slot's letter (repeat=1 for a "
                        "deliberate second copy)")
    if quiet:
        refusals.append(f'intentionally quiet ({quiet})')
    return {
        'user': user.get('email'),
        'subject': subject,
        'html_bytes': len(html or ''),
        'recipients': recipients_for(db, user, holder_only=holder_only),
        'already_has_letter': bool(already),
        'refusals': refusals,
        'would_refuse': bool(refusals),
    }


SENT_UNRECORDED = 'sent_unrecorded'
_HISTORY_WRITE_TRIES = 3


def _close_job(db, user_id, status, error=None):
    """One digest_jobs row, opened and closed in the same breath.

    Deliberately NOT opened before the send: a 'running' admin job that
    the process dies on between Resend accepting the letter and the
    history write is an orphan the watchdog would retry as a FULL digest
    (a second, different letter). With no running row there is nothing
    to retry; the only thing a crash in that window can leave is a
    missing history row, which /admin/record-letter-sent repairs.
    """
    try:
        job_id = db.create_digest_job(user_id, trigger_source='admin')
        db.complete_digest_job(job_id, status=status, error=error)
        return job_id
    except Exception as e:  # noqa: BLE001
        print(f"[hand-send] job row write failed (non-fatal): {e}")
        return None


def send_hand_letter(db, user, subject, html, text=None, repeat=False,
                     holder_only=False, now=None, send=None):
    """Mail finished HTML to the family through the app and record it.

    Returns a dict whose 'status' is 'sent', 'refused', 'failed' or
    'sent_unrecorded'. On 'sent' the digest_history row exists before
    this returns, so a build still in flight for this family skips at
    its own send point and the watchdog auto-resolves it instead of
    retrying it. 'sent_unrecorded' means the letter reached her inbox
    but the history row could NOT be written after three tries: the
    guards are blind to it exactly as they were for Carly, so the caller
    must run /admin/record-letter-sent now; the job row is closed
    'failed' with that instruction, never 'success'.
    """
    p = plan(db, user, subject, html, repeat=repeat,
             holder_only=holder_only, now=now)
    if p['would_refuse']:
        print(f"[hand-send] REFUSED for {user.get('email')}: "
              f"{'; '.join(p['refusals'])}")
        return {'status': 'refused', 'reason': '; '.join(p['refusals']), **p}

    hold = hand_hold(user, subject, html, text=text, repeat=repeat, now=now)
    if send is None:
        from web_server import _send_held_digest_snapshot as send
    try:
        sent, errors = send(hold, p['recipients'])
    except Exception as e:  # noqa: BLE001
        sent, errors = [], [{'to': '*', 'error': str(e)}]

    holder = str(user.get('email') or '').strip().lower()
    primary_delivered = holder in {str(s).strip().lower() for s in sent}
    if not primary_delivered:
        job_id = _close_job(
            db, user['id'], 'failed',
            f'hand letter: send failed for every recipient: {errors}')
        print(f"[hand-send] FAILED for {user.get('email')}: {errors}")
        return {'status': 'failed', 'job_id': job_id, 'sent_to': sent,
                'errors': errors, **p}

    history_id, history_err = None, None
    for _ in range(_HISTORY_WRITE_TRIES):
        try:
            history_id = db.log_digest(
                0, 0, html or '', user_id=user['id'],
                digest_state=HAND_SENT_STATE, resend_message_id=None,
                subject=(subject or '').strip() or None)
            if history_id:
                break
        except Exception as e:  # noqa: BLE001
            history_err = e
    if not history_id:
        # The letter is already in her inbox and nothing in the app knows.
        # This is the Carly hole again, so it is loud and it is not a
        # success: the job closes failed with the repair step in it.
        msg = (f'hand letter DELIVERED to {sent} but the digest_history '
               f'write failed ({history_err}); every duplicate guard is '
               f'blind to it -- run /admin/record-letter-sent?user='
               f'{user.get("email")}&sent_at=now&execute=1 NOW')
        job_id = _close_job(db, user['id'], 'failed', msg)
        print(f"[hand-send] {msg}")
        return {'status': SENT_UNRECORDED, 'job_id': job_id,
                'history_id': None, 'sent_to': sent, 'errors': errors,
                'next_step': '/admin/record-letter-sent', **p}

    job_id = _close_job(
        db, user['id'], 'success',
        (f'hand letter: {len(errors)} recipient(s) failed: {errors}'
         if errors else None))
    print(f"[hand-send] SENT for {user.get('email')} to {sent} "
          f"(history {history_id}, job {job_id})")
    return {'status': 'sent', 'job_id': job_id, 'history_id': history_id,
            'sent_to': sent, 'errors': errors, **p}


def parse_sent_at(value, now=None):
    """'2026-09-07T12:28:54Z', '2026-09-07 12:28', an aware ISO string, or
    empty / 'now' (= now; the repair URL a failed hand send prints says
    sent_at=now, so the literal must work). Returns the 'YYYY-MM-DD HH:MM:SS' UTC string sent_at is
    stored in, or None when unreadable. A naive value is read as UTC."""
    if value is None or str(value).strip().lower() in ('', 'now'):
        return _now(now).strftime('%Y-%m-%d %H:%M:%S')
    s = str(value).strip().replace('Z', '+00:00')
    try:
        stamp = datetime.fromisoformat(s)
    except ValueError:
        try:
            stamp = datetime.strptime(s, '%Y-%m-%d %H:%M')
        except ValueError:
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def record_external_letter(db, user, subject, sent_at=None, html='',
                           note='', now=None):
    """A letter that already reached the family outside the app: write the
    digest_history row it should have had, dated when it really went, and
    a closed digest_jobs row, so every same-day guard sees it."""
    stamp = parse_sent_at(sent_at, now=now)
    if stamp is None:
        return {'status': 'error',
                'error': f'sent_at not understood: {sent_at!r} (use ISO, '
                         f'e.g. 2026-09-07T12:28:54Z)'}
    content = (html or '').strip() or (
        f"<!-- letter mailed outside the app; recorded after the fact"
        f"{(': ' + note) if note else ''} -->")
    history_id = db.log_digest(
        0, 0, content, user_id=user['id'],
        digest_state=EXTERNAL_SEND_STATE, resend_message_id=None,
        subject=(subject or '').strip() or None)
    try:
        db.set_digest_history_sent_at(history_id, stamp)
    except Exception as e:  # noqa: BLE001
        print(f"[hand-send] could not backdate history {history_id} to "
              f"{stamp}: {e} (row stays dated now)")
    # The job row is dated when the letter REALLY went, like the history
    # row. has_letter_today falls back to success jobs in the current
    # slot window, so a job stamped 'now' for a letter from the PREVIOUS
    # slot would tell catch-up, recovery and the freeze that this slot is
    # served when the family has not been mailed today (Bugbot, PR #352).
    job_id = None
    try:
        job_id = db.create_digest_job(user['id'], trigger_source='admin')
        db.complete_digest_job(
            job_id, status='success',
            error=f'recorded a letter mailed outside the app at {stamp} UTC'
                  f'{(": " + note) if note else ""}')
        db.backdate_digest_job(job_id, stamp)
    except Exception as e:  # noqa: BLE001
        print(f"[hand-send] job row for external record failed "
              f"(non-fatal): {e}")
    print(f"[hand-send] RECORDED external letter for {user.get('email')} "
          f"at {stamp} UTC (history {history_id}, job {job_id})")
    return {'status': 'recorded', 'history_id': history_id, 'job_id': job_id,
            'sent_at_utc': stamp, 'user': user.get('email'),
            'subject': subject}
