"""Run the writer benchmark's frozen pack through the letter path customers get.

WHAT THIS IS

The writer benchmark (model_cost_bench.py) feeds a frozen pack of six emails
(the founder's own family, frozen as the owner-only pack, letter day
2026-08-22) to the letter writer and scores the letter against a ten row
checklist (oneshot_xai_compare.CARDINAL). It used to do that through `oneshot_xai_compare._run_brief`, an older letter mode that
production stopped using for customers. This module runs the same pack through
`oneshot_digest.run_oneshot_digest`, the call production makes, and scores the
rows a parent would see printed in the finished letter.

THE TWO PATHS

  older       oneshot_xai_compare._run_brief: the pre-September writer prompt,
              normalisation without the one-brain engine, the recover steps and
              the engine's own cap of five undated to-dos. Kept for comparison.
  production  the one-brain engine with its final clean-up (kid labels, folds,
              date checks), the two second readers (the date second read and
              the same-fact judge, both of which call a checker model), the
              real renderer and its to-do cap (todo_cap.most_urgent_v2), read
              back with letter_standard.parse and scored on the printed rows.

Every result carries the path that produced it, so an older result and a
production result are never mistaken for each other.

WHERE THIS DIFFERS FROM A REAL SEND

  * Established family, ordinary day. main.py calls the engine with
    first_double_check=True and the engine then decides from the family's
    history whether this is one of its first two letters. A temporary family
    has no history, so passing True would benchmark the opening letter read,
    which an established family never gets. This harness passes False.
  * Memory is empty: no yesterday's letter and no stored rows.
  * No web calendar lookups (SCHOOL_CALENDAR_LOOKUP, SCHOOL_CALENDAR_WEB_SEARCH
    and SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE are forced to 0).
  * The date second read resolves "this week" and "tomorrow" against the pack's
    own letter day, not the wall clock, because the pack is frozen on its day.
  * Production switches are the code defaults unless a recorded flags file is
    supplied (tests/fixtures/writer_bench/production_flags.json, filled only
    from a saved copy of the live site's admin flags page). The Render service
    is at its environment variable limit, so most production settings are the
    code defaults and a benchmark that guessed them would be guessing. Until
    that file is recorded every result is labelled NO_RECORD_LABEL ("code
    defaults, not live settings").
  * Mail is the frozen pack, served as gathered mail (live_source_loader) so
    the build treats it the way it treats a real gather. That is what lets the
    date second read run.
  * The family and its database are temporary and thrown away.

WHAT IT FORCES AND WHY

  FORCED_ENV forces the one-brain engine on, because production logs of
  Dec 3 2026 show every live letter took that path and the code default is
  off. HARNESS_ENV keeps a benchmark from emailing the founder, starting a
  pager agent or looking things up on the web. Nothing else is set; every other
  switch is whatever the process environment and the code defaults give.

EVERY PATCH THE RUNNER APPLIES (all undone when the run ends)

  oneshot_digest._log_oneshot_call           no-op; spend telemetry belongs to real sends
  oneshot_digest.record_writer_plan          no-op; it writes a plan note for real families
  oneshot_digest._lookback_already_claimed   True; a temporary family must not spend a lookback claim
  oneshot_digest._capture_for_grader         no-op; it would write a capture file for this address
  oneshot_digest._second_read_letter_day     the pack's letter day, not the wall clock
  amendment_source_context.fetch_original_source
                                             answers from the pack by gmail id, else None, so no Gmail
  auth.get_user_credentials                  returns None and records that it was asked
  email_service.send_email                   records the attempt and raises; a benchmark never sends
  notifications.send_email                   same, because that module imported the sender by name
  llm_client.make_check_client, make_openai_check_client,
  make_anthropic_check_client                wrapped to count builds and every checker call
  date_second_read.read_letter               wrapped to count what it read; keeps counts only
  same_fact_judge.judge, same_fact_judge.apply
                                             wrapped to count calls and folds; keeps counts only

The wrappers call the real function and return its result unchanged. No letter
step is re-implemented and none is replaced.

WHAT IT NEVER DOES

It never calls Gmail, never sends email, never writes outside its own temporary
directory and never stores a second reader's verdicts, changes or watched rows
(they hold letter text). `printed` holds the founder's own frozen pack (the only
family in this benchmark; never a customer) and is used for scoring only: no
caller may print it to a log.

The letter engine and the renderer write their usual log lines to stdout, and
some name a row title (the kid tag line, the to-do cap line).
run_production_letter captures those lines and drops them, so the benchmark
log carries no letter rows. It returns `engine_log_tags`, a count of the captured lines by leading
[tag], as evidence of which steps ran. `show_engine_log=True` prints the
captured text after the run, under one line that says what it is.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from unittest import mock

PATH_OLDER = 'older'
PATH_PRODUCTION = 'production'
PATHS = (PATH_OLDER, PATH_PRODUCTION)

PATH_ABOUT = {
    PATH_OLDER: (
        "The older letter mode (oneshot_xai_compare._run_brief): the "
        "pre-September writer prompt and clean-up, with the engine's cap of "
        "five undated to-dos. Production stopped using it for customers; "
        "kept for comparison only."),
    PATH_PRODUCTION: (
        "The letter path customers get: the one-brain engine, its final "
        "clean-up (kid labels, folds, date checks), the second readers, the "
        "real renderer and its to-do cap, scored on the rows the letter "
        "prints."),
}

_ONE_BRAIN_REASON = (
    'production logs, Dec 3 2026: every live letter build took the one-brain '
    'path; the code default is off')

FORCED_ENV = {
    'ONESHOT_ONE_BRAIN_TWO_LAYER': ('1', _ONE_BRAIN_REASON),
    'ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS': ('', _ONE_BRAIN_REASON),
}

HARNESS_ENV = {
    'ONESHOT_FAILCLOSED_ALERTS': (
        '0', 'a benchmark must never email the founder'),
    'LETTER_OUTAGE_PAGER_ENABLED': (
        '0', 'a benchmark must never start a pager agent'),
    'SCHOOL_CALENDAR_LOOKUP': (
        '0', 'no web lookups from a benchmark (a stated difference from '
             'production)'),
    'SCHOOL_CALENDAR_WEB_SEARCH': (
        '0', 'no web lookups from a benchmark (a stated difference from '
             'production)'),
    'SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE': (
        '0', 'no web lookups from a benchmark (a stated difference from '
             'production)'),
}

SECOND_READERS_OFF_ENV = {
    'SAME_FACT_JUDGE_ENABLED': (
        '0', 'second readers switched off for this run (--second-readers off)'),
    'DATE_SECOND_READ': (
        '0', 'second readers switched off for this run (--second-readers off)'),
}

PROTECTED_NAMES = frozenset({
    'ONESHOT_XAI_ENABLED', 'ONESHOT_XAI_WRITER_MODEL', 'IMAGE_OCR_MODEL',
    'XAI_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'DATABASE_PATH',
})

FLAGS_RECORD_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    'tests', 'fixtures', 'writer_bench', 'production_flags.json')

NO_RECORD_LABEL = 'code defaults, not live settings'
NO_RECORD_NOTE = (
    'The switches ran at the values written in the code (plus the one-brain '
    'switch and the safety switches the benchmark forces, and anything the '
    "run's own environment sets), not the values the live site runs with, "
    'because tests/fixtures/writer_bench/production_flags.json has not been '
    'filled from a saved copy of the live admin flags page '
    '(model_cost_bench.py --record-flags).')

_FLAGS_ABOUT = (
    "The switch states the live site reports on its admin flags page. This "
    "file is filled only from a saved copy of that page's JSON, with "
    "`python3 model_cost_bench.py --record-flags <saved file> --recorded-by "
    "\"who, when\"`, and is never typed by hand. While recorded_by is null "
    "the benchmark runs every switch at its code default (plus the forced "
    "one-brain switch) and says so on every result. Switches the page cannot "
    "report in full are listed under not_recordable and stay at their code "
    "default.")

_SAME_FACT_WORDS = {'fleet': '1', 'off': '0', 'pilot': 'pilot'}
_SAME_FACT_SCOPES = {'1': 'fleet', '0': 'off', 'pilot': 'pilot'}

_SECRET_SUFFIXES = ('_API_KEY', 'ADMIN_KEY', 'SECRET_KEY', 'ENCRYPTION_KEY')

STEP_DATE = 'date_second_read'
STEP_JUDGE = 'same_fact_judge'
STEP_OTHER = 'other'
_STEP = STEP_OTHER


# ---------------------------------------------------------------------------
# Recorded production flags
# ---------------------------------------------------------------------------

def _secret_name(name):
    upper = str(name).upper()
    return (upper.endswith(_SECRET_SUFFIXES) or 'TOKEN' in upper
            or 'SECRET' in upper)


def empty_flags_record():
    return {'about': _FLAGS_ABOUT, 'recorded_by': None, 'recorded_at': None,
            'values': {}, 'not_recordable': {}}


def flags_record_from_admin_json(flags_json, recorded_by):
    """Turn the JSON that GET /admin/flags returns into a flags record.

    Only switches the page reports as set are recorded. Bool and kill
    switches record their on state, ints their number, enums their resolved
    word. A list switch (the page reports only a count) and anything the page
    could not resolve go under not_recordable. A secret-looking name is never
    recorded."""
    who = str(recorded_by or '').strip()
    if not who:
        raise ValueError('recorded_by is required: say who recorded this and when')
    flags = flags_json.get('flags') if isinstance(flags_json, dict) else None
    if flags is None and isinstance(flags_json, dict):
        flags = flags_json
    if not isinstance(flags, dict):
        raise ValueError('the flags JSON has no "flags" object')
    values, not_recordable, unset = {}, {}, []
    for name in sorted(flags):
        state = flags[name]
        if not isinstance(state, dict):
            continue
        if _secret_name(name):
            if state.get('set'):
                not_recordable[name] = 'a secret-looking name, refused'
            continue
        if not state.get('set'):
            unset.append(name)
            continue
        if 'allowed' in state:
            if state.get('value') is None:
                not_recordable[name] = (
                    'the page could not resolve it to a value')
            else:
                values[name] = str(state['value'])
        elif 'count' in state and 'on' not in state:
            not_recordable[name] = (
                'a list of %s values; the page reports only the count'
                % state.get('count'))
        elif 'on' in state:
            values[name] = '1' if state.get('on') else '0'
        elif 'value' in state:
            if state['value'] is None:
                not_recordable[name] = 'the page could not read the number'
            else:
                values[name] = str(state['value'])
        else:
            not_recordable[name] = 'the page reported a shape this recorder does not know'
    record = empty_flags_record()
    record.update({
        'recorded_by': who,
        'recorded_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'values': values,
        'not_recordable': not_recordable,
        'unset': sorted(unset),
    })
    return record


def load_flags_record(path=None):
    path = path or FLAGS_RECORD_PATH
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return empty_flags_record()
    if not isinstance(data, dict):
        return empty_flags_record()
    record = empty_flags_record()
    record.update({k: data[k] for k in data if k in (
        'about', 'recorded_by', 'recorded_at', 'values', 'not_recordable',
        'unset')})
    return record


def write_flags_record(record, path=None):
    path = path or FLAGS_RECORD_PATH
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(record, fh, indent=2, sort_keys=False)
        fh.write('\n')
    return path


def _is_recorded(record):
    return bool(isinstance(record, dict) and record.get('recorded_by'))


def controlled_names():
    return set(PROTECTED_NAMES) | set(FORCED_ENV) | set(HARNESS_ENV)


def flags_env(record):
    """(env_to_set, names_to_unset, notes) for a record. An empty record
    (recorded_by null) changes nothing."""
    if not _is_recorded(record):
        return {}, [], []
    controlled = controlled_names()
    env, notes = {}, []
    for name, raw in sorted((record.get('values') or {}).items()):
        if _secret_name(name):
            notes.append('%s: a secret-looking name, not applied' % name)
            continue
        if name in controlled:
            notes.append('%s: controlled by the benchmark, not applied' % name)
            continue
        value = str(raw)
        if name == 'SAME_FACT_JUDGE_ENABLED':
            value = _SAME_FACT_WORDS.get(value.lower(), value)
        env[name] = value
    unset = [n for n in (record.get('unset') or [])
             if n not in controlled and not _secret_name(n)]
    return env, sorted(unset), notes


def flag_problems(record, overridden=()):
    """Plain sentences for every way the recorded flags and the code in this
    process disagree. Call it inside the run's environment."""
    if not _is_recorded(record):
        return []
    problems = []
    values = record.get('values') or {}
    for name, label in (('ONESHOT_ONE_BRAIN_TWO_LAYER', 'the one-brain engine'),
                        ('ONESHOT_XAI_ENABLED', 'Grok as the writer')):
        if str(values.get(name, '')).strip().lower() in ('0', 'false', 'no', 'off'):
            problems.append(
                'the recorded production flags say %s is off (%s is 0); this '
                'benchmark would be testing a path production does not use'
                % (label, name))
    skip = set(overridden)
    import date_second_read
    import llm_client
    import same_fact_judge
    checks = (
        ('DATE_SECOND_READ', date_second_read.scope, lambda v: v.lower()),
        ('SAME_FACT_JUDGE_ENABLED', same_fact_judge.scope,
         lambda v: _SAME_FACT_SCOPES.get(v.lower(), v.lower())),
        ('CHECK_VENDOR', llm_client.check_vendor, lambda v: v.lower()),
    )
    for name, resolver, norm in checks:
        if name not in values or name in skip:
            continue
        try:
            got = str(resolver())
        except Exception as exc:  # noqa: BLE001
            problems.append('%s could not be resolved: %s'
                            % (name, type(exc).__name__))
            continue
        want = norm(str(values[name]))
        if got != want:
            problems.append(
                'the recorded production flags say %s is %s but this process '
                'resolves it to %s' % (name, want, got))
    return problems


