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

Two modes (Astra's plan, Oct 19). The **component** mode above switches
off every model step after the writer, so it proves those steps' code and
nothing about the path the live site takes. The **full path** mode
(``--full-path``) runs each case with every flag at its CODE default plus
the values recorded from the live site (``recorded_config.json``), calls
the engine the way main.py does (checker on, opening-letter reads on),
gathers the mail through the live loader instead of handing it in, and
answers each model step from ``canned_replies.json``. A step with no
canned reply is an error. On a one-brain letter the checker and the
opening-letter deep review are never reached (the one-brain branch
returns before them, on the live site too), so the steps the full path
adds are the opening letters' second read, the date second read and the
same-fact judge. It has its own baseline
(``baseline_full_path.json``) under the same rules. See "the full path"
below for what it does and does not prove.

    python letter_facts_eval.py run        # every case, pass or fail, why
    python letter_facts_eval.py diff       # today's run against the baseline
    python letter_facts_eval.py baseline   # save today's counts (reviewed change;
                                           # refuses to raise any type's count)
    ... --full-path                        # any of the three, in the full path
    python letter_facts_eval.py seed-canned        # neutral reply for each new step
    python letter_facts_eval.py record --full-path # live only: save real replies
    python letter_facts_eval.py import-flags FLAGS.json --by="who, when"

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
# The full-path mode (see "Two modes" in the module doc) keeps its own
# baseline, its own canned model replies and the recorded flag values.
FULL_BASELINE_PATH = os.path.join(FIXTURE_DIR, 'baseline_full_path.json')
CANNED_PATH = os.path.join(FIXTURE_DIR, 'canned_replies.json')
RECORDED_CONFIG_PATH = os.path.join(FIXTURE_DIR, 'recorded_config.json')

COMPONENT = 'component'
FULL_PATH = 'full_path'
MODES = (COMPONENT, FULL_PATH)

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


def baseline_path(mode: str = COMPONENT) -> str:
    return FULL_BASELINE_PATH if mode == FULL_PATH else BASELINE_PATH


def load_baseline(mode: str = COMPONENT) -> dict:
    path = baseline_path(mode)
    if not os.path.exists(path):
        return {}
    with open(path, encoding='utf-8') as fh:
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
        db.add_child(uid, k['name'], school=k.get('school'), grade=k.get('grade'))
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


# ------------------------------------------------------- the full path
#
# Astra's consolidated plan (Oct 19): the component run above switches off
# the first letters' second read, the same-fact judge, the date second
# read, reminder memory, the clean letter and the checker, even with the
# real writer on, so it proves the steps it runs and says nothing about the
# complete path the live site takes. The full path closes that gap:
#
# * Every flag takes its CODE default. Each environment variable the code
#   reads (a scan of the repo's own ``os.environ`` / ``getenv`` reads) is
#   cleared for the build, except the test suite's own safety switches and
#   the temporary database. Then ``recorded_config.json`` is laid on top:
#   the values Alix pastes from /admin/flags, which is the only way to know
#   what the live site actually runs (it cannot be read from a test).
# * The build is called the way main.py calls it for a scheduled letter:
#   ``check=True`` and ``first_double_check=True``.
# * Every model client the build creates is a stand-in. In canned mode it
#   answers each call from ``canned_replies.json`` (per case, per step, in
#   call order) and never reaches a network. A step the build reaches with
#   no canned reply left is an ERROR for that case, never a skip and never
#   a pass, because the steps are fail-open: a missing reply would
#   otherwise read exactly like a clean one. Under LETTER_FACTS_LIVE_WRITER=1
#   the steps call the real models, and every reply is recorded on the
#   result so a live run can replace the hand-written canned replies.
# * The checker (run_check) and the opening-letter deep review are NEVER
#   reached on a one-brain letter, in either mode and on the live site: the
#   one-brain branch of run_oneshot_digest returns before them. On these
#   letters the second reader's house (CHECK_VENDOR) is used only by the
#   readers that build its client: the opening letters' second read, the
#   date second read and the same-fact judge. The canned replies carry no
#   checker or deep-review entries for that reason, and a stale entry for
#   either would fail the build.
# * A live model call that fails (timeout, 401, an account with no credit)
#   is recorded as an error for that step and re-raised into the step,
#   which then fails open as it would on the site; the case is an ERROR.
# * The school-calendar web lookup is canned in BOTH modes: the schools in
#   the fixture are invented, and a live web search would find a real school
#   of the same name and store its calendar. Its canned reply is what the
#   lookup returns when nothing is found.

FULL_PATH_HARNESS_VERSION = 1

# Not product switches: the suite's own "never send, never schedule"
# guards and where the temporary database lives. Everything else the code
# reads from the environment is cleared in the full path.
_FULL_PATH_KEEP = frozenset({
    'CODE_TEST_SENDS_DISABLED', 'RENDER_PROBES_DISABLED',
    'EXTRACT_TRIALS_DISABLED', 'SCHEDULER_DISABLED', 'ACCOUNT_DIAG_DISABLED',
    'DATABASE_PATH', 'DATABASE_BACKEND', 'DATABASE_URL', 'PG_TEST_URL',
    'LETTER_FACTS_LIVE_WRITER', 'LETTER_FACTS_MODE',
})
_KEY_NAMES = ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'XAI_API_KEY')
# Canned mode stands in for a site that HAS its keys (production does), so
# the code takes the branch that builds a client instead of the "no key,
# skip" branch. Every client constructor is replaced, so this string can
# never reach a provider.
CANNED_KEY = 'letter-facts-canned-not-a-key'
# The cases are one-brain letters and the component run already forces the
# one-brain engine on. Its code default is OFF and the live site turns it on
# in Render (CLAUDE.md: widened to every 2.0 family 2026-09-03), so with no
# recorded config the full path would build a letter no family gets. It is
# the ONE value the harness forces, it is reported on every result, and a
# recorded config that disagrees with it stops the run.
FULL_PATH_FORCED = {'ONESHOT_ONE_BRAIN_TWO_LAYER': '1'}
# The one network step that is canned in both modes (see above).
ALWAYS_CANNED = ('school_calendar_lookup',)

