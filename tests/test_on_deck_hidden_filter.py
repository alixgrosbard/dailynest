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
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_server as ws


def _make_user(temp_db, email='ondeck@example.com', gid='g-ondeck-1'):
    uid = temp_db.create_user(email, gid, 'Deck')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1)
    return uid


def _tomorrow_iso(hour=10):
    return (datetime.now() + timedelta(days=1)).replace(
        hour=hour, minute=0, second=0, microsecond=0).isoformat()


def _seed_event(temp_db, uid, title, hidden_reason=None, dismissed=False):
    import uuid
    event_id = str(uuid.uuid4())
    temp_db.add_pending_event(
        event_id, title, _tomorrow_iso(), child_name='Family',
        source_email_id='g-src-1', user_id=uid)
    if hidden_reason:
        temp_db.mark_event_hidden(uid, event_id, hidden_reason)
    if dismissed:
        with temp_db._connection() as conn:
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
