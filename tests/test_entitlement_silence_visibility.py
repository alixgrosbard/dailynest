"""ENTITLEMENT_SILENCE_VISIBILITY (2026-08-07) — the two reporting halves of
the eleven-account incident.

The entitlement gate stopped eleven customers' digests for seven days and
the only trace was a digest_quality_events row. Two consequences, one flag:

  (b) THE FOUNDER WAS NEVER TOLD. morning_report grows a DIGESTS WITHHELD
      roll-up: one section, one line per account, loud in the SUBJECT the
      first time the gate ever fires and a few lines every day after. Not
      per-skip — 7 days x 11 accounts would have been 77 emails, which is
      the failure mode, not the fix.

  (c) THE NIGHTLY QA REPORT SHOWED THEM AS MYSTERIES. They appeared under
      "No digest sent recently (worth checking why)" because digest_qa did
      not know the gate existed — one policy rendered as eleven anomalies,
      which trains the reader to skim the section. Fixed by EXTENDING
      6dae1e3's known-silence-reason list, not by a parallel mechanism.

Both halves sit behind ONE flag on purpose: suppressing the QA mysteries
while the roll-up stayed dark would be strictly worse than the incident.

The differential test below does not CLAIM flag-OFF is byte-identical (a
false claim of that has shipped here before) — it renders the real report
twice, with and without the events present, and diffs subject/html/text.
"""

import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import entitlement
from digest_qa import _known_silence_reason, run_digest_qa
from morning_report import (build_morning_report, entitlement_gate_lines,
                            entitlement_gate_state)

TODAY = '2026-08-07'
YESTERDAY = '2026-08-06'


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv('ENTITLEMENT_SILENCE_VISIBILITY', raising=False)


def _on(monkeypatch):
    monkeypatch.setenv('ENTITLEMENT_SILENCE_VISIBILITY', '1')


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------

class _ReportDB:
    """Only the accessors build_morning_report touches (mirrors the fake in
    tests/test_morning_report.py) plus the three entitlement reads."""

    def __init__(self, events=None, warned=(), history_before=0):
        self._events = events or []
        self._warned = set(warned)
        self._history_before = history_before

    # -- morning report core --
    def get_recent_qa_findings(self, hours=30):
        return []

    def gate_day_stats(self, day):
        return None

    def quality_events_summary(self, s, e):
        return {'held': 0, 'auto_fixed': 0, 'hidden': 0, 'flagged': 0,
                'flagged_by_type': {}, 'auto_fixed_by_type': {}}

    def _connection(self):
        raise RuntimeError('no db')

    # -- entitlement roll-up --
    def get_quality_events_for_days(self, days, kinds):
        return [e for e in self._events
                if e['kind'] in kinds and e['created_at'][:10] in days]

    def count_quality_events_before(self, day_iso, kinds):
        return self._history_before

    def entitlement_warning_evidence(self, user_id, household_id=None):
        if user_id in self._warned:
            return {'warned': True, 'at': '2026-08-01T09:00:00',
                    'email': user_id}
        return {'warned': False, 'at': None, 'email': None}


def _skip_event(uid, email, hh='h_1', day=TODAY):
    return {'user_id': uid, 'user_email': email,
            'kind': entitlement.SKIP_KIND, 'severity': 'info',
            'detail': f'household={hh} reason=not_entitled (trial ended)',
            'created_at': f'{day} 11:02:00'}


def _override_event(uid, email, hh='h_2', day=TODAY):
    return {'user_id': uid, 'user_email': email,
            'kind': entitlement.OVERRIDE_KIND, 'severity': 'warning',
            'detail': f'household={hh} reason=not_entitled_but_never_warned',
            'created_at': f'{day} 11:02:00'}


# --------------------------------------------------------------------------
# (b) THE FOUNDER ALERT — one roll-up a day, naming the accounts
# --------------------------------------------------------------------------

