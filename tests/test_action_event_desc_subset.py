"""_v2_dedup_action_event_same_email: description-aware SUBSET drop.

Live case (Alix 2026-06-02): a plain action "Coziest pajamas" rendered as its
own TODAY row right above its event "Pajama Party (Penultimate Day)" whose
description is "...send children in their coziest pajamas". The same-email dedup
only matched an action core EQUAL to the event TITLE, so it missed this: the
action's words live in the event's DESCRIPTION, not its title, and 'pajamas' !=
'pajama'.

Fix: also drop a same-email, same-kid, date-compatible action whose
(plural-normalized) word core is a SUBSET of the event's title+description core.
Provably safe -- the same gmail_id gate means a real task from a DIFFERENT email
is never dropped, and subset means the action says nothing the event doesn't.
"""
from digest_sender import DigestSender


def _ds():
    return DigestSender.__new__(DigestSender)


def _ev(title, kid, date, gmail_id, description=''):
    return {'title': title, 'child': kid, 'date': date, 'gmail_id': gmail_id,
            'description': description}


def _act(task, kid, deadline, gmail_id):
    return {'task': task, 'child': kid, 'deadline': deadline, 'gmail_id': gmail_id}


PAJAMA_DESC = ('Penultimate day of school pajama party - send children in '
               'their coziest pajamas')


def test_subset_action_dropped_via_description():
    """The exact live case: 'Coziest pajamas' is dropped (folded into its event)."""
    ds = _ds()
    actions = [_act('Coziest pajamas', 'Lucie', '2026-06-02', 'E1')]
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02', 'E1',
                  PAJAMA_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert kept == [], "subset-of-description action should be dropped"


def test_cross_email_action_kept():
    """Safety: a different source email is NEVER dropped (no cross-email merge)."""
    ds = _ds()
    actions = [_act('Coziest pajamas', 'Lucie', '2026-06-02', 'E2')]
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02', 'E1',
                  PAJAMA_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert len(kept) == 1, "different gmail_id must keep the action"


def test_extra_distinctive_word_kept():
    """Wrong-merge guard: an action with a word the event lacks is NOT a subset."""
    ds = _ds()
    actions = [_act('Coziest pajamas and slippers', 'Lucie', '2026-06-02', 'E1')]
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02', 'E1',
                  PAJAMA_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert len(kept) == 1, "'slippers' is not in the event -> keep the action"


def test_one_word_action_not_swallowed():
    """A single-word action can't be swallowed by a subset match."""
    ds = _ds()
    actions = [_act('Pajamas', 'Lucie', '2026-06-02', 'E1')]
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02', 'E1',
                  PAJAMA_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert len(kept) == 1


def test_different_kid_kept():
    """Never merge across kids."""
    ds = _ds()
    actions = [_act('Coziest pajamas', 'Jack', '2026-06-02', 'E1')]
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02', 'E1',
                  PAJAMA_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert len(kept) == 1


def test_existing_title_equality_still_drops():
    """Regression: the pre-existing exact-title-core restatement drop still works."""
    ds = _ds()
    actions = [_act('Complete Selby bus contract', 'Jack', '2026-06-02', 'E9')]
    events = [_ev('Selby bus contract', 'Jack', '2026-06-02', 'E9')]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert kept == []


def test_bring_prefixed_action_untouched():
    """'Bring:' actions are handled by the bring-attach path, not here."""
    ds = _ds()
    actions = [_act('Bring: Coziest pajamas', 'Lucie', '2026-06-02', 'E1')]
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02', 'E1',
                  PAJAMA_DESC)]
    kept = ds._v2_dedup_action_event_same_email(actions, events, '2026-06-02')
    assert len(kept) == 1, "bring-prefixed actions pass through untouched here"
