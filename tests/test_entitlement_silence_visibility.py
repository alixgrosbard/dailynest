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
    monkeypatch.delenv('MORNING_REPORT_ENABLED', raising=False)


def _on(monkeypatch):
    """Both switches the QA half needs. The roll-up half only needs the
    first; the QA suppression additionally requires that the email carrying
    the roll-up is really sending (see TestSuppressionRequiresTheRollUp)."""
    monkeypatch.setenv('ENTITLEMENT_SILENCE_VISIBILITY', '1')
    monkeypatch.setenv('MORNING_REPORT_ENABLED', '1')


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------

class _ReportDB:
    """Only the accessors build_morning_report touches (mirrors the fake in
    tests/test_morning_report.py) plus the three entitlement reads."""

    def __init__(self, events=None, warned=()):
        self._events = events or []
        self._warned = set(warned)
        self.evidence_calls = []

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

    def entitlement_warning_evidence(self, user_id, household_id=None):
        self.evidence_calls.append((user_id, household_id))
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
            warned={'u1'})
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
                       warned={'u1'})
        blob = '\n'.join(entitlement_gate_lines(
            entitlement_gate_state(db, today=_date())))
        assert 'becky: withheld, trial expired, warned 2026-08-01' in blob
        assert 'NEVER WARNED' not in blob

    def test_interlock_overrides_get_their_own_line(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[_override_event('u9', 'meg@example.com')])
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
                    _skip_event('u1', 'becky@example.com', day=YESTERDAY)])
        state = entitlement_gate_state(db, today=_date())
        assert len(state['skipped']) == 1

    def test_a_quiet_day_renders_no_section_at_all(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[])
        assert entitlement_gate_lines(entitlement_gate_state(
            db, today=_date())) == []

    def test_the_window_spans_yesterday_and_today(self, monkeypatch):
        """Evening sends fire ~23:00 UTC yesterday and morning sends land
        after this report goes out; 'yesterday only' would under-report."""
        _on(monkeypatch)
        db = _ReportDB(
            events=[_skip_event('u1', 'a@e.com', day=YESTERDAY),
                    _skip_event('u2', 'b@e.com', day=TODAY),
                    _skip_event('u3', 'c@e.com', day='2026-08-04')])
        state = entitlement_gate_state(db, today=_date())
        assert {e['email'] for e in state['skipped']} == {'a@e.com', 'b@e.com'}

    def test_long_lists_collapse(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event(f'u{i}', f'p{i}@e.com')
                               for i in range(20)])
        blob = '\n'.join(entitlement_gate_lines(
            entitlement_gate_state(db, today=_date())))
        assert '...and 5 more.' in blob


