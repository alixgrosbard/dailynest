"""Founder alerts must stay importable. A publish-now edit once nested
send_alert_email inside the schedule nudge, so every cron that does
`from notifications import send_alert_email` died at import.
"""
from unittest.mock import patch

import notifications


def test_send_alert_email_is_a_module_function():
    assert callable(notifications.send_alert_email)
    assert notifications.send_alert_email.__module__ == 'notifications'


def test_send_alert_email_sends_plain_text(monkeypatch):
    monkeypatch.setenv('NOTIFY_EMAIL', 'alixgrosbard@gmail.com')
    captured = {}

    def fake_send(to, subject, html_body, text_body=None, **_k):
        captured.update({
            'to': to, 'subject': subject,
            'html': html_body, 'text': text_body,
        })
        return True

    with patch.object(notifications, 'send_email', fake_send):
        notifications.send_alert_email(
            'Rehearsal stuck', 'The sixth family is still running.')
    assert captured['to'] == 'alixgrosbard@gmail.com'
    assert captured['subject'] == 'Rehearsal stuck'
    assert captured['text'] == 'The sixth family is still running.'
    assert 'The sixth family is still running.' in captured['html']


def test_send_alert_email_honors_an_explicit_recipient():
    captured = {}

    def fake_send(to, subject, html_body, text_body=None, **_k):
        captured['to'] = to
        return True

    with patch.object(notifications, 'send_email', fake_send):
        notifications.send_alert_email('x', 'y', recipient='ops@example.com')
    assert captured['to'] == 'ops@example.com'
