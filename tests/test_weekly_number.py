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
              'WEEKLY_NUMBER_RUNS', 'WEEKLY_NUMBER_BUDGET_MIN',
              'WEEKLY_NUMBER_RESEND_GRADER_ENABLED'):
        monkeypatch.delenv(k, raising=False)


# --- the resend basis ------------------------------------------------------
#
# Same posture as everything above: synthetic fixtures, every seam injected,
# nothing here reaches Gmail, Resend or Anthropic.

def resend_grade(should_have=10, window_hits=5, window_trayed=0, item_hits=6,
                 surfaced=8, downgraded=3, unverifiable=4, status='ok',
                 state_untouched=True, recall_by_class=None,
                 precision_by_class=None, wrong_date_emails=None,
                 caveats=None, graded_emails=None, graded_blocks=None,
                 screened_out=40, screen_failures=None, corpus_omitted=0,
                 missing_grader_row=0, missing_block_row=0, unjudged_shown=0,
                 leakage=None, safety_reason=None):
    """A grade_resend_window return value, in its real shape."""
    r_bc = {'OK': item_hits, 'MISSED_EVENT': 2, 'MISSED_TASK': 0,
            'WRONG_DATE': 0, 'WRONG_KID': 1, 'DEMOTED_TO_TRAY': window_trayed,
            'EXTRA_ITEM': 0}
    r_bc.update(recall_by_class or {})
    p_bc = {'OK': item_hits, 'WRONG_DATE': 0, 'WRONG_KID': 1,
            'EXTRA_ITEM': 1, 'MISSED_EVENT': 0, 'MISSED_TASK': 0,
            'DEMOTED_TO_TRAY': 0}
    p_bc.update(precision_by_class or {})
    recall_rate = (round((window_hits + 0.5 * window_trayed) / should_have, 4)
                   if should_have else None)
    return {
        'basis': 'delivered_digest_vs_real_mail',
        'window': {'start': '2026-07-13', 'end_exclusive': '2026-08-03',
                   'lag_days': 2},
        'grading_status': status,
        'headline': {
            'recall_hit_rate_v2': recall_rate,
            'should_have_ideal_items': should_have,
            'window_hits': window_hits,
            'window_trayed': window_trayed,
            'tray_rate': (round(window_trayed / should_have, 4)
                          if should_have else None),
            'tray_rate_exceeded': False,
            'precision': (round(item_hits / surfaced, 4) if surfaced else None),
            'surfaced_items': surfaced,
            'item_hits': item_hits,
            'extra_items': p_bc.get('EXTRA_ITEM', 0),
            'unverifiable_pre_window': unverifiable,
            'wrong_date_count': r_bc.get('WRONG_DATE', 0),
            'unplaceable_items': 0,
        },
        'safety': dict(
            {'state_untouched': state_untouched,
             'state_diff': ({} if state_untouched
                            else {'digest_jobs': {'before': 1, 'after': 2}})},
            **({'reason': safety_reason} if safety_reason else {})),
        'recall': {
            'pass': 'recall',
            'summary': {'by_class': r_bc, 'graded_bodies_truncated': 1,
                        'wrong_date_emails': wrong_date_emails or [],
                        'grading_status': status},
            'graded_emails': graded_emails if graded_emails is not None else [
                {'id': 'e1', 'subject': 'Synthetic source subject',
                 'findings': [{'class': 'MISSED_EVENT',
                               'detail': 'synthetic miss'}]}],
            'grader': {'grader_model_used': 'claude-opus-4-7',
                       'grader_fallback_used': False},
            'emails_graded': 12,
            'emails_missing_grader_row': missing_grader_row,
        },
        'precision': {
            'pass': 'precision',
            'summary': {'by_class': p_bc, 'grading_status': status},
            'graded_blocks': graded_blocks if graded_blocks is not None else [
                {'digest_history_id': 77, 'sent_at': '2026-07-20 11:00:00',
                 'findings': [{'class': 'UNVERIFIABLE_PRE_WINDOW',
                               'detail': 'synthetic unverifiable'}]}],
            'extra_items_downgraded': downgraded,
            'unverifiable_pre_window': unverifiable,
            'source_emails_omitted_for_size': corpus_omitted,
            'blocks_missing_grader_row': missing_block_row,
            'shown_items_missing_findings': unjudged_shown,
            'grader': {'grader_model_used': 'claude-opus-4-7',
                       'grader_fallback_used': False},
        },
        'screen': {'applied': True, 'graded': 12,
                   'screened_out': screened_out,
                   'screen_failures': list(screen_failures or [])},
        'screen_leakage_audit': (
            leakage if leakage is not None
            else {'audit_kind': 'screen_leakage', 'ran': False,
                  'reason': 'no grader supplied'}),
        'degraded': False,
        'degraded_digests': [],
        'conservation_issues': [],
        'digests_examined': 21,
        'digests_resend_ok': 20,
        'digests_fallback_used': 1,
        'caveats': caveats or ['synthetic caveat'],
    }


