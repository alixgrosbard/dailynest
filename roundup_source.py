"""Another app's daily round-up of her mail is not a source of record.

Alix 2026-08-26, on a row in her own 8:16am letter: "this is wrong. it
is made up. the last day of camp was last week and I don't know where
you would have gotten this sept 4 date."

    FRI, SEP 4
    Ramapo Country Day Camp: last day          [Jack]
    + Calendar

That row's "See email" link resolves to Gmail `1a0394d6f9da83b0`.
Pulled from her mailbox, the message is:

    From:    alixgrosbard+cc@gmail.com
    To:      alixgrosbard@gmail.com
    Subject: 💌 Your Day Ahead 08/25/2026
    Labels:  SENT, INBOX
    Footer:  "CC is an experimental AI productivity agent and can make
              mistakes, so double-check it. For support/feedback,
              contact labs-cc-support@google.com"

So `+cc` is not a DailyNest channel. It is **Google Labs "CC"**, a
third-party AI assistant she connected to Gmail, which writes her a
daily brief of her own mailbox and sends it from a plus-alias of her
own address. Our own deliberate hand-off channels are `save@` forwards
(`forward_in.py`) and the SMS number; both are `user_submitted` and
neither is a plus-alias. Nothing here may touch them.

WHY THIS CLASS IS UNIQUELY DANGEROUS

1. It packs the whole day into one body. That message carried ~35
   independent items across Dr. Klein, Fiverr, Amazon, Zara, Manus AI,
   an Oregon health webinar, a Texas staff training, three kid camps
   and a synagogue. A model pairing a thing with a date has maximum
   opportunity to cross-wire, and it did: the END language came from
   "Jack: Basketball League season ends today" and "Lucie & Jack:
   Summer session ends for NYC Elite Gymnastics", the DATE came from
   "ECFS: Submit mandatory Parent ID photos by Fri, Sep 4", and the
   CAMP NAME came from `children.camp`. The word "Ramapo" appears in
   that email zero times.

2. It is DERIVATIVE, and that is measured, not assumed. The body cites
   24 distinct source threads by Gmail thread id. 23 resolve (one is
   permission-denied); every one is a message in her own mailbox, and
   22 of the 23 are inside the 30-day window we already fetch. So a
   round-up adds no source. It re-states mail we read ourselves, one
   remove further from the words.

3. Six of those 24 citations are `digest@dailynest.io` — our own
   letters. `_fetch_window_emails` skips senders containing
   "dailynest" precisely to stop that feedback loop, and a round-up
   launders our own output straight back past the guard.

4. It is not one row. Reading the HTML Resend actually sent her at
   8:15am (id `139696e4`), SIX of the 16 sourced rows in that letter
   cite `1a0394d6f9da83b0`, and prod logs show the same source-fold
   grouping 4 rows onto 2026-09-10 and 3 onto 2026-09-14. Worse, on
   FOUR of those six the round-up never mentions the row's subject
   anywhere: Ramapo, chess lessons, Mattheo's birthday, Rising
   Ballers. Only baseball practice and the Sunday Club League are
   named in it. So the citation is often not even about the row it is
   attached to — either the row was minted from the email's other
   items, or the row is real and the attribution is simply wrong. The
   guard is right under both readings, and the corroboration pass
   below is what keeps the second kind of row's date.

WHAT THIS DOES

A dated row whose only cited source is a round-up loses its DATE and
keeps its row. Undate, never hide — the same action and precedent as
`camp_milestone_evidence`, `camp_week_stale`, `titled_date_stale` and
`COMMUNITY_NEWS_DEADLINE_GUARD`. A dateless line is honest; a Friday
one tap from her real calendar is not.

It is upstream of `camp_milestone_evidence` and the general case of
it: that module asks whether a camp last-day row's email names that
camp, this one asks whether the citing email is allowed to mint a date
at all. Both emit `undate`, so they agree on the anchor row and
neither has to know about the other. Shared plumbing is imported, not
re-implemented (`camp_milestone_evidence.source_text_index` /
`cited_source_id`, `date_provenance.states_date_explicitly`).

CORROBORATION IS AN ESCAPE HATCH, NOT THE MECHANISM

Before undating, we look for an ORIGINAL (non-round-up) email in the
same window that states this exact date and names the row's own
distinctive words. If one does, the date is real and the row is left
alone — the model just cited the wrong messenger. That is where "a
round-up may corroborate but not originate" lives, and it can only
ever reduce what this guard touches. It saves the true case: the
Sep 14 Lucie & Jennie playdate in the same body came from Jennie's
own emails, sent the same day, and keeps its date.

DETECTION IS ABOUT SHAPE, NOT ONE ADDRESS

Other families get this mail too. On 2026-08-26 the scanner logged
`Excluded own email: from='Lesnick Family Digest <tlesnick@gmail.com>'
subject='☾ School Digest — Tuesday Aug 25 ...' reason=sent_label` for
a different household. Motion, Reclaim, Shortwave and "Daily Brief"
products all send the same animal. So a round-up is recognised by:

  MACHINE  a recurring brief subject carrying a rolling date, or an
           assistant marker (an AI "can make mistakes" disclaimer, a
           known assistant vendor)
  SHAPE    many independent labelled items, or repeated links back
           into the parent's OWN mailbox

and a round-up needs one of each. The self-alias sender alone is only
enough when BOTH shape signals fire, because an email from your own
address is also what a deliberate forward looks like.

Kept conservative on purpose, because a false positive here quietly
demotes a real source. Three hard exemptions are checked first and any
one of them ends the question:

  * A forward (`Fwd:`/`FW:`) or an item she texted / sent to `save@`.
    That is the channel she chose, and `SMS_DEDICATED_EXTRACTION_PROMPT`
    exists because deliberate submissions get MORE trust, not less.
  * A school / activity comms platform (ParentSquare, Remind,
    Konstella, ClassDojo, CampMinder, iClassPro...). Their digests
    look multi-item but are PRIMARY delivery — the school's message
    arrives that way and nowhere else. Real example the same morning:
    "Aug 24, 2026 Digest: 1 new message from South Salem Elementary".
  * Our own sends.

WHY 1.0 NEVER HAD THIS BUG

`smart_scanner._exclude_own_emails` drops a SENT/self-sender email
unless its subject starts `Fwd:`, and that message is labelled SENT
with no Fwd: prefix — 1.0 would have excluded it as `self_sender`.
2.0's `_fetch_window_emails` deliberately skips the scanner's
classification (the one call decides what matters) and only filters
senders containing "dailynest", so the round-up walks in. This module
is the 2.0-shaped answer, narrower than the 1.0 exclusion: the letter
may still READ the round-up, it just may not date a row from it.
"""
import os
import re

