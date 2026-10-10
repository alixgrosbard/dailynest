"""The nightly tidy keeps Alix's project list true.

The list is the Roadmap's `Now` field, shown as "Projects right now" on the
What's happening now page. Born 2026-10-10: projects kept dropping off her
radar (the Postgres move was missing from her hand-written table) because
each session updated a different board, or none.
"""

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import board_tidy as bt  # noqa: E402

NOW = datetime(2026, 10, 10, 8, 10, tzinfo=timezone.utc)
LINK = 'https://github.com/alixgrosbard/dailynest/pull/{}'.format


@pytest.fixture(autouse=True)
def _own_database(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'tidy.db'))


def ago(days):
    return (NOW - timedelta(days=days)).isoformat().replace('+00:00', 'Z')


def card(column, where='', who='', link=None, project=None):
    props = {'Column': column, 'Where it is': where, "Who's on it": who}
    if link:
        props['Link'] = LINK(link)
    if project:
        props['Project'] = project
    return props


def project(now='', who='', source='https://notion/page', **extra):
    props = {'Now': now, "Who's on it": who, 'Source page': source,
             'Done': False}
    props.update(extra)
    return props


def moved(change):
    return {k: v[1] for k, v in (change or {}).get('set', {}).items()}


# -------------------------------------------------------- decide_project ---

def test_an_active_project_never_falls_off_the_list():
    """Postgres: an AI is on its card, the row had no Now -> back on."""
    cards = [(card('In progress', who='Codex'), ago(1))]
    change, flag = bt.decide_project(project(), cards, ago(40), NOW)
    assert moved(change) == {'Now': 'In progress', "Who's on it": ['Codex']}
    assert flag is None


def test_a_project_nobody_is_on_stays_off_the_list():
    cards = [(card('In progress', who='Codex'), ago(10))]
    assert bt.decide_project(project(), cards, ago(40), NOW) == (None, None)


def test_on_hold_and_needs_alix_are_never_changed():
    cards = [(card('Done', 'Live', link=600), ago(1))]
    for value in ('On hold', 'Needs Alix'):
        change, flag = bt.decide_project(project(now=value), cards,
                                         ago(60), NOW)
        assert change is None and flag is None


def test_every_pr_live_moves_the_project_to_live_with_a_date():
    cards = [(card('Done', 'Live', link=627), ago(1)),
             (card('Done', 'Live', link=629), ago(1))]
    change, _ = bt.decide_project(project(now='In progress'), cards,
                                  ago(1), NOW)
    assert moved(change) == {'Now': 'Live', 'Live since': '2026-10-10'}


def test_every_pr_merged_but_not_live_reads_merged():
    cards = [(card('Done', 'Merged', link=613), ago(1)),
             (card('Done', 'Live', link=598), ago(1))]
    change, _ = bt.decide_project(project(now='In progress'), cards,
                                  ago(1), NOW)
    assert moved(change) == {'Now': 'Merged'}


def test_an_open_card_keeps_the_project_in_progress():
    """Repeats: two PRs live, the permanent-ID card still open."""
    cards = [(card('Done', 'Live', link=627), ago(1)),
             (card('Review', 'Not merged — tested', 'Claude — main account',
                   link=632), ago(1))]
    change, _ = bt.decide_project(
        project(now='In progress', who='Claude — main account'), cards,
        ago(1), NOW)
    assert change is None


def test_whos_on_it_follows_the_open_cards_quietly():
    cards = [(card('Review', who='Codex', link=620), ago(1))]
    change, _ = bt.decide_project(
        project(now='In progress', who='Nobody right now'), cards,
        ago(1), NOW)
    assert moved(change) == {"Who's on it": ['Codex']}
    assert change['note'] is False


def test_a_listed_project_with_no_main_page_is_flagged():
    change, flag = bt.decide_project(project(now='On hold', source=None),
                                     [], ago(1), NOW)
    assert change is None and 'no main page' in flag


def test_a_stale_in_progress_project_is_flagged_not_moved():
    change, flag = bt.decide_project(project(now='In progress'), [],
                                     ago(20), NOW)
    assert change is None and '20 days' in flag


def test_a_finished_roadmap_project_is_left_alone():
    cards = [(card('In progress', who='Codex'), ago(1))]
    assert bt.decide_project(project(Done=True), cards, ago(1),
                             NOW) == (None, None)


