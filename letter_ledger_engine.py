"""Letter ledger — the shadow engine (W3).

W2 (`letter_ledger.py`) answers "are these two rows the same thing?" and
gives a row one lasting id. This module is what that identity was for:
take yesterday's ledger, apply today's changes, render the letter, and
compare it against the letter that actually shipped.

WHAT THIS IS NOT

It is not in a send path. It renders to disk, emails nobody, and writes
nothing to any customer table -- its entire state is one `app_state` row per
family (and run artifacts on disk), the same posture as the 2.0 shadow
artifacts. It runs for Alix's account alone, behind a default-OFF flag.
W4 is the first live step and she sees this output before it happens.

THE SHAPE OF A DAY

    day 1   no ledger yet -> ONE full brief, exactly today's engine,
            and its rows become the opening ledger. The spec's first-
            letter exception: "the ledger starts at letter two."
    day 2+  ONE ops call. The model sees the ledger's open rows and only
            the mail it has not already read, and answers with ops --
            add / corroborate / update / repair / remove / complete -- each citing an
            email and a verbatim quote.

Never two full writes in one day. Two full writes is how we measured
16-rows-vs-15 from the same inbox eight minutes apart in the first place.
And a day with no new mail and nothing left to repair makes NO call at
all -- code already knows the answer is "nothing changed", which is also
what makes the spec's invariant (no new mail -> an identical fact list)
true by construction rather than by hope.

KID TAGS ARE THE SAME RULE AS THE LETTER

Name a kid only when the cited mail (or the row's own stored evidence)
names them, or a stated grade/age fits exactly one registered kid.
Otherwise the tag is blank. Never Family as "I don't know." A title
that already names the school, camp, or organization is enough "who."
The prompt says it; seed, ops, repair, and a scrub of stored rows
enforce it in code.

THE TWO LANES

    Lane 1 NEW      ops from mail the ledger has not read before.
    Lane 2 REPAIR   fill a gap in a row from the row's OWN original
                    email, which the ledger stored when the row was
                    minted. Repair is ADDITIVE-ONLY: it may fill an
                    EMPTY field, never overwrite a filled one. Without
                    that line "repair" becomes a daily re-derivation door
                    and the wobble we are killing walks back in wearing a
                    repair badge.

PRECEDENCE, AND WHY IT IS CODE AND NOT PROSE

    parent correction  >  the model's inference
    NEW primary mail   >  parent correction

A parent's tap is the one thing that overwrites a filled field on nobody's
say-so but hers, and no later inference undoes it. Fresh mail from the
school still wins over her correction -- but never silently: the row
records that it was superseded, so the letter can say so.

ADMISSION: A QUOTE IS NECESSARY, NOT SUFFICIENT

Every acting op must cite a verbatim quote that CODE finds in exactly the
evidence the model was shown. An op whose quote does not verify is
SKIPPED and yesterday's row ships unchanged -- degrade to stale, never to
rewritten. And the citation must be PRIMARY: `roundup_source.is_roundup`
mail (a machine-made summary of the parent's own mailbox) can neither
add, date, nor corroborate a row. It is a shape test, not a sender list.

And a quote proves the email says those words, never that it is ABOUT the
row an op names. Without that second test, any five characters lifted out
of any new mail could settle any open row -- permanently, since a settled
row is a tombstone. So anything touching an existing row must also clear
`email_is_about_row`: the row's own email, or mail carrying half the
row's identity-bearing words.

THE ONE THING THAT MUST NOT BREAK

A wrong match deletes a real row and nothing brings it back. Betty's three
children each have a Breck health form with the same title; Alix has four
Pre-K Whole Group days sharing a title and a kid. So THIS ENGINE NEVER
MERGES ROWS BY SEMANTIC SIMILARITY. Ops address rows by the id the ledger
already gave them. The sole add-to-update conversion requires the same
source thread, exact kid, and exact date (or both undated), which is source
identity rather than editorial resemblance. Every other look-alike remains
a visible add because a duplicate is recoverable and a silent fold is not.
"""

import copy
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timedelta

import letter_ledger as ll

# Households whose no-send ledger shadows Alix explicitly approved.
# Env may only NARROW this consent boundary.
SHADOW_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'norafmurphy@gmail.com',
})

# How much of an email exists, for BOTH purposes: the slice the model is
# shown, and the slice code will accept a quote from. One constant, used
# in both places, because the two must never drift.
#
# They did drift, and Cursor's Bugbot caught it on PR #210: the prompt
# showed 3000 characters and verification searched 1400, so a model that
# quoted a real sentence out of the second half of a long school mail had
# its op refused for "quote not found". The engine was punishing the model
# for reading what it was given.
#
# The same slice is also what a row stores as its evidence, so Lane 2 can
# re-read the row's own email on a later morning without re-fetching the
# mailbox.
EVIDENCE_CHARS = 3000

# Fields a repair may fill and an update may set. Deliberately short:
# a ledger row's identity-bearing text is not a field the model gets to
# rewrite from a keyword match.
REPAIRABLE = ('date', 'time', 'child', 'location', 'description')
UPDATABLE = REPAIRABLE + ('title', 'urgency')

# The read-receipt list is bounded. The mail window is a couple of days
# wide, so an id older than the tail can never come round again, and an
# unbounded list is a file that only grows.
SEEN_IDS_KEPT = 5000
MAX_SHADOW_FAMILIES_PER_TICK = 8

# One process may accept several shadow requests, but the writer must never
# fan them out against Gmail/model memory at once. The cross-process day claim
# still owns duplicate prevention; this lock owns per-worker serialization.
_shadow_run_lock = threading.Lock()

# Rows cited to a primary source with a verified quote FREEZE (carried
# word-for-word). Everything else stays LOW and keeps being re-examined.
HIGH, LOW = 'high', 'low'

# The letter shows what is DUE; memory holds everything else. A published
# school calendar is read through the end of the academic year so the
# ledger knows June's last day in September. Durable due-state decisions and
# render floors retain their original 60-day scope. Letter supply reaches the
# renderer's maximum adaptive 90-day window; the renderer chooses 30, 60, or
# 90 from that candidate set. Rows beyond it are CARRIED (open, on the ledger,
# not rendered) and become due as the window reaches them.
# Undated rows are always due. Measured
# 2026-09-02 (founder shadow, graded D): 14 school-calendar rows through
# June 2027 rendered in one morning letter because "due" meant "open".
DUE_HORIZON_DAYS = 60
RENDER_SUPPLY_HORIZON_DAYS = 90

# A deterministic floor for parent-life admin that the writer let in with a
# verified quote: a delivery estimate, an order, a rental, onboarding swag.
# Same founder shadow: an H&M delivery, Cocoon swag/profile tasks, a Moke
# rental and a GOAT delivery estimate all rendered. A row that names a
# registered kid, reads school-shaped, or carries kid vocabulary (gear,
# uniform, cleats, camp, class...) is never floored here -- gear and
# supplies are protected kid content, not errands.
PARENT_LIFE_NEEDLES = (
    'delivery estimate', 'estimated delivery', 'out for delivery',
    'has been delivered', 'was delivered', 'will be delivered',
    'has shipped', 'have shipped', 'your order', 'order confirmation',
    'order #', 'order number', 'tracking number', 'track your package',
    'your package', 'shipment', 'car rental', 'rental car',
    'rental confirmation', 'rental reservation', 'moke rental', 'swag',
    'complete your profile', 'update your profile', 'finish your profile',
)
_KID_VOCAB_RE = re.compile(
    r"\b(?:camp|camps|school|schools|class|classes|practice|team|coach|"
    r"teacher|lesson|lessons|tutor|tutoring|daycare|day care|preschool|"
    r"pre-?k|kindergarten|grade|graders?|playdate|birthday|party|rsvp|"
    r"uniform|uniforms|cleats|jersey|costume|recital|permission|field trip|"
    r"homework|pickup|pick-?up|drop-?off|carpool|after-?school|enrichment|"
    r"scouts?|troop|league|tournament|gear|supplies|backpack|lunchbox|"
    r"diapers?|stroller|pediatric\w*|dentist|orthodont\w*|doctor|vaccine|"
    r"physical|medication|sitter|nanny|babysit\w*|kids?|child|children|"
    r"student|students|toddler|baby|infant|yearbook|book fair|scholastic|"
    r"picture day|school pictures|class photos?|spirit wear|fundraiser|"
    r"pta|pto|tuition|registration fee|season pass|tickets? for)\b",
    re.IGNORECASE)

_ACTING_OPS = (
    'add', 'corroborate', 'ignore_mail', 'ignore_source', 'no_repair',
    'update', 'repair', 'remove', 'complete')


# ---------------------------------------------------------------------------
# Flag + scope
# ---------------------------------------------------------------------------

def shadow_enabled():
    """LETTER_LEDGER_SHADOW_ENABLED, default OFF, read at call time."""
    raw = (os.environ.get('LETTER_LEDGER_SHADOW_ENABLED') or '').strip().lower()
    return raw in ('1', 'true', 'yes', 'on')


def _norm_email(value):
    return (str(value or '')).strip().lower()


def shadow_scope():
    """The allowlist, narrowed by LETTER_LEDGER_SHADOW_ACCOUNTS if set.

    Only ever narrows. An address outside SHADOW_ALLOWLIST in the env is
    ignored rather than admitted -- the same rule the weekly number's
    consent frozenset uses, for the same reason: a list that can grow
    from an env var is not a consent boundary.
    """
    raw = (os.environ.get('LETTER_LEDGER_SHADOW_ACCOUNTS') or '').strip()
    if not raw:
        return SHADOW_ALLOWLIST
    asked = {_norm_email(p) for p in raw.split(',') if p.strip()}
    return frozenset(a for a in asked if a in SHADOW_ALLOWLIST)


def shadow_enabled_for(email):
    return shadow_enabled() and _norm_email(email) in shadow_scope()


# ---------------------------------------------------------------------------
# State in the database (`app_state`). Not a customer table.
# ---------------------------------------------------------------------------
#
# Each family's ledger is one `app_state` row, not a file on the Render disk
# (docs/postgres/DISK_FILES_INVENTORY.md). The public functions still take a
# `path=`; `_path_suffix` maps that path to the row's key, so callers and
# tests keep passing explicit paths and each path stays its own isolated
# ledger:
#
#   ledger:<path relative to ledger_dir()>      the ledger itself
#   ledger:abs:<normalized absolute path>       a path outside ledger_dir()
#   ledger_prev:<same suffix>                   the previous good copy
#   ledger_quarantine:<suffix>:<stamp>          a corrupt value set aside
#   ledger_rebuilt:<suffix>:<day>-<clock>       an old ledger set aside for a
#                                               rebuild (never deleted)
#   ledger_migrated:<suffix>                    the legacy file was read once
#   ledger_claim:<name>_<day>                   a day's single turn

LEDGER_KEY = 'ledger'
LEDGER_PREV_KEY = 'ledger_prev'
LEDGER_QUARANTINE_KEY = 'ledger_quarantine'
LEDGER_REBUILT_KEY = 'ledger_rebuilt'
LEDGER_MIGRATED_KEY = 'ledger_migrated'
LEDGER_CLAIM_KEY = 'ledger_claim'


def _legacy_ledger_dir():
    """Where the ledger used to live on the persistent disk. Read once, to
    carry an old file into the database; today it also still holds the run
    artifacts (`artifact_dir`)."""
    db_path = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
    root = os.path.dirname(db_path) or '/var/data'
    return os.path.join(root, 'letter_ledger')


def ledger_dir():
    return _legacy_ledger_dir()


def _local(email):
    return re.sub(r'[^a-z0-9._-]+', '',
                  (_norm_email(email).split('@')[0] or 'user'))[:40]


def state_path(email):
    """The ledger's NAME. It is no longer a file: `path_key` turns it into
    the `app_state` key that holds the ledger."""
    return os.path.join(ledger_dir(), f'{_local(email)}.json')


def plain_state_path(email):
    """A second, separate memory for the PLAIN shadow -- the writer
    plus memory, nothing edits its answer afterward. It runs side by side
    with the gated shadow (`state_path`) so the two can be graded against
    the same delivered letter without either touching the other's list.
    Founder 2026-09-02: why can't this be as simple as connecting Gmail
    to Claude and asking it to find the important kid stuff."""
    root, ext = os.path.splitext(state_path(email))
    return f'{root}.plain{ext}'


def _path_suffix(path):
    """One mapping from a ledger path to its key suffix: the path relative
    to ledger_dir() when it is inside it, else `abs:` + the normalized
    absolute path, so a test's tmp path never shares a row with another."""
    target = os.path.abspath(str(path))
    root = os.path.abspath(ledger_dir())
    if target.startswith(root + os.sep):
        return target[len(root) + 1:]
    return 'abs:' + os.path.normpath(target)


def path_key(path, prefix=LEDGER_KEY):
    return f'{prefix}:{_path_suffix(path)}'


def blank_state(email=''):
    return {'email': _norm_email(email), 'rows': {}, 'seen_gmail_ids': [],
            'history': [], 'source_decisions': [],
            'evidence_decisions': []}


class LedgerStateCorrupt(RuntimeError):
    """A durable ledger could not be read and must not be replaced."""


def _alert_corrupt_state(email, where, error):
    try:
        from first_letter_freeze import alert_advance_failure
        alert_advance_failure(
            'DailyNest ledger stopped before replacing corrupt memory',
            f'Family: {_norm_email(email)}\nStored as: {where}\n'
            f'Error: {type(error).__name__}: {error}\n'
            'The bad value was quarantined and this family was skipped.')
    except Exception as alert_error:
        print(f'[letter-ledger] corrupt-state alert failed: {alert_error}')


def _valid_state_text(text):
    """The parsed ledger if `text` is a structurally valid one, else None."""
    try:
        state = json.loads(text)
    except (TypeError, ValueError):
        return None
    if isinstance(state, dict) and isinstance(state.get('rows'), dict):
        return state
    return None


def _quarantine_corrupt_state(path, email, error, raw=None):
    """Move the bad stored value to a quarantine row, restore the previous
    good copy if there is one, alert the founder, and raise. Never leaves a
    blank ledger in its place."""
    import app_state
    stamp = datetime.utcnow().strftime('%Y%m%dT%H%M%S%fZ')
    key = path_key(path)
    quarantined = f'{LEDGER_QUARANTINE_KEY}:{_path_suffix(path)}:{stamp}'
    try:
        if raw is None:
            raw = app_state.get(key)
        app_state.set(quarantined, raw if raw is not None else '')
        app_state.delete(key)
    except Exception as store_error:
        _alert_corrupt_state(email, key, store_error)
        raise LedgerStateCorrupt(
            'ledger state is unreadable and could not be quarantined') \
            from error

    try:
        previous = app_state.get(path_key(path, LEDGER_PREV_KEY))
        if previous is not None:
            if _valid_state_text(previous) is None:
                raise ValueError('previous ledger is structurally invalid')
            app_state.set(key, previous)
    except Exception as restore_error:
        print(f'[letter-ledger] previous state restore failed: '
              f'{restore_error}')
    _alert_corrupt_state(email, quarantined, error)
    raise LedgerStateCorrupt('ledger state is unreadable and was quarantined') \
        from error


def _legacy_read(path):
    """The old ledger file's text, or None when there is none. Read only
    to carry the ledger into the database once."""
    try:
        with open(path, encoding='utf-8') as handle:
            return handle.read()
    except OSError:
        return None


def _migrate_legacy_state(path, email):
    """Carry a ledger file written before this lived in the database into
    its row, exactly once (`ledger_migrated:` marks it done, so a rebuild
    that sets the row aside can never resurrect the old file). A file that
    is not a valid ledger is quarantined like any corrupt ledger, with the
    old `.prev` file restored if that one is good."""
    import app_state
    marker = path_key(path, LEDGER_MIGRATED_KEY)
    if app_state.get(marker) is not None:
        return
    key = path_key(path)
    raw = _legacy_read(path)
    if raw is not None:
        if _valid_state_text(raw) is not None:
            app_state.set(key, raw)
        else:
            previous = _legacy_read(path + '.prev')
            if previous is not None and _valid_state_text(previous) is not None:
                app_state.set(path_key(path, LEDGER_PREV_KEY), previous)
            app_state.set(marker, '1')
            _quarantine_corrupt_state(
                path, email, ValueError('legacy ledger file is unreadable'),
                raw=raw)
    app_state.set(marker, '1')


def read_state_text(path, email=''):
    """The stored ledger text for `path`, or None when no ledger exists.
    A legacy file is carried across first. A database that cannot be read
    raises -- it is never read as "no ledger"."""
    import app_state
    raw = app_state.get(path_key(path))
    if raw is None:
        _migrate_legacy_state(path, email)
        raw = app_state.get(path_key(path))
    return raw


def state_exists(path, email=''):
    """True when a ledger is stored for `path`. A legacy file that turns out
    corrupt counts as stored (it was quarantined; loading will say so)."""
    try:
        return read_state_text(path, email) is not None
    except LedgerStateCorrupt:
        return True


def load_state(email, path=None):
    """The family's ledger, or a blank one only when no ledger exists."""
    p = path or state_path(email)
    raw = read_state_text(p, email)
    if raw is None:
        return blank_state(email)
    state = _valid_state_text(raw)
    if state is None:
        try:
            json.loads(raw)
            error = ValueError('ledger state is structurally invalid')
        except (TypeError, ValueError) as parse_error:
            error = parse_error
        _quarantine_corrupt_state(p, email, error, raw=raw)
    state.setdefault('email', _norm_email(email))
    state.setdefault('seen_gmail_ids', [])
    state.setdefault('history', [])
    state.setdefault('source_decisions', [])
    state.setdefault('evidence_decisions', [])
    return state


def save_state(state, email=None, path=None):
    """Store the ledger, keeping the previous good copy beside it. Returns
    the path it was stored under. A failure propagates."""
    import app_state
    p = path or state_path(email or (state or {}).get('email'))
    body = json.dumps(state, sort_keys=True)
    # Carry a legacy file in first, so the previous copy below is real.
    current = read_state_text(p, email or (state or {}).get('email') or '')
    if current is not None and _valid_state_text(current) is not None:
        app_state.set(path_key(p, LEDGER_PREV_KEY), current)
    app_state.set(path_key(p), body)
    return p


def _copy_state(state):
    """Isolate a proposed state change without dropping coordinator metadata.

    The shadow engine originally knew only four top-level keys. The live
    coordinator also owns its version and initialization marker. Rebuilding a
    four-key dict inside an engine operation silently reset those live fields,
    so every advance build looked like version one. Deep-copying the whole
    envelope keeps this module open to future non-editorial metadata while
    still ensuring a failed operation cannot mutate the saved state in place.
    """
    cloned = copy.deepcopy(state or {})
    cloned.setdefault('email', '')
    if not isinstance(cloned.get('rows'), dict):
        cloned['rows'] = {}
    if not isinstance(cloned.get('seen_gmail_ids'), list):
        cloned['seen_gmail_ids'] = []
    if not isinstance(cloned.get('history'), list):
        cloned['history'] = []
    if not isinstance(cloned.get('source_decisions'), list):
        cloned['source_decisions'] = []
    if not isinstance(cloned.get('evidence_decisions'), list):
        cloned['evidence_decisions'] = []
    return cloned


# ---------------------------------------------------------------------------
# Evidence and quotes
# ---------------------------------------------------------------------------

def _norm_quote(text):
    """Whitespace- and case-insensitive, punctuation kept.

    Deliberately NOT the identity normaliser from letter_ledger: this is
    asking "did the model copy these words out of that email", and
    stripping punctuation there would let a paraphrase pass.
    """
    return re.sub(r'\s+', ' ', str(text or '')).strip().lower()


