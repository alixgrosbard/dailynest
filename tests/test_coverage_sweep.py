"""Tests for the coverage sweep and the two defects it exists to close.

The sweep decides, per flagged (family, kid, activity), whether the mail is
really missing. Three things must hold or it is worse than the alert it
replaces: the verdict has to be right, DRY RUN has to change nothing, and it
has to refuse to run on the one worker that serves the site during a send
window. Gmail is injected everywhere; nothing here touches the network.
"""

import os
from datetime import datetime

import pytest

import coverage_sweep as cs
from digest_qa_checks import (activity_is_camp_shaped, check_camp_coverage,
                              coverage_ack_key)


# ---------------------------------------------------------------------------
# doubles
# ---------------------------------------------------------------------------

class FakeDB:
    """Only the surface the sweep touches. Records every write so a dry run
    can be proven to have made none."""

    def __init__(self, users=None, capture=None, processed=None):
        self._users = users or {'mom@example.com': {'id': 7}}
        self._capture = capture or []
        self._processed = set(processed or ())
        self.forgotten = []
        self.acks = []

    def get_user_by_email(self, email):
        return self._users.get(email)

    def get_capture_log_for_user(self, user_id, limit=2000):
        return list(self._capture)

    def is_email_processed(self, gmail_id, user_id):
        return gmail_id in self._processed

    def forget_processed_email_ids(self, user_id, ids):
        self.forgotten.append((user_id, list(ids)))
        return len(ids)

    def record_coverage_ack(self, user_email, kid_name, activity,
                            reason=None, days_checked=None):
        self.acks.append((user_email, kid_name, activity))
        return True


def _msg(gid, sender, subject, snippet=''):
    return {'gmail_id': gid, 'sender': sender, 'subject': subject,
            'snippet': snippet, 'date': ''}


def _runner(messages):
    def run(query, cap, budget):
        if budget.can_spend(1):
            budget.spend(1)
        return list(messages)
    return run


def _target(kid, activity, email='mom@example.com', days=15):
    return {'user_email': email, 'kid': kid, 'activity': activity,
            'days': days}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for name in ('COVERAGE_SWEEP_ENABLED', 'COVERAGE_SWEEP_EXECUTE',
                 'COVERAGE_SWEEP_RUN_NOW', 'COVERAGE_SWEEP_ACCOUNTS',
                 'COVERAGE_SWEEP_MIN_DAYS', 'COVERAGE_SWEEP_MAX_GMAIL_CALLS',
                 'COVERAGE_SWEEP_MAX_SECONDS', 'FINDING_RESOLUTION_ENABLED',
                 'COVERAGE_ACTIVITY_MATCH_FIX'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cs, '_marker_dir', lambda: str(tmp_path))
    # Tokens and day claims live in app_state, inside DATABASE_PATH.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))


# A time inside the counted-empty band, and one inside the morning wave.
QUIET = datetime(2026, 8, 27, 2, 20)
BUSY = datetime(2026, 8, 26, 11, 30)


# ---------------------------------------------------------------------------
# the verdict
# ---------------------------------------------------------------------------

class TestVerdict:
    def test_no_matches_is_absent(self):
        v = cs.classify_matches([])
        assert v['verdict'] == 'absent'
        assert v['forget_ids'] == []

    def test_mail_we_stored_is_found_and_ingested(self):
        m = [_msg('g1', 'info@miltoneagles.org', 'Practice')]
        v = cs.classify_matches(m, ingested_ids={'g1'})
        assert v['verdict'] == 'found_and_ingested'
        assert v['forget_ids'] == ['g1']

    def test_mail_the_scanner_threw_away_is_found_and_dropped(self):
        m = [_msg('g2', 'info@miltoneagles.org', 'Practice')]
        v = cs.classify_matches(m, dropped_ids={'g2'})
        assert v['verdict'] == 'found_and_dropped'
        # A drop is not re-read from here: forgetting a dedup row that does
        # not exist is a no-op dressed up as a fix.
        assert v['forget_ids'] == []

    def test_mail_older_than_anything_we_scanned_is_never_seen(self):
        m = [_msg('g3', 'info@miltoneagles.org', 'Spring signups')]
        v = cs.classify_matches(m)
        assert v['verdict'] == 'found_never_seen'
        assert v['n_never_seen'] == 1

    def test_stored_wins_over_dropped_when_both_present(self):
        m = [_msg('g1', 'a@b.com', 'x'), _msg('g2', 'a@b.com', 'y')]
        v = cs.classify_matches(m, ingested_ids={'g1'}, dropped_ids={'g2'})
        assert v['verdict'] == 'found_and_ingested'
        assert v['forget_ids'] == ['g1']

    def test_all_verdicts_are_report_only(self):
        assert cs.action_for('absent') == 'report'
        assert cs.action_for('found_and_ingested') == 'report'
        assert cs.action_for('found_and_dropped') == 'report'
        assert cs.action_for('found_never_seen') == 'report'


