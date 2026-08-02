"""first_session.py — mark the FIRST session of any program, not just camp.

Founder requirement (September class audit, 2026-07-29): "always mark the
first class of each program". A parent plans a first day differently from
week six — new building, new teacher, forms to hand in, arrive early.

Measured failure that produced this module (founder's real Sept-2025 corpus,
run 2026-07-29): the `first_session` class scored 0%.
  - NYC Elite gymnastics, first session 2025-10-01: NO event at all.
  - New York Empire, first session 2025-09-23: an event, but nothing marked
    it as the FIRST one.

Before this module, first-session handling existed ONLY for camp: the
"First Day of Camp" title MINT in claude_parser._extract_camp_first_last_day
plus attribution_rules.camp_milestone_title's "First Day of {camp}" rewrite.
Nothing generalised to ballet / baseball / gymnastics / music.

DESIGN — deliberately the camp mechanism, widened, not a parallel one:

  * THE MARKER IS THE TITLE. That is what camp already does, and it is the
    only channel that is BOTH durable (titles round-trip through
    `pending_events`; a new boolean column would not exist on rows written
    before the migration) AND visible (the rendered digest row IS the title).
    A marker nobody sees is not a fix (mistakes ledger M1: fixes landed one
    layer away from the bytes on screen).
  * `memory_type='milestone'` rides along for storage/timeline, mirroring the
    parser prompt's existing MEMORY TYPE rules ("first day of kindergarten",
    "first time on a sports team").

WRONG-DATE SAFETY. The parked camp milestone multi-mint
(claude_parser._camp_milestone_multimint_enabled) proved that proximity-based
label->date binding across a whole document cannot be made safe. So binding
here is SENTENCE-SCOPED and directional, the same shape as the rules that did
ship:
  1. the start cue must name a PROGRAM noun (classes/practice/season/camp/
     clinic/workshop/tryout/...) or a "reserved for <Name>" confirmation
     phrase, so "Registration begins Oct 1" never matches;
  2. a negative cue (registration / deadline / payment / first-come / ...)
     BEFORE the cue in the same sentence vetoes it, so "Registration for fall
     classes begins Oct 1" abstains (that date is the registration date) --
     UNLESS every negative cue found is already RESOLVED with its own state
     word ("registration is open", "enrollment approved"), which signals a
     grammatically separate clause: "Registration is open for our Fall
     Lacrosse Clinics, beginning September 13" is the clinics' start, not a
     registration date. See _ADMIN_RESOLVED_RE's docstring for exactly what
     counts as resolved (deliberately narrow: success/state words only,
     never "due"/"closes");
  3. a negative cue BETWEEN the cue and the date vetoes it;
  4. the date must sit at or after the cue in the SAME sentence -- EXCEPT
     when rule 2's resolved-cue lift applies to a BEGINS-FIRST cue (the
     begin-verb precedes the program noun, "beginning September 1 for our
     Fall Clinics"): there the date must sit at or after the NOUN, not the
     verb, so "Registration is open beginning September 1 for Fall
     Clinics" abstains instead of minting the registration-open date as
     the clinics' start. The ordinary begins-first case with no admin cue
     at all ("Starting October 1, our gymnastics classes meet Wednesdays")
     is unaffected and keeps anchoring on the verb, because there the verb
     genuinely leads;
  5. nothing is ever guessed — no resolvable date means no signal.

2026-08 widening (September class audit measured `first_session` at 11% on
real July mail, all misses in DETECTION not rendering): the module's
sentence-scoping and directional binding were already sound, but the
PROGRAM noun vocabulary was too narrow (no camp/clinic/workshop/tryout) and
rule 2's veto was all-or-nothing, so the single most common real shape --
a registration-confirmation platform naming the program only by its own
word ("Clinics begin...", "Camp begins...") or chaining an admin clause and
the program's start clause into one comma-joined sentence ("Registration is
open for X, beginning Y") -- fell through. Both additions are new PATTERN
surface on the same directional/veto architecture, not a loosening of it:
every existing "does not over-mark" case in tests/test_first_session_marking.py
stays vetoed. Left deliberately un-widened: a bare "confirmed for
DATE"/"scheduled for DATE" frame (would also match one-off non-recurring
things like a parent-teacher conference) and a bare "ProperName + begins"
frame with no recognised noun at all (unbounded false-positive surface with
no regex-safe way to know "ProperName" is a program and not, say, a city or
a person) -- both left abstaining per "wrong info worse than missing info."

Pure functions only: no I/O, no DB, no network. Wired into the parser by
claude_parser.mark_first_sessions and gated by FIRST_SESSION_MARKING
(default OFF in code; confirmed ON in Render as of the 2026-08 audit).
"""
import re

