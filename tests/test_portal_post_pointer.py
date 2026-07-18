"""September audit — portal-post pointer pair.

School-communication platforms (ParentSquare, ClassDojo, Seesaw, ClassTag,
TalkingPoints, Band, ...) email "Ms. Rivera posted Back-to-School Night — sign
in to view". The scanner correctly ingests these, but the actual date lives
behind a login the parser can't follow, so extraction produces NOTHING — the
email is ingested, then silently zeroed.

Fix: synthesize_portal_pointer_items emits a dateless, parent-actionable
pointer "Open <platform> to see: <post title>" for a portal email that
produced zero items AND has no date in the body. Deterministic, no AI, no date
minted. A portal email that DOES carry an in-body date is left to the normal
STEP-1 extraction path (this module tests that negative too).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import (
    synthesize_portal_pointer_items,
    _portal_platform_for_sender,
    _portal_post_title,
)


import pytest


@pytest.fixture(autouse=True)
def _pointer_flag_on(monkeypatch):
    """Principal gate 2026-07-19: the pointer ships DARK behind
    PORTAL_POST_POINTER_ENABLED. Synthesis tests opt in; the flag-off test
    below overrides this to pin the dark default."""
    monkeypatch.setenv('PORTAL_POST_POINTER_ENABLED', '1')


def _empty():
    return {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': []}


# --- sender recognition -----------------------------------------------------

def test_recognizes_portal_senders_including_subdomains():
    assert _portal_platform_for_sender(
        'ParentSquare <no-reply@notifications.parentsquare.com>')[1] == 'ParentSquare'
    assert _portal_platform_for_sender('do-not-reply@classdojo.com')[1] == 'ClassDojo'
    assert _portal_platform_for_sender('mail@seesaw.me')[1] == 'Seesaw'
    assert _portal_platform_for_sender('notify@band.us')[1] == 'Band'


def test_non_portal_sender_is_not_recognized():
    assert _portal_platform_for_sender('office@ps334.org') == (None, None)
    assert _portal_platform_for_sender('sales@oldnavy.com') == (None, None)
    assert _portal_platform_for_sender('') == (None, None)


# --- title extraction -------------------------------------------------------

def test_title_strips_posted_framing():
    assert _portal_post_title('Ms. Rivera posted Back-to-School Night') == \
        'Back-to-School Night'
    assert _portal_post_title('New post: Picture Day order forms') == \
        'Picture Day order forms'
    assert _portal_post_title('Coach Dan shared Fall soccer roster') == \
        'Fall soccer roster'


def test_title_requires_post_framing():
    # Principal gate 2026-07-19: no whole-subject fallback — chatty portal
    # mail (ClassDojo points, journal blurbs) must NOT become to-dos.
    assert _portal_post_title('Room 204 update') == ''
    assert _portal_post_title('Sadie earned 5 points this week') == ''
    assert _portal_post_title('') == ''


# --- pointer synthesis ------------------------------------------------------

def test_pointer_emitted_for_dateless_portal_post_with_zero_items():
    all_results = _empty()
    emails = [{
        'id': 'pp1',
        'sender': 'ParentSquare <no-reply@notifications.parentsquare.com>',
        'subject': 'Ms. Rivera posted Back-to-School Night',
        'body': 'Ms. Rivera posted an update. Sign in to ParentSquare to view.',
    }]
    added = synthesize_portal_pointer_items(all_results, emails)
    assert len(added) == 1
    item = added[0]
    assert item['task'] == 'Open ParentSquare to see: Back-to-School Night'
    assert item['deadline'] is None
    assert item['parent_actionable'] == 1
    assert item['_recovered_from'] == 'portal_post_pointer'
    assert item['gmail_id'] == 'pp1'
    # It was appended to the shared result list, not just returned.
    assert all_results['action_items'][-1] is item


def test_no_pointer_when_body_has_a_date():
    """Negative: a portal email WITH an explicit body date is left to STEP-1
    extraction — the pointer backstop must NOT fire."""
    all_results = _empty()
    emails = [{
        'id': 'pp2',
        'sender': 'do-not-reply@classdojo.com',
        'subject': 'Mr. Lee posted Picture Day',
        'body': 'Picture Day is September 11 at 9:00 AM. Order forms went home.',
    }]
    added = synthesize_portal_pointer_items(all_results, emails)
    assert added == []
    assert all_results['action_items'] == []


def test_no_pointer_when_email_already_produced_items():
    all_results = _empty()
    all_results['events'] = [{'gmail_id': 'pp3', 'title': 'something'}]
    emails = [{
        'id': 'pp3',
        'sender': 'mail@seesaw.me',
        'subject': 'Ms. Ortiz posted a new activity',
        'body': 'A new activity is waiting. Sign in to Seesaw.',
    }]
    added = synthesize_portal_pointer_items(all_results, emails)
    assert added == []


def test_no_pointer_for_non_portal_sender():
    all_results = _empty()
    emails = [{
        'id': 'pp4',
        'sender': 'office@ps334.org',
        'subject': 'Ms. Rivera posted Back-to-School Night',
        'body': 'See the portal for details.',  # dateless, but not a portal domain
    }]
    added = synthesize_portal_pointer_items(all_results, emails)
    assert added == []


def test_no_pointer_when_subject_has_no_post_framing():
    # Principal gate 2026-07-19: unframed or empty subjects mint NOTHING —
    # the generic fallback was the chatty-mail class through the back door.
    all_results = _empty()
    emails = [
        {'id': 'pp5', 'sender': 'notify@band.us', 'subject': '',
         'body': 'You have a new message in Band.'},
        {'id': 'pp6', 'sender': 'do-not-reply@classdojo.com',
         'subject': 'Sadie earned 5 points this week',
         'body': 'Nice work. Open the app to celebrate.'},
    ]
    added = synthesize_portal_pointer_items(all_results, emails)
    assert added == []


def test_only_one_pointer_per_email():
    all_results = _empty()
    emails = [{
        'id': 'pp6', 'sender': 'notify@konstella.com',
        'subject': 'New post: Volunteer sign-up', 'body': 'Sign in to view.',
    }]
    a1 = synthesize_portal_pointer_items(all_results, emails)
    a2 = synthesize_portal_pointer_items(all_results, emails)
    assert len(a1) == 1
    # Second run sees the produced item and adds nothing.
    assert a2 == []
