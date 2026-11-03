"""Digest 2.0 cutover: gates, Remember, conservation, persist, shadow.

Offline — mocked Anthropic, injected emails, no Gmail. See
docs/DIGEST_THAT_WORKS_2026-08-14.md §5b.
"""

import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import (
    CANNED_JSON, CHILDREN, EMAILS, _mock_client, _mock_db,
)


def _oneshot_db(email='alixgrosbard@gmail.com'):
    db = _mock_db(user={'id': 'u1', 'email': email, 'display_name': 'Alix'})
    db.get_dismissed_titles.return_value = ['Nanny interview']
    db.get_open_action_items.return_value = [
        {'task': 'Sign camp gratuity form', 'deadline': '2026-08-18',
         'child_name': 'Jack', 'source_subject': 'Camp'},
    ]
    db.get_week_ahead_events.return_value = [
        {'title': "Lucie's gymnastics start", 'start_time': '2026-09-02',
         'child_name': 'Lucie', 'description': '', 'location': '',
         'source_subject': 'Gymnastics'},
        {'title': 'Camp last day', 'start_time': '2026-08-15',
         'child_name': 'Jack', 'description': '', 'location': '',
         'source_subject': 'Camp'},
        {'title': 'Ensure each Add-On activity is only selected once',
         'start_time': '2026-09-30', 'child_name': 'Family',
         'description': '', 'location': '', 'source_subject': 'Camp FAQ'},
        {'title': 'Winter concert save the date',
         'start_time': '2026-11-15', 'child_name': 'Jack',
         'description': '', 'location': '', 'source_subject': 'School'},
    ]
    db.get_user_digest_history.return_value = [
        {'sent_at': '2026-08-14 07:00:00', 'digest_content': '<p>Today</p>'},
        {'sent_at': '2026-08-13 07:00:00',
         'digest_content': '<p>Picture day Friday. Wear uniforms.</p>'},
    ]
    db.add_action_item.side_effect = lambda **kw: 'a-' + kw['task'][:8]
    db.add_pending_event.side_effect = lambda **kw: 'e-' + kw['title'][:8]
    db.is_action_done.return_value = False
    db.is_action_dismissed.return_value = False
    db.is_event_dismissed.return_value = False
    return db


@pytest.fixture(autouse=True)
def _clear_oneshot_flags(monkeypatch):
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_SHADOW_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_DIGEST_ACCOUNTS', raising=False)
    monkeypatch.delenv('ONESHOT_SHADOW_ACCOUNTS', raising=False)
    monkeypatch.delenv('ONESHOT_FLEET_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_NEW_SIGNUPS_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_CUTOVER_WAVES_ENABLED', raising=False)
    monkeypatch.delenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', raising=False)
    monkeypatch.delenv('GRADER_HIDDEN_NOT_COVERED', raising=False)
    monkeypatch.delenv('NOTIFY_EMAIL', raising=False)


# ---------------------------------------------------------------- flags















def test_retired_engine_selection_flags_are_not_advertised():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py')).read()
    assert "('ONESHOT_DIGEST_ENABLED', 'bool', None)" not in src
    assert "('ONESHOT_SHADOW_ENABLED', 'bool', None)" not in src
    assert "('ONESHOT_FLEET_ENABLED', 'bool', 'ONESHOT_DIGEST_ENABLED')" not in src
    assert "('ONESHOT_NEW_SIGNUPS_ENABLED', 'killsw', 'ONESHOT_DIGEST_ENABLED')" not in src
    assert "('ONESHOT_CUTOVER_WAVES_ENABLED', 'killsw', 'ONESHOT_DIGEST_ENABLED')" not in src
    assert "('CUTOVER_REPAIR_VISIBLE_COVERAGE', 'bool', None)" in src
    assert "('GRADER_HIDDEN_NOT_COVERED', 'bool', 'CUTOVER_REPAIR_VISIBLE_COVERAGE')" in src
    assert "('FOUNDER_CHECKIN_ENABLED', 'bool', None)" in src
    assert "('CONFLICT_HEADSUP_ENABLED', 'bool', None)" in src
    assert "('SCHOOL_CALENDAR_SPINE', 'killsw', None)" in src
    assert "('SCHOOL_CALENDAR_LOOKUP', 'killsw', 'SCHOOL_CALENDAR_SPINE')" in src
    assert "('SCHOOL_CALENDAR_ASSURANCE', 'bool', None)" in src



# ---------------------------------------------------------------- remember

def test_remember_block_has_preferences_future_items_dismissed():
    db = _oneshot_db()
    block = oneshot_digest.build_remember_block(
        db, 'u1', 'alixgrosbard@gmail.com', '2026-08-14')
    assert 'PREFERENCES' in block
    assert 'childcare hiring are private' in block
    assert 'DISMISSED' in block and 'Nanny interview' in block
    assert 'OPEN TO-DOS' in block and 'Sign camp gratuity form' in block
    assert 'candidates for action_items' in block
    assert 'still-relevant obligations, deadlines, required forms, and medical follow-ups' in block
    assert 'Sparse context is not proof that an item is completed or optional' in block
    assert 'FUTURE STORED ITEMS' in block
    assert "Lucie's gymnastics start" in block  # 19 days out, inside 60-day remember
    assert 'Camp last day' in block
    # Sept 30 FAQ is 47d — inside 60, so it is a Remember CANDIDATE.
    # Conservation still will not paste it (CONSERVE_EVENT_HORIZON_DAYS=0).
    assert 'Add-On activity' in block
    # Nov 15 is 93d — still past Remember. Horizon is not "everything."
    assert 'Winter concert' not in block
    assert 'YESTERDAY' in block and 'Picture day Friday' in block
    # Today's just-sent digest is NOT memory (delta 5).
    assert '>Today</' not in block


def test_remember_skips_todays_sent_digest():
    html = oneshot_digest._yesterday_sent_html(
        _oneshot_db(), 'u1', '2026-08-14')
    assert 'Picture day Friday' in html
    assert html.count('Today') == 0 or 'Picture' in html


def test_prompt_includes_remember_as_data_not_rule_swamp():
    remember = oneshot_digest.build_remember_block(
        _oneshot_db(), 'u1', 'alixgrosbard@gmail.com', '2026-08-14')
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix'}, CHILDREN, EMAILS, '2026-08-14',
        remember_block=remember)
    assert 'MEMORY:' in prompt
    assert 'Honor PREFERENCES exactly' in prompt
    assert 'school, camp, or program' in prompt
    # Rules stay a human-sized brief; memory AND the 14-day weekday
    # strip are data, not more rules. Ceiling 110 covers the four
    # miss-class sentences (first/last day, medical, deadline signup,
    # weekday) folded into rules 1, 2 and 8.
    rules = prompt.split('MEMORY:')[0]
    if 'CALENDAR (weekday=date)' in rules:
        before, after = rules.split('CALENDAR (weekday=date)', 1)
        cut = after.find('Read every email')
        after = after[cut:] if cut >= 0 else ''
        rules = before + after
    # Count RULE lines, not the two trailing blanks that separate the
    # block from MEMORY (it ends "\n\n"). Those are not instructions, and
    # with the block at 108 real lines the artefact alone tripped the cap.
    # The ceiling stays 110 real lines -- trim a rule, do not raise it.
    rule_lines = rules.rstrip("\n").split("\n")
    assert len(rule_lines) < 110, (
        f"instruction block is {len(rule_lines)} lines")


# ---------------------------------------------------------------- conserve

def test_conservation_keeps_forgotten_open_todo_not_stored_events():
    parsed = {
        'events': [{'title': 'Picture day — wear uniform', 'date': '2026-08-21',
                    'child': 'Jack'}],
        'action_items': [],
    }
    out = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[{'task': 'Sign camp gratuity form',
                       'deadline': '2026-08-18', 'child_name': 'Jack'}],
        open_events=[
            {'title': 'Camp last day', 'start_time': '2026-08-15',
             'child_name': 'Jack'},
            {'title': "Lucie's gymnastics start", 'start_time': '2026-09-02',
             'child_name': 'Lucie'},
            {'title': 'Ensure each Add-On activity is only selected once',
             'start_time': '2026-09-30', 'child_name': 'Family'},
        ],
        as_of='2026-08-14',
    )
    tasks = [a['task'] for a in out['action_items']]
    titles = [e['title'] for e in out['events']]
    assert 'Sign camp gratuity form' in tasks
    # Events are Remember candidates. The net does not paste them.
    assert 'Camp last day' not in titles
    assert "Lucie's gymnastics start" not in titles
    assert 'Add-On activity' not in ' '.join(titles)
    assert any(a.get('_conserved') for a in out['action_items'])
    assert not any(e.get('_conserved') for e in out['events'])
    assert all(a.get('parent_actionable') == 1 for a in out['action_items'])


def test_seed_coming_up_keeps_named_kid_date_not_junk():
    parsed = {
        'events': [{'title': 'Picture day', 'date': '2026-08-21',
                    'child': 'Jack'}],
        'coming_up': [],
    }
    out = oneshot_digest.seed_coming_up_from_store(
        parsed,
        open_events=[
            {'title': "Lucie's gymnastics start", 'start_time': '2026-09-02',
             'child_name': 'Lucie'},
            {'title': 'Session 12 End – Lacrosse Camp / Little Stars',
             'start_time': '2026-08-21', 'child_name': 'Jack'},
            {'title': 'All-school picnic', 'start_time': '2026-09-10',
             'child_name': 'Family'},
        ],
        children=[{'name': 'Lucie'}, {'name': 'Jack'}],
        as_of='2026-08-14',
    )
    titles = [e['title'] for e in out['coming_up']]
    assert "Lucie's gymnastics start" in titles
    assert 'Session 12 End' not in ' '.join(titles)
    assert 'picnic' not in ' '.join(titles).lower()
    assert [e['title'] for e in out['events']] == ['Picture day']


