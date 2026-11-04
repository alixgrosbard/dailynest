"""The nightly board tidy: what it moves, and what it only reports.

Every card case here is a real card from Cursor Tasks on 2026-09-26, the
morning the founder found the Merge column full of merged work still
reading "Not merged".
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import board_tidy as bt  # noqa: E402

NOW = datetime(2026, 9, 26, 8, 10, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _own_database(tmp_path, monkeypatch):
    """The nightly state lives in the database now; give each test its own."""
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'tidy.db'))


def ago(days):
    return (NOW - timedelta(days=days)).isoformat().replace('+00:00', 'Z')


def card(column, where, who='', **extra):
    props = {'Column': column, 'Where it is': where, "Who's on it": who}
    props.update(extra)
    return props


def pr(state, number=493, date='2026-09-24', live=None):
    return {'number': number, 'state': state, 'date': date, 'live': live}


def moved(change):
    return {k: v[1] for k, v in (change or {}).get('set', {}).items()}


# ---------------------------------------------------------- Cursor Tasks ---

def test_merged_pr_on_a_card_still_saying_not_merged_goes_to_done():
    change, flag = bt.decide_card(
        card('Merge', 'Not merged — tested', 'Cursor'), ago(1),
        pr('merged', live=False), NOW)
    assert moved(change) == {'Column': 'Done', 'Status': 'Done',
                             'Where it is': 'Merged',
                             "Who's on it": 'Nobody right now'}
    assert flag is None


def test_merged_pr_already_in_the_deploy_goes_straight_to_live():
    change, _ = bt.decide_card(
        card('Ship', 'Not merged — tested'), ago(1),
        pr('merged', live=True), NOW)
    assert moved(change)['Where it is'] == 'Live'


def test_closed_pr_parks_the_card():
    """PR 493: closed without merging, card still in Merge."""
    change, _ = bt.decide_card(
        card('Merge', 'Not merged — tested', 'Cursor'), ago(2),
        pr('closed'), NOW)
    assert moved(change) == {'Column': 'Parked', 'Where it is': 'On hold',
                             "Who's on it": 'Nobody right now'}
    assert 'closed without merging' in change['why']


def test_open_pr_recently_touched_is_left_alone():
    """PR 368: really still waiting to merge. Nothing to fix."""
    change, flag = bt.decide_card(
        card('Merge', 'Not merged — tested', 'Nobody right now'), ago(3),
        pr('open'), NOW)
    assert change is None and flag is None


def test_github_unknown_moves_nothing():
    """An unreadable PR is never read as 'not merged' or 'closed'."""
    change, flag = bt.decide_card(
        card('Merge', 'Not merged — tested'), ago(1), pr(None), NOW)
    assert change is None and flag is None


def test_live_card_sitting_in_ship_goes_to_done():
    """'Coming Up: short list if long' sat in Ship, already live."""
    change, _ = bt.decide_card(card('Ship', 'Live'), ago(1), None, NOW)
    assert moved(change) == {'Column': 'Done', 'Status': 'Done'}


def test_merged_card_whose_pr_is_in_the_deploy_flips_live():
    change, _ = bt.decide_card(
        card('Done', 'Merged'), ago(1), pr('merged', live=True), NOW)
    assert moved(change) == {'Where it is': 'Live'}


def test_merged_card_not_yet_deployed_stays_merged():
    change, _ = bt.decide_card(
        card('Ship', 'Merged'), ago(0), pr('merged', live=False), NOW)
    assert change is None


def test_nobody_on_it_for_two_weeks_is_parked():
    """'Maisie got her honest letter': In progress, nobody, since Aug 30."""
    change, _ = bt.decide_card(
        card('In progress', 'Not merged — not tested', 'Nobody right now'),
        ago(27), None, NOW)
    assert moved(change)['Column'] == 'Parked'
    assert 'nobody is on it' in change['why']


def test_nobody_on_it_but_recent_is_left_alone():
    change, _ = bt.decide_card(
        card('In progress', 'Not merged — not tested', 'Nobody right now'),
        ago(5), None, NOW)
    assert change is None


def test_a_tool_on_a_stale_card_is_reported_not_moved():
    """Codex still named on a card untouched for weeks: her call."""
    change, flag = bt.decide_card(
        card('Test', 'Live', 'Codex'), ago(25), pr('merged', live=True), NOW)
    assert change is None
    assert 'Codex' in flag and '25 days' in flag


def test_waiting_on_you_is_never_moved_only_reported():
    change, flag = bt.decide_card(
        card('Waiting on you', 'On hold', 'Alix herself'), ago(40), None, NOW)
    assert change is None
    assert 'waiting on you for 40 days' in flag


def test_waiting_on_you_with_a_closed_pr_is_reported():
    change, flag = bt.decide_card(
        card('Waiting on you', 'Not merged — not tested', 'Alix herself'),
        ago(3), pr('closed', number=14), NOW)
    assert change is None
    assert 'PR 14 was closed' in flag


def test_waiting_on_you_with_a_merged_pr_fixes_where_and_asks():
    """Packer's calendar: PR 248 merged, card still 'Not merged'."""
    change, flag = bt.decide_card(
        card('Waiting on you', 'Not merged — not tested', 'Alix herself'),
        ago(3), pr('merged', number=248, live=True), NOW)
    assert moved(change) == {'Where it is': 'Live'}
    assert 'Is anything still yours' in flag


