"""
Tests for the Database module.
All tests use a temporary SQLite file so nothing touches production data.
"""

import uuid
from datetime import datetime, timedelta

import pytest


def test_digest_history_timestamp_normalizer_still_converts_truthy_values():
    from database import _normalize_digest_history_sent_at

    assert _normalize_digest_history_sent_at(
        '2026-09-18T07:00:00-04:00') == '2026-09-18 11:00:00.000000'


class TestUserCRUD:
    """User create / read / update operations."""

    def test_create_user(self, temp_db):
        uid = temp_db.create_user("alice@example.com", "g-1", "Alice")
        assert uid is not None
        user = temp_db.get_user(uid)
        assert user["email"] == "alice@example.com"
        assert user["display_name"] == "Alice"
        assert user["onboarding_complete"] == 0

    def test_get_user_by_email(self, temp_db):
        temp_db.create_user("bob@example.com", "g-2", "Bob")
        user = temp_db.get_user_by_email("bob@example.com")
        assert user is not None
        assert user["google_id"] == "g-2"

    def test_get_user_by_google_id(self, temp_db):
        temp_db.create_user("carol@example.com", "g-3", "Carol")
        user = temp_db.get_user_by_google_id("g-3")
        assert user["email"] == "carol@example.com"

    def test_get_nonexistent_user(self, temp_db):
        assert temp_db.get_user("no-such-id") is None

    def test_update_user(self, temp_db):
        uid = temp_db.create_user("dave@example.com", "g-4", "Dave")
        temp_db.update_user(uid, digest_time="08:00", timezone="US/Pacific", onboarding_complete=1)
        user = temp_db.get_user(uid)
        assert user["digest_time"] == "08:00"
        assert user["timezone"] == "US/Pacific"
        assert user["onboarding_complete"] == 1

    def test_update_user_ignores_unknown_fields(self, temp_db):
        uid = temp_db.create_user("eve@example.com", "g-5", "Eve")
        temp_db.update_user(uid, bogus_field="nope")
        user = temp_db.get_user(uid)
        assert user is not None  # no crash, no change

    def test_get_active_users(self, temp_db):
        temp_db.create_user("a@a.com", "g-10", "A")
        uid2 = temp_db.create_user("b@b.com", "g-11", "B")
        temp_db.update_user(uid2, is_active=0)
        actives = temp_db.get_active_users()
        assert len(actives) == 1
        assert actives[0]["email"] == "a@a.com"

    def test_duplicate_email_raises(self, temp_db):
        temp_db.create_user("dup@example.com", "g-20", "Dup")
        with pytest.raises(Exception):
            temp_db.create_user("dup@example.com", "g-21", "Dup2")

    def test_mark_roster_confirmed_stamps_timestamp(self, temp_db):
        # New onboarding-confirmation column. Default should be NULL;
        # mark_roster_confirmed sets it to NOW().
        uid = temp_db.create_user("roster@example.com", "g-roster", "Roster")
        user_before = temp_db.get_user(uid)
        assert user_before.get('roster_confirmed_at') in (None, '')
        result = temp_db.mark_roster_confirmed(uid)
        assert result is True
        user_after = temp_db.get_user(uid)
        # Either the column comes through as a string (sqlite default
        # for CURRENT_TIMESTAMP) or a datetime — both are truthy.
        assert user_after.get('roster_confirmed_at')

    def test_mark_roster_confirmed_unknown_user_returns_false(self, temp_db):
        # No row matches → rowcount 0 → return False. Caller can
        # decide whether to log or 404; we just don't crash.
        result = temp_db.mark_roster_confirmed('nonexistent-uuid')
        assert result is False

    def test_mark_roster_confirmed_is_idempotent(self, temp_db):
        # Repeat calls overwrite with a fresh timestamp — semantically
        # correct if the parent re-onboards or revisits the page.
        uid = temp_db.create_user("rosteridem@example.com", "g-ri", "RI")
        assert temp_db.mark_roster_confirmed(uid) is True
        assert temp_db.mark_roster_confirmed(uid) is True


class TestChildrenCRUD:
    """Children create / read / update / delete."""

    def test_add_and_get_children(self, temp_db):
        uid = temp_db.create_user("p@x.com", "g-30", "Parent")
        cid = temp_db.add_child(uid, "Jack", "Lincoln School", "3A")
        children = temp_db.get_user_children(uid)
        assert len(children) == 1
        assert children[0]["name"] == "Jack"
        assert children[0]["school"] == "Lincoln School"

    def test_add_child_with_keywords(self, temp_db):
        uid = temp_db.create_user("p2@x.com", "g-31", "Parent2")
        temp_db.add_child(uid, "Lucie", keywords=["dance", "piano"])
        children = temp_db.get_user_children(uid)
        assert children[0]["keywords"] == ["dance", "piano"]

    def test_update_child(self, temp_db):
        uid = temp_db.create_user("p3@x.com", "g-32", "Parent3")
        cid = temp_db.add_child(uid, "OldName")
        temp_db.update_child(cid, name="NewName", school="New School")
        children = temp_db.get_user_children(uid)
        assert children[0]["name"] == "NewName"
        assert children[0]["school"] == "New School"

    def test_delete_child(self, temp_db):
        uid = temp_db.create_user("p4@x.com", "g-33", "Parent4")
        cid = temp_db.add_child(uid, "Gone")
        temp_db.delete_child(cid)
        assert temp_db.get_user_children(uid) == []

    def test_children_scoped_to_user(self, temp_db):
        u1 = temp_db.create_user("u1@x.com", "g-40", "U1")
        u2 = temp_db.create_user("u2@x.com", "g-41", "U2")
        temp_db.add_child(u1, "Child1")
        temp_db.add_child(u2, "Child2")
        assert len(temp_db.get_user_children(u1)) == 1
        assert temp_db.get_user_children(u1)[0]["name"] == "Child1"


class TestWatchedSendersCRUD:
    """Watched senders create / read / delete."""

    def test_add_and_get_senders(self, temp_db):
        uid = temp_db.create_user("s@x.com", "g-50", "S")
        sid = temp_db.add_watched_sender(uid, "school@example.com", "School")
        senders = temp_db.get_user_watched_senders(uid)
        assert len(senders) == 1
        assert senders[0]["sender_pattern"] == "school@example.com"
        assert senders[0]["label"] == "School"

    def test_delete_sender(self, temp_db):
        uid = temp_db.create_user("s2@x.com", "g-51", "S2")
        sid = temp_db.add_watched_sender(uid, "gone@example.com")
        temp_db.delete_watched_sender(sid)
        assert temp_db.get_user_watched_senders(uid) == []

    def test_senders_scoped_to_user(self, temp_db):
        u1 = temp_db.create_user("su1@x.com", "g-60", "SU1")
        u2 = temp_db.create_user("su2@x.com", "g-61", "SU2")
        temp_db.add_watched_sender(u1, "a@x.com")
        temp_db.add_watched_sender(u2, "b@x.com")
        assert len(temp_db.get_user_watched_senders(u1)) == 1


