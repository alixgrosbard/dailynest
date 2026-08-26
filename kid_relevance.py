"""kid_relevance.py — can this row be traced to one of THIS family's kids?

Every filter we already ship is a BLOCKLIST: a hand-typed list of grown-up
things to remove (`oneshot_digest.ADULT_ERRAND_NEEDLES`, the airline and
college-webinar regexes, `civic_content`, `membership_org_filter`). A
blocklist is permanently one mistake behind, and the misses arrive as bad
letters. Anchor, 2026-08-26: Ashley Deitch's 8:17am briefing led with two
NYC Parks ADULT volunteer shifts — subject line, Gmail preview line, and
the top of Today — on an account with three kids. Four layers let it
through, and the deterministic floor let it through because nobody had ever
typed "volunteer shift".

Founder, same morning: "the decider needs to be smarter - it clearly has no
relation to her kids which is what this product is."

So invert the test. Instead of asking "is this a grown-up thing", ask the
positive question: **can this row be traced to something in this family's
own kid world?** Any ONE of these earns the row its place:

  - a registered kid's name or nickname (`children.name`)
  - their school, including a school-wide event with no kid named
  - their grade, class, or a stated band that fits a roster kid
  - a camp or programme they attend (`children.camp`, `detected_camps`)
  - a registered activity, team, or provider tied to a kid
  - a sender the family knows (watched sender, camp domain, .edu / k12)
  - content the parent texted or forwarded to us herself
  - the shared kid-institution world every family lives in: a no-school
    day, a permission slip, tuition, picture day, a paediatrician, a
    school platform (ParentSquare, Remind, CampMinder)

A row that hits NONE of those is a candidate for demotion.

WHY THE LAST BULLET EXISTS. A trace list is a KEEP list, so a gap in it
costs a real row — the opposite direction from a blocklist gap. Two anchors
made it non-negotiable. A **faculty/staff-only day** at her kid's school
names no kid and no kid attends, but it means NO SCHOOL, so it is childcare
news and a previous worker correctly refused to hide these. And a parent's
own errand done FOR a kid ("buy cleats", "set up the portal", "pay the
library fine") is kid work with no kid in it. Those rows must survive, so
the shared vocabulary is deliberately generous: its failure mode is a junk
row surviving, which is exactly today's behaviour.

Symmetrically, words that read like childcare but are an adult labour-market
errand are NOT in the vocabulary: nanny, sitter, babysitter, caregiver,
au pair. "Interview the nanny candidate" traces to nothing and is demoted;
"Send Jack's pickup schedule to the nanny" traces via Jack and is kept.
Both are the right answer, and neither needed a rule about nannies.

WHAT THIS MODULE DOES NOT DO. It never hides, never deletes, never edits a
row. It returns a trace or the absence of one. The caller decides, and the
first caller (`oneshot_digest.apply_kid_relevance`) only takes the row off
the TOP of the letter.

House rules, enforced by construction:
  - KID_RELEVANCE_ENABLED default OFF, read at call time. OFF = the caller
    still evaluates and logs `[kid-relevance] SHADOW ...` but stamps
    nothing and moves nothing (byte-identical, pinned by test).
  - Fail toward KEEPING, always. No roster, empty roster, thin text, or any
    exception returns a keep. Deleting a real kid item is this codebase's
    cardinal sin; a positive test that cannot tell must say so.
  - Reuses `provenance_floor.build_vocabulary` for the family's own roster
    rather than building a second one.

SUNSET: once this has run ON for two clean weeks with the measured demote
list still reading as junk, promote the action from "off the top" to a
recoverable hide, and at that point `oneshot_digest.ADULT_ERRAND_NEEDLES`
plus the airline / college-webinar regexes become redundant and can be
deleted with their flag. Retire this flag when the positive test is the only
admission test the 2.0 letter runs.
"""
from __future__ import annotations

import os
import re