# A flag can be read through a constant (``FLAG = 'X'`` then
# ``os.environ.get(FLAG)``) or a helper (``_killsw_on('X')``), so "a name
# the code reads" is any quoted SCREAMING_SNAKE literal in the repo's
# Python. The process's own variables are never touched.
_NAME_LITERAL_RE = re.compile(r"""['"]([A-Z][A-Z0-9_]{2,})['"]""")
_PROCESS_ENV_RE = re.compile(
    r'^(PATH|HOME|USER|LOGNAME|SHELL|PWD|OLDPWD|TERM|LANG|LANGUAGE|TZ|HOSTNAME'
    r'|TMPDIR|TEMP|TMP|CI|SSL_CERT_FILE|SSL_CERT_DIR|REQUESTS_CA_BUNDLE'
    r'|CURL_CA_BUNDLE|NODE_EXTRA_CA_CERTS|HTTPS?_PROXY|NO_PROXY|ALL_PROXY'
    r'|https?_proxy|no_proxy|VIRTUAL_ENV)$'
    r'|^(PYTHON|PYTEST_|LC_|GITHUB_|RUNNER_|ACTIONS_|PIP_|XDG_)')
_ENV_NAMES_CACHE: List[str] = []


def code_env_names() -> List[str]:
    """Every SCREAMING_SNAKE name the repo's own Python quotes: the set an
    environment variable must be in for the code to be able to read it."""
    if _ENV_NAMES_CACHE:
        return list(_ENV_NAMES_CACHE)
    names = set()
    for root, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if not d.startswith('.')
                   and d not in ('node_modules', 'venv', '.venv', '__pycache__')]
        for f in files:
            if not f.endswith('.py'):
                continue
            try:
                with open(os.path.join(root, f), encoding='utf-8',
                          errors='ignore') as fh:
                    names.update(_NAME_LITERAL_RE.findall(fh.read()))
            except OSError:
                continue
    _ENV_NAMES_CACHE.extend(sorted(names))
    return list(_ENV_NAMES_CACHE)


def load_recorded_config() -> dict:
    """The flag values recorded from the live site. Only ``values`` is
    applied; every other key is a note for the reader."""
    if not os.path.exists(RECORDED_CONFIG_PATH):
        return {'values': {}}
    with open(RECORDED_CONFIG_PATH, encoding='utf-8') as fh:
        data = json.load(fh)
    vals = data.get('values') or {}
    if not isinstance(vals, dict):
        raise ValueError('recorded_config.json: "values" must be an object')
    for k, v in vals.items():
        if not re.fullmatch(r'[A-Z][A-Z0-9_]{2,}', str(k)):
            raise ValueError(f'recorded_config.json: {k!r} is not a flag name')
        if k in _KEY_NAMES:
            raise ValueError('recorded_config.json must never hold an API key')
        if not isinstance(v, str):
            raise ValueError(f'recorded_config.json: {k} must be a string, '
                             'as Render stores it')
    data['values'] = dict(vals)
    return data


def full_path_config() -> dict:
    """What the full path sets, in one place for the result and the
    baseline: the recorded values, and how many code reads were cleared."""
    rec = load_recorded_config()
    return {'recorded': dict(rec.get('values') or {}),
            'forced': dict(FULL_PATH_FORCED),
            'recorded_by': rec.get('recorded_by') or '',
            'recorded_at': rec.get('recorded_at') or ''}


def _apply_full_path_env(stack: ExitStack, live: bool) -> dict:
    """Clear every environment variable the code reads (so each flag is its
    code default), then apply the recorded values. Canned mode sets a
    placeholder for every provider key; live mode keeps the real ones."""
    stack.enter_context(patch.dict(os.environ))
    cleared = []
    readable = set(code_env_names())
    for name in list(os.environ):
        if name not in readable or name in _FULL_PATH_KEEP:
            continue
        if _PROCESS_ENV_RE.match(name):
            continue
        if live and name in _KEY_NAMES:
            continue
        os.environ.pop(name, None)
        cleared.append(name)
    if not live:
        for k in _KEY_NAMES:
            os.environ[k] = CANNED_KEY
    applied = load_recorded_config().get('values') or {}
    for k, v in FULL_PATH_FORCED.items():
        if k in applied and applied[k].strip() != v:
            raise ValueError(
                f'recorded_config.json says {k}={applied[k]!r} but the full '
                f'path forces {v!r}; the cases need re-checking against the '
                'recorded engine before this can change')
        os.environ[k] = v
    for k, v in applied.items():
        os.environ[k] = v
    return {'cleared': sorted(cleared), 'applied': dict(applied),
            'forced': dict(FULL_PATH_FORCED)}


def load_canned() -> dict:
    if not os.path.exists(CANNED_PATH):
        return {}
    with open(CANNED_PATH, encoding='utf-8') as fh:
        data = json.load(fh)
    return data.get('cases') or {}


