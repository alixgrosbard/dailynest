"""Content-level marketing/promo suppression (2026-06-21).

The failure that must never recur: an Artkive photo-print PROMO became a
digest's subject line + headline; Minted / Children's Place promos in the body.
The sender denylists missed these because a promo is a promo regardless of its
sending DOMAIN — the gap was a CONTENT-level judgment on the extracted item.

Three contracts, all UNIVERSAL (keyed on content, never a per-sender hardcode)
and all RECOVERABLE (never a silent drop):

  1. is_promotional_content judges an item's title+description: a promo-style
     item (Artkive keepsake upsell, "% off", "use code", Minted) is flagged;
     a legit school book-fair / spirit-wear / yearbook item is NOT.
  2. apply_marketing_content_guard splits (kept, filtered) with
     _filter_reason='marketing_content' so the caller persists it RECOVERABLY
     (hidden_reason='marketing_content' -> the "We hid..." footer). A .edu/.org
     school sender is exempt so legit school commerce is never hidden.
  3. The subject-line guard (_subject_lead_blocked) never leads the subject /
     headline with a marketing item, a leading $/payment amount, or a
     low-confidence item — it falls through to the next eligible event.
"""
import datetime as _dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from family_filters import (
    is_promotional_content,
    apply_marketing_content_guard,
    _is_school_sender,
)


# --------------------------------------------------------------------------- #
#  1. CONTENT CLASSIFIER — promos flagged
# --------------------------------------------------------------------------- #

def test_artkive_keepsake_hook_flagged():
    assert is_promotional_content(
        "Turn your kid's artwork into a keepsake book") is True


def test_artkive_brand_name_flagged():
    assert is_promotional_content("Artkive: 30% off your first box") is True


def test_minted_flagged():
    assert is_promotional_content("Minted holiday cards new arrivals") is True


def test_percent_off_flagged():
    assert is_promotional_content("25% off sitewide this weekend") is True


def test_dollar_off_flagged():
    assert is_promotional_content("$10 off your next order") is True


def test_use_code_free_shipping_flagged():
    assert is_promotional_content("Use code SUMMER for free shipping") is True


def test_bogo_flagged():
    assert is_promotional_content("BOGO on all leggings") is True


def test_shop_the_sale_flagged():
    assert is_promotional_content("Shop the sale before it ends tonight") is True


def test_two_weak_signals_flagged():
    # "shop" + "sale" + "save" — multiple weak signals -> flagged.
    assert is_promotional_content("Shop the sale and save") is True


def test_childrens_place_style_promo_flagged():
    assert is_promotional_content(
        "The Children's Place: 50% off everything, today only") is True


# --------------------------------------------------------------------------- #
#  1b. CONTENT CLASSIFIER — legit school mail NOT flagged (false-positive bar)
# --------------------------------------------------------------------------- #

def test_book_fair_not_flagged():
    assert is_promotional_content("Scholastic Book Fair next week") is False


def test_spirit_wear_order_not_flagged():
    assert is_promotional_content("Spirit Wear order forms due Friday") is False


def test_spirit_wear_sale_not_flagged():
    # Even with "sale", explicit school commerce is vetoed.
    assert is_promotional_content("Spirit Wear sale this Friday") is False


def test_yearbook_order_not_flagged():
    assert is_promotional_content("Yearbook order deadline is May 1") is False


def test_bake_sale_not_flagged():
    assert is_promotional_content("Bake sale fundraiser Saturday") is False


def test_picture_day_not_flagged():
    assert is_promotional_content("Picture Day is Thursday") is False


def test_plain_event_not_flagged():
    assert is_promotional_content("Soccer practice at 4pm") is False


def test_birthday_party_not_flagged():
    assert is_promotional_content("Emma's 7th Birthday Party Saturday 2pm") is False


def test_single_weak_signal_not_flagged():
    # One weak token alone never trips the guard.
    assert is_promotional_content("Spring concert order of events") is False


def test_field_trip_fee_not_flagged():
    # A bare price mid-title is not a promo.
    assert is_promotional_content("Field trip permission slip ($5 fee)") is False


def test_empty_text_not_flagged():
    assert is_promotional_content("") is False
    assert is_promotional_content(None) is False


# --------------------------------------------------------------------------- #
#  2. RECOVERABLE-HIDE wiring via the guard
# --------------------------------------------------------------------------- #

