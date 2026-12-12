"""Board tidy — every night, make Cursor Tasks and the Roadmap tell the truth.

WHY THIS EXISTS

On 2026-09-26 the founder opened Cursor Tasks and found the Merge column
full of cards reading "Not merged" for work that had merged weeks
earlier, a dozen cards claiming somebody was working on them when nobody
had touched them since August, and cards sitting in Ship long after the
work was on the site. The rules in CLAUDE.md, AGENTS.md and the Cursor
rule all say "keep the board current", and five different AI tools each
read them and each forgot some of the time. Instructions do not stick;
a job that checks does.

`board_sweep.py` already makes one move after each deploy (Merged ->
Live). It only ever looks at cards somebody already marked Merged, so a
card that was never updated at merge time -- the common miss -- is
invisible to it. This module is the other half: it asks GitHub what
actually happened to each card's pull request, and looks at how long it
has been since anyone touched the card.

WHAT IT CHANGES (and only this)

Cursor Tasks:
  * PR merged, card still says "Not merged" -> `Where it is` Merged (or
    Live when the running deploy provably carries it), and a card sitting
    in an in-flight column moves to Done.
  * PR closed without merging, card still in flight -> Parked, On hold,
    Nobody right now.
  * `Where it is` Live but still sitting in Merge or Ship -> Done.
  * `Where it is` Merged and the running deploy provably carries it ->
    Live (the deploy sweep only runs once per deploy, so a card marked
    Merged afterwards would otherwise wait a whole deploy).
  * In progress / Build / Test / Review, nobody on it, untouched for 14
    days -> Parked, On hold.
  * A project card (2026-10-12: one card per project, every PR listed in
    its `PRs` field) is never moved because one PR merged or closed: a
    project has many PRs. Only the 14-day rule above applies to it.

Roadmap:
  * Status Shipped but `Done` unticked -> tick Done. That is the one
    rule the Roadmap protocol states outright.

Every changed card gets one appended line saying what changed and why.

WHAT IT ONLY REPORTS

Anything that is a judgement a person should make: a card waiting on the
founder for a month, a card waiting on the founder whose PR already merged
or closed, a Roadmap row ticked Done that is not Shipped or Killed. Those
go in the email, not on the board. (Since 2026-10-12 the Roadmap is only
the list of projects for later, so a quiet Roadmap row is normal and is not
reported.) A tool that says it is on a card nobody has touched in three
weeks is work for whoever holds the card, not a decision for the founder:
it is listed in the `/admin/board-tidy` inventory only and is never
emailed, counted or remembered.

It never writes a Production Log row (production_log_audit.py already
names live days with no row, and only a person can write the row's
plain-English half), never deletes anything, never touches a Done or
Parked card except to correct "Not merged" on a Done card whose PR
merged, and never acts on a GitHub answer it did not get: an unreadable
PR is left exactly as it is.

WHEN

Once a night at 08:10 UTC (4:10am ET), inside the quiet window and clear
of the 07:15-07:50 backup. It is Notion and GitHub HTTP only -- no model
call, no Gmail -- so it costs seconds. It emails the founder only when it
fixed a card, when a decision or a failed save is new or has really changed
(a different linked PR or status; never just one day older or a renamed
card), or when a board is newly unreadable. Each decision is told once.
The nightly run reads and checks its saved state before it edits anything;
when the state cannot be read or is not usable it changes nothing that night
(no edits, no email, state left as it was) and logs a reason code, and
"nothing saved yet" is the only thing treated as a first run.
A fix is an event, not a state: once made, nothing on the board says it
still has to be told. So a fix is kept as a receipt until an email that
reports it is confirmed. A fix report the outbox did not take goes out with
the next email (the Notion edit is never made twice; the receipt is only a
record); one the outbox queued stays pending; one it gave up on is held,
and a held receipt is dropped after 30 days so the list cannot grow.
An email the outbox only queued stays "pending" and the outbox retry job
owns it; the next night asks the outbox what became of it. The job tells
"the outbox has no such row" from "the outbox could not be read"; when it
cannot find out what became of an email it keeps that email's key as pending
for the decisions and the fixes in it, and asks again on the next pass before
building anything new. An email the outbox gave up on is held for a person
and is never resent by the job; there is no in-app action that resends or
clears a held item. The first nights after the format change match what is
open against the old-format emails instead of sending it all again: each
board is matched against the newest old email that actually read that board
(an email that said it could not read a board proves nothing about it), and
look-alikes are held for review. Each board's decisions and read failure
are remembered separately, a board that could not be read keeps its
remembered list, and resolved decisions are forgotten after a successful
read even with no email.

Kill switch `BOARD_TIDY_ENABLED` (unset = ON). `/admin/board-tidy` is a
read-only inventory of everything open (not the next email), including the
stale tool assignments. It writes nothing: it does not even carry the old
on-disk state file into the database (the nightly run does that).
`&execute=1` runs the job now.

SUNSET: permanent kill switch. Keep it so a bad tidy can be stopped from
the Render dashboard without a deploy.
"""

import copy
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

import board_sweep as bs

CURSOR_TASKS_DB = bs.CURSOR_TASKS_DB
ROADMAP_DB = '4a884b33-897a-4a45-8532-1654d2658198'

NOT_MERGED = frozenset({'Not merged — tested', 'Not merged — not tested'})
IN_FLIGHT_COLUMNS = frozenset({'Not Started', 'In progress', 'Build',
                               'Test', 'Review', 'Merge', 'Ship'})
ACTIVE_COLUMNS = frozenset({'In progress', 'Build', 'Test', 'Review'})
SHIPPING_COLUMNS = frozenset({'Merge', 'Ship'})
CLOSED_COLUMNS = frozenset({'Done', 'Parked'})
WAITING_COLUMN = 'Waiting on you'
NOBODY = frozenset({'', 'Nobody right now'})
HOW_TO = 'Practice / how-to'

STALE_DAYS = 14
TOOL_STALE_DAYS = 21
WAITING_DAYS = 30

# A flag of one of these kinds is for whoever holds the card, not a decision
# for the founder: it is listed in the inventory and never emailed.
OWNER_KINDS = frozenset({'tool_stale'})

DEFAULT_MAX_WRITES = 40
STATE_FILENAME = 'board_tidy_state.json'


def board_tidy_enabled():
    """BOARD_TIDY_ENABLED — kill switch, unset = ON."""
    raw = (os.environ.get('BOARD_TIDY_ENABLED') or '').strip().lower()
    if raw == '':
        return True
    return raw in ('1', 'true', 'yes', 'on')


# ------------------------------------------------------------- helpers ----

def _parse_time(text):
    """Notion's ISO timestamp -> aware datetime, or None."""
    t = str(text or '').strip()
    if not t:
        return None
    try:
        return datetime.fromisoformat(t.replace('Z', '+00:00'))
    except ValueError:
        return None


def days_since(text, now):
    when = _parse_time(text)
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when).days


def _day(text):
    """'2026-09-09' -> 'Sep 9'. Anything unreadable comes back as given."""
    try:
        d = datetime.strptime(str(text)[:10], '%Y-%m-%d')
    except ValueError:
        return str(text or '')
    return f"{d.strftime('%b')} {d.day}"


