"""Founder-only live coordinator for the DailyNest letter ledger.

The ledger engine owns facts. The Digest 2.0 writer owns interpretation of
new evidence. The one-brain renderer owns presentation. This module only
coordinates those three pieces and never sends mail.

Default off. Founder only. The environment account list may narrow and can
never widen the built-in scope.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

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


def _single_send_slot(user):
    """Advance snapshots are one-per-day until transport is per-slot."""
    if not isinstance(user, dict):
        return True
    raw = str(user.get('digest_time') or '07:00')
    return len([part for part in raw.split(',') if part.strip()]) == 1


def enabled_for(user_email, user=None, db=None, strict=False):
    if (not _truthy(os.environ.get('LETTER_LEDGER_LIVE_ENABLED'))
            or _email(user_email) not in scope()):
        return False
    try:
        import oneshot_digest
        if not oneshot_digest.one_brain_two_layer_enabled_for(user_email):
            return False
        return _single_send_slot(user)
    except Exception as err:
        if strict:
            raise RuntimeError(
                'live letter ledger eligibility is unreadable') from err
        return False


def is_advance_build_job(db, job_id):
    """True only for the job that writes and parks before the send slot."""
    if not db or not job_id:
        return False
    job = db.get_digest_job(job_id) or {}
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
    """Read durable live memory without treating corruption as day one.

    The ledger is an `app_state` row (an old file is carried across once by
    `engine.read_state_text`). A value that is stored but cannot be read is
    an error, never a blank ledger; a database that cannot be read raises
    too."""
    raw = engine.read_state_text(path, user_email)
    if raw is None:
        return engine.blank_state(user_email)
    try:
        state = json.loads(raw)
    except (TypeError, ValueError) as err:
        raise RuntimeError('live ledger state is unreadable') from err
    if not isinstance(state, dict) or not isinstance(state.get('rows'), dict):
        raise RuntimeError('live ledger state is unreadable')
    state = engine._copy_state(state)
    state['email'] = _email(user_email)
    return state


class LedgerBusyError(RuntimeError):
    """Another process owns this family's writer lock."""


class ActionQueueLockTimeout(RuntimeError):
    """The parent action queue lease stayed with another holder."""


# A build is minutes of Gmail and model calls; the lease only matters when a
# holder died without releasing it, and is refreshed at the build's natural
# checkpoints so a slow honest build never loses it.
BUILD_LOCK_TTL_SECONDS = 3600
# The queue lock guards a read-modify-write of one small JSON row: a few
# database round trips, no network.
QUEUE_LOCK_TTL_SECONDS = 60
QUEUE_LOCK_WAIT_SECONDS = 15
QUEUE_LOCK_POLL_SECONDS = 0.05


def parent_action_path(user_email, path=None):
    """The parent action queue's NAME (the ledger's name plus `.actions`);
    `_queue_key` turns it into the `app_state` row that holds the queue."""
    return (path or state_path(user_email)) + '.actions'


def _queue_key(path):
    return engine.path_key(path, 'ledger_actions')


@contextlib.contextmanager
def _action_queue_lock(path):
    """Take the queue's database lease, waiting a bounded time for another
    holder. Raises ActionQueueLockTimeout if it never frees up; a database
    error propagates (running the read-modify-write unguarded would lose
    clicks)."""
    import app_state
    key = 'lock:' + _queue_key(path)
    owner = uuid.uuid4().hex
    deadline = time.monotonic() + QUEUE_LOCK_WAIT_SECONDS
    while not app_state.acquire_lease(key, owner, QUEUE_LOCK_TTL_SECONDS):
        if time.monotonic() >= deadline:
            raise ActionQueueLockTimeout(
                'parent action queue held by another caller for over '
                f'{QUEUE_LOCK_WAIT_SECONDS}s')
        time.sleep(QUEUE_LOCK_POLL_SECONDS)
    try:
        yield
    finally:
        try:
            app_state.release_lease(key, owner)
        except Exception as err:  # noqa: BLE001 - it expires on its own
            print(f'[letter-ledger] could not release the action queue '
                  f'lease (it expires in {QUEUE_LOCK_TTL_SECONDS}s): {err}')