# A round-up needs at least this many DISTINCT labelled items before its
# body counts as a multi-item fan-out. The anchor message has ~17
# ("Playdate:", "Medical:", "Amazon:", "ECFS:", "Zara:", "Jack:" ...).
# A school newsletter with day-of-week or section headings can reach 6,
# which is why fan-out alone never condemns anything.
MIN_FANOUT_ITEMS = 6

# Repeated links back into the parent's own mailbox. A school does not
# link you to your own inbox; an assistant summarising it does nothing
# else. The anchor message has 37.
MIN_MAILBOX_BACKLINKS = 3

# Corroboration used to live here and needed TWO matching title words.
# It now lives in `roundup_corroboration`, searches the whole mailbox
# (Trash and Spam included) instead of the letter's window, and needs
# only ONE word. The threshold moved DOWN on purpose: a stricter test
# for keeping a date is a looser test for deleting one, and this side of
# the trade has to be generous (Alix, 2026-08-26 — "we need to be very
# careful to make sure we're not deleting a date that is buried
# somewhere, even if trash").

# Calendar and programme furniture. Every row has some; none of it
# identifies WHICH thing the row is about, so it is subtracted before
# asking whether the cited email named this row at all. Without the
# subtraction "Ramapo Country Day Camp" reads as named on the strength
# of "camp" and "day", which the anchor round-up says constantly.
_GENERIC_ROW_TOKENS = frozenset({
    'camp', 'camps', 'class', 'classes', 'club', 'league', 'season',
    'seasons', 'session', 'sessions', 'program', 'programs', 'programme',
    'practice', 'practices', 'lesson', 'lessons', 'game', 'games',
    'party', 'birthday', 'playdate', 'meeting', 'event', 'events',
    'begin', 'begins', 'start', 'starts', 'starting', 'ends', 'ending',
    'last', 'first', 'final', 'summer', 'fall', 'winter', 'spring',
    'autumn', 'weekly', 'daily', 'monthly', 'annual', 'morning',
    'afternoon', 'evening', 'night', 'today', 'tomorrow', 'week',
    'weekend', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday',
    'saturday', 'sunday', 'school', 'grade', 'family', 'families',
    'parent', 'parents', 'kids', 'child', 'children', 'after',
    'school-year', 'registration', 'register', 'signup', 'form',
    'forms', 'deadline', 'reminder', 'update', 'updates',
})

