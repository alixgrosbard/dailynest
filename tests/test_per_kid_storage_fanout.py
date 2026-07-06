"""CM-2 — per-kid fan-out at the per-kid storage sites.

A comma-joined child_name ('Lucie,Jack') was stored verbatim, but every per-kid
reader matches on exact child_name = ?, so the row appeared under NEITHER kid.
The write side now fans a comma value into one row per kid (first name):
  - save_history_items    -> child_history (timeline)
  - upsert_extracted_entity -> extracted_entities (Layer-3 routing prior)
  - update_kid_profile    -> kid_profiles
  - learned_patterns.kid_match_for -> shared 'family' bucket, not 'unattached'
Single-kid values are unchanged.
"""
import learned_patterns as lp


def _user_with_kids(db, kids=('Lucie', 'Jack')):
    uid = db.create_user('parent@example.com', 'g-cm2', 'Parent')
    for k in kids:
        db.add_child(uid, k)
    return uid


# ---- save_history_items ----------------------------------------------------

def test_history_comma_value_lands_under_both_kids(temp_db):
    uid = _user_with_kids(temp_db)
    temp_db.save_history_items(uid, {
        'events': [{'title': 'Water Day', 'child': 'Lucie,Jack',
                    'date': '2026-07-11'}],
    })
    lucie = temp_db.get_child_history(uid, child_name='Lucie')
    jack = temp_db.get_child_history(uid, child_name='Jack')
    assert [r['title'] for r in lucie] == ['Water Day']
    assert [r['title'] for r in jack] == ['Water Day']


def test_history_single_kid_unchanged(temp_db):
    uid = _user_with_kids(temp_db)
    temp_db.save_history_items(uid, {
        'events': [{'title': 'Recital', 'child': 'Lucie', 'date': '2026-07-11'}],
    })
    assert len(temp_db.get_child_history(uid, child_name='Lucie')) == 1
    assert temp_db.get_child_history(uid, child_name='Jack') == []


def test_history_per_kid_dedup_still_works(temp_db):
    uid = _user_with_kids(temp_db)
    data = {'events': [{'title': 'Water Day', 'child': 'Lucie,Jack',
                        'date': '2026-07-11'}]}
    temp_db.save_history_items(uid, data)
    temp_db.save_history_items(uid, data)  # re-run: must not double
    assert len(temp_db.get_child_history(uid, child_name='Lucie')) == 1
    assert len(temp_db.get_child_history(uid, child_name='Jack')) == 1


# ---- upsert_extracted_entity ----------------------------------------------

def test_entity_comma_value_lands_under_both_kids(temp_db):
    uid = _user_with_kids(temp_db)
    temp_db.upsert_extracted_entity(uid, 'Lucie,Jack', 'person', 'Coach Mike')
    lucie = temp_db.list_entities_for_child(uid, 'Lucie')
    jack = temp_db.list_entities_for_child(uid, 'Jack')
    assert [e['name'] for e in lucie] == ['Coach Mike']
    assert [e['name'] for e in jack] == ['Coach Mike']
    # No 'Lucie,Jack' fragment bucket left behind.
    assert temp_db.list_entities_for_child(uid, 'Lucie,Jack') == []


def test_entity_single_kid_unchanged(temp_db):
    uid = _user_with_kids(temp_db)
    temp_db.upsert_extracted_entity(uid, 'Lucie', 'person', 'Coach Mike')
    assert len(temp_db.list_entities_for_child(uid, 'Lucie')) == 1
    assert temp_db.list_entities_for_child(uid, 'Jack') == []


# ---- update_kid_profile ----------------------------------------------------

def test_profile_comma_value_lands_under_both_kids(temp_db):
    uid = _user_with_kids(temp_db)
    temp_db.update_kid_profile(uid, 'Lucie,Jack', school='Oak Elementary')
    assert temp_db.get_kid_profile(uid, 'Lucie')['current_school'] == 'Oak Elementary'
    assert temp_db.get_kid_profile(uid, 'Jack')['current_school'] == 'Oak Elementary'
    assert temp_db.get_kid_profile(uid, 'Lucie,Jack') is None


def test_profile_single_kid_unchanged(temp_db):
    uid = _user_with_kids(temp_db)
    temp_db.update_kid_profile(uid, 'Lucie', school='Oak Elementary')
    assert temp_db.get_kid_profile(uid, 'Lucie')['current_school'] == 'Oak Elementary'
    assert temp_db.get_kid_profile(uid, 'Jack') is None


# ---- learned_patterns.kid_match_for ---------------------------------------

def _ctx():
    return {'children': [{'id': 'c1', 'name': 'Lucie'},
                         {'id': 'c2', 'name': 'Jack'}]}


def test_kid_match_comma_value_is_family_not_unattached():
    val, label = lp.kid_match_for({'child_name': 'Lucie,Jack'}, _ctx())
    assert val == 'family'
    assert label == "Events not tied to a specific kid"


def test_kid_match_single_kid_unchanged():
    val, label = lp.kid_match_for({'child_name': 'Lucie'}, _ctx())
    assert val == 'kid:c1'
    assert label == 'Events for Lucie'


def test_kid_match_unknown_single_name_still_unattached():
    val, label = lp.kid_match_for({'child_name': 'Zebediah'}, _ctx())
    assert val == 'unattached'
    assert label is None