class CannedReplyMissing(RuntimeError):
    """A full-path step asked for a model reply the case does not have."""


# Which step a model call belongs to: the innermost frame of the call that
# sits in one of these modules (or functions) names it.
_STEP_MODULES = {
    'first_letter_read': 'second_read',
    'same_fact_judge': 'same_fact_judge',
    'date_second_read': 'date_second_read',
    'carry_forward': 'carry_forward_filter',
    'digest_spotcheck': 'deep_review',
    'reminder_memory': 'reminder_memory',
}
_STEP_FUNCS = {
    ('oneshot_digest', 'run_check'): 'checker',
    ('oneshot_digest', 'run_pre_send_deep_review'): 'deep_review',
    ('oneshot_digest', 'run_first_send_double_check'): 'deep_review',
}
_SEAM_FRAMES = {('oneshot_digest', '_messages_create'),
                ('oneshot_digest', '_create_once')}
# The engine functions that ARE the writer: the brief, its chunks, its
# JSON nudge and its source-correction retry. A model call from any other
# engine function is NOT assumed to be the writer (Astra, PR 691 review):
# it is an "other:" step, which has no canned reply and so errors.
_WRITER_FUNCS = frozenset({
    '_brief_daily', '_brief_chunk', '_brief_gathered', 'run_oneshot',
    '_extract_json_or_nudge', '_normalize_and_bind_sources',
})


def step_of_call() -> str:
    import inspect
    first_other = ''
    found = ''
    writer = False
    frame = inspect.currentframe()
    try:
        f = frame.f_back
        while f is not None:
            mod = os.path.splitext(os.path.basename(f.f_code.co_filename))[0]
            func = f.f_code.co_name
            # The OUTERMOST named step wins: the opening-letter deep review
            # reads through run_check, and that call is the deep review's.
            if (mod, func) in _STEP_FUNCS:
                found = _STEP_FUNCS[(mod, func)]
            elif mod in _STEP_MODULES:
                found = _STEP_MODULES[mod]
            if mod == 'oneshot_digest' and func in _WRITER_FUNCS:
                writer = True
            if (not found and not first_other and mod not in ('letter_facts_eval', 'llm_client')
                    and (mod, func) not in _SEAM_FRAMES):
                first_other = f'{mod}.{func}'
            f = f.f_back
    finally:
        del frame
    if found:
        return found
    if writer:
        return 'writer'
    return 'other:' + (first_other or 'unknown')


def caller_of_call() -> str:
    """The innermost engine function behind a model call, for the report
    (which writer call this was: the brief, a look-back, a rescue)."""
    import inspect
    frame = inspect.currentframe()
    try:
        f = frame.f_back
        while f is not None:
            mod = os.path.splitext(os.path.basename(f.f_code.co_filename))[0]
            if (mod not in ('letter_facts_eval', 'llm_client', 'mock')
                    and (mod, f.f_code.co_name) not in _SEAM_FRAMES):
                return f'{mod}.{f.f_code.co_name}'
            f = f.f_back
    finally:
        del frame
    return ''


def _text_response(text: str, model: str = ''):
    return SimpleNamespace(
        content=[SimpleNamespace(type='text', text=text)], usage=None,
        stop_reason='end_turn', model=model, id='letter-facts-canned')


# What each step's model says when it finds nothing to change, in the
# shape that step parses. Used ONLY by ``seed-canned`` to write a reply the
# reviewer can read; never served silently at run time. Each is marked
# ``hand-written`` in canned_replies.json until a live run replaces it.
NEUTRAL_REPLIES = {
    'checker': {'flag': []},
    'deep_review': {'findings': []},
    'second_read': {'additions': [], 'details': [], 'twins': []},
    'date_second_read': {'rows': []},
    'same_fact_judge': {'pairs': []},
    'carry_forward_filter': {'drop': []},
    'school_calendar_lookup': {'outcome': 'nothing', 'stored': False,
                               '_candidate': None, 'winner': None,
                               'calendar': None, 'reason': ''},
}
NEUTRAL_NOTE = ('hand-written neutral reply: the step finds nothing to '
                'change. Not a model recording; replace it with a reviewed '
                'reply from `letter_facts_eval.py record --full-path`.')


class StepRecorder:
    """Every model step a full-path build reached, the reply it got, and
    every step that asked for a canned reply the case does not have."""

    def __init__(self, case: dict, canned: dict, live: bool):
        self.case_id = case['id']
        self.writer_payload = case.get('writer')
        self.canned = canned or {}
        self.live = live
        self.calls: List[dict] = []
        self.missing: List[str] = []
        self.inbox: List[dict] = []
        self.discover = False
        self.discovered: List[str] = []
        self._cursor: Dict[str, int] = {}

    def canned_reply(self, step: str) -> str:
        if step == 'writer' and self.writer_payload is not None:
            self.calls.append({'step': 'writer', 'n': 0, 'source': 'case writer rows'})
            return json.dumps(self.writer_payload)
        replies = self.canned.get(step)
        n = self._cursor.get(step, 0)
        self._cursor[step] = n + 1
        if not isinstance(replies, list) or n >= len(replies):
            have = len(replies) if isinstance(replies, list) else 0
            if self.discover and step in NEUTRAL_REPLIES:
                # seed-canned only: note it and answer neutrally so the
                # build can go on to show the next step it reaches.
                self.discovered.append(step)
                self.calls.append({'step': step, 'n': n, 'source': 'seeded'})
                return json.dumps(NEUTRAL_REPLIES[step])
            why = (f'{step} call {n + 1} has no canned reply '
                   f'({have} recorded for this case)')
            self.missing.append(why)
            self.calls.append({'step': step, 'n': n, 'source': 'MISSING'})
            raise CannedReplyMissing(why)
        entry = replies[n]
        text = entry['text'] if isinstance(entry, dict) else str(entry)
        self.calls.append({'step': step, 'n': n, 'source': 'canned'})
        return text

    def record_live(self, step: str, text: str, model: str = ''):
        n = self._cursor.get(step, 0)
        self._cursor[step] = n + 1
        self.calls.append({'step': step, 'n': n, 'source': 'live',
                           'model': model, 'text': text})

    def steps(self) -> List[str]:
        return [c['step'] for c in self.calls]

    def unused(self) -> List[str]:
        """Canned replies no call asked for: a step the build used to reach
        and no longer does. The full path then proves less than it says,
        so the test file fails on these until the fixture is updated."""
        out = []
        for step, replies in sorted(self.canned.items()):
            n = len(replies) if isinstance(replies, list) else 0
            used = self._cursor.get(step, 0)
            if n > used:
                out.append(f'{step}: {n - used} of {n} canned repl'
                           f'{"y" if n == 1 else "ies"} never asked for')
        return out


