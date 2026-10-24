"""The Letter Standard, as code.

Founder, 2026-09-27: "Make the briefing reliably good for every family,
without me grading it ... Nothing defines what a correct letter is, so
nothing can check one before it sends."

`docs/LETTER_STANDARD.md` is the standard in plain English. This module is
the same page as checks. Every rule there has exactly one function here,
with the same id, and every function reads ONLY the finished letter: the
HTML the parent's Gmail shows, the subject, and the family's roster. It
never reads the pipeline's intermediate state, so it grades a letter
built by any path (fresh, parked, released, hand-sent) the same way, and
it grades last night's delivered Resend HTML with the same code that
grades tonight's letter before it sends.

Where a rule already has one canonical comparator in the codebase, the
check calls it by name instead of writing a second one:

- one fact, one row ........ row_hygiene.are_duplicates
- canceled replaces live ... row_hygiene.canceled_twin
- a to-do under its event .. event_context._named_event_target
- not the parent's errand .. oneshot_digest.one_brain_parent_life_findings
                             + creator_pitch_findings
- fits in Gmail ............ digest_qa_checks clip-line constants

so the renderer and the grader can never disagree about what a repeat
is.

Output of `grade()`:

    {
      'score': 0-100,
      'passes': bool,            # no hard rule broken
      'hard': n, 'soft': n,
      'rows': n,
      'findings': [{'rule', 'hard', 'detail', 'row'}, ...],
      'standard_version': STANDARD_VERSION,
    }

Pure: no network, no database, no model call. Fail-open to an explicit
`ungradable` finding, never to a clean result.
"""

from __future__ import annotations

import os
import html as _htmllib
import re
from datetime import date, datetime, timedelta
from typing import Iterable, List, Optional

STANDARD_VERSION = '2026-10-05.1'

# Score weights. A hard rule is one a parent would notice and object to;
# a soft rule makes the letter worse without making it wrong.
HARD_POINTS = 20
SOFT_POINTS = 4
MAX_FINDINGS_PER_RULE = 3     # one bad habit cannot zero a whole letter

# How far past its due date a to-do may still show (row hygiene's grace).
STALE_TODO_GRACE_DAYS = 3
# The opening "Before you head out" / "Worth knowing" box.
MAX_HIGHLIGHTS = 3

# ---------------------------------------------------------------------------
# The rules. Same ids and words as docs/LETTER_STANDARD.md.
# ---------------------------------------------------------------------------

RULES = {
    # What belongs
    'kid_life_only': (True, "Every row is about the kids' lives. Never the "
                            "parent's own errands, travel, shopping, work or "
                            "a brand pitch."),
    # One row per fact
    'one_fact_one_row': (True, "No fact appears twice, however it is worded."),
    'canceled_replaces_live': (True, "A canceled event appears once, marked "
                                     "canceled. The live original never "
                                     "appears beside it."),
    'todo_under_its_event': (False, "A to-do about an event sits under that "
                                    "event, not as a separate row."),
    # Dates
    'nothing_past': (True, "No event dated before the letter's day. No "
                           "to-do more than 3 days overdue."),
    'right_day_heading': (True, "A row sits under the heading of its own "
                                "day."),
    'detail_adds_something': (False, "The line under a row adds something. "
                                     "It never repeats the title, the date "
                                     "or the time."),
    # Kid names
    'kid_pill_is_registered': (True, "A kid tag names a registered kid, or "
                                     "Family. Nothing else."),
    'kid_pill_matches_words': (True, "A row whose words name one of the "
                                     "kids never carries a different kid's "
                                     "tag."),
    # Length
    'fits_in_gmail': (True, "The letter is small enough that Gmail shows "
                            "all of it."),
    # Opening
    'subject_in_body': (True, "Whatever the subject line names is in the "
                              "letter."),
    'preheader_in_body': (True, "Whatever the inbox preview line names is in "
                                "the letter."),
    'never_says_clear': (True, "The letter never says or implies the day is "
                               "clear or quiet."),
    'highlights_are_real': (True, "The opening box lists at most 3 rows, "
                                  "each one also in the letter."),
    'canceled_has_its_day': (True, "A cancellation names the day it "
                                   "cancels, and that day has not passed."),
    'evening_is_about_tomorrow': (True, "An evening letter never lists "
                                        "something from earlier today as "
                                        "still to come."),
    'already_happened': (True, "Nothing with a clock time earlier than the "
                               "hour the letter lands, whatever the hour."),
    'change_leads': (True, "A cancellation, closure or schedule change in "
                           "the next week is the first row and the "
                           "subject."),
    'todo_is_a_task': (False, "A to-do is one specific thing this family "
                              "must do, with a finish line. A general ask, "
                              "a soft reminder, a rule or a don't is not "
                              "one. The AI reading the email decides; this "
                              "pattern check is a soft backstop."),
    'short_todo_list': (False, "The To do list shows the five most urgent. "
                               "More only when they are due today or "
                               "tomorrow."),
    # Craft
    'clean_titles': (True, "Every title is a whole, readable phrase: no "
                           "code, no cut-off sentence."),
    'has_source': (False, "Every row links to where it came from."),
    'not_empty': (True, "A letter has at least one row."),
}


def rule_is_hard(rule_id: str) -> bool:
    return bool(RULES.get(rule_id, (False, ''))[0])


# ---------------------------------------------------------------------------
# Parsing the delivered letter
# ---------------------------------------------------------------------------

_ROW_OPEN = '<table class="dn-row"'
_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')
_STYLE_BLOCK_RE = re.compile(r'<style\b.*?</style>', re.S | re.I)
_SECTION_RE = re.compile(r'<div class="dn-section-heading"[^>]*>(.*?)</div>', re.S)
_SUBHEAD_RE = re.compile(
    r'<div style="[^"]*text-transform:uppercase;margin:8px 0 2px 0;">(.*?)</div>',
    re.S)
_ROW_DATE_RE = re.compile(r'<div class="dn-row-date">(.*?)</div>', re.S)
_ROW_TITLE_RE = re.compile(r'<div class="dn-row-title">(.*?)</div>', re.S)
_ROW_TIME_RE = re.compile(r'<span class="dn-row-time">(.*?)</span>', re.S)
_ROW_DETAIL_RE = re.compile(r'<div class="dn-row-detail">(.*?)</div>', re.S)
_ROW_LINKS_RE = re.compile(r'<div class="dn-row-links">(.*?)</div>', re.S)
_KID_RE = re.compile(r'<span class="dn-kid"[^>]*>(.*?)</span>', re.S)
_ANCHOR_RE = re.compile(r'<a\b[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.S)
_BRIEFING_ID_RE = re.compile(r'data-dn-briefing-id="(event|action):([^"]*)"')
_PREHEADER_RE = re.compile(r'<div style="display:none;[^"]*">(.*?)</div>', re.S)
_HEADLINE_RE = re.compile(r'class="dn-headline"[^>]*>(.*?)</(?:div|h1|td)>', re.S)
_DATELINE_RE = re.compile(
    r'\b(MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)\s*'
    r'(?:·|&middot;|,)\s*(JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|'
    r'SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER)\s+(\d{1,2})\b', re.I)
_HIGHLIGHTS_MARK = '<!--dn-day-highlights-->'
_EYEBROW_SECTION_RE = re.compile(
    r'<!--dn-eyebrow-->(?:<!--[^>]*-->)*<div class="dn-section-heading"[^>]*>'
    r'(.*?)</div>', re.S)
_SNAPSHOT_RE = re.compile(r'<!--dn-briefing-snapshot:.*?-->', re.S)
_HIDDEN_FOOTER_RE = re.compile(r'Hidden by a safety check', re.I)

_MONTHS = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct',
     'nov', 'dec'], start=1)}
_DAY_LABEL_RE = re.compile(
    r'(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?'
    r'(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})',
    re.I)


def _text(fragment: str) -> str:
    return _WS_RE.sub(' ', _htmllib.unescape(_TAG_RE.sub(' ', fragment or '')
                                             ).replace('\xa0', ' ')).strip()


_TABLE_TAG_RE = re.compile(r'<(/?)table\b', re.I)


def _table_span(html: str, start: int):
    """(start, end) of the <table> opening at ``start``, nested tables
    included. None when the markup never closes."""
    depth = 0
    for m in _TABLE_TAG_RE.finditer(html, start):
        if m.group(1):
            depth -= 1
            if depth == 0:
                close = html.find('>', m.end())
                return (start, close + 1 if close >= 0 else m.end())
        else:
            depth += 1
    return None


def _resolve_day(label: str, letter_day: Optional[date]) -> str:
    """'Mon, Oct 19' / 'Due Sun, Sep 27' / 'Today' -> ISO, anchored on the
    letter's own day so a January row in a December letter lands next
    year. '' when the label names no day."""
    if not label:
        return ''
    low = label.strip().lower()
    if low.startswith('due '):
        low = low[4:]
    if letter_day and low.startswith('today'):
        return letter_day.isoformat()
    if letter_day and low.startswith('tomorrow'):
        return (letter_day + timedelta(days=1)).isoformat()
    m = _DAY_LABEL_RE.search(low)
    if not m:
        return ''
    month, day = _MONTHS[m.group(1)[:3]], int(m.group(2))
    base = letter_day or date.today()
    best = None
    for year in (base.year - 1, base.year, base.year + 1):
        try:
            cand = date(year, month, day)
        except ValueError:
            continue
        if best is None or abs((cand - base).days) < abs((best - base).days):
            best = cand
    return best.isoformat() if best else ''