# Nouns for a single occurrence of a program. Order matters only for the
# longest-first alternation built below.
_SESSION_NOUNS = (
    'class', 'practice', 'session', 'lesson', 'rehearsal', 'game', 'meet',
    'meeting', 'clinic', 'tryout', 'scrimmage', 'training', 'day', 'week',
)
_NOUN_ALT = '|'.join(sorted(_SESSION_NOUNS, key=len, reverse=True))

# Plural/singular program subjects that can legitimately "begin".
#
# 2026-08 widening (September class audit, `first_session` scored 11% on
# real July mail): 'clinic'/'clinics' was already recognised by the "first
# clinic" TITLE pattern (_SESSION_NOUNS below) but missing HERE, so
# "Clinics begin September 13" never matched at all -- a parity gap, not a
# new risk. 'camp'/'camps', 'workshop'/'workshops', 'tryout'/'tryouts' are
# genuinely new coverage: registration-platform confirmation emails
# (ForeTees-style clinics, camp signups, tryout notices) name the program
# by ONE of these words directly before begins/starts far more often than
# by 'class'/'season'. Deliberately NOT adding 'event' or 'activity' --
# both are used for one-off, non-recurring things (a single fundraiser,
# a single conference) that are not a "first session" of anything, and
# _PROGRAM_BEGINS_RE would happily mis-mark "The fundraiser event begins
# at 6pm" as a first-session cue with those words in the list.
_PROGRAM_NOUNS = (
    'class', 'classes', 'practice', 'practices', 'lesson', 'lessons',
    'rehearsal', 'rehearsals', 'session', 'sessions', 'program', 'programs',
    'season', 'training', 'club', 'league', 'team', 'course', 'courses',
    'instruction', 'lessons', 'games', 'meets', 'rehearsals',
    'camp', 'camps', 'clinic', 'clinics', 'workshop', 'workshops',
    'tryout', 'tryouts',
)
_PROGRAM_ALT = '|'.join(sorted(set(_PROGRAM_NOUNS), key=len, reverse=True))

# Deliberately PRESENT/FUTURE only ("started" is usually a clock time, "began"
# is a recap) and deliberately WITHOUT bare "open" — "doors open at 9 for the
# class" and "open house" are not program starts. 'beginning' (the gerund)
# added 2026-08 alongside 'starting' -- confirmation copy uses it constantly
# ("classes beginning September 6") and it was an oversight, not a decision,
# that only 'start' had its -ing form covered.
_BEGIN_ALT = (r'begin(?:s|ning)?|start(?:s|ing)\b|resumes?|kicks?[\s-]?off|'
              r'kick[\s-]?off|commences?')

# (1) An explicit "first <session noun>" label: "our first class", "the first
#     practice", "first day of ballet", "first ever rehearsal", and with up to
#     two modifiers in between ("our first ballet class", "the first fall team
#     practice"). The lookahead blocks the "first ..." phrases that are not
#     sessions at all ("first grade class", "first-come").
_FIRST_LABEL_RE = re.compile(
    r'\bfirst[\s-]+(?:ever\s+)?'
    r'(?:(?!come\b|served\b|grade\b|graders?\b|aid\b|name\b|floor\b|choice\b)'
    r'[A-Za-z]+\s+){0,2}?'
    r'(' + _NOUN_ALT + r')s?\b', re.I)