class _CannedMessages:
    def __init__(self, recorder: StepRecorder):
        self._rec = recorder

    def create(self, **kw):
        return _text_response(self._rec.canned_reply(step_of_call()),
                              str(kw.get('model') or ''))


class _CannedClient:
    """Stands in for every Anthropic, xAI and OpenAI client in canned mode."""

    vendor = 'canned'

    def __init__(self, recorder: StepRecorder):
        self.messages = _CannedMessages(recorder)


class _RecordingMessages:
    def __init__(self, inner, recorder: StepRecorder):
        self._inner = inner
        self._rec = recorder

    def create(self, **kw):
        step = step_of_call()
        try:
            resp = self._inner.create(**kw)
        except Exception as exc:  # noqa: BLE001
            # A timeout, a 401 or an empty account: the step will fail open
            # and the letter will read as if it found nothing. On the
            # release gate that is an error for this step, never a pass.
            self._rec.missing.append(
                f'{step}: the live model call failed ({type(exc).__name__}: '
                f'{str(exc)[:160]})')
            self._rec.calls.append({'step': step, 'n': 0, 'source': 'FAILED',
                                    'model': str(kw.get('model') or '')})
            raise
        try:
            from llm_client import response_text
            text = response_text(resp)
        except Exception:  # noqa: BLE001
            text = ''
        self._rec.record_live(step, text, str(kw.get('model') or ''))
        return resp


class _RecordingClient:
    def __init__(self, inner, recorder: StepRecorder):
        self._inner = inner
        self.messages = _RecordingMessages(inner.messages, recorder)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _WriterStandInMessages:
    def __init__(self, owner):
        self._owner = owner

    def create(self, **kw):
        o = self._owner
        # The engine hands the WRITER's client to some readers too (the
        # opening-letter deep review when no separate checker is on), so
        # the step is named from the call, never assumed from the client.
        step = step_of_call()
        if step == 'writer':
            o.recorder.calls.append({'step': 'writer', 'n': 0,
                                     'source': 'case writer rows',
                                     'via': caller_of_call()})
            return _ns_response(o.recorder.writer_payload)
        if o.live:
            # Live: that reader talks to the real writer house, as it would
            # on the site.
            if o._real is None:
                import llm_client
                o._real = llm_client.make_client(timeout=180.0)
            return o._real.messages.create(**kw)
        return _text_response(o.recorder.canned_reply(step),
                              str(kw.get('model') or ''))


class _WriterStandIn:
    """The client the build is handed for its writer. The writer's call
    gets the case's rows; any other step that borrows this client gets its
    canned reply (or, live, the real writer-house model)."""

    vendor = 'canned-writer'

    def __init__(self, recorder: StepRecorder, live: bool):
        self.recorder = recorder
        self.live = live
        self._real = None
        self.messages = _WriterStandInMessages(self)


