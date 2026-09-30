"""The board sweep: what it flips, and everything it refuses to flip.

The sweep's only way to be harmful is a confident wrong answer, so most
of what is pinned here is the refusals. A real throwaway git repo is
built for the ancestry tests -- mocking `git merge-base` would test the
mock, and ancestry is the whole claim this module makes.
"""

import json
import os
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import board_sweep as bs  # noqa: E402


# ----------------------------------------------------------- a real repo ---

def _run(args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True,
                   env=dict(os.environ,
                            GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t',
                            GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t'))


def _commit(cwd, subject, body=''):
    path = os.path.join(cwd, 'f.txt')
    with open(path, 'a') as fh:
        fh.write(subject + '\n')
    _run(['git', 'add', '.'], cwd)
    msg = subject + (('\n\n' + body) if body else '')
    _run(['git', 'commit', '-m', msg], cwd)
    out = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=cwd,
                         capture_output=True, text=True)
    return out.stdout.strip()


@pytest.fixture
def repo():
    """main: A -> B(squash PR #7) -> C(merge PR #8) -> D, plus an
    unmerged branch commit E that exists but is not on main."""
    d = tempfile.mkdtemp()
    _run(['git', 'init', '-q', '-b', 'main'], d)
    shas = {}
    shas['A'] = _commit(d, 'first commit')
    shas['B'] = _commit(d, 'Do a useful thing (#7)')
    # A merge-shaped subject is all `build_pr_index` reads, so a plain
    # commit carrying that subject exercises the same path.
    shas['C'] = _commit(d, 'Merge pull request #8 from alix/branch')
    shas['D'] = _commit(d, 'deploy head')
    _run(['git', 'checkout', '-q', '-b', 'side'], d)
    shas['E'] = _commit(d, 'not merged anywhere (#9)')
    _run(['git', 'checkout', '-q', 'main'], d)
    shas['dir'] = d
    return shas


# ------------------------------------------------------------- ancestry ---

def test_a_commit_in_the_deploy_reads_live(repo):
    assert bs.sha_liveness(repo['B'], repo['D'], repo['dir']) == 'live'


def test_a_commit_after_the_deploy_is_not_live(repo):
    # Deploy is B; C and D landed later.
    assert bs.sha_liveness(repo['D'], repo['B'], repo['dir']) == 'not_live'


def test_a_commit_the_repo_cannot_resolve_is_unknown_not_not_live(repo):
    """The distinction the shallow-checkout case turns on.

    On Render an old-but-live commit is simply absent from a shallow
    graph. Reading that absence as 'not live' would leave a row at
    Verifying forever while claiming to have judged it.
    """
    assert bs.sha_liveness('deadbee', repo['D'], repo['dir']) == 'unknown'


def test_short_shas_resolve(repo):
    assert bs.sha_liveness(repo['B'][:7], repo['D'], repo['dir']) == 'live'


# ------------------------------------------------- Production Log rows ---

def test_row_is_live_only_when_every_recorded_commit_is(repo):
    both = f"{repo['A']} + {repo['B']}"
    assert bs.commit_field_verdict(both, repo['D'], repo['dir'])[0] == 'live'


def test_one_undeployed_commit_holds_the_whole_row(repo):
    """A row records the several commits one change took. Half on the
    site is not Verified."""
    mixed = f"{repo['A']} + {repo['D']}"
    verdict, why = bs.commit_field_verdict(mixed, repo['B'], repo['dir'])
    assert verdict == 'not_live'
    assert repo['D'][:7] in why


def test_one_unresolvable_commit_holds_the_whole_row(repo):
    """The unresolvable one could be the half that never shipped."""
    mixed = f"{repo['B']} + cafebabe1"
    assert bs.commit_field_verdict(mixed, repo['D'], repo['dir'])[0] == 'unknown'


def test_a_row_with_no_commit_code_is_left_alone(repo):
    for text in ('n/a (no code change)', 'settings only: fleet switch',
                 '', None, 'env change only'):
        assert bs.commit_field_verdict(text, repo['D'], repo['dir'])[0] == \
            'no_commit'


def test_real_commit_field_shapes_parse(repo):
    assert bs.shas_in_commit_field('a92c700 + 859c75d (PR #192)') == \
        ['a92c700', '859c75d']
    assert bs.shas_in_commit_field('n/a (no code change)') == []
    # A PR number must never be read as a commit.
    assert bs.shas_in_commit_field('PR #294 only') == []
    # Order preserved, duplicates collapsed.
    assert bs.shas_in_commit_field('abc1234 + abc1234 + def5678') == \
        ['abc1234', 'def5678']


def test_a_reverted_commit_is_not_verified(repo):
    """In the deploy and still doing something are different questions."""
    d = repo['dir']
    _commit(d, 'Revert the useful thing',
            f"This reverts commit {repo['B']}.")
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=d,
                          capture_output=True, text=True).stdout.strip()
    verdict, why = bs.commit_field_verdict(repo['B'], head, d)
    assert verdict == 'reverted_later'
    assert 'person' in why


