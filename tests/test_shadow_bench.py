"""The overnight variant lab must never be able to change a real letter.

Most of these are refusals. The bench reads mail and writes files; the day it
can touch a customer is the day it stops being a lab.
"""
import copy
import os
import re
import time

import pytest

import shadow_bench


# --- the boundary -----------------------------------------------------------

SEND_PATH_MODULES = (
    'main.py', 'digest_sender.py', 'oneshot_digest.py', 'scheduler.py',
    'email_service.py', 'digest_recovery.py', 'letter_ledger_engine.py',
)


def test_no_send_path_imports_the_bench():
    """OFF is byte-identical by construction, not by flag discipline."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in SEND_PATH_MODULES:
        path = os.path.join(root, name)
        if not os.path.exists(path):
            continue
        src = open(path).read()
        assert not re.search(r'^\s*(import|from)\s+shadow_bench', src,
                             re.M), (
            f'{name} imports shadow_bench; the lab must stay out of the '
            f'send path entirely')


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv('SHADOW_BENCH_ENABLED', raising=False)
    assert shadow_bench.bench_enabled() is False


def test_tick_does_nothing_when_off(monkeypatch):
    monkeypatch.delenv('SHADOW_BENCH_ENABLED', raising=False)
    assert shadow_bench.daily_tick(db=None) == 'off'


def test_scope_can_only_narrow(monkeypatch):
    monkeypatch.setenv('SHADOW_BENCH_ACCOUNTS',
                       'alixgrosbard@gmail.com,a-stranger@example.com')
    allowed, refused = shadow_bench.bench_scope()
    assert allowed == ['alixgrosbard@gmail.com']
    assert refused == ['a-stranger@example.com'], (
        'an address outside the consent list must be NAMED, never silently '
        'dropped and never silently admitted')


def test_scope_default_is_the_named_list(monkeypatch):
    monkeypatch.delenv('SHADOW_BENCH_ACCOUNTS', raising=False)
    allowed, refused = shadow_bench.bench_scope()
    assert refused == []
    assert set(allowed) <= set(shadow_bench.BENCH_ALLOWLIST)


def test_the_lab_reads_more_than_one_family():
    """Founder 2026-08-29: 'dont just test on my account'. One inbox cannot
    answer a fleet question -- the 2026-08-28 test found the school-day loss
    on Frances, not on the founder, so a founder-only lab would have
    reported a clean night."""
    assert len(shadow_bench.BENCH_ALLOWLIST) > 1
    assert 'alixgrosbard@gmail.com' in shadow_bench.BENCH_ALLOWLIST


def test_the_list_is_named_never_every_customer():
    """Read-only is not the boundary; somebody choosing each address is."""
    import oneshot_digest
    assert shadow_bench.BENCH_ALLOWLIST == oneshot_digest.LIVE_ALLOWLIST
    assert isinstance(shadow_bench.BENCH_ALLOWLIST, frozenset)


def test_a_run_never_addresses_a_customer(monkeypatch):
    """The whole safety argument in one assertion: whoever the lab READS,
    the only address it ever WRITES to is the founder's."""
    sent = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sent.append(kw))
    monkeypatch.delenv('NOTIFY_EMAIL', raising=False)
    shadow_bench._email_founder({'run_id': 'r1', 'report': 'hello',
                                 'recommendation': {'winner': 'raw'}})
    assert len(sent) == 1
    assert sent[0]['to'] == 'alixgrosbard@gmail.com'
    for family in shadow_bench.BENCH_ALLOWLIST:
        if family != 'alixgrosbard@gmail.com':
            assert sent[0]['to'] != family


def test_tick_refuses_outside_the_quiet_window(monkeypatch):
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (False, 'it is the 7am wave'))
    reason = shadow_bench.daily_tick(db=None)
    assert 'quiet window' in reason


# --- the school guard -------------------------------------------------------

