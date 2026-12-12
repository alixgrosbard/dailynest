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
    assert 'Could not find database' not in body
    assert subject.endswith('could not read Cursor Tasks')


# ------------------------------------------------------------------ email ---

def _result(changed=(), flags=(), ok=True):
    return {'ok': ok, 'reason': None, 'github': 'ok',
            'cards': {'changed': list(changed), 'flags': list(flags)},
            'roadmap': {'changed': [], 'flags': []}}


def test_quiet_night_sends_nothing():
    assert bt.build_email(_result()) is None


def test_same_flags_two_nights_running_stay_quiet():
    r = _result(flags=[{'name': 'x', 'why': 'waiting on you for 40 days',
                        'id': 'p1', 'key': 'p1|waiting_long'}])
    plan = bt.plan_report(r, {}, '2026-09-26')
    assert bt.build_email(r, plan) is not None
    boards = bt.remember(plan, bt.REPORTED, via='board-tidy:x')
    tomorrow = bt.plan_report(r, {'boards': boards}, '2026-09-27')
    assert bt.build_email(r, tomorrow) is None
    assert tomorrow['new_flags'] == []


def test_a_change_always_emails_in_plain_words():
    r = _result(changed=[{'name': 'Fix links', 'why': 'PR 5 merged on Sep 9',
                          'id': 'p1'}])
    subject, body = bt.build_email(r, bt.plan_report(r, {}, '2026-09-26'))
    assert subject == '[DailyNest] Board tidy: fixed 1, 0 for you'
    assert 'Fix links: PR 5 merged on Sep 9' in body
    assert '—' not in body


def test_a_decision_is_the_same_one_a_day_older_or_renamed():
    props = card('Waiting on you', 'On hold', 'Alix herself')
    _, f40 = bt.decide_card(props, ago(40), None, NOW)
    _, f41 = bt.decide_card(props, ago(41), None, NOW)
    assert str(f40) != str(f41)
    assert bt.decision_key('p1', f40) == bt.decision_key('p1', f41)
    assert bt.decision_key('p1', f40) != bt.decision_key('p2', f40)


def test_a_different_pr_tool_or_status_is_a_different_decision():
    waiting = card('Waiting on you', 'Not merged — not tested', 'Alix herself')
    _, a = bt.decide_card(waiting, ago(3), pr('closed', number=14), NOW)
    _, b = bt.decide_card(waiting, ago(3), pr('closed', number=15), NOW)
    assert bt.decision_key('p', a) != bt.decision_key('p', b)

    stale = card('Test', 'Live', 'Codex')
    _, codex = bt.decide_card(stale, ago(25), None, NOW)
    stale['Who\'s on it'] = 'Cursor'
    _, cursor = bt.decide_card(stale, ago(25), None, NOW)
    assert bt.decision_key('p', codex) != bt.decision_key('p', cursor)

    _, s1 = bt.decide_roadmap({'Status': 'In progress', 'Done': True},
                              ago(1), NOW)
    _, s2 = bt.decide_roadmap({'Status': 'Backlog', 'Done': True},
                              ago(1), NOW)
    _, s3 = bt.decide_roadmap({'Status': '', 'Done': True}, ago(1), NOW)
    assert len({bt.decision_key('p', f) for f in (s1, s2, s3)}) == 3
    assert s3.facts == ('',)


def test_a_flag_is_still_a_plain_sentence():
    _, flag = bt.decide_card(
        card('Waiting on you', 'On hold', 'Alix herself'), ago(40), None, NOW)
    assert isinstance(flag, str) and flag.kind == 'waiting_long'
    assert flag == 'waiting on you for 40 days'


class _CodeError(Exception):
    def __init__(self, text, code=None, status=None):
        super().__init__(text)
        self.code = code
        self.status = status


class _Enum:
    def __init__(self, value):
        self.value = value


def test_error_category_prefers_code_then_status_then_text():
    assert bt.error_category(
        _CodeError('x', code=_Enum('object_not_found'))) == 'not_shared'
    assert bt.error_category(_CodeError('x', status=401)) == 'unauthorized'
    assert bt.error_category(_CodeError('x', status=429)) == 'rate_limited'
    assert bt.error_category(_CodeError('x', status=503)) == 'unreachable'
    assert bt.error_category(
        _CodeError('x', code='restricted_resource')) == 'forbidden'
    # code beats status beats text
    assert bt.error_category(_CodeError(
        'timed out', code='object_not_found', status=500)) == 'not_shared'
    assert bt.error_category(_CodeError('timed out', status=404)) == 'not_shared'
    assert bt.error_category('Read timed out') == 'unreachable'
    assert bt.error_category('API token is invalid.') == 'unauthorized'
    assert bt.error_category('rate limit hit') == 'rate_limited'
    assert bt.error_category('something odd') == 'other'
    assert bt.error_category(_CodeError(
        'odd', code='notionhq_client_response_error')) == 'other'


def test_the_same_outage_with_a_new_request_id_is_the_same_category():
    a = 'Could not find database abc (request id 111)'
    b = 'Could not find database abc (request id 222)'
    assert a != b
    assert bt.error_category(a) == bt.error_category(b) == 'not_shared'


def test_tidy_tells_which_boards_were_read_and_gives_flags_a_key(github):
    link = 'https://github.com/alixgrosbard/dailynest/pull/{}'.format
    boards = {
        bt.CURSOR_TASKS_DB: [
            _row(1, card('Waiting on you', 'Not merged — tested',
                         'Alix herself', Link=link(493))),
            _row(2, card('Merge', 'Not merged — tested', Link=link(777))),
        ],
    }
    client = FakeClient(boards, fail={bt.ROADMAP_DB})
    result = bt.tidy(client, write=False, now=NOW, deployed='b' * 40)
    cards, roadmap = result['cards'], result['roadmap']
    assert cards['read'] is True and cards['error_kind'] is None
    assert roadmap['read'] is False and roadmap['error_kind'] == 'not_shared'
    assert 'Could not find' in roadmap['error']
    assert cards['unsure'] == ['id2']
    assert roadmap['unsure'] == []
    [flag] = cards['flags']
    assert flag['id'] == 'id1'
    assert flag['key'] == 'id1|waiting_pr_closed|493'
    assert type(flag['why']) is str


def test_changes_carry_the_page_id(github):
    client = FakeClient(_boards())
    result = bt.tidy(client, write=False, now=NOW, deployed='b' * 40)
    assert {c['id'] for c in result['cards']['changed']} == {'id1', 'id3', 'id4'}


def test_state_pieces_that_are_malformed_read_as_empty():
    r = _result(flags=[{'name': 'x', 'why': 'w', 'id': 'p', 'key': 'p|k'}])
    for state in (None, [], {'boards': 'no'}, {'boards': {'cards': []}},
                  {'boards': {'cards': {'decisions': 5, 'failure': 'x'}}}):
        plan = bt.plan_report(r, state, '2026-09-26')
        assert [f['name'] for f in plan['new_flags']] == ['x']


def _told(since='2026-09-20', occ=1, status='reported', **extra):
    return dict({'since': since, 'occ': occ, 'status': status}, **extra)


def test_an_unread_board_keeps_its_saved_decisions_and_failure():
    state = {'next_occurrence': 3, 'boards': {'cards': {
        'decisions': {'p|k': _told()},
        'failure': dict(_told('2026-09-21', 2), category='not_shared')}}}
    r = _result()
    r['cards'].update(read=False, error='nope', error_kind='not_shared')
    plan = bt.plan_report(r, state, '2026-09-26')
    assert plan['old_failures'] and not plan['new_failures']
    assert plan['boards']['cards'] == state['boards']['cards']
    assert plan['refs'] == []
    r['cards']['error_kind'] = 'unauthorized'
    plan = bt.plan_report(r, state, '2026-09-26')
    assert plan['new_failures'][0]['category'] == 'unauthorized'
    assert plan['boards']['cards']['failure'] == {
        'category': 'unauthorized', 'since': '2026-09-26', 'occ': 3,
        'status': 'new', 'label': 'could not read Cursor Tasks'}
    assert plan['boards']['cards']['decisions'] == {'p|k': _told()}
    assert plan['refs'] == [('cards', None)]


# ------------------------------------------------- PR in the decision ---

