"""The fixed exam for the verified reader (verified_reader.py).

Astra's review of PR 706 (Oct 29): "Build the fixed exam before starting the
observation period. Recheck every answer against the original email, its
year and its later updates... A higher total score must never compensate for
a new wrong date or a lost obligation." This is that exam.

What it is, in plain words:

* ``tests/fixtures/verified_reader_exam/*.json`` holds invented families and
  invented school emails, grouped into multi-day scenarios. Nothing in them
  is a real name, address or customer sentence (every sender ends in
  ``.example``).
* Each day lists the emails that arrive, the answer the model is RECORDED as
  giving (in the reader's real answer schema, with ``email:ID`` and
  ``item:KEY`` standing in for the M- and I-labels the prompt assigns), and
  at least one WRONG-BUT-TEMPTING answer variant (the party day given as the
  RSVP deadline, a "not cancelled" read as cancelled ...). No model is
  called.
* The exam runs each day through the real reader path: ``run_step`` (real
  checks, real store, real aging, real cursor), then the real renderer in
  strict shadow against a write-refusing database, exactly as
  ``verified_reader`` does it. It then reads the FINAL HTML (never the
  plain-text twin, never the store) with its own parser, so it does not
  borrow the reader's own checker.
* ``answer key``: for each day, the rows that must be in the final HTML (title
  words, the date shown in the row heading or "date to confirm", the
  calendar-link date, the clock time, the kid) and the rows that must NOT be.
  Every expected fact carries ``because``: the email id and the exact
  sentence that justifies it. The exam first checks that each sentence is
  really in that email. A fact whose proof cannot be found is UNGRADED and
  the exam cannot pass with it; missing evidence is never a pass.
* A wrong answer variant is run on a copy of the day, replayed from the start
  on a fresh store. The wrong fact must not reach the letter. A variant may
  end with the item shown as "date to confirm" (the safe downgrade) but never
  with the wrong date, a lost item or another family's words.

The verdict is not a score. ANY wrong date, wrong time, lost item, item that
must not appear, or leak from another family fails the exam, whatever the
rest scored. "Date to confirm where the email gave a certain date" is counted
and shown apart (it is a lost fact, not a wrong one) and fails the correct
answer path but is allowed on a variant run, where the reader was handed bad
words and refusing them is the right answer.

    python verified_reader_exam.py           # plain-English scoreboard
    python verified_reader_exam.py --json    # the same, as JSON
    python verified_reader_exam.py -v        # every expectation, pass or fail

Nothing here sends, reads a real inbox, calls a model, or touches the
production database: every run uses its own temporary SQLite file.
"""
from __future__ import annotations

import contextlib
import copy
import glob
import html as _html
import io
import json
import os
import re
import sys
import tempfile
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE_DIR = os.path.join(HERE, 'tests', 'fixtures', 'verified_reader_exam')

# Things only a fresh run needs: the letter's optional extras are off so the
# exam reads the reader's rows and nothing else (the test suite's conftest
# sets the same ones).
_ENV = {
    'CLEAN_LETTER': '0', 'SINCE_YESTERDAY': '0', 'TOMORROW_PREP': '0',
    'REMINDER_MEMORY_ENABLED': '0', 'SAME_FACT_JUDGE_ENABLED': '0',
    'DATE_SECOND_READ': '0', 'MORNING_NOTE': '0', 'SCHOOL_CALENDAR_LOOKUP': '0',
    'WEATHER_LINE_ENABLED': '0', 'SCHEDULER_DISABLED': '1',
}

# Failure classes. Any count above zero in the first group fails the exam.
HARD_FAILS = ('missing', 'wrong_date', 'wrong_time', 'wrong_kid', 'forbidden_shown', 'leak',
              'text_wrong', 'extra_model_calls', 'run_error')
SOFT_FAILS = ('uncertain_should_be_certain',)
SIDE_NOTES = ('downgraded_on_variant', 'flagged_on_variant')


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def load_scenarios(directory=None):
    out = []
    for path in sorted(glob.glob(os.path.join(directory or FIXTURE_DIR, 'scenario_*.json'))):
        with open(path, encoding='utf-8') as fh:
            sc = json.load(fh)
        sc['_file'] = os.path.basename(path)
        out.append(sc)
    return out


def load_known_failing(directory=None):
    """{"scenario/dayN[/variant]": "why the current reader fails it"}: cases
    the current reader is known to fail, kept with their reasons. The
    expected answers are never changed to fit the reader."""
    path = os.path.join(directory or FIXTURE_DIR, 'known_failing.json')
    if not os.path.exists(path):
        return {}
    with open(path, encoding='utf-8') as fh:
        return dict(json.load(fh))


def _norm(text):
    text = _html.unescape(str(text or '')).replace('’', "'").replace('‘', "'")
    return re.sub(r'\s+', ' ', text).strip().lower()


def _emails_by_id(scenario):
    out = {}
    for day in scenario.get('days') or []:
        for em in day.get('emails') or []:
            out[(day['family'], em['id'])] = em
    return out


def _because_list(exp):
    b = exp.get('because')
    if isinstance(b, dict):
        return [b]
    return list(b or [])


