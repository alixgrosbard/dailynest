"""GAP B: drop an action that merely RESTATES a same-email event
(digest_sender._v2_dedup_action_event_same_email).

Strict set-equality match. The 'must NOT merge' cases are the point: a newsletter
email shares one gmail_id across many items, and a distinct sub-task can share
words with an event — neither may be dropped.
"""
from digest_sender import DigestSender


def _run(actions, events, today='2026-05-01'):
    ds = DigestSender.__new__(DigestSender)  # bypass __init__ — pure-logic test
    return ds._v2_dedup_action_event_same_email(actions, events, today)


def _act(task, gid='E1', child='Family', deadline=''):
    return {'task': task, 'gmail_id': gid, 'child': child, 'deadline': deadline}


def _ev(title, gid='E1', child='Family', date='2026-06-01'):
    return {'title': title, 'gmail_id': gid, 'child': child, 'date': date}


def test_merges_true_restatement():
    # "Complete Selby bus contract by Jun 1" restates event "Selby bus contract"
    actions = [_act('Complete Selby bus contract by Jun 1', deadline='2026-06-01')]
    events = [_ev('Selby bus contract')]
    assert _run(actions, events) == []  # action dropped


def test_merges_when_action_has_no_deadline():
    actions = [_act('Submit the field trip form')]
    events = [_ev('Field trip form')]
    assert _run(actions, events) == []


def test_keeps_when_different_source_email():
    actions = [_act('Complete Selby bus contract', gid='E1', deadline='2026-06-01')]
    events = [_ev('Selby bus contract', gid='E2')]
    assert len(_run(actions, events)) == 1  # different emails -> keep both


def test_keeps_distinct_subtask_sharing_event_words():
    # same newsletter email; action is a DIFFERENT task that shares event words
    actions = [_act('Sign up to bring snacks for Spring Concert')]
    events = [_ev('Spring Concert')]
    assert len(_run(actions, events)) == 1  # extra core words -> not equal -> keep


def test_keeps_newsletter_siblings_same_email():
    actions = [_act('Order class pizza')]
    events = [_ev('Field Day')]
    assert len(_run(actions, events)) == 1  # disjoint cores -> keep both


def test_keeps_when_different_kid():
    actions = [_act('Complete permission slip', child='Jack', deadline='2026-06-01')]
    events = [_ev('Permission slip', child='Celina')]
    assert len(_run(actions, events)) == 1  # never merge across kids


def test_keeps_when_different_date():
    actions = [_act('Complete permission slip', deadline='2026-06-05')]
    events = [_ev('Permission slip', date='2026-06-01')]
    assert len(_run(actions, events)) == 1  # distinct dates -> keep both


def test_skips_bring_actions():
    # items_to_bring ("Bring: ...") have their own attach path — never touched here
    actions = [_act('Bring: snacks for Spring Concert')]
    events = [_ev('Spring Concert')]
    assert len(_run(actions, events)) == 1


def test_ignores_past_events():
    # an action matching only a PAST (non-rendering) event is kept
    actions = [_act('Complete permission slip', deadline='2026-04-01')]
    events = [_ev('Permission slip', date='2026-04-01')]  # before today=2026-05-01
    assert len(_run(actions, events)) == 1