def _decide(column, who, days, pr_facts, where='On hold'):
    return bt.decide_card(card(column, where, who), ago(days), pr_facts,
                          NOW)[1]


def test_a_long_wait_names_the_linked_pr_and_it_is_part_of_the_key():
    none = _decide('Waiting on you', 'Alix herself', 40, None)
    opened = _decide('Waiting on you', 'Alix herself', 40,
                     pr('open', number=368))
    merged = _decide('Waiting on you', 'Alix herself', 40,
                     pr('merged', number=368), where='Live')
    silent = _decide('Waiting on you', 'Alix herself', 40,
                     pr(None, number=368))
    assert none == 'waiting on you for 40 days'
    assert opened == 'waiting on you for 40 days (PR 368 is open)'
    assert merged == 'waiting on you for 40 days (PR 368 has merged)'
    assert silent == 'waiting on you for 40 days (PR 368)'
    assert bt.decision_key('c1', none) == 'c1|waiting_long'
    assert bt.decision_key('c1', opened) == 'c1|waiting_long|368'
    assert bt.decision_key('c1', opened) == bt.decision_key(
        'c1', _decide('Waiting on you', 'Alix herself', 41,
                      pr('open', number=368)))
    assert bt.decision_key('c1', opened) != bt.decision_key(
        'c1', _decide('Waiting on you', 'Alix herself', 40,
                      pr('open', number=369)))
    assert opened.legacy == () and opened.facts == ('368',)


def test_a_project_card_names_no_pr_in_its_long_wait():
    flag = bt.decide_card(project('Waiting on you', 'Codex', 'On hold'),
                          ago(31), pr('open', number=631), NOW)[1]
    assert flag == 'waiting on you for 31 days'
    assert bt.decision_key('p', flag) == 'p|waiting_long'


def test_a_stale_tool_names_the_linked_pr():
    flag = _decide('Test', 'Codex', 25, pr('open', number=495), where='Live')
    assert flag == ('says Codex is on it, but nothing has changed in 25 days'
                    ' (PR 495 is open)')
    assert bt.decision_key('c1', flag) == 'c1|tool_stale|Codex|495'
    assert flag.legacy == ('Codex',)


def test_closed_merged_and_done_not_shipped_keys_are_unchanged():
    closed = bt.decide_card(
        card('Waiting on you', 'Not merged — tested', 'Alix herself'), ago(3),
        pr('closed', number=493), NOW)[1]
    assert bt.decision_key('c1', closed) == 'c1|waiting_pr_closed|493'
    assert closed.legacy == ('493',)
    _, roadmap = bt.decide_roadmap({'Status': 'In progress', 'Done': True},
                                   ago(1), NOW)
    assert bt.decision_key('r1', roadmap) == 'r1|done_not_shipped|In progress'


def test_flag_entries_carry_kind_and_legacy_facts(github):
    client = FakeClient({bt.CURSOR_TASKS_DB: [_row(
        1, card('Waiting on you', 'Not merged — tested', 'Alix herself',
                Link='https://github.com/alixgrosbard/dailynest/pull/493'))]})
    result = bt.tidy(client, write=False, now=NOW, deployed='b' * 40)
    [flag] = result['cards']['flags']
    assert flag['kind'] == 'waiting_pr_closed' and flag['legacy'] == ['493']


# ----------------------------------------------------- safe error words ---

def test_a_rejected_request_is_its_own_category():
    for code in ('validation_error', 'invalid_request', 'invalid_json',
                 'invalid_request_url', 'conflict_error'):
        assert bt.error_category(_CodeError('x', code=code)) == 'rejected'
    for status in (400, 409, 422):
        assert bt.error_category(_CodeError('x', status=status)) == 'rejected'
    assert bt.error_category('body failed validation') == 'rejected'
    assert bt.error_category('API token is invalid.') == 'unauthorized'
    assert bt.error_category(_CodeError(
        'x', code='object_not_found', status=400)) == 'not_shared'


def test_every_category_has_plain_words():
    for category in ('not_shared', 'unauthorized', 'forbidden',
                     'rate_limited', 'unreachable', 'rejected', 'other'):
        assert bt.plain_reason(category)
    assert bt.plain_reason('nonsense') == bt.REASONS['other']
    assert bt.plain_reason(None) == bt.REASONS['other']


# ------------------------------------------------- the incident key ---

def test_the_key_differs_when_the_report_is_about_other_things():
    email = ('[DailyNest] Board tidy: fixed 0, 1 for you', 'same text\n')
    a = bt.report_incident_key('2026-09-26', email, ['cards|decision|c1|1'])
    b = bt.report_incident_key('2026-09-26', email, ['cards|decision|c2|2'])
    again = bt.report_incident_key('2026-09-26', email,
                                   ['cards|decision|c1|1'])
    assert a != b and a == again
    assert a.startswith('board-tidy:2026-09-26:')
    assert bt.report_incident_key('2026-09-26', email, ['x', 'y']) == \
        bt.report_incident_key('2026-09-26', email, ['y', 'x'])
    assert a != bt.report_incident_key(
        '2026-09-26', (email[0], 'other text\n'), ['cards|decision|c1|1'])


# -------------------------------------------------------- plan and remember ---

def _flag(page='p1', why='waiting on you for 40 days', kind='waiting_long',
          name='x', legacy=()):
    return {'name': name, 'why': why, 'id': page, 'kind': kind,
            'legacy': list(legacy), 'key': f'{page}|{kind}'}


def test_a_plan_hands_out_occurrence_numbers_in_order_and_is_pure():
    r = _result(flags=[_flag('p1'), _flag('p2')],
                changed=[{'name': 'Fix', 'why': 'w', 'id': 'f1',
                          'set': {'Column': 'Done'}}])
    r['roadmap']['flags'] = [_flag('r1', kind='done_not_shipped')]
    state = {'next_occurrence': 7}
    before = json.dumps([r, state], sort_keys=True)
    plan = bt.plan_report(r, state, '2026-09-26')
    assert json.dumps([r, state], sort_keys=True) == before
    assert [f['occ'] for f in plan['new_flags']] == [7, 8, 10]
    assert [c['occ'] for c in plan['fixed']] == [9]
    assert plan['next_occurrence'] == 11
    assert plan['identities'] == sorted(plan['identities'])
    assert 'cards|fixed|f1|Column=Done|9' in plan['identities']
    assert 'cards|decision|p1|waiting_long|7' in plan['identities']
    assert plan['refs'] == [('cards', 'p1|waiting_long'),
                            ('cards', 'p2|waiting_long'),
                            ('roadmap', 'r1|done_not_shipped')]
    json.dumps(plan['boards'])


def test_a_remembered_new_item_reuses_its_number_and_a_told_one_is_quiet():
    r = _result(flags=[_flag('p1')])
    state = {'next_occurrence': 5, 'boards': {'cards': {'decisions': {
        'p1|waiting_long': _told(status='new', occ=3)}}}}
    plan = bt.plan_report(r, state, '2026-09-26')
    assert plan['new_flags'][0]['occ'] == 3
    assert plan['next_occurrence'] == 5
    for status in ('pending', 'reported', 'held'):
        state['boards']['cards']['decisions']['p1|waiting_long'] = _told(
            status=status)
        assert bt.plan_report(r, state, '2026-09-26')['new_flags'] == []


def test_a_resolved_item_is_dropped_whatever_its_status():
    state = {'boards': {'cards': {'decisions': {
        'gone|waiting_long': _told(status='held', reason='x')}}}}
    plan = bt.plan_report(_result(), state, '2026-09-26')
    assert plan['boards']['cards'] == {'decisions': {}}
    assert bt.build_email(_result(), plan) is None


def test_an_unanswered_pr_keeps_what_was_said_about_the_page():
    r = _result(flags=[_flag('p1', kind='waiting_long')])
    r['cards']['unsure'] = ['p1']
    state = {'boards': {'cards': {'decisions': {
        'p1|waiting_pr_closed|493': _told()}}}}
    plan = bt.plan_report(r, state, '2026-09-26')
    assert plan['new_flags'] == []
    assert 'p1|waiting_pr_closed|493' in plan['boards']['cards']['decisions']