# Recurring personal-brief titles. Deliberately excludes a bare
# "digest" / "newsletter", which is what school platforms call primary
# delivery ("Aug 24, 2026 Digest: 1 new message from ...").
_BRIEF_TITLE_RE = re.compile(
    r'(?i)\b('
    r'your day ahead|day ahead|'
    r'daily brief(?:ing)?|your daily brief|'
    r'morning brief(?:ing)?|evening brief(?:ing)?|'
    r'day at a glance|today at a glance|'
    r'daily (?:agenda|rundown|round[\s-]?up|summary|recap)|'
    r'your agenda for'
    r')\b'
)

# The rolling part: a brief subject re-uses one title every day and
# tells them apart with a date. A one-off subject is not this class.
_ROLLING_DATE_RE = re.compile(
    r'(?i)\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b'
    r'|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+'
    r'\d{1,2}\b'
    r'|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b'
)

# An assistant marker comes in two shapes, and mixing them up is what
# demotes real school mail (2026-08-31).
#
# A FINGERPRINT is language only an assistant's own output carries: the
# "can make mistakes" disclaimer every one of them ships, or a vendor's
# support address in a footer. The anchor round-up carried
# `labs-cc-support@google.com` in its BODY and was sent from a plus-alias
# of the parent's own address, so a fingerprint has to be readable
# anywhere in the message. A school would never write these words.
#
# A bare product DOMAIN is not that. "Sign up at fambot.com", "we use
# Shortwave" is ordinary prose, and a school newsletter with six section
# headings already clears the fan-out bar on its own (MIN_FANOUT_ITEMS
# is 6, and see its note). Fingerprint-in-text plus fan-out-of-six was
# condemning real newsletters, which is the false positive this whole
# module says it is built to avoid. So a bare vendor domain only counts
# when it is who the mail is FROM.
#
# Vendor-neutral phrases come first on purpose: they are what makes this
# generalise past the products we happen to have seen.
_ASSISTANT_FINGERPRINT_RE = re.compile(
    r'(?i)('
    r'can make mistakes|double[\s-]?check it|'
    r'experimental ai|ai (?:productivity )?(?:agent|assistant)|'
    r'ai[\s-]generated|generated by ai|'
    r'labs-cc-support@google\.com|cc - google labs'
    r')'
)

# A vendor domain, after any non-domain character. The first cut required
# start / @ / . / space / <, which missed the footer that actually appears
# on a relayed digest: `https://fambot.com` has `/` before the name.
# Lookbehind keeps `notfambot.com` out and still matches From headers,
# `www.fambot.com`, and a bare `fambot.com` in prose.
_ASSISTANT_VENDOR_DOMAIN_RE = re.compile(
    r'(?i)(?<![A-Za-z0-9-])('
    r'usemotion\.com|reclaim\.ai|shortwave\.com|sunsama\.com|'
    r'superhuman\.com|mem\.ai|spoke\.ai|friday\.app|fambot\.com'
    r')'
)


def _assistant_marker(text, sender):
    """STRONG: a fingerprint anywhere, or a vendor domain in the From
    header. Either one names the author."""
    return bool(_ASSISTANT_FINGERPRINT_RE.search(text or '')
                or _ASSISTANT_FINGERPRINT_RE.search(sender or '')
                or _ASSISTANT_VENDOR_DOMAIN_RE.search(sender or ''))


def _vendor_mention(text, sender):
    """WEAK: a vendor domain in the BODY and not in the From header.

    Ambiguous authorship, exactly like `self_alias`: it is what a
    vendor's own footer link looks like when the digest is relayed from
    some other address, AND what a school writes when it recommends a
    tool. So it is scored the same way the module already scores
    `self_alias` -- it only counts when BOTH shape signals fire. A
    school newsletter clears fan-out on section headings alone and never
    links you back into your own mailbox, so it stays primary."""
    if _ASSISTANT_VENDOR_DOMAIN_RE.search(sender or ''):
        return False
    return bool(_ASSISTANT_VENDOR_DOMAIN_RE.search(text or ''))


