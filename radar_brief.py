"""Radar brief — Stage 4 (Brief) of the Radar rebuild (Task R2, fast route).

A PURE projection renderer: radar items in -> branded HTML email out. This is
the "new digest" half of the founder's morning side-by-side comparison, so it
must look like a real DailyNest email (brand shell per static/brand/BRAND.md),
not a debug dump.

Design rules (spec: docs/superpowers/specs/2026-06-10-radar-architecture-design.md,
plan: docs/superpowers/plans/2026-06-10-radar-rebuild.md Task R2):
  * Sections in order: Today / Tomorrow / Rest of this week / Coming up /
    On your plate / Hidden one-liner. Empty sections are omitted entirely.
  * ONE row renderer for every kind (dated / deadline / dateless) — the
    event-row vs action-row divergence is structurally impossible here.
  * Facets render as nested, indented, blue-tinted sub-lines under the title.
  * Only status='active' items render as rows. status='hidden' items are
    counted into the one-line Hidden note and never rendered. dismissed/done
    never appear anywhere.
  * dated/deadline items with a malformed or missing date land in
    On your plate (label WHENEVER) — an unfinished to-do is never silently
    dropped. Deadline items whose date has passed land in On your plate with
    an OVERDUE label. Past DATED events are history (not unfinished to-dos)
    and are intentionally absent — UNLESS they carry an end_date that is
    today-or-future (in-progress camp week): those stay visible in Today
    with a THROUGH {Mon D} eyebrow.
  * "See email" link: an item carrying `_source_gmail_id` (injected by the
    orchestrator, not stored) renders the same signed See-email affordance
    production uses (digest_sender.signed_email_url), secondary-tier styling.
    Requires `user_id` to be passed to build_brief; absent either, no link.
  * Byte cap: if the HTML exceeds 70,000 bytes, trim from the END of
    Coming up (furthest dates first, signpost "+N more further out") but
    NEVER below the protected nearest-8; if still over, trim On-your-plate
    overflow. Today / Tomorrow / Rest of this week are never trimmed.
  * On your plate is hard-capped at 12 rows (deadline-carrying first by
    nearest deadline, then dateless by recency) with a "+N more on your
    plate" signpost — capped rows stay active and rotate in as others
    complete; nothing is lost.
  * Change-surfacing (supersession, 2026-06-13): an item whose change_log
    carries a recent entry renders a CHANGE FLAG ("Updated, moved from Jun 14"
    for a date move, "New detail" for a changed logistic) as a bold blue
    badge under the eyebrow, because changes are high-signal and the parent
    must NOTICE. A date move ALSO re-buckets the item to its new day (the
    resolver already updated the item's date), so the row appears where the
    event now is, flagged. This is the new-engine ENTITY-MODEL answer to "a
    later email changed an existing item"; it is NOT a patch for the OLD
    parser's rescan-drift-dedup gap (date-keyed dedup making drifted DUPLICATE
    rows), which lives in a different engine and is intentionally untouched.
    The change trail is append-only (history preserved, never overwritten).
  * v1 is READ-ONLY: no Edit/Dismiss/Calendar affordances.
  * Per-day unique subject ("NEW · Wednesday preview · Jun 11") — Gmail
    threads by subject, a constant subject is forbidden.
  * ABSOLUTELY no em-dashes in output (house rule; regression-tested).

Pure: no Flask, no DB, no network, no clock — the caller passes `today`.
Deterministic: same input -> same output.
"""

from __future__ import annotations

import html as _htmlmod
import re
from datetime import date, datetime, timedelta

# Pure title-quality helpers shared with production render (digest_sender
# 6b8d01c shipped the same pass on 2026-06-11) — reused, never forked.
from logistics_grouping import (
    _CAMP_WORD_RE,
    _GENERIC_EVENT_AT,
    RSVP_NAG_TEXT,
    camp_display_name,
    camp_name_tokens,
    classify_same_source_bucket,
    generic_title_location,
    promoted_party_title,
    rsvp_promoted_party_title,
)
from title_utils import truncate_at_word

BYTE_CAP = 70000
DESC_LIMIT = 140
# Facet brevity (founder feedback 2026-06-12: "Contexts are too long").
# Detail/facet sub-lines truncate at a word boundary and at most
# FACET_LINES_MAX of them render per row; the rest collapse into a plain
# '+N more details' line (plain text only — the row carries its own
# See-email link, so no second affordance).
FACET_CHAR_LIMIT = 110
FACET_LINES_MAX = 3
# Budget rebalance (R4 fix 3, 2026-06-11). The June-11 preview trimmed EVERY
# Coming-up row ('+59 more further out') while ~30 WHENEVER camp-boilerplate
# rows ran unbounded in On your plate. Floors and caps:
COMING_UP_PROTECTED_MIN = 8    # nearest Coming-up rows that always render
PLATE_CAP = 12                 # On-your-plate hard display cap (signposted)
# Display horizon (2026-06-17): dated/deadline items more than this many days
# out do not render — they're real but too far away to belong in a daily
# glance. Matches the live digest (get_week_ahead_events / get_open_action_items
# both cap at today+61d), which is why a clean June digest never shows
# September fall-registration rows. Items stay ACTIVE in the store; the horizon
# is presentation-only, so a later run surfaces them as their date approaches.
DISPLAY_HORIZON_DAYS = 60
LATER_CAP = 6                  # named rows on the muted "Later" shelf (rest -> +N)

# Change-surfacing lookback (supersession, 2026-06-13). An item whose
# change_log carries an entry dated within CHANGE_FLAG_LOOKBACK_DAYS of `today`
# renders a CHANGE FLAG (a date move re-buckets to the new day AND flags; a new
# detail flags in place). High-signal, so the flag is prominent; bounded so a
# months-old change doesn't flag forever. NOTE: this is the durable NEW-ENGINE
# entity-model answer to "a later email changed this item" — it does NOT and
# must not try to patch the OLD parser's rescan-drift-dedup gap (which makes
# drifted DUPLICATE rows via date-keyed dedup); that's a different engine.
CHANGE_FLAG_LOOKBACK_DAYS = 3

# ---- brand tokens (BRAND.md / templates/base.html; emails need inline hex) --
CREAM = '#FDF8F3'
CREAM_DEEP = '#F8F0E6'
PAPER = '#FFFFFF'
LINE = '#E4DCD0'
INK = '#1A1A1F'
TEXT = '#2A2A33'
TEXT_DIM = '#4A4A52'
TEXT_MUTE = '#8A8A94'
BLUE = '#4A7AE5'
BLUE_DEEP = '#3565C7'
BLUE_SOFT = '#DCE7FB'
CORAL = '#E8726A'

# Category pill table from static/brand/BRAND.md. `camp` has no row in the
# brand table; it reuses the SPORTS tint pair rather than inventing a new
# color (inventing category colors is a documented anti-pattern).
CATEGORY_PILLS = {
    'medical': ('MEDICAL', '#FBE6E1', '#C0392B'),
    'school': ('SCHOOL', '#DCE7FB', '#3565C7'),
    'social': ('SOCIAL', '#F4E6EE', '#8B4A6B'),
    'sports': ('SPORTS', '#E6F1ED', '#2D6A4F'),
    'dance': ('DANCE', '#F4EFDA', '#8A6914'),
    'camp': ('CAMP', '#E6F1ED', '#2D6A4F'),
}

SECTIONS = (
    ('today', 'Today'),
    ('tomorrow', 'Tomorrow'),
    ('rest_of_week', 'Rest of this week'),
    ('coming_up', 'Coming up'),
    ('on_your_plate', 'On your plate'),
)

NOTICE_COPY = ('This is the preview of the new DailyNest engine. '
               'Your regular digest arrived separately. '
               'Reply with anything that looks wrong.')


# ============ small pure helpers ============

def _esc(s) -> str:
    return _htmlmod.escape(str(s), quote=False)


def _coerce_day(value) -> date:
    """`today` parameter -> datetime.date. Accepts date, datetime, or
    'YYYY-MM-DD' string. Raises ValueError on garbage (caller bug)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()


def _parse_day(value):
    """Item date string -> date, or None when missing/malformed."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None


def _fmt_day_eyebrow(d: date) -> str:
    """'WED JUN 11' (no leading zero on the day)."""
    return f"{d.strftime('%a').upper()} {d.strftime('%b').upper()} {d.day}"


def _fmt_day_short(d: date) -> str:
    """'Jun 8'."""
    return f"{d.strftime('%b')} {d.day}"


