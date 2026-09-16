"""Turn claude_calls rollup rows into what a human reads on /admin and
/admin/spend-report.

Two callers, two shapes of the same underlying idea:
  - build_admin_spend(rows, window_days)   -> the small card on /admin,
    one row per (provider, caller, model) over a short window (7 days).
  - build_report(daily_rows, letters_by_day, days) -> the deeper daily
    trend at /admin/spend-report: per provider per day, per-provider
    totals, per cost-category ("bucket") totals, and a rough
    estimate-per-letter figure.

Both are pure functions over already-fetched rows (no DB access here),
so they're cheap to unit test and the DB query shape can change without
touching this math. render_html() turns a build_report() dict into a
plain HTML page — no Jinja template, this report is small and internal.

An UNKNOWN-priced model is never rendered as $0 anywhere in this module
— see llm_pricing.py's own docstring for why. It renders as the string
'unknown', and the caller (web_server.py / this module's render_html)
must never confuse that with zero spend.
"""

from __future__ import annotations

import html
from typing import Dict, List, Optional

import llm_pricing


# ---------------------------------------------------------------------------
# /admin spend card
# ---------------------------------------------------------------------------

def build_admin_spend(rows: List[Dict], window_days: int = 7) -> Dict:
    """Turn get_claude_spend_rollup() rows into the dict the /admin
    template renders. Each input row is one (provider, caller, model)
    group; this adds cost_usd/basis per row (via llm_pricing.cost_basis)
    and rolls up totals + a per-provider subtotal list.

    total_usd only sums the billed+estimated parts of each row (via
    llm_pricing.cost_breakdown) — a row with any unknown calls still
    contributes its known part to total_usd, and its unknown_calls to
    unknown_calls, but never pretends the unknown part is $0."""
    out_rows = []
    total_usd = 0.0
    billed_usd_total = 0.0
    estimate_usd_total = 0.0
    unknown_calls = 0
    failed_calls_total = 0
    calls_total = 0
    input_tokens_total = 0
    output_tokens_total = 0
    provider_totals: Dict[str, Dict] = {}

    for r in rows:
        calls = int(r.get('calls') or 0)
        failed_calls = int(r.get('failed_calls') or 0)
        provider = r.get('provider') or ''
        breakdown = llm_pricing.cost_breakdown(r)
        usd = breakdown['usd']
        basis = breakdown['basis']
        row_unknown_calls = breakdown['unknown_calls']

        row = {
            'provider': provider,
            'caller': r.get('caller') or '',
            'model': r.get('model') or '',
            'calls': calls,
            'failed_calls': failed_calls,
            'input_tokens': int(r.get('input_tokens') or 0),
            'output_tokens': int(r.get('output_tokens') or 0),
            'cache_read_tokens': int(r.get('cache_read_tokens') or 0),
            'reasoning_tokens': int(r.get('reasoning_tokens') or 0),
            'basis': basis,
            'cost_usd': usd,
            'unknown_calls': row_unknown_calls,
            'billed_usd': breakdown['billed_usd'],
            'estimate_usd': breakdown['estimate_usd'],
            'incomplete': breakdown['incomplete'],
        }
        out_rows.append(row)

        calls_total += calls
        failed_calls_total += failed_calls
        input_tokens_total += row['input_tokens']
        output_tokens_total += row['output_tokens']
        unknown_calls += row_unknown_calls
        billed_usd_total += breakdown['billed_usd']
        estimate_usd_total += breakdown['estimate_usd']
        total_usd += breakdown['billed_usd'] + breakdown['estimate_usd']

        pt = provider_totals.setdefault(
            provider or '(unknown)',
            {'provider': provider or '(unknown)', 'calls': 0,
             'unknown_calls': 0, 'billed_sum': 0.0, 'estimate_sum': 0.0})
        pt['calls'] += calls
        pt['unknown_calls'] += row_unknown_calls
        pt['billed_sum'] += breakdown['billed_usd']
        pt['estimate_sum'] += breakdown['estimate_usd']

    provider_subtotals = []
    for pt in sorted(provider_totals.values(),
                      key=lambda p: p['calls'], reverse=True):
        has_unknown = pt['unknown_calls'] > 0
        has_billed = pt['billed_sum'] > 0
        has_estimate = pt['estimate_sum'] > 0
        if not has_billed and not has_estimate:
            basis_summary = 'unknown'
        elif has_unknown:
            basis_summary = 'partial'
        elif has_billed and has_estimate:
            basis_summary = 'mixed'
        elif has_billed:
            basis_summary = 'billed'
        else:
            basis_summary = 'estimate'
        provider_subtotals.append({
            'provider': pt['provider'],
            'calls': pt['calls'],
            'unknown_calls': pt['unknown_calls'],
            'cost_usd': pt['billed_sum'] + pt['estimate_sum'],
            'basis_summary': basis_summary,
        })

    return {
        'rows': out_rows,
        'total_usd': total_usd,
        'billed_usd': billed_usd_total,
        'estimate_usd': estimate_usd_total,
        'unknown_calls': unknown_calls,
        'incomplete': unknown_calls > 0,
        'failed_calls': failed_calls_total,
        'total_calls': calls_total,
        'total_input_tokens': input_tokens_total,
        'total_output_tokens': output_tokens_total,
        'window_days': window_days,
        'provider_subtotals': provider_subtotals,
    }