class TestEmailProcessing:
    """Processed emails tracking."""

    def test_mark_and_check(self, temp_db):
        uid = temp_db.create_user("e@x.com", "g-70", "E")
        assert not temp_db.is_email_processed("msg-1", uid)
        temp_db.mark_email_processed("msg-1", "Subject", "sender@x.com", uid)
        assert temp_db.is_email_processed("msg-1", uid)

    def test_different_users_independent(self, temp_db):
        u1 = temp_db.create_user("e1@x.com", "g-71", "E1")
        u2 = temp_db.create_user("e2@x.com", "g-72", "E2")
        temp_db.mark_email_processed("msg-2", "Sub", "s@x.com", u1)
        assert temp_db.is_email_processed("msg-2", u1)
        assert not temp_db.is_email_processed("msg-2", u2)

    def test_legacy_mode_no_user(self, temp_db):
        temp_db.mark_email_processed("msg-3", "Sub", "s@x.com")
        assert temp_db.is_email_processed("msg-3")


class TestPendingEvents:
    """Pending calendar events lifecycle."""

    def test_add_and_get(self, temp_db):
        uid = temp_db.create_user("ev@x.com", "g-80", "EV")
        eid = str(uuid.uuid4())
        temp_db.add_pending_event(eid, "Concert", "2025-06-01", user_id=uid, child_name="Jack")
        event = temp_db.get_pending_event(eid)
        assert event is not None
        assert event["title"] == "Concert"
        assert event["child_name"] == "Jack"
        assert event["confirmed"] == 0

    def test_door_kid_source_roundtrip(self, temp_db):
        uid = temp_db.create_user("door@x.com", "g-door-persist", "Door")
        eid = str(uuid.uuid4())
        temp_db.add_pending_event(
            eid, "ECFS weekly newsletter", "2026-09-01",
            user_id=uid, child_name='', door_kid_source='blank')
        event = temp_db.get_pending_event(eid)
        assert event["door_kid_source"] == "blank"
        assert event["date_resolved"] in (None, '')
        assert event["date_span_ok"] in (None, '')
        aid = str(uuid.uuid4())
        temp_db.add_action_item(
            aid, "Return the form", uid, deadline="2026-09-02",
            child_name='', door_kid_source='clue_grade')
        action = temp_db.get_action_item(aid)
        assert action["door_kid_source"] == "clue_grade"

    def test_confirm_event(self, temp_db):
        uid = temp_db.create_user("ev2@x.com", "g-81", "EV2")
        eid = str(uuid.uuid4())
        temp_db.add_pending_event(eid, "Game", "2025-06-05", user_id=uid)
        assert not temp_db.is_event_confirmed(eid)
        temp_db.confirm_event(eid, "gcal-123")
        assert temp_db.is_event_confirmed(eid)
        event = temp_db.get_pending_event(eid)
        assert event["calendar_event_id"] == "gcal-123"

    def test_get_nonexistent_event(self, temp_db):
        assert temp_db.get_pending_event("no-such-id") is None


class TestPendingEventDedupRecovery:
    """Regression tests for the orphan event_id bug. The bug fires when
    `_normalize_event_title` collapses a title to '' (or all-stopwords)
    so the Python pre-check inside `add_pending_event` misses the
    duplicate, but the unique index `idx_pending_events_dedup` catches
    it via SQL-level lowercase+quote-strip+space-collapse. Without the
    recovery SELECT, the second insert returns a fresh uuid that has no
    row in `pending_events`, which the renderer then stamps into Edit /
    Dismiss / Who's-got-it tracking URLs, producing 404 clicks."""

    def _row_count(self, temp_db, user_id):
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT count(*) FROM pending_events WHERE user_id = ?",
                (user_id,),
            )
            return cur.fetchone()[0]

    def test_dedup_recovery_returns_existing_id_for_empty_python_norm(self, temp_db):
        """Title 'Class' has empty Python norm (the word 'class' is
        stripped by `_normalize_event_title`). Two calls with the same
        title + same date hit the Stage-A miss + Stage-B SQL-IGNORE
        path. Recovery SELECT must return the first call's event_id and
        the table must contain exactly one row."""
        uid = temp_db.create_user("recov1@x.com", "g-orphan-1", "R1")
        first_id = str(uuid.uuid4())
        second_id = str(uuid.uuid4())
        returned_first = temp_db.add_pending_event(
            first_id, "Class", "2025-06-01", user_id=uid, child_name="Jack"
        )
        returned_second = temp_db.add_pending_event(
            second_id, "Class", "2025-06-01", user_id=uid, child_name="Jack"
        )
        assert returned_first == first_id
        assert returned_second == first_id, (
            "Dedup recovery should return the existing row's event_id, "
            "not the freshly-generated uuid that was IGNOREd by the index."
        )
        assert temp_db.get_pending_event(returned_second) is not None
        assert self._row_count(temp_db, uid) == 1

    def test_dedup_recovery_returns_existing_id_for_sql_equal_raw_distinct(self, temp_db):
        """`Class` and `CLASS` are byte-distinct raw titles but have
        identical SQL norms (lowercase). Both also have empty Python
        norms (the word 'class' is stripped). Exercises the same recovery
        path with a different-raw / same-SQL pair — the case where the
        helper drift this fix prevents would silently re-break things."""
        uid = temp_db.create_user("recov2@x.com", "g-orphan-2", "R2")
        first_id = str(uuid.uuid4())
        second_id = str(uuid.uuid4())
        returned_first = temp_db.add_pending_event(
            first_id, "Class", "2025-06-01", user_id=uid, child_name="Jack"
        )
        returned_second = temp_db.add_pending_event(
            second_id, "CLASS", "2025-06-01", user_id=uid, child_name="Jack"
        )
        assert returned_first == first_id
        assert returned_second == first_id
        assert temp_db.get_pending_event(returned_second) is not None
        assert self._row_count(temp_db, uid) == 1

    def test_python_pre_check_handles_normal_duplicate(self, temp_db):
        """Control case: 'Picnic' has a non-empty Python norm. Stage A
        catches the duplicate via `_events_are_similar` before Stage B
        even runs. Behavior is unchanged from before the recovery
        patch — same id returned, single row in the table."""
        uid = temp_db.create_user("recov3@x.com", "g-orphan-3", "R3")
        first_id = str(uuid.uuid4())
        second_id = str(uuid.uuid4())
        returned_first = temp_db.add_pending_event(
            first_id, "Picnic", "2025-06-01", user_id=uid, child_name="Jack"
        )
        returned_second = temp_db.add_pending_event(
            second_id, "Picnic", "2025-06-01", user_id=uid, child_name="Jack"
        )
        assert returned_first == first_id
        assert returned_second == first_id
        assert temp_db.get_pending_event(returned_second) is not None
        assert self._row_count(temp_db, uid) == 1


