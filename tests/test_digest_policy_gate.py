"""Nightly Digest policy gate.

Every policy sees the same writer rows and the same checker findings. These
tests use literal rows so a wrong policy branch, a title-based identity bug,
or an extra model call changes a consumer-visible result.
"""

import os
import time
import sys
import types

import pytest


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
    """A kid-information hide is the production change this catches: the protected
    policy must reject it while the shipped and bulk policies apply the same
    frozen finding set."""
    parsed = {
        'events': [_event('First Day at Sacred Heart', 'Jack', '2026-09-08')],
        'action_items': [
            _action('Congressman campaign fundraiser', '', '2026-09-10')],
    }
    findings = [
        _finding('event', 0, 'marketing', 'hide',
                 'First Day at Sacred Heart'),
        _finding('action', 0, 'marketing', 'hide',
                 'Congressman campaign fundraiser'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    assert list(out['policies']) == list(gate.POLICY_ORDER)
    assert out['policies']['no_second_reader']['rows_dropped'] == 0
    assert out['policies']['as_shipped']['rows_dropped'] == 2
    assert out['policies']['bulk_and_duplicates']['rows_dropped'] == 2
    assert out['policies']['protect_kid_info']['rows_dropped'] == 1
    assert out['policies']['protect_kid_info']['protected_rows_lost'] == []


@pytest.mark.parametrize('row', [
    _event('First day of school', 'Jack', '2026-09-08'),
    _event('Childcare closes early', '', '2026-09-09'),
    _event('After-school pickup at 4:30', '', '2026-09-10'),
    _event('Soccer league game', '', '2026-09-11'),
    _event('Ballet rehearsal', '', '2026-09-12'),
    _event('Music tutoring session', '', '2026-09-13'),
    _event('Camp visiting day', '', '2026-09-14'),
    _event('Pediatrician appointment', '', '2026-09-15'),
    _event('Birthday party for Mia', '', '2026-09-16'),
    _action('Pay and submit permission form', '', '2026-09-17'),
    _event('Practice moved to North Field', '', '2026-09-18'),
    _action('Bring shin guards and water bottle', '', '2026-09-19'),
])
def test_protect_kid_info_keeps_every_product_category(row):
    """Dropping protection for any product category makes that real kid row
    disappear when the checker mistakenly labels it marketing."""
    kind = 'event' if 'title' in row else 'action'
    parsed = {
        'events': [row] if kind == 'event' else [],
        'action_items': [row] if kind == 'action' else [],
    }
    title = row.get('title') or row.get('task')
    findings = [_finding(kind, 0, 'marketing', 'hide', title)]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    protected = out['policies']['protect_kid_info']
    assert protected['rows_dropped'] == 0
    assert protected['protected_rows_lost'] == []


def test_checker_junk_label_alone_cannot_make_ambiguous_writer_row_unprotected():
    """Trusting the same checker's label as the protection decision would let
    one mistaken label both authorize and conceal a real deletion."""
    parsed = {
        'events': [_event('Important update', '', '2026-09-20')],
        'action_items': [],
    }
    findings = [
        _finding('event', 0, 'marketing', 'hide', 'Important update'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    protected = out['policies']['protect_kid_info']
    assert protected['rows_dropped'] == 0
    assert protected['protected_rows_lost'] == []


def test_protect_kid_info_folds_only_a_verified_exact_duplicate():
    parsed = {
        'events': [
            _event('Team photo', 'Jack', '2026-09-20'),
            _event('Team photo', 'Jack', '2026-09-20'),
        ],
        'action_items': [],
    }
    findings = [
        _finding('event', 1, 'duplicate', 'fold', 'Team photo'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    protected = out['policies']['protect_kid_info']
    assert protected['rows_dropped'] == 1
    assert protected['protected_rows_lost'] == []


def test_protect_kid_info_refuses_false_duplicate_across_children():
    parsed = {
        'events': [
            _event('Team photo', 'Jack', '2026-09-20'),
            _event('Team photo', 'Millie', '2026-09-21'),
        ],
        'action_items': [],
    }
    findings = [
        _finding('event', 1, 'duplicate', 'fold', 'Team photo'),
    ]

    out = gate.evaluate_policies(parsed, findings, _children(), _render)

    protected = out['policies']['protect_kid_info']
    assert protected['rows_dropped'] == 0
    assert protected['protected_rows_lost'] == []


def test_shipped_and_protected_policies_start_from_actual_shipped_actions():
    parsed = {
        'events': [_event('First Day at Sacred Heart', 'Jack', '2026-09-08')],
        'action_items': [_action('Pay adult credit card', '', '2026-09-09')],
    }
    findings = [
        _finding('event', 0, 'marketing', 'hide',
                 'First Day at Sacred Heart'),
        _finding('action', 0, 'adult', 'hide', 'Pay adult credit card'),
    ]
    shipped = [findings[1]]

    out = gate.evaluate_policies(
        parsed, findings, _children(), _render, shipped_flags=shipped)

    assert [row['title'] for row in
            out['policies']['as_shipped']['dropped_rows']] == [
                'Pay adult credit card']
    assert out['policies']['protect_kid_info']['dropped_rows'] == \
        out['policies']['as_shipped']['dropped_rows']


def test_as_shipped_includes_the_live_school_guard(monkeypatch):
    """Adding a downstream production guard must change the lab's as-shipped
    row too, or the comparison is no longer against what customers receive."""
    monkeypatch.setenv('SCHOOL_EVENTS_NEVER_HIDDEN', '1')
    parsed = {
        'events': [_event('First Day at Sacred Heart', 'Jack', '2026-09-08')],
        'action_items': [],
    }
    findings = [
        _finding('event', 0, 'marketing', 'hide',
                 'First Day at Sacred Heart'),
    ]

    acting = gate._as_shipped_flags(
        findings, parsed, _children(), 'parent@example.com',
        day_value='2026-08-29')

    assert acting[0]['action'] == 'report'
    assert acting[0]['school_guard'] is True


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
    assert out['policies']['protect_kid_info']['junk_removed'] == 1
    assert [row['title'] for row in
            out['policies']['protect_kid_info']['junk_rows_standing']] == [
                'First Day at Sacred Heart']


def test_family_table_lists_protected_loss_with_title_child_and_date():
    result = {
        'email': 'parent@example.com',
        'day': '2026-08-28',
        'conclusive': True,
        'policies': {
            'as_shipped': {
                'rows_kept': 4,
                'rows_dropped': 1,
                'protected_rows_lost': [{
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


def _family_policy_result(junk, protected=0):
    return {
        'rows_kept': 10 - junk,
        'rows_dropped': junk,
        'protected_rows_lost': [
            {'title': f'Kid information {n}', 'child': 'Jack',
             'date': '2026-09-01', 'kind': 'event', 'index': n}
            for n in range(protected)],
        'junk_removed': junk,
        'junk_rows_standing': [],
    }


def _family_result(email='parent@example.com', *, leader='protect_kid_info',
                   all_protected_loss=False, conclusive=True):
    policies = {}
    for name in gate.POLICY_ORDER:
        junk = 1
        if name == leader:
            junk = 4
        protected = 1 if all_protected_loss else 0
        policies[name] = _family_policy_result(junk, protected=protected)
    return {'email': email, 'conclusive': conclusive, 'policies': policies}


def test_night_picks_unique_safe_policy_that_removed_most_junk():
    summary = gate.summarize_night('2026-08-28', [
        _family_result('a@example.com'),
        _family_result('b@example.com'),
    ])

    assert summary['conclusive'] is True
    assert summary['night_status'] == 'leader'
    assert summary['night_winner'] == 'protect_kid_info'
    assert summary['policies']['protect_kid_info']['junk_removed'] == 8


def test_every_policy_losing_protected_information_returns_guard_failed():
    summary = gate.summarize_night('2026-08-28', [
        _family_result(all_protected_loss=True),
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
        _night('2026-08-29', winner='protect_kid_info'),
        _night('2026-08-30'),
    ]

    assert gate.decide_winner(gap)['status'] == 'nonconsecutive'
    assert gate.decide_winner(changed)['status'] == 'different_leaders'


def test_code_flag_or_roster_change_resets_the_three_night_streak():
    nights = [
        {**_night('2026-08-28'), 'fingerprint': 'version-a'},
        {**_night('2026-08-29'), 'fingerprint': 'version-b'},
        {**_night('2026-08-30'), 'fingerprint': 'version-b'},
    ]

    decision = gate.decide_winner(nights)

    assert decision['winner'] is None
    assert decision['status'] == 'experiment_changed'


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


def test_unreadable_latest_report_breaks_an_older_winning_streak():
    reports = [
        {'day': '2026-08-26', 'summary': _night('2026-08-26')},
        {'day': '2026-08-27', 'summary': _night('2026-08-27')},
        {'day': '2026-08-28', 'summary': _night('2026-08-28')},
        {'day': '2026-08-29', 'conclusive': False,
         'night_status': 'unreadable', 'error': 'invalid JSON'},
    ]

    decision = gate.decide_winner(gate.decision_inputs(reports))

    assert decision['winner'] is None
    assert decision['status'] == 'night_not_eligible'
    assert decision['blocking_night'] == '2026-08-29'


def test_family_run_fetches_writes_and_checks_once_then_renders_four_policies():
    calls = {'fetch': 0, 'write': 0, 'check': 0, 'render': [], 'frozen': []}

    class FakeDb:
        def get_user_by_email_ci(self, email):
            return {'id': 'user-1', 'email': email}

        def get_user_children(self, user_id):
            assert user_id == 'user-1'
            return _children()

    def fetch(user_id, days):
        calls['fetch'] += 1
        assert (user_id, days) == ('user-1', 2)
        return [{'subject': 'School starts', 'body': 'September 8'}]

    def write(db, user_id, days, emails):
        calls['write'] += 1
        assert emails[0]['subject'] == 'School starts'
        return {
            'events': [_event('First Day at Sacred Heart', 'Jack',
                              '2026-09-08')],
            'action_items': [],
        }

    def check(parsed, children, day, user_id, emails):
        calls['check'] += 1
        assert day == '2026-08-28'
        return [_finding('event', 0, 'marketing', 'hide',
                         'First Day at Sacred Heart')]

    def render(db, user_id, parsed, policy):
        calls['render'].append(policy)
        calls['frozen'].append(parsed['_policy_gate_frozen_at'])
        return _render(parsed, policy)

    result = gate.run_for_email(
        FakeDb(), 'parent@example.com', day='2026-08-28', days=2,
        fetch_emails=fetch, write_letter=write, check_letter=check,
        render_letter=render)

    assert result['conclusive'] is True
    assert calls == {
        'fetch': 1,
        'write': 1,
        'check': 1,
        'render': list(gate.POLICY_ORDER),
        'frozen': [result['frozen_at']] * 4,
    }


def test_default_checker_marks_a_fail_open_outage_inconclusive(monkeypatch):
    import llm_client
    import oneshot_digest
    monkeypatch.setattr(llm_client, 'make_check_client', lambda **kwargs: object())
    monkeypatch.setattr(oneshot_digest, 'check_model_name', lambda: 'checker')
    def strict_check(*args, **kwargs):
        assert kwargs['raise_on_error'] is True
        raise RuntimeError('vendor unavailable')
    monkeypatch.setattr(oneshot_digest, 'run_check', strict_check)

    with __import__('pytest').raises(RuntimeError, match='vendor unavailable'):
        gate._check_letter({}, [], '2026-08-28', 'user-1', [])


def test_shipped_selector_uses_the_live_kid_week_editor(monkeypatch):
    import oneshot_digest
    finding = _finding('action', 0, 'adult', 'hide', 'Adult task')
    sentinel = [{**finding, 'reason': 'selected by live editor'}]
    monkeypatch.setattr(oneshot_digest, 'claude_check_for', lambda email: False)
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)
    monkeypatch.setattr(
        oneshot_digest, 'check_report_only_enabled', lambda: False)
    monkeypatch.setattr(oneshot_digest, 'kid_week_editor_enabled', lambda: True)
    monkeypatch.setattr(
        oneshot_digest, 'editor_act_flags',
        lambda findings, parsed, children: sentinel)

    assert gate._as_shipped_flags(
        [finding], {}, [], 'parent@example.com') == sentinel


def test_batch_keeps_running_when_one_family_is_inconclusive(monkeypatch):
    seen = []

    def run_one(db, email, **kwargs):
        seen.append(email)
        if email == 'broken@example.com':
            return {'email': email, 'day': '2026-08-28',
                    'conclusive': False, 'error': 'writer failed',
                    'policies': {}}
        return _family_result(email=email)

    monkeypatch.setattr(gate, 'run_for_email', run_one)

    report = gate.run_batch(
        object(), emails=['ok@example.com', 'broken@example.com',
                          'later@example.com'], day='2026-08-28')

    assert seen == ['ok@example.com', 'broken@example.com',
                    'later@example.com']
    assert len(report['results']) == 3
    assert report['summary']['conclusive'] is False
    assert report['decision']['winner'] is None


def test_nightly_batch_has_no_silent_family_cap(monkeypatch):
    monkeypatch.setattr(
        gate, 'run_for_email',
        lambda db, email, **kwargs: _family_result(email=email))
    emails = [f'parent{index}@example.com' for index in range(8)]

    report = gate.run_batch(object(), emails=emails, day='2026-08-28')

    assert [row['email'] for row in report['results']] == emails
    assert report['expected_emails'] == emails
    assert report['processed_emails'] == emails


def test_swallowed_customer_write_attempt_makes_family_inconclusive():
    """A write the engine swallows must still fail the family.

    The example is deliberately a CUSTOMER-STATE write. It used to be
    log_quality_event, which the 2.0 engine emits on every ordinary run --
    so on the first live night (2026-08-29) seven of nine families died on
    their own telemetry and the report was four rows of zeros. The rule
    being pinned here is right; the example was the one write that could
    never be a bug.
    """
    writes = []

    class FakeDb:
        def get_user_by_email_ci(self, email):
            return {'id': 'user-1', 'email': email}

        def get_user_children(self, user_id):
            return []

        def add_action_item(self, **kwargs):
            writes.append(kwargs)

    def writer(db, user_id, days, emails):
        try:
            db.add_action_item(title='should-never-write')
        except Exception:
            pass
        return {'events': [], 'action_items': []}

    result = gate.run_for_email(
        FakeDb(), 'parent@example.com', day='2026-08-28',
        fetch_emails=lambda user_id, days: [], write_letter=writer,
        check_letter=lambda *args: [], render_letter=lambda *args: {})

    assert writes == []
    assert result['conclusive'] is False
    assert 'write attempt' in result['error']


def test_telemetry_does_not_make_a_family_inconclusive():
    """The other half of the same rule, and the half the first live night
    got wrong: a refused quality-event write is not a reason to throw away
    the measurement the lab exists to take."""
    writes = []

    class FakeDb:
        def get_user_by_email_ci(self, email):
            return {'id': 'user-1', 'email': email}

        def get_user_children(self, user_id):
            return []

        def log_quality_event(self, **kwargs):
            writes.append(kwargs)

    def writer(db, user_id, days, emails):
        db.log_quality_event(kind='ordinary telemetry')
        return {'events': [], 'action_items': []}

    result = gate.run_for_email(
        FakeDb(), 'parent@example.com', day='2026-08-28',
        fetch_emails=lambda user_id, days: [], write_letter=writer,
        check_letter=lambda *args: [],
        render_letter=lambda *args: {'html': '', 'subject': ''})

    assert writes == [], 'the write must still never reach the database'
    assert result['conclusive'] is True


def test_strict_renderer_never_starts_the_nested_digest_editor(
        temp_db, monkeypatch):
    import sqlite3
    import oneshot_digest
    import qc_quality_review
    import quality_os
    uid = temp_db.create_user('render@example.com', 'g-render', 'Parent')
    calls = []
    monkeypatch.setattr(qc_quality_review, 'editor_mode', lambda email: 'shadow')
    monkeypatch.setattr(
        qc_quality_review, 'ai_editor_review',
        lambda **kwargs: calls.append(kwargs) or ([], {}))
    monkeypatch.setattr(
        quality_os, 'note_size_emergency',
        lambda *args, **kwargs: calls.append('size telemetry'))
    def snapshot():
        with sqlite3.connect(str(temp_db.db_path)) as conn:
            return '\n'.join(conn.iterdump())
    before = snapshot()

    oneshot_digest.render_oneshot_html(
        temp_db, uid, {'events': [], 'action_items': []},
        strict_shadow=True)

    assert calls == []
    assert snapshot() == before


def test_strict_renderer_blocks_every_other_nested_model(monkeypatch):
    import anthropic
    from digest_sender import DigestSender
    calls = []
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    monkeypatch.setattr(
        anthropic, 'Anthropic',
        lambda **kwargs: calls.append(kwargs) or object())
    sender = DigestSender(None, 'https://dailynest.io', None, user_id='user-1')
    sender._strict_shadow_render = True
    sender._cached_user_email = 'alixgrosbard@gmail.com'

    assert sender._v2_coherence_review('Subject') == ''
    closing = sender._v2_compose_saturday_closing([
        {'narrative': 'The class made paper airplanes this week.'}])

    assert closing
    assert calls == []


def test_strict_renderer_does_not_reinject_rows_from_live_customer_store(
        temp_db):
    from datetime import datetime
    import oneshot_digest
    uid = temp_db.create_user('freeze@example.com', 'g-freeze', 'Parent')
    day = '2026-08-29'
    temp_db.add_pending_event(
        'store-only-event', 'Store-only school event', day,
        user_id=uid, child_name='Jack')

    html, _text, _subject = oneshot_digest.render_oneshot_html(
        temp_db, uid, {'events': [], 'action_items': []},
        now=datetime.fromisoformat(day + 'T07:00:00'), strict_shadow=True)

    assert 'Store-only school event' not in html


def test_save_night_keeps_policy_html_as_separate_artifacts(tmp_path):
    report = {
        'day': '2026-08-28',
        'results': [{
            'email': 'Parent+Test@example.com',
            'conclusive': True,
            'policies': {
                'no_second_reader': {'html': '<p>Frozen letter</p>'},
            },
        }],
        'summary': {},
    }

    gate.save_night(report, root=tmp_path)
    saved = gate.load_nights(root=tmp_path)[0]
    policy = saved['results'][0]['policies']['no_second_reader']

    assert 'html' not in policy
    assert policy['artifact'].startswith('artifacts/2026-08-28/')
    artifact = tmp_path / policy['artifact']
    assert artifact.read_text(encoding='utf-8') == '<p>Frozen letter</p>'
    assert 'parent_test_example.com' in artifact.name


def test_daily_tick_is_flagged_scoped_and_claimed_once(tmp_path, monkeypatch):
    monkeypatch.setenv('DIGEST_POLICY_GATE_ENABLED', '1')
    monkeypatch.setenv(
        'DIGEST_POLICY_GATE_ACCOUNTS',
        'allowed@example.com, outside@example.com')
    monkeypatch.setattr(
        'digest_qa.quiet_window_state', lambda now: (True, 'quiet'))
    calls = []

    def batch(db, **kwargs):
        calls.append(kwargs['emails'])
        return {
            'day': kwargs['day'], 'results': [],
            'summary': {'day': kwargs['day'], 'conclusive': False,
                        'night_status': 'inconclusive'},
            'decision': {'winner': None, 'status': 'insufficient_nights'},
        }

    monkeypatch.setattr(gate, 'run_batch', batch)
    spawn_now = lambda target: target()

    first = gate.daily_tick(
        object(), now_utc=__import__('datetime').datetime(2026, 8, 28, 2),
        root=tmp_path, roster=['allowed@example.com'], spawn=spawn_now)
    second = gate.daily_tick(
        object(), now_utc=__import__('datetime').datetime(2026, 8, 28, 2),
        root=tmp_path, roster=['allowed@example.com'], spawn=spawn_now)

    assert first['started'] == ['allowed@example.com']
    assert second['skipped'] == 'already claimed'
    assert calls == [['allowed@example.com']]
    assert len(gate.load_nights(root=tmp_path)) == 1


def test_admin_gate_reads_history_and_can_run_named_family(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    monkeypatch.setenv('SCHEDULER_DISABLED', '1')
    monkeypatch.setenv('DIGEST_POLICY_GATE_ACCOUNTS', 'parent@example.com')
    import web_server
    client = web_server.app.test_client()
    saved = [{
        'day': '2026-08-28',
        'summary': _night('2026-08-28'),
        'decision': {'winner': None, 'status': 'insufficient_nights'},
    }]
    monkeypatch.setattr(gate, 'load_nights', lambda **kwargs: saved)

    assert client.get('/admin/digest-policy-gate').status_code == 404
    response = client.get('/admin/digest-policy-gate?key=secret')
    assert response.status_code == 200
    assert response.get_json()['nights'] == saved

    report = {
        'day': '2026-08-28', 'results': [],
        'summary': _night('2026-08-28'),
        'decision': {'winner': None, 'status': 'insufficient_nights'},
    }
    calls = []
    monkeypatch.setattr(
        gate, 'run_batch',
        lambda db, **kwargs: calls.append(kwargs) or report)
    monkeypatch.setattr(
        gate, 'save_night',
        lambda value, **kwargs: calls.append(
            {'saved': value, 'root': kwargs.get('root')}) or '/tmp/report.json')
    monkeypatch.setattr(
        'oneshot_qa.live_roster_emails',
        lambda db: ['parent@example.com'])
    monkeypatch.setattr(
        'digest_qa.quiet_window_state', lambda now: (True, 'quiet'))
    monkeypatch.setattr(gate, 'email_night_report', lambda value: True)
    # The run is backgrounded: a batch is tens of minutes and gunicorn's
    # timeout is 600s, so held inline the caller saw a dead request while
    # the work carried on invisibly. Run the thread body directly here.
    started = []
    monkeypatch.setattr(
        'threading.Thread',
        lambda target=None, **kwargs: types.SimpleNamespace(
            start=lambda: started.append(target() if target else None)))
    response = client.post(
        '/admin/digest-policy-gate?key=secret&run=1&email=Parent@Example.com')

    assert response.status_code == 200
    body = response.get_json()
    assert body['status'] == 'started'
    assert body['accounts'] == ['parent@example.com']
    assert body['send'] is False
    assert calls[0]['emails'] == ['parent@example.com']
    assert calls[1]['saved'] == report
    assert calls[1]['root'].endswith('/manual')


def test_admin_run_refuses_a_send_window_unless_forced(monkeypatch):
    """The clock guard keeps this heavy job off the one worker during a
    send wave. `force=1` is for a window the guard does not know about --
    18:00-20:00 UTC carries zero families -- and it must be explicit."""
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    monkeypatch.setenv('SCHEDULER_DISABLED', '1')
    monkeypatch.setenv('DIGEST_POLICY_GATE_ACCOUNTS', 'parent@example.com')
    import web_server
    client = web_server.app.test_client()
    monkeypatch.setattr(
        'oneshot_qa.live_roster_emails', lambda db: ['parent@example.com'])
    monkeypatch.setattr(
        'digest_qa.quiet_window_state', lambda now: (False, 'it is the wave'))

    refused = client.post('/admin/digest-policy-gate?key=secret&run=1')
    assert refused.status_code == 409

    monkeypatch.setattr(gate, 'run_batch', lambda db, **kwargs: {'day': 'x'})
    monkeypatch.setattr(gate, 'save_night', lambda value, **kwargs: 'p')
    monkeypatch.setattr(gate, 'email_night_report', lambda value: True)
    monkeypatch.setattr(
        'threading.Thread',
        lambda target=None, **kwargs: types.SimpleNamespace(
            start=lambda: target() if target else None))
    forced = client.post(
        '/admin/digest-policy-gate?key=secret&run=1&force=1')
    assert forced.status_code == 200
    assert forced.get_json()['forced'] is True


# ---------------------------------------------------------------------------
# Review findings on PR #227 (2026-08-29). Each of these is a probe that
# failed against 988c2af.
# ---------------------------------------------------------------------------

_REVIEW_KIDS = [{'name': 'Jack', 'school': 'Breck School', 'grade': '1'}]


def _one_row(title, cls, action, child='', row_date='2026-09-08'):
    parsed = {'events': [{'title': title, 'child': child,
                          'date': row_date, 'description': ''}],
              'action_items': []}
    flags = [{'title': title, 'cls': cls, 'action': action,
              'kind': 'event', 'idx': 0}]
    return parsed, flags


def _protected(title, cls, action, row_date='2026-09-08', as_of='2026-08-29'):
    parsed, flags = _one_row(title, cls, action, row_date=row_date)
    return ('event', 0) in gate._protected_refs(
        parsed, _REVIEW_KIDS, flags, as_of=as_of)


def test_stale_needs_a_past_date_not_the_models_word():
    """The module's promise is that the checker cannot make a row safe to
    delete merely by calling it junk. `stale` used to need no corroboration,
    so the guard collapsed back onto _KID_INFO_RE's vocabulary for exactly
    that label -- and Frances's 2026-08-28 letter carried three stale
    findings on the night two first days of school disappeared."""
    for title in ('Fall Fun Run', 'Mrs. Alvarez sent the reading log'):
        assert _protected(title, 'stale', 'hide', row_date='2026-09-08')
        assert _protected(title, 'stale', 'hide', row_date='')
        assert not _protected(title, 'stale', 'hide', row_date='2026-08-01')


def test_a_row_with_no_date_is_never_provably_stale():
    """A missing date is the common case for an open form or a standing
    to-do. Reading 'no date' as 'expired' is the same shape of mistake this
    module exists to prevent."""
    assert not gate._row_is_past({'title': 'x'},
                                               as_of='2026-08-29')
    assert not gate._row_is_past({'date': 'sometime'},
                                               as_of='2026-08-29')
    assert gate._row_is_past({'date': '2026-08-01'},
                                           as_of='2026-08-29')


def test_undate_on_a_protected_row_is_withheld_and_counted():
    """Removal is not the only way to lose kid information. An undated first
    day renders as Ongoing, and the date is what a parent plans around. Both
    halves matter: protect_kid_info must refuse it, and as_shipped must be
    scored as having lost something."""
    parsed, flags = _one_row('First Day of School', 'date_suspect', 'undate',
                             child='Jack')
    withheld = gate.select_policy_flags(
        'protect_kid_info', flags, parsed, _REVIEW_KIDS,
        shipped_flags=flags, as_of='2026-08-29')
    assert withheld == []

    out = gate.evaluate_policies(
        parsed, flags, _REVIEW_KIDS,
        lambda work, policy: {'subject': '', 'html': ''},
        shipped_flags=flags, as_of='2026-08-29')
    shipped_lost = out['policies']['as_shipped']['protected_rows_lost']
    assert [r['loss'] for r in shipped_lost] == ['date_stripped']
    assert shipped_lost[0]['lost_value'] == '2026-09-08'
    assert out['policies']['protect_kid_info']['protected_rows_lost'] == []


def test_relabel_blanking_a_child_is_withheld_and_counted():
    """The wrong-kid defect wearing a different coat."""
    parsed, flags = _one_row('Soccer practice', 'wrong_kid', 'relabel',
                             child='Jack')
    out = gate.evaluate_policies(
        parsed, flags, _REVIEW_KIDS,
        lambda work, policy: {'subject': '', 'html': ''},
        shipped_flags=flags, as_of='2026-08-29')
    shipped_lost = out['policies']['as_shipped']['protected_rows_lost']
    assert [r['loss'] for r in shipped_lost] == ['child_blanked']
    assert shipped_lost[0]['lost_value'] == 'Jack'
    assert out['policies']['protect_kid_info']['protected_rows_lost'] == []


def test_a_crashed_night_gets_a_second_try_but_not_endless_ones(tmp_path):
    """One claim written before the run and never released meant a timeout,
    a killed worker or an exception all read as 'already claimed'. For a
    gate needing three CONSECUTIVE nights that is not a lost run, it is a
    lost streak."""
    root = str(tmp_path)
    assert gate._claim_day('2026-08-29', root=root) == 1
    assert gate._claim_day('2026-08-29', root=root) == 2
    assert gate._claim_day('2026-08-29', root=root) is None


def test_a_finished_night_is_not_reattempted(tmp_path):
    root = str(tmp_path)
    assert gate._claim_day('2026-08-29', root=root) == 1
    gate._mark_day_done('2026-08-29', root=root)
    assert gate._claim_day('2026-08-29', root=root) is None


# --- whole-kid coverage, from Cursor's three review rounds on PR #226 ------
# These cost three rounds to find. They are the boundary between "a parent
# would be angry to lose this" and "this is camp or travel-sports admin",
# and they belong wherever that boundary is drawn.

@pytest.mark.parametrize('title', [
    'First Day at Sacred Heart',
    'first day of school (PS 198)',
    'Welcome picnic at PS 198',
    'Delayed opening Tuesday',
    'Snack duty Friday',
    'Room parent volunteer signup',
    'Spirit week pajama day',
    'PTO meeting Thursday',
    'Kindergarten picnic',
    'After-school pickup change',
    'Picture retake day',
    'Submit overdue health enrollment to Breck School',
    'Upload medication form to Magnus Health',
    'Soccer practice moved to Thursday',
    'Ballet recital costume due',
    'Dentist appointment for Jack',
    'Birthday party RSVP',
    'Bring a labeled water bottle Friday',
])
def test_whole_kid_rows_survive_a_junk_label(title):
    """Alix's correction: this is every important kid thing, not only
    school. A checker label alone must not remove any of these."""
    assert _protected(title, 'parent_admin', 'hide')
    assert _protected(title, 'marketing', 'hide')


# --- night one has to say something (founder 2026-08-29) -------------------

def _report_night(status, winner=None, lost=None, decision_status='insufficient_nights'):
    policies = {p: {'rows_kept': 10, 'rows_dropped': 0,
                    'protected_rows_lost': [], 'junk_removed': 0}
                for p in gate.POLICY_ORDER}
    if lost:
        policies['as_shipped']['protected_rows_lost'] = lost
    return {
        'day': '2026-08-29',
        'summary': {'day': '2026-08-29', 'families': 3, 'conclusive': True,
                    'night_status': status, 'night_winner': winner,
                    'policies': policies},
        'decision': {'winner': None, 'status': decision_status},
        'results': [{'email': 'a@b.com', 'conclusive': True}],
    }


def test_night_one_reports_even_with_no_streak():
    """The three-night streak is the bar for CHANGING the product. It is not
    the bar for being told what happened -- and while the only outputs were
    a disk file and an admin page, night one reported nothing at all."""
    body = gate.render_night_report(_report_night('leader', 'protect_kid_info'))
    assert "TONIGHT'S LEADER: protect_kid_info" in body
    assert 'Not ready to name a winner: not enough nights yet.' in body
    assert 'Nothing was sent to a customer.' in body


def test_a_night_where_every_policy_loses_says_so():
    body = gate.render_night_report(_report_night('guard_failed'))
    assert 'built to protect it' in body
    assert 'NO LEADER TONIGHT' in body


def test_the_report_names_what_a_parent_would_have_lost():
    """Not a count. The row, the family, and WHICH fact went."""
    body = gate.render_night_report(_report_night('leader', 'protect_kid_info', lost=[
        {'email': 'f@b.com', 'title': 'First Day of School',
         'loss': 'date_stripped', 'lost_value': '2026-09-08'},
        {'email': 'f@b.com', 'title': 'Soccer practice',
         'loss': 'child_blanked', 'lost_value': 'Jack'},
        {'email': 'f@b.com', 'title': 'Snack duty', 'loss': 'removed'},
    ]))
    assert 'First Day of School -- lost its date (2026-09-08)' in body
    assert "Soccer practice -- lost Jack's name" in body
    assert 'Snack duty -- gone' in body


def test_a_named_winner_after_three_nights_reads_differently():
    report = _report_night('leader', 'protect_kid_info')
    report['decision'] = {'winner': 'protect_kid_info', 'status': 'winner'}
    body = gate.render_night_report(report)
    assert 'THREE CLEAN NIGHTS AGREE: protect_kid_info' in body


def test_the_report_email_goes_only_to_the_founder(monkeypatch):
    sent = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sent.append(kw))
    monkeypatch.delenv('NOTIFY_EMAIL', raising=False)
    assert gate.email_night_report(_report_night('leader', 'protect_kid_info'))
    assert len(sent) == 1
    assert sent[0]['to'] == 'alixgrosbard@gmail.com'


def test_a_dead_mailer_never_blocks_the_report_night(monkeypatch):
    import email_service

    def _boom(**kwargs):
        raise RuntimeError('resend down')

    monkeypatch.setattr(email_service, 'send_email', _boom)
    assert gate.email_night_report(_report_night('leader')) is False


# --- first live night, 2026-08-29 ------------------------------------------
# Both of these were found by running it for real. Seven of nine families
# died on the first, and the founder got the same report twice from the
# second.

class _TelemetryDb:
    def __init__(self):
        self.written = []

    def get_user(self, uid):
        return {'id': uid}

    def log_quality_event(self, **kwargs):
        self.written.append('log_quality_event')

    def record_check_outage(self, reason):
        self.written.append('record_check_outage')

    def add_action_item(self, **kwargs):
        self.written.append('add_action_item')


def test_telemetry_is_refused_without_killing_the_family():
    """The 2.0 engine logs quality events on an ordinary run. Raising on the
    attempt killed seven of nine families on the first live night and the
    report was four rows of zeros. Refusing the write was right; failing the
    measurement for trying was not."""
    real = _TelemetryDb()
    guarded = gate._ReadOnlyDb(real)
    assert guarded.log_quality_event(kind='x') is None
    assert guarded.record_check_outage('y') is None
    assert real.written == [], 'the write must never reach the database'
    guarded.assert_clean()
    assert guarded.telemetry_attempts == [
        'log_quality_event', 'record_check_outage']


def test_a_customer_state_write_still_fails_the_run():
    """The guard is not weakened: anything that would touch what a parent
    sees is still fatal, and still never written."""
    real = _TelemetryDb()
    guarded = gate._ReadOnlyDb(real)
    assert guarded.add_action_item(title='x') is None
    assert real.written == []
    with pytest.raises(RuntimeError, match='add_action_item'):
        guarded.assert_clean()


def test_reads_pass_straight_through():
    guarded = gate._ReadOnlyDb(_TelemetryDb())
    assert guarded.get_user('u1') == {'id': 'u1'}


def test_only_one_run_at_a_time(tmp_path):
    """Two watchdog tickers both claimed a slot, both ran the whole roster,
    and the founder got the same report twice two minutes apart."""
    root = str(tmp_path)
    assert gate.acquire_run_lock(root=root) is True
    assert gate.acquire_run_lock(root=root) is False
    gate.release_run_lock(root=root)
    assert gate.acquire_run_lock(root=root) is True


def test_a_stale_lock_is_taken_over(tmp_path):
    """Otherwise one restart mid-run silences the lab permanently."""
    root = str(tmp_path)
    assert gate.acquire_run_lock(root=root) is True
    old = time.time() - (gate.RUN_LOCK_STALE_SECONDS + 60)
    os.utime(gate._lock_path(root), (old, old))
    assert gate.acquire_run_lock(root=root) is True


def test_the_tick_refuses_while_a_run_is_in_flight(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setenv('DIGEST_POLICY_GATE_ENABLED', '1')
    monkeypatch.setenv('DIGEST_POLICY_GATE_ACCOUNTS', 'a@b.com')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))
    started = []
    first = gate.daily_tick(None, root=root, roster=['a@b.com'],
                            spawn=lambda target: started.append(target))
    assert first['started'] == ['a@b.com']
    second = gate.daily_tick(None, root=root, roster=['a@b.com'],
                             spawn=lambda target: started.append(target))
    assert second['skipped'] == 'a run is already in flight'
    assert len(started) == 1


def test_a_refused_tick_does_not_burn_a_nights_try(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setenv('DIGEST_POLICY_GATE_ENABLED', '1')
    monkeypatch.setenv('DIGEST_POLICY_GATE_ACCOUNTS', 'a@b.com')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))
    gate.daily_tick(None, root=root, roster=['a@b.com'], spawn=lambda t: None)
    for _ in range(4):
        gate.daily_tick(None, root=root, roster=['a@b.com'],
                        spawn=lambda t: None)
    gate.release_run_lock(root=root)
    again = gate.daily_tick(None, root=root, roster=['a@b.com'],
                            spawn=lambda t: None)
    assert again['attempt'] == 2
