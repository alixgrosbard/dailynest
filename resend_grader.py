"""Real-digest grader, DELIVERED SIDE.

WHY THIS EXISTS. Every accuracy number we have ever published grades a
RE-SIMULATION: old mail replayed through today's pipeline (sim_september,
census_grader). That is circular by construction. A bug that silently drops an
item drops it again on the replay, the ideal set is built from the same
pipeline's own reading of the mail, and the grader never notices. The only
non-circular reading is the digest a parent ACTUALLY RECEIVED.

We can get it. Every digest_history row carries resend_message_id (captured at
send time, digest_sender.py's log_digest call), and Resend's API returns the
exact delivered HTML for that id. This module assembles that delivered corpus,
in build_delivered_corpus below, plus the DEMAND half (what SHOULD have been in
there, fetched from Gmail) in build_demand_corpus further down the file, plus
the cheap metadata SCREEN that narrows that demand corpus before the expensive
full grade, the audit that measures what the screen itself threw away, and the
two GRADING PASSES (grade_recall, grade_precision, grade_resend_window) that
score real mail against the real digest.

TWO THINGS THAT LOOK LIKE BUGS AND ARE NOT:

  1. THE DIGEST WINDOW IS WIDER THAN THE SOURCE WINDOW, BY TWO DAYS. Mail that
     arrives on the last day of a source window gets digested the NEXT morning,
     which is outside that window. A same-bounded digest window would grade
     every one of those as a phantom miss. So the digest read runs to
     end + DIGEST_LAG_DAYS. Do not "fix" this back to a matched window. See
     _digest_rows_in_window.

  2. HIDDEN-ITEM IDENTITY COMES FROM THE DB, NEVER FROM THE HTML. The delivered
     digest's hidden-items footer only ever carries a COUNT ("Left out: 3 items
     we didn't think belonged"), or, for a single item, a category phrase with
     no title ("Left out: a promo from the karate studio"). It NEVER enumerates
     what was hidden. Confirmed by reading digest_sender's footer builder, so
     an ideal item's TRAY-vs-MISSED classification must be resolved against
     pending_events / action_items hidden_at rows, which is what
     _hidden_items_in_window is for. Any future attempt to reconstruct hidden
     identity by parsing the delivered text is reconstructing information that
     was never in it.

READ-ONLY. Everything here is SELECT. No writes, no schema, no sends.

Every seam is injectable so the tests run fully offline.
"""

import html as html_mod
import os
from models import DEFAULT_MODEL, OPUS_MODEL
import re
from datetime import datetime, timedelta, timezone
import llm_client

RESEND_API_URL = 'https://api.resend.com/emails'

# How far past the source window the digest read runs. A digest is built from
# mail that arrived before it, so an email on the last day of [start, end)
# surfaces in a digest dated end or end+1. Two days covers a same-evening send
# slipping to the next morning plus one missed-and-caught-up day (the watchdog
# re-runs a missed digest the following day).
DIGEST_LAG_DAYS = 2

# Attempts against Resend per message. One retry, matching email_service.py's
# posture toward the same API: transient failures against Resend are common
# enough to retry and not common enough to justify a backoff ladder for a
# read.
RESEND_FETCH_ATTEMPTS = 2
RESEND_FETCH_TIMEOUT_S = 15


class GraderResponseTruncatedError(RuntimeError):
    """The model stopped because it hit max_tokens, so its JSON never closed.

    Raised BEFORE any parse attempt, because the alternative is what actually
    happened on the first live run: every precision batch on every account
    failed with "Unterminated string" / "Expecting ',' delimiter", which reads
    like a flaky model and cost a Render log pull to identify as a token
    ceiling. A truncated response is a SIZE problem with two known fixes (raise
    max_tokens, shrink the batch) and it should say so in its own message.

    An ordinary exception on purpose: _grade_with_retry catches it, retries
    once, and on a second failure marks the batch UNMEASURED exactly like any
    other batch failure. There is no special case, and there should not be one
    -- a batch too big to answer is still a batch we did not measure.
    """


def _shift_days(date_str, days):
    """'YYYY-MM-DD' plus N days, same format."""
    d = datetime.strptime(str(date_str)[:10], '%Y-%m-%d').date()
    return (d + timedelta(days=days)).strftime('%Y-%m-%d')


# ---------------------------------------------------------------------------
# (1) The digests actually sent
# ---------------------------------------------------------------------------

def _digest_rows_in_window(real_db, user_id, start_date, end_date):
    """Every digest_history row for this user in [start_date, end_date).

    Read-only SQL against the real DB. Returns a list of dicts:
      {'id', 'sent_at', 'resend_message_id', 'digest_content', 'subject'}
    oldest first.

    end_date IS NOT THE SOURCE WINDOW'S END, AND MUST NOT BE. The caller passes
    end + DIGEST_LAG_DAYS. Mail arriving on the last day or two of a source
    email window is digested the following morning or the one after, so a
    digest window bounded the same way as the source window would place those
    digests outside the read and grade every item in them as a phantom miss.
    build_delivered_corpus does the shift; if you are calling this function
    directly, do it yourself. Do not narrow this back to a matched window.

    The RECALL side needs the mirror of this instruction, and it does NOT
    belong here: the eventual grader prompt must be told explicitly that an
    ideal item sourced from an email dated in the last DIGEST_LAG_DAYS days of
    [start, end) may legitimately appear ONLY in a digest from the trailing
    days, and that its absence from the earlier digests is not a miss. See the
    demand-side marker at the bottom of this file, where the prompt plugs in.

    Both bounds are string comparisons against a 'YYYY-MM-DD HH:MM:SS'
    timestamp column, which is a prefix comparison and therefore correct for
    'YYYY-MM-DD' bounds: start is inclusive from 00:00:00, end is exclusive
    from 00:00:00.
    """
    with real_db._connection() as conn:
        rows = conn.execute(
            "SELECT id, sent_at, resend_message_id, digest_content, subject "
            "FROM digest_history "
            "WHERE user_id = ? AND sent_at >= ? AND sent_at < ? "
            "ORDER BY sent_at",
            (user_id, start_date, end_date),
        ).fetchall()
    return [{'id': r[0], 'sent_at': r[1], 'resend_message_id': r[2],
             'digest_content': r[3], 'subject': r[4]} for r in rows]


# ---------------------------------------------------------------------------
# (2) The delivered HTML
# ---------------------------------------------------------------------------

def _default_resend_fetch(message_id):
    """GET the delivered email from Resend. Returns the html string, or None.

    Raw requests, same idiom as email_service.py (module-level requests, Bearer
    header built from RESEND_API_KEY at call time, explicit timeout, no
    session, no new dependency). Never raises: a failure is None so the caller
    can retry it or fall back.
    """
    import requests

    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        return None
    try:
        response = requests.get(
            f'{RESEND_API_URL}/{message_id}',
            headers={'Authorization': f'Bearer {api_key}'},
            timeout=RESEND_FETCH_TIMEOUT_S,
        )
        if response.status_code != 200:
            return None
        return (response.json() or {}).get('html') or None
    except Exception:
        return None


def _fetch_delivered_html(resend_message_id, stored_content_fallback,
                          fetch_resend_fn=None):
    """(html, source) for one digest. source is 'resend', 'stored_fallback' or
    'missing'.

      'resend':           the delivered bytes, straight from the Resend API.
                          This is the whole point of the module.
      'stored_fallback':  Resend failed every attempt, or the row had no
                          resend_message_id. Falls back to
                          digest_history.digest_content, which is the exact
                          base_html the sender passed to Resend, logged one
                          line after the real send. That is an HONEST fallback,
                          not a simulation: it is the same render, captured at
                          send time, not a re-run of the pipeline. What it
                          cannot attest to is DELIVERY.
      'missing':          both are empty. LOUD degraded condition. Propagate
                          it; a day we could not read is not a day with nothing
                          in it, and silently dropping it would make recall
                          look better the more of the corpus we lost.

    The retry lives HERE rather than inside _default_resend_fetch on purpose:
    it then applies to any injected seam, and it is exercisable offline by a
    fake that fails once and then succeeds.
    """
    fetch = fetch_resend_fn or _default_resend_fetch

    if resend_message_id:
        for _ in range(RESEND_FETCH_ATTEMPTS):
            try:
                html = fetch(resend_message_id)
            except Exception:
                html = None
            if html and str(html).strip():
                return str(html), 'resend'

    if stored_content_fallback and str(stored_content_fallback).strip():
        return str(stored_content_fallback), 'stored_fallback'

    return '', 'missing'


# ---------------------------------------------------------------------------
# (3) HTML to text, with the hidden-items footer preserved verbatim
# ---------------------------------------------------------------------------

_SCRIPT_STYLE_RE = re.compile(
    r'<(script|style)\b[^>]*>.*?</\1\s*>', re.IGNORECASE | re.DOTALL)
_BLOCK_CLOSE_RE = re.compile(
    r'</\s*(p|div|tr|td|th|li|ul|ol|table|h[1-6]|blockquote|section|header|'
    r'footer|article)\s*>', re.IGNORECASE)
_BR_RE = re.compile(r'<\s*br\s*/?\s*>', re.IGNORECASE)
_HR_RE = re.compile(r'<\s*hr\s*/?\s*>', re.IGNORECASE)
_TAG_RE = re.compile(r'<[^>]+>')

# The three footer phrasings digest_sender can emit. All three are matched on
# structure, not on the apostrophe, because the delivered bytes carry the
# escaped entity (&#x27;) and a hand-edit could swap in a curly quote.
#
#   new variant, count form   "Left out: 3 items we didn't think belonged."
#   new variant, single named "Left out: a promo from the karate studio."
#   legacy                    "We hid 3 items we didn't think belonged in
#                              your digest."
_FOOTER_COUNT_RE = re.compile(r'Left out:\s*(\d+)\s+items?\b', re.IGNORECASE)
_FOOTER_LEGACY_RE = re.compile(r'We hid\s+(\d+)\s+items?\b', re.IGNORECASE)
# The named form is only ever emitted when n == 1 (digest_sender only reaches
# it inside an `if n == 1` branch), so a match means exactly one hidden item.
_FOOTER_NAMED_RE = re.compile(r'Left out:\s*(?!\d)\S', re.IGNORECASE)


def _html_to_text(html):
    """(text, footer_count_or_None) from a delivered digest.

    Conservative on purpose. Script and style blocks go entirely; every other
    tag is stripped but block-level boundaries become newlines, so the text
    keeps one logical line per rendered block. That structure is what lets the
    grader tell "Tuesday: swim" from a wall of run-together words.

    The hidden-items footer line survives VERBATIM. It is one <p> with an
    inline <a>, so it collapses to a single line, and nothing here rewrites its
    wording. footer_count is parsed off that line: the item count for the count
    forms, 1 for the single-named form (digest_sender only emits that inside an
    n == 1 branch), None when no footer is present, which means nothing was
    hidden that day.
    """
    if not html:
        return '', None

    s = str(html)
    s = _SCRIPT_STYLE_RE.sub(' ', s)
    s = _BR_RE.sub('\n', s)
    s = _HR_RE.sub('\n', s)
    s = _BLOCK_CLOSE_RE.sub('\n', s)
    s = _TAG_RE.sub('', s)
    s = html_mod.unescape(s)
    s = s.replace('\xa0', ' ')   # &nbsp; -> a space the collapse can see

    lines = []
    for raw in s.split('\n'):
        line = ' '.join(raw.split())
        if line:
            lines.append(line)
    text = '\n'.join(lines)

    m = _FOOTER_COUNT_RE.search(text) or _FOOTER_LEGACY_RE.search(text)
    if m:
        return text, int(m.group(1))
    if _FOOTER_NAMED_RE.search(text):
        return text, 1
    return text, None


# ---------------------------------------------------------------------------
# (4) What was hidden: the real tray, from the DB
# ---------------------------------------------------------------------------

def _recoverable_hide_sql(kind):
    """The predicates that make a hide RECOVERABLE, mirroring production's own
    footer query (database.get_hidden_items_for_user_since).

    Two exclusions, and both decide credit rather than cosmetics:

      dismissed_at IS NULL      a hide the parent has since dismissed is not
                                sitting in her tray waiting to be recovered.
      marketing_sender          excluded from the ACTIONS query ALWAYS, and
                                from the EVENTS query unless
                                MARKETING_EVENTS_IN_HIDDEN_FOOTER is on. A
                                marketing_sender-hidden action never reaches
                                the footer or the review page, so for the
                                parent it is an UNRECOVERABLE SILENT DROP.

    Handing such a row to the grader as a HIDDEN ITEM would let a real miss
    score DEMOTED_TO_TRAY at half credit, which is the instrument flattering
    the product on exactly the failure class that hurts most. The flag branch
    is not re-derived here: database._hidden_footer_marketing_sql is the one
    place that decides which hides are recoverable, so it is imported. Fail-open
    to the stricter form (keep the exclusion) if that import fails, matching the
    DB helper's own direction.
    """
    try:
        from database import _hidden_footer_marketing_sql
        marketing = _hidden_footer_marketing_sql(kind)
    except Exception as e:
        print(f"[resend-grader] hidden-footer marketing SQL unavailable: {e}")
        marketing = ("AND (hidden_reason IS NULL "
                     "OR hidden_reason != 'marketing_sender')")
    return "AND dismissed_at IS NULL " + marketing


def _hidden_items_in_window(real_db, user_id, start_date, end_date):
    """Every recoverably-hidden event and action for this user, hidden in
    [start_date, end_date + DIGEST_LAG_DAYS).

    Read-only SQL across both item tables. Returns a flat list of dicts:
      {'kind': 'event'|'action', 'title_or_task', 'date_or_deadline', 'kid',
       'hidden_reason', 'hidden_at'}
    oldest hide first.

    THIS IS THE ONLY SOURCE OF HIDDEN-ITEM IDENTITY. The delivered HTML's
    footer carries a count and, at most, a category phrase, never a title, and
    never a list. So TRAY vs MISSED for an ideal item is decided here, against
    the rows themselves.

    RECOVERABLY-hidden is the operative word, and it is the same definition
    production uses for the footer she can actually click: see
    _recoverable_hide_sql. A hide she can never get back is a MISS, not a tray.

    Same trailing-lag reasoning as _digest_rows_in_window, applied INSIDE this
    function rather than by the caller: the hide is written when the digest
    that would have carried the item renders, so a hide caused by an email at
    the very end of the source window lands one or two days out.
    """
    end_shifted = _shift_days(end_date, DIGEST_LAG_DAYS)
    out = []
    with real_db._connection() as conn:
        for kind, sql in (
            ('event',
             "SELECT title, start_time, child_name, hidden_reason, hidden_at "
             "FROM pending_events WHERE user_id = ? "
             "AND hidden_at IS NOT NULL AND hidden_at >= ? AND hidden_at < ? "
             + _recoverable_hide_sql('event')),
            ('action',
             "SELECT task, deadline, child_name, hidden_reason, hidden_at "
             "FROM action_items WHERE user_id = ? "
             "AND hidden_at IS NOT NULL AND hidden_at >= ? AND hidden_at < ? "
             + _recoverable_hide_sql('action')),
        ):
            for r in conn.execute(sql, (user_id, start_date,
                                        end_shifted)).fetchall():
                out.append({
                    'kind': kind,
                    'title_or_task': r[0] or '',
                    'date_or_deadline': r[1] or '',
                    'kid': r[2] or '',
                    'hidden_reason': r[3] or '',
                    'hidden_at': r[4] or '',
                })
    out.sort(key=lambda h: (h['hidden_at'], h['kind'], h['title_or_task']))
    return out


