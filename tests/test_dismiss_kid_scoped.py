"""P0 #4/#15: dismiss over-reach. Dismissing one kid's recurring item must not
bury a DIFFERENT kid's same-named item, and an action dismiss must not bury a
different trip's event. Kept backward-compatible: an unscoped (shared/Family)
dismiss still suppresses broadly, so the 'dismiss the recurring weekly thing'
feature is preserved (no recency window — a dismissed weekly re-send stays
dismissed)."""
from canonical_assembly import matches_dismissed_scoped

REG = [{'name': 'Maya'}, {'name': 'Leo'}]


def test_same_kid_same_topic_suppressed():
    d = [{'title': 'Soccer Practice', 'kid': 'Maya', 'kind': 'event'}]
    assert matches_dismissed_scoped('Soccer Practice', 'Maya', 'event', d, REG) is True


def test_sibling_same_topic_NOT_suppressed():
    # The headline bug: Maya's dismiss must not bury Leo's soccer practice.
    d = [{'title': 'Soccer Practice', 'kid': 'Maya', 'kind': 'event'}]
    assert matches_dismissed_scoped('Soccer Practice', 'Leo', 'event', d, REG) is False


def test_shared_dismiss_applies_to_any_kid():
    d = [{'title': 'Pizza Lunch', 'kid': 'Family', 'kind': 'event'}]
    assert matches_dismissed_scoped('Pizza Lunch', 'Leo', 'event', d, REG) is True
    assert matches_dismissed_scoped('Pizza Lunch', 'Family', 'event', d, REG) is True


def test_plain_string_dismiss_is_backward_compatible_shared():
    # Old recurring-dismiss data (no kid) still suppresses (preserves #22).
    assert matches_dismissed_scoped('Parent Survey', 'Maya', 'event',
                                    ['Complete the Parent Survey'], REG) is True


def test_cross_type_requires_full_title():
    # Action 'Submit Permission Slip' must NOT bury a different trip's
    # 'Permission Slip' event (same core, different type, different title).
    d = [{'title': 'Submit Permission Slip', 'kid': 'Family', 'kind': 'action'}]
    assert matches_dismissed_scoped('Permission Slip', 'Family', 'event', d, REG) is False
    # But the exact same titled item across types still collapses.
    d2 = [{'title': 'Permission Slip', 'kid': 'Family', 'kind': 'action'}]
    assert matches_dismissed_scoped('Permission Slip', 'Family', 'event', d2, REG) is True


def test_one_word_core_never_blankets():
    d = [{'title': 'Assembly', 'kid': 'Family', 'kind': 'event'}]
    assert matches_dismissed_scoped('Assembly', 'Family', 'event', d, REG) is False
