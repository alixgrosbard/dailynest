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


def hand_hold(user, subject, html, text=None, repeat=False, now=None):
    """A hold-shaped dict for web_server._send_held_digest_snapshot, which
    is the one send path for exact bytes. Its idempotency key is built
    from this id, so two hand sends of the same family on the same local
    day collapse at Resend unless `repeat` mints a fresh id."""
    try:
        import digest_recovery
        ymd = _now(now).astimezone(digest_recovery._tz(user)).strftime('%Y-%m-%d')
    except Exception:  # noqa: BLE001
        ymd = _now(now).strftime('%Y-%m-%d')
    hold_id = f"hand/{user['id']}/{ymd}"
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


def send_hand_letter(db, user, subject, html, text=None, repeat=False,
                     holder_only=False, now=None, send=None):
    """Mail finished HTML to the family through the app and record it.

    Returns a dict whose 'status' is 'sent', 'refused' or 'failed'.
    On 'sent' the digest_history row exists before this returns, so a
    build still in flight for this family skips at its own send point
    and the watchdog auto-resolves it instead of retrying it.
    """
    p = plan(db, user, subject, html, repeat=repeat,
             holder_only=holder_only, now=now)
    if p['would_refuse']:
        print(f"[hand-send] REFUSED for {user.get('email')}: "
              f"{'; '.join(p['refusals'])}")
        return {'status': 'refused', 'reason': '; '.join(p['refusals']), **p}

    job_id = db.create_digest_job(user['id'], trigger_source='admin')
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
        try:
            db.complete_digest_job(
                job_id, status='failed',
                error=f'hand letter: send failed for every recipient: {errors}')
        except Exception:  # noqa: BLE001
            pass
        print(f"[hand-send] FAILED for {user.get('email')}: {errors}")
        return {'status': 'failed', 'job_id': job_id, 'sent_to': sent,
                'errors': errors, **p}

    history_id = None
    try:
        history_id = db.log_digest(
            0, 0, html or '', user_id=user['id'],
            digest_state=HAND_SENT_STATE, resend_message_id=None,
            subject=(subject or '').strip() or None)
    except Exception as e:  # noqa: BLE001
        # The letter is already in her inbox; say so loudly rather than
        # pretend it is not. The caller sees history_id=None.
        print(f"[hand-send] history write FAILED after send for "
              f"{user.get('email')}: {e} -- run /admin/record-letter-sent")
    try:
        db.complete_digest_job(
            job_id, status='success',
            error=(f'hand letter: {len(errors)} recipient(s) failed: {errors}'
                   if errors else None))
    except Exception:  # noqa: BLE001
        pass
    print(f"[hand-send] SENT for {user.get('email')} to {sent} "
          f"(history {history_id}, job {job_id})")
    return {'status': 'sent', 'job_id': job_id, 'history_id': history_id,
            'sent_to': sent, 'errors': errors, **p}


def parse_sent_at(value, now=None):
    """'2026-09-07T12:28:54Z', '2026-09-07 12:28', an aware ISO string, or
    empty (= now). Returns the 'YYYY-MM-DD HH:MM:SS' UTC string sent_at is
    stored in, or None when unreadable. A naive value is read as UTC."""
    if value is None or not str(value).strip():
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
    job_id = None
    try:
        job_id = db.create_digest_job(user['id'], trigger_source='admin')
        db.complete_digest_job(
            job_id, status='success',
            error=f'recorded a letter mailed outside the app at {stamp} UTC'
                  f'{(": " + note) if note else ""}')
    except Exception as e:  # noqa: BLE001
        print(f"[hand-send] job row for external record failed "
              f"(non-fatal): {e}")
    print(f"[hand-send] RECORDED external letter for {user.get('email')} "
          f"at {stamp} UTC (history {history_id}, job {job_id})")
    return {'status': 'recorded', 'history_id': history_id, 'job_id': job_id,
            'sent_at_utc': stamp, 'user': user.get('email'),
            'subject': subject}
