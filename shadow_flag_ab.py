"""SHADOW FLAG A/B — prove a switch is safe on real mail before a
customer ever sees it.

Founder, 2026-08-27: "we shouldn't wait until customer facing emails to
test what we shipped tonight... customers shouldn't be testing ground."

She is right, and the current shape does not honour that. Every one of
these switches is born OFF and byte-identical, which protects the letter
while the switch is off — and tells us nothing about what happens when
it is on. The only evidence we have ever gathered for the ON state came
from letters that had already been delivered.

This closes that. It takes a briefing that was ALREADY written for a
real family, and runs the pre-send checker over it TWICE: once with the
new switches off (exactly today's behaviour) and once with them on. Then
it diffs what the checker DID to the rows.

That is the whole risk surface for this rollout. The switches do not
change what the writer writes — they change what the checker is shown
and what it is allowed to do about it. So one brief and two cheap checks
answer the real question, at half the cost of writing the letter twice,
and with the writer held identical so any difference is attributable to
the switch and nothing else.

THE NUMBER THAT MATTERS is `newly_acted`: rows the new configuration
would hide, relabel or un-date that today's configuration would leave
alone. Those are the rows a parent could lose. `no_longer_acted` is the
opposite and is usually the POINT of the change (quote-verify exists to
stop unproven actions), so it is reported separately and never summed
into a single "changes" figure that hides which direction we moved.

SENDS NOTHING. PERSISTS NOTHING. It does not write to the customer's
rows, does not email the customer, does not email the founder. It
returns a result for a human or a job to read.
"""

from __future__ import annotations

import os

# The switches under test, in flip order. Off = today's behaviour.
AB_FLAGS = ('CHECK_ROW_EVIDENCE', 'CHECK_QUOTE_VERIFY',
            'CHECK_UNCERTAIN_CLASS')

# Actions that change what a parent sees. 'report' and 'demote' are not
# here: report changes nothing, and demote only moves a row out of the
# headline while leaving it in the letter.
ACTING = ('hide', 'fold', 'relabel', 'undate')


class _ForcedFlags:
    """Set exactly these flags for the duration, then put the
    environment back the way it was — including keys that were unset."""

    def __init__(self, values):
        self._values = values
        self._prior = {}

    def __enter__(self):
        for key, val in self._values.items():
            self._prior[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        return self

    def __exit__(self, *exc):
        for key, prior in self._prior.items():
            if prior is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prior
        return False


def _row_key(flag):
    """Identify the row a finding points at. Falls back to the title when
    the checker gave no index — a title-keyed comparison is looser but
    still tells us the two runs disagreed about that row."""
    kind = (flag.get('kind') or '').strip().lower()
    idx = flag.get('idx')
    if isinstance(idx, int):
        return (kind, idx)
    return (kind, (flag.get('title') or '').strip().lower())


def _acting_map(flags):
    """row -> action, for actions that change what a parent sees."""
    out = {}
    for flag in (flags or []):
        if not isinstance(flag, dict):
            continue
        action = (flag.get('action') or '').strip().lower()
        if action in ACTING:
            out[_row_key(flag)] = flag
    return out


def diff_findings(off_flags, on_flags):
    """What the switch actually changed, split by DIRECTION.

    Never collapses into one 'changes' number: losing a row and stopping
    an unproven action are opposite outcomes and must not cancel out.
    """
    off = _acting_map(off_flags)
    on = _acting_map(on_flags)

    newly_acted, no_longer_acted, changed_action = [], [], []
    for key, flag in on.items():
        if key not in off:
            newly_acted.append({
                'row': key, 'title': flag.get('title'),
                'action': flag.get('action'), 'cls': flag.get('cls'),
                'reason': flag.get('reason'),
            })
        elif (off[key].get('action') != flag.get('action')):
            changed_action.append({
                'row': key, 'title': flag.get('title'),
                'from': off[key].get('action'), 'to': flag.get('action'),
            })
    for key, flag in off.items():
        if key not in on:
            no_longer_acted.append({
                'row': key, 'title': flag.get('title'),
                'action': flag.get('action'), 'cls': flag.get('cls'),
            })

    return {
        'newly_acted': newly_acted,
        'no_longer_acted': no_longer_acted,
        'changed_action': changed_action,
        'acted_off': len(off),
        'acted_on': len(on),
        'risk_count': len(newly_acted),
        'identical': not (newly_acted or no_longer_acted or changed_action),
    }


def run_ab(parsed, children, today_iso, client, model, emails=None,
           user_id=None, flags_on=None, run_check=None):
    """Check the SAME briefing twice — switches off, then on — and diff.

    The writer is not re-run, so any difference is attributable to the
    switches and nothing else. `run_check` is injected for offline tests;
    it defaults to the real one.
    """
    if run_check is None:
        from oneshot_digest import run_check as _rc
        run_check = _rc

    on_names = tuple(flags_on or AB_FLAGS)
    off_env = {name: None for name in AB_FLAGS}
    on_env = {name: ('1' if name in on_names else None) for name in AB_FLAGS}

    def _one(env_values, label):
        with _ForcedFlags(env_values):
            try:
                return list(run_check(
                    parsed, children, today_iso, client, model,
                    user_id=user_id, force_rubric=True,
                    emails=emails) or []), None
            except Exception as e:  # never let a shadow break a caller
                return [], f'{type(e).__name__}: {str(e)[:200]}'

    off_flags, off_err = _one(off_env, 'off')
    on_flags, on_err = _one(on_env, 'on')

    result = diff_findings(off_flags, on_flags)
    result.update({
        'user_id': user_id,
        'flags_on': list(on_names),
        'off_error': off_err,
        'on_error': on_err,
        # A run where either side failed proves nothing. Say so rather
        # than letting an empty finding list read as "no change".
        'conclusive': not (off_err or on_err),
        'sends_nothing': True,
    })
    return result


def summarize(results):
    """Roll several families into the one line a human needs."""
    results = [r for r in (results or []) if isinstance(r, dict)]
    conclusive = [r for r in results if r.get('conclusive')]
    risk = sum(int(r.get('risk_count') or 0) for r in conclusive)
    return {
        'families': len(results),
        'conclusive': len(conclusive),
        'inconclusive': len(results) - len(conclusive),
        'rows_newly_acted': risk,
        'rows_no_longer_acted': sum(
            len(r.get('no_longer_acted') or []) for r in conclusive),
        'rows_changed_action': sum(
            len(r.get('changed_action') or []) for r in conclusive),
        'identical_families': sum(
            1 for r in conclusive if r.get('identical')),
        # The gate: a switch is safe to flip when nothing a parent can
        # see would newly disappear. Inconclusive runs do NOT pass.
        'safe_to_flip': bool(conclusive) and risk == 0
        and len(conclusive) == len(results),
    }
