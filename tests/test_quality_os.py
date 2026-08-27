"""Quality OS brain — policy, size law, honest hides, ledger.

Not one household. leftover_catalog is a named replay of a real
2026-08-18 morning (80k letter, 81 hand hides). The other cases are
the rest of the team: fits, a Today/Tomorrow whale, wrong kid, junk,
systemic, hand vs machine hides.
"""
import json
from unittest.mock import MagicMock

import oneshot_digest
import quality_os


def test_policy_is_a_team_not_one_class():
    assert quality_os.action_for('wrong_kid') == 'relabel'
    assert quality_os.action_for('duplicate') == 'fold'
    assert quality_os.action_for('marketing') == 'hide'
    assert quality_os.action_for('civic') == 'hide'
    assert quality_os.action_for('adult') == 'hide'
    assert quality_os.action_for('date_suspect') == 'undate'
    assert quality_os.action_for('calm_lede') == 'strip'
    assert quality_os.action_for('conserved_catalog_bloat') == 'drop_leftovers'
    assert quality_os.action_for('size_over_ceiling') == 'send_oversized'
    assert quality_os.action_for('systemic') == 'report'
    assert quality_os.action_for('unclassified') == 'report'
    assert quality_os.action_for('made_up_vibe') == 'report'
    assert quality_os.action_for('') == 'report'


def test_systemic_does_not_hold_on_2_0():
    assert oneshot_digest.CHECK_ACTIONS['systemic'] == 'report'
    assert oneshot_digest.CHECK_SEVERITY.get('report') == 'report'
    flags = [{'cls': 'systemic', 'action': 'report', 'severity': 'report'}]
    assert oneshot_digest.check_verdict(flags) != 'severe'


def test_replays_never_hold():
    for name, case in quality_os.REPLAYS.items():
        decision = quality_os.replay(name)
        assert decision['hold'] is False, name
        assert decision['action'] == case['expect_action'], name
        assert decision['class'] == case['expect_class'], name


def test_leftover_catalog_replay_drops_not_parks():
    """The 80k leftover-homework morning. Drop the pile. Never hold."""
    decision = quality_os.replay('leftover_catalog')
    assert decision['action'] == 'drop_leftovers'
    assert decision['class'] == 'conserved_catalog_bloat'
    assert decision['hold'] is False
    assert decision['leftover_n'] == 81


def test_today_tomorrow_whale_sends_oversized():
    decision = quality_os.replay('today_tomorrow_whale')
    assert decision['action'] == 'send_oversized'
    assert decision['hold'] is False


def test_count_droppable_leftovers_skips_today_and_named_coming_up():
    parsed = {
        'action_items': [
            {'task': 'Old homework', '_conserved': True},
            {'task': 'Pay by Friday', 'deadline': '2026-08-21',
             '_conserved': True},
            {'task': 'Bring sneakers tomorrow', 'deadline': '2026-08-19'},
            {'task': 'Sign the slip today', 'deadline': '2026-08-18'},
        ],
        'events': [
            {'title': 'Camp last day leftover', '_conserved': True,
             'date': '2026-06-01'},
            {'title': 'Picture day', 'date': '2026-08-21'},
        ],
    }
    n = quality_os.count_droppable_leftovers(parsed, today_iso='2026-08-18')
    # undated conserved + dated conserved (not today/tomorrow) +
    # conserved event. Today/tomorrow actions stay. Named picture day stays.
    assert n == 3


def test_summarize_hides_splits_machine_from_hand():
    hidden = {
        'events': [
            {'title': 'Gala', 'hidden_reason': 'oneshot_check'},
        ],
        'actions': [
            {'task': 'Old packet', 'hidden_reason': 'admin_manual'},
            {'task': 'Catalog form', 'hidden_reason': 'admin_manual'},
        ],
    }
    summary = quality_os.summarize_hides(hidden)
    assert summary['machine'] == 1
    assert summary['hand'] == 2
    assert summary['by_reason']['admin_manual'] == 2
    assert summary['silent_drops_unknown'] is True


def test_left_out_report_is_recorded_hides_only():
    hidden = {
        'events': [{'title': 'Gala', 'child': 'Family',
                    'hidden_reason': 'oneshot_check'}],
        'actions': [
            {'task': 'Old packet', 'child': 'Mary',
             'hidden_reason': 'admin_manual'},
            {'task': 'Sale', 'child': '',
             'hidden_reason': 'marketing_sender'},
        ],
    }
    report = quality_os.left_out_report(hidden, days=2, email='a@b.com')
    assert report['recorded_hides_only'] is True
    assert report['includes_marketing'] is True
    assert report['summary']['hand'] == 1
    assert report['summary']['by_reason']['marketing_sender'] == 1
    assert report['summary']['by_reason']['admin_manual'] == 1
    assert any(i['hidden_reason'] == 'marketing_sender'
               for i in report['items'])
    assert 'recorded hides only' in report['caveat'].lower()


