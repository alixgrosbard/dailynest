"""Stage 2 fuzzy dedup ignored child_name, so two DIFFERENT kids' same-amount
same-date payment reminders merged and one kid silently lost theirs (Aurora/Anaya
regression). The cross-kid guard blocks named!=named merges while preserving
blank/Family<->named dedup. Moves strictly safe: only prevents a merge.
"""
import uuid


def _add(db, task, deadline=None, child=None, src=None, item_type='action', user='u1'):
    return db.add_action_item(str(uuid.uuid4()), task, user, deadline=deadline,
                              child_name=child, source_email_id=src,
                              item_type=item_type)


def test_two_specific_kids_same_payment_stay_separate(temp_db):
    a = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Aurora', src='em-1')
    b = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Anaya', src='em-2')
    assert a != b  # two kids, two reminders


def test_same_kid_reminder_spam_still_dedups(temp_db):
    a = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Aurora', src='em-1')
    b = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Aurora', src='em-2')
    assert a == b


def test_blank_vs_named_still_dedups(temp_db):
    a = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Family', src='em-1')
    b = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Aurora', src='em-2')
    assert a == b  # one side generic -> still collapses
