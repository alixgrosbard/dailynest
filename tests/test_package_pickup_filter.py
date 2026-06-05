"""Building/mailroom package-pickup notices (BuildingLink-style) are household
logistics, not kid/school/camp events — deterministic_verdict drops them, but
only when a retrieve-verb sits next to 'package/parcel' AND a delivery
corroborator is present, so legitimate 'pickup' phrasing survives."""
from family_filters import deterministic_verdict


def _v(title):
    return deterministic_verdict({'title': title, 'child': 'Family'}, 'event')


def test_drops_real_building_package_pickups():
    assert _v("Pick up FedEx/Amazon packages from building lobby at 300 West End Ave, "
              "Unit 7A (Tracking: O0000056158)") == 'drop'
    assert _v("Pick up USPS package (tracking O0000056161, description: 9808 MJK FINDS) "
              "from 300 West End Ave lobby") == 'drop'
    assert _v("Pick up Amazon package (tracking O0000056176) from 300 West End Ave lobby") == 'drop'


def test_keeps_legitimate_pickups_and_packages():
    # 'pickup' without 'package', or 'package' without a retrieve-verb+corroborator.
    assert _v("Camp Vega luggage pickup") != 'drop'
    assert _v("Cupcake pickup") != 'drop'
    assert _v("Pick up Addie from camp at 3pm") != 'drop'
    assert _v("Welcome package from the front office") != 'drop'
    assert _v("Pick up your camper at 4pm") != 'drop'
    # a package mention with no retrieve verb (e.g. a camp 'welcome packet')
    assert _v("2026 Welcome Packet is ready") != 'drop'