# Every probe below is one Cursor ran against the first version of this
# classifier on PR #226. They are kept verbatim so the next rewrite has to
# clear the same bar.
@pytest.mark.parametrize('text', [
    'First Day at Sacred Heart',
    'first day of school (PS 198)',
    'Breck School: First Day of School 2026-27',
    'Submit overdue health enrollment to Breck School',
    'Picture retake day',
    'Upload medication form to Magnus Health',
    'Parent-teacher conferences',
    'Kindergarten orientation',
    # Cursor's "too thin" probes: the rows the 2026-08-28 review actually
    # cared about, none of which the first version matched.
    'Delayed opening Tuesday',
    'Snack duty Friday',
    'Room parent volunteer signup',
    'Spirit week pajama day',
    'Theme Day: Pajama Day',
    'PTO meeting Thursday',
    'Kindergarten picnic',
    'Welcome picnic at PS 198',
    'After-school pickup change',
    # Cursor's commerce-veto probes: a real school row that happens to
    # carry a shopping word, including an unsubscribe footer.
    'First day of school - buy lunch on MySchoolBucks',
    'School picture day: order now',
    'Friday bake sale at dismissal',
    'Class list (unsubscribe below)',
    # ...and the activity veto must never reach the STRONG tier: a school's
    # own picture day survives however much soccer is in the same email.
    'Picture day - soccer team photos too',
    'Early dismissal before the swim meet',
])
def test_real_school_rows_are_protected(text):
    assert shadow_bench.looks_school_critical(text) is True


@pytest.mark.parametrize('text', [
    'Back to school sale, 40% off',
    'Shop now: back to school deals',
    'Yankee Trails charter quote #39088',
    'Fwd: There is Still Time to Join Us This Summer',
    '',
    # Cursor's "too wide" probes: camp and travel-sports admin. If shipped
    # hides these -- and it should -- counting them as school losses makes
    # shipped look worse than it is.
    'Soccer conference championship',
    'Camp orientation Saturday',
    'GYFL registration due',
    'Camp tuition reminder',
    'Enroll in fall soccer',
    'Leadership conference for parents',
    'Yoga studio half day workshop',
    'Carpool for travel baseball',
    # Bugbot round 3: bare `class` and `academy` as anchors reopened the
    # too-wide hole the rewrite was meant to close.
    'Swim class registration',
    'Soccer academy tuition',
    'Sign up for dance class',
    'Gymnastics studio enrollment',
    'Cheer squad registration',
])
def test_bulk_mail_is_not_a_school_row(text):
    """An instrument that lies in our favour is worse than no instrument:
    counting a sale flyer as a lost school row would make the shipped
    policy look worse than it is."""
    assert shadow_bench.looks_school_critical(text) is False


# --- the policies -----------------------------------------------------------

def _parsed():
    return {
        'events': [
            {'title': 'First Day of School', 'child': 'Jack',
             'date': '2026-09-08', 'description': ''},
            {'title': 'Back to school sale 40% off', 'child': '',
             'date': '', 'description': ''},
            {'title': 'Soccer practice', 'child': 'Lucie',
             'date': '2026-09-09', 'description': ''},
        ],
        'action_items': [
            {'title': 'Submit health form', 'child': 'Jack',
             'deadline': '2026-09-01', 'description': ''},
        ],
    }


def _flags():
    return [
        {'title': 'First Day of School', 'cls': 'stale', 'action': 'hide',
         'kind': 'event', 'idx': 0, 'reason': 'looks old'},
        {'title': 'Back to school sale 40% off', 'cls': 'marketing',
         'action': 'hide', 'kind': 'event', 'idx': 1, 'reason': 'bulk mail'},
        {'title': 'Soccer practice', 'cls': 'duplicate', 'action': 'fold',
         'kind': 'event', 'idx': 2, 'reason': 'twin'},
    ]