def evidence_of(email, cap=EVIDENCE_CHARS):
    """The bounded slice of one email a quote may be checked against."""
    em = email or {}
    return _norm_quote(
        f"{em.get('subject', '')}\n{em.get('sender', '')}\n"
        f"{str(em.get('body') or '')[:cap]}")


def quote_verifies(quote, evidence):
    """Is this the model quoting, or the model writing?

    A floor of 5 characters (3 with a digit) is the same one the pre-send
    checker uses: the decisive short proofs -- 'Pre-K', 'Sep 11', 'Grade 5'
    -- verify, and two characters of noise does not.
    """
    q = _norm_quote(quote)
    if not q:
        return False
    if len(q) < 5 and not (len(q) >= 3 and any(c.isdigit() for c in q)):
        return False
    return q in _norm_quote(evidence)


def email_is_about_row(row, email):
    """Does this mail actually concern this row?

    A verified quote proves the email says those words. It does NOT prove
    the email is about the row the op names, and that gap is the one
    place a real row can be killed on evidence that has nothing to do
    with it: any five characters lifted out of any new email would
    otherwise settle any open row, permanently. A remove is a tombstone,
    so this is the cardinal-sin direction and it needs its own floor.

    Two ways to pass, and a row's OWN email is the strong one. Otherwise
    the mail has to carry the row's own words -- HALF its identity-bearing
    tokens, rounded UP -- which is what "the school wrote about this
    thing" looks like from here.

    Rounding up is not fussiness. Rounding down let a three-word title
    clear on ONE shared word, and the shared word was "school", so a book
    fair notice from the school office could move Back to School Night.
    For the same reason the haystack is the SUBJECT and BODY only: the
    sender address is where "school" lives on every single email, and
    counting it makes every row about every message.
    """
    row, email = row or {}, email or {}
    gid = row.get('gmail_id')
    if gid and gid == email.get('gmail_id'):
        return True
    tokens = ll.significant_tokens(row.get('title'))
    if not tokens:
        return False
    hay = set(ll.normalize_title(
        f"{(email or {}).get('subject', '')} "
        f"{str((email or {}).get('body') or '')[:EVIDENCE_CHARS]}").split())
    return len(tokens & hay) >= (len(tokens) + 1) // 2


def _text_is_own_letter(text):
    """Does this text carry one of OUR letters? Our domain's links plus
    our hero line, or two or more of our links (every affordance in a
    letter is one)."""
    low = str(text or '').lower()
    if 'dailynest.io' not in low:
        return False
    if 'your daily briefing' in low:
        return True
    return low.count('dailynest.io/') >= 2


def is_own_letter(email):
    """One of OUR letters, forwarded, quoted or summarised back into the
    mailbox. A DailyNest letter is a summary of mail we already read, so
    it can never be evidence for a row. The window fetch skips our
    sender, but a forward or a Google Labs round-up quoting our letter
    carries a different outer sender and walked in: the founder's
    2026-09-02 shadow had several HIGH carried rows whose evidence was an
    earlier DailyNest letter. Shape, not a sender list."""
    if not isinstance(email, dict):
        return False
    sender = str(email.get('sender') or email.get('from') or '').lower()
    if 'dailynest' in sender:
        return True
    return _text_is_own_letter(' '.join(
        str(email.get(k) or '') for k in ('subject', 'body', 'raw_html')))


def demote_own_letter_evidence(state, day=None):
    """A row whose stored evidence is one of our own letters loses that
    excerpt and drops to LOW. The row itself stays -- this changes what
    the ledger may CLAIM about it, never whether the parent sees it.
    Idempotent, so it runs every morning and cleans legacy seeded state
    the first time it sees it."""
    changed = []
    for row in (state.get('rows') or {}).values():
        if not isinstance(row, dict):
            continue
        if not _text_is_own_letter(row.get('evidence') or ''):
            continue
        row['evidence'] = ''
        row['confidence'] = LOW
        row.setdefault('notes', []).append(
            f'{_day(day)}: its evidence was one of our own letters; '
            'demoted to unconfirmed')
        changed.append(row.get('id'))
    return changed


def is_primary(email, self_email='', strict=False):
    """Mail that is not a machine-made summary of this parent's own
    mailbox. Shape, not a sender list -- the founder's standing objection
    to needle lists applies to sender lists equally. Our own letters are
    the one summary the round-up detector deliberately waves through (it
    treats our sender as primary to avoid a different loop), so they are
    refused here first."""
    if is_own_letter(email):
        return False
    try:
        import roundup_source
        return not roundup_source.is_roundup(email or {}, self_email or '')
    except Exception as err:
        if strict:
            raise RuntimeError(
                f'roundup detector unavailable: {err}') from err
        # A detector that will not load must not silently widen what may
        # enter the ledger, but it must not freeze the engine either.
        # Treat the mail as primary and say so in the op record.
        return True


# ---------------------------------------------------------------------------
# Ledger rows
# ---------------------------------------------------------------------------

def _clean(text, cap=240):
    return re.sub(r'\s+', ' ', str(text or '')).strip()[:cap]


def _day(value):
    raw = str(value or '').strip()[:10]
    if not raw:
        return ''
    try:
        datetime.strptime(raw, '%Y-%m-%d')
    except (TypeError, ValueError):
        return ''
    return raw


def new_row(row_id, data, day, evidence='', confidence=LOW,
            provenance='model'):
    """One ledger entry. Superset of letter_ledger's shape -- the id,
    title, child, date, gmail_id, first_seen, last_seen and status keys
    are the ones W2's matcher and tombstones read, and they keep exactly
    those names so both modules read one row."""
    data = data or {}
    kind = 'action' if (data.get('kind') == 'action'
                        or data.get('task')) else 'event'
    title = _clean(data.get('title') or data.get('task'))
    return {
        'id': row_id,
        'kind': kind,
        'title': title,
        'child': _clean(data.get('child'), 60),
        'date': _day(data.get('date') or data.get('deadline')),
        'end_date': _day(data.get('end_date')),
        'time': _clean(data.get('time'), 30),
        'location': _clean(data.get('location'), 120),
        'description': _clean(data.get('description'), 400),
        'urgency': _clean(data.get('urgency'), 20) or 'medium',
        'gmail_id': _clean(data.get('gmail_id') or data.get('source_email_id'), 60),
        'source_thread_id': _clean(data.get('source_thread_id'), 120),
        'source_subject': _clean(data.get('source_subject'), 200),
        'source_kind': _clean(data.get('source_kind'), 40),
        'source_label': _clean(data.get('source_label'), 200),
        'source_url': _clean(data.get('source_url'), 500),
        'source_uid': _clean(data.get('source_uid'), 240),
        'source_uids': [
            _clean(data.get('source_uid'), 240)
        ] if data.get('source_uid') else [],
        'source_history': list(data.get('source_history') or [])[-20:],
        'corroborating_sources': list(
            data.get('corroborating_sources') or [])[-20:],
        'recurrence': _clean(data.get('recurrence'), 160),
        'canceled': bool(data.get('canceled')),
        'visible_through': _day(data.get('visible_through')),
        'evidence': evidence,
        'confidence': confidence,
        'provenance': provenance,
        'corrected_fields': [],
        'superseded_corrections': list(
            data.get('superseded_corrections') or [])[-20:],
        'floor_name': _clean(data.get('floor_name'), 80),
        'floor_reason': _clean(data.get('floor_reason'), 200),
        'floor_hidden_at': _day(data.get('floor_hidden_at')),
        'floor_overrides': list(data.get('floor_overrides') or [])[-20:],
        'notes': [],
        'first_seen': day,
        'last_seen': day,
        'content_changed_at': day,
        'status': 'open',
    }


def open_entries(state):
    """Ledger rows still live, oldest first so the letter is stable."""
    rows = [dict(e) for e in (state.get('rows') or {}).values()
            if (e or {}).get('status') not in (
                'dismissed', 'done', 'aged', 'floor_hidden')]
    return sorted(rows, key=lambda e: (str(e.get('first_seen') or ''),
                                       str(e.get('id') or '')))


def new_mail(emails, state):
    """The day's mail the ledger has not already read."""
    seen = set(state.get('seen_gmail_ids') or [])
    return [e for e in (emails or []) if (e or {}).get('gmail_id') not in seen]


def row_gaps(row):
    """The fields this row is missing that repair could fill."""
    return [f for f in ('date', 'time', 'child') if not (row or {}).get(f)]


def repairable_rows(rows):
    """Rows worth offering to Lane 2 today.

    A row gets ONE repair attempt in its life, not one a morning. Its
    evidence is fixed when the row is minted -- the same bounded slice of
    the same email -- so an email that could not supply the date today
    cannot supply it tomorrow either, and asking again every morning is
    money spent to be told the same thing.
    """
    return [r for r in rows
            if ((row_gaps(r) or r.get('confidence') == LOW)
                and r.get('evidence') and not r.get('repair_tried'))]


def has_work(state, fresh_mail):
    """Is there anything for the model to answer today?

    No new mail and nothing left to repair means the honest answer is
    "nothing changed", and code already knows that -- so the call is not
    made at all. It is also what makes the spec's invariant true by
    construction rather than by hope: across days with no new mail, the
    fact list is identical, because on those days nothing was asked.
    """
    return bool(fresh_mail) or bool(repairable_rows(open_entries(state)))


# ---------------------------------------------------------------------------
# The one model call
# ---------------------------------------------------------------------------

OPS_SCHEMA = '''{
  "ops": [
    {"op": "add", "kind": "event|action", "title": str, "child": str,
     "date": "YYYY-MM-DD" | "", "time": str, "location": str,
     "description": str, "urgency": "low|medium|high",
     "email": int, "quote": str},
    {"op": "corroborate", "id": "rN", "email": int, "quote": str},
    {"op": "ignore_mail", "email": int, "reason": str, "quote": str},
    {"op": "ignore_source", "email": int, "reason": str, "quote": str},
    {"op": "no_repair", "id": "rN", "reason": str},
    {"op": "update", "id": "rN", "field": "date|time|child|location|description|title|urgency",
     "value": str, "email": int, "quote": str},
    {"op": "repair", "id": "rN", "field": "date|time|child|location|description",
     "value": str, "quote": str},
    {"op": "remove", "id": "rN", "reason": str, "email": int, "quote": str},
    {"op": "complete", "id": "rN", "email": int, "quote": str}
  ]
}'''


def _stamp_calendar_facts(emails, today_iso, children=None):
    """Same [Calendar facts:] the ops model reads. apply_ops must check
    quotes against this body, or a next-Tuesday date the stamp computed
    is thrown away as 'not in the email'. Only kid-shaped invites are
    stamped (roster-aware when `children` is given)."""
    try:
        import calendar_alert as _cal_ann
        return _cal_ann.annotate_emails(emails, today_iso, children=children)
    except Exception as e:
        print(f'[letter-ledger] calendar-alert annotate skipped: {e}')
        return list(emails or [])


def build_ops_prompt(children, rows, emails, today_iso, parent_first='the parent'):
    """The whole day's ask, in one string.

    The letter is NOT re-derived here and the model is not asked to write
    one. It is shown the standing list and only the mail nobody has read
    yet, and asked what changed. That is the entire point: a fact on the
    ledger stays word-for-word until an op, with provenance, moves it.
    """
    kid_lines = []
    for c in (children or []):
        name = (c or {}).get('name')
        if not name:
            continue
        bits = [str(name)]
        for key in ('grade', 'school'):
            if (c or {}).get(key):
                bits.append(f'{key} {c[key]}')
        kid_lines.append('- ' + ', '.join(bits))
    kids_block = '\n'.join(kid_lines) or '- (no kids registered)'

    row_lines = []
    open_to_repair = {r['id'] for r in repairable_rows(rows)}
    for r in rows:
        gaps = row_gaps(r)
        # Evidence rides along only for rows repair may still act on --
        # a row that already had its one attempt is just a line.
        show = r['id'] in open_to_repair
        confidence_label = (
            ' UNCONFIRMED — re-examine' if r.get('confidence') == LOW else '')
        row_lines.append(
            f"{r['id']} [{r.get('kind', 'event')}]{confidence_label} "
            f"{r.get('title', '')}"
            f" | child: {r.get('child') or '-'}"
            f" | date: {r.get('date') or '-'}"
            f" | time: {r.get('time') or '-'}"
            + (f" | MISSING: {', '.join(gaps)}" if gaps and show else '')
            + (f"\n    its own email said: {r['evidence'][:400]}"
               if show else ''))
    rows_block = '\n'.join(row_lines) or '(the list is empty)'

    mail_blocks = []
    emails = _stamp_calendar_facts(emails, today_iso, children)
    for i, em in enumerate(emails or [], 1):
        body = str((em or {}).get('body') or '')[:EVIDENCE_CHARS]
        mail_blocks.append(
            f"--- EMAIL {i} ---\nFrom: {em.get('sender', '')}\n"
            f"Subject: {em.get('subject', '')}\nDate: {em.get('date', '')}\n"
            f"Thread: {em.get('thread_id') or '-'}\n"
            f"Body:\n{body}")
    mail_block = '\n\n'.join(mail_blocks) or '(no new mail today)'
    required_mail = [
        index for index, item in enumerate(emails or [], 1)
        if isinstance(item, dict) and item.get('_ledger_requires_decision')
        and not item.get('_ledger_direct_source')
    ]
    decision_rule = ''
    quiet_rule = (
        '8. If nothing changed, answer {"ops": []}. That is a normal day and '
        'a good answer. Do not invent work.')
    if required_mail:
        decision_rule = f'''\n10. Every new primary EMAIL {required_mail} must receive an explicit decision.
   Cite it in at least one add, corroborate, update, remove, or complete op,
   or use ignore_mail only when the email has no current or upcoming kid
   consequence. Before citing an email as handled, extract every important
   kid fact it contains. Never leave mail unmentioned and let code mark it
   read.\n'''
        quiet_rule = (
            '8. An empty ops list is allowed only when there is no new '
            'decision-required mail. Today there is, so account for it.')

    prompt = f"""You keep a running list for {parent_first}. Today is {today_iso}.
Kids on file:
{kids_block}

THE LIST AS IT STANDS. Every line is already correct until something
proves otherwise. You are not rewriting it and you are not summarising
it. Do not re-state a row you are not changing.
{rows_block}

MAIL NOBODY HAS READ YET. Numbered so you can cite one.
{mail_block}

Answer with JSON only, in this shape:
{OPS_SCHEMA}

The rules, in the order they matter:

1. Every op cites a QUOTE: words copied character-for-character out of
   the email you name. Not a paraphrase, not a summary. An op whose quote
   is not literally in that email is thrown away and the row is left
   alone, so a guess costs you the change.
2. "corroborate" is for a new email that restates the same actual fact as
   one row without changing it. It gives the new source a home without
   creating a second visible row and never deletes the existing row. Use it
   only when the event or task is the same. A different child, date, time, or
   location is a different fact and must be "add". If you cannot prove they
   are the same actual fact, use "add" and keep both visible.
3. "add" is for a genuinely new fact. Three children can each have a form
   with the same name, and one class can meet on four different days under
   one title. Those are separate rows and must stay separate.
4. "ignore_source" is only for a PUBLISHED SOURCE FACT that clearly has no
   consequence for this household, such as a prospective-family school tour
   or an adult district meeting. It is the writer's explicit editorial
   decision, never a later checker. Every published source fact must be cited
   by add, corroborate, update, or ignore_source. Field days, picture days and
   retakes, first/last days, closures, conferences, performances, deadlines,
   forms, payments, changes, gear, and supplies are never ignored.
5. "update" changes a field that is already filled, and needs a NEW email
   saying so -- a school moving a date, a cancellation. Not a hunch.
6. "repair" fills a field that is EMPTY, from that row's OWN email quoted
   above. It may never change a field that already has a value. If the
   row shows MISSING and its own words carry the answer, this is the op.
   A LOW row is UNCONFIRMED: use a quote-backed repair or update when its
   evidence supports one, or no_repair when you explicitly found no safe
   correction. HIGH rows stay word-for-word unless new mail proves a change.
7. "remove" is for a thing that was cancelled or is not this family's.
   "complete" is for a thing the mail shows is finished or paid.
{quiet_rule}
9. Name a kid on a row only when the cited mail names them, or a stated
   grade or age fits exactly one registered kid. If you are not sure,
   leave child "". Never write Family as "I don't know." A title that
   already names the school, camp, or organization is enough. Family
   only when the mail is explicitly for every registered kid (it names
   both/all of them, or says family night / both children / the whole
   family). A school-wide event is not Family.
{decision_rule}
"""
    try:
        import calendar_alert as _cal
        rule = _cal.ledger_ops_rule()
        if rule:
            return prompt.rstrip() + '\n' + rule + '\n'
    except Exception as e:
        print(f'[letter-ledger] calendar-alert ops rule skipped: {e}')
    return prompt


def _extract_json(text):
    """The model's JSON object, or None."""
    raw = str(text or '').strip()
    if raw.startswith('```'):
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw)
    start, depth = raw.find('{'), 0
    if start < 0:
        return None
    for i in range(start, len(raw)):
        if raw[i] == '{':
            depth += 1
        elif raw[i] == '}':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(raw[start:i + 1])
                except ValueError:
                    return None
    return None


def validate_ops_structure(ops):
    """Return a complete ops list or reject the whole model response.

    Evidence may be consumed only after every list member has the schema's
    basic shape. Evidence-level refusals still degrade to stale inside
    ``apply_ops``; strings, unknown verbs, and partial objects mean the model
    response itself is garbled, so no part of the day advances.
    """
    if not isinstance(ops, list):
        raise RuntimeError('letter ledger ops were structurally invalid')
    for index, op in enumerate(ops):
        if not isinstance(op, dict):
            raise RuntimeError(
                f'letter ledger ops were structurally invalid at {index}')
        kind = str(op.get('op') or '').strip().lower()
        if kind not in _ACTING_OPS:
            raise RuntimeError(
                f'letter ledger ops were structurally invalid at {index}')
    return list(ops)


def request_ops(children, rows, emails, today_iso, client=None, model=None,
                parent_first='the parent', user_id=None):
    """One model call. Returns (ops, meta). Never two full writes."""
    import oneshot_digest as od
    model = model or od._oneshot_model()
    client = client or od._oneshot_client(model)
    prompt = build_ops_prompt(children, rows, emails, today_iso, parent_first)
    resp = client.messages.create(
        model=model, max_tokens=8000,
        messages=[{'role': 'user', 'content': prompt}])
    try:
        od._log_oneshot_call(resp, 'letter_ledger.ops', model, user_id)
    except Exception:
        pass
    stop_reason = getattr(resp, 'stop_reason', None)
    if (isinstance(stop_reason, str)
            and stop_reason.strip().lower() in ('max_tokens', 'length')):
        raise RuntimeError(
            'letter ledger ops response was truncated before completion')
    data = _extract_json(od._response_text(resp))
    if not isinstance(data, dict) or not isinstance(data.get('ops'), list):
        raise RuntimeError(
            'letter ledger ops response was not a complete JSON ops object')
    ops = validate_ops_structure(data['ops'])
    return ops, {
        'model': model, 'prompt_chars': len(prompt),
        'rows_in': len(rows), 'mail_in': len(emails or [])}


# ---------------------------------------------------------------------------
# Applying the day's ops. Deterministic. Every refusal is named.
# ---------------------------------------------------------------------------

def _record(log, op, verdict, reason='', row_id='', **details):
    item = {'op': (op or {}).get('op'),
            'id': row_id or (op or {}).get('id') or '',
            'field': (op or {}).get('field') or '',
            'verdict': verdict, 'reason': reason,
            'quote': _clean((op or {}).get('quote'), 120)}
    item.update(details)
    log.append(item)


