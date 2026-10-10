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

Roadmap:
  * Status Shipped but `Done` unticked -> tick Done. That is the one
    rule the Roadmap protocol states outright.

Every changed card gets one appended line saying what changed and why.

The project list (2026-10-10, "Projects right now" on the What's
happening now page, which is a filtered Roadmap view):
  * A Roadmap row is on the list when its `Now` field is set. Cards link
    to their project through their `Project` field.
  * An AI touched a card in the last 3 days and its project is not on the
    list -> `Now` In progress (an active project never falls off).
  * Every linked card with a PR is Done and none is still in flight ->
    `Now` Merged, or Live (with `Live since` today) once all are Live.
  * `Who's on it` follows the tools named on the project's open cards.
  * On hold and Needs Alix are never changed: those are decisions.

WHAT IT ONLY REPORTS

Anything that is a judgement a person should make: a card waiting on the
founder for a month, a tool that says it is on a card nobody has touched
in three weeks, a card waiting on the founder whose PR already merged, a
Roadmap row ticked Done that is not Shipped or Killed, a Roadmap project
nobody has touched in a month, an AI working on a card that belongs to no
project (so it is missing from her list), a project on her list with no
main page, a project on her list as In progress that has not moved in two
weeks. Those go in the email, not on the board.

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
changed something, or when the list of things that need her changed since
the last email; a quiet night sends nothing.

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

ROADMAP_ACTIVE = frozenset({'This Week', 'In progress', 'Building',
                            'Testing in Cowork'})
ROADMAP_STALE_DAYS = 30

# The project list ("Projects right now"): Roadmap `Now` field.
NOW_ACTIVE = 'In progress'
NOW_MERGED = 'Merged'
NOW_LIVE = 'Live'
NOW_DECISIONS = frozenset({'On hold', 'Needs Alix'})
RECENT_DAYS = 3             # an AI touched the card this recently = active
PROJECT_QUIET_DAYS = 14     # on her list as In progress, nothing moved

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


def _norm_id(page_id):
    return str(page_id or '').replace('-', '').strip().lower()


def _project_ids(props):
    """The Roadmap row ids a card's `Project` field points at."""
    raw = props.get('Project') or ''
    return [_norm_id(x) for x in str(raw).split(',') if _norm_id(x)]


def _names(raw):
    return sorted({x.strip() for x in str(raw or '').split(',') if x.strip()})


def _set(**fields):
    """Keyword shorthand for the Cursor Tasks fields this module writes."""
    types = {'Column': 'select', 'Where it is': 'select',
             "Who's on it": 'select', 'Status': 'status'}
    out = {}
    for key, value in fields.items():
        name = {'where': 'Where it is', 'who': "Who's on it"}.get(key, key)
        out[name] = (types[name], value)
    return out


# ------------------------------------------------------------ decisions ----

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
            return None, (f'waiting on you, but PR {number} was closed '
                          f'without merging on {when}')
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
                    f'waiting on you, but PR {number} already merged on '
                    f'{when}. Is anything still yours to do?')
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
            return None, (f'says {who} is on it, but nothing has changed '
                          f'in {age} days')

    if column == WAITING_COLUMN and age is not None and age >= WAITING_DAYS:
        return None, f'waiting on you for {age} days'

    return None, None


def decide_roadmap(props, last_edited, now):
    """(change, flag) for one Roadmap row. Pure."""
    status = props.get('Status') or ''
    done = props.get('Done') is True
    if status == 'Shipped' and not done:
        return {'set': {'Done': ('checkbox', True)},
                'why': 'it is marked Shipped'}, None
    if done and status not in ('Shipped', 'Killed'):
        return None, f'ticked Done but its status says {status or "nothing"}'
    age = days_since(last_edited, now)
    if status in ROADMAP_ACTIVE and not done and age is not None \
            and age >= ROADMAP_STALE_DAYS:
        return None, f'marked {status} but untouched for {age} days'
    return None, None


def card_is_active(props, last_edited, now):
    """An AI touched this card lately and it is still open."""
    column = props.get('Column') or ''
    who = props.get("Who's on it") or ''
    if (props.get('Where it is') or '') == HOW_TO:
        return False
    if column in CLOSED_COLUMNS or who in NOBODY or who == 'Alix herself':
        return False
    age = days_since(last_edited, now)
    return age is not None and age <= RECENT_DAYS


