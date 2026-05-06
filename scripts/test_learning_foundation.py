"""Test harness for the learning-foundation bundle (A3 + C2 + C1).

Runs against an isolated SQLite at /tmp/test_learning_foundation_*.db.
NEVER touches /var/data/dailynest.db.

Covers:
  - Schema migration applies cleanly (new tables + new columns)
  - Edit picker save logs C2 attribution_corrections rows
  - Kid correction triggers A3 propagation (extracted_entities + learned_senders)
  - Remove from edit page tags dismiss_signals.source = 'edit_page' AND
    logs a 'removed' attribution_correction row
  - Row-level Dismiss tags dismiss_signals.source = 'row' (default)
  - C1 resolver buckets correctly across confirmed / rejected / corrected /
    mixed / no_action when run against synthetic 7-day-old rows
"""

import os
import sys
import uuid
import sqlite3
from datetime import datetime, timedelta

# scripts/ is one level below project root — add it so we can import database etc.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Force isolated DB before importing app code.
TEST_DB = f"/tmp/test_learning_foundation_{os.getpid()}.db"
os.environ['DATABASE_PATH'] = TEST_DB
os.environ['SECRET_KEY'] = 'test-secret-for-learning-foundation'

if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

from database import Database
from digest_sender import signed_fix_url, signed_dismiss_url, signed_action_dismiss_url
from web_server import app


def section(label):
    print()
    print(f"=== {label} ===")


