"""Display-only event context keeps linked parent tasks actionable."""
import os
import sys
from copy import deepcopy
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import event_context
import oneshot_digest as od
import digest_sender
from digest_sender import DigestSender


def _event(title, date='2026-10-10', child='Mara', **extra):
    row = {'title': title, 'date': date, 'child': child,
           'description': '', 'event_id': extra.pop('event_id', '')}
    row.update(extra)
    return row


def _action(task, deadline='2026-10-08', child='Mara', **extra):
    row = {'task': task, 'deadline': deadline, 'child': child,
           'description': '', 'item_id': extra.pop('item_id', 'A1')}
    row.update(extra)
    return row


def _visible(row):
    return not row.get('_check_hidden') and not row.get('_parent_done')


def test_explicit_title_date_relation_nests_task_without_mutating_inputs():
    events = [_event('Science Museum field trip', event_id='E1')]
    actions = [_action('Return permission slip', related_event_title='Science Museum field trip',
                       related_event_date='2026-10-10', _done_url='/done/A1')]
    original = deepcopy((events, actions))
    grouped_events, top_actions = event_context.build_context_rows(
        events, actions, _visible)
    assert events == original[0] and actions == original[1]
    assert top_actions == []
    assert grouped_events[0]['_context_promoted'] is True
    assert grouped_events[0]['_context_actions'][0]['task'] == 'Return permission slip'
    assert grouped_events[0]['_context_actions'][0]['deadline'] == '2026-10-08'


def test_unique_trusted_id_and_event_alias_are_safe_relations():
    by_id = event_context.build_context_rows(
        [_event('Field trip', event_id='E1')],
        [_action('Pay fee', related_event_id='E1')], _visible)
    assert len(by_id[0][0]['_context_actions']) == 1

    by_alias = event_context.build_context_rows(
        [_event('Team Harbor vs Falcons', _context_event_titles=['Team Harbor: game update'])],
        [_action('Bring post-game treats', deadline='2026-10-10',
                 related_event_title='Team Harbor: game update')], _visible)
    assert len(by_alias[0][0]['_context_actions']) == 1


def test_unrelated_ambiguous_wrong_child_or_hidden_target_stays_standalone():
    cases = [
        ([_event('Field trip')], [_action('Buy groceries')]),
        ([_event('Concert', date='2026-10-10'), _event('Concert', date='2026-10-11')],
         [_action('RSVP', related_event_title='Concert')]),
        ([_event('Field trip', child='Theo')],
         [_action('Sign form', related_event_title='Field trip')]),
        ([_event('Field trip', _check_hidden='hidden')],
         [_action('Sign form', related_event_title='Field trip')]),
    ]
    for events, actions in cases:
        grouped_events, top_actions = event_context.build_context_rows(events, actions, _visible)
        assert not any(row.get('_context_actions') for row in grouped_events)
        assert top_actions == actions


def test_only_unique_same_day_game_duty_can_infer_context():
    event = _event('Team Harbor vs Falcons')
    snack = _action('Bring Team Harbor post-game treats', deadline='2026-10-10')
    grouped_events, top_actions = event_context.build_context_rows([event], [snack], _visible)
    assert len(grouped_events[0]['_context_actions']) == 1
    assert top_actions == []
    # A different deadline makes the relationship unproven.
    _, top_actions = event_context.build_context_rows(
        [event], [_action('Bring Team Harbor post-game treats', deadline='2026-10-08')], _visible)
    assert len(top_actions) == 1
    _, top_actions = event_context.build_context_rows(
        [event], [_action('Bring Team Summit post-game treats', deadline='2026-10-10')], _visible)
    assert len(top_actions) == 1
    _, top_actions = event_context.build_context_rows(
        [event, _event('Team Harbor vs Owls')], [snack], _visible)
    assert len(top_actions) == 1


