"""Cheaper-model bench (cost cut, Dec 2026). Live calls; run by hand only.

Run from Actions -> letter-facts-live -> Run workflow with `bench` ticked.
It spends a few dollars of the writer key, so it never runs on push.

What it measures, per candidate Grok model, against grok-4.6:

1. WRITER: the frozen owner-only pack in oneshot_xai_compare.py (Alix's
   own Aug 22 letter plus the junk trap emails), 3 runs per model, all 3
   must pass. The second pack in that file (Jordan, example.com
   addresses) is NOT run here: this bench uses only the owner's own
   fixture and synthetic pictures.
   Two letter paths can run that pack, and every result says which one
   produced it (`path`):
     production (the default): the letter process customers receive, run
       through oneshot_digest.run_oneshot_digest by writer_path_bench.py:
       the one-brain engine with its final clean-up, the two second readers
       (they call the checker model, so OPENAI_API_KEY or ANTHROPIC_API_KEY
       is needed), the real renderer and its to-do cap. The checklist is
       scored on the rows a parent would see printed.
     older: the pre-September letter mode (oneshot_xai_compare._run_brief)
       with the engine's cap of five undated to-dos. Kept for side by side
       comparison; production no longer writes customer letters that way.
   Two kid rules score the checklist: production needs a kid tag to be
   exactly the child the answer key names (a combined tag such as Jack &
   Lucie fails a one-child row), while the older path keeps the lenient rule
   its earlier runs were scored with (a combined tag counts for either
   child). Every result says which rule scored it (`kid_match`).
   `--writer-path older|production|both` picks (both: production decides
   pass or fail, the older results are printed as WRITER_OLDER and are for
   comparison only). `--second-readers off` skips the two second readers.
   `--show-engine-log` (production path) prints the engine's own log lines.
   After the writer results the bench prints saved earlier runs
   (tests/fixtures/writer_bench/history.json) beside this run; `--history`
   prints only those. See writer_path_bench.py for where the production
   path differs from a real send.
   Until tests/fixtures/writer_bench/production_flags.json is filled from a
   saved copy of the live admin flags page (--record-flags), every writer
   result, THIS RUN line, failure line, WRITER_SETTINGS line and step
   summary heading is labelled "code defaults, not live settings".
2. PICTURES: synthetic flyers drawn here with Pillow (made-up school,
   made-up dates). Each read is scored by flyer_checks.py: every printed
   date, time, deadline, place and price must come back exactly (a swapped
   or off-by-one date is a miss), and nothing may come back that the flyer
   does not print (an invented date, time, weekday, amount or deadline
   fails the read). A read also fails when its outcome is uncertain, cut off
   (token limit) or incomplete, or its text carries doubt markers
   ("[unclear]", "..."), even if every fact is present. `--flyer-set
   realistic` adds drawn or mock pictures of made-up schools (never real
   families' flyers). The scorer proves itself on a made-up deadline before
   any model is called.
3. CHECKER (optional): one tiny made-up sentence through the OpenAI
   checker client per checker model, to prove the model id answers on
   this account. Skipped when OPENAI_API_KEY is not set.

Prints counts, seconds, tokens and list-price dollars only. Its own code
never prints letter rows or email text. On the production path the letter
engine and renderer write their usual log lines, some of which name a row
title; the bench captures and drops them so the log carries no letter rows,
and reports only how many lines each [tag] wrote (`engine_log_tags` on every
production run). `--show-engine-log` prints those lines after each run, under
a line saying they are the letter engine's own lines for the founder's own
frozen pack (the only family in this benchmark; never a customer) and may
name row titles.
"""

from __future__ import annotations

import io
import json
import os
import statistics
import sys
import time

import flyer_checks
import llm_client
import llm_pricing
import writer_path_bench


