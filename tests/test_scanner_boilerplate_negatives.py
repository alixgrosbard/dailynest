"""B-13: Mailchimp/SendGrid boilerplate must not block Tier 4 auto-include.

Anchor case: Alix's 2026-05-29 digest was missing Lucie's dance recital
(Sunday May 31, 11 AM) even though "Dance with Miss Rachel" sent 2+
emails with "your dancer" + the recital date + "May 31" plainly in the
body. Root cause: the emails are Mailchimp-delivered newsletters that
include "View this email in your browser" + "manage preferences" /
"unsubscribe from" in the footer. NEGATIVE_KEYWORDS treats those as
hard negatives, blocking Tier 4 auto-include even when "your dancer"
(AUTO_INCLUDE) is present.

Result: the email falls to Tier 6 (CATEGORY_PROMOTIONS drop) and gets
suppressed entirely.

Fix: split NEGATIVE_KEYWORDS into:
  - STRONG_NEGATIVE_KEYWORDS — commerce + auto-reply signals that
    SHOULD block auto-include even when AUTO_INCLUDE is present
    ('your order', 'your payment', 'auto-reply', etc.)
  - BOILERPLATE_PHRASES — Mailchimp/SendGrid footer language that
    appears in nearly EVERY newsletter (school + non-school) and
    isn't strong enough to override a clear AUTO_INCLUDE match
    ('view in browser', 'manage preferences', 'unsubscribe from')

Tier 4's `has_negative` check now only consults STRONG_NEGATIVE_KEYWORDS.
Boilerplate phrases are kept as a separate list (for future use, e.g.
the AI classifier prompt) but no longer veto auto-include.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def _read_smart_scanner_source():
    path = os.path.join(os.path.dirname(__file__), '..', 'smart_scanner.py')
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


# ----- STRONG_NEGATIVE_KEYWORDS list exists -----------------------

def test_strong_negative_keywords_list_exists():
    src = _read_smart_scanner_source()
    assert 'STRONG_NEGATIVE_KEYWORDS' in src, (
        'should split NEGATIVE_KEYWORDS into a strong-only list used '
        'by Tier 4'
    )


# ----- BOILERPLATE_PHRASES list exists ----------------------------

def test_boilerplate_phrases_list_exists():
    src = _read_smart_scanner_source()
    assert 'BOILERPLATE_PHRASES' in src or 'BOILERPLATE_KEYWORDS' in src, (
        'newsletter boilerplate should live in a separate constant'
    )


# ----- View in browser is NOT a strong negative ------------------

def test_view_in_browser_is_boilerplate_not_strong_negative():
    """The phrase appears in every Mailchimp newsletter — including
    every legitimate school newsletter. It must not veto Tier 4."""
    from smart_scanner import SmartScanner
    strong = SmartScanner.STRONG_NEGATIVE_KEYWORDS
    assert 'view in browser' not in strong, (
        '"view in browser" is Mailchimp/SendGrid boilerplate, present '
        'in almost every legitimate school newsletter. It must NOT be '
        'in STRONG_NEGATIVE_KEYWORDS.'
    )
    assert 'manage preferences' not in strong
    assert 'unsubscribe from' not in strong


# ----- Real commerce signals ARE strong negatives ----------------

def test_commerce_signals_remain_strong_negative():
    from smart_scanner import SmartScanner
    strong = SmartScanner.STRONG_NEGATIVE_KEYWORDS
    for kw in ('your order', 'your payment', 'your invoice', 'your receipt',
               'your order has shipped'):
        assert kw in strong, (
            f'commerce signal {kw!r} should remain a strong negative '
            f'so kid-keyword + commerce-receipt doesn\'t auto-include'
        )


# ----- Auto-reply signals stay strong negative -------------------

def test_auto_reply_signals_remain_strong_negative():
    from smart_scanner import SmartScanner
    strong = SmartScanner.STRONG_NEGATIVE_KEYWORDS
    for kw in ('auto-reply', 'automatic reply', 'out of office'):
        assert kw in strong


# ----- End-to-end: recital body with "your dancer" auto-includes ---

def test_dance_recital_body_passes_tier_4():
    """The actual hostile case: 'your dancer' + 'view in browser' in
    one body. With the fix, Tier 4's has_negative is FALSE (because
    'view in browser' is boilerplate now) and has_auto is TRUE, so
    the email auto-includes."""
    from smart_scanner import SmartScanner
    text = (
        "View this email in your browser https://mailchi.mp/...\n"
        "Dear Alix,\n"
        "As you know, our recital is coming up on Sunday, May 31.\n"
        "Your dancer's class will perform in the 11:00 AM show.\n"
        "** Unsubscribe from this list\n"
        "** Update your preferences\n"
    ).lower()
    has_negative = any(kw in text for kw in SmartScanner.STRONG_NEGATIVE_KEYWORDS)
    has_auto = any(kw in text for kw in SmartScanner.AUTO_INCLUDE_KEYWORDS)
    assert has_auto, 'expected "your dancer" to match AUTO_INCLUDE_KEYWORDS'
    assert not has_negative, (
        'a real school newsletter should NOT trip strong negatives just '
        'because it has Mailchimp footer boilerplate'
    )


def test_commerce_receipt_with_kid_keyword_still_blocked():
    """Counter-case: a commerce receipt that happens to mention a kid
    keyword shouldn't auto-include."""
    from smart_scanner import SmartScanner
    text = (
        "your order has shipped: junior tennis racket bundle\n"
        "view in browser https://shop.example.com/...\n"
    ).lower()
    has_negative = any(kw in text for kw in SmartScanner.STRONG_NEGATIVE_KEYWORDS)
    # "your order has shipped" is a strong negative, so this blocks
    # regardless of any other signal — preserving the previous safe behavior
    assert has_negative


def test_negative_keywords_is_alias_for_backwards_compat():
    """Existing call sites may still reference NEGATIVE_KEYWORDS. Keep
    it as an alias pointing to STRONG_NEGATIVE_KEYWORDS so we don't
    silently change other code paths."""
    from smart_scanner import SmartScanner
    assert SmartScanner.NEGATIVE_KEYWORDS is SmartScanner.STRONG_NEGATIVE_KEYWORDS \
        or list(SmartScanner.NEGATIVE_KEYWORDS) == list(SmartScanner.STRONG_NEGATIVE_KEYWORDS), (
            'NEGATIVE_KEYWORDS should remain available as an alias for '
            'STRONG_NEGATIVE_KEYWORDS — the rename is internal cleanup'
        )
