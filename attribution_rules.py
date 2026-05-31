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


def is_marketing_sender(sender: Optional[str]) -> bool:
    """True when the sender's domain looks like bulk-mail marketing
    infrastructure (not a legitimate school/parent/personal sender).

    Accepts either the raw header form ('"Name" <user@domain.com>')
    or just the email address.
    """
    if not sender:
        return False
    s = str(sender).lower()
    # Extract @domain.tld part. Robust to noise in name fields.
    m = re.search(r'@([a-z0-9\.\-]+)', s)
    if not m:
        return False
    domain = m.group(1).rstrip('.>')

    # Strict commercial-domain match
    if domain in _MARKETING_DOMAINS:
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

        # Marketing sender → mark for hide. Skipped when apply_marketing is
        # False (schedule_changes): they are re-attributed but never hidden.
        if apply_marketing:
            sender = sender_lookup(it) if callable(sender_lookup) else None
            if sender and is_marketing_sender(sender):
                it['_filter_reason'] = 'marketing_sender'
                marketing += 1

    return rerouted, marketing
