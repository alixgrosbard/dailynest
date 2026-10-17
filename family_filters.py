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
from todo_promotion import strip_action_deadline
import llm_client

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


# Adult life that currently wears a kid pill and therefore skips the
# Family-only immunity gate (Meg rooftop-on-Eddie, Becky webinar-on-Millie,
# Temple adult catalog on Millie). Same shape as festival: positive
# evidence, runs regardless of attribution. Kid yoga / 5th birthday do
# not match.
_ADULT_LIFE_RES = (
    re.compile(r'\brooftop\s+bar\b', re.IGNORECASE),
    re.compile(r'\bbar\s*&\s*grille\b', re.IGNORECASE),
    re.compile(r'\bthe\s+washington\s+post\b', re.IGNORECASE),
    re.compile(r'\bmorgan\s+stanley\b.{0,60}\bwebinar\b', re.IGNORECASE),
    re.compile(r'\bwebinar\b.{0,60}\bmorgan\s+stanley\b', re.IGNORECASE),
    re.compile(r'\bwebinar\s+wednesday\b', re.IGNORECASE),
    re.compile(r'\b(?:[2-9]\d)(?:st|nd|rd|th)\s+birthday\b', re.IGNORECASE),
    re.compile(r'\byoga\s+for\s+everybody\b', re.IGNORECASE),
    re.compile(r'\bmah[\s-]?jongg?\b', re.IGNORECASE),
    re.compile(r'\bcanasta\b', re.IGNORECASE),
    re.compile(r"\bwalk\s*['’]?n\s*talk\b", re.IGNORECASE),
    re.compile(r'\bgrandparent\s+circle\b', re.IGNORECASE),
    re.compile(r"\bwomen['’]?s\s+shelter\b", re.IGNORECASE),
    # --- 2026-08-14 manual-QA additions (founder directive: adult events,
    #     prescriptions and other non-kid content are ALL out of the digest,
    #     even when mislabeled with a kid pill). Every pattern below is
    #     anchored to a shape found in real customer items that night and
    #     verified against a real-kid-title battery (Parents Night Out, a
    #     "5th Birthday Party", Kids Bowl Free passes never match). ---
    # Pharmacy prescription PICKUPS ("Pick up Thomas's prescriptions at
    # Walgreens (Bupropion XL 150mg...)"). Founder call 2026-08-14: gone -
    # a medication list does not belong in an email digest co-parents and
    # nannies can receive. ANCHORED to the pharmacy-pickup shape on purpose:
    # the first cut used bare \bprescriptions?\b and the fleet sweep caught
    # REAL kid items ("Send Myla's prescription medication to Ramapo Camp
    # Office", Magnus Health "Prescription Medication Form" school forms) -
    # camp/school medication LOGISTICS are kid content and must never match.
    re.compile(r'\b(?:pick\s*up|pickup|ready|refill)\b.{0,50}\bprescriptions?\b', re.IGNORECASE),
    re.compile(r'\bprescriptions?\b.{0,50}\b(?:walgreens|cvs|rite\s*aid|pharmacy|ready\s+for\s+pick\s*up)\b', re.IGNORECASE),
    re.compile(r'\brx\b.{0,20}\b(?:refill|ready|pickup|pick up)\b', re.IGNORECASE),
    re.compile(r'\brefill\b.{0,30}\b(?:pharmacy|walgreens|cvs|rite aid)\b', re.IGNORECASE),
    # Women's / men's adult programming ("Women's Singles Boot Camp" was
    # labeled with three kids' names; "First Women Joshua Bible Study" sat
    # on a 5-year-old).
    re.compile(r"\bwomen['’]?s?\b.{0,30}\b(?:singles|doubles|auxiliary|boot\s*camp)\b", re.IGNORECASE),
    re.compile(r"\bwomen['’]?s?\b.{0,30}\bbible\s+study\b", re.IGNORECASE),
    re.compile(r"\bmen['’]?s\s+(?:league|night|golf|bible\s+study)\b", re.IGNORECASE),
    # Adult social shapes.
    re.compile(r'\bcocktails?\b', re.IGNORECASE),
    re.compile(r'\bgala\b', re.IGNORECASE),
    re.compile(r'\bwine\s+(?:tasting|night|club|dinner)\b', re.IGNORECASE),
    re.compile(r'\bhappy\s+hour\b', re.IGNORECASE),
    re.compile(r'\badults?[\s-]only\b', re.IGNORECASE),
    re.compile(r'\b21\+', re.IGNORECASE),
    re.compile(r'\b(?:[2-9]\d)(?:st|nd|rd|th)\s+anniversary\s+party\b', re.IGNORECASE),
)

# Vendor catalogs that the camp-title KEEP fence currently protects
# (NORY looks like camp, so Family-attributed NORY weeks stay). Hide
# only when the household roster does not name that vendor.
_VENDOR_CATALOG_MARKERS = (
    (re.compile(r'\bnory\b', re.IGNORECASE), 'nory'),
)


def _household_enrollment_blob(children) -> str:
    parts = []
    for c in children or []:
        if not isinstance(c, dict):
            continue
        for k in ('camp', 'camps', 'activities', 'keywords'):
            v = c.get(k)
            if v:
                parts.append(str(v).lower())
    return ' '.join(parts)


def is_adult_life_noise(*texts) -> bool:
    """True when the words are the parent's own adult life, with no
    kid-age birthday / kid-yoga ambiguity. High-precision; one token
    never matches a real school row."""
    combined = ' '.join(str(t) for t in texts if t and isinstance(t, str))
    if not combined.strip():
        return False
    return any(rx.search(combined) for rx in _ADULT_LIFE_RES)


def is_unenrolled_vendor_catalog(title: str, children) -> bool:
    """True when the title names a known vendor catalog AND no roster
    kid lists that vendor. No children → False (fail-open)."""
    if not children:
        return False
    t = str(title or '')
    if not t.strip():
        return False
    blob = _household_enrollment_blob(children)
    for rx, token in _VENDOR_CATALOG_MARKERS:
        if rx.search(t) and token not in blob:
            return True
    return False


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


