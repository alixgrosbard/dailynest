"""AI-cost plan Step D pass check: does the cache-prefix layout actually
get cache reuse and lower cost on a representative repeated request.

WHY THIS EXISTS

`WRITER_PROMPT_CACHE_PREFIX` (see `oneshot_digest.py`) restructures the
writer prompt so the ~4,000-token rulebook rides as a `system` message
with no per-family content, while everything that changes per family,
per day and per email window moves into the user message. The claim is
that this lets the provider serve the rulebook from cache on the SECOND
of two back-to-back calls that share it (the writer's daily-brief chunks
already make more than one call per family per morning, each carrying
the identical rulebook). This module is the proof: build the same prompt
two ways (the old single-message layout, and the split layout) over two
overlapping synthetic email windows, and — with `execute=1` — actually
call the model to see whether the split layout's second call reports
cached input tokens and the single layout's does not.

WHAT THIS COSTS

Four writer calls per run (2 layouts x 2 windows), times `runs`. No
customer table is touched and nothing is emailed to anyone. `spawn()`
saves ONE JSON artifact to the persistent disk, readable under
`/admin/oneshot-shadows`, the same posture as the 2.0 shadow copies.

DATA

The email pack below is entirely invented: a made-up parent ("Sam
Rivera"), two made-up kids ("Avery", "Rowan") at a made-up school
("Maple Street Elementary"), and eight made-up school emails. No
customer name, address, or content appears anywhere in this file.
"""

import json
import threading
import time
from types import SimpleNamespace

import oneshot_digest
import benchmark_quality
import llm_pricing

BENCH_EMAIL = 'sam.rivera.bench@example.com'

PROFILE = {'display_name': 'Sam Rivera', 'email': BENCH_EMAIL}

KIDS = [
    {'name': 'Avery', 'grade': 2, 'school': 'Maple Street Elementary',
     'activities': ['soccer']},
    {'name': 'Rowan', 'grade': -1, 'school': 'Maple Street Elementary'},
]