def test_seed_coming_up_drops_past_close_camp_even_when_named():
    """Samantha 2026-08-24: Family Camp Week 3 closed 07/10 sat on
    Coming Up because seed only checked leftover-catalog titles. The
    junk floor already knew this shape. A named kid does not make a
    closed week homework."""
    title = ('Register for Family Camp Week 3 before '
             'registration closes 07/10/2026')
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2026-09-01',
            'child_name': 'Jack',
        }],
        children=[{'name': 'Jack'}, {'name': 'Lucie'}],
        as_of='2026-08-24',
    )
    assert title not in [e['title'] for e in out['coming_up']]
    gym = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': "Lucie's gymnastics start",
            'start_time': '2026-09-02',
            'child_name': 'Lucie',
        }],
        children=[{'name': 'Lucie'}],
        as_of='2026-08-24',
    )
    assert "Lucie's gymnastics start" in [e['title'] for e in gym['coming_up']]


def test_seed_coming_up_drops_mini_family_cit_dump():
    """Samantha Coming Up: Family Camp / Mini-Camp / CIT listing."""
    title = ('Family Camp / Mini-Camp / Full Day Camp / '
             'CIT Program start date')
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2026-08-31',
            'child_name': 'Jack',
        }],
        children=[{'name': 'Jack'}],
        as_of='2026-08-24',
    )
    assert out['coming_up'] == []


def test_seed_coming_up_drops_past_titled_camp_week():
    """Frances 2026-08-24: June chess camp stored with a fall date."""
    title = ('Register for Summer Chess Camp '
             '(Week 2: June 15-18)')
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2026-09-01',
            'child_name': 'Jack',
        }],
        children=[{'name': 'Jack'}],
        as_of='2026-08-24',
    )
    assert out['coming_up'] == []


def test_seed_coming_up_keeps_future_camp_week():
    """A still-true Family Camp week next month is Coming Up."""
    title = 'Family Camp Week 11 (08/31/2026-09/04/2026)'
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2026-08-31',
            'child_name': 'Jack',
        }],
        children=[{'name': 'Jack'}],
        as_of='2026-08-24',
    )
    assert title in [e['title'] for e in out['coming_up']]


def test_conservation_drops_past_close_camp_even_with_future_deadline():
    """Dragged-forward deadline is not homework when the title itself
    says the camp close already passed."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Register for Family Camp Week 3 before '
                     'registration closes 07/10/2026',
             'deadline': '2026-09-01', 'child_name': 'Jack'},
            {'task': "RSVP to Lucie's class picnic",
             'deadline': '2026-08-28', 'child_name': 'Lucie'},
        ],
        open_events=[],
        as_of='2026-08-24',
        children=[{'name': 'Jack'}, {'name': 'Lucie'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    assert any('class picnic' in t for t in tasks)
    assert not any('Family Camp Week 3' in t for t in tasks)


def test_conservation_keeps_late_form_that_names_its_due_day():
    """A handbook due date in the title is paperwork, not a camp
    catalog. The few-days-late rule still applies."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[{
            'task': 'Sign the handbook acknowledgment due August 20',
            'deadline': '2026-08-20',
            'child_name': 'Jack',
        }],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Jack'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    assert any('handbook' in t.lower() for t in tasks)


def test_conservation_keeps_late_camp_health_form():
    """A camp health form that names a due day is paperwork, not a
    leftover week listing — even though the title says camp."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[{
            'task': 'Submit camp health form due August 20',
            'deadline': '2026-08-20',
            'child_name': 'Jack',
        }],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Jack'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    assert any('health form' in t.lower() for t in tasks)


def test_seed_coming_up_keeps_january_camp_on_december_letter():
    """Month-name dates roll across New Year. A December letter that
    says January 5 is next winter, not leftover last January."""
    title = 'Winter Camp week of January 5'
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2027-01-05',
            'child_name': 'Jack',
        }],
        children=[{'name': 'Jack'}],
        as_of='2026-12-20',
    )
    assert title in [e['title'] for e in out['coming_up']]


def test_seed_coming_up_drops_december_camp_on_january_letter():
    """The inverse wrap: a January letter that says December 15 is
    last month, not next December. Store date is dragged into the
    Coming Up window so horizon alone would keep it."""
    title = 'Holiday Camp week of December 15'
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2027-01-20',
            'child_name': 'Jack',
        }],
        children=[{'name': 'Jack'}],
        as_of='2027-01-05',
    )
    assert out['coming_up'] == []


def test_stub_render_urls_strips_live_ids():
    parsed = {
        'events': [{'title': 'Picture day', 'id': 'real-event-id'}],
        'action_items': [{'task': 'Sign slip', '_action_id': 'real-action-id'}],
    }
    out = oneshot_digest._stub_render_urls(parsed)
    assert 'id' not in out['events'][0]
    assert '_action_id' not in out['action_items'][0]
    assert out['action_items'][0]['_done_url'] == '#'


def test_conservation_keeps_undated_homework_renderable():
    """Alix's 7am To do list is undated watch/schedule/open tasks.
    Dated homework (Reply to Shana) stays on the calendar. The
    renderer only shows undated rows when parent_actionable==1."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[{
            'task': 'Reply to Shana to schedule a phone chat',
            'deadline': None, 'child_name': 'Jack & Lucie',
        }],
        open_events=[],
        as_of='2026-08-14',
    )
    assert len(out['action_items']) == 1
    row = out['action_items'][0]
    assert row['task'].startswith('Reply to Shana')
    assert row['parent_actionable'] == 1
    assert row.get('_conserved') is True


def test_conservation_drops_undated_camp_week_dump():
    """A leftover store of camp weeks / browse-and-enroll is not
    homework. Dumping it into To do (Show 19 more) fails the paid bar."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Authorize Amy at Mohawk Day Camp to process the '
                     '$500 Week 7 payment',
             'deadline': None, 'child_name': 'Noa'},
            {'task': 'Browse Flip-Flop Gymnastics schedule and enroll '
                     'child in a class',
             'deadline': None, 'child_name': 'Family'},
            {'task': 'Read new message from Ramapo Camp in the portal',
             'deadline': None, 'child_name': 'Reid'},
            {'task': 'Complete SafeSport training for travel team',
             'deadline': None, 'child_name': 'Jack'},
            {'task': 'Reply to Shana to schedule a phone chat',
             'deadline': None, 'child_name': 'Jack'},
            {'task': 'Submit Jack immunization form',
             'deadline': '2026-08-20', 'child_name': 'Jack'},
        ],
        open_events=[],
        as_of='2026-08-14',
    )
    tasks = [a['task'] for a in out['action_items']]
    assert any('Reply to Shana' in t for t in tasks)
    assert any('immunization' in t.lower() for t in tasks)
    joined = ' '.join(tasks).lower()
    assert 'week 7' not in joined
    assert 'flip-flop' not in joined
    assert 'ramapo' not in joined
    assert 'safesport' not in joined


def test_conservation_drops_undated_signup_vote_junk():
    """Allison/Tom 2026-08-23: leftover-footer is gone, but conserve
    still pasted undated 'sign up' / vote rows into To do. Those are
    not a missed form. Real paperwork still rides."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Vote in the Best of Georgia pet business awards',
             'deadline': None, 'child_name': 'Family'},
            {'task': 'Sign up on the interest list for the White Water '
                     'Rafting Trip',
             'deadline': None, 'child_name': 'Family'},
            {'task': 'Sign up to be a PVA Volunteer',
             'deadline': None, 'child_name': 'Family'},
            {'task': "Sign Jack's permission slip for the field trip",
             'deadline': None, 'child_name': 'Jack'},
            {'task': 'Reply to the teacher about conference times',
             'deadline': None, 'child_name': 'Quinn'},
        ],
        open_events=[],
        as_of='2026-08-23',
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('permission slip' in t.lower() for t in tasks)
    assert any('conference' in t.lower() for t in tasks)
    assert 'pet business' not in joined
    assert 'white water' not in joined
    assert 'pva volunteer' not in joined


def test_conservation_keeps_named_kid_signup_drops_belt_testing():
    """Courtney 2026-08-23: 'Sign Kinsley up for lessons' is a real
    kid line. Allison's undated belt-testing / cafeteria volunteer
    rows are leftover."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Sign Kinsley up for August private lessons at '
                     '8 Count Dance Academy',
             'deadline': None, 'child_name': 'Kinsley'},
            {'task': "Sign up for your child's belt testing at the "
                     'Front Desk',
             'deadline': None, 'child_name': 'Family'},
            {'task': 'Sign up for the 9/1 cafeteria volunteer slot',
             'deadline': '2026-09-01', 'child_name': 'Family'},
            {'task': "Sign Jack's permission slip for the field trip",
             'deadline': None, 'child_name': 'Jack'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Kinsley'}, {'name': 'Jack'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('kinsley' in t.lower() and 'lesson' in t.lower()
               for t in tasks)
    assert any('permission slip' in t.lower() for t in tasks)
    assert 'belt test' not in joined
    assert 'cafeteria volunteer' not in joined


def test_conservation_keeps_both_siblings_same_form():
    """Allison Hamilton 2026-08-23: Carter's Awana form and Quinn's
    Awana form shared 7 of 8 tokens, so conserve kept only Carter.
    Two roster kids, two forms."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': "Complete Carter's Awana 2026-2027 Attendee Info "
                     'Form online',
             'deadline': None, 'child_name': 'Carter'},
            {'task': "Complete Quinn's Awana 2026-2027 Attendee Info "
                     'Form online',
             'deadline': None, 'child_name': 'Quinn'},
            {'task': 'Vote daily for Camp Bow Wow Alpharetta in 2026 '
                     'Best of Georgia',
             'deadline': None, 'child_name': 'Carter'},
            {'task': "Pick up Quinn's SC hot pink leotard from ADA office",
             'deadline': None, 'child_name': 'Quinn'},
            {'task': "Add funds to Quinn's MySchoolBucks cafeteria account",
             'deadline': None, 'child_name': 'Quinn'},
            {'task': "Pre-order Quinn's school portraits online for free "
                     'delivery to Whitlow Elementary',
             'deadline': None, 'child_name': 'Quinn'},
            {'task': 'Respond to Whitlow PTO volunteer interest inquiry',
             'deadline': None, 'child_name': 'Quinn'},
            {'task': 'Register Carter for First Kids Praise at FBC Cumming',
             'deadline': None, 'child_name': 'Carter'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Carter'}, {'name': 'Quinn'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert sum('awana' in t.lower() and 'form' in t.lower()
               for t in tasks) == 2
    assert any('carter' in t.lower() and 'awana' in t.lower()
               for t in tasks)
    assert any('quinn' in t.lower() and 'awana' in t.lower()
               for t in tasks)
    assert any('leotard' in t.lower() for t in tasks)
    assert any('myschoolbucks' in t.lower() for t in tasks)
    assert any('portrait' in t.lower() for t in tasks)
    assert any('pto volunteer' in t.lower() for t in tasks)
    assert any('first kids praise' in t.lower() for t in tasks)
    assert 'best of georgia' not in joined
    assert 'bow wow' not in joined


