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


def _display_has_camp(names) -> bool:
    """True if any sender DISPLAY NAME for the domain carries a camp token
    ('Spring Lake Day Camp'). The Spring Lake fix (2026-06-26): a camp whose
    DOMAIN has no 'camp' token (sldc.com) but whose display name announces it is
    a camp must still establish camp identity. Excludes 'campaign'/'campus'."""
    for nm in (names or []):
        if nm and _DISPLAY_CAMP_RE.search(nm):
            return True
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
                model=model or 'claude-sonnet-4-6',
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
