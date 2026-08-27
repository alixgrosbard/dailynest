"""Quality OS — the 2.0 quality team, in one module.

See the miss, fix the class, send, prove it, remember it.
Alix is not in the runtime.

This module is the BRAIN. The hands live next to it:

  - one policy table (class → action). `systemic` does not hold on 2.0.
  - size emergency decision (drop leftovers if we can; else send oversized).
  - leftover DROP in DigestSender leftover-fit.
  - 2.0 never-hold in digest_safety_gate.oneshot_never_holds.
  - /admin/left-out for recorded hides by reason.
  - ledger on existing digest_quality_events (no new table).
  - honest hide counts (admin_manual is not "the system hid junk").

A true Today/Tomorrow whale that still will not fit is send_oversized,
not held_digests. Alix does not tap.

No new env flag. Record is fail-open. Decide is pure.

Proof cases (not one household): leftover catalog bloat, wrong kid,
duplicate, civic/adult, size-over with nothing left to drop, hand
hides counted as machine junk.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

# digest_qa_checks.HARD_FIT_CEILING — imported lazily so this module
# can be tested without booting the renderer.
_CEILING = None

# Machine hide reasons. Anything else (esp. admin_manual) is a human.
MACHINE_HIDE_REASONS = frozenset({
    'oneshot_check',
    'oneshot_leftover_fit',
    'leftover_fit',
    'conserved_catalog_bloat',
    'marketing_sender',
    'family_noise',
    'adult_civic',
    'adult_content',
    'judge_relevance',
    'membership_org',
})

# Closed policy. Same seed as oneshot_digest.CHECK_ACTIONS, plus size.
# `hold` is not a 2.0 action.
POLICY = {
    'wrong_kid': 'relabel',
    'duplicate': 'fold',
    'marketing': 'hide',
    'newsletter_prose': 'hide',
    'adult': 'hide',
    'civic': 'hide',
    'stale': 'hide',
    'date_suspect': 'undate',
    'dismissed_returning': 'hide',
    'conserved_catalog_bloat': 'drop_leftovers',
    'size_over_ceiling': 'send_oversized',
    'calm_lede': 'strip',
    'systemic': 'report',
    'unclassified': 'report',
}

# Named replays. One household is not the product.
# leftover_catalog numbers are Betty Jones 2026-08-18 morning hold 249
# (80,090 bytes, 81 hand hides). Afternoon send was 60,959.
REPLAYS = {
    'leftover_catalog': {
        'raw_bytes': 80090,
        'leftover_n': 81,
        'today_tomorrow_n': 5,
        'expect_action': 'drop_leftovers',
        'expect_class': 'conserved_catalog_bloat',
    },
    'fits': {
        'raw_bytes': 60959,
        'leftover_n': 0,
        'today_tomorrow_n': 5,
        'expect_action': 'send',
        'expect_class': None,
    },
    'today_tomorrow_whale': {
        'raw_bytes': 80090,
        'leftover_n': 0,
        'today_tomorrow_n': 40,
        'expect_action': 'send_oversized',
        'expect_class': 'size_over_ceiling',
    },
}


def hard_fit_ceiling():
    global _CEILING
    if _CEILING is None:
        from digest_qa_checks import HARD_FIT_CEILING
        _CEILING = int(HARD_FIT_CEILING)
    return _CEILING


def action_for(cls):
    """Unknown class → report. Never hide on a vibe."""
    key = (cls or '').strip().lower() or 'unclassified'
    return POLICY.get(key, 'report')


def _item_day(item):
    raw = (item.get('deadline') or item.get('date')
           or item.get('start_time') or '')
    return str(raw)[:10]


def is_undated(item):
    """Empty, 9999 sentinel, or unparseable — leftover homework,
    not a calendar day. Conserve writes 9999-99-99 for no deadline."""
    day = _item_day(item)
    if not day or day.startswith('9999') or len(day) < 10:
        return True
    try:
        datetime.strptime(day, '%Y-%m-%d')
    except ValueError:
        return True
    return False


def is_today_or_tomorrow(item, today_iso):
    if not today_iso or is_undated(item):
        return False
    day = _item_day(item)
    try:
        today = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d').date()
        d = datetime.strptime(day, '%Y-%m-%d').date()
    except ValueError:
        return False
    return d in (today, today + timedelta(days=1))


def is_droppable_leftover(item, kind, today_iso=None):
    """One keep rule for the counter and the peeler. Today/Tomorrow
    stay. Dated Coming Up the model named stays. Conserved leftovers
    and undated to-dos may drop."""
    if not isinstance(item, dict):
        return False
    if today_iso and is_today_or_tomorrow(item, today_iso):
        return False
    if kind == 'action':
        return bool(item.get('_conserved') or is_undated(item))
    return bool(item.get('_conserved'))


def count_droppable_leftovers(parsed, today_iso=None):
    """Count rows the size peeler may drop. Does not drop them."""
    n = 0
    for a in (parsed or {}).get('action_items') or []:
        if is_droppable_leftover(a, 'action', today_iso):
            n += 1
    for e in (parsed or {}).get('events') or []:
        if is_droppable_leftover(e, 'event', today_iso):
            n += 1
    return n


def decide_size_emergency(raw_bytes, leftover_n, today_tomorrow_n=0,
                          ceiling=None):
    """Same-morning size law for Digest 2.0.

    Under ceiling → send.
    Over ceiling + leftovers to drop → drop_leftovers.
    Over ceiling + nothing to drop → send_oversized (never hold).

    leftover_n is the count of conserved-undated / leftover catalog
    rows the peeler can drop. today_tomorrow_n is informational.
    """
    try:
        raw_bytes = int(raw_bytes or 0)
    except (TypeError, ValueError):
        raw_bytes = 0
    try:
        leftover_n = int(leftover_n or 0)
    except (TypeError, ValueError):
        leftover_n = 0
    cap = int(ceiling) if ceiling is not None else hard_fit_ceiling()
    if raw_bytes <= cap:
        return {
            'class': None,
            'action': 'send',
            'outcome': 'applied',
            'raw_bytes': raw_bytes,
            'ceiling': cap,
            'leftover_n': leftover_n,
            'today_tomorrow_n': int(today_tomorrow_n or 0),
            'hold': False,
        }
    if leftover_n > 0:
        return {
            'class': 'conserved_catalog_bloat',
            'action': 'drop_leftovers',
            'outcome': 'applied',
            'raw_bytes': raw_bytes,
            'ceiling': cap,
            'leftover_n': leftover_n,
            'today_tomorrow_n': int(today_tomorrow_n or 0),
            'hold': False,
        }
    return {
        'class': 'size_over_ceiling',
        'action': 'send_oversized',
        'outcome': 'applied',
        'raw_bytes': raw_bytes,
        'ceiling': cap,
        'leftover_n': leftover_n,
        'today_tomorrow_n': int(today_tomorrow_n or 0),
        'hold': False,
    }


def replay(name):
    """Run a named proof case. Must never hold."""
    case = REPLAYS[name]
    decision = decide_size_emergency(
        case['raw_bytes'], case['leftover_n'],
        today_tomorrow_n=case.get('today_tomorrow_n') or 0)
    decision['replay'] = name
    return decision


def summarize_hides(hidden):
    """Split machine vs hand vs unknown. Never call admin_manual 'junk
    the system hid.' Silent drops (model never minted a row) are NOT
    in this dict — callers must say that out loud."""
    events = list((hidden or {}).get('events') or [])
    actions = list((hidden or {}).get('actions') or [])
    by_reason = {}
    machine = 0
    hand = 0
    for item in events + actions:
        if not isinstance(item, dict):
            continue
        reason = (item.get('hidden_reason') or 'unknown').strip() or 'unknown'
        by_reason[reason] = by_reason.get(reason, 0) + 1
        if reason == 'admin_manual':
            hand += 1
        elif reason in MACHINE_HIDE_REASONS:
            machine += 1
        else:
            # Unknown reason: count as machine only if it is not a
            # human scalpel. Conservative: treat unknown as machine
            # so we do not invent a "needs you" from a new check id.
            machine += 1
    return {
        'total': len(events) + len(actions),
        'machine': machine,
        'hand': hand,
        'by_reason': by_reason,
        'silent_drops_unknown': True,
    }


def left_out_report(hidden, days=1, email=''):
    """Admin left-out page payload. Recorded hides only.

    Caller must pass hidden from get_hidden_items_for_user_since(
    include_marketing=True) so marketing_sender is visible. The
    customer footer query excludes that reason — do not wrap it
    blindly. Silent drops (model never minted a row) are not here.
    """
    summary = summarize_hides(hidden)
    items = []
    for kind, key in (('event', 'events'), ('action', 'actions')):
        for row in (hidden or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            items.append({
                'kind': kind,
                'title': (row.get('title') or row.get('task') or '')[:200],
                'child': row.get('child') or '',
                'date': (row.get('date') or row.get('deadline') or '')[:16],
                'hidden_reason': (row.get('hidden_reason') or 'unknown'),
                'source_subject': (row.get('source_subject') or '')[:160],
            })
    return {
        'email': email,
        'days': days,
        'recorded_hides_only': True,
        'silent_drops_unknown': True,
        'includes_marketing': True,
        'footer_excludes_marketing': True,
        'summary': summary,
        'items': items,
        'caveat': (
            'This is recorded hides only. An item the 2.0 briefing never '
            'mentioned may have no row. The customer footer excludes '
            'marketing_sender; this page includes it so admin_manual and '
            'oneshot_check can be split from marketing.'
        ),
    }


def hid_scoreboard_line(name_to_summary):
    """Plain-English hide line. Empty if nothing to say."""
    machine_bits = []
    hand_bits = []
    machine_total = 0
    hand_total = 0
    for name, summary in name_to_summary:
        machine = int((summary or {}).get('machine') or 0)
        hand = int((summary or {}).get('hand') or 0)
        machine_total += machine
        hand_total += hand
        if machine:
            machine_bits.append(f'{name} {machine}')
        if hand:
            hand_bits.append(f'{name} {hand}')
    lines = []
    if machine_total:
        bits = ', '.join(machine_bits)
        lines.append(
            f'Hid {machine_total} row'
            f"{'' if machine_total == 1 else 's'} on its own"
            f' ({bits}). You do not need to look at those.'
        )
    if hand_total:
        bits = ', '.join(hand_bits)
        lines.append(
            f'{hand_total} row'
            f"{'' if hand_total == 1 else 's'} were hidden by hand"
            f' ({bits}). That should have been automatic.'
        )
    return lines


def record(db, user_id, user_email, cls, action, outcome, extra=None):
    """Append one Finding onto digest_quality_events. Fail-open.

    kind is auto_fixed when we acted, flagged when we only reported.
    detail is JSON so Slice C can read class/action/outcome without
    a schema migration.
    """
    if db is None or not hasattr(db, 'log_quality_event'):
        return False
    payload = {
        'class': cls,
        'action': action,
        'outcome': outcome,
        'surface': 'digest',
    }
    if extra:
        payload.update(extra)
    kind = 'auto_fixed' if outcome == 'applied' and action not in (
        'report', 'send', 'send_oversized') else 'flagged'
    if action in ('drop_leftovers', 'hide', 'fold', 'relabel', 'undate',
                  'strip'):
        kind = 'auto_fixed'
    try:
        db.log_quality_event(
            user_id=user_id,
            user_email=user_email,
            kind=kind,
            detail=json.dumps(payload, sort_keys=True),
            severity='info',
        )
        return True
    except Exception as e:
        print(f'[quality-os] record skipped (non-fatal): {e}')
        return False


def record_check_flags(db, user_id, user_email, flags):
    """One ledger row per applied (or report-only) 2.0 check flag."""
    n = 0
    for flag in flags or []:
        if not isinstance(flag, dict):
            continue
        cls = flag.get('cls') or 'unclassified'
        action = flag.get('action') or action_for(cls)
        if flag.get('_resolved'):
            outcome = 'applied'
        elif action == 'report':
            outcome = 'report_only'
        elif action in ('relabel', 'undate', 'hide', 'fold', 'strip',
                        # `demote` marks a row so the subject pickers
                        # skip it. apply_check_actions never stamps
                        # _resolved for it (nothing to resolve — the row
                        # is not hidden), so without it here an APPLIED
                        # demote was booked as `refused`, and the flag's
                        # sunset condition reads this ledger.
                        'demote'):
            outcome = 'applied'
        else:
            outcome = 'refused'
        extra = {'title': (flag.get('title') or '')[:120]}
        if flag.get('quote_downgrade_reason'):
            extra['quote_downgrade_reason'] = flag['quote_downgrade_reason']
        if record(db, user_id, user_email, cls, action, outcome,
                  extra=extra):
            n += 1
    return n


def record_quote_verify_run(db, user_id, user_email, parsed):
    """One ledger row per digest when the quote check actually ruled on
    something: how many acting findings it trusted, how many it withheld,
    and WHY it withheld them.

    The split matters more than the total. A model that simply stops
    emitting `quote` disarms every acting finding and looks exactly like
    a clean day; only `downgraded_no_quote` tells those apart. Fail-open.
    """
    stats = (parsed or {}).get('_check_quote_stats')
    if not isinstance(stats, dict):
        return False
    try:
        acted = int(stats.get('acted') or 0)
        no_quote = int(stats.get('no_quote') or 0)
        not_found = int(stats.get('not_in_evidence') or 0)
    except (TypeError, ValueError):
        return False
    if not (acted or no_quote or not_found):
        return False
    return record(
        db, user_id, user_email, 'quote_verify', 'report', 'measured',
        extra={
            'acted': acted,
            'downgraded': no_quote + not_found,
            'downgraded_no_quote': no_quote,
            'downgraded_not_in_evidence': not_found,
        })


def note_size_emergency(db, user_id, user_email, html_out, parsed,
                        today_iso=None):
    """Count leftovers, decide, record. The peeler in DigestSender
    executes drop_leftovers. Fail-open."""
    try:
        raw_bytes = len((html_out or '').encode('utf-8'))
    except Exception:
        raw_bytes = 0
    leftover_n = count_droppable_leftovers(parsed, today_iso=today_iso)
    decision = decide_size_emergency(raw_bytes, leftover_n)
    try:
        record(db, user_id, user_email, decision.get('class'),
               decision.get('action'), decision.get('outcome'),
               extra={k: decision.get(k) for k in (
                   'raw_bytes', 'ceiling', 'leftover_n',
                   'today_tomorrow_n', 'hold')})
    except Exception as e:
        print(f'[quality-os] size note skipped (non-fatal): {e}')
    return decision
