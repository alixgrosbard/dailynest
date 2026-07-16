"""Host-note description veto (founder anchor 2026-07-16, HOSTNOTE_DESC_GUARD).

Layer 2 of the belt-and-suspenders fix for the class: invitation-service emails
(Paperless Post / Evite / ...) carry a freeform host message; a casual fragment
("Omg golf cart riding??") must never become the event's rendered description.

Founder anchor: 'Omg golf cart riding??' is vetoed; 'Bring a towel and
sunscreen. RSVP by July 20' survives.

These guard:
- veto positives (casual host-note signatures on an invitation sender)
- veto negatives (logistics text survives)
- flag OFF = no-op
- non-invitation senders are untouched
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import hostnote_guard  # noqa: E402

PAPERLESS = 'Paperless Post <no-reply@paperlesspost.com>'
EVITE = 'Evite <invitations@evite.com>'
SCHOOL = 'Ms. Rivera <teacher@ps234.edu>'


def _on(monkeypatch=None):
    os.environ['HOSTNOTE_DESC_GUARD'] = '1'


def _off():
    os.environ.pop('HOSTNOTE_DESC_GUARD', None)


def teardown_function(_):
    _off()


# ---- The founder anchor, both directions ---------------------------------

def test_anchor_host_note_is_vetoed():
    _on()
    assert hostnote_guard.veto_host_note_description(
        'Omg golf cart riding??', PAPERLESS) is True


def test_anchor_logistics_survives():
    _on()
    assert hostnote_guard.veto_host_note_description(
        'Bring a towel and sunscreen. RSVP by July 20', PAPERLESS) is False


# ---- Veto positives (casual signatures) ----------------------------------

def test_leading_interjection_vetoed():
    _on()
    for txt in ('Yay it is finally happening',
                'Woohoo see the crew',
                'Aww we love you all',
                'Haha this is going to be wild'):
        assert hostnote_guard.veto_host_note_description(txt, PAPERLESS) is True, txt


def test_double_terminal_vetoed():
    _on()
    assert hostnote_guard.veto_host_note_description(
        'So excited for the party!!', EVITE) is True


def test_second_person_chat_vetoed():
    _on()
    assert hostnote_guard.veto_host_note_description(
        "Can't wait to see you there", PAPERLESS) is True


def test_short_exclamation_vetoed():
    _on()
    assert hostnote_guard.veto_host_note_description('Party time!', PAPERLESS) is True


def test_emoji_only_vetoed():
    _on()
    assert hostnote_guard.veto_host_note_description('\U0001F389\U0001F388', PAPERLESS) is True


# ---- Veto negatives (logistics / real info survives) ---------------------

def test_address_survives():
    _on()
    assert hostnote_guard.veto_host_note_description(
        '12 Ocean Drive, gate code 4432', PAPERLESS) is False


def test_wear_bring_survives():
    _on()
    assert hostnote_guard.veto_host_note_description(
        'Wear something you can swim in', PAPERLESS) is False


def test_excited_but_with_logistics_survives():
    """Tone AND logistics together -> keep. Precision guard wins."""
    _on()
    assert hostnote_guard.veto_host_note_description(
        'So excited!! Drop-off at 2pm, pickup at 5', PAPERLESS) is False


def test_time_survives():
    _on()
    assert hostnote_guard.veto_host_note_description(
        'Doors open at noon', PAPERLESS) is False


def test_plain_sentence_survives():
    """A neutral, non-casual, non-logistics description is not a host note."""
    _on()
    assert hostnote_guard.veto_host_note_description(
        'Lucie is turning seven this summer', PAPERLESS) is False


# ---- Flag OFF = no-op -----------------------------------------------------

def test_flag_off_is_noop():
    _off()
    assert hostnote_guard.veto_host_note_description(
        'Omg golf cart riding??', PAPERLESS) is False


# ---- Non-invitation senders untouched ------------------------------------

def test_non_invitation_sender_untouched():
    _on()
    # Same casual text from a school sender is NOT vetoed — the class fix is
    # scoped to invitation services only.
    assert hostnote_guard.veto_host_note_description(
        'Omg golf cart riding??', SCHOOL) is False


def test_empty_sender_untouched():
    _on()
    assert hostnote_guard.veto_host_note_description(
        'Omg golf cart riding??', '') is False


# ---- Empty / malformed description ----------------------------------------

def test_empty_description_never_vetoed():
    _on()
    assert hostnote_guard.veto_host_note_description('', PAPERLESS) is False
    assert hostnote_guard.veto_host_note_description(None, PAPERLESS) is False


def test_non_string_description_fail_open():
    _on()
    assert hostnote_guard.veto_host_note_description({'x': 1}, PAPERLESS) is False


# ---- Sender detection helper ---------------------------------------------

def test_is_invitation_sender():
    assert hostnote_guard.is_invitation_sender(PAPERLESS) is True
    assert hostnote_guard.is_invitation_sender(EVITE) is True
    assert hostnote_guard.is_invitation_sender(SCHOOL) is False
    assert hostnote_guard.is_invitation_sender('') is False
    assert hostnote_guard.is_invitation_sender(None) is False
