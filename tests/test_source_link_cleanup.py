"""The fleet-wide "See email" link cleanup.

The decisions are source_link_repair's and are tested there. What is new
here is the SCHEDULE: who gets read, in what order, how much of the night
one family may spend, what happens when the budget runs out mid-family,
and the promise that a default run changes nothing.
"""

import json
import os
import sys
import time
import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import source_link_cleanup as slc  # noqa: E402
import source_link_repair as slr  # noqa: E402


# ---------------------------------------------------------------------------
# doubles
# ---------------------------------------------------------------------------

class FakeDB:
    """Active families plus their stored rows, in memory."""

    def __init__(self, users, rows_by_user=None):
        self._users = users
        self._rows = rows_by_user or {}
        self.cleared = []

    def get_active_users(self):
        return list(self._users)


def _rows_for(db, user_id, days=None):
    return list(db._rows.get(user_id, []))


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """Markers on a temp dir, flags off, DB reads from the fake."""
    monkeypatch.setattr(slc, '_marker_dir', lambda: str(tmp_path))
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))
    monkeypatch.setattr(slc, 'linked_rows', _rows_for)
    for name in ('SOURCE_LINK_CLEANUP_ENABLED', 'SOURCE_LINK_CLEANUP_EXECUTE',
                 'SOURCE_LINK_CLEANUP_ACCOUNTS', 'SOURCE_LINK_CLEANUP_RUN_NOW',
                 'SOURCE_LINK_CLEANUP_MAX_GMAIL_CALLS',
                 'SOURCE_LINK_CLEANUP_MAX_SECONDS',
                 'SOURCE_LINK_CLEANUP_MAX_IDS_PER_USER'):
        monkeypatch.delenv(name, raising=False)
    # Direct ``run_cleanup`` tests exercise selection and repair decisions,
    # not the scheduler clock. Freeze its default budget inside the quiet
    # overnight band; tests that assert the hard stop inject ``clock``
    # explicitly and therefore keep the real boundary coverage.
    real_budget = slc.Budget
    class QuietBudget(real_budget):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault('clock', lambda: datetime.datetime(2026, 9, 5, 3))
            super().__init__(*args, **kwargs)
    monkeypatch.setattr(slc, 'Budget', QuietBudget)
    yield


def _row(row_id, label, gid, kind='event', child=''):
    return {'id': row_id, 'label': label, 'source_email_id': gid,
            'source_subject': 'stored subject', 'child_name': child,
            'kind': kind}


# A real email has a body long enough to disagree with. Under
# source_link_repair.STUB_BODY_WORDS real words, the cleanup declines to
# judge (a "schedule attached" stub proves nothing), so these fixtures --
# which are about scheduling, budget and flags, not body length -- carry
# a neutral tail that mentions none of the row words in this file.
_PROSE = (' Thank you for reading, and please reach out with any '
          'questions at all. We appreciate your patience during a busy '
          'season and look forward to seeing everyone soon.')


def _mail(subject, body, sender='', stub=False):
    return (subject, body if stub else body + _PROSE, sender)


def _reader(mailbox, log=None):
    """A body_reader factory over a dict of gmail_id -> (subject, body)."""
    def factory(user_id):
        def body_for(gid):
            if log is not None:
                log.append((user_id, gid))
            return mailbox.get(gid)
        return body_for
    return factory


# ---------------------------------------------------------------------------
# scope
# ---------------------------------------------------------------------------

def test_the_whole_fleet_is_in_scope_by_default():
    db = FakeDB([{'id': 'u2', 'email': 'b@x.com'},
                 {'id': 'u1', 'email': 'a@x.com'}])
    got = [u['email'] for u in slc.eligible_users(db)]
    # Stable order, so a resumed pass picks up where it left off.
    assert got == ['a@x.com', 'b@x.com']


def test_the_account_list_can_only_narrow(monkeypatch):
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'},
                 {'id': 'u2', 'email': 'b@x.com'}])
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ACCOUNTS', 'B@X.com')
    assert [u['email'] for u in slc.eligible_users(db)] == ['b@x.com']
    # An address that is not an active family cannot be admitted by it.
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ACCOUNTS', 'stranger@x.com')
    assert slc.eligible_users(db) == []


def test_an_unreadable_family_list_is_empty_not_a_crash():
    class Broken(FakeDB):
        def get_active_users(self):
            raise RuntimeError('db down')
    assert slc.eligible_users(Broken([])) == []


# ---------------------------------------------------------------------------
# the default run changes nothing
# ---------------------------------------------------------------------------

