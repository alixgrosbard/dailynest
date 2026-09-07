"""INBOX-BASED CAMP DETECTION.

Founder's critical insight (2026-06): "99% of people didn't register their kids'
camps, but ALL users have kids going to camp." So everything keyed off the
children.camp settings field (the scanner's registered-camp force-include
branch, recall_review's coverage check) is near-dead for the vast majority of
families. children.camp is sparse AND word-order-brittle (see the
camp_match_substring_brittle + camp_recall_scanner_tier memories).

This module DETECTS each family's camp(s) from their actual email — the senders
DailyNest's own scanner has already seen (processed_emails + capture_log, whether
the email was captured OR dropped) — and uses that, not the empty settings field,
to:
  1. guarantee future mail from a detected camp's domain is force-CAPTURED
     (the scanner force-include tier reads detected_camps domains);
  2. drive recall/coverage off detection instead of the registered field.

Design contract:
  - detect_camps_for_user(db, user_id, llm_call=None) is the pure detection core.
    It reads db.get_scanner_seen_mail(user_id) and returns [DetectedCamp]. No
    persistence, no Gmail, no AI unless llm_call is supplied (and even then,
    fail-open). Fully unit-testable with a fake db.
  - The FALSE-POSITIVE GUARD is the whole point: a single "summer camp 20% off!"
    marketing blast must NOT register a camp. We require ENROLLMENT-GRADE
    evidence — a strong enrollment signal, or >=2 distinct camp-signal mails
    from the same sender — and we veto pure-marketing senders.
  - detect_and_persist_for_user(db, user_id, llm_call=None) is the thin glue that
    runs detection and upserts the surviving camps into detected_camps. Called
    periodically (digest run / sweep) so the scanner can read fresh domains.

Honest limitation: detection bootstraps from already-seen mail, so a brand-new
camp's VERY FIRST email may still slip through the normal tiers before the camp
is detected. Once one mail from a camp has been seen, every future mail from that
domain is protected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from models import DEFAULT_MODEL
from typing import Callable, Dict, List, Optional


# --------------------------------------------------------------------------
# Confidence model (kept simple + explainable; the founder inspects it):
#   base by how the sender qualifies as a camp identity
#     camp-platform root domain (campminder/ultracamp/...) ......... 0.55
#     domain literally contains 'camp' (ramapocamp.com) ............ 0.50
#     neither, but enrollment content forces it through ............ 0.35
#   + 0.15 if >= 1 STRONG enrollment signal seen across the sender's mail
#   + 0.10 if >= 2 distinct mails from the sender carry camp signals
#   + 0.05 per extra camp-signal mail beyond the second, capped at +0.15
#   clamped to [0, 0.99]
# DETECTED_THRESHOLD is the floor for "this is a camp the family is enrolled in".
# --------------------------------------------------------------------------
DETECTED_THRESHOLD = 0.55


# STRONG enrollment-grade signals: language that only appears once a family is
# actually enrolled (vs a generic promo). Any ONE of these is enough evidence on
# its own (paired with a camp-identity sender) to clear the bar.
_STRONG_ENROLLMENT_RE = re.compile(
    r'\b('
    r'welcome\s+to\b|'
    r'your\s+camper|'
    r'(?:health|camper|enrollment|registration)\s+forms?|'
    r'first\s+day\s+of\s+camp|'
    r'parent\s+(?:handbook|guide)|camper\s+guide|'
    r'(?:you(?:\'re|\s+are)\s+)?(?:enrolled|registered)\b|'
    r'cabin\s+assignment|bunk\s+assignment|'
    r'tuition|camp\s+payment|balance\s+due'
    r')\b', re.I)


# WEAKER camp-signal vocabulary: marks a mail as plausibly camp-logistics. Two
# distinct mails carrying this (from a camp-identity sender) clears the bar even
# without a strong signal.
_CAMP_SIGNAL_RE = re.compile(
    r'\b('
    r'camp|camper|counselor|counsellor|bunk|cabin|'
    r'packing\s+list|what\s+to\s+bring|bring\s+to\s+camp|'
    r'bus|transportation|drop-?off|pick-?up|'
    r'session|week\s*\d|first\s+day|schedule|'
    r'forms?|medical\s+forms?'
    r')\b', re.I)


# Pure-marketing tells. When a subject is dominated by these AND it carries no
# strong enrollment signal, it does NOT count as enrollment evidence — this is
# the false-positive guard for "summer camp sale! 20% off".
_PROMO_RE = re.compile(
    r'(\d+%\s*off|%\s*off|\bbogo\b|sitewide|sale\b|\bdeal\b|\bdeals\b|'
    r'\$\d+\s*off|clearance|coupon|promo\s*code|shop\s+now|limited\s+time|'
    r'\bgear\b|supplies\b|free\s+shipping)', re.I)


@dataclass
class DetectedCamp:
    domain: str
    camp_name: str = ''
    confidence: float = 0.0
    signals: List[str] = field(default_factory=list)
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None
    email_count: int = 0


# --------------------------------------------------------------------------
# DENYLIST (FIX 4, 2026-07-08). detected_camps was ~32% junk in prod: Amazon
# returns, Google Play, Deuxmoi/Mo News (Substack), personal gmails, jewelry,
# doctors, financial firms. These slip through because they carry an enrollment-
# ish or camp-signal token in a subject ('registration', 'forms', 'session',
# 'schedule') from a sender we can't otherwise identify. A camp is never a
# personal inbox or a consumer-commerce store, so drop those senders BEFORE they
# can register — deterministic, no AI. Reuses _MARKETING_DOMAINS (the marketing
# store list) + a personal-email set (mirror of digest_sender._PERSONAL_EMAIL_
# DOMAINS, kept local to avoid importing the 20k-line digest_sender here) + a
# tiny explicit consumer-commerce list for the big stores that predate the
# marketing list (amazon/google/apple/paypal). Camp-platform roots are exempt so
# a real camp on iclasspro/campminder is never touched.
_PERSONAL_EMAIL_DOMAINS = frozenset({
    'gmail.com', 'googlemail.com', 'me.com', 'icloud.com', 'yahoo.com',
    'outlook.com', 'hotmail.com', 'aol.com', 'live.com', 'msn.com', 'comcast.net',
    'verizon.net', 'att.net', 'sbcglobal.net', 'ymail.com', 'proton.me',
    'protonmail.com',
})

# Consumer-commerce / big-platform senders that are unambiguously never a camp,
# but aren't in the marketing-domain list (which is kid-product-brand focused).
_CONSUMER_COMMERCE_DOMAINS = frozenset({
    'amazon.com', 'amazon.co.uk', 'google.com', 'apple.com', 'paypal.com',
    'ebay.com', 'walmart.com', 'target.com', 'etsy.com', 'chase.com',
    'venmo.com', 'intercom-mail.com', 'substack.com',
})


def _registration_root_of(domain: str) -> str:
    parts = (domain or '').split('.')
    return '.'.join(parts[-2:]) if len(parts) >= 2 else (domain or '')


def is_camp_detection_denylisted(domain: str) -> bool:
    """True when a sender domain must NEVER register as a detected camp — a
    personal inbox, a consumer-commerce store, or a known marketing domain. A
    camp-platform root is exempt (a real camp mailing via iclasspro/campminder is
    kept). Deterministic, reads no env, fail-open (any error -> not denylisted)."""
    try:
        dom = (domain or '').lower().strip().rstrip('.>')
        if not dom:
            return False
        root = _registration_root_of(dom)
        # A real camp platform is never junk, even if a label looks personal.
        if _is_camp_platform(dom):
            return False
        if dom in _PERSONAL_EMAIL_DOMAINS or root in _PERSONAL_EMAIL_DOMAINS:
            return True
        if dom in _CONSUMER_COMMERCE_DOMAINS or root in _CONSUMER_COMMERCE_DOMAINS:
            return True
        try:
            from attribution_rules import _MARKETING_DOMAINS
            if dom in _MARKETING_DOMAINS or root in _MARKETING_DOMAINS:
                return True
        except Exception:
            pass
        return False
    except Exception:
        return False


# --------------------------------------------------------------------------
# PERSON-NAMED CAMP HYGIENE (org-label fabrication fix, 2026-07-10). A
# detected_camps.camp_name that is a PERSON ('Erik Landgren at ECFS', 'Layla
# DeLuca', 'Michelle & Mitchell Kessler') is not a camp NAME — it was minted
# from one person-signed email and then canonicalized every row on that org's
# domain, fabricating a name the source never carried. A camp NAME is an org, not
# a human. So:
#   - 'First Last at Org' / 'Camp X | Leslie Collier' -> normalize to the ORG
#     part ('ECFS', 'Camp X').
#   - 'First Last' / 'First & First Last' with NO org part -> dismiss (there is
#     no salvageable org name; the domain-derived org is the safe fallback).
# Deterministic, conservative: a real camp name ('Ramapo Country Day Camp',
# 'Kingswood Camp for Boys') must be left untouched. We only act on the
# well-known person-name shapes, and only when a clear person-name signature is
# present. Fail-open: any error -> treat as a normal camp name (keep).
# --------------------------------------------------------------------------

# Org-ish tokens: if any of these appears in a name, it carries organizational
# vocabulary and is very unlikely to be a bare person name.
_ORG_WORD_RE = re.compile(
    r'\b(camp|camps|academy|school|center|centre|club|program|programs|'
    r'league|studio|gym|gymnastics|dance|arts?|day|country|jcc|ymca| y|'
    r'synagogue|temple|church|scouts?|troop|foundation|council|association|'
    r'college|university|institute|conservatory|athletics?|sports?|'
    r'swim|soccer|baseball|basketball|hockey|tennis|lacrosse|theater|theatre|'
    r'music|nature|adventure|adventures|wilderness|ranch|farm|lake|woods?|'
    r'summer|winter|spring|fall|kids?|youth|children|community|jewish|'
    r'montessori|preschool|nursery|elementary|middle|high|prep|preparatory)\b',
    re.I)

# The " at Org" / " of Org" / " | Org" / " - Org" separators between a person
# name and the org they belong to.
_PERSON_ORG_SPLIT_RE = re.compile(
    r'\s+(?:at|from|of|with|@)\s+|\s*[|–—\-/]\s*', re.I)

# A single "First Last" token pair: two (or three) capitalized alphabetic words,
# optionally with a middle initial. Surnames may carry an internal capital
# ('DeLuca', "O'Brien", 'McKay') or a hyphen ('Smith-Jones'). Anchored whole.
_NAME_WORD = r"[A-Z][A-Za-z'’]*(?:-[A-Z][A-Za-z'’]*)?"
_PERSON_NAME_RE = re.compile(
    rf"^{_NAME_WORD}(?:\s+[A-Z]\.?)?\s+{_NAME_WORD}$")

# "First & First Last" / "First and First Last" (two people sharing a surname).
_TWO_PEOPLE_RE = re.compile(
    rf"^{_NAME_WORD}\s+(?:&|and)\s+{_NAME_WORD}\s+{_NAME_WORD}$",
    re.I)


# A compact set of common US given names. A two-word "First Last" is only
# confidently a PERSON (vs a two-word proper-noun org like 'Chelsea Piers' or
# 'Willow Grove') when the FIRST word is a recognizable given name OR the surname
# carries a person-name signature (internal capital / apostrophe / hyphen, e.g.
# 'DeLuca', "O'Brien", 'Smith-Jones'). This keeps two-word org names safe.
_COMMON_GIVEN_NAMES = frozenset({
    'aaron', 'adam', 'alan', 'alex', 'alexa', 'alexis', 'alice', 'alison',
    'allison', 'amanda', 'amy', 'andrea', 'andrew', 'angela', 'ann', 'anna',
    'anne', 'anthony', 'ariel', 'ashley', 'barbara', 'becky', 'ben', 'beth',
    'brian', 'bruce', 'caitlin', 'carol', 'carolyn', 'catherine', 'chris',
    'christina', 'christine', 'christopher', 'claire', 'dan', 'dana', 'daniel',
    'danielle', 'david', 'deborah', 'debra', 'diana', 'diane', 'donna',
    'dorothy', 'edward', 'elaine', 'eleanor', 'elizabeth', 'ellen', 'emily',
    'emma', 'eric', 'erik', 'erica', 'erin', 'evan', 'frank', 'gary', 'george',
    'gina', 'grace', 'greg', 'hannah', 'heather', 'helen', 'henry', 'jack',
    'jacob', 'james', 'jamie', 'jane', 'janet', 'jason', 'jeff', 'jeffrey',
    'jen', 'jenn', 'jennifer', 'jeremy', 'jessica', 'jill', 'jim', 'joan',
    'joanne', 'jodi', 'jody', 'joe', 'john', 'jonathan', 'jordan', 'joseph',
    'josh', 'joshua', 'joyce', 'judith', 'judy', 'julia', 'julie', 'justin',
    'karen', 'karyn', 'katherine', 'kathleen', 'kathy', 'katie', 'kayla',
    'keith', 'kelly', 'ken', 'kevin', 'kim', 'kimberly', 'kyle', 'laura',
    'lauren', 'layla', 'leslie', 'linda', 'lisa', 'lucia', 'marc', 'marcia',
    'margaret', 'maria', 'marie', 'mark', 'mary', 'matt', 'matthew', 'megan',
    'meg', 'melissa', 'michael', 'michelle', 'mike', 'miriam', 'mitchell',
    'nancy', 'nathan', 'neha', 'nicholas', 'nicole', 'noah', 'pamela', 'patricia',
    'patrick', 'paul', 'peter', 'philip', 'rachel', 'rebecca', 'richard',
    'robert', 'robin', 'ronald', 'rose', 'ruth', 'ryan', 'sabrina', 'sam',
    'samantha', 'samuel', 'sandra', 'sara', 'sarah', 'scott', 'sean', 'sharon',
    'shirley', 'stephanie', 'stephen', 'steve', 'steven', 'susan', 'tara',
    'teresa', 'thomas', 'tim', 'timothy', 'tina', 'tom', 'tracy', 'victoria',
    'vincent', 'virginia', 'walter', 'wayne', 'wendy', 'william', 'zachary',
})


def _is_given_name(word: str) -> bool:
    return re.sub(r"[^A-Za-z]", '', word or '').lower() in _COMMON_GIVEN_NAMES


def _looks_like_person_name(text: str) -> bool:
    """True when `text` (a single chunk, already org-stripped) reads as a bare
    human name and carries NO organizational vocabulary.

    CONSERVATIVE by design (validated against prod detected_camps, 2026-07-10):
    the FIRST word must be a recognized common given name. That is the one signal
    that reliably separates a person ('Layla DeLuca', 'Amy Green') from a
    two-word proper-noun ORG ('Chelsea Piers', 'LaurelSouth HealthCenter',
    'JustMelt MedSpa', 'Forms & Flows Administrator') — orgs rarely LEAD with a
    given name. We do NOT infer a person from surname shape alone (that misfired
    on 'HealthCenter'/'MedSpa'). Worst case we KEEP a person-named row (which the
    render-side source verification in FIX 1 already neutralizes); we never nuke
    a real org."""
    t = (text or '').strip().strip('"').strip()
    if not t:
        return False
    if _ORG_WORD_RE.search(t):
        return False
    m2 = _TWO_PEOPLE_RE.match(t)
    if m2:
        # 'First & First Last' — both leading tokens must be given names, so
        # 'Forms & Flows Administrator' (org) is NOT a person.
        toks = re.split(r'\s+(?:&|and)\s+', t, maxsplit=1, flags=re.I)
        left = toks[0].split()[0] if toks and toks[0].split() else ''
        right = toks[1].split()[0] if len(toks) > 1 and toks[1].split() else ''
        return _is_given_name(left) and _is_given_name(right)
    if not _PERSON_NAME_RE.match(t):
        return False
    return _is_given_name(t.split()[0])


_JOB_ROLE_RE = re.compile(
    r'(?i)\b(?:camp\s+)?(?:director|coordinator|coach|teacher|principal|'
    r'counselor|administrator|instructor)\b')

_PERSON_ROLE_TITLE_PREFIX_RE = re.compile(
    r'^(?:CAMP:\s*)?'
    r'([A-Z][A-Za-z\'’-]+(?:\s+[A-Z][A-Za-z\'’.]+){1,3})'
    r',\s*(?:Camp\s+)?(?:Director|Coordinator|Coach|Teacher|Principal|'
    r'Counselor|Administrator|Instructor)\s*:\s*',
    re.I)


def display_name_is_person_role(name: str) -> bool:
    """True when a sender display is a person plus a job title.

    Meg 2026-08-25: 'CAMP: Molly Davis, Camp Director' was treated as an
    org because it contains the word camp, then glued onto Chelsea Piers
    soccer. A human's job title is not a program name.
    """
    t = (name or '').strip().strip('"')
    t = re.sub(r'(?i)^(?:CAMP|FROM)\s*:\s*', '', t).strip()
    if ',' not in t:
        return False
    who, role = t.split(',', 1)
    who, role = who.strip(), role.strip()
    if not who or not role or not _JOB_ROLE_RE.search(role):
        return False
    words = who.split()
    if len(words) < 2 or len(words) > 4:
        return False
    if not all(re.match(r"^[A-Z][A-Za-z'’-]*$", w) for w in words):
        return False
    if re.search(r'(?i)\b(camp|school|academy|club|studio|gym)\b', who):
        return False
    return True


def strip_person_role_title_prefix(title: str) -> str:
    """Take 'CAMP: Molly Davis, Camp Director: soccer' down to soccer.
    Empty rest keeps the original so a row never goes blank."""
    t = (title or '').strip()
    m = _PERSON_ROLE_TITLE_PREFIX_RE.match(t)
    if not m:
        return title
    rest = t[m.end():].strip()
    return rest if rest else title


def normalize_person_named_camp(camp_name: str):
    """Return (action, value) for a detected-camp NAME:
      ('keep', camp_name)      -> not a person name; unchanged.
      ('normalize', org)       -> a person name attached to an ORG; use the org.
      ('dismiss', '')          -> a bare person name with no salvageable org.

    A camp NAME must be an org, never a human. 'Erik Landgren at ECFS' ->
    ('normalize', 'ECFS'); 'Camp Ramaquois | Leslie Collier' ->
    ('normalize', 'Camp Ramaquois'); 'Layla DeLuca' -> ('dismiss', '').
    Real camp names ('Ramapo Country Day Camp') keep unchanged. Fail-open."""
    try:
        raw = (camp_name or '').strip().strip('"').strip()
        if not raw:
            return ('keep', camp_name)
        # If the whole name already carries org vocabulary AND is not a
        # 'person at org' / 'org | person' composite, it's a normal camp name.
        parts = [p.strip() for p in _PERSON_ORG_SPLIT_RE.split(raw) if p.strip()]
        if len(parts) >= 2:
            # A composite ('Erik Landgren at ECFS', 'Camp X | Leslie Collier').
            # The org is the side that ISN'T a person. Prefer the non-person
            # part; an acronym org ('ECFS') carries no org-word but is still the
            # org because the other side is a clear person name.
            person_parts = [p for p in parts if _looks_like_person_name(p)]
            non_person = [p for p in parts if not _looks_like_person_name(p)]
            if person_parts and non_person:
                # Prefer a part that carries explicit org vocabulary; else the
                # first non-person part (an acronym / proper-noun org).
                for p in non_person:
                    if _ORG_WORD_RE.search(p):
                        return ('normalize', p)
                return ('normalize', non_person[0])
            # composite but no clear person/org split -> leave alone.
            return ('keep', camp_name)
        # Single chunk. A bare person name with no org vocabulary -> dismiss.
        if _looks_like_person_name(raw):
            return ('dismiss', '')
        return ('keep', camp_name)
    except Exception:
        return ('keep', camp_name)


def _domain_of(sender: str) -> str:
    """Lower-cased domain from a (possibly display-formatted) sender header."""
    s = (sender or '').lower()
    if '<' in s and '>' in s:
        try:
            s = s.split('<', 1)[1].rsplit('>', 1)[0]
        except Exception:
            pass
    m = re.search(r'@([a-z0-9.\-]+)', s)
    return m.group(1).rstrip('.>') if m else ''


def _display_name_of(sender: str) -> str:
    """The human display name from a sender header ('Ramapo Camp <a@b.com>' ->
    'Ramapo Camp'). '' when the sender is a bare address."""
    s = (sender or '').strip()
    if '<' in s:
        nm = s.split('<', 1)[0].strip().strip('"').strip()
        return nm
    return ''


def _registration_root(domain: str) -> str:
    """The last two labels of a domain ('office.mail.campminder.com' ->
    'campminder.com'), for platform-root matching."""
    parts = (domain or '').split('.')
    return '.'.join(parts[-2:]) if len(parts) >= 2 else domain


def _is_camp_platform(domain: str) -> bool:
    try:
        from attribution_rules import _CAMP_PLATFORM_ROOTS
        return _registration_root(domain) in _CAMP_PLATFORM_ROOTS
    except Exception:
        return False


def _domain_contains_camp(domain: str) -> bool:
    # 'camp' anywhere in the domain, excluding 'campaign'/'campus'.
    return bool(re.search(r'camp(?!aign|us)', domain or ''))


_DISPLAY_CAMP_RE = re.compile(r'\b(day\s*camp|sleep-?away|camp(?!aign|us)\w*)\b', re.I)


# The detector's two IDENTITY signals — the sender IS a camp. Distinct from its
# content signals, which carry the word 'camp' on every row.
_CAMP_IDENTITY_SIGNAL_RE = re.compile(
    r"'camp' in sender (?:domain|display name)", re.I)


def _display_has_camp(names) -> bool:
    """True if any sender DISPLAY NAME for the domain carries a camp token
    ('Spring Lake Day Camp'). The Spring Lake fix (2026-06-26): a camp whose
    DOMAIN has no 'camp' token (sldc.com) but whose display name announces it is
    a camp must still establish camp identity. Excludes 'campaign'/'campus'."""
    for nm in (names or []):
        if nm and _DISPLAY_CAMP_RE.search(nm):
            return True
    return False


def is_unmistakable_camp(domain: str, camp_name: str = '',
                         signals: str = '') -> bool:
    """True when a detected-camp row carries POSITIVE evidence of a real camp,
    and therefore must never be soft-dismissed by a hygiene sweep.

    Incident 2026-07-24: a hygiene sweep on 2026-07-11 soft-dismissed 13 rows
    including campmohawk.com, campwalden-ny.com, camptaconic.com, camptlc.com
    and sldc.com (Spring Lake, 20 emails). Those families then had their camp
    mail filtered as noise for two weeks — the founder's report. The sweep was
    not entirely wrong (validuscap.com, 109 mails, is no camp), so the guard
    keys on EVIDENCE rather than on "not obviously junk":
      - a camp token in the domain (campmohawk.com), or a known camp platform
      - camp vocabulary in the stored name ('Timber Lake Camp')
      - camp evidence in the stored detection signals — this is what saves a
        camp whose domain hides it (sldc.com, signals "'camp' in sender display
        name"), the Spring Lake shape.
    Deterministic; fail-SAFE (error -> True = protect the row)."""
    try:
        dom = (domain or '').lower().strip().rstrip('.>')
        if dom and (_domain_contains_camp(dom) or _is_camp_platform(dom)):
            return True
        if _DISPLAY_CAMP_RE.search(camp_name or ''):
            return True
        # SIGNALS: only the two IDENTITY signals count ("'camp' in sender
        # domain" / "'camp' in sender display name"). The detector's other
        # labels ("N camp-logistics mails", "enrollment language: tuition")
        # contain the word 'camp' for EVERY row, camp or not — matching those
        # would protect a finance firm (validuscap.com, 109 mails). Caught by
        # dry-running the restore before executing it.
        return bool(_CAMP_IDENTITY_SIGNAL_RE.search(signals or ''))
    except Exception:
        return True


def is_camp_row_keepable(domain: str, camp_name: str = '',
                        signals: str = '') -> bool:
    """Should a detected-camp row exist under CURRENT rules? Used by the sweeps
    (never dismiss a keepable row) and by the restore repair (only bring back
    keepable rows). Requires POSITIVE camp evidence and a domain that is not
    denylisted, so genuine junk — a personal inbox, a commerce domain, a
    person-named row with no camp signal — stays out. Fail-CLOSED for the
    restore direction (error -> False = leave dismissed)."""
    try:
        if is_camp_detection_denylisted(domain):
            return False
        return is_unmistakable_camp(domain, camp_name, signals)
    except Exception:
        return False


def _clean_camp_name(display: str, domain: str) -> str:
    """Best-effort human camp name. Prefer the sender display name; else derive
    from the domain (strip the platform/TLD, title-case)."""
    nm = (display or '').strip()
    # Reject generic platform display names so the name is the actual camp.
    if nm and nm.lower() not in (
            'camp', 'no-reply', 'noreply', 'info', 'admin', 'support'):
        return nm
    # Derive from domain: drop the registration root if it's a known platform,
    # else use the first label.
    if _is_camp_platform(domain):
        # mail.campminder.com -> the camp name isn't in the domain; fall back to
        # the platform-stripped first meaningful label or the display name.
        first = (domain.split('.') or [''])[0]
        first = re.sub(r'^(mail|email|e|news|info|app|my)$', '', first)
        base = first or _registration_root(domain).split('.')[0]
    else:
        base = (domain.split('.') or [''])[0]
    base = base.replace('-', ' ').replace('_', ' ').strip()
    return base.title() if base else domain


def detect_camps_for_user(
        db, user_id: str,
        llm_call: Optional[Callable[[str, List[str], List[str]], bool]] = None,
) -> List[DetectedCamp]:
    """Detect the camp(s) a family is ENROLLED in from their scanner-seen mail.

    Reads db.get_scanner_seen_mail(user_id) -> [{gmail_id, sender, subject,
    (date)}] (captured OR dropped — both processed_emails and capture_log). Folds
    by sender domain, scores each candidate, and returns the ones clearing
    DETECTED_THRESHOLD as DetectedCamp records.

    llm_call (optional): a cheap confirmer with signature
    (domain, camp_names, subjects) -> bool ("is this a camp this family's child
    is enrolled in?"). Called once per surviving candidate. FAIL-OPEN — if it
    raises, the heuristic candidate is kept. Only a clean False drops it.

    Pure: no persistence, no Gmail. Detection is the only thing happening here.
    """
    try:
        rows = db.get_scanner_seen_mail(user_id) or []
    except Exception as e:
        print(f"[camp_detection] get_scanner_seen_mail failed for {user_id}: {e}")
        return []

    # Fold by sender domain. Per domain, track: display names seen, subjects,
    # whether any STRONG enrollment signal appeared, count of distinct
    # camp-signal mails, count of mails that are pure-marketing (promo, no
    # strong signal), first/last seen, total mail count.
    by_domain: Dict[str, Dict] = {}
    for r in rows:
        sender = r.get('sender') or ''
        subject = r.get('subject') or ''
        domain = _domain_of(sender)
        if not domain:
            continue
        d = by_domain.setdefault(domain, {
            'names': [], 'subjects': [], 'strong': False,
            'camp_signal_mails': 0, 'promo_mails': 0, 'count': 0,
            'first_seen': None, 'last_seen': None, 'strong_terms': set(),
        })
        d['count'] += 1
        nm = _display_name_of(sender)
        if nm and nm not in d['names']:
            d['names'].append(nm)
        if subject:
            d['subjects'].append(subject)
        seen_at = r.get('date') or r.get('processed_at') or r.get('created_at')
        if seen_at:
            if d['first_seen'] is None or seen_at < d['first_seen']:
                d['first_seen'] = seen_at
            if d['last_seen'] is None or seen_at > d['last_seen']:
                d['last_seen'] = seen_at

        strong_m = _STRONG_ENROLLMENT_RE.findall(subject)
        if strong_m:
            d['strong'] = True
            for t in strong_m:
                d['strong_terms'].add(t.strip().lower())
        is_promo = bool(_PROMO_RE.search(subject)) and not strong_m
        if is_promo:
            d['promo_mails'] += 1
        if _CAMP_SIGNAL_RE.search(subject):
            d['camp_signal_mails'] += 1

    out: List[DetectedCamp] = []
    for domain, d in by_domain.items():
        # FIX 4: a personal inbox / consumer-commerce store / marketing domain is
        # never a camp — drop it before scoring so it can't register.
        if is_camp_detection_denylisted(domain):
            continue
        is_platform = _is_camp_platform(domain)
        has_camp_domain = _domain_contains_camp(domain)
        # Spring Lake fix: a display name like 'Spring Lake Day Camp' on a
        # camp-token-free domain (sldc.com) also establishes camp identity.
        has_camp_display = _display_has_camp(d['names'])

        # ENROLLMENT-GRADE evidence gate (the false-positive guard):
        #   keep a candidate only if there's a STRONG enrollment signal OR
        #   >= 2 distinct camp-signal mails. A lone promo blast has neither.
        has_strong = d['strong']
        enough_signal_mails = d['camp_signal_mails'] >= 2
        if not (has_strong or enough_signal_mails):
            continue

        # If ALL the camp-signal mails are actually promo blasts and there's no
        # strong enrollment signal, this is a marketing sender, not an enrolled
        # camp — veto. (Two "20% off camp gear" blasts must not register.)
        non_promo_signal = d['camp_signal_mails'] - d['promo_mails']
        if not has_strong and non_promo_signal < 2:
            continue

        # A candidate also needs SOME camp identity: a camp-platform sender, a
        # 'camp' domain, a camp-token display name, or strong enrollment
        # language. Otherwise a school / sports / generic sender with two
        # "session/schedule/forms" mails would masquerade as a camp.
        if not (is_platform or has_camp_domain or has_camp_display or has_strong):
            continue

        # --- confidence ---
        if is_platform:
            conf = 0.55
        elif has_camp_domain:
            conf = 0.50
        elif has_camp_display:
            # a self-declared 'Day Camp' display name is decent identity, just
            # shy of a 'camp' domain (display names are user-spoofable).
            conf = 0.45
        else:
            conf = 0.35
        if has_strong:
            conf += 0.15
        if d['camp_signal_mails'] >= 2:
            conf += 0.10
            conf += min(0.15, 0.05 * (d['camp_signal_mails'] - 2))
        conf = max(0.0, min(0.99, conf))

        if conf < DETECTED_THRESHOLD:
            continue

        signals: List[str] = []
        if is_platform:
            signals.append(f'camp-platform sender ({_registration_root(domain)})')
        if has_camp_domain:
            signals.append("'camp' in sender domain")
        if has_camp_display and not has_camp_domain:
            signals.append("'camp' in sender display name")
        if has_strong:
            signals.append('enrollment language: ' + ', '.join(
                sorted(d['strong_terms'])[:4]))
        if d['camp_signal_mails'] >= 2:
            signals.append(f"{d['camp_signal_mails']} camp-logistics mails")

        camp_name = _clean_camp_name(d['names'][0] if d['names'] else '', domain)

        # PERSON-NAMED CAMP HYGIENE (2026-07-10): a camp NAME must be an org, not
        # a human. 'Erik Landgren at ECFS' -> 'ECFS'. For a bare person display
        # ('Erik Landgren') we still keep the camp — the domain ALREADY cleared
        # the camp-identity gate above (platform / 'camp' domain / camp display /
        # strong enrollment), so the camp is real; we just can't name it from the
        # person. Derive the name from the DOMAIN instead of storing the human.
        # The render path never fabricates the name either (FIX 1 source-verify).
        try:
            action, value = normalize_person_named_camp(camp_name)
            if action == 'normalize' and value:
                camp_name = value
            elif action == 'dismiss':
                camp_name = _clean_camp_name('', domain)
        except Exception:
            pass

        candidate = DetectedCamp(
            domain=domain,
            camp_name=camp_name,
            confidence=round(conf, 3),
            signals=signals,
            first_seen=d['first_seen'],
            last_seen=d['last_seen'],
            email_count=d['count'],
        )

        # Optional AI confirm. Fail-open: only a clean False drops the candidate.
        if llm_call is not None:
            try:
                ok = llm_call(domain, d['names'], d['subjects'][:8])
                if ok is False:
                    continue
            except Exception as e:
                print(f"[camp_detection] llm confirm failed (fail-open) "
                      f"{domain}: {e}")

        out.append(candidate)

    out.sort(key=lambda c: -c.confidence)
    return out


def detect_and_persist_for_user(db, user_id: str, llm_call=None) -> int:
    """Run detection and upsert every detected camp into detected_camps.

    Returns the number of camps persisted. Idempotent: re-running refreshes
    each row (upsert by user+domain) without duplicating. Never deletes a
    dismissed row — a dismissed camp stays dismissed (the upsert below preserves
    dismissed_at). Called periodically from the digest run / a sweep so the
    scanner's force-include tier reads fresh domains. Fail-soft.
    """
    detected = detect_camps_for_user(db, user_id, llm_call=llm_call)
    n = 0
    for c in detected:
        try:
            db.upsert_detected_camp(
                user_id, c.domain,
                camp_name=c.camp_name,
                confidence=c.confidence,
                email_count=c.email_count,
                signals='; '.join(c.signals),
                first_seen=c.first_seen,
                last_seen=c.last_seen,
            )
            n += 1
        except Exception as e:
            print(f"[camp_detection] upsert failed for {user_id}/{c.domain}: {e}")
    return n


def build_default_llm_confirm(client, model: str = None):
    """Build a cheap yes/no AI confirmer bound to an Anthropic client. Returns a
    callable (domain, names, subjects) -> bool. The CALLER decides whether to
    pass it to detect_camps_for_user. Fail-open is the detection function's
    contract, so a raise here is fine. Returns None if no client."""
    if client is None:
        return None

    def _confirm(domain, names, subjects):
        name_hint = (names or [''])[0]
        subj_lines = '\n'.join(f'- {s[:120]}' for s in (subjects or [])[:8])
        prompt = (
            "You are checking whether a sender is a CAMP that a family's child "
            "is ENROLLED in (not a one-off promotional/marketing email).\n\n"
            f"Sender domain: {domain}\n"
            f"Sender name: {name_hint}\n"
            f"Recent subject lines:\n{subj_lines}\n\n"
            "Answer with exactly YES or NO. YES only if this looks like a camp "
            "the family is enrolled in (welcome/forms/schedule/bus/your camper). "
            "NO if it's a store, a sale, or a generic newsletter."
        )
        try:
            resp = client.messages.create(
                model=model or DEFAULT_MODEL,
                max_tokens=5,
                messages=[{'role': 'user', 'content': prompt}],
            )
            text = ''.join(
                getattr(b, 'text', '') for b in resp.content).strip().upper()
            return text.startswith('Y')
        except Exception as e:
            print(f"[camp_detection] AI confirm error (fail-open) {domain}: {e}")
            raise

    return _confirm