# (2) Program noun THEN a begin verb: "classes begin Oct 1",
#     "the fall season starts Sep 23", "practice resumes Monday".
_PROGRAM_BEGINS_RE = re.compile(
    r'\b(' + _PROGRAM_ALT + r')\b[^.!?;\n]{0,40}?\b(?:' + _BEGIN_ALT + r')\b',
    re.I)

# (3) Begin verb THEN program noun: "Starting October 1, fall classes meet
#     Wednesdays", "we kick off the season on Sep 23".
_BEGINS_PROGRAM_RE = re.compile(
    r'\b(?:' + _BEGIN_ALT + r')\b[^.!?;\n]{0,40}?\b(' + _PROGRAM_ALT + r')\b',
    re.I)

# (4) Season/opening idioms with no bare program noun. Narrow on purpose:
#     "open house" and "doors open" must not reach this.
_OPENING_RE = re.compile(
    r'\b(season\s+opener|opening\s+(?:day|night|class|practice|session))\b',
    re.I)

# (5) "Reserved for <Name>" — registration-confirmation copy that names a
#     PERSON directly ("Learn to Read Hebrew has been reserved for Devon,
#     beginning October 18") instead of a generic program noun, so neither
#     _PROGRAM_BEGINS_RE nor _BEGINS_PROGRAM_RE has anything to anchor on.
#     The captured word is required to be Title-Case (case-sensitive even
#     though the rest of the phrase is not) so this reads as a NAME, not
#     "reserved for members" / "reserved for the season" -- generic nouns
#     stay unmatched, keeping this to the kid's-name construction the real
#     examples actually use. Still directional + still needs a resolvable
#     date, like every other cue here.
_RESERVED_RE = re.compile(
    r'\breserved\s+for\s+(?-i:[A-Z][a-zA-Z]*)\b', re.I)

# Cues that mean the nearby date is ADMIN, not a session: money, paperwork,
# sign-ups, marketing urgency. Mirrors claude_parser._CAMP_MILESTONE_NEG_RES
# vocabulary, plus the "first ..." phrases that are not sessions at all.
_NEG_CUE_RE = re.compile(
    r'\b(register|registration|registering|sign[\s-]?ups?|signups?|'
    r'enroll(?:ment|ing|s)?|deadline|due|payment|pays?|tuition|invoice|'
    r'balance|refunds?|waitlists?|early[\s-]bird|renew(?:al|s)?|'
    r'first[\s-]come|first[\s-]served|first\s+grade|first\s+graders?|'
    r'first\s+aid|first\s+name|first\s+floor|first\s+choice|'
    r'last\s+chance|order|invoice|rsvp)\b', re.I)

# An admin cue (register/enroll/sign-up) that has ALREADY been given its
# OWN state verb ("registration is open", "enrollment approved") rather
# than stealing the begin-verb below. Real confirmation copy chains these
# in one comma-joined sentence -- "Registration is open for our Fall
# Lacrosse Clinics, beginning September 13" -- where the admin clause and
# the program-start clause are grammatically separate even though there's
# no period between them. Deliberately narrow: only success/state words.
# Never 'due'/'closes'/'closed' -- "Enrollment closes September 5" keeps
# its veto, because that date IS the admin deadline, not a program start.
# NOTE: an early-bird-qualified opener ("Early bird registration is open
# for...") still abstains -- "early bird" is its OWN, separate, always-
# unresolvable neg cue (see _NEG_CUE_RE), so a sentence naming both stays
# mix-vetoed even though "registration" itself resolved. That is correct,
# not a gap: nothing here promises "any resolved registration mention"
# clears every admin word in the sentence, only the ones that are the
# resolved kind.
#
# See find_first_sessions VETO 1 for how this is used: it only lifts the
# veto when EVERY admin cue found is resolved this way, so a sentence
# mixing a resolved and an unresolved admin cue ("registration is open,
# but tuition is due October 1") still vetoes. And when the lift happens
# on a BEGINS-FIRST cue ("beginning September 1 for our Fall Clinics" --
# verb before noun), the directional date search anchors on the NOUN, not
# the verb -- see the ref_start comment in find_first_sessions for why:
# without it, "Registration is open beginning September 1 for Fall
# Clinics" would mint September 1 (when REGISTRATION opens) as if it were
# the clinics' start.
_ADMIN_RESOLVED_RE = re.compile(
    r'\b(?:register|registration|registering|sign[\s-]?ups?|signups?|'
    r'enroll(?:ment|ing|s)?)\b[^.!?;\n]{0,60}?\b'
    r'(?:is\s+|are\s+|was\s+|has\s+been\s+|have\s+been\s+)?(?:now\s+)?'
    r'(?:opens?|opened|available|confirmed|approved)\b', re.I)