# ---------------------------------------------------------------------------
# /admin/spend-report
# ---------------------------------------------------------------------------

def _empty_day_bucket():
    return {
        'calls': 0, 'ok_calls': 0, 'failed_calls': 0, 'timeout_calls': 0,
        'input_tokens': 0, 'output_tokens': 0, 'cache_read_tokens': 0,
        'reasoning_tokens': 0, 'estimate_usd': 0.0, 'billed_usd': None,
        'unknown_calls': 0,
        # internal only, stripped by _finalize_bucket: counts calls that
        # actually contributed to estimate_usd, so a bucket where EVERY
        # call is unknown-priced reports estimate_usd=None instead of a
        # misleading 0.0 (0.0 reads as "this cost nothing", not "we
        # don't know" — see llm_pricing.py's own docstring on this).
        '_priced_calls': 0,
    }


def _finalize_bucket(bucket):
    """Strip internal bookkeeping, turn a never-priced bucket's
    estimate_usd from 0.0 into None, and flag a bucket with any
    unknown-cost calls as incomplete (its dollar total is a floor, not
    the real one)."""
    if bucket.get('_priced_calls', 0) == 0:
        bucket['estimate_usd'] = None
    bucket.pop('_priced_calls', None)
    bucket['incomplete'] = bucket.get('unknown_calls', 0) > 0
    return bucket