def _install_full_path_models(stack: ExitStack, recorder: StepRecorder,
                              od, live: bool) -> None:
    """Replace every model client constructor the build can reach."""
    import llm_client
    import school_calendar

    def canned_lookup(payload, seconds, command=None):
        result = json.loads(recorder.canned_reply('school_calendar_lookup'))
        # The real lookup echoes which school it was asked about; the
        # canned answer carries only what it found.
        school = str((payload or {}).get('school') or '')
        result.setdefault('school', school)
        result.setdefault('domain', str((payload or {}).get('domain') or ''))
        result.setdefault('school_key', school_calendar.school_key(school))
        return result
    stack.enter_context(patch.object(school_calendar, '_run_discovery_process',
                                     canned_lookup))

    real_messages_create = od._messages_create

    def dispatch(client, **kw):
        if isinstance(client, _WriterStandIn):
            return client.messages.create(**kw)
        return real_messages_create(client, **kw)
    stack.enter_context(patch.object(od, '_messages_create', dispatch))

    # The inbox is the fixture. A read of one original by id is answered
    # from it, the way Gmail would answer; any other Gmail read (a search,
    # a credentials load) is outside what the case can answer, so it is
    # recorded as a missing reply and the case errors.
    import amendment_source_context as asc
    import auth as _auth

    def fixture_original(mailbox_user_id, source_id):
        recorder.calls.append({'step': 'gmail_original', 'n': 0,
                               'source': 'fixture inbox'})
        for em in recorder.inbox:
            if str(em.get('gmail_id')) == str(source_id):
                out = dict(em)
                out['source_mailbox_user_id'] = str(mailbox_user_id)
                out['raw_html'] = ''
                return out
        return None
    stack.enter_context(patch.object(asc, 'fetch_original_source',
                                     fixture_original))

    def no_credentials(user_id, *a, **k):
        why = 'gmail: a read outside the fixture inbox asked for credentials'
        recorder.missing.append(why)
        recorder.calls.append({'step': 'gmail', 'n': 0, 'source': 'MISSING'})
        return None
    stack.enter_context(patch.object(_auth, 'get_user_credentials',
                                     no_credentials))

    factories = ('make_client', 'make_anthropic_check_client',
                 'make_openai_check_client', 'make_openai_writer_client')
    if live:
        for name in factories:
            real = getattr(llm_client, name)

            def wrapped(*a, _real=real, _name=name, **k):
                try:
                    return _RecordingClient(_real(*a, **k), recorder)
                except Exception as exc:  # noqa: BLE001
                    # No key, or the step switched off by a recorded flag:
                    # the step will fail open, which on a live run reads
                    # exactly like "found nothing". Name it.
                    step = step_of_call()
                    recorder.missing.append(
                        f'{step}: the real client could not be built '
                        f'({_name}: {exc})')
                    recorder.calls.append({'step': step, 'n': 0,
                                           'source': 'MISSING'})
                    raise
            stack.enter_context(patch.object(llm_client, name, wrapped))
        return
    for name in factories:
        stack.enter_context(patch.object(
            llm_client, name, lambda *a, **k: _CannedClient(recorder)))
    # Any client built straight from an SDK, outside llm_client.
    try:
        import anthropic
        stack.enter_context(patch.object(anthropic, 'Anthropic',
                                         lambda *a, **k: _CannedClient(recorder)))
    except ImportError:
        pass
    try:
        import openai
        stack.enter_context(patch.object(openai, 'OpenAI',
                                         lambda *a, **k: _CannedClient(recorder)))
    except ImportError:
        pass
    # Belt and braces: nothing in canned mode may open a socket.
    import socket

    def no_network(self, address, *a, **k):
        recorder.missing.append(f'network: tried to connect to {address!r}')
        raise OSError('letter facts canned mode: no network')
    stack.enter_context(patch.object(socket.socket, 'connect', no_network))


def build_case(case: dict, mode: str = COMPONENT) -> dict:
    """Run the real one-brain build for one case. Returns the finished
    ``parsed`` letter, the rendered HTML, and the rows read back.

    ``mode`` is ``component`` (the steps after the writer, every other
    model call off) or ``full_path`` (code defaults plus the recorded
    flags, every model step answered from the case's canned replies, or
    by the real models under LETTER_FACTS_LIVE_WRITER=1)."""
    if mode not in MODES:
        raise ValueError(f'unknown mode {mode!r}')
    full = mode == FULL_PATH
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
        recorder = None
        env_report = {}
        if full:
            env_report = _apply_full_path_env(stack, live=live_writer_enabled())
            for k, v in (case.get('env') or {}).items():
                os.environ[k] = v
        else:
            _apply_env(stack, case, live=live)
        stack.enter_context(patch.dict(os.environ, {
            'DATABASE_PATH': os.path.join(tmp, 'facts.db')}))
        db = Database(os.path.join(tmp, 'facts.db'))
        if case.get('other_account'):
            _seed_other_account(db, case['other_account'], letter_day)
        uid = _make_family(db, FAMILY_EMAIL, 'Sam', kids, timezone)

        writer_payload = case.get('writer')
        client = None if live else object()
        if not live and writer_payload is None:
            raise ValueError(f"{case['id']}: no writer rows and not a live run")
        if full:
            recorder = StepRecorder(case, load_canned().get(case['id']) or {},
                                    live=live_writer_enabled())
            recorder.discover = _SEEDING[0]
            _install_full_path_models(stack, recorder, od,
                                      live=live_writer_enabled())
            if client is not None:
                client = _WriterStandIn(recorder, live=live_writer_enabled())
        elif not live:
            def fake_writer(_client, **_kw):
                return _ns_response(writer_payload)
            stack.enter_context(patch.object(od, '_messages_create', fake_writer))
        stack.enter_context(patch.object(od, '_log_oneshot_call',
                                         lambda *a, **k: None))
        stack.enter_context(patch.object(od, 'record_writer_plan',
                                         lambda *a, **k: None))
        stack.enter_context(patch.object(od, '_lookback_already_claimed',
                                         lambda *a, **k: True))
        # The full path calls the engine the way main.py calls it for a
        # scheduled letter: the checker on, the opening-letter reads on.
        source_kwargs = {'emails': emails}
        if full:
            # The live site GATHERS its mail; it is never handed in. Several
            # steps run only on a gathered letter (the date second read, the
            # original-email fetch behind the date check), so the full path
            # serves the fixture through the same loader a paired household
            # uses instead of passing emails=.
            recorder.inbox = [dict(e) for e in emails]
            source_kwargs = {'live_source_loader':
                             lambda _kind, _day: [dict(e) for e in emails]}
        parsed = od.run_oneshot_digest(
            db, uid, persist=True, as_of=letter_day,
            check=full, first_double_check=full, client=client,
            caller_prefix='letter_facts_eval',
            school_retry_emails=[], school_retry_may1_emails=[],
            **source_kwargs)
        trace = {}
        if full:
            trace = {'model_calls': [dict(c) for c in recorder.calls],
                     'canned_missing': list(recorder.missing),
                     'seeded': list(recorder.discovered),
                     'canned_unused': recorder.unused(),
                     'env': env_report}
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
                    'rows_returned_with_error': len(leaked), **trace}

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
        if full:
            # The renderer can make model calls of its own; count them too.
            trace = {'model_calls': [dict(c) for c in recorder.calls],
                     'canned_missing': list(recorder.missing),
                     'seeded': list(recorder.discovered),
                     'canned_unused': recorder.unused(),
                     'env': env_report}
        return {'parsed': parsed, 'html': html, 'rows': rows, 'hidden': hidden,
                'stored': stored, 'error': '', **trace,
                'writer': writer_identity() if live else {'vendor': 'canned',
                                                          'model': ''}}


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
    fails += _check_rows(case.get('expect_stored') or [], built.get('stored') or [],
                         'stored: ')
    return fails


