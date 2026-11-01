"""Google's six-month check-in, said inside the briefing (2026-11-01).

Alix took the Gmail renewal project over from Codex on Nov 1: 30 families
had been warned by separate email and 6 renewed. The briefing is the email
parents actually open, so from 21 days out it carries the date and the
family's own button. These tests hold:

  1. OFF, and for a family with nothing due, the letter is byte-identical.
  2. The date printed is never invented: exact from Google's notice or a
     reported grant, "around" for an estimate.
  3. A passed deadline with a still-working inbox is recorded as a renewal
     done through Google's own email, only from a live build, and it stops
     the reminder emails.
  4. HTML and text carry the same block, under the weather, above the rows.
"""
import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import renewal_banner as rb
from digest_sender import DigestSender

TODAY = date(2026, 11, 2)


class FakeDB:
    def __init__(self, *, cycle_expiry=None, created_at='2026-05-12T12:00:00',
                 consent_done=False, reauth=None):
        self.user = {'id': 'u1', 'email': 'parent@example.com',
                     'display_name': 'Taylor', 'timezone': 'America/New_York',
                     'created_at': created_at, 'reauth_required_at': reauth}
        self.cycle = ({'user_id': 'u1', 'expiry_date': cycle_expiry,
                       'consent_completed_at': ('2026-10-30T10:00:00' if consent_done else None)}
                      if cycle_expiry else None)
        self.app_state = {}

    def get_user(self, user_id):
        return self.user

    def list_gmail_renewal_cycles(self):
        return [self.cycle] if self.cycle else []

    def get_gmail_renewal_cycle(self, user_id, expiry):
        return self.cycle if self.cycle and self.cycle['expiry_date'] == expiry else None

    def get_gmail_renewal_outreach(self, user_id, expiry):
        return None

    def list_gmail_grant_metadata(self):
        return []

    def get_app_state(self, key):
        return self.app_state.get(key)

    def set_app_state(self, key, value):
        self.app_state[key] = value


# ---- what the block says ---------------------------------------------------

