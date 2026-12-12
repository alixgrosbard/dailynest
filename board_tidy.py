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
founder for a month, a tool that says it is on a card nobody has touched
in three weeks, a card waiting on the founder whose PR already merged, a
Roadmap row ticked Done that is not Shipped or Killed. Those go in the
email, not on the board. (Since 2026-10-12 the Roadmap is only the list of
projects for later, so a quiet Roadmap row is normal and is not reported.)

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
fixed a card, when a decision is new or has really changed (a different
PR, tool or status; never just one day older or a renamed card), or when
a board is newly unreadable. Each board's reported decisions and read
failure are remembered separately, and a board that could not be read
keeps its remembered list. Resolved decisions and recovered boards are
forgotten after a successful read even with no email, and nothing is
marked reported until the outbox takes the email.

Kill switch `BOARD_TIDY_ENABLED` (unset = ON). `/admin/board-tidy` reads
dry by default; `&execute=1` writes.

SUNSET: permanent kill switch. Keep it so a bad tidy can be stopped from
the Render dashboard without a deploy.
"""

import hashlib
import os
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
    `facts`, so the same card one day older is the same decision.
    """

    def __new__(cls, text, kind, *facts):
        self = super().__new__(cls, text)
        self.kind = kind
        self.facts = tuple(str(f) for f in facts)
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
    return 'other'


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
                              f'changed in {age} days', 'tool_stale', who)

    if column == WAITING_COLUMN and age is not None and age >= WAITING_DAYS:
        return None, Flag(f'waiting on you for {age} days', 'waiting_long')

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
        bucket.append(entry)
        return writes, False
    bucket.append(entry)
    try:
        moved = ', '.join(f'{k} = {v}' for k, v in entry['set'].items())
        client.update_page_content(
            row['id'], f'**Board tidy, {today}:** {moved}, because '
                       f'{change["why"]}.')
    except Exception:  # noqa: BLE001 - the move stands without its note
        pass
    return writes + 1, False


def _flag_entry(row, name, flag):
    return {'name': name, 'url': row.get('url'), 'why': str(flag),
            'id': row.get('id'),
            'key': decision_key(row.get('id') or row.get('url') or name,
                                flag)}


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
        return {'checked': 0, 'changed': [], 'flags': [], 'read': True,
                'error': None, 'error_kind': None, 'unsure': []}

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
            result['cards']['flags'].append(_flag_entry(card, name, flag))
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
            result['roadmap']['flags'].append(_flag_entry(row, name, flag))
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


# ------------------------------------------------------------- the email ----

BOARDS = (('cards', 'Cursor Tasks'), ('roadmap', 'the Roadmap'))


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _saved_board(state, part):
    """One board's remembered state, tolerant of anything malformed."""
    saved = _as_dict(_as_dict(_as_dict(state).get('boards')).get(part))
    decisions = {str(k): str(v)
                 for k, v in _as_dict(saved.get('decisions')).items()}
    failure = _as_dict(saved.get('failure'))
    out = {'decisions': decisions}
    if failure.get('category'):
        out['failure'] = {'category': str(failure['category']),
                          'since': str(failure.get('since') or '')}
    return out


def _page_of(key):
    """The page a remembered key belongs to (its first part)."""
    return str(key).split('|', 1)[0]


def _save_failed_key(c):
    """A fix that could not be saved is retried every night, so it is
    remembered like a decision: told once, forgotten when it saves."""
    sets = ','.join(f'{k}={v}' for k, v in sorted(c['set'].items()))
    return '|'.join([str(c.get('id') or c.get('url') or c.get('name')),
                     'save_failed', sets, error_category(c['error'])])


def plan_report(result, state=None, today=''):
    """What tonight's email should say and what to remember. Pure, no I/O.

    A decision is reported once; it is reported again only when its key
    changes (a different PR, tool or status), never because it is a day
    older. Each board is remembered on its own so an unreadable board
    keeps its list and coming back is not new work.
    """
    plan = {'changed': [], 'new_flags': [], 'still_waiting': 0,
            'still_unsaved': 0, 'new_failures': [], 'old_failures': [],
            'kept': {}, 'reported': {}}
    for part, board in BOARDS:
        info = _as_dict(result.get(part))
        saved = _saved_board(state, part)

        if info.get('read') is False:
            category = info.get('error_kind') or 'other'
            failure = {'part': part, 'board': board, 'category': category,
                       'why': info.get('error')}
            same = saved.get('failure', {}).get('category') == category
            plan['old_failures' if same else 'new_failures'].append(failure)
            plan['kept'][part] = saved
            plan['reported'][part] = {
                'decisions': dict(saved['decisions']),
                'failure': (saved['failure'] if same
                            else {'category': category, 'since': today})}
            continue

        # A card GitHub did not answer about is only half seen tonight: its
        # "PR closed" decision can vanish or read as a plain long wait. What
        # was already said about it stands until GitHub answers again.
        unsure = {str(page) for page in info.get('unsure') or []}
        saved_pages = {_page_of(k) for k in saved['decisions']}
        items = []   # (key, entry, is_flag)
        for f in info.get('flags') or []:
            key = f.get('key') or decision_key(
                f.get('id') or f.get('url') or f.get('name'), f.get('why'))
            items.append((key, f, True))
        for c in info.get('changed') or []:
            if c.get('error'):
                items.append((_save_failed_key(c), c, False))
            else:
                plan['changed'].append(c)

        tonight = set()
        fresh = {}
        for key, entry, is_flag in items:
            tonight.add(key)
            page = _page_of(key)
            reported = key in saved['decisions'] or (
                page in unsure and page in saved_pages)
            if reported:
                if is_flag:
                    plan['still_waiting'] += 1
                else:
                    plan['still_unsaved'] += 1
                continue
            fresh[key] = today
            plan['new_flags' if is_flag else 'changed'].append(entry)

        kept = {k: v for k, v in saved['decisions'].items()
                if k in tonight or _page_of(k) in unsure}
        plan['kept'][part] = {'decisions': kept}
        plan['reported'][part] = {'decisions': {**kept, **fresh}}
    return plan


