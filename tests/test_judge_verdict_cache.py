"""JUDGE_VERDICT_CACHE_ENABLED — exact-input reuse of the judge's raw model
response (judgment_layer._judge_model_text).

Contract pinned here:
  * OFF (default) = byte-identical: every judge call reaches the model, the
    cache table stays empty.
  * ON: an identical (model, prompt, user-message) repeat skips the API call
    and returns the IDENTICAL verdict.
  * A prompt edit changes judge_prompt_version() -> every key changes -> the
    whole cache self-invalidates.
  * A different entity (or roster) is a different key.
  * Cache errors fail open to the real call.
  * The enrichment second pass caches under its own key.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import judgment_layer as jl


class _Usage:
    input_tokens = 10
    output_tokens = 5


class _FakeResp:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]
        self.usage = _Usage()
        self.model = "m"


class _SeqClient:
    """Returns canned judge JSON per API call, in order. Counts calls."""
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


KIDS = [{"name": "Jack", "grade": "1", "school": "B", "camp": "Ramapo"}]
ENTITY = {"title": "Ramapo Spirit Day", "date": "2026-08-01",
          "sender": "office@campramapo.org", "subject": "Spirit Day Friday"}


def _v(rel="show", kids=("Jack",), ss=True):
    return {"relevance": rel, "relevance_confidence": 0.9, "audience": "kid",
            "kids": [{"name": k, "confidence": 0.95} for k in kids],
            "privacy_sensitive": False, "privacy_reason": "",
            "shared_label": "", "self_sufficient": ss, "reasoning": "r"}


def _env(monkeypatch, tmp_path, cache=None):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "cache-test.db"))
    monkeypatch.delenv("JUDGE_HAIKU_SHADOW_ENABLED", raising=False)
    if cache is None:
        monkeypatch.delenv("JUDGE_VERDICT_CACHE_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JUDGE_VERDICT_CACHE_ENABLED", cache)


def _cache_rows(tmp_path):
    from database import Database
    db = Database(db_path=str(tmp_path / "cache-test.db"))
    with db._connection() as conn:
        return conn.execute(
            "SELECT input_hash, model, prompt_version, raw_response "
            "FROM judge_verdict_cache").fetchall()


def test_off_every_call_hits_model_and_table_stays_empty(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache=None)
    client = _SeqClient([_v(), _v()])
    v1 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    v2 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2
    assert v1 == v2
    assert _cache_rows(tmp_path) == []


def test_hit_skips_api_call_and_verdict_is_identical(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache="1")
    hits0 = jl.CACHE_STATS["hits"]
    client = _SeqClient([_v()])
    v1 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 1
    rows = _cache_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0][2] == jl.judge_prompt_version()   # prompt-version stored
    v2 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 1                    # cache hit: no 2nd call
    assert v2 == v1                                  # identical verdict
    assert jl.CACHE_STATS["hits"] == hits0 + 1       # hit counter logged


def test_prompt_edit_invalidates_whole_cache(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache="1")
    client = _SeqClient([_v(), _v(rel="compress", kids=())])
    jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 1
    monkeypatch.setattr(jl, "JUDGE_SYSTEM_PROMPT",
                        jl.JUDGE_SYSTEM_PROMPT + "\n(v2 edit)")
    v2 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2                    # old entry NOT reused
    assert v2["relevance"] == "compress"             # fresh verdict served


def test_different_entity_is_a_different_key(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache="1")
    client = _SeqClient([_v(), _v()])
    jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    other = dict(ENTITY, title="Ramapo Visiting Day")
    jl.judge_entity(other, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2
    assert len(_cache_rows(tmp_path)) == 2


def test_roster_change_is_a_different_key(monkeypatch, tmp_path):
    # The roster is embedded in the judge's user message, so a kid added to
    # the family re-judges everything rather than reusing a stale verdict.
    _env(monkeypatch, tmp_path, cache="1")
    client = _SeqClient([_v(), _v()])
    jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    kids2 = KIDS + [{"name": "Lucie", "grade": "3", "school": "B", "camp": ""}]
    jl.judge_entity(ENTITY, kids2, client, "m", user_id="family-a")
    assert len(client.calls) == 2


def test_cache_error_fails_open_to_real_call(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache="1")
    from database import Database

    def _boom(self, *_a, **_k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(Database, "get_judge_cached_verdict", _boom)
    client = _SeqClient([_v()])
    v = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 1
    assert v["relevance"] == "show"


def test_enrichment_pass_cached_under_its_own_key(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache="1")
    ent = dict(ENTITY, full_body="Full email: wear red on Friday at Ramapo.")
    # pass 1 not self-sufficient -> enrichment second call fires.
    client = _SeqClient([_v(ss=False), _v(ss=True)])
    v1 = jl.judge_entity_enriched(ent, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2
    assert len(_cache_rows(tmp_path)) == 2           # two distinct keys
    # Identical re-run: BOTH passes served from cache, zero API calls.
    v2 = jl.judge_entity_enriched(ent, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2
    assert v2 == v1


def test_another_account_does_not_reuse_the_verdict(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, cache="1")
    client = _SeqClient([_v(), _v(rel="compress")])
    jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    other = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-b")
    assert len(client.calls) == 2
    assert other["relevance"] == "compress"