def _legacy_read_parent_actions(path):
    """The old `.actions` JSON-lines file, read once to carry it across."""
    out = []
    try:
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if isinstance(item, dict) and item.get('id'):
                    out.append(item)
    except OSError:
        pass
    return out


def _read_parent_actions(path):
    """The queued actions in click order. Call under `_action_queue_lock`."""
    import app_state
    raw = app_state.get(_queue_key(path))
    if raw is None:
        marker = engine.path_key(path, 'ledger_actions_migrated')
        if app_state.get(marker) is None:
            legacy = _legacy_read_parent_actions(path)
            if legacy:
                app_state.set(_queue_key(path),
                              json.dumps(legacy, sort_keys=True))
            app_state.set(marker, '1')
            return legacy
        return []
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        items = []
    return [item for item in items
            if isinstance(item, dict) and item.get('id')]


def _write_parent_actions(path, items):
    import app_state
    app_state.set(_queue_key(path), json.dumps(items, sort_keys=True))


def _queue_parent_action(user_email, row_id, action, day, path):
    queue_path = parent_action_path(user_email, path=path)
    item = {
        'id': uuid.uuid4().hex,
        'row_id': str(row_id or ''),
        'action': str(action or ''),
        'day': str(day or '')[:10],
        'queued_at': datetime.now(timezone.utc).isoformat(),
    }
    with _action_queue_lock(queue_path):
        items = _read_parent_actions(queue_path)
        items.append(item)
        _write_parent_actions(queue_path, items)
    return item


def _ack_parent_actions(user_email, action_ids, path):
    ids = {str(value) for value in action_ids or [] if value}
    if not ids:
        return
    queue_path = parent_action_path(user_email, path=path)
    with _action_queue_lock(queue_path):
        keep = [item for item in _read_parent_actions(queue_path)
                if str(item.get('id')) not in ids]
        _write_parent_actions(queue_path, keep)


def _apply_parent_action_to_state(state, row_id, action, day):
    row = (state.get('rows') or {}).get(str(row_id or ''))
    if not row:
        return {'ok': False, 'reason': 'no such ledger row'}
    title = row.get('title') or ''
    already = (
        action == 'dismiss'
        and row.get('status') == 'dismissed'
        and row.get('dismissed_by') == 'parent'
    ) or (
        action == 'undismiss' and row.get('status') == 'open'
    )
    if already:
        return {
            'ok': True, 'title': title,
            'version': int(state.get('version') or 0),
            'changed': False,
        }
    if action == 'dismiss':
        ok = engine.parent_dismiss(state, row_id, day=day)
    elif action == 'undismiss':
        ok = engine.parent_undismiss(state, row_id, day=day)
    else:
        ok = False
    if not ok:
        return {'ok': False, 'reason': 'row cannot be changed'}
    state['version'] = int(state.get('version') or 0) + 1
    state['history'] = (state.get('history') or [])[-30:] + [{
        'day': day, 'mode': f'parent_{action}',
        'row_id': str(row_id), 'version': state['version'],
    }]
    return {
        'ok': True, 'title': title, 'version': state['version'],
        'changed': True,
    }


def _drain_parent_actions(state, user_email, path):
    queue_path = parent_action_path(user_email, path=path)
    with _action_queue_lock(queue_path):
        pending = _read_parent_actions(queue_path)
    processed = []
    for item in pending:
        _apply_parent_action_to_state(
            state, item.get('row_id'), item.get('action'),
            str(item.get('day') or '')[:10])
        processed.append(item.get('id'))
    return processed


def _parent_action(user_email, row_id, action, day=None, path=None):
    """Apply now, or durably queue when the family writer is busy."""
    address = _email(user_email)
    target = path or state_path(address)
    day = str(day or datetime.now(timezone.utc).strftime('%Y-%m-%d'))[:10]
    try:
        with _build_lock(address):
            state = _load_live_state(address, target)
            queued_action_ids = _drain_parent_actions(
                state, address, target)
            result = _apply_parent_action_to_state(
                state, row_id, action, day)
            if queued_action_ids or result.get('changed'):
                engine.save_state(state, address, path=target)
                _ack_parent_actions(address, queued_action_ids, target)
            return result
    except LedgerBusyError:
        item = _queue_parent_action(
            address, row_id, action, day, target)
        return {
            'ok': True, 'title': 'This item', 'changed': False,
            'queued': True, 'action_id': item['id'],
        }


