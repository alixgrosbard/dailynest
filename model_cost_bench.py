"""Cheaper-model bench (cost cut, Dec 2026). Live calls; run by hand only.

Run from Actions -> letter-facts-live -> Run workflow with `bench` ticked.
It spends a few dollars of the writer key, so it never runs on push.

What it measures, per candidate Grok model, against grok-4.6:

1. WRITER: the frozen owner-only pack in oneshot_xai_compare.py (Alix's
   own Aug 22 letter plus the junk trap emails), 3 runs per model, all 3
   must pass. The second pack in that file (Jordan, example.com
   addresses) is NOT run here: this bench uses only the owner's own
   fixture and synthetic pictures.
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

Prints counts, seconds, tokens and list-price dollars only. It never
prints letter rows or email text, so the log carries no family content.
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

def bench_writer(model, runs=3):
    import oneshot_xai_compare as cmp
    os.environ[llm_client.WRITER_MODEL_ENV] = model
    assert llm_client.resolve_model('claude-sonnet-4-6') == model, (
        f'{llm_client.WRITER_MODEL_ENV} did not reach the writer')
    rec = _Recorder(llm_client.make_client(timeout=600.0, max_retries=0))
    results = []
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
                'run': i + 1, 'pass': bool(s['pass']),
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
            results.append({'run': i + 1, 'pass': False,
                            'error': type(e).__name__})
    out = _summ(model, rec.calls)
    out['runs'] = results
    out['pass_all'] = all(r['pass'] for r in results)
    return out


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
      junk row in, the letter builds).
    - ocr: every flyer, every read: no expected fact missing, nothing
      invented, a complete finished outcome (not uncertain, cut off or
      incomplete) with no doubt markers in the text (flyer_checks), no
      errors.
    - checker: the model id must answer.
    """
    failures = []
    for model, res in (report.get('writer') or {}).items():
        if not res.get('pass_all'):
            bad = [r for r in res.get('runs') or [] if not r.get('pass')]
            missed = sum(r.get('keep_missed', 0) or 0 for r in bad)
            failures.append(
                f'writer {model}: {len(bad)} of {len(res.get("runs") or [])} '
                f'runs failed ({missed} checklist items missed in total, '
                f'{res.get("errors", 0)} errored calls)')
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


def _write_step_summary(report, failures):
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not path:
        return
    try:
        with open(path, 'a', encoding='utf-8') as fh:
            fh.write('## Cheaper-model bench: %s\n\n' % (
                'FAILED' if failures else 'passed'))
            for line in failures:
                fh.write('- %s\n' % line)
            if not failures:
                fh.write('Every model that ran passed.\n')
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
    args = ap.parse_args(argv)
    for name in ('writer_models', 'ocr_models', 'checker_models'):
        # "none" skips that part, so the cheap picture reads can run alone.
        if getattr(args, name).strip().lower() == 'none':
            setattr(args, name, '')
    if not llm_client.oneshot_xai_enabled():
        print('needs ONESHOT_XAI_ENABLED=1 and XAI_API_KEY')
        return 2
    report = {'writer': {}, 'ocr': {}, 'checker': {}}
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
    if writer_models:
        _print_checklist_revisions()
    for m in writer_models:
        report['writer'][m] = bench_writer(m, runs=args.writer_runs)
        print('WRITER', m, json.dumps(report['writer'][m]), flush=True)
    print('REPORT_JSON ' + json.dumps(report))
    failures = evaluate(report)
    _write_step_summary(report, failures)
    if failures:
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
    print('BENCH PASSED: every model that ran passed its bar')
    return 0


if __name__ == '__main__':
    sys.exit(main())
