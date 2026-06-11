"""
Tests for radar_comparator — the daily OLD-vs-NEW digest comparator that
joins the Spot-Check QA email. For each PREVIEW_ALLOWLIST account with a
fresh shipped snapshot AND radar items, it reuses radar_shadow
(project_radar_items + diff_digests) and renders founder-readable verdict
lines plus a GREEN/YELLOW/RED roll-up. Fail-open everywhere: a comparator
crash must never block the QA email.
"""

from datetime import datetime

from radar_comparator import (
    MAX_SNAPSHOT_AGE_HOURS,
    compare_account,
    comparison_needs_eyes,
    render_comparator_section,
    run_radar_comparison,
)

NOW = datetime(2026, 6, 10, 14, 0, 0)
TODAY = '2026-06-10'
FRESH = '2026-06-10 12:00:00'     # 2h before NOW
STALE = '2026-06-07 12:00:00'     # 74h before NOW


def _shipped(title, kid='Mae', date='2026-06-12', kind='event'):
    return {'kid': kid, 'title': title, 'section': 'this_week',
            'kind': kind, 'date': date, 'time': None}


def _radar(title, kid='Mae', date='2026-06-12', kind='dated'):
    return {'item_id': f'r-{title}', 'title': title, 'kids': [kid],
            'date': date, 'kind': kind, 'time': None}


def _snap(email, items, today=TODAY, created=FRESH, uid='u1', sid='s1'):
    return {'snapshot_id': sid, 'user_id': uid, 'user_email': email,
            'created_at': created,
            'digest_json': {'items': items, 'unmapped': [],
                            'meta': {'today': today}}}


class _FakeDB:
    def __init__(self, snaps=None, radar=None):
        self.snaps = snaps or {}    # email -> snapshot row
        self.radar = radar or {}    # user_id -> radar rows
        self.persisted = []

    def get_latest_radar_run_snapshot(self, email):
        snap = self.snaps.get(email)
        if isinstance(snap, Exception):
            raise snap
        return snap

    def get_radar_items_for_user(self, user_id, status=None):
        return self.radar.get(user_id, [])

    def add_radar_compare_result(self, run_date, user_email, result):
        self.persisted.append((run_date, user_email, result))


# ============ compare_account (pure) ============

class TestCompareAccount:
    def test_full_parity(self):
        items = [_shipped('Soccer practice'), _shipped('Dentist appointment',
                                                       kid='Jo', date='2026-06-13')]
        rows = [_radar('Soccer practice'), _radar('Dentist appointment',
                                                  kid='Jo', date='2026-06-13')]
        r = compare_account(_snap('becky@e.com', items), rows)
        assert r['user'] == 'becky@e.com'
        assert r['shipped_count'] == 2
        assert r['matched'] == 2
        assert r['missing'] == 0
        assert r['merged_differently'] == 0
        assert r['missing_titles'] == []

    def test_missing_item_named(self):
        items = [_shipped('Soccer practice'),
                 _shipped('Permission slip for the aquarium trip',
                          kid='Jo', date='2026-06-15', kind='todo')]
        rows = [_radar('Soccer practice')]
        r = compare_account(_snap('becky@e.com', items), rows)
        assert r['missing'] == 1
        assert any('aquarium' in t for t in r['missing_titles'])

    def test_long_titles_truncated(self):
        long_title = 'An extremely long event title that goes on and on ' \
                     'well past any sane length for an email line'
        items = [_shipped(long_title)]
        r = compare_account(_snap('b@e.com', items), [])
        assert r['missing_titles']
        assert len(r['missing_titles'][0]) <= 43   # 40 + ellipsis

    def test_anchors_today_to_snapshot_meta(self):
        r = compare_account(_snap('b@e.com', [_shipped('Soccer practice')],
                                  today='2026-06-08'),
                            [_radar('Soccer practice')])
        assert r['today'] == '2026-06-08'
        assert r['matched'] == 1


# ============ run_radar_comparison (db glue + roll-up) ============

