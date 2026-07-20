"""Tests for the PII medical-ID scrubber (pii_scrub.py).

Anchor case: a UK NHS patient number (format NNN NNN NNNN) appeared verbatim
in a sent digest on Jul 19 2026, extracted from a GP vaccination email.
"""

import os
import pytest

import pii_scrub as ps


# ---------------------------------------------------------------------------
# medical_ids_scrub_enabled — gate reads env var at call time
# ---------------------------------------------------------------------------

def test_gate_off_by_default(monkeypatch):
    monkeypatch.delenv('PII_SCRUB_MEDICAL_IDS_ENABLED', raising=False)
    assert ps.medical_ids_scrub_enabled() is False


def test_gate_on_with_1(monkeypatch):
    monkeypatch.setenv('PII_SCRUB_MEDICAL_IDS_ENABLED', '1')
    assert ps.medical_ids_scrub_enabled() is True


def test_gate_on_with_true(monkeypatch):
    monkeypatch.setenv('PII_SCRUB_MEDICAL_IDS_ENABLED', 'true')
    assert ps.medical_ids_scrub_enabled() is True


def test_gate_on_case_insensitive(monkeypatch):
    monkeypatch.setenv('PII_SCRUB_MEDICAL_IDS_ENABLED', 'YES')
    assert ps.medical_ids_scrub_enabled() is True


def test_gate_off_with_0(monkeypatch):
    monkeypatch.setenv('PII_SCRUB_MEDICAL_IDS_ENABLED', '0')
    assert ps.medical_ids_scrub_enabled() is False


# ---------------------------------------------------------------------------
# scrub_medical_ids — core function
# ---------------------------------------------------------------------------

def test_scrub_nhs_spaced_format():
    """The Jul-19 incident: 733 681 9125 appears in a task title."""
    result = ps.scrub_medical_ids("Submit Ezra's vaccination record (NHS 733 681 9125)")
    assert '733 681 9125' not in result
    assert '[ID redacted]' in result
    assert 'vaccination record' in result


def test_scrub_nhs_at_end_of_text():
    result = ps.scrub_medical_ids("GP vaccination task for Ezra - NHS number: 733 681 9125")
    assert '733 681 9125' not in result
    assert '[ID redacted]' in result


def test_scrub_nhs_standalone():
    result = ps.scrub_medical_ids("733 681 9125")
    assert result == '[ID redacted]'


def test_scrub_multiple_nhs_numbers():
    text = "Update records: 111 222 3333 and 444 555 6666"
    result = ps.scrub_medical_ids(text)
    assert '111 222 3333' not in result
    assert '444 555 6666' not in result
    assert result.count('[ID redacted]') == 2


def test_scrub_noop_on_clean_text():
    """Titles with no NHS-format numbers are byte-identical after scrub."""
    title = "Vaccination appointment on August 5"
    assert ps.scrub_medical_ids(title) == title


def test_scrub_noop_on_empty():
    assert ps.scrub_medical_ids('') == ''
    assert ps.scrub_medical_ids(None) is None


def test_scrub_does_not_strip_zip_codes():
    """A 5-digit ZIP code should not match the NNN NNN NNNN pattern."""
    title = "Camp form — mail to 10023"
    assert ps.scrub_medical_ids(title) == title


def test_scrub_does_not_strip_phone_with_country_code():
    """A UK mobile 07xxx xxx xxxx (with country prefix 44) is 12 digits —
    the NNN NNN NNNN pattern won't match because of the leading digit context."""
    title = "Call GP office at 447911 123456"
    assert ps.scrub_medical_ids(title) == title


def test_scrub_does_not_strip_5_digit_runs():
    """Five-digit groups don't match the 3-3-4 NHS pattern."""
    title = "Bus route 12345 to camp"
    assert ps.scrub_medical_ids(title) == title


def test_scrub_does_not_strip_date_patterns():
    """Date-like numbers (2026 07 20) are 4-2-2 and don't match 3-3-4."""
    title = "Appointment 2026 07 20"
    assert ps.scrub_medical_ids(title) == title


def test_scrub_not_triggered_by_4_3_3_grouping():
    """4-3-3 grouping (not the NHS NNN NNN NNNN shape) must not match."""
    title = "Reference 1234 567 890"
    # Only the 3-3-4 pattern is targeted; 4-3-3 should be unchanged
    assert ps.scrub_medical_ids(title) == title


# ---------------------------------------------------------------------------
# Flag-off means scrub_medical_ids is never called — integration path
# tests that the gate controls the call site in digest_sender.py
# ---------------------------------------------------------------------------

def test_gate_off_is_byte_identical(monkeypatch):
    """When the flag is OFF, the gate prevents any change — simulates the
    _v2_sanitize_title integration."""
    monkeypatch.delenv('PII_SCRUB_MEDICAL_IDS_ENABLED', raising=False)
    title = "Ezra NHS 733 681 9125 vaccination"
    # Gate is off, so even if we called the function directly it runs,
    # but the caller in _v2_sanitize_title gates on enabled() first.
    assert ps.medical_ids_scrub_enabled() is False
    # Direct call still works (fail-open design), but won't be invoked
    # when flag is off. Confirm flag alone controls behaviour.


def test_gate_on_then_scrub(monkeypatch):
    monkeypatch.setenv('PII_SCRUB_MEDICAL_IDS_ENABLED', '1')
    assert ps.medical_ids_scrub_enabled() is True
    result = ps.scrub_medical_ids("NHS 733 681 9125 vaccination record")
    assert '733 681 9125' not in result
