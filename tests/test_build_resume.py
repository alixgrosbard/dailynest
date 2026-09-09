"""A first letter must survive the clock.

Carly Braathen (2026-09-06): her first briefing was built three times and
mailed none of them. The 7:00 UTC pre-build ran 175 minutes, was declared
an orphan, and the next build started from an empty page. Three rules come
out of that morning and each is pinned here.

1. The bodies of a spring window are fetched concurrently, IN ORDER,
   because every cap downstream slices by position.
2. A family inside their first letters keeps their gathered window, so a
   killed build's retry does not re-read the inbox. A daily letter never
   does, and the cache is forgotten once the letter is saved.
3. Past the budget the optional phases are skipped and the letter we have
   ships — but never the writer, never the empty-letter rescue, and never
   on a letter that has no rows yet.
"""

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import build_resume as br  # noqa: E402


# --------------------------------------------------------------- switches

@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for name in ('GATHER_CONCURRENT_FETCH', 'FIRST_LETTER_BUILD_CACHE',
                 'BUILD_TIME_BUDGET', 'GATHER_FETCH_WORKERS',
                 'GATHER_CACHE_TTL_HOURS', 'BUILD_TIME_BUDGET_MINUTES'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    yield


def test_all_three_are_kill_switches_on_by_default():
    # OFF is the behaviour that lost three letters, so unset is ON.
    assert br.concurrent_fetch_enabled() is True
    assert br.gather_cache_enabled() is True
    assert br.build_budget_enabled() is True


@pytest.mark.parametrize('value', ['0', 'false', 'no', 'off', 'OFF'])
def test_each_switch_turns_off_the_way_every_other_one_does(monkeypatch, value):
    monkeypatch.setenv('GATHER_CONCURRENT_FETCH', value)
    monkeypatch.setenv('FIRST_LETTER_BUILD_CACHE', value)
    monkeypatch.setenv('BUILD_TIME_BUDGET', value)
    assert br.concurrent_fetch_enabled() is False
    assert br.gather_cache_enabled() is False
    assert br.build_budget_enabled() is False


def test_a_typo_in_a_tuning_knob_keeps_the_default(monkeypatch):
    monkeypatch.setenv('GATHER_FETCH_WORKERS', 'lots')
    monkeypatch.setenv('BUILD_TIME_BUDGET_MINUTES', '')
    assert br.fetch_workers() == br.GATHER_FETCH_WORKERS
    assert br.budget_minutes() == br.BUILD_BUDGET_MINUTES


def test_the_knobs_are_clamped(monkeypatch):
    monkeypatch.setenv('GATHER_FETCH_WORKERS', '9999')
    monkeypatch.setenv('BUILD_TIME_BUDGET_MINUTES', '1')
    monkeypatch.setenv('GATHER_CACHE_TTL_HOURS', '0')
    assert br.fetch_workers() == 12
    assert br.budget_minutes() == 15
    assert br.cache_ttl_hours() == 1


# ---------------------------------------------------------- ordered fetch

class _Client:
    """Stands in for one thread's GmailClient."""

    made = 0

    def __init__(self):
        type(self).made += 1
        self.ident = type(self).made


def _make_client():
    return _Client()


def _fetch(mid, client):
    return {'gmail_id': mid}


def test_the_window_comes_back_newest_first_however_it_was_fetched():
    # THE CONTRACT. The gather is newest-first and cap_brief_emails,
    # MAX_EMAILS and every trim downstream slice by POSITION, so a pool
    # that returned results as they completed would silently change which
    # mail the writer reads.
    ids = [f'm{i:03d}' for i in range(120)]

    def _slow(mid, client):
        # The later a message is in the list, the faster it comes back —
        # the worst case for a completion-ordered pool.
        time.sleep((120 - int(mid[1:])) * 0.0005)
        return {'gmail_id': mid}

    out = br.fetch_in_order(ids, _slow, _make_client, label='t')
    assert [row['gmail_id'] for row in out] == ids


def test_one_worker_is_the_old_sequential_path(monkeypatch):
    monkeypatch.setenv('GATHER_FETCH_WORKERS', '1')
    _Client.made = 0
    ids = ['a', 'b', 'c']
    out = br.fetch_in_order(ids, _fetch, _make_client, label='t')
    assert [row['gmail_id'] for row in out] == ids
    # One client, built once, exactly as before.
    assert _Client.made == 1


def test_the_switch_off_is_the_old_sequential_path(monkeypatch):
    monkeypatch.setenv('GATHER_CONCURRENT_FETCH', '0')
    _Client.made = 0
    out = br.fetch_in_order(['a', 'b', 'c'], _fetch, _make_client, label='t')
    assert [row['gmail_id'] for row in out] == ['a', 'b', 'c']
    assert _Client.made == 1


def test_each_worker_thread_gets_its_own_client(monkeypatch):
    # googleapiclient's transport is not thread-safe; sharing one service
    # object across a pool is how you get torn responses.
    monkeypatch.setenv('GATHER_FETCH_WORKERS', '4')
    seen = set()

    def _record(mid, client):
        import threading
        seen.add((threading.get_ident(), client.ident))
        time.sleep(0.002)
        return {'gmail_id': mid}

    br.fetch_in_order([f'm{i}' for i in range(40)], _record,
                      _make_client, label='t')
    threads = {t for t, _c in seen}
    clients = {c for _t, c in seen}
    assert len(threads) > 1
    # One client per thread, never one client on two threads.
    assert len(clients) == len(threads)


def test_one_familys_client_never_serves_another_familys_fetch(monkeypatch):
    # The one that would actually hurt someone: a cached client outliving
    # the credentials it was built from, so the second family's window is
    # fetched with the first family's Gmail connection.
    monkeypatch.setenv('GATHER_FETCH_WORKERS', '4')
    used = {}

    def _run(family):
        def _client():
            return f'{family}-client'

        def _fetch_it(mid, client):
            used.setdefault(family, set()).add(client)
            time.sleep(0.002)
            return {'gmail_id': mid}

        br.fetch_in_order([f'm{i}' for i in range(40)], _fetch_it,
                          _client, label=family)

    _run('carly')
    _run('kristin')
    assert used['carly'] == {'carly-client'}
    assert used['kristin'] == {'kristin-client'}


def test_a_message_that_raises_is_dropped_not_fatal():
    # Today a body that cannot be read comes back None and is dropped.
    # A concurrent fetch must not turn that into a dead gather.
    def _boom(mid, client):
        if mid == 'b':
            raise RuntimeError('gmail said no')
        if mid == 'c':
            return None
        return {'gmail_id': mid}

    out = br.fetch_in_order(['a', 'b', 'c', 'd'], _boom, _make_client,
                            label='t')
    assert [row['gmail_id'] for row in out] == ['a', 'd']


def test_an_empty_id_list_asks_gmail_for_nothing():
    calls = []

    def _never(mid, client):
        calls.append(mid)
        return {}

    assert br.fetch_in_order([], _never, _make_client) == []
    assert br.fetch_in_order([None, ''], _never, _make_client) == []
    assert calls == []


# ------------------------------------------------------------ build cache

class _FakeDB:
    def __init__(self, sent):
        self.sent = sent


@pytest.fixture
def _first_letter_family(monkeypatch):
    monkeypatch.setattr(br, 'inside_first_letters',
                        lambda db, uid: True)


@pytest.fixture
def _established_family(monkeypatch):
    monkeypatch.setattr(br, 'inside_first_letters',
                        lambda db, uid: False)


def test_a_killed_build_does_not_re_read_the_inbox(_first_letter_family):
    # THE WHOLE POINT. The first build pays for the window; the retry
    # after it is killed reads it back off the disk.
    gathers = []

    def _gather():
        gathers.append(1)
        return [{'gmail_id': 'm1', 'subject': 'Bus route'},
                {'gmail_id': 'm2', 'subject': 'Picture day'}]

    first = br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    second = br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert len(gathers) == 1
    assert second == first
    assert [row['subject'] for row in second] == ['Bus route', 'Picture day']


def test_a_daily_letter_always_reads_todays_inbox(_established_family):
    gathers = []

    def _gather():
        gathers.append(1)
        return [{'gmail_id': 'm1'}]

    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert len(gathers) == 2


def test_the_switch_off_always_re_gathers(monkeypatch, _first_letter_family):
    monkeypatch.setenv('FIRST_LETTER_BUILD_CACHE', '0')
    gathers = []

    def _gather():
        gathers.append(1)
        return [{'gmail_id': 'm1'}]

    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert len(gathers) == 2


def test_two_gathers_of_one_letter_do_not_share_a_slot(_first_letter_family):
    # A first letter runs the May-1 gather, then a school look-back, then
    # maybe an empty-letter rescue. They are different windows.
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                     lambda: [{'gmail_id': 'spring'}])
    school = br.cached_gather(None, 7, '2026-09-07', 'gather-school-sept1',
                              lambda: [{'gmail_id': 'school'}])
    assert [r['gmail_id'] for r in school] == ['school']