def test_the_revert_index_agrees_with_asking_one_commit_at_a_time(repo):
    """The index exists only to save several hundred git calls on a
    backlog sweep. If the two paths could disagree it would be a second
    opinion, not a cache."""
    d = repo['dir']
    _commit(d, 'Revert the useful thing',
            f"This reverts commit {repo['B']}.")
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=d,
                          capture_output=True, text=True).stdout.strip()
    index = bs.build_revert_index(head, d)
    for key in ('A', 'B', 'C'):
        one_at_a_time = bs.reverted_in(repo[key], head, d)
        from_index = bs.reverted_in(repo[key], head, d, revert_index=index)
        assert one_at_a_time == from_index, key
    assert index.get(repo['B'].lower())
    assert repo['A'].lower() not in index


def test_a_short_sha_is_matched_against_the_revert_index(repo):
    """Rows record 7-character SHAs; reverts name the full 40."""
    d = repo['dir']
    _commit(d, 'Revert it', f"This reverts commit {repo['B']}.")
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=d,
                          capture_output=True, text=True).stdout.strip()
    index = bs.build_revert_index(head, d)
    assert bs.reverted_in(repo['B'][:7], head, d, revert_index=index)


def test_a_revert_is_seen_when_the_line_is_not_first_in_the_body(repo):
    """A commit body is multi-line, and a real revert often explains
    itself before it names what it undid."""
    d = repo['dir']
    body = ('Backing this out for now, it broke the evening letter.\n\n'
            f"This reverts commit {repo['B']}.\n")
    _commit(d, 'Revert the useful thing', body)
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=d,
                          capture_output=True, text=True).stdout.strip()
    assert bs.build_revert_index(head, d).get(repo['B'].lower())
    assert bs.commit_field_verdict(repo['B'], head, d)[0] == 'reverted_later'


def test_an_unresolvable_sha_is_not_cached_as_missing(repo):
    """A shallow checkout can be deepened mid-run, so a miss must stay
    open. Caching it would freeze a live row at Verifying forever."""
    bs._RESOLVED.clear()
    assert bs.resolve_commit('deadbee', repo['dir']) == ''
    assert not any(k[1] == 'deadbee' for k in bs._RESOLVED)
    # A hit is remembered.
    assert bs.resolve_commit(repo['B'], repo['dir']) == repo['B'].lower()
    assert (repo['dir'], repo['B'].lower()) in bs._RESOLVED


# --------------------------------------------------- Cursor Tasks cards ---

def test_pr_number_is_read_only_from_a_pull_request_link():
    n = bs.pr_number_from_link
    assert n('https://github.com/alixgrosbard/dailynest/pull/490') == 490
    assert n('https://github.com/alixgrosbard/dailynest/pull/490/files') == 490
    assert n('https://github.com/alixgrosbard/dailynest/issues/490') is None
    assert n('https://app.notion.com/p/abc') is None
    assert n('') is None
    assert n(None) is None


def test_both_landing_shapes_are_indexed(repo):
    index, why = bs.build_pr_index('main', repo['dir'])
    assert why is None
    assert index[7] == [repo['B'].lower()]   # squash
    assert index[8] == [repo['C'].lower()]   # merge commit


def test_a_revert_claims_its_own_pr_not_the_one_it_undid():
    assert bs._pr_in_subject('Revert "Do a thing (#482)" (#500)') == 500
    assert bs._pr_in_subject('Merge pull request #490 from alix/x') == 490
    assert bs._pr_in_subject('Do a thing (#482)') == 482
    assert bs._pr_in_subject('Mentions #482 in passing') is None
    assert bs._pr_in_subject('Merge pull request #4901 from x') == 4901