class FakeResendGrader:
    """Stand-in for the resend_grader module: the five entry points
    run_account uses, each recording exactly how it was called."""

    def __init__(self, grade=None, demand=None, delivered=None,
                 screened_out=None):
        self.grade = grade if grade is not None else resend_grade()
        self.demand = demand if demand is not None else {
            'source_emails': [{'id': 'e1'}, {'id': 'e2'}, {'id': 'e3'}],
            'window': {'start': '2026-07-13', 'end_exclusive': '2026-08-03'},
            'window_examined': 199,
            'window_truncated': False,
            'window_total_available': 199,
            'window_selection': 'oldest_first',
            'counts': {'in_window': 199, 'considered': 199, 'captured': 28,
                       'dropped': 171, 'max_emails_cap': 400},
            'safety': {'state_digest_before': {}, 'real_db_path': '/tmp/x.db'},
        }
        self.delivered = delivered if delivered is not None else {
            'blocks': [], 'hidden_items': [], 'degraded': False,
            'degraded_digests': [], 'conservation_issues': [],
            'digests_examined': 21, 'digests_resend_ok': 20,
            'digests_fallback_used': 1, 'truncated': False,
        }
        self.screened_out = (screened_out if screened_out is not None
                             else [{'id': 'e3'}])
        self.calls = {}

    def build_demand_corpus(self, user_id, start_date, end_date, real_db=None,
                            max_emails=None, shadow_dir=None, **kw):
        self.calls['demand'] = {'user_id': user_id, 'start': start_date,
                                'end': end_date, 'db': real_db,
                                'max_emails': max_emails,
                                'shadow_dir': shadow_dir}
        return self.demand

    def build_delivered_corpus(self, real_db, user_id, start_date, end_date,
                               **kw):
        self.calls['delivered'] = {'db': real_db, 'user_id': user_id,
                                   'start': start_date, 'end': end_date}
        return self.delivered

    def screen_source_emails(self, source_emails, **kw):
        self.calls['screen'] = list(source_emails)
        kept = [em for em in source_emails
                if em not in self.screened_out]
        return kept, list(self.screened_out), []

    def audit_screen_leakage(self, screened_out, **kw):
        self.calls['leakage'] = list(screened_out)
        self.calls['leakage_kwargs'] = dict(kw)
        return {'audit_kind': 'screen_leakage', 'ran': False,
                'reason': 'no grader supplied'}

    def grade_resend_window(self, demand_corpus, delivered_corpus,
                            screen_result=None, leakage_audit=None,
                            roster=None, **kw):
        self.calls['grade'] = {'demand': demand_corpus,
                               'delivered': delivered_corpus,
                               'screen_result': screen_result,
                               'leakage_audit': leakage_audit,
                               'roster': roster}
        return self.grade


class ExplodingModule:
    """Any attribute access is a failure. Used to prove the OFF path never
    reaches for the resend basis at all."""

    def __getattr__(self, name):
        raise AssertionError(f'resend_grader.{name} touched on the OFF path')


class ResendFakeDB(FakeDB):
    """FakeDB plus the roster read the resend basis makes."""

    def __init__(self, children=None, **kw):
        super().__init__(**kw)
        self.children = children if children is not None else [
            {'name': 'Kid A', 'school': 'Synthetic School', 'grade': '3'}]
        self.roster_calls = []

    def get_user_children(self, user_id):
        self.roster_calls.append(user_id)
        return self.children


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
    per_account = 2
    rows = [account_row(should_have=10, window_hits=5, item_hits=5,
                        surfaced=10, by_class={'WRONG_DATE': per_account},
                        wrong_date_emails=[{'subject': 'Synthetic subject A'},
                                           {'subject': 'Synthetic subject B'}])
            for _ in range(len(wn.CONSENTED_ACCOUNTS))]
    report, _db = _run(monkeypatch, rows, send=False)
    subject = report['subject']
    assert subject.startswith('INCIDENT')
    # Derived, not hardcoded: the row list is built one-per-consented-account,
    # so a literal here silently pins the size of CONSENTED_ACCOUNTS and breaks
    # every time consent widens (it did, 3 -> 6, 2026-08-13). The assertion
    # under test is "the incident class and its POOLED total lead the subject",
    # which is what this expresses.
    assert f'WRONG_DATE {per_account * len(wn.CONSENTED_ACCOUNTS)}' in subject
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


# ---------------------------------------------------------------------------
# The resend basis (WEEKLY_NUMBER_RESEND_GRADER_ENABLED)
# ---------------------------------------------------------------------------

def _resend_on(monkeypatch):
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    monkeypatch.setenv('WEEKLY_NUMBER_RESEND_GRADER_ENABLED', '1')


def test_resend_flag_defaults_off_and_is_chained(monkeypatch):
    assert wn.resend_grader_enabled() is False
    monkeypatch.setenv('WEEKLY_NUMBER_RESEND_GRADER_ENABLED', '1')
    # CHAINED: the master switch is what decides whether anything in this
    # module runs at all, so the basis flag alone must not read as live.
    assert wn.resend_grader_enabled() is False
    monkeypatch.setenv('WEEKLY_NUMBER_ENABLED', '1')
    assert wn.resend_grader_enabled() is True
    # Read at call time, not cached at import.
    monkeypatch.setenv('WEEKLY_NUMBER_RESEND_GRADER_ENABLED', '0')
    assert wn.resend_grader_enabled() is False