def test_remember_marks_only_the_items_in_tonights_email():
    r = _result(flags=[_flag('p1')])
    r['cards'].update(read=True)
    r['roadmap'].update(read=False, error='x', error_kind='not_shared')
    plan = bt.plan_report(r, {}, '2026-09-26')
    before = json.dumps(plan, sort_keys=True, default=list)
    boards = bt.remember(plan, bt.PENDING, via='board-tidy:k')
    assert json.dumps(plan, sort_keys=True, default=list) == before
    assert boards['cards']['decisions']['p1|waiting_long']['status'] == 'pending'
    assert boards['cards']['decisions']['p1|waiting_long']['via'] == 'board-tidy:k'
    assert boards['roadmap']['failure']['status'] == 'pending'
    held = bt.remember(plan, bt.HELD, via='k', reason='outbox_needs_attention')
    assert held['cards']['decisions']['p1|waiting_long']['reason'] == \
        'outbox_needs_attention'
    assert bt.remember(plan, bt.NEW)['cards']['decisions'][
        'p1|waiting_long']['status'] == 'new'


# --------------------------------------------------------- settle_pending ---

def test_settling_asks_once_per_email_and_never_changes_its_argument():
    def pending(via, **extra):
        return _told(status='pending', via=via, **extra)

    state = {'next_occurrence': 4, 'boards': {
        'cards': {'decisions': {
            'a|k': pending('sent-one'), 'b|k': pending('sent-one'),
            'c|k': pending('gave-up'), 'd|k': pending('gone'),
            'e|k': pending('waiting'), 'f|k': pending('unknown'),
            'g|k': _told(status='reported', via='sent-one')},
            'failure': dict(pending('sent-one'), category='not_shared')},
        'roadmap': {'decisions': {'h|k': pending('gave-up')}}}}
    snapshot = json.dumps(state, sort_keys=True)
    asked = []
    answers = {'sent-one': 'sent', 'gave-up': 'needs_attention',
               'gone': 'missing', 'waiting': 'pending', 'unknown': None}

    def lookup(key):
        asked.append(key)
        return answers[key]

    out = bt.settle_pending(state, lookup)
    assert json.dumps(state, sort_keys=True) == snapshot
    assert sorted(asked) == sorted(set(asked)) == sorted(answers)
    cards = out['boards']['cards']['decisions']
    assert cards['a|k']['status'] == cards['b|k']['status'] == 'reported'
    assert out['boards']['cards']['failure']['status'] == 'reported'
    assert cards['c|k']['status'] == 'held'
    assert cards['c|k']['reason'] == 'outbox_needs_attention'
    assert cards['d|k']['reason'] == 'outbox_row_missing'
    assert cards['e|k']['status'] == cards['f|k']['status'] == 'pending'
    assert out['boards']['roadmap']['decisions']['h|k']['status'] == 'held'
    json.dumps(out)


def test_waiting_lists_split_pending_from_held():
    state = {'boards': {
        'cards': {'decisions': {
            'b|k': _told(status='held', reason='ambiguous_match',
                         label='B: w'),
            'a|k': _told(status='pending', via='v', label='A: w'),
            'z|k': _told()},
            'failure': dict(_told(status='held', reason='no_complete_read'),
                            category='not_shared')},
        'roadmap': {'decisions': {'r|k': _told(status='pending', via='v')}}}}
    pending, held = bt.waiting_lists(state)
    assert [p['key'] for p in pending] == ['a|k', 'r|k']
    assert pending[0] == {'board': 'Cursor Tasks', 'key': 'a|k',
                          'label': 'A: w', 'since': '2026-09-20', 'via': 'v'}
    assert [h['key'] for h in held] == ['b|k', 'could not read']
    assert held[0]['reason'] == 'ambiguous_match'
    assert pending[1]['board'] == 'the Roadmap'


# ------------------------------------- unknown outcomes and the recheck ---

def _broken_ledger(monkeypatch):
    from database import Database

    def unreadable(self, *args, **kwargs):
        raise RuntimeError('ledger unreadable')

    monkeypatch.setattr(Database, '_connection', unreadable)


def test_stored_outcome_tells_no_such_row_from_an_unreadable_ledger(
        monkeypatch):
    from database import Database
    db = Database()
    assert bt.stored_outcome('board-tidy:nothing', NOW, db=db) == 'missing'
    assert bt.stored_outcome('board-tidy:nothing', NOW) == 'missing'
    _broken_ledger(monkeypatch)
    assert bt.stored_outcome('board-tidy:nothing', NOW, db=db) is None
    assert bt.stored_outcome('board-tidy:nothing', NOW) is None


def test_stored_outcome_still_reads_a_stored_row(monkeypatch):
    import founder_ops
    from database import Database
    db = Database()
    founder_ops.send_founder_alert(
        'S', 'b', db=db, kind='report', incident_key='board-tidy:sent',
        sender=lambda **kw: {'id': 'x'}, now=NOW)
    founder_ops.send_founder_alert(
        'S', 'b', db=db, kind='report', incident_key='board-tidy:queued',
        sender=lambda **kw: (_ for _ in ()).throw(RuntimeError('down')),
        now=NOW)
    assert bt.stored_outcome('board-tidy:sent', NOW, db=db) == 'sent'
    assert bt.stored_outcome('board-tidy:queued', NOW, db=db) == 'pending'
    assert bt.stored_outcome('board-tidy:queued', NOW + timedelta(hours=24),
                             db=db) == 'needs_attention'


def test_delivery_status_returns_a_status_and_a_reason(monkeypatch):
    def says(value):
        monkeypatch.setattr(bt, 'stored_outcome', lambda *a, **k: value)

    says(None)
    assert bt.delivery_status(None, 'k', NOW) == (bt.PENDING, bt.UNKNOWN)
    assert bt.delivery_status({'durable': False}, 'k', NOW) == (
        bt.PENDING, bt.UNKNOWN)
    says('missing')
    assert bt.delivery_status(None, 'k', NOW) == (bt.NEW, None)
    says('sent')
    assert bt.delivery_status(None, 'k', NOW) == (bt.REPORTED, None)
    says('pending')
    assert bt.delivery_status(None, 'k', NOW) == (bt.PENDING, None)
    says('needs_attention')
    assert bt.delivery_status(None, 'k', NOW) == (
        bt.HELD, 'outbox_needs_attention')

    def never(*a, **k):
        raise AssertionError('a durable answer needs no lookup')

    monkeypatch.setattr(bt, 'stored_outcome', never)
    assert bt.delivery_status({'durable': True, 'status': 'submitted'},
                              'k', NOW) == (bt.REPORTED, None)
    assert bt.delivery_status({'durable': True, 'status': 'queued'},
                              'k', NOW) == (bt.PENDING, None)
    assert bt.delivery_status({'durable': True, 'status': 'needs_attention'},
                              'k', NOW) == (bt.HELD, 'outbox_needs_attention')


def test_the_outbox_name_says_unknown_only_for_an_unknown_outcome():
    assert bt._outbox_name(bt.PENDING, bt.UNKNOWN) == 'unknown'
    assert bt._outbox_name(bt.PENDING) == 'queued'
    assert bt._outbox_name(bt.PENDING, None) == 'queued'
    assert bt._outbox_name(bt.REPORTED) == 'submitted'
    assert bt._outbox_name(bt.HELD, 'outbox_needs_attention') == (
        'needs_attention')
    assert bt._outbox_name(bt.NEW) == 'not_taken'


def _state_with(kind, unknown):
    extra = {'reason': bt.UNKNOWN} if unknown else {}
    if kind == 'decision':
        return {'boards': {'cards': {'decisions': {
            'a|k': _told(status='pending', via='v', **extra)}}}}
    if kind == 'failure':
        return {'boards': {'cards': {'decisions': {}, 'failure': dict(
            _told(status='pending', via='v', **extra),
            category='not_shared')}}}
    return {'receipts': [_receipt('pending', via='v', **extra)]}


def _entry_of(kind, out):
    if kind == 'decision':
        return out['boards']['cards']['decisions']['a|k']
    if kind == 'failure':
        return out['boards']['cards']['failure']
    got = out.get('receipts') or []
    assert len(got) <= 1
    return got[0] if got else None


