"""ONESHOT_ADULT_ERRANDS_FLOOR (unset = ON) — code hides grown-up errands.

A kid briefing led with "Rent the Runway UPS Home Pickup" one day and
"Business Networking Luncheon" the next; that parent cancelled with
"Not very helpful." Networking lunches, clothing-rental returns, car
service, airline tickets, college-consulting webinars, nanny hiring,
and faculty-staff orientation leave the visible letter (recoverably).
A headline that names a registered kid is left alone. A nanny's
already-scheduled pickup stays. School webinars stay. Grok still
cannot hide.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import CHILDREN


def _parsed():
    return {
        'events': [
            {'title': 'Rent the Runway UPS Home Pickup',
             'description': 'Your pickup is scheduled.',
             'date': '2026-08-20'},
            {'title': 'Business Networking Luncheon, USC University Club',
             'description': 'Monthly networking lunch at the USC University '
                            'Club on campus (third Friday of each month).',
             'child': 'Jared', 'date': '2026-08-21'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
            {'title': 'Take Jack along to the oil change',
             'description': '', 'date': '2026-08-22'},
            {'title': 'Jeep inspection due',
             'description': 'State vehicle inspection expires this month.',
             'date': '2026-08-28', '_from_store': True},
        ],
        'action_items': [
            {'task': 'Register for the Business Networking Luncheon at USC '
                     'University Club (August 21)', 'deadline': '2026-08-21'},
            {'task': 'Schedule the Jeep inspection', 'deadline': None},
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }


def test_default_on_hides_errands_keeps_kid_rows(monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    parsed = _parsed()
    findings = oneshot_digest.adult_errand_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Rent the Runway UPS Home Pickup' in titles
    assert 'Business Networking Luncheon, USC University Club' in titles
    assert ('Register for the Business Networking Luncheon at USC '
            'University Club (August 21)') in titles
    assert 'Schedule the Jeep inspection' in titles
    # Kid rows stay. Kid-named errand stays. Store-floor row stays.
    assert 'Picture day' not in titles
    assert 'Take Jack along to the oil change' not in titles
    assert 'Jeep inspection due' not in titles
    assert 'RSVP to Lucie picnic' not in titles
    assert all(f['action'] == 'hide' for f in findings)
    assert all(f['cls'] == 'adult_errand' for f in findings)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 4
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][2], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['events'][3], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['events'][4], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][0], 'action', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][1], 'action', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][2], 'action', findings) is False


def test_kill_switch_off_is_a_no_op(monkeypatch):
    monkeypatch.setenv('ONESHOT_ADULT_ERRANDS_FLOOR', '0')
    parsed = _parsed()
    assert oneshot_digest.adult_errand_findings(parsed, CHILDREN) == []


def test_errand_needles_stay_out_of_the_frozen_eval_list():
    for needle in oneshot_digest.ADULT_ERRAND_NEEDLES:
        assert needle not in oneshot_digest.JUNK_NEEDLES


def test_rsvp_recoverer_skips_adult_errand_mail(monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    emails = [{
        'sender': 'USC University Club <events@usc.edu>',
        'subject': 'Business Networking Luncheon',
        'body': 'Please RSVP for the Business Networking Luncheon by '
                'Friday. Hosted at the club near the school.',
    }]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.recover_rsvp_asks(parsed, emails, CHILDREN)
    assert (out or {}).get('action_items') in ([], None) or all(
        'networking' not in (a.get('task') or '').lower()
        for a in out.get('action_items') or [])
    # With the floor off the recoverer behaves as before (may mint).
    monkeypatch.setenv('ONESHOT_ADULT_ERRANDS_FLOOR', '0')
    parsed2 = {'events': [], 'action_items': []}
    out2 = oneshot_digest.recover_rsvp_asks(parsed2, emails, CHILDREN)
    assert any('rsvp' in (a.get('task') or '').lower()
               for a in (out2 or {}).get('action_items') or [])


def _travel_parsed():
    return {
        'events': [
            {'title': 'United: Newark to Bozeman flights',
             'description': 'Confirmation for the 8:15am departure.',
             'date': '2026-08-25'},
            {'title': 'Empowerly Webinar: Stand Out, Fall Projects '
                      '& Internships',
             'description': 'Register at the Empowerly site.',
             'date': '2026-08-25'},
            {'title': 'Flight: LGA → Columbus',
             'description': '', 'date': '2026-08-29'},
            {'title': 'Curriculum Night webinar, Grades 1, 3, 5',
             'description': 'Cogburn Woods Elementary.',
             'date': '2026-09-09'},
            {'title': 'PTO Zoom webinar about the picnic',
             'description': '', 'date': '2026-09-02'},
            {'title': 'Register for Cambridge High School 9th Grade '
                      'Parent College Planning Meeting',
             'description': '', 'date': '2026-09-10'},
            {'title': 'Delta Math: Integer Operations',
             'description': 'Homework due Friday.', 'date': '2026-08-26'},
            {'title': 'United Way school fundraiser',
             'description': '', 'date': '2026-09-12'},
            {'title': 'Take Jack on the United flight to Grandma',
             'description': '', 'date': '2026-08-25'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
            {'title': 'Flight: Columbus → LGA',
             'description': '', 'date': '2026-09-05',
             '_from_store': True},
        ],
        'action_items': [
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }


def test_hides_airline_tickets_and_college_webinars(monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    parsed = _travel_parsed()
    findings = oneshot_digest.adult_errand_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'United: Newark to Bozeman flights' in titles
    assert ('Empowerly Webinar: Stand Out, Fall Projects '
            '& Internships') in titles
    assert 'Flight: LGA → Columbus' in titles
    # School webinars, homework, and a college *meeting* stay.
    assert 'Curriculum Night webinar, Grades 1, 3, 5' not in titles
    assert 'PTO Zoom webinar about the picnic' not in titles
    assert ('Register for Cambridge High School 9th Grade '
            'Parent College Planning Meeting') not in titles
    assert 'Delta Math: Integer Operations' not in titles
    assert 'United Way school fundraiser' not in titles
    assert 'Take Jack on the United flight to Grandma' not in titles
    assert 'Picture day' not in titles
    assert 'Flight: Columbus → LGA' not in titles
    assert 'RSVP to Lucie picnic' not in titles
    assert all(f['action'] == 'hide' for f in findings)
    assert all(f['cls'] == 'adult_errand' for f in findings)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 3
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][2], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][3], 'event', findings) is False


def test_rsvp_recoverer_skips_college_webinar_mail(monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    emails = [{
        'sender': 'Empowerly <hello@empowerly.com>',
        'subject': 'Empowerly Webinar: Stand Out',
        'body': 'Please RSVP for the Empowerly webinar on internships.',
    }]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.recover_rsvp_asks(parsed, emails, CHILDREN)
    assert (out or {}).get('action_items') in ([], None) or all(
        'empowerly' not in (a.get('task') or '').lower()
        and 'webinar' not in (a.get('task') or '').lower()
        for a in out.get('action_items') or [])


def _frances_parsed():
    """Frances 2026-08-25: Gmail preview was nanny hiring; Later had
    a teacher-staff orientation tagged as a kid event."""
    return {
        'events': [
            {'title': 'CGPS: 6th Grade Dean call with Brooke Waldman',
             'description': 'Anthony. 4:45pm.',
             'child': 'Anthony', 'date': '2026-08-25'},
            {'title': '2026-2027: New Faculty and Staff Orientation',
             'description': 'CGPS adult staff calendar.',
             'child': 'Anthony', 'date': '2026-08-26'},
            {'title': 'Sarah arrives on the Jitney',
             'description': 'Pickup window.',
             'child': 'Florie', 'date': '2026-08-25'},
            {'title': 'Kindergarten orientation',
             'description': 'For new Kindergarten families.',
             'child': 'Lucie', 'date': '2026-09-08'},
            {'title': 'Confirm Tuesday caregiver trial with Sarah',
             'description': 'Household staffing trial.',
             'date': '2026-08-25', '_from_store': True},
            {'title': 'Faculty and Staff Professional Development Day',
             'description': 'No classes for students.',
             'date': '2026-08-26'},
        ],
        'action_items': [
            {'task': 'Confirm Tuesday caregiver trial with Sarah',
             'deadline': '2026-08-25'},
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }


def test_hides_nanny_hiring_and_faculty_orientation_keeps_kid_rows(
        monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    parsed = _frances_parsed()
    findings = oneshot_digest.adult_errand_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Confirm Tuesday caregiver trial with Sarah' in titles
    assert '2026-2027: New Faculty and Staff Orientation' in titles
    assert 'CGPS: 6th Grade Dean call with Brooke Waldman' not in titles
    assert 'Sarah arrives on the Jitney' not in titles
    assert 'Kindergarten orientation' not in titles
    assert 'RSVP to Lucie picnic' not in titles
    # A staff-only closure is childcare news, not this class.
    assert 'Faculty and Staff Professional Development Day' not in titles
    assert all(f['action'] == 'hide' for f in findings)
    store_hits = [f for f in findings if f.get('store_ok')]
    assert store_hits
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') >= 2
    hidden_titles = []
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in parsed[key]:
            if oneshot_digest._row_marked_hidden(row):
                hidden_titles.append(
                    row.get('title') or row.get('task'))
    assert 'Confirm Tuesday caregiver trial with Sarah' in hidden_titles
    assert '2026-2027: New Faculty and Staff Orientation' in hidden_titles
    assert not oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][2])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][3])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][5])


def test_caregiver_trial_is_not_conserved_homework(monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    assert oneshot_digest._conserve_is_catalog_noise(
        'Confirm Tuesday caregiver trial with Sarah') is True
    assert oneshot_digest._conserve_is_catalog_noise(
        'Sarah arrives on the Jitney') is False
    assert oneshot_digest._conserve_is_catalog_noise(
        'Jeep inspection due') is False


def test_gmail_preview_skips_nanny_hiring():
    import subject_voice as sv
    rest = [
        {'text': 'Confirm Tuesday caregiver trial with Sarah'},
        {'text': 'CGPS: 6th Grade Dean call with Brooke Waldman'},
        {'text': 'Sarah arrives on the Jitney'},
    ]
    rest = [c for c in rest
            if not oneshot_digest._adult_errand_hit(c['text'])]
    out = sv.compose_preheader_companion(rest)
    assert 'caregiver' not in out.lower()
    assert 'trial' not in out.lower()
    assert 'Dean call' in out or 'CGPS' in out
    assert 'Jitney' in out


def test_subject_lead_skips_nanny_hiring_and_faculty_orientation():
    from digest_sender import DigestSender
    sender = DigestSender.__new__(DigestSender)
    assert sender._subject_lead_blocked(
        'Confirm Tuesday caregiver trial with Sarah', {}) is True
    assert sender._subject_lead_blocked(
        '2026-2027: New Faculty and Staff Orientation', {}) is True
    assert sender._subject_lead_blocked(
        'CGPS: 6th Grade Dean call with Brooke Waldman', {}) is False
    assert sender._subject_lead_blocked(
        'Faculty and Staff Professional Development Day', {}) is False


def test_parent_faculty_orientation_stays(monkeypatch):
    """Bare 'faculty orientation' must not eat a parent night."""
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    parsed = {
        'events': [
            {'title': 'Parent-Faculty Orientation',
             'description': "Meet your child's teachers.",
             'date': '2026-09-08'},
            {'title': 'Meet the faculty',
             'description': 'Orientation night, Thursday 6pm.',
             'date': '2026-09-09'},
            {'title': '2026-2027: New Faculty and Staff Orientation',
             'description': 'CGPS adult staff calendar.',
             'date': '2026-08-26'},
        ],
        'action_items': [],
    }
    titles = {f['title'] for f in
              oneshot_digest.adult_errand_findings(parsed, CHILDREN)}
    assert 'Parent-Faculty Orientation' not in titles
    assert 'Meet the faculty' not in titles
    assert '2026-2027: New Faculty and Staff Orientation' in titles


def test_staff_orientation_still_hides_when_description_says_meet_faculty(
        monkeypatch):
    """A real staff day must not be saved by leftover parent-night words."""
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    parsed = {
        'events': [
            {'title': 'New Faculty and Staff Orientation',
             'description': 'Meet the faculty in the library at 8am.',
             'date': '2026-08-26'},
        ],
        'action_items': [],
    }
    titles = {f['title'] for f in
              oneshot_digest.adult_errand_findings(parsed, CHILDREN)}
    assert 'New Faculty and Staff Orientation' in titles


def test_nanny_plus_trial_class_is_not_hiring(monkeypatch):
    """Bare 'trial' within 60 characters of nanny is kid logistics."""
    monkeypatch.delenv('ONESHOT_ADULT_ERRANDS_FLOOR', raising=False)
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Ask the nanny to stay for the trial class'},
            {'task': 'Confirm Tuesday caregiver trial with Sarah'},
        ],
    }
    titles = {f['title'] for f in
              oneshot_digest.adult_errand_findings(parsed, CHILDREN)}
    assert 'Ask the nanny to stay for the trial class' not in titles
    assert 'Confirm Tuesday caregiver trial with Sarah' in titles
