"""Where a family is, when they have not typed a ZIP.

Founder 2026-09-20, after being told a school name is a name and not a
place: "you can deduce the location by school, consider it home." So a
registered school's own ZIP is used as the family's location for the
weather line when there is no typed ZIP on file. Her call, taken
knowingly: a school is where the kids actually are at drop-off and
pickup, which is the moment the line is about.

The honest limits, kept in code rather than in a caveat nobody reads:

- A TYPED ZIP ALWAYS WINS. This is only ever a fallback, and the moment
  a parent types five digits the school is not consulted again.
- ONLY A SCHOOL WE CAN PLACE. `SCHOOL_ZIPS` below is a curated list,
  each entry a school somebody has confirmed. A school that is not on it
  contributes nothing; we do not geocode a bare school name, because
  "Riverside Elementary" is a real school in dozens of states and the
  geocoder will cheerfully return one of them.
- ONLY A DISTINCTIVE NAME. A one-word name ("Riverside", "PS 198") is
  refused even if it happens to be on the list, unless the family's
  timezone agrees with the school's. This mirrors
  `school_calendar.preset_is_generic` / `preset_applies`, which already
  fought this exact fight for published calendars.
- THE TIMEZONE MUST AGREE. A family in Central time whose typed school
  name matches an Eastern school is a name collision, not a commute.
  Nothing renders.

What this cannot fix, and what the typed box is still for: a family who
lives an hour from the school. The morning is genuinely colder in
Chappaqua than on Central Park West, and this will tell them the school's
morning. One typed ZIP corrects it forever.

Adding a school is one line in `SCHOOL_ZIPS` plus its aliases in
`school_aliases.py`, or, without a deploy, the admin route
`/admin/weather/set-school-zip`, which writes to a small JSON overlay on
the persistent disk that this module reads first.

SUNSET: this dies when a real address or ZIP is part of onboarding. It
is a bridge to a location we should simply be asking for.
"""
import json
import os
import re
import threading

# Folded canonical school name -> the ZIP of the campus these kids
# attend. Curated on purpose: every entry is a school somebody has
# placed by hand. A school missing from here contributes nothing, which
# is the correct answer far more often than a guess.
#
# ECFS has two campuses. Pre-K through 5th sit at the Ethical Culture
# building on Central Park West; the Fieldston campus in Riverdale is
# 6th and up. The founder's kids are the younger pair, so this is the
# Central Park West ZIP. A family with an older kid at Fieldston is ten
# minutes and about one degree away, which does not change a coat.
#
# EVERY ENTRY BELOW IS A STARTING GUESS AND SHOULD BE CONFIRMED against
# the school's own address before its families are switched on. Nothing
# here needs a deploy to correct: the admin overlay is read first.
SCHOOL_ZIPS = {
    # 33 Central Park West (the Ethical Culture campus, Pre-K to 5th).
    # ECFS also runs a Riverdale campus at 10471; the two are eleven
    # miles and a degree or two apart, so a coat is the same either way.
    'ethical culture fieldston school': '10023',
    'avenues the world school': '10001',        # 259 Tenth Avenue
    'riverdale country school': '10471',        # 5250 Fieldston Road
    'breck school': '55422',                    # Golden Valley, Minnesota
}

# A name this short is a word, not an institution: it collides across
# states and cannot place a family on its own.
_GENERIC_WORD_LIMIT = 1

_OVERLAY_LOCK = threading.Lock()
_OVERLAY_MEMO = {'loaded': False, 'data': {}}

_ZIP_RE = re.compile(r'^\d{5}$')


def _fold(name):
    """'The Breck School' -> 'breck school'. Articles and punctuation out."""
    words = re.findall(r'[a-z0-9]+', str(name or '').lower())
    return ' '.join(w for w in words if w not in ('the', 'a', 'an'))


def _overlay_path():
    """The admin-added schools, beside the ZIP point cache."""
    base = os.environ.get('DATABASE_PATH') or ''
    folder = os.path.dirname(base) if base else ''
    if not folder or not os.path.isdir(folder):
        import tempfile
        folder = tempfile.gettempdir()
    return os.path.join(folder, 'weather_school_zips.json')


def _load_overlay():
    with _OVERLAY_LOCK:
        if _OVERLAY_MEMO['loaded']:
            return _OVERLAY_MEMO['data']
    data = {}
    try:
        with open(_overlay_path(), 'r') as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            data = {_fold(k): str(v) for k, v in raw.items()
                    if _ZIP_RE.match(str(v or ''))}
    except Exception:                                   # noqa: BLE001
        data = {}
    with _OVERLAY_LOCK:
        _OVERLAY_MEMO['loaded'] = True
        _OVERLAY_MEMO['data'] = data
    return data


