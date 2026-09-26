"""Production Log audit — did anything ship without being written down?

WHY THIS EXISTS

The standing rule (CLAUDE.md, AGENTS.md) is that every change to the product
gets a Production Log row the day it lands. Compliance depends on every
session remembering, and on 2026-08-28 an audit found three misses in two
days: two findings with no row at all, and -- worse -- one row still
claiming a fix that had not actually shipped.

The founder's stated recovery move is to run `git log`, cross-reference
Notion by date, and fill the gaps by hand. That is our chore, not hers.

WHAT IT DOES, AND DELIBERATELY DOES NOT DO

It compares what landed on `main` against the SHAs recorded in the
Production Log's `Commit` field, and drops ONE card on Cursor Tasks naming
what is unaccounted for. A person or an agent then writes the real rows.

It does NOT write Production Log rows itself. The valuable half of a row is
the plain-English "what a parent would notice / what is still not done",
which takes understanding the change. A generated row reading "Fix shipped:
3ca4f2f" would make the log LOOK complete while telling the founder
nothing -- strictly worse than a visible gap. Same failure shape as the
QA self-check that rendered a total outage as "all clear".

It NEVER edits or deletes a row somebody else wrote. The only page it may
touch is the audit card it created itself, found by its own marker, and
even then it only appends.

NEVER REPORT A FALSE ALL-CLEAR

Every "no gaps" answer must be one we actually earned. If git is
unreadable, or Notion is down, or the log query fails, this returns
`ok=False` with the reason -- it never coerces an outage into "0 missing".
That coercion is exactly the bug `QA_SELFCHECK_REPORTING_FIX` was written
to fix, and it is the only way an auditor can be actively harmful: a
broken checker that reads as a clean one.

MATCHING IS BY SHA, AND ONLY BY SHA

The `Commit` field is free text -- real values include `a92c700 + 859c75d
(PR #192)`, `f0a8a788`, and `n/a (no code change)`. We pull every hex token
out of it and compare prefixes both ways, so a row recording a short SHA
still covers the full one. A row that forgets to record its SHA reads as a
gap. That direction is on purpose: a false alarm costs a glance, a false
all-clear costs the thing this exists to catch.

THE UNIT IS WHAT LANDED ON MAIN, NOT EVERY COMMIT

Measured on this repo, 2026-08-28: four days carried 108 individual commits
but only 66 things actually landed on `main` (`--first-parent`), because
most arrive as a PR merge carrying a dozen commits. A Production Log row
covers the CHANGE, and records whichever SHAs the author had to hand --
usually branch commits, sometimes the merge, rarely all of them.

So auditing per commit would flag eleven of every twelve as missing and be
useless inside a week. The unit read from git is one first-parent step on
`main`, and it counts as recorded when ANY commit it introduced appears in
the log. That is why a merge is expanded to its members.

THE ALARM IS A DAY, NOT A CHANGE

Even per-unit was too noisy to be read: measured against the real board on
2026-08-28, three days of history flagged 25 of 66 units. Nearly all were
follow-ups to a change that DOES have a row -- "First day of school must
survive the night", then "Pin camp titles out of it", then "Match 10th
grade too" are three pushes and one row, and the row can only name one SHA.
There is nothing in git that says those three are one change. A card
crying wolf on 38% of the work would stop being read inside a week, which
would leave us worse off than no auditor.

So the ALARM is a day on which work landed and NOT ONE row was written.
That is unambiguous, it is exactly the protocol's own words ("write the row
the same day"), and it is the founder's own recovery move made automatic.

Days that did get rows still report their unmatched SHAs, but as a
SEPARATE, quieter list titled as what it is: probably covered by a row that
did not record its commit code. Never mixed into the alarm count.
"""

import os
import re
import subprocess

# The two boards. Production Log is READ ONLY here.
PRODUCTION_LOG_DB = '48bcff01-715c-4a9e-a511-b1b083b98561'
CURSOR_TASKS_DB = '3bd4f2f9-9ec5-80d9-aa98-e9b886d68761'

# Stamped in the card body so the next run can find its own card and append
# to it instead of starting a new one every night. Never matched against a
# card a human wrote.
CARD_MARKER = '<!-- production-log-audit -->'
CARD_TITLE = 'Changes that shipped with nothing written down'

