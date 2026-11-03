"""attribution_rules.py

Shared module for kid-attribution + marketing-suppression rules.
Used by both the parser (forward defense) and the retroactive
re-attribution endpoint (cleans up existing DB rows).

Two public functions:

  is_all_school_title(title) -> bool
      True when the title indicates a school-wide / all-grades /
      parent-organization event that should NOT be tagged on a
      specific kid. Drives both the parser validator and the
      retroactive backfill.

  is_marketing_sender(sender) -> bool
      True when the sender domain matches marketing prefixes
      (mg.*, marketing.*, news.*, promo.*) or known commercial
      bulk-mail domains (Chuck E. Cheese, Eventbrite marketing,
      etc.). Drives smart_scanner Tier 2 exclusion AND the
      retroactive hidden-mark pass.

Anchor: Neha Ruch's 2026-05-29 audit showed 11:1 Bodie:Lyla
attribution ratio. Most of the Bodie items were either
school-wide ECFS events that should be Family, or Chuck E. Cheese
/ Eventbrite marketing that should never have surfaced as events
at all.
"""
from __future__ import annotations

import os
import re
from typing import Optional


# =================================================================
# ALL-SCHOOL TITLE DETECTOR
# =================================================================

# Compiled once at module load — these patterns match a SCHOOL-WIDE
# or ALL-GRADES signal that means "default to Family, not a
# specific kid" when the parser has no other strong signal.
#
# IMPORTANT: only add patterns that are universal (work for any
# school). Per-school strings (specific committee names, etc.)
# belong in a per-user override table, not here.

_ALL_SCHOOL_PATTERNS = [
    # Explicit "All School" / "All-School" / "all-school" prefix or substring
    re.compile(r'\ball[\s\-]?school\b', re.IGNORECASE),

    # All grades / all students / all families / all parents
    re.compile(r'\ball\s+(?:grades?|students?|families|parents?|kids?|children)\b',
               re.IGNORECASE),
    re.compile(r'\bfor\s+all\s+grades?\b', re.IGNORECASE),

    # School-wide / schoolwide
    re.compile(r'\bschool[\s\-]?wide\b', re.IGNORECASE),

    # Closing assembly / closing ceremony
    re.compile(r'\bclosing\s+(?:assembly|ceremony|exercises)\b', re.IGNORECASE),

    # Family Friday / Family Night / Family Day — but ONLY when they are
    # the LEADING event name. The `^` start anchor is what does this: some
    # schools use "Family Friday" as the name of a class-specific series
    # (e.g. "Lyla -- Family Friday: 1C Inclusive Playground"), and because
    # that title starts with the kid name (not "family"), the ^family anchor
    # does NOT match, so the kid attribution is preserved. A leading
    # "Family Friday Potluck" (no kid prefix) DOES match and routes to Family.
    # (Corrected 2026-05-29 audit: an earlier comment here described a
    # `(?=:|\s|$)` lookahead that the regex never actually contained — the
    # start anchor alone provides the leading-only behavior.)
    re.compile(r'^family\s+(?:friday|night|day|event)\b', re.IGNORECASE),

    # Last day of school / classes
    re.compile(r'\blast\s+day\s+of\s+(?:school|classes)\b', re.IGNORECASE),
    re.compile(r'\bend\s+of\s+(?:school\s+year|year)\b', re.IGNORECASE),

    # Field Day (school-wide tradition)
    re.compile(r'\bfield\s+day\b', re.IGNORECASE),

    # Homecoming (Meg Vlasto, delivered 2026-09-22: "ECFS Homecoming"
    # tagged Charlie off his class's weekly note; the whole school goes)
    re.compile(r'\bhomecoming\b', re.IGNORECASE),

    # Memorial Day / Holiday school closures
    re.compile(r'\bmemorial\s+day\b', re.IGNORECASE),

    # P+T (Parent + Teacher), PTA, PTO, PTSA, Parent Teacher,
    # Parents Association events
    re.compile(r'\bp[\+\s]?t\b', re.IGNORECASE),  # "P+T" or "P T"
    re.compile(r'\bpta\b|\bpto\b|\bptsa\b', re.IGNORECASE),
    re.compile(r'\bparents?\s+(?:teachers?|association|committee)\b', re.IGNORECASE),
    re.compile(r'\bparent[\s\-]+teacher\b', re.IGNORECASE),

    # Community conversation / Town hall / Open house — parent
    # events that apply across grades
    re.compile(r'\bcommunity\s+conversation\b', re.IGNORECASE),
    re.compile(r'\btown\s+hall\b', re.IGNORECASE),
    re.compile(r'\bopen\s+house\b', re.IGNORECASE),

    # Tech Working Group, AI Companions, parent-tech sessions
    re.compile(r'\btech\s+working\s+group\b', re.IGNORECASE),

    # Fall Registration / Enrichment Fair — school-wide enrollment
    re.compile(r'\b(?:fall|spring|summer)\s+registration\b', re.IGNORECASE),
    re.compile(r'\benrichment\s+fair\b', re.IGNORECASE),
    re.compile(r'\bafter[\s\-]?school\s+(?:programming|enrichment)\b', re.IGNORECASE),

    # Pride March with school / school march
    re.compile(r'\bpride\s+march\b', re.IGNORECASE),

    # All-school library / catalog / handbook
    re.compile(r'\b(?:school|library)\s+(?:catalog|handbook|directory)\b',
               re.IGNORECASE),
    re.compile(r'\blibrary\s+books?\b', re.IGNORECASE),  # "library books must be returned"

    # School closed / no school / snow day / shelter in place
    re.compile(r'\bschool\s+closed\b', re.IGNORECASE),
    re.compile(r'\bno\s+school\b', re.IGNORECASE),

    # Shabbat dinner, Mass, Diwali, religious all-school
    re.compile(r'\b(?:all[\s\-]?school|school[\s\-]?wide)\s+(?:shabbat|dinner|mass|service)\b',
               re.IGNORECASE),
    # Shabbat dinner alone is a school-wide signal when paired with "All"
    re.compile(r'\ball\s+school\s+shabbat\b', re.IGNORECASE),
]


# SHARED_SCHOOL_FAMILY_FLOOR (default OFF) — the first/last-day asymmetry.
#
# The list above has known "last day of school" since it was written and has
# never known "first day of school", so the single most important school date
# of the year was not a school-wide title at all. Founder 2026-08-26: her
# 8:16am letter put "Ethical Culture Fieldston School: First day of school" on
# Lucie alone, and both Jack and Lucie are registered at that school.
#
# Kept in its own list, read ONLY by the shared-school floor, rather than
# appended to _ALL_SCHOOL_PATTERNS. is_all_school_title has ~20 callers and none
# of them asks the shared-school question: step 6c of the parser
# (apply_attribution_rules) relabels an all-school title to Family with no
# sibling test, which would take a sole enrollee's picture day off that kid and
# break the "one kid at that school keeps their name" half of the bar; and
# digest_sender._v2_is_general_school would move first-day and picture-day rows
# into the compact General School block for every family. Widening the shared
# detector would buy nothing the floor does not already do and would move bytes
# in letters this bug never touched.
#
# Deliberately NOT here: bare "orientation" (her own "Pre-K Orientation for
# Parents" is genuinely Lucie's), and "half day" / "early dismissal" (a
# schedule disruption owns its own path, and real ones arrive grade-banded —
# "K-5 Early Release").
_FIRST_DAY_PATTERNS = [
    re.compile(r'\bfirst\s+day\s+of\s+(?:school|classes)\b', re.IGNORECASE),
    re.compile(r'\b(?:first|last)\s+day\s+of\s+.{0,24}school\s+year\b',
               re.IGNORECASE),
    re.compile(r'\bopening\s+day\s+of\s+school\b', re.IGNORECASE),
    re.compile(r'\bback[\s\-]?to[\s\-]?school\s+night\b', re.IGNORECASE),
    re.compile(r'\b(?:picture|photo)\s+day\b', re.IGNORECASE),
    re.compile(r'\bcurriculum\s+night\b', re.IGNORECASE),
    re.compile(r'\bmeet[\s\-]the[\s\-]teachers?\b', re.IGNORECASE),
]


def shared_school_family_floor_enabled() -> bool:
    """Gate for the shared-school Family floor, vocabulary included.
    One flag so a single unset rolls the whole thing back.
    Read at call time."""
    return os.environ.get(
        'SHARED_SCHOOL_FAMILY_FLOOR', '').strip().lower() in (
            '1', 'true', 'yes', 'on')


def is_whole_school_title_for_floor(title: Optional[str]) -> bool:
    """The floor's own whole-school test: everything the shared detector already
    knows, PLUS the start-of-year vocabulary it never learned. Only the floor
    reads this, so a match can do exactly one thing — hand a whole-school date
    at a shared school to the household."""
    if is_all_school_title(title):
        return True
    if not title or not isinstance(title, str):
        return False
    if not shared_school_family_floor_enabled():
        return False
    return any(pat.search(title) for pat in _FIRST_DAY_PATTERNS)


def is_all_school_title(title: Optional[str]) -> bool:
    """True when title indicates a school-wide / all-grades /
    parent-organization event that should be tagged Family, not
    a specific kid."""
    if not title or not isinstance(title, str):
        return False
    for pat in _ALL_SCHOOL_PATTERNS:
        if pat.search(title):
            return True
    return False


# =================================================================
# MARKETING SENDER DETECTOR
# =================================================================

# Subdomain prefixes that are universal across bulk-mail platforms.
# mg.chuckecheese.com -> mg. prefix
# marketing@plans.eventbrite.com -> marketing@plans. + eventbrite
# news@ecfs.org -> NEWS prefix BUT ecfs is a school, exempt
#
# Strategy: prefix matches AS WELL AS being on a known marketing
# platform (eventbrite plans, klaviyo, sendgrid promo subdomains).
# Schools using Mailchimp on a school domain (news@ecfs.org) are
# NOT caught here because the domain itself (ecfs.org) is not in
# the bulk-mail platform list.

_MARKETING_SUBDOMAIN_PREFIXES = (
    'mg.',          # Mailgun (chuckecheese)
    'marketing.',
    'promo.',
    'promotion.',
    'promotions.',
    'newsletter.',
    'news.',        # Caveat: news@school.org would NOT match this since
                    # the .org exemption below catches school domains
    'mail.',
    'email.',
    'plans.',       # Eventbrite marketing uses plans.eventbrite.com
    'updates.',
    'offers.',
    'deals.',
    'shop.',
    'store.',
    # B-23 expansion (2026-05-29 audit of post-B-20 data)
    'transactional.',   # often marketing-wrapped despite the name
    'campaigns.',
    'campaign.',
    'offer.',           # singular
    'specials.',
    'sale.',
    'rewards.',
    'loyalty.',
    'members.',
    'discount.',
    'mailer.',
    'broadcast.',
)

# Specific commercial domains that pure-spam parents (Chuck E.
# Cheese is a national chain; the long tail is captured by the
# prefix match above + the existing A1 dismiss-rule).
_MARKETING_DOMAINS = (
    # Restaurants / kid-targeted entertainment.
    # NOTE (V7, 2026-05-29 audit): bare 'chuckecheese.com' is intentionally
    # NOT listed. Real birthday-party booking confirmations arrive from
    # party@chuckecheese.com, and the scanner deliberately admits them
    # (EXCLUDE_SENDER_DOMAINS only carries the marketing subdomain
    # mg.chuckecheese.com). Listing the bare domain here re-hid those
    # confirmations into the parser's marketing sidecar — exactly the
    # case the scanner was tuned to keep. The marketing subdomain is still
    # suppressed via the 'mg.' prefix in _MARKETING_SUBDOMAIN_PREFIXES.
    'doordash.com',
    'ubereats.com',
    'grubhub.com',
    'seamless.com',
    # Bulk-mail platforms (marketing subdomains)
    'plans.eventbrite.com',
    'marketing.eventbrite.com',
    'em.eventbrite.com',
    'klaviyomail.com',
    'sendgrid.net',
    'mailgun.org',
    'mcsv.net',     # Mailchimp tracking subdomain
    # Ticketing / events marketing
    'ticketmaster.com',
    'vivid-seats.com',
    'stubhub.com',
    'mail.ticketmaster.com',
    # Toy / kid-product brands (mailing lists)
    'e.lego.com',
    'email.lego.com',
    'mail.hasbro.com',
    'melissa-doug.com',
    'shop.mattel.com',
    'pottery-barn-kids.com',
    'email.crateandbarrel.com',
    # Founder spot-check 2026-08-01 (allison.hamilton33, Aug 1 punch list Fix
    # 1): a Five Below promo ("free... customize... stickers & markers") had
    # wording that didn't match the STRONG_NEGATIVE_KEYWORDS commerce veto in
    # smart_scanner.py, so it slipped through content-only detection while two
    # sibling Five Below emails (caught on keywords) were correctly hidden.
    # Domain-based match closes that gap regardless of wording, same pattern
    # as the other retail/toy brands above. (email.fivebelow.com needs no
    # explicit entry -- already covered by the 'email.' subdomain-prefix rule
    # below, since fivebelow.com doesn't get the .org/.edu school exemption.)
    'e.fivebelow.com',
    # Public-attraction marketing newsletters — mass "what's on" blasts (Pride
    # month kickoff, Juneteenth, sing-alongs, garden tours) that get over-
    # extracted into a flood of Family events. Confirmed marketing senders, NOT
    # a kid's enrolled program (cross-base audit 2026-06-04). Cultural venues +
    # an editorial family-events newsletter; each verified to carry only generic
    # programming, not logistics for an enrolled class/camp.
    # NOTE: guggenheim.org is deliberately NOT listed — the Guggenheim runs a
    # day camp, so a wholesale drop would kill a real camper's logistics.
    'brooklynkids.org',          # Brooklyn Children's Museum
    'cmom.org',                  # Children's Museum of Manhattan
    'nybg.org',                  # NY Botanical Garden (tours / exhibitions)
    'licm.ccsend.com',           # Long Island Children's Museum (gala blast)
    'newyorkfamily.com',         # editorial "what's on for families" roundup
    # Founder spot-check 2026-06-07 (leak report, class 1): pure third-party
    # "what's-on" roundups, a far-away museum blast, a municipal newsletter, and
    # a promo-blast tennis center. No school division for this audience -> same
    # conditional venue treatment as the cultural venues above.
    'mommypoppins.com',          # editorial NYC family-itinerary roundup (+ sponsored ads)
    'macaronikid.com',           # weekly family-fun roundup, every locale (NYC UES, Hamptons, ...)
    'pjlibrary.org',             # free-book program promo blasts (scavenger hunt, microgrants)
    'ccmnh.ccsend.com',          # Cape Cod Museum of Natural History — EXACT subdomain only;
                                 # NEVER bare ccsend.com (shared Constant Contact ESP root).
    'centralparktenniscenter.com',  # offers@ promo blast ("Summer Camp" advert, "sign up now")
    'meatpacking-district.com',  # neighborhood "what's-on" roundup ("Meatpacking Playbook")
    'thefashionclass.com',       # kids' fashion studio that mass-blasts promo. Founder-directed
                                 # block; conditional, so an ENROLLED family still gets it.
    'civicplus.com',             # municipal newsletter platform (Village of Scarsdale, et al.).
                                 # Founder-accepted base-wide block (2026-06-07) despite the
                                 # parks-and-rec collision risk; conditional guard keeps an
                                 # enrolled-token rec email.
    # PET-CARE businesses (2026-08-03, allison.hamilton33 fleet audit). Dog
    # boarding/daycare franchises use vocabulary IDENTICAL to a kids' day
    # camp — "camp", "camp report", "daycare", "book your stay", even
    # "Camp Counselor" for their staff. The scanner's positive camp tiers
    # therefore admit them, and the parser then attributes the resulting
    # items to a roster child: Camp Bow Wow Alpharetta's "The Camp Report
    # for August" produced four action items ("vote for us in Best of
    # Georgia", "refer a friend with a dog", "book boarding early") all
    # stamped with a 7-year-old's name and evidence 'named_in_source'.
    # This is a CLASS, not one sender — Camp Bow Wow alone is a ~200-
    # location franchise, and every customer with a dog is exposed. Listed
    # here rather than as a new scanner rule (rule moratorium): these are
    # commercial senders, which is exactly what this list is for.
    # Conditional, so an enrolled-token email would still survive.
    'campbowwow.com',
    'dogtopia.com',
    'petsmart.com',
    'petco.com',
    'bestfriendspetcare.com',
    # Sports / media
    'news.mlb.com',
    'mail.nfl.com',
    'newsletter.nba.com',
    'shop.disney.com',
    'parents.com',  # editorial newsletters — not action
    # Travel / family marketing
    'email.hilton.com',
    'mail.marriott.com',
    'orbitz.com',
    'kayak.com',
)

# Camp / activity BOOKING-PLATFORM registrable roots. Camps routinely
# send real logistics (confirmations, cabin assignments, packing lists,
# day-off notices) from transactional subdomains like mail./email./
# news./members. of these platforms. Because is_marketing_sender runs
# at scanner Tier 2.1 — ABOVE every positive tier (school-token,
# kid-name, keyword) — flagging those subdomains silently drops the
# camp email before its schedule attachment is ever fetched. Exempt the
# platform ROOT here; the platform's own promo (sales, photo-package
# upsells) is still caught downstream on subject/label (scanner Tier
# 6/6.5 + the AI classifier). Named platforms only — never "any .com".
_CAMP_PLATFORM_ROOTS = frozenset({
    'campspot.com', 'ultracamp.com', 'campminder.com', 'campbrain.com',
    'campdoc.com', 'iclasspro.com', 'campwise.com', 'daysmartrecreation.com',
    'activenetwork.com', 'jackrabbitclass.com', 'jackrabbittech.com',
    'hisawyer.com', 'sawyer.com',
    # campsite-mail.com — the transactional ESP for Camp Software's CampSite
    # platform (Mohawk Day Camp et al. mail via mail.campsite-mail.com). The
    # 'mail.' prefix tripped is_marketing_sender's subdomain heuristic, silently
    # hiding 88 real-logistics items (packing lists, materials-fee notices, bus
    # details, 'labeled rain jacket due 7/6') across 8 users. Prod audit
    # 2026-07-08 (/admin/sql): the ONLY genuine booking-platform gap — camp.com
    # (toy retailer), idtechonline.com (camp's own promo domain, not a booking
    # platform), ce-go.com (therapist CE), kidcreatestudio.com (art-studio promo)
    # were all confirmed correctly-hidden marketing, NOT added. myschoolapp.com
    # (school logistics) isn't hidden at all (bare domain, no marketing subdomain
    # prefix), so no gap there either.
    'campsite-mail.com',
})


# Cultural-venue marketing domains (a subset of _MARKETING_DOMAINS) and the
# auto-learned senders are "CONDITIONAL": at the scanner they are dropped UNLESS
# the email is about this household's enrolled program (an enrolled school/camp/
# activity token appears). That keeps the system from going permanently blind to
# a venue that later enrolls a kid (e.g. a museum day camp) — a now-relevant email
# gets through, produces a named-kid event, and the nightly learner's interlock
# then auto-clears the sender. Pure-commercial entries (DoorDash, Lego) are NOT
# conditional. See the 2026-06-05 learned-marketing spec.
_VENUE_DOMAINS = frozenset({
    'brooklynkids.org', 'cmom.org', 'nybg.org', 'licm.ccsend.com',
    'newyorkfamily.com',
    # Founder spot-check 2026-06-07 (leak report, class 1) — conditional so they
    # un-blind the moment a kid actually enrolls (matching enrolled token in body).
    'mommypoppins.com', 'macaronikid.com', 'pjlibrary.org',
    'ccmnh.ccsend.com', 'centralparktenniscenter.com', 'civicplus.com',
    'meatpacking-district.com', 'thefashionclass.com',
})

# Per-account learned domains. Empty unless LEARNED_MARKETING_ENABLED is on
# and that account has been refreshed. A missing account never reads another
# account's rows, and never reads the old shared set.
_LEARNED_BY_ACCOUNT = {}
_learned_refresh_state = {}


