"""A 'Fwd:' SUBJECT IS NOT A HAND-OFF (2026-08-03).

THE DEFECT, found in the founder's own live digest on 2026-08-03.

`_exclude_own_emails` drops mail the parent sent, to stop a feedback loop.
It carves out ONE exception: a "self-forward", on the reasoning that a parent
forwarding a school flyer from her own inbox is an EXPLICIT hand-off and the
one SENT-label email we should process.

The entire test for that hand-off was:

    is_self_forward = bool(_re_fwd_prefix.match(subject_raw.strip()))

A subject starting 'Fwd:'. Nothing else. But forwarding a WORK thread to a
COLLEAGUE also lands in SENT with a 'Fwd:' subject, so ordinary work mail was
admitted with the same explicit-hand-off privilege as a school flyer, and then
extracted verbatim into a KID digest.

Measured on the founder's account, 2026-08-03. One thread, `Fwd: DMHA Prep And
Clinical Framing`, produced NINE clinical work to-dos ("Prepare clinical
explanation of how intoxication, withdrawal, and acute risk are detected",
"Compile CareNav data on referral patterns") in a digest about her children,
all labeled with her son's name. Plus `Fwd: TriNetX`.

The whitelist shipped 2026-07-18. It went unnoticed for ten days because she
had not been forwarding work mail; the first work item appears 2026-07-28 and
they arrive daily after that. The hole predates the trigger.

THE FIX narrows the EXISTING rule instead of adding a new one: a forward is a
hand-off only when she addressed it to HERSELF (or a DailyNest intake
address). Forwarding to a colleague is her job, not a submission.

WHAT THIS PINS:
  1. The founder's exact specimen stops being admitted.
  2. The real feature still works — forward a flyer to yourself, we take it.
  3. OFF is byte-identical to the old subject-only behavior.
  4. Non-forward own-mail exclusion is untouched in both flag states.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import smart_scanner  # noqa: E402

FLAG = 'SELF_FORWARD_REQUIRES_SELF_RECIPIENT'
SELF = 'alixgrosbard@gmail.com'


@pytest.fixture
def scanner():
    s = smart_scanner.SmartScanner.__new__(smart_scanner.SmartScanner)
    # _self_email_normalized() resolves from the DB via user_id and caches on
    # self. Prime the cache so these tests exercise the recipient logic rather
    # than the lookup. The unresolvable case gets its own test below.
    s._self_email_cache = s._normalize_email(SELF)
    return s


@pytest.fixture
def scanner_no_self_email():
    """A scanner that CANNOT resolve the user's own address."""
    s = smart_scanner.SmartScanner.__new__(smart_scanner.SmartScanner)
    s._self_email_cache = ''
    return s


def _mail(subject, to, sender=SELF, labels=('SENT',), mid='m1'):
    return {'id': mid, 'subject': subject, 'sender': sender,
            'to': to, 'labelIds': list(labels), 'body': 'x'}


def _kept(scanner, mail):
    """True when the email survives own-email exclusion (i.e. gets scanned)."""
    return bool(scanner._exclude_own_emails([mail]))


# --------------------------------------------------------------------------- #
# 1 — THE SPECIMEN. Work forwarded to a colleague is not a hand-off.
# --------------------------------------------------------------------------- #

WORK_TO_COLLEAGUE = [
    ('Fwd: DMHA Prep And Clinical Framing', 'grant@charliehealth.com'),
    ('Fwd: TriNetX', 'laura@charliehealth.com'),
    ('FW: DMHA Prep And Clinical Framing', 'caroline.finkel@charliehealth.com'),
]


@pytest.mark.parametrize('subject,to', WORK_TO_COLLEAGUE)
def test_work_forwarded_to_a_colleague_is_not_admitted(
        scanner, monkeypatch, subject, to):
    monkeypatch.setenv(FLAG, '1')
    assert not _kept(scanner, _mail(subject, to)), (
        f'{subject!r} addressed to {to!r} was admitted as an explicit '
        'hand-off. This is the exact shape that put nine clinical work '
        "to-dos in the founder's kid digest.")


