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
`/admin/weather/set-school-zip`, which writes to a small JSON overlay (one
`app_state` row, `state:school_zip_overlay`) that this module reads first.
The overlay used to be `weather_school_zips.json` on the Render disk; that
file is read once, only to carry an existing overlay across, and is never
written again.

SUNSET: this dies when a real address or ZIP is part of onboarding. It
is a bridge to a location we should simply be asking for.
"""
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

# City/state for the curated list above, so a family can be told "Weather
# for New York, NY" instead of a bare five digits (2026-09-27,
# WEATHER_CITY_DISPLAY). Keyed the same way as SCHOOL_ZIPS.
_SCHOOL_CITY_STATE = {
    'ethical culture fieldston school': ('New York', 'NY'),
    'avenues the world school': ('New York', 'NY'),
    'riverdale country school': ('Bronx', 'NY'),
    'breck school': ('Golden Valley', 'MN'),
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


OVERLAY_KEY = 'state:school_zip_overlay'


def _legacy_overlay_path():
    """Where the admin-added schools used to live, beside the ZIP point
    cache. Read once to carry an old file into the database; never written."""
    base = os.environ.get('DATABASE_PATH') or ''
    folder = os.path.dirname(base) if base else ''
    if not folder or not os.path.isdir(folder):
        import tempfile
        folder = tempfile.gettempdir()
    return os.path.join(folder, 'weather_school_zips.json')


def _read_overlay_strict():
    """The stored overlay, straight from the database, normalized. RAISES
    when the database cannot be read: a writer must never mistake an
    unreadable overlay for an empty one and save a single school over every
    other placement."""
    import app_state
    raw = app_state.get_json(OVERLAY_KEY, None)
    if raw is None:
        app_state.migrate_legacy_json_file(OVERLAY_KEY, _legacy_overlay_path())
        raw = app_state.get_json(OVERLAY_KEY, None)
    data = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            key = _fold(k)
            if not key:
                continue
            if isinstance(v, dict):
                zip_code = str(v.get('zip') or '').strip()
                if _ZIP_RE.match(zip_code):
                    data[key] = {
                        'zip': zip_code,
                        'city': str(v.get('city') or '').strip(),
                        'state': str(v.get('state') or '').strip(),
                        'source': (str(v.get('source') or '').strip()
                                   or 'admin'),
                        'school': str(v.get('school') or k).strip(),
                    }
            elif _ZIP_RE.match(str(v or '')):
                data[key] = str(v).strip()
    return data


def _fresh_overlay_for_write():
    """The overlay a writer builds on: read fresh (never the in-process
    memo, which another box may have made stale), or None when it cannot
    be read, in which case the writer saves nothing."""
    try:
        return dict(_read_overlay_strict())
    except Exception as e:                              # noqa: BLE001
        print(f'[weather] school ZIP overlay unreadable; not saving: {e}')
        return None


def _load_overlay():
    """Every school an admin or a search has placed, keyed by folded name.

    A value is either the LEGACY plain ZIP string this file always wrote,
    or (2026-09-27, WEATHER_CITY_DISPLAY) a dict {"zip", "city", "state",
    "source", "school"} that also carries a town name and who placed it.
    `_entry_zip` / `_entry_source` read either shape; only the writers
    below need to know the dict form exists."""
    with _OVERLAY_LOCK:
        if _OVERLAY_MEMO['loaded']:
            return _OVERLAY_MEMO['data']
    try:
        data = _read_overlay_strict()
    except Exception as e:                              # noqa: BLE001
        # A database that cannot be read is an empty overlay for THIS call
        # only: it is not remembered, so the next call asks again instead
        # of pinning an empty answer for the life of the process.
        print(f'[weather] school ZIP overlay unreadable (non-fatal): {e}')
        return {}
    with _OVERLAY_LOCK:
        _OVERLAY_MEMO['loaded'] = True
        _OVERLAY_MEMO['data'] = data
    return data


def _entry_zip(value):
    """The ZIP out of an overlay value, whichever shape it is stored in."""
    if isinstance(value, dict):
        zip_code = str(value.get('zip') or '').strip()
        return zip_code if _ZIP_RE.match(zip_code) else None
    zip_code = str(value or '').strip()
    return zip_code if _ZIP_RE.match(zip_code) else None


def _entry_source(value):
    """Who placed this overlay entry. A legacy plain string was only ever
    written by the admin route (`remember_school_zip`), so it counts as
    'admin' the same as the dict form -- there was no other writer before
    this shipped."""
    if isinstance(value, dict):
        return str(value.get('source') or 'admin').strip() or 'admin'
    return 'admin'


def _write_overlay(overlay):
    """Persist the overlay and refresh the memo. True on success."""
    try:
        import app_state
        app_state.set_json(OVERLAY_KEY, overlay)
    except Exception as e:                              # noqa: BLE001
        print(f'[weather] school ZIP not saved (non-fatal): {e}')
        return False
    with _OVERLAY_LOCK:
        _OVERLAY_MEMO['loaded'] = True
        _OVERLAY_MEMO['data'] = overlay
    return True


def remember_school_zip(school_name, zip_code):
    """Place a school by hand, no deploy. Returns the folded key or None.

    Always an ADMIN placement (this is the only route that calls it), so
    it always wins over anything a later search would offer for the same
    school -- see `remember_school_location`."""
    key = _fold(school_name)
    zip_code = str(zip_code or '').strip()
    if not key or not _ZIP_RE.match(zip_code):
        return None
    canonical = canonical_name(school_name)
    overlay = _fresh_overlay_for_write()
    if overlay is None:
        return None
    overlay[key] = {'zip': zip_code, 'city': '', 'state': '',
                     'source': 'admin', 'school': canonical}
    if not _write_overlay(overlay):
        return None
    print(f'[weather] school placed: {key} -> {zip_code}')
    return key


def remember_school_location(school_name, zip_code, city='', state='',
                              source='search'):
    """Place a school found by an automated lookup (2026-09-27), e.g. the
    nightly school-calendar web search this module's own docs describe as
    "built concurrently by someone else". Returns True on a save.

    Same refusals as `zip_for_school`'s admission bar (a bare one-word
    name is never trusted on its own), plus one more: an entry an ADMIN
    placed always wins -- a search never overwrites a human's placement,
    only a blank spot or an earlier search's own guess."""
    key = _fold(school_name)
    zip_code = str(zip_code or '').strip()
    if not key or not _ZIP_RE.match(zip_code):
        return False
    canonical = canonical_name(school_name)
    if not is_distinctive(canonical):
        print(f'[weather] school "{canonical}" is too generic to place '
              'from a search; refusing')
        return False
    overlay = _fresh_overlay_for_write()
    if overlay is None:
        return False
    existing = overlay.get(key)
    if existing is not None and _entry_source(existing) == 'admin':
        print(f'[weather] school "{canonical}" was placed by an admin; '
              'not overwriting it with a search result')
        return False
    overlay[key] = {
        'zip': zip_code,
        'city': str(city or '').strip(),
        'state': str(state or '').strip(),
        'source': (str(source or 'search').strip() or 'search'),
        'school': canonical,
    }
    if not _write_overlay(overlay):
        return False
    print(f'[weather] school placed by {source}: {key} -> {zip_code}')
    return True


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