def learned_marketing_enabled() -> bool:
    import os
    return (os.environ.get('LEARNED_MARKETING_ENABLED', '') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def set_learned_marketing_domains(domains, user_id=None) -> None:
    """Replace one account's in-process learned domains.

    No account clears every account's set. It does not install a shared set.
    """
    global _LEARNED_BY_ACCOUNT
    uid = str(user_id or '').strip()
    cleaned = {(d or '').lower().strip() for d in (domains or set()) if d}
    if not uid:
        _LEARNED_BY_ACCOUNT = {}
        return
    if cleaned:
        _LEARNED_BY_ACCOUNT[uid] = cleaned
    else:
        _LEARNED_BY_ACCOUNT.pop(uid, None)


def learned_domains_for(user_id=None):
    """This account's learned domains. No account means none."""
    uid = str(user_id or '').strip()
    if not uid:
        return set()
    return set(_LEARNED_BY_ACCOUNT.get(uid) or ())


def refresh_learned_marketing_domains(db, user_id=None, ttl: int = 600) -> None:
    """Refresh one account's learned domains at most once per `ttl` seconds.

    No-op (and clears every account) when LEARNED_MARKETING_ENABLED is off.
    No account loads nothing: there is no shared set to refresh.
    """
    import time
    if not learned_marketing_enabled():
        if _LEARNED_BY_ACCOUNT:
            set_learned_marketing_domains(set())
        return
    uid = str(user_id or '').strip()
    if not uid:
        return
    now = time.monotonic()
    prev = _learned_refresh_state.get(uid, 0.0)
    if now - prev < ttl and uid in _LEARNED_BY_ACCOUNT:
        return
    try:
        set_learned_marketing_domains(
            db.get_active_marketing_domains(user_id=uid), user_id=uid)
        _learned_refresh_state[uid] = now
    except Exception as e:
        print(f"[marketing] learned refresh failed (non-fatal): {e}")


def _domain_of(sender: Optional[str]) -> str:
    if not sender:
        return ''
    m = re.search(r'@([a-z0-9\.\-]+)', str(sender).lower())
    return m.group(1).rstrip('.>') if m else ''


def marketing_drop_decision(sender: Optional[str], email_text: str = '',
                            household_tokens=(), user_id=None) -> bool:
    """Scanner-side drop decision (True = drop the email pre-extraction). Like
    is_marketing_domain_strict, but a CONDITIONAL domain (venue or learned) is
    KEPT when the email carries one of this household's enrolled-program tokens —
    the 'unless it's about my kid' guard that keeps the system from going blind."""
    domain = _domain_of(sender)
    if not domain:
        return False
    if '.'.join(domain.split('.')[-2:]) in _CAMP_PLATFORM_ROOTS:
        return False
    learned = learned_domains_for(user_id)
    if domain not in _MARKETING_DOMAINS and domain not in learned:
        return False
    conditional = domain in _VENUE_DOMAINS or domain in learned
    if conditional:
        # The 'unless it's about my kid' guard. A CONDITIONAL domain (venue or
        # learned) drops only when we can PROVE it's not about this family's
        # kids — i.e. we have enrolled-program tokens and none matched.
        #
        # Finding #6: an empty token set (no kid info entered, or a school name
        # that compressed below the token min-length) previously fell through
        # to the unconditional `return True` and dropped these domains for
        # exactly the accounts with the least data — e.g. the town Parks & Rec
        # 'Fall Youth Sports Registration' via civicplus.com. With no tokens we
        # cannot prove the email is NOT about the kid, so a conditional domain
        # is NOT droppable here: route it to the AI. Unconditional retail
        # domains (below) still drop regardless of tokens.
        if not household_tokens:
            return False
        t = (email_text or '').lower()
        if any(tok and tok in t for tok in household_tokens):
            return False  # about my kid -> keep, let it through
    return True


def is_marketing_sender(sender: Optional[str], user_id=None,
                        include_learned: bool = True) -> bool:
    """True when the sender's domain looks like bulk-mail marketing
    infrastructure (not a legitimate school/parent/personal sender).

    Accepts either the raw header form ('"Name" <user@domain.com>')
    or just the email address.

    Learned domains belong to one account. With no account, only the
    fixed lists count. `include_learned=False` answers from the fixed
    lists only, even when an account is named. The writer bake-off
    judge uses that so one family's learning is never evidence against
    another family's letter.
    """
    if not sender:
        return False
    s = str(sender).lower()
    # Extract @domain.tld part. Robust to noise in name fields.
    m = re.search(r'@([a-z0-9\.\-]+)', s)
    if not m:
        return False
    domain = m.group(1).rstrip('.>')

    # Camp/activity booking platforms carry real logistics on their
    # mail./email./news. subdomains — exempt the registrable root so
    # Tier 2.1 doesn't drop them before the positive scanner tiers run.
    # (Their actual promos are caught downstream on subject/label.)
    root = '.'.join(domain.split('.')[-2:])
    if root in _CAMP_PLATFORM_ROOTS:
        return False

    # Fixed commercial lists, plus this account's learned rows when asked.
    learned = learned_domains_for(user_id) if include_learned else set()
    if domain in _MARKETING_DOMAINS or domain in learned:
        return True

    # Subdomain prefix match — only when there's a clear .COMPANY.TLD
    # structure (catches mg.chuckecheese.com but doesn't accidentally
    # match short school domains).
    for prefix in _MARKETING_SUBDOMAIN_PREFIXES:
        if domain.startswith(prefix):
            # Don't match school domains that happen to use 'news.'
            # in their subdomain — e.g. 'news.ecfs.org' would be
            # caught by 'news.'. Whitelist common school TLDs.
            if domain.endswith('.org') or domain.endswith('.edu'):
                # Schools use .org / .edu — bulk marketers rarely do.
                # 'news.ecfs.org' shouldn't trigger; 'mg.chuckecheese.com' should.
                continue
            return True

    return False


def is_marketing_domain_strict(sender: Optional[str], user_id=None) -> bool:
    """HIGH-CONFIDENCE marketing check for PRE-AI hard drops only.

    Unlike is_marketing_sender (the broad subdomain-prefix heuristic), this
    fires ONLY on explicitly-listed known-marketing domains. The prefix
    heuristic over-matches real camp/school/studio senders that merely send
    from a .com bulk-mail subdomain (mail./email./news.) and silently drops
    them before any kid check (audit Finding P0 #1: a camp on
    hi@email.steveandkate.com was deleted on sight). The scanner uses THIS
    function for its pre-AI Tier 2.1 drop so those legitimate senders fall
    through to the positive tiers + the AI classifier; genuine marketing is
    still caught downstream by Gmail's CATEGORY_PROMOTIONS suppression and
    the AI. The broad heuristic remains available for other callers.
    """
    if not sender:
        return False
    s = str(sender).lower()
    m = re.search(r'@([a-z0-9\.\-]+)', s)
    if not m:
        return False
    domain = m.group(1).rstrip('.>')
    root = '.'.join(domain.split('.')[-2:])
    if root in _CAMP_PLATFORM_ROOTS:
        return False
    return domain in _MARKETING_DOMAINS or domain in learned_domains_for(user_id)


# =================================================================
# RETAIL / PROMO LEAK DETECTOR  (MARKETING_LEAK_FIX, default-OFF)
# =================================================================
# Born from the 2026-06-28 founder leak report: a Dick's Sporting Goods
# golf-ball promo led the AI narrative on two digests AND rendered as a
# "General School" item; an Instacart "$10 off" coupon led another digest;
# a "Tordre" clothing-brand email rendered as a fabricated "Family" event
# at "4 pm". None were caught because (a) the sending domains aren't in
# _MARKETING_DOMAINS, and (b) the EXTRACTED item titles ("Tordre", a bare
# brand name) carried no promo token for the downstream content guard.
#
# This is a HIGH-PRECISION, PRE-AI drop signal, used by the scanner ONLY
# behind a default-OFF env flag (the caller owns the flag — this function
# reads no env). It is deliberately conservative: two independent
# high-confidence signals, school + camp senders always exempt, and the
# scanner only consults it on the RESIDUE that no positive auto-include
# tier (school token, kid name, AUTO_INCLUDE keyword, learned-positive,
# camp force-include) wanted. The 945-item over-suppression incident is
# why it is narrow + flag-gated.

# Registrable roots of national RETAIL brands that mass-blast promos to
# parents. Subdomain-tolerant (e.dickssportinggoods.com -> root match).
# Curated — NOT "any .com". Add only verified retail-promo brands.
_RETAIL_BRAND_ROOTS = frozenset({
    # --- the three founder specimens (2026-06-28) ---
    'dickssportinggoods.com', 'dcsg.com',   # Dick's Sporting Goods + its ESP root
    'instacart.com',                         # Instacart coupon blasts
    'tordre.com',                            # Tordre apparel
    # --- sporting goods / athletic apparel ---
    'nike.com', 'adidas.com', 'underarmour.com', 'lululemon.com',
    'athleta.com', 'reebok.com', 'newbalance.com', 'footlocker.com',
    'academy.com', 'rei.com',
    # --- general apparel / fashion retail ---
    'gap.com', 'oldnavy.com', 'bananarepublic.com', 'jcrew.com',
    'jcrewfactory.com', 'hm.com', 'zara.com', 'uniqlo.com', 'nordstrom.com',
    'macys.com', 'kohls.com', 'gymboree.com', 'carters.com', 'oshkosh.com',
    'childrensplace.com', 'justice.com', 'aeropostale.com', 'pacsun.com',
    # --- big-box / general merchandise / home ---
    'target.com', 'walmart.com', 'bestbuy.com', 'wayfair.com',
    'overstock.com', 'bedbathandbeyond.com', 'kohlsemail.com',
    # --- grocery / food delivery / coupons ---
    'instacartemail.com', 'gopuff.com', 'shipt.com', 'misfitsmarket.com',
    # --- drug / pharmacy / beauty retail ---
    'cvs.com', 'walgreens.com', 'sephora.com', 'ulta.com', 'bathandbodyworks.com',
    # --- pet / hobby retail ---
    'chewy.com', 'petsmart.com', 'petco.com', 'michaels.com', 'joann.com',
    # --- bags / backpacks / school-supply DTC brands (pilot finding
    #     2026-08-06: STATE Bags' "Our biggest Back to School yet" blast,
    #     sent from send.statebags.com, minted 3 action items straight
    #     from ad copy -- prices, a waitlist, "act soon if interested") ---
    'statebags.com',
    # --- 2026-08-14 manual-QA leakers (51 junk items hand-verified across
    #     the last 3 weeks of real new customers; telemetry, not guessed).
    #     One account carried ~30 Groupon "code SUMMER" deal to-dos; others
    #     had Office Depot weekly-deal blasts, a Skechers bundle, Sam's Club
    #     product-review requests, an Epoch Times promo. Deliberately NOT
    #     added: kidsbowlfree.com, chuckecheese.com, lifetouch (real kid
    #     content ships from those senders; their promo items are handled
    #     at item level, never by a sender block). ---
    'groupon.com', 'livingsocial.com',
    'officedepot.com', 'officemax.com',
    'skechers.com', 'baseballism.com',
    'samsclub.com', 'costco.com',
    'theepochtimes.com', 'epochtimes.com',
    'hipcamp.com', 'splendid.com',
})

# HIGH-PRECISION promo SUBJECT tells. Each alternative on its own is a
# near-certain marketing signal. Superset-of-intent vs the scanner's
# existing _SUBJECT_PROMO_REGEX: adds the phrasings the founder specimens
# used that the old regex missed ("expires tonight", "Buy 2 for $100",
# bare "coupon").
# PARKED — NOT USED. The subject-tell path was removed from marketing_leak_drop
# after the 2026-06-28 adversarial review found it dropped real kid mail
# (fundraisers, first-contact camps) while catching none of the founder
# specimens. Kept for reference only; if ever revived it must FIRST exempt
# personal-domain senders (gmail/yahoo/icloud) and drop the high-FP
# alternatives (free shipping / bare coupon / the 'order' verb), per that review.
_LEAK_SUBJECT_PROMO_RE = re.compile(
    r'\b\d{1,3}\s*%\s*off\b'                              # 20% off
    r'|\b(?:up\s+to|extra)\s+\d{1,3}\s*%\b'              # up to 50% / extra 25%
    r'|\bbogo\b|\bbuy\s+one\s+get\s+one\b'                # BOGO
    r'|\bbuy\s+\d+\s+(?:for|get)\b'                       # "Buy 2 for $100" / "buy 2 get 1"
    r'|\$\s?\d+(?:\.\d{1,2})?\s*off\b'                    # $10 off
    r'|\bsave\s*\$\s?\d+\b'                               # save $50
    r'|\bsitewide\b|\bclearance\b|\bflash\s+sale\b'       # sitewide / clearance / flash sale
    r'|\b(?:sale|offer|deal|coupon|discount)s?\s+(?:ends?|expires?)\b'  # sale ends / coupon expires
    r'|\bexpires?\s+(?:tonight|today|soon|midnight|at\s+\d)'  # expires tonight 11:59PM
    r'|\bends\s+(?:tonight|today|midnight|soon)\b'         # ends tonight
    r'|\bcoupons?\b|\bpromo\s+code\b|\bdiscount\s+code\b'  # coupon / promo code
    r'|\bfree\s+shipping\b'                                # free shipping
    r'|\b(?:last|final)\s+(?:day|chance|hours?)\s+to\s+(?:save|shop|buy|order|grab)\b'
    r'|\blimited[\s-]time\s+offer\b',                      # limited-time offer
    re.IGNORECASE,
)


def marketing_leak_drop(sender: Optional[str], subject: str = '') -> bool:
    """HIGH-CONFIDENCE retail/promo leak detector. True = drop the email
    pre-extraction.

    ONE signal: the sender's registrable root is a known national RETAIL brand
    (`_RETAIL_BRAND_ROOTS`, subdomain-tolerant). That alone catches all three
    founder specimens (Dick's, Instacart, Tordre).

    The earlier promo-SUBJECT path (Signal 2) was REMOVED after an adversarial
    review (2026-06-28): it caught ZERO of the real specimens and silently
    dropped genuine kid mail that reaches this tier un-rescued — a troop popcorn
    "last day to order", a dance studio "early bird discount ends Friday", a
    first-contact summer camp's "$50 off ends tonight". Dropping those
    pre-extraction is the 945-incident class (they can't even reach the hidden-
    items footer). A retail-domain match has no such false-positive surface. New
    leaking brands are added to `_RETAIL_BRAND_ROOTS` from telemetry, not guessed
    from subjects. `subject` is accepted but unused (kept for call-site compat).

    Guards (always return False — never drop):
      - camp / activity booking-platform root — real camp logistics ride those
        mail./email. subdomains.

    Pure + deterministic; reads NO env var. The caller (smart_scanner) owns the
    MARKETING_LEAK_FIX_ENABLED flag and only consults this on the residue that no
    positive auto-include tier wanted, so a real kid/school email has already
    been rescued before this is ever asked.
    """
    domain = _domain_of(sender)
    if not domain:
        return False
    root = '.'.join(domain.split('.')[-2:])
    # Never drop a camp/activity platform's mail (real logistics ride these).
    if root in _CAMP_PLATFORM_ROOTS:
        return False
    # Known retail brand by registrable root (subdomain-tolerant).
    if root in _RETAIL_BRAND_ROOTS or any(
            domain == b or domain.endswith('.' + b) for b in _RETAIL_BRAND_ROOTS):
        return True
    return False


# =================================================================
# REGISTERED-SCHOOLS HELPER (used by the parser to detect when
# multiple kids share a school — defaults routing to Family rather
# than picking one kid)
# =================================================================

def kids_sharing_school(children_list) -> bool:
    """True when 2+ registered kids in this family share a school.
    When True, the parser/validator should default to Family when no
    specific kid is named in the email body — picking 'first kid'
    creates the lopsided attribution pattern that triggered this fix.
    """
    if not children_list:
        return False
    schools = set()
    for c in children_list:
        if not isinstance(c, dict):
            continue
        s = (c.get('school') or '').strip().lower()
        if s:
            schools.add(s)
    return len(schools) < len([c for c in children_list
                              if isinstance(c, dict) and (c.get('school') or '').strip()])


def _is_only_kid_at_their_school(kid_name, children_list):
    """True when `kid_name` is a registered kid who has a school on record AND is
    the ONLY registered kid at that school. Used to decide whether an all-school
    notice (from that school) is really about this one kid (keep the attribution)
    or genuinely whole-household (2+ siblings share the school -> stay Family)."""
    target = (kid_name or '').strip().lower()
    if not target or not children_list:
        return False
    kid = next((c for c in children_list
                if isinstance(c, dict)
                and (c.get('name') or '').strip().lower() == target), None)
    if not kid:
        return False
    sch = (kid.get('school') or '').strip().lower()
    if not sch:
        return False
    same = [c for c in children_list
            if isinstance(c, dict)
            and (c.get('school') or '').strip().lower() == sch]
    return len(same) == 1


# --- Shared-school Family floor (SHARED_SCHOOL_FAMILY_FLOOR) -----------------
# A whole-school date at a school TWO OR MORE registered kids attend must never
# carry one kid's name. `apply_attribution_rules` already gets this right, but
# it runs inside the parser, and Digest 2.0 returns at main.py:2183 — before
# both the parser and the pre-send sanity check. On 2.0 nothing but a prompt
# sentence stood between the writer and the pill.
#
# RELABEL ONLY. This never hides, drops, folds or re-dates a row, and it never
# fills a blank — it only removes a name that cannot be right. It abstains in
# every direction where one name could still be correct: a sole enrollee, a row
# naming a kid, a row carrying a grade band, a row a different organisation
# owns, and a row we cannot tell is about school at all.

# Buckets to walk, and where each keeps its human text.
_FLOOR_BUCKETS = (
    ('events', 'title'),
    ('action_items', 'task'),
    ('items_to_bring', 'item'),
    ('schedule_changes', 'change'),
)

_GENERIC_LABELS = ('', 'family', 'both', 'unknown', 'none')


def _floor_org_prefix(title):
    """The 'Org: ' owner a title claims for itself, normalized. '' when the
    title claims none. Bounded so a prose sentence with a colon in it is not
    read as an organisation name."""
    head = (title or '').split(':', 1)[0]
    if head == (title or '') or len(head) > 60:
        return ''
    words = head.split()
    if not 1 <= len(words) <= 7:
        return ''
    from grade_utils import _normalize_school_text
    return _normalize_school_text(head)


def shared_school_demotes_to_family(title, kid_name, children,
                                    description: str = '') -> bool:
    """True when this row is a whole-school date at a school `kid_name` shares
    with at least one sibling, so one kid's name on it is wrong.

    Every condition below is an abstain, not a hide — a False here leaves the
    row exactly as it arrived."""
    if not shared_school_family_floor_enabled():
        return False
    title = (title or '').strip()
    kid = (kid_name or '').strip()
    if not title or not kid or kid.lower() in _GENERIC_LABELS:
        return False
    if not children:
        return False

    # The kid must be on the roster with a school on file, and share it. A kid
    # with no school on file tells us nothing about who else attends.
    kid_row = next((c for c in children
                    if isinstance(c, dict)
                    and (c.get('name') or '').strip().lower() == kid.lower()),
                   None)
    if not kid_row:
        return False
    school = (kid_row.get('school') or '').strip()
    if not school:
        return False
    sharing = [c for c in children
               if isinstance(c, dict)
               and (c.get('school') or '').strip().lower() == school.lower()]
    if len(sharing) < 2:
        return False  # sole enrollee — the date really is this kid's

    if not is_whole_school_title_for_floor(title):
        return False

    from grade_utils import title_explicit_grade, _school_named_in_text

    # A grade band is a cohort by definition, so it is never the whole school.
    # This is what keeps Lucie's Pre-K transition grid on Lucie.
    if title_explicit_grade(title):
        return False

    # The row must name no registered kid. "Jack's first day of school" is
    # Jack's, whatever the vocabulary says.
    for c in sharing:
        nm = (c.get('name') or '').strip()
        if nm and re.search(r'\b' + re.escape(nm.split()[0]) + r'\b',
                            title, re.IGNORECASE):
            return False

    # A different organisation owning the row wins. Becky's Temple Sholom
    # bulletin relayed North Mianus's first day; that is not her shared
    # school's date, and "Camp Ramapo: Picture Day" is not school at all.
    prefix = _floor_org_prefix(title)
    if prefix:
        from grade_utils import _normalize_school_text
        norm_school = _normalize_school_text(school)
        if not (prefix in norm_school or norm_school in prefix):
            return False

    # Finally, we must be able to tell this row is about school — the shared
    # school by name, or the word itself. Keeps a bare "Picture Day" from a
    # camp out of the floor's reach.
    blob = '%s %s' % (title, description or '')
    if not (_school_named_in_text(school, blob)
            or re.search(r'\bschool\b', blob, re.IGNORECASE)):
        return False
    return True


def apply_shared_school_floor(parsed, children) -> int:
    """Relabel every whole-school row wrongly carrying one sibling's name to
    'Family'. Mutates `parsed` in place; returns how many rows moved.

    Fail-open and never raises: a floor that throws must not cost a family
    their letter."""
    moved = 0
    try:
        if not shared_school_family_floor_enabled():
            return 0
        if not isinstance(parsed, dict) or not children:
            return 0
        for bucket, text_key in _FLOOR_BUCKETS:
            for it in (parsed.get(bucket) or []):
                if not isinstance(it, dict):
                    continue
                # action_items loaded from the DB carry the kid in child_name.
                key = 'child' if it.get('child') else (
                    'child_name' if it.get('child_name') else 'child')
                kid = (it.get(key) or '').strip()
                if not shared_school_demotes_to_family(
                        it.get(text_key), kid, children,
                        it.get('description') or ''):
                    continue
                it[key] = 'Family'
                it['_routing_source'] = 'shared_school_family_floor'
                moved += 1
                print('[shared-school-floor] %s -> Family (%s shares '
                      'their school) %r' % (kid, kid, (it.get(text_key) or '')[:80]))
    except Exception as e:
        print('[shared-school-floor] skipped (non-fatal): %s' % e)
    return moved


# --- Age-based friend-party attribution -------------------------------------
# A friend's "Nth birthday" party tells you the birthday child's AGE; matching
# that to a registered kid's grade-age is a good (not foolproof) guess at which
# of your kids is invited. Single source of truth — also imported by main.py.

def _grade_to_age_range(grade):
    """Approx (low, high) age for a US grade label. None if unparseable.
    Pre-K ~ 3-4, K ~ 5-6, grade g ~ (g+5, g+6).

    Accepts EITHER the text label ('1st', 'Pre-K') OR the legacy integer
    `grade` column, including its sentinels: 0=Kindergarten, -1=Pre-K,
    -2=preschool/nursery/daycare, -3=not-in-school-yet. The integer path
    is essential — most kids have a null `current_grade` text field and only
    the integer set, and the old string-only code threw on the int (and the
    naive str(-1) regex misread Pre-K as grade 1), so party-age cohort
    routing silently failed for the youngest cohort."""
    if grade is None:
        return None
    if isinstance(grade, bool):          # guard: bool is an int subclass
        return None
    if isinstance(grade, int):
        if grade == 0:
            return (5, 6)                # Kindergarten
        if grade in (-1, -2):
            return (3, 4)                # Pre-K / preschool / nursery
        if grade <= -3:
            return None                  # not in school yet — age unknown
        if 1 <= grade <= 12:
            return (grade + 5, grade + 6)
        return None
    g = str(grade).strip().lower()
    if not g:
        return None
    if 'pre' in g and ('k' in g or 'kind' in g):      # pre-k, prek, pre-kindergarten
        return (3, 4)
    if g in ('k', 'kg') or 'kinder' in g:
        return (5, 6)
    m = re.search(r'(\d+)', g)
    if m:
        n = int(m.group(1))
        if 1 <= n <= 12:
            return (n + 5, n + 6)
    words = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5,
             'sixth': 6, 'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10,
             'eleventh': 11, 'twelfth': 12}
    for w, n in words.items():
        if w in g:
            return (n + 5, n + 6)
    return None


def _party_age(title):
    """Age from an 'Nth birthday' party title (e.g. 'Mia's 7th Birthday' -> 7).
    None if not an explicitly-aged birthday."""
    m = re.search(r'(?i)\b(\d{1,2})\s*(?:st|nd|rd|th)\s*birthday\b', title or '')
    return int(m.group(1)) if m else None


def _infer_party_kid(title, children_list):
    """Educated guess at WHICH registered kid a friend's 'Nth birthday' party is
    for, by matching the party age to the kid whose grade-age is closest. Returns
    a kid name only if EXACTLY ONE kid is within ~1yr of the party age; otherwise
    None (-> stay 'Family'). children_list: dicts with 'name' + grade."""
    age = _party_age(title)
    if age is None:
        return None
    matches = []
    for c in (children_list or []):
        if not isinstance(c, dict):
            continue
        name = (c.get('name') or '').strip()
        if not name:
            continue
        # Prefer the text grade; fall back to the integer column. Don't use
        # `or` chaining — grade==0 (Kindergarten) is falsy and would be lost.
        gv = c.get('current_grade')
        if gv is None or (isinstance(gv, str) and not gv.strip()):
            gv = c.get('grade')
        from grade_utils import coerce_stored_grade
        rng = _grade_to_age_range(coerce_stored_grade(gv))
        if not rng:
            continue
        lo, hi = rng
        if lo - 1 <= age <= hi + 1:
            matches.append(name)
    return matches[0] if len(matches) == 1 else None


# --- Early-childhood "look around" routing ---------------------------------
# Preschool/nursery classrooms are named by COLOR/animal ("Red Room", "Gold
# Room"), and their newsletters say "nursery"/"pre-k". That content obviously
# belongs to a nursery-age kid, not an older sibling at an elementary school.
# Spot-check: "Moving Up Day (Red Room)" was wrongly tagged Mason (Kindergarten,
# PS 267) when it's Julian's (Central Synagogue Nursery). Safe by construction:
# only routes when the family has EXACTLY ONE nursery/preschool kid, so it can
# never pick the wrong sibling. Color-room is matched in the TITLE only (a
# "Gold Room Newsletter" masthead in the subject must not claim every item),
# while an explicit nursery/pre-k keyword counts in title OR subject.
_EARLY_GRADE_TEXT_RE = re.compile(
    r'\b(?:nursery|pre-?school|pre-?k\w*|transitional\s+kindergarten|\btk\b|'
    r'daycare|toddler)\b', re.IGNORECASE)
_EARLY_KEYWORD_RE = re.compile(
    r'\b(?:nursery|pre-?school|pre-?k\w*|toddler)\b', re.IGNORECASE)
# Preschool classrooms are color-named. Kept to actual colors (the Central
# Synagogue rooms are Red/Gold/Silver); nature words like sun/moon/star collide
# too often with studios/awards, so they're excluded.
_COLOR_ROOM_RE = re.compile(
    r'\b(?:red|blue|green|gold|silver|yellow|orange|purple|pink)\s+rooms?\b',
    re.IGNORECASE)
# OLDER / school-wide / grade-spanning context — when present, the item is NOT
# exclusively the nursery kid's, so early-childhood routing must bail (prevents
# grabbing "Pre-K through 5th Field Day", "Star Room grades 3-5", a Kindergarten
# notice, an all-school newsletter).
_OLDER_OR_ALLSCHOOL_RE = re.compile(
    r'\bk\s*[-–]\s*\d'                       # K-5
    r'|\bgrades?\b'                          # "grade(s)"
    r'|\bthrough\s+\d'                       # "through 5th"
    r'|\b[1-9]\d?\s*(?:st|nd|rd|th)\s+grade' # "3rd grade"
    r'|\bkindergart'                         # kindergarten (the OLDER sibling band)
    r'|\belementary\b|\bmiddle\s+school\b|\bhigh\s+school\b'
    r'|\ball[\s-]?school\b|\ball\s+grades\b|\bschool[\s-]?wide\b',
    re.IGNORECASE)
# Theater "green room" / adult-class collisions for the color-room signal.
_PERF_ADULT_RE = re.compile(
    r'\b(?:concert|play|performance|show|theat(?:er|re)|backstage|recital|'
    r'adults?|grown[\s-]?ups?)\b', re.IGNORECASE)


def _is_early_childhood_kid(c) -> bool:
    """True for a nursery/preschool/pre-K kid (text grade or the -1/-2 sentinel
    integers). Excludes -3 'not in school yet' (younger than nursery)."""
    if not isinstance(c, dict):
        return False
    g = c.get('current_grade')
    if isinstance(g, str) and _EARLY_GRADE_TEXT_RE.search(g):
        return True
    from grade_utils import coerce_stored_grade
    gi = coerce_stored_grade(c.get('grade'))
    return isinstance(gi, int) and not isinstance(gi, bool) and gi in (-1, -2)


def _ec_get_child(it) -> str:
    v = it.get('child')
    if v is None:
        v = it.get('child_name')
    return str(v or '').strip()


def _ec_set_child(it, kid):
    # Write BOTH keys the row carries (parser items set both; the persistence
    # layer reads 'child'). Keep them consistent so the reroute survives the save.
    wrote = False
    if 'child' in it:
        it['child'] = kid; wrote = True
    if 'child_name' in it:
        it['child_name'] = kid; wrote = True
    if not wrote:
        it['child'] = kid


def route_early_childhood(items, children_list, item_kind: str = 'event') -> int:
    """Route obviously early-childhood items (color-room / nursery / pre-k) to
    the family's single nursery/preschool kid. No-op unless EXACTLY ONE such kid
    exists, so it can never pick a wrong sibling. Guards:
      - bails on any older/school-wide/grade-spanning token (never grabs an
        all-school or older-sibling item);
      - color-room must not be a theater/adult-class collision;
      - PROMOTES Family/empty on any early signal, but only OVERRIDES a
        different (older) sibling on a STRONG signal in the TITLE (color-room or
        an explicit nursery keyword) — a subject masthead alone never flips a
        confident attribution.
    Mutates items in place; returns the count rerouted."""
    early = [c for c in (children_list or [])
             if _is_early_childhood_kid(c) and (c.get('name') or '').strip()]
    if len(early) != 1:
        return 0
    kid = (early[0].get('name') or '').strip()
    rerouted = 0
    for it in items:
        title = str(it.get('title') or it.get('task') or it.get('change') or '')
        subj = str(it.get('source_subject_full') or it.get('source_subject') or '')
        hay = f"{title}  {subj}"
        # Guard 1: any older / school-wide / grade-spanning signal → not ours.
        if _OLDER_OR_ALLSCHOOL_RE.search(hay):
            continue
        color_in_title = bool(_COLOR_ROOM_RE.search(title)) and not _PERF_ADULT_RE.search(hay)
        kw_in_title = bool(_EARLY_KEYWORD_RE.search(title))
        kw_in_subj = bool(_EARLY_KEYWORD_RE.search(subj))
        strong = color_in_title or kw_in_title    # title-level → may override sibling
        weak = kw_in_subj                          # subject masthead → promote-only
        if not (strong or weak):
            continue
        cur = _ec_get_child(it)
        cur_l = cur.lower()
        if cur_l in ('', 'family', 'both', 'unknown'):
            _ec_set_child(it, kid); it['_routing_source'] = 'early_childhood'; rerouted += 1
        elif cur_l != kid.lower() and strong:
            # Overriding a sibling: only when that sibling is NOT himself an
            # early-childhood kid (here there's exactly one early kid, so any
            # other registered kid is older) AND the signal is strong + in-title.
            _ec_set_child(it, kid); it['_routing_source'] = 'early_childhood'; rerouted += 1
    return rerouted


# PA:/PTA:/PTO:/Parents Association SUBJECT PREFIX — the one institutional-
# organizer signal verified false-positive-clean (does NOT match "PA system",
# "Papa Johns", "PARCC", or a mid-subject "Spring PA:"). Anchored to the start.
_PA_PREFIX = re.compile(
    r'^\s*(?:pa|pta|pto|ptsa|parents?\s+assoc(?:iation)?)\s*[:–—\-]',
    re.IGNORECASE)


def _kid_first_names(children_list):
    out = []
    for c in (children_list or []):
        if not isinstance(c, dict):
            continue
        name = (c.get('name') or '').strip()
        if name:
            out.append(name.split()[0].lower())
        for nick in (c.get('nicknames') or []):
            if nick:
                out.append(str(nick).strip().lower())
    return [n for n in out if n]


def is_community_school_notice(title, subject_full, children_list):
    """High-precision whole-community demote signal (Area 2, 2026-06-04).

    True ONLY when a PA:/PTA:/PTO:/Parents Association SUBJECT PREFIX is present
    AND the notice names NO registered kid AND matches NO registered kid's grade
    (range-aware). Deliberately does NOT use a topic-word list — 'showcase' /
    'fair' alone wrongly grabbed real kid items in adversarial review. Broader
    whole-school detection (institutional sender, no PA prefix) is handled at
    render time (the General School section), not here.
    """
    title = title or ''
    subj = subject_full or ''
    if not (_PA_PREFIX.match(title) or _PA_PREFIX.match(subj)):
        return False
    blob = (title + ' ' + subj).lower()
    # GUARD 1: a registered kid is named -> it's about that kid.
    for first in _kid_first_names(children_list):
        if re.search(r'\b' + re.escape(first) + r'\b', blob):
            return False
    # GUARD 2: a grade in the title matches a registered kid (range-aware,
    # mirroring the grade-mismatch guard; reads current_grade then legacy grade).
    try:
        from grade_utils import _all_grades_in_title, _normalize_grade_token
        named = set(_all_grades_in_title(title) or [])
        if named:
            for c in (children_list or []):
                if not isinstance(c, dict):
                    continue
                raw = c.get('current_grade') or c.get('grade')
                kg = _normalize_grade_token(str(raw)) if raw not in (None, '') else None
                if kg and kg in named:
                    return False
    except Exception:
        pass
    return True


