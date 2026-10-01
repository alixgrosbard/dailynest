"""FOUNDER BUG 2026-07-15: the dashboard's "Coming up this week" list showed
items the digest correctly filtered — judge-hidden marketing (a CAMP-store
promo, an adult concerto) and hidden wrong-dated twins from the date-conflict
reconcile. Root cause: _build_on_deck_items queried pending_events /
action_items with NO dismissed_at / hidden_at filters, so every consumer
surface except the digest leaked hidden state back to the customer.

Class rule pinned here: any surface that shows a user's items must respect
dismissed_at IS NULL AND hidden_at IS NULL, same as the digest render.
"""

import os
from tests.neutral_db import session as neutral_session
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_server as ws


def _make_user(temp_db, email='ondeck@example.com', gid='g-ondeck-1'):
    uid = temp_db.create_user(email, gid, 'Deck')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1)
    return uid


def _tomorrow_iso(hour=10, days=1):
    return (datetime.now() + timedelta(days=days)).replace(
        hour=hour, minute=0, second=0, microsecond=0).isoformat()


def _seed_event(temp_db, uid, title, hidden_reason=None, dismissed=False,
                days_ahead=1):
    import uuid
    event_id = str(uuid.uuid4())
    temp_db.add_pending_event(
        event_id, title, _tomorrow_iso(days=days_ahead), child_name='Family',
        source_email_id='g-src-1', user_id=uid)
    if hidden_reason:
        temp_db.mark_event_hidden(uid, event_id, hidden_reason)
    if dismissed:
        with neutral_session(temp_db) as conn:
            conn.cursor().execute(
                "UPDATE pending_events SET dismissed_at = datetime('now') "
                "WHERE event_id = ?", (event_id,))
            conn.commit()
    return event_id


def _seed_action(temp_db, uid, task, hidden_reason=None):
    import uuid
    item_id = str(uuid.uuid4())
    temp_db.add_action_item(
        item_id, task, uid, deadline=_tomorrow_iso(),
        child_name='Family', source_email_id='g-src-2')
    if hidden_reason:
        temp_db.mark_action_hidden(uid, item_id, hidden_reason)
    return item_id


def test_hidden_events_stay_off_the_dashboard(temp_db):
    uid = _make_user(temp_db)
    _seed_event(temp_db, uid, 'Water Day (Week 3)')
    _seed_event(temp_db, uid, 'Visit a CAMP store for free CAMP Cup games',
                hidden_reason='judge_relevance')
    _seed_event(temp_db, uid, 'Conducts Bruch Violin Concerto',
                hidden_reason='family_noise')
    _seed_event(temp_db, uid, 'Water Day (wrong-dated twin)',
                hidden_reason='superseded_by_fresher')
    items = ws._build_on_deck_items(temp_db, uid)
    titles = [i['item_text'] for i in items]
    assert any('Water Day (Week 3)' in t for t in titles)
    assert not any('CAMP store' in t for t in titles)
    assert not any('Concerto' in t for t in titles)
    assert not any('wrong-dated twin' in t for t in titles)


def test_dismissed_events_stay_off_the_dashboard(temp_db):
    uid = _make_user(temp_db)
    _seed_event(temp_db, uid, 'Kept event')
    _seed_event(temp_db, uid, 'Dismissed event', dismissed=True)
    titles = [i['item_text'] for i in ws._build_on_deck_items(temp_db, uid)]
    assert any('Kept event' in t for t in titles)
    assert not any('Dismissed event' in t for t in titles)


def test_hidden_actions_stay_off_the_dashboard(temp_db):
    uid = _make_user(temp_db)
    _seed_action(temp_db, uid, 'Real permission slip')
    _seed_action(temp_db, uid, 'Hidden marketing task',
                 hidden_reason='judge_relevance')
    titles = [i['item_text'] for i in ws._build_on_deck_items(temp_db, uid)]
    assert any('Real permission slip' in t for t in titles)
    assert not any('Hidden marketing task' in t for t in titles)


def test_family_timeline_suppresses_hidden_twins(temp_db):
    """FOUNDER 2026-07-17: a judge-hidden adult concerto still rendered on the
    Family Timeline. child_history has no hidden column (rows are mirrored at
    parse time, before the judge hides the source item), so get_child_history
    resolves hidden-ness through the source tables at read time."""
    import uuid
    uid = _make_user(temp_db, email='timeline@example.com', gid='g-tl-1')

    def _history_row(title):
        with neutral_session(temp_db) as conn:
            conn.cursor().execute(
                "INSERT INTO child_history (id, user_id, child_name, item_type,"
                " title, item_date) VALUES (?, ?, 'Family', 'event', ?, '2026-07-18')",
                (str(uuid.uuid4()), uid, title))
            conn.commit()

    # A hidden concerto: source event hidden, no visible twin -> suppressed.
    _seed_event(temp_db, uid, 'Bruch Violin Concerto',
                hidden_reason='judge_relevance')
    _history_row('Bruch Violin Concerto')
    # A normal visible event -> stays.
    _seed_event(temp_db, uid, 'Water Day (Week 3)')
    _history_row('Water Day (Week 3)')
    # Precision guard: hidden wrong-dated twin PLUS a visible fresh twin with
    # the same title on a DIFFERENT date (that's what a date-conflict twin
    # is; same title + same date would collapse in the event dedup index) ->
    # the memory is legitimate, stays.
    _seed_event(temp_db, uid, 'Wacky Day', hidden_reason='superseded_by_fresher',
                days_ahead=2)
    _seed_event(temp_db, uid, 'Wacky Day', days_ahead=1)
    _history_row('Wacky Day')

    titles = [r['title'] for r in temp_db.get_child_history(uid, limit=50)]
    assert 'Bruch Violin Concerto' not in titles
    assert 'Water Day (Week 3)' in titles
    assert 'Wacky Day' in titles

    stats = temp_db.get_history_stats(uid)
    assert stats['total'] == 2  # concerto excluded from counts too
