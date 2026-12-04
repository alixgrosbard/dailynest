"""List prices for every model this codebase can call, and the pure math
that turns claude_calls rows into a dollar estimate.

Stdlib only, no DB access — this module is pure so it's cheap to unit
test and safe to import from web_server.py, spend_report.py, and tests
alike.

PRICES ARE LIST PRICES, NOT BILLED COST. A provider's actual invoice can
differ (volume discounts, batch pricing, the >=200k-token surcharge some
vendors apply, promotional rates). Where a provider's API reports its
own billed cost (xAI's cost_in_usd_ticks on some endpoints), prefer that
— see cost_basis() below. An UNKNOWN model must never render as $0; it
renders as unknown, because $0 reads as "this call was free" and it
almost certainly wasn't.
"""

from __future__ import annotations

from typing import Optional


# $ per 1,000,000 tokens. Verified 2026-09-15 against each provider's own
# pricing page (source below); Anthropic's numbers are carried over from
# the pre-existing PRICE_PER_MTOK table in web_server.py and were not
# re-verified this session (as_of says so explicitly for those rows).
LIST_PRICES = {
    'grok-4.6': {
        'provider': 'xai',
        'input': 2.00,
        'cached_input': 0.50,
        # xAI does not publish a separate cache-WRITE rate on this door;
        # a cache-write token here is priced at the plain input rate
        # (see estimate_usd) rather than assumed free.
        'cache_write': None,
        'output': 6.00,
        'source': 'https://docs.x.ai/developers/pricing',
        'as_of': '2026-09-15',
        # NOTE: xAI bills 2x on every token once a request's prompt
        # passes ~200k tokens. We don't know per-request prompt size at
        # rollup time (only aggregated input_tokens across many calls),
        # so this estimate always assumes the short-context rate above
        # and will under-count spend on any long-context call. Labelled
        # as an estimate for exactly this reason.
    },
    # Other Grok ids llm_client.KNOWN_GROK_MODELS allows (short-context
    # rate; every one doubles at >=200k prompt tokens, same caveat as
    # grok-4.6 above).
    'grok-4.7': {
        'provider': 'xai', 'input': 2.00, 'cached_input': 0.50,
        'cache_write': None, 'output': 6.00,
        'source': 'https://docs.x.ai/developers/models', 'as_of': '2026-12-01',
    },
    'grok-4.5': {
        'provider': 'xai', 'input': 2.00, 'cached_input': 0.30,
        'cache_write': None, 'output': 6.00,
        'source': 'https://docs.x.ai/developers/models', 'as_of': '2026-12-01',
    },
    'grok-4.3': {
        'provider': 'xai', 'input': 1.25, 'cached_input': 0.20,
        'cache_write': None, 'output': 2.50,
        'source': 'https://docs.x.ai/developers/models', 'as_of': '2026-12-01',
    },
    'grok-4.20-0309-reasoning': {
        'provider': 'xai', 'input': 1.25, 'cached_input': 0.20,
        'cache_write': None, 'output': 2.50,
        'source': 'https://docs.x.ai/developers/models', 'as_of': '2026-12-01',
    },
    'grok-4.20-0309-non-reasoning': {
        'provider': 'xai', 'input': 1.25, 'cached_input': 0.20,
        'cache_write': None, 'output': 2.50,
        'source': 'https://docs.x.ai/developers/models', 'as_of': '2026-12-01',
    },
    'gpt-5.6-sol': {
        'provider': 'openai',
        # Standard rate. The promotional $4 / $0.40 / $20 ended 2026-11-30
        # (OpenAI notice); cache_write carried over, not re-verified.
        'input': 5.00,
        'cached_input': 0.50,
        'cache_write': 5.00,
        'output': 30.00,
        'source': 'https://developers.openai.com/api/docs/pricing',
        'as_of': '2026-12-01 (standard rate; promo ended 2026-11-30)',
    },
    'gpt-6.2-sol': {
        'provider': 'openai',
        'input': 2.00,
        'cached_input': 0.10,
        'cache_write': 2.50,
        'output': 10.00,
        'source': 'https://developers.openai.com/api/docs/models/gpt-6.2-sol',
        'as_of': '2026-12-01',
    },
    'gpt-6.1-terra': {
        'provider': 'openai',
        'input': 1.00,
        'cached_input': 0.05,
        'cache_write': None,
        'output': 5.00,
        'source': 'https://developers.openai.com/api/docs/pricing',
        'as_of': '2026-12-01',
    },
    'gpt-6-luna': {
        'provider': 'openai',
        'input': 0.10,
        'cached_input': 0.01,
        'cache_write': None,
        'output': 0.50,
        'source': 'https://developers.openai.com/api/docs/pricing',
        'as_of': '2026-12-01',
    },
    'gpt-5.6-terra': {
        'provider': 'openai',
        'input': 2.00,
        'cached_input': 0.20,
        'cache_write': 2.50,
        'output': 12.00,
        'source': 'https://developers.openai.com/api/docs/pricing',
        'as_of': '2026-09-15',
    },
    'gpt-5.6-luna': {
        'provider': 'openai',
        'input': 0.20,
        'cached_input': 0.02,
        'cache_write': 0.25,
        'output': 1.20,
        'source': 'https://developers.openai.com/api/docs/pricing',
        'as_of': '2026-09-15',
    },
    'claude-opus-4-7': {
        'provider': 'anthropic',
        'input': 15.0,
        'cached_input': 1.50,
        'cache_write': 18.75,
        'output': 75.0,
        'source': 'https://www.anthropic.com/pricing',
        'as_of': 'carried over from the admin table',
    },
    'claude-opus-4-7[1m]': {
        'provider': 'anthropic',
        'input': 15.0,
        'cached_input': 1.50,
        'cache_write': 18.75,
        'output': 75.0,
        'source': 'https://www.anthropic.com/pricing',
        'as_of': 'carried over from the admin table',
    },
    'claude-sonnet-4-6': {
        'provider': 'anthropic',
        'input': 3.0,
        'cached_input': 0.30,
        'cache_write': 3.75,
        'output': 15.0,
        'source': 'https://www.anthropic.com/pricing',
        'as_of': 'carried over from the admin table',
    },
    'claude-haiku-4-5-20251001': {
        'provider': 'anthropic',
        'input': 1.0,
        'cached_input': 0.10,
        'cache_write': 1.25,
        'output': 5.0,
        'source': 'https://www.anthropic.com/pricing',
        'as_of': 'carried over from the admin table',
    },
    'claude-haiku-4-5': {
        'provider': 'anthropic',
        'input': 1.0,
        'cached_input': 0.10,
        'cache_write': 1.25,
        'output': 5.0,
        'source': 'https://www.anthropic.com/pricing',
        'as_of': 'carried over from the admin table',
    },
}