def test_off_path_runs_the_sim_and_never_touches_resend_grader(monkeypatch):
    """Not 'the output looked the same': the OFF path must never IMPORT
    resend_grader, never call any of its functions, and must hand
    run_september_sim exactly the arguments it always got."""
    import sys
    monkeypatch.delitem(sys.modules, 'resend_grader', raising=False)

    seen = []

    def fake_sim(**kwargs):
        seen.append(kwargs)
        return sim_result(should_have=10, window_hits=5, item_hits=5,
                          surfaced=10)

    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', run_sim=fake_sim, db=ResendFakeDB(),
                         resend_mod=ExplodingModule())
    assert len(seen) == 1
    assert set(seen[0]) == {'user_id', 'start_date', 'end_date', 'max_emails',
                            'shadow_dir'}
    assert seen[0]['start_date'] == '2026-07-13'
    assert seen[0]['end_date'] == '2026-08-03'
    assert row['status'] == 'ok'
    assert row['basis'] == 'sim'
    # The sim row gains no resend-only keys.
    assert 'resend' not in row
    assert 'extra_items_downgraded' not in row
    assert 'reason' not in row['capture_audit']
    # The import itself never happened.
    assert 'resend_grader' not in sys.modules


def test_on_path_calls_the_corpus_builders_and_the_window_grader(monkeypatch):
    _resend_on(monkeypatch)
    fake = FakeResendGrader()
    db = ResendFakeDB()
    email = sorted(wn.CONSENTED_ACCOUNTS)[0]

    def sim_must_not_run(**kwargs):
        raise AssertionError('sim_september ran on the resend basis')

    row = wn.run_account(email, '2026-07-13', '2026-08-03', max_emails=400,
                         run_sim=sim_must_not_run, db=db, resend_mod=fake)

    assert row['basis'] == 'resend'
    assert row['status'] == 'ok'
    d = fake.calls['demand']
    assert d['user_id'] == db.users[email]['id']
    assert (d['start'], d['end']) == ('2026-07-13', '2026-08-03')
    assert d['db'] is db and d['max_emails'] == 400
    assert os.path.basename(d['shadow_dir']).startswith('weekly_number_shadow')
    v = fake.calls['delivered']
    assert v['db'] is db and v['user_id'] == db.users[email]['id']
    assert (v['start'], v['end']) == ('2026-07-13', '2026-08-03')
    # The screen ran, its leftovers were audited, and both rode into the grade.
    assert fake.calls['screen'] == fake.demand['source_emails']
    assert fake.calls['leakage'] == fake.screened_out
    # The leakage audit gets a REAL grader. Calling it with none would return a
    # tidy ran=False and leave the screen an unmeasured filter in the middle of
    # a measurement instrument.
    assert callable(fake.calls['leakage_kwargs'].get('grade_batch'))
    g = fake.calls['grade']
    assert g['demand'] is fake.demand and g['delivered'] is fake.delivered
    assert g['screen_result'][1] == fake.screened_out
    assert g['leakage_audit']['audit_kind'] == 'screen_leakage'
    # The real household roster reaches both passes.
    assert g['roster'] == db.children
    assert db.roster_calls == [db.users[email]['id']]
    # The shadow dir the demand corpus was given is cleaned up.
    assert not os.path.exists(d['shadow_dir'])


def test_adapter_produces_a_sim_shaped_row_every_reader_can_consume(
        monkeypatch):
    """pool(), _snapshot_fields() and build_report_email() all read the sim's
    shape. Drive a full run on the resend basis and prove none of them needs to
    know that."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=resend_grade(
        should_have=22, window_hits=11, window_trayed=2, item_hits=9,
        surfaced=12, downgraded=0))
    db = ResendFakeDB(users={sorted(wn.CONSENTED_ACCOUNTS)[0]: {
        'id': 'uid-0', 'email': sorted(wn.CONSENTED_ACCOUNTS)[0],
        'is_active': 1}})

    def runner(email, start, end, **kwargs):
        return wn.run_account(email, start, end, resend_mod=fake, **kwargs)

    report = wn.run_weekly_number(
        db=db, run_account_fn=runner, send=False,
        token_usage_fn=lambda a, b, db=None: {
            'calls': 4, 'tokens_in': 100, 'tokens_out': 10, 'cost_cents': 300,
            'models': ['claude-opus-4-7'], 'error': None})

    p = report['pooled']
    assert p['should_have_ideal_items'] == 22
    assert p['recall'] == round(12 / 22, 4)      # tray at half credit
    assert p['precision'] == round(9 / 12, 4)
    assert p['bases'] == ['resend']
    assert p['quotable'] is True
    # EXTRA_ITEM comes from the precision pass; the recall pass may not emit it.
    assert p['by_class']['EXTRA_ITEM'] == 1
    assert p['by_class']['MISSED_EVENT'] == 2
    subject, html, text = wn.build_report_email(report, None)
    assert 'recall 55% (12/22 ideal items)' in text
    assert 'precision 75%' in text
    stored = db.rows[report['snapshot_id']]
    assert stored['run_status'] == 'complete'
    assert stored['basis'] == 'resend'
    assert stored['extra_items_downgraded'] == 0
    assert stored['recall'] == round(12 / 22, 4)


def test_wrong_date_is_not_double_counted_across_the_two_passes(monkeypatch):
    """The same wrong-dated item is a finding on BOTH passes. Summing them
    would print WRONG_DATE 2 for one wrong date, on the one class the
    convergence plan calls a same-day incident."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=resend_grade(
        recall_by_class={'WRONG_DATE': 1},
        precision_by_class={'WRONG_DATE': 1},
        wrong_date_emails=[{'subject': 'Synthetic wrong-dated subject'}]))
    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', db=ResendFakeDB(), resend_mod=fake)
    assert row['by_class']['WRONG_DATE'] == 1
    assert wn.pool([row])['wrong_date_count'] == 1