class TestPossessorMismatchDedupGuard:
    """Regression for Allison Rothbart's 2026-05-28 report: digest
    rendered 'Aurora's 7th Birthday Party' attributed to her kid Chloe,
    but the actual Paperless Post invite was for ANAYA. Both kids'
    birthdays fell on 2026-05-30 at 15:00 (different friends of Chloe,
    same time slot — common in NYC).

    Root cause: add_pending_event dedup matched the two rows via
    _events_are_similar's 60%-word-overlap rule ("7th birthday party"
    overlap was enough), then preserved the OLD title because it was
    1 char longer ("Aurora's" = 7 chars > "Anaya's" = 6 chars).

    Fix: _leading_possessor() extracts the leading possessive proper
    noun from a raw title. _events_are_similar accepts optional raw_a /
    raw_b and refuses to merge when both have leading possessors that
    differ. Different-named owners are different events, full stop.
    """

    def test_aurora_and_anaya_birthday_no_longer_collide(self, temp_db):
        from database import _events_are_similar, _normalize_event_title
        a_raw = "Aurora's 7th Birthday Party"
        b_raw = "Anaya's 7th Birthday Party"
        a_norm = _normalize_event_title(a_raw)
        b_norm = _normalize_event_title(b_raw)
        # WITHOUT raw titles (legacy callers): old behavior, would merge
        # — kept backward-compatible
        assert _events_are_similar(a_norm, b_norm), (
            "without raw_*, dedup still uses word-overlap (legacy callers)"
        )
        # WITH raw titles: must REFUSE merge
        assert not _events_are_similar(
            a_norm, b_norm, raw_a=a_raw, raw_b=b_raw,
        ), "different possessors must not collapse"

    def test_brownstone_variants_still_merge(self, temp_db):
        """Legitimate dedup case must still fire. 'The Brownstone Annual
        Benefit and Auction' vs 'Brownstone Annual Benefit and Auction'
        — same event, different wording. Neither has a leading possessor."""
        from database import _events_are_similar, _normalize_event_title
        a_raw = "The Brownstone Annual Benefit and Auction"
        b_raw = "Brownstone Annual Benefit and Auction"
        assert _events_are_similar(
            _normalize_event_title(a_raw),
            _normalize_event_title(b_raw),
            raw_a=a_raw, raw_b=b_raw,
        ), "Brownstone variants must still merge"

    def test_same_possessor_different_wording_still_merges(self, temp_db):
        """'Aurora's 7th Birthday' and 'Aurora's 7th Birthday Party' both
        belong to Aurora — must still merge."""
        from database import _events_are_similar, _normalize_event_title
        a_raw = "Aurora's 7th Birthday"
        b_raw = "Aurora's 7th Birthday Party"
        assert _events_are_similar(
            _normalize_event_title(a_raw),
            _normalize_event_title(b_raw),
            raw_a=a_raw, raw_b=b_raw,
        ), "same possessor must still merge"

    def test_one_side_has_possessor_other_does_not_still_merges(self, temp_db):
        """If only ONE title has a leading possessor, the guard does not
        fire (we can't say they're different — could be the same event
        described two ways)."""
        from database import _events_are_similar, _normalize_event_title
        a_raw = "Charles's school concert"
        b_raw = "School concert"  # generic — no possessor
        assert _events_are_similar(
            _normalize_event_title(a_raw),
            _normalize_event_title(b_raw),
            raw_a=a_raw, raw_b=b_raw,
        ), "one-sided possessor should not block merge"

    def test_leading_possessor_extraction(self):
        from database import _leading_possessor
        assert _leading_possessor("Aurora's 7th Birthday") == 'aurora'
        assert _leading_possessor("Anaya's bday") == 'anaya'
        assert _leading_possessor("  Charles's school concert") == 'charles'
        assert _leading_possessor("Mary-Jane's party") == 'mary-jane'
        # Unicode curly quote also handled
        assert _leading_possessor("Aurora’s 7th Birthday") == 'aurora'
        # No leading possessor
        assert _leading_possessor("School closed Memorial Day") is None
        assert _leading_possessor("All School Shabbat Dinner") is None
        assert _leading_possessor("") is None
        assert _leading_possessor(None) is None

    def test_add_pending_event_no_longer_merges_aurora_anaya(self, temp_db):
        """Full end-to-end via add_pending_event: insert Aurora's
        birthday first, then Anaya's on the SAME date — must produce
        TWO distinct rows, not collapse to one."""
        import uuid
        uid = temp_db.create_user('possessor@x.com', 'g-poss', 'Possessor')
        aurora_id = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Aurora's 7th Birthday Party",
            start_time='2026-05-30 15:00',
            user_id=uid,
            child_name='Chloe',
        )
        anaya_id = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Anaya's 7th Birthday Party",
            start_time='2026-05-30 15:00',
            user_id=uid,
            child_name='Chloe',
        )
        assert aurora_id != anaya_id, (
            'Aurora and Anaya parties must be distinct event_ids — '
            'dedup-merge was the original bug'
        )
        aurora_row = temp_db.get_pending_event(aurora_id)
        anaya_row = temp_db.get_pending_event(anaya_id)
        assert aurora_row is not None
        assert anaya_row is not None
        assert aurora_row['title'] == "Aurora's 7th Birthday Party"
        assert anaya_row['title'] == "Anaya's 7th Birthday Party"


