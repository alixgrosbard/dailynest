"""family_filters.py — Family-noise guard.

Cuts the parent's-own-life / cultural-institution / promo noise that lands in
the digest as "Family"-attributed rows (no specific kid), which bloats busy
inboxes past Gmail's clip. Mirrors the (kept, filtered) contract of
date_sanity.apply_out_of_season_guard and grade_utils.apply_grade_mismatch_guard
so the existing recoverable "We hid the following items" footer renders the
drops (caller marks them hidden with reason 'family_noise' — NOT
'marketing_sender', so they stay recoverable).

HYBRID, bias-to-keep:
  1. HARD-KEEP fences (no LLM): all-school titles + clearly-kid activity_types
     + kid-age-targeted titles. Protects every legit kid row before the LLM.
  2. DETERMINISTIC DROP (no LLM): is_marketing_sender(sender). High precision.
  3. LLM keep/drop ONLY on the residue the fences can't resolve (museum/cultural
     .org newsletters, the parent's own adult/social rows). Bias to KEEP.

Only Family/Both/Unknown-attributed items are ever candidates — a kid-attributed
row already passed kid-routing; that IS the keep signal, never re-judged here.
Fail-open everywhere: any error keeps the item.
"""

import os
import re
from typing import List, Dict, Optional, Tuple, Callable

from attribution_rules import is_all_school_title, is_marketing_domain_strict

# activity_type values that are unambiguously about a child → hard-keep, never
# sent to the LLM. The ambiguous ones (admin, fundraising, commerce, other,
# other_social) fall through to the LLM residue, never to a deterministic drop —
# a mis-tagged kid event must not be axed on a coarse type alone.
_KID_KEEP_ACTIVITY_TYPES = {
    # 'medical' removed (tightening, 2026-06-01): a Family-attributed medical
    # item is usually the PARENT's own ("Psychopharm class") — let the LLM judge.
    'school', 'sports', 'arts', 'academic',
    'kid_party', 'camp', 'religious',
}

# "Ages 8+", "(Ages 11-14)", "grades K-2", "K–5" → a kid-age-targeted program.
# Kept by the fence (a film/class explicitly for a kid age-band is kid-relevant);
# the grade-mismatch guard already filters wrong-grade ones upstream.
_AGE_TARGET_RE = re.compile(
    r'\bages?\s*\d|\bgrades?\s*[k\d]|\b(?:pre-?k|kindergarten|toddler|infant)\b',
    re.IGNORECASE,
)

# High-precision PROMO / loyalty-marketing language in a title. Catches retail
# brands that send a real kid event AND a flood of promo blasts (Chuck E Cheese:
# "$.99 Cotton Candy PERK", "Bonus Ticket Week", "Double Gameplay", "deal ends")
# WITHOUT touching a real party CONFIRM ("Emma's Birthday Party, Sat 2pm" has
# none of these tokens). Deliberately narrow — loyalty "PERK", BOGO/sitewide/
# "% off"/"$X off", "deal ends", "(ticket) bonus", "double gameplay", the CEC
# "VIP Member"/"Bring a Friend Day" promos. Does NOT match "ticket sales",
# "VIP Reading Night", or a bare price, to keep false-positives near zero.
_PROMO_TITLE_RE = re.compile(
    r'\bperks?\b'
    r'|\bbogo\b|\bsitewide\b'
    r'|\b\d{1,3}\s*%\s*off\b'
    r'|\$\s?\d+\s*off\b'
    r'|\bdeal ends\b'
    r'|\bbonus tickets?\b|\btickets? bonus\b'
    r'|\bdouble gameplay\b'
    r'|\bvip member\b|\bbring a friend day\b',
    re.IGNORECASE,
)

