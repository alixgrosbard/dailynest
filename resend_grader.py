"""Real-digest grader, DELIVERED SIDE.

WHY THIS EXISTS. Every accuracy number we have ever published grades a
RE-SIMULATION: old mail replayed through today's pipeline (sim_september,
census_grader). That is circular by construction. A bug that silently drops an
item drops it again on the replay, the ideal set is built from the same
pipeline's own reading of the mail, and the grader never notices. The only
non-circular reading is the digest a parent ACTUALLY RECEIVED.

We can get it. Every digest_history row carries resend_message_id (captured at
send time, digest_sender.py's log_digest call), and Resend's API returns the
exact delivered HTML for that id. This module assembles that delivered corpus.
It is the DELIVERED half of the grader only: the demand half (what SHOULD have
been in there, fetched from Gmail) is added separately, see the marker at the
bottom of this file.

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
import re
from datetime import datetime, timedelta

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
             "AND hidden_at IS NOT NULL AND hidden_at >= ? AND hidden_at < ?"),
            ('action',
             "SELECT task, deadline, child_name, hidden_reason, hidden_at "
             "FROM action_items WHERE user_id = ? "
             "AND hidden_at IS NOT NULL AND hidden_at >= ? AND hidden_at < ?"),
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
