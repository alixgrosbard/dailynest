"""DEDUP_RESURRECT_MACHINE_HIDES — the Aug 14 hidden-row tombstone fix
(defect 1 of docs/handoffs/JUDGE_HIDDEN_ROW_TOMBSTONE_2026-07-30.md).

THE CLASS: storage-time dedup (add_pending_event / add_action_item, exact +
fuzzy stages) matches new arrivals against existing rows regardless of
hidden_at/dismissed_at, so a machine-hidden row (hidden_reason
'judge_relevance') permanently swallowed every future arrival of the same
item. Founder's real shape: "Last Day of Camp Fri Aug 14", judge-hidden on
Jul 28, swallowed on three separate re-sends.

THE DESIGN (parent-decided vs machine-guessed suppression):
  * dismissed_at set        -> dedup keeps suppressing (parent decision, pinned)
  * machine hide (judge_*)  -> dedup hit RESURRECTS the row, flag ON
  * parent-derived reasons  -> keep suppressing (user_undo etc.)
  * user_unhidden_at set    -> row already visible; normal dedup
  * flag OFF (default)      -> byte-identical to today (the swallow), pinned
"""

import sqlite3
import uuid

import pytest


FLAG = 'DEDUP_RESURRECT_MACHINE_HIDES'
USER = 'u1'


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _add_event(db, title, date='2026-08-14', src=None, user=USER, **kw):
    return db.add_pending_event(
        str(uuid.uuid4()), title, date,
        source_email_id=src, user_id=user, **kw)


def _add_action(db, task, deadline=None, src=None, child=None,
                item_type='action', user=USER):
    return db.add_action_item(
        str(uuid.uuid4()), task, user, deadline=deadline,
        child_name=child, source_email_id=src, item_type=item_type)


def _event_row(db, event_id):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM pending_events WHERE event_id = ?",
                         (event_id,)).fetchone()
        return dict(r) if r else None


def _action_row(db, item_id):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM action_items WHERE item_id = ?",
                         (item_id,)).fetchone()
        return dict(r) if r else None


def _hidden_judge_event(db, title='Last Day of Camp - Riverside Day Camp',
                        date='2026-08-14', src='sms-original',
                        reason='judge_relevance'):
    """The founder's exact shape: a stored event the machine then hid."""
    eid = _add_event(db, title, date, src=src)
    assert db.mark_event_hidden(USER, eid, reason)
    row = _event_row(db, eid)
    assert row['hidden_at'] is not None
    return eid


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


# ---------------------------------------------------------------------------
# flag OFF — today's swallow, pinned byte-identical
# ---------------------------------------------------------------------------

class TestFlagOffPinned:
    def test_hidden_event_still_swallows_rearrival(self, temp_db, flag_off):
        eid = _hidden_judge_event(temp_db)
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='sms-resend-1')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is not None
        assert row['hidden_reason'] == 'judge_relevance'
        assert row['resurrected_from'] is None

    def test_hidden_action_still_swallows_rearrival(self, temp_db, flag_off):
        aid = _add_action(temp_db, 'Return completed medication form',
                          deadline='2026-08-03', src='sms-original')
        assert temp_db.mark_action_hidden(USER, aid, 'judge_relevance')
        got = _add_action(temp_db, 'Return completed medication form',
                          deadline='2026-08-03', src='sms-resend-1')
        assert got == aid
        row = _action_row(temp_db, aid)
        assert row['hidden_at'] is not None
        assert row['hidden_reason'] == 'judge_relevance'
        assert row['resurrected_from'] is None


# ---------------------------------------------------------------------------
# flag ON — the founder's shape resurrects
# ---------------------------------------------------------------------------

class TestJudgeHideResurrects:
    def test_hidden_judge_event_resurrects_on_rearrival(self, temp_db,
                                                        flag_on, capsys):
        eid = _hidden_judge_event(temp_db)
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='sms-resend-1')
        assert got == eid                       # still one row (dedup held)
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None         # visible again
        assert row['hidden_reason'] is None     # reason cleared
        assert row['resurrected_from'] == 'judge_relevance'  # audit trail
        out = capsys.readouterr().out
        assert (f"[dedup] resurrected hidden row {eid} "
                f"(was hidden_reason=judge_relevance) on re-arrival") in out

    def test_topic_rematch_child_reason_resurrects(self, temp_db, flag_on):
        eid = _hidden_judge_event(temp_db,
                                  reason='judge_relevance:topic_rematch')
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='em-reminder')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance:topic_rematch'

    def test_resurrection_survives_index_recovery_path(self, temp_db, flag_on,
                                                       monkeypatch):
        # Force the Python similarity pre-check to miss so the INSERT OR
        # IGNORE unique-index recovery path is the stage that dedups — it
        # must resurrect too.
        eid = _hidden_judge_event(temp_db, src='em-1')
        import database as database_module
        monkeypatch.setattr(database_module, '_events_are_similar',
                            lambda *a, **k: False)
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='em-2')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance'

    def test_rescan_drift_stage_resurrects(self, temp_db, flag_on):
        # Same source email, drifted date, older created_at -> the
        # rescan-drift stage returns the first-seen row; hidden state clears.
        eid = _add_event(temp_db, 'Visiting Day', date='2026-08-02',
                         src='em-1')
        assert temp_db.mark_event_hidden(USER, eid, 'judge_relevance')
        with temp_db._connection() as conn:
            from datetime import datetime, timedelta
            conn.execute(
                "UPDATE pending_events SET created_at = ? WHERE event_id = ?",
                ((datetime.utcnow() - timedelta(hours=1)).strftime(
                    '%Y-%m-%d %H:%M:%S'), eid))
        got = _add_event(temp_db, 'Visiting Day', date='2026-08-03',
                         src='em-1')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance'


