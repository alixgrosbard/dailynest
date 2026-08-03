"""membership_org_filter.py — per-event content filter for MEMBERSHIP / affiliation
orgs (JCC, synagogue, school education foundation, Girl Scouts council, ...).

These senders mix GENERAL org marketing (galas, council news, fundraisers, public
celebrations, donation drives) with REAL child logistics (troop meetings, enrolled
camp/class sessions, ceremonies, pickup times). The family has a real relationship
with the sender, so a SENDER-LEVEL block is unsafe — it would eventually eat the
real "your camper" / troop / graduation email, base-wide and irrecoverably.

So we judge PER EVENT: keep anything with a child-specific hook; flag only the
general org content. Dropped rows are hidden RECOVERABLY (the caller marks them
'family_noise' → "We hid the following items" footer, one-tap recover).

SHADOW-FIRST by construction. `live_enabled` defaults OFF (env flag + allowlist);
until it's on, the caller only LOGS what it would hide. This module is born
deliberately conservative after the 2026-06-07 semantic-reconciliation incident,
where a digest-dropping content filter silently dropped real kid events (Gabe /
Celina) from the founder's digest and had to be emergency-killed. The bar to
ENFORCE a digest drop is: prove it shadow-only on real data first.

Pure + side-effect-free except `live_enabled` (reads an env var). No DB, no model.
"""
import os
import re

from attribution_rules import is_all_school_title

# Founder-only while we prove it shadow-only. Grow after real-data validation.
MEMBERSHIP_ORG_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# Curated affiliation-org SENDERS. Exact-domain match (ccsend subdomain is one
# org, NOT the bare shared root). Extend as the cluster grows; this is the safe
# list precisely because each is a real org the family belongs to.
_MEMBERSHIP_ORG_SENDERS = frozenset({
    'jccmw.org',                                 # JCC Mid-Westchester
    'crsnyc.org',                                # Congregation Rodeph Sholom
    'piedmonteducationfoundation.ccsend.com',    # Piedmont Education Foundation
    'email.girlscouts.org',                      # Girl Scouts council newsletters
    'girlscoutsla.org',
    # --- 2026-08-03, francesmfontaine fleet audit -------------------------
    # Her 1am digest carried "Cocktails and Calypso ($85)", "Gimlets and
    # Gammon Backgammon Evening ($75)", a Hallmark Channel anniversary talk,
    # and NYC Aging's "Talent is Timeless" (a SENIORS' competition). Same
    # shape as the JCC/synagogue cluster this filter was built for: a
    # membership org whose one weekly newsletter carries both adult social
    # programming and real kid programming, so the SENDER can never be
    # blocked and the call has to be per-item.
    # Each verified against her real items before listing (see
    # tests/test_membership_org_venues.py): the adult rows lose their hook
    # and drop, "First day of theater" keeps its hook and survives.
    'colonyclub.org',                            # private social club (adult programming)
    '92ny.org',                                  # 92nd Street Y — adult talks + kids classes
    'mannycantor.org',                           # Manny Cantor Center — community center
    # DELIBERATELY NOT LISTED: sagharborcinema.org. Verified failing in BOTH
    # directions, so adding it would trade one leak for two:
    #   * "Summer Noir: PICKUP On South Street" — an adult film — KEEPS its
    #     hook, because _ENROLLED_LOGISTICS_RE's carpool pattern
    #     (pick[\s-]?up) fires on the film's TITLE;
    #   * "Bend It Like Beckham (35mm) - Kids & Families Matinee" — the one
    #     genuinely kid row — has NO hook and would be dropped.
    # The vocabulary here is tuned for scouting/religious-ed/enrolled
    # programs, not film titles. Revisit only with a hook for
    # "kids/families/all ages" plus a fix for the pickup false-positive.
})

# "Ages 6-9", "grades K-2", "5th grade", "eighth grade", "kindergarten" → child age-band.
_AGE_GRADE_RE = re.compile(
    r'\bages?\s*\d|\bgrades?\s*[k\d]'
    r'|\b\d{1,2}(?:st|nd|rd|th)\s+grade\b'
    r'|\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|'
    r'eleventh|twelfth)\s+grade\b'
    r'|\b(?:pre-?k|kindergarten|toddler|infant)\b',
    re.IGNORECASE)