def test_a_precision_only_wrong_date_still_reaches_by_class(monkeypatch):
    """Three real paths put a WRONG_DATE on the precision pass that recall's own
    by_class never counts: a batch where the grader silently omits a row, the
    recall prompt's own instruction to skip generic newsletters while precision
    still judges the shown item, and plain inter-rater disagreement. None of
    them fails the account, so the finding used to vanish with no INCIDENT
    prefix and nothing in the class table."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=resend_grade(
        recall_by_class={'WRONG_DATE': 0, 'WRONG_KID': 0},
        precision_by_class={'WRONG_DATE': 2, 'WRONG_KID': 3},
        missing_grader_row=1))
    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', db=ResendFakeDB(), resend_mod=fake)
    assert row['status'] == 'ok'          # nothing about this fails the account
    assert row['by_class']['WRONG_DATE'] == 2
    assert row['by_class']['WRONG_KID'] == 3
    pooled = wn.pool([row])
    assert pooled['wrong_date_count'] == 2
    report = {'accounts': [row], 'pooled': pooled,
              'counts_by_status': {'ok': 1}, 'accounts_requested': ['a'],
              'window': {}}
    assert wn._subject(report).startswith('NOT QUOTABLE')
    assert 'INCIDENT — WRONG_DATE 2' in wn._subject(report)


def test_wrong_date_banner_says_why_it_can_name_fewer_subjects_than_it_counts(
        monkeypatch):
    """wrong_date_emails names the SOURCE EMAIL a recall finding came from. A
    precision-side wrong date is a finding against a delivered digest block and
    has no source subject, so the count can exceed the list. Unexplained, that
    reads as a missing-data bug in the banner."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        recall_by_class={'WRONG_DATE': 1},
        precision_by_class={'WRONG_DATE': 3},
        wrong_date_emails=[{'subject': 'Picture day moved'}]))
    _s, html, text = wn.build_report_email(report, None)
    for body in (html, text):
        assert 'WRONG_DATE 3' in body
        assert 'Picture day moved' in body
        assert '2 of these were found on the precision pass' in body
        assert 'no source subject to name here' in body


def test_wrong_date_banner_display_cap_is_not_reported_as_a_precision_gap(
        monkeypatch):
    """12 wrong dates, ALL recall-side (precision found none): the list is
    capped at 10 for display, but computing the precision-gap sentence against
    the CAPPED list (instead of the full wrong_date_emails list) would
    misreport the 2 display-truncated entries as precision-pass findings that
    have no source subject to name -- false on both counts, since all 12 are
    right there in the data with real subjects."""
    named = [{'subject': f'Picture day moved #{i}'} for i in range(12)]
    report, _db = _resend_report(monkeypatch, resend_grade(
        recall_by_class={'WRONG_DATE': 12},
        precision_by_class={'WRONG_DATE': 0},
        wrong_date_emails=named))
    _s, html, text = wn.build_report_email(report, None)
    for body in (html, text):
        assert 'WRONG_DATE 12' in body
        assert 'found on the precision pass' not in body
        assert '2 more are named in wrong_date_emails but cut from this ' \
               'list at 10 for length' in body


def test_the_precision_under_answer_counters_reach_the_account_row(monkeypatch):
    """Every reader between grade_precision and the report drops keys it does
    not name, so a counter that is not copied onto the row is a counter that
    was computed and thrown away, the exact shape of bug this pair exists to
    close and one this repo has already shipped once."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=resend_grade(missing_block_row=3,
                                               unjudged_shown=11))
    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', db=ResendFakeDB(), resend_mod=fake)
    assert row['status'] == 'ok'          # nothing about this fails the account
    assert row['blocks_missing_grader_row'] == 3
    assert row['shown_items_missing_findings'] == 11
    assert row['resend']['blocks_missing_grader_row'] == 3
    assert row['resend']['shown_items_missing_findings'] == 11


def test_recall_side_wrong_date_still_wins_when_it_is_larger(monkeypatch):
    """max(), not precision-only: the recall pass is still the primary source
    and a class it counts higher must not be shrunk to precision's number."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=resend_grade(
        recall_by_class={'WRONG_DATE': 4}, precision_by_class={'WRONG_DATE': 1}))
    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', db=ResendFakeDB(), resend_mod=fake)
    assert row['by_class']['WRONG_DATE'] == 4