def ungraded_reasons(scenario):
    """Every expectation must say which email and which exact sentence
    justifies it, and that sentence must be in that email. Anything else is
    ungraded (the exam cannot pass while one exists)."""
    emails = _emails_by_id(scenario)
    reasons = []
    for di, day in enumerate(scenario.get('days') or []):
        exps = list(day.get('expect') or []) + list(day.get('expect_absent') or [])
        for var in (day.get('reader') or {}).get('variants') or []:
            exps += list(var.get('expect') or []) + list(var.get('expect_absent') or [])
        for exp in exps:
            where = f"{scenario['id']} day {di + 1} {exp.get('item') or exp.get('title_has')}"
            because = _because_list(exp)
            if not because:
                reasons.append(f'{where}: no "because" (email and sentence)')
                continue
            for b in because:
                if b.get('parent_action'):
                    # the app's own record (a Done or Hide the parent tapped), listed on the day
                    ok = any(a.get('what') == b['parent_action'] and _norm(a.get('title')) == _norm(b.get('title'))
                             for a in day.get('parent_actions') or [])
                    if not ok:
                        reasons.append(f"{where}: no parent action {b['parent_action']!r} for {b.get('title')!r} on that day")
                    continue
                # Evidence is family-scoped: an email that exists only in ANOTHER
                # family's mailbox proves nothing for this family's letter.
                em = emails.get((day['family'], b.get('email')))
                if em is None:
                    other = sorted(fam for (fam, eid) in emails if eid == b.get('email'))
                    why = (f"only in family {other[0]!r}'s mailbox, not {day['family']!r}'s" if other
                           else 'it does not exist')
                    reasons.append(f"{where}: because names an email that is not in this family's mailbox "
                                   f"({b.get('email')}: {why})")
                    continue
                hay = _norm(em.get('subject')) + ' || ' + _norm(em.get('body'))
                if not b.get('sentence') or _norm(b['sentence']) not in hay:
                    reasons.append(f"{where}: the sentence is not in {b.get('email')}: {b.get('sentence')!r}")
        for var in (day.get('reader') or {}).get('variants') or []:
            if not var.get('why'):
                reasons.append(f"{scenario['id']} day {di + 1} variant {var.get('name')}: no reason given")
        if day.get('expect') is None:
            reasons.append(f"{scenario['id']} day {di + 1}: no answer key")
    return reasons


# ---------------------------------------------------------------------------
# The world the reader runs in
# ---------------------------------------------------------------------------

class _ExamDb:
    """Users and kids for the families in a scenario; every other read is
    empty and every write is a no-op (the renderer is handed a write-refusing
    wrapper on top of this anyway)."""

    def __init__(self, families):
        self.families = families

    def get_user(self, uid):
        f = self.families.get(str(uid))
        if not f:
            return None
        return {'id': f['user_id'], 'email': f['email'], 'timezone': f.get('timezone', 'America/New_York'),
                'is_active': 1, 'display_name': f.get('name', 'Parent')}

    def get_user_by_email(self, email):
        for f in self.families.values():
            if f['email'] == email:
                return self.get_user(f['user_id'])
        return None

    def get_user_children(self, uid):
        f = self.families.get(str(uid))
        return list(f['children']) if f else []

    def get_user_digest_history(self, uid, limit=1):
        return []

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *a, **k: ([] if name.startswith(('get_', 'list_')) else None)


def _local_dt(text, tz):
    return datetime.fromisoformat(text).replace(tzinfo=tz)


def _gmail_row(em, tz):
    row = {'gmail_id': em['id'], 'thread_id': em.get('thread') or em['id'], 'sender': em['from'],
           'subject': em['subject'], 'body': em['body'],
           'received_at': str(int(_local_dt(em['sent'], tz).timestamp() * 1000))}
    attach = em.get('attach')
    if attach == 'extraction_failed':
        row['pdf_extraction_failed'] = True
        row['has_pdf'] = True
    elif attach == 'no_text':
        row['pdf_no_text'] = True
        row['has_pdf'] = True
    elif attach == 'pending':
        row['attachment_extraction_status'] = 'pending'
        row['has_pdf'] = True
    return row


_MSG_HEADER = re.compile(
    r'===== (M\d+) \[\w+\] \| thread T\d+ \| Sent \w{3} (\d{4}-\d\d-\d\d) (\d{1,2}:\d\d [AP]M) .*?'
    r'\| From: .*? \| Subject: (.*?) \| attachments:')
_ITEM_LINE = re.compile(r'^(I\d+) \| (?:event|todo) \| (.+?) \| (?:kid=|status=)', re.M)


class _Family:
    """One family's running state: its mailbox, the key -> item id map the
    recorded answers use, and the reader's prompts."""

    def __init__(self, spec):
        self.spec = spec
        self.uid = spec['user_id']
        self.email = spec['email']
        self.tz = ZoneInfo(spec.get('timezone', 'America/New_York'))
        self.keys = {}          # answer key -> stored item id
        self.mailbox = {}       # email id -> gmail row (everything delivered so far)
        self.calls = 0
        self.prompts = []
        self.notes = []         # harness notes (an entry that could not be placed)

    def fetch_original(self, gid):
        return self.mailbox.get(gid)


def _label_for_email(prompt, em, tz):
    when = _local_dt(em['sent'], tz)
    day = when.strftime('%Y-%m-%d')
    clock = f"{when.hour % 12 or 12}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"
    hits = [m.group(1) for m in _MSG_HEADER.finditer(prompt)
            if m.group(2) == day and m.group(3) == clock and _norm(m.group(4)) == _norm(em['subject'])]
    return hits[0] if hits else None