def decide_project(props, cards, last_edited, now):
    """(change, flag) for one Roadmap row's place on the project list. Pure.

    `cards` is [(props, last_edited)] for the Cursor Tasks cards whose
    `Project` points at this row. The change dict is {'set': {...},
    'why': str, 'note': bool}; `note` is False for a quiet field refresh
    so a project page is not filled with a line every night.
    """
    now_value = props.get('Now') or ''
    if props.get('Done') is True:
        return None, None
    active = [c for c, edited in cards if card_is_active(c, edited, now)]
    open_cards = [c for c, _ in cards
                  if (c.get('Column') or '') not in CLOSED_COLUMNS
                  and (c.get('Where it is') or '') != HOW_TO]
    tools = sorted({c.get("Who's on it") for c in open_cards
                    if (c.get("Who's on it") or '') not in NOBODY})

    if not now_value:
        if active:
            fields = {'Now': ('select', NOW_ACTIVE)}
            if tools:
                fields["Who's on it"] = ('multi_select', tools)
            return {'set': fields, 'note': True,
                    'why': 'an AI is working on it, so it is back on '
                           'your project list'}, None
        return None, None

    if now_value in NOW_DECISIONS or now_value == NOW_LIVE:
        flag = None
        if not props.get('Source page'):
            flag = 'on your list but has no main page'
        return None, flag

    # In progress or Merged: follow the cards.
    with_pr = [c for c, _ in cards if bs.pr_number_from_link(c.get('Link'))
               is not None and (c.get('Column') or '') != 'Parked']
    if with_pr and not open_cards and all(
            (c.get('Column') or '') == 'Done' for c in with_pr):
        wheres = {(c.get('Where it is') or '') for c in with_pr}
        if wheres == {'Live'}:
            return {'set': {'Now': ('select', NOW_LIVE),
                            'Live since': ('date', now.date().isoformat())},
                    'note': True,
                    'why': 'every pull request for it is on the site'}, None
        if wheres <= {'Live', 'Merged'} and now_value != NOW_MERGED:
            return {'set': {'Now': ('select', NOW_MERGED)}, 'note': True,
                    'why': 'every pull request for it has merged'}, None

    if tools and tools != _names(props.get("Who's on it")):
        return {'set': {"Who's on it": ('multi_select', tools)},
                'note': False,
                'why': "who's on it, from its open cards"}, None

    if not props.get('Source page'):
        return None, 'on your list but has no main page'
    age = days_since(last_edited, now)
    if (now_value == NOW_ACTIVE and not active and age is not None
            and age >= PROJECT_QUIET_DAYS):
        return None, (f'on your list as In progress, but nothing has '
                      f'moved in {age} days')
    return None, None


def orphan_card_flag(props, last_edited, now):
    """An AI is on this card and it belongs to no project."""
    if card_is_active(props, last_edited, now) and not _project_ids(props):
        return ("an AI is working on it, but it isn't linked to a project, "
                "so it isn't on your list")
    return None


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
    if where == HOW_TO:
        return False
    if column == 'Parked':
        return where == 'Merged'
    if column == 'Done':
        return where in NOT_MERGED or where == 'Merged'
    return True