@pytest.mark.parametrize('kind', ['decision', 'failure', 'receipt'])
@pytest.mark.parametrize('unknown', [False, True])
@pytest.mark.parametrize('outcome, status, reason', [
    ('sent', 'reported', None),
    ('pending', 'pending', None),
    ('needs_attention', 'held', 'outbox_needs_attention'),
    ('missing', None, None),
    (None, 'pending', None),
])
def test_settling_rechecks_what_was_unknown(kind, unknown, outcome, status,
                                            reason):
    state = _state_with(kind, unknown)
    snapshot = json.dumps(state, sort_keys=True)
    asked = []

    def lookup(key):
        asked.append(key)
        return outcome

    out = bt.settle_pending(state, lookup)
    assert json.dumps(state, sort_keys=True) == snapshot
    assert asked == ['v']
    entry = _entry_of(kind, out)

    if outcome == 'sent' and kind == 'receipt':
        assert entry is None
        return
    assert entry is not None
    if outcome == 'missing':
        if unknown:
            assert entry['status'] == 'new'
            assert 'reason' not in entry and 'via' not in entry
        else:
            assert entry['status'] == 'held'
            assert entry['reason'] == 'outbox_row_missing'
        return
    assert entry['status'] == status
    if outcome is None:
        assert entry.get('reason') == (bt.UNKNOWN if unknown else None)
        assert entry['via'] == 'v'
    else:
        assert entry.get('reason') == reason


def test_settling_asks_once_per_key_even_for_unknown_entries():
    state = {'boards': {'cards': {'decisions': {
        'a|k': _told(status='pending', via='v', reason=bt.UNKNOWN),
        'b|k': _told(status='pending', via='v', reason=bt.UNKNOWN)}}},
        'receipts': [_receipt('pending', via='v', reason=bt.UNKNOWN)]}
    asked = []

    def lookup(key):
        asked.append(key)
        return 'sent'

    out = bt.settle_pending(state, lookup)
    assert asked == ['v']
    assert [e['status'] for e in out['boards']['cards']['decisions'].values()
            ] == ['reported', 'reported']
    assert 'reason' not in out['boards']['cards']['decisions']['a|k']
    assert out['receipts'] == []


def test_remember_drops_a_stale_reason_and_keeps_an_unknown_one():
    r = _result(flags=[{'name': 'x', 'why': 'waiting on you for 40 days',
                        'id': 'p1', 'key': 'p1|waiting_long'}])
    plan = bt.plan_report(r, {}, '2026-09-26')
    plan['boards']['cards']['decisions']['p1|waiting_long']['reason'] = 'old'
    before = json.dumps(plan, sort_keys=True)
    pending = bt.remember(plan, bt.PENDING, via='k')
    assert 'reason' not in pending['cards']['decisions']['p1|waiting_long']
    unknown = bt.remember(plan, bt.PENDING, via='k', reason=bt.UNKNOWN)
    assert unknown['cards']['decisions']['p1|waiting_long']['reason'] == (
        bt.UNKNOWN)
    assert json.dumps(plan, sort_keys=True) == before


def test_remember_receipts_and_saved_receipts_keep_an_unknown_reason():
    r = _result(changed=[{'name': 'Fresh', 'why': 'w', 'id': 'f2',
                          'set': {'Column': 'Done'}, 'noted': True}])
    plan = bt.plan_report(r, {}, '2026-09-26')
    before = json.dumps(plan, sort_keys=True)
    [receipt] = bt.remember_receipts(plan, bt.PENDING, 'k', '2026-09-26',
                                     reason=bt.UNKNOWN)
    assert receipt['status'] == 'pending' and receipt['reason'] == bt.UNKNOWN
    [plain] = bt.remember_receipts(plan, bt.PENDING, 'k', '2026-09-26')
    assert 'reason' not in plain
    assert json.dumps(plan, sort_keys=True) == before

    [kept] = bt._saved_receipts({'receipts': [receipt]})
    assert kept['reason'] == bt.UNKNOWN
    [newer] = bt._saved_receipts({'receipts': [_receipt('new', reason='x')]})
    assert 'reason' not in newer


def test_waiting_lists_show_the_reason_on_an_unknown_pending_row():
    state = {'boards': {'cards': {'decisions': {
        'a|k': _told(status='pending', via='v', label='A: w',
                     reason=bt.UNKNOWN),
        'b|k': _told(status='pending', via='v', label='B: w')}}},
        'receipts': [_receipt('pending', via='v', reason=bt.UNKNOWN)]}
    pending, held = bt.waiting_lists(state)
    assert held == []
    by_key = {p['key']: p for p in pending}
    assert by_key['a|k']['reason'] == bt.UNKNOWN
    assert 'reason' not in by_key['b|k']
    assert by_key['fixed']['reason'] == bt.UNKNOWN


# ----------------------------------------------------- the old-format email ---

OLD_BODY = """Couldn't check everything: could not read Cursor Tasks: Could not find database abc; could not read the Roadmap: API token is invalid.
Fix: open Cursor Tasks in Notion, the ... menu, Connections, and add the DailyNest integration.

I fixed these cards:
- Fixed one: PR 5 merged on Sep 9

These need you to decide, so I left them alone:
- Stale waiting card: waiting on you for 39 days
- Closed one: waiting on you, but PR 493 was closed without merging on Sep 24
- Merged one: waiting on you, but PR 248 already merged on Sep 22. Is anything still yours to do?
- Tool card: says Codex is on it, but nothing has changed in 25 days
- Plan: phase 2: waiting on you for 31 days
- Old roadmap project: ticked Done but its status says In progress
- Blank roadmap project: ticked Done but its status says nothing
- Something else entirely

Nothing was deleted. Every change has a note on its card.
"""


def test_an_old_format_email_is_read_back_into_decisions_and_outages():
    parsed = bt.parse_old_report(OLD_BODY)
    assert parsed['decisions'] == [
        ('Stale waiting card', 'waiting_long', ()),
        ('Closed one', 'waiting_pr_closed', ('493',)),
        ('Merged one', 'waiting_pr_merged', ('248',)),
        ('Plan: phase 2', 'waiting_long', ()),
        ('Old roadmap project', 'done_not_shipped', ('In progress',)),
        ('Blank roadmap project', 'done_not_shipped', ('',)),
    ]
    assert parsed['unread'] == {'cards': 'not_shared',
                                'roadmap': 'unauthorized'}
    assert not any(d[1] == 'tool_stale' for d in parsed['decisions'])
    assert bt.parse_old_report('') == {'decisions': [], 'unread': {}}
    assert bt.parse_old_report(None) == {'decisions': [], 'unread': {}}


# --------------------------------------------------------- reconcile_legacy ---

def _old(*decisions, unread=None, day='2026-09-25'):
    return {'incident_key': f'board-tidy:{day}', 'day': day,
            'decisions': list(decisions), 'unread': unread or {}}


def _cur(name, kind='waiting_long', legacy=(), page=None):
    page = page or name.lower().replace(' ', '-')
    f = _flag(page, why=f'{name} sentence', kind=kind, name=name,
              legacy=legacy)
    return f


def _legacy_state(**extra):
    return dict({'last_run_day': '2026-09-25', 'last_flags': 'abc'}, **extra)


def test_a_state_without_old_emails_or_with_a_board_done_is_left_alone():
    r = _result(flags=[_cur('A')])
    for state in ({}, {'last_run_day': '2026-09-25'},
                  _legacy_state(boards={'cards': {'decisions': {}},
                                        'roadmap': {'decisions': {}}})):
        assert bt.reconcile_legacy(r, state, '2026-09-26', reports=[]) == (
            state, None)


def test_matching_decisions_are_kept_quiet_and_new_ones_are_left_to_report():
    r = _result(flags=[_cur('A'), _cur('B', kind='waiting_pr_closed',
                                       legacy=('493',)),
                       _cur('Fresh')])
    r['roadmap']['flags'] = [_cur('R', kind='done_not_shipped',
                                  legacy=('In progress',), page='r1')]
    state = _legacy_state()
    snapshot = json.dumps([state, r], sort_keys=True)
    report = _old(('A', 'waiting_long', ()),
                  ('B', 'waiting_pr_closed', ('493',)),
                  ('R', 'done_not_shipped', ('In progress',)))
    out, summary = bt.reconcile_legacy(r, state, '2026-09-26',
                                       reports=[report])
    assert json.dumps([state, r], sort_keys=True) == snapshot
    cards = out['boards']['cards']
    assert 'legacy' not in cards
    assert sorted(cards['decisions']) == ['a|waiting_long',
                                          'b|waiting_pr_closed']
    entry = cards['decisions']['a|waiting_long']
    assert entry['status'] == 'reported' and entry['since'] == '2026-09-25'
    assert entry['via'] == 'board-tidy:2026-09-25'
    assert entry['label'] == 'A: A sentence'
    assert out['boards']['roadmap']['decisions']['r1|done_not_shipped']
    assert summary['new'] == ['Fresh: Fresh sentence']
    assert len(summary['matched']) == 3 and summary['ambiguous'] == []
    complete = {'incident_key': 'board-tidy:2026-09-25', 'day': '2026-09-25'}
    assert summary['last_complete_read'] == {'cards': complete,
                                             'roadmap': complete}
    # What was left out is new to the planner, so it gets reported.
    plan = bt.plan_report(r, out, '2026-09-26')
    assert [f['name'] for f in plan['new_flags']] == ['Fresh']
    json.dumps(out)


