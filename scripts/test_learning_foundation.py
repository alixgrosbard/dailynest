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

    conn.close()

    # =================================================================
    # GATE-2 ASSERTIONS — A1 + C5 lite
    # =================================================================

    section("(a) A1: 3rd dismiss within 30 days triggers suppression")
    a1_user = db.create_user(email='a1_target@test.com', google_id='gid_a1', display_name='A1 Test')
    spammy_domain = 'spammy-school.edu'

    direct = sqlite3.connect(TEST_DB)
    for i in range(3):
        direct.execute(
            "INSERT INTO dismiss_signals (user_id, item_kind, item_id, "
            "sender_domain, sender_normalized, dismissed_at) "
            "VALUES (?, 'event', ?, ?, ?, datetime('now', '-7 days'))",
            (a1_user, f'item-{i}', spammy_domain, f'noreply{i}@{spammy_domain}'),
        )
    direct.commit()
    direct.close()

    count = db.count_recent_dismisses_for_sender_domain(a1_user, spammy_domain, days=30)
    assert_eq(count, 3, "count_recent_dismisses returns 3")

    from smart_scanner import (
        SmartScanner, DISMISS_RULE_THRESHOLD, DISMISS_RULE_WINDOW_DAYS,
        PERSONAL_DOMAINS as A1_PERSONAL,
    )
    assert_eq(DISMISS_RULE_THRESHOLD, 3, "module constant: threshold")
    assert_eq(DISMISS_RULE_WINDOW_DAYS, 30, "module constant: window days")
    assert A1_PERSONAL == {'gmail.com', 'yahoo.com', 'hotmail.com', 'icloud.com'}, \
        "module constant: PERSONAL_DOMAINS matches gate-2 spec"
    print(f"  ✓ PERSONAL_DOMAINS = {sorted(A1_PERSONAL)}")

    def _make_scanner(user_id):
        # Bypass __init__ — needs Gmail client + Anthropic key. The
        # pre-filter doesn't touch those.
        s = SmartScanner.__new__(SmartScanner)
        s.user_id = user_id
        s.db = db
        s.gmail = None
        s.service = None
        s.client = None
        s.model = 'test'
        s.batch_size = 50
        return s

    # Force this test user into A1-on by patching is_enabled. The
    # deterministic hash might roll either way; we want this assertion
    # to fail-stop on the dismiss-rule, not on cohort assignment.
    import experiments as _exp
    _orig_is_enabled = _exp.is_enabled
    _exp.is_enabled = lambda exp, uid: True if exp == 'dismiss_filter' else _orig_is_enabled(exp, uid)

    spam_email = {
        'id': 'gmail-msg-spammy-1',
        'sender': f'Newsletter <hello@{spammy_domain}>',
        'subject': 'New parent updates this week',
        'snippet': 'lots of news from school',
    }
    auto_ids, needs_class = _make_scanner(a1_user)._keyword_pre_filter([spam_email])
    assert_eq(len(auto_ids), 0, "spam email NOT in auto_include")
    assert_eq(len(needs_class), 0, "spam email NOT in needs_classification (suppressed)")

    direct = sqlite3.connect(TEST_DB)
    direct.row_factory = sqlite3.Row
    co_row = direct.execute(
        "SELECT * FROM classification_outcomes WHERE user_id = ? AND source_email_id = ?",
        (a1_user, 'gmail-msg-spammy-1'),
    ).fetchone()
    direct.close()
    if co_row is None:
        raise AssertionError("classification_outcomes row NOT written for suppressed email")
    print(f"  ✓ classification_outcomes row written")
    assert_eq(co_row['classifier_decision'], 'auto_suppressed_by_dismiss_rule',
              "classifier_decision = auto_suppressed_by_dismiss_rule")
    assert_eq(co_row['items_extracted_count'], 0, "items_extracted_count = 0")
    assert_eq(co_row['sender_domain'], spammy_domain, "sender_domain logged")

    # Edge: 2 dismisses < threshold → no suppression.
    a1_user_2 = db.create_user(email='a1_threshold@test.com', google_id='gid_a1_2', display_name='Below threshold')
    direct = sqlite3.connect(TEST_DB)
    for i in range(2):
        direct.execute(
            "INSERT INTO dismiss_signals (user_id, item_kind, item_id, "
            "sender_domain, sender_normalized, dismissed_at) "
            "VALUES (?, 'event', ?, ?, ?, datetime('now', '-5 days'))",
            (a1_user_2, f'item-below-{i}', spammy_domain, f'noreply{i}@{spammy_domain}'),
        )
    direct.commit()
    direct.close()
    spam_email_2 = {**spam_email, 'id': 'gmail-msg-spammy-below-2'}
    auto_ids2, needs_class2 = _make_scanner(a1_user_2)._keyword_pre_filter([spam_email_2])
    assert_eq(len(needs_class2), 1, "below-threshold email passes through to classifier")
    print(f"  ✓ 2 dismisses (below threshold) → not suppressed")

    section("(b) Personal domains bypass the dismiss rule")
    personal_email = {
        'id': 'gmail-msg-personal-1',
        'sender': 'Coach Mike <coach.mike@gmail.com>',
        'subject': 'Soccer practice this week',
        'snippet': 'See you Tuesday',
    }
    direct = sqlite3.connect(TEST_DB)
    for i in range(3):
        direct.execute(
            "INSERT INTO dismiss_signals (user_id, item_kind, item_id, "
            "sender_domain, sender_normalized, dismissed_at) "
            "VALUES (?, 'event', ?, 'gmail.com', ?, datetime('now', '-3 days'))",
            (a1_user, f'item-personal-{i}', f'someone{i}@gmail.com'),
        )
    direct.commit()
    direct.close()
    auto_p, needs_p = _make_scanner(a1_user)._keyword_pre_filter([personal_email])
    assert_eq(len(needs_p), 1, "gmail.com email passes through (not suppressed)")
    print(f"  ✓ gmail.com bypassed even with 3 dismisses present")

    section("(c) Tier 1 (A1) fires BEFORE Tier 2 (learned_senders)")
    direct = sqlite3.connect(TEST_DB)
    direct.execute(
        "INSERT INTO learned_senders (user_id, domain, classification, confidence) "
        "VALUES (?, ?, 'school:elementary', 5)",
        (a1_user, spammy_domain),
    )
    direct.commit()
    direct.close()
    spam_with_learned = {**spam_email, 'id': 'gmail-msg-spammy-with-learned'}
    auto_l, needs_l = _make_scanner(a1_user)._keyword_pre_filter([spam_with_learned])
    assert_eq(len(auto_l), 0, "did NOT auto-include via Tier 2 learned_senders")
    assert_eq(len(needs_l), 0, "did NOT pass to classifier (suppressed by Tier 1)")
    direct = sqlite3.connect(TEST_DB)
    direct.row_factory = sqlite3.Row
    co_l = direct.execute(
        "SELECT classifier_decision FROM classification_outcomes "
        "WHERE source_email_id = ?",
        ('gmail-msg-spammy-with-learned',),
    ).fetchone()
    direct.close()
    assert_eq(co_l['classifier_decision'], 'auto_suppressed_by_dismiss_rule',
              "Tier 1 suppression won over Tier 2 auto-include")

    _exp.is_enabled = _orig_is_enabled

    section("(d) C5 hash-split: ~70/30 across 100 synthetic users")
    on_count = 0
    off_count = 0
    for i in range(100):
        uid = f"synthetic-user-{i:03d}"
        if _exp.is_enabled('dismiss_filter', uid):
            on_count += 1
        else:
            off_count += 1
    print(f"  on={on_count}, off={off_count} (expected ~70/30)")
    if not (60 <= on_count <= 80):
        raise AssertionError(f"hash split out of expected range: on={on_count}")
    print(f"  ✓ on cohort within [60, 80]")
    if not (20 <= off_count <= 40):
        raise AssertionError(f"hash split out of expected range: off={off_count}")
    print(f"  ✓ off cohort within [20, 40]")

    for i in range(0, 100, 17):
        uid = f"synthetic-user-{i:03d}"
        if _exp.is_enabled('dismiss_filter', uid) != _exp.is_enabled('dismiss_filter', uid):
            raise AssertionError(f"is_enabled non-deterministic for {uid}")
    print(f"  ✓ deterministic across calls")

    # =================================================================
    # SHIP 1 ASSERTIONS — sender-kid binding (gate 3)
    # =================================================================

    from claude_parser import ClaudeParser as _ClaudeParser

    def _make_parser(user_id, kids):
        # Bypass __init__ — Anthropic client not needed for the
        # binding-block formatter. We're testing the prompt-render
        # surface, not making LLM calls.
        p = _ClaudeParser.__new__(_ClaudeParser)
        p.model = 'test'
        p.user_name = None
        p.priorities = []
        p.watch_keywords = []
        p.skip_topics = []
        p.known_children = [{'name': k} for k in kids]
        p.user_id = user_id
        p.db = db
        return p

    def _correct_kid(user_id, sender, msg_id, from_kid, to_kid, day):
        eid = str(uuid.uuid4())
        db.add_pending_event(
            event_id=eid, user_id=user_id, title=f'Event {msg_id}',
            start_time=f'2026-05-{day:02d}', description='',
            all_day=True, child_name=from_kid, source_email_id=msg_id,
            source_subject='S', source_sender=sender,
        )
        it = db.get_pending_event(eid)
        return db.propagate_kid_correction(
            user_id=user_id, item=it, from_kid=from_kid, to_kid=to_kid,
        )

    section("(13) User corrects Jack→Lucie on soccerclub.com — binding written")
    s13_user = db.create_user(email='s13@test.com', google_id='gs13', display_name='S13')
    db.add_child(s13_user, 'Jack')
    db.add_child(s13_user, 'Lucie')
    result = _correct_kid(s13_user, 'Coach <coach@soccerclub.com>',
                          'msg-soccer-1', 'Jack', 'Lucie', 15)
    assert_eq(result['binding_written'], 1, "binding_written = 1 in summary dict")
    bindings = db.list_sender_kid_bindings_grouped(s13_user, limit=30)
    assert_eq(len(bindings), 1, "exactly one binding for s13_user")
    assert_eq(bindings[0]['domain'], 'soccerclub.com', "binding domain")
    assert_eq(bindings[0]['mode'], 'single', "binding mode = single")
    assert_eq(bindings[0]['default_kid'], 'Lucie', "binding default_kid = Lucie")

    section("(14) Parser sees binding context for soccerclub.com")
    parser = _make_parser(s13_user, ['Jack', 'Lucie'])
    block = parser._format_sender_kid_bindings_block()
    if 'soccerclub.com → Lucie' not in block:
        raise AssertionError(f"Missing binding line. Block: {block!r}")
    if 'SENDER-KID ROUTING PRIORS' not in block:
        raise AssertionError("Missing block header")
    if 'Single-kid bindings' not in block:
        raise AssertionError("Missing single-kid section")
    print(f"  ✓ binding line present: 'soccerclub.com → Lucie'")
    print(f"  ✓ block header + single-kid section both rendered")

    section("(15) Conflict-resolution rule text in prompt block")
    # Gate-1 decision #3: email-content-wins. The block asserts the
    # rule textually so the LLM follows it. We verify the text is in
    # the block; LLM compliance is gated by prompt instruction.
    if 'content explicitly names a registered kid, that kid wins' not in block:
        raise AssertionError("content-wins rule text missing from block")
    if 'tiebreakers for ambiguous content, not overrides' not in block:
        raise AssertionError("tiebreaker framing missing from block")
    print(f"  ✓ content-wins rule text present in block")
    print(f"  ✓ tiebreaker framing present in block")

    section("(16) Multi-kid sender — 1→2→3 corrections; tie-break by first-corrected")
    s16_user = db.create_user(email='s16@test.com', google_id='gs16', display_name='S16')
    for k in ('Jack', 'Lucie', 'Cameron', 'Casey'):
        db.add_child(s16_user, k)

    # 1st correction → Lucie
    _correct_kid(s16_user, 'X <x@dance.com>', 'msg-d-1', 'Jack', 'Lucie', 15)
    bind = db.list_sender_kid_bindings_grouped(s16_user)
    assert_eq(len(bind), 1, "1 sender after 1st correction")
    assert_eq(bind[0]['mode'], 'single', "mode=single after 1 correction")
    assert_eq(bind[0]['default_kid'], 'Lucie', "default=Lucie after 1 correction")

    # 2nd correction → Cameron (different kid, same sender, after a delay
    # so created_at differs). Under the 2026-05-12 threshold change,
    # 2 distinct kids on the same sender flips to mode='multi' (was
    # single under the old 3+ threshold).
    import time as _time
    _time.sleep(1)  # ensure created_at strictly later for the 2nd row
    _correct_kid(s16_user, 'X <x@dance.com>', 'msg-d-2', 'Jack', 'Cameron', 16)
    bind = db.list_sender_kid_bindings_grouped(s16_user)
    assert_eq(bind[0]['mode'], 'multi', "mode=multi at 2 distinct kids (threshold is now 2+)")
    if bind[0]['default_kid'] is not None:
        raise AssertionError(f"default_kid must be None for multi (got {bind[0]['default_kid']!r})")
    if set(bind[0]['kids']) != {'Lucie', 'Cameron'}:
        raise AssertionError(f"kids should be Lucie+Cameron (got {bind[0]['kids']})")
    print(f"  ✓ 2 distinct kids triggers multi-kid mode; no default applied")

    # 3rd correction → Casey (still multi, kids list grows to 3).
    _time.sleep(1)
    _correct_kid(s16_user, 'X <x@dance.com>', 'msg-d-3', 'Jack', 'Casey', 17)
    bind = db.list_sender_kid_bindings_grouped(s16_user)
    assert_eq(bind[0]['mode'], 'multi', "mode=multi remains at 3+ kids")
    if bind[0]['default_kid'] is not None:
        raise AssertionError(f"default_kid must be None for multi (got {bind[0]['default_kid']!r})")
    if set(bind[0]['kids']) != {'Lucie', 'Cameron', 'Casey'}:
        raise AssertionError(f"all 3 kids listed (got {bind[0]['kids']})")
    print(f"  ✓ 3rd kid extends the kids list; mode stays multi")

    # 2 distinct kids with uneven correction_count distribution: under
    # the old 3+ threshold this exercised the count + age tiebreaker
    # (Cameron would win 5 vs 1). Under the new 2+ threshold, 2 kids
    # is enough to enter multi mode regardless of correction_count
    # imbalance. The tiebreaker is no longer reachable through 2 kids
    # but is preserved in the function as a defensive default-picker
    # for any future threshold change.
    s16b_user = db.create_user(email='s16b@test.com', google_id='gs16b', display_name='S16b')
    for k in ('Jack', 'Lucie', 'Cameron'): db.add_child(s16b_user, k)
    for i in range(5):
        _correct_kid(s16b_user, 'Y <y@swim.com>', f'msg-s-{i}', 'Jack', 'Cameron', 10 + i)
    _correct_kid(s16b_user, 'Y <y@swim.com>', 'msg-s-99', 'Jack', 'Lucie', 20)
    bind_b = db.list_sender_kid_bindings_grouped(s16b_user)
    assert_eq(bind_b[0]['mode'], 'multi', "mode=multi at 2 distinct kids (count imbalance does not affect mode)")
    if bind_b[0]['default_kid'] is not None:
        raise AssertionError(f"default_kid must be None for multi (got {bind_b[0]['default_kid']!r})")
    if set(bind_b[0]['kids']) != {'Cameron', 'Lucie'}:
        raise AssertionError(f"kids should be Cameron+Lucie (got {bind_b[0]['kids']})")
    print(f"  ✓ 2 kids with uneven counts still flip to multi (count imbalance ignored)")

    # Render the multi-kid block in the prompt and verify shape.
    parser_multi = _make_parser(s16_user, ['Jack', 'Lucie', 'Cameron', 'Casey'])
    multi_block = parser_multi._format_sender_kid_bindings_block()
    if 'Multi-kid senders' not in multi_block:
        raise AssertionError("multi-kid section header missing")
    if 'dance.com' not in multi_block:
        raise AssertionError("multi-kid sender domain missing from block")
    for k in ('Lucie', 'Cameron', 'Casey'):
        if k not in multi_block:
            raise AssertionError(f"kid {k} missing from multi-kid line")
    print(f"  ✓ multi-kid sender renders correctly in prompt block")

    section("(17) Tier 2 auto-include treats 'kid_relevant' as include")
    s17_user = db.create_user(email='s17@test.com', google_id='gs17', display_name='S17')
    db.add_child(s17_user, 'Lucie')
    direct = sqlite3.connect(TEST_DB)
    direct.execute(
        "INSERT INTO learned_senders (user_id, domain, classification, confidence) "
        "VALUES (?, ?, 'kid_relevant', 1)",
        (s17_user, 'kid-relevant-test.com'),
    )
    direct.commit()
    direct.close()

    from smart_scanner import SmartScanner as _SS
    s17_scanner = _SS.__new__(_SS)
    s17_scanner.user_id = s17_user
    s17_scanner.db = db
    s17_scanner.gmail = None
    s17_scanner.service = None
    s17_scanner.client = None
    s17_scanner.model = 'test'
    s17_scanner.batch_size = 50

    test_email = {
        'id': 'msg-kid-relevant-1',
        'sender': 'Sender <hello@kid-relevant-test.com>',
        'subject': 'School newsletter',
        'snippet': 'Some content',
    }
    auto, needs = s17_scanner._keyword_pre_filter([test_email])
    assert_eq(len(auto), 1, "kid_relevant cache hit → auto-included")
    assert_eq(len(needs), 0, "did NOT pass to LLM classifier")
    if auto[0] != 'msg-kid-relevant-1':
        raise AssertionError(f"wrong email auto-included: {auto[0]}")
    print(f"  ✓ Tier 2 auto-include now triggers on 'kid_relevant'")

    # Negative control: 'skip' classification still blocks (existing
    # behavior preserved by the new explicit OR condition).
    direct = sqlite3.connect(TEST_DB)
    direct.execute(
        "INSERT INTO learned_senders (user_id, domain, classification, confidence) "
        "VALUES (?, ?, 'skip', 5)",
        (s17_user, 'definitely-skip.com'),
    )
    direct.commit()
    direct.close()
    skip_email = {
        'id': 'msg-skip-1',
        'sender': 'Spam <s@definitely-skip.com>',
        'subject': 'Skip me',
        'snippet': 'irrelevant',
    }
    auto2, needs2 = s17_scanner._keyword_pre_filter([skip_email])
    assert_eq(len(auto2), 0, "skip still suppresses (existing behavior preserved)")
    assert_eq(len(needs2), 0, "skip not sent to classifier either")
    print(f"  ✓ 'skip' classification still works")

    # Negative control: 'school:Brearley' still auto-includes (existing).
    direct = sqlite3.connect(TEST_DB)
    direct.execute(
        "INSERT INTO learned_senders (user_id, domain, classification, confidence) "
        "VALUES (?, ?, 'school:Brearley', 3)",
        (s17_user, 'brearley.org'),
    )
    direct.commit()
    direct.close()
    school_email = {
        'id': 'msg-school-1',
        'sender': 'Brearley <newsletter@brearley.org>',
        'subject': 'Weekly newsletter',
        'snippet': 'School news',
    }
    auto3, needs3 = s17_scanner._keyword_pre_filter([school_email])
    assert_eq(len(auto3), 1, "school:* still auto-includes (existing behavior)")
    print(f"  ✓ 'school:*' classification still auto-includes")

    section("(18) Regression: clean-user prompt block is byte-empty")
    # The riskiest part of Ship 1 was the prompt insertion. Confirm the
    # block returns '' for a user with no bindings, so the assembled
    # prompt is byte-identical to pre-Ship-1 for clean accounts.
    parser_clean = _make_parser(
        db.create_user(email='clean@test.com', google_id='gc', display_name='Clean'),
        []
    )
    out = parser_clean._format_sender_kid_bindings_block()
    if out != '':
        raise AssertionError(f"clean block must be byte-empty, got: {out!r}")
    print(f"  ✓ Clean user (0 bindings) → '' (no prompt change)")

    # Defensive return for parsers without db/user_id (covers the 2/6
    # instantiation sites that don't pass them).
    parser_no_db = _ClaudeParser.__new__(_ClaudeParser)
    parser_no_db.user_id = None
    parser_no_db.db = None
    out_no_db = parser_no_db._format_sender_kid_bindings_block()
    if out_no_db != '':
        raise AssertionError(f"no-db block must be empty, got: {out_no_db!r}")
    print(f"  ✓ Parser without db/user_id → '' (defensive return)")

    section("ALL CHECKS PASSED (gate-1 + gate-2 + Ship 1)")
    print(f"  test DB: {TEST_DB}")
    print(f"  Cleaning up...")
    os.remove(TEST_DB)
    print(f"  Done.")


if __name__ == '__main__':
    main()