def school_location_for(school_name, timezone=None):
    """{'zip','city','state','source','school'} for a registered school,
    or None. Same admission bar as `zip_for_school` (which is now a thin
    wrapper around this): a school not on the list, a one-word name with
    no agreeing timezone, or a family whose timezone disagrees with the
    school's own ZIP all return None. `timezone` is advisory -- it is
    only used to refuse, never to admit.

    Returns the PLACE, not just the ZIP, so a caller (the weather line's
    location label) can say "near Riverside School, Chappaqua NY" instead
    of a bare five digits."""
    canonical = canonical_name(school_name)
    key = _fold(canonical)
    if not key:
        return None

    overlay_entry = _load_overlay().get(key)
    zip_code = _entry_zip(overlay_entry)
    city, state, source = '', '', 'curated'
    if zip_code and isinstance(overlay_entry, dict):
        city = overlay_entry.get('city') or ''
        state = overlay_entry.get('state') or ''
        source = overlay_entry.get('source') or 'admin'
    elif zip_code:
        # A legacy plain-string overlay entry -- placed by hand, no town
        # on file for it.
        source = 'admin'
    if not zip_code:
        zip_code = SCHOOL_ZIPS.get(key)
        if zip_code:
            city, state = _SCHOOL_CITY_STATE.get(key, ('', ''))
            source = 'curated'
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
    return {'zip': zip_code, 'city': city, 'state': state,
            'source': source, 'school': canonical}


def zip_for_school(school_name, timezone=None):
    """The ZIP of a registered school, or None. See `school_location_for`
    for the fuller answer (town + who placed it)."""
    place = school_location_for(school_name, timezone=timezone)
    return place['zip'] if place else None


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


def _typed_zip_is_admin_guess(user):
    """True when the family's own zip_code was set BY US (an admin, e.g.
    /admin/weather/set-zip) rather than typed by the parent (2026-09-27,
    WEATHER_CITY_DISPLAY). A NULL/missing source is legacy and reads as
    typed, since every ZIP that predates this column was."""
    return str((user or {}).get('zip_code_source') or '').strip().lower() \
        == 'admin'


def place_for_family(user, children=None):
    """{'zip','source','city','state','school'} for one family, or None.

    The fuller answer `resolve_zip`'s (zip, source) pair has always been
    a slice of: which ZIP, where it came from, but never what TOWN that
    ZIP names or which of a family's schools settled it. Built for the
    weather line's location label; `resolve_zip` below is now a thin
    wrapper over this that keeps its old two-value shape for every
    existing caller.

    The typed (or admin-guessed) ZIP always wins and short-circuits
    before any school is read. Children are tried in order and the
    first school we can place settles it -- two schools in one
    household are minutes apart for weather purposes, and the eldest is
    not more correct than the youngest."""
    try:
        import weather_line
        typed = weather_line.normalize_zip((user or {}).get('zip_code'))
    except Exception:                                   # noqa: BLE001
        typed = None
    if typed:
        source = 'admin' if _typed_zip_is_admin_guess(user) else 'typed'
        return {'zip': typed, 'source': source, 'city': '', 'state': '',
                'school': ''}
    timezone = (user or {}).get('timezone')
    for child in (children or []):
        school = (child or {}).get('school')
        if not school:
            continue
        place = school_location_for(school, timezone=timezone)
        if place:
            print('[weather] placing this family at their school: '
                  f'{place["zip"]}')
            return {'zip': place['zip'], 'source': 'school',
                    'city': place['city'], 'state': place['state'],
                    'school': place['school']}
    return None


def resolve_zip(user, children=None):
    """(zip, source) for one family. source is 'typed' / 'admin' /
    'school' / ''. See `place_for_family` for the fuller answer (town,
    which school placed them)."""
    place = place_for_family(user, children)
    if not place:
        return None, ''
    return place['zip'], place['source']
