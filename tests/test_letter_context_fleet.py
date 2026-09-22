"""A to-do that belongs to an event renders UNDER that event.

Every case is a row a real family opened in Gmail on 2026-09-19 or
2026-09-20 (Resend HTML). The positives shipped as their own line and
should have been nested; the negatives shipped standing and are right
that way.
"""

import event_context as ec


def _nest(events, actions, kids=(), orgs=()):
    """{to-do title: the title of the event it ended up under, or None}."""
    rendered, _ = ec.build_context_rows(
        events, actions, lambda row: True, list(kids), list(orgs))
    under = {}
    for event in rendered:
        for action in event.get('_context_actions') or []:
            under[action['task']] = event['title']
    return {action['task']: under.get(action['task']) for action in actions}


def _e(title, date, **kw):
    return dict(title=title, date=date, **kw)


def _a(task, deadline=None, **kw):
    return dict(task=task, deadline=deadline, **kw)


class TestDeliveredOrphansNestUnderTheirEvent:
    def test_blair_rosenberg_the_rsvp_sits_under_the_coffee_hour(self):
        events = [_e('Horace Mann: Lower Division Coffee Hour with Mrs. Neuwirth',
                     '2026-09-24'),
                  _e('Horace Mann: Thursday ASP bus drop-off', '2026-09-24'),
                  _e('Horace Mann After-School: Hip Hop Dance (first class)',
                     '2026-09-24')]
        actions = [_a('RSVP for Lower Division Coffee Hour with Mrs. Neuwirth',
                      '2026-09-24')]
        assert _nest(events, actions, ['Reid'], ['Horace Mann']) == {
            'RSVP for Lower Division Coffee Hour with Mrs. Neuwirth':
            'Horace Mann: Lower Division Coffee Hour with Mrs. Neuwirth'}

    def test_blair_rosenberg_an_undated_duty_finds_its_bus(self):
        events = [_e('Horace Mann: Thursday ASP bus drop-off', '2026-09-24'),
                  _e('Horace Mann: Lower Division Coffee Hour with Mrs. Neuwirth',
                     '2026-09-24')]
        task = "Be at CPW & 91st St 5 minutes before Reid's Thursday ASP bus"
        assert _nest(events, [_a(task)], ['Reid'], ['Horace Mann'])[task] == (
            'Horace Mann: Thursday ASP bus drop-off')

    def test_jenna_wood_the_chromebook_goes_under_that_days_test(self):
        # Two NWEA sittings four days apart; the to-do is due on the first.
        events = [_e('Munsey Park: Fall NWEA Math', '2026-09-24'),
                  _e('Munsey Park: Fall NWEA ELA', '2026-09-28')]
        task = 'Send a fully charged Chromebook for Fall NWEA'
        assert _nest(events, [_a(task, '2026-09-24')],
                     ['Della', 'Graham'], ['Munsey Park'])[task] == (
            'Munsey Park: Fall NWEA Math')

    def test_erica_cohn_reading_the_schedule_belongs_to_the_open_house(self):
        events = [_e('South Salem Elementary: Open House', '2026-09-23')]
        task = 'Review the Open House schedule before attending'
        assert _nest(events, [_a(task, '2026-09-23')], ['Meyer', 'Davey'],
                     ['South Salem Elementary'])[task] == (
            'South Salem Elementary: Open House')

    def test_karyn_marciniak_the_rsvp_goes_under_the_orientation(self):
        events = [_e('SNP: New Family Orientation (K–2nd)', '2026-09-25'),
                  _e('Champions Martial Arts: Back-to-School Party', '2026-09-25')]
        task = 'RSVP for SNP New Family Orientation'
        assert _nest(events, [_a(task, '2026-09-25')],
                     ['Hazel', 'Etta'])[task] == (
            'SNP: New Family Orientation (K–2nd)')

    def test_meg_vlasto_each_rsvp_finds_its_own_party(self):
        events = [_e("Aiden's 10th birthday party", '2026-09-27'),
                  _e("Ian's belated 9th birthday party", '2026-09-27')]
        actions = [_a("RSVP to Aiden's 10th birthday party", '2026-09-27'),
                   _a("RSVP to Ian's belated 9th birthday party", '2026-09-27')]
        assert _nest(events, actions) == {
            "RSVP to Aiden's 10th birthday party": "Aiden's 10th birthday party",
            "RSVP to Ian's belated 9th birthday party":
            "Ian's belated 9th birthday party"}


class TestToDosThatMustKeepTheirOwnLine:
    def test_a_to_do_about_nothing_in_the_letter_stays_standing(self):
        events = [_e('Munsey Park: Fall NWEA Math', '2026-09-24')]
        task = "Add funds to Della's MySchoolBucks"
        assert _nest(events, [_a(task, '2026-09-24')], ['Della'],
                     ['Munsey Park'])[task] is None

    def test_another_kids_to_do_never_nests_under_this_kids_event(self):
        events = [_e('Munsey Park: Fall NWEA Math', '2026-09-24', child='Della')]
        task = 'Send a fully charged Chromebook for Fall NWEA'
        assert _nest(events, [_a(task, '2026-09-24', child='Graham')],
                     ['Della', 'Graham'], ['Munsey Park'])[task] is None

    def test_two_events_matching_equally_well_leave_the_to_do_standing(self):
        events = [_e('Fall Soccer: team photo', '2026-09-24'),
                  _e('Fall Soccer: team photo', '2026-09-25')]
        task = 'Pay for the Fall Soccer team photo'
        assert _nest(events, [_a(task)])[task] is None

    def test_a_to_do_due_after_its_event_is_not_that_events_context(self):
        events = [_e('PYA Flag Football: Week 1', '2026-09-20')]
        task = 'RSVP in GameChanger for flag football'
        assert _nest(events, [_a(task, '2026-09-25')])[task] is None