class TestAggregateSenderKidSignalsDecay:
    """Regression for the time-decay weighting (A5, 2026-05-28):
    signals from older emails should contribute LESS to kid_counts
    than recent ones. Prevents stale bindings — when a kid moves up a
    grade and the homeroom teacher stops emailing, the binding should
    fade away as the old signals decay.
    """

    def _insert_signal(self, db, user_id, kid_match, days_ago, email_id):
        """Insert a single signal with a backdated created_at."""
        from datetime import datetime, timedelta
        ts = (datetime.now() - timedelta(days=days_ago)).strftime('%Y-%m-%d %H:%M:%S')
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO sender_kid_signals "
                "(user_id, sender_domain, email_id, signal_kind, "
                "signal_value, kid_match, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, 'ecfs.org', email_id, 'kid_name',
                 kid_match, kid_match, ts),
            )
            conn.commit()

    def test_recent_signals_outweigh_old_signals_at_same_count(self, temp_db):
        """1 recent signal (weight 1.0) should beat 4 ancient signals
        (weight 0.1 each = 0.4 total) in kid_counts."""
        uid = temp_db.create_user('decay@x.com', 'g-decay', 'D')
        # Luca: 1 recent signal (5 days ago)
        self._insert_signal(temp_db, uid, 'Luca', days_ago=5, email_id='e1')
        # Charles: 4 ancient signals (200+ days ago, weight 0.1 each)
        for i, eid in enumerate(['e2', 'e3', 'e4', 'e5']):
            self._insert_signal(temp_db, uid, 'Charles', days_ago=200+i, email_id=eid)

        buckets = temp_db.aggregate_sender_kid_signals(uid, lookback_days=365)
        assert len(buckets) == 1
        b = buckets[0]
        # Charles raw count = 4, Luca raw count = 1
        # Charles weighted = 4 * 0.1 = 0.4, Luca weighted = 1 * 1.0 = 1.0
        # So Luca should dominate despite fewer raw signals
        assert b['dominant_kid'] == 'Luca', (
            f"expected Luca to dominate via recency weighting, got {b}"
        )

    def test_old_binding_decays_without_new_signals(self, temp_db):
        """A binding supported only by 200-day-old signals should have
        a much smaller weighted dominance than the raw count suggests.
        100 ancient signals (weight 0.1 each = 10.0 weighted) should
        still register the kid as dominant, but if a new kid gets even
        a few recent signals, the new kid can overtake."""
        uid = temp_db.create_user('decay2@x.com', 'g-decay2', 'D2')
        # 100 ancient signals for Luca (old grade)
        for i in range(100):
            self._insert_signal(temp_db, uid, 'Luca', days_ago=200, email_id=f'old{i}')
        # 12 recent signals for Charles (new grade)
        for i in range(12):
            self._insert_signal(temp_db, uid, 'Charles', days_ago=20, email_id=f'new{i}')

        buckets = temp_db.aggregate_sender_kid_signals(uid, lookback_days=365)
        b = buckets[0]
        # Luca weighted = 100 * 0.1 = 10.0
        # Charles weighted = 12 * 1.0 = 12.0
        assert b['dominant_kid'] == 'Charles', (
            f"new-grade kid should overtake stale binding, got {b}"
        )

    def test_distinct_emails_stays_raw_count(self, temp_db):
        """distinct_emails measures evidence VOLUME, not weighted
        freshness. 100 old emails should still register as 100 distinct
        emails for threshold purposes."""
        uid = temp_db.create_user('decay3@x.com', 'g-decay3', 'D3')
        for i in range(100):
            self._insert_signal(temp_db, uid, 'Luca', days_ago=200, email_id=f'old{i}')

        buckets = temp_db.aggregate_sender_kid_signals(uid, lookback_days=365)
        b = buckets[0]
        assert b['distinct_emails'] == 100, (
            "distinct_emails must stay raw — not weighted — so old "
            "senders still pass the volume threshold"
        )


class TestEventDismissReextraction:
    """Regression for the dismiss-doesn't-stick bug.

    Symptom: a user clicks Dismiss on a future event in the digest,
    but the same event reappears in the next day's digest. The parser
    re-extracts the event from the original (or a follow-up) email on
    every run; add_pending_event's fuzzy dedup correctly resolves it
    back to the existing dismissed event_id (so dismiss URLs stay
    valid); but main.py never asks "is this resolved id dismissed?",
    so the in-memory event survives into parsed_data['events'] and
    renders.

    Action items have always had the equivalent filter
    (db.is_action_dismissed) at main.py:631. Events lacked both the
    db method and the filter call. These tests cover both.
    """

    def test_is_event_dismissed_returns_false_for_fresh_event(self, temp_db):
        uid = temp_db.create_user("ied1@x.com", "g-ied-1", "IED1")
        eid = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Spring Concert",
            start_time="2026-06-01",
            user_id=uid,
            child_name="Jack",
        )
        assert temp_db.is_event_dismissed(eid) is False

    def test_is_event_dismissed_returns_true_after_dismiss(self, temp_db):
        uid = temp_db.create_user("ied2@x.com", "g-ied-2", "IED2")
        eid = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Field Day",
            start_time="2026-06-05",
            user_id=uid,
            child_name="Lucie",
        )
        temp_db.dismiss_event(uid, eid)
        assert temp_db.is_event_dismissed(eid) is True

    def test_is_event_dismissed_unknown_id_returns_false(self, temp_db):
        assert temp_db.is_event_dismissed("no-such-event-id") is False

    def test_is_event_dismissed_returns_false_after_undismiss(self, temp_db):
        uid = temp_db.create_user("ied3@x.com", "g-ied-3", "IED3")
        eid = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Game",
            start_time="2026-06-10",
            user_id=uid,
        )
        temp_db.dismiss_event(uid, eid)
        assert temp_db.is_event_dismissed(eid) is True
        temp_db.undismiss_event(uid, eid)
        assert temp_db.is_event_dismissed(eid) is False

    def test_reextraction_after_dismiss_resolves_to_dismissed_id(self, temp_db):
        """Full bug-shape repro: persist → dismiss → re-persist with a
        fresh uuid (what main.py does on every digest run). The dedup
        must return the existing event_id, AND that id must report as
        dismissed — together these are the precondition that lets the
        main.py filter drop the event from parsed_data['events']."""
        uid = temp_db.create_user("rex@x.com", "g-rex", "Rex")

        first_persisted = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Selby bus contract deadline",
            start_time="2026-06-01",
            user_id=uid,
            child_name="Family",
        )

        assert temp_db.dismiss_event(uid, first_persisted)

        second_persisted = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Selby bus contract deadline",
            start_time="2026-06-01",
            user_id=uid,
            child_name="Family",
        )

        assert second_persisted == first_persisted, (
            "Dedup should return the existing event_id so a downstream "
            "is_event_dismissed filter has something to consult; got a "
            "fresh uuid instead."
        )
        assert temp_db.is_event_dismissed(second_persisted), (
            "After dismiss + re-extraction, the dedup-resolved event_id "
            "must report as dismissed so main.py can filter it out of "
            "parsed_data['events']."
        )

    def test_reextraction_after_dismiss_works_for_schedule_change(self, temp_db):
        """Same bug shape for memory_type='schedule_change' rows.
        These also flow through add_pending_event in main.py and need
        the same post-persist filter."""
        uid = temp_db.create_user("rex-sc@x.com", "g-rex-sc", "RexSC")

        first_persisted = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Early dismissal at 12:30",
            start_time="2026-05-29",
            user_id=uid,
            child_name="Jack",
            memory_type='schedule_change',
        )

        assert temp_db.dismiss_event(uid, first_persisted)

        second_persisted = temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Early dismissal at 12:30",
            start_time="2026-05-29",
            user_id=uid,
            child_name="Jack",
            memory_type='schedule_change',
        )

        assert second_persisted == first_persisted
        assert temp_db.is_event_dismissed(second_persisted)


