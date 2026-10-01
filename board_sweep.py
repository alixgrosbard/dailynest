"""Board sweep — after a deploy, make the boards say what is actually live.

WHY THIS EXISTS

Auto-deploy is off and deploys are batched, so a merge is not live. The
protocol therefore has two moments: the work merges, and later somebody
ships a pile of it. The second moment is where the boards go stale,
because flipping them is a chore assigned to "whoever ships" and nobody
is reminded.

On the night of 2026-09-20 a deploy carried four cards' worth of work and
every one of those cards still read `Merged -- waiting to ship`
afterwards. The founder flipped them by hand. That is the chore this
module removes.

WHAT IT DOES

Two flips, and only these two:

  Cursor Tasks   `Where it is`  `Merged` -> `Live`
  Production Log `Status`       `Merged`                    -> `Live`
                                 (older rows: `Verifying`    -> `Verified`)

Both move a row TOWARDS live and nothing else is ever written, so the
sweep cannot move a board backwards and cannot damage a field a person
set. Re-running is a no-op: a row it flipped no longer matches the query
that selects work to flip.

THE INPUT IS THE DEPLOYED COMMIT, AND ONLY THAT

`RENDER_GIT_COMMIT` is the SHA Render checked out for the running
process. It is the same value `/health` prints, read first-hand instead
of over HTTP -- this code runs INSIDE the thing that restarted, so it has
no reason to ask anybody. "A deploy happened" is exactly "that SHA is not
the one we last swept", which is why the marker on the persistent disk is
the whole trigger. No cron drift, no polling another box, and a restart
that is not a deploy (a crash, a scale event) changes nothing because the
SHA is the same.

MATCHING, AND THE REFUSAL TO GUESS

A Production Log row records its SHAs, so the question is answerable:
is every recorded commit an ancestor of the deployed one? That is
`git merge-base --is-ancestor`, and it is proof rather than inference.

A Cursor Tasks card records no commit at all -- it carries the PR link.
So the card is bridged to git through its PR number, matched against the
only two commit-subject shapes this repo produces for a merged PR:

    Merge pull request #490 from ...      (merge commit)
    Allow exact source context ... (#482)  (squash)

Anything else -- no link, a link that is not a PR, a PR number that
appears in no subject, a PR number claimed by two commits -- is LEFT
ALONE and named in the report. A board that lies confidently is worse
than one that is behind, so every uncertain case costs a glance and
never a wrong flip.

Three verdicts do the work, and the difference between the last two is
the point:

  live      every recorded commit is an ancestor of the deployed SHA
  not_live  a commit exists in the repo but is not in the deploy yet
  unknown   a commit the repo cannot resolve at all

`unknown` is common and benign on Render, whose checkout is SHALLOW: a
commit older than the graft point is simply absent from the graph, and
asking about its ancestry would answer "no" for a change that has been
live for weeks. So a shallow repo is deepened once per process before
anything is judged, and if that fails the report says `history: shallow`
rather than letting absence read as "not shipped". This is the same
doctrine as `production_log_audit`: never report an answer we did not
earn.

WHAT IT WILL NOT DO

It never creates a Production Log row. The valuable half of a row is the
plain-English "what a parent would notice", which takes understanding the
change; a generated row would make the log look complete while saying
nothing. `production_log_audit` already names what shipped with nothing
written down, and under the live-only rule that auditor is measured
against the deployed commit too.
"""

import os
import re
import subprocess

# The two boards this touches. Nothing else is ever written.
CURSOR_TASKS_DB = '3bd4f2f9-9ec5-80d9-aa98-e9b886d68761'
PRODUCTION_LOG_DB = '48bcff01-715c-4a9e-a511-b1b083b98561'

# The only transitions that exist. Both move towards live.
CARD_FIELD = 'Where it is'
CARD_FROM = 'Merged'
CARD_TO = 'Live'
# The labels were renamed on 2026-09-23 (founder: "just say Merged, Live").
# A session running older instructions can still write the old wording, and
# Notion quietly re-creates the option when it does, so the old name is still
# read as "merged". It is never written.
CARD_FROM_NAMES = frozenset({CARD_FROM, 'Merged — waiting to ship'})

ROW_FIELD = 'Status'
# A row is written the day its change MERGES, at `Merged`, and flips to
# `Live` once the deployed commit carries it (founder 2026-09-27: "note
# what's merged then change status when it is live"). Rows written under
# the older rule start at `Verifying`; they still flip, to `Verified`.
ROW_FROM = 'Merged'
ROW_TO = 'Live'
ROW_TRANSITIONS = {ROW_FROM: ROW_TO, 'Verifying': 'Verified'}

STATE_FILENAME = 'board_sweep_state.json'

# A sweep that would write more than this stops early and does NOT record
# the deploy as swept, so the next tick carries on where it left off. It
# exists for the one-off backlog (hundreds of rows accumulated before this
# module was written), not for a normal deploy, which moves a handful.
DEFAULT_MAX_WRITES = 150

# Render checks out shallow. Deepen far enough to cover months of history
# the first time we need it; a failure is reported, never papered over.
DEEPEN_COMMITS = 800

# A SHA as it appears in a `Commit` field: 7-40 hex characters standing
# alone. Bounded at both ends so `#192`, a date, or a long hex-looking
# word inside prose cannot match. Same shape production_log_audit uses.
_SHA_RE = re.compile(r'(?<![0-9a-zA-Z])([0-9a-f]{7,40})(?![0-9a-zA-Z])')