# Eight invented emails, ~300-600 chars of body each, so the assembled
# prompt clears the roughly 1,024-token floor xAI needs before it will
# cache a prefix at all. Windows A (1-6) and B (3-8) overlap on purpose —
# that overlap is what a real daily-chunk-then-next-window call shares.
_BENCH_EMAILS = [
    {
        'gmail_id': 'bench-001',
        'sender': 'Maple Street Elementary <office@maplestreet.example.org>',
        'subject': '2nd Grade Curriculum Night — Thursday',
        'date': 'Mon, 01 Sep 2025 09:12:00 -0400',
        'body': (
            'Dear 2nd Grade Families, please join Ms. Okafor on Thursday, September 11 '
            'at 6:30pm in Room 214 for Curriculum Night. We will walk '
            'through the fall reading and math units, share how homework '
            'will be assigned this year, and answer questions about the '
            'class field trip planned for October. Light refreshments will '
            'be served in the cafeteria beforehand starting at 6:00pm. '
            'Parking is available in the north lot after 5:30pm.'
        ),
    },
    {
        'gmail_id': 'bench-002',
        'sender': 'Maple Street PTA <pta@maplestreet.example.org>',
        'subject': 'Fall Book Fair volunteers needed',
        'date': 'Tue, 02 Sep 2025 14:03:00 -0400',
        'body': (
            'The Fall Book Fair runs September 22-26 in the library. We '
            'still need volunteers for the Tuesday and Wednesday afternoon '
            'shifts, 2:30-4:00pm, helping students find books and running '
            'the register. Sign up using the link in this email if you can '
            'spare an hour. All proceeds go toward new classroom libraries '
            'for both the 1st and 2nd grade wings.'
        ),
    },
    {
        'gmail_id': 'bench-003',
        'sender': 'Coach Ruiz <soccer@maplestreetsoccer.example.org>',
        'subject': 'Avery — practice moved to Wednesday, September 10',
        'date': 'Wed, 03 Sep 2025 08:45:00 -0400',
        'body': (
            'Hi Rivera family, a quick note that Avery\'s U8 soccer practice '
            'is now Wednesday, September 10 at 5:00pm because '
            'the field is closed for mowing on Tuesday, September 9. Same location, same '
            'gear — cleats, shin guards, and a water bottle. Please have '
            'Avery there by 4:50pm so we can start warmups on time. Game '
            'schedule for the following week is unchanged.'
        ),
    },
    {
        'gmail_id': 'bench-004',
        'sender': 'Maple Street Pre-K <prek@maplestreet.example.org>',
        'subject': 'Rowan — Pre-K photo day Monday, September 15',
        'date': 'Wed, 03 Sep 2025 16:20:00 -0400',
        'body': (
            'Pre-K photo day is Monday, September 15. Please dress Rowan in '
            'a solid color that is not white, and send the order form back '
            'in the folder by Friday, September 12 if you would like to purchase prints. '
            'Retakes for anyone absent or unhappy with their photo will be '
            'held Monday, September 22. No need to bring anything extra — '
            'photos are taken during the regular morning circle time.'
        ),
    },
    {
        'gmail_id': 'bench-005',
        'sender': 'Maple Street Elementary <office@maplestreet.example.org>',
        'subject': 'Early dismissal Friday for staff development',
        'date': 'Thu, 04 Sep 2025 10:00:00 -0400',
        'body': (
            'Friday, September 12 is an early dismissal day for staff development. '
            'All students, including Pre-K, will be released at 12:15pm '
            'instead of the usual 3:00pm. Aftercare is not available that '
            'day. Please make arrangements for pickup or an alternate ride '
            'home by 12:15pm sharp. Buses will run on the early schedule as '
            'well.'
        ),
    },
    {
        'gmail_id': 'bench-006',
        'sender': 'Maple Street Cafeteria <cafeteria@maplestreet.example.org>',
        'subject': 'Lunch account balance reminder',
        'date': 'Thu, 04 Sep 2025 12:30:00 -0400',
        'body': (
            'This is a reminder that the school lunch account for the '
            'Rivera household has a balance of $4.50, which will cover about '
            'one more lunch. Please add funds through the parent portal to '
            'avoid a lapse in service. Balances under $5 trigger an '
            'automatic reminder each week until the account is topped up.'
        ),
    },
    {
        'gmail_id': 'bench-007',
        'sender': 'Coach Ruiz <soccer@maplestreetsoccer.example.org>',
        'subject': 'Avery — Saturday, September 13 game moved to 10am',
        'date': 'Fri, 05 Sep 2025 09:00:00 -0400',
        'body': (
            'Quick update: Saturday, September 13\'s soccer game against the Riverside '
            'Wildcats has moved from 9am to 10am at the same field '
            '(Maple Street Park, Field 2). Please arrive by 9:40am for '
            'warmups. Bring a labeled water bottle since it is expected to '
            'be warm. There will be no practice on Monday, September 15 '
            'because we play Saturday instead.'
        ),
    },
    {
        'gmail_id': 'bench-008',
        'sender': 'Maple Street Pre-K <prek@maplestreet.example.org>',
        'subject': 'Rowan — permission slip for nature walk due Monday',
        'date': 'Fri, 05 Sep 2025 15:10:00 -0400',
        'body': (
            'Pre-K is taking a short nature walk around the school pond on '
            'Wednesday, September 17 morning. Please sign and return the attached '
            'permission slip by Monday, September 15 so Rowan can join. Closed-toe shoes '
            'are required; no need for anything else. Students who do not '
            'return the slip will stay with the other class for the '
            'morning.'
        ),
    },
]

WINDOW_A = _BENCH_EMAILS[0:6]
WINDOW_B = _BENCH_EMAILS[2:8]

# Deliberately a Tuesday, not a Sunday: this bench measures the writer's
# ordinary daily-brief prompt, not the Sunday-planning block.
TODAY_ISO_DEFAULT = '2025-09-09'
FIXTURE_VERSION = '2025-09-09-explicit-dates-v2'


