"""Re-worded duplicate to-dos must collapse in the FINAL render (2026-06-05).

The bucket-stage fuzzy dedup (_v2_dedup_actions) already collapses re-worded
duplicates, but the today-safety-net + completeness floor re-query the durable
store and force-add actions back using an EXACT-key check -- so a fuzzy duplicate
(same task, re-worded) it had collapsed could be re-added. The fix re-applies
_v2_dedup_actions on the final action lists. This locks the real case (founder
2026-06-05): two 'Call Ramapo Camp ... Aussie Paul ... transportation' to-dos.
"""
from digest_sender import DigestSender


def _s():
    return DigestSender.__new__(DigestSender)


def test_reworded_callback_todos_collapse():
    s = _s()
    a = "Call Ramapo Camp (Aussie Paul) back at 845-356-6440 regarding transportation details"
    b = "Call Ramapo Camp's Aussie Paul back at 845-356-6440 regarding transportation"
    out = s._v2_dedup_actions([{'task': a, 'child': 'Lucie'},
                               {'task': b, 'child': 'Lucie'}])
    assert len(out) == 1


def test_dedup_actions_is_idempotent():
    # Re-running on an already-deduped list is a no-op (safe to apply at final stage).
    s = _s()
    items = [{'task': 'Pay camp deposit by Friday', 'child': 'Jack'},
             {'task': 'Sign the field-trip permission slip', 'child': 'Lucie'}]
    once = s._v2_dedup_actions(items)
    twice = s._v2_dedup_actions(once)
    assert [x['task'] for x in once] == [x['task'] for x in twice] == \
        [x['task'] for x in items]


def test_distinct_callbacks_not_collapsed():
    # Two genuinely different camps' callbacks must NOT collapse.
    s = _s()
    a = "Call Ramapo Camp's Aussie Paul back at 845-356-6440 regarding transportation"
    b = "Call Hampton Camp's office back at 631-555-0100 regarding the bus"
    out = s._v2_dedup_actions([{'task': a, 'child': 'Lucie'},
                               {'task': b, 'child': 'Jack'}])
    assert len(out) == 2