def test_explicit_relation_rejects_bad_date_and_allows_named_child_under_family_event():
    events = [_event('Museum trip', child='Family')]
    action = _action('Sign waiver', related_event_title='Museum trip')
    grouped_events, top_actions = event_context.build_context_rows(events, [action], _visible)
    assert len(grouped_events[0]['_context_actions']) == 1
    assert top_actions == []
    family_action = _action('Pack lunches', child='Family',
                            related_event_title='Museum trip')
    grouped_events, top_actions = event_context.build_context_rows(
        events, [family_action], _visible)
    assert len(grouped_events[0]['_context_actions']) == 1
    assert top_actions == []
    _grouped_events, top_actions = event_context.build_context_rows(
        events, [_action('Sign waiver', related_event_title='Museum trip',
                         related_event_date='not-a-date')], _visible)
    assert len(top_actions) == 1


def test_normalizer_keeps_only_display_relationship_claims():
    parsed = od._normalize_parsed({
        'events': [],
        'action_items': [{
            'task': 'Return permission slip', 'child': 'Mara',
            'related_event_title': 'Science Museum field trip',
            'related_event_date': '2026-10-10', 'related_event_id': 'untrusted-id',
        }],
    }, [{'name': 'Mara'}], one_brain=True)
    action = parsed['action_items'][0]
    assert action['related_event_title'] == 'Science Museum field trip'
    assert action['related_event_date'] == '2026-10-10'
    assert 'related_event_id' not in action
    invalid = od._normalize_parsed({
        'events': [], 'action_items': [{
            'task': 'Return permission slip', 'child': 'Mara',
            'related_event_title': 'Science Museum field trip',
            'related_event_date': 'not-a-date',
        }],
    }, [{'name': 'Mara'}], one_brain=True)['action_items'][0]
    assert invalid['related_event_title'] == 'Science Museum field trip'
    assert invalid['related_event_date'] == 'not-a-date'
    _events, standalone = event_context.build_context_rows(
        [_event('Science Museum field trip')], [invalid], _visible)
    assert standalone == [invalid]


def test_prompt_allows_event_tasks_and_renderer_keeps_task_controls_and_due_date(monkeypatch):
    prompt = od.build_oneshot_prompt(
        {'display_name': 'Pat', 'email': 'pat@example.test'}, [{'name': 'Mara'}], [],
        '2026-10-01', one_brain_override=True)
    assert 'related_event_title' in prompt
    assert 'related_event_date' in prompt
    assert 'RSVP, payment, form,' in prompt

    parsed = {
        '_one_brain_two_layer': True,
        'events': [_event('Science Museum field trip', event_id='E1')],
        'action_items': [_action('Return permission slip', related_event_title='Science Museum field trip',
                                 related_event_date='2026-10-10', _done_url='/done/A1',
                                 gmail_id='source-A', source_subject='Permission slip')],
    }
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=object(), user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 8, 7, 0)
    sender._cached_user_email = 'parent@example.test'
    monkeypatch.setenv('RENDER_MANIFEST_ENABLED', '1')
    monkeypatch.setattr(sender, '_manifest_consented', lambda: True)
    sender._v2_source_url = lambda *_args, **_kwargs: 'https://mail.example/source-A'
    monkeypatch.setattr(digest_sender, 'signed_action_dismiss_url',
                        lambda _base, _user, action_id: '/hide/' + action_id)
    html = sender._generate_html_v2_one_brain(parsed, 2)
    text = sender._generate_text_one_brain(parsed)
    assert html.count('data-dn-one-brain-row="1"') == 2
    assert 'data-dn-context-action="1"' in html
    assert 'To do: Return permission slip' in html
    assert 'Due Thu, Oct 8' in html
    assert 'Did it' in html
    assert '>To do<' not in html
    assert '  To do: Return permission slip' in text
    assert '    Due: 2026-10-08' in text
    assert sender._v2_text_item_count == 2
    assert len(sender._manifest_rows) == 2
    nested = html.split('data-dn-context-action="1"', 1)[1]
    assert 'href="/done/A1"' in nested
    assert 'href="/hide/A1"' in nested
    assert 'href="https://mail.example/source-A"' in nested