def price_for(model) -> Optional[dict]:
    """The LIST_PRICES entry for `model`, case-insensitive, or None if we
    have no price on file. Also tries a prefix match so a dated snapshot
    name (e.g. 'claude-sonnet-4-6-20260101') resolves to its base model."""
    name = (model or '').strip().lower()
    if not name:
        return None
    if name in LIST_PRICES:
        return LIST_PRICES[name]
    for key in sorted(LIST_PRICES, key=len, reverse=True):
        if name.startswith(key + '-'):
            return LIST_PRICES[key]
    return None


def estimate_usd(model, input_tokens, output_tokens, cache_read_tokens=0,
                  cache_write_tokens=0, reasoning_tokens=0) -> Optional[float]:
    """List-price estimate in USD, or None when we have no price for
    `model` (never 0 — see module docstring).

    Anthropic reports cache_read/cache_write tokens SEPARATELY from
    input_tokens (input_tokens is already just the uncached portion), so
    for provider 'anthropic' those cache tokens are priced ON TOP of the
    full input_tokens count. Every other provider we've seen (xAI,
    OpenAI) reports cache tokens AS PART OF input_tokens, so those get
    subtracted out first and priced at the (usually cheaper) cache rate
    instead of double-counting them at the full input rate.

    Reasoning tokens are not priced separately: xAI and OpenAI both bill
    them as output tokens and already fold them into output_tokens, so
    adding them again here would double-count. (Assumption, not
    independently verified for xAI this session — see the grok-4.6 entry
    above.) reasoning_tokens is accepted for symmetry with usage_fields()
    and to let a future per-provider carve-out use it, but is currently
    unused in the math."""
    price = price_for(model)
    if not price:
        return None

    input_tokens = int(input_tokens or 0)
    output_tokens = int(output_tokens or 0)
    cache_read_tokens = int(cache_read_tokens or 0)
    cache_write_tokens = int(cache_write_tokens or 0)

    cache_tokens_inside_input = price.get('provider') != 'anthropic'
    if cache_tokens_inside_input:
        uncached_input = max(
            input_tokens - cache_read_tokens - cache_write_tokens, 0)
    else:
        uncached_input = input_tokens

    in_price = price.get('input') or 0.0
    cached_price = price.get('cached_input')
    write_price = price.get('cache_write')
    out_price = price.get('output') or 0.0

    total = (uncached_input / 1_000_000.0) * in_price
    if cache_read_tokens:
        rate = cached_price if cached_price is not None else in_price
        total += (cache_read_tokens / 1_000_000.0) * rate
    if cache_write_tokens:
        rate = write_price if write_price is not None else in_price
        total += (cache_write_tokens / 1_000_000.0) * rate
    total += (output_tokens / 1_000_000.0) * out_price
    return total


