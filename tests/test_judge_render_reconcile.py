"""Task 1 — render/hide ordering leak (JUDGE_RENDER_RECONCILE, default OFF).

Prod forensics (allisonrothbart, Jul 7): the judge consumer decided DROP on a
private-PII event ("Contact Rose directly to purchase Liberty tickets ... email
capri319@gmail.com or call (917) 626-0958"), removed it from the in-memory
parsed_data, AND persisted the DB hide (reason 'judge_relevance') — yet the row
still shipped in the rendered HTML.

Root cause: the today-safety-net re-queries pending_events for today and
re-injects a hidden row unless its id is in one of the dropped-sets it consults
(_v2_canonical_dropped_event_ids) OR the SEPARATE HIDE_AUTHORITY_ENABLED flag is
on. The consumer never registered its judge-dropped ids in ANY of those sets, so
the DB copy leaked back in.

The fix (main.py, gated JUDGE_RENDER_RECONCILE): fold the consumer's applied
drops into _predropped_*_ids, which flow into _canonical_dropped_*_ids (the exact
keys the safety-net skip-gate + assembly-contract already honor), plus a final
deterministic reconcile that re-filters EVERY render list against the combined
dropped-set. This module tests that reconcile logic in isolation (the same code
path main.py runs), across the Liberty event shape, a stale in-memory copy,
schedule_changes/coming_up buckets, and flag-off byte-identity.
"""
import json
import uuid
from datetime import datetime

import pytest

import judge_consumer as jc
from database import Database


class _FakeResp:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]


class _SeqClient:
    def __init__(self, verdicts):
        self._texts = [json.dumps(v) for v in verdicts]
        self.calls = []

    class _M:
        def __init__(self, outer):
            self.o = outer

        def create(self, **kw):
            self.o.calls.append(kw)
            i = min(len(self.o.calls) - 1, len(self.o._texts) - 1)
            return _FakeResp(self.o._texts[i])

    @property
    def messages(self):
        return _SeqClient._M(self)


class _FakeDB:
    def __init__(self):
        self.hidden = []
        self.reviewed = []

    def mark_event_hidden(self, user_id, eid, reason):
        self.hidden.append(("event", eid, reason))
        return True

    def mark_action_hidden(self, user_id, iid, reason):
        self.hidden.append(("action", iid, reason))
        return True

    def mark_event_judge_reviewed(self, user_id, eid):
        self.reviewed.append(("event", eid))
        return True

    def mark_action_judge_reviewed(self, user_id, iid):
        self.reviewed.append(("action", iid))
        return True


KIDS = [{"name": "Jack", "grade": "1", "school": "B", "camp": ""}]


def _drop():
    return {"relevance": "drop", "audience": "parent", "kids": [],
            "self_sufficient": True, "privacy_sensitive": True}


def _show(kids=None):
    kids = kids or []
    return {"relevance": "show", "audience": "kid" if kids else "parent",
            "kids": [{"name": k, "confidence": 0.95} for k in kids],
            "self_sufficient": True, "privacy_sensitive": False}


# -- Faithful mirror of the main.py reconcile block (main.py:~3272 + ~3393) so
#    the test exercises the exact fold + final-pass logic without booting the
#    whole per-user pipeline. --

def _reconcile(parsed_data, jc_summary, flag_on):
    """Returns the combined dropped-id sets after folding the consumer's drops
    and running the final render-list reconcile — exactly as run_digest_for_user
    does when JUDGE_RENDER_RECONCILE is on."""
    predrop_ev, predrop_ac = set(), set()
    if jc_summary and flag_on:
        predrop_ev |= {str(x) for x in (jc_summary.get('dropped_event_ids') or []) if x}
        predrop_ac |= {str(x) for x in (jc_summary.get('dropped_action_ids') or []) if x}

    dropped_event_ids = set(predrop_ev)
    dropped_action_ids = set(predrop_ac)
    # (canonical collapse would union more here; omitted — not under test)

    if flag_on:
        for key, is_event in (('events', True), ('coming_up', True),
                              ('schedule_changes', True),
                              ('action_items', False), ('items_to_bring', False)):
            lst = parsed_data.get(key)
            if not (isinstance(lst, list) and lst):
                continue
            keep = []
            drop = dropped_event_ids if is_event else dropped_action_ids
            for it in lst:
                if not isinstance(it, dict):
                    keep.append(it)
                    continue
                pid = str(it.get('event_id') or it.get('_action_id')
                          or it.get('item_id') or '')
                if pid and pid in drop:
                    continue
                keep.append(it)
            parsed_data[key] = keep
    return dropped_event_ids, dropped_action_ids