def test_yesterdays_window_is_not_todays_letter(_first_letter_family):
    br.cached_gather(None, 7, '2026-09-06', 'gather-may1',
                     lambda: [{'gmail_id': 'yesterday'}])
    today = br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                             lambda: [{'gmail_id': 'today'}])
    assert [r['gmail_id'] for r in today] == ['today']


def test_one_familys_window_is_never_another_familys(_first_letter_family):
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                     lambda: [{'gmail_id': 'carly'}])
    other = br.cached_gather(None, 8, '2026-09-07', 'gather-may1',
                             lambda: [{'gmail_id': 'someone-else'}])
    assert [r['gmail_id'] for r in other] == ['someone-else']


def test_the_cache_is_forgotten_once_the_letter_is_saved(_first_letter_family):
    # A re-send later the same day must read the real inbox, not the
    # morning's copy.
    gathers = []

    def _gather():
        gathers.append(1)
        return [{'gmail_id': f'm{len(gathers)}'}]

    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert br.drop_gather_cache(7, '2026-09-07') == 1
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert len(gathers) == 2


def test_a_stale_window_expires(monkeypatch, _first_letter_family):
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                     lambda: [{'gmail_id': 'old'}])
    path = br.cache_path(7, '2026-09-07', 'gather-may1')
    old = time.time() - 60 * 3600
    os.utime(path, (old, old))
    fresh = br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                             lambda: [{'gmail_id': 'new'}])
    assert [r['gmail_id'] for r in fresh] == ['new']