class TestFounderRollUp:
    def test_it_names_every_account_and_says_who_was_never_warned(
            self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(
            events=[_skip_event('u1', 'becky@example.com'),
                    _skip_event('u2', 'jordan@example.com'),
                    _skip_event('u3', 'rachel@example.com')],
            warned={'u1'}, history_before=40)
        lines = entitlement_gate_lines(entitlement_gate_state(db, today=_date()))
        blob = '\n'.join(lines)
        assert 'DIGESTS WITHHELD (ENTITLEMENT GATE)' in lines[0]
        assert '3 accounts got no digest' in blob
        assert '2 of them were NEVER warned' in blob
        for who in ('becky', 'jordan', 'rachel'):
            assert who in blob
        assert 'withheld, trial expired' in blob

    def test_a_warned_account_reads_as_warned_not_as_a_mystery(self,
                                                               monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@example.com')],
                       warned={'u1'}, history_before=40)
        blob = '\n'.join(entitlement_gate_lines(
            entitlement_gate_state(db, today=_date())))
        assert 'becky: withheld, trial expired, warned 2026-08-01' in blob
        assert 'NEVER WARNED' not in blob

    def test_interlock_overrides_get_their_own_line(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[_override_event('u9', 'meg@example.com')],
                       history_before=40)
        blob = '\n'.join(entitlement_gate_lines(
            entitlement_gate_state(db, today=_date())))
        assert 'Sent anyway (interlock): 1 account' in blob
        assert 'meg: unentitled, never warned, kept sending' in blob

    def test_one_line_per_account_not_one_per_skip(self, monkeypatch):
        """The same account skipped yesterday AND today is ONE line. 77
        entries for 11 accounts is the noise this replaces."""
        _on(monkeypatch)
        db = _ReportDB(
            events=[_skip_event('u1', 'becky@example.com', day=TODAY),
                    _skip_event('u1', 'becky@example.com', day=YESTERDAY)],
            history_before=40)
        state = entitlement_gate_state(db, today=_date())
        assert len(state['skipped']) == 1

    def test_a_quiet_day_renders_no_section_at_all(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[], history_before=40)
        assert entitlement_gate_lines(entitlement_gate_state(
            db, today=_date())) == []

    def test_the_window_spans_yesterday_and_today(self, monkeypatch):
        """Evening sends fire ~23:00 UTC yesterday and morning sends land
        after this report goes out; 'yesterday only' would under-report."""
        _on(monkeypatch)
        db = _ReportDB(
            events=[_skip_event('u1', 'a@e.com', day=YESTERDAY),
                    _skip_event('u2', 'b@e.com', day=TODAY),
                    _skip_event('u3', 'c@e.com', day='2026-08-04')],
            history_before=40)
        state = entitlement_gate_state(db, today=_date())
        assert {e['email'] for e in state['skipped']} == {'a@e.com', 'b@e.com'}

    def test_long_lists_collapse(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event(f'u{i}', f'p{i}@e.com')
                               for i in range(20)], history_before=40)
        blob = '\n'.join(entitlement_gate_lines(
            entitlement_gate_state(db, today=_date())))
        assert '...and 5 more.' in blob


class TestFirstFireIsLoud:
    def test_first_fire_takes_the_subject_line(self, monkeypatch, tmp_path):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com'),
                               _skip_event('u2', 'jordan@e.com')],
                       history_before=0)
        subject, _html, text = build_morning_report(
            db, notion_client=None, today_iso=TODAY,
            needs_founder_path=str(tmp_path / 'none.md'),
            repeat_offenders_path=str(tmp_path / 'ro.md'))
        assert 'FIRST FIRE: entitlement gate withheld 2 digests' in subject
        assert 'FIRST FIRE - this gate has never stopped a digest' in text

    def test_steady_state_is_a_line_not_a_subject(self, monkeypatch, tmp_path):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com')],
                       history_before=40)
        subject, _html, text = build_morning_report(
            db, notion_client=None, today_iso=TODAY,
            needs_founder_path=str(tmp_path / 'none.md'),
            repeat_offenders_path=str(tmp_path / 'ro.md'))
        assert 'FIRST FIRE' not in subject
        assert subject.startswith('Morning QA - all clear')
        assert 'DIGESTS WITHHELD (ENTITLEMENT GATE)' in text
        assert 'becky' in text