def test_max_is_scoped_to_the_two_classes_both_passes_can_see(monkeypatch):
    """MISSED_* and DEMOTED_TO_TRAY have no precision-side equivalent and
    EXTRA_ITEM has no recall-side one. Widening the max() to them would let one
    pass's leftover aggregate math overwrite the other's real count."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=resend_grade(
        recall_by_class={'MISSED_EVENT': 3, 'MISSED_TASK': 2,
                         'DEMOTED_TO_TRAY': 1},
        precision_by_class={'MISSED_EVENT': 99, 'MISSED_TASK': 99,
                            'DEMOTED_TO_TRAY': 99, 'EXTRA_ITEM': 7}))
    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', db=ResendFakeDB(), resend_mod=fake)
    assert row['by_class']['MISSED_EVENT'] == 3
    assert row['by_class']['MISSED_TASK'] == 2
    assert row['by_class']['DEMOTED_TO_TRAY'] == 1
    assert row['by_class']['EXTRA_ITEM'] == 7


def test_instrument_holes_render_the_leakage_audit_the_run_paid_for(
        monkeypatch):
    """audit_screen_leakage runs on the real grader model at real cost, ~40
    full-body grades per account per week, and its finding reached nobody. Same
    for the caveat list, the unverifiable count and the screened-out count."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        screened_out=63, unverifiable=7, missing_grader_row=2,
        screen_failures=[{'batch': 0, 'ids': ['e9'], 'error': 'boom'}],
        caveats=['The source-email fetch hit its cap, so this covers the '
                 'oldest slice of the window, not the whole of it.'],
        leakage={'audit_kind': 'screen_leakage', 'ran': True,
                 'dropped_total': 63, 'sampled': 40,
                 'sampled_with_real_items': 6,
                 'estimated_dropped_emails_with_items': 9}))
    _s, html, text = wn.build_report_email(report, None)

    for body in (html, text):
        assert 'Instrument holes' in body or 'INSTRUMENT HOLES' in body
        assert 'of 40 screened-out email(s) sampled and fully graded, 6 '\
               'carried a real item' in body
        assert 'ESTIMATE 9 screened-out email(s) with real items across the '\
               '63' in body
        # LABELLED as an instrument hole, never summed with the product's own
        # miss counts.
        assert 'holes in THIS INSTRUMENT, not in the product' in body
        assert 'never summed into' in body
        assert 'Screened out before grading: 63 email(s)' in body
        assert 'whose emails were kept and graded anyway: 1' in body
        assert 'Unverifiable: 7 shown item(s)' in body
        assert 'returned no row for: 2' in body
        # The caveat list, verbatim.
        assert 'oldest slice of the window, not the whole of it.' in body


def test_instrument_holes_report_precisions_own_two_under_answer_shapes(
        monkeypatch):
    """The recall pass's missing-row counter reached this section; precision's
    equivalents were computed by nobody and reached no one. They are rendered
    apart because they are different holes: a missing row takes a whole
    delivered digest out of the denominator, a short findings list takes SOME
    of one digest's shown items out of it while the hits stay, which pushes
    precision UP."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        missing_grader_row=2, missing_block_row=3, unjudged_shown=11))
    _s, html, text = wn.build_report_email(report, None)

    for body in (html, text):
        # Recall's counter, unchanged and still distinguishable.
        assert 'Source emails a SUCCESSFUL grade batch returned no row for: 2' \
            in body
        assert 'Delivered digests a SUCCESSFUL precision batch returned no ' \
               'row for: 3' in body
        assert 'never entered the precision denominator at all' in body
        assert 'listed but never judged (row present, findings short): 11' \
            in body
        assert 'precision above is over-stated' in body


def test_instrument_holes_say_so_loudly_when_the_leakage_audit_did_not_run(
        monkeypatch):
    report, _db = _resend_report(monkeypatch, resend_grade())
    _s, _h, text = wn.build_report_email(report, None)
    assert 'Screen leakage audit: DID NOT RUN' in text
    assert 'no grader supplied' in text
    assert 'the absence of an estimate is not a clean result' in text


def test_no_instrument_holes_section_on_a_pure_sim_run(monkeypatch):
    """A sim run has none of this data. An empty section printing zeros would
    read as an instrument with no holes in it."""
    rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                        surfaced=30)]
    report, _db = _run(monkeypatch, rows, send=False)
    _s, html, text = wn.build_report_email(report, None)
    for body in (html, text):
        assert 'INSTRUMENT HOLES' not in body
        assert 'Instrument holes' not in body
        assert 'Screen leakage audit' not in body


def test_unverified_state_untouched_warns_and_is_not_read_as_a_write(
        monkeypatch):
    """_state_safety returns None WITH a reason when the read-only guarantee
    could not be verified. The footer's `is False` check rendered nothing for
    that, which is the silent pass the check exists to prevent — and it is a
    different severity from a detected write."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        state_untouched=None,
        safety_reason=('no before-state digest in the demand corpus; the '
                       'read-only guarantee is UNVERIFIED for this run')))
    row = [r for r in report['accounts'] if r.get('basis') == 'resend'][0]
    assert row['safety']['state_untouched'] is None
    assert 'UNVERIFIED' in row['safety']['reason']
    _s, _h, text = wn.build_report_email(report, None)
    assert 'WARN, UNVERIFIED' in text
    assert 'the check itself did not run' in text
    assert 'read-only guarantee is UNVERIFIED for this run' in text
    # And it is NOT reported as a detected write.
    assert 'WRITE DETECTED' not in text


