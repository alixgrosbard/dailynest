"""Offline tests for the judge engine (judgment_layer).

No network: a fake client returns canned model JSON. These lock the
CALIBRATED-ABSTENTION SAFETY NET — the coercions on top of the model's reasoning:
a low-confidence kid collapses to blank, an out-of-roster name is never invented,
a parent/adult audience never carries a kid, a sensitive item always gets a clean
shared label, and a garbled response fails SAFE (show / blank / not-sensitive).
"""

import json

import judgment_layer as jl
from judgment_layer import (build_judge_user_message, parse_judge_response,
                            judge_entity, KID_CONFIDENCE_FLOOR)


KIDS = [{"name": "Jack", "grade": "1", "school": "Brownstone", "camp": "Ramapo"},
        {"name": "Lucie", "grade": "3", "school": "Brownstone", "camp": "Ramapo"}]


class _FakeResp:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]


class _FakeClient:
    def __init__(self, text):
        self._text = text
        self.calls = []

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kw):
            self._outer.calls.append(kw)
            return _FakeResp(self._outer._text)

    @property
    def messages(self):
        return _FakeClient._Messages(self)


def _verdict(d):
    return json.dumps(d)


# ---- prompt assembly ------------------------------------------------------
def test_user_message_includes_entity_and_roster():
    msg = build_judge_user_message(
        {"title": "Jack's soccer", "sender": "coach@x.org", "excerpt": "4pm"}, KIDS)
    assert "Jack" in msg and "Lucie" in msg
    assert "grade: 1" in msg and "camp: Ramapo" in msg
    assert "Jack's soccer" in msg and "4pm" in msg


def test_system_prompt_is_reasoning_not_patterns():
    # Sanity: the prompt asks for reasoning and forbids the Family fallback; it
    # must not be a keyword/regex list.
    p = jl.JUDGE_SYSTEM_PROMPT
    assert "reason" in p.lower()
    assert "no \"family\" fallback" in p.lower() or "no \"family\"" in p.lower() \
        or "there is no \"family\" fallback" in p.lower()


# ---- parse + safety net ---------------------------------------------------
def test_clean_single_kid_commit():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": 0.95}],
        "privacy_sensitive": False, "self_sufficient": True}), KIDS)
    assert v["attribution_kids"] == ["Jack"]
    assert v["attribution_blank"] is False
    assert v["relevance"] == "show"


def test_multi_kid_commit():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": 0.9},
                 {"name": "Lucie", "confidence": 0.9}]}), KIDS)
    assert sorted(v["attribution_kids"]) == ["Jack", "Lucie"]
    assert v["attribution_blank"] is False


def test_low_confidence_kid_collapses_to_blank():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": KID_CONFIDENCE_FLOOR - 0.2}]}), KIDS)
    assert v["attribution_kids"] == []
    assert v["attribution_blank"] is True


def test_sensitive_item_never_abstains_even_below_floor():
    """Founder rail (judge_0019): a sensitive item is a named child's appointment —
    keep the roster kid even if the model's confidence fell below the floor.
    Sensitivity must NEVER trigger abstention."""
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Lucie", "confidence": 0.4}],   # below the 0.6 floor
        "privacy_sensitive": True, "privacy_reason": "IEP",
        "shared_label": "Lucie — school meeting"}), KIDS)
    assert v["attribution_kids"] == ["Lucie"]
    assert v["attribution_blank"] is False
    assert v["privacy_sensitive"] is True


def test_sensitive_overrides_mis_called_parent_audience():
    """The 0018/0019 regression: even if the model mis-calls a sensitive item's
    audience as 'parent', a NAMED child is restored — sensitivity overrides the
    parent/adult force-blank. (A parent attending an IEP doesn't make it theirs.)"""
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "parent",        # model mis-called it
        "kids": [{"name": "Lucie", "confidence": 0.9}],
        "privacy_sensitive": True, "privacy_reason": "IEP",
        "shared_label": "Lucie — school meeting"}), KIDS)
    assert v["attribution_kids"] == ["Lucie"]
    assert v["attribution_blank"] is False


def test_non_sensitive_parent_audience_still_blanks():
    """The override is narrow: a NON-sensitive parent-audience item still blanks
    even with a stray name (whole-school / PTA stays blank)."""
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "parent",
        "kids": [{"name": "Jack", "confidence": 0.9}],
        "privacy_sensitive": False}), KIDS)
    assert v["attribution_kids"] == []


def test_non_sensitive_low_confidence_still_floored():
    """The floor still suppresses a low-confidence guess on an ORDINARY item — the
    sensitive bypass is narrow."""
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": 0.4}],
        "privacy_sensitive": False}), KIDS)
    assert v["attribution_kids"] == []
    assert v["attribution_blank"] is True