def test_a_default_run_reports_and_writes_nothing(monkeypatch):
    applied = []
    monkeypatch.setattr(slr, 'apply_repairs',
                        lambda db, uid, actions, execute: applied.append(execute))
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, "Maddie's Squishy Dumpling Birthday Party",
                             'g1')]})
    mailbox = {'g1': _mail('2nd Grade News', 'Field trip drivers needed.')}

    result = slc.run_cleanup(db, _reader(mailbox), save_cursor=False)

    assert result['executed'] is False
    fam = result['families'][0]
    assert fam['cleared'] == 1
    assert fam['examples'][0]['row'].startswith("Maddie's")
    # apply_repairs is still called -- it is the dry-run reporter too --
    # but never with execute on.
    assert applied == [False]


def test_execute_is_its_own_flag(monkeypatch):
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_EXECUTE', '1')
    assert slc.execute_enabled() is True
    seen = []
    monkeypatch.setattr(slr, 'apply_repairs',
                        lambda db, uid, actions, execute: seen.append(execute))
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Squishy Dumpling Birthday Party', 'g1')]})
    slc.run_cleanup(db, _reader({'g1': _mail('Yearbook Presale', 'Order now')}),
                    save_cursor=False)
    assert seen == [True]


def test_a_link_the_email_supports_is_left_alone():
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Junior Mystery Adventures first class', 'g1')]})
    mailbox = {'g1': _mail('Afterschool Enrichment',
                           'Junior Mystery Adventures begins its first class '
                           'on Tuesday.')}
    fam = slc.run_cleanup(db, _reader(mailbox),
                          save_cursor=False)['families'][0]
    assert fam['cleared'] == 0
    assert fam['supported'] == 1


# ---------------------------------------------------------------------------
# the budget
# ---------------------------------------------------------------------------

def test_one_family_cannot_spend_the_whole_night():
    rows = [_row(i, 'Distinctive headline number %d' % i, 'g%d' % i)
            for i in range(10)]
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'},
                 {'id': 'u2', 'email': 'b@x.com'}], {'u1': rows})
    mailbox = {'g%d' % i: _mail('Unrelated', 'Nothing to do with it')
               for i in range(10)}
    log = []
    budget = slc.Budget(max_calls=3, max_seconds=600)

    result = slc.run_cleanup(db, _reader(mailbox, log), budget=budget,
                             save_cursor=False)

    assert len(log) <= 3, 'every fetch must be charged before it happens'
    assert result['stopped_by']
    # Cut off partway, so it is NOT marked done and tomorrow starts here.
    assert result['families'][0]['complete'] is False


def test_the_clock_stops_it_too(monkeypatch):
    budget = slc.Budget(max_calls=100, max_seconds=10,
                        now=time.monotonic() - 999)
    assert budget.can_spend() is False
    assert 'time limit' in budget.stopped_by


def test_a_family_cut_off_by_its_own_cap_stays_in_the_queue(monkeypatch):
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_MAX_IDS_PER_USER', '1')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Alpha headline words', 'g1'),
                        _row(2, 'Beta headline words', 'g2')]})
    mailbox = {'g1': _mail('Alpha headline words', 'Alpha headline words here'),
               'g2': _mail('Beta headline words', 'Beta headline words here')}
    cursor = {'done': [], 'completed_at': ''}
    result = slc.run_cleanup(db, _reader(mailbox), cursor=cursor,
                             save_cursor=False)
    fam = result['families'][0]
    assert fam['left_for_next_time'] == 1
    assert fam['complete'] is False
    assert cursor['done'] == []


def test_a_large_family_advances_to_the_next_source_on_the_next_run(monkeypatch):
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_MAX_IDS_PER_USER', '1')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Alpha headline words', 'g1'),
                        _row(2, 'Beta headline words', 'g2')]})
    mailbox = {'g1': _mail('Alpha headline words', 'Alpha headline words here'),
               'g2': _mail('Beta headline words', 'Beta headline words here')}
    cursor = {'done': [], 'completed_at': '', 'seen': {}}
    log = []

    first = slc.run_cleanup(db, _reader(mailbox, log), cursor=cursor,
                            save_cursor=False)
    assert first['fleet_complete'] is False
    assert log == [('u1', 'g1')]

    second = slc.run_cleanup(db, _reader(mailbox, log), cursor=cursor,
                             save_cursor=False)
    assert second['fleet_complete'] is True
    assert log == [('u1', 'g1'), ('u1', 'g2')]
    assert cursor['done'] == ['u1']


# ---------------------------------------------------------------------------
# resuming
# ---------------------------------------------------------------------------

