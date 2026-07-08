"""Tests for the judge CONSUMER (judge_consumer.apply_judge) — the safe contract.

drop -> recoverable hide (never delete); show/compress -> keep; FAIL-OPEN on any
judge error; OVER-BLANK guard keeps a confident prior kid; additive attribution;
shadow mode changes nothing.
"""
import json

import judge_consumer as jc


class _FakeResp:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]


class _SeqClient:
    """Returns canned judge JSON per call, in order (one per item judged)."""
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
        self.reviewed = []          # (kind, id) stamped judge_reviewed_at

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


KIDS = [{"name": "Jack", "grade": "1", "school": "B", "camp": "Ramapo"},
        {"name": "Lucie", "grade": "3", "school": "B", "camp": "Ramapo"}]


def _v(rel="show", kids=None, blank=None, ss=True, sens=False):
    kids = kids or []
    return {"relevance": rel, "audience": "kid" if kids else "parent",
            "kids": [{"name": k, "confidence": 0.95} for k in kids],
            "self_sufficient": ss, "privacy_sensitive": sens}


def test_drop_hides_recoverably_apply():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Art Farm Week 1 Theme",
                      "child_name": "Family", "description": "promo"}]}
    client = _SeqClient([_v(rel="drop")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["hidden"] == 1
    assert db.hidden == [("event", "e1", "judge_relevance")]
    assert pd["events"] == []          # dropped row removed from render list


def test_shadow_changes_nothing():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "promo", "child_name": "Family"}]}
    client = _SeqClient([_v(rel="drop")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=True)
    assert s["drop"] == 1 and s["hidden"] == 0
    assert db.hidden == []
    assert len(pd["events"]) == 1      # nothing removed in shadow


def test_show_keeps():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Magic Show", "child_name": "Jack"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"])])
    jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert len(pd["events"]) == 1 and db.hidden == []


def test_fail_open_keeps_on_error():
    # The engine fails open INTERNALLY (judge_entity catches the API error ->
    # safe show/blank verdict), so the consumer never hides on an API failure.
    # What matters is the BEHAVIOR: the item is kept and never hidden.
    class _Boom:
        @property
        def messages(self):
            raise RuntimeError("api down")
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "real camp form",
                      "child_name": "Jack"}]}
    jc.apply_judge(db, "u1", pd, KIDS, _Boom(), "m", shadow=False)
    assert len(pd["events"]) == 1 and db.hidden == []   # FAIL-OPEN -> kept, not hidden


def test_not_self_sufficient_is_not_a_drop():
    # self_sufficient=False must NEVER hide (only relevance=='drop' hides). A bare
    # but real row (show + self_sufficient False) stays.
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Week 1 starts", "child_name": "Jack"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"], ss=False)])
    jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert len(pd["events"]) == 1 and db.hidden == []


def test_no_id_drop_is_kept_never_lost():
    db = _FakeDB()
    pd = {"events": [{"title": "promo no id", "child_name": "Family"}]}  # no event_id
    client = _SeqClient([_v(rel="drop")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["kept_no_id"] == 1 and db.hidden == []
    assert len(pd["events"]) == 1


def test_over_blank_guard_keeps_prior_kid():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Lucie's thing",
                      "child_name": "Lucie"}]}
    # judge would blank it (no kids, blank). Over-blank guard must keep Lucie.
    client = _SeqClient([_v(rel="show", kids=[], blank=True)])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["blank_kept_prior"] == 1
    assert pd["events"][0]["child_name"] == "Lucie"   # prior kid NOT erased


def test_additive_attribution_blank_to_kid():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Jack's soccer",
                      "child_name": "Family"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"])])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["attr_added"] == 1
    assert pd["events"][0]["child_name"] == "Jack"    # blank -> confident kid added