def _check_rows(expectations: List[dict], rows: List[dict], prefix: str) -> List[str]:
    fails: List[str] = []
    for i, exp in enumerate(expectations):
        label = prefix + (exp.get('label') or f'expectation {i + 1}')
        find = exp.get('find') or {}
        hits = _select(rows, find)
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
        if not hits:
            fails.append(f'{label}: no row matched {json.dumps(find)}')
            continue
        for h in hits:
            d = _describe(h)
            if 'date' in exp and h['date'] != exp['date']:
                fails.append(f'{label}: date is {h["date"] or "none"}, expected {exp["date"]} ({d})')
            if 'end_date' in exp and (h['end_date'] or '') != exp['end_date']:
                fails.append(f'{label}: end date is {h["end_date"] or "none"}, expected {exp["end_date"]} ({d})')
            for bad in _as_list(exp.get('date_not')):
                if h['date'] == bad:
                    fails.append(f'{label}: date must not be {bad} ({d})')
            if exp.get('undated') and h['date']:
                fails.append(f'{label}: must be undated, has {h["date"]} ({d})')
            for s in _as_list(exp.get('time_has')):
                if _norm(s) not in _norm(h['time']):
                    fails.append(f'{label}: time "{h["time"]}" lacks "{s}" ({d})')
            for s in _as_list(exp.get('time_lacks')):
                if _norm(s) in _norm(h['time']):
                    fails.append(f'{label}: time "{h["time"]}" must not say "{s}" ({d})')
            if exp.get('no_time') and _norm(h['time']):
                fails.append(f'{label}: must carry no clock, has "{h["time"]}" ({d})')
            for s in _as_list(exp.get('text_has')):
                if _norm(s) not in _norm(h['text']):
                    fails.append(f'{label}: the row never says "{s}" ({d})')
            any_of = _as_list(exp.get('text_has_any'))
            if any_of and not any(_norm(s) in _norm(h['text']) for s in any_of):
                fails.append(f'{label}: the row says none of {any_of} ({d})')
            for s in _as_list(exp.get('text_lacks')):
                if _norm(s) in _norm(h['text']):
                    fails.append(f'{label}: the row must not say "{s}" ({d})')
            for s in _as_list(exp.get('location_has')):
                if _norm(s) not in _norm(h['location']):
                    fails.append(f'{label}: place "{h["location"]}" lacks "{s}" ({d})')
            for s in _as_list(exp.get('location_lacks')):
                if _norm(s) in _norm(h['location']):
                    fails.append(f'{label}: place "{h["location"]}" must not say "{s}" ({d})')
            if exp.get('no_location') and _norm(h['location']):
                fails.append(f'{label}: must carry no place, has "{h["location"]}" ({d})')
            if exp.get('not_calendar') and h['calendar']:
                fails.append(f'{label}: printed from a stored calendar ({d})')
            if 'hidden' in exp and bool(h.get('hidden')) != bool(exp['hidden']):
                fails.append(f'{label}: hidden is {bool(h.get("hidden"))}, '
                             f'expected {bool(exp["hidden"])} ({d})')
    return fails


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


def run_case(case: dict, mode: str = COMPONENT) -> dict:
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
        built = build_case(case, mode=mode)
    except Exception as exc:  # noqa: BLE001
        import traceback
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [f'crashed: {exc!r}', traceback.format_exc()[-800:]],
                'rows': [], 'mode': mode}
    # Full path: a step the build reached with no canned reply was answered
    # by an exception the step swallowed (every step is fail-open), so the
    # letter reads as if that step found nothing. That is never a pass.
    missing = built.get('canned_missing') or []
    if missing:
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [f'step not answered: {m}' for m in missing],
                'rows': built.get('rows') or [], 'mode': mode,
                'model_calls': built.get('model_calls') or []}
    extra = {'mode': mode}
    if mode == FULL_PATH:
        extra['model_calls'] = built.get('model_calls') or []
        extra['canned_unused'] = built.get('canned_unused') or []
    if built.get('error'):
        if is_account_isolation_refusal(built) and case.get('fail_closed_ok'):
            return {'id': case['id'], 'type': case['type'], 'status': 'pass',
                    'failures': [], 'rows': [],
                    'note': f'build refused to send (account isolation): '
                            f'{built["error"]}', **extra}
        why = f'build failed: {built["error"]}'
        if case.get('fail_closed_ok'):
            why += (' (not the structured account-isolation refusal, so this '
                    'is an error, not a pass)')
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [why], 'rows': [], **extra}
    try:
        fails = check_expectations(case, built)
    except Exception as exc:  # noqa: BLE001
        return {'id': case['id'], 'type': case['type'], 'status': 'error',
                'failures': [f'grading crashed: {exc!r}'], 'rows': [], **extra}
    return {'id': case['id'], 'type': case['type'],
            'status': 'pass' if not fails else 'fail', 'failures': fails,
            'rows': built.get('rows') or [], 'stored': built.get('stored') or [],
            'writer': built.get('writer') or {}, **extra}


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