def test_conservation_keeps_recently_late_form_drops_stale_orientation():
    """A handbook due three days ago is still sitting open. Keep it.
    Kindergarten orientation from three weeks ago is stale. A leftover
    vote with a date is still junk."""
    kids = [{'name': 'Charles'}, {'name': 'John'}, {'name': 'Carter'}]
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Print, sign, and return the RUSD Family Handbook '
                     'Acknowledgement Form',
             'deadline': '2026-08-20', 'child_name': 'Charles'},
            {'task': 'Register for First Kids Kindergarten Parent '
                     'Orientation at FBC Cumming',
             'deadline': '2026-08-02', 'child_name': 'Carter'},
            {'task': 'Vote daily for Camp Bow Wow Alpharetta in 2026 '
                     'Best of Georgia',
             'deadline': '2026-08-22', 'child_name': 'Carter'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=kids,
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('handbook' in t.lower() for t in tasks)
    assert 'orientation' not in joined
    assert 'bow wow' not in joined
    assert 'vote' not in joined


def test_conservation_keeps_hamilton_1_0_letter_titles():
    """Allison Hamilton 2026-08-23 1.0 letter: kid is on the pill, not
    the headline. Same Awana line twice. Votes still drop."""
    kids = [{'name': 'Carter'}, {'name': 'Quinn'}]
    letter = [
        {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
         'deadline': None, 'child_name': 'Carter'},
        {'task': 'Complete Awana 2026-2027 Attendee Info Form online',
         'deadline': None, 'child_name': 'Quinn'},
        {'task': 'Add funds to MySchoolBucks cafeteria account',
         'deadline': None, 'child_name': 'Quinn'},
        {'task': 'Pre-order school portraits online for free delivery '
                 'to Whitlow Elementary',
         'deadline': None, 'child_name': 'Quinn'},
        {'task': "Pick up SC hot pink leotard from ADA office "
                 "(on the table behind Ms. Arseneau's desk)",
         'deadline': None, 'child_name': 'Quinn'},
        {'task': 'Respond to Whitlow PTO volunteer interest inquiry',
         'deadline': None, 'child_name': 'Quinn'},
        {'task': 'Vote daily for Camp Bow Wow Alpharetta in 2026 '
                 'Best of Georgia',
         'deadline': None, 'child_name': 'Carter'},
        {'task': 'Sign up for your child\'s belt testing at the Front Desk',
         'deadline': None, 'child_name': 'Unknown'},
    ]
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=letter,
        open_events=[],
        as_of='2026-08-23',
        children=kids,
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    awana = [a for a in out['action_items']
             if 'awana' in (a.get('task') or '').lower()]
    assert len(awana) == 2
    assert { (a.get('child') or '').split(',')[0].strip()
             for a in awana } >= {'Carter', 'Quinn'}
    assert any('myschoolbucks' in t.lower() or 'cafeteria' in t.lower()
               for t in tasks)
    assert any('portrait' in t.lower() for t in tasks)
    assert any('leotard' in t.lower() for t in tasks)
    assert any('pto' in t.lower() and 'respond' in t.lower() for t in tasks)
    assert 'bow wow' not in joined
    assert 'belt test' not in joined
    assert 'best of georgia' not in joined


def test_conservation_does_not_duplicate_matching_title():
    parsed = {
        'events': [{'title': "Lucie's gymnastics start", 'date': '2026-09-02'}],
        'action_items': [{'task': 'Sign camp gratuity form'}],
    }
    out = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[{'task': 'Sign camp gratuity form'}],
        open_events=[{'title': "Lucie's gymnastics start"}],
    )
    assert len(out['action_items']) == 1
    assert len(out['events']) == 1
    assert out['_conserved'] == []


def test_jordan_synagogue_preferences_in_remember():
    db = _oneshot_db(email='jpkafenbaum@gmail.com')
    block = oneshot_digest.build_remember_block(
        db, 'u1', 'jpkafenbaum@gmail.com', '2026-08-14')
    assert "Julian's nursery school is at the family synagogue" in block
    assert 'never Julian' in block
    assert 'Do not drop Spencer' in block


def test_frances_staffing_preference_in_remember():
    db = _oneshot_db(email='francesmfontaine@gmail.com')
    block = oneshot_digest.build_remember_block(
        db, 'u1', 'francesmfontaine@gmail.com', '2026-08-14')
    assert 'PREFERENCES' in block
    assert 'childcare hiring are private' in block
    assert oneshot_digest.preference_sentences_for(
        'francesmfontaine@gmail.com') == [
            oneshot_digest._STAFFING_PRIVATE]


def test_congregation_adult_drops_services_keeps_tot_and_family_tickets():
    parsed = {
        'events': [
            {'title': 'Central Synagogue: Erev Rosh Hashanah, David Geffen Hall',
             'date': '2026-09-11', 'child': 'Julian'},
            {'title': 'Reverse Tashlich Park Cleanup',
             'date': '2026-09-06', 'child': 'Julian'},
            {'title': 'Tot Shabbat at Central Synagogue',
             'date': '2026-09-05', 'child': 'Julian'},
            {'title': 'NY Preschool: Endless Summer Camp Ends',
             'date': '2026-09-03', 'child': 'Julian'},
        ],
        'action_items': [
            {'task': 'Access and share Central Synagogue High Holy Day tickets',
             'deadline': None, 'child': 'Julian', 'parent_actionable': 1},
            {'task': 'Register for Reverse Tashlich Park Cleanup',
             'deadline': None, 'child': 'Julian', 'parent_actionable': 1},
        ],
    }
    out = oneshot_digest.apply_congregation_adult(parsed)
    titles = [e['title'] for e in out['events']]
    tasks = [a['task'] for a in out['action_items']]
    assert 'Erev Rosh Hashanah' not in ' '.join(titles)
    assert 'Reverse Tashlich' not in ' '.join(titles)
    assert any('Tot Shabbat' in t for t in titles)
    assert any('Endless Summer' in t for t in titles)
    assert any('High Holy Day tickets' in t for t in tasks)
    ticket = [a for a in out['action_items'] if 'tickets' in a['task'].lower()][0]
    assert ticket['child'] == 'Family'
    assert not any('Reverse Tashlich' in t for t in tasks)


def test_conservation_keeps_named_kid_afterschool_not_high_holiday():
    children = [{'name': 'Mason'}, {'name': 'Spencer'}, {'name': 'Julian'}]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[],
        open_events=[
            {'title': 'Mason: Multi-Sport Afterschool Program Begins',
             'start_time': '2026-09-14', 'child_name': 'Mason'},
            {'title': 'Spencer baby music class',
             'start_time': '2026-09-08', 'child_name': 'Spencer'},
            {'title': 'Central Synagogue: Erev Rosh Hashanah',
             'start_time': '2026-09-11', 'child_name': 'Julian'},
            {'title': 'Camp last day',
             'start_time': '2026-08-15', 'child_name': 'Mason'},
        ],
        as_of='2026-08-14',
        children=children,
    )
    titles = [e['title'] for e in out['events']]
    joined = ' '.join(titles)
    assert 'Afterschool' in joined
    assert 'baby music' in joined
    assert 'Erev Rosh Hashanah' not in joined
    assert 'Camp last day' not in joined


def test_conservation_keeps_each_prek_phase_in_day():
    """Alix 2026-08-15: model listed Lucie's ramp; HTML then ate it.
    Conservation must still be able to re-add every day, not one title."""
    children = [{'name': 'Lucie'}, {'name': 'Jack'}]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[],
        open_events=[
            {'title': 'Pre-K Transition — Group A (8:45–10:00am)',
             'start_time': '2026-09-10', 'child_name': 'Lucie'},
            {'title': 'Pre-K Transition — Group A (10:30–11:45am)',
             'start_time': '2026-09-11', 'child_name': 'Lucie'},
            {'title': 'Pre-K Transition — Whole Group (8:45–11:00am)',
             'start_time': '2026-09-14', 'child_name': 'Family'},
            {'title': 'Pre-K Regular Schedule Begins (8:45am–2:50pm)',
             'start_time': '2026-09-22', 'child_name': 'Lucie'},
            {'title': 'Camp last day',
             'start_time': '2026-08-21', 'child_name': 'Jack'},
        ],
        as_of='2026-08-14',
        children=children,
    )
    dates = sorted(e['date'] for e in out['events'])
    assert dates == ['2026-09-10', '2026-09-11', '2026-09-14', '2026-09-22']
    assert not any('Camp last day' in (e.get('title') or '') for e in out['events'])


def test_remember_horizon_is_sixty_days():
    assert oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS == 60
    assert oneshot_digest._date_within_horizon(
        '2026-09-19', '2026-08-14', oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS)
    assert oneshot_digest._date_within_horizon(
        '2026-09-30', '2026-08-14', oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS)
    assert not oneshot_digest._date_within_horizon(
        '2026-11-15', '2026-08-14', oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS)


def test_attach_source_stamps_sender_and_gmail_id():
    parsed = {
        'events': [{'title': 'Picture day', 'source_subject': 'Picture Day'}],
        'action_items': [{'task': 'Sign slip', 'source_subject': 'Practice moved'}],
    }
    emails = [
        {'gmail_id': 'g1', 'sender': 'PS 87 <news@ps87.org>',
         'subject': 'Picture Day'},
        {'gmail_id': 'g2', 'sender': 'Coach <coach@soccer.org>',
         'subject': 'Practice moved'},
    ]
    out = oneshot_digest.attach_source_from_emails(parsed, emails)
    assert out['events'][0]['source_sender'] == 'PS 87 <news@ps87.org>'
    assert out['events'][0]['gmail_id'] == 'g1'
    assert out['action_items'][0]['source_sender'].startswith('Coach')
    assert out['action_items'][0]['gmail_id'] == 'g2'