# "Label: sentence" items, one per line. Bounded to 1-4 capitalised
# words so a whole sentence containing a colon is not read as a label.
#
# Matched against MARKDOWN, because that is what the pipeline actually
# hands us: gmail_client._extract_body prefers the richer part and runs
# the HTML through html2text, so the anchor message arrives as
# "    * **ECFS:** Submit mandatory Parent ID photos by Fri, Sep 4 ...".
# The plain-text part of that same message is the literal string "...",
# so reading raw text alone would see zero items. `_normalize` strips
# the bullets and emphasis first; get that wrong and the fan-out signal
# silently reads 0 on every real round-up.
_WORD = r'[A-Z][A-Za-z0-9&\'’.\-]{1,24}'
_LABELLED_ITEM_RE = re.compile(
    r'^[\s>*+•·▪\-–—]*'
    r'(' + _WORD + r'(?:\s+' + _WORD + r'){0,3})'
    r':\s',
    re.MULTILINE
)

# Markdown emphasis and link syntax, dropped before the item scan.
_MD_EMPHASIS_RE = re.compile(r'\*\*|__|(?<![A-Za-z0-9])\*(?![\s*])')
_MD_LINK_RE = re.compile(r'\[([^\]]{0,120})\]\((?:[^)]*)\)')

_MAILBOX_LINK_RE = re.compile(
    r'(?i)mail\.google\.com|gmail\.app\.goo\.gl|'
    r'outlook\.(?:office|live)\.com/mail|mail\.yahoo\.com|'
    r'\bview email\b|\bsource email\b|\bview message\b|\bopen in gmail\b'
)

_FWD_SUBJECT_RE = re.compile(
    r'^\s*(?:re\s*:\s*)?(?:fwd?|fw)\s*:', re.IGNORECASE)

# Provenance prefixes for content the parent handed us on purpose
# (forward_in.FWD_PREFIX, and the SMS webhook's sms-<MessageSid>).
_SUBMITTED_ID_PREFIXES = ('fwd-', 'sms-')

# School / activity comms platforms, where a multi-item digest IS the
# school's message and not a copy of one. Read from sender_utils so
# there is one list of multi-tenant platforms, plus the school-comms
# names that list does not carry.
_EXTRA_PRIMARY_PLATFORMS = (
    'parentsquare.com', 'konstella.com', 'bloomz.net',
    'talkingpoints.org', 'classtag.com', 'band.us',
    'myschoolanywhere.com', 'schoology.com', 'blackbaud.com',
    'veracross.com', 'finalsite.com', 'smore.com',
)


def guard_enabled():
    """ROUNDUP_NOT_A_SOURCE (default OFF). A dated row whose only cited
    source is another app's daily round-up of her own mail loses its
    date and keeps its row — the Sep 4 "Ramapo Country Day Camp: last
    day" that came from a Google Labs CC brief which never says Ramapo
    (Alix 2026-08-26). OFF is byte-identical but still scans and logs
    what it would have done, so the flip is a read and not a guess.
    Read at call time so a Render flip needs no redeploy. SUNSET:
    retire (make unconditional, delete the flag) once ON two clean
    weeks with no real dated row losing its date to a round-up
    verdict — a parent asking where a date went means the shape test
    is too wide, not that the flag is wrong."""
    raw = (os.environ.get('ROUNDUP_NOT_A_SOURCE') or '')
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


# Row allowance when ROUNDUP_NEVER_EVIDENCE is on and every candidate is
# eligible, not just the unnamed ones. Rows are the cheap axis --
# MAX_HYDRATIONS (60) still bounds the real Gmail cost for the whole run --
# so this is sized to cover a busy round-up rather than to save money.
MAX_ROWS_NEVER_EVIDENCE = 40


