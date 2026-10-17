"""Official public calendar addresses. URLs only.

Nothing here is a family's data. Each account fetches the address
itself and stores the days on its own calendar. No events, no account
ids, and no learned mail live in this list.
"""

REGISTRY_VERSION = 1

# Folded school key -> (https URL, parser). Parser is html, ics, or pdf.
# Verified 2026-10-17 as each school's own public page. Do not add a
# city, district, or domain match. Do not store events.
_SOURCES = {
    'ethical-culture-fieldston': (
        'https://www.ecfs.org/ecfs-short-calendar/', 'html'),
    'brownstone': (
        'https://www.brownstoneschool.org/_files/ugd/'
        'd1c2a7_10440bdaf50b48b3ae453d0a70a22e31.pdf', 'pdf'),
    'pace-academy': (
        'https://www.paceacademy.org/calendar', 'html'),
    'ps-87': (
        'https://www.ps87.info/school-calendar', 'html'),
    'greenwich-country-day-school': (
        'https://www.gcds.net/userfiles/gcdsmvc/Document/'
        'GCDSCalendar_SchoolYear26_27_Feb19.pdf', 'pdf'),
    'scarsdale': (
        'https://www.scarsdaleschools.org/page/page_calendar?calID=132235',
        'html'),
    'walnut-acres-childrens-center': (
        'https://walnutacreschildrenscenter.org/parents/important-dates',
        'html'),
    'walnut-acres': (
        'https://walnutacres.mdusd.org/calendar1', 'html'),
    'horace-mann': (
        'https://www.horacemann.org/calendar/page_148.ics', 'ics'),
}

_PARSERS = ('html', 'ics', 'pdf')


def lookup(school_name, school_key_hint=''):
    """{'url', 'parser'} for this school's own public calendar, or None.

    The key is the folded school name. A hint that is already one of
    these keys wins. Anything else is folded from the typed name.
    """
    hint = (school_key_hint or '').strip()
    row = _SOURCES.get(hint)
    if row is None:
        from school_calendar import school_key
        row = _SOURCES.get(school_key(school_name, fold=True))
    if not row:
        return None
    url, parser = row
    if parser not in _PARSERS or not str(url).startswith('https://'):
        return None
    return {'url': url, 'parser': parser}


def entries():
    """Every official address. Each value is only url and parser."""
    out = {}
    for key, (url, parser) in _SOURCES.items():
        out[key] = {'url': url, 'parser': parser}
    return out
