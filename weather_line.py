"""One weather line on the briefing, so a parent knows what to dress the
kids in before she reads anything else.

Founder 2026-09-20: "adding local weather for the day/evening on people's
digests so they know what to dress kids in", then "yes to ZIP, numbers
then clothes, start with me".

What it renders, directly under the "Your daily briefing." headline:

    Today: 58° at drop-off, 74° by pickup, dry. Light jacket or a hoodie.
    Today: 61° at drop-off, 66° by pickup, rain likely from noon.
        Jacket, plus a rain jacket and closed shoes.
    Tomorrow: 44° at drop-off, 59° by pickup, dry. Warm jacket and a hat.

Numbers first, clothes second (her pick). A morning letter covers TODAY,
an evening letter covers TOMORROW -- the same day the rest of an evening
letter is about, so the line can never disagree with the rows under it.
On a Saturday or Sunday "drop-off" and "pickup" become "this morning" and
"this afternoon"; a parent has no drop-off on a Sunday.

THE MODEL NEVER SEES THE WEATHER. Every word of this line is written by
the table below from real forecast numbers, so it cannot invent a rain
shower, the AI bill does not move, and a wrong verdict is a one-line fix
with a test beside it.

Where the numbers come from:

- WHERE: `users.zip_code`, typed by the parent on Digest Settings. There
  is no guessing. `users.timezone` is all we had before this, and
  America/New_York covers Boston to Miami; a confident line about the
  wrong town is worse than no line at all. No ZIP, no line, no apology
  in the letter.
- FORECAST: the National Weather Service (api.weather.gov). Free, no
  account, US only, which is every family we have. Two calls: the ZIP's
  point gives an hourly-forecast URL (that mapping never changes for a
  point, so it is cached in the database forever), then the hourly forecast
  itself (cached in process for an hour, so a paired household and a
  fleet of families in one town are one call).
- ZIP -> lat/lon: the Census Bureau geocoder, then zippopotam.us as a
  fallback. Both free and keyless. A ZIP centroid never moves, so the
  answer is written to one JSON row in the `app_state` table
  (`cache:weather_zip_points`) and that ZIP is never geocoded again. The
  old `weather_zip_points.json` file is read once to carry it across.

Fail-open everywhere, and loudly in the log, never in the letter: a
timeout, a 500, an unparseable payload or a missing ZIP all mean the
line is simply absent. Nothing here may delay, hold or block a send.

Scope: flag `WEATHER_LINE_ENABLED` (default OFF) for every account with a
typed ZIP or safely placed school. `WEATHER_LINE_ACCOUNTS` may narrow the
accounts, never widen them. The original pilot cohort remains listed for
the admin pilot report, not as an eligibility gate.
OFF = byte-identical letter (pinned by test).

SUNSET: retire once ON two clean founder weeks graded off delivered
Resend HTML with no wrong-town and no wrong-day line, then widen to
every family with a ZIP on file; delete the flag when it is the default.
Keep the ZIP field forever.
"""
import html as _html
import json
import os
import re
import threading
import time
from datetime import date as _date, datetime, timedelta

FLAG = 'WEATHER_LINE_ENABLED'
ACCOUNTS_ENV = 'WEATHER_LINE_ACCOUNTS'

# Founder 2026-09-20, then 2026-09-21: "let's add to mine, jkafenbaym and
# beckykatzdavis starting tomorrow." Kept as the original cohort for the
# admin pilot report; this list no longer gates eligibility.
WEATHER_PILOT_ACCOUNTS = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
})

# Rendered marker so tests and graders can find the line without parsing
# the surrounding inline styles.
WEATHER_MARKER = '<!--dn-weather-->'

# Every outbound call. One gunicorn sync worker means a hung socket is
# site-wide downtime, so this is deliberately short.
HTTP_TIMEOUT = 5.0

# NWS asks every caller to identify itself in the User-Agent.
USER_AGENT = 'DailyNest (dailynest.io, hi@dailynest.io)'

# The hourly forecast is re-fetched at most this often per ZIP.
FORECAST_TTL_SECONDS = 3600

# The hours that decide what a kid wears.
DROPOFF_HOUR = 8            # weekday morning, at the school door
DROPOFF_HOUR_WEEKEND = 9
PICKUP_WINDOW = (15, 18)    # weekday afternoon
PICKUP_WINDOW_WEEKEND = (13, 16)
PRECIP_WINDOW = (7, 18)     # the whole time a kid is out of the house

