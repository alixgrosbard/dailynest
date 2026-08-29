"""SHADOW A/B + the flip plan — test the switch before a customer does.

Founder 2026-08-27: "customers shouldn't be testing ground" and "I'm not
understanding when to flip what."

The A/B checks ONE already-written briefing twice — switches off, then
on — and diffs what the checker did. The writer is held identical, so
any difference is the switch's doing. Nothing is sent, nothing is
persisted.

The properties under test are the honesty ones: a failed run never reads
as "no change", losing a row and stopping an unproven action never
cancel out, and the environment is left exactly as it was found.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flag_rollout
import shadow_flag_ab as ab


def _flag(kind, idx, action, title='Row', cls='adult'):
    return {'kind': kind, 'idx': idx, 'action': action, 'title': title,
            'cls': cls, 'reason': 'because'}


# ---- the diff, split by direction ----

def test_new_hide_is_the_risk_number():
    """A row the new config would hide that today's would not. This is
    what a parent could lose."""
    d = ab.diff_findings([], [_flag('event', 0, 'hide', 'Picture day')])
    assert d['risk_count'] == 1
    assert d['newly_acted'][0]['title'] == 'Picture day'
    assert d['identical'] is False


def test_stopping_an_unproven_action_is_counted_apart_not_netted():
    """quote-verify EXISTS to stop unproven actions. If that were summed
    with new hides, a run that lost one row and saved another would look
    unchanged."""
    d = ab.diff_findings(
        [_flag('event', 0, 'hide', 'Old'), _flag('action', 1, 'hide', 'B')],
        [_flag('action', 1, 'hide', 'B'), _flag('event', 2, 'hide', 'New')])
    assert d['risk_count'] == 1
    assert len(d['no_longer_acted']) == 1
    assert d['newly_acted'][0]['title'] == 'New'
    assert d['no_longer_acted'][0]['title'] == 'Old'


def test_changed_action_on_the_same_row_is_its_own_class():
    d = ab.diff_findings([_flag('event', 0, 'hide')],
                         [_flag('event', 0, 'undate')])
    assert d['changed_action'][0]['from'] == 'hide'
    assert d['changed_action'][0]['to'] == 'undate'
    assert d['risk_count'] == 0


def test_report_and_demote_are_not_acting():
    """Neither changes what a parent can see: report does nothing, demote
    leaves the row in the letter."""
    d = ab.diff_findings([], [_flag('event', 0, 'report'),
                              _flag('event', 1, 'demote')])
    assert d['identical'] is True
    assert d['acted_on'] == 0


def test_same_findings_both_sides_is_identical():
    same = [_flag('event', 0, 'hide')]
    assert ab.diff_findings(list(same), list(same))['identical'] is True


# ---- running it ----

def _fake_run_check(seen):
    """Reads the flag the way real run_check does — through the module
    helper, not os.environ. The first version of this read the
    environment directly, which quietly stopped exercising the harness
    once the forcing moved to thread-locals."""
    import oneshot_digest as od

    def _rc(parsed, children, today_iso, client, model, user_id=None,
            force_rubric=False, emails=None, **kw):
        on = od.check_row_evidence_enabled()
        seen.append(on)
        return ([_flag('event', 0, 'hide', 'Field Day')] if on else [])
    return _rc


def test_ab_runs_both_sides_and_never_touches_the_environment(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', 'sentinel')
    monkeypatch.delenv('CHECK_QUOTE_VERIFY', raising=False)
    seen = []
    out = ab.run_ab({}, [], '2026-08-27', object(), 'm',
                    run_check=_fake_run_check(seen))
    assert seen == [False, True]           # off first, then on
    assert out['risk_count'] == 1
    assert out['conclusive'] is True
    # os.environ was never written at all — not set-and-restored, never
    # touched. The sentinel is a value no flag reader would accept, so
    # if the harness had round-tripped through the environment this
    # would read '1' or be missing.
    assert os.environ['CHECK_ROW_EVIDENCE'] == 'sentinel'
    assert 'CHECK_QUOTE_VERIFY' not in os.environ


def test_the_ab_cannot_reach_another_thread(monkeypatch):
    """The bug Cursor's security review caught: os.environ is
    process-global, digests run in daemon threads inside the same
    gunicorn worker, and these flags are read at call time — so an A/B
    on the admin thread could flip a flag out from under a real
    customer's letter mid-write.

    While this thread is forced ON, another thread must still see the
    DEPLOYED value. A measurement tool must not change what it is
    measuring, let alone someone else's mail.
    """
    import threading
    import oneshot_digest as od

    monkeypatch.delenv('CHECK_ROW_EVIDENCE', raising=False)  # deployed = off
    seen_by_other = []
    inside = threading.Event()
    release = threading.Event()

    def _other():
        inside.wait(5)
        seen_by_other.append(od.check_row_evidence_enabled())
        release.set()

    t = threading.Thread(target=_other, daemon=True)
    t.start()
    with od.forced_flags({'CHECK_ROW_EVIDENCE': True}):
        assert od.check_row_evidence_enabled() is True   # forced HERE
        inside.set()
        release.wait(5)
    t.join(5)

    assert seen_by_other == [False], (
        'a concurrent digest thread saw the A/B\'s forced flag')
    # And this thread is back to the deployed value afterwards.
    assert od.check_row_evidence_enabled() is False


def test_a_crash_is_inconclusive_never_no_change():
    """An empty finding list from a crashed run must not read as 'the
    switch changed nothing'."""
    def _boom(*a, **k):
        raise RuntimeError('model down')
    out = ab.run_ab({}, [], '2026-08-27', object(), 'm', run_check=_boom)
    assert out['conclusive'] is False
    assert out['identical'] is True          # literally no findings...
    assert out['on_error'] and out['off_error']   # ...but we say why