# High-precision REGISTRATION / BOOKING-marketing language in a title. These are
# enrollment-window adverts and "now booking" sales blasts that get extracted as
# events (spot-check: "Registration Opens at 5:00pm", "Now Booking ... Camp").
# Deliberately narrow so a REAL enrollment window survives: it requires either a
# promotional booking verb ("now booking", "enroll now", "book your spot",
# "spots filling") OR the countdown framing "registration opens at <clock>".
# It does NOT match a bare "... Registration Opens" / "Fall Registration" /
# "Registration Deadline", which are real logistics the founder surfaces (and
# all-school titles are kept one step earlier regardless). Runs at 4b alongside
# _PROMO_TITLE_RE — after the age + all-school keeps, before the camp fence — so
# a promo MIS-tagged activity_type='camp' still drops.
_REGISTRATION_PROMO_RE = re.compile(
    r'\bnow booking\b'
    r'|\b(?:book|reserve|save|grab|claim)\s+your\s+(?:spot|seat|place)\b'
    r'|\b(?:enroll|register|sign[\s-]?up|book)\s+(?:now|today)\b'
    r'|\bspots?\s+(?:are\s+)?(?:filling|going\s+fast|limited|available|still\s+available)\b'
    r'|\blimited\s+spots?\b'
    r'|\bregistration\s+opens?\s+at\s+\d',
    re.IGNORECASE,
)

# ---- Entertainment-festival marketing (defect 2, 2026-06-11) ---------------
# "Camp Flog Gnaw Carnival" — a music festival — rode the scanner's camp
# force-include tier ("Camp" in the sender) into FIVE kid rows (Day-2 event,
# advance-sale passes, hotel package, waitlist, SMS sign-up). The tell is
# ticketing/festival vocabulary with ZERO school/kid context. Two distinct
# signal TYPES are required (a school "Spring Carnival" or a pool-passes
# reminder has one at most), and any kid/school-context token vetoes the
# match — a real day camp's "Carnival Day" email always carries
# campers/drop-off/counselor language.
_FESTIVAL_SIGNAL_RES = (
    re.compile(r'\bfestival\b', re.IGNORECASE),
    re.compile(r'\bcarnival\b', re.IGNORECASE),
    re.compile(r'\bline-?up\b', re.IGNORECASE),
    re.compile(r'\b(?:pre-?sale|advance\s+sale)\b', re.IGNORECASE),
    re.compile(r'\bpasses\b', re.IGNORECASE),
    re.compile(r'\bgeneral\s+admission\b', re.IGNORECASE),
    re.compile(r'\bvip\b', re.IGNORECASE),
    re.compile(r'\bsold\s*out\b|\bsell\s+out\b', re.IGNORECASE),
    re.compile(r'\bwait-?list\b', re.IGNORECASE),
    re.compile(r'\bhotel\s+package\b', re.IGNORECASE),
    re.compile(r'\bheadliners?\b', re.IGNORECASE),
)
_KID_SCHOOL_CONTEXT_RE = re.compile(
    r'\bcampers?\b|\bschool\b|\bgrades?\s*[k\d]|\bclassroom\b|\bteachers?\b'
    r'|\bcounselors?\b|\bbunk\b|\bcabin\b|\bpacking\s+list\b'
    r'|\bpermission\s+slip\b|\bdrop-?off\b|\bpick-?up\b|\bpta\b'
    r'|\byour\s+(?:child|kid|son|daughter|camper)\b|\bafter-?school\b'
    r'|\bstudents?\b|\bauditorium\b|\brecess\b',
    re.IGNORECASE,
)


def festival_signal_count(text: str) -> int:
    """How many DISTINCT festival/ticketing signal types appear in `text`."""
    t = str(text or '')
    if not t:
        return 0
    return sum(1 for rx in _FESTIVAL_SIGNAL_RES if rx.search(t))


def is_entertainment_festival_noise(*texts) -> bool:
    """True when entertainment-festival marketing signals DOMINATE the
    combined texts (title + description + source subject/sender as
    available): >= 2 distinct signal types AND no kid/school context.
    High-precision by construction; a single weak token never matches."""
    combined = ' '.join(str(t) for t in texts if t and isinstance(t, str))
    if not combined.strip():
        return False
    if festival_signal_count(combined) < 2:
        return False
    return not _KID_SCHOOL_CONTEXT_RE.search(combined)


# Building / mailroom PACKAGE-PICKUP notices (BuildingLink-style): "Pick up
# FedEx/Amazon packages from building lobby ... (Tracking: O0000056158)". Pure
# household logistics, not a kid/school/camp event. Require BOTH a retrieve-verb
# adjacent to 'package/parcel' AND a delivery corroborator (carrier / tracking /
# lobby / front desk / mailroom), so 'Camp Vega luggage pickup', 'Cupcake
# pickup', 'welcome package from the front office' all fail one test and survive.
_PKG_PICKUP_VERB_RE = re.compile(
    r'(?:pick[\s-]?up|pickup|retrieve|collect)\b[^.?!\n]{0,80}?\b(?:package|parcel)s?\b',
    re.IGNORECASE)
