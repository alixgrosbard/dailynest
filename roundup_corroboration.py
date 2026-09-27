"""A date we cannot find is not a date we have disproved.

Alix, 2026-08-26, on shipping the round-up guard: "we need to be very
careful to make sure we're not deleting a date that is buried somewhere,
even if trash."

That sentence is the whole reason this module exists as its own file.
The guard in `roundup_source` decides that another app's daily brief may
not be the thing that dates a row. Before it takes a date off, something
has to go and look for that date properly. The first cut did not: it
re-read the list of emails the LETTER was written from, and called the
absence of proof there a disproof. Three separate ways that was blind:

1. TRASH AND SPAM WERE INVISIBLE. Gmail's `messages.list` excludes
   SPAM and TRASH unless you pass `includeSpamTrash=True`, and as of
   this change not one `messages().list` call anywhere in DailyNest
   passed it — not `oneshot_digest._fetch_window_emails`, not
   `smart_scanner`, not `gmail_client.fetch_emails`, not the admin
   tools. A camp email she deleted after reading it, or one Gmail
   mis-filed as spam, simply did not exist to us. That is exactly the
   "buried somewhere, even if trash" case, and it was the default.

2. IT INHERITED THE LETTER'S WINDOW. The letter is written from about
   two days of mail. A camp's last day is announced in June. So the one
   email that could have vouched for a September date was out of scope
   by construction.

3. IT INHERITED THE SCANNER'S FILTERS. `_build_scan_query` drops
   `category:social` (minus carve-outs) and the window is capped to the
   newest `MAX_EMAILS` messages. Both are right for choosing what to
   PUT IN a briefing and wrong for asking "does this date exist
   anywhere in her mail."

So this search does not reuse the pipeline's path at all. It issues its
own query, and it is built to answer only one question: is there any
mail, anywhere in this mailbox, of any age, in any folder, that supports
this date?

WHAT "EVERYWHERE" MEANS HERE, CONCRETELY

  * `includeSpamTrash=True` on the `messages.list` call.
  * `in:anywhere` in the query string as well. Belt and braces on
    purpose: the parameter and the operator are two different mechanisms
    for the same thing, they are both cheap, and if either one is
    honoured the search reaches Trash and Spam. Archived mail needs
    neither — a `q=` search already covers everything that is not Spam
    or Trash, which is why archive was never the hole.
  * NO date bound at all. Not a wide window, none. The query is by
    CONTENT, so a June email and a two-year-old email are equally
    reachable. A window, however generous, is still a guess about how
    far back the proof might be; searching by content is not a guess.
  * None of the scanner's category or carve-out filters.

WHICH WAY IT FAILS

Toward KEEPING the date, without exception. Every return value from
this module is "supported" unless a search actually ran, actually
completed, and actually found nothing. A stale token, a revoked scope,
an HTTP 429, a socket timeout, a `None` service object, a row we ran out
of search budget for, a malformed date — every one of those returns
supported=True with a reason string, and the caller keeps the date. This
is pinned by test, not by comment: an unverifiable date is not a
disproven date.

HOW GENEROUS THE MATCHING IS

Deliberately lopsided. A near-match KEEPS. Only a total absence counts
as absence.

  * The date matches if any day within +/- NEAR_DAYS of the row's date
    is stated, in any format `date_provenance` recognises ("Sep 4",
    "September 4th", "9/4", "9-4-26", "2026-09-04", "4 September") plus
    a weekday-and-ordinal form ("Friday the 4th") that it does not.
    Sweeping the window through the shared comparator is how one date
    matcher stays one date matcher.
  * The subject matches on a single distinctive word, not two, and also
    on a word PREFIX (so "gymnastics" finds "gymnastic"), on an ACRONYM
    of the row's own words ("Ethical Culture Fieldston School" finds
    "ECFS"), and on an acronym in the row EXPANDED by the email ("ECFS
    Picture Day" finds "Ethical Culture Fieldston School"). That last
    direction matters here: the parent types a short name, the school
    writes its long one.

WHAT IT DOES NOT DO

It is not a second scanner tier and it reads nothing into the briefing.
It returns one boolean and a reason. Nothing it finds can ever ADD a
row, change a date, or put a message in front of the parent. It can
only stop a date from being removed.
"""
import re
from datetime import timedelta

# How far off a stated date may be and still vouch for the row. Wide on
# purpose: if a real email says the last day is Sep 1 and the row says
# Sep 4, that is our parse being loose, not a fabricated event, and the
# founder's instruction is that a near-match keeps.
NEAR_DAYS = 7