def _set(**fields):
    """Keyword shorthand for the Cursor Tasks fields this module writes."""
    types = {'Column': 'select', 'Where it is': 'select',
             "Who's on it": 'select', 'Status': 'status'}
    out = {}
    for key, value in fields.items():
        name = {'where': 'Where it is', 'who': "Who's on it"}.get(key, key)
        out[name] = (types[name], value)
    return out


class Flag(str):
    """A sentence for the founder that also knows which decision it is.

    `kind` is the reason category and `facts` are the details that would
    make it a different decision tomorrow (a different PR, a different tool,
    a different status). The age in days is in the sentence and never in
    `facts`, so the same card one day older is the same decision. `legacy`
    is the part of `facts` an old-format email could also say, used only to
    match today's decisions against that email; `pr` is the linked pull
    request, which an old email did not name.
    """

    def __new__(cls, text, kind, *facts, pr=None):
        self = super().__new__(cls, text)
        self.kind = kind
        self.legacy = tuple(str(f) for f in facts)
        self.facts = self.legacy + ((str(pr),) if pr is not None else ())
        return self


def decision_key(page_id, flag):
    """What makes a decision the same one tomorrow: the page, the reason
    category and its facts. Never the age, never the card's display name."""
    kind = getattr(flag, 'kind', 'other')
    facts = getattr(flag, 'facts', ())
    return '|'.join([str(page_id or ''), kind, *facts])


def _enum_value(value):
    return str(getattr(value, 'value', value) or '').strip().lower()


def error_category(error):
    """A stable name for why a board could not be read.

    The same outage on two nights must map to the same category even when
    the message text carries request ids, so the code wins over the HTTP
    status, which wins over the text.
    """
    code = _enum_value(getattr(error, 'code', None))
    status = getattr(error, 'status', None)
    status = status if isinstance(status, int) else None
    text = str(error or '').lower()

    if code == 'object_not_found':
        return 'not_shared'
    if code == 'unauthorized':
        return 'unauthorized'
    if code == 'restricted_resource':
        return 'forbidden'
    if code == 'rate_limited':
        return 'rate_limited'
    if code in ('internal_server_error', 'service_unavailable',
                'notionhq_client_request_timeout'):
        return 'unreachable'
    if code in ('validation_error', 'invalid_request', 'invalid_json',
                'invalid_request_url', 'conflict_error'):
        return 'rejected'

    if status == 404:
        return 'not_shared'
    if status == 401:
        return 'unauthorized'
    if status == 403:
        return 'forbidden'
    if status == 429:
        return 'rate_limited'
    if status is not None and status >= 500:
        return 'unreachable'
    if status in (400, 409, 422):
        return 'rejected'

    if any(s in text for s in ('could not find', 'not found',
                               'shared with your integration')):
        return 'not_shared'
    if any(s in text for s in ('unauthorized', 'api token is invalid',
                               'invalid token')):
        return 'unauthorized'
    if any(s in text for s in ('restricted', 'forbidden', 'permission')):
        return 'forbidden'
    if 'rate limit' in text:
        return 'rate_limited'
    if any(s in text for s in ('timed out', 'timeout', 'connection',
                               'unavailable', 'internal server error',
                               'bad gateway', 'name resolution', 'network',
                               'ssl')):
        return 'unreachable'
    if any(s in text for s in ('validation', 'invalid', 'conflict')):
        return 'rejected'
    return 'other'


REASONS = {
    'not_shared': 'Notion could not find it, which usually means it is not '
                  'shared with the DailyNest integration',
    'unauthorized': 'Notion did not accept the DailyNest key',
    'forbidden': 'Notion says the DailyNest integration is not allowed to '
                 'do that',
    'rate_limited': 'Notion said there were too many requests',
    'unreachable': 'Notion did not answer',
    'rejected': 'Notion rejected the request',
    'other': 'an unexpected error',
}


def plain_reason(category):
    """Words for a founder email. The raw error text never goes in one."""
    return REASONS.get(category) or REASONS['other']


def _read_board(client, db_id):
    """Every row of one board, or (None, why, category) when it could not
    be read. None rather than [] so an outage is never read as "nothing
    waiting" (same contract as board_sweep._read_board)."""
    try:
        return client.query_database_pages(db_id), None, None
    except Exception as e:  # noqa: BLE001
        return None, str(e), error_category(e)


# ------------------------------------------------------------ decisions ----

def is_project_card(props):
    """A card for a whole project lists its PRs in the `PRs` field."""
    return bool(str(props.get('PRs') or '').strip())


def _pr_suffix(pr):
    """Which PR a long-wait sentence is about, so a different linked PR
    reads as a different decision."""
    if not pr:
        return ''
    number = pr.get('number')
    if pr.get('state') == 'open':
        return f' (PR {number} is open)'
    if pr.get('state') == 'merged':
        return f' (PR {number} has merged)'
    return f' (PR {number})'


def decide_card(props, last_edited, pr, now):
    """What to do with one Cursor Tasks card.

    `pr` is None when the card links no pull request, else a dict with
    `number`, `state` ('merged' | 'open' | 'closed' | None for "could not
    ask"), `date`, and `live` (True / False / None).

    Returns (change, flag). `change` is None or {'set': {...}, 'why': str};
    `flag` is None or a sentence for the founder. Pure: no I/O.
    """
    column = props.get('Column') or ''
    where = props.get('Where it is') or ''
    who = props.get("Who's on it") or ''
    age = days_since(last_edited, now)
    if is_project_card(props):
        pr = None   # one PR's fate never moves a whole project
    state = (pr or {}).get('state')
    number = (pr or {}).get('number')
    when = _day((pr or {}).get('date'))
    live = (pr or {}).get('live')
    merged_where = 'Live' if live is True else 'Merged'

    if where == HOW_TO:
        return None, None

    # Done and Parked are somebody's decision. The one correction worth
    # making is a Done card still claiming its merged work is unmerged.
    if column in CLOSED_COLUMNS:
        if column == 'Done' and state == 'merged' and where in NOT_MERGED:
            return {'set': _set(where=merged_where),
                    'why': f'PR {number} merged on {when}'}, None
        if where == 'Merged' and live is True:
            return {'set': _set(where='Live'),
                    'why': f'PR {number} is in the version on the site'}, None
        return None, None

    if state == 'closed':
        if column == WAITING_COLUMN:
            return None, Flag(f'waiting on you, but PR {number} was closed '
                              f'without merging on {when}',
                              'waiting_pr_closed', number)
        return {'set': _set(Column='Parked', where='On hold',
                            who='Nobody right now'),
                'why': f'PR {number} was closed without merging on {when}'}, None

    # An empty `Where it is` only counts on a card in an in-flight column:
    # a card elsewhere may link a merged PR as context, not as its own work.
    unmarked = where in NOT_MERGED or (not where and
                                       column in IN_FLIGHT_COLUMNS)
    if state == 'merged' and unmarked:
        if column == WAITING_COLUMN:
            return ({'set': _set(where=merged_where),
                     'why': f'PR {number} merged on {when}'},
                    Flag(f'waiting on you, but PR {number} already merged on '
                         f'{when}. Is anything still yours to do?',
                         'waiting_pr_merged', number))
        return {'set': _set(Column='Done', Status='Done', where=merged_where,
                            who='Nobody right now'),
                'why': f'PR {number} merged on {when}'}, None

    if where == 'Merged' and live is True:
        fields = {'where': 'Live'}
        if column in SHIPPING_COLUMNS:
            fields.update(Column='Done', Status='Done')
        return {'set': _set(**fields),
                'why': f'PR {number} is in the version on the site'}, None

    if where == 'Live' and column in SHIPPING_COLUMNS:
        return {'set': _set(Column='Done', Status='Done'),
                'why': 'the work is already on the site'}, None

    # A card linking a PR GitHub did not answer about is never parked: a
    # Parked card is not asked about again, so a quiet GitHub night would
    # hide work that had in fact merged. It is looked at again tomorrow.
    pr_unknown = pr is not None and state is None
    if column in ACTIVE_COLUMNS and age is not None and not pr_unknown:
        if who in NOBODY and age >= STALE_DAYS:
            since = _day((_parse_time(last_edited) or now).date().isoformat())
            return {'set': _set(Column='Parked', where='On hold',
                                who='Nobody right now'),
                    'why': f'nobody is on it and nothing changed since {since}'}, None
        if who not in NOBODY and age >= TOOL_STALE_DAYS:
            return None, Flag(f'says {who} is on it, but nothing has '
                              f'changed in {age} days{_pr_suffix(pr)}',
                              'tool_stale', who, pr=number)

    if column == WAITING_COLUMN and age is not None and age >= WAITING_DAYS:
        return None, Flag(f'waiting on you for {age} days{_pr_suffix(pr)}',
                          'waiting_long', pr=number)

    return None, None