# Facts deliberately name source ids, dates, clocks and children.  A title may
# be phrased naturally, but it must retain these meaningful terms.  Every
# source fact remains separate so two facts from one email cannot collapse.
_EXPECTED_FACTS = {
    'A': [
        {'kind': 'event', 'source_email_id': 'bench-001', 'date': '2025-09-11', 'time': '18:30', 'child': 'Avery', 'terms': ['curriculum', 'night', 'room 214', 'reading', 'math', 'homework', 'field trip', 'refreshments', 'north lot'], 'term_groups': [['6:00', '6pm'], ['5:30', '5:30pm']]},
        {'kind': 'event', 'source_email_id': 'bench-002', 'date': '2025-09-22', 'time': '', 'child': 'Family', 'child_any_of': ['Family', 'Unknown'], 'terms': ['book', 'fair', 'library']},
        {'kind': 'action', 'source_email_id': 'bench-002', 'date': '', 'time': '', 'child': 'Family', 'child_any_of': ['Family', 'Unknown'], 'terms': ['volunteer', 'tuesday', 'wednesday', '2:30', 'sign up'], 'term_groups': [['4:00', '4pm']]},
        {'kind': 'event', 'source_email_id': 'bench-003', 'date': '2025-09-10', 'time': '17:00', 'child': 'Avery', 'terms': ['soccer', 'practice', 'cleats', 'shin guards', 'water', '4:50']},
        {'kind': 'event', 'source_email_id': 'bench-003', 'date': '2025-09-09', 'time': '', 'child': 'Avery', 'optional': True, 'terms': ['practice', 'field', 'mowing'], 'term_groups': [['practice canceled', 'practice cancelled']]},
        {'kind': 'event', 'source_email_id': 'bench-004', 'date': '2025-09-15', 'time': '', 'child': 'Rowan', 'terms': ['photo', 'day', 'solid color', 'not white']},
        {'kind': 'action', 'source_email_id': 'bench-004', 'date': '2025-09-12', 'time': '', 'child': 'Rowan', 'terms': ['order', 'form', 'folder']},
        {'kind': 'event', 'source_email_id': 'bench-004', 'date': '2025-09-22', 'time': '', 'child': 'Rowan', 'terms': ['photo', 'retakes']},
        {'kind': 'event', 'source_email_id': 'bench-005', 'date': '2025-09-12', 'time': '12:15', 'child': 'Family', 'child_any_of': ['Family', 'Unknown'], 'row_group': 'early_pickup', 'terms': ['early', 'dismissal', 'aftercare', 'buses', 'early schedule']},
        {'kind': 'action', 'source_email_id': 'bench-005', 'date': '2025-09-12', 'time': '', 'child': 'Family', 'child_any_of': ['Family', 'Unknown'], 'row_group': 'early_pickup', 'terms': ['arrange', 'pickup'], 'alternatives': [{'kind': 'event', 'time': '12:15', 'terms': ['pickup']}]},
        {'kind': 'action', 'source_email_id': 'bench-006', 'date': '', 'time': '', 'child': 'Family', 'terms': ['add', 'funds', '4.50', 'lunch']},
    ],
    'B': [
        {'kind': 'event', 'source_email_id': 'bench-003', 'date': '2025-09-10', 'time': '17:00', 'child': 'Avery', 'terms': ['soccer', 'practice', 'cleats', 'shin guards', 'water', '4:50']},
        {'kind': 'event', 'source_email_id': 'bench-003', 'date': '2025-09-09', 'time': '', 'child': 'Avery', 'optional': True, 'terms': ['practice', 'field', 'mowing'], 'term_groups': [['practice canceled', 'practice cancelled']]},
        {'kind': 'event', 'source_email_id': 'bench-004', 'date': '2025-09-15', 'time': '', 'child': 'Rowan', 'terms': ['photo', 'day', 'solid color', 'not white']},
        {'kind': 'action', 'source_email_id': 'bench-004', 'date': '2025-09-12', 'time': '', 'child': 'Rowan', 'terms': ['order', 'form', 'folder']},
        {'kind': 'event', 'source_email_id': 'bench-004', 'date': '2025-09-22', 'time': '', 'child': 'Rowan', 'terms': ['photo', 'retakes']},
        {'kind': 'event', 'source_email_id': 'bench-005', 'date': '2025-09-12', 'time': '12:15', 'child': 'Family', 'child_any_of': ['Family', 'Unknown'], 'row_group': 'early_pickup', 'terms': ['early', 'dismissal', 'aftercare', 'buses', 'early schedule']},
        {'kind': 'action', 'source_email_id': 'bench-005', 'date': '2025-09-12', 'time': '', 'child': 'Family', 'child_any_of': ['Family', 'Unknown'], 'row_group': 'early_pickup', 'terms': ['arrange', 'pickup'], 'alternatives': [{'kind': 'event', 'time': '12:15', 'terms': ['pickup']}]},
        {'kind': 'action', 'source_email_id': 'bench-006', 'date': '', 'time': '', 'child': 'Family', 'terms': ['add', 'funds', '4.50', 'lunch']},
        {'kind': 'event', 'source_email_id': 'bench-007', 'date': '2025-09-13', 'time': '10:00', 'child': 'Avery', 'terms': ['soccer', 'riverside', 'field 2', '9:40', 'water']},
        {'kind': 'event', 'source_email_id': 'bench-007', 'date': '2025-09-15', 'time': '', 'child': 'Avery', 'terms': [], 'term_groups': [['no practice', 'practice canceled', 'practice cancelled']]},
        {'kind': 'event', 'source_email_id': 'bench-008', 'date': '2025-09-17', 'time': '', 'child': 'Rowan', 'terms': ['nature', 'walk', 'pond', 'closed-toe shoes']},
        {'kind': 'action', 'source_email_id': 'bench-008', 'date': '2025-09-15', 'time': '', 'child': 'Rowan', 'terms': ['permission', 'slip', 'sign', 'return', 'other class']},
    ],
}