class TestActionStagesResurrect:
    def test_stage1_same_email_reparse(self, temp_db, flag_on):
        aid = _add_action(temp_db, 'Return completed medication form',
                          src='em-1')
        assert temp_db.mark_action_hidden(USER, aid, 'judge_relevance')
        got = _add_action(temp_db, 'Return completed medication form',
                          src='em-1')
        assert got == aid
        row = _action_row(temp_db, aid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance'

    def test_stage2b_exact_twin_across_emails(self, temp_db, flag_on):
        aid = _add_action(temp_db, 'Bring water shoes', child='Elias',
                          src='em-1')
        assert temp_db.mark_action_hidden(USER, aid, 'judge_relevance')
        got = _add_action(temp_db, 'Bring water shoes', child='Elias',
                          src='em-2')
        assert got == aid
        row = _action_row(temp_db, aid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance'

    def test_stage2c_amount_signature(self, temp_db, flag_on):
        aid = _add_action(temp_db, 'Pay $35.00 (Extended Day balance)',
                          deadline='2026-08-10', child='Frances', src='em-1')
        assert temp_db.mark_action_hidden(USER, aid, 'judge_relevance')
        got = _add_action(temp_db,
                          'Submit upcoming charge of $35.00 for aftercare',
                          deadline='2026-08-10', child='Frances', src='em-2')
        assert got == aid
        row = _action_row(temp_db, aid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance'

    def test_stage2_fuzzy_followup(self, temp_db, flag_on):
        aid = _add_action(temp_db, 'Selby bus contract deadline by Jun 1',
                          deadline='2026-06-01', src='em-1')
        assert temp_db.mark_action_hidden(USER, aid, 'judge_relevance')
        got = _add_action(temp_db,
                          'Complete Selby bus contract (if using Selby routes)',
                          deadline='2026-06-01', src='em-2')
        assert got == aid
        row = _action_row(temp_db, aid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] == 'judge_relevance'


# ---------------------------------------------------------------------------
# parent decisions keep suppressing, both flag states
# ---------------------------------------------------------------------------

class TestParentDecisionsPinned:
    @pytest.mark.parametrize('flag_value', [None, '1'])
    def test_dismissed_event_stays_suppressed(self, temp_db, monkeypatch,
                                              flag_value):
        if flag_value is None:
            monkeypatch.delenv(FLAG, raising=False)
        else:
            monkeypatch.setenv(FLAG, flag_value)
        eid = _add_event(temp_db, 'Book fair volunteer signup', src='em-1')
        assert temp_db.dismiss_event(USER, eid)
        got = _add_event(temp_db, 'Book fair volunteer signup', src='em-2')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['dismissed_at'] is not None
        assert row['resurrected_from'] is None

    @pytest.mark.parametrize('flag_value', [None, '1'])
    def test_dismissed_action_stays_suppressed(self, temp_db, monkeypatch,
                                               flag_value):
        if flag_value is None:
            monkeypatch.delenv(FLAG, raising=False)
        else:
            monkeypatch.setenv(FLAG, flag_value)
        aid = _add_action(temp_db, 'Sign the permission slip',
                          deadline='2026-08-10', src='em-1')
        assert temp_db.dismiss_action_item(USER, aid)
        got = _add_action(temp_db, 'Sign the permission slip',
                          deadline='2026-08-10', src='em-2')
        assert got == aid
        row = _action_row(temp_db, aid)
        assert row['dismissed_at'] is not None
        assert row['resurrected_from'] is None

    def test_hidden_and_dismissed_row_never_resurrects(self, temp_db,
                                                       flag_on):
        # Belt-and-braces: a row carrying BOTH a machine hide and a parent
        # dismissal (raw SQL — mark_*_hidden refuses dismissed rows) stays
        # exactly as it is.
        eid = _hidden_judge_event(temp_db)
        with temp_db._connection() as conn:
            conn.execute("UPDATE pending_events SET dismissed_at = "
                         "CURRENT_TIMESTAMP WHERE event_id = ?", (eid,))
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='em-2')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is not None
        assert row['hidden_reason'] == 'judge_relevance'
        assert row['resurrected_from'] is None

    @pytest.mark.parametrize('reason', [
        'user_undo',            # parent's own SMS UNDO
        'marketing_sender',     # bulk mail re-sends by nature; footer-excluded
        'grade_mismatch',       # deterministic filter, re-fires on content
        'family_noise',         # conservative membership-org filter
        'editor:duplicate',     # a duplicate hide must never resurrect
        'critic_cleanup:noise',
        'superseded_by_fresher',
        'unknown',              # unclassifiable -> stay suppressive
    ])
    def test_non_resurrectable_reasons_stay_hidden(self, temp_db, flag_on,
                                                   reason):
        eid = _add_event(temp_db, 'Spring gala save the date', src='em-1')
        with temp_db._connection() as conn:
            # Raw SQL so reasons that mark_event_hidden might floor/refuse
            # still get exercised uniformly.
            conn.execute(
                "UPDATE pending_events SET hidden_at = CURRENT_TIMESTAMP, "
                "hidden_reason = ? WHERE event_id = ?", (reason, eid))
        got = _add_event(temp_db, 'Spring gala save the date', src='em-2')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is not None
        assert row['hidden_reason'] == reason
        assert row['resurrected_from'] is None

    def test_user_unhidden_row_normal_dedup(self, temp_db, flag_on):
        # The parent already recovered it via the footer Add button — the
        # row is visible; a re-arrival dedups normally with no resurrection
        # bookkeeping.
        eid = _hidden_judge_event(temp_db)
        assert temp_db.unhide_event(USER, eid)
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None
        assert row['user_unhidden_at'] is not None
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='em-2')
        assert got == eid
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None
        assert row['resurrected_from'] is None


# ---------------------------------------------------------------------------
# SMS ingest honesty interaction (pinned)
# ---------------------------------------------------------------------------

class TestSmsHonestyInteraction:
    def test_resurrection_leaves_honesty_count_zero_but_row_visible(
            self, temp_db, flag_on):
        """sms_inbound's ground-truth check counts rows carrying the NEW
        message's own source_email_id. A resurrection keeps the existing
        row's original provenance, so that count stays 0 and the reply is
        REPLY_ALREADY ('already in your Digest') — which is TRUTHFUL after
        this fix, because the resurrected row really is visible in her
        digest again. Before the fix that same reply described a row she
        could never see."""
        eid = _hidden_judge_event(temp_db, src='sms-original')
        new_src = 'sms-resend-MM5a89'
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src=new_src)
        assert got == eid
        with temp_db._connection() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM pending_events "
                "WHERE user_id = ? AND source_email_id = ?",
                (USER, new_src)).fetchone()[0]
        assert n == 0                      # -> sms_inbound says REPLY_ALREADY
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is None    # ...and that is now the truth