def test_look_alikes_with_fewer_old_lines_are_held_for_review():
    r = _result(flags=[_cur('Twin', page='t1'), _cur('Twin', page='t2'),
                       _cur('Solo', page='s1')])
    report = _old(('Twin', 'waiting_long', ()), ('Solo', 'waiting_long', ()))
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[report])
    entries = out['boards']['cards']['decisions']
    assert entries['t1|waiting_long']['reason'] == 'ambiguous_match'
    assert entries['t2|waiting_long']['status'] == 'held'
    assert entries['s1|waiting_long']['status'] == 'reported'
    assert summary['ambiguous'] == ['Twin: Twin sentence'] * 2


def test_as_many_old_lines_as_look_alikes_matches_them_all():
    r = _result(flags=[_cur('Twin', page='t1'), _cur('Twin', page='t2')])
    report = _old(('Twin', 'waiting_long', ()), ('Twin', 'waiting_long', ()))
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[report])
    assert {e['status'] for e in
            out['boards']['cards']['decisions'].values()} == {'reported'}
    assert summary['ambiguous'] == []


def test_no_old_email_holds_everything_open():
    r = _result(flags=[_cur('A'), _cur('B')])
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[])
    entries = out['boards']['cards']['decisions']
    assert {e['reason'] for e in entries.values()} == {'no_complete_read'}
    assert summary['last_complete_read'] == {'cards': None, 'roadmap': None}
    assert len(summary['ambiguous']) == 2


def test_a_card_seen_only_in_part_still_matches_by_its_name():
    r = _result(flags=[_cur('Closed one', page='c1')])
    r['cards']['unsure'] = ['c1']
    report = _old(('Closed one', 'waiting_pr_closed', ('493',)))
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[report])
    assert out['boards']['cards']['decisions'][
        'c1|waiting_long']['status'] == 'reported'
    assert summary['new'] == []


def test_an_unread_board_stays_legacy_and_seeds_a_matching_outage():
    r = _result(flags=[_cur('A')])
    r['cards'].update(read=False, error='x', error_kind='not_shared')
    r['cards']['flags'] = []
    report = _old(unread={'cards': 'not_shared'})
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[report])
    cards = out['boards']['cards']
    assert cards['legacy'] is True
    assert cards['failure']['status'] == 'reported'
    assert cards['failure']['since'] == '2026-09-25'
    assert summary == {
        'last_complete_read': {'roadmap': {
            'incident_key': 'board-tidy:2026-09-25', 'day': '2026-09-25'}},
        'matched': [], 'new': [], 'ambiguous': []}
    plan = bt.plan_report(r, out, '2026-09-26')
    assert plan['old_failures'] and not plan['new_failures']
    assert plan['boards']['cards']['legacy'] is True

    differs = _old(unread={'cards': 'unauthorized'})
    out, _ = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                 reports=[differs])
    assert 'failure' not in out['boards']['cards']


# ----------------------------------------------------------- the email text ---

def test_the_email_separates_fixed_from_did_not_save_and_never_quotes_errors():
    r = _result(changed=[
        {'name': 'Moved', 'why': 'PR 5 merged on Sep 9', 'id': 'p1',
         'noted': True},
        {'name': 'Stuck', 'why': 'PR 6 merged on Sep 9', 'id': 'p2',
         'set': {'Column': 'Done'}, 'error': 'secret raw text 123',
         'error_kind': 'rejected'}])
    subject, body = bt.build_email(r, bt.plan_report(r, {}, '2026-09-26'))
    assert subject == ('[DailyNest] Board tidy: fixed 1, 0 for you, '
                       '1 fix did not save')
    assert body.index('I fixed these cards:') < body.index('did not save')
    fixed, unsaved = body.split('I tried to fix these')
    assert 'Moved' in fixed and 'Stuck' not in fixed
    assert 'Stuck: PR 6 merged on Sep 9. Not saved: Notion rejected the ' \
        'request.' in unsaved
    assert 'secret raw text' not in body
    assert body.rstrip().endswith('Each card I fixed has a note saying what '
                                  'changed.')


def test_the_subject_counts_several_failed_saves_and_unread_boards():
    r = _result(changed=[
        {'name': n, 'why': 'w', 'id': n, 'set': {}, 'error': 'x'}
        for n in ('a', 'b')])
    r['cards'].update(read=False, error='x', error_kind='not_shared')
    r['roadmap'].update(read=False, error='y', error_kind='other')
    r['cards']['changed'] = []
    r['roadmap']['changed'] = [
        {'name': n, 'why': 'w', 'id': n, 'set': {}, 'error': 'x'}
        for n in ('a', 'b')]
    subject, body = bt.build_email(r, bt.plan_report(r, {}, '2026-09-26'))
    assert subject.endswith('fixed 0, 0 for you, could not read Cursor Tasks '
                            'and the Roadmap')
    r['roadmap'].update(read=True)
    subject, _ = bt.build_email(r, bt.plan_report(r, {}, '2026-09-26'))
    assert '2 fixes did not save' in subject


def test_the_closing_line_drops_the_note_claim_when_a_note_failed():
    r = _result(changed=[{'name': 'Moved', 'why': 'w', 'id': 'p1',
                          'noted': False}])
    _, body = bt.build_email(r, bt.plan_report(r, {}, '2026-09-26'))
    assert 'but I could not leave a note on the card' in body
    assert 'Each card I fixed has a note' not in body
    assert body.rstrip().endswith('Nothing was deleted.')
    r = _result(flags=[_flag()])
    _, body = bt.build_email(r, bt.plan_report(r, {}, '2026-09-26'))
    assert 'Each card I fixed' not in body


def test_a_dry_read_never_says_it_fixed_or_noted_anything(github):
    result = bt.tidy(FakeClient(_boards()), write=False, now=NOW,
                     deployed='b' * 40)
    _, body = bt.build_email(result)
    assert 'I would fix these cards:' in body
    assert 'I fixed these cards' not in body
    assert 'has a note' not in body


def test_an_outage_whose_email_never_arrived_is_not_called_already_told():
    r = _result()
    r['cards'].update(read=False, error='x', error_kind='not_shared')
    r['roadmap']['changed'] = [{'name': 'Moved', 'why': 'w', 'id': 'p1',
                                'noted': True}]

    def body_when(status):
        state = {'boards': {'cards': {'decisions': {}, 'failure': {
            'category': 'not_shared', 'since': '2026-09-25', 'occ': 1,
            'status': status, 'via': 'k'}}}}
        plan = bt.plan_report(r, state, '2026-09-26')
        assert plan['old_failures'] and not plan['new_failures']
        return bt.build_email(r, plan)[1]

    assert 'I already told you about' in body_when('reported')
    for status in ('pending', 'held'):
        body = body_when(status)
        assert "Still couldn't read Cursor Tasks, so I kept" in body
        assert 'already told you' not in body