def assert_eq(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")
    print(f"  ✓ {label}: {actual!r}")


def assert_gte(actual, expected, label):
    if actual < expected:
        raise AssertionError(f"{label}: expected >= {expected}, got {actual}")
    print(f"  ✓ {label}: {actual} >= {expected}")


def main():
    db = Database()

    section("Seed: user, kids, event with WRONG kid")
    user_id = db.create_user(email='alix@test.com', google_id='gid', display_name='Alix')
    db.add_child(user_id, 'Cameron')
    db.add_child(user_id, 'Casey')
    db.add_child(user_id, 'Lucie')
    db.add_child(user_id, 'Jack')
    print(f"  user_id={user_id}")

    event_id = str(uuid.uuid4())
    sender = 'Dance with Miss Rachel <noreply@dance.com>'
    db.add_pending_event(
        event_id=event_id, user_id=user_id,
        title='Dance with Miss Rachel sign up tomorrow',
        start_time='2026-05-08', end_time=None,
        description='', all_day=True,
        child_name='Jack',  # WRONG — should be Lucie
        source_email_id='msg-dance-001',
        source_subject='Dance with Miss Rachel - registration',
        source_sender=sender,
    )
    # Seed extracted_entities under from_kid (Jack) — these came from this email
    # and should get decremented when the user reassigns to Lucie.
    db_conn = sqlite3.connect(TEST_DB)
    db_conn.execute(
        "INSERT INTO extracted_entities (id, user_id, child_name, entity_type, name, "
        "name_normalized, role_hint, source_email_id, mention_count) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), user_id, 'Jack', 'activity', 'Dance with Miss Rachel',
         'dance with miss rachel', None, 'msg-dance-001', 5),
    )
    db_conn.execute(
        "INSERT INTO extracted_entities (id, user_id, child_name, entity_type, name, "
        "name_normalized, role_hint, source_email_id, mention_count) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), user_id, 'Jack', 'person', 'Miss Rachel',
         'miss rachel', 'teacher', 'msg-dance-001', 3),
    )
    db_conn.commit()
    db_conn.close()
    print(f"  event_id={event_id}, currently attributed to Jack")
    print(f"  pre-existing extracted_entities under Jack tied to this email: 2 rows")

    section("Edit save: change kid Jack -> Lucie via fix_item_apply")
    import urllib.parse as up
    url = signed_fix_url('https://dailynest.io', user_id, 'event', event_id)
    qs = dict(up.parse_qsl(up.urlparse(url).query))
    client = app.test_client()
    resp = client.post(
        f'/fix-item/event/{event_id}/apply?u={user_id}&t={qs["t"]}',
        data={'new_child': 'Lucie', 'new_date': '2026-05-08', 'new_time': ''},
    )
    assert_eq(resp.status_code, 200, "apply route returns 200")

    # Confirm pending_events row got updated.
    ev = db.get_pending_event(event_id)
    assert_eq(ev['child_name'], 'Lucie', "pending_events.child_name updated")

    section("C2: attribution_corrections row written")
    conn = sqlite3.connect(TEST_DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM attribution_corrections WHERE user_id = ? ORDER BY id",
        (user_id,),
    ).fetchall()
    print(f"  rows: {len(rows)}")
    for r in rows:
        print(f"    field_changed={r['field_changed']!r} from={r['from_value']!r} to={r['to_value']!r} sender_domain={r['sender_domain']!r}")
    assert_gte(len(rows), 1, "at least one C2 row")
    kid_rows = [r for r in rows if r['field_changed'] == 'kid']
    assert_eq(len(kid_rows), 1, "one 'kid' field row")
    assert_eq(kid_rows[0]['from_value'], 'Jack', "kid from_value")
    assert_eq(kid_rows[0]['to_value'], 'Lucie', "kid to_value")
    assert_eq(kid_rows[0]['sender_domain'], 'dance.com', "sender_domain extracted")

    section("A3: extracted_entities propagation")
    jack_rows = conn.execute(
        "SELECT * FROM extracted_entities WHERE user_id = ? AND child_name = 'Jack' "
        "AND source_email_id = 'msg-dance-001' ORDER BY name",
        (user_id,),
    ).fetchall()
    lucie_rows = conn.execute(
        "SELECT * FROM extracted_entities WHERE user_id = ? AND child_name = 'Lucie' "
        "AND source_email_id = 'msg-dance-001' ORDER BY name",
        (user_id,),
    ).fetchall()
    print(f"  Jack entities (post): {[(r['name'], r['mention_count']) for r in jack_rows]}")
    print(f"  Lucie entities (post): {[(r['name'], r['mention_count']) for r in lucie_rows]}")
    assert_eq(jack_rows[0]['mention_count'], 4, "Jack 'Dance' decremented (5 -> 4)")
    assert_eq(jack_rows[1]['mention_count'], 2, "Jack 'Miss Rachel' decremented (3 -> 2)")
    assert_eq(len(lucie_rows), 2, "Lucie now has both entities")
    assert_eq(lucie_rows[0]['mention_count'], 3, "Lucie 'Dance' got +3 boost")
    assert_eq(lucie_rows[1]['mention_count'], 3, "Lucie 'Miss Rachel' got +3 boost")

    section("A3: learned_senders bound")
    ls_rows = conn.execute(
        "SELECT * FROM learned_senders WHERE user_id = ? AND domain = 'dance.com'",
        (user_id,),
    ).fetchall()
    assert_eq(len(ls_rows), 1, "exactly one learned_senders row")
    assert_eq(ls_rows[0]['classification'], 'kid_relevant', "classification = 'kid_relevant'")
    assert_gte(ls_rows[0]['confidence'], 1, "confidence >= 1")

    section("Remove from Edit page: source='edit_page' tagged on dismiss_signals")
    # Different event for the remove flow.
    event2_id = str(uuid.uuid4())
    db.add_pending_event(
        event_id=event2_id, user_id=user_id,
        title='Junk school event', start_time='2026-05-09',
        description='', all_day=True, child_name='Jack',
        source_email_id='msg-junk-001',
        source_subject='Reminder',
        source_sender='Spam School <noreply@spamy.school.edu>',
    )
    # Hit the dismiss endpoint with source=edit_page
    remove_url = signed_dismiss_url('https://dailynest.io', user_id, event2_id) + '&source=edit_page'
    qs2 = dict(up.parse_qsl(up.urlparse(remove_url).query))
    resp = client.get(f'/event/{event2_id}/dismiss?u={user_id}&t={qs2["t"]}&source=edit_page')
    assert_eq(resp.status_code, 200, "dismiss route returns 200")

    ds_rows = conn.execute(
        "SELECT source FROM dismiss_signals WHERE user_id = ? AND item_id = ?",
        (user_id, event2_id),
    ).fetchall()
    assert_eq(len(ds_rows), 1, "exactly one dismiss_signals row")
    assert_eq(ds_rows[0]['source'], 'edit_page', "dismiss_signals.source = 'edit_page'")

    rem_rows = conn.execute(
        "SELECT * FROM attribution_corrections WHERE user_id = ? AND item_id = ? "
        "AND field_changed = 'removed'",
        (user_id, event2_id),
    ).fetchall()
    assert_eq(len(rem_rows), 1, "'removed' attribution_correction row written")

    section("Row-level Dismiss: source='row' (default)")
    event3_id = str(uuid.uuid4())
    db.add_pending_event(
        event_id=event3_id, user_id=user_id,
        title='Another event', start_time='2026-05-10',
        description='', all_day=True, child_name='Casey',
        source_email_id='msg-row-001',
        source_subject='Test',
        source_sender='Some sender <foo@bar.com>',
    )
    remove_url3 = signed_dismiss_url('https://dailynest.io', user_id, event3_id)
    qs3 = dict(up.parse_qsl(up.urlparse(remove_url3).query))
    resp = client.get(f'/event/{event3_id}/dismiss?u={user_id}&t={qs3["t"]}')
    assert_eq(resp.status_code, 200, "row-level dismiss returns 200")
    ds3_rows = conn.execute(
        "SELECT source FROM dismiss_signals WHERE user_id = ? AND item_id = ?",
        (user_id, event3_id),
    ).fetchall()
    assert_eq(ds3_rows[0]['source'], 'row', "row-level dismiss source = 'row'")
    rem3 = conn.execute(
        "SELECT * FROM attribution_corrections WHERE user_id = ? AND item_id = ? "
        "AND field_changed = 'removed'",
        (user_id, event3_id),
    ).fetchall()
    assert_eq(len(rem3), 0, "row-level dismiss does NOT log a 'removed' correction")

    section("C1 resolver: synthetic 7-day-old rows -> correct buckets")
    # Insert classification_outcomes rows backdated 8 days, with various
    # downstream states, and verify the resolver classifies each correctly.
    # Close the open inspection conn first — db.X() calls open their own.
    conn.close()
    backdated = (datetime.now() - timedelta(days=8)).strftime('%Y-%m-%d %H:%M:%S')

    test_user_2 = db.create_user(email='cohort@test.com', google_id='gid2',
                                  display_name='Cohort')

    # Pre-stage all the items via Database methods (so each call uses its
    # own connection cleanly without lock contention).
    sei_corrected = 'msg-resolve-corrected'
    test_event = str(uuid.uuid4())
    db.add_pending_event(
        event_id=test_event, user_id=test_user_2,
        title='To be corrected', start_time='2026-05-08',
        description='', all_day=True, child_name='Cameron',
        source_email_id=sei_corrected,
        source_subject='', source_sender='X <x@school.com>',
    )

    sei_confirmed = 'msg-resolve-confirmed'
    confirmed_action_id = str(uuid.uuid4())
    db.add_action_item(
        item_id=confirmed_action_id, user_id=test_user_2,
        task='Confirm me', deadline='2026-05-08',
        urgency='low', child_name='Cameron',
        source_email_id=sei_confirmed,
    )
    db.mark_action_done(confirmed_action_id)

    sei_rejected = 'msg-resolve-rejected'
    rejected_event_id = str(uuid.uuid4())
    db.add_pending_event(
        event_id=rejected_event_id, user_id=test_user_2,
        title='Dismiss me', start_time='2026-05-08',
        description='', all_day=True, child_name='Cameron',
        source_email_id=sei_rejected,
        source_subject='', source_sender='Y <y@school.com>',
    )
    db.dismiss_event(test_user_2, rejected_event_id)

    sei_mixed = 'msg-resolve-mixed'
    mixed_action_id = str(uuid.uuid4())
    db.add_action_item(
        item_id=mixed_action_id, user_id=test_user_2,
        task='Mixed action', deadline='2026-05-08',
        urgency='low', child_name='Cameron',
        source_email_id=sei_mixed,
    )
    db.mark_action_done(mixed_action_id)
    mixed_event_id = str(uuid.uuid4())
    db.add_pending_event(
        event_id=mixed_event_id, user_id=test_user_2,
        title='Mixed event', start_time='2026-05-08',
        description='', all_day=True, child_name='Cameron',
        source_email_id=sei_mixed,
        source_subject='', source_sender='Z <z@school.com>',
    )

    sei_no_action = 'msg-resolve-noaction'
    no_action_event_id = str(uuid.uuid4())
    db.add_pending_event(
        event_id=no_action_event_id, user_id=test_user_2,
        title='Ignored', start_time='2026-05-08',
        description='', all_day=True, child_name='Cameron',
        source_email_id=sei_no_action,
        source_subject='', source_sender='Q <q@school.com>',
    )

    sei_suppressed = 'msg-resolve-suppressed'

    # Now batch the direct sqlite INSERTs in a single short-lived conn.
    direct = sqlite3.connect(TEST_DB)
    direct.executescript(
        "INSERT INTO classification_outcomes (user_id, source_email_id, sender_domain, "
        "classifier_decision, items_extracted_count, created_at) VALUES "
        f"('{test_user_2}', '{sei_corrected}', 'school.com', 'kid_relevant', 1, '{backdated}'),"
        f"('{test_user_2}', '{sei_confirmed}', 'school.com', 'kid_relevant', 1, '{backdated}'),"
        f"('{test_user_2}', '{sei_rejected}',  'school.com', 'kid_relevant', 1, '{backdated}'),"
        f"('{test_user_2}', '{sei_mixed}',     'school.com', 'kid_relevant', 2, '{backdated}'),"
        f"('{test_user_2}', '{sei_no_action}', 'school.com', 'kid_relevant', 1, '{backdated}'),"
        f"('{test_user_2}', '{sei_suppressed}','spam.com',   'auto_suppressed_by_dismiss_rule', 0, '{backdated}');"
        "\n"
        "INSERT INTO attribution_corrections (user_id, item_id, item_kind, source_email_id, sender_domain, field_changed, from_value, to_value) VALUES "
        f"('{test_user_2}', '{test_event}',       'event', '{sei_corrected}', 'school.com', 'kid', 'Cameron', 'Lucie'),"
        f"('{test_user_2}', '{mixed_event_id}',   'event', '{sei_mixed}',     'school.com', 'kid', 'Cameron', 'Lucie');"
    )
    direct.commit()
    direct.close()

    # Run the resolver.
    summary = db.resolve_classification_outcomes(observation_days=7)
    print(f"  resolver summary: {summary}")
    assert_gte(summary['rows_resolved'], 6, "resolver processed >=6 rows")

    # Verify each test row got the right user_action.
    conn = sqlite3.connect(TEST_DB)
    conn.row_factory = sqlite3.Row
    def get_action(sei):
        r = conn.execute(
            "SELECT user_action FROM classification_outcomes "
            "WHERE source_email_id = ?", (sei,)
        ).fetchone()
        return r['user_action'] if r else None

    assert_eq(get_action(sei_corrected), 'corrected', "row 1 -> corrected")
    assert_eq(get_action(sei_confirmed), 'confirmed', "row 2 -> confirmed")
    assert_eq(get_action(sei_rejected), 'rejected', "row 3 -> rejected")
    assert_eq(get_action(sei_mixed), 'mixed', "row 4 (confirmed+corrected) -> mixed")
    assert_eq(get_action(sei_no_action), 'no_action', "row 5 -> no_action")
    assert_eq(get_action(sei_suppressed), 'no_action', "row 6 (auto_suppressed) -> no_action")

    section("ALL CHECKS PASSED")
    print(f"  test DB: {TEST_DB}")
    print(f"  Cleaning up...")
    conn.close()
    os.remove(TEST_DB)
    print(f"  Done.")


if __name__ == '__main__':
    main()
