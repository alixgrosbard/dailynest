"""The nightly check reads the letter that was DELIVERED.

A repeat, or a to-do left standing beside the event it belongs to, has to
show up as a failing check the next morning. These fixtures are the exact
row HTML the one-brain renderer emits, carrying rows that really shipped
on 2026-09-20.
"""

import pytest
import digest_qa_checks as qa


@pytest.fixture(autouse=True)
def _old_letter_layout(monkeypatch):
    """This file pins the pre-2026-09-29 letter: to-dos nested under their
    events and no five-item cap. The bottom-list layout has its own tests
    in tests/test_letter_extra_work.py."""
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    monkeypatch.setenv('TODO_CAP', '0')



def _row(title, date='', time='', nested=False, kid=''):
    attrs = ' data-dn-context-action="1"' if nested else ''
    shown = ('To do: ' + title) if nested else title
    clock = (f'<span class="dn-row-time"> &middot; {time}</span>'
             if time else '')
    day = f'<div class="dn-row-date">{date}</div>' if date else ''
    pill = f'<td class="dn-kid-cell">{kid}</td>' if kid else ''
    return (f'<table class="dn-row" data-dn-one-brain-row="1"{attrs}>'
            '<tr><td class="dn-row-cell">' + day +
            '<table class="dn-title-row"><tr><td class="dn-title-cell">'
            f'<div class="dn-row-title">{shown}{clock}</div></td>' + pill +
            '</tr></table></td></tr></table>')


def _letter(*rows):
    return '<html><body>' + ''.join(rows) + '</body></html>'


KIDS = [{'name': 'Ari', 'school': 'Horace Mann'},
        {'name': 'Isabel', 'school': 'Rodeph Sholom School'}]