class TestDigestHistory:
    """Digest logging and retrieval."""

    def test_log_and_get(self, temp_db):
        uid = temp_db.create_user("dh@x.com", "g-90", "DH")
        temp_db.log_digest(5, 3, "digest content here", uid)
        history = temp_db.get_user_digest_history(uid)
        assert len(history) == 1
        assert history[0]["email_count"] == 5
        assert history[0]["items_extracted"] == 3

    def test_history_limit(self, temp_db):
        uid = temp_db.create_user("dh2@x.com", "g-91", "DH2")
        for i in range(15):
            temp_db.log_digest(i, 0, f"digest {i}", uid)
        history = temp_db.get_user_digest_history(uid, limit=5)
        assert len(history) == 5

    def test_history_returns_all_entries(self, temp_db):
        uid = temp_db.create_user("dh3@x.com", "g-92", "DH3")
        temp_db.log_digest(1, 0, "first", uid)
        temp_db.log_digest(2, 0, "second", uid)
        history = temp_db.get_user_digest_history(uid)
        assert len(history) == 2
        email_counts = {h["email_count"] for h in history}
        assert email_counts == {1, 2}


class TestCleanup:
    """Old record cleanup."""

    def test_cleanup_does_not_crash(self, temp_db):
        uid = temp_db.create_user("cl@x.com", "g-100", "CL")
        temp_db.mark_email_processed("old-1", "Sub", "s@x.com", uid)
        # Should run without errors even if nothing qualifies
        temp_db.cleanup_old_records(days=30, user_id=uid)

    def test_cleanup_global(self, temp_db):
        temp_db.mark_email_processed("old-2", "Sub", "s@x.com")
        temp_db.cleanup_old_records(days=0)
        # After cleanup with days=0, everything should be removed
        # (the SQL uses '-0 days' which equals now, so recent records stay)
        # This mainly verifies no SQL error


# ============================================================================
# Phase A.1 — save_history_items canonicalizes child_name via resolver
# ============================================================================
# These tests document the write-time canonicalization the digest pipeline
# now does into child_history. Without this, parser-extracted variants
# ("Vivienne Davis", "Bodie Pennington") would fragment the kid timeline
# across multiple child_name strings for the same kid.
#
# Negative coverage: sentinels (Family/Both/Unknown) pass through unchanged
# because they're correct routing outputs, not fragmentation. Unregistered
# kid names also pass through (Discovery's job to surface them later).
# ============================================================================
class TestSaveHistoryItemsCanonicalization:
    """save_history_items routes raw child_name through the resolver."""

    def _setup_user_with_child(self, temp_db, child_name, **child_kwargs):
        temp_db.create_user("becky@example.com", "g-bk1", "Becky")
        user = temp_db.get_user_by_email("becky@example.com")
        temp_db.add_child(user['id'], child_name, **child_kwargs)
        return user['id']

    def _stored_child_names(self, temp_db, user_id):
        """All distinct child_name values in child_history for this user."""
        rows = temp_db.get_child_history(user_id)
        return [r['child_name'] for r in rows]

    def test_first_token_collapse_via_resolver(self, temp_db):
        """Parser extracts 'Vivienne Davis' for a kid registered as 'Vivienne'.
        save_history_items must store 'Vivienne' so the kid timeline doesn't
        fragment."""
        uid = self._setup_user_with_child(temp_db, 'Vivienne')
        temp_db.save_history_items(uid, {
            'events': [{
                'child': 'Vivienne Davis',
                'title': 'Spring concert',
                'date': '2026-06-01',
                'gmail_id': 'gm-1',
            }],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
        })
        stored = self._stored_child_names(temp_db, uid)
        assert stored == ['Vivienne']

    def test_keyword_match_via_resolver(self, temp_db):
        """Parser extracts 'Benjamin' for a kid registered as 'Benji' with
        keywords=['benjamin']. Phase 2 cleanup writes those keywords on the
        keeper exactly so this path works."""
        uid = self._setup_user_with_child(
            temp_db, 'Benji', keywords=['benjamin', 'benjamin gold']
        )
        temp_db.save_history_items(uid, {
            'events': [{
                'child': 'Benjamin',
                'title': 'Field trip',
                'date': '2026-06-01',
                'gmail_id': 'gm-2',
            }],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
        })
        stored = self._stored_child_names(temp_db, uid)
        assert stored == ['Benji']

    def test_sentinel_passthrough(self, temp_db):
        """'Family' / 'Both' / 'Unknown' / empty are correct routing outputs,
        not fragmentation. Resolver must skip them and pass through unchanged
        so the Family-tagged row keeps its sentinel attribution."""
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.save_history_items(uid, {
            'events': [
                {'child': 'Family',  'title': 'Snow day',     'date': '2026-06-01', 'gmail_id': 'gm-3'},
                {'child': 'Unknown', 'title': 'School memo',  'date': '2026-06-02', 'gmail_id': 'gm-4'},
                {'child': 'Both',    'title': 'Picture day',  'date': '2026-06-03', 'gmail_id': 'gm-5'},
            ],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
        })
        stored = self._stored_child_names(temp_db, uid)
        assert sorted(stored) == ['Both', 'Family', 'Unknown']

    def test_unregistered_kid_passthrough(self, temp_db):
        """Parser extracts a kid the parent hasn't registered. Resolver
        passes through unchanged (Discovery surfaces the name later via
        the discovered_kids upsert path)."""
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.save_history_items(uid, {
            'events': [{
                'child': 'Margot',
                'title': 'Playdate',
                'date': '2026-06-01',
                'gmail_id': 'gm-6',
            }],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
        })
        stored = self._stored_child_names(temp_db, uid)
        assert stored == ['Margot']


