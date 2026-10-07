"""The four emails around a customer's first briefing (founder copy, 2026-08-01).

  1. the connect link          email_service.build_connect_link_email
  2. the purchase confirmation email_service.build_signup_confirmation_email
  3. the first-briefing banner digest_sender._first_briefing_banner_text
  3b the quiet-start email     email_service.build_quiet_start_email, sent
                               INSTEAD of a first briefing with nothing in it

Two standing rules are pinned across all of them:

  - We never describe DailyNest reading, scanning or watching her inbox.
    Founder: "this sounds creepy, please as a rule dont say anything like this
    anywhere again." Write what she GETS. The narrow exception is permission
    copy naming a LIMIT ("read only", "we never send mail from your account"),
    which builds trust; none of these four emails needs it.
  - No em dashes.

And two claims that are load-bearing because they were wrong before:

  - the confirmation never promises the first briefing will be FULL. The
    founder rejected "so it's fuller than a normal day": the 30-day catch-up
    comes back thin in July and the promise breaks on day one.
  - every time named in this copy is HER configured time, resolved the same
    way the scheduler resolves it, never a hardcoded 7 AM.
"""
import copy
import datetime as _dt
import html as _html
import re

import pytest
from tests.neutral_db import reopen as neutral_reopen
import pytz

import email_service
from database import Database
from digest_sender import DigestSender


# Thursday 2026-07-30, 9 PM in New York. Evening, so a 7 AM daily digest's
# next fire is unambiguously tomorrow, and it is summer.
_TZ = pytz.timezone('America/New_York')
NOW = _TZ.localize(_dt.datetime(2026, 7, 30, 21, 0))
NOW_WINTER = _TZ.localize(_dt.datetime(2026, 11, 12, 21, 0))


def _strip(html):
    """Visible text, with whitespace collapsed. The two-tone headline puts
    the name inside an <em>, so the rendered sentence is only one string once
    the tags are gone."""
    return re.sub(r'\s+', ' ',
                  _html.unescape(re.sub(r'<[^>]+>', ' ', html or ''))).strip()


# Phrasings the founder banned outright. Checked case-insensitively against
# every surface of every email in this file.
CREEPY = [
    'reads your inbox', 'read your inbox', 'reading your inbox',
    'scans your inbox', 'scan your inbox', 'scanning your inbox',
    'watching your inbox', 'watches your inbox', 'we read your',
    'we scan your', 'we watch your',
]


def _assert_house_rules(*blobs):
    for blob in blobs:
        assert '—' not in blob
        assert '&mdash;' not in blob
        low = blob.lower()
        for phrase in CREEPY:
            assert phrase not in low, phrase


# --------------------------------------------------------------------- email 1

class TestConnectLinkEmail:
    def _build(self, name='sarah.k.jones'):
        return email_service.build_connect_link_email(
            name, 'https://dailynest.io/connect/tok')

    def test_the_approved_copy(self):
        subject, html, text = self._build()
        assert subject == 'One tap and your briefings start'
        for blob in (html, text):
            assert "You're almost set." in blob
            assert "It opens in your normal browser, so it's usually one " \
                   "tap." in blob
            assert "This link is just for you and works for the next 7 days." \
                   in blob
            assert "Didn't mean to sign up? Ignore this and nothing happens." \
                   in blob
        assert 'https://dailynest.io/connect/tok' in html
        assert 'https://dailynest.io/connect/tok' in text

    def test_it_greets_no_one_by_name(self):
        """This email goes out BEFORE Google. display_name here is the local
        part of the address she typed, so a greeting reads "Hi sarah.k.jones"."""
        _, html, text = self._build()
        assert 'sarah.k.jones' not in html
        assert 'sarah.k.jones' not in text
        assert 'Hi ' not in _strip(html)
        assert 'Hi ' not in text

    def test_a_one_clause_headline_leaves_no_empty_em(self):
        _, html, _ = self._build()
        assert '<em style="font-style:italic;font-weight:400;color:#4A7AE5;">' \
               '</em>' not in html

    def test_house_rules(self):
        _assert_house_rules(*self._build())


