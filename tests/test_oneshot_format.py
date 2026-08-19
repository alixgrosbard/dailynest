"""2.0 format lock: the 7am letter, every send, including tests."""
import os
import shutil
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from digest_sender import DigestSender
from oneshot_format import format_drift, stamp_live_format
import oneshot_digest

_GOLD = os.path.join(
    os.path.dirname(__file__),
    'fixtures', 'oneshot_2026_08_14', 'alix_7am.html',
)


def _pinned_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime(2026, 8, 14, 7, 0, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        return datetime(2026, 8, 14, 7, 0)


def _parsed():
    return {
        'summary': 'Camp wraps this week.',
        'events': [{
            'title': 'Family Funday at Dan and Nehas',
            'date': '2026-08-16',
            'time': '12:00 PM',
            'child': 'Jack',
            'gmail_id': 'msg-funday',
        }],
        'action_items': [{
            'task': 'Watch for Ramapo early enrollment',
            'deadline': None,
            'child': 'Jack',
            'parent_actionable': 1,
            'gmail_id': 'msg-watch',
        }],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


def test_gold_7am_html_is_the_format_bar():
    with open(_GOLD, encoding='utf-8') as f:
        html = f.read()
    assert format_drift(html) == []


def test_old_layout_html_is_drift():
    html = (
        '<body style="background:#FDF8F3">'
        '<h1>Your first one.</h1>'
        '<div>On your list</div>'
        "<a>Who's got it?</a>"
        '<div>Coming Up</div>'
        'Clear until Monday'
        'To do:</span>'
    )
    issues = format_drift(html)
    assert 'cream page (7am is white)' in issues
    assert 'standing list still says On your list' in issues
    assert "Who's got it chip is not in the 7am format" in issues
    assert 'Coming Up section leaked (7am uses Later)' in issues
    assert 'first-digest hero leaked' in issues
    assert 'quiet-day copy leaked into the hero' in issues
    assert 'nested To do subtitle under an event' in issues
    assert 'missing white page background' in issues
    assert 'missing Your daily briefing hero' in issues


def test_empty_html_is_drift():
    assert format_drift('') == ['empty html']
    assert format_drift(None) == ['empty html']


def test_stamp_live_format_sets_the_7am_flags():
    sender = MagicMock()
    stamp_live_format(sender)
    assert sender._use_v2_layout is True
    assert sender._render_variant == 'new'
    assert sender._force_layout_refresh is True
    assert sender._force_todo_surface is True
    assert sender._force_static_digest_body is True


def test_oneshot_prod_variant_still_renders_7am():
    """Default DigestSender variant is prod. 2.0 must not wait on 'new'."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'prod.db'))
        uid = db.create_user('andrea.mana2@gmail.com', 'g-andrea', 'Andrea')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._use_v2_layout = True
        s._oneshot_path = True
        s._oneshot_read_only = True
        s._render_variant = 'prod'
        s._force_layout_refresh = False
        s._force_todo_surface = False
        s._force_static_digest_body = False
        s._v2_local_now_cache = _pinned_now()
        assert s._is_refresh() is True
        html = s._generate_html_v2(_parsed(), 2)
        assert format_drift(html) == []
        assert 'On your list' not in html
        assert 'Coming Up</div>' not in html
        assert "Who's got it" not in html
        assert 'Your daily briefing' in html
        assert 'background:#FFFFFF' in html
        assert '>to do' in html.lower()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_render_oneshot_html_has_no_format_drift():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'render.db'))
        uid = db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
        html, _text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, _parsed(), now=_pinned_now())
        assert format_drift(html) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_1_0_prod_variant_is_not_forced_into_7am():
    """1.0 stays on its own layout. The lock is 2.0-only."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'one.db'))
        uid = db.create_user('stranger@example.com', 'g-stranger', 'Pat')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._use_v2_layout = True
        s._render_variant = 'prod'
        s._oneshot_path = False
        s._oneshot_read_only = False
        s._v2_local_now_cache = _pinned_now()
        assert s._is_refresh() is False
        html = s._generate_html_v2(_parsed(), 2)
        assert 'background:#FDF8F3' in html or 'On your list' in html
        assert format_drift(html) != []
    finally:
        shutil.rmtree(d, ignore_errors=True)
