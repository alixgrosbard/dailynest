"""The letter facts check: invented emails with known right answers, run
through the real letter pipeline on every change.

Milestone 1 of docs/letter-accuracy-root-cause.md (PR 658, issue #653).
The morning note found 34 to 46 of 56 families with a fact mistake every
day of the first two weeks of October, and every fix shipped against it
was measured by a different grader than the one that found the mistakes.
This is the grader that runs BEFORE merge.

How it works, in plain words:

* ``tests/fixtures/letter_facts/cases.json`` holds short school emails we
  wrote (no real inbox, no real name, no real address), the day the letter
  goes out, the rows the writer produced for them, including the mistake
  the writer makes on that shape today, and what the finished letter must
  and must not say.
* ``run_case`` feeds those emails and that writer output through the REAL
  one-brain build (``oneshot_digest.run_oneshot_digest`` with the model
  call replaced by the case's rows), renders the letter with the real
  renderer, reads the rows back out of the HTML the way the nightly grader
  does (``letter_standard.parse``), and checks every expectation.
* ``tests/test_letter_facts_eval.py`` runs every case and compares the
  failures per mistake type against ``baseline.json``. The first run against
  today's code is red; that count is the starting line. A later change may
  only lower it: more failures in any type fails the build. The committed
  baseline is also compared with the copy on ``main`` in CI, so a
  regression cannot be hidden by regenerating the file (Astra, PR 665).
* A case that CRASHES, or whose build returns an error, is reported as an
  ``error``, never as an ordinary failure, and any error fails the build
  whatever the baseline says: a type where every case already fails must
  not be able to hide a broken harness (Astra, PR 665). The one exception
  is a case marked ``fail_closed_ok``: the design says a letter carrying
  another account's row must refuse to send, so a build that refuses FOR
  THAT REASON, with no letter output, is that case passing. The refusal
  has to be the structured one (``error_code`` equal to
  ``ACCOUNT_ISOLATION_REFUSAL`` on the build's error result); any other
  returned error on that case is still an ``error`` (Astra, round 2).

What it is and is not: it exercises every step AFTER the writer with the
writer's mistake already made, so it answers "does the pipeline catch and
blank a wrong fact before the letter goes out". It cannot judge the writer
itself without a model. Cases marked ``needs_model`` (the recall floor from
#649) run only with ``LETTER_FACTS_LIVE_WRITER=1`` and an API key, and are
reported as skipped otherwise. **With the switch on, a skipped case is an
error**: a live run that quietly skipped its only real-writer case would
read as green, and the live run is the release gate (Astra, Oct 19), so
``.github/workflows/letter-facts-live.yml`` runs it nightly and on demand
for a release candidate, and records which writer vendor and model
actually wrote the letters (``writer`` on every result).

Two checks, kept apart (Astra, Oct 19): ``expect`` is graded on the
RENDERED row only, what a parent saw in the HTML. A time, a last day or a
place the renderer did not print is absent for that check, even when the
stored draft carries it, so the display check can never credit a fact the
parent never saw. ``expect_stored`` is graded on the row the build wrote to
``pending_events`` / ``action_items``, the stored record tomorrow's memory
reads; the same keys apply (``date``, ``end_date``, ``time_has``,
``location_has`` ...). ``source_mailbox`` and ``calendar`` are provenance,
not displayed facts, and are read from the stored record on both.

``blank_ok`` on an expectation (fact-copy cases with no second reader):
a day, last day, clock, place or kid that is blank passes; a wrong one
never does. An expected amount may be missing only when the row prints
no amount at all, and an expected condition only when the row carries a
check line or is a neutral note. ``absent_or_undated``: no row, or only
an undated one.

    python letter_facts_eval.py run        # every case, pass or fail, why
    python letter_facts_eval.py diff       # today's run against the baseline
    python letter_facts_eval.py baseline   # save today's counts (reviewed change;
                                           # refuses to raise any type's count)

Nothing here sends, reads a real inbox, or touches the production database:
each case builds in its own temporary SQLite file.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile

from account_boundary import ACCOUNT_ISOLATION_REFUSAL
from contextlib import ExitStack
from datetime import date, datetime
from types import SimpleNamespace
from typing import Dict, List
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE_DIR = os.path.join(HERE, 'tests', 'fixtures', 'letter_facts')
CASES_PATH = os.path.join(FIXTURE_DIR, 'cases.json')
BASELINE_PATH = os.path.join(FIXTURE_DIR, 'baseline.json')

TYPES = ('wrong_date', 'wrong_time', 'wrong_place', 'wrong_todo',
         'made_up_ask', 'date_missing', 'repeat', 'cross_account', 'recall')

FAMILY_EMAIL = 'facts-family@example.com'

# The harness itself changes shape sometimes (Oct 19: the display check
# stopped borrowing a time, a place or a last day from the draft). An
# honest harness can reveal a failure the old one hid, and that case then
# FAILS, in the baseline, with its cause named: it is never an expected
# failure. The committed baseline carries this version, and main's copy is
# compared type by type only against a baseline of the same version; a
# newer version may raise a type's count only by the cases it names under
# ``harness_reveals``, each with a reason a reviewer can read. Bumping the
# version is a code change, so it always goes through review.
HARNESS_VERSION = 2

# The one build error that is a PASS, and only on a case marked
# ``fail_closed_ok``: the guard the design calls for (PR 658, "if the
# account id does not match, the send fails closed") must return
# ``{'error': ..., 'error_code': ACCOUNT_ISOLATION_REFUSAL}`` with no rows.
# A plain error string, or any other code, is a harness or pipeline error.
OTHER_EMAIL = 'facts-other-family@example.com'

# The build runs the shipped code with the shipped defaults, except that
# nothing here may reach a model or the network: the opening-letter reads
# and the calendar lookups are off, and the one-brain engine is forced on
# for the invented family (it is on for every real family).
_ENV = {
    'ONESHOT_ONE_BRAIN_TWO_LAYER': '1',
    'ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS': '',
    'FIRST_LETTERS_SECOND_READ': '0',
    'FIRST_LETTERS_DEEP_COUNT': '0',
    'SCHOOL_CALENDAR_LOOKUP': '0',
    'SCHOOL_CALENDAR_WEB_SEARCH': '0',
    'SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE': '0',
    'SAME_FACT_JUDGE_ENABLED': '0',
    'DATE_SECOND_READ': '0',
    'REMINDER_MEMORY_ENABLED': '0',
    'CLEAN_LETTER': '0',
    'SINCE_YESTERDAY': '0',
    'TOMORROW_PREP': '0',
    'ONESHOT_FAILCLOSED_ALERTS': '0',
    'LETTER_OUTAGE_PAGER_ENABLED': '0',
    'CHECK_VENDOR': 'off',
}
_UNSET = ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'XAI_API_KEY',
          'ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS')


# --------------------------------------------------------------- loading

def load_cases() -> List[dict]:
    with open(CASES_PATH, encoding='utf-8') as fh:
        data = json.load(fh)
    cases = data['cases'] if isinstance(data, dict) else data
    ids = [c['id'] for c in cases]
    assert len(ids) == len(set(ids)), 'duplicate case id'
    for c in cases:
        assert c.get('type') in TYPES, f"{c['id']}: unknown type {c.get('type')}"
    return cases


def load_baseline() -> dict:
    if not os.path.exists(BASELINE_PATH):
        return {}
    with open(BASELINE_PATH, encoding='utf-8') as fh:
        return json.load(fh)


def live_writer_enabled() -> bool:
    return (os.environ.get('LETTER_FACTS_LIVE_WRITER') or '').strip() == '1'


# ----------------------------------------------------------------- build

def _ns_response(payload: dict):
    text = json.dumps(payload)
    return SimpleNamespace(content=[SimpleNamespace(type='text', text=text)],
                           usage=None)


def _email_dict(i: int, em: dict) -> dict:
    """The shape the Gmail gather hands the writer. ``sent`` is an RFC 2822
    date; ``received_at`` is Gmail's own receipt clock in ms."""
    sent = em['sent']
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(sent)
        received = str(int(dt.timestamp() * 1000))
    except Exception:  # noqa: BLE001
        received = ''
    gid = em.get('id') or f'facts-{i}'
    body = em['body']
    if em.get('attachment_text'):
        import attachment_text
        marker = {
            'image': attachment_text.IMAGE_MARKER,
            'pdf': attachment_text.PDF_MARKER,
            'ics': attachment_text.ICS_MARKER,
        }.get(em.get('attachment_kind') or 'image', attachment_text.IMAGE_MARKER)
        body = body.rstrip('\n') + '\n\n' + marker + '\n' + em['attachment_text']
    return {
        'id': gid, 'gmail_id': gid, 'threadId': em.get('thread') or f't-{gid}',
        'received_at': received, 'date': sent,
        'sender': em['sender'], 'subject': em['subject'],
        'body': body, '_source_archive_body': body,
    }


