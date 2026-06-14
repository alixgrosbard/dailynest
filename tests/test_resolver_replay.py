"""Gate 5 — fixture-replay of the LLM proposal (deterministic, no live call).

A recorded proposal is replayed via an injected llm_call so the pipeline
(pre-pass -> propose -> guard -> persist) is testable on the commit gate. The
KEY safety proof: even when the model PROPOSES a merge, reconcile_guard runs and
REFUSES a distinct-honoree merge (the Gabe/Celina P0 class). This is most of why
the deletion-gate negatives are safe, proven without a live model.

Capturing REAL recorded proposals for the canonical cases needs one keyed run
(blocked overnight: no ANTHROPIC_API_KEY); this proves the replay MECHANISM +
the guard-in-the-loop with a hand-authored proposal.
"""
import os
import tempfile
import datetime as dt

from radar_resolver import resolve_run
from database import Database

TODAY = dt.date(2026, 6, 13)


def _replay_attach_c0(conf=0.97):
    """Recorded proposal: always 'attach' the observation to candidate c_0.
    Deterministic; the guard still decides whether the attach is allowed."""
    def _call(compact):
        if not compact.get('candidates'):
            return {'decision': 'new'}
        return {'decision': 'attach', 'candidate': 'c_0', 'confidence': conf}
    return _call


def _db():
    db = Database(db_path=os.path.join(tempfile.mkdtemp(), 'r.db'))
    uid = db.create_user('replay@x.com', 'g-replay', 'R')
    for k in ('Sawyer', 'Gabe', 'Celina'):
        db.add_child(uid, k)
    return db, uid


def _ev(title, date, kid='Sawyer', src='e'):
    return {'events': [{'title': title, 'date': date, 'child': kid,
                        'source_email_id': src, 'source_subject': title}],
            'action_items': [], 'items_to_bring': [], 'schedule_changes': []}


def _run(db, uid, parsed, llm):
    resolve_run(db, uid, 'replay@x.com', parsed, TODAY, llm_call=llm)


def test_replayed_attach_merges_when_guard_allows():
    # Two distinct-title camp updates, same day, no honoree conflict: the
    # replayed 'attach' proposal passes the guard -> one item. Pipeline works.
    db, uid = _db()
    llm = _replay_attach_c0()
    _run(db, uid, _ev("Seussical camp confirmed", '2026-06-15', src='c1'), llm)
    _run(db, uid, _ev("Your musical theater camp starts Monday", '2026-06-15', src='c2'), llm)
    items = db.get_radar_items_for_user(uid, status='active')
    assert len(items) == 1


def test_guard_refuses_replayed_bad_merge_distinct_honorees():
    # The safety proof: the model PROPOSES attach, but two different honorees
    # MUST NOT merge. reconcile_guard.distinctive_conflict refuses it -> 2 items.
    db, uid = _db()
    llm = _replay_attach_c0()
    _run(db, uid, _ev("Gabe's birthday party", '2026-06-20 14:00', kid='Gabe', src='g1'), llm)
    _run(db, uid, _ev("Celina's birthday party", '2026-06-20 14:00', kid='Celina', src='cel1'), llm)
    items = db.get_radar_items_for_user(uid, status='active')
    assert len(items) == 2          # guard blocked the bad LLM proposal