_PKG_PICKUP_CORROB_RE = re.compile(
    r'\b(?:fedex|usps|ups|dhl|ontrac|amazon|laundry)\b|\btracking\b|\b[A-Za-z]\d{8,}\b'
    r'|\b(?:building\s+)?lobby\b|\bfront\s+desk\b|\bmail\s?room\b|\bpackage\s+room\b'
    r'|\bconcierge\b',
    re.IGNORECASE)

def is_package_pickup_noise(text: str) -> bool:
    """A building/mailroom package-pickup notice (retrieve-verb next to
    package/parcel AND a delivery corroborator). High-precision; 'Camp Vega
    luggage pickup' / 'welcome packet' / 'pick up Addie from camp' don't match."""
    t = text or ''
    return bool(_PKG_PICKUP_VERB_RE.search(t) and _PKG_PICKUP_CORROB_RE.search(t))


# ---- Legal / terms-of-service boilerplate (2026-06-12, jpkafenbaum) --------
# A SchoolDoc "profile incomplete" email carried DocNetwork's FULL terms of
# service, and the parser extracted 14 legal clauses as same-day parental
# to-dos ("Send written notice to opt out of the arbitration agreement...",
# "Abide by all copyright notices, trademark rules..."). Legal/ToS text is
# NEVER a thing a parent does for their kid. High-precision by construction:
# >= 1 STRONG signal (vocabulary that only exists inside contract text) or
# >= 2 WEAK signals (contract-flavored but individually too common to act on).
# Conservative on purpose — "Sign the permission slip and review the
# field-trip policy", "Update your contact information in Magnus Health" and
# "Complete Julian's SchoolDoc profile" must never match.
_LEGAL_STRONG_RES = (
    # Arbitration clauses ("opt out of the arbitration agreement").
    re.compile(r'\barbitration\b', re.IGNORECASE),
    # Copyright dispute policy / copyright notices as the task object.
    re.compile(r'\bcopyright\b', re.IGNORECASE),
    # The contract itself as the object: terms of service / terms and
    # conditions. ("the terms of the bus contract" stays lowercase-generic
    # and does NOT match.)
    re.compile(r'\bterms\s+(?:of\s+(?:service|use)|and\s+conditions)\b',
               re.IGNORECASE),
    # Privacy policy as the object of the task.
    re.compile(r'\bprivacy\s+policy\b', re.IGNORECASE),
    # ToS defined terms that never appear in real school/camp tasks.
    re.compile(r'\buser\s+submissions?\b', re.IGNORECASE),
    re.compile(r'\bcompany\s+user\s+id\b', re.IGNORECASE),
    re.compile(r'\btrademark\s+rules?\b', re.IGNORECASE),
    # Vendor legal/privacy contact instructions ("Contact DocNetwork at
    # legal@docnetwork.org...", "Contact privacy@docnetwork.org if...").
    re.compile(r'\b(?:legal|privacy)@[\w.-]+', re.IGNORECASE),
    # Carrier rates/charges consultation ("Consult with your wireless
    # carrier to determine what rates, charges, fees, or costs...").
    re.compile(r'\bwireless\s+carrier\b[^.?!\n]{0,80}\b(?:rates?|charges?|fees?|costs?)\b',
               re.IGNORECASE),
)
# support@ is only a legal-boilerplate tell next to vendor ACCOUNT language
# ("Contact support@docnetwork.org immediately if you deleted your account").
_LEGAL_SUPPORT_RE = re.compile(r'\bsupport@[\w.-]+', re.IGNORECASE)
_LEGAL_ACCOUNT_CTX_RE = re.compile(
    r'\baccounts?\b|\bpasswords?\b|\blog[\s-]?in\b|\bsubscriptions?\b',
    re.IGNORECASE)
