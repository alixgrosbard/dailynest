"""FIX 1 — event<->action instruction cross-bin dedup (INSTRUCTION_CROSS_DEDUP).

A single instruction extracted as BOTH a pending_event AND an action_item from
the same email (allison: event 502272c8 + action 6715321f, identical text
'Send child to camp wearing a name-labeled rain jacket', same email 19f342cf)
renders as an event row + a fold sub-line + a To-do. This render-time pass keeps
one; the DB rows stay untouched. Default OFF (can remove visible rows).
"""
import pytest

from digest_sender import DigestSender


def _ds():
    return DigestSender.__new__(DigestSender)


RAIN = "Send child to camp wearing a name-labeled rain jacket"
SENDER = "Ramapo <office@mohawk.com>"


def _ev(title, date='2026-07-09', child='Ari', src='e1', sender=SENDER):
    return {'title': title, 'date': date, 'child': child,
            'source_email_id': src, 'source_sender': sender}


def _act(task, deadline='2026-07-09', child='Ari', src='e1', sender=SENDER):
    return {'task': task, 'deadline': deadline, 'child': child,
            'source_email_id': src, 'source_sender': sender}


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv('INSTRUCTION_CROSS_DEDUP', '1')


# ---- shape A: same email, event + action ----------------------------------

def test_rain_jacket_same_email_keeps_event_drops_action():
    a, e = _ds()._v2_dedup_cross_bin_instructions(
        [_act(RAIN, src='19f342cf')], [_ev(RAIN, src='19f342cf')])
    assert len(e) == 1 and len(a) == 0          # one rendered occurrence
    assert e[0]['title'] == RAIN


def test_same_email_event_event_keeps_one():
    a, e = _ds()._v2_dedup_cross_bin_instructions(
        [], [_ev(RAIN, src='s'), _ev(RAIN, src='s')])
    assert len(e) == 1


# ---- shape B: sibling camp email, keep more kid-attributed -----------------

MOHAWK = "download the Mohawk360 app"


def test_mohawk_sibling_keeps_more_kid_attributed():
    a, e = _ds()._v2_dedup_cross_bin_instructions([
        _act(MOHAWK, deadline='2026-07-08', child='Family', src='25f9ad8f'),
        _act(MOHAWK, deadline='2026-07-09', child='Ari', src='f49a8d93'),
    ], [])
    assert len(a) == 1
    assert a[0]['child'] == 'Ari'               # the kid-attributed copy wins


def test_sibling_needs_same_domain_and_within_one_day():
    # Same text, same domain, but 3 days apart -> NOT a sibling dup.
    a, e = _ds()._v2_dedup_cross_bin_instructions([
        _act(MOHAWK, deadline='2026-07-08', child='Family', src='p'),
        _act(MOHAWK, deadline='2026-07-12', child='Ari', src='q'),
    ], [])
    assert len(a) == 2


def test_different_sender_domains_not_deduped():
    a, e = _ds()._v2_dedup_cross_bin_instructions([
        _act(MOHAWK, src='p', sender='A <x@campA.com>'),
        _act(MOHAWK, src='q', sender='B <y@campB.com>'),
    ], [])
    assert len(a) == 2


# ---- distinct instructions untouched --------------------------------------

def test_distinct_instructions_untouched():
    a, e = _ds()._v2_dedup_cross_bin_instructions(
        [_act('Bring a labeled water bottle')], [_ev('Water Day')])
    assert len(a) == 1 and len(e) == 1


# ---- flag off byte-identical ----------------------------------------------

def test_flag_off_byte_identical(monkeypatch):
    monkeypatch.setenv('INSTRUCTION_CROSS_DEDUP', '0')
    acts = [_act(RAIN, src='19f342cf')]
    evs = [_ev(RAIN, src='19f342cf')]
    a, e = _ds()._v2_dedup_cross_bin_instructions(acts, evs)
    assert a == acts and e == evs


def test_malformed_input_no_exception(monkeypatch):
    monkeypatch.setenv('INSTRUCTION_CROSS_DEDUP', '1')
    # Non-dict items must not raise.
    a, e = _ds()._v2_dedup_cross_bin_instructions([None, 'x'], [42])
    assert isinstance(a, list) and isinstance(e, list)