# Distinctive words per Gmail query. Gmail ORs them; more than a handful
# stops narrowing anything.
MAX_QUERY_TOKENS = 6

# Results hydrated per row before we accept that nothing supports it.
MAX_HITS_PER_ROW = 25

# Rows we will search for in one run. A morning has a handful of
# candidates; anything past this KEEPS its date unsearched rather than
# being stripped on a budget we ran out of.
MAX_ROWS_SEARCHED = 12

# Whole-run ceiling on message hydrations, so a pathological day cannot
# turn one briefing into hundreds of Gmail calls.
MAX_HYDRATIONS = 60

# Words that appear in every family's calendar and identify nothing.
# Kept in step with roundup_source._GENERIC_ROW_TOKENS, which is the
# same idea for the same reason.
_GENERIC = frozenset({
    'camp', 'camps', 'class', 'classes', 'club', 'league', 'season',
    'session', 'sessions', 'program', 'programs', 'practice', 'lesson',
    'lessons', 'game', 'games', 'party', 'birthday', 'playdate',
    'meeting', 'event', 'events', 'begin', 'begins', 'start', 'starts',
    'ends', 'ending', 'last', 'first', 'final', 'summer', 'fall', 'day',
    'days',
    'winter', 'spring', 'weekly', 'daily', 'monthly', 'annual',
    'morning', 'afternoon', 'evening', 'today', 'tomorrow', 'week',
    'weekend', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday',
    'saturday', 'sunday', 'school', 'grade', 'family', 'families',
    'parent', 'parents', 'kids', 'child', 'children', 'after',
    'registration', 'register', 'signup', 'form', 'forms', 'deadline',
    'reminder', 'update', 'updates', 'info', 'information',
})

_WEEKDAY_ORDINAL_RE = (
    r'\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\s*,?\s*'
    r'(?:the\s+)?0?%d(?:st|nd|rd|th)\b'
)


def _tokens(text):
    return re.findall(r"[a-z0-9]+", str(text or '').lower())


def distinctive_words(title):
    """The words that say WHICH thing this row is about.

    Minimum length is 3, not 4, so a short acronym the parent typed
    ('JCC swim', 'ECFS forms') survives as something to search on.
    """
    out = []
    seen = set()
    for w in _tokens(title):
        if len(w) < 3 or w in _GENERIC or w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out


# Joining words an acronym skips. Deliberately tiny and NOT _GENERIC:
# an acronym is built from the words as written, and 'School' is the S in
# ECFS even though 'school' is calendar furniture everywhere else.
_ACRONYM_SKIP = frozenset({'of', 'the', 'and', 'for', 'at', 'in', 'on'})


def acronym_of(title):
    """'Ethical Culture Fieldston School' -> 'ecfs'."""
    words = [w for w in _tokens(title)
             if len(w) > 2 and w not in _ACRONYM_SKIP]
    if len(words) < 2:
        return ''
    return ''.join(w[0] for w in words[:6])


def _acronym_forms(title):
    """The acronym and its prefixes, longest first.

    A title carries words an acronym does not ('ECFS parent photo ID' ->
    'eppi' is noise), so the useful match is a PREFIX: 'Ethical Culture
    Fieldston School photo ID' builds 'ecfsp', whose prefix 'ecfs' is
    what the school actually calls itself. Minimum 4 characters, because
    three letters collide with real words too easily to be generous with.
    """
    acro = acronym_of(title)
    if not acro:
        return []
    forms = [acro[:n] for n in range(len(acro), 3, -1)]
    if len(acro) == 3:
        forms.append(acro)
    return forms


def _acronym_expanded_in(text, token):
    """Is `token` ('ecfs') spelled out in `text` as consecutive words
    whose initials are its letters? The parent types the short name; the
    school writes the long one, and that must still count as support."""
    if not (2 <= len(token) <= 6) or not token.isalpha():
        return False
    gap = r'[^a-z]{1,3}'
    pattern = gap.join(r'\b' + re.escape(ch) + r'[a-z]{1,15}' for ch in token)
    return bool(re.search(pattern, text))


def text_names_row(text, title):
    """Generous: ONE distinctive word is enough, and a prefix, an
    acronym, or an acronym the text expands all count."""
    return _names_in_low(str(text or '').lower(), title)