_LEGAL_WEAK_RES = (
    # "the Services" as a capital-S defined term (case-sensitive on purpose:
    # a synagogue's "join us for services" must not count).
    re.compile(r'\bthe\s+Services\b'),
    # "...agree to the Terms on your behalf" phrasing (capital-T Terms).
    re.compile(r'\bthe\s+Terms\b'),
    re.compile(r'\bon\s+your\s+behalf\b', re.IGNORECASE),
    # Account-registration-accuracy clause phrasing.
    re.compile(r'\baccount\s+registration\s+information\b', re.IGNORECASE),
    # "...for whom you provide a wireless phone number has consented".
    re.compile(r'\bwireless\s+(?:phone\s+)?numbers?\b', re.IGNORECASE),
    # Third-party-website disclaimer phrasing.
    re.compile(r'\bthird[\s-]?party\s+(?:web)?sites?\b', re.IGNORECASE),
)


def is_legal_boilerplate_task(text) -> bool:
    """True when `text` (a to-do/task/event title) is a legal / terms-of-
    service clause extracted as if it were a parental task. >= 1 strong
    signal or >= 2 distinct weak signals. Pure + deterministic."""
    t = str(text or '')
    if not t.strip():
        return False
    for rx in _LEGAL_STRONG_RES:
        if rx.search(t):
            return True
    if _LEGAL_SUPPORT_RE.search(t) and _LEGAL_ACCOUNT_CTX_RE.search(t):
        return True
    weak = sum(1 for rx in _LEGAL_WEAK_RES if rx.search(t))
    return weak >= 2


def apply_legal_boilerplate_guard(
    items: Optional[List[Dict]],
    item_kind: str = 'action',
) -> Tuple[List[Dict], List[Dict]]:
    """Split items into (kept, filtered) on is_legal_boilerplate_task over
    the display text. Mirrors the (kept, filtered) contract of
    apply_family_noise_guard so callers persist the drops RECOVERABLY
    (hidden_reason='legal_boilerplate' -> the Hidden footer). Deterministic
    only — no LLM — and applies regardless of kid attribution (the SchoolDoc
    clauses were kid-attributed). Already-hidden rows are kept (caller owns
    them). Fail-open: any per-item error keeps the item."""
    items = items or []
    kept: List[Dict] = []
    filtered: List[Dict] = []
    for it in items:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        try:
            if (not it.get('hidden_at')
                    and not it.get('user_unhidden_at')  # explicit recovery wins
                    and is_legal_boilerplate_task(_title_of(it, item_kind))):
                it['_filter_reason'] = 'legal_boilerplate'
                filtered.append(it)
                continue
        except Exception:
            pass
        kept.append(it)
    return kept, filtered


_FAMILY_KIDS = ('', 'family', 'both', 'unknown')

# Pinned to the parser's model family (CLAUDE.md). Classification, not generation.
_MODEL = 'claude-sonnet-4-6'


def _title_of(item: Dict, item_kind: str) -> str:
    return str(item.get('title') or item.get('task') or item.get('item') or '').strip()


def _is_family_attributed(item: Dict) -> bool:
    kid = str(item.get('child') or item.get('child_name') or '').strip().lower()
    return kid in _FAMILY_KIDS


# Commercial/cultural broadcasters the founder has decided to ALWAYS drop (not
# cluster): an adult tournament circuit, a retail brand's store-event blasts.
# Substring-matched on the sender. The age-fence runs FIRST, so a genuinely kid
# event from one of these (Continental's "Under Age 13 Championship") survives —
# only the adult / non-kid items drop.
_COMMERCIAL_BROADCASTER_SENDERS = ('continentalchess', 'americangirl')