class _Recorder:
    """Wraps a client; records usage and wall time of every create()."""

    def __init__(self, inner):
        self._inner = inner
        self.calls = []
        outer = self

        class _M:
            def create(self, **kw):
                t0 = time.time()
                err = None
                resp = None
                try:
                    resp = inner.messages.create(**kw)
                    return resp
                except Exception as e:  # noqa: BLE001
                    err = type(e).__name__
                    raise
                finally:
                    usage = getattr(resp, 'usage', None)
                    outer.calls.append({
                        'model': getattr(resp, 'model', None) or kw.get('model'),
                        'seconds': round(time.time() - t0, 1),
                        'input': int(getattr(usage, 'input_tokens', 0) or 0),
                        'output': int(getattr(usage, 'output_tokens', 0) or 0),
                        'cache_read': int(
                            getattr(usage, 'cache_read_input_tokens', 0) or 0),
                        'stop_reason': str(
                            getattr(resp, 'stop_reason', '') or ''),
                        'error': err,
                    })

        self.messages = _M()

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _usd(model, calls):
    total = 0.0
    for c in calls:
        est = llm_pricing.estimate_usd(model, c['input'], c['output'],
                                       c['cache_read'])
        if est is None:
            return None
        total += est
    return round(total, 4)


def _summ(model, calls):
    secs = [c['seconds'] for c in calls]
    return {
        'calls': len(calls),
        'errors': sum(1 for c in calls if c['error']),
        # Replies that hit the token limit, including ones the production
        # re-read later rescued. Information, not by itself a failure.
        'cut_off_calls': sum(
            1 for c in calls
            if c.get('stop_reason') in flyer_checks.CUT_OFF_STOP_REASONS),
        'served_models': sorted({str(c['model']) for c in calls}),
        'seconds_avg': round(statistics.mean(secs), 1) if secs else None,
        'seconds_max': max(secs) if secs else None,
        'input_tokens': sum(c['input'] for c in calls),
        'cache_read_tokens': sum(c['cache_read'] for c in calls),
        'output_tokens': sum(c['output'] for c in calls),
        'list_usd': _usd(model, calls),
    }


# ---------------------------------------------------------------------------
# 1. Writer
# ---------------------------------------------------------------------------

def writer_settings_label(res=None, path=None):
    """How a writer result's switches were set, in words. The older path
    never applies a recorded flags file (only run_production_letter reads
    one), so it is always the code defaults."""
    res = res or {}
    path = path or res.get('path') or writer_path_bench.PATH_PRODUCTION
    if path == writer_path_bench.PATH_OLDER:
        return writer_path_bench.NO_RECORD_LABEL
    if res.get('settings'):
        return res['settings']
    flags = (res.get('path_report') or {}).get('flags')
    if flags:
        return flags
    return writer_path_bench.flags_label(writer_path_bench.load_flags_record())


def bench_writer(model, runs=3, path='older', second_readers=True,
                 show_engine_log=False):
    """Run the writer pack `runs` times on one model. `path` is 'older' (the
    pre-September letter mode, unchanged) or 'production' (the letter
    process customers receive, see writer_path_bench). Every run and the
    summary say which path made them."""
    if path not in writer_path_bench.PATHS:
        raise ValueError(f'unknown writer path {path!r}')
    import oneshot_xai_compare as cmp
    os.environ[llm_client.WRITER_MODEL_ENV] = model
    assert llm_client.resolve_model('claude-sonnet-4-6') == model, (
        f'{llm_client.WRITER_MODEL_ENV} did not reach the writer')
    rec = _Recorder(llm_client.make_client(timeout=600.0, max_retries=0))
    if path == writer_path_bench.PATH_PRODUCTION:
        return _bench_writer_production(model, runs, rec, second_readers,
                                        show_engine_log)
    results = []
    label = writer_settings_label(path='older')
    for i in range(runs):
        try:
            parsed = cmp._run_brief(cmp.KEEP_EMAILS + cmp.JUNK_EMAILS, rec)
            s = cmp.summarize_run(parsed)
            # The same letter scored against the checklist as it stood
            # before the Dec 2026 revision of two rows, so a run can be
            # compared with earlier runs. Pass or fail uses the current
            # checklist only.
            old = cmp.score_keep(parsed,
                                 cardinal=cmp.cardinal_before_revisions())
            results.append({
                'run': i + 1, 'path': 'older', 'settings': label,
                'pass': bool(s['pass']),
                'kid_match': 'combined label counts',
                'keep_missed': len((s.get('keep') or {}).get('missed') or []),
                # Which frozen-checklist items were not found, and why.
                # Built from the fixture's own labels (kid, kind, date,
                # keywords) and the row's kid label and date, never letter
                # text.
                'keep_missed_items': [
                    cmp.miss_label(m)
                    for m in (s.get('keep') or {}).get('missed') or []],
                'keep_of': (s.get('keep') or {}).get('cardinal'),
                'keep_missed_before_revision': len(old['missed']),
                'keep_missed_items_before_revision': [
                    cmp.miss_label(m) for m in old['missed']],
                'junk_hits': len((s.get('junk') or {}).get('hits') or []),
                'builds_ok': bool((s.get('builds') or {}).get('pass')),
                'n_events': s.get('n_events'), 'n_actions': s.get('n_actions'),
                # To-dos before the older letter mode's cap of five undated
                # to-dos. Above five means one fell off the list.
                'n_actions_before_cap': s.get('n_actions_before_cap'),
                'error': s.get('error'),
            })
        except Exception as e:  # noqa: BLE001
            results.append({'run': i + 1, 'path': 'older', 'settings': label,
                            'pass': False, 'kid_match': 'combined label counts',
                            'error': type(e).__name__})
    out = _summ(model, rec.calls)
    out['path'] = 'older'
    out['settings'] = label
    out['kid_match'] = 'combined label counts'
    out['runs'] = results
    out['pass_all'] = all(r['pass'] for r in results)
    return out


