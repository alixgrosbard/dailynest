"""The sweep reads the deployed history ONCE, not one question per row.

2026-09-30 deploy of 03821fed9b3e: `history=shallow`, then
`moved 1 (1 cards, 0 log rows), left 697 alone`. GITHUB_TOKEN was set (a
card moved), so the GitHub fallback worked -- for about thirty rows. Each
row cost one compare call, plus one more to expand its short SHA for the
revert guard, against a 60-call budget, and ~700 rows were waiting. Every
row after the budget ran out read "unknown" and stayed put.

The fix: one paged listing of `commits?sha=<deployed>` (about 42 pages for
~4,100 commits), and every row and card is placed against it with no
further calls.
"""

import hashlib

import pytest

import board_sweep
import board_sweep_github as gh


def _sha(n):
    return hashlib.sha1(str(n).encode()).hexdigest()


DEPLOYED = _sha(0xd)
# Newest first, as GitHub lists them. A merge on the first-parent spine,
# a branch commit under it, a revert, and the root.
MERGE = _sha(0xa1)
BRANCH = 'abc1234' + 'f' * 33
REVERTED = _sha(0xb2)
REVERTER = _sha(0xc3)
ROOT = _sha(0xe4)
OUTSIDE = '9' * 40  # merged after this deploy, or never on main

COMMITS = [
    (DEPLOYED, REVERTER, 'Merge pull request #549 from x/y'),
    (REVERTER, MERGE, f'Revert "thing"\n\nThis reverts commit {REVERTED}.'),
    (MERGE, REVERTED, 'Merge pull request #500 from x/z'),
    (BRANCH, REVERTED, 'Do the work'),
    (REVERTED, ROOT, 'Thing (#480)'),
    (ROOT, '', 'Initial commit'),
]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gh, '_CACHE', {}, raising=False)
    gh.reset_call_budget()
    board_sweep._RESOLVED.clear()
    board_sweep._DEPLOY_INDEX.clear()
    board_sweep._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    monkeypatch.setattr(board_sweep, '_git',
                        lambda *a, **k: (None, 'shallow checkout'))
    monkeypatch.setattr(board_sweep, '_is_shallow', lambda *a, **k: True)
    monkeypatch.setattr(gh, 'available', lambda: True)
    yield
    board_sweep._DEPLOY_INDEX.clear()


def _history(complete=True, commits=COMMITS):
    return lambda dep, max_pages=gh.HISTORY_MAX_PAGES: {
        'commits': list(commits), 'complete': complete, 'pages': 1,
        'why': None}


def _no_per_question_calls(monkeypatch):
    asked = []
    for name in ('is_ancestor', 'resolve_commit', 'pr_landed_sha',
                 'recent_commits'):
        monkeypatch.setattr(
            gh, name, lambda *a, _n=name: asked.append((_n, a)) or None)
    return asked


class _Notion:
    def __init__(self, cards, rows):
        self.boards = {board_sweep.CURSOR_TASKS_DB: cards,
                       board_sweep.PRODUCTION_LOG_DB: rows}
        self.writes = []

    def query_database_pages(self, db_id):
        return self.boards[db_id]

    def set_db_property(self, page_id, field, value, prop_type=None):
        self.writes.append((page_id, field, value))


def _row(i, commit, status='Merged'):
    return {'id': f'row{i}', 'url': f'u{i}', 'title': f'row {i}',
            'properties': {'Status': status, 'Commit': commit}}


# ------------------------------------------------------------ the index --

def test_a_backlog_of_hundreds_of_rows_costs_no_per_row_calls(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history())
    asked = _no_per_question_calls(monkeypatch)
    rows = [_row(i, f'{MERGE[:7]}, {BRANCH[:9]}') for i in range(700)]
    rows.append(_row(700, REVERTED[:7], status='Verifying'))
    notion = _Notion([], rows)

    result = board_sweep.sweep(notion, deployed=DEPLOYED, write=True,
                               max_writes=1000)

    # Every row whose SHAs are all live moved; the reverted one did not.
    assert len(result['rows']['moved']) == 700
    assert asked == []
    assert result['deploy_history'] == {'commits': 6, 'complete': True}
    assert result['rows']['left_by_verdict'] == {'reverted_later': 1}


def test_a_comma_separated_commit_field_is_read_like_a_plus(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history())
    _no_per_question_calls(monkeypatch)
    board_sweep.load_deploy_index(DEPLOYED)
    verdict, _ = board_sweep.commit_field_verdict(
        f'{MERGE[:7]},{BRANCH[:8]} (PR #500)', DEPLOYED)
    assert verdict == 'live'


def test_a_sha_missing_from_the_complete_history_is_for_a_person(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history())
    asked = _no_per_question_calls(monkeypatch)
    board_sweep.load_deploy_index(DEPLOYED)
    verdict, detail = board_sweep.commit_field_verdict(
        f'{MERGE[:7]} + {OUTSIDE[:7]}', DEPLOYED)
    assert verdict == 'not_in_history'
    assert OUTSIDE[:7] in detail
    assert asked == []


def test_a_partial_history_never_calls_a_missing_sha_not_live(monkeypatch):
    # The listing stopped early: a miss is "don't know", and the per-row
    # compare is still asked.
    monkeypatch.setattr(gh, 'deploy_history', _history(complete=False))
    monkeypatch.setattr(gh, 'is_ancestor', lambda sha, dep: None)
    board_sweep._DEPLOY_INDEX[DEPLOYED] = board_sweep.DeployIndex(
        DEPLOYED, COMMITS[:2], complete=False)
    assert board_sweep.sha_liveness(ROOT, DEPLOYED) == 'unknown'
    # A hit is still a hit, complete or not.
    assert board_sweep.sha_liveness(REVERTER[:8], DEPLOYED) == 'live'


