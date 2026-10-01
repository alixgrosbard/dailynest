"""Ask GitHub what a shallow checkout cannot answer.

The board sweep proves a Notion row is live by asking git one question:
is this commit contained in the commit the site is running? On Render that
question has never been answerable. The deployed checkout holds exactly ONE
commit, `fetch --unshallow` there is a no-op that reports no error, and so
every sweep since the feature shipped logged `history=shallow`, moved 0 and
left every row exactly where it was. The boards have been updated by hand
the whole time while a job insisted it had them covered.

Deepening cannot be made to work from inside the deployed process, so this
module stops trying and asks the one system that always knows: GitHub. It
answers the same three questions the sweep asks git, over the REST API,
with the token the blog publisher already uses:

  * does this SHA exist, and what is its full form
  * is this SHA contained in the deployed commit
  * which commit did pull request N land as

It is a FALLBACK and never a replacement. Git is asked first and its answer
always wins, because a local answer costs nothing and cannot be rate
limited. This is consulted only when git says it cannot tell.

Nothing here can flip a row on its own. Every answer is None when it cannot
be established -- no token, a network failure, a rate limit, a commit
GitHub does not have -- and the sweep's existing rule takes over: a row it
cannot place is left exactly as it is and reported. The failure mode is the
one this whole module exists to fix being no worse than it already was.
"""

import os
import time

import requests

GITHUB_API_BASE = 'https://api.github.com'
GITHUB_REPO = 'alixgrosbard/dailynest'

# One sweep asks about a handful of commits. These bounds exist so a bad
# day (a hanging API, a board with hundreds of unplaceable rows) costs
# seconds and a bounded number of calls, never a stuck worker.
TIMEOUT_SEC = 12
MAX_CALLS_PER_SWEEP = 60

# Answers are immutable once given: a commit's ancestry in a FIXED deployed
# commit cannot change, and a merged PR's merge commit never moves. So they
# are remembered for the life of the process and each question is asked at
# most once. A failure is never cached -- the next tick should try again.
_CACHE = {}
_CALLS = {'n': 0, 'window_started': 0.0}


def token():
    return (os.environ.get('GITHUB_TOKEN') or '').strip()


def available():
    """Can this module answer anything at all?"""
    return bool(token())


def reset_call_budget():
    """Start a fresh call budget. The sweep calls this once per run."""
    _CALLS['n'] = 0
    _CALLS['window_started'] = time.time()


def _spend_call():
    if _CALLS['n'] >= MAX_CALLS_PER_SWEEP:
        return False
    _CALLS['n'] += 1
    return True


def _get(path, budgeted=True):
    """GET one GitHub path -> (json, None) or (None, why).

    Every failure is a reason string, never an exception and never a
    partial answer: the caller must be able to tell "GitHub says no" from
    "we could not ask", because only the first is safe to act on.

    `budgeted=False` is for `deploy_history` only, which has its own page
    cap and must not starve (or be starved by) the per-question budget.
    """
    tok = token()
    if not tok:
        return None, 'no GITHUB_TOKEN on this service'
    if budgeted and not _spend_call():
        return None, f'call budget spent ({MAX_CALLS_PER_SWEEP} this sweep)'
    try:
        resp = requests.get(
            f'{GITHUB_API_BASE}{path}',
            headers={
                'Authorization': f'Bearer {tok}',
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2022-11-28',
            },
            timeout=TIMEOUT_SEC)
    except Exception as e:  # noqa: BLE001
        return None, f'request failed: {e}'
    if resp.status_code == 404:
        return None, 'not found'
    if resp.status_code in (403, 429):
        return None, f'rate limited or forbidden ({resp.status_code})'
    if resp.status_code >= 400:
        return None, f'http {resp.status_code}'
    try:
        return resp.json(), None
    except Exception:  # noqa: BLE001
        return None, 'unreadable response'


def resolve_commit(sha):
    """The full SHA GitHub resolves this to, or '' when it cannot say.

    A short SHA from a Notion `Commit` field resolves here exactly as it
    would locally, so a row written with an abbreviated hash is not
    penalised for it.
    """
    key = ('commit', (sha or '').lower())
    if key in _CACHE:
        return _CACHE[key]
    if not sha:
        return ''
    data, _ = _get(f'/repos/{GITHUB_REPO}/commits/{sha}')
    full = str(((data or {}).get('sha') or '')).lower()
    if full:
        _CACHE[key] = full
    return full


def is_ancestor(sha, deployed):
    """Is `sha` contained in `deployed`? True / False / None.

    None means we could not establish it, which the sweep treats as
    `unknown` and leaves alone. Never guess here: a False that is really a
    "don't know" would mark live work as not shipped.

    GitHub's compare answers this directly. Reading base=sha, head=deployed:
    `identical` and `behind` both mean the base is contained in the head;
    `ahead` and `diverged` mean it is not.
    """
    sha = (sha or '').lower()
    deployed = (deployed or '').lower()
    if not sha or not deployed:
        return None
    if sha == deployed:
        return True
    key = ('ancestor', sha, deployed)
    if key in _CACHE:
        return _CACHE[key]
    data, _ = _get(f'/repos/{GITHUB_REPO}/compare/{sha}...{deployed}')
    status = str(((data or {}).get('status') or '')).lower()
    if status in ('identical', 'behind'):
        answer = True
    elif status in ('ahead', 'diverged'):
        answer = False
    else:
        return None
    _CACHE[key] = answer
    return answer