# ---- Conditional / fine-print boilerplate (FIX 4, 2026-07-11, juliegessin) --
# A payment-receipt email's escape-clause FINE PRINT was minted as a dated
# parental task: "To cancel or stop a scheduled auto-debit payment, contact BBTM
# at (888) 868-8828 no later than three business days before the scheduled
# payment date" — Levi pill, dated Jul 15. That is not an obligation; it is a
# CONDITIONAL ("IF you want to cancel, THEN do X"). Only an AFFIRMATIVE
# obligation ("Cancel the reservation by Friday") is a real task. Deterministic
# backstop behind the parser prompt rule: a title/task that OPENS with a
# conditional trigger ("To cancel/stop/change X, ...", "If you wish to ...",
# "Should you need ...") whose object is an account/payment escape verb is
# fine print — hidden at birth, recoverably (reason 'boilerplate_fineprint').
#
# High-precision by construction (anchored at the START of the text): a real
# imperative obligation NEVER opens with "To <verb>, ..." / "If you" / "Should
# you". "Cancel the reservation by Friday" (imperative) and "Change into gym
# clothes before practice" (imperative, non-escape verb) both pass through.
_FINEPRINT_ESCAPE_VERB = (
    r'cancel|stop|change|modify|update|dispute|unsubscribe|'
    r'opt[\s-]?out|discontinue|terminate|remove|withdraw|decline'
)
_FINEPRINT_CONDITIONAL_RES = (
    # "To cancel/stop/change [a] ... payment/subscription/..., <do Y>" — the
    # infinitive "To <escape-verb>" opener followed (within the clause) by a
    # comma introducing the instruction. The comma is what marks it as the
    # protasis of a conditional rather than an imperative ("To cancel, call...").
    re.compile(
        r'^\s*to\s+(?:' + _FINEPRINT_ESCAPE_VERB + r')\b[^.?!\n]{0,120}?,',
        re.IGNORECASE),
    # "If you wish/want/need/would like to ...", "If you'd like to ..." — an
    # explicit hypothetical antecedent.
    re.compile(
        r'^\s*if\s+you(?:\'d|\s+would|\s+wish|\s+want|\s+need|\s+prefer|\s+do'
        r'|\s+ever|\s+choose|\s+no\s+longer)\b',
        re.IGNORECASE),
    # "Should you need/wish/want ..." — formal conditional inversion.
    re.compile(r'^\s*should\s+you\b', re.IGNORECASE),
    # Catalog / course-brochure OPTIONS. A single after-school catalog email
    # spawns one row per class option, each titled with the enrollment
    # condition ("If enrolling in YMCA Swim ...", "If your child takes art ...",
    # "For beginner classes ..."). These are choices in a menu, not
    # commitments — the kid isn't in all of them. Anchored at the start.
    # (Founder anchor 2026-07: source_email_id 19ea4e7d4afc0ddb minted 51 rows.)
    re.compile(r'^\s*if\s+enrolling\b', re.IGNORECASE),
    re.compile(r'^\s*if\s+your\s+child\b', re.IGNORECASE),
    re.compile(r'^\s*if\s+you\s+(?:choose|sign\s*up)\b', re.IGNORECASE),
    re.compile(r'^\s*for\s+.{0,30}?\bclasses\b', re.IGNORECASE),
)


def is_conditional_fineprint_task(text) -> bool:
    """True when `text` (a to-do/task/event title) is a CONDITIONAL escape-clause
    from fine print rather than an affirmative obligation. Anchored to the START
    of the text so an imperative ("Cancel the reservation by Friday") never
    matches. Pure + deterministic."""
    t = str(text or '')
    if not t.strip():
        return False
    for rx in _FINEPRINT_CONDITIONAL_RES:
        if rx.search(t):
            return True
    return False


def apply_conditional_fineprint_guard(
    items: Optional[List[Dict]],
    item_kind: str = 'action',
) -> Tuple[List[Dict], List[Dict]]:
    """Split items into (kept, filtered) on is_conditional_fineprint_task over
    the display text. Mirrors apply_legal_boilerplate_guard's contract so the
    caller persists drops RECOVERABLY (hidden_reason='boilerplate_fineprint' ->
    the Hidden footer). Deterministic only, applies regardless of kid
    attribution (the BBTM row was kid-attributed). Already-hidden / explicitly-
    recovered rows are kept. Fail-open: any per-item error keeps the item."""
    items = items or []
    kept: List[Dict] = []
    filtered: List[Dict] = []
    for it in items:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        try:
            if (not it.get('hidden_at')
                    and not it.get('user_unhidden_at')
                    # A row the CONDITIONAL_POLICY_DEMOTION pass already routed
                    # is not re-judged here: that pass is the generalization of
                    # this opener list, and it decides the destination (to-do vs
                    # hide) for the whole protasis class. The breadcrumb is only
                    # ever set by that pass, so with its flag OFF this condition
                    # is always True and the guard is byte-identical.
                    and not it.get('_conditional_policy_handled')
                    and is_conditional_fineprint_task(_title_of(it, item_kind))):
                it['_filter_reason'] = 'boilerplate_fineprint'
                filtered.append(it)
                continue
        except Exception:
            pass
        kept.append(it)
    return kept, filtered


# ---- CONDITIONAL POLICY CLAUSES (2026-08-02, founder-caught) ---------------
# The class: a conditional POLICY sentence lifted verbatim out of an email body
# and given a date it never had. Nine reached customers in 45 days:
#   "If no adult will be meeting the bus in the afternoon and your child will be
#    received by a doorman, appointed guardian, or allowed home unsupervised,
#    fill out and submit the Transportation Release Permission Form"
#                                                           -> dated 2027-05-01
#   "If your child needs medication administered at school, submit a written
#    authorization"                                         -> dated 2026-08-15
#   "If someone other than a parent/guardian will pick up your child, ..."
#   "If enrolled in Extended Day, bring required nap items: ..."
# September school mail is overwhelmingly this shape, so the class multiplies in
# exactly the month the product most needs to look right.
#
# WHY A GENERALIZATION, NOT A NEW RULE (Convergence Plan moratorium):
# is_conditional_fineprint_task above already polices this class — but through an
# ad-hoc list of OPENERS ("if you wish", "if your child", "if enrolling",
# "should you"). Measured against the ten real titles it catches four and misses
# six, and the six it misses are missed for no reason a person could state
# ("if you need" is on the list, "if you have" is not; "if enrolling" is on it,
# "if enrolled" is not). The discriminator here is GRAMMAR, not vocabulary: a
# sentence that OPENS with a conditional protasis closed by a comma is a
# conditional, whatever words fill it. That is the same mechanism with its list
# replaced by the principle the list was approximating.
#
# ONE DESTINATION: a to-do. NEVER a hide.
# The first cut of this pass had a second branch that HID conditionals whose
# apodosis was declarative, on the theory that a consequence with no instruction
# is pure reference. Three things killed it.
#   1. The founder pulled the bus row's full text out of prod and its apodosis is
#      "fill out and submit the Transportation Release Permission Form" — an
#      instruction, and a child-safety one. That left the branch with ZERO real
#      specimens out of ten, and an unexercised suppression path going into
#      September is exactly the thing that fires on a shape nobody anticipated.
#   2. The shapes it WOULD have fired on are ones a parent most needs:
#          "If it rains, the Field Day rain date is June 12."
#          "If school is closed Monday, the make-up day is January 15."
#      Declarative, dated, real school mail, and all suppressed. The signal
#      conflates "nothing for the parent to DO" with "nothing for the parent to
#      KNOW", and this product's job includes the second.
#   3. It could not even find the apodosis. The bus title contains a three-item
#      list, so the first comma lands mid-list and the branch was reading the
#      word "appointed" — a fragment of the protasis. See
#      conditional_policy_split's docstring.
# So: a conditional policy row is never an EVENT, and it is never hidden either.
# It becomes a to-do and keeps every word.
#
# NOT A DATE, EVER: a standing policy has no date of its own, so a conditional
# row's date is either invented or borrowed from an unrelated sentence. The date
# is kept only when it is literally grounded in the source email
# (date_provenance.date_in_source) — the same grounding test strip_guessed_dates
# uses. See apply_conditional_policy_demotion.