def test_the_cursor_resumes_at_the_next_family():
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'},
                 {'id': 'u2', 'email': 'b@x.com'}])
    assert [u['email'] for u in slc.next_targets(db)] == ['a@x.com', 'b@x.com']
    slc.write_cursor({'done': ['u1'], 'completed_at': ''})
    assert [u['email'] for u in slc.next_targets(db)] == ['b@x.com']


def test_it_stops_itself_when_every_family_has_been_read():
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}])
    slc.write_cursor({'done': ['u1'], 'completed_at': ''})
    result = slc.run_cleanup(db, _reader({}))
    assert result['fleet_complete'] is True
    assert result['families'] == []
    assert slc.read_cursor()['completed_at']


def test_the_cursor_lives_in_app_state_not_in_a_file(tmp_path):
    import app_state
    assert slc.write_cursor({'done': ['u1'], 'completed_at': '',
                             'executed': False, 'seen': {}}) is True
    assert json.loads(app_state.get('cursor:source_link_cleanup'))['done'] == ['u1']
    assert slc.read_cursor()['done'] == ['u1']
    assert [n for n in os.listdir(tmp_path) if 'cursor' in n] == []


def test_a_cursor_left_on_disk_before_the_move_is_carried_across(tmp_path):
    (tmp_path / '.source_link_cleanup_cursor.json').write_text(json.dumps(
        {'done': ['u1', 'u2'], 'completed_at': '', 'executed': True,
         'seen': {'u3': ['h']}}))
    got = slc.read_cursor(executing=True)
    assert got['done'] == ['u1', 'u2'] and got['seen'] == {'u3': ['h']}
    # The table is the truth after the first read; the stale file cannot
    # undo a later write.
    slc.reset_cursor()
    assert slc.read_cursor()['done'] == []


def test_a_broken_cursor_starts_a_fresh_pass(tmp_path):
    import app_state
    app_state.set('cursor:source_link_cleanup', 'not json')
    assert slc.read_cursor() == {'done': [], 'completed_at': '',
                                 'executed': False, 'seen': {}}


def test_a_cursor_that_cannot_be_saved_is_reported_not_raised(monkeypatch):
    import app_state

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'set_json', boom)
    assert slc.write_cursor({'done': []}) is False


def test_a_dead_gmail_is_a_skip_not_a_stopped_pass():
    db = FakeDB([{'id': 'u1', 'email': 'dead@x.com'},
                 {'id': 'u2', 'email': 'live@x.com'}],
                {'u1': [_row(1, 'Anything at all here', 'g1')],
                 'u2': [_row(2, 'Squishy Dumpling Party', 'g2')]})

    def factory(user_id):
        if user_id == 'u1':
            return None
        return lambda gid: _mail('Yearbook Presale', 'Order today')

    result = slc.run_cleanup(db, factory, save_cursor=False)
    assert result['families'][0]['skipped'] == 'no Gmail connection'
    # The next family was still read.
    assert result['families'][1]['cleared'] == 1


# ---------------------------------------------------------------------------
# the tick
# ---------------------------------------------------------------------------

def test_off_by_default():
    assert slc.cleanup_enabled() is False
    assert slc.maybe_run(FakeDB([]), _reader({})) == {
        'ran': False, 'reason': 'off'}


def test_it_refuses_outside_the_quiet_window(monkeypatch):
    import datetime
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ENABLED', '1')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}])
    # 12:00 UTC is the 7am ET wave.
    out = slc.maybe_run(db, _reader({}),
                        now_utc=datetime.datetime(2026, 9, 5, 12, 0))
    assert out['ran'] is False
    assert 'send window' in out['reason'] or 'quiet' in out['reason']


def test_one_run_per_night(monkeypatch):
    import datetime
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ENABLED', '1')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}], {'u1': []})
    night = datetime.datetime(2026, 9, 5, 3, 0)
    sent = []
    first = slc.maybe_run(db, _reader({}), now_utc=night,
                          send_fn=lambda s, b: sent.append(s))
    assert first['ran'] is True
    second = slc.maybe_run(db, _reader({}), now_utc=night,
                           send_fn=lambda s, b: sent.append(s))
    assert second == {'ran': False, 'reason': 'already ran tonight'}


