"""One text, two days before a REAL Gmail deadline, for families who asked
to be texted. Never a second one. Alix 2026-11-02."""

from datetime import date, datetime, timezone

import pytest

import gmail_renewal_text as rt
from tests.test_gmail_renewal_outreach import FakeDB, _sent


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('RENEWAL_TEXT', '1')


class TextDB(FakeDB):
    def __init__(self):
        super().__init__()
        self.user['phone'] = '+12125551234'
        self.user['sms_opted_in_at'] = '2026-09-01T12:00:00'
        self.opted_out = False

    def is_phone_opted_out(self, phone):
        return self.opted_out


def _google_db(expiry='2026-12-10', first_sent='2026-10-22T14:00:00+00:00'):
    """A family with a deadline Google itself announced and email 1 sent."""
    db = TextDB()
    db.cycle = {'user_id': 'u1', 'expiry_date': expiry,
                'notice_received_at': '2026-10-20T12:00:00', 'consent_completed_at': None}
    if first_sent:
        _sent(db, 1, first_sent, expiry=expiry)
    return db


def _texts(monkeypatch):
    import sms_service
    sent = []
    monkeypatch.setattr(sms_service, 'send_sms',
                        lambda to, body, **kw: sent.append((to, body)) or
                        {'sent': True, 'message_sid': 'SM1'})
    return sent


NOW = datetime(2026, 12, 8, 15, 12, tzinfo=timezone.utc)   # Tue 10:12am ET


def test_text_day_is_two_days_before_moved_earlier_off_a_weekend():
    assert rt.text_day(date(2026, 12, 10)) == date(2026, 12, 8)       # Thu -> Tue
    assert rt.text_day(date(2026, 12, 14)) == date(2026, 12, 11)      # Mon -> Sat -> Fri
    assert rt.text_day(date(2026, 11, 1)) == date(2026, 10, 30)       # Sun -> Fri
    assert rt.latest_day(date(2026, 12, 14)) == date(2026, 12, 11)    # never on or after
    assert rt.latest_day(date(2026, 12, 10)) == date(2026, 12, 9)
    assert rt.latest_day(date(2026, 11, 12)) == date(2026, 11, 10)    # Nov 11 is a holiday


def test_one_text_goes_in_the_local_window_and_never_again(monkeypatch):
    db = _google_db()
    sent = _texts(monkeypatch)
    early = datetime(2026, 12, 8, 15, 5, tzinfo=timezone.utc)      # 10:05, the email window
    assert rt.send_due_texts(db, now=early)['sent'] == 0
    assert rt.send_due_texts(db, now=NOW)['sent'] == 1
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    later = datetime(2026, 12, 9, 15, 12, tzinfo=timezone.utc)
    assert rt.send_due_texts(db, now=later)['sent'] == 0
    assert len(sent) == 1
    to, body = sent[0]
    assert to == '+12125551234'
    assert body.startswith('DailyNest: You need to reauthorize Gmail access by Thu Dec 10')
    assert 'https://dailynest.io/renew-gmail/' in body
    assert body.endswith('Reply STOP to opt out.')
    record = db.sends[('text_final', '2026-12-10')]
    assert record['send_status'] == 'sent' and record['provider_message_id'] == 'SM1'


def test_a_missed_day_still_sends_once_on_a_later_weekday_but_never_after(monkeypatch):
    db = _google_db()
    sent = _texts(monkeypatch)
    wed = datetime(2026, 12, 9, 15, 12, tzinfo=timezone.utc)       # day before the deadline
    assert rt.send_due_texts(db, now=wed)['sent'] == 1
    db = _google_db()
    on_the_day = datetime(2026, 12, 10, 15, 12, tzinfo=timezone.utc)
    assert rt.send_due_texts(db, now=on_the_day)['sent'] == 0
    after = datetime(2026, 12, 11, 15, 12, tzinfo=timezone.utc)
    assert rt.send_due_texts(db, now=after)['sent'] == 0
    assert len(sent) == 1


