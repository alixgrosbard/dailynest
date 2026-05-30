"""RED contract for the Phase 2 canonical merge-vs-split matcher.

All tests are xfail(strict=True): canonical_assembly.group_facets_into_canonical
does not exist yet. When Phase 2 implements it and these pass, pytest turns
XPASS into a hard failure, forcing whoever lands Phase 2 to consciously remove
the markers. Import the module INSIDE each test (via _group) so the absence is
captured as the expected failure, not a collection error.

These pin the #1-risk behavior: wrong-merge (lose a real item) vs visible
duplicate. The contract (Phase 2 must satisfy):

    group_facets_into_canonical(facets, registered_kids=frozenset()) -> list[dict]

input facet:  {facet_id, facet_type, title, date, kid, thread_id,
               event_group_id, dismissed}
output item:  {member_ids:[...], dismissed:bool, anchor_date:str, kid_slug:str}

Rules (spec section 2): merge events<->events only when same (kid_slug,
anchor_date) AND titles pass the existing similarity/possessor/grade guards;
attach cross-facet (action/bring/schedule_change -> event) only via shared
thread_id or event_group_id (date-independent); everything else is a singleton
(default split); kid collapses to 'shared' for Family/Both/Unknown/any name not
in registered_kids; a schedule_change date-move updates the anchor, no 2nd row.
"""
import pytest

_REASON = ("Phase 2 contract: canonical_assembly.group_facets_into_canonical not "
           "yet implemented. Pins merge-vs-split; default-split on ambiguity.")


def _group(facets, registered_kids=frozenset()):
    from canonical_assembly import group_facets_into_canonical
    return group_facets_into_canonical(facets, registered_kids=registered_kids)


def _f(fid, ftype, title, date, kid, thread, group=None, dismissed=False):
    return {"facet_id": fid, "facet_type": ftype, "title": title, "date": date,
            "kid": kid, "thread_id": thread, "event_group_id": group,
            "dismissed": dismissed}


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_pajama_three_facets_collapse_to_one():
    facets = [
        _f("e1", "event", "Oak Room pajama party", "2026-06-02", "Lucie", "thread-PJ"),
        _f("b1", "bring", "Coziest pajamas", "2026-06-02", "Lucie", "thread-PJ"),
        _f("s1", "schedule_change", "Early dismissal — pajama day", "2026-06-02", "Lucie", "thread-PJ"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    assert len(groups) == 1
    assert set(groups[0]["member_ids"]) == {"e1", "b1", "s1"}


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_two_distinct_same_day_parties_stay_split():
    facets = [
        _f("e1", "event", "Aurora's birthday party", "2026-06-06", "Lucie", "thread-A"),
        _f("e2", "event", "Charlie's birthday party", "2026-06-06", "Lucie", "thread-B"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    assert len(groups) == 2


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_library_vs_lunch_actions_stay_split():
    facets = [
        _f("a1", "action", "Bring library books", "2026-06-02", "Family", "thread-X"),
        _f("a2", "action", "Order hot lunch", "2026-06-02", "Family", "thread-Y"),
    ]
    groups = _group(facets)
    assert len(groups) == 2


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_all_school_event_across_two_emails_collapses():
    # Same all-school event, different threads, kid mis-attributed once.
    facets = [
        _f("e1", "event", "Field Day", "2026-06-05", "Maya", "thread-M"),
        _f("e2", "event", "Field Day", "2026-06-05", "Family", "thread-N"),
    ]
    groups = _group(facets, registered_kids=frozenset({"jack", "lucie"}))
    assert len(groups) == 1


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_resend_preserves_dismiss():
    facets = [
        _f("a1", "action", "Submit transportation form", "2026-06-05", "Family", "thread-T", dismissed=True),
        _f("a2", "action", "Submit transportation form", "2026-06-05", "Family", "thread-T", dismissed=False),
    ]
    groups = _group(facets)
    assert len(groups) == 1
    assert groups[0]["dismissed"] is True


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_schedule_change_moves_anchor_date_no_second_row():
    facets = [
        _f("e1", "event", "Spring concert", "2026-06-10", "Lucie", "thread-C"),
        _f("s1", "schedule_change", "Concert moved to June 12", "2026-06-12", "Lucie", "thread-C"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie"}))
    assert len(groups) == 1
    assert groups[0]["anchor_date"] == "2026-06-12"


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_multiday_fair_across_three_emails_collapses():
    facets = [
        _f("e1", "event", "Book Fair", "2026-06-08", "Family", "thread-F"),
        _f("b1", "bring", "Money for the book fair", "2026-06-09", "Family", "thread-F"),
        _f("a1", "action", "Volunteer at the book fair", "2026-06-10", "Family", "thread-F"),
    ]
    groups = _group(facets)
    assert len(groups) == 1
    assert set(groups[0]["member_ids"]) == {"e1", "b1", "a1"}


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_coverage_invariant_every_facet_in_exactly_one_group():
    facets = [
        _f("e1", "event", "Oak Room pajama party", "2026-06-02", "Lucie", "thread-PJ"),
        _f("b1", "bring", "Coziest pajamas", "2026-06-02", "Lucie", "thread-PJ"),
        _f("s1", "schedule_change", "Early dismissal", "2026-06-02", "Lucie", "thread-PJ"),
        _f("a1", "action", "Order hot lunch", "2026-06-02", "Family", "thread-Y"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    seen = [mid for g in groups for mid in g["member_ids"]]
    assert sorted(seen) == ["a1", "b1", "e1", "s1"]       # all present
    assert len(seen) == len(set(seen))                     # none duplicated


@pytest.mark.xfail(strict=True, reason=_REASON)
def test_determinism_same_input_same_output():
    facets = [
        _f("e1", "event", "Book Fair", "2026-06-08", "Family", "thread-F"),
        _f("b1", "bring", "Money for the book fair", "2026-06-09", "Family", "thread-F"),
        _f("a1", "action", "Volunteer at the book fair", "2026-06-10", "Family", "thread-F"),
    ]
    first = _group(facets)
    second = _group(facets)
    assert first == second