# ---------------------------------------------------------------------------
# (5) The delivered corpus
# ---------------------------------------------------------------------------

def build_delivered_corpus(real_db, user_id, start_date, end_date,
                           fetch_resend_fn=None, max_digests=None):
    """Assemble everything the grader needs about what the parent RECEIVED.

    start_date / end_date are the SOURCE EMAIL window, exclusive at the end.
    The digest read is widened by DIGEST_LAG_DAYS here, once, so callers pass
    the plain window and cannot accidentally pass a pre-shifted one twice.

    Returns:
      blocks               one per digest, oldest first: sent_at,
                           digest_history_id, text, source, footer_count
      hidden_items         from _hidden_items_in_window
      degraded             True if ANY digest in the window is source 'missing'
      degraded_digests     which ones, so the report can name them
      conservation_issues  footer count vs hidden rows, per digest (below)
      digests_examined / digests_resend_ok / digests_fallback_used
      truncated / digests_available / max_digests

    CONSERVATION. For every digest whose footer states a count, we count the
    hidden rows written on that digest's send DATE. A mismatch is real signal:
    a hide that happened in a later scan re-run after the send, a hide written
    against a different day, or a footer/DB bug. It is recorded, never
    reconciled. Quietly picking whichever number is more convenient is how a
    measurement instrument starts lying. The date granularity is deliberate:
    hidden_at and sent_at are written by different code paths minutes apart, so
    a timestamp-level comparison would report noise as signal.
    """
    digest_end = _shift_days(end_date, DIGEST_LAG_DAYS)
    rows = _digest_rows_in_window(real_db, user_id, start_date, digest_end)

    available = len(rows)
    truncated = False
    if max_digests is not None and available > max_digests:
        rows = rows[:max_digests]
        truncated = True

    blocks = []
    degraded_digests = []
    resend_ok = 0
    fallback_used = 0
    for r in rows:
        html, source = _fetch_delivered_html(
            r.get('resend_message_id'), r.get('digest_content'),
            fetch_resend_fn=fetch_resend_fn)
        text, footer_count = _html_to_text(html)
        if source == 'resend':
            resend_ok += 1
        elif source == 'stored_fallback':
            fallback_used += 1
        else:
            degraded_digests.append({'digest_history_id': r.get('id'),
                                     'sent_at': r.get('sent_at'),
                                     'reason': 'no resend html and no stored '
                                               'digest_content'})
        blocks.append({
            'sent_at': r.get('sent_at'),
            'digest_history_id': r.get('id'),
            'subject': r.get('subject'),
            'text': text,
            'source': source,
            'footer_count': footer_count,
        })

    hidden_items = _hidden_items_in_window(real_db, user_id, start_date,
                                           end_date)

    hidden_by_date = {}
    for h in hidden_items:
        hidden_by_date[h['hidden_at'][:10]] = \
            hidden_by_date.get(h['hidden_at'][:10], 0) + 1

    conservation_issues = []
    for b in blocks:
        if b['footer_count'] is None:
            continue
        day = str(b['sent_at'] or '')[:10]
        db_count = hidden_by_date.get(day, 0)
        if db_count != b['footer_count']:
            conservation_issues.append({
                'digest_history_id': b['digest_history_id'],
                'sent_at': b['sent_at'],
                'footer_says': b['footer_count'],
                'db_shows': db_count,
                'detail': (f'delivered footer states {b["footer_count"]} '
                           f'hidden item(s) on {day}, the item tables show '
                           f'{db_count} hidden that day'),
            })

    if truncated:
        conservation_issues.append({
            'digest_history_id': None,
            'sent_at': None,
            'footer_says': None,
            'db_shows': None,
            'detail': (f'TRUNCATED: {available} digests in window, '
                       f'max_digests={max_digests}, graded the oldest '
                       f'{len(rows)}. The remaining '
                       f'{available - len(rows)} are unread, so recall over '
                       f'this window is a floor, not a measurement.'),
        })

    return {
        'blocks': blocks,
        'hidden_items': hidden_items,
        'degraded': bool(degraded_digests),
        'degraded_digests': degraded_digests,
        'conservation_issues': conservation_issues,
        'digests_examined': len(blocks),
        'digests_resend_ok': resend_ok,
        'digests_fallback_used': fallback_used,
        'digests_available': available,
        'truncated': truncated,
        'max_digests': max_digests,
        'window': {'start': start_date, 'end_exclusive': end_date,
                   'digest_end_exclusive': digest_end,
                   'lag_days': DIGEST_LAG_DAYS},
    }


# ---- demand side (Gmail) goes here, added by Stage 1b ----
#
# build_demand_corpus(...) belongs below this line. It owns the read-only,
# date-scoped Gmail fetch for [start_date, end_date) and the ideal-item set.
# Nothing above this line needs to change to accommodate it.
#
# One instruction it MUST carry into the grader prompt, stated in
# _digest_rows_in_window's docstring and repeated here because this is where it
# gets written: an ideal item sourced from an email dated in the last
# DIGEST_LAG_DAYS days of [start_date, end_date) may legitimately appear only
# in a digest from the trailing days of the delivered corpus. Its absence from
# the earlier blocks is not a miss.


# ---------------------------------------------------------------------------
# (6) The demand corpus: the real inbox, read-only
# ---------------------------------------------------------------------------

def build_demand_corpus(user_id, start_date, end_date, real_db=None,
                        fetch_metadata=None, fetch_full=None,
                        classify_fn=None, max_emails=None, shadow_dir=None):
    """The SOURCE EMAILS for [start_date, end_date), straight from Gmail.

    This is the demand half: what a perfect assistant WOULD have surfaced.
    Stage 2's grader reads these real emails against the REAL DELIVERED digest
    that build_delivered_corpus assembled, which is the whole reason this basis
    is not circular.

    NO PARSER, DELIBERATELY. sim_september replays the mail through
    ClaudeParser and grades the parse. This function stops at the fetched
    bodies: it never instantiates ClaudeParser, never calls _parse_batch, and
    spends NO parser AI. Grading a fresh parse is the circularity this whole
    module exists to escape, and skipping it is also the cost win. What still
    costs money on this basis: the scanner's own classify pass (see
    classify_fn below, and it is skippable) and Stage 2's Opus grader.

    EVERY EMAIL IN THE WINDOW, NOT JUST THE CAPTURED ONES. source_emails
    carries the full body of every in-window email that survived
    _exclude_own_emails and the cap, whatever the scanner thought of it. If we
    handed Stage 2 only the captured pile, an email the scanner wrongly dropped
    could never be graded as a miss and the number would answer "of the mail we
    kept, how much reached the digest?" instead of the question we are asking.
    Capture is the dominant failure mode; it has to be inside the measurement,
    not next to it.

    THE TRAILING-LAG INSTRUCTION, WHICH STAGE 2 MUST WRITE INTO ITS PROMPT.
    The digest window is DIGEST_LAG_DAYS wider than this source window, on
    purpose (see _digest_rows_in_window). The mirror of that fact belongs in
    the grader prompt and nowhere else: an ideal item sourced from an email
    dated in the LAST DIGEST_LAG_DAYS days of [start_date, end_date) may
    legitimately appear ONLY in a digest from the trailing days of the
    delivered corpus, and its absence from the earlier digests is NOT a miss.
    Nothing here computes that; this function's job is to make it impossible
    for Stage 2 to miss it.

    Seams, all defaulting to the real implementation and all overridable so the
    tests run fully offline (same shapes sim_september uses):
      - fetch_metadata(query, cap) -> list[metadata dict]   (Gmail list+get)
      - fetch_full(scanner, ids)   -> list[full email dict] (Gmail full get)
      - classify_fn(scanner, meta) -> (auto_ids, ai_ids, verdicts)

    classify_fn exists ONLY to fill counts.captured / counts.dropped, which is
    what weekly_number's report reads. It does not gate source_emails. If it
    raises, the counts come back None and counts.classification says why; they
    are never faked, because a captured/dropped split invented here would be a
    number about nothing.

    READ-ONLY, structurally. Gmail is list + get only, never modify. Every
    write the scanner makes lands in a fresh throwaway shadow DB seeded from
    the real one by sim_september._seed_shadow_db, the same contract the sim
    has run under since it was audited. The real DB is only read.
    Proving state_untouched is NOT left to the caller: safety carries
    state_digest_before, taken here before the first Gmail call, and
    grade_resend_window takes the matching after-digest and returns the verdict
    (see _state_safety). A caller that has to remember to check is a caller who
    eventually does not, and a missing safety key reads as a pass.

    Returns:
      source_emails          full email dicts, sorted by id, the same shape
                             sim_september's kid_emails list carries
      window_examined / window_truncated / window_total_available /
      window_selection       the same oldest-first truncation reporting the
                             sim uses. Truncation is LOUD, never silent: the
                             live fetch keeps messages[-cap:], so a truncated
                             run examined the OLDEST slice of the window and
                             its recall is a floor over that slice.
      counts                 in_window / considered / captured / dropped
      safety                 shadow_db_path + real_db_path
    """
    import tempfile
    import uuid

    import sim_september as sim
    from database import Database
    from smart_scanner import SmartScanner
    from main import load_config

    config = load_config()
    model = config.get('claude', {}).get('model', DEFAULT_MODEL)

    if real_db is None:
        real_db = Database()
    real_db_path = str(real_db.db_path)
    # The BEFORE half of the read-only proof, taken before a single Gmail call
    # or shadow seed. grade_resend_window takes the AFTER half and compares
    # (_state_safety). Taken here rather than left to the caller because a
    # caller that forgets it produces a result whose safety key is absent, and
    # an absent key reads as a pass to anything checking `is False`.
    state_digest_before = sim._state_tables_digest(real_db_path)

    # Same clamp as the sim, on the sim's own constants: an explicit caller
    # value may EXCEED the default for a deliberate big-inbox run, never past
    # the hard ceiling. Do not introduce a second ceiling here.
    max_emails = max(1, min(int(max_emails or sim.MAX_EMAILS_PER_RUN),
                            sim.MAX_EMAILS_HARD_CEILING))

    # --- shadow DB (structural write isolation) ---------------------------
    if shadow_dir is None:
        shadow_dir = tempfile.mkdtemp(prefix='demand_shadow_')
    shadow_path = os.path.join(shadow_dir, f'shadow_{uuid.uuid4().hex}.db')
    shadow_db, shadow_user_id = sim._seed_shadow_db(real_db, user_id,
                                                    shadow_path)

    # --- read-only, date-scoped Gmail client ------------------------------
    # When both Gmail seams are injected (the test path) we build NO real
    # client: a stub with a .service attribute satisfies the SmartScanner
    # constructor without touching OAuth.
    if fetch_metadata is None or fetch_full is None:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        creds = get_user_credentials(user_id)
        if not creds:
            raise ValueError(
                f"No OAuth credentials for user {user_id} (re-auth needed)")
        gmail_client = _build_gmail_client_from_creds(creds)
    else:
        class _StubClient:
            service = None
        gmail_client = _StubClient()

    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=shadow_user_id, db=shadow_db)

    query = sim.build_window_query(start_date, end_date,
                                   scanner._build_scan_query)

    if fetch_metadata is None:
        def fetch_metadata(q, cap):
            return sim._live_fetch_metadata(scanner, q, cap)
    meta = fetch_metadata(query, max_emails) or []
    meta = scanner._exclude_own_emails(meta)
    total_in_window = len(meta)
    # Truncation, reported exactly as the sim reports it. A fetch that comes
    # back at or above the cap cannot have seen the whole window.
    # window_total_available stays 'unknown' because the bounded fetch never
    # pages the full inbox, so the true total is the one thing the cap forbids
    # us to learn.
    window_truncated = total_in_window >= max_emails
    window_total_available = 'unknown' if window_truncated else total_in_window
    window_selection = 'oldest_first'
    meta = meta[:max_emails]

    # --- scanner verdicts: counts only, never a gate ----------------------
    captured = None
    dropped = None
    classification = 'ok'
    if classify_fn is None:
        def classify_fn(sc, metadata):
            auto, remaining = sc._keyword_pre_filter(metadata)
            v = dict(getattr(sc, '_capture_verdicts', None) or {})
            ai = sc._classify_emails(remaining) if remaining else []
            return list(auto), list(ai), v
    try:
        auto_ids, ai_ids, _verdicts = classify_fn(scanner, meta)
        captured_ids = sorted(set(list(auto_ids) + list(ai_ids)))
        captured = len(captured_ids)
        dropped = len(meta) - captured
    except Exception as e:
        print(f"[demand] scanner classification unavailable: {e}")
        classification = f'unavailable: {type(e).__name__}: {e}'[:200]

    # --- full bodies for the whole considered window (read-only) ----------
    if fetch_full is None:
        def fetch_full(sc, ids):
            return sc._fetch_full_emails(ids)
    considered_ids = [m.get('id') for m in meta if m.get('id')]
    source_emails = fetch_full(scanner, considered_ids) or []
    # Sort AFTER the fetch: _fetch_full_emails may reorder or drop ids, and
    # Stage 2 batches off this list, so a stable order here is what pins batch
    # composition run to run.
    source_emails = sorted(source_emails, key=lambda em: em.get('id') or '')

    return {
        'source_emails': source_emails,
        'window': {'start': start_date, 'end_exclusive': end_date,
                   'grader_lag_days': DIGEST_LAG_DAYS},
        'window_examined': len(meta),
        'window_truncated': window_truncated,
        'window_total_available': window_total_available,
        'window_selection': window_selection,
        'counts': {
            'in_window': total_in_window,
            'considered': len(meta),
            'captured': captured,
            'dropped': dropped,
            'fetched_full': len(source_emails),
            'classification': classification,
            'max_emails_cap': max_emails,
        },
        'safety': {
            'shadow_db_path': shadow_path,
            'real_db_path': real_db_path,
            # The BEFORE half of the state-untouched proof. grade_resend_window
            # closes it; see _state_safety.
            'state_digest_before': state_digest_before,
        },
    }