# --------------------------------------------------------------------- email 2

class TestSignupConfirmationEmail:
    def _build(self, first='Alix', when='tomorrow at 7 AM',
               cadence='every day', label='7 AM'):
        return email_service.build_signup_confirmation_email(
            first, when, cadence, label)

    def test_the_approved_copy(self):
        e = self._build()
        assert e['subject'] == "You're set. First briefing on its way."
        for blob in (e['html_body'], e['text_body']):
            assert "That's everything, Alix." in _strip(blob)
            assert ("Your first briefing lands in your inbox within the hour."
                    in blob)
            assert ("It looks back over the last 30 days, so nothing that "
                    "already landed gets missed." in blob)
            assert ("Want it at a different time, or someone else on it too?"
                    in blob)
            assert ("$0 today. $9.99/month, billed annually, after your 2 "
                    "weeks. Cancel anytime from your dashboard." in blob)

    def test_it_never_promises_a_full_first_briefing(self):
        """Founder rejected "so it's fuller than a normal day". The 30-day
        catch-up comes back thin in summer and the promise breaks on day one,
        which is the exact experience that produced the quiet-start email."""
        e = self._build()
        body = e['html_body'] + e['text_body']
        for banned in ('fuller', 'longer than', 'a lot in it', 'run long'):
            assert banned not in body.lower()

    def test_your_dashboard_is_a_real_link_not_a_noun(self):
        e = self._build()
        assert ('<a href="https://dailynest.io/dashboard"' in e['html_body'])
        assert '>your dashboard</a>' in e['html_body']
        assert 'https://dailynest.io/dashboard' in e['text_body']

    def test_the_time_is_computed_never_hardcoded(self):
        e = self._build(when='today at 6:30 PM', cadence='every weekday',
                        label='6:30 PM')
        body = e['html_body'] + e['text_body']
        assert '6:30 PM' in body
        assert '7 AM' not in body

    def test_every_morning_is_claimed_only_when_it_is_every_morning(self):
        morning = self._build(cadence='every day', label='7 AM')
        assert 'arrives every morning at 7 AM' in morning['text_body']

        # A 7 PM daily customer: "every morning at 7 PM" would be nonsense.
        evening = self._build(when='today at 7 PM', cadence='every day',
                              label='7 PM')
        assert 'every morning' not in evening['text_body']
        assert 'arrives every day at 7 PM' in evening['text_body']

        weekdays = self._build(cadence='every weekday', label='7 AM')
        assert 'arrives every weekday at 7 AM' in weekdays['text_body']

        twice = self._build(cadence='twice a day', label='7 AM and 3 PM')
        assert 'arrives twice a day at 7 AM and 3 PM' in twice['text_body']

    def test_house_rules(self):
        e = self._build()
        _assert_house_rules(e['subject'], e['html_body'], e['text_body'])


# -------------------------------------------------------------------- email 3b

class TestQuietStartCopy:
    def _build(self, first='Alix', label='7 AM', cadence='every day',
               is_summer=True):
        return email_service.build_quiet_start_email(
            first, label, cadence, is_summer)

    def test_the_approved_copy(self):
        e = self._build()
        assert e['subject'] == "Quiet so far. That won't last."
        for blob in (e['html_body'], e['text_body']):
            assert 'Nothing needs you yet, Alix.' in _strip(blob)
            assert ("Summer's quiet, so there wasn't much in the last 30 "
                    "days." in blob)
            assert ("That changes fast. Supply lists, forms, picture day, "
                    "early dismissals, all at once, and we'll catch every "
                    "one of them." in blob)
            assert 'Your briefing arrives at 7 AM each morning from here.' \
                in blob

    def test_it_does_not_claim_summer_in_november(self):
        e = self._build(is_summer=False)
        body = e['html_body'] + e['text_body']
        assert 'Summer' not in body
        assert "There wasn't much in the last 30 days." in e['text_body']
        # everything after the season clause is unchanged
        assert 'Supply lists, forms, picture day' in e['text_body']

    def test_it_names_her_time_not_a_hardcoded_one(self):
        e = self._build(label='6:30 PM', cadence='every day')
        assert '6:30 PM' in e['text_body']
        assert '7 AM' not in e['text_body']
        assert 'each morning' not in e['text_body']

    def test_house_rules(self):
        for kw in ({}, {'is_summer': False}, {'first': ''}):
            e = self._build(**kw)
            _assert_house_rules(e['subject'], e['html_body'], e['text_body'])


