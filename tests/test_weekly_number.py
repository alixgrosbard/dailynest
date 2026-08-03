"""Offline tests for THE WEEKLY NUMBER (weekly_number.py).

Everything runs through the injectable seams — no Gmail, no Anthropic, no
Resend, no real inbox. All fixtures are SYNTHETIC: no real subject lines and no
real email addresses beyond the consented constants the module itself declares.

The anchor case (test_pooled_matches_the_first_real_run) reproduces the four
hand runs of 2026-08-03: 19 pooled ideal items, 10 hits, WRONG_KID 12,
EXTRA_ITEM 11, WRONG_DATE 0, MISSED_EVENT 1, MISSED_TASK 0.
"""

import os

import pytest

import weekly_number as wn


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

class FakeDB:
    """Just enough Database for the driver: email lookup + the three snapshot
    methods."""

    def __init__(self, users=None):
        self.users = users if users is not None else {
            e: {'id': f'uid-{i}', 'email': e, 'is_active': 1}
            for i, e in enumerate(sorted(wn.CONSENTED_ACCOUNTS))
        }
        self.rows = {}
        self._next = 1
        self.previous = None

    def get_user_by_email(self, email):
        return self.users.get(email)

    def save_weekly_number_snapshot(self, **fields):
        rid = self._next
        self._next += 1
        self.rows[rid] = dict(fields)
        return rid

    def finish_weekly_number_snapshot(self, snapshot_id, **fields):
        self.rows.setdefault(snapshot_id, {}).update(fields)
        return True

    def get_previous_weekly_number_snapshot(self, window_label, before):
        return self.previous


def account_row(email='a@example.com', status='ok', should_have=0,
                window_hits=0, window_trayed=0, item_hits=0, surfaced=0,
                by_class=None, **extra):
    row = {
        'email': email,
        'status': status,
        'should_have_ideal_items': should_have,
        'window_hits': window_hits,
        'window_trayed': window_trayed,
        'item_hits': item_hits,
        'surfaced_items': surfaced,
        'by_class': by_class or {},
        'counts': {'in_window': 0, 'considered': 0, 'captured': 0,
                   'dropped': 0, 'graded_emails': 0},
        'capture_audit': {'dropped_total': 0, 'sampled': 0,
                          'sampled_with_real_items': 0,
                          'estimated_dropped_emails_with_items': 0},
        'graded_bodies_truncated': 0,
        'wrong_date_emails': [],
        'unplaceable_items': 0,
        'safety': {'state_untouched': True, 'state_diff': {}},
    }
    row.update(extra)
    return row


def sim_result(should_have=4, window_hits=2, window_trayed=0, item_hits=2,
               surfaced=5, by_class=None, grading_status='ok',
               hit_rate=None, hit_rate_v2=None, wrong_date_emails=None,
               graded_emails=None, truncated=False):
    if hit_rate_v2 is None:
        hit_rate_v2 = round(window_hits / should_have, 4) if should_have else None
    summary = {
        'hit_rate_v2': hit_rate_v2,
        'precision': (round(item_hits / surfaced, 4) if surfaced else None),
        'item_hits': item_hits,
        'should_have_ideal_items': should_have,
        'window_hits': window_hits,
        'window_trayed': window_trayed,
        'surfaced_items': surfaced,
        'tray_rate': (round(window_trayed / should_have, 4)
                      if should_have else None),
        'tray_rate_exceeded': False,
        'by_class': by_class or {},
        'wrong_date_emails': wrong_date_emails or [],
        'unplaceable_items': 0,
        'grading_status': grading_status,
        'graded_bodies_truncated': 0,
        'capture_audit': {'ran': True, 'dropped_total': 100, 'sampled': 40,
                          'sampled_with_real_items': 4,
                          'estimated_dropped_emails_with_items': 10},
        # The DEPRECATED metric. It must never reach the report.
        'hit_rate': hit_rate,
    }
    return {
        'user_id': 'uid-x',
        'grading_status': grading_status,
        'window_truncated': truncated,
        'window_selection': 'oldest_first',
        'grader_model_used': 'claude-opus-4-7',
        'grader_fallback_used': False,
        'counts': {'in_window': 200, 'considered': 200, 'captured': 30,
                   'dropped': 170, 'graded_emails': 30},
        'summary': summary,
        'graded_emails': graded_emails or [],
        'safety': {'state_untouched': True, 'state_diff': {}},
    }


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ('WEEKLY_NUMBER_ENABLED', 'WEEKLY_NUMBER_SEND_ENABLED',
              'WEEKLY_NUMBER_ACCOUNTS', 'WEEKLY_NUMBER_MAX_EMAILS',
              'WEEKLY_NUMBER_RUNS', 'WEEKLY_NUMBER_BUDGET_MIN'):
        monkeypatch.delenv(k, raising=False)


# ---------------------------------------------------------------------------
# Pooled math (micro-average) — the anchor case
# ---------------------------------------------------------------------------