class TestParsingTheDeliveredLetter:
    def test_it_reads_the_day_the_time_and_the_pill_off_each_row(self):
        rows = qa.parse_rendered_rows(_letter(
            _row('Horace Mann: Thursday Chess ASP', 'Thu, Sep 24', '5:25 PM',
                 kid='Ari'),
            _row("Meet Ari's Chess ASP bus", 'Due Thu, Sep 24', nested=True)))
        assert [r['title'] for r in rows] == [
            'Horace Mann: Thursday Chess ASP', "Meet Ari's Chess ASP bus"]
        assert rows[0]['time'] == '5:25 PM'
        assert rows[0]['child'] == 'Ari'
        # "Thu, Sep 24" and "Due Thu, Sep 24" are the same day.
        assert rows[0]['date'] == rows[1]['date'] != ''
        assert rows[1]['_nested'] and rows[1]['_parent'] == 0

    def test_a_time_range_does_not_stay_stuck_to_the_title(self):
        rows = qa.parse_rendered_rows(_letter(
            _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM to 4:30 PM')))
        assert rows[0]['title'] == 'ECFS Homecoming'
        assert rows[0]['time'] == '11:30 AM'

    def test_an_undated_row_carries_no_day(self):
        rows = qa.parse_rendered_rows(_letter(_row("Blake's 5th Birthday")))
        assert rows[0]['date'] == ''


class TestTheRepeatCheck:
    def test_it_names_a_letter_that_says_one_thing_twice(self):
        # Erica Cohn, delivered 2026-09-20.
        html = _letter(
            _row('Danceworks: Ballet/Tap class', 'Tue, Sep 22'),
            _row('Danceworks: Tuesday Ballet/Tap', 'Tue, Sep 22'))
        findings = qa.check_repeated_rows(html, user='e@x.com')
        assert [f.check_id for f in findings] == ['repeated_rows']
        assert 'Ballet/Tap class' in findings[0].message

    def test_a_to_do_under_its_own_event_is_not_a_repeat(self):
        # Blair Rosenberg, delivered 2026-09-20: this one nested correctly.
        html = _letter(
            _row("Sofia's 7th Birthday Bowling Party", 'Sat, Oct 3'),
            _row("RSVP to Sofia's 7th birthday bowling party", 'Due Sat, Oct 3',
                 nested=True))
        assert qa.check_repeated_rows(html, user='b@x.com') == []

    def test_a_clean_letter_says_nothing(self):
        # Frances Fontaine, delivered 2026-09-19: the same class on four
        # different days is four rows and always was.
        html = _letter(_row('4T Swim', 'Tue, Sep 22'),
                       _row('4T Swim', 'Fri, Sep 25'),
                       _row('4T Swim', 'Wed, Sep 30'))
        assert qa.check_repeated_rows(html, user='f@x.com') == []

    def test_a_letter_with_one_row_is_never_a_repeat(self):
        assert qa.check_repeated_rows(_letter(_row('Picture day', 'Mon')),
                                      user='x@x.com') == []

    def test_empty_html_is_not_a_crash(self):
        assert qa.check_repeated_rows('', user='x@x.com') == []
        assert qa.check_orphaned_context_rows(None, user='x@x.com') == []


class TestTheMisplacedContextCheck:
    def test_it_names_a_to_do_standing_beside_its_own_event(self):
        # Jen Himmel, delivered 2026-09-20.
        html = _letter(
            _row('Horace Mann: Coffee Hour with Mrs. Neuwirth', 'Thu, Sep 24',
                 '9:00 AM'),
            _row('RSVP to Lower Division Coffee Hour with Mrs. Neuwirth',
                 'Thu, Sep 24'))
        findings = qa.check_orphaned_context_rows(html, user='j@x.com',
                                                  children=KIDS)
        assert [f.check_id for f in findings] == ['orphaned_context_row']
        assert 'belongs under' in findings[0].message

    def test_an_already_nested_to_do_is_not_reported(self):
        html = _letter(
            _row('Horace Mann: Coffee Hour with Mrs. Neuwirth', 'Thu, Sep 24'),
            _row('RSVP to Lower Division Coffee Hour with Mrs. Neuwirth',
                 'Due Thu, Sep 24', nested=True))
        assert qa.check_orphaned_context_rows(html, user='j@x.com',
                                              children=KIDS) == []

    def test_a_standalone_errand_is_left_alone(self):
        html = _letter(_row('Munsey Park: Fall NWEA Math', 'Thu, Sep 24'),
                       _row("Add funds to Della's MySchoolBucks", 'Thu, Sep 24'))
        assert qa.check_orphaned_context_rows(html, user='j@x.com') == []

    def test_one_to_do_is_never_reported_as_belonging_under_another(self):
        # Karyn Marciniak, delivered 2026-09-20: two wordings of one errand.
        # That is a repeat, not a row in the wrong place.
        html = _letter(
            _row('Create a name tag with your cell number before RE',
                 'Sun, Sep 20'),
            _row('Make Sunday name tags with a cell number', 'Sun, Sep 20'))
        assert qa.check_orphaned_context_rows(html, user='k@x.com') == []
        assert [f.check_id for f in qa.check_repeated_rows(html, user='k@x.com')
                ] == ['repeated_rows']


class TestTheTwoChecksDoNotBothClaimOneRow:
    def test_a_misplaced_to_do_is_reported_once_as_misplaced(self):
        html = _letter(
            _row('Horace Mann: Coffee Hour with Mrs. Neuwirth', 'Thu, Sep 24'),
            _row('RSVP to Lower Division Coffee Hour with Mrs. Neuwirth',
                 'Thu, Sep 24'))
        assert qa.check_repeated_rows(html, user='j@x.com', children=KIDS) == []
        assert len(qa.check_orphaned_context_rows(
            html, user='j@x.com', children=KIDS)) == 1


class TestTheRepeatCheckComparesLikeWithLike:
    def test_an_ask_about_an_event_is_not_the_event_written_twice(self):
        # Meg Vlasto, delivered 2026-09-20: the to-do already sits under
        # the Tuesday try-out, and the Saturday try-out is a second
        # occurrence, not a repeat of the ask.
        html = _letter(
            _row('Westside MMA: Little Champs BBT try-out', 'Tue, Sep 22',
                 '10:30 AM', kid='Louie'),
            _row('Tell Westside MMA Louie can be invited to Little Champs BBT',
                 nested=True, kid='Louie'),
            _row('Westside MMA: Little Champs BBT try-out', 'Sat, Sep 26',
                 '10:30 AM', kid='Louie'))
        assert qa.check_repeated_rows(html, user='m@x.com') == []