# Enrolled-program LOGISTICS + program vocabulary. These senders are SPECIFICALLY
# synagogues / JCCs / scouting councils, so religious-ed and scouting program
# terms are high-confidence CHILD signals here — not general marketing. Deliberately
# GENEROUS (bias to keep): the cost of dropping a real enrolled-kid row dwarfs a
# little org-news slipping through. (Recall corpus seeded by the 2026-06-07 review;
# grow it from real SHADOW-log data before flipping live.)
_ENROLLED_LOGISTICS_RE = re.compile(
    # Scouting
    r'\b(?:troop|den|pack|patrol|brownie|daisy|cadette|junior|juliette|'
    r'investiture|bridging|court\s+of\s+honor|world\s+thinking\s+day|'
    r'gold\s+award|silver\s+award|bronze\s+award|cookie|fall\s+product)\b'
    # Religious-ed / synagogue youth
    r'|\b(?:religious\s+school|hebrew\s+school|sunday\s+school|tot\s+shabbat|'
    r'shabbat|mitzvah|consecration|purim|sukkah|maccabiah|shul-?in|'
    r'youth\s+group|confirmation|kindergarten)\b'
    # General enrolled-program logistics
    r'|\b(?:meeting|practice|rehearsal|session|class|lesson|clinic|tryout|'
    r'recital|ceremony|badge|rank|campfire|bunk|cabin|color\s+war|carnival|'
    r'promotion|graduation|moving\s+up)\b'
    r'|\b(?:pick[\s-]?up|drop[\s-]?off|dismissal|carpool)\b'
    r'|\byour\s+(?:camper|child|son|daughter|scout|student|dancer|player|teen)\b'
    r'|\b(?:enroll|register|registration|sign[\s-]?up)\b'
    r'|\bcamp\b',
    re.IGNORECASE)

# activity_type values that are unambiguously about a child.
_KID_ACTIVITY_TYPES = {'school', 'sports', 'arts', 'academic',
                       'kid_party', 'camp', 'religious'}


def _domain_of(sender):
    if not sender:
        return ''
    m = re.search(r'@([a-z0-9.\-]+)', str(sender).lower())
    return m.group(1).rstrip('.>') if m else ''


def is_membership_org_sender(sender):
    return _domain_of(sender) in _MEMBERSHIP_ORG_SENDERS


def _text(item):
    return ' '.join(
        str(item.get(k) or '') for k in
        ('title', 'task', 'item', 'description', 'desc', 'snippet')
    ).strip()


def has_child_specific_hook(item, kid_names=()):
    """True when an event carries a concrete child signal → KEEP. Generous on
    purpose. False only for general org content (gala, council news, fundraiser,
    public celebration) with no enrollment/child tell."""
    if not isinstance(item, dict):
        return True  # never our business → keep
    t = _text(item)
    tl = t.lower()
    _registered = {(n or '').strip().lower() for n in (kid_names or ())
                   if (n or '').strip()}
    # NOTE (2026-06-07): we deliberately do NOT treat the row's ATTRIBUTION (its
    # child_name) as a keep signal here. The whole-base audit proved attribution
    # is corrupt for exactly these senders — a school-binding stamps an entire
    # synagogue/JCC feed onto one enrolled kid (every CRS email -> "Cody"), so
    # trusting it kept the org's adult content ("Daytime Mah Jongg", "Judaism
    # 101") forever. We judge by CONTENT instead. A real kid event is still kept
    # by the hooks below (kid NAMED IN THE TITLE, age/grade, kid activity_type,
    # all-school, or enrolled-program/religious/scouting vocab), and any miss is
    # recoverable via the Hidden footer.
    # 1. names a registered kid IN THE CONTENT (the reliable signal).
    for n in _registered:
        if len(n) >= 2 and re.search(r'\b' + re.escape(n) + r'\b', tl):
            return True
    # 2. age/grade band.
    if _AGE_GRADE_RE.search(t):
        return True
    # 3. clearly-kid activity_type.
    if str(item.get('activity_type') or '').strip().lower() in _KID_ACTIVITY_TYPES:
        return True
    # 4. all-school title (field day, PTA, open house, ...).
    try:
        if is_all_school_title(t):
            return True
    except Exception:
        pass
    # 5. enrolled-program logistics vocabulary.
    if _ENROLLED_LOGISTICS_RE.search(t):
        return True
    return False


def evaluate(items, kid_names=()):
    """Pure. Partition into (kept, would_drop). ONLY membership-org-sender items
    are ever judged; everything else is kept untouched. would_drop = membership-org
    items with NO child-specific hook. The caller decides shadow (log) vs enforce
    (hide recoverably)."""
    kept, would_drop = [], []
    for it in (items or []):
        if (isinstance(it, dict)
                and is_membership_org_sender(it.get('source_sender') or it.get('sender') or '')
                and not has_child_specific_hook(it, kid_names)):
            would_drop.append(it)
        else:
            kept.append(it)
    return kept, would_drop


def user_in_allowlist(email):
    return (email or '').lower().strip() in MEMBERSHIP_ORG_ALLOWLIST


def live_enabled(email):
    """ENFORCE (actually hide) for ALL users when the env master-switch is ON.
    Default OFF → shadow. Fails closed.

    Ramped from founder-only to all-users 2026-06-07 after the whole-base audit
    (/admin/membership-org-audit, 47 users) confirmed the would-hide list is clean
    — every flagged row is a general org offering/promo, no real on-schedule kid
    row. MEMBERSHIP_ORG_ALLOWLIST is kept (dead-but-parked) for one-line rollback;
    the env var stays the master kill-switch. Every drop is recoverable (Hidden
    footer), so a future mis-flag self-corrects on one tap."""
    v = (os.environ.get('MEMBERSHIP_ORG_FILTER_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def shadow_enabled(email):
    """Whether the per-event pass runs at all (logs in shadow / enforces when
    live). All users as of the 2026-06-07 ramp; the pass drops nothing unless
    live_enabled. Lightweight: one children fetch + pure regex, no AI."""
    return True
