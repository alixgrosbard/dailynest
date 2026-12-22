"""The re-read window log counts the morning mail window and nothing else.

It measures how many emails in the letter writer's window are newer than the
previous letter. It must never change what the writer reads, and it must
never put anything but counts in the log.
"""
import copy
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od  # noqa: E402
import reread_window_log as rwl  # noqa: E402
from tests.test_one_brain_two_layer import (  # noqa: E402
    EMAILS, FOUNDER, HOMECOMING_EMAIL, _source_group, _writer_client)

UTC = timezone.utc
SINCE = datetime(2026, 8, 28, 12, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 8, 29, 11, 54, 0, tzinfo=UTC)
LINE_RE = re.compile(
    r'^\[reread-window\] caller=[a-z_.]+ live=[01] window_days=\d+ '
    r'cap=\d+ total=\d+ newer_than_last_letter=(\d+|na) unknown_time=\d+ '
    r'total_chars=\d+ newer_chars=(\d+|na) '
    r'last_letter=(found|none) hours_since_last_letter=(\d+\.\d|na)$')


def _ms(dt):
    return str(int(dt.timestamp() * 1000))


def _mail(i, received=None, **extra):
    mail = {'gmail_id': f'g{i}', 'subject': f'Subject {i}',
            'sender': 'office@school.org', 'body': f'Body {i}'}
    if received is not None:
        mail['received_at'] = received
    mail.update(extra)
    return mail


def _lines(capsys):
    out = capsys.readouterr().out
    return [ln for ln in out.splitlines() if '[reread-window]' in ln]


# ------------------------------------------------------------ count_window

def test_count_window_splits_before_at_and_after_the_previous_letter():
    emails = [
        _mail(1, _ms(SINCE - timedelta(hours=5))),
        _mail(2, _ms(SINCE)),
        _mail(3, _ms(SINCE + timedelta(seconds=1))),
        _mail(4, _ms(SINCE + timedelta(hours=9))),
    ]
    counts = rwl.count_window(emails, SINCE)
    chars = [od._writer_email_chars(e) for e in emails]
    assert counts == {'total': 4, 'newer': 2, 'unknown_time': 0,
                      'total_chars': sum(chars),
                      'newer_chars': chars[2] + chars[3]}


def test_an_email_with_no_readable_time_is_never_newer():
    emails = [_mail(1, _ms(SINCE + timedelta(hours=1))), _mail(2),
              _mail(3, 'garbage', date='not a date')]
    counts = rwl.count_window(emails, SINCE)
    chars = [od._writer_email_chars(e) for e in emails]
    assert counts == {'total': 3, 'newer': 1, 'unknown_time': 2,
                      'total_chars': sum(chars), 'newer_chars': chars[0]}


def test_no_previous_letter_means_newer_is_none_and_total_is_right():
    emails = [_mail(1, _ms(SINCE)), _mail(2), _mail(3, _ms(NOW))]
    counts = rwl.count_window(emails, None)
    assert counts == {'total': 3, 'newer': None, 'unknown_time': 1,
                      'total_chars': sum(od._writer_email_chars(e)
                                        for e in emails),
                      'newer_chars': None}
    line = rwl.format_line(counts, caller='oneshot_digest', live=True,
                           window_days=2, cap=120, since=None, now=NOW)
    assert 'newer_than_last_letter=na' in line
    assert 'last_letter=none' in line
    assert 'hours_since_last_letter=na' in line
    assert 'total=3' in line


# ------------------------------------------------------ email_received_time

