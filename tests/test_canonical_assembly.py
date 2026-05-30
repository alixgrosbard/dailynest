"""Live contract for the canonical merge-vs-split matcher.

These pin the #1-risk behavior: wrong-merge (lose a real item) vs visible
duplicate. Authored RED (xfail) in Phase 1; the xfail markers were removed when
canonical_assembly.group_facets_into_canonical landed and turned them green.

    group_facets_into_canonical(facets, registered_kids=frozenset()) -> list[dict]

input facet:  {facet_id, facet_type, title, date, kid, thread_id,
               event_group_id, dismissed}
output item:  {member_ids:[...], dismissed:bool, anchor_date:str, kid_slug:str}

Rules: within a thread, attach to-dos/brings/schedule-changes to the single
event (or merge title-similar facets if 0/many events — never blanket-merge a
multi-event thread); across threads merge events<->events only on same
(kid_slug, date) + the possessor/word-overlap guard; actions never merge across
threads on title alone; kid collapses to 'shared' for Family/Both/Unknown/any
name not in registered_kids; a schedule_change date-move updates the anchor,
no 2nd row; default-split on ambiguity (singleton).
"""


def _group(facets, registered_kids=frozenset()):
    from canonical_assembly import group_facets_into_canonical
    return group_facets_into_canonical(facets, registered_kids=registered_kids)


def _f(fid, ftype, title, date, kid, thread, group=None, dismissed=False):
    return {"facet_id": fid, "facet_type": ftype, "title": title, "date": date,
            "kid": kid, "thread_id": thread, "event_group_id": group,
            "dismissed": dismissed}


def test_pajama_three_facets_collapse_to_one():
    facets = [
        _f("e1", "event", "Oak Room pajama party", "2026-06-02", "Lucie", "thread-PJ"),
        _f("b1", "bring", "Coziest pajamas", "2026-06-02", "Lucie", "thread-PJ"),
        _f("s1", "schedule_change", "Early dismissal — pajama day", "2026-06-02", "Lucie", "thread-PJ"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    assert len(groups) == 1
    assert set(groups[0]["member_ids"]) == {"e1", "b1", "s1"}


def test_two_distinct_same_day_parties_stay_split():
    facets = [
        _f("e1", "event", "Aurora's birthday party", "2026-06-06", "Lucie", "thread-A"),
        _f("e2", "event", "Charlie's birthday party", "2026-06-06", "Lucie", "thread-B"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie", "jack"}))
    assert len(groups) == 2


def test_library_vs_lunch_actions_stay_split():
    facets = [
        _f("a1", "action", "Bring library books", "2026-06-02", "Family", "thread-X"),
        _f("a2", "action", "Order hot lunch", "2026-06-02", "Family", "thread-Y"),
    ]
    groups = _group(facets)
    assert len(groups) == 2


def test_all_school_event_across_two_emails_collapses():
    # Same all-school event, different threads, kid mis-attributed once.
    facets = [
        _f("e1", "event", "Field Day", "2026-06-05", "Maya", "thread-M"),
        _f("e2", "event", "Field Day", "2026-06-05", "Family", "thread-N"),
    ]
    groups = _group(facets, registered_kids=frozenset({"jack", "lucie"}))
    assert len(groups) == 1


def test_resend_preserves_dismiss():
    facets = [
        _f("a1", "action", "Submit transportation form", "2026-06-05", "Family", "thread-T", dismissed=True),
        _f("a2", "action", "Submit transportation form", "2026-06-05", "Family", "thread-T", dismissed=False),
    ]
    groups = _group(facets)
    assert len(groups) == 1
    assert groups[0]["dismissed"] is True


def test_schedule_change_moves_anchor_date_no_second_row():
    facets = [
        _f("e1", "event", "Spring concert", "2026-06-10", "Lucie", "thread-C"),
        _f("s1", "schedule_change", "Concert moved to June 12", "2026-06-12", "Lucie", "thread-C"),
    ]
    groups = _group(facets, registered_kids=frozenset({"lucie"}))
    assert len(groups) == 1
    assert groups[0]["anchor_date"] == "2026-06-12"


def test_multiday_fair_across_three_emails_collapses():
    facets = [
        _f("e1", "event", "Book Fair", "2026-06-08", "Family", "thread-F"),
        _f("b1", "bring", "Money for the book fair", "2026-06-09", "Family", "thread-F"),
        _f("a1", "action", "Volunteer at the book fair", "2026-06-10", "Family", "thread-F"),
    ]
    groups = _group(facets)
    assert len(groups) == 1
    assert set(groups[0]["member_ids"]) == {"e1", "b1", "a1"}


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


def test_determinism_same_input_same_output():
    facets = [
        _f("e1", "event", "Book Fair", "2026-06-08", "Family", "thread-F"),
        _f("b1", "bring", "Money for the book fair", "2026-06-09", "Family", "thread-F"),
        _f("a1", "action", "Volunteer at the book fair", "2026-06-10", "Family", "thread-F"),
    ]
    first = _group(facets)
    second = _group(facets)
    assert first == second