def _second_reader_cost(calls_by_model):
    """List price of the second readers, summed per served model. None when
    any served model has no list price (never a fake zero)."""
    total = 0.0
    for model, tokens in calls_by_model.items():
        est = llm_pricing.estimate_usd(model, tokens['input'],
                                       tokens['output'])
        if est is None:
            return None
        total += est
    return round(total, 4)


def _bench_writer_production(model, runs, rec, second_readers,
                             show_engine_log=False):
    import oneshot_xai_compare as cmp
    results = []
    reader_calls = {'calls': 0, 'errors': 0, 'input_tokens': 0,
                    'output_tokens': 0}
    reader_models = {}
    path_report = None
    label = writer_settings_label(path=writer_path_bench.PATH_PRODUCTION)
    for i in range(runs):
        try:
            res = writer_path_bench.run_production_letter(
                rec, second_readers=second_readers,
                show_engine_log=show_engine_log)
            if path_report is None:
                path_report = res.get('path_report')
            readers = res.get('second_readers') or {}
            for call in readers.get('calls') or []:
                reader_calls['calls'] += 1
                reader_calls['errors'] += 1 if call.get('error') else 0
                reader_calls['input_tokens'] += call.get('input_tokens', 0)
                reader_calls['output_tokens'] += call.get('output_tokens', 0)
                served = reader_models.setdefault(
                    call.get('model') or '', {'input': 0, 'output': 0})
                served['input'] += call.get('input_tokens', 0)
                served['output'] += call.get('output_tokens', 0)
            problems = list(res.get('problems') or [])
            built = not res.get('error')
            run = {
                'run': i + 1, 'path': 'production', 'settings': label,
                'kid_match': 'exact',
                'second_readers': {k: v for k, v in readers.items()
                                   if k != 'calls'},
                'problems': problems, 'error': res.get('error') or None,
                'engine_log_tags': res.get('engine_log_tags') or {},
                'n_events': len(res['printed']['events']),
                'n_actions': len(res['printed']['action_items']),
                'n_events_engine': res['engine_counts']['events'],
                'n_actions_engine': res['engine_counts']['todos'],
                'todos_not_printed': res['todos_not_printed'],
                'hidden_rows': res['printed_counts']['hidden'],
                'builds_ok': built,
            }
            if built:
                s = cmp.summarize_run(res['printed'], exact_kid=True)
                old = cmp.score_keep(
                    res['printed'], cardinal=cmp.cardinal_before_revisions())
                keep = s.get('keep') or {}
                run.update({
                    'pass': bool(s['pass'] and not problems),
                    'keep_missed': len(keep.get('missed') or []),
                    'keep_missed_items': [
                        cmp.miss_label(m) for m in keep.get('missed') or []],
                    'keep_of': keep.get('cardinal'),
                    'keep_missed_before_revision': len(old['missed']),
                    'keep_missed_items_before_revision': [
                        cmp.miss_label(m) for m in old['missed']],
                    'junk_hits': len((s.get('junk') or {}).get('hits') or []),
                })
            else:
                run.update({
                    'pass': False, 'keep_missed': None,
                    'keep_missed_items': [], 'keep_of': len(cmp.CARDINAL),
                    'keep_missed_before_revision': None,
                    'keep_missed_items_before_revision': [],
                    'junk_hits': 0,
                })
            results.append(run)
        except Exception as e:  # noqa: BLE001
            results.append({'run': i + 1, 'path': 'production',
                            'settings': label, 'kid_match': 'exact',
                            'pass': False, 'error': type(e).__name__})
    out = _summ(model, rec.calls)
    out['path'] = 'production'
    out['settings'] = label
    out['kid_match'] = 'exact'
    out['path_report'] = path_report
    out['second_reader_usage'] = dict(
        reader_calls, served_models=sorted(m for m in reader_models if m),
        list_usd=_second_reader_cost(reader_models))
    out['runs'] = results
    out['pass_all'] = all(r['pass'] for r in results)
    return out


HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'tests', 'fixtures', 'writer_bench',
                            'history.json')
CURRENT_CHECKLIST = 'dec2026'


def _money(value):
    return 'unknown' if value is None else f'{value}'


def _writer_line(prefix, path, checklist, model, passed, total, missed,
                 seconds, usd):
    timing = 'no timing' if seconds is None else f'{seconds}s avg'
    return (f'{prefix} path={path} checklist={checklist} {model}: passed '
            f'{passed} of {total}, missed per run {missed}, '
            f'{timing}, ${_money(usd)} list')


def saved_history_lines(path=None):
    """One HISTORY line per model per saved run. A missing or unreadable
    file gives one line saying so; it never raises."""
    path = path or HISTORY_PATH
    try:
        with open(path, encoding='utf-8') as fh:
            history = json.load(fh)
        runs = history['runs']
    except (OSError, ValueError, KeyError, TypeError):
        return ['HISTORY unavailable: the saved writer history could not be '
                'read, so there is nothing to compare this run with']
    lines = []
    for run in runs:
        for model, m in (run.get('models') or {}).items():
            line = _writer_line(
                f"HISTORY {run.get('date')}", run.get('path'),
                run.get('checklist'), model, m.get('runs_passed'),
                m.get('runs'), m.get('missed_per_run'),
                m.get('seconds_avg'), m.get('list_usd'))
            lines.append(f"{line}, run {run.get('run_url')}")
    return lines


def this_run_lines(report):
    """One THIS RUN line per model per path, in the shape of the saved
    history lines."""
    writer_path = report.get('writer_path')
    first = (writer_path_bench.PATH_OLDER if writer_path == 'older'
             else writer_path_bench.PATH_PRODUCTION)
    lines = []
    for key, default_path in (('writer', first),
                              ('writer_older', writer_path_bench.PATH_OLDER)):
        for model, res in (report.get(key) or {}).items():
            runs = res.get('runs') or []
            path = res.get('path') or default_path
            line = _writer_line(
                'THIS RUN', path, CURRENT_CHECKLIST, model,
                sum(1 for r in runs if r.get('pass')), len(runs),
                [r.get('keep_missed') for r in runs],
                res.get('seconds_avg'), res.get('list_usd'))
            if path == writer_path_bench.PATH_PRODUCTION:
                usage = res.get('second_reader_usage') or {}
                if usage.get('list_usd') is None:
                    line += ', second readers cost unknown'
                else:
                    line += f", second readers ${usage['list_usd']}"
            line += f', settings: {writer_settings_label(res, path)}'
            lines.append(line)
    return lines


def _print_writer_history(report):
    for line in saved_history_lines() + this_run_lines(report):
        print(line, flush=True)


def _print_writer_path_lines(paths):
    for path in paths:
        print(f'WRITER_PATH {path}: {writer_path_bench.PATH_ABOUT[path]}',
              flush=True)
    if writer_path_bench.PATH_PRODUCTION in paths:
        forced = '; '.join(
            f'{name}={value!r} ({why})' for name, (value, why)
            in writer_path_bench.FORCED_ENV.items())
        print('WRITER_PATH_SETTINGS flags: %s; forced: %s' % (
            writer_path_bench.flags_label(
                writer_path_bench.load_flags_record()), forced), flush=True)
    if writer_path_bench.PATH_PRODUCTION in paths:
        print('WRITER_KID_RULE production: a kid tag must be exactly the '
              'child the answer key names; a combined tag such as Jack & '
              'Lucie fails a one-child row', flush=True)
    if writer_path_bench.PATH_OLDER in paths:
        print('WRITER_KID_RULE older: a combined tag such as Jack & Lucie '
              'counts for either child (the rule the earlier runs were '
              'scored with)', flush=True)