def _letter_day_from_html(html: str, sent_at: Optional[datetime]) -> Optional[date]:
    m = _DATELINE_RE.search(_text(html[:20000]) if html else '')
    if m:
        month = _MONTHS[m.group(2)[:3].lower()]
        day = int(m.group(3))
        base = (sent_at.date() if sent_at else date.today())
        for year in (base.year, base.year - 1, base.year + 1):
            try:
                cand = date(year, month, day)
            except ValueError:
                continue
            if abs((cand - base).days) <= 2 or year == base.year + 1:
                return cand
        try:
            return date(base.year, month, day)
        except ValueError:
            return None
    return sent_at.date() if sent_at else None


def parse(html: str, sent_at: Optional[datetime] = None,
          letter_day: Optional[date] = None) -> dict:
    """What a parent actually sees in a one-brain letter.

    Rows carry the fields the canonical comparators read (title / task,
    date / deadline, time, child) plus what only the finished letter
    knows: the heading it sits under, whether it is compact, nested under
    an event, and which links it carries."""
    raw = html or ''
    # Structure is read off the raw bytes so a row's span is a real offset
    # a repair can cut at; the <style> block only matters for text.
    body = raw
    text_body = _STYLE_BLOCK_RE.sub('', raw)
    day = letter_day or _letter_day_from_html(text_body, sent_at)

    pre = _PREHEADER_RE.search(body)
    preheader = _text(pre.group(1)) if pre else ''
    head = _HEADLINE_RE.search(body)
    headline = _text(head.group(1)) if head else ''

    # The opening box sits before the first row, marked by its own comment.
    highlights = []
    first_row_at = body.find(_ROW_OPEN)
    prefix = body if first_row_at < 0 else body[:first_row_at]
    hi_at = prefix.find(_HIGHLIGHTS_MARK)
    if hi_at >= 0:
        seg = prefix[hi_at:]
        # Stop at the next section heading after the box's own heading.
        heads = [m.start() for m in _SECTION_RE.finditer(seg)]
        if len(heads) > 1:
            seg = seg[:heads[1]]
        for m in _ROW_TITLE_RE.finditer(seg):
            t = _text(m.group(1))
            if t:
                highlights.append(t)
    opening_text = _text(_PREHEADER_RE.sub(' ', _STYLE_BLOCK_RE.sub('', prefix),
                                           count=1))

    # Walk the body in document order: headings, sub-headings, rows.
    events = []
    # Only the row sections carry the eyebrow marker; the opening box and
    # the Sunday "Plan for the week" panel use the same heading style
    # without it, and hold no rows of their own.
    for m in _EYEBROW_SECTION_RE.finditer(body):
        events.append((m.start(), 'section', _text(m.group(1))))
    for m in _SUBHEAD_RE.finditer(body):
        events.append((m.start(), 'subhead', _text(m.group(1))))
    pos = 0
    while True:
        at = body.find(_ROW_OPEN, pos)
        if at < 0:
            break
        events.append((at, 'row', None))
        pos = at + len(_ROW_OPEN)
    events.sort(key=lambda e: e[0])

    rows: List[dict] = []
    section = subhead = ''
    hidden_at = None
    hf = _HIDDEN_FOOTER_RE.search(body)
    if hf:
        hidden_at = hf.start()
    starts = [e[0] for e in events if e[1] == 'row']
    for i, (at, kind, label) in enumerate(events):
        if kind == 'section':
            section, subhead = label, ''
            continue
        if kind == 'subhead':
            subhead = label
            continue
        nxt = [s for s in starts if s > at]
        end = nxt[0] if nxt else len(body)
        chunk = body[at:end]
        attrs, _, inner = chunk.partition('>')
        tm = _ROW_TITLE_RE.search(inner)
        if not tm:
            continue
        title_html = tm.group(1)
        title = _text(title_html)
        clock = ''
        cm = _ROW_TIME_RE.search(title_html)
        if cm:
            printed = _text(cm.group(1)).lstrip('· ').strip()
            if printed and title.endswith(printed):
                title = title[:-len(printed)].rstrip(' ·').strip()
            clock = printed
        nested = 'data-dn-context-action' in attrs
        if title.lower().startswith('to do:'):
            title = title[len('to do:'):].strip()
        bid = _BRIEFING_ID_RE.search(attrs)
        row_kind = bid.group(1) if bid else ''
        item_id = bid.group(2) if bid else ''
        if not row_kind:
            row_kind = 'action' if ('border-radius:3px' in title_html
                                    or nested) else 'event'
        if not bid:
            hrefs = ' '.join(h for h, _t in _ANCHOR_RE.findall(inner))
            km = re.search(r'/(?:email/item/)?(event|action)/([0-9a-f-]{8,})',
                           hrefs)
            if km:
                row_kind, item_id = km.group(1), km.group(2)
            elif '/done/' in hrefs:
                row_kind = 'action'
        dm = _ROW_DATE_RE.search(inner)
        day_label = _text(dm.group(1)) if dm else ''
        iso = _resolve_day(day_label, day)
        end_iso = ''
        if ' to ' in day_label:
            end_iso = _resolve_day(day_label.split(' to ', 1)[1], day)
        elif row_kind == 'event' and ' to ' in clock:
            # Timed multi-day rows print the last day in their own clock
            # span ("10:00 AM to Oct 22"). Read only that explicit date,
            # never a title, detail, draft field or clock-only endpoint.
            end_label = clock.split(' to ', 1)[1]
            end_match = _DAY_LABEL_RE.match(end_label)
            if end_match and (end_match.end() == len(end_label)
                              or end_label[end_match.end()].isspace()):
                end_iso = _resolve_day(end_label, day)
        # Kid pills: only the row's OWN title table, not a nested row's.
        own = inner
        nested_at = own.find(_ROW_OPEN)
        if nested_at >= 0:
            own = own[:nested_at]
        kids = [_text(k) for k in _KID_RE.findall(own)]
        kids = [k for k in kids if k and not k.startswith('+')]
        details = [_text(d) for d in _ROW_DETAIL_RE.findall(own)]
        links = []
        lm = _ROW_LINKS_RE.search(own)
        if lm:
            links = [(_htmllib.unescape(h), _text(t))
                     for h, t in _ANCHOR_RE.findall(lm.group(1))]
        parent = None
        if nested:
            for j in range(len(rows) - 1, -1, -1):
                if not rows[j]['nested']:
                    parent = j
                    break
        rows.append({
            'span': _table_span(body, at),
            'kind': row_kind,
            'id': item_id,
            'title': title,
            'task': title,
            'date': iso,
            'end_date': end_iso,
            'deadline': iso if row_kind == 'action' else '',
            'day_label': day_label,
            'time': clock,
            'child': ','.join(kids),
            'kids': kids,
            'details': [d for d in details if d],
            'description': ' '.join(d for d in details if d),
            'links': links,
            'compact': 'data-dn-compact' in attrs,
            'nested': nested,
            'parent': parent,
            'section': section,
            'subhead': subhead,
            'in_hidden_footer': bool(hidden_at is not None and at > hidden_at),
        })

    visible = [r for r in rows if not r['in_hidden_footer']]
    for i, r in enumerate(visible):
        r['idx'] = i
    body_text = _text(_PREHEADER_RE.sub(' ', text_body, count=1))
    return {
        'letter_day': day,
        'preheader': preheader,
        'headline': headline,
        'opening_text': opening_text,
        'highlights': highlights,
        'rows': visible,
        'hidden_rows': [r for r in rows if r['in_hidden_footer']],
        'body_text': body_text,
        # Measured on what Gmail receives: letter_fit.mailed_html strips the
        # "what changed" snapshot comment and the invisible row-origin tags.
        'bytes': _mailed_size(raw),
    }


def _mailed_size(raw: str) -> int:
    """Bytes Gmail receives for this HTML (see letter_fit.mailed_bytes)."""
    try:
        import letter_fit
        return letter_fit.mailed_bytes(raw)
    except Exception:  # noqa: BLE001
        return len(_SNAPSHOT_RE.sub('', raw or '').encode('utf-8'))


# ---------------------------------------------------------------------------
# Roster helpers
# ---------------------------------------------------------------------------

_GENERIC_PILLS = frozenset({'family', 'everyone', 'all', 'both'})


def roster_names(roster: Optional[Iterable]) -> List[str]:
    """First names (plus nicknames) of the registered kids. Accepts the
    `children` rows or plain strings."""
    out = []
    for c in roster or []:
        if isinstance(c, str):
            name = c
            nicks = ''
        elif isinstance(c, dict):
            name = str(c.get('name') or '')
            nicks = str(c.get('nicknames') or c.get('nickname') or '')
        else:
            continue
        first = name.strip().split(' ')[0] if name.strip() else ''
        if first:
            out.append(first)
        if name.strip() and name.strip() != first:
            out.append(name.strip())
        for n in re.split(r'[,/;]', nicks):
            n = n.strip()
            if n:
                out.append(n)
    return out


def _roster_children(roster) -> list:
    out = []
    for c in roster or []:
        if isinstance(c, dict):
            out.append(c)
        elif isinstance(c, str) and c.strip():
            out.append({'name': c.strip()})
    return out


def _same_kid(a: str, b: str) -> bool:
    """'Anna Blair' on a pill and 'Anna Blair' / 'Anna' in the roster are
    one kid; so is 'Jasper Rose' and 'Jasper'."""
    a, b = (a or '').strip().lower(), (b or '').strip().lower()
    if not a or not b:
        return False
    return a == b or a.split()[0] == b.split()[0]


def _names_in(text: str, names: Iterable[str]) -> List[str]:
    found = []
    for n in names:
        if n and re.search(r"(?<![A-Za-z])%s(?:'s|’s)?(?![A-Za-z])" % re.escape(n),
                           text or ''):
            found.append(n)
    return found


# ---------------------------------------------------------------------------
# Checks. One function per rule id.
# ---------------------------------------------------------------------------