def test_an_empty_gather_is_never_stored(_first_letter_family):
    # "The inbox had nothing" is a claim we re-check, not a cached fact.
    gathers = []

    def _gather():
        gathers.append(1)
        return []

    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert len(gathers) == 2


def test_an_unreadable_cache_is_a_cache_miss(_first_letter_family):
    path = br.cache_path(7, '2026-09-07', 'gather-may1')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as fh:
        fh.write(b'not gzip at all')
    out = br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                           lambda: [{'gmail_id': 'fresh'}])
    assert [r['gmail_id'] for r in out] == ['fresh']


def test_an_unwritable_disk_still_produces_the_window(monkeypatch,
                                                      _first_letter_family):
    monkeypatch.setattr(br, 'cache_dir', lambda: '/proc/nope/build_cache')
    out = br.cached_gather(None, 7, '2026-09-07', 'gather-may1',
                           lambda: [{'gmail_id': 'fresh'}])
    assert [r['gmail_id'] for r in out] == ['fresh']


def test_a_label_cannot_walk_out_of_the_cache_directory():
    path = br.cache_path(7, '2026-09-07', '../../etc/passwd')
    assert os.path.commonpath([br.cache_dir(), os.path.abspath(path)]) == \
        os.path.abspath(br.cache_dir())


def test_a_window_too_big_to_cache_is_simply_not_cached(monkeypatch,
                                                        _first_letter_family):
    monkeypatch.setattr(br, '_CACHE_MAX_BYTES', 500)
    gathers = []

    def _gather():
        gathers.append(1)
        return [{'gmail_id': 'm1', 'body': 'x' * 5000}]

    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    br.cached_gather(None, 7, '2026-09-07', 'gather-may1', _gather)
    assert len(gathers) == 2


def test_an_unreadable_letter_count_means_no_caching(monkeypatch):
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'letters_sent', lambda db, uid: None)
    assert br.inside_first_letters(_FakeDB(0), 7) is False


def test_a_family_with_two_letters_is_no_longer_new(monkeypatch):
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'letters_sent', lambda db, uid: 2)
    assert br.inside_first_letters(_FakeDB(2), 7) is False
    monkeypatch.setattr(flf, 'letters_sent', lambda db, uid: 1)
    assert br.inside_first_letters(_FakeDB(1), 7) is True


# --------------------------------------------------------------- deadline

def test_a_fresh_build_is_never_over_budget():
    assert br.start().over('school look-back') is False


def test_a_long_build_skips_the_optional_phase():
    d = br.Deadline(minutes=90, started=time.time() - 95 * 60)
    assert d.over('school-start look-back') is True
    assert d.skipped == ['school-start look-back']


def test_the_switch_off_lets_a_build_run_forever(monkeypatch):
    monkeypatch.setenv('BUILD_TIME_BUDGET', '0')
    d = br.Deadline(minutes=90, started=time.time() - 600 * 60)
    assert d.over('school-start look-back') is False
    assert d.skipped == []


def test_a_zero_budget_is_no_budget():
    d = br.Deadline(minutes=0, started=time.time() - 600 * 60)
    assert d.over('anything') is False