# ---------------------------------------------------------------------------
# (7) The screen: cheap triage in front of the full grade
# ---------------------------------------------------------------------------
#
# build_demand_corpus hands Stage 2 EVERY in-window email, on purpose, because
# a wrongly-dropped school email can only be graded as a miss if the grader
# gets to read it. Full-Opus-grading 400 bodies per account per window is the
# price of that, and it is a price we do not have to pay in full: most of those
# 400 are receipts, newsletters and shipping notifications that no amount of
# careful reading turns into a school item.
#
# So this is a COARSE first pass over metadata only (subject, sender, a short
# snippet), which narrows the pile before the expensive full-body read. It is
# built to over-include: a false positive costs one full grade, a false
# negative costs a silently unmeasured miss, and those are not the same price.
#
# NOTHING HERE MAY COME FROM smart_scanner. Not its keyword pre-filter, not its
# tier cascade, not its classify prompt, not a "just the constants" borrow. The
# entire reason this grader exists is to find the mail the production scanner
# throws away; a screen built out of the scanner's own judgment would inherit
# the scanner's blind spots exactly and then report zero leakage, which is the
# most convincing way possible to be wrong. Written from scratch, independently.
# If it ends up resembling the scanner, that is a coincidence to be re-derived,
# never a shortcut to be taken. audit_screen_leakage below is the check that
# keeps this honest, and it is not optional.

# Emails per screen call. Larger than sim_september.GRADE_BATCH_SIZE (10)
# because this pass carries metadata and a snippet rather than full bodies, so
# a batch of 50 still fits comfortably and costs one call instead of five.
SCREEN_BATCH_SIZE = 50

# How much of the body/snippet the screen sees per email. Enough to tell a
# school newsletter from a shipping notification, far short of enough to grade.
SCREEN_SNIPPET_CHARS = 600

# Attempts per screen batch. ONE retry, on the SAME model, mirroring
# sim_september's _grade_with_fallback rule: a retry absorbs a transient blip
# without ever crossing into the parser's model family, which would let the
# thing being measured help decide what gets measured.
SCREEN_ATTEMPTS = 2

_SCREEN_SYSTEM = """You are a COARSE FILTER in front of an expensive reader.

Below is a list of emails from one parent's inbox, each with its sender, \
subject and a short snippet. For each one, decide a single question:

  Could this email PLAUSIBLY contain something about a child, a school, a \
camp, a class, an activity, a team, a lesson, a doctor, a birthday party, a \
form, a payment for any of those, or anything else a parent-facing assistant \
should read closely?

ERR TOWARD INCLUDING. You are not the judge; you are the doorman. A wrong \
"yes" costs one careful read. A wrong "no" means a real school email is never \
read by anyone, and nobody ever finds out. Those are not the same mistake. \
When you are unsure, when the snippet is uninformative, when the sender is \
unfamiliar, or when the subject is vague, answer YES.

Answer NO only when you are confident the email is about none of that: an \
order confirmation or shipping notice for a consumer purchase, a bank or \
credit-card statement, a password reset or security alert, a retail promotion, \
a political or charitable solicitation with no child or school hook, a social \
network notification, a work email with no family content.

Two traps to avoid:
  - Bulk-mail infrastructure is not evidence. Schools, camps and PTAs send \
through the same mass-mail services stores use, and they land in the same \
promotional buckets. Judge the CONTENT, never the delivery mechanism.
  - A missing date is not evidence. Plenty of real school mail names no date \
in the subject or the snippet. That is what the careful read is for.

Return ONLY valid JSON, no prose, in this exact shape:
{"emails": [
  {"email_index": <int, 1-based within this batch>,
   "plausible": true|false,
   "why": "<a few words>"}
]}
Include one object per email, in order.
"""


def _screen_verdict_included(value):
    """Is this screen verdict an EXCLUSION? Only an explicit no counts.

    The documented rule is that an unparseable verdict resolves to INCLUSION,
    and `bool(value)` broke it in the one direction that matters: None, 0 and
    "" are all falsey, so a null `plausible`, a missing key defaulted to a
    falsey value, or a model that answered with an empty string all excluded a
    real email silently. Only a literal False, or a string the model plainly
    meant as a no ('false', 'no', '0'), excludes. Everything else, including a
    value nobody can parse, includes: a wrong yes costs one careful read, a
    wrong no costs an unmeasured miss.
    """
    if value is False:
        return False
    if isinstance(value, str) and value.strip().lower() in (
            'false', 'no', '0'):
        return False
    return True


def _screen_batch(entries, model, client=None):
    """Screen ONE batch of emails on metadata alone. Returns {id: bool}.

    `entries` is a list of dicts:
        {'id', 'subject', 'sender', 'snippet_or_short_body'}
    and the return maps each entry's id to True (read this closely) or False
    (screened out). One model call per batch.

    INDEPENDENT OF smart_scanner, DELIBERATELY AND STRUCTURALLY. This function
    does not import SmartScanner, does not call its keyword pre-filter, does
    not consult its tier cascade, and does not reuse its classify prompt or any
    fragment of it. The prompt above was written from scratch for this job. The
    reason is not style: this whole module exists to measure what the
    production pipeline wrongly discards, and a screen borrowed from that
    pipeline would discard exactly the same mail, then report that nothing was
    discarded. Re-derive rather than reuse, every time.

    Runs on the independent grader family (Opus by default, same family the sim
    grades on) for the same reason the sim's grader does: the parser's own
    model family must not get a vote in what gets measured.

    Two shapes of missing answer both resolve to True, which is the inclusive
    direction: an email_index the model omits, and a row whose `plausible` key
    is absent or unparseable. A screen that silently answers "no" on a
    malformed response would be indistinguishable from a screen that works.

    Raises on an API or JSON failure. The caller (screen_source_emails) owns
    the retry and the fail-toward-inclusion handling; keeping the raise here is
    what lets a test drive both paths.
    """
    import json

    import sim_september as sim

    entries = list(entries or [])
    if not entries:
        return {}

    lines = []
    for i, e in enumerate(entries, 1):
        snippet = str(e.get('snippet_or_short_body') or '')[:SCREEN_SNIPPET_CHARS]
        lines.append(
            f"=== EMAIL {i} ===\n"
            f"Sender: {e.get('sender') or ''}\n"
            f"Subject: {e.get('subject') or ''}\n"
            f"Snippet: {snippet}\n"
        )
    prompt = _SCREEN_SYSTEM + "\n\n" + "\n".join(lines)

    if client is None:
        import anthropic
        client = llm_client.make_client(timeout=llm_client.client_timeout(120.0))

    create_kwargs = {
        'model': model,
        'max_tokens': 4000,
        'messages': [{"role": "user", "content": prompt}],
    }
    # Same guard sim_september uses: Opus-class models 400 on `temperature`, so
    # the kwarg is omitted there rather than pinned to 0. Every other family
    # keeps the determinism.
    if sim._model_accepts_temperature(model):
        create_kwargs['temperature'] = sim.DEFAULT_GRADER_TEMPERATURE

    response = client.messages.create(**create_kwargs)
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='resend_grader_screen', model=model)
    except Exception:
        pass

    text = llm_client.response_text(response).strip()
    if text.startswith('```'):
        parts = text.split('\n')
        end_idx = -1
        for i, ln in enumerate(parts[1:], 1):
            if ln.strip() == '```':
                end_idx = i
                break
        text = '\n'.join(parts[1:end_idx]) if end_idx > 0 else '\n'.join(parts[1:])
    parsed = json.loads(text)

    by_index = {}
    for row in (parsed.get('emails') or []):
        try:
            by_index[int(row.get('email_index'))] = row
        except (TypeError, ValueError):
            continue

    out = {}
    for i, e in enumerate(entries, 1):
        row = by_index.get(i)
        if row is None or 'plausible' not in row:
            out[e.get('id')] = True
            continue
        out[e.get('id')] = _screen_verdict_included(row.get('plausible'))
    return out


def _default_screen_model():
    """The independent grader model, resolved the way the sim resolves it:
    config.claude.sim_grader_model, else the proven-callable Opus default.
    Falls back to that default if the config read itself fails, because a
    screen that cannot name a model would otherwise take the whole pass down
    for a config problem."""
    try:
        from main import load_config
        cfg = (load_config() or {}).get('claude', {}) or {}
        return cfg.get('sim_grader_model') or OPUS_MODEL
    except Exception:
        return OPUS_MODEL


def screen_source_emails(source_emails, grade_screen_fn=None, model=None):
    """Narrow build_demand_corpus's source_emails before the full grade.

    Returns (plausible, screened_out, screen_failures):
      plausible        the original email dicts the screen says are worth a
                       careful read
      screened_out     the original email dicts it says are not. Feed these to
                       audit_screen_leakage; do NOT simply discard them, or the
                       screen becomes an unmeasured filter in the middle of a
                       measurement instrument.
      screen_failures  batches whose screen call failed twice, as
                       [{'batch', 'ids', 'error'}]. Their emails are in
                       `plausible`.

    (Spec said "two lists"; the third element is the failure record it also
    asked for, returned rather than logged so a caller cannot miss it.)

    FAILURE FAILS TOWARD INCLUSION. A batch is retried ONCE on the same model
    (sim_september's same-family-only rule, mirrored rather than imported: its
    retry helper closes over the sim's own provenance dict). If the retry also
    raises, those emails go into `plausible` and are named in screen_failures.
    The alternative directions are both worse: dropping them shrinks the corpus
    silently, and putting them in screened_out would let the leakage audit
    report a screen decision that was never actually made.

    grade_screen_fn(entries, model) -> {id: bool} defaults to _screen_batch.
    Injected in tests so nothing here calls Anthropic.
    """
    source_emails = list(source_emails or [])
    if not source_emails:
        return [], [], []

    screen = grade_screen_fn or _screen_batch
    model = model or _default_screen_model()

    verdicts = {}
    screen_failures = []
    for i in range(0, len(source_emails), SCREEN_BATCH_SIZE):
        chunk = source_emails[i:i + SCREEN_BATCH_SIZE]
        entries = [{
            'id': em.get('id'),
            'subject': em.get('subject'),
            'sender': em.get('sender'),
            'snippet_or_short_body': (
                em.get('snippet') or em.get('body') or ''
            )[:SCREEN_SNIPPET_CHARS],
        } for em in chunk]

        result = None
        last_error = None
        for attempt in range(SCREEN_ATTEMPTS):
            try:
                result = screen(entries, model) or {}
                break
            except Exception as e:
                last_error = f"{type(e).__name__}: {e}"[:300]
                print(f"[screen] batch {i // SCREEN_BATCH_SIZE} attempt "
                      f"{attempt + 1} failed on {model}: {e}")
        if result is None:
            screen_failures.append({
                'batch': i // SCREEN_BATCH_SIZE,
                'ids': [e['id'] for e in entries],
                'error': last_error,
            })
            for e in entries:
                verdicts[e['id']] = True
            continue
        for e in entries:
            # A verdict the screen never returned is an inclusion, same rule
            # _screen_batch applies to a row the model omitted, and the same
            # only-an-explicit-no comparator so a null never excludes.
            verdicts[e['id']] = _screen_verdict_included(
                result.get(e['id'], True))

    plausible = [em for em in source_emails if verdicts.get(em.get('id'), True)]
    screened_out = [em for em in source_emails
                    if not verdicts.get(em.get('id'), True)]
    return plausible, screened_out, screen_failures


def audit_screen_leakage(screened_out, fetch_full=None, grade_batch=None,
                         sample_size=None, model=None):
    """Full-grade a sample of what the SCREEN threw away. The honesty backstop.

    Structurally this is sim_september's capture audit pointed at a different
    failure mode, and the distinction matters more than the resemblance:

      capture audit   grades what the PRODUCTION SCANNER dropped. A hit there
                      is a customer-visible bug: the parent never got the item.
      THIS audit      grades what THIS MODULE'S SCREEN dropped. A hit here is a
                      MEASUREMENT bug: the item may well have reached the
                      parent, but our own instrument declined to look, so the
                      number it produces is over-stated by an unknown amount.

    Those must never be summed or reported as one figure. The returned dict
    therefore carries audit_kind='screen_leakage' and keeps the capture audit's
    KEY SHAPE, so existing rendering code (weekly_number.pool,
    build_report_email) can display it unmodified while the label keeps the two
    apart.

    Sampling is sim_september._stride_sample (imported, not reimplemented) over
    the screened-out emails sorted by id: evenly spaced and deterministic, so a
    re-run grades the same emails and the sample spans the whole window instead
    of clustering at one end. Default sample_size is
    sim_september.CAPTURE_AUDIT_SAMPLE.

    Seams:
      fetch_full(ids) -> list[email dict]   optional. Use when screened_out
                         carries metadata only and the full grade needs bodies.
                         Note this is (ids), NOT the sim's (scanner, ids):
                         there is no scanner in this module and inventing one
                         to match a signature would be worse than the mismatch.
      grade_batch(entries, model) -> {'emails': [...]}   the REAL full grader,
                         Stage 2b's. Same signature as
                         sim_september._default_grade_batch. There is no
                         default: with no grader this returns ran=False rather
                         than inventing a clean result, because "we did not
                         check" and "we checked and found nothing" are the two
                         readings this audit exists to keep apart.

    Returns (capture-audit shape plus three keys of its own):
      ran, reason (when not ran), audit_kind, dropped_total, sampled,
      sampled_selected, batches_failed, sampled_with_real_items,
      miss_rate_in_sample, estimated_dropped_emails_with_items, examples
    """
    import sim_september as sim

    screened_out = list(screened_out or [])
    base = {'audit_kind': 'screen_leakage'}
    if not screened_out:
        return dict(base, ran=False, reason='no screened-out emails')
    if grade_batch is None:
        return dict(base, ran=False,
                    reason='no grader supplied; screen leakage unmeasured')

    if sample_size is None:
        sample_size = sim.CAPTURE_AUDIT_SAMPLE
    model = model or _default_screen_model()

    ordered = sorted(screened_out, key=lambda em: em.get('id') or '')
    sample = sim._stride_sample(ordered, sample_size)
    sample_ids = [em.get('id') for em in sample]

    if fetch_full is not None:
        fetched = fetch_full(sample_ids) or []
        by_id = {em.get('id'): em for em in fetched}
        sample = [by_id.get(i) for i in sample_ids if by_id.get(i)]

    entries = [{
        'id': em.get('id'),
        'subject': em.get('subject'),
        'sender': em.get('sender'),
        'body': em.get('body') or '',
        # No parser runs in this module (build_demand_corpus's standing rule),
        # so nothing here middle-truncates a body and the flag is always False.
        'truncated': False,
        # Nothing was extracted, which is the point: the grader is asked what
        # SHOULD have been found in an email our own screen refused to read.
        'extracted': {'events': [], 'action_items': []},
    } for em in sample]

    missed = []
    graded = 0
    batches_failed = 0
    for i in range(0, len(entries), sim.GRADE_BATCH_SIZE):
        chunk = entries[i:i + sim.GRADE_BATCH_SIZE]
        res = None
        for attempt in range(SCREEN_ATTEMPTS):
            try:
                res = grade_batch(chunk, model) or {}
                break
            except Exception as e:
                print(f"[screen-audit] grade batch {i // sim.GRADE_BATCH_SIZE} "
                      f"attempt {attempt + 1} failed on {model}: {e}")
        if res is None:
            batches_failed += 1
            continue
        rows = {}
        for row in (res.get('emails') or []):
            try:
                rows[int(row.get('email_index'))] = row
            except (TypeError, ValueError):
                continue
        for j, entry in enumerate(chunk, 1):
            graded += 1
            row = rows.get(j) or {}
            n_items = (len(row.get('ideal_events') or [])
                       + len(row.get('ideal_tasks') or []))
            if n_items > 0:
                missed.append({
                    'id': entry['id'],
                    'subject': entry['subject'],
                    'sender': entry['sender'],
                    'lost_items': n_items,
                })

    # DENOMINATOR NOTE, and a deliberate departure from the capture audit: this
    # rate is over the emails actually GRADED, not the emails selected. The sim
    # divides by the selected count, so a run where half the grade batches died
    # halves its own leakage estimate. sampled_selected and batches_failed are
    # both returned so an incomplete audit is visible rather than merely
    # smaller.
    n_dropped = len(screened_out)
    rate = (len(missed) / graded) if graded else 0.0
    return dict(
        base,
        ran=True,
        dropped_total=n_dropped,
        sampled=graded,
        sampled_selected=len(entries),
        batches_failed=batches_failed,
        sampled_with_real_items=len(missed),
        miss_rate_in_sample=round(rate, 4),
        # Extrapolated across everything the screen dropped. An ESTIMATE, and
        # labelled one: it sizes the hole in our own measurement.
        estimated_dropped_emails_with_items=int(round(rate * n_dropped)),
        examples=missed[:10],
    )