def deterministic_verdict(item: Dict, item_kind: str) -> str:
    """'keep' (fence), 'drop' (high-precision noise), or 'unsure' (needs LLM).
    Pure + side-effect-free so it's unit-testable without the model."""
    title = _title_of(item, item_kind)
    if not title:
        return 'keep'  # nothing to judge → don't drop
    sender = item.get('source_sender') or item.get('sender') or ''
    # 1. Marketing-platform sender → drop, regardless of the activity tag. (A
    #    'kid_party'-tagged Chuck E Cheese PROMO must drop, not be fence-kept.)
    #    STRICT check (explicit known-marketing only): the broad subdomain-prefix
    #    heuristic was re-dropping real camp/school/studio blasts on .com bulk-
    #    mail subdomains (email.steveandkate.com) that the scanner now lets
    #    through — a second silent loss (audit Finding P0 #1).
    if is_marketing_domain_strict(sender):
        return 'drop'
    # 2. Kid-age-targeted → KEEP first, so a youth/under-age event survives even
    #    from a broadcaster we otherwise drop ("Under Age 13 Championship").
    if _AGE_TARGET_RE.search(title):
        return 'keep'
    # 3. Founder-flagged commercial/cultural broadcaster → drop (adult tournament
    #    circuit, retail-brand store events).
    _snd_l = sender.lower()
    if any(p in _snd_l for p in _COMMERCIAL_BROADCASTER_SENDERS):
        return 'drop'
    # 4. HARD-KEEP fences
    if is_all_school_title(title):
        return 'keep'
    # 4b. High-precision PROMO-LANGUAGE title → drop. Runs AFTER the age-fence +
    #     all-school keep (so a kid age-targeted / school-wide item is never lost
    #     here) and BEFORE the kid activity_type fence (so a promo MIS-tagged
    #     'kid_party' still drops). A real party CONFIRM has no promo tokens →
    #     it falls through and survives.
    if _PROMO_TITLE_RE.search(title) or _REGISTRATION_PROMO_RE.search(title):
        return 'drop'
    # 4c. Building/mailroom package-pickup notice → drop (retrieve-verb adjacent
    #     to package AND a delivery corroborator both required → high precision,
    #     recoverable via the Hidden footer). Runs after the age/all-school keeps.
    if is_package_pickup_noise(title):
        return 'drop'
    # 4d. Camp-SENDER hard-keep (Fix #2, 2026-06-04): a row from a verified camp /
    #     activity-platform sender is kid-relevant even when activity_type was
    #     stored NULL. Live: Meg's Camp Takajo Family rows (stored activity_type
    #     =None) were falling through to the residue LLM, which is prompted to drop
    #     "vague fragments" — silently losing real camp milestones. Keyed on the
    #     trustworthy SENDER, never the bidirectionally-corrupted column. Runs AFTER
    #     the marketing/promo/package drops above, so a camp PROMO blast still drops;
    #     only genuine camp content is fence-kept.
    try:
        from link_fetcher import _looks_like_camp
        from activity_normalize import is_camp_title
        # Pass the item TITLE (not '') so camp language in the title ("New Camper
        # Orientation") is seen — _looks_like_camp's _CAMP_RE matches camper(s).
        # Previously '' discarded it and the orientation was dropped as adult noise.
        if _looks_like_camp(sender, title, '') or is_camp_title(title):
            return 'keep'
    except Exception:
        pass
    at = str(item.get('activity_type') or '').strip().lower()
    if at in _KID_KEEP_ACTIVITY_TYPES:
        return 'keep'
    # 5. Everything else is ambiguous → LLM.
    return 'unsure'