def record_flags(saved_path, recorded_by):
    """Fill the recorded production flags file from a saved copy of the live
    admin flags JSON. Prints counts and names only, never values."""
    try:
        with open(saved_path, encoding='utf-8') as fh:
            flags_json = json.load(fh)
        record = writer_path_bench.flags_record_from_admin_json(
            flags_json, recorded_by)
    except (OSError, ValueError) as e:
        print(f'could not record the flags: {type(e).__name__}: {e}')
        return 2
    target = writer_path_bench.write_flags_record(record)
    names = sorted(record['not_recordable'])
    print('RECORDED FLAGS %d value(s) written to %s; %d name(s) could not be '
          'recorded%s' % (len(record['values']), target, len(names),
                          (': ' + ', '.join(names)) if names else ''),
          flush=True)
    return 0


def _print_checklist_revisions():
    """Say in the log which checklist rows differ from the Aug 23 list, so
    nobody reads a pass as the old bar being met."""
    import oneshot_xai_compare as cmp
    for rev in cmp.CARDINAL_REVISIONS:
        print('CHECKLIST REVISED %s | was: %s | now: %s | why: %s' % (
            rev['row'], cmp.miss_label(rev['was']),
            cmp.miss_label(rev['now']), rev['why']), flush=True)


# ---------------------------------------------------------------------------
# 2. Synthetic flyers
# ---------------------------------------------------------------------------

FLYERS = flyer_checks.FLYERS


def _font(size):
    from PIL import ImageFont
    for path in ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
                 '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'):
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_flyer(spec):
    from PIL import Image, ImageDraw
    import random
    w, h = 1100, 800
    img = Image.new('RGB', (w, h), 'white')
    d = ImageDraw.Draw(img)
    if spec.get('busy'):
        rnd = random.Random(7)
        for _ in range(40):
            x0, y0 = rnd.randrange(w), rnd.randrange(h)
            d.rectangle((x0, y0, x0 + rnd.randrange(40, 260),
                         y0 + rnd.randrange(20, 160)),
                        fill=(rnd.randrange(170, 255), rnd.randrange(170, 255),
                              rnd.randrange(170, 255)))
    color = (150, 150, 150) if spec.get('faint') else (20, 20, 20)
    big = _font(30 if spec.get('small') else 52)
    small = _font(20 if spec.get('small') else 34)
    y = 60
    if spec.get('logo'):
        d.ellipse((40, 30, 160, 150), outline=(0, 90, 160), width=8)
        d.text((70, 70), 'RY', font=_font(40), fill=(0, 90, 160))
        y = 170
    for i, line in enumerate(spec['lines']):
        d.text((60, y), line, font=big if i == 0 else small, fill=color)
        y += 90 if i == 0 else 64
    if spec.get('rotate'):
        img = img.rotate(spec['rotate'], expand=True, fillcolor='white')
    buf = io.BytesIO()
    if spec.get('jpeg'):
        img = img.resize((770, 560))
        img.save(buf, 'JPEG', quality=55)
    else:
        img.save(buf, 'PNG')
    return buf.getvalue()