def test_an_ambiguous_short_sha_is_never_guessed(monkeypatch):
    twins = COMMITS + [('abc1234' + '0' * 33, ROOT, 'other')]
    monkeypatch.setattr(gh, 'is_ancestor', lambda sha, dep: None)
    board_sweep._DEPLOY_INDEX[DEPLOYED] = board_sweep.DeployIndex(
        DEPLOYED, twins, complete=True)
    assert board_sweep.sha_liveness('abc1234', DEPLOYED) == 'unknown'
    assert board_sweep.sha_liveness(BRANCH[:12], DEPLOYED) == 'live'


def test_rows_with_no_sha_are_listed_not_guessed(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history())
    _no_per_question_calls(monkeypatch)
    rows = [_row(1, 'manual SQL'), _row(2, '(see templates/home_v4.html)'),
            _row(3, 'shipped 2026-05-13'), _row(4, MERGE[:7])]
    notion = _Notion([], rows)
    result = board_sweep.sweep(notion, deployed=DEPLOYED, write=True)
    assert [m['name'] for m in result['rows']['moved']] == ['row 4']
    assert result['rows']['left_by_verdict'] == {'no_commit': 3}
    assert notion.writes == [('row4', 'Status', 'Live')]


def test_cards_are_placed_from_the_first_parent_spine(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history())
    asked = _no_per_question_calls(monkeypatch)
    card = {'id': 'c1', 'url': 'cu', 'title': 'card',
            'properties': {
                'Where it is': 'Merged',
                'Link': 'https://github.com/alixgrosbard/dailynest/pull/500'}}
    notion = _Notion([card], [])
    result = board_sweep.sweep(notion, deployed=DEPLOYED, write=False)
    assert [c['name'] for c in result['cards']['moved']] == ['card']
    assert asked == []


def test_the_revert_guard_reads_the_whole_history(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history())
    _no_per_question_calls(monkeypatch)
    board_sweep.load_deploy_index(DEPLOYED)
    index = board_sweep.build_revert_index(DEPLOYED)
    assert index == {REVERTED: REVERTER}
    verdict, _ = board_sweep.commit_field_verdict(
        REVERTED[:7], DEPLOYED, revert_index=index)
    assert verdict == 'reverted_later'


def test_no_history_falls_back_to_the_old_per_question_path(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', lambda *a, **k: None)
    monkeypatch.setattr(gh, 'is_ancestor', lambda sha, dep: True)
    assert board_sweep.load_deploy_index(DEPLOYED) is None
    assert board_sweep.sha_liveness(MERGE, DEPLOYED) == 'live'


def test_a_listing_that_does_not_start_at_the_deploy_is_refused(monkeypatch):
    monkeypatch.setattr(gh, 'deploy_history', _history(commits=COMMITS[1:]))
    assert board_sweep.load_deploy_index(DEPLOYED) is None


def test_a_card_moved_in_the_sweep_still_matches_the_card_field():
    assert board_sweep.CARD_FIELD == 'Where it is'


# ----------------------------------------------------- the GitHub listing --

class _Resp:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data

    def json(self):
        return self._data


def _page(shas):
    return [{'sha': s, 'parents': [{'sha': 'p' + s[1:]}],
             'commit': {'message': f'msg {s[:7]}'}} for s in shas]


def test_the_listing_pages_to_the_root_outside_the_question_budget(
        monkeypatch):
    monkeypatch.setattr(gh, 'token', lambda: 'tok')
    all_shas = [_sha(i + 1) for i in range(250)]
    urls = []

    def fake_get(url, **k):
        urls.append(url)
        page = int(url.rsplit('page=', 1)[1])
        return _Resp(200, _page(all_shas[(page - 1) * 100:page * 100]))

    monkeypatch.setattr(gh.requests, 'get', fake_get)
    gh._CALLS['n'] = gh.MAX_CALLS_PER_SWEEP  # question budget already spent
    got = gh.deploy_history(all_shas[0])
    assert got['complete'] is True
    assert len(got['commits']) == 250
    assert len(urls) == 3
    # Cached for the process once complete.
    assert gh.deploy_history(all_shas[0]) is got
    assert len(urls) == 3


def test_a_failed_page_is_a_partial_answer_and_is_not_cached(monkeypatch):
    monkeypatch.setattr(gh, 'token', lambda: 'tok')
    first = [_sha(i + 1) for i in range(100)]

    def fake_get(url, **k):
        if url.endswith('page=1'):
            return _Resp(200, _page(first))
        return _Resp(502, None)

    monkeypatch.setattr(gh.requests, 'get', fake_get)
    got = gh.deploy_history(first[0])
    assert got['complete'] is False
    assert len(got['commits']) == 100
    assert ('history', first[0]) not in gh._CACHE


def test_the_listing_stops_at_its_page_cap(monkeypatch):
    monkeypatch.setattr(gh, 'token', lambda: 'tok')
    monkeypatch.setattr(
        gh.requests, 'get',
        lambda url, **k: _Resp(200, _page([_sha(i + 1) for i in range(100)])))
    got = gh.deploy_history(_sha(1), max_pages=3)
    assert got['complete'] is False
    assert 'cap' in got['why']


def test_no_token_means_no_history(monkeypatch):
    monkeypatch.setattr(gh, 'token', lambda: '')
    assert gh.deploy_history(_sha(1)) is None