def run_all(cases=None, mode: str = COMPONENT) -> List[dict]:
    return [run_case(c, mode=mode) for c in (cases or load_cases())]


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


def steps_reached(results: List[dict]) -> Dict[str, List[str]]:
    """Full path only: case id -> the model steps its build called, in
    order (``second_read``, ``date_second_read``, ``checker`` ...)."""
    out = {}
    for r in results:
        calls = r.get('model_calls')
        if calls is None:
            continue
        out[r['id']] = [c['step'] for c in calls]
    return out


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


def baseline_on_main(mode: str = COMPONENT) -> dict:
    """The baseline as committed on main (``origin/main`` first, then a local
    ``main``), or {} when neither can be read or the file is not there yet.
    The workflow fetches main before the tests run so this works on a
    shallow checkout."""
    import subprocess
    rel = os.path.relpath(baseline_path(mode), HERE).replace(os.sep, '/')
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
                   reveals: Dict[str, str] = None,
                   mode: str = COMPONENT) -> dict:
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
        'harness': (FULL_PATH_HARNESS_VERSION if mode == FULL_PATH
                    else HARNESS_VERSION),
        'harness_reveals': reveals,
        'types': {t: {'failing': now[t]['failing'],
                      'of': now[t]['failing'] + now[t]['passing'],
                      'skipped': now[t]['skipped'],
                      'failing_ids': sorted(now[t]['failing_ids'])}
                  for t in TYPES},
    }
    if mode == FULL_PATH:
        payload['mode'] = FULL_PATH
        payload['config'] = full_path_config()
        payload['steps_reached'] = steps_reached(results)
    existing = load_baseline(mode)
    worse = baseline_regressions(payload, existing) if existing else []
    if worse and not allow_worse:
        raise RuntimeError('refusing to raise the baseline: ' + '; '.join(worse)
                           + ' (pass --allow-worse to override locally; CI '
                             'still rejects it against main)')
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    with open(baseline_path(mode), 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, sort_keys=False)
        fh.write('\n')
    return payload


def _print_results(results: List[dict]) -> None:
    for r in results:
        mark = {'pass': 'PASS', 'fail': 'FAIL', 'skipped': 'SKIP',
                'error': 'ERROR'}[r['status']]
        print(f'{mark:<5} {r["type"]:<14} {r["id"]}')
        if r.get('model_calls'):
            print('      . model steps: '
                  + ', '.join(f"{c['step']} ({c.get('source')})"
                              for c in r['model_calls']))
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


def config_from_admin_flags(flags_json: dict, recorded_by: str) -> dict:
    """Turn the JSON /admin/flags returns into recorded_config.json.

    /admin/flags never echoes a raw value, so only what it resolves can be
    recorded: an on/off switch that is SET becomes "1" or "0", an int its
    number, a three-state switch its resolved value. A switch that is not
    set is left out, because its code default is what the site runs. A list
    of accounts reports only a count, so it cannot be copied; those are
    named under ``not_recordable`` and the full path runs them at their code
    default, which the result says."""
    flags = (flags_json or {}).get('flags')
    if not isinstance(flags, dict):
        raise ValueError('expected the /admin/flags JSON, with a "flags" object')
    values, not_recordable = {}, {}
    for name, st in sorted(flags.items()):
        if not isinstance(st, dict) or not st.get('set'):
            continue
        if name in _KEY_NAMES:
            continue
        if 'count' in st:
            not_recordable[name] = (f"a list of {st.get('count')} value(s); "
                                    '/admin/flags reports only the count')
        elif 'allowed' in st:
            if st.get('value') is None:
                not_recordable[name] = 'enum did not resolve on the site'
            else:
                values[name] = str(st['value'])
        elif 'on' in st:
            values[name] = '1' if st.get('on') else '0'
        elif 'value' in st:
            if st.get('value') is None:
                not_recordable[name] = 'int did not parse on the site'
            else:
                values[name] = str(st['value'])
        else:
            not_recordable[name] = 'unknown shape'
    return {
        'about': RECORDED_CONFIG_ABOUT,
        'recorded_by': recorded_by,
        'recorded_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
        'values': values,
        'not_recordable': not_recordable,
    }


RECORDED_CONFIG_ABOUT = (
    'Flag values the live site runs, for the full-path mode of '
    'letter_facts_eval.py. Only "values" is applied, on top of every '
    "flag's code default. Fill it from /admin/flags with "
    '`python letter_facts_eval.py import-flags <saved /admin/flags JSON> '
    '--by="who, when"`; never type values in by hand. A flag that '
    '/admin/flags does not list, or reports only as a count, runs at its '
    'code default and is not proof of the live value.')


_SEEDING = [False]