DEFAULT_DAYS = 3
MAX_DAYS = 30
# Above this the card is a wall, not a to-do. We name the count honestly
# and list the newest few.
MAX_LISTED = 25
# How many merges we will expand into their member commits. One cheap git
# call each; the cap stops a 30-day audit from making hundreds. A merge we
# did not expand is matched on its own SHA only, which can only make it
# look MISSING, never covered -- so the cap costs false alarms, never a
# false all-clear.
MAX_EXPANSIONS = 150

# A SHA as it appears in the Commit field: 7-40 hex characters standing
# alone. Bounded at both ends so `#192` and a date do not match, and so a
# long hex-looking word inside prose does not either.
_SHA_RE = re.compile(r'(?<![0-9a-zA-Z])([0-9a-f]{7,40})(?![0-9a-zA-Z])')

# Paths whose changes explicitly do NOT need a Production Log row
# (CLAUDE.md, "What does NOT need an entry"): docs, memory files, agent and
# editor config. A commit touching ONLY these is not a gap.
_DOCS_ONLY_RE = re.compile(
    r'^(?:'
    r'docs/|memory/|\.cursor/|\.github/|\.claude/|'
    r'[^/]*\.md$|LICENSE$|\.gitignore$'
    r')', re.IGNORECASE)


def audit_enabled():
    """PRODUCTION_LOG_AUDIT_ENABLED (default OFF) — the scheduled run.

    OFF, the endpoint returns a 200 skip and nothing here executes. The
    on-demand admin view is deliberately NOT gated on this, so the audit
    can be read by hand before anyone decides to schedule it.

    SUNSET: this is a standing hygiene check, not a rollout — it retires
    only if the boards stop being the record of what shipped. Keep it as
    the never-run kill switch.
    """
    raw = (os.environ.get('PRODUCTION_LOG_AUDIT_ENABLED') or '')
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def clamp_days(value, default=DEFAULT_DAYS):
    """Days of history to audit, clamped so a typo cannot walk the repo."""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_DAYS, n))


def shas_in_commit_field(text):
    """Every SHA recorded in one Production Log `Commit` value.

    Tolerates the shapes really in use: `a92c700 + 859c75d (PR #192)`,
    a bare SHA, `n/a (no code change)` (which yields none).
    """
    return {m.group(1).lower() for m in _SHA_RE.finditer(str(text or ''))}


def sha_is_logged(sha, logged):
    """Is this commit recorded anywhere in the log?

    Prefix comparison BOTH ways, because a row may record a 7-character
    short SHA while git hands us the full 40, or the reverse.
    """
    s = (sha or '').lower()
    if not s:
        return False
    for other in logged:
        if s.startswith(other) or other.startswith(s):
            return True
    return False


def is_docs_only(paths):
    """True when every file the commit touched is exempt by the protocol.

    An EMPTY path list is not docs-only. We would rather flag a commit we
    could not read than quietly forgive it.
    """
    paths = [p for p in (paths or []) if p.strip()]
    if not paths:
        return False
    return all(_DOCS_ONLY_RE.match(p.strip()) for p in paths)


def parse_git_log(raw):
    """Parse the `git log` output this module asks for into commit dicts.

    Record separator is \\x1e and field separator \\x1f, so a commit subject
    containing any punctuation at all cannot break the parse.
    """
    commits = []
    for chunk in str(raw or '').split('\x1e'):
        chunk = chunk.strip('\n')
        if not chunk.strip():
            continue
        head, _, files = chunk.partition('\n')
        parts = head.split('\x1f')
        if len(parts) < 3:
            continue
        sha, date, subject = parts[0].strip(), parts[1].strip(), parts[2].strip()
        parents = parts[3].split() if len(parts) > 3 else []
        if not sha:
            continue
        commits.append({
            'sha': sha,
            'short': sha[:7],
            'date': date[:10],
            'subject': subject,
            # A merge has 2+ parents. This is the ONLY reliable tell:
            # since git 2.36 `--first-parent` shows the first-parent diff,
            # so a merge DOES list files and "no files" never fires.
            'is_merge': len(parents) > 1,
            'files': [f for f in files.split('\n') if f.strip()],
        })
    return commits