_COND_OPENER_RE = re.compile(
    r'^\s*(?:if\b'
    r'|should\s+you\b'
    r'|in\s+the\s+event\s+(?:of|that)\b'
    r'|in\s+case\s+(?:of|that)\b)',
    re.IGNORECASE)

# A protasis longer than this is not a protasis — the comma is punctuating a
# list or an appositive somewhere deep in a long sentence.
_COND_MAX_PROTASIS = 160


def conditional_policy_split(text):
    """``(opening_clause, remainder)`` when ``text`` OPENS with a conditional
    protasis and a comma follows it; ``(None, None)`` otherwise.

    Requiring the comma is what keeps this high-precision: a real event title
    ("Picture Day is August 15", "Back to School Night, September 4") cannot
    match because it does not open with a conditional.

    THE SPLIT POINT IS NOT A RELIABLE PROTASIS/APODOSIS BOUNDARY, and callers
    must not read it as one. The founder's own anchor row proves it:

        "If no adult will be meeting the bus in the afternoon and your child
         will be received by a doorman, appointed guardian, or allowed home
         unsupervised, fill out and submit the Transportation Release ..."

    The first comma lands inside a three-item list, so ``remainder`` opens with
    "appointed guardian" and the real apodosis ("fill out and submit ...") is
    three commas further on. Finding the true boundary needs a parser, not a
    ``find(',')``. This is the second reason the apodosis-classifying hide
    branch was deleted: quite apart from having no real specimens, on the
    anchor row it was classifying a fragment of the protasis. The one thing
    this function is used for is the boolean in is_conditional_policy_clause,
    which only needs the opener and the comma's existence.

    Pure; never raises."""
    try:
        t = str(text or '').strip()
        if not t or not _COND_OPENER_RE.match(t):
            return (None, None)
        comma = t.find(',')
        if comma < 0 or comma > _COND_MAX_PROTASIS:
            return (None, None)
        stop = re.search(r'[.?!;\n]', t)
        if stop is not None and stop.start() < comma:
            # The opener's sentence ended before any comma -> whatever the
            # opener was, it was not a protasis introducing an instruction.
            return (None, None)
        return (t[:comma].strip(), t[comma + 1:].strip())
    except Exception:
        return (None, None)


def is_conditional_policy_clause(text) -> bool:
    """True when ``text`` is a conditional policy clause, i.e. it opens with a
    protasis closed by a comma. Such a row is never an EVENT and never carries a
    date of its own.

    There is deliberately no second question here about whether the apodosis is
    an instruction. See the module comment above: the apodosis test had zero real
    specimens and the shapes it would have fired on ("If it rains, the Field Day
    rain date is June 12") are content a parent needs.

    Pure; never raises."""
    return conditional_policy_split(text)[0] is not None


def _cond_date_grounded(iso_date, email):
    """Is ``iso_date`` literally supported by this row's source email?

    Reuses date_provenance.date_in_source over subject+body — the SAME haystack
    and the SAME test strip_guessed_dates uses, so a conditional row's date is
    judged by the one date-grounding authority the pipeline already has. Returns
    True (keep the date) whenever we cannot reason: no date, no source email, or
    any error. Never invents a reason to drop."""
    d = (iso_date or '').strip()
    if not d:
        return True
    if not isinstance(email, dict):
        return True
    try:
        import date_provenance as _dp
        subject = email.get('subject') or ''
        body = subject + '\n' + (email.get('body') or email.get('snippet') or '')
        return bool(_dp.date_in_source(d, _dp.email_iso(email.get('date') or ''),
                                       body))
    except Exception:
        return True


def _cond_emails_by_id(emails):
    by_id = {}
    for em in (emails or []):
        if not isinstance(em, dict):
            continue
        gid = em.get('id') or em.get('gmail_id') or em.get('source_email_id')
        if gid:
            by_id[gid] = em
    return by_id


def _cond_source_email(row, by_id):
    gid = (row.get('source_email_id') or row.get('gmail_id') or '')
    return by_id.get(gid)


def apply_conditional_policy_demotion(parsed_data, emails=None):
    """The whole conditional-policy pass. Caller owns the flag.

    NOTHING IS EVER HIDDEN HERE. The pass has exactly one destination, and the
    only thing a row can lose is a date the source email does not support. That
    is deliberate and it is the second design of this function — see the module
    comment for the hide branch that was removed and why.

    EVENTS whose title is a conditional policy clause stop being events: the row
    is REPLACED by an action_item (``parent_actionable=1``) carrying the same
    text, kid and source. It keeps its date as the to-do's deadline ONLY when
    that date is grounded in the source email; an invented date is dropped.

    ACTION ITEMS / ITEMS TO BRING of the same shape keep their text (they are
    already to-dos, not calendar rows) but lose an UNGROUNDED deadline. That is
    what stops the class coming back: todo_promotion.promote_dated_todos_to_events
    mints an event from any dated to-do, and date_provenance.strip_guessed_dates
    explicitly SKIPS ``_promoted_from_todo`` rows on the assumption that "a to-do
    promoted to an event takes its date from a real deadline" — an assumption
    nothing anywhere validates, because strip_guessed_dates only ever walks
    ``events``. A to-do with no deadline is never promoted.

    A stripped row is also forced to ``parent_actionable=1``, and that is load
    bearing rather than cosmetic: a DATED action renders in the digest's dated
    sections whatever its parent_actionable value, but an UNDATED one renders
    only if todo_promotion.on_your_list_member passes it, which requires
    ``parent_actionable == '1'``. Without this the deadline strip would delete
    every parent_actionable=0 conditional from the digest outright — accidental
    suppression through a side door, in a pass whose whole promise is that it
    suppresses nothing. todo_promotion.admin_residue_veto still applies to that
    surface, and a row it vetoes still lives in the timeline.

    Mutates ``parsed_data`` in place. Returns ``(demoted, deadlines_stripped)``.
    Fully fail-open: any error leaves ``parsed_data`` untouched, returns zeros."""
    try:
        if not isinstance(parsed_data, dict):
            return (0, 0)
        by_id = _cond_emails_by_id(emails)
        demoted = stripped = 0

        # --- events -> to-dos ---------------------------------------------
        events = parsed_data.get('events')
        if isinstance(events, list) and events:
            kept_events = []
            new_actions = []
            for ev in events:
                if not isinstance(ev, dict):
                    kept_events.append(ev)
                    continue
                try:
                    if ev.get('hidden_at') or ev.get('user_unhidden_at'):
                        kept_events.append(ev)
                        continue
                    if not is_conditional_policy_clause(_title_of(ev, 'event')):
                        kept_events.append(ev)
                        continue
                    d = (ev.get('date') or '')[:10]
                    src = _cond_source_email(ev, by_id)
                    deadline = d if (d and _cond_date_grounded(d, src)) else ''
                    if d and not deadline:
                        stripped += 1
                    new_actions.append({
                        'task': (ev.get('title') or '').strip(),
                        'deadline': deadline,
                        'urgency': 'low',
                        'child': ev.get('child') or ev.get('child_name') or 'Family',
                        'description': ev.get('description') or '',
                        'gmail_id': ev.get('gmail_id') or ev.get('source_email_id') or '',
                        'source_subject': ev.get('source_subject', ''),
                        'source_subject_full': (ev.get('source_subject_full')
                                                or ev.get('source_subject', '')),
                        'source_sender': ev.get('source_sender', ''),
                        'thread_id': ev.get('thread_id', ''),
                        'activity_type': ev.get('activity_type'),
                        'parent_actionable': 1,
                        '_extracted_via': ev.get('_extracted_via'),
                        '_conditional_policy_handled': True,
                        '_demoted_from_event': True,
                    })
                    demoted += 1
                except Exception:
                    kept_events.append(ev)
            if new_actions:
                parsed_data['events'] = kept_events
                parsed_data.setdefault('action_items', []).extend(new_actions)

        # --- to-dos keep their text, lose an ungrounded deadline ----------
        for key, kind in (('action_items', 'action'), ('items_to_bring', 'action')):
            lst = parsed_data.get(key)
            if not (isinstance(lst, list) and lst):
                continue
            for it in lst:
                if not isinstance(it, dict):
                    continue
                try:
                    if it.get('_conditional_policy_handled'):
                        continue        # minted by this pass, already grounded
                    if not is_conditional_policy_clause(_title_of(it, kind)):
                        continue
                    it['_conditional_policy_handled'] = True
                    dl = (it.get('deadline') or '')[:10]
                    if not dl:
                        continue
                    if _cond_date_grounded(dl, _cond_source_email(it, by_id)):
                        continue
                    # ONE sanctioned in-memory strip. See the docstring and the
                    # invariant block in todo_promotion.py: an undated action
                    # needs parent_actionable==1 to render at all, so the null
                    # and the flag are a single operation, never two. Routed
                    # through the shared helper rather than open-coded so a
                    # later edit here cannot drop half of the pair.
                    strip_action_deadline(it, reason='conditional_policy')
                    it['_conditional_deadline_stripped'] = True
                    stripped += 1
                except Exception:
                    continue

        return (demoted, stripped)
    except Exception:
        return (0, 0)