def _cited_email(op, emails):
    """The email an op names, or None. 1-indexed, as the prompt numbers
    them. An out-of-range number is not a near miss -- it is a citation
    to nothing, and the op is refused rather than pointed at whichever
    email happens to sit at that index."""
    try:
        idx = int((op or {}).get('email'))
    except (TypeError, ValueError):
        return None
    if idx < 1 or idx > len(emails or []):
        return None
    return emails[idx - 1]


def parent_correct(state, row_id, field, value, day=None):
    """Her tap. The one thing that overwrites a filled field on nobody's
    say-so but hers, and no later inference undoes it.

    W4's signed parent-action route maps directly to this durable row id.
    """
    row = (state.get('rows') or {}).get(row_id)
    if not row or field not in UPDATABLE:
        return state
    cleaned = _day(value) if field == 'date' else _clean(value, 400)
    if not cleaned:
        return state
    row[field] = cleaned
    row['confidence'] = HIGH
    row['provenance'] = 'parent'
    corrected = set(row.get('corrected_fields') or [])
    corrected.add(field)
    row['corrected_fields'] = sorted(corrected)
    if day:
        row['last_seen'] = day
        row['content_changed_at'] = day
    return state


def parent_dismiss(state, row_id, day=None):
    """Settle one visible row because the parent explicitly hid it."""
    row = (state.get('rows') or {}).get(str(row_id or ''))
    if not row:
        return False
    if row.get('status') == 'dismissed':
        return row.get('dismissed_by') == 'parent'
    if row.get('status') in ('done', 'aged'):
        return False
    row['status'] = 'dismissed'
    row['dismissed_by'] = 'parent'
    row['dismissed_at'] = str(day or '')[:10]
    if day:
        row['last_seen'] = str(day)[:10]
    notes = row.setdefault('notes', [])
    notes.append(f"{str(day or '')[:10]}: parent dismissed".strip())
    return True


def parent_undismiss(state, row_id, day=None):
    """Restore a parent-hidden row, including a code-floor false positive."""
    row = (state.get('rows') or {}).get(str(row_id or ''))
    if not row:
        return False
    if row.get('status') == 'open':
        return True
    floor_hidden = row.get('status') == 'floor_hidden'
    parent_hidden = (row.get('status') == 'dismissed'
                     and row.get('dismissed_by') == 'parent')
    if not (floor_hidden or parent_hidden):
        return False
    if floor_hidden and row.get('floor_name'):
        overrides = list(row.get('floor_overrides') or [])
        if row['floor_name'] not in overrides:
            overrides.append(row['floor_name'])
        row['floor_overrides'] = overrides[-20:]
    row['status'] = 'open'
    row['dismissed_by'] = ''
    row['floor_name'] = ''
    row['floor_reason'] = ''
    row['floor_hidden_at'] = ''
    row['restored_at'] = str(day or '')[:10]
    if day:
        row['last_seen'] = str(day)[:10]
    notes = row.setdefault('notes', [])
    notes.append(f"{str(day or '')[:10]}: parent restored".strip())
    return True


def _row_is_kid_shaped(blob, title, children):
    """Registered kid named anywhere on the row, school-shaped, or kid
    vocabulary present. The name check reads the whole blob (title,
    description, source subject), not the title alone -- "Your order has
    shipped" with description "Books for Jack" is Jack's."""
    try:
        from oneshot_digest import _title_names_roster_kid
        if _title_names_roster_kid(blob or title, children):
            return True
    except Exception:
        # Cannot read the roster: be conservative and call it kid-shaped.
        return True
    try:
        from school_items_gap import is_schoolish, school_tokens
        toks = set()
        for c in (children or []):
            toks |= set(school_tokens((c or {}).get('school') or ''))
        if is_schoolish(blob, toks or None):
            return True
    except Exception:
        return True
    return bool(_KID_VOCAB_RE.search(blob or ''))


def parent_life_findings(parsed, children=None):
    """Deterministic floor for a parent's own admin the writer admitted.

    Same shape as the oneshot detectors so `apply_render_floors` treats
    it like one, including the school guard. Recoverable (Hidden footer,
    parent Undo immunizes the row). Never fires on a row that names a
    registered kid, reads school-shaped, or carries kid vocabulary.
    """
    findings = []
    for kind, key, title_key in (
            ('event', 'events', 'title'),
            ('action', 'action_items', 'task')):
        for idx, row in enumerate((parsed or {}).get(key) or []):
            if not isinstance(row, dict):
                continue
            title = (row.get(title_key) or '').strip()
            blob = ' '.join(
                str(row.get(k) or '')
                for k in (title_key, 'description', 'source_subject'))
            low = blob.lower()
            hit = next((n for n in PARENT_LIFE_NEEDLES if n in low), None)
            if not hit:
                continue
            if _row_is_kid_shaped(blob, title, children):
                continue
            findings.append({
                'kind': kind, 'idx': idx, 'title': title,
                'cls': 'parent_life', 'action': 'hide',
                'severity': 'fixable',
                'reason': 'parent-life admin: %s' % hit, 'keep': None,
            })
    return findings


def same_source_twins(state, day):
    """Pairs (survivor_id, twin_id) of open due rows that are provably
    ONE fact seen twice: the same source email, the same kid label, the
    same date (both undated counts), the same kind, and titles that say
    the same thing without one being a to-do about the other.

    This is the one fold the engine allows itself, because every part of
    it is an identity the ledger already recorded rather than a judgment:
    Betty's three forms differ by kid, Alix's four Pre-K days differ by
    date, and "RSVP for the picnic" vs "the picnic" is refused by the
    task-vs-subject rule. The older row survives (it is the one the
    parent has already seen); the twin goes to the Hidden footer with a
    reason naming the survivor, and parent Undo brings it back for good.
    Founder shadow 2026-09-02: "duplicate-like baseball pickup reminders
    remained" -- the engine never folds, and the renderer's own fold is
    forbidden by conservation, so the twin has to be settled here.
    """
    rows = due_entries(state, day)
    pairs = []
    taken = set()
    for i, a in enumerate(rows):
        if a.get('id') in taken:
            # A row already folded away cannot be named as a survivor:
            # the parent must always be able to see the row a Hidden-
            # footer reason points at.
            continue
        for b in rows[i + 1:]:
            if b.get('id') in taken:
                continue
            ga, gb = str(a.get('gmail_id') or ''), str(b.get('gmail_id') or '')
            if not ga or ga != gb:
                continue
            if (a.get('kind') or 'event') != (b.get('kind') or 'event'):
                continue
            if normalize_kid_label(a.get('child')) != normalize_kid_label(
                    b.get('child')):
                continue
            if _day(a.get('date')) != _day(b.get('date')):
                continue
            ta, tb = a.get('title') or '', b.get('title') or ''
            if ll.task_vs_subject(ta, tb):
                continue
            # Identity of words, never containment: one newsletter can
            # carry "Halloween Parade" and "Halloween Parade costume
            # guidelines" on the same day and those are two facts. Only
            # the renderer's clock suffix is forgiven.
            if ll.normalize_title(display_title(ta)) != ll.normalize_title(
                    display_title(tb)):
                continue
            taken.add(b.get('id'))
            pairs.append((a.get('id'), b.get('id')))
    return pairs


def apply_render_floors(state, day, children=None, findings=None):
    """Persist only deterministic code-floor hides on durable row ids.

    The model cannot emit ``floor_hide``. Existing code detectors operate on
    the row's own words, school/curated guards run before mutation, and a
    parent Undo immunizes that row from the same floor on later mornings.

    Two floors live in this module: `parent_life_findings` (runs through
    the same school guard as the oneshot detectors) and `same_source_twins`
    (an identity fold, applied after the guard because it is not a junk
    judgment and always leaves a survivor).
    """
    state = _copy_state(state)
    # Floors mutate durable state, so keep their historical 60-day scope even
    # though the customer renderer receives candidates through day 90.
    parsed = to_parsed(state, day=day, horizon_days=DUE_HORIZON_DAYS)
    if findings is None:
        try:
            import oneshot_digest as od
            findings = []
            findings += od.junk_needle_findings(
                parsed, children, as_of=_day(day))
            findings += od.adult_errand_findings(parsed, children)
            findings += od.adult_only_findings(parsed, children)
            findings += parent_life_findings(parsed, children)
            findings = od.school_guard_flags(
                findings, parsed, children, as_of=_day(day),
                label='letter-ledger-floor')
        except Exception as error:
            # Optional shadow cleanup must never gain deletion authority when
            # its protection check cannot run.
            print(f'[letter-ledger] floor guard failed closed: {error}')
            findings = []
    log = []
    for survivor_id, twin_id in same_source_twins(state, day):
        row = (state.get('rows') or {}).get(twin_id)
        keep = (state.get('rows') or {}).get(survivor_id) or {}
        if not row or row.get('status') != 'open':
            continue
        floor = 'duplicate_same_source'
        if floor in set(row.get('floor_overrides') or []):
            continue
        reason = _clean(
            'same email, same kid, same date as %s: %s'
            % (survivor_id, keep.get('title') or ''), 200)
        row['status'] = 'floor_hidden'
        row['floor_name'] = floor
        row['floor_reason'] = reason
        row['floor_hidden_at'] = _day(day)
        row['last_seen'] = _day(day)
        row.setdefault('notes', []).append(
            f'{_day(day)}: hidden by code floor {floor}: {reason}')
        log.append({'op': 'floor_hide', 'id': twin_id, 'floor': floor,
                    'reason': reason, 'survivor': survivor_id})
    for finding in findings or []:
        if not isinstance(finding, dict) or finding.get('action') != 'hide':
            continue
        if finding.get('report_only') or finding.get('actionable') is False:
            continue
        kind = str(finding.get('kind') or '')
        key = 'action_items' if kind == 'action' else 'events'
        try:
            item = (parsed.get(key) or [])[int(finding.get('idx'))]
        except (IndexError, TypeError, ValueError):
            continue
        row_id = str((item or {}).get('_ledger_id') or '')
        row = (state.get('rows') or {}).get(row_id)
        if not row or row.get('status') != 'open':
            continue
        floor = _clean(finding.get('cls') or 'deterministic_floor', 80)
        if floor in set(row.get('floor_overrides') or []):
            continue
        reason = _clean(finding.get('reason'), 200)
        row['status'] = 'floor_hidden'
        row['floor_name'] = floor
        row['floor_reason'] = reason
        row['floor_hidden_at'] = _day(day)
        row['last_seen'] = _day(day)
        row.setdefault('notes', []).append(
            f'{_day(day)}: hidden by code floor {floor}: {reason}')
        log.append({
            'op': 'floor_hide', 'id': row_id,
            'floor': floor, 'reason': reason,
        })
    return state, log


def _child_proved(value, quote, title, description, children):
    """May we write this kid tag? children=None or empty means the check
    is off (older callers, or we could not read the roster). A crash
    refuses the tag rather than keeping a guess."""
    if not children:
        return True
    try:
        from attribution_rules import attribution_ok_for_child
        return attribution_ok_for_child(
            value, quote, title, description, children)
    except Exception:
        return False


def apply_ops(state, ops, emails, day, self_email='', children=None):
    """Move the ledger by exactly the ops that earned it.

    Returns (state, log). The log names every refusal, because a refusal
    is the interesting half: an op that could not prove itself leaves
    yesterday's row untouched, which is the whole promise -- degrade to
    stale, never to rewritten.
    """
    state = _copy_state(state)
    rows = state['rows']
    log = []
    # Same stamp the ops prompt showed. A quote of next Tuesday from
    # [Calendar facts:] must verify here or the op is dropped.
    emails = _stamp_calendar_facts(emails, day, children)

    for op in (ops or []):
        if not isinstance(op, dict):
            _record(log, {}, 'skipped', 'not an op')
            continue
        kind = str(op.get('op') or '').strip().lower()
        if kind not in _ACTING_OPS:
            _record(log, op, 'skipped', 'unknown op')
            continue

        # ---- the row an op names must be one we already gave a name to.
        # Ops address rows by id, never by title, so an op can never
        # wander onto a look-alike. This is the anti-fold guarantee.
        target = None
        if kind not in ('add', 'ignore_mail', 'ignore_source'):
            target = rows.get(str(op.get('id') or ''))
            if target is None:
                _record(log, op, 'skipped', 'no such row')
                continue
            if target.get('status') in ('dismissed', 'done'):
                _record(log, op, 'skipped', 'row already settled')
                continue

        if kind == 'no_repair':
            _record(log, op, 'applied',
                    _clean(op.get('reason'), 160) or 'no safe repair')
            continue

        # ---- evidence. Repair reads the row's own stored email; every
        # other op reads the new email it cites.
        if kind == 'repair':
            evidence = target.get('evidence') or ''
            source = None
            if not evidence:
                _record(log, op, 'skipped', 'row kept no evidence to repair from')
                continue
        else:
            source = _cited_email(op, emails)
            if source is None:
                _record(log, op, 'skipped', 'cites no email')
                continue
            if (not (source or {}).get('_ledger_direct_source')
                    and not is_primary(source, self_email)):
                # A machine-made summary of her own mailbox can neither
                # add, date, nor corroborate a row.
                _record(log, op, 'skipped', 'cited a round-up, not primary mail')
                continue
            evidence = evidence_of(source)

        if not quote_verifies(op.get('quote'), evidence):
            _record(log, op, 'skipped', 'quote not found in that evidence')
            continue

        if kind == 'ignore_source':
            direct = (source or {}).get('_ledger_direct_source')
            if not isinstance(direct, dict):
                _record(log, op, 'skipped',
                        'ignore_source requires a direct source fact')
                continue
            _record_ignored_source(
                state, source, op.get('reason') or '', day)
            _record(log, op, 'applied', 'source ignored by editorial writer')
            continue

        if kind == 'ignore_mail':
            if isinstance((source or {}).get('_ledger_direct_source'), dict):
                _record(log, op, 'skipped',
                        'direct source facts require ignore_source')
                continue
            _record_ignored_mail(
                state, source, op.get('reason') or '', day)
            _record(log, op, 'applied', 'mail ignored by editorial writer')
            continue

        # A quote proves the email says those words, never that it is
        # ABOUT this row. Repair is already bound to the row's own email;
        # everything that touches an EXISTING row has to clear this too,
        # or any five characters of any new mail could settle any row.
        if target is not None and kind != 'repair' and not email_is_about_row(
                target, source):
            _record(log, op, 'skipped',
                    'that email is not about this row', row_id=target['id'])
            continue

        # ---- the ops themselves
        if kind == 'add':
            direct = (source or {}).get('_ledger_direct_source')
            if (isinstance(direct, dict) and op.get('date')
                    and _day(op.get('date')) != _day(direct.get('date'))):
                _record(log, op, 'skipped',
                        'direct source does not prove that date')
                continue
            row_id = ll.next_id(rows)
            row = new_row(row_id, op, day,
                          evidence=evidence, confidence=HIGH,
                          provenance='mail')
            if isinstance(direct, dict):
                _apply_source_candidate(
                    row, direct, day, children, overwrite=False)
                row['gmail_id'] = ''
                row['source_thread_id'] = ''
                row['source_subject'] = _clean(
                    direct.get('source_label'), 200)
                row['provenance'] = (
                    direct.get('_provenance') or 'source')
            else:
                row['gmail_id'] = (source or {}).get('gmail_id') or ''
                row['source_thread_id'] = _clean(
                    (source or {}).get('thread_id'), 120)
                row['source_subject'] = _clean(
                    (source or {}).get('subject'), 200)
            if not row['title']:
                _record(log, op, 'skipped', 'no title')
                continue
            if not _child_proved(row.get('child'), op.get('quote'),
                                 row.get('title'), row.get('description'),
                                 children):
                row['child'] = ''
                row['notes'].append(
                    'child left blank — the quote did not prove that kid')
            blocked = _settled_lookalike(state, row, day)
            if blocked:
                # She already dealt with this. Do not resurrect it, and do
                # not mint a new id either -- a new id is how a dismissed
                # row comes back wearing a different hat.
                _record(log, op, 'skipped',
                        f'she settled {blocked} and that has not expired',
                        row_id=blocked)
                continue
            published = '' if isinstance(direct, dict) else _published_twin(
                state, row.get('kind') or 'event', row.get('date'),
                row['title'], row.get('description') or '',
                require_source_kind='school_calendar')
            if published:
                # The school's own email restating a published closure is
                # a second source for one fact, not a second row.
                target = rows[published]
                if not target.get('gmail_id'):
                    target['gmail_id'] = row.get('gmail_id') or ''
                    target['source_subject'] = row.get('source_subject') or ''
                    target['source_thread_id'] = row.get('source_thread_id') or ''
                if not target.get('evidence'):
                    target['evidence'] = evidence
                target['confidence'] = HIGH
                target['last_seen'] = day
                target.setdefault('notes', []).append(
                    f'{day}: the school\'s email also states this; '
                    'attached as a second source')
                _record(log, op, 'applied',
                        'corroborated the published-calendar row',
                        row_id=published)
                continue
            twin = _open_lookalike(state, row)
            identity_twin = _same_source_identity_twin(state, row, twin)
            if identity_twin:
                target = rows[identity_twin]
                prior_source = {
                    'gmail_id': target.get('gmail_id') or '',
                    'source_subject': target.get('source_subject') or '',
                    'source_thread_id': target.get('source_thread_id') or '',
                    'source_kind': target.get('source_kind') or 'primary_email',
                }
                incoming_source = {
                    'gmail_id': row.get('gmail_id') or '',
                    'source_subject': row.get('source_subject') or '',
                    'source_thread_id': row.get('source_thread_id') or '',
                    'source_kind': row.get('source_kind') or 'primary_email',
                }
                if prior_source != incoming_source and (
                        prior_source['gmail_id']
                        or prior_source['source_subject']):
                    history = list(target.get('source_history') or [])
                    if prior_source not in history:
                        history.append(prior_source)
                    target['source_history'] = history[-20:]
                old_title = target.get('title') or ''
                target['title'] = row['title']
                target['gmail_id'] = incoming_source['gmail_id']
                target['source_subject'] = incoming_source['source_subject']
                target['source_thread_id'] = incoming_source['source_thread_id']
                target['source_kind'] = incoming_source['source_kind']
                target['evidence'] = evidence
                target['confidence'] = HIGH
                target['last_seen'] = day
                target['content_changed_at'] = day
                target.setdefault('notes', []).append(
                    f'{day}: add retitled the same source fact from '
                    f'"{old_title}" to "{row["title"]}"')
                _record(
                    log, op, 'applied', 'updated same source fact',
                    row_id=identity_twin, field='title',
                    converted_from_add=True)
                continue
            if twin:
                # NOT a fold. A visible duplicate is recoverable by a
                # human glance; a silent fold of a real row is not.
                row['notes'].append(f'resembles {twin}; kept separate on purpose')
            rows[row_id] = row
            _record(log, op, 'applied',
                    'added' + (f' (looks like {twin})' if twin else ''),
                    row_id=row_id)
            continue

        if kind == 'corroborate':
            direct = (source or {}).get('_ledger_direct_source')
            if isinstance(direct, dict):
                _apply_source_candidate(
                    target, direct, day, children, overwrite=False)
                _record(
                    log, op, 'applied', 'corroborated by direct source',
                    row_id=target['id'])
                continue
            source_ref = {
                'gmail_id': (source or {}).get('gmail_id') or '',
                'source_subject': _clean(
                    (source or {}).get('subject'), 200),
                'source_thread_id': _clean(
                    (source or {}).get('thread_id'), 120),
            }
            corroborating = list(target.get('corroborating_sources') or [])
            if source_ref not in corroborating:
                corroborating.append(source_ref)
                target['corroborating_sources'] = corroborating[-20:]
            target['last_seen'] = day
            target.setdefault('notes', []).append(
                f'{day}: new primary mail corroborated this fact')
            _record(log, op, 'applied', 'corroborated', row_id=target['id'])
            continue

        if kind == 'complete' or kind == 'remove':
            target['status'] = 'done' if kind == 'complete' else 'dismissed'
            target['last_seen'] = day
            target['notes'].append(
                f"{day}: {kind} -- {_clean(op.get('reason'), 120) or 'per mail'}")
            _record(log, op, 'applied', kind, row_id=target['id'])
            continue

        field = str(op.get('field') or '').strip().lower()
        value = _clean(op.get('value'), 400)
        if kind == 'repair':
            if field not in REPAIRABLE:
                _record(log, op, 'skipped', 'not a repairable field',
                        row_id=target['id'])
                continue
            if target.get(field):
                # ADDITIVE-ONLY. Repair fills a blank; it does not get to
                # re-decide a filled field from the same email that filled
                # it. This is the line that keeps repair from becoming a
                # daily re-derivation door.
                _record(log, op, 'skipped', 'field already filled',
                        row_id=target['id'])
                continue
            if not value:
                _record(log, op, 'skipped', 'nothing to fill it with',
                        row_id=target['id'])
                continue
            if field == 'date' and not _day(value):
                _record(log, op, 'skipped', 'invalid date',
                        row_id=target['id'])
                continue
            if field == 'child' and not _child_proved(
                    value, op.get('quote'), target.get('title'),
                    target.get('description'), children):
                _record(log, op, 'skipped', 'kid not proved',
                        row_id=target['id'])
                continue
            was_low = target.get('confidence') == LOW
            target[field] = _day(value) if field == 'date' else value
            target['last_seen'] = day
            target['content_changed_at'] = day
            target['confidence'] = HIGH
            target['notes'].append(f'{day}: repaired {field} from its own email')
            _record(log, op, 'applied', f'filled {field}', row_id=target['id'],
                    low_promoted=was_low)
            continue

        # update
        if field not in UPDATABLE:
            _record(log, op, 'skipped', 'not an updatable field',
                    row_id=target['id'])
            continue
        if not value:
            _record(log, op, 'skipped', 'no new value', row_id=target['id'])
            continue
        if field == 'date' and not _day(value):
            _record(log, op, 'skipped', 'invalid date', row_id=target['id'])
            continue
        if field == 'child' and not _child_proved(
                value, op.get('quote'), target.get('title'),
                target.get('description'), children):
            _record(log, op, 'skipped', 'kid not proved',
                    row_id=target['id'])
            continue
        was = target.get(field) or ''
        was_low = target.get('confidence') == LOW
        prior_supersedes = list(target.get('superseded_corrections') or [])
        superseded = (
            field in set(target.get('corrected_fields') or [])
            or any((item or {}).get('field') == field
                   for item in prior_supersedes
                   if isinstance(item, dict)))
        target[field] = _day(value) if field == 'date' else value
        direct = (source or {}).get('_ledger_direct_source')
        if isinstance(direct, dict):
            _apply_source_candidate(
                target, direct, day, children, overwrite=False)
            target['gmail_id'] = ''
            target['source_thread_id'] = ''
            target['source_subject'] = _clean(
                direct.get('source_label'), 200)
            target['source_kind'] = _clean(
                direct.get('source_kind'), 40) or 'source'
        else:
            # The customer-visible source link must prove the current fact,
            # not point at the older message whose value this op replaced.
            prior_source = {
                'gmail_id': target.get('gmail_id') or '',
                'source_subject': target.get('source_subject') or '',
                'source_thread_id': target.get('source_thread_id') or '',
                'source_kind': target.get('source_kind') or 'primary_email',
            }
            incoming_gid = (source or {}).get('gmail_id') or ''
            incoming_subject = _clean((source or {}).get('subject'), 200)
            incoming_thread = _clean((source or {}).get('thread_id'), 120)
            if (prior_source['gmail_id'] or prior_source['source_subject']) and (
                    prior_source['gmail_id'] != incoming_gid
                    or prior_source['source_subject'] != incoming_subject
                    or prior_source['source_thread_id'] != incoming_thread):
                history = list(target.get('source_history') or [])
                if prior_source not in history:
                    history.append(prior_source)
                target['source_history'] = history[-20:]
            target['gmail_id'] = incoming_gid
            target['source_thread_id'] = incoming_thread
            target['source_subject'] = incoming_subject
            target['source_kind'] = 'primary_email'
        target['evidence'] = evidence
        target['provenance'] = (
            direct.get('_provenance') if isinstance(direct, dict)
            else 'mail') or 'source'
        target['last_seen'] = day
        target['content_changed_at'] = day
        target['confidence'] = HIGH
        if superseded:
            # New mail from the school beats her correction -- but never
            # silently. A silent overwrite of a human's correction is its
            # own betrayal, so the row carries the fact and the letter can
            # say it changed.
            target['notes'].append(
                f'{day}: school mail changed {field} to "{value}"; '
                f'your earlier fix ("{was}") was superseded')
            prior_supersedes.append({
                'field': field,
                'prior_value': was,
                'source_value': target.get(field) or value,
                'day': _day(day),
            })
            target['superseded_corrections'] = prior_supersedes[-20:]
            target['corrected_fields'] = [
                f for f in target.get('corrected_fields') or [] if f != field]
        else:
            target['notes'].append(f'{day}: {field} changed to "{value}"')
        _record(log, op, 'applied',
                ('superseded your fix on ' if superseded else 'changed ') + field,
                row_id=target['id'], low_promoted=was_low)

    _mark_read(state, emails)
    return state, log


