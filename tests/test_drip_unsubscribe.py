"""Trial drip notes must carry a signed stop-link when we know the user.

Bare /unsubscribe still works (rescue form). A real send should not make
her type her email again.
"""
import os
import sys
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('SECRET_KEY', 'test')

from drip_emails import get_drip_email, _unsubscribe_url
from email_service import signed_unsubscribe_url


def test_no_user_id_keeps_bare_path():
    assert _unsubscribe_url(None) == 'https://dailynest.io/unsubscribe'
    assert _unsubscribe_url('') == 'https://dailynest.io/unsubscribe'
    drip = get_drip_email(7)
    assert 'href="https://dailynest.io/unsubscribe"' in drip['html_body']
    assert 'Unsubscribe: https://dailynest.io/unsubscribe' in drip['text_body']
    assert '?u=' not in drip['html_body']


def test_user_id_signs_html_and_text():
    uid = 'user-drip-unsub-1'
    want = signed_unsubscribe_url(uid)
    assert '?u=' in want
    for n in (4, 7, 8, 9, 10):
        drip = get_drip_email(
            n, user_id=uid,
            user_stats={'digests_sent': 14, 'emails_processed': 40,
                        'events_found': 5, 'action_items': 3},
        )
        assert drip is not None
        assert f'href="{want}"' in drip['html_body']
        assert f'Unsubscribe: {want}' in drip['text_body']
        assert 'href="https://dailynest.io/unsubscribe"' not in drip['html_body']


def test_scheduler_list_unsubscribe_is_signed():
    from drip_scheduler import send_drip

    uid = 'user-drip-unsub-sched'
    user = {
        'id': uid,
        'email': 'mom@example.com',
        'display_name': 'Mom',
        'digest_time': '07:00',
        'is_active': 1,
        'onboarding_complete': 1,
    }
    captured = {}

    def fake_send(**kwargs):
        captured.update(kwargs)
        return True

    class _DB:
        def get_user(self, user_id):
            return user

        def get_user_recipients(self, user_id):
            return []

        def mark_drip_sent(self, user_id, n):
            return None

    with patch('drip_scheduler.crm_emails_paused', return_value=False), \
         patch('drip_scheduler._get_user_stats', return_value={
             'emails_processed': 40, 'events_found': 5,
             'action_items': 3, 'digests_sent': 3,
        }), \
         patch('email_service.send_email', fake_send):
        ok = send_drip(uid, 7, db=_DB(),
                       now_utc=datetime(2026, 9, 18, 14, 0, tzinfo=timezone.utc))
    assert ok is True
    want = signed_unsubscribe_url(uid)
    headers = captured.get('extra_headers') or {}
    assert headers.get('List-Unsubscribe') == f'<{want}>'
    assert f'href="{want}"' in captured['html_body']