# ---- CONTENT-LEVEL marketing/promo classifier (2026-06-21) -----------------
# The gap the sender denylists missed: an Artkive photo-print PROMO became a
# digest's subject + headline because a promo is a promo regardless of the
# sending DOMAIN. Sender-keyed checks (is_marketing_sender / is_marketing_domain
# _strict) only catch known bulk-mail infra; a retail upsell that arrives from a
# fresh/unknown domain (or rides an otherwise-legit-looking sender) sails past
# them. This judges the extracted ITEM's title+description directly.
#
# Two-tier, high-precision by construction (a single weak token never matches):
#   STRONG  -> any one fires (these phrases only live in promo copy):
#               "% off", "$X off", "free shipping", "use/promo code", "BOGO",
#               "buy one get one", "subscribe & save", "shop now/the sale",
#               "new arrivals", "treat yourself", "limited time", "ends
#               today/tonight", "act now", "while supplies last", "clearance",
#               "flash sale", order-photo/print-keepsake upsells (Artkive,
#               Minted, Shutterfly, Chatbooks, photo book / canvas print).
#   WEAK    -> >= 2 distinct (each individually too common to act on alone):
#               "sale", "deal", "save", "discount", "offer", "shop", "order
#               now", "% / $ figure", "exclusive", "coupon".
#
# SCHOOL-SENDER EXEMPTION (the false-positive guard the task demands): a "Book
# Fair", "Spirit Wear order", "Scholastic order form", "yearbook order", "fund
# -raiser", "bake sale" etc. from a .edu/.org SCHOOL sender is legit school
# commerce, NOT marketing — never flagged. The exemption is applied by the
# guard (which sees the sender), not the pure title test, so the title test
# stays a clean, sender-free unit.

_PROMO_KEEPSAKE_BRANDS = (
    'artkive', 'minted', 'shutterfly', 'chatbooks', 'shutter fly',
    'snapfish', 'mixbook', 'tinyprints', 'tiny prints',
)

_PROMO_CONTENT_STRONG_RE = re.compile(
    r'\b\d{1,3}\s*%\s*off\b'                       # "25% off", "25 % off"
    r'|\$\s?\d+(?:\.\d{1,2})?\s*off\b'             # "$10 off"
    r'|\bfree\s+ship(?:ping)?\b'
    r'|\b(?:use|with|enter|apply)\s+(?:promo\s+|coupon\s+|discount\s+)?code\b'
    r'|\bpromo\s+code\b|\bcoupon\s+code\b|\bdiscount\s+code\b'
    r'|\bbogo\b|\bbuy\s+one\s+get\s+one\b|\bbuy\s+one,?\s+get\b'
    r'|\bsubscribe\s*(?:&|and)\s*save\b'
    r'|\bshop\s+now\b|\bshop\s+the\s+\w+\b'        # "shop the sale", "shop the collection"
    r'|\bnew\s+arrivals\b'
    r'|\btreat\s+yourself\b'
    r'|\blimited[\s-]time\b'
    r'|\bends\s+(?:today|tonight|soon|midnight)\b'
    r'|\b(?:sale|offer|deal)\s+ends\b'
    r'|\bact\s+now\b'
    r'|\bwhile\s+supplies\s+last\b'
    r'|\bclearance\b'
    r'|\bflash\s+sale\b'
    r'|\bsitewide\b'
    r'|\blast\s+chance\s+to\s+(?:save|shop|buy|order)\b'
    r'|\b(?:save|get)\s+(?:up\s+to\s+)?\d{1,3}\s*%\b'   # "save 30%", "get up to 40%"
    r'|\bphoto\s+book\b|\bcanvas\s+print\b|\bcanvas\s+wrap\b'
    r'|\bturn\s+(?:your\s+)?kid\'?s?\s+\b.{0,30}?\bart(?:work)?\s+into\b'  # Artkive hook
    r'|\b' + r'\b|\b'.join(re.escape(b) for b in _PROMO_KEEPSAKE_BRANDS) + r'\b',
    re.IGNORECASE,
)

_PROMO_CONTENT_WEAK_RES = (
    re.compile(r'\bsale\b', re.IGNORECASE),
    re.compile(r'\bdeals?\b', re.IGNORECASE),
    re.compile(r'\bsave\b', re.IGNORECASE),
    re.compile(r'\bdiscounts?\b', re.IGNORECASE),
    re.compile(r'\boffers?\b', re.IGNORECASE),
    re.compile(r'\bshop\b', re.IGNORECASE),
    re.compile(r'\border\s+now\b', re.IGNORECASE),
    re.compile(r'\bexclusive\b', re.IGNORECASE),
    re.compile(r'\bcoupons?\b', re.IGNORECASE),
    re.compile(r'\bbest\s+(?:price|deal)\b', re.IGNORECASE),
    re.compile(r'\d{1,3}\s*%', re.IGNORECASE),       # a bare percentage figure
)

