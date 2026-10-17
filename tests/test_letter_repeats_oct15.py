"""The same fact was still printing twice after the title fold.

A confirmation can say "purchased" in one line and "general admission" at
the venue in the next, and a school's day off can be named on the calendar
row and only in the detail of the email row. Those are one fact. A
different count, a different audience, a different place, a different
school, or a different day stays two. No family is compared with another.
"""

import row_hygiene as rh
from letter_standard import one_fact_one_row


KIDS = ['Ava', 'Ben']
ORGS = ['Riverside School', 'North Day School']

PURCHASED = ('Two child tickets purchased; name will be on the guest list')
ADMISSION = ('Two child general admission tickets. '
             'Name will be on the guest list at Hempstead House.')


def _event(title, description='', date='', child='', time='', gmail_id=''):
    row = {'title': title, 'description': description, 'date': date,
           'child': child, 'time': time}
    if gmail_id:
        row['gmail_id'] = gmail_id
    return row


def _shown(rows):
    return ' '.join(
        (r.get('title') or '') + ' ' + (r.get('description') or '')
        for r in rows)


class TestTicketConfirmationFolds:
    def test_two_undated_wordings_become_one_row(self):
        rows = [_event(PURCHASED), _event(ADMISSION)]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        folded, _pairs = rh.fold_duplicates(rows, 'event', KIDS, ORGS)
        assert len(kept) == 1
        assert len(folded) == 1
        shown = _shown(kept)
        assert 'general admission' in shown
        assert 'Hempstead' in shown

    def test_the_same_event_said_two_ways_folds(self):
        rows = [
            _event('Castle day', PURCHASED),
            _event('Castle day', ADMISSION),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 1
        assert 'general admission' in _shown(kept)
        assert 'Hempstead' in _shown(kept)

    def test_a_row_that_names_the_event_folds_into_it(self):
        # The second row does not use the event's title. It names the
        # event in its own detail, and the ticket wording is the same
        # purchase.
        rows = [
            _event('School play', PURCHASED),
            _event(ADMISSION, 'For the school play.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 1
        assert 'general admission' in _shown(kept)
        assert 'school play' in _shown(kept).lower()

    def test_a_short_emailed_title_keeps_the_venue_wording(self):
        rows = [
            _event('Castle day', PURCHASED, gmail_id='m-1'),
            _event('Castle day', ADMISSION),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 1
        assert kept[0]['title'] == 'Castle day'
        shown = _shown(kept)
        assert 'general admission' in shown
        assert 'Hempstead' in shown

    def test_one_detail_says_the_purchase_once(self):
        detail = (
            'Hempstead House, Sands Point Preserve Conservancy, '
            '127 Middle Neck Road. '
            + PURCHASED + '. '
            + ADMISSION + ' '
            'Print the confirmation and bring it.'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        assert 'general admission' in collapsed
        assert 'Hempstead' in collapsed
        assert 'Print the confirmation' in collapsed
        assert '127 Middle Neck Road' in collapsed
        assert 'purchased' not in collapsed.lower()

    def test_a_missing_count_inside_one_detail_stays(self):
        # "Two" is the quantity. The next sentence does not repeat it,
        # so it must not be deleted.
        detail = (
            'Two tickets purchased; name will be on the guest list. '
            'General admission tickets. '
            'Name will be on the guest list at Hempstead House.'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'two' in lowered
        assert 'general admission' in lowered
        assert 'hempstead' in lowered
        assert 'guest list' in lowered

    def test_different_notes_in_parentheses_stay(self):
        detail = (
            'Tickets include lunch (vegetarian option available). '
            'Tickets include lunch (drinks sold separately).'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'vegetarian option available' in lowered
        assert 'drinks sold separately' in lowered
        rows = [
            _event('Castle day',
                   'Tickets include lunch (vegetarian option available).'),
            _event('Castle day',
                   'Tickets include lunch (drinks sold separately).'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_today_and_tomorrow_stay(self):
        detail = 'Tickets include lunch today. Tickets include lunch tomorrow.'
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'today' in lowered
        assert 'tomorrow' in lowered
        rows = [
            _event('Castle day', 'Tickets include lunch today.'),
            _event('Castle day', 'Tickets include lunch tomorrow.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_different_notes_in_brackets_stay(self):
        detail = (
            'Tickets include lunch [vegetarian option available]. '
            'Tickets include lunch [drinks sold separately].'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'vegetarian option available' in lowered
        assert 'drinks sold separately' in lowered
        rows = [
            _event('Castle day',
                   'Tickets include lunch [vegetarian option available].'),
            _event('Castle day',
                   'Tickets include lunch [drinks sold separately].'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_swapped_notes_stay_in_order(self):
        detail = (
            'Tickets include lunch (drinks sold separately). '
            'Tickets include drinks (lunch sold separately).'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'lunch (drinks sold separately)' in lowered
        assert 'drinks (lunch sold separately)' in lowered
        rows = [
            _event('Castle day',
                   'Tickets include lunch (drinks sold separately).'),
            _event('Castle day',
                   'Tickets include drinks (lunch sold separately).'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_order_and_confirm_stay_two_steps(self):
        detail = 'Order tickets by Friday. Confirm tickets by Friday.'
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'order' in lowered
        assert 'confirm' in lowered
        rows = [
            _event('Order tickets by Friday'),
            _event('Confirm tickets by Friday'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_north_school_is_not_north_high_school(self):
        detail = (
            'Name will be on the guest list at North School. '
            'Name will be on the guest list at North High School.'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'north school' in lowered
        assert 'north high school' in lowered
        plain = [
            _event('North School', date='2026-11-03'),
            _event('North High School', date='2026-11-03'),
        ]
        assert len(one_fact_one_row(plain, [], KIDS, ORGS)[0]) == 2
        assert len(rh.fold_duplicates(plain, 'event', KIDS, ORGS)[0]) == 2
        closed = [
            _event('North School: no school', date='2026-11-03'),
            _event('North High School: no school', date='2026-11-03'),
        ]
        assert len(one_fact_one_row(closed, [], KIDS, ORGS)[0]) == 2
        assert len(rh.fold_duplicates(closed, 'event', KIDS, ORGS)[0]) == 2
        venues = [
            _event('Name will be on the guest list at North School.'),
            _event('Name will be on the guest list at North High School.'),
        ]
        assert len(one_fact_one_row(venues, [], KIDS, ORGS)[0]) == 2
        assert len(rh.fold_duplicates(venues, 'event', KIDS, ORGS)[0]) == 2

    def test_a_negated_purchase_stays(self):
        detail = (
            'Tickets can be purchased at the door. '
            "Tickets can't be purchased at the door."
        )
        collapsed = rh.collapse_repeated_facts(detail)
        lowered = collapsed.lower()
        assert 'can be purchased' in lowered
        assert "can't be purchased" in lowered
        rows = [
            _event('Castle day', 'Tickets can be purchased at the door.'),
            _event('Castle day', "Tickets can't be purchased at the door."),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_the_same_sentence_twice_folds(self):
        detail = 'Tickets include lunch today. Tickets include lunch today .'
        collapsed = rh.collapse_repeated_facts(detail)
        assert collapsed.lower().count('today') == 1

    def test_an_unchanged_detail_is_the_same_text(self):
        detail = 'Bring a water bottle. Wear sneakers.'
        assert rh.collapse_repeated_facts(detail) == detail


class TestTicketConfirmationStaysTwo:
    def test_two_tickets_and_one_ticket_stay_two(self):
        rows = [
            _event(PURCHASED),
            _event('One child ticket purchased; name will be on the guest list'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_child_tickets_and_adult_tickets_stay_two(self):
        rows = [
            _event(PURCHASED),
            _event('Two adult tickets purchased; name will be on the guest list'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_the_same_words_at_two_venues_stay_two(self):
        rows = [
            _event('Two child tickets purchased; name will be on the '
                   'guest list at Hempstead House.'),
            _event('Two child tickets purchased; name will be on the '
                   'guest list at the Museum.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_clocks_hours_apart_stay_two(self):
        rows = [
            _event(PURCHASED, time='9:00 AM'),
            _event(ADMISSION, time='6:00 PM'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_a_shared_guest_list_does_not_hide_a_different_purchase(self):
        # The detail matches. The titles do not: two child tickets are not
        # one adult ticket.
        rows = [
            _event('Two child tickets purchased',
                   'Name will be on the guest list.'),
            _event('One adult ticket purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        shown = _shown(kept)
        assert 'Two child' in shown
        assert 'One adult' in shown or 'adult' in shown

    def test_the_same_wording_at_two_places_stays_two_events(self):
        castle = _event(
            'Castle day',
            'Two child tickets purchased; name will be on the guest list.')
        castle['location'] = 'Hempstead House'
        museum = _event(
            'Princess day',
            'Two child tickets purchased; name will be on the guest list.')
        museum['location'] = 'Children Museum'
        rows = [castle, museum]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        titles = {r['title'] for r in kept}
        assert titles == {'Castle day', 'Princess day'}

    def test_swapped_child_and_adult_counts_stay_two(self):
        # The numbers and the audiences are the same pile. Who each
        # number is for is not.
        rows = [
            _event('Two child tickets and one adult ticket purchased',
                   'Name will be on the guest list.'),
            _event('One child ticket and two adult tickets purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        blob = ' '.join(r['title'] for r in kept).lower()
        assert 'one adult' in blob
        assert 'two adult' in blob

    def test_swapped_counts_inside_one_detail_both_stay(self):
        detail = (
            'Two child tickets and one adult ticket purchased. '
            'Name will be on the guest list. '
            'One child ticket and two adult tickets purchased. '
            'Name will be on the guest list.'
        )
        collapsed = rh.collapse_repeated_facts(detail)
        assert 'one adult' in collapsed.lower()
        assert 'two adult' in collapsed.lower()

    def test_general_admission_counts_stay_two(self):
        # Words between the number and "ticket" do not hide the number.
        rows = [
            _event('Two general admission tickets purchased',
                   'Name will be on the guest list.'),
            _event('One general admission ticket purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        assert rh.detail_same_fact(rows[0], rows[1], 'event', KIDS, ORGS) is False

    def test_general_admission_audiences_stay_two(self):
        rows = [
            _event('Child general admission tickets',
                   'Name will be on the guest list.'),
            _event('Adult general admission tickets',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        assert rh.detail_same_fact(rows[0], rows[1], 'event', KIDS, ORGS) is False

    def test_vip_counts_stay_two(self):
        rows = [
            _event('Two VIP tickets purchased',
                   'Name will be on the guest list.'),
            _event('One VIP ticket purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_reserved_lawn_counts_stay_two(self):
        rows = [
            _event('Two reserved lawn tickets purchased',
                   'Name will be on the guest list.'),
            _event('One reserved lawn ticket purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_lawn_audiences_stay_two(self):
        rows = [
            _event('Child lawn tickets purchased',
                   'Name will be on the guest list.'),
            _event('Adult lawn tickets purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_an_unclear_mix_in_front_of_one_ticket_word_stays_two(self):
        # "Two child and one adult" in front of a single "tickets" does
        # not say which number goes with which, so it cannot swallow a
        # clearer row.
        rows = [
            _event('Two child and one adult general admission tickets',
                   'Name will be on the guest list.'),
            _event('One lawn ticket purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert rh.detail_same_fact(rows[0], rows[1], 'event', KIDS, ORGS) is False

    def test_a_count_after_for_stays_two(self):
        rows = [
            _event('Tickets for two children.',
                   'Name will be on the guest list.'),
            _event('Tickets for one child.',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        assert rh.detail_same_fact(rows[0], rows[1], 'event', KIDS, ORGS) is False
        assert rh._purchase_pairs(rows[0]['title']) == frozenset({('2', 'child')})
        assert rh._purchase_pairs(rows[1]['title']) == frozenset({('1', 'child')})

    def test_a_colon_count_stays_two(self):
        rows = [
            _event('Castle day',
                   'Tickets: 2 adults. Name will be on the guest list.'),
            _event('Castle day',
                   'Tickets: 1 adult. Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        assert rh._purchase_pairs(rows[0]['description']) == frozenset({('2', 'adult')})
        assert rh._purchase_pairs(rows[1]['description']) == frozenset({('1', 'adult')})

    def test_an_x_count_stays_two(self):
        rows = [
            _event('Castle day',
                   'Adult tickets x2. Name will be on the guest list.'),
            _event('Castle day',
                   'Adult tickets x1. Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        assert rh._purchase_pairs('Adult tickets x2') == frozenset({('2', 'adult')})
        assert rh._purchase_pairs('Adult tickets x1') == frozenset({('1', 'adult')})

    def test_the_same_vip_purchase_still_folds(self):
        rows = [
            _event('Two VIP tickets purchased. '
                   'Name will be on the guest list.'),
            _event('Two VIP general admission tickets. '
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 1
        assert 'general admission' in _shown(kept)

    def test_child_and_adult_without_numbers_stay_two(self):
        rows = [
            _event('Child tickets purchased',
                   'Name will be on the guest list.'),
            _event('Adult tickets purchased',
                   'Name will be on the guest list.'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_two_events_at_the_same_place_stay_two(self):
        # The ticket note matches and the building matches. The events
        # do not. Neither title mentions the other.
        play = _event(
            'School play',
            'Two child tickets purchased. Name will be on the guest list.',
            date='2026-11-03')
        play['location'] = 'Community Center'
        show = _event(
            'Magic show',
            'Two child tickets purchased. Name will be on the guest list.',
            date='2026-11-03')
        show['location'] = 'Community Center'
        rows = [play, show]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2
        assert {r['title'] for r in kept} == {'School play', 'Magic show'}

    def test_different_event_names_stay_two(self):
        rows = [
            _event('Castle day', PURCHASED),
            _event('Princess day', ADMISSION),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2


class TestSchoolDayOffFoldsOnce:
    def test_the_calendar_row_and_the_email_row_are_one_day(self):
        rows = [
            _event('Riverside School: Election Day (no school)',
                   'Riverside School · Riverside schools closed.',
                   date='2026-11-03'),
            _event("North Day School: Professional Development Day (No School)",
                   'North Day School is closed.',
                   date='2026-11-03', child='Ben'),
            _event('Election Day - schools closed',
                   'Riverside School (Greenwich Public Schools)',
                   date='2026-11-03', child='Ava'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        titles = [r['title'] for r in kept]
        assert any('North Day School' in title for title in titles)
        election = [title for title in titles if 'Election' in title
                    or 'election' in title]
        assert len(election) == 1
        assert len(rh.fold_duplicates(rows, 'event', KIDS, ORGS)[0]) == 2

    def test_two_schools_on_election_day_stay_two(self):
        rows = [
            _event('Lincoln Elementary School: Election Day (no school)',
                   date='2026-11-03'),
            _event('Lincoln High School: Election Day (no school)',
                   date='2026-11-03'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_the_same_closure_on_two_dates_stays_two(self):
        rows = [
            _event('Riverside School: Election Day (no school)',
                   date='2026-11-03'),
            _event('Election Day - schools closed',
                   'Riverside School',
                   date='2026-11-04'),
        ]
        kept, _actions, _dropped = one_fact_one_row(rows, [], KIDS, ORGS)
        assert len(kept) == 2

    def test_a_one_day_note_stays_beside_a_longer_break(self):
        day = _event('Riverside School: Election Day (no school)',
                     'The after-school center stays open.',
                     date='2026-11-03')
        span = _event('Election Day - schools closed',
                      'Riverside School',
                      date='2026-11-03')
        span['end_date'] = '2026-11-04'
        kept, _actions, _dropped = one_fact_one_row([day, span], [], KIDS, ORGS)
        assert len(kept) == 2


def _visible(html):
    import re
    text = re.sub(r'<style[\s\S]*?</style>', ' ', html or '', flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    return re.sub(r'\s+', ' ', text)


def _built_letter(events):
    """The one-brain letter, drawn the same way a send draws it."""
    from datetime import datetime
    from digest_sender import DigestSender
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 15, 7, 0)
    sender._evening_letter_active_cache = False
    data = {'_one_brain_two_layer': True, 'action_items': [],
            'events': events}
    html = sender._generate_html_v2_one_brain(data, 2)
    return html, _visible(html)


class TestTheLetterBuilderPrintsItOnce:
    def test_two_ticket_rows_become_one_row_in_the_letter(self):
        html, visible = _built_letter([
            {'title': 'Castle day', 'date': '2026-11-01',
             'description': PURCHASED},
            {'title': 'Castle day', 'date': '2026-11-01',
             'description': ADMISSION},
        ])
        assert html.count('data-dn-one-brain-row="1"') == 1
        lowered = visible.lower()
        assert 'general admission' in lowered
        assert 'hempstead' in lowered
        assert lowered.count('guest list') == 1

    def test_one_detail_that_says_the_purchase_twice_prints_it_once(self):
        detail = (
            'Hempstead House, Sands Point Preserve Conservancy, '
            '127 Middle Neck Road. '
            + PURCHASED + '. ' + ADMISSION
            + ' Print the confirmation and bring it.'
        )
        html, visible = _built_letter([{
            'title': 'Princess and Villains Day at the Castle',
            'date': '2026-11-01',
            'description': detail,
        }])
        assert html.count('data-dn-one-brain-row="1"') == 1
        lowered = visible.lower()
        assert 'two child' in lowered
        assert 'general admission' in lowered
        assert 'hempstead' in lowered
        assert 'print the confirmation' in lowered
        assert lowered.count('guest list') == 1
        assert 'purchased' not in lowered