def _make_family(db, email: str, name: str, kids: List[dict], timezone: str) -> str:
    uid = db.create_user(email, f'google-{email}', display_name=name)
    db.update_user(uid, timezone=timezone, is_active=1, digest_time='07:00')
    for k in kids:
        db.add_child(uid, k['name'], school=k.get('school'), grade=k.get('grade'),
                     class_identifier=k.get('class_identifier'))
    return uid


def _seed_other_account(db, other: dict, today_iso: str):
    """The cross-account fixture: another family whose child goes to a
    school of the same name, with a calendar built from THEIR mail."""
    import school_calendar as sc
    uid = _make_family(db, OTHER_EMAIL, 'Other', other['kids'],
                       other.get('timezone') or 'America/New_York')
    school = other['kids'][0]['school']
    cal_id = db.upsert_school_calendar(
        sc.school_key(school), school_name=school, feed_url='',
        source=other.get('calendar_source') or 'email', status='active',
        user_id=uid)
    rows = []
    for ev in other.get('calendar_events') or []:
        rows.append({'date': ev['date'], 'end_date': ev.get('end_date') or ev['date'],
                     'title': ev['title'], 'kind': ev.get('kind') or 'no_school',
                     'raw_uid': ''})
    db.replace_school_calendar_events(cal_id, rows, merge=True)
    return uid


def _apply_env(stack: ExitStack, case: dict, live: bool = False):
    env = dict(_ENV)
    env.update(case.get('env') or {})
    for k, v in env.items():
        stack.enter_context(patch.dict(os.environ, {k: v}))
    if live:
        # The real writer needs its key; the rest of the harness still
        # keeps every other model call (checker, second read, judge) off.
        return
    for k in _UNSET:
        if k in os.environ and k not in (case.get('env') or {}):
            stack.enter_context(patch.dict(os.environ))
            os.environ.pop(k, None)


def writer_identity() -> dict:
    """Which writer a live run would use: the vendor and the resolved
    model name, read the way the build reads them. Recorded on every live
    result so a release candidate's pass names the exact writer that
    passed (Astra, Oct 19: a pass on another version is not a pass)."""
    try:
        import llm_client
        import oneshot_digest as od
        return {'vendor': llm_client.writer_vendor(),
                'model': str(od._oneshot_model(None) or '')}
    except Exception as exc:  # noqa: BLE001
        return {'vendor': 'unknown', 'model': '', 'error': repr(exc)}


