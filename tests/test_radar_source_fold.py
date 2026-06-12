"""Radar brief — GENERAL same-source same-day grouping (2026-06-12).

The new engine's mirror of production's `_v2_fold_same_source_day`: when
>= 4 rows in Today / Tomorrow / Rest of this week share one day AND one
`_source_gmail_id`, they render as ONE group row (the transport-group
pattern: full member sub-blocks, descriptions/facets/See-email kept,
nothing dropped). Two distinct party honorees never ride in one group.
Pure + deterministic, presentation-only.
"""
import copy
from datetime import date

import radar_brief as rb


TODAY = date(2026, 6, 11)            # Thursday


def _item(i, day="2026-06-11", src="msg-1", title=None, **extra):
    return dict({
        "item_id": f"it{i}",
        "kind": "dated",
        "status": "active",
        "title": title or f"Distinct fair station number {i} entirely",
        "date": day,
        "kids": ["Jack"],
        "facets": [],
        "_source_gmail_id": src,
    }, **extra)


def test_four_same_day_same_source_rows_render_as_one_group():
    items = [_item(i) for i in range(4)]
    out = rb.build_brief(items, TODAY)
    html = out["html"]
    assert "4 updates from one email" in html
    for i in range(4):
        assert f"Distinct fair station number {i} entirely" in html


def test_three_rows_do_not_group():
    items = [_item(i) for i in range(3)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "updates from one email" not in html


def test_different_sources_never_group():
    items = [_item(i, src=f"msg-{i}") for i in range(5)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "updates from one email" not in html


def test_different_days_never_group():
    # 3 today + 3 tomorrow from one email: neither day reaches 4.
    items = ([_item(i) for i in range(3)]
             + [_item(i + 10, day="2026-06-12") for i in range(3)])
    html = rb.build_brief(items, TODAY)["html"]
    assert "updates from one email" not in html


def test_groups_in_tomorrow_and_rest_of_week_sections():
    items = ([_item(i, day="2026-06-12") for i in range(4)]
             + [_item(i + 10, day="2026-06-13", src="msg-2")
                for i in range(4)])
    html = rb.build_brief(items, TODAY)["html"]
    assert html.count("4 updates from one email") == 2


def test_coming_up_rows_do_not_group():
    items = [_item(i, day="2026-06-25") for i in range(5)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "updates from one email" not in html


def test_camp_named_group_label_uses_the_camp():
    items = [_item(i, title=f"Camp Ramapo station number {i} entirely")
             for i in range(4)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "Camp Ramapo: 4 updates" in html


def test_two_honorees_stay_loose_rest_groups():
    items = [_item(i) for i in range(4)] + [
        _item(20, title="Pick up cake for Mia's birthday party"),
        _item(21, title="RSVP for Noah's birthday party"),
    ]
    html = rb.build_brief(items, TODAY)["html"]
    assert "4 updates from one email" in html
    # The honoree rows render loose (their titles still present).
    assert "Mia" in html and "Noah" in html


def test_group_members_keep_descriptions_and_see_email():
    items = [_item(i, description=f"Detail line number {i} here")
             for i in range(4)]
    out = rb.build_brief(items, TODAY, user_id="u1")
    html = out["html"]
    assert "4 updates from one email" in html
    for i in range(4):
        assert f"Detail line number {i} here" in html
    assert html.count("See email") == 4    # one per member, none on the group


def test_transport_group_takes_precedence():
    # 2 transport rows + 2 plain rows, all one email: transport grouping
    # claims its rows first; the remaining 2 are under the threshold.
    items = [
        _item(0, title="Bus pickup at 79th St for Jack", time="8:00"),
        _item(1, title="Drop-off at the gym door", time="8:30"),
        _item(2), _item(3),
    ]
    html = rb.build_brief(items, TODAY)["html"]
    assert "pickups &amp; drop-offs" in html   # the transport group (escaped)
    assert "updates from one email" not in html


def test_pure_input_not_mutated_and_deterministic():
    items = [_item(i) for i in range(4)]
    snapshot = copy.deepcopy(items)
    out1 = rb.build_brief(items, TODAY)
    out2 = rb.build_brief(items, TODAY)
    assert items == snapshot
    assert out1["html"] == out2["html"]


def test_no_em_dashes_in_group_output():
    items = [_item(i) for i in range(4)]
    items[0]["title"] = "Station zero entirely — with a dash"
    html = rb.build_brief(items, TODAY)["html"]
    assert "—" not in html
