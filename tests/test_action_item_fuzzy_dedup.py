"""Regression for Alix's 2026-05-29 report: dismissed action items
reappear when a FOLLOW-UP email arrives with slightly different
wording.

Root cause (pre-fix): add_action_item dedup was source_email_id-only.
Two different emails about the same task got two different item_ids.
User's Dismiss only stuck to the first item_id; the second had no
dismiss state and rendered fresh in the next digest.

Fix: add a Stage 2 fuzzy-task dedup that matches by (user_id, deadline
date, item_type, fuzzy task wording). Mirrors the pattern
add_pending_event has used for events. Returns the existing item_id
(even if dismissed) so main.py's is_action_dismissed filter catches it.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


def test_followup_email_for_same_task_returns_existing_item_id(temp_db):
    """The original case from Alix's report."""
    uid = temp_db.create_user('a6@x.com', 'g-a6-fuzzy', 'A6')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Selby bus contract deadline by Jun 1',
        user_id=uid,
        deadline='2026-06-01',
        source_email_id='gmail-email-a',
        item_type='action',
    )
    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Complete Selby bus contract (if using Selby routes)',
        user_id=uid,
        deadline='2026-06-01',
        source_email_id='gmail-email-b',
        item_type='action',
    )
    assert item_b == item_a, (
        'fuzzy dedup must return existing item_id when task is similar '
        f'on same deadline; got new item={item_b}, expected {item_a}'
    )


def test_dismiss_persists_across_followup_emails(temp_db):
    """End-to-end: dismiss item from email 1 -> email 2 arrives -> dismiss
    still applies because both resolve to the same item_id."""
    uid = temp_db.create_user('dismiss@x.com', 'g-dismiss', 'D')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Submit Student Transportation Form for 2026-27',
        user_id=uid,
        deadline='2026-06-05',
        source_email_id='gmail-form-a',
        item_type='action',
    )
    assert temp_db.dismiss_action_item(uid, item_a)
    assert temp_db.is_action_dismissed(item_a)

    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Student Transportation Form due',
        user_id=uid,
        deadline='2026-06-05',
        source_email_id='gmail-form-b',
        item_type='action',
    )
    assert item_b == item_a
    assert temp_db.is_action_dismissed(item_b)


def test_different_deadlines_dont_collide(temp_db):
    """Same task wording but different deadlines = different tasks."""
    uid = temp_db.create_user('dates@x.com', 'g-dates', 'D')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Sign permission slip',
        user_id=uid,
        deadline='2026-06-01',
        source_email_id='trip-1',
    )
    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Sign permission slip',
        user_id=uid,
        deadline='2026-06-15',
        source_email_id='trip-2',
    )
    assert item_a != item_b


def test_genuinely_distinct_tasks_dont_merge(temp_db):
    """Different tasks on the same deadline must remain distinct."""
    uid = temp_db.create_user('distinct@x.com', 'g-distinct', 'D')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Pack swim gear',
        user_id=uid,
        deadline='2026-06-05',
        source_email_id='trip-a',
    )
    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Bring lunch money',
        user_id=uid,
        deadline='2026-06-05',
        source_email_id='trip-b',
    )
    assert item_a != item_b


def test_exact_source_email_id_match_still_wins(temp_db):
    """Stage 1 exact-source dedup must still fire."""
    uid = temp_db.create_user('exact@x.com', 'g-exact', 'E')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Sign field trip form',
        user_id=uid,
        deadline='2026-06-01',
        source_email_id='same-email',
    )
    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Sign field trip form',
        user_id=uid,
        deadline='2026-06-01',
        source_email_id='same-email',
    )
    assert item_a == item_b


def test_no_deadline_no_fuzzy_dedup(temp_db):
    """Conservative — no deadline = no FUZZY dedup. Near-duplicate (not
    exact) text on purpose: normalized-EXACT twins now collapse via Stage 2b
    regardless of deadline (2026-06-12 reminder-spam fix, see
    test_action_exact_twin_dedup.py); this test guards that the looser
    40%-overlap fuzzy match stays gated on a deadline."""
    uid = temp_db.create_user('nodate@x.com', 'g-nodate', 'N')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Buy supplies for the art project',
        user_id=uid,
        deadline=None,
        source_email_id='no-date-a',
    )
    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Buy supplies before the art class',
        user_id=uid,
        deadline=None,
        source_email_id='no-date-b',
    )
    assert item_a != item_b


def test_different_item_types_dont_merge(temp_db):
    """An action and a bring-item on the same deadline stay distinct under
    the FUZZY pass. Near-duplicate (not exact) text on purpose: normalized-
    EXACT twins now collapse across item_types via Stage 2b (2026-06-12
    reminder-spam fix); this test guards that the looser fuzzy match still
    respects item_type."""
    uid = temp_db.create_user('types@x.com', 'g-types', 'T')
    item_a = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Bring water bottle for the field trip',
        user_id=uid,
        deadline='2026-06-05',
        source_email_id='action-a',
        item_type='action',
    )
    item_b = temp_db.add_action_item(
        item_id=str(uuid.uuid4()),
        task='Bring water bottle and sunscreen lotion',
        user_id=uid,
        deadline='2026-06-05',
        source_email_id='bring-b',
        item_type='bring',
    )
    assert item_a != item_b
