"""One weather line on the briefing (2026-09-20).

Founder: "adding local weather for the day/evening on people's digests so
they know what to dress kids in", then "yes to ZIP, numbers then clothes,
start with me". Flag WEATHER_LINE_ENABLED, default OFF, available to every
account with a safely placed location when enabled.

The two things these tests exist to hold:

  1. OFF, and for a family with no ZIP, the letter is byte-identical.
  2. Every word of the line comes from the forecast numbers. Nothing here
     asks a model anything, so a wrong verdict is a table row and a test,
     not a prompt.

No test in this file touches the network: every forecast is a frozen
payload handed in through the `http_get` seam.
"""
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import weather_line as wl
from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
FRIENDLY = 'beckykatzdavis@gmail.com'
STRANGER = 'someone.else@example.com'
ZIP = '10024'
THURSDAY = date(2026, 9, 10)
SATURDAY = date(2026, 9, 12)


# ---- helpers ------------------------------------------------------------

def _hour(day, hour, temp, precip=0, wind='5 mph', short='Sunny'):
    """One NWS hourly period, in the shape api.weather.gov really returns."""
    return {
        'startTime': f'{day.isoformat()}T{hour:02d}:00:00-04:00',
        'temperature': temp, 'temperatureUnit': 'F',
        'probabilityOfPrecipitation': {'unitCode': 'wmoUnit:percent',
                                       'value': precip},
        'windSpeed': wind, 'shortForecast': short,
    }


def _day(day, temps, precip=None, wind='5 mph', short='Sunny'):
    """A whole day of periods. `temps` maps hour -> temperature."""
    precip = precip or {}
    return [_hour(day, hour, temp, precip.get(hour, 0), wind, short)
            for hour, temp in sorted(temps.items())]


def _mild_day(day=THURSDAY):
    temps = {h: 52 for h in range(6, 9)}
    temps.update({h: 58 for h in range(9, 15)})
    temps.update({h: 61 for h in range(15, 19)})
    return _day(day, temps)


def _fake_http(periods, point=True):
    """Stands in for the three real GETs: geocode, point, hourly."""
    def _get(url):
        if 'geocoder' in url:
            return {'result': {'addressMatches': [
                {'coordinates': {'x': -73.9754, 'y': 40.7870}}]}}
        if '/points/' in url:
            return ({'properties': {'forecastHourly':
                                    'https://api.weather.gov/h'}}
                    if point else None)
        return {'properties': {'periods': periods}}
    return _get


def _fresh_caches(tmpdir):
    """Point the ZIP cache at a scratch dir and empty the memos."""
    os.environ['DATABASE_PATH'] = os.path.join(str(tmpdir), 'x.db')
    wl._ZIP_MEMO.clear()
    wl._FORECAST_MEMO.clear()


# ---- the flag -----------------------------------------------------------

def test_flag_is_off_by_default(monkeypatch):
    monkeypatch.delenv(wl.FLAG, raising=False)
    assert wl.enabled() is False
    assert wl.enabled_for(FOUNDER) is False


def test_flag_on_admits_every_account(monkeypatch):
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    for account in (FOUNDER, FRIENDLY, 'jpkafenbaum@gmail.com', STRANGER):
        assert wl.enabled_for(account) is True, account
    assert wl.enabled_for('') is False
    assert len(wl.WEATHER_PILOT_ACCOUNTS) == 3


def test_accounts_env_can_only_narrow(monkeypatch):
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.setenv(wl.ACCOUNTS_ENV, f' {STRANGER.upper()} ')
    assert wl.enabled_for(STRANGER) is True
    assert wl.enabled_for(FOUNDER) is False
    monkeypatch.setenv(wl.ACCOUNTS_ENV, FOUNDER)
    assert wl.enabled_for(FOUNDER) is True
    assert wl.enabled_for(STRANGER) is False


# ---- the ZIP ------------------------------------------------------------

def test_zip_is_five_us_digits_or_nothing():
    assert wl.normalize_zip(' 10024 ') == '10024'
    assert wl.normalize_zip('10024-1234') == '10024'
    for junk in ('', None, '1002', '100245', 'SW1A 1AA', 'abcde', '  '):
        assert wl.normalize_zip(junk) is None


