"""
Shared utilities for working with email sender strings.

The Gmail API gives us senders in mixed formats:
    "Brownstone School <newsletter@brownstoneschool.org>"
    "office@ecfs.org"
    "<no-reply@hisawyer.com>"

These helpers extract a normalized lowercase domain consistently and
classify it for downstream routing.
"""

import re

# Third-party platform domains we will NEVER auto-bind to a school or kid.
# These domains carry email for many different schools/families, so a
# learned binding from one observation would be wrong for everyone else
# who happens to use the same platform.
PLATFORM_DENYLIST = {
    # Invitation services
    'paperlesspost.com', 'evite.com', 'partiful.com', 'punchbowl.com',
    'rsvpify.com', 'mail.evite.com', 'evitemail.com',
    'greenvelope.com', 'invitation.greenvelope.com',
    # Payments / class signup platforms
    'hisawyer.com', 'sawyer.com',
    # Generic mailing list / school comm platforms
    'mailchimp.com', 'list-manage.com', 'campaign-archive.com',
    'sendgrid.net', 'amazonses.com', 'mailgun.org',
    'parentsquare.com', 'classdojo.com', 'konstella.com',
    'remind.com', 'bloomz.net', 'seesaw.me',
    # Calendar / signup
    'signupgenius.com', 'eventbrite.com',
    # Personal email providers (already filtered elsewhere but extra safety)
    'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com',
    'icloud.com', 'aol.com', 'live.com', 'me.com',
    # Real estate (excluded upstream too)
    'zillow.com', 'redfin.com', 'streeteasy.com', 'trulia.com',
}


# Multi-tenant kid-activity platforms used by schools, sports leagues,
# dance studios, daycares, and youth activity providers. Consumed by
# Tier 2.5 in smart_scanner._keyword_pre_filter to auto-include any
# email whose extracted sender domain contains one of these strings
# as a substring — substring match is intentional so that subdomains
# (notify.mybrightwheel.com, email.teamsnap.com, notifications.seesaw.me)
# are caught without an exhaustive enumeration.
#
# Five entries below (signupgenius.com, classdojo.com, remind.com,
# seesaw.me, hisawyer.com) also appear in PLATFORM_DENYLIST above. The
# overlap is intentional and the two lists serve the same underlying
# property from opposite directions: PLATFORM_DENYLIST blocks the
# learning loop from auto-binding these multi-tenant domains to one
# specific school/kid, while ACTIVITY_PLATFORM_DOMAINS closes the
# resulting visibility gap by auto-including their emails through
# Tier 2.5 instead of waiting on AUTO_INCLUDE keyword luck. Keep the
# two lists consistent — any platform that should not be school-bound
# but should auto-include belongs on both. Do not "fix" the overlap
# by removing entries.
ACTIVITY_PLATFORM_DOMAINS = [
    "signupgenius.com",
    "classdojo.com",
    "remind.com",
    "teamsnap.com",
    "sportsengine.com",
    "gomotionapp.com",
    "jackrabbitclass.com",
    "jackrabbittech.com",
    "hisawyer.com",
    "seesaw.me",
    "brightwheel.com",
    "procaresoftware.com",
    "operoo.com",
    "membershiptoolkit.com",
    # Camp / activity booking platforms (B-33). Kept consistent with
    # attribution_rules._CAMP_PLATFORM_ROOTS so a camp on these auto-
    # includes at Tier 2.5 instead of relying on AUTO_INCLUDE keyword luck.
    "campspot.com",
    "ultracamp.com",
    "campminder.com",
    "campbrain.com",
    "campdoc.com",
    "iclasspro.com",
    "activenetwork.com",
    "sawyer.com",
    "campwise.com",
    "daysmartrecreation.com",
]