# ---------------------------------------------------------------------------
# what counts as being about the activity
# ---------------------------------------------------------------------------

class TestRelevance:
    def test_every_distinctive_word_is_required(self):
        # "Kappa Delta" must not be answered by Delta Airlines.
        assert not cs.message_is_about(
            'Kappa Delta', 'no-reply@delta.com', 'Your Delta itinerary')
        assert cs.message_is_about(
            'Kappa Delta', 'chapter@kappadelta.org', 'Kappa Delta dues')

    def test_generic_words_are_dropped_when_a_real_name_exists(self):
        # A school newsletter that says "football" is not Milton Eagles mail.
        assert not cs.message_is_about(
            'Milton Eagles Football', 'news@school.org', 'Football Friday')
        assert cs.message_is_about(
            'Milton Eagles Football', 'coach@school.org',
            'Milton Eagles roster')

    def test_a_provider_domain_counts_on_its_own(self):
        assert cs.message_is_about(
            'Camp Cory', 'registrar@campcory.org', 'Welcome back')

    def test_wholly_generic_activities_are_named_as_such(self):
        assert cs.activity_is_generic('tennis')
        assert cs.activity_is_generic('Strength and conditioning')
        assert cs.activity_is_generic('Robotics')
        assert not cs.activity_is_generic('Milton Eagles Football')
        assert not cs.activity_is_generic('Kappa Delta')
        assert not cs.activity_is_generic('Camp Cory')

    def test_query_asks_gmail_for_a_wide_window(self):
        q = cs.gmail_query('Rockets Baseball', days=365)
        assert 'newer_than:365d' in q
        assert '"Rockets Baseball"' in q
        assert 'rockets' in q


# ---------------------------------------------------------------------------
# dry run
# ---------------------------------------------------------------------------

class TestDryRunChangesNothing:
    def test_absent_records_no_acknowledgement(self):
        db = FakeDB()
        cards = cs.sweep_user(db, 'mom@example.com',
                              [_target('Aria', 'tennis')], cs.Budget(),
                              search_runner=_runner([]))
        assert cards[0]['verdict'] == 'absent'
        assert cards[0]['action'] == 'report'
        assert cards[0]['acted'] is False
        assert db.acks == []

    def test_stored_mail_is_not_forgotten(self):
        db = FakeDB(processed={'g1'})
        cards = cs.sweep_user(
            db, 'mom@example.com', [_target('Makhai', 'Milton Eagles Football')],
            cs.Budget(),
            search_runner=_runner([_msg('g1', 'coach@miltoneagles.org',
                                        'Milton Eagles practice')]))
        assert cards[0]['verdict'] == 'found_and_ingested'
        assert cards[0]['acted'] is False
        assert db.forgotten == []

    def test_execute_defaults_off(self, monkeypatch):
        assert cs.execute_enabled() is False
        db = FakeDB()
        out = cs.run_sweep(db, targets=[_target('Aria', 'tennis')],
                           now_utc=QUIET, search_runner=_runner([]))
        assert out['executed'] is False
        assert db.acks == []