def never_evidence_enabled():
    """ROUNDUP_NEVER_EVIDENCE (default OFF, chained to
    ROUNDUP_NOT_A_SOURCE). A machine-written round-up is never primary
    evidence — not "unless it names the thing." The 2026-08-27 Theme
    Day was a confident named claim; the old unnamed-only undate let
    it through. ON: a round-up-only row also loses its kid pill
    (blank, never guess). A parent forwarding one to save@ is still
    exempt (`is_submitted_by_parent`). OFF with the parent ON is the
    2026-08-26 ship, byte-identical. SUNSET: retire into the parent
    (make the named class and the blank-kid the only path) once ON
    two clean weeks with no real dated row losing its date, or keep
    as a never-strip-named kill switch."""
    raw = (os.environ.get('ROUNDUP_NEVER_EVIDENCE') or '')
    return (guard_enabled()
            and raw.strip().lower() in ('1', 'true', 'yes', 'on'))


def _text_of(email):
    """Everything the shape test may read: subject, body, and the raw
    HTML when we kept it (the anchor message's plain-text part is a
    literal '...' — its items only exist in the HTML).

    Joined with newlines, not spaces, so a first line stays a first
    line — the item scan is line-anchored.
    """
    if not isinstance(email, dict):
        return ''
    return '\n'.join(str(email.get(k) or '') for k in (
        'subject', 'body', 'snippet', 'raw_html', 'html'))


def _normalize(text):
    """Markdown emphasis and link syntax out, line structure kept, so
    "    * **ECFS:** Submit ..." reads as the item "ECFS:" that it is."""
    t = _MD_LINK_RE.sub(r'\1', str(text or ''))
    t = _MD_EMPHASIS_RE.sub('', t)
    # html2text writes "**Label:**", so the colon lands inside the
    # emphasis and a bare strip leaves "Label:" — but a label written
    # "**Label**:" leaves "Label :". Close that gap.
    return re.sub(r'\s+:', ':', t)


def _norm_addr(value):
    """Bare lowercase address out of a possibly display-formatted From,
    plus-tag stripped. Same normalization as
    smart_scanner.SmartScanner._normalize_email, which is how
    `alixgrosbard+cc@gmail.com` and `alixgrosbard@gmail.com` are known
    to be one mailbox."""
    s = str(value or '').strip()
    if '<' in s and '>' in s:
        try:
            s = s.split('<', 1)[1].rsplit('>', 1)[0]
        except Exception:
            pass
    s = s.strip().lower()
    if '@' not in s:
        return ''
    local, _, domain = s.partition('@')
    if '+' in local:
        local = local.split('+', 1)[0]
    return f'{local}@{domain}'


def _is_primary_platform(sender):
    """A school / activity platform whose digest is the school's own
    message. Never a round-up, however multi-item it looks."""
    try:
        import sender_utils
        domain = sender_utils.extract_domain(sender)
    except Exception:
        domain = ''
        m = re.search(r'@([\w.-]+)', str(sender or '').lower())
        if m:
            domain = m.group(1).strip('>').rstrip('.')
    if not domain:
        return False
    roots = list(_EXTRA_PRIMARY_PLATFORMS)
    try:
        import sender_utils
        roots += list(sender_utils.ACTIVITY_PLATFORM_DOMAINS)
    except Exception:
        pass
    return any(domain == r or domain.endswith('.' + r) for r in roots)


def is_submitted_by_parent(email):
    """Content the parent deliberately handed us: a forward, or an item
    that arrived through `save@` / the SMS number. Exempt before any
    other test runs — `SMS_DEDICATED_EXTRACTION_PROMPT` and the
    `user_submitted` parser path exist because a deliberate submission
    earns MORE trust, and quietly demoting that channel would be a
    worse bug than the one this module fixes."""
    if not isinstance(email, dict):
        return False
    if _FWD_SUBJECT_RE.match(str(email.get('subject') or '')):
        return True
    gid = str(email.get('gmail_id') or email.get('id')
              or email.get('source_email_id') or '').strip().lower()
    return gid.startswith(_SUBMITTED_ID_PREFIXES)