class TestReportFailsOpen:
    def test_a_db_without_the_new_methods_renders_nothing(self, monkeypatch):
        _on(monkeypatch)

        class _Old:
            pass
        assert entitlement_gate_state(_Old(), today=_date()) == {
            'skipped': [], 'overrides': [], 'first_fire': False}

    def test_an_exploding_read_never_blocks_the_email(self, monkeypatch,
                                                      tmp_path):
        _on(monkeypatch)

        class _Boom(_ReportDB):
            def get_quality_events_for_days(self, days, kinds):
                raise RuntimeError('table gone')
        subject, _html, text = build_morning_report(
            _Boom(), notion_client=None, today_iso=TODAY,
            needs_founder_path=str(tmp_path / 'none.md'),
            repeat_offenders_path=str(tmp_path / 'ro.md'))
        assert subject.startswith('Morning QA')
        assert 'DIGESTS WITHHELD' not in text

    def test_an_unreadable_warning_column_still_lists_the_account(
            self, monkeypatch):
        _on(monkeypatch)

        class _Boom(_ReportDB):
            def entitlement_warning_evidence(self, *a, **k):
                raise RuntimeError('no column')
        db = _Boom(events=[_skip_event('u1', 'becky@e.com')],
                   history_before=40)
        blob = '\n'.join(entitlement_gate_lines(
            entitlement_gate_state(db, today=_date())))
        assert 'becky' in blob and 'NEVER WARNED' in blob


# --------------------------------------------------------------------------
# FLAG OFF IS BYTE-IDENTICAL — the differential test
# --------------------------------------------------------------------------

class TestFlagOffIsByteIdentical:
    def _build(self, db, tmp_path):
        return build_morning_report(
            db, notion_client=None, today_iso=TODAY,
            needs_founder_path=str(tmp_path / 'none.md'),
            repeat_offenders_path=str(tmp_path / 'ro.md'))

    def test_the_rendered_email_is_identical_with_and_without_the_events(
            self, monkeypatch, tmp_path):
        """Flag OFF: the presence of gate telemetry must not move a single
        byte of subject, html or text."""
        loaded = _ReportDB(
            events=[_skip_event('u1', 'becky@e.com'),
                    _override_event('u2', 'jordan@e.com')],
            history_before=0)
        clean = _ReportDB(events=[], history_before=0)
        assert self._build(loaded, tmp_path) == self._build(clean, tmp_path)

    def test_and_the_same_pair_DIFFERS_once_the_flag_is_on(self, monkeypatch,
                                                           tmp_path):
        """The guard on the guard: if the two builds above were identical for
        some unrelated reason, this would pass too and the test would prove
        nothing."""
        _on(monkeypatch)
        loaded = _ReportDB(
            events=[_skip_event('u1', 'becky@e.com'),
                    _override_event('u2', 'jordan@e.com')],
            history_before=0)
        clean = _ReportDB(events=[], history_before=0)
        assert self._build(loaded, tmp_path) != self._build(clean, tmp_path)

    def test_gate_state_is_empty_with_the_flag_off(self):
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com')])
        assert entitlement_gate_state(db, today=_date()) == {
            'skipped': [], 'overrides': [], 'first_fire': False}

    @pytest.mark.parametrize('raw,expected', [
        ('1', True), ('true', True), ('ON', True), ('yes', True),
        ('0', False), ('off', False), ('', False), ('later', False),
    ])
    def test_flag_parsing(self, monkeypatch, raw, expected):
        monkeypatch.setenv('ENTITLEMENT_SILENCE_VISIBILITY', raw)
        assert entitlement.silence_visibility_enabled() is expected


# --------------------------------------------------------------------------
# (c) digest_qa — a gated account is explained, not a mystery
# --------------------------------------------------------------------------

