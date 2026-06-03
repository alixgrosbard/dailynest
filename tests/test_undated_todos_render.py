"""Fix #4: undated standing to-dos (party RSVPs, forms with no due date) must
render INSIDE the digest. Previously they matched no v3 sub-bucket and showed
nowhere. They surface via the existing 'Ongoing' per-row label, fed into a new
'Ongoing' section. (No separate to-do list — inside the email.)
"""
from digest_sender import DigestSender


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def test_undated_action_renders_with_ongoing_label():
    html = _sender()._v2_render_sorted_rows(
        [{'task': "RSVP to Russell's 7th Birthday Party", 'child': 'Family', 'deadline': None}],
        [],
    )
    assert "RSVP to Russell" in html
    assert "Ongoing" in html


def test_undated_action_does_not_crash_sort_with_dated_mix():
    # Undated sorts last (key '9999'); a mixed list must still render both.
    html = _sender()._v2_render_sorted_rows(
        [
            {'task': "Sign the field-trip form", 'child': 'Family', 'deadline': None},
            {'task': "Pay book-fair money", 'child': 'Jack', 'deadline': '2026-06-05'},
        ],
        [],
    )
    assert "Sign the field-trip form" in html
    assert "Pay book-fair money" in html