def _format_time(raw):
    """Normalize a stored time ('14:00', '2:00 PM', '9:30 am') to '2:00 PM'.
    Unparseable but non-empty values pass through uppercased (never drop
    information the parser captured). Returns None for empty."""
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = re.match(r'^(\d{1,2}):(\d{2})', s)
    if not m:
        return s.upper()
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return s.upper()
    ampm_m = re.search(r'([AaPp])\.?\s*[Mm]', s)
    if ampm_m:
        ampm = 'AM' if ampm_m.group(1).lower() == 'a' else 'PM'
        if hour == 0:
            hour = 12
        elif hour > 12:        # e.g. garbled "14:00 PM" — trust the 24h hour
            hour -= 12
            ampm = 'PM'
    else:
        ampm = 'AM' if hour < 12 else 'PM'
        if hour == 0:
            hour = 12
        elif hour > 12:
            hour -= 12
    return f'{hour}:{minute:02d} {ampm}'


def _time_sort_key(raw) -> str:
    """Zero-padded 'HH:MM' for stable sorting; timeless rows sort last."""
    if not raw:
        return '99:99'
    m = re.match(r'^(\d{1,2}):(\d{2})', str(raw).strip())
    if not m:
        return '99:99'
    hour, minute = int(m.group(1)), int(m.group(2))
    ampm = re.search(r'([AaPp])\.?\s*[Mm]', str(raw))
    if ampm:
        if ampm.group(1).lower() == 'p' and hour < 12:
            hour += 12
        elif ampm.group(1).lower() == 'a' and hour == 12:
            hour = 0
    if hour > 23 or minute > 59:
        return '99:99'
    return f'{hour:02d}:{minute:02d}'


def _truncate(s: str, limit: int = DESC_LIMIT) -> str:
    """One-line description, truncated at a word boundary around `limit`."""
    s = ' '.join(str(s).split())
    if len(s) <= limit:
        return s
    cut = s[:limit + 1]
    sp = cut.rfind(' ')
    if sp > 0:
        cut = cut[:sp]
    else:
        cut = s[:limit]
    return cut.rstrip(' ,;:.') + '...'


# ====== item text hygiene (R4 fix 2, 2026-06-11) ======
# The June-11 preview shipped 'Jack -- Basketball Lesson...' (kid prefix +
# double hyphen) and an em-dash inside item text: the no-em-dash house rule
# must cover EXTRACTED text, not just template copy. All three cleaners run
# once per item at the _bucket chokepoint, so every renderer (rows, groups,
# earlier-today, text mirror) sees clean text.

def _strip_cal_boilerplate(value) -> str:
    """Calendar-invite chrome stripper — shared with production via
    title_utils.strip_calendar_boilerplate (dependency-light, never forked).
    Fail-open to the input."""
    try:
        from title_utils import strip_calendar_boilerplate
        return strip_calendar_boilerplate(value if value is not None else '')
    except Exception:
        return '' if value is None else str(value)


def _unescape_entities(value) -> str:
    """Decode HTML entities exactly once on text entering from emails/AI —
    same idiom as digest_sender._unescape_entities (the render layer
    re-escapes via _esc; two passes heal already-double-escaped values)."""
    if value is None:
        return ''
    s = str(value)
    if '&' not in s:
        return s
    return _htmlmod.unescape(_htmlmod.unescape(s))


def _soften_dashes(value) -> str:
    """No em-dashes in customer-visible text (house rule — the audience reads
    them as AI). Mirrors digest_sender._soften_dashes, digit-guarded:
      ' — ' / '—' / ' – ' / ' -- ' -> ', '
      digit—digit -> 'digit-digit' (a range, never a comma)
      bare en-dash with no spaces ('3–5 PM') is a range: left alone
      leading/trailing dashes stripped."""
    if not value:
        return value
    s = str(value)
    if '—' not in s and '–' not in s and '--' not in s:
        return s
    s = re.sub(r'^[\s]*(?:—|–|--)[\s]*', '', s)
    s = re.sub(r'[\s]*(?:—|–|--)[\s]*$', '', s)
    s = re.sub(r'(?<=\d)—(?=\d)', '-', s)
    s = re.sub(r'\s*—\s*', ', ', s)
    s = re.sub(r'\s+–\s+', ', ', s)
    s = re.sub(r'\s*--+\s*', ', ', s)
    return re.sub(r'\s{2,}', ' ', s)


# House rule: no emojis in customer-facing body copy. Mirrors
# digest_sender._EMOJI_RE (same ranges; digest_sender isn't importable here
# without its dependency surface, so the constant is mirrored — a regex
# constant, not logic). Ranges: pictographs/emoticons/transport
# (U+1F000-1FAFF), misc symbols + dingbats (U+2600-27BF), supplemental
# arrows/stars (U+2B00-2BFF), regional indicator flags, VS-16 + ZWJ.
_EMOJI_RE = re.compile(
    '[\U0001F000-\U0001FAFF'
    '\u2600-\u27BF'
    '\u2B00-\u2BFF'
    '\U0001F1E6-\U0001F1FF'
    '\uFE0F\u200D]'
)


def _strip_emoji(s) -> str:
    """Remove emoji from a title and collapse the whitespace they leave."""
    if not s:
        return s
    out = _EMOJI_RE.sub('', str(s))
    return re.sub(r'\s{2,}', ' ', out).strip()


_KID_PREFIX_SEP = r'(?:--+|—|–|:)'


def _strip_kid_prefix(title: str, kids) -> str:
    """Strip a leading '<Kid> -- ' / '<Kid> — ' / '<Kid>: ' prefix when Kid
    matches a kid PILL on the row (full name or first token, case-insensitive)
    — the name already renders as a pill, so the prefix is duplication noise
    (simplified mirror of digest_sender._v2_strip_kid_prefix). A leading word
    that is NOT a kid on the row ('Note: ...') is never touched."""
    t = (title or '').strip()
    if not t or not kids:
        return t
    names = []
    for k in kids:
        name = str(k or '').strip()
        if not name:
            continue
        names.append(name)
        first = name.split()[0]
        if first and first.lower() != name.lower():
            names.append(first)
    for name in names:
        m = re.match(r'^' + re.escape(name) + r'\s*' + _KID_PREFIX_SEP
                     + r'\s*(.+)$', t, re.I)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return t


def _promote_event_title(it, title):
    """Title-quality pass for EVENT-shaped (kind='dated') rows — the brief's
    mirror of the production pass digest_sender shipped 2026-06-11 (6b8d01c),
    built on the same pure logistics_grouping helpers (never forked):

      1. Imperative-RSVP titles naming an honoree party lead with the PARTY
         ("RSVP for Daniel's 4th Birthday Party if you haven't done so yet"
         -> "Daniel's 4th Birthday Party"); the nag is demoted to a facet
         (RSVP_NAG_TEXT) so it's never lost — added only when the row isn't
         already carrying an RSVP facet (no double nag).
      2. Generic "Event at <location>" placeholder titles promote via the
         description's honoree (the Dalton row should have read "Benny's 7th
         Birthday Party"); the venue survives as an "At <location>" facet.

    A standalone RSVP TO-DO (kind deadline/dateless) keeps its task phrasing.
    Returns (title, extra_facet_texts)."""
    party = rsvp_promoted_party_title(title)
    if party:
        return party, [RSVP_NAG_TEXT]
    if _GENERIC_EVENT_AT.match(title):
        promoted = promoted_party_title(it.get('description') or '')
        if promoted:
            loc = generic_title_location(title)
            return promoted, ([f'At {loc}'] if loc else [])
    return title, []


def _clean_item_text(item) -> dict:
    """One cleaned shallow copy of an item: entities unescaped once, emojis
    stripped (house rule), kid prefix stripped from the title, event titles
    quality-promoted (RSVP-nag/venue-placeholder rows lead with the party),
    dashes softened in title / description / facet texts. Pure — the
    caller's dict is never mutated."""
    it = dict(item)
    kids = [str(k).strip() for k in (it.get('kids') or [])
            if k and str(k).strip()]
    title = _strip_kid_prefix(_unescape_entities(it.get('title')), kids)
    title = _strip_emoji(title)
    extra_facets = []
    if str(it.get('kind') or '').strip().lower() == 'dated':
        title, extra_facets = _promote_event_title(it, title)
    it['title'] = _soften_dashes(title) or ''
    desc = it.get('description')
    if desc and str(desc).strip():
        # Defect 6 (2026-06-11): calendar-invite chrome ("Add event on ...
        # to your calendar", "Going? Yes/No/Maybe", "view on Google
        # Calendar") is machine boilerplate, never content — stripped at
        # this chokepoint alongside entities/dashes.
        it['description'] = _soften_dashes(
            _strip_cal_boilerplate(_unescape_entities(desc)))
    facets = []
    for f in it.get('facets') or []:
        if isinstance(f, dict):
            f = dict(f)
            cleaned = _soften_dashes(
                _strip_cal_boilerplate(_unescape_entities(f.get('text')))) or ''
            if not cleaned.strip():
                continue                  # pure calendar chrome — never a facet
            f['text'] = cleaned
        facets.append(f)
    existing = {_norm_text(f.get('text')) for f in facets
                if isinstance(f, dict)}
    for text in extra_facets:
        if text == RSVP_NAG_TEXT and any('rsvp' in n for n in existing):
            continue                        # an RSVP line is already there
        if _norm_text(text) not in existing:
            facets.append({'text': _soften_dashes(text) or ''})
            existing.add(_norm_text(text))
    it['facets'] = facets
    return it


