"""WEATHER_CITY_DISPLAY (2026-09-27) -- which town the weather line is
guessing, where the guess came from, and how a family changes it.

Builds on the WEATHER_LINE_ENABLED ship (`weather_line.py`,
`school_location.py`): this flag adds a new column
(`users.zip_code_source`), a new module (`weather_location.py`), and two
small bits of markup, gated so the flag OFF is byte-identical.

No test in this file touches the network -- every ZIP-to-town lookup is
either seeded straight into the cache (`weather_line._store_place`) or
handed a frozen `http_get` stub, the same idiom `tests/test_weather_line.py`
and `tests/test_school_location.py` already use.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import school_location as sl
import weather_line as wl
import weather_location as wloc


def _scratch(tmpdir):
    """Point the overlay + ZIP caches at a scratch dir and forget them."""
    os.environ['DATABASE_PATH'] = os.path.join(str(tmpdir), 'x.db')
    sl._OVERLAY_MEMO['loaded'] = False
    sl._OVERLAY_MEMO['data'] = {}
    wl._ZIP_MEMO.clear()
    wl._FORECAST_MEMO.clear()


def _zippopotam(city='Greenwich', state='CT', lat='41.0', lon='-73.6'):
    return {'places': [{'place name': city, 'state abbreviation': state,
                        'latitude': lat, 'longitude': lon}]}


# ==========================================================================
# school_location.py -- the overlay, legacy string vs dict
# ==========================================================================

def test_overlay_reads_legacy_string_and_dict(tmpdir):
    _scratch(tmpdir)
    with open(sl._overlay_path(), 'w') as fh:
        json.dump({
            'legacy school': '10024',
            'new school': {'zip': '10025', 'city': 'New York',
                           'state': 'NY', 'source': 'search',
                           'school': 'New School'},
        }, fh)
    sl._OVERLAY_MEMO['loaded'] = False
    overlay = sl._load_overlay()
    assert sl._entry_zip(overlay['legacy school']) == '10024'
    assert sl._entry_zip(overlay['new school']) == '10025'
    # A legacy plain string was only ever written by the admin route, so
    # it counts as an admin placement even with no explicit 'source'.
    assert sl._entry_source(overlay['legacy school']) == 'admin'
    assert sl._entry_source(overlay['new school']) == 'search'
    # zip_for_school still just returns the ZIP, either shape.
    assert sl.zip_for_school('Legacy School') == '10024'
    assert sl.zip_for_school('New School') == '10025'


def test_a_junk_dict_entry_in_the_overlay_is_dropped(tmpdir):
    _scratch(tmpdir)
    with open(sl._overlay_path(), 'w') as fh:
        json.dump({'bad school': {'zip': 'not a zip', 'city': 'X'}}, fh)
    sl._OVERLAY_MEMO['loaded'] = False
    assert sl.zip_for_school('Bad School') is None


# ==========================================================================
# remember_school_location -- the automated (search) placement
# ==========================================================================

def test_remember_school_location_refuses_a_generic_name(tmpdir):
    _scratch(tmpdir)
    assert sl.remember_school_location('Riverside', '10024') is False
    assert sl.zip_for_school('Riverside') is None


def test_remember_school_location_refuses_a_bad_zip(tmpdir):
    _scratch(tmpdir)
    for junk in ('1234', 'abcde', '', None, '100245'):
        assert sl.remember_school_location(
            'Keewaydin Elementary', junk) is False
    assert sl.zip_for_school('Keewaydin Elementary') is None


def test_remember_school_location_places_a_distinctive_school(tmpdir):
    _scratch(tmpdir)
    assert sl.remember_school_location(
        'Keewaydin Elementary', '55410', city='Minneapolis',
        state='MN') is True
    place = sl.school_location_for('Keewaydin Elementary')
    assert place == {'zip': '55410', 'city': 'Minneapolis', 'state': 'MN',
                      'source': 'search', 'school': 'Keewaydin Elementary'}


def test_remember_school_location_never_overwrites_an_admin_placement(tmpdir):
    _scratch(tmpdir)
    sl.remember_school_zip('Keewaydin Elementary', '55410')  # admin
    assert sl.remember_school_location(
        'Keewaydin Elementary', '55499', city='Wrong', state='ZZ') is False
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'


def test_remember_school_location_can_overwrite_an_earlier_search(tmpdir):
    _scratch(tmpdir)
    assert sl.remember_school_location(
        'Keewaydin Elementary', '55410', source='search') is True
    assert sl.remember_school_location(
        'Keewaydin Elementary', '55411', source='search') is True
    assert sl.zip_for_school('Keewaydin Elementary') == '55411'


def test_curated_schools_carry_city_and_state(tmpdir):
    _scratch(tmpdir)
    assert sl.school_location_for('Ethical Culture Fieldston School') == {
        'zip': '10023', 'city': 'New York', 'state': 'NY',
        'source': 'curated', 'school': 'Ethical Culture Fieldston School'}
    assert sl.school_location_for('Breck School') == {
        'zip': '55422', 'city': 'Golden Valley', 'state': 'MN',
        'source': 'curated', 'school': 'Breck School'}


# ==========================================================================
# resolve_zip / place_for_family -- typed / admin / school / legacy NULL
# ==========================================================================

def test_resolve_zip_typed_and_admin(tmpdir):
    _scratch(tmpdir)
    typed = {'zip_code': '10024', 'zip_code_source': 'typed'}
    assert sl.resolve_zip(typed) == ('10024', 'typed')

    admin = {'zip_code': '10024', 'zip_code_source': 'admin'}
    assert sl.resolve_zip(admin) == ('10024', 'admin')


def test_resolve_zip_legacy_null_source_reads_as_typed(tmpdir):
    _scratch(tmpdir)
    no_column = {'zip_code': '10024'}
    assert sl.resolve_zip(no_column) == ('10024', 'typed')
    explicit_null = {'zip_code': '10024', 'zip_code_source': None}
    assert sl.resolve_zip(explicit_null) == ('10024', 'typed')


def test_resolve_zip_school_source_unchanged(tmpdir):
    _scratch(tmpdir)
    user = {'timezone': 'America/New_York'}
    kids = [{'school': 'Ethical Culture Fieldston School'}]
    assert sl.resolve_zip(user, kids) == ('10023', 'school')


def test_place_for_family_carries_town_and_school(tmpdir):
    _scratch(tmpdir)
    place = sl.place_for_family(
        {'timezone': 'America/New_York'},
        [{'school': 'Ethical Culture Fieldston School'}])
    assert place == {'zip': '10023', 'source': 'school', 'city': 'New York',
                      'state': 'NY', 'school': 'Ethical Culture Fieldston School'}
    typed_place = sl.place_for_family({'zip_code': '10024',
                                       'zip_code_source': 'admin'})
    assert typed_place == {'zip': '10024', 'source': 'admin', 'city': '',
                           'state': '', 'school': ''}
    assert sl.place_for_family({}) is None


# ==========================================================================
# weather_line.place_for_zip -- cache-first, network only when allowed
# ==========================================================================

def test_place_for_zip_cache_first_then_one_network_call(tmpdir):
    _scratch(tmpdir)
    calls = []

    def _get(url):
        calls.append(url)
        return _zippopotam()

    place = wl.place_for_zip('06830', http_get=_get)
    assert place == {'city': 'Greenwich', 'state': 'CT'}
    assert len(calls) == 1

    # Second call, even after the in-process memo is cleared, is served
    # from disk -- no further network.
    wl._ZIP_MEMO.clear()
    again = wl.place_for_zip('06830', http_get=_get)
    assert again == place
    assert len(calls) == 1


def test_place_for_zip_network_only_when_allowed(tmpdir):
    _scratch(tmpdir)
    calls = []

    def _get(url):
        calls.append(url)
        return _zippopotam()

    assert wl.place_for_zip('06830', http_get=_get,
                            allow_network=False) is None
    assert calls == []
    # A cached ZIP still answers with allow_network=False.
    wl._store_place('06830', 'Greenwich', 'CT')
    assert wl.place_for_zip('06830', http_get=_get,
                            allow_network=False) == {
        'city': 'Greenwich', 'state': 'CT'}
    assert calls == []


def test_place_for_zip_bad_payload_is_no_answer(tmpdir):
    _scratch(tmpdir)
    assert wl.place_for_zip('06830', http_get=lambda u: None) is None
    assert wl.place_for_zip('06830', http_get=lambda u: {'places': []}) is None


def test_geocode_zip_falls_through_to_zippopotam_captures_the_place(tmpdir):
    _scratch(tmpdir)

    def _get(url):
        if 'geocoder' in url:
            return {'result': {'addressMatches': []}}      # Census misses
        if 'zippopotam' in url:
            return _zippopotam()
        return None

    located = wl.geocode_zip('06830', http_get=_get)
    assert located == {'lat': 41.0, 'lon': -73.6}
    # Captured for free -- place_for_zip must not need the network again.
    place = wl.place_for_zip('06830', allow_network=False)
    assert place == {'city': 'Greenwich', 'state': 'CT'}


def test_point_for_zip_still_resolves_with_a_city_state_only_entry(tmpdir):
    _scratch(tmpdir)
    # As place_for_zip would leave it: a cache entry with no 'hourly_url'.
    wl._store_place('10024', 'New York', 'NY')

    def _get(url):
        if 'geocoder' in url:
            return {'result': {'addressMatches': [
                {'coordinates': {'x': -73.97, 'y': 40.78}}]}}
        if '/points/' in url:
            return {'properties': {'forecastHourly':
                                   'https://api.weather.gov/h'}}
        return None

    point = wl.point_for_zip('10024', http_get=_get)
    assert point['hourly_url'] == 'https://api.weather.gov/h'
    # City/state known from before are folded back in, not lost.
    assert point['city'] == 'New York'
    assert point['state'] == 'NY'


# ==========================================================================
# weather_location.weather_location_label -- the sentence per source
# ==========================================================================

def test_label_typed(tmpdir):
    _scratch(tmpdir)
    wl._store_place('06830', 'Greenwich', 'CT')
    user = {'zip_code': '06830', 'zip_code_source': 'typed'}
    label = wloc.weather_location_label(user, [])
    assert label['source'] == 'typed'
    assert label['place'] == 'Greenwich, CT'
    assert label['line'] == 'Weather for Greenwich, CT (your ZIP).'


def test_label_admin(tmpdir):
    _scratch(tmpdir)
    wl._store_place('06830', 'Greenwich', 'CT')
    user = {'zip_code': '06830', 'zip_code_source': 'admin'}
    label = wloc.weather_location_label(user, [])
    assert label['source'] == 'admin'
    assert label['line'] == ("Weather for Greenwich, CT. That's our best "
                             "guess, change it if it's wrong.")


def test_label_school(tmpdir):
    _scratch(tmpdir)
    wl._store_place('10023', 'New York', 'NY')
    user = {'timezone': 'America/New_York'}
    children = [{'school': 'Ethical Culture Fieldston School'}]
    label = wloc.weather_location_label(user, children)
    assert label['source'] == 'school'
    assert label['school'] == 'Ethical Culture Fieldston School'
    assert label['line'] == (
        'Weather for New York, NY, near Ethical Culture Fieldston School. '
        'Change it if you live somewhere else.')


def test_label_falls_back_to_bare_zip_when_no_town_is_known(tmpdir):
    _scratch(tmpdir)
    user = {'zip_code': '06830', 'zip_code_source': 'admin'}
    label = wloc.weather_location_label(user, [], allow_network=False)
    assert label['place'] == 'ZIP 06830'
    assert label['line'] == ("Weather for ZIP 06830. That's our best "
                             "guess, change it if it's wrong.")


def test_label_is_none_with_no_zip_and_no_placeable_school(tmpdir):
    _scratch(tmpdir)
    assert wloc.weather_location_label({}, []) is None
    assert wloc.weather_location_label(
        {'timezone': 'America/New_York'},
        [{'school': 'Keewaydin Elementary'}]) is None


def test_label_never_raises_on_a_broken_input(tmpdir):
    _scratch(tmpdir)
    assert wloc.weather_location_label(None, None) is None


# ==========================================================================
# The flag reader
# ==========================================================================

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv(wloc.FLAG, raising=False)
    assert wloc.enabled() is False


def test_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON'):
        monkeypatch.setenv(wloc.FLAG, v)
        assert wloc.enabled() is True


# ==========================================================================
# The routes: settings save, /admin/weather/set-zip, /admin/weather/mark-guess
# ==========================================================================

def test_settings_save_sets_typed_and_clearing_nulls_both(app, temp_db):
    from flask import session
    from web_server import settings_digest

    uid = temp_db.create_user('parent@example.com', 'g-zip-1', 'Parent')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)

    def _post(form):
        with app.test_request_context('/settings/digest', method='POST',
                                      data=form):
            session['user_id'] = uid
            return settings_digest()

    _post({'digest_time': '07:00', 'timezone': 'America/New_York',
          'digest_frequency': 'daily', 'zip_code': '10024'})
    user = temp_db.get_user(uid)
    assert user['zip_code'] == '10024'
    assert user['zip_code_source'] == 'typed'

    _post({'digest_time': '07:00', 'timezone': 'America/New_York',
          'digest_frequency': 'daily', 'zip_code': ''})
    user = temp_db.get_user(uid)
    assert user['zip_code'] is None
    assert user['zip_code_source'] is None


def test_settings_save_ignores_a_malformed_zip(app, temp_db):
    """A bad ZIP keeps whatever was already stored, source included."""
    from flask import session
    from web_server import settings_digest

    uid = temp_db.create_user('parent2@example.com', 'g-zip-2', 'Parent')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        zip_code='10024', zip_code_source='admin')

    with app.test_request_context('/settings/digest', method='POST',
                                  data={'digest_time': '07:00',
                                        'timezone': 'America/New_York',
                                        'digest_frequency': 'daily',
                                        'zip_code': 'not a zip'}):
        session['user_id'] = uid
        settings_digest()

    user = temp_db.get_user(uid)
    assert user['zip_code'] == '10024'
    assert user['zip_code_source'] == 'admin'


def test_admin_set_zip_marks_admin(client, app, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    uid = temp_db.create_user('pilot@example.com', 'g-zip-3', 'Pilot')

    resp = client.get('/admin/weather/set-zip?key=secret'
                      '&user=pilot@example.com&zip=10024&execute=1')
    assert resp.status_code == 200
    assert resp.get_json()['zip_code_source'] == 'admin'
    user = temp_db.get_user(uid)
    assert user['zip_code'] == '10024'
    assert user['zip_code_source'] == 'admin'


def test_admin_set_zip_dry_run_changes_nothing(client, app, temp_db,
                                               monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    uid = temp_db.create_user('pilot2@example.com', 'g-zip-4', 'Pilot')

    resp = client.get('/admin/weather/set-zip?key=secret'
                      '&user=pilot2@example.com&zip=10024')
    assert resp.status_code == 200
    assert resp.get_json()['dry_run'] is True
    user = temp_db.get_user(uid)
    assert not user.get('zip_code')


def test_mark_guess_dry_run_changes_nothing(client, app, temp_db,
                                            monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    uid = temp_db.create_user('withzip@example.com', 'g-mg-1', 'A')
    temp_db.update_user(uid, zip_code='10024', zip_code_source='typed')

    resp = client.get('/admin/weather/mark-guess?key=secret'
                      '&user=withzip@example.com')
    data = resp.get_json()
    assert data['execute'] is False
    row = data['results'][0]
    assert row['old_source'] == 'typed'
    assert row['new_source'] == 'admin'
    assert row['status'] == 'dry_run'
    # Nothing actually changed.
    assert temp_db.get_user(uid)['zip_code_source'] == 'typed'


def test_mark_guess_execute_only_changes_users_with_a_zip(client, app,
                                                          temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    uid_with_zip = temp_db.create_user('withzip2@example.com', 'g-mg-2', 'A')
    temp_db.update_user(uid_with_zip, zip_code='10024',
                        zip_code_source='typed')
    uid_no_zip = temp_db.create_user('nozip@example.com', 'g-mg-3', 'B')

    resp = client.get('/admin/weather/mark-guess?key=secret'
                      '&user=withzip2@example.com,nozip@example.com'
                      '&execute=1')
    data = resp.get_json()
    assert data['execute'] is True
    statuses = {r['user']: r['status'] for r in data['results']}
    assert statuses['withzip2@example.com'] == 'updated'
    assert statuses['nozip@example.com'] == 'skipped -- no ZIP on file'

    assert temp_db.get_user(uid_with_zip)['zip_code_source'] == 'admin'
    assert temp_db.get_user(uid_no_zip).get('zip_code_source') is None


def test_mark_guess_unknown_account_is_named_not_a_crash(client, app,
                                                          monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    resp = client.get('/admin/weather/mark-guess?key=secret'
                      '&user=nobody@example.com')
    data = resp.get_json()
    assert data['results'][0]['status'] == 'no such account'


def test_admin_routes_404_without_the_key(client, app, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    assert client.get('/admin/weather/mark-guess?user=a@x.com'
                      ).status_code == 404
    assert client.get('/admin/weather/set-zip?user=a@x.com&zip=10024'
                      ).status_code == 404


# ==========================================================================
# Templates: flag OFF is byte-identical, flag ON shows the right text
# ==========================================================================

def _make_settings_user(temp_db, email='settingsuser@example.com',
                        gid='g-settings-1'):
    uid = temp_db.create_user(email, gid, 'Settings User')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    return uid


def _render_settings_schedule(app, uid):
    from flask import session
    from web_server import settings_schedule
    with app.test_request_context('/settings/schedule'):
        session['user_id'] = uid
        return settings_schedule()


def test_settings_schedule_flag_off_has_no_new_markup(app, temp_db,
                                                       monkeypatch):
    monkeypatch.delenv(wloc.FLAG, raising=False)
    monkeypatch.delenv(wl.FLAG, raising=False)
    uid = _make_settings_user(temp_db)
    temp_db.update_user(uid, zip_code='10024', zip_code_source='admin')
    html = _render_settings_schedule(app, uid)
    assert 'Change</a>' not in html
    assert 'Add your ZIP to get the morning weather.' not in html
    # The old, unconditional ZIP box is untouched: her real stored ZIP
    # still rides as the value (the pre-flag behavior, admin-guess and
    # all -- this column existing does not change anything until the
    # flag is on).
    assert 'value="10024"' in html
    assert 'placeholder="10024"' in html


def test_settings_schedule_flag_on_shows_the_label_and_hides_the_guess(
        app, temp_db, monkeypatch):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    uid = _make_settings_user(temp_db, email='guessed@example.com',
                              gid='g-settings-2')
    temp_db.update_user(uid, zip_code='10024', zip_code_source='admin')
    wl._store_place('10024', 'New York', 'NY')

    html = _render_settings_schedule(app, uid)
    # Rendered through Jinja's autoescape, so the apostrophes come back
    # as HTML entities -- this is the literal markup a browser gets.
    assert ("Weather for New York, NY. That&#39;s our best guess, "
           "change it if it&#39;s wrong.") in html
    assert 'Change</a>' in html
    # The admin guess never rides in as the field's VALUE.
    assert 'value=""' in html
    assert 'placeholder="10024"' in html


def test_settings_schedule_flag_on_a_typed_zip_keeps_its_value(
        app, temp_db, monkeypatch):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    uid = _make_settings_user(temp_db, email='typed@example.com',
                              gid='g-settings-3')
    temp_db.update_user(uid, zip_code='10024', zip_code_source='typed')
    wl._store_place('10024', 'New York', 'NY')

    html = _render_settings_schedule(app, uid)
    assert 'Weather for New York, NY (your ZIP).' in html
    assert 'value="10024"' in html


def test_settings_schedule_flag_on_no_zip_invites_one(app, temp_db,
                                                       monkeypatch):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    uid = _make_settings_user(temp_db, email='nozip3@example.com',
                              gid='g-settings-4')
    html = _render_settings_schedule(app, uid)
    assert 'Add your ZIP to get the morning weather.' in html


def _render_dashboard(app, uid):
    from flask import session
    import web_server as ws
    with app.test_request_context('/dashboard'):
        session['user_id'] = uid
        return ws.dashboard()


def _make_dashboard_user(temp_db, email='dashuser@example.com',
                         gid='g-dash-1'):
    uid = temp_db.create_user(email, gid, 'Dash User')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        is_active=1)
    return uid


def test_dashboard_flag_off_has_no_new_markup(app, temp_db, monkeypatch):
    monkeypatch.delenv(wloc.FLAG, raising=False)
    monkeypatch.delenv(wl.FLAG, raising=False)
    uid = _make_dashboard_user(temp_db)
    temp_db.update_user(uid, zip_code='10024', zip_code_source='typed')
    html = _render_dashboard(app, uid)
    assert 'Weather for' not in html


def test_dashboard_flag_on_shows_the_line(app, temp_db, monkeypatch):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    uid = _make_dashboard_user(temp_db, email='dashguess@example.com',
                               gid='g-dash-2')
    temp_db.update_user(uid, zip_code='10024', zip_code_source='typed')
    wl._store_place('10024', 'New York', 'NY')
    html = _render_dashboard(app, uid)
    assert 'Weather for New York, NY' in html
    assert 'Change</a>' in html


def test_dashboard_never_calls_the_network(app, temp_db, monkeypatch):
    """The dashboard's location line is cache-only. A ZIP with no cached
    town yet must fall back to the bare-ZIP sentence rather than block a
    page render on a live geocode."""
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    uid = _make_dashboard_user(temp_db, email='dashnonet@example.com',
                               gid='g-dash-3')
    temp_db.update_user(uid, zip_code='30301', zip_code_source='typed')

    called = []
    monkeypatch.setattr(wl, '_http_json',
                        lambda *a, **kw: called.append(a) or None)

    html = _render_dashboard(app, uid)
    assert called == []
    assert 'Weather for ZIP 30301' in html



def test_untouched_save_keeps_an_admin_guess(app, temp_db):
    """Our guess rides in the box only as a placeholder, so an untouched
    save posts an empty ZIP; that must not wipe it. The same ZIP sent
    back stays our guess; a different one becomes hers."""
    from flask import session
    from web_server import settings_digest

    uid = temp_db.create_user('guess@example.com', 'g-zip-9', 'Parent')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        zip_code='06830', zip_code_source='admin')

    def _post(zip_code):
        with app.test_request_context('/settings/digest', method='POST',
                                      data={'digest_time': '07:00',
                                            'timezone': 'America/New_York',
                                            'digest_frequency': 'daily',
                                            'zip_code': zip_code}):
            session['user_id'] = uid
            return settings_digest()

    _post('')
    row = temp_db.get_user(uid)
    assert (row['zip_code'], row['zip_code_source']) == ('06830', 'admin')
    _post('06830')
    row = temp_db.get_user(uid)
    assert (row['zip_code'], row['zip_code_source']) == ('06830', 'admin')
    _post('06831')
    row = temp_db.get_user(uid)
    assert (row['zip_code'], row['zip_code_source']) == ('06831', 'typed')