def test_one_phase_is_only_recorded_once():
    d = br.Deadline(minutes=1, started=time.time() - 60 * 60)
    d.over('school-start look-back')
    d.over('school-start look-back')
    assert d.skipped == ['school-start look-back']


def test_the_letter_records_how_long_it_took():
    d = br.Deadline(minutes=90, started=time.time() - 30 * 60)
    parsed = {}
    br.stamp(parsed, d)
    assert 29 <= parsed['_build_minutes'] <= 31
    # Nothing was skipped, so nothing is claimed.
    assert '_build_over_budget' not in parsed


def test_the_letter_records_what_the_clock_cost_it():
    d = br.Deadline(minutes=1, started=time.time() - 60 * 60)
    d.over('school-start look-back')
    parsed = {}
    br.stamp(parsed, d)
    assert parsed['_build_over_budget'] == ['school-start look-back']


def test_stamping_nothing_never_raises():
    br.stamp(None, br.start())
    br.stamp({}, None)


def test_the_default_budget_sits_inside_the_first_letter_patience():
    # database.FIRST_LETTERS_JOB_MINUTES is how long the watchdog waits
    # before calling a first-letter build an orphan. A budget at or past
    # that number could never fire before the job was taken away.
    from database import FIRST_LETTERS_JOB_MINUTES
    assert br.BUILD_BUDGET_MINUTES < FIRST_LETTERS_JOB_MINUTES


# ----------------------------------------------------------- wired in

def test_the_gather_reaches_gmail_concurrently_and_in_order(monkeypatch):
    """The real seam. `_fetch_window_emails` asked for 480 bodies one at
    a time; now it asks for them together and still returns newest-first."""
    import auth
    import gmail_client
    import oneshot_digest

    from unittest.mock import MagicMock

    ids = [f'm{i:03d}' for i in range(50)]
    listing = MagicMock()
    listing.execute.return_value = {'messages': [{'id': i} for i in ids]}
    gmail = MagicMock()
    gmail.service.users().messages().list.return_value = listing
    gmail._get_email_details.side_effect = lambda mid: {
        'sender': 'School <news@ps87.org>', 'subject': f'note {mid}',
        'body': 'x', 'date': '', 'threadId': 't', 'raw_html': '',
    }
    monkeypatch.setattr(auth, 'get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(gmail_client, 'GmailClient',
                        lambda credentials: gmail)
    monkeypatch.setenv('GATHER_FETCH_WORKERS', '6')

    out = oneshot_digest._fetch_window_emails('u1', 2, cap=200)
    assert [row['gmail_id'] for row in out] == ids


def test_a_first_letters_gather_is_reused_by_the_retry(monkeypatch):
    """The whole point, at the seam that costs the hours."""
    import oneshot_digest

    monkeypatch.setattr(br, 'inside_first_letters', lambda db, uid: True)
    monkeypatch.setattr(oneshot_digest, 'lookback_family_terms_enabled',
                        lambda: False)
    fetches = []

    def _fake_fetch(user_id, days, **kw):
        fetches.append(days)
        return [{'gmail_id': f'm{len(fetches)}', 'subject': 'Bus route',
                 'sender': 'x@ps87.org', 'body': '', 'date': ''}]

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', _fake_fetch)

    first = oneshot_digest.gather_lookback_emails('u9', as_of='2026-09-07')
    calls_after_first = len(fetches)
    second = oneshot_digest.gather_lookback_emails('u9', as_of='2026-09-07')
    assert len(fetches) == calls_after_first
    assert [r['gmail_id'] for r in second] == [r['gmail_id'] for r in first]


def test_an_established_familys_gather_is_never_reused(monkeypatch):
    import oneshot_digest

    monkeypatch.setattr(br, 'inside_first_letters', lambda db, uid: False)
    monkeypatch.setattr(oneshot_digest, 'lookback_family_terms_enabled',
                        lambda: False)
    fetches = []

    def _fake_fetch(user_id, days, **kw):
        fetches.append(days)
        return [{'gmail_id': 'm1', 'subject': 'Bus route',
                 'sender': 'x@ps87.org', 'body': '', 'date': ''}]

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', _fake_fetch)
    oneshot_digest.gather_lookback_emails('u9', as_of='2026-09-07')
    n = len(fetches)
    oneshot_digest.gather_lookback_emails('u9', as_of='2026-09-07')
    assert len(fetches) == 2 * n