def cost_breakdown(row) -> dict:
    """Full accounting for one spend-rollup row: how many calls are
    billed (real provider-reported cost), how many are priced by
    list-price estimate, and how many carry NO cost signal at all.

    THE RULE THIS FUNCTION EXISTS TO ENFORCE: a call with no usage and
    no billed cost is UNKNOWN, never a measured $0 (see the module
    docstring) — a failed/timed-out call reports zero tokens because it
    never got a response, not because the response was free, and some
    vendors bill partial/failed generations anyway.

    row is a dict with at least calls, billed_calls, billed_usd, model,
    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
    reasoning_tokens. get_claude_spend_rollup()/get_claude_spend_daily()
    also provide `unknown_calls` and the `unbilled_*` token columns,
    computed in SQL from the per-call rows and AUTHORITATIVE when
    present. When they're absent (a hand-built row, or one from before
    those columns shipped) this derives an approximation:
      - all token fields zero AND some calls unbilled -> every unbilled
        call is unknown (the "no usage, no bill" signature — a real
        reply always has output tokens, so measured-zero isn't possible)
      - otherwise -> approximate unknown_calls from failed_calls, since
        a failure is the only other reason a call would carry no cost
        signal, clipped to the unbilled call count.

    Returns:
      usd            billed_usd + estimate_usd, or None if nothing on
                     this row could be priced at all.
      basis          'billed' | 'billed-partial' | 'estimate' | 'unknown'
      billed_usd     the row's real billed dollars (0.0 if none)
      estimate_usd   list-price estimate for the unbilled calls this
                     function could still price (0.0 if none)
      unknown_calls  calls with no billed cost and no priceable usage
      priced_calls   calls this function put a real number on
      incomplete     unknown_calls > 0 — the usd above is a floor, not
                     the row's real total.
    """
    calls = int(row.get('calls') or 0)
    billed_calls = int(row.get('billed_calls') or 0)
    if billed_calls > calls:
        billed_calls = calls
    billed_usd_raw = row.get('billed_usd')

    raw_unknown = row.get('unknown_calls')
    if raw_unknown is not None:
        unknown_calls = int(raw_unknown)
    else:
        total_tokens = (int(row.get('input_tokens') or 0) +
                         int(row.get('output_tokens') or 0) +
                         int(row.get('cache_read_tokens') or 0) +
                         int(row.get('cache_write_tokens') or 0) +
                         int(row.get('reasoning_tokens') or 0))
        if total_tokens == 0 and billed_calls < calls:
            unknown_calls = calls - billed_calls
        else:
            unknown_calls = max(0, int(row.get('failed_calls') or 0))
    unknown_calls = max(0, min(unknown_calls, max(calls - billed_calls, 0)))

    measured_unbilled = max(calls - billed_calls - unknown_calls, 0)

    unbilled_keys = ('unbilled_input_tokens', 'unbilled_output_tokens',
                      'unbilled_cache_read_tokens',
                      'unbilled_cache_write_tokens',
                      'unbilled_reasoning_tokens')
    if any(k in row for k in unbilled_keys):
        unbilled_input = int(row.get('unbilled_input_tokens') or 0)
        unbilled_output = int(row.get('unbilled_output_tokens') or 0)
        unbilled_cache_read = int(row.get('unbilled_cache_read_tokens') or 0)
        unbilled_cache_write = int(row.get('unbilled_cache_write_tokens') or 0)
        unbilled_reasoning = int(row.get('unbilled_reasoning_tokens') or 0)
    elif billed_calls == 0:
        unbilled_input = int(row.get('input_tokens') or 0)
        unbilled_output = int(row.get('output_tokens') or 0)
        unbilled_cache_read = int(row.get('cache_read_tokens') or 0)
        unbilled_cache_write = int(row.get('cache_write_tokens') or 0)
        unbilled_reasoning = int(row.get('reasoning_tokens') or 0)
    elif measured_unbilled > 0:
        # Some calls billed, some not, and no per-call token split to
        # tell which tokens belong to the unbilled calls — rather than
        # guess (risking double- or under-counting), those calls join
        # unknown instead.
        unknown_calls += measured_unbilled
        measured_unbilled = 0
        unbilled_input = unbilled_output = 0
        unbilled_cache_read = unbilled_cache_write = unbilled_reasoning = 0
    else:
        unbilled_input = unbilled_output = 0
        unbilled_cache_read = unbilled_cache_write = unbilled_reasoning = 0

    billed_part = (float(billed_usd_raw)
                   if billed_calls > 0 and billed_usd_raw is not None else 0.0)

    estimate_part = None
    if measured_unbilled > 0:
        estimate_part = estimate_usd(
            row.get('model'), unbilled_input, unbilled_output,
            unbilled_cache_read, unbilled_cache_write, unbilled_reasoning)
        if estimate_part is None:
            # No list price for this model — those calls are unknown too.
            unknown_calls += measured_unbilled
            measured_unbilled = 0

    priced_calls = billed_calls + (measured_unbilled if estimate_part is not None else 0)
    usd = (billed_part + (estimate_part or 0.0)) if priced_calls > 0 else None

    if calls > 0 and billed_calls == calls:
        basis = 'billed'
    elif billed_calls > 0:
        basis = 'billed-partial'
    elif priced_calls > 0:
        basis = 'estimate'
    else:
        basis = 'unknown'

    return {
        'usd': usd,
        'basis': basis,
        'billed_usd': billed_part,
        'estimate_usd': estimate_part or 0.0,
        'unknown_calls': unknown_calls,
        'priced_calls': priced_calls,
        'incomplete': unknown_calls > 0,
    }