def test_scope_cap_bounds_judge_calls_on_heavy_backlog(monkeypatch):
    # Scope-fix (2026-06-26): a heavy backlog must NOT judge every item — only
    # the top render-priority head per list (JUDGE_MAX_PER_LIST). Set explicitly
    # to decouple from the default.
    monkeypatch.setenv("JUDGE_MAX_PER_LIST", "10")
    db = _FakeDB()
    pd = {
        "events": [{"event_id": "e%d" % i, "title": "E%d" % i,
                    "start_time": "2026-07-%02d" % ((i % 28) + 1)} for i in range(120)],
        "action_items": [{"item_id": "a%d" % i, "task": "Register for camp %d" % i}
                         for i in range(260)],
    }
    client = _SeqClient([_v(rel="show")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=True)
    # 10 events + 10 actions judged; the other 360 skipped over the cap.
    assert s["judged"] == 20, s["judged"]
    assert s["skipped_over_cap"] == 360, s["skipped_over_cap"]


def test_scope_cap_env_override(monkeypatch):
    monkeypatch.setenv("JUDGE_MAX_PER_LIST", "3")
    db = _FakeDB()
    pd = {"action_items": [{"item_id": "a%d" % i, "task": "T%d" % i} for i in range(50)]}
    client = _SeqClient([_v(rel="show")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=True)
    assert s["judged"] == 3 and s["skipped_over_cap"] == 47


def test_scope_cap_default_is_20(monkeypatch):
    # Default cap is 20/list — set >= the items a digest actually renders per
    # section (heaviest real inbox renders ~10/section), so the overflow that
    # ships unjudged stays below what renders (founder check 2026-06-26).
    monkeypatch.delenv("JUDGE_MAX_PER_LIST", raising=False)
    db = _FakeDB()
    pd = {"action_items": [{"item_id": "a%d" % i, "task": "T%d" % i} for i in range(80)]}
    client = _SeqClient([_v(rel="show")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=True)
    assert s["judged"] == 20 and s["skipped_over_cap"] == 60


class _ContentClient:
    """Routes the verdict by the ENTITY CONTENT in the prompt (not call order),
    so a parallel/out-of-order schedule still maps each verdict to its item."""
    def __init__(self):
        self.calls = []

    class _M:
        def __init__(self, outer):
            self.o = outer

        def create(self, **kw):
            self.o.calls.append(kw)
            blob = json.dumps(kw)
            if "JUNKMARK" in blob:
                text = json.dumps(_v(rel="drop"))
            else:
                text = json.dumps(_v(rel="show", kids=["Jack"]))
            return _FakeResp(text)

    @property
    def messages(self):
        return _ContentClient._M(self)


def test_parallel_verdicts_map_to_correct_items(monkeypatch):
    # Parallelization (2026-06-27): verdicts must attach to the RIGHT item
    # regardless of completion order. Junk items (JUNKMARK) hide; real ones keep.
    monkeypatch.setenv("JUDGE_PARALLELISM", "6")
    db = _FakeDB()
    pd = {"action_items": [
        {"item_id": "real1", "task": "Jack soccer practice form"},
        {"item_id": "junk1", "task": "Register for JUNKMARK Summer Camp"},
        {"item_id": "real2", "task": "Jack dentist reminder"},
        {"item_id": "junk2", "task": "JUNKMARK promo sale 20 percent off"},
    ]}
    s = jc.apply_judge(db, "u1", pd, KIDS, _ContentClient(), "m", shadow=False)
    hidden_ids = {h[1] for h in db.hidden}
    assert hidden_ids == {"junk1", "junk2"}, hidden_ids        # only junk hidden
    kept_ids = {a["item_id"] for a in pd["action_items"]}
    assert kept_ids == {"real1", "real2"}, kept_ids            # real kept, in order
    assert pd["action_items"][0]["item_id"] == "real1"         # ORDER preserved
    assert s["hidden"] == 2 and s["judged"] == 4


def test_correction_named_to_named(monkeypatch):
    # Pattern 4a (2026-06-27): the judge may CORRECT a wrong prior kid (named->named)
    # when it confidently names a different single kid.
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Jack's soccer", "child_name": "Lyla"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"])])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["attr_corrected"] == 1 and s["attr_added"] == 0
    assert pd["events"][0]["child_name"] == "Jack"     # wrong kid corrected


def test_correction_never_blanks_a_prior_kid(monkeypatch):
    # The over-blank guard still wins: judge blank + prior kid -> KEEP prior.
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "thing", "child_name": "Lyla"}]}
    client = _SeqClient([_v(rel="show", kids=[], blank=True)])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["blank_kept_prior"] == 1 and s["attr_corrected"] == 0
    assert pd["events"][0]["child_name"] == "Lyla"     # never erased