def _machine_signals(email, self_email=''):
    """The three CHEAP signals — a brief-shaped subject, an assistant
    marker, the parent's own address. Split out because the verdict is
    impossible without at least one of them, and the shape signals below
    are the expensive half (two whole-body regex substitutions plus two
    whole-body scans, per email, over a window of a few hundred)."""
    subject = str(email.get('subject') or '')
    sender = str(email.get('sender') or email.get('from') or '')
    text = _text_of(email)
    own = _norm_addr(self_email)
    return (
        bool(_BRIEF_TITLE_RE.search(subject)
             and _ROLLING_DATE_RE.search(subject)),
        # Vendor domains live in From headers; generic AI disclaimers live
        # in message text. Keeping the two inputs SEPARATE is the point: a
        # school newsletter that merely names a vendor stays a primary
        # source.
        _assistant_marker(text, sender),
        bool(own and _norm_addr(sender) == own),
        text,
    )


def roundup_signals(email, self_email=''):
    """The named shape signals for one email, plus their counts. Kept
    separate from the verdict so the shadow log can say WHY, and so a
    tuning argument is had over numbers instead of vibes."""
    if not isinstance(email, dict):
        return {}
    brief_subject, assistant_marker, self_alias, text = _machine_signals(
        email, self_email)

    labels = {m.group(1).strip().lower()
              for m in _LABELLED_ITEM_RE.finditer(_normalize(text))}
    backlinks = len(_MAILBOX_LINK_RE.findall(text))

    return {
        'brief_subject': brief_subject,
        'assistant_marker': assistant_marker,
        'vendor_mention': _vendor_mention(text, str(
            email.get('sender') or email.get('from') or '')),
        'self_alias': self_alias,
        'fanout': len(labels) >= MIN_FANOUT_ITEMS,
        'backlinks': backlinks >= MIN_MAILBOX_BACKLINKS,
        'label_count': len(labels),
        'backlink_count': backlinks,
    }


def is_roundup(email, self_email=''):
    """True when this email is a machine-generated multi-item round-up
    of the parent's own mail.

    One MACHINE signal plus one SHAPE signal. The self-alias sender is
    only a machine signal when BOTH shape signals fire, because an
    email from your own address is also exactly what a deliberate
    forward looks like."""
    if not isinstance(email, dict):
        return False
    if is_submitted_by_parent(email):
        return False
    sender = str(email.get('sender') or email.get('from') or '')
    if 'dailynest' in sender.lower():
        return False
    if _is_primary_platform(sender):
        return False

    # No machine signal at all means no verdict is reachable, whatever
    # the shape is, so the expensive shape scan is skipped for the
    # ordinary mail that makes up the whole window bar one or two.
    brief_subject, assistant_marker, self_alias, text = _machine_signals(
        email, self_email)
    weak_vendor = _vendor_mention(text, sender)
    if not (brief_subject or assistant_marker or self_alias or weak_vendor):
        return False

    s = roundup_signals(email, self_email)
    if not s:
        return False
    machine = s['brief_subject'] or s['assistant_marker']
    if machine and (s['fanout'] or s['backlinks']):
        return True
    # The two AMBIGUOUS-authorship signals. Both need the full shape.
    weak = s['self_alias'] or s.get('vendor_mention')
    return bool(weak and s['fanout'] and s['backlinks'])


def roundup_source_ids(emails, self_email=''):
    """gmail_id -> the signals that condemned it, for every round-up in
    the gathered window."""
    out = {}
    for em in emails or []:
        if not isinstance(em, dict):
            continue
        gid = str(em.get('gmail_id') or em.get('id') or '').strip()
        if not gid or gid in out:
            continue
        if is_roundup(em, self_email):
            sig = roundup_signals(em, self_email)
            out[gid] = {k: v for k, v in sig.items() if v}
    return out


def distinctive_tokens(title):
    """The words that say WHICH thing a row is about, calendar furniture
    removed. 'Ramapo Country Day Camp: last day' -> {ramapo, country}."""
    try:
        from oneshot_digest import _significant_tokens
    except Exception:
        return set()
    return _significant_tokens(title) - _GENERIC_ROW_TOKENS


def source_names_row(source_text, title):
    """Does the cited email name this row at all?

    Pure telemetry: it does not change what the guard does, it splits
    the shadow count so the flip is decidable. Measured against the real
    08/25 round-up and the six rows in her sent letter that cite it,
    FOUR are not named in it anywhere -- Ramapo, chess lessons,
    Mattheo's birthday, Rising Ballers -- and only baseball practice and
    the Sunday Club League are. So a round-up citation is not merely a
    weak date, it is often not even about the row it is attached to. Two
    readings, and the guard is right under both: either the row was
    minted out of this email's other items (Ramapo), or the row is real
    and the citation is simply wrong, in which case the corroboration
    pass finds the true source and keeps the date.
    """
    want = distinctive_tokens(title)
    if not want or not source_text:
        return False
    try:
        from oneshot_digest import _significant_tokens
    except Exception:
        return False
    return bool(want & _significant_tokens(source_text))


