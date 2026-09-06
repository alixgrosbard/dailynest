"""One-off feature letters to existing customers (2026-08-31).

Two letters — texting (screenshot the class WhatsApp) and the schedule
upload — sent once each to customers who predate the onboarding sequence
that teaches those features. Dry run unless execute=True; the unique claim
in lifecycle_sends is what makes a re-run safe.
"""
from datetime import datetime, timedelta

import pytest

from database import Database
import lifecycle


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return {'id': f're_{len(self.calls)}'}

    @property
    def recipients(self):
        return [c['to'] for c in self.calls]


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'announce.db'))


def _customer(db, email='mom@example.com', name='Sarah Klein',
              age_days=120, **columns):
    """An established, onboarded customer. `columns` is written straight to
    the row: update_user allowlists its fields, and the states this letter
    must respect (unsubscribed, stopped, dead token) are not on that list."""
    uid = db.create_user(email, f'g-{email}', name)
    db.update_user(uid, onboarding_complete=1)
    columns['created_at'] = (
        datetime.utcnow() - timedelta(days=age_days)).isoformat()
    sets = ', '.join(f'{k} = ?' for k in columns)
    with db._connection() as conn:
        conn.execute(f"UPDATE users SET {sets} WHERE id = ?",
                     list(columns.values()) + [uid])
        conn.commit()
    return db.get_user(uid)


# ---------------------------------------------------------------------------
# The letters themselves
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('variant', lifecycle.ANNOUNCE_VARIANTS)
def test_letter_builds_with_subject_and_both_parts(variant, db):
    user = _customer(db, name='Sarah Klein')
    built = lifecycle.build_announcement(db, variant, user)
    assert built['subject'].strip()
    assert 'Hi Sarah' in built['html_body']
    assert 'Hi Sarah' in built['text_body']


def test_texting_letter_names_the_actual_use_case():
    body = lifecycle.build_texting_announcement_email('Sarah')['html_body']
    assert 'WhatsApp' in body
    assert 'dailynest.io/dashboard' in body


def test_texting_letter_gives_the_number_to_people_already_signed_up(monkeypatch):
    monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+18336325313')
    yes = lifecycle.build_texting_announcement_email('Sarah', signed_up=True)
    no = lifecycle.build_texting_announcement_email('Sarah', signed_up=False)
    assert '(833) 632-5313' in yes['text_body']
    assert '(833) 632-5313' not in no['text_body']
    assert 'Set up texting' in no['text_body']
    # Same letter otherwise: the how-to is for everyone.
    assert yes['text_body'].split('Your number')[0] == no['text_body'].split('Set up texting')[0]


def test_texting_letter_goes_to_people_who_already_text_us(db):
    user = _customer(db)
    db.update_user(user['id'], sms_opted_in_at='2026-08-01T00:00:00')
    lifecycle.record_send(db, user, 'onboarding', 'onboard_3',
                          episode_id=lifecycle.ONBOARD_EPISODE,
                          trigger='test', send_status='sent')
    sender = Recorder()
    out = lifecycle.process_feature_announcement(
        db=db, variant='texting', execute=True, sender=sender)
    assert out['counts'] == {'sent': 1}
    assert 'Your number is already set up' in sender.calls[0]['text_body']


def test_upload_letter_points_at_the_upload_page():
    body = lifecycle.build_upload_schedule_announcement_email(
        'Sarah')['html_body']
    assert 'dailynest.io/upload' in body


def test_subjects_are_the_ones_alix_approved():
    # Approved verbatim 2026-08-31. Change these only on her word.
    assert (lifecycle.build_texting_announcement_email('Sarah')['subject']
            == 'Text us the class WhatsApp thread')
    assert (lifecycle.build_upload_schedule_announcement_email(
        'Sarah')['subject'] == 'Upload the schedule once')


def test_texting_letter_keeps_alixs_sign_off():
    built = lifecycle.build_texting_announcement_email('Sarah')
    assert built['text_body'].rstrip().endswith('-DailyNest team')
    assert '-DailyNest team' in built['html_body']


@pytest.mark.parametrize('builder', [
    'build_welcome_email', 'build_first_briefing_email',
    'build_texting_email', 'build_household_email', 'build_checkup_email'])
def test_every_other_letter_keeps_the_house_sign_off(builder):
    # The sign-off override exists for one letter. The shared shell that
    # every onboarding email uses must be unchanged.
    body = getattr(lifecycle, builder)('Sarah')['text_body']
    assert body.rstrip().endswith('The DailyNest team')