class _QaDB:
    """The staleness harness from tests/test_qa_household_staleness.py plus
    the two entitlement reads."""

    def __init__(self, users, digests, skipped=(), warned=()):
        self._users = users
        self._digests = digests
        self._skipped = set(skipped)
        self._warned = set(warned)

    def get_active_users(self):
        return self._users

    def get_user_digest_history(self, uid, limit=10):
        return self._digests.get(uid, [])[:limit]

    def get_user_children(self, uid):
        return []

    def get_week_ahead_events(self, uid):
        return []

    def get_open_action_items(self, uid, horizon_days=61):
        return []

    def household_is_onboarded(self, household_id):
        return True

    def has_quality_event_since(self, user_id, kind, since):
        return user_id in self._skipped and kind == entitlement.SKIP_KIND

    def entitlement_warning_evidence(self, user_id, household_id=None):
        if user_id in self._warned:
            return {'warned': True, 'at': '2026-08-01T09:00:00', 'email': None}
        return {'warned': False, 'at': None, 'email': None}


NOW = datetime(2026, 8, 7, 12, 0, 0)


def _date():
    return datetime.strptime(TODAY, '%Y-%m-%d').date()


def _qa_run(db):
    captured = {}

    def send_fn(subject, body):
        captured['body'] = body

    summary = run_digest_qa(db, None, send_fn, today_iso=TODAY, now_utc=NOW)
    return summary, captured.get('body', '')


def _gated_user(uid='g1', email='cutoff@example.com'):
    return {'id': uid, 'email': email, 'household_id': 'hg',
            'role': 'primary', 'created_at': '2025-01-01',
            'onboarding_complete': 1}


class TestTheNewQueriesRunAgainstTheRealSchema:
    """The fakes above prove the reporting logic; only a real Database proves
    the SQL parses (a check that has been skipped here before)."""

    @pytest.fixture
    def real_db(self, tmp_path):
        from database import Database
        return Database(db_path=str(tmp_path / 'vis.db'))

    def test_day_scoped_multi_kind_read(self, real_db):
        real_db.log_quality_event(user_id='u1', user_email='a@e.com',
                                  kind=entitlement.SKIP_KIND, detail='x',
                                  severity='info')
        real_db.log_quality_event(user_id='u2', user_email='b@e.com',
                                  kind=entitlement.OVERRIDE_KIND, detail='y',
                                  severity='warning')
        real_db.log_quality_event(user_id='u3', user_email='c@e.com',
                                  kind='held', detail='z')
        today = datetime.utcnow().strftime('%Y-%m-%d')
        rows = real_db.get_quality_events_for_days(
            [today], [entitlement.SKIP_KIND, entitlement.OVERRIDE_KIND])
        assert {r['user_id'] for r in rows} == {'u1', 'u2'}
        assert real_db.get_quality_events_for_days([], ['x']) == []

    def test_first_fire_counter(self, real_db):
        today = datetime.utcnow().strftime('%Y-%m-%d')
        assert real_db.count_quality_events_before(
            today, [entitlement.SKIP_KIND]) == 0
        real_db.log_quality_event(user_id='u1', kind=entitlement.SKIP_KIND)
        # Written today, so still nothing STRICTLY before today.
        assert real_db.count_quality_events_before(
            today, [entitlement.SKIP_KIND]) == 0
        tomorrow = (datetime.utcnow() + __import__('datetime').timedelta(
            days=1)).strftime('%Y-%m-%d')
        assert real_db.count_quality_events_before(
            tomorrow, [entitlement.SKIP_KIND]) == 1

    def test_warning_evidence_shape(self, real_db):
        assert real_db.entitlement_warning_evidence('nobody') == {
            'warned': False, 'at': None, 'email': None}


