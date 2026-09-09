"""First briefing looks back 30 days. Daily letters still do not recap yesterday.

Anchor: jmorrow@gmail.com 2026-08-22. Three real kid items went into her
first letter (measles exposure, first day of art, a school form). The
renderer dropped every past-dated row, the gate saw nothing on the page,
and the send held. The banner already says the first one looks back over
the last 30 days. This is that promise, in the body.

Daily contract is unchanged: after a digest has landed, yesterday stays out.
"""
import os
import shutil
import sys
import tempfile
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import DigestSender


def _sender_with_db(tmp, email='parent@example.com'):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, 'g-1', 'Test Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    return s, db, uid


def _parsed(events=(), actions=()):
    return {'summary': '', 'events': list(events),
            'action_items': list(actions), 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': []}


def _ids(findings):
    return {f.check_id for f in findings}


def test_first_digest_renders_last_30_days_under_recently():
    tmp = tempfile.mkdtemp()
    try:
        s, db, uid = _sender_with_db(tmp)
        today = s._v2_now_local()
        past = (today - timedelta(days=10)).strftime('%Y-%m-%d')
        parsed = _parsed(
            events=[
                {'title': 'Measles Exposure Alert – OC Sites',
                 'date': past, 'child': 'Oscar'},
                {'title': 'First day of art',
                 'date': past, 'child': 'Oscar'},
            ],
            actions=[
                {'task': 'Submit sports physical to Gray Middle School',
                 'deadline': past, 'urgency': 'high', 'child': 'Oscar'},
            ],
        )
        html = s._generate_html_v2(parsed, email_count=3)
        assert 'Recently' in html
        assert 'Measles Exposure Alert' in html
        assert 'First day of art' in html
        assert 'sports physical' in html
        assert 'render_swallowed' not in _ids(gate.run_checks(html, parsed))
        import html as _html
        import re as _re
        visible = _html.unescape(_re.sub(r'<[^>]+>', ' ', html))
        low = visible.lower()
        assert 'watching the inbox' not in low
        assert 'all quiet' not in low
        assert 'all clear' not in low
        assert 'nothing on the radar' not in low
        # Sunday intentionally replaces the ordinary lookback hero with the
        # forward-looking weekly headline. Keep this date-independent.
        normalized = ' '.join(visible.split())
        if today.weekday() == 6:
            assert 'The week ahead, Test.' in normalized
        else:
            assert "Here's what we found" in normalized
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_lookback_does_not_revive_items_older_than_30_days():
    tmp = tempfile.mkdtemp()
    try:
        s, db, uid = _sender_with_db(tmp)
        today = s._v2_now_local()
        ancient = (today - timedelta(days=45)).strftime('%Y-%m-%d')
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        html = s._generate_html_v2(_parsed(
            events=[
                {'title': 'Ancient Field Day', 'date': ancient, 'child': 'Oscar'},
                {'title': 'School Picnic', 'date': near, 'child': 'Oscar'},
            ],
        ), email_count=2)
        assert 'School Picnic' in html
        assert 'Ancient Field Day' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_after_a_digest_lands_yesterday_does_not_render():
    tmp = tempfile.mkdtemp()
    try:
        s, db, uid = _sender_with_db(tmp)
        today = s._v2_now_local()
        past = (today - timedelta(days=10)).strftime('%Y-%m-%d')
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        parsed = _parsed(
            events=[
                {'title': 'Measles Exposure Alert – OC Sites',
                 'date': past, 'child': 'Oscar'},
                {'title': 'School Picnic', 'date': near, 'child': 'Oscar'},
            ],
            actions=[
                {'task': 'Submit sports physical to Gray Middle School',
                 'deadline': past, 'urgency': 'high', 'child': 'Oscar'},
            ],
        )
        db.log_digest(1, 1, 'prior', user_id=uid)
        s._first_ever_digest_cache = None
        html = s._generate_html_v2(parsed, email_count=3)
        assert 'School Picnic' in html
        assert 'Measles Exposure Alert' not in html
        assert 'sports physical' not in html
        assert 'Recently' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
