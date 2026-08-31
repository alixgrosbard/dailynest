"""Ask a parent for her school's calendar when we cannot get it ourselves.

Anchor (founder decision, 2026-08-31): Danielle Aaron's daughter Mila is at
Packer Collegiate. We DID read her "26-27 Packer Calendar" email on
2026-08-14 and all three items it produced said "log in to the Packer
website to view the full 26-27 school calendar." Zero events, zero dates.
There was nothing to extract. Some schools publish the year only behind a
parent portal, so no amount of better reading gets first day out of that
inbox.

A parent can already hand us the calendar two ways: forward it to
save@dailynest.io (`forward_in.py`) or upload the PDF at /upload
(`web_server.upload_calendar`). **Nobody ever asks her.** This module owns
both asks:

  (A) `assess()` + `build_ask_email()` — one email to a family whose school
      we can name but whose opening day we do not have.
  (B) `ask_lines()` — one line in the Digest 2.0 letter itself, same
      once-per-user-per-school shape as the Gap D assurance line in
      `school_calendar.assurance_lines`.

Two flags, both default OFF, both read at call time
(`SCHOOL_CALENDAR_ASK_EMAIL`, `SCHOOL_CALENDAR_ASK_LINE`). OFF is
byte-identical: nothing here is imported on a send path unless the flag
that owns the surface is on.

Exactly-once lives in `code_test_sends` via the existing claim helpers
(`claim_code_test_send` / `has_code_test_send`), so there is no schema
change. Two independent keys per family per school — the email ask and the
letter line are different asks and neither spends the other's chance.

**Every read fails CLOSED.** An unreadable answer counts as "already
handled", so a database hiccup can never turn into an email a parent did
not need. The one thing worse than never asking is asking a family we had
no business asking.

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

# How many distinct scanned emails from one school-shaped domain before we
# are willing to NAME that school in copy. Naming the wrong school is the
# failure that matters here, so this is deliberately not 1.
MAIL_SCHOOL_MIN_EMAILS = 3
MAIL_LOOKBACK_DAYS = 365
MAIL_SENDER_SCAN_CAP = 4000

# A school-start row. Narrower than school_items_gap.SCHOOLISH_RE on
# purpose: picture day and a snow day are school items but they are not
# the opening-day information this ask exists to collect.
SCHOOL_START_RE = re.compile(
    r'\bfirst day of (?:school|classes|pre-?k|kindergarten'
    r'|\d{1,2}(?:st|nd|rd|th)\s+grade)\b'
    r'|\bfirst day\b.{0,24}\b(?:school|classes|kindergarten|pre-?k)\b'
    r'|\bfirst day (?:at|back)\b'
    r'|\bphase[\s-]*ins?\b'
    r'|\bstaggered start\b'
    r'|\bschool (?:year )?(?:starts?|begins?|reopens?)\b'
    r'|\bopening day\b'
    r'|\b(?:new[\s-]?student|student|kindergarten|pre-?k)\s+orientation\b'
    r'|\borientation day\b'
    r'|\bmeet the teacher\b'
    r'|\bback[\s-]to[\s-]school night\b'
    r'|\bcurriculum night\b',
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

    SUNSET: same as the email flag. Retire once ON two clean weeks; the
    line then becomes part of the standing 2.0 header alongside the
    school-calendar assurance sentence."""
    return _truthy(os.environ.get('SCHOOL_CALENDAR_ASK_LINE'))