def test_a_skipped_account_does_not_manufacture_an_unverified_warning(
        monkeypatch):
    """A row that never ran has no safety key at all. Warning on a missing key
    would fill the footer with noise on every skipped or failed account."""
    rows = [account_row('gone@example.com', status='skipped_no_account',
                        error='no user row')]
    rows[0].pop('safety')
    report, _db = _run(monkeypatch, rows, send=False)
    _s, _h, text = wn.build_report_email(report, None)
    assert 'WARN, UNVERIFIED' not in text


def test_capture_audit_on_the_resend_basis_never_reads_as_a_clean_zero(
        monkeypatch):
    """This basis has no scanner-drop sampling. A zeroed audit renders as
    'sampled 0, found 0, ESTIMATE 0', which is 'we checked and found nothing'
    — the flattering absence the instrument exists to refuse."""
    _resend_on(monkeypatch)
    fake = FakeResendGrader()
    db = ResendFakeDB(users={sorted(wn.CONSENTED_ACCOUNTS)[0]: {
        'id': 'uid-0', 'email': sorted(wn.CONSENTED_ACCOUNTS)[0],
        'is_active': 1}})

    row = wn.run_account(sorted(wn.CONSENTED_ACCOUNTS)[0], '2026-07-13',
                         '2026-08-03', db=db, resend_mod=fake)
    assert row['capture_audit']['ran'] is False
    assert 'no scanner-drop sampling' in row['capture_audit']['reason']

    def runner(email, start, end, **kwargs):
        return wn.run_account(email, start, end, resend_mod=fake, **kwargs)

    report = wn.run_weekly_number(
        db=db, run_account_fn=runner, send=False,
        token_usage_fn=lambda a, b, db=None: {
            'calls': 0, 'tokens_in': 0, 'tokens_out': 0, 'cost_cents': 0,
            'models': [], 'error': None})
    _s, _h, text = wn.build_report_email(report, None)
    assert 'NOT SAMPLED on this basis' in text
    assert 'MISSED_EVENT/MISSED_TASK' in text
    assert 'not a clean result' in text
    assert 'ESTIMATE 0' not in text
    assert 'sampled dropped emails had real items' not in text
    # The counts that ARE real still print.
    assert '28 captured of 199 examined' in text


def _resend_report(monkeypatch, grade, db=None, previous=None):
    _resend_on(monkeypatch)
    fake = FakeResendGrader(grade=grade)
    email = sorted(wn.CONSENTED_ACCOUNTS)[0]
    db = db or ResendFakeDB(users={email: {'id': 'uid-0', 'email': email,
                                           'is_active': 1}})
    db.previous = previous

    def runner(e, start, end, **kwargs):
        return wn.run_account(e, start, end, resend_mod=fake, **kwargs)

    return wn.run_weekly_number(
        db=db, run_account_fn=runner, send=False,
        token_usage_fn=lambda a, b, db=None: {
            'calls': 0, 'tokens_in': 0, 'tokens_out': 0, 'cost_cents': 0,
            'models': [], 'error': None}), db


def test_precision_ceiling_caveat_travels_with_every_resend_precision_figure(
        monkeypatch):
    """NON-NEGOTIABLE. The precision pass downgrades EXTRA_ITEM to unverifiable
    whenever our own evidence was incomplete, which on a real account is nearly
    always, so this basis's precision is a CEILING and never a hallucination
    rate. No renderer may show it bare."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        should_have=22, window_hits=11, item_hits=9, surfaced=12,
        downgraded=3, unverifiable=4, screened_out=40))
    assert report['pooled']['extra_items_downgraded'] == 3
    subject, html, text = wn.build_report_email(report, None)

    caveat = ('precision is a CEILING, not an error rate: 4 shown item(s) '
              'could not be confirmed either way; 40 source email(s) were '
              'withheld by our own screen; 3 EXTRA_ITEM finding(s) were '
              'downgraded to unverifiable')
    # (a) the pooled headline
    head, _unmeasured = wn._headline(report)
    assert caveat in head
    assert caveat in text
    # (b) the per-account row, where one account's precision is read alone
    assert text.count(caveat) >= 2
    per_account = text.split('PER ACCOUNT')[1]
    assert caveat in per_account
    # (c) the subject line, which is what gets forwarded unopened
    assert '(precision = ceiling)' in subject
    # (d) and the footer states what it means
    assert 'Precision on the resend basis is a CEILING' in text


def test_ceiling_caveat_fires_on_incomplete_evidence_with_zero_downgrades(
        monkeypatch):
    """THE COMMON CASE, and the one that used to render bare.

    _RESEND_PRECISION_SYSTEM tells the grader to resolve every genuine doubt to
    UNVERIFIABLE_PRE_WINDOW itself, so the code-level downgrade mechanism only
    ever catches the residual. Zero downgrades is therefore normal on a run
    whose evidence was badly incomplete, and precision is a ceiling there for
    exactly the same reason."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        should_have=22, window_hits=11, item_hits=9, surfaced=12,
        downgraded=0, unverifiable=7, screened_out=63, corpus_omitted=5))
    assert report['pooled']['extra_items_downgraded'] == 0
    subject, _html, text = wn.build_report_email(report, None)
    assert 'precision is a CEILING, not an error rate' in text
    assert '7 shown item(s) could not be confirmed either way' in text
    assert '63 source email(s) were withheld by our own screen' in text
    assert '5 source email(s) did not fit the grading corpus' in text
    # Nothing was downgraded, so that clause is absent rather than "0".
    assert 'EXTRA_ITEM finding(s) were downgraded' not in text.split(
        'FOOTER')[0]
    assert '(precision = ceiling)' in subject
    # The per-account row carries it too, not just the pooled headline.
    assert 'precision is a CEILING' in text.split('PER ACCOUNT')[1]