# ============================================================================
# Phase A.2 — upsert_extracted_entity canonicalizes child_name via resolver
# ============================================================================
# Layer 3 routing in claude_parser.py reads from extracted_entities to build
# sender->kid history priors. A fragmented child_name ('Vivienne Davis' vs
# 'Vivienne') would split the historical signal across two buckets, hurting
# the routing accuracy of the next inbound email from the same sender.
# Canonicalization here makes Layer 3 work better over time.
# ============================================================================
class TestUpsertExtractedEntityCanonicalization:
    """upsert_extracted_entity routes raw child_name through the resolver."""

    def _setup_user_with_child(self, temp_db, child_name, **child_kwargs):
        temp_db.create_user("becky@example.com", "g-bk2", "Becky")
        user = temp_db.get_user_by_email("becky@example.com")
        temp_db.add_child(user['id'], child_name, **child_kwargs)
        return user['id']

    def _entity_child_names(self, temp_db, user_id):
        """Distinct child_name values across this user's extracted_entities."""
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT DISTINCT child_name FROM extracted_entities "
                "WHERE user_id = ? ORDER BY child_name",
                (user_id,),
            )
            return [r[0] for r in cur.fetchall()]

    def test_first_token_collapse_via_resolver(self, temp_db):
        """Parser writes entity under 'Vivienne Davis' for a kid registered
        as 'Vivienne'. Row must land under 'Vivienne' so Layer 3 sees one
        bucket of historical entities for this kid, not two."""
        uid = self._setup_user_with_child(temp_db, 'Vivienne')
        temp_db.upsert_extracted_entity(
            uid, 'Vivienne Davis', 'person', 'Ms. Lemon'
        )
        assert self._entity_child_names(temp_db, uid) == ['Vivienne']

    def test_dedup_collapses_variants_to_single_bucket(self, temp_db):
        """Two writes of the same entity under different name variants
        (Vivienne Davis + Vivienne) must increment mention_count on one
        row, not create two separate rows."""
        uid = self._setup_user_with_child(temp_db, 'Vivienne')
        id_1 = temp_db.upsert_extracted_entity(
            uid, 'Vivienne Davis', 'person', 'Ms. Lemon'
        )
        id_2 = temp_db.upsert_extracted_entity(
            uid, 'Vivienne', 'person', 'Ms. Lemon'
        )
        assert id_1 == id_2
        # mention_count incremented from 1 to 2
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT mention_count FROM extracted_entities WHERE id = ?",
                (id_1,),
            )
            assert cur.fetchone()[0] == 2

    def test_keyword_match_via_resolver(self, temp_db):
        """Parser writes entity under 'Benjamin' for a kid registered as
        'Benji' with keywords=['benjamin']. Routes to Benji."""
        uid = self._setup_user_with_child(
            temp_db, 'Benji', keywords=['benjamin', 'benjamin gold']
        )
        temp_db.upsert_extracted_entity(
            uid, 'Benjamin', 'place', 'Hannah Senesh School'
        )
        assert self._entity_child_names(temp_db, uid) == ['Benji']

    def test_sentinel_passthrough(self, temp_db):
        """'Family' sentinel passes through unchanged."""
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.upsert_extracted_entity(uid, 'Family', 'person', 'Aunt Mae')
        assert self._entity_child_names(temp_db, uid) == ['Family']

    def test_unregistered_kid_passthrough(self, temp_db):
        """Unregistered kid name passes through; entity row keyed on raw."""
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.upsert_extracted_entity(uid, 'Margot', 'activity', 'soccer')
        assert self._entity_child_names(temp_db, uid) == ['Margot']


# ============================================================================
# Phase A.3 — add_pending_event canonicalizes child_name via resolver
# ============================================================================
class TestAddPendingEventCanonicalization:
    """add_pending_event routes raw child_name through the resolver."""

    def _setup_user_with_child(self, temp_db, child_name, **kwargs):
        temp_db.create_user("becky@example.com", "g-bk3", "Becky")
        user = temp_db.get_user_by_email("becky@example.com")
        temp_db.add_child(user['id'], child_name, **kwargs)
        return user['id']

    def _event_child_names(self, temp_db, user_id):
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT DISTINCT child_name FROM pending_events "
                "WHERE user_id = ? ORDER BY child_name",
                (user_id,),
            )
            return [r[0] for r in cur.fetchall()]

    def test_first_token_collapse(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Vivienne')
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Spring concert',
            start_time='2026-06-01',
            child_name='Vivienne Davis',
            user_id=uid,
        )
        assert self._event_child_names(temp_db, uid) == ['Vivienne']

    def test_keyword_match(self, temp_db):
        uid = self._setup_user_with_child(
            temp_db, 'Benji', keywords=['benjamin']
        )
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Field trip',
            start_time='2026-06-01',
            child_name='Benjamin',
            user_id=uid,
        )
        assert self._event_child_names(temp_db, uid) == ['Benji']

    def test_sentinel_passthrough(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Snow day',
            start_time='2026-06-01',
            child_name='Family',
            user_id=uid,
        )
        assert self._event_child_names(temp_db, uid) == ['Family']

    def test_unregistered_passthrough(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Playdate',
            start_time='2026-06-01',
            child_name='Margot',
            user_id=uid,
        )
        assert self._event_child_names(temp_db, uid) == ['Margot']