def decide_roadmap(props, last_edited, now):
    """(change, flag) for one Roadmap row. Pure.

    The Roadmap is the list of projects for later (2026-10-12), so a row
    nobody has touched in a month is normal and is not reported.
    """
    status = props.get('Status') or ''
    done = props.get('Done') is True
    if status == 'Shipped' and not done:
        return {'set': {'Done': ('checkbox', True)},
                'why': 'it is marked Shipped'}, None
    if done and status not in ('Shipped', 'Killed'):
        return None, Flag(
            f'ticked Done but its status says {status or "nothing"}',
            'done_not_shipped', status)
    return None, None


# -------------------------------------------------------------- the run ----

def _pr_facts(link, deployed, repo_dir=None):
    """Ask GitHub about a card's PR. None when the card links no PR."""
    number = bs.pr_number_from_link(link)
    if number is None:
        return None
    try:
        import board_sweep_github as gh
        state, date, _why = gh.pr_state(number)
    except Exception:  # noqa: BLE001 - unknown, never "not merged"
        state, date = None, ''
    live = None
    if state == 'merged' and deployed:
        try:
            import board_sweep_github as gh
            landed = gh.pr_landed_sha(number)
            if landed:
                live = bs.is_ancestor_anywhere(landed, deployed,
                                               repo_dir=repo_dir)
        except Exception:  # noqa: BLE001
            live = None
    return {'number': number, 'state': state, 'date': date, 'live': live}


def _needs_pr(props):
    """Only cards whose answer could change something cost a GitHub call."""
    column = props.get('Column') or ''
    where = props.get('Where it is') or ''
    if where == HOW_TO or is_project_card(props):
        return False
    if column == 'Parked':
        return where == 'Merged'
    if column == 'Done':
        return where in NOT_MERGED or where == 'Merged'
    return True


def _apply(client, row, change, today, write, writes, max_writes, bucket,
           name):
    entry = {'name': name, 'url': row.get('url'), 'id': row.get('id'),
             'why': change['why'],
             'set': {k: v[1] for k, v in change['set'].items()}}
    if not write:
        bucket.append(entry)
        return writes, False
    if writes >= max_writes:
        return writes, True
    try:
        client.set_db_properties(row['id'], change['set'])
    except Exception as e:  # noqa: BLE001
        entry['error'] = str(e)
        entry['error_kind'] = error_category(e)
        bucket.append(entry)
        return writes, False
    bucket.append(entry)
    try:
        moved = ', '.join(f'{k} = {v}' for k, v in entry['set'].items())
        client.update_page_content(
            row['id'], f'**Board tidy, {today}:** {moved}, because '
                       f'{change["why"]}.')
        entry['noted'] = True
    except Exception:  # noqa: BLE001 - the move stands without its note
        entry['noted'] = False
    return writes + 1, False


def _flag_entry(row, name, flag):
    return {'name': name, 'url': row.get('url'), 'why': str(flag),
            'id': row.get('id'), 'kind': flag.kind,
            'legacy': list(flag.legacy),
            'key': decision_key(row.get('id') or row.get('url') or name,
                                flag)}


def _file_flag(board, entry):
    """A decision for the founder, or work for whoever holds the card."""
    key = 'owner_work' if entry['kind'] in OWNER_KINDS else 'flags'
    board[key].append(entry)


def tidy(client, write=False, now=None, deployed=None, repo_dir=None,
         max_writes=DEFAULT_MAX_WRITES):
    """Read both boards, fix what the rules prove, report the rest.

    `write=False` names every change it would make and changes nothing.
    `ok` is False only when a board could not be read at all; that board
    is then reported as unread, never as clean.
    """
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    deployed = (bs.deployed_commit() if deployed is None else deployed) or ''

    def _board():
        return {'checked': 0, 'changed': [], 'flags': [], 'owner_work': [],
                'read': True, 'error': None, 'error_kind': None,
                'unsure': []}

    result = {
        'ok': True, 'reason': None, 'write': bool(write), 'capped': False,
        'cards': _board(), 'roadmap': _board(),
        'github': 'unchecked',
    }
    problems = []
    writes = 0

    try:
        import board_sweep_github as gh
        gh.reset_call_budget()
        result['github'] = 'ok' if gh.available() else 'no token'
    except Exception:  # noqa: BLE001
        result['github'] = 'unavailable'

    cards, why, kind = _read_board(client, CURSOR_TASKS_DB)
    if cards is None:
        problems.append(f'could not read Cursor Tasks: {why}')
        result['cards'].update(read=False, error=why, error_kind=kind)
        cards = []
    for card in cards:
        props = card.get('properties') or {}
        name = card.get('title') or props.get('Name') or '(untitled)'
        result['cards']['checked'] += 1
        pr = (_pr_facts(props.get('Link'), deployed, repo_dir=repo_dir)
              if _needs_pr(props) else None)
        change, flag = decide_card(props, card.get('last_edited_time'), pr,
                                   now)
        if pr is not None and pr.get('state') is None:
            result['cards']['unsure'].append(
                card.get('id') or card.get('url') or name)
        if flag:
            _file_flag(result['cards'], _flag_entry(card, name, flag))
        if change:
            writes, capped = _apply(client, card, change, today, write,
                                    writes, max_writes,
                                    result['cards']['changed'], name)
            result['capped'] = result['capped'] or capped

    rows, why, kind = _read_board(client, ROADMAP_DB)
    if rows is None:
        problems.append(f'could not read the Roadmap: {why}')
        result['roadmap'].update(read=False, error=why, error_kind=kind)
        rows = []
    for row in rows:
        props = row.get('properties') or {}
        name = row.get('title') or props.get('Task') or '(untitled)'
        result['roadmap']['checked'] += 1
        change, flag = decide_roadmap(props, row.get('last_edited_time'), now)
        if flag:
            _file_flag(result['roadmap'], _flag_entry(row, name, flag))
        if change:
            writes, capped = _apply(client, row, change, today, write,
                                    writes, max_writes,
                                    result['roadmap']['changed'], name)
            result['capped'] = result['capped'] or capped

    result['writes'] = writes
    if problems:
        result['ok'] = False
        result['reason'] = '; '.join(problems)
    return result