def test_no_ceiling_caveat_only_when_the_evidence_was_genuinely_complete(
        monkeypatch):
    """The one run that may print a bare precision: nothing screened out,
    nothing omitted for size, nothing truncated, nothing downgraded, and
    nothing the grader left unverifiable."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        should_have=22, window_hits=11, item_hits=9, surfaced=12,
        downgraded=0, unverifiable=0, screened_out=0, corpus_omitted=0))
    subject, _html, text = wn.build_report_email(report, None)
    assert 'precision is a CEILING, not an error rate' not in text
    assert 'precision = ceiling' not in subject
    # The plain precision figure is still there.
    assert 'precision 75%' in text


def test_sim_basis_never_shows_a_ceiling_caveat(monkeypatch):
    rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                        surfaced=30)]
    report, _db = _run(monkeypatch, rows, send=False)
    subject, _html, text = wn.build_report_email(report, None)
    assert 'CEILING' not in text
    assert 'ceiling' not in subject
    assert 'B1: this is a parse-stage number' in text


def test_state_untouched_false_warns_on_the_resend_basis(monkeypatch):
    """grade_resend_window computes state_untouched for real now (H7), so
    pool's existing warning check must actually receive it."""
    report, _db = _resend_report(monkeypatch, resend_grade(
        state_untouched=False))
    row = [r for r in report['accounts'] if r.get('basis') == 'resend'][0]
    assert row['safety']['state_untouched'] is False
    assert not report['subject'].startswith('INCIDENT')
    _s, _h, text = wn.build_report_email(report, None)
    assert 'WARN (not an incident)' in text
    assert 'digest_jobs' in text


def test_footer_states_the_basis_for_a_resend_run(monkeypatch):
    report, _db = _resend_report(monkeypatch, resend_grade())
    _s, _h, text = wn.build_report_email(report, None)
    assert ('This number is graded against the digest the family actually '
            'received') in text
    assert 'B1: this is a parse-stage number' not in text


def test_footer_names_each_basis_when_the_pool_is_mixed(monkeypatch):
    """A global flag makes this unlikely, not impossible: a hand-run row and a
    scheduled row can land in one report. It must never print one basis
    sentence over two different measurements."""
    resend_row = account_row('a@example.com', should_have=10, window_hits=5,
                             item_hits=5, surfaced=10, basis='resend',
                             extra_items_downgraded=2)
    sim_row = account_row('b@example.com', should_have=10, window_hits=5,
                          item_hits=5, surfaced=10, basis='sim')
    report, _db = _run(monkeypatch, [resend_row, sim_row], send=False)
    _s, _h, text = wn.build_report_email(report, None)
    assert 'MIXED BASIS this week' in text
    assert 'a@example.com: resend' in text
    assert 'b@example.com: sim' in text
    # The ceiling still travels, charged only to the resend row.
    assert report['pooled']['extra_items_downgraded'] == 2
    assert ('precision is a CEILING, not an error rate: 2 EXTRA_ITEM '
            'finding(s) were downgraded to unverifiable') in text


def test_grader_token_cost_sums_all_three_caller_tags(tmp_path):
    from database import Database
    db = Database(str(tmp_path / 'cost.db'))
    with db._connection() as conn:
        for caller, tin, tout in (
                ('september_sim_grader', 1000, 100),
                ('resend_grader', 2000, 200),
                ('resend_grader_screen', 500, 50),
                ('judgment_layer', 999999, 999999)):   # must NOT be counted
            conn.execute(
                "INSERT INTO claude_calls (caller, model, input_tokens, "
                "output_tokens, called_at) VALUES (?, ?, ?, ?, ?)",
                (caller, 'claude-opus-4-7', tin, tout,
                 '2026-08-10 06:00:00'))
    usage = wn.grader_token_usage('2026-08-10 05:00:00', '2026-08-10 07:00:00',
                                  db=db)
    assert usage['error'] is None
    assert usage['calls'] == 3
    assert usage['tokens_in'] == 3500
    assert usage['tokens_out'] == 350