# ---------------------------------------------------------------------------
# COVERAGE STAMP (2026-07-07): the consumer stamps judge_reviewed_at on every row
# it actually judged (show OR drop), in APPLY mode only. Cap-overflow rows are
# never reached -> never stamped, which is what makes a cap overflow
# distinguishable from a judge 'show' miss.
# ---------------------------------------------------------------------------

def test_consumer_stamps_reviewed_on_show_apply():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Magic Show", "child_name": "Jack"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"])])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert db.reviewed == [("event", "e1")]
    assert s["reviewed_stamped"] == 1


def test_consumer_stamps_reviewed_on_drop_apply():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Art Farm Week 1 Theme",
                      "child_name": "Family", "description": "promo"}]}
    client = _SeqClient([_v(rel="drop")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert db.reviewed == [("event", "e1")]     # dropped row still stamped reviewed
    assert s["reviewed_stamped"] == 1 and s["hidden"] == 1


def test_consumer_shadow_never_stamps():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Magic Show", "child_name": "Jack"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"])])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=True)
    assert db.reviewed == [] and s["reviewed_stamped"] == 0


def test_cap_overflow_rows_stay_unstamped(monkeypatch):
    # A cap overflow (past JUDGE_MAX_PER_LIST) is never judged -> never stamped.
    # This is the signal ops uses to tell a cap overflow from a judge 'show' miss.
    monkeypatch.setenv("JUDGE_MAX_PER_LIST", "2")
    db = _FakeDB()
    pd = {"events": [
        {"event_id": "e0", "title": "E0", "start_time": "2026-07-01"},
        {"event_id": "e1", "title": "E1", "start_time": "2026-07-02"},
        {"event_id": "e2", "title": "E2", "start_time": "2026-07-03"},
        {"event_id": "e3", "title": "E3", "start_time": "2026-07-04"},
    ]}
    client = _SeqClient([_v(rel="show")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    # Only the 2 earliest-dated (render-priority head) are judged + stamped.
    assert {r[1] for r in db.reviewed} == {"e0", "e1"}
    assert s["reviewed_stamped"] == 2 and s["skipped_over_cap"] == 2


# ---------------------------------------------------------------------------
# RENDER/HIDE RECONCILE (Task 1): the consumer surfaces the pids it actually hid
# so the caller can re-filter the render input against them (closing the
# safety-net re-injection leak). dropped_*_ids are populated ONLY on real applied
# hides, regardless of the JUDGE_RENDER_RECONCILE flag (main.py decides to fold).
# ---------------------------------------------------------------------------

def test_dropped_ids_populated_on_applied_hide():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Contact Rose to buy Liberty tickets",
                      "child_name": "Family", "description": "Venmo capri319@gmail.com"}],
          "action_items": [{"item_id": "a1", "task": "Register for JUNK camp"}]}
    client = _SeqClient([_v(rel="drop"), _v(rel="drop")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["dropped_event_ids"] == ["e1"]
    assert s["dropped_action_ids"] == ["a1"]


def test_dropped_ids_empty_in_shadow():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "promo", "child_name": "Family"}]}
    client = _SeqClient([_v(rel="drop")])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=True)
    assert s["dropped_event_ids"] == [] and s["dropped_action_ids"] == []


def test_dropped_ids_empty_on_show():
    db = _FakeDB()
    pd = {"events": [{"event_id": "e1", "title": "Magic Show", "child_name": "Jack"}]}
    client = _SeqClient([_v(rel="show", kids=["Jack"])])
    s = jc.apply_judge(db, "u1", pd, KIDS, client, "m", shadow=False)
    assert s["dropped_event_ids"] == [] and s["dropped_action_ids"] == []


def test_reconcile_flag_default_off(monkeypatch):
    monkeypatch.delenv("JUDGE_RENDER_RECONCILE", raising=False)
    assert jc.render_reconcile_enabled() is False


def test_reconcile_flag_on(monkeypatch):
    monkeypatch.setenv("JUDGE_RENDER_RECONCILE", "1")
    assert jc.render_reconcile_enabled() is True
