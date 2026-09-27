import pytest

import notifications


def test_send_alert_email_uses_founder_outbox_and_injected_sender(temp_db):
    calls = []

    def sender(**kwargs):
        calls.append(kwargs)
        return {'id': 'founder-receipt'}

    result = notifications.send_alert_email(
        'Ops subject', 'Ops body', db=temp_db, kind='incident',
        incident_key='ops-1', sender=sender)
    assert result['status'] == 'submitted'
    assert calls[0]['to'] == 'alixgrosbard@gmail.com'
    assert calls[0]['text_body'] == 'Ops body'
    assert temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'ops-1')['send_status'] == 'sent'


def test_send_alert_email_raises_only_when_outbox_cannot_persist(monkeypatch, temp_db):
    def broken(*args, **kwargs):
        raise RuntimeError('db unavailable')

    monkeypatch.setattr(temp_db, 'insert_lifecycle_send_if_absent', broken)
    with pytest.raises(RuntimeError, match='db unavailable|outbox'):
        notifications.send_alert_email(
            'Ops subject', 'Ops body', db=temp_db, incident_key='ops-broken')