def _f(rule, detail, row=None):
    return {'rule': rule, 'hard': rule_is_hard(rule), 'detail': detail,
            'row': ({'idx': row.get('idx'), 'kind': row.get('kind'),
                     'id': row.get('id'),
                     'title': row.get('title'), 'date': row.get('date')}
                    if row else None)}


def check_kid_life_only(letter, roster) -> list:
    try:
        import oneshot_digest as od
    except Exception:  # noqa: BLE001
        return []
    parsed = {'events': [], 'action_items': []}
    index = []
    for r in letter['rows']:
        d = {'child': r['child'], 'description': r['description']}
        if r['kind'] == 'action':
            d['task'] = r['title']
            parsed['action_items'].append(d)
        else:
            d['title'] = r['title']
            parsed['events'].append(d)
        index.append(r)
    children = _roster_children(roster)
    by_kind = {
        'event': [r for r in letter['rows'] if r['kind'] != 'action'],
        'action': [r for r in letter['rows'] if r['kind'] == 'action'],
    }
    out = []
    for finder in ('one_brain_parent_life_findings', 'creator_pitch_findings'):
        fn = getattr(od, finder, None)
        if fn is None:
            continue
        try:
            hits = fn(parsed, children) or []
        except Exception:  # noqa: BLE001
            continue
        for h in hits:
            rows = by_kind.get(h.get('kind')) or []
            idx = h.get('idx')
            row = rows[idx] if isinstance(idx, int) and 0 <= idx < len(rows) else None
            out.append(_f('kid_life_only', h.get('reason') or h.get('cls'), row))
    return out


def _kid_names_for(roster, letter) -> List[str]:
    names = roster_names(roster)
    if names:
        return names
    # No roster: the pills the letter itself printed stand in, the same
    # fallback event_context uses.
    seen = []
    for r in letter['rows']:
        for k in r['kids']:
            if k.lower() not in _GENERIC_PILLS and k not in seen:
                seen.append(k)
    return seen


def _org_names_for(roster) -> List[str]:
    """The registered schools, with which kid attends which, so a kid-named
    row and the school-named row about the same day can be proved one fact
    (row_hygiene.OrgNames)."""
    import row_hygiene as rh
    return rh.org_names_from_children(_roster_children(roster))


# Words that say what kind of day or thing it is, not which one. Two rows
# sharing only these ("Hebrew School" / "Flag Football at the high school")
# are two facts.
_GENERIC_TOKENS = frozenset({
    'school', 'class', 'classes', 'day', 'no', 'closed', 'event', 'meeting',
    'program', 'night', 'week', 'session', 'practice', 'game', 'lesson',
    'club', 'team', 'high', 'elementary', 'middle', 'public', 'center'})


def _html_twins(a, b, kid_names, org_names) -> bool:
    """The comparator the renderer folds with (row_hygiene.are_duplicates)
    sees each row's source email and sender; the finished letter does not.
    So a pair it calls one fact is confirmed here on what the letter shows:
    the same kids, both one-day or both multi-day, and at least two
    distinctive shared words (or the same words once the school's name is
    set aside)."""
    import row_hygiene as rh

    def _kids(r):
        vals = r.get('kids')
        if vals is None:
            vals = [k.strip() for k in str(r.get('child') or '').split(',')]
        return {k.lower() for k in vals
                if k and k.lower() not in _GENERIC_PILLS | {'unknown', 'none'}}
    ka, kb = _kids(a), _kids(b)
    if ka and kb and ka != kb:
        return False
    if bool(a.get('end_date')) != bool(b.get('end_date')):
        return False
    # The same spelling and kid-name rules the comparator reads with, so
    # the two never disagree on "make-up" / "makeup" or "Charlie:".
    title_a, title_b = rh.spelled_alike(
        rh.without_kid_prefix(str(a.get('title') or a.get('task') or ''), kid_names),
        rh.without_kid_prefix(str(b.get('title') or b.get('task') or ''), kid_names))
    ta = rh.significant_tokens(rh.strip_org_prefix(title_a, org_names),
                               kid_names, org_names)
    tb = rh.significant_tokens(rh.strip_org_prefix(title_b, org_names),
                               kid_names, org_names)
    # A different number is a different thing: Game 1 / Game 6, Week 2 /
    # Week 3, row 01 / row 29.
    def _numbers(r):
        return {n.lstrip('0') or '0' for n in re.findall(
            r'\d+', str(r.get('title') or r.get('task') or ''))
            if not re.fullmatch(r'(?:19|20)\d\d', n)}
    na, nb = _numbers(a), _numbers(b)
    if na and nb and na != nb:
        return False
    if ta and ta == tb:
        return True
    if len((ta & tb) - _GENERIC_TOKENS) >= 2:
        return True
    clock_a, clock_b = rh.row_clock(a), rh.row_clock(b)
    if (clock_a and clock_a == clock_b and rh.org_prefix(title_a)
            and rh.org_prefix(title_a) == rh.org_prefix(title_b)
            and (ta <= tb or tb <= ta) and abs(len(ta) - len(tb)) <= 2):
        # The same organisation, the same clock, and one title wholly
        # inside the other once the organisation and the kid's name are
        # set aside, even when that leaves nothing: "Greenwich Pediatric
        # Dental: Oliver" / "Greenwich Pediatric Dental: Oliver's
        # appointment" (Becky Katz Davis, Resend HTML 2026-10-03).
        return True
    if bool(rh.org_prefix(title_a)) != bool(rh.org_prefix(title_b)):
        # One side names who it is with before the colon and the other
        # says it after ("Dr. Joshua Korth: meeting with Charlie" /
        # "Charlie meeting with Dr. Korth"): read both whole.
        fa = rh.significant_tokens(title_a, kid_names, org_names)
        fb = rh.significant_tokens(title_b, kid_names, org_names)
        return len((fa & fb) - _GENERIC_TOKENS) >= 2
    return False


def check_one_fact_one_row(letter, roster) -> list:
    import row_hygiene as rh
    kid_names = _kid_names_for(roster, letter)
    org_names = _org_names_for(roster)
    rows = letter['rows']
    out = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]
            if a['kind'] != b['kind']:
                continue
            # A to-do nested under its event already IS "one fact": its
            # event and it are two things by design.
            if a['nested'] and b['nested'] and a['parent'] != b['parent']:
                pass
            try:
                dup = (rh.are_duplicates(a, b, a['kind'], kid_names, org_names)
                       and _html_twins(a, b, kid_names, org_names))
            except Exception:  # noqa: BLE001
                dup = False
            if dup:
                f = _f('one_fact_one_row',
                       "'%s' and '%s' say the same thing"
                       % (a['title'][:70], b['title'][:70]), b)
                f['pair'] = [a.get('idx'), b.get('idx')]
                out.append(f)
    return out


def check_canceled_replaces_live(letter, roster) -> list:
    import row_hygiene as rh
    kid_names = _kid_names_for(roster, letter)
    org_names = _org_names_for(roster)
    evs = [r for r in letter['rows'] if r['kind'] == 'event']
    canceled = [r for r in evs if rh._cancel_words(r['title'])]
    out = []
    for live in evs:
        if live in canceled:
            continue
        for c in canceled:
            try:
                twin = rh.canceled_twin(live, c, kid_names, org_names)
            except Exception:  # noqa: BLE001
                twin = False
            if twin:
                out.append(_f('canceled_replaces_live',
                              "'%s' still shows as on beside '%s'"
                              % (live['title'][:70], c['title'][:70]), live))
                break
    return out


def check_todo_under_its_event(letter, roster) -> list:
    # Under the bottom-list layout (founder 2026-09-29) every real ask sits in
    # To do after the last event on purpose; standing apart is the design.
    try:
        import todo_cap
        if todo_cap.layout_v2_enabled():
            return []
    except Exception:  # noqa: BLE001
        pass
    try:
        import event_context as ec
    except Exception:  # noqa: BLE001
        return []
    kid_names = _kid_names_for(roster, letter)
    org_names = _org_names_for(roster)
    standalone = [r for r in letter['rows'] if not r['nested']]
    events = [r for r in standalone if r['kind'] == 'event' and r['date']]
    out = []
    for r in standalone:
        if r['kind'] != 'action':
            continue
        try:
            target = ec._named_event_target(r, events, kid_names, org_names)
        except Exception:  # noqa: BLE001
            target = None
        if target is not None:
            out.append(_f('todo_under_its_event',
                          "'%s' stands apart from '%s'"
                          % (r['title'][:70], target['title'][:70]), r))
    return out


def check_nothing_past(letter, roster) -> list:
    day = letter['letter_day']
    if not day:
        return []
    out = []
    for r in letter['rows']:
        if not r['date']:
            continue
        try:
            d = date.fromisoformat(r['date'])
        except ValueError:
            continue
        if r['kind'] == 'action':
            if (day - d).days > STALE_TODO_GRACE_DAYS:
                out.append(_f('nothing_past', "to-do due %s shown on %s"
                              % (r['day_label'], day.isoformat()), r))
        elif d < day:
            end = r.get('end_date') or ''
            if end and end >= day.isoformat():
                continue
            # Context of a to-do still due: not a stale event.
            if any(k['date'] and k['date'] >= day.isoformat()
                   for k in letter['rows']
                   if k.get('nested') and k.get('parent') == r.get('idx')):
                continue
            out.append(_f('nothing_past', "event on %s shown on %s"
                          % (r['day_label'], day.isoformat()), r))
    return out


_DAY_HEADINGS = {'today': 0, 'tonight': 0, 'tomorrow': 1}