def _translate(answer, prompt, fam, store, emails_by_id):
    """The recorded answer -> the reader's real schema. ``email:ID`` becomes
    the M-label the prompt gave that email, ``item:KEY`` the I-label of the
    stored item that key names. An entry that points at something the prompt
    did not show is dropped and noted (the reader would have had nothing to
    point at either)."""
    titles = {}
    for m in _ITEM_LINE.finditer(prompt):
        titles.setdefault(_norm(m.group(2)), m.group(1))

    def resolve(val):
        if not isinstance(val, str):
            return val
        if val.startswith('email:'):
            em = emails_by_id.get(val[6:])
            return _label_for_email(prompt, em, fam.tz) if em else None
        if val.startswith('item:'):
            iid = fam.keys.get(val[5:])
            it = (store.get('items') or {}).get(iid) if iid else None
            return titles.get(_norm(it.get('title'))) if it else None
        return val

    def walk(node):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k == 'key':
                    continue
                nv = walk(v)
                if nv is _DROP:
                    return _DROP
                out[k] = nv
            return out
        if isinstance(node, list):
            out = []
            for v in node:
                nv = walk(v)
                if nv is not _DROP:
                    out.append(nv)
            return out
        r = resolve(node)
        if r is None and isinstance(node, str) and node.startswith(('email:', 'item:')):
            fam.notes.append(f'{node}: not shown to the reader, entry dropped')
            return _DROP
        return r

    return walk(answer)


_DROP = object()


def _place_new_items(fam, answer, before_ids, after_store):
    """Remember which stored item each ``key`` in the answer became."""
    created = [iid for iid in (after_store.get('items') or {}) if iid not in before_ids]
    taken = set()
    for a in (answer or {}).get('items') or []:
        key = a.get('key')
        if not key or a.get('action') not in ('new', 'same_as'):
            continue
        want = _norm(a.get('title'))
        pick = None
        for iid in created:
            if iid in taken:
                continue
            if _norm(after_store['items'][iid].get('title')) == want:
                pick = iid
                break
        if pick is None:
            for iid in created:
                if iid in taken:
                    continue
                have = _norm(after_store['items'][iid].get('title'))
                if want and (want in have or have in want):
                    pick = iid
                    break
        if pick:
            taken.add(pick)
            fam.keys[key] = pick


# ---------------------------------------------------------------------------
# Reading the final HTML (the exam's own parser)
# ---------------------------------------------------------------------------

_MON = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
_MD = re.compile(r'\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b', re.I)


def _plain(fragment):
    return re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', ' ', fragment or ''))).strip()


def read_letter(html):
    """The rows a parent sees, read only from the final HTML:
    [{title, label, shown, cal, text}]. ``shown`` is the (month, day) in the
    row's date heading (None = no date shown), ``cal`` the day in its
    calendar link (None = no link), ``text`` all the row's visible words."""
    rows = []
    for seg in (html or '').split('<table class="dn-row"')[1:]:
        cut = min([i for i in (seg.find(mk) for mk in
                               ('<!--dn-eyebrow-->', '<div class="dn-section-heading"',
                                '<div style="border-top:1px solid')) if i >= 0] or [len(seg)])
        seg = seg[:cut]
        seg = seg.split('>', 1)[1] if '>' in seg else seg
        t = re.search(r'<div class="dn-row-title">(.*?)</div>', seg, re.S)
        title = _plain(re.sub(r'<span class="dn-row-time">.*?</span>', '', t.group(1), flags=re.S)) if t else ''
        d = re.search(r'<div class="dn-row-date">(.*?)</div>', seg, re.S)
        label = _plain(d.group(1)) if d else ''
        mm = _MD.search(label)
        shown = (_MON[mm.group(1).lower()[:3]], int(mm.group(2))) if mm else None
        cm = re.search(r'calendar\.google\.com[^"\']*?[?&;]dates=(\d{8})(?:T(\d{4,6}))?'
                       r'(?:(?:/|%2F)(\d{8})(?:T(\d{4,6}))?)?', seg.replace('&amp;', '&'))
        cal = (int(cm.group(1)[4:6]), int(cm.group(1)[6:8])) if cm else None
        cal_full = _ymd(cm.group(1)) if cm else None
        cal_end = _ymd(cm.group(3)) if cm and cm.group(3) else None
        rows.append({'title': title, 'label': label, 'shown': shown, 'cal': cal, 'cal_full': cal_full,
                     'cal_end': cal_end, 'cal_start_t': (cm.group(2) or None) if cm else None,
                     'cal_end_t': (cm.group(4) or None) if cm else None, 'text': _plain(seg)})
    return rows


def _ymd(compact):
    """'20261104' -> date(2026, 11, 4), or None."""
    try:
        return date(int(compact[:4]), int(compact[4:6]), int(compact[6:8]))
    except (TypeError, ValueError):
        return None


def _md_of(iso):
    d = date.fromisoformat(iso)
    return (d.month, d.day)


def _find_rows(rows, title_has, kid=None):
    want = [w for w in re.findall(r"[a-z0-9']+", _norm(title_has))]
    hits = []
    for r in rows:
        low = _norm(r['title'])
        if want and all(w in low for w in want):
            hits.append(r)
    # the closest title first ("fall concert" is "Fall Concert", not "Fall Concert dress rehearsal")
    return sorted(hits, key=lambda r: len(r['title']))


_DATE_UNSURE_RE = re.compile(r'(?:date|day|deadline) to confirm|date not announced|date tbd', re.I)