def _facet_texts(item) -> list:
    """Facet dicts -> their 'text' values; garbage entries skipped."""
    out = []
    for f in item.get('facets') or []:
        if isinstance(f, dict):
            text = str(f.get('text') or '').strip()
            if text:
                out.append(text)
    return out


def _facet_display(facet_texts):
    """Render-time facet brevity (founder feedback 2026-06-12: "Contexts are
    too long"): each line word-boundary-truncated to FACET_CHAR_LIMIT, at
    most FACET_LINES_MAX lines shown. Returns (shown_texts, more_count).
    Dedup (_dedup_facets_against_rows) runs on the FULL texts upstream;
    this is presentation only."""
    texts = [truncate_at_word(t, FACET_CHAR_LIMIT) for t in facet_texts]
    if len(texts) <= FACET_LINES_MAX:
        return texts, 0
    return texts[:FACET_LINES_MAX], len(texts) - FACET_LINES_MAX


def _more_details_copy(n: int) -> str:
    """Plain-text signpost under a capped facet list. No link: the row
    already renders its own See-email affordance."""
    return f'+{n} more detail' + ('s' if n != 1 else '')


_FACET_NEAR_LEN = 20   # containment only counts when the contained text is
                       # substantial — 'gear' inside 'wear Knicks gear' isn't
                       # a duplicate, a full bus-pickup instruction is.


def _norm_text(s) -> str:
    return ' '.join(str(s or '').lower().split())


def _facet_duplicates_title(facet_norm: str, title_norm: str) -> bool:
    if not facet_norm or not title_norm:
        return False
    if facet_norm == title_norm:
        return True
    if len(title_norm) >= _FACET_NEAR_LEN and title_norm in facet_norm:
        return True
    if len(facet_norm) >= _FACET_NEAR_LEN and facet_norm in title_norm:
        return True
    return False


def _dedup_facets_against_rows(all_rows):
    """Failure-3 belt-and-suspenders (2026-06-10): never render a facet whose
    normalized text equals/near-contains the title of ANOTHER rendered item
    (it would duplicate a full row as a nested sub-line — the bus-pickup
    bug), or its OWN row's title. Stores the filtered list on
    row['facet_texts']; the renderers read that instead of the raw facets.
    Presentation-only — the radar store is untouched."""
    titles = [_norm_text(row['item'].get('title')) for row in all_rows]
    for i, row in enumerate(all_rows):
        own = titles[i]
        others = [t for j, t in enumerate(titles) if j != i and t]
        kept = []
        for text in _facet_texts(row['item']):
            fn = _norm_text(text)
            if _facet_duplicates_title(fn, own):
                continue
            if any(_facet_duplicates_title(fn, t) for t in others):
                continue
            kept.append(text)
        row['facet_texts'] = kept


def _kid_list(item, canon: dict) -> list:
    """All kid names on the item (never just the first), canonicalized via
    the optional kid_names roster (case-insensitive match)."""
    out = []
    for k in item.get('kids') or []:
        if k is None:
            continue
        name = str(k).strip()
        if not name:
            continue
        out.append(canon.get(name.lower(), name))
    return out


# ============ bucketing ============

def _signed_source_url(item, user_id, base_url) -> str:
    """The production See-email URL for an item carrying `_source_gmail_id`.
    Same HMAC idiom production rows use (digest_sender.signed_email_url);
    imported lazily so the brief stays importable without digest_sender's
    dependency surface. Empty string when the id, user, or signer is
    unavailable — the row simply renders without the link."""
    gmail_id = item.get('_source_gmail_id') if isinstance(item, dict) else None
    if not gmail_id or not user_id:
        return ''
    try:
        from digest_sender import signed_email_url
        return signed_email_url(base_url, user_id, str(gmail_id)) or ''
    except Exception:
        return ''


def _coerce_change_log(item):
    """The item's change_log as a list of dict entries (tolerant of a JSON
    string, a list, or None/garbage)."""
    raw = item.get('change_log') if isinstance(item, dict) else None
    if not raw:
        return []
    if isinstance(raw, str):
        import json as _json
        try:
            raw = _json.loads(raw)
        except (ValueError, TypeError):
            return []
    if not isinstance(raw, list):
        return []
    return [e for e in raw if isinstance(e, dict)]


def _change_flag(item, today: date) -> str:
    """The change-flag label for an item with a RECENT change_log entry, or ''.

    A date move within the lookback -> 'Updated · moved from {Mon D}'; a new
    logistic detail -> 'New detail'. The most recent in-lookback entry wins;
    date moves take precedence over detail changes (a date move is the higher-
    signal change). '' when no entry falls within CHANGE_FLAG_LOOKBACK_DAYS of
    today (a stale change never flags forever) — see test_stale_change."""
    entries = _coerce_change_log(item)
    if not entries:
        return ''
    recent_date = recent_detail = None
    for e in entries:
        at = _parse_day(e.get('at'))
        if at is None:
            continue
        if (today - at).days > CHANGE_FLAG_LOOKBACK_DAYS or at > today:
            continue
        field = (e.get('field') or '').lower()
        if field == 'date':
            recent_date = e               # later entries overwrite -> newest wins
        elif field == 'detail':
            recent_detail = e
    if recent_date is not None:
        prev = _parse_day(recent_date.get('from'))
        if prev is not None:
            return f'Updated · moved from {_fmt_day_short(prev)}'
        return 'Updated'
    if recent_detail is not None:
        return 'New detail'
    return ''


def _make_row(item, eyebrow, sort_key, see_url='', change_flag=''):
    return {'item': item, 'eyebrow': eyebrow, 'sort': sort_key,
            'see_url': see_url, 'change_flag': change_flag}


TRANSPORT_GROUP_MIN = 2
TRANSPORT_GROUP_LABEL = "Today's pickups & drop-offs"
# Transport-shaped row titles REQUIRE an explicit transport token: bus
# pickup, pickup/pick-up, drop-off. Corner-meet instructions still match
# via their token ("Be at the NE Corner ... for Lucie's bus pickup"); the
# old bare 'be at ... corner' alternative over-matched ("Be at the corner
# stone ceremony for the new gym") and was dropped (2026-06-10).
_TRANSPORT_RE = re.compile(
    r'\bbus pick-?up\b|\bdrop-?off\b|\bpick-?up\b', re.I)


def _is_transport_row(row) -> bool:
    if row.get('group'):
        return False
    return bool(_TRANSPORT_RE.search(str(row['item'].get('title') or '')))


def _group_transport_today(rows, today: date):
    """Failure-4 light touch (2026-06-10): when >=2 Today rows share a
    transport shape, render them as ONE compact group row with each as a
    short time-ordered sub-line, instead of N heavy rows dominating Today.
    Presentation-layer grouping of SAME-DAY transport only — deterministic,
    Today section only, no cross-day, no LLM, never drops an item. Fewer
    than 2 matches renders normally."""
    transport = [r for r in rows if _is_transport_row(r)]
    if len(transport) < TRANSPORT_GROUP_MIN:
        return rows
    transport_ids = {id(r) for r in transport}
    rest = [r for r in rows if id(r) not in transport_ids]
    ordered = sorted(
        transport,
        key=lambda r: (_time_sort_key(r['item'].get('time')),
                       _norm_text(r['item'].get('title')),
                       str(r['item'].get('item_id') or '')))
    group = {
        'group': True,
        'item': {'title': TRANSPORT_GROUP_LABEL, 'facets': []},
        'eyebrow': _fmt_day_eyebrow(today),
        'title': TRANSPORT_GROUP_LABEL,
        # Full member ROWS (not flattened labels): the renderers keep each
        # member's description, facets, and See-email link — grouping
        # compresses the layout, it never drops a member's content.
        'members': ordered,
        'sort': min(r['sort'] for r in transport),
        'see_url': '',
        'facet_texts': [],
    }
    out = rest + [group]
    out.sort(key=lambda r: r['sort'])
    return out


