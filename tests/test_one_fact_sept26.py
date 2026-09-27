"""One fact, one row: the two repeats in Alix's Saturday letter.

Both cases are rows from the letter delivered 2026-09-26 (Resend HTML):
"ECFS Homecoming · 11:30 AM" printed right above "Ethical Culture
Fieldston School: Homecoming canceled", and "Indigenous Peoples' Day -
school closed" printed twice on Oct 12, once from her store and once
straight from the school's published calendar.
"""
import copy

import row_hygiene as rh
import school_calendar as sc

KIDS = ['Jack', 'Lucie']
ORGS = ['Ethical Culture Fieldston School']
CHILDREN = [{'name': 'Jack', 'school': ORGS[0], 'grade': '2'},
            {'name': 'Lucie', 'school': ORGS[0], 'grade': 'PreK'}]

LIVE = {'title': 'ECFS Homecoming', 'date': '2026-09-26', 'time': '11:30 AM',
        'child': '', 'location': 'Fieldston campus',
        'description': 'All-school Homecoming; optional one-hour volunteer shifts.',
        'gmail_id': 'a1'}
CANCELED = {'title': 'Ethical Culture Fieldston School: Homecoming canceled',
            'date': '2026-09-26', 'child': 'Jack,Lucie',
            'description': "Canceled due to the anticipated nor'easter.",
            'gmail_id': 'a2'}


class TestCancellationReplacesTheEvent:
    def test_homecoming_and_its_cancellation_are_one_row(self):
        assert rh.canceled_twin(LIVE, CANCELED, KIDS, ORGS)
        kept, dropped = rh.drop_canceled_originals(
            [copy.deepcopy(LIVE), copy.deepcopy(CANCELED)], KIDS, ORGS)
        assert [r['title'] for r in kept] == [CANCELED['title']]
        assert [live['title'] for live, _ in dropped] == ['ECFS Homecoming']

    def test_the_league_named_in_the_words_or_before_the_colon(self):
        assert rh.canceled_twin(
            {'title': 'West Side Little League game', 'date': '2026-09-26'},
            {'title': 'West Side Little League: Saturday games cancelled',
             'date': '2026-09-26'})

    def test_a_different_day_is_a_different_event(self):
        assert not rh.canceled_twin(dict(LIVE, date='2026-09-27'),
                                    CANCELED, KIDS, ORGS)

    def test_a_cancellation_of_something_else_leaves_the_event(self):
        assert not rh.canceled_twin(
            {'title': 'Soccer game', 'date': '2026-09-26'},
            {'title': 'Soccer practice canceled', 'date': '2026-09-26'})
        assert not rh.canceled_twin(
            {'title': 'Homecoming Dance', 'date': '2026-09-26'},
            {'title': 'Homecoming canceled', 'date': '2026-09-26'})

    def test_a_short_word_is_not_enough(self):
        assert not rh.canceled_twin({'title': 'Game', 'date': '2026-09-26'},
                                    {'title': 'Game canceled',
                                     'date': '2026-09-26'})

    def test_another_kid_or_another_school_is_not_this_event(self):
        assert not rh.canceled_twin(
            {'title': 'Soccer practice', 'date': '2026-09-26', 'child': 'Jack'},
            {'title': 'Soccer practice canceled', 'date': '2026-09-26',
             'child': 'Lucie'}, KIDS)
        assert not rh.canceled_twin(
            {'title': 'LMMS: Homecoming', 'date': '2026-09-26'},
            {'title': 'Harrison HS: Homecoming canceled', 'date': '2026-09-26'})

    def test_a_published_calendar_day_is_never_called_off(self):
        holiday = {'title': 'Veterans Day - holiday', 'date': '2026-11-11',
                   '_school_calendar': True, 'school_calendar_key': 'placerita'}
        assert not rh.canceled_twin(
            holiday, {'title': 'Placerita Junior High: Veterans Day holiday '
                               'postponed', 'date': '2026-11-11'})

    def test_moved_or_rescheduled_is_not_a_cancellation(self):
        assert not rh.canceled_twin(
            {'title': 'Homecoming', 'date': '2026-09-26'},
            {'title': 'Homecoming rescheduled', 'date': '2026-09-26'})
        assert not rh.canceled_twin(
            {'title': 'Veterans Day - holiday', 'date': '2026-11-11'},
            {'title': 'Placerita Junior High: Veterans Day holiday postponed',
             'date': '2026-11-11'})

    def test_the_finalizer_keeps_only_the_cancellation(self):
        import oneshot_digest as od
        out = od.finalize_one_brain_letter(
            {'events': [copy.deepcopy(LIVE), copy.deepcopy(CANCELED)],
             'action_items': [], '_one_brain_two_layer': True},
            CHILDREN, today_iso='2026-09-26')
        titles = [e['title'] for e in out['events']]
        assert titles == [CANCELED['title']]


INDIGENOUS = "Indigenous Peoples' Day - school closed"
STORED = {'title': INDIGENOUS, 'date': '2026-10-12', 'child': 'Jack,Lucie',
          'location': ORGS[0], 'id': '2be66083',
          'description': 'No school; childcare-planning day for Jack and Lucie.',
          'source_subject': 'published school calendar'}