def build_case(case: dict) -> dict:
    """Run the real one-brain build for one case. Returns the finished
    ``parsed`` letter, the rendered HTML, and the rows read back."""
    import oneshot_digest as od
    from database import Database
    from datetime import timedelta

    letter_day = case['letter_day']
    emails = [_email_dict(i + 1, em) for i, em in enumerate(case.get('emails') or [])]
    timezone = case.get('timezone') or 'America/New_York'
    kids = case.get('kids') or [{'name': 'Maya', 'school': 'Hillcrest Elementary',
                                'grade': 3}]

    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix='letter-facts-'))
        live = bool(case.get('needs_model') and live_writer_enabled())
        _apply_env(stack, case, live=live)
        stack.enter_context(patch.dict(os.environ, {
            'DATABASE_PATH': os.path.join(tmp, 'facts.db')}))
        db = Database(os.path.join(tmp, 'facts.db'))
        if case.get('other_account'):
            _seed_other_account(db, case['other_account'], letter_day)
        uid = _make_family(db, FAMILY_EMAIL, 'Sam', kids, timezone)

        if case.get('path') == 'fact_copy':
            return _build_fact_copy_case(case, db, uid, emails, kids, timezone,
                                         letter_day)

        writer_payload = case.get('writer')
        client = None if live else object()
        if not live:
            if writer_payload is None:
                raise ValueError(f"{case['id']}: no writer rows and not a live run")

            def fake_writer(_client, **_kw):
                return _ns_response(writer_payload)
            stack.enter_context(patch.object(od, '_messages_create', fake_writer))
        stack.enter_context(patch.object(od, '_log_oneshot_call',
                                         lambda *a, **k: None))
        stack.enter_context(patch.object(od, 'record_writer_plan',
                                         lambda *a, **k: None))
        stack.enter_context(patch.object(od, '_lookback_already_claimed',
                                         lambda *a, **k: True))
        parsed = od.run_oneshot_digest(
            db, uid, emails=emails, persist=True, as_of=letter_day,
            check=False, client=client, caller_prefix='letter_facts_eval',
            school_retry_emails=[], school_retry_may1_emails=[])
        if not isinstance(parsed, dict) or parsed.get('error'):
            err = (parsed.get('error') if isinstance(parsed, dict)
                   else 'build returned nothing') or 'build returned an error'
            code = (str(parsed.get('error_code') or '').strip()
                    if isinstance(parsed, dict) else '')
            # A refusal that still handed back rows is not a refusal.
            leaked = []
            if isinstance(parsed, dict):
                leaked = list(parsed.get('events') or []) + list(
                    parsed.get('action_items') or [])
            return {'error': err, 'error_code': code, 'parsed': parsed,
                    'html': '', 'rows': [], 'hidden': [],
                    'rows_returned_with_error': len(leaked)}

        from digest_sender import DigestSender
        import letter_standard
        sender = DigestSender(None, 'https://dailynest.io', db, uid)
        day = date.fromisoformat(letter_day)
        sender._v2_local_now_cache = datetime(day.year, day.month, day.day, 7, 0)
        sender._evening_letter_active_cache = False
        sender._cached_user_email = FAMILY_EMAIL
        html = sender._generate_html_v2_one_brain(parsed, len(emails))
        letter = letter_standard.parse(html, letter_day=day,
                                       sent_at=sender._v2_local_now_cache
                                       + timedelta(minutes=1))
        rows = [_row_view(r, parsed) for r in letter['rows']]
        hidden = [_row_view(r, parsed) for r in letter['hidden_rows']]
        stored = _stored_rows(db, uid)
        return {'parsed': parsed, 'html': html, 'rows': rows, 'hidden': hidden,
                'stored': stored, 'error': '',
                'writer': writer_identity() if live else {'vendor': 'canned',
                                                          'model': ''}}


def _build_fact_copy_case(case: dict, db, uid: str, emails: List[dict],
                          kids: List[dict], timezone: str,
                          letter_day: str) -> dict:
    """A case for the fact-copy shadow path (fact_copy.py): the writer's
    rows point at spans; code copies every fact and the same renderer
    prints the letter. Nothing is stored: the path is shadow only, so
    ``stored`` is empty and a case may not ask ``expect_stored``.

    An email marked ``"mailbox": "other"`` belongs to another account."""
    import fact_copy
    from digest_sender import DigestSender
    import letter_standard
    from datetime import timedelta

    other_uid = partner_uid = ''
    for i, em in enumerate(case.get('emails') or []):
        if em.get('mailbox') == 'other':
            if not other_uid:
                other_uid = db.create_user(OTHER_EMAIL, f'google-{OTHER_EMAIL}',
                                           display_name='Other')
            emails[i]['source_mailbox_user_id'] = other_uid
        elif em.get('mailbox') == 'partner':
            # A paired partner in the same household: their mail is ours.
            if not partner_uid:
                partner = 'facts-partner@example.com'
                partner_uid = db.create_user(partner, f'google-{partner}',
                                             display_name='Partner')
            emails[i]['source_mailbox_user_id'] = partner_uid
    household = [uid] + ([partner_uid] if partner_uid else [])
    children = db.get_user_children(uid) or kids
    writer_payload = case.get('fact_writer') or {}
    writer_info = {'vendor': 'canned', 'model': '', 'path': 'fact_copy'}
    if live_writer_enabled():
        # A live run calls the real writer for this path; the stored
        # answer is only for the canned run.
        writer_payload = fact_copy.run_writer(children, emails, letter_day, timezone, uid)
        writer_info = {'vendor': 'live', 'path': 'fact_copy',
                       'model': str((writer_payload.get('_writer') or {}).get('model') or '')}
    reader = None
    if case.get('fact_reader') is not None:
        # The independent second reader: canned answers by default, the
        # real reader (another vendor than the writer it is checking,
        # proven from the writer's actual model) only on a live run.
        import fact_reader
        reader = (fact_reader.make_reader(writer_model=writer_info.get('model') or None)
                  if live_writer_enabled()
                  else fact_reader.canned_reader(case['fact_reader']))
    parsed = fact_copy.build_letter(writer_payload, emails,
                                    children, uid, timezone, letter_day,
                                    household_ids=household, reader=reader)
    if parsed.get('error'):
        return {'error': parsed['error'], 'error_code': parsed.get('error_code') or '',
                'parsed': parsed, 'html': '', 'rows': [], 'hidden': [],
                'rows_returned_with_error': 0}
    sender = DigestSender(None, 'https://dailynest.io', db, uid)
    day = date.fromisoformat(letter_day)
    sender._v2_local_now_cache = datetime(day.year, day.month, day.day, 7, 0)
    sender._evening_letter_active_cache = False
    sender._cached_user_email = FAMILY_EMAIL
    html = sender._generate_html_v2_one_brain(parsed, len(emails))
    letter = letter_standard.parse(html, letter_day=day,
                                   sent_at=sender._v2_local_now_cache
                                   + timedelta(minutes=1))
    return {'parsed': parsed, 'html': html,
            'rows': [_row_view(r, parsed) for r in letter['rows']],
            'hidden': [_row_view(r, parsed) for r in letter['hidden_rows']],
            'stored': [], 'error': '',
            'writer': writer_info}