def test_no_zip_is_no_line_and_no_fetch():
    calls = []

    def _get(url):
        calls.append(url)
        return None

    assert wl.line_for(None, THURSDAY, http_get=_get) == ''
    assert wl.line_for('not a zip', THURSDAY, http_get=_get) == ''
    assert calls == []


def test_a_zip_is_geocoded_once_and_then_remembered(tmpdir):
    _fresh_caches(tmpdir)
    calls = []
    inner = _fake_http(_mild_day())

    def _get(url):
        calls.append(url)
        return inner(url)

    first = wl.point_for_zip(ZIP, http_get=_get)
    assert first and first['hourly_url'] == 'https://api.weather.gov/h'
    geocodes = len([u for u in calls if 'geocoder' in u])
    wl._ZIP_MEMO.clear()                    # a restart, disk cache survives
    again = wl.point_for_zip(ZIP, http_get=_get)
    assert again == first
    assert len([u for u in calls if 'geocoder' in u]) == geocodes


def test_an_unresolvable_zip_is_not_written_to_disk(tmpdir):
    _fresh_caches(tmpdir)
    assert wl.point_for_zip('99999', http_get=lambda url: None) is None
    assert '99999' not in wl._load_disk_cache()


def test_the_point_cache_is_one_app_state_row_and_no_file(tmpdir):
    import app_state
    _fresh_caches(tmpdir)
    assert wl.point_for_zip(ZIP, http_get=_fake_http(_mild_day()))
    assert ZIP in app_state.get_json(wl.ZIP_POINTS_KEY)
    assert not os.path.exists(wl._legacy_disk_cache_path())


def test_a_legacy_point_cache_file_is_carried_across_once_then_ignored(tmpdir):
    import json
    import app_state
    _fresh_caches(tmpdir)
    point = {'lat': 40.0, 'lon': -73.0, 'hourly_url': 'https://old/h'}
    with open(wl._legacy_disk_cache_path(), 'w') as fh:
        json.dump({ZIP: point}, fh)

    def _no_network(url):
        raise AssertionError('a carried-across point must not be re-fetched')
    assert wl.point_for_zip(ZIP, http_get=_no_network)['hourly_url'] == 'https://old/h'
    assert app_state.get_json(wl.ZIP_POINTS_KEY) == {ZIP: point}
    with open(wl._legacy_disk_cache_path(), 'w') as fh:
        json.dump({ZIP: dict(point, hourly_url='https://changed/h')}, fh)
    wl._ZIP_MEMO.clear()
    assert wl.point_for_zip(ZIP, http_get=_no_network)['hourly_url'] == 'https://old/h'


def test_the_point_cache_survives_a_database_error(tmpdir, monkeypatch, capsys):
    import app_state
    _fresh_caches(tmpdir)

    def boom(*a, **k):
        raise RuntimeError('database is locked')
    monkeypatch.setattr(app_state, 'set_json', boom)
    point = wl.point_for_zip(ZIP, http_get=_fake_http(_mild_day()))
    assert point and point['hourly_url'] == 'https://api.weather.gov/h'
    assert 'point cache not saved' in capsys.readouterr().out
    monkeypatch.setattr(app_state, 'get_json', boom)
    assert wl._load_disk_cache() == {}          # unreadable = empty cache
    wl._ZIP_MEMO.clear()
    assert wl.place_for_zip(ZIP, allow_network=False) is None   # no HTTP, no crash


def test_forecast_is_fetched_once_an_hour_per_zip(tmpdir):
    _fresh_caches(tmpdir)
    calls = []
    inner = _fake_http(_mild_day())

    def _get(url):
        calls.append(url)
        return inner(url)

    wl.hourly_periods(ZIP, http_get=_get, now=1000.0)
    hourly = len([u for u in calls if u.endswith('/h')])
    wl.hourly_periods(ZIP, http_get=_get, now=1000.0 + 60)
    assert len([u for u in calls if u.endswith('/h')]) == hourly
    wl.hourly_periods(ZIP, http_get=_get,
                      now=1000.0 + wl.FORECAST_TTL_SECONDS + 1)
    assert len([u for u in calls if u.endswith('/h')]) == hourly + 1


# ---- reading the forecast ----------------------------------------------

def test_dropoff_and_pickup_come_from_the_hours_that_matter():
    forecast = wl.read_forecast(_mild_day(), THURSDAY)
    assert forecast['dropoff_temp'] == 52      # 8am
    assert forecast['pickup_temp'] == 61       # the high of 3pm to 6pm
    assert forecast['precip_pct'] == 0