# ---------------------------------------------------------------------------
# (8) The full grade: two passes against the digest she really received
# ---------------------------------------------------------------------------
#
# RECALL asks: for each REAL source email, did the items a perfect assistant
# would have surfaced actually turn up in the REAL delivered digest? The
# grader reads one source email at a time against the whole delivered corpus.
#
# PRECISION asks the mirror: of the items the delivered digest actually SHOWED
# her, was each one right, and does any real source email support it at all?
#
# Neither pass runs the parser. The sim grades a fresh parse against the same
# pipeline's own reading of the mail; these two grade REAL MAIL against a REAL
# SENT DIGEST, which is the whole reason this basis is not circular.
#
# The scoring math is IMPORTED from sim_september (_aggregate,
# _window_item_outcomes, _canonical_item_key, _is_correctly_empty), never
# reimplemented. Two graders with two copies of the recall formula drift, and
# the drift shows up as a metric change nobody ordered.

# Per-source-email body budget for the RECALL pass, after compaction.
#
# This deliberately equals the parser's own standard cap (claude_parser's
# max_body_length, 12000) but is OUR constant, not an import of theirs, and it
# can be raised here alone. State the limit plainly: an item that lives in the
# middle span this cut is invisible to the ideal set, so it can never be named
# as a miss. That is the one place this basis still inherits a parser-shaped
# blind spot, and raising this number is the lever that shrinks it. It is a
# COST bound, not a parity contract.
GRADE_BODY_CHARS = 12000

# Per-source-email budget in the PRECISION pass's shared corpus, much smaller
# on purpose. Precision asks a SUPPORT question (does any source email back
# this shown item?), not an extraction question, so the sender, the subject and
# the head of the body usually settle it. Where they do not, the answer is not
# a guess in either direction: it is UNVERIFIABLE_PRE_WINDOW, which is exactly
# the relief valve A-7 wants uncertainty routed into.
PRECISION_SOURCE_BODY_CHARS = 4000

# Total budget for that whole shared corpus, across every email in it. The
# entire corpus rides in ONE request; past the model's context window the call
# does not degrade, it errors. Roughly 150k characters is on the order of 40k
# tokens, which leaves ample room for the rules, the digests and the answer.
PRECISION_CORPUS_CHARS = 150000

# Per-digest-block budget in the delivered corpus. Digests are short; this is a
# guard against one pathological row, not a routine cut.
DIGEST_BLOCK_CHARS = 12000

# Output budget per grade call. Larger than sim_september's 4000: the recall
# pass emits a full ideal list AND a per-item finding for every email in the
# batch, and the precision pass enumerates every item a digest showed, which is
# routinely more rows than one email's worth of extraction.
#
# Raised 8000 -> 16000 after the first live run, where every precision batch on
# every account hit the ceiling mid-JSON. 16000 is deliberately the boundary
# and not past it: above roughly that, a non-streaming call starts tripping the
# SDK's own long-request guards, and switching these calls to streaming is a
# much larger change than this one.
GRADE_MAX_TOKENS = 16000

# Digest BLOCKS per precision call, and deliberately NOT sim.GRADE_BATCH_SIZE.
# Recall batches one SOURCE EMAIL per slot; precision batches a whole DELIVERED
# DIGEST per slot, and a real digest carries ~20-25 items, each of which needs
# its own finding in the answer. Ten digests per call is therefore an answer
# roughly twenty times the size of ten emails' worth, which is what exhausted
# the output budget on the first live run. Three keeps a batch's answer well
# inside GRADE_MAX_TOKENS with room for a heavy day.
PRECISION_GRADE_BATCH_SIZE = 3

_BODY_TRUNCATION_MARKER = "\n... [middle truncated; tail preserved] ...\n"

# All four size constants above are resolved at CALL time, not bound as
# default arguments, so a diagnostic run (or a test) can move one without
# reaching inside a function signature.


# --- shared rules ----------------------------------------------------------
#
# Adapted from sim_september._GRADE_SYSTEM. The class definitions, the
# blank-kid rule, the roster-supported-inference rule, the catch-all-label
# rule, the UNPLACEABLE convention and the TRUNCATED BODY convention are
# carried over VERBATIM (em dashes and all) so the two bases stay comparable;
# only the FRAMING changes, from "here is what the assistant extracted for this
# one email" to "here is everything the family's real digest emails contained".
# DEMOTED_TO_TRAY is the one class whose body had to change, because tray
# membership on this basis is resolved against a structured list rather than
# against a flag on an extracted item.

_RESEND_GRADE_SYSTEM = """You are grading a school-email assistant against the \
digest a parent ACTUALLY RECEIVED.

Nothing here is a simulation. You are shown the family's REAL mail for a \
window and the REAL digest emails that were delivered to them over the same \
window. Judge what reached the parent, not what a pipeline says it produced.

Classify every finding as exactly one of:
   - OK: the item reached the parent correctly (right date, right kid). NOTE: an \
item with NO kid attribution (blank / empty kid) is CORRECT when the source \
email does not identify a specific child. Blank is a legitimate, often correct \
answer, NOT a failure — do NOT mark such an item WRONG_KID; grade its \
attribution dimension OK.
   - MISSED_EVENT: a dated event a perfect assistant would surface never \
reached the parent at all.
   - WRONG_DATE: an event/task reached the parent but with the wrong date. THIS \
IS THE MOST SERIOUS ERROR.
   - WRONG_KID: the assistant named a SPECIFIC child that neither the source \
NOR the household roster supports. This covers (a) naming exactly one child for \
an item that plainly applies to MULTIPLE roster children or the whole \
household, (b) naming a child the email never indicates AND the roster does not \
make unambiguous (wrong school, wrong grade, or a school no roster child \
attends), and (c) naming any child at all when NO roster child attends the \
school/program the email is about. Guessing a child is the error; abstaining \
(leaving the kid blank) is NOT. Do NOT use WRONG_KID for a correctly-blank \
item. IMPORTANT — roster-supported inference is CORRECT, not a guess: when the \
household roster makes the child unambiguous — for example the email comes from \
a school, program, or class that EXACTLY ONE child in the roster attends, even \
if the email names no child — attributing it to that one child is correct \
inference. Grade it OK, not WRONG_KID. The reverse guard still applies: if MORE \
THAN ONE roster child attends that same school/program, naming just one of \
them is still WRONG_KID. CATCH-ALL LABELS ARE NOT A CHILD: a `kid` value of \
"Family", "Household", "All", "Both", "Unknown" or any similar catch-all is NOT \
a valid child attribution — it is a guess dressed up as an answer. When we do \
not know which child an item is for, the correct value is BLANK, never a \
catch-all label. Even an item that genuinely applies to the whole household \
stays BLANK unless the source (or the roster, per the rules above) names a \
specific child. A catch-all label used in place of blank is WRONG_KID; write \
its `detail` beginning with "CATCH-ALL LABEL:". Note the difference from \
roster-supported inference, which names a REAL roster child and is OK; the \
catch-all rule bans a FAKE one.
   - MISSED_TASK: a parent task/deadline that should have reached the parent \
never did.
   - EXTRA_ITEM: the digest showed something that is NOT a real dated event or \
task (a hallucination or noise). This class ALSO covers adult-only or \
congregation-wide programming from an affiliation org (synagogue, church, JCC, \
museum, etc.) that has no child-specific hook — for example an adult author \
talk, a fundraising gala, or a genetic-testing/health webinar aimed at grown-up \
congregants. Such content does not belong in a kids' digest under ANY pill \
(not even blank); grade it EXTRA_ITEM.
   - DEMOTED_TO_TRAY: a real ideal item did NOT appear anywhere in the \
delivered digest text, but a matching entry appears in the HIDDEN ITEMS list \
supplied alongside the corpus. Match loosely on identity (title, date, kid); \
the wording in that list is the assistant's internal phrasing and will not be \
identical. The parent can still recover a hidden item, but she has to go find \
it, so this is better than a miss and worse than a delivered item.

HOW TRAY MEMBERSHIP IS DECIDED, AND THE ONE WAY IT IS NOT. The HIDDEN ITEMS \
list is structured data, read straight from the assistant's own item tables. \
Cross-reference it directly. Do NOT try to infer what was hidden from the \
digest text: a delivered digest states only a COUNT of hidden items ("Left \
out: 3 items we didn't think belonged") and never names them, so any tray \
identity you think you read out of the prose is invented.

ATTRIBUTION RULE (read carefully): the `kid` field may be an empty string "" \
meaning "the source does not specify a child." When an email is genuinely \
school-wide, applies to multiple children, or is ambiguous about which child it \
concerns, the ideal `kid` is "" — do NOT invent a child to fill it. A blank kid \
is the correct answer there. BUT a child is NOT "invented" when the household \
roster pins it down: if the email is from a school, class, or program that \
exactly ONE roster child attends, that one child IS the supported attribution \
even though the email names no child by name — do not treat that as an \
invented guess. Only when two or more roster children share that school/program \
(or no roster child attends it) does the source fail to support a single child, \
and the ideal `kid` is "".

UNPLACEABLE items: if an item has NO kid AND its title does not name \
the school, camp, or organization, the parent cannot place it — that is a real \
quality problem, but it is a TITLE/context defect, not a wrong-kid one. Do NOT \
class it WRONG_KID and do NOT invent a new class for it. Instead, still grade \
the attribution dimension OK, and note the problem in that finding's `detail` \
text with the prefix "UNPLACEABLE:" (e.g. "UNPLACEABLE: 'Health form due' has \
no kid and no org in the title"). The org-in-title test is concrete: the title \
must name the school, camp, or organization (or a program unambiguously tied to \
one), so "Ethical Culture Health Form due" passes and "Health form due" does \
not.

Example pair (near-miss distinction): a school-wide "Ethical Culture Health \
Form due" delivered with a blank kid is OK — the org in the title lets the \
parent place it. The SAME item tagged to exactly one of three enrolled children \
when the email names no child is WRONG_KID. The bare "Health form due" with a \
blank kid is OK on attribution but gets an "UNPLACEABLE:" note in its detail.

TRUNCATED BODY rule: some emails are labelled "Body (TRUNCATED: ...)" — the \
middle of the original email was removed before you saw it. Grade ONLY the text \
shown; never infer missed items from the removed span. If your findings for a \
truncated email would otherwise be all-OK (including the "correctly empty" \
case), you MUST still note the truncation: begin that OK finding's `detail` \
with "TRUNCATED BODY:" so no truncated email is scored clean without the \
caveat on record.
"""


_RESEND_RECALL_SYSTEM = _RESEND_GRADE_SYSTEM + """

YOUR TASK ON THIS PASS IS RECALL.

Each message gives you one or more SOURCE EMAILS from the family's real inbox. \
Above, you already have the DELIVERED DIGEST CORPUS: the full text of every \
digest email this family actually received in the window, in date order, plus \
the HIDDEN ITEMS list.

For each source email:
1. Independently list the dated events and parent tasks a PERFECT assistant \
would surface from that email (only real, dated, actionable school items — \
ignore marketing, generic newsletters with no date/task, and pure FYI).
2. For each of those ideal items, search the DELIVERED DIGEST CORPUS for it. \
Match on meaning, not on wording: the digest rewrites titles, so "Picture Day" \
in the corpus matches "School Picture Day is Thursday" in the email.
3. Emit one finding per ideal item, in the SAME ORDER as you listed them \
(events first, then tasks):
   - present in the corpus, right date, right kid  -> OK
   - present but the date is wrong                 -> WRONG_DATE
   - present but the kid is wrong                  -> WRONG_KID
   - absent from the corpus, but a matching entry is in HIDDEN ITEMS \
                                                   -> DEMOTED_TO_TRAY
   - absent from BOTH the corpus and HIDDEN ITEMS  -> MISSED_EVENT (for an \
event) or MISSED_TASK (for a task)

Do NOT emit EXTRA_ITEM on this pass. Items the digest showed that no source \
email supports are judged on the other pass; here you would be guessing about \
mail you have not been shown.

Return ONLY valid JSON, no prose, in this exact shape:
{"emails": [
  {"email_index": <int, 1-based within this batch>,
   "ideal_events": [{"title": str, "date": "YYYY-MM-DD or ''", "kid": "str or '' when the source names no child"}],
   "ideal_tasks": [{"task": str, "deadline": "YYYY-MM-DD or ''", "kid": "str or '' when the source names no child"}],
   "findings": [{"class": "OK|MISSED_EVENT|WRONG_DATE|WRONG_KID|MISSED_TASK|DEMOTED_TO_TRAY",
                 "detail": str}]}
]}
If a source email has no real school items, return a single finding \
{"class": "OK", "detail": "correctly empty"} and empty ideal lists.
"""