def test_attach_source_email_number_needs_subject_proof():
    """REWRITTEN with SOURCE_LINK_PROOF (2026-08-31). This test used to
    pin "the number wins over the subject" — which is the exact defect
    Lauren reported: a conserved row that came from no email, and a
    chunk row numbered inside its own slice, both carry numbers that
    point at someone else's message. Now the number is a HINT the
    subject must confirm; a row with a number and no subject resolves
    nothing, and its See email degrades to a Gmail subject search."""
    parsed = {
        'events': [{'title': 'Picture day', 'source_email_num': 2,
                    'source_subject': 'Practice moved'}],
        'action_items': [{'task': 'Sign slip', 'source_email_num': 1,
                          'source_subject': ''}],
    }
    emails = [
        {'gmail_id': 'g1', 'sender': 'PS 87 <news@ps87.org>',
         'subject': 'Picture Day'},
        {'gmail_id': 'g2', 'sender': 'Coach <coach@soccer.org>',
         'subject': 'Practice moved'},
    ]
    out = oneshot_digest.attach_source_from_emails(parsed, emails)
    # Number 2 + the subject of email 2: proven, resolves.
    assert out['events'][0]['gmail_id'] == 'g2'
    # A bare number is not evidence: unresolved, never guessed.
    assert out['action_items'][0].get('gmail_id', '') == ''
    # The old behaviour is one env var away (kill switch).
    with oneshot_digest.forced_flags({'SOURCE_LINK_PROOF': False}):
        parsed2 = {
            'events': [],
            'action_items': [{'task': 'Sign slip', 'source_email_num': 1}],
        }
        out2 = oneshot_digest.attach_source_from_emails(parsed2, emails)
    assert out2['action_items'][0]['gmail_id'] == 'g1'


def test_attach_source_does_not_collapse_every_row_onto_a_short_subject():
    """lcfreeman 2026-08-19: newest email subject was a kid name sitting
    inside every item's source_subject. First-substring-wins stamped
    that one Gmail id onto every row, so every See email button opened
    the same message."""
    parsed = {
        'events': [
            {'title': 'Soccer starts',
             'source_subject': 'PSC Fall Rec Soccer for Isabelle'},
            {'title': 'Back to school night',
             'source_subject': 'PUSD Back-to-School Night for Isabelle'},
        ],
        'action_items': [
            {'task': 'Return library books',
             'source_subject': 'Wildwood library books for Isabelle'},
        ],
    }
    emails = [
        {'gmail_id': 'wrong-newest', 'sender': 'Friend <a@x.com>',
         'subject': 'Isabelle'},
        {'gmail_id': 'soccer', 'sender': 'PSC <coach@x.com>',
         'subject': 'PSC Fall Rec Soccer for Isabelle'},
        {'gmail_id': 'school', 'sender': 'PUSD <news@x.com>',
         'subject': 'PUSD Back-to-School Night for Isabelle'},
        {'gmail_id': 'books', 'sender': 'Wildwood <w@x.com>',
         'subject': 'Wildwood library books for Isabelle'},
    ]
    out = oneshot_digest.attach_source_from_emails(parsed, emails)
    assert out['events'][0]['gmail_id'] == 'soccer'
    assert out['events'][1]['gmail_id'] == 'school'
    assert out['action_items'][0]['gmail_id'] == 'books'
    assert 'wrong-newest' not in {
        out['events'][0]['gmail_id'],
        out['events'][1]['gmail_id'],
        out['action_items'][0]['gmail_id'],
    }


def test_attach_source_overwrites_hallucinated_email_number_id():
    """Model copies '1' from --- EMAIL 1 --- into gmail_id. That used to
    block the real stamp because a non-empty id was treated as already
    set."""
    parsed = {
        'events': [{'title': 'Picture day', 'source_subject': 'Picture Day',
                    'gmail_id': '1'}],
        'action_items': [],
    }
    emails = [
        {'gmail_id': '19ef47620bf2d5da', 'sender': 'PS 87 <news@ps87.org>',
         'subject': 'Picture Day'},
    ]
    out = oneshot_digest.attach_source_from_emails(parsed, emails)
    assert out['events'][0]['gmail_id'] == '19ef47620bf2d5da'


def test_normalize_parsed_drops_numeric_gmail_id():
    data = {
        'summary': 'Picture day.',
        'events': [{'title': 'Picture day', 'child': 'Jack',
                    'gmail_id': '1', 'source_email_num': 1,
                    'source_subject': 'Picture Day'}],
        'action_items': [{'task': 'Sign slip', 'child': 'Jack',
                          'source_email_id': '2', 'source_email_num': 2}],
    }
    out = oneshot_digest._normalize_parsed(data, CHILDREN)
    assert out['events'][0]['gmail_id'] == ''
    assert out['events'][0]['source_email_num'] == 1
    assert out['action_items'][0]['gmail_id'] == ''
    assert out['action_items'][0]['source_email_num'] == 2


def test_attach_source_matches_paraphrased_subject():
    parsed = {
        'events': [{'title': 'Funday',
                    'source_subject': 'Family Funday at Dan and Nehas'}],
        'action_items': [],
    }
    emails = [{
        'gmail_id': 'g-funday',
        'sender': 'Dan <dan@example.com>',
        'subject': 'Re: Family Funday at Dan and Nehas this Sunday',
    }]
    out = oneshot_digest.attach_source_from_emails(parsed, emails)
    assert out['events'][0]['gmail_id'] == 'g-funday'


def test_conservation_dated_confirmation_blob_stays_out():
    """Dated leftover mail is not homework. A dated form / RSVP still is."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Sign Up Confirmation',
             'deadline': '2026-08-24', 'child_name': 'Braden'},
            {'task': 'Sign camp gratuity form',
             'deadline': '2026-08-24', 'child_name': 'Jack'},
            {'task': "RSVP to Mason's after-school soccer",
             'deadline': '2026-08-26', 'child_name': 'Mason'},
        ],
        open_events=[],
        as_of='2026-08-24',
        children=[{'name': 'Braden'}, {'name': 'Jack'}, {'name': 'Mason'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    assert 'Sign camp gratuity form' in tasks
    assert any('after-school soccer' in t for t in tasks)
    assert not any('confirmation' in t.lower() for t in tasks)


def test_conservation_skips_photo_and_donation_catalog():
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': "View Millie's 14 new Mohawk Day Camp photos",
             'deadline': '2026-08-15', 'child_name': 'Millie'},
            {'task': 'Consider donating to Experience Camps',
             'deadline': None, 'child_name': 'Family'},
            {'task': 'Submit Millie SMNS paperwork',
             'deadline': '2026-08-15', 'child_name': 'Millie'},
        ],
        open_events=[],
        as_of='2026-08-14',
    )
    tasks = [a['task'] for a in out['action_items']]
    assert 'Submit Millie SMNS paperwork' in tasks
    assert not any('photos' in t.lower() for t in tasks)
    assert not any('donat' in t.lower() for t in tasks)


def test_conservation_keeps_yearbook_photos_drops_camp_album():
    """Eloise 2026-08-23: yearbook photo submit is school homework.
    Camp tagged-photo portals stay leftover."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Submit back-to-school photos to the Walnut Acres '
                     'yearbook',
             'deadline': None, 'child_name': 'Eloise'},
            {'task': "View Millie's 14 new Mohawk Day Camp photos",
             'deadline': None, 'child_name': 'Millie'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Eloise'}, {'name': 'Millie'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('yearbook' in t.lower() for t in tasks)
    assert 'mohawk' not in joined
    assert 'day camp photos' not in joined


def test_conservation_drops_voly_and_post_camp_keeps_school_sports():
    """Amy leftover VOLY volunteer registration and Jen's post-camp
    extra week drop. Jack's empty-pill NYO basketball stays."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Register with VOLY for annual Hill Elementary '
                     'volunteer registration',
             'deadline': None, 'child_name': 'Ayden'},
            {'task': 'Register for Amazing Athletes & Super Soccer Stars '
                     'Post-Camp Week at Mohawk',
             'deadline': None, 'child_name': 'Ari'},
            {'task': 'Sign up to volunteer at the Walnut Acres Ice Cream '
                     'Social',
             'deadline': None, 'child_name': 'Eloise'},
            {'task': "Register for NYO Fall 3x3 Basketball at Holy "
                     "Innocents'",
             'deadline': None, 'child_name': ''},
            {'task': 'Respond to Whitlow PTO volunteer interest inquiry',
             'deadline': None, 'child_name': 'Quinn'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Ayden'}, {'name': 'Ari'}, {'name': 'Eloise'},
                  {'name': 'Jack'}, {'name': 'Quinn'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('nyo' in t.lower() and 'basketball' in t.lower()
               for t in tasks)
    assert any('pto' in t.lower() and 'respond' in t.lower() for t in tasks)
    assert 'voly' not in joined
    assert 'post-camp' not in joined
    assert 'ice cream social' not in joined


def test_conservation_keeps_gymnastics_homework_bag_and_overdue_bill():
    """Jen's fall gymnastics signup, Eloise's homework-bag note, and
    Anchor's past-due medical bill are still-true. Post-camp extra
    week and camp photo albums still drop."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Register for NYC Elite fall gymnastics classes '
                     '(September–June season)',
             'deadline': None, 'child_name': 'Family'},
            {'task': 'Register for Amazing Athletes & Super Soccer Stars '
                     'Post-Camp Week at Mohawk',
             'deadline': None, 'child_name': 'Ari'},
            {'task': 'Review homework bag instructions from Mia Carella: '
                     'page 1 in yellow homework book, trick word sentences',
             'deadline': None, 'child_name': 'Eloise'},
            {'task': 'Review past-due medical bill from Pediatric Emergency '
                     'Medical Group and resolve insurance issue',
             'deadline': None, 'child_name': 'Anchor'},
            {'task': 'Update Jason at Medi-Share with specific dates and '
                     'bill numbers for flagged bills',
             'deadline': None, 'child_name': 'Anchor'},
            {'task': 'Check Mohawk CampSite photo platform for tagged photos',
             'deadline': None, 'child_name': 'Ari'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Ari'}, {'name': 'Eloise'}, {'name': 'Anchor'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('gymnastics' in t.lower() for t in tasks)
    assert any('homework bag' in t.lower() for t in tasks)
    assert any('past-due' in t.lower() or 'past due' in t.lower()
               for t in tasks)
    assert any('medi-share' in t.lower() or 'bill number' in t.lower()
               for t in tasks)
    assert 'post-camp' not in joined
    assert 'campsite' not in joined
    assert 'tagged photos' not in joined


def test_conservation_drops_spots_fill_soccer_keeps_emergency_contact():
    """Allison leftover rec-soccer 'before spots fill' drops. Marisa's
    school emergency-contact update stays. Dance member-portal confirm
    is leftover login, not homework."""
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Register for UFA Fall Recreational Soccer at '
                     'unitedfa.org/rec-forsyth before spots fill',
             'deadline': None, 'child_name': 'Unknown'},
            {'task': 'Update any changed phone numbers, email addresses, '
                     'or emergency contacts with Riverside Elementary',
             'deadline': None, 'child_name': 'Jasper Rose'},
            {'task': 'Log in to Shirley McPhail School of Dance member '
                     'portal and confirm contact information is current',
             'deadline': None, 'child_name': 'Beckett'},
            {'task': "Register for NYO Fall 3x3 Basketball at Holy "
                     "Innocents'",
             'deadline': None, 'child_name': ''},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Carter'}, {'name': 'Quinn'},
                  {'name': 'Jasper Rose'}, {'name': 'Beckett'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    stored = [(a.get('_store_title') or a.get('task') or '')
              for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('phone numbers' in t.lower() or 'emergency contact' in t.lower()
               for t in stored)
    assert any('basketball' in t.lower() for t in tasks)
    assert 'recreational soccer' not in joined
    assert 'spots fill' not in joined
    assert 'member portal' not in joined


def test_conservation_keeps_named_rec_soccer_drops_spots_fill_and_vote():
    """Lola's named LNYSA rec soccer stays (a few days late). Allison
    leftover UFA spots-fill dump drops. Camp Bow Wow vote on Carter
    still drops."""
    lola = ('Register Lola Phillips for LNYSA Fall 2026 Recreational '
            'Soccer before late fees start (Aug 19)')
    ufa = ('Register for UFA Fall Recreational Soccer at '
           'unitedfa.org/rec-forsyth before spots fill')
    vote = ('Vote daily for Camp Bow Wow Alpharetta in 2026 '
            'Best of Georgia')
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': lola, 'deadline': '2026-08-19',
             'child_name': 'Lola'},
            {'task': ufa, 'deadline': None, 'child_name': 'Unknown'},
            {'task': vote, 'deadline': None, 'child_name': 'Carter'},
        ],
        open_events=[],
        as_of='2026-08-23',
        children=[{'name': 'Lola Phillips'}, {'name': 'Liliana Phillips'},
                  {'name': 'Carter'}],
    )
    tasks = [a['task'] for a in out['action_items']]
    stored = [(a.get('_store_title') or a.get('task') or '')
              for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert any('lola' in t.lower() and 'soccer' in t.lower()
               for t in stored)
    assert 'spots fill' not in joined
    assert 'bow wow' not in joined
    assert 'best of georgia' not in joined
    assert not any('ufa' in t.lower() or 'unitedfa' in t.lower()
                   for t in tasks)


def test_conservation_drops_dated_signup_confirmation_keeps_form_and_rsvp():
    """Dated leftover mail is not homework. A form / named-kid RSVP is."""
    kids = [{'name': 'Kid'}]
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': 'Sign Up Confirmation', 'deadline': '2026-08-25',
             'child_name': 'Family'},
            {'task': 'Sign camp gratuity form', 'deadline': '2026-08-26',
             'child_name': 'Kid'},
            {'task': "RSVP for Kid's playdate", 'deadline': None,
             'child_name': 'Kid'},
        ],
        open_events=[],
        as_of='2026-08-25',
        children=kids,
    )
    tasks = [a['task'] for a in out['action_items']]
    stored = [(a.get('_store_title') or a.get('task') or '')
              for a in out['action_items']]
    blob = ' '.join(stored + tasks).lower()
    assert any('gratuity' in t.lower() for t in stored)
    assert any('rsvp' in t.lower() and 'kid' in t.lower() for t in stored)
    assert 'sign up confirmation' not in blob
    assert 'signup confirmation' not in blob


