"""The nightly board tidy reports each thing once.

Before this, the founder got the same "decisions waiting on you" list every
night: the sentence carried its age ("40 days", "41 days"), so the list
looked new each morning, and a night with one unreadable board forgot the
other board's list. Every test here drives only `run_scheduled` (plus
`read_state`) through a fake Notion, a fake GitHub and a fake outbox, one
call per simulated night, so ages really grow by a day each time.
"""

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import board_tidy as bt  # noqa: E402
import notifications  # noqa: E402
import notion_api  # noqa: E402

NOW = datetime(2026, 9, 26, 8, 10, tzinfo=timezone.utc)
LINK = 'https://github.com/alixgrosbard/dailynest/pull/{}'.format


def night(n):
    return NOW + timedelta(days=n)


def edited(days_before_night_zero):
    """An absolute stamp, so each later night finds the row one day older."""
    return ((NOW - timedelta(days=days_before_night_zero)).isoformat()
            .replace('+00:00', 'Z'))


@pytest.fixture(autouse=True)
def _own_database(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'tidy.db'))
    monkeypatch.delenv('BOARD_TIDY_ENABLED', raising=False)
    monkeypatch.delenv('RENDER_GIT_COMMIT', raising=False)


class FakeClient:
    def __init__(self):
        self.boards = {bt.CURSOR_TASKS_DB: [], bt.ROADMAP_DB: []}
        self.fail = {}
        self.save_fail = set()
        self.updates = []

    def query_database_pages(self, db_id):
        if db_id in self.fail:
            raise self.fail[db_id]
        return list(self.boards[db_id])

    def set_db_properties(self, page_id, updates):
        if page_id in self.save_fail:
            raise RuntimeError('Notion said no')
        self.updates.append((page_id, updates))

    def update_page_content(self, page_id, text):
        pass


class Outbox:
    def __init__(self):
        self.sent = []
        self.mode = 'submitted'

    def __call__(self, subject, body, **kwargs):
        self.sent.append((subject, body, kwargs))
        if self.mode == 'raise':
            raise RuntimeError('outbox down')
        if self.mode == 'none':
            return None
        return {'status': self.mode, 'durable': True}


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(notion_api, 'NotionClient', lambda: fake)
    return fake


@pytest.fixture
def outbox(monkeypatch):
    box = Outbox()
    monkeypatch.setattr(notifications, 'send_alert_email', box)
    return box


@pytest.fixture
def github(monkeypatch):
    import board_sweep as bs
    import board_sweep_github as gh
    answers = {493: ('closed', '2026-09-24', None),
               494: ('closed', '2026-09-25', None),
               495: ('merged', '2026-09-22', None)}
    monkeypatch.setattr(gh, 'pr_state',
                        lambda n: answers.get(int(n), (None, '', 'x')))
    monkeypatch.setattr(gh, 'pr_landed_sha', lambda n: 'a' * 40)
    monkeypatch.setattr(gh, 'available', lambda: True)
    monkeypatch.setattr(gh, 'reset_call_budget', lambda: None)
    monkeypatch.setattr(bs, 'is_ancestor_anywhere',
                        lambda sha, dep, repo_dir=None: True)
    return answers


def row(page_id, props, title, days=40):
    return {'id': page_id, 'url': f'https://notion/{page_id}',
            'title': title, 'properties': props,
            'last_edited_time': edited(days)}


def waiting_card(page_id='c1', title='Stale waiting card', days=40, **extra):
    props = {'Column': 'Waiting on you', 'Where it is': 'On hold',
             "Who's on it": 'Alix herself'}
    props.update(extra)
    return row(page_id, props, title, days)


def roadmap_flag(page_id='r1', title='Old roadmap project',
                 status='In progress'):
    return row(page_id, {'Status': status, 'Done': True}, title, days=1)


def run(n, **kwargs):
    return bt.run_scheduled(now=night(n), **kwargs)


def saved(part):
    """What the job remembers having told her about one board."""
    return (bt.read_state().get('boards') or {}).get(part) or {}


def reported(part):
    return sorted(saved(part).get('decisions') or {})


def not_shared(text='Could not find database'):
    return RuntimeError(text)


class Unauthorized(Exception):
    status = 401