class TestLegacyExecutionDisabled:
    def test_execute_request_does_not_retire_absent_alert(self):
        db = FakeDB()
        cards = cs.sweep_user(db, 'mom@example.com',
                              [_target('Aria', 'tennis')], cs.Budget(),
                              execute=True, search_runner=_runner([]))
        assert cards[0]['acted'] is False
        assert db.acks == []

    def test_execute_request_does_not_clear_processing_records(self):
        db = FakeDB(processed={'g1'})
        cs.sweep_user(
            db, 'mom@example.com', [_target('Makhai', 'Milton Eagles Football')],
            cs.Budget(), execute=True,
            search_runner=_runner([_msg('g1', 'coach@miltoneagles.org',
                                        'Milton Eagles practice')]))
        assert db.forgotten == []

    def test_the_parents_typed_activity_is_never_deleted(self):
        # The legacy sweep may not mutate customer data or retire alerts.
        db = FakeDB()
        cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'Robotics')],
                      cs.Budget(), execute=True, search_runner=_runner([]))
        assert not hasattr(db, 'deleted')
        assert db.forgotten == []


# ---------------------------------------------------------------------------
# guard rails
# ---------------------------------------------------------------------------

class TestGuardRails:
    def test_it_refuses_to_run_during_a_send_window(self):
        db = FakeDB()
        out = cs.run_sweep(db, targets=[_target('Aria', 'tennis')],
                           now_utc=BUSY, execute=True,
                           search_runner=_runner([]))
        assert out['cards'] == []
        assert out['skipped']
        assert db.acks == []

    def test_force_overrides_the_clock(self):
        db = FakeDB()
        out = cs.run_sweep(db, targets=[_target('Aria', 'tennis')],
                           now_utc=BUSY, force=True,
                           search_runner=_runner([]))
        assert out['skipped'] == ''
        assert len(out['cards']) == 1

    def test_a_refusal_leaves_the_run_now_token_unspent(self, monkeypatch):
        monkeypatch.setenv('COVERAGE_SWEEP_RUN_NOW', 'tuesday')
        assert cs.pending_run_now_token() == 'tuesday'
        # The scheduler peeks, the clock refuses, nothing is consumed.
        allowed, _ = cs._quiet_window(BUSY)
        assert allowed is False
        assert cs.pending_run_now_token() == 'tuesday'

    def test_the_same_token_never_fires_twice(self, monkeypatch):
        monkeypatch.setenv('COVERAGE_SWEEP_RUN_NOW', 'tuesday')
        assert cs.consume_run_now(cs.pending_run_now_token()) is True
        assert cs.pending_run_now_token() == ''
        monkeypatch.setenv('COVERAGE_SWEEP_RUN_NOW', 'wednesday')
        assert cs.pending_run_now_token() == 'wednesday'

    def test_one_sweep_a_day_however_often_the_tick_runs(self):
        assert cs.claim_today(now_utc=QUIET) is True
        assert cs.claim_today(now_utc=QUIET) is False
        assert cs.claim_today(now_utc=datetime(2026, 8, 28, 2, 20)) is True

    def test_the_gmail_cap_stops_the_run(self, monkeypatch):
        monkeypatch.setenv('COVERAGE_SWEEP_MAX_GMAIL_CALLS', '1')
        db = FakeDB()
        budget = cs.Budget()
        cards = cs.sweep_user(
            db, 'mom@example.com',
            [_target('Aria', 'Robotics'), _target('Aria', 'tennis')],
            budget, search_runner=_runner([]))
        assert cards[-1]['verdict'] == 'not_checked'
        assert 'cap' in cards[-1]['note']

    def test_the_clock_bound_stops_the_run(self, monkeypatch):
        monkeypatch.setenv('COVERAGE_SWEEP_MAX_SECONDS', '10')
        budget = cs.Budget(now=0.0)
        monkeypatch.setattr(cs.time, 'monotonic', lambda: 999.0)
        assert budget.can_spend(1) is False
        assert 'time limit' in budget.stopped_by

    def test_a_missing_account_is_reported_not_acted_on(self):
        db = FakeDB(users={})
        cards = cs.sweep_user(db, 'ghost@example.com',
                              [_target('Aria', 'tennis', 'ghost@example.com')],
                              cs.Budget(), execute=True,
                              search_runner=_runner([]))
        assert cards[0]['verdict'] == 'no_account'
        assert db.acks == []


