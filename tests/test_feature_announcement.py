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
def test_letter_builds_with_subject_and_both_parts(variant):
    built = lifecycle.ANNOUNCE_BUILDERS[variant]('Sarah')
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