def test_card_with_no_pr_link_is_left_alone(repo):
    index, _ = bs.build_pr_index('main', repo['dir'])
    for link in ('', None, 'https://app.notion.com/p/x'):
        assert bs.card_verdict(link, index, repo['D'], repo['dir'])[0] == \
            'no_pr_link'


def test_card_for_an_unmerged_pr_is_unknown_never_moved(repo):
    """PR #9 is on a side branch, so it is on no main subject at all."""
    live, _ = bs.build_pr_index(repo['D'], repo['dir'])
    main, _ = bs.build_pr_index('main', repo['dir'])
    verdict, _ = bs.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/9',
        live, repo['D'], repo['dir'], main_index=main)
    assert verdict == 'unknown'


def test_card_for_a_pr_merged_after_the_deploy_is_not_live(repo):
    """The case the whole batched-deploy world turns on.

    Deploy is A; PR #7 landed as B, after it. The card is merged and
    genuinely waiting to ship, so it must stay where it is -- and it must
    say so, rather than reading as a PR we could not place.
    """
    live, _ = bs.build_pr_index(repo['A'], repo['dir'])
    main, _ = bs.build_pr_index('main', repo['dir'])
    verdict, why = bs.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/7',
        live, repo['A'], repo['dir'], main_index=main)
    assert verdict == 'not_live'
    assert 'not in this deploy' in why


def test_without_the_main_ref_an_undeployed_pr_still_never_moves(repo):
    """The network half is colour. Losing it may cost a word in the
    report; it may never turn a not-live card into a flip."""
    live, _ = bs.build_pr_index(repo['A'], repo['dir'])
    verdict, _ = bs.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/7',
        live, repo['A'], repo['dir'], main_index=None)
    assert verdict == 'unknown'


def test_two_commits_claiming_one_pr_is_ambiguous(repo):
    """Really happens here: PRs 30 and 251 are each claimed twice on main."""
    index, _ = bs.build_pr_index('main', repo['dir'])
    index[7] = [repo['A'].lower(), repo['B'].lower()]
    verdict, why = bs.card_verdict(
        'https://github.com/alixgrosbard/dailynest/pull/7',
        index, repo['D'], repo['dir'])
    assert verdict == 'ambiguous'
    assert '2 commits' in why


def test_an_index_failure_is_never_an_empty_index(repo):
    index, why = bs.build_pr_index('no-such-branch', repo['dir'])
    assert index is None and why
    # An outage must not be mistaken for "no PRs landed", which would
    # call every card unknown and look like a clean, careful run.


# ------------------------------------------------------------- sweeping ---

class FakeNotion:
    """Records every write so the tests can assert on what was touched."""

    def __init__(self, cards=None, rows=None, fail_on=None):
        self._cards = cards or []
        self._rows = rows or []
        self.writes = []
        self.fail_on = fail_on or set()

    def query_database_pages(self, db):
        if db == bs.CURSOR_TASKS_DB:
            return self._cards
        if db == bs.PRODUCTION_LOG_DB:
            return self._rows
        raise AssertionError(f'swept a database it has no business in: {db}')

    def set_db_property(self, page_id, name, value, prop_type='select'):
        if page_id in self.fail_on:
            raise RuntimeError('notion said no')
        self.writes.append((page_id, name, value))
        for coll in (self._cards, self._rows):
            for page in coll:
                if page['id'] == page_id:
                    page['properties'][name] = value


def _card(pid, where, link, name='a card'):
    return {'id': pid, 'url': f'u/{pid}', 'title': name,
            'properties': {bs.CARD_FIELD: where, 'Link': link, 'Name': name}}


def _row(pid, status, commit, name='a row'):
    return {'id': pid, 'url': f'u/{pid}', 'title': name,
            'properties': {bs.ROW_FIELD: status, 'Commit': commit,
                           'What': name}}


PR7 = 'https://github.com/alixgrosbard/dailynest/pull/7'