# A GitHub pull request link, which is what a card puts in `Link`.
_PR_URL_RE = re.compile(
    r'github\.com/[^/\s]+/[^/\s]+/pull/(\d+)', re.IGNORECASE)

# The two commit-subject shapes this repo produces when a PR lands.
# Anchored, so "Revert ... (#500)" claims 500 and not the PR it reverts.
_MERGE_SUBJECT_RE = re.compile(r'^Merge pull request #(\d+)(?![0-9])')
_SQUASH_SUBJECT_RE = re.compile(r'\(#(\d+)\)\s*$')

# Git's own revert body line: `This reverts commit <full sha>.`
_REVERTS_RE = re.compile(r'This reverts commit ([0-9a-f]{40})', re.IGNORECASE)

# Set once per process by `ensure_history`, so a deploy deepens at most one
# time however many ticks run against it.
_HISTORY_STATE = {'checked': False, 'depth': 'unknown'}

# Resolved commit SHAs, remembered for the life of the process. Positive
# answers only -- see `resolve_commit`.
_RESOLVED = {}


def board_sweep_enabled():
    """BOARD_SWEEP_ENABLED — kill switch, unset = ON.

    On by default because the whole point is that nobody has to remember;
    a switch that must be found and flipped would reproduce the chore. Set
    to `0` and the tick returns before it reads anything, which is the
    rollback if the sweep ever flips a card it should not have.

    SUNSET: permanent kill switch. Keep it so a bad sweep can be stopped
    from the Render dashboard without a deploy.
    """
    raw = (os.environ.get('BOARD_SWEEP_ENABLED') or '').strip().lower()
    if raw == '':
        return True
    return raw in ('1', 'true', 'yes', 'on')


def deployed_commit():
    """The SHA the running process was deployed from, or ''.

    Render injects `RENDER_GIT_COMMIT`. This is the same value `/health`
    reports, read from the environment rather than over HTTP because this
    code runs inside the deployed process itself.
    """
    return (os.environ.get('RENDER_GIT_COMMIT') or '').strip().lower()


def state_path():
    """Where the last-swept marker used to live on the persistent disk.

    Read once, only to carry an old marker into the database; nothing here
    writes it any more. `board_tidy` still keeps its own state file in the
    same folder and finds the folder through this.
    """
    db_path = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
    root = os.path.dirname(db_path) or '/var/data'
    return os.path.join(root, STATE_FILENAME)


STATE_KEY = 'board_sweep:last_swept'


def read_state():
    """The marker, or {} when there is none or it cannot be read.

    An unreadable marker means "we have not swept this deploy", which
    costs one extra idempotent pass and never a missed one. A marker
    written to the old file before it moved into the database is carried
    across the first time this runs.
    """
    try:
        import app_state
        app_state.migrate_legacy_json_file(STATE_KEY, state_path())
        got = app_state.get_json(STATE_KEY, {})
        return got if isinstance(got, dict) else {}
    except Exception:
        return {}


def write_state(deployed, run_at, extra=None):
    """Record this deploy as swept. Failure is logged, never raised.

    A marker we could not write means the next tick sweeps again, which
    is harmless because every flip is idempotent.
    """
    payload = {'last_swept_commit': deployed, 'last_run_at': run_at}
    payload.update(extra or {})
    try:
        import app_state
        app_state.set_json(STATE_KEY, payload)
        return True
    except Exception as e:
        print(f"[board-sweep] could not record the swept deploy: {e}")
        return False


# ---------------------------------------------------------------- git ----

def _git(args, repo_dir=None, timeout=60):
    """Run one git command. Returns (stdout, None) or (None, reason)."""
    try:
        out = subprocess.run(
            ['git'] + list(args),
            cwd=repo_dir or os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True, timeout=timeout)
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


def _is_shallow(repo_dir=None):
    out, _ = _git(['rev-parse', '--is-shallow-repository'], repo_dir=repo_dir,
                  timeout=20)
    return (out or '').strip() == 'true'


def _commit_count(repo_dir=None):
    """How many commits this checkout can actually see. 0 if it cannot say."""
    out, _ = _git(['rev-list', '--count', 'HEAD'], repo_dir=repo_dir,
                  timeout=30)
    try:
        return int((out or '0').strip())
    except ValueError:
        return 0