# ---- General same-source same-day group (2026-06-12) -----------------------
# The brief's mirror of production's _v2_fold_same_source_day, including the
# founder's correction ("what if it's a school email with 10 different
# events?"). Each >= 4-row same-day same-source bucket runs the one-thing
# test (logistics_grouping.classify_same_source_bucket — shared with
# production, never forked):
#   * ONE-THING cluster -> ONE collapsed group row (the transport-group
#     pattern: full member sub-blocks, descriptions/facets/See-email kept).
#   * DISTINCT-EVENTS pile -> a SOURCE-BANNER group: one muted banner line,
#     then EVERY member as its own FULL row (pills, description, facets,
#     See-email — the normal renderer). Nothing demoted to sub-lines.
#   * MIXED -> logistics members that match an anchor attach to it as facet
#     sub-lines; the rest stay full rows under the banner.
# Presentation-only and pure: nothing is ever dropped.

SOURCE_GROUP_MIN = 4


def _source_group_label(members) -> str:
    """'Camp Ramapo: 4 updates' when the member texts name a proper camp,
    else the honest generic 'N updates from one email'."""
    texts = []
    for r in members:
        item = r['item']
        texts.append(str(item.get('title') or ''))
        if item.get('description'):
            texts.append(str(item.get('description')))
    name = camp_display_name(*texts)
    n = len(members)
    if name:
        return f'{name}: {n} updates'
    return f'{n} updates from one email'


def _source_banner_label(members) -> str:
    """The muted banner above a DISTINCT-EVENTS pile. Radar items carry no
    source subject/sender, so the org slot uses the proper camp name when
    the texts carry one, else the honest 'From one email'."""
    texts = []
    for r in members:
        item = r['item']
        texts.append(str(item.get('title') or ''))
        if item.get('description'):
            texts.append(str(item.get('description')))
    name = camp_display_name(*texts)
    n = len(members)
    if name:
        return f'From {name}: {n} items'
    return f'From one email: {n} items'


def _row_clock(item) -> str:
    key = _time_sort_key(item.get('time'))
    return '' if key == '99:99' else key


def _group_same_source_day(rows):
    """When >= SOURCE_GROUP_MIN rows in one section share a DAY and a
    `_source_gmail_id`, run the one-thing test: a one-thing cluster renders
    as ONE collapsed group row; a distinct-events pile renders as a source
    BANNER group (banner line + every member as its own full row); mixed
    buckets attach matching logistics to their anchor as facet sub-lines.
    Guards: never across sources or days; rows already grouped (transport)
    are exempt; >= 2 distinct party honorees force the banner (never-
    collapsed) shape inside the classifier. Pure, deterministic, never
    drops a member's content."""
    buckets, order = {}, []
    for row in rows:
        if row.get('group'):
            continue                       # transport group — exempt
        src = str(row['item'].get('_source_gmail_id') or '').strip()
        if not src:
            continue
        day = str(row['sort'][0] or '') if row.get('sort') else ''
        if not day:
            continue
        key = (src, day)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)

    grouped_ids, groups = set(), []
    for key in order:
        members = buckets[key]
        if len(members) < SOURCE_GROUP_MIN:
            continue
        cls = classify_same_source_bucket([
            {'text': str(r['item'].get('title') or ''),
             'clock': _row_clock(r['item']),
             'kind': ('event' if str(r['item'].get('kind') or '')
                      .strip().lower() == 'dated' else 'action')}
            for r in members])
        day = _parse_day(key[1])
        grouped_ids |= {id(r) for r in members}

        if cls.get('one_thing'):
            label = _source_group_label(members)
            groups.append({
                'group': True,
                'item': {'title': label, 'facets': []},
                'eyebrow': (_fmt_day_eyebrow(day) if day
                            else members[0]['eyebrow']),
                'title': label,
                # Full member ROWS (not flattened labels): descriptions,
                # facets and See-email links all survive the grouping.
                'members': members,
                'sort': min(r['sort'] for r in members),
                'see_url': '',
                'facet_texts': [],
            })
            continue

        # DISTINCT-EVENTS pile. Matching logistics attach to their anchor
        # as facet sub-lines (their See-email would point at the same
        # message the anchor's link opens); everything else keeps its
        # full row under the banner.
        for a_i, att in (cls.get('attach') or {}).items():
            if not att:
                continue
            tgt = members[a_i]
            base = tgt['facet_texts'] if 'facet_texts' in tgt \
                else _facet_texts(tgt['item'])
            extra = []
            for j in att:
                m_item = members[j]['item']
                t = str(m_item.get('title') or '').strip()
                if t:
                    extra.append(t)
                d = m_item.get('description')
                if d and str(d).strip():
                    extra.append(_truncate(d))
            tgt['facet_texts'] = list(base) + extra
        kept = [members[i] for i in sorted((cls.get('anchors') or [])
                                           + (cls.get('loose') or []))]
        groups.append({
            'group': True,
            'banner_group': True,
            'item': {'title': _source_banner_label(kept), 'facets': []},
            'eyebrow': _fmt_day_eyebrow(day) if day else kept[0]['eyebrow'],
            'title': _source_banner_label(kept),
            # Full member ROWS rendered by the NORMAL row renderer — every
            # affordance, pill, description and facet stays.
            'members': kept,
            'sort': min(r['sort'] for r in kept),
            'see_url': '',
            'facet_texts': [],
        })
    if not groups:
        return rows
    out = [r for r in rows if id(r) not in grouped_ids] + groups
    out.sort(key=lambda r: r['sort'])
    return out


# ---- Camp-notes collapse on the On-your-plate shelf (2026-06-11) -----------
# Founder's June-11 preview: generic camp-policy boilerplate ("Administer any
# medication to your camper according to doctor's instructions", "Anticipate
# and plan for potential delays in morning pick-up...", "Call the camp office
# if you have further questions...") ranked equal with real to-dos and
# drowned the shelf. Dateless note-shaped lines from one camp-ish source
# collapse into ONE "Camp notes: N reminders" group row (each note an
# indented full-text sub-line, See-email kept), sorted LAST on the shelf and
# counting toward the plate cap as 1. Real dated/deadline camp items never
# collapse (only WHENEVER rows are candidates); one-time-action to-dos never
# collapse (closed generic-instruction verb list).

CAMP_NOTES_GROUP_MIN = 2
_CAMP_NOTE_VERB_RE = re.compile(
    r'^\s*(?:please\s+)?(?:administer|anticipate|call|refer|review)\b', re.I)


def _note_text(row) -> str:
    item = row['item']
    return f"{item.get('title') or ''} {item.get('description') or ''}"


def _is_camp_note_row(row) -> bool:
    """Note-shaped plate row: the WHENEVER shelf only (a dated or deadline
    camp item is real work, never boilerplate) with a generic-instruction
    verb lead. Camp context is checked at the GROUP level so a same-email
    note that never says 'camp' ('Anticipate and plan for potential delays
    in morning pick-up') still rides along."""
    if row.get('group') or row.get('eyebrow') != 'WHENEVER':
        return False
    return bool(_CAMP_NOTE_VERB_RE.match(
        str(row['item'].get('title') or '')))


def _camp_notes_label(members) -> str:
    name = camp_display_name(*[_note_text(r) for r in members])
    n = len(members)
    if name:
        return f'Camp notes ({name}): {n} reminders'
    return f'Camp notes: {n} reminders'


