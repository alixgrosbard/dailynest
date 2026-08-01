"""Twice daily is retired for NEW signups, and untouched for everyone on it.

Founder call 2026-07-31: stop offering morning-and-evening. The deliberate part
is the second half. Removing the scheduler branch, or dropping the settings
option, would silently move a paying customer off the schedule she chose -- the
same failure as the Fix 1 select bug, just from the other direction. So:

  * onboarding cannot create it, form or hand-crafted POST
  * settings offers it only to someone who already has it
  * settings keeps honoring it for her, and never grants it to anyone else
  * switching off it still works, because that is her decision to make
  * the scheduler still fires both sends for an existing row
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


def _render(app, name, **ctx):
    from flask import render_template
    with app.test_request_context('/'):
        return render_template(name, **ctx)


def _freq_options(html):
    block = re.search(
        r'<select[^>]*name="digest_frequency".*?</select>', html, re.S)
    assert block, 'digest_frequency select not found'
    return re.findall(r'<option value="([^"]*)"', block.group(0))


def _seed(temp_db, email, **fields):
    uid = temp_db.create_user(email, 'g-' + email, 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1, **fields)
    # household_is_onboarded requires a connected inbox alongside the flag
    # since 2026-07-31 (email-first signup); the scheduler tests below don't
    # register a job without one.
    temp_db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    return uid


def _settings_user(**over):
    base = {
        'id': 'u1', 'email': 'p@example.com', 'display_name': 'P',
        'digest_time': '07:00', 'timezone': 'America/New_York',
        'digest_frequency': 'daily', 'digest_days': 'everyday',
        'saturday_recap_enabled': 1, 'onboarding_complete': 1, 'is_active': 1,
    }
    base.update(over)
    return base


# ---------------- onboarding no longer offers it ----------------

def _onboard_html(app):
    return _render(app, 'onboard/schedule.html', card_free_on=False,
                   sms_channel_live=False, trial_days=30, charge_day=31,
                   default_cadence='annual', price_annual_monthly='$20',
                   price_annual_total='$240', price_monthly='$24')


def test_onboarding_frequency_options_exclude_twice_daily(app):
    assert _freq_options(_onboard_html(app)) == ['daily', 'weekdays', 'weekly']


def test_onboarding_drops_the_morning_evening_fields(app):
    html = _onboard_html(app)
    assert 'digest_time_morning' not in html
    assert 'digest_time_evening' not in html
    assert 'twice-time' not in html


def test_onboarding_post_cannot_create_twice_daily(app, temp_db):
    """A hand-crafted POST is the only way to send the retired value now."""
    from flask import session
    uid = temp_db.create_user('new@example.com', 'g-new', 'P')
    with app.test_request_context('/onboard/schedule', method='POST', data={
            'digest_frequency': 'twice_daily',
            'digest_time_morning': '07:00',
            'digest_time_evening': '19:00',
            'digest_time': '07:00',
            'timezone': 'America/New_York'}):
        session['user_id'] = uid
        ws.onboard_schedule()
    row = temp_db.get_user(uid)
    assert row['digest_frequency'] == 'daily'
    assert ',' not in (row['digest_time'] or '')


def test_onboarding_post_still_accepts_the_three_real_options(app, temp_db):
    from flask import session
    for freq, expect_freq, expect_days in (
            ('daily', 'daily', 'everyday'),
            ('weekdays', 'daily', 'weekdays'),
            ('weekly', 'weekly', 'wed')):
        uid = temp_db.create_user(f'{freq}@example.com', f'g-{freq}', 'P')
        with app.test_request_context('/onboard/schedule', method='POST', data={
                'digest_frequency': freq, 'digest_time': '08:00',
                'digest_day': 'wed', 'timezone': 'America/Chicago'}):
            session['user_id'] = uid
            ws.onboard_schedule()
        row = temp_db.get_user(uid)
        assert row['digest_frequency'] == expect_freq
        assert row['digest_days'] == expect_days


# ---------------- settings shows it only to whoever has it ----------------

def test_settings_hides_twice_daily_from_a_daily_customer(app):
    html = _render(app, 'settings_schedule.html', user=_settings_user())
    assert 'twice_daily' not in _freq_options(html)


def test_settings_still_shows_twice_daily_to_someone_on_it(app):
    html = _render(app, 'settings_schedule.html', user=_settings_user(
        digest_frequency='twice_daily', digest_time='07:00,19:00'))
    assert 'twice_daily' in _freq_options(html)


def test_settings_does_not_misrepresent_her_current_schedule(app):
    """She must be able to read her real setting off the page."""
    html = _render(app, 'settings_schedule.html', user=_settings_user(
        digest_frequency='twice_daily', digest_time='07:00,19:00'))
    assert "You're on twice daily, at 7:00 AM, 7:00 PM" in html


def test_settings_leaves_the_other_options_available_to_her(app):
    """Switching away must stay possible -- retiring it is not trapping her."""
    opts = _freq_options(_render(app, 'settings_schedule.html',
                                 user=_settings_user(
                                     digest_frequency='twice_daily',
                                     digest_time='07:00,19:00')))
    for choice in ('daily', 'weekdays', 'weekly'):
        assert choice in opts


# ---------------- settings POST ----------------

def _post(app, uid, data):
    from flask import session
    with app.test_request_context('/settings/digest', method='POST',
                                  data=data):
        session['user_id'] = uid
        resp = ws.settings_digest()
        location = getattr(resp, 'location', '') or ''
        assert 'setup-required' not in location and 'onboard' not in location, \
            f'POST never reached the handler, bounced to {location}'
        return resp


def test_existing_twice_daily_customer_keeps_it_when_she_saves(app, temp_db):
    """She toggles the Saturday recap. Her schedule must not move."""
    uid = _seed(temp_db, 'keep@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily', digest_days='everyday')
    _post(app, uid, {'digest_time': '07:00,19:00',
                     'digest_frequency': 'twice_daily',
                     'timezone': 'America/New_York'})
    row = temp_db.get_user(uid)
    assert row['digest_frequency'] == 'twice_daily'
    assert row['digest_time'] == '07:00,19:00'


def test_a_daily_customer_cannot_post_her_way_onto_twice_daily(app, temp_db):
    """The form no longer offers it to her, and the server agrees."""
    uid = _seed(temp_db, 'sneak@example.com', digest_time='07:00',
                digest_frequency='daily')
    _post(app, uid, {'digest_time': '07:00', 'digest_frequency': 'twice_daily',
                     'timezone': 'America/New_York'})
    assert temp_db.get_user(uid)['digest_frequency'] == 'daily'


def test_she_can_still_leave_twice_daily_on_purpose(app, temp_db):
    uid = _seed(temp_db, 'leave@example.com', digest_time='07:00,19:00',
                digest_frequency='twice_daily')
    _post(app, uid, {'digest_time': '19:00', 'digest_frequency': 'daily',
                     'timezone': 'America/New_York'})
    row = temp_db.get_user(uid)
    assert row['digest_frequency'] == 'daily'
    assert row['digest_time'] == '19:00'


# ---------------- the scheduler is deliberately untouched ----------------

class _RecordingScheduler:
    def __init__(self):
        self._jobs = {}
        self.added = []

    def get_job(self, job_id):
        return self._jobs.get(job_id)

    def remove_job(self, job_id):
        self._jobs.pop(job_id, None)

    def add_job(self, *a, **kw):
        self.added.append(kw)
        self._jobs[kw.get('id')] = object()

    def get_jobs(self):
        return list(self._jobs.values())

    def start(self):
        pass

    def shutdown(self, *a, **kw):
        pass


def _schedule(temp_db, monkeypatch, uid):
    import scheduler as scheduler_mod
    fake = _RecordingScheduler()
    monkeypatch.setattr(scheduler_mod, 'BackgroundScheduler',
                        lambda *a, **kw: fake)
    hh_id = temp_db.get_user(uid)['household_id']
    sched = scheduler_mod.MultiUserScheduler(db=temp_db)
    sched.update_household_schedule(hh_id)
    return fake, hh_id


def _fire_times(fake):
    out = []
    for kw in fake.added:
        trig = kw.get('trigger')
        fields = {f.name: str(f) for f in trig.fields}
        out.append((fields['hour'], fields['minute']))
    return sorted(out)


def test_scheduler_still_fires_both_sends_for_an_existing_row(temp_db,
                                                              monkeypatch):
    """Nothing can create this state any more. It must still work for the
    customers who are in it."""
    uid = temp_db.create_user('legacy@example.com', 'g-legacy', 'P')
    temp_db.update_user(uid, onboarding_complete=1, digest_time='07:00,19:00',
                        digest_frequency='twice_daily', digest_days='everyday')
    temp_db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    temp_db.backfill_households()
    temp_db.sync_household_schedule_from_primary(uid)

    fake, hh_id = _schedule(temp_db, monkeypatch, uid)
    ids = [kw.get('id') for kw in fake.added]
    assert f'digest_household_{hh_id}' in ids
    assert f'digest_household_{hh_id}_2' in ids
    assert _fire_times(fake) == [('19', '0'), ('7', '0')]


def test_scheduler_still_fires_one_send_for_a_daily_row(temp_db, monkeypatch):
    uid = temp_db.create_user('normal@example.com', 'g-normal', 'P')
    temp_db.update_user(uid, onboarding_complete=1, digest_time='07:00',
                        digest_frequency='daily', digest_days='everyday')
    temp_db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    temp_db.backfill_households()
    temp_db.sync_household_schedule_from_primary(uid)

    fake, hh_id = _schedule(temp_db, monkeypatch, uid)
    ids = [kw.get('id') for kw in fake.added]
    assert f'digest_household_{hh_id}' in ids
    assert f'digest_household_{hh_id}_2' not in ids


def test_admin_override_can_still_set_twice_daily(app, temp_db, monkeypatch):
    """The hand lever stays. It is how we'd honor a support request without
    reopening the option to everyone."""
    monkeypatch.setenv('ADMIN_KEY', 'k' * 8)
    uid = _seed(temp_db, 'admin-set@example.com', digest_time='07:00',
                digest_frequency='daily')
    email = temp_db.get_user(uid)['email']
    with app.test_request_context(
            f'/admin/set-frequency?key={"k" * 8}&email={email}'
            '&frequency=twice_daily'):
        ws.admin_set_frequency()
    assert temp_db.get_user(uid)['digest_frequency'] == 'twice_daily'