def _classify_residue_llm(residue: List[Dict], item_kind: str) -> Dict[int, bool]:
    """Return {index_in_residue: keep_bool}. Bias to KEEP. Fail-open: on ANY
    error (no key, API failure, parse mismatch) returns keep=True for all."""
    keep_all = {i: True for i in range(len(residue))}
    if not residue:
        return {}
    api_key = os.environ.get('ANTHROPIC_API_KEY')
    if not api_key:
        return keep_all
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)
        lines = []
        for i, it in enumerate(residue):
            t = _title_of(it, item_kind)[:140]
            at = str(it.get('activity_type') or '').strip().lower() or '?'
            snd = str(it.get('source_sender') or it.get('sender') or '')[:60]
            lines.append(f"{i}. title={t!r} type={at} sender={snd!r}")
        prompt = (
            "You are tightening a parent's school/kid digest — it has too much non-kid junk. "
            "For EACH numbered item decide KEEP or DROP.\n"
            "KEEP only items clearly about the CHILD's life: their school, classes, camps, kid "
            "sports/arts/activities, playdates, kid parties, child medical/care, and school "
            "logistics (dismissals, last day, picture day, supply lists, conferences).\n"
            "DROP: the PARENT's own adult life (adult classes like 'Psychopharm class', "
            "fitness/yoga/bootcamp/'wine down', happy hours/mixers, fundraisers/galas, work or "
            "planning meetings); cultural-institution events for a general audience "
            "(museum / gallery / concert / bookstore / library programs, festivals); adult or "
            "'open' tournament CIRCUITS (a chess 'Open'/championship series for a general/adult "
            "field — but KEEP a kids'/youth/under-age event); retail-brand store events & parties "
            "(store craft/painting/tea 'parties' that are really marketing); promotions "
            "and membership/loyalty notices; and vague, uninformative fragments that are not a "
            "concrete dated child event (e.g. 'First week', 'Cupcake pickup', 'Final session', "
            "'Term 2 starts', 'Full season', 'Program A').\n"
            "When unsure: KEEP a concrete, specific child event; DROP an adult-sounding, generic, "
            "or vague item.\n\n"
            + "\n".join(lines)
            + "\n\nReply with ONLY one line per item in the form '<index>:<keep|drop>', nothing else."
        )
        resp = client.messages.create(
            model=_MODEL, max_tokens=600, temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        text = ''.join(getattr(b, 'text', '') for b in resp.content)
        verdicts = dict(keep_all)
        seen = 0
        for m in re.finditer(r'(\d+)\s*:\s*(keep|drop)', text, re.IGNORECASE):
            idx = int(m.group(1))
            if 0 <= idx < len(residue):
                verdicts[idx] = (m.group(2).lower() == 'keep')
                seen += 1
        # Defensive: if the model answered for almost nothing, distrust it → keep all.
        if seen < max(1, len(residue) // 2):
            print(f"[family-noise] LLM answered {seen}/{len(residue)} — distrusting, keeping all")
            return keep_all
        return verdicts
    except Exception as e:
        print(f"[family-noise] LLM classify failed (keeping all): {e}")
        return keep_all


def apply_family_noise_guard(
    items: Optional[List[Dict]],
    item_kind: str = 'event',
    use_llm: bool = True,
    _llm: Optional[Callable] = None,
) -> Tuple[List[Dict], List[Dict]]:
    """Split items into (kept, filtered). Filtered items get
    it['_filter_reason']='family_noise'. Only Family-attributed items are
    candidates; kid-attributed items are always kept. Items already marked
    hidden (hidden_at set) are kept here (caller handles them) so the LLM never
    re-classifies an already-decided row. Fail-open."""
    items = items or []
    kept: List[Dict] = []
    candidates: List[Dict] = []  # Family items needing a verdict
    deterministic_drops: List[Dict] = []
    for it in items:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        # Entertainment-festival marketing (defect 2) hides REGARDLESS of kid
        # attribution — "Camp Flog Gnaw" rows were kid-attributed, and the
        # signal test is high-precision (>= 2 distinct ticketing signals,
        # zero kid/school context). Recoverable like every family_noise drop.
        if not it.get('hidden_at') and is_entertainment_festival_noise(
                _title_of(it, item_kind),
                it.get('description') if isinstance(it.get('description'), str) else '',
                it.get('source_subject') or it.get('source_subject_full') or '',
        ):
            it['_filter_reason'] = 'family_noise'
            deterministic_drops.append(it)
            continue
        # kid-attributed OR already-hidden → not our business here. (Grouping
        # now runs AFTER this filter, on survivors, so there's no group-survivor
        # to exempt here — the noise drop happens first, then clustering.)
        if not _is_family_attributed(it) or it.get('hidden_at'):
            kept.append(it)
            continue
        v = deterministic_verdict(it, item_kind)
        if v == 'keep':
            kept.append(it)
        elif v == 'drop':
            it['_filter_reason'] = 'family_noise'
            deterministic_drops.append(it)
        else:
            candidates.append(it)

    filtered = list(deterministic_drops)
    if candidates:
        classify = _llm if _llm is not None else (_classify_residue_llm if use_llm else None)
        if classify is None:
            kept.extend(candidates)  # no LLM → keep the ambiguous residue (bias-keep)
        else:
            verdicts = classify(candidates, item_kind)
            for i, it in enumerate(candidates):
                if verdicts.get(i, True):
                    kept.append(it)
                else:
                    it['_filter_reason'] = 'family_noise'
                    filtered.append(it)
    return kept, filtered