# ---------------------------------------------------------------------------
# an answered question stops being asked
# ---------------------------------------------------------------------------

class TestAnsweredStopsRepeating:
    def test_acknowledged_activity_produces_no_finding(self):
        kids = [{'name': 'Aria', 'camp': 'tennis'}]
        user = 'carissa@example.com'
        assert check_camp_coverage(kids, [], user=user)
        acked = {coverage_ack_key(user, 'Aria', 'tennis')}
        assert check_camp_coverage(kids, [], user=user, acked=acked) == []

    def test_an_ack_only_silences_its_own_question(self):
        kids = [{'name': 'Aria', 'camp': 'tennis, Robotics'}]
        user = 'carissa@example.com'
        acked = {coverage_ack_key(user, 'Aria', 'tennis')}
        findings = check_camp_coverage(kids, [], user=user, acked=acked)
        assert len(findings) == 1
        assert 'Robotics' in findings[0].message

    def test_the_key_is_one_shared_identity(self):
        assert (coverage_ack_key('A@B.com', ' Aria ', 'Tennis')
                == coverage_ack_key('a@b.com', 'Aria', 'tennis'))
        assert coverage_ack_key('', 'Aria', 'tennis') == ''

    def test_an_answered_target_is_not_swept_again(self):
        class DB(FakeDB):
            def get_recent_qa_findings(self, hours=30):
                return [{'check_id': 'camp_coverage_missing',
                         'user_email': 'mom@example.com',
                         'message': 'Aria is signed up for "tennis", but no '
                                    'emails about it have come through.'}]

            def get_finding_sighting_history(self, fps):
                return {fp: {'days': 9} for fp in fps}

            def get_coverage_acks(self, lookback_days=None):
                return {coverage_ack_key('mom@example.com', 'Aria',
                                         'tennis'): {'acked_on': '2026-08-26'}}

        assert cs.sweep_targets(DB()) == []


# ---------------------------------------------------------------------------
# the check can now clear for a non-camp activity
# ---------------------------------------------------------------------------

class TestNonCampActivityCanClear:
    KIDS = [{'name': 'Makhai', 'camp': 'Milton Eagles Football'}]
    # A real ingested row for that activity, carrying no camp word — which is
    # what made it invisible.
    EVENT = [{'kid_name': 'Makhai', 'title': 'Milton Eagles practice',
              'source_sender': 'coach@school.org'}]

    def test_off_the_gap_cannot_close(self):
        assert check_camp_coverage(self.KIDS, self.EVENT, user='u@e.com')

    def test_on_a_real_row_covers_it(self):
        assert check_camp_coverage(self.KIDS, self.EVENT, user='u@e.com',
                                  activity_match_fix=True) == []

    def test_a_camp_still_needs_camp_shaped_mail(self):
        kids = [{'name': 'Vivian', 'camp': 'Camp Cory'}]
        unrelated = [{'kid_name': 'Vivian', 'title': 'Dentist Cory Ave'}]
        assert check_camp_coverage(kids, unrelated, user='u@e.com',
                                   activity_match_fix=True)

    def test_the_message_stops_claiming_no_mail_arrived(self):
        findings = check_camp_coverage(self.KIDS, [], user='u@e.com',
                                      activity_match_fix=True)
        assert 'no emails about it have come through' not in findings[0].message
        assert 'reached a briefing' in findings[0].message

    def test_off_is_byte_identical(self):
        a = check_camp_coverage(self.KIDS, [], user='u@e.com')
        b = check_camp_coverage(self.KIDS, [], user='u@e.com',
                                activity_match_fix=False)
        assert [f.message for f in a] == [f.message for f in b]
        assert 'no emails about it have come through' in a[0].message

    def test_camp_shape_is_what_splits_the_two(self):
        assert activity_is_camp_shaped('Camp Cory')
        assert activity_is_camp_shaped('summer campers')
        assert not activity_is_camp_shaped('Milton Eagles Football')
        assert not activity_is_camp_shaped('Kappa Delta')