def _mark_read(state, emails):
    """Remember the mail this day read, so tomorrow asks only about what
    is new. Bounded -- see SEEN_IDS_KEPT.

    A `direct-source:` id is not a Gmail message -- it is the pseudo
    email `source_evidence_emails` mints to hand a published-calendar
    fact to the writer as evidence. It never comes back from Gmail, so
    recording it here buys nothing, and read-receipt bookkeeping is not
    the seam that already governs re-offering a source fact (that is
    `_source_already_current`, an explicit writer ignore, and -- in
    plain mode -- `source_offered`)."""
    seen = state['seen_gmail_ids']
    known = set(seen)
    for em in (emails or []):
        gid = (em or {}).get('gmail_id')
        if not gid or gid.startswith('direct-source:'):
            continue
        if gid not in known:
            seen.append(gid)
            known.add(gid)
    if len(seen) > SEEN_IDS_KEPT:
        state['seen_gmail_ids'] = seen[-SEEN_IDS_KEPT:]
    return state


def _settled_lookalike(state, row, day):
    """The id of a settled row this add would resurrect, or ''.

    Uses W2's suppression rule, which is EXACT on purpose (same title,
    same kid, same date) and never treats a shared source email as
    evidence on its own. The matcher is loose in two directions because
    for diffing a missed match only shows a duplicate; reused as a
    silencing rule that looseness deletes real rows with no way back.
    """
    for entry in (state.get('rows') or {}).values():
        if entry.get('status') not in ('dismissed', 'done'):
            continue
        if ll.tombstone_is_live(entry, day) and ll.settled_blocks(entry, row):
            return entry.get('id') or ''
    return ''


def _open_lookalike(state, row):
    """The id of an open row this add resembles, or ''.

    W2's identity matcher gets first say through ``carry_ids``. A source
    thread can also prove a conservative retitle when kid/date agree and at
    least two title tokens survive. This function only identifies a candidate;
    the caller separately requires exact kid/date/thread before updating it.
    """
    opened = {
        str(entry.get('id') or ''): entry
        for entry in (state.get('rows') or {}).values()
        if entry.get('status') not in ('dismissed', 'done', 'aged')
        and entry.get('id')
    }
    if opened:
        _ledger, assignments = ll.carry_ids(
            opened, [row], row.get('last_seen') or row.get('first_seen') or '')
        assigned = assignments[0] if assignments else None
        if assigned in opened:
            return assigned
    incoming_thread = _clean(row.get('source_thread_id'), 120)
    incoming_tokens = ll.significant_tokens(row.get('title'))
    if not incoming_thread or len(incoming_tokens) < 2:
        return ''
    for entry in opened.values():
        if _clean(entry.get('source_thread_id'), 120) != incoming_thread:
            continue
        if normalize_kid_label(entry.get('child')) != normalize_kid_label(
                row.get('child')):
            continue
        if _day(entry.get('date')) != _day(row.get('date')):
            continue
        if len(incoming_tokens & ll.significant_tokens(
                entry.get('title'))) >= 2:
            return entry.get('id') or ''
    return ''


def _same_source_identity_twin(state, row, twin_id):
    """Return ``twin_id`` only for the non-judgment identity proof.

    The same thread alone is never enough: newsletters contain many facts.
    Kid, date (including both undated), and source thread must all agree.
    """
    twin = (state.get('rows') or {}).get(str(twin_id or ''))
    if not twin:
        return ''
    incoming_thread = _clean(row.get('source_thread_id'), 120)
    if not incoming_thread or incoming_thread != _clean(
            twin.get('source_thread_id'), 120):
        return ''
    if normalize_kid_label(twin.get('child')) != normalize_kid_label(
            row.get('child')):
        return ''
    if _day(twin.get('date')) != _day(row.get('date')):
        return ''
    return str(twin.get('id') or '')


# ---------------------------------------------------------------------------
# Day one: the opening ledger
# ---------------------------------------------------------------------------

def _blank_unproved_child(row, children, quote=''):
    """Clear a kid tag this row cannot prove. Returns True if it blanked."""
    if not children or not isinstance(row, dict):
        return False
    kid = (row.get('child') or '').strip()
    if not kid:
        return False
    # A signed parent correction is direct evidence. The validator may blank
    # an unsupported model guess, but it may not erase what the parent said.
    if 'child' in set(row.get('corrected_fields') or []):
        return False
    proof = ' '.join(value for value in (
        str(quote or '').strip(), str(row.get('evidence') or '').strip())
                     if value)
    if _child_proved(kid, proof,
                     row.get('title'), row.get('description'), children):
        return False
    row['child'] = ''
    notes = row.get('notes')
    if not isinstance(notes, list):
        notes = []
        row['notes'] = notes
    notes.append('child left blank — the row did not prove that kid')
    return True


def scrub_unsure_kids(state, children):
    """Same kid rule as the letter, on rows already in the ledger.

    Name a kid only when the row's own words prove it. Catch-all Family
    and a guessed sibling go blank. Settled rows stay as she left them,
    so a tombstone still blocks the same thing tomorrow. children=None
    or an empty roster leaves tags alone — a missing kid list must not
    wipe every open name.
    """
    if not children:
        return 0
    n = 0
    for row in (state.get('rows') or {}).values():
        if not isinstance(row, dict):
            continue
        if row.get('status') in ('dismissed', 'done'):
            continue
        if _blank_unproved_child(row, children):
            n += 1
    return n


def _base_source_title(value):
    raw = re.sub(r'(?i)^\s*cancell?ed\s*:\s*', '', str(value or ''))
    return ll.normalize_title(raw)


def _source_uids(row):
    values = list((row or {}).get('source_uids') or [])
    if (row or {}).get('source_uid'):
        values.append(row['source_uid'])
    return {str(value) for value in values if value}


def _calendar_source_uid(data):
    """Stable identity for repeated Google notifications of one event.

    Gmail message ids identify reminders, not calendar events. Recurring
    events key on their stated recurrence. One-off events key on the exact
    date, time, and location. A changed date without a real calendar UID stays
    separate instead of silently overwriting a same-title event.
    """
    title = _base_source_title((data or {}).get('title'))
    recurrence = ll.normalize_title((data or {}).get('recurrence') or '')
    if recurrence:
        occurrence = 'recurrence|' + recurrence
    else:
        occurrence = '|'.join((
            _day((data or {}).get('date')),
            ll.normalize_title((data or {}).get('time') or ''),
            ll.normalize_title((data or {}).get('location') or ''),
        ))
    return _clean('google_calendar|' + title + '|' + occurrence, 240)


def _source_field_value(field, value):
    if field in ('date', 'end_date', 'visible_through'):
        return _day(value)
    if field == 'canceled':
        return bool(value)
    cap = {
        'title': 240, 'child': 60, 'time': 30, 'location': 120,
        'description': 400, 'gmail_id': 60, 'source_subject': 200,
        'source_kind': 40, 'source_label': 200, 'source_url': 500,
        'source_uid': 240, 'recurrence': 160,
    }.get(field, 240)
    return _clean(value, cap)


def _apply_source_candidate(row, data, day, children, overwrite=False):
    """Apply fields stated by one trusted source. Empty input never erases."""
    changed = False
    canceled = bool(data.get('canceled'))
    fields = (
        'title', 'date', 'end_date', 'time', 'location', 'description',
        'gmail_id', 'source_subject', 'source_kind', 'source_label',
        'source_url', 'source_uid', 'recurrence',
    )
    corrected = set(row.get('corrected_fields') or [])
    prior_supersedes = list(row.get('superseded_corrections') or [])

    def changed_since_parent_edit(field):
        return (
            field in corrected
            or any(
                isinstance(item, dict) and item.get('field') == field
                for item in prior_supersedes))

    superseded = []
    for field in fields:
        incoming = _source_field_value(field, data.get(field))
        if not incoming:
            continue
        if field == 'title' and not overwrite:
            continue
        if overwrite or not row.get(field):
            if row.get(field) != incoming:
                if overwrite and changed_since_parent_edit(field):
                    superseded.append((field, row.get(field)))
                    corrected.discard(field)
                row[field] = incoming
                changed = True

    incoming_uid = _source_field_value('source_uid', data.get('source_uid'))
    aliases = list(row.get('source_uids') or [])
    if incoming_uid and incoming_uid not in aliases:
        aliases.append(incoming_uid)
        row['source_uids'] = aliases[-20:]
        changed = True

    incoming_child = _source_field_value('child', data.get('child'))
    if incoming_child.lower() in ('unknown', 'n/a', 'none'):
        incoming_child = ''
    if incoming_child and _child_proved(
            incoming_child, data.get('title'), data.get('title'),
            data.get('description'), children):
        if overwrite or not row.get('child'):
            if row.get('child') != incoming_child:
                if overwrite and changed_since_parent_edit('child'):
                    superseded.append(('child', row.get('child')))
                    corrected.discard('child')
                row['child'] = incoming_child
                changed = True

    evidence = str(data.get('_evidence') or '')
    if (evidence and (overwrite or not row.get('evidence'))
            and row.get('evidence') != evidence):
        row['evidence'] = evidence
        changed = True

    if canceled:
        base = re.sub(r'(?i)^\s*cancell?ed\s*:\s*', '',
                      row.get('title') or data.get('title') or '').strip()
        canceled_title = ('Canceled: ' + base) if base else 'Canceled event'
        if row.get('title') != canceled_title:
            row['title'] = canceled_title
            changed = True
        if not row.get('canceled'):
            row['canceled'] = True
            changed = True
        visible = _day(data.get('date')) or _day(day)
        if row.get('visible_through') != visible:
            row['visible_through'] = visible
            changed = True
    elif data.get('_source_change') == 'update' and row.get('canceled'):
        row['canceled'] = False
        row['visible_through'] = ''
        row['title'] = _clean(data.get('title'))
        changed = True

    if changed:
        row['corrected_fields'] = sorted(corrected)
        notes = row.setdefault('notes', [])
        for field, old_value in superseded:
            notes.append(
                f'{day}: source update superseded your {field} correction '
                f'("{old_value}")')
            prior_supersedes.append({
                'field': field,
                'prior_value': old_value or '',
                'source_value': row.get(field) or '',
                'day': _day(day),
            })
        if superseded:
            row['superseded_corrections'] = prior_supersedes[-20:]
        row['last_seen'] = day
        row['content_changed_at'] = day
        row['confidence'] = HIGH
        row['provenance'] = data.get('_provenance') or row.get(
            'provenance') or 'source'
        if (row.get('status') == 'aged' and row.get('date')
                and row['date'] >= _day(day)):
            row['status'] = 'open'
    _blank_unproved_child(row, children, quote=data.get('title') or '')
    return changed


def _published_twin(state, kind, date, title, description='',
                    require_source_kind=None):
    """The ONE open row this fact already lives on, across sources, or ''.

    Identity is date + words, nothing softer: the row must carry the same
    day (or the day inside its date..end_date range), be the same kind,
    and its title must say the same thing as the incoming title (W2's
    containment rule, or the incoming title's significant words all
    present in the row's title and description -- "Yom Kippur" inside
    "No school: Yom Kippur (closed)"). Ambiguity (two candidates) means
    no twin: a visible duplicate is recoverable, a wrong fold is not.

    Founder shadow 2026-09-02 (C+): the school's email and the published
    calendar each produced a Yom Kippur row and an Indigenous Peoples'
    Day row, and the letter printed both. One fact is one row whatever
    source said it; the second source attaches to the first row.
    """
    day_ = _day(date)
    if not day_ or not title:
        return ''
    incoming_tokens = ll.significant_tokens(title)
    found = []
    for row in (state.get('rows') or {}).values():
        if not isinstance(row, dict) or row.get('status') != 'open':
            continue
        if (row.get('kind') or 'event') != (kind or 'event'):
            continue
        if require_source_kind and row.get('source_kind') != require_source_kind:
            continue
        start, end = _day(row.get('date')), _day(row.get('end_date'))
        if not start:
            continue
        if not (start == day_ or (end and start <= day_ <= end)):
            continue
        rt = display_title(row.get('title') or '')
        # Title only. A description is a bag of facts ("No school. Early
        # dismissal the Friday before"), and matching against it would let
        # an "Early dismissal" add be swallowed as corroboration of the
        # holiday it merely mentions -- a distinct fact lost with no row.
        same = (ll.normalize_title(rt) == ll.normalize_title(title)
                or ll.titles_same_thing(rt, title))
        if not same and len(incoming_tokens) >= 2:
            same = incoming_tokens <= ll.significant_tokens(rt)
        if same:
            found.append(row.get('id'))
    return found[0] if len(found) == 1 else ''


def admit_source_rows(state, candidates, day, children=None):
    """One deterministic admission seam for every non-email source.

    Stable source identity may update a row in place. A trusted calendar
    update or cancellation may also act on one exact-title calendar row. If
    identity is ambiguous, a new row remains visible instead of being folded.
    """
    state = _copy_state(state)
    changed_ids = []
    for raw in candidates or []:
        if not isinstance(raw, dict):
            continue
        data = dict(raw)
        title = _clean(data.get('title') or data.get('task'))
        if not title:
            continue
        data['title'] = title
        source_uid = _source_field_value('source_uid', data.get('source_uid'))
        exact = [
            row for row in state['rows'].values()
            if isinstance(row, dict) and source_uid
            and source_uid in _source_uids(row)
        ]
        target = exact[0] if len(exact) == 1 else None
        identity_match = target is not None

        if target is None and data.get('source_kind') == 'google_calendar':
            base = _base_source_title(title)
            incoming_date = _day(data.get('date'))
            matches = [
                row for row in state['rows'].values()
                if isinstance(row, dict)
                and row.get('status') not in ('dismissed', 'done', 'aged')
                and _base_source_title(row.get('title')) == base
                and incoming_date
                and (
                    (row.get('source_kind') == 'google_calendar'
                     and _day(row.get('date')) == incoming_date)
                    or
                    (row.get('provenance') == 'seed'
                     and (not _day(row.get('date'))
                          or _day(row.get('date')) == incoming_date))
                )
            ]
            if len(matches) == 1:
                target = matches[0]

        if target is None and data.get('source_kind') == 'school_calendar':
            twin_id = _published_twin(
                state, data.get('kind') or 'event', data.get('date'),
                title, data.get('description') or '')
            if twin_id:
                target = state['rows'][twin_id]
                # The email is the primary wording; the calendar is a
                # second source. Mark it so tomorrow's identity match on
                # the aliased uid fills gaps only and never retitles.
                target['source_secondary'] = True
                target.setdefault('notes', []).append(
                    f'{_day(day)}: the published school calendar also '
                    'states this; attached as a second source')

        if target is not None:
            explicit_change = data.get('_source_change') in (
                'update', 'cancel')
            source_can_refresh = (
                identity_match
                and data.get('source_kind') != 'google_calendar'
                and not target.get('source_secondary'))
            if _apply_source_candidate(
                    target, data, day, children,
                    overwrite=(explicit_change or source_can_refresh)):
                changed_ids.append(target.get('id'))
            continue

        row_id = ll.next_id(state['rows'])
        row = new_row(
            row_id, data, day, evidence=data.get('_evidence') or '',
            confidence=HIGH,
            provenance=data.get('_provenance') or 'source')
        if not row['title']:
            continue
        if data.get('canceled'):
            _apply_source_candidate(
                row, data, day, children, overwrite=True)
        else:
            _blank_unproved_child(row, children, quote=title)
        blocked = _settled_lookalike(state, row, day)
        if blocked:
            continue
        state['rows'][row_id] = row
        changed_ids.append(row_id)
    return state, changed_ids


