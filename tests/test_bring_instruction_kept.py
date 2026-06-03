"""Audit #24: a "bring/send/pack/wear X" to-do is an INSTRUCTION, not a
restatement, so it must NOT be dropped just because its words appear in a
same-email event's DESCRIPTION. A pure descriptive restatement (no action verb)
still drops.
"""
from digest_sender import DigestSender


def _ds():
    return DigestSender.__new__(DigestSender)


def _ev(title, kid, date, gid, description=''):
    return {'title': title, 'child': kid, 'date': date, 'gmail_id': gid,
            'description': description}


def _act(task, kid, deadline, gid):
    return {'task': task, 'child': kid, 'deadline': deadline, 'gmail_id': gid}


FIELD_DAY_DESC = "Field Day is June 13 — please bring water bottles and sunscreen."


def test_bring_instruction_not_dropped_by_description_overlap():
    ds = _ds()
    actions = [_act('Bring water bottles', 'Jack', '2026-06-13', 'E1')]
    events = [_ev('Field Day', 'Jack', '2026-06-13', 'E1', FIELD_DAY_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert len(kept) == 1, "an actionable 'bring' instruction must survive"


def test_pure_restatement_still_drops():
    # Regression: a non-instruction restatement whose words are in the
    # description still folds (the pajama case behavior is preserved).
    ds = _ds()
    desc = "Pajama party - send children in their coziest pajamas"
    actions = [_act('Coziest pajamas', 'Lucie', '2026-06-02', 'E2')]
    events = [_ev('Pajama Party', 'Lucie', '2026-06-02', 'E2', desc)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert kept == []