# A precipitation chance at or above this is worth a raincoat.
PRECIP_THRESHOLD = 40
# A swing this big between drop-off and pickup is a layers day.
SWING_DEGREES = 15
# Wind at or above this turns a light jacket into a windbreaker.
WINDY_MPH = 20

_MEMO_LOCK = threading.Lock()
_FORECAST_MEMO = {}          # zip -> (fetched_at_epoch, [periods])
_ZIP_MEMO = {}               # zip -> {'lat','lon','hourly_url'} or None


# --------------------------------------------------------------------------
# Flag
# --------------------------------------------------------------------------

def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(email):
    return (email or '').strip().lower()


def enabled() -> bool:
    """Read at call time so a Render flip takes effect on the next send."""
    return _truthy(os.environ.get(FLAG))


def enabled_for(email) -> bool:
    """Flag ON for any account; the optional env list can only narrow."""
    if not enabled():
        return False
    addr = _norm_email(email)
    if not addr:
        return False
    raw = (os.environ.get(ACCOUNTS_ENV) or '').strip()
    if raw:
        wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
        return addr in wanted
    return True


# --------------------------------------------------------------------------
# ZIP
# --------------------------------------------------------------------------

_ZIP_RE = re.compile(r'^\d{5}$')


def normalize_zip(value):
    """'10024-1234' / ' 10024 ' -> '10024'. None for anything else.

    Five US digits or nothing. A typed ZIP is the only thing standing
    between a parent and weather for a town she does not live in, so a
    half-valid value is refused rather than guessed at."""
    raw = str(value or '').strip()
    if not raw:
        return None
    raw = raw.split('-', 1)[0].strip()
    return raw if _ZIP_RE.match(raw) else None


ZIP_POINTS_KEY = 'cache:weather_zip_points'


def _legacy_disk_cache_path():
    """Where the ZIP -> point map used to live between restarts: the
    persistent disk on Render, the system temp dir otherwise. Read once to
    carry an old file into the database; never written."""
    base = os.environ.get('DATABASE_PATH') or ''
    folder = os.path.dirname(base) if base else ''
    if not folder or not os.path.isdir(folder):
        import tempfile
        folder = tempfile.gettempdir()
    return os.path.join(folder, 'weather_zip_points.json')


def _load_disk_cache():
    """The ZIP -> point map (one `app_state` row). It is only a cache, so
    anything unreadable is an empty cache. An old file is carried across the
    first time the row is absent."""
    try:
        import app_state
        data = app_state.get_json(ZIP_POINTS_KEY, None)
        if data is None:
            app_state.migrate_legacy_json_file(ZIP_POINTS_KEY,
                                               _legacy_disk_cache_path())
            data = app_state.get_json(ZIP_POINTS_KEY, None)
        return data if isinstance(data, dict) else {}
    except Exception:                                   # noqa: BLE001
        return {}