def test_guard_flags_promo_with_recoverable_reason():
    items = [
        {'event_id': '1', 'title': 'Spring Sale shop now',
         'source_sender': 'shop@minted.com',
         'description': '30% off canvas prints'},
        {'event_id': '2', 'title': 'Spring Concert',
         'source_sender': 'office@dalton.org', 'description': 'all welcome'},
    ]
    kept, filtered = apply_marketing_content_guard(items, item_kind='event')
    assert [i['event_id'] for i in kept] == ['2']
    assert len(filtered) == 1
    # Recoverable reason — NOT 'marketing_sender' (which the footer hides).
    assert filtered[0]['_filter_reason'] == 'marketing_content'


def test_guard_school_sender_exemption_keeps_legit_commerce():
    # A promo-shaped title from a .edu/.org school sender is KEPT (legit school
    # commerce must never be hidden).
    items = [
        {'event_id': '3', 'title': 'Order your photo book now, save 40%',
         'source_sender': 'news@friendlyschool.edu', 'description': ''},
    ]
    kept, filtered = apply_marketing_content_guard(items, item_kind='event')
    assert [i['event_id'] for i in kept] == ['3']
    assert filtered == []


def test_guard_marketing_org_does_not_earn_school_exemption():
    # pjlibrary.org is a known marketing .org — it must NOT earn the exemption.
    assert _is_school_sender('promo@pjlibrary.org') is False
    assert _is_school_sender('office@dalton.org') is True
    assert _is_school_sender('news@friendlyschool.edu') is True
    assert _is_school_sender('deals@minted.com') is False


def test_guard_keeps_already_hidden_and_recovered_rows():
    items = [
        {'event_id': '4', 'title': '30% off everything',
         'source_sender': 'shop@minted.com', 'hidden_at': '2026-06-20T00:00:00'},
        {'event_id': '5', 'title': '30% off everything',
         'source_sender': 'shop@minted.com',
         'user_unhidden_at': '2026-06-20T00:00:00'},
    ]
    kept, filtered = apply_marketing_content_guard(items, item_kind='event')
    # Caller owns the already-hidden row; an explicitly-recovered row wins.
    assert [i['event_id'] for i in kept] == ['4', '5']
    assert filtered == []


def test_guard_keeps_legit_school_book_fair():
    items = [
        {'event_id': '6', 'title': 'Scholastic Book Fair',
         'source_sender': 'pta@anyschool.com', 'description': 'order forms'},
    ]
    kept, filtered = apply_marketing_content_guard(items, item_kind='event')
    assert [i['event_id'] for i in kept] == ['6']
    assert filtered == []


def test_guard_applies_to_actions_too():
    items = [
        {'item_id': 'a1', 'task': 'Use promo code BACK2SCHOOL for 20% off',
         'source_sender': 'deals@oldnavy.com'},
        {'item_id': 'a2', 'task': 'Return library books',
         'source_sender': 'library@school.org'},
    ]
    kept, filtered = apply_marketing_content_guard(items, item_kind='action')
    assert [i['item_id'] for i in kept] == ['a2']
    assert filtered[0]['_filter_reason'] == 'marketing_content'


# --------------------------------------------------------------------------- #
#  3. SUBJECT-LINE GUARD
# --------------------------------------------------------------------------- #

from digest_sender import DigestSender  # noqa: E402

FOUNDER = 'alixgrosbard@gmail.com'
TODAY = _dt.datetime(2026, 6, 15, 8, 0)     # Mon Jun 15, 8am
TODAY_STR = '2026-06-15'
TOMORROW_STR = '2026-06-16'


def _sender(now=TODAY):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = FOUNDER
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    return s


def test_lead_blocked_helper_flags_marketing():
    s = _sender()
    assert s._subject_lead_blocked('30% off everything at Minted', {}) is True


def test_lead_blocked_helper_flags_leading_dollar(monkeypatch):
    # $-lead block is now gated on DOLLAR_GUARD_ENABLED (founder 2026-06-22).
    monkeypatch.setenv('DOLLAR_GUARD_ENABLED', '1')
    s = _sender()
    assert s._subject_lead_blocked('$250 tuition payment due', {}) is True
    assert s._subject_lead_blocked('USD 40 lunch balance', {}) is True


def test_lead_blocked_money_default_on_blocks(monkeypatch):
    # founder FINAL rule 2026-06-25: money-never-leads is DEFAULT-ON, so a
    # bill/$-led title is blocked by the money guard independent of DOLLAR_GUARD.
    monkeypatch.delenv('DOLLAR_GUARD_ENABLED', raising=False)
    monkeypatch.delenv('MONEY_LEAD_GUARD', raising=False)
    s = _sender()
    assert s._subject_lead_blocked('$250 tuition payment due', {}) is True