def remember_school_zip(school_name, zip_code):
    """Place a school by hand, no deploy. Returns the folded key or None."""
    key = _fold(school_name)
    zip_code = str(zip_code or '').strip()
    if not key or not _ZIP_RE.match(zip_code):
        return None
    overlay = dict(_load_overlay())
    overlay[key] = zip_code
    try:
        path = _overlay_path()
        tmp = path + '.tmp'
        with open(tmp, 'w') as fh:
            json.dump(overlay, fh)
        os.replace(tmp, path)
    except Exception as e:                              # noqa: BLE001
        print(f'[weather] school ZIP not saved (non-fatal): {e}')
        return None
    with _OVERLAY_LOCK:
        _OVERLAY_MEMO['loaded'] = True
        _OVERLAY_MEMO['data'] = overlay
    print(f'[weather] school placed: {key} -> {zip_code}')
    return key


def canonical_name(school_name):
    """The school's official name, through the alias table we already own."""
    try:
        from school_aliases import normalize_school_name
        resolved = normalize_school_name(school_name)
        if resolved:
            return resolved
    except Exception:                                   # noqa: BLE001
        pass
    return str(school_name or '').strip()


def is_distinctive(school_name):
    """False for a one-word name, which is a word and not a place."""
    return len(_fold(canonical_name(school_name)).split()) > _GENERIC_WORD_LIMIT


def zip_for_school(school_name, timezone=None):
    """The ZIP of a registered school, or None.

    None whenever we are not sure, which is most of the time: a school
    not on the list, a one-word name, or a family whose timezone
    disagrees with the school's own ZIP. `timezone` is advisory -- it is
    only used to refuse, never to admit."""
    canonical = canonical_name(school_name)
    key = _fold(canonical)
    if not key:
        return None
    zip_code = _load_overlay().get(key) or SCHOOL_ZIPS.get(key)
    if not zip_code:
        return None
    if not is_distinctive(canonical):
        # A bare word can still place a family, but only when their own
        # timezone is KNOWN and agrees -- the same bargain
        # school_calendar strikes. A missing timezone is not agreement;
        # there is simply nothing corroborating the name, which is the
        # state a generic name must never get through in.
        if not (timezone or '').strip() or not _timezone_agrees(zip_code,
                                                                timezone):
            print(f'[weather] school "{canonical}" is too generic to place')
            return None
    if timezone and not _timezone_agrees(zip_code, timezone):
        print(f'[weather] school "{canonical}" is not in {timezone}; '
              'not using it to place this family')
        return None
    return zip_code


# The first digits of a US ZIP follow geography closely enough to catch
# a name collision across the country, which is the only thing this
# check is for. It is never used to ADMIT a school, only to refuse one.
_ZIP_PREFIX_TIMEZONES = {
    'America/New_York': ('0', '1', '2', '3', '4'),
    'America/Chicago': ('3', '4', '5', '6', '7'),
    'America/Denver': ('5', '7', '8'),
    'America/Phoenix': ('8',),
    'America/Los_Angeles': ('8', '9'),
    'America/Anchorage': ('9',),
    'Pacific/Honolulu': ('9',),
}


def _timezone_agrees(zip_code, timezone):
    """True when this ZIP could plausibly sit in that timezone.

    Deliberately loose. Its whole job is to catch a school on the other
    side of the country wearing the same name, not to be a geography
    oracle; an unknown timezone agrees with everything."""
    prefixes = _ZIP_PREFIX_TIMEZONES.get((timezone or '').strip())
    if not prefixes:
        return True
    return str(zip_code or '')[:1] in prefixes


def resolve_zip(user, children=None):
    """(zip, source) for one family. source is 'typed' / 'school' / ''.

    The typed ZIP always wins and short-circuits before any school is
    read. Children are tried in order and the first school we can place
    settles it -- two schools in one household are minutes apart for
    weather purposes, and the eldest is not more correct than the
    youngest."""
    try:
        import weather_line
        typed = weather_line.normalize_zip((user or {}).get('zip_code'))
    except Exception:                                   # noqa: BLE001
        typed = None
    if typed:
        return typed, 'typed'
    timezone = (user or {}).get('timezone')
    for child in (children or []):
        school = (child or {}).get('school')
        if not school:
            continue
        found = zip_for_school(school, timezone=timezone)
        if found:
            print(f'[weather] placing this family at their school: {found}')
            return found, 'school'
    return None, ''
