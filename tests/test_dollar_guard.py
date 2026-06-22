"""Tests for the deterministic dollar-amount sanity guard (dollar_guard.py).

Anchor case: the Class I incident where "Submit payment ... $35,771.09" led a
digest subject and the real amount was $326.09. The guard must catch that
archetype while letting legitimate amounts through untouched.
"""

import dollar_guard as dg


# ---------------------------------------------------------------------------
# extract_dollar_amounts
# ---------------------------------------------------------------------------

def test_extract_basic():
    assert dg.extract_dollar_amounts("Pay $326.09 by Friday") == [("$326.09", 326.09)]


def test_extract_grouped_thousands():
    out = dg.extract_dollar_amounts("Camp deposit $1,250 due")
    assert out == [("$1,250", 1250.0)]


def test_extract_garbled():
    out = dg.extract_dollar_amounts("Submit payment $35,771.09")
    assert out == [("$35,771.09", 35771.09)]


def test_extract_multiple():
    out = dg.extract_dollar_amounts("Tee $25 and hoodie $40")
    assert out == [("$25", 25.0), ("$40", 40.0)]


def test_extract_none():
    assert dg.extract_dollar_amounts("Picture day Friday") == []
    assert dg.extract_dollar_amounts("") == []
    assert dg.extract_dollar_amounts(None) == []


# ---------------------------------------------------------------------------
# is_implausible_amount
# ---------------------------------------------------------------------------

def test_implausible_true():
    assert dg.is_implausible_amount(35771.09) is True


def test_implausible_false_legit():
    assert dg.is_implausible_amount(326.09) is False
    assert dg.is_implausible_amount(1250.0) is False
    # A full-season camp invoice in the low thousands still passes.
    assert dg.is_implausible_amount(4800.0) is False


def test_implausible_boundary():
    assert dg.is_implausible_amount(dg.PLAUSIBLE_MAX) is False
    assert dg.is_implausible_amount(dg.PLAUSIBLE_MAX + 0.01) is True


def test_implausible_bad_input():
    assert dg.is_implausible_amount(None) is False
    assert dg.is_implausible_amount("abc") is False


# ---------------------------------------------------------------------------
# amount_grounded_in_source
# ---------------------------------------------------------------------------

def test_grounded_present_contiguous():
    src = "Your balance is $326.09 due June 1."
    assert dg.amount_grounded_in_source("$326.09", src) is True


def test_grounded_present_with_grouping():
    src = "Tuition deposit of $1,250 is due."
    assert dg.amount_grounded_in_source("$1,250", src) is True


def test_concatenation_signature_not_grounded():
    # Source has "$357" and "71.09" as SEPARATE spans (e.g. two table cells /
    # two line items). The fabricated $35,771.09 (digits 3577109) only appears
    # when whitespace is stripped -- the concatenation tell. Must be ungrounded.
    src = "Line item A: $357 \n Line item B: 71.09 \n"
    assert dg.amount_grounded_in_source("$35,771.09", src) is False


def test_grounded_absent_entirely():
    src = "Picture day is Friday. No payment info here."
    assert dg.amount_grounded_in_source("$500", src) is False


def test_grounded_fail_open_no_source():
    # With no source to check against, fail-open (True). The magnitude ceiling
    # still guards the implausible case separately.
    assert dg.amount_grounded_in_source("$326.09", "") is True
    assert dg.amount_grounded_in_source("$326.09", None) is True


# ---------------------------------------------------------------------------
# headline_amount_verdict -- the strict subject/headline path
# ---------------------------------------------------------------------------

def test_verdict_clean_no_dollar():
    v = dg.headline_amount_verdict("Picture day Friday")
    assert v['ok'] is True


def test_verdict_legit_small_amount_passes():
    # A small, ordinary amount leads fine even with no source.
    v = dg.headline_amount_verdict("Submit payment $326.09")
    assert v['ok'] is True


def test_verdict_archetype_flagged_by_magnitude():
    # THE incident: $35,771.09 must never lead a subject.
    v = dg.headline_amount_verdict("Submit payment $35,771.09")
    assert v['ok'] is False
    assert v['reason'] == 'implausible_magnitude'
    assert v['amount'] == 35771.09


def test_verdict_legit_amount_with_matching_source():
    src = "Your camp balance is $4,800 for the full season."
    v = dg.headline_amount_verdict("Pay camp balance $4,800", src)
    assert v['ok'] is True


def test_verdict_concatenated_midband_flagged_with_source():
    # A mid-band figure (under the ceiling) that is NOT grounded in the source
    # is flagged via the concatenation/ungrounded path.
    src = "Item A $35 \n Item B 99.00"
    v = dg.headline_amount_verdict("Pay $3,599.00", src)
    assert v['ok'] is False
    assert v['reason'] == 'ungrounded_or_concatenated'


def test_verdict_trivial_amount_skips_grounding():
    # A trivially small figure is never blocked for lack of grounding (keeps
    # the common path cheap and avoids false positives on tiny fees).
    v = dg.headline_amount_verdict("Lunch top-up $15", "no dollar here at all")
    assert v['ok'] is True


# ---------------------------------------------------------------------------
# strip_suspicious_amount -- the recoverable render-chokepoint path
# ---------------------------------------------------------------------------

def test_strip_archetype():
    out, stripped = dg.strip_suspicious_amount("Submit payment $35,771.09")
    assert stripped is True
    assert "$35,771.09" not in out
    assert "35,771" not in out
    # The action verb survives so the parent still sees what to do.
    assert "Submit payment" in out


def test_strip_leaves_legit_amount():
    out, stripped = dg.strip_suspicious_amount("Submit payment $326.09")
    assert stripped is False
    assert out == "Submit payment $326.09"


def test_strip_with_source_concatenation():
    src = "Line item A: $357 \n Line item B: 71.09"
    out, stripped = dg.strip_suspicious_amount("Submit payment of $35,771.09", src)
    assert stripped is True
    assert "$35,771.09" not in out
    assert "Submit payment" in out
    # The dangling "of" connective is cleaned up.
    assert not out.rstrip().endswith("of")


def test_strip_legit_with_matching_source_untouched():
    src = "Your camp balance is $4,800 for the season."
    out, stripped = dg.strip_suspicious_amount("Pay camp balance $4,800", src)
    assert stripped is False
    assert out == "Pay camp balance $4,800"


def test_strip_never_returns_empty():
    # If stripping would nuke everything, keep the original.
    out, stripped = dg.strip_suspicious_amount("$35,771.09")
    assert out == "$35,771.09"
    assert stripped is False


def test_strip_no_dollar_noop():
    out, stripped = dg.strip_suspicious_amount("Picture day Friday")
    assert stripped is False
    assert out == "Picture day Friday"


def test_strip_handles_usd_suffix():
    out, stripped = dg.strip_suspicious_amount("Wire transfer $50,000 USD now")
    assert stripped is True
    assert "$50,000" not in out
    assert "USD" not in out
    assert "Wire transfer" in out and "now" in out


# ---------------------------------------------------------------------------
# Integration: the exact incident pair, side by side.
# ---------------------------------------------------------------------------

def test_incident_pair():
    # The WRONG figure must be flagged; the RIGHT figure must pass clean.
    wrong = dg.headline_amount_verdict("Submit payment $35,771.09")
    right = dg.headline_amount_verdict("Submit payment $326.09")
    assert wrong['ok'] is False
    assert right['ok'] is True