def test_raw_lets_nothing_act():
    assert shadow_bench.select_flags(_flags(), 'raw', _parsed()) == []


def test_shipped_lets_everything_act():
    assert len(shadow_bench.select_flags(_flags(), 'shipped', _parsed())) == 3


def test_junk_only_drops_the_judgment_calls():
    picked = shadow_bench.select_flags(_flags(), 'junk_only', _parsed())
    classes = {f['cls'] for f in picked}
    assert classes == {'marketing', 'duplicate'}
    assert 'stale' not in classes, (
        '"this looks old" is a judgment, not a shape test')


def test_keep_school_refuses_to_drop_the_first_day():
    picked = shadow_bench.select_flags(_flags(), 'keep_school', _parsed())
    titles = {f['title'] for f in picked}
    assert 'First Day of School' not in titles
    assert 'Back to school sale 40% off' in titles, (
        'the school guard must not become a blanket amnesty for bulk mail')


def test_keep_school_matches_by_row_not_just_title():
    """A finding with a vague title still points at a real school row."""
    parsed = _parsed()
    flags = [{'title': 'item 1', 'cls': 'stale', 'action': 'hide',
              'kind': 'event', 'idx': 0}]
    assert shadow_bench.select_flags(flags, 'keep_school', parsed) == []


def test_unknown_variant_is_an_error_not_a_silent_pass():
    with pytest.raises(ValueError):
        shadow_bench.select_flags(_flags(), 'made_up', _parsed())


# --- rendering + scoring ----------------------------------------------------

def test_variants_never_mutate_the_shared_letter():
    """Every variant must start from the same bytes, or the comparison is
    measuring the writer's wobble instead of the policy."""
    parsed = _parsed()
    before = copy.deepcopy(parsed)
    for v in shadow_bench.VARIANTS:
        shadow_bench.render_variant(parsed, _flags(), v)
    assert parsed == before


def test_scores_name_the_school_row_each_policy_would_lose():
    parsed = _parsed()
    flags = _flags()
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    scores = shadow_bench.score_variants(rendered, flags)

    assert scores['raw']['rows'] == 4
    assert scores['raw']['school_lost'] == 0
    assert scores['shipped']['school_lost'] == 1
    assert scores['shipped']['school_lost_rows'][0]['title'] \
        == 'First Day of School'
    assert scores['junk_only']['school_lost'] == 0
    assert scores['keep_school']['school_lost'] == 0


def test_recommendation_prefers_a_policy_that_loses_no_school_row():
    parsed = _parsed()
    flags = _flags()
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    result = {'status': 'ok', 'email': 'alixgrosbard@gmail.com',
              'scores': shadow_bench.score_variants(rendered, flags)}
    rec = shadow_bench.recommend([result])
    assert rec['winner'] in ('junk_only', 'keep_school')
    assert rec['totals'][rec['winner']]['school_lost'] == 0


def test_recommendation_says_so_when_every_policy_loses_a_school_row():
    scores = {v: {'rows': 1, 'removed': 1, 'school_lost': 1,
                  'junk_kept': 0, 'school_lost_rows': [
                      {'kind': 'event', 'idx': 0, 'title': 'First Day',
                       'child': 'Jack', 'date': '', 'description': ''}]}
              for v in shadow_bench.VARIANTS}
    rec = shadow_bench.recommend([{'status': 'ok', 'email': 'x@y.com',
                                   'scores': scores}])
    assert rec.get('all_unsafe') is True
    assert 'built to protect' in rec['why']


def test_recommendation_with_nothing_to_compare():
    rec = shadow_bench.recommend([{'status': 'failed', 'email': 'x@y.com'}])
    assert rec['winner'] is None