# ---------------------------------------------------------------------------
# Who gets it
# ---------------------------------------------------------------------------

def test_dry_run_is_the_default_and_sends_nothing(db):
    _customer(db)
    sender = Recorder()
    out = lifecycle.process_feature_announcement(
        db=db, variant='texting', sender=sender)
    assert out['dry_run'] is True
    assert out['eligible'] == 1
    assert sender.calls == []


def test_execute_sends_once_and_a_rerun_does_not_resend(db):
    _customer(db)
    sender = Recorder()
    first = lifecycle.process_feature_announcement(
        db=db, variant='texting', execute=True, sender=sender)
    assert first['counts'] == {'sent': 1}
    second = lifecycle.process_feature_announcement(
        db=db, variant='texting', execute=True, sender=sender)
    assert second['attempted'] == 0
    assert len(sender.calls) == 1


def test_the_two_letters_are_independent(db):
    _customer(db)
    sender = Recorder()
    lifecycle.process_feature_announcement(
        db=db, variant='texting', execute=True, sender=sender)
    out = lifecycle.process_feature_announcement(
        db=db, variant='upload_schedule', execute=True, sender=sender)
    assert out['counts'] == {'sent': 1}
    assert len(sender.calls) == 2


@pytest.mark.parametrize('field', [
    'email_unsubscribed_at', 'digests_stopped_at', 'reauth_required_at'])
def test_excluded_states_never_receive(db, field):
    _customer(db, **{field: datetime.utcnow().isoformat()})
    out = lifecycle.process_feature_announcement(db=db, variant='texting')
    assert out['eligible'] == 0


def test_half_signed_up_accounts_are_left_to_the_rescue_funnel(db):
    user = _customer(db)
    db.update_user(user['id'], onboarding_complete=0)
    out = lifecycle.process_feature_announcement(db=db, variant='texting')
    assert out['eligible'] == 0


def test_brand_new_accounts_are_skipped_while_onboarding_runs(db):
    _customer(db, age_days=3)
    out = lifecycle.process_feature_announcement(db=db, variant='texting')
    assert out['eligible'] == 0


def test_onboarding_email_3_does_not_block_the_fall_texting_letter(db):
    # Email 3 was a sign-up pitch; this is a how-to. Alix 2026-09-01: send
    # it to everyone, including people who already text us.
    user = _customer(db)
    lifecycle.record_send(db, user, 'onboarding', 'onboard_3',
                          episode_id=lifecycle.ONBOARD_EPISODE,
                          trigger='test', send_status='sent')
    texting = lifecycle.process_feature_announcement(db=db, variant='texting')
    assert texting['eligible'] == 1


def test_limit_is_a_canary(db):
    for i in range(4):
        _customer(db, email=f'mom{i}@example.com')
    sender = Recorder()
    out = lifecycle.process_feature_announcement(
        db=db, variant='texting', execute=True, limit=2, sender=sender)
    assert out['attempted'] == 2
    assert len(sender.recipients) == 2


def test_unknown_variant_is_refused_without_sending(db):
    _customer(db)
    sender = Recorder()
    out = lifecycle.process_feature_announcement(
        db=db, variant='nope', execute=True, sender=sender)
    assert 'error' in out
    assert sender.calls == []


# ---------------------------------------------------------------------------
# Greeting
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('name,email,expected', [
    ('Karyn Marciniak', 'karyn.marciniak@gmail.com', 'Karyn'),
    ('Alix Grosbard', 'alixgrosbard@gmail.com', 'Alix'),
    # 20 of 74 active customers carry their email localpart as a display
    # name (measured 2026-08-31). "Hi savannahdboyd," is worse than no name.
    ('savannahdboyd', 'savannahdboyd@gmail.com', 'there'),
    ('meg.murphy07', 'meg.murphy07@gmail.com', 'there'),
    ('', 'someone@example.com', 'there'),
])
def test_greeting_never_uses_an_email_handle(name, email, expected):
    assert lifecycle._first_name(
        {'display_name': name, 'email': email}) == expected


# ---------------------------------------------------------------------------
# The back-to-school checkup, read back to the customer
# ---------------------------------------------------------------------------

def _kid(name, school=None, grade=None):
    return {'name': name, 'school': school, 'grade': grade}


