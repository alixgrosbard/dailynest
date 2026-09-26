"""The board sweep must work on the checkout it actually runs on.

Render deploys a ONE-COMMIT checkout. `fetch --unshallow` there does
nothing and reports no error, so from the day this feature shipped every
sweep logged `history: 1 -> 1 commits, shallow=True` and then
`moved 0 (0 cards, 0 log rows), left 341 alone` -- forever. A job that
says it keeps the boards true kept nothing true, and every status on both
boards has been set by hand.

These tests pin the shape of the fix: when git cannot answer, GitHub is
asked; when nobody can answer, nothing is flipped and it says so.
"""

import pytest

import board_sweep
import board_sweep_github as gh


DEPLOYED = 'a' * 40
LANDED = 'b' * 40
REVERTER = 'c' * 40


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gh, '_CACHE', {}, raising=False)
    gh.reset_call_budget()
    board_sweep._RESOLVED.clear()
    board_sweep._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    yield


def _no_git(monkeypatch):
    """A checkout that can answer nothing, which is Render's."""
    monkeypatch.setattr(board_sweep, '_git',
                        lambda *a, **k: (None, 'shallow checkout'))
    monkeypatch.setattr(board_sweep, '_is_shallow', lambda *a, **k: True)


def _github(monkeypatch, **answers):
    monkeypatch.setattr(gh, 'available', lambda: True)
    for name, value in answers.items():
        monkeypatch.setattr(gh, name, value)


def test_a_row_that_git_cannot_place_is_placed_by_github(monkeypatch):
    _no_git(monkeypatch)
    _github(monkeypatch, is_ancestor=lambda sha, dep: True)
    assert board_sweep.sha_liveness(LANDED, DEPLOYED) == 'live'


def test_a_commit_github_says_is_not_in_the_deploy_is_not_live(monkeypatch):
    _no_git(monkeypatch)
    _github(monkeypatch, is_ancestor=lambda sha, dep: False)
    assert board_sweep.sha_liveness(LANDED, DEPLOYED) == 'not_live'


def test_when_nobody_can_answer_the_row_is_left_alone(monkeypatch):
    _no_git(monkeypatch)
    monkeypatch.setattr(gh, 'available', lambda: False)
    assert board_sweep.sha_liveness(LANDED, DEPLOYED) == 'unknown'


def test_github_saying_it_does_not_know_is_never_read_as_not_live(monkeypatch):
    # The dangerous confusion: "we could not ask" must never become
    # "this work is not shipped".
    _no_git(monkeypatch)
    _github(monkeypatch, is_ancestor=lambda sha, dep: None)
    assert board_sweep.sha_liveness(LANDED, DEPLOYED) == 'unknown'


def test_git_answers_first_and_github_is_never_asked(monkeypatch):
    asked = []
    monkeypatch.setattr(board_sweep, 'is_ancestor', lambda *a, **k: True)
    _github(monkeypatch,
            is_ancestor=lambda *a: asked.append(a) or False)
    assert board_sweep.sha_liveness(LANDED, DEPLOYED) == 'live'
    assert asked == []


def test_a_card_is_placed_by_the_pull_request_it_names(monkeypatch):
    _no_git(monkeypatch)
    _github(monkeypatch,
            pr_landed_sha=lambda n: LANDED if int(n) == 500 else '',
            is_ancestor=lambda sha, dep: sha == LANDED,
            recent_commits=lambda dep, pages=2: [])
    verdict, detail = board_sweep.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/500', {}, DEPLOYED)
    assert verdict == 'live'
    assert LANDED[:7] in detail


def test_a_card_whose_pull_request_never_merged_is_not_live(monkeypatch):
    _no_git(monkeypatch)
    _github(monkeypatch, pr_landed_sha=lambda n: '')
    verdict, _ = board_sweep.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/777', {}, DEPLOYED)
    assert verdict == 'unknown'


def test_a_card_merged_after_this_deploy_says_so(monkeypatch):
    _no_git(monkeypatch)
    _github(monkeypatch,
            pr_landed_sha=lambda n: LANDED,
            is_ancestor=lambda sha, dep: False,
            recent_commits=lambda dep, pages=2: [])
    verdict, detail = board_sweep.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/501', {}, DEPLOYED)
    assert verdict == 'not_live'
    assert 'not in this deploy' in detail