def test_a_refused_tick_does_not_spend_the_run_now_token(monkeypatch):
    import datetime
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ENABLED', '1')
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_RUN_NOW', 'tonight-please')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}], {'u1': []})
    # A token set at noon: the window refuses, and the token survives.
    slc.maybe_run(db, _reader({}),
                  now_utc=datetime.datetime(2026, 9, 5, 12, 0))
    assert slc.pending_run_now_token() == 'tonight-please'
    # Overnight it fires, and is spent so it cannot fire twice.
    out = slc.maybe_run(db, _reader({}),
                        now_utc=datetime.datetime(2026, 9, 5, 3, 0),
                        send_fn=lambda s, b: None)
    assert out['ran'] is True
    assert slc.pending_run_now_token() == ''


def test_the_run_now_token_is_not_a_window_bypass(monkeypatch):
    """It buys a second run on a spent night, never a run in a send wave.

    This job is the shape that took the site down during the 7am ET wave
    on 2026-08-26: a per-family Gmail loop on the one worker. A token set
    by hand must wait for the quiet band like everything else.
    """
    import datetime
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ENABLED', '1')
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_RUN_NOW', 'go-now')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}], {'u1': []})
    fetched = []
    out = slc.maybe_run(db, _reader({}, fetched),
                        now_utc=datetime.datetime(2026, 9, 5, 11, 30))
    assert out['ran'] is False
    assert fetched == []


def test_the_token_does_buy_a_second_run_on_a_spent_night(monkeypatch):
    import datetime
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ENABLED', '1')
    # One link a night, two links to read, so the family is still in the
    # queue after the first run and there is real work left to buy.
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_MAX_IDS_PER_USER', '1')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Alpha headline words', 'g1'),
                        _row(2, 'Beta headline words', 'g2')]})
    mailbox = {'g1': _mail('Alpha headline words', 'Alpha headline words'),
               'g2': _mail('Beta headline words', 'Beta headline words')}
    night = datetime.datetime(2026, 9, 5, 3, 0)
    quiet = lambda s, b: None

    assert slc.maybe_run(db, _reader(mailbox), now_utc=night,
                         send_fn=quiet)['ran'] is True
    assert slc.maybe_run(db, _reader(mailbox), now_utc=night,
                         send_fn=quiet)['ran'] is False
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_RUN_NOW', 'again-please')
    assert slc.maybe_run(db, _reader(mailbox), now_utc=night,
                         send_fn=quiet)['ran'] is True


def test_a_family_we_cannot_open_does_not_hold_the_pass_open():
    """A dead Gmail is not readable tomorrow either. Carrying them would
    keep the pass unfinished and mail a report about it every night."""
    db = FakeDB([{'id': 'u1', 'email': 'dead@x.com'}],
                {'u1': [_row(1, 'Anything at all here', 'g1')]})
    result = slc.run_cleanup(db, lambda uid: None)
    assert result['families'][0]['skipped'] == 'no Gmail connection'
    assert result['fleet_complete'] is True


def test_nothing_left_means_no_email(monkeypatch):
    import datetime
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_ENABLED', '1')
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}])
    slc.write_cursor({'done': ['u1'], 'completed_at': ''})
    out = slc.maybe_run(db, _reader({}),
                        now_utc=datetime.datetime(2026, 9, 5, 3, 0))
    assert out == {'ran': False, 'reason': 'every family has been read'}


# ---------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------

def test_the_report_says_nothing_changed_when_nothing_changed():
    result = {'executed': False, 'families_left': 12, 'stopped_by': '',
              'fleet_complete': False,
              'families': [{'email': 'a@x.com', 'checked': 30, 'cleared': 4,
                            'examples': [{'row': 'Party', 'opened': 'News'}]}]}
    subject, text = slc.build_report(result)
    assert 'nothing changed yet' in subject
    assert 'Nothing was changed' in text
    assert 'not a deleted row' in text
    assert '12 families still to read' in text


def test_the_report_is_plain_english_with_no_flag_names():
    result = {'executed': True, 'families_left': 0, 'stopped_by': '',
              'fleet_complete': True,
              'families': [{'email': 'a@x.com', 'checked': 9, 'cleared': 1,
                            'examples': []}]}
    subject, text = slc.build_report(result)
    blob = subject + text
    for banned in ('SOURCE_LINK', '.py', 'gmail_id', 'plan_content_repairs'):
        assert banned not in blob
    assert 'Every family has now been read' in text


def test_interim_cleanup_receipt_does_not_email(monkeypatch):
    result = {'executed': False, 'families_left': 12, 'stopped_by': '',
              'fleet_complete': False,
              'families': [{'email': 'a@x.com', 'checked': 30, 'cleared': 4,
                            'examples': []}]}
    monkeypatch.setattr(slc, 'run_cleanup', lambda *a, **kw: result)
    sent = []

    out = slc.send_cleanup_report(
        object(), lambda uid: None,
        send_fn=lambda subject, body: sent.append(subject))

    assert out['sent'] is False
    assert sent == []


