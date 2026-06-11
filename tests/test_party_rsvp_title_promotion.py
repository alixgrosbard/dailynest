"""Party rows must LEAD with the event, not the chore (founder feedback,
2026-06-11 digest). An EVENT row titled "RSVP for Daniel's 4th Birthday
Party if you haven't done so yet" (Tomorrow, 2pm, +Calendar) must render
as "Daniel's 4th Birthday Party" with time+location details and the RSVP
nag demoted to a sub-line. A standalone RSVP TO-DO (action row) keeps its
task phrasing.
"""

import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

import logistics_grouping as lg
from database import Database
from digest_sender import DigestSender

FOUNDER_TITLE = "RSVP for Daniel's 4th Birthday Party if you haven't done so yet"


class TestRsvpPromotedPartyTitle:
    def test_founder_exact_title_promotes(self):
        assert lg.rsvp_promoted_party_title(FOUNDER_TITLE) == \
            "Daniel's 4th Birthday Party"

    def test_reply_to_invitation_shape(self):
        assert lg.rsvp_promoted_party_title(
            "Reply to Daniel's birthday party invitation") == \
            "Daniel's birthday party"

    def test_dont_forget_shape(self):
        assert lg.rsvp_promoted_party_title(
            "Don't forget to RSVP to Sarah's party") == "Sarah's party"

    def test_please_rsvp_shape(self):
        assert lg.rsvp_promoted_party_title(
            "Please RSVP for Mia's 6th bday bash") == "Mia's 6th bday bash"

    def test_curly_apostrophe(self):
        assert lg.rsvp_promoted_party_title(
            "RSVP for Daniel’s 4th Birthday Party") is not None

    def test_no_honoree_is_untouched(self):
        assert lg.rsvp_promoted_party_title("RSVP for the field trip") is None

    def test_plain_party_title_is_untouched(self):
        # Not RSVP-imperative-shaped: never rewrite a clean title.
        assert lg.rsvp_promoted_party_title("Daniel's 4th Birthday Party") is None

    def test_non_rsvp_logistics_untouched(self):
        assert lg.rsvp_promoted_party_title(
            "Bring a gift to Daniel's party") is None


class TestPartyLocation:
    def test_stored_location_field_wins(self):
        assert lg.party_location("Little Shop of Crafts",
                                 "at Somewhere Else") == "Little Shop of Crafts"

    def test_extracts_from_description(self):
        assert lg.party_location(
            "", "Join us at Little Shop of Crafts on June 12 at 2:00pm"
        ) == "Little Shop of Crafts"

    def test_clock_time_is_not_a_location(self):
        assert lg.party_location("", "The party starts at 2:00pm sharp") == ""

    def test_lowercase_phrase_is_not_a_location(self):
        assert lg.party_location("", "siblings cannot stay at the party") == ""

    def test_no_signal_returns_empty(self):
        assert lg.party_location(None, None) == ""


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/rsvp_test.db")
    uid = db.create_user("rsvp@example.com", "g-rsvp", "RSVP User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


class TestEventRowRender:
    def _event(self, **over):
        ev = {
            "title": FOUNDER_TITLE,
            "child": "Lucie",
            "date": "2026-06-12 14:00",
            "description": "Celebrate at Little Shop of Crafts with us. "
                           "Please RSVP if you haven't done so yet.",
        }
        ev.update(over)
        return ev

    def test_title_leads_with_the_party(self, sender):
        html = sender._v2_render_event_row(self._event())
        # The display title is the party phrase (apostrophe is HTML-escaped).
        assert "4th Birthday Party" in html
        assert "done so yet" not in html  # the verbose nag title is gone

    def test_subtitle_leads_with_time_and_location(self, sender):
        html = sender._v2_render_event_row(self._event())
        assert "2 pm at Little Shop of Crafts" in html

    def test_location_field_preferred(self, sender):
        html = sender._v2_render_event_row(
            self._event(location="Little Shop of Crafts",
                        description="no location in prose"))
        assert "at Little Shop of Crafts" in html

    def test_rsvp_nag_survives_as_subline(self, sender):
        html = sender._v2_render_event_row(self._event())
        assert "RSVP if you haven" in html  # the demoted nag sub-line

    def test_time_not_rendered_twice(self, sender):
        html = sender._v2_render_event_row(self._event())
        assert html.count("2 pm") == 1

    def test_no_location_keeps_normal_time_render(self, sender):
        html = sender._v2_render_event_row(
            self._event(description="Please come celebrate with us!"))
        assert "4th Birthday Party" in html
        assert "2 pm" in html

    def test_calendar_link_survives_promotion(self, sender):
        html = sender._v2_render_event_row(self._event())
        assert "+ Calendar" in html

    def test_non_rsvp_event_unchanged(self, sender):
        html = sender._v2_render_event_row(self._event(
            title="Daniel's 4th Birthday Party",
            description="Fun for everyone"))
        assert "4th Birthday Party" in html
        assert "RSVP if you haven" not in html


class TestStandaloneActionKeepsTaskPhrasing:
    def test_action_row_not_promoted(self, sender):
        html = sender._v2_render_action_row(
            {"task": FOUNDER_TITLE, "child": "Lucie",
             "deadline": "2026-06-12"})
        # The to-do keeps its imperative phrasing.
        assert "RSVP for Daniel" in html
        assert "RSVP if you haven" not in html  # no nag sub-line on actions