def test_pooled_matches_the_first_real_run():
    """The four hand runs of 2026-08-03: 19 ideal items pooled, 10 hits,
    WRONG_KID 12, EXTRA_ITEM 11, WRONG_DATE 0, MISSED_EVENT 1, MISSED_TASK 0.
    Recall 10/19 = 53%, precision 10/33 = 30%."""
    rows = [
        account_row('founder@example.com', should_have=5, window_hits=3,
                    item_hits=3, surfaced=9,
                    by_class={'WRONG_KID': 4, 'EXTRA_ITEM': 2,
                              'MISSED_EVENT': 0}),
        account_row('founder2@example.com', should_have=1, window_hits=1,
                    item_hits=1, surfaced=2, by_class={'EXTRA_ITEM': 1}),
        account_row('b@example.com', should_have=10, window_hits=6,
                    item_hits=6, surfaced=13,
                    by_class={'WRONG_KID': 6, 'EXTRA_ITEM': 1,
                              'MISSED_EVENT': 1}),
        account_row('c@example.com', should_have=3, window_hits=0,
                    item_hits=0, surfaced=9,
                    by_class={'WRONG_KID': 2, 'EXTRA_ITEM': 7}),
    ]
    p = wn.pool(rows)
    assert p['should_have_ideal_items'] == 19
    assert p['window_hits'] == 10
    assert p['item_hits'] == 10
    assert p['surfaced_items'] == 33
    assert round(p['recall'] * 100) == 53
    assert round(p['precision'] * 100) == 30
    assert p['by_class']['WRONG_KID'] == 12
    assert p['by_class']['EXTRA_ITEM'] == 11
    assert p['by_class'].get('WRONG_DATE', 0) == 0
    assert p['by_class']['MISSED_EVENT'] == 1
    assert p['by_class'].get('MISSED_TASK', 0) == 0
    # 19 < 20 — today's real number is NOT QUOTABLE, correctly.
    assert p['quotable'] is False


def test_pooling_is_micro_not_macro():
    """A 1-item account must not swing the headline as hard as a 15-item one.
    Macro average of (100%, 20%) is 60%; the micro-average is 4/16 = 25%."""
    rows = [
        account_row('tiny@example.com', should_have=1, window_hits=1,
                    item_hits=1, surfaced=1),
        account_row('big@example.com', should_have=15, window_hits=3,
                    item_hits=3, surfaced=10),
    ]
    p = wn.pool(rows)
    assert p['should_have_ideal_items'] == 16
    assert p['recall'] == 0.25


def test_trayed_items_earn_half_credit():
    rows = [account_row('a@example.com', should_have=4, window_hits=1,
                        window_trayed=2, item_hits=1, surfaced=2)]
    p = wn.pool(rows)
    assert p['recall_numerator'] == 2.0     # 1 hit + 0.5*2 trayed
    assert p['recall'] == 0.5
    assert p['tray_rate'] == 0.5
    assert p['tray_rate_exceeded'] is True   # ceiling is 0.15


def test_zero_ideal_account_is_inert_for_recall_but_charges_precision():
    """CORRECTED claim: a 0-ideal-item account is inert for RECALL only. It
    still charges pooled PRECISION through EXTRA_ITEM — which is why
    'insufficient_volume' is in POOLED_STATUSES. Pinned end to end: the driver
    is what assigns that status, so excluding it would silently hide the worst
    precision case there is (nine items surfaced against zero owed)."""
    base = [account_row('a@example.com', should_have=10, window_hits=5,
                        item_hits=5, surfaced=5)]
    with_zero = base + [account_row('z@example.com',
                                    status='insufficient_volume',
                                    should_have=0,
                                    window_hits=0, item_hits=0, surfaced=4,
                                    by_class={'EXTRA_ITEM': 4})]
    p0 = wn.pool(base)
    p1 = wn.pool(with_zero)
    assert p1['recall'] == p0['recall'] == 0.5        # recall untouched
    assert p0['precision'] == 1.0
    assert p1['precision'] == round(5 / 9, 4)          # precision charged
    assert p1['surfaced_items'] == 9


def test_grading_failed_account_excluded_from_pool():
    """sim_september blanks the rate metrics on a failed grade but leaves
    window_hits / should_have_ideal_items populated, so an unmeasured run would
    otherwise silently pollute the pooled COUNTS."""
    rows = [
        account_row('good@example.com', should_have=10, window_hits=5,
                    item_hits=5, surfaced=10),
        account_row('bad@example.com', status='degraded', should_have=50,
                    window_hits=50, item_hits=50, surfaced=50,
                    by_class={'OK': 50}),
    ]
    p = wn.pool(rows)
    assert p['should_have_ideal_items'] == 10
    assert p['window_hits'] == 5
    assert p['surfaced_items'] == 10
    assert p['accounts_pooled'] == 1


# ---------------------------------------------------------------------------
# Account resolution: consent, refusal, skips
# ---------------------------------------------------------------------------

def test_non_consented_address_is_refused_not_included():
    db = FakeDB()
    consented = sorted(wn.CONSENTED_ACCOUNTS)[0]
    accounts, refused, skipped = wn.resolve_accounts(
        f'{consented}, stranger@example.com', db=db)
    assert accounts == [consented]
    assert [r['email'] for r in refused] == ['stranger@example.com']
    assert 'CONSENTED' in refused[0]['reason']


def test_env_can_only_narrow_never_widen():
    db = FakeDB()
    accounts, refused, _ = wn.resolve_accounts('stranger@example.com', db=db)
    assert accounts == []
    assert refused


