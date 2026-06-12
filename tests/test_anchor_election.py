"""Anchor-election hardening (2026-06-12 rebuild, defect: inverted anchors).

Observed in the founder's June-11/12 previews:
  * "Note: siblings cannot be accommodated..." rendered as the ITEM with the
    actual party venue as its sub-line (inverted anchor).
  * "Alternatively, mail a check..." anchored a tuition row with "Review
    statement..." nested beneath it.
  * "Add the June 12 event to your calendar" rendered as a standalone item.

The rule (shared classifier `logistics_grouping.classify_same_source_bucket`
plus every fold's anchor election):
  * A row can NEVER anchor if its title leads with a detail marker
    (Note:/Alternatively,/If you/Otherwise/Reminder:/P.S./Also,/FYI), or is
    whole-title calendar boilerplate, or is a venue placeholder ("Event
    at ...") when any non-placeholder candidate exists.
  * Anchor preference: timed event-shaped > event-shaped > actionable
    imperative with an amount/deadline (Pay/Submit/Complete) > anything
    else; placeholders only as a last resort.
  * If NO valid anchor exists, the bucket does NOT collapse — rows stay
    loose. Never invert.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from logistics_grouping import (
    classify_same_source_bucket,
    is_calendar_boilerplate_title,
    is_detail_marker_lead,
)


def _m(text, clock="", kind="event"):
    return {"text": text, "clock": clock, "kind": kind}


# ---------------------------------------------------------------------------
# detail-marker lead detection
# ---------------------------------------------------------------------------

class TestDetailMarkerLead:
    def test_observed_shapes_are_detail_markers(self):
        assert is_detail_marker_lead(
            "Note: siblings cannot be accommodated at the party")
        assert is_detail_marker_lead(
            "Alternatively, mail a check to the business office")
        assert is_detail_marker_lead("If you have any questions, call us")
        assert is_detail_marker_lead("Otherwise, no action is needed")
        assert is_detail_marker_lead("Reminder: spirit week starts Monday")
        assert is_detail_marker_lead("P.S. bring a towel")
        assert is_detail_marker_lead("Also, the gym will be closed")
        assert is_detail_marker_lead("FYI the bus leaves at 8")

    def test_real_titles_are_not_detail_markers(self):
        assert not is_detail_marker_lead("Benny's 7th Birthday Party")
        assert not is_detail_marker_lead("Spring Concert in the auditorium")
        assert not is_detail_marker_lead("Pay spring tuition by June 15")
        assert not is_detail_marker_lead("Field trip to the science museum")
        # 'Noted speaker series' must not trip the 'Note:' marker.
        assert not is_detail_marker_lead("Noted speaker series kickoff")
        assert not is_detail_marker_lead("")
        assert not is_detail_marker_lead(None)


class TestCalendarBoilerplateTitle:
    def test_whole_title_boilerplate(self):
        assert is_calendar_boilerplate_title(
            "Add the June 12 event to your calendar")
        assert is_calendar_boilerplate_title(
            "Add event on Fri. Jun. 12 at 2:00pm EDT to your calendar")
        assert is_calendar_boilerplate_title("Going? Yes/No/Maybe")

    def test_real_titles_survive(self):
        assert not is_calendar_boilerplate_title("Benny's 7th Birthday Party")
        assert not is_calendar_boilerplate_title(
            "Add Lucie to the carpool list for the June 12 field trip")
        assert not is_calendar_boilerplate_title("")
        assert not is_calendar_boilerplate_title(None)


# ---------------------------------------------------------------------------
# classifier anchor election
# ---------------------------------------------------------------------------

class TestClassifierAnchorElection:
    def test_benny_trio_never_anchors_on_the_note(self):
        """The exact observed Benny shape: venue placeholder (timed event) +
        siblings note + drop-off instruction. The note can never anchor; the
        bucket is still one thing."""
        members = [
            _m("Event at The Dalton School - PE Center, 200 E 87th St",
               clock="14:00", kind="event"),
            _m("Note: siblings cannot be accommodated at the party",
               kind="action"),
            _m("Drop off Benny at the PE Center entrance", kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is True
        assert cls["anchor"] != 1, "the Note: row must never anchor"

    def test_trp_pile_anchors_on_the_pay_row(self):
        """The TRP instruction pile: the actionable imperative with an
        amount/deadline anchors; 'Alternatively, ...' never does."""
        members = [
            _m("Alternatively, mail a check to the business office",
               kind="action"),
            _m("Review your tuition insurance statement", kind="action"),
            _m("Pay the Tuition Refund Plan charge of $640 by June 15",
               kind="action"),
            _m("Take no action to keep the coverage", kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is True
        assert cls["anchor"] == 2, "the Pay row with $/deadline must anchor"

    def test_all_detail_markers_never_collapse(self):
        """No valid anchor anywhere: the bucket does NOT collapse — rows
        stay loose, never inverted."""
        members = [
            _m("Note: siblings cannot be accommodated", kind="action"),
            _m("Alternatively, mail a check", kind="action"),
            _m("If you have any questions, call the office", kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is False
        assert cls["anchors"] == []
        assert sorted(cls["loose"]) == [0, 1, 2]

    def test_calendar_boilerplate_title_never_anchors(self):
        members = [
            _m("Add the June 12 event to your calendar", clock="14:00",
               kind="event"),
            _m("Pack a swimsuit and towel", kind="action"),
            _m("Bring sunscreen for the trip", kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        if cls["one_thing"]:
            assert cls["anchor"] != 0, "boilerplate title must never anchor"
        else:
            assert 0 not in cls["anchors"]

    def test_placeholder_is_last_resort_anchor(self):
        """Venue placeholder + detail markers only: the placeholder anchors
        (promoted via description downstream) rather than the note."""
        members = [
            _m("Event at The Dalton School - PE Center", clock="14:00",
               kind="event"),
            _m("Note: siblings cannot be accommodated at the party",
               kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is True
        assert cls["anchor"] == 0

    def test_real_event_beats_placeholder(self):
        members = [
            _m("Event at The Dalton School - PE Center", clock="14:00",
               kind="event"),
            _m("Benny's 7th Birthday Party", clock="14:00", kind="event"),
            _m("Wear party shoes", kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is True
        assert cls["anchor"] == 1

    def test_timed_event_beats_untimed_restatement(self):
        members = [
            _m("Spring Concert", kind="event"),
            _m("Spring Concert in the auditorium", clock="18:00",
               kind="event"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is True
        assert cls["anchor"] == 1

    def test_detail_marker_never_an_anchor_in_distinct_pile(self):
        """In a distinct-events pile, a detail-marker row attaches or stays
        loose — it is never one of the full-row anchors."""
        members = [
            _m("Bake sale table opens at the gym entrance", kind="event"),
            _m("Dunk tank fundraiser behind the cafeteria", kind="event"),
            _m("Alternatively, mail a check to the business office",
               kind="action"),
            _m("Raffle drawing on the main stage", kind="event"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is False
        assert 2 not in cls["anchors"]

    def test_all_instruction_bucket_still_collapses(self):
        """Plain instructions are 'anything else' tier: still a valid
        last-tier anchor, so the shipped camp-prep collapse behavior is
        preserved."""
        members = [
            _m("Send in the signed waiver form", kind="action"),
            _m("Pack a towel and extra socks", kind="action"),
            _m("Bring a labeled water bottle", kind="action"),
            _m("Wear sneakers for the field", kind="action"),
        ]
        cls = classify_same_source_bucket(members)
        assert cls["one_thing"] is True
        assert cls["anchor"] == 0