def test_checkup_names_every_kid_with_grade_and_school():
    built = lifecycle.build_checkup_for_customer(
        {'display_name': 'Karyn Marciniak',
         'email': 'karyn.marciniak@gmail.com', 'digest_time': '19:00'},
        [_kid('Hazel', 'PS 87', 2), _kid('Etta', 'The Brownstone School')])
    text = built['text_body']
    assert 'Hazel — 2nd grade at PS 87' in text
    # A missing grade is stated, not hidden: it is a thing to go fix.
    assert 'Etta — The Brownstone School (no grade on file)' in text
    assert '7:00 PM' in text


def test_checkup_says_who_else_gets_it():
    user = {'display_name': 'Karyn Marciniak',
            'email': 'karyn.marciniak@gmail.com', 'digest_time': '07:00'}
    solo = lifecycle.build_checkup_for_customer(user, [_kid('Hazel')])
    assert "you're the only one getting it" in solo['text_body']
    shared = lifecycle.build_checkup_for_customer(
        user, [_kid('Hazel')], [{'email': 'dad@example.com', 'name': 'Mike'}])
    assert 'also goes to Mike' in shared['text_body']
    assert '7:00 AM' in shared['text_body']


def test_checkup_survives_an_empty_roster():
    built = lifecycle.build_checkup_for_customer(
        {'display_name': 'Karyn Marciniak',
         'email': 'karyn.marciniak@gmail.com', 'digest_time': '19:00'}, [])
    assert "don't have any children on file" in built['text_body']


def test_checkup_escapes_customer_entered_text():
    built = lifecycle.build_checkup_for_customer(
        {'display_name': 'Karyn Marciniak',
         'email': 'karyn.marciniak@gmail.com', 'digest_time': '19:00'},
        [_kid('<script>x</script>', 'PS 87', 2)])
    assert '<script>' not in built['html_body']


# ---------------------------------------------------------------------------
# The Tuesday schedule
# ---------------------------------------------------------------------------
from datetime import date  # noqa: E402


@pytest.fixture
def schedule_on(monkeypatch):
    monkeypatch.setenv('FEATURE_ANNOUNCE_ENABLED', '1')


@pytest.fixture
def schedule_off(monkeypatch):
    monkeypatch.delenv('FEATURE_ANNOUNCE_ENABLED', raising=False)


def test_flag_defaults_off(schedule_off):
    assert lifecycle.feature_announce_enabled() is False


def test_flag_is_registered():
    import web_server
    names = [n for n, _k, _c in web_server._KNOWN_FLAGS]
    assert 'FEATURE_ANNOUNCE_ENABLED' in names


def test_the_three_tuesdays_are_the_agreed_ones():
    assert lifecycle.ANNOUNCE_SCHEDULE == {
        date(2026, 9, 8): 'dashboard',
        date(2026, 9, 15): 'upload_schedule',
        date(2026, 9, 22): 'texting',
        date(2026, 9, 29): 'recipient',
    }
    for d in lifecycle.ANNOUNCE_SCHEDULE:
        assert d.weekday() == 1, f'{d} is not a Tuesday'


@pytest.mark.parametrize('when,expected', [
    (datetime(2026, 9, 8, 14, 0), 'dashboard'),         # 10am ET Sep 8
    (datetime(2026, 9, 15, 17, 0), 'upload_schedule'),  # 10am PT Sep 15
    (datetime(2026, 9, 22, 14, 0), 'texting'),
    (datetime(2026, 9, 3, 14, 0), None),                # a Thursday
    (datetime(2026, 9, 29, 14, 0), 'recipient'),
    (datetime(2026, 10, 6, 14, 0), None),               # after the run
])
def test_only_the_scheduled_days_have_a_letter(when, expected):
    assert lifecycle.scheduled_variant_for(when) == expected


def test_nothing_sends_while_the_flag_is_off(db, schedule_off):
    _customer(db)
    sender = Recorder()
    out = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 8, 14, 0), sender=sender)
    assert out['skipped_disabled'] is True
    assert sender.calls == []


def test_sends_at_ten_local_on_the_scheduled_day(db, schedule_on):
    _customer(db, email='ny@example.com')
    sender = Recorder()
    out = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 8, 14, 0), sender=sender)   # 10am ET
    assert out['counts'] == {'sent': 1}
    assert sender.recipients == ['ny@example.com']


def test_waits_for_the_customers_own_morning(db, schedule_on):
    user = _customer(db, email='la@example.com')
    db.update_user(user['id'], timezone='America/Los_Angeles')
    sender = Recorder()
    # 10am in New York is 7am in Los Angeles: too early for them.
    early = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 8, 14, 0), sender=sender)
    assert early['counts'] == {}
    later = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 8, 17, 0), sender=sender)   # 10am PT
    assert later['counts'] == {'sent': 1}