def test_empty_env_uses_the_whole_consented_set():
    db = FakeDB()
    accounts, refused, skipped = wn.resolve_accounts('', db=db)
    assert accounts == sorted(wn.CONSENTED_ACCOUNTS)
    assert refused == [] and skipped == []


def test_missing_account_is_skipped_not_failed():
    db = FakeDB(users={})
    accounts, _refused, skipped = wn.resolve_accounts('', db=db)
    assert accounts == []
    assert {s['status'] for s in skipped} == {'skipped_no_account'}


def test_inactive_account_is_skipped_not_failed():
    email = sorted(wn.CONSENTED_ACCOUNTS)[0]
    db = FakeDB(users={email: {'id': 'u1', 'email': email, 'is_active': 0}})
    accounts, _refused, skipped = wn.resolve_accounts(email, db=db)
    assert accounts == []
    assert skipped[0]['status'] == 'skipped_inactive'


# ---------------------------------------------------------------------------
# run_account: shadow-dir cleanup + failure isolation
# ---------------------------------------------------------------------------

def test_shadow_dir_removed_even_when_sim_raises():
    seen = {}

    def boom(**kwargs):
        seen['dir'] = kwargs['shadow_dir']
        assert os.path.isdir(seen['dir'])
        raise RuntimeError('grader exploded')

    email = sorted(wn.CONSENTED_ACCOUNTS)[0]
    row = wn.run_account(email, '2026-07-13', '2026-08-03',
                         run_sim=boom, db=FakeDB())
    assert row['status'] == 'failed'
    assert 'RuntimeError' in row['error']
    assert not os.path.exists(seen['dir'])


def test_shadow_dir_removed_on_success():
    seen = {}

    def ok(**kwargs):
        seen['dir'] = kwargs['shadow_dir']
        return sim_result()

    email = sorted(wn.CONSENTED_ACCOUNTS)[0]
    row = wn.run_account(email, '2026-07-13', '2026-08-03',
                         run_sim=ok, db=FakeDB())
    assert row['status'] == 'ok'
    assert not os.path.exists(seen['dir'])


def test_zero_volume_account_is_insufficient_volume():
    row = wn.run_account(
        sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13', '2026-08-03',
        run_sim=lambda **k: sim_result(should_have=0, window_hits=0,
                                       item_hits=0, surfaced=3,
                                       by_class={'EXTRA_ITEM': 3}),
        db=FakeDB())
    assert row['status'] == 'insufficient_volume'
    assert row['surfaced_items'] == 3


# ---------------------------------------------------------------------------
# The full run + the report
# ---------------------------------------------------------------------------

def _run(monkeypatch, rows, db=None, send=None, previous=None):
    # Seed exactly as many consented users as there are prepared rows, so the
    # driver calls the fake account runner exactly len(rows) times.
    if db is None:
        emails = sorted(wn.CONSENTED_ACCOUNTS)[:len(rows)]
        db = FakeDB(users={e: {'id': f'uid-{i}', 'email': e, 'is_active': 1}
                           for i, e in enumerate(emails)})
    db.previous = previous
    it = iter(rows)

    def fake_account(email, start, end, **kwargs):
        row = next(it)
        row.setdefault('email', email)
        return row

    return wn.run_weekly_number(
        db=db, run_account_fn=fake_account, send=send,
        token_usage_fn=lambda a, b, db=None: {
            'calls': 26, 'tokens_in': 722748, 'tokens_out': 20132,
            'cost_cents': 1235, 'models': ['claude-opus-4-7'], 'error': None},
    ), db


def test_a_raising_account_does_not_sink_the_report(monkeypatch):
    rows = [
        account_row(should_have=10, window_hits=5, item_hits=5, surfaced=10),
        {'email': 'x@example.com', 'status': 'failed',
         'error': 'ValueError: no OAuth credentials'},
        account_row(should_have=10, window_hits=5, item_hits=5, surfaced=10),
    ]
    report, _db = _run(monkeypatch, rows, send=False)
    assert report['pooled']['should_have_ideal_items'] == 20
    assert report['counts_by_status']['failed'] == 1
    _subj, html, text = wn.build_report_email(report, None)
    assert 'no OAuth credentials' in text
    assert 'failed' in text


def test_wrong_date_puts_incident_first_in_the_subject(monkeypatch):
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10, by_class={'WRONG_DATE': 2},
                        wrong_date_emails=[{'subject': 'Synthetic subject A'},
                                           {'subject': 'Synthetic subject B'}])
            for _ in range(len(wn.CONSENTED_ACCOUNTS))]
    report, _db = _run(monkeypatch, rows, send=False)
    subject = report['subject']
    assert subject.startswith('INCIDENT')
    assert 'WRONG_DATE 6' in subject
    _s, html, text = wn.build_report_email(report, None)
    assert 'same-day incident per the convergence plan' in text
    assert 'Synthetic subject A' in text


def test_all_accounts_failed_grading_reads_run_unmeasured(monkeypatch):
    rows = [account_row(status='degraded', should_have=5, window_hits=5,
                        item_hits=5, surfaced=5)
            for _ in range(len(wn.CONSENTED_ACCOUNTS))]
    report, _db = _run(monkeypatch, rows, send=False)
    assert report['unmeasured'] is True
    assert report['subject'].startswith('RUN UNMEASURED')
    _s, html, text = wn.build_report_email(report, None)
    assert 'RUN UNMEASURED' in text
    assert 'recall 0%' not in text
    assert 'recall —' not in text