# A title that ALREADY reads as a first session — nothing to add. Kept
# deliberately loose on the positive side and vetoed by the same
# not-a-session phrases, so "First grade picnic" is not treated as marked.
_TITLE_EXTRA_FIRST_RE = re.compile(
    r'\b(first\s+day\b|season\s+opener\b|opening\s+day\b)', re.I)
_TITLE_FIRST_VETO_RE = re.compile(
    r'\bfirst[\s-](?:come|served|grade|graders?|aid|name|floor|choice)\b', re.I)

# Activity vocabulary for the friendly title ("First ballet class"). A closed
# data table, not a classifier: when none of these appear we fall back to the
# sender org, and when neither is available we mint the bare noun form.
_ACTIVITIES = (
    'ballet', 'gymnastics', 'tumbling', 'soccer', 'baseball', 'softball',
    'basketball', 'football', 'hockey', 'lacrosse', 'volleyball', 'tennis',
    'golf', 'track', 'cross country', 'swim', 'swimming', 'diving',
    'karate', 'taekwondo', 'judo', 'jiu jitsu', 'martial arts', 'wrestling',
    'fencing', 'cheer', 'cheerleading', 'dance', 'tap', 'jazz', 'hip hop',
    'piano', 'violin', 'cello', 'guitar', 'drums', 'music', 'choir', 'chorus',
    'band', 'orchestra', 'drama', 'theater', 'theatre', 'acting', 'improv',
    'art', 'pottery', 'ceramics', 'chess', 'robotics', 'coding', 'science',
    'spanish', 'french', 'mandarin', 'hebrew school', 'sunday school',
    'religious school', 'tutoring', 'skating', 'skiing', 'yoga', 'rowing',
    'sailing', 'archery', 'climbing', 'scouts', 'gymnastic',
)
_ACTIVITY_RE = re.compile(
    r'\b(' + '|'.join(
        re.escape(a) for a in sorted(_ACTIVITIES, key=len, reverse=True)
    ) + r')\b', re.I)

# Sender display names that are not a program name.
_GENERIC_SENDER_RE = re.compile(
    r'\b(no[\s-]?reply|do[\s-]?not[\s-]?reply|notifications?|admin|'
    r'info|team|support|mail(?:er)?|updates?|news|hello|contact|office)\b',
    re.I)

_ABBR = frozenset({
    'mon', 'tue', 'tues', 'wed', 'weds', 'thu', 'thur', 'thurs', 'fri',
    'sat', 'sun', 'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep',
    'sept', 'oct', 'nov', 'dec', 'mr', 'mrs', 'ms', 'dr', 'st',
})


def first_session_marking_enabled() -> bool:
    """FIRST_SESSION_MARKING flag (default OFF, read at CALL TIME so a Render
    env-var flip takes effect on the next scan with no redeploy).

    ON  = claude_parser.mark_first_sessions marks / mints first-session events.
    OFF = no-op; the parser is byte-identical to legacy.
    Rollback: unset the env var."""
    try:
        from user_config import env_flag
        return env_flag('FIRST_SESSION_MARKING', default_on=False)
    except Exception:
        return False


