"""Lobby package-pickup notices must not surface in the Hidden box (2026-06-05).

The to-do query (get_open_action_items) already drops BuildingLink-style package
pickups, but they were still hidden_at and so appeared in the digest's "We hid N
items" Hidden box. Founder: don't pick these up at all. Apply the SAME
high-precision filter (is_package_pickup_noise) to the Hidden-box query so they
disappear everywhere -- including for items already stored. The camp shipment
(ShipCamps luggage) is NOT a package/parcel notice and stays.
"""
import uuid


def test_hidden_box_excludes_lobby_package_pickup(temp_db):
    uid = temp_db.create_user('pkg@x.com', 'g-pkg', 'P')
    # A genuine lobby package pickup (carrier + tracking) -> hidden.
    a1 = str(uuid.uuid4())
    temp_db.add_action_item(item_id=a1, user_id=uid, item_type='action',
                            task='Pick up your FedEx package in the lobby (tracking 778899001122)',
                            child_name='Family')
    temp_db.mark_action_hidden(uid, a1, 'family_noise')
    # A normal hidden item (should still show in the Hidden box).
    a2 = str(uuid.uuid4())
    temp_db.add_action_item(item_id=a2, user_id=uid, item_type='action',
                            task='RSVP to the spring concert', child_name='Family')
    temp_db.mark_action_hidden(uid, a2, 'family_noise')
    # A camp shipment (NOT a package/parcel notice) -> must STILL show if hidden.
    a3 = str(uuid.uuid4())
    temp_db.add_action_item(item_id=a3, user_id=uid, item_type='action',
                            task="Prepare Addie's 2 ShipCamps oversized bags for carrier pickup",
                            child_name='Addie')
    temp_db.mark_action_hidden(uid, a3, 'family_noise')

    hidden = temp_db.get_hidden_items_for_user_since(uid, '2000-01-01')
    tasks = [a['task'] for a in hidden['actions']]
    assert not any('FedEx package' in t for t in tasks)   # lobby pickup gone
    assert any('spring concert' in t for t in tasks)      # normal hidden item stays
    assert any('ShipCamps' in t for t in tasks)           # camp shipment NOT filtered