def dismiss_row(user_email, row_id, day=None, path=None):
    return _parent_action(
        user_email, row_id, 'dismiss', day=day, path=path)


def undismiss_row(user_email, row_id, day=None, path=None):
    return _parent_action(
        user_email, row_id, 'undismiss', day=day, path=path)


class _BuildLease:
    """What `_build_lock` yields. `.refresh()` pushes the lease's expiry out
    again; call it at a build's natural checkpoints."""

    def __init__(self, key, owner):
        self.key = key
        self.owner = owner

    def refresh(self):
        import app_state
        try:
            if not app_state.acquire_lease(
                    self.key, self.owner, BUILD_LOCK_TTL_SECONDS):
                print('[letter-ledger] build lease was taken over')
        except Exception as err:  # noqa: BLE001 - the build is already past
            print(f'[letter-ledger] could not refresh the build lease: {err}')


@contextlib.contextmanager
def _build_lock(user_email):
    """One live writer per family across processes and boxes: a database
    lease, taken without waiting. Raises LedgerBusyError when another holder
    has it; a database error propagates (never an unguarded build)."""
    import app_state
    key = 'lock:ledger_build:' + _local(user_email)
    owner = uuid.uuid4().hex
    if not app_state.acquire_lease(key, owner, BUILD_LOCK_TTL_SECONDS):
        raise LedgerBusyError('another letter ledger build is running')
    try:
        yield _BuildLease(key, owner)
    finally:
        try:
            app_state.release_lease(key, owner)
        except Exception as err:  # noqa: BLE001 - it expires on its own
            print(f'[letter-ledger] could not release the build lease '
                  f'(it expires in {BUILD_LOCK_TTL_SECONDS}s): {err}')


def _default_fetch(user_id, days, user_email=''):
    import oneshot_digest
    return oneshot_digest._fetch_window_emails(
        user_id, days,
        exclude_email=lambda item: not engine.is_primary(item, user_email))


def _default_initial_fetch(user_id, day):
    import oneshot_digest
    return oneshot_digest.gather_may1_emails(user_id, as_of=day)


def _incremental_fetch_days(state, day, minimum=7):
    """Cover every day since the last saved build, plus one-day overlap.
    One rule for shadow and live (measurement-parity)."""
    return engine.incremental_fetch_days(state, day, minimum=minimum)


def _scheduled_letter_day(db, user_id, now=None):
    """Local calendar day served by the next scheduled send slot."""
    import digest_recovery
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    user = db.get_user(user_id) or {}
    slot = digest_recovery.scheduled_send_local(user, now)
    if slot <= now.astimezone(slot.tzinfo):
        slot = digest_recovery.next_day_slot_local(user, slot)
    return slot.strftime('%Y-%m-%d')


def _default_seed(db, user_id, emails, day, days, base_url, may1_first=True):
    import oneshot_digest
    parsed = oneshot_digest.run_oneshot_digest(
        db, user_id, days=days, emails=emails, persist=False,
        base_url=base_url, caller_prefix='letter_ledger.live.seed',
        as_of=day, may1_first=bool(may1_first), remember_override='')
    if not parsed.get('error') and not parsed.get('_one_brain_two_layer'):
        return {'error': (
            'live letter ledger requires the Digest 2.0 one-brain writer')}
    return parsed


def _calendar_split(emails, children, strict=False):
    calendar_mail, model_mail = [], []
    try:
        import calendar_alert
        for item in emails:
            if calendar_alert.is_kid_calendar_notice(item, children):
                calendar_mail.append(item)
            else:
                model_mail.append(item)
    except Exception as err:
        if strict:
            raise RuntimeError(
                'kid calendar source classification is unavailable') from err
        return [], list(emails)
    return calendar_mail, model_mail