def _names_in_low(low, title):
    """`text_names_row` on text that is ALREADY lowercased.

    Split out for cost, not taste: a 2.0 window is a few hundred emails
    of tens of KB each, and lowercasing all of it once per candidate row
    was most of the time this module spent. Callers that hold a prepared
    index use this; everyone else uses the public wrapper.
    """
    if not low:
        return False
    words = distinctive_words(title)
    if not words:
        return False
    # Every regex below is gated on a plain substring test first. The
    # gate is not an optimisation detail, it is what makes this module
    # affordable: a 2.0 window is a few hundred emails of tens of KB, so
    # an ungated `\bstem[a-z]{0,6}\b` per word per email scanned ~76MB
    # per row and cost about a second of a single sync worker. A stem
    # that is not present as a substring cannot match a pattern that
    # contains it literally, so the gate changes no answer.
    for w in words:
        # Whole word, or the row's word as the stem of a longer one
        # ('gymnastics' <- 'gymnastic'), or vice versa.
        stem = w[:5] if len(w) > 5 else w
        if stem in low:
            if re.search(r'\b' + re.escape(stem) + r'[a-z]{0,6}\b', low):
                return True
            # Run-on text, which is where the name usually hides: a
            # sending domain (`info@ramapocountydaycamp.com`), a
            # hashtag, a slug. A bare substring is too loose for a short
            # word, so it is only allowed from five characters up.
            if len(w) >= 5 and w in low:
                return True
        # Only a token that could BE an acronym is worth expanding:
        # written in caps in the title, or short enough to pass for one.
        if (len(w) <= 5 or w in _caps_tokens(title)) \
                and _acronym_expanded_in(low, w):
            return True
    for form in _acronym_forms(title):
        if form in low and re.search(r'\b' + re.escape(form) + r'\b', low):
            return True
    return False


def _caps_tokens(title):
    """Tokens the parent wrote in CAPS — 'ECFS', 'JCC', 'PTA'. A strong
    hint the row carries an acronym that mail may spell out."""
    return {w.lower()
            for w in re.findall(r'\b[A-Z0-9]{2,6}\b', str(title or ''))}


def text_states_date_near(row_date, text, near_days=NEAR_DAYS):
    """Does `text` state the row's date, or any day within `near_days`
    of it, in any recognised form?

    The formats come from `date_provenance._explicit_date_present` via
    the public `states_date_explicitly`, swept across the window, so
    there is still exactly one date matcher in the codebase. The one
    form it does not carry -- "Friday the 4th" -- is added here.
    """
    return _states_in_low(row_date, str(text or '').lower(), near_days)


def _states_in_low(row_date, low, near_days=NEAR_DAYS):
    """`text_states_date_near` on already-lowercased text."""
    if not low:
        return False
    try:
        import date_provenance as dp
        base = dp.parse_dt(row_date)
    except Exception:
        return False
    if base is None:
        return False
    for offset in range(-int(near_days), int(near_days) + 1):
        day = base + timedelta(days=offset)
        iso = day.isoformat()
        try:
            if dp.states_date_explicitly(iso, low):
                return True
        except Exception:
            return False
        if re.search(_WEEKDAY_ORDINAL_RE % day.day, low):
            return True
    return False


def build_search_query(title):
    """`in:anywhere (ramapo OR country)` -- content only, no date bound,
    Trash and Spam included by the operator as well as the parameter."""
    words = distinctive_words(title)[:MAX_QUERY_TOKENS]
    if not words:
        return ''
    acro = acronym_of(title)
    if acro and len(acro) >= 3 and acro not in words:
        words.append(acro)
    return 'in:anywhere (%s)' % ' OR '.join(words)


def search_everywhere(gmail, query, cap=MAX_HITS_PER_ROW):
    """Gmail ids matching `query` across the WHOLE mailbox.

    `includeSpamTrash=True` is the parameter that stops Gmail hiding
    SPAM and TRASH, and is the fix for the founder's exact worry. It is
    passed explicitly here and nowhere else in the codebase, which is
    why this search lives in its own function instead of borrowing one.

    Raises on failure. The caller turns any exception into "keep the
    date" -- swallowing it here would let a silent zero-result look like
    a real absence.
    """
    if gmail is None or getattr(gmail, 'service', None) is None:
        raise RuntimeError('no gmail service')
    from gmail_client import _execute_read
    resp = _execute_read(gmail.service.users().messages().list(
        userId='me',
        q=query,
        maxResults=min(int(cap), 100),
        includeSpamTrash=True,
    ))
    return [m['id'] for m in (resp.get('messages') or []) if m.get('id')]


def _text_of(email):
    if not isinstance(email, dict):
        return ''
    return '\n'.join(str(email.get(k) or '') for k in (
        'sender', 'subject', 'body', 'snippet', 'raw_html', 'html'))