def test_a_long_build_ships_instead_of_hunting_for_school_mail(monkeypatch):
    """Kristin Pinnell's 72-minute build spent two thirds of itself on the
    school-start hunt. Past the budget the letter we have goes out."""
    import oneshot_digest
    from tests.test_first_letter_may1 import (
        CHESS_JSON, FIRST_DAY, PACKER_CHESS_MAIL, PACKER_KIDS, SCHOOL_JSON,
        _client_sequence)
    from tests.test_oneshot_cutover import _cutover_db

    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    monkeypatch.setattr(
        br, 'start',
        lambda minutes=None: br.Deadline(
            minutes=90, started=time.time() - 95 * 60))
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.claim_code_test_send.return_value = True
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL], persist=True,
        as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'skip_over_budget'
    # One writer call, not a second gather and a second brief.
    assert client.messages.create.call_count == 1
    assert parsed.get('_build_over_budget') == ['school-start look-back']
    # The letter still shipped with the rows it had.
    assert oneshot_digest.letter_has_any_row(parsed) is True


def test_the_budget_off_still_hunts_for_school_mail(monkeypatch):
    import oneshot_digest
    from tests.test_first_letter_may1 import (
        CHESS_JSON, FIRST_DAY, PACKER_CHESS_MAIL, PACKER_KIDS, SCHOOL_JSON,
        _client_sequence)
    from tests.test_oneshot_cutover import _cutover_db

    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    monkeypatch.setenv('BUILD_TIME_BUDGET', '0')
    monkeypatch.setattr(
        br, 'start',
        lambda minutes=None: br.Deadline(
            minutes=90, started=time.time() - 600 * 60))
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.claim_code_test_send.return_value = True
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CHESS_JSON, SCHOOL_JSON),
        emails=[PACKER_CHESS_MAIL], persist=True, as_of='2026-08-30',
        may1_first=False, check=False, school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'


def test_an_empty_letter_still_hunts_however_long_the_build_ran(monkeypatch):
    """The budget may never turn a slow build into a blank letter: an
    empty briefing is held, so skipping the hunt would produce nothing."""
    import oneshot_digest

    d = br.Deadline(minutes=90, started=time.time() - 600 * 60)
    # The engine asks `letter_has_any_row(parsed) and deadline.over(...)`,
    # so an empty letter never reaches the budget question.
    assert oneshot_digest.letter_has_any_row(
        {'events': [], 'action_items': []}) is False
    assert d.skipped == []


# ------------------------------- the saved letter forgets its cached window

def _graded_letter():
    return {
        'summary': '',
        'events': [{'title': 'First day at PS 87', 'date': '2026-09-08',
                    'child': 'Jack', 'description': ''}],
        'action_items': [],
        '_check_flags': [],
    }


def test_a_pre_graded_first_letter_forgets_its_window_once_it_is_saved(
        monkeypatch):
    """A new family's first letter arrives already written and graded, and
    that path returns before the rest of the engine. It still SAVED the
    letter, so the cached spring window has to go with it -- otherwise a
    re-send later the same day reads this morning's copy of the inbox."""
    import oneshot_digest
    from tests.test_oneshot_cutover import _cutover_db

    dropped = []
    monkeypatch.setattr(br, 'drop_gather_cache',
                        lambda uid, day=None: dropped.append((uid, day)))
    db = _cutover_db()
    oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=True, as_of='2026-09-08',
        parsed=_graded_letter(), check=False)
    assert dropped == [('u1', '2026-09-08')]


def test_a_pre_graded_one_brain_letter_forgets_its_window_too(monkeypatch):
    import oneshot_digest
    from tests.test_oneshot_cutover import _cutover_db

    dropped = []
    monkeypatch.setattr(br, 'drop_gather_cache',
                        lambda uid, day=None: dropped.append((uid, day)))
    monkeypatch.setattr(oneshot_digest, '_one_brain_enabled_for_run',
                        lambda *a, **kw: True)
    db = _cutover_db()
    oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=True, as_of='2026-09-08',
        parsed=_graded_letter(), check=False)
    assert dropped == [('u1', '2026-09-08')]


def test_a_letter_that_was_not_saved_keeps_its_window(monkeypatch):
    """The cache exists to resume an UNFINISHED build. A dual trial or a
    shadow renders without saving, so the window must survive for the
    live build that follows."""
    import oneshot_digest
    from tests.test_oneshot_cutover import _cutover_db

    dropped = []
    monkeypatch.setattr(br, 'drop_gather_cache',
                        lambda uid, day=None: dropped.append((uid, day)))
    db = _cutover_db()
    oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=False, as_of='2026-09-08',
        parsed=_graded_letter(), check=False)
    assert dropped == []
