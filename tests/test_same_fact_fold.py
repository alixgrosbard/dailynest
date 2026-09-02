"""One fact is one row, whatever said it (founder 2026-09-02).

Row hygiene folded twins only from the same source email or sender
domain. An invitation next to its reminder from a second sender, or the
school's notice next to the district's, kept two rows with the same
words on the same day. Now an exact title (articles and punctuation
aside), same day, same kid, folds across sources. Still never fuzzy.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import row_hygiene as rh


def _ev(title, date='2026-09-08', kid='Owen', sender='a@school.org', sid='s1'):
    return {'title': title, 'date': date, 'child': kid,
            'source_sender': sender, 'source_email_id': sid}


def test_same_words_same_day_fold_across_two_senders():
    a = _ev('First day of school', sender='office@school.org', sid='s1')
    b = _ev('The first day of school!', sender='news@district.k12.us', sid='s2')
    assert rh.are_duplicates(a, b, 'event')


def test_different_words_across_senders_stay_two_rows():
    a = _ev('CGPS: first day of school', sender='a@cgps.org', sid='s1')
    b = _ev('PS 198: first day of school', sender='b@ps198.org', sid='s2')
    assert not rh.are_duplicates(a, b, 'event')
    c = _ev('Medical form', sender='a@x.org', sid='s1')
    d = _ev('Permission form', sender='b@y.org', sid='s2')
    assert not rh.are_duplicates(c, d, 'action')


def test_same_words_on_two_days_or_two_kids_stay_two_rows():
    a = _ev('Soccer practice', date='2026-09-08')
    b = _ev('Soccer practice', date='2026-09-15', sender='b@y.org', sid='s2')
    assert not rh.are_duplicates(a, b, 'event')
    c = _ev('Soccer practice', kid='Owen')
    d = _ev('Soccer practice', kid='Maddie', sender='b@y.org', sid='s2')
    assert not rh.are_duplicates(c, d, 'event')


def test_fuzzy_overlap_across_senders_is_still_not_a_fold():
    a = _ev('Soccer practice at Riverside Park', sender='a@x.org', sid='s1')
    b = _ev('Soccer practice Riverside Park Tuesday', sender='b@y.org', sid='s2')
    assert not rh.are_duplicates(a, b, 'event')
    # Same source keeps the old fuzzy fold.
    c = _ev('Soccer practice Riverside Park Tuesday', sender='a@x.org', sid='s1')
    assert rh.are_duplicates(a, c, 'event')


def test_undated_same_words_from_two_senders_stay_two_rows():
    a = {'task': 'RSVP for the open house', 'child': '', 'source_sender': 'a@gymone.com'}
    b = {'task': 'RSVP for the open house', 'child': '', 'source_sender': 'b@gymtwo.com'}
    assert not rh.are_duplicates(a, b, 'action')