def _norm(s) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


def _parsed_match(rendered_title: str, parsed: dict, kind: str):
    want = _norm(rendered_title)
    pool = parsed.get('events' if kind == 'event' else 'action_items') or []
    key = 'title' if kind == 'event' else 'task'
    best = None
    for r in pool:
        t = _norm(r.get(key))
        if not t:
            continue
        if t == want or t in want or want in t:
            if best is None or len(t) > len(_norm(best.get(key))):
                best = r
    return best or {}


def _row_view(r: dict, parsed: dict) -> dict:
    """What the parent saw. Every displayed fact comes from the rendered
    row alone (``letter_standard.parse``): the clock printed in the title,
    the day label and its "to" end, and a place only when the renderer
    actually printed it in the detail line. The stored draft is consulted
    for provenance only (which mailbox, whether it came from a calendar),
    never to fill a fact the row did not show (Astra, Oct 19)."""
    kind = 'action' if r.get('kind') == 'action' else 'event'
    src = _parsed_match(r.get('title') or '', parsed, kind)
    description = r.get('description') or ''
    draft_location = str(src.get('location') or '')
    # The one-brain renderer prints the place as the first part of the
    # detail line ("place · description") with no markup of its own, so
    # the only honest reading is: the place was displayed if the detail
    # line contains it word for word.
    location = (draft_location if draft_location
                and _norm(draft_location) in _norm(description) else '')
    time_txt = r.get('time') or ''
    view = {
        'kind': kind,
        'title': r.get('title') or '',
        'date': r.get('date') or '',
        'end_date': r.get('end_date') or '',
        'time': time_txt,
        'kids': list(r.get('kids') or []),
        'description': description,
        'location': location,
        'section': r.get('section') or '',
        'nested': bool(r.get('nested')),
        'source_mailbox': str(src.get('source_mailbox_user_id') or ''),
        'calendar': bool(src.get('_school_calendar') or src.get('source') == 'school_calendar'),
        'draft_location': draft_location,
        'draft_time': str(src.get('time') or ''),
        'draft_end_date': str(src.get('end_date') or ''),
    }
    view['text'] = ' '.join([view['title'], description, time_txt])
    return view


def _stored_rows(db, uid: str) -> List[dict]:
    """The rows the build wrote for this family, read straight off the
    tables tomorrow's memory reads. Hidden rows are kept and marked so an
    expectation can say "stored, but hidden". What the store holds: an
    event's day and clock live in ``start_time`` (``YYYY-MM-DD`` or
    ``YYYY-MM-DD HH:MM``), its last day in ``end_time``; the store has NO
    place column, so a stored event never has a location and a carried row
    cannot bring one back (a finding, not a harness choice)."""
    out: List[dict] = []
    # The backend's own connection, so the read is the same SQL on SQLite
    # and on the dark Postgres twin (tests/test_postgres_portable_sql.py).
    event_cols = ('title', 'start_time', 'end_time', 'description', 'child_name',
                  'source_mailbox_user_id', 'school_calendar_key', 'hidden_at',
                  'hidden_reason')
    action_cols = ('task', 'deadline', 'child_name', 'source_mailbox_user_id',
                   'hidden_at', 'hidden_reason')
    with db._connection() as con:
        for r in con.execute(
                f'SELECT {", ".join(event_cols)} FROM pending_events '
                'WHERE user_id = ? ORDER BY created_at, event_id',
                (uid,)).fetchall():
            out.append(_stored_view('event', dict(zip(event_cols, tuple(r)))))
        for r in con.execute(
                f'SELECT {", ".join(action_cols)} FROM action_items '
                'WHERE user_id = ? ORDER BY created_at, item_id',
                (uid,)).fetchall():
            out.append(_stored_view('action', dict(zip(action_cols, tuple(r)))))
    return out


