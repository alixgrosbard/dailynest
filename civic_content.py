"""civic_content.py — ADULT CIVIC / ELECTORAL content has no place in a kid digest.

THE ANCHOR (2026-08-11, lcfreeman@gmail.com). A town newsletter minted a dated
personal to-do out of a municipal notice, and the SMS layer then texted her
"Due tomorrow: If interested in running for City Council as a non-incumbent,
submit candidate nomination paperwork before the extended deadline." Nobody in
that household is running for office. It is not late-arriving kid news, not a
mis-attributed sibling item, not a bad date: it is adult content that should
never have been in a school-inbox digest at all.

WHY THIS IS ITS OWN MODULE and not another line in the community-news guard:
that guard (COMMUNITY_NEWS_DEADLINE_GUARD, built 2026-08-08 for this same
account) answers "is this deadline real", and its answer for an open
opportunity is to null the DATE and KEEP the item. Right call for a school
musical audition. Wrong call for candidate filing paperwork, which is not a
family opportunity with a bad date — it is not family content. Different
question, different module, so neither one's answer has to be bent to cover the
other's case.

THE TEST IS TWO-SIDED, and the second side is the one that matters. Matching
municipal vocabulary is easy; the risk is that a school runs a mock election,
a class holds a student-council vote, or the PTA discusses a school-board
race, and a blunt matcher eats real kid content (the north star: her kid's own
school in the hidden list is a blocking defect, not a precision tradeoff). So
an item is flagged ONLY when it matches adult-civic vocabulary AND carries no
kid hook AND does not hit the explicit school-civics exemption.

The kid-hook test here is deliberately NOT membership_org_filter's generous
one. That module keeps anything containing "meeting", "register" or "sign up",
which is sound for a synagogue newsletter and useless here: "register to vote",
"council meeting" and "candidate sign-up" are the civic vocabulary itself. A
word that appears just as naturally in the content we are trying to catch is
not evidence of a child. So this module asks for a real child signal — a
registered kid's name, an age/grade band, a kid activity_type, an explicit
"your child", or school/camp/class vocabulary.

Every caller hides RECOVERABLY (reason 'adult_civic' → the "We hid the
following items" footer, one tap to bring it back). Nothing here deletes.

Pure and side-effect-free except filter_enabled(), which reads an env var at
call time. No DB, no model, no sender list — a sender list would make this a
per-newsletter patch, and the same municipal notice arrives via a dozen town
newsletters, school listservs and neighborhood digests.
"""
import os
import re

# Adult civic / electoral participation. Each pattern names a thing only an
# adult does with a government, not a thing a parent does for a child.
_CIVIC_RE = re.compile(
    r'\brunning for\b[^.]{0,40}\b(?:office|council|mayor|commission|senate|'
    r'assembly|congress|trustee|selectman|supervisor|alderman)\b'
    r'|\bcandidate\s+(?:nomination|filing|petition|paperwork|statement|forms?)\b'
    r'|\bnomination\s+(?:paperwork|papers|petition|forms?)\b'
    r'|\b(?:city|town|village|county|borough|parish)\s+council\b'
    r'|\bboard\s+of\s+(?:supervisors|selectmen|aldermen|elections)\b'
    r'|\b(?:planning|zoning)\s+(?:commission|board)\b'
    r'|\bballot\s+(?:measure|initiative|proposition)\b'
    r'|\b(?:primary|general|municipal|special|runoff)\s+election\b'
    r'|\bvoter\s+registration\b|\bregister\s+to\s+vote\b'
    r'|\babsentee\s+ballot\b|\bvote[\s-]by[\s-]mail\b'
    r'|\bpolling\s+(?:place|station|location)\b'
    r'|\bcity\s+hall\b|\bincumbent\b'
    r'|\bmayoral\s+candidate\b'
    r'|\bmeet\s+[^.?]{0,60}\bcandidate\b'
    r'|\bcampaign\s+(?:contribution|donation|finance)\b'
    r'|\bpublic\s+hearing\b'
    r'|\bcontact\s+your\s+(?:representative|legislator|council\s?member|'
    r'assembly\s?member|senator)\b',
    re.IGNORECASE)