# ---------------------------------------------------------------------------
# who gets swept
# ---------------------------------------------------------------------------

class TestTargets:
    class DB(FakeDB):
        FINDINGS = [
            {'check_id': 'camp_coverage_missing',
             'user_email': 'linz@example.com',
             'message': 'Kingsley is signed up for "Kappa Delta", but no '
                        'emails about it have come through.'},
            {'check_id': 'camp_coverage_missing',
             'user_email': 'carissa@example.com',
             'message': 'Aria does "Robotics", and nothing about it has '
                        'reached a briefing yet.'},
            {'check_id': 'title_truncated',
             'user_email': 'linz@example.com',
             'message': 'A title was cut off mid-word.'},
        ]

        def __init__(self, days=12):
            super().__init__()
            self._days = days

        def get_recent_qa_findings(self, hours=30):
            return [dict(f) for f in self.FINDINGS]

        def get_finding_sighting_history(self, fps):
            return {fp: {'days': self._days} for fp in fps}

        def get_coverage_acks(self, lookback_days=None):
            return {}

    def test_both_message_wordings_are_understood(self):
        targets = cs.sweep_targets(self.DB())
        pairs = {(t['kid'], t['activity']) for t in targets}
        assert pairs == {('Kingsley', 'Kappa Delta'), ('Aria', 'Robotics')}

    def test_other_check_ids_are_left_alone(self):
        assert all(t['activity'] != 'A title was cut off mid-word.'
                   for t in cs.sweep_targets(self.DB()))

    def test_fresh_findings_are_not_swept(self):
        assert cs.sweep_targets(self.DB(days=1)) == []

    def test_min_days_is_settable_for_the_first_run(self, monkeypatch):
        monkeypatch.setenv('COVERAGE_SWEEP_MIN_DAYS', '0')
        assert len(cs.sweep_targets(self.DB(days=1))) == 2

    def test_accounts_env_can_only_narrow(self, monkeypatch):
        monkeypatch.setenv('COVERAGE_SWEEP_ACCOUNTS', 'carissa@example.com')
        targets = cs.sweep_targets(self.DB())
        assert [t['user_email'] for t in targets] == ['carissa@example.com']

    def test_an_unnameable_finding_is_never_acted_on(self):
        assert cs.parse_coverage_finding(
            {'message': 'something vague happened'}) is None


# ---------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------

class TestReport:
    def test_zero_result_sweep_does_not_email_the_founder(self, monkeypatch):
        monkeypatch.setattr(
            cs, 'run_sweep',
            lambda db, **kwargs: {
                'cards': [], 'skipped': '', 'executed': True,
                'budget': {'calls': 0, 'max_calls': 50},
            })
        sent = []

        result = cs.send_coverage_sweep(
            object(), send_fn=lambda subject, body: sent.append(subject))

        assert result['sent'] is False
        assert sent == []

    def test_a_refusal_says_so_and_promises_a_retry(self):
        subject, text = cs.build_report(
            {'cards': [], 'skipped': 'it is 11:30 UTC, a send window',
             'executed': False}, now_utc=BUSY)
        assert 'quiet hour' in subject
        assert 'Nothing changed' in text
        # The helper's reason is written in UTC for a cron log; she reads her
        # own clock, so it must not be echoed into the mail.
        assert 'UTC' not in text
        assert 'ET' in text

    def test_the_allowed_band_follows_daylight_saving(self):
        assert cs._quiet_band_et(datetime(2026, 8, 26, 11, 30)) \
            == 'between 10 pm and 4 am ET'
        assert cs._quiet_band_et(datetime(2026, 12, 26, 11, 30)) \
            == 'between 9 pm and 3 am ET'

    def test_dry_run_says_it_changed_nothing(self):
        result = {'cards': [{'user_email': 'mom@example.com', 'kid': 'Aria',
                             'activity': 'tennis', 'verdict': 'absent',
                             'action': 'ack', 'generic': True,
                             'acted': False}],
                  'skipped': '', 'executed': False, 'budget': {'calls': 3}}
        subject, text = cs.build_report(result, now_utc=QUIET)
        assert 'no matching mail found' in subject
        assert 'READ-ONLY CHECK' in text
        assert 'No changes were made' in text

    def test_matching_mail_requires_delivery_review(self):
        result = {'cards': [
            {'user_email': 'indigo@example.com', 'kid': 'Makhai',
             'activity': 'Milton Eagles Football',
             'verdict': 'found_and_dropped', 'action': 'report',
             'senders': ['coach@miltoneagles.org'], 'n_matches': 4,
             'acted': False}],
            'skipped': '', 'executed': True, 'budget': {'calls': 9}}
        subject, text = cs.build_report(result, now_utc=QUIET)
        assert 'matching mail found for 1' in subject
        assert 'does not establish' in text
        assert 'coach@miltoneagles.org' in text

    def test_the_clock_she_reads_is_eastern(self):
        _, text = cs.build_report({'cards': [], 'skipped': '',
                                   'executed': False, 'budget': {}},
                                  now_utc=datetime(2026, 8, 27, 6, 20))
        assert 'ET' in text
        assert '2:20 AM' in text
        assert 'UTC' not in text