def _git(args, repo_dir=None, timeout=60):
    """Run one git command. Returns (stdout, None) or (None, reason).

    TZ is forced to UTC: `%cd` is rendered in the COMMITTER's local zone,
    and this repo mixes +00:00 and -04:00 commits from the same evening,
    so without this an ET-evening commit lands on the next UTC day and
    alarms as a day nobody wrote a row for.
    """
    env = dict(os.environ, TZ='UTC')
    try:
        out = subprocess.run(
            ['git'] + list(args),
            cwd=repo_dir or os.path.dirname(os.path.abspath(__file__)),
            env=env, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return None, 'git is not installed in this container'
    except subprocess.TimeoutExpired:
        return None, f'git timed out after {timeout}s'
    except Exception as e:
        return None, f'git could not run: {e}'
    if out.returncode != 0:
        why = (out.stderr or '').strip().splitlines()
        return None, f'git failed: {why[0] if why else "unknown error"}'
    return out.stdout, None


def expand_merge(sha, repo_dir=None):
    """The commits a merge introduced, and the files they touched.

    One call, formatted like the main log so the same parser reads it.
    Returns (member_shas, files) and falls back to just the merge itself
    when the range cannot be read — a unit we know less about can only
    look missing, never covered.
    """
    raw, why = _git(
        ['log', f'{sha}^1..{sha}', '--format=\x1e%H\x1f%cd\x1f%s\x1f%P',
         '--date=format-local:%Y-%m-%d',
         '--name-only'], repo_dir=repo_dir, timeout=30)
    if raw is None:
        return {sha.lower()}, []
    members, files = {sha.lower()}, set()
    for c in parse_git_log(raw):
        members.add(c['sha'].lower())
        files |= set(c['files'])
    return members, sorted(files)


def fetch_branch(branch='origin/main', repo_dir=None):
    """Refresh the branch ref before reading it. Returns None on success,
    or a reason string.

    The web service reads a checkout made at DEPLOY time, and deploys here
    are batched -- so without this, everything merged since the last deploy
    is invisible and the run reports a clean board. That is the exact false
    all-clear this module promises never to produce, so a failed fetch is a
    hard stop rather than a silent fallback to stale history.
    """
    remote, _, ref = str(branch or '').partition('/')
    if not ref:
        remote, ref = 'origin', (branch or 'main')
    _, why = _git(['fetch', remote, ref, '--quiet'], repo_dir=repo_dir,
                  timeout=90)
    if why:
        return (f'could not refresh {branch} ({why}) — refusing to audit '
                f'stale history')
    return None


def read_units(days, repo_dir=None, branch='origin/main', ceiling=None):
    """What actually landed on `branch` in the last `days`, or (None, why).

    `ceiling` narrows the walk to one commit's own history, and the caller
    passes the DEPLOYED commit there. Under the live-only rule (founder
    2026-09-20) the Production Log records what a customer can see, so
    "this shipped and nobody wrote it down" must be measured against the
    site rather than against `main` -- otherwise everything merged since
    the last batched deploy alarms as an unwritten row, which is not a
    miss, it is work correctly waiting for its deploy.

    The branch ref is still refreshed first, because the ceiling can be
    newer than a checkout made at deploy time.

    One unit per first-parent step: a PR merge, or a commit pushed straight
    to main. A merge carries its member commits, because that is where the
    SHAs a Production Log row records usually come from.

    Returns (units, None) or (None, 'why not') — never ([], None) on
    failure, so a caller cannot mistake an outage for a clean audit.
    """
    stale = fetch_branch(branch, repo_dir=repo_dir)
    if stale:
        return None, stale
    walk_from = (ceiling or branch)
    raw, why = _git(
        ['log', walk_from, '--first-parent', f'--since={int(days)} days ago',
         '--format=\x1e%H\x1f%cd\x1f%s\x1f%P',
         '--date=format-local:%Y-%m-%d', '--name-only'], repo_dir=repo_dir)
    if raw is None:
        return None, why

    units, expansions = [], 0
    for c in parse_git_log(raw):
        unit = dict(c)
        unit['shas'] = {c['sha'].lower()}
        if c.get('is_merge') and expansions < MAX_EXPANSIONS:
            expansions += 1
            members, files = expand_merge(c['sha'], repo_dir=repo_dir)
            unit['shas'] |= members
            unit['files'] = files
        units.append(unit)
    return units, None


# Kept as the single-commit reader the tests and any caller that wants raw
# commits still use. `read_units` is what the audit runs on.
def read_git_log(days, repo_dir=None, branch='origin/main'):
    """Individual non-merge commits, or (None, reason). See `read_units`
    for the unit the audit actually counts."""
    raw, why = _git(
        ['log', branch, '--no-merges', f'--since={int(days)} days ago',
         '--format=\x1e%H\x1f%cd\x1f%s\x1f%P',
         '--date=format-local:%Y-%m-%d', '--name-only'], repo_dir=repo_dir)
    if raw is None:
        return None, why
    return parse_git_log(raw), None


def logged_shas(rows):
    """Every SHA recorded across the Production Log rows handed in."""
    out = set()
    for row in rows or []:
        props = (row or {}).get('properties') or {}
        out |= shas_in_commit_field(props.get('Commit'))
    return out


def rows_by_day(rows):
    """{'YYYY-MM-DD': how many Production Log rows carry that date}.

    Read off the row's own `Date`, which is the day the author says the
    change landed — not Notion's created time, which would count a row
    written late as covering the day it was written.
    """
    out = {}
    for row in rows or []:
        props = (row or {}).get('properties') or {}
        day = str(props.get('Date') or '')[:10]
        if day:
            out[day] = out.get(day, 0) + 1
    return out


def days_with_no_row(units, day_counts):
    """Days where work landed on main and NOT ONE row was written.

    This is the alarm. Docs-only units do not make a day countable — a day
    spent entirely on documentation owes nothing.

    Returns [{'day', 'units': [...]}, ...], newest first.
    """
    by_day = {}
    for u in units or []:
        if is_docs_only(u.get('files')):
            continue
        by_day.setdefault(u.get('date') or '', []).append(u)
    out = [{'day': d, 'units': us}
           for d, us in by_day.items()
           if d and not (day_counts or {}).get(d)]
    out.sort(key=lambda x: x['day'], reverse=True)
    return out


def unit_is_logged(unit, logged):
    """A unit is written down when ANY commit it introduced is recorded.

    An author records whichever SHAs they had to hand — often one branch
    commit out of twelve, sometimes the merge. Requiring the exact one
    would flag almost everything.
    """
    for sha in (unit or {}).get('shas') or {(unit or {}).get('sha')}:
        if sha_is_logged(sha, logged):
            return True
    return False


def find_gaps(units, logged):
    """Units with no Production Log row, newest first.

    Docs-only units are exempt by the protocol and are reported separately
    rather than silently dropped, so the count is explainable.
    """
    gaps, skipped = [], []
    for u in units or []:
        if unit_is_logged(u, logged):
            continue
        (skipped if is_docs_only(u.get('files')) else gaps).append(u)
    return gaps, skipped


def build_card_body(missed_days, unmatched, days, checked, skipped_docs,
                    run_at):
    """The card a person or agent reads.

    Two lists, never merged. The ALARM is a day nobody wrote anything for.
    The quieter list is changes whose commit code is not in any row, which
    is usually a row that simply did not record it -- reported so it can be
    tidied, never counted as a miss.
    """
    n = len(missed_days)
    lines = [CARD_MARKER, '']
    if n:
        lines += [
            f"Work went out on {n} day{'' if n == 1 else 's'} in the last "
            f"{days} day{'' if days == 1 else 's'} with no Production Log "
            f"row written at all.",
            '',
            'Each of these days needs at least one row, in words Alix would '
            'say to a friend: what changed, and what a parent would notice. '
            'Write it, then tick the day off.',
            '',
        ]
        for d in missed_days[:MAX_LISTED]:
            us = d['units']
            lines.append(f"- [ ] **{d['day']}** — "
                         f"{len(us)} change{'' if len(us) == 1 else 's'}:")
            for u in us[:6]:
                lines.append(f"    - `{u['short']}` {u['subject']}")
            if len(us) > 6:
                lines.append(f"    - ...and {len(us) - 6} more that day.")
        if n > MAX_LISTED:
            lines.append(f"- ...and {n - MAX_LISTED} more days not listed.")
    else:
        lines.append('Every day that shipped work has at least one '
                     'Production Log row. Nothing to do.')

    if unmatched:
        lines += [
            '',
            '---',
            '',
            f"Separately, and NOT counted above: {len(unmatched)} "
            f"change{'' if len(unmatched) == 1 else 's'} landed on a day "
            f"that DID get rows, but their commit codes are not in any row. "
            f"Usually that means a row covers them and just did not record "
            f"the code. Worth a glance, not an alarm.",
            '',
        ]
        for u in unmatched[:MAX_LISTED]:
            lines.append(f"- `{u['short']}` ({u['date']}) — {u['subject']}")
        if len(unmatched) > MAX_LISTED:
            lines.append(f"- ...and {len(unmatched) - MAX_LISTED} more.")

    lines += [
        '',
        f"Checked {checked} change{'' if checked == 1 else 's'} that landed "
        f"on main. Skipped {skipped_docs} docs-only "
        f"change{'' if skipped_docs == 1 else 's'}, which the protocol "
        f"exempts.",
        '',
        f'Audited {run_at}.',
    ]
    return '\n'.join(lines)


def find_open_card(client, db_id=CURSOR_TASKS_DB):
    """This job's own open card, as (row_or_None, error_or_None).

    Identified by its exact title AND by not being Done. The body marker is
    the belt-and-braces check the caller applies before appending, so a
    human card that happens to share the title is never written into.

    A failed lookup returns an ERROR rather than None: read as "no card
    exists", a transient Notion error would create a second card, and every
    later run would split its appends between the two.
    """
    try:
        rows = client.query_database_pages(db_id) or []
    except Exception as e:
        return None, f'could not read the Cursor Tasks board: {e}'
    for row in rows:
        if (row.get('title') or '').strip() != CARD_TITLE:
            continue
        props = row.get('properties') or {}
        if (props.get('Column') or '').strip().lower() == 'done':
            continue
        return row, None
    return None, None


def audit(client, days=DEFAULT_DAYS, repo_dir=None, write=False, run_at='',
          ceiling=None):
    """Run the audit. Returns a result dict; never raises for the caller.

    `ok` is False whenever we could not actually establish the answer. A
    caller must treat `ok=False` as "unknown", never as "nothing missing".

    `ceiling` is the deployed commit. Unset, the audit falls back to
    `main` and SAYS SO in `measured_against`, because "shipped" and
    "merged" are different questions and a reader must not have to guess
    which one a clean answer came from.
    """
    days = clamp_days(days)
    result = {
        'ok': False, 'reason': None, 'days': days, 'checked': 0,
        'missing': 0, 'missed_days': [], 'unmatched': [],
        'skipped_docs': 0, 'gaps': [], 'wrote': None,
        'measured_against': (f'the live deploy {ceiling[:12]}' if ceiling
                             else 'main (the deployed commit was unreadable)'),
    }

    commits, why = read_units(days, repo_dir=repo_dir, ceiling=ceiling)
    if commits is None:
        result['reason'] = why
        return result
    result['checked'] = len(commits)

    try:
        rows = client.query_database_pages(PRODUCTION_LOG_DB)
    except Exception as e:
        result['reason'] = f'could not read the Production Log: {e}'
        return result

    logged = logged_shas(rows)
    gaps, skipped = find_gaps(commits, logged)
    missed_days = days_with_no_row(commits, rows_by_day(rows))
    missed_set = {d['day'] for d in missed_days}
    # A gap on a day that DID get rows is almost always a row that simply
    # did not record its commit code. Reported, never counted as a miss.
    unmatched = [{'sha': g['sha'], 'short': g['short'], 'date': g['date'],
                  'subject': g['subject']}
                 for g in gaps if g.get('date') not in missed_set]
    result.update({
        'ok': True,
        'missing': len(missed_days),
        'missed_days': [
            {'day': d['day'],
             'units': [{'sha': u['short'], 'subject': u['subject']}
                       for u in d['units']]}
            for d in missed_days],
        'unmatched': unmatched,
        'skipped_docs': len(skipped),
        'gaps': [{'sha': g['short'], 'date': g['date'],
                  'subject': g['subject']} for g in gaps],
    })

    # Only a real alarm earns a card. Unmatched SHAs alone are a tidy-up
    # note, and appending "Nothing to do" to a card titled "Changes that
    # shipped with nothing written down" every night is how a board stops
    # being read.
    if not write or not missed_days:
        return result

    body = build_card_body(missed_days, unmatched, days, len(commits),
                           len(skipped), run_at)
    try:
        existing, lookup_error = find_open_card(client)
        if lookup_error:
            raise RuntimeError(lookup_error)
        if existing and CARD_MARKER in (
                client.get_page_content(existing['id']) or ''):
            client.update_page_content(existing['id'], '\n---\n' + body)
            result['wrote'] = {'action': 'appended', 'url': existing.get('url')}
        else:
            page = client.create_database_page(
                CURSOR_TASKS_DB,
                {'Name': CARD_TITLE, 'Column': 'In progress', 'Lane': 'Cleanup'},
                markdown=body)
            result['wrote'] = {'action': 'created', 'url': page.get('url')}
    except Exception as e:
        # The audit itself succeeded; only the write failed. Say so rather
        # than reporting a clean run.
        result['ok'] = False
        result['reason'] = f'audit ran but the card could not be written: {e}'
    return result
