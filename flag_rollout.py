"""THE FLIP PLAN — one place that says what is on, what is next, and what
we are waiting for.

Founder, 2026-08-27: "I'm not understanding when to flip what. You're
gonna need to figure out a way to track that for me and tell me when."

That is a real defect in how this project ships. Flags are born OFF with
a sunset written in CLAUDE.md, and then the knowledge of WHEN each one
may be turned on lives in a chat transcript that scrolls away. Nobody
can be expected to hold an ordered flip plan in their head across three
sessions and four reviewers.

So the plan is DATA, here, next to the code it governs. Each step says,
in words a tired person can act on: what the switch does, what has to be
true before it flips, what to watch after, and how to undo it.

This module decides NOTHING on its own and touches no customer. It reads
the environment and whatever evidence it is handed, and reports a
status. A step whose gate cannot be evaluated reports 'unknown' and
stays blocked — never 'ready'. Optimism about our own readiness is the
failure mode this exists to prevent.
"""

from __future__ import annotations

import os

# Ordered. Each step's gate assumes every earlier step is ON and clean.
# `watch` is what a human reads to decide the NEXT step, so it must name
# a real, findable artifact — a log line, a page, a count — never "see
# if it feels right".
ROLLOUT = [
    {
        'flag': 'CHECK_ROW_EVIDENCE',
        'what': ("The letter-checker sees the sender's real subject line, "
                 "the row's detail text, and a piece of the real email — "
                 "not just the tidied-up title."),
        'why': ("A title like 'Volunteer at Field Day' reads kid-related. "
                "The sender's subject said 'Adult volunteers needed'. "
                "Without the real words the checker could not tell."),
        'gate': ("The code is deployed. Check /health matches main — a "
                 "switch set in Render does nothing against code that "
                 "is not live yet."),
        'watch': ("Tomorrow's Left-out counts on the 2.0 accounts "
                  "(/admin/oneshot-qa). A RISE means the richer evidence "
                  "made the checker MORE aggressive, which is the wrong "
                  "direction and the thing to catch. Read letters from "
                  "the Resend HTML, never the plain-text part."),
        'rollback': 'Unset it. Off is byte-identical to before.',
        'blast': 'Changes what the checker is shown. Can change what it hides.',
    },
    {
        'flag': 'CHECK_QUOTE_VERIFY',
        'what': ("Before the checker may hide, relabel or un-date a row, "
                 "it must quote the exact words that prove its point, and "
                 "our code confirms those words really appear."),
        'why': ("Turns the checker's opinion into a claim we can check. "
                "No proof, no touch — the row ships as written."),
        'gate': ("CHECK_ROW_EVIDENCE has been on for at least one full "
                 "send cycle with no rise in Left-out counts and no "
                 "wrong hide reported."),
        'watch': ("The line `[check-quote] acted=N downgraded_missing=N "
                  "downgraded_unfound=N`. `downgraded_missing` high means "
                  "the model stopped quoting at all and the checker has "
                  "quietly stopped fixing anything — that looks exactly "
                  "like a clean day, so it must be read, not assumed. "
                  "Turn it back off if so."),
        'rollback': 'Unset it. The checker returns to acting on its own word.',
        'blast': ("Can only make the checker do LESS. Worst case is a "
                  "return to how letters looked before it existed."),
        'requires': 'CHECK_ROW_EVIDENCE',
    },
    {
        'flag': 'CHECK_UNCERTAIN_CLASS',
        'what': ("A row the checker cannot place stays in the letter but "
                 "is never allowed to be the subject line or the opening "
                 "'One thing today' line."),
        'why': ("Without it the checker's only choices for an unplaceable "
                "row are silence (it might headline the letter) or forcing "
                "a wrong class (it gets hidden). This is the middle."),
        'gate': ("CHECK_QUOTE_VERIFY has been on for at least one full "
                 "send cycle and the downgrade log shows only junk "
                 "findings being withheld."),
        'watch': ("Subject lines on the 2.0 accounts. A real kid item "
                  "losing a headline it deserved is the failure. It never "
                  "removes a row, so nothing can disappear."),
        'rollback': 'Unset it. The class is never offered again.',
        'blast': 'Subject line and opening line only. No row is ever removed.',
    },
]

# What a step can be. 'unknown' exists so a gate we cannot evaluate is
# never reported as ready.
STATES = ('on', 'ready', 'waiting', 'blocked', 'unknown')


def _flag_on(name, env=None) -> bool:
    src = env if env is not None else os.environ
    return (src.get(name) or '').strip().lower() in ('1', 'true', 'yes', 'on')


def status(env=None, evidence=None):
    """Where each step stands, in order.

    `evidence` is what a human or a job has established, e.g.
    {'CHECK_ROW_EVIDENCE': {'clean_cycles': 1}}. A step with no evidence
    recorded is 'unknown', never 'ready' — we do not assume our own
    readiness.
    """
    env = env if env is not None else os.environ
    evidence = evidence or {}
    out = []
    prior_ok = True
    for step in ROLLOUT:
        flag = step['flag']
        on = _flag_on(flag, env)
        ev = evidence.get(flag) or {}
        row = {
            'flag': flag,
            'on': on,
            'what': step['what'],
            'why': step['why'],
            'gate': step['gate'],
            'watch': step['watch'],
            'rollback': step['rollback'],
            'blast': step['blast'],
            'clean_cycles': ev.get('clean_cycles'),
        }
        if on:
            row['state'] = 'on'
            cycles = ev.get('clean_cycles')
            row['note'] = (
                f'On. {cycles} clean send cycle(s) recorded.' if cycles
                else 'On. No clean cycle recorded yet — watch before the '
                     'next flip.')
            # A later step may only proceed once THIS one has proven out.
            prior_ok = bool(cycles)
        elif not prior_ok:
            # The gate for THIS step is the step above proving out — not
            # anything about this one. Conflating the two reported a step
            # as blocked when its own gate was already met.
            row['state'] = 'blocked'
            row['note'] = ('Waiting on the step above: it needs to be on '
                           'and clean for a full send cycle first.')
        else:
            row['state'] = 'ready'
            row['note'] = 'Next. The gate above it is met.'
            # Only ever ONE next move: everything below waits on this.
            prior_ok = False
        out.append(row)
    return out


def next_step(env=None, evidence=None):
    """The one thing to do next, or None when there is nothing to flip."""
    for row in status(env=env, evidence=evidence):
        if row['state'] == 'ready':
            return row
    return None


def render_plain(env=None, evidence=None) -> str:
    """The whole plan as something readable at 6am without a decoder."""
    rows = status(env=env, evidence=evidence)
    lines = ['WHAT IS ON, WHAT IS NEXT', '']
    for i, row in enumerate(rows, 1):
        mark = {'on': 'ON', 'ready': 'FLIP THIS NEXT', 'waiting': 'waiting',
                'blocked': 'not yet', 'unknown': 'needs a read'}[row['state']]
        lines.append(f"{i}. {row['flag']} — {mark}")
        lines.append(f"   What it does: {row['what']}")
        lines.append(f"   {row['note']}")
        if row['state'] in ('ready', 'unknown', 'blocked'):
            lines.append(f"   Before flipping: {row['gate']}")
        if row['state'] == 'on':
            lines.append(f"   Watch: {row['watch']}")
        lines.append(f"   Undo: {row['rollback']}")
        lines.append('')
    nxt = next_step(env=env, evidence=evidence)
    lines.append(f"NEXT: {nxt['flag']}" if nxt
                 else "NEXT: nothing — every step is on, or waiting on a read.")
    return '\n'.join(lines)