class TestDefaultAdapterContract:
    def test_calls_real_auth_signature_with_one_argument(self, monkeypatch):
        from unittest.mock import create_autospec, Mock
        import auth
        import main

        credentials = object()
        client = object()
        get_credentials = create_autospec(auth.get_user_credentials,
                                          return_value=credentials)
        build = Mock(return_value=client)
        monkeypatch.setattr(auth, 'get_user_credentials', get_credentials)
        monkeypatch.setattr(main, '_build_gmail_client_from_creds', build)

        assert cs._gmail_for(FakeDB(), 7) is client
        get_credentials.assert_called_once_with(7)
        build.assert_called_once_with(credentials)

    @pytest.mark.parametrize('credentials,expected', [(None, 'no_inbox'),
                                                    (TypeError('bad adapter'), 'checker_failed')])
    def test_absent_credentials_and_checker_errors_are_distinct(self, monkeypatch,
                                                               credentials, expected):
        import auth
        from unittest.mock import create_autospec
        stub = create_autospec(auth.get_user_credentials)
        if isinstance(credentials, Exception):
            stub.side_effect = credentials
        else:
            stub.return_value = credentials
        monkeypatch.setattr(auth, 'get_user_credentials', stub)
        db = FakeDB()
        cards = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), execute=True)
        assert cards[0]['verdict'] == expected
        assert not cards[0]['acted']
        assert not db.acks


def _gmail_stub(listing, metadata):
    from unittest.mock import Mock
    client = Mock()
    messages = client.service.users.return_value.messages.return_value
    messages.list.return_value.execute.return_value = listing
    messages.get.return_value.execute.side_effect = metadata
    return client


class TestIncompleteChecks:
    @pytest.mark.parametrize('listing,metadata,max_calls', [
        ({'messages': [{'id': 'a'}]}, [RuntimeError('metadata failed')], 10),
        ({'messages': [{'id': 'a'}, {'id': 'b'}]}, [{'snippet': 'unrelated'}], 2),
        ({'messages': [], 'nextPageToken': 'more'}, [], 10),
    ])
    def test_partial_default_search_never_records_absence(self, listing, metadata, max_calls):
        db = FakeDB()
        cards = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(max_calls=max_calls), execute=True,
                              gmail_client=_gmail_stub(listing, metadata))
        assert cards[0]['verdict'] == 'search_incomplete'
        assert cards[0]['acted'] is False
        assert db.acks == []
        assert db.forgotten == []

    def test_search_error_is_not_absence(self):
        def fail(*args):
            raise RuntimeError('Gmail failed')
        db = FakeDB()
        card, = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), execute=True, search_runner=fail)
        assert card['verdict'] == 'search_failed'
        assert db.acks == []

    def test_zero_row_clear_is_not_a_change(self, monkeypatch):
        db = FakeDB(processed={'g1'})
        monkeypatch.setattr(db, 'forget_processed_email_ids', lambda *args: 0)
        card, = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), execute=True,
                              search_runner=_runner([_msg('g1', 'coach@test.com', 'tennis')]))
        assert card['acted'] is False

    def test_failed_ack_does_not_claim_alert_stopped(self, monkeypatch):
        db = FakeDB()
        monkeypatch.setattr(db, 'record_coverage_ack', lambda *args, **kwargs: False)
        card, = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), execute=True, search_runner=_runner([]))
        assert card['acted'] is False
        assert 'stops repeating' not in card['note']


