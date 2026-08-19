"""Live 2.0 leftover-fit (Betty hold 249, 2026-08-18).

The morning letter was 80k leftover catalog to-dos + a handful of
real Today/Tomorrow rows. 2.0 skips the 1.0 trim ladder, so the gate
parked her for hours. Leftover-fit drops leftovers and re-renders
once so the letter leaves the same morning.

Shadows stay untrimmed. A Today/Tomorrow-only whale is not dropped.
See docs/handoffs/BETTY_SIZE_HOLD_2026-08-18.md.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from digest_sender import DigestSender


TODAY = '2026-08-14'
TOMORROW = '2026-08-15'
NEXT_WEEK = '2026-08-21'


def _pinned_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime(2026, 8, 14, 7, 0, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        return datetime(2026, 8, 14, 7, 0)


def _sender(tmp, live=True, dbname='leftover-fit.db'):
    db = Database(db_path=os.path.join(tmp, dbname))
    uid = db.create_user('bettyojones@gmail.com', 'g-betty', 'Betty')
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._use_v2_layout = True
    s._oneshot_path = bool(live)
    s._oneshot_read_only = not live
    s._render_variant = 'new'
    s._force_todo_surface = True
    s._v2_local_now_cache = _pinned_now()
    return s, db, uid


_LEFTOVER_STEMS = (
    'Robotics packet', 'Pottery slip', 'Chess dues', 'Swim waiver',
    'Ballet shoes', 'Karate gi', 'Violin rental', 'Choir robe',
    'Soccer cleats', 'Tennis balls', 'Skating pass', 'Drama script',
    'Coding login', 'Painting smock', 'Archery armguard', 'Fencing mask',
    'Rowing seat', 'Diving towel', 'Cycling helmet', 'Yoga mat',
    'Judo belt', 'Sailing PFD', 'Climbing chalk', 'Baking tin',
)


def _leftover_task(i):
    stem = _LEFTOVER_STEMS[i % len(_LEFTOVER_STEMS)]
    return {
        'task': f'Renew the {stem} leftover catalog item',
        'deadline': None,
        'child': 'Mary',
        'parent_actionable': 1,
        'source_subject': f'Packet {stem}',
        'gmail_id': f'msg-left-{i}',
        '_conserved': True,
        'description': (
            'This is leftover homework the model did not name. '
            'It sat in the open-to-do table and conserve put it back. '
        ) * 4,
    }


def _betty_parsed(leftover_n=24):
    return {
        'summary': 'Jersey tomorrow. Leftover catalog after that.',
        'events': [{
            'title': 'OWSC jersey pickup',
            'date': TOMORROW,
            'time': '4:00 PM',
            'child': 'Mary',
            'location': 'Sideline',
            'description': 'Navy 1. Bring the card.',
            'source_sender': 'OWSC <coach@example.com>',
            'source_subject': 'Jersey',
            'gmail_id': 'msg-jersey',
        }, {
            'title': 'Breck fall concert (model-named)',
            'date': NEXT_WEEK,
            'time': '',
            'child': 'Anne',
            'description': 'Save the date.',
            'source_sender': 'Breck <arts@example.com>',
            'source_subject': 'Concert',
            'gmail_id': 'msg-concert',
        }, {
            'title': 'Saint David leftover open house',
            'date': NEXT_WEEK,
            'time': '',
            'child': 'John',
            'description': 'Conserve re-added this.',
            'source_sender': 'SD <admissions@example.com>',
            'source_subject': 'Open house',
            'gmail_id': 'msg-sd',
            '_conserved': True,
        }],
        'action_items': [{
            'task': 'Buy the OWSC jersey',
            'deadline': TOMORROW,
            'child': 'Mary',
            'parent_actionable': 1,
            'source_subject': 'Jersey',
            'gmail_id': 'msg-buy-jersey',
        }] + [_leftover_task(i) for i in range(leftover_n)],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


def test_live_2_0_drops_leftovers_so_the_letter_fits():
    """Betty morning: leftovers made it 80k. Drop them, keep jersey
    and the model-named concert, send under the ceiling."""
    d = tempfile.mkdtemp()
    try:
        shadow, _db, _uid = _sender(d, live=False, dbname='shadow.db')
        shadow.HARD_FIT_CEILING = 10_000_000
        fat_html = shadow._generate_html_v2(_betty_parsed(), 8)
        fat = len(fat_html.encode('utf-8'))
        assert 'OWSC jersey pickup' in fat_html
        assert 'Renew the Robotics packet leftover catalog item' in fat_html
        assert 'Saint David leftover open house' in fat_html
        assert 'Breck fall concert' in fat_html
        assert fat > 8_000

        live, _db2, _uid2 = _sender(d, live=True, dbname='live.db')
        # Low enough that the first live render is over it. Leftover-fit
        # ships the smaller letter even if chrome is still over this
        # toy ceiling — same as Betty: drop leftovers, don't park.
        live.HARD_FIT_CEILING = min(8_000, fat - 1)
        html = live._generate_html_v2(_betty_parsed(), 8)
        size = len(html.encode('utf-8'))
        assert 'OWSC jersey pickup' in html
        assert 'Buy the OWSC jersey' in html
        assert 'Breck fall concert' in html
        assert 'Renew the Robotics packet leftover catalog item' not in html
        assert 'Saint David leftover open house' not in html
        assert size < fat
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_shadow_stays_untrimmed():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d, live=False)
        parsed = _betty_parsed()
        fat = '<html>' + ('x' * 80_000) + '</html>'
        s.HARD_FIT_CEILING = 1_000
        calls = []

        def _probe(p, n):
            calls.append(len(p.get('action_items') or []))
            return '<html>slim</html>'

        s._generate_html_v2 = _probe
        out = s._v2_oneshot_leftover_fit_if_needed(fat, parsed, 3)
        assert out == fat
        assert calls == []
        assert any(a.get('_conserved') for a in parsed['action_items'])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_today_tomorrow_whale_is_not_dropped():
    """If Today/Tomorrow alone is over the ceiling, leftover-fit
    finds nothing to cut. The gate can still park."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d, live=True)
        parsed = {
            'summary': 'A packed morning.',
            'events': [{
                'title': 'Breck health screen',
                'date': TODAY,
                'time': '8:00 AM',
                'child': 'John',
                'description': 'Bring the form.',
            }, {
                'title': 'OWSC jersey pickup',
                'date': TOMORROW,
                'time': '4:00 PM',
                'child': 'Mary',
            }],
            'action_items': [{
                'task': 'Buy the OWSC jersey',
                'deadline': TOMORROW,
                'child': 'Mary',
            }],
            'schedule_changes': [],
            'items_to_bring': [],
            'coming_up': [],
        }
        fat = '<html>' + ('x' * 80_000) + '</html>'
        s.HARD_FIT_CEILING = 1_000
        calls = []

        def _probe(p, n):
            calls.append(True)
            return '<html>slim</html>'

        s._generate_html_v2 = _probe
        out = s._v2_oneshot_leftover_fit_if_needed(fat, parsed, 3)
        assert out == fat
        assert calls == []
        assert len(parsed['events']) == 2
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_undated_9999_counts_as_leftover():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d, live=True)
        parsed = {
            'events': [],
            'action_items': [{
                'task': 'Buy the OWSC jersey',
                'deadline': TOMORROW,
                'child': 'Mary',
            }, {
                'task': 'Sign the undated packet',
                'deadline': '9999-99-99',
                'child': 'Anne',
            }],
        }
        fat = '<html>' + ('x' * 80_000) + '</html>'
        s.HARD_FIT_CEILING = 1_000
        seen = []

        def _probe(p, n):
            seen.append([a.get('task') for a in p.get('action_items') or []])
            return '<html>ok</html>'

        s._generate_html_v2 = _probe
        out = s._v2_oneshot_leftover_fit_if_needed(fat, parsed, 2)
        assert out == '<html>ok</html>'
        assert seen == [['Buy the OWSC jersey']]
        assert [a['task'] for a in parsed['action_items']] == [
            'Buy the OWSC jersey']
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_under_ceiling_is_a_noop():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d, live=True)
        parsed = _betty_parsed(leftover_n=2)
        html = '<html>small</html>'
        s.HARD_FIT_CEILING = 10_000
        s._generate_html_v2 = lambda p, n: '<html>should-not-run</html>'
        assert s._v2_oneshot_leftover_fit_if_needed(html, parsed, 1) == html
        assert len(parsed['action_items']) == 3
    finally:
        shutil.rmtree(d, ignore_errors=True)