def test_under_the_bar_prints_not_quotable_and_stores_quotable_zero(monkeypatch):
    # 19 pooled ideal items — today's real number.
    rows = [account_row(should_have=9, window_hits=5, item_hits=5, surfaced=12),
            account_row(should_have=10, window_hits=5, item_hits=5, surfaced=13),
            account_row(status='failed', error='boom')]
    report, db = _run(monkeypatch, rows, send=False)
    assert report['pooled']['should_have_ideal_items'] == 19
    assert report['pooled']['quotable'] is False
    _s, _html, text = wn.build_report_email(report, None)
    assert 'NOT QUOTABLE' in text
    assert 'n=19 < 20' in text
    stored = db.rows[report['snapshot_id']]
    assert stored['quotable'] == 0
    assert stored['run_status'] == 'complete'


def test_not_quotable_marks_the_subject_line_not_just_the_body(monkeypatch):
    """The subject is the thing that gets forwarded/quoted without anyone
    opening the email. A bare 'recall 53% (10/19 items)' subject reads like a
    real number even though the body says NOT QUOTABLE right below the
    headline — the fix must be in the subject text itself, not only the body.
    """
    rows = [account_row(should_have=9, window_hits=5, item_hits=5, surfaced=12),
            account_row(should_have=10, window_hits=5, item_hits=5, surfaced=13),
            account_row(status='failed', error='boom')]
    report, _db = _run(monkeypatch, rows, send=False)
    assert report['pooled']['should_have_ideal_items'] == 19
    assert report['pooled']['quotable'] is False
    subject = report['subject']
    assert 'NOT QUOTABLE' in subject
    assert 'n=19' in subject
    assert 'Weekly number' in subject   # the real content still follows it
    # And the reverse: a quotable run's subject carries no such marker.
    quotable_rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                                 surfaced=30)]
    quotable_report, _db2 = _run(monkeypatch, quotable_rows, send=False)
    assert quotable_report['pooled']['quotable'] is True
    assert 'NOT QUOTABLE' not in quotable_report['subject']


def test_at_the_bar_is_quotable(monkeypatch):
    rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                        surfaced=30)]
    report, _db = _run(monkeypatch, rows, send=False)
    assert report['pooled']['quotable'] is True
    _s, _html, text = wn.build_report_email(report, None)
    assert 'NOT QUOTABLE' not in text


def test_shadow_mode_persists_a_snapshot_and_sends_nothing(monkeypatch):
    sent = []
    db = FakeDB()
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10)]
    report = wn.run_weekly_number(
        db=db, run_account_fn=lambda e, s, en, **k: rows[0], send=False,
        send_email_fn=lambda **kw: sent.append(kw),
        token_usage_fn=lambda a, b, db=None: {'calls': 0, 'tokens_in': 0,
                                              'tokens_out': 0,
                                              'cost_cents': 0, 'models': [],
                                              'error': None})
    assert sent == []
    assert report['sent'] is False
    assert report['shadow'] is True
    assert db.rows[report['snapshot_id']]['run_status'] == 'complete'
    assert db.rows[report['snapshot_id']]['shadow'] == 1
    _s, _h, text = wn.build_report_email(report, None)
    assert 'SHADOW MODE' in text


def test_send_mode_sends_exactly_one_email(monkeypatch):
    sent = []
    db = FakeDB()
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10)]
    report = wn.run_weekly_number(
        db=db, run_account_fn=lambda e, s, en, **k: rows[0], send=True,
        send_email_fn=lambda **kw: sent.append(kw),
        token_usage_fn=lambda a, b, db=None: {'calls': 0, 'tokens_in': 0,
                                              'tokens_out': 0,
                                              'cost_cents': 0, 'models': [],
                                              'error': None})
    assert len(sent) == 1
    assert sent[0]['subject'] == report['subject']
    assert '<table' in sent[0]['html_body']   # not HTML-escaped markup
    assert '&lt;table' not in sent[0]['html_body']
    assert report['sent'] is True


def test_snapshot_row_is_inserted_before_the_run(monkeypatch):
    """A mid-run restart must still leave a 'running' row."""
    db = FakeDB()
    seen = {}

    def acct(email, start, end, **kwargs):
        seen['status_during_run'] = list(db.rows.values())[0]['run_status']
        return account_row(should_have=4, window_hits=2, item_hits=2,
                           surfaced=4)

    wn.run_weekly_number(db=db, run_account_fn=acct, send=False,
                         token_usage_fn=lambda a, b, db=None: {
                             'calls': 0, 'tokens_in': 0, 'tokens_out': 0,
                             'cost_cents': 0, 'models': [], 'error': None})
    assert seen['status_during_run'] == 'running'


# ---------------------------------------------------------------------------
# The deprecated metric must never reach the report
# ---------------------------------------------------------------------------