def _community_demote_enabled():
    """Gate for the Area 2 PA-prefix demote. OFF by default; flip on with
    COMMUNITY_SCHOOL_DEMOTE=1. Read at call time (no redeploy to flip)."""
    return os.environ.get('COMMUNITY_SCHOOL_DEMOTE', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def apply_attribution_rules(items, item_kind, sender_lookup, children_list,
                            apply_marketing: bool = True,
                            single_kid_school_keep: bool = False):
    """Walk a list of items and apply attribution + marketing rules.

    Mutates each item dict in place:
      - When title matches is_all_school_title() AND item's child is a
        specific kid name (not Family/Both/Unknown), reroute to Family
        and set _routing_source='all_school_title'.
      - When sender matches is_marketing_sender() AND _attribution_rules
        wasn't already overridden, set _filter_reason='marketing_sender'
        so the caller can persist hidden_at on existing rows OR drop
        from the digest at render time.

    item_kind: 'event' | 'action' | 'schedule_change'. Controls which
        field holds the human title — events use 'title', actions/brings
        use 'task', schedule_changes use 'change' (V8, 2026-05-29 audit:
        schedule_changes previously skipped this pass entirely, so an
        all-school "early dismissal for all grades" stayed tagged to one
        kid).
    apply_marketing: when False, only the all-school reroute runs and the
        marketing-sender flag is NOT set. Used for schedule_changes, which
        are never moved to the hidden sidecar — a schedule change should be
        re-attributed to Family but never silently marketing-hidden.
    sender_lookup: callable(item) -> str | None
    children_list: registered kids list (dict shape) for the user

    Returns (rerouted_count, marketing_count).
    """
    rerouted = 0
    marketing = 0
    if not items:
        return 0, 0

    # schedule_changes carry their human text in 'change', not 'title'/'task'.
    if item_kind == 'event':
        title_field = 'title'
    elif item_kind == 'schedule_change':
        title_field = 'change'
    elif item_kind == 'bring':
        # items_to_bring store their text in 'item', not 'task' — reading 'task'
        # left the all-school / community checks blind on brings (Area 2 fix).
        title_field = 'item'
    else:
        title_field = 'task'
    child_field = 'child'

    for it in items:
        title = (it.get(title_field) or '').strip()

        # All-school override → Family. EXCEPTION (single_kid_school_keep,
        # founder-gated): an all-school notice from a school where only ONE
        # registered kid is enrolled is really about that kid — keep the
        # attribution instead of demoting (ECFS "last day of school for all
        # grades" -> Jack when only Jack is at ECFS). Still demotes to Family
        # when 2+ siblings share the sending school (genuinely whole-household).
        if title and is_all_school_title(title):
            current = (it.get(child_field) or '').strip()
            if current and current.lower() not in ('family', 'both', 'unknown', ''):
                if single_kid_school_keep and _is_only_kid_at_their_school(
                        current, children_list):
                    it['_routing_source'] = 'all_school_title_single_kid'
                else:
                    it[child_field] = 'Family'
                    it['_routing_source'] = 'all_school_title'
                    rerouted += 1

        # Community/PA whole-school demote (Area 2, 2026-06-04, gated OFF by
        # COMMUNITY_SCHOOL_DEMOTE). A PA:/PTA: prefixed notice that names no
        # registered kid and matches no registered kid's grade is whole-
        # community -> Family, even for a single-kid household (the case this
        # fixes — it intentionally overrides single_kid_school_keep).
        if _community_demote_enabled():
            current = (it.get(child_field) or '').strip()
            if current and current.lower() not in ('family', 'both', 'unknown', ''):
                if is_community_school_notice(
                        title, it.get('source_subject_full') or '', children_list):
                    it[child_field] = 'Family'
                    it['_routing_source'] = 'community_school_notice'
                    rerouted += 1

        # Age-based friend-party attribution (events + actions only). A friend's
        # "Nth birthday" party with a GENERIC child is attributed to the
        # registered kid whose grade-age matches N (Mia's 7th -> Jack). Runs
        # AFTER the all-school block, so an all-school title already demoted to
        # Family is re-checked here — but an all-school title is not an "Nth
        # birthday", so _infer_party_kid no-ops there. Ambiguous (2+ kids match)
        # or no explicit age -> None -> stays Family.
        if item_kind in ('event', 'action'):
            current = (it.get(child_field) or '').strip().lower()
            if current in ('', 'family', 'both', 'unknown'):
                guess = _infer_party_kid(title, children_list)
                if guess:
                    it[child_field] = guess
                    it['_routing_source'] = 'age_party'
                    rerouted += 1

        # Marketing sender → mark for hide. Skipped when apply_marketing is
        # False (schedule_changes): they are re-attributed but never hidden.
        # EXEMPTION (FIX 3, 2026-07-08): an event minted by the camp-TIER
        # extraction fallback (_routing_source='camp_date_recovery') carries the
        # camp mailer's own sender — which may match is_marketing_sender for any
        # camp platform we haven't listed in _CAMP_PLATFORM_ROOTS yet. Re-hiding
        # it here would let the marketing validator undo exactly the class the
        # fallback exists to rescue. The camp tier already proved this sender is
        # THIS family's camp, so trust it and keep the recovered event. Belt-and-
        # suspenders for campsite-mail (FIX 1 already exempts its root); the real
        # value is protecting the fallback on any camp mailer not yet listed.
        if apply_marketing and it.get('_routing_source') != 'camp_date_recovery':
            sender = sender_lookup(it) if callable(sender_lookup) else None
            if sender and is_marketing_sender(
                    sender, user_id=(it.get('user_id') if isinstance(it, dict) else None)):
                it['_filter_reason'] = 'marketing_sender'
                marketing += 1

    # Early-childhood "look around" (color-room / nursery → the single nursery
    # kid). Runs here so it applies everywhere apply_attribution_rules does —
    # the parser chain AND the /admin/reattribute retroactive pass that fixes
    # already-stored rows. No-op unless exactly one nursery/preschool kid.
    rerouted += route_early_childhood(items, children_list, item_kind=item_kind)

    return rerouted, marketing


# ===================== camp -> kid attribution + titles ===============

def _camp_compress(s):
    return re.sub(r'[^a-z0-9]', '', (s or '').lower())


def _match_camp(children, sender='', subject='', body=''):
    """Return (kid_name, matched_camp_name) when exactly ONE registered kid
    has a camp (comma-split) whose compressed name appears in the email's
    sender/subject/body; else (None, None)."""
    blob = _camp_compress(f"{sender} {subject} {body}")
    if not blob:
        return (None, None)
    hits = []  # (kid_name, camp_name)
    for c in (children or []):
        for camp in str(c.get('camp') or '').split(','):
            comp = _camp_compress(camp)
            if len(comp) >= 4 and comp in blob:
                hits.append((c.get('name'), camp.strip()))
    kids = {h[0] for h in hits}
    if len(kids) == 1:
        name = next(iter(kids))
        camp = next(c for n, c in hits if n == name)
        return (name, camp)
    elif len(kids) > 1:
        # Both/all registered kids attend the matched camp and the email isn't
        # kid-specific -> NAME the kids (comma value -> side-by-side pills) so
        # it's accurate (this is why only Lucie, not Jack, was surfacing), per
        # the convention "name the kids you know; Family only for whole-house/
        # unsure". apply_camp_routing only overrides Family/Unknown items, so a
        # correctly kid-specific item is never clobbered.
        names = []
        for n, _c in hits:
            if n and n not in names:
                names.append(n)
        return (','.join(names), hits[0][1])
    return (None, None)


def match_camp_kid(children, sender='', subject='', body=''):
    """If exactly ONE registered kid has a camp (comma-split) matching this
    email's sender/subject/body, return that kid's name; else None
    (ambiguous or no match -> Family)."""
    return _match_camp(children, sender, subject, body)[0]


def match_camp_kids(children, sender='', subject='', body=''):
    """The LIST of registered kids whose camp this email matches -- the matched
    SET, not collapsed to None/one. Empty list = no match. Lets a caller make a
    CONSISTENT shared-program decision (a camp 2+ kids share -> one label for
    those kids) instead of the Jack/Lucie/Family roulette."""
    name, _camp = _match_camp(children, sender, subject, body)
    return [k.strip() for k in (name or '').split(',') if k.strip()]


def _names_one_kid(text, kid_names):
    """If `text` distinctively names exactly ONE of `kid_names` (first name,
    word-boundary), return that kid; else None. Used to tell a genuinely
    kid-specific shared-program item ("Jack's session ends") from a generic one
    ("Theme Day") so the consistent-label override never clobbers a real
    single-kid item."""
    low = (text or '').lower()
    named = []
    for n in (kid_names or []):
        first = (str(n).split() or [''])[0].lower()
        if first and re.search(r'\b' + re.escape(first) + r'\b', low):
            if n not in named:
                named.append(n)
    return named[0] if len(named) == 1 else None


class _NickAlias(str):
    """Marker type for a lower-cased match key derived from
    children.nicknames (parent-entered), as opposed to a roster first name.
    Behaves as a plain str everywhere (hash/eq/regex), so every existing
    consumer of the (lower, display) tuples is untouched — but the text
    matchers require the PROMINENT naming frame (possessive / "for <name>",
    the same bar _COMMON_WORD_NAMES get) before an alias counts. Measured
    false positive that forced the bar (2026-08-03): allisonrothbart's
    "Family Funday at Dan & Neha's" is a family social event where "Dan" is
    an adult host — her son Daniel's stored nickname is "Dan", and a bare
    word-boundary alias match would have relabelled the row onto the child."""
    __slots__ = ()


def _nickname_resolver_enabled():
    """Gate for nickname-aware name matching (NICKNAME_RESOLVER, default OFF).
    Read at call time so a Render env flip needs no redeploy. OFF is
    byte-identical: _registered_first_names emits roster first names only."""
    return os.environ.get('NICKNAME_RESOLVER', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _registered_first_names(known_children):
    """Distinct REGISTERED first names from the family roster.

    Returns an ordered dict-style list of (lower_first, display_first) tuples so
    matching is case-insensitive but the value we write back is the roster's
    casing. Only names actually on the roster — never invents.

    NICKNAME_RESOLVER=1 (default OFF): also emits one (alias_lower,
    roster_display) entry per stored children.nicknames alias, so "Edward"
    resolves to the roster kid "Eddie". The DISPLAY side is always the ROSTER
    first name — a name the parent never typed must never appear on a pill.
    Alias keys are _NickAlias-tagged so the matchers demand the possessive /
    "for <name>" frame (see _NickAlias). An alias that collides with any
    roster first name, or that two kids both claim, is skipped (ambiguous —
    never guess). NOTE for consumers: with the flag on this list can carry
    MORE THAN ONE entry per kid; anything that counts KIDS or joins the
    ROSTER must go through _distinct_kid_displays, not len()."""
    seen = set()
    out = []  # (lower_first, display_first)
    for c in (known_children or []):
        full = str((c.get('name') if isinstance(c, dict) else c) or '').strip()
        if not full:
            continue
        first = full.split()[0]
        low = first.lower()
        if first and low not in seen:
            seen.add(low)
            out.append((low, first))
    if _nickname_resolver_enabled():
        # alias_lower -> [claiming roster first names] (2+ claims = ambiguous)
        claims = {}
        order = []
        for c in (known_children or []):
            if not isinstance(c, dict):
                continue
            full = str(c.get('name') or '').strip()
            if not full:
                continue
            first = full.split()[0]
            nicks = c.get('nicknames') or []
            if isinstance(nicks, str):
                nicks = nicks.split(',')
            for n in nicks:
                if not isinstance(n, str):
                    continue
                alias = n.strip().lower()
                if not alias or alias in seen:
                    continue  # collides with a roster first name -> roster wins
                if alias not in claims:
                    order.append(alias)
                claims.setdefault(alias, []).append(first)
        for alias in order:
            firsts = list(dict.fromkeys(claims[alias]))
            if len(firsts) == 1:
                seen.add(alias)
                out.append((_NickAlias(alias), firsts[0]))
    return out


def _distinct_kid_displays(first_names):
    """The roster kid display names, one per kid, order-preserving. With
    NICKNAME_RESOLVER on, _registered_first_names carries extra alias entries
    whose display repeats the roster first name — so kid COUNTS
    (single-kid-household, the <2-kids early returns) and roster JOINS
    (collective expansion pills) must read this, never len(first_names).
    Byte-identical with the flag off (displays are already unique then)."""
    return list(dict.fromkeys(d for _, d in (first_names or [])))


# First names that are ALSO ordinary English words. For these, a bare
# word-boundary match is a false-positive minefield ("we WILL send the form" ->
# kid Will; "class trip is in JUNE" -> kid June; "MARK your calendar" -> kid
# Mark; "GRACE period" -> kid Grace). Found by the 2026-06-28 adversarial review.
# For a kid whose name is in this set we require POSSESSIVE context ("Grace's")
# or "for <name>" before attributing — a bare token never routes.
_COMMON_WORD_NAMES = frozenset({
    'will', 'grace', 'mark', 'hope', 'joy', 'june', 'may', 'rose', 'sunny',
    'sonny', 'art', 'drew', 'chase', 'faith', 'sky', 'summer', 'ivy', 'dawn',
    'holly', 'autumn', 'robin', 'mason', 'clay', 'reed', 'brook', 'brooke',
    'river', 'sage', 'jade', 'ruby', 'pearl', 'daisy', 'lane', 'page', 'paige',
    'victor', 'bill', 'frank', 'rich', 'hart', 'wren', 'gene', 'miles', 'glen',
    'heath', 'dale', 'lake', 'star', 'angel', 'crystal', 'destiny', 'precious',
})


def _registered_names_in_text(text, first_names):
    """The DISTINCT registered first names that literally appear in `text`,
    word-boundary + case-insensitive. `first_names` is the (lower, display)
    list from _registered_first_names. Returns display names in roster order.
    Mirrors _names_one_kid's `\\b...\\b` match so 'Ari' never matches 'Maria'
    or 'Aria'. A name in _COMMON_WORD_NAMES only counts in POSSESSIVE form
    ("Grace's") or after "for " ("for Grace") so an ordinary-word usage of the
    name does not route the item to that kid. A nickname alias entry
    (_NickAlias, NICKNAME_RESOLVER) is held to that SAME frame bar — no
    stricter, no looser — because parent-entered aliases collide with adult
    first names (the "Family Funday at Dan & Neha's" false positive)."""
    low = (text or '').lower()
    if not low:
        return []
    found = []
    for low_first, disp in first_names:
        esc = re.escape(low_first)
        if low_first in _COMMON_WORD_NAMES or isinstance(low_first, _NickAlias):
            # possessive ("grace's" / "grace’s") OR "for grace"
            pat = r"\b" + esc + r"(?:'s|’s)\b|\bfor\s+" + esc + r"\b"
        else:
            pat = r'\b' + esc + r'\b'
        if re.search(pat, low):
            if disp not in found:
                found.append(disp)
    return found


# Text fields that can carry a kid's name, across every item type. We scan
# whichever are present on a given item (events: title/description; actions:
# task/description; schedule_changes: change/description; brings: item —
# added 2026-07-17 coverage audit, "Bring Lucie's cleats" was unroutable;
# party-style items may carry 'honoree'). Reused, not per-type, so the rule
# stays one code path.
_NAME_BEARING_FIELDS = ('title', 'task', 'change', 'item', 'description', 'honoree')

# CM-3 (2026-07-06): the GENERIC-FILL path (filling a blank/Family item that
# names a kid) excludes ONLY 'description' — the prose field where a name shows
# up incidentally. It KEEPS title/task/honoree AND 'change': a schedule-change's
# 'change' text is its headline (the title-equivalent), so a name there is the
# item's SUBJECT ("Eliana early dismissal"), not incidental prose. The red-team
# failure mode was specifically a model-summarized DESCRIPTION carrying two
# incidental names on a genuinely-Family item ("...siblings Ari and Isabelle
# also attend..."). The confident-override path keeps the full
# _NAME_BEARING_FIELDS set (description included), unchanged.
_GENERIC_FILL_FIELDS = ('title', 'task', 'change', 'item', 'honoree')


def apply_explicit_name_attribution(parsed_data, known_children):
    """Post-extraction validator: an explicit REGISTERED kid name written in an
    item's OWN text is the strongest attribution signal and WINS over guesses
    derived from sender/camp/school priors.

    For each item in events / action_items / schedule_changes (+ coming_up when
    present), scan the item's own name-bearing text fields for registered first
    names, and ONLY when the item's current attribution is GENERIC
    (blank / Family / Unknown / Both):
      * exactly 1 registered name  -> set child/child_name to that name
        (fills in a Family/Unknown item that names one kid — e.g. anne's camps).
      * 2+ registered names        -> set the comma-joined set (the render turns
        comma-joined names into multiple pills — fixes "Ari and Isabelle are
        invited" when the item was Family/Unknown).
      * 0 registered names         -> leave untouched (no guessing).

    FILL-ONLY, by consolidation ruling (2026-07-30): a CONFIDENT specific
    prior is NEVER overridden here — the cardinal-sin guard is absolute in
    this pass. The former NAMED_KID_ATTR_OVERRIDE branch (Y->X correction on
    bare whole-word name evidence) was RETIRED with its flag; the ONLY
    override path is now apply_title_kid_override (TITLE_KID_OVERRIDE_
    ENABLED), which demands the stricter ownership frame ("Hannah's" /
    "for Hannah") in the item's own TITLE. Its anchors (Hannah's-inhaler
    tagged Lily, the Magnus Health forms) are all title-framed, so nothing
    the old branch corrected goes uncovered — see git history for the
    deleted branch.

    COMMON-WORD names (Will/Grace/June/Mark/...) require possessive or
    "for <name>" context (see _COMMON_WORD_NAMES) so ordinary words don't
    route. Only ever routes to a name that is BOTH on the roster AND
    literally present in the item's own text. Never invents a kid.

    Pure/deterministic — reads NO env (the caller owns the flag). Fail-open: any
    exception leaves parsed_data untouched. Returns the count of items changed."""
    try:
        first_names = _registered_first_names(known_children)
        if not first_names:
            return 0
        changed = 0
        for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                cur = (it.get('child') or it.get('child_name') or '').strip()
                cur_l = cur.lower()
                if cur_l and cur_l not in ('family', 'unknown', 'both'):
                    # CONFIDENT specific prior: leave alone, always
                    # (cardinal-sin protection; overrides live in
                    # apply_title_kid_override only).
                    continue
                # GENERIC attribution: fill it in. CM-3 — scan the name-anchoring
                # fields (title/task/change/honoree) but NOT 'description', so an
                # incidental two-name mention in a genuinely-Family item's prose
                # doesn't manufacture pills.
                generic_blob = ' '.join(
                    str(it.get(f, '') or '') for f in _GENERIC_FILL_FIELDS)
                names = _registered_names_in_text(generic_blob, first_names)
                if not names:
                    continue  # 0 registered names -> leave untouched, no guessing
                value = names[0] if len(names) == 1 else ','.join(names)
                it['child'] = value
                it['child_name'] = value
                it['_routing_source'] = (
                    'explicit_name' if len(names) == 1 else 'explicit_name_multi')
                changed += 1
        return changed
    except Exception as _e:
        # Fail-open: attribution must never raise into the pipeline.
        print(f"[attribution] explicit-name pass skipped (non-fatal): {_e}")
        return 0


# Sentence splitter for the title-body-mismatch fix. Keeps the terminator with
# the sentence so we can re-join without inventing punctuation.
_MISMATCH_SENT_SPLIT_RE = re.compile(r'(?<=[.!?])\s+|\n+')


def _possessive_or_for_names(text, first_names):
    """The DISTINCT registered first names that appear in `text` in a
    PROMINENT ownership form — possessive ("Luca's") or "for <name>" — as
    opposed to an incidental mention. `first_names` is the (lower, display)
    list from _registered_first_names. Returns display names, first-seen order.

    This is deliberately STRICTER than _registered_names_in_text: a bare
    word-boundary hit ("...and Luca came too") does NOT count. Only the
    possessive / "for Luca" shapes signal that the sentence is ABOUT that kid,
    which is what makes the Charles-item-says-'Complete Luca's form' case a real
    attribution conflict rather than noise."""
    low = (text or '').lower()
    if not low:
        return []
    found = []
    for low_first, disp in first_names:
        esc = re.escape(low_first)
        poss = r"(?:'s|’s)\b"
        if low_first.endswith('s'):
            # s-ending names also take the bare-apostrophe possessive
            # ("Charles' form") — same ownership claim, same evidence class.
            poss = r"(?:(?:'|’)s?)(?!\w)"
        pat = r"\b" + esc + poss + r"|\bfor\s+" + esc + r"\b"
        if re.search(pat, low):
            if disp not in found:
                found.append(disp)
    return found


def _strip_sentences_naming_kid(text, kid_display):
    """Remove every sentence in `text` whose possessive/"for" form names
    `kid_display`, re-join the rest. Returns (new_text, removed_bool). Used by
    branch (b) of resolve_title_body_kid_mismatch to drop the conflicting
    possessive sentence so the rendered item reads consistently for the kid it
    stays tagged to. The full text still reaches the parent via 'See email'."""
    if not text:
        return text, False
    first = (str(kid_display).split() or [''])[0].lower()
    if not first:
        return text, False
    esc = re.escape(first)
    pat = re.compile(r"\b" + esc + r"(?:'s|’s)\b|\bfor\s+" + esc + r"\b",
                     re.IGNORECASE)
    parts = [p for p in _MISMATCH_SENT_SPLIT_RE.split(text) if p and p.strip()]
    if not parts:
        return text, False
    kept = []
    removed = False
    for p in parts:
        s = p.strip()
        if pat.search(s):
            removed = True
            continue
        kept.append(s)
    if not removed:
        return text, False
    return ' '.join(kept), True


def resolve_title_body_kid_mismatch(parsed_data, known_children):
    """FIX 1 (2026-07-08 spot check) — the Charles/Luca case: an item tagged to
    registered kid X whose DESCRIPTION prominently names a DIFFERENT single
    registered kid Y ("Complete Luca's ... form" on an item tagged Charles).

    DESCRIPTION-STRIP ONLY, by consolidation ruling (2026-07-30). For each
    item currently attributed to a registered kid X:
      * Find the DISTINCT registered kids named in the DESCRIPTION in possessive
        or "for <name>" form (_possessive_or_for_names). Consider only the case
        of EXACTLY ONE such kid Y, and only when Y != X (both on roster).
      * If the TITLE also names Y (not X) in that prominent form -> NO-OP:
        the title-framed shape is apply_title_kid_override's jurisdiction
        (TITLE_KID_OVERRIDE_ENABLED), the single override path. Stripping
        the Y-sentence here would erase the true subject's evidence. The
        former branch (a) that reattributed this shape was RETIRED; see git
        history.
      * Otherwise (title names X, or names no kid) -> KEEP X, but STRIP the
        conflicting possessive sentence from the rendered description so the
        parent sees a consistent item. Full text stays via See email.

    No-op when the names agree, when the description names 2+ kids (ambiguous —
    a comma-multi item is intentionally left alone), or when Y isn't on the
    roster. Every correction is logged. Pure/deterministic — reads NO env (the
    caller owns the flag). Fail-open. Returns count of items changed."""
    try:
        first_names = _registered_first_names(known_children)
        if not first_names:
            return 0
        registered_lowers = {lf for lf, _ in first_names}
        changed = 0
        for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                cur = (it.get('child') or it.get('child_name') or '').strip()
                cur_l = cur.lower()
                # Only judge items already tagged to a specific registered kid X.
                if cur_l not in registered_lowers:
                    continue
                desc = str(it.get('description', '') or '')
                if not desc:
                    continue
                body_kids = _possessive_or_for_names(desc, first_names)
                if len(body_kids) != 1:
                    continue  # 0 = no conflict; 2+ = ambiguous, leave alone
                y = body_kids[0]
                if y.lower() == cur_l:
                    continue  # description names the SAME kid — no conflict
                # Title-bearing text (headline of the item across types).
                title_blob = ' '.join(
                    str(it.get(f, '') or '') for f in ('title', 'task', 'change'))
                title_kids = _possessive_or_for_names(title_blob, first_names)
                title_names_y = any(k.lower() == y.lower() for k in title_kids)
                title_names_x = any(k.lower() == cur_l for k in title_kids)
                if title_names_y and not title_names_x:
                    # Title-framed Y is apply_title_kid_override's shape (the
                    # one override path). Hands off — stripping Y's sentence
                    # here would erase the true subject's evidence.
                    continue
                # Title names X or no kid -> keep X, strip the conflicting
                # sentence naming Y from the rendered description.
                new_desc, stripped = _strip_sentences_naming_kid(desc, y)
                if stripped:
                    it['description'] = new_desc
                    it['_desc_mismatch_stripped'] = True
                    changed += 1
                    print(f"[attribution] title/body mismatch: kept {cur!r}, "
                          f"stripped sentence naming {y!r} from description")
        return changed
    except Exception as _e:
        print(f"[attribution] title/body mismatch pass skipped (non-fatal): {_e}")
        return 0


def _title_roster_contradiction_enabled() -> bool:
    """TITLE_ROSTER_CONTRADICTION (default OFF) — sub-flag of the override
    pass, chained to TITLE_KID_OVERRIDE_ENABLED (declared in the /admin/flags
    registry, and enforced structurally: the branch lives inside
    apply_title_kid_override, which the parser only calls when the pass flag
    is on). THE CLASS: an item's own headline may not name a set of
    registered kids that excludes the kid it is labelled with — the item's
    own text outranks any email-level inference. Anchor: "Register Charlie
    and/or Louie for ECFS fall after school programs" labelled Eddie
    (meg.murphy07, 2026-07-31 — the extraction model stamped Eddie at email
    scope and the evidence classifier laundered it into 'enrolled_program'
    by finding "Fieldston Middle" elsewhere in the body). Read at call time;
    fail-open False. OFF = byte-identical (shadow-print only)."""
    try:
        import clue_attribution as _clue
        if _clue.enabled():
            # Folded into the door (PR B). The door already replaces a
            # sibling excluded by a 2+ name headline. Leave this flag
            # as a no-op alias while CLUE_ATTRIBUTION_ENABLED is on.
            return False
    except Exception:
        pass
    try:
        return (os.environ.get('TITLE_ROSTER_CONTRADICTION', '') or '') \
            .strip().lower() in ('1', 'true', 'yes', 'on')
    except Exception:  # noqa: BLE001 — fail-open
        return False


def apply_title_kid_override(parsed_data, known_children,
                             corrected_bindings=None):
    """TITLE-EXPLICIT KID CONSISTENCY — the corrective last word on item
    attribution (flag TITLE_KID_OVERRIDE_ENABLED, default OFF; the caller
    owns the flag; pure + fail-open here).

    THE CLASS (live wrong-kid on delivered bytes, 2026-07-30,
    heather.n.soffer): Magnus Health sent per-kid alerts; Luca's alert email
    listed CHARLES's form in the body, so email-level attribution stored
    "Complete Charles's ... Authorized Student Pickup form" with
    child_name=Luca. The later Charles-alert email minted the correctly
    labeled twin, and render dedup RIGHTLY refuses to fold rows with
    different kids — the customer saw the task twice, one wrong kid. The
    wrong label is the root; the visible dup is downstream.

    THE SANCTIONED EXCEPTION TO FILL-ONLY: this pass CAN flip an existing
    non-blank label — that is its purpose — so the evidence bar is the
    strictest we have: the item's OWN TITLE must name EXACTLY ONE registered
    kid in the PROMINENT ownership frame ("Charles's" / "Charles'" / "for
    Charles"), via the SAME comparator FIX-1 uses (_possessive_or_for_names
    — one implementation, no drift). A title that headlines a kid's name in
    possessive form is about that kid; per the founder's "name the kid when
    knowable" plus this delivered wrong-kid case, that outweighs any
    email-level inference. Everything weaker abstains.

    Rules, per item (events 'title' + action_items 'task' ONLY — never
    schedule_changes, never stored 'coming_up' rows, so a user-edited stored
    row is structurally out of reach):
      * exactly ONE registered kid in the ownership frame; zero or 2+ -> no-op.
      * any OTHER registered kid bare-named in the title ("Charles and
        Luca's forms") -> no-op (the current kid may be the second subject).
      * current label a DIFFERENT registered kid -> OVERRIDE to the title
        kid; blank/Unknown -> FILL. Family/Both stays untouched (a
        family-wide item may name one kid incidentally). A specific
        non-registered label stays untouched (not ours to reinterpret).
      * USER CORRECTION GUARD: if the user corrected this item's sender
        domain to bind to the CURRENT kid (sender_kid_bindings,
        source='correction' — the only correction store visible at parse
        time; stored-row edits live in editor_actions and are out of scope
        because 'coming_up' is excluded), the current label is user-backed
        -> no-op.
      * party-invite recovery rows are skipped (their synthesized title
        possessive-names the HONOREE by construction; recovery's 'Family'
        is authoritative — same precedent as _enforce_title_name_routing).

    Provenance: kid_resolution_source='title_explicit' (registered in
    PROFILE_RESOLUTION_SOURCES) + kid_resolution_detail naming old/new, plus
    the item-level _routing_source='title_explicit'. Returns count changed."""
    try:
        first_names = _registered_first_names(known_children)
        if not first_names:
            return 0
        registered_lowers = {lf for lf, _ in first_names}
        try:
            from sender_utils import extract_domain
        except Exception:
            extract_domain = None
        changed = 0
        for key, title_field in (('events', 'title'),
                                 ('action_items', 'task')):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                if it.get('_recovered_from') == 'party_invite':
                    continue
                title = str(it.get(title_field) or '')
                if not title.strip():
                    continue
                frame = _possessive_or_for_names(title, first_names)
                if len(frame) != 1:
                    # No (single) ownership-frame claim. TITLE ROSTER
                    # CONTRADICTION (TITLE_ROSTER_CONTRADICTION, default OFF,
                    # chained to this pass's flag): the item's own headline
                    # bare-names registered kid(s) and the current label is a
                    # registered kid NOT among them -> the item's own text
                    # outranks the email-level inference; replace the label
                    # with the title-named kid(s). Reuses _registered_names_
                    # in_text verbatim (so _COMMON_WORD_NAMES protection comes
                    # free), the user-correction guard, and the party-invite /
                    # empty-title skips above. Only ever CORRECTS a specific
                    # registered-kid label — Family/Both/blank/unregistered
                    # and multi-kid labels are never touched, so it can never
                    # manufacture a claim, only fix a contradicted one. Runs
                    # before evidence stamping (claude_parser call order), so
                    # a corrected row re-stamps as named_in_source naturally.
                    try:
                        cur = (it.get('child') or it.get('child_name')
                               or '').strip()
                        cur_l = cur.lower()
                        if ',' in cur:
                            continue  # multi-kid label: out of scope
                        if cur_l not in registered_lowers:
                            continue  # only corrects a specific registered kid
                        names = _registered_names_in_text(title, first_names)
                        # TWO OR MORE named kids required (narrowed 2026-08-03,
                        # adversarial review). At len 1 every measured firing
                        # was a FALSE POSITIVE that moved a CORRECT label onto
                        # a sibling, because a lone bare first name in a
                        # headline is usually somebody ELSE with that name:
                        # "RSVP to Charlie Bergman's birthday party", "Return
                        # the signed permission slip to Ms. Charlie Wilson",
                        # "Pay the deposit for the Charlie Parker jazz
                        # workshop", "Confirm carpool: Charlie drives
                        # Tuesday". >=2 also matches the branch's own class
                        # statement — a SET of registered kids that excludes
                        # the labelled one — and a set is much harder to
                        # produce by coincidence. The anchor names Charlie AND
                        # Louie, so it survives the narrowing.
                        if len(names) < 2:
                            continue
                        if cur_l in {n.lower() for n in names}:
                            # The labelled kid IS among the named set, so
                            # there is no CONTRADICTION and this branch
                            # abstains — even though the headline names a
                            # sibling too ("Consent Forms for Tatum Fleck and
                            # for Eleanor Fleck" labelled Eleanor keeps its
                            # single-kid label). Deliberate: widening the
                            # label to the union would make this branch
                            # MANUFACTURE a claim rather than correct a
                            # contradicted one, and the union is wrong
                            # whenever the second name is context rather than
                            # a second subject ("Consent form for Tatum, due
                            # before Eleanor's trip"). Multi-subject expansion
                            # is a different class with its own risk; it needs
                            # its own measurement, not a free ride here.
                            continue
                        # User-correction guard — same as the frame branch.
                        if corrected_bindings and extract_domain:
                            try:
                                dom = extract_domain(
                                    it.get('source_sender') or '')
                                bound = {str(k or '').strip().lower()
                                         for k in (corrected_bindings.get(dom)
                                                   or set())}
                                if cur_l in bound:
                                    continue  # current label is user-backed
                            except Exception:
                                pass
                        new_label = ','.join(names)
                        if not _title_roster_contradiction_enabled():
                            # OFF-state shadow counter (evidence-bar idiom):
                            # blast radius measurable from logs before a flip.
                            print(f"[attribution] title-roster would-correct: "
                                  f"{cur!r} -> {new_label!r} on {title[:60]!r}")
                            continue
                        it['child'] = new_label
                        it['child_name'] = new_label
                        it['_routing_source'] = 'title_roster_contradiction'
                        it['kid_resolution_source'] = 'title_roster_contradiction'
                        it['kid_resolution_detail'] = (
                            f'old={cur} new={new_label}')
                        changed += 1
                        print(f"[attribution] title-roster contradiction: "
                              f"{cur!r} -> {new_label!r} on {title[:60]!r}")
                    except Exception as _trc_e:
                        print(f"[attribution] title-roster branch skipped "
                              f"(non-fatal): {_trc_e}")
                    continue          # zero or several framed kids: no claim
                target = frame[0]
                # Any OTHER registered kid bare-named in the same title is a
                # second subject ("Charles and Luca's forms") -> abstain.
                low_title = title.lower()
                others_named = False
                for low_first, disp in first_names:
                    if disp == target:
                        continue
                    if re.search(r'\b' + re.escape(low_first) + r'\b',
                                 low_title):
                        others_named = True
                        break
                if others_named:
                    continue
                cur = (it.get('child') or it.get('child_name') or '').strip()
                cur_l = cur.lower()
                if cur_l == target.lower():
                    continue          # already right
                if cur_l in ('family', 'both'):
                    continue          # family-wide claim stays
                if cur_l in ('', 'unknown'):
                    old_label = cur or 'blank'
                elif cur_l in registered_lowers:
                    # User-correction guard before overriding a real kid.
                    if corrected_bindings and extract_domain:
                        try:
                            dom = extract_domain(
                                it.get('source_sender') or '')
                            bound = {str(k or '').strip().lower()
                                     for k in (corrected_bindings.get(dom)
                                               or set())}
                            if cur_l in bound:
                                continue      # current label is user-backed
                        except Exception:
                            pass
                    old_label = cur
                else:
                    continue          # specific non-registered label: hands off
                it['child'] = target
                it['child_name'] = target
                it['_routing_source'] = 'title_explicit'
                it['kid_resolution_source'] = 'title_explicit'
                it['kid_resolution_detail'] = (
                    f'old={old_label} new={target}')
                changed += 1
                print(f"[attribution] title-explicit kid: {old_label!r} -> "
                      f"{target!r} on {title[:60]!r}")
        return changed
    except Exception as _e:
        print(f"[attribution] title-kid override skipped (non-fatal): {_e}")
        return 0


def apply_camp_routing(items, children):
    """Post-extraction pass: for each item whose source email matches exactly
    one kid's camp, route it to that kid (when currently unattributed/Family)
    and give it a friendly camp-milestone title ('First Day of Camp Vega').
    Mutates items; returns count re-routed. Events use 'child_name',
    schedule_changes use 'child'; titles use 'title' or 'task'."""
    routed = 0
    for it in (items or []):
        kid, camp = _match_camp(
            children,
            sender=it.get('source_sender') or '',
            subject=it.get('source_subject') or '',
            body=f"{it.get('title', '')} {it.get('task', '')} {it.get('description', '')}",
        )
        if not kid:
            continue
        matched = [k.strip() for k in kid.split(',') if k.strip()]
        field = 'child' if ('child' in it and 'child_name' not in it) else 'child_name'
        cur = (it.get(field) or '').strip()
        cur_l = cur.lower()
        if cur_l in ('', 'family', 'both', 'unknown', 'none'):
            # Fill a blank/Family tag (original behavior).
            it[field] = kid
            it['_routing_source'] = 'camp_kid'
            routed += 1
        elif len(matched) >= 2:
            # SHARED program: 2+ registered kids attend this camp. Make the label
            # CONSISTENT instead of leaving the parser's over-specific single-kid
            # guess (the Jack/Lucie/Family roulette). If the item distinctively
            # names ONE kid ("Jack's session ends"), that one is correct; else a
            # generic shared item ("Theme Day") tagged to a subset is relabeled
            # with the full matched set. Only touches a tag that is one of the
            # matched kids -- never clobbers an unrelated kid.
            item_text = (f"{it.get('title', '')} {it.get('task', '')} "
                         f"{it.get('description', '')}")
            specific = _names_one_kid(item_text, matched)
            if specific:
                if cur != specific:
                    it[field] = specific
                    it['_routing_source'] = 'camp_kid_corrected'
                    routed += 1
            elif cur != kid and cur_l in {m.lower() for m in matched}:
                it[field] = kid
                it['_routing_source'] = 'camp_kid_shared'
                routed += 1
        if it.get('title'):
            it['title'] = camp_milestone_title(it['title'], camp)
        elif it.get('task'):
            it['task'] = camp_milestone_title(it['task'], camp)
    return routed


def camp_milestone_title(title, camp_name):
    """Friendly, camp-qualified titles for the common camp session
    milestones. Returns the rewritten title, or the original if nothing
    matches (or no camp name). Patterns are qualified so 'last day to
    register' is NOT renamed to a session last-day."""
    if not camp_name:
        return title
    camp = str(camp_name).strip()
    t = (title or '').lower()
    if any(k in t for k in ('opening day', 'first day of camp', 'camp begins',
                            'camp starts', 'arrival day')):
        return f"First Day of {camp}"
    if any(k in t for k in ('camp ends', 'last day of camp', 'closing day',
                            'camp closes', 'departure day', 'pickup day', 'pick-up day')):
        return f"Last Day of {camp}"
    if 'visiting day' in t:
        return f"{camp} Visiting Day"
    if ('phone call' in t or 'phone reservation' in t or 'call reservation' in t
            or ('reserve' in t and 'call' in t)):
        return f"Reserve Phone Calls, {camp}"
    # Theme/spirit/water-day-style camp days (B2, 2026-06-18): lead with the
    # PROGRAM name, never a bare "Theme Day". Format mirrors "{camp} Visiting
    # Day"; no em-dash (house rule). Skip if the title already names the camp.
    for kw, label in _CAMP_DAY_MILESTONES:
        if kw in t:
            if _camp_compress(camp) and _camp_compress(camp) in _camp_compress(title):
                return title
            return f"{camp} {label}"
    return title


# Camp "special day" milestones (B2). Bare in a parser title ("Theme Day") ->
# program-qualified ("Camp Ramapo Theme Day"). General over camps, not per-camp.
_CAMP_DAY_MILESTONES = [
    ('theme day', 'Theme Day'),
    ('spirit day', 'Spirit Day'),
    ('water day', 'Water Day'),
    ('color war', 'Color War'),
    ('pajama day', 'Pajama Day'),
    ('crazy hair day', 'Crazy Hair Day'),
    ('talent show', 'Talent Show'),
    ('carnival', 'Carnival'),
    ('field trip', 'Field Trip'),
]


# ===================== shared-camp fan-out (default-OFF) ===============
# Caller owns the SHARED_CAMP_FANOUT flag; these functions read NO env and are a
# SIBLING of _match_camp/apply_camp_routing (the unflagged path is untouched).
#
# Why a separate matcher (Part A): _match_camp compresses the registered name
# ('Camp Ramapo' -> 'campramapo') and substring-searches the email blob, but the
# camp's REAL name/domain is word-reversed ('Ramapo Country Day Camp' /
# 'ramapocamp' -> 'ramapocamp'), so 'campramapo' is not a substring of
# 'ramapocamp' and the match FAILS. Here we match on DISTINCTIVE tokens,
# order-independent: tokenize the registered name, drop the generic camp-type /
# qualifier words via the shared _ORG_GENERIC_TOKENS stoplist, and require that a
# remaining distinctive token (len >= 4, e.g. 'ramapo') appears as a SUBSTRING of
# the compressed blob. Substring (not token-equality) is deliberate — it is what
# lets the single token 'ramapo' match the concatenated 'ramapocamp'. A camp
# whose registered name is ALL generic words ('Summer Camp') yields no
# distinctive token -> never matches (safe, no over-fire).

def _shared_camp_attending_kids(children, blob_tokens):
    """Part A. The ORDERED, de-duped list of registered kids whose camp matches
    this email. `blob_tokens` is the SET of word-boundary tokens from the email
    (sender display name + subject + body). A kid's camp matches only when ALL of
    its distinctive tokens (len >= 4, after the generic stoplist) are present as
    whole tokens — mirroring _match_school, NOT a single compressed substring.

    Hardened 2026-06-28 after an adversarial review found the one-token-substring
    version put a sibling on a camp they don't attend: 'Ramapo Country Day' and
    'Ramapo Ridge' both single-matched 'ramapo', and 'pine' substring-matched
    'pinewood'. Requiring ALL tokens + word-boundary kills both. The founder's
    real case still works: 'Camp Ramapo' -> {'ramapo'}, and 'ramapo' is a whole
    token in the sender 'Ramapo Country Day Camp'."""
    if not blob_tokens:
        return []
    attending = []  # FIRST names, roster order, de-duped
    for c in (children or []):
        full = (c.get('name') if isinstance(c, dict) else c)
        full = str(full or '').strip()
        if not full:
            continue
        matched = False
        for camp in str((c.get('camp') if isinstance(c, dict) else '') or '').split(','):
            dts = [t for t in distinctive_tokens(camp) if len(t) >= 4]
            # need at least one distinctive token AND every one of them present
            if dts and all(t in blob_tokens for t in dts):
                matched = True
                break
        # Emit the FIRST name (full.split()[0]) so the fanned-out multi-kid
        # child_name value shares ONE format with apply_explicit_name_attribution
        # (which routes via _registered_first_names -> first names). Dedup on the
        # first name; preserve roster iteration order.
        if matched:
            first = full.split()[0]
            if first and first not in attending:
                attending.append(first)
    return attending


def apply_shared_camp_fanout(parsed_data, known_children):
    """SHARED-CAMP FAN-OUT (default-OFF; the caller owns the SHARED_CAMP_FANOUT
    flag). Fixes the real founder-account bug where Lucie and Jack both attend
    'Camp Ramapo' but the camp's camp-WIDE rows ('Water Day', 'Camp Closed',
    'Favorite Team Day') were each tagged to ONE kid at random instead of BOTH.

    For each item, Part A finds the SET of registered kids whose camp this email
    matches (distinctive-token, order-independent — so 'Camp Ramapo' matches the
    word-reversed 'Ramapo Country Day Camp'/'ramapocamp'). Then:

      * Fewer than 2 attending kids        -> leave the item ALONE. Single-kid
        camps and non-camp emails never fan out (the existing camp router already
        handles the single-kid case).
      * 2+ attending kids AND the item's OWN text names ANY registered kid
        ('Lucie's group leader', 'Jack and Lucie's bus') -> leave it ALONE. A
        kid-named item is authoritative; we never override it.
      * 2+ attending kids AND the item is CAMP-WIDE (its own text names NONE of
        the registered kids) -> set child/child_name to the comma-joined set of
        ALL attending kids (the render turns the comma list into side-by-side
        pills).

    False-positive guards: only fires when 2+ kids DEMONSTRABLY share the camp;
    only on items that name no specific kid; distinctive tokens must be >= 4 chars
    and non-generic, so an all-generic camp name ('Summer Camp') and a camp token
    that two unrelated camps merely share ('camp', 'day') can't drive a match.
    Reuses _registered_names_in_text, so common-word kid names (Will/Grace/...)
    still need possessive / 'for <name>' context to count as 'names a kid'.

    Deterministic apart from ONE env read (2026-08-09): the per-item promotion
    gate below reads PROMOTION_RESPECTS_ABSTENTION at call time. With that flag
    OFF (the default) this function is byte-identical to its pre-gate
    behaviour; the gate only evaluates and logs. Fail-open: any exception
    leaves parsed_data untouched. Returns the count of items changed."""
    try:
        first_names = _registered_first_names(known_children)
        changed = 0
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                # WORD-BOUNDARY tokens of the email (sender display + subject +
                # body), not a compressed substring blob — so 'pine' can't match
                # 'pinewood' and 'ramapo' must appear as a whole token.
                _raw = (f"{it.get('source_sender', '')} {it.get('source_subject', '')} "
                        f"{it.get('title', '')} {it.get('task', '')} "
                        f"{it.get('change', '')} {it.get('description', '')}").lower()
                blob_tokens = set(re.findall(r'[a-z0-9]+', _raw))
                attending = _shared_camp_attending_kids(known_children, blob_tokens)
                if len(attending) < 2:
                    continue  # not a shared camp from this email -> leave alone
                # CAMP-WIDE vs KID-NAMED: if the item's OWN text names ANY
                # registered kid, it is authoritative -> leave untouched.
                own_text = ' '.join(
                    str(it.get(f, '') or '') for f in _NAME_BEARING_FIELDS)
                if _registered_names_in_text(own_text, first_names):
                    continue
                value = ','.join(attending)
                # Mirror apply_camp_routing's field selection so the fanned value
                # lands where the proven camp path writes (events: child_name;
                # schedule_changes: child).
                field = ('child' if ('child' in it and 'child_name' not in it)
                         else 'child_name')
                cur = (it.get(field) or '').strip()
                if cur == value:
                    continue  # already correct -> no-op
                # GENERIC-ATTRIBUTION GUARD (cardinal-sin protection, mirrors
                # apply_camp_routing): only fan out a generic tag, or one whose
                # kid(s) already attend this camp. NEVER clobber a confident
                # specific kid who is NOT in the attending set (e.g. a Tennis
                # Academy item tagged 'Maya' must not become 'Ari,Noa').
                _generic = {'', 'family', 'unknown', 'both', 'none'}
                _att_l = {a.lower() for a in attending}
                _cur_kids = [k.strip().lower() for k in cur.split(',') if k.strip()]
                if cur.lower() not in _generic and not all(
                        k in _att_l or k in _generic for k in _cur_kids):
                    continue
                # THE PROMOTION GATE (PROMOTION_RESPECTS_ABSTENTION, default
                # OFF). A deterministic fanout that overrides a model
                # abstention on a token match is exactly the keyword-beats-
                # model move the gate exists to stop; exempting this pass
                # would leave a hole big enough for the original defect (two
                # kids both listed 'Tennis' -> an adult tennis item fans to
                # both). With the gate on, the fanout serves the genuinely
                # blank rows, which is what a backstop should do.
                if promotion_withheld(it, 'shared_camp_fanout'):
                    continue
                it[field] = value
                it['_routing_source'] = 'shared_camp_fanout'
                record_promotion('shared_camp_fanout')
                changed += 1
        return changed
    except Exception as _e:
        # Fail-open: attribution must never raise into the pipeline.
        print(f"[attribution] shared-camp fan-out skipped (non-fatal): {_e}")
        return 0


# ============= camp-wide kid EXPANSION (default-OFF, CAMP_WIDE_KIDS) ===========
# Caller owns the CAMP_WIDE_KIDS flag; this function reads NO env.
#
# Why this is SEPARATE from apply_shared_camp_fanout: the fan-out leaves an item
# ALONE the moment its own text (title/task/...) names a registered kid, because
# a kid-named item is treated as authoritative. But the parser sometimes
# PERSONALIZES a camp-WIDE email by writing one kid's first name straight INTO the
# title it composes ('Dress Lucie in her favorite team jersey for Favorite Team
# Day at Ramapo Country Day Camp'). The fan-out sees 'Lucie' in the title and
# skips it, so the item stays Lucie-only even though BOTH Jack and Lucie attend
# Ramapo. The Water-Day row from the same camp dual-tags because its title carries
# no kid name, so the fan-out fires on it — the difference is entirely whether the
# parser happened to sew a name into the title.
#
# The KEY CHECK that distinguishes a genuinely-personalized camp email from an
# invented personalization is the SOURCE email itself: if the tagged kid's first
# name does NOT appear anywhere in the source subject/body, the parser invented
# the personalization on a camp-wide notice -> expand to all siblings. If the kid
# IS named in the source ('Lucie's swim group moves to 10am'), the email really is
# kid-specific -> do nothing. Source text is passed in by the caller via a
# gmail_id -> (subject, body) lookup, because items don't carry the raw body.
#
# This is an EXPANSION (adds siblings), never a MOVE: the originally-tagged kid is
# always retained, so the named-kid attribution floor is never violated.

# The her/his -> their rewrite is applied ONLY to the title we rewrite, and ONLY
# when we successfully substitute the kid name token — never to descriptions.
# Case-preserving via _preserve_case; mapping is inline in _rewrite_camp_title.

# Same honorifics as _HONORIFIC_TAIL_RE (person-frame detector, later in this
# file). A name after St./Saint/Ms./Mr./Mt. is a place or staff name, not a
# kid. IGNORECASE so "ST. JOHN" is protected the same as "St. John".
# Anchor (tyrrellandmichael, 2026-08-17): "St. John the Divine" rendered
# "St. Caroline the Divine" when the grade-level veto swapped the sibling
# name through a church name.
_TITLE_HONORIFIC_TAIL_RE = re.compile(
    r"\b(?:Ms|Mrs|Mr|Miss|Dr|St|Saint|Mt|Coach|Nurse|Principal)\.?\s*$",
    re.IGNORECASE)


def _honorific_framed(text, start):
    """True when the token at `start` is 'St. John' / 'Ms. John' / etc."""
    if not text or start <= 0:
        return False
    return bool(_TITLE_HONORIFIC_TAIL_RE.search(text[:start]))


def _preserve_case(src, repl):
    """Return `repl` cased to mirror `src`: ALL CAPS -> upper, Titlecase -> title,
    else lower. Used so 'Her'->'Their' and 'HER'->'THEIR' inside a title."""
    if src.isupper():
        return repl.upper()
    if src[:1].isupper():
        return repl[:1].upper() + repl[1:]
    return repl


def _rewrite_camp_title(title, kid_first, joined_display):
    """Deterministic, safe title rewrite for a personalized camp-wide title.

    Replaces the single kid's first-name token with `joined_display`
    ('Jack & Lucie') and maps that SAME title's her/his/hers pronouns to
    their/theirs (whole-word, case-preserving). Returns the rewritten title, or
    None when the rewrite would be awkward/unsafe (name token absent, or appears
    2+ times, or a possessive form of the name like "Lucie's" that we can't map
    cleanly). None means: keep the title as-is, expand pills only."""
    if not title or not kid_first:
        return None
    low = title.lower()
    kf = kid_first.lower()
    # Possessive form of the name ("Lucie's ...") is a possessive chain we won't
    # try to rewrite -> pills-only fallback.
    if re.search(r'\b' + re.escape(kf) + r"(?:'s|’s)\b", low):
        return None
    # The bare name token must appear EXACTLY once. 0 -> nothing to rewrite;
    # 2+ -> ambiguous, don't risk a mangled title.
    occurrences = list(re.finditer(r'\b' + re.escape(kf) + r'\b', title,
                                   flags=re.IGNORECASE))
    if len(occurrences) != 1:
        return None
    if _honorific_framed(title, occurrences[0].start()):
        return None  # "St. John the Divine" is a place, not a kid token

    # Substitute the name token, preserving nothing special (joined_display is a
    # fixed display string like 'Jack & Lucie').
    def _name_sub(m):
        return joined_display
    new_title = re.sub(r'\b' + re.escape(kf) + r'\b', _name_sub, title, count=1,
                       flags=re.IGNORECASE)

    # Map her/his/hers -> their/theirs across the whole (single-sentence) title.
    def _pron_sub(m):
        w = m.group(0)
        wl = w.lower()
        if wl in ('her', 'his'):
            return _preserve_case(w, 'their')
        if wl in ('hers',):
            return _preserve_case(w, 'theirs')
        return w
    new_title = re.sub(r'\b(her|his|hers)\b', _pron_sub, new_title,
                       flags=re.IGNORECASE)
    return new_title


def swap_invented_name_in_title(title, from_first, to_first):
    """Rewrite a title/task that carries an INVENTED kid name so the text agrees
    with a corrected attribution (the Charles/Luca visible-contradiction class).

    Used ONLY on a MOVE where the from-kid's name was PROVEN absent from the
    source email (invented personalization) — the caller guarantees this. We are
    NOT rewriting anything the email actually said; we're undoing a name the
    parser fabricated onto its own composed title.

    Behavior, given from_first='Spencer', to_first='Julian':
      - possessive "Spencer's" / "Spencer’s" -> "Julian's" (case-preserving),
      - bare "Spencer"                         -> "Julian" (case-preserving),
      whole-word, applied to EVERY occurrence (they're all the same invented
      name, so all should agree with the new pill).

    AMBIGUITY -> NEUTRAL STRIP instead of swap: if the from-name appears 3+ times
    OR inside a quoted phrase ("..."/'...'/“...”), we don't trust a mechanical
    swap to read cleanly, so we STRIP the invented possessive to neutral wording
    ("Spencer's 3K registration packet" -> "the 3K registration packet") and drop
    a bare-name occurrence. Neutral is always safe: it removes the wrong name
    without asserting a new one in prose.

    HONORIFIC / PLACE NAMES are never swapped: "St. John the Divine" is a
    church, not kid John. The veto can still move the pill; the place name
    stays. Same skip for Ms./Mr./Dr./Saint/Mt. (see _honorific_framed).

    Returns the rewritten string, or the ORIGINAL unchanged when the from-name
    isn't present at all (nothing to fix). Pure/deterministic. Never raises."""
    try:
        if not title or not from_first or not to_first:
            return title
        ff = from_first.lower()
        poss = r"\b" + re.escape(ff) + r"(?:'s|’s)\b"
        bare = r"\b" + re.escape(ff) + r"\b"
        # Count only kid-shaped occurrences. "St. John" is a place, not a kid.
        swappable = [m for m in re.finditer(bare, title, flags=re.IGNORECASE)
                     if not _honorific_framed(title, m.start())]
        n_occ = len(swappable)
        if n_occ == 0:
            return title  # invented name not in the title -> nothing to do

        # Ambiguity signals -> neutral strip rather than a mechanical swap.
        # Only DOUBLE quotes (straight + curly) count as a quoted phrase: a
        # straight single quote is almost always the possessive/contraction
        # marker in these titles ("Spencer's"), not a quotation delimiter, so
        # including it would false-fire on the common possessive case.
        in_quote = bool(re.search(
            r'["“”][^"“”]*\b' + re.escape(ff) + r'\b[^"“”]*["“”]',
            title, re.IGNORECASE))
        if n_occ >= 3 or in_quote:
            # Possessive "Spencer's X" -> "the X"; collapse leftover double space.
            # Leave honorific-framed tokens (St. John) untouched.
            def _poss_strip(m):
                if _honorific_framed(m.string, m.start()):
                    return m.group(0)
                return 'the '
            out = re.sub(poss + r'\s+', _poss_strip, title, flags=re.IGNORECASE)

            def _bare_strip(m):
                if _honorific_framed(m.string, m.start()):
                    return m.group(0)
                # Drop the invented token and a neighboring space.
                return ''
            out = re.sub(r'\s*' + bare, _bare_strip, out, flags=re.IGNORECASE)
            out = re.sub(r'\s{2,}', ' ', out).strip()
            return out or title

        # Clean swap. Possessive first so we don't strip the 's.
        def _poss_sub(m):
            if _honorific_framed(m.string, m.start()):
                return m.group(0)
            return _preserve_case(m.group(0)[:len(from_first)], to_first) + \
                m.group(0)[len(from_first):]
        out = re.sub(poss, _poss_sub, title, flags=re.IGNORECASE)

        def _bare_sub(m):
            if _honorific_framed(m.string, m.start()):
                return m.group(0)
            return _preserve_case(m.group(0), to_first)
        out = re.sub(bare, _bare_sub, out, flags=re.IGNORECASE)
        return out
    except Exception:
        return title


def apply_camp_wide_kids(parsed_data, known_children, source_lookup=None):
    """CAMP-WIDE KID EXPANSION (default-OFF; caller owns the CAMP_WIDE_KIDS flag).

    For each item currently attributed to EXACTLY ONE registered kid, where:
      1. the item's SOURCE email matches a camp that 2+ registered kids attend
         (distinctive-token match on sender+subject+body, same matcher the
         fan-out uses), AND
      2. the tagged kid's first name does NOT appear anywhere in the source
         subject/body (the parser invented the personalization),
    expand child/child_name to the comma-joined roster of ALL attending siblings
    (first names, roster order) and, when the title embeds the single kid's name,
    rewrite the title in place ('Dress Lucie in her ...' -> 'Dress Jack & Lucie in
    their ...'). If the title rewrite would be awkward, keep the title and expand
    the pills only (never skip the expansion).

    `source_lookup`: a dict gmail_id -> {'subject': str, 'body': str} (or a
    callable gmail_id -> that dict). When absent for an item, the item's own
    source_subject/source_subject_full is used as the source text and the body
    check is skipped conservatively (see below). The original kid is ALWAYS
    retained (expansion, never a move). Respects existing multi-kid items
    (already 2+ -> no-op). Camp items are NOT grade-scoped, so this does not
    consult grade filters.

    Pure/deterministic — reads NO env. Fail-open: any exception leaves
    parsed_data untouched. Returns the count of items changed."""
    try:
        first_names = _registered_first_names(known_children)  # [(low, display)]
        if len(_distinct_kid_displays(first_names)) < 2:
            return 0  # a single-kid family can never camp-share
        changed = 0

        def _source_text(it):
            """(subject, body) for this item's source email. Prefers the caller's
            gmail_id lookup (the real body); falls back to the item's stored
            source subject when no body is available."""
            gid = (it.get('gmail_id') or '').strip()
            rec = None
            if source_lookup and gid:
                rec = source_lookup(gid) if callable(source_lookup) else source_lookup.get(gid)
            if rec:
                return (str(rec.get('subject') or ''), str(rec.get('body') or ''))
            # No body available -> use the stored subject only. Body is '' so the
            # KEY CHECK runs against subject alone.
            subj = (it.get('source_subject_full') or it.get('source_subject') or '')
            return (str(subj), '')

        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                field = ('child' if ('child' in it and 'child_name' not in it)
                         else 'child_name')
                cur = (it.get(field) or '').strip()
                # GUARD: must currently be exactly ONE registered kid. Blank /
                # Family / multi-kid are all out of scope for this pass.
                cur_kids = [k.strip() for k in cur.split(',') if k.strip()]
                if len(cur_kids) != 1:
                    continue
                tagged = cur_kids[0]
                tagged_low = tagged.lower()
                # The tag may be a full name; compare on the first token so a
                # stored 'Lucie Grosbard' still resolves to the registered kid.
                tagged_first_low = tagged_low.split()[0] if tagged_low else ''
                reg = next(((l, d) for l, d in first_names if l == tagged_first_low), None)
                if not reg:
                    continue  # tagged value isn't a registered kid -> leave alone

                subject, body = _source_text(it)
                src_blob = f"{it.get('source_sender', '')} {subject} {body}".lower()
                blob_tokens = set(re.findall(r'[a-z0-9]+', src_blob))
                attending = _shared_camp_attending_kids(known_children, blob_tokens)
                if len(attending) < 2:
                    continue  # source doesn't match a 2+-kid shared camp
                # The tagged kid must actually attend this camp — otherwise this
                # is some other single-kid attribution we must not touch.
                att_low = {a.lower() for a in attending}
                if reg[0] not in att_low:
                    continue

                # THE KEY CHECK: the tagged kid's first name must NOT appear in
                # the SOURCE subject/body. If it does, the email is genuinely
                # kid-specific -> do nothing. Common-word names require possessive
                # / 'for <name>' context (reuse the shared matcher on source text
                # only, restricted to the tagged kid).
                src_names = _registered_names_in_text(
                    f"{subject} {body}", [(reg[0], reg[1])])
                if src_names:
                    continue  # kid named in source -> kid-specific, leave alone

                # EXPAND. Comma-joined first names in roster order (matches the
                # fan-out's format + the multi-pill renderer's comma split).
                value = ','.join(attending)
                if value == cur:
                    continue  # already the full roster (shouldn't happen at len 1)
                it[field] = value
                it['_routing_source'] = 'camp_wide_kids'
                changed += 1

                # TITLE: if the title embeds the single kid's first name, rewrite
                # it deterministically. joined_display uses ' & ' for readability
                # ('Jack & Lucie'). Awkward -> pills-only (title kept).
                title_field = ('title' if 'title' in it else
                               'task' if 'task' in it else
                               'change' if 'change' in it else None)
                if title_field:
                    joined_display = ' & '.join(attending)
                    rewritten = _rewrite_camp_title(
                        it.get(title_field) or '', reg[1], joined_display)
                    if rewritten:
                        it[title_field] = rewritten
        return changed
    except Exception as _e:
        # Fail-open: attribution must never raise into the pipeline.
        print(f"[attribution] camp-wide kid expansion skipped (non-fatal): {_e}")
        return 0


# ============ COLLECTIVE-KID PHRASE expansion (2026-07-10) ====================
# Anchor (karyn.marciniak): 'Babysitting with Dahlia' tagged Etta only; the
# source said 'Dahlia to babysit THE GIRLS from 1pm to 6pm'. A collective phrase
# ('the girls' / 'the boys' / 'the kids' / 'both girls' / 'all three') that is
# the OPERATIVE subject of the item means ALL the household's kids, not the one
# the parser happened to tag. This is the same shape as apply_camp_wide_kids
# (expand a one-kid tag to the full roster) but the trigger is a SOURCE collective
# phrase rather than a shared-camp match. Reuses the same name-absence guard: if
# the source ALSO names one specific kid for a specific role, we do NOT over-
# expand (the collective phrase must be the subject, not a passing mention).
# Pure/deterministic — reads NO env (caller owns COLLECTIVE_KIDS_EXPANSION).

# Collective phrases, split by how much they assert. GENDERED_ALL ('the girls' /
# 'the boys') means all kids ONLY when the household could plausibly be all-one-
# gender — conservatively, a 2-kid household with no gender data. GENDERLESS
# ('the kids' / 'both kids' / 'all the kids' / 'all three') means all kids in any
# 2+-kid household.
_COLLECTIVE_GENDERLESS_RE = re.compile(
    r"\b(?:the\s+kids|both\s+kids|both\s+of\s+(?:the\s+)?kids|all\s+(?:the\s+|"
    r"three\s+|four\s+|of\s+(?:the\s+|my\s+|our\s+)?)?kids|"
    r"all\s+three|all\s+four|both\s+of\s+them|the\s+children|"
    r"both\s+children|all\s+(?:the\s+)?children|the\s+little\s+ones|"
    r"the\s+twins|both\s+twins)\b",
    re.IGNORECASE,
)
_COLLECTIVE_GENDERED_RE = re.compile(
    r"\b(?:the\s+girls|both\s+girls|both\s+of\s+(?:the\s+)?girls|"
    r"all\s+(?:the\s+|three\s+)?girls|"
    r"the\s+boys|both\s+boys|both\s+of\s+(?:the\s+)?boys|"
    r"all\s+(?:the\s+|three\s+)?boys)\b",
    re.IGNORECASE,
)


def _collective_phrase_present(source_text, n_kids):
    """True iff `source_text` carries a collective-kid phrase that means ALL the
    household's kids for this household size. GENDERLESS ('the kids') always
    counts in a 2+-kid household. GENDERED ('the girls'/'the boys') counts ONLY
    in a 2-kid household (conservative: without per-kid gender data we can't be
    sure 'the girls' == all kids in a 3+-kid mixed household)."""
    low = (source_text or '').lower()
    if not low or n_kids < 2:
        return False
    if _COLLECTIVE_GENDERLESS_RE.search(low):
        return True
    if n_kids == 2 and _COLLECTIVE_GENDERED_RE.search(low):
        return True
    return False


def apply_collective_kids_expansion(parsed_data, known_children, source_lookup=None):
    """COLLECTIVE-KID PHRASE EXPANSION (default-OFF; caller owns the
    COLLECTIVE_KIDS_EXPANSION flag).

    For each item currently attributed to EXACTLY ONE registered kid OR
    Unknown/blank, where the SOURCE email (subject/body) uses a collective-kid
    phrase that means ALL the household's kids (see _collective_phrase_present),
    expand child/child_name to the comma-joined roster of ALL registered kids
    (roster order). Reuses the camp-wide name-absence guard: if the source ALSO
    names one specific kid for a specific role AND does NOT carry a collective
    phrase, it isn't expanded — but the collective phrase, when present, is the
    operative subject, so a source that says both 'pick up Jack' AND 'the girls'
    still expands (the phrase wins). To keep the over-expansion guard, we bail
    when the source names a SPECIFIC kid and has NO collective phrase.

    `source_lookup`: dict/callable gmail_id -> {'subject','body'} (same shape as
    apply_camp_wide_kids). When absent for an item, the item's stored subject is
    used and body is ''. The original kid is ALWAYS retained (expansion, never a
    move). Single-kid households are a no-op. Pure/deterministic — reads NO env.
    Fail-open. Returns the count of items changed."""
    try:
        first_names = _registered_first_names(known_children)  # [(low, display)]
        # KID-count + roster-join semantics: one entry per KID (nickname alias
        # entries repeat a kid's display — joining raw would mint dup pills).
        all_display = _distinct_kid_displays(first_names)
        if len(all_display) < 2:
            return 0  # single-kid household can never collective-expand
        n_kids = len(all_display)
        reg_lowers = {lf for lf, _ in first_names}
        full_roster_value = ','.join(all_display)
        changed = 0

        def _src_text(it):
            gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
            rec = None
            if source_lookup and gid:
                rec = (source_lookup(gid) if callable(source_lookup)
                       else source_lookup.get(gid))
            if rec:
                return (str(rec.get('subject') or ''), str(rec.get('body') or ''))
            subj = (it.get('source_subject_full') or it.get('source_subject') or '')
            return (str(subj), '')

        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                field = ('child' if ('child' in it and 'child_name' not in it)
                         else 'child_name')
                cur = (it.get(field) or '').strip()
                cur_kids = [k.strip() for k in cur.split(',') if k.strip()]
                # In scope: blank / Unknown / a single registered kid. A row
                # already tagged to 2+ kids, or to Family, is left alone.
                if len(cur_kids) > 1:
                    continue
                if cur_kids:
                    low = cur_kids[0].lower()
                    if low in ('family', 'both'):
                        continue  # a deliberate group label -> not our case
                    if low not in ('unknown', ''):
                        # a single specific tag: must be a REGISTERED kid to touch
                        if low.split()[0] not in reg_lowers:
                            continue

                subject, body = _src_text(it)
                blob = f"{subject} {body}"
                if not _collective_phrase_present(blob, n_kids):
                    continue  # no operative collective phrase -> leave alone

                # OVER-EXPANSION GUARD: if the source names a SPECIFIC registered
                # kid for a role AND there is NO collective phrase, we'd never get
                # here (the phrase check above already gated). But guard the mixed
                # case: when the source names exactly ONE kid and that named kid is
                # ALREADY the current tag AND the phrase is only 'the girls'/'boys'
                # in a 3+-kid household -> handled by _collective_phrase_present
                # returning False. Here the phrase IS operative, so expand.
                if cur == full_roster_value:
                    continue  # already the full roster
                it[field] = full_roster_value
                it['_routing_source'] = 'collective_kids'
                changed += 1
        return changed
    except Exception as _e:
        print(f"[attribution] collective-kids expansion skipped (non-fatal): {_e}")
        return 0


# ============ SOURCE-SCOPED ATTRIBUTION COHERENCE (2026-07-10) ================
# Anchor (nehaleelaruch): ONE 'Sunflowers and Poppies Week 3 News Letter' email
# produced 'Send a labeled sunscreen bottle to camp for Lyla' (resolved -> Lyla)
# AND 'Week 3 Nerf Battle' (Unknown) AND 'Week 3 Late Night' (Unknown) — the
# unresolved rows are the SAME camp group's content and belong to Lyla too. When
# exactly ONE registered kid is resolved across a source's rows, and the rest are
# Unknown/Family with NO text naming a DIFFERENT kid and NO all-school/all-family
# language, the unresolved rows ADOPT that kid. Never touches a row with its own
# distinct kid signal; a source that resolves TWO kids is left alone (it
# legitimately splits). Pure/deterministic — caller owns SOURCE_ATTRIBUTION_COHERENCE.

def apply_source_attribution_coherence(parsed_data, known_children,
                                       source_lookup=None):
    """SOURCE-SCOPED ATTRIBUTION COHERENCE (default-OFF; caller owns the
    SOURCE_ATTRIBUTION_COHERENCE flag). See the section comment for the anchor.

    Groups the event/action rows by source_email_id. For each group where EXACTLY
    ONE registered kid is RESOLVED (named in a row's own text, or in the shared
    source subject/body), the group's Unknown/Family/blank rows ADOPT that kid —
    but ONLY when a row:
      * carries NO registered kid name in its own text (never overriding a row's
        own distinct signal), AND
      * names NO OTHER registered kid in the source, AND
      * is NOT all-school / all-family content (is_all_school_title / an explicit
        'all families'/'all campers' phrase) — those legitimately stay Family.
    A source that resolves 2+ distinct registered kids is left entirely alone.

    `source_lookup`: dict/callable gmail_id -> {'subject','body'} (same shape as
    the camp-wide / collective passes). Pure/deterministic — reads NO env.
    Fail-open. Returns the count of rows adopted."""
    try:
        first_names = _registered_first_names(known_children)
        if len(_distinct_kid_displays(first_names)) < 2:
            return 0  # single-kid family: coherence is a no-op (already one kid)
        reg_lowers = {lf for lf, _ in first_names}

        def _src_text(it):
            gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
            rec = None
            if source_lookup and gid:
                rec = (source_lookup(gid) if callable(source_lookup)
                       else source_lookup.get(gid))
            if rec:
                return f"{rec.get('subject') or ''} {rec.get('body') or ''}"
            return (it.get('source_subject_full') or it.get('source_subject') or '')

        def _own_kid_names(it):
            blob = ' '.join(str(it.get(f, '') or '')
                            for f in _NAME_BEARING_FIELDS)
            return _registered_names_in_text(blob, first_names)

        def _tag_kids(it):
            field = ('child' if ('child' in it and 'child_name' not in it)
                     else 'child_name')
            cur = (it.get(field) or '').strip()
            return field, [k.strip() for k in cur.split(',') if k.strip()]

        def _is_generic(labels):
            if not labels:
                return True
            return all(l.lower() in ('family', 'unknown', 'both') for l in labels)

        # 'all campers/families/parents' in a row's own text -> stays Family.
        _all_group_re = re.compile(
            r'\ball\s+(?:campers?|families|parents?|kids?|children|students?)\b',
            re.IGNORECASE)

        # Bucket every row by source email, keeping a handle to the row + its list.
        groups = {}
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
                if not gid:
                    continue
                groups.setdefault(gid, []).append(it)

        adopted = 0
        for gid, rows in groups.items():
            if len(rows) < 2:
                continue
            # Which registered kids are RESOLVED across this source?
            resolved = set()
            src_text = _src_text(rows[0])  # same source -> same text for all
            src_names = {n.lower() for n in
                         _registered_names_in_text(src_text, first_names)}
            for it in rows:
                _, labels = _tag_kids(it)
                for l in labels:
                    lf = l.lower().split()[0] if l else ''
                    if lf in reg_lowers:
                        resolved.add(lf)
                for n in _own_kid_names(it):
                    resolved.add(n.lower())
            # Also fold in a single-kid source-name signal (the whole email is
            # about one kid's camp group) — but only when it's exactly one.
            if len(resolved) == 0 and len(src_names) == 1:
                resolved = set(src_names)
            if len(resolved) != 1:
                continue  # 0 or 2+ resolved kids -> not a coherent single-kid source
            the_kid_low = next(iter(resolved))
            the_kid_disp = next((d for l, d in first_names if l == the_kid_low),
                                the_kid_low)

            for it in rows:
                field, labels = _tag_kids(it)
                if not _is_generic(labels):
                    continue  # has a specific kid already -> leave alone
                # Never adopt onto an all-school / all-family row.
                title_blob = ' '.join(str(it.get(f, '') or '')
                                      for f in _GENERIC_FILL_FIELDS)
                if is_all_school_title(title_blob) or _all_group_re.search(title_blob):
                    continue
                # The row must not name a DIFFERENT registered kid in its own text.
                own = {n.lower() for n in _own_kid_names(it)}
                if own and the_kid_low not in own:
                    continue  # names another kid -> its own distinct signal wins
                it[field] = the_kid_disp
                it['_routing_source'] = 'source_coherence'
                adopted += 1
        return adopted
    except Exception as _e:
        print(f"[attribution] source-coherence skipped (non-fatal): {_e}")
        return 0


# ============ MULTI-DATE LIST ordinal-strip backstop (2026-07-10) =============
# Anchor (karyn.marciniak): silvermusic.org's 'Playing Party Dates: June 28,
# July 19, August 9' minted ONE event 'Summer Lesson Playing Party #1' dated
# Aug 9 — the '#1' is fabricated (the source listed plain dates with no numbers;
# Aug 9 is the THIRD date anyway). Rule 1's no-invention principle, extended from
# dates to ORDINALS: an ordinal in an extracted title that the SOURCE email never
# wrote is a fabrication and gets stripped. Deterministic + source-verified +
# fail-open. Caller owns the MULTI_DATE_LIST_EXTRACTION flag.

# An ordinal marker in an extracted TITLE: "#1", "# 1", "Part 2", "Session 3",
# "Week 4", "No. 2", "Number 5". Captures the numeric so we can check the source
# for that EXACT number before stripping (a source-numbered series keeps its
# number; only a fabricated one is removed).
_TITLE_ORDINAL_RE = re.compile(
    r"\s*(?:"
    r"#\s*(?P<hn>\d+)"
    r"|\b(?P<word>part|session|sess|no\.?|number|num\.?|week|day|class|"
    r"lesson|meeting|round|vol\.?|volume)\s+(?P<wn>\d+)\b"
    r")",
    re.IGNORECASE,
)


def _source_has_ordinal(source_text, marker_word, number):
    """True iff the SOURCE email itself writes this ordinal. Matches the '#N'
    form always; for a worded ordinal ('Session 2') it requires the SAME word (or
    a '#N') carrying the SAME number, so a source that says 'Session 2' keeps a
    'Session 2' title but a source with a bare date list does not authorize any
    ordinal. Number-only appearances (a date '19', a time '2pm') do NOT count as
    an ordinal — the number must be tied to '#' or an ordinal word."""
    low = (source_text or '').lower()
    if not low or not number:
        return False
    n = re.escape(str(number))
    # '#N' anywhere in the source authorizes the ordinal.
    if re.search(r"#\s*" + n + r"\b", low):
        return True
    # A worded ordinal in the source with the same number (any recognized word,
    # not only the extracted one — 'Part 2' in source authorizes a '#2' title).
    words = (r"part|session|sess|no\.?|number|num\.?|week|day|class|lesson|"
             r"meeting|round|vol\.?|volume")
    if re.search(r"\b(?:" + words + r")\s+" + n + r"\b", low):
        return True
    return False


def strip_fabricated_ordinals(parsed_data, source_lookup=None):
    """Strip an ordinal ('#N' / 'Part N' / 'Session N' / ...) from an extracted
    title when that ordinal is ABSENT from the item's source email. See the
    section comment above for the anchor.

    `source_lookup`: dict/callable gmail_id -> {'subject','body'} (same shape the
    camp-wide + grade-level passes use). When a source can't be resolved for an
    item, the ordinal is LEFT ALONE (conservative — we only strip when we can
    PROVE the source didn't write it). Mutates titles in place across the event/
    action lists. Pure/deterministic — reads NO env (caller owns the flag).
    Fail-open: any exception leaves parsed_data untouched. Returns the count of
    titles changed."""
    try:
        changed = 0
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                title_field = ('title' if 'title' in it else
                               'task' if 'task' in it else
                               'change' if 'change' in it else None)
                if not title_field:
                    continue
                title = it.get(title_field) or ''
                m = _TITLE_ORDINAL_RE.search(title)
                if not m:
                    continue
                number = m.group('hn') or m.group('wn')
                marker_word = m.group('word') or '#'
                # Resolve the source text. No source -> leave alone (can't prove).
                gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
                rec = None
                if source_lookup and gid:
                    rec = (source_lookup(gid) if callable(source_lookup)
                           else source_lookup.get(gid))
                if rec:
                    src = f"{rec.get('subject') or ''} {rec.get('body') or ''}"
                else:
                    src = (it.get('source_subject_full')
                           or it.get('source_subject') or '')
                    if not src:
                        continue  # no source at all -> conservative, keep
                if _source_has_ordinal(src, marker_word, number):
                    continue  # source numbers this -> authoritative, keep
                # Fabricated ordinal -> strip it, collapse leftover whitespace.
                new_title = (title[:m.start()] + title[m.end():])
                new_title = re.sub(r'\s{2,}', ' ', new_title).strip()
                new_title = new_title.rstrip(' -–—:#').strip()
                if new_title and new_title != title:
                    it[title_field] = new_title
                    it['_ordinal_stripped'] = True
                    changed += 1
        return changed
    except Exception as _e:
        print(f"[attribution] ordinal-strip skipped (non-fatal): {_e}")
        return 0


# ================= GRADE-LEVEL attribution veto (2026-07-08) ==================
# Anchor case (jpkafenbaum, founder-reported): the roster is Julian (grade -2,
# 3K age), Mason (grade 0, K), Spencer (grade -3, not enrolled). Two NYC "3K
# registration" emails ("Summer registration for 3K seat at East 57th Street",
# "East 57th 3K Acceptance") each addressed only "your child" — NEITHER named a
# kid. The parser invented a name: it tagged the 3K events/actions to Spencer
# (and Mason) at random. The 3K items belong to JULIAN, the ONLY 3K-age kid.
#
# grade_utils gives us a grade-mismatch FILTER but nothing grade-aware in
# ATTRIBUTION. This is the attribution-side counterpart: a conservative,
# source-verified re-attribution. It fires ONLY when ALL of:
#   1. the item's content names a program LEVEL (3K / 4K / UPK / Pre-K /
#      Kindergarten / "Nth grade"), AND
#   2. the currently-attributed kid's registered grade CONTRADICTS that level,
#      AND
#   3. EXACTLY ONE registered kid's grade MATCHES that level, AND
#   4. the attributed kid's name does NOT appear in the SOURCE email
#      (the same invented-personalization check apply_camp_wide_kids uses —
#      if the parser sewed the name in but the source never said it, the tag is
#      a guess we may correct).
# When (4) fails — the attributed kid IS named in the source — faithful
# extraction wins: we DO NOT move it, and log the contradiction for the QA
# report. Two kids matching the level, or no kid matching, also leaves it alone.
#
# This is a MOVE (re-attribution), unlike the camp EXPANSION, but it's bounded
# hard by "exactly one matching kid + attributed kid absent from source", so it
# can only ever route a level-named item to the single unambiguous kid of that
# level. Pure/deterministic — reads NO env (caller owns the flag). Fail-open.

def _grade_level_source_text(it, source_lookup):
    """(subject, body) for this item's source email. Prefers the caller's
    gmail_id lookup (the real body); falls back to the item's stored source
    subject when no body is available. Mirrors apply_camp_wide_kids._source_text
    so both source-name checks read the same signal."""
    gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
    rec = None
    if source_lookup and gid:
        rec = source_lookup(gid) if callable(source_lookup) else source_lookup.get(gid)
    if rec:
        return (str(rec.get('subject') or ''), str(rec.get('body') or ''))
    subj = (it.get('source_subject_full') or it.get('source_subject') or '')
    return (str(subj), '')


# Jordan-only 3K hedge (2026-08-16). Live Julian is stored Pre-K (-1) and
# 3K ranks as -2, so exact-rank matching cannot pick him. We do not know
# if he is 3K or Pre-K; assign 3K items to him on this one account. Not
# a fleet rule. Do not grow this frozenset.
_JP_3K_HEDGE_EMAILS = frozenset({'jpkafenbaum@gmail.com'})


def _julian_3k_hedge_match(user_email, roster, level_rank):
    if level_rank != -2:
        return None
    if (user_email or '').strip().lower() not in _JP_3K_HEDGE_EMAILS:
        return None
    for low, disp, _r in roster or ():
        if low == 'julian':
            return disp
    return None


def apply_grade_level_attribution_veto(parsed_data, known_children,
                                       source_lookup=None, user_email=None):
    """GRADE-LEVEL ATTRIBUTION VETO (default-OFF; caller owns the
    GRADE_LEVEL_ATTRIBUTION_VETO flag).

    Reattributes an item whose content names a program LEVEL to the ONE
    registered kid of that level, when the currently-tagged kid's grade
    contradicts the level AND the tagged kid's name is absent from the source
    email (invented personalization). See the module comment above for the full
    rule + anchor case.

    `user_email`: optional. Jordan's account only may assign 3K items to
    Julian when exact-rank matching finds nobody (his stored grade is Pre-K).
    That is a one-household hedge, not a band fallback.

    `source_lookup`: dict/callable gmail_id -> {'subject','body'} (same shape as
    apply_camp_wide_kids). When absent, the item's stored source_subject is used
    and the body check runs against subject alone.

    Returns (changed, contradictions):
      changed        -> count of items reattributed.
      contradictions -> list of {title, tagged_kid, level_rank, matched_kid,
                        reason} for items we DID NOT move (kid named in source,
                        or ambiguous) — the QA report surface. Never raises.

    Pure/deterministic. Fail-open: any exception leaves parsed_data untouched."""
    contradictions = []
    try:
        from grade_utils import (
            program_level_rank, kid_grade_rank, NOT_ENROLLED)

        # roster: [(first_low, display_first, grade_rank)] — only kids whose
        # grade we can rank participate in the "matches the level" test.
        roster = []
        first_names = _registered_first_names(known_children)  # [(low, display)]
        rank_by_first = {}
        for c in (known_children or []):
            full = str((c.get('name') if isinstance(c, dict) else c) or '').strip()
            if not full:
                continue
            first = full.split()[0]
            low = first.lower()
            raw = None
            if isinstance(c, dict):
                raw = c.get('current_grade')
                if raw in (None, ''):
                    raw = c.get('grade')
            rank = kid_grade_rank(raw)
            if low not in rank_by_first:
                rank_by_first[low] = rank
                roster.append((low, first, rank))
        if len(roster) < 2:
            return 0, contradictions  # single-kid family: nothing to disambiguate

        changed = 0
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                field = ('child' if ('child' in it and 'child_name' not in it)
                         else 'child_name')
                cur = (it.get(field) or '').strip()
                cur_kids = [k.strip() for k in cur.split(',') if k.strip()]
                if len(cur_kids) != 1:
                    continue  # blank / Family / multi-kid -> out of scope
                tagged = cur_kids[0]
                tagged_first_low = tagged.lower().split()[0] if tagged else ''
                if tagged_first_low not in rank_by_first:
                    continue  # tag isn't a registered kid -> hands off

                # (1) The item's own text must name a program LEVEL.
                text_fields = ' '.join(
                    str(it.get(f, '') or '') for f in _NAME_BEARING_FIELDS)
                level_rank = program_level_rank(text_fields)
                if level_rank is None:
                    continue  # no level named -> nothing to veto

                # (2) The tagged kid's grade must CONTRADICT the level. When we
                # can't rank the tagged kid's grade (None), we can't prove a
                # contradiction -> leave it alone (conservative). NOT_ENROLLED
                # ('Not in school yet') is a KNOWN non-level, so it DOES
                # contradict any real program level (the anchor: Spencer, -3,
                # tagged on a 3K item).
                tagged_rank = rank_by_first.get(tagged_first_low)
                if tagged_rank is None:
                    continue
                if tagged_rank != NOT_ENROLLED and tagged_rank == level_rank:
                    continue

                # (3) EXACTLY ONE registered kid must MATCH the level. Only
                # INTEGER ranks can match a level; NOT_ENROLLED / None never do.
                matches = [disp for low, disp, r in roster
                           if isinstance(r, int) and r == level_rank]
                if not matches:
                    hedge = _julian_3k_hedge_match(
                        user_email, roster, level_rank)
                    if hedge:
                        matches = [hedge]
                if len(matches) != 1:
                    # 0 -> no kid of this level (don't invent); 2+ -> ambiguous.
                    contradictions.append({
                        'title': (it.get('title') or it.get('task')
                                  or it.get('change') or ''),
                        'tagged_kid': tagged,
                        'level_rank': level_rank,
                        'matched_kid': None,
                        'reason': ('no_kid_matches_level' if not matches
                                   else 'multiple_kids_match_level'),
                    })
                    continue
                matched_kid = matches[0]
                if matched_kid.lower() == tagged_first_low:
                    continue  # already the right kid (shouldn't hit given (2))

                # (4) INVENTED-PERSONALIZATION CHECK: the tagged kid's name must
                # NOT appear in the SOURCE email. If it does, faithful
                # extraction wins -> DO NOT move; log for QA.
                subject, body = _grade_level_source_text(it, source_lookup)
                tagged_reg = next(
                    ((l, d) for l, d in first_names if l == tagged_first_low),
                    None)
                if tagged_reg:
                    named = _registered_names_in_text(
                        f"{subject} {body}", [tagged_reg])
                    if named:
                        contradictions.append({
                            'title': (it.get('title') or it.get('task')
                                      or it.get('change') or ''),
                            'tagged_kid': tagged,
                            'level_rank': level_rank,
                            'matched_kid': matched_kid,
                            'reason': 'tagged_kid_named_in_source',
                        })
                        continue

                # All gates pass -> reattribute to the single matching kid.
                # First, undo the INVENTED name in the title/task text so the
                # pill and the text agree (a Julian pill over a "Spencer's ..."
                # title is the Charles/Luca visible contradiction). Safe here:
                # we've PROVEN the from-name is absent from the source, so the
                # name in the composed title was fabricated by the parser.
                title_field = ('title' if 'title' in it else
                               'task' if 'task' in it else
                               'change' if 'change' in it else None)
                if title_field:
                    _from_first = tagged.split()[0] if tagged else ''
                    _to_first = matched_kid.split()[0] if matched_kid else ''
                    _rew = swap_invented_name_in_title(
                        it.get(title_field) or '', _from_first, _to_first)
                    if _rew and _rew != it.get(title_field):
                        it[title_field] = _rew

                it[field] = matched_kid
                it['_routing_source'] = 'grade_level_veto'
                changed += 1

        return changed, contradictions
    except Exception as _e:
        # Fail-open: attribution must never raise into the pipeline.
        print(f"[attribution] grade-level veto skipped (non-fatal): {_e}")
        return 0, contradictions


def count_invented_name_attributions(parsed_data, known_children,
                                     source_lookup=None, user_label=''):
    """SHADOW telemetry (log-only, NO render effect, NO flag). Measures the
    FLEET-WIDE size of the invented-personalization class the grade-level veto +
    camp-wide fix only patch narrowly: how often the parser tags an item to a
    registered kid whose first name appears NOWHERE in the item's source email.

    For each item currently attributed to exactly ONE registered kid, if that
    kid's first name is ABSENT from the source subject+body, log:
      [invented-name] user=<label> kid=<Kid> title40=<first 40 chars>
    and count it. This is the universal version of the name-absence check the
    camp-wide fix uses (reuses _registered_names_in_text on the SOURCE text).

    It DOES NOT mutate parsed_data and reads NO env. It is intentionally NOISY on
    purpose during the measurement window — a false 'invented' here (a legit
    provider/school/keyword route where the email genuinely never names the kid)
    is still useful signal for sizing how much of the class is safe vs. unsafe to
    auto-correct. Returns the count. Fail-open: any exception logs nothing and
    returns 0."""
    try:
        first_names = _registered_first_names(known_children)
        if not first_names:
            return 0
        reg_lowers = {lf for lf, _ in first_names}

        def _src_text(it):
            gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
            rec = None
            if source_lookup and gid:
                rec = source_lookup(gid) if callable(source_lookup) else source_lookup.get(gid)
            if rec:
                return (str(rec.get('subject') or ''), str(rec.get('body') or ''))
            subj = (it.get('source_subject_full') or it.get('source_subject') or '')
            return (str(subj), '')

        count = 0
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                cur = (it.get('child') or it.get('child_name') or '').strip()
                cur_kids = [k.strip() for k in cur.split(',') if k.strip()]
                if len(cur_kids) != 1:
                    continue  # blank / Family / multi-kid out of scope
                tagged_first_low = cur_kids[0].lower().split()[0] if cur_kids[0] else ''
                if tagged_first_low not in reg_lowers:
                    continue  # not a registered kid
                tagged_reg = next(
                    ((l, d) for l, d in first_names if l == tagged_first_low), None)
                if not tagged_reg:
                    continue
                subject, body = _src_text(it)
                named = _registered_names_in_text(
                    f"{subject} {body}", [tagged_reg])
                if named:
                    continue  # kid IS named in source -> not invented
                count += 1
                title40 = (it.get('title') or it.get('task')
                           or it.get('change') or '')[:40]
                print(f"[invented-name] user={user_label} "
                      f"kid={tagged_reg[1]} title40={title40!r}")
        return count
    except Exception as _e:
        print(f"[invented-name] shadow counter skipped (non-fatal): {_e}")
        return 0


# ================== AUDIENCE-FIT veto (2026-08-22) ============================
# Anchor cases (Sat 2026-08-22 QA sample, four households, two engines):
#   - a U18 club-soccer game tagged on a 3rd grader (age band vs grade),
#   - a kindergartner's take-home folder tagged on his middle-school brothers
#     (source email personalized to a DIFFERENT registered kid),
#   - a girls-only "register your daughter" hockey clinic tagged on a boy
#     (gender-scoped recruitment with no evidence for the tagged kid).
# All three are one class: a SPECIFIC-kid pill whose kid the source email never
# named, on an item whose own text carries audience evidence AGAINST that kid.
# The grade-level veto (above) covers school program levels; this covers the
# rest of the audience vocabulary (U-ages, "N & Under", birth years, age
# ranges, gendered recruitment) plus the sibling-personalization contradiction.
#
# THE ACTION IS BLANK, NEVER A GUESS (founder: "Kid name only if we are sure —
# otherwise blank"; same landing as the clue-attribution door-blank and the
# check rubric's wrong_kid relabel). The row ALWAYS survives — this pass can
# never hide content, only remove an unevidenced name from its pill. A kid who
# IS named in the source is never touched (faithful extraction wins, same
# gate as the grade-level veto's invented-personalization check).
#
# Pure/deterministic — reads NO env. Callers always run it (correctness
# floor, not a dark flag). Fail-open: any exception leaves parsed_data
# untouched.

# U-ages: "U18", "U-12", "U9". Word-bounded so "U18" in a team name matches
# but "U1855" or a course code "MUS-U182" does not.
_AUD_U_AGE_RE = re.compile(r'\bU-?(\d{1,2})\b')
# "10 & Under", "12 and under".
_AUD_N_UNDER_RE = re.compile(r'\b(\d{1,2})\s*(?:&|and)\s*under\b', re.IGNORECASE)
# Explicit age ranges: "Ages 6-10", "ages 15 to 18", "6-10 yrs" / "6-10 years".
_AUD_AGES_RANGE_RE = re.compile(
    r'\bages?\s*:?\s*(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\b'
    r'|\b(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*(?:yrs?|years?)\b',
    re.IGNORECASE)
# FOUR-DIGIT birth-year pairs / singles in a team-code frame: "2008/2009 Boys",
# "born 2016". Two-digit codes like "17/18B" are deliberately NOT parsed —
# "17/18" is ambiguous between birth years 2017/18 (a 8-9yo team) and ages
# 17/18 (a U18 team), and a wrong read here would CREATE the wrong-kid class
# this pass exists to remove.
_AUD_BIRTHYEAR_RE = re.compile(
    r'\b(20[0-3]\d)\s*/\s*(20[0-3]\d)\b|\bborn\s+(20[0-3]\d)\b')

# Gender-scoped RECRUITMENT: a second-person gendered ask, or a gender word
# next to a recruitment cue. Deliberately NOT a bare \bgirls?\b match — an
# enrolled Girl Scouts / girls-team newsletter for a correctly-bound kid must
# not lose its pill. Recruitment is the tell: "register", "sign up", "try",
# "tryout", "clinic", "learn to play", "free".
_AUD_GENDER_ASK_RE = re.compile(
    r'\byour\s+(?:daughter|son)s?\b', re.IGNORECASE)
_AUD_GENDER_WORD_RE = re.compile(
    r'\b(?:girls?|boys?|all-girls|all-boys|girls?-only|boys?-only)\b',
    re.IGNORECASE)
_AUD_RECRUIT_CUE_RE = re.compile(
    r'\b(?:register|registration|sign\s*-?\s*up|signup|try\s*-?\s*outs?|'
    r'tryouts?|clinic|learn\s+to\s+play|try\s+.{0,24}\bfor\s+free)\b',
    re.IGNORECASE)


def _audience_age_band(text):
    """(lo, hi) approximate PLAYER-AGE band the text states, or None.

    Conservative by design: only unambiguous vocabulary parses. U<N> reads as
    roughly the two years under the cap (N-2..N) — that is how club sports
    actually roster a U-team; reading it as 0..N would make U18 'fit' a
    kindergartner and the veto could never fire on the anchor case."""
    t = text or ''
    m = _AUD_U_AGE_RE.search(t)
    if m:
        n = int(m.group(1))
        if 4 <= n <= 19:
            return (max(n - 2, 3), n)
    m = _AUD_N_UNDER_RE.search(t)
    if m:
        n = int(m.group(1))
        if 4 <= n <= 19:
            return (3, n)
    m = _AUD_AGES_RANGE_RE.search(t)
    if m:
        lo, hi = (m.group(1), m.group(2)) if m.group(1) else (m.group(3),
                                                              m.group(4))
        lo, hi = int(lo), int(hi)
        if lo > hi:
            lo, hi = hi, lo
        if 0 <= lo <= 19 and 0 <= hi <= 19:
            return (lo, hi)
    m = _AUD_BIRTHYEAR_RE.search(t)
    if m:
        years = [int(y) for y in m.groups() if y]
        try:
            from datetime import datetime as _dt
            now_year = _dt.now().year
        except Exception:
            return None
        ages = [now_year - y for y in years]
        lo, hi = min(ages) - 1, max(ages)
        if 0 <= lo <= 19 and 0 <= hi <= 19:
            return (lo, hi)
    return None


def _kid_age_window(rank):
    """Approximate US age window for a grade rank (kid_grade_rank scale).
    Generous on purpose: K (0) -> 4..7, grade 3 -> 7..10, grade 12 -> 16..19.
    The veto fires only when the stated band and this window are DISJOINT
    with daylight between them, so an off-by-one grade can never blank."""
    if not isinstance(rank, int):
        return None
    return (rank + 4, rank + 7)


def _band_contradicts_rank(band, rank):
    """True when the stated audience band and the kid's grade-age window are
    disjoint by MORE than one year on either side. A one-year gap is treated
    as compatible (redshirted kids, season-age cutoffs, rising grades)."""
    win = _kid_age_window(rank)
    if band is None or win is None:
        return False
    return (band[0] > win[1] + 1) or (band[1] < win[0] - 1)


def _gendered_recruitment(text):
    """True when the item's own text is a gender-scoped recruitment ask."""
    t = text or ''
    if _AUD_GENDER_ASK_RE.search(t):
        return True
    return bool(_AUD_GENDER_WORD_RE.search(t)
                and _AUD_RECRUIT_CUE_RE.search(t))


# ---- AUDIENCE_FIT_V2 (2026-08-23) -------------------------------------------
# Five real wrong-kid rows from sent letters, each slipping a hole in the v1
# vocabulary (all five reproduced against v1 before this shipped):
#   - "Baby Buds (ages 3-12 months)" tagged a 4th and 7th grader: v1 read the
#     MONTHS range as YEARS 3-12, which fit both kids — an actively wrong
#     parse, not just a miss.
#   - "River Cats Age 6" tagged Caroline (K) AND Corbett (4th): a single age
#     never parsed, and the veto only acted when EVERY tagged kid
#     contradicted — no way to strip just the wrong sibling.
#   - SAT prep / an internship tagged a pre-K kid: high-school vocabulary was
#     not an age signal at all.
#   - "Geffen Academy: ..." tagged the sibling who attends a DIFFERENT
#     school: the row's own school name was never compared to the roster.
# Default OFF = byte-identical (v1 parser, v1 all-or-nothing action). Read at
# call time. SUNSET: retire once ON two clean weeks with no wrong blank or
# wrong sibling-strip reported, then v2 becomes the only parser and the flag
# and the v1 band-parse branch delete together.

def audience_fit_v2_enabled():
    """AUDIENCE_FIT_V2 (unset = ON). Widens the wrong-kid code floor:
    months bands, single ages, high-school markers, sibling strip, school
    name vs roster. Action is BLANK or SUBSET, never a hide. Set 0 to
    restore v1-only. SUNSET: delete the flag once v2 has been the only
    parser for two clean weeks."""
    import os
    raw = (os.environ.get('AUDIENCE_FIT_V2') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


# Months bands: "ages 3-12 months", "6-18 mos". Must be checked BEFORE the
# years-range parser — v1's _AUD_AGES_RANGE_RE matches the same digits and
# reads them as years.
_AUD_MONTHS_RANGE_RE = re.compile(
    r'\bages?\s*:?\s*(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*(?:months?|mos?)\b'
    r'|\b(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*(?:months?|mos?)\b',
    re.IGNORECASE)
# Single stated age: "Age 6", "Age-6", "6 year olds", "6-year-old". The
# lookahead keeps "age 6-10" for the range parser; bare digits without the
# age frame ("Gate 6", "June 6") never parse.
_AUD_SINGLE_AGE_RE = re.compile(
    r'\bage[\s\-:]+(\d{1,2})\b(?!\s*(?:-|–|—|to)\s*\d)'
    r'|\b(\d{1,2})[\s\-]?year[\s\-]?olds?\b',
    re.IGNORECASE)
# High-school program markers -> ages 14-19. SAT/PSAT are case-sensitive
# ("Sat, June 7" is a weekday) AND require test-ish context in the same text
# so an all-caps "SEE YOU SAT MORNING" subject cannot fire. The word list is
# deliberately tiny — only vocabulary that is unambiguously high-school.
_AUD_HS_TEST_RE = re.compile(r'\b(?:SAT|PSAT)\b')
_AUD_HS_TEST_CONTEXT_RE = re.compile(
    r'\b(?:prep|test|exam|score|tutor|registration|bootcamp|boot camp)\b',
    re.IGNORECASE)
_AUD_HS_WORD_RE = re.compile(
    r"\binternships?\b"
    r"|\bcollege\s+(?:essay|application|applications|counseling|counselling"
    r"|prep|visit|tour)s?\b"
    r"|\bdriver'?s\s+ed(?:ucation)?\b",
    re.IGNORECASE)


def _audience_age_band_v2(text):
    """v2 band parser: months bands, single ages, and high-school markers on
    top of everything v1 parses. Only called when AUDIENCE_FIT_V2 is on."""
    t = text or ''
    m = _AUD_MONTHS_RANGE_RE.search(t)
    if m:
        vals = [int(g) for g in m.groups() if g]
        if vals:
            hi_months = max(vals)
            if 1 <= hi_months <= 42:
                return (0, max(1, (hi_months + 11) // 12))
    band = _audience_age_band(t)
    if band is not None:
        return band
    m = _AUD_SINGLE_AGE_RE.search(t)
    if m:
        n = int(next(g for g in m.groups() if g))
        if 1 <= n <= 19:
            return (n, n)
    if _AUD_HS_WORD_RE.search(t) or (
            _AUD_HS_TEST_RE.search(t) and _AUD_HS_TEST_CONTEXT_RE.search(t)):
        return (14, 19)
    return None


_AUD_SCHOOL_SUFFIXES = ('academy', 'school', 'charter', 'prep',
                        'preparatory', 'elementary', 'middle', 'high',
                        'montessori', 'collegiate')
_AUD_SCHOOL_SUFFIX_RE = re.compile(
    r'\b(?:' + '|'.join(_AUD_SCHOOL_SUFFIXES) + r')\b')


def _school_named_with_suffix(school, text):
    """True when the roster school is named in the row's own text WITH a
    school word attached, so a surname collision ("Coach Curtis") cannot
    read as the school ("Curtis School")."""
    try:
        import grade_utils as gu
    except Exception:
        return False
    norm = gu._normalize_school_text(school)
    if len(norm) < 6 or not gu._school_named_in_text(school, text):
        return False
    if _AUD_SCHOOL_SUFFIX_RE.search(norm):
        return True  # the registered name itself carries the school word
    norm_text = gu._normalize_school_text(text)
    for suf in _AUD_SCHOOL_SUFFIXES:
        if f'{norm} {suf}' in norm_text or f'{suf} {norm}' in norm_text:
            return True
    return False


def _school_conflict_reason(item_text, low_kids, known_children):
    """'school_conflict:<name>' when the row's own text names a roster
    school that belongs only to UNTAGGED kid(s) while every tagged kid has a
    different school on file that the text does not name. Anchor: a
    "Geffen Academy:" to-do tagged the sibling who attends New West Charter.
    Abstains (returns None) when any tagged kid has no school on file, or
    when the text also names a tagged kid's own school (a two-school email
    is not a contradiction). The action on this reason is BLANK, never a
    retag — the text disagrees with the pill, and we do not guess which
    side is right."""
    try:
        import grade_utils as gu
    except Exception:
        return None
    school_by_first = {}
    for c in (known_children or []):
        if not isinstance(c, dict):
            continue
        name = str(c.get('name') or '').strip()
        school = str(c.get('school') or '').strip()
        if name and name.split()[0].lower() not in school_by_first:
            school_by_first[name.split()[0].lower()] = school
    tagged_schools = [school_by_first.get(lk) for lk in low_kids]
    if any(not s for s in tagged_schools):
        return None  # a tagged kid with no school on file -> abstain
    # The text naming a tagged kid's own school ends the question.
    for s in tagged_schools:
        if gu._school_named_in_text(s, item_text):
            return None
    named = sorted({
        s for first, s in school_by_first.items()
        if s and first not in low_kids
        and _school_named_with_suffix(s, item_text)})
    if not named:
        return None
    return 'school_conflict:' + named[0][:24]


def strip_invented_name_to_neutral(title, from_first):
    """Neutral-strip an INVENTED kid name from a composed title when the pill
    is being BLANKED (no to-kid exists to swap in): "Joshua's Thunder United
    U18 Game" -> "Thunder United U18 Game"; "Joshua -- U18 Game" -> "U18
    Game". Same honorific guard as swap_invented_name_in_title (St. John is a
    place). Caller guarantees the name was proven absent from the source.
    Returns the original on any error or no occurrence."""
    try:
        if not title or not from_first:
            return title
        ff = re.escape(from_first.lower())
        out = title
        # Leading "Kid -- " / "Kid: " / "Kid, " render-noise prefix.
        out = re.sub(r'^\s*' + ff + r'\s*(?:--|—|–|:|,)\s+', '', out,
                     flags=re.IGNORECASE)
        # Possessive "Kid's X" -> "X" (drop a following "the" duplication).
        def _poss(m):
            if _honorific_framed(m.string, m.start()):
                return m.group(0)
            return ''
        out = re.sub(r'\b' + ff + r"(?:'s|’s)\s+", _poss, out,
                     flags=re.IGNORECASE)
        # Bare "Kid, " / ", Kid" list mentions.
        def _bare(m):
            if _honorific_framed(m.string, m.start()):
                return m.group(0)
            return ''
        out = re.sub(r'\b' + ff + r'\s*,\s*|,\s*\b' + ff + r'\b', _bare, out,
                     flags=re.IGNORECASE)
        out = re.sub(r'\s{2,}', ' ', out).strip(' ,;-')
        # Never return an empty or fragmentary title.
        if len(out) >= 4:
            return out
        return title
    except Exception:
        return title


def apply_audience_fit_veto(parsed_data, known_children, source_lookup=None,
                            user_label=''):
    """AUDIENCE-FIT veto. Always-on correctness floor (callers do not
    hide it behind a flag). See the section comment above for the class.

    For each item tagged to REGISTERED kid(s) (single or comma-joined), where
    NONE of the tagged kids' first names appear in the item's source email
    (subject+body — the invented-personalization gate every veto here uses),
    BLANK the pill when any of:

      (1) AGE BAND: the item's own text or the source SUBJECT states an age
          band (U18, "10 & Under", "Ages 6-10", 4-digit birth years) that
          contradicts EVERY tagged kid's grade-age window by more than a
          year. Two-digit team codes ("17/18B") are deliberately unparsed —
          ambiguous between birth years and ages.
      (2) GENDERED RECRUITMENT: the item's own text is a gender-scoped ask
          ("register your daughter", girls-only clinic sign-up). The roster
          has no gender field, so a pill on gendered recruitment is only ever
          evidence-backed when the source names the kid — which gate (0)
          already checked.
      (3) SIBLING PERSONALIZATION: the source email names EXACTLY ONE
          registered kid and it is not a tagged kid — the email was
          personalized to a different child, so the tag was a guess.

    Rows a human wrote (kid_write_source='user'), conserved/store-floor rows
    (`_conserved` / `_from_store`), and generic tags (Family/Unknown/blank)
    are never touched. On a blank, an invented name embedded in the title is
    neutral-stripped so the text agrees with the missing pill.

    AUDIENCE_FIT_V2 (unset = ON, call-time) widens the vocabulary and adds
    two actions: months bands / single ages / high-school markers parse into
    the age band; a multi-kid pill where the band excludes only SOME siblings
    is subset-stripped (fitters keep the pill); and a row whose own text
    names a different roster kid's school (reason 4) blanks. OFF is
    byte-identical to the pre-v2 behavior.

    Returns (blanked, details) where details is a list of
    {title, tagged, reason} for logging/QA. Deterministic; the only env read
    is the AUDIENCE_FIT_V2 flag. Fail-open: any exception leaves parsed_data
    untouched."""
    details = []
    try:
        first_names = _registered_first_names(known_children)
        if not first_names:
            return 0, details
        reg_lowers = {lf for lf, _ in first_names
                      if not isinstance(lf, _NickAlias)}

        # rank per registered first name (for the age-band contradiction).
        rank_by_first = {}
        try:
            from grade_utils import kid_grade_rank
            for c in (known_children or []):
                full = str((c.get('name') if isinstance(c, dict) else c)
                           or '').strip()
                if not full:
                    continue
                low = full.split()[0].lower()
                raw = None
                if isinstance(c, dict):
                    raw = c.get('current_grade')
                    if raw in (None, ''):
                        raw = c.get('grade')
                if low not in rank_by_first:
                    rank_by_first[low] = kid_grade_rank(raw)
        except Exception:
            rank_by_first = {}

        def _src_text(it):
            gid = (it.get('gmail_id') or it.get('source_email_id')
                   or '').strip()
            rec = None
            if source_lookup and gid:
                rec = (source_lookup(gid) if callable(source_lookup)
                       else source_lookup.get(gid))
            if rec:
                return (str(rec.get('subject') or ''),
                        str(rec.get('body') or ''))
            subj = (it.get('source_subject_full')
                    or it.get('source_subject') or '')
            return (str(subj), '')

        blanked = 0
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up'):
            items = (parsed_data.get(key)
                     if isinstance(parsed_data, dict) else None)
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                # A human's own label and saved store rows are off-limits.
                if (it.get('kid_write_source') == 'user'
                        or it.get('_conserved') or it.get('_from_store')):
                    continue
                field = ('child' if ('child' in it
                                     and 'child_name' not in it)
                         else 'child_name')
                cur = (it.get(field) or '').strip()
                cur_kids = [k.strip() for k in cur.split(',') if k.strip()]
                if not cur_kids:
                    continue
                low_kids = [k.lower().split()[0] for k in cur_kids]
                if any(lk in ('family', 'unknown', 'both', 'all',
                              'everyone', 'household') for lk in low_kids):
                    continue  # generic tags are out of scope
                if not all(lk in reg_lowers for lk in low_kids):
                    continue  # unregistered tag -> other passes own it

                # GATE 0 — invented personalization: every tagged kid must be
                # ABSENT from the source. A named kid is faithful extraction.
                subject, body = _src_text(it)
                src_blob = f"{subject} {body}"
                tagged_regs = [(l, d) for l, d in first_names
                               if not isinstance(l, _NickAlias)
                               and l in low_kids]
                if _registered_names_in_text(src_blob, tagged_regs):
                    continue

                item_text = ' '.join(
                    str(it.get(f, '') or '') for f in _NAME_BEARING_FIELDS)

                _v2 = audience_fit_v2_enabled()
                reason = None
                # (1) age band vs every tagged kid's grade-age window.
                _band_fn = _audience_age_band_v2 if _v2 else _audience_age_band
                band = _band_fn(f"{item_text} {subject}")
                if band is not None:
                    ranks = [rank_by_first.get(lk) for lk in low_kids]
                    if ranks and all(isinstance(r, int) for r in ranks):
                        contra = [_band_contradicts_rank(band, r)
                                  for r in ranks]
                        if all(contra):
                            reason = f'age_band_{band[0]}_{band[1]}'
                        elif _v2 and any(contra) and len(cur_kids) > 1:
                            # SIBLING SUBSET-STRIP (v2): the band excludes
                            # SOME tagged kids and fits others — keep the
                            # fitters, drop the contradicted siblings
                            # ("River Cats Age 6" keeps the kindergartner,
                            # loses the 4th grader). Never empties the pill.
                            keep = [k for k, c in zip(cur_kids, contra)
                                    if not c]
                            drop = [k for k, c in zip(cur_kids, contra) if c]
                            it[field] = ', '.join(keep) if len(keep) > 1 \
                                else keep[0]
                            if field == 'child_name' and 'child' in it:
                                it['child'] = it[field]
                            _tf = ('title' if 'title' in it else
                                   'task' if 'task' in it else
                                   'change' if 'change' in it else
                                   'item' if 'item' in it else None)
                            if _tf:
                                _nt = it.get(_tf) or ''
                                for k in drop:
                                    _nt = strip_invented_name_to_neutral(
                                        _nt, k.split()[0])
                                if _nt and _nt != it.get(_tf):
                                    it[_tf] = _nt
                            it['_routing_source'] = 'audience_fit_strip'
                            _reason_s = (f'age_band_subset_'
                                         f'{band[0]}_{band[1]}')
                            it['_audience_fit_reason'] = _reason_s
                            blanked += 1
                            _t40 = (it.get('title') or it.get('task')
                                    or it.get('change') or it.get('item')
                                    or '')[:40]
                            details.append({'title': _t40, 'tagged': cur,
                                            'reason': _reason_s})
                            print(f"[audience-fit] user={user_label} STRIP "
                                  f"tagged={cur!r} kept={keep!r} "
                                  f"reason={_reason_s} title40={_t40!r}")
                            continue
                # (2) gender-scoped recruitment. The high-precision
                # second-person ask ("your daughter" / "your son") is
                # allowed to fire from the source email; the noisier
                # gender-word + recruit-cue pair stays on the row's own
                # text so a footer CTA cannot blank an unrelated row.
                if reason is None and (
                        _AUD_GENDER_ASK_RE.search(src_blob)
                        or _gendered_recruitment(item_text)):
                    reason = 'gendered_recruitment'
                # (3) the source is personalized to exactly one OTHER kid.
                if reason is None:
                    named = _registered_names_in_text(src_blob, [
                        (l, d) for l, d in first_names
                        if not isinstance(l, _NickAlias)])
                    if len(named) == 1 and \
                            named[0].lower() not in low_kids:
                        reason = f'sibling_personalization:{named[0]}'
                # (4) v2: the row's own text names a DIFFERENT roster kid's
                # school while every tagged kid's school is absent.
                if reason is None and _v2:
                    reason = _school_conflict_reason(
                        item_text, low_kids, known_children)
                if reason is None:
                    continue

                # BLANK the pill; neutral-strip invented names in the title.
                title_field = ('title' if 'title' in it else
                               'task' if 'task' in it else
                               'change' if 'change' in it else
                               'item' if 'item' in it else None)
                if title_field:
                    new_title = it.get(title_field) or ''
                    for k in cur_kids:
                        new_title = strip_invented_name_to_neutral(
                            new_title, k.split()[0])
                    if new_title and new_title != it.get(title_field):
                        it[title_field] = new_title
                it[field] = ''
                if field == 'child_name' and 'child' in it:
                    it['child'] = ''
                it['_routing_source'] = 'audience_fit_blank'
                it['_audience_fit_reason'] = reason
                blanked += 1
                title40 = (it.get('title') or it.get('task')
                           or it.get('change') or it.get('item') or '')[:40]
                details.append({'title': title40, 'tagged': cur,
                                'reason': reason})
                print(f"[audience-fit] user={user_label} BLANK "
                      f"tagged={cur!r} reason={reason} title40={title40!r}")
        return blanked, details
    except Exception as _e:
        print(f"[audience-fit] veto skipped (non-fatal): {_e}")
        return 0, details


# ============= PILL_EVIDENCE_BAR — attribution evidence stamping ==============
# Founder policy (2026-07-08): "A pill is a claim requiring evidence. A mom
# knows which kids go to Riverdale school. We don't need to guess if not totally
# sure." So after all attribution passes settle, classify WHY each item is
# attributed to its kid(s), from strongest to weakest evidence. The render bar
# (digest_sender._v2_resolve_pill, PILL_EVIDENCE_BAR) demotes 'inferred' items to
# pill-less; every other class keeps its pill.
#
# This runs as a SEPARATE read-only pass — it never moves an attribution, only
# labels the one that already settled. It reuses the SAME matchers the
# attribution passes used (_registered_names_in_text on the source for
# named_in_source; _match_camp / _match_school for enrolled_program), so the
# label can never disagree with a route those matchers would have made. Multi-kid
# comma values minted by the camp-wide fanout are recognized via _match_camp's
# multi-kid return, so 'Jack,Lucie' shared-camp pills stamp 'enrolled_program'
# and survive the bar.
#
# Pure/deterministic — reads NO env. user_bindings + source_lookup are passed in
# by the caller (parser owns the DB + gmail-body fetch). Fail-open: any exception
# leaves the item unstamped (NULL evidence -> the bar grandfathers it).

EVIDENCE_NAMED_IN_SOURCE = 'named_in_source'
EVIDENCE_SINGLE_KID = 'single_kid_household'
EVIDENCE_ENROLLED_PROGRAM = 'enrolled_program'
# RELATIONSHIP LEDGER (2026-08-03): the tagged kid is bound to this email's
# org in family_ledger (one historical receipt/waiver naming the kid). Sits
# with named_in_source/enrolled_program ABOVE 'inferred' — a ledger label is
# grounded in a real historical email, not a sender prior, so the planned
# "strip low-evidence inferred" cleanup can proceed without stripping these.
# Only stamped when the caller passes ledger entries (flag lives at the
# caller); absent entries = byte-identical classification.
EVIDENCE_LEDGER_BINDING = 'ledger_binding'
EVIDENCE_USER_BINDING = 'user_binding'
EVIDENCE_INFERRED = 'inferred'


def _evidence_source_text(it, source_lookup):
    """(subject, body) for an item: prefer the gmail-body lookup, fall back to
    the item's stored source subject. Mirrors count_invented_name_attributions'
    _src_text so the name check reads the SAME text."""
    gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
    rec = None
    if source_lookup and gid:
        rec = source_lookup(gid) if callable(source_lookup) else source_lookup.get(gid)
    if rec:
        return (str(rec.get('subject') or ''), str(rec.get('body') or ''))
    subj = (it.get('source_subject_full') or it.get('source_subject') or '')
    return (str(subj), '')


def classify_attribution_evidence(it, first_names, children, source_lookup,
                                  user_bindings, single_kid,
                                  ledger_entries=None):
    """The evidence class for ONE settled item. Returns one of the EVIDENCE_*
    constants, or None when the item names no kid at all (Family/Unknown/blank —
    the bar already handles those via the Unknown path, so there's nothing to
    stamp). Pure; reads NO env."""
    cur = (it.get('child') or it.get('child_name') or '').strip()
    cur_kids = [k.strip() for k in cur.split(',') if k.strip()]
    low = cur.lower()
    if not cur_kids or low in ('family', 'unknown', 'both', 'none'):
        return None  # no kid pill to justify

    # 1. NAMED IN SOURCE — the strongest signal. If EVERY tagged kid's first
    #    name literally appears in the source subject/body, the attribution is
    #    grounded in the email itself. (For a multi-kid value, require all named
    #    so a half-grounded pair doesn't over-claim.)
    subject, body = _evidence_source_text(it, source_lookup)
    src_blob = f"{subject} {body}"
    # Per tagged kid, gather EVERY match entry for that kid — with
    # NICKNAME_RESOLVER on, a kid can carry alias entries too ("Edward's" in
    # the source grounds a row tagged Eddie). Byte-identical with the flag
    # off (one entry per kid, keyed the same way as before).
    tagged_entry_sets = []
    for k in cur_kids:
        f = k.split()[0].lower() if k else ''
        ents = [(l, d) for l, d in first_names
                if d.split()[0].lower() == f]
        if ents:
            tagged_entry_sets.append(ents)
    if tagged_entry_sets and len(tagged_entry_sets) == len(cur_kids):
        if all(_registered_names_in_text(src_blob, ents)
               for ents in tagged_entry_sets):
            return EVIDENCE_NAMED_IN_SOURCE

    # 2. SINGLE-KID HOUSEHOLD — with one registered kid the pill is trivially
    #    correct (there is no other kid it could belong to).
    if single_kid:
        return EVIDENCE_SINGLE_KID

    # 3. ENROLLED PROGRAM — the source distinctively names a camp/school on the
    #    tagged kid's profile. Reuses the camp + school matchers, so the label
    #    agrees with the routes those matchers make (incl. the multi-kid
    #    shared-camp fanout: _match_camp returns the comma-joined attending set).
    sender = it.get('source_sender') or ''
    camp_kids = match_camp_kids(children, sender=sender, subject=subject, body=body)
    school_val = match_school_kid(children, sender=sender, subject=subject, body=body)
    school_kids = [k.strip() for k in (school_val or '').split(',') if k.strip()]
    program_kids = {k.lower() for k in camp_kids} | {k.lower() for k in school_kids}
    if program_kids and all(
            (k.split()[0].lower() in program_kids or k.lower() in program_kids)
            for k in cur_kids):
        return EVIDENCE_ENROLLED_PROGRAM

    # 3.5. LEDGER BINDING — the email's org is in the household's Relationship
    #    Ledger and every tagged kid is bound to it there (a real historical
    #    receipt/waiver named the kid). Only runs when the caller passed
    #    ledger entries (the LEDGER_KID_ATTRIBUTION flag lives at the caller),
    #    so legacy calls are byte-identical. Sits between enrolled_program and
    #    user_binding per the build spec.
    if ledger_entries:
        try:
            import family_ledger as _fl
            _title = (it.get('title') or it.get('task')
                      or it.get('change') or it.get('item') or '')
            _matched = _fl.ledger_orgs_for_email(
                ledger_entries, sender, subject, _title)
            _bound = set()
            for _m in _matched:
                for _k in _fl.kids_bound_to_org(ledger_entries,
                                                _m.get('org_key')):
                    _bound.add(_k.split()[0].lower())
                    _bound.add(_k.lower())
            if _bound and all(
                    (k.split()[0].lower() in _bound or k.lower() in _bound)
                    for k in cur_kids):
                return EVIDENCE_LEDGER_BINDING
        except Exception:
            pass  # fail-open to the remaining classes

    # 4. USER BINDING — the parent has explicitly corrected this sender's domain
    #    to (one of) the tagged kid(s). Authoritative even without an in-email
    #    name. Auto-inferred bindings are excluded upstream (correction-only map).
    if user_bindings:
        dom = _domain_of(sender)
        bound = set()
        if dom:
            for bkey, kids in user_bindings.items():
                bk = (bkey or '').strip().lower()
                if bk and (dom == bk or dom.endswith('.' + bk) or bk.endswith('.' + dom)):
                    bound |= {str(x).strip().lower() for x in kids}
        if bound and all(
                (k.split()[0].lower() in bound or k.lower() in bound)
                for k in cur_kids):
            return EVIDENCE_USER_BINDING

    # 5. INFERRED — a guess (sender/keyword/grade prior, or a name the email
    #    never states). The render bar demotes this to pill-less.
    return EVIDENCE_INFERRED


def stamp_attribution_evidence(parsed_data, known_children, source_lookup=None,
                               user_bindings=None, ledger_entries=None):
    """Stamp '_attribution_evidence' on every attributed item (events,
    action_items, items_to_bring, schedule_changes, coming_up) AFTER attribution
    settles. Fills the pending_events/action_items.attribution_evidence column on
    persist and is read by the render bar.

    Cheap: reuses the settled matchers; no Claude, no extra Gmail calls (the
    caller passes the gmail-body lookup it already built). Fail-open: any
    exception leaves items unstamped (NULL -> grandfathered by the bar). Returns
    a {class: count} tally for telemetry. Reads NO env — the flag lives at the
    render site, so stamping happens regardless (inert data when the flag is
    OFF)."""
    tally = {}
    try:
        first_names = _registered_first_names(known_children)
        if not first_names:
            return tally
        # KID count, not entry count: nickname alias entries (NICKNAME_RESOLVER)
        # must not cost a one-kid family its single_kid_household evidence.
        single_kid = len(_distinct_kid_displays(first_names)) == 1
        children = known_children or []
        for key in ('events', 'action_items', 'items_to_bring',
                    'schedule_changes', 'coming_up',
                    '_hidden_events', '_hidden_actions', '_hidden_brings'):
            items = parsed_data.get(key) if isinstance(parsed_data, dict) else None
            if not items:
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                try:
                    ev = classify_attribution_evidence(
                        it, first_names, children, source_lookup,
                        user_bindings, single_kid,
                        ledger_entries=ledger_entries)
                except Exception:
                    ev = None
                if ev:
                    it['_attribution_evidence'] = ev
                    tally[ev] = tally.get(ev, 0) + 1
        return tally
    except Exception as _e:
        print(f"[evidence-bar] stamping skipped (non-fatal): {_e}")
        return tally


# ===================== school -> kid attribution =======================
# Anchor (founder spot-check 2026-06-07): an item about "Fieldston Middle" was
# tagged to ALL kids when it belongs to Eddie (the middle-schooler). Mirrors the
# camp router: route a school-named item to the kid whose school it distinctively
# names — but ONLY when unambiguous. Siblings at one school in different
# divisions (Fieldston Lower vs Middle) disambiguate on the division token; if it
# can't be resolved, leave it Family. Generic words ("School", "Academy") are
# dropped so they can't carry a false match; division words are kept.

# The ONE generic-token stoplist (no parallel lists). Shared by school AND
# camp/org name matching: dropping these leaves the DISTINCTIVE name token, so
# "Camp Ramapo" and "Ramapo Country Day Camp" both reduce to {ramapo} (match)
# while "Camp Ramapo" vs "Camp Ramaquois" reduce to {ramapo} vs {ramaquois}
# (separate). 'camp'/'camps'/'summer' added 2026-06-21 so the camp generic word
# can't be the thing two different camps falsely share.
_ORG_GENERIC_TOKENS = frozenset({
    'school', 'schools', 'the', 'of', 'and', 'for', 'a', 'an', 'day',
    'academy', 'prep', 'preparatory', 'country', 'college', 'institute',
    'center', 'centre', 'campus', 'camp', 'camps', 'summer',
})
# Back-compat alias (was school-only before camp/org matching reused it).
_SCHOOL_GENERIC_TOKENS = _ORG_GENERIC_TOKENS


def distinctive_tokens(name):
    """Distinctive tokens of an org/school/camp name: drop generic words, keep
    the proper name + division words (lower/middle/upper). Digits kept (e.g.
    PS 6 -> '6'). The single notion of 'distinctive token', reused by school
    matching and the radar org-match (anti-treadmill: one stoplist)."""
    out = []
    for t in re.findall(r'[a-z0-9]+', (name or '').lower()):
        if t in _ORG_GENERIC_TOKENS:
            continue
        if len(t) >= 3 or t.isdigit():
            out.append(t)
    return out


# Back-compat: school matching called this private name.
_school_tokens = distinctive_tokens


def _school_match_name_aware_enabled():
    """Gate for the name-aware school matcher (SCHOOL_MATCH_NAME_AWARE,
    default OFF). Read at call time; OFF is byte-identical."""
    return os.environ.get('SCHOOL_MATCH_NAME_AWARE', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


# Closed grammatical/calendar classes for the person-frame detector — NOT a
# person-name dictionary (the detector's shape is "capitalized token in a
# possessive or lowercase-'for' frame"; these are the non-person capitalized
# words that legitimately take those frames in school mail).
_PERSON_FRAME_SKIP = frozenset({
    # calendar
    'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday',
    'sunday', 'january', 'february', 'march', 'april', 'may', 'june', 'july',
    'august', 'september', 'october', 'november', 'december',
    # honorifics (an honorific-marked possessive is STAFF — "Ms. Johnson's
    # class" — which scopes to the class/school, not to one roster kid)
    'ms', 'mrs', 'mr', 'miss', 'dr', 'st', 'saint', 'mt', 'coach', 'nurse',
    'principal',
    # generic-people words
    'family', 'families', 'parent', 'parents', 'student', 'students',
    'teacher', 'teachers', 'kid', 'kids', 'child', 'children', 'everyone',
})

# "X's" / "X'" (s-ending) possessive, capitalized token only.
_PERSON_POSSESSIVE_RE = re.compile(r"\b([A-Z][a-z]+)(?:(?:'|’)s|(?<=s)(?:'|’))(?!\w)")
# lowercase "for <Name>" — case-sensitive on purpose: a Title-Case subject
# ("Register For Fall Programs") capitalizes "For" and must not fire.
_PERSON_FOR_RE = re.compile(r"\bfor\s+([A-Z][a-z]+)\b")
# Honorific immediately before the possessive token ("Ms. Johnson's").
_HONORIFIC_TAIL_RE = re.compile(
    r"\b(?:Ms|Mrs|Mr|Miss|Dr|St|Saint|Mt|Coach|Nurse|Principal)\.?\s*$")
# Holiday possessive construction ("Valentine's Day", "New Year's Eve").
_HOLIDAY_HEAD_RE = re.compile(r"^\s+(?:Day|Eve)\b")


def _person_frame_tokens(text):
    """Capitalized tokens that appear in a PERSON-NAMING frame — possessive
    ("Edward's") or lowercase "for <Name>" ("Action is required for Edward").
    The GENERAL form of a person reference, mirroring the frames
    _possessive_or_for_names demands for roster names — deliberately not a
    name dictionary. Returns lowercase tokens, first-seen order. Filters the
    closed calendar/honorific/generic classes and honorific-prefixed or
    holiday-shaped possessives ("Ms. Johnson's", "Valentine's Day")."""
    text = text or ''
    out = []
    for m in _PERSON_POSSESSIVE_RE.finditer(text):
        tok = m.group(1)
        if _HONORIFIC_TAIL_RE.search(text[:m.start()]):
            continue  # staff possessive scopes to the class, not a kid
        if _HOLIDAY_HEAD_RE.match(text[m.end():]):
            continue  # "Valentine's Day" / "New Year's Eve"
        low = tok.lower()
        if len(low) >= 3 and low not in _PERSON_FRAME_SKIP and low not in out:
            out.append(low)
    for m in _PERSON_FOR_RE.finditer(text):
        low = m.group(1).lower()
        if len(low) >= 3 and low not in _PERSON_FRAME_SKIP and low not in out:
            out.append(low)
    return out


def _match_school(children, sender='', subject='', body=''):
    """Return (kid_or_comma_kids, matched_name) when an item distinctively names
    a kid's school. A kid matches only when ALL their distinctive school tokens
    appear in the text AND at least one is a real name token (len >= 4) — so a
    sibling at a different division doesn't match, and a stray short/common token
    can't false-match. Exactly one kid -> that name; several -> comma-joined;
    none -> (None, None).

    SCHOOL_MATCH_NAME_AWARE=1 (default OFF): the matcher stops certifying a
    fact it never checked. Anchor (Meg's Magnus Health rows, 2026-08-03):
    "[Magnus Health] Alerts - Action is required for Edward" was labelled
    Charlie,Louie with evidence enrolled_program — Eddie's school string
    ('Fieldston Middle') has a token absent from the blob, his siblings'
    matched, and this pass never read the name in the text at all. With the
    flag on, when the blob carries a person-frame token (_person_frame_tokens):
      * token resolves to a roster kid (name or, with NICKNAME_RESOLVER,
        stored nickname: Edward -> Eddie) -> label THAT kid;
      * token resolves to NO roster kid -> ABSTAIN, (None, None). Unlabeled
        beats wrong (founder rule) — this half protects the 46/50 families
        with no nickname data.
    No person-frame token -> today's behavior, which is what this matcher is
    FOR (genuinely school-wide mail)."""
    blob_tokens = set(re.findall(r'[a-z0-9]+', f"{sender} {subject} {body}".lower()))
    if not blob_tokens:
        return (None, None)
    hits = []
    school_toks = set()
    for c in (children or []):
        if not isinstance(c, dict):
            continue
        kt = _school_tokens(c.get('school') or '')
        school_toks.update(kt)
        if not kt or not any(len(t) >= 4 for t in kt):
            continue
        if all(t in blob_tokens for t in kt):
            name = (c.get('name') or '').strip()
            if name:
                hits.append(name)
    kids = list(dict.fromkeys(hits))   # unique, order-preserving
    if kids and _school_match_name_aware_enabled():
        try:
            persons = _person_frame_tokens(f"{sender} {subject} {body}")
            # A school/org word in a frame ("Fieldston's Fall Fair") is not a
            # person. Same for generic org tokens.
            persons = [p for p in persons
                       if p not in school_toks and p not in _ORG_GENERIC_TOKENS]
            if persons:
                by_low = {}
                for l, d in _registered_first_names(children):
                    by_low.setdefault(str(l), d)
                resolved = list(dict.fromkeys(
                    by_low[p] for p in persons if p in by_low))
                if resolved:
                    joined = ','.join(resolved)
                    return (joined, joined)
                # Person named who matches NO roster child (name or alias):
                # the mail is about someone this pass cannot identify.
                # ABSTAIN rather than comma-join every kid at the school.
                return (None, None)
        except Exception as _e:
            # Fail-open to today's behavior — never raise into the pipeline.
            print(f"[school-match] name-aware pass skipped (non-fatal): {_e}")
    if len(kids) == 1:
        return (kids[0], kids[0])
    if len(kids) > 1:
        return (','.join(kids), ','.join(kids))
    return (None, None)


def match_school_kid(children, sender='', subject='', body=''):
    """Public: the kid (or comma-joined kids) whose school is distinctively named
    in the text, or None (ambiguous / no match -> stay Family)."""
    return _match_school(children, sender, subject, body)[0]


def apply_school_routing(items, children):
    """Post-extraction pass mirroring apply_camp_routing: for each item that
    distinctively names exactly one kid's school (division-aware), route it to
    that kid when currently Family/Unknown/''. NEVER clobbers a specific kid.
    Events/actions use 'child_name'; schedule_changes use 'child'. Returns the
    count re-routed."""
    routed = 0
    for it in (items or []):
        # A genuinely school-WIDE item (P+T conferences, field day) stays Family
        # even if it names the school — that's the all-school rule's job. Only
        # route specific, non-all-school items to a kid.
        title_text = it.get('title') or it.get('task') or it.get('change') or ''
        if is_all_school_title(title_text):
            continue
        kid = _match_school(
            children,
            sender=it.get('source_sender') or '',
            subject=it.get('source_subject') or '',
            body=f"{it.get('title', '')} {it.get('task', '')} "
                 f"{it.get('change', '')} {it.get('description', '')}",
        )[0]
        if not kid:
            continue
        matched = [k.strip() for k in kid.split(',') if k.strip()]
        field = 'child' if ('child' in it and 'child_name' not in it) else 'child_name'
        cur = (it.get(field) or '').strip()
        cur_l = cur.lower()
        if cur_l in ('', 'family', 'both', 'unknown', 'none'):
            it[field] = kid
            it['_routing_source'] = 'school_kid'
            routed += 1
        elif len(matched) >= 2:
            # SHARED school (2+ siblings, both distinctively named): consistent
            # label, overriding an over-specific single-kid tag. Same rule as the
            # camp router; a genuinely kid-specific item is preserved.
            item_text = (f"{it.get('title', '')} {it.get('task', '')} "
                         f"{it.get('change', '')} {it.get('description', '')}")
            specific = _names_one_kid(item_text, matched)
            if specific:
                if cur != specific:
                    it[field] = specific
                    it['_routing_source'] = 'school_kid_corrected'
                    routed += 1
            elif cur != kid and cur_l in {m.lower() for m in matched}:
                it[field] = kid
                it['_routing_source'] = 'school_kid_shared'
                routed += 1
    return routed


# ================= PROFILE-SIGNAL KID RESOLUTION (MEMORY WRITE) =============
# Anchor (September pre-audit GAP 1a, MEASURED on the founder's real Sept-2025
# corpus, 2026-07-29): a welcome-back email naming teacher "Sarah Shugar"
# extracted a kid_profile_signal correctly (teacher_signal_extracted=True) but
# never wrote it (teacher_signal_would_write=False). The mail-merged body says
# "your child's teacher", never the kid's name, so the no-fabrication rule
# correctly emits child="Unknown" -- and both persist loops in main.py skip
# family/unknown/both. The durable fact ("Ms. Shugar teaches Jack" -- prod
# kid_profiles, verified 2026-07-30; an earlier note here said Lucie, which
# was backwards) was dropped fleet-wide, every September.
#
# CORPUS CORRECTION (2026-07-30): in the founder's own household BOTH kids
# attend the same school, so on the anchor email itself paths 2 and 3 find
# two candidates and ABSTAIN (multi_kid_school) -- by design. This resolver
# only ever fires for single-kid-per-school senders. The proposed follow-up
# for multi-kid-same-school households is GRADE-SCOPED resolution (school
# match narrowed by an explicit grade cue in the email); design reported
# 2026-07-30, not built.
#
# What this is NOT: it does not touch DISPLAY. The founder's standing decision
# ("blank beats a wrong claim") stands untouched -- an item whose kid can't be
# determined still renders with no pill, and nothing here writes a kid onto an
# event or action item. This resolves the kid for the MEMORY write only, and
# only from stores we ALREADY keep:
#
#   1. sender_kid_bindings, source='correction' -- the parent herself told us
#      this sender is this kid. (Auto-inferred bindings are deliberately
#      EXCLUDED, same reasoning as get_user_corrected_bindings: they are
#      themselves guesses, so they cannot be evidence.)
#   2. learned_senders 'school:<Name>' for the sender domain -> the ONE
#      registered kid at that school. Same Tier-1 lookup the parser's school
#      validator already uses.
#   3. The kid's registered school name distinctively present in the SENDER
#      string itself (existing match_school_kid, division-aware).
#
# Never invents a name: every kid returned is a registered child of this user.
# Unique match or abstain -- 0 candidates writes nothing, 2+ candidates writes
# nothing. No new tier/filter/guard (moratorium): three existing stores read
# on a write path.
#
# Flag: PROFILE_SIGNAL_KID_RESOLUTION_ENABLED (default OFF, read at call time).

PROFILE_SIGNAL_RESOLUTION_ENV = 'PROFILE_SIGNAL_KID_RESOLUTION_ENABLED'

# The child values that mean "the email did not name a kid". Mirrors the
# persist gate in main.py (:4009 / :4598) and the parser's merge gate.
PROFILE_SIGNAL_UNRESOLVED_CHILD = frozenset({'', 'family', 'unknown', 'both'})

# Provenance values written to kid_profiles.last_resolution_source.
PROFILE_RESOLUTION_SOURCES = (
    'kid_named',                # the email named the kid (pre-existing path)
    'sender_binding',           # 1. user-corrected sender -> kid binding
    'learned_school_binding',   # 2. learned domain -> school -> single kid
    'sender_school_name',       # 3. kid's school named in the sender string
    'grade_scope',              # 4. same-school sibling tie broken by a grade
                                #    token in the email (flag-gated, see below)
    'title_explicit',           # item-level: the item's OWN title possessive/
                                # "for X"-names exactly one registered kid
                                # (apply_title_kid_override, flag-gated)
    'title_roster_contradiction',  # item-level: the item's OWN headline
                                # bare-names registered kid(s) that EXCLUDE the
                                # labelled kid (apply_title_kid_override's
                                # second branch, TITLE_ROSTER_CONTRADICTION)
)


def profile_signal_resolution_enabled() -> bool:
    """Kill switch for profile-signal kid resolution. Read at CALL time so a
    Render env-var flip takes effect on the next run with no redeploy."""
    return (os.environ.get(PROFILE_SIGNAL_RESOLUTION_ENV, '') or ''
            ).strip().lower() in ('1', 'true', 'yes', 'on')


def profile_signal_child_is_unresolved(child) -> bool:
    """True when a kid_profile_signal's child value does not name a kid."""
    return (child or '').strip().lower() in PROFILE_SIGNAL_UNRESOLVED_CHILD


# ---------------------------------------------------------------------------
# GRADE-SCOPED SIBLING RESOLUTION (step 4, flag-gated — 2026-07-30)
#
# THE CLASS: siblings at the SAME school (founder household: Jack grade 1 +
# Lucie Pre-K, both ECFS) make every sender-based store abstain BY DESIGN —
# the sender maps to both kids, so a kid-specific email's profile signal
# lands Unknown and is dropped. The tie-breaker the sender can't provide is
# usually IN the email: "Dear 1S Families ... first grade" is Jack's; the
# "Pre-K ... Transition Schedule" is Lucie's.
#
# Step 4 breaks EXACTLY that tie: when (and only when) a school store
# narrowed the sender to a MULTI-kid same-school set, a single unambiguous
# grade token from the email (the signal's own extracted grade/classroom
# fields, plus subject+body) may pick which sibling. It runs strictly AFTER
# steps 1-3, so it can only turn a would-be abstain into a resolution —
# never override a user-corrected binding or an existing unique resolution
# (founder law: this only fills in where today we'd emit blank/Unknown).
# A user-corrected MULTI-kid binding (multi_kid_binding) is deliberately NOT
# grade-scoped: that abstain is itself a user statement.
#
# STALENESS GUARD (grades go stale — entered at signup, kids advance): a
# resolution is offered only when the candidates' stored grades differ by
# >= 2, so an off-by-one-year error cannot flip the answer: shifting every
# kid's true grade by +1 still leaves at most ONE candidate matching the
# token under either the stored or stored+1 reading. For gap-1 sibling sets
# (K + 1st) no token can uniquely match under BOTH readings, so grade scope
# structurally never fires there — abstain. Any candidate with an unknown /
# not-enrolled grade also abstains (uniqueness can't be verified).
#
# ABSTAIN on everything else: no grade token, MULTIPLE distinct grade tokens
# (a whole-school newsletter names many grades), token matching no candidate
# or several, rising-grade language near the token ("rising first graders"
# in spring is the current K kid). Precision over recall throughout — a
# wrong kid is worse than no kid.
#
# Flag: PROFILE_SIGNAL_GRADE_SCOPE_ENABLED (default OFF, read at call time).
# Only reachable when PROFILE_SIGNAL_KID_RESOLUTION_ENABLED is also on (the
# whole resolver is behind that gate at the call site). OFF = byte-identical.
# ---------------------------------------------------------------------------

PROFILE_SIGNAL_GRADE_SCOPE_ENV = 'PROFILE_SIGNAL_GRADE_SCOPE_ENABLED'


def profile_signal_grade_scope_enabled() -> bool:
    """Default-OFF flag for step-4 grade-scoped sibling resolution. Read at
    CALL time so a Render env flip takes effect on the next run."""
    return (os.environ.get(PROFILE_SIGNAL_GRADE_SCOPE_ENV, '') or ''
            ).strip().lower() in ('1', 'true', 'yes', 'on')


_SPELLED_GRADE_ORDINALS = {
    'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5,
    'sixth': 6, 'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10,
    'eleventh': 11, 'twelfth': 12,
}

# Grade-token patterns for EMAIL TEXT. Precision-first: "kindergarten" must
# be the word (a bare "K" is an initial or a 5K race); "pre-k" needs its
# prefix; digit grades need the "grade" anchor word.
_GS_PREK_RE = re.compile(r'\bpre[\s\-]?k(?:indergarten)?\b', re.IGNORECASE)
# Lookbehinds keep "Pre-Kindergarten" (the hyphen makes a word boundary)
# from ALSO firing this pattern and turning one pre-k mention into two
# conflicting ranks.
_GS_KINDER_RE = re.compile(
    r'(?<!pre-)(?<!pre\s)\bkindergart(?:en|eners?|ners?)\b', re.IGNORECASE)
_GS_DIGIT_ORD_RE = re.compile(
    r'\b(\d{1,2})(?:st|nd|rd|th)[\s\-]+grade(?:rs?)?\b', re.IGNORECASE)
_GS_SPELLED_ORD_RE = re.compile(
    r'\b(' + '|'.join(_SPELLED_GRADE_ORDINALS) + r')[\s\-]+grade(?:rs?)?\b',
    re.IGNORECASE)
_GS_GRADE_N_RE = re.compile(r'\bgrade[\s\-]+(\d{1,2})\b', re.IGNORECASE)
# Classroom section codes ("Dear 1S Families", "the 3B class"): digit 1-8 +
# ONE UPPERCASE letter (case-sensitive, like grade_utils._DIV_ABBREV_RE),
# and ONLY when immediately followed by a classroom-context word — a bare
# "1S" in prose is too risky. K/D/H letters excluded ("5K" race, "3D",
# "4H club").
_GS_CLASSROOM_RE = re.compile(
    r'\b([1-8])([A-CE-GI-JL-Z])\b\s+(\w+)')
_GS_CLASSROOM_CONTEXT = frozenset({
    'families', 'family', 'class', 'classes', 'classroom', 'students',
    'parents', 'kids', 'room', 'grade'})
# Rising-grade language: a grade token in a rising context describes NEXT
# year's grade, so it must not resolve against CURRENT stored grades.
# Narrow on purpose (no 'welcome'/'orientation' — those also headline
# current-grade mail); skipping too much only costs an abstain, never a
# wrong kid.
_GS_RISING_BEFORE_RE = re.compile(
    r'\b(?:rising|incoming|entering)\b[^.!?\n]{0,30}$', re.IGNORECASE)
_GS_RISING_NEAR_RE = re.compile(
    r'\bnext\s+(?:school\s+)?year\b|\bnext\s+fall\b', re.IGNORECASE)
# RANGE/SPAN rejection (principal review, 2026-07-30): school-footer
# boilerplate emits a LONE token that defeats the multi-token abstain
# because only one end of the range is a detectable grade — "a Pre-K
# through 12 school" reads as a single -1, and the masthead is on EVERY
# email, so a sibling tie would scope to the youngest off boilerplate
# alone. A grade token joined to another grade/number by a range connector
# (dash/en/em dash, "through", "thru", "to") describes the SCHOOL or a
# band, never one child — reject that token (only that token: a real
# "Dear first grade families" elsewhere in the same email still counts).
_GS_RANGE_AFTER_RE = re.compile(
    r'^\s*(?:[-–—]|\bthrough\b|\bthru\b|\bto\b)\s*'
    r'(?:\d{1,2}(?:st|nd|rd|th)?\b|k\b|pre[\s\-]?k\b|kindergart\w*)',
    re.IGNORECASE)
_GS_RANGE_BEFORE_RE = re.compile(
    r'(?:\b\d{1,2}(?:st|nd|rd|th)?|\bpre[\s\-]?k|\bk|kindergart\w*)\s*'
    r'(?:[-–—]|\bthrough\b|\bthru\b|\bto\b)\s*$', re.IGNORECASE)
# A range shape INSIDE a raw string (the signal's own `grade` field can
# carry the masthead too — "PreK-8" would otherwise parse as pre-k).
_GS_RANGE_SHAPED_RE = re.compile(
    r'(?:[-–—]|\bthrough\b|\bthru\b|\bto\b)\s*'
    r'(?:\d{1,2}(?:st|nd|rd|th)?\b|k\b)'
    r'|(?:\d{1,2}|\bk)\s*(?:[-–—]|\bthrough\b|\bthru\b|\bto\b)',
    re.IGNORECASE)


def _gs_range_shaped(raw):
    """True when a raw grade STRING carries a range shape. 'pre-k' is first
    folded to a hyphen-free token so its own internal hyphen never reads as
    a range connector ('Pre-K' is clean; 'PreK-8' is a span)."""
    probe = re.sub(r'pre[\s\-]?k', 'PK', str(raw or ''), flags=re.IGNORECASE)
    return bool(_GS_RANGE_SHAPED_RE.search(probe))


def _gs_in_grade_range(text, start, end):
    """True when the token at [start:end) is one END of a grade range/span
    ("Pre-K through 12", "PreK-8", "Grade 3-5", "2 to 5")."""
    after = text[end:end + 24]
    if _GS_RANGE_AFTER_RE.search(after):
        return True
    before = text[max(0, start - 24):start]
    return bool(_GS_RANGE_BEFORE_RE.search(before))


def _gs_rising_context(text, start, end):
    """True when a grade token at [start:end) sits in rising-grade context."""
    before = text[max(0, start - 40):start]
    if _GS_RISING_BEFORE_RE.search(before):
        return True
    window = text[max(0, start - 120):min(len(text), end + 120)]
    return bool(_GS_RISING_NEAR_RE.search(window))


def _email_grade_ranks(text):
    """Every DISTINCT grade rank the text names (children.grade int scale:
    pre-k=-1, K=0, 1..12), rising-context tokens skipped. Pure."""
    ranks = set()
    if not text:
        return ranks
    t = str(text)

    def _scan(pattern, to_rank):
        for m in pattern.finditer(t):
            if _gs_rising_context(t, m.start(), m.end()):
                continue
            if _gs_in_grade_range(t, m.start(), m.end()):
                continue      # one end of a school/band span, not a child
            r = to_rank(m)
            if r is not None:
                ranks.add(r)

    _scan(_GS_PREK_RE, lambda m: -1)
    _scan(_GS_KINDER_RE, lambda m: 0)
    _scan(_GS_DIGIT_ORD_RE,
          lambda m: int(m.group(1)) if 1 <= int(m.group(1)) <= 12 else None)
    _scan(_GS_SPELLED_ORD_RE,
          lambda m: _SPELLED_GRADE_ORDINALS.get(m.group(1).lower()))
    _scan(_GS_GRADE_N_RE,
          lambda m: int(m.group(1)) if 1 <= int(m.group(1)) <= 12 else None)
    _scan(_GS_CLASSROOM_RE,
          lambda m: (int(m.group(1))
                     if m.group(3).lower() in _GS_CLASSROOM_CONTEXT
                     else None))
    return ranks


def _signal_grade_ranks(signal):
    """Grade ranks carried by the signal's own extracted fields (the model's
    reading of THIS email): `grade` via grade_utils' parser, `classroom` via
    the section-code shape ('1S' -> 1)."""
    ranks = set()
    if not isinstance(signal, dict):
        return ranks
    try:
        raw_grade = str(signal.get('grade') or '')
        if raw_grade and not _gs_range_shaped(raw_grade):
            from grade_utils import kid_grade_rank
            r = kid_grade_rank(raw_grade)
            if isinstance(r, int):
                ranks.add(r)
    except Exception:
        pass
    room = str(signal.get('classroom') or '').strip()
    m = re.fullmatch(r'([1-8])[A-Za-z]', room)
    if m:
        ranks.add(int(m.group(1)))
    return ranks


def _grade_scope_token_rank(signal, email_text):
    """The single unambiguous grade rank across ALL sources, or None.
    Two distinct ranks anywhere (signal contradicting body, a newsletter
    naming several grades) -> None: ambiguity always abstains."""
    ranks = _signal_grade_ranks(signal) | _email_grade_ranks(email_text)
    if len(ranks) == 1:
        return next(iter(ranks))
    return None


def _grade_scope_pick(candidate_names, children, token_rank):
    """The ONE candidate the token resolves, or None (abstain).

    Guards, in order: every candidate's stored grade must parse to an int
    (unknown / not-enrolled -> abstain); stored grades must pairwise differ
    by >= 2 (the staleness guard — an off-by-one-year error cannot flip the
    answer); exactly one candidate matches the token under the stored OR
    stored+1 (year-stale) reading."""
    try:
        from grade_utils import kid_grade_rank
    except Exception:
        return None
    wanted = {(n or '').strip() for n in (candidate_names or []) if n}
    kid_ranks = {}
    for c in (children or []):
        if not isinstance(c, dict):
            continue
        n = (c.get('name') or '').strip()
        if n not in wanted:
            continue
        raw = c.get('current_grade')
        if raw in (None, ''):
            raw = c.get('grade')
        r = kid_grade_rank(raw)
        if not isinstance(r, int):
            return None          # unknown / not-enrolled grade: can't verify
        kid_ranks[n] = r
    if len(kid_ranks) != len(wanted) or len(kid_ranks) < 2:
        return None
    rs = sorted(kid_ranks.values())
    if min(b - a for a, b in zip(rs, rs[1:])) < 2:
        return None              # staleness guard: gap-1 grades can flip
    matches = [n for n, r in kid_ranks.items() if token_rank in (r, r + 1)]
    if len(matches) == 1:
        return matches[0]
    return None


def resolve_profile_signal_kid(sender, children, corrected_bindings=None,
                               learned_school=None, email_text=None,
                               signal=None):
    """Which registered kid does an unknown-kid profile signal belong to?

    Pure function (no DB; the only env read is the step-4 flag). Returns
    (kid_name, source, detail) on a UNIQUE match, or (None, None, reason)
    when we abstain. `source` is one of PROFILE_RESOLUTION_SOURCES; `detail`
    records what matched so a wrong write is auditable and revocable.

    `email_text` (subject+body of the signal's source email) and `signal`
    (the kid_profile_signal dict) feed ONLY step 4, the flag-gated
    grade-scoped sibling tie-breaker (PROFILE_SIGNAL_GRADE_SCOPE_ENABLED,
    default OFF — see the block comment above). Omitting them, or leaving
    the flag off, keeps this function byte-identical to before they existed.

    Abstain reasons: no_registered_kids / no_sender / multi_kid_binding /
    multi_kid_school / multi_kid_school_name / no_match.
    """
    def _multi_school_abstain(tied_kids, reason):
        """A school store narrowed the sender to SEVERAL same-school kids —
        the sibling class. Step 4 (flag-gated) may break the tie with a
        single unambiguous grade token; every other outcome returns the
        original abstain reason unchanged. Fail-open: any error abstains."""
        try:
            if profile_signal_grade_scope_enabled():
                g = _grade_scope_token_rank(signal, email_text)
                if g is not None:
                    pick = _grade_scope_pick(tied_kids, children, g)
                    if pick:
                        return (pick, 'grade_scope',
                                f'grade_rank={g} '
                                f'candidates={sorted(tied_kids)}')
        except Exception as _gs_err:
            print(f"[profile-signal] grade scope failed open: {_gs_err}")
        return (None, None, reason)
    registered = {}
    for c in (children or []):
        if not isinstance(c, dict):
            continue
        n = (c.get('name') or '').strip()
        if n:
            registered.setdefault(n.lower(), n)
    if not registered:
        return (None, None, 'no_registered_kids')
    sender = (sender or '').strip()
    if not sender:
        return (None, None, 'no_sender')

    try:
        from sender_utils import extract_domain
        domain = extract_domain(sender)
    except Exception:
        domain = ''

    # 1. User-corrected sender -> kid binding.
    if domain and corrected_bindings:
        bound = set()
        for k in (corrected_bindings.get(domain) or set()):
            kl = (k or '').strip().lower()
            if kl in registered:
                bound.add(registered[kl])
        if len(bound) == 1:
            return (next(iter(bound)), 'sender_binding', f'domain={domain}')
        if len(bound) > 1:
            return (None, None, 'multi_kid_binding')

    # 2. Learned domain -> school binding, resolved to the kid at that school.
    target = (learned_school or '').strip().lower()
    if target:
        at_school = []
        for c in (children or []):
            if not isinstance(c, dict):
                continue
            n = (c.get('name') or '').strip()
            if n and (c.get('school') or '').strip().lower() == target:
                at_school.append(n)
        at_school = list(dict.fromkeys(at_school))
        if len(at_school) == 1:
            return (at_school[0], 'learned_school_binding',
                    f'domain={domain} school={learned_school}')
        if len(at_school) > 1:
            return _multi_school_abstain(at_school, 'multi_kid_school')

    # 3. The kid's registered school, distinctively named in the SENDER.
    match = match_school_kid(children, sender=sender)
    if match:
        kids = [k.strip() for k in str(match).split(',') if k.strip()]
        if len(kids) == 1:
            school = ''
            for c in (children or []):
                if isinstance(c, dict) and (c.get('name') or '').strip() == kids[0]:
                    school = (c.get('school') or '').strip()
                    break
            return (kids[0], 'sender_school_name', f'school={school}')
        if len(kids) > 1:
            return _multi_school_abstain(kids, 'multi_kid_school_name')

    return (None, None, 'no_match')


def resolve_profile_signal_kid_with_db(db, user_id, sender, children,
                                       email_text=None, signal=None):
    """DB-backed wrapper around resolve_profile_signal_kid: reads the two
    stores (corrected bindings, learned domain->school) and delegates.
    email_text/signal ride through untouched for step-4 grade scope.

    Fully fail-open -- any error abstains, which keeps today's behavior
    (the signal is dropped) and can never raise into the pipeline.
    """
    if not (db and user_id):
        return (None, None, 'no_db')
    try:
        try:
            corrected = db.get_user_corrected_bindings(user_id) or {}
        except Exception:
            corrected = {}
        learned_school = None
        try:
            from sender_utils import extract_domain
            domain = extract_domain(sender or '')
            if domain:
                row = db.get_learned_sender(user_id, domain) or {}
                cls = (row.get('classification') or '')
                if cls.startswith('school:') and (row.get('confidence') or 0) >= 1:
                    learned_school = cls[len('school:'):].strip()
        except Exception:
            learned_school = None
        return resolve_profile_signal_kid(
            sender, children, corrected_bindings=corrected,
            learned_school=learned_school, email_text=email_text,
            signal=signal)
    except Exception as _e:
        print(f"[profile-signal] resolution failed (non-fatal): {_e}")
        return (None, None, 'error')


# ---------------------------------------------------------------------------
# FAMILY-AS-CATCH-ALL (founder, 2026-07-26: "we made a decision to leave the
# label blank if we weren't sure - I STILL don't see that happening")
#
# The blank-attribution rule shipped and is live: an item whose child is
# "Unknown" renders with no pill. But it only ever fires on "Unknown", and the
# items she keeps seeing are stored child_name='Family'. The parser prompt is
# explicit that "Family" is a positive signal and never a catch-all for
# ambiguity, and the model mostly obeys it (34 Unknown vs 29 Family in the
# week to 2026-07-26) -- but when it slips, it slips INTO Family, which the
# render layer treats as a real claim and prints as a pill.
#
# So the rule was written against the wrong symptom. A pill is a claim, and
# "Family" claims "this is for all of your children". On "Elite Chess & Sabre
# Fencing Summer Camp - Last Day" that claim is simply false; one child goes
# to fencing camp.
#
# This is the missing half: a Family label on content that is plainly ONE
# child's activity is not a family signal, it is ambiguity wearing a family
# label. Demote it to Unknown and let the existing, already-live rule render
# it blank. Deterministic, and it only ever moves a claim toward silence.
# ---------------------------------------------------------------------------

# Singular, enrollment-shaped activities. One child attends a fencing camp, a
# swim lesson, a therapy session. Deliberately NOT "party" (siblings are often
# invited together) and NOT "concert"/"performance" (families attend those).
_SINGLE_KID_ACTIVITY_RE = re.compile(
    r'\b('
    r'camp|camper|bunk|cabin|counselor|'
    r'lesson|lessons|class|classes|clinic|practice|practices|'
    r'rehearsal|tryout|tryouts|session|sessions|'
    r'tutoring|tutor|therapy|evaluation|'
    r'swim|gymnastics|karate|fencing|chess|dance|soccer|baseball|'
    r'basketball|hockey|lacrosse|tennis|piano|violin|guitar|art class'
    r')\b', re.IGNORECASE)

# A genuine whole-household signal beats the activity words above. "Family
# swim night" and "all-camp visiting day" really are for everyone.
_WHOLE_HOUSEHOLD_RE = re.compile(
    r'\b('
    r'famil(?:y|ies)|parent|parents|guardian|household|'
    r'all[- ]school|schoolwide|school[- ]wide|all[- ]camp|community|'
    r'visiting day|open house|conference|conferences|town hall|'
    r'newsletter|calendar|closure|closed|holiday|vacation|break|'
    r'picnic|potluck|fundrais|gala|auction|pta|pto'
    r')\b', re.IGNORECASE)


def family_label_is_really_unsure(title, description='', n_children=None):
    """True when a 'Family' label is standing in for "we could not tell which
    child", so the caller should store 'Unknown' and let the render layer show
    no pill at all.

    Conservative by construction:
      - a genuine whole-household signal anywhere in the text wins outright;
      - an all-school title (the existing rule) wins outright;
      - a single-child household can never have an ambiguous 'Family', because
        there is only one child it could mean.
    Pure; never raises; False on anything unexpected, so an error can only
    leave today's behaviour in place."""
    try:
        if n_children is not None and int(n_children) < 2:
            return False
        text = f"{title or ''} {description or ''}".strip()
        if not text:
            return False
        if is_all_school_title(title):
            return False
        if _WHOLE_HOUSEHOLD_RE.search(text):
            return False
        return bool(_SINGLE_KID_ACTIVITY_RE.search(text))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# UNSURE FAMILY → BLANK (founder, repeated 2026-08-31 and many times before:
# "if the model isn't sure about which kid it is leave it BLANK. not family.
# BLANK. as long as it names the school or organization in the event title,
# its fine to leave the kid attribution out.")
#
# Family is a claim that this is for every registered kid. School-wide /
# synagogue-wide / org-wide is not that claim. The 2.0 writer prompt used
# to teach "school-wide = Family", so the model dumped unsure rows there
# and the letter printed a Family pill. Unknown already renders with no
# pill. This pass moves a Family label that has no explicit whole-household
# evidence onto Unknown. A title that already names the school or camp is
# enough "who".
# ---------------------------------------------------------------------------

_EXPLICIT_FAMILY_AUDIENCE_RE = re.compile(
    r'\b(?:'
    r'both (?:of )?(?:your |the )?(?:kids?|children)|'
    r'all (?:of )?(?:your |the )?(?:kids?|children)|'
    r'(?:the )?whole family|'
    r'entire (?:family|household)|'
    r'family (?:night|swim|dinner|picnic|weekend|day|camp|skate|fun)|'
    r'families (?:are )?(?:invited|welcome)'
    r')\b',
    re.I,
)

_BLANK_UNSURE_FAMILY_BUCKETS = (
    ('events', 'title'),
    ('action_items', 'task'),
    ('coming_up', 'title'),
    ('items_to_bring', 'item'),
    ('schedule_changes', 'change'),
)


def _child_match_tokens(child):
    """Roster first name plus parent-entered nicknames.

    A nickname is proof of that kid, not a second kid. Display stays the
    roster first name."""
    tokens = []
    if not isinstance(child, dict):
        return tokens
    name = (child.get('name') or '').strip()
    first = name.split()[0] if name else ''
    if len(first) >= 2:
        tokens.append(first)
    nicks = child.get('nicknames') or []
    if isinstance(nicks, str):
        nicks = [n.strip() for n in nicks.split(',') if n.strip()]
    seen = {first.lower()} if first else set()
    for nick in nicks:
        token = str(nick or '').strip()
        key = token.lower()
        if len(token) < 2 or key in seen:
            continue
        seen.add(key)
        tokens.append(token)
    return tokens


def _roster_first_names_in_text(text, children):
    """Registered first names that appear as whole words in `text`.

    A parent-entered nickname counts as that kid (Jackie → Jack)."""
    found = []
    seen = set()
    blob = text or ''
    if not blob:
        return found
    for child in children or []:
        if not isinstance(child, dict):
            continue
        name = (child.get('name') or '').strip()
        first = name.split()[0] if name else ''
        if len(first) < 2:
            continue
        key = first.lower()
        if key in seen:
            continue
        if any(re.search(r'\b' + re.escape(token) + r'\b', blob, re.I)
               for token in _child_match_tokens(child)):
            seen.add(key)
            found.append(first)
    return found


def _audience_extra(item):
    """Non-title words that can prove Family or a named kid.

    Title is passed separately. The email subject and a cited quote are
    the same class of proof as the detail line — without them, a real
    Family night whose title is just the school event goes blank."""
    if not isinstance(item, dict):
        return ''
    return ' '.join(
        str(item.get(k) or '') for k in (
            'description', 'source_subject', 'quote', 'evidence'))


def is_explicit_family_audience(title, description='', children=None):
    """True when the words themselves say this is for the whole household.

    'Dear Families' / 'all-school' / a school name in the title do NOT
    count. Those are the unsure dump. Two registered kids named in the
    row, or 'family night' / 'both kids', do count.
    Pure; never raises."""
    try:
        text = '%s %s' % (title or '', description or '')
        if _EXPLICIT_FAMILY_AUDIENCE_RE.search(text):
            return True
        return len(_roster_first_names_in_text(text, children)) >= 2
    except Exception:
        return False


def attribution_ok_for_child(value, quote='', title='', description='',
                             children=None) -> bool:
    """True when this kid (or Family) claim is proved by the words we have.

    Name a kid only when the quote/title names them, or a stated grade/age
    fits exactly one registered kid. Family only for an explicit
    whole-household claim. Blank / Unknown is always allowed. Fail-open
    on error (do not block a real update because the helper crashed)."""
    try:
        kid = (value or '').strip()
        if not kid or kid.lower() in ('unknown', 'none', '?'):
            return True
        blob = '%s %s %s' % (quote or '', title or '', description or '')
        if kid.lower() in ('family', 'both'):
            # Quote is the cited mail. A title-only check would drop a
            # real Family tag whose proof lives only in that quote.
            return is_explicit_family_audience(
                title, '%s %s' % (quote or '', description or ''), children)
        names = _roster_first_names_in_text(blob, children)
        named = {n.lower() for n in names}
        parts = [p.strip() for p in kid.split(',') if p.strip()]
        firsts = [p.split()[0].lower() for p in parts if p.split()]
        if firsts and all(f in named for f in firsts):
            return True
        if len(firsts) >= 2:
            return is_explicit_family_audience(
                title, '%s %s' % (quote or '', description or ''), children)
        try:
            from clue_attribution import unique_kid_from_grade_band
            unique = unique_kid_from_grade_band(blob, children)
            if unique and firsts and unique.lower().split()[0] == firsts[0]:
                return True
        except Exception:
            pass
        return False
    except Exception:
        return True


def blank_unsure_family(parsed, children) -> int:
    """Turn a catch-all Family/Both label into Unknown. Mutates `parsed`.

    Leaves a named kid, and leaves Family when the row is explicitly for
    the whole household. Fail-open; never raises. Returns how many rows
    moved."""
    moved = 0
    try:
        if not isinstance(parsed, dict):
            return 0
        for bucket, text_key in _BLANK_UNSURE_FAMILY_BUCKETS:
            for item in (parsed.get(bucket) or []):
                if not isinstance(item, dict):
                    continue
                key = 'child' if item.get('child') else (
                    'child_name' if item.get('child_name') else 'child')
                kid = (item.get(key) or '').strip()
                if kid.lower() not in ('family', 'both'):
                    continue
                title = item.get(text_key) or item.get('title') or ''
                if is_explicit_family_audience(
                        title, _audience_extra(item), children):
                    continue
                item[key] = 'Unknown'
                if key == 'child' and item.get('child_name'):
                    item['child_name'] = 'Unknown'
                elif key == 'child_name' and item.get('child'):
                    item['child'] = 'Unknown'
                moved += 1
    except Exception as e:
        print('[blank-unsure-family] skipped (non-fatal): %s' % e)
        return moved
    return moved


# =================================================================
# THE PROMOTION GATE — one shared abstention predicate
# (PROMOTION_RESPECTS_ABSTENTION, default OFF, 2026-08-09)
# =================================================================
#
# The defect (bench-proven 2026-08-08): three promotion enforcers in
# claude_parser -- _enforce_school_promotion, _enforce_sender_history_routing,
# _enforce_activity_routing -- each promote a generic-attribution item to a
# specific kid on a SINGLE keyword match, with no age or audience check, and
# all three run unconditionally for every user. The raw model correctly
# returned Unknown for a "USTA 10 & Under tournament" on an 8th-grader; the
# override promoted it to that kid anyway. A keyword beat the model's own
# correct judgment.
#
# The founder's rule (2026-08-09): a deliberate model abstention is never
# overruled by a keyword match. Promotion may only FILL an attribution the
# model left genuinely blank.
#
# Nothing in the pipeline could express that distinction before this change:
# claude_parser's two setdefault sites made "no child key" and
# "child: Unknown" byte-identical dicts, and all three enforcers read '',
# None and 'Unknown' through the same branch. The distinction is restored by
# claude_parser.stamp_attribution_provenance, which records the model's
# verbatim word in `_child_model_raw` BEFORE any defaulting. This module owns
# the reading of that marker so the retroactive re-attribution path in
# web_server can reuse it without a circular import.

import threading as _threading


# Policy A vs B is ONE CONSTANT, decided once, on the shadow number from
# `promotion_gate_shadow_line()` -- not by argument, and deliberately NOT a
# second env var (that would be a knob nobody retires).
#
#   Policy A -- abstention = {unknown, family, both}. Reads the founder's
#     words literally ("only fill genuinely blank attribution") and matches
#     the product's own prompt, which teaches the model that Family is "a
#     positive signal (this is for everyone), not a catch-all for ambiguity."
#     Cost, stated plainly: it kills _enforce_school_promotion's own headline
#     anchor (child='Family' + title='Brownstone School Art Show' -> Lucie).
#     The compensating behaviour already exists and already runs: the
#     FAMILY-AS-CATCH-ALL demotion turns a "really unsure" Family into
#     Unknown, which renders as no pill -- the founder's stated preference.
#
#   Policy B -- abstention = {unknown} only. Fixes the named smoking gun and
#     nothing else; leaves every Family override live.
#
# If the shadow shows Policy A would withhold the large majority of ALL
# promotions, the three enforcers are near-dead under it and B is the honest
# ship. Switch by changing this one string.
MODEL_ABSTENTION_POLICY = 'A'


def value_is_fully_registered_kids(value, registered_names_lower):
    """True when `value` (a child/child_name field) is either ONE registered
    kid's name or a comma-joined list where EVERY member is a registered
    kid's name.

    THE DEFECT THIS CLOSES (found 2026-08-10 via the real-model bench,
    shared_camp_all_campers_control): SHARED_PROGRAM_CONTEXT teaches the
    model to correctly fan an all-campers email out to every attending kid
    ("Maya,Leo"). But two post-extraction enforcers,
    claude_parser._enforce_school_routing and ._enforce_activity_routing,
    each ask "is this value already an exact match against a SINGLE
    registered kid's name?" -- a comma-joined value can never pass a
    single-string membership test, so both enforcers mistook the model's
    CORRECT multi-kid answer for an unrecognized/invented label (the same
    code path a stray classroom name like "Oak Room" takes) and re-derived
    it from scratch. When BOTH kids' tokens then matched (exactly the
    shared-activity case this was designed for), the re-derivation's own
    ambiguity fallback threw the specific answer away for a generic
    'Family'/'Unknown' -- destroying the very fan-out SHARED_PROGRAM_CONTEXT
    was built to produce, bench-confirmed on the real model (raw model
    output 'Maya,Leo', final rendered value 'Family'/'Unknown').

    Used at the "is this already correctly attributed, leave it alone"
    guard in both enforcers so a real multi-kid fan-out is recognized and
    skipped exactly like a single-kid exact match already was — never
    invents a kid, only stops discarding one the model already named.

    registered_names_lower: a set/dict of lowercase registered kid names.
    Empty or whitespace-only value returns False (nothing to recognize;
    callers fall through to their existing invented-label handling)."""
    kids = [k.strip().lower() for k in (value or '').split(',') if k.strip()]
    if not kids:
        return False
    return all(k in registered_names_lower for k in kids)

_ABSTENTION_TOKENS_POLICY_A = frozenset({'unknown', 'family', 'both'})
_ABSTENTION_TOKENS_POLICY_B = frozenset({'unknown'})


def _abstention_tokens() -> frozenset:
    """The active abstention token set. Read through a function so a test can
    flip MODEL_ABSTENTION_POLICY at runtime and both policies are exercised
    by the same truth table."""
    if str(MODEL_ABSTENTION_POLICY).strip().upper() == 'B':
        return _ABSTENTION_TOKENS_POLICY_B
    return _ABSTENTION_TOKENS_POLICY_A


def promotion_respects_abstention_enabled() -> bool:
    """PROMOTION_RESPECTS_ABSTENTION, default OFF, read at CALL TIME so a
    Render env flip takes effect on the next parse with no redeploy.

    OFF is byte-identical: the marker is still stamped and the gate is still
    EVALUATED, but only to log the would-withhold shadow counts. No promotion
    changes.

    Sunset: retire once ON two clean weeks with the bench green AND the harm
    channel flat -- no rise in family_noise + judge_relevance hide volume on
    the consented accounts, and no rise in the `[add_action_item] exact-twin
    dedup` fold rate. Then delete this flag AND the ('', 'family', 'unknown')
    trigger triple in all three enforcers, keeping only the blank branch. The
    always-promote path has no other use."""
    from user_config import env_flag
    return env_flag('PROMOTION_RESPECTS_ABSTENTION', default_on=False)


def model_abstained(item) -> bool:
    """True when the MODEL ITSELF emitted a generic attribution for this item.

    This is the one gate all four promotion consumers share.

    Returns False (promotion proceeds, today's behaviour) when:
      * the item carries no `_child_model_raw` -- an UNTRACED producer. The
        deterministic recovery producers (camp extraction fallback, theme-day
        date recovery, mark_first_sessions, parser_synthesis,
        parser_camp_guide, party-invite recovery, the user-submitted/SMS path)
        are deliberately not stamped. Treating them as abstentions would
        create a new silent-hide population out of code paths nobody traced,
        so the gate FAILS OPEN and the blast radius stays exactly "items the
        model spoke about."
      * the model emitted '' / null / whitespace -- genuinely blank, which is
        precisely what promotion is allowed to fill.
      * the model emitted a NAME. An invented, non-registered name is still a
        name, and correcting it is not overruling an abstention: the
        _enforce_activity_routing arm that repairs invented names must keep
        working, or an invented kid renders as a pill.

    Returns True (promotion withheld) when the model emitted one of the
    active policy's abstention tokens, or when the quoted-reply containment
    deliberately blanked the attribution (`_kept_quote_contained`) --
    refilling that by keyword would undo a safety erase.

    Pure; never raises; False on anything unexpected."""
    try:
        if not isinstance(item, dict):
            return False
        if item.get('_kept_quote_contained'):
            return True
        if '_child_model_raw' not in item:
            return False
        return str(item.get('_child_model_raw') or '').strip().lower() \
            in _abstention_tokens()
    except Exception:
        return False


# ---- shadow telemetry (runs in BOTH flag states) ---------------------------
#
# Thread-local because digest runs are dispatched into daemon threads
# (web_server._start_scheduler wraps every interval job in _threaded), so a
# process-global accumulator would blend two families' runs together.

_gate_stats = _threading.local()

_GATE_SOURCES = ('school_promotion', 'sender_history', 'activity',
                 'shared_camp_fanout')


def _gate_stats_dict() -> dict:
    d = getattr(_gate_stats, 'data', None)
    if d is None:
        d = reset_promotion_gate_stats()
    return d


def reset_promotion_gate_stats() -> dict:
    """Start a fresh accumulator for this thread's parse run. Called once at
    the top of run_post_extraction_pipeline."""
    d = {
        'would_withhold': 0,
        'promoted_total': 0,
        'by_source': {s: 0 for s in _GATE_SOURCES},
        'by_model_value': {'blank': 0, 'unknown': 0, 'family': 0,
                           'both': 0, 'contained': 0},
    }
    _gate_stats.data = d
    return d


def record_promotion(source: str) -> None:
    """One ACTUAL promotion happened. The denominator for the shadow read."""
    try:
        _gate_stats_dict()['promoted_total'] += 1
    except Exception:
        pass


def promotion_withheld(item, source: str) -> bool:
    """THE gate call. Placed at each enforcer's point of promotion, so the
    would-withhold count is honest: it counts promotions that would really
    have happened, not every generic item that merely entered the enforcer.

    Returns True only when the flag is ON and the model abstained; the caller
    then skips the promotion. Records the shadow counts in BOTH flag states.

    Fully fail-open: any error returns False (today's behaviour, the promotion
    proceeds) and never raises into the pipeline."""
    try:
        if not model_abstained(item):
            return False
        d = _gate_stats_dict()
        d['would_withhold'] += 1
        if source in d['by_source']:
            d['by_source'][source] += 1
        # by_model_value counts distinct ITEMS (first gate hit wins) while
        # by_source counts gate HITS -- one item can reach three enforcers,
        # and triple-counting it would distort the policy distribution.
        if isinstance(item, dict) and not item.get('_promotion_gate_counted'):
            item['_promotion_gate_counted'] = True
            if item.get('_kept_quote_contained') \
                    and '_child_model_raw' not in item:
                bucket = 'contained'
            else:
                raw = str(item.get('_child_model_raw') or '').strip().lower()
                bucket = raw if raw in ('unknown', 'family', 'both') else 'blank'
            d['by_model_value'][bucket] = d['by_model_value'].get(bucket, 0) + 1
        if not promotion_respects_abstention_enabled():
            return False
        if isinstance(item, dict):
            item['_promotion_withheld'] = source
        return True
    except Exception as _e:      # noqa: BLE001
        print(f"[promotion-gate] check failed open (promotion proceeds): {_e}")
        return False


def promotion_gate_stats_snapshot() -> dict:
    """A plain copy of this thread's accumulator, for logging / persistence."""
    try:
        d = _gate_stats_dict()
        return {
            'would_withhold': d['would_withhold'],
            'promoted_total': d['promoted_total'],
            'by_source': dict(d['by_source']),
            'by_model_value': dict(d['by_model_value']),
            'policy': MODEL_ABSTENTION_POLICY,
            'enforcing': promotion_respects_abstention_enabled(),
        }
    except Exception:
        return {}


def promotion_gate_shadow_line() -> str:
    """The ONE aggregate log line per parse run (never per item -- write
    amplification on a single-worker service). This is the input to the
    Policy A/B decision."""
    try:
        s = promotion_gate_stats_snapshot()
        if not s:
            return ''
        return (f"[promotion-gate] policy={s['policy']} "
                f"enforcing={s['enforcing']} "
                f"would_withhold={s['would_withhold']} "
                f"by_source={s['by_source']} "
                f"by_model_value={s['by_model_value']} "
                f"promoted_total={s['promoted_total']}")
    except Exception:
        return ''


# =================================================================
# ONE KID TAG RULE — the parent-typed program that belongs to one kid
# (Meg Vlasto, delivered 2026-09-20; founder 2026-09-21)
# =================================================================
#
# `attribution_ok_for_child` answers "do these words name this kid?".
# A kid's own activity mail often does not: "Practice moved to 5pm" from
# the dance studio names nobody. What it DOES name is the programme, and
# the parent typed that programme onto exactly one child at signup. That
# is the row's own evidence for that kid, so it is a keep — not a fill.
# Nothing here ever chooses a kid; it only confirms one already claimed.

# A term the parent typed must be distinctive enough to mean a kid.
# 'art', 'gym', 'k' and friends appear in half the school's mail.
_PROGRAM_TERM_STOPWORDS = frozenset({
    'school', 'camp', 'class', 'club', 'team', 'lesson', 'lessons',
    'practice', 'program', 'programme', 'after school', 'afterschool',
    'daycare', 'childcare', 'preschool', 'nursery', 'kindergarten',
    'elementary', 'middle school', 'high school', 'none', 'n/a', 'na',
})

_PROGRAM_FIELDS = ('activities', 'camp', 'programs', 'class_identifier',
                   'keywords')


# A class code is short and still unmistakable: "1T", "3B", "K2". A bare
# letter or a bare number is not, so the code must carry both.
_CLASS_CODE_RE = re.compile(r'^(?:\d{1,2}[A-Za-z]|[A-Za-z]\d{1,2})$')


def _program_terms_for_child(child):
    """Parent-typed programme names for one kid, split on commas / slashes."""
    terms = []
    if not isinstance(child, dict):
        return terms
    for field in _PROGRAM_FIELDS:
        raw = child.get(field)
        if isinstance(raw, (list, tuple)):
            parts = [str(p or '') for p in raw]
        else:
            parts = re.split(r'[,;/|\n]+', str(raw or ''))
        for part in parts:
            term = ' '.join(str(part or '').split()).strip(' .-')
            low = term.lower()
            if low in _PROGRAM_TERM_STOPWORDS:
                continue
            if len(term) < 4 and not (field == 'class_identifier'
                                      and _CLASS_CODE_RE.match(term)):
                continue
            terms.append(term)
    return terms


def unique_kid_from_registered_program(text, children):
    """The registered first name whose parent-typed programme this row names.

    Returns '' unless EXACTLY one registered kid's programme appears in the
    row's own words. A programme two kids share proves nothing and returns
    '' — that is the point. Pure; never raises."""
    try:
        blob = text or ''
        if not blob:
            return ''
        hits = {}
        for child in children or []:
            if not isinstance(child, dict):
                continue
            name = str(child.get('name') or '').strip()
            first = name.split()[0] if name else ''
            if len(first) < 2:
                continue
            for term in _program_terms_for_child(child):
                if re.search(r'\b' + re.escape(term) + r'\b', blob, re.I):
                    hits.setdefault(first, set()).add(term.lower())
        if len(hits) != 1:
            return ''
        return next(iter(hits))
    except Exception:
        return ''