def _completed_stop_reason(value):
    """Only provider-documented completed replies can qualify for a pass."""
    return value in ('end_turn', 'completed')


def _emails_for_window(name):
    return list(WINDOW_A) if name == 'A' else list(WINDOW_B)


def build_layouts(today_iso=None):
    """Prompts for each of ('single', 'split') x ('A', 'B').

    Returns {'single': {'A': prompt, 'B': prompt},
             'split': {'A': prompt, 'B': prompt},
             'sizes': {layout: {window: {'stable_chars', 'body_chars'}}},
             'split_stable_matches': bool}
    """
    today_iso = today_iso or TODAY_ISO_DEFAULT
    prompts = {'single': {}, 'split': {}}
    sizes = {'single': {}, 'split': {}}
    for layout in ('single', 'split'):
        for window in ('A', 'B'):
            emails = _emails_for_window(window)
            prompt = oneshot_digest.build_oneshot_prompt(
                PROFILE, KIDS, emails, today_iso,
                remember_block='', extra_rules='',
                one_brain_override=True,
                cache_prefix_override=(layout == 'split'))
            prompts[layout][window] = prompt
            stable, body = oneshot_digest.split_cached_prompt(prompt)
            sizes[layout][window] = {
                'stable_chars': len(stable) if stable is not None else 0,
                'body_chars': len(body),
            }
    split_stable_a, _ = oneshot_digest.split_cached_prompt(
        prompts['split']['A'])
    split_stable_b, _ = oneshot_digest.split_cached_prompt(
        prompts['split']['B'])
    return {
        'prompts': prompts,
        'sizes': sizes,
        'split_stable_matches': (split_stable_a is not None
                                 and split_stable_a == split_stable_b),
    }


def _row_titles(data):
    """Sorted, case-insensitive comparable set of what the reply produced:
    event titles plus action-item tasks."""
    titles = []
    for ev in (data.get('events') or []):
        if isinstance(ev, dict) and ev.get('title'):
            titles.append(str(ev['title']))
    for item in (data.get('action_items') or []):
        if isinstance(item, dict) and item.get('task'):
            titles.append(str(item['task']))
    return sorted(titles)


def _letters_compare(single_titles, split_titles):
    single_set = {t.strip().lower() for t in single_titles}
    split_set = {t.strip().lower() for t in split_titles}
    only_single = sorted(single_set - split_set)
    only_split = sorted(split_set - single_set)
    both = sorted(single_set & split_set)
    verdict = 'same rows' if (not only_single and not only_split) \
        else 'rows differ — read both'
    return {
        'only_in_single': only_single,
        'only_in_split': only_split,
        'in_both': both,
        'quality_verdict': verdict,
    }