class TestTheLoudSignalIsTheDefectNotTheCalendar:
    """The first draft made the SUBJECT loud on "the first day the gate ever
    fired". That was wrong twice: off by one (it fired two mornings running,
    because the count was taken strictly before the window's first day), and
    already spent (prod holds ~77 skip rows from the incident, so the
    counter can never be zero again and the loud path was dead on arrival).

    The loud signal is now the CONDITION: a customer cut off with no warning
    on record. True today, names the actual defect, and self-extinguishing."""

    def _build(self, db, tmp_path):
        return build_morning_report(
            db, notion_client=None, today_iso=TODAY,
            needs_founder_path=str(tmp_path / 'none.md'),
            repeat_offenders_path=str(tmp_path / 'ro.md'))

    def test_an_unwarned_cutoff_takes_the_subject_line(self, monkeypatch,
                                                      tmp_path):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com'),
                               _skip_event('u2', 'jordan@e.com')])
        subject, _html, text = self._build(db, tmp_path)
        assert subject == ('Morning QA - 2 customers cut off with no warning '
                           f'({TODAY})')
        assert 'DIGESTS WITHHELD (ENTITLEMENT GATE)' in text

    def test_one_unwarned_cutoff_reads_singular(self, monkeypatch, tmp_path):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com')])
        subject, _html, text = self._build(db, tmp_path)
        assert '1 customer cut off with no warning' in subject
        assert '1 of them was NEVER warned' in text

    def test_a_properly_warned_cutoff_is_a_body_line_not_a_subject(
            self, monkeypatch, tmp_path):
        """Policy working. She gets the section, not an alarm."""
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com')],
                       warned={'u1'})
        subject, _html, text = self._build(db, tmp_path)
        assert 'cut off with no warning' not in subject
        assert subject.startswith('Morning QA - all clear')
        assert 'DIGESTS WITHHELD (ENTITLEMENT GATE)' in text
        assert 'becky: withheld, trial expired, warned' in text

    def test_it_still_fires_when_the_gate_has_a_long_history(self,
                                                             monkeypatch,
                                                             tmp_path):
        """The regression that killed the first design: prod already has ~77
        of these rows. Age of the problem must not silence the alarm."""
        _on(monkeypatch)
        old = [_skip_event(f'o{i}', f'o{i}@e.com', day='2026-08-05')
               for i in range(11)]
        db = _ReportDB(events=old + [_skip_event('u1', 'becky@e.com')])
        subject, _html, _text = self._build(db, tmp_path)
        assert '1 customer cut off with no warning' in subject

    def test_it_fires_on_two_consecutive_mornings_only_if_still_true(
            self, monkeypatch, tmp_path):
        """Day 2 with the same account still unwarned SHOULD still be loud
        (the defect is still live); day 2 after she was warned should not."""
        _on(monkeypatch)
        events = [_skip_event('u1', 'becky@e.com', day=YESTERDAY),
                  _skip_event('u1', 'becky@e.com', day=TODAY)]
        assert 'cut off with no warning' in self._build(
            _ReportDB(events=events), tmp_path)[0]
        assert 'cut off with no warning' not in self._build(
            _ReportDB(events=events, warned={'u1'}), tmp_path)[0]

    def test_overrides_alone_never_take_the_subject(self, monkeypatch,
                                                    tmp_path):
        """The interlock working is good news, not an alarm."""
        _on(monkeypatch)
        db = _ReportDB(events=[_override_event('u9', 'meg@e.com')])
        subject, _html, text = self._build(db, tmp_path)
        assert subject.startswith('Morning QA - all clear')
        assert 'Sent anyway (interlock)' in text


class TestOneDefinitionOfWarned:
    """entitlement.py claims the roll-up and the interlock cannot disagree
    about who was warned. That claim was FALSE in the first cut: the roll-up
    called warning_evidence with no household_id, so it read a different row
    set than the decision it was reporting on."""

    def test_the_roll_up_passes_the_household_the_gate_used(self, monkeypatch):
        _on(monkeypatch)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com', hh='h_42')])
        entitlement_gate_state(db, today=_date())
        assert db.evidence_calls == [('u1', 'h_42')]

    def test_a_detail_with_no_household_degrades_to_the_user_read(self,
                                                                  monkeypatch):
        _on(monkeypatch)
        ev = _skip_event('u1', 'becky@e.com')
        ev['detail'] = 'reason=not_entitled'      # no household= token
        db = _ReportDB(events=[ev])
        entitlement_gate_state(db, today=_date())
        assert db.evidence_calls == [('u1', None)]


class TestReportFailsOpen:
    def test_a_db_without_the_new_methods_renders_nothing(self, monkeypatch):
        _on(monkeypatch)

        class _Old:
            pass
        assert entitlement_gate_state(_Old(), today=_date()) == {
            'skipped': [], 'overrides': []}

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
        db = _Boom(events=[_skip_event('u1', 'becky@e.com')])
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
                    _override_event('u2', 'jordan@e.com')])
        clean = _ReportDB(events=[])
        assert self._build(loaded, tmp_path) == self._build(clean, tmp_path)

    def test_and_the_same_pair_DIFFERS_once_the_flag_is_on(self, monkeypatch,
                                                           tmp_path):
        """The guard on the guard: if the two builds above were identical for
        some unrelated reason, this would pass too and the test would prove
        nothing."""
        _on(monkeypatch)
        loaded = _ReportDB(
            events=[_skip_event('u1', 'becky@e.com'),
                    _override_event('u2', 'jordan@e.com')])
        clean = _ReportDB(events=[])
        assert self._build(loaded, tmp_path) != self._build(clean, tmp_path)

    def test_gate_state_is_empty_with_the_flag_off(self):
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com')])
        assert entitlement_gate_state(db, today=_date()) == {
            'skipped': [], 'overrides': []}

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

    def test_warning_evidence_shape(self, real_db):
        assert real_db.entitlement_warning_evidence('nobody') == {
            'warned': False, 'at': None, 'email': None}