# ------------------------------------------------- what is remembered ----

BOARDS = (('cards', 'Cursor Tasks'), ('roadmap', 'the Roadmap'))

NEW, PENDING, REPORTED, HELD = 'new', 'pending', 'reported', 'held'
STATUSES = (NEW, PENDING, REPORTED, HELD)
TOLD = (PENDING, REPORTED, HELD)
UNKNOWN = 'outcome_unknown'


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _saved_entry(value):
    """One remembered item, whatever shape an earlier version saved it in:
    a bare date string (the shape before statuses) counts as reported."""
    if not isinstance(value, dict):
        return {'since': str(value), 'status': REPORTED}
    out = {'since': str(value.get('since') or ''),
           'status': (value.get('status') if value.get('status') in STATUSES
                      else REPORTED)}
    if _is_int(value.get('occ')):
        out['occ'] = value['occ']
    for field in ('via', 'reason', 'label'):
        if value.get(field):
            out[field] = str(value[field])
    return out


def _saved_board(state, part):
    """One board's remembered state, tolerant of anything malformed."""
    saved = _as_dict(_as_dict(_as_dict(state).get('boards')).get(part))
    out = {'decisions': {str(k): _saved_entry(v) for k, v in
                         _as_dict(saved.get('decisions')).items()}}
    failure = _as_dict(saved.get('failure'))
    if failure.get('category'):
        out['failure'] = dict(_saved_entry(failure),
                              category=str(failure['category']))
    if saved.get('legacy') is True:
        out['legacy'] = True
    return out


def _page_of(key):
    """The page a remembered key belongs to (its first part)."""
    return str(key).split('|', 1)[0]


def _sets_of(c):
    return ','.join(f'{k}={v}' for k, v in sorted((c.get('set') or {}).items()))


def _page_id(c):
    return str(c.get('id') or c.get('url') or c.get('name'))


def _save_failed_key(c):
    """A fix that could not be saved is retried every night, so it is
    remembered like a decision: told once, forgotten when it saves."""
    return '|'.join([_page_id(c), 'save_failed', _sets_of(c),
                     c.get('error_kind') or error_category(c.get('error'))])


def _first_occurrence(state):
    n = _as_dict(state).get('next_occurrence')
    return n if _is_int(n) and n >= 1 else 1


RECEIPT_KEEP_DAYS = 30
RECEIPT_STATUSES = (NEW, PENDING, HELD)
_BOARD_LABELS = dict(BOARDS)


def _saved_fix(value):
    """One remembered fix, or None when it is too damaged to tell anyone."""
    if not isinstance(value, dict):
        return None
    board = value.get('board')
    page = str(value.get('id') or '')
    name = str(value.get('name') or '')
    if board not in _BOARD_LABELS or not page or not name:
        return None
    noted = value.get('noted')
    return {'board': board, 'id': page, 'name': name,
            'why': str(value.get('why') or ''),
            'set': copy.deepcopy(_as_dict(value.get('set'))),
            'occ': value['occ'] if _is_int(value.get('occ')) else 0,
            'noted': noted if isinstance(noted, bool) else None,
            'day': str(value.get('day') or '')}


def _saved_receipts(state):
    """The remembered reports of completed edits, tolerant of anything
    malformed: a bad item is dropped, never raised."""
    raw = _as_dict(state).get('receipts')
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or item.get('status') not in (
                RECEIPT_STATUSES):
            continue
        listed = item.get('fixes')
        fixes = [f for f in map(_saved_fix, listed if isinstance(
            listed, list) else []) if f]
        if not fixes:
            continue
        receipt = {'via': str(item.get('via') or ''),
                   'day': str(item.get('day') or ''),
                   'status': item['status'], 'fixes': fixes}
        if item['status'] in (PENDING, HELD) and item.get('reason'):
            receipt['reason'] = str(item['reason'])
        out.append(receipt)
    return out


def _too_old(day, today):
    """True when `day` is more than RECEIPT_KEEP_DAYS before `today`. A date
    that cannot be read is never too old: it is kept, not guessed at."""
    try:
        then = datetime.strptime(str(day)[:10], '%Y-%m-%d')
        now = datetime.strptime(str(today)[:10], '%Y-%m-%d')
    except ValueError:
        return False
    return (now - then).days > RECEIPT_KEEP_DAYS


def _fix_record(c):
    return {'board': c['board'], 'id': _page_id(c), 'name': c.get('name'),
            'why': c.get('why'), 'set': copy.deepcopy(c.get('set') or {}),
            'occ': c['occ'],
            'noted': c['noted'] if isinstance(c.get('noted'), bool) else None,
            'day': c['day']}


def plan_report(result, state=None, today=''):
    """What tonight's email should say and what to remember. Pure, no I/O.

    An item is told once. It is told again only when its key changes (a
    different PR, tool or status), never because it is a day older, and a
    resolved item that comes back is a new sighting with a new `occ`. Each
    board is remembered on its own so an unreadable board keeps its list.
    Nothing here is marked reported: `remember` does that once the outbox
    has answered.
    """
    counter = [_first_occurrence(state)]

    def take():
        counter[0] += 1
        return counter[0] - 1

    plan = {'fixed': [], 'unsaved': [], 'new_flags': [], 'new_failures': [],
            'old_failures': [], 'boards': {}, 'refs': [], 'identities': []}

    # A fix whose report the outbox did not take comes first: it is old news
    # to the board and still news to the founder. Its Notion edit is never
    # made again; this is only the record of it.
    receipts = _saved_receipts(state)
    for receipt in receipts:
        if receipt['status'] != NEW:
            continue
        for fix in receipt['fixes']:
            plan['fixed'].append(dict(copy.deepcopy(fix), late=fix['day']))
            plan['identities'].append(
                f"{fix['board']}|fixed|{fix['id']}|{_sets_of(fix)}|{fix['occ']}")
    plan['receipts'] = [copy.deepcopy(r) for r in receipts
                        if r['status'] == PENDING or (
                            r['status'] == HELD
                            and not _too_old(r['day'], today))]
    for part, board in BOARDS:
        info = _as_dict(result.get(part))
        saved = _saved_board(state, part)

        if info.get('read') is False:
            category = info.get('error_kind') or 'other'
            old = saved.get('failure')
            kept = {'decisions': copy.deepcopy(saved['decisions'])}
            if saved.get('legacy'):
                kept['legacy'] = True
            failure = {'part': part, 'board': board, 'category': category,
                       'why': plain_reason(category)}
            same = bool(old) and old['category'] == category
            if same and old['status'] in TOLD:
                plan['old_failures'].append(
                    dict(failure, told=old['status'] == REPORTED))
                kept['failure'] = copy.deepcopy(old)
            else:
                reuse = same and _is_int(old.get('occ'))
                occ = old['occ'] if reuse else take()
                kept['failure'] = {
                    'category': category,
                    'since': (old.get('since') or today) if same else today,
                    'occ': occ, 'status': NEW,
                    'label': f'could not read {board}'}
                plan['new_failures'].append(dict(failure, occ=occ))
                plan['refs'].append((part, None))
                plan['identities'].append(f'{part}|unread|{category}|{occ}')
            plan['boards'][part] = kept
            continue

        # A card GitHub did not answer about is only half seen tonight: its
        # "PR closed" decision can vanish or read as a plain long wait. What
        # was already said about it stands until GitHub answers again.
        unsure = {str(page) for page in info.get('unsure') or []}
        told_pages = {_page_of(k) for k, e in saved['decisions'].items()
                      if e['status'] in TOLD}
        items = []   # (key, entry, is_flag)
        fixes = []
        for f in info.get('flags') or []:
            key = f.get('key') or decision_key(_page_id(f), f.get('why'))
            items.append((key, f, True))
        for c in info.get('changed') or []:
            if c.get('error'):
                items.append((_save_failed_key(c), c, False))
            else:
                fixes.append(c)

        tonight = set()
        fresh = {}
        for key, entry, is_flag in items:
            if key in tonight:
                continue
            tonight.add(key)
            prior = saved['decisions'].get(key)
            page = _page_of(key)
            if (prior and prior['status'] in TOLD) or (
                    page in unsure and page in told_pages):
                continue
            reuse = bool(prior) and prior['status'] == NEW and 'occ' in prior
            occ = prior['occ'] if reuse else take()
            fresh[key] = {'since': (prior or {}).get('since') or today,
                          'occ': occ, 'status': NEW,
                          'label': f"{entry.get('name')}: {entry.get('why')}"}
            plan['new_flags' if is_flag else 'unsaved'].append(
                dict(entry, occ=occ))
            plan['refs'].append((part, key))
            plan['identities'].append(
                f"{part}|{'decision' if is_flag else 'unsaved'}|{key}|{occ}")

        for c in fixes:
            occ = take()
            plan['fixed'].append(dict(c, occ=occ, board=part, day=today))
            plan['identities'].append(
                f'{part}|fixed|{_page_id(c)}|{_sets_of(c)}|{occ}')

        remembered = {k: copy.deepcopy(e)
                      for k, e in saved['decisions'].items()
                      if k in tonight or _page_of(k) in unsure}
        remembered.update(fresh)
        plan['boards'][part] = {'decisions': remembered}

    plan['fix_records'] = [_fix_record(c) for c in plan['fixed']]
    plan['identities'].sort()
    plan['next_occurrence'] = counter[0]
    return plan


