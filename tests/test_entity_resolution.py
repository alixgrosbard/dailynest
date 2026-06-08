"""Tests for the hybrid entity resolver (first redesign brick).

Validates the deterministic phase (safe merges, no false merges) and the routing of
ambiguous same-day/same-kid clusters to the semantic phase — all offline, with the
LLM step stubbed (in prod it's one batched semantic_reconciliation call).
"""

from entity_resolution import resolve


def _m(kid, title, date=None, time=None, src=None):
    return {"kid": kid, "title": title, "date": date, "time": time, "source_email_id": src}


class TestDeterministicMerges:
    def test_cross_kid_one_email_collapses(self):
        # One email naming two kids -> one obligation (Rachel's Cocoon class).
        ms = [_m("Ava", "Sign the rental contract for the venue party", src="E1"),
              _m("Nia", "Sign venue party rental contract for Sept 20 party", src="E1")]
        ents = resolve(ms)
        assert len(ents) == 1
        assert ents[0].confidence == "deterministic"
        assert set(ents[0].kids) == {"Ava", "Nia"}

    def test_appointment_thread_collapses(self):
        ms = [_m("Theo", "Orthodontist appointment", "2026-06-18", "3:30 PM", "Ea"),
              _m("Theo", "Orthodontist appt", "2026-06-18", "3:30 PM", "Eb"),
              _m("Theo", "Orthodontist", "2026-06-18", "3:30 PM", "Ec")]
        ents = resolve(ms)
        assert len(ents) == 1 and ents[0].size() == 3


class TestNoFalseMerges:
    def test_distinct_same_day_parties_not_auto_merged(self):
        # Different explicit times -> deterministic keeps them apart...
        ms = [_m("Maya", "Leo's birthday party", "2026-06-13", "2:00 PM", "E6"),
              _m("Maya", "Sofia's birthday party", "2026-06-13", "3:30 PM", "E7")]
        # ...but same kid+date -> routed to semantic. With a stub LLM that declines to
        # merge, they stay two.
        ents = resolve(ms, semantic_merge=lambda groups: groups)
        assert len(ents) == 2

    def test_sibling_soccer_not_clustered(self):
        # Different kids -> not even a semantic candidate; stays two deterministically.
        ms = [_m("Maya", "Soccer Practice", "2026-06-15", "4:00 PM", "E8"),
              _m("Leo", "Soccer Practice", "2026-06-15", "4:00 PM", "E9")]
        ents = resolve(ms)  # no semantic_merge needed
        assert len(ents) == 2
        assert all(e.confidence == "deterministic" for e in ents)


class TestSemanticRouting:
    def _allison_triple(self):
        # One event, three emails, lexically divergent (the spike's FAIL case).
        return [_m("Sam", "Coach R Sports Class (Last Class of Season)", "2026-06-12", None, "E3"),
                _m("Sam", "Multi-Sport Class (the Pod) Final Session with Award", "2026-06-12", "1:00 PM", "E4"),
                _m("Family", "Last Class with Special Award Ceremony", "2026-06-12", "1:00 PM", "E5")]

    def test_divergent_event_flagged_for_semantic_not_silently_split(self):
        # Without an LLM: the 1pm pair merges deterministically; the timeless divergent
        # mention is NOT silently left as an unrelated event — the cluster is flagged.
        ents = resolve(self._allison_triple())
        assert any(e.confidence == "needs_semantic" for e in ents)
        # all three mentions are accounted for in the same-day cluster
        flagged = [e for e in ents if e.confidence == "needs_semantic"]
        assert sum(e.size() for e in flagged) == 3

    def test_with_llm_the_divergent_event_collapses_to_one(self):
        # The prod path: the semantic step merges the whole same-day cluster.
        def llm_merge(groups):
            return [[i for g in groups for i in g]]  # LLM says: it's all one event
        ents = resolve(self._allison_triple(), semantic_merge=llm_merge)
        assert len(ents) == 1 and ents[0].size() == 3
        assert "Sam" in ents[0].kids