def check_right_day_heading(letter, roster) -> list:
    day = letter['letter_day']
    if not day:
        return []
    out = []
    for r in letter['rows']:
        if r['nested'] or not r['date']:
            continue
        sec = (r['section'] or '').strip().lower()
        want = _DAY_HEADINGS.get(sec)
        if want is None:
            continue
        # "Prepare for": an event pulled up under the day its to-do is due.
        if (r['subhead'] or '').lower().startswith('prepare'):
            continue
        try:
            d = date.fromisoformat(r['date'])
        except ValueError:
            continue
        if r['kind'] == 'action' and d <= day + timedelta(days=want):
            continue   # an overdue or due-today to-do belongs in Today
        # A break that started earlier and is still running on the heading's
        # day belongs under it (Hamilton's Fall Break, Sep 28 to Oct 2, under
        # Today on Oct 1; the renderer files it there since 2026-09-30).
        target = (day + timedelta(days=want)).isoformat()
        if r.get('end_date') and r['date'] <= target <= r['end_date']:
            continue
        if d != day + timedelta(days=want):
            out.append(_f('right_day_heading', "'%s' (%s) sits under %s"
                          % (r['title'][:70], r['day_label'], r['section']), r))
    return out


_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday',
             'saturday', 'sunday')


def check_detail_adds_something(letter, roster) -> list:
    import row_hygiene as rh
    out = []
    for r in letter['rows']:
        tt = rh.significant_tokens(r['title'])
        for d in r['details']:
            dt = rh.significant_tokens(d)
            if not dt:
                continue
            if dt <= tt:
                out.append(_f('detail_adds_something',
                              "detail '%s' only repeats the title" % d[:70], r))
                break
    return out


def check_kid_pill_is_registered(letter, roster) -> list:
    names = roster_names(roster)
    if not names:
        return []
    out = []
    for r in letter['rows']:
        for k in r['kids']:
            if k.lower() in _GENERIC_PILLS or any(_same_kid(k, n) for n in names):
                continue
            out.append(_f('kid_pill_is_registered',
                          "tag '%s' is not one of the kids" % k, r))
    return out


def check_kid_pill_matches_words(letter, roster) -> list:
    names = _kid_names_for(roster, letter)
    distinct = []
    for n in names:
        if not any(_same_kid(n, d) for d in distinct):
            distinct.append(n)
    if len(distinct) < 2:
        return []
    out = []
    for r in letter['rows']:
        pills = [k for k in r['kids'] if k.lower() not in _GENERIC_PILLS]
        if len(pills) != 1:
            continue
        named = _names_in(r['title'], names)
        kids_named = []
        for n in named:
            if not any(_same_kid(n, k) for k in kids_named):
                kids_named.append(n)
        if len(kids_named) == 1 and not _same_kid(kids_named[0], pills[0]):
            out.append(_f('kid_pill_matches_words',
                          "'%s' is tagged %s" % (r['title'][:70], pills[0]), r))
    return out