_RESEND_PRECISION_SYSTEM = _RESEND_GRADE_SYSTEM + """

YOUR TASK ON THIS PASS IS PRECISION.

Each message gives you one or more DELIVERED DIGESTS: the actual text a parent \
received on a given day. Above, you already have the SOURCE EMAIL CORPUS: the \
family's real mail for the window that fed those digests.

For each delivered digest:
1. Enumerate the items it SHOWS her. One row per event or task the digest puts \
in front of her. Ignore the digest's own furniture: greetings, section \
headings, the hidden-items footer, the unsubscribe and manage-preferences \
lines, and any "nothing today" copy.
2. For each shown item, look for a source email in the corpus that supports \
it, and emit one finding per shown item, in the SAME ORDER as you listed them:
   - supported, right date, right kid   -> OK
   - supported but the date is wrong    -> WRONG_DATE
   - supported but the kid is wrong     -> WRONG_KID
   - no source email anywhere in the corpus supports it, and you are confident \
none could -> EXTRA_ITEM
   - you cannot verify it either way    -> UNVERIFIABLE_PRE_WINDOW (see below)

THE UNCERTAINTY RULE, AND IT IS BINDING. The source corpus you have is not the \
family's whole inbox. It covers one window, and a cheap first-pass filter \
already removed mail it judged obviously unrelated. So a shown item can be \
perfectly correct and still have no supporting email in front of you: a camp \
that started in June and "continues this week", a recurring Tuesday lesson \
announced back in the spring, a school calendar item from an email the filter \
dropped. Any of those, marked EXTRA_ITEM, would be us scoring our own \
incomplete evidence as the product's error.

So: use EXTRA_ITEM only when the item looks WRONG ON ITS FACE (a hallucinated \
date, an adult-only event in a kids' digest, an item contradicted by a source \
email you can see). When the item looks plausible and you simply cannot find \
its source, the answer is UNVERIFIABLE_PRE_WINDOW, and you say so in the \
detail: name what you looked for and why you think it may predate the window. \
Resolve every genuine doubt toward UNVERIFIABLE_PRE_WINDOW, never toward OK \
and never toward EXTRA_ITEM. It is counted and reported on its own, as neither \
a pass nor a failure, which is the honest place for it.

Do NOT emit MISSED_EVENT, MISSED_TASK or DEMOTED_TO_TRAY on this pass. You are \
looking at what the digest showed; what it failed to show is the other pass.

Return ONLY valid JSON, no prose, in this exact shape:
{"digests": [
  {"digest_index": <int, 1-based within this batch>,
   "shown_items": [{"title": str, "date": "YYYY-MM-DD or ''", "kid": "str or '' when the digest shows no child", "kind": "event|task"}],
   "findings": [{"class": "OK|WRONG_DATE|WRONG_KID|EXTRA_ITEM|UNVERIFIABLE_PRE_WINDOW",
                 "detail": str}]}
]}
If a delivered digest shows no items at all, return an empty shown_items list \
and a single finding {"class": "OK", "detail": "showed nothing"}.
"""

# The precision pass's own finding class, which sim_september does not have and
# must not silently inherit. It is deliberately absent from
# sim.DISCREPANCY_CLASSES, so sim._aggregate ignores it in class_counts and it
# lands in NEITHER the precision numerator nor its denominator. That is the
# whole design: an unverifiable item is not a pass and not a failure, and this
# module counts and reports it on its own.
UNVERIFIABLE_CLASS = 'UNVERIFIABLE_PRE_WINDOW'


# --- text preparation ------------------------------------------------------

def _compact_for_grader(body):
    """Body text with the parser's own low-value-content stripping applied.

    ClaudeParser._compact_body is a CLASSMETHOD, so this borrows the single
    source of truth for compaction without constructing a parser (which builds
    an Anthropic client and needs an API key, and which build_demand_corpus's
    standing no-parser rule forbids anyway). Fail-open to the raw body: losing
    tracking-URL cleanup costs tokens, and nothing else.

    DELIBERATELY NOT prepare_email_body_for_prompt, which is the sim's T3
    parity helper. Parity is the RIGHT contract there (the sim grades the
    parser's extraction, so the grader must see exactly the parser's text) and
    the WRONG one here: adopting the parser's truncation window would mean an
    item in the cut middle can never enter the ideal set, so a real miss
    becomes structurally invisible. That is the circularity this module exists
    to escape. Compaction is borrowed; truncation is ours, see
    GRADE_BODY_CHARS.
    """
    try:
        from claude_parser import ClaudeParser
        return ClaudeParser._compact_body(body or '')
    except Exception:
        return body or ''


def _grader_body_text(em, cap=None):
    """(text, truncated) for one source email, compacted then bounded.

    Head/tail middle truncation with the same marker the parser uses, so the
    TRUNCATED BODY rule in the prompt reads the same way it does in the sim.
    """
    cap = GRADE_BODY_CHARS if cap is None else cap
    body = em.get('body') or em.get('snippet') or ''
    body = _compact_for_grader(body)
    if len(body) <= cap:
        return body, False
    head_budget = int(cap * 0.4)
    tail_budget = cap - head_budget - 64
    return (body[:head_budget] + _BODY_TRUNCATION_MARKER
            + body[-tail_budget:]), True


def _email_date_iso(em):
    """'YYYY-MM-DD' for one email, or '' when it cannot be determined.

    Accepts an already-ISO value or an RFC 2822 Date header (stdlib
    email.utils, no new dependency). '' is a real answer, not an error, and the
    lag rule treats it in the non-flattering direction (see _lag_tail_flag).
    """
    raw = str(em.get('date') or '').strip()
    if not raw:
        return ''
    try:
        return datetime.strptime(raw[:10], '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(raw).strftime('%Y-%m-%d')
    except Exception:
        return ''


def _lag_tail_flag(iso_date, start_date, end_date):
    """'yes' / 'no' / 'unknown' for "did this email arrive late enough in the
    source window that its items may only show up in a trailing digest?"

    An UNPARSEABLE date answers 'unknown', and the prompt tells the grader to
    treat 'unknown' as 'no'. That is the direction that can only ever COST us
    recall, never flatter it: an unknown-dated item absent from the whole
    corpus is called a miss. Fail toward the number being worse.
    """
    if not iso_date:
        return 'unknown'
    lag_start = _shift_days(end_date, -DIGEST_LAG_DAYS)
    return 'yes' if iso_date >= lag_start else 'no'


def _lag_block(start_date, end_date):
    """The trailing-lag instruction, with this window's real dates in it.

    This is the ONE rule added to the sim's set rather than carried over, and
    it exists because the delivered corpus is DIGEST_LAG_DAYS wider than the
    source window on purpose (see _digest_rows_in_window and
    build_demand_corpus). Without it the grader reads a late-window item's
    absence from the earlier blocks as a miss, which is a phantom.

    With no window to compute against, the rule still ships, in its dateless
    form. Dropping it would reintroduce exactly the phantom it exists to stop.
    """
    try:
        digest_end = _shift_days(end_date, DIGEST_LAG_DAYS)
        lag_start = _shift_days(end_date, -DIGEST_LAG_DAYS)
    except (ValueError, TypeError):
        return (
            "TRAILING-LAG RULE (read this before you call anything missing).\n"
            "The delivered digest corpus deliberately runs LATER than the "
            f"source emails, by up to {DIGEST_LAG_DAYS} days, because a digest "
            "is built from mail that arrived BEFORE it was sent. An email that "
            "arrived near the end of the source window may therefore have its "
            "items appear ONLY in a digest block dated after the email itself. "
            "Absence from the EARLIER blocks is NOT evidence of a miss. Only "
            "total absence across the WHOLE corpus, trailing blocks included, "
            "is a miss.")
    return (
        "TRAILING-LAG RULE (read this before you call anything missing).\n"
        f"The source emails come from {start_date} up to but not including "
        f"{end_date}. The delivered digest corpus deliberately runs LATER than "
        f"that, through {digest_end}, because a digest is built from mail that "
        "arrived BEFORE it was sent.\n"
        f"So an email that arrived on or after {lag_start} is normally "
        "digested the NEXT morning, or the one after. For such an email "
        "(each source email is labelled 'Arrived in the trailing lag window'), "
        "its items may legitimately appear ONLY in a digest block dated after "
        "the email itself. Absence from the EARLIER blocks is NOT evidence of "
        "a miss. Only total absence across the WHOLE corpus, trailing blocks "
        "included, is a miss.\n"
        "The corpus in front of you is complete through that trailing date, so "
        "you are never missing a block you would need. A source email labelled "
        "'unknown' for that field should be treated as NOT in the lag window."
    )


def _precision_window_block(start_date, end_date):
    """The precision pass's own window statement. The recall pass has
    _lag_block; precision had nothing, and the omission showed.

    Two edges, and only one of them can be fixed by filtering:

      TRAILING. Digests sent on or after `end_date` are built partly from mail
      dated on or after `end_date`, which the source corpus deliberately
      excludes. Those digests are not graded at all (see
      _blocks_in_precision_scope), so nothing here has to explain them.

      LEADING. The digest sent ON `start_date` is built from mail that arrived
      BEFORE it, i.e. before the window opens, and that mail is also outside
      the corpus. This one is NOT filtered: a same-day evening send is largely
      built from that day's mail and is genuinely gradeable, so dropping the
      whole first day would throw away real signal to fix a partial problem.
      It is stated to the grader instead, because the UNVERIFIABLE_PRE_WINDOW
      relief valve already handles exactly this shape of missing evidence, and
      the class name literally says PRE_WINDOW.
    """
    if not (start_date and end_date):
        return (
            "SOURCE WINDOW RULE. The source email corpus covers ONE window and "
            "no more. A digest may legitimately show an item announced before "
            "that window opened, and you will find no supporting email for it "
            "here. That is UNVERIFIABLE_PRE_WINDOW, never EXTRA_ITEM.")
    return (
        "SOURCE WINDOW RULE (read this before you call anything an "
        "EXTRA_ITEM).\n"
        f"The source email corpus covers {start_date} up to but not including "
        f"{end_date}. Nothing outside those dates is in front of you.\n"
        f"The earliest digest here was sent on or shortly after {start_date}, "
        "and a digest is built from mail that arrived BEFORE it was sent. So "
        "an item in the earliest digest may well be sourced from mail that "
        "PREDATES this window and is therefore absent from the corpus by "
        "construction, not because it was invented. Any such item is "
        f"{UNVERIFIABLE_CLASS}, never EXTRA_ITEM.")


def _roster_block(roster):
    """The sim's roster block, verbatim in wording. Accepts either an
    already-rendered string or a list of child dicts (rendered through
    sim_september._render_roster, not a second copy of it). Returns '' when
    there is no roster, in which case the caller omits the block."""
    import sim_september as sim

    if roster is None:
        return ''
    if not isinstance(roster, str):
        roster = sim._render_roster(roster)
    if not (roster or '').strip():
        return ''
    return (
        "HOUSEHOLD ROSTER (the children in this household, with the "
        "school/grade we know for each — use this to judge whether an "
        "attribution is SUPPORTED by household knowledge; see the WRONG_KID "
        "rules above):\n" + roster.strip() + "\n")


# --- the two shared corpora (these are what prompt caching is for) ---------

def _delivered_corpus_text(delivered_corpus, cap=None):
    """The full delivered-digest corpus as one labelled text block.

    A digest we could not read (source 'missing') is rendered as an explicit
    UNKNOWN, never omitted and never left looking empty. An empty digest and an
    unreadable one are opposite facts, and silently merging them would make
    recall look better the more of the corpus we lost.
    """
    cap = DIGEST_BLOCK_CHARS if cap is None else cap
    parts = []
    for b in (delivered_corpus.get('blocks') or []):
        header = (f"=== DIGEST DELIVERED {b.get('sent_at') or 'unknown date'} "
                  f"(id {b.get('digest_history_id')}) ===")
        text = (b.get('text') or '').strip()
        if not text:
            parts.append(
                header + "\n(THIS DIGEST COULD NOT BE READ. Treat its contents "
                         "as UNKNOWN, not as empty: an item you cannot find "
                         "elsewhere may well have been in here.)")
            continue
        if len(text) > cap:
            text = text[:cap] + "\n... [digest text truncated] ..."
        subject = b.get('subject') or ''
        parts.append(f"{header}\nSubject: {subject}\n{text}")
    body = "\n\n".join(parts) or "(no digests were delivered in this window)"
    return ("=== DELIVERED DIGEST CORPUS ===\nEvery digest email this family "
            "actually received in the window, oldest first.\n\n" + body)


def _hidden_items_text(delivered_corpus):
    """The hidden-item tray as structured JSON, for the grader to
    cross-reference. Identity comes from the item tables, never from the
    delivered HTML (which carries a count and no titles)."""
    import json

    items = delivered_corpus.get('hidden_items') or []
    return ("=== HIDDEN ITEMS ===\nItems the assistant recognised but held back "
            "into the recoverable tray instead of showing her, read from its "
            "own item tables. This list is the ONLY source of tray identity; "
            "the digest text above never names a hidden item. Match loosely on "
            "title, date and kid.\n"
            + json.dumps(items, ensure_ascii=False, indent=None))


def _source_corpus_text(source_emails, cap=None, total_cap=None):
    """(text, included, omitted) for the precision pass's shared corpus.

    Bodies are held to PRECISION_SOURCE_BODY_CHARS because this pass asks
    whether an item is SUPPORTED, not what should be extracted.

    THE TOTAL BUDGET IS NOT COSMETIC. This whole corpus rides in one request,
    and a big window can carry hundreds of emails; past the model's context
    window the call does not degrade, it fails. Emails past the budget are
    dropped OLDEST-FIRST-KEPT (deterministic, so a re-run drops the same ones)
    and the count comes back so the caller can say so out loud.

    The direction this fails in is the safe one, and it is safe BECAUSE of the
    A-7 rule: a shown item whose supporting email got dropped here reads as
    UNVERIFIABLE_PRE_WINDOW, which is counted separately and charged to
    nobody. It never becomes an EXTRA_ITEM, so a budget cut can never
    manufacture a product failure out of our own truncation.
    """
    cap = PRECISION_SOURCE_BODY_CHARS if cap is None else cap
    total_cap = PRECISION_CORPUS_CHARS if total_cap is None else total_cap
    parts = []
    used = 0
    omitted = 0
    for i, em in enumerate(source_emails or [], 1):
        body, _trunc = _grader_body_text(em, cap=cap)
        chunk = (f"--- SOURCE EMAIL {i} ---\n"
                 f"Date: {_email_date_iso(em) or (em.get('date') or 'unknown')}\n"
                 f"Sender: {em.get('sender') or ''}\n"
                 f"Subject: {em.get('subject') or ''}\n"
                 f"Body:\n{body}")
        if used + len(chunk) > total_cap and parts:
            omitted += 1
            continue
        parts.append(chunk)
        used += len(chunk)
    body = "\n\n".join(parts) or "(no source emails in this window)"
    header = ("=== SOURCE EMAIL CORPUS ===\nThe family's real mail for this "
              "window. Bodies are held to a support-checking length, so an "
              "item you cannot confirm here is UNVERIFIABLE_PRE_WINDOW, not "
              "EXTRA_ITEM.\n")
    if omitted:
        header += (f"NOTE: {omitted} further email(s) did not fit in this "
                   "corpus. Treat any item you cannot trace as "
                   "UNVERIFIABLE_PRE_WINDOW; the evidence is incomplete and "
                   "that is our limitation, not the assistant's error.\n")
    return header + "\n" + body, len(parts), omitted


# --- the model call --------------------------------------------------------

def _default_resend_grade_batch(create_kwargs, model, client=None):
    """One grade call. `create_kwargs` carries `system` (a LIST of content
    blocks, the last of which is cache-controlled) and `messages`.

    The seam is the whole create_kwargs rather than a list of entries because
    the caching breakpoint lives in the request shape, and a test that cannot
    see the request shape cannot prove the breakpoint is there.

    PROMPT CACHING, and what a healthy run looks like. The system blocks are
    the SHARED PREFIX of every batch call in a pass (rules, roster, lag rule,
    then the big corpus), and the per-batch content rides in `messages`, after
    the breakpoint. Anthropic caches the prefix up to and including the block
    carrying cache_control, so the single breakpoint on the last system block
    covers all of them.

    Expected usage on a two-or-more-batch pass, for Stage 3 to verify against
    real numbers:
      batch 1: usage.cache_creation_input_tokens ~= the whole prefix,
               usage.cache_read_input_tokens == 0
      batch 2+: usage.cache_read_input_tokens ~= that same number,
               usage.cache_creation_input_tokens == 0, and
               usage.input_tokens counts only the per-batch tail
    Two non-failures that look like failures: a prefix under the minimum
    cacheable size (1024 tokens on Sonnet/Opus) simply never caches, and the
    ephemeral cache has a five-minute idle TTL, so batches spaced further apart
    than that re-create the prefix. Neither is an error; both show up as
    cache_creation on a later batch.
    """
    import json

    if client is None:
        import anthropic
        # 180s rather than the screen pass's 120s: this pass carries a much
        # larger output budget, and a client-side timeout on a call that was
        # merely slow is a second failure mode wearing the first one's face.
        client = llm_client.make_client(timeout=llm_client.client_timeout(180.0))

    kwargs = dict(create_kwargs)
    kwargs['model'] = model
    kwargs.setdefault('max_tokens', GRADE_MAX_TOKENS)
    # Same guard sim_september uses: Opus-class models 400 on `temperature`, so
    # the kwarg is omitted there rather than pinned to 0.
    import sim_september as sim
    if sim._model_accepts_temperature(model):
        kwargs['temperature'] = sim.DEFAULT_GRADER_TEMPERATURE

    response = client.messages.create(**kwargs)
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='resend_grader', model=model)
    except Exception:
        pass

    # Checked BEFORE reading content: past this point the only symptom is a
    # JSONDecodeError somewhere in the middle of a half-written answer, which
    # names neither the cause nor either fix. See GraderResponseTruncatedError.
    if getattr(response, 'stop_reason', None) == 'max_tokens':
        raise GraderResponseTruncatedError(
            f"grader response truncated: hit max_tokens="
            f"{kwargs['max_tokens']} on {model}. The JSON was never "
            f"completed. Raise max_tokens or shrink the batch.")

    text = llm_client.response_text(response).strip()
    if text.startswith('```'):
        parts = text.split('\n')
        end_idx = -1
        for i, ln in enumerate(parts[1:], 1):
            if ln.strip() == '```':
                end_idx = i
                break
        text = '\n'.join(parts[1:end_idx]) if end_idx > 0 else '\n'.join(parts[1:])
    return json.loads(text)