def _apply(client, row, change, today, write, writes, max_writes, bucket,
           name):
    """Write one change. A change with `note` False leaves no line."""
    entry = {'name': name, 'url': row.get('url'), 'why': change['why'],
             'set': {k: v[1] for k, v in change['set'].items()}}
    if change.get('note') is False:
        entry['quiet'] = True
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
    if change.get('note') is False:
        return writes + 1, False
    try:
        moved = ', '.join(f'{k} = {v}' for k, v in entry['set'].items())
        client.update_page_content(
            row['id'], f'**Board tidy, {today}:** {moved}, because '
                       f'{change["why"]}.')
    except Exception:  # noqa: BLE001 - the move stands without its note
        pass
    return writes + 1, False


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
    result = {
        'ok': True, 'reason': None, 'write': bool(write), 'capped': False,
        'cards': {'checked': 0, 'changed': [], 'flags': []},
        'roadmap': {'checked': 0, 'changed': [], 'flags': []},
        'projects': {'checked': 0, 'changed': [], 'flags': []},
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

    cards, why = bs._read_board(client, CURSOR_TASKS_DB)
    cards_ok = cards is not None
    if cards is None:
        problems.append(f'could not read Cursor Tasks: {why}')
        cards = []
    cards_by_project = {}
    for card in cards:
        props = card.get('properties') or {}
        name = card.get('title') or props.get('Name') or '(untitled)'
        result['cards']['checked'] += 1
        for pid in _project_ids(props):
            cards_by_project.setdefault(pid, []).append(
                (props, card.get('last_edited_time')))
        orphan = orphan_card_flag(props, card.get('last_edited_time'), now)
        if orphan:
            result['projects']['flags'].append(
                {'name': name, 'url': card.get('url'), 'why': orphan})
        pr = (_pr_facts(props.get('Link'), deployed, repo_dir=repo_dir)
              if _needs_pr(props) else None)
        change, flag = decide_card(props, card.get('last_edited_time'), pr,
                                   now)
        if flag:
            result['cards']['flags'].append(
                {'name': name, 'url': card.get('url'), 'why': flag})
        if change:
            writes, capped = _apply(client, card, change, today, write,
                                    writes, max_writes,
                                    result['cards']['changed'], name)
            result['capped'] = result['capped'] or capped

    rows, why = bs._read_board(client, ROADMAP_DB)
    if rows is None:
        problems.append(f'could not read the Roadmap: {why}')
        rows = []
    for row in rows:
        props = row.get('properties') or {}
        name = row.get('title') or props.get('Task') or '(untitled)'
        result['roadmap']['checked'] += 1
        change, flag = decide_roadmap(props, row.get('last_edited_time'), now)
        if flag:
            result['roadmap']['flags'].append(
                {'name': name, 'url': row.get('url'), 'why': flag})
        if change:
            writes, capped = _apply(client, row, change, today, write,
                                    writes, max_writes,
                                    result['roadmap']['changed'], name)
            result['capped'] = result['capped'] or capped
        # The project list. A board we could not read (cards) means we
        # cannot judge a project from its cards: report nothing for it.
        if cards_ok:
            result['projects']['checked'] += 1
            label = props.get('Short name') or name
            pchange, pflag = decide_project(
                props, cards_by_project.get(_norm_id(row.get('id')), []),
                row.get('last_edited_time'), now)
            if pflag:
                result['projects']['flags'].append(
                    {'name': label, 'url': row.get('url'), 'why': pflag})
            if pchange:
                writes, capped = _apply(client, row, pchange, today, write,
                                        writes, max_writes,
                                        result['projects']['changed'], label)
                result['capped'] = result['capped'] or capped

    result['writes'] = writes
    if problems:
        result['ok'] = False
        result['reason'] = '; '.join(problems)
    return result


# ------------------------------------------------------------- the email ----

def flags_fingerprint(result):
    """Stable hash of what needs the founder, so a repeat stays quiet."""
    items = sorted(f"{f['name']}|{f['why']}"
                   for part in ('cards', 'roadmap', 'projects')
                   for f in result.get(part, {}).get('flags', []))
    return hashlib.sha256('\n'.join(items).encode('utf-8')).hexdigest()


def build_email(result, last_fingerprint=None):
    """(subject, body) for the founder, or None on a quiet night.

    Sends when something changed, when a board could not be read, or when
    the list of things that need her is different from the last email.
    The same list two nights running is not news.
    """
    projects = result.get('projects') or {'changed': [], 'flags': []}
    # A quiet refresh (who's on it) is bookkeeping, not news.
    changed = (result['cards']['changed'] + result['roadmap']['changed']
               + [c for c in projects['changed'] if not c.get('quiet')])
    flags = (result['cards']['flags'] + result['roadmap']['flags']
             + projects['flags'])
    fingerprint = flags_fingerprint(result)
    new_flags = bool(flags) and fingerprint != last_fingerprint
    if not changed and not new_flags and result.get('ok'):
        return None

    lines = []
    if not result.get('ok'):
        lines.append(f"Couldn't check everything: {result.get('reason')}")
        if 'Cursor Tasks' in str(result.get('reason')):
            lines.append('Fix: open Cursor Tasks in Notion, the ... menu, '
                         'Connections, and add the DailyNest integration.')
        lines.append('')
    if changed:
        lines.append('I fixed these:')
        for c in changed:
            err = f" (couldn't save: {c['error']})" if c.get('error') else ''
            lines.append(f"- {c['name']}: {c['why']}{err}")
        lines.append('')
    if flags:
        lines.append('These need you to decide, so I left them alone:')
        for f in flags:
            lines.append(f"- {f['name']}: {f['why']}")
        lines.append('')
    if result.get('github') not in ('ok',):
        lines.append("I couldn't ask GitHub about pull requests tonight, so "
                     "no card was moved for a merge or a close.")
    lines.append('Nothing was deleted. Every change has a note on its card or project.')

    n_fix = len([c for c in changed if not c.get('error')])
    subject = (f'[DailyNest] Board tidy: fixed {n_fix}, '
               f'{len(flags)} for you')
    return subject, '\n'.join(lines).strip() + '\n'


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
    n_changed = sum(len(result[k]['changed'])
                    for k in ('cards', 'roadmap', 'projects'))
    n_flags = sum(len(result[k]['flags'])
                  for k in ('cards', 'roadmap', 'projects'))
    print(f"[board-tidy] {today}: changed {n_changed}, flagged {n_flags}, "
          f"github={result['github']}"
          + ('' if result['ok'] else f", INCOMPLETE: {result['reason']}"))

    email = build_email(result, state.get('last_flags'))
    sent = False
    if email:
        try:
            from notifications import send_alert_email
            send_alert_email(email[0], email[1], kind='report',
                             incident_key=f'board-tidy:{today}')
            sent = True
        except Exception as e:  # noqa: BLE001
            print(f'[board-tidy] email failed (non-fatal): {e}')

    new_state = dict(state, last_run_day=today, last_changed=n_changed)
    if sent:
        new_state['last_flags'] = flags_fingerprint(result)
    write_state(new_state)
    result['emailed'] = sent
    return result