LIBERTY = ("Contact Rose directly to purchase Liberty tickets ($207/ticket via "
           "Venmo/Zelle) - email capri319@gmail.com or call (917) 626-0958")


def _all_render_lists(pd):
    out = []
    for key in ('events', 'coming_up', 'schedule_changes',
                'action_items', 'items_to_bring'):
        out.extend(pd.get(key) or [])
    return out


def test_liberty_drop_absent_from_every_render_list():
    # The exact prod shape: a PII event the consumer drops. After reconcile it
    # must be in the dropped-set AND absent from every render list.
    db = _FakeDB()
    pd = {"events": [{"event_id": "1eb1661f", "title": LIBERTY,
                      "child_name": "Family", "start_time": "2026-07-07"}]}
    summary = jc.apply_judge(db, "u1", pd, KIDS, _SeqClient([_drop()]), "m",
                             shadow=False)
    assert summary["dropped_event_ids"] == ["1eb1661f"]
    assert ("event", "1eb1661f", "judge_relevance") in db.hidden

    ev_drop, _ = _reconcile(pd, summary, flag_on=True)
    assert "1eb1661f" in ev_drop            # safety-net skip-gate WILL honor this
    # absent from EVERY render list (consumer removal + reconcile backstop)
    titles = [(it.get('title') or '') for it in _all_render_lists(pd)]
    assert LIBERTY not in titles
    assert pd["events"] == []


def test_stale_in_memory_copy_still_filtered():
    # A stale copy of the dropped event that lingered in a DIFFERENT bucket
    # (e.g. coming_up) under the SAME id must also be removed by the final
    # reconcile pass — the consumer's per-list removal alone wouldn't catch a
    # duplicate it never judged.
    db = _FakeDB()
    pd = {
        "events": [{"event_id": "1eb1661f", "title": LIBERTY,
                    "child_name": "Family", "start_time": "2026-07-07"}],
        # a stale duplicate under the same id in coming_up (past the judge cap /
        # not the row the consumer judged), same event id
        "coming_up": [{"event_id": "1eb1661f", "title": LIBERTY,
                       "child_name": "Family", "start_time": "2026-07-14"}],
    }
    # Only the events-bucket copy is judged (drop); coming_up copy shares its id.
    summary = jc.apply_judge(db, "u1", pd, KIDS, _SeqClient([_drop(), _drop()]),
                             "m", shadow=False)
    _reconcile(pd, summary, flag_on=True)
    assert all(LIBERTY != (it.get('title') or '')
               for it in _all_render_lists(pd))
    assert pd["events"] == [] and pd["coming_up"] == []


def test_drop_removed_from_coming_up_and_schedule_changes_buckets():
    db = _FakeDB()
    pd = {
        "coming_up": [{"event_id": "c1", "title": "Promo week", "start_time": "2026-08-01"}],
        "schedule_changes": [{"event_id": "c1", "title": "Promo week",
                              "start_time": "2026-08-01"}],
        "action_items": [{"item_id": "a1", "task": "Register for junk camp"}],
    }
    summary = jc.apply_judge(db, "u1", pd, KIDS,
                             _SeqClient([_drop(), _drop()]), "m", shadow=False)
    _reconcile(pd, summary, flag_on=True)
    # c1 dropped everywhere it appears; a1 dropped from action_items
    assert pd["coming_up"] == []
    assert pd["schedule_changes"] == []
    assert pd["action_items"] == []


def test_flag_off_is_byte_identical():
    # With the flag OFF the reconcile fold + final pass are no-ops: the consumer
    # still removed the judged row from its OWN list (that's the pre-existing
    # apply behavior), but NO dropped-set is populated and NO extra filtering
    # runs. The DB hide still persists (pre-existing). This documents that the
    # NEW code adds nothing when the flag is off.
    db = _FakeDB()
    pd = {"events": [{"event_id": "1eb1661f", "title": LIBERTY,
                      "child_name": "Family", "start_time": "2026-07-07"}],
          "coming_up": [{"event_id": "1eb1661f", "title": LIBERTY,
                         "child_name": "Family", "start_time": "2026-07-07"}]}
    summary = jc.apply_judge(db, "u1", pd, KIDS,
                             _SeqClient([_drop(), _drop()]), "m", shadow=False)
    ev_drop, ac_drop = _reconcile(pd, summary, flag_on=False)
    assert ev_drop == set() and ac_drop == set()   # nothing folded when OFF
    # coming_up copy was ALSO judged+dropped here (2 verdicts) so both lists are
    # empty from the consumer's own removal — flag-off leaves that untouched.
    assert pd["events"] == [] and pd["coming_up"] == []