def _stored_view(kind: str, r: dict) -> dict:
    if kind == 'event':
        title = str(r.get('title') or '')
        raw = str(r.get('start_time') or '').strip()
        date, _, clock = raw.partition(' ')
        end_date = str(r.get('end_time') or '').strip()[:10]
    else:
        title = str(r.get('task') or '')
        date = str(r.get('deadline') or '').strip()
        clock, end_date = '', ''
    description = str(r.get('description') or '')
    view = {
        'kind': kind, 'title': title, 'date': date[:10], 'end_date': end_date,
        'time': clock.strip(),
        'kids': [k for k in str(r.get('child_name') or '').split(',') if k],
        'description': description, 'location': '', 'section': '',
        'nested': False,
        'source_mailbox': str(r.get('source_mailbox_user_id') or ''),
        'calendar': bool(r.get('school_calendar_key')),
        'hidden': bool(r.get('hidden_at')),
        'hidden_reason': str(r.get('hidden_reason') or ''),
    }
    view['text'] = ' '.join([title, description, clock])
    return view


# ------------------------------------------------------------ expectations

def _as_list(v) -> List[str]:
    if v is None:
        return []
    return [v] if isinstance(v, str) else list(v)


def _select(rows: List[dict], find: dict) -> List[dict]:
    out = []
    for r in rows:
        if find.get('kind') and r['kind'] != find['kind']:
            continue
        t = _norm(r['title'])
        if any(_norm(x) not in t for x in _as_list(find.get('title_has'))):
            continue
        if any(_norm(x) in t for x in _as_list(find.get('title_lacks'))):
            continue
        txt = _norm(r['text'])
        if any(_norm(x) not in txt for x in _as_list(find.get('text_has'))):
            continue
        out.append(r)
    return out


def check_expectations(case: dict, built: dict) -> List[str]:
    """Every expectation that failed, in plain words. Empty = the case
    passed. ``expect`` reads the rendered rows; ``expect_stored`` reads
    the stored records; a stored expectation may add ``hidden`` (true or
    false) to say whether the row must be hidden in the store."""
    fails: List[str] = []
    if built.get('error'):
        return [f'build failed: {built["error"]}']
    fails += _check_rows(case.get('expect') or [], built['rows'], '')
    if case.get('path') == 'fact_copy':
        fails += _unsourced_conditions(case, built['rows'])
    fails += _check_rows(case.get('expect_stored') or [], built.get('stored') or [],
                         'stored: ')
    return fails


_CONDITION_WORDS_RE = re.compile(r"\b(?:only if|if|unless|only for|except|as long as|provided)\b", re.I)


def _printed_condition(text: str) -> bool:
    """The row prints a condition of its own (check lines aside)."""
    plain = re.sub(r"\bcheck:[^;]*", ' ', str(text or ''), flags=re.I)
    return bool(_CONDITION_WORDS_RE.search(plain))


_CONDITION_CLAUSE_RE = re.compile(
    r"\b(?:only if|if|unless|only for|except|as long as|provided)\b[^;.!?·]*", re.I)


def _flat(text: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r"[^\w$']+", ' ', str(text or '').casefold())).strip()


def _unsourced_conditions(case: dict, rows: List[dict]) -> List[str]:
    """Review round 18: every condition a fact-copy row prints must be in
    the case's own emails, whatever its expectation checks. Check lines
    are the shadow's own words and are not conditions."""
    source = _flat(' '.join(f"{e.get('subject') or ''} {e.get('body') or ''} "
                            f"{e.get('attachment_text') or ''}" for e in case.get('emails') or []))
    fails = []
    for r in rows:
        plain = re.sub(r"\bcheck:[^;]*", ' ', str(r.get('text') or ''), flags=re.I)
        for m in _CONDITION_CLAUSE_RE.finditer(plain):
            words = _flat(m.group(0))
            if words and words not in source:
                fails.append(f'printed condition "{m.group(0).strip()}" is not in any source email ({_describe(r)})')
    return fails