# ---------------------------------------------------------------- persist / shadow

def test_persist_writes_events_and_actions_and_hides_flags():
    db = _oneshot_db()
    parsed = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack',
             'source_subject': 'Picture Day'},
            {'title': 'U-Haul quote', 'date': None, 'child': 'Unknown',
             'source_subject': 'Move'},
        ],
        'action_items': [
            {'task': 'Sign slip', 'deadline': '2026-08-19', 'child': 'Family',
             'urgency': 'high', 'source_subject': 'Slip'},
        ],
    }
    out = oneshot_digest.persist_parsed(
        db, 'u1', parsed, 'https://dailynest.io',
        hide_flags=[{'title': 'U-Haul quote', 'reason': 'junk'}])
    assert db.add_pending_event.call_count == 2
    assert db.add_action_item.call_count == 1
    db.mark_event_hidden.assert_called_once()
    assert out['events'][0]['title'] == 'Picture day'
    assert all(e['title'] != 'U-Haul quote' for e in out['events'])
    assert out['action_items'][0]['_done_url'].startswith('https://dailynest.io/done/')


def test_run_oneshot_digest_shadow_does_not_persist():
    db = _oneshot_db(email='beckykatzdavis@gmail.com')
    client = _mock_client(CANNED_JSON)
    result = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=False, as_of='2026-08-14')
    assert 'error' not in result
    db.add_pending_event.assert_not_called()
    db.add_action_item.assert_not_called()
    db.mark_event_hidden.assert_not_called()
    titles = [e['title'] for e in result['events']]
    # Stored events are not conserved (P1). The canned brief's own rows stay.
    assert 'Camp last day' not in titles
    assert "Lucie's gymnastics start" not in titles
    assert 'Add-On activity' not in ' '.join(titles)
    assert result.get('_conserved')


def test_run_oneshot_digest_copies_saved_line_when_conserve_skips(monkeypatch):
    """Bugbot: a patched overnight preview is not the letter. The send
    path has to copy the saved line in too, even when conserve no-ops."""
    db = _oneshot_db(email='joshgold@gmail.com')
    db.get_user_children.return_value = [{'name': 'Benji'}]
    db.get_open_action_items.return_value = [{
        'task': "Reply to Erica with preferred start time for Friday "
                "8/21 session",
        'deadline': '2026-08-21',
        'child_name': 'Benji',
        'source_subject': 'Therapy',
    }]
    db.get_week_ahead_events.return_value = []
    empty = json.dumps({
        'summary': '', 'events': [], 'action_items': [], 'coming_up': [],
    })
    client = _mock_client(empty)
    monkeypatch.setattr(
        oneshot_digest, 'conserve_open_items',
        lambda parsed, *a, **k: parsed)
    monkeypatch.setattr(
        oneshot_digest, 'seed_coming_up_from_store',
        lambda parsed, *a, **k: parsed)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=True,
        check=False, as_of='2026-08-21')
    assert 'error' not in out
    tasks = [a.get('task') for a in (out.get('action_items') or [])]
    assert any('Erica' in (t or '') for t in tasks)
    assert out.get('_repaired')
    db.add_action_item.assert_called()


def test_run_oneshot_digest_copies_saved_event_when_seed_skips(monkeypatch):
    db = _oneshot_db(email='heather@example.com')
    db.get_user_children.return_value = [{'name': 'Sam'}]
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = [{
        'title': 'Little Stars Season End',
        'start_time': '2026-08-28',
        'child_name': 'Sam',
        'description': '',
        'location': '',
        'source_subject': 'Camp',
    }]
    empty = json.dumps({
        'summary': '', 'events': [], 'action_items': [], 'coming_up': [],
    })
    client = _mock_client(empty)
    monkeypatch.setattr(
        oneshot_digest, 'conserve_open_items',
        lambda parsed, *a, **k: parsed)
    monkeypatch.setattr(
        oneshot_digest, 'seed_coming_up_from_store',
        lambda parsed, *a, **k: parsed)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=False, as_of='2026-08-21')
    assert 'error' not in out
    titles = [e.get('title') for e in (out.get('coming_up') or [])]
    assert 'Little Stars Season End' in titles
    assert out.get('_repaired')
    db.add_pending_event.assert_not_called()