def _refresh_published_sources(db, user_id, day, children=None):
    """Refresh mapped sources and try to replace partial calendars.

    A calendar with rows but no source URL is not complete evidence. Search
    the family's already-captured school mail for a real calendar link rather
    than treating the partial row set as coverage.
    """
    import school_calendar

    result = school_calendar.refresh_for_user(
        db, user_id, as_of=day) or {}
    if int(result.get('errors') or 0):
        raise RuntimeError('published source refresh failed')
    try:
        mapped = db.list_school_calendars_for_user(user_id) or []
    except Exception as err:
        raise RuntimeError('published source inventory failed') from err
    complete_keys = {
        school_calendar.school_key(
            row.get('school_key') or row.get('school_name'))
        for row in mapped
        if (row.get('feed_url') or '').strip()
        and (row.get('status') or '') == 'active'
    }
    attempted = set()
    for child in children or []:
        school = str((child or {}).get('school') or '').strip()
        key = school_calendar.school_key(school)
        if not school or not key or key in complete_keys or key in attempted:
            continue
        attempted.add(key)
        discovered = school_calendar.discover_school(
            db, school, user_id=user_id, execute=True, as_of=day)
        if discovered.get('stored'):
            complete_keys.add(key)
    result['discovery_attempted'] = len(attempted)
    result['complete_schools'] = len(complete_keys)
    return result


def _applied_direct_source_count(ops, log, evidence):
    """Count accepted direct-source decisions, not unrelated mail ops."""
    total = 0
    for op, result in zip(ops or [], log or []):
        if (result or {}).get('verdict') != 'applied':
            continue
        try:
            index = int((op or {}).get('email'))
        except (TypeError, ValueError):
            continue
        if not 1 <= index <= len(evidence or []):
            continue
        source = (evidence or [])[index - 1]
        if isinstance(source, dict) and source.get('_ledger_direct_source'):
            total += 1
    return total