def run(execute=False, runs=1, model=None):
    """Dry run by default. execute=True makes real writer calls, window A
    then window B immediately after, per layout, per run. Never raises."""
    try:
        runs = max(1, int(runs or 1))
    except (TypeError, ValueError):
        runs = 1

    layouts = build_layouts()
    provider = None
    resolved_model = None
    try:
        import llm_client
        provider = llm_client.writer_vendor()
        resolved_model = oneshot_digest._oneshot_model(model)
    except Exception as e:
        provider = f'unknown ({e})'

    if not execute:
        return {
            'bench': 'prompt_cache_bench',
            'fixture_version': FIXTURE_VERSION,
            'as_of': TODAY_ISO_DEFAULT,
            'executed': False,
            'provider': provider,
            'model': resolved_model,
            'runs': runs,
            'planned_calls': 2 * 2 * runs,
            'layout_sizes': layouts['sizes'],
            'split_stable_matches_across_windows': (
                layouts['split_stable_matches']),
            'note': ('dry run: no model call was made. Pass execute=1 to '
                     'actually call the writer and measure cache reuse.'),
        }

    calls = []
    for layout in ('single', 'split'):
        for run_index in range(runs):
            for window in ('A', 'B'):
                prompt = layouts['prompts'][layout][window]
                record = {
                    'layout': layout, 'window': window,
                    'run_index': run_index,
                }
                started = time.monotonic()
                try:
                    call_model = oneshot_digest._oneshot_model(model)
                    record['requested_model'] = call_model
                    client = oneshot_digest._oneshot_client(call_model)
                    kw = oneshot_digest._oneshot_create_kwargs(
                        call_model, prompt)
                    attempts = [0]
                    original_messages = client.messages

                    class _CountedMessages:
                        def create(self, **create_kw):
                            attempts[0] += 1
                            return original_messages.create(**create_kw)

                    resp = oneshot_digest._messages_create(
                        SimpleNamespace(messages=_CountedMessages()), **kw)
                    actual_model = str(getattr(resp, 'model', None) or call_model)
                    record['model'] = actual_model
                    elapsed = time.monotonic() - started
                    import llm_client
                    usage_data = llm_client.usage_summary(resp)
                    usage = getattr(resp, 'usage', None)
                    input_tokens = usage_data['input_tokens']
                    output_tokens = usage_data['output_tokens']
                    cached = usage_data['cache_read_input_tokens']
                    cache_written = getattr(usage, 'cache_creation_input_tokens', None)
                    stop_reason = getattr(resp, 'stop_reason', None)
                    text = oneshot_digest._response_text(resp)
                    try:
                        data = oneshot_digest._extract_json(text)
                        rows, invalid_rows = benchmark_quality.normalize_one_brain_rows(
                            data, _emails_for_window(window), KIDS,
                            scope=BENCH_EMAIL)
                        fact_check = benchmark_quality.compare_expected_facts(
                            _EXPECTED_FACTS[window], rows)
                    except Exception as parse_err:
                        data = None
                        rows, invalid_rows = [], [{'reason': 'response parse failed'}]
                        fact_check = {'matches': False, 'missing': _EXPECTED_FACTS[window],
                                      'matched': [], 'expected_count': len(_EXPECTED_FACTS[window])}
                        record['parse_error'] = str(parse_err)
                    priced_input = input_tokens
                    cache_value = cached or 0
                    shape = usage_data['input_includes_cache']
                    if provider == 'xai' and shape is False and input_tokens is not None:
                        priced_input = input_tokens + cache_value
                        record['cache_tokens_outside_input'] = True
                    estimated = (llm_pricing.estimate_usd(
                        actual_model, priced_input, output_tokens, cache_value,
                        cache_written or 0)
                        if input_tokens is not None and output_tokens is not None
                        and (provider != 'xai' or shape in (True, False))
                        else None)
                    cost = usage_data['billed_usd']
                    cost_basis = 'billed' if cost is not None else 'estimate'
                    if cost is None:
                        cost = estimated
                    if attempts[0] != 1:
                        cost = None
                        cost_basis = 'unknown'
                    try:
                        oneshot_digest._log_oneshot_call(
                            resp, 'prompt_cache_bench', call_model, None)
                    except Exception:
                        pass
                    record.update({
                        'input_tokens': input_tokens,
                        'cached_tokens': cached,
                        'output_tokens': output_tokens,
                        'elapsed_seconds': round(elapsed, 3),
                        'cache_write_tokens': cache_written,
                        'attempt_count': attempts[0],
                        'input_includes_cache': shape,
                        'usage_raw': usage_data['raw'],
                        'billed_cost_usd': usage_data['billed_usd'],
                        'cost_basis': cost_basis if cost is not None else 'unknown',
                        'stop_reason': stop_reason,
                        'estimated_cost_usd': estimated,
                        'cost_usd': cost,
                        'rows': rows,
                        'invalid_rows': invalid_rows,
                        'fact_check': fact_check,
                        'raw_response': text,
                    })
                except Exception as e:
                    record['error'] = f'{type(e).__name__}: {e}'
                calls.append(record)

    second_calls = {(rec.get('layout'), rec.get('run_index')): rec for rec in calls
                    if rec.get('window') == 'B'}
    cache_pairs = [
        {'run_index': run_index,
         'split_cached_tokens': (second_calls.get(('split', run_index)) or {}).get('cached_tokens'),
         'single_cached_tokens': (second_calls.get(('single', run_index)) or {}).get('cached_tokens')}
        for run_index in range(runs)]
    cache_all = bool(cache_pairs) and all(
        isinstance(pair['split_cached_tokens'], (int, float))
        and pair['split_cached_tokens'] > 0
        and pair['split_cached_tokens'] > (pair['single_cached_tokens'] or 0)
        for pair in cache_pairs)
    costs = {}
    for layout in ('single', 'split'):
        layout_costs = [rec.get('cost_usd') for rec in calls
                        if rec.get('layout') == layout]
        costs[layout] = (sum(layout_costs)
                         if len(layout_costs) == 2 * runs
                         and all(cost is not None for cost in layout_costs)
                         else None)
    quality_ok = bool(calls) and all(
        not rec.get('error') and not rec.get('parse_error')
        and _completed_stop_reason(rec.get('stop_reason'))
        and not rec.get('invalid_rows')
        and (rec.get('fact_check') or {}).get('matches') is True
        and not (rec.get('fact_check') or {}).get('needs_review')
        for rec in calls)
    cost_lower = (costs['split'] is not None and costs['single'] is not None
                  and costs['split'] < costs['single'])
    verdict = ('pass' if quality_ok and cache_all and cost_lower
               else 'not demonstrated')

    return {
        'bench': 'prompt_cache_bench',
        'fixture_version': FIXTURE_VERSION,
        'as_of': TODAY_ISO_DEFAULT,
        'executed': True,
        'provider': provider,
        'model': resolved_model,
        'runs': runs,
        'scope': {
            'synthetic_email_count': len(_BENCH_EMAILS),
            'windows': {'A': len(WINDOW_A), 'B': len(WINDOW_B)},
            'activation_ready': False,
            'not_certified': ('This synthetic eight-email, two-window check '
                              'does not certify the larger 40-original, '
                              '12-letter activation pack.'),
        },
        'models_observed': sorted({str(rec.get('model')) for rec in calls
                                   if rec.get('model')}),
        'calls': calls,
        'cache': {
            'second_call_pairs': cache_pairs,
            'all_runs_reuse': cache_all,
            'verdict': ('cache reuse demonstrated' if cache_all
                        else 'no cache reuse observed'),
        },
        'cost': {'single_total_cost_usd': costs['single'],
                 'split_total_cost_usd': costs['split'],
                 'comparison_basis': 'mixed billed and estimated per call',
                 'lower_total_cost': cost_lower},
        'letters': {'quality_verdict': ('complete valid source facts'
                                        if quality_ok else 'incomplete or invalid rows'),
                    'complete_valid_content': quality_ok},
        'verdict': verdict,
    }


