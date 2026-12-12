"""The nightly board tidy reports each thing once.

Before this, the founder got the same "decisions waiting on you" list every
night: the sentence carried its age ("40 days", "41 days"), so the list
looked new each morning, and a night with one unreadable board forgot the
other board's list. Every test here drives `run_scheduled` (plus
`read_state`) through a fake Notion and a fake GitHub, one call per
simulated night, so ages really grow by a day each time. Tests about a
queued email, a retry, an expiry or an old-format email use the real
founder outbox with only the email provider replaced, because the job reads
the stored row to learn what became of an email.
"""

import json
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
        for board in self.boards.values():
            for stored in board:
                if stored['id'] == page_id:
                    for name, (_type, value) in updates.items():
                        stored['properties'][name] = value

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
               495: ('merged', '2026-09-22', None),
               368: ('open', '', None), 369: ('open', '', None),
               496: ('open', '', None)}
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


def _status(entry):
    # Before statuses existed an entry was a bare date, which meant reported.
    return entry.get('status') if isinstance(entry, dict) else 'reported'


def reported(part):
    return sorted(k for k, e in (saved(part).get('decisions') or {}).items()
                  if _status(e) == 'reported')


def status_of(part, key):
    return _status(saved(part)['decisions'][key])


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
    assert 'older decision' not in body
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


@pytest.mark.parametrize('mode', ['failed', 'none'])
def test_an_outbox_that_did_not_take_the_email_marks_nothing(
        client, outbox, github, mode):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    outbox.mode = mode
    assert run(0)['emailed'] is False
    assert reported('cards') == []
    assert status_of('cards', 'c1|waiting_long') == 'new'
    outbox.mode = 'submitted'
    run(1)
    assert len(outbox.sent) == 2
    assert reported('cards') == ['c1|waiting_long']
    run(2)
    assert len(outbox.sent) == 2


def test_an_email_the_outbox_gave_up_on_is_held_and_not_resent(
        client, outbox, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    outbox.mode = 'needs_attention'
    first = run(0)
    assert first['emailed'] is False
    assert first['outbox']['status'] == 'needs_attention'
    assert status_of('cards', 'c1|waiting_long') == 'held'
    assert first['held'][0]['reason'] == 'outbox_needs_attention'
    outbox.mode = 'submitted'
    second = run(1)
    assert len(outbox.sent) == 1
    assert second['held'] and second['emailed'] is False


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
    assert silent['cards']['flags'][0]['why'] == (
        'waiting on you for 41 days (PR 493)')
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
    subject, body = outbox.sent[0][0], outbox.sent[0][1]
    assert 'did not save' in body
    assert 'Notion said no' not in body
    assert 'I fixed these cards:' not in body
    assert '1 fix did not save' in subject

    run(1)
    assert len(outbox.sent) == 1

    client.save_fail = set()
    run(2)
    assert len(outbox.sent) == 2
    body = outbox.sent[1][1]
    assert 'did not save' not in body
    assert 'I fixed these cards:' in body and 'Merged but stuck' in body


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
# call to the email provider, so the "what became of it" answer the job
# trusts is the outbox's own stored row.

@pytest.fixture
def provider(monkeypatch):
    import founder_ops

    class Provider:
        def __init__(self):
            self.calls = []
            self.mode = 'ok'

        def __call__(self, **kwargs):
            self.calls.append(kwargs)
            if self.mode == 'down':
                raise RuntimeError('provider is down')
            return {'id': f'receipt-{len(self.calls)}'}

    fake = Provider()
    monkeypatch.setattr(founder_ops, '_default_sender', fake)
    return fake


def retry(hours_after_night_zero=0, days=0):
    import founder_ops
    from database import Database
    return founder_ops.process_founder_ops_retries(
        Database(), now=night(days) + timedelta(hours=hours_after_night_zero))


def stored_row(incident_key):
    import founder_ops
    from database import Database
    return founder_ops.get_founder_alert(Database(), incident_key,
                                         kind='report')


def test_real_outbox_sends_once_then_stays_quiet(client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    assert run(0)['emailed'] is True
    assert len(provider.calls) == 1
    assert '40 days' in provider.calls[0]['text_body']
    assert run(1)['emailed'] is False
    assert run(2)['emailed'] is False
    assert len(provider.calls) == 1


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
    assert status_of('cards', 'c1|waiting_long') == 'new'

    assert run(1)['emailed'] is True
    assert len(provider.calls) == 1
    assert '41 days' in provider.calls[0]['text_body']


def test_a_look_alike_that_replaces_a_reported_card_the_same_day_is_news(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card('c1', title='Twin')]
    first = run(0)
    assert len(provider.calls) == 1

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card('c2', title='Twin')]
    second = run(0, force=True)
    assert len(provider.calls) == 2
    assert (first['outbox']['incident_key']
            != second['outbox']['incident_key'])
    assert provider.calls[0]['text_body'] == provider.calls[1]['text_body']
    assert (provider.calls[0]['idempotency_key']
            != provider.calls[1]['idempotency_key'])

    run(0, force=True)
    assert len(provider.calls) == 2
    assert status_of('cards', 'c2|waiting_long') == 'reported'


def test_a_decision_resolved_and_reopened_the_same_day_is_news_again(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    run(0)
    first = saved('cards')['decisions']['c1|waiting_long']
    assert len(provider.calls) == 1

    client.boards[bt.CURSOR_TASKS_DB] = []
    run(0, force=True)
    assert len(provider.calls) == 1
    assert saved('cards')['decisions'] == {}

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    run(0, force=True)
    assert len(provider.calls) == 2
    again = saved('cards')['decisions']['c1|waiting_long']
    assert again['occ'] != first['occ']


def test_a_changed_open_pr_is_news_and_so_is_a_closed_one(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card(Link=LINK(368))]
    run(0)
    assert len(provider.calls) == 1
    assert 'PR 368 is open' in provider.calls[0]['text_body']
    run(1)
    assert len(provider.calls) == 1

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card(Link=LINK(369))]
    run(2)
    assert len(provider.calls) == 2
    assert 'PR 369 is open' in provider.calls[1]['text_body']

    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card(Link=LINK(493))]
    run(3)
    assert len(provider.calls) == 3
    assert 'PR 493 was closed' in provider.calls[2]['text_body']


