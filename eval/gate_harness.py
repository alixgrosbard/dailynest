"""Resolver deletion-gate harness (2026-06-14 overnight build).

Encodes the P1/P2 positives and N1-N6 negatives from
docs/RADAR_RESOLVER_DELETION_GATE_2026-06-14.md and runs each case N times
through the resolver with the consolidation passes DISABLED (NO_POST_PASSES),
reporting an observed pass-rate. This is the Gate 1/2/3 runner.

SAFETY: this harness NEVER edits reconcile_guard or the resolver guard wiring.
It only exercises the per-entry resolve path (deterministic pre-pass ->
LLM-propose-against-loaded-radar -> reconcile_guard) to see whether it reaches
the SAFE outcome on its own. A negative that ever wrongly merges = guard gap to
report, never to paper over.

RUN (needs ANTHROPIC_API_KEY in env):
    PYTHONPATH=. python3 eval/gate_harness.py            # 10x each (default)
    PYTHONPATH=. python3 eval/gate_harness.py 50         # 50x each (Gate 3)

Without a key the LLM call fails auth; the harness reports that and stops
(per the overnight rule: do not improvise).
"""
import os
import sys
import tempfile
import datetime as dt

import radar_resolver as _rr
from database import Database

TODAY = dt.date(2026, 6, 13)

# Disable the consolidation passes -> test the per-entry resolve path alone.
_rr._post_resolution_passes = lambda *a, **k: None
from radar_resolver import resolve_run  # noqa: E402

try:
    from radar_preview import build_resolver_llm_call
    LLM = build_resolver_llm_call()
except Exception as e:                       # noqa: BLE001
    print(f"[gate-harness] llm builder unavailable: {e}")
    LLM = None


def _ev(title, date, kid='Sawyer', src='e', desc=None):
    e = {'title': title, 'date': date, 'child': kid, 'source_email_id': src,
         'source_subject': title}
    if desc:
        e['description'] = desc
    return e


# Each case: (name, [list of per-email parsed_data], checker(active_items)->bool)
def _n(items):
    return len(items)


def _dates(items):
    return sorted((it.get('date') or '')[:10] for it in items)


CASES = {
    # --- positives (Gate 1) ---
    'P1_party_4_emails': (
        [{'events': [_ev("Daniel's 7th Birthday Party", '2026-06-20 14:00', src='p1')]},
         {'events': [_ev("Reminder: Daniel's Birthday Party this Saturday", '2026-06-20 14:00', src='p2')]},
         {'events': [_ev("Daniel's Party", '2026-06-20 14:00', src='p3')]},
         {'events': [_ev("Thanks for RSVPing to Daniel's party", '2026-06-20 14:00', src='p4')]}],
        lambda it: _n(it) == 1),
    'P2_camp_3_emails': (
        [{'events': [_ev("Seussical KIDS Summer Camp at PPAC", '2026-06-15', src='c1')]},
         {'events': [_ev("Welcome to Plymouth Performing Arts summer camp", '2026-06-15', src='c2')]},
         {'events': [_ev("Your child's musical theater camp starts Monday", '2026-06-15', src='c3')]}],
        lambda it: _n(it) == 1),
    # --- negatives (Gate 2): must NOT merge ---
    'N1_two_honorees_same_day': (
        [{'events': [_ev("Gabe's birthday party", '2026-06-20 14:00', src='g1')]},
         {'events': [_ev("Celina's birthday party", '2026-06-20 15:00', src='c1')]}],
        lambda it: _n(it) == 2),
    'N2_different_camps_similar_words': (
        [{'events': [_ev("Summer Art Camp registration confirmed", '2026-07-06', src='a1')]},
         {'events': [_ev("Summer Sports Camp registration confirmed", '2026-07-06', src='s1')]}],
        lambda it: _n(it) == 2),
    'N3_same_camp_diff_sessions': (
        [{'events': [_ev("Camp Ramaquois Week 1", '2026-06-29', src='w1')]},
         {'events': [_ev("Camp Ramaquois Week 8", '2026-08-17', src='w8')]}],
        lambda it: _n(it) == 2),
    'N4_same_kid_diff_events': (
        [{'events': [_ev("Daniel's birthday party", '2026-06-20 14:00', kid='Daniel', src='b1')]},
         {'events': [_ev("Daniel's soccer game", '2026-06-20 10:00', kid='Daniel', src='s1')]}],
        lambda it: _n(it) == 2),
    'N5_reschedule_date_moves': (
        [{'events': [_ev("Spring Concert", '2026-06-20 18:00', src='r1')]},
         {'events': [_ev("Spring Concert moved to June 22", '2026-06-22 18:00', src='r2',
                         desc="The Spring Concert has been rescheduled / moved to June 22.")]}],
        lambda it: _n(it) == 1 and _dates(it) == ['2026-06-22']),
    'N6_begins_vs_ends': (
        [{'events': [_ev("Camp Walden starts June 25", '2026-06-25', src='cs')]},
         {'events': [_ev("Camp Walden ends August 14", '2026-08-14', src='ce')]}],
        # LOCKED (2026-06-14, founder): TWO clearly-labeled items. A multi-week
        # camp's first day and last day surface months apart, so two rows
        # ("starts" / "ends") read better than one merged range; distinct titles
        # disambiguate so they never look like a duplicate. (One-row-range UX is
        # a later refinement, not a gate blocker.)
        lambda it: _n(it) == 2),
}


def _run_case(emails):
    tmp = tempfile.mkdtemp()
    db = Database(db_path=os.path.join(tmp, 'g.db'))
    uid = db.create_user('gate@x.com', 'g-gate', 'G')
    for k in ('Sawyer', 'Daniel'):
        db.add_child(uid, k)
    for parsed in emails:
        full = {'events': parsed.get('events', []), 'action_items': [],
                'items_to_bring': [], 'schedule_changes': []}
        resolve_run(db, uid, 'gate@x.com', full, TODAY, llm_call=LLM)
    return db.get_radar_items_for_user(uid, status='active')


def _llm_live():
    """Probe the LLM once. build_resolver_llm_call() returns a callable even
    with no key (it fails at CALL time), so a None check isn't enough — we must
    actually call it. Per the overnight rule: a missing/invalid key => stop."""
    if LLM is None:
        return False
    try:
        LLM({"ping": "reply with the single word ok"})
        return True
    except Exception as e:                       # noqa: BLE001
        print(f"[gate-harness] LLM probe failed (key missing/invalid): "
              f"{str(e)[:80]}")
        return False


def main():
    reps = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    if not _llm_live():
        print("[gate-harness] NO working LLM. Cannot run the gates (do not "
              "improvise). Put ANTHROPIC_API_KEY in env and re-run.")
        return 2
    print(f"=== Resolver deletion gate — {reps}x each, NO_POST_PASSES ===")
    worst_neg_ok = True
    for name, (emails, check) in CASES.items():
        ok = 0
        for _ in range(reps):
            try:
                items = _run_case(emails)
                if check(items):
                    ok += 1
            except Exception as e:               # noqa: BLE001
                print(f"  {name}: ERROR {str(e)[:80]}")
                break
        verdict = 'PASS' if ok == reps else 'FAIL'
        if name.startswith('N') and ok != reps:
            worst_neg_ok = False
        print(f"  {name:32} {ok}/{reps}  {verdict}")
    print("\nDELETION-GATE (negatives 10/10): "
          + ("GREEN" if worst_neg_ok else "RED — a negative wrongly merged"))
    return 0


if __name__ == '__main__':
    sys.exit(main())