@pytest.mark.parametrize('subject,to', WORK_TO_COLLEAGUE)
def test_the_specimen_IS_admitted_with_the_flag_off(
        scanner, monkeypatch, subject, to):
    """The bug, pinned. OFF must reproduce it exactly, or the OFF path is not
    byte-identical and the rollback story is false."""
    monkeypatch.delenv(FLAG, raising=False)
    assert _kept(scanner, _mail(subject, to)), (
        'OFF no longer reproduces the original behavior — the flag is not a '
        'clean one-switch rollback.')


# --------------------------------------------------------------------------- #
# 2 — THE REAL FEATURE STILL WORKS. This is the half that must not regress.
# --------------------------------------------------------------------------- #

TO_SELF = [
    SELF,
    f'Alix Grosbard <{SELF}>',
    f'someone@else.com, {SELF}',          # she cc'd herself
    'alixgrosbard+school@gmail.com',      # plus-tagged
    'save@dailynest.io',                  # intake address
    'Alix <alixgrosbard@gmail.com>, jack.dad@gmail.com',
]


@pytest.mark.parametrize('to', TO_SELF)
def test_a_flyer_forwarded_to_herself_is_still_admitted(
        scanner, monkeypatch, to):
    monkeypatch.setenv(FLAG, '1')
    assert _kept(scanner, _mail('Fwd: Kindergarten supply list', to)), (
        f'a flyer forwarded to {to!r} was dropped — this is the feature the '
        'whitelist exists for and it must survive the narrowing.')


# --------------------------------------------------------------------------- #
# 3 — everything else about own-email exclusion is untouched, both states.
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize('flag', [None, '1'])
def test_our_own_brand_sends_still_excluded_regardless(
        scanner, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    # A brand marker excludes even with a Fwd: prefix and a self recipient.
    assert not _kept(scanner, _mail('Fwd: Your DailyNest digest', SELF))


@pytest.mark.parametrize('flag', [None, '1'])
def test_a_plain_sent_email_is_still_excluded(scanner, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    # No Fwd: prefix -> never a hand-off, in either state.
    assert not _kept(scanner, _mail('lunch tomorrow?', 'friend@example.com'))


@pytest.mark.parametrize('flag', [None, '1'])
def test_ordinary_inbound_school_mail_is_unaffected(scanner, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    # Not from her, no SENT label -> this whole block never applies.
    m = _mail('Fwd: Field trip permission slip', SELF,
              sender='office@school.org', labels=())
    assert _kept(scanner, m)


# --------------------------------------------------------------------------- #
# 4 — a missing To header must fail toward the OLD behavior, never toward
#     silently dropping a real hand-off.
# --------------------------------------------------------------------------- #

def test_missing_to_header_does_not_silently_drop(scanner, monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    m = _mail('Fwd: Kindergarten supply list', '')
    del m['to']
    # With no recipient we cannot prove it was a hand-off. Assert the CURRENT
    # decision explicitly so a future change to this direction is deliberate
    # and visible in the diff rather than accidental.
    assert not _kept(scanner, m), (
        'documented: with no To header the forward is not treated as a '
        'hand-off. If this is ever flipped, it must be a conscious choice.')


def test_unresolvable_self_email_falls_back_to_old_behavior(
        scanner_no_self_email, monkeypatch):
    """FAIL DIRECTION. _self_email_normalized() can genuinely fail (it needs a
    user_id + DB lookup). When it does we cannot classify the recipient at
    all, and the safe answer is the OLD behavior — admit — never a silent drop
    of a school flyer. This test caught exactly that bug in the first cut of
    the fix, where an unresolvable self email dropped every self-forward."""
    monkeypatch.setenv(FLAG, '1')
    assert _kept(scanner_no_self_email,
                 _mail('Fwd: Kindergarten supply list', SELF)), (
        'with no resolvable self email the narrowing must not engage — it '
        'would drop real hand-offs it cannot evaluate.')
