"""Deterministic backstop for rule 2m: strip a FABRICATED ordinal ('#1' /
'Part 2' / 'Session 3') from an extracted title when the SOURCE email never
wrote that ordinal. A source-numbered series keeps its number. Pure/
deterministic; caller owns the MULTI_DATE_LIST_EXTRACTION flag.

Anchor (karyn.marciniak): silvermusic.org's 'Playing Party Dates: June 28,
July 19, August 9' minted 'Summer Lesson Playing Party #1' dated Aug 9 — the
'#1' is fabricated (the source listed plain dates, no numbers).
"""
from attribution_rules import strip_fabricated_ordinals


SILVER_BODY = ('Playing Party Dates: June 28, July 19, August 9 '
               'from 1-2pm at 72nd St.')


def _ev(title, gid='m1'):
    return {'title': title, 'child_name': 'Hazel', 'gmail_id': gid,
            'source_email_id': gid}


def test_fabricated_hash_ordinal_stripped():
    # The anchor: '#1' invented on a plain-date-list source -> stripped.
    pd = {'events': [_ev('Summer Lesson Playing Party #1')]}
    src = {'m1': {'subject': 'Summer Lesson Package', 'body': SILVER_BODY}}
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 1
    assert pd['events'][0]['title'] == 'Summer Lesson Playing Party'


def test_source_numbered_series_keeps_number():
    # Source itself writes 'Session 2' -> the ordinal is authoritative, kept.
    pd = {'events': [_ev('Recital Session 2')]}
    src = {'m1': {'subject': 'Recitals',
                  'body': 'Session 1: June 1. Session 2: June 8. Session 3: June 15.'}}
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 0
    assert pd['events'][0]['title'] == 'Recital Session 2'


def test_source_hash_number_keeps():
    # Source writes '#2' -> a '#2' title is authoritative.
    pd = {'events': [_ev('Playing Party #2')]}
    src = {'m1': {'subject': 'Parties', 'body': 'Party #1 June 28, Party #2 July 19.'}}
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 0
    assert pd['events'][0]['title'] == 'Playing Party #2'


def test_worded_ordinal_authorizes_hash_title():
    # Source says 'Part 3'; a title '#3' carries the SAME number -> kept.
    pd = {'events': [_ev('Field Trip #3')]}
    src = {'m1': {'subject': 'Trips', 'body': 'Part 3 of the series is on July 4.'}}
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 0


def test_single_date_title_no_ordinal_unaffected():
    # A plain title with no ordinal is untouched (nothing to strip).
    pd = {'events': [_ev('Silver Music Playing Party')]}
    src = {'m1': {'subject': 'x', 'body': SILVER_BODY}}
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 0
    assert pd['events'][0]['title'] == 'Silver Music Playing Party'


def test_number_only_in_source_does_not_authorize():
    # A bare '19' (a date) or '2pm' (a time) in the source is NOT an ordinal, so
    # a fabricated '#1' is still stripped even though digits appear in the body.
    pd = {'events': [_ev('Playing Party #1')]}
    src = {'m1': {'subject': 'x', 'body': SILVER_BODY}}  # has '19', '9', '1-2pm'
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 1
    assert pd['events'][0]['title'] == 'Playing Party'


def test_no_source_leaves_ordinal_alone():
    # Can't resolve a source -> conservative, we do NOT strip (never strip on a
    # guess). No gmail_id and no stored subject -> untouched.
    pd = {'events': [{'title': 'Playing Party #1', 'child_name': 'Hazel'}]}
    n = strip_fabricated_ordinals(pd, source_lookup={})
    assert n == 0
    assert pd['events'][0]['title'] == 'Playing Party #1'


def test_actions_and_change_fields_covered():
    # The strip runs across action_items (task field) too.
    pd = {'action_items': [
        {'task': 'RSVP for Playing Party #1', 'gmail_id': 'm1',
         'source_email_id': 'm1', 'child_name': 'Hazel'}]}
    src = {'m1': {'subject': 'x', 'body': SILVER_BODY}}
    n = strip_fabricated_ordinals(pd, source_lookup=src)
    assert n == 1
    assert pd['action_items'][0]['task'] == 'RSVP for Playing Party'


def test_fail_open_on_bad_input():
    # A non-dict row / missing lists never raises.
    assert strip_fabricated_ordinals({'events': [None, 'x']}, source_lookup={}) == 0
    assert strip_fabricated_ordinals({}, source_lookup={}) == 0