def inject_calendar_alert_rows(state, emails, children, day,
                               return_consumed=False):
    """Admit trusted kid calendar notices before the editorial writer.

    A notice is consumed only after source admission produced at least one
    row. Detailed parsing carries every stated field; if it fails, the trusted
    kid-shaped subject still becomes a conservative undated source row rather
    than aging out of the inbox window unseen.
    """
    try:
        import calendar_alert as ca
    except Exception as err:
        print(f'[letter-ledger] calendar-alert import skipped: {err}')
        empty = (state, [], []) if return_consumed else (state, [])
        return empty
    candidates = []
    consumed = []
    for em in emails or []:
        if not isinstance(em, dict):
            continue
        try:
            events = ca.extract_kid_events(
                em, children, today=day, include_cancellations=True)
        except Exception as err:
            print(f'[letter-ledger] calendar-alert extract degraded to '
                  f'proven title: {err}')
            events = ca.fallback_kid_events(em, children)
        if not events:
            continue
        consumed.append(em)
        subject = str(em.get('subject') or '')
        change = ('cancel' if ca.is_canceled_calendar_notice(subject)
                  else 'update' if re.match(
                      r'(?i)^\s*updated\s+invitation\s*:', subject)
                  else 'event')
        for ev in events:
            data = dict(ev)
            data.update({
                'source_kind': 'google_calendar',
                'source_label': 'Google Calendar notification',
                'source_uid': _calendar_source_uid(data),
                '_source_change': change,
                '_provenance': 'calendar_alert',
                '_evidence': evidence_of(em),
            })
            candidates.append(data)
    state, changed = admit_source_rows(
        state, candidates, day, children=children)
    if changed:
        print(f'[letter-ledger] admitted {len(changed)} kid calendar row(s)')
    if return_consumed:
        return state, changed, consumed
    return state, changed


def published_school_candidates(db, user_id, day, strict=False):
    """Read complete dated source claims without making an editorial choice."""
    if db is None or not user_id:
        return []
    try:
        start = _day(day)
        start_date = datetime.strptime(start, '%Y-%m-%d').date()
        academic_end_year = (
            start_date.year + 1 if start_date.month >= 8 else start_date.year)
        finish = start_date.replace(
            year=academic_end_year, month=7, day=31).isoformat()
        facts = db.get_school_calendar_events_for_user(
            user_id, start=start, end=finish) or []
    except Exception as err:
        if strict:
            raise
        print(f'[letter-ledger] school-calendar read skipped: {err}')
        return []
    candidates = []
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        title = _clean(fact.get('title'))
        date = _day(fact.get('date'))
        if not title or not date:
            continue
        school = _clean(fact.get('school_name'), 160)
        school_key = _clean(
            fact.get('school_key') or ll.normalize_title(school), 120)
        raw_uid = _clean(fact.get('raw_uid'), 160)
        source_uid = _clean('|'.join((
            'school_calendar', school_key,
            raw_uid or '|'.join((title, date)),
        )), 240)
        data = {
            'kind': 'event', 'title': title, 'date': date,
            'end_date': _day(fact.get('end_date')),
            'time': '', 'location': school, 'child': '',
            'description': 'From the published school calendar.',
            'source_subject': '',
            'source_kind': 'school_calendar',
            'source_label': ((school + ' published calendar').strip()
                             or 'Published school calendar'),
            'source_url': fact.get('source_url') or '',
            'source_uid': source_uid,
            '_provenance': 'school_calendar',
        }
        candidates.append(data)
    return candidates


def _direct_source_key(data):
    data = data or {}
    payload = '|'.join((
        _clean(data.get('source_uid'), 240),
        _clean(data.get('title'), 240),
        _day(data.get('date')),
        _day(data.get('end_date')),
        _clean(data.get('time'), 30),
        _clean(data.get('location'), 120),
    ))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:24]


def _source_already_current(state, data):
    uid = _clean((data or {}).get('source_uid'), 240)
    if not uid:
        return False
    for row in (state.get('rows') or {}).values():
        if uid not in _source_uids(row):
            continue
        return all((
            _clean(row.get('title'), 240) == _clean(data.get('title'), 240),
            _day(row.get('date')) == _day(data.get('date')),
            _day(row.get('end_date')) == _day(data.get('end_date')),
        ))
    return False


def source_evidence_emails(state, candidates, day):
    """Present non-mail source claims to the same editorial writer.

    A deterministic wrapper supplies provenance and stable identity. It does
    not decide relevance. A changed source assertion gets a new content key;
    an unchanged row or an explicit writer ignore does not reappear daily.
    """
    ignored = {
        str(item.get('source_key') or '')
        for item in (state.get('source_decisions') or [])
        if isinstance(item, dict) and item.get('decision') == 'ignore'
    }
    out = []
    for raw in candidates or []:
        if not isinstance(raw, dict):
            continue
        data = dict(raw)
        key = _direct_source_key(data)
        if not key or key in ignored or _source_already_current(state, data):
            continue
        label = _clean(data.get('source_label'), 200) or 'Published source'
        lines = [
            'PUBLISHED SOURCE FACT',
            f"Title: {_clean(data.get('title'), 240)}",
            f"Date: {_day(data.get('date'))}",
        ]
        if _day(data.get('end_date')):
            lines.append(f"End date: {_day(data.get('end_date'))}")
        if _clean(data.get('time'), 30):
            lines.append(f"Time: {_clean(data.get('time'), 30)}")
        if _clean(data.get('location'), 120):
            lines.append(
                f"Location: {_clean(data.get('location'), 120)}")
        if _clean(data.get('source_url'), 500):
            lines.append(f"Source: {_clean(data.get('source_url'), 500)}")
        out.append({
            'gmail_id': 'direct-source:' + key,
            'thread_id': '',
            'sender': label,
            'subject': label,
            'date': _day(day),
            'body': '\n'.join(lines),
            '_ledger_direct_source': data,
            '_ledger_source_key': key,
        })
    return out


def require_evidence_decisions(evidence):
    """Mark the exact evidence set the one writer must account for.

    The marker is private coordinator metadata. It changes neither the
    source text nor its identity, and keeps this stricter contract off every
    legacy writer path.
    """
    out = []
    for raw in evidence or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        item['_ledger_requires_decision'] = True
        out.append(item)
    return out


def _required_evidence_indices(evidence):
    return {
        index for index, item in enumerate(evidence or [], 1)
        if isinstance(item, dict) and item.get('_ledger_requires_decision')
    }


def validate_evidence_coverage(ops, evidence):
    """Every newly read source gets an explicit one-writer decision."""
    required = _required_evidence_indices(evidence)
    if not required:
        return True
    cited = set()
    for op in ops or []:
        index = _evidence_index(
            (op or {}).get('email'), len(evidence or []))
        if index in required:
            cited.add(index)
    missing = sorted(required - cited)
    if missing:
        raise RuntimeError(
            'letter writer left evidence undecided: ' +
            ','.join(str(index) for index in missing))
    return True


def validate_evidence_application(ops, log, evidence):
    """A refused decision cannot turn unread evidence into remembered mail."""
    required = _required_evidence_indices(evidence)
    for evidence_index in sorted(required):
        applied = False
        for op, result in zip(ops or [], log or []):
            if (_evidence_index(
                    (op or {}).get('email'), len(evidence or []))
                    != evidence_index):
                continue
            if (result or {}).get('verdict') != 'applied':
                raise RuntimeError(
                    f'evidence decision {evidence_index} was refused')
            applied = True
        if not applied:
            raise RuntimeError(
                f'evidence decision {evidence_index} was refused')
    return True


def validate_direct_source_coverage(ops, evidence):
    """A source assertion must receive the writer's explicit decision."""
    direct = {
        index for index, item in enumerate(evidence or [], 1)
        if isinstance(item, dict) and item.get('_ledger_direct_source')
    }
    if not direct:
        return True
    cited = set()
    for op in ops or []:
        try:
            index = int((op or {}).get('email'))
        except (TypeError, ValueError):
            continue
        if index in direct:
            cited.add(index)
    missing = sorted(direct - cited)
    if missing:
        raise RuntimeError(
            'letter writer left a direct source undecided: ' +
            ','.join(str(index) for index in missing))
    return True


def validate_direct_source_application(ops, log, evidence):
    """A refused source decision leaves the whole proposed day unsaved."""
    direct = {
        index for index, item in enumerate(evidence or [], 1)
        if isinstance(item, dict) and item.get('_ledger_direct_source')
    }
    for source_index in sorted(direct):
        applied = False
        for op, result in zip(ops or [], log or []):
            if (_evidence_index(
                    (op or {}).get('email'), len(evidence or []))
                    == source_index
                    and (result or {}).get('verdict') == 'applied'):
                applied = True
                break
        if not applied:
            raise RuntimeError(
                f'direct source decision {source_index} was refused')
    return True


def _evidence_index(value, total):
    try:
        index = int(value)
    except (TypeError, ValueError):
        return None
    return index if 1 <= index <= total else None


def validate_seed_direct_source_coverage(parsed, evidence):
    """The opening full writer must include or explicitly ignore each fact."""
    direct = {
        index for index, item in enumerate(evidence or [], 1)
        if isinstance(item, dict) and item.get('_ledger_direct_source')
    }
    if not direct:
        return True
    by_gid = {
        str((item or {}).get('gmail_id') or ''): index
        for index, item in enumerate(evidence or [], 1)
        if (item or {}).get('gmail_id')
    }
    decided = set()
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            index = _evidence_index(
                row.get('source_email_num'), len(evidence or []))
            if index in direct:
                decided.add(index)
            gid_index = by_gid.get(str(row.get('gmail_id') or ''))
            if gid_index in direct:
                decided.add(gid_index)
    ignored = ((parsed or {}).get('_ignored_source_email_nums')
               or (parsed or {}).get('ignored_source_email_nums') or [])
    for value in ignored:
        index = _evidence_index(value, len(evidence or []))
        if index in direct:
            decided.add(index)
    for gid in (parsed or {}).get('_ignored_source_ids') or []:
        gid_index = by_gid.get(str(gid or ''))
        if gid_index in direct:
            decided.add(gid_index)
    missing = sorted(direct - decided)
    if missing:
        raise RuntimeError(
            'letter writer left a direct source undecided: ' +
            ','.join(str(index) for index in missing))
    return True


def validate_seed_evidence_coverage(parsed, evidence):
    """The opening writer may not silently consume any offered evidence."""
    required = _required_evidence_indices(evidence)
    if not required:
        return True
    by_gid = {
        str((item or {}).get('gmail_id') or ''): index
        for index, item in enumerate(evidence or [], 1)
        if (item or {}).get('gmail_id')
    }
    decided = set()
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            index = _evidence_index(
                row.get('source_email_num'), len(evidence or []))
            if index in required:
                decided.add(index)
            gid_index = by_gid.get(str(row.get('gmail_id') or ''))
            if gid_index in required:
                decided.add(gid_index)
    for key in ('_ignored_email_nums', 'ignored_email_nums',
                '_ignored_source_email_nums', 'ignored_source_email_nums'):
        for value in (parsed or {}).get(key) or []:
            index = _evidence_index(value, len(evidence or []))
            if index in required:
                decided.add(index)
    for key in ('_ignored_email_ids', '_ignored_source_ids'):
        for gid in (parsed or {}).get(key) or []:
            gid_index = by_gid.get(str(gid or ''))
            if gid_index in required:
                decided.add(gid_index)
    missing = sorted(required - decided)
    if missing:
        raise RuntimeError(
            'letter writer left evidence undecided: ' +
            ','.join(str(index) for index in missing))
    return True


def validate_seed_row_evidence(parsed, evidence):
    """Every opening fact must resolve to one source the writer read."""
    by_gid = {
        str((item or {}).get('gmail_id') or '')
        for item in evidence or [] if (item or {}).get('gmail_id')
    }
    total = len(evidence or [])
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            index = _evidence_index(row.get('source_email_num'), total)
            gid = str(row.get('gmail_id') or '')
            if index is not None or (gid and gid in by_gid):
                continue
            raise RuntimeError('opening row has no source evidence')
    return True


def _record_ignored_source(state, source, reason, day):
    direct = (source or {}).get('_ledger_direct_source')
    if not isinstance(direct, dict):
        return False
    decision = {
        'source_key': (source or {}).get('_ledger_source_key')
        or _direct_source_key(direct),
        'source_uid': _clean(direct.get('source_uid'), 240),
        'title': _clean(direct.get('title'), 240),
        'date': _day(direct.get('date')),
        'decision': 'ignore',
        'reason': _clean(reason, 200),
        'decided_at': _day(day),
        'source_url': _clean(direct.get('source_url'), 500),
    }
    decisions = list(state.get('source_decisions') or [])
    decisions = [
        item for item in decisions
        if not (isinstance(item, dict)
                and item.get('source_key') == decision['source_key'])
    ]
    decisions.append(decision)
    state['source_decisions'] = decisions[-1000:]
    return True


def _record_ignored_mail(state, source, reason, day):
    decision = {
        'gmail_id': _clean((source or {}).get('gmail_id'), 160),
        'subject': _clean((source or {}).get('subject'), 200),
        'date': _day((source or {}).get('date')),
        'decision': 'ignore',
        'reason': _clean(reason, 200),
        'decided_at': _day(day),
    }
    decisions = list(state.get('evidence_decisions') or [])
    gid = decision['gmail_id']
    if gid:
        decisions = [
            item for item in decisions
            if not (isinstance(item, dict)
                    and item.get('gmail_id') == gid)
        ]
    decisions.append(decision)
    state['evidence_decisions'] = decisions[-1000:]
    return True


def inject_published_school_rows(state, db, user_id, day, children=None,
                                 strict=False):
    """Legacy deterministic admission used by the old shadow harness.

    The live architecture sends these candidates through the one editorial
    writer. This function remains for historical shadow comparisons only.
    """
    candidates = published_school_candidates(
        db, user_id, day, strict=strict)
    state, changed = admit_source_rows(
        state, candidates, day, children=children)
    if changed:
        print(f'[letter-ledger] admitted {len(changed)} school calendar row(s)')
    return state, changed


_RECURRENCE_WEEKDAYS = {
    'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
    'friday': 4, 'saturday': 5, 'sunday': 6,
}