def ensure_history(repo_dir=None, deepen=DEEPEN_COMMITS):
    """Get enough history that ancestry is answerable. Once per process.

    Render checks out SHALLOW. On a shallow graph an old-but-live commit
    is simply absent, and `--is-ancestor` would answer "no" for a change
    that has been on the site for weeks -- the one way this module could
    lie. It does not lie, because an unresolvable commit reads `unknown`
    and its row is left alone; but a permanently shallow checkout means
    the backlog can never drain, so getting real history is the whole
    difference between a sweep that works and one that only ever abstains.

    `--unshallow` first, because `--deepen` on a repo with thousands of
    commits leaves it shallow anyway and there is no depth that is
    reliably "enough". `--deepen` is the fallback for when unshallow is
    refused.

    Returns 'full', 'deepened' (more history than before, still not all),
    or 'shallow' (no more than we started with). ALWAYS logs the commit
    count before and after plus any git complaint, because the first live
    run reported `history=shallow` with no error at all and there was no
    way to tell a refused fetch from one that quietly did nothing.
    """
    if _HISTORY_STATE['checked']:
        return _HISTORY_STATE['depth']
    _HISTORY_STATE['checked'] = True

    if not _is_shallow(repo_dir):
        _HISTORY_STATE['depth'] = 'full'
        return 'full'

    before = _commit_count(repo_dir)
    _, why = _git(['fetch', '--unshallow', '--quiet'], repo_dir=repo_dir,
                  timeout=600)
    if why:
        _, why2 = _git(['fetch', f'--deepen={int(deepen)}', '--quiet'],
                       repo_dir=repo_dir, timeout=300)
        why = f'unshallow: {why}; deepen: {why2}' if why2 else f'{why} (deepen worked)'

    after = _commit_count(repo_dir)
    still_shallow = _is_shallow(repo_dir)
    if not still_shallow:
        depth = 'full'
    elif after > before:
        depth = 'deepened'
    else:
        depth = 'shallow'

    print(f"[board-sweep] history: {before} -> {after} commits, "
          f"shallow={still_shallow}, result={depth}"
          + (f" | git said: {why}" if why else ""))
    if depth == 'shallow':
        print("[board-sweep] no more history than we started with, so any "
              "commit older than this checkout reads as unknown and its "
              "row is left alone. Nothing is flipped on a guess.")

    _HISTORY_STATE['depth'] = depth
    return depth


def resolve_commit(sha, repo_dir=None):
    """The full SHA this repo resolves `sha` to, or '' if it cannot.

    Positive answers are remembered for the life of the process: git
    objects are immutable, so a commit that resolved once always will.
    A MISS is never cached, because `ensure_history` can deepen a shallow
    checkout and make a previously-absent commit resolvable -- caching the
    miss would freeze in the wrong answer, which for this module means
    leaving a live row at Verifying forever.
    """
    if not sha:
        return ''
    key = (repo_dir or '', sha.lower())
    hit = _RESOLVED.get(key)
    if hit:
        return hit
    out, _ = _git(['rev-parse', '--verify', '--quiet', f'{sha}^{{commit}}'],
                  repo_dir=repo_dir, timeout=20)
    full = (out or '').strip().lower()
    if full:
        _RESOLVED[key] = full
    return full


def commit_exists(sha, repo_dir=None):
    """Can this repo resolve that SHA to a commit at all?"""
    return bool(resolve_commit(sha, repo_dir=repo_dir))