def test_same_cards_one_day_older_send_no_email(client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    first = run(0)
    assert first['emailed'] is True
    assert len(outbox.sent) == 1
    assert '40 days' in outbox.sent[0][1]

    second = run(1)
    assert second['cards']['flags'][0]['why'] == 'waiting on you for 41 days'
    assert second['emailed'] is False
    assert len(outbox.sent) == 1
    third = run(2)
    assert third['cards']['flags'][0]['why'] == 'waiting on you for 42 days'
    assert len(outbox.sent) == 1


def test_a_renamed_card_is_not_news(client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card(title='Old name')]
    run(0)
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card(title='A brand new name')]
    run(1)
    assert len(outbox.sent) == 1


def test_partial_read_with_a_new_decision_reports_only_what_is_new(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card(title='Stale card')]
    client.boards[bt.ROADMAP_DB] = [roadmap_flag(title='Old roadmap project')]
    run(0)
    assert len(outbox.sent) == 1

    client.fail[bt.CURSOR_TASKS_DB] = not_shared()
    client.boards[bt.ROADMAP_DB] = [
        roadmap_flag(title='Old roadmap project'),
        roadmap_flag('r2', 'Brand new roadmap project', status='Backlog')]
    run(1)
    assert len(outbox.sent) == 2
    body = outbox.sent[1][1]
    assert 'Cursor Tasks' in body
    assert 'Brand new roadmap project' in body
    assert 'Old roadmap project' not in body
    assert 'Stale card' not in body
    assert '1 older decision is still waiting on you' in body
    # The board that could not be read keeps what was already said about it.
    assert reported('cards') == ['c1|waiting_long']
    assert saved('cards')['failure']['category'] == 'not_shared'

    del client.fail[bt.CURSOR_TASKS_DB]
    run(2)
    assert len(outbox.sent) == 2
    assert 'failure' not in saved('cards')
    assert reported('cards') == ['c1|waiting_long']
    run(3)
    assert len(outbox.sent) == 2