def test_hid_scoreboard_does_not_call_hand_hides_junk():
    lines = quality_os.hid_scoreboard_line([
        ('Betty', {'machine': 1, 'hand': 81}),
        ('Jordan', {'machine': 2, 'hand': 0}),
    ])
    blob = '\n'.join(lines)
    assert 'Hid 3 rows on its own' in blob
    assert '81 rows were hidden by hand' in blob
    assert 'junk' not in blob.lower()
    assert 'That should have been automatic' in blob


def test_record_writes_json_to_existing_table():
    db = MagicMock()
    ok = quality_os.record(
        db, 'u1', 'parent@example.com', 'wrong_kid', 'relabel', 'applied',
        extra={'title': 'Register Charlie'})
    assert ok is True
    kwargs = db.log_quality_event.call_args.kwargs
    assert kwargs['kind'] == 'auto_fixed'
    detail = json.loads(kwargs['detail'])
    assert detail['class'] == 'wrong_kid'
    assert detail['action'] == 'relabel'
    assert detail['surface'] == 'digest'


def test_record_check_flags_reports_systemic():
    db = MagicMock()
    n = quality_os.record_check_flags(
        db, 'u1', 'parent@example.com',
        [{'cls': 'systemic', 'action': 'report', 'title': 'whole briefing'}])
    assert n == 1
    detail = json.loads(db.log_quality_event.call_args.kwargs['detail'])
    assert detail['outcome'] == 'report_only'
    assert detail['action'] == 'report'


def test_record_check_flags_books_an_applied_demote_as_applied():
    """A demote marks a row so the subject pickers skip it — that is a
    thing we DID. apply_check_actions never stamps `_resolved` for it
    (there is nothing to resolve; the row is not hidden), so `demote`
    used to fall through to `refused`, and the flag's stated sunset
    condition reads this ledger."""
    db = MagicMock()
    n = quality_os.record_check_flags(
        db, 'u1', 'parent@example.com',
        [{'cls': 'uncertain', 'action': 'demote', 'title': 'Field Day'}])
    assert n == 1
    detail = json.loads(db.log_quality_event.call_args.kwargs['detail'])
    assert detail['outcome'] == 'applied'
    assert detail['action'] == 'demote'


def test_record_check_flags_carries_the_downgrade_reason():
    db = MagicMock()
    quality_os.record_check_flags(
        db, 'u1', 'parent@example.com',
        [{'cls': 'adult', 'action': 'report', 'title': 'Wine auction',
          'quote_unverified': True,
          'quote_downgrade_reason': 'no_quote'}])
    detail = json.loads(db.log_quality_event.call_args.kwargs['detail'])
    assert detail['quote_downgrade_reason'] == 'no_quote'


def test_quote_verify_run_splits_acted_from_each_reason():
    db = MagicMock()
    ok = quality_os.record_quote_verify_run(
        db, 'u1', 'parent@example.com',
        {'_check_quote_stats': {'acted': 4, 'no_quote': 9,
                                'not_in_evidence': 2}})
    assert ok is True
    detail = json.loads(db.log_quality_event.call_args.kwargs['detail'])
    assert detail['acted'] == 4
    assert detail['downgraded'] == 11
    assert detail['downgraded_no_quote'] == 9
    assert detail['downgraded_not_in_evidence'] == 2


def test_quote_verify_run_is_silent_when_nothing_was_ruled_on():
    db = MagicMock()
    assert quality_os.record_quote_verify_run(
        db, 'u1', 'p@example.com', {}) is False
    assert quality_os.record_quote_verify_run(
        db, 'u1', 'p@example.com',
        {'_check_quote_stats': {'acted': 0, 'no_quote': 0,
                                'not_in_evidence': 0}}) is False
    db.log_quality_event.assert_not_called()


def test_note_size_emergency_records_drop_decision():
    db = MagicMock()
    html = 'x' * 80090
    parsed = {'action_items': [
        {'task': f'Old {i}', '_conserved': True} for i in range(10)
    ]}
    decision = quality_os.note_size_emergency(
        db, 'u1', 'parent@example.com', html, parsed,
        today_iso='2026-08-18')
    assert decision['action'] == 'drop_leftovers'
    assert decision['hold'] is False
    db.log_quality_event.assert_called()