class TestHonestReport:
    @staticmethod
    def result(verdicts, execute=False):
        return {'cards': [dict(_target(f'Kid{i}', f'Activity{i}'), verdict=v,
                               acted=False, n_matches=1, action='report')
                          for i, v in enumerate(verdicts)],
                'executed': execute, 'budget': {'calls': 5, 'max_calls': 120}}

    @pytest.mark.parametrize('verdicts', [('checker_failed', 'checker_failed'),
                                         ('absent', 'search_failed'),
                                         ('found_and_ingested', 'not_checked')])
    def test_incomplete_checks_lead_and_group_inbox(self, verdicts):
        subject, text = cs.build_report(self.result(verdicts))
        assert 'incomplete' in subject.lower()
        assert 'nothing to report' not in subject
        assert text.count('mom@example.com') == 1
        assert 'Kid0' in text and 'Kid1' in text
        assert 'Turn the switch on' not in text
        assert 'Gmail requests: 5' in text
        assert "messages' worth" not in text
        assert 'Next step:' in text

    def test_execute_permission_does_not_claim_changes(self):
        _, text = cs.build_report(self.result(['no_inbox'], execute=True))
        assert 'I made the changes' not in text
        assert 'No changes were made' in text

    def test_processed_mail_does_not_prove_a_missing_briefing(self):
        subject, text = cs.build_report(self.result(['found_and_ingested']))
        assert 'MAIL IS ACTUALLY MISSING' not in text
        assert 'got nothing out of it' not in text
        assert '1 real' not in subject
        assert 'does not establish' in text

    def test_html_groups_and_escapes_untrusted_fields(self):
        result = self.result(['checker_failed', 'checker_failed'])
        result['cards'][0]['activity'] = '<script>alert(1)</script>'
        _, text = cs.build_report(result)
        html = cs._render_html(text)
        assert html.count('mom@example.com') == 1
        assert '<script>' not in html
        assert '&lt;script&gt;' in html

    def test_false_send_result_is_not_reported_sent(self, monkeypatch):
        monkeypatch.setattr(cs, 'run_sweep', lambda *args, **kwargs: self.result(['no_inbox']))
        assert cs.send_coverage_sweep(FakeDB(), send_fn=lambda *args: False)['sent'] is False

    def test_default_sender_false_result_is_not_reported_sent(self, monkeypatch):
        import email_service
        monkeypatch.setattr(cs, 'run_sweep', lambda *args, **kwargs: self.result(['no_inbox']))
        monkeypatch.setattr(email_service, 'send_email', lambda *args: False)
        assert cs.send_coverage_sweep(FakeDB())['sent'] is False


class TestIncompleteEvidence:
    def test_body_search_candidates_without_metadata_match_are_not_absent(self):
        db = FakeDB()
        card, = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), execute=True,
                              search_runner=_runner([_msg('g1', 'school@test.com', 'Newsletter')]))
        assert card['verdict'] == 'search_incomplete'
        assert not db.acks

    @pytest.mark.parametrize('method', ['get_capture_log_for_user', 'is_email_processed'])
    def test_failed_history_read_is_not_clean_unseen_result(self, monkeypatch, method):
        db = FakeDB()
        def fail(*args, **kwargs):
            raise RuntimeError('database unavailable')
        monkeypatch.setattr(db, method, fail)
        card, = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), execute=True,
                              search_runner=_runner([_msg('g1', 'coach@test.com', 'tennis')]))
        assert card['verdict'] == 'checker_failed'
        assert not db.acks and not db.forgotten

    def test_failed_account_read_is_not_missing_account(self, monkeypatch):
        def fail(*args):
            raise RuntimeError('database unavailable')
        db = FakeDB()
        monkeypatch.setattr(db, 'get_user_by_email', fail)
        card, = cs.sweep_user(db, 'mom@example.com', [_target('Aria', 'tennis')],
                              cs.Budget(), search_runner=_runner([]))
        assert card['verdict'] == 'checker_failed'