def test_the_revert_guard_still_fires_on_a_shallow_checkout(monkeypatch):
    # Without this the guard reads every reverted commit as fine, which is
    # worse than no guard: the report still reads as though it ran.
    _no_git(monkeypatch)
    _github(
        monkeypatch,
        pr_landed_sha=lambda n: LANDED,
        is_ancestor=lambda sha, dep: True,
        resolve_commit=lambda sha: LANDED,
        recent_commits=lambda dep, pages=2: [
            (REVERTER, f'Revert the thing\n\nThis reverts commit {LANDED}.'),
        ])
    index = board_sweep.build_revert_index(DEPLOYED)
    assert index.get(LANDED) == REVERTER
    verdict, _ = board_sweep.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/500', {}, DEPLOYED,
        revert_index=index)
    assert verdict == 'reverted_later'


def test_a_short_sha_from_a_notion_row_still_resolves(monkeypatch):
    _no_git(monkeypatch)
    _github(monkeypatch, resolve_commit=lambda sha: LANDED,
            recent_commits=lambda dep, pages=2: [
                (REVERTER, f'Revert\n\nThis reverts commit {LANDED}.')])
    index = board_sweep.build_revert_index(DEPLOYED)
    assert board_sweep.reverted_in(LANDED[:7], DEPLOYED,
                                   revert_index=index) == REVERTER


def test_the_call_budget_bounds_a_bad_day(monkeypatch):
    calls = []
    monkeypatch.setattr(gh, 'token', lambda: 'tok')

    class _Resp:
        status_code = 200

        @staticmethod
        def json():
            return {'sha': LANDED}

    monkeypatch.setattr(gh.requests, 'get',
                        lambda *a, **k: calls.append(1) or _Resp())
    gh.reset_call_budget()
    for i in range(gh.MAX_CALLS_PER_SWEEP + 20):
        gh.resolve_commit(f'{i:040x}')
    assert len(calls) == gh.MAX_CALLS_PER_SWEEP


def test_a_rate_limited_answer_is_a_dont_know_not_a_no(monkeypatch):
    monkeypatch.setattr(gh, 'token', lambda: 'tok')

    class _Resp:
        status_code = 403

        @staticmethod
        def json():
            return {}

    monkeypatch.setattr(gh.requests, 'get', lambda *a, **k: _Resp())
    gh.reset_call_budget()
    assert gh.is_ancestor(LANDED, DEPLOYED) is None
    assert gh.resolve_commit(LANDED) == ''
    assert gh.pr_landed_sha(500) == ''


def test_a_network_failure_never_raises_into_the_sweep(monkeypatch):
    _no_git(monkeypatch)
    monkeypatch.setattr(gh, 'available', lambda: True)
    monkeypatch.setattr(gh, 'is_ancestor',
                        lambda *a: (_ for _ in ()).throw(RuntimeError('down')))
    assert board_sweep.sha_liveness(LANDED, DEPLOYED) == 'unknown'


def test_a_sweep_stuck_for_hours_tells_her_instead_of_retrying_silently(
        monkeypatch):
    # The first failure hid for a month behind a retry loop and one log
    # line. A job that cannot do its work has to say so.
    from datetime import datetime, timedelta, timezone

    sent = []
    monkeypatch.setattr('notifications.send_alert_email',
                        lambda subject, body, *a, **k: sent.append(
                            (subject, body)) or True)
    board_sweep._STUCK.update(
        {'first_seen': None, 'last_alert': None, 'reason': None})
    reason = ('could not read Cursor Tasks: Could not find database with ID: '
              'x. Make sure the relevant pages and databases are shared with '
              'your integration "DailyNest Chief of Staff".')

    # Minute one: nothing yet, it may still clear itself.
    assert board_sweep._alert_if_stuck(reason, DEPLOYED, 'now') is False
    assert sent == []

    # Hours later, still stuck: one note, and it names what to click.
    board_sweep._STUCK['first_seen'] = (
        datetime.now(timezone.utc) - timedelta(hours=9))
    assert board_sweep._alert_if_stuck(reason, DEPLOYED, 'now') is True
    assert len(sent) == 1
    assert 'Connections' in sent[0][1]

    # And it does not nag: the same failure is not mailed again today.
    assert board_sweep._alert_if_stuck(reason, DEPLOYED, 'now') is False
    assert len(sent) == 1


def test_a_broken_alert_never_stops_the_sweep(monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('mail down')))
    board_sweep._STUCK.update({
        'first_seen': datetime.now(timezone.utc) - timedelta(hours=9),
        'last_alert': None, 'reason': 'x'})
    assert board_sweep._alert_if_stuck('x', DEPLOYED, 'now') is False