def test_weekend_reads_later_hours():
    temps = {h: 40 for h in range(6, 9)}
    temps[9] = 47
    temps.update({h: 55 for h in range(10, 19)})
    forecast = wl.read_forecast(_day(SATURDAY, temps), SATURDAY, weekend=True)
    assert forecast['dropoff_temp'] == 47      # 9am, not 8am


def test_a_day_the_feed_does_not_cover_is_no_forecast():
    assert wl.read_forecast(_mild_day(), date(2026, 12, 25)) is None
    assert wl.read_forecast([], THURSDAY) is None
    assert wl.read_forecast(_mild_day(), None) is None


def test_celsius_is_refused_rather_than_shown_as_fahrenheit():
    periods = _mild_day()
    for period in periods:
        period['temperatureUnit'] = 'C'
    assert wl.read_forecast(periods, THURSDAY) is None


def test_rain_names_the_hour_it_starts():
    temps = {h: 60 for h in range(6, 19)}
    precip = {h: (70 if h >= 12 else 10) for h in range(6, 19)}
    forecast = wl.read_forecast(
        _day(THURSDAY, temps, precip, short='Rain Likely'), THURSDAY)
    assert forecast['precip_pct'] == 70
    assert forecast['precip_from'] == 'noon'
    assert forecast['wet'] is True and forecast['snow'] is False
    assert wl.conditions_phrase(forecast) == 'rain likely from noon'


def test_a_light_chance_of_rain_is_a_dry_day():
    temps = {h: 60 for h in range(6, 19)}
    precip = {h: 30 for h in range(6, 19)}
    forecast = wl.read_forecast(_day(THURSDAY, temps, precip), THURSDAY)
    assert wl.conditions_phrase(forecast) == 'dry'
    assert 'rain jacket' not in wl.dressing_advice(forecast)


# ---- what to wear -------------------------------------------------------

def test_every_temperature_band_has_its_own_clothes():
    bands = {20: 'Winter coat, hat and gloves', 38: 'Warm jacket and a hat',
             50: 'Jacket', 60: 'Light jacket or a hoodie',
             70: 'Long sleeves are enough', 80: 'Short sleeves'}
    for temp, expected in bands.items():
        advice = wl.dressing_advice({'dropoff_temp': temp,
                                     'pickup_temp': temp + 2})
        assert advice == expected + '.', (temp, advice)


def test_a_big_warm_up_is_a_layers_day():
    advice = wl.dressing_advice({'dropoff_temp': 48, 'pickup_temp': 72})
    assert advice == 'Layers: jacket they can shed by pickup.'


def test_a_cool_down_is_not_a_layers_day():
    # Losing 20 degrees by pickup does not mean she should dress them for
    # the morning and let them shed it; the morning is already the warm end.
    advice = wl.dressing_advice({'dropoff_temp': 72, 'pickup_temp': 52})
    assert advice == 'Long sleeves are enough.'


def test_rain_adds_a_coat_and_snow_adds_boots():
    wet = wl.dressing_advice({'dropoff_temp': 50, 'pickup_temp': 55,
                              'precip_pct': 80, 'wet': True})
    assert wet == 'Jacket, plus a rain jacket and closed shoes.'
    snowy = wl.dressing_advice({'dropoff_temp': 28, 'pickup_temp': 30,
                                'precip_pct': 80, 'snow': True})
    assert snowy == 'Winter coat, hat and gloves, plus snow boots.'


def test_wind_turns_a_light_jacket_into_a_windbreaker():
    assert wl.dressing_advice({'dropoff_temp': 58, 'pickup_temp': 60,
                               'wind_mph': 25}) == 'Windbreaker.'
    # A hot day is not made cold by wind.
    assert wl.dressing_advice({'dropoff_temp': 82, 'pickup_temp': 84,
                               'wind_mph': 25}) == 'Short sleeves.'


# ---- the sentence -------------------------------------------------------

def test_the_line_is_numbers_then_clothes():
    forecast = wl.read_forecast(_mild_day(), THURSDAY)
    assert wl.weather_sentence(forecast) == (
        'Today: 52° at drop-off, 61° by pickup, dry. Jacket.')