class TestDigestQaKnowsAboutTheGate:
    def test_a_gated_account_is_an_unexplained_mystery_with_the_flag_off(self):
        """The incident as it reads today: one policy, eleven anomalies."""
        db = _QaDB(users=[_gated_user()],
                   digests={'g1': [{'digest_content': '<html>x</html>',
                                    'sent_at': '2026-07-29 11:00:00'}]},
                   skipped={'g1'})
        summary, body = _qa_run(db)
        assert summary['skipped_stale'] == 1
        assert 'cutoff' in body.lower()

    def test_the_same_account_is_explained_with_the_flag_on(self, monkeypatch):
        _on(monkeypatch)
        db = _QaDB(users=[_gated_user()],
                   digests={'g1': [{'digest_content': '<html>x</html>',
                                    'sent_at': '2026-07-29 11:00:00'}]},
                   skipped={'g1'})
        summary, body = _qa_run(db)
        assert summary['skipped_stale'] == 0
        assert 'cutoff' not in body.lower()

    def test_a_never_sent_gated_account_is_also_explained(self, monkeypatch):
        """The other half of the incident's QA presentation: 'has never
        gotten a digest'."""
        _on(monkeypatch)
        db = _QaDB(users=[_gated_user()], digests={'g1': []}, skipped={'g1'})
        summary, _ = _qa_run(db)
        assert summary['skipped_stale'] == 0

    def test_the_reason_names_whether_she_was_warned(self, monkeypatch):
        _on(monkeypatch)
        db = _QaDB(users=[], digests={}, skipped={'g1'}, warned={'g1'})
        assert _known_silence_reason(_gated_user(), None, TODAY, db=db) == \
            'withheld_trial_expired_warned'
        db2 = _QaDB(users=[], digests={}, skipped={'g1'})
        assert _known_silence_reason(_gated_user(), None, TODAY, db=db2) == \
            'withheld_trial_expired_not_warned'

    def test_an_ungated_silence_is_still_a_mystery(self, monkeypatch):
        """The whole point of the report. A silent account with NO recorded
        gate skip must keep surfacing."""
        _on(monkeypatch)
        db = _QaDB(users=[_gated_user('s1', 'silent@example.com')],
                   digests={'s1': [{'digest_content': '<html>x</html>',
                                    'sent_at': '2026-07-20 11:00:00'}]},
                   skipped=set())
        summary, body = _qa_run(db)
        assert summary['skipped_stale'] == 1
        assert 'silent' in body.lower()

    def test_a_stale_gate_skip_stops_explaining_a_new_silence(self,
                                                              monkeypatch):
        """has_quality_event_since is asked for a 7-day window; an account
        the gate touched months ago is not thereby excused forever."""
        _on(monkeypatch)
        seen = {}

        class _Windowed(_QaDB):
            def has_quality_event_since(self, user_id, kind, since):
                seen['since'] = since
                return False
        db = _Windowed(users=[_gated_user()], digests={'g1': []})
        summary, _ = _qa_run(db)
        assert summary['skipped_stale'] == 1
        assert seen['since'][:10] == '2026-07-31'

    def test_a_failed_evidence_read_keeps_reporting(self, monkeypatch):
        """has_quality_event_since returns None when the read itself broke.
        Only an explicit True is affirmative evidence."""
        _on(monkeypatch)

        class _Broken(_QaDB):
            def has_quality_event_since(self, *a, **k):
                return None
        db = _Broken(users=[_gated_user()], digests={'g1': []})
        summary, body = _qa_run(db)
        assert summary['skipped_stale'] == 1

    def test_an_exploding_read_keeps_reporting(self, monkeypatch):
        _on(monkeypatch)

        class _Boom(_QaDB):
            def has_quality_event_since(self, *a, **k):
                raise RuntimeError('gone')
        db = _Boom(users=[_gated_user()], digests={'g1': []})
        summary, _ = _qa_run(db)
        assert summary['skipped_stale'] == 1

    def test_the_older_known_reasons_still_work(self, monkeypatch):
        """6dae1e3's list is EXTENDED, not replaced."""
        _on(monkeypatch)
        db = _QaDB(users=[], digests={})
        assert _known_silence_reason({'id': 'x', 'pause_until': '2026-08-20'},
                                     None, TODAY, db=db) == 'paused'
        assert _known_silence_reason({'id': 'x', 'preview_until': 'always'},
                                     None, TODAY, db=db) == 'previewing'
