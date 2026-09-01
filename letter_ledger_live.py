"""Founder-only live coordinator for the DailyNest letter ledger.

The ledger engine owns facts. The Digest 2.0 writer owns interpretation of
new evidence. The one-brain renderer owns presentation. This module only
coordinates those three pieces and never sends mail.

Default off. Founder only. The environment account list may narrow and can
never widen the built-in scope.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
from datetime import datetime

import letter_ledger_engine as engine


FOUNDER_SCOPE = frozenset({'alixgrosbard@gmail.com'})
EMPTY_EXPLANATION = (
    'We checked your available family sources. No current kid updates are '
    'ready to show yet.'
)


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _email(value):
    return str(value or '').strip().lower()


def scope():
    raw = (os.environ.get('LETTER_LEDGER_LIVE_ACCOUNTS') or '').strip()
    if not raw:
        return FOUNDER_SCOPE
    asked = {_email(part) for part in raw.split(',') if part.strip()}
    return frozenset(address for address in FOUNDER_SCOPE if address in asked)


def enabled_for(user_email):
    return (_truthy(os.environ.get('LETTER_LEDGER_LIVE_ENABLED'))
            and _email(user_email) in scope())


def is_advance_build_job(db, job_id):
    """True only for the job that writes and parks before the send slot."""
    if not db or not job_id:
        return False
    try:
        job = db.get_digest_job(job_id) or {}
    except Exception:
        return False
    return str(job.get('trigger_source') or '').strip() == 'freeze_build'


def live_dir():
    return os.path.join(engine.ledger_dir(), 'live')


def _local(user_email):
    address = _email(user_email)
    local = address.split('@', 1)[0] or 'user'
    safe = re.sub(r'[^a-z0-9._-]+', '', local)[:32] or 'user'
    digest = hashlib.sha256(address.encode('utf-8')).hexdigest()[:12]
    return safe + '-' + digest


def state_path(user_email):
    return os.path.join(live_dir(), _local(user_email) + '.json')


def _load_live_state(user_email, path):
    """Read durable live memory without treating corruption as day one."""
    if not os.path.exists(path):
        return engine.blank_state(user_email)
    try:
        with open(path, encoding='utf-8') as handle:
            state = json.load(handle)
    except (OSError, ValueError, TypeError) as err:
        raise RuntimeError('live ledger state is unreadable') from err
    if not isinstance(state, dict) or not isinstance(state.get('rows'), dict):
        raise RuntimeError('live ledger state is unreadable')
    state = engine._copy_state(state)
    state['email'] = _email(user_email)
    return state


@contextlib.contextmanager
def _build_lock(user_email):
    """One live writer per family across gunicorn processes."""
    os.makedirs(live_dir(), exist_ok=True)
    path = os.path.join(live_dir(), _local(user_email) + '.lock')
    handle = open(path, 'a+', encoding='utf-8')
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as err:
            raise RuntimeError('another letter ledger build is running') from err
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def _default_fetch(user_id, days, user_email=''):
    import oneshot_digest
    return oneshot_digest._fetch_window_emails(
        user_id, days,
        exclude_email=lambda item: not engine.is_primary(item, user_email))


def _default_initial_fetch(user_id, day):
    import oneshot_digest
    return oneshot_digest.gather_may1_emails(user_id, as_of=day)


def _incremental_fetch_days(state, day, minimum=7):
    """Cover every day since the last saved build, plus one-day overlap."""
    prior = ''
    for item in reversed(list((state or {}).get('history') or [])):
        if isinstance(item, dict) and item.get('day'):
            prior = str(item['day'])[:10]
            break
    prior = prior or str((state or {}).get('initialized_at') or '')[:10]
    try:
        then = datetime.strptime(prior, '%Y-%m-%d').date()
        now = datetime.strptime(str(day)[:10], '%Y-%m-%d').date()
        needed = (now - then).days + 2
    except (TypeError, ValueError):
        needed = 0
    return max(1, min(120, max(int(minimum or 7), needed)))


def _default_seed(db, user_id, emails, day, days, base_url):
    import oneshot_digest
    parsed = oneshot_digest.run_oneshot_digest(
        db, user_id, days=days, emails=emails, persist=False,
        base_url=base_url, caller_prefix='letter_ledger.live.seed',
        as_of=day, may1_first=True)
    if not parsed.get('error') and not parsed.get('_one_brain_two_layer'):
        return {'error': (
            'live letter ledger requires the Digest 2.0 one-brain writer')}
    return parsed


def _calendar_split(emails, children):
    calendar_mail, model_mail = [], []
    try:
        import calendar_alert
        for item in emails:
            if calendar_alert.is_kid_calendar_alert(item, children):
                calendar_mail.append(item)
            else:
                model_mail.append(item)
    except Exception:
        return [], list(emails)
    return calendar_mail, model_mail


def build_letter(db, user_id, user_email, day=None, emails=None,
                 children=None, fetch_emails=None, full_brief=None,
                 request_ops_fn=None, client=None, model=None, days=7,
                 base_url='https://dailynest.io', path=None):
    """Advance one family's durable facts and return the complete due set.

    The first successful build calls the full one-brain writer once. Every
    later build offers only unread primary evidence and incomplete rows to the
    ops writer. Source or model failures return an error and do not replace the
    saved state. This function never renders and never sends.
    """
    user_email = _email(user_email)
    day = str(day or datetime.now().strftime('%Y-%m-%d'))[:10]
    if not enabled_for(user_email):
        return {'error': 'live letter ledger flag off or account out of scope'}

    target = path or state_path(user_email)
    try:
        with _build_lock(user_email):
            state = _load_live_state(user_email, target)
            first = not state.get('initialized_at')
            engine.advance_and_age_rows(state, day)

            if emails is None:
                if fetch_emails is not None:
                    fetch = fetch_emails
                elif first:
                    fetch = lambda: _default_initial_fetch(user_id, day)
                else:
                    fetch = lambda: _default_fetch(
                        user_id, _incremental_fetch_days(state, day, days),
                        user_email=user_email)
                emails = fetch()
            emails = list(emails or [])
            # Machine-made mailbox roundups never become evidence. Filter them
            # before both the seed writer and the unread cursor, so they cannot
            # consume the writer window or be remembered as a source.
            emails = [
                item for item in emails
                if engine.is_primary(item, user_email)
            ]
            emails = engine._stamp_calendar_facts(emails, day)
            fresh = engine.new_mail(emails, state)

            if children is None:
                children = engine._children(db, user_id)
            calendar_mail, model_mail = _calendar_split(fresh, children)

            mode = 'quiet'
            op_log = []
            if first:
                if full_brief is None:
                    parsed = _default_seed(
                        db, user_id, model_mail, day, days, base_url)
                else:
                    parsed = full_brief() or {}
                if parsed.get('error'):
                    return {'error': str(parsed.get('error'))}
                state, _seeded = engine.seed_from_parsed(
                    state, parsed, model_mail, day, children=children)
                mode = 'seed'
            else:
                engine.scrub_unsure_kids(state, children)
                offered = [
                    row['id'] for row in engine.repairable_rows(
                        engine.open_entries(state))
                ]
                if engine.has_work(state, model_mail):
                    ask = request_ops_fn or engine.request_ops
                    ops, _meta = ask(
                        children, engine.open_entries(state), model_mail, day,
                        client=client, model=model, user_id=user_id,
                        parent_first=engine._first_name(db, user_id))
                    state, op_log = engine.apply_ops(
                        state, ops, model_mail, day,
                        self_email=user_email, children=children)
                    for row_id in offered:
                        if row_id in state.get('rows', {}):
                            state['rows'][row_id]['repair_tried'] = day
                    mode = 'ops'

            state, calendar_added = engine.inject_calendar_alert_rows(
                state, calendar_mail, children, day)
            engine._mark_read(state, calendar_mail)
            state, school_added = engine.inject_published_school_rows(
                state, db, user_id, day, children=children, strict=True)
            if mode == 'quiet' and (calendar_added or school_added):
                mode = 'source'

            state['initialized_at'] = state.get('initialized_at') or day
            state['version'] = int(state.get('version') or 0) + 1
            state['history'] = (state.get('history') or [])[-30:] + [{
                'day': day, 'mode': mode,
                'new_mail': len(fresh),
                'rows': len(engine.open_entries(state)),
                'ops_applied': sum(
                    1 for item in op_log if item.get('verdict') == 'applied'),
                'source_rows_added': len(calendar_added) + len(school_added),
                'version': state['version'],
            }]
            engine.save_state(state, user_email, path=target)

            parsed = engine.to_parsed(state, email_count=len(emails))
            parsed['_letter_ledger_live'] = True
            parsed['_letter_ledger_mode'] = mode
            parsed['_letter_ledger_version'] = state['version']
            parsed['_letter_ledger_op_log'] = op_log
            parsed['_letter_ledger_sources_checked'] = [
                'primary_gmail', 'published_school_calendars']
            if not parsed['_letter_ledger_due_ids']:
                parsed['_empty_proven'] = True
                parsed['_empty_explanation'] = EMPTY_EXPLANATION
            return parsed
    except Exception as err:
        return {'error': f'{type(err).__name__}: {err}'}
