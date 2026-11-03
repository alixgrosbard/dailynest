"""Alix confirms every school calendar the nightly web search finds (2026-09-30).

Alix, after the first ChatGPT practice run: "i should definitely confirm
you get the schools right", then "yes but also include the link to the
calendar you found." So the nightly search (school_calendar_search.py)
never saves a calendar on its own any more. Each thing it finds becomes a
PROPOSAL here, and the nightly email carries one signed review link per
proposal:

- a CALENDAR proposal: which family typed which school, the school the
  search found (name, address, website), the calendar link, and every day
  off it read. "Right school" fetches that public link again for each
  named family and saves only what that fetch returns. "Wrong
  school" means that school is not suggested again this school year.
- a PICK proposal, when the search found more than one plausible school:
  she taps the right one (or "None of these"). The next night's search
  starts from her pick and comes back as a calendar proposal.

Proposals live in app_state (one JSON value each, plus an index), keyed
by school and season, so a school is proposed at most once per kind per
school year and a re-run never duplicates one. Nothing here sends mail or
touches a customer row until she taps Right school.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime

BASE_URL = 'https://dailynest.io'

_PREFIX = 'school_calendar_review:'
_INDEX_KEY = 'school_calendar_review_index'

PENDING = 'pending'
APPROVED = 'approved'
REJECTED = 'rejected'
PICKED = 'picked'
USED = 'used'
NOT_NEEDED = 'not_needed'


# ------------------------------------------------------------ signing --

def _secret() -> bytes:
    return os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')


def _sig(pid: str) -> str:
    payload = ('school_calendar_review:%s' % pid).encode('utf-8')
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()[:32]


def review_url(pid: str, base_url: str = BASE_URL) -> str:
    """The one link in the founder's email. Signed, no admin key in mail."""
    if not pid:
        return ''
    return '%s/school-calendar/review/%s?t=%s' % (
        (base_url or BASE_URL).rstrip('/'), pid, _sig(pid))


def verify_token(pid: str, token: str) -> bool:
    if not pid or not token:
        return False
    return hmac.compare_digest(_sig(pid), str(token))


# ------------------------------------------------------------ storage --

def proposal_id(school_key: str, kind: str, season: str) -> str:
    raw = '%s|%s|%s' % (school_key or '', kind or '', season or '')
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def _now() -> str:
    return datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S')


def load(pid: str):
    try:
        import app_state
        data = app_state.get_json(_PREFIX + str(pid))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save(proposal: dict) -> None:
    import app_state
    pid = proposal['id']
    app_state.set_json(_PREFIX + pid, proposal)
    index = app_state.get_json(_INDEX_KEY, []) or []
    if pid not in index:
        index.append(pid)
        app_state.set_json(_INDEX_KEY, index[-500:])


def list_all():
    """Every proposal, newest first. Never raises."""
    try:
        import app_state
        ids = app_state.get_json(_INDEX_KEY, []) or []
    except Exception:
        return []
    out = [p for p in (load(pid) for pid in ids) if p]
    out.sort(key=lambda p: p.get('created_at') or '', reverse=True)
    return out


def for_school(school_key: str, season: str):
    """This school's proposals for this school year."""
    return [p for p in list_all()
            if p.get('school_key') == school_key and p.get('season') == season]


def blocking_reason(school_key: str, season: str) -> str:
    """Why tonight's search should leave this school alone, or ''.

    Waiting on Alix (an unanswered proposal) or already answered this
    school year. A pick she made is NOT blocking: the next night starts
    from it (see `chosen_for`)."""
    for p in for_school(school_key, season):
        status = p.get('status')
        if status == PENDING:
            return 'waiting_on_alix'
        if status in (REJECTED, APPROVED):
            return 'answered_by_alix'
    return ''


def chosen_for(school_key: str, season: str):
    """The choice Alix tapped on a pick proposal, not yet searched."""
    for p in for_school(school_key, season):
        if p.get('kind') == 'pick' and p.get('status') == PICKED:
            choice = p.get('chosen')
            if isinstance(choice, dict):
                return p, choice
    return None, None