def sentence_spans(text):
    """(start, end) spans of every sentence in `text`. A period directly after
    a weekday/month/title abbreviation is NOT a break, so "first class is Sat.
    Oct 4" stays one sentence and its date still binds to its label. Same shape
    as claude_parser._camp_sentence_spans (kept local to avoid a circular
    import); absolute positions."""
    text = text or ''
    spans, start = [], 0
    for mt in re.finditer(r'[.!?;\n]', text):
        pos = mt.start()
        if text[pos] == '.':
            k = pos - 1
            while k >= 0 and text[k].isalpha():
                k -= 1
            if text[k + 1:pos].lower() in _ABBR:
                continue
        if pos > start:
            spans.append((start, pos))
        start = pos + 1
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def title_marks_first_session(title) -> bool:
    """True when `title` already tells the parent this is the first one."""
    t = (title or '').strip()
    if not t:
        return False
    if _TITLE_FIRST_VETO_RE.search(t):
        return False
    return bool(_FIRST_LABEL_RE.search(t) or _TITLE_EXTRA_FIRST_RE.search(t))


def _cue_match(sentence):
    """The first start-of-program cue in `sentence`, or None. Returns the
    regex match so callers can use its span for directional checks."""
    best = None
    for rx in (_FIRST_LABEL_RE, _OPENING_RE, _PROGRAM_BEGINS_RE,
               _BEGINS_PROGRAM_RE, _RESERVED_RE):
        m = rx.search(sentence)
        if m and (best is None or m.start() < best.start()):
            best = m
    return best


def session_noun(text) -> str:
    """The noun the SOURCE used for one occurrence ('class', 'practice',
    'rehearsal'). '' when the text names none — we never invent one, because
    "First class" is a claim when the email only said "the season starts"."""
    m = _FIRST_LABEL_RE.search(text or '')
    if m:
        n = m.group(1).lower()
        return '' if n in ('day', 'week') else n
    for n in ('practice', 'rehearsal', 'lesson', 'class', 'session', 'game',
              'meet', 'clinic', 'scrimmage'):
        if re.search(r'\b' + n + r'(?:es|s)?\b', text or '', re.I):
            return n
    return ''


def activity_label(text) -> str:
    """A lowercase activity word from the email ('ballet', 'gymnastics'), or
    '' when none of the known activities appear."""
    m = _ACTIVITY_RE.search(text or '')
    if not m:
        return ''
    word = m.group(1).lower()
    return 'gymnastics' if word == 'gymnastic' else word


def org_label(sender) -> str:
    """A short program/org name from the sender's DISPLAY NAME only. '' for a
    bare address, a generic mailbox name, or anything long enough to read as a
    sentence. Never falls back to a domain — "First class at
    mail.example.com" would be worse than no program name at all."""
    s = (sender or '').strip()
    if not s:
        return ''
    m = re.match(r'^\s*"?([^"<]+?)"?\s*<', s)
    name = (m.group(1) if m else '').strip().strip('"').strip()
    if not name or '@' in name:
        return ''
    if _GENERIC_SENDER_RE.search(name):
        return ''
    name = re.sub(r'\s*(?:,?\s*(?:inc|llc|ltd)\.?)$', '', name, flags=re.I)
    name = re.sub(r'\s+via\s+.*$', '', name, flags=re.I).strip()
    if not name or len(name.split()) > 5 or not re.search(r'[A-Za-z]', name):
        return ''
    return name


def mint_title(activity='', org='', noun='') -> str:
    """The friendly first-session title. '' when we have nothing to say.

      activity + noun -> "First ballet class"
      activity        -> "First day of ballet"
      org + noun      -> "New York Empire: First practice"
      org             -> "New York Empire: First day"
      noun            -> "First class"
    """
    activity = (activity or '').strip()
    org = (org or '').strip()
    noun = (noun or '').strip()
    if activity:
        if noun and noun in activity.lower():
            return f"First {activity}"
        if noun:
            return f"First {activity} {noun}"
        return f"First day of {activity}"
    if org:
        return f"{org}: First {noun}" if noun else f"{org}: First day"
    if noun:
        return f"First {noun}"
    return ''


