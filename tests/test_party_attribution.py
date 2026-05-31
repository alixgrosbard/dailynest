"""Age-based friend-party attribution inside apply_attribution_rules.

A friend's "Nth birthday" party with a generic (Family) child is attributed to
the registered kid whose grade-age matches N — deterministic, parse-time, and
covered by the retroactive re-attribution endpoint too. Ambiguous or
no-explicit-age cases stay Family.
"""
from attribution_rules import apply_attribution_rules, _infer_party_kid

JACK_LUCIE = [
    {'name': 'Jack', 'current_grade': '1st', 'school': 'ECFS'},
    {'name': 'Lucie', 'current_grade': 'Pre-K', 'school': 'Brownstone'},
]
NO_SENDER = lambda it: None


def _run(items, kind='event', kids=JACK_LUCIE):
    apply_attribution_rules(items, kind, NO_SENDER, kids, apply_marketing=False)
    return items


def test_mia_seventh_birthday_event_to_jack():
    items = [{'title': "Mia's 7th Birthday Party", 'child': 'Family'}]
    _run(items)
    assert items[0]['child'] == 'Jack'
    assert items[0].get('_routing_source') == 'age_party'


def test_young_party_to_lucie():
    items = [{'title': "Charlie's 4th Birthday", 'child': 'Family'}]
    _run(items)
    assert items[0]['child'] == 'Lucie'


def test_rsvp_action_also_attributed():
    items = [{'task': "RSVP for Celina's 4th birthday party", 'child': 'Family'}]
    _run(items, kind='action')
    assert items[0]['child'] == 'Lucie'


def test_ambiguous_two_kids_match_stays_family():
    kids = [{'name': 'Jack', 'current_grade': '1st'}, {'name': 'Sam', 'current_grade': '2nd'}]
    items = [{'title': "Max's 7th Birthday", 'child': 'Family'}]
    _run(items, kids=kids)
    assert items[0]['child'] == 'Family'      # 1st(6-7) and 2nd(7-8) both match -> ambiguous


def test_no_explicit_age_stays_family():
    items = [{'title': "Mia's Birthday Party", 'child': 'Family'}]
    _run(items)
    assert items[0]['child'] == 'Family'


def test_already_specific_kid_untouched():
    items = [{'title': "Mia's 7th Birthday Party", 'child': 'Lucie'}]
    _run(items)
    assert items[0]['child'] == 'Lucie'        # rule only fires on a generic child


def test_all_school_wins_first_party_noops():
    # An all-school title is demoted to Family first; it isn't an "Nth birthday"
    # so the party rule no-ops and it stays Family.
    items = [{'title': "Last day of school for all grades", 'child': 'Jack'}]
    apply_attribution_rules(items, 'event', NO_SENDER, JACK_LUCIE,
                            apply_marketing=False, single_kid_school_keep=False)
    assert items[0]['child'] == 'Family'


def test_schedule_change_kind_does_not_run_party_rule():
    items = [{'change': "Mia's 7th Birthday Party", 'child': 'Family'}]
    _run(items, kind='schedule_change')
    assert items[0]['child'] == 'Family'       # party rule gated to event/action only


def test_infer_party_kid_direct():
    assert _infer_party_kid("Mia's 7th Birthday Party", JACK_LUCIE) == 'Jack'
    assert _infer_party_kid("Friday Play Club", JACK_LUCIE) is None