def seed_canned(cases=None) -> Dict[str, Dict[str, int]]:
    """Add a hand-written neutral reply for every step a case reaches and
    has no canned reply for. Never changes an existing reply. Returns
    case id -> step -> how many replies were added."""
    cases = cases or load_cases()
    data = {'about': '', 'cases': {}}
    if os.path.exists(CANNED_PATH):
        with open(CANNED_PATH, encoding='utf-8') as fh:
            data = json.load(fh)
    data['about'] = CANNED_ABOUT
    store = data.setdefault('cases', {})
    added: Dict[str, Dict[str, int]] = {}
    _SEEDING[0] = True
    try:
        for c in cases:
            if c.get('needs_model'):
                # The writer is real on these, so only the always-canned
                # lookup can be seeded: one per registered school, which it
                # asks before the writer runs.
                if store.get(c['id'], {}).get('school_calendar_lookup'):
                    continue
                kids = c.get('kids') or [{'school': 'Hillcrest Elementary'}]
                schools = {k.get('school') for k in kids if k.get('school')}
                for _ in schools or {''}:
                    store.setdefault(c['id'], {}).setdefault(
                        'school_calendar_lookup', []).append(
                        {'text': json.dumps(
                            NEUTRAL_REPLIES['school_calendar_lookup']),
                         'recorded_by': NEUTRAL_NOTE})
                added.setdefault(c['id'], {})['school_calendar_lookup'] = len(
                    schools or {''})
                continue
            built = build_case(c, mode=FULL_PATH)
            for step in built.get('seeded') or []:
                store.setdefault(c['id'], {}).setdefault(step, []).append(
                    {'text': json.dumps(NEUTRAL_REPLIES[step]),
                     'recorded_by': NEUTRAL_NOTE})
                added.setdefault(c['id'], {})
                added[c['id']][step] = added[c['id']].get(step, 0) + 1
    finally:
        _SEEDING[0] = False
    data['cases'] = {k: store[k] for k in sorted(store)}
    with open(CANNED_PATH, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=2)
        fh.write('\n')
    return added


CANNED_ABOUT = (
    'Model replies the full-path mode of letter_facts_eval.py serves, per '
    'case and per step, in call order. A step the build reaches with no '
    'reply left here makes that case an ERROR. Each reply says who wrote '
    'it: "hand-written neutral reply" means a person wrote the answer a '
    'step gives when it finds nothing to change, so the canned run proves '
    'the full path RUNS with every step reached and the deterministic code '
    'around each step; it does not prove what a real model would change. '
    'A live run (LETTER_FACTS_LIVE_WRITER=1, `record --full-path`) writes '
    'real replies to canned_replies.recorded.json for review.')


def recorded_replies(results: List[dict]) -> dict:
    """From a LIVE full-path run: every real model reply, per case and
    step, in the shape ``canned_replies.json`` reads. A reviewer copies
    the cases they have read into the canned file; nothing is copied
    automatically, because a canned reply decides what the canned run
    proves."""
    out: Dict[str, Dict[str, list]] = {}
    for r in results:
        for c in r.get('model_calls') or []:
            if c.get('source') != 'live' or c['step'] in ALWAYS_CANNED:
                continue
            out.setdefault(r['id'], {}).setdefault(c['step'], []).append(
                {'text': c.get('text') or '',
                 'recorded_by': f"live run, model {c.get('model') or '?'}",
                 'recorded_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')})
    return {'about': 'Real replies from a live full-path run. Review each '
                     'one before copying it into canned_replies.json.',
            'cases': out}


def _write_recorded_replies(results: List[dict]) -> int:
    if not live_writer_enabled():
        print('record needs LETTER_FACTS_LIVE_WRITER=1 and --full-path')
        return 2
    path = (os.environ.get('LETTER_FACTS_RECORD_PATH')
            or os.path.join(FIXTURE_DIR, 'canned_replies.recorded.json'))
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(recorded_replies(results), fh, indent=2)
        fh.write('\n')
    _print_results(results)
    print(f'\nlive replies written to {path}')
    return 0


def main(argv: List[str]) -> int:
    allow_worse = '--allow-worse' in argv
    mode = FULL_PATH if '--full-path' in argv else COMPONENT
    argv = [a for a in argv if a not in ('--allow-worse', '--full-path')]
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
    if cmd == 'import-flags':
        by = ''
        for a in list(argv):
            if a.startswith('--by='):
                by = a[len('--by='):].strip()
        src = [a for a in argv[2:] if not a.startswith('--')]
        if not src or not by:
            print('usage: letter_facts_eval.py import-flags FLAGS.json --by="who, when"')
            return 2
        with open(src[0], encoding='utf-8') as fh:
            payload = config_from_admin_flags(json.load(fh), by)
        with open(RECORDED_CONFIG_PATH, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, indent=2)
            fh.write('\n')
        print(f"{len(payload['values'])} value(s) recorded, "
              f"{len(payload['not_recordable'])} not recordable")
        return 0
    if cmd == 'seed-canned':
        added = seed_canned(cases)
        print(json.dumps(added, indent=2))
        return 0
    results = run_all(cases, mode=mode)
    if cmd == 'run':
        _print_results(results)
        return 0
    if cmd == 'record':
        return _write_recorded_replies(results)
    if cmd == 'baseline':
        if only:
            print('refusing to write a baseline from a subset of cases')
            return 2
        try:
            payload = write_baseline(results, allow_worse=allow_worse,
                                     reveals=reveals, mode=mode)
        except RuntimeError as exc:
            _print_results(results)
            print(f'\n{exc}')
            return 1
        _print_results(results)
        print(f'\nbaseline written to {baseline_path(mode)}')
        print(json.dumps(payload['types'], indent=2))
        return 0
    if cmd == 'diff':
        _print_results(results)
        worse = compare_to_baseline(results, load_baseline(mode))
        on_main = baseline_on_main(mode)
        if on_main:
            worse += [f'baseline file vs main: {w}'
                      for w in baseline_regressions(load_baseline(mode), on_main)]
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