def _date_state(row):
    """What the row says about its day: ('day', (m, d)), 'to_confirm' or 'none'."""
    if row['shown']:
        return 'day'
    return 'to_confirm' if _DATE_UNSURE_RE.search(row['text']) else 'none'


_Interval = namedtuple('_Interval', 'all_day start end')


def _expected_interval(first, last, want):
    """The calendar interval the answer key's own facts give, worked out HERE
    and not by importing calendar_dates.calendar_interval: the exam grades the
    production helper, so it may not ask the helper for the answer (a helper
    that shortens a camp would then agree with itself). The rules, from
    Google Calendar's own all-day convention and the product's decisions:

      * no start clock: an all-day span from `first` through the day AFTER the
        last day (Google's all-day end is exclusive); no last day is one day.
      * a start clock and a later last DATE: the same all-day span (a clock on
        the first day does not make a five-day camp a one-hour event).
      * a start clock and no later last day: a timed event, one hour long.

    `first` is a date, `last` an ISO date string or '', `want` minutes since
    midnight or None. Returns (all_day, start, end); an all-day start and end
    are ISO dates, a timed one is a datetime pair."""
    end_day = date.fromisoformat(last) if last else first
    if end_day < first:
        end_day = first
    if want is None or end_day > first:
        return _Interval(True, first.isoformat(), (end_day + timedelta(days=1)).isoformat())
    start = datetime.combine(first, datetime.min.time()) + timedelta(minutes=want)
    return _Interval(False, start, start + timedelta(hours=1))


def _calendar_interval_problem(exp, row, days_ok):
    """The "+ Calendar" link must equal, exactly, the interval the answer key's
    own facts give, computed independently of the production helper by
    `_expected_interval` above. Google's all-day end is exclusive, so
    a Nov 2-6 camp is 20261102/20261107 whether or not it has a start clock
    (a start clock with only a last DATE is the same all-day span), and a
    single day Nov 2 is 20261102/20261103. A timed single-day item is its
    clock plus the renderer's one default hour. A one-hour link on the first
    day of a multi-day camp, an all-day item swapped for a timed link, a short
    or long end and a missing end all fail."""
    cs, ce = row.get('cal_full'), row.get('cal_end')
    if cs is None or not days_ok:
        return ''
    if ce is None:
        return f'the calendar link starts {cs.isoformat()} and has no end day'
    first = date.fromisoformat(exp['date']) if exp.get('date') else cs
    last = exp.get('end') or ''
    want = _clock_of(exp.get('link_time') or exp.get('time_has') or '')
    iv = _expected_interval(first, last, want)
    st, et = row.get('cal_start_t'), row.get('cal_end_t')
    if iv.all_day:
        if st is not None or et is not None:
            return f'the calendar link is timed, not the all-day {iv.start} to {iv.end}'
        if cs.isoformat() != iv.start or ce.isoformat() != iv.end:
            return f'the calendar link runs {cs.isoformat()} to {ce.isoformat()}, not {iv.start} to {iv.end}'
        return ''
    sm, em = _hhmm(st), _hhmm(et)
    if sm is None or em is None:
        return f'the calendar link is an all-day span, not the timed {iv.start}'
    got_s = datetime.combine(cs, datetime.min.time()) + timedelta(minutes=sm)
    got_e = datetime.combine(ce, datetime.min.time()) + timedelta(minutes=em)
    want_s = datetime.combine(first, datetime.min.time()) + timedelta(minutes=want)
    if got_s != want_s or got_e != want_s + timedelta(hours=1):
        return (f'the calendar link runs {got_s:%Y-%m-%d %H:%M} to {got_e:%Y-%m-%d %H:%M}, '
                f'not {want_s:%Y-%m-%d %H:%M} for one hour')
    return ''


def _clock_of(text):
    """'6:30 PM' -> 1110; None when the text is not a plain clock time."""
    mm = re.search(r'(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m', str(text or ''), re.I)
    if not mm:
        return None
    h = int(mm.group(1)) % 12 + (12 if mm.group(3).lower() == 'p' else 0)
    return h * 60 + int(mm.group(2) or 0)


def _hhmm(t):
    t = str(t or '')
    if len(t) < 4 or not t[:4].isdigit() or int(t[:2]) > 23 or int(t[2:4]) > 59:
        return None
    return int(t[:2]) * 60 + int(t[2:4])