# School-commerce phrases that are LEGIT even though they look transactional.
# These survive the promo test (book fair, spirit wear, yearbook order, etc.).
# Used by the guard's school-sender exemption AND as a hard veto so a school
# sender's "Spirit Wear sale" never flags even if "sale" trips two weak hits.
_SCHOOL_COMMERCE_RE = re.compile(
    r'\bbook\s+fair\b'
    r'|\bscholastic\b'
    r'|\bspirit\s+wear\b|\bspiritwear\b'
    r'|\byearbook\b'
    r'|\bbake\s+sale\b'
    r'|\bfund[\s-]?rais(?:er|ing)\b'
    r'|\bpta\b|\bpto\b|\bptsa\b'
    r'|\bauction\b'
    r'|\bpicture\s+day\b|\bpicture\s+retake\b|\bphoto\s+day\b'
    r'|\blunch\s+order\b|\bhot\s+lunch\b'
    r'|\bschool\s+store\b'
    r'|\bbox\s+tops\b',
    re.IGNORECASE,
)


def _promo_text_of(item: Dict, item_kind: str) -> str:
    """Title + a short slice of the description, the surface the promo test
    reads. Description is included because the giveaway phrasing ("Use code
    SUMMER for 20% off") often lands in the body, not the terse title."""
    title = _title_of(item, item_kind)
    desc = item.get('description')
    desc = str(desc) if isinstance(desc, (str, int, float)) else ''
    return (title + '  ' + desc[:300]).strip()


def is_promotional_content(text) -> bool:
    """True when `text` (an extracted item's title, or title+description) reads
    as retail/marketing PROMO copy regardless of who sent it. High-precision:
    one STRONG signal, or >= 2 distinct WEAK signals. Pure + deterministic.

    NOTE: this is sender-blind on purpose. The school-sender exemption that
    keeps a legit "Book Fair" / "Spirit Wear order" alive lives in the guard
    (apply_marketing_content_guard), which has the sender. A bare title that
    is ITSELF clearly school commerce (book fair, yearbook order) is vetoed
    here too, so even a sender-less call stays conservative."""
    t = str(text or '')
    if not t.strip():
        return False
    # Hard veto: explicit school-commerce language is never "marketing".
    if _SCHOOL_COMMERCE_RE.search(t):
        return False
    if _PROMO_CONTENT_STRONG_RE.search(t):
        return True
    weak = sum(1 for rx in _PROMO_CONTENT_WEAK_RES if rx.search(t))
    return weak >= 2


# ---------------------------------------------------------------------------
# SOLICITATION GATE (2026-08-03, flag SOLICITATION_GATE_ENABLED, default OFF)
#
# THE RULE, one sentence: an item is solicitation when its IMPERATIVE ASK is
# for the SENDER'S benefit -- becoming a customer, an audience, a reviewer or a
# referrer -- rather than an obligation the family already owes.
#
# Founder directive this is built under: "to-dos are less important than
# events; we should filter to-dos tighter, but events need to be perfect." So
# the gate is ACTION-ITEM ONLY (see apply_marketing_content_guard) and inert on
# events by construction, not by luck.
#
# WHY NOT the obvious alternatives (measured on 62 hand-labeled JUNK / 100 REAL
# action items, not argued):
#   - "no child is the subject": 61% recall but 40% FALSE POSITIVES. Forty of
#     the 100 real obligations name no child at all, because bring-items and
#     reply-owed items are written bare ("Swimsuit", "Small snack bag",
#     "Confirm appointment time with Acorn to Oak"). Rejected outright.
#   - optionality markers ("if interested", "consider"): 13% recall, 6% FP.
#     Real school mail is full of conditional obligations. Too weak, too
#     dangerous.
# What IS computable offline is the surface form of the ask: its verb family.
# That is what the two families below encode.
#
# HEAD-ANCHORED, and this is load-bearing rather than cosmetic. Only the
# IMPERATIVE CLAUSE is matched -- the text up to the first ',' '(' ';' ':'
# em/en dash or ' - '. The ask is the leading clause; the tail is context.
# Anchor specimen: "Confirm appointment time with Acorn to Oak for Monday Aug
# 10 after 2:00 PM (or Aug 6 at 11:00 AM) to book the free consultation with
# Dr. Naramor" is a REAL obligation whose TAIL says "free consultation".
# Un-anchored it is a false positive; head-anchored it is not. Pinned in
# tests/test_solicitation_gate.py.
_SOLICIT_HEAD_SPLIT_RE = re.compile(r'[,(;:—–]|\s-\s')


def _solicitation_head(text) -> str:
    """The imperative clause: `text` up to its first clause boundary."""
    t = str(text or '').strip()
    m = _SOLICIT_HEAD_SPLIT_RE.search(t)
    return (t[:m.start()] if m else t).strip()


# Family A -- SOLICITED ENGAGEMENT. The ask is to become the sender's audience,
# reviewer, referrer or app-installer.
_SOLICIT_ENGAGEMENT_RE = re.compile(
    r'\brefer\s+a\s+friend\b'
    r'|\breferral\s+(?:link|program|code)\b'
    r'|\bshare\s+your\s+(?:unique\s+)?referral\b'
    r'|\bleave\s+a\s+(?:google|yelp|\w+\s+)?review\b'
    r'|\brate\s+your\b'
    r'|\bstar\s+rating\b'
    r'|\breview\s+title\b'
    r'|\bdownload\s+the\s+(?:free\s+)?[\w\'&.-]+(?:\s+[\w\'&.-]+)?\s+app\b'
    r'|\bdownload\s+(?:the\s+)?(?:free\s+)?\w+\s+age\s+calculator\b'
    r'|\bsubscribe\s+to\b'
    r'|\bsign\s+up\s+to\s+receive\b'
    r'|\bemail\s+preference\s+center\b'
    r'|\bverify\s+your\s+account\b'
    r'|\bone[-\s]question\s+survey\b'
    r'|\bspread\s+the\s+word\b',
    re.IGNORECASE,
)

# Family B -- PROSPECTING OFFER. The ask is to sample or buy a service the
# family does not currently use (the free intro, the party booking, the quiz
# that ends in a product recommendation).
_SOLICIT_OFFER_RE = re.compile(
    r'\bbook\s+a\s+(?:kids?\s+|children\'?s?\s+)?birthday\s+party\b'
    r'|\bprivate\s+(?:gym|venue|studio|party)\s+rental\b'
    r'|\bfree\s+(?:intro|trial|consult|consultation|class|session|demo)\b'
    r'|\btry\s+a\s+free\b'
    r'|\bintro(?:ductory)?\s+class\b'
    r'|\bno\s+commitment\b'
    r'|\btake\s+the\s+[\w\'&.-]+\s+quiz\b'
    r'|\bage\s+calculator\b'
    r'|\bbook\s+a\s+free\b',
    re.IGNORECASE,
)


