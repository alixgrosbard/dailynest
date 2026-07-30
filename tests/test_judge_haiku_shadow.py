"""JUDGE_HAIKU_SHADOW_ENABLED — measurement-only Haiku second opinion.

Contract pinned here:
  * OFF (default) = byte-identical: one model call per judge, no shadow rows.
  * ON: after the REAL Sonnet call, a sampled row also goes to the shadow
    model with the IDENTICAL prompt; agreement lands in judge_shadow_results;
    the returned verdict is ALWAYS Sonnet's.
  * Sampling respects JUDGE_SHADOW_SAMPLE_RATE (every Nth judged row) and the
    per-run cap JUDGE_SHADOW_MAX_PER_RUN (reset by shadow_begin_run()).
  * The shadow can never change the render input: apply_judge produces
    byte-identical parsed_data + identical hides with the flag on vs off.
  * /admin/judge-shadow/report math.
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import judgment_layer as jl
import judge_consumer as jc

SONNET = "claude-sonnet-4-6"
HAIKU_DEFAULT = "claude-haiku-4-5-20251001"


class _Usage:
    input_tokens = 10
    output_tokens = 5


class _FakeResp:
    def __init__(self, text, model="m"):
        self.content = [type("B", (), {"text": text})()]
        self.usage = _Usage()
        self.model = model


class _ByModelClient:
    """Answers with a canned verdict per model name; records every call."""
    def __init__(self, by_model):
        self.by_model = {m: json.dumps(v) for m, v in by_model.items()}
        self.calls = []

    class _M:
        def __init__(self, outer):
            self.o = outer

        def create(self, **kw):
            self.o.calls.append(kw)
            return _FakeResp(self.o.by_model[kw["model"]], model=kw["model"])

    @property
    def messages(self):
        return _ByModelClient._M(self)


KIDS = [{"name": "Jack", "grade": "1", "school": "B", "camp": "Ramapo"}]
ENTITY = {"title": "Ramapo Spirit Day", "date": "2026-08-01",
          "sender": "office@campramapo.org", "subject": "Spirit Day Friday"}


def _v(rel="show", kids=("Jack",), ss=True):
    return {"relevance": rel, "relevance_confidence": 0.9, "audience": "kid",
            "kids": [{"name": k, "confidence": 0.95} for k in kids],
            "privacy_sensitive": False, "privacy_reason": "",
            "shared_label": "", "self_sufficient": ss, "reasoning": "r"}


def _env(monkeypatch, tmp_path, shadow=None, rate=None, cap=None):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "shadow-test.db"))
    monkeypatch.delenv("JUDGE_VERDICT_CACHE_ENABLED", raising=False)
    monkeypatch.delenv("JUDGE_SHADOW_MODEL", raising=False)
    for name, val in (("JUDGE_HAIKU_SHADOW_ENABLED", shadow),
                      ("JUDGE_SHADOW_SAMPLE_RATE", rate),
                      ("JUDGE_SHADOW_MAX_PER_RUN", cap)):
        if val is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, str(val))
    # deterministic sampling: fresh rolling counter + fresh run budget
    monkeypatch.setitem(jl._SHADOW_SEEN, "n", 0)
    jl.shadow_begin_run()


def _shadow_rows(tmp_path):
    from database import Database
    db = Database(db_path=str(tmp_path / "shadow-test.db"))
    return db.get_judge_shadow_rows(days=7)


def _haiku_calls(client):
    return [c for c in client.calls if c["model"] == HAIKU_DEFAULT]


def test_off_no_shadow_call_no_rows(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, shadow=None, rate=1)
    client = _ByModelClient({SONNET: _v("show"), HAIKU_DEFAULT: _v("drop")})
    v = jl.judge_entity(ENTITY, KIDS, client, SONNET)
    assert len(client.calls) == 1 and client.calls[0]["model"] == SONNET
    assert v["relevance"] == "show"
    assert _shadow_rows(tmp_path) == []


def test_shadow_identical_prompt_sonnet_verdict_wins(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, shadow="1", rate=1)
    client = _ByModelClient({SONNET: _v("show", kids=("Jack",)),
                             HAIKU_DEFAULT: _v("drop", kids=())})
    v = jl.judge_entity(ENTITY, KIDS, client, SONNET)
    # the returned (customer-visible) verdict is Sonnet's, not Haiku's
    assert v["relevance"] == "show" and v["attribution_kids"] == ["Jack"]
    assert len(client.calls) == 2
    sonnet_call, haiku_call = client.calls
    assert haiku_call["model"] == HAIKU_DEFAULT
    # IDENTICAL prompt: same system + same user message + same max_tokens
    assert haiku_call["system"] == sonnet_call["system"]
    assert haiku_call["messages"] == sonnet_call["messages"]
    assert haiku_call["max_tokens"] == sonnet_call["max_tokens"]
    rows = _shadow_rows(tmp_path)
    assert len(rows) == 1
    r = rows[0]
    assert r["sonnet_verdict"] == "show" and r["shadow_verdict"] == "drop"
    assert r["agree"] == 0
    detail = json.loads(r["disagreement_detail"])
    assert detail["relevance"] == ["show", "drop"]
    assert detail["kids"] == [["Jack"], []]


def test_agreement_row_recorded(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, shadow="1", rate=1)
    client = _ByModelClient({SONNET: _v("show"), HAIKU_DEFAULT: _v("show")})
    jl.judge_entity(ENTITY, KIDS, client, SONNET)
    rows = _shadow_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["agree"] == 1
    assert rows[0]["disagreement_detail"] is None


def test_sampling_every_nth(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, shadow="1", rate=3)
    client = _ByModelClient({SONNET: _v("show"), HAIKU_DEFAULT: _v("show")})
    for i in range(6):
        jl.judge_entity(dict(ENTITY, title=f"Item {i}"), KIDS, client, SONNET)
    assert len(_haiku_calls(client)) == 2          # rows 3 and 6 of 6
    assert len(_shadow_rows(tmp_path)) == 2


def test_per_run_cap_and_begin_run_reset(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, shadow="1", rate=1, cap=2)
    client = _ByModelClient({SONNET: _v("show"), HAIKU_DEFAULT: _v("show")})
    for i in range(5):
        jl.judge_entity(dict(ENTITY, title=f"Item {i}"), KIDS, client, SONNET)
    assert len(_haiku_calls(client)) == 2          # capped at 2 this run
    jl.shadow_begin_run()                          # next digest run
    jl.judge_entity(dict(ENTITY, title="Item next-run"), KIDS, client, SONNET)
    assert len(_haiku_calls(client)) == 3          # budget refreshed


def test_shadow_error_never_breaks_the_judge(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, shadow="1", rate=1)

    class _HaikuExplodes(_ByModelClient):
        class _M(_ByModelClient._M):
            def create(self, **kw):
                if kw["model"] == HAIKU_DEFAULT:
                    raise RuntimeError("haiku down")
                return super().create(**kw)

        @property
        def messages(self):
            return _HaikuExplodes._M(self)

    client = _HaikuExplodes({SONNET: _v("show")})
    v = jl.judge_entity(ENTITY, KIDS, client, SONNET)
    assert v["relevance"] == "show"                # sonnet verdict unaffected


def test_shadow_never_changes_render_input(monkeypatch, tmp_path):
    """The render-entry pin: apply_judge (the one thing that mutates the
    digest's parsed_data from judge verdicts) produces byte-identical output
    and identical hides with the shadow flag on vs off — even when Haiku
    disagrees in the drop direction."""

    class _FakeDB:
        def __init__(self):
            self.hidden = []

        def mark_event_hidden(self, user_id, eid, reason):
            self.hidden.append(("event", eid, reason))
            return True

        def mark_action_hidden(self, user_id, iid, reason):
            self.hidden.append(("action", iid, reason))
            return True

        def mark_event_judge_reviewed(self, user_id, eid):
            return True

        def mark_action_judge_reviewed(self, user_id, iid):
            return True

    base_pd = {"events": [
        {"event_id": "e1", "title": "Ramapo Spirit Day",
         "child_name": "Jack", "description": "wear red",
         "start_time": "2026-08-01"},
        {"event_id": "e2", "title": "Big Sale 20% off",
         "child_name": "Family", "description": "promo",
         "start_time": "2026-08-02"},
    ]}
    # Sonnet: keep e1, drop e2. Haiku disagrees on BOTH directions.
    sonnet_by_title = {"Ramapo Spirit Day": _v("show"),
                       "Big Sale 20% off": _v("drop", kids=())}
    haiku_by_title = {"Ramapo Spirit Day": _v("drop", kids=()),
                      "Big Sale 20% off": _v("show")}

    class _TitleClient:
        def __init__(self):
            self.calls = []

        class _M:
            def __init__(self, outer):
                self.o = outer

            def create(self, **kw):
                self.o.calls.append(kw)
                user_msg = kw["messages"][0]["content"]
                table = (haiku_by_title if kw["model"] == HAIKU_DEFAULT
                         else sonnet_by_title)
                for title, verdict in table.items():
                    if title in user_msg:
                        return _FakeResp(json.dumps(verdict), kw["model"])
                return _FakeResp(json.dumps(_v("show")), kw["model"])

        @property
        def messages(self):
            return _TitleClient._M(self)

    results = {}
    for flag in ("off", "on"):
        _env(monkeypatch, tmp_path,
             shadow=("1" if flag == "on" else None), rate=1)
        pd = copy.deepcopy(base_pd)
        db = _FakeDB()
        client = _TitleClient()
        s = jc.apply_judge(db, "u1", pd, KIDS, client, SONNET, shadow=False)
        results[flag] = (json.dumps(pd, sort_keys=True), db.hidden,
                         s["hidden"], s["drop"], s["show"])
    assert results["on"] == results["off"]
    # and in both runs sonnet's contract applied: e2 hidden, e1 kept
    assert results["on"][1] == [("event", "e2", "judge_relevance")]


def test_report_endpoint_math(client, temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key-only")
    seed = [("show", "show", True, None),
            ("show", "drop", False, json.dumps({"relevance": ["show", "drop"]})),
            ("compress", "show", False,
             json.dumps({"relevance": ["compress", "show"]})),
            ("drop", "drop", True, None)]
    for i, (sv, hv, agree, detail) in enumerate(seed):
        assert temp_db.add_judge_shadow_result(
            input_hash=f"hash-{i}", sonnet_verdict=sv, shadow_verdict=hv,
            agree=agree, sonnet_model=SONNET, shadow_model=HAIKU_DEFAULT,
            disagreement_detail=detail, user_id="u1")
    d = client.get(
        "/admin/judge-shadow/report?key=test-admin-key-only").get_json()
    assert d["total_sampled"] == 4
    assert d["agree"] == 2 and d["agreement_rate"] == 0.5
    # hide-line: only show/drop crosses the keep-vs-hide line -> 3/4
    assert d["hide_line_agree"] == 3
    assert d["hide_line_agreement_rate"] == 0.75
    assert d["by_sonnet_verdict"]["show"] == {
        "n": 2, "agree": 1, "agreement_rate": 0.5}
    assert d["by_sonnet_verdict"]["drop"] == {
        "n": 1, "agree": 1, "agreement_rate": 1.0}
    assert d["by_sonnet_verdict"]["compress"]["agreement_rate"] == 0.0
    assert len(d["recent_disagreements"]) == 2


def test_report_endpoint_fail_closed(client, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "right-key")
    assert client.get(
        "/admin/judge-shadow/report?key=wrong").status_code == 404