def bench_ocr(model, runs=2, flyer_set='made_up'):
    """flyer_set: 'made_up' (the six flyers drawn here), 'realistic'
    (flyer_realistic, synthetic pictures of made-up schools) or 'both'."""
    import sms_media
    if flyer_set not in ('made_up', 'realistic', 'both'):
        raise ValueError(f'unknown flyer set {flyer_set!r}')
    sets = []
    if flyer_set in ('made_up', 'both'):
        sets.append(('made_up', FLYERS, draw_flyer,
                     flyer_checks.self_test))
    if flyer_set in ('realistic', 'both'):
        import flyer_realistic
        sets.append(('realistic', flyer_realistic.FLYERS,
                     flyer_realistic.draw, flyer_realistic.self_test))
    for _, _, _, self_test in sets:
        problems = self_test()
        if problems:
            # The scorer must catch a made-up deadline before it can vouch
            # for a model. Stop without spending anything.
            raise SystemExit('flyer scorer self-test failed: '
                             + '; '.join(problems))
    os.environ['IMAGE_OCR_MODEL'] = model
    assert sms_media._model() == model, 'IMAGE_OCR_MODEL did not take'
    rec = _Recorder(llm_client.make_client(timeout=120.0, max_retries=0))
    flyers = []
    for set_name, specs, draw, _ in sets:
        for spec in specs:
            drawn = draw(spec)
            if set_name == 'made_up':
                raw = drawn
                ctype = 'image/jpeg' if spec.get('jpeg') else 'image/png'
            else:
                raw, ctype = drawn
            per_run = []
            for _ in range(runs):
                out = sms_media.ocr_image_outcome(
                    raw, ctype, client=rec, caller='bench_ocr_cost_cut')
                res = flyer_checks.check_outcome(
                    spec, out.text, status=out.status,
                    stop_reason=out.stop_reason, reason=out.reason)
                per_run.append({
                    'status': out.status,
                    'stop_reason': out.stop_reason,
                    'reason': out.reason,
                    'attempts': out.attempts,
                    'found': len(spec['facts']) - len(res['missing']),
                    'of': len(spec['facts']),
                    'missing': res['missing'],
                    'invented': res['invented'],
                    'rejected': res['rejected'],
                    'all': res['ok']})
            flyers.append({'flyer': spec['name'], 'set': set_name,
                           'runs': per_run,
                           'pass': all(r['all'] for r in per_run)})
    out = _summ(model, rec.calls)
    reads = [r for f in flyers for r in f['runs']]
    out['flyers'] = flyers
    out['pass_all'] = all(f['pass'] for f in flyers)
    out['invented_total'] = sum(len(r['invented']) for r in reads)
    out['missing_total'] = sum(len(r['missing']) for r in reads)
    out['rejected_total'] = sum(1 for r in reads if r['rejected'])
    out['reads'] = len(reads)
    out['reads_passed'] = sum(1 for r in reads if r['all'])
    return out


# ---------------------------------------------------------------------------
# 3. Checker model id
# ---------------------------------------------------------------------------

def bench_checker(model):
    if not (os.environ.get('OPENAI_API_KEY') or '').strip():
        return {'skipped': 'no OPENAI_API_KEY secret in this workflow'}
    os.environ['CHECK_OPENAI_MODEL'] = model
    t0 = time.time()
    try:
        client = llm_client.make_openai_check_client(timeout=120.0)
        resp = client.messages.create(
            model=model, max_tokens=64,
            messages=[{'role': 'user', 'content':
                       'Made-up test. Reply with exactly the word OK.'}])
        text = llm_client.response_text(resp)
        return {'ok': 'ok' in (text or '').lower(),
                'served_model': getattr(resp, 'model', None),
                'seconds': round(time.time() - t0, 1)}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'error': llm_client.plain_check_error(e),
                'error_type': type(e).__name__}


BASELINE_MODEL = llm_client.DEFAULT_GROK_MODEL