def forward_in_address() -> str:
    return os.environ.get('FORWARD_IN_ADDRESS', 'save@dailynest.io')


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
    """Real school names typed by the parent, deduped by canonical key."""
    kid_names = [(c.get('name') or '') for c in (children or [])]
    out, seen = [], set()
    for c in children or []:
        raw = (c.get('school') or '').strip().strip(' ,;|/')
        if not raw or _is_junk_school(raw, kid_names):
            continue
        key = _school_key(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({'name': raw, 'key': key, 'source': 'roster',
                    'child': (c.get('name') or '').strip()})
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


def mail_school(db, user_id, today_iso=None) -> dict | None:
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
    return {'name': name, 'key': key, 'source': 'mail', 'child': '',
            'evidence_emails': n}


def named_school(db, user_id, children, today_iso=None) -> dict | None:
    """The one school this ask is about. Roster first (she typed it), then
    her own mail. None when we cannot name a school, which is always a
    skip: copy that says "your school" instead of "Packer" is exactly the
    vague nudge this build is not."""
    schools = roster_schools(children)
    if schools:
        return schools[0]
    return mail_school(db, user_id, today_iso=today_iso)


# ---------------------------------------------------------------------------
# Do we already have their school dates?
# ---------------------------------------------------------------------------

def _is_school_start_text(text, school_tokens=()) -> bool:
    t = (text or '').strip()
    if not t:
        return False
    if SCHOOL_START_RE.search(t):
        return True
    try:
        from oneshot_digest import _is_first_last_day_of_school
        if _is_first_last_day_of_school(t):
            return True
    except Exception:
        pass
    # "First Day at Sacred Heart (SH91)" — the words say first day and the
    # school's own name stands in for "of school".
    if re.search(r'\b(?:first|last)\s+day\b', t, re.I):
        low = t.lower()
        for tok in school_tokens or ():
            if len(tok) >= 3 and re.search(r'\b%s\b' % re.escape(tok), low):
                return True
    return False


def _school_tokens(name):
    try:
        import school_items_gap as _gap
        return set(_gap.school_tokens(name))
    except Exception:
        return set()


def stored_school_start(db, user_id, today_iso, school_name='') -> bool:
    """True when a school-start row is already on file for this family.

    Fails CLOSED to True: if we cannot read her rows we assume she has
    the date and say nothing.
    """
    if db is None or not user_id:
        return True
    start, end = school_year_window(today_iso)
    toks = _school_tokens(school_name)
    try:
        with db._connection() as conn:
            ev = conn.execute(
                'SELECT title, start_time FROM pending_events '
                'WHERE user_id = ? AND dismissed_at IS NULL '
                'AND (start_time IS NULL OR start_time >= ?) '
                'LIMIT 2000', (user_id, start)).fetchall()
            ac = conn.execute(
                'SELECT task, deadline FROM action_items '
                'WHERE user_id = ? AND dismissed_at IS NULL '
                'LIMIT 2000', (user_id,)).fetchall()
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] stored-row read failed (skip): %s' % e)
        return True
    for row in list(ev or []) + list(ac or []):
        text = row[0] if not isinstance(row, dict) else (
            row.get('title') or row.get('task'))
        when = str((row[1] if not isinstance(row, dict) else '') or '')[:10]
        if when and when > end:
            continue
        if _is_school_start_text(text, toks):
            return True
    return False


def stored_calendar(db, user_id, school_key='') -> bool:
    """True when we already hold an active calendar for a school of
    theirs. Fails CLOSED to True."""
    if db is None or not user_id:
        return True
    try:
        cals = db.list_school_calendars_for_user(user_id) or []
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] calendar read failed (skip): %s' % e)
        return True
    for cal in cals:
        if (cal.get('status') or '') == 'active':
            return True
    if not school_key:
        return False
    try:
        cal = db.get_school_calendar_by_key(school_key)
    except Exception as e:                          # noqa: BLE001
        print('[school-ask] calendar key read failed (skip): %s' % e)
        return True
    return bool(cal and (cal.get('status') or '') == 'active')


def already_handed_us_a_calendar(db, user_id, today_iso=None) -> bool:
    """True when she has already uploaded a calendar or forwarded one to
    save@. Asking after that is the nag. Fails CLOSED to True."""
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


def letter_has_school_start(parsed, children=None, school_name='') -> bool:
    """True when the letter being written already names opening day.

    Pure — no database. Reads the 2.0 shapes (events, coming_up, action
    items, schedule changes) plus the published-calendar marker the
    school-calendar spine stamps on rows it recovered.
    """
    parsed = parsed or {}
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
            if row.get('_school_calendar') or row.get('source') == 'school_calendar':
                return True
            text = ' '.join((row.get(f) or '') for f in fields)
            if _is_school_start_text(text, toks):
                return True
    return False


# ---------------------------------------------------------------------------
# Exactly-once claims (code_test_sends — no schema change)
# ---------------------------------------------------------------------------

def email_claim_key(user_id, school_key) -> str:
    return 'school-cal-ask:email:%s:%s' % (user_id or '', school_key or '')


