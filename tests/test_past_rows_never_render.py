"""Defect 5 (2026-06-11 10 PM founder test send): a PAST-dated row rendered
in the forward-looking sections — 'NYC Elite June Awards Week: Wednesday,
June 10' (yesterday) sat under COMING UP.

Contract: rows dated before user-tz today (anchored on the defect-1 render
anchor) never render under This Week / Coming Up. Render filter ONLY — the
durable store is untouched (never destructive); in-progress multi-day
ranges (start < today <= end_date) keep rendering.
"""
import os
import shutil
import sys
import tempfile
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    # Daily contract: this file is not the first-briefing lookback.
    # Stamp a prior send so yesterday stays out of This Week / Coming Up.
    db.log_digest(1, 1, 'prior', user_id=uid)
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def _parsed(events=(), actions=(), coming_up=()):
    return {'summary': '', 'events': list(events),
            'action_items': list(actions), 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': list(coming_up)}


def _run(build):
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()
        return build(s, today)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_yesterday_dated_action_never_renders():
    """The founder sighting, as a to-do: fresh-parsed actions bypass
    get_open_action_items' no-grace rule and used to land in This Week."""
    def build(s, today):
        yesterday = (today - timedelta(days=1)).strftime('%Y-%m-%d')
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        return s._generate_html_v2(_parsed(
            events=[{'title': 'School Picnic', 'date': near, 'child': 'Jack'}],
            actions=[{'task': 'NYC Elite June Awards Week: Wednesday, June 10',
                      'deadline': yesterday, 'urgency': 'low',
                      'child': 'Jack'}],
        ), email_count=2)
    html = _run(build)
    assert 'School Picnic' in html
    assert 'NYC Elite June Awards Week' not in html


def test_yesterday_dated_event_never_renders():
    def build(s, today):
        yesterday = (today - timedelta(days=1)).strftime('%Y-%m-%d')
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        return s._generate_html_v2(_parsed(
            events=[{'title': 'School Picnic', 'date': near, 'child': 'Jack'},
                    {'title': 'NYC Elite June Awards Week', 'date': yesterday,
                     'child': 'Jack'}],
        ), email_count=2)
    html = _run(build)
    assert 'School Picnic' in html
    assert 'NYC Elite June Awards Week' not in html


def test_yesterday_dated_store_row_never_renders_in_coming_up():
    """Same guarantee for durable-store rows (pending_events shape:
    start_time, child_name) flowing in via parsed_data['coming_up']."""
    def build(s, today):
        yesterday = (today - timedelta(days=1)).strftime('%Y-%m-%d')
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        return s._generate_html_v2(_parsed(
            events=[{'title': 'School Picnic', 'date': near, 'child': 'Jack'}],
            coming_up=[{'title': 'NYC Elite June Awards Week',
                        'start_time': yesterday, 'child_name': 'Jack',
                        'source_email_id': 'g-old'}],
        ), email_count=2)
    html = _run(build)
    assert 'NYC Elite June Awards Week' not in html


def test_in_progress_multiday_range_still_renders():
    """Never over-filter: a camp/awards WEEK that started yesterday but is
    still running (end_date >= today) keeps rendering."""
    def build(s, today):
        # Pin a morning anchor so the evening date-only-stale split can't
        # make this assertion time-of-day dependent.
        s._v2_local_now_cache = today.replace(hour=7, minute=0, second=0,
                                              microsecond=0)
        yesterday = (today - timedelta(days=1)).strftime('%Y-%m-%d')
        end = (today + timedelta(days=3)).strftime('%Y-%m-%d')
        return s._generate_html_v2(_parsed(
            events=[{'title': 'Spirit Week at Maple Street', 'date': yesterday,
                     'end_date': end, 'child': 'Jack'}],
        ), email_count=1)
    html = _run(build)
    assert 'Spirit Week at Maple Street' in html


def test_today_and_future_actions_still_render():
    def build(s, today):
        today_s = today.strftime('%Y-%m-%d')
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        return s._generate_html_v2(_parsed(
            actions=[{'task': 'Return the permission slip', 'deadline': today_s,
                      'urgency': 'high', 'child': 'Jack'},
                     {'task': 'Send in two dozen nut-free cookies',
                      'deadline': near, 'urgency': 'low', 'child': 'Jack'}],
        ), email_count=2)
    html = _run(build)
    assert 'Return the permission slip' in html
    assert 'Send in two dozen nut-free cookies' in html