def mark_used(pid: str) -> None:
    p = load(pid)
    if p:
        p['status'] = USED
        p['used_at'] = _now()
        save(p)


# ---------------------------------------------------------- proposing --

def _discovery_snapshot(discovery: dict) -> dict:
    """Exactly what school_calendar._apply_discovery_candidate reads, so
    an approval applies the dates Alix saw, never a fresh crawl."""
    discovery = discovery or {}
    winner = discovery.get('_candidate') or {}
    return {
        'school': discovery.get('school') or '',
        'domain': discovery.get('domain') or '',
        'school_key': discovery.get('school_key') or '',
        'outcome': discovery.get('outcome') or '',
        '_candidate': {
            'url': winner.get('url') or '',
            'origin': winner.get('origin') or '',
            'dates': list(winner.get('dates') or []),
            'n_structure': winner.get('n_structure') or 0,
        },
    }


def propose_calendar(target: dict, verified: dict, stored: dict,
                     family_emails, season: str, zip_ok: bool = False):
    """Record a found calendar for Alix to confirm. Returns the proposal,
    or None when this school already has one this school year."""
    school_key = target.get('school_key') or ''
    pid = proposal_id(school_key, 'calendar', season)
    existing = load(pid)
    if existing:
        return None
    proposal = {
        'id': pid,
        'kind': 'calendar',
        'status': PENDING,
        'season': season,
        'created_at': _now(),
        'school': target.get('school') or '',
        'school_key': school_key,
        'families': sorted(set(family_emails or ())),
        'grades': list(target.get('grades') or ()),
        'found_name': verified.get('name') or '',
        'street_address': verified.get('street_address') or '',
        'city': verified.get('city') or '',
        'state': verified.get('state') or '',
        'zip': verified.get('zip') or '',
        'zip_ok': bool(zip_ok),
        'domain': verified.get('domain') or '',
        'source_url': stored.get('source_url') or '',
        'n_structure': stored.get('n_structure') or 0,
        'days_off': list(stored.get('days_off') or []),
        'discovery': _discovery_snapshot(stored.get('discovery') or {}),
    }
    save(proposal)
    return proposal


def propose_pick(target: dict, choices, family_emails, season: str):
    """More than one plausible school: Alix taps the right one."""
    school_key = target.get('school_key') or ''
    pid = proposal_id(school_key, 'pick', season)
    if load(pid):
        return None
    proposal = {
        'id': pid,
        'kind': 'pick',
        'status': PENDING,
        'season': season,
        'created_at': _now(),
        'school': target.get('school') or '',
        'school_key': school_key,
        'families': sorted(set(family_emails or ())),
        'grades': list(target.get('grades') or ()),
        'choices': [c for c in (choices or []) if isinstance(c, dict)][:10],
    }
    save(proposal)
    return proposal


# ---------------------------------------------------------- answering --

def _accounts_for_proposal(db, proposal):
    """The families named on the review page, and nobody else."""
    owners = []
    seen = set()
    for email in proposal.get('families') or []:
        user = None
        try:
            user = db.get_user_by_email(email) or db.get_user_by_email_ci(email)
        except Exception:
            user = None
        uid = str((user or {}).get('id') or '').strip()
        if uid and uid not in seen:
            seen.add(uid)
            owners.append(uid)
    return owners


def _official_public_url(proposal):
    """The public link on the review page. A link from a family's mail is not it."""
    discovery = (proposal or {}).get('discovery') or {}
    winner = discovery.get('_candidate') or {}
    origin = str(winner.get('origin') or '').strip().lower()
    if origin == 'email':
        return ''
    for raw in ((proposal or {}).get('source_url'), winner.get('url')):
        url = str(raw or '').strip()
        if url.lower().startswith('webcal://'):
            url = 'https://' + url[9:]
        if url.startswith('https://') or url.startswith('http://'):
            return url
    return ''