def pr_landed_sha(number):
    """The commit pull request N landed as, or '' when we cannot say.

    Only a MERGED pull request has one. An open or closed-unmerged PR
    returns '' rather than a guess, so a card whose PR never landed is
    never read as live.
    """
    try:
        number = int(number)
    except (TypeError, ValueError):
        return ''
    key = ('pr', number)
    if key in _CACHE:
        return _CACHE[key]
    data, _ = _get(f'/repos/{GITHUB_REPO}/pulls/{number}')
    if not isinstance(data, dict) or not data.get('merged_at'):
        return ''
    landed = str(data.get('merge_commit_sha') or '').lower()
    if landed:
        _CACHE[key] = landed
    return landed


def pr_state(number):
    """What happened to pull request N -> (state, date, why).

    `state` is 'merged', 'open', 'closed' (closed without merging) or None
    when we could not ask; `date` is the merge or close day (YYYY-MM-DD).
    None is "unknown", never "not merged" -- the board tidy only acts on
    an answer GitHub actually gave. Open is not cached (it changes);
    merged and closed are.
    """
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None, '', 'not a PR number'
    key = ('pr_state', number)
    if key in _CACHE:
        return _CACHE[key]
    data, why = _get(f'/repos/{GITHUB_REPO}/pulls/{number}')
    if not isinstance(data, dict):
        return None, '', why or 'unreadable'
    if data.get('merged_at'):
        answer = ('merged', str(data['merged_at'])[:10], None)
    elif (data.get('state') or '') == 'closed':
        answer = ('closed', str(data.get('closed_at') or '')[:10], None)
    elif (data.get('state') or '') == 'open':
        return 'open', '', None
    else:
        return None, '', 'unexpected state'
    _CACHE[key] = answer
    # A merged PR's landing commit is the same answer `pr_landed_sha`
    # would fetch again; remember it so the liveness check costs nothing.
    landed = str(data.get('merge_commit_sha') or '').lower()
    if answer[0] == 'merged' and landed:
        _CACHE[('pr', number)] = landed
    return answer


# The revert guard reads commit BODIES. On a one-commit checkout `git log`
# has none to read, so the guard silently never fires -- and a guard that
# cannot fire while the fallback above makes flips happen would be a quiet
# widening of what gets marked live. These pages restore it: two calls, the
# most recent 200 landings, which is far more than one deploy's worth.
REVERT_SCAN_PAGES = 2
REVERT_SCAN_PER_PAGE = 100


def recent_commits(deployed, pages=REVERT_SCAN_PAGES):
    """[(sha, message), ...] back from `deployed`, or None if we cannot ask.

    None and [] mean different things and the caller must not confuse them:
    None is "we could not look", [] is "we looked and there are none".
    """
    deployed = (deployed or '').lower()
    if not deployed:
        return None
    key = ('recent', deployed, int(pages))
    if key in _CACHE:
        return _CACHE[key]
    out = []
    for page in range(1, int(pages) + 1):
        data, why = _get(
            f'/repos/{GITHUB_REPO}/commits?sha={deployed}'
            f'&per_page={REVERT_SCAN_PER_PAGE}&page={page}')
        if data is None:
            # A first page we could not read means we know nothing. A later
            # one means we have some, which is still a real answer.
            return out if out else None
        if not isinstance(data, list) or not data:
            break
        for item in data:
            sha = str((item or {}).get('sha') or '').lower()
            message = str((((item or {}).get('commit') or {})
                           .get('message')) or '')
            if sha:
                out.append((sha, message))
        if len(data) < REVERT_SCAN_PER_PAGE:
            break
    _CACHE[key] = out
    return out


# The whole history of the deployed commit, read ONCE per deploy.
#
# The per-question budget above (60 calls) was the reason the sweep moved
# almost nothing on 2026-09-30: one compare per SHA, plus one more to
# expand a short SHA for the revert guard, and ~700 rows waiting. The
# budget ran out about thirty rows in and everything after read "unknown".
# One paged listing of `commits?sha=<deployed>` answers the same question
# for every row at once: a commit is in the deploy exactly when it is in
# that list. ~4,100 commits today is ~42 calls, once per deploy, cached
# for the life of the process.
HISTORY_PER_PAGE = 100
HISTORY_MAX_PAGES = 120


def deploy_history(deployed, max_pages=HISTORY_MAX_PAGES):
    """Everything reachable from `deployed`, or None if we cannot ask.

    Returns {'commits': [(sha, first_parent, message), ...] newest first,
    'complete': bool, 'pages': n, 'why': reason-or-None}.

    `complete` is True only when the listing reached the root commit. A
    commit FOUND in the list is in the deploy whether or not the list is
    complete; a commit NOT found is only provably absent when it is. The
    caller must keep those two apart. Only a complete answer is cached --
    a partial one is retried by the next sweep.
    """
    deployed = (deployed or '').lower()
    if not deployed:
        return None
    key = ('history', deployed)
    if key in _CACHE:
        return _CACHE[key]
    commits, complete, why, pages = [], False, None, 0
    for page in range(1, int(max_pages) + 1):
        data, why = _get(
            f'/repos/{GITHUB_REPO}/commits?sha={deployed}'
            f'&per_page={HISTORY_PER_PAGE}&page={page}', budgeted=False)
        pages = page
        if data is None:
            break
        if not isinstance(data, list):
            why = 'unreadable response'
            break
        for item in data:
            item = item or {}
            sha = str(item.get('sha') or '').lower()
            if not sha:
                continue
            parents = item.get('parents') or []
            first = str(((parents[0] if parents else {}) or {})
                        .get('sha') or '').lower()
            message = str(((item.get('commit') or {}).get('message')) or '')
            commits.append((sha, first, message))
        if len(data) < HISTORY_PER_PAGE:
            complete, why = True, None
            break
    else:
        why = f'stopped at the {max_pages}-page cap'
    if not commits:
        return None
    answer = {'commits': commits, 'complete': complete, 'pages': pages,
              'why': why}
    if complete:
        _CACHE[key] = answer
    return answer