class TestAddPendingEventTitleStripAndResolver:
    """Write-time title cleaner inside add_pending_event:
       - Strips a leading "Name -- " / "Family -- " prefix when Name is
         a registered kid (or generic label).
       - When the stripped prefix names a kid that DISAGREES with the
         incoming child_name, override child_name with the registered
         form (Bug 4 resolver). Title is the more reliable signal
         because it came directly from the email body.
       Every case here is sourced from Rachel Senio's 2026-05 data.
    """

    def _setup_two_kid_user(self, temp_db):
        temp_db.create_user("rachel@example.com", "g-rachel", "Rachel")
        user = temp_db.get_user_by_email("rachel@example.com")
        temp_db.add_child(user['id'], "Emmie")
        temp_db.add_child(user['id'], "Myla")
        return user['id']

    def _get_event(self, temp_db, user_id):
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT title, child_name FROM pending_events "
                "WHERE user_id = ? LIMIT 1",
                (user_id,),
            )
            row = cur.fetchone()
            return {'title': row[0], 'child_name': row[1]}

    def test_strips_simple_name_prefix_at_write_time(self, temp_db):
        uid = self._setup_two_kid_user(temp_db)
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Emmie -- Pre-K Picnic',
            start_time='2026-05-17',
            child_name='Emmie',
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'Pre-K Picnic'
        assert row['child_name'] == 'Emmie'

    def test_strips_multi_word_prefix_at_write_time(self, temp_db):
        uid = self._setup_two_kid_user(temp_db)
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Emmie Senio -- Field Day Dismissal',
            start_time='2026-05-22',
            child_name='Emmie',
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'Field Day Dismissal'
        assert row['child_name'] == 'Emmie'

    def test_resolver_overrides_wrong_kid_attribution(self, temp_db):
        # Rachel's "Myla -- Field Day & Family Picnic" was stored with
        # child_name=Emmie. The resolver must trust the title prefix
        # and override child_name to Myla on write.
        uid = self._setup_two_kid_user(temp_db)
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Myla -- Field Day & Family Picnic',
            start_time='2026-05-22',
            child_name='Emmie',  # WRONG attribution
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'Field Day & Family Picnic'
        assert row['child_name'] == 'Myla'  # corrected

    def test_strips_family_generic_prefix(self, temp_db):
        uid = self._setup_two_kid_user(temp_db)
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Family -- Closing Assembly',
            start_time='2026-06-09',
            child_name='Family',
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'Closing Assembly'
        # Generic label match does NOT override child_name.
        assert row['child_name'] == 'Family'

    def test_passthrough_when_no_known_prefix(self, temp_db):
        uid = self._setup_two_kid_user(temp_db)
        # "Boston -- field trip" — Boston isn't a registered kid, must
        # not be stripped. Caller-supplied child_name wins.
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Boston -- field trip itinerary',
            start_time='2026-06-15',
            child_name='Emmie',
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'Boston -- field trip itinerary'
        assert row['child_name'] == 'Emmie'

    def test_passthrough_when_no_separator(self, temp_db):
        uid = self._setup_two_kid_user(temp_db)
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Family BBQ at the park',
            start_time='2026-07-04',
            child_name='Family',
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'Family BBQ at the park'

    def test_empty_roster_no_ops_cleanly(self, temp_db):
        # Mid-onboarding user with no children yet — candidates list
        # is empty, strip can't fire on a registered name, title and
        # kid pass through unchanged.
        temp_db.create_user("midflow@example.com", "g-mid", "Mid")
        user = temp_db.get_user_by_email("midflow@example.com")
        uid = user['id']
        # No add_child calls — roster is empty.
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Emmie -- Pre-K Picnic',
            start_time='2026-05-17',
            child_name='Emmie',
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        # No registered kids → "Emmie" not in roster → title NOT stripped
        # by the name-prefix pass. But generic-label pass also can't
        # fire on "Emmie --". Title survives unchanged.
        assert row['title'] == 'Emmie -- Pre-K Picnic'
        assert row['child_name'] == 'Emmie'

    def test_handles_apostrophe_in_registered_kid_name(self, temp_db):
        # Kid name with apostrophe ("Sa'id", "O'Brien"). The regex
        # uses re.escape on each candidate so apostrophes are matched
        # literally. Possessive form on the title side ('s) still works.
        temp_db.create_user("apos@example.com", "g-apos", "Apos")
        user = temp_db.get_user_by_email("apos@example.com")
        uid = user['id']
        temp_db.add_child(uid, "Sa'id")
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title="Sa'id -- science fair",
            start_time='2026-05-20',
            child_name="Sa'id",
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'science fair'
        assert row['child_name'] == "Sa'id"

    def test_multi_match_skips_override_but_strips_title(self, temp_db):
        # Cousin / blended-family case: two registered kids both with
        # first token 'Alex'. Title prefix says "Alex --" → ambiguous
        # which kid. Title still strips (the prefix is noise regardless),
        # but child_name override is skipped because we can't safely
        # disambiguate. Caller-supplied child_name wins.
        temp_db.create_user("blended@example.com", "g-blend", "Blend")
        user = temp_db.get_user_by_email("blended@example.com")
        uid = user['id']
        temp_db.add_child(uid, "Alex Morgan")
        temp_db.add_child(uid, "Alex Quinn")
        temp_db.add_pending_event(
            event_id=str(uuid.uuid4()),
            title='Alex -- soccer practice',
            start_time='2026-05-25',
            child_name='Alex Morgan',  # caller picked one
            user_id=uid,
        )
        row = self._get_event(temp_db, uid)
        assert row['title'] == 'soccer practice'  # strip still ran
        assert row['child_name'] == 'Alex Morgan'  # override skipped


