"""Wake a Cursor agent when the same bug kills more than one letter.

Saturday 2026-09-12: founder alerts started around 4am ET, the same
See-email check threw every 7am letter away, and nobody started a fix
before the wave. This module records each non-transient fail-closed,
and on the second family with the same error it starts a Cursor cloud
agent (or a Cursor automation webhook) once per Eastern day.

It never mails a parent. It never names a parent in the agent prompt.
A missing key logs and still emails the founder twice, then goes quiet
so she is not woken thirty times.

LETTER_OUTAGE_PAGER_ENABLED is a kill switch (unset = ON). Needs
CURSOR_API_KEY, or CURSOR_OUTAGE_WEBHOOK_URL plus
CURSOR_OUTAGE_WEBHOOK_KEY. Saving those in Render restarts the box —
do that outside a send window.

SUNSET: keep the kill switch. Retire the Cursor API branch only if a
standing automation owns the wake-up.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import send_window

ET = ZoneInfo('America/New_York')
CLUSTER_MIN = 2
REPO_URL = 'https://github.com/alixgrosbard/dailynest'
CURSOR_AGENTS_URL = 'https://api.cursor.com/v1/agents'
AGENT_NAME = 'Morning letters cannot go out'

_ONISH = frozenset({'1', 'true', 'yes', 'on'})
_OFFISH = frozenset({'0', 'false', 'no', 'off'})
_EMAIL_RE = re.compile(r'[\w.+-]+@[\w.-]+\.\w+', re.I)
_UUID_RE = re.compile(
    r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b',
    re.I)


def pager_enabled():
    """LETTER_OUTAGE_PAGER_ENABLED — kill switch, unset = ON."""
    raw = (os.environ.get('LETTER_OUTAGE_PAGER_ENABLED') or '').strip().lower()
    if raw in _OFFISH:
        return False
    return True


def _cursor_api_key():
    return (os.environ.get('CURSOR_API_KEY') or '').strip()


def _webhook_url():
    return (os.environ.get('CURSOR_OUTAGE_WEBHOOK_URL') or '').strip()


def _webhook_key():
    return (os.environ.get('CURSOR_OUTAGE_WEBHOOK_KEY') or '').strip()


def can_start_agent():
    if _cursor_api_key():
        return True
    return bool(_webhook_url() and _webhook_key())


def is_shadow_subject(subject):
    text = str(subject or '').lower()
    return 'shadow failed' in text or '2.0 shadow' in text


def error_signature(body):
    """Stable key for 'the same bug', with people and ids stripped."""
    text = str(body or '')
    text = _EMAIL_RE.sub('<email>', text)
    text = _UUID_RE.sub('<id>', text)
    text = re.sub(r'\s+', ' ', text).strip().lower()
    return text[:180]


def _family_key(subject):
    match = _EMAIL_RE.search(str(subject or ''))
    raw = match.group(0).lower() if match else str(subject or 'unknown')
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _today_et(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(ET).date().isoformat()


def minutes_until_next_heavy(now=None):
    """Minutes until the next 7am or 7pm ET wave. 0 if we are in one."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if now.hour in send_window.heavy_hours_utc():
        return 0
    best = None
    for hour in send_window.heavy_hours_utc():
        candidate = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        delta = int((candidate - now).total_seconds() // 60)
        if best is None or delta < best:
            best = delta
    return best if best is not None else 0


def state_path():
    raw = (os.environ.get('DATABASE_PATH') or '').strip()
    if raw:
        return os.path.join(os.path.dirname(os.path.abspath(raw)),
                            'letter_outage_pager.json')
    return os.path.join(tempfile.gettempdir(), 'letter_outage_pager.json')


def _empty_state(day):
    return {'day': day, 'sigs': {}}


def _load_state(path, day):
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get('day') == day:
            data.setdefault('sigs', {})
            return data
    except (OSError, ValueError, TypeError):
        pass
    return _empty_state(day)


def _dump_state(path, data):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write('\n')
    os.replace(tmp, path)


def _with_lock(path):
    """Exclusive file lock. Linux production; tests on the same box."""
    import fcntl
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    lock_path = path + '.lock'
    handle = open(lock_path, 'a+')
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def _agent_prompt(signature, families, now=None):
    minutes = minutes_until_next_heavy(now)
    if minutes == 0:
        wave = 'A send wave is happening right now.'
    elif minutes < 60:
        wave = f'The next heavy send wave starts in {minutes} minutes.'
    else:
        hours = minutes // 60
        wave = f'The next heavy send wave starts in about {hours} hour{"s" if hours != 1 else ""}.'
    return (
        "Morning letters cannot go out. The same code bug just blocked "
        f"{families} families. {wave}\n\n"
        "This is the Saturday 2026-09-12 class: a check threw the whole "
        "letter away. Founder 2026-09-12: an agent should fix this on its "
        "own in time for the 7am ET sends.\n\n"
        "Do this:\n"
        "1. Read Render logs and /admin/digest-jobs for the shared error. "
        "Grade nothing from plain text.\n"
        "2. If the failure is a non-load-bearing check (See-email, a "
        "citation bind, a uniqueness raise on a link), keep the letter. "
        "Do not loosen a check that protects a real kid fact.\n"
        "3. Open a pull request. Tests required.\n"
        "4. You may merge and ship ONLY this letter-killing class, and "
        "ONLY when https://dailynest.io/deploy-safety says safe_to_restart "
        "and you are outside 11:00-12:00 and 23:00-00:00 UTC. A flag save "
        "deploys the main tip — do not flip flags as a hotfix.\n"
        "5. Never mail a parent. Never call Resend for a briefing. Never "
        "write customer names into git or Notion.\n\n"
        f"Error signature (ids stripped):\n{signature}\n"
    )


def _start_cursor_agent(prompt):
    key = _cursor_api_key()
    if not key:
        return None
    resp = requests.post(
        CURSOR_AGENTS_URL,
        headers={
            'Authorization': f'Bearer {key}',
            'Content-Type': 'application/json',
        },
        json={
            'prompt': {'text': prompt},
            'name': AGENT_NAME,
            'repos': [{'url': REPO_URL, 'startingRef': 'main'}],
            'autoCreatePR': True,
        },
        timeout=8,
    )
    resp.raise_for_status()
    data = resp.json() if resp.content else {}
    agent = data.get('agent') or {}
    return agent.get('url') or (
        f"https://cursor.com/agents/{agent['id']}" if agent.get('id') else None)


def _start_webhook(prompt):
    url = _webhook_url()
    key = _webhook_key()
    if not (url and key):
        return None
    resp = requests.post(
        url,
        headers={
            'Authorization': f'Bearer {key}',
            'Content-Type': 'application/json',
        },
        json={'text': prompt, 'name': AGENT_NAME},
        timeout=8,
    )
    resp.raise_for_status()
    try:
        data = resp.json()
    except ValueError:
        return url
    if isinstance(data, dict):
        return data.get('url') or data.get('agent_url') or url
    return url


def start_agent(signature, families, now=None):
    """Start one Cursor agent. Returns a url or None. Never raises."""
    if not pager_enabled() or not can_start_agent():
        return None
    prompt = _agent_prompt(signature, families, now=now)
    try:
        if _cursor_api_key():
            return _start_cursor_agent(prompt)
        return _start_webhook(prompt)
    except Exception as exc:
        print(f'[letter-outage] agent start failed: {exc}')
        return None


def note_failclosed(subject, body, now=None):
    """Record one fail-closed and decide email / agent.

    Returns a dict:
      email: send a founder email
      copy: 'action' (she must look) or 'agent' (one is running)
      families: distinct families on this signature today
      paged: True after a successful start
      agent_url: Cursor url when we have one
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if is_shadow_subject(subject):
        return {
            'email': True,
            'copy': 'action',
            'families': 1,
            'paged': False,
            'agent_url': None,
        }

    signature = error_signature(body)
    if not signature:
        return {
            'email': True,
            'copy': 'action',
            'families': 1,
            'paged': False,
            'agent_url': None,
        }

    day = _today_et(now)
    family = _family_key(subject)
    path = state_path()
    lock = _with_lock(path)
    try:
        state = _load_state(path, day)
        row = state['sigs'].setdefault(signature, {
            'families': [],
            'alerted': 0,
            'paged': False,
            'agent_url': None,
        })
        is_new_family = family not in row['families']
        if is_new_family:
            row['families'].append(family)
        families = len(row['families'])
        already_paged = bool(row.get('paged'))
        alerted = int(row.get('alerted') or 0)

        if already_paged:
            _dump_state(path, state)
            return {
                'email': False,
                'copy': 'agent',
                'families': families,
                'paged': True,
                'agent_url': row.get('agent_url'),
            }

        if families < CLUSTER_MIN:
            if not is_new_family:
                _dump_state(path, state)
                return {
                    'email': False,
                    'copy': 'action',
                    'families': families,
                    'paged': False,
                    'agent_url': None,
                }
            row['alerted'] = alerted + 1
            _dump_state(path, state)
            return {
                'email': True,
                'copy': 'action',
                'families': families,
                'paged': False,
                'agent_url': None,
            }

        # Second family (or later, if a start failed last time).
        agent_url = None
        if pager_enabled():
            agent_url = start_agent(signature, families, now=now)
        if agent_url:
            row['paged'] = True
            row['agent_url'] = agent_url
            row['alerted'] = alerted + 1
            _dump_state(path, state)
            print(f'[letter-outage] agent started families={families} '
                  f'url={agent_url}')
            return {
                'email': True,
                'copy': 'agent',
                'families': families,
                'paged': True,
                'agent_url': agent_url,
            }

        if alerted >= CLUSTER_MIN:
            _dump_state(path, state)
            print('[letter-outage] same bug, no more founder mail')
            return {
                'email': False,
                'copy': 'action',
                'families': families,
                'paged': False,
                'agent_url': None,
            }

        row['alerted'] = alerted + 1
        _dump_state(path, state)
        return {
            'email': True,
            'copy': 'action',
            'families': families,
            'paged': False,
            'agent_url': None,
        }
    finally:
        try:
            lock.close()
        except Exception:
            pass