def stale_tool(who, number=None, title='Tool card'):
    props = {'Column': 'Test', 'Where it is': 'Live', "Who's on it": who}
    if number:
        props['Link'] = LINK(number)
    return row('c2', props, title, days=25)


def test_a_stale_tool_card_is_owner_work_and_never_an_email(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [stale_tool('Codex', 495)]
    run(0)
    client.boards[bt.CURSOR_TASKS_DB] = [stale_tool('Cursor', 495)]
    run(1)
    client.boards[bt.CURSOR_TASKS_DB] = [stale_tool('Cursor', 496)]
    last = run(2)
    assert provider.calls == []
    assert last['emailed'] is False and last['outbox']['status'] is None
    assert last['cards']['flags'] == [] and last['pending'] == []
    assert saved('cards')['decisions'] == {}
    assert 'c2' not in json.dumps(bt.read_state())

    view = bt.inventory_view(client, now=night(2))
    [item] = view['inventory']['owner_work']['items']
    assert item == ('Tool card: says Cursor is on it, but nothing has '
                    'changed in 27 days (PR 496 is open)')
    assert [w['id'] for w in view['cards']['owner_work']] == ['c2']
    assert view['inventory']['subject'] is None


def test_a_stale_tool_card_beside_a_waiting_card_sends_only_the_waiting_one(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [
        stale_tool('Codex'), waiting_card('c1', 'Waiting card')]
    result = run(0)
    assert len(provider.calls) == 1
    assert provider.calls[0]['subject'] == (
        '[DailyNest] Board tidy: fixed 0, 1 for you')
    body = provider.calls[0]['text_body']
    assert 'Waiting card' in body and 'Tool card' not in body
    assert result['emailed'] is True
    assert list(saved('cards')['decisions']) == ['c1|waiting_long']


def test_a_queued_email_is_pending_and_the_retry_job_delivers_it(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    provider.mode = 'down'
    first = run(0)
    assert first['emailed'] is False
    assert first['outbox']['status'] == 'queued'
    assert status_of('cards', 'c1|waiting_long') == 'pending'
    assert [p['key'] for p in first['pending']] == ['c1|waiting_long']

    provider.mode = 'ok'
    assert retry(hours_after_night_zero=1)['submitted'] == 1
    second = run(1)
    assert len(provider.calls) == 2
    assert second['emailed'] is False and second['pending'] == []
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert '40 days' in provider.calls[1]['text_body']


def held_by_expiry(client, provider):
    """Night 0's email is queued, never delivered, and past the point the
    outbox will still send it by night 1."""
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    provider.mode = 'down'
    key = run(0)['outbox']['incident_key']
    retry(hours_after_night_zero=12)
    held = run(1)
    return key, held


def test_an_email_the_outbox_stopped_retrying_is_held_not_resent(
        client, provider, github):
    key, held = held_by_expiry(client, provider)
    assert len(provider.calls) == 2           # night 0 + the 12h retry only
    [item] = held['held']
    assert item['reason'] == 'outbox_needs_attention' and item['via'] == key
    assert status_of('cards', 'c1|waiting_long') == 'held'

    provider.mode = 'ok'
    run(2)
    assert len(provider.calls) == 2
    assert status_of('cards', 'c1|waiting_long') == 'held'

    retry(days=2)
    assert stored_row(key)['send_status'] == 'needs_attention'
    run(3)
    assert len(provider.calls) == 2
    assert len({c['idempotency_key'] for c in provider.calls}) == 1


def test_an_email_the_outbox_stored_before_the_call_raised_is_not_resent(
        client, provider, github, monkeypatch):
    real = notifications.send_alert_email

    def stored_then_raises(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError('lost the reply')

    monkeypatch.setattr(notifications, 'send_alert_email', stored_then_raises)
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    first = run(0)
    assert first['emailed'] is True
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    run(1)
    assert len(provider.calls) == 1


# ------------------------------------------- the first nights after the
# format change: match against the last old-format email, never resend all

OLD_SUBJECT = '[DailyNest] Board tidy: fixed 0, 2 for you'


def old_body(*lines):
    return ('These need you to decide, so I left them alone:\n'
            + '\n'.join(f'- {line}' for line in lines)
            + '\n\nNothing was deleted. Every change has a note on its '
              'card.\n')


def partial_old_body(*lines, unread='Cursor Tasks: Could not find database'):
    """An old-format email that said it could not read a board."""
    return (f"Couldn't check everything: could not read {unread}\n"
            'Fix: open it in Notion, the ... menu, Connections, and add the '
            'DailyNest integration.\n\n' + old_body(*lines))


def seed_old_email(day, body):
    """One old-format email the provider took, on the given day."""
    stamp = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    out = notifications.send_alert_email(
        OLD_SUBJECT, body, kind='report', incident_key=f'board-tidy:{day}',
        now=stamp + timedelta(hours=8))
    assert out['status'] == 'submitted'


def seed_old_report(*lines):
    """An old-format email the provider took, and the old-format state."""
    seed_old_email('2026-09-25', old_body(*lines))
    bt.write_state({'last_run_day': '2026-09-25', 'last_flags': 'abc'})


STALE = 'Stale waiting card: waiting on you for 39 days'
OLD_ROADMAP = ('Old roadmap project: ticked Done but its status says '
               'In progress')


def open_both(client):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    client.boards[bt.ROADMAP_DB] = [roadmap_flag()]


def test_decisions_in_the_last_old_email_stay_quiet(client, provider, github):
    seed_old_report(STALE, OLD_ROADMAP)
    open_both(client)
    result = run(0)
    assert len(provider.calls) == 1                 # only the seeded one
    assert result['emailed'] is False
    assert reported('cards') == ['c1|waiting_long']
    assert reported('roadmap') == ['r1|done_not_shipped|In progress']
    assert len(result['migration']['matched']) == 2
    assert result['migration']['last_complete_read'] == {
        part: {'incident_key': 'board-tidy:2026-09-25', 'day': '2026-09-25'}
        for part in ('cards', 'roadmap')}
    assert 'last_flags' not in bt.read_state()
    run(1)
    assert len(provider.calls) == 1


def test_only_a_decision_missing_from_the_old_email_is_sent(
        client, provider, github):
    seed_old_report(STALE, OLD_ROADMAP)
    open_both(client)
    client.boards[bt.CURSOR_TASKS_DB].append(
        waiting_card('c3', title='Brand new card'))
    result = run(0)
    assert len(provider.calls) == 2
    body = provider.calls[1]['text_body']
    assert 'Brand new card' in body
    assert 'Stale waiting card' not in body and 'Old roadmap' not in body
    assert result['migration']['new'] == [
        'Brand new card: waiting on you for 40 days']
    assert status_of('cards', 'c3|waiting_long') == 'reported'
    assert 'last_flags' not in bt.read_state()


def twins(client):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card('c1', title='Twin'),
                                         waiting_card('c2', title='Twin')]


def test_look_alikes_against_one_old_line_are_held_for_review(
        client, provider, github):
    seed_old_report('Twin: waiting on you for 39 days')
    twins(client)
    result = run(0)
    assert len(provider.calls) == 1
    assert result['emailed'] is False
    for key in ('c1|waiting_long', 'c2|waiting_long'):
        entry = saved('cards')['decisions'][key]
        assert entry['status'] == 'held'
        assert entry['reason'] == 'ambiguous_match'
    assert sorted(h['key'] for h in result['held']) == [
        'c1|waiting_long', 'c2|waiting_long']
    run(1)
    assert len(provider.calls) == 1


def test_no_old_email_to_match_holds_everything_open(
        client, provider, github):
    bt.write_state({'last_run_day': '2026-09-25', 'last_flags': 'abc'})
    open_both(client)
    result = run(0)
    assert provider.calls == []
    assert result['emailed'] is False
    assert {h['reason'] for h in result['held']} == {'no_complete_read'}
    assert len(result['held']) == 2


def test_a_board_unreadable_on_the_first_night_is_matched_when_it_returns(
        client, provider, github):
    seed_old_report(STALE)
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    client.fail[bt.CURSOR_TASKS_DB] = not_shared()
    first = run(0)
    assert len(provider.calls) == 2                 # seeded + the outage
    body = provider.calls[1]['text_body']
    assert 'could not read Cursor Tasks' in body
    assert 'Stale waiting card' not in body
    assert first['emailed'] is True
    assert 'last_flags' in bt.read_state()

    del client.fail[bt.CURSOR_TASKS_DB]
    second = run(1)
    assert len(provider.calls) == 2
    assert second['emailed'] is False
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert 'last_flags' not in bt.read_state()
    assert 'failure' not in saved('cards')


def test_a_state_that_never_emailed_is_not_legacy(client, provider, github):
    bt.write_state({'last_run_day': '2026-09-25'})
    open_both(client)
    result = run(0)
    assert len(provider.calls) == 1
    body = provider.calls[0]['text_body']
    assert 'Stale waiting card' in body and 'Old roadmap project' in body
    assert 'migration' not in result


def test_the_inventory_shows_the_migration_plan_and_writes_nothing(
        client, provider, github):
    seed_old_report('Twin: waiting on you for 39 days')
    twins(client)
    before = bt.read_state()
    result = bt.inventory_view(client, now=night(0))
    assert result['view'] == 'inventory'
    assert result['inventory']['body'].count('Twin: waiting on you') == 2
    assert result['inventory']['label'].startswith('Inventory')
    assert result['migration']['ambiguous'] == [
        'Twin: waiting on you for 40 days'] * 2
    assert bt.read_state() == before
    assert len(provider.calls) == 1


def test_a_complete_email_then_a_partial_one_then_recovery_sends_only_what_is_new(
        client, provider, github):
    seed_old_email('2026-09-24', old_body(STALE))
    seed_old_email('2026-09-25', partial_old_body(OLD_ROADMAP))
    bt.write_state({'last_run_day': '2026-09-25', 'last_flags': 'abc'})
    open_both(client)
    client.boards[bt.CURSOR_TASKS_DB].append(
        waiting_card('c3', title='Brand new card'))
    result = run(0)
    assert len(provider.calls) == 3                 # two seeded + one new
    body = provider.calls[2]['text_body']
    assert 'Brand new card' in body
    assert 'Stale waiting card' not in body and 'Old roadmap' not in body
    assert result['migration']['last_complete_read'] == {
        'cards': {'incident_key': 'board-tidy:2026-09-24',
                  'day': '2026-09-24'},
        'roadmap': {'incident_key': 'board-tidy:2026-09-25',
                    'day': '2026-09-25'}}
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    run(1)
    assert len(provider.calls) == 3


def test_recovery_that_comes_later_tells_only_what_is_new(
        client, provider, github):
    seed_old_email('2026-09-24', old_body(STALE))
    seed_old_email('2026-09-25', partial_old_body(OLD_ROADMAP))
    bt.write_state({'last_run_day': '2026-09-25', 'last_flags': 'abc'})
    open_both(client)
    client.fail[bt.CURSOR_TASKS_DB] = not_shared('Could not find, id 999')
    first = run(0)
    assert len(provider.calls) == 2                 # the old email told it
    assert first['emailed'] is False
    assert saved('cards')['failure']['status'] == 'reported'

    del client.fail[bt.CURSOR_TASKS_DB]
    client.boards[bt.CURSOR_TASKS_DB].append(
        waiting_card('c3', title='Brand new card'))
    run(1)
    assert len(provider.calls) == 3
    body = provider.calls[2]['text_body']
    assert 'Brand new card' in body and 'Stale waiting card' not in body
    assert 'last_flags' not in bt.read_state()


def test_when_no_old_email_ever_read_the_board_everything_open_is_held(
        client, provider, github):
    seed_old_email('2026-09-25', partial_old_body(OLD_ROADMAP))
    bt.write_state({'last_run_day': '2026-09-25', 'last_flags': 'abc'})
    open_both(client)
    client.fail[bt.CURSOR_TASKS_DB] = not_shared()
    run(0)
    assert len(provider.calls) == 1

    del client.fail[bt.CURSOR_TASKS_DB]
    back = run(1)
    assert len(provider.calls) == 1
    assert back['emailed'] is False
    assert [(h['key'], h['reason']) for h in back['held']] == [
        ('c1|waiting_long', 'no_complete_read')]
    assert reported('roadmap') == ['r1|done_not_shipped|In progress']
    run(2)
    assert len(provider.calls) == 1


# ------------------------------------------ a fix is told until confirmed ---
# A confirmed fix is an event. Once made, nothing on the board says it still
# has to be told, so the report of it is kept as a receipt until the outbox
# confirms the email, and the Notion edit is never made twice.

def fixable(client):
    client.boards[bt.CURSOR_TASKS_DB] = [row(
        'c7', {'Column': 'Merge', 'Where it is': 'Not merged — tested',
               "Who's on it": 'Cursor', 'Link': LINK(495)},
        'Merged but stuck', days=1)]


def edits_to(client, page_id):
    return [u for u in client.updates if u[0] == page_id]


def receipts():
    return bt.read_state().get('receipts') or []


def test_a_fix_report_the_outbox_rejected_goes_out_with_the_next_email(
        client, provider, github, monkeypatch):
    from database import Database

    def broken(self, *args, **kwargs):
        raise RuntimeError('db unavailable')

    fixable(client)
    with monkeypatch.context() as patch:
        patch.setattr(Database, 'insert_lifecycle_send_if_absent', broken)
        first = run(0)
    assert first['emailed'] is False and provider.calls == []
    [receipt] = receipts()
    assert receipt['status'] == 'new'
    assert [f['id'] for f in receipt['fixes']] == ['c7']
    assert len(edits_to(client, 'c7')) == 1

    second = run(1)
    assert second['emailed'] is True and len(provider.calls) == 1
    body = provider.calls[0]['text_body']
    assert 'Merged but stuck' in body and '(fixed Sep 26)' in body
    assert provider.calls[0]['subject'] == (
        '[DailyNest] Board tidy: fixed 1, 0 for you')
    assert receipts() == []
    assert len(edits_to(client, 'c7')) == 1

    run(2)
    assert len(provider.calls) == 1 and len(edits_to(client, 'c7')) == 1


def test_a_fix_report_the_outbox_queued_is_pending_until_it_is_sent(
        client, provider, github):
    fixable(client)
    provider.mode = 'down'
    first = run(0)
    assert first['outbox']['status'] == 'queued'
    [receipt] = receipts()
    assert receipt['status'] == 'pending'
    assert receipt['via'] == first['outbox']['incident_key']
    [item] = [p for p in first['pending'] if p['key'] == 'fixed']
    assert item['id'] == 'c7' and item['via'] == receipt['via']
    assert item['since'] == '2026-09-26'

    provider.mode = 'ok'
    assert retry(hours_after_night_zero=1)['submitted'] == 1
    assert len(provider.calls) == 2
    second = run(1)
    assert len(provider.calls) == 2
    assert receipts() == [] and second['pending'] == []
    assert len(edits_to(client, 'c7')) == 1


def held_receipt(client, provider):
    """Night 0's fix report is queued, never delivered, and past the point
    the outbox will still send it by night 1."""
    fixable(client)
    provider.mode = 'down'
    key = run(0)['outbox']['incident_key']
    retry(hours_after_night_zero=12)
    return key, run(1)


def test_a_fix_report_the_outbox_gave_up_on_is_held_and_never_resent(
        client, provider, github):
    key, held = held_receipt(client, provider)
    assert len(provider.calls) == 2                 # night 0 + the 12h retry
    [receipt] = receipts()
    assert receipt['status'] == 'held'
    assert receipt['reason'] == 'outbox_needs_attention'
    [item] = [h for h in held['held'] if h['key'] == 'fixed']
    assert item['id'] == 'c7' and item['via'] == key
    assert item['reason'] == 'outbox_needs_attention'
    assert held['emailed'] is False

    provider.mode = 'ok'
    run(2)
    retry(days=2)
    run(3)
    assert len(provider.calls) == 2
    assert len({c['idempotency_key'] for c in provider.calls}) == 1
    assert len(edits_to(client, 'c7')) == 1
    assert receipts()[0]['status'] == 'held'


def test_a_held_fix_report_is_forgotten_after_thirty_days_without_a_resend(
        client, provider, github):
    held_receipt(client, provider)
    provider.mode = 'ok'
    run(30)
    assert [r['status'] for r in receipts()] == ['held']
    last = run(31)
    assert receipts() == [] and last['held'] == []
    assert last['emailed'] is False
    assert len(provider.calls) == 2
    assert len(edits_to(client, 'c7')) == 1


# ----------------------- an email nobody can account for keeps its key ---
# When the reply to the send is lost AND the outbox cannot be asked what it
# stored, the job does not know whether the email went out. It keeps that
# email's key as pending and asks again before it builds anything new.

def both_waiting_and_fixable(client):
    """A decision (c1) and a completed edit (c7) in the same night's email."""
    fixable(client)
    client.boards[bt.CURSOR_TASKS_DB].insert(0, waiting_card())


def lose_the_reply(monkeypatch):
    """The outbox stores and submits the email, then the call raises."""
    real = notifications.send_alert_email

    def stored_then_raises(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError('lost the reply')

    monkeypatch.setattr(notifications, 'send_alert_email', stored_then_raises)


def lookups(monkeypatch, *first):
    """The first lookups of what became of an email answer as given (None =
    the outbox could not be asked); every later one asks the real outbox."""
    real = bt.stored_outcome
    queued = list(first)

    def answer(*args, **kwargs):
        if queued:
            return queued.pop(0)
        return real(*args, **kwargs)

    monkeypatch.setattr(bt, 'stored_outcome', answer)


def entry_of(key):
    return saved('cards')['decisions'][key]


def test_a_lost_reply_with_no_lookup_keeps_the_key_and_is_not_rebuilt(
        client, provider, github, monkeypatch):
    both_waiting_and_fixable(client)
    lose_the_reply(monkeypatch)
    lookups(monkeypatch, None)

    first = run(0)
    assert len(provider.calls) == 1
    key = first['outbox']['incident_key']
    assert first['outbox']['status'] == 'unknown'
    assert first['emailed'] is False
    assert status_of('cards', 'c1|waiting_long') == 'pending'
    assert entry_of('c1|waiting_long')['via'] == key
    assert entry_of('c1|waiting_long')['reason'] == bt.UNKNOWN
    [receipt] = receipts()
    assert receipt['status'] == 'pending' and receipt['via'] == key
    assert receipt['reason'] == bt.UNKNOWN
    assert [f['id'] for f in receipt['fixes']] == ['c7']
    assert sorted(p['key'] for p in first['pending']) == [
        'c1|waiting_long', 'fixed']
    assert {p['reason'] for p in first['pending']} == {bt.UNKNOWN}
    assert {p['via'] for p in first['pending']} == {key}
    assert first['held'] == []

    second = run(1)
    assert len(provider.calls) == 1
    assert second['emailed'] is False and second['pending'] == []
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert 'reason' not in entry_of('c1|waiting_long')
    assert receipts() == []
    assert len(edits_to(client, 'c7')) == 1

    run(2)
    assert len(provider.calls) == 1
    assert len(edits_to(client, 'c7')) == 1


def test_a_lost_reply_while_the_ledger_cannot_be_read_is_not_rebuilt(
        client, provider, github, monkeypatch):
    """The same, with the lookup left real and the outbox ledger itself
    unreadable once: an unreadable ledger is not a missing row."""
    import founder_ops
    real = founder_ops.read_founder_alert
    reads = []

    def unreadable_once(*args, **kwargs):
        reads.append(args[1])
        if len(reads) == 1:
            raise RuntimeError('database is locked')
        return real(*args, **kwargs)

    monkeypatch.setattr(founder_ops, 'read_founder_alert', unreadable_once)
    both_waiting_and_fixable(client)
    lose_the_reply(monkeypatch)

    first = run(0)
    key = first['outbox']['incident_key']
    assert first['outbox']['status'] == 'unknown'
    assert status_of('cards', 'c1|waiting_long') == 'pending'
    assert [r['status'] for r in receipts()] == ['pending']

    run(1)
    assert reads == [key, key]             # asked again, about the same key
    assert len(provider.calls) == 1
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert receipts() == []
    assert len(edits_to(client, 'c7')) == 1


def test_an_unknown_email_the_outbox_never_stored_goes_out_once(
        client, provider, github, monkeypatch):
    from database import Database

    def broken(self, *args, **kwargs):
        raise RuntimeError('db unavailable')

    both_waiting_and_fixable(client)
    lookups(monkeypatch, None)
    with monkeypatch.context() as patch:
        patch.setattr(Database, 'insert_lifecycle_send_if_absent', broken)
        first = run(0)
    assert provider.calls == []
    assert first['emailed'] is False
    assert first['outbox']['status'] == 'unknown'
    assert status_of('cards', 'c1|waiting_long') == 'pending'
    assert entry_of('c1|waiting_long')['reason'] == bt.UNKNOWN
    [receipt] = receipts()
    assert receipt['status'] == 'pending'

    second = run(1)
    assert second['emailed'] is True and len(provider.calls) == 1
    body = provider.calls[0]['text_body']
    assert 'Stale waiting card' in body and 'Merged but stuck' in body
    assert '(fixed Sep 26)' in body
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert 'reason' not in entry_of('c1|waiting_long')
    assert 'via' in entry_of('c1|waiting_long')
    assert receipts() == []
    assert len(edits_to(client, 'c7')) == 1

    run(2)
    assert len(provider.calls) == 1
    assert len(edits_to(client, 'c7')) == 1


def test_an_unknown_email_stays_unknown_while_the_lookup_stays_unavailable(
        client, provider, github, monkeypatch):
    both_waiting_and_fixable(client)
    lose_the_reply(monkeypatch)
    lookups(monkeypatch, None, None)

    first = run(0)
    key = first['outbox']['incident_key']
    assert first['outbox']['status'] == 'unknown'

    second = run(1)
    assert len(provider.calls) == 1
    assert second['emailed'] is False and second['outbox']['status'] is None
    assert status_of('cards', 'c1|waiting_long') == 'pending'
    assert entry_of('c1|waiting_long')['reason'] == bt.UNKNOWN
    assert entry_of('c1|waiting_long')['via'] == key
    [receipt] = receipts()
    assert receipt['status'] == 'pending' and receipt['via'] == key
    assert receipt['reason'] == bt.UNKNOWN
    assert {p['reason'] for p in second['pending']} == {bt.UNKNOWN}

    third = run(2)
    assert len(provider.calls) == 1
    assert third['pending'] == []
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert receipts() == []
    assert len(edits_to(client, 'c7')) == 1


def test_an_unknown_email_that_was_only_queued_is_left_to_the_retry_job(
        client, provider, github, monkeypatch):
    both_waiting_and_fixable(client)
    provider.mode = 'down'
    lose_the_reply(monkeypatch)
    lookups(monkeypatch, None)

    first = run(0)
    key = first['outbox']['incident_key']
    assert len(provider.calls) == 1
    assert first['outbox']['status'] == 'unknown'
    assert entry_of('c1|waiting_long')['reason'] == bt.UNKNOWN

    again = run(0, force=True)                 # the same day: ask again
    assert len(provider.calls) == 1
    assert again['emailed'] is False
    assert status_of('cards', 'c1|waiting_long') == 'pending'
    assert 'reason' not in entry_of('c1|waiting_long')
    assert entry_of('c1|waiting_long')['via'] == key
    [receipt] = receipts()
    assert receipt['status'] == 'pending' and 'reason' not in receipt
    assert {p['via'] for p in again['pending']} == {key}
    assert all('reason' not in p for p in again['pending'])

    provider.mode = 'ok'
    assert retry(hours_after_night_zero=1)['submitted'] == 1
    assert len(provider.calls) == 2
    second = run(1)
    assert len(provider.calls) == 2
    assert second['emailed'] is False and second['pending'] == []
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert receipts() == []
    assert len({c['idempotency_key'] for c in provider.calls}) == 1
    assert len(edits_to(client, 'c7')) == 1


def test_an_unknown_email_the_outbox_gave_up_on_is_held_and_not_rebuilt(
        client, provider, github, monkeypatch):
    both_waiting_and_fixable(client)
    provider.mode = 'down'
    lose_the_reply(monkeypatch)
    lookups(monkeypatch, None)

    first = run(0)
    key = first['outbox']['incident_key']
    assert first['outbox']['status'] == 'unknown'
    retry(hours_after_night_zero=12)
    assert len(provider.calls) == 2

    second = run(1)
    assert second['emailed'] is False
    assert status_of('cards', 'c1|waiting_long') == 'held'
    assert entry_of('c1|waiting_long')['reason'] == 'outbox_needs_attention'
    [receipt] = receipts()
    assert receipt['status'] == 'held'
    assert receipt['reason'] == 'outbox_needs_attention'
    assert sorted(h['key'] for h in second['held']) == [
        'c1|waiting_long', 'fixed']
    assert {h['reason'] for h in second['held']} == {'outbox_needs_attention'}
    assert {h['via'] for h in second['held']} == {key}
    assert second['pending'] == []

    provider.mode = 'ok'
    run(2)
    retry(days=2)
    run(3)
    assert len(provider.calls) == 2
    assert len({c['idempotency_key'] for c in provider.calls}) == 1
    assert status_of('cards', 'c1|waiting_long') == 'held'
    assert len(edits_to(client, 'c7')) == 1


# ------------------------- a memory that cannot be read is not an empty one ---
# `read_state` used to answer {} for "nothing saved", "could not read" and
# "saved but unusable" alike, so one failed read turned a full history into an
# empty one: a told decision became news again, the email went out twice, and
# the real history was overwritten with the guess. The nightly run now tells
# those apart and, when it cannot trust its memory, changes nothing that night.

def raw_state():
    import app_state
    return app_state.get(bt.STATE_KEY)


@pytest.fixture
def state_unreadable(monkeypatch):
    """A context manager: inside it only the saved-state READ fails. Writes and
    the outbox keep working, as when the database recovers before a send."""
    from database import Database

    def locked(self, *args, **kwargs):
        raise RuntimeError('database is locked')

    def make():
        ctx = monkeypatch.context()
        patch = ctx.__enter__()
        patch.setattr(Database, 'get_app_state', locked)
        return ctx

    class Unreadable:
        def __enter__(self):
            self.ctx = make()
            return self

        def __exit__(self, *exc):
            return self.ctx.__exit__(*exc)

    return Unreadable


def test_a_reported_decision_survives_a_failed_read_of_the_state(
        client, provider, github, state_unreadable):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    assert run(0)['emailed'] is True
    assert len(provider.calls) == 1
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    before = raw_state()

    both_waiting_and_fixable(client)
    with state_unreadable():
        skipped = run(1)
    assert skipped['ok'] is False
    assert skipped['state_problem'] == 'state_read_failed'
    assert not skipped.get('emailed')
    assert len(provider.calls) == 1
    assert edits_to(client, 'c7') == []
    assert raw_state() == before

    third = run(2)
    assert third['emailed'] is True
    assert len(provider.calls) == 2
    assert provider.calls[1]['subject'] == (
        '[DailyNest] Board tidy: fixed 1, 0 for you')
    body = provider.calls[1]['text_body']
    assert 'Merged but stuck' in body
    assert 'Stale waiting card' not in body
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert len(edits_to(client, 'c7')) == 1

    run(3)
    assert len(provider.calls) == 2 and len(edits_to(client, 'c7')) == 1


def test_a_pending_key_survives_a_failed_read_and_is_asked_after_it(
        client, provider, github, monkeypatch, state_unreadable):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    provider.mode = 'down'
    first = run(0)
    key = first['outbox']['incident_key']
    assert status_of('cards', 'c1|waiting_long') == 'pending'

    provider.mode = 'ok'
    assert retry(hours_after_night_zero=1)['submitted'] == 1
    assert len(provider.calls) == 2
    before = raw_state()

    asked = []
    real = bt.stored_outcome

    def recorder(incident_key, *args, **kwargs):
        asked.append(incident_key)
        return real(incident_key, *args, **kwargs)

    monkeypatch.setattr(bt, 'stored_outcome', recorder)

    with state_unreadable():
        skipped = run(1)
    assert skipped['ok'] is False
    assert skipped['state_problem'] == 'state_read_failed'
    assert raw_state() == before
    assert len(provider.calls) == 2
    assert asked == []

    run(2)
    assert asked == [key]
    assert status_of('cards', 'c1|waiting_long') == 'reported'
    assert len(provider.calls) == 2
    assert len({c['idempotency_key'] for c in provider.calls}) == 1

    run(3)
    assert asked == [key]
    assert len(provider.calls) == 2


def test_a_skipped_night_logs_only_a_code(
        client, provider, github, state_unreadable, capsys):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    capsys.readouterr()
    with state_unreadable():
        skipped = run(1)
    out = capsys.readouterr().out
    assert 'state_read_failed' in out and 'SKIPPED' in out
    for text in ('Stale waiting card', 'waiting on you', 'database is locked'):
        assert text not in out
    assert 'database is locked' not in skipped['reason']
    assert 'Stale waiting card' not in skipped['reason']


def test_a_skipped_night_does_not_use_up_the_day(
        client, provider, github, state_unreadable):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    with state_unreadable():
        assert run(1)['ok'] is False
    again = run(1)
    assert not again.get('skipped')
    assert again['ok'] is True
    assert len(provider.calls) == 1


@pytest.mark.parametrize('raw, code', [
    ('{ not json', 'state_not_json'),
    ('["a list"]', 'state_not_object'),
    (json.dumps({'boards': []}), 'state_invalid_shape'),
    (json.dumps({'boards': {'cards': {'decisions': 5}}}),
     'state_invalid_shape'),
    (json.dumps({'receipts': {}}), 'state_invalid_shape'),
    (json.dumps({'last_run_day': 5}), 'state_invalid_shape'),
])
def test_a_saved_state_that_is_not_usable_changes_nothing(
        client, provider, github, raw, code):
    import app_state
    both_waiting_and_fixable(client)
    app_state.set(bt.STATE_KEY, raw)

    result = run(0)
    assert result['ok'] is False
    assert result['state_problem'] == code
    assert provider.calls == []
    assert client.updates == []
    assert raw_state() == raw

    bt.write_state({})
    again = run(0)
    assert again['ok'] is True and again['emailed'] is True
    assert len(provider.calls) == 1


def test_a_corrupt_old_state_file_with_an_empty_table_changes_nothing(
        client, provider, github):
    both_waiting_and_fixable(client)
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        fh.write('{ not json')

    result = run(0)
    assert result['ok'] is False
    assert result['state_problem'] == 'legacy_file_invalid'
    assert provider.calls == [] and client.updates == []
    assert raw_state() is None
    with open(bt.state_path(), encoding='utf-8') as fh:
        assert fh.read() == '{ not json'


def test_the_first_run_with_nothing_saved_anywhere_still_runs(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    assert raw_state() is None and not os.path.exists(bt.state_path())
    result = run(0)
    assert result['ok'] is True and result['emailed'] is True
    assert len(provider.calls) == 1
    assert raw_state() is not None
    assert status_of('cards', 'c1|waiting_long') == 'reported'


def test_a_usable_old_state_file_is_carried_across_and_honoured(
        client, provider, github):
    client.boards[bt.CURSOR_TASKS_DB] = [waiting_card()]
    with open(bt.state_path(), 'w', encoding='utf-8') as fh:
        json.dump({'last_run_day': NOW.date().isoformat()}, fh)
    assert run(0)['skipped']
    assert raw_state() is not None
    assert provider.calls == []
