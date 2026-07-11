"""CLASS 5 (2026-07-10, anne.s.bruder spot-check): a cancellation event and its
companion action render as ONE card.

Anchor: a Story Time Chess thread produced an event 'Lesson cancelled' (Caroline,
Sun Jul 12) AND an action 'Confirm attendance for Sunday July 12th at 10:15'. They
rendered as two disconnected same-day rows. CLASS 5 folds the action under the
cancellation event (via _attached_actions, keeping its affordances).

This is the SAME-source SAME-kid companion case — distinct from the CLASS-3
cross-kid fold guard, which BLOCKS folding two DIFFERENT kids' distinct events. A
combined test asserts both hold together.

Flag CANCELLATION_COMPANION_FOLD, default OFF; the pass is a method on
DigestSender driven here on a bare instance.
"""
import os
import digest_sender as d


def _inst():
    return d.DigestSender.__new__(d.DigestSender)


def _event(title, kid, date='2026-07-12', thread='T1', src='E1'):
    return {'title': title, 'child': kid, 'date': date,
            'thread_id': thread, 'source_email_id': src}


def _action(task, kid, deadline='2026-07-12', thread='T1', src='E2'):
    return {'task': task, 'child': kid, 'deadline': deadline,
            'thread_id': thread, 'source_email_id': src}


def test_flag_off_is_noop():
    os.environ.pop('CANCELLATION_COMPANION_FOLD', None)
    inst = _inst()
    events = [_event('Lesson cancelled', 'Caroline')]
    actions = [_action('Confirm attendance for Sunday July 12th at 10:15', 'Caroline')]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert len(rem) == 1  # action NOT folded when flag off
    assert not evs[0].get('_attached_actions')


def test_anchor_folds_into_one_card(monkeypatch):
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [_event('Lesson cancelled', 'Caroline', thread='T1')]
    actions = [_action('Confirm attendance for Sunday July 12th at 10:15',
                       'Caroline', thread='T1')]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert rem == []                       # action removed from its own stream
    attached = evs[0].get('_attached_actions') or []
    assert len(attached) == 1
    assert attached[0]['task'].startswith('Confirm attendance')


def test_adjacent_day_folds(monkeypatch):
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [_event('Lesson cancelled', 'Caroline', date='2026-07-12')]
    actions = [_action('Confirm attendance', 'Caroline', deadline='2026-07-13')]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert rem == []
    assert len(evs[0].get('_attached_actions') or []) == 1


def test_unrelated_source_not_folded(monkeypatch):
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [_event('Lesson cancelled', 'Caroline', thread='T1', src='E1')]
    actions = [_action('Confirm attendance', 'Caroline', thread='T9', src='E9')]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert len(rem) == 1  # different thread + email -> stands alone
    assert not evs[0].get('_attached_actions')


def test_non_cancellation_event_not_a_target(monkeypatch):
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [_event('Chess lesson', 'Caroline', thread='T1')]  # no change verb
    actions = [_action('Confirm attendance', 'Caroline', thread='T1')]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert len(rem) == 1
    assert not evs[0].get('_attached_actions')


def test_distinct_kid_action_not_folded(monkeypatch):
    # Same source thread but the action is for a DIFFERENT kid -> never fold.
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [_event('Lesson cancelled', 'Caroline', thread='T1')]
    actions = [_action('Confirm attendance', 'Sam', thread='T1')]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert len(rem) == 1
    assert not evs[0].get('_attached_actions')


def test_class3_cross_kid_guard_still_holds_alongside(monkeypatch):
    # CLASS 5 folds same-kid companion actions; CLASS 3 still blocks folding two
    # DISTINCT kids' distinct events. They operate on different streams and don't
    # interfere: the cross-kid swim events stay separate.
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    from event_consolidation import _same_event, _registered_first_lowers
    kids = _registered_first_lowers([{'name': 'Caroline'}, {'name': 'Sam'}])
    a = {'title': 'Private swim lesson little pool', 'child': 'Caroline',
         'date': '2026-07-15', 'source_sender': 's@x.com', 'source_email_id': 'm'}
    b = {'title': 'Private swim lesson big pool', 'child': 'Sam',
         'date': '2026-07-15', 'source_sender': 's@x.com', 'source_email_id': 'm'}
    assert _same_event(a, b, kids) is False  # CLASS-3 guard blocks the cross-kid fold


def test_fail_open(monkeypatch):
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    # A malformed event (None title) must not raise.
    rem, evs = inst._v2_fold_cancellation_companion(
        [_action('x', 'Caroline')], [{'title': None, 'child': 'Caroline'}])
    assert isinstance(rem, list)