def flags_label(record):
    if not _is_recorded(record):
        return NO_RECORD_LABEL
    return 'recorded by %s at %s' % (record.get('recorded_by'),
                                     record.get('recorded_at') or 'an unknown time')


def settings_note(record):
    """The one-sentence reason behind NO_RECORD_LABEL, or '' once a record
    exists."""
    return '' if _is_recorded(record) else NO_RECORD_NOTE


# ---------------------------------------------------------------------------
# What the letter path resolves to
# ---------------------------------------------------------------------------

def _call(module, name, *args):
    import importlib
    return getattr(importlib.import_module(module), name)(*args)


def path_report(email, record=None):
    """What the letter path resolves to in the current environment, each
    value read through the production gate function. A gate that cannot be
    read reports 'unknown'. Call it inside the environment it should
    describe."""
    record = load_flags_record() if record is None else record
    report = {}

    def put(key, module, name, *args):
        try:
            report[key] = _call(module, name, *args)
        except Exception:  # noqa: BLE001
            report[key] = 'unknown'

    put('one_brain', 'oneshot_digest', 'one_brain_two_layer_enabled_for', email)
    put('same_fact_judge', 'same_fact_judge', 'scope')
    put('date_second_read', 'date_second_read', 'scope')
    put('todo_cap', 'todo_cap', 'enabled')
    put('todo_cap_count', 'todo_cap', 'cap_count')
    put('todo_layout_v2', 'todo_cap', 'layout_v2_enabled')
    put('new_asks_always_show', 'todo_cap', 'new_asks_always_show_enabled')
    put('clean_letter', 'clean_letter', 'enabled_for', email)
    put('carry_forward', 'carry_forward', 'enabled_for', email)
    put('reminder_memory', 'reminder_memory', 'enabled_for', email)
    put('check_vendor', 'llm_client', 'check_vendor')
    put('writer_vendor', 'llm_client', 'writer_vendor')
    try:
        report['writer_model'] = str(_call('oneshot_digest', '_oneshot_model', None))
    except Exception:  # noqa: BLE001
        report['writer_model'] = 'unknown'
    put('prompt_cache_prefix', 'oneshot_digest',
        'prompt_cache_prefix_enabled_for', email)
    report['flags'] = flags_label(record)
    report['flags_not_recordable'] = sorted(
        (record or {}).get('not_recordable') or {})
    return report


