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


def test_customer_who_already_got_onboarding_email_3_is_skipped(db):
    user = _customer(db)
    lifecycle.record_send(db, user, 'onboarding', 'onboard_3',
                          episode_id=lifecycle.ONBOARD_EPISODE,
                          trigger='test', send_status='sent')
    texting = lifecycle.process_feature_announcement(db=db, variant='texting')
    assert texting['eligible'] == 0
    # The upload letter is a different feature; Email 3 says nothing about it.
    upload = lifecycle.process_feature_announcement(
        db=db, variant='upload_schedule')
    assert upload['eligible'] == 1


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
        date(2026, 9, 1): 'upload_schedule',
        date(2026, 9, 8): 'texting',
        date(2026, 9, 15): 'checkup',
    }
    for d in lifecycle.ANNOUNCE_SCHEDULE:
        assert d.weekday() == 1, f'{d} is not a Tuesday'


@pytest.mark.parametrize('when,expected', [
    (datetime(2026, 9, 1, 14, 0), 'upload_schedule'),   # 10am ET Sep 1
    (datetime(2026, 9, 8, 17, 0), 'texting'),           # 10am PT Sep 8
    (datetime(2026, 9, 15, 14, 0), 'checkup'),
    (datetime(2026, 9, 3, 14, 0), None),                # a Thursday
    (datetime(2026, 9, 22, 14, 0), None),               # after the run
])
def test_only_the_scheduled_days_have_a_letter(when, expected):
    assert lifecycle.scheduled_variant_for(when) == expected


def test_nothing_sends_while_the_flag_is_off(db, schedule_off):
    _customer(db)
    sender = Recorder()
    out = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 1, 14, 0), sender=sender)
    assert out['skipped_disabled'] is True
    assert sender.calls == []


def test_sends_at_ten_local_on_the_scheduled_day(db, schedule_on):
    _customer(db, email='ny@example.com')
    sender = Recorder()
    out = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 1, 14, 0), sender=sender)   # 10am ET
    assert out['counts'] == {'sent': 1}
    assert sender.recipients == ['ny@example.com']


def test_waits_for_the_customers_own_morning(db, schedule_on):
    user = _customer(db, email='la@example.com')
    db.update_user(user['id'], timezone='America/Los_Angeles')
    sender = Recorder()
    # 10am in New York is 7am in Los Angeles: too early for them.
    early = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 1, 14, 0), sender=sender)
    assert early['counts'] == {}
    later = lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 1, 17, 0), sender=sender)   # 10am PT
    assert later['counts'] == {'sent': 1}


def test_an_hourly_re_run_on_the_same_day_does_not_resend(db, schedule_on):
    _customer(db)
    sender = Recorder()
    for hour in (14, 15):
        lifecycle.process_announcement_schedule(
            db=db, now=datetime(2026, 9, 1, hour, 0), sender=sender)
    assert len(sender.calls) == 1


def test_each_tuesday_sends_its_own_letter(db, schedule_on):
    _customer(db)
    sender = Recorder()
    for day in (1, 8, 15):
        lifecycle.process_announcement_schedule(
            db=db, now=datetime(2026, 9, day, 14, 0), sender=sender)
    assert [c['subject'] for c in sender.calls] == [
        'Upload the schedule once',
        'Text us the class WhatsApp thread',
        'A 60-second checkup before the school year',
    ]


def test_the_checkup_reads_the_real_roster(db, schedule_on):
    user = _customer(db)
    db.add_child(user['id'], 'Hazel', school='PS 87')
    sender = Recorder()
    lifecycle.process_announcement_schedule(
        db=db, now=datetime(2026, 9, 15, 14, 0), sender=sender)
    assert 'Hazel' in sender.calls[0]['html_body']


def test_a_customer_who_got_onboarding_email_5_skips_the_checkup(db):
    user = _customer(db)
    lifecycle.record_send(db, user, 'onboarding', 'onboard_5',
                          episode_id=lifecycle.ONBOARD_EPISODE,
                          trigger='test', send_status='sent')
    out = lifecycle.process_feature_announcement(db=db, variant='checkup')
    assert out['eligible'] == 0


# ---------------------------------------------------------------------------
# Admin preview — the checkup is not in ANNOUNCE_BUILDERS
# ---------------------------------------------------------------------------

@pytest.fixture
def announce_client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    import web_server
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_admin_preview_accepts_the_checkup(announce_client):
    """The third Tuesday letter used to 400 as 'unknown variant' because
    the route gated on ANNOUNCE_BUILDERS, which has no checkup."""
    r = announce_client.get(
        '/admin/feature-announce?key=test-admin-key'
        '&variant=checkup&preview=1')
    assert r.status_code == 400
    body = r.get_json()
    assert 'real customer' in body['error']
    assert 'unknown variant' not in (body.get('error') or '')


def test_admin_preview_still_refuses_a_made_up_variant(announce_client):
    r = announce_client.get(
        '/admin/feature-announce?key=test-admin-key'
        '&variant=nope&preview=1')
    assert r.status_code == 400
    assert r.get_json()['error'] == 'unknown variant'