def _collapse_camp_notes(rows):
    """Collapse camp-boilerplate notes on the plate. Buckets note-shaped
    WHENEVER rows by source email id (else by the proper camp name the text
    carries); a bucket collapses when it holds >= CAMP_NOTES_GROUP_MIN notes
    AND is provably camp-ish: a shared-source bucket needs at least one
    member with a camp token; a no-source bucket needs the camp evidence on
    every member (camp name key, or camp token for the keyless fallback).
    Everything else passes through untouched; nothing is ever dropped — the
    group row renders every member's full text + See-email link."""
    cands, buckets, order = [], {}, []
    for row in rows:
        if not _is_camp_note_row(row):
            continue
        src = str(row['item'].get('_source_gmail_id') or '').strip()
        if src:
            key = ('src', src)
        else:
            toks = camp_name_tokens(_note_text(row))
            if toks:
                key = ('camp', frozenset(toks))
            elif _CAMP_WORD_RE.search(_note_text(row)):
                key = ('generic',)
            else:
                continue                   # no source, no camp evidence
        cands.append(row)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)

    grouped_ids, groups = set(), []
    for key in order:
        members = buckets[key]
        if len(members) < CAMP_NOTES_GROUP_MIN:
            continue
        if key[0] == 'src' and not any(
                _CAMP_WORD_RE.search(_note_text(r)) for r in members):
            continue                       # shared source but not camp-ish
        grouped_ids |= {id(r) for r in members}
        groups.append({
            'group': True,
            'item': {'title': _camp_notes_label(members), 'facets': []},
            'eyebrow': 'WHENEVER',
            'title': _camp_notes_label(members),
            'members': members,            # full rows: text/facets/See-email
            'sort': ('2',),                # sorts last; kept for determinism
            'see_url': '',
            'facet_texts': [],
        })
    if not groups:
        return rows
    out = [r for r in rows if id(r) not in grouped_ids]
    return out + groups                    # collapsed rows sort LAST


def _greeting_phrase(now) -> str:
    """'Good morning/afternoon/evening' from the caller-passed user-tz `now`.
    Time-of-day BUCKETING is presentation, so it lives here (the renderer
    still computes nothing semantic). None keeps the legacy morning copy."""
    if isinstance(now, datetime):
        h = now.hour
        if h < 12:
            return 'Good morning'
        if h < 17:
            return 'Good afternoon'
        return 'Good evening'
    return 'Good morning'


def _split_elapsed_today(rows, now, today: date):
    """Presentation split of the Today bucket: timed rows whose clock time
    passed at least an hour ago (1h grace) move to the muted 'Earlier today'
    shelf at the BOTTOM of the email — never silently dropped, never leading
    it. Untimed rows (and THROUGH in-progress ranges, which carry no time)
    always stay in Today. Applies only when `now` is a datetime on the same
    day as `today`; otherwise (no clock passed, or a skewed caller) the
    date-only behavior is unchanged. Returns (live_rows, earlier_rows)."""
    if not isinstance(now, datetime) or now.date() != today:
        return rows, []
    now_min = now.hour * 60 + now.minute
    live, earlier = [], []
    for row in rows:
        key = _time_sort_key(row['item'].get('time'))
        if key == '99:99':                 # untimed/unparseable: never moves
            live.append(row)
            continue
        h, m = key.split(':')
        if int(h) * 60 + int(m) + 60 <= now_min:
            earlier.append(row)
        else:
            live.append(row)
    return live, earlier


def _bucket(radar_items, today: date):
    """Split active items into sections; count hidden; collect beyond-horizon
    confirmed events for the Later shelf. Returns (buckets, hidden, later)."""
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=6 - today.weekday())   # Sunday
    buckets = {key: [] for key, _ in SECTIONS}
    hidden = 0
    later = []           # dated items past DISPLAY_HORIZON_DAYS -> named muted shelf

    for item in radar_items or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get('status') or 'active').strip().lower()
        if status == 'hidden':
            hidden += 1
            continue
        if status != 'active':
            continue                      # dismissed/done never render

        # Text hygiene chokepoint (R4 fix 2): every renderer downstream of
        # the buckets sees the cleaned copy.
        item = _clean_item_text(item)

        kind = str(item.get('kind') or '').lower()
        title = str(item.get('title') or '').strip()
        item_id = str(item.get('item_id') or '')
        d = _parse_day(item.get('date'))
        # Change-surfacing: computed once per item (raw change_log read), rides
        # on every row this item produces regardless of which bucket it lands
        # in. A date move already re-buckets (the item's date is updated by the
        # resolver); the flag names the prior date so the parent NOTICES.
        cf = _change_flag(item, today)

        if kind == 'dateless' or d is None:
            # Dateless to-dos AND dated/deadline items whose date is
            # malformed/unparseable: permanent shelf, never silently dropped.
            buckets['on_your_plate'].append(_make_row(
                item, 'WHENEVER', ('1', '', '99:99', title.lower(), item_id),
                change_flag=cf))
            continue

        if d < today:
            end = _parse_day(item.get('end_date'))
            if kind != 'deadline' and end is not None and end >= today:
                # In-progress multi-day item (camp week): the start has
                # passed but it's still happening — keep it visible in
                # Today with a THROUGH eyebrow instead of dropping it.
                buckets['today'].append(_make_row(
                    item, f'THROUGH {_fmt_day_short(end)}',
                    (today.isoformat(), _time_sort_key(item.get('time')),
                     title.lower(), item_id), change_flag=cf))
                continue
            if kind == 'deadline':
                # Unfinished to-do whose deadline passed: keeps reappearing.
                eyebrow = f'OVERDUE · was {_fmt_day_short(d)}'
                buckets['on_your_plate'].append(_make_row(
                    item, eyebrow,
                    ('0', d.isoformat(), '99:99', title.lower(), item_id),
                    change_flag=cf))
            # Past DATED events are history, not unfinished to-dos: absent.
            continue

        if (d - today).days > DISPLAY_HORIZON_DAYS:
            # Beyond the display horizon — real, but too far for a daily glance.
            # NOT silently dropped and NOT a bare integer: a confirmed event
            # (a registered late-summer camp) lands NAMED on the muted "Later"
            # shelf ("AUG 25 · Camp Walden starts"). Stays ACTIVE in the store
            # and promotes into the main sections as its date approaches.
            far_eyebrow = _fmt_day_eyebrow(d)
            if kind == 'deadline':
                far_eyebrow = 'DUE ' + far_eyebrow
            later.append(_make_row(
                item, far_eyebrow,
                (d.isoformat(), _time_sort_key(item.get('time')),
                 title.lower(), item_id), change_flag=cf))
            continue

        eyebrow = _fmt_day_eyebrow(d)
        if kind == 'deadline':
            eyebrow = 'DUE ' + eyebrow
        t = _format_time(item.get('time'))
        if t:
            eyebrow += f' · {t}'

        if d == today:
            key = 'today'
        elif d == tomorrow:
            key = 'tomorrow'
        elif d <= week_end:
            key = 'rest_of_week'
        else:
            key = 'coming_up'
        buckets[key].append(_make_row(
            item, eyebrow,
            (d.isoformat(), _time_sort_key(item.get('time')),
             title.lower(), item_id), change_flag=cf))

    for rows in buckets.values():
        rows.sort(key=lambda r: r['sort'])
    buckets['on_your_plate'] = _plate_priority_order(buckets['on_your_plate'])
    later.sort(key=lambda r: r['sort'])
    return buckets, hidden, later


def _plate_priority_order(rows):
    """Display order for On your plate under the PLATE_CAP (R4 fix 3):
    deadline-carrying (OVERDUE) rows first, nearest deadline leading (the
    most recently missed is the most actionable), then the dateless shelf by
    recency (created_at desc when the store provides it, else the stable
    title order). Deterministic: ties fall back to title + item_id."""
    overdue = [r for r in rows if r['sort'][0] == '0']
    rest = [r for r in rows if r['sort'][0] != '0']
    # Stable two-pass sorts: ties keep (title, item_id) order.
    overdue.sort(key=lambda r: (r['sort'][3], r['sort'][4]))
    overdue.sort(key=lambda r: r['sort'][1], reverse=True)   # nearest first
    rest.sort(key=lambda r: (r['sort'][3], r['sort'][4]))
    rest.sort(key=lambda r: str(r['item'].get('created_at') or ''),
              reverse=True)
    return overdue + rest


# ============ HTML rendering ============

def _pill_html(label, bg, fg) -> str:
    return (f'<span style="display:inline-block;background:{bg};color:{fg};'
            f'font-family:Nunito,sans-serif;font-size:11px;font-weight:700;'
            f'padding:2px 9px;border-radius:100px;margin:0 6px 4px 0;">'
            f'{_esc(label)}</span>')


def _change_flag_html(flag) -> str:
    """A prominent blue change badge ('Updated · moved from Jun 14' /
    'New detail'). Empty string when the row carries no flag — costs nothing."""
    flag = (flag or '').strip()
    if not flag:
        return ''
    return (f'<div style="display:inline-block;background:{BLUE_SOFT};'
            f'color:{BLUE_DEEP};font-family:Nunito,sans-serif;font-size:11px;'
            f'font-weight:800;letter-spacing:0.4px;padding:2px 10px;'
            f'border-radius:100px;margin:0 0 5px 0;">'
            f'{_esc(flag)}</div>')