def _next_weekly_occurrence(current, recurrence, today):
    """Next stated weekday while preserving an every-N-weeks cadence."""
    text = str(recurrence or '').strip().lower()
    names = re.findall(
        r'\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',
        text)
    weekdays = {_RECURRENCE_WEEKDAYS[name] for name in names}
    if not weekdays or not ('weekly' in text or 'weeks' in text):
        return None
    interval_match = re.search(r'\bevery\s+(\d+)\s+weeks?\b', text)
    interval = int(interval_match.group(1)) if interval_match else 1
    interval = max(1, min(interval, 52))
    try:
        anchor = datetime.strptime(_day(current), '%Y-%m-%d').date()
        cursor = datetime.strptime(_day(today), '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None
    anchor_week = anchor - timedelta(days=anchor.weekday())
    horizon = 7 * interval + 7
    for offset in range(horizon + 1):
        candidate = cursor + timedelta(days=offset)
        if candidate.weekday() not in weekdays:
            continue
        candidate_week = candidate - timedelta(days=candidate.weekday())
        week_delta = (candidate_week - anchor_week).days // 7
        if week_delta >= 0 and week_delta % interval == 0:
            return candidate.isoformat()
    return None


def _stale_todo_grace_days():
    """The same grace Digest 2.0's row hygiene gives an overdue to-do
    (imported by name: measurement-parity rule)."""
    try:
        from row_hygiene import STALE_TODO_GRACE_DAYS
        return int(STALE_TODO_GRACE_DAYS)
    except Exception:
        return 3


def advance_and_age_rows(state, day):
    """Advance recurrence and age only facts whose end is provably past.

    A one-off event whose date or end date is before today becomes `aged`,
    which removes it from the due set without erasing its identity or
    provenance. A to-do stays open a few days past its deadline (a form
    due yesterday is still worth a nudge) and then ages the same way --
    the founder's 2026-09-02 shadow still carried an OTC medication form
    and a 20-minute reading task weeks after their dates because "an
    overdue task remains open" had no end. Recurring calendar rows advance
    to the next stated weekday first.
    """
    today = _day(day)
    grace = _stale_todo_grace_days()
    changed = []
    for row in (state.get('rows') or {}).values():
        if not isinstance(row, dict):
            continue
        if row.get('status') in ('dismissed', 'done', 'aged'):
            continue
        row_id = row.get('id')
        if (row.get('kind') == 'event' and row.get('recurrence')
                and not row.get('canceled') and row.get('date')
                and _day(row['date']) < today):
            next_date = _next_weekly_occurrence(
                row.get('date'), row.get('recurrence'), today)
            if not next_date:
                try:
                    import calendar_alert as ca
                    next_date, _clock, _note = ca.parse_when(
                        row.get('recurrence'), today)
                except Exception:
                    next_date = None
            if next_date and next_date >= today:
                row['date'] = next_date
                row['last_seen'] = today
                changed.append(row_id)
                continue
        visible_through = _day(row.get('visible_through'))
        end = (_day(row.get('end_date')) or _day(row.get('date')))
        expired_cancel = bool(row.get('canceled') and visible_through
                              and visible_through < today)
        expired_event = bool(row.get('kind') == 'event' and end and end < today)
        expired_task = False
        if row.get('kind') == 'action' and end and not row.get('recurrence'):
            try:
                due = datetime.strptime(end, '%Y-%m-%d').date()
                now = datetime.strptime(today, '%Y-%m-%d').date()
                expired_task = (now - due).days > grace
            except ValueError:
                expired_task = False
        if expired_cancel or expired_event or expired_task:
            row['status'] = 'aged'
            row['last_seen'] = today
            changed.append(row_id)
    return changed


def seed_from_parsed(state, parsed, emails, day, children=None):
    """Turn one full brief into the opening ledger.

    The spec's first-letter exception, kept honest: day one is today's
    engine, unchanged, and the ledger starts at letter two. This costs
    ONE full write on the first morning and none after -- every later day
    is a single ops call.

    children=None or [] leaves kid tags as the brief wrote them (older
    callers, or a roster we could not read). When a roster is passed, an
    unproved Family or guessed sibling is stored blank -- the same rule
    the letter uses.
    """
    parsed = parsed or {}
    if children:
        try:
            from oneshot_digest import apply_unsure_family_blank
            parsed = apply_unsure_family_blank(parsed, children)
        except Exception as err:
            print(f'[letter-ledger] seed blank-unsure skipped (non-fatal): {err}')
    state = _copy_state(state)
    by_gid = {(e or {}).get('gmail_id'): e for e in (emails or [])}
    by_num = {
        index: item for index, item in enumerate(emails or [], 1)
        if isinstance(item, dict)
    }
    seeded = []
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for item in ((parsed or {}).get(key) or []):
            if not isinstance(item, dict):
                continue
            data = dict(item)
            data['kind'] = kind
            if kind == 'action':
                data['date'] = item.get('deadline')
            source_from_gid = by_gid.get(item.get('gmail_id'))
            source = source_from_gid
            if source is None:
                source = by_num.get(_evidence_index(
                    item.get('source_email_num'), len(emails or [])))
            direct_source = isinstance(
                (source or {}).get('_ledger_direct_source'), dict)
            title_probe = dict(data)
            title_probe['gmail_id'] = ''
            confidence = (
                HIGH if source is not None and (
                    direct_source
                    or (source_from_gid is not None
                        and email_is_about_row(title_probe, source)))
                else LOW)
            row_id = ll.next_id(state['rows'])
            row = new_row(row_id, data, day,
                          evidence=evidence_of(source) if source else '',
                          confidence=confidence,
                          provenance='seed')
            if source:
                row['source_thread_id'] = _clean(
                    source.get('thread_id'), 120)
                direct = source.get('_ledger_direct_source')
                if isinstance(direct, dict):
                    _apply_source_candidate(
                        row, direct, day, children, overwrite=False)
                    row['gmail_id'] = ''
                    row['source_thread_id'] = ''
                    row['source_subject'] = _clean(
                        direct.get('source_label'), 200)
                    row['provenance'] = (
                        direct.get('_provenance') or 'source')
            if not row['title']:
                continue
            _blank_unproved_child(row, children)
            state['rows'][row_id] = row
            seeded.append(row_id)
    ignored = (parsed.get('_ignored_source_email_nums')
               or parsed.get('ignored_source_email_nums') or [])
    for value in ignored:
        index = _evidence_index(value, len(emails or []))
        source = by_num.get(index)
        if source:
            _record_ignored_source(
                state, source, 'opening writer excluded this source fact', day)
    for gid in parsed.get('_ignored_source_ids') or []:
        source = by_gid.get(str(gid or ''))
        if source:
            _record_ignored_source(
                state, source, 'opening writer excluded this source fact', day)
    ignored_mail = (parsed.get('_ignored_email_nums')
                    or parsed.get('ignored_email_nums') or [])
    for value in ignored_mail:
        index = _evidence_index(value, len(emails or []))
        source = by_num.get(index)
        if source and not source.get('_ledger_direct_source'):
            _record_ignored_mail(
                state, source, 'opening writer excluded this mail', day)
    for gid in parsed.get('_ignored_email_ids') or []:
        source = by_gid.get(str(gid or ''))
        if source and not source.get('_ledger_direct_source'):
            _record_ignored_mail(
                state, source, 'opening writer excluded this mail', day)
    _mark_read(state, emails)
    return state, seeded


# ---------------------------------------------------------------------------
# Rendering the ledger
# ---------------------------------------------------------------------------

def row_is_due(row, day, horizon_days=DUE_HORIZON_DAYS):
    """Does this open row belong in TODAY's letter? Undated rows always
    do. A dated row is due once its date is within the horizon; a row
    past its date is still due until aging retires it."""
    date = _day((row or {}).get('date'))
    if not date:
        return True
    try:
        start = datetime.strptime(date, '%Y-%m-%d').date()
        today = datetime.strptime(_day(day), '%Y-%m-%d').date()
    except ValueError:
        return True
    return (start - today).days <= int(horizon_days)


def due_entries(state, day, horizon_days=DUE_HORIZON_DAYS):
    """Open rows inside the due window, in ledger order."""
    return [r for r in open_entries(state)
            if row_is_due(r, day, horizon_days)]


def render_entries(state, day):
    """Rows selected by the same adaptive 30/60/90 output projection."""
    day = _day(day or datetime.now().strftime('%Y-%m-%d'))
    parsed = to_parsed(
        state, day=day, horizon_days=RENDER_SUPPLY_HORIZON_DAYS)
    from digest_sender import one_brain_render_projection
    projected = one_brain_render_projection(
        parsed, datetime.strptime(day, '%Y-%m-%d').date())
    rendered_ids = {
        str(item.get('_ledger_id') or '').strip()
        for key in ('events', 'action_items')
        for item in projected.get(key) or []
        if isinstance(item, dict)
        if str(item.get('_ledger_id') or '').strip()
    }
    return [row for row in open_entries(state)
            if str(row.get('id') or '').strip() in rendered_ids]


def to_parsed(state, email_count=0, day=None,
              horizon_days=RENDER_SUPPLY_HORIZON_DAYS):
    """The ledger as the parsed dict the 2.0 renderer already eats.

    Rows are carried word-for-word out of the ledger. Nothing here
    re-decides anything -- if a title reads oddly, it reads oddly exactly
    as it did yesterday, which is the point being tested.

    Only DUE rows render (see `row_is_due`). Rows beyond the window are
    listed in `_letter_ledger_carried_ids` so the manifest can say they
    exist; they are not lost, they are simply not today's.
    """
    day = _day(day or datetime.now().strftime('%Y-%m-%d'))
    events, actions = [], []
    floor_hidden = []
    for row in (state.get('rows') or {}).values():
        if not isinstance(row, dict) or row.get('status') != 'floor_hidden':
            continue
        if not row_is_due(row, day, horizon_days):
            # A hidden row beyond the window would name a survivor the
            # letter does not print; it joins the footer when it is due.
            continue
        floor_hidden.append({
            'id': row.get('id') or '',
            'title': row.get('title') or '',
            'date': row.get('date') or '',
            'floor_name': row.get('floor_name') or '',
            'floor_reason': row.get('floor_reason') or '',
        })
    due_ids = []
    carried_ids = []
    for row in open_entries(state):
        if not row_is_due(row, day, horizon_days):
            carried_ids.append(row.get('id'))
            continue
        due_ids.append(row.get('id'))
        if row.get('kind') == 'action':
            actions.append({
                'task': row.get('title', ''),
                'deadline': row.get('date') or '',
                'child': row.get('child') or '',
                'urgency': row.get('urgency') or 'medium',
                'description': row.get('description') or '',
                'source_subject': row.get('source_subject') or '',
                'gmail_id': row.get('gmail_id') or '',
                'source_kind': row.get('source_kind') or '',
                'source_label': row.get('source_label') or '',
                'source_url': row.get('source_url') or '',
                'parent_actionable': 1,
                '_changed_since_parent_edit': bool(
                    row.get('superseded_corrections')),
                '_ledger_id': row.get('id'),
            })
        else:
            events.append({
                'title': row.get('title', ''),
                'date': row.get('date') or '',
                'end_date': row.get('end_date') or '',
                'time': row.get('time') or '',
                'child': row.get('child') or '',
                'location': row.get('location') or '',
                'description': row.get('description') or '',
                'source_subject': row.get('source_subject') or '',
                'gmail_id': row.get('gmail_id') or '',
                'source_kind': row.get('source_kind') or '',
                'source_label': row.get('source_label') or '',
                'source_url': row.get('source_url') or '',
                '_changed_since_parent_edit': bool(
                    row.get('superseded_corrections')),
                '_ledger_id': row.get('id'),
            })
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
            '_email_count': email_count, '_from_letter_ledger': True,
            '_one_brain_two_layer': True,
            '_letter_ledger_due_ids': due_ids,
            '_letter_ledger_carried_ids': carried_ids,
            '_letter_ledger_floor_hidden': floor_hidden}


# ---------------------------------------------------------------------------
# Comparing against the letter that actually shipped
# ---------------------------------------------------------------------------

_TRAILING_TIME_RE = re.compile(
    r"""[\s,·-]*\b(?:
        \d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?\s*(?:[-–]|to)\s*
        \d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)
      | \d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)
    )\s*$""", re.IGNORECASE | re.VERBOSE)


def display_title(title):
    """A delivered row's title with the renderer's display furniture
    removed: a trailing clock ("Mattheo's party 12 pm", "Pickup 3:30-5
    pm"). The ledger stores the bare title, so the comparison must too."""
    t = str(title or '').strip()
    t = _TRAILING_TIME_RE.sub('', t).strip(' ,·-–')
    return t


def dedupe_shipped(rows, ledger_rows=None):
    """Fold the delivered HTML's repeats of one row (several sections,
    formatting-only variants) -- but only the repeats the LEDGER cannot
    account for. A delivered row carries no date, so four "Pre-K
    Transition, Whole Group" / Lucie rows may be four real days; they
    fold only down to however many rows the ledger holds under that
    (title, kid), never below one."""
    allowance = {}
    for r in ledger_rows or []:
        key = (ll.normalize_title(display_title(r.get('title'))),
               normalize_kid_label(r.get('child')))
        allowance[key] = allowance.get(key, 0) + 1
    seen = {}
    out = []
    for r in rows or []:
        key = (ll.normalize_title(display_title(r.get('title'))),
               normalize_kid_label(r.get('child')))
        if not key[0]:
            continue
        cap = max(1, allowance.get(key, 0))
        if seen.get(key, 0) >= cap:
            continue
        seen[key] = seen.get(key, 0) + 1
        out.append(dict(r, title=display_title(r.get('title'))))
    return out


def rows_from_shipped(html):
    """What a parent actually saw, read back out of the delivered HTML.

    Carries the row's stored item id when the markup has one. Every
    affordance link in a delivered letter (+ Calendar, Hide, Did it)
    names `kind` and `id`, so a delivered letter is not the anonymous
    text it looks like -- it identifies its own rows. The matcher never
    needs this (a shadow ledger has no stored ids to match against), but
    comparing two DELIVERED letters does, and there it turns an inference
    into a fact.
    """
    try:
        from letter_grader import parse_letter
        parsed = parse_letter(html or '')
    except Exception:
        return []
    out = []
    for r in (parsed.get('rows') or []):
        pills = [p for p in (r.get('pills') or []) if p]
        out.append({'title': r.get('title') or '',
                    'child': pills[0] if pills else '',
                    'item_kind': r.get('kind') or '',
                    'item_id': r.get('id') or ''})
    return out


def compare_shipped_pair(html_a, html_b):
    """Two DELIVERED letters, one night apart, compared by stored row id.

    This is the honest version of the amnesia measurement. W1 compared
    titles, which cannot tell "gone" from "still here under another name",
    and the ledger's own matcher is deliberately reluctant so it reports
    that ambiguity rather than resolving it. Both letters carry their
    rows' database ids, so for any row present in both there is nothing
    to infer: it is the same row, and we can simply read what changed.

    Rows with no id fall back to the matcher, and are reported as such
    rather than folded into the exact counts.
    """
    a, b = rows_from_shipped(html_a), rows_from_shipped(html_b)
    ids_a, ids_b, twice = {}, {}, []
    for side, rows, into in (('a', a, ids_a), ('b', b, ids_b)):
        for row in rows:
            key = row['item_id']
            if not key:
                continue
            if key in into:
                # One stored row rendered twice in one letter. Keeping the
                # first is arbitrary and fine for a report -- but it must
                # not be SILENT, because a letter showing the same stored
                # row under two titles is worth someone's attention.
                twice.append({'side': side, 'id': key,
                              'titles': [into[key]['title'], row['title']]})
                continue
            into[key] = row

    kept, changed_child, changed_title = [], [], []
    for key in sorted(set(ids_a) & set(ids_b)):
        ra, rb = ids_a[key], ids_b[key]
        kept.append(key)
        if normalize_kid_label(ra['child']) != normalize_kid_label(rb['child']):
            changed_child.append({'id': key, 'title': ra['title'],
                                  'was': ra['child'], 'now': rb['child']})
        elif ll.normalize_title(ra['title']) != ll.normalize_title(rb['title']):
            changed_title.append({'id': key, 'was': ra['title'],
                                  'now': rb['title']})

    gone = [ids_a[k] for k in sorted(set(ids_a) - set(ids_b))]
    arrived = [ids_b[k] for k in sorted(set(ids_b) - set(ids_a))]
    return {
        'rows_a': len(a), 'rows_b': len(b),
        'identified_a': len(ids_a), 'identified_b': len(ids_b),
        'unidentified_a': len(a) - sum(1 for r in a if r['item_id']),
        'unidentified_b': len(b) - sum(1 for r in b if r['item_id']),
        'kept': len(kept),
        'gone': gone,
        'arrived': arrived,
        'changed_child': changed_child,
        'changed_title': changed_title,
        'rendered_twice': twice,
    }


def normalize_kid_label(value):
    """A pill as identity. Family and a blank are the same absence of a
    name; two different names are two different children."""
    v = ll.normalize_title(value)
    return '' if v in ('', 'family', 'unknown', 'both', 'everyone') else v


def _carried_rows_sample(rows, day, limit=10):
    """A bounded hand-grade sample of facts the ledger froze in place."""
    sample = []
    for row in rows:
        if row.get('confidence') != HIGH:
            continue
        unchanged_since = (
            row.get('content_changed_at') or row.get('first_seen') or '')
        carried_days = ll._days_between(unchanged_since, day)
        if carried_days is None or carried_days < 3:
            continue
        sample.append({
            'id': row.get('id') or '',
            'title': row.get('title') or '',
            'child': row.get('child') or '',
            'date': row.get('date') or '',
            'carried_days': carried_days,
            'evidence_excerpt': _clean(row.get('evidence'), 280),
        })
        if len(sample) >= max(0, int(limit)):
            break
    return sample


def compare_to_shipped(state, shipped_html, day=None):
    """Explain every difference between the ledger's letter and the real one.

    Uses W2's matcher, which is deliberately reluctant: a missed match
    here shows up as one row on each side rather than a false "same".
    That is the safe direction for a report whose whole job is to be
    explainable.

    ONE CONFOUND, NAMED RATHER THAN HIDDEN. The shipped letter went
    through the pre-send checker, which can hide a row; the ledger's
    letter does not (that would be a second model call, and W3 spends
    one). So a row on the ledger and absent from the shipped letter is
    either a row the live engine forgot -- the 27% this exists to
    measure -- or a row it wrote and the checker hid. This comparison
    cannot separate them, and the reason text says so rather than
    reporting every one as amnesia.

    "Explainable" is the exit criterion, so each side gets a REASON drawn
    from the ledger's own record rather than a shrug. Three of them are
    the ones worth acting on:

      * a ledger row the live letter dropped, still in the future -- that
        is the 27%, and the whole reason this engine exists;
      * a ledger row whose date has passed -- the live letter was right
        to drop it and the ledger's renderer keeps it out too, so this is
        bookkeeping, not a finding;
      * a shipped row the ledger SETTLED -- she dealt with it and the
        live letter, having no memory, wrote it again. Also the 27% seen
        from the other end.
    """
    day = _day(day or datetime.now().strftime('%Y-%m-%d'))
    # Compare the exact adaptive candidate set the output renderer receives.
    # Durable floors and twin mutation remain scoped to 60 days, but a sparse
    # letter expands to 90; comparison must not call a rendered day-75 row
    # absent from the ledger.
    ledger_rows = render_entries(state, day)
    carried = len(open_entries(state)) - len(ledger_rows)
    shipped_raw = rows_from_shipped(shipped_html)
    shipped = dedupe_shipped(shipped_raw, ledger_rows)
    pairing = ll.match_letters(ledger_rows, shipped)

    only_ledger = []
    for i in pairing['vanished']:
        row = ledger_rows[i]
        past = bool(row.get('date')) and _day(row['date']) < day
        only_ledger.append({
            'id': row.get('id'), 'title': row.get('title'),
            'child': row.get('child'), 'date': row.get('date'),
            'why': ('its date has passed; the live letter was right to drop it'
                    if past else
                    'carried since %s and still ahead. The live letter either '
                    're-derived itself without it, or wrote it and its '
                    'pre-send checker hid it -- this comparison cannot tell '
                    'those apart, because the ledger letter is not checked'
                    % row.get('first_seen')),
            'expected': not past,
        })

    # Before calling anything lost, check whether the SAME WORDS are
    # sitting on the other side and a refusal simply kept them apart.
    same_words = []
    claimed_l, claimed_s = set(), set()
    for li in pairing['vanished']:
        for si in pairing['appeared']:
            if li in claimed_l or si in claimed_s:
                continue
            lrow, srow = ledger_rows[li], shipped[si]
            if not _same_words(lrow.get('title'), srow.get('title')):
                continue
            why = refusal_between(lrow, srow)
            if not why:
                continue
            claimed_l.add(li)
            claimed_s.add(si)
            same_words.append({
                'id': lrow.get('id'), 'title': lrow.get('title'),
                'shipped_title': srow.get('title'),
                'why': 'the same thing is in both letters; they were not '
                       'matched because ' + why,
            })
    only_ledger = [r for j, r in enumerate(only_ledger)
                   if pairing['vanished'][j] not in claimed_l]

    settled = [e for e in (state.get('rows') or {}).values()
               if (e or {}).get('status') in ('dismissed', 'done')]
    only_shipped = []
    for i in pairing['appeared']:
        if i in claimed_s:
            continue
        row = shipped[i]
        gone = _settled_match(settled, row)
        only_shipped.append({
            'title': row.get('title'), 'child': row.get('child'),
            'why': ('the ledger has this settled as %s (%s); the live letter '
                    'has no memory and wrote it again' % (gone['status'], gone['id'])
                    if gone else
                    'in the real letter; no op ever admitted it to the ledger '
                    '(the op log names the day it was first quoted, or that it '
                    'never was)'),
            'settled_as': (gone or {}).get('id') or '',
        })
    return {
        'day': day,
        'ledger_rows': len(ledger_rows),
        'carried_beyond_window': carried,
        'shipped_rows': len(shipped),
        'shipped_rows_raw': len(shipped_raw),
        'shipped_duplicates_folded': len(shipped_raw) - len(shipped),
        'both': len(pairing['matched']),
        'only_in_ledger': only_ledger,
        'only_in_shipped': only_shipped,
        'same_words_not_matched': same_words,
        'carried_rows_sample': _carried_rows_sample(ledger_rows, day),
    }


def refusal_between(a, b):
    """Which of W2's hard refusals kept these two apart, or ''.

    Only asked about rows whose WORDS already look like the same thing.
    The refusals are right and are not being relaxed -- naming them is
    the point. "Lost overnight" and "still there, re-attributed to the
    other child overnight" are different findings with different fixes,
    and a report that calls the second one a loss hides a real defect
    inside a number.
    """
    ka, kb = ll.row_key(a), ll.row_key(b)
    if not ll.kids_compatible(ka['kid'], kb['kid']):
        return 'the kid pill changed (%s -> %s)' % (
            ka['kid'] or '-', kb['kid'] or '-')
    if not ll.dates_compatible(ka['date'], kb['date']):
        return 'the date changed (%s -> %s)' % (
            ll._day(ka['date']) or '-', ll._day(kb['date']) or '-')
    if ll.task_vs_subject(ka['title'], kb['title']):
        return 'one is a to-do about the other, not the same row'
    if not ll.titles_same_thing(ka['title'], kb['title']):
        # The remaining refusal in W2 is the differing-numbers rule, which
        # is what keeps Week 9 apart from Week 11. It also fires when the
        # renderer appends a clock -- "Mattheo's 8th Birthday Party" and
        # "Mattheo's 8th Birthday Party 12 pm" -- and calling that a loss
        # plus a new row is two wrong findings instead of one right one.
        na = set(re.findall(r'\d+', ll.normalize_title(ka['title'])))
        nb = set(re.findall(r'\d+', ll.normalize_title(kb['title'])))
        if na != nb:
            return 'the numbers in the title differ (%s vs %s)' % (
                ', '.join(sorted(na)) or 'none', ', '.join(sorted(nb)) or 'none')
        return 'the titles are too far apart for the matcher'
    return ''