def test_a_failed_move_is_recorded_with_a_safe_category(github):
    class Rejecting(FakeClient):
        def set_db_properties(self, page_id, updates):
            raise _CodeError('raw detail', code='validation_error')

        def update_page_content(self, page_id, text):
            raise RuntimeError('no note')

    result = bt.tidy(Rejecting({bt.ROADMAP_DB: [_row(
        9, {'Status': 'Shipped', 'Done': False})]}), write=True, now=NOW,
        deployed='b' * 40)
    [c] = result['roadmap']['changed']
    assert c['error'] == 'raw detail' and c['error_kind'] == 'rejected'
    assert 'noted' not in c
    client = FakeClient({bt.ROADMAP_DB: [_row(
        9, {'Status': 'Shipped', 'Done': False})]})
    ok = bt.tidy(client, write=True, now=NOW, deployed='b' * 40)
    assert ok['roadmap']['changed'][0]['noted'] is True

    class NoNote(FakeClient):
        def update_page_content(self, page_id, text):
            raise RuntimeError('no note')

    noted = bt.tidy(NoNote({bt.ROADMAP_DB: [_row(
        9, {'Status': 'Shipped', 'Done': False})]}), write=True, now=NOW,
        deployed='b' * 40)
    assert noted['roadmap']['changed'][0]['noted'] is False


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
    import app_state
    assert app_state.get(bt.STATE_KEY) is not None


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


# ------------------------------------- can the saved state be trusted? ---

def _full_state():
    return {
        'last_run_day': '2026-09-25', 'last_changed': 2, 'next_occurrence': 4,
        'last_flags': 'abc', 'something_new': {'ignored': True},
        'boards': {
            'cards': {
                'decisions': {
                    'c1|waiting_long': {'since': '2026-09-01',
                                        'status': 'reported', 'occ': 1},
                    'c2|waiting_long': '2026-09-02',
                },
                'failure': {'category': 'not_shared', 'since': '2026-09-03',
                            'status': 'reported'},
            },
            'roadmap': {'decisions': {}},
        },
        'receipts': [{'via': 'board-tidy:2026-09-24:abc', 'day': '2026-09-24',
                      'status': 'new',
                      'fixes': [{'board': 'cards', 'id': 'c7',
                                 'name': 'Merged but stuck'}]}],
    }


@pytest.mark.parametrize('state', [
    {},
    {'last_run_day': '2026-09-25', 'last_changed': 0, 'last_flags': 'abc'},
    _full_state(),
])
def test_a_usable_state_has_no_problem(state):
    assert bt.state_problem(state) is None


@pytest.mark.parametrize('state', [['a'], 'text', None, 5])
def test_a_state_that_is_not_an_object_has_a_problem(state):
    assert bt.state_problem(state) == 'state_not_object'


@pytest.mark.parametrize('state', [
    {'last_run_day': 5},
    {'last_flags': ['x']},
    {'next_occurrence': '4'},
    {'next_occurrence': True},
    {'next_occurrence': 1.5},
    {'boards': []},
    {'boards': {'cards': []}},
    {'boards': {'cards': {'decisions': 5}}},
    {'boards': {'cards': {'decisions': {'k': 5}}}},
    {'boards': {'cards': {'decisions': {'k': None}}}},
    {'boards': {'cards': {'decisions': {'k': {'status': 'bogus'}}}}},
    {'boards': {'cards': {'decisions': {'k': {'status': 7}}}}},
    {'boards': {'cards': {'failure': 'oops'}}},
    {'receipts': {}},
    {'receipts': ['x']},
    {'receipts': [{'fixes': 'x'}]},
])
def test_a_state_with_a_wrong_typed_piece_has_a_problem(state):
    assert bt.state_problem(state) == 'state_invalid_shape'


def test_a_decision_entry_without_a_status_is_fine():
    state = {'boards': {'cards': {'decisions': {'k': {'since': 'x'}}}}}
    assert bt.state_problem(state) is None


def _put_raw(raw):
    import app_state
    app_state.set(bt.STATE_KEY, raw)


def _unreadable_read(monkeypatch):
    from database import Database

    def boom(self, *a, **k):
        raise RuntimeError('database is locked')

    monkeypatch.setattr(Database, 'get_app_state', boom)


def test_load_state_on_an_empty_table_with_no_file_is_a_first_run():
    import app_state
    assert bt.load_state() == ({}, None)
    assert app_state.get(bt.STATE_KEY) is None


def test_load_state_returns_a_saved_state():
    saved_state = _full_state()
    bt.write_state(saved_state)
    assert bt.load_state() == (saved_state, None)


def test_load_state_says_so_when_the_read_fails(monkeypatch):
    _unreadable_read(monkeypatch)
    assert bt.load_state() == (None, 'state_read_failed')
    assert bt.read_state() == {}


@pytest.mark.parametrize('raw, code', [
    ('{ not json', 'state_not_json'),
    ('["a list"]', 'state_not_object'),
    (json.dumps({'boards': []}), 'state_invalid_shape'),
])
def test_load_state_names_a_saved_value_it_cannot_use(raw, code):
    _put_raw(raw)
    assert bt.load_state() == (None, code)
    assert bt.read_state() == {}


def test_load_state_carries_a_usable_old_file_across_once():
    import app_state
    _write_legacy_file(last_run_day='2026-09-25', last_flags='old')
    assert bt.load_state() == (
        {'last_run_day': '2026-09-25', 'last_flags': 'old'}, None)
    assert app_state.get(bt.STATE_KEY) is not None
    bt.write_state({'last_run_day': '2026-09-26'})
    assert bt.load_state() == ({'last_run_day': '2026-09-26'}, None)


@pytest.mark.parametrize('content', ['{ not json', '["a list"]',
                                     '{"boards": []}'])
def test_load_state_refuses_an_old_file_it_cannot_use(content):
    import app_state
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        fh.write(content)
    assert bt.load_state() == (None, 'legacy_file_invalid')
    assert app_state.get(bt.STATE_KEY) is None
    with open(bt.state_path(), encoding='utf-8') as fh:
        assert fh.read() == content
    assert bt.read_state() == {}


def test_load_state_says_so_when_the_old_file_cannot_be_carried(monkeypatch):
    from database import Database

    def boom(self, *a, **k):
        raise RuntimeError('database is locked')

    _write_legacy_file(last_run_day='2026-09-25')
    monkeypatch.setattr(Database, 'set_app_state', boom)
    assert bt.load_state() == (None, 'legacy_carry_failed')
    assert bt.read_state() == {}


def test_a_database_row_wins_over_an_old_file():
    _write_legacy_file(last_flags='old')
    bt.write_state({'last_run_day': '2026-09-26'})
    assert bt.load_state() == ({'last_run_day': '2026-09-26'}, None)


def test_a_bad_old_file_is_ignored_when_the_database_has_a_state():
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        fh.write('{ not json')
    bt.write_state({'last_run_day': '2026-09-26'})
    assert bt.load_state() == ({'last_run_day': '2026-09-26'}, None)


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
    assert body['view'] == 'inventory'
    assert body['inventory']['label'].startswith('Inventory')
    assert body['inventory']['subject'].startswith('[DailyNest] Board tidy')
    assert 'email_preview' not in body
    assert client.updates == []


def test_admin_route_lists_owner_work_and_has_no_reconcile_action(
        monkeypatch, github):
    monkeypatch.setenv('ADMIN_KEY', 'k' * 20)
    import notion_api
    import web_server
    boards = _boards()
    boards[bt.CURSOR_TASKS_DB].append(
        _row(5, card('Test', 'Live', 'Codex'), edited_days=25,
             title='Tool card'))
    client = FakeClient(boards)
    monkeypatch.setattr(notion_api, 'NotionClient', lambda: client)
    bt.write_state({'last_run_day': '2026-09-25', 'boards': {'cards': {
        'decisions': {'p|k': _told(status='held', reason='ambiguous_match',
                                   label='A: w')}}}})
    before = bt.read_state()
    app = web_server.app.test_client()
    url = '/admin/board-tidy?key=' + 'k' * 20

    plain = app.get(url)
    assert plain.status_code == 200
    owner = plain.get_json()['inventory']['owner_work']
    assert owner['label'].startswith('Owner work: for whoever holds the card')
    [item] = owner['items']        # the route reads the real clock
    assert item.startswith('Tool card: says Codex is on it, but nothing has '
                           'changed in ')
    assert 'Tool card' not in plain.get_json()['inventory']['body']

    for answer in ('resend', 'delivered', 'sometimes'):
        resp = app.get(url + f'&reconcile={answer}')
        assert resp.status_code == 200
        assert resp.get_json()['view'] == 'inventory'
        assert [h['key'] for h in resp.get_json()['held']] == ['p|k']
    assert bt.read_state() == before