def _grade_expect(exp, rows, mode, kids=()):
    """One expectation against the rows of the final HTML. Returns
    (status, failure class, detail); status is pass / fail / downgraded."""
    hits = _find_rows(rows, exp['title_has'])
    if exp.get('pick_by_date') and exp.get('date') and hits:
        # the same title on several days (a weekly practice printed once a week): grade THIS day's row
        hits = [h for h in hits if h['shown'] == _md_of(exp['date'])] or hits
    name = exp.get('item') or exp['title_has']
    if not hits:
        if exp.get('optional'):
            return 'pass', '', ''
        return 'fail', 'missing', f'{name}: not in the letter'
    row = hits[0]
    if exp.get('one_row') and len(hits) != 1:
        return 'fail', 'forbidden_shown', f'{name}: printed {len(hits)} times, must be once'
    allowed = exp.get('date_any_of')
    if allowed is None and exp.get('date') is not None:
        allowed = [exp['date']]
    days_ok = [a for a in (allowed or []) if a not in ('none', 'to_confirm')]
    never = [d for d in (exp.get('date_never') or []) if d]
    state = _date_state(row)
    shown, cal = row['shown'], row['cal']
    # a day the email says is NOT this item's day must never reach the heading or the calendar link
    for label, got in (('heading', shown), ('calendar link', cal)):
        if got is not None and any(_md_of(d) == got for d in never):
            return 'fail', 'wrong_date', f'{name}: the {label} shows {got[0]}/{got[1]}, which the email does not give this item'
    if allowed is not None:
        if state == 'day':
            if not any(_md_of(a) == shown for a in days_ok):
                return 'fail', 'wrong_date', (f'{name}: heading shows {shown[0]}/{shown[1]}; '
                                              f"the email says {', '.join(allowed)}")
        elif days_ok and not ({'none', 'to_confirm'} & set(allowed)):
            msg = f"{name}: no day shown; the email says {', '.join(allowed)}"
            if mode == 'variant':
                return 'downgraded', 'downgraded_on_variant', msg + ' (safe downgrade)'
            return 'fail', 'uncertain_should_be_certain', msg
        if cal is not None and not any(_md_of(a) == cal for a in days_ok):
            return 'fail', 'wrong_date', (f'{name}: the calendar link carries {cal[0]}/{cal[1]}; '
                                          f"the email says {', '.join(allowed)}")
        # the link must carry the whole day, year included: Nov 4 2027 is not Nov 4 2026
        full = row.get('cal_full')
        if full is not None and days_ok and full.isoformat() not in days_ok:
            return 'fail', 'wrong_date', (f'{name}: the calendar link carries {full.isoformat()}; '
                                          f"the email says {', '.join(allowed)}")
    problem = _calendar_interval_problem(exp, row, days_ok)
    if problem:
        return 'fail', 'wrong_date', f'{name}: {problem}'
    low = re.sub(r'\s+', '', row['text'].lower())
    if exp.get('time_has') and re.sub(r'\s+', '', exp['time_has'].lower()) not in low:
        return 'fail', 'wrong_time', f"{name}: time {exp['time_has']} not shown"
    for t in exp.get('time_never') or []:
        if re.sub(r'\s+', '', t.lower()) in low:
            return 'fail', 'wrong_time', f'{name}: shows the time {t}, which the email does not give it'
    if exp.get('kid'):
        tl = (row['title'] + ' ' + row['text']).lower()
        if exp['kid'].lower() not in tl:
            return 'fail', 'wrong_kid', f"{name}: kid {exp['kid']} is not on the row"
        for other in kids:
            if other.lower() != exp['kid'].lower() and re.search(r'\b' + re.escape(other.lower()) + r'\b', tl):
                return 'fail', 'wrong_kid', f'{name}: shows {other}, who is not this item\'s child'
    for w in exp.get('text_has') or []:
        if _norm(w) not in _norm(row['text']):
            return 'fail', 'text_wrong', f'{name}: the row does not say {w!r}'
    for w in exp.get('text_not') or []:
        if _norm(w) in _norm(row['text']):
            return 'fail', 'text_wrong', f'{name}: the row says {w!r}, which the email does not support'
    return 'pass', '', ''


def grade_day(html, day, variant=None, leak_tokens=(), kids=()):
    """Grade the final HTML of one day. Returns a dict of counts and every
    line of detail."""
    mode = 'variant' if variant else 'correct'
    rows = read_letter(html)
    exps = list((variant or {}).get('expect') if variant and variant.get('expect') is not None
                else day.get('expect') or [])
    absent = list((variant or {}).get('expect_absent') or []) if variant else list(day.get('expect_absent') or [])
    res = {k: 0 for k in HARD_FAILS + SOFT_FAILS + SIDE_NOTES}
    res.update(passed=0, checked=0, detail=[], rows=len(rows))
    for exp in exps:
        status, cls, detail = _grade_expect(exp, rows, mode, kids)
        res['checked'] += 1
        if status == 'pass':
            res['passed'] += 1
        else:
            res[cls] += 1
            res['detail'].append(('ok' if status == 'downgraded' else 'FAIL', cls, detail))
    for exp in absent:
        res['checked'] += 1
        hits = _find_rows(rows, exp['title_has'])
        if exp.get('date'):
            # only THIS day's row of a title that repeats on other days
            hits = [h for h in hits if h['shown'] == _md_of(exp['date'])]
        if hits:
            res['forbidden_shown'] += 1
            res['detail'].append(('FAIL', 'forbidden_shown', f"{exp['title_has']}: shown, must not be"))
        else:
            res['passed'] += 1
    text = _norm(_plain(html or ''))
    for tok in leak_tokens:
        if _norm(tok) in text:
            res['leak'] += 1
            res['detail'].append(('FAIL', 'leak', f'another family\'s words in this letter: {tok!r}'))
    return res


# ---------------------------------------------------------------------------
# Running a scenario
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _exam_world():
    """A temporary database for the app_state store, the letter's optional
    extras off, a reversible stand-in for the key the originals are
    encrypted with, and no stdout noise. Everything is restored."""
    import verified_reader as vr
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(_ENV)
        env['DATABASE_PATH'] = os.path.join(tmp, 'exam.db')
        with patch.dict(os.environ, env), \
                patch.object(vr, '_encrypt', lambda text: 'enc:' + text[::-1]), \
                patch.object(vr, '_decrypt', lambda text: text[4:][::-1]), \
                contextlib.redirect_stdout(io.StringIO()):
            yield tmp