def test_report_is_plain_english_with_no_flag_names():
    parsed = _parsed()
    flags = _flags()
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    result = {'status': 'ok', 'email': 'alixgrosbard@gmail.com',
              'emails_read': 61, 'findings': 3,
              'finding_classes': {'stale': 1, 'marketing': 1, 'duplicate': 1},
              'scores': shadow_bench.score_variants(rendered, flags)}
    rec = shadow_bench.recommend([result])
    body = shadow_bench._plain_report([result], rec, 'run-1')
    assert 'Nothing was sent.' in body
    assert 'First Day of School' in body
    for shouty in ('SHADOW_BENCH_ENABLED', 'CHECK_RUBRIC_ENABLED',
                   'oneshot_digest', '.py'):
        assert shouty not in body, f'{shouty} is not something Alix says'


# --- the night claim (Bugbot, PR #226) --------------------------------------

@pytest.fixture
def bench_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow_bench, 'BENCH_DIR', str(tmp_path))
    return tmp_path


def test_only_one_ticker_can_claim_a_slot(bench_dir):
    """The watchdog ticks from two places -- the cron every 10 minutes and
    the in-process scheduler every 5. A read-then-write lets both start and
    the one worker does two full Gmail-plus-model passes."""
    first = shadow_bench.claim_attempt('2026-08-29')
    second = shadow_bench.claim_attempt('2026-08-29')
    third = shadow_bench.claim_attempt('2026-08-29')
    assert first == 1
    assert second == 2, 'a failed first attempt must leave a second try'
    assert third is None, 'and not an unbounded number of them'


def test_a_failed_night_can_try_again(bench_dir, monkeypatch):
    """Stamping before the run and never clearing it means a timeout, a
    worker kill or an exception all read as 'ran': no artifact, no email,
    and no second attempt until tomorrow."""
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))
    calls = []

    def _fake_spawn(db, **kw):
        calls.append(kw)
        if kw.get('holds_lock'):
            shadow_bench.release_run_lock()

    monkeypatch.setattr(shadow_bench, 'spawn_bench', _fake_spawn)

    assert shadow_bench.daily_tick(db=None).startswith('started (attempt 1)')
    # Nothing marked done -- the run failed or was killed.
    assert shadow_bench.daily_tick(db=None).startswith('started (attempt 2)')
    assert shadow_bench.daily_tick(db=None) == 'no attempt left tonight'
    assert len(calls) == 2


def test_a_completed_night_is_not_repeated(bench_dir, monkeypatch):
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))
    monkeypatch.setattr(
        shadow_bench, 'spawn_bench',
        lambda db, **kw: shadow_bench.release_run_lock())

    assert shadow_bench.daily_tick(db=None).startswith('started')
    shadow_bench.mark_done()
    assert shadow_bench.daily_tick(db=None) == 'already ran today'


def test_claim_fails_closed_when_the_disk_is_unreadable(monkeypatch):
    """A lab that cannot claim cannot promise it is not running twice."""
    monkeypatch.setattr(shadow_bench, '_bench_dir',
                        lambda: (_ for _ in ()).throw(OSError('no disk')))
    assert shadow_bench.claim_attempt('2026-08-29') is None


def test_the_tick_never_runs_the_bench_inline(bench_dir, monkeypatch):
    """cron_watchdog times out at 60s and a bench night is minutes of Gmail
    and model calls on the one gunicorn worker. Holding that thread, or
    having it killed mid-run, is the 2026-08-26 outage."""
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))

    def _boom(*a, **k):
        raise AssertionError('run_bench must never be called on the '
                             'watchdog thread')

    monkeypatch.setattr(shadow_bench, 'run_bench', _boom)
    started = {}

    def _fake_spawn(db, **kw):
        started.update(kw)
        shadow_bench.release_run_lock()

    monkeypatch.setattr(shadow_bench, 'spawn_bench', _fake_spawn)
    shadow_bench.daily_tick(db=None)
    assert started, 'the tick must hand the work to spawn_bench'