def test_parked_and_done_cards_are_left_alone():
    for column in ('Parked', 'Done'):
        change, flag = bt.decide_card(
            card(column, 'On hold'), ago(90), pr('closed'), NOW)
        assert change is None and flag is None


def test_done_card_claiming_not_merged_gets_corrected():
    change, _ = bt.decide_card(
        card('Done', 'Not merged — tested'), ago(1),
        pr('merged', live=True), NOW)
    assert moved(change) == {'Where it is': 'Live'}


def test_how_to_cards_are_never_touched():
    change, flag = bt.decide_card(
        card('In progress', 'Practice / how-to', 'Nobody right now'),
        ago(60), None, NOW)
    assert change is None and flag is None


def test_empty_where_with_merged_context_link_outside_flight_is_left():
    """A card elsewhere may link a merged PR only as context."""
    change, _ = bt.decide_card(
        card('Waiting on you', '', 'Alix herself'), ago(1),
        pr('merged'), NOW)
    assert change is None


def test_only_cards_that_could_change_cost_a_github_call():
    assert bt._needs_pr(card('Merge', 'Not merged — tested'))
    assert bt._needs_pr(card('Done', 'Not merged — tested'))
    assert bt._needs_pr(card('Done', 'Merged'))
    assert not bt._needs_pr(card('Done', 'Live'))
    assert not bt._needs_pr(card('Parked', 'On hold'))
    assert not bt._needs_pr(card('In progress', 'Practice / how-to'))


# --------------------------------------------------------------- Roadmap ---

def test_shipped_roadmap_row_gets_ticked_done():
    change, _ = bt.decide_roadmap({'Status': 'Shipped', 'Done': False},
                                  ago(1), NOW)
    assert change['set'] == {'Done': ('checkbox', True)}


def test_roadmap_done_but_not_shipped_is_reported():
    change, flag = bt.decide_roadmap({'Status': 'In progress', 'Done': True},
                                     ago(1), NOW)
    assert change is None and 'In progress' in flag


def test_quiet_roadmap_row_is_not_reported():
    # The Roadmap is the list of projects for later (2026-10-12).
    assert bt.decide_roadmap({'Status': 'Building', 'Done': False},
                             ago(45), NOW) == (None, None)


# ---------------------------------------------------------- project cards ---

def project(column, who, where='Live', prs='632 (open); 627 (live)'):
    return {'Column': column, "Who's on it": who, 'Where it is': where,
            'PRs': prs, 'Link': 'https://github.com/alixgrosbard/dailynest/pull/631'}


def test_project_card_is_not_done_when_one_pr_merges():
    pr = {'number': 631, 'state': 'merged', 'date': '2026-10-11', 'live': True}
    assert bt.decide_card(project('In progress', 'Codex', 'Not merged — tested'),
                          ago(1), pr, NOW) == (None, None)


def test_project_card_is_not_parked_when_one_pr_closes():
    pr = {'number': 631, 'state': 'closed', 'date': '2026-10-11', 'live': None}
    assert bt.decide_card(project('In progress', 'Codex'), ago(1), pr,
                          NOW) == (None, None)


def test_project_card_costs_no_github_call():
    assert not bt._needs_pr(project('In progress', 'Codex'))


def test_untouched_project_card_with_nobody_is_parked():
    change, _ = bt.decide_card(project('In progress', 'Nobody right now'),
                               ago(15), None, NOW)
    assert change['set']['Column'] == ('select', 'Parked')


def test_recent_project_card_is_left_alone():
    assert bt.decide_card(project('In progress', 'Nobody right now'),
                          ago(3), None, NOW) == (None, None)


def test_project_waiting_on_you_a_month_is_reported():
    change, flag = bt.decide_card(project('Waiting on you', 'Codex', 'On hold'),
                                  ago(31), None, NOW)
    assert change is None and '31 days' in flag