def _same_words(a, b):
    """Do these two titles say the same thing, ignoring every refusal?

    Deliberately looser than the matcher: this only ever decides whether
    a difference is worth EXPLAINING, never whether two rows are one.
    """
    sa, sb = ll.strip_shared_prefix(a, b)
    na, nb = ll.normalize_title(sa), ll.normalize_title(sb)
    if na and na == nb:
        return True
    ta, tb = ll.significant_tokens(sa), ll.significant_tokens(sb)
    if not ta or not tb:
        return False
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(small) >= 2 and small <= big


def _settled_match(settled, row):
    """A settled ledger row this shipped row is, or None. Title identity
    only -- the shipped side is read out of HTML and carries no date or
    id, so this is a REPORT hint and never suppresses anything."""
    for entry in settled:
        if ll.normalize_title(entry.get('title')) == ll.normalize_title(
                row.get('title')):
            return entry
    return None


# ---------------------------------------------------------------------------
# Artifacts. The only thing this engine produces.
# ---------------------------------------------------------------------------

# The ledger DAY is in the name, not just the wall clock: two runs of the
# same day (a re-run after a crash) must not land on one filename and
# silently overwrite each other's evidence.
_ARTIFACT_RE = re.compile(
    r'^(?:'
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}_[a-z0-9._-]+\.(?:html|json)'
    r'|'
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{12}_[a-z0-9._-]+'
    r'_[0-9a-f]{10}_[0-9a-f]{12}\.plain\.(?:html|json|txt)'
    r')$')


RUNS_REPORT_NAMESPACE = 'letter_ledger_runs'

_ARTIFACT_TYPES = {'html': 'text/html; charset=utf-8',
                   'txt': 'text/plain; charset=utf-8',
                   'json': 'application/json'}


def artifact_dir():
    """The local folder the run files used to live in on the persistent disk.

    Run files now go through `report_store` under `letter_ledger_runs/` (the
    same namespace `letter_ledger_shadow` writes to). This folder is only the
    report store's local fallback, used until R2 is configured, and the place
    older files are still read from."""
    return os.path.join(_legacy_ledger_dir(), 'runs')


def save_artifact(email, suffix, body, day=None, label=None):
    """Store one run file. Returns where it landed (an `r2://` URL, or a local
    path in the fallback), or None if the store said no.

    A failed store is a report problem, not a ledger problem --
    yesterday's list still advanced. The caller must not treat a failed
    write as a failed day, or a glitch in the report store
    would throw away the one turn we already spent. Never raises.

    `label` overrides the filename's email part (e.g. `alixgrosbard.plain`
    for a plain-mode run) so the two shadows never share an artifact.
    """
    try:
        import report_store
        stamp = _day(day) or datetime.now().strftime('%Y-%m-%d')
        clock = datetime.now().strftime('%H%M%S')
        name = f'{stamp}_{clock}_{label or _local(email)}.{suffix}'
        where = report_store.put(
            f'{RUNS_REPORT_NAMESPACE}/{name}', body or '',
            _ARTIFACT_TYPES.get(suffix, 'application/octet-stream'),
            fallback_dir=artifact_dir())
        if not where:
            print(f'[letter-ledger] could not save {suffix} for {email}')
            return None
        print(f'[letter-ledger] saved {where}')
        return where
    except Exception as err:
        print(f'[letter-ledger] could not save {suffix} for {email}: {err}')
        return None


def read_artifact(name):
    """The bytes of a listed artifact, or None. Refuses anything that is not
    a basename we wrote ourselves."""
    import report_store
    base = os.path.basename(name or '')
    if not _ARTIFACT_RE.fullmatch(base):
        return None
    return report_store.get(f'{RUNS_REPORT_NAMESPACE}/{base}',
                            fallback_dir=artifact_dir())


def list_artifacts(limit=60):
    import report_store
    items = report_store.list(
        f'{RUNS_REPORT_NAMESPACE}/', limit=1000, fallback_dir=artifact_dir(),
        recursive=False)
    items = [i for i in items
             if _ARTIFACT_RE.fullmatch(i['key'].split('/', 1)[1])]
    items.sort(key=lambda i: i['key'], reverse=True)
    return [{'name': i['key'].split('/', 1)[1], 'bytes': i['bytes'],
             'mtime': i['mtime']} for i in items[:limit]]


# ---------------------------------------------------------------------------
# One shadow day
# ---------------------------------------------------------------------------

def shipped_letter_html(db, user_id, day, lookback_days=3):
    """The most recent letter that actually went out, on or before `day`.

    Resend HTML is what Gmail showed her. The stored copy is the honest
    fallback -- the same render captured at send time -- and 'missing' is
    reported as missing rather than as an empty letter, because a day we
    could not read is not a day with nothing in it.

    It walks BACKWARDS from `day` because of when this runs. The shadow
    fires in the 02:00-08:00 UTC quiet band -- the only hours where a
    per-family model call cannot land on top of a send -- and her letter
    goes out around 11:00, so at 02:30 today's letter does not exist yet.
    Comparing against yesterday morning's is the honest option; pretending
    there was no letter would be the dishonest one. The day actually used
    comes back with the HTML so the report can say which morning it read.
    """
    try:
        import delivered_letter_history as history
        for back in range(int(lookback_days) + 1):
            probe = history.shift_days(_day(day), -back)
            rows = history.digest_rows_in_window(
                db, user_id, probe, history.shift_days(probe, 1))
            if not rows:
                continue
            row = rows[-1]
            html, source = history.fetch_delivered_html(
                row.get('resend_message_id'), row.get('digest_content'))
            if html:
                return html, f'{source} ({probe})'
        return '', f'no letter found in the {lookback_days + 1} days to {day}'
    except Exception as e:
        return '', f'unreadable: {type(e).__name__}'


def already_ran(state, day):
    """Did this ledger already take its one turn today?"""
    return any(str((h or {}).get('day')) == _day(day)
               for h in (state.get('history') or []))


def claim_day(email, day, plain=False):
    """Take today's single turn, or return False because someone else has.

    The tick rides the watchdog sweep, and that sweep runs from TWO
    independent processes -- the `dailynest-watchdog` cron every 10
    minutes and the in-process APScheduler backup every 5. Checking the
    history and then spawning is a read-then-write across processes, so
    both can pass the check in the same minute, both fetch Gmail, both
    call the model, and the slower save silently overwrites the other.

    `app_state.claim` is one statement in the database, so it is atomic
    across processes and boxes, which a lock inside one worker would not.
    The claim is taken BEFORE the
    thread starts, so a claim can only be spent by a run that actually
    began. If that run then dies, the day is spent -- the right trade:
    a missed morning is a gap in a shadow report, a doubled morning is
    two model calls and a clobbered ledger.

    A `plain` run claims a separate row (`<local>-plain_<day>`) so the
    gated shadow and the plain shadow can both run the same family the
    same day without racing each other's claim.
    """
    import app_state
    suffix = '-plain' if plain else ''
    name = f'{_local(email)}{suffix}_{_day(day)}'
    try:
        # A claim spent on the old disk file before this moved to the
        # database still counts, so the deploy day cannot run twice.
        if os.path.exists(os.path.join(_legacy_ledger_dir(), 'claims', name)):
            return False
        won = app_state.claim(f'{LEDGER_CLAIM_KEY}:{name}', '1')
    except Exception as e:
        # An unreadable store must not turn into a doubled run.
        print(f'[letter-ledger] could not claim {day} for {email}: {e}')
        return False
    if won:
        try:
            app_state.prune(f'{LEDGER_CLAIM_KEY}:', 14)
        except Exception:
            pass
    return bool(won)


def release_day(email, day, plain=False):
    """Give today's turn back, but only where retrying is free.

    Called when a run died before it chose a mode -- i.e. before any
    model call and before any state was written. Retrying from there
    costs nothing and cannot double anything, and losing a whole morning
    of a three-morning proof to one transient Gmail error would be a
    silly way to spend a day. A run that got as far as a mode keeps its
    claim.
    """
    import app_state
    suffix = '-plain' if plain else ''
    name = f'{_local(email)}{suffix}_{_day(day)}'
    key = f'{LEDGER_CLAIM_KEY}:{name}'
    try:
        held = app_state.get(key) is not None
        if held:
            app_state.delete(key)
        legacy = os.path.join(_legacy_ledger_dir(), 'claims', name)
        if os.path.exists(legacy):
            os.remove(legacy)
            held = True
        return held
    except Exception:
        return False


def shadow_skip_reason(db, user):
    """Why a shadow should NOT be attempted for this family today, or ''.

    Two reads, both fail-open to '' (an unreadable answer runs the shadow
    as before). First the fleet's own "this family is supposed to be
    quiet" predicate -- `digest_recovery._intentionally_quiet`, imported
    by name so the shadow and the recovery pass cannot drift on what
    quiet means (account off, digests paused, vacation, stopped, marked
    for reconnect). Then a direct look for a Gmail token row, because a
    family whose tokens were DELETED rather than flagged carries no
    reauth mark and still cannot be read.

    Nora, 2026-09-14 and again 2026-09-15 (Render logs): her shadow was
    claimed, failed on "No OAuth tokens found", handed the day back, and
    was claimed again by the next 5-minute tick -- about 70 attempts a
    night for the whole quiet window. It spent no model call (the fetch
    failed first) but it is a broken loop, and the same release path
    would also re-pay a Gmail fetch all night for an account whose token
    refresh fails. The AI-cost plan's Step F: fix ownership defects where
    the logs show them.
    """
    if not user:
        return ''
    try:
        import digest_recovery
        quiet = digest_recovery._intentionally_quiet(db, user)
        if quiet:
            return quiet
    except Exception:
        pass
    try:
        if user.get('id') and not db.get_user_tokens(user['id']):
            return 'no Gmail tokens'
    except Exception:
        pass
    return ''


def shadow_failure_keeps_claim(error_text):
    """True when a failed shadow run should KEEP its day claim rather than
    hand it back for the next tick to retry.

    The release-on-failure in `spawn_shadow_day` exists so one transient
    Gmail hiccup does not cost a night of the proof. A missing, revoked or
    unrefreshable token is not transient -- nothing about the next tick
    changes it -- so retrying it every five minutes until the quiet window
    closes buys nothing. The classification is `main._is_reauth_error`,
    imported by name (measurement-parity rule); if that import is not
    available the answer is False and the old release behaviour stands.
    """
    if not error_text:
        return False
    try:
        from main import _is_reauth_error
    except Exception:
        return False
    try:
        return bool(_is_reauth_error(str(error_text)))
    except Exception:
        return False


# (email, day) pairs whose quiet skip has already been logged this process,
# so a 5-minute tick does not print the same sentence 70 times a night.
_quiet_skip_logged = set()


def daily_tick(db, now_utc=None):
    """One shadow day per family per day, in the quiet band. Never raises.

    Called from the watchdog sweep, which already ticks every few minutes
    from two independent processes -- so this has to be cheap and idempotent
    rather than scheduled. Three gates, in the order that makes a log line
    useful: the flag, the clock, then whether today is already done.

    THE CLOCK GATE IS NOT OPTIONAL. This spends a model call and a Gmail
    fetch per family on the one gunicorn worker, which is exactly the shape
    of job that took the site down on the morning of 2026-08-26 by running
    during the 7am ET wave. `digest_qa.quiet_window_state` is reused rather
    than reimplemented so there is one clock, not two.
    """
    out = {'ran': [], 'skipped': '', 'quiet': []}
    try:
        if not shadow_enabled():
            out['skipped'] = 'flag off'
            return out
        import maintain_mode
        if maintain_mode.test_lanes_paused():
            out['skipped'] = 'test lanes paused (maintain mode)'
            return out
        from datetime import datetime as _dt
        import digest_qa
        allowed, why = digest_qa.quiet_window_state(now_utc or _dt.utcnow())
        if not allowed:
            out['skipped'] = why
            return out
        import first_letter_freeze
        if first_letter_freeze.build_in_flight():
            out['skipped'] = 'advance build in flight on this worker'
            return out
        day = _day((now_utc or _dt.utcnow()).strftime('%Y-%m-%d'))
        for email in sorted(shadow_scope()):
            if len(out['ran']) >= MAX_SHADOW_FAMILIES_PER_TICK:
                break
            try:
                if already_ran(load_state(email), day):
                    continue
                user = db.get_user_by_email(email)
                if not user:
                    continue
                # A family that cannot be read tonight is skipped BEFORE
                # the claim, not claimed-failed-released every tick. No
                # claim is taken, so a reconnect later in the window still
                # gets its shadow. Logged once per (family, day).
                quiet = shadow_skip_reason(db, user)
                if quiet:
                    out['quiet'].append((email, quiet))
                    if (email, day) not in _quiet_skip_logged:
                        _quiet_skip_logged.add((email, day))
                        print(f'[letter-ledger] {day} shadow skipped for '
                              f'{email}: {quiet}')
                    continue
                # The claim lives inside spawn_shadow_day so every path
                # to a run goes through it -- the tick AND the admin
                # button. It returns None when the day is already spent.
                if spawn_shadow_day(user['id'], email, day=day) is None:
                    continue
                out['ran'].append(email)
            except LedgerStateCorrupt as error:
                claim_day(email, day)
                print(f'[letter-ledger] tick skipped corrupt state for '
                      f'{email}: {error}')
            except Exception as e:
                print(f'[letter-ledger] tick failed for {email}: {e}')
        return out
    except Exception as e:
        out['skipped'] = f'{type(e).__name__}: {e}'
        return out


def incremental_fetch_days(state, day, minimum=7):
    """How many days of mail a non-first run must read: every day since
    the last saved run plus a one-day overlap, never less than `minimum`,
    capped at 120. A two-day window on a run that skipped a night (quiet
    window missed, restart) lost that night's mail for good -- the ledger
    reads each message once, so the window has to cover the gap. Shared
    by the shadow and the live build (measurement-parity rule)."""
    prior = ''
    for item in reversed(list((state or {}).get('history') or [])):
        if (isinstance(item, dict) and item.get('day')
                and item.get('mode') in ('seed', 'ops', 'quiet', 'source')):
            prior = str(item['day'])[:10]
            break
    prior = prior or str((state or {}).get('initialized_at') or '')[:10]
    try:
        then = datetime.strptime(prior, '%Y-%m-%d').date()
        now = datetime.strptime(str(day)[:10], '%Y-%m-%d').date()
        needed = (now - then).days + 2
    except (TypeError, ValueError):
        needed = 0
    return max(1, min(120, max(int(minimum or 7), needed)))


def quarantine_state_for_rebuild(user_email, day, path=None):
    """Set a family's ledger aside so the next run opens a fresh one.

    The stored ledger is MOVED to a `ledger_rebuilt:` row, never deleted,
    so the old list stays readable (its previous-good copy goes with it, so
    a later corruption cannot restore pre-rebuild state). Returns the new
    key or ''. Founder 2026-09-02, question 6: legacy seeded state (a
    two-day window on 2026-08-28, evidence that included our own letters)
    is quarantined and rebuilt rather than carried forward.
    """
    import app_state
    target = path or state_path(user_email)
    try:
        raw = read_state_text(target, user_email)
    except LedgerStateCorrupt:
        raw = None
    if raw is None:
        return ''
    stamp = datetime.now().strftime('%H%M%S')
    suffix = _path_suffix(target)
    moved = f'{LEDGER_REBUILT_KEY}:{suffix}:{_day(day)}-{stamp}'
    try:
        app_state.set(moved, raw)
        previous = app_state.get(path_key(target, LEDGER_PREV_KEY))
        if previous is not None:
            app_state.set(f'{moved}:prev', previous)
            app_state.delete(path_key(target, LEDGER_PREV_KEY))
        app_state.delete(path_key(target))
    except Exception as error:
        print(f'[letter-ledger] rebuild could not set aside {target}: {error}')
        return ''
    print(f'[letter-ledger] set aside {path_key(target)} -> {moved}')
    return moved


OPENING_WINDOW_DAYS = 7


def store_rows(db, user_id, day):
    """The family's durable open rows, the way the live letter reads them
    (`get_week_ahead_events` + `get_open_action_items`, 60-day window).
    Returns [] on any error -- an unreadable store must never crash an
    opening ledger, it only makes it thinner."""
    if db is None or not user_id:
        return []
    out = []
    try:
        for item in (db.get_week_ahead_events(user_id, as_of=day) or []):
            if not isinstance(item, dict):
                continue
            start = str(item.get('start_time') or '')
            clock = ''
            if 'T' in start and len(start) >= 16 and not item.get('all_day'):
                clock = start[11:16]
            out.append({
                'kind': 'event',
                'title': item.get('title') or '',
                'date': _day(start),
                'end_date': _day(item.get('end_time')),
                'time': clock,
                'child': item.get('child_name') or '',
                'location': item.get('location') or '',
                'description': item.get('description') or '',
                'gmail_id': item.get('source_email_id') or '',
                'source_subject': item.get('source_subject') or '',
                'source_sender': item.get('source_sender') or '',
            })
        for item in (db.get_open_action_items(user_id, as_of=day) or []):
            if not isinstance(item, dict):
                continue
            out.append({
                'kind': 'action',
                'title': item.get('task') or '',
                'date': _day(item.get('deadline')),
                'child': item.get('child_name') or '',
                'urgency': item.get('urgency') or 'medium',
                'description': item.get('description') or '',
                'gmail_id': item.get('source_email_id') or '',
                'source_subject': item.get('source_subject') or '',
                'source_sender': item.get('source_sender') or '',
            })
    except Exception as error:
        print(f'[letter-ledger] store read skipped: {error}')
        return []
    return [r for r in out if (r.get('title') or '').strip()]


def seed_from_store(state, db, user_id, day, children=None, rows=None):
    """Open the ledger with what the family's letters already carry.

    The store IS the family's memory of the season: every live letter
    has been conserving these rows for weeks. Reading them costs no model
    call and no Gmail fetch, and it is why a shadow seeded from a window
    kept missing what the delivered letter had (the Link Family picnic,
    the basketball class, the Fall Harvest Festival -- founder shadow
    2026-09-02, C+). Rows arrive LOW with no evidence excerpt (nothing
    to repair from; they are carried word-for-word) and keep their
    See-email id and subject. A row already on the ledger (the brief
    wrote it) is not duplicated; the store's id and subject fill that
    row's gaps instead. A kid label survives only when a registered
    kid is named on the row itself.
    """
    state = _copy_state(state)
    added = []
    rows = store_rows(db, user_id, day) if rows is None else list(rows or [])
    for data in rows:
        row_id = ll.next_id(state['rows'])
        row = new_row(row_id, data, day, evidence='', confidence=LOW,
                      provenance='store')
        if not row['title']:
            continue
        row['gmail_id'] = _clean(data.get('gmail_id'), 60)
        row['source_subject'] = _clean(data.get('source_subject'), 200)
        _blank_unproved_child(row, children, quote=' '.join((
            row.get('title') or '', row.get('description') or '',
            row.get('source_subject') or '')))
        if _settled_lookalike(state, row, day):
            continue
        twin_id = _open_lookalike(state, row)
        if twin_id:
            twin = state['rows'][twin_id]
            if not twin.get('gmail_id') and row['gmail_id']:
                twin['gmail_id'] = row['gmail_id']
                twin['source_subject'] = row['source_subject']
                twin.setdefault('notes', []).append(
                    f'{_day(day)}: See-email link filled from the store')
            continue
        state['rows'][row_id] = row
        added.append(row_id)
    return state, added