def test_deprecated_hit_rate_never_reaches_the_report():
    """Pinned BY VALUE, not by substring: 'hit_rate_v2' contains 'hit_rate', so
    a substring assert on the key name is unimplementable. hit_rate=0.99,
    hit_rate_v2=0.10 — the report must show 10 and never 99."""
    row = wn.run_account(
        sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13', '2026-08-03',
        run_sim=lambda **k: sim_result(should_have=10, window_hits=1,
                                       item_hits=1, surfaced=10,
                                       hit_rate=0.99, hit_rate_v2=0.10),
        db=FakeDB())
    assert row['recall'] == 0.10
    report = {
        'week_of': '2026-08-03',
        'window': {'label': 'live_21d', 'start': '2026-07-13',
                   'end_exclusive': '2026-08-03'},
        'accounts': [row], 'accounts_requested': [row['email']],
        'refused': [], 'pooled': wn.pool([row]),
        'counts_by_status': {'ok': 1}, 'max_emails': 400,
        'runs_per_account': 1, 'shadow': True, 'unmeasured': False,
        'grader_usage': {'calls': 0, 'tokens_in': 0, 'tokens_out': 0,
                         'cost_cents': 0, 'models': [], 'error': None},
        'env': {'JUDGE_RENDER_RECONCILE': '(unset)',
                'WEEKLY_NUMBER_ACCOUNTS': '(unset)'},
        'grader_models_used': [], 'grader_fallback_used': False,
    }
    subject, html, text = wn.build_report_email(report, None)
    assert '99' not in text
    assert '99' not in subject
    assert '10%' in text


# ---------------------------------------------------------------------------
# Every rate travels with its counts
# ---------------------------------------------------------------------------

def test_every_rate_in_the_report_carries_its_counts(monkeypatch):
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10, window_trayed=1)]
    report, _db = _run(monkeypatch, rows, send=False)
    _s, _h, text = wn.build_report_email(report, None)
    # headline
    assert 'ideal items' in text and 'surfaced items' in text
    # tray line
    assert 'ideal items trayed' in text
    # per-account row
    assert '/10 items' in text
    # denominator honesty
    assert 'different denominator from recall' in text
    # runs caveat
    assert 'no variance band' in text
    # open amendments
    for token in ('A4', 'C6', 'B1', 'B6', 'B7', 'B5'):
        assert f'{token}' in text


def test_insufficient_volume_account_says_so_instead_of_a_rate(monkeypatch):
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10),
            account_row('z@example.com', status='insufficient_volume',
                        should_have=0, surfaced=4, item_hits=0,
                        by_class={'EXTRA_ITEM': 4})]
    report, _db = _run(monkeypatch, rows, send=False)
    _s, _h, text = wn.build_report_email(report, None)
    assert '0 ideal items — insufficient volume' in text


def test_driver_assigned_insufficient_volume_still_charges_precision(
        monkeypatch):
    """End to end through run_account's own status assignment, not a hand-set
    status: an account with 0 owed items and 4 hallucinated ones must dock the
    pooled precision, and must not move the pooled recall."""
    emails = sorted(wn.CONSENTED_ACCOUNTS)[:2]
    db = FakeDB(users={e: {'id': f'u{i}', 'email': e, 'is_active': 1}
                       for i, e in enumerate(emails)})
    results = iter([
        sim_result(should_have=10, window_hits=5, item_hits=5, surfaced=5),
        sim_result(should_have=0, window_hits=0, item_hits=0, surfaced=4,
                   by_class={'EXTRA_ITEM': 4}),
    ])
    report = wn.run_weekly_number(
        db=db, run_sim=lambda **k: next(results), send=False,
        token_usage_fn=lambda a, b, db=None: {'calls': 0, 'tokens_in': 0,
                                              'tokens_out': 0,
                                              'cost_cents': 0, 'models': [],
                                              'error': None})
    statuses = [r['status'] for r in report['accounts']]
    assert 'insufficient_volume' in statuses
    p = report['pooled']
    assert p['should_have_ideal_items'] == 10
    assert p['recall'] == 0.5                    # recall untouched
    assert p['surfaced_items'] == 9
    assert p['precision'] == round(5 / 9, 4)      # precision charged


def test_capture_audit_is_in_the_body(monkeypatch):
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10,
                        counts={'in_window': 199, 'considered': 199,
                                'captured': 28, 'dropped': 171,
                                'graded_emails': 28},
                        capture_audit={'dropped_total': 171, 'sampled': 40,
                                       'sampled_with_real_items': 6,
                                       'estimated_dropped_emails_with_items':
                                       26})]
    report, _db = _run(monkeypatch, rows, send=False)
    _s, _h, text = wn.build_report_email(report, None)
    assert 'CAPTURE AUDIT' in text
    assert '171 dropped' in text
    assert 'ESTIMATE 26' in text


def test_state_untouched_false_is_a_warn_not_an_incident(monkeypatch):
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10,
                        safety={'state_untouched': False,
                                'state_diff': {'digest_jobs': {}}})]
    report, _db = _run(monkeypatch, rows, send=False)
    assert not report['subject'].startswith('INCIDENT')
    _s, _h, text = wn.build_report_email(report, None)
    assert 'WARN (not an incident)' in text
    assert 'digest_jobs' in text
    assert 'not proof of a sim write' in text


