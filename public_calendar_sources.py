"""Official public calendar addresses. URLs only.

Nothing here is a family's data. Each account fetches the address
itself and stores the days on its own calendar. No events, no account
ids, and no learned mail live in this list.

A typed name is not enough when it only matches by dropping words like
"Elementary". The address is used when the parent typed that school,
or when this account's own inbox has mail from that school's site.
"""

import re
from urllib.parse import urlparse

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
    # Added 2026-10-20 from the nightly search report. Each is the
    # school's or district's own page, read and checked by hand.
    'germantown-academy': (
        'https://www.germantownacademy.org/calendar', 'html'),
    'heritage-preparatory': (
        'https://www.heritageprep.org/academics/academic-calendar', 'html'),
    # Typed as plain "Heritage": only with mail from heritageprep.org.
    'heritage': (
        'https://www.heritageprep.org/academics/academic-calendar', 'html'),
    'manhasset-public-schools': (
        'https://www.manhassetschools.org/district-info/calendar', 'html'),
    'hannah-senesh-community-day-school': (
        'https://cdn.sanity.io/files/41r29cki/production/'
        '8345a41bb813063ffc6e170d381390b58e901928.pdf', 'pdf'),
    'harpeth-hall': (
        'https://resources.finalsite.net/images/v1782242779/harpeth/'
        'harpeth/harpeth/dljytuld30p1mwkuheei/2026-2027SchoolCalendar.pdf',
        'pdf'),
    'hyman-fine': (
        'https://files-backend.assets.thrillshare.com/documents/asset/'
        'uploaded_file/3035/Aps/d90debde-e904-4181-97ee-b19d0fa686e2/'
        '2026-27-District-Academic-and-Events-Calendar.pdf', 'pdf'),
    'el-monte-city-school-district': (
        'https://4.files.edl.io/4ce1/05/19/26/'
        '225636-866dfb78-31e1-49ba-bc05-661cd3b3e8d5.pdf', 'pdf'),
    'holy-nativity-episcopal': (
        'https://www.hnes.us/calendar.cfm', 'html'),
}

# Names a parent can type that ARE this school. A longer name that only
# matches after "Elementary" or "High School" is stripped is not here.
# "Little Acres" is a nickname some families type for the children's
# center. It is not proof by itself, so it is not in this list.
_EXACT = {
    'ethical culture fieldston school': 'ethical-culture-fieldston',
    'ethical culture fieldston': 'ethical-culture-fieldston',
    'ecfs': 'ethical-culture-fieldston',
    'fieldston': 'ethical-culture-fieldston',
    'fieldston school': 'ethical-culture-fieldston',
    'the brownstone school': 'brownstone',
    'brownstone school': 'brownstone',
    'the brownstone': 'brownstone',
    'brownstone': 'brownstone',
    'pace academy': 'pace-academy',
    'ps 87': 'ps-87',
    'greenwich country day school': 'greenwich-country-day-school',
    'scarsdale': 'scarsdale',
    'walnut acres': 'walnut-acres',
    "walnut acres children's center": 'walnut-acres-childrens-center',
    'walnut acres childrens center': 'walnut-acres-childrens-center',
    'horace mann': 'horace-mann',
    'horace mann school': 'horace-mann',
    'the horace mann school': 'horace-mann',
    'germantown academy': 'germantown-academy',
    'heritage preparatory school': 'heritage-preparatory',
    'heritage preparatory': 'heritage-preparatory',
    'heritage prep': 'heritage-preparatory',
    'manhasset public schools': 'manhasset-public-schools',
    'manhasset schools': 'manhasset-public-schools',
    'manhasset ufsd': 'manhasset-public-schools',
    'manhasset union free school district': 'manhasset-public-schools',
    'hannah senesh community day school': 'hannah-senesh-community-day-school',
    'hannah senesh': 'hannah-senesh-community-day-school',
    'the senesh school': 'hannah-senesh-community-day-school',
    'senesh': 'hannah-senesh-community-day-school',
    'harpeth hall': 'harpeth-hall',
    'harpeth hall school': 'harpeth-hall',
    'hyman fine elementary school': 'hyman-fine',
    'hyman fine elementary': 'hyman-fine',
    'hyman fine': 'hyman-fine',
    'el monte city school district': 'el-monte-city-school-district',
    'holy nativity episcopal school': 'holy-nativity-episcopal',
}