def build_index(emails, skip_ids=()):
    """[(gmail_id, lowercased_text)] for a set of emails, built ONCE.

    The whole window gets walked again for every candidate row, so
    joining and lowercasing each email per row is the difference between
    this module costing milliseconds and costing seconds on a heavy
    inbox. Ids in `skip_ids` are dropped here rather than at every
    comparison.
    """
    skip = {str(s) for s in (skip_ids or ())}
    out = []
    for em in emails or ():
        if not isinstance(em, dict):
            continue
        gid = str(em.get('gmail_id') or em.get('id') or '')
        if gid and gid in skip:
            continue
        text = _text_of(em)
        if text:
            out.append((gid, text.lower()))
    return out


def _supports(email, row_date, title, near_days):
    low = _text_of(email).lower()
    return bool(low and _names_in_low(low, title)
                and _states_in_low(row_date, low, near_days))


class Budget:
    """Hydration budget for one briefing, so the exhaustive search
    cannot become an unbounded bill. Running out is a reason to KEEP a
    date, never a reason to strip one."""

    def __init__(self, hydrations=MAX_HYDRATIONS, rows=MAX_ROWS_SEARCHED):
        self.hydrations = int(hydrations)
        self.rows = int(rows)

    def take_row(self):
        if self.rows <= 0:
            return False
        self.rows -= 1
        return True

    def take_hydration(self):
        if self.hydrations <= 0:
            return False
        self.hydrations -= 1
        return True


def find_support(row_date, title, in_hand=(), skip_ids=(), gmail=None,
                 budget=None, near_days=NEAR_DAYS, hydrate=None,
                 in_hand_index=None):
    """Is this date supported by any mail anywhere?

    Returns `(supported, how)`. `supported` is what the caller acts on
    and it is True in every ambiguous case:

        ('kept', 'in_hand:<id>')        found without spending a call
        ('kept', 'anywhere:<id>')       found in the full-mailbox search
        ('kept', 'search_error:...')    we could not look -> keep
        ('kept', 'budget')              out of budget -> keep
        ('kept', 'no_query')            nothing distinctive to search on
        ('strip_ok', 'searched_none')   the ONLY answer that permits a strip

    `hydrate` is injectable so tests can drive Trash-only mail through
    the real code path without a live Gmail. `in_hand_index` is a
    `build_index` result reused across rows; pass it when checking more
    than one row against the same window.
    """
    if not str(row_date or '').strip() or not str(title or '').strip():
        return True, 'no_date_or_title'

    skip = {str(s) for s in (skip_ids or ())}

    # Stage 1: the mail already in memory. Free, and often enough.
    try:
        if in_hand_index is None:
            in_hand_index = build_index(in_hand, skip)
        for gid, low in in_hand_index:
            if _names_in_low(low, title) and _states_in_low(
                    row_date, low, near_days):
                return True, 'in_hand:%s' % (gid or 'unknown')
    except Exception as e:
        return True, 'search_error:in_hand:%s' % type(e).__name__

    # Stage 2: the whole mailbox, Trash and Spam included.
    query = build_search_query(title)
    if not query:
        return True, 'no_query'
    budget = budget or Budget()
    if not budget.take_row():
        return True, 'budget'
    try:
        ids = search_everywhere(gmail, query)
    except Exception as e:
        return True, 'search_error:list:%s' % type(e).__name__

    hydrate = hydrate or (lambda mid: gmail._get_email_details(mid))
    seen_any = False
    for mid in ids:
        if str(mid) in skip:
            continue
        if not budget.take_hydration():
            return True, 'budget'
        try:
            details = hydrate(mid)
        except Exception as e:
            return True, 'search_error:get:%s' % type(e).__name__
        if not details:
            continue
        seen_any = True
        em = dict(details)
        em.setdefault('gmail_id', mid)
        if _supports(em, row_date, title, near_days):
            return True, 'anywhere:%s' % mid
        # `seen_any` is only telemetry. A completed search that returned
        # results none of which support the date, and a completed search
        # that returned nothing at all, are the same answer: we looked
        # everywhere and the date is not there.
    return False, 'searched_none%s' % ('' if seen_any else ':no_hits')


def open_gmail(user_id):
    """A Gmail client for this user, or None. Returning None (rather
    than raising) is safe because every caller treats a missing client
    as "could not search" and keeps the date."""
    try:
        from auth import get_user_credentials
        from gmail_client import GmailClient
        creds = get_user_credentials(user_id)
        if not creds:
            return None
        return GmailClient(credentials=creds)
    except Exception:
        return None