def _group_row_html(row, last: bool) -> str:
    """Compact transport group row: eyebrow + group title + each member as
    an indented sub-block — its 'time · title' line plus the member's OWN
    description (truncated like normal rows), facets, and See-email link.
    No kid/category pills (the compression); content is never dropped."""
    border = '' if last else f'border-bottom:1px solid {CREAM_DEEP};'
    parts = [f'<div style="margin:0 0 14px 0;padding-bottom:14px;{border}">']
    parts.append(
        f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
        f'font-weight:800;color:{CORAL};letter-spacing:1.6px;'
        f'text-transform:uppercase;margin:0 0 3px 0;">'
        f'{_esc(row["eyebrow"])}</div>')
    parts.append(
        f'<div style="font-family:Nunito,sans-serif;font-size:15px;'
        f'font-weight:700;color:{TEXT};line-height:1.4;margin:0 0 2px 0;">'
        f'{_esc(row["title"])}</div>')
    for member in row.get('members') or []:
        item = member['item']
        parts.append(
            f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
            f'color:{TEXT_DIM};line-height:1.6;margin:2px 0 0 14px;">'
            f'{_esc(_earlier_row_label(member))}</div>')
        desc = item.get('description')
        if desc and str(desc).strip():
            parts.append(
                f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
                f'color:{TEXT_MUTE};line-height:1.5;margin:1px 0 0 28px;">'
                f'{_esc(_truncate(desc))}</div>')
        facet_texts = member['facet_texts'] if 'facet_texts' in member \
            else _facet_texts(item)
        shown_facets, more_facets = _facet_display(facet_texts)
        for text in shown_facets:
            parts.append(
                f'<div style="margin:4px 0 0 28px;padding:5px 10px;'
                f'background:{BLUE_SOFT};border-radius:8px;'
                f'font-family:Nunito,sans-serif;font-size:12px;'
                f'color:{BLUE_DEEP};line-height:1.45;">{_esc(text)}</div>')
        if more_facets:
            parts.append(
                f'<div style="margin:3px 0 0 28px;'
                f'font-family:Nunito,sans-serif;font-size:11px;'
                f'font-weight:600;color:{TEXT_MUTE};">'
                f'{_esc(_more_details_copy(more_facets))}</div>')
        see_url = member.get('see_url') or ''
        if see_url:
            parts.append(
                f'<div style="margin:2px 0 0 28px;">'
                f'<a href="{see_url}" style="font-family:Nunito,sans-serif;'
                f'font-size:10px;font-weight:600;color:{TEXT_MUTE};'
                f'text-decoration:none;letter-spacing:0.3px;">See email</a>'
                f'</div>')
    parts.append('</div>')
    return ''.join(parts)


def _banner_group_html(row, canon: dict, last: bool) -> str:
    """A DISTINCT-EVENTS source group: one muted banner line (eyebrow style,
    NOT a row — no pills, no links), then EVERY member rendered by the
    NORMAL row renderer so descriptions, facets, pills and See-email links
    all keep their full-row treatment."""
    parts = [
        f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
        f'font-weight:800;color:{TEXT_MUTE};letter-spacing:1.8px;'
        f'text-transform:uppercase;margin:0 0 10px 0;">'
        f'{_esc(row["title"])}</div>']
    members = row.get('members') or []
    for i, member in enumerate(members):
        parts.append(_row_html(member, canon,
                               last=(last and i == len(members) - 1)))
    return ''.join(parts)


def _row_html(row, canon: dict, last: bool) -> str:
    if row.get('banner_group'):
        return _banner_group_html(row, canon, last)
    if row.get('group'):
        return _group_row_html(row, last)
    item = row['item']
    border = '' if last else f'border-bottom:1px solid {CREAM_DEEP};'
    parts = [f'<div style="margin:0 0 14px 0;padding-bottom:14px;{border}">']

    parts.append(
        f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
        f'font-weight:800;color:{CORAL};letter-spacing:1.6px;'
        f'text-transform:uppercase;margin:0 0 3px 0;">'
        f'{_esc(row["eyebrow"])}</div>')

    # Change flag — high-signal, so it sits right under the eyebrow as a bold
    # blue badge the parent can't miss (date move / new detail).
    parts.append(_change_flag_html(row.get('change_flag')))

    title = str(item.get('title') or '').strip() or 'Untitled item'
    parts.append(
        f'<div style="font-family:Nunito,sans-serif;font-size:15px;'
        f'font-weight:700;color:{TEXT};line-height:1.4;margin:0 0 2px 0;">'
        f'{_esc(title)}</div>')

    desc = item.get('description')
    if desc and str(desc).strip():
        parts.append(
            f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
            f'color:{TEXT_MUTE};line-height:1.5;margin:0 0 4px 0;">'
            f'{_esc(_truncate(desc))}</div>')

    pills = []
    for kid in _kid_list(item, canon):
        pills.append(_pill_html(kid, CREAM_DEEP, TEXT_DIM))
    cat = str(item.get('category') or '').strip().lower()
    if cat in CATEGORY_PILLS:
        label, bg, fg = CATEGORY_PILLS[cat]
        pills.append(_pill_html(label, bg, fg))
    if pills:
        parts.append(f'<div style="margin:4px 0 0 0;">{"".join(pills)}</div>')

    facet_texts = row['facet_texts'] if 'facet_texts' in row \
        else _facet_texts(item)
    shown_facets, more_facets = _facet_display(facet_texts)
    for text in shown_facets:
        parts.append(
            f'<div style="margin:6px 0 0 14px;padding:5px 10px;'
            f'background:{BLUE_SOFT};border-radius:8px;'
            f'font-family:Nunito,sans-serif;font-size:13px;'
            f'color:{BLUE_DEEP};line-height:1.45;">{_esc(text)}</div>')
    if more_facets:
        parts.append(
            f'<div style="margin:4px 0 0 14px;'
            f'font-family:Nunito,sans-serif;font-size:12px;'
            f'font-weight:600;color:{TEXT_MUTE};">'
            f'{_esc(_more_details_copy(more_facets))}</div>')

    # Secondary-tier "See email" affordance — same idiom as the production
    # action/event rows (mute 600, 10px). Read-only v1's ONLY link.
    see_url = row.get('see_url') or ''
    if see_url:
        parts.append(
            f'<div style="margin:6px 0 0 0;">'
            f'<a href="{see_url}" style="font-family:Nunito,sans-serif;'
            f'font-size:10px;font-weight:600;color:{TEXT_MUTE};'
            f'text-decoration:none;letter-spacing:0.3px;">See email</a></div>')

    parts.append('</div>')
    return ''.join(parts)


def _coming_up_more_copy(n: int) -> str:
    return f'+{n} more further out'


def _plate_more_copy(n: int) -> str:
    """Capped plate rows stay active and rotate in as others complete —
    the signpost says so (nothing is lost, it just isn't all shown)."""
    return (f"+{n} more on your plate. They'll rotate in as these "
            f'complete.')


def _section_html(label: str, rows, canon: dict, more_text: str = '') -> str:
    """One section: uppercase coral eyebrow header + white card of rows.
    `more_text` appends a trim/cap signpost line."""
    header = (
        f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
        f'font-weight:800;color:{CORAL};letter-spacing:2.4px;'
        f'text-transform:uppercase;margin:26px 0 10px 2px;">'
        f'{_esc(label.upper())}</div>')
    body = ''.join(
        _row_html(row, canon, last=(i == len(rows) - 1 and not more_text))
        for i, row in enumerate(rows))
    if more_text:
        body += (
            f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
            f'font-weight:600;color:{TEXT_MUTE};margin:0;">'
            f'{_esc(more_text)}</div>')
    card = (f'<div style="background:{PAPER};border:1px solid {LINE};'
            f'border-radius:14px;padding:18px 20px 6px 20px;">{body}</div>')
    return header + card


def _hidden_line_copy(n: int) -> str:
    if n == 1:
        return '1 item hidden. It stays recoverable.'
    return f'{n} items hidden. They stay recoverable.'


def _earlier_row_label(row) -> str:
    """'8:00 AM · Bus pickup at 79th St' — the compact one-liner for a muted
    Earlier-today row. Rows only land here when they HAVE a parseable time."""
    item = row['item']
    title = str(item.get('title') or '').strip() or 'Untitled item'
    t = _format_time(item.get('time'))
    return f'{t} · {title}' if t else title