def test_a_guessed_deadline_never_earns_a_text(monkeypatch):
    db = TextDB()                       # signup estimate only
    _sent(db, 1, '2026-10-14T14:00:00+00:00', expiry='2026-11-10')
    sent = _texts(monkeypatch)
    for day in range(6, 12):
        rt.send_due_texts(db, now=datetime(2026, 11, day, 15, 12, tzinfo=timezone.utc))
    assert sent == []
    assert rt.hold_reason(db, db.user, date(2026, 11, 10), 'signup_estimate',
                          date(2026, 11, 6), NOW) == 'deadline_not_from_google'
    assert rt.hold_reason(db, db.user, date(2026, 11, 10), 'consent_estimate',
                          date(2026, 11, 6), NOW) == 'deadline_not_from_google'


def test_no_text_without_an_opt_in_or_after_stop(monkeypatch):
    sent = _texts(monkeypatch)
    db = _google_db()
    db.user['sms_opted_in_at'] = None
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    db = _google_db()
    db.user['phone'] = ''
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    db = _google_db()
    db.opted_out = True
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    assert sent == []


def test_never_before_the_first_email_and_never_when_the_emails_hold(monkeypatch):
    sent = _texts(monkeypatch)
    db = _google_db(first_sent=None)
    assert rt.hold_reason(db, db.user, date(2026, 12, 10), 'google_notice',
                          date(2026, 12, 8), NOW) == 'first_email_not_sent'
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    db = _google_db()
    db.cycle['consent_completed_at'] = '2026-11-05T12:00:00'
    assert rt.hold_reason(db, db.user, date(2026, 12, 10), 'google_notice',
                          date(2026, 12, 8), NOW) == 'renewal_completed'
    db = _google_db()
    db.user['reauth_required_at'] = '2026-12-07T12:00:00'
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    assert sent == []


def test_switches_off_mean_no_text(monkeypatch):
    sent = _texts(monkeypatch)
    monkeypatch.setenv('RENEWAL_TEXT', '0')
    assert rt.send_due_texts(_google_db(), now=NOW) == {'sent': 0, 'held': 0, 'enabled': False}
    # Alix 2026-11-03: no more reconnect texts. Unset means OFF.
    monkeypatch.delenv('RENEWAL_TEXT')
    assert rt.enabled() is False
    assert rt.send_due_texts(_google_db(), now=NOW)['enabled'] is False
    monkeypatch.setenv('RENEWAL_TEXT', '1')
    monkeypatch.setenv('SMS_ENABLED', '0')
    assert rt.send_due_texts(_google_db(), now=NOW)['enabled'] is False
    assert sent == []


def test_a_send_that_never_reached_twilio_may_retry_but_an_ambiguous_one_never(monkeypatch):
    import sms_service
    db = _google_db()
    monkeypatch.setattr(sms_service, 'send_sms',
                        lambda to, body, **kw: {'sent': False, 'skipped': 'send_error',
                                                'status_code': 500})
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    assert db.sends[('text_final', '2026-12-10')]['send_status'] == 'failed'
    db = _google_db()
    monkeypatch.setattr(sms_service, 'send_sms',
                        lambda to, body, **kw: {'sent': False, 'skipped': 'send_error'})
    assert rt.send_due_texts(db, now=NOW)['sent'] == 0
    assert db.sends[('text_final', '2026-12-10')]['send_status'] == 'unknown'
    assert rt.hold_reason(db, db.user, date(2026, 12, 10), 'google_notice',
                          date(2026, 12, 8), NOW) == 'text_needs_review'


def test_preview_and_roster_know_about_the_text(monkeypatch):
    import gmail_renewal_outreach as outreach
    db = _google_db()
    rows = rt.preview_due_texts(db, date(2026, 12, 8), now=NOW)
    assert len(rows) == 1 and rows[0]['status'] == 'planned' and rows[0]['channel'] == 'text'
    assert rt.preview_due_texts(db, date(2026, 12, 3), now=NOW) == []
    _texts(monkeypatch)
    rt.send_due_texts(db, now=NOW)
    assert rt.preview_due_texts(db, date(2026, 12, 9), now=NOW)[0]['status'] == 'sent'
    from zoneinfo import ZoneInfo
    days = outreach._sent_days(db, db.user, date(2026, 12, 10), ZoneInfo('America/New_York'))
    assert days[1] == '2026-10-22' and days['text'] == '2026-12-08'
    from business_report import _renewal_sent_history
    assert _renewal_sent_history({'sent_days': days}) == 'emails sent: 1 on Oct 22; text sent Dec 8'
    assert _renewal_sent_history({'sent_days': {'text': '2026-12-08'}}) == \
        'no reminder email sent yet; text sent Dec 8'