def test_sweep_moves_only_what_the_deploy_proves(repo):
    client = FakeNotion(
        cards=[_card('c1', bs.CARD_FROM, PR7, 'proven card'),
               _card('c2', bs.CARD_FROM, '', 'no link card')],
        rows=[_row('r1', bs.ROW_FROM, repo['B'], 'proven row'),
              _row('r2', bs.ROW_FROM, 'n/a', 'no commit row')])
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')
    assert out['ok'], out.get('reason')
    assert client.writes == [('c1', bs.CARD_FIELD, bs.CARD_TO),
                             ('r1', bs.ROW_FIELD, bs.ROW_TO)]
    assert [x['name'] for x in out['cards']['left']] == ['no link card']
    assert [x['name'] for x in out['rows']['left']] == ['no commit row']


def test_the_board_labels_are_merged_and_live():
    """Founder 2026-09-23: "just say Merged, Live"."""
    assert (bs.CARD_FROM, bs.CARD_TO) == ('Merged', 'Live')


def test_a_card_still_wearing_the_old_label_is_moved_to_live(repo):
    """A session on older instructions can still write the old wording."""
    client = FakeNotion(
        cards=[_card('c1', 'Merged — waiting to ship', PR7, 'old label')],
        rows=[])
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')
    assert out['ok'], out.get('reason')
    assert client.writes == [('c1', bs.CARD_FIELD, 'Live')]


def test_a_dry_run_writes_nothing_but_names_every_flip(repo):
    client = FakeNotion(cards=[_card('c1', bs.CARD_FROM, PR7)],
                        rows=[_row('r1', bs.ROW_FROM, repo['B'])])
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=False, branch='main')
    assert client.writes == []
    assert len(out['cards']['moved']) == 1
    assert len(out['rows']['moved']) == 1


def test_running_it_twice_changes_nothing_the_second_time(repo):
    client = FakeNotion(cards=[_card('c1', bs.CARD_FROM, PR7)],
                        rows=[_row('r1', bs.ROW_FROM, repo['B'])])
    bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'], write=True,
             branch='main')
    first = list(client.writes)
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')
    assert client.writes == first
    assert out['cards']['checked'] == 0 and out['rows']['checked'] == 0


def test_the_sweep_never_moves_a_row_backwards(repo):
    """Every other state is invisible to it, in both directions."""
    client = FakeNotion(
        cards=[_card('c1', 'Live', PR7),
               _card('c2', 'Not merged — tested', PR7),
               _card('c3', 'On hold', PR7)],
        rows=[_row('r1', 'Verified', repo['B']),
              _row('r2', 'Reverted', repo['B']),
              _row('r3', 'Shipped', repo['B']),
              _row('r4', 'Insight', repo['B'])])
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')
    assert client.writes == []
    assert out['cards']['checked'] == 0 and out['rows']['checked'] == 0


def test_only_the_one_field_is_ever_written(repo):
    client = FakeNotion(cards=[_card('c1', bs.CARD_FROM, PR7)],
                        rows=[_row('r1', bs.ROW_FROM, repo['B'])])
    bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'], write=True,
             branch='main')
    assert {name for _, name, _ in client.writes} == {bs.CARD_FIELD,
                                                      bs.ROW_FIELD}


def test_a_failed_write_is_reported_and_does_not_stop_the_rest(repo):
    client = FakeNotion(
        cards=[_card('c1', bs.CARD_FROM, PR7, 'doomed'),
               _card('c2', bs.CARD_FROM, PR7, 'fine')],
        rows=[], fail_on={'c1'})
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')
    assert out['ok']
    assert [x['name'] for x in out['cards']['moved']] == ['fine']
    assert out['cards']['left'][0]['verdict'] == 'write_failed'


def test_the_write_cap_defers_rather_than_dropping(repo):
    client = FakeNotion(
        cards=[_card(f'c{i}', bs.CARD_FROM, PR7) for i in range(5)], rows=[])
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, max_writes=2, branch='main')
    assert len(client.writes) == 2
    assert out['capped'] is True
    assert all(x['verdict'] == 'deferred' for x in out['cards']['left'])


def test_no_deployed_commit_means_no_answer_and_no_writes():
    client = FakeNotion(cards=[_card('c1', bs.CARD_FROM, PR7)])
    out = bs.sweep(client, deployed='', repo_dir=None, write=True)
    assert out['ok'] is False
    assert 'RENDER_GIT_COMMIT' in out['reason']
    assert client.writes == []