def _resolve_grader_models(model=None):
    """(grader_model, retry_model, fallback_rejected).

    Mirrors run_september_sim's A1 logic rather than importing it (it is inline
    there, closed over the sim's own locals). The rule that matters: the retry
    model must NEVER be the parser's own model family, because a cross-family
    fallback lets the thing being measured grade itself, and because the
    failure the guard was built for was systematic, so it would have produced a
    compromised number quietly for days. A configured
    claude.grader_fallback_model equal to claude.model is REFUSED and named, so
    the run fails loud instead of silently violating independence.
    """
    try:
        from main import load_config
        cfg = (load_config() or {}).get('claude', {}) or {}
    except Exception:
        cfg = {}
    parser_model = cfg.get('model') or DEFAULT_MODEL
    grader_model = model or cfg.get('sim_grader_model') or OPUS_MODEL
    rejected = None
    # An explicit model= argument is as capable of violating A1 as the config
    # fallback is (a caller that passes model=parser_model would otherwise let
    # the parser grade itself with no refusal at all) so it gets the same
    # loud-refuse treatment: fall back to the safe default rather than the
    # config's own fallback, since a caller that got this far already ignored
    # the independence rule once.
    if model and model == parser_model:
        rejected = model
        grader_model = cfg.get('sim_grader_model') or OPUS_MODEL
    fallback = cfg.get('grader_fallback_model')
    if fallback and fallback == parser_model:
        rejected = rejected or fallback
        fallback = None
    return grader_model, (fallback or grader_model), rejected


def _new_grade_prov():
    return {'model_used': None, 'fallback_used': False, 'failures': 0,
            'error': None}


def _grade_with_retry(create_kwargs, label, grade_batch, grader_model,
                      retry_model, prov):
    """One grade batch, retried ONCE on retry_model. (result_or_None, failed).

    Same contract as sim_september._grade_with_fallback: a None result with
    failed=True means the batch is UNMEASURED, and the caller must not treat it
    as an empty (all-clean) grade.
    """
    try:
        res = grade_batch(create_kwargs, grader_model) or {}
        if prov['model_used'] is None:
            prov['model_used'] = grader_model
        return res, False
    except Exception as primary_e:
        print(f"[resend-grade] {label} failed on {grader_model}: {primary_e}")
        if prov['error'] is None:
            prov['error'] = f"{type(primary_e).__name__}: {primary_e}"[:300]
        try:
            res = grade_batch(create_kwargs, retry_model) or {}
            prov['fallback_used'] = True
            if prov['model_used'] is None:
                prov['model_used'] = retry_model
            return res, False
        except Exception as retry_e:
            print(f"[resend-grade] {label} retry ALSO failed on "
                  f"{retry_model}: {retry_e}")
            prov['failures'] += 1
            return None, True


# Headline metrics blanked when grading failed. Same list run_september_sim
# blanks, for the same reason: an unmeasured run must never present a number a
# reader would quote.
_BLANKED_ON_FAILURE = ('hit_rate_v2', 'precision', 'hit_rate_v2_per_email',
                       'tray_rate', 'hit_rate')


def _blank_unmeasured(summary):
    for m in _BLANKED_ON_FAILURE:
        if m in summary:
            summary[m] = None
    return summary


def _grader_meta(grader_model, retry_model, rejected, prov, status):
    return {
        'grader_model': grader_model,
        'grader_model_used': prov['model_used'],
        'grader_retry_model': retry_model,
        'grader_fallback_used': prov['fallback_used'],
        'grader_fallback_rejected': rejected,
        'grading_status': status,
        'grade_batch_failures': prov['failures'],
        'grader_error': prov['error'],
    }


def _blocks_in_precision_scope(blocks, end_date):
    """(in_scope, out_of_scope_count) for the precision pass.

    PRECISION IS ONLY HONEST WHERE THE EVIDENCE CAN EXIST. The delivered corpus
    runs to end + DIGEST_LAG_DAYS, on purpose, because recall needs those
    trailing digests to find a late-window item (see _digest_rows_in_window).
    The source corpus does NOT: it stops at `end_date`. So a digest sent on or
    after `end_date` is built partly from mail this pass was never given, and
    grading it charges the product for our own window boundary. On a 7-day
    window that is roughly a third of the blocks.

    They are EXCLUDED rather than widened-into. Widening the source corpus to
    cover the lag would mean fetching more Gmail, which the demand side was not
    built to do, and would push the same edge two days later instead of
    removing it.

    A block with no sent_at is KEPT: we cannot prove it is out of scope, and
    dropping evidence on a guess is the wrong direction for an instrument whose
    job is to find failures.

    The window's FIRST day has the mirror problem in a milder form and is NOT
    filtered; _leading_edge_blocks counts it for the caveat instead.
    """
    blocks = list(blocks or [])
    if not end_date:
        return blocks, 0
    in_scope = []
    out_of_scope = 0
    for b in blocks:
        sent = str(b.get('sent_at') or '')[:10]
        if sent and sent >= str(end_date)[:10]:
            out_of_scope += 1
            continue
        in_scope.append(b)
    return in_scope, out_of_scope


def _leading_edge_blocks(blocks, start_date):
    """How many graded blocks were sent on the window's FIRST day, each of
    which was built partly from mail predating the corpus. Reported as a
    caveat, never filtered: see _precision_window_block for why."""
    if not start_date:
        return 0
    day = str(start_date)[:10]
    return sum(1 for b in (blocks or [])
               if str(b.get('sent_at') or '')[:10] == day)


def _source_emails_of(demand_corpus):
    """Tolerant accessor: callers hand us either build_demand_corpus's dict or
    the narrowed list screen_source_emails returned from it."""
    if isinstance(demand_corpus, dict):
        return list(demand_corpus.get('source_emails') or [])
    return list(demand_corpus or [])


def _window_of(corpus, fallback=None):
    if isinstance(corpus, dict):
        w = corpus.get('window') or {}
        if w.get('start') and w.get('end_exclusive'):
            return w
    return fallback or {}


# Recall-named fields in sim._aggregate's output. The precision pass reuses
# that function (one copy of the scoring math, deliberately), so its summary
# comes back carrying every one of these with SHOWN-item semantics rather than
# owed-item semantics, and UNVERIFIABLE_PRE_WINDOW is not in
# sim._CLASS_TO_OUTCOME, so an unverifiable item's slot silently scores 'miss'
# in that leftover math. Nothing reads them today. What makes that unsafe is
# weekly_number.pool, which sums exactly these names across account rows: one
# wiring mistake and precision-pass noise is inside the pooled RECALL number,
# quietly. Blanked to None, which pool coerces to 0, so a precision row
# accidentally pooled contributes nothing rather than garbage.
#
# item_hits is NOT here on purpose: it is precision's own numerator
# (item_hits / surfaced_items, both in sim._aggregate and in pool), so blanking
# it would break the very number this pass exists to produce. See the headline
# note in grade_resend_window for which pass it must be read from.
_RECALL_ONLY_FIELDS = (
    'hit_rate_v2', 'hit_rate_v2_per_email', 'hit_rate', 'tray_rate',
    'tray_rate_exceeded', 'should_have_ideal_items', 'should_have_per_email',
    'window_hits', 'window_trayed', 'trayed_items', 'misses',
    'true_negatives', 'correct',
)


def _blank_recall_fields(summary):
    """Blank every recall-named field in a PRECISION summary. See
    _RECALL_ONLY_FIELDS for why this is a safety property and not tidiness."""
    for m in _RECALL_ONLY_FIELDS:
        if m in summary:
            summary[m] = None
    summary['pass'] = 'precision'
    return summary


# Prefix stamped on a finding this module rewrote, so a reader of the raw
# findings can tell a grader verdict from ours.
_DOWNGRADE_PREFIX = 'DOWNGRADED (incomplete evidence): '


def _downgrade_unsupportable_extras(graded_blocks, corpus_omitted,
                                    screened_out_count):
    """Rewrite EXTRA_ITEM to UNVERIFIABLE_PRE_WINDOW when OUR OWN evidence was
    incomplete for this window. Returns how many were rewritten.

    The A-7 direction (doubt resolves to UNVERIFIABLE, never to EXTRA_ITEM) was
    prompt-only, and the two ways the evidence goes missing are both invisible
    to the grader reading that prompt:

      corpus_omitted > 0     _source_corpus_text dropped emails to fit the
                             single-request budget. The supporting email may be
                             one of them.
      screened_out_count > 0 the cheap screen removed candidate source mail
                             before this pass ever ran. Same hole, earlier.

    In either state an EXTRA_ITEM is a claim we cannot support: "no source
    email backs this" is only meaningful when the grader was shown the source
    emails. Left alone it flows straight into precision's numerator-denominator
    and into the headline, charged to the product, with no trace of whose fault
    the missing evidence was. So it is rewritten HERE, deterministically, on
    the findings themselves, rather than by asking the prompt more firmly.

    The rewrite is one-directional and conservative: EXTRA_ITEM becomes
    UNVERIFIABLE_PRE_WINDOW, which is counted separately and lands in neither
    side of precision. Nothing ever moves the other way, and a clean run
    (nothing omitted, nothing screened out) rewrites nothing.
    """
    if not (corpus_omitted or screened_out_count):
        return 0
    reasons = []
    if corpus_omitted:
        reasons.append(f'{corpus_omitted} source email(s) did not fit the '
                       'precision corpus')
    if screened_out_count:
        reasons.append(f'{screened_out_count} source email(s) were removed by '
                       'the screen before this pass')
    why = _DOWNGRADE_PREFIX + '; '.join(reasons) + '. Original detail: '

    n = 0
    for gb in (graded_blocks or []):
        for f in (gb.get('findings') or []):
            if f.get('class') != 'EXTRA_ITEM':
                continue
            f['class'] = UNVERIFIABLE_CLASS
            f['detail'] = why + str(f.get('detail') or '')
            n += 1
    return n


_A1_REFUSAL_ERROR = ('ConfigError: grader_fallback_model == parser model '
                     '({rejected}) violates A1 grader independence; refused')


def _refuse_for_independence(pass_name, grader_model, retry_model, rejected,
                             extra):
    """The A1 refusal, taken BEFORE a single model call is made.

    The refusal itself is not new: both passes already failed the run and
    blanked every headline when the configured grader fallback is the parser's
    own model. What was new-money-for-nothing is WHEN. The check sat after the
    whole batch loop, so a refused run spent the entire Opus grading budget
    against a corpus and then threw the answer away, per account, every time.
    Refusing here costs nothing and reads identically downstream: same
    grading_status, same blanked summary, same grader_fallback_rejected.
    """
    import sim_september as sim

    prov = _new_grade_prov()
    prov['error'] = _A1_REFUSAL_ERROR.format(rejected=rejected)[:300]
    summary = _blank_unmeasured(sim._aggregate([], []))
    # Same summary SHAPE the graded path returns, so Stage 3 reads a refused
    # run with the same code that reads a good one.
    if pass_name == 'precision':
        _blank_recall_fields(summary)
        summary['recall_note'] = ('not measured on the precision pass; see the '
                                  'recall pass')
        summary['unverifiable_pre_window'] = 0
        summary['unverifiable_examples'] = []
        summary['extra_items_downgraded'] = 0
        summary['blocks_missing_grader_row'] = 0
        summary['shown_items_missing_findings'] = 0
    else:
        summary['graded_bodies_truncated'] = 0
        summary['emails_missing_grader_row'] = 0
        summary['precision_note'] = ('not measured on the recall pass; see the '
                                     'precision pass')
    summary['grading_status'] = 'failed'
    out = {
        'pass': pass_name,
        'summary': summary,
        'grading_status': 'failed',
        'grader': _grader_meta(grader_model, retry_model, rejected, prov,
                               'failed'),
        'batches': 0,
        'batches_failed': 0,
    }
    out.update(extra)
    return out