# SCHOOL CIVICS IS KID CONTENT. A mock election, a student-council race, a
# school-board item — these use the same words and belong to the child's world.
# Checked BEFORE anything else so no civic pattern can reach them.
_SCHOOL_CIVICS_RE = re.compile(
    r'\bstudent\s+(?:council|government|body)\b'
    r'|\bclass\s+(?:president|election|officer)\b'
    r'|\bmock\s+(?:election|trial|congress)\b'
    r'|\bmodel\s+(?:un|united\s+nations|congress)\b'
    r'|\bschool\s+board\b|\bboard\s+of\s+education\b'
    r'|\bdebate\s+(?:team|club)\b'
    r'|\bcivics\s+(?:class|project|assignment)\b'
    r'|\bpta\b|\bpto\b|\bparent[\s-]teacher\b',
    re.IGNORECASE)

# A real child signal. Narrow on purpose (see module docstring): no generic
# "meeting" / "register" / "sign up", because civic content says those too.
_KID_HOOK_RE = re.compile(
    r'\byour\s+(?:child|children|kid|kids|son|daughter|camper|student|scout|'
    r'dancer|player|teen)\b'
    r'|\bages?\s*\d|\bgrades?\s*[k\d]'
    r'|\b\d{1,2}(?:st|nd|rd|th)\s+grade\b'
    r'|\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|'
    r'eleventh|twelfth)\s+grade\b'
    r'|\b(?:pre-?k|kindergarten|preschool|toddler|infant)\b'
    r'|\b(?:school|camp|classroom|teacher|principal|homeroom|recess|'
    r'field\s+trip|permission\s+slip|carpool|dismissal|tuition)\b'
    r'|\b(?:practice|rehearsal|tryout|recital|scrimmage|playdate)\b',
    re.IGNORECASE)

_KID_ACTIVITY_TYPES = {'school', 'sports', 'arts', 'academic',
                       'kid_party', 'camp', 'religious', 'medical'}


def _text(item):
    """Every field a row's own words can live in, across both tables."""
    if not isinstance(item, dict):
        return ''
    return ' '.join(
        str(item.get(k) or '') for k in
        ('title', 'task', 'item', 'description', 'desc', 'snippet',
         'source_subject')
    ).strip()


def is_adult_civic(text):
    """True when the words are about adult participation in government."""
    t = str(text or '')
    if _SCHOOL_CIVICS_RE.search(t):
        return False
    return bool(_CIVIC_RE.search(t))


def has_kid_hook(item, kid_names=()):
    """True when the row carries a real child signal → always keep."""
    t = _text(item)
    tl = t.lower()
    for n in (kid_names or ()):
        n = (n or '').strip().lower()
        if len(n) >= 2 and re.search(r'\b' + re.escape(n) + r'\b', tl):
            return True
    if str(item.get('activity_type') or '').strip().lower() in _KID_ACTIVITY_TYPES:
        return True
    return bool(_KID_HOOK_RE.search(t))


def should_hide(item, kid_names=()):
    """The whole decision, one place, so the retroactive sweep and the
    go-forward pass can never diverge on what this class IS."""
    if not isinstance(item, dict):
        return False
    text = _text(item)
    if not text:
        return False
    if not is_adult_civic(text):
        return False
    return not has_kid_hook(item, kid_names)


def evaluate(items, kid_names=()):
    """Pure. Partition into (kept, would_drop). Mirrors
    membership_org_filter.evaluate's shape so the digest-pipeline call site
    reads the same as the one beside it."""
    kept, would_drop = [], []
    for it in (items or []):
        (would_drop if should_hide(it, kid_names) else kept).append(it)
    return kept, would_drop


def filter_enabled():
    """CIVIC_CONTENT_FILTER. Default OFF → the digest pass logs what it would
    hide and hides nothing. Read at call time (house idiom), so a Render flip
    takes effect on the next digest with no redeploy.

    SUNSET: retire (make unconditional, delete the flag) once it has been ON
    two clean weeks with no civic row appearing in the Hidden footer's recover
    taps — a parent tapping "add it back" on one of these is the signal that
    the class is wrong, not that the flag is. The retroactive sweep
    (/admin/civic-sweep) is one-shot and needs no flag; it is dry-run by
    default and every hide it writes is recoverable."""
    return (os.environ.get('CIVIC_CONTENT_FILTER') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')