def test_vs_last_week_shows_both_weeks_counts(monkeypatch):
    prev = {'week_of': '2026-07-27', 'recall': 0.4, 'recall_numerator': 8,
            'should_have_items': 20, 'precision_': 0.25, 'item_hits': 8,
            'surfaced_items': 32}
    rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                        surfaced=30)]
    report, _db = _run(monkeypatch, rows, send=False, previous=prev)
    _s, _h, text = wn.build_report_email(report, prev)
    assert '8/20 items' in text
    assert '10/20 ideal items' in text
    assert 'No trend arrow' in text


# ---------------------------------------------------------------------------
# Window + flags
# ---------------------------------------------------------------------------

def test_live_21d_window_ends_yesterday_exclusive():
    from datetime import datetime as _dt
    start, end = wn.resolve_window('live_21d', _dt(2026, 8, 3, 1, 30))
    assert end == '2026-08-03'      # exclusive -> newest day included is 08-02
    assert start == '2026-07-13'


def test_unknown_window_label_raises():
    with pytest.raises(ValueError):
        wn.resolve_window('nope')


def test_flags_default_off(monkeypatch):
    assert wn.weekly_number_enabled() is False
    assert wn.weekly_number_send_enabled() is False
    monkeypatch.setenv('WEEKLY_NUMBER_SEND_ENABLED', '1')
    # send is CHAINED: master off means send off.
    assert wn.weekly_number_send_enabled() is False
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    assert wn.weekly_number_send_enabled() is True


def test_flags_read_at_call_time(monkeypatch):
    assert wn.weekly_number_enabled() is False
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', 'true')
    assert wn.weekly_number_enabled() is True
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '0')
    assert wn.weekly_number_enabled() is False


def test_int_flags_override_defaults(monkeypatch):
    assert wn.configured_max_emails() == 400
    assert wn.configured_runs() == 1
    assert wn.configured_budget_min() == 90
    monkeypatch.setenv('WEEKLY_NUMBER_MAX_EMAILS', '600')
    monkeypatch.setenv('WEEKLY_NUMBER_RUNS', '3')
    monkeypatch.setenv('WEEKLY_NUMBER_BUDGET_MIN', '45')
    assert wn.configured_max_emails() == 600
    assert wn.configured_budget_min() == 45
    monkeypatch.setenv('WEEKLY_NUMBER_MAX_EMAILS', 'garbage')
    assert wn.configured_max_emails() == 400


def test_configured_runs_is_hard_clamped_to_one(monkeypatch):
    """WEEKLY_NUMBER_RUNS is accepted (and still echoed/forwarded) but NOT
    wired to sim_september.run_september_sim_multi — run_account calls the
    single-run helper with no runs argument at all. configured_runs() must
    never report a run count that was not actually run, so it stays clamped
    to 1 regardless of what the env var says."""
    assert wn.configured_runs() == 1
    monkeypatch.setenv('WEEKLY_NUMBER_RUNS', '3')
    assert wn.configured_runs() == 1
    monkeypatch.setenv('WEEKLY_NUMBER_RUNS', '1')
    assert wn.configured_runs() == 1


def test_footer_reports_one_run_not_the_env_var_value(monkeypatch):
    """The footer must say '1 run per account', literally, and never
    interpolate a stored runs_per_account value that could disagree with what
    was actually run."""
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10)]
    monkeypatch.setenv('WEEKLY_NUMBER_RUNS', '3')
    report, _db = _run(monkeypatch, rows, send=False)
    assert report['runs_per_account'] == 1
    _s, _html, text = wn.build_report_email(report, None)
    assert '1 run per account' in text
    assert '3 run' not in text


def test_cap_default_is_400_not_150():
    """A 150 cap makes every week a truncated oldest-first slice (measured on
    prod 2026-08-03: 199 in-window, 28 captured)."""
    assert wn.DEFAULT_MAX_EMAILS == 400


def test_budget_guard_skips_remaining_accounts(monkeypatch):
    db = FakeDB()
    calls = []

    def slow(email, start, end, **kwargs):
        calls.append(email)
        return account_row(email, should_have=2, window_hits=1, item_hits=1,
                           surfaced=2)

    monkeypatch.setattr(wn.time, 'time',
                        lambda _c=iter([0, 0, 10_000, 10_001, 10_002,
                                        10_003, 10_004, 10_005]):
                        next(_c))
    report = wn.run_weekly_number(
        db=db, run_account_fn=slow, send=False,
        token_usage_fn=lambda a, b, db=None: {'calls': 0, 'tokens_in': 0,
                                              'tokens_out': 0,
                                              'cost_cents': 0, 'models': [],
                                              'error': None})
    assert len(calls) == 1
    assert report['counts_by_status']['skipped_budget'] == \
        len(wn.CONSENTED_ACCOUNTS) - 1
    _s, _h, text = wn.build_report_email(report, None)
    assert 'skipped for budget' in text


# ---------------------------------------------------------------------------
# Real Database wiring (migration idempotency + the three methods)
# ---------------------------------------------------------------------------

