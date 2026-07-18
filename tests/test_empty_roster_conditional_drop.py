"""FIX 1 (September audit finding #6) — Tier 2.1 empty-roster conditional
fall-through.

marketing_drop_decision drops a CONDITIONAL domain (municipal / venue / learned
marketing) only when it can PROVE the email is not about this family's kids —
i.e. the household has enrolled-program tokens and none matched. An EMPTY token
set (no kid info entered, or a school name that compressed below the token
min-length) previously fell through to an unconditional drop, blinding the
accounts with the least data to their own town's Parks & Rec registration mail.

Fix: empty household_tokens => a conditional domain is NOT droppable (route it
to the AI). Unconditional retail domains (DoorDash, Lego) still drop regardless.
"""
from attribution_rules import marketing_drop_decision


# civicplus.com is in BOTH _MARKETING_DOMAINS and _VENUE_DOMAINS -> conditional.
_CONDITIONAL_SENDER = 'Parks & Rec <no-reply@civicplus.com>'
# doordash.com is in _MARKETING_DOMAINS only -> unconditional retail.
_RETAIL_SENDER = 'DoorDash <deals@doordash.com>'
_PARKS_TEXT = 'fall youth sports registration now open in your town'


def test_empty_roster_conditional_domain_is_kept_for_ai():
    """No kid info at all: the conditional civicplus.com Parks & Rec mail must
    NOT be dropped — it falls through to the AI."""
    assert marketing_drop_decision(_CONDITIONAL_SENDER, _PARKS_TEXT,
                                   household_tokens=()) is False


def test_empty_roster_conditional_domain_kept_with_empty_set_literal():
    """Same for an explicitly empty set (belt-and-suspenders on the truthiness
    check)."""
    assert marketing_drop_decision(_CONDITIONAL_SENDER, _PARKS_TEXT,
                                   household_tokens=set()) is False


def test_populated_roster_conditional_still_drops_when_no_token_matches():
    """A family WITH tokens, none of which appear in the email, keeps today's
    behavior: the conditional domain drops (we can prove it's not about them)."""
    assert marketing_drop_decision(_CONDITIONAL_SENDER, _PARKS_TEXT,
                                   household_tokens={'brooklynfriends'}) is True


def test_populated_roster_conditional_kept_when_token_matches():
    """A matching enrolled token keeps the conditional domain (the 'about my
    kid' guard) — unchanged."""
    text = 'brooklynfriends fall youth sports registration'
    assert marketing_drop_decision(_CONDITIONAL_SENDER, text,
                                   household_tokens={'brooklynfriends'}) is False


def test_empty_roster_unconditional_retail_still_drops():
    """The fix is scoped to CONDITIONAL domains. An unconditional retail domain
    (DoorDash) drops for an empty-roster family exactly as before."""
    assert marketing_drop_decision(_RETAIL_SENDER, 'half off your next order',
                                   household_tokens=()) is True


def test_empty_roster_unrelated_domain_never_drops():
    """A domain in neither marketing set is never dropped here regardless of
    tokens — unchanged."""
    assert marketing_drop_decision('Teacher <ms.rivera@ps9.org>', '',
                                   household_tokens=()) is False