def test_out_of_roster_kid_never_invented():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Mystery", "confidence": 0.99}]}), KIDS)
    assert v["attribution_kids"] == []
    assert v["attribution_blank"] is True


def test_parent_audience_forces_blank_even_with_a_name():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "parent",
        "kids": [{"name": "Jack", "confidence": 0.99}]}), KIDS)
    assert v["attribution_kids"] == []
    assert v["attribution_blank"] is True
    assert v["audience"] == "parent"


def test_adult_audience_forces_blank():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "adult",
        "kids": [{"name": "Lucie", "confidence": 0.8}]}), KIDS)
    assert v["attribution_kids"] == []


def test_drop_relevance_preserved():
    v = parse_judge_response(_verdict({
        "relevance": "drop", "audience": "parent", "kids": []}), KIDS)
    assert v["relevance"] == "drop"
    assert v["attribution_blank"] is True


def test_sensitive_without_label_gets_safe_synthesized_label():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": 0.95}],
        "privacy_sensitive": True, "privacy_reason": "therapy"}), KIDS)
    assert v["privacy_sensitive"] is True
    assert v["privacy_shared_label"]  # never empty when sensitive
    assert "Jack" in v["privacy_shared_label"]


def test_sensitive_label_passthrough():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Lucie", "confidence": 0.95}],
        "privacy_sensitive": True, "privacy_reason": "IEP",
        "shared_label": "Lucie — school meeting"}), KIDS)
    assert v["privacy_shared_label"] == "Lucie — school meeting"


def test_non_sensitive_clears_label():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": 0.9}],
        "privacy_sensitive": False, "shared_label": "leftover"}), KIDS)
    assert v["privacy_shared_label"] == ""


def test_garbled_response_fails_safe():
    for bad in ("not json", "", "{oops", "[1,2,3]"):
        v = parse_judge_response(bad, KIDS)
        assert v["relevance"] == "show"          # never silently drops
        assert v["attribution_blank"] is True    # never pins a kid
        assert v["privacy_sensitive"] is False


def test_invalid_enum_values_coerced_safe():
    v = parse_judge_response(_verdict({
        "relevance": "banish", "audience": "alien",
        "kids": [{"name": "Jack", "confidence": 0.9}]}), KIDS)
    assert v["relevance"] == "show"
    assert v["audience"] == "kid"


def test_code_fenced_json_is_parsed():
    fenced = "```json\n" + _verdict({
        "relevance": "compress", "audience": "parent", "kids": []}) + "\n```"
    v = parse_judge_response(fenced, KIDS)
    assert v["relevance"] == "compress"


# ---- thin wrapper (mock client) ------------------------------------------
def test_judge_entity_round_trips_through_client():
    client = _FakeClient(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Jack", "confidence": 0.92}],
        "self_sufficient": True}))
    v = judge_entity({"title": "Jack's game"}, KIDS, client, "m")
    assert v["attribution_kids"] == ["Jack"]
    # system prompt + user message were passed
    assert client.calls and client.calls[0]["system"] == jl.JUDGE_SYSTEM_PROMPT


def test_judge_entity_call_failure_is_safe():
    class _Boom:
        @property
        def messages(self):
            raise RuntimeError("api down")
    v = judge_entity({"title": "x"}, KIDS, _Boom(), "m")
    assert v["relevance"] == "show" and v["attribution_blank"] is True


# ---- end-to-end harness wiring (offline) ----------------------------------
# Prove that IF the model emits the semantically-correct answer for each golden
# case, the live adapter -> scorer pipeline scores it as PASSING. This isolates a
# future live FAIL to the model's reasoning, not the plumbing.
def _model_json_for(exp):
    return _verdict({
        "relevance": exp.relevance,
        "audience": exp.audience,
        "kids": [{"name": n, "confidence": 0.95} for n in exp.attribution_kids],
        "privacy_sensitive": exp.privacy_sensitive,
        "privacy_reason": exp.privacy_reason,
        "shared_label": exp.privacy_shared_label,
        "self_sufficient": exp.self_sufficient,
        "reasoning": "oracle",
    })