# ============================================================================
# Phase A.3 — add_action_item canonicalizes child_name via resolver
# ============================================================================
class TestAddActionItemCanonicalization:
    """add_action_item routes raw child_name through the resolver."""

    def _setup_user_with_child(self, temp_db, child_name, **kwargs):
        temp_db.create_user("becky@example.com", "g-bk4", "Becky")
        user = temp_db.get_user_by_email("becky@example.com")
        temp_db.add_child(user['id'], child_name, **kwargs)
        return user['id']

    def _action_child_names(self, temp_db, user_id):
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT DISTINCT child_name FROM action_items "
                "WHERE user_id = ? ORDER BY child_name",
                (user_id,),
            )
            return [r[0] for r in cur.fetchall()]

    def test_first_token_collapse(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Vivienne')
        temp_db.add_action_item(
            item_id=str(uuid.uuid4()),
            task='Sign permission slip',
            user_id=uid,
            child_name='Vivienne Davis',
            source_email_id='gm-a1',
        )
        assert self._action_child_names(temp_db, uid) == ['Vivienne']

    def test_keyword_match(self, temp_db):
        uid = self._setup_user_with_child(
            temp_db, 'Benji', keywords=['benjamin']
        )
        temp_db.add_action_item(
            item_id=str(uuid.uuid4()),
            task='Bring snack',
            user_id=uid,
            child_name='Benjamin',
            source_email_id='gm-a2',
        )
        assert self._action_child_names(temp_db, uid) == ['Benji']

    def test_sentinel_passthrough(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.add_action_item(
            item_id=str(uuid.uuid4()),
            task='Read newsletter',
            user_id=uid,
            child_name='Family',
            source_email_id='gm-a3',
        )
        assert self._action_child_names(temp_db, uid) == ['Family']

    def test_unregistered_passthrough(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.add_action_item(
            item_id=str(uuid.uuid4()),
            task='RSVP playdate',
            user_id=uid,
            child_name='Margot',
            source_email_id='gm-a4',
        )
        assert self._action_child_names(temp_db, uid) == ['Margot']


# ============================================================================
# Phase A.3 — upsert_class_life_entry canonicalizes child_name
# ============================================================================
class TestUpsertClassLifeCanonicalization:
    """upsert_class_life_entry routes raw child_name through the resolver."""

    def _setup_user_with_child(self, temp_db, child_name, **kwargs):
        temp_db.create_user("becky@example.com", "g-bk5", "Becky")
        user = temp_db.get_user_by_email("becky@example.com")
        temp_db.add_child(user['id'], child_name, **kwargs)
        return user['id']

    def _class_life_child_names(self, temp_db, user_id):
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT DISTINCT child_name FROM class_life_history "
                "WHERE user_id = ? ORDER BY child_name",
                (user_id,),
            )
            return [r[0] for r in cur.fetchall()]

    def test_first_token_collapse(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Vivienne')
        temp_db.upsert_class_life_entry(
            user_id=uid,
            child_name='Vivienne Davis',
            narrative='Built a volcano in class today.',
            source_email_id='gm-c1',
        )
        assert self._class_life_child_names(temp_db, uid) == ['Vivienne']

    def test_keyword_match(self, temp_db):
        uid = self._setup_user_with_child(
            temp_db, 'Benji', keywords=['benjamin']
        )
        temp_db.upsert_class_life_entry(
            user_id=uid,
            child_name='Benjamin',
            narrative='Read aloud during morning meeting.',
            source_email_id='gm-c2',
        )
        assert self._class_life_child_names(temp_db, uid) == ['Benji']

    def test_sentinels_dropped_early(self, temp_db):
        """class_life sentinel short-circuit returns empty BEFORE the
        resolver runs. No row inserted."""
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        result = temp_db.upsert_class_life_entry(
            user_id=uid,
            child_name='Family',
            narrative='Whole class did show and tell.',
            source_email_id='gm-c3',
        )
        assert result == ''
        assert self._class_life_child_names(temp_db, uid) == []

    def test_unregistered_passthrough(self, temp_db):
        uid = self._setup_user_with_child(temp_db, 'Oliver')
        temp_db.upsert_class_life_entry(
            user_id=uid,
            child_name='Margot',
            narrative='Visited the firehouse.',
            source_email_id='gm-c4',
        )
        assert self._class_life_child_names(temp_db, uid) == ['Margot']


class TestChildCampField:
    """A dedicated `camp` field per child — captured in Settings (Kid Info)
    and onboarding so we can watch for that camp's emails. Parallel to
    `school`: free text, optional, NULL on rows that predate it."""

    def test_add_child_with_camp_persists(self, temp_db):
        uid = temp_db.create_user("camp1@x.com", "g-c1", "C1")
        temp_db.add_child(uid, "Maya", camp="Ramapo Day Camp")
        assert temp_db.get_user_children(uid)[0]["camp"] == "Ramapo Day Camp"

    def test_add_child_without_camp_is_none(self, temp_db):
        uid = temp_db.create_user("camp2@x.com", "g-c2", "C2")
        temp_db.add_child(uid, "Leo")
        assert temp_db.get_user_children(uid)[0]["camp"] is None

    def test_update_child_sets_camp(self, temp_db):
        uid = temp_db.create_user("camp3@x.com", "g-c3", "C3")
        cid = temp_db.add_child(uid, "Nina")
        temp_db.update_child(cid, camp="Asphalt Green Sports Camp")
        assert temp_db.get_user_children(uid)[0]["camp"] == "Asphalt Green Sports Camp"

    def test_camp_independent_of_school(self, temp_db):
        uid = temp_db.create_user("camp4@x.com", "g-c4", "C4")
        cid = temp_db.add_child(uid, "Theo", school="ECFS")
        school_after_add = temp_db.get_user_children(uid)[0]["school"]
        temp_db.update_child(cid, camp="Camp Walden")
        k = temp_db.get_user_children(uid)[0]
        assert k["camp"] == "Camp Walden"
        assert k["school"] == school_after_add  # camp update must not clobber school
        assert k["school"]  # still set


class TestInProgressRangeSurvival:
    """B-31 — A multi-day event whose start date has already passed but
    whose end_date is still in the future (an in-progress camp session,
    e.g. "June 25 - Aug 14") must keep surfacing in the week-ahead read."""

    def test_get_week_ahead_includes_in_progress_range(self, temp_db):
        uid = temp_db.create_user("camp@x.com", "g-ip1", "Camp")
        today = datetime.now()
        start = (today - timedelta(days=10)).strftime('%Y-%m-%d')
        end = (today + timedelta(days=30)).strftime('%Y-%m-%d')
        temp_db.add_pending_event(
            str(uuid.uuid4()), "Camp Walden session", start,
            end_time=end, all_day=True, user_id=uid,
        )
        titles = [e['title'] for e in temp_db.get_week_ahead_events(uid)]
        assert "Camp Walden session" in titles

    def test_get_week_ahead_excludes_fully_past(self, temp_db):
        uid = temp_db.create_user("past@x.com", "g-ip2", "Past")
        today = datetime.now()
        start = (today - timedelta(days=40)).strftime('%Y-%m-%d')
        end = (today - timedelta(days=10)).strftime('%Y-%m-%d')
        temp_db.add_pending_event(
            str(uuid.uuid4()), "Old finished camp", start,
            end_time=end, all_day=True, user_id=uid,
        )
        titles = [e['title'] for e in temp_db.get_week_ahead_events(uid)]
        assert "Old finished camp" not in titles

    def test_get_week_ahead_still_includes_future(self, temp_db):
        uid = temp_db.create_user("fut@x.com", "g-ip3", "Fut")
        start = (datetime.now() + timedelta(days=5)).strftime('%Y-%m-%d')
        temp_db.add_pending_event(
            str(uuid.uuid4()), "Future picnic", start, user_id=uid,
        )
        titles = [e['title'] for e in temp_db.get_week_ahead_events(uid)]
        assert "Future picnic" in titles