# ---------------------------------------------------------------------------
# fail-open
# ---------------------------------------------------------------------------

class TestFailOpen:
    def test_error_keeps_current_state_and_returns_existing_id(
            self, temp_db, flag_on, monkeypatch, capsys):
        eid = _hidden_judge_event(temp_db)
        import database as database_module
        def _boom(reason):
            raise RuntimeError('classifier exploded')
        monkeypatch.setattr(database_module, '_hide_reason_is_resurrectable',
                            _boom)
        got = _add_event(temp_db, 'Last Day of Camp - Riverside Day Camp',
                         src='em-2')
        assert got == eid                  # storage path unbroken
        row = _event_row(temp_db, eid)
        assert row['hidden_at'] is not None    # state untouched
        assert row['resurrected_from'] is None
        assert '[dedup] resurrect check failed' in capsys.readouterr().out


# ---------------------------------------------------------------------------
# reason classifier unit coverage
# ---------------------------------------------------------------------------

class TestReasonClassifier:
    def test_allowlist(self):
        from database import _hide_reason_is_resurrectable as ok
        assert ok('judge_relevance')
        assert ok('judge_relevance:topic_rematch')
        assert ok('JUDGE_RELEVANCE')       # case-folded
        for r in ('', None, 'user_undo', 'marketing_sender', 'grade_mismatch',
                  'family_noise', 'editor:duplicate', 'critic_cleanup:noise',
                  'render_sanity', 'expired_moment', 'out_of_season',
                  'legal_boilerplate', 'boilerplate_fineprint',
                  'superseded_by_fresher', 'source_overextraction',
                  'transactional_cleanup', 'marketing_cleanup',
                  'sender_cleanup', 'other_group', 'marketing_content',
                  'unknown', 'judge'):
            assert not ok(r), r
