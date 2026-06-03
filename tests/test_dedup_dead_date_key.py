"""Audit #20: the cross-inbox raw dedup keyed on email['sent_date'] — a field
gmail_client never populates (it sets 'date'). So the date component was always
'' and the key collapsed to (subject, sender). A portal sending "Your child's
weekly update" for Mia AND for Leo (same subject/sender) then collapsed to one
and the second child's email VANISHED silently. Fix: read the real 'date' field
(with sent_date fallback) AND fold a normalized body fingerprint into the key so
two genuinely-different same-subject emails both survive, while byte-identical
cross-inbox copies still collapse.
"""
from claude_parser import dedup_raw_emails


def _email(subject, sender, message_id, body, date='Mon, 01 Jun 2026 09:00:00 +0000'):
    # Production shape: gmail_client populates 'date', NOT 'sent_date'.
    return {'subject': subject, 'sender': sender, 'date': date,
            'message_id': message_id, 'body': body}


def test_two_kids_same_subject_both_survive():
    # The Mia/Leo bug: same portal subject + sender + send time, DIFFERENT bodies.
    mia = _email("Your child's weekly update", "portal@school.edu", "m1",
                 "Mia had a wonderful week in first grade. Reading is going great.")
    leo = _email("Your child's weekly update", "portal@school.edu", "m2",
                 "Leo had a busy week in third grade. Lots of science this week.")
    out = dedup_raw_emails([mia, leo])
    assert len(out) == 2, "two different children's updates must not collapse"


def test_true_cross_inbox_copy_still_collapses():
    # The same email received by both paired parents (identical content).
    mom = _email("Picture Day Reminder", "school@abc.edu", "msg-mom",
                 "Picture Day is Thursday. Wear your uniform.")
    dad = _email("Picture Day Reminder", "school@abc.edu", "msg-dad",
                 "Picture Day is Thursday. Wear your uniform.")
    out = dedup_raw_emails([mom, dad])
    assert len(out) == 1, "identical cross-inbox copies must still dedup"


def test_punctuation_only_bodies_do_not_collide():
    # senior-review #2: two emails whose bodies normalize to '' (only
    # punctuation/whitespace) must NOT collide on an empty fingerprint and
    # drop the second. Raw-length salt distinguishes them.
    a = _email("Emma's Birthday", "noreply@evite.com", "a", "---\n---")
    b = _email("Emma's Birthday", "noreply@evite.com", "b", "\n\n   \n")
    out = dedup_raw_emails([a, b])
    assert len(out) == 2


def test_real_date_field_distinguishes_two_weeks():
    # Same subject/sender/body recurring on different send dates → both kept
    # (the real 'date' field is now read instead of the dead 'sent_date').
    wk1 = _email("Weekly Update", "portal@school.edu", "w1", "See the calendar.",
                 date='Mon, 01 Jun 2026 09:00:00 +0000')
    wk2 = _email("Weekly Update", "portal@school.edu", "w2", "See the calendar.",
                 date='Mon, 08 Jun 2026 09:00:00 +0000')
    out = dedup_raw_emails([wk1, wk2])
    assert len(out) == 2