def is_solicitation_content(text) -> bool:
    """True when the item's IMPERATIVE ASK exists for the SENDER'S benefit --
    customer, audience, reviewer, referrer -- rather than being an obligation
    the family already owes. Pure, deterministic, sender-blind (the sender
    exemptions live in the guard, same split as is_promotional_content).

    Deliberately SEPARATE from is_promotional_content rather than folded into
    it: that predicate has three callers, one of them smart_scanner's
    _is_camp_shaped_marketing, and widening a shared predicate to reach the
    scanner is not what this gate is for."""
    head = _solicitation_head(text)
    if not head:
        return False
    return bool(_SOLICIT_ENGAGEMENT_RE.search(head)
                or _SOLICIT_OFFER_RE.search(head))


def solicitation_gate_enabled() -> bool:
    """Read at call time so a Render env flip takes effect on the next digest
    with no redeploy. Default OFF; OFF is byte-identical."""
    return (os.environ.get('SOLICITATION_GATE_ENABLED', '')
            .strip().lower() in ('1', 'true', 'yes', 'on'))


# CLINICAL / PATIENT-PORTAL senders. A false-positive NARROWING of the existing
# school exemption, not a new filter: it only ever KEEPS. Required by the
# measurement -- a pediatric patient portal's "Download the healow app ...
# connect to the practice using code CJBICA" is Family A by surface form and a
# real obligation in fact. Matched against the whole sender string (display
# name + address) because the giveaway is as often the display name.
_CLINICAL_SENDER_RE = re.compile(
    r'patient\s*portal|patientportal'
    r'|\bhealow\b|\beclinical\w*|\bmychart\b|\bathenahealth\b|\bfollowmyhealth\b'
    r'|\bpediatric\w*|\bmedical\b|\bmedicine\b|\bhealth\b|\bhealthcare\b'
    r'|\bclinic\b|\bclinical\b|\bdental\b|\bdentistry\b|\borthodont\w*'
    r'|\ballerg\w*|\bhospital\b|\bphysicians?\b',
    re.IGNORECASE,
)


def _exempt_as_trusted_institution(sender) -> bool:
    """KEEP-only companion to _exempt_as_school for the solicitation gate:
    clinical / patient-portal senders, plus the PTO/PTA vocabulary already
    owned by _SCHOOL_COMMERCE_RE when it appears in the SENDER (a school PTO's
    "Subscribe to Mustang News" is a real class-list announcement, and its
    Constant Contact domain earns no .edu/.org exemption). Reusing the existing
    constant keeps the rule count flat. Applied ONLY to items the gate alone
    flagged, so with the flag off nothing changes."""
    s = str(sender or '')
    if not s.strip():
        return False
    return bool(_CLINICAL_SENDER_RE.search(s) or _SCHOOL_COMMERCE_RE.search(s))


def _is_school_sender(sender) -> bool:
    """True for a plausible SCHOOL/non-profit sender (.edu or .org domain) that
    is NOT itself a known bulk-mail marketing domain. Used to exempt legit
    school commerce (book fair, spirit wear) from the content promo guard."""
    s = str(sender or '').lower()
    m = re.search(r'@([a-z0-9.\-]+)', s)
    if not m:
        return False
    domain = m.group(1).rstrip('.>')
    if not (domain.endswith('.edu') or domain.endswith('.org')):
        return False
    # A .org that's a known marketing domain (pjlibrary.org, brooklynkids.org,
    # mailgun.org, ...) is NOT a school — don't let it earn the exemption.
    try:
        from attribution_rules import is_marketing_sender, is_marketing_domain_strict
        if is_marketing_domain_strict(s) or is_marketing_sender(s):
            return False
    except Exception:
        pass
    return True


def _exempt_as_school(sender, item, item_kind, school_senders, school_names) -> bool:
    """True when a flagged item is legit school/activity commerce that must be
    KEPT. Keys on the FAMILY'S registered context (founder fix 2026-06-22 — most
    schools are .com, so a TLD check misses them): a registered watched SENDER,
    or a distinctive token of a registered SCHOOL NAME appearing in the sender /
    title / org. The .edu/.org heuristic stays as an additional fallback. Every
    branch biases to KEEP — over-hiding a real school email is the failure mode
    this fixes."""
    s = str(sender or '').lower()
    for pat in (school_senders or ()):
        p = str(pat or '').strip().lower()
        if p and p in s:
            return True
    if school_names:
        try:
            from attribution_rules import distinctive_tokens
        except Exception:
            distinctive_tokens = None
        if distinctive_tokens:
            text = (s + ' ' + _promo_text_of(item, item_kind)).lower()
            for name in school_names:
                for tok in distinctive_tokens(name):
                    if len(tok) >= 4 and tok in text:
                        return True
    return _is_school_sender(sender)


def apply_marketing_content_guard(
    items: Optional[List[Dict]],
    item_kind: str = 'event',
    school_senders: Optional[List[str]] = None,
    school_names: Optional[List[str]] = None,
) -> Tuple[List[Dict], List[Dict]]:
    """Split items into (kept, filtered) on is_promotional_content over the
    item's title+description — the CONTENT-level promo guard that catches a
    promo regardless of its sending domain (the Artkive gap). Mirrors the
    (kept, filtered) contract of apply_legal_boilerplate_guard so callers
    persist drops RECOVERABLY (hidden_reason='marketing_content' -> the Hidden
    footer). Deterministic only (no LLM), applies regardless of kid attribution
    (Artkive rode in kid-attributed).

    SCHOOL-SENDER EXEMPTION: a flagged item from a .edu/.org school sender is
    KEPT — legit school commerce (book fair, spirit wear) must never be hidden.
    Already-hidden rows and explicitly-recovered rows are kept (caller owns
    them). Fail-open: any per-item error keeps the item.

    SOLICITATION GATE (SOLICITATION_GATE_ENABLED, default OFF, read at call
    time): additionally flags ACTION ITEMS ONLY whose imperative ask exists for
    the SENDER'S benefit (is_solicitation_content). Scoped to actions on the
    founder's directive that to-dos filter tighter while events must be
    perfect — this guard is called on events too ('events', 'coming_up' in
    main.py B3.3), so the scoping is explicit rather than incidental. A
    solicitation-only hit additionally clears the clinical / PTO sender
    exemption. With the flag OFF this whole branch is dead and the split is
    byte-identical."""
    items = items or []
    kept: List[Dict] = []
    filtered: List[Dict] = []
    gate_on = False
    try:
        # Scoped to actions BY CONSTRUCTION: an event can never reach the gate.
        gate_on = (item_kind == 'action') and solicitation_gate_enabled()
    except Exception:
        gate_on = False
    for it in items:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        try:
            if (not it.get('hidden_at')
                    and not it.get('user_unhidden_at')):  # explicit recovery wins
                promo = is_promotional_content(_promo_text_of(it, item_kind))
                # TITLE only, never title+description. The promo test reads the
                # body because "use code SUMMER" lands there; the solicitation
                # ASK is the extracted to-do itself. Feeding it the description
                # too would let the body form the HEAD whenever the title
                # carries no clause boundary ("Swimsuit" + a chatty body), and
                # the head is the whole safety property.
                solicit = bool(gate_on and not promo
                               and is_solicitation_content(
                                   _title_of(it, item_kind)))
                if promo or solicit:
                    sender = (it.get('source_sender') or it.get('sender') or '')
                    if _exempt_as_school(sender, it, item_kind,
                                         school_senders, school_names):
                        kept.append(it)  # legit school commerce -> never flag
                        continue
                    if solicit and _exempt_as_trusted_institution(sender):
                        kept.append(it)  # clinical portal / school PTO -> keep
                        continue
                    it['_filter_reason'] = 'marketing_content'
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
    # 'change' added 2026-07-17 (coverage audit): schedule changes carry
    # their text there — without it every guard in this module silently
    # no-opped on schedule-change items ('' -> keep).
    return str(item.get('title') or item.get('task') or item.get('item')
               or item.get('change') or '').strip()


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
    if is_marketing_domain_strict(sender, user_id=item.get('user_id')):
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
    #     "vague fragments" (that clause is deleted when FAMILY_NOISE_SUBJECT_RULE
    #     is on; this fence is belt-and-braces either way) — silently losing real
    #     camp milestones. Keyed on the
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