def test_a_long_outage_does_not_forget_what_was_already_said(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    run(0)
    assert len(outbox.sent) == 1

    client.fail[bt.CURSOR_TASKS_DB] = not_shared()
    run(1)
    assert len(outbox.sent) == 2
    assert 'Stale waiting card' not in outbox.sent[1][1]
    run(2)
    run(3)
    assert len(outbox.sent) == 2
    assert reported('cards') == ['c1|waiting_long']

    del client.fail[bt.CURSOR_TASKS_DB]
    back = run(4)
    assert back['cards']['flags'][0]['why'] == 'waiting on you for 44 days'
    assert len(outbox.sent) == 2


def test_an_outage_is_told_once_and_recovery_is_quiet(client, outbox, github):
    client.fail[bt.ROADMAP_DB] = not_shared('Could not find it, request 111')
    run(0)
    assert len(outbox.sent) == 1
    assert 'the Roadmap' in outbox.sent[0][1]

    client.fail[bt.ROADMAP_DB] = not_shared('Could not find it, request 222')
    run(1)
    assert len(outbox.sent) == 1

    del client.fail[bt.ROADMAP_DB]
    run(2)
    assert len(outbox.sent) == 1
    assert 'failure' not in saved('roadmap')


def test_a_continuing_outage_is_only_mentioned_beside_other_news(
        client, outbox, github):
    client.fail[bt.ROADMAP_DB] = not_shared()
    run(0)
    run(1)
    assert len(outbox.sent) == 1

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    run(2)
    assert len(outbox.sent) == 2
    body = outbox.sent[1][1]
    assert 'Stale waiting card' in body
    assert "Still couldn't read the Roadmap" in body
    assert "Couldn't check everything" not in body
    run(3)
    assert len(outbox.sent) == 2


def test_an_outage_that_comes_back_or_changes_kind_is_told_again(
        client, outbox, github):
    client.fail[bt.ROADMAP_DB] = not_shared()
    run(0)
    del client.fail[bt.ROADMAP_DB]
    run(1)
    assert len(outbox.sent) == 1

    client.fail[bt.ROADMAP_DB] = not_shared()
    run(2)
    assert len(outbox.sent) == 2

    client.fail[bt.ROADMAP_DB] = Unauthorized('bad key')
    run(3)
    assert len(outbox.sent) == 3
    run(4)
    assert len(outbox.sent) == 3


def test_a_resolved_decision_that_reopens_is_reported_again(
        client, outbox, github):
    client.boards[bt.ROADMAP_DB] = [roadmap_flag()]
    run(0)
    assert len(outbox.sent) == 1

    client.boards[bt.ROADMAP_DB] = [
        row('r1', {'Status': 'Shipped', 'Done': True}, 'Old roadmap project')]
    run(1)
    assert len(outbox.sent) == 1
    forgotten = reported('roadmap')

    client.boards[bt.ROADMAP_DB] = [roadmap_flag()]
    run(2)
    assert len(outbox.sent) == 2
    assert forgotten == []
    assert reported('roadmap') == ['r1|done_not_shipped|In progress']


def test_an_email_that_raises_marks_nothing_as_reported(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    outbox.mode = 'raise'
    first = run(0)
    assert first['emailed'] is False
    assert reported('cards') == [] and reported('roadmap') == []

    outbox.mode = 'submitted'
    run(1)
    assert len(outbox.sent) == 2
    assert '41 days' in outbox.sent[1][1]
    assert reported('cards') == ['c1|waiting_long']
    run(2)
    assert len(outbox.sent) == 2


@pytest.mark.parametrize('mode', ['needs_attention', 'failed', 'none'])
def test_an_outbox_that_did_not_take_the_email_marks_nothing(
        client, outbox, github, mode):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    outbox.mode = mode
    assert run(0)['emailed'] is False
    assert reported('cards') == []
    outbox.mode = 'submitted'
    run(1)
    assert len(outbox.sent) == 2
    assert reported('cards') == ['c1|waiting_long']
    run(2)
    assert len(outbox.sent) == 2


def test_a_queued_email_counts_as_taken(client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    outbox.mode = 'queued'
    assert run(0)['emailed'] is True
    run(1)
    assert len(outbox.sent) == 1


def test_a_card_whose_tool_changed_is_news(client, outbox, github):
    def stale(who):
        return row('c1', {'Column': 'Test', 'Where it is': 'Live',
                          "Who's on it": who}, 'Tool card', days=25)

    client.boards[bt.CURSOR_TASKS_DB] = [stale('Codex')]
    run(0)
    run(1)
    assert len(outbox.sent) == 1
    client.boards[bt.CURSOR_TASKS_DB] = [stale('Cursor')]
    run(2)
    assert len(outbox.sent) == 2
    assert 'says Cursor is on it' in outbox.sent[1][1]


def test_a_waiting_card_whose_closed_pr_changed_is_news(
        client, outbox, github):
    def waiting(pr_number):
        return waiting_card(days=3, Link=LINK(pr_number),
                            **{'Where it is': 'Not merged — tested'})

    client.boards[bt.CURSOR_TASKS_DB] = [waiting(493)]
    run(0)
    assert len(outbox.sent) == 1
    assert 'PR 493 was closed' in outbox.sent[0][1]
    run(1)
    assert len(outbox.sent) == 1
    client.boards[bt.CURSOR_TASKS_DB] = [waiting(494)]
    run(2)
    assert len(outbox.sent) == 2
    assert 'PR 494 was closed' in outbox.sent[1][1]


def test_a_quiet_github_night_does_not_report_it_again(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [
        waiting_card(days=3, Link=LINK(493),
                     **{'Where it is': 'Not merged — tested'})]
    run(0)
    assert len(outbox.sent) == 1

    github[493] = (None, '', 'x')
    run(1)
    assert len(outbox.sent) == 1

    github[493] = ('closed', '2026-09-24', None)
    run(2)
    assert len(outbox.sent) == 1


def test_a_quiet_github_night_does_not_turn_it_into_a_new_long_wait(
        client, outbox, github):
    """With GitHub silent, a month-old card whose PR closed reads as a plain
    long wait. That is half a view of the same card, not a new decision."""
    client.boards[bt.CURSOR_TASKS_DB] = [
        waiting_card(days=40, Link=LINK(493),
                     **{'Where it is': 'Not merged — tested'})]
    run(0)
    assert len(outbox.sent) == 1
    assert 'PR 493 was closed' in outbox.sent[0][1]

    github[493] = (None, '', 'x')
    silent = run(1)
    assert silent['cards']['flags'][0]['why'] == 'waiting on you for 41 days'
    assert len(outbox.sent) == 1

    github[493] = ('closed', '2026-09-24', None)
    run(2)
    assert len(outbox.sent) == 1


def test_a_fix_that_cannot_be_saved_is_reported_once(client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [
        row('c7', {'Column': 'Merge', 'Where it is': 'Not merged — tested',
                   "Who's on it": 'Cursor', 'Link': LINK(495)},
            'Merged but stuck', days=1)]
    client.save_fail = {'c7'}
    run(0)
    assert len(outbox.sent) == 1
    assert "couldn't save" in outbox.sent[0][1]

    run(1)
    assert len(outbox.sent) == 1

    client.save_fail = set()
    run(2)
    assert len(outbox.sent) == 2
    assert "couldn't save" not in outbox.sent[1][1]
    assert 'Merged but stuck' in outbox.sent[1][1]


def test_an_old_format_state_reports_once_then_goes_quiet(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    client.boards[bt.ROADMAP_DB] = [roadmap_flag()]
    bt.write_state({'last_run_day': night(-1).date().isoformat(),
                    'last_flags': 'abc'})
    run(0)
    assert len(outbox.sent) == 1
    assert 'Stale waiting card' in outbox.sent[0][1]
    assert 'Old roadmap project' in outbox.sent[0][1]
    run(1)
    assert len(outbox.sent) == 1
    assert 'last_flags' not in bt.read_state()


def test_a_second_run_the_same_day_only_sends_what_is_new(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    run(0)
    run(0, force=True)
    assert len(outbox.sent) == 1

    client.boards[bt.ROADMAP_DB] = [roadmap_flag()]
    run(0, force=True)
    assert len(outbox.sent) == 2
    first_key = outbox.sent[0][2]['incident_key']
    second_key = outbox.sent[1][2]['incident_key']
    assert first_key != second_key
    assert first_key.startswith('board-tidy:2026-09-26:')


# ------------------------------------------------- with the real outbox ---
# The tests above replace `send_alert_email`. These keep the real founder
# outbox (its table, in this test's own database) and replace only the
# call to the email provider, so the "did the outbox take it" answer the
# job trusts is the outbox's own.

@pytest.fixture
def provider(monkeypatch):
    import founder_ops

    class Provider:
        def __init__(self):
            self.calls = []
            self.down = False

        def __call__(self, **kwargs):
            self.calls.append(kwargs)
            if self.down:
                raise RuntimeError('provider is down')
            return {'id': f'receipt-{len(self.calls)}'}

    fake = Provider()
    monkeypatch.setattr(founder_ops, '_default_sender', fake)
    return fake


def test_real_outbox_sends_once_then_stays_quiet(client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    assert run(0)['emailed'] is True
    assert len(provider.calls) == 1
    assert '40 days' in provider.calls[0]['text_body']
    assert run(1)['emailed'] is False
    assert run(2)['emailed'] is False
    assert len(provider.calls) == 1


def test_real_outbox_keeps_a_queued_email_for_the_retry_job(
        client, provider, github):
    """Provider down: the outbox holds the email, which counts as taken.
    The existing retry job delivers that same email; the next night does
    not write a second one."""
    import founder_ops
    from database import Database

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    provider.down = True
    assert run(0)['emailed'] is True
    assert reported('cards') == ['c1|waiting_long']
    assert run(1)['emailed'] is False
    assert len(provider.calls) == 1

    provider.down = False
    summary = founder_ops.process_founder_ops_retries(Database())
    assert summary['submitted'] == 1
    assert len(provider.calls) == 2
    assert '40 days' in provider.calls[1]['text_body']


def test_real_outbox_that_cannot_store_the_email_marks_nothing(
        client, provider, github, monkeypatch):
    from database import Database

    def broken(self, *args, **kwargs):
        raise RuntimeError('db unavailable')

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    with monkeypatch.context() as patch:
        patch.setattr(Database, 'insert_lifecycle_send_if_absent', broken)
        assert run(0)['emailed'] is False
    assert provider.calls == []
    assert reported('cards') == []

    assert run(1)['emailed'] is True
    assert len(provider.calls) == 1
    assert '41 days' in provider.calls[0]['text_body']
