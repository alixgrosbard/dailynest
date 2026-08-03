"""MARKETING-EXPIRY dated-offer-expiry strong promo signal (2026-08-03).

The class ("Save $20 ... expires 8/2"): promo copy whose only strong tell is a
deadline stamped on the OFFER. Corpus-measured before building (90d, 152
"expir*" rows, hand-classified by QA): 113 pure promo / 16 program-registration-
with-discount / 15 real obligations / 5 security codes / 3 held credits.

The rule, one sentence: a dated expiry ("expires <date>") is a strong promo
signal ONLY when the expiring thing is an OFFER the family does not yet hold
(discount, coupon, sale, promo code, deal) — never when it is a thing the
family already HOLDS (a credit/balance, a booking or quote, a verification
code, a downloadable archive, a certification/training), and never when the
text is a registration/enrollment ask (hub decision: a discount rider never
turns a kid-program registration into promo).

Flag EXPIRY_OFFER_SIGNAL, default OFF, read at call time. OFF = byte-identical.
The specimens below are the corpus anchors — do not weaken them.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from family_filters import (
    is_promotional_content,
    is_dated_offer_expiry,
    _expiry_offer_signal_enabled,
)


def _flag_on(monkeypatch):
    monkeypatch.setenv('EXPIRY_OFFER_SIGNAL', '1')


def _flag_off(monkeypatch):
    monkeypatch.delenv('EXPIRY_OFFER_SIGNAL', raising=False)


# The five real-obligation / non-promo LIVE corpus specimens. Anything here
# reaching True is a North Star violation (real kid obligations hidden).
REAL_OBLIGATION_SPECIMENS = [
    # Real obligations use the UNDATED form ("before it expires") — measured,
    # zero dated occurrences in 90 days.
    "Download Seesaw journal archive for Evie's class before it expires",
    "Renew Safe Sport Training before it expires",
    "Download Isabelle's Spring Showcase videos before they expire",
    # Held thing WITH a date: a credit the family already holds.
    "$100 GB credit toward any GB camp before it expires on September 30",
    # Security code: relative expiry (minutes) is not a date.
    "Your verification code expires in 10 minutes",
]

# Program-registration-with-discount (hub decision: registration first,
# the expiry signal does not apply).
REGISTRATION_WITH_DISCOUNT_SPECIMENS = [
    "Register for Summer Session using code SUMMER10 — discount expires July 5",
    "SocRoc Fall Registration is open — early bird discount expires 9/15",
    "iCAMP Summer 2026 enrollment is open — sibling discount expires June 1",
]


# --------------------------------------------------------------------------- #
#  Flag default + OFF = byte-identical
# --------------------------------------------------------------------------- #

def test_flag_default_off(monkeypatch):
    _flag_off(monkeypatch)
    assert _expiry_offer_signal_enabled() is False


def test_flag_off_new_signal_never_fires(monkeypatch):
    # A specimen only the NEW signal would catch: one weak hit ("discount"),
    # dated expiry. OFF must be byte-identical -> not flagged.
    _flag_off(monkeypatch)
    assert is_promotional_content(
        "Sibling discount expires September 15") is False
    assert is_promotional_content(
        "Save $20 on your next visit — expires 8/2") is False


def test_flag_off_value_zero_also_off(monkeypatch):
    monkeypatch.setenv('EXPIRY_OFFER_SIGNAL', '0')
    assert _expiry_offer_signal_enabled() is False
    assert is_promotional_content(
        "Sibling discount expires September 15") is False


# --------------------------------------------------------------------------- #
#  Flag ON — real obligations NEVER flagged
# --------------------------------------------------------------------------- #

def test_real_obligations_not_flagged_with_flag_on(monkeypatch):
    _flag_on(monkeypatch)
    for text in REAL_OBLIGATION_SPECIMENS:
        assert is_dated_offer_expiry(text) is False, text
        assert is_promotional_content(text) is False, text


def test_held_thing_vetoes_even_with_offer_words(monkeypatch):
    # Held wins over offer (bias-to-keep): a held credit with promo-flavored
    # wording stays a real obligation.
    _flag_on(monkeypatch)
    text = "Use your $50 class credit before it expires on August 31 — save today"
    assert is_dated_offer_expiry(text) is False
    assert is_promotional_content(text) is False


# --------------------------------------------------------------------------- #
#  Flag ON — registration-with-discount NEVER flagged (hub decision)
# --------------------------------------------------------------------------- #

def test_registration_with_discount_not_flagged(monkeypatch):
    _flag_on(monkeypatch)
    for text in REGISTRATION_WITH_DISCOUNT_SPECIMENS:
        assert is_dated_offer_expiry(text) is False, text
        assert is_promotional_content(text) is False, text


# --------------------------------------------------------------------------- #
#  Flag ON — the split pair from the corpus
# --------------------------------------------------------------------------- #

def test_split_pair_promo_vs_held(monkeypatch):
    _flag_on(monkeypatch)
    # OFFER expiry -> promo.
    assert is_promotional_content(
        "$20 off a $100+ purchase, discount expires 7/13") is True
    # HELD-thing expiry -> real, never promo.
    assert is_promotional_content(
        "$100 GB credit toward any GB camp before it expires on September 30"
    ) is False


# --------------------------------------------------------------------------- #
#  Flag ON — the new signal fires on the measured promo class
# --------------------------------------------------------------------------- #

def test_dated_offer_expiry_flags_the_save_20_class(monkeypatch):
    # The Item 5 anchor: "Save $20 ... expires 8/2" carries no pre-existing
    # strong signal (no "off", no "%") — the dated offer expiry IS the tell.
    _flag_on(monkeypatch)
    assert is_dated_offer_expiry("Save $20 on your next visit — expires 8/2")
    assert is_promotional_content(
        "Save $20 on your next visit — expires 8/2") is True


def test_dated_offer_expiry_grammatical_variants(monkeypatch):
    _flag_on(monkeypatch)
    assert is_dated_offer_expiry("Sibling discount expires September 15")
    assert is_dated_offer_expiry("Membership offer expires on 10/1")
    assert is_dated_offer_expiry("Flash deal expiring July 5")
    assert is_dated_offer_expiry("Coupon expires: 12/31/2026")
    assert is_dated_offer_expiry("Sale expires 2026-09-30")


# --------------------------------------------------------------------------- #
#  Date form required — relative time never matches
# --------------------------------------------------------------------------- #

def test_relative_expiry_is_not_a_date(monkeypatch):
    _flag_on(monkeypatch)
    assert is_dated_offer_expiry("Your code expires in 10 minutes") is False
    assert is_dated_offer_expiry("This link expires in 24 hours") is False
    # Even with offer words, relative time is not this rule's junk.
    assert is_dated_offer_expiry("Special offer expires in 3 days") is False


def test_undated_expiry_never_matches(monkeypatch):
    # A bare "expir*" rule would newly hide 14 live real items — forbidden.
    _flag_on(monkeypatch)
    assert is_dated_offer_expiry("Renew your registration before it expires") is False
    assert is_dated_offer_expiry("Waiver expires soon") is False
    assert is_dated_offer_expiry("Pool pass expires at the end of summer") is False


# --------------------------------------------------------------------------- #
#  No offer evidence -> no signal (bias-to-keep)
# --------------------------------------------------------------------------- #

def test_dated_expiry_without_offer_evidence_does_not_fire(monkeypatch):
    _flag_on(monkeypatch)
    assert is_dated_offer_expiry(
        "Physical form expires September 1 — schedule a checkup") is False


# --------------------------------------------------------------------------- #
#  Registry
# --------------------------------------------------------------------------- #

def test_flag_registered_in_admin_flags():
    import web_server
    names = {name for name, _kind, _chain in web_server._KNOWN_FLAGS}
    assert 'EXPIRY_OFFER_SIGNAL' in names
    kind = {name: k for name, k, _c in web_server._KNOWN_FLAGS}['EXPIRY_OFFER_SIGNAL']
    assert kind == 'bool'  # default OFF, not a kill switch