def cost_basis(row) -> tuple:
    """(usd_or_None, basis) — thin wrapper over cost_breakdown() kept so
    existing callers don't need to change. See cost_breakdown() for the
    full accounting (billed vs estimated vs unknown calls, and how
    'billed-partial' differs from a plain estimate). The one rule that
    matters here: a call with no usage and no bill is unknown, never
    $0 — see the module docstring."""
    breakdown = cost_breakdown(row)
    return breakdown['usd'], breakdown['basis']


# ---------------------------------------------------------------------------
# Caller -> cost-category bucketing
# ---------------------------------------------------------------------------

# Order matters: the first bucket whose needle appears in the (lowercased)
# caller string wins. See classify_caller.
_EXPERIMENT_NEEDLES = ('bench', 'shadow', 'sim', 'grader', 'rehearsal',
                        'policy_gate', 'compare', 'audit', 'demo',
                        'spotcheck', 'qa')
_FIRST_LETTER_NEEDLES = ('may1', 'first', 'deep_scan', 'initial',
                          'lookback', 'opening')
_CHECKER_NEEDLES = ('check', 'review', 'judge', 'critic')
_IMAGE_NEEDLES = ('ocr', 'image', 'pdf', 'invite_card', 'upload')
_LETTER_NEEDLES = ('oneshot', 'parser', 'scanner', 'digest', 'brief',
                    'hero', 'subject', 'sms')


def classify_caller(caller) -> str:
    """Bucket a free-form caller string into a cost category for the
    spend report: 'experiment' | 'first_letter' | 'checker' | 'image' |
    'letter' | 'internal'. Substring match, in the precedence order
    above — e.g. 'digest_policy_gate.check' is 'experiment' (policy_gate)
    even though it also contains 'check', and 'oneshot_digest.call_failed'
    is 'letter' (contains 'oneshot')."""
    name = (caller or '').strip().lower()
    if not name:
        return 'internal'
    if any(n in name for n in _EXPERIMENT_NEEDLES):
        return 'experiment'
    if any(n in name for n in _FIRST_LETTER_NEEDLES):
        return 'first_letter'
    if any(n in name for n in _CHECKER_NEEDLES):
        return 'checker'
    if any(n in name for n in _IMAGE_NEEDLES):
        return 'image'
    if any(n in name for n in _LETTER_NEEDLES):
        return 'letter'
    return 'internal'