def test_completed_cleanup_still_emails_once(monkeypatch):
    result = {'executed': True, 'families_left': 0, 'stopped_by': '',
              'fleet_complete': True,
              'families': [{'email': 'a@x.com', 'checked': 9, 'cleared': 1,
                            'examples': []}]}
    monkeypatch.setattr(slc, 'run_cleanup', lambda *a, **kw: result)
    sent = []
    def fake_founder(subject, body, **kwargs):
        sender = kwargs.get('sender')
        if sender:
            sender(subject=subject, text_body=body)
        return {'status': 'submitted', 'durable': True}
    monkeypatch.setattr('founder_ops.send_founder_alert', fake_founder)

    out = slc.send_cleanup_report(
        object(), lambda uid: None,
        send_fn=lambda subject, body: sent.append(subject))

    assert out['sent'] is True
    assert out['status'] == 'submitted'
    assert len(sent) == 1


# ---------------------------------------------------------------------------
# it cannot run itself by accident
# ---------------------------------------------------------------------------

def test_nothing_in_a_send_path_imports_the_cleanup():
    """It rides the watchdog sweep only. A letter must never wait on it."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ('main.py', 'digest_sender.py', 'oneshot_digest.py',
                 'scheduler.py', 'email_service.py'):
        with open(os.path.join(here, name), encoding='utf-8') as f:
            assert 'source_link_cleanup' not in f.read(), name


def test_an_attachment_stub_is_never_cleared_end_to_end():
    """The false-drop class read out of the first live report (2026-09-05):
    an email whose substance is in an attached file has almost no text,
    and the light reader cannot see it. Silence like that is not
    disagreement, so the link stands."""
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Kindergarten Transition Day '
                             '(8:30am-11:30am, No Lunch)', 'g1')]})
    mailbox = {'g1': _mail('Kindergarten 2026 Transition Schedule',
                           'The schedule is attached.', stub=True)}
    out = slc.run_cleanup(db, _reader(mailbox), save_cursor=False)
    assert sum(f['cleared'] for f in out['families']) == 0


def test_a_report_only_pass_does_not_count_as_done_for_a_real_one(tmp_path):
    """A dry run fixes nothing, so the families it walked must be walked
    again once the sweep is allowed to act. Otherwise flipping execute on
    skips everyone the report already covered and their wrong links
    survive forever."""
    slc.write_cursor({'done': ['u1', 'u2'], 'completed_at': '',
                      'executed': False, 'seen': {'u3': ['source-hash']}})
    assert slc.read_cursor(executing=False)['done'] == ['u1', 'u2']
    assert slc.read_cursor(executing=False)['seen'] == {'u3': ['source-hash']}
    assert slc.read_cursor(executing=True) == {
        'done': [], 'completed_at': '', 'executed': False, 'seen': {}}


def test_an_executed_pass_stays_done(tmp_path):
    slc.write_cursor({'done': ['u1'], 'completed_at': '', 'executed': True,
                      'seen': {'u2': ['source-hash']}})
    assert slc.read_cursor(executing=True)['done'] == ['u1']
    assert slc.read_cursor(executing=False)['done'] == ['u1']
    assert slc.read_cursor(executing=True)['seen'] == {'u2': ['source-hash']}


def test_a_run_that_acts_stamps_the_cursor(monkeypatch):
    monkeypatch.setattr(slr, 'apply_repairs',
                        lambda db, uid, actions, execute: None)
    db = FakeDB([{'id': 'u1', 'email': 'a@x.com'}],
                {'u1': [_row(1, 'Squishy Dumpling Birthday Party', 'g1')]})
    slc.run_cleanup(db, _reader({'g1': _mail('Yearbook Presale',
                                             'Order today')}), execute=True)
    assert slc.read_cursor()['executed'] is True


def test_it_stops_before_the_morning_backup_whatever_the_budget_says():
    """quiet_window_state is a start check with no deadline. A run that
    begins late in the band must not walk into the 07:15 SQLite backup
    and the 7am ET wave, so the budget carries the deadline itself."""
    from datetime import datetime as _dt
    b = slc.Budget(clock=lambda: _dt(2026, 9, 5, 7, 2))
    assert b.can_spend() is False
    assert 'quiet window' in b.stopped_by
    early = slc.Budget(clock=lambda: _dt(2026, 9, 5, 3, 2))
    assert early.can_spend() is True
