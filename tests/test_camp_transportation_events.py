"""Camp transportation reminder (2026-06-04): a bus/pickup email has no calendar
date, so synthesize ONE reminder dated to the camp's first-day anchor (shows in
the run-up + on day 1, then ages out — not daily). Deterministic backstop.

PARKED: the synthesizer is gated OFF by default (CAMP_TRANSPORT_EXTRACT) after
real data showed the anchor is unreliable + the existing parser already extracts
these emails (see memory/camp_transportation_extract_gap.md). These tests still
exercise the LOGIC by forcing the flag ON via the autouse fixture, plus one test
that asserts the default-off behavior."""
import os
import pytest
from claude_parser import _build_camp_anchors, recover_camp_transportation_events
from attribution_rules import _camp_compress


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    # The reader is parked OFF by default; force it on so the logic stays tested.
    monkeypatch.setenv('CAMP_TRANSPORT_EXTRACT', '1')

KIDS = [{'name': 'Lucie', 'camp': 'Ramapo Camp'}]
ANCHOR_EVENTS = [{'title': 'Ramapo Camp starts', 'start_time': '2026-06-29',
                  'activity_type': 'camp'}]
REAL_BODY = (
    "Here is your family's pick-up and drop-off information for the summer. "
    "Your Bus # is 13. Your Pick-Up Location is 79th St. & Columbus - NW Corner. "
    "Your approximate Pick-Up Time is 8:00 AM. Your Drop-Off Time is 4:55 PM. "
    "Lucie will go home on Mini-Day #1; drop-off 2:50 pm.")


def _email(subject="Transportation Information for Jack and Lucie Grosbard", body=REAL_BODY):
    return {'id': 't1', 'sender': 'Ramapo Camp <office@ramapocamp.com>',
            'subject': subject, 'body': body}


def test_build_anchor_from_camp_start():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    assert a[_camp_compress('Ramapo Camp')]['date'] == '2026-06-29'
    assert a[_camp_compress('Ramapo Camp')]['kids'] == 'Lucie'


def test_synthesizes_reminder_anchored_to_camp_start():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    added = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    assert len(added) == 1
    ev = added[0]
    assert ev['date'] == '2026-06-29'        # anchored to first day, not daily
    assert ev['all_day'] is True
    assert ev.get('end_date') is None        # no range -> no daily recurrence
    assert ev['child'] == 'Lucie'
    assert ev['_recovered_from'] == 'camp_transportation'
    assert '13' in ev['title']               # "Camp bus 13"
    assert '8:00' in ev['description']


def test_title_safe_against_milestone_dedup():
    # "Camp bus 13" shares <=1 word with "First Day of Ramapo Camp" so the
    # render-side 50%-overlap dedup keeps them separate.
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    ev = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)[0]
    bus_words = {w for w in ev['title'].lower().split()}
    milestone_words = {'first', 'day', 'ramapo', 'camp'}
    assert len(bus_words & milestone_words) <= 1


def test_requires_pickup_time_not_bus_mention_alone():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    body = "FYI: bus #13 assignments are now posted in the parent portal."
    added = recover_camp_transportation_events(res, [_email(body=body)], known_children=KIDS, camp_anchors=a)
    assert added == []


def test_non_transport_subject_skipped():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    added = recover_camp_transportation_events(res, [_email(subject="Weekly Newsletter")],
                                               known_children=KIDS, camp_anchors=a)
    assert added == []


def test_no_anchor_skipped():
    res = {'events': []}
    added = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors={})
    assert added == []


def test_wrong_camp_skipped():
    kids = [{'name': 'X', 'camp': 'Vega'}]
    a = _build_camp_anchors(kids, [{'title': 'Vega Camp starts', 'start_time': '2026-07-01',
                                    'activity_type': 'camp'}])
    res = {'events': []}
    added = recover_camp_transportation_events(res, [_email()], known_children=kids, camp_anchors=a)
    assert added == []


def test_idempotent_on_rerun():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    again = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    assert again == []  # already synthesized for this email


def test_off_by_default(monkeypatch):
    # PARKED: with the flag absent the synthesizer is dormant, so nothing is
    # added even when a valid transport email + anchor are present.
    monkeypatch.delenv('CAMP_TRANSPORT_EXTRACT', raising=False)
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    added = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    assert added == []