def test_nothing_due_means_no_block(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    # Signup May 12 -> estimate Nov 12, ten days out: would show. Push the
    # signup later so the estimate is a month away.
    db = FakeDB(created_at='2026-06-20T12:00:00')
    assert rb.evaluate(db, db.user, TODAY) is None


def test_exact_date_from_google_notice_inside_three_weeks(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB(cycle_expiry='2026-11-14')
    banner = rb.evaluate(db, db.user, TODAY)
    assert banner['source'] == 'google_notice'
    assert banner['estimated'] is False
    assert banner['urgent'] is False
    assert "will cut off DailyNest's access to your school emails on Saturday, Nov 14." in banner['body']
    assert '/renew-gmail/' in banner['url']
    assert banner['account'] == 'parent@example.com'


def test_last_five_days_count_down_and_turn_urgent(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB(cycle_expiry='2026-11-04')
    banner = rb.evaluate(db, db.user, TODAY)
    assert banner['urgent'] is True
    assert 'in 2 days (Wednesday, Nov 4)' in banner['body']
    db = FakeDB(cycle_expiry='2026-11-03')
    assert 'emails tomorrow' in rb.evaluate(db, db.user, TODAY)['body']
    db = FakeDB(cycle_expiry='2026-11-02')
    assert 'emails today' in rb.evaluate(db, db.user, TODAY)['body']


def test_an_estimate_says_around_and_is_never_urgent(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB(created_at='2026-05-04T12:00:00')      # estimate Nov 4
    banner = rb.evaluate(db, db.user, TODAY)
    assert banner['source'] == 'signup_estimate'
    assert banner['estimated'] is True
    assert banner['urgent'] is False
    assert "can't see your exact date" in banner['body'] and 'Nov 4' not in banner['body']
    assert 'cut off' not in banner['body']


def test_beyond_three_weeks_nothing_prints(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB(cycle_expiry=(TODAY + timedelta(days=rb.LEAD_DAYS + 1)).isoformat())
    assert rb.evaluate(db, db.user, TODAY) is None
    db = FakeDB(cycle_expiry=(TODAY + timedelta(days=rb.LEAD_DAYS)).isoformat())
    assert rb.evaluate(db, db.user, TODAY) is not None


def test_a_completed_consent_or_a_lapsed_inbox_prints_nothing(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB(cycle_expiry='2026-11-10', consent_done=True)
    assert rb.evaluate(db, db.user, TODAY) is None
    db = FakeDB(cycle_expiry='2026-11-10', reauth='2026-11-01T09:00:00')
    assert rb.evaluate(db, db.user, TODAY) is None


def test_off_switch_prints_nothing(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv(rb.FLAG, '0')
    db = FakeDB(cycle_expiry='2026-11-10')
    assert rb.evaluate(db, db.user, TODAY) is None


# ---- a passed deadline with a working inbox is a renewal we did not see --

def test_passed_deadline_on_a_live_read_is_recorded_and_stops_reminders(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB(cycle_expiry='2026-10-31')
    # Oct 31 deadline, read on Nov 1: inside the one-day grace, still shown.
    shown = rb.evaluate(db, db.user, date(2026, 11, 1), allow_write=True)
    assert shown and 'cuts off' in shown['body']
    assert not db.app_state
    # Nov 2: a full day past, built from a working inbox -> observed.
    assert rb.evaluate(db, db.user, TODAY, allow_write=True) is None
    assert db.app_state == {rb.observed_key('u1', '2026-10-31'): db.app_state[rb.observed_key('u1', '2026-10-31')]}
    assert rb.observed_working(db, 'u1', '2026-10-31')
    # The outreach code reads the same mark and holds every stage.
    import gmail_renewal_outreach as outreach

    class ReasonDB(FakeDB):
        def is_email_suppressed(self, email):
            return False

        def get_user_tokens(self, user_id):
            return {'refresh_token': 'r'}

        def has_continuing_service_for_outreach(self, user_id):
            return True

        def get_last_delivered_digest_snapshot(self, user_id):
            return {'sent_at': '2026-10-30T11:00:00Z'}

        def get_lifecycle_send(self, *a, **k):
            return None

    rdb = ReasonDB(cycle_expiry='2026-10-31')
    rdb.app_state = dict(db.app_state)
    user = dict(rdb.user, is_active=1, onboarding_complete=1, google_id='g',
                email_unsubscribed_at=None, digests_stopped_at=None)
    from datetime import timezone
    reason = outreach._reason(rdb, user, date(2026, 10, 31), 2,
                              datetime(2026, 11, 2, 15, tzinfo=timezone.utc))
    assert reason == 'renewal_observed'


def test_a_preview_or_parked_render_never_records_the_mark(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB(cycle_expiry='2026-10-20')
    assert rb.evaluate(db, db.user, TODAY, allow_write=False) is None
    assert db.app_state == {}


# ---- the letter -----------------------------------------------------------

_SEQ = [0]


def _real_letter(tmp_path, cycle_expiry=None, email='parent@example.com'):
    from database import Database
    _SEQ[0] += 1
    db = Database(db_path=str(tmp_path / f'renewal{_SEQ[0]}.db'))
    user_id = db.create_user(email, f'google-renewal-{_SEQ[0]}', 'Taylor')
    db.update_user(user_id, timezone='America/New_York')
    if cycle_expiry:
        # A verified Google notice is the real deadline the letter prints.
        assert db.upsert_gmail_renewal_notice(
            user_id, cycle_expiry, f'notice-{_SEQ[0]}', '2026-10-18T14:00:00Z',
            detected_at='2026-10-18T15:00:00Z',
            deadline_verified_at='2026-10-18T15:00:00Z')
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat('2026-11-02T07:00:00-05:00')
    sender._cached_user_email = email
    sender._oneshot_path = True
    parsed = {'_one_brain_two_layer': True,
              'events': [{'event_id': 'e1', 'title': 'Soccer practice',
                          'date': '2026-11-02', 'child': 'Jack'}],
              'action_items': []}
    return sender, parsed, db, user_id


def test_off_renders_the_same_bytes_as_before_the_feature(tmp_path, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv(rb.FLAG, '0')
    sender, parsed, _, _ = _real_letter(tmp_path, cycle_expiry='2026-11-10')
    html_off = sender._generate_html_v2_one_brain(dict(parsed), 1)
    text_off = sender._generate_text_one_brain(dict(parsed))
    assert rb.MARKER not in html_off
    assert 'Reauthorize Gmail' not in text_off
    monkeypatch.setattr(DigestSender, '_one_brain_renewal_banner_html', lambda self: '')
    monkeypatch.setattr(DigestSender, '_one_brain_renewal_banner_text', lambda self: [])
    assert sender._generate_html_v2_one_brain(dict(parsed), 1) == html_off
    assert sender._generate_text_one_brain(dict(parsed)) == text_off


def test_the_block_lands_above_the_rows_on_both_surfaces(tmp_path, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.delenv(rb.FLAG, raising=False)
    sender, parsed, _, _ = _real_letter(tmp_path, cycle_expiry='2026-11-10')
    html = sender._generate_html_v2_one_brain(dict(parsed), 1)
    text = sender._generate_text_one_brain(dict(parsed))
    assert rb.MARKER in html
    assert 'on Tuesday, Nov 10.' in html
    assert html.index(rb.MARKER) < html.rindex('Soccer practice')
    assert '/renew-gmail/' in html
    assert 'confirm with Google as parent@example.com' in html
    assert 'Reauthorize Gmail: https://dailynest.io/renew-gmail/' in text
    assert text.index('on Tuesday, Nov 10.') < text.index('Soccer practice')
    # The signed link opens Google's screen for THIS account.
    from itsdangerous import URLSafeTimedSerializer
    from urllib.parse import unquote
    token = html.split('/renew-gmail/')[1].split('"')[0]
    payload = URLSafeTimedSerializer('test-secret', salt='gmail-renewal-v1').loads(unquote(token))
    assert payload['expiry_date'] == '2026-11-10'


def test_a_family_with_nothing_due_gets_no_block(tmp_path, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.delenv(rb.FLAG, raising=False)
    sender, parsed, db, user_id = _real_letter(tmp_path)
    # Signup today: the estimate is six months out.
    html = sender._generate_html_v2_one_brain(dict(parsed), 1)
    assert rb.MARKER not in html
    assert 'Reauthorize Gmail' not in sender._generate_text_one_brain(dict(parsed))


def test_a_live_build_records_an_observed_renewal_but_a_preview_does_not(tmp_path, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.delenv(rb.FLAG, raising=False)
    sender, parsed, db, user_id = _real_letter(tmp_path, cycle_expiry='2026-10-25')
    sender._oneshot_read_only = True            # a preview or parked re-render
    sender._generate_html_v2_one_brain(dict(parsed), 1)
    assert db.get_app_state(rb.observed_key(user_id, '2026-10-25')) is None
    live, parsed2, db2, user_id2 = _real_letter(tmp_path, cycle_expiry='2026-10-25')
    live._generate_html_v2_one_brain(dict(parsed2), 1)
    assert db2.get_app_state(rb.observed_key(user_id2, '2026-10-25'))


def test_render_helpers_handle_nothing():
    assert rb.render_html(None) == ''
    assert rb.render_text(None) == []