def evaluate(report):
    """Every way the report says a model failed. Empty list = every model
    that ran passed its bar. A skipped part is not a failure; a part that
    ran and missed or invented anything is.

    - writer: all runs must pass (every frozen checklist item found, no
      junk row in, the letter builds, and on the production path the run
      was a faithful one: no second reader down, no mailbox or send
      attempt). Only report['writer'] is judged; report['writer_older']
      is a comparison and never fails the run.
    - ocr: every flyer, every read: no expected fact missing, nothing
      invented, a complete finished outcome (not uncertain, cut off or
      incomplete) with no doubt markers in the text (flyer_checks), no
      errors.
    - checker: the model id must answer.
    """
    failures = []
    default_path = (report.get('writer_path')
                    if report.get('writer_path') in writer_path_bench.PATHS
                    else writer_path_bench.PATH_PRODUCTION)
    for model, res in (report.get('writer') or {}).items():
        if not res.get('pass_all'):
            bad = [r for r in res.get('runs') or [] if not r.get('pass')]
            missed = sum(r.get('keep_missed', 0) or 0 for r in bad)
            path = res.get('path') or default_path
            line = (f'writer {model} [{path} path; '
                    f'{writer_settings_label(res, path)}]: {len(bad)} of '
                    f'{len(res.get("runs") or [])} runs failed ({missed} '
                    f'checklist items missed in total, '
                    f'{res.get("errors", 0)} errored calls)')
            unbuilt = sum(1 for r in bad if r.get('error'))
            if unbuilt:
                line += f'; {unbuilt} run(s) errored or built no letter'
            problem = next((p for r in bad for p in r.get('problems') or []),
                           None)
            if problem:
                line += ('; the run was not a faithful production-path run: '
                         f'{problem}')
            failures.append(line)
    for model, res in (report.get('ocr') or {}).items():
        if not res.get('pass_all') or res.get('errors'):
            failures.append(
                f'ocr {model}: {res.get("missing_total", "?")} facts '
                f'missed, {res.get("invented_total", "?")} invented, '
                f'{res.get("rejected_total", 0)} reads rejected as '
                f'uncertain, cut off or incomplete, '
                f'{res.get("errors", 0)} errored calls')
    for model, res in (report.get('checker') or {}).items():
        if 'skipped' in res:
            continue
        if not res.get('ok'):
            failures.append(f'checker {model}: {res.get("error") or "no answer"}')
    return failures


def _writer_settings_text(report):
    """(labels, note) for every writer result in the report, or None when
    it has none. The note is only given while no flags record exists."""
    by_path = {}
    for key, default_path in (('writer', None), ('writer_older',
                                                 writer_path_bench.PATH_OLDER)):
        for res in (report.get(key) or {}).values():
            path = res.get('path') or default_path or (
                report.get('writer_path')
                if report.get('writer_path') in writer_path_bench.PATHS
                else writer_path_bench.PATH_PRODUCTION)
            by_path.setdefault(path, writer_settings_label(res, path))
    if not by_path:
        return None
    labels = set(by_path.values())
    if len(labels) == 1:
        text = labels.pop()
    else:
        text = '; '.join(f'{p} path: {l}' for p, l in sorted(by_path.items()))
    note = writer_path_bench.settings_note(writer_path_bench.load_flags_record())
    return text, note


