# Scope: local weather on the briefing (what to dress the kids in)

Founder ask, 2026-09-20: "scope adding local weather for the day/evening on
people's digests so they know what to dress kids in."

Notion project page: see the DailyNest page, "Project pages and reference
material". One Roadmap row represents this whole project.

## What the parent sees

One short line directly under the "Your daily briefing." headline, above
the day highlights. Code writes it; the writer model never sees it.

Morning letter (slot before 15:00 local) covers TODAY:

    Today: 58° at drop-off, 74° by pickup, dry. Light jacket over short sleeves.
    Today: 61° and rain likely from noon. Rain jacket and closed shoes.

Evening letter (slot at or after 15:00 local, `evening_letter.is_evening_hour`)
covers TOMORROW:

    Tomorrow: 44° at drop-off, 59° by pickup. Warm jacket and a hat for the walk in.

Weekend / no-school day: the drop-off and pickup words become "this morning"
and "this afternoon". Sunday "week ahead" letter: same line, today only.

Voice: calm, capable friend. No exclamation marks, no emoji, no "cozy",
no "brr". One sentence of numbers, one sentence of clothes. Under 140 chars.

## Where the numbers come from

- Location: a new `users.zip_code` (5-digit US ZIP). Typed by the parent
  on Digest Settings (next to Timezone) and on the merged signup last step
  under "Change" (optional). Founder pilot: set by an admin route.
  **No ZIP → no line.** Never guess a city from the timezone
  (America/New_York covers Boston to Miami; a wrong city is worse than
  nothing).
- Forecast: National Weather Service API (api.weather.gov). Free, no key,
  US only, needs a User-Agent header. Two calls: `/points/{lat},{lon}`
  (cacheable per ZIP for weeks) then the hourly forecast URL it returns.
  Hourly rows carry temperature, precipitation chance, wind, short text.
  Fallback if NWS is unreliable in practice: OpenWeatherMap (key required,
  free tier roughly 1,000 calls/day; verify current terms). Open-Meteo's
  free tier is non-commercial only; verify before using it.
- ZIP → lat/lon: an offline table (the `pgeocode` package, GeoNames data)
  so no third-party geocoding call per letter. Verify the package before
  build; a 42k-row CSV checked into `static/` is the fallback.
- Volume: ~64 families, 1 to 2 letters a day each. Trivial. One fetch per
  ZIP per hour, in-process cache, so a paired household is one call.

## Windows that matter for dressing a kid

- Drop-off: 07:00 to 09:00 local (temperature at 08:00).
- Pickup / after-school: 15:00 to 18:00 local (temperature at 16:00, high
  of the window).
- Precipitation: max hourly chance across 07:00 to 18:00; "rain likely
  from noon" names the first hour at or above 40%.
- All times in the family's own `users.timezone`.

## Dressing rules (deterministic, in code, no model call)

Driven by drop-off temp, pickup temp, precip chance, wind, snow flag.

| Drop-off temp | Wear |
|---|---|
| < 32 | Winter coat, hat, gloves |
| 32 to 44 | Warm jacket and a hat |
| 45 to 54 | Jacket |
| 55 to 64 | Light jacket or hoodie |
| 65 to 74 | Long sleeves are enough |
| 75+ | Short sleeves; sunscreen if clear |

Modifiers: swing of 15° or more between drop-off and pickup → "Layers:" +
the drop-off item + "they can shed by pickup". Precip ≥ 40% → "Rain jacket
and closed shoes" (snow flag → "Snow boots"). Wind ≥ 20 mph → "windbreaker"
replaces light jacket. Rules live in one table so a wrong verdict is a
one-line fix and every band has a test.

## Where it plugs in

- `digest_sender._generate_html_v2_one_brain`: after the three-dot rule,
  before `_one_brain_day_highlights_html`. Same spot in the text twin
  (`_one_brain_day_highlights_text` caller).
- New module `weather_line.py`: `forecast_for_zip`, `dressing_advice`,
  `weather_sentence`, `weather_line_enabled_for`. Fetch happens at build
  time, so a parked letter (first-letter freeze, overnight hold) carries
  the forecast from when it was built, up to ~8 hours old. Acceptable for
  V1; refreshing at release is V2.
- Flag `WEATHER_LINE_ENABLED` (default OFF), founder frozenset,
  `WEATHER_LINE_ACCOUNTS` may only narrow (same idiom as `week_view`).
  Registered in `_KNOWN_FLAGS`. OFF = byte-identical (pinned).
  SUNSET: two clean founder weeks, widen to fleet, then delete the flag.
- Fail-open everywhere: fetch timeout 5s, any error → no line, one log
  line `[weather] skipped user=… reason=…`. Never holds a send.
- Schema: `users.zip_code TEXT` inline in `database._init_db` plus Alembic
  0055 for the Postgres twin. Add ZIP to the privacy page's list of what
  we store.
- Admin: `/admin/weather-preview?key=…&user=EMAIL` (renders the line from
  a live fetch, sends nothing) and `/admin/weather/set-zip?key=…&user=…&zip=…`.

## Not in V1

- Weather in the subject line or preheader.
- Tying weather to a specific row ("soccer at 4, rain likely").
- Per-kid location (a kid at school in another town).
- Handing the forecast to the writer model (keeps AI cost flat and stops
  invented advice).
- Refreshing a parked letter's forecast at release.
- Families outside the US.

## Effort

About one build day: module + tests (frozen forecasts, every band, every
modifier, evening vs morning, no-ZIP, timeout), schema, two form fields,
renderer hook, admin routes, flag row. Then grade off delivered Resend
HTML on the founder's account for two weeks.

## Decisions Alix owns

1. Ask parents for a ZIP (one optional field)? Recommended yes.
2. Line style: numbers-then-clothes (above) vs clothes only.
3. Pilot on her account first with her ZIP set by admin. Recommended yes.