def test_spawn_marks_done_only_after_a_run_completes(bench_dir, monkeypatch):
    ran = []
    monkeypatch.setattr(shadow_bench, 'run_bench',
                        lambda db, **kw: ran.append(1))
    shadow_bench.spawn_bench(db=None, today='2026-08-29', attempt=1)
    for _ in range(200):
        if shadow_bench.already_ran_today('2026-08-29'):
            break
        time.sleep(0.01)
    assert ran == [1]
    assert shadow_bench.already_ran_today('2026-08-29')


def test_spawn_does_not_mark_done_when_the_run_raises(bench_dir, monkeypatch):
    def _boom(db, **kw):
        raise RuntimeError('gmail died')

    monkeypatch.setattr(shadow_bench, 'run_bench', _boom)
    shadow_bench.spawn_bench(db=None, today='2026-08-29', attempt=1)
    time.sleep(0.3)
    assert not shadow_bench.already_ran_today('2026-08-29'), (
        'a crashed run must not count as tonight being finished')


# --- one run at a time (Bugbot round 2, PR #226) ----------------------------

def test_a_second_tick_cannot_start_while_a_run_is_in_flight(
        bench_dir, monkeypatch):
    """The attempt counter bounds how many times a night may be ATTEMPTED.
    It says nothing about how many may be RUNNING. Without a separate lock
    the 5-minute tick claims attempt 2 while attempt 1 is still fetching
    Gmail, and the one worker runs two benches at once."""
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))
    # spawn_bench that does NOT release: the run is still going.
    monkeypatch.setattr(shadow_bench, 'spawn_bench', lambda db, **kw: None)

    assert shadow_bench.daily_tick(db=None).startswith('started (attempt 1)')
    assert shadow_bench.daily_tick(db=None) == 'a run is already in flight'
    assert shadow_bench.daily_tick(db=None) == 'a run is already in flight'


def test_a_refused_tick_does_not_burn_a_nights_try(bench_dir, monkeypatch):
    """A slot is impossible to hand back cleanly, so it must not be taken
    before we know a run can actually start."""
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'quiet'))
    monkeypatch.setattr(shadow_bench, 'spawn_bench', lambda db, **kw: None)

    shadow_bench.daily_tick(db=None)          # attempt 1, still running
    for _ in range(5):
        shadow_bench.daily_tick(db=None)      # all refused
    shadow_bench.release_run_lock()           # the run finally ends, failed
    assert shadow_bench.daily_tick(db=None).startswith('started (attempt 2)')


def test_only_one_of_two_racing_lock_takers_wins(bench_dir):
    assert shadow_bench.acquire_run_lock() is True
    assert shadow_bench.acquire_run_lock() is False
    shadow_bench.release_run_lock()
    assert shadow_bench.acquire_run_lock() is True


def test_a_stale_lock_is_taken_over(bench_dir, monkeypatch):
    """Otherwise one restart mid-bench silences the lab permanently."""
    assert shadow_bench.acquire_run_lock() is True
    old = time.time() - (shadow_bench.RUN_LOCK_STALE_SECONDS + 60)
    os.utime(shadow_bench._lock_path(), (old, old))
    assert shadow_bench.acquire_run_lock() is True, (
        'a lock left by a killed worker must not block the lab forever')


def test_a_fresh_lock_is_never_taken_over(bench_dir):
    assert shadow_bench.acquire_run_lock() is True
    assert shadow_bench.acquire_run_lock() is False


def test_the_run_thread_releases_the_lock_even_when_it_crashes(
        bench_dir, monkeypatch):
    def _boom(db, **kw):
        raise RuntimeError('gmail died')

    monkeypatch.setattr(shadow_bench, 'run_bench', _boom)
    assert shadow_bench.acquire_run_lock() is True
    shadow_bench.spawn_bench(db=None, today='2026-08-29', attempt=1,
                             holds_lock=True)
    for _ in range(200):
        if not os.path.exists(shadow_bench._lock_path()):
            break
        time.sleep(0.01)
    assert not os.path.exists(shadow_bench._lock_path()), (
        'a crashed run must not leave the lab locked until the lock goes '
        'stale 45 minutes later')