def spawn(runs=1, model=None):
    """Background daemon thread: run(execute=True, ...), then save one
    JSON artifact to the shadow folder on disk. Fire-and-forget."""

    def _run():
        print(f'[prompt-cache-bench] starting runs={runs} model={model or "config"}')
        try:
            report = run(execute=True, runs=runs, model=model)
            verdict = report.get('verdict', 'unknown')
            payload = json.dumps(report, indent=1, default=str)
            escaped = (payload.replace('&', '&amp;').replace('<', '&lt;'))
            oneshot_digest.save_shadow_artifact(
                oneshot_digest.FOUNDER_SHADOW_TO,
                f'[prompt cache bench] {verdict}',
                f'<pre>{escaped}</pre>',
            )
            print(f'[prompt-cache-bench] done verdict={verdict}')
        except Exception as e:
            print(f'[prompt-cache-bench] thread failed: '
                  f'{type(e).__name__}: {e}')
            try:
                oneshot_digest.save_shadow_artifact(
                    oneshot_digest.FOUNDER_SHADOW_TO,
                    '[prompt cache bench failed]',
                    f'<pre>{type(e).__name__}: {e}</pre>',
                )
            except Exception:
                pass

    t = threading.Thread(target=_run, name='prompt-cache-bench', daemon=True)
    t.start()
    print(f'[prompt-cache-bench] spawned runs={runs} model={model or "config"}')
    return t