def test_roadmap_backlog_is_quiet():
    assert bt.decide_roadmap({'Status': 'Backlog', 'Done': False},
                             ago(200), NOW) == (None, None)


# ------------------------------------------------------------ the whole run ---

class FakeClient:
    def __init__(self, boards, fail=()):
        self.boards = boards
        self.fail = set(fail)
        self.updates = []
        self.notes = []

    def query_database_pages(self, db_id):
        if db_id in self.fail:
            raise RuntimeError('Could not find database')
        return self.boards.get(db_id, [])

    def set_db_properties(self, page_id, updates):
        self.updates.append((page_id, updates))

    def update_page_content(self, page_id, text):
        self.notes.append((page_id, text))


def _row(i, props, edited_days=1, title=None):
    return {'id': f'id{i}', 'url': f'https://notion/{i}',
            'title': title or f'card {i}', 'properties': props,
            'last_edited_time': ago(edited_days)}


@pytest.fixture
def github(monkeypatch):
    import board_sweep_github as gh
    answers = {493: ('closed', '2026-09-24', None),
               368: ('open', '', None),
               495: ('merged', '2026-09-22', None)}
    monkeypatch.setattr(gh, 'pr_state',
                        lambda n: answers.get(int(n), (None, '', 'x')))
    monkeypatch.setattr(gh, 'pr_landed_sha', lambda n: 'a' * 40)
    monkeypatch.setattr(gh, 'available', lambda: True)
    monkeypatch.setattr(gh, 'reset_call_budget', lambda: None)
    import board_sweep as bs
    monkeypatch.setattr(bs, 'is_ancestor_anywhere',
                        lambda sha, dep, repo_dir=None: True)
    return answers


def _boards():
    link = 'https://github.com/alixgrosbard/dailynest/pull/{}'.format
    return {
        bt.CURSOR_TASKS_DB: [
            _row(1, card('Merge', 'Not merged — tested', 'Cursor',
                         Link=link(493))),
            _row(2, card('Merge', 'Not merged — tested', 'Nobody right now',
                         Link=link(368))),
            _row(3, card('Ship', 'Not merged — tested', Link=link(495))),
            _row(4, card('In progress', '', 'Nobody right now'),
                 edited_days=30),
        ],
        bt.ROADMAP_DB: [
            _row(9, {'Status': 'Shipped', 'Done': False}, title='a project'),
        ],
    }


def test_dry_run_names_changes_and_writes_nothing(github):
    client = FakeClient(_boards())
    result = bt.tidy(client, write=False, now=NOW, deployed='b' * 40)
    assert result['ok']
    names = [c['name'] for c in result['cards']['changed']]
    assert names == ['card 1', 'card 3', 'card 4']
    assert [c['name'] for c in result['roadmap']['changed']] == ['a project']
    assert client.updates == [] and client.notes == []


def test_write_moves_cards_and_leaves_a_note_on_each(github):
    client = FakeClient(_boards())
    result = bt.tidy(client, write=True, now=NOW, deployed='b' * 40)
    assert result['writes'] == 4
    by_id = dict(client.updates)
    assert by_id['id1']['Column'] == ('select', 'Parked')
    assert by_id['id3']['Where it is'] == ('select', 'Live')
    assert by_id['id9'] == {'Done': ('checkbox', True)}
    assert 'id2' not in by_id
    assert len(client.notes) == 4
    assert all('Board tidy, 2026-09-26' in n for _, n in client.notes)


def test_write_cap_stops_and_says_so(github):
    client = FakeClient(_boards())
    result = bt.tidy(client, write=True, now=NOW, deployed='b' * 40,
                     max_writes=2)
    assert result['writes'] == 2 and result['capped']


def test_an_unreadable_board_is_reported_never_clean(github):
    client = FakeClient(_boards(), fail={bt.CURSOR_TASKS_DB})
    result = bt.tidy(client, write=False, now=NOW, deployed='b' * 40)
    assert result['ok'] is False
    assert 'Cursor Tasks' in result['reason']
    # The Roadmap is still tidied.
    assert result['roadmap']['changed']
    subject, body = bt.build_email(result)
    assert 'DailyNest integration' in body


# ------------------------------------------------------------------ email ---

def _result(changed=(), flags=(), ok=True):
    return {'ok': ok, 'reason': None, 'github': 'ok',
            'cards': {'changed': list(changed), 'flags': list(flags)},
            'roadmap': {'changed': [], 'flags': []}}


def test_quiet_night_sends_nothing():
    assert bt.build_email(_result()) is None