def test_earlier_or_undated_parent_event_surfaces_with_current_nested_deadline():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 8, 7, 0)
    for event in (_event('Past field trip', date='2026-10-07'),
                  _event('Date to confirm field trip', date='')):
        parsed = {
            'events': [event],
            'action_items': [_action('Submit trip expense form', deadline='2026-10-08',
                                     related_event_title=event['title'])],
        }
        sections = sender._one_brain_chronological_sections(parsed)
        assert sections[0][0] == 'Today'
        parent = sections[0][1][0][1]
        assert parent['date'] == event['date']
        assert parent['_context_actions'][0]['deadline'] == '2026-10-08'


def test_terminal_parent_and_hidden_or_done_task_do_not_nest():
    action = _action('Sign waiver', related_event_title='Museum trip')
    for event, task in (
            (_event('Museum trip', _state_status='completed'), action),
            (_event('Museum trip'), dict(action, done=True)),
            (_event('Museum trip'), dict(action, _check_hidden='hidden'))):
        grouped_events, top_actions = event_context.build_context_rows(
            [event], [task], DigestSender._one_brain_row_is_visible)
        assert not any(row.get('_context_actions') for row in grouped_events)
        expected = [] if task.get('done') or task.get('_check_hidden') else [task]
        assert top_actions == expected


# ---------------------------------------------------------------------------
# Meg Vlasto, delivered Sunday 2026-09-20 (Resend HTML). Founder 2026-09-21:
# "make sure context is not a separate event, it's under the event." The
# writer left related_event_title off these rows, so the words decide.
# ---------------------------------------------------------------------------
_MEG_EVENTS = [
    ('Green Chimneys field trip', '2026-09-25', 'Eddie', 'E1'),
    ("Aiden's 10th birthday party", '2026-09-27', 'Louie', 'E2'),
    ('ECFS Homecoming', '2026-09-26', '', 'E3'),
]


def _meg_events():
    return [_event(title, date, child, event_id=eid)
            for title, date, child, eid in _MEG_EVENTS]


def _nested(grouped, title):
    for event in grouped:
        if event['title'] == title:
            return [a['task'] for a in event.get('_context_actions') or []]
    raise AssertionError(title)


def test_a_todo_that_names_its_event_nests_under_it_without_a_related_title():
    actions = [
        _action('Send Eddie in athletic shoes for Green Chimneys', '2026-09-25', 'Eddie', item_id='A1'),
        _action('Complete Green Chimneys dismissal form', '2026-09-23', '', item_id='A2'),
        _action("RSVP to Aiden's 10th birthday party", '2026-09-22', 'Louie', item_id='A3'),
    ]
    grouped, standalone = event_context.build_context_rows(
        _meg_events(), actions, _visible,
        kid_names=['Eddie', 'Louie', 'Charlie'],
        org_names=['Ethical Culture Fieldston School'])
    assert _nested(grouped, 'Green Chimneys field trip') == [
        'Send Eddie in athletic shoes for Green Chimneys',
        'Complete Green Chimneys dismissal form']
    assert _nested(grouped, "Aiden's 10th birthday party") == [
        "RSVP to Aiden's 10th birthday party"]
    assert standalone == []
    # The event moves up to its earliest to-do so the ask is never buried
    # past its own deadline.
    trip = next(e for e in grouped if e['title'] == 'Green Chimneys field trip')
    assert trip['_context_display_date'] == '2026-09-23'


def test_an_unrelated_todo_and_a_todo_due_after_the_event_stay_standalone():
    actions = [
        _action('Return library books', '2026-09-24', 'Eddie', item_id='A1'),
        _action('Pay for Green Chimneys photos', '2026-10-02', 'Eddie', item_id='A2'),
    ]
    grouped, standalone = event_context.build_context_rows(
        _meg_events(), actions, _visible)
    assert all(not e.get('_context_actions') for e in grouped)
    assert [a['task'] for a in standalone] == [
        'Return library books', 'Pay for Green Chimneys photos']


def test_one_shared_word_is_not_a_link():
    events = [_event('ECFS: Book Fair', '2026-10-01', '', event_id='E1')]
    actions = [_action('ECFS: return library book', '2026-09-29', '', item_id='A1')]
    grouped, standalone = event_context.build_context_rows(events, actions, _visible)
    assert not grouped[0].get('_context_actions')
    assert len(standalone) == 1