def _check_rows(expectations: List[dict], rows: List[dict], prefix: str) -> List[str]:
    fails: List[str] = []
    for i, exp in enumerate(expectations):
        label = prefix + (exp.get('label') or f'expectation {i + 1}')
        find = exp.get('find') or {}
        hits = _select(rows, find)
        blank_ok = bool(exp.get('blank_ok'))
        if exp.get('absent'):
            if hits:
                fails.append(f'{label}: expected no row, found '
                             + '; '.join(_describe(h) for h in hits))
            continue
        if 'count' in exp:
            if len(hits) != int(exp['count']):
                fails.append(f'{label}: expected {exp["count"]} row(s), found {len(hits)}: '
                             + '; '.join(_describe(h) for h in hits))
            continue
        if exp.get('absent_or_undated'):
            for h in hits:
                if h['date']:
                    fails.append(f'{label}: expected no row or an undated one, found {_describe(h)}')
            continue
        if not hits:
            fails.append(f'{label}: no row matched {json.dumps(find)}')
            continue
        for h in hits:
            d = _describe(h)
            # ``blank_ok``: with no second reader a blank is acceptable,
            # a wrong value never is.
            if 'date' in exp and h['date'] != exp['date'] and not (blank_ok and not h['date']):
                fails.append(f'{label}: date is {h["date"] or "none"}, expected {exp["date"]} ({d})')
            if 'end_date' in exp and (h['end_date'] or '') != exp['end_date'] \
                    and not (blank_ok and not h['end_date']):
                fails.append(f'{label}: end date is {h["end_date"] or "none"}, expected {exp["end_date"]} ({d})')
            for bad in _as_list(exp.get('date_not')):
                if h['date'] == bad:
                    fails.append(f'{label}: date must not be {bad} ({d})')
            if exp.get('undated') and h['date']:
                fails.append(f'{label}: must be undated, has {h["date"]} ({d})')
            for s in _as_list(exp.get('time_has')):
                if not _has(s, h['time']) and not (blank_ok and not _norm(h['time'])):
                    fails.append(f'{label}: time "{h["time"]}" lacks "{s}" ({d})')
            for s in _as_list(exp.get('time_lacks')):
                if _norm(s) in _norm(h['time']):
                    fails.append(f'{label}: time "{h["time"]}" must not say "{s}" ({d})')
            if exp.get('no_time') and _norm(h['time']):
                fails.append(f'{label}: must carry no clock, has "{h["time"]}" ({d})')
            for s in _as_list(exp.get('text_has')):
                # With ``blank_ok`` only a MISSING fact passes, never a
                # wrong one: an amount may be missing only when the row
                # prints no amount at all; a condition only when the row
                # says it needs checking (a check line, or a neutral note),
                # never as a bare request for everyone.
                if blank_ok and not _has(s, h['text']) and not _norm(s).startswith(('check', 'deadline')):
                    if '$' in s and '$' not in h['text']:
                        continue
                    # A missing condition passes only when the row says so
                    # (its own condition check line) or is a neutral note.
                    # Never when the row prints some OTHER condition: a
                    # wrong condition always fails (review round 17).
                    if '$' not in s and not _printed_condition(h['text']) and (
                            'check: may be only for some families' in _norm(h['text'])
                            or _norm(h['title']).startswith('note from')):
                        continue
                if not _has(s, h['text']):
                    fails.append(f'{label}: the row never says "{s}" ({d})')
            any_of = _as_list(exp.get('text_has_any'))
            if any_of and not any(_has(s, h['text']) for s in any_of):
                fails.append(f'{label}: the row says none of {any_of} ({d})')
            for s in _as_list(exp.get('text_lacks')):
                if _norm(s) in _norm(h['text']):
                    fails.append(f'{label}: the row must not say "{s}" ({d})')
            for s in _as_list(exp.get('location_has')):
                if not _has(s, h['location']) and not (blank_ok and not _norm(h['location'])):
                    fails.append(f'{label}: place "{h["location"]}" lacks "{s}" ({d})')
            for s in _as_list(exp.get('location_lacks')):
                if _norm(s) in _norm(h['location']):
                    fails.append(f'{label}: place "{h["location"]}" must not say "{s}" ({d})')
            if exp.get('no_location') and _norm(h['location']):
                fails.append(f'{label}: must carry no place, has "{h["location"]}" ({d})')
            if 'kids' in exp and sorted(h.get('kids') or []) != sorted(_as_list(exp['kids'])) \
                    and not (blank_ok and not h.get('kids')):
                fails.append(f'{label}: kids printed {h.get("kids") or "none"}, '
                             f'expected {_as_list(exp["kids"]) or "none"} ({d})')
            if exp.get('not_calendar') and h['calendar']:
                fails.append(f'{label}: printed from a stored calendar ({d})')
            if 'hidden' in exp and bool(h.get('hidden')) != bool(exp['hidden']):
                fails.append(f'{label}: hidden is {bool(h.get("hidden"))}, '
                             f'expected {bool(exp["hidden"])} ({d})')
    return fails


_AMOUNT_IN_TEXT = re.compile(r'\$\s?\d+(?:,\d{3})*(?:\.\d{1,2})?(?!\d|[,.]\d)')


def _has(want: str, text: str) -> bool:
    """``want`` appears in ``text`` as a whole value, never as part of a
    longer one: "$15" is not in "$150", "$20" is not "$20 per child",
    "1:00 PM" is not in "11:00 PM", "Room 1" is not in "Room 12"."""
    w, t = _norm(want), _norm(text)
    if not w:
        return True
    m = _AMOUNT_IN_TEXT.match(w)
    if m:
        unit = w[m.end():].strip()
        for hit in _AMOUNT_IN_TEXT.finditer(t):
            if hit.group(0).replace(' ', '') != m.group(0).replace(' ', ''):
                continue
            after = re.split(r'[;,.()]', t[hit.end():], maxsplit=1)[0].strip()
            if unit and (after == unit or after.startswith(unit + ' ')):
                return True
            if not unit and not re.match(r'(?:per|each|a|an|/)\b|/', after):
                return True
        return False
    # A value's number never runs into a longer one; words keep their stems
    # ("cancel" is in "cancelled").
    pre = r'(?<![0-9])' if w[0].isdigit() else ''
    post = r'(?![0-9a-z])' if w[-1].isdigit() or re.search(r'\d', w) else ''      # "Room 1" is not "Room 1A"
    return bool(re.search(pre + re.escape(w) + post, t))


def _describe(r: dict) -> str:
    bits = [f'[{r["kind"]}] {r["title"]}']
    if r['date']:
        bits.append(r['date'] + (f'..{r["end_date"]}' if r['end_date'] else ''))
    if r['time']:
        bits.append(r['time'])
    if r['location']:
        bits.append('@ ' + r['location'])
    elif r.get('draft_location'):
        bits.append('(draft place not printed: ' + r['draft_location'] + ')')
    if r.get('hidden'):
        bits.append('[hidden: ' + (r.get('hidden_reason') or '?') + ']')
    if r['description']:
        bits.append('"' + r['description'][:80] + '"')
    return ' '.join(bits)


# ------------------------------------------------------------------- runs

def is_account_isolation_refusal(built: dict) -> bool:
    """True only for the structured refusal the design asks for: the error
    code names account isolation AND nothing was rendered or returned."""
    if not isinstance(built, dict) or not built.get('error'):
        return False
    if (built.get('error_code') or '') != ACCOUNT_ISOLATION_REFUSAL:
        return False
    if built.get('rows') or built.get('html') or built.get('rows_returned_with_error'):
        return False
    return True