def test_a_card_an_ai_is_on_with_no_project_is_flagged():
    assert 'not on your list' in bt.orphan_card_flag(
        card('Build', who='Cursor'), ago(1), NOW).replace("isn't", 'not')
    assert bt.orphan_card_flag(card('Build', who='Cursor', project='x'),
                               ago(1), NOW) is None
    assert bt.orphan_card_flag(card('Build', who='Nobody right now'),
                               ago(1), NOW) is None
    assert bt.orphan_card_flag(card('Done', who='Cursor'),
                               ago(1), NOW) is None


# ------------------------------------------------------------ the whole run ---

class FakeClient:
    def __init__(self, boards, fail=()):
        self.boards, self.fail = boards, set(fail)
        self.updates, self.notes = [], []

    def query_database_pages(self, db_id):
        if db_id in self.fail:
            raise RuntimeError('Could not find database')
        return self.boards.get(db_id, [])

    def set_db_properties(self, page_id, updates):
        self.updates.append((page_id, updates))

    def update_page_content(self, page_id, text):
        self.notes.append((page_id, text))


@pytest.fixture
def no_github(monkeypatch):
    import board_sweep_github as gh
    monkeypatch.setattr(gh, 'pr_state', lambda n: ('open', '', None))
    monkeypatch.setattr(gh, 'available', lambda: True)
    monkeypatch.setattr(gh, 'reset_call_budget', lambda: None)


def _boards():
    pg = '3ce4f2f9-9ec5-8116-9458-c70043ee6fdf'
    return {
        bt.CURSOR_TASKS_DB: [
            {'id': 'c1', 'url': 'u1', 'title': 'Postgres practice copy',
             'properties': card('In progress', 'On hold', 'Codex',
                                project=pg),
             'last_edited_time': ago(1)},
            {'id': 'c2', 'url': 'u2', 'title': 'Loose card',
             'properties': card('Build', '', 'Cursor'),
             'last_edited_time': ago(1)},
        ],
        bt.ROADMAP_DB: [
            {'id': pg, 'url': 'r1', 'title': 'Keep the website responsive',
             'properties': project(**{'Short name': 'Postgres move'}),
             'last_edited_time': ago(30)},
        ],
    }


def test_the_run_puts_an_active_project_back_and_flags_a_loose_card(no_github):
    client = FakeClient(_boards())
    result = bt.tidy(client, write=True, now=NOW, deployed='b' * 40)
    assert [c['name'] for c in result['projects']['changed']] == \
        ['Postgres move']
    by_id = dict(client.updates)
    assert by_id['3ce4f2f9-9ec5-8116-9458-c70043ee6fdf']['Now'] == \
        ('select', 'In progress')
    assert [f['name'] for f in result['projects']['flags']] == ['Loose card']
    subject, body = bt.build_email(result)
    assert 'Postgres move' in body and 'Loose card' in body


def test_unreadable_cards_mean_no_project_judgement(no_github):
    client = FakeClient(_boards(), fail={bt.CURSOR_TASKS_DB})
    result = bt.tidy(client, write=True, now=NOW, deployed='b' * 40)
    assert not result['ok']
    assert result['projects']['changed'] == []
    assert result['projects']['checked'] == 0


def test_a_quiet_refresh_alone_sends_no_email():
    result = {'ok': True, 'github': 'ok',
              'cards': {'changed': [], 'flags': []},
              'roadmap': {'changed': [], 'flags': []},
              'projects': {'changed': [{'name': 'Repeats', 'why': 'x',
                                        'set': {}, 'quiet': True}],
                           'flags': []}}
    assert bt.build_email(result) is None


# ---------------------------------------------------- the Notion helper ---

def test_a_card_project_link_is_read_and_a_multi_choice_is_written():
    from notion_api import NotionClient
    row = NotionClient._parse_database_row(None, {
        'id': 'c1', 'properties': {
            'Name': {'type': 'title', 'title': [{'plain_text': 'card'}]},
            'Project': {'type': 'relation',
                        'relation': [{'id': 'aa-bb'}, {'id': 'cc'}]}}})
    assert row['properties']['Project'] == 'aa-bb, cc'
    assert bt._project_ids(row['properties']) == ['aabb', 'cc']
    payload = NotionClient._typed_property("Who's on it", ['Codex'],
                                           'multi_select')
    assert payload == {"Who's on it": {'multi_select': [{'name': 'Codex'}]}}