# Consumer / personal email providers. A bulk send from one of these is a
# class-parent thread, a coach's personal account, or a room-parent Mailchimp
# list — never a retailer. The scanner's promotions hard-suppress (Tier 6/6.5)
# exempts these so a personal-domain blast is routed to the AI instead of being
# dropped pre-AI on a CATEGORY_PROMOTIONS label or a promo-shaped subject.
# Kept distinct from smart_scanner.PERSONAL_DOMAINS (the narrower dismiss-rule
# scope) so each rule tunes independently; this is the fuller consumer set.
PERSONAL_EMAIL_DOMAINS = frozenset({
    'gmail.com', 'yahoo.com', 'hotmail.com', 'icloud.com', 'aol.com',
    'outlook.com', 'live.com', 'me.com', 'msn.com', 'ymail.com',
    'comcast.net', 'verizon.net', 'sbcglobal.net',
})


def is_personal_domain(domain: str) -> bool:
    """True if `domain` is a consumer email provider (gmail/yahoo/etc.).
    Matches the exact domain or any subdomain of it."""
    domain = (domain or '').lower().strip('>').strip()
    if not domain:
        return False
    if domain in PERSONAL_EMAIL_DOMAINS:
        return True
    return any(domain.endswith('.' + p) for p in PERSONAL_EMAIL_DOMAINS)


def extract_domain(sender: str) -> str:
    """
    Pull the lowercase domain out of any reasonable sender string.

    Examples:
        'Brownstone School <newsletter@brownstoneschool.org>'
            -> 'brownstoneschool.org'
        'office@ecfs.org'  -> 'ecfs.org'
        ''                 -> ''
    """
    if not sender:
        return ''
    m = re.search(r'@([\w.-]+)', sender.lower())
    if not m:
        return ''
    domain = m.group(1).strip('>').strip().rstrip('.')
    # Drop common email-route subdomains that obscure the real org
    # ("mg.brownstoneschool.org" -> "brownstoneschool.org",
    #  "mail.ecfs.org" -> "ecfs.org"). Only collapse one level — keep
    # multi-tld names like "k12.ny.us" intact.
    parts = domain.split('.')
    if len(parts) >= 3 and parts[0] in ('mail', 'mg', 'em', 'send', 'mx',
                                        'mailer', 'newsletter', 'invitation',
                                        'reply', 'list-manage'):
        domain = '.'.join(parts[1:])
    return domain


def is_platform_domain(domain: str) -> bool:
    """True if this domain belongs to a multi-tenant platform we should
    never auto-bind to a school or kid.

    Consults BOTH platform lists (2026-08-03). ACTIVITY_PLATFORM_DOMAINS
    (CampMinder, iClassPro, TeamSnap...) are exactly as multi-tenant as the
    PLATFORM_DENYLIST entries, but only the denylist was checked here — so
    the Relationship Ledger's first live dry-run proposed 'd:campminder.com'
    and 'd:iclasspro.com' as org identities, which would have blessed mail
    from EVERY camp and gym on those platforms as "this family's org." All
    four callers of this function exist to prevent auto-binding multi-tenant
    senders, so the fix belongs at this chokepoint, not per-caller."""
    domain = (domain or '').lower().strip('>').strip()
    if not domain:
        return False
    if domain in PLATFORM_DENYLIST or domain in ACTIVITY_PLATFORM_DOMAINS:
        return True
    # Match a parent platform (e.g. 'click.list-manage.com' under 'list-manage.com')
    return any(domain == p or domain.endswith('.' + p)
               for p in PLATFORM_DENYLIST) or \
        any(domain == p or domain.endswith('.' + p)
            for p in ACTIVITY_PLATFORM_DOMAINS)


def is_school_like_domain(domain: str) -> bool:
    """Heuristic: does this domain look like an institutional school sender?
    Used to gate auto-binding of school: classifications. We do NOT auto-bind
    domains that aren't school-like (Substack, NYTimes, etc. shouldn't get
    school bindings even if a kid's name happens to appear once).
    """
    domain = (domain or '').lower()
    if not domain:
        return False
    if is_platform_domain(domain):
        return False
    # .edu and .school are obvious school-like TLDs
    if domain.endswith('.edu') or domain.endswith('.school'):
        return True
    # .org is school-likely-ish — many school domains are .org, but also
    # plenty of non-school .orgs. Caller still needs a positive signal
    # (e.g. school name token match) before binding. Just don't reject .org
    # on its face.
    if domain.endswith('.org'):
        return True
    # k12.* is always a public school
    if 'k12.' in domain or '.school.' in domain:
        return True
    return False