def _later_row_label(row) -> str:
    """'AUG 25 · Camp Walden starts' — compact named one-liner for the muted
    Later shelf (beyond-horizon confirmed events)."""
    item = row['item']
    title = str(item.get('title') or '').strip() or 'Untitled item'
    eb = str(row.get('eyebrow') or '').strip()
    return f'{eb} · {title}' if eb else title


def _later_section_html(later) -> str:
    """Muted 'Later' shelf: confirmed events past the 60-day horizon, NAMED
    (date · title), nearest first, capped at LATER_CAP with a '+N more further
    out' tail. No pills/facets — calm, but a registered late-summer camp is
    never a bare integer. Mirrors the Earlier-today shelf idiom."""
    if not later:
        return ''
    shown = later[:LATER_CAP]
    extra = len(later) - len(shown)
    header = (
        f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
        f'font-weight:800;color:{TEXT_MUTE};letter-spacing:2.4px;'
        f'text-transform:uppercase;margin:26px 0 8px 2px;">LATER</div>')
    lines = ''.join(
        f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
        f'color:{TEXT_MUTE};line-height:1.7;margin:0 0 2px 2px;">'
        f'{_esc(_later_row_label(row))}</div>'
        for row in shown)
    if extra:
        lines += (
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
            f'color:{TEXT_MUTE};line-height:1.7;margin:0 0 2px 2px;">'
            f'+{extra} more further out</div>')
    return header + lines


def _later_section_text(later) -> str:
    if not later:
        return ''
    shown = later[:LATER_CAP]
    extra = len(later) - len(shown)
    out = ['', 'LATER']
    out.extend(f'  {_later_row_label(row)}' for row in shown)
    if extra:
        out.append(f'  +{extra} more further out')
    return '\n'.join(out)


def _section_more_text(key: str, more: int, plate_more: int) -> str:
    if key == 'coming_up' and more:
        return _coming_up_more_copy(more)
    if key == 'on_your_plate' and plate_more:
        return _plate_more_copy(plate_more)
    return ''


def _render_html(shown, hidden: int, more: int, plate_more: int, today: date,
                 first_name, canon: dict, greeting_phrase='Good morning',
                 later=()) -> str:
    weekday = today.strftime('%A')
    safe_first = _esc(str(first_name).strip()) if first_name and str(first_name).strip() else ''
    greeting = f'{greeting_phrase}{", " + safe_first if safe_first else ""}.'

    sections_html = []
    for key, label in SECTIONS:
        if key == 'on_your_plate':
            # The muted Later shelf (confirmed DATED events past the horizon)
            # renders ABOVE On your plate (undated to-dos): a dated commitment
            # outranks undated maybes — the digest is a calendar first.
            lh = _later_section_html(later)
            if lh:
                sections_html.append(lh)
        rows = shown[key]
        more_text = _section_more_text(key, more, plate_more)
        if not rows and not more_text:
            continue
        sections_html.append(_section_html(label, rows, canon,
                                           more_text=more_text))

    hidden_html = ''
    if hidden:
        hidden_html = (
            f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
            f'color:{TEXT_MUTE};margin:22px 2px 0 2px;">'
            f'{_esc(_hidden_line_copy(hidden))}</div>')

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light only">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,300;0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<title>DailyNest</title>
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 20px !important; padding-right: 20px !important; }}
  }}
</style>
</head>
<body style="margin:0;padding:0;background:{CREAM};font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{CREAM};">
<tr><td align="center" style="padding:0 16px 40px 16px;">
<table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">

<tr><td style="height:4px;background-color:{BLUE};border-radius:0 0 4px 4px;font-size:0;line-height:0;">&nbsp;</td></tr>
<tr><td style="height:24px;font-size:0;">&nbsp;</td></tr>

<tr><td class="dn-pad" style="padding:0 8px;">

<div style="margin:0 0 22px 0;">
  <span style="font-family:Nunito,sans-serif;font-size:22px;font-weight:800;"><span style="color:{BLUE};">Daily</span><span style="color:{CORAL};">Nest</span></span>
</div>

<div style="background:{CREAM_DEEP};border:1px solid {LINE};border-radius:12px;padding:14px 18px;margin:0 0 26px 0;">
  <div style="font-family:Nunito,sans-serif;font-size:13px;line-height:1.55;color:{TEXT_DIM};">{NOTICE_COPY}</div>
</div>

<h1 style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:28px;line-height:1.2;color:{CORAL};margin:0 0 4px 0;letter-spacing:-0.4px;">
  {greeting} <em style="font-style:italic;font-weight:400;color:{BLUE};">Here&rsquo;s {weekday} at a glance.</em>
</h1>

{''.join(sections_html)}
{hidden_html}

<div style="height:1px;line-height:1px;font-size:0;background:{LINE};margin:40px 0 20px;">&nbsp;</div>
<div style="font-family:Nunito,sans-serif;font-size:12px;color:{TEXT_MUTE};line-height:1.5;">
  <a href="https://dailynest.io" style="color:{TEXT_MUTE};text-decoration:none;">dailynest.io</a>
</div>