def test_an_evening_letter_says_tomorrow():
    forecast = wl.read_forecast(_mild_day(), THURSDAY)
    assert wl.weather_sentence(forecast, evening=True).startswith('Tomorrow: ')


def test_a_weekend_line_has_no_drop_off():
    forecast = wl.read_forecast(_mild_day(SATURDAY), SATURDAY, weekend=True)
    line = wl.weather_sentence(forecast, weekend=True)
    assert 'this morning' in line and 'this afternoon' in line
    assert 'drop-off' not in line and 'pickup' not in line


def test_the_line_never_shouts():
    temps = {h: 20 for h in range(6, 19)}
    precip = {h: 90 for h in range(6, 19)}
    forecast = wl.read_forecast(
        _day(THURSDAY, temps, precip, short='Snow'), THURSDAY)
    line = wl.weather_sentence(forecast)
    assert '!' not in line
    assert not any(ord(ch) > 0x2100 for ch in line)      # no emoji
    assert len(line) < 140


def test_an_evening_letter_forecasts_tomorrow_not_today(tmpdir):
    _fresh_caches(tmpdir)
    friday = date(2026, 9, 11)
    periods = _mild_day(THURSDAY) + _day(friday, {h: 80 for h in range(6, 19)})
    line = wl.line_for(ZIP, THURSDAY, evening=True,
                       http_get=_fake_http(periods))
    assert line == 'Tomorrow: 80° at drop-off, dry. Short sleeves.'


def test_every_failure_is_the_same_quiet_empty_string(tmpdir):
    _fresh_caches(tmpdir)

    def _boom(url):
        raise RuntimeError('the internet is down')

    assert wl.line_for(ZIP, THURSDAY, http_get=_boom) == ''
    _fresh_caches(tmpdir)
    assert wl.line_for(ZIP, THURSDAY, http_get=lambda url: None) == ''
    _fresh_caches(tmpdir)
    assert wl.line_for(ZIP, 'not a date', http_get=_fake_http([])) == ''


# ---- rendering ----------------------------------------------------------

def test_no_sentence_renders_nothing_at_all():
    assert wl.render_html('') == '' and wl.render_html(None) == ''
    assert wl.render_text('') == [] and wl.render_text(None) == []


def test_html_and_text_carry_the_same_sentence():
    line = 'Today: 52° at drop-off, 61° by pickup, dry. Jacket.'
    html = wl.render_html(line)
    assert wl.WEATHER_MARKER in html
    assert 'Jacket.' in html and '52' in html
    assert wl.render_text(line)[0] == line


# ---- the letter ---------------------------------------------------------

class _FakeDB:
    def __init__(self, user):
        self._user = user

    def get_user(self, user_id):
        return dict(self._user)

    def get_user_children(self, user_id):
        return []


def _sender(email=FOUNDER, zip_code=ZIP, tz='America/New_York'):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=_FakeDB({'id': 'u1', 'email': email,
                                            'zip_code': zip_code,
                                            'timezone': tz,
                                            'digest_time': '07:00'}),
                          user_id='u1')
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = email
    return sender


def test_the_letter_asks_for_no_line_when_the_flag_is_off(monkeypatch):
    monkeypatch.delenv(wl.FLAG, raising=False)
    sender = _sender()
    assert sender._one_brain_weather_sentence() == ''
    assert sender._one_brain_weather_html() == ''
    assert sender._one_brain_weather_text() == []


def test_the_letter_asks_for_no_line_for_a_family_with_no_zip(monkeypatch):
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    assert _sender(zip_code=None)._one_brain_weather_sentence() == ''
    assert _sender(zip_code='')._one_brain_weather_sentence() == ''


def test_any_family_with_a_typed_zip_can_get_the_weather_line(monkeypatch):
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    calls = []
    monkeypatch.setattr(wl, 'line_for',
                        lambda zip_code, day, **kwargs:
                        calls.append(zip_code) or 'Today: 52°. Jacket.')
    import school_location
    monkeypatch.setattr(school_location, 'resolve_zip',
                        lambda user, children: (user['zip_code'], 'typed'))
    assert _sender(email=STRANGER)._one_brain_weather_sentence() == (
        'Today: 52°. Jacket.')
    assert calls == [ZIP]