def findings(parsed, emails, is_store_floor, self_email='', user_id=None,
             gmail=None, hydrate=None):
    """Undate findings in the shape the 2.0 detector registry expects.

    TWO CLASSES, AND ONLY ONE OF THEM CAN EVER LOSE A DATE.

    `unnamed_in_source` — the round-up is the only cited source AND it
    does not name the row's subject anywhere in its body. This is the
    Ramapo case: the brief mentions Ramapo zero times, so even the one
    source we have never says the thing exists on that day. This class
    is eligible, and still only loses its date after an exhaustive
    search of the whole mailbox comes back empty.

    the remainder — the round-up does name the thing, but no independent
    email confirms the day. Real thing, unverifiable date. This class
    KEEPS its date and is only counted (founder call, 2026-08-26: do not
    strip this on this ship; if the shadow counts later show the
    remainder is mostly wrong, revisit with evidence). It is structural,
    not a threshold: a named row never reaches the append.

    OFF still SCANS and logs one `[roundup-source] SHADOW` line naming
    the counts and the titles, then returns nothing. The rendered
    letter is byte-identical either way, and the shadow is the only
    honest way to size this before flipping — how many rows a family's
    round-up is actually dating can only be answered inside that
    family's own run. Same read-before-you-flip move as
    `[camp-milestone] SHADOW` and `[membership-org] SHADOW`.
    """
    try:
        from camp_milestone_evidence import cited_source_id
    except Exception:
        return []
    emails = [em for em in (emails or []) if isinstance(em, dict)]
    roundup_ids = roundup_source_ids(emails, self_email)
    if not roundup_ids:
        return []

    try:
        from camp_milestone_evidence import source_text_index
        index = source_text_index(emails)
    except Exception:
        index = {}

    # Pass 1: every dated row whose only cited source is a round-up,
    # split by whether that round-up names it. No searching yet — the
    # search costs Gmail calls and only the unnamed class needs one.
    cands = []
    for kind, key, title_key, date_key in (
            ('event', 'events', 'title', 'date'),
            ('action', 'action_items', 'task', 'deadline')):
        for idx, row in enumerate((parsed or {}).get(key) or []):
            if not isinstance(row, dict) or is_store_floor(row):
                continue
            row_date = str(row.get(date_key) or '').strip()
            if not row_date:
                continue
            gid = cited_source_id(row)
            if not gid or gid not in roundup_ids:
                continue
            title = (row.get(title_key) or '').strip()
            cands.append({
                'kind': kind, 'idx': idx, 'title': title, 'date': row_date,
                'named': source_names_row(index.get(gid) or '', title),
            })

    candidates = len(cands)
    unnamed = [c for c in cands if not c['named']]
    named = [c for c in cands if c['named']]
    unnamed_total = len(unnamed)
    # Founder 2026-08-26: named claims KEEP their date on the parent
    # flag alone. ROUNDUP_NEVER_EVIDENCE is the 2026-08-28 reversal of
    # that carve-out — a named Theme Day from a round-up is exactly
    # the live miss.
    if never_evidence_enabled():
        eligible = list(cands)
        named_kept = 0
    else:
        eligible = list(unnamed)
        named_kept = len(named)

    # Pass 2: the eligible class, each one asked of the WHOLE mailbox —
    # Trash and Spam included, no date bound, none of the scanner's
    # filters. See roundup_corroboration for why none of the pipeline's
    # own fetch path is reused. Every ambiguous answer keeps the date.
    #
    # Named rows do not spend the unnamed class's 12-row cap. One
    # Budget still bounds Gmail hydrations for the whole run. The
    # 2026-08-27 Theme Day was a named claim; putting it last of 13
    # dated round-up rows used to KEEP the fake date. Unnamed search
    # first so a named pile cannot starve the Ramapo class.
    out = []
    kept_supported = 0
    kept_unsearchable = 0
    kept_out_of_budget = 0
    if eligible:
        try:
            import roundup_corroboration as corro
        except Exception:
            corro = None
        if corro is None:
            # Cannot search at all -> keep every date. Never strip on a
            # missing module.
            print('[roundup-source] corroboration unavailable, keeping %d '
                  'date(s)' % len(eligible))
            eligible = []
        else:
            if gmail is None and hydrate is None:
                gmail = corro.open_gmail(user_id)
            # Built once, walked by every row: joining and lowercasing a
            # few hundred emails per row was seconds of a single sync
            # worker, which is site-wide latency on this box.
            try:
                index = corro.build_index(emails, roundup_ids)
            except Exception:
                index = None
            unnamed_eligible = [c for c in eligible if not c['named']]
            named_eligible = [c for c in eligible if c['named']]
            # ONE budget for the run. A second Budget would double
            # MAX_HYDRATIONS (the real Gmail bill). Rows are cheap:
            # unnamed keep the 12 they always had, named get their own
            # allowance on the same hydration ceiling, unnamed first so
            # a named pile cannot starve Ramapo.
            row_allow = corro.MAX_ROWS_SEARCHED
            if named_eligible:
                row_allow = min(
                    MAX_ROWS_NEVER_EVIDENCE,
                    corro.MAX_ROWS_SEARCHED + len(named_eligible),
                )
            budget = corro.Budget(
                rows=row_allow, hydrations=corro.MAX_HYDRATIONS)

            def _search_class(rows, budget):
                nonlocal kept_supported, kept_unsearchable, kept_out_of_budget
                for c in rows:
                    supported, how = corro.find_support(
                        c['date'], c['title'], in_hand=emails,
                        skip_ids=roundup_ids, gmail=gmail, budget=budget,
                        hydrate=hydrate, in_hand_index=index)
                    if supported:
                        if how == 'budget':
                            kept_out_of_budget += 1
                            print('[roundup-source] date KEPT unverified '
                                  '(could not search: budget): %r (%s)'
                                  % (c['title'][:60], c['date']))
                        elif (how.startswith('search_error')
                              or how in ('no_query', 'no_date_or_title')):
                            kept_unsearchable += 1
                            print('[roundup-source] date KEPT unverified '
                                  '(could not search: %s): %r (%s)'
                                  % (how, c['title'][:60], c['date']))
                        else:
                            kept_supported += 1
                            print('[roundup-source] date kept, mail '
                                  'supports it (%s): %r (%s)'
                                  % (how, c['title'][:60], c['date']))
                        continue
                    reason = (
                        "this date comes from another app's daily "
                        'round-up of your mail, which never mentions '
                        'this, and no email anywhere states it'
                    )
                    if never_evidence_enabled():
                        reason = (
                            "this comes only from another app's daily "
                            'round-up of your mail, which is not a '
                            'source of record'
                        )
                    out.append({
                        'kind': c['kind'],
                        'idx': c['idx'],
                        'title': c['title'],
                        'cls': ('roundup_never_evidence'
                                if never_evidence_enabled()
                                else 'roundup_source_not_evidence'),
                        'action': 'undate',
                        'severity': 'fixable',
                        'reason': reason,
                        'keep': None,
                        'source_named_row': bool(c['named']),
                        'blank_child': bool(never_evidence_enabled()),
                    })

            _search_class(unnamed_eligible, budget)
            if named_eligible:
                _search_class(named_eligible, budget)

    # `unnamed_in_source` is the fabricated class (Ramapo). Named
    # claims keep their date unless ROUNDUP_NEVER_EVIDENCE is on.
    # `out_of_budget` is a full mailbox we refused to look at; it is
    # logged apart from `unsearchable_kept` (a search that errored)
    # because a rising budget number means the cap is the leak, not
    # Gmail.
    counts = ('roundups=%d candidates=%d unnamed_in_source=%d '
              'named_kept=%d supported_kept=%d unsearchable_kept=%d '
              'out_of_budget=%d'
              % (len(roundup_ids), candidates, unnamed_total, named_kept,
                 kept_supported, kept_unsearchable, kept_out_of_budget))
    if not guard_enabled():
        if candidates:
            print('[roundup-source] SHADOW %s would_undate=%d titles=%s'
                  % (counts, len(out), [f['title'][:60] for f in out]))
        return []
    if candidates:
        print('[roundup-source] %s undate=%d' % (counts, len(out)))
    return out
