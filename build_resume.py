"""A first letter must survive the clock.

Carly Braathen signed up 2026-09-06 at 4:16pm ET. Her first briefing was
built three times and mailed none of them. The 7:00 UTC pre-build ran for
175 minutes and was declared an orphan; the 12:00 UTC scheduled build
started again from an empty page; nothing that the first 175 minutes had
paid for survived. Kristin Pinnell (2026-09-02) is the same story at
1h55m, and the note in `CLAUDE.md` from that night already names the two
missing pieces: "cache the finished brief per family per day so a killed
build's retry reuses it, and a per-build time budget that ships the base
letter past the limit."

Three things live here, smallest first.

**1. The reason a first letter takes hours at all.** A first letter reads
back to May 1, which is up to 480 messages, and `_fetch_window_emails`
asked Gmail for their bodies ONE AT A TIME:

    return [email for email in (_email_from_id(mid) for mid in ids) if email]

Every message is a round trip, and a school PDF newsletter is a round trip
plus text extraction. Serially that is hours; six at a time it is minutes.
`fetch_in_order` runs the fetch concurrently and returns the results in the
SAME ORDER as the ids it was given, because the gather is newest-first and
every cap downstream (`cap_brief_emails`, `MAX_EMAILS`) slices by position.
googleapiclient's transport is not thread-safe, so each worker thread gets
its own client from `make_client`; building one is 2.5ms and offline
(static discovery), so this is cheaper than a single message fetch.
`GATHER_FETCH_WORKERS=1` is the old sequential path, byte for byte.

**2. A killed build should not re-buy the inbox.** `cached_gather` keeps
one family's gathered window on the persistent disk, keyed by the letter's
own date and the gather's label, for `GATHER_CACHE_TTL_HOURS`. Scoped to
families inside their first letters, because those are the multi-hour
gathers and a daily letter must never read yesterday's mail. Every read
and every write fails open: a cache that cannot be read is a cache miss,
and a cache that cannot be written is a log line.

**3. A build that is running long ships what it has.** `Deadline` is one
wall clock started when the build starts. Past the budget, the OPTIONAL
phases are skipped and the letter we already have goes out. It never skips
the writer (that is the letter), never skips the empty-letter rescue (a
blank letter is held, so skipping it would produce nothing), and never
skips the careful read of an opening letter (the thing we deliberately pay
for). It skips the school-start look-back, which is a second gather and a
second brief and was two thirds of Kristin's 72 minutes.

Every switch here is a kill switch: unset is on, because off is the
behaviour that lost three letters.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime

# ---------------------------------------------------------------- switches

# Six concurrent body fetches is 30 Gmail quota units a second against a
# per-user ceiling of 250, so the API is not the constraint; the box is.
# One gunicorn worker is doing PDF text extraction on these threads, so
# this is deliberately not "as many as Gmail allows".
GATHER_FETCH_WORKERS = 6
GATHER_CACHE_TTL_HOURS = 12
BUILD_BUDGET_MINUTES = 90

# A cached window is a convenience, never a commitment. Past this the
# gather is simply not cached (bodies carry raw HTML; a 480-message spring
# window is normally ~30 MB, and nothing good comes of writing 200).
_CACHE_MAX_BYTES = 96 * 1024 * 1024


def _off(name: str) -> bool:
    """True when a kill switch has been explicitly turned off."""
    return (os.environ.get(name) or '').strip().lower() in (
        '0', 'false', 'no', 'off')


def concurrent_fetch_enabled() -> bool:
    """`GATHER_CONCURRENT_FETCH=0` restores the one-at-a-time fetch."""
    return not _off('GATHER_CONCURRENT_FETCH')


def gather_cache_enabled() -> bool:
    """`FIRST_LETTER_BUILD_CACHE=0` makes every retry re-read the inbox."""
    return not _off('FIRST_LETTER_BUILD_CACHE')


def build_budget_enabled() -> bool:
    """`BUILD_TIME_BUDGET=0` lets a build run until something kills it."""
    return not _off('BUILD_TIME_BUDGET')


def _int_env(name: str, default: int, low: int, high: int) -> int:
    raw = (os.environ.get(name) or '').strip()
    if not raw:
        return default
    try:
        return max(low, min(high, int(raw)))
    except ValueError:
        return default


def fetch_workers() -> int:
    return _int_env('GATHER_FETCH_WORKERS', GATHER_FETCH_WORKERS, 1, 12)


def cache_ttl_hours() -> int:
    return _int_env('GATHER_CACHE_TTL_HOURS', GATHER_CACHE_TTL_HOURS, 1, 48)


def budget_minutes() -> int:
    return _int_env('BUILD_TIME_BUDGET_MINUTES', BUILD_BUDGET_MINUTES, 15, 240)


# ------------------------------------------------------- concurrent fetch

def fetch_in_order(ids, fetch_one, make_client, label='', workers=None):
    """`fetch_one(id, client)` for every id, up to `workers` at a time,
    results IN ID ORDER with `None` dropped.

    Order is the contract: the gather is newest-first and every cap
    downstream slices by position, so a pool that returned results as they
    completed would quietly reorder which mail the writer sees.

    A single id that raises is dropped with a log line, exactly as a
    `None` from `_get_email_details` is dropped today. One worker runs the
    plain sequential loop on one client.
    """
    ids = [i for i in (ids or []) if i]
    if not ids:
        return []
    n = 1 if not concurrent_fetch_enabled() else max(
        1, min(int(workers or fetch_workers()), len(ids)))
    started = time.time()
    if n == 1:
        client = make_client()
        out = []
        for mid in ids:
            try:
                row = fetch_one(mid, client)
            except Exception as err:  # noqa: BLE001
                print(f'[gather] {label} message {mid} skipped: {err}')
                row = None
            if row:
                out.append(row)
        return out

    from concurrent.futures import ThreadPoolExecutor

    # One client per worker thread: googleapiclient's httplib2 transport is
    # not thread-safe, and sharing one service object across a pool is the
    # classic way to get truncated bodies and torn responses.
    #
    # The thread-local is created HERE, per call, not at module scope. A
    # module-level one would be safe only for as long as ThreadPoolExecutor
    # keeps letting its threads die at shutdown, and the price of that
    # assumption quietly changing is one family's Gmail client fetching
    # another family's mail into their letter. Scoped to the call, a client
    # cannot outlive the credentials it was built from.
    local = threading.local()

    def _one(mid):
        client = getattr(local, 'client', None)
        if client is None:
            client = make_client()
            local.client = client
        return fetch_one(mid, client)

    results = [None] * len(ids)
    failed = 0
    with ThreadPoolExecutor(max_workers=n,
                            thread_name_prefix='gather') as pool:
        futures = {pos: pool.submit(_one, mid)
                   for pos, mid in enumerate(ids)}
        for pos, fut in futures.items():
            try:
                results[pos] = fut.result()
            except Exception as err:  # noqa: BLE001
                failed += 1
                print(f'[gather] {label} message {ids[pos]} skipped: {err}')
    out = [row for row in results if row]
    elapsed = time.time() - started
    # A page is fetched a slice at a time, so only summarize a real batch;
    # otherwise one window would print a dozen near-identical lines.
    if len(ids) >= 20 or failed:
        print(f'[gather] {label} fetched {len(out)}/{len(ids)} bodies '
              f'workers={n} failed={failed} in {elapsed:.1f}s')
    return out


# ------------------------------------------------------------ gather cache

def cache_dir() -> str:
    db_path = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
    root = os.path.dirname(db_path) or '/var/data'
    return os.path.join(root, 'build_cache')


_SAFE = re.compile(r'[^a-z0-9._-]+')


def _slug(value) -> str:
    return _SAFE.sub('-', str(value or '').strip().lower())[:64] or 'x'


def cache_path(user_id, day, label) -> str:
    # Every part is slugged, so neither a user id nor a caller's label can
    # walk out of the directory. Not int(): a user id is an integer in
    # prod and a string everywhere else, and a cache is not the place to
    # find that out.
    return os.path.join(
        cache_dir(), _slug(user_id),
        f'{_slug(day)}__{_slug(label)}.json.gz')


def _fresh(path, ttl_hours) -> bool:
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        return False
    return age < max(1, int(ttl_hours)) * 3600


def read_cached(user_id, day, label):
    """The stored payload, or None. Never raises: an unreadable cache is
    a cache miss, which costs a re-gather and nothing else."""
    path = cache_path(user_id, day, label)
    try:
        if not os.path.exists(path) or not _fresh(path, cache_ttl_hours()):
            return None
        with gzip.open(path, 'rt', encoding='utf-8') as fh:
            payload = json.load(fh)
    except Exception as err:  # noqa: BLE001
        print(f'[build-cache] read skipped {label}: {err}')
        return None
    return payload


def write_cached(user_id, day, label, payload) -> bool:
    """Store a payload. Never raises. Written to a temp name and renamed,
    so a build killed mid-write leaves no half file for the retry to read."""
    path = cache_path(user_id, day, label)
    try:
        blob = json.dumps(payload, default=str)
        if len(blob) > _CACHE_MAX_BYTES:
            print(f'[build-cache] {label} too big to cache '
                  f'({len(blob) // (1024 * 1024)} MB)')
            return False
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f'{path}.{os.getpid()}.tmp'
        with gzip.open(tmp, 'wt', encoding='utf-8') as fh:
            fh.write(blob)
        os.replace(tmp, path)
    except Exception as err:  # noqa: BLE001
        print(f'[build-cache] write skipped {label}: {err}')
        return False
    purge_stale(user_id)
    return True


def purge_stale(user_id=None) -> int:
    """Drop cache files past the TTL. Bounded and best-effort; a family's
    spring window is tens of megabytes and the disk is shared with the
    database."""
    root = cache_dir()
    dirs = []
    try:
        if user_id is not None:
            dirs = [os.path.join(root, _slug(user_id))]
        elif os.path.isdir(root):
            dirs = [os.path.join(root, d) for d in os.listdir(root)]
    except Exception:  # noqa: BLE001
        return 0
    dropped = 0
    ttl = cache_ttl_hours()
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            path = os.path.join(d, name)
            if _fresh(path, ttl):
                continue
            try:
                os.remove(path)
                dropped += 1
            except OSError:
                pass
    return dropped


def inside_first_letters(db, user_id) -> bool:
    """True while this family has fewer than `FIRST_LETTERS_COUNT`
    delivered letters. Unknown (read error) = False, so an unreadable
    count means no caching rather than a cached daily letter."""
    if user_id is None:
        return False
    try:
        from database import FIRST_LETTERS_COUNT
        import first_letter_freeze as _flf
        if db is None:
            from database import Database
            db = Database()
        sent = _flf.letters_sent(db, user_id)
        if sent is None:
            return False
        return int(sent) < int(FIRST_LETTERS_COUNT)
    except Exception as err:  # noqa: BLE001
        print(f'[build-cache] first-letters check skipped: {err}')
        return False


def cached_gather(db, user_id, day, label, producer):
    """Run `producer()` unless this family's window for `day`/`label` is
    already on disk from a build that was killed before it could send.

    Only for a family inside their first letters. A daily letter must
    always read today's inbox, and the hours-long gathers are all here.
    """
    if not (gather_cache_enabled() and inside_first_letters(db, user_id)):
        return producer()
    hit = read_cached(user_id, day, label)
    if isinstance(hit, list) and hit:
        print(f'[build-cache] {label} reused {len(hit)} emails from a '
              f'previous build of this letter (uid={user_id} {day})')
        return hit
    out = producer()
    if isinstance(out, list) and out:
        if write_cached(user_id, day, label, out):
            print(f'[build-cache] {label} stored {len(out)} emails so a '
                  f'retry of this letter does not re-read the inbox')
    return out


def drop_gather_cache(user_id, day=None) -> int:
    """Forget a family's cached windows. Called once the letter has
    actually been persisted, so tomorrow starts from the real inbox."""
    root = os.path.join(cache_dir(), _slug(user_id))
    dropped = 0
    try:
        names = os.listdir(root)
    except Exception:  # noqa: BLE001
        return 0
    prefix = f'{_slug(day)}__' if day else ''
    for name in names:
        if prefix and not name.startswith(prefix):
            continue
        try:
            os.remove(os.path.join(root, name))
            dropped += 1
        except OSError:
            pass
    return dropped


# --------------------------------------------------------------- deadline

class Deadline:
    """One wall clock for one build.

    `over('school-lookback')` is asked before an OPTIONAL phase. It never
    guards the writer, the empty-letter rescue or an opening letter's
    careful read — skipping any of those produces no letter or a worse
    first impression, which is not the trade this exists to make.
    """

    __slots__ = ('minutes', 'started', 'skipped')

    def __init__(self, minutes=None, started=None):
        self.minutes = int(minutes) if minutes is not None else budget_minutes()
        self.started = float(started) if started is not None else time.time()
        self.skipped = []

    @property
    def elapsed_minutes(self) -> float:
        return max(0.0, (time.time() - self.started) / 60.0)

    def over(self, phase='') -> bool:
        if not build_budget_enabled() or self.minutes <= 0:
            return False
        if self.elapsed_minutes < self.minutes:
            return False
        if phase and phase not in self.skipped:
            self.skipped.append(phase)
        print(f'[build-budget] {self.elapsed_minutes:.0f} min in, past the '
              f'{self.minutes}-minute budget — skipping {phase or "a phase"} '
              f'and shipping the letter we have')
        return True


def start(minutes=None) -> Deadline:
    return Deadline(minutes=minutes)


def stamp(parsed, deadline) -> None:
    """Record on the letter how long it took and what the clock cost it,
    so the morning scoreboard can see a trimmed build."""
    if not isinstance(parsed, dict) or deadline is None:
        return
    try:
        parsed['_build_minutes'] = round(deadline.elapsed_minutes, 1)
        if deadline.skipped:
            parsed['_build_over_budget'] = list(deadline.skipped)
    except Exception:  # noqa: BLE001
        pass


def fingerprint(*parts) -> str:
    """Short stable digest of whatever identifies a phase's input."""
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part).encode('utf-8', 'replace'))
        h.update(b'\x1f')
    return h.hexdigest()[:16]


def today_key(as_of=None) -> str:
    return str(as_of or datetime.now().strftime('%Y-%m-%d'))[:10]
