"""Defect 3 (2026-06-10 QA spot-check): far-future items leak into Looking Ahead.

Sighting: a Disney Cruise item dated Jan 3 (7 months out) rendered next to June
items. The ~30-day render horizon exists for EVENTS (digest_sender
_v2_bucket_items STEP 3) but far-future ACTION ITEMS bypass it: they're pulled
into `late_actions` (deadline beyond end-of-week) and rendered straight into
Looking Ahead with no horizon at all.

Never-drop rule: beyond-horizon items are HELD (they live in the durable
store and re-enter the digest when their date crosses the horizon), never
silently lost from the system.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def _parsed(events=(), actions=()):
    return {'summary': '', 'events': list(events), 'action_items': list(actions),
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_far_future_action_does_not_render_in_looking_ahead():
    """The real sighting: a to-do dated >60 days out must not render a row."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()
        near = (today + timedelta(days=10)).strftime('%Y-%m-%d')
        far = (today + timedelta(days=200)).strftime('%Y-%m-%d')
        html = s._generate_html_v2(_parsed(
            events=[{'title': 'School Picnic', 'date': near, 'child': 'Jack'}],
            actions=[{'task': 'Disney Cruise online check-in', 'deadline': far,
                      'urgency': 'low', 'child': 'Jack'}],
        ), email_count=2)
        assert 'School Picnic' in html  # near-term content untouched
        assert 'Disney Cruise' not in html, \
            'a to-do 200 days out must be held until it enters the 30-day horizon'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_far_future_event_does_not_render_in_looking_ahead():
    """Belt-and-suspenders: the events path's existing 30-day horizon holds."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()
        near = (today + timedelta(days=10)).strftime('%Y-%m-%d')
        far = (today + timedelta(days=200)).strftime('%Y-%m-%d')
        html = s._generate_html_v2(_parsed(
            events=[{'title': 'School Picnic', 'date': near, 'child': 'Jack'},
                    {'title': 'Disney Cruise departure', 'date': far,
                     'child': 'Jack'}],
        ), email_count=2)
        assert 'School Picnic' in html
        assert 'Disney Cruise' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_within_horizon_action_still_renders():
    """A to-do beyond this week but inside 30 days keeps rendering."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()
        soonish = (today + timedelta(days=20)).strftime('%Y-%m-%d')
        html = s._generate_html_v2(_parsed(
            actions=[{'task': 'Return the signed camp waiver', 'deadline': soonish,
                      'urgency': 'low', 'child': 'Jack'}],
        ), email_count=1)
        assert 'Return the signed camp waiver' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
