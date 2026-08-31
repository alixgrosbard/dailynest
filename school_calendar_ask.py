"""Ask a parent for her school's calendar when we cannot get it ourselves.

Anchor (founder decision, 2026-08-31): Danielle Aaron's daughter Mila is at
Packer Collegiate. We DID read her "26-27 Packer Calendar" email on
2026-08-14 and all three items it produced said "log in to the Packer
website to view the full 26-27 school calendar." Zero events, zero dates.
There was nothing to extract. Some schools publish the year only behind a
parent portal, so no amount of better reading gets first day out of that
inbox.

**We do NOT ask her to forward anything to save@dailynest.io.** That
address receives nothing: inbound is not wired at DNS or at Resend, and
Resend has zero received emails, ever, even though `FORWARD_IN_ENABLED`
reads as on. Telling a parent to forward her calendar there would send it
into a hole. The two hand-offs that really work are the upload page at
/upload (`web_server.upload_calendar`) and a plain reply to the email,
which lands with a human because `email_service.send_email` puts
`hi@dailynest.io` in Reply-To on every send. This module owns both asks:

  (A) `assess()` + `build_ask_email()` — one email to a family whose
      school days off we do not have. Two variants, both founder-approved
      word for word: variant `named` when we can name the school (signed
      by Alix), variant `generic` when we cannot (signed by the DailyNest
      team). A family we cannot name is NOT a skip — the founder asked
      for the generic version specifically for "any user where we're
      missing school calendar days".
  (B) `ask_lines()` — one line in the Digest 2.0 letter itself, in the
      same place as the Gap D assurance line in
      `school_calendar.assurance_lines`.

**THE TEST IS UPCOMING DAYS OFF, NOT OPENING DAY** (fixed 2026-08-31,
before either flag was ever flipped). The first cut went quiet the moment
it saw a first day of school anywhere — in the letter or on file. First
day is ONE date; the calendar is the YEAR (days off, school closed, PD
days, half days, early dismissal, conferences, last day). Most of these
families' first day has already passed or is days away, so "do we have
first day?" answered a question nobody asked and silenced the ask for
exactly the families who are missing the calendar. The question now is
"do we hold UPCOMING days off for this kid's school?", and a lone
first-day row no longer answers it. Chess, camp, ballet, "first day of
class" and "log in to view the calendar" are not school dates either.

**THE ASK IS PER SCHOOL, THEREFORE PER KID** (same fix). Several families
have one child's calendar and not the other's: Allison Rothbart has
Brownstone and not Brearley, Becky Katz has North Mianus and not Temple
Sholom, Samantha Rappaport has Fieldston and not Dalton. Telling a mother
"we don't have your school's calendar" while she can already see her
older child's days off in the letter reads as broken software. So
`assess_all()` walks one verdict per school, `assess()` returns the first
school that is actually uncovered, and every claim key is per school so
covering Brearley later does not re-ask about Brownstone. One school is
asked about per run, never two.

Two flags, both default OFF, both read at call time
(`SCHOOL_CALENDAR_ASK_EMAIL`, `SCHOOL_CALENDAR_ASK_LINE`). OFF is
byte-identical: nothing here is imported on a send path unless the flag
that owns the surface is on.

The EMAIL is exactly-once, forever. **The LETTER LINE repeats until we
know she saw it** (founder, verbatim: "it should be once if the digest is
opened. if it was included, but that digest wasn't opened, repeat until we
know customers see it"). Open evidence is the Resend webhook's own stamp
on `digest_history.opened_at`, already written by
`database.record_email_event`; nothing new is fetched from Resend. An open
we cannot read counts as NOT opened, so `LINE_MAX_SHOWS` is what stops the
nagging rather than an optimistic read.

Both live in `code_test_sends` via the existing claim helpers
(`claim_code_test_send` / `has_code_test_send`), so there is no schema
change: the email keeps one key, and the line takes one key per showing
(`…:show:2`, `…:show:3`). The email ask and the letter line are different
asks and neither spends the other's chance.

**Every read fails CLOSED** — with exactly one deliberate exception, the
open check above. An unreadable answer counts as "already handled", so a
database hiccup can never turn into an email a parent did not need. The
one thing worse than never asking is asking a family we had no business
asking.

Reused, never reimplemented: `school_items_gap.school_tokens` /
`is_junk_school` (school-name hygiene), `school_calendar.school_key` (the
shared canonical key), `oneshot_digest._is_first_last_day_of_school` (the
first-day title test the render path already trusts).

SUNSET: both flags retire once ON two clean back-to-school weeks with
school calendars actually arriving from asked families and no parent asked
twice. At that point the ask becomes unconditional and the flags plus the
`_KNOWN_FLAGS` rows delete together. If two weeks produce no calendars,
delete the module instead — the answer is fetching calendars ourselves,
not nagging.
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta

# The season in which "we do not have your school's calendar" is worth a
# parent's attention. Outside it, first day has either not been published
# or has long passed, and the ask reads as noise.
SEASON_START = (7, 1)     # July 1
SEASON_END = (10, 31)     # October 31

# How many briefings may carry the letter line before we go quiet, when no
# open ever comes back. The founder asked for "repeat until we know
# customers see it"; this is the bound on "until". Ten is a fortnight of
# weekday briefings: long enough that a parent who reads us at all will
# have opened one, short enough that a family who never opens is not
# nagged for the rest of the season. An unreadable open signal counts as
# NOT opened, so this cap is the only thing standing between a broken
# webhook and a permanent line.
LINE_MAX_SHOWS = 10

# How many distinct scanned emails from one school-shaped domain before we
# are willing to NAME that school in copy. Naming the wrong school is the
# failure that matters here, so this is deliberately not 1.
MAIL_SCHOOL_MIN_EMAILS = 3
MAIL_LOOKBACK_DAYS = 365
MAIL_SENDER_SCAN_CAP = 4000

# The published-calendar kinds that mean "a day this family has to plan
# childcare around". `first_last_day` is DELIBERATELY ABSENT: one opening
# day is not the year, and treating it as coverage is the defect this
# module was rewritten to fix. Everything here is a subset of
# `school_calendar.STRUCTURE_KINDS`, which stays the source of truth for
# what a structure day is.
CLOSURE_KINDS = frozenset({'no_school', 'half_day', 'pd_day', 'conference'})

# A named school recess, which `school_items_gap.SCHOOLISH_RE` does not
# carry (bare "break" and "recess" are too loose for mail). Only ever
# consulted after the closure kind already matched.
_NAMED_RECESS_RE = re.compile(
    r'\b(?:fall|winter|spring|thanksgiving|holiday|mid[\s-]?winter'
    r'|february|april|december)\s+(?:recess|break|vacation)\b',
    re.I,
)

# Not school. A camp closing, a chess club skipping a week, ballet's first
# day of class: real rows, none of them the school year we are missing.
_NOT_SCHOOL_CONTEXT_RE = re.compile(
    r'\bcamps?\b|\bsleepaway\b|\bbunk\b|\bchess\b|\bballet\b|\bdance\b'
    r'|\bkarate\b|\btaekwondo\b|\bsoccer\b|\bswim\w*\b|\bbasketball\b'
    r'|\bbaseball\b|\bhockey\b|\blacrosse\b|\btennis\b|\bgymnastics\b'
    r'|\btutor\w*\b|\bpiano\b|\bviolin\b|\bmusic lesson\b|\bart class\b'
    r'|\brobotics\b|\bscouts?\b|\bstudio\b',
    re.I,
)

# Sender domains that carry school mail but are NOT the school: mail
# platforms, school-management vendors, and consumer inboxes. Naming one of
# these as "your school" would be worse than saying nothing.
_NOT_A_SCHOOL_LABEL = frozenset({
    'gmail', 'googlemail', 'google', 'yahoo', 'hotmail', 'outlook', 'aol',
    'icloud', 'me', 'msn', 'comcast', 'verizon', 'att',
    'mailchimp', 'mailchimpapp', 'constantcontact', 'sendgrid', 'mandrill',
    'campaign-archive', 'createsend', 'cmail', 'sparkpostmail', 'mailgun',
    'amazonses', 'salesforce', 'hubspot', 'klaviyo', 'bounce',
    'myschoolapp', 'blackbaud', 'veracross', 'finalsite', 'schoology',
    'powerschool', 'infinitecampus', 'skyward', 'brightwheel', 'classdojo',
    'seesaw', 'remind', 'parentsquare', 'konstella', 'ravennasolutions',
    'smartrec', 'sportsengine', 'teamsnap', 'jumbula', 'campminder',
    'campbrain', 'eventbrite', 'paperlesspost', 'evite', 'signupgenius',
    'wufoo', 'jotform', 'typeform', 'docusign', 'canva', 'zoom',
    'membershiptoolkit', 'nyc', 'schools', 'edu', 'k12', 'org', 'com',
})

# Words that mean "this label is a school", used both to accept a non-.edu
# domain and to split a jammed label into readable words.
_SCHOOL_WORDS = (
    'collegiate', 'school', 'schools', 'academy', 'preparatory', 'prep',
    'montessori', 'daycare', 'preschool', 'elementary', 'day',
)

_STRONG_TLD_RE = re.compile(r'\.edu$|\.k12\.[a-z]{2}\.us$|\.school$', re.I)
_ADDR_RE = re.compile(r'<([^<>@\s]+@[^<>\s]+)>')
_DISPLAY_RE = re.compile(r'^\s*"?([^"<]*?)"?\s*<')


def _truthy(val) -> bool:
    return (str(val or '').strip().lower() in ('1', 'true', 'yes', 'on'))


def ask_email_enabled() -> bool:
    """SCHOOL_CALENDAR_ASK_EMAIL — the one-time email that asks a family
    for their school's calendar. Default OFF. Read at call time so Alix's
    Render flip takes effect without a redeploy, same idiom as
    REFERRAL_FLOW_ENABLED. Nothing in this module mails a parent while
    this is off; the admin route still previews.

    SUNSET: retire (make the ask unconditional, delete the flag) once ON
    two clean back-to-school weeks with calendars arriving and no family
    asked twice. If two weeks bring in no calendars, delete the surface
    instead of leaving the flag parked."""
    return _truthy(os.environ.get('SCHOOL_CALENDAR_ASK_EMAIL'))


def ask_line_enabled() -> bool:
    """SCHOOL_CALENDAR_ASK_LINE — the same ask as one line inside the
    Digest 2.0 letter. Default OFF, byte-identical off. Independent of
    the email flag on purpose: the line is cheap and reversible, the
    email is not, so Alix may want the line first.

    Unlike the email, the line REPEATS until a briefing carrying it is
    opened, capped at LINE_MAX_SHOWS.

    SUNSET: same as the email flag. Retire once ON two clean weeks; the
    line then becomes part of the standing 2.0 header alongside the
    school-calendar assurance sentence."""
    return _truthy(os.environ.get('SCHOOL_CALENDAR_ASK_LINE'))


def upload_url() -> str:
    return 'https://dailynest.io/upload'


# ---------------------------------------------------------------------------
# Season
# ---------------------------------------------------------------------------

def _as_day(value):
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def in_back_to_school_season(today_iso) -> bool:
    """July 1 through October 31. Unparseable date = False (fail closed)."""
    day = _as_day(today_iso)
    if day is None:
        return False
    return SEASON_START <= (day.month, day.day) <= SEASON_END


def school_year_window(today_iso):
    """(start, end) ISO days we look in for an existing school-start row.

    Aug 1 of the school year that contains today, through today + 120
    days. Wider on the far side than `school_items_gap.window_bounds`
    because a published first day can sit four months out.
    """
    day = _as_day(today_iso) or date.today()
    try:
        import school_items_gap as _gap
        start = _gap.school_year_start(day)
    except Exception:
        start = date(day.year if day.month >= 8 else day.year - 1, 8, 1)
    return start.isoformat(), (day + timedelta(days=120)).isoformat()


# ---------------------------------------------------------------------------
# Naming the school
# ---------------------------------------------------------------------------

def _school_key(name) -> str:
    try:
        import school_calendar as _sc
        return _sc.school_key(name)
    except Exception:
        return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')


def _is_junk_school(raw, kid_names=None) -> bool:
    try:
        import school_items_gap as _gap
        return _gap.is_junk_school(raw, kid_names)
    except Exception:
        return len((raw or '').strip()) < 3


def roster_schools(children) -> list:
    """Real school names typed by the parent, deduped by canonical key.

    One entry per SCHOOL, not per child, because the calendar is a
    property of the school. `kids` carries every child at that school and
    `child` names the one kid only when there is exactly one: two
    siblings at the same school means we cannot name a kid without
    naming the wrong one half the time, so we name neither.
    """
    kid_names = [(c.get('name') or '') for c in (children or [])]
    out, by_key = [], {}
    for c in children or []:
        raw = (c.get('school') or '').strip().strip(' ,;|/')
        if not raw or _is_junk_school(raw, kid_names):
            continue
        key = _school_key(raw)
        if not key:
            continue
        kid = (c.get('name') or '').strip()
        if key in by_key:
            if kid and kid not in by_key[key]['kids']:
                by_key[key]['kids'].append(kid)
            continue
        entry = {'name': raw, 'key': key, 'source': 'roster',
                 'kids': [kid] if kid else []}
        by_key[key] = entry
        out.append(entry)
    for entry in out:
        entry['child'] = entry['kids'][0] if len(entry['kids']) == 1 else ''
    return out


def _sender_parts(raw):
    """(display_name, domain) from a stored `processed_emails.sender`.

    Handles both "Packer Collegiate <no-reply@packer.edu>" and a bare
    address. ('', '') when there is no usable address.
    """
    s = (raw or '').strip()
    if not s:
        return '', ''
    m = _ADDR_RE.search(s)
    addr = m.group(1) if m else s
    if '@' not in addr:
        return '', ''
    domain = addr.rsplit('@', 1)[1].strip().strip('>').lower()
    display = ''
    dm = _DISPLAY_RE.match(s)
    if dm:
        display = dm.group(1).strip()
    return display, domain


def _registrable_label(domain):
    """The school-ish label in a domain: packer.edu -> 'packer',
    mail.packercollegiate.org -> 'packercollegiate',
    ps198.k12.ny.us -> 'ps198'. '' when there is nothing to take."""
    d = (domain or '').lower().strip('.')
    if not d or '.' not in d:
        return ''
    parts = d.split('.')
    if len(parts) >= 4 and parts[-1] == 'us' and parts[-3] == 'k12':
        return parts[-4]
    return parts[-2]


def _prettify_label(label):
    """'packer' -> 'Packer'. 'packercollegiate' -> 'Packer Collegiate'.
    'daltonschool' -> 'Dalton School'. Splitting only ever happens on a
    known school word, so we never invent a word break."""
    lab = re.sub(r'[^a-z0-9]+', '', (label or '').lower())
    if not lab:
        return ''
    for word in sorted(_SCHOOL_WORDS, key=len, reverse=True):
        if len(lab) > len(word) + 2 and lab.endswith(word):
            head = lab[:-len(word)]
            return '%s %s' % (head.capitalize(), word.capitalize())
    return lab.capitalize()


def _domain_is_school_shaped(domain, label):
    if not label or label in _NOT_A_SCHOOL_LABEL:
        return False
    if len(label) < 3 or len(label) > 24:
        return False
    if _STRONG_TLD_RE.search(domain or ''):
        return True
    return any(w in label for w in _SCHOOL_WORDS)


def _display_name_for(display, label):
    """Use the sender's own display name when it plainly names the same
    school the domain does. That is how we get "Packer Collegiate
    Institute" instead of a guessed split of "packer". Requires a real
    token overlap so a mailing-platform display name cannot ride in."""
    name = re.sub(r'\s+', ' ', (display or '')).strip(' "\'')
    if not name or len(name) < 3 or len(name) > 60:
        return ''
    if '@' in name or name.lower().startswith(('no-reply', 'noreply')):
        return ''
    low = re.sub(r'[^a-z0-9 ]+', ' ', name.lower())
    toks = [t for t in low.split() if len(t) >= 3]
    if not toks:
        return ''
    if not any(t in label or label in t for t in toks):
        return ''
    return name


def mail_school(db, user_id, children=None, today_iso=None) -> dict | None:
    """The school we can read off this family's own scanned mail, or None.

    Danielle's shape: nothing usable on the roster, but `chess@packer.edu`
    and friends have been arriving for weeks. Read-only, bounded, and
    fails CLOSED to None so an unreadable mail table never produces a
    guessed school name in customer copy.
    """
    if db is None or not user_id:
        return None
    since = None
    day = _as_day(today_iso)
    if day is not None:
        since = (day - timedelta(days=MAIL_LOOKBACK_DAYS)).isoformat()
    try:
        with db._connection() as conn:
            if since:
                rows = conn.execute(
                    'SELECT sender FROM processed_emails '
                    'WHERE user_id = ? AND processed_at >= ? '
                    'ORDER BY processed_at DESC LIMIT ?',
                    (user_id, since, MAIL_SENDER_SCAN_CAP)).fetchall()
            else:
                rows = conn.execute(
                    'SELECT sender FROM processed_emails '
                    'WHERE user_id = ? ORDER BY processed_at DESC LIMIT ?',
                    (user_id, MAIL_SENDER_SCAN_CAP)).fetchall()
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] mail sender read failed (skip): %s' % e)
        return None

    tally, displays = {}, {}
    for row in rows or []:
        raw = row[0] if not isinstance(row, dict) else row.get('sender')
        display, domain = _sender_parts(raw)
        label = _registrable_label(domain)
        if not _domain_is_school_shaped(domain, label):
            continue
        tally[label] = tally.get(label, 0) + 1
        if label not in displays:
            pretty = _display_name_for(display, label)
            if pretty:
                displays[label] = pretty
    if not tally:
        return None
    label, n = max(tally.items(), key=lambda kv: (kv[1], kv[0]))
    if n < MAIL_SCHOOL_MIN_EMAILS:
        return None
    name = displays.get(label) or _prettify_label(label)
    key = _school_key(name)
    if not name or not key:
        return None
    kids = [(c.get('name') or '').strip() for c in (children or [])
            if (c.get('name') or '').strip()] if children else []
    return {'name': name, 'key': key, 'source': 'mail',
            'kids': list(kids),
            'child': kids[0] if len(kids) == 1 else '',
            'evidence_emails': n}


def named_school(db, user_id, children, today_iso=None) -> dict | None:
    """The one school this ask is about. Roster first (she typed it), then
    her own mail. None when we cannot name a school, which is NOT a skip:
    it selects the generic variant of the copy instead. Naming a school we
    are not sure of is still forbidden, which is why the mail read needs
    MAIL_SCHOOL_MIN_EMAILS of evidence before it will say a name out
    loud."""
    schools = roster_schools(children)
    if schools:
        return schools[0]
    return mail_school(db, user_id, children=children, today_iso=today_iso)


def school_candidates(db, user_id, children, today_iso=None) -> list:
    """Every school this family might be missing a calendar for.

    One entry per school so `assess_all` can answer per kid. Roster first
    (she typed those names herself), her own mail only when the roster
    gives us nothing. Always at least one entry: a family with no school
    anywhere still gets the generic ask, which is what the founder asked
    for.
    """
    schools = roster_schools(children)
    if schools:
        return schools
    one = mail_school(db, user_id, children=children, today_iso=today_iso)
    if one:
        return [one]
    kids = [(c.get('name') or '').strip() for c in (children or [])
            if (c.get('name') or '').strip()]
    return [{'name': '', 'key': '', 'source': '', 'kids': kids,
             'child': kids[0] if len(kids) == 1 else ''}]


# ---------------------------------------------------------------------------
# Do we already hold their UPCOMING DAYS OFF?
# ---------------------------------------------------------------------------

def _school_tokens(name):
    try:
        import school_items_gap as _gap
        return set(_gap.school_tokens(name))
    except Exception:
        return set()


def coverage_horizon_days() -> int:
    """How far ahead a day off has to be to count as coverage.

    The 2.0 Remember block's own horizon, imported by name rather than
    copied, so "we have their calendar" means here what it means in the
    letter she reads.
    """
    try:
        import school_calendar as _sc
        return int(_sc.REMEMBER_HORIZON_DAYS)
    except Exception:
        return 60


def _names_school(low, school_tokens=()) -> bool:
    for tok in school_tokens or ():
        if len(tok) >= 2 and re.search(r'\b%s\b' % re.escape(tok), low):
            return True
    return False


def is_school_closure_text(text, school_tokens=()) -> bool:
    """True when this row is a SCHOOL day off, half day, PD day or
    conference day. False for a first day of school on its own.

    First day is one date and the calendar is the year, so an opening-day
    row is not coverage (that was the defect). A camp closing, a chess
    club skipping a week and "first day of class" at ballet are not
    coverage either.

    Two reused judgements, never reimplemented: the closure KIND comes
    from `school_calendar.classify` (the published-calendar classifier)
    and the SCHOOL SHAPE from `school_items_gap.is_schoolish` (the
    high-precision mail test). Both have to agree.
    """
    t = (text or '').strip()
    if not t:
        return False
    low = t.lower()
    names_school = _names_school(low, school_tokens)
    if (_NOT_SCHOOL_CONTEXT_RE.search(low) and not names_school
            and not re.search(r'\bschool\b', low)):
        return False
    try:
        import school_calendar as _sc
        kind = _sc.classify(t)
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] classify failed (skip): %s' % e)
        return False
    if kind not in CLOSURE_KINDS:
        return False
    try:
        import school_items_gap as _gap
        if _gap.is_schoolish(t, school_tokens):
            return True
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] schoolish read failed (skip): %s' % e)
    return bool(_NAMED_RECESS_RE.search(low))


def stored_calendar(db, user_id, school_key='', today_iso=None) -> bool:
    """True when we hold UPCOMING days off for THIS school.

    Two things changed here on 2026-08-31, and both were blocking the ask.
    It used to say yes the moment ANY active calendar row existed for ANY
    of the family's schools, which is how Allison's Brownstone calendar
    silenced her Brearley ask. And it counted a ROW EXISTING rather than
    days a parent can still plan around, so a calendar whose dates have
    all passed read as coverage.

    Fails CLOSED to True: an unreadable answer means we say nothing.
    """
    if db is None or not user_id:
        return True
    if not school_key:
        # No school named, so there is no stored calendar this could be
        # about. Not a reason to stay quiet: the generic ask is for
        # exactly this family.
        return False
    try:
        cal = db.get_school_calendar_by_key(school_key)
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] calendar key read failed (skip): %s' % e)
        return True
    if not cal or (cal.get('status') or '') != 'active':
        return False
    return stored_days_off(db, cal.get('id'), today_iso)


def stored_days_off(db, calendar_id, today_iso=None) -> bool:
    """True when that stored calendar has a structure day still coming.

    Fails CLOSED to True. `first_last_day` counts HERE and only here: a
    row in `school_calendar_events` came off a published calendar we
    really hold, which is a different claim from one first-day line a
    parser found in the mail.
    """
    if db is None or not calendar_id:
        return True
    day = _as_day(today_iso) or date.today()
    start = day.isoformat()
    end = (day + timedelta(days=coverage_horizon_days())).isoformat()
    try:
        import school_calendar as _sc
        kinds = sorted(_sc.STRUCTURE_KINDS)
    except Exception:
        kinds = sorted(CLOSURE_KINDS | {'first_last_day'})
    try:
        rows = db.get_school_calendar_events(
            calendar_id, start=start, end=end, kinds=kinds) or []
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] calendar day read failed (skip): %s' % e)
        return True
    return bool(rows)


def already_handed_us_a_calendar(db, user_id, today_iso=None) -> bool:
    """True when she has already handed us a calendar. Asking after that
    is the nag. Fails CLOSED to True.

    The `fwd-` arm covers rows the (currently dead) forward-in path would
    have created. It is kept because it costs nothing and would be the
    thing that stops a double-ask if inbound is ever really wired, but it
    is not a reason to tell a parent to forward anything today.
    """
    if db is None or not user_id:
        return True
    start, _ = school_year_window(today_iso)
    try:
        with db._connection() as conn:
            row = conn.execute(
                'SELECT COUNT(*) FROM pending_events '
                "WHERE user_id = ? AND created_at >= ? "
                "AND (source_sender = 'upload@dailynest.io' "
                "     OR source_subject LIKE 'Uploaded calendar%' "
                "     OR source_email_id LIKE 'fwd-%')",
                (user_id, start)).fetchone()
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] upload/forward read failed (skip): %s' % e)
        return True
    try:
        return int((row or [0])[0] or 0) > 0
    except Exception:
        return True


_DATE_FIELDS = ('date', 'start_time', 'deadline', 'when', 'end_date')


def _row_is_not_past(row, today) -> bool:
    """A row with no readable date counts as still coming.

    Deliberately generous: an undated closure is one we cannot prove has
    passed, and the fail-closed posture says an unprovable answer means
    stay quiet.
    """
    for field in _DATE_FIELDS:
        raw = row.get(field)
        if not raw:
            continue
        when = _as_day(str(raw)[:10])
        if when is None:
            continue
        return when >= today
    return True


def letter_has_upcoming_closures(parsed, children=None, school_name='',
                                 today_iso=None) -> bool:
    """True when the briefing being written already carries this school's
    upcoming days off.

    Pure — no database. Reads the 2.0 shapes (events, coming_up, action
    items, schedule changes). A first day of school on its own is NOT
    coverage: that is the whole defect. Anything already dated in the past
    is not coverage either, because a day off she cannot plan around is
    not a calendar.
    """
    parsed = parsed or {}
    today = _as_day(today_iso) or date.today()
    toks = _school_tokens(school_name)
    for c in children or []:
        toks |= _school_tokens(c.get('school'))
    buckets = (
        ('events', ('title', 'description')),
        ('coming_up', ('title', 'description')),
        ('action_items', ('task', 'title', 'description')),
        ('schedule_changes', ('title', 'change', 'description')),
    )
    for bucket, fields in buckets:
        for row in (parsed.get(bucket) or []):
            if not isinstance(row, dict):
                continue
            text = ' '.join((row.get(f) or '') for f in fields)
            if not is_school_closure_text(text, toks):
                continue
            if _row_is_not_past(row, today):
                return True
    return False


# ---------------------------------------------------------------------------
# Exactly-once claims (code_test_sends — no schema change)
# ---------------------------------------------------------------------------

def email_claim_key(user_id, school_key) -> str:
    return 'school-cal-ask:email:%s:%s' % (
        user_id or '', school_key or 'no-name')


def line_claim_key(user_id, school_key, show=1) -> str:
    """The key for ONE showing of the letter line.

    Showing 1 keeps the original key shape so a stamp already written in
    production still reads as the first showing. Every later showing adds
    its ordinal, which is how a repeat is counted without a schema change
    and how the cap stays enforceable after a restart.
    """
    base = 'school-cal-ask:line:%s:%s' % (user_id or '', school_key or 'no-name')
    try:
        n = int(show)
    except (TypeError, ValueError):
        n = 1
    return base if n <= 1 else '%s:show:%d' % (base, n)


def line_show_state(db, user_id, school_key):
    """(shows_so_far, first_show_at) for the letter line.

    One read over `code_test_sends`: the base key plus every `…:show:N`
    sibling. Fails CLOSED to (LINE_MAX_SHOWS, '') so an unreadable claim
    table goes quiet rather than repeating a line we cannot count.
    """
    base = line_claim_key(user_id, school_key, 1)
    if db is None or not user_id:
        return LINE_MAX_SHOWS, ''
    try:
        with db._connection() as conn:
            row = conn.execute(
                'SELECT COUNT(*), MIN(done_at) FROM code_test_sends '
                'WHERE send_key = ? OR send_key LIKE ?',
                (base, base + ':show:%')).fetchone()
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] line show-count read failed (skip): %s' % e)
        return LINE_MAX_SHOWS, ''
    try:
        shows = int((row or [0])[0] or 0)
        first = str((row[1] if row is not None and len(row) > 1 else '') or '')
    except Exception:                               # noqa: BLE001
        return LINE_MAX_SHOWS, ''
    return shows, first


def opened_a_briefing_since(db, user_id, since_ts) -> bool:
    """True when a briefing sent at or after `since_ts` has been opened.

    The open signal already exists: Resend's webhook stamps
    `digest_history.opened_at` (`database.record_email_event`), so this is
    a local read, not a new API call.

    **This is the one read here that fails to FALSE.** Everywhere else an
    unreadable answer means "stay quiet"; the founder's rule for this line
    is "repeat until we know customers see it", so a missing answer must
    not be mistaken for a read receipt. LINE_MAX_SHOWS is the bound.

    Every briefing sent after the first showing carried the line (that is
    what repeating means), so the send window is the right proxy for
    "a briefing that carried it".
    """
    if db is None or not user_id or not since_ts:
        return False
    try:
        with db._connection() as conn:
            row = conn.execute(
                'SELECT 1 FROM digest_history '
                'WHERE user_id = ? AND opened_at IS NOT NULL '
                'AND sent_at >= ? LIMIT 1',
                (user_id, since_ts)).fetchone()
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] open read failed (treat as not opened): %s' % e)
        return False
    return row is not None


def already_asked(db, key) -> bool:
    """Peek a claim WITHOUT spending it. Fails CLOSED to True."""
    if db is None or not key:
        return True
    try:
        fn = getattr(db, 'has_code_test_send', None)
        if not callable(fn):
            return True
        return bool(fn(key))
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] claim peek failed (skip): %s' % e)
        return True


def claim_ask(db, key, email) -> bool:
    """Spend the one chance. True only when THIS call won it. Fails
    CLOSED to False so an unwritable claim means no send."""
    if db is None or not key:
        return False
    try:
        return bool(db.claim_code_test_send(key, (email or key)))
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] claim failed (skip): %s' % e)
        return False


def release_ask(db, key) -> bool:
    """Give the chance back after a failed send, so a retry is honest."""
    if db is None or not key:
        return False
    try:
        fn = getattr(db, 'release_code_test_send', None)
        return bool(callable(fn) and fn(key))
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] claim release failed: %s' % e)
        return False


# ---------------------------------------------------------------------------
# The verdict
# ---------------------------------------------------------------------------

def _quiet_reason(db, user) -> str:
    """A reason this family should hear nothing from us right now.

    Unlike `digest_recovery._intentionally_quiet`, every check here fails
    CLOSED: an unreadable answer is a reason to stay quiet.
    """
    email = (user.get('email') or '').strip()
    if not user.get('is_active', 0):
        return 'account is off'
    if user.get('email_unsubscribed_at'):
        return 'unsubscribed from non-digest email'
    try:
        import digest_safety_gate as _dsg
        if _dsg.digests_paused() and not _dsg.is_exempt(email):
            return 'digests are paused'
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] pause read failed (skip): %s' % e)
        return 'could not read the pause switch'
    try:
        if db.is_paused(user['id']):
            return 'family is on a vacation pause'
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] vacation read failed (skip): %s' % e)
        return 'could not read the vacation pause'
    try:
        if db.digests_stopped(user['id']):
            return 'they stopped their digests'
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] stopped read failed (skip): %s' % e)
        return 'could not read whether digests are stopped'
    return ''


def _blank_verdict(user, surface) -> dict:
    return {'ask': False, 'skip': '', 'surface': surface,
            'school': '', 'school_key': '', 'school_source': '',
            'child': '', 'kids': [],
            'variant': 'generic', 'shows': 0,
            'user_id': (user or {}).get('id'),
            'email': ((user or {}).get('email') or '').strip().lower()}


def assess_all(db, user, today_iso, children=None, parsed=None,
               surface='email', ignore_claim=False, ignore_flag=False) -> list:
    """One verdict per SCHOOL, therefore per kid. Read-only, never raises.

    A family with two schools where one is covered and one is not gets two
    verdicts: the covered one skipped, the uncovered one asked about. The
    caller asks about ONE of them, so a family with two uncovered schools
    is never asked twice in one go.

    Family-level reasons to stay quiet (the flag, the pause, the season,
    a calendar she already handed us) short-circuit to a single verdict,
    because they are not about a school.
    """
    out = _blank_verdict(user, surface)
    if not user:
        out['skip'] = 'no account'
        return [out]
    try:
        if not ignore_flag:
            if surface == 'email' and not ask_email_enabled():
                out['skip'] = 'the email ask is switched off'
                return [out]
            if surface == 'letter' and not ask_line_enabled():
                out['skip'] = 'the letter line is switched off'
                return [out]

        quiet = _quiet_reason(db, user)
        if quiet:
            out['skip'] = quiet
            return [out]

        if not in_back_to_school_season(today_iso):
            out['skip'] = 'not back-to-school season'
            return [out]

        if children is None:
            try:
                children = db.get_user_children(user['id']) or []
            except Exception as e:                  # noqa: BLE001
                print('[school-ask] children read failed (skip): %s' % e)
                out['skip'] = 'could not read their kids'
                return [out]

        # Family-level, and deliberately so: she handed us a calendar, and
        # asking again after that is the nag this module exists to avoid.
        if already_handed_us_a_calendar(db, user['id'], today_iso):
            out['skip'] = 'they already sent or uploaded a calendar'
            return [out]

        verdicts = []
        for school in school_candidates(db, user['id'], children,
                                       today_iso=today_iso):
            verdicts.append(_assess_one(
                db, user, today_iso, children, parsed, surface,
                school, ignore_claim))
        return verdicts or [out]
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] assess failed (skip): %s' % e)
        out['ask'] = False
        out['skip'] = 'could not work it out'
        return [out]


def assess(db, user, today_iso, children=None, parsed=None,
           surface='email', ignore_claim=False, ignore_flag=False) -> dict:
    """The ONE school we would ask this family about right now.

    Returns a dict that always carries `ask` and, when False, a plain
    English `skip` naming the one reason. Never raises. See `assess_all`
    for the whole per-school picture, which is what the admin page shows.

    `ignore_flag` is for the admin preview ONLY, so Alix can see both
    surfaces without flipping anything. It skips the flag test and
    nothing else: every real reason to stay quiet still applies, and
    nothing is stamped or sent from an assessment.
    """
    verdicts = assess_all(db, user, today_iso, children=children,
                          parsed=parsed, surface=surface,
                          ignore_claim=ignore_claim, ignore_flag=ignore_flag)
    for verdict in verdicts:
        if verdict.get('ask'):
            return verdict
    return verdicts[0] if verdicts else _blank_verdict(user, surface)


def _assess_one(db, user, today_iso, children, parsed, surface,
                school, ignore_claim) -> dict:
    """Should we ask about THIS ONE school? Never raises."""
    out = _blank_verdict(user, surface)
    try:
        # No school name is not a skip: it picks the generic variant of
        # the copy (founder 2026-08-31 asked for a version for "any user
        # where we're missing school calendar days").
        school_name = (school or {}).get('name') or ''
        school_key = (school or {}).get('key') or ''
        out['school'] = school_name
        out['school_key'] = school_key
        out['school_source'] = (school or {}).get('source') or ''
        out['child'] = (school or {}).get('child') or ''
        out['kids'] = list((school or {}).get('kids') or [])
        out['variant'] = 'named' if school_name else 'generic'

        if stored_calendar(db, user['id'], school_key, today_iso):
            out['skip'] = 'we already hold their days off for that school'
            return out
        if letter_has_upcoming_closures(parsed, children, school_name,
                                        today_iso):
            out['skip'] = 'their briefing already carries upcoming days off'
            return out

        if surface == 'email':
            # The email is exactly-once, forever.
            key = email_claim_key(user['id'], school_key)
            out['claim_key'] = key
            if not ignore_claim and already_asked(db, key):
                out['skip'] = 'we already asked them once'
                return out
        else:
            # The line repeats until a briefing carrying it is opened,
            # then never again. Capped so a family who never opens
            # anything is not nagged all season.
            shows, first_show = line_show_state(db, user['id'], school_key)
            out['shows'] = shows
            if not ignore_claim:
                if shows >= LINE_MAX_SHOWS:
                    out['skip'] = (
                        'the line has been in %d briefings and we stopped'
                        % LINE_MAX_SHOWS)
                    return out
                if shows and opened_a_briefing_since(db, user['id'],
                                                    first_show):
                    out['skip'] = 'they opened a briefing that carried it'
                    return out
            out['claim_key'] = line_claim_key(
                user['id'], school_key, shows + 1)

        out['ask'] = True
        return out
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] assess failed (skip): %s' % e)
        out['ask'] = False
        out['skip'] = 'could not work it out'
        return out


# ---------------------------------------------------------------------------
# Copy
# ---------------------------------------------------------------------------

def possessive(name) -> str:
    n = re.sub(r'^The\s+', '', (name or '').strip(), flags=re.I)
    if not n:
        return "your school's"
    return n + "'" if n.endswith('s') else n + "'s"


def ask_sentence(school_name, child_name='') -> str:
    """The letter line. One sentence, deterministic, never model-written.

    FOUNDER-LOCKED WORDING. Her sentence is preserved word for word and in
    order. The only addition is a two-word slot, `for <Child>`, between
    "calendar" and "yet", and it renders ONLY when we know exactly which
    kid that school belongs to. Without a child it is byte-identical to
    the sentence she approved.

    The slot exists because the ask is now per school: Allison Rothbart
    can already see Brownstone's days off in her letter, so a line that
    says only "we don't have your school's calendar" reads as broken
    software. Naming the school and the kid is what makes it read true.
    Two siblings at one school render no child, because naming one of
    them would be naming the wrong one half the time.

    Two hand-offs, and save@dailynest.io is not one of them: that address
    receives nothing (inbound was never wired at DNS or Resend), so the
    ask is upload it or reply, and a reply reaches a human because every
    send carries Reply-To hi@dailynest.io.

    No em-dashes and no `&mdash;`: house rule, they read as AI-written to
    this audience.
    """
    kid = ' '.join((child_name or '').split())
    for_kid = (' for %s' % kid) if kid else ''
    return (
        "We don't have %s calendar%s yet, so first day and days off may be "
        "missing. Upload it here, or reply to your briefing with it "
        "attached." % (possessive(school_name), for_kid)
    )


def ask_lines_with_claim(db, user_id, today_iso, children=None, parsed=None,
                         user=None, preview=False):
    """(lines, claim_key, verdict) for the top of a Digest 2.0 letter.

    NEVER stamps. The caller stamps only after the sentence has actually
    been rendered into the letter, by handing the claim key back to
    `spend_claim`. Stamping while the line is suppressed spends the
    family's one chance forever, which is the failure CLAUDE.md warns
    about and the reason these two steps are separate.

    preview=True renders the sentence for the admin preview even with the
    flag off, and still never stamps.
    """
    empty = ([], '', {})
    if db is None or not user_id:
        return empty
    try:
        if user is None:
            user = db.get_user(user_id)
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] user read failed (skip): %s' % e)
        return empty
    # A preview may show the sentence past the FLAG, but never past a real
    # reason to stay quiet (already asked, paused, already have the dates).
    verdict = assess(db, user, today_iso, children=children, parsed=parsed,
                     surface='letter', ignore_flag=bool(preview))
    if not verdict.get('ask'):
        return ([], '', verdict)
    # No school name is fine: the sentence says "your school's calendar".
    # One school per letter, even when two are uncovered.
    return ([ask_sentence(verdict.get('school'), verdict.get('child'))],
            verdict.get('claim_key') or '', verdict)


def ask_lines(db, user_id, today_iso, children=None, parsed=None,
              user=None, preview=False) -> list:
    """Just the sentences. See `ask_lines_with_claim`."""
    return ask_lines_with_claim(
        db, user_id, today_iso, children=children, parsed=parsed,
        user=user, preview=preview)[0]


def spend_claim(db, claim_key, email='') -> bool:
    """Mark one showing as spent. Call this ONLY once the sentence is in
    the rendered letter (or the email really went out)."""
    if not claim_key:
        return False
    return claim_ask(db, claim_key, email)


def build_ask_email(first_name, school_name='', kid_names=None,
                    child_name=''):
    """(subject, html, text) for the one-time ask. Brand shell reused from
    email_service; nothing new is hand-rolled here.

    A school name selects the founder-signed variant that names it. No
    name selects the generic variant signed by the DailyNest team.

    `child_name` fills the ONE name slot the founder's copy already has,
    the generic variant's "your child's school calendar". The named
    variant is left exactly as she wrote it: it already names the school,
    and there is nowhere in those sentences a kid's name can go without
    rewriting one of them.
    """
    from email_service import build_school_calendar_ask_email
    return build_school_calendar_ask_email(
        first_name, school_name, kid_names=kid_names,
        child_name=child_name, upload_link=upload_url())