def test_lead_blocked_money_kill_switch_off_not_blocked(monkeypatch):
    # both money + dollar guards off -> a $-led bill title is NOT lead-blocked.
    monkeypatch.delenv('DOLLAR_GUARD_ENABLED', raising=False)
    monkeypatch.setenv('MONEY_LEAD_GUARD', '0')
    s = _sender()
    assert s._subject_lead_blocked('$250 tuition payment due', {}) is False


def test_lead_blocked_helper_flags_low_confidence():
    s = _sender()
    assert s._subject_lead_blocked('Some vague thing',
                                   {'low_confidence': True}) is True


def test_lead_blocked_helper_allows_normal_event():
    s = _sender()
    assert s._subject_lead_blocked('Picture Day', {}) is False
    # A $ amount MID-title (not leading) is fine.
    assert s._subject_lead_blocked('Field Day ($5 fee)', {}) is False


def test_subject_lead_falls_through_marketing_to_real_event():
    s = _sender()
    parsed = {
        'events': [
            # A marketing item dated soonest — must NOT lead.
            {'title': 'Artkive: 30% off your first box',
             'date': TODAY_STR, 'child': 'Family',
             'source_sender': 'shop@artkive.com'},
            # A real kid event tomorrow — should lead instead.
            {'title': 'Picture Day', 'date': TOMORROW_STR, 'child': 'Jack'},
        ],
        'action_items': [], 'items_to_bring': [], 'schedule_changes': [],
        'coming_up': [],
    }
    s._generate_html_v2(parsed, 2)
    subj = s._generate_subject_v2(parsed)
    assert 'Artkive' not in subj
    assert '30%' not in subj
    assert 'Picture Day' in subj


def test_subject_lead_falls_through_dollar_lead(monkeypatch):
    monkeypatch.setenv('DOLLAR_GUARD_ENABLED', '1')
    s = _sender()
    parsed = {
        'events': [
            {'title': '$1,250 tuition deposit', 'date': TODAY_STR,
             'child': 'Family'},
            {'title': 'Spring Concert', 'date': TOMORROW_STR, 'child': 'Mia'},
        ],
        'action_items': [], 'items_to_bring': [], 'schedule_changes': [],
        'coming_up': [],
    }
    s._generate_html_v2(parsed, 2)
    subj = s._generate_subject_v2(parsed)
    assert '$1,250' not in subj and '1,250' not in subj
    assert 'Spring Concert' in subj


def test_subject_all_blocked_falls_to_generic():
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Minted: shop the sale, save 40%', 'date': TODAY_STR,
             'child': 'Family', 'source_sender': 'shop@minted.com'},
        ],
        'action_items': [], 'items_to_bring': [], 'schedule_changes': [],
        'coming_up': [],
    }
    s._generate_html_v2(parsed, 1)
    subj = s._generate_subject_v2(parsed)
    # No marketing leaked; a clean generic/empty voice instead.
    assert 'Minted' not in subj and '40%' not in subj
    assert subj  # non-empty


# --- registered-school exemption (founder fix 2026-06-22): not a TLD check -----

from family_filters import apply_marketing_content_guard as _amcg


def test_com_school_commerce_exempted_via_registered_school_name():
    # a promo-shaped item from a .COM school sender naming the family's school
    # must be KEPT (the TLD check would have hidden it).
    items = [{'title': 'Spring sale: shop spirit wear, save 20%',
              'description': 'Order from Riverside Day School store',
              'source_sender': 'store@riversideday.com', 'event_id': 'e1'}]
    kept, filtered = _amcg(items, item_kind='event',
                           school_names=['Riverside Day School'])
    assert filtered == [] and len(kept) == 1


def test_com_school_commerce_exempted_via_watched_sender():
    items = [{'title': 'Use code SAVE15 for the holiday shop',
              'source_sender': 'news@somecamp.com', 'event_id': 'e2'}]
    kept, filtered = _amcg(items, item_kind='event',
                           school_senders=['somecamp.com'])
    assert filtered == [] and len(kept) == 1


def test_real_promo_with_no_school_context_still_flagged():
    # same promo, but NOT from/about a registered school -> still hidden.
    items = [{'title': 'Spring sale: shop now, 20% off sitewide, use code SPRING',
              'source_sender': 'deals@retailer.com', 'event_id': 'e3'}]
    kept, filtered = _amcg(items, item_kind='event',
                           school_names=['Riverside Day School'])
    assert len(filtered) == 1 and filtered[0].get('_filter_reason') == 'marketing_content'