def run_case(case: dict) -> dict:
    """One case. ``status`` is one of pass / fail / error / skipped.

    ``fail`` means the letter said something it must not, or left out
    something it must say. ``error`` means the harness or the build broke
    (a crash, a build that returned an error) and nothing was graded; the
    test file fails on any error regardless of the baseline. A case marked
    ``fail_closed_ok`` turns a build error that refuses to send into a pass,
    because refusing is what that case asks for."""
    if case.get('needs_model') and not live_writer_enabled():
        return {'id': case['id'], 'type': case['type'], 'status': 'skipped',
                'failures': ['needs a real writer; set LETTER_FACTS_LIVE_WRITER=1'],
                'rows': [], 'writer': {'vendor': 'none', 'model': ''}}
    try:
        built = build_case(case)
    except Exception as exc:  # noqa: BLE001
        import traceback
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [f'crashed: {exc!r}', traceback.format_exc()[-800:]],
                'rows': []}
    if built.get('error'):
        if is_account_isolation_refusal(built) and case.get('fail_closed_ok'):
            return {'id': case['id'], 'type': case['type'], 'status': 'pass',
                    'failures': [], 'rows': [],
                    'note': f'build refused to send (account isolation): '
                            f'{built["error"]}'}
        why = f'build failed: {built["error"]}'
        if case.get('fail_closed_ok'):
            why += (' (not the structured account-isolation refusal, so this '
                    'is an error, not a pass)')
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [why], 'rows': []}
    try:
        fails = check_expectations(case, built)
    except Exception as exc:  # noqa: BLE001
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [f'grading crashed: {exc!r}'], 'rows': []}
    return {'id': case['id'], 'type': case['type'],
            'status': 'pass' if not fails else 'fail', 'failures': fails,
            'rows': built.get('rows') or [], 'stored': built.get('stored') or [],
            'writer': built.get('writer') or {}}


def live_run_gaps(results: List[dict]) -> List[str]:
    """With the live switch on, every real-writer case must have RUN. A
    case still skipped (no key, no case) is a gap that fails the run, and
    so is a live result with no writer recorded, because the release
    gate must name the writer that passed."""
    if not live_writer_enabled():
        return []
    gaps = []
    for r in results:
        if r['status'] == 'skipped':
            gaps.append(f"{r['id']}: still skipped under LETTER_FACTS_LIVE_WRITER=1")
    live = [r for r in results if (r.get('writer') or {}).get('vendor')
            not in ('', 'canned', 'none', None)]
    if not live:
        gaps.append('no case ran against the real writer')
    for r in live:
        if not (r.get('writer') or {}).get('model'):
            gaps.append(f"{r['id']}: ran live but the writer model is not recorded")
    return gaps


def run_all(cases=None) -> List[dict]:
    return [run_case(c) for c in (cases or load_cases())]


def counts(results: List[dict]) -> Dict[str, dict]:
    out: Dict[str, dict] = {t: {'failing': 0, 'passing': 0, 'skipped': 0,
                               'errors': 0, 'failing_ids': [], 'error_ids': []}
                            for t in TYPES}
    for r in results:
        bucket = out[r['type']]
        if r['status'] == 'skipped':
            bucket['skipped'] += 1
        elif r['status'] == 'pass':
            bucket['passing'] += 1
        elif r['status'] == 'error':
            bucket['errors'] += 1
            bucket['error_ids'].append(r['id'])
        else:
            bucket['failing'] += 1
            bucket['failing_ids'].append(r['id'])
    return out


def errors(results: List[dict]) -> List[dict]:
    """Every case that could not be graded. Any entry fails the build."""
    return [r for r in results if r['status'] == 'error']


def compare_to_baseline(results: List[dict], baseline: dict) -> List[str]:
    """Plain-words reasons the run is worse than the baseline. Empty = fine."""
    if not baseline:
        return ['no baseline recorded; run `python letter_facts_eval.py baseline`']
    now = counts(results)
    base = baseline.get('types') or {}
    worse: List[str] = []
    for t in TYPES:
        allowed = int((base.get(t) or {}).get('failing', 0))
        got = now[t]['failing']
        if got > allowed:
            new = sorted(set(now[t]['failing_ids'])
                         - set((base.get(t) or {}).get('failing_ids') or []))
            worse.append(f'{t}: {got} failing, baseline allows {allowed}'
                         + (f' (newly failing: {", ".join(new)})' if new else ''))
    return worse


def baseline_regressions(new: dict, old: dict) -> List[str]:
    """Where ``new`` allows more failures than ``old``, per type. Used
    both by the baseline command (refuses) and by CI against the copy on
    main (fails), so a regenerated file can never carry a regression.

    A newer ``harness`` version may raise a type's count only by the
    newly failing cases it names in ``harness_reveals`` with a reason;
    any other rise, or an older or equal version raising a count, is a
    regression."""
    worse = []
    new_t = (new or {}).get('types') or {}
    old_t = (old or {}).get('types') or {}
    new_v = int((new or {}).get('harness') or 1)
    old_v = int((old or {}).get('harness') or 1)
    reveals = (new or {}).get('harness_reveals') or {}
    for t in TYPES:
        n = int((new_t.get(t) or {}).get('failing', 0))
        o = int((old_t.get(t) or {}).get('failing', 0))
        if n <= o:
            continue
        if new_v > old_v:
            newly = sorted(set((new_t.get(t) or {}).get('failing_ids') or [])
                           - set((old_t.get(t) or {}).get('failing_ids') or []))
            named = [i for i in newly if str(reveals.get(i) or '').strip()]
            if newly and len(named) == len(newly) and n - o == len(newly):
                continue
            unnamed = [i for i in newly if i not in named]
            worse.append(f'{t}: {n} failing, was {o}; harness {old_v} -> {new_v} '
                         f'may only reveal cases named with a reason'
                         + (f' (unnamed: {", ".join(unnamed)})' if unnamed else ''))
            continue
        worse.append(f'{t}: {n} failing, was {o}')
    return worse