def test_same_flags_two_nights_running_stay_quiet():
    r = _result(flags=[{'name': 'x', 'why': 'waiting on you for 40 days'}])
    first = bt.build_email(r)
    assert first is not None
    assert bt.build_email(r, bt.flags_fingerprint(r)) is None


def test_a_change_always_emails_in_plain_words():
    r = _result(changed=[{'name': 'Fix links', 'why': 'PR 5 merged on Sep 9'}])
    subject, body = bt.build_email(r, bt.flags_fingerprint(r))
    assert subject == '[DailyNest] Board tidy: fixed 1, 0 for you'
    assert 'Fix links: PR 5 merged on Sep 9' in body
    assert '—' not in body


# ------------------------------------------------------------ scheduling ---

def test_runs_once_a_day_and_honours_the_switch(monkeypatch):
    bt.write_state({'last_run_day': '2026-09-26'})
    assert bt.run_scheduled(now=NOW)['skipped']
    monkeypatch.setenv('BOARD_TIDY_ENABLED', '0')
    assert 'off' in bt.run_scheduled(force=True, now=NOW)['why']


def test_no_state_reads_as_empty():
    assert bt.read_state() == {}


def test_the_state_round_trips_through_the_database_not_a_file(tmp_path):
    bt.write_state({'last_run_day': '2026-09-26', 'last_flags': 'abc'})
    assert bt.read_state() == {'last_run_day': '2026-09-26',
                               'last_flags': 'abc'}
    import app_state
    assert json.loads(app_state.get(bt.STATE_KEY))['last_flags'] == 'abc'
    assert not os.path.exists(bt.state_path())
    assert not (tmp_path / bt.STATE_FILENAME).exists()


def test_a_state_written_on_disk_before_the_move_is_carried_across():
    with open(bt.state_path(), 'w') as fh:
        json.dump({'last_run_day': '2026-09-25', 'last_flags': 'old'}, fh)
    assert bt.read_state()['last_flags'] == 'old'
    # Read once, then the table is the truth: a newer write is not undone
    # by the stale file on a later read.
    bt.write_state({'last_run_day': '2026-09-26', 'last_flags': 'new'})
    assert bt.read_state()['last_flags'] == 'new'


def test_a_carried_over_state_still_stops_a_second_run_today():
    with open(bt.state_path(), 'w') as fh:
        json.dump({'last_run_day': NOW.date().isoformat()}, fh)
    assert bt.run_scheduled(now=NOW)['skipped']


def test_unreadable_state_reads_as_empty_and_bad_shapes_too(monkeypatch):
    import app_state
    app_state.set(bt.STATE_KEY, '["not", "a", "dict"]')
    assert bt.read_state() == {}
    app_state.set(bt.STATE_KEY, '{ not json')
    assert bt.read_state() == {}

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'get', boom)
    assert bt.read_state() == {}


def test_state_that_cannot_be_saved_is_reported_not_raised(monkeypatch):
    import app_state

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'set_json', boom)
    bt.write_state({'last_run_day': '2026-09-26'})      # must not raise


def test_kill_switch_defaults_on(monkeypatch):
    monkeypatch.delenv('BOARD_TIDY_ENABLED', raising=False)
    assert bt.board_tidy_enabled()
    monkeypatch.setenv('BOARD_TIDY_ENABLED', 'off')
    assert not bt.board_tidy_enabled()


# --------------------------------------------------------------- the route ---

def test_admin_route_is_keyed_and_dry_by_default(monkeypatch, github):
    monkeypatch.setenv('ADMIN_KEY', 'k' * 20)
    import notion_api
    import web_server
    client = FakeClient(_boards())
    monkeypatch.setattr(notion_api, 'NotionClient', lambda: client)
    app = web_server.app.test_client()
    assert app.get('/admin/board-tidy').status_code == 404
    resp = app.get('/admin/board-tidy?key=' + 'k' * 20)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['write'] is False
    assert body['email_preview']['subject'].startswith('[DailyNest] Board tidy')
    assert client.updates == []


def test_stale_card_with_an_unanswered_pr_is_not_parked():
    """A parked card is never asked about again, so parking one whose PR
    GitHub could not describe could hide work that had merged."""
    change, _ = bt.decide_card(
        card('In progress', 'Not merged — tested', 'Nobody right now'),
        ago(30), pr(None), NOW)
    assert change is None


def test_stale_card_with_an_open_pr_is_still_parked():
    change, _ = bt.decide_card(
        card('In progress', 'Not merged — tested', 'Nobody right now'),
        ago(30), pr('open'), NOW)
    assert moved(change)['Column'] == 'Parked'