def test_an_unreadable_board_is_never_a_clean_sweep(repo):
    class Broken(FakeNotion):
        def query_database_pages(self, db):
            raise RuntimeError('notion is down')

    out = bs.sweep(Broken(), deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')
    assert out['ok'] is False
    assert 'notion is down' in out['reason']


def test_one_unreadable_board_does_not_block_the_other(repo):
    """The real first run: Cursor Tasks was not shared with the
    integration, and aborting there would have left the whole Production
    Log backlog untouched for a reason that has nothing to do with it."""

    class HalfBroken(FakeNotion):
        def query_database_pages(self, db):
            if db == bs.CURSOR_TASKS_DB:
                raise RuntimeError('Could not find database with ID')
            return super().query_database_pages(db)

    client = HalfBroken(cards=[_card('c1', bs.CARD_FROM, PR7)],
                        rows=[_row('r1', bs.ROW_FROM, repo['B'])])
    out = bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
                   write=True, branch='main')

    # The half it could prove got done...
    assert client.writes == [('r1', bs.ROW_FIELD, bs.ROW_TO)]
    assert len(out['rows']['moved']) == 1
    # ...and the half it could not is named, not silently empty.
    assert out['cards']['checked'] == 0
    assert 'Could not find database' in out['cards']['error']
    # The run is still not clean, so it retries rather than recording the
    # deploy as swept.
    assert out['ok'] is False
    assert 'Cursor Tasks' in out['reason']


def test_an_unopened_board_never_reads_as_having_nothing_waiting(repo):
    """A failure returns None, not [] -- otherwise an outage on a board
    would look exactly like a board with no work on it."""

    class Broken:
        def query_database_pages(self, db):
            raise RuntimeError('boom')

    assert bs._read_board(Broken(), bs.CURSOR_TASKS_DB)[0] is None


# -------------------------------------------------- trigger + idempotency ---

def test_the_trigger_is_the_running_commit_changing():
    assert bs.should_sweep('abc', {'last_swept_commit': 'abc'})[0] is False
    assert bs.should_sweep('abc', {'last_swept_commit': 'xyz'})[0] is True
    assert bs.should_sweep('abc', {})[0] is True
    # A restart that is not a deploy carries the same SHA and must cost
    # zero Notion calls.
    assert bs.should_sweep('', {})[0] is False


@pytest.fixture
def own_db(tmp_path, monkeypatch):
    """The marker lives in the database now; give each test its own."""
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'sweep.db'))
    return tmp_path


def test_no_marker_reads_as_empty(own_db):
    assert bs.read_state() == {}


def test_an_unreadable_marker_means_sweep_again_not_skip(own_db):
    import app_state
    app_state.set(bs.STATE_KEY, '{ this is not json')
    assert bs.read_state() == {}
    # A marker that is JSON but not an object is just as unusable.
    app_state.set(bs.STATE_KEY, '["abc"]')
    assert bs.read_state() == {}


def test_a_database_that_cannot_be_read_means_sweep_again(own_db, monkeypatch):
    import app_state

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'get', boom)
    assert bs.read_state() == {}


def test_the_marker_round_trips(own_db):
    assert bs.write_state('abc123', '2026-09-21T00:00:00Z',
                          extra={'moved': 3})
    got = bs.read_state()
    assert got['last_swept_commit'] == 'abc123'
    assert got['last_run_at'] == '2026-09-21T00:00:00Z'
    assert got['moved'] == 3
    # And it is in the table, not in a file beside the database.
    import app_state
    assert json.loads(app_state.get(bs.STATE_KEY))['last_swept_commit'] == 'abc123'
    assert not (own_db / bs.STATE_FILENAME).exists()


def test_a_marker_that_cannot_be_written_is_reported_not_raised(
        own_db, monkeypatch):
    import app_state

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'set_json', boom)
    assert bs.write_state('abc123', '2026-09-21T00:00:00Z') is False


def test_a_marker_written_on_disk_before_the_move_is_carried_across(own_db):
    with open(bs.state_path(), 'w') as fh:
        json.dump({'last_swept_commit': 'oldsha',
                   'last_run_at': '2026-09-20T00:00:00Z'}, fh)
    assert bs.read_state()['last_swept_commit'] == 'oldsha'
    # Read once, then the table is the truth: a newer write is not undone
    # by the stale file on a later read.
    assert bs.write_state('newsha', '2026-09-21T00:00:00Z')
    assert bs.read_state()['last_swept_commit'] == 'newsha'