def build_letter(db, user_id, user_email, day=None, emails=None,
                 children=None, fetch_emails=None, full_brief=None,
                 request_ops_fn=None, client=None, model=None, days=7,
                 base_url='https://dailynest.io', path=None, now=None):
    """Advance one family's durable facts and return the complete due set.

    The first successful build calls the full one-brain writer once. Every
    later build offers only unread primary evidence and incomplete rows to the
    ops writer. Source or model failures return an error and do not replace the
    saved state. This function never renders and never sends.
    """
    user_email = _email(user_email)
    day = str(day or _scheduled_letter_day(db, user_id, now=now))[:10]
    user = db.get_user(user_id) if db and user_id else None
    if not enabled_for(user_email, user=user, db=db):
        return {'error': 'live letter ledger flag off or account out of scope'}

    target = path or state_path(user_email)
    try:
        with _build_lock(user_email) as lease:
            state = _load_live_state(user_email, target)
            first = not state.get('initialized_at')
            engine.advance_and_age_rows(state, day)
            engine.demote_own_letter_evidence(state, day)

            store = engine.store_rows(db, user_id, day) if first else []
            opening = (engine.opening_plan(db, user_id, day, store=store)
                       if first else '')
            if emails is None:
                if fetch_emails is not None:
                    fetch = fetch_emails
                elif first and opening == 'may1':
                    fetch = lambda: _default_initial_fetch(user_id, day)
                elif first:
                    fetch = lambda: _default_fetch(
                        user_id, engine.OPENING_WINDOW_DAYS,
                        user_email=user_email)
                else:
                    fetch = lambda: _default_fetch(
                        user_id, _incremental_fetch_days(state, day, days),
                        user_email=user_email)
                emails = fetch()
            lease.refresh()
            emails = list(emails or [])
            if children is None:
                children = engine._children(db, user_id)
            _refresh_published_sources(
                db, user_id, day, children=children)
            lease.refresh()
            school_candidates = engine.published_school_candidates(
                db, user_id, day, strict=True)
            source_mail = engine.source_evidence_emails(
                state, school_candidates, day)
            # A kid calendar notice is itself a direct fact source, even
            # though the provider generated the notification. Separate it
            # before excluding mailbox-summary roundups, then keep those
            # roundups away from both the seed writer and the unread cursor.
            direct_calendar, mailbox_mail = _calendar_split(
                emails, children, strict=True)
            emails = direct_calendar + [
                item for item in mailbox_mail
                if engine.is_primary(item, user_email, strict=True)
            ]
            emails = engine._stamp_calendar_facts(emails, day)
            fresh = engine.new_mail(emails, state)

            calendar_mail, model_mail = _calendar_split(
                fresh, children, strict=True)
            model_mail = engine.require_evidence_decisions(
                model_mail + source_mail)

            mode = 'quiet'
            op_log = []
            ops = []
            if first:
                if full_brief is None:
                    parsed = _default_seed(
                        db, user_id, model_mail, day,
                        days if opening == 'may1' else engine.OPENING_WINDOW_DAYS,
                        base_url, may1_first=(opening == 'may1'))
                else:
                    parsed = full_brief() or {}
                lease.refresh()
                if parsed.get('error'):
                    return {'error': str(parsed.get('error'))}
                engine.validate_seed_evidence_coverage(
                    parsed, model_mail)
                engine.validate_seed_direct_source_coverage(
                    parsed, model_mail)
                engine.validate_seed_row_evidence(
                    parsed, model_mail)
                state, _seeded = engine.seed_from_parsed(
                    state, parsed, model_mail, day, children=children)
                state, _from_store = engine.seed_from_store(
                    state, db, user_id, day, children=children, rows=store)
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
                    lease.refresh()
                    ops = engine.validate_ops_structure(ops)
                    engine.validate_evidence_coverage(ops, model_mail)
                    engine.validate_direct_source_coverage(ops, model_mail)
                    state, op_log = engine.apply_ops(
                        state, ops, model_mail, day,
                        self_email=user_email, children=children)
                    engine.validate_direct_source_application(
                        ops, op_log, model_mail)
                    engine.validate_evidence_application(
                        ops, op_log, model_mail)
                    mentioned_repairs = {
                        str((op or {}).get('id') or '')
                        for op in ops or []
                        if (op or {}).get('op') in (
                            'repair', 'update', 'no_repair')
                    }
                    for row_id in set(offered) & mentioned_repairs:
                        if row_id in state.get('rows', {}):
                            state['rows'][row_id]['repair_tried'] = day
                    mode = 'ops'

            lease.refresh()
            state, calendar_added, calendar_consumed = (
                engine.inject_calendar_alert_rows(
                    state, calendar_mail, children, day,
                    return_consumed=True))
            engine._mark_read(state, calendar_consumed)
            source_applied = _applied_direct_source_count(
                ops, op_log, model_mail)
            if mode == 'quiet' and (calendar_added or source_applied):
                mode = 'source'

            # Age after seeding and admission, so a row that arrived already
            # past its date does not escape the rule (same as the shadow).
            engine.advance_and_age_rows(state, day)
            state, floor_log = engine.apply_render_floors(
                state, day, children=children)

            state['initialized_at'] = state.get('initialized_at') or day
            state['version'] = int(state.get('version') or 0) + 1
            state['history'] = (state.get('history') or [])[-30:] + [{
                'day': day, 'mode': mode,
                'new_mail': len(fresh),
                'rows': len(engine.open_entries(state)),
                'ops_applied': sum(
                    1 for item in op_log if item.get('verdict') == 'applied'),
                'source_rows_added': len(calendar_added) + source_applied,
                'floor_hidden': len(floor_log),
                'version': state['version'],
            }]
            queued_action_ids = _drain_parent_actions(
                state, user_email, target)
            engine.save_state(state, user_email, path=target)
            _ack_parent_actions(user_email, queued_action_ids, target)

            parsed = engine.to_parsed(state, email_count=len(emails), day=day)
            parsed['_letter_ledger_live'] = True
            parsed['_letter_ledger_day'] = day
            parsed['_letter_ledger_mode'] = mode
            parsed['_letter_ledger_version'] = state['version']
            seen_ids = [str(value) for value in
                        (state.get('seen_gmail_ids') or []) if value]
            parsed['_letter_ledger_source_cursor'] = {
                'seen_count': len(seen_ids),
                'seen_hash': hashlib.sha256(
                    '\n'.join(seen_ids).encode('utf-8')).hexdigest()[:20],
            }
            parsed['_letter_ledger_op_log'] = op_log
            parsed['_letter_ledger_floor_log'] = floor_log
            parsed['_letter_ledger_sources_checked'] = [
                'primary_gmail', 'published_school_calendars']
            if not parsed['_letter_ledger_due_ids']:
                parsed['_empty_proven'] = True
                parsed['_empty_explanation'] = EMPTY_EXPLANATION
            return parsed
    except Exception as err:
        return {'error': f'{type(err).__name__}: {err}'}