def build_email(result, plan=None):
    """(subject, body) for the founder, or None on a quiet night.

    Sends when a card was fixed, when a decision is new or really changed,
    or when a board is newly unreadable. With no `plan` (the dry preview,
    which has no saved state) everything open is listed.
    """
    plan = plan_report(result) if plan is None else plan
    if not (plan['changed'] or plan['new_flags'] or plan['new_failures']):
        return None

    lines = []
    for f in plan['new_failures']:
        lines.append(f"Couldn't check everything: could not read "
                     f"{f['board']}: {f['why']}")
        if f['category'] == 'not_shared':
            lines.append(f"Fix: open {f['board']} in Notion, the ... menu, "
                         'Connections, and add the DailyNest integration.')
    for f in plan['old_failures']:
        lines.append(f"Still couldn't read {f['board']}. It is the same "
                     'problem I already told you about, so I kept its list '
                     'as it was.')
    if plan['new_failures'] or plan['old_failures']:
        lines.append('')
    if plan['changed']:
        lines.append('I fixed these cards:')
        for c in plan['changed']:
            err = f" (couldn't save: {c['error']})" if c.get('error') else ''
            lines.append(f"- {c['name']}: {c['why']}{err}")
        lines.append('')
    if plan['new_flags']:
        lines.append('These need you to decide, so I left them alone:')
        for f in plan['new_flags']:
            lines.append(f"- {f['name']}: {f['why']}")
        lines.append('')
    n = plan['still_waiting']
    if n == 1:
        lines.append('1 older decision is still waiting on you. Nothing '
                     'about it changed, so it is not listed again.')
    elif n:
        lines.append(f'{n} older decisions are still waiting on you. Nothing '
                     'about them changed, so they are not listed again.')
    n = plan['still_unsaved']
    if n == 1:
        lines.append("1 card I already told you about still couldn't be "
                     'saved.')
    elif n:
        lines.append(f"{n} cards I already told you about still couldn't be "
                     'saved.')
    if result.get('github') not in ('ok',):
        lines.append("I couldn't ask GitHub about pull requests tonight, so "
                     "no card was moved for a merge or a close.")
    lines.append('Nothing was deleted. Every change has a note on its card.')

    n_fix = len([c for c in plan['changed'] if not c.get('error')])
    subject = (f'[DailyNest] Board tidy: fixed {n_fix}, '
               f"{len(plan['new_flags'])} for you")
    return subject, '\n'.join(lines).strip() + '\n'


def outbox_accepted(outcome):
    """True only when the outbox durably took the email: `submitted` (sent)
    or `queued` (a stored row the retry job delivers)."""
    return (isinstance(outcome, dict) and bool(outcome.get('durable'))
            and outcome.get('status') in ('submitted', 'queued'))


def report_incident_key(today, email):
    """One outbox row per exact report. The outbox re-sends the STORED text
    of an existing key and never reads the new text, so a day-only key would
    tell a forced second run with different news that the old email went."""
    digest = hashlib.sha256(
        (email[0] + '\n' + email[1]).encode('utf-8')).hexdigest()[:16]
    return f'board-tidy:{today}:{digest}'


# ---------------------------------------------------------- scheduling ----

def state_path():
    """Where the state used to live on the persistent disk. Read once, only
    to carry an old file into the database; nothing writes it any more."""
    return os.path.join(os.path.dirname(bs.state_path()), STATE_FILENAME)


STATE_KEY = 'state:board_tidy'


def read_state(path=None):
    """The nightly state, or {} when there is none or it cannot be read.
    A file written before the state moved into the database is carried
    across the first time this runs (`path` names that file)."""
    try:
        import app_state
        app_state.migrate_legacy_json_file(STATE_KEY, path or state_path())
        got = app_state.get_json(STATE_KEY, {})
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
    state = read_state()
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
    plan = plan_report(result, state, today)
    print(f"[board-tidy] {today}: changed {n_changed}, flagged {n_flags} "
          f"({len(plan['new_flags'])} new), github={result['github']}"
          + ('' if result['ok'] else f", INCOMPLETE: {result['reason']}"))

    email = build_email(result, plan)
    accepted = False
    if email:
        try:
            from notifications import send_alert_email
            outcome = send_alert_email(
                email[0], email[1], kind='report',
                incident_key=report_incident_key(today, email))
            accepted = outbox_accepted(outcome)
            if not accepted:
                print('[board-tidy] the outbox did not take the email; '
                      'nothing is marked as reported')
        except Exception as e:  # noqa: BLE001
            print(f'[board-tidy] email failed (non-fatal): {e}')

    new_state = dict(state, last_run_day=today, last_changed=n_changed,
                     boards=plan['reported'] if accepted else plan['kept'])
    new_state.pop('last_flags', None)
    write_state(new_state)
    result['emailed'] = accepted
    return result