def line_claim_key(user_id, school_key) -> str:
    return 'school-cal-ask:line:%s:%s' % (user_id or '', school_key or '')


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


def assess(db, user, today_iso, children=None, parsed=None,
           surface='email', ignore_claim=False, ignore_flag=False) -> dict:
    """Should we ask THIS family for THIS school's calendar? Read-only.

    Returns a dict that always carries `ask` and, when False, a plain
    English `skip` naming the one reason. Never raises.

    `ignore_flag` is for the admin preview ONLY, so Alix can see both
    surfaces without flipping anything. It skips the flag test and
    nothing else: every real reason to stay quiet still applies, and
    nothing is stamped or sent from an assessment.
    """
    out = {'ask': False, 'skip': '', 'surface': surface,
           'school': '', 'school_key': '', 'school_source': '',
           'user_id': (user or {}).get('id'),
           'email': ((user or {}).get('email') or '').strip().lower()}
    if not user:
        out['skip'] = 'no account'
        return out
    try:
        if not ignore_flag:
            if surface == 'email' and not ask_email_enabled():
                out['skip'] = 'the email ask is switched off'
                return out
            if surface == 'letter' and not ask_line_enabled():
                out['skip'] = 'the letter line is switched off'
                return out

        quiet = _quiet_reason(db, user)
        if quiet:
            out['skip'] = quiet
            return out

        if not in_back_to_school_season(today_iso):
            out['skip'] = 'not back-to-school season'
            return out

        if children is None:
            try:
                children = db.get_user_children(user['id']) or []
            except Exception as e:                  # noqa: BLE001
                print('[school-ask] children read failed (skip): %s' % e)
                out['skip'] = 'could not read their kids'
                return out

        school = named_school(db, user['id'], children, today_iso=today_iso)
        if not school:
            out['skip'] = 'we cannot name their school'
            return out
        out['school'] = school['name']
        out['school_key'] = school['key']
        out['school_source'] = school['source']

        if stored_calendar(db, user['id'], school['key']):
            out['skip'] = 'we already hold a calendar for their school'
            return out
        if already_handed_us_a_calendar(db, user['id'], today_iso):
            out['skip'] = 'they already sent or uploaded a calendar'
            return out
        if letter_has_school_start(parsed, children, school['name']):
            out['skip'] = 'the letter already names opening day'
            return out
        if stored_school_start(db, user['id'], today_iso, school['name']):
            out['skip'] = 'they already have an opening-day date on file'
            return out

        key = (email_claim_key if surface == 'email' else line_claim_key)(
            user['id'], school['key'])
        out['claim_key'] = key
        if not ignore_claim and already_asked(db, key):
            out['skip'] = 'we already asked them once'
            return out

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


def ask_sentence(school_name) -> str:
    """The letter line. One sentence, deterministic, never model-written.

    No em-dashes and no `&mdash;`: house rule, they read as AI-written to
    this audience.
    """
    return (
        "We don't have %s calendar yet, so first day and days off aren't "
        "in here. Forward it to %s or upload it and we'll add every date."
        % (possessive(school_name), forward_in_address())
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
    if not verdict.get('ask') or not verdict.get('school'):
        return ([], '', verdict)
    return ([ask_sentence(verdict['school'])],
            verdict.get('claim_key') or '', verdict)


def ask_lines(db, user_id, today_iso, children=None, parsed=None,
              user=None, preview=False) -> list:
    """Just the sentences. See `ask_lines_with_claim`."""
    return ask_lines_with_claim(
        db, user_id, today_iso, children=children, parsed=parsed,
        user=user, preview=preview)[0]


def spend_claim(db, claim_key, email='') -> bool:
    """Mark an ask as spent. Call this ONLY once the sentence is in the
    rendered letter (or the email really went out)."""
    if not claim_key:
        return False
    return claim_ask(db, claim_key, email)


def build_ask_email(first_name, school_name, kid_names=None):
    """(subject, html, text) for the one-time ask. Brand shell reused from
    email_service; nothing new is hand-rolled here."""
    from email_service import build_school_calendar_ask_email
    return build_school_calendar_ask_email(
        first_name, school_name, kid_names=kid_names,
        forward_address=forward_in_address(), upload_link=upload_url())