# ---------------------------------------------------------------------------
# FAMILY_NOISE_SUBJECT_RULE — the residue prompt, in two states.
#
# WHY (2026-08-02, unattributed-visibility finding): this filter is the single
# biggest producer of the unattributed-vs-attributed hide gap (family_noise =
# 89% of it; 671 events / 49 users in 60d). It is structurally only ever RUN on
# items we FAILED to attribute (see the immunity gate in
# apply_family_noise_guard) — so every over-drop here lands exclusively on the
# rows the founder said must never disappear: "not being able to assign a kid to
# an event should never make the event go away."
#
# THE PRINCIPLE: a drop must rest on POSITIVE EVIDENCE that the item is noise.
# Absence of a kid signal, and failure to understand an item, are not evidence.
# (Same rule as "a rescue credential must be evidence" in the attribution work.)
#
# The OFF prompt broke that principle in three places:
#   1. it dropped "vague, uninformative fragments" — hiding an item BECAUSE WE
#      COULD NOT UNDERSTAND IT. Measured casualties: "Outside The Box: First
#      class", "BetterPlayer Weekly Practices End", and by its own examples
#      "Final session", "Term 2 starts", "First week".
#   2. its tie-break resolved ambiguity toward DROP.
#   3. it enumerated INSTITUTIONS and FORMATS (museum / gallery / concert /
#      bookstore / library programs, festivals, tournament circuits, retail-brand
#      store parties) with no child-subject discriminator — the exact defect Rail
#      3 was written to fix in the judge. Casualties: "Wreck it, Rex! at Hampton
#      Library", "Fairy Princess Play Date", "Ice Cream with the Ice Queen".
# ON deletes all three and replaces (3) with Rail 3's one general discriminator.
# Net rule count goes DOWN.
#
# The deterministic cascade (deterministic_verdict) is untouched in both states:
# marketing-domain, promo-title, package-pickup and broadcaster drops already
# rest on positive evidence, and the adult-life / promotions drop clauses stay
# in the prompt so the alumni-reunion / golf-dinner / Delta / Amex / IKEA class
# still drops.
#
# Read at call time. OFF = byte-identical prompt (pinned in
# tests/test_family_noise_subject_rule.py). Rollback: unset the env var.

_RESIDUE_PROMPT_HEAD_OFF = (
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
)

_RESIDUE_PROMPT_HEAD_ON = (
    "You are tightening a parent's school/kid digest — it has too much non-kid junk. "
    "For EACH numbered item decide KEEP or DROP.\n"
    "KEEP items about the CHILD's life: their school, classes, camps, kid "
    "sports/arts/activities, playdates, kid parties, child medical/care, and school "
    "logistics (dismissals, last day, picture day, supply lists, conferences).\n"
    "DROP: the PARENT's own adult life (adult classes like 'Psychopharm class', "
    "fitness/yoga/bootcamp/'wine down', happy hours/mixers, fundraisers/galas, work or "
    "planning meetings); and promotions and membership/loyalty notices.\n"
    "THE PARENT IS THE ADDRESSEE; THE CHILD IS THE SUBJECT. Nearly all kid mail is "
    "addressed to the parent: the parent is the registrant, the payer, the account holder, "
    "the one who RSVPs. Being addressed to the parent NEVER makes an item adult. An item is "
    "adult ONLY when the parent (or another adult) is the SUBJECT of the thing itself. If "
    "the thing that happens is done BY or FOR a child, it is kid content no matter which "
    "institution sends it or who it is addressed to.\n"
    "When unsure, KEEP. Drop only when an ADULT is plainly the subject; an item you cannot "
    "characterize is not grounds to drop it.\n\n"
)

_RESIDUE_PROMPT_TAIL = (
    "\n\nReply with ONLY one line per item in the form '<index>:<keep|drop>', nothing else."
)


def family_noise_subject_rule_enabled() -> bool:
    """FAMILY_NOISE_SUBJECT_RULE — default OFF, read at call time so a Render
    env flip takes effect on the next digest run, no redeploy. Fail-open to OFF
    (the byte-identical legacy prompt)."""
    try:
        return (os.environ.get('FAMILY_NOISE_SUBJECT_RULE', '') or '') \
            .strip().lower() in ('1', 'true', 'yes', 'on')
    except Exception:  # noqa: BLE001 — fail-open OFF
        return False


def build_residue_prompt(residue: List[Dict], item_kind: str,
                         subject_rule: Optional[bool] = None) -> str:
    """The exact prompt string sent to the model. Pure, so the OFF-state
    byte-identity can be pinned in a test without a model call.

    `subject_rule` FORCES a prompt state for the A/B replay
    (/admin/family-noise-replay). None = read the env flag at call time, which
    is what the pipeline always does. The override exists so the replay never
    has to mutate os.environ — this process also runs the digest scheduler in
    threads, and a temporary env flip would change a real customer's prompt
    mid-run."""
    lines = []
    for i, it in enumerate(residue):
        t = _title_of(it, item_kind)[:140]
        at = str(it.get('activity_type') or '').strip().lower() or '?'
        snd = str(it.get('source_sender') or it.get('sender') or '')[:60]
        lines.append(f"{i}. title={t!r} type={at} sender={snd!r}")
    on = family_noise_subject_rule_enabled() if subject_rule is None else bool(subject_rule)
    head = _RESIDUE_PROMPT_HEAD_ON if on else _RESIDUE_PROMPT_HEAD_OFF
    return head + "\n".join(lines) + _RESIDUE_PROMPT_TAIL