def test_summary_gate_refuses_to_pass_on_an_inconclusive_run():
    good = {'conclusive': True, 'risk_count': 0, 'identical': True}
    bad = {'conclusive': False, 'risk_count': 0}
    assert ab.summarize([good])['safe_to_flip'] is True
    assert ab.summarize([good, bad])['safe_to_flip'] is False
    assert ab.summarize([])['safe_to_flip'] is False


def test_summary_gate_fails_when_any_row_would_newly_disappear():
    risky = {'conclusive': True, 'risk_count': 1,
             'newly_acted': [{'title': 'Picture day'}]}
    s = ab.summarize([risky])
    assert s['safe_to_flip'] is False
    assert s['rows_newly_acted'] == 1


def test_ab_sends_nothing():
    out = ab.run_ab({}, [], '2026-08-27', object(), 'm',
                    run_check=lambda *a, **k: [])
    assert out['sends_nothing'] is True


# ---- the flip plan ----

def test_plan_is_ordered_and_first_step_is_evidence():
    assert [s['flag'] for s in flag_rollout.ROLLOUT] == [
        'CHECK_ROW_EVIDENCE', 'CHECK_QUOTE_VERIFY', 'CHECK_UNCERTAIN_CLASS']


def test_nothing_on_and_no_evidence_means_nothing_is_ready():
    """Bug fixed 2026-08-28 (Codex review): with zero evidence, the first
    step used to report 'ready' just because nothing blocked it — the
    absence of a blocker was read as proof of readiness. It must report
    'unknown' until its own gate ('the code is deployed, /health matches
    main') is actually confirmed."""
    rows = {r['flag']: r for r in flag_rollout.status(env={})}
    assert rows['CHECK_ROW_EVIDENCE']['state'] == 'unknown'
    assert flag_rollout.next_step(env={}) is None


def test_confirming_the_first_steps_own_gate_makes_it_ready():
    ev = {'CHECK_ROW_EVIDENCE': {'gate_confirmed': True}}
    nxt = flag_rollout.next_step(env={}, evidence=ev)
    assert nxt['flag'] == 'CHECK_ROW_EVIDENCE'


def test_step_two_is_blocked_until_step_one_has_a_clean_cycle():
    """The live state today: evidence on, no cycle recorded yet."""
    env = {'CHECK_ROW_EVIDENCE': '1'}
    rows = {r['flag']: r for r in flag_rollout.status(env=env)}
    assert rows['CHECK_ROW_EVIDENCE']['state'] == 'on'
    assert rows['CHECK_QUOTE_VERIFY']['state'] != 'ready'
    assert flag_rollout.next_step(env=env) is None


def test_a_recorded_clean_cycle_promotes_the_next_step():
    env = {'CHECK_ROW_EVIDENCE': '1'}
    ev = {'CHECK_ROW_EVIDENCE': {'clean_cycles': 1}}
    nxt = flag_rollout.next_step(env=env, evidence=ev)
    assert nxt['flag'] == 'CHECK_QUOTE_VERIFY'


def test_we_never_assume_our_own_readiness():
    """A gate we cannot evaluate reports unknown, never ready."""
    env = {'CHECK_ROW_EVIDENCE': '1'}
    rows = {r['flag']: r for r in flag_rollout.status(env=env)}
    assert rows['CHECK_UNCERTAIN_CLASS']['state'] in ('blocked', 'unknown')


def test_every_step_says_what_to_watch_and_how_to_undo():
    for step in flag_rollout.ROLLOUT:
        assert step['watch'].strip()
        assert step['rollback'].strip()
        assert step['gate'].strip()


def test_plain_text_names_the_next_move():
    ev = {'CHECK_ROW_EVIDENCE': {'gate_confirmed': True}}
    text = flag_rollout.render_plain(env={}, evidence=ev)
    assert 'NEXT: CHECK_ROW_EVIDENCE' in text
    assert 'Undo:' in text


def test_plain_text_with_no_evidence_asks_for_a_read_not_a_flip():
    text = flag_rollout.render_plain(env={})
    assert 'NEXT: nothing' in text
    assert 'needs a read' in text