# --- pass 1: recall --------------------------------------------------------

def grade_recall(demand_corpus, delivered_corpus, grade_batch=None, model=None,
                 roster=None):
    """Did the items the family's REAL mail owed them reach their REAL digest?

    One batch of source emails per model call, graded against the whole
    delivered corpus (shared, cached prefix) plus the HIDDEN ITEMS list, so
    tray-vs-missed is decided against the item tables and never against the
    digest prose.

    demand_corpus  build_demand_corpus's dict, or the narrowed source-email
                   list screen_source_emails produced from it.
    delivered_corpus  build_delivered_corpus's dict.
    grade_batch(create_kwargs, model) -> parsed JSON dict. Defaults to
                   _default_resend_grade_batch; injected in tests so nothing
                   here calls Anthropic.
    roster         rendered roster string, or a list of child dicts.

    Returns:
      pass, graded_emails (sim_september's graded_emails shape, so the scoring
      math applies unchanged), summary (sim_september._aggregate over those),
      grading_status, grader, emails_submitted / emails_graded, batches /
      batches_failed, prompt_cache.

    A batch that fails twice is UNMEASURED: its emails are skipped rather than
    synthesized as empty grades, grading_status goes to 'failed' and every
    headline metric in the summary is blanked. An empty grade reads as all
    clean and would flatter the aggregate, which is the one thing a
    measurement instrument may never do.
    """
    import sim_september as sim

    source_emails = _source_emails_of(demand_corpus)
    window = _window_of(demand_corpus, _window_of(delivered_corpus))
    start_date = window.get('start') or ''
    end_date = window.get('end_exclusive') or ''

    grader_model, retry_model, rejected = _resolve_grader_models(model)
    if rejected:
        return _refuse_for_independence(
            'recall', grader_model, retry_model, rejected, {
                'graded_emails': [],
                'emails_submitted': len(source_emails),
                'emails_graded': 0,
                'emails_missing_grader_row': 0,
                'window': {'start': start_date, 'end_exclusive': end_date,
                           'lag_days': DIGEST_LAG_DAYS},
                'prompt_cache': {'cached_blocks': 0,
                                 'breakpoint': 'no call made (A1 refusal)'},
            })
    grade = grade_batch or _default_resend_grade_batch
    prov = _new_grade_prov()

    context_parts = [p for p in (_roster_block(roster),
                                 _lag_block(start_date, end_date)) if p]
    system_blocks = [
        {'type': 'text', 'text': _RESEND_RECALL_SYSTEM},
        {'type': 'text', 'text': "\n\n".join(context_parts)},
        # THE CACHE BREAKPOINT. Last shared block, so the whole prefix above it
        # caches too. See _default_resend_grade_batch for expected behavior.
        {'type': 'text',
         'text': (_delivered_corpus_text(delivered_corpus) + "\n\n"
                  + _hidden_items_text(delivered_corpus)),
         'cache_control': {'type': 'ephemeral'}},
    ]

    graded_emails = []
    batches = 0
    batches_failed = 0
    emails_missing_grader_row = 0
    for i in range(0, len(source_emails), sim.GRADE_BATCH_SIZE):
        chunk = source_emails[i:i + sim.GRADE_BATCH_SIZE]
        entries = []
        lines = []
        for j, em in enumerate(chunk, 1):
            body, truncated = _grader_body_text(em)
            iso = _email_date_iso(em)
            entries.append({
                'id': em.get('id'),
                'subject': em.get('subject'),
                'sender': em.get('sender'),
                'date': iso,
                'truncated': truncated,
                'body_chars_raw': len(em.get('body') or ''),
                'body_chars_graded': len(body),
            })
            body_label = 'Body'
            if truncated:
                body_label = ('Body (TRUNCATED: the middle of this email was '
                              'cut; you are seeing exactly this text — see the '
                              'TRUNCATED BODY rule)')
            lines.append(
                f"=== SOURCE EMAIL {j} ===\n"
                f"Date: {iso or (em.get('date') or 'unknown')}\n"
                f"Arrived in the trailing lag window: "
                f"{_lag_tail_flag(iso, start_date, end_date)}\n"
                f"Sender: {em.get('sender') or ''}\n"
                f"Subject: {em.get('subject') or ''}\n"
                f"{body_label}:\n{body}\n")

        create_kwargs = {
            'system': system_blocks,
            'messages': [{'role': 'user', 'content': "\n".join(lines)}],
        }
        batches += 1
        result, failed = _grade_with_retry(
            create_kwargs, f"recall batch {i // sim.GRADE_BATCH_SIZE}",
            grade, grader_model, retry_model, prov)
        if failed:
            batches_failed += 1
            continue

        by_index = {}
        for row in (result.get('emails') or []):
            try:
                by_index[int(row.get('email_index'))] = row
            except (TypeError, ValueError):
                continue
        for j, entry in enumerate(entries, 1):
            row = by_index.get(j)
            if row is None:
                # The batch SUCCEEDED but the grader skipped this email's row.
                # It still enters graded_emails with empty ideal lists and no
                # findings, which contributes nothing in either
                # direction, correct but until now indistinguishable from an email the
                # grader read and found genuinely empty. Counted so an
                # under-answering grader is visible instead of merely quiet.
                emails_missing_grader_row += 1
                row = {}
            graded_emails.append(dict(
                entry,
                ideal_events=row.get('ideal_events') or [],
                ideal_tasks=row.get('ideal_tasks') or [],
                findings=row.get('findings') or [],
            ))

    summary = sim._aggregate(graded_emails, [])
    summary['emails_missing_grader_row'] = emails_missing_grader_row
    summary['graded_bodies_truncated'] = sum(
        1 for g in graded_emails if g.get('truncated'))
    # The recall pass never emits EXTRA_ITEM (the prompt forbids it), so the
    # `precision` figure _aggregate computes here is over hits alone and means
    # nothing. Blank it rather than ship a 1.0 nobody measured.
    summary['precision'] = None
    summary['precision_note'] = ('not measured on the recall pass; see the '
                                 'precision pass')

    # A1 rejection is refused before the loop now, so `rejected` is always
    # falsey here; only a genuine batch failure can fail this pass.
    status = 'failed' if prov['failures'] else 'ok'
    if status == 'failed':
        _blank_unmeasured(summary)
    summary['grading_status'] = status

    return {
        'pass': 'recall',
        'graded_emails': graded_emails,
        'summary': summary,
        'grading_status': status,
        'grader': _grader_meta(grader_model, retry_model, rejected, prov,
                               status),
        'emails_submitted': len(source_emails),
        'emails_graded': len(graded_emails),
        'emails_missing_grader_row': emails_missing_grader_row,
        'batches': batches,
        'batches_failed': batches_failed,
        'window': {'start': start_date, 'end_exclusive': end_date,
                   'lag_days': DIGEST_LAG_DAYS},
        'prompt_cache': {
            'cached_blocks': 1,
            'breakpoint': 'last system block (delivered corpus + hidden items)',
        },
    }


# --- pass 2: precision -----------------------------------------------------

def grade_precision(delivered_corpus, demand_corpus, grade_batch=None,
                    model=None, roster=None, screened_out_count=0):
    """Of what the REAL digest showed her, how much was actually right?

    One batch of delivered digest blocks per model call, judged against the
    source-email corpus (shared, cached prefix).

    UNVERIFIABLE_PRE_WINDOW is this pass's own finding class and the reason it
    can be trusted. Our source corpus is one window, already narrowed by the
    screen, so a correct item can have no visible support (a camp that began in
    June, a lesson announced in the spring, mail the screen dropped). Scoring
    those as EXTRA_ITEM would charge the product for holes in our own evidence.
    They are counted and returned separately: never folded into precision as a
    pass, never as a failure.

    roster  the SAME household roster the recall pass gets, and it is not
            optional. The shared rules tell the grader repeatedly that
            roster-supported attribution inference is CORRECT rather than a
            guess ("the email comes from a school exactly ONE child attends").
            Without the roster in front of it, every correctly-inferred
            attribution on a shown item reads as a child the source never
            named, i.e. WRONG_KID, on every account with one school per child.
            That is a systematic harshness, not noise, and it lands on the
            metric this pass exists to produce.

    screened_out_count  how many source emails the cheap screen removed before
            this pass ran. Non-zero means candidate supporting evidence was
            withheld from the grader by us, which mechanically downgrades
            EXTRA_ITEM findings (see _downgrade_unsupportable_extras).

    Returns:
      pass, graded_blocks, summary (sim_september._aggregate over the shown
      items, from which only the PRECISION-side figures are meaningful; every
      recall-named field is blanked, see _blank_recall_fields),
      unverifiable_pre_window / unverifiable_examples, blocks_graded /
      blocks_unreadable / blocks_out_of_scope_trailing_lag,
      extra_items_downgraded, grading_status, grader, batches /
      batches_failed, plus the two under-answer counters
      (blocks_missing_grader_row, shown_items_missing_findings) described at
      the point they are incremented.
    """
    import sim_september as sim

    source_emails = _source_emails_of(demand_corpus)
    window = _window_of(demand_corpus, _window_of(delivered_corpus))
    start_date = window.get('start') or ''
    end_date = window.get('end_exclusive') or ''

    all_blocks = list(delivered_corpus.get('blocks') or [])
    # THE TRAILING-LAG BLOCKS ARE NOT GRADEABLE HERE. See
    # _blocks_in_precision_scope: they are built partly from mail the source
    # corpus deliberately excludes, so grading them charges the product for our
    # own window boundary.
    in_scope, out_of_scope = _blocks_in_precision_scope(all_blocks, end_date)
    leading_edge = _leading_edge_blocks(in_scope, start_date)

    grader_model, retry_model, rejected = _resolve_grader_models(model)
    if rejected:
        return _refuse_for_independence(
            'precision', grader_model, retry_model, rejected, {
                'graded_blocks': [],
                'unverifiable_pre_window': 0,
                'unverifiable_examples': [],
                'extra_items_downgraded': 0,
                'blocks_submitted': len(all_blocks),
                'blocks_graded': 0,
                'blocks_missing_grader_row': 0,
                'shown_items_missing_findings': 0,
                'blocks_unreadable': 0,
                'blocks_out_of_scope_trailing_lag': out_of_scope,
                'blocks_on_leading_edge': leading_edge,
                'source_emails_in_corpus': 0,
                'source_emails_omitted_for_size': 0,
                'window': window,
                'prompt_cache': {'cached_blocks': 0,
                                 'breakpoint': 'no call made (A1 refusal)'},
            })
    grade = grade_batch or _default_resend_grade_batch
    prov = _new_grade_prov()

    corpus_text, corpus_included, corpus_omitted = _source_corpus_text(
        source_emails)
    context_parts = [p for p in (
        _roster_block(roster),
        _precision_window_block(start_date, end_date)) if p]
    system_blocks = [
        {'type': 'text', 'text': _RESEND_PRECISION_SYSTEM},
        {'type': 'text', 'text': "\n\n".join(context_parts)},
        # THE CACHE BREAKPOINT, same placement as the recall pass.
        {'type': 'text', 'text': corpus_text,
         'cache_control': {'type': 'ephemeral'}},
    ]

    # A digest we could not read cannot be graded for precision: we do not know
    # what it showed. Counted, not silently dropped.
    readable = [b for b in in_scope if (b.get('text') or '').strip()]
    unreadable = len(in_scope) - len(readable)

    graded_blocks = []
    batches = 0
    batches_failed = 0
    blocks_missing_grader_row = 0
    shown_items_missing_findings = 0
    for i in range(0, len(readable), PRECISION_GRADE_BATCH_SIZE):
        chunk = readable[i:i + PRECISION_GRADE_BATCH_SIZE]
        lines = []
        for j, b in enumerate(chunk, 1):
            text = (b.get('text') or '').strip()
            if len(text) > DIGEST_BLOCK_CHARS:
                text = text[:DIGEST_BLOCK_CHARS] + "\n... [truncated] ..."
            lines.append(
                f"=== DELIVERED DIGEST {j} ===\n"
                f"Sent: {b.get('sent_at') or 'unknown'}\n"
                f"Subject: {b.get('subject') or ''}\n"
                f"{text}\n")

        create_kwargs = {
            'system': system_blocks,
            'messages': [{'role': 'user', 'content': "\n".join(lines)}],
        }
        batches += 1
        result, failed = _grade_with_retry(
            create_kwargs, f"precision batch {i // PRECISION_GRADE_BATCH_SIZE}",
            grade, grader_model, retry_model, prov)
        if failed:
            batches_failed += 1
            continue

        by_index = {}
        for row in (result.get('digests') or []):
            try:
                by_index[int(row.get('digest_index'))] = row
            except (TypeError, ValueError):
                continue
        for j, b in enumerate(chunk, 1):
            row = by_index.get(j)
            if row is None:
                # The batch SUCCEEDED but the grader skipped this digest's row.
                # It still enters graded_blocks with no shown items and no
                # findings, which contributes nothing in either direction,
                # correct but until now indistinguishable from a digest the
                # grader read and found genuinely empty. Whatever that digest
                # actually showed her never reaches precision's denominator at
                # all. Counted so an under-answering grader is visible instead
                # of merely quiet.
                blocks_missing_grader_row += 1
                row = {}
            shown = list(row.get('shown_items') or [])
            findings = list(row.get('findings') or [])
            # THE SECOND WAY THIS PASS GETS UNDER-ANSWERED, and the one that
            # moves the number in the flattering direction. The grader
            # enumerated N shown items for this digest and judged only M of
            # them; _aggregate walks findings, not shown_items, so the N-M it
            # never judged are not OK, not WRONG_*, not EXTRA_ITEM and not
            # UNVERIFIABLE_PRE_WINDOW. They leave the precision denominator
            # while item_hits stays put, i.e. the score goes UP because the
            # grader answered less. Measured against the grader's RAW answer:
            # _downgrade_unsupportable_extras below rewrites findings that
            # exist and has nothing to say about findings never returned.
            # Not counted for a missing row (that is the counter above's job,
            # and the same items must not be charged to both).
            if by_index.get(j) is not None:
                shown_items_missing_findings += max(0, len(shown)
                                                    - len(findings))
            graded_blocks.append({
                'digest_history_id': b.get('digest_history_id'),
                'sent_at': b.get('sent_at'),
                'source': b.get('source'),
                'shown_items': shown,
                'findings': findings,
            })

    # A-7 WITH A MECHANISM, not a paragraph of prompt. If our own evidence was
    # incomplete for this window, an EXTRA_ITEM cannot be trusted, and this
    # rewrites it BEFORE anything counts it.
    downgraded = _downgrade_unsupportable_extras(
        graded_blocks, corpus_omitted, screened_out_count)

    # Map the precision rows onto sim_september's graded_emails shape so
    # _aggregate scores them, rather than growing a second copy of the
    # precision formula here. Shown items play the part of ideal items: events
    # and tasks split on `kind` purely so the counts read naturally.
    #
    # ONLY the precision-side figures out of this summary mean anything.
    # _aggregate's recall math pairs ideal items with findings positionally and
    # UNVERIFIABLE_PRE_WINDOW is not in its outcome map, so hit_rate_v2 and
    # friends would be pairing against gaps. They are blanked below.
    precision_rows = []
    unverifiable = 0
    unverifiable_examples = []
    for gb in graded_blocks:
        evs, tasks = [], []
        for it in gb['shown_items']:
            row = {'title': it.get('title'), 'date': it.get('date'),
                   'kid': it.get('kid'),
                   'task': it.get('title'), 'deadline': it.get('date')}
            if str(it.get('kind') or '').lower() == 'task':
                tasks.append(row)
            else:
                evs.append(row)
        for f in gb['findings']:
            if f.get('class') == UNVERIFIABLE_CLASS:
                unverifiable += 1
                if len(unverifiable_examples) < 10:
                    unverifiable_examples.append({
                        'digest_history_id': gb['digest_history_id'],
                        'sent_at': gb['sent_at'],
                        'detail': f.get('detail'),
                    })
        precision_rows.append({
            'id': gb['digest_history_id'],
            'subject': gb['sent_at'],
            'ideal_events': evs,
            'ideal_tasks': tasks,
            'findings': gb['findings'],
        })

    summary = _blank_recall_fields(sim._aggregate(precision_rows, []))
    summary['recall_note'] = ('not measured on the precision pass; see the '
                              'recall pass')
    summary['unverifiable_pre_window'] = unverifiable
    summary['unverifiable_examples'] = unverifiable_examples
    summary['extra_items_downgraded'] = downgraded
    summary['blocks_missing_grader_row'] = blocks_missing_grader_row
    summary['shown_items_missing_findings'] = shown_items_missing_findings

    # A1 rejection is refused before any call now, so only a genuine batch
    # failure can fail this pass.
    status = 'failed' if prov['failures'] else 'ok'
    if status == 'failed':
        _blank_unmeasured(summary)
    summary['grading_status'] = status

    return {
        'pass': 'precision',
        'graded_blocks': graded_blocks,
        'summary': summary,
        'grading_status': status,
        'grader': _grader_meta(grader_model, retry_model, rejected, prov,
                               status),
        'unverifiable_pre_window': unverifiable,
        'unverifiable_examples': unverifiable_examples,
        'extra_items_downgraded': downgraded,
        'blocks_submitted': len(all_blocks),
        'blocks_graded': len(graded_blocks),
        'blocks_missing_grader_row': blocks_missing_grader_row,
        'shown_items_missing_findings': shown_items_missing_findings,
        'blocks_unreadable': unreadable,
        'blocks_out_of_scope_trailing_lag': out_of_scope,
        'blocks_on_leading_edge': leading_edge,
        'source_emails_in_corpus': corpus_included,
        'source_emails_omitted_for_size': corpus_omitted,
        'batches': batches,
        'batches_failed': batches_failed,
        'window': window,
        'prompt_cache': {
            'cached_blocks': 1,
            'breakpoint': 'last system block (source email corpus)',
        },
    }