# Trace kinds, strongest first. 'roster' is family-specific proof; 'world'
# is the shared kid-institution vocabulary; 'unclear' means we declined to
# judge (and therefore keep).
TRACE_ROSTER = 'roster'
TRACE_WORLD = 'world'
TRACE_UNCLEAR = 'unclear'

# The stamp a demoted row carries. Only ever written when the flag is ON,
# so every consumer can honour it unconditionally and OFF stays
# byte-identical.
STAMP_KEY = '_kid_relevance'
STAMP_NO_TRACE = 'no_trace'


def enabled() -> bool:
    """KID_RELEVANCE_ENABLED (default OFF, read at call time so a Render
    env flip lands on the next digest run with no redeploy). OFF = the pass
    measures and logs, stamps nothing, moves nothing."""
    v = (os.environ.get('KID_RELEVANCE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# The shared kid-institution world
# ---------------------------------------------------------------------------
# Phrases every family with a school-age kid lives inside, whoever their
# school is. Matched word-boundary, case-insensitive, against the row's own
# text plus its source subject and sender. Generous on purpose (see module
# docstring): a gap here costs a real row.
#
# Each group carries the anchor case that put it here. Nothing in this list
# is allowed to be a word that is ALSO the vocabulary of an adult errand —
# see _ADULT_LOOKALIKES at the bottom of this block for the ones we
# deliberately left out.

# School-day structure. Anchor: a faculty/staff-only day names no kid and
# no kid attends, but it means no school, which is childcare news.
_SCHOOL_DAY = (
    r'no school', r'school (?:is )?closed', r'closed for',
    r'half[- ]day', r'early (?:dismissal|release)', r'delayed (?:opening|start)',
    r'late (?:opening|start)', r'snow day', r'remote learning',
    r'professional (?:development|day|learning)', r'in[- ]service',
    r'faculty', r'staff (?:day|only|development)', r'pd day',
    # Bare "conference" is a grown-up work word; only the school shapes.
    r'conference day', r'parent[- ]teacher', r'student[- ]led conference',
    r'first day of (?:school|classes)', r'last day of (?:school|classes)',
    r'back[- ]to[- ]school', r'school year', r'academic year',
    r'orientation', r'phase[- ]?in', r'staggered start', r'move[- ]up',
    r'graduation', r'promotion ceremony', r'moving up',
    r'spring break', r'winter break', r'february break', r'april break',
    r'mid[- ]winter recess', r'recess', r'holiday break',
)

# School life: what happens inside the building.
_SCHOOL_LIFE = (
    r'school', r'schools', r'preschool', r'pre[- ]?k', r'prek',
    r'kindergarten', r'nursery', r'elementary', r'middle school',
    r'high school', r'lower school', r'upper school', r'grade school',
    r'classroom', r'homeroom', r'teacher', r'teachers', r'principal',
    r'guidance counselor', r'school nurse', r'paraprofessional',
    r'student', r'students', r'pupil', r'class list', r'class placement',
    r'homework', r'report card', r'progress report', r'parent portal',
    r'portal', r'gradebook', r'honor roll', r'reading log',
    r'picture day', r'photo day', r'class photo', r'yearbook',
    r'spirit (?:day|week|wear)', r'field day', r'field trip', r'class trip',
    r'book fair', r'science fair', r'open house', r'curriculum night',
    r'back to school night', r'meet the teacher',
    r'pta', r'pto', r'ptsa', r'ptca', r'parents.? association',
    r'parents.? council', r'home[- ]school association',
    r'room parent', r'class parent', r'grade parent',
    r'school supply', r'supply list', r'school store', r'uniform',
    r'lunch menu', r'school lunch', r'cafeteria', r'hot lunch',
    r'library', r'librarian',
    # Bare "pickup"/"dropoff" is a courier word too ("Rent the Runway UPS
    # Home Pickup" was the churned trial's lead row), so only the school
    # shapes count. carpool / car line / dismissal / school bus already
    # carry the ordinary school-run case.
    r'dismissal', r'(?:school|early|afternoon|morning|carpool) '
    r'(?:drop[- ]?off|pick[- ]?up)',
    r'(?:drop[- ]?off|pick[- ]?up) '
    r'(?:time|line|window|procedure|location|schedule)',
    r'carpool', r'car line',
    r'school bus', r'bus route', r'bus stop', r'crossing guard',
    r'after[- ]?school', r'aftercare', r'before[- ]?care', r'extended day',
    r'tuition', r're[- ]?enroll\w*', r'enroll\w*',
    r'permission (?:slip|form)', r'consent form', r'field trip form',
    r'health form', r'medical form', r'physical form', r'emergency contact',
    r'immunization', r'vaccination record', r'photo release',
    r'background check', r'volunteer clearance', r'fingerprint',
    r'school board', r'student council', r'school district',
    r'iep', r'504 plan', r'evaluation meeting',
)

# Schoolwork. Anchor: the CIVIC_CONTENT_FILTER note already warned that a
# blunt civic matcher "eats a mock election, a student-council race or a
# school-board item" — those are her kid's own school, and her kid's school
# in the left-out list is a blocking defect, not a precision tradeoff.
_SCHOOLWORK = (
    r'mock election', r'class election', r'school election',
    r'social studies', r'language arts', r'phonics', r'sight words',
    r'spelling (?:test|list|words)', r'math (?:test|homework|class|facts)',
    r'science (?:test|class|project)', r'book report', r'reading log',
    r'show and tell', r'share day', r'class party', r'class play',
)

# Programmes, camps, teams, lessons — anything a kid is enrolled in.
_PROGRAMS = (
    # No bare "CIT" (counselor-in-training): it matched the "Cit" in
    # "City Council", which is the adult-civic anchor we must demote.
    r'camps?', r'campers?', r'day camp', r'sleepaway',
    r'bunk', r'counselors?',
    r'scouts?', r'cub scouts?', r'girl scouts?', r'boy scouts?', r'troop',
    r'awana', r'youth group', r'religious school', r'hebrew school',
    r'sunday school', r'ccd', r'confirmation class', r'tot shabbat',
    r'little league', r'travel team', r'rec league', r'clinics?',
    r'swim (?:lesson|team|meet|practice)', r'dance (?:class|recital)',
    r'ballet', r'gymnastics', r'karate', r'taekwondo', r'martial arts',
    r'soccer', r'baseball', r'softball', r'basketball', r'lacrosse',
    r'hockey', r'volleyball', r'cheer', r'track meet', r'cross country',
    r'recital', r'audition', r'tryout', r'tryouts',
    r'music lesson', r'piano lesson', r'violin lesson', r'guitar lesson',
    r'tutor', r'tutoring', r'chess club', r'robotics', r'coding class',
    r'u\d{1,2}\b',
)

# Kid gear and kid money. Anchor (founder's own list of must-keeps): "buy
# cleats", "pay the fine", "set up a portal" are kid work with no kid in
# them.
_KID_GEAR = (
    r'cleats', r'shin guards?', r'mouth ?guard', r'leotard',
    r'ballet shoes', r'tap shoes', r'swim ?cap', r'goggles',
    r'water bottle', r'lunch ?box', r'nap mat', r'diapers', r'wipes',
    r'backpack', r'school shoes', r'gym uniform', r'costume',
)

# Kid medical. A parent's own dentist appointment will match too, which is
# the safe direction.
_KID_MEDICAL = (
    r'pediatric\w*', r'well[- ](?:child|visit)',
    r'dentist', r'dental\w*', r'orthodont\w*', r'braces', r'retainer',
    r'sports physical', r'annual physical', r'flu shot', r'vaccine',
    r'speech therapy', r'occupational therapy', r'physical therapy',
    r'audiolog\w*', r'vision screening', r'allergist', r'epipen',
)

# Kid social life.
_KID_SOCIAL = (
    r'playdate', r'play date', r'birthday party', r'sleepover',
    r'bar mitzvah', r'bat mitzvah', r'b.nai mitzvah', r'first communion',
    r'baby ?sitting co[- ]?op',
)

# School / camp / activity platforms. When one of these is talking, it is
# the school talking to the family. Anchor: founder's must-keep list names
# ParentSquare, Remind and CampMinder explicitly.
_PLATFORMS = (
    r'parentsquare', r'parent ?square', r'campminder', r'camp ?brain',
    r'brightwheel', r'seesaw', r'classdojo', r'class ?dojo', r'konstella',
    r'schoology', r'powerschool', r'blackbaud', r'veracross',
    r'myschoolapp', r'ravenna', r'sycamore', r'infinite campus',
    r'skyward', r'tadpoles', r'procare', r'transparent classroom',
    r'peachjar', r'membershiptoolkit', r'membership toolkit',
    r'teamsnap', r'team ?snap', r'sportsengine', r'sports ?engine',
    r'gotsport', r'playmetrics', r'jackrabbit', r'iclasspro',
    r'daysmart recreation', r'8to18', r'finalforms', r'final forms',
    r'signupgenius', r'sign ?up ?genius', r'remind\.com', r'\bremind\b',
    r'smore\.com', r'bloomz', r'kinderlime', r'wonderschool',
)

# DELIBERATELY NOT IN THE VOCABULARY, and why. Each of these reads like kid
# work and is an adult errand, so counting it as a trace would keep the very
# rows this module exists to demote:
#   nanny, sitter, babysitter, caregiver, au pair, household staff
#       -> "Frances's nanny hiring" is an adult labour-market errand. A real
#          nanny logistics row names the kid or the school and traces there.
#   volunteer, shift, committee, board, council (bare)
#       -> Ashley's "Volunteer shift: Forest Restoration Team". A PARENT
#          volunteer background check traces via 'background check' /
#          'school'; a Parks Department shift traces to nothing.
#   form, paperwork, application, deadline, registration (bare)
#       -> "Submit candidate nomination paperwork before the extended
#          deadline" is the adult-civic anchor. The kid versions are all
#          named above ('permission slip', 'health form', 'enrollment').
#   team, group, meeting, community, family (bare)
#       -> every mailing list on earth.
_KID_WORLD_GROUPS = (
    ('school_day', _SCHOOL_DAY),
    ('school_life', _SCHOOL_LIFE),
    ('schoolwork', _SCHOOLWORK),
    ('program', _PROGRAMS),
    ('kid_gear', _KID_GEAR),
    ('kid_medical', _KID_MEDICAL),
    ('kid_social', _KID_SOCIAL),
    ('platform', _PLATFORMS),
)


def _compile_groups(groups):
    """One regex per group, each phrase anchored at BOTH ends.

    The trailing boundary is not cosmetic: without it the counsellor
    abbreviation "cit" matched the "Cit" in "City Council", which is the
    adult-civic row we exist to demote. Phrases that are meant to match a
    family of words spell that out with `\\w*` ("pediatric\\w*").
    """
    out = []
    for label, phrases in groups:
        pattern = '|'.join(r'(?:%s)' % p for p in phrases)
        out.append((label, re.compile(r'\b(?:%s)\b' % pattern, re.I)))
    return tuple(out)


_KID_WORLD_RES = _compile_groups(_KID_WORLD_GROUPS)

# Grade bands stated in an email. "Dear Pre-K and Kindergarten Families"
# traces even when no kid is named, and 'grade' + a digit is the same claim.
_GRADE_BAND_RE = re.compile(
    r'\b(?:pre[- ]?k|prek|pre[- ]?school|nursery|3k|4k|kindergarten|'
    r'\d{1,2}(?:st|nd|rd|th)\s+grade|grade\s+\d{1,2}|grades?\s+\d)\b',
    re.I,
)

_WORD_RE = re.compile(r"[a-z0-9']+")

# Words that carry no identity, for the "is there even enough text to judge"
# test. Same spirit as letter_grader._STOPWORDS.
_THIN_STOPWORDS = frozenset(
    "the a an and or for to of in on at with by from your you this that "
    "is are be it its as new all not but if then so".split()
)

# Below this many meaningful words we decline to judge. A two-word row
# ("Snack duty") may be perfectly real and simply terse.
MIN_JUDGEABLE_WORDS = 3

# Text fields we read off a row. Includes the source subject and sender:
# 2.0 titles are short headers by design, and the email they came from is
# usually where the school's name actually appears.
_ROW_TEXT_FIELDS = (
    'title', 'task', 'change', 'item', 'description', 'honoree',
    'location', 'source_subject', 'source_sender', 'sender',
)


def row_text(row) -> str:
    """Everything on this row we are willing to read as evidence."""
    if not isinstance(row, dict):
        return ''
    return ' '.join(
        str(row.get(k) or '') for k in _ROW_TEXT_FIELDS
    ).strip()


def _grade_phrases(children) -> set:
    """Grade / class labels this family actually has on file."""
    out = set()
    try:
        from oneshot_digest import _grade_label
    except Exception:
        _grade_label = None
    for c in (children or []):
        if not isinstance(c, dict):
            continue
        if _grade_label is not None:
            try:
                label = _grade_label(c)
            except Exception:
                label = None
            if label:
                out.add(str(label).strip().lower())
        for field in ('grade', 'class_name', 'class_identifier'):
            v = c.get(field)
            if v is None or v == '':
                continue
            s = str(v).strip().lower()
            if s and not s.lstrip('-').isdigit():
                out.add(s)
    return {p for p in out if len(p) >= 3}


def build_kid_world(children, detected_camps=None, watched_senders=None) -> dict:
    """The family's own kid world, assembled from what they told us.

    Delegates the roster vocabulary to `provenance_floor.build_vocabulary`
    (kid names + nicknames, school / camp / class tokens, programme and
    activity and keyword tokens, watched senders, detected camp domains) so
    there is exactly one roster builder in the codebase, and adds the grade
    phrases that builder does not carry.

    Returns a dict with a `roster_known` flag. When that is False the caller
    must keep every row — there is nothing to trace against.
    """
    world = {
        'kid_names': set(), 'vocab_tokens': set(),
        'sender_patterns': set(), 'sender_domains': set(),
        'grade_phrases': set(), 'kid_first_names': [],
        'roster_known': False,
    }
    try:
        from provenance_floor import build_vocabulary
        vocab = build_vocabulary(children, detected_camps, watched_senders)
        world.update({k: set(v) for k, v in vocab.items()})
    except Exception as e:
        print(f'[kid-relevance] vocabulary build skipped (non-fatal): {e}')
        return world
    world['grade_phrases'] = _grade_phrases(children)
    try:
        from attribution_rules import _registered_first_names
        world['kid_first_names'] = _registered_first_names(children) or []
    except Exception:
        world['kid_first_names'] = []
    world['roster_known'] = bool(
        world['kid_names'] or world['vocab_tokens']
        or world['sender_domains'] or world['sender_patterns']
    )
    return world


def _child_pill_is_roster_kid(row, world) -> bool:
    """A specific registered kid on the row's own pill.

    A 'Family' / 'Unknown' pill proves nothing — the 2.0 prompt assigns
    Family to "a true household task (handbook, volunteer shift,
    background check)", which is precisely Ashley's row.
    """
    if not isinstance(row, dict):
        return False
    pill = str(row.get('child') or row.get('child_name') or '').strip().lower()
    if not pill or pill in ('family', 'unknown', 'both', 'none'):
        return False
    return any(pill == n for n in (world.get('kid_names') or ()))


def trace(row, world, emails=None):
    """Why this row belongs in THIS family's letter, or why we cannot say.

    Returns (kind, reason) where kind is TRACE_ROSTER, TRACE_WORLD,
    TRACE_UNCLEAR, or None for no trace at all. Pure: no DB, no network, no
    model. Never raises — every failure path is a keep.
    """
    try:
        if not isinstance(row, dict):
            return TRACE_UNCLEAR, 'not a row'
        world = world or {}
        if not world.get('roster_known'):
            return TRACE_UNCLEAR, 'nothing on file to trace against'

        text = row_text(row)
        _resolved_sender = ''
        if emails:
            _resolved_sender = _sender_for_row(row, emails)
            if _resolved_sender:
                text = (text + ' ' + _resolved_sender).strip()
        low = text.lower()

        words = [w for w in _WORD_RE.findall(low)
                 if len(w) > 2 and w not in _THIN_STOPWORDS]
        if len(set(words)) < MIN_JUDGEABLE_WORDS:
            return TRACE_UNCLEAR, 'too little text to judge'

        # --- the family's own world ---------------------------------------
        if _child_pill_is_roster_kid(row, world):
            return TRACE_ROSTER, 'kid pill'
        for n in (world.get('kid_names') or ()):
            if len(n) >= 3 and re.search(r'\b' + re.escape(n) + r'\b', low):
                return TRACE_ROSTER, 'kid name'
        # Registered kid names held to the shared matcher's frame rule, so
        # "grace period" does not route to a kid called Grace.
        try:
            from attribution_rules import _registered_names_in_text
            if _registered_names_in_text(
                    text, world.get('kid_first_names') or []):
                return TRACE_ROSTER, 'kid name'
        except Exception:
            pass
        hay = set(_WORD_RE.findall(low))
        hit = (world.get('vocab_tokens') or set()) & hay
        if hit:
            return TRACE_ROSTER, 'school/camp/activity on file'
        for phrase in (world.get('grade_phrases') or ()):
            if re.search(r'\b' + re.escape(phrase) + r'\b', low):
                return TRACE_ROSTER, 'grade on file'

        # --- a sender they know ------------------------------------------
        sender = (_resolved_sender
                  or str(row.get('source_sender') or row.get('sender') or ''))
        if sender:
            try:
                from provenance_floor import (
                    _domain_of, _email_of, _domain_matches, _EDU_DOMAIN_RE,
                )
                addr = _email_of(sender)
                domain = _domain_of(sender)
                if addr and addr in (world.get('sender_patterns') or ()):
                    return TRACE_ROSTER, 'known sender'
                for d in (world.get('sender_domains') or ()):
                    if _domain_matches(domain, d):
                        return TRACE_ROSTER, 'known sender'
                if domain and _EDU_DOMAIN_RE.search(domain):
                    return TRACE_ROSTER, 'school domain'
            except Exception:
                pass

        # --- content she handed us herself -------------------------------
        try:
            from provenance_floor import is_user_submitted
            if is_user_submitted(row):
                return TRACE_ROSTER, 'she sent it to us'
        except Exception:
            pass

        # --- the shared kid world ----------------------------------------
        for label, rx in _KID_WORLD_RES:
            m = rx.search(text)
            if m:
                return TRACE_WORLD, '%s: %s' % (label, m.group(0).lower())
        if _GRADE_BAND_RE.search(text):
            return TRACE_WORLD, 'grade band'

        return None, 'no trace to a kid'
    except Exception as e:
        print(f'[kid-relevance] trace skipped (non-fatal): {e}')
        return TRACE_UNCLEAR, 'error'


def _sender_for_row(row, emails):
    """The sender of the email this row came from, when we can tell.

    2.0 rows carry `source_email_num` (1-based into the prompt's email
    list) rather than a sender string. Fail-soft to ''.
    """
    try:
        num = row.get('source_email_num')
        if num is None:
            return ''
        idx = int(num) - 1
        if 0 <= idx < len(emails):
            em = emails[idx]
            if isinstance(em, dict):
                return str(em.get('sender') or '')
    except Exception:
        pass
    return ''


def evaluate(rows, world, emails=None):
    """Partition rows into (traced, untraced, unclear). Pure."""
    traced, untraced, unclear = [], [], []
    for row in (rows or []):
        kind, reason = trace(row, world, emails=emails)
        if kind is None:
            untraced.append((row, reason))
        elif kind == TRACE_UNCLEAR:
            unclear.append((row, reason))
        else:
            traced.append((row, reason))
    return traced, untraced, unclear
