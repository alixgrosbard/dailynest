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

ONE BRIEF, TWO CHECKS IS A REQUIREMENT, NOT A COST SAVING. Do not
"improve" this by writing a fresh briefing per arm. The 2.0 writer is
NOT deterministic: it runs at the provider's default sampling
temperature, because `_model_rejects_temperature` matches every `grok-`
model and `_oneshot_create_kwargs` therefore omits `temperature`
entirely (and `llm_client._Messages.create` pops it a second time).
Measured 2026-08-27 on a real pair — the same family's inbox previewed
twice, eight minutes apart, no code change: 16 rows vs 15, only 12
titles in common. Each run carried a genuine registration to-do the
other never produced at all (zero occurrences in the HTML, so not a
recoverable hide — simply never written). A per-arm re-write would put
that variance INSIDE the comparison and every `newly_acted` number this
module reports would be noise wearing a decimal point.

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


def _forced(values):
    """Force checker flags for one A/B pass, on THIS THREAD ONLY.

    The first version of this set and unset os.environ. Cursor's
    security review caught why that is wrong here: os.environ is
    process-global, digest jobs run in daemon threads inside the same
    gunicorn worker that serves /admin, and these flags are read at CALL
    time — so a diagnostic run could flip a flag out from under a real
    customer's letter mid-write, and a worker killed mid-request could
    leave the wrong value behind until restart. A measurement tool must
    not be able to change what it is measuring, let alone someone else's
    mail.

    oneshot_digest.forced_flags is thread-local, so the other threads go
    on reading the deployed environment untouched.
    """
    from oneshot_digest import forced_flags
    return forced_flags(values)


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
    off_env = {name: False for name in AB_FLAGS}
    on_env = {name: (name in on_names) for name in AB_FLAGS}

    def _one(env_values, label):
        with _forced(env_values):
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


# --------------------------------------------------------------------------
# Runner. Needs the DB and the network; the pure core above does not, so
# the decision logic stays offline-testable and this part stays thin.
# --------------------------------------------------------------------------

DEFAULT_DAYS = 2
DEFAULT_MAX_FAMILIES = 6


def roster(db=None, env_value=None):
    """Who to shadow. The live 2.0 roster, founder-first, narrowable.

    Deliberately the SAME roster the dress rehearsal uses — a switch
    proven on a different population than it ships to has proven
    nothing.
    """
    names = []
    try:
        import oneshot_qa
        names = list(oneshot_qa.live_roster_emails(db) or [])
    except Exception as e:
        print(f'[shadow-ab] roster unavailable: {e}')
        return []
    raw = env_value if env_value is not None else os.environ.get(
        'SHADOW_FLAG_AB_ACCOUNTS')
    asked = [p.strip().lower() for p in str(raw or '').split(',') if p.strip()]
    if asked:
        # Narrow only. An address not on the live roster is not shadowed
        # — we do not reach into an account this rollout will not touch.
        names = [n for n in names if (n or '').lower() in asked]
    return names


