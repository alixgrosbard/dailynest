"""Tests for the hybrid entity resolver (first redesign brick).

Validates the CONSERVATIVE deterministic phase (only rock-solid merges; never
false-merges distinct events — the over-merge the Rachel shadow caught) and the
routing of ambiguous cases to the semantic (LLM) phase, all offline.
"""

from entity_resolution import resolve


def _m(kid, title, date=None, time=None, src=None):
    return {"kid": kid, "title": title, "date": date, "time": time, "source_email_id": src}


def _merge_all(groups):
    return [[i for g in groups for i in g]]


class TestDeterministicMerges:
    def test_appointment_thread_collapses(self):
        # Same kid + exact same date+time -> one (a kid can't be two places at once).
        ms = [_m("Theo", "Orthodontist appointment", "2026-06-18", "3:30 PM", "Ea"),
              _m("Theo", "Orthodontist appt", "2026-06-18", "3:30 PM", "Eb"),
              _m("Theo", "Orthodontist", "2026-06-18", "3:30 PM", "Ec")]
        ents = resolve(ms)
        assert len(ents) == 1 and ents[0].size() == 3 and ents[0].confidence == "deterministic"

    def test_reworded_todo_same_day_collapses(self):
        # Strong title similarity, date-compatible, no conflict -> one.
        ms = [_m("Theo", "Print and sign the Library Summer Loan Agreement", None, None, "L1"),
              _m("Theo", "Print, sign the Summer Library Loan Agreement and return it", None, None, "L2")]
        ents = resolve(ms)
        assert len(ents) == 1


class TestNoFalseMerges:
    def test_camp_theme_days_from_one_email_not_merged(self):
        # THE Rachel-shadow over-merge: distinct theme days from one camp email.
        # Different week numbers -> the distinctive-conflict guard blocks the merge.
        ms = [_m("Em", "Week 1 Theme Day: Red, White & Blue Day", None, None, "C1"),
              _m("Em", "Week 8: Ramapo Green Out", None, None, "C1"),
              _m("Em", "Week 3 Water Day", None, None, "C1"),
              _m("Em", "Week 5 Magic Show", None, None, "C1")]
        ents = resolve(ms)  # no LLM
        over_merges = [e for e in ents if e.confidence == "deterministic" and e.size() > 1]
        assert over_merges == []   # nothing distinct was globbed together

    def test_camp_begins_vs_ends_not_merged(self):
        ms = [_m("Em", "NYC Elite Summer Camp begins", None, None, "C2"),
              _m("Em", "NYC Elite Summer Camp ends", None, None, "C2")]
        over = [e for e in resolve(ms) if e.confidence == "deterministic" and e.size() > 1]
        assert over == []

    def test_sibling_soccer_not_merged(self):
        # Different kids -> never a deterministic merge, not even a semantic candidate.
        ms = [_m("Maya", "Soccer Practice", "2026-06-15", "4:00 PM", "E8"),
              _m("Leo", "Soccer Practice", "2026-06-15", "4:00 PM", "E9")]
        ents = resolve(ms)
        assert len(ents) == 2 and all(e.confidence == "deterministic" for e in ents)

    def test_distinct_same_day_parties_not_auto_merged(self):
        # Same kid+date, different times -> not deterministic; routed to LLM, which
        # (stubbed to decline) leaves them two.
        ms = [_m("Maya", "Leo's birthday party", "2026-06-13", "2:00 PM", "E6"),
              _m("Maya", "Sofia's birthday party", "2026-06-13", "3:30 PM", "E7")]
        ents = resolve(ms, semantic_merge=lambda groups: groups)
        assert len(ents) == 2


class TestSemanticRouting:
    def test_cross_kid_one_email_routed_to_semantic(self):
        # Different kids from one email -> NOT a deterministic merge; flagged for LLM.
        ms = [_m("Ava", "Sign the rental contract for the venue party", None, None, "E1"),
              _m("Nia", "Sign venue party rental contract for Sept 20", None, None, "E1")]
        ents = resolve(ms)
        assert any(e.confidence == "needs_semantic" for e in ents)
        ents2 = resolve(ms, semantic_merge=_merge_all)
        assert len(ents2) == 1 and set(ents2[0].kids) == {"Ava", "Nia"}

    def test_divergent_event_flagged_then_collapses_with_llm(self):
        # One event, 3 emails, divergent titles (Allison's triple). The 1pm pair merges
        # deterministically; the timeless mention is flagged, never silently split.
        triple = [_m("Sam", "Coach R Sports Class (Last Class of Season)", "2026-06-12", None, "E3"),
                  _m("Sam", "Multi-Sport Class (the Pod) Final Session with Award", "2026-06-12", "1:00 PM", "E4"),
                  _m("Family", "Last Class with Special Award Ceremony", "2026-06-12", "1:00 PM", "E5")]
        ents = resolve(triple)
        assert any(e.confidence == "needs_semantic" for e in ents)
        assert sum(e.size() for e in ents if e.confidence == "needs_semantic") == 3
        merged = resolve(triple, semantic_merge=_merge_all)
        assert len(merged) == 1 and merged[0].size() == 3