CALENDAR_COPY = {'title': INDIGENOUS, 'date': '2026-10-12', 'time': '',
                 'child': 'Jack,Lucie', 'location': ORGS[0],
                 'description': 'Published school calendar',
                 'source_subject': 'published school calendar', 'gmail_id': '',
                 'source': 'school_calendar', '_school_calendar': True,
                 '_school_calendar_kind': 'no_school',
                 '_school_calendar_key': 'ecfs',
                 '_school_calendar_children': KIDS}


class TestSchoolHolidayOnce:
    def test_two_kids_written_without_a_space_still_cover_the_day(self):
        """The kid-tag rule writes "Jack,Lucie"; a whitespace split read it
        as one unknown kid and the calendar added the day again."""
        for label in ('Jack,Lucie', 'Jack, Lucie', 'Jack · Lucie', 'Jack & Lucie'):
            row = dict(STORED, child=label)
            assert sc._existing_covers_published_rows(
                [row], {'date': '2026-10-12', 'title': INDIGENOUS}, 'ecfs',
                ORGS[0], KIDS, KIDS), label

    def test_kids_at_another_school_do_not_cover_it(self):
        row = dict(STORED, child='Maya,Theo')
        assert not sc._existing_covers_published_rows(
            [row], {'date': '2026-10-12', 'title': INDIGENOUS}, 'ecfs',
            ORGS[0], KIDS, KIDS + ['Maya', 'Theo'])

    def test_the_render_drops_a_bare_calendar_copy_of_a_shown_day(self):
        kept, dropped = rh.drop_calendar_copies(
            [copy.deepcopy(STORED), copy.deepcopy(CALENDAR_COPY)], KIDS)
        assert [r.get('description') for r in kept] == [STORED['description']]
        assert len(dropped) == 1

    def test_a_calendar_row_alone_stays(self):
        kept, dropped = rh.drop_calendar_copies([copy.deepcopy(CALENDAR_COPY)], KIDS)
        assert len(kept) == 1 and not dropped

    def test_a_stored_row_is_never_the_copy(self):
        two_stored = [copy.deepcopy(STORED), dict(copy.deepcopy(STORED), id='x2')]
        kept, dropped = rh.drop_calendar_copies(two_stored, KIDS)
        assert len(kept) == 2 and not dropped

    def test_another_schools_holiday_stays(self):
        """Same holiday title, same day, different school. The other
        school's day is not a copy of this one."""
        other = dict(copy.deepcopy(CALENDAR_COPY),
                     location='Riverside Elementary',
                     _school_calendar_key='riverside')
        kept, dropped = rh.drop_calendar_copies(
            [copy.deepcopy(STORED), other], KIDS)
        assert len(kept) == 2 and not dropped


class TestTheMorningCheckSeesBoth:
    def test_live_event_beside_its_cancellation_is_flagged(self):
        import digest_qa_checks as q
        html = (
            '<table class="dn-row" data-dn-one-brain-row="1"><tr><td>'
            '<div class="dn-row-date">Sat, Sep 26</div>'
            '<div class="dn-row-title">ECFS Homecoming</div>'
            '</td></tr></table>'
            '<table class="dn-row" data-dn-one-brain-row="1"><tr><td>'
            '<div class="dn-row-date">Sat, Sep 26</div>'
            '<div class="dn-row-title">Ethical Culture Fieldston School: '
            'Homecoming canceled</div></td></tr></table>')
        assert len(q.parse_rendered_rows(html)) == 2
        findings = q.check_repeated_rows(html, children=CHILDREN)
        assert findings and 'Homecoming canceled' in findings[0].message


class _Roster:
    def get_user_children(self, _uid):
        return CHILDREN


def _sections_titles(parsed):
    from datetime import datetime
    from digest_sender import DigestSender
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender.db = _Roster()
    sender._v2_local_now_cache = datetime(2026, 9, 26, 7, 0)
    out = []
    for _title, rows in sender._one_brain_chronological_sections(parsed):
        for _kind, item in rows:
            out.append(item.get('title') or item.get('task'))
            out.extend(a.get('task') for a in item.get('_context_actions') or [])
    return out


class TestTheLetterPrintsEachFactOnce:
    """The renderer is the one place every printed row passes, so the
    last line of "one fact, one row" runs there."""

    def test_only_the_cancellation_prints(self):
        titles = _sections_titles({'events': [copy.deepcopy(LIVE),
                                              copy.deepcopy(CANCELED)],
                                   'action_items': []})
        assert 'ECFS Homecoming' not in titles
        assert CANCELED['title'] in titles

    def test_the_holiday_prints_once(self):
        titles = _sections_titles({'events': [copy.deepcopy(STORED),
                                              copy.deepcopy(CALENDAR_COPY)],
                                   'action_items': []})
        assert titles.count(INDIGENOUS) == 1

    def test_a_to_do_under_the_dropped_event_moves_to_the_cancellation(self):
        rsvp = {'task': 'RSVP for ECFS Homecoming', 'deadline': '2026-09-26',
                'related_event_title': 'ECFS Homecoming'}
        titles = _sections_titles({'events': [copy.deepcopy(LIVE),
                                              copy.deepcopy(CANCELED)],
                                   'action_items': [rsvp]})
        assert 'RSVP for ECFS Homecoming' in titles
        assert 'ECFS Homecoming' not in titles