def test_send_shadow_goes_only_to_founder_and_does_not_persist(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    db = _oneshot_db(email='beckykatzdavis@gmail.com')
    client = _mock_client(CANNED_JSON)
    captured = {}

    def _fake_send(to, subject, html, text_body=None, **kw):
        captured['to'] = to
        captured['subject'] = subject
        captured['html'] = html
        return {'id': 're_test'}

    with patch.object(oneshot_digest, 'render_oneshot_html',
                      return_value=('<html>brief</html>', 'brief',
                                    "Jack's picture day.")), \
         patch('email_service.send_email', _fake_send):
        result = oneshot_digest.send_shadow_digest(
            db, 'u1', 'beckykatzdavis@gmail.com',
            client=client, emails=EMAILS)

    assert 'error' not in result
    assert captured['to'] == 'alixgrosbard@gmail.com'
    assert captured['subject'].startswith('[2.0 shadow — beckykatzdavis ·')
    assert '2.0 shadow of beckykatzdavis@gmail.com' in captured['html']
    db.add_pending_event.assert_not_called()
    db.add_action_item.assert_not_called()
    saved = list(tmp_path.joinpath('oneshot_shadows').glob('*.html'))
    assert len(saved) == 1
    assert 'beckykatzdavis' in saved[0].name
    assert captured['html'] in saved[0].read_text(encoding='utf-8')


def test_send_shadow_blocks_raw_gmail_source_before_provider_call(
        tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('SECRET_KEY', 'contract-test-secret')
    db = _oneshot_db(email='beckykatzdavis@gmail.com')
    client = _mock_client(CANNED_JSON)
    provider_calls = []

    def _fake_send(*args, **kwargs):
        provider_calls.append((args, kwargs))
        return {'id': 'unexpected'}

    invalid_html = (
        '<a href="https://mail.google.com/mail/u/0/#all/'
        'abcdef0123456789">See email</a>')
    with patch.object(oneshot_digest, 'render_oneshot_html',
                      return_value=(invalid_html, 'brief', 'Subject')), \
         patch('email_service.send_email', _fake_send):
        result = oneshot_digest.send_shadow_digest(
            db, 'u1', 'beckykatzdavis@gmail.com',
            client=client, emails=EMAILS)

    assert not provider_calls
    assert 'raw_gmail_destination' in result['error']


def test_send_shadow_delivers_valid_canonical_source_unchanged(
        tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('SECRET_KEY', 'contract-test-secret')
    db = _oneshot_db(email='beckykatzdavis@gmail.com')
    client = _mock_client(CANNED_JSON)
    captured = {}
    from digest_sender import signed_email_url
    message_id = 'abcdef0123456789abcdef0123456789'
    canonical = signed_email_url('https://dailynest.io', 'u1', message_id)
    valid_html = f'<a href="{canonical}">See email</a>'

    def _fake_send(to, subject, html, text_body=None, **kw):
        captured.update(to=to, subject=subject, html=html, text_body=text_body)
        return {'id': 're_test'}

    with patch.object(oneshot_digest, 'render_oneshot_html',
                      return_value=(valid_html, 'brief', 'Subject')), \
         patch('email_service.send_email', _fake_send):
        result = oneshot_digest.send_shadow_digest(
            db, 'u1', 'beckykatzdavis@gmail.com',
            client=client, emails=EMAILS)

    assert 'error' not in result
    assert captured['to'] == 'alixgrosbard@gmail.com'
    assert captured['html'].endswith(valid_html)
    assert captured['html'].startswith('<div style=')


def test_send_shadow_real_renderer_emits_owned_canonical_source(
        tmp_path, monkeypatch):
    """The send boundary validates the URL produced by the live renderer."""
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('SECRET_KEY', 'contract-test-secret')
    from datetime import date, timedelta
    from database import Database
    from html import unescape
    from urllib.parse import parse_qs, urlsplit

    shadow_email = 'shadow-source-fixture@example.com'
    event_date = (date.today() + timedelta(days=3)).isoformat()
    db = Database(db_path=str(tmp_path / 'dailynest.db'))
    user_id = db.create_user(shadow_email, 'g-shadow-real',
                             'Becky')
    source_id = 'abcdef0123456789abcdef0123456789'
    event_id = 'event-shadow-real'
    db.add_pending_event(
        event_id,
        title='School picture day',
        description='Wear uniforms.',
        start_time=event_date,
        user_id=user_id,
        child_name='Family',
        source_email_id=source_id,
        source_subject='Picture Day',
        source_mailbox_user_id=user_id,
    )
    parsed = {
        '_one_brain_two_layer': True,
        '_email_count': 1,
        'summary': 'School picture day is coming up.',
        'events': [{
            'event_id': event_id,
            'title': 'School picture day',
            'date': event_date,
            'time': '',
            'child': 'Family',
            'description': 'Wear uniforms.',
            'location': '',
            'source_subject': 'Picture Day',
            'source_email_id': source_id,
            'source_mailbox_user_id': user_id,
        }],
        'action_items': [],
        'coming_up': [],
        'schedule_changes': [],
        'items_to_bring': [],
    }
    before = db.get_pending_event(event_id)
    captured = {}

    def _fake_send(to, subject, html, text_body=None, **kw):
        captured.update(to=to, subject=subject, html=html,
                        text_body=text_body)
        return {'id': 're_real_renderer'}

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *args, **kwargs: dict(parsed))
    with patch('email_service.send_email', _fake_send):
        result = oneshot_digest.send_shadow_digest(
            db, user_id, shadow_email, emails=[])

    assert 'error' not in result
    assert captured['to'] == 'alixgrosbard@gmail.com'
    assert 'mail.google.com' not in captured['html']
    assert 'See email' in captured['html']
    import re
    match = re.search(r'<a href="([^"]+)"[^>]*>See email</a>',
                      captured['html'])
    assert match
    href = unescape(match.group(1))
    assert urlsplit(href).path == f'/email/{source_id}'
    query = parse_qs(urlsplit(href).query)
    assert query['u'] == [user_id]
    assert query['t'] and len(query['t'][0]) == 32
    assert db.get_pending_event(event_id) == before


def test_resolve_oneshot_model_allowlist():
    assert oneshot_digest.resolve_oneshot_model('') is None
    assert oneshot_digest.resolve_oneshot_model(None) is None
    assert oneshot_digest.resolve_oneshot_model('claude-sonnet-5') == (
        'claude-sonnet-5')
    assert oneshot_digest.resolve_oneshot_model('sonnet-5') == (
        'claude-sonnet-5')
    assert oneshot_digest.resolve_oneshot_model('claude-sonnet-4-6') == (
        'claude-sonnet-4-6')
    with pytest.raises(ValueError):
        oneshot_digest.resolve_oneshot_model('claude-opus-9000')
    with pytest.raises(ValueError):
        oneshot_digest.resolve_oneshot_model('gpt-4')


def test_sonnet_5_omits_temperature_46_keeps_it():
    assert oneshot_digest._model_rejects_temperature('claude-sonnet-5')
    assert oneshot_digest._model_rejects_temperature('claude-sonnet-5-20260630')
    assert not oneshot_digest._model_rejects_temperature('claude-sonnet-4-6')
    s5 = oneshot_digest._oneshot_create_kwargs('claude-sonnet-5', 'hi')
    assert 'temperature' not in s5
    assert s5['max_tokens'] == 16000
    s5_check = oneshot_digest._oneshot_create_kwargs(
        'claude-sonnet-5', 'hi', max_tokens=1024)
    assert s5_check['max_tokens'] == 4096
    s46 = oneshot_digest._oneshot_create_kwargs('claude-sonnet-4-6', 'hi')
    assert s46['temperature'] == 0
    assert s46['max_tokens'] == oneshot_digest.MAX_OUTPUT_TOKENS


def test_messages_create_retries_without_temperature():
    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            if 'temperature' in kw:
                raise TypeError(
                    "Messages.create() got an unexpected keyword "
                    "argument 'temperature'")
            return 'ok'

    client = _Client()
    out = oneshot_digest._messages_create(
        client, model='claude-sonnet-4-6', temperature=0, max_tokens=8)
    assert out == 'ok'
    assert len(client.calls) == 2
    assert 'temperature' not in client.calls[1]


def test_messages_create_retries_once_on_cloudflare_blip(monkeypatch):
    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            if len(self.calls) == 1:
                raise Exception(
                    "Error code: 520 - {'error_code': 520, 'zone': "
                    "'api.x.ai', 'retryable': True, 'retry_after': 60, "
                    "'unknown_origin_error': True, 'cloudflare': True}")
            return 'ok'

    waits = []
    monkeypatch.setattr(
        oneshot_digest.time, 'sleep', lambda s: waits.append(s))
    client = _Client()
    out = oneshot_digest._messages_create(
        client, model='grok-4.6', max_tokens=8)
    assert out == 'ok'
    assert len(client.calls) == 2
    assert waits == [60]


def test_messages_create_does_not_retry_schema_error(monkeypatch):
    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = self

        def create(self, **kw):
            self.calls.append(kw)
            raise Exception('Invalid response schema: required field is missing')

    waits = []
    monkeypatch.setattr(
        oneshot_digest.time, 'sleep', lambda s: waits.append(s))
    client = _Client()
    with pytest.raises(Exception):
        oneshot_digest._messages_create(
            client, model='grok-4.6', max_tokens=8)
    assert len(client.calls) == 1
    assert waits == []


def test_response_text_skips_thinking_block():
    thinking = MagicMock(spec=['type'])
    thinking.type = 'thinking'
    text_block = MagicMock()
    text_block.type = 'text'
    text_block.text = '{"summary": "ok"}'
    resp = MagicMock()
    resp.content = [thinking, text_block]
    assert oneshot_digest._response_text(resp) == '{"summary": "ok"}'
    old = MagicMock()
    old.text = '{"summary": "legacy"}'
    old.type = 'text'
    legacy = MagicMock()
    legacy.content = [old]
    assert oneshot_digest._response_text(legacy) == '{"summary": "legacy"}'


def test_send_shadow_labels_sonnet_5(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    db = _oneshot_db(email='jpkafenbaum@gmail.com')
    client = _mock_client(CANNED_JSON)
    captured = {}

    def _fake_send(to, subject, html, text_body=None, **kw):
        captured['to'] = to
        captured['subject'] = subject
        captured['html'] = html
        return {'id': 're_test'}

    with patch.object(oneshot_digest, 'render_oneshot_html',
                      return_value=('<html>brief</html>', 'brief',
                                    "First day of school.")), \
         patch('email_service.send_email', _fake_send):
        result = oneshot_digest.send_shadow_digest(
            db, 'u1', 'jpkafenbaum@gmail.com',
            client=client, emails=EMAILS, model='claude-sonnet-5')

    assert 'error' not in result
    assert captured['to'] == 'alixgrosbard@gmail.com'
    assert captured['subject'].startswith(
        '[2.0 shadow — jpkafenbaum · sonnet-5]')
    assert 'Model: sonnet-5' in captured['html']
    create_kw = client.messages.create.call_args.kwargs
    assert create_kw['model'] == 'claude-sonnet-5'
    assert 'temperature' not in create_kw
    db.add_pending_event.assert_not_called()
    db.add_action_item.assert_not_called()


def test_shadow_artifact_rejects_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    oneshot_digest.save_shadow_artifact(
        'beckykatzdavis@gmail.com', '[2.0 shadow — beckykatzdavis] Hi',
        '<html>ok</html>')
    listed = oneshot_digest.list_shadow_artifacts()
    assert len(listed) == 1
    assert listed[0]['source'] == 'beckykatzdavis@gmail.com'
    good = listed[0]['name']
    assert oneshot_digest.read_shadow_artifact(good).endswith('<html>ok</html>')
    assert oneshot_digest.read_shadow_artifact('../etc/passwd') is None
    assert oneshot_digest.read_shadow_artifact('/etc/passwd') is None
    assert oneshot_digest.read_shadow_artifact('not-a-real.html') is None
    evil = tmp_path / 'oneshot_shadows' / 'evil.html'
    evil.write_text('nope')
    assert oneshot_digest.read_shadow_artifact('evil.html') is None




def test_in_shadow_allowlist_ignores_flag(monkeypatch):
    monkeypatch.delenv('ONESHOT_SHADOW_ENABLED', raising=False)
    assert oneshot_digest.in_shadow_allowlist('beckykatzdavis@gmail.com')
    assert oneshot_digest.in_shadow_allowlist('alixgrosbard@gmail.com')
    assert oneshot_digest.in_shadow_allowlist('andrea.mana2@gmail.com')
    assert oneshot_digest.in_shadow_allowlist('bettyojones@gmail.com')
    assert oneshot_digest.in_shadow_allowlist('meg.murphy07@gmail.com')
    assert oneshot_digest.in_shadow_allowlist('francesmfontaine@gmail.com')
    assert not oneshot_digest.in_shadow_allowlist('stranger@example.com')


def test_admin_shadow_routes_exist():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py')).read()
    assert "@app.route('/admin/oneshot-shadows')" in src
    assert "@app.route('/admin/oneshot-shadows/view')" in src
    assert "@app.route('/admin/oneshot-shadows/run')" in src
    assert 'want_memory' in src
    assert 'want_bg' in src
    assert 'spawn_preview' in src
    oneshot_src = open(os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), 'oneshot_digest.py')).read()
    assert 'def spawn_preview(' in oneshot_src
    main_src = open(os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), 'main.py')).read()
    live = main_src[main_src.index('def run_digest_for_user'):]
    live = live[:live.index('def run_digest_for_household')]
    assert 'run_new_user_dual_trial' not in live
    assert 'sender._oneshot_path = True' in main_src
    assert 'stamp_live_format(sender)' in main_src
    assert 'user_on_live_path' not in live
    assert "@app.route('/admin/oneshot-cutover')" not in src
    oneshot_src = open(os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), 'oneshot_digest.py')).read()
    assert 'stamp_live_format(sender)' in oneshot_src