def test_email_received_time_reads_gmails_clock_in_every_shape():
    want = datetime(2026, 8, 28, 13, 30, 0, tzinfo=UTC)
    ms = int(want.timestamp() * 1000)
    assert rwl.email_received_time({'received_at': str(ms)}) == want
    assert rwl.email_received_time({'received_at': ms}) == want
    assert rwl.email_received_time(
        {'received_at': str(ms // 1000)}) == want
    assert rwl.email_received_time(
        {'received_at': '2026-08-28T13:30:00Z'}) == want
    assert rwl.email_received_time(
        {'received_at': '2026-08-28T09:30:00-04:00'}) == want


def test_email_received_time_falls_back_to_the_date_header():
    got = rwl.email_received_time(
        {'date': 'Fri, 28 Aug 2026 09:00:00 -0400'})
    assert got == datetime(2026, 8, 28, 13, 0, 0, tzinfo=UTC)
    assert got.tzinfo is not None
    naive = rwl.email_received_time({'date': '28 Aug 2026 09:00:00 -0000'})
    assert naive is not None and naive.tzinfo is not None
    # Gmail's clock wins over the header when both are present.
    both = rwl.email_received_time(
        {'received_at': _ms(SINCE), 'date': 'Fri, 28 Aug 2026 09:00:00 -0400'})
    assert both == SINCE


@pytest.mark.parametrize('email', [
    None, {}, {'received_at': None}, {'received_at': ''},
    {'received_at': 'garbage'}, {'received_at': True},
    {'received_at': '9' * 40}, {'received_at': ['x']},
    {'date': 'garbage'}, {'date': 12345}, {'date': ''}, 'not a dict',
])
def test_email_received_time_never_raises_on_bad_values(email):
    assert rwl.email_received_time(email) is None


# ----------------------------------------------------- previous_letter_time

def test_previous_letter_time_with_no_history_is_none(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    assert rwl.previous_letter_time(temp_db, uid) is None


def test_previous_letter_time_reads_the_newest_row_of_that_user(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    other = temp_db.create_user(email='other@example.com', google_id='g-2')
    old_id = temp_db.log_digest(3, 1, '<p>old</p>', user_id=uid)
    new_id = temp_db.log_digest(3, 1, '<p>new</p>', user_id=uid)
    other_id = temp_db.log_digest(3, 1, '<p>theirs</p>', user_id=other)
    temp_db.set_digest_history_sent_at(old_id, '2026-08-20 10:00:00')
    temp_db.set_digest_history_sent_at(new_id, '2026-08-27 11:00:00')
    temp_db.set_digest_history_sent_at(other_id, '2026-08-28 11:00:00')
    got = rwl.previous_letter_time(temp_db, uid)
    assert got == datetime(2026, 8, 27, 11, 0, 0, tzinfo=UTC)
    assert got.utcoffset() == timedelta(0)
    assert rwl.previous_letter_time(temp_db, other) == datetime(
        2026, 8, 28, 11, 0, 0, tzinfo=UTC)


def test_previous_letter_time_is_recent_after_a_fresh_log(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    temp_db.log_digest(3, 1, '<p>hi</p>', user_id=uid)
    got = rwl.previous_letter_time(temp_db, uid)
    assert got is not None and got.tzinfo is not None
    assert abs((datetime.now(UTC) - got).total_seconds()) < 10


def test_previous_letter_time_never_returns_another_users_letter(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    other = temp_db.create_user(email='other@example.com', google_id='g-2')
    temp_db.log_digest(3, 1, '<p>theirs</p>', user_id=other)
    assert rwl.previous_letter_time(temp_db, uid) is None


# ------------------------------------------------------------ format_line

def test_format_line_is_pinned():
    counts = {'total': 57, 'newer': 14, 'unknown_time': 0,
              'total_chars': 91234, 'newer_chars': 20110}
    since = NOW - timedelta(hours=23, minutes=54)
    line = rwl.format_line(counts, caller='oneshot_digest', live=True,
                           window_days=2, cap=120, since=since, now=NOW)
    assert line == (
        '[reread-window] caller=oneshot_digest live=1 window_days=2 cap=120 '
        'total=57 newer_than_last_letter=14 unknown_time=0 '
        'total_chars=91234 newer_chars=20110 '
        'last_letter=found hours_since_last_letter=23.9')


def test_format_line_marks_previews_and_clamps_negative_hours():
    counts = {'total': 2, 'newer': 0, 'unknown_time': 1,
              'total_chars': 800, 'newer_chars': 0}
    line = rwl.format_line(counts, caller='oneshot_digest.shadow', live=False,
                           window_days=2, cap=120,
                           since=NOW + timedelta(hours=3), now=NOW)
    assert 'live=0' in line
    assert line.endswith('last_letter=found hours_since_last_letter=0.0')
    assert LINE_RE.match(line)


def test_format_line_none_since_matches_the_documented_shape():
    line = rwl.format_line({'total': 5, 'newer': None, 'unknown_time': 5,
                            'total_chars': 4100, 'newer_chars': None},
                           caller='oneshot_digest', live=True, window_days=2,
                           cap=120, since=None)
    assert line == (
        '[reread-window] caller=oneshot_digest live=1 window_days=2 cap=120 '
        'total=5 newer_than_last_letter=na unknown_time=5 '
        'total_chars=4100 newer_chars=na '
        'last_letter=none hours_since_last_letter=na')


# ------------------------------------------------------------- log_window

def test_the_log_line_is_counts_only(temp_db, capsys):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    hid = temp_db.log_digest(3, 1, '<p>old</p>', user_id=uid)
    temp_db.set_digest_history_sent_at(hid, '2026-08-28 12:00:00')
    emails = [{
        'gmail_id': 'MSGID-zq81', 'subject': 'SUBJECT-vexillum-77',
        'sender': 'Sender Person <sender.zq@private-school.org>',
        'body': 'BODY-quokka-secret-42', 'to': 'parent.zq@example.com',
        'received_at': _ms(SINCE + timedelta(hours=2)),
    }, {
        'gmail_id': 'MSGID-aa02', 'subject': 'SUBJECT-other',
        'sender': 'x@y.org', 'body': 'BODY-other',
        'received_at': _ms(SINCE - timedelta(hours=2)),
    }]
    counts = rwl.log_window(temp_db, uid, emails, caller='oneshot_digest',
                            live=True, window_days=2, cap=120, now=NOW)
    chars = [od._writer_email_chars(e) for e in emails]
    assert counts == {'total': 2, 'newer': 1, 'unknown_time': 0,
                      'total_chars': sum(chars), 'newer_chars': chars[0]}
    lines = _lines(capsys)
    assert len(lines) == 1
    line = lines[0]
    assert LINE_RE.match(line), line
    assert f'total_chars={sum(chars)} newer_chars={chars[0]} ' in line
    for secret in ('MSGID-zq81', 'SUBJECT-vexillum-77', 'private-school',
                   'BODY-quokka-secret-42', 'parent.zq', 'Sender Person',
                   uid, FOUNDER):
        assert str(secret) not in line
    assert '@' not in line


def test_log_window_fails_open_and_prints_only_the_type_name(capsys):
    class BrokenDb:
        def get_user_digest_history(self, user_id, limit=1):
            raise RuntimeError('sk-ant-SECRET-token-body-of-an-email')

    got = rwl.log_window(BrokenDb(), 'u1', [_mail(1)], caller='oneshot_digest',
                         live=True, window_days=2, cap=120)
    assert got is None
    out = capsys.readouterr().out
    assert out.strip() == '[reread-window] skipped (non-fatal): RuntimeError'
    assert 'SECRET' not in out


def test_log_window_changes_nothing_it_is_given(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    temp_db.log_digest(3, 1, '<p>old</p>', user_id=uid)
    emails = [_mail(i, _ms(NOW - timedelta(hours=i))) for i in range(5)]
    emails.append(_mail(9, None, date='Fri, 28 Aug 2026 09:00:00 -0400'))
    before = copy.deepcopy(emails)
    original_list = emails
    original_dicts = list(emails)
    rwl.log_window(temp_db, uid, emails, caller='oneshot_digest', live=True,
                   window_days=2, cap=120)
    assert emails is original_list
    assert emails == before
    assert all(a is b for a, b in zip(emails, original_dicts))


# ------------------------------------- through run_oneshot_digest (offline)

@pytest.fixture
def one_brain(monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)


@pytest.fixture
def family(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-founder')
    temp_db.add_child(uid, 'Jack', school='PS 87', grade=1)
    temp_db.add_child(uid, 'Lucie', school='PS 87', grade=0)
    return temp_db, uid


def _writer():
    return _writer_client({
        'summary': 'Homecoming is coming up.', 'events': [],
        'action_items': [],
        'source_groups': [_source_group(HOMECOMING_EMAIL, events=[{
            'title': 'ECFS Homecoming', 'date': '2026-09-26',
            'time': '11:30 AM', 'child': 'Family',
            'description': 'Fieldston campus.', 'layer': 'must_know',
            'source_evidence': {'identity': 'Homecoming is Saturday',
                                'date': 'September 26',
                                'time': '11:30 AM'},
        }])],
    })


def _ordinary_emails(n, received):
    return [dict(EMAILS[0], gmail_id=f'mail-{i}',
                 subject=f'Ordinary message {i}', received_at=received(i))
            for i in range(n)]


def test_an_ordinary_build_logs_one_line_with_the_right_counts(
        one_brain, family, capsys):
    db, uid = family
    hid = db.log_digest(3, 1, '<p>yesterday</p>', user_id=uid)
    db.set_digest_history_sent_at(hid, '2026-08-28 12:00:00')
    emails = _ordinary_emails(
        5, lambda i: _ms(SINCE + timedelta(hours=1 if i < 2 else -1)))
    out = od.run_oneshot_digest(
        db, uid, client=_writer(), emails=emails, persist=False,
        as_of='2026-08-29', check=False)
    assert 'error' not in out
    lines = _lines(capsys)
    assert len(lines) == 1, lines
    assert LINE_RE.match(lines[0]), lines[0]
    assert ('caller=oneshot_digest live=0 window_days=2 cap=120 total=5 '
            'newer_than_last_letter=2 unknown_time=0 ') in lines[0]
    assert 'last_letter=found' in lines[0]
    chars = [od._writer_email_chars(e) for e in emails]
    assert (f'total_chars={sum(chars)} '
            f'newer_chars={chars[0] + chars[1]} ') in lines[0]


def test_a_live_build_marks_live_and_logs_the_cap(one_brain, family, capsys):
    db, uid = family
    emails = _ordinary_emails(od.MAX_EMAILS + 15, lambda i: _ms(NOW))
    client = MagicMock()
    client.messages.create.return_value = (
        _writer().messages.create.return_value)
    od.run_oneshot_digest(db, uid, client=client, emails=emails,
                          persist=True, as_of='2026-08-29', check=False)
    lines = _lines(capsys)
    assert len(lines) == 1, lines
    assert f'live=1 window_days=2 cap={od.MAX_EMAILS} total=120 ' in lines[0]
    assert 'newer_than_last_letter=na' in lines[0]
    assert 'last_letter=none' in lines[0]


def _prompts(client):
    return [(c.args, c.kwargs) for c in client.messages.create.call_args_list]


def test_the_log_never_changes_what_the_writer_reads(
        one_brain, family, monkeypatch, capsys):
    db, uid = family
    hid = db.log_digest(3, 1, '<p>yesterday</p>', user_id=uid)
    db.set_digest_history_sent_at(hid, '2026-08-28 12:00:00')

    def build():
        client = _writer()
        out = od.run_oneshot_digest(
            db, uid, client=client,
            emails=_ordinary_emails(4, lambda i: _ms(SINCE + timedelta(
                hours=i - 1))),
            persist=False, as_of='2026-08-29', check=False)
        return client, out

    client_a, out_a = build()
    assert len(_lines(capsys)) == 1

    def boom(*a, **k):
        raise RuntimeError('log down')
    monkeypatch.setattr(rwl, 'log_window', boom)
    client_b, out_b = build()
    assert _lines(capsys) == [
        '[reread-window] skipped (non-fatal): RuntimeError']

    assert 'error' not in out_a and 'error' not in out_b
    assert _prompts(client_a) == _prompts(client_b)
    assert client_a.messages.create.call_count >= 1
    assert out_a == out_b


def test_an_import_failure_cannot_touch_the_build(
        one_brain, family, monkeypatch, capsys):
    db, uid = family
    monkeypatch.setitem(sys.modules, 'reread_window_log', None)
    out = od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=False, as_of='2026-08-29', check=False)
    assert 'error' not in out and out['events']
    assert _lines(capsys) == [
        '[reread-window] skipped (non-fatal): ModuleNotFoundError']


def test_the_first_letter_path_logs_nothing(one_brain, family, capsys):
    db, uid = family
    od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=False, may1_first=True, as_of='2026-08-29', check=False)
    assert _lines(capsys) == []


def test_the_pre_graded_path_logs_nothing(one_brain, family, capsys):
    db, uid = family
    graded = od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=False, as_of='2026-08-29', check=False)
    capsys.readouterr()
    od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=False, as_of='2026-08-29', check=False, parsed=graded)
    assert _lines(capsys) == []

# ---------------------------------------------------------- character counts

def test_character_counts_split_the_window_the_same_way_as_the_email_counts():
    emails = [
        _mail(1, _ms(SINCE - timedelta(hours=5)), body='x' * 3000),
        _mail(2, _ms(SINCE + timedelta(hours=1)), body='y' * 200),
        _mail(3, None, body="z" * 50,
              internal_date=_ms(SINCE + timedelta(hours=2))),
        _mail(4, body='no time ' * 40),
    ]
    counts = rwl.count_window(emails, SINCE)
    chars = [od._writer_email_chars(e) for e in emails]
    assert counts['total_chars'] == sum(chars) == od.writer_window_chars(emails)
    # Email 3 is timed by internal_date only, so its characters count as newer.
    assert counts['newer'] == 2
    assert counts['newer_chars'] == chars[1] + chars[2]
    assert counts['newer_chars'] < counts['total_chars']
    line = rwl.format_line(counts, caller='oneshot_digest', live=True,
                           window_days=2, cap=120, since=SINCE, now=NOW)
    assert LINE_RE.match(line), line
    assert (f'total_chars={sum(chars)} '
            f'newer_chars={chars[1] + chars[2]} ') in line


def test_character_counts_follow_text_length_not_email_count():
    short = [_mail(1, _ms(SINCE + timedelta(hours=1)), body='hi')]
    long = [_mail(1, _ms(SINCE + timedelta(hours=1)), body='hi ' * 1000)]
    assert (rwl.count_window(long, SINCE)['newer_chars']
            > rwl.count_window(short, SINCE)['newer_chars'] + 2000)


def test_character_counts_use_the_body_as_the_writer_trims_it():
    # A long quoted reply tail is trimmed before the writer reads it, so the
    # count should not charge for it either.
    plain = _mail(1, _ms(NOW), body='School picture day is Friday.')
    quoted = _mail(1, _ms(NOW), body=(
        'School picture day is Friday.\n\nOn Mon, Aug 24, 2026 at 9:00 AM '
        'Office <office@school.org> wrote:\n' + '> old text\n' * 500))
    assert rwl.email_chars(quoted) == rwl.email_chars(plain)
    assert rwl.email_chars(plain) == od._writer_email_chars(plain)


def test_character_count_falls_back_when_the_writer_measure_is_unavailable(
        monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('measure down')
    monkeypatch.setattr(od, '_writer_email_chars', boom)
    mail = _mail(1, _ms(NOW), body='hello')
    assert rwl.email_chars(mail) == (
        len('hello') + len('Subject 1') + len('office@school.org') + 120)
    counts = rwl.count_window([mail, 'not a dict', None], SINCE)
    assert counts['total'] == 3
    assert counts['total_chars'] == rwl.email_chars(mail)


def test_character_count_never_raises_on_bad_values():
    for bad in (None, 'text', 5, [], {'body': None}, {'body': ['x']},
                {'subject': object()}):
        assert isinstance(rwl.email_chars(bad), int)


def test_no_previous_letter_logs_total_chars_and_na_for_newer_chars(
        temp_db, capsys):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-1')
    emails = [_mail(1, _ms(NOW), body='a' * 100),
              _mail(2, _ms(NOW), body='b' * 300)]
    counts = rwl.log_window(temp_db, uid, emails, caller='oneshot_digest',
                            live=True, window_days=2, cap=120, now=NOW)
    assert counts['newer_chars'] is None
    assert counts['total_chars'] == od.writer_window_chars(emails)
    line = _lines(capsys)[0]
    assert f'total_chars={counts["total_chars"]} newer_chars=na ' in line
    assert LINE_RE.match(line), line


# ------------------------------------------------------------- internal_date

def test_internal_date_is_read_when_received_at_and_date_are_missing():
    want = datetime(2026, 8, 28, 13, 30, 0, tzinfo=UTC)
    ms = int(want.timestamp() * 1000)
    assert rwl.email_received_time({'internal_date': str(ms)}) == want
    assert rwl.email_received_time({'internal_date': ms}) == want
    assert rwl.email_received_time(
        {'internal_date': '2026-08-28T13:30:00Z'}) == want


def test_internal_date_is_read_when_the_date_header_is_unreadable():
    want = SINCE + timedelta(hours=3)
    assert rwl.email_received_time(
        {'date': 'garbage', 'internal_date': _ms(want)}) == want
    assert rwl.email_received_time(
        {'received_at': '', 'date': '', 'internal_date': _ms(want)}) == want


def test_received_at_and_the_date_header_win_over_internal_date():
    other = _ms(SINCE + timedelta(days=3))
    assert rwl.email_received_time(
        {'received_at': _ms(SINCE), 'internal_date': other}) == SINCE
    assert rwl.email_received_time(
        {'date': 'Fri, 28 Aug 2026 09:00:00 -0400',
         'internal_date': other}) == datetime(2026, 8, 28, 13, 0, tzinfo=UTC)


def test_internal_date_only_emails_are_counted_as_newer_or_older():
    emails = [
        _mail(1, None, internal_date=_ms(SINCE - timedelta(hours=2))),
        _mail(2, None, internal_date=_ms(SINCE + timedelta(hours=2))),
        _mail(3, None, internal_date='garbage'),
        _mail(4, None, internal_date=True),
    ]
    counts = rwl.count_window(emails, SINCE)
    assert counts['total'] == 4
    assert counts['newer'] == 1
    assert counts['unknown_time'] == 2
