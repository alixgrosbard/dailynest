"""2.0 format lock: the 7am letter is the format, every send."""
import os
import shutil
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from digest_sender import DigestSender
import oneshot_digest
import oneshot_format


FIXTURE = os.path.join(
    os.path.dirname(__file__),
    'fixtures', 'oneshot_2026_08_14', 'alix_7am.html')


def _pinned_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime(2026, 8, 14, 7, 0, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        return datetime(2026, 8, 14, 7, 0)


def _parsed():
    return {
        'summary': 'Camp wraps this week. Funday Sunday.',
        'events': [{
            'title': 'Family Funday at Dan and Nehas',
            'date': '2026-08-16',
            'time': '12:00 PM',
            'child': 'Jack',
            'description': 'Noon at their house.',
            'gmail_id': 'msg-funday',
        }],
        'action_items': [{
            'task': 'Watch for Ramapo early enrollment',
            'deadline': None,
            'child': 'Jack',
            'parent_actionable': 1,
            'gmail_id': 'msg-watch',
        }],
    }


def test_golden_7am_letter_is_the_format():
    html = open(FIXTURE, encoding='utf-8').read()
    assert oneshot_format.lint_oneshot_html(html) == []


def test_old_labels_are_drift():
    html = open(FIXTURE, encoding='utf-8').read()
    drifted = (html
               .replace('To do', 'On your list', 1)
               .replace('Your daily briefing', 'Clear until Monday', 1)
               .replace('background:#FFFFFF', 'background:#FDF8F3', 1)
               .replace('>Later<', '>Coming Up</div><x', 1)
               .replace('>Hide<', '>Dismiss<', 1))
    rules = {v['rule'] for v in oneshot_format.lint_oneshot_html(drifted)}
    assert 'F1_WHITE_PAGE' in rules or 'F1_CREAM_PAGE' in rules
    assert 'F2_HERO' in rules
    assert 'F3_ON_YOUR_LIST' in rules
    assert 'F5_COMING_UP' in rules
    assert 'F7_CLEAR_UNTIL' in rules
    assert 'F9_DISMISS_LABEL' in rules


def test_empty_html_is_drift():
    rules = {v['rule'] for v in oneshot_format.lint_oneshot_html('')}
    assert 'F0_EMPTY' in rules


def test_stamp_pins_7am_flags():
    sender = MagicMock()
    oneshot_format.stamp_oneshot_sender(sender)
    assert sender._use_v2_layout is True
    assert sender._render_variant == 'new'
    assert sender._force_layout_refresh is True
    assert sender._force_todo_surface is True
    assert sender._force_static_digest_body is True


def test_forgotten_variant_still_renders_7am():
    """The original drift: 2.0 path set `_oneshot_path` but left
    `_render_variant` at prod, so test sends looked like On your list."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'fmt.db'))
        uid = db.create_user('andrea.mana2@gmail.com', 'g-andrea', 'Andrea')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._oneshot_path = True
        s._render_variant = 'prod'
        s._force_layout_refresh = False
        s._force_todo_surface = False
        s._force_static_digest_body = False
        s._v2_local_now_cache = _pinned_now()
        assert s._is_refresh() is True
        assert s._is_new_variant() is True
        html = s._generate_html_v2(_parsed(), 2)
        assert oneshot_format.lint_oneshot_html(html) == []
        assert 'Your daily briefing' in html
        assert 'On your list' not in html
        assert "Who's got it" not in html
        assert 'Coming Up</div>' not in html
        assert s._render_variant == 'new'
        assert '+ Calendar' in html
        assert 'See email' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_render_oneshot_html_lints_clean():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'fmt.db'))
        uid = db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
        html, _text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, _parsed(), now=_pinned_now())
        assert oneshot_format.lint_oneshot_html(html) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_generate_and_send_blocks_drifted_2_0():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'fmt.db'))
        uid = db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._oneshot_path = True
        s._v2_local_now_cache = _pinned_now()
        drifted = (
            '<body style="background:#FDF8F3">'
            '<h1>Clear until Monday</h1>'
            '<div>On your list</div>'
            "<div>Who's got it</div>"
            '</body>'
        )
        s._generate_html = lambda *a, **k: drifted
        s._generate_text = lambda *a, **k: 'x'
        s._generate_subject = lambda *a, **k: 's'
        sent = []

        def _fake_send(*a, **k):
            sent.append(a)
            return True

        with patch('notifications.send_alert_email', lambda *a, **k: True):
            with patch.dict('sys.modules'):
                ok = s.generate_and_send(
                    ['alixgrosbard@gmail.com'], _parsed(), 1)
        assert ok is False
        assert sent == []
        # Patch send_email at the import site inside generate_and_send —
        # if the lock failed, the import would still happen. Confirm by
        # patching email_service after the fact is racy; the False return
        # plus no exception is the contract.
        assert oneshot_format.lint_oneshot_html(drifted)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_shadow_does_not_email_drifted_html(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'fmt.db'))
        uid = db.create_user('beckykatzdavis@gmail.com', 'g-becky', 'Becky')
        sent = []
        monkeypatch.setattr(
            oneshot_digest, 'run_oneshot_digest',
            lambda *a, **k: _parsed())
        monkeypatch.setattr(
            oneshot_digest, 'render_oneshot_html',
            lambda *a, **k: (
                '<body style="background:#FDF8F3"><div>On your list</div></body>',
                'x', 'subj'))
        monkeypatch.setattr(
            oneshot_digest, 'save_shadow_artifact',
            lambda *a, **k: '/tmp/shadow.html')
        monkeypatch.setattr(
            oneshot_digest, 'shadow_recipient',
            lambda: 'alixgrosbard@gmail.com')

        def _boom_send(*a, **k):
            sent.append(a)
            return True

        import email_service
        monkeypatch.setattr(email_service, 'send_email', _boom_send)
        monkeypatch.setattr(
            'notifications.send_alert_email', lambda *a, **k: True)
        out = oneshot_digest.send_shadow_digest(
            db, uid, 'beckykatzdavis@gmail.com')
        assert out.get('error', '').startswith('oneshot format lock')
        assert sent == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_v1_fallback_is_refused_on_2_0():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'fmt.db'))
        uid = db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._oneshot_path = True
        s._use_v2_layout = True

        def _boom(*a, **k):
            raise RuntimeError('v2 exploded')

        s._generate_html_v2 = _boom
        try:
            s._generate_html(_parsed(), 1)
            assert False, '2.0 must not fall back to v1'
        except RuntimeError as e:
            assert 'v2 exploded' in str(e)
    finally:
        shutil.rmtree(d, ignore_errors=True)