def check_fits_in_gmail(letter, roster) -> list:
    try:
        from digest_qa_checks import GMAIL_CLIP_HTML_BYTES
    except Exception:  # noqa: BLE001
        GMAIL_CLIP_HTML_BYTES = 74_200
    if letter['bytes'] > GMAIL_CLIP_HTML_BYTES:
        return [_f('fits_in_gmail', '%d KB, Gmail cuts it at %d KB'
                   % (letter['bytes'] // 1000, GMAIL_CLIP_HTML_BYTES // 1000))]
    return []


_SUBJECT_FRAME_RE = re.compile(r'^\s*(dailynest|today|tomorrow|tonight|'
                               r'coming up|this week)\s*:\s*', re.I)
_SUBJECT_DATE_RE = re.compile(r'\s*·\s*[A-Z][a-z]{2}\s+\d{1,2}\s*$')
_GREETING_RE = re.compile(
    r'^(the week ahead|your (daily )?briefing|your (day|morning|week)|'
    r'good (morning|evening|afternoon))', re.I)
_SIG_RE = re.compile(r"[a-z0-9]+")
_FILLER = frozenset({'the', 'a', 'an', 'and', 'or', 'for', 'to', 'of', 'in',
                     'on', 'at', 'with', 'your', 'is', 'by', 'from', 'this'})


def _sig(text: str) -> set:
    return {w for w in _SIG_RE.findall((text or '').lower())
            if w not in _FILLER and len(w) > 1}


def _named_in_body(named: str, letter) -> bool:
    need = _sig(named)
    if not need:
        return True
    hay = _sig(letter['body_text'])
    missing = need - hay
    return len(missing) <= len(need) // 3


def _subject_item(subject: str) -> str:
    s = _SUBJECT_DATE_RE.sub('', subject or '').strip()
    s = _SUBJECT_FRAME_RE.sub('', s).strip()
    s = re.sub(r'\s*\+\s*\d+\s+more\s*$', '', s)
    return s


def check_subject_in_body(letter, roster, subject='') -> list:
    item = _subject_item(subject)
    if not item or _GREETING_RE.match(item):
        return []
    if not _named_in_body(item, letter):
        return [_f('subject_in_body', "subject names '%s'" % item[:80])]
    return []


def check_preheader_in_body(letter, roster) -> list:
    item = _subject_item(letter['preheader'])
    if not item or _GREETING_RE.match(item) or len(_sig(item)) < 2:
        return []
    # The preheader is written off the opening text; a match there counts.
    if _named_in_body(item, letter):
        return []
    return [_f('preheader_in_body', "preview line names '%s'" % item[:80])]


_CLEAR_RE = re.compile(
    r"\b(day'?s clear|your day is clear|nothing (needs|for) you|all quiet|"
    r"quiet (day|so far|morning)|nothing on (the|your) (calendar|plate) today|"
    r"no action needed|you'?re all set)\b", re.I)


def check_never_says_clear(letter, roster, subject='') -> list:
    for where, text in (('subject', subject), ('preview line', letter['preheader']),
                        ('opening', letter['headline'])):
        m = _CLEAR_RE.search(text or '')
        if m:
            return [_f('never_says_clear', "%s says '%s'" % (where, m.group(0)))]
    return []


def check_highlights_are_real(letter, roster, local_hour=None) -> list:
    hl = letter['highlights']
    if not hl:
        return []
    out = []
    if len(hl) > MAX_HIGHLIGHTS:
        out.append(_f('highlights_are_real', '%d rows in the opening box'
                      % len(hl)))
    day = letter['letter_day']
    past = {f['row']['idx'] for f in check_evening_is_about_tomorrow(
        letter, roster, local_hour) if f.get('row')}
    for h in hl:
        hs = _sig(h)
        match = None
        for r in letter['rows']:
            rs = _sig(r['title'])
            if hs and rs and (hs <= rs or rs <= hs):
                match = r
                break
        if match is None:
            out.append(_f('highlights_are_real',
                          "opening names '%s' but no row does" % h[:70]))
        elif match['idx'] in past:
            out.append(_f('highlights_are_real',
                          "opening lists '%s', which already happened"
                          % h[:70], match))
        elif day and match['date'] and match['date'] != day.isoformat() and not (
                match.get('end_date') and match['date'] <= day.isoformat()
                <= match['end_date']):
            out.append(_f('highlights_are_real',
                          "opening lists '%s' (%s), not today"
                          % (h[:70], match['day_label']), match))
    return out


_MARKUP_LEAK_RE = re.compile(r'(\{\{|\}\}|</?[a-z]+[ >]|&[a-z]+;|\\n|'
                             r'\bnone\b$|\bnull\b|\bundefined\b|style=)', re.I)
_DANGLING_RE = re.compile(r"(\b(and|or|to|of|for|with|the|a|an|at|by|from|"
                          r"your|their|his|her)|[,:;(\-–—])\s*$", re.I)


def check_canceled_has_its_day(letter, roster) -> list:
    import row_hygiene as rh
    day = letter['letter_day']
    out = []
    for r in letter['rows']:
        if r['kind'] != 'event' or not rh._cancel_words(r['title']):
            continue
        if not r['date']:
            out.append(_f('canceled_has_its_day',
                          "'%s' has no day" % r['title'][:70], r))
        elif day and r['date'] < day.isoformat() and not (
                r.get('end_date') and r['end_date'] >= day.isoformat()):
            out.append(_f('canceled_has_its_day',
                          "'%s' was %s" % (r['title'][:70], r['day_label']), r))
    return out


_CLOCK_RE = re.compile(r'(\d{1,2})(?::(\d{2}))?\s*([AP]M)', re.I)


def _clock_hour(text: str):
    m = _CLOCK_RE.search(text or '')
    if not m:
        return None
    h = int(m.group(1)) % 12 + (12 if m.group(3).upper() == 'PM' else 0)
    return h + int(m.group(2) or 0) / 60.0


EVENING_FROM_HOUR = 15


def _today_events(letter):
    day = letter['letter_day']
    if not day:
        return []
    out = []
    for r in letter['rows']:
        if r['kind'] != 'event' or r['nested'] or r['date'] != day.isoformat():
            continue
        if r['in_hidden_footer']:
            continue
        if (r['subhead'] or '').lower().startswith('prepare'):
            continue
        out.append(r)
    return out


def check_evening_is_about_tomorrow(letter, roster, local_hour=None) -> list:
    """An evening letter (3pm or later on the family's clock) is about
    tonight and tomorrow: an all-day row for today has already happened.
    A row with a clock time is judged by `check_already_happened`, at any
    hour."""
    if local_hour is None or local_hour < EVENING_FROM_HOUR:
        return []
    day = letter['letter_day']
    out = []
    for r in _today_events(letter):
        if _clock_hour(r['time']) is not None:
            continue
        if not r.get('end_date') or r['end_date'] <= day.isoformat():
            out.append(_f('evening_is_about_tomorrow',
                          "all-day '%s' from today in an evening letter"
                          % r['title'][:70], r))
    return out


# Founder 2026-10-05: "A noon or evening digest can't have items from
# earlier in the day." The letter lands at `local_hour`. ONE reference
# clock for the send-time check and the nightly grader (Astra's review,
# 2026-10-04, finding 2: the two checks used different allowances): the
# family's own send slot when the letter lands within SLOT_SNAP_HOURS after
# it, so a 7:00 letter that lands at 7:40 still keeps its 7:00 drop-off;
# otherwise the landing hour itself. Against that clock the grace is
# fifteen minutes (`GRACE_WITH_SLOT_HOURS`, the same 15 the evening rule
# uses). A caller that cannot name the slots (an old grade with only a
# landing hour) gets the wider `ALREADY_HAPPENED_GRACE_HOURS`, because a
# 7:00 slot letter landing at 7:20 must not fail on its own 7:00 row.
SLOT_SNAP_HOURS = 2.0
GRACE_WITH_SLOT_HOURS = 0.25
ALREADY_HAPPENED_GRACE_HOURS = 0.75


def parse_slots(digest_time) -> list:
    """'07:00,19:00' -> [(7, 0), (19, 0)]. Unreadable parts are skipped.
    An empty or missing value is the 07:00 default the scheduler itself
    uses (digest_recovery.slot_times), so a family with no saved time is
    judged the same way it is sent."""
    out = []
    for part in str(digest_time or '07:00').split(','):
        part = part.strip()
        if not part:
            continue
        try:
            hh, mm = (int(p) for p in part.split(':')[:2])
        except (TypeError, ValueError):
            continue
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            out.append((hh, mm))
    return out


def reference_hour(local_hour, slots=None):
    """The clock a today row is judged against: the latest slot at or
    before `local_hour` when the letter lands within SLOT_SNAP_HOURS after
    it, else `local_hour`. Slots are (hour, minute) pairs. Pure."""
    if local_hour is None:
        return None
    best = None
    for slot in slots or []:
        try:
            hh, mm = slot
            at = int(hh) + int(mm) / 60.0
        except (TypeError, ValueError):
            continue
        if 0 <= local_hour - at <= SLOT_SNAP_HOURS and (best is None or at > best):
            best = at
    return best if best is not None else float(local_hour)


def grace_hours(slots=None) -> float:
    """Fifteen minutes against a known slot; the wider allowance when the
    caller could not name the family's slots."""
    return GRACE_WITH_SLOT_HOURS if slots else ALREADY_HAPPENED_GRACE_HOURS


def check_already_happened(letter, roster, local_hour=None, slots=None) -> list:
    if local_hour is None:
        return []
    ref = reference_hour(local_hour, slots)
    grace = grace_hours(slots)
    out = []
    for r in _today_events(letter):
        start = _clock_hour(r['time'])
        if start is None:
            continue
        if start + grace < ref:
            out.append(_f('already_happened', "'%s' at %s already happened"
                          % (r['title'][:70], r['time']), r))
    return out


def _change_rows(letter):
    """Visible event rows, in letter order, as the dicts
    `schedule_change_lead` reads."""
    rows = []
    for r in letter['rows']:
        if r['kind'] != 'event' or r['nested'] or r['in_hidden_footer']:
            continue
        rows.append({'title': r['title'], 'description': r['description'],
                     'date': r['date'], 'time': r['time'],
                     'end_date': r.get('end_date') or '', '_row': r})
    return rows


def check_change_leads(letter, roster, subject='', local_hour=None) -> list:
    """Founder 2026-10-01 (Jen Himmel): anything canceled or changed is the
    subject and the first thing in the letter. The lead is picked by the
    same module the renderer uses, so the grader and the letter cannot
    disagree about what counts as a change."""
    day = letter['letter_day']
    if not day:
        return []
    try:
        import schedule_change_lead as _scl
    except Exception:  # noqa: BLE001
        return []
    rows = _change_rows(letter)
    evening = local_hour is not None and local_hour >= EVENING_FROM_HOUR
    try:
        lead = _scl.subject_lead(rows, day, skip_today=evening)
    except Exception:  # noqa: BLE001
        return []
    if not lead:
        return []
    out = []
    need = _sig(lead)
    got = _sig(_subject_item(subject))
    if need and len(need & got) < max(1, (len(need) + 1) // 2):
        out.append({'rule': 'change_leads', 'hard': True, 'lead': lead,
                    'detail': "subject does not name the change '%s'"
                    % lead[:70], 'row': None})
    first = rows[0] if rows else None
    if first is not None and not _scl.is_schedule_change(first, 'event',
                                                         rows):
        out.append(_f('change_leads', "'%s' is above the change '%s'"
                      % (first['title'][:60], lead[:60]), first['_row']))
    return out


# A hedge, a standing rule, or a prohibition. Alix 2026-10-05: "it's the
# nature of that to do. A soft 'not to bring something' is not a to do."
_NOT_A_TASK_RE = re.compile(
    r"(\bif (you )?(have not|haven'?t|not) already\b|\bif not already\b|"
    r"^\s*(please\s+)?(stop|keep|always|never|continue|remember that|note that|"
    r"be aware|avoid|refrain from|no need to|don'?t|do not)\b|"
    r"\b(not|never) to (bring|send|pack|wear|carry|use|share)\b|"
    r"\bshould(n'?t| not| never)\b|"
    r"\b(leave|keep)\b[^.]{0,30}\bat home\b|"
    r"^\s*no\s+(fidget|toys?|phones?|cell ?phones?|electronics|devices|nuts?|"
    r"peanuts?|gum|candy|snacks|outside food|glass|balls?|trading cards|slime|"
    r"screens?|ipads?|tablets?)\b|"
    r"\bwhen (emailing|writing|replying|contacting)\b|"
    r"\bgoing forward\b|\bfrom now on\b)", re.I)
_DONT_FORGET_RE = re.compile(r"^\s*(please\s+)?(do not|don'?t) forget\b", re.I)


def check_todo_is_a_task(letter, roster) -> list:
    try:
        import standing_guidance as _sg
    except Exception:  # noqa: BLE001
        _sg = None
    out = []
    for r in letter['rows']:
        if r['kind'] != 'action' or r['in_hidden_footer']:
            continue
        standing = False
        if _sg is not None and not r['date']:
            try:
                standing = _sg.is_standing_guidance(r['title'],
                                                    r['description'])
            except Exception:  # noqa: BLE001
                standing = False
        if standing:
            out.append(_f('todo_is_a_task', "'%s' is an everyday rule, not "
                          "a to-do" % r['title'][:70], r))
            continue
        # A real ask phrased as a negative ("Don't forget to pay the fee",
        # "Do not miss the form deadline") is still a task.
        real_ask = False
        if _sg is not None:
            try:
                real_ask = bool(_sg._REAL_ASK_RE.search(r['title']))
            except Exception:  # noqa: BLE001
                real_ask = False
        if _DONT_FORGET_RE.match(r['title']) or real_ask:
            continue
        if _NOT_A_TASK_RE.search(r['title']):
            out.append(_f('todo_is_a_task', "'%s' is not a task"
                          % r['title'][:70], r))
    return out


def check_short_todo_list(letter, roster) -> list:
    """Founder 2026-09-28: "Show only the five most urgent, period." A
    sixth row is fine only when it is due today or tomorrow."""
    try:
        import todo_cap
        cap = todo_cap.cap_count()
    except Exception:  # noqa: BLE001
        cap = 5
    day = letter['letter_day']
    todo = [r for r in letter['rows']
            if not r['in_hidden_footer'] and not r['nested']
            and (r['section'] or '').strip().lower().startswith('to do')]
    if len(todo) <= cap:
        return []
    tomorrow = (day + timedelta(days=1)).isoformat() if day else ''
    later = [r for r in todo if not (r['date'] and tomorrow
                                     and r['date'] <= tomorrow)]
    extra = len(todo) - cap
    if extra <= 0 or not later:
        return []
    return [_f('short_todo_list', "To do lists %d; the limit is %d"
               % (len(todo), cap))]


def check_clean_titles(letter, roster) -> list:
    import row_hygiene as rh
    kid_names = _kid_names_for(roster, letter)
    out = []
    for r in letter['rows']:
        t = r['title']
        if not t.strip():
            out.append(_f('clean_titles', 'empty title', r))
        elif _MARKUP_LEAK_RE.search(t):
            out.append(_f('clean_titles', "code in title '%s'" % t[:70], r))
        elif _DANGLING_RE.search(t) or t.endswith('...') or t.endswith('…'):
            out.append(_f('clean_titles', "title cut off '%s'" % t[:70], r))
        else:
            try:
                frag = rh.is_fragment_title(t, kid_names)
            except Exception:  # noqa: BLE001
                frag = False
            if frag:
                out.append(_f('clean_titles', "not a whole phrase '%s'"
                              % t[:70], r))
    return out


_SOURCE_LABELS = ('see email', 'see calendar', 'see the teacher', 'see ')


def check_has_source(letter, roster) -> list:
    out = []
    for r in letter['rows']:
        labels = [t.lower() for _h, t in r['links']]
        if not any(l.startswith('see ') for l in labels):
            out.append(_f('has_source', "'%s' has no source link"
                          % r['title'][:70], r))
    return out


def check_not_empty(letter, roster) -> list:
    if not letter['rows']:
        return [_f('not_empty', 'no rows (%d bytes)' % letter['bytes'])]
    return []


_CHECKS = (
    ('not_empty', check_not_empty),
    ('kid_life_only', check_kid_life_only),
    ('one_fact_one_row', check_one_fact_one_row),
    ('canceled_replaces_live', check_canceled_replaces_live),
    ('todo_under_its_event', check_todo_under_its_event),
    ('nothing_past', check_nothing_past),
    ('right_day_heading', check_right_day_heading),
    ('detail_adds_something', check_detail_adds_something),
    ('kid_pill_is_registered', check_kid_pill_is_registered),
    ('kid_pill_matches_words', check_kid_pill_matches_words),
    ('fits_in_gmail', check_fits_in_gmail),
    ('preheader_in_body', check_preheader_in_body),
    ('canceled_has_its_day', check_canceled_has_its_day),
    ('todo_is_a_task', check_todo_is_a_task),
    ('short_todo_list', check_short_todo_list),
    ('clean_titles', check_clean_titles),
    ('has_source', check_has_source),
)


def score_findings(findings: list) -> int:
    per_rule = {}
    for f in findings:
        per_rule[f['rule']] = per_rule.get(f['rule'], 0) + 1
    points = 0
    for rule, n in per_rule.items():
        n = min(n, MAX_FINDINGS_PER_RULE)
        points += n * (HARD_POINTS if rule_is_hard(rule) else SOFT_POINTS)
    return max(0, 100 - points)


def grade(html: str, subject: str = '', roster=None,
          sent_at: Optional[datetime] = None,
          letter_day: Optional[date] = None,
          local_hour: Optional[float] = None,
          slots=None) -> dict:
    """Grade one finished letter against the standard."""
    try:
        letter = parse(html, sent_at=sent_at, letter_day=letter_day)
    except Exception as e:  # noqa: BLE001
        f = {'rule': 'ungradable', 'hard': True,
             'detail': 'could not read the letter: %s' % e, 'row': None}
        return {'score': 0, 'passes': False, 'hard': 1, 'soft': 0, 'rows': 0,
                'findings': [f], 'standard_version': STANDARD_VERSION}
    findings = []
    for rule, fn in _CHECKS:
        try:
            findings += fn(letter, roster)
        except Exception as e:  # noqa: BLE001
            findings.append({'rule': rule, 'hard': False,
                             'detail': 'check crashed: %s' % e, 'row': None})
        if rule == 'not_empty' and findings:
            break
    if letter['rows']:
        findings += check_subject_in_body(letter, roster, subject)
        findings += check_never_says_clear(letter, roster, subject)
        findings += check_evening_is_about_tomorrow(letter, roster, local_hour)
        findings += check_already_happened(letter, roster, local_hour, slots)
        findings += check_change_leads(letter, roster, subject, local_hour)
        findings += check_highlights_are_real(letter, roster, local_hour)
    hard = sum(1 for f in findings if f['hard'])
    return {
        'score': score_findings(findings),
        'passes': hard == 0,
        'hard': hard,
        'soft': len(findings) - hard,
        'rows': len(letter['rows']),
        'bytes': letter['bytes'],
        'letter_day': letter['letter_day'].isoformat() if letter['letter_day'] else '',
        'findings': findings,
        'standard_version': STANDARD_VERSION,
    }


# ---------------------------------------------------------------------------
# Repair: a letter that breaks a hard rule does not ship as it is.
# ---------------------------------------------------------------------------
#
# Only moves the north star allows (docs/DIGEST_NORTHSTAR.md section 6):
# drop a row that is provably past or provably a second copy, drop the live
# original a cancellation replaces, blank a wrong kid tag, and point the
# subject / preview line at a row that is really there. Nothing that could
# be the last copy of a real kid item is removed, and a row with to-dos
# nested under it is never removed. Anything else is left for the morning
# number. Fail-open: any error returns the letter untouched.

REMOVE_RULES = ('nothing_past', 'canceled_replaces_live',
                'canceled_has_its_day', 'one_fact_one_row',
                'evening_is_about_tomorrow', 'already_happened')
BLANK_PILL_RULES = ('kid_pill_is_registered', 'kid_pill_matches_words')

_SECTION_BLOCK_RE = re.compile(
    r'<!--dn-eyebrow-->(?:<!--[^>]*-->)*<div class="dn-section-heading"[^>]*>'
    r'(.*?)</div>', re.S)
_KID_CELL_RE = re.compile(r'(<td class="dn-kid-cell">)(.*?)(</td>)', re.S)
_TODO_COUNT_RE = re.compile(r'(\d+)(\s*open\b)')


def _has_children(rows, idx):
    return any(r.get('parent') == idx and r.get('nested') for r in rows)


def _children(rows, idx):
    return [r for r in rows if r.get('parent') == idx and r.get('nested')]


_DIV_TAG_RE = re.compile(r'<(/?)div\b', re.I)
_NEST_WRAP_OPEN = '<div style="margin:0 0 0 18px;'


def _div_end(html, start):
    depth = 0
    for m in _DIV_TAG_RE.finditer(html, start):
        if m.group(1):
            depth -= 1
            if depth == 0:
                close = html.find('>', m.end())
                return close + 1 if close >= 0 else m.end()
        else:
            depth += 1
    return None


def _block_span(html, rows, idx):
    """The event row plus the indented block of to-dos under it, when
    every one of those to-dos is about that event (due on or before it,
    or undated). None when a to-do outlives the event."""
    ev = rows[idx]
    kids = _children(rows, idx)
    if not ev.get('span'):
        return None
    if not kids:
        return ev['span']
    for k in kids:
        if k['date'] and ev['date'] and k['date'] > ev['date']:
            return None
    a, b = ev['span']
    pos = b
    while pos < len(html) and html.startswith('<!--', pos):
        close = html.find('-->', pos)
        if close < 0:
            break
        pos = close + 3
    if not html.startswith(_NEST_WRAP_OPEN, pos):
        return None
    end = _div_end(html, pos)
    return (a, end) if end else None


def _pick_duplicate_to_drop(rows, a, b):
    """Of two copies, drop the one with less to say; never one carrying
    nested to-dos. None when neither can go."""
    def weight(r):
        return (0 if r['compact'] else 1, len(r['details']),
                1 if r['kids'] else 0, len(r['title']))
    order = sorted((a, b), key=weight)
    for cand in order:
        if not _has_children(rows, cand['idx']):
            return cand
    return None


def _clean_orphan_headings(html: str) -> str:
    """Drop a section heading (and its "Prepare for" label) that no longer
    has a row under it."""
    marks = list(_SECTION_BLOCK_RE.finditer(html))
    cut = []
    for i, m in enumerate(marks):
        name = _text(m.group(1)).lower()
        if name in ('before you head out', 'worth knowing', 'already done'):
            continue
        end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
        if html.find(_ROW_OPEN, m.end(), end) < 0:
            nxt_sub = _SUBHEAD_RE.match(html, m.end())
            cut.append((m.start(), nxt_sub.end() if nxt_sub else m.end()))
    for a, b in reversed(cut):
        html = html[:a] + html[b:]
    # An orphan "Prepare for" label with no row right after it.
    out, pos = [], 0
    for m in _SUBHEAD_RE.finditer(html):
        after = html[m.end():m.end() + 400]
        if _ROW_OPEN not in after and '<!--dn-mf:' not in after[:40]:
            out.append((m.start(), m.end()))
    for a, b in reversed(out):
        html = html[:a] + html[b:]
    return html


def _fix_todo_count(html: str) -> str:
    m = re.search(r'<div class="dn-section-heading"[^>]*>To do(.*?)</div>',
                  html, re.S)
    if not m:
        return html
    start = m.end()
    nxt = _SECTION_RE.search(html, start)
    end = nxt.start() if nxt else len(html)
    foot = _HIDDEN_FOOTER_RE.search(html, start)
    if foot and foot.start() < end:
        end = foot.start()
    n = html.count(_ROW_OPEN, start, end)
    inner = _TODO_COUNT_RE.sub(lambda mm: '%d%s' % (n, mm.group(2)),
                               m.group(1), count=1)
    return html[:m.start(1)] + inner + html[m.end(1):]


_HL_ITEM_OPEN = '<div style="padding:10px 0;'


def _drop_highlights(html, bad_findings, dropped_titles):
    at = html.find(_HIGHLIGHTS_MARK)
    if at < 0:
        return html, []
    end = html.find(_ROW_OPEN, at)
    for marker in ('<!--dn-sunday-planning-->', '<!--dn-classroom-opening',
                   '<!--dn-eyebrow-->'):
        k = html.find(marker, at + 1)
        if k >= 0 and (end < 0 or k < end):
            end = k
    if end < 0:
        return html, []
    block = html[at:end]
    starts = [m.start() for m in re.finditer(re.escape(_HL_ITEM_OPEN), block)]
    if not starts:
        return html, []
    bad = set()
    for f in bad_findings:
        m = re.search(r"'(.*?)'", f.get('detail') or '')
        if m:
            bad.add(m.group(1)[:70])
    items, actions = [], []
    for i, a in enumerate(starts):
        b = starts[i + 1] if i + 1 < len(starts) else len(block)
        item = block[a:b]
        tm = _ROW_TITLE_RE.search(item)
        title = _text(tm.group(1)) if tm else ''
        gone = (title[:70] in bad or title in dropped_titles or any(
            _sig(title) and _sig(title) <= _sig(d) for d in dropped_titles))
        items.append((a, b, gone))
        if gone:
            actions.append('took "%s" out of the opening box' % title[:60])
    if not actions:
        return html, []
    if all(g for _a, _b, g in items):
        return html[:at] + html[end:], actions
    new_block = block
    for a, b, gone in reversed(items):
        if gone:
            new_block = new_block[:a] + new_block[b:]
    return html[:at] + new_block + html[end:], actions


def _lead_title(letter) -> str:
    for r in letter['rows']:
        if r['nested']:
            continue
        if (r['section'] or '').lower() in ('earlier',):
            continue
        return r['title']
    return ''


def repair(html: str, subject: str, findings: list, roster=None,
           sent_at=None, letter_day=None):
    """Return ``(html, subject, actions)``. ``actions`` names each change
    in plain words; empty when nothing was changed."""
    try:
        letter = parse(html, sent_at=sent_at, letter_day=letter_day)
    except Exception:  # noqa: BLE001
        return html, subject, []
    rows = letter['rows']
    drop, blank, actions = {}, set(), []
    for f in findings:
        if not f.get('hard'):
            continue
        ref = f.get('row') or {}
        idx = ref.get('idx')
        if f['rule'] in REMOVE_RULES and isinstance(idx, int) and idx < len(rows):
            target = rows[idx]
            if f['rule'] == 'one_fact_one_row':
                # The finding names the second copy; find its twin by title.
                pair = f.get('pair') or []
                if len(pair) != 2 or not all(
                        isinstance(p, int) and p < len(rows) for p in pair):
                    continue
                if pair[0] in drop or pair[1] in drop:
                    continue      # one copy of this group already goes
                twin = rows[pair[0]]
                target = _pick_duplicate_to_drop(rows, twin, target)
                if target is None:
                    continue
            if not target.get('span'):
                continue
            if _has_children(rows, target['idx']):
                if f['rule'] not in ('nothing_past', 'evening_is_about_tomorrow',
                                     'already_happened'):
                    continue
                if _block_span(html, rows, target['idx']) is None:
                    continue
            drop[target['idx']] = f['rule']
        elif f['rule'] in BLANK_PILL_RULES and isinstance(idx, int) and idx < len(rows):
            blank.add(idx)
    # Never empty the letter.
    if drop and len(drop) >= len(rows):
        drop = {}
    edits = []
    # A dropped event takes its own to-dos with it.
    for idx in list(drop):
        for child in _children(rows, idx):
            drop.pop(child['idx'], None)
    if drop and len(drop) + sum(len(_children(rows, i)) for i in drop) >= len(rows):
        drop = {}
    for idx, rule in drop.items():
        a, b = (_block_span(html, rows, idx) if _has_children(rows, idx)
                else rows[idx]['span'])
        # Take the render-manifest marker that sits just before the row.
        pre = html.rfind('<!--dn-mf:', max(0, a - 60), a)
        if pre >= 0 and html.find('-->', pre, a) == a - 3:
            a = pre
        edits.append((a, b, ''))
        actions.append('dropped "%s" (%s)' % (rows[idx]['title'][:60], rule))
    for idx in blank - set(drop):
        span = rows[idx].get('span')
        if not span:
            continue
        a, b = span
        chunk = html[a:b]
        nested_at = chunk.find(_ROW_OPEN, 1)
        own_end = a + (nested_at if nested_at > 0 else len(chunk))
        m = _KID_CELL_RE.search(html, a, own_end)
        if m:
            edits.append((m.start(2), m.end(2), ''))
            actions.append('blanked the kid tag on "%s"' % rows[idx]['title'][:60])
    out = html
    for a, b, new in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:a] + new + out[b:]
    if drop:
        out = _clean_orphan_headings(out)
        out = _fix_todo_count(out)
    # Opening-box entries that name nothing real, or something already
    # past, leave the box; an empty box loses its heading.
    bad_hl = [f for f in findings
              if f.get('hard') and f['rule'] == 'highlights_are_real']
    dropped_titles = {rows[i]['title'] for i in drop}
    if bad_hl or dropped_titles:
        out, hl_actions = _drop_highlights(out, bad_hl, dropped_titles)
        actions += hl_actions
    new_subject = subject
    try:
        fixed = parse(out, sent_at=sent_at, letter_day=letter_day)
    except Exception:  # noqa: BLE001
        return html, subject, []
    # The subject and preview line are judged on the letter as repaired: a
    # line that named a dropped row now names a ghost.
    rules = {f['rule'] for f in findings if f.get('hard')}
    rules |= {f['rule'] for f in check_preheader_in_body(fixed, roster)}
    rules |= {f['rule'] for f in check_subject_in_body(fixed, roster, subject)}
    lead = _lead_title(fixed)
    change = next((f.get('lead') for f in findings
                   if f.get('rule') == 'change_leads' and f.get('lead')), '')
    if change:
        stamp = _SUBJECT_DATE_RE.search(subject or '')
        new_subject = 'DailyNest: %s%s' % (change, stamp.group(0) if stamp else '')
        actions.append('subject now leads with the change "%s"' % change[:60])
    elif 'subject_in_body' in rules and lead:
        stamp = _SUBJECT_DATE_RE.search(subject or '')
        new_subject = 'DailyNest: %s%s' % (lead, stamp.group(0) if stamp else '')
        actions.append('subject now names "%s"' % lead[:60])
    if 'preheader_in_body' in rules and lead:
        m = _PREHEADER_RE.search(out)
        if m:
            out = out[:m.start(1)] + _htmllib.escape(lead) + out[m.end(1):]
            actions.append('preview line now names "%s"' % lead[:60])
    return out, new_subject, actions


def enforce(html: str, subject: str = '', roster=None, sent_at=None,
            letter_day=None, local_hour=None, slots=None):
    """Grade, repair what the rules know how to repair, grade again.

    Returns ``(html, subject, before, after, actions)``. The repaired
    letter is used only when it breaks fewer hard rules and still has
    rows; otherwise the original comes back untouched with after=None."""
    before = grade(html, subject, roster, sent_at=sent_at,
                   letter_day=letter_day, local_hour=local_hour, slots=slots)
    if before['passes']:
        return html, subject, before, None, []
    try:
        new_html, new_subject, actions = repair(
            html, subject, before['findings'], roster, sent_at=sent_at,
            letter_day=letter_day)
    except Exception:  # noqa: BLE001
        return html, subject, before, None, []
    if not actions:
        return html, subject, before, None, []
    after = grade(new_html, new_subject, roster, sent_at=sent_at,
                  letter_day=letter_day, local_hour=local_hour, slots=slots)
    if after['rows'] and after['hard'] < before['hard']:
        return new_html, new_subject, before, after, actions
    return html, subject, before, None, []


def enforce_enabled() -> bool:
    """LETTER_STANDARD_ENFORCE kill switch, unset = ON. Set 0 to grade and
    record every letter but change none of them."""
    import os
    v = (os.environ.get('LETTER_STANDARD_ENFORCE') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def fold_same_fact(rows, kind, kid_names=(), org_names=()):
    """The one_fact_one_row rule applied to the rows a renderer is about to
    print. Returns ``(kept, dropped_pairs)``. Keeps the copy with more to
    say (a source email, a longer description, a named kid); never drops a
    hand-checked row; the list order is kept. Same comparator as the
    grader, so a letter drawn from ``kept`` passes the rule."""
    import row_hygiene as rh
    items = [r for r in (rows or []) if isinstance(r, dict)]

    def weight(r):
        return (1 if (r.get('source_email_id') or r.get('gmail_id')
                      or r.get('_source_gmail_id')) else 0,
                len(str(r.get('description') or '')),
                1 if str(r.get('child') or '').strip() else 0,
                len(str(r.get('title') or r.get('task') or '')))

    dropped_ids, pairs = set(), []
    for i in range(len(items)):
        if id(items[i]) in dropped_ids:
            continue
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            if id(b) in dropped_ids or id(a) in dropped_ids:
                continue
            try:
                same = (rh.are_duplicates(a, b, kind, kid_names, org_names)
                        and _html_twins(a, b, kid_names, org_names))
            except Exception:  # noqa: BLE001
                same = False
            if not same:
                continue
            keep, gone = (a, b) if weight(a) >= weight(b) else (b, a)
            if rh.is_curated(gone):
                if rh.is_curated(keep):
                    continue
                keep, gone = gone, keep
            # "Mason: picture day" folded into the school's own
            # "PS 267: Picture Day": the survivor keeps the kid the other
            # row named (Jordan Kafenbaum 2026-10-04), the detail sentences
            # only the other row had ("Light blue background"), and the
            # other row's own words as the evidence the kid-tag rule needs
            # to keep that name on the pill.
            rh.absorb_twin(keep, gone, kind, org_names=org_names)
            dropped_ids.add(id(gone))
            pairs.append((gone, keep))
    kept = [r for r in (rows or []) if id(r) not in dropped_ids]
    return kept, pairs


def fold_undated_into_dated(events, kid_names=(), org_names=()):
    """An undated event that is the same fact as a dated row folds into the
    dated row (founder 2026-10-06: "we should know those dates"). The
    comparator is ``row_hygiene.undated_twin_of_dated``; the dated row stays
    and takes the longer description (``absorb_twin``). ONE dated twin
    only: if more than one dated row qualifies (two days, or two same-day
    meetings at different times) the occurrence is ambiguous and the
    undated row is left alone (it prints under "Also mentioned", never
    dropped). Returns ``(events, [(gone, kept)])``."""
    import row_hygiene as rh
    events = list(events or [])
    # A published-calendar row is never the survivor here: it is a day of
    # one school's calendar, and whether an undated closure belongs to it is
    # decided by school (fold_undated_closure_into_calendar), not by words.
    dated = [e for e in events
             if isinstance(e, dict) and rh.row_date(e, 'event')
             and not rh.is_published_calendar_row(e)]
    undated = [e for e in events
               if isinstance(e, dict) and not rh.row_date(e, 'event')
               and not rh.is_curated(e)]
    if not dated or not undated:
        return events, []
    gone, pairs = set(), []
    for row in undated:
        twins = [d for d in dated
                 if rh.undated_twin_of_dated(row, d, 'event', kid_names,
                                             org_names)]
        if len(twins) != 1:
            continue
        rh.absorb_twin(twins[0], row, 'event', org_names=org_names)
        gone.add(id(row))
        pairs.append((row, twins[0]))
    return [e for e in events if id(e) not in gone], pairs


def _closure_title(row):
    """The row's title with the closure words the published calendar's own
    titles carry; a title that only says it in its detail line ("Fall
    Recess", detail "School closed through 11/29") is read as closed."""
    import school_calendar as sc
    title = str((row or {}).get('title') or '').strip()
    if sc._PUBLISHED_CLOSURE_RE.search(title):
        return title
    detail = str((row or {}).get('description') or '').strip()
    if detail and sc._PUBLISHED_CLOSURE_RE.search(detail):
        return title + ' - school closed'
    return title


def _calendar_key_of(row):
    return (row.get('_school_calendar_key') or row.get('school_calendar_key')
            or row.get('school_key') or '')


def _calendar_name_of(row):
    return str(row.get('school_name') or row.get('location') or '').strip()


def _roster_school_keys(row, children):
    """The school keys of the kids a row names; every registered school
    when it names none."""
    import school_calendar as sc
    from row_hygiene import kid_set
    named = kid_set(str((row or {}).get('child') or ''))
    keys, every = set(), set()
    for child in children or []:
        key = sc.school_key(str((child or {}).get('school') or ''))
        if not key:
            continue
        every.add(key)
        first = str((child or {}).get('name') or '').strip().lower().split()
        if first and first[0] in named:
            keys.add(key)
    return keys or every


# The neutral group at the end of the events for a row nothing proves a day
# for (never "Date to confirm", never under a time heading).
ALSO_MENTIONED_HEADING = 'Also mentioned'

_END_CUES = ('through', 'thru', 'until', 'till', 'to')


def _stated_last_days(row, anchor_day):
    """The last day(s) an undated row already states for itself: its own
    ``end_date``, and any end its title or detail gives ("closed through
    11/29", "Nov 25-29"), read with ``date_reader`` only. ``anchor_day``
    (the calendar candidate's first day) settles a year-less date. Empty
    when the row states no end."""
    import date_reader
    out = set()
    own = str((row or {}).get('end_date') or '').strip()[:10]
    if own:
        out.add(own)
    try:
        anchor = date.fromisoformat(str(anchor_day)[:10])
    except (TypeError, ValueError):
        anchor = None
    text = ' . '.join(str((row or {}).get(k) or '')
                      for k in ('title', 'description'))
    if not text.strip() or anchor is None:
        return out
    ranged = date_reader.parse_range(text, anchor=anchor)
    if ranged:
        out.add(ranged[1])
    for hit in date_reader.find_dates(text, anchor=anchor):
        before = text[:hit['start']].split()
        if before and before[-1].lower().strip(',;:') in _END_CUES:
            out.add(hit['date'])
    return out


def fold_undated_closure_into_calendar(events, calendar_rows, children=()):
    """An undated school closure whose published-calendar row has dates.

    "Fall Recess - school closed" with no day, detail "closed through 11/29",
    beside the school's published calendar row Nov 25 to 29 (founder
    2026-10-06). Reuses the calendar's own matching: ``school_calendar``'s
    strict published-closure title test and its school identity helpers, no
    word list of its own. Both rows have to be closures of the SAME school
    (the calendar row's school is one of the kids' schools the row names, or
    of every registered school when it names none) with agreeing kids, and
    exactly one upcoming calendar span may match. Then:

    - the calendar row is one of the letter's own ``events``: the undated
      row folds into it and leaves;
    - it is not (a stored calendar row read from the store): the undated
      row takes the calendar's dates IN PLACE (same row object) and stays
      one row.

    A date is never guessed from the undated row's own words. A last day the
    row already states (an ``end_date``, or "through Nov 29" read by
    ``date_reader``) is a known partial date: the calendar span's last day
    has to be that same day, or the row neither folds nor takes dates and
    stays as it was. A row that folds into the letter's calendar row hands
    over any detail that row does not already say (``absorb_twin``:
    "Aftercare remains open until 6 PM"). Returns
    ``(events, [(gone, kept)])``."""
    import school_calendar as sc
    import row_hygiene as rh
    events = list(events or [])
    org_names = rh.org_names_from_children(children)
    pool = [c for c in calendar_rows or []
            if isinstance(c, dict) and rh.row_date(c, 'event')]
    undated = [e for e in events
               if isinstance(e, dict) and not rh.row_date(e, 'event')
               and not rh.is_curated(e)]
    if not pool or not undated:
        return events, []
    gone, pairs = set(), []
    for row in undated:
        title = _closure_title(row)
        if not sc._PUBLISHED_CLOSURE_RE.search(title):
            continue
        schools = _roster_school_keys(row, children)
        if not schools:
            continue
        kids = rh.kid_set(str(row.get('child') or ''))
        found = []
        for cal in pool:
            key = _calendar_key_of(cal)
            if not key or sc.school_key(key) not in schools:
                continue
            if not sc._published_closure_titles_match(
                    title, str(cal.get('title') or ''), _calendar_name_of(cal)):
                continue
            audience = cal.get('_school_calendar_children')
            if kids and isinstance(audience, list) and audience:
                if not kids <= rh.kid_set(','.join(audience)):
                    continue
            found.append(cal)
        spans = {(rh.row_date(c, 'event'), str(c.get('end_date') or '')[:10])
                 for c in found}
        if len(spans) != 1:
            continue
        cal = found[0]
        stated = _stated_last_days(row, rh.row_date(cal, 'event'))
        cal_last = (str(cal.get('end_date') or '')[:10]
                    or rh.row_date(cal, 'event'))
        if stated and stated != {cal_last}:
            # The row already says when it ends and the calendar says
            # otherwise (11/29 against 11/27): neither is taken on faith.
            continue
        if any(cal is e for e in events):
            rh.absorb_twin(cal, row, 'event', org_names=org_names)
            gone.add(id(row))
            pairs.append((row, cal))
        else:
            # Takes the calendar's dates in place (same row object, same
            # place in the letter); nothing is guessed from its own words.
            row['date'] = rh.row_date(cal, 'event')
            end = str(cal.get('end_date') or '')[:10]
            if end and end != row['date']:
                row['end_date'] = end
            row['_date_from_calendar'] = True
    return [e for e in events if id(e) not in gone], pairs


def undated_fold_enabled() -> bool:
    """Kill switch UNDATED_FOLD, unset = ON for every family, `0` = the old
    letter (undated events under "Date to confirm", never folded)."""
    raw = str(os.environ.get('UNDATED_FOLD') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def one_fact_one_row(events, actions, kid_names=(), org_names=()):
    """Every render-time "say it once" pass, in the order the one-brain
    renderer runs them, on exactly the rows about to print. Returns
    ``(events, actions, dropped_pairs)``, each pair ``(gone, kept)``.

    ONE place, used by the renderer and by the answer key
    (tests/test_letter_answer_key.py), so the key always tests what parents
    get: a new pass added here is checked against every saved letter the
    next time anyone changes the code."""
    import row_hygiene as rh
    events = list(events or [])
    actions = list(actions or [])
    events, canceled = rh.drop_canceled_originals(events, kid_names, org_names)
    events, copies = rh.drop_calendar_copies(events, kid_names, org_names)
    events, twin_spans = rh.drop_duplicate_calendar_spans(
        events, kid_names, org_names)
    events, span_days = rh.drop_days_inside_published_span(
        events, kid_names, org_names)
    events, stale_times = rh.drop_superseded_times(events, kid_names, org_names)
    events, run_days = rh.merge_consecutive_closure_days(
        events, kid_names, org_names)
    # A break written one row per day is one span only now: the calendar's
    # own copy of it can be recognised (family-50's "MEA, no school" beside
    # "MEA - no school, Kid Zone closed" on the same two days).
    events, late_copies = rh.drop_calendar_copies(events, kid_names, org_names)
    dropped = (list(canceled) + list(copies) + list(twin_spans)
               + list(span_days) + list(stale_times) + list(run_days)
               + list(late_copies))
    # An undated event that is the same fact as a dated row folds into the
    # dated row (founder 2026-10-06: "we should know those dates").
    try:
        if undated_fold_enabled():
            events, undated_twins = fold_undated_into_dated(
                events, kid_names, org_names)
            dropped += list(undated_twins)
    except Exception as e:  # noqa: BLE001  the earlier passes still stand
        print(f'[one-brain] undated fold skipped (non-fatal): {e}')
    try:
        if enforce_enabled():
            folded_events, ev_twins = fold_same_fact(
                events, 'event', kid_names, org_names)
            folded_actions, ac_twins = fold_same_fact(
                actions, 'action', kid_names, org_names)
            events, actions = folded_events, folded_actions
            dropped += list(ev_twins) + list(ac_twins)
    except Exception as e:  # noqa: BLE001  the earlier passes still stand
        print(f'[one-brain] standard fold skipped (non-fatal): {e}')
    # The same row on more than one date (founder 2026-10-09): a weekly
    # class prints once, a to-do written on two dates prints once, and the
    # kept row says the other dates. Exact titles only.
    try:
        events, weekly = rh.collapse_weekly_series(events, kid_names, org_names)
        actions, todo_dates = rh.fold_same_todo_dates(actions, kid_names, org_names)
        dropped += list(weekly) + list(todo_dates)
    except Exception as e:  # noqa: BLE001  the earlier passes still stand
        print(f'[one-brain] same-row-other-date fold skipped (non-fatal): {e}')
    # Measurement only (row_origin.py): every row a pass above dropped
    # leaves its origin on the row that replaced it. Idempotent, so a pass
    # that already recorded it (absorb_twin) changes nothing here.
    try:
        import row_origin
        for gone, kept in dropped:
            row_origin.merge_origin(kept, gone)
    except Exception:  # noqa: BLE001
        pass
    return events, actions, dropped