def _state_safety(demand_corpus):
    """{'state_untouched': True|False|None, ...} for the whole run.

    THE ASSERTION MUST BE COMPUTED, NOT LEFT TO THE CALLER. This was originally
    documented as the caller's job, on the model of weekly_number.run_account
    doing it for the sim. The failure that invites: a caller mirroring how it
    reads the sim's output checks `result['safety']['state_untouched'] is
    False`, a MISSING key evaluates to None, None is not False, and the
    read-only guarantee is asserted in the report while never once being
    checked. So this key always exists and is always a real answer.

    The before-digest is taken by build_demand_corpus at its own start (before
    a single Gmail call), which is the earliest point in the run that has a
    real DB path; the after-digest is taken here, after both grading passes.
    Nothing in between writes to the real DB by design, so a difference is
    exactly the contract violation the check exists to catch. Same
    per-table (count, max rowid) digest the sim uses, imported rather than
    re-derived.

    None is an honest answer and is used whenever we cannot compute one: the
    caller handed us a bare email list, or an older demand corpus with no
    before-digest, or the read failed. It always ships with a reason.
    """
    import sim_september as sim

    safety = {}
    if isinstance(demand_corpus, dict):
        safety = dict(demand_corpus.get('safety') or {})
    before = safety.get('state_digest_before')
    db_path = safety.get('real_db_path')
    if not before or not db_path:
        return dict(safety, state_untouched=None,
                    reason=('no before-state digest in the demand corpus; '
                            'the read-only guarantee is UNVERIFIED for this '
                            'run'))
    after = sim._state_tables_digest(db_path)
    if not after:
        return dict(safety, state_untouched=None,
                    reason='could not read the real DB state tables afterward')
    untouched = (before == after)
    out = dict(safety, state_untouched=untouched)
    if not untouched:
        out['state_diff'] = {
            t: {'before': before.get(t), 'after': after.get(t)}
            for t in set(before) | set(after)
            if before.get(t) != after.get(t)
        }
    return out


# --- the whole window ------------------------------------------------------

def grade_resend_window(demand_corpus, delivered_corpus, screen_result=None,
                        leakage_audit=None, grade_batch=None, model=None,
                        roster=None):
    """Both passes over one account-window, plus the caveats that travel with
    them. The entry point Stage 3 calls.

    screen_result   the (plausible, screened_out, screen_failures) tuple from
                    screen_source_emails. When given, BOTH passes work off
                    `plausible` only (that is the point of the screen) and the
                    screen's own failures ride out in the result. Omit it and
                    the whole demand corpus is graded. Note what narrowing the
                    PRECISION side means: a shown item whose supporting email
                    the screen dropped has no visible support, which is exactly
                    the case the UNVERIFIABLE_PRE_WINDOW rule exists to absorb
                    rather than charge as an EXTRA_ITEM.
    leakage_audit   audit_screen_leakage's dict. Carried through UNTOUCHED and
                    kept under its own key. It measures a hole in OUR
                    INSTRUMENT, not a customer-visible failure, and must never
                    be summed with anything on the product's scoreboard.

    Every field below is named for what it is, because Stage 3 assembles the
    report off this dict and should not have to guess:

      recall / precision        the two pass dicts, whole
      headline.recall_hit_rate_v2      window-level recall (tray at half
                                       credit), or None when unmeasured
      headline.precision               share of SHOWN items that were right
      headline.should_have_ideal_items recall's denominator, window-unique
      headline.item_hits               precision's NUMERATOR, and it comes from
                                       the PRECISION pass. It must never be
                                       read off the recall summary: the recall
                                       prompt forbids EXTRA_ITEM, so recall's
                                       item_hits over recall's surfaced_items
                                       is 1.0 by construction. pool() recomputes
                                       pooled precision as
                                       item_hits / surfaced_items from these
                                       row-level fields, so sourcing this from
                                       the wrong pass publishes a perfect
                                       precision nobody measured
      headline.unverifiable_pre_window items precision could neither confirm
                                       nor condemn. NOT a pass, NOT a failure
      grading_status            'ok' only if BOTH passes graded cleanly
      safety.state_untouched    True when the real DB's state tables are
                                byte-for-byte where they were before the demand
                                fetch; None (with a reason) when we could not
                                compute it. NEVER absent, because a caller
                                checking `is False` reads a missing key as a
                                pass
      degraded                  a digest in the window could not be read at all
      conservation_issues       from build_delivered_corpus, untouched
      screen                    what the cheap screen kept, dropped and failed
      caveats                   plain-language reasons this number is a floor
                                or is unquotable, assembled here so a reader
                                cannot skim past them
    """
    plausible = None
    screened_out = []
    screen_failures = []
    if screen_result is not None:
        try:
            plausible, screened_out, screen_failures = screen_result
        except (TypeError, ValueError):
            plausible = None

    recall_input = demand_corpus
    if plausible is not None:
        recall_input = dict(demand_corpus) if isinstance(demand_corpus, dict) \
            else {'source_emails': list(plausible)}
        recall_input['source_emails'] = list(plausible)

    recall = grade_recall(recall_input, delivered_corpus,
                          grade_batch=grade_batch, model=model, roster=roster)
    # THE SAME ROSTER GOES TO BOTH PASSES. The shared rules tell the grader that
    # roster-supported attribution is correct inference rather than a guess, so
    # a precision pass without the roster marks every correctly-inferred kid
    # WRONG_KID. screened_out_count rides along because a screen that removed
    # candidate evidence is what makes an EXTRA_ITEM unsupportable.
    precision = grade_precision(delivered_corpus, recall_input,
                                grade_batch=grade_batch, model=model,
                                roster=roster,
                                screened_out_count=len(screened_out or []))

    r_sum = recall.get('summary') or {}
    p_sum = precision.get('summary') or {}
    status = ('failed'
              if 'failed' in (recall.get('grading_status'),
                              precision.get('grading_status'))
              else 'ok')

    caveats = []
    if status == 'failed':
        caveats.append('A grade batch failed after its retry. The headline '
                       'numbers are blanked; this window is UNMEASURED, not '
                       'clean.')
    if delivered_corpus.get('degraded'):
        caveats.append('At least one digest in the window could not be read '
                       'from Resend or from the stored copy. Recall over this '
                       'window is a floor: an item may have been in a digest '
                       'we could not open.')
    if delivered_corpus.get('truncated'):
        caveats.append('The digest read was capped, so only the oldest part of '
                       'the window was examined.')
    if isinstance(demand_corpus, dict) and demand_corpus.get('window_truncated'):
        caveats.append('The source-email fetch hit its cap, so this covers the '
                       'oldest slice of the window, not the whole of it.')
    if screen_failures:
        caveats.append(f'{len(screen_failures)} screen batch(es) failed; their '
                       'emails were kept and graded, so nothing was lost, but '
                       'the screen did not actually rule on them.')
    if precision.get('source_emails_omitted_for_size'):
        caveats.append(
            f"{precision['source_emails_omitted_for_size']} source email(s) did "
            'not fit in the precision corpus, so some shown items had less '
            'evidence available than exists. Those land in '
            'UNVERIFIABLE_PRE_WINDOW, never in EXTRA_ITEM.')
    if precision.get('extra_items_downgraded'):
        caveats.append(
            f"{precision['extra_items_downgraded']} item(s) the grader called "
            'EXTRA_ITEM were reclassified as unverifiable, because evidence '
            'that could have supported them was withheld by our own screen or '
            'corpus budget. Precision here is a CEILING on the error count, '
            'not a count.')
    if precision.get('unverifiable_pre_window'):
        caveats.append(
            f"{precision['unverifiable_pre_window']} shown item(s) could not be "
            'traced to a source email in this window and are reported '
            'separately, as neither correct nor incorrect.')
    if precision.get('blocks_out_of_scope_trailing_lag'):
        caveats.append(
            f"{precision['blocks_out_of_scope_trailing_lag']} digest(s) sent in "
            'the trailing lag were read for RECALL but not graded for '
            'PRECISION: they are built partly from mail dated after the source '
            'window, which this corpus does not contain, so precision covers a '
            'shorter span than recall does.')
    if precision.get('blocks_on_leading_edge'):
        caveats.append(
            'The digest(s) sent on the window\'s first day were graded for '
            'precision even though they draw partly on mail predating the '
            'corpus. That is a known residual limitation, one day per window; '
            'such items land in UNVERIFIABLE_PRE_WINDOW rather than '
            'EXTRA_ITEM.')
    if (leakage_audit or {}).get('ran') and \
            (leakage_audit or {}).get('estimated_dropped_emails_with_items'):
        caveats.append(
            'The screen dropped mail that a full read says carried real items. '
            'That is a hole in this instrument, not a product failure, and it '
            'means recall here is over-stated by an unknown amount.')

    return {
        'basis': 'delivered_digest_vs_real_mail',
        'window': recall.get('window'),
        'grading_status': status,
        'headline': {
            'recall_hit_rate_v2': r_sum.get('hit_rate_v2'),
            'should_have_ideal_items': r_sum.get('should_have_ideal_items'),
            'window_hits': r_sum.get('window_hits'),
            'window_trayed': r_sum.get('window_trayed'),
            'tray_rate': r_sum.get('tray_rate'),
            'tray_rate_exceeded': r_sum.get('tray_rate_exceeded'),
            'precision': p_sum.get('precision'),
            'surfaced_items': p_sum.get('surfaced_items'),
            # PRECISION'S numerator, from the PRECISION summary, and the pass
            # it comes from is the whole point. pool() recomputes pooled
            # precision as item_hits / surfaced_items, and the recall pass
            # forbids EXTRA_ITEM by design, so recall's own item_hits over its
            # surfaced_items is 1.0 by construction. Taking it from there
            # publishes a perfect precision that was never measured.
            'item_hits': p_sum.get('item_hits'),
            'extra_items': p_sum.get('extra_items'),
            'unverifiable_pre_window': precision.get('unverifiable_pre_window'),
            'wrong_date_count': r_sum.get('wrong_date_count'),
            'unplaceable_items': r_sum.get('unplaceable_items'),
        },
        'safety': _state_safety(demand_corpus),
        'recall': recall,
        'precision': precision,
        'screen': {
            'applied': screen_result is not None,
            'graded': recall.get('emails_submitted'),
            'screened_out': len(screened_out or []),
            'screen_failures': list(screen_failures or []),
        },
        # Untouched passthrough. audit_kind='screen_leakage' on this dict is
        # what keeps it from being read as the product's capture audit.
        'screen_leakage_audit': leakage_audit,
        'degraded': bool(delivered_corpus.get('degraded')),
        'degraded_digests': list(delivered_corpus.get('degraded_digests') or []),
        'conservation_issues': list(
            delivered_corpus.get('conservation_issues') or []),
        'digests_examined': delivered_corpus.get('digests_examined'),
        'digests_resend_ok': delivered_corpus.get('digests_resend_ok'),
        'digests_fallback_used': delivered_corpus.get('digests_fallback_used'),
        'caveats': caveats,
        'generated_at': datetime.now(timezone.utc).isoformat(),
    }
