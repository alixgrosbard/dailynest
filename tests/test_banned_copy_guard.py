"""Banned-copy guard for the static customer-facing surfaces.

Two house rules the audience (suburban moms) reads as tells:

  1. "sorted by kid" / "sorted by child" is banned in ALL DailyNest copy. The
     standing instruction is to lead with the do-nothing value ("read for you",
     "pulled out for you"), never the sorting mechanic. See the
     no-sorted-by-kid-phrase memory.
  2. No em-dashes in customer-facing copy, ever. The digest render path has a
     runtime softener (test_em_dash_chokepoint), but the STATIC send templates
     and marketing pages are assembled as literals and need a source guard.

This test scans the source of the surfaces a customer actually reads. It does
NOT scan code comments or internal identifiers ("per-kid" as an internal term
is fine); the banned strings here only ever appear as rendered copy.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

# Customer-facing surfaces: marketing pages, send templates, brand kit, and the
# two live rescue emails assembled in email_service.py.
_SURFACES = [
    'templates/landing.html',
    'templates/mothers_day.html',
    'templates/mothers_day_v2.html',
    'templates/emails/waitlist-confirmation.html',
    'templates/emails/waitlist-confirmation.txt',
    'static/brand/index.html',
    'templates/onboard/schedule.html',
]

_BANNED_PHRASES = ['sorted by kid', 'sorted by child']


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


@pytest.mark.parametrize('rel', _SURFACES)
def test_no_sorted_by_kid_in_static_surface(rel):
    text = _read(rel).lower()
    for phrase in _BANNED_PHRASES:
        assert phrase not in text, (
            f'{rel} contains banned copy "{phrase}" - lead with the do-nothing '
            f'value ("read for you" / "pulled out for you") instead'
        )


def test_live_rescue_emails_have_no_sorted_by_kid():
    """The abandoned-billing and incomplete-onboarding emails are the only
    lifecycle emails still sending during the CRM pause, so a banned phrase in
    them reaches real inboxes today."""
    src = _read('email_service.py')
    # Scope to the two live rescue senders (both use these body strings).
    for phrase in _BANNED_PHRASES:
        assert phrase not in src.lower(), (
            f'email_service.py contains banned copy "{phrase}"'
        )


def test_live_partner_invite_body_has_no_em_dash():
    """send_partner_invite HTML body carried a literal &mdash;. The text
    version was already clean; both must be dash-free."""
    src = _read('email_service.py')
    # Isolate the partner-invite sender so an em-dash in an unrelated (paused)
    # function doesn't mask a regression here.
    start = src.index('def send_partner_invite')
    end = src.index('\ndef ', start + 1)
    body = src[start:end]
    assert '&mdash;' not in body and '—' not in body, (
        'send_partner_invite still contains an em-dash in customer copy'
    )