def test_two_different_named_kids_never_nest():
    events = [_event('Green Chimneys field trip', '2026-09-25', 'Charlie', event_id='E1')]
    actions = [_action('Complete Green Chimneys dismissal form', '2026-09-23', 'Eddie', item_id='A1')]
    grouped, standalone = event_context.build_context_rows(events, actions, _visible)
    assert not grouped[0].get('_context_actions')
    assert len(standalone) == 1


def test_two_matching_events_is_ambiguous_and_stays_standalone():
    events = [_event('Green Chimneys field trip', '2026-09-25', 'Eddie', event_id='E1'),
              _event('Green Chimneys field trip', '2026-10-02', 'Louie', event_id='E2')]
    actions = [_action('Complete Green Chimneys dismissal form', '2026-09-23', '', item_id='A1')]
    grouped, standalone = event_context.build_context_rows(events, actions, _visible)
    assert all(not e.get('_context_actions') for e in grouped)
    assert len(standalone) == 1


def test_a_cancelled_event_does_not_collect_the_todo():
    events = [_event('Green Chimneys field trip CANCELED', '2026-09-25', 'Eddie', event_id='E1')]
    actions = [_action('Complete Green Chimneys dismissal form', '2026-09-23', 'Eddie', item_id='A1')]
    grouped, standalone = event_context.build_context_rows(events, actions, _visible)
    assert not grouped[0].get('_context_actions')
    assert len(standalone) == 1


def test_inferred_nesting_renders_the_todo_under_the_event_once(monkeypatch):
    parsed = {
        '_one_brain_two_layer': True,
        'events': [_event('Green Chimneys field trip', '2026-09-25', 'Eddie', event_id='E1')],
        'action_items': [_action('Complete Green Chimneys dismissal form',
                                 '2026-09-23', 'Eddie', item_id='A1',
                                 _done_url='/done/A1')],
    }
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=object(), user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 9, 21, 7, 0)
    sender._cached_user_email = 'parent@example.test'
    sender._v2_source_url = lambda *_args, **_kwargs: ''
    monkeypatch.setattr(digest_sender, 'signed_action_dismiss_url',
                        lambda _base, _user, action_id: '/hide/' + action_id)
    html = sender._generate_html_v2_one_brain(parsed, 2)
    text = sender._generate_text_one_brain(parsed)
    assert html.count('Complete Green Chimneys dismissal form') == 1
    assert 'data-dn-context-action="1"' in html
    assert html.index('Green Chimneys field trip') < html.index(
        'Complete Green Chimneys dismissal form')
    assert '  To do: Complete Green Chimneys dismissal form' in text


# ---------------------------------------------------------------------------
# Fleet pass, graded off delivered Sunday 2026-09-20 Resend HTML (Meg and
# Alix). PR #492 nested a to-do when the event title was short. Real
# letters mint the RSVP as its own event, and the trip title names the
# school and the grade, so those still sat beside the happening.
# ---------------------------------------------------------------------------
_FLEET_KIDS = ['Eddie', 'Louie', 'Charlie', 'Jack', 'Lucie']
_FLEET_ORGS = [
    'Ethical Culture Fieldston School',
    'Fieldston Middle School',
    'Ethical Culture',
]


