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
   made-up dates). Each must come back with every planted date, time and
   place.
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
    os.environ['ONESHOT_XAI_MODEL'] = model
    assert llm_client.resolve_model('claude-sonnet-4-6') == model, (
        'ONESHOT_XAI_MODEL did not reach the writer')
    rec = _Recorder(llm_client.make_client(timeout=600.0, max_retries=0))
    results = []
    for i in range(runs):
        try:
            parsed = cmp._run_brief(cmp.KEEP_EMAILS + cmp.JUNK_EMAILS, rec)
            s = cmp.summarize_run(parsed)
            results.append({
                'run': i + 1, 'pass': bool(s['pass']),
                'keep_missed': len((s.get('keep') or {}).get('missed') or []),
                'junk_hits': len((s.get('junk') or {}).get('hits') or []),
                'builds_ok': bool((s.get('builds') or {}).get('pass')),
                'n_events': s.get('n_events'), 'n_actions': s.get('n_actions'),
                'error': s.get('error'),
            })
        except Exception as e:  # noqa: BLE001
            results.append({'run': i + 1, 'pass': False,
                            'error': type(e).__name__})
    out = _summ(model, rec.calls)
    out['runs'] = results
    out['pass_all'] = all(r['pass'] for r in results)
    return out


# ---------------------------------------------------------------------------
# 2. Synthetic flyers
# ---------------------------------------------------------------------------

FLYERS = [
    {'name': 'clean_typed',
     'lines': ['MAPLEWOOD ELEMENTARY PTA', 'Fall Carnival',
               'Saturday, October 17, 2026', '10:00 AM - 2:00 PM',
               'Back field behind the gym', 'Tickets $5 at the door'],
     'needles': [['october 17', 'oct 17', '10/17'], ['10:00', '10 am', '10am'],
                 ['back field'], ['$5']]},
    {'name': 'two_dates',
     'lines': ['Grade 3 Field Trip - Science Museum',
               'Permission slip due Monday, Nov 9',
               'Trip day: Thursday, November 12, 2026',
               'Bus leaves 8:15 AM sharp', 'Pack a lunch'],
     'needles': [['nov 9', 'november 9', '11/9'],
                 ['november 12', 'nov 12', '11/12'], ['8:15']]},
    {'name': 'small_font_with_logo',
     'small': True, 'logo': True,
     'lines': ['Riverbend Youth Soccer', 'Picture Day: Sat 3/14/2027',
               'U8 teams 9:30 AM, U10 teams 11:00 AM',
               'Field 4, Riverbend Park', 'Wear full uniform'],
     'needles': [['3/14', 'march 14'], ['9:30'], ['11:00'], ['field 4']]},
    {'name': 'low_contrast_rotated',
     'rotate': 4, 'faint': True,
     'lines': ['Spring Concert', 'Wednesday, April 22, 2026 at 6:30 PM',
               'Oak Hall auditorium', 'Doors open 6:00 PM'],
     'needles': [['april 22', 'apr 22', '4/22'], ['6:30'], ['oak hall']]},
    {'name': 'busy_photo_jpeg',
     'busy': True, 'jpeg': True,
     'lines': ['WINTER BOOK FAIR', 'Mon Dec 7 - Fri Dec 11',
               'Library, 8:00-8:30 AM and 2:45-3:30 PM',
               'Family night Thursday Dec 10, 5-7 PM',
               'Volunteers sign up by Dec 2'],
     'needles': [['dec 7', 'december 7', '12/7'], ['dec 10', 'december 10', '12/10'],
                 ['2:45'], ['dec 2', 'december 2', '12/2'], ['library']]},
    {'name': 'no_date_on_purpose',
     'lines': ['Lost and Found', 'Please check the bin by the office',
               'Unclaimed items are donated'],
     'needles': [['lost and found'], ['office']]},
]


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


def _has(text, alts):
    low = (text or '').lower()
    return any(a in low for a in alts)


def bench_ocr(model, runs=2):
    import sms_media
    os.environ['IMAGE_OCR_MODEL'] = model
    assert sms_media._model() == model, 'IMAGE_OCR_MODEL did not take'
    rec = _Recorder(llm_client.make_client(timeout=120.0, max_retries=0))
    flyers = []
    for spec in FLYERS:
        raw = draw_flyer(spec)
        per_run = []
        for _ in range(runs):
            ctype = 'image/jpeg' if spec.get('jpeg') else 'image/png'
            out = sms_media.ocr_image_outcome(raw, ctype, client=rec,
                                              caller='bench_ocr_cost_cut')
            got = [_has(out.text, alts) for alts in spec['needles']]
            per_run.append({'status': out.status,
                            'found': sum(got), 'of': len(got),
                            'all': all(got)})
        flyers.append({'flyer': spec['name'], 'runs': per_run,
                       'pass': all(r['all'] for r in per_run)})
    out = _summ(model, rec.calls)
    out['flyers'] = flyers
    out['pass_all'] = all(f['pass'] for f in flyers)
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


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--writer-models', default='grok-4.6,grok-4.3')
    ap.add_argument('--ocr-models',
                    default='grok-4.6,grok-4.3,grok-4.20-0309-non-reasoning')
    ap.add_argument('--checker-models', default='gpt-5.6-sol,gpt-6.2-sol')
    ap.add_argument('--writer-runs', type=int, default=3)
    ap.add_argument('--ocr-runs', type=int, default=2)
    args = ap.parse_args(argv)
    if not llm_client.oneshot_xai_enabled():
        print('needs ONESHOT_XAI_ENABLED=1 and XAI_API_KEY')
        return 2
    report = {'writer': {}, 'ocr': {}, 'checker': {}}
    for m in [x.strip() for x in args.checker_models.split(',') if x.strip()]:
        report['checker'][m] = bench_checker(m)
        print('CHECKER', m, json.dumps(report['checker'][m]), flush=True)
    for m in [x.strip() for x in args.ocr_models.split(',') if x.strip()]:
        report['ocr'][m] = bench_ocr(m, runs=args.ocr_runs)
        print('OCR', m, json.dumps(report['ocr'][m]), flush=True)
    os.environ.pop('IMAGE_OCR_MODEL', None)
    for m in [x.strip() for x in args.writer_models.split(',') if x.strip()]:
        report['writer'][m] = bench_writer(m, runs=args.writer_runs)
        print('WRITER', m, json.dumps(report['writer'][m]), flush=True)
    print('REPORT_JSON ' + json.dumps(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