def test_snapshot_methods_against_a_real_sqlite(tmp_path):
    from database import Database
    path = str(tmp_path / 'wn.db')
    db = Database(path)
    Database(path)          # re-init: migration must be idempotent

    rid = db.save_weekly_number_snapshot(
        run_status='running', week_of='2026-08-03', window_label='live_21d',
        window_start='2026-07-13', window_end='2026-08-03')
    assert rid
    assert db.get_latest_weekly_number_snapshot()['run_status'] == 'running'
    assert db.get_latest_weekly_number_snapshot(complete_only=True) is None

    assert db.finish_weekly_number_snapshot(
        rid, run_status='complete', recall=0.53, precision_=0.30,
        should_have_items=19, quotable=0) is True
    snap = db.get_latest_weekly_number_snapshot(complete_only=True)
    assert snap['recall'] == 0.53 and snap['should_have_items'] == 19

    with pytest.raises(ValueError):
        db.save_weekly_number_snapshot(not_a_column=1)


def test_route_off_is_byte_identical_and_runs_nothing(tmp_path, monkeypatch):
    """Master flag OFF: the endpoint returns a skip, starts no thread, and
    writes no snapshot. Nothing outside the new module changes."""
    import importlib
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app.db'))
    monkeypatch.delenv('WEEKLY_NUMBER_ENABLED', raising=False)
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    client = web_server.app.test_client()

    started = []
    monkeypatch.setattr(wn, 'run_weekly_number',
                        lambda *a, **k: started.append(1))

    # fail-closed key gate
    assert client.get('/admin/weekly-number/run').status_code == 404
    assert client.get('/admin/weekly-number/run?key=nope').status_code == 404

    r = client.get('/admin/weekly-number/run?key=wn-test-key')
    assert r.status_code == 200
    assert r.get_json()['status'] == 'skipped'
    assert 'WEEKLY_NUMBER_ENABLED off' in r.get_json()['reason']
    assert started == []

    from database import Database
    assert Database(str(tmp_path / 'app.db')
                    ).get_latest_weekly_number_snapshot() is None