def is_ancestor(sha, deployed, repo_dir=None):
    """Is `sha` contained in `deployed`? Returns True/False/None.

    None means git could not answer (either commit unresolvable), which
    the callers treat as `unknown` rather than as `not_live`.
    """
    if not sha or not deployed:
        return None
    if not commit_exists(sha, repo_dir) or not commit_exists(deployed, repo_dir):
        return None
    try:
        out = subprocess.run(
            ['git', 'merge-base', '--is-ancestor', sha, deployed],
            cwd=repo_dir or os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    if out.returncode == 0:
        return True
    if out.returncode == 1:
        return False
    return None


def _ask_github(question, *args):
    """Let GitHub answer what this checkout cannot. None on any failure.

    Deployed on Render, this module has a ONE-COMMIT checkout that cannot
    be deepened from inside the running process: `fetch --unshallow` there
    does nothing and reports no error, so every sweep since this shipped
    logged `history=shallow`, moved nothing, and left the boards to be
    updated by hand. Git is still asked first and always wins; this is only
    reached when it says it cannot tell, and a failure here leaves the row
    exactly as unknown as it already was.
    """
    try:
        import board_sweep_github as gh
        if not gh.available():
            return None
        return getattr(gh, question)(*args)
    except Exception as e:  # noqa: BLE001
        print(f"[board-sweep] GitHub fallback unavailable (non-fatal): {e}")
        return None


# The deployed commit's whole history, read from GitHub once per deploy
# when this checkout is shallow. {deployed sha: DeployIndex}. Before this,
# every row cost one compare call (two with the revert guard) against a
# 60-call budget, so the 2026-09-30 sweep placed ~30 of ~700 waiting rows
# and logged "moved 1 ... left 697 alone".
_DEPLOY_INDEX = {}


class DeployIndex:
    """Every commit reachable from one deployed commit, from GitHub.

    A commit found here IS in the deploy. A commit missing from here is
    provably NOT in the deploy only when the listing is `complete`
    (it reached the root commit); otherwise a miss means "don't know".
    """

    def __init__(self, deployed, commits, complete):
        self.deployed = (deployed or '').lower()
        self.complete = bool(complete)
        self.parent = {}
        self.message = {}
        self._by7 = {}
        for sha, first, message in commits:
            self.parent[sha] = first
            self.message[sha] = message
            self._by7.setdefault(sha[:7], []).append(sha)

    def __len__(self):
        return len(self.parent)

    def matches(self, sha):
        """Every full SHA in the deploy that `sha` (7-40 hex) could mean."""
        sha = (sha or '').lower()
        if len(sha) < 7:
            return []
        return [f for f in self._by7.get(sha[:7], []) if f.startswith(sha)]

    def contains(self, sha):
        """True / False / None (ambiguous prefix, or incomplete and absent)."""
        found = self.matches(sha)
        if len(found) == 1:
            return True
        if len(found) > 1:
            return None
        return False if self.complete else None

    def revert_index(self):
        index = {}
        for sha, message in self.message.items():
            for m in _REVERTS_RE.finditer(message or ''):
                index.setdefault(m.group(1).lower(), sha)
        return index

    def pr_index(self):
        """{pr: [sha, ...]} along the first-parent spine, like build_pr_index."""
        index, seen, sha = {}, set(), self.deployed
        while sha and sha in self.parent and sha not in seen:
            seen.add(sha)
            subject = (self.message.get(sha) or '').split('\n', 1)[0]
            n = _pr_in_subject(subject)
            if n is not None:
                index.setdefault(n, []).append(sha)
            sha = self.parent.get(sha)
        return index


def load_deploy_index(deployed):
    """Read the deployed history from GitHub once; None if we cannot."""
    deployed = (deployed or '').lower()
    if not deployed:
        return None
    if deployed in _DEPLOY_INDEX:
        return _DEPLOY_INDEX[deployed]
    got = _ask_github('deploy_history', deployed)
    if not got or not got.get('commits'):
        return None
    idx = DeployIndex(deployed, got['commits'], got.get('complete'))
    if idx.matches(deployed) != [deployed]:
        # The listing must start at the deploy itself, or it answers a
        # different question.
        return None
    print(f"[board-sweep] read {len(idx)} commits of deploy history from "
          f"GitHub in {got.get('pages')} pages, complete={idx.complete}"
          + (f" ({got.get('why')})" if got.get('why') else ''))
    if idx.complete:
        _DEPLOY_INDEX.clear()
        _DEPLOY_INDEX[deployed] = idx
    return idx


def _deploy_index(deployed):
    return _DEPLOY_INDEX.get((deployed or '').lower())


def is_ancestor_anywhere(sha, deployed, repo_dir=None):
    """`is_ancestor`, then the deploy history, then GitHub's compare."""
    got = is_ancestor(sha, deployed, repo_dir=repo_dir)
    if got is not None:
        return got
    idx = _deploy_index(deployed)
    if idx is not None:
        got = idx.contains(sha)
        if got is not None:
            return got
    return _ask_github('is_ancestor', sha, deployed)


def sha_liveness(sha, deployed, repo_dir=None):
    """'live' | 'not_live' | 'missing' | 'unknown' for one commit.

    'missing' is a commit the COMPLETE deployed history does not hold:
    merged after this deploy, never on main, or not a real commit at all.
    The row is left alone either way; the word tells a person to look.
    """
    got = is_ancestor(sha, deployed, repo_dir=repo_dir)
    if got is None:
        idx = _deploy_index(deployed)
        if idx is not None:
            got = idx.contains(sha)
            if got is False:
                return 'missing'
        if got is None:
            got = _ask_github('is_ancestor', sha, deployed)
    if got is True:
        return 'live'
    if got is False:
        return 'not_live'
    return 'unknown'


def build_revert_index(deployed, repo_dir=None):
    """{reverted full sha: the commit that reverted it} inside the deploy.

    One `git log` for the whole history instead of one per commit we ask
    about, which matters: a backlog sweep asks about several hundred.

    Returns {} when nothing was reverted or the log cannot be read. An
    empty index can only make the sweep LESS conservative, so it is paired
    with the per-commit fallback in `reverted_in` rather than trusted as
    the only answer.
    """
    # Record separator \x1e, field separator \x1f, because a commit BODY is
    # multi-line by definition: splitting the log on newlines would strand
    # the "This reverts commit" line in a chunk with no SHA in front of it,
    # and the revert would silently go unseen.
    out, _ = _git(['log', deployed, '--format=%x1e%H%x1f%b',
                   '--grep=This reverts commit'],
                  repo_dir=repo_dir, timeout=120)
    index = {}
    for chunk in (out or '').split('\x1e'):
        sha, _, body = chunk.partition('\x1f')
        sha = sha.strip().lower()
        if not sha:
            continue
        for m in _REVERTS_RE.finditer(body):
            index.setdefault(m.group(1).lower(), sha)
    # A one-commit checkout has no bodies to read, so this guard would
    # silently never fire while the GitHub fallback makes flips happen --
    # a guard that cannot fire is worse than no guard, because the report
    # still reads as if it ran. Ask GitHub for the recent landings instead.
    if not index and _is_shallow(repo_dir):
        idx = _deploy_index(deployed)
        if idx is not None and idx.complete:
            # The whole deployed history is already in hand: every revert,
            # not just the last 200 landings, and no extra call.
            return idx.revert_index()
        recent = _ask_github('recent_commits', deployed)
        for sha, message in (recent or []):
            for m in _REVERTS_RE.finditer(message or ''):
                index.setdefault(m.group(1).lower(), (sha or '').lower())
    return index


def reverted_in(sha, deployed, repo_dir=None, revert_index=None):
    """The commit that `git revert`ed this one inside the deploy, or None.

    "In the deploy" and "still doing something" are different questions,
    and Verified claims the second. A commit that landed and was then
    reverted is an ancestor of the deployed SHA exactly like one that
    survived, so ancestry alone would call an undone change confirmed.

    Git writes `This reverts commit <full sha>.` into the body of a
    revert, which is what this reads -- from a prebuilt index when the
    caller has one, otherwise with its own log.

    It is a BEST-EFFORT guard and only ever makes the sweep more
    conservative: a hand-written undo (a fix that quietly removes the
    code, a restore PR) carries no such line and is not caught here, which
    is why a found revert LEAVES THE ROW ALONE for a person rather than
    setting `Reverted` itself. Marking a row Reverted is a claim about
    intent, and this only sees a commit.
    """
    if not sha or not deployed:
        return None
    full = resolve_commit(sha, repo_dir=repo_dir)
    if not full:
        idx = _deploy_index(deployed)
        found = idx.matches(sha) if idx is not None else []
        if len(found) == 1:
            full = found[0]
    if not full:
        # The revert index is keyed by FULL sha, and a `Commit` field
        # usually carries a short one. Without this, a shallow checkout
        # cannot expand it and every revert lookup answers "not reverted".
        full = (_ask_github('resolve_commit', sha) or '').lower()
    if not full:
        return None
    if revert_index is not None:
        return revert_index.get(full)
    out, _ = _git(['log', deployed, '--format=%H',
                   f'--grep=This reverts commit {full}'],
                  repo_dir=repo_dir, timeout=60)
    hits = [h.strip() for h in (out or '').splitlines() if h.strip()]
    return hits[0] if hits else None


# ------------------------------------------------- Production Log rows ----

def shas_in_commit_field(text):
    """Every SHA recorded in one `Commit` value, in the order written.

    Tolerates the shapes really in use: `a92c700 + 859c75d (PR #192)`, a
    bare SHA, `n/a (no code change)` (which yields none), and prose like
    `settings only: fleet switch` (also none).
    """
    seen, out = set(), []
    for m in _SHA_RE.finditer(str(text or '')):
        s = m.group(1).lower()
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def commit_field_verdict(text, deployed, repo_dir=None, revert_index=None):
    """Is the change this row records live? -> (verdict, detail).

    Verdicts: 'live', 'not_live', 'unknown', 'no_commit'.

    EVERY recorded SHA must be live, because a row routinely records the
    several commits one change took ("26f4e28 + c817d50 + dd24240"). One
    of them missing from the deploy means the change is only half on the
    site, and half-live is not Verified.

    A single unresolvable SHA makes the whole row `unknown` even when its
    siblings are live: the unresolvable one could be the half that never
    shipped, and we do not flip on a maybe.
    """
    shas = shas_in_commit_field(text)
    if not shas:
        return 'no_commit', 'no commit code recorded'

    live, not_live, missing, unknown = [], [], [], []
    for sha in shas:
        got = sha_liveness(sha, deployed, repo_dir=repo_dir)
        {'live': live, 'not_live': not_live, 'missing': missing,
         'unknown': unknown}[got].append(sha)

    if not_live:
        return 'not_live', f"not in the deploy yet: {', '.join(not_live)}"
    if missing:
        return 'not_in_history', (
            f"not anywhere in the deployed history: {', '.join(missing)} "
            f"(merged after this deploy, never on main, or not a real "
            f"commit) — a person should check this row's Commit field")
    if unknown:
        return 'unknown', f"this checkout cannot resolve: {', '.join(unknown)}"

    for sha in live:
        undone = reverted_in(sha, deployed, repo_dir=repo_dir,
                             revert_index=revert_index)
        if undone:
            return 'reverted_later', (
                f"{sha} shipped but {undone[:7]} reverted it — a person "
                f"should say whether this row is Reverted")

    return 'live', f"all in the deploy: {', '.join(live)}"


# --------------------------------------------------- Cursor Tasks cards ----

def pr_number_from_link(url):
    """The PR number in a card's `Link`, or None.

    A card that links to an issue, a Notion page, a branch, or nothing at
    all yields None and is left alone.
    """
    m = _PR_URL_RE.search(str(url or ''))
    return int(m.group(1)) if m else None


def _pr_in_subject(subject):
    """The PR number a commit subject claims, or None.

    Only the two shapes this repo produces. The squash form is anchored to
    the end so `Revert "Foo (#482)" (#500)` claims 500 -- the revert's own
    PR -- and never the one it undid.
    """
    s = str(subject or '').strip()
    m = _MERGE_SUBJECT_RE.match(s)
    if m:
        return int(m.group(1))
    m = _SQUASH_SUBJECT_RE.search(s)
    return int(m.group(1)) if m else None


def build_pr_index(ref, repo_dir=None):
    """{pr_number: [sha, ...]} for every PR that landed in `ref`'s history.

    One `git log` over the first-parent spine, which is one step per thing
    that landed -- a PR merge or a squash -- so both shapes are covered and
    the dozen commits inside a PR are not walked.

    The sweep calls this with the DEPLOYED commit, which makes the index
    self-proving: a PR in it is live by construction, no ancestry question
    to ask and no network to depend on. It is called a second time with
    `origin/main` only to tell a card whose PR merged after this deploy
    ('not live yet') from one we simply cannot place ('unknown') -- a
    difference that changes the report's wording and never a flip.

    Returns (index, None) or (None, reason). Never ({}, None) on failure,
    so a caller cannot mistake an outage for "no PRs found" and start
    calling every card unknown.
    """
    raw, why = _git(
        ['log', ref, '--first-parent', '--format=%H\x1f%s'],
        repo_dir=repo_dir, timeout=120)
    if raw is None:
        return None, why
    index = {}
    for line in raw.splitlines():
        sha, _, subject = line.partition('\x1f')
        n = _pr_in_subject(subject)
        if n is not None and sha.strip():
            index.setdefault(n, []).append(sha.strip().lower())
    return index, None


def card_verdict(link, live_index, deployed, repo_dir=None, main_index=None,
                 revert_index=None):
    """Is the work on this card live? -> (verdict, detail).

    Verdicts: 'live', 'not_live', 'unknown', 'ambiguous', 'reverted_later',
    'no_pr_link'. Only 'live' is ever a flip.

    `live_index` is built from the deployed commit, so membership IS the
    proof. `main_index` is optional colour: it separates "merged, waiting
    for the next deploy" from "we cannot place this PR at all".

    Two commits claiming one PR number is 'ambiguous' and never a flip. It
    happens here -- PRs 30 and 251 are each claimed twice on main -- and
    the honest answer is that we cannot tell which one the card means.
    """
    n = pr_number_from_link(link)
    if n is None:
        return 'no_pr_link', 'no pull request link on the card'

    shas = (live_index or {}).get(n) or []
    if shas:
        if len(shas) > 1:
            return 'ambiguous', (f"PR #{n} is claimed by {len(shas)} commits: "
                                 f"{', '.join(s[:7] for s in shas)}")
        undone = reverted_in(shas[0], deployed, repo_dir=repo_dir,
                             revert_index=revert_index)
        if undone:
            return 'reverted_later', (
                f"PR #{n} landed as {shas[0][:7]} but {undone[:7]} reverted "
                f"it — a person should say where this card belongs")
        return 'live', f'PR #{n} landed as {shas[0][:7]}, in the deploy'

    if main_index and n in main_index:
        landed = (main_index[n] or [''])[0]
        return 'not_live', (f'PR #{n} landed as {landed[:7]}, merged but not '
                            f'in this deploy')

    # A one-commit checkout builds an EMPTY index, so every card lands
    # here and the whole board reads as unplaceable. Ask GitHub which
    # commit this pull request merged as, then the same ancestry question.
    landed = (_ask_github('pr_landed_sha', n) or '').lower()
    if landed:
        undone = reverted_in(landed, deployed, repo_dir=repo_dir,
                             revert_index=revert_index)
        if undone:
            return 'reverted_later', (
                f"PR #{n} landed as {landed[:7]} but {undone[:7]} reverted "
                f"it — a person should say where this card belongs")
        contained = is_ancestor_anywhere(landed, deployed, repo_dir=repo_dir)
        if contained is True:
            return 'live', f'PR #{n} landed as {landed[:7]}, in the deploy'
        if contained is False:
            return 'not_live', (f'PR #{n} landed as {landed[:7]}, merged but '
                                f'not in this deploy')
        return 'unknown', (f'PR #{n} landed as {landed[:7]} but we could not '
                           f'tell whether this deploy carries it')
    return 'unknown', f'PR #{n} is not on main under a subject we read'


# ------------------------------------------------------------- sweeping ----

def _left_alone(name, url, verdict, detail):
    return {'name': name, 'url': url, 'verdict': verdict, 'why': detail}


def _read_board(client, db_id):
    """Every row of one board, or (None, why it could not be read).

    Returns None rather than [] on failure, so an outage can never be
    mistaken for "that board had nothing waiting" -- which would read as a
    clean sweep of a board we never actually opened.
    """
    try:
        return client.query_database_pages(db_id), None
    except Exception as e:
        return None, str(e)


def sweep(client, deployed=None, repo_dir=None, write=False,
          max_writes=DEFAULT_MAX_WRITES, run_at=None, branch='origin/main'):
    """Flip what the deployed commit proves, leave the rest, report both.

    `client` is a `notion_api.NotionClient`. `write=False` is a dry read
    that names every flip it would make and changes nothing -- that is the
    report to look at first.

    Returns a dict that always carries `ok`. When `ok` is False nothing was
    written and `reason` says why; the caller must not record the deploy as
    swept, so the next tick tries again.
    """
    deployed = (deployed or deployed_commit() or '').strip().lower()
    result = {
        'ok': False, 'reason': None, 'deployed': deployed, 'write': bool(write),
        'history': 'unknown', 'capped': False,
        'cards': {'checked': 0, 'moved': [], 'left': []},
        'rows': {'checked': 0, 'moved': [], 'left': []},
    }
    if not deployed:
        result['reason'] = ('RENDER_GIT_COMMIT is unset, so nothing here '
                            'knows which commit is live')
        return result

    result['history'] = ensure_history(repo_dir=repo_dir)
    # One bounded call budget per sweep, so a board with hundreds of
    # unplaceable rows cannot turn into hundreds of API calls.
    _ask_github('reset_call_budget')
    if result['history'] == 'shallow':
        try:
            import board_sweep_github as _gh
            result['asked_github'] = bool(_gh.available())
        except Exception:  # noqa: BLE001
            result['asked_github'] = False
        if not result.get('asked_github'):
            print('[board-sweep] this checkout has no usable history AND no '
                  'GITHUB_TOKEN to ask instead, so every row will read as '
                  'unknown and nothing can ever be flipped. Set GITHUB_TOKEN '
                  'on the web service.')

    # A shallow checkout cannot answer "is this commit in the deploy" for
    # anything but the deploy itself. Read the whole deployed history from
    # GitHub once, so every row and card is placed without a call each.
    index = None
    if result['history'] == 'shallow' or not commit_exists(
            deployed, repo_dir=repo_dir):
        index = load_deploy_index(deployed)
    result['deploy_history'] = (
        {'commits': len(index), 'complete': index.complete}
        if index is not None else None)

    if not commit_exists(deployed, repo_dir=repo_dir) and index is None:
        if not _ask_github('resolve_commit', deployed):
            result['reason'] = (f'this checkout cannot resolve the deployed '
                                f'commit {deployed[:12]}')
            return result

    # Everything a flip rests on comes out of the DEPLOYED commit's own
    # history, which is always present -- it is what this process was
    # checked out from. No network, no branch ref, nothing that can go
    # stale between the deploy and this tick.
    live_index, why = build_pr_index(deployed, repo_dir=repo_dir)
    if live_index is None and index is not None:
        live_index = index.pr_index()
    if live_index is None:
        result['reason'] = f'could not read the deploy history ({why})'
        return result
    # On a one-commit checkout this index is legitimately EMPTY rather than
    # unreadable. The deploy history read above fills it from the same
    # first-parent spine; without that, every card falls through to the
    # per-card GitHub lookup in `card_verdict`.
    if not live_index and index is not None:
        live_index = index.pr_index()

    # Best-effort colour only: it lets a card whose PR merged after this
    # deploy say so instead of reading as unplaceable. A failure here
    # costs a word in the report and never a wrong flip, so it is not a
    # reason to refuse to sweep.
    _git(['fetch', 'origin', branch.partition('/')[2] or 'main', '--quiet'],
         repo_dir=repo_dir, timeout=120)
    main_index, _ = build_pr_index(branch, repo_dir=repo_dir)
    result['main_ref'] = 'read' if main_index is not None else 'unavailable'

    # One log for every revert in the deploy, instead of one question per
    # commit -- a backlog sweep asks about several hundred.
    revert_index = build_revert_index(deployed, repo_dir=repo_dir)
    result['reverts_seen'] = len(revert_index)

    writes = 0

    # The two boards are read INDEPENDENTLY. One being unreadable -- not
    # shared with the integration, a Notion outage -- must not stop the
    # other from being swept, because the work it can prove is still work
    # it should do. The run is still `ok=False` and still records no
    # marker, so it retries until both boards answer: a partial pass is
    # reported as partial, never as a clean sweep.
    problems = []

    # ---- Cursor Tasks: merged and waiting -> on the site ----------------
    cards, why = _read_board(client, CURSOR_TASKS_DB)
    if cards is None:
        cards = []
        result['cards']['error'] = why
        problems.append(f'could not read Cursor Tasks: {why}')

    for card in cards:
        props = card.get('properties') or {}
        if (props.get(CARD_FIELD) or '') not in CARD_FROM_NAMES:
            continue
        result['cards']['checked'] += 1
        name = card.get('title') or props.get('Name') or '(untitled)'
        verdict, detail = card_verdict(
            props.get('Link'), live_index, deployed, repo_dir=repo_dir,
            main_index=main_index, revert_index=revert_index)
        if verdict != 'live':
            result['cards']['left'].append(
                _left_alone(name, card.get('url'), verdict, detail))
            continue
        if write:
            if writes >= max_writes:
                result['capped'] = True
                result['cards']['left'].append(_left_alone(
                    name, card.get('url'), 'deferred',
                    'this run hit its write cap; the next one picks it up'))
                continue
            try:
                client.set_db_property(card['id'], CARD_FIELD, CARD_TO,
                                       prop_type='select')
                writes += 1
            except Exception as e:
                result['cards']['left'].append(_left_alone(
                    name, card.get('url'), 'write_failed', str(e)))
                continue
        result['cards']['moved'].append(
            {'name': name, 'url': card.get('url'), 'why': detail})

    # ---- Production Log: merged -> live (legacy verifying -> verified) --
    rows, why = _read_board(client, PRODUCTION_LOG_DB)
    if rows is None:
        rows = []
        result['rows']['error'] = why
        problems.append(f'could not read the Production Log: {why}')

    for row in rows:
        props = row.get('properties') or {}
        row_to = ROW_TRANSITIONS.get(props.get(ROW_FIELD) or '')
        if not row_to:
            continue
        result['rows']['checked'] += 1
        name = row.get('title') or props.get('What') or '(untitled)'
        verdict, detail = commit_field_verdict(
            props.get('Commit'), deployed, repo_dir=repo_dir,
            revert_index=revert_index)
        if verdict != 'live':
            result['rows']['left'].append(
                _left_alone(name, row.get('url'), verdict, detail))
            continue
        if write:
            if writes >= max_writes:
                result['capped'] = True
                result['rows']['left'].append(_left_alone(
                    name, row.get('url'), 'deferred',
                    'this run hit its write cap; the next one picks it up'))
                continue
            try:
                client.set_db_property(row['id'], ROW_FIELD, row_to,
                                       prop_type='select')
                writes += 1
            except Exception as e:
                result['rows']['left'].append(_left_alone(
                    name, row.get('url'), 'write_failed', str(e)))
                continue
        result['rows']['moved'].append(
            {'name': name, 'url': row.get('url'), 'why': detail})

    # One line per kind of "left alone", so a backlog run reads as a list
    # of what a person must look at, not 700 lines to scroll.
    for board in ('cards', 'rows'):
        counts = {}
        for item in result[board]['left']:
            counts[item['verdict']] = counts.get(item['verdict'], 0) + 1
        result[board]['left_by_verdict'] = counts

    result['ok'] = not problems
    result['reason'] = '; '.join(problems) or None
    result['writes'] = writes
    if run_at:
        result['run_at'] = run_at
    return result


def should_sweep(deployed, state):
    """Has this deploy already been swept? -> (run_it, why_not).

    The whole trigger. A restart that is not a deploy carries the same
    SHA, so this returns False and the tick makes no Notion calls at all.
    """
    if not deployed:
        return False, 'RENDER_GIT_COMMIT is unset'
    if (state or {}).get('last_swept_commit') == deployed:
        return False, f'already swept {deployed[:12]}'
    return True, None


# How long the sweep may be unable to finish before it says so out loud.
# This exists because the first failure was invisible for a month: it
# retried every twenty minutes, printed one line nobody reads, and the
# boards quietly went back to being updated by hand.
STUCK_ALERT_AFTER_HOURS = 6
STUCK_ALERT_EVERY_HOURS = 24
_STUCK = {'first_seen': None, 'last_alert': None, 'reason': None}


def _alert_if_stuck(reason, deployed, run_at):
    """Email the founder once when the sweep has been stuck for hours.

    A retry loop that never gives up and never speaks is indistinguishable
    from a job that is working. One note, then at most one a day, naming
    the reason in words that say what to click.
    """
    from datetime import datetime, timedelta, timezone
    try:
        now = datetime.now(timezone.utc)
        reason = str(reason or 'unknown')
        if _STUCK['reason'] != reason:
            _STUCK.update({'first_seen': now, 'last_alert': None,
                           'reason': reason})
        if _STUCK['first_seen'] is None:
            _STUCK['first_seen'] = now
        if now - _STUCK['first_seen'] < timedelta(hours=STUCK_ALERT_AFTER_HOURS):
            return False
        last = _STUCK['last_alert']
        if last and now - last < timedelta(hours=STUCK_ALERT_EVERY_HOURS):
            return False

        fix = ''
        if 'Could not find database' in reason or 'shared with your' in reason:
            fix = ('Fix: open that board in Notion, hit the ... menu, '
                   'Connections, and add the DailyNest integration.')
        elif 'GITHUB_TOKEN' in reason or 'history' in reason:
            fix = ('Fix: set GITHUB_TOKEN on the web service so the sweep '
                   'can ask GitHub what the one-commit checkout cannot.')

        body = ('The job that keeps the Cursor Tasks and Production Log '
                'boards up to date has not been able to finish for over '
                f'{STUCK_ALERT_AFTER_HOURS} hours, so both boards are only '
                'as current as somebody made them by hand.\n\n'
                f'What it says: {reason}\n\n' + (fix + '\n\n' if fix else ''))
        from notifications import send_alert_email
        send_alert_email('[DailyNest] The Notion boards are not updating '
                         'themselves', body)
        _STUCK['last_alert'] = now
        print('[board-sweep] stuck for hours; founder notified')
        return True
    except Exception as e:  # noqa: BLE001 - the sweep must never crash
        print(f"[board-sweep] stuck alert failed (non-fatal): {e}")
        return False


def run_scheduled(force=False, write=True, repo_dir=None,
                  max_writes=DEFAULT_MAX_WRITES):
    """One tick. Cheap and silent unless the running commit changed.

    Records the deploy as swept only on a clean, uncapped run, so an
    outage or a half-drained backlog is retried rather than forgotten.
    """
    from datetime import datetime

    if not board_sweep_enabled():
        return {'skipped': True, 'why': 'BOARD_SWEEP_ENABLED is off'}

    deployed = deployed_commit()
    state = read_state()
    run_it, why_not = should_sweep(deployed, state)
    if not run_it and not force:
        return {'skipped': True, 'why': why_not, 'deployed': deployed}

    run_at = datetime.utcnow().isoformat() + 'Z'
    try:
        from notion_api import NotionClient
        client = NotionClient()
    except Exception as e:
        print(f"[board-sweep] Notion unavailable, not sweeping: {e}")
        return {'ok': False, 'reason': f'Notion client unavailable: {e}',
                'deployed': deployed, 'run_at': run_at}

    result = sweep(client, deployed=deployed, repo_dir=repo_dir, write=write,
                   max_writes=max_writes, run_at=run_at)

    moved = len(result['cards']['moved']) + len(result['rows']['moved'])
    left = len(result['cards']['left']) + len(result['rows']['left'])

    # Always say what was done, even on a partial run -- a board we could
    # not open does not erase the work on the one we could.
    print(f"[board-sweep] deploy {deployed[:12]}: moved {moved} "
          f"({len(result['cards']['moved'])} cards, "
          f"{len(result['rows']['moved'])} log rows), left {left} alone, "
          f"history={result['history']}"
          + (' (write cap hit, continuing next tick)'
             if result.get('capped') else ''))

    if not result.get('ok'):
        # Never a clean claim, and never a marker: this retries until every
        # board answers.
        print(f"[board-sweep] INCOMPLETE, will retry: {result.get('reason')}")
        _alert_if_stuck(result.get('reason'), deployed, run_at)
        return result

    if write and not result.get('capped'):
        write_state(deployed, run_at,
                    extra={'moved': moved, 'history': result['history']})
    return result