def find_first_sessions(text, anchor=None):
    """Every (first-session cue -> date) pair `text` states OUTRIGHT.

    Returns [{'date': 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM', 'noun': str,
              'sentence': str}] in document order, deduped on date. Empty when
    the text announces no program start, or announces one with no resolvable
    date (we never guess a date — see the module docstring).
    """
    text = text or ''
    if not text.strip():
        return []
    try:
        import date_reader as _dr
    except Exception:
        return []
    out, seen = [], set()
    for s0, s1 in sentence_spans(text):
        sentence = text[s0:s1]
        if len(sentence) > 600:
            # A wall of un-punctuated text is not a sentence; binding a date
            # to a cue across it is the proximity mistake the camp multi-mint
            # was parked for.
            continue
        cue = _cue_match(sentence)
        if not cue:
            continue
        # VETO 1 — an admin cue BEFORE the program cue owns the date:
        # "Registration for fall classes begins Oct 1" is a registration
        # date. EXCEPT when every admin cue found is already RESOLVED with
        # its own state word ("registration is open", "enrollment
        # approved") -- that signals a grammatically separate clause, so
        # the begin-verb still belongs to the program noun that follows
        # it: "Registration is open for our Fall Lacrosse Clinics,
        # beginning September 13" is the clinics' start, not a
        # registration date. A sentence mixing a resolved cue with an
        # unresolved one ("registration is open, but tuition is due
        # October 1") still vetoes -- see _ADMIN_RESOLVED_RE's docstring.
        lead = sentence[:cue.start()]
        neg_hits = list(_NEG_CUE_RE.finditer(lead))
        resolved_lift = False
        if neg_hits:
            resolved_starts = {m.start() for m in
                                _ADMIN_RESOLVED_RE.finditer(lead)}
            if any(h.start() not in resolved_starts for h in neg_hits):
                continue
            resolved_lift = True
        # ref_start is normally cue.start(): the date must sit at or after
        # the cue. But when VETO 1 was just lifted by resolution AND the
        # winning cue is BEGINS-FIRST (_BEGINS_PROGRAM_RE: the begin-verb
        # precedes the program noun, e.g. "beginning September 1 for our
        # Fall Clinics"), cue.start() sits at the VERB, which is BEFORE the
        # noun it's supposed to govern. That lets a date that precedes the
        # noun -- the admin action's own date -- bind to the program
        # instead: "Registration is open beginning September 1 for Fall
        # Clinics" would otherwise mint September 1 (when REGISTRATION
        # opens) as the clinics' start. Anchor on the noun's own span
        # instead in exactly this combination, so only a date that follows
        # the noun can bind. The ordinary begins-first case with no admin
        # cue at all ("Starting October 1, our gymnastics classes meet
        # Wednesdays") never sets resolved_lift, so it is unaffected and
        # keeps anchoring on the verb, where it belongs.
        ref_start = cue.start()
        if resolved_lift and cue.re is _BEGINS_PROGRAM_RE:
            ref_start = cue.start(1)
        hits = [h for h in _dr.find_dates(sentence, anchor=anchor)
                if h.get('start', 0) >= ref_start]
        iso = ''
        if hits:
            h = hits[0]
            # VETO 2 — an admin cue BETWEEN the cue (or, for the
            # begins-first noun-anchor case above, the noun) and its date.
            gap_start = max(ref_start, min(cue.end(), h['start']))
            if _NEG_CUE_RE.search(sentence[gap_start:h['start']]):
                continue
            iso = h['date'] + (f" {h['time']}" if h.get('time') else '')
        else:
            # Relative-only phrasing the token scanner can't see ("first
            # practice is Monday"). date_reader.to_iso resolves it against the
            # email's own date and still never invents one.
            tail = sentence[ref_start:]
            if _NEG_CUE_RE.search(tail):
                continue
            iso = _dr.to_iso(tail, anchor=anchor) or ''
        if not iso:
            continue
        if iso[:10] in seen:
            continue
        seen.add(iso[:10])
        out.append({'date': iso, 'noun': session_noun(sentence),
                    'sentence': sentence.strip()})
    return out