def test_long_trip_title_still_nests_the_form_and_the_shoes():
    """Meg: "Fieldston Middle: 7th Grade Green Chimneys trip" twice, with
    "Complete Green Chimneys dismissal form" and "Send Eddie in athletic
    shoes for Green Chimneys" as their own rows."""
    events = [
        _event('Fieldston Middle: 7th Grade Green Chimneys trip',
               '2026-09-30', 'Eddie', event_id='E1'),
        _event('Fieldston Middle: 7th Grade Green Chimneys trip',
               '2026-10-01', 'Eddie', event_id='E2'),
    ]
    actions = [
        _action('Complete Green Chimneys dismissal form', '2026-09-23', '',
                item_id='A1'),
        _action('Send Eddie in athletic shoes for Green Chimneys',
                '2026-09-25', 'Eddie', item_id='A2'),
    ]
    grouped, standalone = event_context.build_context_rows(
        events, actions, _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    assert standalone == []
    nested = _nested(grouped, 'Fieldston Middle: 7th Grade Green Chimneys trip')
    assert 'Complete Green Chimneys dismissal form' in nested
    assert 'Send Eddie in athletic shoes for Green Chimneys' in nested
    # The second day of the same trip is still its own row, without a
    # second copy of the to-dos.
    other = [e for e in grouped
             if e['title'] == 'Fieldston Middle: 7th Grade Green Chimneys trip']
    assert len(other) == 2
    assert sum(1 for e in other if e.get('_context_actions')) == 1


def test_rsvp_minted_as_an_event_sits_under_the_party():
    """Meg: "RSVP to Aiden's 10th birthday party" had no To do: prefix —
    the writer minted it as an event beside the party."""
    events = [
        _event("Aiden's 10th birthday party", '2026-09-27', 'Louie', event_id='E1'),
        _event("RSVP to Aiden's 10th birthday party", '2026-09-22', 'Louie',
               event_id='E2'),
        _event("Ian's belated 9th birthday party", '2026-09-27', 'Louie',
               event_id='E3'),
        _event("RSVP to Ian's belated 9th birthday party", '2026-09-22',
               'Louie', event_id='E4'),
    ]
    grouped, standalone = event_context.build_context_rows(
        events, [], _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    assert standalone == []
    assert _nested(grouped, "Aiden's 10th birthday party") == [
        "RSVP to Aiden's 10th birthday party"]
    assert _nested(grouped, "Ian's belated 9th birthday party") == [
        "RSVP to Ian's belated 9th birthday party"]
    assert [e['title'] for e in grouped] == [
        "Aiden's 10th birthday party", "Ian's belated 9th birthday party"]


def test_homecoming_and_oneg_rsvps_nest_even_when_the_writer_left_them_as_events():
    events = [
        _event('ECFS Homecoming 2026', '2026-09-26', '', event_id='E1'),
        _event('RSVP to ECFS Homecoming 2026', '2026-09-23', '', event_id='E2'),
        _event('SWFS: Family Shabbat Oneg', '2026-09-25', '', event_id='E3'),
        _event('Fieldston Middle: Open School Night', '2026-09-23', 'Eddie',
               event_id='E4'),
    ]
    actions = [
        _action('RSVP for SWFS Family Shabbat Oneg', '2026-09-24', '',
                item_id='A1'),
        _action('RSVP for Fieldston Middle Open School Night Manhattan bus',
                '2026-09-21', 'Eddie', item_id='A2'),
    ]
    grouped, standalone = event_context.build_context_rows(
        events, actions, _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    assert standalone == []
    assert _nested(grouped, 'ECFS Homecoming 2026') == [
        'RSVP to ECFS Homecoming 2026']
    assert _nested(grouped, 'SWFS: Family Shabbat Oneg') == [
        'RSVP for SWFS Family Shabbat Oneg']
    assert _nested(grouped, 'Fieldston Middle: Open School Night') == [
        'RSVP for Fieldston Middle Open School Night Manhattan bus']


def test_sneakers_for_pe_sits_under_the_pe_class():
    """Alix: "ECFS Pre-K: first PE class" with "Send Lucie in sneakers for
    PE" as an event and "Have Lucie wear sneakers for PE" as a to-do."""
    events = [
        _event('ECFS Pre-K: first PE class', '2026-09-24', 'Lucie', event_id='E1'),
        _event('Send Lucie in sneakers for PE', '2026-09-24', 'Lucie',
               event_id='E2'),
    ]
    actions = [
        _action('Have Lucie wear sneakers for PE', '2026-09-24', 'Lucie',
                item_id='A1'),
    ]
    grouped, standalone = event_context.build_context_rows(
        events, actions, _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    nested = _nested(grouped, 'ECFS Pre-K: first PE class')
    assert 'Send Lucie in sneakers for PE' in nested
    assert 'Have Lucie wear sneakers for PE' in nested
    assert standalone == []
    assert [e['title'] for e in grouped] == ['ECFS Pre-K: first PE class']


def test_next_year_ramapo_enroll_does_not_nest_under_one_more_day():
    events = [
        _event('Ramapo: One More Day of Camp', '2026-10-04', 'Louie',
               event_id='E1'),
        _event('Enroll Louie in Ramapo 2027 during early enrollment',
               '2026-09-22', 'Louie', event_id='E2'),
    ]
    grouped, standalone = event_context.build_context_rows(
        events, [], _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    assert all(not e.get('_context_actions') for e in grouped)
    assert {e['title'] for e in grouped} == {
        'Ramapo: One More Day of Camp',
        'Enroll Louie in Ramapo 2027 during early enrollment',
    }


def test_library_book_does_not_nest_under_book_fair():
    events = [_event('ECFS: Book Fair', '2026-10-01', '', event_id='E1')]
    actions = [_action('ECFS: return library book', '2026-09-29', '', item_id='A1')]
    grouped, standalone = event_context.build_context_rows(
        events, actions, _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    assert not grouped[0].get('_context_actions')
    assert len(standalone) == 1


def test_program_prefix_nests_attire_slippers_and_baptism_register():
    """Sunday HTML: Becky's Petite Ballet attire, Frances's Nutcracker
    slippers, Heather's baptism register sat beside the happening
    because the program name lived before the colon."""
    ballet, _ = event_context.build_context_rows(
        [_event('Petite Ballet: first class', '2026-09-23', '', event_id='E1')],
        [_action('Get Petite Ballet attire', '2026-09-23', '', item_id='A1')],
        _visible)
    assert _nested(ballet, 'Petite Ballet: first class') == [
        'Get Petite Ballet attire']

    nutcracker, _ = event_context.build_context_rows(
        [_event('Yorkville Nutcracker: ages 8-9 audition', '2026-09-27',
                'Florie', event_id='E1')],
        [_action('Bring ballet slippers to the Yorkville Nutcracker audition',
                 '2026-09-27', 'Florie', item_id='A1')],
        _visible)
    assert _nested(nutcracker, 'Yorkville Nutcracker: ages 8-9 audition') == [
        'Bring ballet slippers to the Yorkville Nutcracker audition']

    baptism, standalone = event_context.build_context_rows(
        [_event('Stonecreek Kids: Baptism Class', '2026-09-20', '', event_id='E1'),
         _event('Register for Stonecreek Kids Baptism Class', '2026-09-20',
                '', event_id='E2')],
        [], _visible)
    assert standalone == []
    assert _nested(baptism, 'Stonecreek Kids: Baptism Class') == [
        'Register for Stonecreek Kids Baptism Class']
    assert [e['title'] for e in baptism] == ['Stonecreek Kids: Baptism Class']


def test_watch_for_rain_sits_under_the_game_not_beside_it():
    """Allison: "Watch for Stellar Soccer rain cancellation" next to
    Stellar Soccer. Rain/cancellation on the to-do is not a canceled event."""
    grouped, standalone = event_context.build_context_rows(
        [_event('Stellar Soccer', '2026-09-20', '', event_id='E1')],
        [_action('Watch for Stellar Soccer rain cancellation email as early as 7 AM',
                 '2026-09-20', '', item_id='A1')],
        _visible)
    assert standalone == []
    assert _nested(grouped, 'Stellar Soccer') == [
        'Watch for Stellar Soccer rain cancellation email as early as 7 AM']


def test_homecoming_with_and_without_the_year_is_one_happening_for_the_rsvp():
    """Meg: RSVP to ECFS Homecoming 2026 sat beside two Homecoming rows."""
    events = [
        _event('ECFS Homecoming 2026', '2026-09-26', '', event_id='E1'),
        _event('ECFS Homecoming', '2026-09-26', '', event_id='E2'),
        _event('RSVP to ECFS Homecoming 2026', '2026-09-22', '', event_id='E3'),
    ]
    grouped, standalone = event_context.build_context_rows(
        events, [], _visible, kid_names=_FLEET_KIDS, org_names=_FLEET_ORGS)
    assert standalone == []
    nested_hosts = [e for e in grouped if e.get('_context_actions')]
    assert len(nested_hosts) == 1
    assert _nested(grouped, nested_hosts[0]['title']) == [
        'RSVP to ECFS Homecoming 2026']