def test_the_source_never_reaches_into_the_outbox_module_privately():
    with open(bt.__file__, encoding='utf-8') as fh:
        assert 'founder_ops._' not in fh.read()


# ----------------------------------------------------- the read-only view ---

def _write_legacy_file(**state):
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        json.dump(state, fh)


def test_peek_state_reads_the_old_file_without_carrying_it_across():
    import app_state
    _write_legacy_file(last_run_day='2026-09-25', last_flags='abc')
    assert bt.peek_state() == {'last_run_day': '2026-09-25',
                               'last_flags': 'abc'}
    assert app_state.get(bt.STATE_KEY) is None
    assert bt.read_state()['last_flags'] == 'abc'      # the nightly run does
    assert app_state.get(bt.STATE_KEY) is not None


def test_peek_state_prefers_the_database_row_over_the_file():
    _write_legacy_file(last_flags='old')
    bt.write_state({'last_run_day': '2026-09-26'})
    assert bt.peek_state() == {'last_run_day': '2026-09-26'}


def test_peek_state_reads_anything_malformed_as_empty(monkeypatch):
    import app_state
    assert bt.peek_state() == {}                        # nothing anywhere
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        fh.write('{ not json')
    assert bt.peek_state() == {}
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        fh.write('["a list"]')
    assert bt.peek_state() == {}
    app_state.set(bt.STATE_KEY, '{ not json')
    assert bt.peek_state() == {}
    app_state.set(bt.STATE_KEY, '[1]')
    assert bt.peek_state() == {}

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'get', boom)
    assert bt.peek_state() == {}


def test_the_inventory_writes_nothing_even_with_an_old_state_file(
        monkeypatch, github):
    """An old state file on disk and an empty state table, and `read_state`
    is never called first: the view reads the file as it is and the table
    stays empty."""
    import app_state
    from database import Database
    _write_legacy_file(last_run_day='2026-09-25', last_flags='abc')

    # Counted, not blocked: a blocked write would be swallowed by the
    # carry-across helper and could hide the very thing this test is for.
    writes = []
    real = Database.set_app_state

    def counted(self, key, value):
        writes.append(key)
        return real(self, key, value)

    monkeypatch.setattr(Database, 'set_app_state', counted)
    client = FakeClient({bt.CURSOR_TASKS_DB: [
        _row(1, card('Waiting on you', 'On hold', 'Alix herself'),
             edited_days=40, title='Stale waiting card')]})
    result = bt.inventory_view(client, now=NOW)
    assert result['migration']['ambiguous'] == [
        'Stale waiting card: waiting on you for 40 days']
    assert writes == []
    assert app_state.get(bt.STATE_KEY) is None
    assert client.updates == [] and client.notes == []
    with open(bt.state_path(), encoding='utf-8') as fh:
        assert json.load(fh) == {'last_run_day': '2026-09-25',
                                 'last_flags': 'abc'}


# ------------------------------------------------------- the retry window ---

def _outbox_row(payload):
    return {'eligibility': payload if isinstance(payload, str)
            else json.dumps(payload)}


def test_the_retry_deadline_reads_aware_naive_and_z_stamps():
    want = datetime(2026, 9, 26, 12, 0)
    for stamp in ('2026-09-26T12:00:00+00:00', '2026-09-26T12:00:00',
                  '2026-09-26T12:00:00Z', '2026-09-26T08:00:00-04:00'):
        assert bt.retry_deadline(_outbox_row({'retry_until': stamp})) == want


def test_the_retry_deadline_is_none_when_the_row_does_not_say():
    for row in (_outbox_row({}), _outbox_row({'retry_until': ''}),
                _outbox_row({'retry_until': 'soon'}),
                _outbox_row('{ not json'), _outbox_row('["a list"]'),
                _outbox_row('"a string"'), {'eligibility': None}, {}, None):
        assert bt.retry_deadline(row) is None


# ------------------------------------------------------------- owner work ---

def test_a_stale_tool_card_is_owner_work_not_a_decision(github):
    client = FakeClient({bt.CURSOR_TASKS_DB: [
        _row(1, card('Test', 'Live', 'Codex'), edited_days=25,
             title='Tool card')]})
    result = bt.tidy(client, write=False, now=NOW, deployed='b' * 40)
    assert result['cards']['flags'] == []
    [work] = result['cards']['owner_work']
    assert work['kind'] == 'tool_stale' and work['name'] == 'Tool card'
    assert work['key'] == 'id1|tool_stale|Codex'
    assert result['roadmap']['owner_work'] == []
    assert bt.build_email(result) is None
    plan = bt.plan_report(result, {}, '2026-09-26')
    assert plan['new_flags'] == [] and plan['boards']['cards'] == {
        'decisions': {}}


def test_an_email_never_lists_or_counts_owner_work():
    r = _result(flags=[_flag('p1')])
    r['cards']['owner_work'] = [dict(_flag('t1', kind='tool_stale'),
                                     name='Tool card')]
    subject, body = bt.build_email(r)
    assert subject == '[DailyNest] Board tidy: fixed 0, 1 for you'
    assert 'Tool card' not in body
    r['cards']['flags'] = []
    assert bt.build_email(r) is None


# --------------------------------------------------------------- receipts ---

def _fix(page='f1', day='2026-09-24', occ=4, board='cards', noted=True,
         **extra):
    out = {'board': board, 'id': page, 'name': f'Card {page}',
           'why': 'PR 5 merged on Sep 9', 'set': {'Column': 'Done'},
           'occ': occ, 'noted': noted, 'day': day}
    out.update(extra)
    return out


def _receipt(status='new', via='board-tidy:2026-09-24:abc', day='2026-09-24',
             fixes=None, **extra):
    out = {'via': via, 'day': day, 'status': status,
           'fixes': fixes if fixes is not None else [_fix()]}
    out.update(extra)
    return out


def test_a_fix_report_the_outbox_did_not_take_is_carried_first_and_late():
    tonight = {'name': 'Fresh', 'why': 'PR 6 merged on Sep 25', 'id': 'f2',
               'set': {'Column': 'Done'}, 'noted': True}
    r = _result(changed=[tonight])
    state = {'next_occurrence': 9, 'receipts': [_receipt('new')]}
    snapshot = json.dumps([r, state], sort_keys=True)
    plan = bt.plan_report(r, state, '2026-09-26')
    assert json.dumps([r, state], sort_keys=True) == snapshot
    assert [c['name'] for c in plan['fixed']] == ['Card f1', 'Fresh']
    assert plan['fixed'][0]['late'] == '2026-09-24'
    assert 'late' not in plan['fixed'][1]
    assert plan['fixed'][0]['occ'] == 4 and plan['fixed'][1]['occ'] == 9
    assert plan['fixed'][1]['day'] == '2026-09-26'
    assert plan['receipts'] == []
    assert [f['id'] for f in plan['fix_records']] == ['f1', 'f2']
    assert [f['day'] for f in plan['fix_records']] == ['2026-09-24',
                                                       '2026-09-26']
    assert 'cards|fixed|f1|Column=Done|4' in plan['identities']
    assert 'cards|fixed|f2|Column=Done|9' in plan['identities']
    assert plan['next_occurrence'] == 10
    json.dumps(plan)
    _, body = bt.build_email(r, plan)
    assert '- Card f1: PR 5 merged on Sep 9 (fixed Sep 24)' in body
    assert '- Fresh: PR 6 merged on Sep 25\n' in body


def test_a_carried_fix_alone_is_enough_for_an_email_on_a_quiet_night():
    r = _result()
    plan = bt.plan_report(r, {'receipts': [_receipt('new', fixes=[
        _fix(noted=False)])]}, '2026-09-26')
    subject, body = bt.build_email(r, plan)
    assert subject == '[DailyNest] Board tidy: fixed 1, 0 for you'
    assert ('- Card f1: PR 5 merged on Sep 9 (fixed Sep 24) (the change '
            'saved, but I could not leave a note on the card)') in body
    assert 'Each card I fixed has a note' not in body


def test_pending_and_held_receipts_are_kept_and_an_old_held_one_is_dropped():
    state = {'receipts': [
        _receipt('pending', via='p'),
        _receipt('held', via='h', day='2026-08-27', reason='x'),     # 30 days
        _receipt('held', via='old', day='2026-08-26', reason='x'),   # 31 days
    ]}
    plan = bt.plan_report(_result(), state, '2026-09-26')
    assert [r['via'] for r in plan['receipts']] == ['p', 'h']
    assert plan['fixed'] == [] and plan['fix_records'] == []
    assert bt.build_email(_result(), plan) is None
    plan['receipts'][0]['status'] = 'changed'
    assert state['receipts'][0]['status'] == 'pending'