class TestRunRadarComparison:
    def test_clean_account_is_green(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        roll = result['rollup']
        assert roll['status'] == 'GREEN'
        assert roll['compared'] == 1
        assert roll['covered'] == 1
        assert roll['total_missing'] == 0
        assert not comparison_needs_eyes(result)

    def test_missing_item_is_red(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice'),
                                         _shipped('Dentist appointment',
                                                  kid='Jo', date='2026-06-13')])},
            radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['rollup']['status'] == 'RED'
        assert result['rollup']['total_missing'] == 1
        assert comparison_needs_eyes(result)

    def test_rollup_math_across_accounts(self):
        # becky clean; jp missing 2 -> 1 of 2 covered, 2 total missing, RED.
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')], uid='u1'),
                   'jp@e.com': _snap('jp@e.com',
                                     [_shipped('Art show', kid='Sam'),
                                      _shipped('Book fair', kid='Sam',
                                               date='2026-06-14'),
                                      _shipped('Recital', kid='Sam',
                                               date='2026-06-16')],
                                     uid='u2', sid='s2')},
            radar={'u1': [_radar('Soccer practice')],
                   'u2': [_radar('Recital', kid='Sam', date='2026-06-16')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com', 'jp@e.com'])
        roll = result['rollup']
        assert roll['compared'] == 2
        assert roll['covered'] == 1
        assert roll['total_missing'] == 2
        assert roll['status'] == 'RED'

    def test_skip_no_snapshot(self):
        db = _FakeDB(radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['accounts'] == []
        skipped = result['skipped']
        assert len(skipped) == 1
        assert skipped[0]['user'] == 'becky@e.com'
        assert 'no shipped snapshot' in skipped[0]['reason']

    def test_skip_stale_snapshot(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')],
                                        created=STALE)},
            radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['accounts'] == []
        assert 'snapshot too old' in result['skipped'][0]['reason']

    def test_skip_empty_radar(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['accounts'] == []
        assert 'radar store empty' in result['skipped'][0]['reason']

    def test_nothing_compared_is_yellow_not_green(self):
        # No evidence is not parity. All-skipped must need eyes.
        db = _FakeDB()
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['rollup']['status'] == 'YELLOW'
        assert comparison_needs_eyes(result)

    def test_merged_only_is_yellow(self):
        # Two related-title same-kid same-day shipped rows absorbed by one
        # radar item: merge can hide a true drop -> needs eyes, never GREEN.
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Field Day morning games'),
                                         _shipped('Field Day picnic lunch')])},
            radar={'u1': [_radar('Field Day morning games')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        roll = result['rollup']
        assert roll['status'] in ('YELLOW', 'RED')   # never GREEN
        assert roll['total_missing'] + roll['total_merged'] >= 1
        assert comparison_needs_eyes(result)

    def test_one_broken_account_does_not_kill_the_rest(self):
        db = _FakeDB(
            snaps={'bad@e.com': RuntimeError('db exploded'),
                   'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['bad@e.com', 'becky@e.com'])
        assert len(result['accounts']) == 1
        assert any('failed' in s['reason'] for s in result['skipped'])

    def test_persists_per_account_rows(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        run_radar_comparison(db, now_utc=NOW, allowlist=['becky@e.com'])
        assert len(db.persisted) == 1
        run_date, email, blob = db.persisted[0]
        assert run_date == '2026-06-10'
        assert email == 'becky@e.com'
        assert blob['missing'] == 0

    def test_persist_failure_is_fail_open(self):
        class _BoomDB(_FakeDB):
            def add_radar_compare_result(self, *a):
                raise RuntimeError('disk full')
        db = _BoomDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['rollup']['status'] == 'GREEN'

    def test_db_without_persist_method_is_fine(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        del _FakeDB.add_radar_compare_result
        try:
            result = run_radar_comparison(db, now_utc=NOW,
                                          allowlist=['becky@e.com'])
        finally:
            _FakeDB.add_radar_compare_result = \
                lambda self, run_date, user_email, result: \
                self.persisted.append((run_date, user_email, result))
        assert result['rollup']['status'] == 'GREEN'


# ============ render_comparator_section ============

class TestRenderSection:
    def _result(self, **kw):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        kw.get('items',
                                               [_shipped('Soccer practice')]))},
            radar={'u1': kw.get('radar', [_radar('Soccer practice')])})
        return run_radar_comparison(db, now_utc=NOW,
                                    allowlist=kw.get('allowlist',
                                                     ['becky@e.com']))

    def test_green_parity_render(self):
        text = "\n".join(render_comparator_section(self._result()))
        assert 'Old vs new engine' in text
        assert 'GREEN' in text
        assert '1 of 1 accounts fully covered' in text
        assert '0 total missing' in text
        assert 'matched 1 of 1 shipped items' in text

    def test_missing_item_named_in_body(self):
        result = self._result(
            items=[_shipped('Soccer practice'),
                   _shipped('Aquarium trip permission slip', kid='Jo',
                            date='2026-06-15', kind='todo')],
            radar=[_radar('Soccer practice')])
        text = "\n".join(render_comparator_section(result))
        assert 'RED' in text
        assert '1 missing' in text
        assert 'Aquarium trip permission slip' in text

    def test_skipped_accounts_listed_with_why(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        result = run_radar_comparison(
            db, now_utc=NOW, allowlist=['becky@e.com', 'samantha@e.com'])
        text = "\n".join(render_comparator_section(result))
        assert 'samantha' in text
        assert 'no shipped snapshot' in text

    def test_error_result_renders_fail_open_line(self):
        text = "\n".join(render_comparator_section({'error': 'boom'}))
        assert 'Old vs new engine' in text
        assert 'errored' in text.lower()

    def test_skew_note_present(self):
        text = "\n".join(render_comparator_section(self._result()))
        assert 'skew' in text.lower() or 'after the send' in text.lower()

    def test_render_never_raises_on_garbage(self):
        assert render_comparator_section(None)
        assert render_comparator_section({})
        assert render_comparator_section({'accounts': 'nope'})


# ============ QA email wiring (digest_qa) ============

class TestQAEmailWiring:
    def _comparison(self, status='RED'):
        if status == 'GREEN':
            account = {'user': 'becky@e.com', 'shipped_count': 3, 'matched': 3,
                       'radar_count': 3, 'missing': 0, 'extra': 0,
                       'date_mismatch': 0, 'merged_differently': 0,
                       'missing_titles': [], 'merged_titles': []}
        else:
            account = {'user': 'becky@e.com', 'shipped_count': 3, 'matched': 2,
                       'radar_count': 2, 'missing': 1, 'extra': 0,
                       'date_mismatch': 0, 'merged_differently': 0,
                       'missing_titles': ['Aquarium trip'], 'merged_titles': []}
        return {
            'accounts': [account],
            'skipped': [],
            'allowlist_size': 5,
            'rollup': {'status': status, 'compared': 1,
                       'covered': 1 if status == 'GREEN' else 0,
                       'total_missing': 0 if status == 'GREEN' else 1,
                       'total_merged': 0},
        }

    def test_section_between_camp_and_self_checks(self):
        from digest_qa import build_qa_report
        from digest_qa_checks import Finding
        cov = [Finding(check_id='camp_coverage_missing', layer='coverage',
                       severity='high', bucket='novel', user='h@e.com',
                       message='Jack has camp Ramapo but no camp items')]
        _, body = build_qa_report(
            '2026-06-10', [], cov, 0, {},
            regression_summary={'total': 4, 'failing': 1,
                                'failing_titles': ['dupes check']},
            radar_comparison=self._comparison())
        camp_at = body.index('Camp / summer coverage')
        comp_at = body.index('Old vs new engine')
        checks_at = body.index('System self-checks')
        assert camp_at < comp_at < checks_at
        assert 'Aquarium trip' in body

    def test_comparator_alert_alone_triggers_send(self):
        from digest_qa import build_qa_report
        subject, body = build_qa_report('2026-06-10', [], [], 0, {},
                                        radar_comparison=self._comparison())
        assert 'all clear' not in subject.lower()
        assert 'Old vs new engine' in body
        assert 'RED' in body

    def test_green_comparator_keeps_clean_day_clean(self):
        from digest_qa import build_qa_report
        subject, _ = build_qa_report(
            '2026-06-10', [], [], 0, {},
            radar_comparison=self._comparison('GREEN'))
        assert 'all clear' in subject.lower()

    def test_run_digest_qa_fail_open_on_comparator_crash(self, monkeypatch):
        # A comparator crash must NOT block the QA email; the section says
        # it errored and (being a non-GREEN signal) the email still sends.
        import radar_comparator
        from datetime import datetime as _dt
        from digest_qa import run_digest_qa

        def _boom(*a, **kw):
            raise RuntimeError('comparator exploded')
        monkeypatch.setattr(radar_comparator, 'run_radar_comparison', _boom)

        class _DB:
            def get_active_users(self):
                return [{'id': 'u1', 'email': 'a@e.com',
                         'created_at': '2025-01-01 00:00:00'}]

            def get_user_digest_history(self, uid, limit=10):
                return [{'digest_content': '<html>clean</html>',
                         'sent_at': '2026-06-10 12:00:00'}]

            def get_user_children(self, uid):
                return []

            def get_week_ahead_events(self, uid):
                return []

            def get_open_action_items(self, uid, horizon_days=61):
                return []

            def get_latest_radar_run_snapshot(self, email):
                return None

            def get_radar_items_for_user(self, user_id, status=None):
                return []

        sent = []
        summary = run_digest_qa(_DB(), None, lambda s, b: sent.append((s, b)),
                                today_iso='2026-06-10',
                                now_utc=_dt(2026, 6, 10, 14, 0, 0))
        assert summary['sent'] is True
        assert len(sent) == 1
        body = sent[0][1]
        assert 'Old vs new engine' in body
        assert 'errored' in body.lower()

    def test_run_digest_qa_without_radar_capable_db_unchanged(self):
        # Fake DBs without the radar accessors (all the pre-existing tests)
        # must behave exactly as before: clean day -> no send.
        from datetime import datetime as _dt
        from digest_qa import run_digest_qa

        class _DB:
            def get_active_users(self):
                return [{'id': 'u1', 'email': 'a@e.com',
                         'created_at': '2025-01-01 00:00:00'}]

            def get_user_digest_history(self, uid, limit=10):
                return [{'digest_content': '<html>clean</html>',
                         'sent_at': '2026-06-10 12:00:00'}]

            def get_user_children(self, uid):
                return []

            def get_week_ahead_events(self, uid):
                return []

            def get_open_action_items(self, uid, horizon_days=61):
                return []

        sent = []
        summary = run_digest_qa(_DB(), None, lambda s, b: sent.append(s),
                                today_iso='2026-06-10',
                                now_utc=_dt(2026, 6, 10, 14, 0, 0))
        assert summary['sent'] is False
        assert sent == []


# ============ DB persistence (real SQLite) ============

class TestDBPersistence:
    def test_add_and_get_roundtrip(self, temp_db):
        temp_db.add_radar_compare_result(
            '2026-06-10', 'becky@e.com',
            {'missing': 1, 'matched': 5, 'missing_titles': ['Aquarium trip']})
        rows = temp_db.get_radar_compare_results(user_email='becky@e.com')
        assert len(rows) == 1
        assert rows[0]['run_date'] == '2026-06-10'
        assert rows[0]['result_json']['missing'] == 1
        assert rows[0]['result_json']['missing_titles'] == ['Aquarium trip']

    def test_get_filters_by_email_and_returns_newest_first(self, temp_db):
        temp_db.add_radar_compare_result('2026-06-09', 'a@e.com', {'missing': 0})
        temp_db.add_radar_compare_result('2026-06-10', 'a@e.com', {'missing': 2})
        temp_db.add_radar_compare_result('2026-06-10', 'b@e.com', {'missing': 1})
        rows = temp_db.get_radar_compare_results(user_email='a@e.com')
        assert [r['run_date'] for r in rows] == ['2026-06-10', '2026-06-09']
        all_rows = temp_db.get_radar_compare_results()
        assert len(all_rows) == 3