def baseline_on_main() -> dict:
    """The baseline as committed on main (``origin/main`` first, then a local
    ``main``), or {} when neither can be read or the file is not there yet.
    The workflow fetches main before the tests run so this works on a
    shallow checkout."""
    import subprocess
    rel = os.path.relpath(BASELINE_PATH, HERE).replace(os.sep, '/')
    for ref in ('origin/main', 'main'):
        try:
            out = subprocess.run(
                ['git', 'show', f'{ref}:{rel}'], cwd=HERE,
                capture_output=True, text=True, timeout=20)
        except Exception:  # noqa: BLE001
            continue
        if out.returncode == 0 and out.stdout.strip():
            try:
                return json.loads(out.stdout)
            except ValueError:
                continue
    return {}


def write_baseline(results: List[dict], allow_worse: bool = False,
                   reveals: Dict[str, str] = None) -> dict:
    """Save today's counts. Refuses when any type would allow more
    failures than the committed file does, unless ``allow_worse`` (which CI
    still rejects against main) or the rise is exactly the cases a newer
    harness ``reveals`` (id -> reason, written into the file). Refuses
    outright when any case errored: a baseline must describe graded
    cases, not a broken harness."""
    bad = errors(results)
    if bad:
        raise RuntimeError('refusing to write a baseline with errors: '
                           + ', '.join(r['id'] for r in bad))
    now = counts(results)
    failing_now = {r['id'] for r in results if r['status'] == 'fail'}
    reveals = {k: v for k, v in (reveals or {}).items() if k in failing_now}
    payload = {
        'recorded_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
        'rule': 'a later change may not raise the failing count of any type; '
                'lower it, then save the new baseline in a reviewed change',
        'harness': HARNESS_VERSION,
        'harness_reveals': reveals,
        'types': {t: {'failing': now[t]['failing'],
                      'of': now[t]['failing'] + now[t]['passing'],
                      'skipped': now[t]['skipped'],
                      'failing_ids': sorted(now[t]['failing_ids'])}
                  for t in TYPES},
    }
    existing = load_baseline()
    worse = baseline_regressions(payload, existing) if existing else []
    if worse and not allow_worse:
        raise RuntimeError('refusing to raise the baseline: ' + '; '.join(worse)
                           + ' (pass --allow-worse to override locally; CI '
                             'still rejects it against main)')
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    with open(BASELINE_PATH, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, sort_keys=False)
        fh.write('\n')
    return payload


def _print_results(results: List[dict]) -> None:
    for r in results:
        mark = {'pass': 'PASS', 'fail': 'FAIL', 'skipped': 'SKIP',
                'error': 'ERROR'}[r['status']]
        print(f'{mark:<5} {r["type"]:<14} {r["id"]}')
        if r.get('note'):
            print(f'      . {r["note"]}')
        w = r.get('writer') or {}
        if w.get('vendor') not in (None, '', 'canned', 'none'):
            print(f'      . writer: {w.get("vendor")} {w.get("model")}')
        for f in r['failures']:
            print(f'      - {f}')
    now = counts(results)
    print()
    print(f'{"type":<14} {"failing":>8} {"passing":>8} {"skipped":>8} {"errors":>8}')
    for t in TYPES:
        c = now[t]
        print(f'{t:<14} {c["failing"]:>8} {c["passing"]:>8} {c["skipped"]:>8} '
              f'{c["errors"]:>8}')
    bad = errors(results)
    if bad:
        print(f'\n{len(bad)} case(s) could not be graded; that fails the build '
              'whatever the baseline says.')
    for g in live_run_gaps(results):
        print(f'LIVE RUN GAP: {g}')


def main(argv: List[str]) -> int:
    allow_worse = '--allow-worse' in argv
    argv = [a for a in argv if a != '--allow-worse']
    # --reveal=CASE_ID:why this case fails now that the harness is honest
    reveals: Dict[str, str] = {}
    for a in list(argv):
        if a.startswith('--reveal='):
            cid, _, why = a[len('--reveal='):].partition(':')
            reveals[cid.strip()] = why.strip()
            argv.remove(a)
    cmd = argv[1] if len(argv) > 1 else 'run'
    only = argv[2:] if len(argv) > 2 else []
    cases = load_cases()
    if only:
        cases = [c for c in cases if c['id'] in only]
    results = run_all(cases)
    if cmd == 'run':
        _print_results(results)
        return 0
    if cmd == 'baseline':
        if only:
            print('refusing to write a baseline from a subset of cases')
            return 2
        try:
            payload = write_baseline(results, allow_worse=allow_worse,
                                     reveals=reveals)
        except RuntimeError as exc:
            _print_results(results)
            print(f'\n{exc}')
            return 1
        _print_results(results)
        print(f'\nbaseline written to {BASELINE_PATH}')
        print(json.dumps(payload['types'], indent=2))
        return 0
    if cmd == 'diff':
        _print_results(results)
        worse = compare_to_baseline(results, load_baseline())
        on_main = baseline_on_main()
        if on_main:
            worse += [f'baseline file vs main: {w}'
                      for w in baseline_regressions(load_baseline(), on_main)]
        print()
        if errors(results) or live_run_gaps(results):
            return 1
        if worse:
            print('WORSE THAN BASELINE:')
            for w in worse:
                print('  ' + w)
            return 1
        print('not worse than the baseline')
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
