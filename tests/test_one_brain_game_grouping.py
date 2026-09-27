"""Conservative game-detail grouping in the one-brain finalizer.

These fixtures use fictional teams and children.  A scheduled game can have
several source-backed updates, but it remains one calendar occurrence.
"""
import os
import sys
from copy import deepcopy
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od
from digest_sender import DigestSender


CHILDREN = [{'name': 'Mara'}, {'name': 'Theo'}]
DAY = '2026-10-17'


def _event(title, *, child='Mara', date=DAY, time='', location='',
           description='', source='source-anchor', **extra):
    row = {
        'title': title, 'child': child, 'date': date, 'time': time,
        'location': location, 'description': description,
        'gmail_id': source, 'source_subject': source + ' subject',
        'source_ref': source,
    }
    row.update(extra)
    return row


def _game_rows():
    return [
        _event('Team Harbor vs Falcons', time='8:15 AM', location='North Field',
               description='Warmups begin at 8:15 AM. Nia will join the squad.',
               source='matchup-source', event_id='matchup-control'),
        _event('Team Harbor: Saturday game coach update',
               description='Coach asked players to arrive ready.',
               source='coach-source'),
        _event('Bring Team Harbor post-game treats for Morgan snack week',
               description='Parents rotate by last name Morgan.',
               source='snack-source'),
    ]


def _final(rows):
    return od.finalize_one_brain_letter(
        {'events': deepcopy(rows), 'action_items': []}, CHILDREN,
        today_iso='2026-10-01')


def test_finalizer_keeps_one_game_and_every_unique_detail():
    result = _final(_game_rows())
    assert len(result['events']) == 1
    game = result['events'][0]
    assert game['title'] == 'Team Harbor vs Falcons'
    assert game['date'] == DAY
    assert game['time'] == '8:15 AM'
    assert game['location'] == 'North Field'
    assert game['event_id'] == 'matchup-control'
    assert game['gmail_id'] == 'matchup-source'
    assert game['source_ref'] == 'matchup-source'
    assert game['source_subject'] == 'matchup-source subject'
    for detail in (
            'Warmups begin at 8:15 AM.', 'Nia will join the squad.',
            'Team Harbor: Saturday game coach update',
            'Coach asked players to arrive ready.',
            'Bring Team Harbor post-game treats for Morgan snack week',
            'Parents rotate by last name Morgan.'):
        assert detail in game['description']
    assert game['_game_source_refs'] == ['snack-source', 'coach-source']


def test_grouped_game_details_render_once_in_html_and_text():
    parsed = _final(_game_rows())
    parsed['_one_brain_two_layer'] = True
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 1, 7, 0)
    html = sender._generate_html_v2_one_brain(parsed, 3)
    text = sender._generate_text_one_brain(parsed)
    assert html.count('data-dn-one-brain-row="1"') == 1
    assert text.count('Team Harbor vs Falcons') == 1
    for rendered in (html, text):
        assert 'Nia will join the squad.' in rendered
        assert 'Coach asked players to arrive ready.' in rendered
        assert 'Parents rotate by last name Morgan.' in rendered


def test_grouping_is_idempotent_and_order_independent():
    rows = _game_rows()
    canonical = _final(rows)['events'][0]
    for permuted in (list(reversed(rows)), [rows[1], rows[2], rows[0]]):
        grouped = _final(permuted)['events'][0]
        assert grouped['title'] == canonical['title']
        assert grouped['description'] == canonical['description']
        assert grouped['gmail_id'] == canonical['gmail_id']
        assert _final([grouped])['events'][0] == grouped


def test_identical_matchup_twins_group_with_a_duty_in_one_finalization():
    matchup = _game_rows()[0]
    duplicate = dict(matchup, gmail_id='later-matchup-source',
                     source_subject='later matchup subject')
    result = _final([matchup, duplicate, _game_rows()[2]])
    assert len(result['events']) == 1
    assert 'Bring Team Harbor post-game treats for Morgan snack week' in result['events'][0]['description']


def test_unique_generic_game_can_anchor_a_matching_team_duty():
    rows = _game_rows()[1:]
    result = _final(rows)
    assert len(result['events']) == 1
    assert result['events'][0]['title'] == 'Team Harbor: Saturday game coach update'
    assert 'Bring Team Harbor post-game treats for Morgan snack week' in result['events'][0]['description']


def test_short_team_duty_title_joins_the_explicit_matchup():
    result = _final([
        _game_rows()[0],
        _event('Bring Team Harbor post-game treats'),
    ])
    assert len(result['events']) == 1
    assert 'Bring Team Harbor post-game treats' in result['events'][0]['description']


