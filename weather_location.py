"""What town the weather line is guessing, and why (2026-09-27).

A parent can see the numbers a morning weather line gives, but nothing
told her WHICH town those numbers were for, where that guess came from,
or how to change it. `WEATHER_CITY_DISPLAY` is the flag that decides
whether the sentences this module builds actually render anywhere;
building them costs nothing extra when it's off, and the flag itself is
checked at the two call sites (Digest Settings and the dashboard), not
here, so this module stays a pure "what would we say" answer.

Three places a ZIP can come from (`school_location.resolve_zip` /
`place_for_family`), three different sentences, because each one carries
a different amount of confidence:

  - 'typed'  -- the parent typed this ZIP herself. It's just a fact.
  - 'admin'  -- WE set this ZIP for her (see `users.zip_code_source`,
    and `/admin/weather/mark-guess` for turning an existing admin ZIP
    into this state retroactively). It's our best guess and she should
    be told it might be wrong.
  - 'school' -- no ZIP at all; we placed her at a registered school's
    town, the same "consider it home" call `school_location.py`
    documents at length. Also our guess, and it names which school.

A family with no ZIP and no placeable school gets no line and no
sentence -- `weather_location_label` returns None, and the two callers
each say their own thing about that (the settings page invites her to
add one; the dashboard simply shows nothing).

Never raises. Never makes an outbound call unless told it may
(`allow_network=True`, the default) -- the dashboard passes False so a
page render can never wait on a live geocode; a cache miss there is
simply no line, the same fail-open weather_line.py already lives by
everywhere else.
"""
import os

FLAG = 'WEATHER_CITY_DISPLAY'


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled():
    """Read at call time so a Render flip takes effect on the next
    request, the same idiom as weather_line.enabled()."""
    return _truthy(os.environ.get(FLAG))


# One template per source. `{place}` is always filled; `{school}` only
# matters for the 'school' template.
_SENTENCES = {
    'typed': 'Weather for {place} (your ZIP).',
    'admin': "Weather for {place}. That's our best guess, change it if "
             "it's wrong.",
    'school': 'Weather for {place}, near {school}. Change it if you '
              'live somewhere else.',
}


def _place_string(zip_code, allow_network):
    """'Greenwich, CT', or the fallback 'ZIP 06830' when no town is
    known and we're not allowed (or able) to ask for one."""
    import weather_line
    place = weather_line.place_for_zip(zip_code, allow_network=allow_network)
    if place and place.get('city'):
        state = (place.get('state') or '').strip()
        return f"{place['city']}, {state}" if state else place['city']
    return f'ZIP {zip_code}'


def weather_location_label(user, children=None, allow_network=True):
    """{'place','zip','source','school','line'} for one family, or None
    when there is no ZIP and no placeable school on file. Never raises.

    `place` is a town ("Greenwich, CT") when known, else "ZIP 06830".
    `school` is the school name that placed the family, only when
    `source == 'school'` -- '' otherwise. `line` is the ready-to-render
    sentence for the source, plain text (callers HTML-escape it same as
    any other user-visible string)."""
    try:
        import school_location
        place = school_location.place_for_family(user or {}, children or [])
        if not place or not place.get('zip'):
            return None
        source = place.get('source') or 'admin'
        place_str = _place_string(place['zip'], allow_network)
        template = _SENTENCES.get(source, _SENTENCES['admin'])
        school_name = place.get('school') or ''
        line = template.format(
            place=place_str, school=school_name or 'their school')
        return {
            'place': place_str,
            'zip': place['zip'],
            'source': source,
            'school': school_name,
            'line': line,
        }
    except Exception as e:                                # noqa: BLE001
        print(f'[weather] location label skipped (non-fatal): {e}')
        return None
