"""FIX 2a — packing/gear/clothing-prep must never lead the subject/preheader.

Founder 2026-07-06: 'rain jacket led the subject'. Even when the parser types a
gear/prep instruction as an event, it is body content, not a headline. The
_subject_lead_blocked veto (shared by the subject-lead lever + the preheader
picker) skips it for the next eligible candidate. Pure veto, no flag.
"""
from digest_sender import DigestSender


def _ds():
    return DigestSender.__new__(DigestSender)


def _blocked(text):
    return _ds()._subject_lead_blocked(text, {})


GEAR = [
    'Send child to camp wearing a name-labeled rain jacket',
    'Pack 2 towels in a disposable bag',
    'Bring a labeled water bottle',
    'Wear green on Thursday',
    'Dress your child in a bathing suit',
    'Label all belongings',
    'Apply sunscreen before camp',
    'Name-tag every item',
]

EVENTS = [
    'Favorite Team Day',
    'Field Day',
    'Water Day',
    'Recital',
    'Picture Day',
    'Spring Concert',
    'Soccer practice at 4pm',
    'Camp Ramapo Picnic',
]


def test_gear_instructions_are_vetoed():
    for t in GEAR:
        assert _blocked(t), f"gear lead should be vetoed: {t!r}"


def test_normal_events_are_not_vetoed():
    for t in EVENTS:
        assert not _blocked(t), f"normal event wrongly vetoed: {t!r}"


def test_rain_jacket_typed_as_event_still_vetoed():
    # The exact founder shape — a prep instruction stored as an event title.
    ev = {'title': 'Send child to camp wearing a name-labeled rain jacket',
          'date': '2026-07-09', 'child': 'Ari'}
    assert _ds()._subject_lead_blocked(ev['title'], ev)


def test_empty_is_blocked():
    assert _blocked('')  # nothing to lead with


def test_sign_up_confirmation_never_leads_the_inbox():
    assert _blocked('Sign Up Confirmation') is True
    assert _blocked('Signup Confirmation') is True
    ev = {'title': 'Sign Up Confirmation',
          'date': '2026-08-23',
          'description': 'Bring the halftime snack to the game.'}
    assert _ds()._subject_lead_blocked(ev['title'], ev) is True
    assert _blocked('Picture Day') is False
    assert _blocked('TCC 8U Green: Halftime Snack Duty') is False