def test_an_hourly_re_run_on_the_same_day_does_not_resend(db, schedule_on):
    _customer(db)
    sender = Recorder()
    for hour in (14, 15):
        lifecycle.process_announcement_schedule(
            db=db, now=datetime(2026, 9, 8, hour, 0), sender=sender)
    assert len(sender.calls) == 1


def test_each_tuesday_sends_its_own_letter(db, schedule_on):
    _customer(db)
    sender = Recorder()
    for day in (8, 15, 22, 29):
        lifecycle.process_announcement_schedule(
            db=db, now=datetime(2026, 9, day, 14, 0), sender=sender)
    assert [c['subject'] for c in sender.calls] == [
        'What DailyNest can do for you this fall',
        'Upload the schedule once',
        'Text us the class WhatsApp thread',
        'Add someone to your briefing',
    ]


def test_dashboard_letter_lists_the_real_dashboard_rows_and_escapes():
    built = lifecycle.build_dashboard_announcement_email('Sarah')
    for thing in lifecycle.DASHBOARD_THINGS:
        assert thing in built['text_body']
    assert 'Pausing it while you&#x27;re away' in built['html_body']
    assert 'dailynest.io/dashboard' in built['html_body']
    # The Tuesday version does not carry the new-customer buttons line.
    assert 'three buttons' not in built['text_body']


def test_email_2_for_new_customers_is_the_map_letter_plus_buttons():
    built = lifecycle.build_first_briefing_email('Sarah')
    assert built['subject'] == 'What DailyNest can do for you'
    assert built['text_body'].startswith('Hi Sarah,\n\nYour first briefing has landed')
    assert 'You can text us' in built['text_body']
    assert 'You can upload a schedule' in built['text_body']
    assert 'See email' in built['text_body'] and 'Hide' in built['text_body']
    # Leads with the two features, then the map.
    body = built['text_body']
    assert body.index('You can text us') < body.index('You can upload a schedule')
    assert body.index('You can upload a schedule') < body.index('lives in your dashboard')


def test_the_recipient_letter_skips_a_household_that_already_shares(db):
    user = _customer(db)
    db.add_recipient(user['id'], 'dad@example.com', name='Mike')
    out = lifecycle.process_feature_announcement(db=db, variant='recipient')
    assert out['eligible'] == 0


def test_the_recipient_letter_goes_to_a_solo_household(db):
    _customer(db)
    out = lifecycle.process_feature_announcement(db=db, variant='recipient')
    assert out['eligible'] == 1


def test_a_customer_who_just_got_share_the_load_is_skipped(db):
    user = _customer(db)
    lifecycle.record_send(db, user, 'onboarding', 'onboard_4',
                          episode_id=lifecycle.ONBOARD_EPISODE,
                          trigger='test', send_status='sent')
    out = lifecycle.process_feature_announcement(db=db, variant='recipient')
    assert out['eligible'] == 0


# ---------------------------------------------------------------------------
# Timing and the letter that replaced "Quiet so far"
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('tz,when,expected', [
    # 7am ET reader: briefing at 11:00 UTC, letter the same morning at 10am ET.
    ('America/New_York', datetime(2026, 9, 8, 13, 0), False),   # 9am, too early
    ('America/New_York', datetime(2026, 9, 8, 14, 0), True),    # 10am
    ('America/New_York', datetime(2026, 9, 8, 16, 0), False),   # noon, passed
    # 7pm reader is not woken at 9pm; 10am their time is what counts.
    ('America/New_York', datetime(2026, 9, 9, 1, 0), False),    # 9pm
    ('America/Los_Angeles', datetime(2026, 9, 8, 17, 0), True), # 10am PT
    # Weekends included: a Saturday signup does not wait for Monday.
    ('America/New_York', datetime(2026, 9, 12, 14, 0), True),
])
def test_onboarding_letters_wait_for_a_civilised_hour(tz, when, expected):
    assert lifecycle._is_morning_send_hour(tz, when) is expected


def test_an_empty_first_briefing_never_claims_it_is_quiet():
    import inspect, digest_sender
    body = inspect.getsource(digest_sender.DigestSender._maybe_send_quiet_start)
    assert 'send_quiet_start_email' not in body
    assert 'build_dashboard_announcement_email' in body