def test_the_kill_switch_is_on_unless_turned_off(monkeypatch):
    monkeypatch.delenv('BOARD_SWEEP_ENABLED', raising=False)
    assert bs.board_sweep_enabled() is True
    for off in ('0', 'false', 'no', 'off'):
        monkeypatch.setenv('BOARD_SWEEP_ENABLED', off)
        assert bs.board_sweep_enabled() is False
    monkeypatch.setenv('BOARD_SWEEP_ENABLED', '1')
    assert bs.board_sweep_enabled() is True


def test_turning_it_off_stops_it_before_it_reads_anything(monkeypatch):
    monkeypatch.setenv('BOARD_SWEEP_ENABLED', '0')
    out = bs.run_scheduled()
    assert out['skipped'] is True


# ------------------------------------------------------- history depth ---

def test_a_full_checkout_is_left_alone(repo, monkeypatch):
    """The test repo is not shallow, so nothing should be fetched."""
    bs._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    calls = []
    real_git = bs._git

    def spy(args, **kw):
        calls.append(list(args))
        return real_git(args, **kw)

    monkeypatch.setattr(bs, '_git', spy)
    assert bs.ensure_history(repo['dir']) == 'full'
    assert not any(a[0] == 'fetch' for a in calls)


def test_a_shallow_checkout_that_gains_nothing_says_shallow(repo, monkeypatch):
    """The live first run: git exited 0 and deepened nothing, and the old
    code could not tell that from a refused fetch."""
    bs._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    monkeypatch.setattr(bs, '_is_shallow', lambda d=None: True)
    monkeypatch.setattr(bs, '_commit_count', lambda d=None: 1)
    monkeypatch.setattr(bs, '_git', lambda args, **kw: ('', None))
    assert bs.ensure_history(repo['dir']) == 'shallow'


def test_a_shallow_checkout_that_gains_history_says_deepened(repo, monkeypatch):
    bs._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    counts = iter([1, 900])
    monkeypatch.setattr(bs, '_is_shallow', lambda d=None: True)
    monkeypatch.setattr(bs, '_commit_count', lambda d=None: next(counts))
    monkeypatch.setattr(bs, '_git', lambda args, **kw: ('', None))
    assert bs.ensure_history(repo['dir']) == 'deepened'


def test_unshallow_is_tried_before_deepen(repo, monkeypatch):
    bs._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    fetches = []
    monkeypatch.setattr(bs, '_is_shallow', lambda d=None: True)
    monkeypatch.setattr(bs, '_commit_count', lambda d=None: 1)

    def fake(args, **kw):
        if args and args[0] == 'fetch':
            fetches.append(args[1])
        return ('', None)

    monkeypatch.setattr(bs, '_git', fake)
    bs.ensure_history(repo['dir'])
    assert fetches == ['--unshallow']


def test_a_refused_unshallow_falls_back_to_deepen(repo, monkeypatch):
    bs._HISTORY_STATE.update({'checked': False, 'depth': 'unknown'})
    fetches = []
    monkeypatch.setattr(bs, '_is_shallow', lambda d=None: True)
    monkeypatch.setattr(bs, '_commit_count', lambda d=None: 1)

    def fake(args, **kw):
        if args and args[0] == 'fetch':
            fetches.append(args[1])
            if args[1] == '--unshallow':
                return (None, 'git failed: --unshallow on a complete repository')
        return ('', None)

    monkeypatch.setattr(bs, '_git', fake)
    bs.ensure_history(repo['dir'])
    assert fetches == ['--unshallow', f'--deepen={bs.DEEPEN_COMMITS}']


def test_a_legacy_verifying_row_still_flips_to_verified(repo):
    """Rows written before 2026-09-27 start at Verifying. The new rule
    (write at merge as Merged, flip to Live) must not strand them."""
    client = FakeNotion(cards=[],
                        rows=[_row('r1', 'Verifying', repo['B'], 'old row'),
                              _row('r2', bs.ROW_FROM, repo['B'], 'new row')])
    bs.sweep(client, deployed=repo['D'], repo_dir=repo['dir'],
             write=True, branch='main')
    assert sorted(client.writes) == [('r1', bs.ROW_FIELD, 'Verified'),
                                     ('r2', bs.ROW_FIELD, 'Live')]