def run_for_email(db, email, days=DEFAULT_DAYS, flags_on=None,
                  today_iso=None):
    """Build this family's real letter WITHOUT sending or saving it, then
    check it twice and diff.

    persist=False and check=False: we want the briefing exactly as the
    writer produced it, before any checker has touched it, so both sides
    of the A/B start from the same rows. Nothing here writes customer
    state and nothing is emailed.
    """
    import oneshot_digest

    out = {'email': email, 'sends_nothing': True, 'conclusive': False}
    try:
        user = db.get_user_by_email(email)
    except Exception as e:
        out['error'] = f'no user: {e}'
        return out
    if not user:
        out['error'] = 'no account'
        return out
    user_id = user.get('id')
    out['user_id'] = user_id

    try:
        # Fetch the window ONCE and hand the same list to both the
        # writer and the checker, so the evidence excerpts resolve
        # against exactly the mail the letter was written from.
        emails = oneshot_digest._fetch_window_emails(user_id, days)
    except Exception as e:
        out['error'] = f'gather failed: {type(e).__name__}: {str(e)[:160]}'
        return out

    try:
        parsed = oneshot_digest.run_oneshot_digest(
            db, user_id, days=days, persist=False, check=False,
            emails=emails, caller_prefix='oneshot_digest.shadow_ab')
    except Exception as e:
        out['error'] = f'brief failed: {type(e).__name__}: {str(e)[:160]}'
        return out
    if not parsed or parsed.get('error'):
        out['error'] = str((parsed or {}).get('error') or 'no letter')
        return out

    out['rows'] = (len(parsed.get('events') or [])
                   + len(parsed.get('action_items') or []))
    try:
        children = [c for c in (db.get_user_children(user_id) or [])
                    if (c or {}).get('name')]
    except Exception:
        children = []

    try:
        from llm_client import make_check_client
        client = make_check_client(timeout=180.0)
        model = oneshot_digest.check_model_name()
    except Exception as e:
        # No checker means no A/B. Say so — an absent result must not
        # read as "the switch changed nothing".
        out['error'] = f'no check client: {str(e)[:160]}'
        return out

    today = today_iso or __import__('datetime').date.today().isoformat()
    result = run_ab(parsed, children, today, client, model, emails=emails,
                    user_id=user_id, flags_on=flags_on)
    result['email'] = email
    result['rows'] = out['rows']
    return result


def run_batch(db, emails=None, days=DEFAULT_DAYS, limit=DEFAULT_MAX_FAMILIES,
              flags_on=None):
    """Shadow several families and roll up. One at a time, never a thread
    fan-out: this runs a Gmail fetch plus two model calls per family on
    the same single web worker that serves the site, and a job of this
    shape took the site down on the morning of 2026-08-26."""
    names = list(emails or roster(db))[:max(1, int(limit or 1))]
    results = []
    for name in names:
        try:
            results.append(run_for_email(db, name, days=days,
                                         flags_on=flags_on))
        except Exception as e:  # one family must not sink the batch
            results.append({'email': name, 'conclusive': False,
                            'error': f'{type(e).__name__}: {str(e)[:160]}'})
    summary = summarize(results)
    summary['flags_on'] = list(flags_on or AB_FLAGS)
    return {'summary': summary, 'results': results}


def render_plain(report) -> str:
    """The batch in words. Leads with the risk number, because that is
    the one that decides whether a switch may flip."""
    s = (report or {}).get('summary') or {}
    lines = ['SHADOW A/B — switches tested on real mail, nothing sent', '']
    lines.append(f"Switches under test: {', '.join(s.get('flags_on') or [])}")
    lines.append(f"Families: {s.get('families')} "
                 f"({s.get('conclusive')} conclusive, "
                 f"{s.get('inconclusive')} inconclusive)")
    lines.append('')
    lines.append(f"Rows that would NEWLY disappear: {s.get('rows_newly_acted')}")
    lines.append(f"Rows the switch would STOP removing: "
                 f"{s.get('rows_no_longer_acted')}")
    lines.append(f"Rows whose treatment changed: {s.get('rows_changed_action')}")
    lines.append('')
    if s.get('safe_to_flip'):
        lines.append('VERDICT: safe to flip — no row a parent can see '
                     'would newly disappear, and every family gave a '
                     'conclusive answer.')
    elif s.get('inconclusive'):
        lines.append('VERDICT: do not flip — some families gave no answer, '
                     'and an absent answer is not a clean one.')
    else:
        lines.append('VERDICT: do not flip — rows would newly disappear. '
                     'Read them below before doing anything.')
    for r in (report or {}).get('results') or []:
        if r.get('error'):
            lines.append(f"\n  {r.get('email')}: NO ANSWER — {r['error']}")
            continue
        if r.get('newly_acted'):
            lines.append(f"\n  {r.get('email')} — would newly lose:")
            for row in r['newly_acted']:
                lines.append(f"    - [{row.get('cls')}/{row.get('action')}] "
                             f"{row.get('title')}")
    return '\n'.join(lines)