def test_the_report_email_actually_calls_a_function_that_exists():
    """It was calling email_service.sendgrid_send, which this module does
    not define. The helper is fail-open, so the report would have vanished
    into the except and the run would have looked healthy in the logs."""
    import email_service
    assert hasattr(email_service, 'send_email')


# --- what "lost" and "junk" actually mean (Cursor, PR #226) -----------------

def test_an_undated_school_row_counts_as_lost():
    """keep_school withheld only hide and fold, so undate still stripped the
    day. A first day that keeps its place and loses its date has not
    survived in any sense a parent would recognise -- that is exactly how a
    dated school morning becomes Ongoing."""
    parsed = {
        'events': [{'title': 'First Day of School', 'child': 'Jack',
                    'date': '2026-09-08', 'description': ''}],
        'action_items': [],
    }
    flags = [{'title': 'First Day of School', 'cls': 'date_suspect',
              'action': 'undate', 'kind': 'event', 'idx': 0}]
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    scores = shadow_bench.score_variants(rendered, flags)
    assert scores['shipped']['school_lost'] == 1
    assert scores['shipped']['school_undated_rows'][0]['title'] \
        == 'First Day of School'
    assert scores['keep_school']['school_lost'] == 0, (
        'keep_school must refuse an undate on a school row, not only a hide')


def test_junk_kept_counts_every_class_the_checker_would_remove():
    """JUNK_CLASSES is what junk_only may ACT on. It was never the whole of
    what the checker calls junk -- adult, civic, parent_admin and stale are
    the flights, the adult volunteer asks and the leftover camp dump. Scored
    against the narrow set, junk_only could win a night that still showed a
    parent garbage."""
    parsed = {
        'events': [{'title': 'Delta flight to Dublin', 'child': '',
                    'date': '2026-09-02', 'description': ''}],
        'action_items': [],
    }
    flags = [{'title': 'Delta flight to Dublin', 'cls': 'parent_admin',
              'action': 'hide', 'kind': 'event', 'idx': 0}]
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    scores = shadow_bench.score_variants(rendered, flags)
    assert scores['junk_only']['junk_kept'] == 1
    assert scores['junk_only']['junk_kept_classes'] == ['parent_admin']
    assert scores['shipped']['junk_kept'] == 0


def test_junk_is_counted_by_row_not_by_title():
    """A paraphrase misses and two rows sharing a title are
    indistinguishable, which is the same trap the check rubric already
    learned about hides."""
    parsed = {
        'events': [
            {'title': 'Newsletter', 'child': '', 'date': '', 'description': 'a'},
            {'title': 'Newsletter', 'child': '', 'date': '', 'description': 'b'},
        ],
        'action_items': [],
    }
    flags = [{'title': 'Newsletter', 'cls': 'marketing', 'action': 'hide',
              'kind': 'event', 'idx': 1}]
    removals = shadow_bench._acting_removals(flags)
    assert removals == {('event', 1): 'marketing'}


def test_the_report_says_what_the_number_is_not():
    """The named rows are the ones that matched wording, not the ones a
    parent would miss. The report has to say so or the recommendation reads
    as a letter grade."""
    result = {'status': 'ok', 'email': 'a@b.com', 'emails_read': 10,
              'findings': 0, 'finding_classes': {},
              'scores': {v: {'rows': 1, 'removed': 0, 'school_lost': 0,
                             'junk_kept': 0, 'school_lost_rows': [],
                             'school_undated_rows': []}
                         for v in shadow_bench.VARIANTS}}
    rec = shadow_bench.recommend([result])
    body = shadow_bench._plain_report([result], rec, 'r1')
    assert 'matched by wording' in body
    assert 'check them against the letters' in body
