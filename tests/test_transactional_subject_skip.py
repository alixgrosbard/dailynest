"""Tier 2.05 — vendor-agnostic retail order/shipping/receipt subject skip.

Closes the gap that let "Fanatics Order Estimated Arrival" become a digest's
first item AND subject line. High-precision transactional class: must drop every
retailer's order mail, must NEVER drop real school/camp/kid content (the cardinal
sin). Promo/sale newsletters are deliberately NOT in scope here (judge's job).
"""
import smart_scanner as s

RX = s._TRANSACTIONAL_SUBJECT_RE


def _hit(subject):
    return bool(RX.search(subject))


def test_drops_retail_order_shipping_receipt():
    for subj in [
        "Fanatics Order Estimated Arrival",
        "Your order has shipped",
        "Order Confirmation #12345",
        "FreshDirect Delivery (Order #20444337927)",   # long order number after # (regression: #\\d+ not #\\d)
        "Your Same Day CVS Photo Order Confirmation",
        "Out for delivery: your package",
        "Tracking number: 1Z999AA10123456784",
        "Your receipt from Theory",
        "Your invoice is ready",
        "Shipment confirmation",
        "Order shipped — Nike",
    ]:
        assert _hit(subj), f"should DROP: {subj!r}"


def test_never_drops_real_school_camp_kid():
    for subj in [
        "Camp Welcome Letter and Forms - register by 6/1",
        "Parent/Camper Orientation This Weekend",
        "Week 1 Start, Theme: Time Machine",       # promo, not transactional -> judge's call, not here
        "Spring Book Fair order form is due",
        "Field Day is on its way!",
        "Order your yearbook by Friday",
        "Picture Day order packets sent home",
        "First day of camp Monday",
        "RSVP to Benny's 7th Birthday Party",
        "Magnus Health: upload inhaler form",
        "Bus drop-off begins Week 1",
    ]:
        assert not _hit(subj), f"must NEVER drop real content: {subj!r}"