def _save_disk_cache(cache):
    try:
        import app_state
        app_state.set_json(ZIP_POINTS_KEY, cache)
    except Exception as e:                              # noqa: BLE001
        print(f'[weather] point cache not saved (non-fatal): {e}')


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def _http_json(url, http_get=None, timeout=None):
    """GET a JSON document, or None. Never raises."""
    try:
        if http_get is not None:
            return http_get(url)
        import requests
        response = requests.get(
            url, timeout=(timeout if timeout is not None else HTTP_TIMEOUT),
            headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
        if response.status_code != 200:
            print(f'[weather] {url} -> HTTP {response.status_code}')
            return None
        return response.json()
    except Exception as e:                              # noqa: BLE001
        print(f'[weather] fetch failed for {url}: {e}')
        return None


def _capture_place_from_zippopotam(zip_code, place):
    """Fold a zippopotam.us place row into the ZIP's disk cache entry,
    so a caller that later asks `place_for_zip` for the same ZIP gets it
    for free instead of paying for a second GET. Never raises; a bad
    shape is simply not captured."""
    try:
        city = str(place['place name']).strip()
        state = str(place['state abbreviation']).strip()
        if city:
            _store_place(zip_code, city, state)
    except Exception:                                   # noqa: BLE001
        pass


def geocode_zip(zip_code, http_get=None):
    """{'lat','lon'} for a US ZIP, or None.

    Census Bureau first (an official US source with no key and no rate
    limit worth worrying about), zippopotam.us second. A ZIP centroid
    does not move, so a caller caches this forever."""
    zip_code = normalize_zip(zip_code)
    if not zip_code:
        return None

    payload = _http_json(
        'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress'
        f'?address={zip_code}&benchmark=Public_AR_Current&format=json',
        http_get=http_get)
    try:
        matches = (payload or {})['result']['addressMatches']
        coords = matches[0]['coordinates']
        lat, lon = float(coords['y']), float(coords['x'])
        if lat or lon:
            return {'lat': lat, 'lon': lon}
    except Exception:                                   # noqa: BLE001
        pass

    payload = _http_json(f'https://api.zippopotam.us/us/{zip_code}',
                         http_get=http_get)
    try:
        place = (payload or {})['places'][0]
        lat, lon = float(place['latitude']), float(place['longitude'])
    except Exception:                                   # noqa: BLE001
        return None
    # Census didn't answer, so we're already paying for this GET -- grab
    # the town name it carries too, for free, so `place_for_zip` never
    # has to ask zippopotam a second time for the same ZIP.
    _capture_place_from_zippopotam(zip_code, place)
    return {'lat': lat, 'lon': lon}


def hourly_forecast_url(lat, lon, http_get=None):
    """The NWS hourly-forecast URL for a point, or None.

    A point's forecast office and grid square never change, so this is
    cached alongside the coordinates rather than asked for every day."""
    payload = _http_json(
        f'https://api.weather.gov/points/{float(lat):.4f},{float(lon):.4f}',
        http_get=http_get)
    try:
        url = str((payload or {})['properties']['forecastHourly']).strip()
        return url or None
    except Exception:                                   # noqa: BLE001
        return None


def point_for_zip(zip_code, http_get=None):
    """{'lat','lon','hourly_url'} for a ZIP, or None. Cached forever.

    In-process memo first, then the database cache row,
    then the two network calls. A ZIP that cannot be resolved is memoed
    as a miss for this process only -- never cached, so a
    transient outage does not poison the cache for good.

    A cache entry that carries only 'city'/'state' (2026-09-27,
    WEATHER_CITY_DISPLAY: `place_for_zip` resolved the town before
    anyone asked for a forecast point) is NOT yet a resolved point -- it
    is missing 'hourly_url' -- so this still does the full two-call
    resolution and folds the known city/state back in rather than
    losing them."""
    zip_code = normalize_zip(zip_code)
    if not zip_code:
        return None

    with _MEMO_LOCK:
        if zip_code in _ZIP_MEMO:
            cached = _ZIP_MEMO[zip_code]
            if cached is None or (isinstance(cached, dict)
                                   and cached.get('hourly_url')):
                return cached
            # else: a city/state-only stub. Fall through and resolve
            # the point for real.

    disk = _load_disk_cache()
    entry = disk.get(zip_code)
    if isinstance(entry, dict) and entry.get('hourly_url'):
        with _MEMO_LOCK:
            _ZIP_MEMO[zip_code] = entry
        return entry
    known_place = entry if isinstance(entry, dict) else {}

    located = geocode_zip(zip_code, http_get=http_get)
    resolved = None
    if located:
        url = hourly_forecast_url(located['lat'], located['lon'],
                                  http_get=http_get)
        if url:
            resolved = {'lat': located['lat'], 'lon': located['lon'],
                        'hourly_url': url}
            if known_place.get('city'):
                resolved['city'] = known_place['city']
            if known_place.get('state'):
                resolved['state'] = known_place['state']

    with _MEMO_LOCK:
        _ZIP_MEMO[zip_code] = resolved
    if resolved:
        disk[zip_code] = resolved
        _save_disk_cache(disk)
        print(f'[weather] resolved ZIP {zip_code} -> {resolved["hourly_url"]}')
    else:
        print(f'[weather] could not resolve ZIP {zip_code}')
    return resolved


# The active town lookup deserves a shorter leash than the forecast --
# it may run from inside a page render (the dashboard's location line),
# and one gunicorn sync worker means a slow GET there is site-wide
# downtime for everyone else, not just this one request.
PLACE_HTTP_TIMEOUT = 3.0


def _store_place(zip_code, city, state):
    """Fold a resolved city/state into the ZIP's cache entry (memo and
    disk) without disturbing a real forecast point already sitting
    there, or losing city/state a forecast point resolution folds in
    later (see `point_for_zip`)."""
    with _MEMO_LOCK:
        existing = _ZIP_MEMO.get(zip_code)
        merged = dict(existing) if isinstance(existing, dict) else {}
        merged['city'], merged['state'] = city, state
        _ZIP_MEMO[zip_code] = merged
    disk = _load_disk_cache()
    disk_existing = disk.get(zip_code)
    disk_merged = dict(disk_existing) if isinstance(disk_existing, dict) else {}
    disk_merged['city'], disk_merged['state'] = city, state
    disk[zip_code] = disk_merged
    _save_disk_cache(disk)


def place_for_zip(zip_code, http_get=None, allow_network=True):
    """{'city','state'} for a ZIP, or None. Cache-first, network last.

    Reads the same disk cache `point_for_zip` fills and adds to, so a
    ZIP already resolved for the forecast never pays for this a second
    time. `allow_network=False` for a caller that must never make an
    outbound call from inside a page render (the dashboard's location
    line): a cache miss there is simply no answer, the same fail-open
    the rest of this module already lives by."""
    zip_code = normalize_zip(zip_code)
    if not zip_code:
        return None

    with _MEMO_LOCK:
        cached = _ZIP_MEMO.get(zip_code)
    if isinstance(cached, dict) and cached.get('city'):
        return {'city': cached['city'], 'state': cached.get('state') or ''}

    disk = _load_disk_cache()
    entry = disk.get(zip_code)
    if isinstance(entry, dict) and entry.get('city'):
        with _MEMO_LOCK:
            _ZIP_MEMO[zip_code] = entry
        return {'city': entry['city'], 'state': entry.get('state') or ''}

    if not allow_network:
        return None

    payload = _http_json(f'https://api.zippopotam.us/us/{zip_code}',
                         http_get=http_get, timeout=PLACE_HTTP_TIMEOUT)
    try:
        place = (payload or {})['places'][0]
        city = str(place['place name']).strip()
        state = str(place['state abbreviation']).strip()
    except Exception:                                   # noqa: BLE001
        return None
    if not city:
        return None
    _store_place(zip_code, city, state)
    return {'city': city, 'state': state}


def hourly_periods(zip_code, http_get=None, now=None):
    """The NWS hourly periods for a ZIP, or []. One fetch per ZIP per hour."""
    zip_code = normalize_zip(zip_code)
    if not zip_code:
        return []
    stamp = time.time() if now is None else now
    with _MEMO_LOCK:
        cached = _FORECAST_MEMO.get(zip_code)
    if cached and (stamp - cached[0]) < FORECAST_TTL_SECONDS:
        return cached[1]

    point = point_for_zip(zip_code, http_get=http_get)
    if not point:
        return []
    payload = _http_json(point['hourly_url'], http_get=http_get)
    try:
        periods = list((payload or {})['properties']['periods'])
    except Exception:                                   # noqa: BLE001
        periods = []
    if periods:
        with _MEMO_LOCK:
            _FORECAST_MEMO[zip_code] = (stamp, periods)
    return periods


# --------------------------------------------------------------------------
# Reading the forecast
# --------------------------------------------------------------------------

_WIND_RE = re.compile(r'(\d+)\s*mph', re.I)
_SNOW_RE = re.compile(r'\b(snow|sleet|flurr|wintry|ice|freezing rain)\b', re.I)
_RAIN_RE = re.compile(r'\b(rain|shower|storm|drizzle)\b', re.I)


def _period_local_hour(period, on_day):
    """(hour) when this period starts, if it starts on `on_day`, else None.

    NWS stamps every period with the local offset for that point, so the
    string already carries the family's own clock -- no timezone maths
    and no pytz dependency here."""
    try:
        raw = str(period.get('startTime') or '')
        stamp = datetime.fromisoformat(raw)
    except Exception:                                   # noqa: BLE001
        return None
    if stamp.date() != on_day:
        return None
    return stamp.hour


def _temp(period):
    try:
        if str(period.get('temperatureUnit') or 'F').upper() != 'F':
            return None
        return int(round(float(period.get('temperature'))))
    except Exception:                                   # noqa: BLE001
        return None


def _precip_pct(period):
    try:
        value = period.get('probabilityOfPrecipitation')
        if isinstance(value, dict):
            value = value.get('value')
        return int(round(float(value)))
    except Exception:                                   # noqa: BLE001
        return 0


def _wind_mph(period):
    match = _WIND_RE.search(str(period.get('windSpeed') or ''))
    return int(match.group(1)) if match else 0


def _hour_word(hour):
    """8 -> '8am', 12 -> 'noon', 15 -> '3pm'. For 'rain likely from noon'."""
    hour = int(hour)
    if hour == 12:
        return 'noon'
    if hour == 0:
        return 'midnight'
    suffix = 'am' if hour < 12 else 'pm'
    display = hour % 12 or 12
    return f'{display}{suffix}'


def read_forecast(periods, on_day, weekend=False):
    """Squeeze a day of hourly rows into the handful of facts that decide
    an outfit, or None when the day is not covered.

    Returns dict: dropoff_temp, pickup_temp, precip_pct, precip_from
    (an hour word or None), wind_mph, snow, wet."""
    if not periods or not on_day:
        return None
    dropoff_hour = DROPOFF_HOUR_WEEKEND if weekend else DROPOFF_HOUR
    pickup_window = PICKUP_WINDOW_WEEKEND if weekend else PICKUP_WINDOW

    by_hour = {}
    for period in periods:
        hour = _period_local_hour(period, on_day)
        if hour is not None and hour not in by_hour:
            by_hour[hour] = period
    if not by_hour:
        return None

    # Drop-off: the named hour, or the nearest covered hour within two,
    # so a feed that starts at 09:00 today still answers for a 7am letter.
    dropoff = None
    for offset in (0, 1, -1, 2, -2):
        dropoff = by_hour.get(dropoff_hour + offset)
        if dropoff is not None:
            break
    if dropoff is None:
        return None
    dropoff_temp = _temp(dropoff)
    if dropoff_temp is None:
        return None

    pickup_temps = [
        _temp(by_hour[h]) for h in range(pickup_window[0], pickup_window[1] + 1)
        if h in by_hour and _temp(by_hour[h]) is not None]
    pickup_temp = max(pickup_temps) if pickup_temps else None

    precip_pct, precip_from, wind, snow, wet = 0, None, 0, False, False
    for hour in range(PRECIP_WINDOW[0], PRECIP_WINDOW[1] + 1):
        period = by_hour.get(hour)
        if period is None:
            continue
        chance = _precip_pct(period)
        precip_pct = max(precip_pct, chance)
        wind = max(wind, _wind_mph(period))
        short = str(period.get('shortForecast') or '')
        if chance >= PRECIP_THRESHOLD:
            if precip_from is None:
                precip_from = _hour_word(hour)
            if _SNOW_RE.search(short):
                snow = True
            if _RAIN_RE.search(short):
                wet = True
    if precip_from is not None and not (snow or wet):
        wet = True

    return {'dropoff_temp': dropoff_temp, 'pickup_temp': pickup_temp,
            'precip_pct': precip_pct, 'precip_from': precip_from,
            'wind_mph': wind, 'snow': snow, 'wet': wet}


# --------------------------------------------------------------------------
# Turning numbers into clothes
# --------------------------------------------------------------------------

# (max drop-off temp inclusive, what to wear). One table so a verdict
# she disagrees with is a one-line change with a test beside it.
DRESS_BANDS = (
    (31, 'Winter coat, hat and gloves'),
    (44, 'Warm jacket and a hat'),
    (54, 'Jacket'),
    (64, 'Light jacket or a hoodie'),
    (74, 'Long sleeves are enough'),
    (999, 'Short sleeves'),
)


def dressing_advice(forecast):
    """The clothes half of the line. Always a sentence, never empty.

    Built from the drop-off temperature, then bent by the three things a
    parent regrets getting wrong: a big swing between morning and
    afternoon, rain, and wind."""
    if not forecast:
        return ''
    dropoff = forecast.get('dropoff_temp')
    if dropoff is None:
        return ''
    wear = next(label for ceiling, label in DRESS_BANDS if dropoff <= ceiling)

    if forecast.get('wind_mph', 0) >= WINDY_MPH and 32 <= dropoff <= 64:
        wear = 'Windbreaker' if dropoff > 44 else 'Warm jacket and a hat'

    pickup = forecast.get('pickup_temp')
    layered = (pickup is not None
               and abs(pickup - dropoff) >= SWING_DEGREES
               and pickup > dropoff)
    if layered:
        wear = f'Layers: {wear[0].lower()}{wear[1:]} they can shed by pickup'

    extras = []
    if forecast.get('snow'):
        extras.append('snow boots')
    elif forecast.get('precip_pct', 0) >= PRECIP_THRESHOLD:
        extras.append('a rain jacket and closed shoes')
    if extras:
        wear = f'{wear}, plus ' + ' and '.join(extras)
    return wear.rstrip('.') + '.'


def conditions_phrase(forecast):
    """'dry' / 'rain likely from noon' / 'snow likely from 8am'."""
    if not forecast:
        return ''
    if forecast.get('precip_pct', 0) < PRECIP_THRESHOLD:
        return 'dry'
    what = 'snow' if forecast.get('snow') else 'rain'
    when = forecast.get('precip_from')
    return f'{what} likely from {when}' if when else f'{what} likely'


def weather_sentence(forecast, evening=False, weekend=False):
    """The whole line: numbers, then clothes. '' when unwritable.

    'Today' in a morning letter, 'Tomorrow' in an evening one -- the
    same day the rest of an evening letter is about, so the line can
    never disagree with the rows under it."""
    if not forecast:
        return ''
    advice = dressing_advice(forecast)
    if not advice:
        return ''
    dropoff = forecast.get('dropoff_temp')
    pickup = forecast.get('pickup_temp')
    morning_word = 'this morning' if weekend else 'at drop-off'
    afternoon_word = 'this afternoon' if weekend else 'by pickup'

    numbers = f'{dropoff}° {morning_word}'
    if pickup is not None and pickup != dropoff:
        numbers += f', {pickup}° {afternoon_word}'
    conditions = conditions_phrase(forecast)
    if conditions:
        numbers += f', {conditions}'
    label = 'Tomorrow' if evening else 'Today'
    return f'{label}: {numbers}. {advice}'


# --------------------------------------------------------------------------
# The line for one letter
# --------------------------------------------------------------------------

def target_day(letter_day, evening=False):
    """The day this letter is about: today, or tomorrow in the evening."""
    try:
        day = letter_day.date() if isinstance(letter_day, datetime) else letter_day
        if not isinstance(day, _date):
            return None
    except Exception:                                   # noqa: BLE001
        return None
    return day + timedelta(days=1) if evening else day


def line_for(zip_code, letter_day, evening=False, http_get=None, now=None):
    """The finished sentence for one letter, or '' for any reason at all.

    Every failure -- no ZIP, an unresolvable ZIP, a timeout, a day the
    feed does not cover, a temperature in Celsius -- is the same quiet
    empty string. The letter goes out either way."""
    try:
        zip_code = normalize_zip(zip_code)
        if not zip_code:
            return ''
        day = target_day(letter_day, evening=evening)
        if day is None:
            return ''
        periods = hourly_periods(zip_code, http_get=http_get, now=now)
        if not periods:
            return ''
        weekend = day.weekday() >= 5
        forecast = read_forecast(periods, day, weekend=weekend)
        if not forecast:
            print(f'[weather] no hourly coverage for {zip_code} on {day}')
            return ''
        return weather_sentence(forecast, evening=evening, weekend=weekend)
    except Exception as e:                              # noqa: BLE001
        print(f'[weather] line skipped (non-fatal): {e}')
        return ''


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

_LINE_STYLE = (
    'font-family:Nunito,Arial,sans-serif;font-size:15px;line-height:1.55;'
    'color:#1A1A1F;margin:18px 0 0 0;padding:12px 14px;background:#FDF8F3;'
    'border-left:3px solid #4A7AE5;border-radius:0 10px 10px 0;')


def render_html(sentence):
    """One tinted line under the headline. '' when there is no sentence."""
    text = (sentence or '').strip()
    if not text:
        return ''
    # The day word ("Today" / "Tomorrow") is the only bold thing. A
    # sentence with no colon is rendered whole rather than gaining a
    # stray one.
    label, sep, rest = text.partition(':')
    body = (f'<strong style="font-weight:800;color:#4A7AE5;">'
            + _html.escape(label) + '</strong>'
            + _html.escape(sep + rest)) if sep else _html.escape(text)
    return WEATHER_MARKER + f'<div style="{_LINE_STYLE}">' + body + '</div>'


def render_text(sentence):
    """Plain-text twin. The same sentence, so the two parts cannot drift."""
    text = (sentence or '').strip()
    return [text, ''] if text else []