_PARSERS = ('html', 'ics', 'pdf')


def _norm_name(school_name):
    return re.sub(r'\s+', ' ', (school_name or '').strip().lower())


def _host(url):
    host = (urlparse(url).hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    return host


def _entry(url, parser):
    if parser not in _PARSERS or not str(url).startswith('https://'):
        return None
    return {'url': url, 'parser': parser}


def _exact(school_name):
    key = _EXACT.get(_norm_name(school_name))
    row = _SOURCES.get(key or '')
    if not row:
        return None
    return _entry(row[0], row[1])


def _domain_is_school_site(domain, host):
    """True when the mailbox domain is that site, not a parent or district."""
    text = (domain or '').strip().lower().rstrip('.')
    if text.startswith('www.'):
        text = text[4:]
    if not text or not host or text == host:
        return text == host and bool(host)
    return text.endswith('.' + host)


def _from_this_inbox(school_name, sender_domains):
    """The folded name plus mail from that school's own site.

    The fold alone is not proof. "Brownstone Elementary" folds to the
    same key as The Brownstone School, and that is the bug this avoids.
    """
    from school_calendar import school_key
    key = school_key(school_name, fold=True)
    row = _SOURCES.get(key or '')
    if not row:
        return None
    host = _host(row[0])
    if not any(_domain_is_school_site(d, host) for d in (sender_domains or ())):
        return None
    return _entry(row[0], row[1])


def _host_matches(site, mapped):
    mapped = _host('https://' + (mapped or '').lstrip('.'))
    if not site or not mapped:
        return False
    return site == mapped or site.endswith('.' + mapped)


def guessed_host_needs_proof(school_name, host):
    """A guessed site needs this account's own proof.

    Typing that school is proof. A longer lookalike name is not, even
    when the guess folded "Elementary" off and landed on this site.
    That covers the public list and the older name-to-site map.
    A site we do not know stays usable: nothing here is being shared.
    """
    if _exact(school_name):
        return False
    site = _host('https://' + (host or '').lstrip('.'))
    if not site:
        return False
    if any(_host_matches(site, _host(row['url'])) for row in entries().values()):
        return True
    from school_calendar import SCHOOL_DOMAINS, school_key
    typed = school_key(school_name, fold=False)
    matched = False
    for map_key, domain in SCHOOL_DOMAINS.items():
        if not _host_matches(site, domain):
            continue
        matched = True
        if typed and typed == map_key:
            return False
    return matched


def inbox_has_site(sender_domains, host):
    """True when this inbox has mail from that site, not a parent domain."""
    site = _host('https://' + (host or '').lstrip('.'))
    return any(
        _domain_is_school_site(d, site) for d in (sender_domains or ()))


def lookup(school_name, school_key_hint='', sender_domains=()):
    """{'url', 'parser'} or None.

    A pre-folded hint is ignored. "Brownstone Elementary" folds to
    "brownstone", and trusting that hint is how one school received
    another school's days. The parent typing this school's own name is
    enough. Any other spelling needs mail from that school's site in
    this account's inbox.
    """
    del school_key_hint  # folded hints are not proof
    hit = _exact(school_name)
    if hit:
        return hit
    return _from_this_inbox(school_name, sender_domains)


def entries():
    """Every official address. Each value is only url and parser."""
    out = {}
    for key, (url, parser) in _SOURCES.items():
        out[key] = {'url': url, 'parser': parser}
    return out