@pytest.mark.parametrize('execute_arg', [True, None])
def test_legacy_execution_flag_and_argument_cannot_enable_mutations(monkeypatch, execute_arg):
    monkeypatch.setenv('COVERAGE_SWEEP_EXECUTE', 'true')
    db = FakeDB(processed={'g1'})
    result = cs.run_sweep(db, targets=[_target('Aria', 'tennis'),
                                     _target('Aria', 'chess')],
                           execute=execute_arg, now_utc=QUIET,
                           search_runner=_runner([_msg('g1', 'coach@example.com', 'tennis')]))
    assert result['executed'] is False
    assert all(card['acted'] is False and card['action'] == 'report'
               for card in result['cards'])
    assert db.acks == [] and db.forgotten == []
    _, text = cs.build_report(result)
    assert 'READ-ONLY CHECK' in text
    assert 'No changes were made.' in text
    assert 'next scan' not in text.lower()
    assert 'turn the switch' not in text.lower()


def _web_function(name):
    """Compile the actual route/tick without starting the web service."""
    import ast
    from pathlib import Path
    tree = ast.parse((Path(__file__).resolve().parents[1] / 'web_server.py').read_text())
    node = next(node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == name)
    node.decorator_list = []
    return compile(ast.Module(body=[node], type_ignores=[]), 'web_server.py', 'exec')


@pytest.mark.parametrize('token', ['', 'explicit-run-token'])
def test_automatic_tick_keeps_failed_check_diagnostics_without_email(monkeypatch, token, capsys):
    import email_service
    monkeypatch.setattr(cs, 'pending_run_now_token', lambda: token)
    monkeypatch.setattr(cs, 'coverage_sweep_enabled', lambda: True)
    monkeypatch.setattr(cs, '_quiet_window', lambda *args: (True, 'quiet'))
    monkeypatch.setattr(cs, 'consume_run_now', lambda *args: True)
    monkeypatch.setattr(cs, 'claim_today', lambda: True)
    checks = []
    def run(*args, **kwargs):
        checks.append(kwargs)
        return TestHonestReport.result(['checker_failed'])
    monkeypatch.setattr(cs, 'run_sweep', run)
    sent = []
    monkeypatch.setattr(email_service, 'send_email', lambda *args, **kwargs: sent.append(args))
    scope = {'Database': FakeDB, 'datetime': datetime}
    exec(_web_function('_coverage_sweep_tick'), scope)
    scope['_coverage_sweep_tick']()
    assert len(checks) == 1
    assert sent == []
    assert 'Activity check incomplete' in capsys.readouterr().out


def test_explicit_report_request_can_still_email_failed_check(monkeypatch):
    monkeypatch.setattr(cs, 'run_sweep', lambda *args, **kwargs:
                        TestHonestReport.result(['checker_failed']))
    sent = []
    result = cs.send_coverage_sweep(FakeDB(), send_fn=lambda *args: sent.append(args))
    assert result['sent'] is True
    assert len(sent) == 1
    assert 'incomplete' in sent[0][0]
    assert result['cards'][0]['verdict'] == 'checker_failed'


def test_manual_route_cannot_promise_execution(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    monkeypatch.setenv('COVERAGE_SWEEP_EXECUTE', 'true')
    starts = []
    class Thread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
        def start(self):
            starts.append(self.kwargs)
    scope = {'Database': FakeDB, 'datetime': datetime, 'os': os,
             'request': SimpleNamespace(args={'key': 'test-admin-key', 'run': '1',
                                             'execute': '1'}),
             'threading': SimpleNamespace(Thread=Thread)}
    exec(_web_function('_admin_key_matches'), scope)
    exec(_web_function('admin_coverage_sweep'), scope)
    payload, status = scope['admin_coverage_sweep']()
    assert status == 200
    assert payload['will_act'] is False
    assert 'read-only' in payload['note'].lower()
    assert len(starts) == 1
