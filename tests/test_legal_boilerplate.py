"""Legal/ToS boilerplate must never render as a to-do (2026-06-12,
jpkafenbaum). A SchoolDoc "Profile for Julian Kafenbaum ... is incomplete!"
email carried DocNetwork's full terms of service, and the parser stored 14
legal clauses as same-day (2026-06-19) parental tasks. Render-probe-verified
on real data (render-probe-jp-2026-06-12-a: STILL FAILS, 15 same-day rows).

Contract under test, at every durable chokepoint:
  * family_filters.is_legal_boilerplate_task — pure classifier, >= 1 strong
    or >= 2 weak signals; conservative (real school/camp to-dos never match).
  * apply_legal_boilerplate_guard — (kept, filtered) with
    _filter_reason='legal_boilerplate'; explicit user recovery wins.
  * Database read-filters: get_open_action_items + get_week_ahead_events
    drop stored legal rows fleet-wide WITHOUT a re-parse (rows stay in the
    store, recoverable; user_unhidden_at exempts).
  * Radar resolver: a legal-titled observation is stored + immediately
    dismissed (status_reason='legal_boilerplate') — recoverable, never an
    active item.
  * Radar extract prompt carries the never-a-thing rule.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from family_filters import (apply_legal_boilerplate_guard,
                            is_legal_boilerplate_task)

JP = 'jpkafenbaum@gmail.com'
DAY = '2026-06-19'
SUBJ = ("Profile for Julian Kafenbaum at Central Synagogue Nursery School "
        "is incomplete!")
SENDER = ("Central Synagogue Nursery School via SchoolDoc "
          "<noreply@schooldoc.com>")

# The EXACT observed extraction (render probe 2026-06-12, durable rows).
LEGAL_TASKS = [
    "Contact DocNetwork at legal@docnetwork.org or 734-619-8300 if you have "
    "questions about the Terms of Service",
    "Review DocNetwork's Copyright Dispute Policy at "
    "www.docnetwork.org/copyright",
    "Contact privacy@docnetwork.org if you believe a child under 16 has "
    "provided personal information",
    "Ensure your account registration information (including contact "
    "information and Company User ID) is accurate",
    "Obtain parent or guardian permission and have them agree to the Terms "
    "on your behalf if you are under 18",
    "Protect the security of your Company User ID, account, password and "
    "other credentials",
    "Ensure that each person you register for the Services or for whom you "
    "provide a wireless phone number has consented",
    "Abide by all copyright notices, trademark rules, information, and "
    "restrictions",
    "Consult with your wireless carrier to determine what rates, charges, "
    "fees, or costs may apply",
    "Read the terms and conditions and privacy policy of each third-party "
    "website you visit",
    "Ensure all User Submissions you post are accurate, complete, up to date",
    "Contact support@docnetwork.org immediately if you deleted your account "
    "by mistake",
    "Send written notice to opt out of the arbitration agreement to: "
    "5430 Data Ct Suite 250, Ann Arbor MI",
]

# Real parental to-dos that must NEVER match (conservative bar).
REAL_TASKS = [
    "Sign the permission slip and review the field-trip policy",
    "Update your contact information in Magnus Health",
    "Complete Julian's SchoolDoc profile",
    "Log in to SchoolDoc (app.schooldoc.com) and complete Julian "
    "Kafenbaum's incomplete profile",
    "RSVP to Mia's birthday party by Friday",
    "Complete Selby bus contract by Jun 1",
    "Agree to the terms of the bus contract",     # lowercase, real logistics
    "Join us for the services on Friday night",   # religious services
    "Bring 2 towels and a water bottle for camp",
    "Pay the spring tuition installment",
]


class TestClassifier:
    @pytest.mark.parametrize('task', LEGAL_TASKS)
    def test_every_observed_legal_clause_matches(self, task):
        assert is_legal_boilerplate_task(task) is True, task

    @pytest.mark.parametrize('task', REAL_TASKS)
    def test_real_todos_never_match(self, task):
        assert is_legal_boilerplate_task(task) is False, task

    def test_empty_and_none_are_not_boilerplate(self):
        assert is_legal_boilerplate_task('') is False
        assert is_legal_boilerplate_task(None) is False

    def test_single_weak_signal_keeps(self):
        # ONE weak signal alone is never enough.
        assert is_legal_boilerplate_task(
            "We'll sign Julian up on your behalf") is False


class TestApplyGuard:
    def test_split_and_reason(self):
        items = ([{'task': t, 'deadline': DAY} for t in LEGAL_TASKS[:3]]
                 + [{'task': REAL_TASKS[2], 'deadline': DAY}])
        kept, filtered = apply_legal_boilerplate_guard(items, 'action')
        assert [it['task'] for it in kept] == [REAL_TASKS[2]]
        assert len(filtered) == 3
        assert all(it['_filter_reason'] == 'legal_boilerplate'
                   for it in filtered)

    def test_events_judged_on_title(self):
        items = [{'title': LEGAL_TASKS[7], 'date': DAY},
                 {'title': 'Shabbat Sing', 'date': DAY}]
        kept, filtered = apply_legal_boilerplate_guard(items, 'event')
        assert [it['title'] for it in kept] == ['Shabbat Sing']
        assert len(filtered) == 1

    def test_user_recovery_wins(self):
        items = [{'task': LEGAL_TASKS[0], 'deadline': DAY,
                  'user_unhidden_at': '2026-06-12 09:00:00'}]
        kept, filtered = apply_legal_boilerplate_guard(items, 'action')
        assert kept == items and filtered == []

    def test_already_hidden_rows_left_to_caller(self):
        items = [{'task': LEGAL_TASKS[0], 'deadline': DAY,
                  'hidden_at': '2026-06-12 09:00:00'}]
        kept, filtered = apply_legal_boilerplate_guard(items, 'action')
        assert kept == items and filtered == []


@pytest.fixture
def jp_user(temp_db):
    temp_db.create_user(JP, f'g-{uuid.uuid4().hex[:8]}', 'JP')
    return temp_db.get_user_by_email(JP)


def _insert_action(db, uid, task, item_id=None, deadline=DAY):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "urgency, child_name, source_email_id, source_subject, item_type, "
            "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (item_id or uuid.uuid4().hex, uid, task, deadline, 'high',
             'Julian', 'sd-1', SUBJ, 'action', '2026-06-11 12:00:00'))


def _insert_event(db, uid, title, event_id=None, start=DAY):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, "
            "start_time, child_name, source_email_id, source_subject, "
            "source_sender) VALUES (?,?,?,?,?,?,?,?)",
            (event_id or uuid.uuid4().hex, uid, title, start, 'Julian',
             'sd-1', SUBJ, SENDER))


class TestDurableReadFilters:
    def test_open_action_items_drop_legal_rows(self, temp_db, jp_user):
        uid = jp_user['id']
        for t in LEGAL_TASKS:
            _insert_action(temp_db, uid, t)
        _insert_action(temp_db, uid, REAL_TASKS[3])
        tasks = [a['task'] for a in temp_db.get_open_action_items(uid)]
        assert tasks == [REAL_TASKS[3]]

    def test_week_ahead_events_drop_legal_rows(self, temp_db, jp_user):
        uid = jp_user['id']
        for t in LEGAL_TASKS:
            _insert_event(temp_db, uid, t)
        _insert_event(temp_db, uid, 'Shabbat Sing at school')
        titles = [e['title'] for e in temp_db.get_week_ahead_events(uid)]
        assert titles == ['Shabbat Sing at school']

    def test_user_unhidden_action_survives_the_read_filter(self, temp_db,
                                                           jp_user):
        uid = jp_user['id']
        _insert_action(temp_db, uid, LEGAL_TASKS[0], item_id='lb-rec-1')
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE action_items SET user_unhidden_at = ? "
                "WHERE item_id = ?", ('2026-06-12 09:00:00', 'lb-rec-1'))
        tasks = [a['task'] for a in temp_db.get_open_action_items(uid)]
        assert tasks == [LEGAL_TASKS[0]]

    def test_legal_rows_stay_in_the_store(self, temp_db, jp_user):
        # Read-filtered, never deleted: the row is still there for the
        # Hidden-footer pipeline pass to mark recoverably.
        uid = jp_user['id']
        _insert_action(temp_db, uid, LEGAL_TASKS[0], item_id='lb-keep-1')
        assert temp_db.get_open_action_items(uid) == []
        with temp_db._connection() as conn:
            row = conn.execute(
                "SELECT task FROM action_items WHERE item_id='lb-keep-1'"
            ).fetchone()
        assert row is not None


class TestRadar:
    def test_resolver_dismisses_legal_observation_recoverably(self, temp_db,
                                                              jp_user):
        from radar_resolver import resolve_run
        uid = jp_user['id']
        parsed = {'action_items': [
            {'task': LEGAL_TASKS[12], 'deadline': DAY, 'child': 'Julian',
             'source_email_id': 'sd-1'},
        ]}
        summary = resolve_run(temp_db, uid, JP, parsed, '2026-06-12')
        assert summary.get('legal_boilerplate') == 1
        assert temp_db.get_radar_items_for_user(uid, status='active') == []
        all_items = temp_db.get_radar_items_for_user(uid)
        assert len(all_items) == 1
        assert all_items[0]['status'] == 'dismissed'
        assert all_items[0]['status_reason'] == 'legal_boilerplate'

    def test_real_task_still_resolves_active(self, temp_db, jp_user):
        from radar_resolver import resolve_run
        uid = jp_user['id']
        parsed = {'action_items': [
            {'task': REAL_TASKS[3], 'deadline': DAY, 'child': 'Julian',
             'source_email_id': 'sd-1'},
        ]}
        resolve_run(temp_db, uid, JP, parsed, '2026-06-12')
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(active) == 1

    def test_extract_prompt_carries_the_rule(self):
        from radar_extract import build_extraction_prompt
        prompt = build_extraction_prompt(
            {'sender': SENDER, 'subject': SUBJ, 'body': 'x',
             'sent': '2026-06-11'}, [])
        assert 'terms of service' in prompt.lower()
        assert 'NEVER a thing' in prompt