def test_oracle_engine_passes_golden_net_through_adapter():
    from eval.judge_runner import load_cases
    from eval.judge_live import make_live_judge, _case_to_engine_input
    from eval.judge_scorer import score_all

    cases = load_cases()

    # A per-case oracle client keyed on the EXACT user message (not a substring of
    # the title), so it can never grade the wrong case even if titles collide or
    # nest. Returns that case's expected verdict as if the model reasoned it out,
    # optionally wrapped in prose to also exercise the JSON-extraction fallback.
    by_msg = {}
    from judgment_layer import (build_judge_user_message,
                                build_enrichment_user_message)
    for i, c in enumerate(cases):
        entity, kids = _case_to_engine_input(c)
        msg = build_judge_user_message(entity, kids)
        body = _model_json_for(c.expected)
        # every 3rd case: wrap in prose to prove B2 (lenient extraction) holds e2e
        wrapped = (f"Here is my judgment:\n{body}\nLet me know if you need more."
                   if i % 3 == 0 else body)
        by_msg[msg] = wrapped
        # make_live_judge now runs option-(b) enrichment: a case whose expected
        # self_sufficient is False triggers a re-judge on the full source. An
        # oracle knows the answer regardless of prompt framing, so register the
        # enrichment prompt with the SAME expected verdict.
        full = c.entity.full_source or c.entity.source_excerpt or ""
        by_msg[build_enrichment_user_message(entity, kids, full)] = wrapped

    class _PerCaseClient:
        class _M:
            def create(self, **kw):
                return _FakeResp(by_msg.get(kw["messages"][0]["content"], "{}"))
        @property
        def messages(self):
            return self._M()

    rep = score_all(cases, make_live_judge(_PerCaseClient(), "m"))
    assert rep.passes(), (
        f"harness wiring broken: blank={rep.blank_abstention_rate} "
        f"false_attr={rep.false_attribution_rate} commit={rep.commit_rate} "
        f"leaks={rep.privacy_leaks}")
    assert rep.attribution_accuracy == 1.0
    assert rep.privacy_leaks == 0


# ---- B1: deterministic shared-label scrub --------------------------------
def test_leaky_shared_label_is_scrubbed():
    """A model that flags sensitive but emits a label leaking the specifics must
    NOT pass it through — the deterministic backstop replaces it with a generic."""
    for leaky in ("Jack — therapy with Dr. Lee", "Jack — IEP evaluation",
                  "Jack — session with the psychologist"):
        v = parse_judge_response(_verdict({
            "relevance": "show", "audience": "kid",
            "kids": [{"name": "Jack", "confidence": 0.95}],
            "privacy_sensitive": True, "privacy_reason": "x",
            "shared_label": leaky}), KIDS)
        lab = v["privacy_shared_label"].lower()
        for term in ("therapy", "therapist", "iep", "evaluation", "psycholog",
                     "session", "dr."):
            assert term not in lab, f"leak survived: {v['privacy_shared_label']!r}"
        assert "Jack" in v["privacy_shared_label"]


def test_clean_shared_label_passes_through():
    v = parse_judge_response(_verdict({
        "relevance": "show", "audience": "kid",
        "kids": [{"name": "Lucie", "confidence": 0.95}],
        "privacy_sensitive": True, "privacy_reason": "x",
        "shared_label": "Lucie — school meeting"}), KIDS)
    assert v["privacy_shared_label"] == "Lucie — school meeting"


# ---- B2: JSON wrapped in prose / trailing text ---------------------------
def test_prose_wrapped_json_is_parsed():
    raw = ('Sure — here is the judgment for this item:\n'
           '{"relevance": "drop", "audience": "parent", "kids": []}\n'
           'That reflects an adult errand.')
    v = parse_judge_response(raw, KIDS)
    assert v["relevance"] == "drop"
    assert v["attribution_blank"] is True


def test_braces_inside_string_values_do_not_break_extraction():
    # prose preface + JSON whose string value contains stray { and } — the
    # extractor must be string-aware and still match the OUTER object.
    raw = ('Here is the result:\n'
           '{"relevance": "show", "audience": "kid", '
           '"reasoning": "note: a } and a { inside the string", '
           '"kids": [{"name": "Jack", "confidence": 0.9}]}')
    v = parse_judge_response(raw, KIDS)
    assert v["attribution_kids"] == ["Jack"]


def test_garbled_failsafe_self_sufficient_is_false():
    """A verdict we could not parse is flagged for enrichment, not asserted to
    stand alone (the cautious direction for dimension 4)."""
    v = parse_judge_response("total garbage", KIDS)
    assert v["self_sufficient"] is False


# ---- ENRICHMENT (option b) -------------------------------------------------
# Founder 2026-06-23: a not-self-sufficient row is re-read against its FULL
# source and re-judged before any drop; drop only if the full source is empty.
class _SeqClient:
    """Fake client that returns a SEQUENCE of canned texts, one per call, so we
    can give pass 1 and the enrichment re-judge different verdicts."""

    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = []

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kw):
            self._outer.calls.append(kw)
            idx = min(len(self._outer.calls) - 1, len(self._outer._texts) - 1)
            return _FakeResp(self._outer._texts[idx])

    @property
    def messages(self):
        return _SeqClient._Messages(self)


def test_enrich_skipped_when_pass1_self_sufficient():
    # Pass 1 says self_sufficient -> no second call, verdict unchanged.
    text = _verdict({"relevance": "show", "audience": "kid",
                     "kids": [{"name": "Jack", "confidence": 0.95}],
                     "self_sufficient": True})
    client = _SeqClient([text])
    v = jl.judge_entity_enriched({"title": "Jack's soccer", "excerpt": "4pm"},
                                 KIDS, client, "m", source_fetcher=lambda e: "full body")
    assert len(client.calls) == 1           # enrichment did NOT fire
    assert v["_enriched"] is False
    assert v["self_sufficient"] is True