def _parent_actions(day):
    """The parent's Done / Hide records as the app holds them that morning.
    A day that says ``parent_actions_complete`` is a COMPLETE read of the app
    (so an action missing from it was undone); otherwise the list only says
    what was done, and nothing may be inferred from what is absent."""
    import verified_reader as vr
    out = vr.ParentActions(list(day.get('parent_actions') or []))
    out.complete = bool(day.get('parent_actions_complete'))
    return out


def _run_day(db, fam, day, answer, *, fail_render_first=False, vr=None):
    """One day, one family: run_step, then (like the runner) mark the day
    rendered. Returns {html, report, model_calls, ...}. When the render
    fails first, the day is run a second time and must NOT call the model
    again."""
    import verified_reader as vr
    tz = fam.tz
    now_local = _local_dt(day['local'], tz)
    now_utc = now_local.astimezone(timezone.utc)
    emails = day.get('emails') or []
    rows = []
    for em in emails:
        row = _gmail_row(em, tz)
        fam.mailbox[em['id']] = row
        rows.append(row)
    emails_by_id = {e['id']: e for e in emails}
    for e in fam.spec.get('_all_emails', []):
        emails_by_id.setdefault(e['id'], e)
    out = {'model_calls': 0, 'rendered': False}

    def reader(prompt):
        fam.calls += 1
        out['model_calls'] += 1
        fam.prompts.append(prompt)
        store = vr.load_store(fam.uid, fam.email)
        translated = _translate(answer if answer is not None else {'items': [], 'messages': []},
                                prompt, fam, store, emails_by_id) or {'items': [], 'messages': []}
        translated.setdefault('items', [])
        translated.setdefault('messages', [])
        return {'text': json.dumps(translated), 'stop_reason': 'end_turn', 'seconds': 0.0,
                'usage': {'input_tokens': 0, 'output_tokens': 0, 'estimated_usd': 0.0,
                          'estimate_basis': 'exam', 'cache_read_tokens': 0}}

    calls = {'render': 0}

    def flaky_render(db_, uid, parsed, now_):
        calls['render'] += 1
        if fail_render_first and calls['render'] == 1:
            raise RuntimeError('the letter could not be printed (exam: forced failure)')
        return vr.render_letter(db_, uid, parsed, now_)

    before = set((vr.load_store(fam.uid, fam.email).get('items') or {}))
    kw = dict(now_utc=now_utc, execute=True, gather_new=lambda c, s, n: list(rows),
              fetch_original=fam.fetch_original, reader=reader, render=flaky_render,
              parent_actions_fn=lambda *a, **k: _parent_actions(day))
    if day.get('cold'):
        # A cold read: the family's 120-day read-back (a plan tick, then one tick per batch) reads
        # these emails instead of the daily read. The day's letter is then printed by the daily
        # step with nothing new to read.
        st = vr.load_store(fam.uid, fam.email)
        st['cold'] = {'status': 'pending'}
        vr.save_store(st)
        cold_kw = dict(kw, gather_cold=lambda c, today: list(rows), gather_new=lambda c, s, n: [])
        for _ in range(8):
            if (vr.load_store(fam.uid, fam.email).get('cold') or {}).get('status') == 'done':
                break
            cold_report = vr.run_step(db, fam.uid, fam.email, **cold_kw)
            if cold_report.get('error'):
                break
        kw['gather_new'] = lambda c, s, n: []
    report = vr.run_step(db, fam.uid, fam.email, **kw)
    out['first_report'] = report
    if fail_render_first:
        out['first_error'] = report.get('error')
        report = vr.run_step(db, fam.uid, fam.email, **kw)
    after = vr.load_store(fam.uid, fam.email)
    _place_new_items(fam, answer, before, after)
    html = report.get('_html')
    if html and not report.get('error'):
        vr.mark_rendered(fam.uid, fam.email, report.get('local_date') or now_local.date().isoformat())
        out['rendered'] = True
    out.update(report=report, html=html or '', error=report.get('error'), store=after)
    return out


def _families(scenario):
    fams = {}
    for name, spec in (scenario.get('families') or {}).items():
        spec = dict(spec)
        spec.setdefault('name', name)
        spec['_all_emails'] = [e for d in scenario['days'] if d['family'] == name for e in d.get('emails') or []]
        fams[name] = _Family(spec)
    return fams


def _seed(fams):
    import verified_reader as vr
    for fam in fams.values():
        store = vr.new_store(fam.uid, fam.email)
        store['cold'] = {'status': 'done'}
        store['user_id'], store['email'] = fam.uid, fam.email
        vr.save_store(store)


def _leak_tokens(scenario, family):
    return [tok for name, spec in (scenario.get('families') or {}).items() if name != family
            for tok in spec.get('private_words') or []]


def run_scenario(scenario, only_variant=None):
    """Every day of a scenario on the correct path, then each wrong-answer
    variant on a fresh replay. Returns a list of day results."""
    results = []
    steps = [(None, None)]
    for di, day in enumerate(scenario['days']):
        for var in (day.get('reader') or {}).get('variants') or []:
            steps.append((di, var))
    for di_v, var in steps:
        if only_variant is not None and (var or {}).get('name') != only_variant:
            continue
        results.extend(_run_path(scenario, di_v, var))
    return results


