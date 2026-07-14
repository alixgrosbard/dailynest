"""FIX 4 (2026-07-11, juliegessin) — conditional / fine-print boilerplate never
mints a digest item.

A payment-receipt escape clause ("To cancel or stop a scheduled auto-debit
payment, contact BBTM at (888) 868-8828 no later than three business days before
the scheduled payment date") was extracted as a dated kid task. A CONDITIONAL
("IF you want to cancel, THEN do Y") is never an obligation. The deterministic
backstop hides these recoverably (reason 'boilerplate_fineprint'); an affirmative
imperative obligation ("Cancel the reservation by Friday") survives untouched.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from family_filters import (
    is_conditional_fineprint_task,
    apply_conditional_fineprint_guard,
)

BBTM = ('To cancel or stop a scheduled auto-debit payment, contact BBTM at '
        '(888) 868-8828 no later than three business days before the scheduled '
        'payment date')


# ---- predicate ---------------------------------------------------------------

class TestPredicate:
    def test_exact_bbtm_shape_is_fineprint(self):
        assert is_conditional_fineprint_task(BBTM) is True

    def test_to_escape_verb_variants(self):
        for t in (
            'To cancel your subscription, call 1-800-...',
            'To stop these payments, log in and disable autopay',
            'To change your billing date, contact support',
            'To dispute a charge, reply within 30 days',
            'To unsubscribe, click the link below',
            'To opt out of SMS, reply STOP',
        ):
            assert is_conditional_fineprint_task(t) is True, t

    def test_if_you_and_should_you_variants(self):
        for t in (
            'If you wish to cancel, contact the office',
            'If you would like to opt out, reply here',
            "If you'd like to dispute this charge, contact billing",
            'If you no longer want statements, update preferences',
            'Should you need to change your payment method, log in',
        ):
            assert is_conditional_fineprint_task(t) is True, t

    def test_catalog_enrollment_option_variants(self):
        # Course-catalog OPTIONS — conditional enrollment phrasing minted one
        # row per class in a brochure. Extended guard (2026-07, alixgrosbard
        # YMCA catalog: source 19ea4e7d4afc0ddb -> 51 rows). Must match.
        for t in (
            'If enrolling in YMCA Swim, bring goggles and a towel',
            'If enrolling in the after-school chess club, pay by Friday',
            'If your child is taking the pottery class, bring a smock',
            'If your child selects basketball, cleats required',
            'If you choose to sign up for the coding elective, laptop needed',
            'If you sign up for the art class, supplies are extra',
            'For beginner swim classes, arrive 10 minutes early',
            'For after-school classes, register online by Sept 1',
        ):
            assert is_conditional_fineprint_task(t) is True, t

    def test_real_obligations_survive(self):
        # Affirmative imperatives — NOT conditional. Must NOT match.
        for t in (
            'Cancel the reservation by Friday',
            'Submit the deposit by Aug 1',
            'Change into gym clothes before practice',
            "Sign Jack's field trip permission slip",
            'Stop by the front office to pick up the packet',
            'Update your contact information in Magnus Health',
            'Remove your child from the carpool list before Monday',
            # Near-miss "For <event>, <imperative>" phrasings that must NOT
            # trip the new "For ... classes" catalog rule (no "classes" token).
            'For the field trip, sign the permission slip',
            'For picture day, wear the school uniform',
        ):
            assert is_conditional_fineprint_task(t) is False, t

    def test_to_verb_without_comma_not_matched(self):
        # "To cancel call the office" (no comma) is a run-on imperative-ish
        # instruction, not the protasis-comma fine-print shape. Conservative:
        # we only fire on the comma-delimited conditional clause.
        assert is_conditional_fineprint_task('To cancel call the office') is False

    def test_empty_and_none(self):
        assert is_conditional_fineprint_task('') is False
        assert is_conditional_fineprint_task(None) is False


# ---- guard (kept / filtered contract) ----------------------------------------

class TestGuard:
    def test_bbtm_row_hidden_with_reason(self):
        items = [{'task': BBTM, 'child': 'Levi', 'deadline': '2026-07-15'}]
        kept, filtered = apply_conditional_fineprint_guard(items, item_kind='action')
        assert kept == []
        assert len(filtered) == 1
        assert filtered[0]['_filter_reason'] == 'boilerplate_fineprint'

    def test_real_obligation_kept(self):
        items = [{'task': 'Cancel the reservation by Friday', 'child': 'Levi'}]
        kept, filtered = apply_conditional_fineprint_guard(items, item_kind='action')
        assert len(kept) == 1
        assert filtered == []

    def test_mixed_batch_splits(self):
        items = [
            {'task': BBTM, 'child': 'Levi'},
            {'task': "Sign Jack's permission slip", 'child': 'Jack'},
            {'task': 'If you wish to opt out, reply STOP', 'child': 'Levi'},
        ]
        kept, filtered = apply_conditional_fineprint_guard(items, item_kind='action')
        assert len(kept) == 1
        assert kept[0]['task'] == "Sign Jack's permission slip"
        assert len(filtered) == 2

    def test_event_kind_uses_title(self):
        items = [{'title': BBTM, 'child': 'Levi', 'date': '2026-07-15'}]
        kept, filtered = apply_conditional_fineprint_guard(items, item_kind='event')
        assert kept == []
        assert len(filtered) == 1

    def test_already_hidden_row_kept(self):
        # A row the caller already hid is not re-processed.
        items = [{'task': BBTM, 'hidden_at': '2026-07-11T00:00:00'}]
        kept, filtered = apply_conditional_fineprint_guard(items, item_kind='action')
        assert len(kept) == 1
        assert filtered == []

    def test_user_recovered_row_kept(self):
        items = [{'task': BBTM, 'user_unhidden_at': '2026-07-11T00:00:00'}]
        kept, filtered = apply_conditional_fineprint_guard(items, item_kind='action')
        assert len(kept) == 1
        assert filtered == []

    def test_non_dict_passthrough(self):
        kept, filtered = apply_conditional_fineprint_guard(
            ['not a dict'], item_kind='action')
        assert kept == ['not a dict']
        assert filtered == []

    def test_empty_input(self):
        assert apply_conditional_fineprint_guard(None) == ([], [])
        assert apply_conditional_fineprint_guard([]) == ([], [])