# ============================================================================
#  Integration: the banner and the quiet-start substitution on the real
#  render path.
# ============================================================================

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'first_briefing.db'))


def _user(database, digest_time='07:00', tz='America/New_York'):
    uid = database.create_user('parent@example.com', 'g-first',
                               display_name='Alix Grosbard')
    database.update_user(uid, digest_time=digest_time, timezone=tz,
                         digest_frequency='daily', digest_days='everyday')
    database.sync_household_schedule_from_primary(uid)
    return uid


def _sender(database, uid, now=NOW):
    s = DigestSender(None, 'https://dailynest.io', database, user_id=uid)
    s._cached_user_email = 'parent@example.com'
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    return s


def _populated(date='2026-07-31'):
    return {
        'summary': 'One thing tomorrow.',
        'events': [{'title': 'Field Day', 'date': date, 'child': 'Jack',
                    'description': ''}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }


def _empty():
    return {'summary': '', 'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []}


class TestFirstBriefingBanner:
    def test_it_renders_on_the_very_first_briefing(self, db):
        uid = _user(db)
        s = _sender(db, uid)
        html = s._generate_html_v2(copy.deepcopy(_populated()), 1)
        text = s._generate_text(copy.deepcopy(_populated()), 1)
        line = ('Your first one. It looks back over the last 30 days. '
                'From tomorrow this arrives at 7 AM.')
        assert line in _strip(html)
        assert line in text

    def test_it_is_gone_once_she_has_had_one(self, db):
        uid = _user(db)
        db.log_digest(1, 1, 'Yesterday', user_id=uid)
        s = _sender(db, uid)
        s._first_ever_digest_cache = None
        html = s._generate_html_v2(copy.deepcopy(_populated()), 1)
        assert 'Your first one.' not in _strip(html)
        assert 'looks back over the last 30 days' not in _strip(html)

    def test_it_names_her_real_time_not_seven_am(self, db):
        uid = _user(db, digest_time='18:30')
        s = _sender(db, uid)
        text = s._generate_text(copy.deepcopy(_populated()), 1)
        assert 'From tomorrow this arrives at 6:30 PM.' in text
        assert '7 AM' not in text

    def test_a_predawn_signup_is_told_later_today_not_tomorrow(self, db):
        uid = _user(db)
        pre_dawn = _TZ.localize(_dt.datetime(2026, 7, 30, 3, 0))
        s = _sender(db, uid, now=pre_dawn)
        text = s._generate_text(copy.deepcopy(_populated()), 1)
        assert 'From later today this arrives at 7 AM.' in text

    def test_a_weekday_only_friday_signup_is_told_monday(self, db):
        uid = _user(db)
        db.update_user(uid, digest_days='weekdays')
        db.sync_household_schedule_from_primary(uid)
        friday_night = _TZ.localize(_dt.datetime(2026, 7, 31, 21, 0))
        s = _sender(db, uid, now=friday_night)
        text = s._generate_text(copy.deepcopy(_populated()), 1)
        assert 'From Monday this arrives at 7 AM.' in text

    def test_house_rules(self, db):
        uid = _user(db)
        s = _sender(db, uid)
        _assert_house_rules(s._first_briefing_banner_text())


class _Mail:
    """Record every send_email call the render path makes."""

    def __init__(self, monkeypatch):
        self.sent = []
        monkeypatch.setattr(email_service, 'send_email', self._send)

    def _send(self, to=None, subject=None, html_body=None, text_body=None,
              **kw):
        self.sent.append({'to': to, 'subject': subject, 'html': html_body or '',
                          'text': text_body or ''})
        return {'id': 'msg_test'}

    @property
    def subjects(self):
        return [m['subject'] for m in self.sent]


@pytest.fixture
def mail(monkeypatch):
    return _Mail(monkeypatch)


QUIET_SUBJECT = "Quiet so far. That won't last."


class TestQuietStartSubstitution:
    """Since 2026-09-06 the substitution is SILENCE (Alix: never tell a
    customer it is quiet, and never mail a blank briefing). She had the
    tour at signup; her real first briefing is tomorrow."""

    def test_an_empty_first_briefing_sends_nothing(self, db, mail):
        uid = _user(db)
        s = _sender(db, uid)
        assert s.generate_and_send(['parent@example.com'], _empty(), 0) is True
        assert mail.sent == [], mail.subjects
        assert s._quiet_start_took_over is True

    def test_no_season_no_quiet_claim_in_any_month(self, db, mail):
        """A November signup with an empty first briefing used to be told
        summer was quiet. Now nobody is told anything."""
        uid = _user(db)
        s = _sender(db, uid, now=NOW_WINTER)
        s.generate_and_send(['parent@example.com'], _empty(), 0)
        assert mail.sent == []

    def test_a_populated_first_briefing_is_left_alone(self, db, mail):
        uid = _user(db)
        s = _sender(db, uid)
        s.generate_and_send(['parent@example.com'], _populated(), 1)
        assert mail.sent, 'the digest should still have been sent'
        assert QUIET_SUBJECT not in mail.subjects
        # ...and it carries the banner instead.
        assert 'Your first one.' in _strip(mail.sent[0]['html'])

    def test_a_routine_empty_day_later_on_is_left_alone(self, db, mail):
        """The whole point of first-only: "there wasn't much in the last 30
        days" is a first-run sentence, and a random empty Tuesday in October
        already has its own quiet-digest voice."""
        uid = _user(db)
        db.log_digest(1, 1, 'Yesterday', user_id=uid)
        s = _sender(db, uid)
        s.generate_and_send(['parent@example.com'], _empty(), 0)
        assert QUIET_SUBJECT not in mail.subjects

    def test_the_takeover_happens_once_ever(self, db, mail):
        """The once-ever claim still guards it: the first empty briefing is
        swallowed, and a later empty send falls through to the ordinary
        (empty) digest rather than being swallowed forever."""
        uid = _user(db)
        took = []
        for _ in range(3):
            s = _sender(db, uid)          # fresh sender = no cached answer
            s.generate_and_send(['parent@example.com'], _empty(), 0)
            took.append(getattr(s, '_quiet_start_took_over', False))
        assert took.count(True) == 1
        assert QUIET_SUBJECT not in mail.subjects

    def test_the_kill_switch_restores_the_old_behavior(self, db, mail,
                                                       monkeypatch):
        monkeypatch.setenv('QUIET_START_EMAIL', '0')
        uid = _user(db)
        s = _sender(db, uid)
        s.generate_and_send(['parent@example.com'], _empty(), 0)
        assert QUIET_SUBJECT not in mail.subjects
        assert mail.sent, 'the empty digest should go out as it did before'
        # and the claim is unburned, so flipping back on still works
        assert neutral_reopen(db).claim_quiet_start_email(uid) is True

    def test_an_admin_test_send_elsewhere_is_never_hijacked(self, db, mail):
        uid = _user(db)
        s = _sender(db, uid)
        s.generate_and_send(['someone.else@example.com'], _empty(), 0)
        assert QUIET_SUBJECT not in mail.subjects

    def test_a_dead_mailer_does_not_matter_because_nothing_is_mailed(
            self, db, monkeypatch):
        def _boom(**kw):
            raise RuntimeError('resend is down')

        monkeypatch.setattr(email_service, 'send_email', _boom)
        uid = _user(db)
        s = _sender(db, uid)
        # The takeover touches no mailer, so an outage cannot surface here.
        assert s.generate_and_send(['parent@example.com'], _empty(), 0) is True
        assert s._quiet_start_took_over is True
