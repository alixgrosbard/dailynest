"""Saved event ends reach the letter without borrowing or inventing facts."""

from copy import deepcopy

from bs4 import BeautifulSoup
import pytest

from database import Database
from digest_sender import DigestSender
import carry_forward
import oneshot_digest


DAY = '2026-10-21'
CHILDREN = [{'name': 'Avery'}]


@pytest.fixture(params=['conserve', 'empty', 'coming_up', 'yesterdays_letter'])
def carry(request, monkeypatch):
    # This existing option controls the Coming Up start clock, independently
    # of preserving an end already recorded on the same event.
    monkeypatch.setenv('STORED_CLOCK_RESTORE', '1')

    def build(stored):
        parsed = {'events': [], 'action_items': [], 'coming_up': []}
        if request.param == 'yesterdays_letter':
            return [carry_forward._letter_row(stored, 'event')]
        if request.param == 'conserve':
            result = oneshot_digest.conserve_open_items(
                parsed, open_events=[stored], children=CHILDREN,
                as_of=DAY, event_horizon_days=7)
            return result['events']
        if request.param == 'empty':
            result = oneshot_digest.fill_empty_letter_from_store(
                parsed, [], [stored], children=CHILDREN, today_iso=DAY)
            return result['events']
        result = oneshot_digest.seed_coming_up_from_store(
            parsed, [stored], children=CHILDREN, as_of=DAY)
        return result['coming_up']

    return build


@pytest.fixture
def render(monkeypatch):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    sender._oneshot_read_only = True
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: False)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: False)

    def visible(row):
        html = sender._v2_one_brain_row(row, 'event')
        soup = BeautifulSoup(html, 'html.parser')
        return soup.get_text(' ', strip=True)

    return visible


def stored_event(**changes):
    return {
        'event_id': 'avery-conference', 'user_id': 'family-avery',
        'title': 'School conference', 'start_time': DAY + ' 10:00:00',
        'all_day': 0, 'child_name': 'Avery',
        'source_email_id': 'abcdef0123456789',
        'source_mailbox_user_id': 'family-avery',
        'source_subject': 'Your school conference',
        'source_sender': 'school@example.test',
        'description': 'Meet with the teacher.', **changes,
    }


@pytest.mark.parametrize(('end', 'visible_end'), [
    (DAY + ' 12:30:00', '12:30 PM'),
    ('2026-10-22T12:30:00', 'Oct 22 12:30 PM'),
    ('2026-10-22', 'Oct 22'),
])
def test_saved_end_survives_carry_and_is_printed(carry, render, end, visible_end):
    stored = stored_event(end_time=end)
    before = deepcopy(stored)
    rows = carry(stored)
    assert len(rows) == 1
    carried = rows[0]
    assert carried.get('end_time') == end
    assert carried.get('gmail_id', carried.get('source_email_id')) == stored['source_email_id']
    assert carried['source_subject'] == stored['source_subject']
    assert carried['child'] == stored['child_name']
    assert stored == before
    assert 'to ' + visible_end in render(carried)


@pytest.mark.parametrize('end', [None, '', 'sometime after lunch',
                                  '2026-02-30', DAY + 'Tnot-a-time',
                                  DAY + ' 09:00:00'])
def test_absent_or_bad_saved_end_never_becomes_a_displayed_range(carry, render, end):
    stored = stored_event(end_time=end)
    before = deepcopy(stored)
    rows = carry(stored)
    assert len(rows) == 1
    assert rows[0].get('end_time') == end
    assert stored == before
    assert ' to ' not in render(rows[0])


def test_legacy_row_without_an_end_stays_without_a_range(carry, render):
    rows = carry(stored_event())
    assert len(rows) == 1
    assert not rows[0].get('end_time')
    assert ' to ' not in render(rows[0])


def test_untimed_multi_day_event_keeps_only_its_stored_last_day(carry, render):
    stored = stored_event(start_time=DAY, end_time='2026-10-23', all_day=1)
    rows = carry(stored)
    assert len(rows) == 1
    assert rows[0].get('end_time') == '2026-10-23'
    visible = render(rows[0])
    assert 'Wed, Oct 21 to Oct 23' in visible
    assert '12:00' not in visible


def test_explicit_all_day_midnight_end_stays_date_only(carry, render):
    stored = stored_event(start_time=DAY, end_time='2026-10-23T00:00:00',
                          all_day=1)
    before = deepcopy(stored)
    rows = carry(stored)
    assert len(rows) == 1
    assert rows[0].get('all_day') == 1
    assert rows[0]['end_time'] == stored['end_time']
    assert stored == before
    visible = render(rows[0])
    assert 'Wed, Oct 21 to Oct 23' in visible
    assert 'Ends at' not in visible
    assert '12:00' not in visible


def test_yesterdays_letter_keeps_its_existing_end_date_alias():
    row = carry_forward._letter_row(
        stored_event(end_time='2026-10-22T12:30:00'), 'event')
    assert row['end_date'] == '2026-10-22'
    assert row.get('end_time') == '2026-10-22T12:30:00'


@pytest.mark.parametrize(('end', 'visible_day'), [
    (DAY + 'T12:30:00', 'Wed, Oct 21'),
    ('2026-10-22T12:30:00', 'Wed, Oct 21 to Oct 22'),
])
def test_coming_up_shows_known_end_without_restoring_start(
        monkeypatch, render, end, visible_day):
    monkeypatch.setenv('STORED_CLOCK_RESTORE', '0')
    stored = stored_event(end_time=end)
    before = deepcopy(stored)
    parsed = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': []}, [stored],
        children=CHILDREN, as_of=DAY)
    assert len(parsed['coming_up']) == 1
    carried = parsed['coming_up'][0]
    assert carried['time'] == ''
    assert carried['date'] == DAY
    assert carried['start_time'] == DAY
    assert carried['end_time'] == end
    assert carried['source_email_id'] == stored['source_email_id']
    assert stored == before
    visible = render(carried)
    assert visible_day in visible
    assert 'Ends at 12:30 PM' in visible
    assert '10:00' not in visible


def test_same_title_in_another_account_cannot_supply_the_end(tmp_path, carry, render):
    db = Database(db_path=str(tmp_path / 'event-ranges.db'))
    owner = db.create_user('range-owner@example.test', 'range-owner', 'Owner')
    other = db.create_user('range-other@example.test', 'range-other', 'Other')
    for account, source, end in (
            (owner, 'abcdef0123456789', DAY + ' 12:30:00'),
            (other, 'fedcba9876543210', '2026-10-24 18:00:00')):
        db.add_pending_event(
            event_id='event-' + account, user_id=account,
            title='School conference', start_time=DAY + ' 10:00:00',
            end_time=end, child_name='Avery', source_email_id=source,
            source_subject='Your school conference',
            source_mailbox_user_id=account)
    saved = db.get_week_ahead_events(owner, as_of=DAY)
    assert len(saved) == 1
    assert saved[0]['user_id'] == owner
    assert saved[0]['source_mailbox_user_id'] == owner
    rows = carry(saved[0])
    assert len(rows) == 1
    assert rows[0].get('end_time') == DAY + ' 12:30:00'
    assert rows[0].get('gmail_id', rows[0].get('source_email_id')) == 'abcdef0123456789'
    visible = render(rows[0])
    assert 'to 12:30 PM' in visible
    assert 'Oct 24' not in visible