def test_post_game_ceremonies_and_parties_are_separate_events():
    matchup = _game_rows()[0]
    for separate_event in (
            _event('Team Harbor: post-game awards ceremony'),
            _event('Team Harbor: post-game pizza party')):
        result = _final([matchup, separate_event])
        assert len(result['events']) == 2


def test_multiple_matchups_or_conflicting_support_schedule_remain_separate():
    matchup = _game_rows()[0]
    duty = _event('Bring Team Harbor post-game treats')
    same_opponent_later = _event('Team Harbor vs Falcons', time='9:15 AM',
                                  location='North Field')
    assert len(_final([matchup, same_opponent_later, duty])['events']) == 3

    no_time_anchor = _event('Team Harbor: Saturday game coach update')
    timed_duty = _event('Bring Team Harbor post-game treats', time='8:15 AM')
    grouped = _final([no_time_anchor, timed_duty])['events']
    assert len(grouped) == 1
    assert grouped[0]['time'] == '8:15 AM'
    conflicting_duty = _event('Bring Team Harbor post-game treats', time='9:15 AM')
    assert len(_final([no_time_anchor, timed_duty, conflicting_duty])['events']) == 3


def test_done_dismissed_hidden_and_curated_events_do_not_group():
    matchup = _game_rows()[0]
    duty = _event('Bring Team Harbor post-game treats')
    for protected in (
            dict(duty, done_at='2026-10-01T09:00:00'),
            dict(duty, done=True),
            dict(duty, dismissed_at='2026-10-01T09:00:00'),
            dict(duty, _check_hidden='parent hid it'),
            dict(duty, _curated=True)):
        assert len(_final([matchup, protected])['events']) == 2


def test_support_source_metadata_never_replaces_the_anchor_link():
    matchup, _coach, snack = _game_rows()
    snack.pop('source_ref')
    snack['source_email_id'] = 'snack-email-id'
    snack['source_url'] = 'https://mail.example.test/snack'
    result = _final([matchup, snack])['events'][0]
    assert result['gmail_id'] == 'matchup-source'
    assert result['source_ref'] == 'matchup-source'
    assert result['source_subject'] == 'matchup-source subject'
    assert result['_game_source_members'] == [{
        'gmail_id': 'snack-source', 'source_email_id': 'snack-email-id',
        'source_subject': 'snack-source subject',
        'source_url': 'https://mail.example.test/snack'}]


def test_game_grouping_rejects_wrong_identity_or_ambiguous_games():
    baseline = _game_rows()
    cases = [
        baseline[:1] + [_event('Bring Team Harbor post-game treats', child='Theo')],
        baseline[:1] + [_event('Bring Team Harbor post-game treats', date='2026-10-18')],
        baseline[:1] + [_event('Bring Team Summit post-game treats')],
        baseline[:1] + [_event('Team Harbor vs Owls', time='8:15 AM', location='North Field')],
        baseline[:1] + [_event('Team Harbor practice reminder')],
        baseline[:1] + [_event('Team Harbor uniform pickup')],
        baseline[:1] + [_event('Bring Team Harbor gear for photos')],
        baseline[:1] + [_event('Register Team Harbor for winter league')],
        baseline[:1] + [_event('RSVP for Team Harbor banquet')],
        baseline[:1] + [_event('Bring Team Harbor post-game treats', time='9:00 AM')],
        baseline[:1] + [_event('Bring Team Harbor post-game treats', location='South Field')],
        baseline[:1] + [_event('Bring Team Harbor post-game treats', _state_status='canceled')],
        baseline[:1] + [_event('Bring Team Harbor post-game treats', _check_hidden='parent hid it')],
        baseline[:1] + [_event('Bring Team Harbor post-game treats', is_curated=True)],
        [
            _event('Team Harbor: game coach update One'),
            _event('Team Harbor: game coach update Two'),
            _event('Bring Team Harbor post-game treats'),
        ],
    ]
    for rows in cases:
        assert len(_final(rows)['events']) == len(rows)


def test_independent_action_deadlines_never_join_a_game():
    parsed = _final(_game_rows()[:1])
    parsed['action_items'] = [
        {'task': 'Bring Team Harbor post-game treats', 'child': 'Mara',
         'deadline': DAY, 'description': 'Parents rotate by last name Morgan.'},
    ]
    result = od.finalize_one_brain_letter(parsed, CHILDREN, today_iso='2026-10-01')
    assert len(result['events']) == 1
    assert len(result['action_items']) == 1
    assert result['action_items'][0]['deadline'] == DAY