def remember_receipts(plan, status, via, today, reason=None):
    """The receipts to save once tonight's email had this outcome."""
    out = copy.deepcopy(plan['receipts'])
    if status != REPORTED and plan['fix_records']:
        receipt = {'via': via, 'day': today, 'status': status,
                   'fixes': copy.deepcopy(plan['fix_records'])}
        if reason:
            receipt['reason'] = reason
        out.append(receipt)
    return out


def remember(plan, status, via=None, reason=None):
    """The boards to save once tonight's email had this outcome. `status`
    'new' = nobody took it: nothing changes."""
    boards = copy.deepcopy(plan['boards'])
    if status == NEW:
        return boards
    for part, key in plan['refs']:
        board = boards.get(part) or {}
        target = (board.get('failure') if key is None
                  else board.get('decisions', {}).get(key))
        if target is None:
            continue
        target['status'] = status
        if via:
            target['via'] = via
        if reason:
            target['reason'] = reason
        else:
            target.pop('reason', None)
    return boards


# --------------------------------------------------------- the email ----

def build_email(result, plan=None):
    """(subject, body) for the founder, or None on a quiet night.

    Sends when a card was fixed, when a decision or a failed save is new or
    really changed, or when a board is newly unreadable. With no `plan` (the
    dry inventory, which has no saved state) everything open is listed. The
    text never carries a raw error message.
    """
    plan = plan_report(result) if plan is None else plan
    if not (plan['fixed'] or plan['unsaved'] or plan['new_flags']
            or plan['new_failures']):
        return None

    lines = []
    for f in plan['new_failures']:
        lines.append(f"Couldn't check everything: could not read "
                     f"{f['board']} ({plain_reason(f['category'])}).")
        if f['category'] == 'not_shared':
            lines.append(f"Fix: open {f['board']} in Notion, the ... menu, "
                         'Connections, and add the DailyNest integration.')
    for f in plan['old_failures']:
        if f.get('told'):
            lines.append(f"Still couldn't read {f['board']}. It is the same "
                         'problem I already told you about, so I kept its '
                         'list as it was.')
        else:
            lines.append(f"Still couldn't read {f['board']}, so I kept its "
                         'list as it was.')
    if plan['new_failures'] or plan['old_failures']:
        lines.append('')
    dry = result.get('write') is False
    if plan['fixed']:
        lines.append('I would fix these cards:' if dry
                     else 'I fixed these cards:')
        for c in plan['fixed']:
            note = (' (the change saved, but I could not leave a note on '
                    'the card)' if c.get('noted') is False else '')
            late = (f" (fixed {_day(c['late'])})" if c.get('late') else '')
            lines.append(f"- {c['name']}: {c['why']}{late}{note}")
        lines.append('')
    if plan['unsaved']:
        lines.append('I tried to fix these, but the change did not save:')
        for c in plan['unsaved']:
            reason = plain_reason(c.get('error_kind')
                                  or error_category(c.get('error')))
            lines.append(f"- {c['name']}: {c['why']}. Not saved: {reason}.")
        lines.append('')
    if plan['new_flags']:
        lines.append('These need you to decide, so I left them alone:')
        for f in plan['new_flags']:
            lines.append(f"- {f['name']}: {f['why']}")
        lines.append('')
    if result.get('github') not in ('ok',):
        lines.append("I couldn't ask GitHub about pull requests tonight, so "
                     "no card was moved for a merge or a close.")
    closing = 'Nothing was deleted.'
    if plan['fixed'] and all(c.get('noted') is True for c in plan['fixed']):
        closing += ' Each card I fixed has a note saying what changed.'
    lines.append(closing)

    subject = (f"[DailyNest] Board tidy: fixed {len(plan['fixed'])}, "
               f"{len(plan['new_flags'])} for you")
    k = len(plan['unsaved'])
    if k:
        subject += f", {k} {'fix' if k == 1 else 'fixes'} did not save"
    if plan['new_failures']:
        subject += ', could not read ' + ' and '.join(
            f['board'] for f in plan['new_failures'])
    return subject, '\n'.join(lines).strip() + '\n'


def report_incident_key(today, email, identities=()):
    """One outbox row per report. The outbox re-sends the STORED text of an
    existing key and never reads the new text, so the key must differ
    whenever the report is about different things, even when it reads the
    same: two cards with the same title and reason, or one decision that was
    resolved and came back."""
    material = '\n'.join(sorted(identities)) + '\n\n' + email[0] + '\n' + email[1]
    return (f'board-tidy:{today}:'
            + hashlib.sha256(material.encode('utf-8')).hexdigest()[:16])


# ------------------------------------------------------------ delivery ----

def _naive_utc(when):
    """An aware time as naive UTC; a naive one stays as it is."""
    if when.tzinfo is not None:
        return when.astimezone(timezone.utc).replace(tzinfo=None)
    return when