</td></tr>
</table>
</td></tr>
</table>
</body>
</html>"""


# ============ plain-text rendering ============

def _render_text(shown, hidden: int, more: int, plate_more: int, today: date,
                 first_name, canon: dict, greeting_phrase='Good morning',
                 later=()) -> str:
    weekday = today.strftime('%A')
    first = str(first_name).strip() if first_name and str(first_name).strip() else ''
    greeting = f'{greeting_phrase}{", " + first if first else ""}. Here\'s {weekday} at a glance.'

    lines = ['DailyNest · New engine preview', '', NOTICE_COPY, '', greeting, '']

    def _text_row(row):
        item = row['item']
        title = str(item.get('title') or '').strip() or 'Untitled item'
        lines.append(f"- {row['eyebrow']}")
        cf = (row.get('change_flag') or '').strip()
        if cf:
            lines.append(f"  [{cf}]")
        lines.append(f"  {title}")
        desc = item.get('description')
        if desc and str(desc).strip():
            lines.append(f"  {_truncate(desc)}")
        meta = []
        kids = _kid_list(item, canon)
        if kids:
            meta.append('Kids: ' + ', '.join(kids))
        cat = str(item.get('category') or '').strip().lower()
        if cat in CATEGORY_PILLS:
            meta.append(CATEGORY_PILLS[cat][0])
        if meta:
            lines.append('  ' + ' · '.join(meta))
        facet_texts = row['facet_texts'] if 'facet_texts' in row \
            else _facet_texts(item)
        shown_facets, more_facets = _facet_display(facet_texts)
        for text in shown_facets:
            lines.append(f'    * {text}')
        if more_facets:
            lines.append(f'    {_more_details_copy(more_facets)}')
        if row.get('see_url'):
            lines.append(f"  See email: {row['see_url']}")

    for key, label in SECTIONS:
        if key == 'on_your_plate':
            lt = _later_section_text(later)       # Later ranks above On your plate
            if lt:
                lines.append(lt.lstrip('\n'))
                lines.append('')
        rows = shown[key]
        more_text = _section_more_text(key, more, plate_more)
        if not rows and not more_text:
            continue
        lines.append(label.upper())
        for row in rows:
            if row.get('banner_group'):
                # Source banner, then every member as a normal full row.
                lines.append(f"[{row['title']}]")
                for member in row.get('members') or []:
                    _text_row(member)
                continue
            if row.get('group'):
                lines.append(f"- {row['eyebrow']}")
                lines.append(f"  {row['title']}")
                for member in row.get('members') or []:
                    m_item = member['item']
                    lines.append(f'    * {_earlier_row_label(member)}')
                    m_desc = m_item.get('description')
                    if m_desc and str(m_desc).strip():
                        lines.append(f'      {_truncate(m_desc)}')
                    m_facets = member['facet_texts'] \
                        if 'facet_texts' in member else _facet_texts(m_item)
                    m_shown, m_more = _facet_display(m_facets)
                    for text in m_shown:
                        lines.append(f'      * {text}')
                    if m_more:
                        lines.append(
                            f'      {_more_details_copy(m_more)}')
                    if member.get('see_url'):
                        lines.append(
                            f"      See email: {member['see_url']}")
                continue
            _text_row(row)
        if more_text:
            lines.append(more_text)
        lines.append('')

    if hidden:
        lines.append(_hidden_line_copy(hidden))
        lines.append('')

    lines.append('dailynest.io')
    return '\n'.join(lines)


# ============ public entry ============

def build_brief(radar_items, today, user_first_name=None, kid_names=None,
                user_id=None, base_url='https://dailynest.io',
                now=None) -> dict:
    """Render the radar preview email.

    Args:
        radar_items: list of radar-item dicts in the deserialized DB shape
            (kids/facets already lists, see database._deserialize_radar_item).
            An item may carry a transient `_source_gmail_id` (injected by the
            preview orchestrator) — together with `user_id` it renders the
            production-idiom signed "See email" link on that row.
        today: datetime.date / datetime / 'YYYY-MM-DD' string. Never read
            from the clock here — the caller owns "today" (testability +
            per-user timezones).
        user_first_name: optional, used in the greeting.
        kid_names: optional roster used to canonicalize kid-pill casing.
        user_id: optional; required for See-email links (the HMAC signs
            user_id + gmail_id, same threat model as production).
        base_url: link base for See-email URLs.
        now: optional user-tz datetime (caller-passed, never read from the
            clock here). Drives the greeting (morning/afternoon/evening) and
            moves already-elapsed timed Today rows (1h grace) to a muted
            'Earlier today' shelf at the bottom. None = date-only behavior,
            byte-identical to before the param existed.

    Returns dict:
        subject: per-day unique 'NEW · {Weekday} preview · {Mon D}'
        html: branded HTML body (byte-capped at 70,000)
        text: plain-text mirror (sections, rows, facets indented)
        section_counts: per-section RENDERED row counts (before grouping/byte-cap
            trim, which only collapse/defer rows, never lose content), plus
            'hidden', 'elapsed_dropped' (timed-today items already past — dropped,
            never rendered; the digest is forward-looking), and 'later' (confirmed
            events past the 60-day horizon — rendered NAMED on the muted Later
            shelf, never a bare integer)
        bytes: len(html.encode('utf-8'))
        trimmed: how many Coming-up rows the byte cap removed
    """
    today_d = _coerce_day(today)
    canon = {str(k).strip().lower(): str(k).strip()
             for k in (kid_names or []) if k and str(k).strip()}

    buckets, hidden, later_rows = _bucket(radar_items, today_d)
    # Elapsed timed-today items are split out of Today so a passed 9am event
    # never lingers in Today — and then DROPPED entirely. The digest is
    # forward-looking: nothing in the past renders (no "Earlier today" shelf).
    buckets['today'], elapsed_rows = _split_elapsed_today(
        buckets['today'], now, today_d)
    greeting_phrase = _greeting_phrase(now)
    # Facet dedup runs over EVERY row that will render (earlier-today rows
    # included — their titles count as rendered even though their facets
    # never show).
    _dedup_facets_against_rows(
        [r for rows in buckets.values() for r in rows])
    # Section counts stay ITEM counts (computed below before grouping makes
    # N transport rows render as 1) — the counts never under-report content.
    section_counts_pre_group = {key: len(rows) for key, rows in buckets.items()}
    # See-email URLs are signed BEFORE transport grouping so grouped members
    # keep their links (the group wrapper itself carries none).
    if user_id:
        for rows in buckets.values():
            for row in rows:
                row['see_url'] = _signed_source_url(row['item'], user_id,
                                                    base_url)
    buckets['today'] = _group_transport_today(buckets['today'], today_d)
    # General same-source same-day group (2026-06-12): one email's pile of
    # same-day rows renders as one group row. Runs AFTER transport grouping
    # (transport takes precedence; its grouped rows are exempt) and AFTER
    # See-email signing so members keep their links.
    for _sec in ('today', 'tomorrow', 'rest_of_week'):
        buckets[_sec] = _group_same_source_day(buckets[_sec])
    # Camp-boilerplate collapse (2026-06-11): runs AFTER See-email signing so
    # grouped members keep their links; the group counts toward the plate
    # cap as ONE row and sorts last on the shelf.
    buckets['on_your_plate'] = _collapse_camp_notes(buckets['on_your_plate'])
    section_counts = section_counts_pre_group
    section_counts['hidden'] = hidden
    # Diagnostic: elapsed timed-today items that were dropped (never rendered).
    section_counts['elapsed_dropped'] = len(elapsed_rows)
    section_counts['later'] = len(later_rows)

    total_coming = len(buckets['coming_up'])
    total_plate = len(buckets['on_your_plate'])

    def render(keep_coming: int, keep_plate: int):
        shown = dict(buckets)
        shown['coming_up'] = buckets['coming_up'][:keep_coming]
        shown['on_your_plate'] = buckets['on_your_plate'][:keep_plate]
        # "+N further out" is BYTE-TRIM only (reappears next send); beyond-horizon
        # confirmed events render NAMED on the muted Later shelf — the two are
        # different promises and must never share a number.
        more = total_coming - keep_coming
        plate_more = total_plate - keep_plate
        html = _render_html(shown, hidden, more, plate_more, today_d,
                            user_first_name, canon,
                            greeting_phrase=greeting_phrase,
                            later=later_rows)
        return html, shown, more, plate_more

    # Budget ladder (R4 fix 3): the plate hard cap always applies; when over
    # the byte cap, trim far-future Coming up first (never below the
    # protected nearest-COMING_UP_PROTECTED_MIN), THEN plate overflow.
    # Today / Tomorrow / Rest-of-week are never touched; if they alone
    # exceed the cap we still send.
    keep_coming = total_coming
    keep_plate = min(PLATE_CAP, total_plate)
    coming_floor = min(COMING_UP_PROTECTED_MIN, total_coming)

    def _over(html):
        return len(html.encode('utf-8')) > BYTE_CAP

    html_out, shown, more, plate_more = render(keep_coming, keep_plate)
    if _over(html_out) and total_coming > coming_floor:
        # Binary search the largest keep-count under budget (size is
        # monotonic in keep). Furthest dates trim first: coming_up is
        # date-sorted and we cut from the end.
        lo, hi, best = coming_floor, total_coming - 1, coming_floor
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate, _, _, _ = render(mid, keep_plate)
            if not _over(candidate):
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        keep_coming = best
        html_out, shown, more, plate_more = render(keep_coming, keep_plate)
    if _over(html_out) and keep_plate > 0:
        lo, hi, best = 0, keep_plate - 1, 0
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate, _, _, _ = render(keep_coming, mid)
            if not _over(candidate):
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        keep_plate = best
        html_out, shown, more, plate_more = render(keep_coming, keep_plate)
    # `more` is byte-trimmed coming-up only (reappears next send) — what the
    # "+N further out" signpost shows. Beyond-horizon items are NAMED on the
    # Later shelf, counted separately as section_counts['later'].
    trimmed = more

    text_out = _render_text(shown, hidden, more, plate_more, today_d,
                            user_first_name, canon,
                            greeting_phrase=greeting_phrase,
                            later=later_rows)
    subject = (f"NEW · {today_d.strftime('%A')} preview · "
               f"{today_d.strftime('%b')} {today_d.day}")

    return {
        'subject': subject,
        'html': html_out,
        'text': text_out,
        'section_counts': section_counts,
        'bytes': len(html_out.encode('utf-8')),
        'trimmed': trimmed,
        # The NAMED rows the user actually receives (post horizon / Later shelf /
        # byte-cap / plate-cap), so the shadow-diff scoreboard can compare
        # rendered-vs-rendered instead of raw-store-vs-rendered.
        'rendered_items': _project_rendered(shown, later_rows),
    }


def _project_rendered(shown, later):
    """Project the rows that ACTUALLY render into the shadow-diff item shape
    (kid/title/section/kind/date/time/item_id), matching
    radar_shadow.project_radar_items. Group/banner rows expand to their members;
    byte-trimmed and plate-overflow rows are excluded (they don't render as
    named rows); the Later shelf contributes its named (capped) rows."""
    out = []

    def add(item, section):
        if not isinstance(item, dict):
            return
        title = str(item.get('title') or '').strip()
        if not title:
            return
        kids = item.get('kids')
        kid = ((str(kids[0]).strip() or None)
               if isinstance(kids, (list, tuple)) and kids else None)
        d = item.get('date')
        out.append({
            'kid': kid,
            'title': title,
            'section': section,
            'kind': str(item.get('kind') or 'dated'),
            'date': (str(d)[:10] if d else None),
            'time': item.get('time'),
            'item_id': item.get('item_id'),
        })

    for key in ('today', 'tomorrow', 'rest_of_week', 'coming_up',
                'on_your_plate'):
        for row in shown.get(key, []):
            members = row.get('members')
            if members:
                for m in members:
                    add(m.get('item'), key)
            else:
                add(row.get('item'), key)
    for row in (later or [])[:LATER_CAP]:
        add(row.get('item'), 'later')
    return out