def test_remember_receipts_for_each_outcome():
    r = _result(changed=[{'name': 'Fresh', 'why': 'w', 'id': 'f2',
                          'set': {'Column': 'Done'}, 'noted': True}])
    state = {'receipts': [_receipt('new'), _receipt('pending', via='p')]}
    plan = bt.plan_report(r, state, '2026-09-26')
    before = json.dumps(plan, sort_keys=True)

    assert bt.remember_receipts(plan, bt.REPORTED, 'k', '2026-09-26') == [
        _receipt('pending', via='p')]
    for status in (bt.NEW, bt.PENDING):
        out = bt.remember_receipts(plan, status, 'k', '2026-09-26')
        assert [x['via'] for x in out] == ['p', 'k']
        assert out[1]['status'] == status and 'reason' not in out[1]
        assert [f['id'] for f in out[1]['fixes']] == ['f1', 'f2']
    held = bt.remember_receipts(plan, bt.HELD, 'k', '2026-09-26',
                                reason='outbox_needs_attention')
    assert held[1]['reason'] == 'outbox_needs_attention'
    assert json.dumps(plan, sort_keys=True) == before
    json.dumps(held)

    quiet = bt.plan_report(_result(), {}, '2026-09-26')
    assert bt.remember_receipts(quiet, bt.NEW, None, '2026-09-26') == []


def test_settling_receipts_asks_the_outbox_once_per_email():
    state = {'next_occurrence': 3, 'boards': {'cards': {'decisions': {
        'a|k': _told(status='pending', via='one')}}}, 'receipts': [
            _receipt('pending', via='one'),
            _receipt('pending', via='gave-up'),
            _receipt('pending', via='gone'),
            _receipt('pending', via='waiting'),
            _receipt('pending', via='unknown'),
            _receipt('new', via='never-asked'),
            _receipt('held', via='already', reason='x')]}
    snapshot = json.dumps(state, sort_keys=True)
    answers = {'one': 'sent', 'gave-up': 'needs_attention', 'gone': 'missing',
               'waiting': 'pending', 'unknown': None}
    asked = []

    def lookup(key):
        asked.append(key)
        return answers[key]

    out = bt.settle_pending(state, lookup)
    assert json.dumps(state, sort_keys=True) == snapshot
    assert sorted(asked) == sorted(set(asked)) == sorted(answers)
    got = {r['via']: r for r in out['receipts']}
    assert 'one' not in got
    assert got['gave-up']['status'] == 'held'
    assert got['gave-up']['reason'] == 'outbox_needs_attention'
    assert got['gone']['reason'] == 'outbox_row_missing'
    assert got['waiting']['status'] == got['unknown']['status'] == 'pending'
    assert got['never-asked']['status'] == 'new'
    assert got['already']['status'] == 'held'
    assert out['boards']['cards']['decisions']['a|k']['status'] == 'reported'
    assert 'receipts' not in bt.settle_pending({}, lookup)


def test_waiting_lists_show_each_fix_of_a_pending_or_held_receipt():
    state = {'receipts': [
        _receipt('new', via='n'),
        _receipt('pending', via='p', fixes=[_fix('f1'), _fix(
            'r1', board='roadmap', day='2026-09-25')]),
        _receipt('held', via='h', reason='outbox_row_missing',
                 fixes=[_fix('f3')])]}
    pending, held = bt.waiting_lists(state)
    assert pending == [
        {'board': 'Cursor Tasks', 'key': 'fixed', 'id': 'f1',
         'label': 'Card f1: PR 5 merged on Sep 9', 'since': '2026-09-24',
         'via': 'p'},
        {'board': 'the Roadmap', 'key': 'fixed', 'id': 'r1',
         'label': 'Card r1: PR 5 merged on Sep 9', 'since': '2026-09-25',
         'via': 'p'}]
    assert held == [{'board': 'Cursor Tasks', 'key': 'fixed', 'id': 'f3',
                     'label': 'Card f3: PR 5 merged on Sep 9',
                     'since': '2026-09-24', 'via': 'h',
                     'reason': 'outbox_row_missing'}]


def test_saved_receipts_tolerate_anything_malformed():
    for state in (None, [], {'receipts': 'no'}, {'receipts': {'a': 1}},
                  {'receipts': ['x', 5, None]}):
        assert bt._saved_receipts(state) == []
    messy = {'receipts': [
        _receipt('reported'), _receipt('bogus'),
        _receipt('pending', fixes='no'), _receipt('pending', fixes=[]),
        _receipt('pending', fixes=[5, {'board': 'cards', 'name': 'n'},
                                   _fix(id='', name='x'),
                                   dict(_fix('g'), board='elsewhere'),
                                   dict(_fix('ok'), occ='7', noted='yes',
                                        set='no')]),
    ]}
    [kept] = bt._saved_receipts(messy)
    assert [f['id'] for f in kept['fixes']] == ['ok']
    assert kept['fixes'][0]['occ'] == 0 and kept['fixes'][0]['noted'] is None
    assert kept['fixes'][0]['set'] == {}
    json.dumps(kept)


# ------------------------------------------- each board's last complete read ---

def test_the_last_complete_read_skips_emails_that_could_not_read_the_board():
    partial = _old(unread={'cards': 'not_shared'}, day='2026-09-25')
    complete = _old(('A', 'waiting_long', ()), day='2026-09-24')
    reports = [partial, complete]
    snapshot = json.dumps(reports, sort_keys=True)
    assert bt.last_complete_read(reports, 'cards') is complete
    assert bt.last_complete_read(reports, 'roadmap') is partial
    assert bt.last_complete_read([partial], 'cards') is None
    assert bt.last_complete_read([], 'cards') is None
    assert json.dumps(reports, sort_keys=True) == snapshot


def test_each_board_is_matched_against_its_own_last_complete_read():
    r = _result(flags=[_cur('A')])
    r['roadmap']['flags'] = [_cur('R', kind='done_not_shipped',
                                  legacy=('In progress',), page='r1')]
    newer = _old(('R', 'done_not_shipped', ('In progress',)),
                 unread={'cards': 'not_shared'}, day='2026-09-25')
    older = _old(('A', 'waiting_long', ()), day='2026-09-24')
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[newer, older])
    assert summary['last_complete_read'] == {
        'cards': {'incident_key': 'board-tidy:2026-09-24',
                  'day': '2026-09-24'},
        'roadmap': {'incident_key': 'board-tidy:2026-09-25',
                    'day': '2026-09-25'}}
    assert out['boards']['cards']['decisions']['a|waiting_long'][
        'via'] == 'board-tidy:2026-09-24'
    assert out['boards']['roadmap']['decisions']['r1|done_not_shipped'][
        'via'] == 'board-tidy:2026-09-25'
    assert summary['new'] == [] and len(summary['matched']) == 2


def test_no_email_ever_read_a_board_holds_what_is_open_on_it():
    r = _result(flags=[_cur('A')])
    only_partial = _old(unread={'cards': 'not_shared'})
    out, summary = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                       reports=[only_partial])
    assert summary['last_complete_read'] == {
        'cards': None,
        'roadmap': {'incident_key': 'board-tidy:2026-09-25',
                    'day': '2026-09-25'}}
    entry = out['boards']['cards']['decisions']['a|waiting_long']
    assert entry['status'] == 'held' and entry['reason'] == 'no_complete_read'


def test_an_unread_board_is_matched_against_the_newest_email_only():
    r = _result()
    r['cards'].update(read=False, error='x', error_kind='not_shared')
    newest = _old(unread={'cards': 'unauthorized'}, day='2026-09-25')
    older = _old(unread={'cards': 'not_shared'}, day='2026-09-24')
    out, _ = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                 reports=[newest, older])
    assert 'failure' not in out['boards']['cards']
    out, _ = bt.reconcile_legacy(r, _legacy_state(), '2026-09-26',
                                 reports=[older, newest])
    assert out['boards']['cards']['failure']['category'] == 'not_shared'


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