def build_report(daily_rows: List[Dict], letters_by_day: Dict[str, int],
                  days: int) -> Dict:
    """Pure builder for /admin/spend-report. daily_rows is
    get_claude_spend_daily()'s output: one row per (day, provider,
    caller, model). letters_by_day is count_letters_sent_by_day()'s
    output: {'YYYY-MM-DD': count}.

    Returns a dict with:
      by_provider_day: {provider: {day: {...}}}
      provider_totals: {provider: {...}}  (window totals)
      grand_total: {...}
      buckets: {bucket: {provider: {...}}}  (classify_caller buckets)
      per_day: {day: {'letters_sent': N,
                       'estimate_per_letter_usd': float|None}}
      notes: [str, ...]

    A row whose provider is '' (legacy, pre-this-ship rows, or a model
    infer_provider() can't place) is bucketed under the literal string
    'legacy (unknown)' throughout, per spec, and priced by model name
    alone (same estimate_usd() call as everyone else — a legacy row with
    a recognized model name still prices fine; it's the PROVIDER that's
    unknown, not necessarily the price)."""
    by_provider_day: Dict[str, Dict[str, Dict]] = {}
    provider_totals: Dict[str, Dict] = {}
    grand_total = _empty_day_bucket()
    grand_total['billed_usd'] = None
    buckets: Dict[str, Dict[str, Dict]] = {}
    bucket_by_day: Dict[str, Dict[str, float]] = {}  # bucket -> day -> usd

    def _provider_key(row):
        return row.get('provider') or 'legacy (unknown)'

    for row in daily_rows:
        provider = _provider_key(row)
        day = row.get('day') or ''
        calls = int(row.get('calls') or 0)
        ok_calls = int(row.get('ok_calls') or 0)
        failed_calls = int(row.get('failed_calls') or 0)
        timeout_calls = int(row.get('timeout_calls') or 0)
        input_tokens = int(row.get('input_tokens') or 0)
        output_tokens = int(row.get('output_tokens') or 0)
        cache_read_tokens = int(row.get('cache_read_tokens') or 0)
        reasoning_tokens = int(row.get('reasoning_tokens') or 0)
        billed_usd = row.get('billed_usd')

        breakdown = llm_pricing.cost_breakdown(row)
        est = breakdown['estimate_usd'] if breakdown['priced_calls'] > 0 else None
        row_unknown_calls = breakdown['unknown_calls']
        row_billed_usd = breakdown['billed_usd']

        day_bucket = (by_provider_day.setdefault(provider, {})
                      .setdefault(day, _empty_day_bucket()))
        day_bucket['calls'] += calls
        day_bucket['ok_calls'] += ok_calls
        day_bucket['failed_calls'] += failed_calls
        day_bucket['timeout_calls'] += timeout_calls
        day_bucket['input_tokens'] += input_tokens
        day_bucket['output_tokens'] += output_tokens
        day_bucket['cache_read_tokens'] += cache_read_tokens
        day_bucket['reasoning_tokens'] += reasoning_tokens
        day_bucket['unknown_calls'] += row_unknown_calls
        if est is not None:
            day_bucket['estimate_usd'] += est
            day_bucket['_priced_calls'] += breakdown['priced_calls']
        if billed_usd is not None:
            day_bucket['billed_usd'] = (day_bucket['billed_usd'] or 0.0) + row_billed_usd

        pt = provider_totals.setdefault(provider, _empty_day_bucket())
        pt['calls'] += calls
        pt['ok_calls'] += ok_calls
        pt['failed_calls'] += failed_calls
        pt['timeout_calls'] += timeout_calls
        pt['input_tokens'] += input_tokens
        pt['output_tokens'] += output_tokens
        pt['cache_read_tokens'] += cache_read_tokens
        pt['reasoning_tokens'] += reasoning_tokens
        pt['unknown_calls'] += row_unknown_calls
        if est is not None:
            pt['estimate_usd'] += est
            pt['_priced_calls'] += breakdown['priced_calls']
        if billed_usd is not None:
            pt['billed_usd'] = (pt['billed_usd'] or 0.0) + row_billed_usd

        grand_total['calls'] += calls
        grand_total['ok_calls'] += ok_calls
        grand_total['failed_calls'] += failed_calls
        grand_total['timeout_calls'] += timeout_calls
        grand_total['input_tokens'] += input_tokens
        grand_total['output_tokens'] += output_tokens
        grand_total['cache_read_tokens'] += cache_read_tokens
        grand_total['reasoning_tokens'] += reasoning_tokens
        grand_total['unknown_calls'] += row_unknown_calls
        if est is not None:
            grand_total['estimate_usd'] += est
            grand_total['_priced_calls'] += breakdown['priced_calls']
        if billed_usd is not None:
            grand_total['billed_usd'] = (grand_total['billed_usd'] or 0.0) + row_billed_usd

        bucket = llm_pricing.classify_caller(row.get('caller'))
        b_provider = (buckets.setdefault(bucket, {})
                      .setdefault(provider, _empty_day_bucket()))
        b_provider['calls'] += calls
        b_provider['unknown_calls'] += row_unknown_calls
        if est is not None:
            b_provider['estimate_usd'] += est
            b_provider['_priced_calls'] += breakdown['priced_calls']
        if billed_usd is not None:
            b_provider['billed_usd'] = (b_provider['billed_usd'] or 0.0) + row_billed_usd

        if bucket in ('letter', 'first_letter', 'image', 'checker'):
            # The per-letter numerator is every dollar we can put a
            # number on: the provider's billed charge for the calls it
            # billed PLUS the list-price estimate for the rest.
            # cost_breakdown already splits the row into those two
            # disjoint parts, so adding both never double-counts a call.
            # Unknown calls (no bill, no usage) contribute no dollars and
            # are counted so the day can be labelled incomplete.
            known = row_billed_usd + (est or 0.0)
            day_spend = bucket_by_day.setdefault(
                day, {'usd': {}, 'unknown_calls': {}})
            day_spend['usd'][bucket] = day_spend['usd'].get(bucket, 0.0) + known
            day_spend['unknown_calls'][bucket] = (
                day_spend['unknown_calls'].get(bucket, 0) + row_unknown_calls)

    _finalize_bucket(grand_total)
    for provider_days in by_provider_day.values():
        for day_bucket in provider_days.values():
            _finalize_bucket(day_bucket)
    for pt in provider_totals.values():
        _finalize_bucket(pt)
    for providers in buckets.values():
        for b_provider in providers.values():
            _finalize_bucket(b_provider)

    per_day = {}
    all_days = set(letters_by_day.keys())
    for provider_days in by_provider_day.values():
        all_days |= set(provider_days.keys())
    for day in sorted(all_days):
        letters_sent = int(letters_by_day.get(day) or 0)
        day_spend = bucket_by_day.get(day, {'usd': {}, 'unknown_calls': {}})
        # classify_caller puts each call in exactly ONE bucket, so the
        # ordinary-letter and first-letter callers (oneshot_digest.may1,
        # first_double_check#N, ...) are disjoint sets. The per-letter
        # figure is labelled "ordinary + first letters combined", so both
        # are summed here, once each. first_letter is also shown on its
        # own under `buckets`; that is a second view of the same dollars,
        # not a second count inside this figure.
        relevant_buckets = ('letter', 'first_letter', 'image', 'checker')
        relevant = sum(day_spend['usd'].get(b, 0.0) for b in relevant_buckets)
        relevant_unknown = sum(day_spend['unknown_calls'].get(b, 0)
                               for b in relevant_buckets)
        per_day[day] = {
            'letters_sent': letters_sent,
            'known_usd': relevant,
            'unknown_calls': relevant_unknown,
            # the per-letter figure is a floor whenever any relevant call
            # that day has an unknown charge
            'incomplete': relevant_unknown > 0,
            'estimate_per_letter_usd': (
                relevant / letters_sent if letters_sent > 0 else None),
        }

    notes = [
        "Costs marked \"estimate\" use each provider's published list price "
        "at the short-context rate; costs marked \"billed\" come from the "
        "provider's own reported charge for that call and are only "
        "available on some endpoints (xAI, sometimes).",
        "A failed call (timeout, rate limit, error) reports no token "
        "usage, so its real charge is UNKNOWN, not zero — some vendors "
        "bill partial or failed generations. Unknown calls are counted "
        "separately and never folded into a dollar total.",
        "Rows from before this report shipped have no provider column "
        "and appear here as provider 'legacy (unknown)'; they are still "
        "priced by model name alone when the model is recognized.",
        "Compare these numbers against each provider's own console for "
        "the same UTC days before treating them as exact — this report "
        "estimates most of them.",
        "This report can only see calls made with this ADMIN_KEY's "
        "environment; a call made from a different environment using the "
        "same provider API key would not appear here.",
    ]

    return {
        'days': days,
        'by_provider_day': by_provider_day,
        'provider_totals': provider_totals,
        'grand_total': grand_total,
        'buckets': buckets,
        'per_day': per_day,
        'notes': notes,
    }