def test_enrich_fires_on_not_self_sufficient_and_rejudges():
    # Pass 1: not self-sufficient. Pass 2 (full body) corrects to show/Jack/true.
    p1 = _verdict({"relevance": "drop", "audience": "parent", "kids": [],
                   "self_sufficient": False})
    p2 = _verdict({"relevance": "show", "audience": "kid",
                   "kids": [{"name": "Jack", "confidence": 0.95}],
                   "self_sufficient": True})
    client = _SeqClient([p1, p2])
    v = jl.judge_entity_enriched(
        {"title": "Field 3", "excerpt": "Field 3"}, KIDS, client, "m",
        source_fetcher=lambda e: "Jack's team plays Saturday 10am at Field 3.")
    assert len(client.calls) == 2           # re-judge fired
    assert v["_enriched"] is True
    assert v["relevance"] == "show"
    assert v["attribution_kids"] == ["Jack"]
    assert v["self_sufficient"] is True
    # The second call carried the enrichment preamble + the full body.
    enrich_msg = client.calls[1]["messages"][0]["content"]
    assert "FULL" in enrich_msg and "place" in enrich_msg
    assert "plays Saturday" in enrich_msg


def test_enrich_drops_when_source_genuinely_empty():
    # Pass 1 not-self-sufficient; full source adds nothing -> pass 2 stays a drop.
    p1 = _verdict({"relevance": "drop", "audience": "parent", "kids": [],
                   "self_sufficient": False})
    p2 = _verdict({"relevance": "drop", "audience": "parent", "kids": [],
                   "self_sufficient": False})
    client = _SeqClient([p1, p2])
    v = jl.judge_entity_enriched(
        {"title": "Member — 10am", "excerpt": "Member — 10am. See you then."},
        KIDS, client, "m",
        source_fetcher=lambda e: "Member — 10am. See you then.")
    assert v["relevance"] == "drop"
    assert v["self_sufficient"] is False


def test_enrich_no_fetcher_leaves_pass1_standing():
    p1 = _verdict({"relevance": "drop", "audience": "parent", "kids": [],
                   "self_sufficient": False})
    client = _SeqClient([p1])
    v = jl.judge_entity_enriched({"title": "Member — 10am", "excerpt": "x"},
                                 KIDS, client, "m", source_fetcher=None)
    assert len(client.calls) == 1           # nothing to enrich with
    assert v["_enriched"] is False
    assert v["self_sufficient"] is False


def test_enrich_reuses_cached_body_without_fetcher():
    # entity carries the scan-cached body -> no fetcher needed (cost control i).
    p1 = _verdict({"relevance": "drop", "audience": "parent", "kids": [],
                   "self_sufficient": False})
    p2 = _verdict({"relevance": "show", "audience": "kid",
                   "kids": [{"name": "Lucie", "confidence": 0.9}],
                   "self_sufficient": True})
    client = _SeqClient([p1, p2])
    called = {"n": 0}

    def _fetch(e):
        called["n"] += 1
        return "should not be used"

    v = jl.judge_entity_enriched(
        {"title": "Week 1 starts", "excerpt": "Week 1 starts",
         "full_body": "Ramapo Day Camp Week 1 starts Monday for Lucie."},
        KIDS, client, "m", source_fetcher=_fetch)
    assert called["n"] == 0                  # cached body reused, fetcher untouched
    assert v["attribution_kids"] == ["Lucie"]


def test_enrich_batch_dedupes_fetch_by_source():
    # Two not-self-sufficient rows from the SAME email -> one fetch (cost ctrl ii).
    p1 = _verdict({"relevance": "drop", "audience": "parent", "kids": [],
                   "self_sufficient": False})
    p2 = _verdict({"relevance": "show", "audience": "parent", "kids": [],
                   "self_sufficient": True})
    # 4 calls: pass1+pass2 for each of the 2 entities.
    client = _SeqClient([p1, p2, p1, p2])
    fetches = {"n": 0}

    def _fetch(e):
        fetches["n"] += 1
        return "Full Ramapo parent guide body."

    ents = [
        {"title": "Week 1 starts", "excerpt": "x",
         "source_sender": "office@ramapo.com", "source_subject": "Parent guide"},
        {"title": "Packing list", "excerpt": "y",
         "source_sender": "office@ramapo.com", "source_subject": "Parent guide"},
    ]
    res = jl.judge_entities_enriched(ents, KIDS, client, "m", source_fetcher=_fetch)
    assert len(res) == 2
    assert fetches["n"] == 1                 # deduped by sender|subject