def test_attach_source_from_store_stamps_gmail_id():
    parsed = {
        'events': [{
            'title': 'ECFS Pre-K Orientation',
            'date': '2026-09-09',
            'gmail_id': '',
            'source_subject': '',
        }],
        'action_items': [{
            'task': 'Sign camp gratuity form',
            'deadline': '2026-08-18',
            'gmail_id': '',
        }],
    }
    events = [{
        'title': 'ECFS: Pre-K Orientation for Parents',
        'start_time': '2026-09-09',
        'source_email_id': 'msg-orient',
        'source_subject': 'Welcome to Pre-K',
    }]
    actions = [{
        'task': 'Sign the camp gratuity form',
        'deadline': '2026-08-18',
        'source_email_id': 'msg-grat',
        'source_subject': 'Gratuity',
    }]
    out = oneshot_digest.attach_source_from_store(parsed, events, actions)
    assert out['events'][0]['gmail_id'] == 'msg-orient'
    assert out['events'][0]['source_subject'] == 'Welcome to Pre-K'
    assert out['action_items'][0]['gmail_id'] == 'msg-grat'


def test_engine_fail_closed_on_brief_error():
    db = _oneshot_db()
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError('spend cap')
    result = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=EMAILS, persist=True)
    assert 'error' in result
    db.add_pending_event.assert_not_called()
    db.add_action_item.assert_not_called()


def test_run_oneshot_digest_reuses_graded_parsed_without_a_second_model_call():
    db = _oneshot_db()
    client = MagicMock()
    graded = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack',
             'gmail_id': 'm1'},
        ],
        'action_items': [
            {'task': 'RSVP to picture day', 'deadline': '2026-08-20',
             'child': 'Jack', 'gmail_id': 'm1'},
        ],
        '_check_flags': [],
        '_email_count': 3,
    }
    result = oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=True, parsed=graded, client=client,
        check=True, first_double_check=True, as_of='2026-08-14')
    assert 'error' not in result
    client.messages.create.assert_not_called()
    db.add_pending_event.assert_called()
    db.add_action_item.assert_called()
    titles = [e['title'] for e in result['events']]
    assert 'Picture day' in titles
    tasks = [a['task'] for a in result['action_items']]
    assert 'RSVP to picture day' in tasks


def test_shorten_oneshot_line_cuts_run_on_at_a_break():
    long_title = (
        'Complete student enrollment form via parent portal '
        '(add student details, select classes, confirm bus, '
        'and upload the physical)')
    short = oneshot_digest._shorten_oneshot_line(long_title, 90)
    assert len(short) <= 90
    assert 'Complete student enrollment form via parent portal' in short
    assert 'upload the physical' not in short
    assert short.count('(') == short.count(')')


def test_clean_oneshot_title_drops_unclosed_form_aside():
    """Jordan 2026-08-25: swim form and portal form kept a cut-off
    parenthetical. The form name stays. Do not invent the missing fields."""
    assert oneshot_digest._clean_oneshot_title(
        'Complete and submit the swim lesson registration form '
        '(family info, emergency contact'
    ) == 'Complete and submit the swim lesson registration form'
    assert oneshot_digest._clean_oneshot_title(
        'Complete student enrollment form via parent portal '
        '(add student details, select classes'
    ) == 'Complete student enrollment form via parent portal'
    assert oneshot_digest._clean_oneshot_title(
        'Enroll Lyla for Summer 2027 at Camp Walden (half session)'
    ) == 'Enroll Lyla for Summer 2027 at Camp Walden (half session)'


def test_clean_oneshot_title_drops_dangling_by_and_colon():
    """Allison 2026-08-25: Hunter application ended on 'by'; Plaza
    reply ended on 'with:'."""
    assert oneshot_digest._clean_oneshot_title(
        'Submit Hunter College Elementary School kindergarten application '
        'via Ravenna portal by'
    ) == (
        'Submit Hunter College Elementary School kindergarten application '
        'via Ravenna portal'
    )
    assert oneshot_digest._clean_oneshot_title(
        'Reply to Hellen Muturi at The Plaza with:'
    ) == 'Reply to Hellen Muturi at The Plaza'


def test_clean_oneshot_title_strips_leaked_mail_button_html():
    """Lauren 2026-08-25: a chopped RSVP button leaked CSS into the
    headline. The RSVP stays. Do not invent the picnic name."""
    assert oneshot_digest._clean_oneshot_title(
        '8px; font-family: arial, helvetica, sans-serif;">RSVP HERE'
        '</span></span>'
    ) == 'RSVP HERE'
    assert oneshot_digest._clean_oneshot_title(
        'Welcome Picnic 8px; font-family: arial, helvetica, sans-serif;">'
        'RSVP HERE</span>'
    ) == 'Welcome Picnic RSVP HERE'
    assert oneshot_digest._clean_oneshot_title(
        'Complete the getting-to-know-your-child survey sent home in '
        "Isabelle's backpack after"
    ) == (
        'Complete the getting-to-know-your-child survey sent home in '
        "Isabelle's backpack"
    )
    assert oneshot_digest._clean_oneshot_title(
        'Wildwood Back-to-School Night'
    ) == 'Wildwood Back-to-School Night'


def test_shorten_oneshot_line_drops_a_dangling_and_under_the_limit():
    title = 'Register Della for Manhasset Booster Club camp today and'
    assert oneshot_digest._shorten_oneshot_line(title) == (
        'Register Della for Manhasset Booster Club camp today')
    assert oneshot_digest._shorten_oneshot_line(
        'Hide and seek at the park') == 'Hide and seek at the park'


def test_clean_oneshot_title_drops_a_cut_off_ellipsis():
    assert oneshot_digest._clean_oneshot_title(
        'Register for Drop-In Lessons and confirm the buy-3-get-1-free '
        'discount is applied, call 212.253.9650 or email...'
    ) == (
        'Register for Drop-In Lessons and confirm the buy-3-get-1-free '
        'discount is applied, call 212.253.9650'
    )
    assert oneshot_digest._clean_oneshot_title(
        'Enroll Lyla for Summer 2027 at Camp Walden (half session) as '
        'soon as possible to guarantee her spot, funds...'
    ) == (
        'Enroll Lyla for Summer 2027 at Camp Walden (half session) as '
        'soon as possible to guarantee her spot'
    )
    assert oneshot_digest._shorten_oneshot_line(
        'Complete camper medical forms before first day...'
    ) == 'Complete camper medical forms before first day'


def test_shorten_oneshot_line_drops_a_dangling_to():
    title = (
        'Schedule back-to-school physicals and submit any required '
        'school or sports forms to Elliston Pediatrics tomorrow morning')
    short = oneshot_digest._shorten_oneshot_line(title, 90)
    assert len(short) <= 90
    assert not short.lower().endswith((' to', ' for', ' with'))
    assert 'Elliston' not in short or len(short) < 90


def test_cap_undated_todos_keeps_dated_on_the_calendar():
    parsed = {
        'action_items': (
            [{'task': 'Reply to Shana about a playdate',
              'deadline': '2026-08-21'}]
            + [{'task': f'Watch item {i}', 'deadline': None}
               for i in range(8)]
        ),
    }
    out = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Reply to Shana about a playdate' in tasks
    undated = [a for a in out['action_items'] if not a.get('deadline')]
    assert len(undated) == 5