def _write_step_summary(report, failures):
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not path:
        return
    try:
        with open(path, 'a', encoding='utf-8') as fh:
            fh.write('## Cheaper-model bench: %s\n\n' % (
                'FAILED' if failures else 'passed'))
            settings = _writer_settings_text(report)
            if settings and settings[1]:
                fh.write('**Writer results: %s.** %s\n\n' % settings)
            elif settings:
                fh.write('Writer results: %s.\n\n' % settings[0])
            for line in failures:
                fh.write('- %s\n' % line)
            if not failures:
                fh.write('Every model that ran passed.\n')
            if report.get('writer') or report.get('writer_older'):
                fh.write('\n### Writer history\n\n')
                for line in saved_history_lines() + this_run_lines(report):
                    fh.write('- %s\n' % line)
    except OSError:
        pass


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--writer-models', default='grok-4.6,grok-4.3')
    ap.add_argument('--ocr-models',
                    default='grok-4.6,grok-4.3,grok-4.20-0309-non-reasoning')
    ap.add_argument('--checker-models', default='gpt-5.6-sol,gpt-6.2-sol')
    ap.add_argument('--writer-runs', type=int, default=3)
    ap.add_argument('--ocr-runs', type=int, default=2)
    ap.add_argument('--flyer-set', choices=('made_up', 'realistic', 'both'),
                    default='made_up',
                    help='which flyer pictures the picture reads use; the '
                         'realistic set is synthetic (drawn or mock pictures '
                         "of made-up schools), not real families' flyers")
    ap.add_argument('--writer-path',
                    choices=(writer_path_bench.PATH_OLDER,
                             writer_path_bench.PATH_PRODUCTION, 'both'),
                    default=writer_path_bench.PATH_PRODUCTION,
                    help='which letter path the writer part runs: the one '
                         'customers get (default), the older mode, or both '
                         '(production decides pass or fail, older is for '
                         'comparison only)')
    ap.add_argument('--second-readers', choices=('on', 'off'), default='on',
                    help='production path only: run the date second read and '
                         'the same-fact judge (they call the checker model)')
    ap.add_argument('--show-engine-log', action='store_true',
                    help='production path only: print the letter engine\'s '
                         'own log lines after each run (they may name row '
                         'titles of the founder\'s frozen pack); off by '
                         'default, the log then carries only tag counts')
    ap.add_argument('--history', action='store_true',
                    help='print the saved earlier writer runs and exit')
    ap.add_argument('--record-flags', metavar='PATH',
                    help='fill the recorded production flags file from a '
                         'saved copy of the admin flags JSON and exit')
    ap.add_argument('--recorded-by', metavar='TEXT',
                    help='who recorded the flags and when (needed with '
                         '--record-flags)')
    args = ap.parse_args(argv)
    if args.record_flags:
        if not (args.recorded_by or '').strip():
            ap.error('--record-flags needs --recorded-by "who, when"')
        return record_flags(args.record_flags, args.recorded_by)
    if args.history:
        for line in saved_history_lines():
            print(line)
        return 0
    for name in ('writer_models', 'ocr_models', 'checker_models'):
        # "none" skips that part, so the cheap picture reads can run alone.
        if getattr(args, name).strip().lower() == 'none':
            setattr(args, name, '')
    if not llm_client.oneshot_xai_enabled():
        print('needs ONESHOT_XAI_ENABLED=1 and XAI_API_KEY')
        return 2
    report = {'writer': {}, 'ocr': {}, 'checker': {},
              'writer_path': args.writer_path}
    for m in [x.strip() for x in args.checker_models.split(',') if x.strip()]:
        report['checker'][m] = bench_checker(m)
        print('CHECKER', m, json.dumps(report['checker'][m]), flush=True)
    for m in [x.strip() for x in args.ocr_models.split(',') if x.strip()]:
        report['ocr'][m] = bench_ocr(m, runs=args.ocr_runs,
                                   flyer_set=args.flyer_set)
        print('OCR', m, json.dumps(report['ocr'][m]), flush=True)
    os.environ.pop('IMAGE_OCR_MODEL', None)
    writer_models = [x.strip() for x in args.writer_models.split(',')
                     if x.strip()]
    second_readers = args.second_readers == 'on'
    if writer_models:
        _print_checklist_revisions()
        paths = ((writer_path_bench.PATH_PRODUCTION,
                  writer_path_bench.PATH_OLDER)
                 if args.writer_path == 'both' else (args.writer_path,))
        _print_writer_path_lines(paths)
    for m in writer_models:
        if args.writer_path == 'older':
            report['writer'][m] = bench_writer(
                m, runs=args.writer_runs, path='older')
        else:
            report['writer'][m] = bench_writer(
                m, runs=args.writer_runs, path='production',
                second_readers=second_readers,
                show_engine_log=args.show_engine_log)
        print('WRITER', m, json.dumps(report['writer'][m]), flush=True)
    if args.writer_path == 'both':
        report['writer_older'] = {}
        for m in writer_models:
            report['writer_older'][m] = bench_writer(
                m, runs=args.writer_runs, path='older')
            print('WRITER_OLDER', m, json.dumps(report['writer_older'][m]),
                  flush=True)
    if report['writer'] or report.get('writer_older'):
        _print_writer_history(report)
    print('REPORT_JSON ' + json.dumps(report))
    failures = evaluate(report)
    _write_step_summary(report, failures)
    settings = _writer_settings_text(report)
    settings_line = ''
    if settings:
        settings_line = 'WRITER_SETTINGS ' + settings[0]
        if settings[1]:
            settings_line += ': ' + settings[1]
    if failures:
        if settings_line:
            print(settings_line)
        # Exit non-zero so the workflow run is marked failed. The report
        # above is still in the log. The baseline (grok-4.6) is held to the
        # same bar as the candidates, so a failing baseline fails the run
        # too; the lines below say which model each failure belongs to.
        print('BENCH FAILED: %d model result(s) missed or invented a fact, '
              'or returned an uncertain, cut-off or incomplete read'
              % len(failures))
        for line in failures:
            tag = 'baseline' if BASELINE_MODEL in line else 'candidate'
            print(f'  [{tag}] {line}')
        return 1
    if settings_line:
        print(settings_line)
    print('BENCH PASSED: every model that ran passed its bar')
    return 0


if __name__ == '__main__':
    sys.exit(main())