class TestSuppressionRequiresTheRollUpToActuallySend:
    """The coupling made TRUE rather than asserted in a comment.

    Removing a gated account from the nightly mystery list is only safe
    because the morning roll-up names it instead. MORNING_REPORT_ENABLED
    gates that email's SEND, it lives in prod, and until 2026-08-07 it was
    not in _KNOWN_FLAGS at all — an unverifiable switch that several things
    now depend on. digest_qa reads it directly, so the suppression cannot
    outlive the alert."""

    def _db(self):
        return _QaDB(users=[_gated_user()], digests={'g1': []},
                     skipped={'g1'})

    def test_visibility_on_but_the_morning_email_dark_keeps_reporting(
            self, monkeypatch):
        monkeypatch.setenv('ENTITLEMENT_SILENCE_VISIBILITY', '1')
        monkeypatch.delenv('MORNING_REPORT_ENABLED', raising=False)
        summary, body = _qa_run(self._db())
        assert summary['skipped_stale'] == 1
        assert summary['sent'] is True
        assert 'cutoff' in body.lower()
        assert 'never' in body.lower()

    def test_morning_email_on_but_visibility_off_keeps_reporting(
            self, monkeypatch):
        monkeypatch.setenv('MORNING_REPORT_ENABLED', '1')
        monkeypatch.delenv('ENTITLEMENT_SILENCE_VISIBILITY', raising=False)
        assert _qa_run(self._db())[0]['skipped_stale'] == 1

    def test_both_on_suppresses(self, monkeypatch):
        _on(monkeypatch)
        assert _qa_run(self._db())[0]['skipped_stale'] == 0

    def test_the_roll_up_is_NOT_held_hostage_to_the_send_flag(self,
                                                              monkeypatch):
        """Only the suppression is chained. The roll-up half is harmless on
        its own — if it renders into an email nobody sends, nothing is lost;
        holding it back would be the strictly worse direction."""
        monkeypatch.setenv('ENTITLEMENT_SILENCE_VISIBILITY', '1')
        monkeypatch.delenv('MORNING_REPORT_ENABLED', raising=False)
        db = _ReportDB(events=[_skip_event('u1', 'becky@e.com')])
        assert entitlement_gate_state(db, today=_date())['skipped']

    @pytest.mark.parametrize('raw,expected', [
        ('1', True), ('true', True), ('YES', True), ('on', True),
        ('0', False), ('', False), ('y', False), ('enabled', False),
    ])
    def test_send_flag_parsing_matches_the_scheduler_tick(self, monkeypatch,
                                                          raw, expected):
        """Same vocabulary as web_server._morning_qa_report_tick. 'y' and
        'enabled' read as OFF in both places, which is the safe direction
        here (keep reporting)."""
        from digest_qa import _morning_report_sending
        monkeypatch.setenv('MORNING_REPORT_ENABLED', raw)
        assert _morning_report_sending() is expected


class TestDigestQaKnowsAboutTheGate:
    def test_a_gated_stale_account_is_tracked_without_email_with_flag_off(self):
        """Ordinary staleness stays tracked without a founder action email."""
        db = _QaDB(users=[_gated_user()],
                   digests={'g1': [{'digest_content': '<html>x</html>',
                                    'sent_at': '2026-07-29 11:00:00'}]},
                   skipped={'g1'})
        summary, body = _qa_run(db)
        assert summary['skipped_stale'] == 1
        assert summary['sent'] is False
        assert body == ''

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

    def test_an_ungated_stale_account_is_tracked_without_email(self, monkeypatch):
        """An unexplained ordinary silence stays in the QA summary."""
        _on(monkeypatch)
        db = _QaDB(users=[_gated_user('s1', 'silent@example.com')],
                   digests={'s1': [{'digest_content': '<html>x</html>',
                                    'sent_at': '2026-07-20 11:00:00'}]},
                   skipped=set())
        summary, body = _qa_run(db)
        assert summary['skipped_stale'] == 1
        assert summary['sent'] is False
        assert body == ''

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