def test_the_two_surfaces_share_one_fetch(monkeypatch):
    sender = _sender()
    sender._one_brain_weather_cache = 'Today: 52° at drop-off. Jacket.'
    html, text = sender._one_brain_weather_html(), sender._one_brain_weather_text()
    assert 'Jacket.' in html and text[0].endswith('Jacket.')


def test_a_parked_letter_is_about_the_day_it_mails():
    sender = _sender()
    # Built 11pm Monday, parked for 6:01am Tuesday: the letter is about
    # Tuesday, so the forecast must be too.
    sender._freeze_park = {'release_at': '2026-09-15T10:01:00+00:00'}
    assert sender._one_brain_letter_day() == date(2026, 9, 15)


def test_an_unreadable_park_falls_back_to_the_build_day():
    sender = _sender()
    sender._freeze_park = {'release_at': 'not a timestamp'}
    assert sender._one_brain_letter_day() == sender._v2_now_local().date()


def test_evening_target_is_the_next_day():
    assert wl.target_day(THURSDAY) == THURSDAY
    assert wl.target_day(THURSDAY, evening=True) == date(2026, 9, 11)
    assert wl.target_day(datetime(2026, 9, 10, 19, 0)) == THURSDAY
    assert wl.target_day('nonsense') is None


# ---- OFF is byte-identical ---------------------------------------------

_SEQ = [0]


def _real_letter(tmp_path, email=FOUNDER, zip_code=ZIP):
    from database import Database
    _SEQ[0] += 1
    db = Database(db_path=str(tmp_path / f'weather{_SEQ[0]}.db'))
    user_id = db.create_user(email, f'google-weather-{_SEQ[0]}', 'A')
    if zip_code:
        db.update_user(user_id, zip_code=zip_code)
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat(
        '2026-09-10T07:00:00-04:00')
    sender._cached_user_email = email
    parsed = {'_one_brain_two_layer': True,
              'events': [{'event_id': 'e1', 'title': 'Soccer practice',
                          'date': '2026-09-10', 'child': 'Jack'}],
              'action_items': []}
    return sender, parsed


def test_off_renders_the_same_bytes_as_before_the_feature(tmp_path, monkeypatch):
    monkeypatch.delenv(wl.FLAG, raising=False)
    sender, parsed = _real_letter(tmp_path)
    html_off = sender._generate_html_v2_one_brain(dict(parsed), 1)
    text_off = sender._generate_text_one_brain(dict(parsed))
    assert wl.WEATHER_MARKER not in html_off
    assert 'drop-off' not in text_off

    # Now prove the ONLY contribution is those two calls: stub them out
    # entirely and the SAME sender must render the same bytes (a second
    # user would differ only in its signed dismiss links, which would
    # hide a real difference rather than show one).
    monkeypatch.setattr(DigestSender, '_one_brain_weather_html',
                        lambda self: '')
    monkeypatch.setattr(DigestSender, '_one_brain_weather_text',
                        lambda self: [])
    assert sender._generate_html_v2_one_brain(dict(parsed), 1) == html_off
    assert sender._generate_text_one_brain(dict(parsed)) == text_off


def test_the_line_lands_above_the_rows_on_both_surfaces(tmp_path, monkeypatch):
    sentence = 'Today: 52° at drop-off, 61° by pickup, dry. Jacket.'
    monkeypatch.setattr(DigestSender, '_one_brain_weather_sentence',
                        lambda self: sentence)
    sender, parsed = _real_letter(tmp_path)
    html = sender._generate_html_v2_one_brain(dict(parsed), 1)
    text = sender._generate_text_one_brain(dict(parsed))
    # Under the headline, above the first section of rows. ('Soccer
    # practice' also rides the hidden preheader at the very top of the
    # document, so the row itself is the LAST occurrence, not the first.)
    assert wl.WEATHER_MARKER in html
    assert html.index('Your daily briefing.') < html.index(wl.WEATHER_MARKER)
    assert html.index(wl.WEATHER_MARKER) < html.rindex('Soccer practice')
    assert sentence in text
    assert text.index(sentence) < text.index('Soccer practice')


def test_a_letter_with_no_zip_on_file_carries_no_line(tmp_path, monkeypatch):
    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    sender, parsed = _real_letter(tmp_path, zip_code=None)
    assert wl.WEATHER_MARKER not in sender._generate_html_v2_one_brain(
        dict(parsed), 1)