def _classify_residue_llm(residue: List[Dict], item_kind: str,
                          subject_rule: Optional[bool] = None) -> Dict[int, bool]:
    """Return {index_in_residue: keep_bool}. Bias to KEEP. Fail-open: on ANY
    error (no key, API failure, parse mismatch) returns keep=True for all.
    `subject_rule` is the replay-only prompt-state override (see
    build_residue_prompt); the pipeline never passes it."""
    keep_all = {i: True for i in range(len(residue))}
    if not residue:
        return {}
    # VENDOR FAILOVER (2026-08-30) — see llm_client.active_vendor_key_present.
    import llm_client
    if not llm_client.active_vendor_key_present():
        return keep_all
    try:
        client = llm_client.make_client()
        prompt = build_residue_prompt(residue, item_kind, subject_rule=subject_rule)
        resp = client.messages.create(
            model=_MODEL, max_tokens=600, temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        text = llm_client.response_text(resp)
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


# --------------------------------------------------------------------------- #
# ADMISSION LIST — which parsed_data lists this guard is allowed to judge.
#
# Hoisted here from the inline literal at main.py's (B3) block so that "can a
# content-junk verdict be computed for an EVENT?" is DATA a test can read,
# rather than a tuple buried inside a 2,500-line function. One list, one home:
# tests/test_noise_guard_events_exempt.py fails if any other file re-inlines it.
#
#   (parsed_data key, item_kind passed to the guard, is_event)
NOISE_GUARD_LISTS = (
    ('events', 'event', True),
    ('coming_up', 'event', True),
    ('action_items', 'action', False),
    ('items_to_bring', 'action', False),
)


def _noise_guard_events_exempt() -> bool:
    """NOISE_GUARD_EVENTS_EXEMPT — DEFAULT OFF, read at call time.

    Founder directive: "to-dos are less important than events; we should filter
    to-dos tighter, but events need to be perfect." This guard's admission test
    (`_is_family_attributed`, :884) makes attribution failure the sole ticket
    into a drop cascade, so an event we could not attribute is judged by a junk
    classifier while the identical event with a resolved kid is exempt. Measured
    in prod: 737 `family_noise` EVENT hides in 60 days across 49 users, every
    one still upcoming when hidden ("First day of scouts", "First music class",
    "Wreck it, Rex! at Hampton Library").

    When ON: `noise_guard_lists()` returns action lists only, so no event ever
    enters the guard. To-dos are unaffected — the asymmetry is the point.

    OFF (unset) = byte-identical to today. Rollback = unset the env var.
    """
    return (os.environ.get('NOISE_GUARD_EVENTS_EXEMPT', '')
            .strip().lower() in ('1', 'true', 'yes', 'on'))


def family_noise_filter_enabled() -> bool:
    """Is the family-noise guard running at all? DEFAULT ON.

    Extracted verbatim from the inline read that lived at main.py (2026-08-03)
    so the gate has ONE home and /admin/flags can resolve it by CALLING this
    instead of modelling it. It was registered 'killsw' before that, which
    reports `raw not in ('0','false','no','off')` and therefore claimed the
    guard was RUNNING for an empty or misspelled value ('', ' ', 'garbage',
    '2') where this read returns False. Reporting a content filter as on while
    it is off is the failure mode the registry exists to prevent.

    NOTE the idiom, which is neither of the other two in the codebase: the
    default lives in the `.get()` (so unset reads '1' = ON), but the
    comparison is the default-OFF truthy list (so any non-canonical value is
    OFF). Do not "tidy" this into env_flag(default_on=True) -- that would
    change the gate for garbage values, turning a silently-disabled filter
    into a silently-enabled one. Behavior here is unchanged on purpose."""
    return os.environ.get('FAMILY_NOISE_FILTER', '1').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def family_noise_llm_enabled() -> bool:
    """The MODEL CALL inside the family-noise guard. DEFAULT ON. Same idiom,
    same reason, same non-change as family_noise_filter_enabled(); this one
    only matters when that one is on."""
    return os.environ.get('FAMILY_NOISE_LLM', '1').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def family_noise_scope() -> str:
    """READ-ONLY reporting helper for /admin/flags. 'on' / 'off', resolved by
    calling the real gate so the registry can never drift from it. Changes
    nothing: no caller of the guard uses this."""
    return 'on' if family_noise_filter_enabled() else 'off'


def family_noise_llm_scope() -> str:
    """READ-ONLY reporting helper for /admin/flags. See family_noise_scope."""
    return 'on' if family_noise_llm_enabled() else 'off'


def noise_guard_lists() -> Tuple[Tuple[str, str, bool], ...]:
    """The admission list, honoring NOISE_GUARD_EVENTS_EXEMPT. Read at call
    time so a Render flip takes effect on the next digest, no redeploy.
    Fail-safe: any error returns the full list (today's behavior)."""
    try:
        if _noise_guard_events_exempt():
            return tuple(t for t in NOISE_GUARD_LISTS if not t[2])
    except Exception:
        pass
    return NOISE_GUARD_LISTS


def apply_family_noise_guard(
    items: Optional[List[Dict]],
    item_kind: str = 'event',
    use_llm: bool = True,
    _llm: Optional[Callable] = None,
    children=None,
) -> Tuple[List[Dict], List[Dict]]:
    """Split items into (kept, filtered). Filtered items get
    it['_filter_reason']='family_noise'. Only Family-attributed items are
    candidates; kid-attributed items are always kept. Items already marked
    hidden (hidden_at set) are kept here (caller handles them) so the LLM never
    re-classifies an already-decided row. Fail-open.

    Every filtered item also carries it['_family_noise_path'] =
    'deterministic' | 'llm' (measurement, 2026-08-02). Both paths write the same
    hidden_reason string 'family_noise' — which is matched EXACTLY at
    database.py:_reason_is_floored, so a sub-reason would break that check —
    leaving us unable to size which path produced a drop. The caller logs the
    path via db.log_quality_event(kind='family_noise_path'). Advisory only: no
    read path consumes this key."""
    items = items or []
    kept: List[Dict] = []
    candidates: List[Dict] = []  # Family items needing a verdict
    deterministic_drops: List[Dict] = []
    for it in items:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        # High-precision adult / unenrolled / festival hides REGARDLESS of
        # kid attribution. A wrong pill (Eddie on a rooftop, Millie on a
        # webinar, Family on NORY they do not attend) used to immunize the
        # row. Festival already bypassed that gate; these are the same shape.
        if not it.get('hidden_at'):
            _title = _title_of(it, item_kind)
            _desc = it.get('description') if isinstance(it.get('description'), str) else ''
            _subj = it.get('source_subject') or it.get('source_subject_full') or ''
            if (is_entertainment_festival_noise(_title, _desc, _subj)
                    or is_adult_life_noise(_title, _desc, _subj)
                    or is_unenrolled_vendor_catalog(_title, children)):
                it['_filter_reason'] = 'family_noise'
                it['_family_noise_path'] = 'deterministic'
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
            it['_family_noise_path'] = 'deterministic'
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
                    it['_family_noise_path'] = 'llm'
                    filtered.append(it)
    return kept, filtered
