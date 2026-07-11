"""CLASS 5 (2026-07-10, anne.s.bruder spot-check + founder follow-up): a
same-source EVENT and its companion ACTION render as ONE card.

GENERAL rule (not cancellation-specific): an action from the SAME source email as
an event, same/adjacent day, same kid, attaches to that event's card as its
action line when it shares a distinctive token, generically references the event
('the party'/'before class'), or the event is a cancellation the action confirms.

Two founder anchors, one rule:
  - party+waiver: 'Ada's Big Day! (Birthday Party ...)' + 'Fill out the venue
    waiver for the party ...' (generic reference).
  - cancellation+confirm: 'Lesson cancelled' + 'Confirm attendance ...' (chess).

MULTI-EVENT GUARD: with 2+ candidate events from one source, only a distinctive
token match decides — a generic-only reference never mis-attaches.

This is the SAME-source SAME-kid case — distinct from the CLASS-3 cross-kid fold
guard, which BLOCKS folding two DIFFERENT kids' distinct events. A combined test
asserts both hold together.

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


# ---- GENERAL same-source companion attach (founder follow-up) ---------------

def test_ada_party_waiver_folds_via_generic_reference(monkeypatch):
    # The Ada anchor: a party event + a waiver action from the SAME source email,
    # the action generically references 'the party' -> one card.
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [{'title': "Ada's Big Day! (Birthday Party at Complete Playground)",
               'child': 'Family', 'date': '2026-06-13', 'source_email_id': 'W1'}]
    actions = [{'task': 'Fill out the venue waiver for the party on Saturday',
                'child': 'Family', 'deadline': '2026-06-13', 'source_email_id': 'W1'}]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert rem == []
    assert len(evs[0].get('_attached_actions') or []) == 1


def test_distinctive_token_attaches_to_right_event(monkeypatch):
    # A multi-event newsletter: the action names 'Book Fair' -> attaches to the
    # Book Fair event, NOT the Spring Concert.
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [
        {'title': 'Spring Concert', 'child': 'Sam', 'date': '2026-06-13',
         'source_email_id': 'N1'},
        {'title': 'Book Fair', 'child': 'Sam', 'date': '2026-06-13',
         'source_email_id': 'N1'}]
    actions = [{'task': 'Volunteer at the Book Fair', 'child': 'Sam',
                'deadline': '2026-06-13', 'source_email_id': 'N1'}]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert rem == []
    assert not (evs[0].get('_attached_actions') or [])       # Spring Concert
    assert len(evs[1].get('_attached_actions') or []) == 1   # Book Fair


def test_multi_event_generic_only_ref_does_not_misattach(monkeypatch):
    # 2 candidate events, the action only GENERICALLY references 'the event' with
    # no distinctive token -> ambiguous -> attaches to NEITHER (stays standalone).
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [
        {'title': 'Spring Concert', 'child': 'Sam', 'date': '2026-06-13',
         'source_email_id': 'N1'},
        {'title': 'Book Fair', 'child': 'Sam', 'date': '2026-06-13',
         'source_email_id': 'N1'}]
    actions = [{'task': 'Bring cash for the event', 'child': 'Sam',
                'deadline': '2026-06-13', 'source_email_id': 'N1'}]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert len(rem) == 1
    assert not (evs[0].get('_attached_actions') or [])
    assert not (evs[1].get('_attached_actions') or [])


def test_standalone_action_no_source_event_unchanged(monkeypatch):
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    inst = _inst()
    events = [{'title': "Ada's Big Day", 'child': 'Family', 'date': '2026-06-13',
               'source_email_id': 'W1'}]
    actions = [{'task': 'Pay tuition', 'child': 'Sam', 'deadline': '2026-06-13',
                'source_email_id': 'OTHER'}]
    rem, evs = inst._v2_fold_cancellation_companion(actions, events)
    assert len(rem) == 1
    assert not (evs[0].get('_attached_actions') or [])


def test_attached_line_url_stripped_when_content_quality_on(monkeypatch):
    # Order-of-ops: attach first (CLASS 5), then the attached action line gets its
    # URL stripped (CLASS 6) when CONTENT_QUALITY_FIXES is on.
    monkeypatch.setenv('CANCELLATION_COMPANION_FOLD', '1')
    monkeypatch.setenv('CONTENT_QUALITY_FIXES', '1')
    inst = _inst()
    event = {'title': "Ada's Big Day (Birthday Party)", 'child': 'Family',
             'date': '2026-06-13', 'source_email_id': 'W1',
             '_attached_actions': [
                 {'task': 'Fill out the waiver for the party at '
                          'https://roller.app/s/xyz', 'deadline': '2026-06-13'}]}
    html = inst._v2_attached_actions_html(event)
    assert 'http' not in html
    assert 'Fill out the waiver for the party' in html