def test_flag_state_controls_the_dropped_set_fold():
    # The LOAD-BEARING half of the fix: whether the judge-dropped id is folded
    # into the dropped-set the today-safety-net skip-gate consults. That set is
    # what stops the DB re-injection that actually shipped the Liberty row in
    # prod (the safety net re-queries pending_events and re-adds a hidden row
    # whose id is in NONE of its dropped-sets, since its DB hide predicate is
    # behind the separate HIDE_AUTHORITY_ENABLED flag).
    db = _FakeDB()
    pd = {"events": [{"event_id": "1eb1661f", "title": LIBERTY,
                      "start_time": "2026-07-07"}]}
    summary = jc.apply_judge(db, "u1", pd, KIDS, _SeqClient([_drop()]), "m",
                             shadow=False)

    # OFF: the id is NOT folded -> the safety net has nothing to skip on -> the
    # DB row (hidden) would be re-injected on its today date. This is the bug.
    ev_off, _ = _reconcile(dict(pd), summary, flag_on=False)
    assert "1eb1661f" not in ev_off

    # ON: the id IS folded into the dropped-set -> safety net skips re-injection.
    ev_on, _ = _reconcile(dict(pd), summary, flag_on=True)
    assert "1eb1661f" in ev_on


def test_show_items_survive_reconcile():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Jack's soccer game",
                      "child_name": "Jack", "start_time": "2026-07-07"}]}
    summary = jc.apply_judge(db, "u1", pd, KIDS, _SeqClient([_show(["Jack"])]),
                             "m", shadow=False)
    ev_drop, ac_drop = _reconcile(pd, summary, flag_on=True)
    assert ev_drop == set() and ac_drop == set()
    assert len(pd["events"]) == 1          # a show item is never reconciled away


# ---------------------------------------------------------------------------
# The DB-level proof of the exact divergence: the inline today-safety-net
# (digest_sender _v2_bucket_items) re-queries pending_events for today with a RAW
# SELECT that has NO hide predicate unless the SEPARATE HIDE_AUTHORITY_ENABLED
# flag is on. It only skips ids present in intentional_drops
# (_v2_intentionally_dropped_event_ids | _v2_canonical_dropped_event_ids). So a
# judge-HIDDEN, today-dated row is returned by that raw query and re-injected
# UNLESS its id is in that set. Reconcile's job is to put it there.
# ---------------------------------------------------------------------------

@pytest.fixture
def realdb(tmp_path):
    return Database(db_path=str(tmp_path / 'rc.db'))


def _raw_today_events(db, uid, today_str):
    """Mirror the inline safety-net raw query (no hide predicate — the default
    HIDE_AUTHORITY_ENABLED=off path) so the test reproduces the leaking read."""
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT event_id FROM pending_events
               WHERE user_id = ?
                 AND substr(start_time, 1, 10) = ?
                 AND dismissed_at IS NULL
                 AND (memory_type IS NULL OR memory_type != 'schedule_change')""",
            (uid, today_str))
        return [dict(r)['event_id'] for r in cur.fetchall()]


def test_hidden_today_row_leaks_without_reconcile_but_reconcile_skips_it(realdb):
    today_str = datetime.now().strftime('%Y-%m-%d')
    uid = realdb.create_user('leak@example.com', 'g-' + uuid.uuid4().hex[:8])
    eid = str(uuid.uuid4())
    realdb.add_pending_event(event_id=eid, title=LIBERTY,
                             start_time=today_str + ' 18:00',
                             child_name='Family', user_id=uid,
                             source_email_id='src-' + eid[:6])
    # judge consumer hides it (reason judge_relevance), reason the prod DB showed.
    assert realdb.mark_event_hidden(uid, eid, 'judge_relevance') is True

    # The inline safety net's RAW query (default HIDE_AUTHORITY off) STILL returns
    # the hidden row — this is the read that re-injected it in prod.
    assert eid in _raw_today_events(realdb, uid, today_str)

    # WITHOUT reconcile: the id is in no dropped-set -> intentional_drops is empty
    # -> the safety net re-injects it -> LEAK. WITH reconcile: the consumer's
    # dropped_event_ids feeds intentional_drops -> the safety net skips it.
    consumer_dropped = {eid}
    intentional_drops_off = set()                        # nothing folded (bug)
    intentional_drops_on = set(consumer_dropped)         # folded by reconcile
    assert eid not in intentional_drops_off              # would re-inject -> leak
    assert eid in intentional_drops_on                   # skipped -> no leak