def _outbox_payload(row):
    """The envelope the outbox froze in a row, as a dict ({} when
    unreadable)."""
    try:
        value = json.loads((row or {}).get('eligibility') or '{}')
        return value if isinstance(value, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def retry_deadline(row):
    """When the outbox stops retrying a stored email (naive UTC), or None
    when the row does not say. Read-only, and the only place this module
    works out an outbox retry window."""
    try:
        stamp = str(_outbox_payload(row)['retry_until'])
        return _naive_utc(datetime.fromisoformat(stamp.replace('Z', '+00:00')))
    except Exception:  # noqa: BLE001
        return None


def stored_outcome(incident_key, now, db=None):
    """What the founder outbox says became of one report: 'sent', 'pending',
    'needs_attention' or 'missing'. 'missing' means the ledger WAS read and
    has no such row; the outbox stores the row before it ever calls the
    provider, so no row means no email went out. None means the ledger could
    not be read (any exception): unknown, never "missing"."""
    try:
        import founder_ops
        if db is None:
            from database import Database
            db = Database()
        row = founder_ops.read_founder_alert(db, incident_key, kind='report')
        if not row:
            return 'missing'
        status = row.get('send_status') or ''
        if status == 'sent':
            return 'sent'
        if status == 'needs_attention':
            return 'needs_attention'
        deadline = retry_deadline(row)
        # The outbox never sends past this point, so waiting longer is waiting
        # for something that cannot happen.
        if deadline and _naive_utc(now) >= deadline:
            return 'needs_attention'
        return 'pending'
    except Exception:  # noqa: BLE001
        return None


def delivery_status(outcome, via, now):
    """(status, reason) to remember for an email, from what the outbox said
    or, when it said nothing usable, from the row it may still have stored.
    When the outbox cannot be asked, nobody knows what became of the email:
    it stays pending under its key with the reason `UNKNOWN`, and is asked
    about again before anything is rebuilt."""
    if isinstance(outcome, dict) and outcome.get('durable'):
        said = {'submitted': (REPORTED, None), 'queued': (PENDING, None),
                'needs_attention': (HELD, 'outbox_needs_attention')
                }.get(outcome.get('status'))
        if said:
            return said
    stored = stored_outcome(via, now)
    if stored is None:
        return PENDING, UNKNOWN
    return {'sent': (REPORTED, None), 'pending': (PENDING, None),
            'needs_attention': (HELD, 'outbox_needs_attention'),
            'missing': (NEW, None)}.get(stored, (PENDING, UNKNOWN))


def _outbox_name(status, reason=None):
    if status == PENDING and reason == UNKNOWN:
        return 'unknown'
    return {REPORTED: 'submitted', PENDING: 'queued',
            HELD: 'needs_attention'}.get(status, 'not_taken')


def settle_pending(state, lookup):
    """Ask the outbox about every email still marked pending, whether it
    carries decisions, a failure or a receipt for fixes. Pure given
    `lookup(incident_key) -> outcome`; the argument is never changed."""
    out = copy.deepcopy(state)
    boards = _as_dict(_as_dict(out).get('boards'))
    answers = {}

    def answer(via):
        if via not in answers:
            answers[via] = lookup(via)
        return answers[via]

    def settle(entry):
        via = entry.get('via')
        if entry['status'] != PENDING or not via:
            return
        unknown = entry.get('reason') == UNKNOWN
        outcome = answer(via)
        if outcome == 'sent':
            entry['status'] = REPORTED
            entry.pop('reason', None)
        elif outcome == 'needs_attention':
            entry['status'] = HELD
            entry['reason'] = 'outbox_needs_attention'
        elif outcome == 'missing':
            if unknown:
                entry['status'] = NEW
                entry.pop('reason', None)
                entry.pop('via', None)
            else:
                entry['status'] = HELD
                entry['reason'] = 'outbox_row_missing'
        elif outcome == 'pending' and unknown:
            entry.pop('reason', None)

    for part, _board in BOARDS:
        if part not in boards:
            continue
        saved = _saved_board(out, part)
        for entry in saved['decisions'].values():
            settle(entry)
        if 'failure' in saved:
            settle(saved['failure'])
        boards[part] = saved
    if 'receipts' in _as_dict(out):
        receipts = _saved_receipts(out)
        for receipt in receipts:
            settle(receipt)
        out['receipts'] = [r for r in receipts if r['status'] != REPORTED]
    return out


def waiting_lists(state):
    """(pending, held): what is in an email the outbox still holds, and what
    a person has to look at. Held items are never resent by the job."""
    pending, held = [], []
    for part, board in BOARDS:
        saved = _saved_board(state, part)
        items = [(k, e) for k, e in sorted(saved['decisions'].items())]
        if 'failure' in saved:
            items.append(('could not read', saved['failure']))
        for key, entry in items:
            if entry['status'] not in (PENDING, HELD):
                continue
            row = {'board': board, 'key': key,
                   'label': entry.get('label') or key,
                   'since': entry.get('since'), 'via': entry.get('via')}
            if entry['status'] == HELD:
                row['reason'] = entry.get('reason')
                held.append(row)
            else:
                if entry.get('reason'):
                    row['reason'] = entry['reason']
                pending.append(row)
    for receipt in _saved_receipts(state):
        if receipt['status'] not in (PENDING, HELD):
            continue
        for fix in receipt['fixes']:
            row = {'board': _BOARD_LABELS[fix['board']], 'key': 'fixed',
                   'id': fix['id'], 'label': f"{fix['name']}: {fix['why']}",
                   'since': fix['day'], 'via': receipt['via']}
            if receipt['status'] == HELD:
                row['reason'] = receipt.get('reason')
                held.append(row)
            else:
                if receipt.get('reason'):
                    row['reason'] = receipt['reason']
                pending.append(row)
    return pending, held


# ----------------------------------------------- the old-format emails ----

OLD_KEY = re.compile(r'^board-tidy:\d{4}-\d{2}-\d{2}$')
LOOKUP = object()

_OLD_HEADER = 'These need you to decide, so I left them alone:'
_OLD_LINES = (
    ('waiting_pr_closed', re.compile(
        r'^(.+): waiting on you, but PR (\d+) was closed without merging '
        r'on .*$')),
    ('waiting_pr_merged', re.compile(
        r'^(.+): waiting on you, but PR (\d+) already merged on .*$')),
    ('waiting_long', re.compile(r'^(.+): waiting on you for \d+ days$')),
    ('done_not_shipped', re.compile(
        r'^(.+): ticked Done but its status says (.+)$')),
)
_OLD_UNREAD = (('Cursor Tasks', 'cards'), ('the Roadmap', 'roadmap'))


def _old_decision(line):
    for kind, pattern in _OLD_LINES:
        m = pattern.match(line)
        if not m:
            continue
        name, *facts = m.groups()
        if kind == 'done_not_shipped' and facts == ['nothing']:
            facts = ['']
        if kind == 'waiting_long':
            facts = []
        return name, kind, tuple(facts)
    return None


def parse_old_report(body):
    """What an old-format board tidy email said: its decisions as
    (name, kind, legacy facts) and which boards it could not read, each with
    the safe category of the reason. Pure."""
    decisions, unread = [], {}
    lines = str(body or '').splitlines()
    in_list = False
    for line in lines:
        if line.strip() == _OLD_HEADER:
            in_list = True
            continue
        if in_list:
            if not line.strip():
                in_list = False
            elif line.startswith('- '):
                found = _old_decision(line[2:])
                if found:
                    decisions.append(found)
        if line.startswith("Couldn't check everything:"):
            for label, part in _OLD_UNREAD:
                m = re.search(
                    r'could not read ' + re.escape(label) + r': (.*?)'
                    r'(?:; could not read |$)', line)
                if m:
                    unread[part] = error_category(m.group(1))
    return {'decisions': decisions, 'unread': unread}


def old_reports(db=None):
    """Every old-format board tidy email the provider took, parsed, newest
    first. [] when there is none or the outbox could not be read."""
    try:
        import founder_ops
        if db is None:
            from database import Database
            db = Database()
        rows = db.list_lifecycle_sends_for_campaign(
            founder_ops.CAMPAIGN, statuses=('sent',))
        rows = [r for r in rows or []
                if r.get('step') == 'report'
                and OLD_KEY.match(str(r.get('episode_id') or ''))]
        out = []
        for r in sorted(rows, key=lambda r: r['episode_id'], reverse=True):
            key = r['episode_id']
            body = _outbox_payload(r).get('body')
            if not isinstance(body, str) or not body.strip():
                continue    # nothing to read is not "read the board"
            parsed = parse_old_report(body)
            out.append(dict(parsed, incident_key=key,
                            day=key.split(':', 1)[1]))
        return out
    except Exception:  # noqa: BLE001
        return []


def last_complete_read(reports, part):
    """The newest old-format email that actually read this board, or None.
    An email that said it could not read the board listed none of its
    decisions, so it proves nothing about them."""
    for report in reports or []:
        if part not in (report.get('unread') or {}):
            return report
    return None


def _is_legacy(state):
    return 'last_flags' in _as_dict(state)


def _needs_reconcile(state, part):
    if not _is_legacy(state):
        return False
    board = _as_dict(_as_dict(state.get('boards')).get(part))
    return not board or board.get('legacy') is True


def _sig(name, kind, facts):
    return (name, kind, tuple(facts))


def _sig_of(flag):
    """What an old-format line could say about a current decision."""
    return _sig(flag.get('name'), flag.get('kind'), flag.get('legacy') or ())


def reconcile_legacy(result, state, today, reports=LOOKUP):
    """First nights on the new format: match what is open against the old
    emails instead of sending it all again. Each board is matched against
    the newest old email that actually read it. Pure when `reports` (a list,
    newest first) is passed. Returns (state, summary); summary is None when
    nothing needed it."""
    parts = [(p, b) for p, b in BOARDS if _needs_reconcile(state, p)]
    if not parts:
        return state, None
    if reports is LOOKUP:
        reports = old_reports()
    reports = list(reports or [])
    state = copy.deepcopy(state)
    boards = state.setdefault('boards', {})
    if not isinstance(boards, dict):
        boards = state['boards'] = {}
    counter = _first_occurrence(state)
    summary = {'last_complete_read': {}, 'matched': [], 'new': [],
               'ambiguous': []}
    newest = reports[0] if reports else None

    for part, board in parts:
        info = _as_dict(result.get(part))
        saved = _saved_board(state, part)
        if info.get('read') is False:
            kept = {'decisions': saved['decisions'], 'legacy': True}
            if 'failure' in saved:
                kept['failure'] = saved['failure']
            elif newest and (newest.get('unread') or {}).get(part) == (
                    info.get('error_kind') or 'other'):
                kept['failure'] = {
                    'category': newest['unread'][part],
                    'since': newest['day'], 'status': REPORTED,
                    'via': newest['incident_key'], 'occ': counter,
                    'label': f'could not read {board}'}
                counter += 1
            boards[part] = kept
            continue

        report = last_complete_read(reports, part)
        summary['last_complete_read'][part] = (
            {'incident_key': report['incident_key'], 'day': report['day']}
            if report else None)
        flags = list(info.get('flags') or [])
        unsure = {str(p) for p in info.get('unsure') or []}
        old = [d for d in (report or {}).get('decisions', [])
               if (part == 'roadmap') == (d[1] == 'done_not_shipped')]

        n_old = {}
        for d in old:
            n_old[_sig(*d)] = n_old.get(_sig(*d), 0) + 1
        n_cur = {}
        for f in flags:
            n_cur[_sig_of(f)] = n_cur.get(_sig_of(f), 0) + 1
        old_names = {d[0] for d in old}
        names = {}
        for f in flags:
            names[f.get('name')] = names.get(f.get('name'), 0) + 1

        decisions = {}
        for f in flags:
            key = f.get('key') or decision_key(_page_id(f), f.get('why'))
            label = f"{f.get('name')}: {f.get('why')}"
            s = _sig_of(f)
            entry = {'since': today, 'occ': counter, 'label': label}
            if report is None:
                entry.update(status=HELD, reason='no_complete_read')
            elif n_old.get(s, 0):
                if n_cur[s] <= n_old[s] or n_cur[s] == 1:
                    entry.update(status=REPORTED, since=report['day'],
                                 via=report['incident_key'])
                else:
                    entry.update(status=HELD, reason='ambiguous_match')
            elif (_page_of(key) in unsure and names[f.get('name')] == 1
                  and f.get('name') in old_names):
                entry.update(status=REPORTED, since=report['day'],
                             via=report['incident_key'])
            else:
                summary['new'].append(label)
                continue
            counter += 1
            decisions[key] = entry
            summary['matched' if entry['status'] == REPORTED
                    else 'ambiguous'].append(label)
        boards[part] = {'decisions': decisions}

    state['next_occurrence'] = counter
    return state, summary


# ----------------------------------------------------------- inventory ----

INVENTORY_LABEL = ('Inventory: everything open on both boards right now, '
                   'including what was already reported. This is not the '
                   'next email.')


OWNER_WORK_LABEL = ('Owner work: for whoever holds the card. Listed here '
                    'only, never emailed.')


def inventory_view(client, now=None):
    """The read-only view behind /admin/board-tidy: every change the job
    would make and every decision that is open, labelled as an inventory,
    plus the owner work that is never emailed. Nothing is written (not the
    database, not the boards, not even the old state file carried across),
    nothing is sent."""
    now = now or datetime.now(timezone.utc)
    result = tidy(client, write=False, now=now)
    email = build_email(result)
    result['view'] = 'inventory'
    result['inventory'] = {'label': INVENTORY_LABEL,
                           'subject': email[0] if email else None,
                           'body': email[1] if email else None,
                           'owner_work': {
                               'label': OWNER_WORK_LABEL,
                               'items': [f"{w['name']}: {w['why']}"
                                         for part, _b in BOARDS
                                         for w in result[part]['owner_work']]}}
    state = settle_pending(peek_state(),
                           lambda key: stored_outcome(key, now))
    result['pending'], result['held'] = waiting_lists(state)
    if any(_needs_reconcile(state, p) for p, _b in BOARDS):
        result['migration'] = reconcile_legacy(
            result, state, now.date().isoformat())[1]
    return result


# ---------------------------------------------------------- scheduling ----

def state_path():
    """Where the state used to live on the persistent disk. Read once, only
    to carry an old file into the database; nothing writes it any more."""
    return os.path.join(os.path.dirname(bs.state_path()), STATE_FILENAME)


STATE_KEY = 'state:board_tidy'


def state_problem(state):
    """Why a saved state cannot be trusted, as a safe code, or None when it
    can. A piece of the wrong type would be read as "nothing remembered"
    further down, which is how a history gets lost quietly."""
    if not isinstance(state, dict):
        return 'state_not_object'
    bad = 'state_invalid_shape'
    if 'last_run_day' in state and not isinstance(state['last_run_day'], str):
        return bad
    if 'last_flags' in state and not isinstance(state['last_flags'], str):
        return bad
    if 'next_occurrence' in state and not _is_int(state['next_occurrence']):
        return bad
    if 'boards' in state:
        boards = state['boards']
        if not isinstance(boards, dict):
            return bad
        for board in boards.values():
            if not isinstance(board, dict):
                return bad
            if 'decisions' in board:
                decisions = board['decisions']
                if not isinstance(decisions, dict):
                    return bad
                for entry in decisions.values():
                    if not isinstance(entry, (dict, str)):
                        return bad
                    if (isinstance(entry, dict) and 'status' in entry
                            and (not isinstance(entry['status'], str)
                                 or entry['status'] not in STATUSES)):
                        return bad
            if 'failure' in board and not isinstance(board['failure'], dict):
                return bad
    if 'receipts' in state:
        receipts = state['receipts']
        if not isinstance(receipts, list):
            return bad
        for item in receipts:
            if not isinstance(item, dict):
                return bad
            if 'fixes' in item and not isinstance(item['fixes'], list):
                return bad
    return None


def load_state(path=None):
    """The saved state for the nightly run, and whether it can be trusted:
    (state, None), or (None, code).

    Three different things used to look the same. Nothing saved (and no old
    file) is a first run: ({}, None). A read that failed, or a saved value
    that is not a usable state, is NOT an empty history: (None, code), and
    the run must change nothing. An old on-disk file is still carried into
    the database, exactly once, when there is no row yet and the file holds
    a usable state. A code is a fixed word, never saved content or error
    text."""
    try:
        import app_state
        raw = app_state.get(STATE_KEY)
    except Exception:  # noqa: BLE001
        return None, 'state_read_failed'
    if raw is None:
        legacy = path or state_path()
        if not os.path.exists(legacy):
            return {}, None
        try:
            with open(legacy, encoding='utf-8') as f:
                obj = json.load(f)
        except Exception:  # noqa: BLE001
            return None, 'legacy_file_invalid'
        if state_problem(obj) is not None:
            return None, 'legacy_file_invalid'
        try:
            app_state.set_json(STATE_KEY, obj)
        except Exception:  # noqa: BLE001
            return None, 'legacy_carry_failed'
        return obj, None
    try:
        obj = json.loads(raw)
    except Exception:  # noqa: BLE001
        return None, 'state_not_json'
    problem = state_problem(obj)
    if problem:
        return None, problem
    return obj, None


def read_state(path=None):
    """The nightly state, or {} when there is none or it cannot be used. For
    tools and tests: the nightly run uses `load_state`, because {} here can
    also mean "could not tell". A file written before the state moved into
    the database is carried across the first time this runs (`path` names
    that file)."""
    state, _ = load_state(path)
    return state if state is not None else {}


def peek_state(path=None):
    """The saved state for a read-only view: the database row when there is
    one, else the old on-disk file exactly as it is. Unlike `read_state` it
    never carries that file into the database; the nightly run does that."""
    try:
        import app_state
        raw = app_state.get(STATE_KEY)
        if raw is None:
            with open(path or state_path(), encoding='utf-8') as f:
                got = json.load(f)
        else:
            got = json.loads(raw)
        return got if isinstance(got, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def write_state(state):
    """Save the nightly state. Failure is logged, never raised."""
    try:
        import app_state
        app_state.set_json(STATE_KEY, state)
    except Exception as e:  # noqa: BLE001
        print(f'[board-tidy] could not save state (non-fatal): {e}')


def run_scheduled(force=False, now=None):
    """The nightly entry. Once per UTC day, then quiet until tomorrow."""
    if not board_tidy_enabled():
        return {'skipped': True, 'why': 'BOARD_TIDY_ENABLED is off'}
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    state, problem = load_state()
    if problem:
        # An unreadable or unusable memory is not an empty one. Guessing
        # would re-send what was already told and then save the guess over
        # the real history, so nothing is edited, sent or saved tonight.
        print(f'[board-tidy] {today}: SKIPPED, the saved state could not be '
              f'trusted ({problem}); no edits, no email, state left as it '
              'was')
        return {'ok': False,
                'reason': f'saved state could not be trusted: {problem}',
                'state_problem': problem}
    if state.get('last_run_day') == today and not force:
        return {'skipped': True, 'why': f'already tidied {today}'}

    try:
        from notion_api import NotionClient
        client = NotionClient()
    except Exception as e:  # noqa: BLE001
        print(f'[board-tidy] Notion unavailable, not tidying: {e}')
        return {'ok': False, 'reason': f'Notion client unavailable: {e}'}

    result = tidy(client, write=True, now=now)
    n_changed = (len(result['cards']['changed'])
                 + len(result['roadmap']['changed']))
    n_flags = len(result['cards']['flags']) + len(result['roadmap']['flags'])
    n_owner = (len(result['cards']['owner_work'])
               + len(result['roadmap']['owner_work']))
    state = settle_pending(state, lambda key: stored_outcome(key, now))
    state, migration = reconcile_legacy(result, state, today)
    plan = plan_report(result, state, today)
    print(f"[board-tidy] {today}: changed {n_changed}, flagged {n_flags} "
          f"({len(plan['new_flags'])} new), owner work {n_owner}, "
          f"github={result['github']}"
          + ('' if result['ok'] else f", INCOMPLETE: {result['reason']}"))

    email = build_email(result, plan)
    status, via, reason = NEW, None, None
    if email:
        via = report_incident_key(today, email, plan['identities'])
        outcome = None
        try:
            from notifications import send_alert_email
            outcome = send_alert_email(email[0], email[1], kind='report',
                                       incident_key=via, now=now)
        except Exception as e:  # noqa: BLE001
            print(f'[board-tidy] email failed (non-fatal): {e}')
        status, reason = delivery_status(outcome, via, now)
        if status == NEW:
            print('[board-tidy] the outbox did not take the email; it goes '
                  'out with the next one')
        elif reason == UNKNOWN:
            print('[board-tidy] could not confirm what the outbox did with '
                  'the email; keeping its key and checking again before '
                  'anything is rebuilt')
    boards = remember(plan, status, via, reason=reason)
    new_state = dict(state, last_run_day=today, last_changed=n_changed,
                     boards=boards, next_occurrence=plan['next_occurrence'])
    receipts = remember_receipts(plan, status, via, today, reason=reason)
    if receipts:
        new_state['receipts'] = receipts
    else:
        new_state.pop('receipts', None)
    if not any(b.get('legacy') for b in boards.values()):
        new_state.pop('last_flags', None)
    write_state(new_state)

    pending, held = waiting_lists(new_state)
    result.update(emailed=(status == REPORTED),
                  outbox={'status': (_outbox_name(status, reason)
                                     if email else None),
                          'incident_key': via},
                  pending=pending, held=held)
    if migration is not None:
        result['migration'] = migration
    if held:
        print(f'[board-tidy] {len(held)} item(s) held for a person to look '
              'at, never resent; see /admin/board-tidy')
    return result