def opening_plan(db, user_id, day, store=None):
    """How a family's FIRST ledger is opened.

    A family with a store opens from the store plus a short window: one
    brief over a week of mail, no May-1 gather. The May-1 deep read
    (371 emails, nine minutes of Gmail, eight capped model chunks that
    dropped 49 emails on the founder's 2026-09-02 rebuild) is for a
    family with NO store -- a real first letter -- where nothing else
    knows the season.
    """
    try:
        rows = store_rows(db, user_id, day) if store is None else store
        return 'may1' if not rows else 'store_window'
    except Exception:
        return 'may1'


def _shadow_initial_fetch(user_id, day, days, db=None, store=None):
    """Fetch for a family's OPENING ledger per `opening_plan`. Returns
    (emails, used_may1). Falls back to the plain window if the deep
    gather is not available."""
    od = __import__('oneshot_digest')
    if opening_plan(db, user_id, day, store=store) == 'store_window':
        window = max(int(days or 0), OPENING_WINDOW_DAYS)
        return list(od._fetch_window_emails(user_id, window) or []), False
    try:
        emails = od.gather_may1_emails(user_id, as_of=day)
        return list(emails or []), True
    except Exception as error:
        print(f'[letter-ledger] May-1 gather unavailable ({error}); '
              'seeding from the window instead')
        return list(od._fetch_window_emails(user_id, days) or []), False


def run_shadow_day(db, user_id, user_email, day=None, emails=None,
                   children=None, client=None, model=None,
                   fetch_emails=None, full_brief=None, render=None,
                   shipped_html=None, path=None, days=2, rebuild=False,
                   plain=False):
    """Yesterday's ledger + today's changes, rendered to disk, compared to
    the letter that actually shipped. Emails nobody. Never raises.

    Every seam is injectable so the tests run with no network, no model
    and no mailbox. `rebuild=True` sets the saved ledger aside (renamed,
    not deleted) and opens a fresh one with a May-1 seed.

    `plain=True` runs the OTHER shadow, side by side in its own memory
    file (`plain_state_path`), its own day claim, and its own artifacts:
    the writer plus memory, and nothing edits its answer afterward. No
    store seed, no deterministic calendar or school-calendar injection,
    no render floors -- a published-calendar fact is only ever OFFERED
    to the writer as evidence, same as `letter_ledger_live`. Founder
    2026-09-02: why can't this be as simple as connecting Gmail to
    Claude and asking it to find the important kid stuff.
    """
    day = _day(day or datetime.now().strftime('%Y-%m-%d'))
    report = {'day': day, 'email': _norm_email(user_email), 'ok': False,
              'flavor': 'plain' if plain else 'gated'}
    if plain:
        import letter_ledger_shadow as _journal_shadow
        if _journal_shadow.journal_shadow_enabled_for(user_email):
            # The replacement plain path opens customer state itself through
            # ShadowCustomerReader(mode=ro, query_only). Do not hand it this
            # mutable Database instance.
            return _journal_shadow.run_application_shadow(
                user_id, user_email, day=day, rebuild=rebuild)
    if plain:
        report['plain_skipped'] = [
            'store_seed', 'calendar_injection', 'published_injection',
            'render_floors', 'kid_scrub']
    try:
        if not shadow_enabled_for(user_email):
            report['skipped'] = 'flag off or account not in scope'
            return report

        if path is None and plain:
            path = plain_state_path(user_email)

        if rebuild:
            moved = quarantine_state_for_rebuild(user_email, day, path=path)
            report['rebuilt_from'] = moved
        state = load_state(user_email, path=path)
        first_letter = not state.get('rows')
        advance_and_age_rows(state, day)
        demoted = demote_own_letter_evidence(state, day)
        if demoted:
            report['own_letter_evidence_demoted'] = demoted
            print(f'[letter-ledger] demoted {len(demoted)} row(s) whose '
                  'evidence was one of our own letters')

        used_may1 = False
        # Plain mode never reads the store -- not for the opening fetch
        # plan, not for seeding. It has to work from the inbox and its own
        # memory alone, or it is not testing what it says it tests.
        store = (store_rows(db, user_id, day)
                 if (first_letter and not plain) else [])
        if emails is None:
            if fetch_emails is not None:
                emails = fetch_emails()
            elif first_letter and plain:
                window = max(int(days or 0), OPENING_WINDOW_DAYS)
                emails = __import__('oneshot_digest')._fetch_window_emails(
                    user_id, window)
            elif first_letter:
                emails, used_may1 = _shadow_initial_fetch(
                    user_id, day, days, db=db, store=store)
            else:
                fetch_days = incremental_fetch_days(state, day, minimum=days)
                report['fetch_days'] = fetch_days
                emails = __import__('oneshot_digest')._fetch_window_emails(
                    user_id, fetch_days)
        emails = list(emails or [])
        # Our own letters, forwarded or quoted, are not evidence. The
        # window fetch drops our sender; this drops the rest by shape.
        kept, own = [], []
        for em in emails:
            (own if is_own_letter(em) else kept).append(em)
        if own:
            report['own_letters_excluded'] = len(own)
            emails = kept
        if children is None and db is not None:
            children = _children(db, user_id)
        # Stamp once. The ops prompt and quote check must see the
        # same body, or a computed next-Tuesday is refused as unquoted.
        emails = _stamp_calendar_facts(emails, day, children)
        fresh = new_mail(emails, state)

        if plain:
            # The one writer sees every fresh email, calendar notices
            # included, and decides for itself -- nothing is split out
            # for deterministic injection in plain mode.
            calendar_mail = []
            model_mail = list(fresh)
        else:
            # Trusted kid calendar notifications are direct facts. They are
            # admitted deterministically and are not also offered to the
            # model, which would create two independent writers for the
            # same source.
            calendar_mail = []
            model_mail = []
            try:
                import calendar_alert as _calendar
                for em in fresh:
                    if _calendar.is_kid_calendar_notice(em, children):
                        calendar_mail.append(em)
                    else:
                        model_mail.append(em)
            except Exception:
                model_mail = list(fresh)
                calendar_mail = []

        if first_letter:
            # ONE full write, once, ever. Day one is today's engine.
            # Hand it the window we already fetched. Two reasons, both
            # real: a second Gmail fetch costs a second round trip, and a
            # second fetch is a DIFFERENT window, so the rows would come
            # back citing emails this run never saw and every one of them
            # would be minted with no evidence -- which is exactly what
            # Lane 2 reads to repair a missing date.
            # first_double_check stays False (its default) on purpose:
            # the opening-letter deep reviewer emails the founder, and
            # this run emails nobody.
            # Anchor the writer to the ledger day and hand it NO Remember
            # block: the store is read into the ledger by seed_from_store
            # below, so the writer must not re-emit (and paraphrase) it.
            # may1_first only when the gather really was May 1.
            seed_kwargs = {'as_of': day, 'remember_override': '',
                           'may1_first': bool(used_may1)}
            if plain:
                # The 2.0 writer's own finalizer runs as it does in every
                # letter; the second-reader checker does not, so the
                # opening list is the writer's word alone and this costs
                # one model call, not two.
                seed_kwargs['check'] = False
            seed_days = days if used_may1 else max(
                int(days or 0), OPENING_WINDOW_DAYS)
            caller_prefix = ('letter_ledger.plain_seed' if plain
                             else 'letter_ledger.seed')
            brief = full_brief or (
                lambda: __import__('oneshot_digest').run_oneshot_digest(
                    db, user_id, days=seed_days, emails=model_mail,
                    persist=False, caller_prefix=caller_prefix,
                    **seed_kwargs))
            parsed = brief() or {}
            if parsed.get('error'):
                report['error'] = str(parsed['error'])
                return report
            state, seeded = seed_from_parsed(
                state, parsed, model_mail, day, children=children)
            report['mode'] = 'seed'
            report['seeded'] = len(seeded)
            if plain:
                # The writer's own list IS the opening ledger, word for
                # word -- no store copy behind it.
                report['seeded_from_store'] = 0
                report['opening'] = 'window'
            else:
                state, from_store = seed_from_store(
                    state, db, user_id, day, children=children, rows=store)
                report['seeded_from_store'] = len(from_store)
                report['opening'] = 'may1' if used_may1 else 'store_window'
            log = []
        else:
            fresh_source_mail = []
            if not plain:
                # Plain mode does not scrub kid tags -- there is no proof
                # standard to hold the writer's own answer to; scrubbing
                # here would be code editing the plain writer's word, the
                # one thing this mode exists to measure the absence of.
                n = scrub_unsure_kids(state, children)
                if n:
                    print(f'[letter-ledger] blanked {n} unproved kid tag(s)')
            offered = [r['id'] for r in repairable_rows(open_entries(state))]
            if plain:
                # A published school-calendar fact is OFFERED as evidence
                # for the same writer to accept or ignore -- never admitted
                # by code -- the same seam `letter_ledger_live` uses.
                school_candidates = published_school_candidates(
                    db, user_id, day)
                source_mail = source_evidence_emails(
                    state, school_candidates, day)
                # Offer each published fact to the writer once, not
                # forever. A candidate the writer neither cited nor
                # ignored would otherwise keep has_work() true every
                # single day with no new mail -- one model call a day,
                # forever, over a fact already put in front of it.
                already_offered = state.get('source_offered') or {}
                fresh_source_mail = [
                    item for item in source_mail
                    if item.get('_ledger_source_key') not in already_offered]
                model_mail = require_evidence_decisions(
                    model_mail + fresh_source_mail)
            if not has_work(state, model_mail):
                # Nothing to ask. Not a failure -- the commonest good day.
                ops, log, meta = [], [], {}
                report['mode'] = 'quiet'
            else:
                children = (children if children is not None
                            else _children(db, user_id))
                ops, meta = request_ops(
                    children, open_entries(state), model_mail, day,
                    client=client, model=model, user_id=user_id,
                    parent_first=_first_name(db, user_id))
                state, log = apply_ops(state, ops, model_mail, day,
                                       self_email=_norm_email(user_email),
                                       children=children)
                report['mode'] = 'ops'
                mentioned_repairs = {
                    str((op or {}).get('id') or '')
                    for op in ops or []
                    if (op or {}).get('op') in (
                        'repair', 'update', 'no_repair')
                }
                # A row spends its one re-examination only when the writer
                # actually acted on it or explicitly declined it.
                for rid in set(offered) & mentioned_repairs:
                    if rid in state['rows']:
                        state['rows'][rid]['repair_tried'] = day
            report['model'] = meta.get('model')
            report['ops_seen'] = len(ops)
            report['ops_applied'] = sum(1 for r in log if r['verdict'] == 'applied')
            report['ops_skipped'] = [r for r in log if r['verdict'] == 'skipped']
            report['op_log'] = log
            if plain and fresh_source_mail:
                # Record every key just offered, whatever the writer did
                # with it -- cited, ignored, or said nothing at all. A
                # fact this run put in front of the writer does not go
                # back in the pile tomorrow.
                offered_map = state.setdefault('source_offered', {})
                for item in fresh_source_mail:
                    key = item.get('_ledger_source_key')
                    if key:
                        offered_map[key] = day

        if plain:
            # Deterministic admission is exactly what plain mode measures
            # the absence of: calendar mail already rode in as ordinary
            # fresh mail above, and the school calendar was only ever
            # offered as evidence for the writer to decide.
            report['source_rows_added'] = 0
            report['source_row_ids'] = []
        else:
            state, calendar_added, calendar_consumed = (
                inject_calendar_alert_rows(
                    state, calendar_mail, children, day,
                    return_consumed=True))
            # Calendar mail bypassed apply_ops, so record its read receipt
            # here.
            _mark_read(state, calendar_consumed)
            state, school_added = inject_published_school_rows(
                state, db, user_id, day, children=children)
            source_added = list(calendar_added) + list(school_added)
            report['source_rows_added'] = len(source_added)
            report['source_row_ids'] = source_added
            if (not first_letter and report.get('mode') == 'quiet'
                    and source_added):
                report['mode'] = 'source'

        # Age once more, AFTER seeding and admission: a row that arrived
        # already past its date (an August form seeded in September) must
        # not escape the aging rule because aging ran before it existed.
        # Founder shadow 2026-09-02 (C+): two expired medication forms at
        # the very top of the letter.
        advance_and_age_rows(state, day)

        if plain:
            # No floors in plain mode -- whatever the writer said stands.
            report['floor_log'] = []
            report['floor_hidden'] = 0
        else:
            state, floor_log = apply_render_floors(
                state, day, children=children)
            report['floor_log'] = floor_log
            report['floor_hidden'] = len(floor_log)

        report['new_mail'] = len(fresh)
        report['rows'] = len(open_entries(state))
        report['due'] = len(render_entries(state, day))
        report['carried_beyond_window'] = report['rows'] - report['due']
        report['high'] = sum(
            1 for row in open_entries(state)
            if row.get('confidence') == HIGH)
        report['low'] = sum(
            1 for row in open_entries(state)
            if row.get('confidence') != HIGH)
        report['low_promoted'] = sum(
            1 for item in log if item.get('low_promoted'))

        parsed = to_parsed(state, email_count=len(emails), day=day)
        renderer = render or (
            lambda p: __import__('oneshot_digest').render_oneshot_html(
                db, user_id, p))
        try:
            html, _text, subject = renderer(parsed)
        except Exception as e:
            html, subject = '', ''
            report['render_error'] = f'{type(e).__name__}: {e}'
        report['subject'] = subject
        report['rendered'] = bool(html)

        if shipped_html is None:
            # Runs overnight, so the letter it reads is usually
            # yesterday's. `source` names which morning, rather than
            # letting the report imply it graded today's.
            shipped_html, source = shipped_letter_html(db, user_id, day)
        else:
            source = 'injected'
        report['shipped_source'] = source
        if shipped_html:
            report['diff'] = compare_to_shipped(state, shipped_html, day)
        else:
            report['diff'] = None
            report['diff_note'] = (
                'could not read the letter she actually got (%s); '
                'not graded rather than graded as empty' % source)

        state['history'] = (state.get('history') or [])[-30:] + [{
            'day': day, 'mode': report.get('mode'),
            'new_mail': report['new_mail'], 'rows': report['rows'],
            'applied': report.get('ops_applied', report.get('seeded', 0)),
            'skipped': len(report.get('ops_skipped') or []),
            # A day whose ledger advanced but whose letter would not draw
            # is not a clean day, and three of those should not read as
            # three good mornings.
            'rendered': bool(html),
        }]
        save_state(state, user_email, path=path)
        report['ok'] = True
        # Artifacts after the ledger write, and fail-soft: a full disk
        # must not un-save a day we already spent. A plain run gets its
        # own label so its files never collide with the gated shadow's.
        artifact_label = f'{_local(user_email)}.plain' if plain else None
        if html:
            html_path = save_artifact(user_email, 'html', html, day,
                                      label=artifact_label)
            if html_path:
                report['html_path'] = html_path
        json_path = save_artifact(
            user_email, 'json', json.dumps(report, indent=1, default=str),
            day, label=artifact_label)
        if json_path:
            report['json_path'] = json_path
        return report
    except LedgerStateCorrupt as error:
        report['state_corrupt'] = True
        report['skipped'] = 'corrupt ledger quarantined'
        report['error'] = str(error)
        return report
    except Exception as e:
        report['error'] = f'{type(e).__name__}: {e}'
        print(f'[letter-ledger] shadow day failed for {user_email}: {e}')
        return report


def _children(db, user_id):
    """The roster, or None if we could not read it.

    None (not []) is what tells seed/scrub/ops to leave kid tags alone.
    An exception used to return [] and the next morning wiped every
    open name."""
    try:
        kids = db.get_user_children(user_id)
        if kids is None:
            return None
        return list(kids)
    except Exception:
        return None


def _first_name(db, user_id):
    try:
        user = db.get_user(user_id) or {}
        name = (user.get('display_name') or '').strip().split()
        return name[0] if name else 'the parent'
    except Exception:
        return 'the parent'


def spawn_shadow_day(user_id, user_email, day=None, force=False,
                     rebuild=False, plain=False):
    """Fire-and-forget. Keeps the model call off the one web worker.

    `plain=True` runs the plain shadow (see `run_shadow_day`) with its own
    claim and its own thread name, so it cannot collide with a gated run
    of the same family on the same day.

    TAKES THE DAY'S CLAIM ITSELF, and returns None when the day is
    already spent. Every path to a run comes through here -- the
    quiet-window tick and the admin button both -- so the claim belongs
    here rather than at one caller.

    It used to sit in `daily_tick` alone, which left the admin button
    unguarded: a second click, or a click while the tick was running,
    bought two Gmail fetches, two model calls, and a family JSON decided
    by whichever thread finished last. Caught by Cursor's Bugbot on
    PR #210.

    `force` is for the founder re-running a morning on purpose after a
    failure. It skips the claim and nothing else -- in particular it does
    NOT release one, because it never took one. Releasing on the way out
    regardless of `force` meant a failed forced retry handed back a claim
    belonging to an earlier run, and the next unforced click started a
    second Gmail fetch and model call against the same ledger. Bugbot
    caught that on PR #210 too, in the fix for its own earlier finding.
    """
    day = _day(day or datetime.now().strftime('%Y-%m-%d'))
    try:
        import first_letter_freeze
        if first_letter_freeze.build_in_flight():
            print('[letter-ledger] shadow refused: advance build in flight')
            return None
    except Exception as error:
        # Unknown worker capacity must fail closed for optional shadow work.
        print(f'[letter-ledger] shadow capacity check failed: {error}')
        return None
    # A rebuild is always deliberate -- the founder asked for the old list
    # to be set aside -- so it must not be refused because the nightly
    # tick already claimed the day. It is treated exactly like `force`:
    # no claim taken, none released.
    force = bool(force or rebuild)
    claimed = not force
    if claimed and not claim_day(user_email, day, plain=plain):
        print(f'[letter-ledger] {day} already claimed for {user_email}'
              f'{" (plain)" if plain else ""}')
        return None

    def _run():
        report = {}
        try:
            with _shadow_run_lock:
                import first_letter_freeze
                if first_letter_freeze.build_in_flight():
                    report = {
                        'ok': False,
                        'skipped': 'advance build in flight on this worker',
                    }
                else:
                    import letter_ledger_shadow as _journal_shadow
                    if (plain and
                            _journal_shadow.journal_shadow_enabled_for(user_email)):
                        report = _journal_shadow.run_application_shadow(
                            user_id, user_email, day=day, rebuild=rebuild)
                    else:
                        from database import Database
                        report = run_shadow_day(
                            Database(), user_id, user_email, day=day,
                            rebuild=rebuild, plain=plain)
        except Exception as e:
            print(f'[letter-ledger] thread failed for {user_email}: {e}')
        # Died before it chose a mode -> nothing was asked and nothing was
        # written, so hand the day back rather than burning a morning of
        # the proof on one transient Gmail error. Only ever hand back a
        # claim THIS call took: a forced run releasing one it never took
        # is how a second run gets in. A reauth-class failure (no tokens,
        # revoked, unrefreshable) KEEPS the claim: the next tick cannot
        # fix it, and releasing is what made Nora's shadow retry every
        # five minutes all night (2026-09-14/15).
        report = report or {}
        if (claimed and day and not report.get('mode')
                and not report.get('state_corrupt')):
            if shadow_failure_keeps_claim(report.get('error')):
                print(f'[letter-ledger] {day} claim kept for {user_email}: '
                      'Gmail needs reconnecting; no retry until tomorrow')
            else:
                release_day(user_email, day, plain=plain)

    name = f'letter-ledger-{user_email}{"-plain" if plain else ""}'
    t = threading.Thread(target=_run, name=name, daemon=True)
    t.start()
    return t