def test_snapshot_round_trips_the_basis_and_the_ceiling(tmp_path):
    """Next week's report reads last week's precision off the COLUMNS, so both
    have to persist or a resend-graded week renders bare forever after."""
    from database import Database
    path = str(tmp_path / 'basis.db')
    db = Database(path)
    Database(path)          # re-init: the column migration must be idempotent
    rid = db.save_weekly_number_snapshot(run_status='running',
                                         window_label='live_21d')
    assert db.finish_weekly_number_snapshot(
        rid, run_status='complete', week_of='2026-08-03', recall=0.55,
        precision_=0.75, should_have_items=22, recall_numerator=12,
        item_hits=9, surfaced_items=12, basis='resend',
        extra_items_downgraded=3) is True
    snap = db.get_latest_weekly_number_snapshot(complete_only=True)
    assert snap['basis'] == 'resend'
    assert snap['extra_items_downgraded'] == 3


def test_last_weeks_resend_precision_is_not_rendered_bare(monkeypatch):
    prev = {'week_of': '2026-07-27', 'recall': 0.55, 'recall_numerator': 12,
            'should_have_items': 22, 'precision_': 0.75, 'item_hits': 9,
            'surfaced_items': 12, 'basis': 'resend',
            'extra_items_downgraded': 3}
    rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                        surfaced=30)]
    report, _db = _run(monkeypatch, rows, send=False, previous=prev)
    _s, _h, text = wn.build_report_email(report, prev)
    assert 'Last week (2026-07-27)' in text
    assert ('precision is a CEILING, not an error rate: 3 EXTRA_ITEM '
            'finding(s) were downgraded to unverifiable') in text
    # And the basis change itself is stated: the two weeks are not a trend.
    assert 'AND THE BASIS CHANGED' in text


def test_last_weeks_resend_precision_is_flagged_even_with_zero_downgrades(
        monkeypatch):
    """Only the downgrade COUNT is persisted, so last week's full evidence gap
    is unrecoverable. A resend week is a ceiling regardless, so the caveat still
    renders and says its size is unknown rather than printing bare."""
    prev = {'week_of': '2026-07-27', 'recall': 0.55, 'recall_numerator': 12,
            'should_have_items': 22, 'precision_': 0.75, 'item_hits': 9,
            'surfaced_items': 12, 'basis': 'resend',
            'extra_items_downgraded': 0}
    rows = [account_row(should_have=20, window_hits=10, item_hits=10,
                        surfaced=30)]
    report, _db = _run(monkeypatch, rows, send=False, previous=prev)
    _s, _h, text = wn.build_report_email(report, prev)
    assert 'graded on the resend basis' in text
    assert 'is not persisted' in text


def test_basis_changed_fires_against_a_null_basis_previous_snapshot(
        monkeypatch):
    """Every snapshot written before the basis column existed has basis NULL,
    and the migration comment says NULL means 'sim'. Treating NULL as '' made
    this warning structurally silent on the FIRST resend week, which is the one
    week it matters."""
    prev = {'week_of': '2026-07-27', 'recall': 0.55, 'recall_numerator': 12,
            'should_have_items': 22, 'precision_': 0.75, 'item_hits': 9,
            'surfaced_items': 12, 'basis': None, 'extra_items_downgraded': 0}
    report, _db = _resend_report(monkeypatch, resend_grade(), previous=prev)
    _s, _h, text = wn.build_report_email(report, prev)
    assert 'AND THE BASIS CHANGED' in text
    assert 'last week was graded on sim, this week on resend' in text
    # A NULL-basis previous week is sim, so it gets no ceiling of its own.
    assert 'graded on the resend basis' not in text.split('VS LAST WEEK')[1]


def test_the_wiring_matches_the_real_resend_grader_signatures():
    """The fakes above are shaped like resend_grader, and a fake is exactly how
    a signature drift ships unnoticed. Bind the real functions with the real
    call sites, offline, no model calls."""
    import inspect

    import resend_grader as rg

    inspect.signature(rg.build_demand_corpus).bind(
        'uid', '2026-07-13', '2026-08-03', real_db=object(), max_emails=400,
        shadow_dir='/tmp/x')
    inspect.signature(rg.build_delivered_corpus).bind(
        object(), 'uid', '2026-07-13', '2026-08-03')
    inspect.signature(rg.screen_source_emails).bind([])
    inspect.signature(rg.audit_screen_leakage).bind(
        [], grade_batch=lambda entries, model: {})
    inspect.signature(rg.grade_resend_window).bind(
        {}, {}, screen_result=([], [], []), leakage_audit={}, roster=[])
    # And the sim's batch grader really is the shape the audit calls it with.
    import sim_september
    inspect.signature(sim_september._default_grade_batch).bind([], 'model')


def test_resend_grader_flag_registered_in_known_flags(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv('ADMIN_KEY', 'wn-test-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app6.db'))
    import web_server
    importlib.reload(web_server)
    reg = {name: (kind, chain) for name, kind, chain in web_server._KNOWN_FLAGS}
    assert reg['WEEKLY_NUMBER_RESEND_GRADER_ENABLED'] == (
        'bool', 'WEEKLY_NUMBER_ENABLED')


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