def _fmt_usd(v: Optional[float]) -> str:
    if v is None:
        return 'unknown'
    return f'${v:,.4f}'


def render_html(report: Dict) -> str:
    """Plain HTML rendering of build_report()'s output. No Jinja
    template — this is small, internal, and read directly off the
    dict, so a template file adds indirection without adding safety
    (every value below already goes through html.escape)."""
    e = html.escape
    parts = []
    parts.append('<!doctype html><html><head><meta charset="utf-8">')
    parts.append('<title>DailyNest — AI spend report</title>')
    parts.append(
        '<style>body{font-family:-apple-system,Helvetica,Arial,sans-serif;'
        'margin:24px;color:#222}table{border-collapse:collapse;margin:12px 0 24px}'
        'th,td{border:1px solid #ddd;padding:6px 10px;font-size:13px;text-align:right}'
        'th{background:#f4f0e8;text-align:right}td:first-child,th:first-child{text-align:left}'
        'h1{font-size:20px}h2{font-size:16px;margin-top:28px}'
        '.unknown{color:#b8860b;font-weight:600}'
        '.notes{font-size:13px;color:#555;max-width:760px}</style>')
    parts.append('</head><body>')
    parts.append(
        f'<h1>AI spend report &middot; last {e(str(report.get("days")))} days</h1>')

    gt = report.get('grand_total', {})
    parts.append('<h2>Grand total</h2><table><tr><th>Calls</th><th>Failed</th>'
                 '<th>Unknown-priced</th><th>Estimate</th><th>Billed</th></tr>')
    est_cell = _fmt_usd(gt.get('estimate_usd'))
    billed_cell = _fmt_usd(gt.get('billed_usd'))
    parts.append(
        f'<tr><td>{gt.get("calls", 0)}</td><td>{gt.get("failed_calls", 0)}</td>'
        f'<td>{gt.get("unknown_calls", 0)}</td>'
        f'<td>{e(est_cell)}</td><td>{e(billed_cell)}</td></tr></table>')
    if gt.get('unknown_calls'):
        parts.append(
            f'<p class="unknown">Incomplete: {gt.get("unknown_calls", 0)} '
            'call(s) reported no usage and no billed cost (charge unknown) '
            'and are not included in the totals above.</p>')

    parts.append('<h2>By provider</h2>')
    parts.append('<table><tr><th>Provider</th><th>Calls</th><th>Failed</th>'
                 '<th>Timeouts</th><th>Unknown-priced</th><th>Estimate</th>'
                 '<th>Billed</th></tr>')
    for provider, t in sorted(report.get('provider_totals', {}).items()):
        est_cell = _fmt_usd(t.get('estimate_usd'))
        billed_cell = _fmt_usd(t.get('billed_usd'))
        cls = ' class="unknown"' if t.get('unknown_calls') else ''
        parts.append(
            f'<tr><td>{e(provider)}</td><td>{t.get("calls", 0)}</td>'
            f'<td>{t.get("failed_calls", 0)}</td><td>{t.get("timeout_calls", 0)}</td>'
            f'<td{cls}>{t.get("unknown_calls", 0)}</td>'
            f'<td>{e(est_cell)}</td><td>{e(billed_cell)}</td></tr>')
    parts.append('</table>')

    parts.append('<h2>By day, per provider</h2>')
    for provider, days_map in sorted(report.get('by_provider_day', {}).items()):
        parts.append(f'<h3>{e(provider)}</h3>')
        parts.append('<table><tr><th>Day</th><th>Calls</th><th>OK</th>'
                     '<th>Failed</th><th>Timeouts</th><th>Input tok</th>'
                     '<th>Output tok</th><th>Cache read</th><th>Reasoning</th>'
                     '<th>Unknown-priced</th><th>Estimate</th><th>Billed</th></tr>')
        for day in sorted(days_map.keys()):
            d = days_map[day]
            est_cell = _fmt_usd(d.get('estimate_usd'))
            billed_cell = _fmt_usd(d.get('billed_usd'))
            cls = ' class="unknown"' if d.get('unknown_calls') else ''
            parts.append(
                f'<tr><td>{e(day)}</td><td>{d.get("calls", 0)}</td>'
                f'<td>{d.get("ok_calls", 0)}</td><td>{d.get("failed_calls", 0)}</td>'
                f'<td>{d.get("timeout_calls", 0)}</td><td>{d.get("input_tokens", 0)}</td>'
                f'<td>{d.get("output_tokens", 0)}</td><td>{d.get("cache_read_tokens", 0)}</td>'
                f'<td>{d.get("reasoning_tokens", 0)}</td>'
                f'<td{cls}>{d.get("unknown_calls", 0)}</td>'
                f'<td>{e(est_cell)}</td><td>{e(billed_cell)}</td></tr>')
        parts.append('</table>')

    parts.append('<h2>By cost category (bucket)</h2>')
    parts.append('<table><tr><th>Bucket</th><th>Provider</th><th>Calls</th>'
                 '<th>Estimate</th><th>Share of window estimate</th></tr>')
    window_estimate = gt.get('estimate_usd') or 0.0
    for bucket, providers in sorted(report.get('buckets', {}).items()):
        for provider, b in sorted(providers.items()):
            est_cell = _fmt_usd(b.get('estimate_usd'))
            share = ((b.get('estimate_usd') or 0.0) / window_estimate
                     if window_estimate else 0.0)
            parts.append(
                f'<tr><td>{e(bucket)}</td><td>{e(provider)}</td>'
                f'<td>{b.get("calls", 0)}</td><td>{e(est_cell)}</td>'
                f'<td>{share * 100:.1f}%</td></tr>')
    parts.append('</table>')

    parts.append(
        '<h2>Spend per letter '
        '(billed where the provider reported it, list-price estimate for '
        'the rest; ordinary+first letters combined; first-letter callers '
        'listed separately under buckets)</h2>')
    parts.append('<table><tr><th>Day</th><th>Letters sent</th>'
                 '<th>Per letter</th><th>Unknown-cost calls</th></tr>')
    for day in sorted(report.get('per_day', {}).keys()):
        d = report['per_day'][day]
        per_letter = d.get('estimate_per_letter_usd')
        per_letter_cell = (_fmt_usd(per_letter) if per_letter is not None
                            else 'n/a (0 letters)')
        if per_letter is not None and d.get('incomplete'):
            per_letter_cell += ' (floor; incomplete)'
        parts.append(
            f'<tr><td>{e(day)}</td><td>{d.get("letters_sent", 0)}</td>'
            f'<td>{e(per_letter_cell)}</td>'
            f'<td>{int(d.get("unknown_calls") or 0)}</td></tr>')
    parts.append('</table>')

    parts.append('<h2>Notes</h2><ul class="notes">')
    for note in report.get('notes', []):
        parts.append(f'<li>{e(note)}</li>')
    parts.append('</ul>')

    parts.append('</body></html>')
    return ''.join(parts)