def approve(db, pid: str, as_of=None, http_get=None, claude_call=None):
    """Right school: fetch the public link again for each named family.

    The dates saved are whatever that family's own fetch returns. The
    dates on the review page are not copied across accounts. Returns
    (ok, plain-English message).
    """
    import school_calendar
    import school_calendar_search as scs
    p = load(pid)
    if not p or p.get('kind') != 'calendar':
        return False, 'There is nothing to approve here.'
    if p.get('status') != PENDING:
        return False, 'This one was already answered (%s).' % p.get('status')
    today = as_of or datetime.utcnow().date()
    owners = _accounts_for_proposal(db, p)
    if not owners:
        return False, 'Name the family before saving these dates.'
    url = _official_public_url(p)
    if not url:
        return False, 'No public calendar link was kept, so nothing was saved.'
    saved = 0
    already = 0
    for uid in owners:
        try:
            cal = school_calendar.find_calendar(
                db, p.get('school') or '', user_ctx={'user_id': uid})
        except Exception:
            cal = None
        if not scs.school_needs_search(db, cal, today):
            already += 1
            continue
        try:
            followed = school_calendar.follow_calendar_url(
                url, http_get=http_get, pdf_http_get=http_get,
                claude_call=claude_call, school_name=p.get('school') or '',
                as_of=today)
        except Exception as exc:
            print('[school-calendar-review] fetch failed for %s: %s' % (uid, exc))
            continue
        dates = list((followed or {}).get('dates') or [])
        if not dates:
            continue
        school_calendar.apply_dates(
            db, p.get('school') or '', p.get('school') or '',
            dates, source='web', feed_url=url, merge=False, user_id=uid)
        saved += 1
    if saved == 0 and already == len(owners):
        p['status'] = NOT_NEEDED
        p['answered_at'] = _now()
        save(p)
        return True, ('%s already has its days off saved, so nothing '
                      'new was needed.' % (p.get('school') or 'This school'))
    if saved == 0:
        return False, ('The dates did not pass the save check, so nothing '
                       'was saved.')
    if p.get('zip_ok') and p.get('zip'):
        try:
            import school_location
            remember = getattr(school_location, 'remember_school_location', None)
            if remember:
                remember(p.get('school') or '', p['zip'], city=p.get('city') or '',
                         state=p.get('state') or '', source='search')
        except Exception as e:
            print('[school-calendar-review] location save skipped: %s' % e)
    p['status'] = APPROVED
    p['answered_at'] = _now()
    save(p)
    print('[school-calendar-review] approved %s (%s days off)' % (
        p.get('school'), p.get('n_structure')))
    return True, ('Saved. %s days off for %s will show in their letters.' % (
        p.get('n_structure') or len(p.get('days_off') or []), p.get('school')))


def reject(pid: str):
    p = load(pid)
    if not p:
        return False, 'There is nothing to answer here.'
    if p.get('status') != PENDING:
        return False, 'This one was already answered (%s).' % p.get('status')
    p['status'] = REJECTED
    p['answered_at'] = _now()
    save(p)
    print('[school-calendar-review] rejected %s (%s)' % (p.get('school'), p.get('kind')))
    return True, ("Got it. We won't suggest a calendar for %s again this "
                  "school year." % (p.get('school') or 'this school'))


def pick(pid: str, index: int):
    p = load(pid)
    if not p or p.get('kind') != 'pick':
        return False, 'There is nothing to pick here.'
    if p.get('status') != PENDING:
        return False, 'This one was already answered (%s).' % p.get('status')
    choices = p.get('choices') or []
    try:
        choice = choices[int(index)]
    except (ValueError, TypeError, IndexError):
        return False, 'That choice is not on the list.'
    p['status'] = PICKED
    p['chosen'] = choice
    p['answered_at'] = _now()
    save(p)
    print('[school-calendar-review] picked %r for %s' % (
        choice.get('label'), p.get('school')))
    return True, ("Thanks. Tonight's search will look up %s's calendar and "
                  "send it to you to confirm." % (choice.get('label') or 'that school'))