def test_route_on_accepts_and_echoes_effective_config(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app2.db'))
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    monkeypatch.setenv('WEEKLY_NUMBER_ACCOUNTS', 'stranger@example.com')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    client = web_server.app.test_client()

    # Neutralise the daemon-thread body so nothing real runs.
    monkeypatch.setattr(web_server, '_run_weekly_number_job',
                        lambda: web_server._WEEKLY_NUMBER_LOCK.release())

    r = client.get('/admin/weekly-number/run?key=wn-test-key')
    assert r.status_code == 202
    body = r.get_json()
    assert body['status'] == 'accepted'
    assert body['accounts'] == []
    assert [x['email'] for x in body['refused']] == ['stranger@example.com']
    assert body['max_emails'] == 400
    assert body['runs_per_account'] == 1
    assert body['shadow'] is True         # SEND flag not set
    assert body['window']['label'] == 'live_21d'


def test_route_busy_returns_409(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app3.db'))
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    client = web_server.app.test_client()
    monkeypatch.setattr(web_server, '_run_weekly_number_job', lambda: None)

    assert client.get(
        '/admin/weekly-number/run?key=wn-test-key').status_code == 202
    r2 = client.get('/admin/weekly-number/run?key=wn-test-key')
    assert r2.status_code == 409
    assert r2.get_json()['status'] == 'busy'
    web_server._WEEKLY_NUMBER_LOCK.release()


def test_route_preview_does_not_run_and_renders_last_complete(tmp_path,
                                                              monkeypatch):
    import importlib
    import json as _json
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    dbp = str(tmp_path / 'app4.db')
    monkeypatch.setenv('DATABASE_PATH', dbp)
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    client = web_server.app.test_client()

    started = []
    monkeypatch.setattr(web_server, '_run_weekly_number_job',
                        lambda: started.append(1))

    from database import Database
    db = Database(dbp)
    row = account_row(should_have=10, window_hits=5, item_hits=5, surfaced=10)
    report = {
        'week_of': '2026-08-03',
        'window': {'label': 'live_21d', 'start': '2026-07-13',
                   'end_exclusive': '2026-08-03'},
        'accounts': [row], 'accounts_requested': [row['email']],
        'refused': [], 'pooled': wn.pool([row]),
        'counts_by_status': {'ok': 1}, 'max_emails': 400,
        'runs_per_account': 1, 'shadow': True, 'unmeasured': False,
        'grader_usage': {'calls': 0, 'tokens_in': 0, 'tokens_out': 0,
                         'cost_cents': 0, 'models': [], 'error': None},
        'env': {'JUDGE_RENDER_RECONCILE': '(unset)',
                'WEEKLY_NUMBER_ACCOUNTS': '(unset)'},
        'grader_models_used': [], 'grader_fallback_used': False,
    }
    db.save_weekly_number_snapshot(run_status='complete',
                                   window_label='live_21d',
                                   detail_json=_json.dumps(report))

    r = client.get('/admin/weekly-number/run?key=wn-test-key&preview=1')
    assert r.status_code == 200
    assert b'The weekly number' in r.data
    assert started == []

    s = client.get('/admin/weekly-number/run?key=wn-test-key&status=1')
    assert s.status_code == 200
    assert s.get_json()['snapshot']['run_status'] == 'complete'


def test_status_and_preview_bypass_the_master_flag(tmp_path, monkeypatch):
    """status/preview are read-only against already-computed, already-paid-for
    snapshots, so flipping WEEKLY_NUMBER_ENABLED off must not also block
    reading data that already exists. Only the run-triggering path is gated
    by the master flag."""
    import importlib
    import json as _json
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    dbp = str(tmp_path / 'app6.db')
    monkeypatch.setenv('DATABASE_PATH', dbp)
    # Write the snapshot WHILE enabled (a real run would only ever happen
    # while enabled), then read it back with the flag OFF.
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    import web_server
    importlib.reload(web_server)

    from database import Database
    db = Database(dbp)
    row = account_row(should_have=10, window_hits=5, item_hits=5, surfaced=10)
    report = {
        'week_of': '2026-08-03',
        'window': {'label': 'live_21d', 'start': '2026-07-13',
                   'end_exclusive': '2026-08-03'},
        'accounts': [row], 'accounts_requested': [row['email']],
        'refused': [], 'pooled': wn.pool([row]),
        'counts_by_status': {'ok': 1}, 'max_emails': 400,
        'runs_per_account': 1, 'shadow': True, 'unmeasured': False,
        'grader_usage': {'calls': 0, 'tokens_in': 0, 'tokens_out': 0,
                         'cost_cents': 0, 'models': [], 'error': None},
        'env': {'JUDGE_RENDER_RECONCILE': '(unset)',
                'WEEKLY_NUMBER_ACCOUNTS': '(unset)'},
        'grader_models_used': [], 'grader_fallback_used': False,
    }
    db.save_weekly_number_snapshot(run_status='complete',
                                   window_label='live_21d',
                                   detail_json=_json.dumps(report))

    # Now flip the master flag OFF and reload — a real "rollback" scenario.
    monkeypatch.delenv('WEEKLY_NUMBER_ENABLED', raising=False)
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    client = web_server.app.test_client()

    s = client.get('/admin/weekly-number/run?key=wn-test-key&status=1')
    assert s.status_code == 200
    assert s.get_json()['status'] == 'ok'
    assert s.get_json()['snapshot']['run_status'] == 'complete'

    p = client.get('/admin/weekly-number/run?key=wn-test-key&preview=1')
    assert p.status_code == 200
    assert b'The weekly number' in p.data

    # The actual trigger path (no status/preview param) is still gated.
    r = client.get('/admin/weekly-number/run?key=wn-test-key')
    assert r.status_code == 200
    assert r.get_json()['status'] == 'skipped'


def test_lock_released_on_exception_before_thread_start(tmp_path, monkeypatch):
    """Any exception between acquiring the lock and Thread.start() (e.g.
    resolve_accounts blowing up, thread exhaustion) must release the lock —
    otherwise every future Monday run silently 409s forever."""
    import importlib
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app7.db'))
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    client = web_server.app.test_client()

    def boom(*a, **k):
        raise RuntimeError('simulated resolve_accounts failure')

    # The route does `import weekly_number` locally, which reuses the same
    # module object already in sys.modules (this test file's `wn`), so
    # patching it here reaches the route too.
    monkeypatch.setattr(wn, 'resolve_accounts', boom)

    assert not web_server._WEEKLY_NUMBER_LOCK.locked()
    r = client.get('/admin/weekly-number/run?key=wn-test-key')
    assert r.status_code == 500
    assert r.get_json()['status'] == 'error'
    # The lock must be released, not wedged — a second request must proceed
    # past the busy check (it will hit the same simulated failure again, but
    # NOT a 409).
    assert not web_server._WEEKLY_NUMBER_LOCK.locked()
    r2 = client.get('/admin/weekly-number/run?key=wn-test-key')
    assert r2.status_code == 500
    assert not web_server._WEEKLY_NUMBER_LOCK.locked()


def test_flags_registered_in_known_flags(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app5.db'))
    import web_server
    importlib.reload(web_server)
    reg = {name: (kind, chain) for name, kind, chain in web_server._KNOWN_FLAGS}
    assert reg['WEEKLY_NUMBER_ENABLED'] == ('bool', None)
    assert reg['WEEKLY_NUMBER_SEND_ENABLED'] == ('bool',
                                                 'WEEKLY_NUMBER_ENABLED')
    assert reg['WEEKLY_NUMBER_MAX_EMAILS'] == ('int', None)
    assert reg['WEEKLY_NUMBER_RUNS'] == ('int', None)
    assert reg['WEEKLY_NUMBER_BUDGET_MIN'] == ('int', None)


def test_previous_snapshot_is_same_label_and_complete_only(tmp_path):
    from database import Database
    db = Database(str(tmp_path / 'wn2.db'))
    a = db.save_weekly_number_snapshot(run_status='complete',
                                       window_label='live_21d', recall=0.4)
    db.save_weekly_number_snapshot(run_status='running',
                                   window_label='live_21d', recall=0.9)
    db.save_weekly_number_snapshot(run_status='complete',
                                   window_label='frozen_2026-08', recall=0.9)
    import datetime as _d
    later = (_d.datetime.utcnow() + _d.timedelta(days=1)).strftime(
        '%Y-%m-%d %H:%M:%S')
    prev = db.get_previous_weekly_number_snapshot('live_21d', later)
    assert prev['id'] == a
    assert prev['recall'] == 0.4
