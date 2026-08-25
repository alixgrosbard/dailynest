"""ONESHOT_JUNK_NEEDLES_FLOOR (unset = ON) — code hides frozen junk.

Comedy tickets, city-hall paperwork, and camp FAQ paste leave the
visible letter. A headline that names a registered kid is left alone.
Grok still cannot hide.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import CHILDREN


def _parsed():
    return {
        'events': [
            {'title': 'Gabriel Iglesias extra dates',
             'description': 'Adult ticket holders only.', 'date': '2026-09-12'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
            {'title': 'Take Jack to Gabriel Iglesias',
             'description': '', 'date': '2026-09-12'},
            {'title': 'City Council candidate paperwork',
             'description': 'Submit candidate nomination forms.',
             'date': '2026-08-28', '_from_store': True},
        ],
        'action_items': [
            {'task': 'Ensure each add-on is selected once',
             'deadline': None,
             'description': 'Swimming and archery are not electives. '
                            'camps@berkeley.edu'},
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }


def test_junk_needles_match_the_eval_list():
    import oneshot_xai_compare as cmp
    assert oneshot_digest.JUNK_NEEDLES == cmp.JUNK_NEEDLES
    assert cmp.JUNK_NEEDLES is oneshot_digest.JUNK_NEEDLES


def test_default_on_hides_comedy_civic_and_faq(monkeypatch):
    monkeypatch.delenv('ONESHOT_JUNK_NEEDLES_FLOOR', raising=False)
    parsed = _parsed()
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Gabriel Iglesias extra dates' in titles
    assert 'Ensure each add-on is selected once' in titles
    assert 'Picture day' not in titles
    assert 'RSVP to Lucie picnic' not in titles
    # Store-floor civic stays. Kid-named comedy stays.
    assert 'City Council candidate paperwork' not in titles
    assert 'Take Jack to Gabriel Iglesias' not in titles
    assert all(f['action'] == 'hide' for f in findings)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 2
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['events'][2], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['events'][3], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][0], 'action', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][1], 'action', findings) is False


def test_kill_switch_off_is_a_no_op(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = _parsed()
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_cap_keeps_undated_rsvp_ahead_of_watch_rows():
    parsed = {
        'action_items': (
            [{'task': f'Watch item {i}', 'deadline': None} for i in range(8)]
            + [{'task': "RSVP to Lucie's picnic", 'deadline': None}]
        ),
    }
    out = oneshot_digest._cap_action_items(parsed, cap=5)
    tasks = [a['task'] for a in out['action_items']]
    assert "RSVP to Lucie's picnic" in tasks
    undated = [a for a in out['action_items'] if not a.get('deadline')]
    assert len(undated) == 5
    assert tasks[0] == "RSVP to Lucie's picnic" or tasks[0].startswith('Watch')
    # RSVP is in the kept five, not dropped as the 9th undated row.
    assert any('RSVP' in t for t in tasks)


def test_hidden_junk_does_not_eat_todo_cap():
    """Live recap after junk hide must not count Hidden rows.

    Persist still needs the hidden row so it can land in the footer.
    Five real undated to-dos plus one hidden junk → five visible.
    """
    parsed = {
        'action_items': (
            [{'task': 'Ensure each add-on is selected once',
              'deadline': None,
              '_check_hidden': 'frozen junk needle: ensure each add-on'}]
            + [{'task': f'Watch item {i}', 'deadline': None}
               for i in range(4)]
            + [{'task': "RSVP to Lucie's picnic", 'deadline': None}]
        ),
    }
    out = oneshot_digest._cap_action_items(parsed, cap=5)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Ensure each add-on is selected once' in tasks
    visible = [a for a in out['action_items'] if not a.get('_check_hidden')]
    assert len(visible) == 5
    assert "RSVP to Lucie's picnic" in [a['task'] for a in visible]
    hidden = [a for a in out['action_items'] if a.get('_check_hidden')]
    assert len(hidden) == 1


AS_OF = '2026-08-24'


def test_leftover_past_close_camp_register_is_hidden():
    """Samantha 2026-08-24: Family Camp Week 3 closed 07/10/2026."""
    parsed = {
        'events': [
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [
            {'task': 'Register for Family Camp Week 3 before '
                     'registration closes 07/10/2026',
             'deadline': '2026-07-10'},
            {'task': 'Sign the field-trip form', 'deadline': '2026-08-25'},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF)
    titles = {f['title'] for f in findings}
    assert any('Family Camp Week 3' in t for t in titles)
    assert 'Picture day' not in titles
    assert 'Sign the field-trip form' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1


def test_future_camp_close_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday camp before '
                     'registration closes 08/29/2026',
             'deadline': '2026-08-29'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_past_homework_without_camp_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Turn in the reading log before it closes 07/10/2026',
             'deadline': '2026-07-10'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_end_of_summer_camp_without_close_date_stays():
    parsed = {
        'events': [
            {'title': 'Harrison Rec End of Summer Baseball Camp',
             'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_paperless_post_rsvp_is_not_a_past_close():
    parsed = {
        'events': [],
        'action_items': [
            {'task': "Open the Paperless Post invite and RSVP to "
                     "Noah Kay's Bar Mitzvah",
             'deadline': '2026-09-01'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_sports_physical_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Schedule free sports physical at Exer Urgent Care',
             'deadline': None},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_future_priority_enrollment_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for HCDC Summer 2027 during priority '
                     'enrollment for enrolled families',
             'deadline': None},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_past_close_that_names_a_kid_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register Jack for Family Camp Week 3 before '
                     'registration closes 07/10/2026',
             'deadline': '2026-07-10'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_past_close_only_in_the_body_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Email the director about drop-off',
             'deadline': '2026-08-28',
             'description': 'Register for Family Camp Week 3 before '
                            'registration closes 07/10/2026'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_store_floor_past_close_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Family Camp Week 3 before '
                     'registration closes 07/10/2026',
             'deadline': '2026-07-10',
             '_from_store': True},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_past_close_without_as_of_is_a_no_op():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Family Camp Week 3 before '
                     'registration closes 07/10/2026',
             'deadline': '2026-07-10'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_leftover_past_close_respects_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Family Camp Week 3 before '
                     'registration closes 07/10/2026',
             'deadline': '2026-07-10'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, CHILDREN, as_of=AS_OF) == []


def test_leftover_camp_dump_is_hidden():
    """Jess 2026-08-24: leftover camp catalog as a to-do."""
    parsed = {
        'events': [
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [
            {'task': 'Register for weekday Summer Camp / Mini Camp / '
                     'Family Camp / CIT Camp 2026, rolling registration '
                     'open through Sep 4',
             'deadline': '2026-09-04'},
            {'task': 'Register for Gobbler Games Lacrosse Tournament '
                     'before divisions fill',
             'deadline': None},
            {'task': 'Sign the field-trip form', 'deadline': '2026-08-25'},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('rolling registration' in t for t in titles)
    assert any('before divisions fill' in t for t in titles)
    assert 'Picture day' not in titles
    assert 'Sign the field-trip form' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 2


def test_leftover_season_end_camp_listing_is_hidden():
    """Samantha 2026-08-24: leftover Mini/Family/CIT season-end listing."""
    parsed = {
        'events': [
            {'title': 'Summer Camp Season End (Mini Camp / Family Camp / '
                      'Summer Camp / CIT / After-Camp)',
             'date': '2026-08-31'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('Mini Camp / Family Camp' in t for t in titles)
    assert 'Picture day' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1


def test_leftover_weekly_camp_logistics_is_hidden():
    """Samantha 2026-08-25: leftover Mini/Family/CIT field-trip
    logistics with no 'camp' in the title. Generic child + generic
    location + check-weekly-email. A real school drop-off names the
    kid or the place. The field-trip form stays."""
    parsed = {
        'events': [
            {'title': 'Drop off child at Thursday Field Trip location '
                      'between 9:00am–9:10am; check weekly email for '
                      'specific instructions',
             'date': '2026-08-28'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [
            {'task': 'Sign the field-trip form', 'deadline': '2026-08-25'},
            {'task': 'Drop off at the Bronx Zoo Thursday',
             'deadline': '2026-08-28'},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('check weekly email' in t.lower() for t in titles)
    assert 'Picture day' not in titles
    assert 'Sign the field-trip form' not in titles
    assert 'Drop off at the Bronx Zoo Thursday' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][1])


def test_leftover_weekly_camp_logistics_that_names_a_kid_stays():
    parsed = {
        'events': [
            {'title': 'Drop off Jack at Thursday Field Trip location; '
                      'check weekly email for specific instructions',
             'date': '2026-08-28'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_store_floor_weekly_camp_logistics_hides():
    parsed = {
        'events': [
            {'title': 'Drop off child at Thursday Field Trip location; '
                      'check weekly email for specific instructions',
             'date': '2026-08-28',
             '_from_store': True},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    assert findings
    assert findings[0].get('store_ok') is True
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1


def test_leftover_camp_dump_that_names_a_kid_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register Jack for Mini Camp / Family Camp / CIT Camp, '
                     'rolling registration open through Sep 4',
             'deadline': '2026-09-04'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_mini_camp_only_in_the_body_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Email the director about Jack’s first-day drop-off',
             'deadline': '2026-08-28',
             'description': 'They also run Mini Camp / Family Camp '
                            'with rolling registration.'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_store_floor_camp_dump_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Mini Camp / Family Camp, rolling '
                     'registration open through Sep 4',
             'deadline': '2026-09-04',
             '_from_store': True},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_paperless_post_rsvp_is_not_a_camp_dump():
    parsed = {
        'events': [],
        'action_items': [
            {'task': "Open the Paperless Post invite and RSVP to "
                     "Noah Kay's Bar Mitzvah",
             'deadline': '2026-09-01'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_leftover_camp_dump_respects_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Mini Camp / Family Camp, rolling '
                     'registration open through Sep 4',
             'deadline': '2026-09-04'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_if_interested_register_is_hidden():
    """Jess / Mary / Julie 2026-08-24: leftover camp signup as a to-do."""
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday Camp before Aug 29, 2026 '
                     'if interested...',
             'deadline': '2026-08-29'},
            {'task': 'Register for Beach Soccer Galveston Labor Weekend '
                     'Tournament (September 5–6) if interested',
             'deadline': '2026-09-05'},
            {'task': 'Review NY Rens Basketball program information and '
                     'register if interested for Allen-Stevenson fall program',
             'deadline': None},
            {'task': 'Sign the field-trip form', 'deadline': '2026-08-25'},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('Shine Saturday Camp' in t for t in titles)
    assert any('Beach Soccer' in t for t in titles)
    assert any('NY Rens' in t for t in titles)
    assert 'Sign the field-trip form' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 3
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][3], 'action', findings) is False


def test_if_interested_that_names_a_kid_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register Jack for Shine Saturday Camp if interested',
             'deadline': '2026-08-29'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_if_interested_only_in_the_body_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Reply to the soccer coach about fall placement',
             'deadline': '2026-08-28',
             'description': 'Email back if interested in the extra slot.'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_store_floor_if_interested_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday Camp if interested',
             'deadline': '2026-08-29',
             '_from_store': True},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_littlest_campers_summer_ad_is_hidden():
    """Samantha 2026-08-24: leftover summer-camp marketing as a headline."""
    parsed = {
        'events': [
            {'title': 'Our Littlest Campers Can Shine With Us All Summer '
                      'Long in The...',
             'date': '2026-08-31'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('Littlest Campers' in t for t in titles)
    assert 'Picture day' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1


def test_leftover_optional_respects_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday Camp if interested',
             'deadline': '2026-08-29'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_leftover_summer_ad_is_hidden():
    """Betty 2026-08-24: leftover signup ad used as a headline."""
    parsed = {
        'events': [
            {'title': "Fwd: There's Still Time to Join Us This Summer",
             'description': 'Spots filling for session 3.',
             'date': '2026-08-31'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [
            {'task': 'Register Jack for leftover summer camp join us this summer',
             'deadline': None},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert "Fwd: There's Still Time to Join Us This Summer" in titles
    assert 'Picture day' not in titles
    # Names a registered kid — leftover wording in the same line stays.
    assert 'Register Jack for leftover summer camp join us this summer' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', findings) is False


def test_stripped_still_time_headline_is_hidden():
    parsed = {
        'events': [
            {'title': "There's Still Time to Join Us This Summer",
             'date': '2026-08-31'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    assert findings and findings[0]['action'] == 'hide'


def test_billing_glued_to_camp_signup_hides(monkeypatch):
    """Zrousou 2026-08-24: urgent-care billing mashed onto CREA camp."""
    monkeypatch.delenv('ONESHOT_JUNK_NEEDLES_FLOOR', raising=False)
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Centers Urgent Care Billing: Book CREA End of '
                     'Summer Mini Camps',
             'deadline': None},
            {'task': 'Pay CREA camp invoice', 'deadline': None},
            {'task': 'East River Medical Imaging appointment',
             'deadline': '2026-09-02'},
            {'task': 'Register Maya for CREA mini camp',
             'deadline': None},
            {'task': 'Centers Urgent Care Billing: Book CREA End of '
                     'Summer Mini Camps',
             'deadline': None, '_from_store': True},
        ],
    }
    findings = oneshot_digest.billing_activity_mash_findings(
        parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Centers Urgent Care Billing: Book CREA End of Summer Mini Camps' in titles
    assert len(findings) == 1
    assert findings[0]['action'] == 'hide'
    assert 'Pay CREA camp invoice' not in titles
    assert 'East River Medical Imaging appointment' not in titles
    assert 'Register Maya for CREA mini camp' not in titles


def test_billing_mash_respects_junk_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Centers Urgent Care Billing: Book CREA camp',
             'deadline': None},
        ],
    }
    assert oneshot_digest.billing_activity_mash_findings(
        parsed, CHILDREN) == []


FRANCES_AS_OF = '2026-08-25'
FRANCES_KIDS = [
    {'name': 'Anthony'},
    {'name': 'Florie'},
]


def test_past_season_camp_weeks_hide_on_an_august_letter():
    """Frances 2026-08-25: June/July camp weeks sat in Later, dated
    as if they were still coming. Hide them. A week that is still on
    is not leftover. A register that names a roster kid stays."""
    parsed = {
        'events': [
            {'title': 'CGPS: 6th Grade Dean call with Brooke Waldman',
             'date': '2026-08-25'},
            {'title': 'Register child for Summer Daze Chess Camp at CGPS '
                      '(Week 2: June 15-18)',
             'date': '2026-09-04'},
            {'title': 'ICN Manhattan UES Chess Summer Training Camp '
                      '(Week of July 6–10)',
             'date': '2026-08-31'},
            {'title': 'Summer Chess Camp, Extended Week (Aug 31–Sep 9) '
                      'at GBC & Luke\'s',
             'date': '2026-08-31'},
            {'title': '6th Grade Fall Sports Sign-Up Opens '
                      '(Soccer & Cross Country)',
             'date': '2026-08-28'},
            {'title': 'Register Anthony for Bulldog Ball Club Fall '
                      'Baseball Mini-Camp',
             'date': '2026-08-31'},
            {'title': 'First day of gymnastics',
             'date': '2026-09-16'},
            {'title': 'Register child for Summer Daze Chess Camp at CGPS '
                      '(Week 2: June 15-18)',
             'date': '2026-09-04', '_from_store': True},
        ],
        'action_items': [
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert any('Summer Daze Chess Camp' in t for t in titles)
    assert any('July 6' in t for t in titles)
    assert not any('Aug 31' in t and 'Sep 9' in t for t in titles)
    assert not any('Dean call' in t for t in titles)
    assert not any('Fall Sports' in t for t in titles)
    assert not any('Anthony' in t for t in titles)
    assert not any('gymnastics' in t.lower() for t in titles)
    assert 'RSVP to Lucie picnic' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') >= 2
    hidden = [
        (r.get('title') or r.get('task'))
        for key in ('events', 'action_items')
        for r in parsed[key]
        if oneshot_digest._row_marked_hidden(r)
    ]
    assert any('Summer Daze' in (t or '') for t in hidden)
    assert any('July 6' in (t or '') for t in hidden)
    assert not oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][3])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][5])


def test_past_season_camp_without_as_of_is_a_no_op():
    parsed = {
        'events': [
            {'title': 'Register child for Summer Daze Chess Camp at CGPS '
                      '(Week 2: June 15-18)',
             'date': '2026-09-04'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.junk_needle_findings(parsed, FRANCES_KIDS) == []


def test_undated_camp_sku_listings_hide_on_an_august_letter():
    """Frances 2026-08-25: leftover catalog SKUs with no calendar day
    in the title sat in Later. Hour-priced art camps, available-date,
    All Week Full Day, undated Week 5, Single Day / End, undated
    summer training camp, academy Week 10 Start. A week that names
    its dates is not this class (past-season covers ended weeks). A
    register that names a roster kid stays. Last-day and session rows
    stay. An undated summer-camp brochure (Green School) hides too."""
    parsed = {
        'events': [
            {'title': 'CGPS: 6th Grade Dean call with Brooke Waldman',
             'date': '2026-08-25'},
            {'title': '3 Hr AM Art Adventures Camp (UES)',
             'date': None},
            {'title': '2.5 Hour Art Adventures Camp - available date '
                      '(Museum/Park)',
             'date': None},
            {'title': 'Manhattan Summer Training Camp at Lukes, '
                      'Single Day / End',
             'date': None},
            {'title': '4 West 93rd Street Summer Camp, Week 5, '
                      'All Week Full Day (9am-3pm)',
             'date': None},
            {'title': "ICN Summer Training Camp at St. Luke's "
                      '(Manhattan)',
             'date': None},
            {'title': 'Elite Club House Academy Week 10 Start',
             'date': None},
            {'title': "Summer Chess Camp, Extended Week (Aug 31–Sep 9) "
                      "at GBC & Luke's",
             'date': '2026-08-31'},
            {'title': 'Register Anthony for Bulldog Ball Club Fall '
                      'Baseball Mini-Camp',
             'date': '2026-08-31'},
            {'title': 'The Green School Summer Camp (Sagaponack farm)',
             'date': None},
            {'title': 'Hustle Spirit Cheer Camp: Session 2',
             'date': None},
            {'title': 'Nike Baseball Camp: last day',
             'date': None},
            {'title': '3 Hr AM Art Adventures Camp (UES)',
             'date': None, '_from_store': True},
            {'title': 'Register for Mini Camp / Family Camp, rolling '
                      'registration open through Sep 4',
             'deadline': '2026-09-04', '_from_store': True},
        ],
        'action_items': [
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert any('3 Hr AM Art Adventures' in t for t in titles)
    assert any('available date' in t for t in titles)
    assert any('Single Day' in t for t in titles)
    assert any('Week 5' in t and 'All Week Full Day' in t for t in titles)
    assert any('ICN Summer Training Camp' in t and 'July' not in t
               for t in titles)
    assert any('Week 10 Start' in t for t in titles)
    assert not any('Aug 31' in t and 'Sep 9' in t for t in titles)
    assert not any('Dean call' in t for t in titles)
    assert not any('Anthony' in t for t in titles)
    assert any('Green School' in t for t in titles)
    assert not any('Hustle Spirit' in t for t in titles)
    assert not any('Nike Baseball' in t for t in titles)
    assert not any('rolling registration' in t for t in titles)
    assert 'RSVP to Lucie picnic' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') >= 7
    hidden = [
        (r.get('title') or r.get('task'))
        for key in ('events', 'action_items')
        for r in parsed[key]
        if oneshot_digest._row_marked_hidden(r)
    ]
    assert any('3 Hr AM' in (t or '') for t in hidden)
    assert any('Week 10 Start' in (t or '') for t in hidden)
    assert any(r.get('_from_store') and '3 Hr AM' in (r.get('title') or '')
               and oneshot_digest._row_marked_hidden(r)
               for r in parsed['events'])
    rolling = [r for r in parsed['events']
               if 'rolling registration' in (r.get('title') or '')]
    assert rolling and not oneshot_digest._row_marked_hidden(rolling[0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][7])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][8])
    assert oneshot_digest._row_marked_hidden(parsed['events'][9])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][10])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][11])


def test_undated_camp_sku_is_catalog_noise_for_conserve():
    kids = FRANCES_KIDS
    assert oneshot_digest._conserve_is_catalog_noise(
        '3 Hr AM Art Adventures Camp (UES)', children=kids)
    assert oneshot_digest._conserve_is_catalog_noise(
        'Elite Club House Academy Week 10 Start', children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Register Anthony for Bulldog Ball Club Fall Baseball Mini-Camp',
        children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        "Summer Chess Camp, Extended Week (Aug 31–Sep 9) at GBC & Luke's",
        children=kids, as_of=FRANCES_AS_OF)


def test_seed_skips_undated_camp_sku_listings():
    parsed = {'events': [], 'coming_up': []}
    open_events = [
        {'title': '3 Hr AM Art Adventures Camp (UES)',
         'child_name': 'Anthony', 'start_time': '2026-09-04'},
        {'title': 'Register Anthony for Bulldog Ball Club Fall '
                  'Baseball Mini-Camp',
         'child_name': 'Anthony', 'start_time': '2026-08-31'},
    ]
    out = oneshot_digest.seed_coming_up_from_store(
        parsed, open_events, children=FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = [r.get('title') for r in (out.get('coming_up') or [])]
    assert not any('Art Adventures' in (t or '') for t in titles)
    assert any('Bulldog Ball Club' in (t or '') for t in titles)


def test_leftover_summer_brochure_waitlist_and_week_hash_hide():
    """Frances + Samantha 2026-08-25: leftover waitlist ads, undated
    summer-camp brochures, catalog browse ('any desired'), Week #10
    post-camp (hash between week and number), summer semester that
    already began, and summer-camp season end. A last-day camp, a
    September session, and a watch-for that names a roster kid stay."""
    parsed = {
        'events': [
            {'title': "Sign up to be notified when a Steve & Kate's "
                      "Camp location opens near you",
             'date': None},
            {'title': 'The Green School Summer Camp (Sagaponack farm)',
             'date': None},
            {'title': 'Register online at chessaction.com for any '
                      'desired chess tournament(s)',
             'date': None},
            {'title': 'Week #10 Post Camp Program',
             'date': None},
            {'title': 'Kroll Settlement Administration LLC: Summer '
                      'camp season end',
             'date': None},
            {'title': 'Register for Summer Semester 2026 '
                      '(begins June 22); note proration available',
             'date': '2026-09-04'},
            {'title': 'Kids at Art Summer Camp, September session',
             'date': '2026-09-08'},
            {'title': 'Nike Baseball Camp: last day',
             'date': None},
            {'title': 'Hustle Spirit Cheer Camp: Session 2',
             'date': None},
            {'title': 'Endless Summer Camp: last day',
             'date': '2026-08-25'},
            {'title': 'Watch for Camp Illahee acceptance notification '
                      'for Anne and Mary',
             'date': None},
            {'title': "Summer Chess Camp, Extended Week (Aug 31–Sep 9) "
                      "at GBC & Luke's",
             'date': '2026-08-31'},
        ],
        'action_items': [],
    }
    kids = FRANCES_KIDS + [{'name': 'Anne'}, {'name': 'Mary'}]
    findings = oneshot_digest.junk_needle_findings(
        parsed, kids, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert any("Steve & Kate" in t for t in titles)
    assert any('Green School' in t for t in titles)
    assert any('any desired' in t for t in titles)
    assert any('Week #10' in t for t in titles)
    assert any('season end' in t for t in titles)
    assert any('June 22' in t for t in titles)
    assert not any('September session' in t for t in titles)
    assert not any('Nike Baseball' in t for t in titles)
    assert not any('Hustle Spirit' in t for t in titles)
    assert not any('Endless Summer' in t for t in titles)
    assert not any('Illahee' in t for t in titles)
    assert not any('Aug 31' in t and 'Sep 9' in t for t in titles)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') >= 6
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert oneshot_digest._row_marked_hidden(parsed['events'][1])
    assert oneshot_digest._row_marked_hidden(parsed['events'][3])
    assert oneshot_digest._row_marked_hidden(parsed['events'][5])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][6])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][7])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][9])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][10])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][11])


def test_leftover_waitlist_is_catalog_noise_for_conserve():
    kids = FRANCES_KIDS
    assert oneshot_digest._conserve_is_catalog_noise(
        "Sign up to be notified when a Steve & Kate's Camp location "
        "opens near you", children=kids)
    assert oneshot_digest._conserve_is_catalog_noise(
        'The Green School Summer Camp (Sagaponack farm)', children=kids)
    assert oneshot_digest._conserve_is_catalog_noise(
        'Week #10 Post Camp Program', children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Nike Baseball Camp: last day', children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Kids at Art Summer Camp, September session', children=kids)
    assert oneshot_digest._conserve_is_catalog_noise(
        'Drop off child at Thursday Field Trip location; '
        'check weekly email for specific instructions', children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Drop off at the Bronx Zoo Thursday', children=kids)


def test_undated_camp_ended_hides_last_day_stays():
    """Frances Metro United / Samantha Jodi's Gym: leftover 'camp
    ends' with no last-day. A last-day camp stays. A championship
    that already ended hides too. A championship that is still on
    stays."""
    parsed = {
        'events': [
            {'title': 'Metro United Summer Academy ends',
             'date': None},
            {'title': "Jodi's Gym Camp ends",
             'date': None},
            {'title': 'Jr Kids Summer Camp ends (Age 2)',
             'date': None},
            {'title': 'Family Camp, Michigan ends (YMCA Storer Camps)',
             'date': None},
            {'title': 'Nike Baseball Camp: last day',
             'date': None},
            {'title': 'Endless Summer Camp: last day',
             'date': '2026-08-25'},
            {'title': 'Last day of Summer Semester',
             'date': None},
            {'title': 'NY State Championship ends',
             'date': None},
            {'title': '148th NY State Championship, Albany Marriott',
             'date': None},
            {'title': 'Hamptons Flag Football Tournament',
             'date': None},
            {'title': 'If a stroller medical exemption is needed',
             'date': None},
            {'title': 'If a stroller medical exemption is needed for '
                      'Anthony',
             'date': None},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert any('Summer Academy ends' in t for t in titles)
    assert any("Jodi's Gym Camp ends" in t for t in titles)
    assert any('Jr Kids Summer Camp ends' in t for t in titles)
    assert any('Family Camp, Michigan ends' in t for t in titles)
    assert any('Last day of Summer Semester' in t for t in titles)
    assert any('stroller medical exemption' in t for t in titles)
    assert any('Championship ends' in t for t in titles)
    assert not any('Albany Marriott' in t for t in titles)
    assert not any('Hamptons Flag Football' in t for t in titles)
    assert not any('Nike Baseball' in t for t in titles)
    assert not any('Endless Summer' in t for t in titles)
    assert not any('Anthony' in t for t in titles)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') >= 6
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert oneshot_digest._row_marked_hidden(parsed['events'][4]) is False
    assert oneshot_digest._row_marked_hidden(parsed['events'][7])
    assert oneshot_digest._row_marked_hidden(parsed['events'][8]) is False
    assert oneshot_digest._row_marked_hidden(parsed['events'][9]) is False
    assert oneshot_digest._row_marked_hidden(parsed['events'][10])
    assert oneshot_digest._row_marked_hidden(parsed['events'][11]) is False


def test_legal_admin_llc_prefix_strips_to_the_homework():
    """Samantha 2026-08-25: Kroll glued onto first-day drop-off.
    Strip the sender. Keep the homework. A title without LLC stays."""
    raw = ('Kroll Settlement Administration LLC: Confirm first-day '
           'drop-off and pick-up plan')
    assert oneshot_digest._shorten_oneshot_line(raw) == (
        'Confirm first-day drop-off and pick-up plan')
    assert oneshot_digest._shorten_oneshot_line(
        'Kroll Settlement Administration LLC: Summer camp season end'
    ) == 'Summer camp season end'
    assert oneshot_digest._shorten_oneshot_line(
        'Confirm first-day drop-off and pick-up plan'
    ) == 'Confirm first-day drop-off and pick-up plan'
    # Prefix-only would empty the title — keep the original instead.
    assert oneshot_digest._strip_adult_sender_prefix(
        'Acme Billing LLC:') == 'Acme Billing LLC:'
    parsed = oneshot_digest._normalize_parsed({
        'events': [{'title': raw, 'date': '2026-08-25'}],
        'action_items': [],
    }, FRANCES_KIDS)
    assert parsed['events'][0]['title'] == (
        'Confirm first-day drop-off and pick-up plan')
    season = oneshot_digest._normalize_parsed({
        'events': [{
            'title': 'Kroll Settlement Administration LLC: Summer '
                     'camp season end',
        }],
        'action_items': [],
    }, FRANCES_KIDS)
    findings = oneshot_digest.junk_needle_findings(
        season, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    assert findings and findings[0]['action'] == 'hide'


def test_person_org_sender_prefix_strips_family_camp_stays():
    """Jordan 2026-08-25: 'Jaime Gottlieb, Central Synagogue:' glued
    onto kid rows. Strip the person-org. Family Camp, Maryland is a
    place, not a person — leave it."""
    assert oneshot_digest._shorten_oneshot_line(
        "Jaime Gottlieb, Central Synagogue: Lila's 3rd Birthday Party"
    ) == "Lila's 3rd Birthday Party"
    assert oneshot_digest._shorten_oneshot_line(
        'Jaime Gottlieb, Central Synagogue: Multi-Sport afterschool '
        'program begins'
    ) == 'Multi-Sport afterschool program begins'
    assert oneshot_digest._shorten_oneshot_line(
        'Family Camp, Maryland: last day'
    ) == 'Family Camp, Maryland: last day'
    parsed = oneshot_digest._normalize_parsed({
        'events': [{
            'title': "Jaime Gottlieb, Central Synagogue: Lila's 3rd "
                     "Birthday Party",
            'date': '2026-09-06',
        }],
        'action_items': [],
    }, [{'name': 'Julian'}, {'name': 'Lila'}])
    assert parsed['events'][0]['title'] == "Lila's 3rd Birthday Party"
    assert oneshot_digest.junk_needle_findings(
        parsed, [{'name': 'Julian'}, {'name': 'Lila'}],
        as_of=FRANCES_AS_OF) == []


def test_undated_summer_semester_close_and_over_summer_catalog_hide():
    parsed = {
        'events': [
            {'title': 'Register before summer semester registration '
                      'closes',
             'date': None},
            {'title': 'Registrations or changes received over the '
                      'summer join classes',
             'date': None},
            {'title': 'Hamptons Flag Football Tournament',
             'date': None},
            {'title': 'NYC Return',
             'date': None},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert any('summer semester registration closes' in t for t in titles)
    assert any('over the summer' in t for t in titles)
    assert not any('Hamptons' in t for t in titles)
    assert not any('NYC Return' in t for t in titles)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 2


def test_leftover_camp_catalog_dump_hides_september_session_stays():
    """Samantha 2026-08-25: Kids at Art catalog listing vs real session."""
    catalog = ('Kids at Art Summer Session (Art Camp, Art+Sports Camp, '
               'Art in Central Park, Classes for ages 2–4)')
    session = 'Kids at Art Summer Camp, September session'
    parsed = {
        'events': [
            {'title': catalog, 'date': None,
             'description': 'Art Camp, Art+Sports Camp, and park '
                            'classes for ages 2-4.'},
            {'title': session, 'date': '2026-09-08',
             'description': ''},
            {'title': 'Nike Baseball Camp: last day', 'date': None},
            {'title': 'Kids In Sports: Register for Dribbl '
                      'end-of-summer camp',
             'date': None},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert catalog in titles
    assert session not in titles
    assert not any('Nike Baseball' in t for t in titles)
    # A named program register for end-of-summer camp still starting
    # next week is homework, not a catalog dump.
    assert not any('Dribbl' in t for t in titles)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][1])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][2])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][3])
    assert oneshot_digest._conserve_is_catalog_noise(
        catalog, children=FRANCES_KIDS)
    assert not oneshot_digest._conserve_is_catalog_noise(
        session, children=FRANCES_KIDS)


def test_css_leak_title_salvages_the_rsvp_junk_hides_if_unsalvageable():
    """Betty 2026-08-25: CSS leaked into a Reve Studios RSVP title."""
    leaked = (
        'Rêve Studios - Wayzata: 25;letter-spacing:0px;'
        'text-align:center;text-transform:none;"><strong>RSVP to help us'
    )
    assert oneshot_digest._shorten_oneshot_line(leaked) == 'RSVP to help us'
    parsed = oneshot_digest._normalize_parsed({
        'events': [{'title': leaked, 'date': '2026-09-05'}],
        'action_items': [],
    }, FRANCES_KIDS)
    assert parsed['events'][0]['title'] == 'RSVP to help us'
    assert oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF) == []
    broken = (
        'Rêve Studios - Wayzata: 25;letter-spacing:0px;'
        'text-align:center;text-transform:none;'
    )
    parsed2 = {
        'events': [{'title': broken, 'date': None}],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed2, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    assert findings and findings[0]['action'] == 'hide'
    assert oneshot_digest._conserve_is_catalog_noise(broken)
    assert oneshot_digest._shorten_oneshot_line(
        'Nike Baseball Camp: last day') == 'Nike Baseball Camp: last day'


def test_coming_in_date_echo_is_hidden():
    """Samantha 2026-08-25: empty Coming in (Wednesday 9/9) calendar stub."""
    parsed = {
        'events': [
            {'title': 'Coming in (Wednesday 9/9)',
             'description': '',
             'date': '2026-09-09',
             'child': 'Addie'},
            {'title': 'Sarah arrives on the Jitney',
             'date': '2026-08-25',
             'child': 'Florie'},
            {'title': 'Coming in for Dalton first-day drop-off',
             'date': '2026-09-09'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert 'Coming in (Wednesday 9/9)' in titles
    assert 'Sarah arrives on the Jitney' not in titles
    assert 'Coming in for Dalton first-day drop-off' not in titles
    assert oneshot_digest._conserve_is_catalog_noise('Coming in (Wednesday 9/9)')
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Sarah arrives on the Jitney')


def test_coming_in_with_a_real_sentence_is_not_hidden():
    parsed = {
        'events': [{
            'title': 'Coming in',
            'description': 'Phase-in drop-off at Dalton at 8:30am',
            'date': '2026-09-09',
        }],
        'action_items': [],
    }
    assert oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF) == []


def test_undated_summer_session_begins_is_hidden():
    """Samantha 2026-08-25: Summer Session 2 begins with no date in the title."""
    parsed = {
        'events': [
            {'title': 'Summer Session 2 begins',
             'date': '2026-09-05',
             'child': 'Benny'},
            {'title': 'Summer Session 2 begins September 8',
             'date': '2026-09-08'},
            {'title': 'Dribbl 1st–3rd Grade Boys Basketball begins',
             'date': '2026-09-20'},
            {'title': 'Kids at Art Summer Camp, September session',
             'date': '2026-09-08'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert 'Summer Session 2 begins' in titles
    assert 'Summer Session 2 begins September 8' not in titles
    assert 'Dribbl 1st–3rd Grade Boys Basketball begins' not in titles
    assert 'Kids at Art Summer Camp, September session' not in titles
    assert oneshot_digest._conserve_is_catalog_noise('Summer Session 2 begins')
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Dribbl 1st–3rd Grade Boys Basketball begins')


def test_prize_fund_tournament_catalog_hides_family_tournament_stays():
    """Frances 2026-08-25: 148th NY State Championship with prize
    money is an open-entry catalog ad, not Florie's tournament.
    Title-only 148th with no catalog tells stays. Hamptons Flag
    Football stays (family plan, Carlin in the description). USCF
    membership and a named-kid chess camp stay. NYC Return stays.
    Not a needle for Albany / 148th / Hamptons."""
    prizes = ('$18,000 guaranteed prizes including $1,200 Mixed Doubles.')
    hamptons_why = (
        'Bring-your-own-team tournament; Frances planned Carlin to '
        'play during the day.')
    kids = FRANCES_KIDS + [{'name': 'Carlin'}]
    parsed = {
        'events': [
            {'title': '148th NY State Championship, Albany Marriott',
             'date': '2026-09-04',
             'description': prizes,
             'child': 'Florie'},
            {'title': '148th NY State Championship, Albany Marriott',
             'date': None,
             'description': ''},
            {'title': 'Hamptons Flag Football Tournament',
             'date': '2026-08-30',
             'description': hamptons_why},
            {'title': 'NYC Return',
             'date': '2026-09-07',
             'description': 'Calendar event for NYC Return, organized '
                            'by Anthony Chedid.',
             'child': 'Anthony'},
            {'title': "Summer Chess Camp, Extended Week (Aug 31–Sep 9) "
                      "at GBC & Luke's",
             'date': '2026-08-31'},
            {'title': '148th NY State Championship, Albany Marriott',
             'date': '2026-09-04',
             'description': prizes,
             '_from_store': True},
        ],
        'action_items': [
            {'task': 'Confirm USCF membership before chess camp',
             'deadline': '2026-08-31',
             'description': 'Active USCF membership is required '
                            'before CCA chess camp starts.',
             'child': 'Carlin'},
            {'task': 'Register online at chessaction.com for any '
                     'desired chess tournament(s)',
             'deadline': None},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, kids, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    hidden_148 = [
        f for f in findings
        if 'Albany Marriott' in f['title']
    ]
    assert len(hidden_148) == 2
    assert all(f['store_ok'] for f in hidden_148)
    assert any('chessaction' in t for t in titles)
    assert not any('Hamptons' in t for t in titles)
    assert not any('NYC Return' in t for t in titles)
    assert not any('USCF' in t for t in titles)
    assert not any('Aug 31' in t and 'Sep 9' in t for t in titles)
    # The undated title-only 148th is the second event — keep it.
    assert oneshot_digest._leftover_chess_catalog_hit(
        parsed['events'][1]['title'], parsed['events'][1]['description'],
        kids) is None
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') >= 3
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][1])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][2])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][3])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][4])
    assert oneshot_digest._row_marked_hidden(parsed['events'][5])
    assert not oneshot_digest._row_marked_hidden(parsed['action_items'][0])
    assert oneshot_digest._row_marked_hidden(parsed['action_items'][1])
    assert oneshot_digest._conserve_is_catalog_noise(
        '148th NY State Championship, Albany Marriott',
        children=kids, description=prizes)
    assert not oneshot_digest._conserve_is_catalog_noise(
        '148th NY State Championship, Albany Marriott',
        children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        'Hamptons Flag Football Tournament',
        children=kids, description=hamptons_why)


def test_seed_skips_prize_fund_tournament_keeps_named_kid_dates():
    prizes = '$18,000 guaranteed prizes including $1,200 Mixed Doubles.'
    parsed = {'events': [], 'coming_up': []}
    open_events = [
        {'title': '148th NY State Championship, Albany Marriott',
         'child_name': 'Florie', 'start_time': '2026-09-04',
         'description': prizes},
        {'title': 'Register Anthony for Bulldog Ball Club Fall '
                  'Baseball Mini-Camp',
         'child_name': 'Anthony', 'start_time': '2026-08-31'},
        {'title': 'NYC Return',
         'child_name': 'Anthony', 'start_time': '2026-09-07',
         'description': 'Calendar event for NYC Return, organized '
                        'by Anthony Chedid.'},
    ]
    out = oneshot_digest.seed_coming_up_from_store(
        parsed, open_events, children=FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = [r.get('title') for r in (out.get('coming_up') or [])]
    assert not any('Albany Marriott' in (t or '') for t in titles)
    assert any('Bulldog Ball Club' in (t or '') for t in titles)
    assert any('NYC Return' in (t or '') for t in titles)


def test_keep_posted_fyi_hides_pickup_choice_stays():
    """Frances 2026-08-25: Update Caroline on the youth-group
    schedule is an FYI to an adult, not a kid to-do. Samantha:
    telling Justin which pickup time is homework. A roster kid
    in the title stays. Updating the school stays."""
    posted = ('She asked to be kept posted as his athletic '
              'schedule firms up.')
    parsed = {
        'events': [
            {'title': 'Update Caroline on youth-group schedule',
             'date': '2026-09-16',
             'description': posted,
             'child': 'Anthony'},
            {'title': "Let Justin Barilla know which pickup time "
                      "you'll use for Addie",
             'date': None,
             'description': 'before 2:45, at 2:45, or after 2:45',
             'child': 'Addie'},
            {'title': 'Update the school on pickup',
             'date': None},
            {'title': 'Update Coach on practice time',
             'date': None},
            {'title': 'Update Anthony on youth-group schedule',
             'date': '2026-09-16',
             'description': posted},
            {'title': 'Sarah arrives on the Jitney',
             'date': '2026-08-29'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert 'Update Caroline on youth-group schedule' in titles
    assert not any('Justin Barilla' in t for t in titles)
    assert not any('the school' in t for t in titles)
    assert not any('Coach' in t for t in titles)
    assert not any('Update Anthony' in t for t in titles)
    assert not any('Jitney' in t for t in titles)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][1])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][4])
    assert oneshot_digest._conserve_is_catalog_noise(
        'Update Caroline on youth-group schedule',
        children=FRANCES_KIDS, description=posted)
    assert not oneshot_digest._conserve_is_catalog_noise(
        "Let Justin Barilla know which pickup time you'll use for Addie",
        children=FRANCES_KIDS)


def test_seed_skips_keep_posted_fyi_keeps_named_kid_dates():
    parsed = {'events': [], 'coming_up': []}
    open_events = [
        {'title': 'Update Caroline on youth-group schedule',
         'child_name': 'Anthony', 'start_time': '2026-09-16',
         'description': 'She asked to be kept posted as his athletic '
                        'schedule firms up.'},
        {'title': 'Register Anthony for Bulldog Ball Club Fall '
                  'Baseball Mini-Camp',
         'child_name': 'Anthony', 'start_time': '2026-08-31'},
    ]
    out = oneshot_digest.seed_coming_up_from_store(
        parsed, open_events, children=FRANCES_KIDS, as_of=FRANCES_AS_OF)
    titles = [r.get('title') for r in (out.get('coming_up') or [])]
    assert not any('Caroline' in (t or '') for t in titles)
    assert any('Bulldog Ball Club' in (t or '') for t in titles)


def test_periodic_lice_watch_hides_lice_check_fee_stays():
    """Samantha 2026-08-25: periodic hair-and-scalp lice watch is a
    nurse FYI. Jordan's $35 lice-check fee and pay-lice-and-field-trip
    fees stay. A vaccine clinic stays. Not a needle for lice."""
    watch = ('Check hair and scalp periodically over the next 1–2 '
             'weeks for head lice')
    kids = [{'name': 'Addie'}, {'name': 'Benny'}, {'name': 'Mason'}]
    parsed = {
        'events': [
            {'title': watch,
             'date': None,
             'child': 'Addie'},
            {'title': 'Order PS 267 school supplies and pay lice and '
                      'field-trip fees',
             'date': None,
             'description': '$35 lice check at ps267pta.org/packet/15043',
             'child': 'Mason'},
            {'title': 'PS 267: school supplies, lice check fee, and '
                      'field trip costs due',
             'date': None,
             'child': 'Mason'},
            {'title': 'Weekly vaccine clinic on 5th Avenue',
             'date': None,
             'child': 'Addie'},
            {'title': 'Sarah arrives on the Jitney',
             'date': '2026-08-29'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(
        parsed, kids, as_of=FRANCES_AS_OF)
    titles = {f['title'] for f in findings}
    assert watch in titles
    assert not any('lice check fee' in t for t in titles)
    assert not any('pay lice' in t for t in titles)
    assert not any('vaccine clinic' in t for t in titles)
    assert not any('Jitney' in t for t in titles)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][1])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][2])
    assert oneshot_digest._conserve_is_catalog_noise(watch, children=kids)
    assert not oneshot_digest._conserve_is_catalog_noise(
        'PS 267: school supplies, lice check fee, and field trip costs due',
        children=kids)


def test_seed_skips_periodic_lice_watch_keeps_named_kid_dates():
    watch = ('Check hair and scalp periodically over the next 1–2 '
             'weeks for head lice')
    parsed = {'events': [], 'coming_up': []}
    open_events = [
        {'title': watch,
         'child_name': 'Addie', 'start_time': '2026-09-04'},
        {'title': 'Register Anthony for Bulldog Ball Club Fall '
                  'Baseball Mini-Camp',
         'child_name': 'Anthony', 'start_time': '2026-08-31'},
    ]
    out = oneshot_digest.seed_coming_up_from_store(
        parsed, open_events,
        children=FRANCES_KIDS + [{'name': 'Addie'}],
        as_of=FRANCES_AS_OF)
    titles = [r.get('title') for r in (out.get('coming_up') or [])]
    assert not any('head lice' in (t or '') for t in titles)
    assert any('Bulldog Ball Club' in (t or '') for t in titles)


