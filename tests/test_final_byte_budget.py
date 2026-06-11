"""Defect 5 (2026-06-10 QA spot-check): Gmail clipping returned on 3 accounts.

The never-clip cap (_v2_byte_cap_coming_up) measures only today + rest-of-week
row bytes against a 72KB budget — the rest of the email (shell, tips,
schoolwide, hidden footer, completeness-floor re-adds, narrative) isn't
counted, so the FINAL rendered email can still blow past Gmail's ~102KB clip.

Fix under test: a final-size enforcement pass measures the FULL rendered HTML
against a ~95KB hard budget and trims ONLY far-future (>14d) Looking Ahead
rows, farthest first, replacing them with a "+N more" signpost. Near-term
content is never trimmed.
"""
import os
import random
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
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def _fat_word(rng, n=9):
    return ''.join(rng.choice('bcdfghjklmnpqrstvwz') for _ in range(n))


def _oversized_parsed(s):
    """~30 far-future fat rows + one near-term event. Titles are mutually
    dissimilar random words so the dedup passes can't collapse them."""
    rng = random.Random(42)
    today = s._v2_now_local()
    near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    events = [{'title': 'Soccer Practice Cleats Reminder', 'date': near, 'child': 'Jack'}]
    for i in range(30):
        d = (today + timedelta(days=16 + (i % 13))).strftime('%Y-%m-%d')
        title = ' '.join(_fat_word(rng) for _ in range(40))   # ~400 chars
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'  # ~3KB
        events.append({'title': title, 'date': d, 'child': 'Jack',
                       'description': desc,
                       'location': ' '.join(_fat_word(rng) for _ in range(12))})
    # Far-future to-dos: rendered in Looking Ahead via late_actions, which the
    # soft byte cap neither counts nor caps — the production leak shape.
    actions = []
    for i in range(25):
        d = (today + timedelta(days=16 + (i % 13))).strftime('%Y-%m-%d')
        task = ' '.join(_fat_word(rng) for _ in range(35))
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        actions.append({'task': task, 'deadline': d, 'urgency': 'low',
                        'child': 'Jack', 'description': desc})
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_final_rendered_email_stays_under_gmail_clip():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed = _oversized_parsed(s)
        html = s._generate_html_v2(parsed, email_count=31)
        size = len(html.encode('utf-8'))
        assert size < 100000, (
            f'final rendered email is {size} bytes — past the ~95KB hard '
            f'target that clears Gmail\'s ~102KB clip')
        # the trimmed tail is signposted, never silently dropped
        assert 'more coming up' in html, 'missing the +N more signpost'
        # near-term content is never trimmed
        assert 'Soccer Practice Cleats Reminder' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_oversized_precondition_without_enforcement():
    """Sanity: the fixture genuinely renders past the budget when the final
    enforcement is bypassed (variant 'old' keeps the legacy clip-prone path)."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        s._render_variant = 'old'
        parsed = _oversized_parsed(s)
        html = s._generate_html_v2(parsed, email_count=31)
        assert len(html.encode('utf-8')) > 100000, (
            'fixture too small to exercise the byte budget — fatten the rows')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_under_budget_render_is_untouched():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        parsed = {'summary': '', 'events': [
            {'title': 'Soccer Practice Cleats Reminder', 'date': near, 'child': 'Jack'},
        ], 'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
            'coming_up': []}
        html = s._generate_html_v2(parsed, email_count=1)
        assert 'more coming up' not in html  # no signpost when nothing trimmed
        assert 'Soccer Practice Cleats Reminder' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