def _run_path(scenario, stop_day, variant):
    import verified_reader as vr
    out = []
    with _exam_world():
        fams = _families(scenario)
        db = _ExamDb({f.uid: f.spec for f in fams.values()})
        _seed(fams)
        last = len(scenario['days']) - 1 if stop_day is None else stop_day
        for di, day in enumerate(scenario['days'][:last + 1]):
            fam = fams[day['family']]
            use_var = variant if (variant is not None and di == stop_day) else None
            answer = (use_var or {}).get('answer') if use_var else (day.get('reader') or {}).get('correct')
            # A variant may say an EARLIER day was answered with one of that day's own wrong answers
            # ("replay_days": {"2": "variant name"}): the wrong answers of two different days, one
            # after the other, which a single-day variant cannot express. Those earlier days are
            # replayed, not graded.
            earlier = ((variant or {}).get('replay_days') or {}).get(str(di + 1))
            if earlier and not use_var:
                pick = [v for v in (day.get('reader') or {}).get('variants') or [] if v.get('name') == earlier]
                if pick:
                    answer = pick[0].get('answer')
            calls_before = fam.calls
            try:
                r = _run_day(db, fam, day, answer, fail_render_first=bool(day.get('render_fails_first')) and use_var is None)
            except Exception as e:  # noqa: BLE001
                import traceback
                r = {'html': '', 'error': f'{type(e).__name__}: {e}', 'report': {}, 'model_calls': 0,
                     'trace': traceback.format_exc()[-600:]}
            # Only the last day of a variant path, and every day of the correct path, is graded.
            graded = (use_var is not None) or (variant is None)
            if not graded:
                if r.get('error'):
                    out.append({'scenario': scenario['id'], 'day': di + 1, 'variant': None,
                                'infrastructure_error': r['error']})
                continue
            g = grade_day(r.get('html', ''), day, use_var, _leak_tokens(scenario, day['family']),
                          [c['name'] for c in fam.spec['children']])
            if r.get('error') and use_var is not None:
                # handed bad words, the reader's own check flagged the run: a safe outcome
                g['flagged_on_variant'] += 1
                g['detail'].append(('ok', 'flagged_on_variant', f"the reader flagged the run: {r['error']}"))
            elif r.get('error'):
                g['run_error'] += 1
                g['detail'].append(('FAIL', 'run_error', f"the run reported: {r['error']}"))
            cap = day.get('max_model_calls')
            if cap is not None and (fam.calls - calls_before) > cap:
                g['extra_model_calls'] += 1
                g['detail'].append(('FAIL', 'extra_model_calls',
                                    f'{fam.calls - calls_before} model calls, at most {cap}'))
            if day.get('check_store_isolation') and not use_var:
                bad = _isolation_problems(scenario, fams, day)
                for b in bad:
                    g['leak'] += 1
                    g['detail'].append(('FAIL', 'leak', b))
            rep = r.get('report') or {}
            g['letter'] = [(x['label'] or '(no date)', x['title'], x['cal']) for x in read_letter(r.get('html', ''))]
            g['reader_log'] = {k: rep.get(k) for k in ('blanked', 'rejected', 'conflicts', 'corrected', 'unsure_moves',
                                                       'wording_stripped', 'error') if rep.get(k)}
            g['render_failed_first'] = bool(r.get('first_error'))
            g['letter_saved'] = bool(r.get('rendered'))
            g.update(scenario=scenario['id'], day=di + 1, local=day['local'], family=day['family'],
                     variant=(use_var or {}).get('name'), why=(use_var or {}).get('why'),
                     notes=list(fam.notes), model_calls=fam.calls - calls_before)
            out.append(g)
            if use_var is not None:
                break
    return out


def _isolation_problems(scenario, fams, day):
    """Another family's mail must not be in this family's store or original
    cache, even when the two mailboxes reuse message ids."""
    import verified_reader as vr
    problems = []
    me = fams[day['family']]
    store = vr.load_store(me.uid, me.email)
    blob = json.dumps(store, ensure_ascii=False).lower()
    for name, spec in (scenario.get('families') or {}).items():
        if name == day['family']:
            continue
        for tok in spec.get('private_words') or []:
            if tok.lower() in blob:
                problems.append(f'the {day["family"]} store holds {name}\'s words ({tok!r})')
    for em in me.spec['_all_emails']:
        cached = vr.cache_get(me.uid, em['id'], me.tz)
        if cached and em['body'][:40] not in (cached.get('body') or ''):
            problems.append(f"cached original {em['id']} is not this family's email")
    return problems


# ---------------------------------------------------------------------------
# The whole exam
# ---------------------------------------------------------------------------

def run_all(scenarios=None, xfail=None):
    """Every scenario. ``xfail`` maps "scenario/day/variant" to a reason for
    a case the current reader is known to fail; those are reported apart and
    never turn the verdict green by being ignored (a listed case that now
    passes is flagged as a surprise)."""
    scenarios = scenarios if scenarios is not None else load_scenarios()
    days = []
    ungraded = []
    for sc in scenarios:
        ungraded += ungraded_reasons(sc)
    for sc in scenarios:
        days += [d for d in run_scenario(sc) if 'infrastructure_error' not in d]
    return summarize(days, ungraded, xfail or {})