# ---------------------------------------------------------------------------
# Second reader accounting
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _in_step(name):
    global _STEP
    before = _STEP
    _STEP = name
    try:
        yield
    finally:
        _STEP = before


class _Accounting:
    def __init__(self):
        self.calls = []
        self.reads = []
        self.judges = []
        self.applies = []
        self.build_failures = []
        self.builds = 0
        self.building = 0
        self.credential_requests = []
        self.send_attempts = []

    def record_call(self, step, resp, kw, seconds, error):
        usage = getattr(resp, 'usage', None)
        self.calls.append({
            'step': step,
            'model': str(getattr(resp, 'model', None) or kw.get('model') or ''),
            'seconds': round(seconds, 1),
            'usage_reported': usage is not None,
            'input_tokens': int(getattr(usage, 'input_tokens', 0) or 0),
            'output_tokens': int(getattr(usage, 'output_tokens', 0) or 0),
            'error': error,
        })


class _CheckedClient:
    """Wraps a built checker client so every messages.create is recorded."""

    def __init__(self, inner, acct):
        self._inner = inner

        class _Messages:
            def create(self, **kw):
                t0 = time.time()
                resp = None
                error = None
                try:
                    resp = inner.messages.create(**kw)
                    return resp
                except Exception as exc:  # noqa: BLE001
                    error = type(exc).__name__
                    raise
                finally:
                    acct.record_call(_STEP, resp, kw, time.time() - t0, error)

        self.messages = _Messages()

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _wrap_builder(real, acct, outermost):
    def build(*args, **kwargs):
        if acct.building and not outermost:
            return real(*args, **kwargs)
        acct.building += 1
        try:
            client = real(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            acct.build_failures.append(
                {'step': _STEP, 'error': type(exc).__name__})
            raise
        finally:
            acct.building -= 1
        acct.builds += 1
        return _CheckedClient(client, acct)
    return build


def _wrap_read_letter(real, acct):
    def read_letter(*args, **kwargs):
        with _in_step(STEP_DATE):
            summary = real(*args, **kwargs)
        summary = summary if isinstance(summary, dict) else {}
        acct.reads.append({
            'mode': summary.get('mode'),
            'rows': int(summary.get('rows') or 0),
            'asked': int(summary.get('asked') or 0),
            'applied': int(summary.get('applied') or 0),
            'withheld': int(summary.get('withheld') or 0),
            'changes': len(summary.get('changes') or []),
            'watched': len(summary.get('watched') or []),
            'error': summary.get('error') or '',
        })
        return summary
    return read_letter


def _wrap_judge(real, acct):
    def judge(*args, **kwargs):
        try:
            with _in_step(STEP_JUDGE):
                out = real(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            acct.judges.append({'ok': False, 'error': type(exc).__name__})
            raise
        acct.judges.append({'ok': True, 'error': ''})
        return out
    return judge


def _wrap_apply(real, acct):
    def apply(*args, **kwargs):
        before = len(acct.judges)
        with _in_step(STEP_JUDGE):
            folded = real(*args, **kwargs)
        made = acct.judges[before:]
        acct.applies.append({
            'folded': int(folded or 0),
            'judge_calls': len(made),
            'judge_failures': sum(1 for j in made if not j['ok']),
        })
        return folded
    return apply


def _usage_summary(calls):
    return {
        'calls': len(calls),
        'errors': sum(1 for c in calls if c['error']),
        'input_tokens': sum(c['input_tokens'] for c in calls),
        'output_tokens': sum(c['output_tokens'] for c in calls),
        'served_models': sorted({c['model'] for c in calls if c['model']}),
    }


def _second_readers_report(acct, enabled):
    import date_second_read
    import same_fact_judge
    return {
        'enabled': bool(enabled),
        'date_second_read': {
            'mode': date_second_read.scope(),
            'reads': len(acct.reads),
            'asked': sum(r['asked'] for r in acct.reads),
            'changed': sum(r['applied'] for r in acct.reads),
            'errors': [r['error'] for r in acct.reads if r['error']],
        },
        'same_fact_judge': {
            'scope': same_fact_judge.scope(),
            'applies': len(acct.applies),
            'judge_calls': len(acct.judges),
            'judge_failures': sum(1 for j in acct.judges if not j['ok']),
            'folded': sum(a['folded'] for a in acct.applies),
        },
        'client_build_failures': list(acct.build_failures),
        'calls': list(acct.calls),
        'usage': _usage_summary(acct.calls),
    }


def _integrity_problems(acct, second_readers):
    problems = []
    if second_readers:
        for failure in acct.build_failures:
            problems.append(
                'a checker client could not be built for the %s step (%s), so '
                'that second reader did not run' % (failure['step'],
                                                    failure['error']))
        for read in acct.reads:
            if read['error']:
                problems.append(
                    'the date second read reported an error (%s), so it did '
                    'not read the letter' % read['error'])
        for app in acct.applies:
            if app['judge_calls'] and app['judge_calls'] == app['judge_failures']:
                problems.append(
                    'the same-fact judge was asked and every attempt failed, '
                    'so it folded nothing')
    if acct.credential_requests:
        problems.append(
            'the build asked for Gmail credentials %d time(s); a benchmark '
            'never reads a mailbox' % len(acct.credential_requests))
    if acct.send_attempts:
        problems.append(
            'the build tried to send email %d time(s); a benchmark never '
            'sends' % len(acct.send_attempts))
    return problems


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def _engine_visible(row):
    return (isinstance(row, dict) and not row.get('_check_hidden')
            and not row.get('dismissed_at'))


def _engine_counts(parsed):
    return {
        'events': sum(1 for r in parsed.get('events') or []
                      if _engine_visible(r)),
        'todos': sum(1 for r in parsed.get('action_items') or []
                     if _engine_visible(r)),
    }


def _child_label(view):
    kids = [k for k in (view.get('kids') or []) if k]
    return ' & '.join(kids) if kids else 'Unknown'


def printed_from_rows(rows, model='', email_count=0):
    """The shape oneshot_xai_compare scores, built from printed rows only."""
    events, actions = [], []
    for view in rows:
        child = _child_label(view)
        if view.get('kind') == 'action':
            actions.append({
                'task': view.get('title') or '',
                'deadline': view.get('date') or None,
                'child': child,
                'description': view.get('description') or ''})
        else:
            events.append({
                'title': view.get('title') or '',
                'date': view.get('date') or None,
                'time': view.get('time') or '',
                'child': child,
                'description': view.get('description') or ''})
    return {'events': events, 'action_items': actions, '_model': model,
            '_email_count': email_count}


def _failed(path, error, problems, acct, second_readers, report, model):
    sr = _second_readers_report(acct, second_readers)
    return {
        'error': error, 'path': path,
        'printed': printed_from_rows([], model),
        'engine_counts': {'events': 0, 'todos': 0},
        'printed_counts': {'events': 0, 'todos': 0, 'hidden': 0},
        'todos_not_printed': 0, 'one_brain': False,
        'second_readers': sr, 'path_report': report,
        'problems': problems, 'html_bytes': 0, 'engine_log_tags': {},
    }


def _make_family(db, user, kids):
    uid = db.create_user(user['email'], 'google-writer-path-bench',
                         display_name=user['display_name'])
    db.update_user(uid, timezone='America/New_York', is_active=1,
                   digest_time='07:00')
    for kid in kids:
        db.add_child(uid, kid['name'], school=kid.get('school'),
                     grade=kid.get('grade'), activities=kid.get('activities'))
    return uid


def _install_patches(stack, acct, emails, day):
    import amendment_source_context
    import auth
    import date_second_read
    import email_service
    import llm_client
    import oneshot_digest as od
    import same_fact_judge

    def noop(*_a, **_k):
        return None

    def true(*_a, **_k):
        return True

    by_id = {e['gmail_id']: e for e in emails}

    def original(_mailbox, source_id):
        found = by_id.get(source_id)
        return dict(found) if found else None

    def credentials(*_a, **_k):
        acct.credential_requests.append(True)
        return None

    def refuse_send(*_a, **_k):
        acct.send_attempts.append(True)
        raise RuntimeError('the writer benchmark never sends email')

    patch = mock.patch.object
    stack.enter_context(patch(od, '_log_oneshot_call', noop))
    stack.enter_context(patch(od, 'record_writer_plan', noop))
    stack.enter_context(patch(od, '_lookback_already_claimed', true))
    stack.enter_context(patch(od, '_capture_for_grader', noop))
    stack.enter_context(patch(od, '_second_read_letter_day',
                              lambda *_a, **_k: day))
    stack.enter_context(patch(amendment_source_context,
                              'fetch_original_source', original))
    stack.enter_context(patch(auth, 'get_user_credentials', credentials))
    stack.enter_context(patch(email_service, 'send_email', refuse_send))
    try:
        import notifications
        stack.enter_context(patch(notifications, 'send_email', refuse_send))
    except ImportError:
        pass
    real_make = llm_client.make_check_client
    stack.enter_context(patch(llm_client, 'make_check_client',
                              _wrap_builder(real_make, acct, True)))
    for name in ('make_openai_check_client', 'make_anthropic_check_client'):
        stack.enter_context(patch(
            llm_client, name,
            _wrap_builder(getattr(llm_client, name), acct, False)))
    stack.enter_context(patch(
        date_second_read, 'read_letter',
        _wrap_read_letter(date_second_read.read_letter, acct)))
    stack.enter_context(patch(
        same_fact_judge, 'judge', _wrap_judge(same_fact_judge.judge, acct)))
    stack.enter_context(patch(
        same_fact_judge, 'apply', _wrap_apply(same_fact_judge.apply, acct)))


def _apply_environment(stack, tmp, record, second_readers):
    env = {}
    to_set, to_unset, _notes = flags_env(record)
    env.update(to_set)
    overridden = set(FORCED_ENV) | set(HARNESS_ENV)
    for table in (FORCED_ENV, HARNESS_ENV):
        env.update({name: value for name, (value, _why) in table.items()})
    if not second_readers:
        overridden |= set(SECOND_READERS_OFF_ENV)
        env.update({name: value for name, (value, _why)
                    in SECOND_READERS_OFF_ENV.items()})
    env['DATABASE_PATH'] = os.path.join(tmp, 'writer_path_bench.db')
    stack.enter_context(mock.patch.dict(os.environ, env))
    for name in to_unset:
        os.environ.pop(name, None)
    return overridden


def _render(db, uid, parsed, user_email, emails, day):
    from digest_sender import DigestSender
    import letter_standard
    sender = DigestSender(None, 'https://dailynest.io', db, uid)
    sender._v2_local_now_cache = datetime(day.year, day.month, day.day, 7, 0)
    sender._evening_letter_active_cache = False
    sender._cached_user_email = user_email
    html = sender._generate_html_v2_one_brain(parsed, len(emails))
    letter = letter_standard.parse(
        html, letter_day=day,
        sent_at=sender._v2_local_now_cache + timedelta(minutes=1))
    return html, letter


_LOG_TAG_RE = re.compile(r'^\[([A-Za-z0-9][A-Za-z0-9 _.:-]{0,39})\]')

ENGINE_LOG_NOTE = (
    "ENGINE LOG: these are the letter engine's own lines for the founder's "
    "frozen pack (the only family in this benchmark; never a customer) and "
    "may name row titles")


def engine_log_tags(text):
    """How many log lines carry each leading [tag]; a line with no leading
    tag counts under 'other'. Holds no letter text, only tag names and
    counts."""
    counts = {}
    for line in str(text or '').splitlines():
        if not line.strip():
            continue
        match = _LOG_TAG_RE.match(line)
        key = '[%s]' % match.group(1) if match else 'other'
        counts[key] = counts.get(key, 0) + 1
    return counts


def run_production_letter(writer_client, *, model=None, emails=None,
                          user=None, kids=None, today_iso=None,
                          second_readers=True, recorded_flags=None,
                          show_engine_log=False):
    """One letter through the production path (see the module docstring).

    Returns a dict and does not raise for a letter problem (a harness bug may
    raise). Keys: error ('' when fine), path, printed, engine_counts,
    printed_counts, todos_not_printed, one_brain, second_readers, path_report,
    problems (non-empty means this was not a faithful production-path run),
    html_bytes and engine_log_tags. `printed` is for scoring only and must
    never be printed to a log. `recorded_flags` is a flags record; None loads
    the checked-in one.

    The engine and the renderer write their usual log lines to stdout, and
    some name a row title. Those lines are captured and dropped, so the
    benchmark log carries no letter rows; `engine_log_tags` counts them by
    leading tag as evidence of which steps ran. With show_engine_log=True
    the captured text is printed after the run, under one line saying what
    it is. Stdout is restored on every exit path, including an exception."""
    import letter_facts_eval as lfe
    import oneshot_digest as od
    import oneshot_xai_compare as cmp
    from database import Database

    user = user or cmp.ALIX_USER
    kids = kids or cmp.ALIX_KIDS
    today_iso = today_iso or cmp.TODAY_ISO
    pack = list(emails) if emails is not None else (
        cmp.KEEP_EMAILS + cmp.JUNK_EMAILS)
    day = date.fromisoformat(today_iso)
    record = load_flags_record() if recorded_flags is None else recorded_flags
    mail = [lfe._email_dict(i + 1, {'sent': em['date'],
                                    'sender': em['sender'],
                                    'subject': em['subject'],
                                    'body': em['body']})
            for i, em in enumerate(pack)]
    acct = _Accounting()
    captured = io.StringIO()
    failure = None

    with contextlib.ExitStack() as stack:
        tmp = stack.enter_context(
            tempfile.TemporaryDirectory(prefix='writer-path-bench-'))
        overridden = _apply_environment(stack, tmp, record, second_readers)
        stack.enter_context(contextlib.redirect_stdout(captured))
        _install_patches(stack, acct, mail, day)
        db = Database(os.path.join(tmp, 'writer_path_bench.db'))
        uid = _make_family(db, user, kids)
        problems = list(flag_problems(record, overridden))
        parsed = od.run_oneshot_digest(
            db, uid, persist=True, as_of=today_iso, check=True,
            first_double_check=False, client=writer_client, model=model,
            caller_prefix='writer_path_bench', school_retry_emails=[],
            school_retry_may1_emails=[],
            live_source_loader=lambda kind, day_: [dict(e) for e in mail])
        report = path_report(user['email'], record)
        if not isinstance(parsed, dict) or parsed.get('error'):
            error = ((parsed.get('error') if isinstance(parsed, dict) else '')
                     or 'the build returned nothing')
            problems += _integrity_problems(acct, second_readers)
            failure = _failed(PATH_PRODUCTION, str(error), problems, acct,
                              second_readers, report, model or '')
        else:
            html, letter = _render(db, uid, parsed, user['email'], mail, day)
            rows = [lfe._row_view(r, parsed) for r in letter['rows']]
            hidden = letter.get('hidden_rows') or []
            sr = _second_readers_report(acct, second_readers)

    log_text = captured.getvalue()
    if failure is not None:
        result = failure
    else:
        one_brain = bool(parsed.get('_one_brain_two_layer'))
        if not one_brain:
            problems.append('the letter is not one-brain, so this was not '
                            'the production path')
        problems += _integrity_problems(acct, second_readers)
        printed = printed_from_rows(
            rows, str(parsed.get('_model') or model or ''), len(pack))
        engine = _engine_counts(parsed)
        printed_counts = {'events': len(printed['events']),
                          'todos': len(printed['action_items']),
                          'hidden': len(hidden)}
        result = {
            'error': '', 'path': PATH_PRODUCTION, 'printed': printed,
            'engine_counts': engine, 'printed_counts': printed_counts,
            'todos_not_printed': max(
                0, engine['todos'] - printed_counts['todos']),
            'one_brain': one_brain, 'second_readers': sr,
            'path_report': report, 'problems': problems,
            'html_bytes': len(html or ''),
        }
    result['engine_log_tags'] = engine_log_tags(log_text)
    if show_engine_log:
        print(ENGINE_LOG_NOTE, flush=True)
        print(log_text, end='', flush=True)
    return result


__all__ = [
    'PATH_OLDER', 'PATH_PRODUCTION', 'PATHS', 'PATH_ABOUT', 'FORCED_ENV',
    'HARNESS_ENV', 'run_production_letter', 'path_report',
    'flags_record_from_admin_json', 'load_flags_record', 'write_flags_record',
    'flags_env', 'flag_problems', 'flags_label', 'settings_note',
    'NO_RECORD_LABEL', 'NO_RECORD_NOTE', 'printed_from_rows',
]