def test_optional_if_interested_is_not_a_todo():
    parsed = {
        'action_items': [
            {'task': 'If interested, register Jack for ECFS Chess Club',
             'deadline': None},
            {'task': 'Watch for Ramapo early enrollment', 'deadline': None},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Watch for Ramapo early enrollment' in tasks
    assert not any('if interested' in t.lower() for t in tasks)


def test_cap_action_items_never_drops_conserved_homework():
    """Josh 2026-08-21 retry: conserved Friday therapy to-dos must not
    lose to a pile of model undated rows."""
    parsed = {
        'action_items': [
            {'task': f'Model task {i}', 'parent_actionable': 1}
            for i in range(8)
        ] + [
            {'task': "Reply to Erica with preferred start time for Friday",
             'deadline': '2026-08-21', '_conserved': True},
            {'task': 'Conserved undated leftover', '_conserved': True},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed, cap=5)
    tasks = [a['task'] for a in out['action_items']]
    assert "Reply to Erica with preferred start time for Friday" in tasks
    assert 'Conserved undated leftover' in tasks
    model = [t for t in tasks if t.startswith('Model task')]
    assert len(model) == 5


def test_short_model_line_does_not_block_specific_stored_homework():
    """Josh 2026-08-21: 2.0 wrote 'Reply to Erica', skipped the saved
    Friday start-time to-do, then hid the short line. The saved wording
    has to ride."""
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Reply to Erica',
            'deadline': '2026-08-21',
            'child': 'Benji',
        }],
    }
    out = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[{
            'task': (
                "Reply to Erica with preferred start time for Friday "
                "8/21 session (she's available 10:30AM–1:15PM as start times)"
            ),
            'deadline': '2026-08-21',
            'child_name': 'Benji',
        }],
        open_events=[],
        as_of='2026-08-21',
    )
    tasks = [a['task'] for a in out['action_items']]
    assert any('preferred start time' in t for t in tasks)


def test_hidden_model_event_does_not_block_coming_up_seed():
    """Allison 2026-08-21: a short therapy line was hidden, so Coming Up
    never got the saved Thursday sessions."""
    parsed = {
        'events': [{
            'title': "Daniel's therapy with Karinna",
            'date': '2026-09-03',
            'child': 'Daniel',
            '_check_hidden': 'stale',
        }],
        'coming_up': [],
        'action_items': [],
    }
    out = oneshot_digest.seed_coming_up_from_store(
        parsed,
        open_events=[{
            'title': (
                "Daniel's therapy sessions with Karinna – "
                "Thursdays at 2:45 PM (fall)"
            ),
            'start_time': '2026-09-03',
            'child_name': 'Daniel',
        }],
        children=[{'name': 'Daniel'}],
        as_of='2026-08-21',
    )
    titles = [e['title'] for e in out['coming_up']]
    assert any('Thursdays' in t for t in titles)


def test_title_flagged_cover_does_not_block_saved_homework():
    """Josh retry 2026-08-21: 2.0 wrote the saved line, the check hid it
    by title (no _check_hidden stamp), conserve skipped, preview strip
    dropped it. Flags have to un-cover so the saved wording rides."""
    long_task = (
        "Reply to Erica with preferred start time for Friday "
        "8/21 session (she's available 10:30AM–1:15PM as start times)"
    )
    parsed = {
        'events': [],
        'action_items': [{
            'task': long_task,
            'deadline': '2026-08-21',
            'child': 'Benji',
        }],
    }
    flags = [{'action': 'hide', 'title': long_task, 'kind': 'action'}]
    out = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[{
            'task': long_task,
            'deadline': '2026-08-21',
            'child_name': 'Benji',
        }],
        open_events=[],
        as_of='2026-08-21',
        flags=flags,
    )
    kept = [a for a in out['action_items']
            if a.get('_conserved') and 'preferred start time' in a['task']]
    assert kept
    assert oneshot_digest._row_is_hidden(kept[0], 'action', flags) is False


def test_title_flagged_cover_does_not_block_coming_up_seed():
    """Grace 2026-08-21: a covering Coming Up / event line hid by title
    must not block seeding the saved summer-camp end date."""
    title = 'Summer Camps run through September 4'
    parsed = {
        'events': [{
            'title': title,
            'date': '2026-09-04',
            'child': 'Riley',
        }],
        'coming_up': [],
        'action_items': [],
    }
    flags = [{'action': 'hide', 'title': title, 'kind': 'event'}]
    out = oneshot_digest.seed_coming_up_from_store(
        parsed,
        open_events=[{
            'title': title,
            'start_time': '2026-09-04',
            'child_name': 'Riley',
        }],
        children=[{'name': 'Riley'}],
        as_of='2026-08-21',
        flags=flags,
    )
    titles = [e['title'] for e in out['coming_up']]
    assert title in titles
    seeded = [e for e in out['coming_up'] if e['title'] == title][0]
    assert seeded.get('_from_store') is True


def test_check_cannot_hide_conserved_homework():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Reply to Erica about Friday',
            'deadline': '2026-08-21',
            'child': 'Benji',
            '_conserved': True,
        }],
    }
    oneshot_digest.apply_check_actions(parsed, [{
        'action': 'hide', 'kind': 'action', 'idx': 0,
        'title': 'Reply to Erica about Friday',
    }])
    row = parsed['action_items'][0]
    assert not row.get('_check_hidden')
    assert oneshot_digest._row_is_hidden(
        row, 'action',
        [{'action': 'hide', 'title': 'Reply to Erica about Friday'}]
    ) is False


def test_preview_strip_then_conserve_keeps_josh_homework():
    """Wave grades persist=False. Covering line is hidden and stripped;
    the saved wording has to come back or the grader calls a miss."""
    long_task = (
        "Reply to Erica with preferred start time for Friday "
        "8/21 session (she's available 10:30AM–1:15PM as start times)"
    )
    parsed = {
        'events': [],
        'action_items': [{
            'task': long_task,
            'deadline': '2026-08-21',
            'child': 'Benji',
        }],
        'coming_up': [],
    }
    flags = [{'action': 'hide', 'title': long_task, 'kind': 'action'}]
    parsed['action_items'] = [
        a for a in parsed['action_items']
        if not oneshot_digest._row_is_hidden(a, 'action', flags)]
    parsed = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[{
            'task': long_task,
            'deadline': '2026-08-21',
            'child_name': 'Benji',
        }],
        open_events=[],
        as_of='2026-08-21',
        flags=flags,
    )
    parsed = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in parsed['action_items']]
    assert any('preferred start time' in t for t in tasks)


def test_seed_family_pill_when_title_names_kid():
    """Neha 2026-08-21: Enroll Lyla sat on Family and never made Coming Up."""
    title = (
        'Enroll Lyla for Summer 2027 at Camp Walden (half session) '
        'as soon as possible to guarantee her spot'
    )
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': title,
            'start_time': '2026-09-01',
            'child_name': 'Family',
        }],
        children=[{'name': 'Lyla'}, {'name': 'Bodie'}],
        as_of='2026-08-21',
    )
    assert title in [e['title'] for e in out['coming_up']]


def test_family_pill_does_not_seed_common_word_name():
    """A kid named Grace must not pull 'grace period' onto Coming Up."""
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': 'Payment grace period ends September 4',
            'start_time': '2026-09-04',
            'child_name': 'Family',
        }],
        children=[{'name': 'Grace'}, {'name': 'Will'}],
        as_of='2026-08-21',
    )
    assert out['coming_up'] == []


def test_family_pill_seeds_possessive_common_word_name():
    out = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'title': "Grace's dental checkup",
            'start_time': '2026-08-24',
            'child_name': 'Family',
        }],
        children=[{'name': 'Grace'}],
        as_of='2026-08-21',
    )
    assert "Grace's dental checkup" in [e['title'] for e in out['coming_up']]


def test_second_conserve_does_not_duplicate_shortened_undated():
    """Preview re-conserve used to paste a twin because the first pass
    stored a shortened line and the second compared the full wording."""
    long_task = (
        "Once Benji's back-to-school schedule is known, coordinate a "
        "recurring therapy timeslot with Erica and send the intake packet"
    )
    assert len(long_task) > oneshot_digest.ONESHOT_TITLE_CHARS
    open_actions = [{
        'task': long_task,
        'deadline': None,
        'child_name': 'Benji',
    }]
    parsed = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=open_actions, open_events=[], as_of='2026-08-21')
    n1 = len(parsed['action_items'])
    assert n1 == 1
    parsed = oneshot_digest.conserve_open_items(
        parsed, open_actions=open_actions, open_events=[], as_of='2026-08-21')
    assert len(parsed['action_items']) == n1


def test_shared_shorten_prefix_does_not_drop_second_homework():
    """Two long saved to-dos can cut at the same comma. The stamp is
    the original wording, so the second one still rides."""
    prefix = 'Please reply to Erica this Friday morning'
    a = (prefix + ", then upload Benji's immunization card from "
         "Tuesday's visit at the pediatrician office downtown")
    b = (prefix + ", then confirm the bus waiver with the front office "
         "and send a signed copy home today")
    assert oneshot_digest._shorten_oneshot_line(a) == prefix
    assert oneshot_digest._shorten_oneshot_line(b) == prefix
    parsed = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[
            {'task': a, 'deadline': None, 'child_name': 'Benji'},
            {'task': b, 'deadline': None, 'child_name': 'Benji'},
        ],
        open_events=[], as_of='2026-08-21')
    stamps = {row.get('_store_title') for row in parsed['action_items']}
    assert a in stamps and b in stamps
    parsed = oneshot_digest.conserve_open_items(
        parsed,
        open_actions=[
            {'task': a, 'deadline': None, 'child_name': 'Benji'},
            {'task': b, 'deadline': None, 'child_name': 'Benji'},
        ],
        open_events=[], as_of='2026-08-21')
    stamps = {row.get('_store_title') for row in parsed['action_items']}
    assert a in stamps and b in stamps
    assert len(parsed['action_items']) == 2


def test_second_conserve_does_not_duplicate_enrolled_event():
    title = (
        "Mason's after-school multi-sport program at the gym every "
        "Tuesday through Friday with pickup at the side door"
    )
    assert len(title) > oneshot_digest.ONESHOT_TITLE_CHARS
    open_events = [{
        'title': title,
        'start_time': '2026-09-14',
        'child_name': 'Mason',
    }]
    children = [{'name': 'Mason'}]
    parsed = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[], open_events=open_events, as_of='2026-08-21',
        children=children)
    n1 = len(parsed['events'])
    assert n1 == 1
    parsed = oneshot_digest.conserve_open_items(
        parsed, open_actions=[], open_events=open_events, as_of='2026-08-21',
        children=children)
    assert len(parsed['events']) == n1


def test_undate_skips_store_floor():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Reply to Erica about Friday',
            'deadline': '2026-08-21',
            'child': 'Benji',
            '_conserved': True,
        }],
    }
    oneshot_digest.apply_check_actions(parsed, [{
        'action': 'undate', 'kind': 'action', 'idx': 0,
        'title': 'Reply to Erica about Friday',
    }])
    assert parsed['action_items'][0].get('deadline') == '2026-08-21'
