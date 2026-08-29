"""Nightly Digest policy gate.

Every policy sees the same writer rows and the same checker findings. These
tests use literal rows so a wrong policy branch, a title-based identity bug,
or an extra model call changes a consumer-visible result.
"""

import os
import sys


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_policy_gate as gate


def _event(title, child='', date='', **extra):
    return {'title': title, 'child': child, 'date': date, **extra}


def _action(title, child='', date='', **extra):
    return {'task': title, 'child': child, 'deadline': date, **extra}


def _finding(kind, idx, cls, action, title, **extra):
    return {'kind': kind, 'idx': idx, 'cls': cls, 'action': action,
            'title': title, 'reason': 'checker reason', **extra}


def _children():
    return [
        {'name': 'Jack', 'school': 'Sacred Heart'},
        {'name': 'Millie', 'school': 'Riverside School'},
    ]


def _render(parsed, policy):
    visible = []
    for row in list(parsed.get('events') or []) + list(parsed.get('action_items') or []):
        if not row.get('_check_hidden'):
            visible.append(row.get('title') or row.get('task'))
    return {'html': '|'.join(visible), 'subject': policy}


def test_four_policies_use_one_frozen_finding_set():
    """A school hide is the production change this catches: the protected
    policy must reject it while the shipped and bulk policies apply the same
    frozen finding set."""
    parsed = {
        'events': [_event('First Day at Sacred Heart', 'Jack', '2026-09-08')],
        'action_items': [
            _action('Congressman internship', 'Millie', '2026-09-10')],
    }
    findings = [
        _finding('event', 0, 'marketing', 'hide',
                 'First Day at Sacred Heart'),
        _finding('action', 0, 'marketing', 'hide',
                 'Congressman internship'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    assert list(out['policies']) == list(gate.POLICY_ORDER)
    assert out['policies']['no_second_reader']['rows_dropped'] == 0
    assert out['policies']['as_shipped']['rows_dropped'] == 2
    assert out['policies']['bulk_and_duplicates']['rows_dropped'] == 2
    assert out['policies']['protect_school']['rows_dropped'] == 1
    assert out['policies']['protect_school']['school_rows_lost'] == []


def test_same_title_rows_are_counted_by_kind_and_index():
    """Changing row accounting back to title matching would make this test
    drop Anne simply because her same-title row appears first."""
    parsed = {
        'events': [
            _event('Submit health form', 'Anne', '2026-09-01'),
            _event('Submit health form', 'John', '2026-09-01'),
        ],
        'action_items': [],
    }
    findings = [
        _finding('event', 1, 'duplicate', 'fold', 'Submit health form',
                 keep='Submit health form'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    assert out['policies']['as_shipped']['dropped_rows'] == [{
        'kind': 'event',
        'index': 1,
        'title': 'Submit health form',
        'child': 'John',
        'date': '2026-09-01',
    }]


def test_junk_standing_and_removed_are_named_not_just_counted():
    """A policy that leaves adult junk visible must name that row. A blank
    list would let the most permissive policy appear clean."""
    parsed = {
        'events': [_event('First Day at Sacred Heart', 'Jack', '2026-09-08')],
        'action_items': [_action('Pay adult credit card', '', '2026-09-09')],
    }
    findings = [
        _finding('event', 0, 'marketing', 'hide',
                 'First Day at Sacred Heart'),
        _finding('action', 0, 'adult', 'hide', 'Pay adult credit card'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    assert out['policies']['no_second_reader']['junk_removed'] == 0
    assert [row['title'] for row in
            out['policies']['no_second_reader']['junk_rows_standing']] == [
                'First Day at Sacred Heart', 'Pay adult credit card']
    assert out['policies']['as_shipped']['junk_removed'] == 2
    assert out['policies']['as_shipped']['junk_rows_standing'] == []
    assert out['policies']['protect_school']['junk_removed'] == 1
    assert [row['title'] for row in
            out['policies']['protect_school']['junk_rows_standing']] == [
                'First Day at Sacred Heart']


def test_family_table_lists_school_loss_with_title_child_and_date():
    result = {
        'email': 'parent@example.com',
        'day': '2026-08-28',
        'conclusive': True,
        'policies': {
            'as_shipped': {
                'rows_kept': 4,
                'rows_dropped': 1,
                'school_rows_lost': [{
                    'kind': 'event', 'index': 0,
                    'title': 'First Day at Sacred Heart',
                    'child': 'Jack', 'date': '2026-09-08'}],
                'junk_rows_standing': [],
                'junk_removed': 1,
            },
        },
    }

    text = gate.render_family_table(result)

    assert '| as_shipped | 4 | 1 | 1 | 1 | 0 |' in text
    assert 'First Day at Sacred Heart | Jack | 2026-09-08' in text


def _family_policy_result(junk, school=0):
    return {
        'rows_kept': 10 - junk,
        'rows_dropped': junk,
        'school_rows_lost': [
            {'title': f'School row {n}', 'child': 'Jack',
             'date': '2026-09-01', 'kind': 'event', 'index': n}
            for n in range(school)],
        'junk_removed': junk,
        'junk_rows_standing': [],
    }


def _family_result(email='parent@example.com', *, leader='protect_school',
                   all_school_loss=False, conclusive=True):
    policies = {}
    for name in gate.POLICY_ORDER:
        junk = 1
        if name == leader:
            junk = 4
        school = 1 if all_school_loss else 0
        policies[name] = _family_policy_result(junk, school=school)
    return {'email': email, 'conclusive': conclusive, 'policies': policies}


def test_night_picks_unique_safe_policy_that_removed_most_junk():
    summary = gate.summarize_night('2026-08-28', [
        _family_result('a@example.com'),
        _family_result('b@example.com'),
    ])

    assert summary['conclusive'] is True
    assert summary['night_status'] == 'leader'
    assert summary['night_winner'] == 'protect_school'
    assert summary['policies']['protect_school']['junk_removed'] == 8


def test_every_policy_losing_school_returns_guard_failed():
    summary = gate.summarize_night('2026-08-28', [
        _family_result(all_school_loss=True),
    ])

    assert summary['night_winner'] is None
    assert summary['night_status'] == 'guard_failed'


def _night(day, winner='bulk_and_duplicates', status='leader'):
    return {
        'day': day,
        'night_winner': winner,
        'night_status': status,
        'conclusive': status != 'inconclusive',
    }


def test_same_safe_junk_leader_wins_three_consecutive_nights():
    nights = [
        _night('2026-08-28'),
        _night('2026-08-29'),
        _night('2026-08-30'),
    ]

    assert gate.decide_winner(nights) == {
        'winner': 'bulk_and_duplicates',
        'status': 'winner',
        'nights': ['2026-08-28', '2026-08-29', '2026-08-30'],
    }


def test_gap_or_different_leader_cannot_win_three_nights():
    gap = [
        _night('2026-08-28'),
        _night('2026-08-30'),
        _night('2026-08-31'),
    ]
    changed = [
        _night('2026-08-28'),
        _night('2026-08-29', winner='protect_school'),
        _night('2026-08-30'),
    ]

    assert gate.decide_winner(gap)['status'] == 'nonconsecutive'
    assert gate.decide_winner(changed)['status'] == 'different_leaders'


def test_inconclusive_or_tied_night_cannot_enter_the_streak():
    tied = [
        _night('2026-08-28'),
        _night('2026-08-29', winner=None, status='tie'),
        _night('2026-08-30'),
    ]

    out = gate.decide_winner(tied)

    assert out['winner'] is None
    assert out['status'] == 'night_not_eligible'
    assert out['blocking_night'] == '2026-08-29'


def test_save_night_round_trips_without_partial_file(tmp_path):
    report = {'day': '2026-08-28', 'results': [], 'summary': {}}

    path = gate.save_night(report, root=tmp_path)

    assert gate.load_nights(root=tmp_path) == [report]
    assert not list(tmp_path.glob('*.tmp'))
    assert path.endswith('2026-08-28.json')


def test_malformed_night_is_inconclusive_not_silently_skipped(tmp_path):
    (tmp_path / '2026-08-28.json').write_text('{broken', encoding='utf-8')

    nights = gate.load_nights(root=tmp_path)

    assert nights == [{
        'day': '2026-08-28',
        'conclusive': False,
        'night_status': 'unreadable',
        'error': 'invalid JSON',
    }]