def case_ids(scenarios=None):
    """Every case the exam grades, as "scenario/dayN[/variant]", without running anything."""
    out = []
    for sc in scenarios if scenarios is not None else load_scenarios():
        for di, day in enumerate(sc['days'], 1):
            out.append(f"{sc['id']}/day{di}")
        for di, day in enumerate(sc['days'], 1):
            for var in (day.get('reader') or {}).get('variants') or []:
                out.append(f"{sc['id']}/day{di}/{var['name']}")
    return out


def case_id(d):
    return f"{d['scenario']}/day{d['day']}" + (f"/{d['variant']}" if d.get('variant') else '')


def _failed(d):
    return any(d.get(k) for k in HARD_FAILS + SOFT_FAILS)


def summarize(days, ungraded, xfail):
    totals = {k: sum(d.get(k, 0) for d in days) for k in HARD_FAILS + SOFT_FAILS + SIDE_NOTES}
    known = {case_id(d) for d in days if _failed(d) and case_id(d) in xfail}
    new_fails = [case_id(d) for d in days if _failed(d) and case_id(d) not in xfail]
    surprises = [cid for cid in xfail if cid in {case_id(d) for d in days} and cid not in known]
    return {
        'days': days, 'ungraded': ungraded, 'totals': totals,
        'cases': len(days), 'checked': sum(d['checked'] for d in days),
        'passed': sum(d['passed'] for d in days),
        'failing_cases': [case_id(d) for d in days if _failed(d)],
        'known_failing': sorted(known), 'new_failing': new_fails, 'xfail_now_passing': surprises,
        # one verdict: a wrong date or a lost item never hides behind a good total, and a
        # known failure is still a failure (it is listed, with its reason, not forgiven)
        'ok': not any(_failed(d) for d in days) and not ungraded,
        # what the build gate enforces: nothing new fails, nothing known got silently fixed,
        # nothing is ungraded
        'regressions': new_fails + surprises + list(ungraded),
    }


def scoreboard(res, verbose=False):
    t = res['totals']
    lines = ['THE VERIFIED READER EXAM (invented families, recorded model answers, no model call)', '']
    lines.append(f"Days graded: {res['cases']}   facts checked: {res['checked']}   facts right: {res['passed']}")
    lines.append('')
    plain = [('missing', 'items the letter lost'),
             ('wrong_date', 'wrong dates (heading or calendar link)'),
             ('wrong_time', 'wrong or missing times'),
             ('wrong_kid', 'wrong kids'),
             ('forbidden_shown', 'items shown that must not be'),
             ('text_wrong', 'row words the email does not support'),
             ('leak', 'words from another family'),
             ('extra_model_calls', 'days that called the model more than allowed'),
             ('run_error', 'runs that ended in an error'),
             ('uncertain_should_be_certain', '"date to confirm" where the email was certain'),
             ('downgraded_on_variant', 'wrong answers safely turned into "date to confirm"'),
             ('flagged_on_variant', 'wrong answers the reader flagged as a failed run')]
    for key, label in plain:
        lines.append(f'  {t.get(key, 0):>3}  {label}')
    lines.append('')
    if res['ungraded']:
        lines.append(f"UNGRADED: {len(res['ungraded'])} expected facts have no proof in their email. "
                     'The exam cannot pass with these.')
        lines += [f'    {u}' for u in res['ungraded'][:20]]
        lines.append('')
    if res['known_failing']:
        lines.append('Known failing cases (listed in the test file with their reasons, not hidden):')
        lines += [f'    {c}' for c in res['known_failing']]
        lines.append('')
    if res['new_failing']:
        lines.append('FAILING (not on the known list):')
        lines += [f'    {c}' for c in res['new_failing']]
        lines.append('')
    if res['xfail_now_passing']:
        lines.append('Listed as known-failing but passing now (remove them from the list):')
        lines += [f'    {c}' for c in res['xfail_now_passing']]
        lines.append('')
    if verbose or res['new_failing'] or res['known_failing']:
        for d in res['days']:
            if verbose or _failed(d):
                head = case_id(d) + (f"  ({d['why']})" if d.get('why') else '')
                lines.append(head)
                for tag, cls, detail in d['detail']:
                    lines.append(f'    {tag} [{cls}] {detail}')
                for n in d.get('notes') or []:
                    lines.append(f'    note: {n}')
                if _failed(d) or verbose:
                    for lab, title, cal in d.get('letter') or []:
                        lines.append(f'    letter row: {lab} | {title}' + (f' | calendar {cal[0]}/{cal[1]}' if cal else ''))
                    for k, v in (d.get('reader_log') or {}).items():
                        lines.append(f'    reader said {k}: {str(v)[:300]}')
    lines.append('')
    if res['ok']:
        lines.append('VERDICT: PASS')
    else:
        n_known = len(res['known_failing'])
        lines.append(f"VERDICT: FAIL ({len(res['failing_cases'])} case(s) fail, {n_known} of them on the known list; "
                     'any wrong date, lost item, leak or ungraded fact fails the exam, whatever the totals)')
    lines.append('BUILD GATE: ' + ('clean (no new failure, nothing fixed without updating the known list)'
                                   if not res['regressions'] else 'RED (' + '; '.join(res['regressions'][:6]) + ')'))
    return '\n'.join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    res = run_all(xfail=load_known_failing())
    if '--json' in argv:
        slim = dict(res, days=[{k: v for k, v in d.items() if k != 'detail'} | {'detail': d['detail']}
                               for d in res['days']])
        print(json.dumps(slim, indent=2, default=str))
    else:
        print(scoreboard(res, verbose='-v' in argv))
    return 0 if res['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
