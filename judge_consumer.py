"""The judge CONSUMER (build-team spec docs/JUDGE_SHIP_READINESS_2026-06-24.md).

Wires the judge into the digest render path SAFELY, behind a default-OFF flag, with
shadow-first rollout. This is the ONE place that turns a judge verdict into a render
action — and it does so under the non-negotiable contract:

  relevance == "drop"     -> db.mark_event_hidden / mark_action_hidden
                             (reason 'judge_relevance') -> the EXISTING recoverable
                             Hidden footer. NEVER delete, NEVER skip silently.
  relevance == "compress" -> kept + logged (v1 shows it; the one-line compressed
                             render is a v1.1 follow-up). Never hidden.
  relevance == "show"     -> render normally.

FAIL-OPEN (non-negotiable):
  * any judge error / timeout / unparseable / missing verdict -> SHOW (never hide).
  * self_sufficient is NOT a drop signal (parse-failure defaults it False) -> only
    relevance == "drop" hides.
  * OVER-BLANK guard: never let the judge ERASE a confident prior kid. The judge may
    ADD/confirm kids and may blank only an item that had no prior confident kid.

Gating (read at call time):
  JUDGE_RENDER_ENABLED  (default OFF) -> the consumer runs at all.
  JUDGE_RENDER_SHADOW   (default ON)  -> shadow (compute + log, change NOTHING).
                                          Set to an off-value to APPLY.

Rollout: shadow across the real sample -> ramp-readiness panel on the before/after
-> flip APPLY for the founder, then fleet, one-switch rollback. Never apply until the
recoverable-hide + fail-open + over-blank guard are all shown green on the sample.
"""
from __future__ import annotations

import os
import re


def _judge_fulfill_floor_enabled() -> bool:
    """Default-OFF flag (JUDGE_FULFILL_FLOOR). On = a 'judge_relevance' drop is
    REFUSED (downgraded to keep) for an item that carries an UNAMBIGUOUS fulfill
    signal the judge's OWN prompt classifies as SHOW (a form due, a closure, a
    costume/spirit day, packing/bus logistics, a performance/trip, an RSVP).
    Root cause it patches: camp enrollment is rarely in children.camp, so camp
    items resolve to Family/Unknown and the judge leans 'drop', mislabeling
    genuine FULFILL items as marketing / decide-to-join. The named-kid floor
    can't catch these (they name no kid).

    Read at call time so a Render env flip takes effect on the next send with no
    redeploy. Fail-open: any error -> False (no floor, normal judge behavior).
    OFF = byte-identical to today. The floor ONLY turns a drop into a keep; it
    NEVER creates a drop."""
    try:
        return (os.environ.get("JUDGE_FULFILL_FLOOR", "") or "").strip().lower() \
            in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open
        return False


def _judge_actionable_floor_enabled() -> bool:
    """Default-OFF flag (JUDGE_ACTIONABLE_FLOOR). On = a 'judge_relevance' drop
    is REFUSED (downgraded to keep) for an ACTION ITEM the parser tagged
    parent_actionable == 1 (the recipient parent is the actor + a concrete
    task, per todo_promotion.PARENT_ACTIONABLE_RUBRIC). Root cause it patches
    (found 2026-07-11): the TODO_SURFACE 'Ongoing' section only shows
    parent_actionable==1 to-dos, but the judge hides that exact class on every
    send (189 rows fleet-wide, incl. 'Pay $600 swim lesson fee', deadline
    Jul 18) — the surface and the judge fight, and each render erodes the
    list. Events are NOT floored (parent_actionable is an action-item
    concept). Trade-off accepted by design: an optional org-newsletter pitch
    tagged pa=1 will surface in Ongoing (dismissible, LUP learns from it)
    rather than a real obligation being silently hidden — the cardinal-sin
    direction is the hide. This floor ONLY turns a drop into a keep; it NEVER
    creates a drop. Read at call time; fail-open (error -> no floor)."""
    try:
        return (os.environ.get("JUDGE_ACTIONABLE_FLOOR", "") or "").strip().lower() \
            in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open
        return False


def _judge_participant_floor_enabled() -> bool:
    """Default-OFF flag (JUDGE_PARTICIPANT_FLOOR). On = a 'judge_relevance'
    drop is REFUSED (downgraded to keep) when a CHILD OF THIS FAMILY is the
    PARTICIPANT / SUBJECT of the item — regardless of who the email is
    addressed to.

    The class it fixes (live regression, 2026-08-02: 1,740 rows hidden with
    reason judge_relevance across 49 users). Camp logistics, class
    registrations confirming an enrolled class, league season starts and
    after-school program starts are addressed to the PARENT, because the
    parent is the registrant. The judge prompt has no rail saying "the parent
    is the addressee but the child is the subject", and three of its drop
    rules over-fire on exactly this shape:
      * the bare week/session-marker rule fires on any title CONTAINING a
        week/session marker, even when a named activity rides with it
        ("Cheers and Tears - Last Day of Camp (Week 8 End)", "Week Start -
        Explorers: Woodworking NORY-lympics");
      * the JOIN/ACQUIRE rule is written to fire "EVEN [for] your OWN child's
        current camp/school", so "Fall After School Classes Begin",
        "Flag Football League Season Start" read as decide-to-join;
      * the "adult or personal" drop bullet sits next to an AUDIENCE section
        that files "a parent's own PERSONAL item" under audience=parent, with
        nothing distinguishing a parent-addressed KID item from a parent's own
        errand.
    The existing JUDGE_FULFILL_FLOOR cannot catch these: it requires a
    FULFILLMENT token in the title (a form, a closure, a costume day, packing
    or bus logistics) and this class carries none — it is PARTICIPATION, not
    fulfillment. Measured against the ten real hidden titles from the incident,
    the fulfill floor rescues zero.

    Keep-only, exactly like the other two floors: it ONLY turns a drop into a
    keep and NEVER creates a drop. Read at call time so a Render env flip takes
    effect on the next send with no redeploy. Fail-open: any error -> False (no
    floor, normal judge behavior). OFF = byte-identical to today."""
    try:
        return (os.environ.get("JUDGE_PARTICIPANT_FLOOR", "") or "").strip().lower() \
            in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open
        return False


# GUESS_NOT_A_CREDENTIAL — BUILT AND KILLED BEFORE SHIPPING (2026-08-03,
# adversarial review). The idea was to refuse the participant floor's
# `attributed_kid` credential when the row's attribution evidence is
# 'inferred'. It was killed for three measured reasons, recorded here so it is
# not re-proposed:
#   1. It violates the founder's directive BY CONSTRUCTION. Its mechanism is
#      "weaken the attribution's standing so the item loses protection" —
#      i.e. inability to attribute reducing visibility, which she ruled must
#      never happen.
#   2. It buys nothing against the measured disparity: the hidden_reason
#      decomposition puts family_noise at ~89% of the gap with judge_relevance
#      FLAT, so it narrows a credential in the wrong mechanism.
#   3. It loses REAL protection, shaped against our own audience. Measured
#      casualties: "Label Friday lunch as LUNCH #2 and pack it separately",
#      "Complete the health form", "Picture Day is Tuesday", "Sign the field
#      trip permission slip", and the spec's own anchor subject "Registration
#      for Fall After School Programming is Open". The fulfill floor's context
#      co-signal keys on \.edu\b, so independent-school .org senders
#      (ecfs.org, dalton.org, horacemann.org) score 5/5 unprotected — exactly
#      the suburban NYC/LA/DC private-school families this product is for.
# What SURVIVES is the measurement only: `participation_reason` keeps its
# `evidence` parameter (see its docstring — no production decision path passes
# anything but the default) and the consumer keeps the OFF-state
# would-refuse counter, so the population stays observable for the real fix.
# The REAL bug the review surfaced, filed for its own build: program_context
# reads TITLE ONLY, and for ACTION items the body never arrives at all
# (_entity_in reads item['description'] while parser action dicts carry
# 'details'), collapsing the ladder AND the fulfill floor onto a bare task
# string for every action. Fixing that WIDENS protection — the allowed
# direction — and is where this effort belongs.


def adult_guess_unlabel_enabled() -> bool:
    """ADULT_GUESS_UNLABEL (default OFF) — narrows the show-path OVER-BLANK
    guard: the judge MAY blank a prior kid when all three hold — this flag,
    verdict audience in ('parent','adult'), and the row's attribution evidence
    is 'inferred' (a guess). Contradicting a guess requires positive evidence,
    and the judge's adult-subject verdict is that evidence; Rail 3's audience
    dimension is the ONLY adultness definition used (no second one invented).
    HOW THE UNLABEL IS EXPRESSED (rewritten 2026-08-03 after adversarial
    review — the first cut BLANKED item['child'] / ['child_name'], and both
    of that cut's safety claims were FALSE):
      * "in-memory only" was false. main.py:4067 hands the SAME mutated dicts
        to db.save_history_items 562 lines later; that function reads
        item.get('child', 'Family') and a default only applies when the KEY IS
        ABSENT, so a present-but-empty key STORED ''. Worse, child_history
        dedups exactly on (user_id, source_email_id, title), so re-running
        with the correct label does NOT repair it — the kid's permanent
        timeline loses the item.
      * "can never hide" was false. digest_sender._v2_effective_kid maps a
        blank child to 'family', which puts the row in _v2_drop_dup_family's
        bucket: a sibling row with the same date and >=75% title overlap then
        removes a copy at render with no hidden_at, no footer and no Add
        button. Unrecoverable, and live-shaped (Laura's two real Sapling
        consent-form rows both survive today; blanking one deletes a
        state-mandated consent form for one child).
    So the label is NEVER blanked. The consumer sets a private, render-only
    marker `_attribution_unlabeled` and leaves child/child_name INTACT. The
    persistence layer reads the real label (nothing to store wrong), dedup
    keeps the row's real kid identity (no bucket change), and exactly ONE
    place — the pill chokepoint digest_sender._v2_resolve_pill — honors the
    marker and renders the row through the live BLANK_ATTRIBUTION /
    UNKNOWN_PILLLESS path. Underscore keys are ignored by every DB writer,
    the same way _attribution_evidence already is. Fail direction: if some
    other render path still prints the name, the row shows MORE, never less.

    CHAINED to JUDGE_RELEVANCE_RAILS_ENABLED at runtime AND in the registry:
    today's un-railed judge over-calls audience=adult on parent-addressed KID
    content (judgment_layer's own Rail-3 comment), so leaning on audience
    before the rails are live would blank correct labels. Read at call time;
    fail-open False. OFF = byte-identical."""
    try:
        if (os.environ.get("ADULT_GUESS_UNLABEL", "") or "").strip().lower() \
                not in ("1", "true", "yes", "on"):
            return False
        import judgment_layer as _jl
        return bool(_jl.relevance_rails_enabled())
    except Exception:  # noqa: BLE001 — fail-open
        return False


# ---------------------------------------------------------------------------
# Fulfill-signal detector (TIGHTENED 2026-06-29 after the red-team measured the
# v1 detector against the 1,278 REAL judge_relevance drops: v1 flipped 180 (14%)
# to keep, ~65% of those WRONG — CVS/Kohl's pickups, "$200 off" promos, adult
# 40th-birthday/BBQ/alumni RSVPs, register-to-join camp ads, vacation bus
# transfers, a work PTO form). A bare fulfill token is NOT enough.
#
# Two tighteners stacked on the token match:
#   (1) CONTEXT CO-SIGNAL REQUIRED — the text OR the source_sender must ALSO
#       carry a kid/camp/school context (a registered kid's first name, a
#       camp/school/class/teacher/grade word, or a school/camp sender). Strong
#       MEDICAL/HEALTH forms (immuniz/waiver/consent/health-record/magnus, or
#       "medical"+"form") are SELF-contextual — a required health form
#       presupposes an enrolled child. RSVP is gated by its own kid co-signal.
#   (2) NEGATIVE EXCLUSIONS that veto a keep even with token + context:
#       - RETAIL/COMMERCE co-token (store/order/curbside/prescription/CVS/promo/
#         "% off"/"$X off"/sale/checkout/shipped...) -> never a fulfill.
#       - COLD-JOIN co-token (register/enroll/sign-up/reserve your spot/book your
#         /spots filling) vetoes a FORM/BUS/BRING/PACK keep (decide-to-join =
#         drop, founder policy). EXCEPTION: a clearly medical/health form keeps
#         even with "register".
#       - RSVP keeps ONLY with a child-honoree/kid co-signal (bar/bat mitzvah,
#         b'nai, a KID birthday, classmate, playdate, a registered kid name);
#         adult-age "40th birthday" / board / alumni / temple-service RSVPs drop.
#       - closure / concert / ceremony / performance keep ONLY with the camp/
#         school context (gym/road/dental/office closures + ticketed venue events
#         carry none).
#
# Still deterministic + fail-open; the floor ONLY ever turns a drop into a keep.
# Short tokens stay word-boundaried (\bform\b not "information"/"platform";
# \bbus\b not "business"; \bwear\b not "activewear"; \bpack...\b not "package").

_RX_FORM_GENERIC = re.compile(r"\bforms?\b|\bpermission slip", re.I)
_RX_MEDICAL_STRONG = re.compile(
    r"\bimmuniz|\bwaivers?\b|\bconsent\b|\bhealth record|\bmagnus\b", re.I)
_RX_CLOSURE = re.compile(
    r"\bno camp\b|\bno school\b|\bno class\b|\bclosed\b|\bclosure\b|"
    r"\bearly dismissal\b|\bearly release\b|\bcamp closed\b|\bday off\b", re.I)
_RX_COSTUME = re.compile(
    r"\bspirit day\b|\bcostumes?\b|\bpajama day\b|\bpj day\b|\bcolor war\b|"
    r"\bcrazy hair\b|\btheme day\b|\bdress in\b|\bwear\b|\bdress your\b|"
    r"\bdress campers?\b|\bdress[- ]?up\b", re.I)
# bus / bring / pack are JOIN-vetoable (a "register for the bus" is a join).
_RX_PACK_JOINABLE = re.compile(r"\bbus\b|\bbring\b|\bpack(?:s|ed|ing)?\b", re.I)
_RX_PACK_OTHER = re.compile(
    r"\bdrop[- ]?off\b|\bpick[- ]?up\b|\bpick up\b|\bwhat to bring\b", re.I)
_RX_PERFORMANCE = re.compile(
    r"\bperformances?\b|\brecital\b|\bshowcase\b|\bconcert\b|\bfield trip\b|"
    r"\bgraduation\b|\bceremony\b|"
    r"\b(?:magic|talent|puppet|art|dance|camp|variety|fashion)\s+show\b|"
    r"\bshow\s*\(|\bplay\s*\(", re.I)
_RX_RSVP = re.compile(r"\brsvp\b", re.I)
_RX_FORM_WORD = re.compile(r"\bforms?\b", re.I)
# LOGISTICS (2026-07-06, durable-judgment Part 0): camp/program day-of logistics
# whose ACTION is the title — a departure/return day, a scheduled parent phone
# call home, a lesson slot. Camp enrollment is rarely in children.camp so these
# resolve to Family/Unknown and the judge leans 'drop', mislabeling a real
# fulfill day. Context co-signal + every existing veto still apply (a
# "register for lessons $400" is vetoed by COLD_JOIN/PRICE). Word-boundaried so
# "department"/"lessening" don't trip. "call #\d" catches "Phone Call #1".
_RX_LOGISTICS = re.compile(
    r"\bdeparture\b|\bdepart\b|\breturn transportation\b|\bgoes home\b|"
    r"\bphone call\b|\bcall home\b|\bcall #?\d|\blessons?\b|"
    # Attendance milestones a parent plans around (visiting/parents/family
    # day). The camp-recap fold kept these via a local supplement; the floor
    # is the right home so EVERY hide path protects them (2026-07-09).
    r"\bvisiting day\b|\bparents'? day\b|\bfamily day\b", re.I)

# SEPTEMBER / BACK-TO-SCHOOL vocabulary (FIX 2, 2026-07-18). The fulfill floor
# was camp-shaped and rescued only 1 of 12 September archetypes (bus route, via
# \bbus\b). These are the recurring back-to-school FULFILL items a parent plans
# around: the parent-obligation nights (back to school night, meet the teacher,
# curriculum night, orientation), the calendar anchors (first day of school,
# picture day, spirit week/day), the logistics blurbs (arrival/dismissal/drop-off
# procedures, bus route), and the supply list. "open house" is included here in a
# SCHOOL context even though it is also a cold-join veto token — a school open
# house is a real event a parent attends, not an acquisition ad. Word-boundaried
# so "reorientation"/"supplies closet" don't over-match. Context co-signal + the
# retail/price/adult vetoes + the STRONG cold-join veto (register/enroll) still
# apply, so a paid enrichment ad ("register now, $200/season") is NOT rescued.
_RX_SEPTEMBER = re.compile(
    r"\bback[- ]?to[- ]?school night\b|\bmeet the teacher\b|"
    r"\bcurriculum night\b|\borientation\b|\bopen house\b|"
    r"\bfirst day of school\b|\bfirst day back\b|"
    r"\bsupply list\b|\bschool supplies\b|\bsupplies list\b|"
    r"\bpicture day\b|\bphoto day\b|\bspirit week\b|\bspirit day\b|"
    r"\barrival\b|\bdismissal\b|\bdrop[- ]?off\b|\bpick[- ]?up\b|"
    r"\bbus route\b|\bbus stop\b", re.I)

# CONTEXT co-signal (kid/camp/school). Word-boundaried so "campaign"/"campus"
# don't trip \bcamp\b and "classic" doesn't trip \bclass\b.
_RX_CTX_WORDS = re.compile(
    r"\b(?:camp|camper|campers|school|class|classroom|grade|teacher|"
    r"counselor|counsellor|division|bunk|nurse|principal|pta|pto|dismissal|"
    r"recess|kindergarten|preschool|pre-?k|daycare|nursery)\b", re.I)
# SENDER looks like a school/camp.
_RX_SENDER_SCHOOL_CAMP = re.compile(
    r"\.edu\b|\bschool\b|\bcamp\b|\bacademy\b|elementary|\bpta\b|\bpto\b|"
    r"\bymca\b|\bjcc\b|montessori|preschool|daycare|district|\bk-?12\b|"
    r"kinder", re.I)

# NEGATIVE EXCLUSIONS.
_RX_RETAIL = re.compile(
    r"\bstore\b|\borders?\b|\bcurbside\b|\breturns?\b|\bprescriptions?\b|"
    r"\bpharmacy\b|\bcvs\b|\bwalgreens\b|\bduane reade\b|\bwalmart\b|"
    r"\bkohl'?s\b|\bamazon\b|\bcoupons?\b|\bpromo code\b|\bpromo\b|\bsale\b|"
    r"\bcheckout\b|\bdelivery\b|\bshipped\b|\btarget\b|\bpurchas(?:e|es|ing|ed)\b",
    re.I)
# STRONG retail — _RX_RETAIL minus the ambiguous bare "order"/"orders" token,
# which FIX 1 (2026-07-18) reclassifies as a WEAK solicitation token (marketing
# only with a retail/price co-signal). Used by _is_marketing_solicitation so a
# bare "order forms went home" (Picture Day) no longer reads as marketing. The
# fulfill-floor veto path keeps using the full _RX_RETAIL (behavior unchanged).
_RX_RETAIL_STRONG = re.compile(
    r"\bstore\b|\bcurbside\b|\breturns?\b|\bprescriptions?\b|"
    r"\bpharmacy\b|\bcvs\b|\bwalgreens\b|\bduane reade\b|\bwalmart\b|"
    r"\bkohl'?s\b|\bamazon\b|\bcoupons?\b|\bpromo code\b|\bpromo\b|\bsale\b|"
    r"\bcheckout\b|\bdelivery\b|\bshipped\b|\btarget\b|\bpurchas(?:e|es|ing|ed)\b",
    re.I)
# ADULT / NON-CHILDCARE veto — class-level (no proper names): an alumni event,
# a road/lane closure (construction, not a camp/school day off), a gala/
# fundraiser are not kid-fulfillment even when they carry a closure/concert token.
_RX_ADULT_NONKID = re.compile(
    r"\balumni\b|\broad closure\b|\broad closed\b|\blane closure\b|\bgala\b",
    re.I)
_RX_RETAIL_AMT = re.compile(r"%\s*off|\$\s*\d[\d,.]*\s*off|\bsave\s*\$", re.I)
# JOIN / DECIDE-TO-JOIN vocabulary. A camp/class AD describes program logistics
# (drop-off times, "pack a snack", ages) but is a SOLICITATION the judge correctly
# drops — the tell is registration/enrollment/catalog language. Vetoed GLOBALLY
# (except a medical/health form, which is fulfillment even when it says "register").
# Broadened 2026-06-29 after the real-data measurement showed catalog ads
# (NYC Elite "week-by-week registration", Ballet Academy "flexible weekly
# enrollment", "sessions available", "open house"/"rookie day") leaking through.
_RX_COLD_JOIN = re.compile(
    r"\bregistration\b|\bregister(?:ing|ed)?\b|\bregister\b|"
    r"\benroll(?:ment|ing|ed)?\b|\bnow enrolling\b|\bsign[- ]?up\b|"
    r"\breserve your spot\b|\bbook your\b|\bbook a spot\b|\binquire\b|"
    r"\bspots? (?:are )?(?:filling|left|available|open)\b|"
    r"\bsessions? available\b|\bopen house\b|\brookie day\b|"
    r"\bweek-?by-?week\b|\bweekly enrollment\b|\bflexible weekly\b|"
    r"\bregister now\b|\bjoin us\b|\bif interested\b|\binterest form\b|"
    r"\bif planning to apply\b|\bif you'?re interested\b", re.I)
# CATALOG PRICING — a per-week/day/session/season rate or a "Cost: $" / large $
# figure is a program listing, not a fulfillment. Deliberately NOT "tuition" (a
# closure can say "tuition adjusted") and NOT a bare small "$5" (a snack cost).
# "season" added 2026-07-18 (FIX 1): a fall-league ad reads "$189/season".
_RX_PRICE = re.compile(
    r"\$\s?\d[\d,]*\s?(?:/|per)\s?(?:week|day|session|wk|season|month|mo)|"
    r"\bcost:?\s?\$|\$\d{1,3}(?:,\d{3})+", re.I)

# WEAK SOLICITATION tokens (FIX 1, 2026-07-18). "join us", "sign-up", and a bare
# "order" are ambiguous: they hit legit September school events as often as ads
# ("PTA Welcome Coffee — join us", "Room Parent Sign-Up", "Picture Day — order
# forms went home"). They count as solicitation ONLY when a retail/price
# co-signal appears in the SAME text (a $ amount, % off, a per-period rate, or
# retail/promo vocabulary). The STRONG cold-join tokens in _RX_COLD_JOIN
# (register/enroll/reserve-your-spot/spots filling/promo code) still stand
# alone — they are unambiguous acquisition language.
_RX_SOLICIT_WEAK = re.compile(
    r"\bjoin us\b|\bsign[- ]?up\b|\bsign up\b|\borders?\b", re.I)
# The STRONG cold-join tokens minus the two weak ones ("sign-up", "join us"),
# so the weak pair is gated by the co-signal above while the rest fire alone.
_RX_COLD_JOIN_STRONG = re.compile(
    r"\bregistration\b|\bregister(?:ing|ed)?\b|\bregister\b|"
    r"\benroll(?:ment|ing|ed)?\b|\bnow enrolling\b|"
    r"\breserve your spot\b|\bbook your\b|\bbook a spot\b|\binquire\b|"
    r"\bspots? (?:are )?(?:filling|left|available|open)\b|"
    r"\bsessions? available\b|\brookie day\b|"
    r"\bweek-?by-?week\b|\bweekly enrollment\b|\bflexible weekly\b|"
    r"\bregister now\b|\bif interested\b|\binterest form\b|"
    r"\bif planning to apply\b|\bif you'?re interested\b", re.I)
# RETAIL/PRICE co-signal that promotes a weak solicitation token to marketing:
# any $ amount, % off, per-period rate, or retail/promo vocabulary. (The bare
# "order" token is NOT itself a co-signal — that would be circular.)
_RX_RETAIL_PRICE_COSIGNAL = re.compile(
    r"%\s*off|\$\s*\d[\d,.]*\s*off|\bsave\s*\$|\$\s?\d|"
    r"\bstore\b|\bcurbside\b|\bprescriptions?\b|\bpharmacy\b|\bcvs\b|"
    r"\bwalgreens\b|\bduane reade\b|\bwalmart\b|\bkohl'?s\b|\bamazon\b|"
    r"\bcoupons?\b|\bpromo code\b|\bpromo\b|\bsale\b|\bcheckout\b|"
    r"\bdelivery\b|\bshipped\b|\btarget\b|\bpurchas(?:e|es|ing|ed)\b|"
    r"\bdiscount\b|/month\b|/mo\b|/season\b|/week\b|/wk\b|/day\b|/session\b",
    re.I)
# RSVP kid co-signal (NOT a bare "birthday" — an adult-age ordinal vetoes it).
_RX_RSVP_KID = re.compile(
    r"\bbar mitzvah\b|\bbat mitzvah\b|\bb'?nai\b|\bbirthday\b|\bclassmate\b|"
    r"\bplaydate\b|\bplay date\b", re.I)
_RX_ADULT_BDAY = re.compile(r"\b(?:1[89]|[2-9]\d)(?:st|nd|rd|th)\s+birthday", re.I)


def _name_in(t, kid_names):
    """True iff any registered kid first name appears word-boundaried in `t`."""
    if not kid_names:
        return False
    for nm in kid_names:
        nm = (nm or "").strip().lower()
        if len(nm) >= 2 and re.search(r"\b" + re.escape(nm) + r"\b", t):
            return True
    return False


def _sender_school_camp(sender) -> bool:
    """True iff the sender looks like a school/camp. Cheap regex first; then a
    lazy reuse of link_fetcher._looks_like_camp for camp booking-platform roots.
    Fail-open False."""
    try:
        s = (sender or "").lower()
        if not s:
            return False
        if _RX_SENDER_SCHOOL_CAMP.search(s):
            return True
        try:
            from link_fetcher import _looks_like_camp
            if _looks_like_camp(sender, "", ""):
                return True
        except Exception:  # noqa: BLE001
            pass
        return False
    except Exception:  # noqa: BLE001
        return False


def _fulfill_context(t, sender, kid_names) -> bool:
    """Kid/camp/school CONTEXT co-signal: a context word in the text, a
    registered kid's first name in the text, or a school/camp sender."""
    return bool(_RX_CTX_WORDS.search(t)) or _name_in(t, kid_names) \
        or _sender_school_camp(sender)


def _is_user_submitted(item) -> bool:
    """True when this row came from something the parent sent us herself —
    a text/photo to the SMS number ('sms-' prefix) or a forward to save@
    ('fwd-'). Same prefix test digest_sender._is_user_submitted uses for
    the LUP exemption; kept local so judge_consumer imports nothing new."""
    if not isinstance(item, dict):
        return False
    for k in ('source_email_id', 'gmail_id'):
        v = str(item.get(k) or '')
        if v.startswith('sms-') or v.startswith('fwd-'):
            return True
    return False


def _has_fulfill_signal(title, description="", sender="", kid_names=None) -> bool:
    """True iff the item carries an UNAMBIGUOUS fulfill signal the judge prompt
    classifies as SHOW, AND it survives the context requirement + negative
    exclusions (see the module comment above).

    The fulfill TOKEN must appear in the TITLE (a genuine fulfill item's action
    IS its title — "No camp July 3", "Dress camper for Spirit Day", "Medical Form
    deadline"). A camp/class catalog AD describes program logistics (drop-off
    times, "pack a snack", ages, "$550/week") in its BODY, so reading the token
    off the title — not the description — is what separates a real fulfill day
    from a solicitation. Real-data measurement (2026-06-29): title-only token
    detection cut the catalog-ad false-keeps roughly in half.

    The DESCRIPTION + `sender` + `kid_names` still feed the CONTEXT co-signal and
    the retail / join / price vetoes (an ad's "registration" usually lives in the
    body). Fully deterministic + fail-open: any error -> False (no floor)."""
    try:
        ttl = (title or "").lower()
        full = (ttl + " " + (description or "").lower()).strip()
        if not ttl.strip() and not full:
            return False

        # ---- TOKENS detected on the TITLE only ----
        med_strong = bool(_RX_MEDICAL_STRONG.search(ttl)
                          or ("medical" in ttl and _RX_FORM_WORD.search(ttl)))
        form_generic = bool(_RX_FORM_GENERIC.search(ttl))
        closure = bool(_RX_CLOSURE.search(ttl))
        costume = bool(_RX_COSTUME.search(ttl))
        pack_join = bool(_RX_PACK_JOINABLE.search(ttl))
        pack_other = bool(_RX_PACK_OTHER.search(ttl))
        perf = bool(_RX_PERFORMANCE.search(ttl))
        rsvp = bool(_RX_RSVP.search(ttl))
        logistics = bool(_RX_LOGISTICS.search(ttl))
        september = bool(_RX_SEPTEMBER.search(ttl))

        if not (med_strong or form_generic or closure or costume
                or pack_join or pack_other or perf or rsvp or logistics
                or september):
            return False

        # ---- VETOES + CONTEXT read over the FULL text (title + description) ----
        # RETAIL/COMMERCE + ADULT/non-childcare veto beats every token (a CVS
        # prescription is not a camp health form; an alumni concert is not a kid
        # event; a road closure is not a camp day off).
        if _RX_RETAIL.search(full) or _RX_RETAIL_AMT.search(full) \
                or _RX_ADULT_NONKID.search(full):
            return False

        # MEDICAL/HEALTH form: self-contextual fulfillment, survives the
        # join/price veto (a required health form said with "register" is still
        # a form you must submit, not a decision to join).
        if med_strong:
            return True

        # JOIN / CATALOG-PRICE veto — a decide-to-join solicitation or a program
        # listing drops, regardless of which fulfill token it carries. The STRONG
        # cold-join set (register/enroll/reserve-your-spot/spots filling) + any
        # catalog price veto EVERYTHING, including a September item ("register now
        # for our open house, $200/season" is an ad, not a fulfill event).
        if _RX_COLD_JOIN_STRONG.search(full) or _RX_PRICE.search(full):
            return False
        # The WEAK join tokens ("open house"/"sign-up"/"join us") in _RX_COLD_JOIN
        # still veto the NON-September fulfill tokens (unchanged behavior) — but a
        # September event legitimately says "open house" / "sign up to attend", so
        # a September item survives the weak veto (FIX 2, 2026-07-18).
        if (not september) and _RX_COLD_JOIN.search(full):
            return False

        ctx = _fulfill_context(full, sender, kid_names)

        # FORM (generic) / BUS / BRING / PACK: need context.
        if (form_generic or pack_join) and ctx:
            return True

        # CLOSURE / COSTUME / PACK-other / PERFORMANCE / LOGISTICS / SEPTEMBER:
        # need context.
        if (closure or costume or pack_other or perf or logistics
                or september) and ctx:
            return True

        # RSVP: keep ONLY with a child-honoree/kid co-signal (no adult birthday).
        if rsvp:
            kid_bday_ok = bool(_RX_RSVP_KID.search(full)) \
                and not _RX_ADULT_BDAY.search(full)
            if kid_bday_ok or _name_in(full, kid_names):
                return True

        return False
    except Exception:  # noqa: BLE001 — fail-open
        return False


def _is_marketing_solicitation(title, body="") -> bool:
    """True iff the text carries a RETAIL / catalog-price / cold-join (register/
    enroll/reserve/book) marketing signal — the 'marketing/solicitation-class'
    the durable-judgment sweep is still allowed to hide even for a registered
    kid. Reuses the fulfill detector's OWN veto regexes so the two stay in sync.
    Deterministic + fail-open (any error -> False, i.e. NOT marketing, which is
    the SAFER call: it protects the row from a registered-kid hide)."""
    try:
        full = ((title or "") + " " + (body or "")).lower()
        if not full.strip():
            return False
        # STRONG signals fire alone: unambiguous retail (store/CVS/promo/sale...),
        # a % off / $ off amount, a catalog price, or strong cold-join
        # (register/enroll/reserve-your-spot/spots filling). "order" is excluded
        # from the strong retail read here (moved to the weak-token path below).
        if (_RX_RETAIL_STRONG.search(full) or _RX_RETAIL_AMT.search(full)
                or _RX_COLD_JOIN_STRONG.search(full) or _RX_PRICE.search(full)):
            return True
        # WEAK signals ("join us" / "sign-up" / "order") are marketing ONLY with a
        # retail/price co-signal in the same text (FIX 1, 2026-07-18) — otherwise
        # they hit legit September school events (Room Parent Sign-Up, PTA Welcome
        # Coffee, Picture Day order forms).
        if _RX_SOLICIT_WEAK.search(full) and _RX_RETAIL_PRICE_COSIGNAL.search(full):
            return True
        return False
    except Exception:  # noqa: BLE001 — fail-open: treat as NOT marketing
        return False


# ===================== FAMILY-PARTICIPATION DETECTOR =====================
# Powers the default-OFF JUDGE_PARTICIPANT_FLOOR (see the flag docstring for the
# incident + why the fulfill floor cannot cover this class). The question it
# answers is the founder's own discriminator: IS A CHILD OF THIS FAMILY THE
# PARTICIPANT / SUBJECT? If yes the item belongs in the digest no matter who the
# email is addressed to.
#
# FIVE signals, two strengths. STRONG signals are evidence the family is IN the
# program; WEAK signals only say the item looks like kid-program content.
#
#   STRONG  attributed_kid  the row's child_name resolves to a REGISTERED kid.
#           kid_named       a registered kid's first name is in the TITLE.
#           enrolled_org    a roster/detected org (children.school /
#                           children.camp / camp_detection, as folded by
#                           build_kids_context) is named in the TITLE or SENDER.
#   WEAK    program_context a kid-program word in the TITLE (camp/school/class/
#                           league/team/practice/lesson/...).
#           marker_activity the title carries a week/session/season MARKER *and*
#                           a named activity beyond it — the prompt's own
#                           "Week 3: Wacky Day shows" carve-out, enforced
#                           deterministically instead of hoped for. A BARE
#                           marker ("Week 5 ends", "Session 2 starts") leaves
#                           nothing behind and is NOT a participation signal, so
#                           the founder's week-counter-is-noise ruling stands.
#
# Every signal is read off the TITLE (or the stored attribution / sender) — never
# the body. Same principle _has_fulfill_signal already documents: a catalog ad
# describes program logistics in its BODY, so a body read is what lets a
# solicitation impersonate a real item. It also stops a NEWS newsletter, whose
# body mentions "school" constantly, from tripping the context word.
#
# VETOES reuse the fulfill floor's OWN regexes so the two detectors stay in sync:
#   HARD (kill every tier)  retail/commerce, a % off / $ off amount, a catalog
#                           price, adult-non-kid (alumni/gala/road closure), an
#                           adult-age birthday, a known marketing SENDER
#                           (attribution_rules.is_marketing_sender).
#   WEAK-TIER ONLY          strong cold-join (register/enroll/reserve your spot)
#                           and the recap/newsletter class. A STRONG tier is not
#                           vetoed by cold-join on purpose: the body of a
#                           confirmation for the class your child is ALREADY in
#                           routinely says "registration", and treating that word
#                           as proof of marketing is what hid Eleanor's
#                           gymnastics class.
#
# Deterministic + fail-open (any error -> "" = no floor). No org allowlist, no
# hardcoded family/school/camp names: the org names come from the user's OWN
# roster + detected camps at call time.

# Generic ACTIVITY nouns, complementing _RX_CTX_WORDS (which is camp/school
# shaped). Class-level vocabulary only — no sport names, no org names.
_RX_ACTIVITY_WORDS = re.compile(
    r"\b(?:leagues?|teams?|practices?|rehearsals?|tryouts?|scrimmages?|"
    r"lessons?|programs?|after[- ]?school|afterschool)\b", re.I)

# WEEK / SESSION / SEASON marker phrasings, in the shapes real camp + league
# subjects actually use.
_RX_SESSION_MARKER = re.compile(
    r"\b(?:week|wk|session)\s*#?\s*\d+\b"
    r"|\b(?:week|session|semester|season|term)\s+"
    r"(?:start|starts|starting|begin|begins|beginning|end|ends|ending|"
    r"wrap|wraps|wrapping|kick[- ]?off|kickoff)\b"
    r"|\b(?:start|end|beginning)\s+of\s+(?:the\s+)?"
    r"(?:week|session|season|term)\b",
    re.I)

# Words that carry NO activity information once the marker itself is removed —
# what is left of "Week 8 ends Friday" after stripping "Week 8". Without these
# a bare marker would look like a named activity and the founder's
# week-counter-is-noise ruling would be undone.
_MARKER_FILLER = frozenset("""
start starts started starting begin begins beginning began end ends ended
ending wrap wraps wrapping up week weeks wk session sessions semester season
term monday tuesday wednesday thursday friday saturday sunday mon tue tues wed
thu thur thurs fri sat sun am pm today tomorrow tonight morning afternoon
evening next this
""".split())
_FUNCTION_WORDS = frozenset(
    "the a an of and or at for in on to with is are be by from our your".split())

# RECAP / newsletter class the founder ruled noise (2026-06-27): a daily recap,
# a photo link, a camp-news blast. Vetoes the WEAK tiers only.
_RX_RECAP = re.compile(
    r"\brecaps?\b|\bnewsletters?\b|\bblog\b|\bphotos?\b|\bhighlights?\b|"
    r"\bround[- ]?up\b|\bcamp news\b|\bweekly news\b|\bdaily (?:update|report)\b",
    re.I)

# Org-name tokens too generic to be evidence the family is in THAT org.
_GENERIC_ORG_TOKENS = frozenset("""
camp camps school schools academy center centre club clubs day days summer
spring fall winter autumn kids child children early learning youth community
program programs sports arts gym house lower upper middle high elementary
preschool nursery daycare little the and for group class classes team teams
new york city county district
""".split())


def _child_name_is_registered(child_name, kid_names) -> bool:
    """True iff the stored attribution cell (possibly comma-multi, e.g.
    'Lucie,Jack') resolves to at least one REGISTERED first name.
    'Family'/'Both'/'Unknown'/an unregistered name never count. Fail-open
    False."""
    try:
        reg = {str(n or "").strip().lower() for n in (kid_names or [])}
        reg.discard("")
        if not reg:
            return False
        for tok in str(child_name or "").split(","):
            t = tok.strip().lower()
            if not t or t in ("family", "both", "unknown"):
                continue
            first = t.split()[0]
            if first in reg:
                return True
        return False
    except Exception:  # noqa: BLE001 — fail-open
        return False


def family_org_names(kids) -> list:
    """Distinct org names the family is KNOWN to be in, read off the judge's own
    kids context: children.school + children.camp, where build_kids_context has
    already folded camp_detection's detected camps into the camp field. Split on
    ';' and ',' because that fold is semicolon-joined. Fail-open []."""
    out, seen = [], set()
    try:
        for k in (kids or []):
            if not isinstance(k, dict):
                continue
            for key in ("school", "camp"):
                raw = str(k.get(key) or "")
                for part in re.split(r"[;,]", raw):
                    p = part.strip()
                    low = p.lower()
                    if len(p) >= 3 and low not in seen:
                        seen.add(low)
                        out.append(p)
    except Exception:  # noqa: BLE001 — fail-open
        return out
    return out


def _org_match(title, sender, org_names) -> bool:
    """True iff a DISTINCTIVE token of a known family org appears in the title or
    the sender. Distinctive = alphabetic, >=4 chars, not in
    _GENERIC_ORG_TOKENS — so 'Camp'/'School'/'Academy' alone never match, but
    'Fieldston' / 'Ramapo' / 'NORY' do. Fail-open False."""
    try:
        hay = ((title or "") + " " + (sender or "")).lower()
        if not hay.strip():
            return False
        for org in (org_names or []):
            for tok in re.findall(r"[a-z]{4,}", str(org).lower()):
                if tok in _GENERIC_ORG_TOKENS:
                    continue
                if re.search(r"\b" + re.escape(tok) + r"\b", hay):
                    return True
        return False
    except Exception:  # noqa: BLE001 — fail-open
        return False


def _marker_with_named_activity(title) -> bool:
    """True iff the title carries a week/session/season MARKER *and* still names
    a real activity once the marker and its filler words are removed (>=2
    significant words). This is the judge prompt's OWN carve-out — 'Week 3:
    Wacky Day' shows, a bare 'Week 3 ends' drops — made deterministic, because
    the model demonstrably is not honoring it (four of the ten incident titles
    are marker-plus-activity). Fail-open False."""
    try:
        t = (title or "").lower()
        if not t.strip() or not _RX_SESSION_MARKER.search(t):
            return False
        stripped = _RX_SESSION_MARKER.sub(" ", t)
        words = [w for w in re.findall(r"[a-z][a-z']*", stripped)
                 if len(w) >= 2 and w not in _MARKER_FILLER
                 and w not in _FUNCTION_WORDS]
        return len(words) >= 2
    except Exception:  # noqa: BLE001 — fail-open
        return False


def participation_reason(title, description="", sender="", kid_names=None,
                         child_name="", org_names=None, evidence="") -> str:
    """Return the NAME of the family-participation signal that protects this
    item from a judge 'drop', or "" when none does.

    `evidence` — MEASUREMENT ONLY (2026-08-03). Passing 'inferred' refuses the
    `attributed_kid` credential, which lets a caller ask the counterfactual
    "would this row still be protected if its guessed label did not count?".
    NO PRODUCTION DECISION PATH PASSES ANYTHING BUT THE DEFAULT "": the
    behavior behind it (GUESS_NOT_A_CREDENTIAL) was built and KILLED before
    shipping because it reduces visibility on inability to attribute — see the
    block comment above `adult_guess_unlabel_enabled`. The two live callers
    (judge_sweep's bulk sweep, /admin/unhide-judge-participant's recovery) and
    the in-digest consumer all use the default; only the OFF-state telemetry
    counter and the read-only /admin/judge/dry-run-live enrichment pass
    'inferred', and neither can change what a customer sees. Do not wire this
    parameter into a keep/hide decision without re-litigating the kill.

    Never raises; any error returns "" (no floor -> normal judge behavior), so
    the floor can only ever be a no-op on failure, never a hide."""
    try:
        ttl = (title or "").strip()
        if not ttl:
            return ""
        low = ttl.lower()
        full = (low + " " + (description or "").lower()).strip()

        # ---- HARD vetoes: kill every tier. ----
        if (_RX_RETAIL.search(full) or _RX_RETAIL_AMT.search(full)
                or _RX_PRICE.search(full) or _RX_ADULT_NONKID.search(full)
                or _RX_ADULT_BDAY.search(full)):
            return ""
        try:
            from attribution_rules import is_marketing_sender
            if is_marketing_sender(sender):
                return ""
        except Exception:  # noqa: BLE001 — a missing check must not grant a keep
            pass

        # ---- STRONG signals: the family is IN this program. ----
        # A rescue credential must be evidence; 'inferred' is not evidence
        # (attribution_rules.EVIDENCE_INFERRED == "a guess"). Every other
        # evidence class — including ''/NULL (legacy, grandfathered) — keeps
        # the credential.
        if _child_name_is_registered(child_name, kid_names) \
                and str(evidence or "").strip().lower() != "inferred":
            return "attributed_kid"
        if _name_in(low, kid_names):
            return "kid_named"
        if _org_match(low, sender, org_names):
            return "enrolled_org"

        # ---- WEAK signals: extra vetoes before they can protect anything. ----
        if _RX_COLD_JOIN_STRONG.search(full) or _RX_RECAP.search(full):
            return ""
        if _RX_CTX_WORDS.search(low) or _RX_ACTIVITY_WORDS.search(low):
            return "program_context"
        if _marker_with_named_activity(low):
            return "marker_activity"
        return ""
    except Exception:  # noqa: BLE001 — fail-open: no floor
        return ""


def build_kids_context(db, user_id):
    """Build the judge's kids roster context — registered children PLUS the
    detected-camps fold (camp_detection) folded into every roster kid's camp
    field. Shared by the in-digest consumer AND the durable-judgment sweep so
    both reason with the IDENTICAL context (red-team F4a). Fail-open: any error
    returns whatever roster was assembled so far."""
    kids = []
    try:
        for c in (db.get_user_children(user_id) or []):
            kids.append({"name": c.get("name"),
                         "grade": str(c.get("grade") or c.get("current_grade") or ""),
                         "school": c.get("school") or "", "camp": c.get("camp") or ""})
    except Exception as _ke:  # noqa: BLE001
        print(f"[judge] kids roster load skipped: {_ke}")
    # PATTERN 3 (2026-06-27): most parents never fill children.camp, so an
    # enrolled-camp item reads as un-attributable. Feed the DETECTED camps into
    # the camp context. Detected camps are household-level -> fold their names
    # into every roster kid's camp field. Fail-open — any error leaves the
    # roster field as-is.
    try:
        _detected = []
        if hasattr(db, "get_detected_camps"):
            for dc in (db.get_detected_camps(user_id) or []):
                nm = (dc.get("camp_name") if isinstance(dc, dict)
                      else (dc[1] if isinstance(dc, (list, tuple)) and len(dc) > 1 else "")) or ""
                nm = str(nm).strip()
                if nm:
                    _detected.append(nm)
        if _detected:
            _extra = "; ".join(dict.fromkeys(_detected))
            for k in kids:
                k["camp"] = (k["camp"] + "; " + _extra) if k.get("camp") else _extra
    except Exception as _dce:  # noqa: BLE001
        print(f"[judge] detected-camps context skipped: {_dce}")
    # RELATIONSHIP LEDGER fold (LEDGER_JUDGE_ORGS, default OFF — consumer 1,
    # 2026-08-03). Same shape as the detected-camps fold directly above:
    # ledger org NAMES (enrollment-confirmed only — a mention-only org proves
    # no family tie) join every roster kid's camp field, so family_org_names
    # picks them up, _org_match does the distinctive-token match, and
    # participation_reason returns 'enrolled_org' — protecting a generic
    # "Fall Session starts!" from a ledger org against a judge drop. This is
    # the Miss Rachel "must SHOW" half: ONE historical payment row keeps every
    # later never-names-Lucie email visible. Fail-open; OFF = byte-identical.
    try:
        if _ledger_judge_orgs_enabled():
            _lentries = []
            if hasattr(db, "get_ledger_entries_for_user"):
                _lentries = db.get_ledger_entries_for_user(user_id) or []
            if _lentries:
                import family_ledger as _fl
                _lorgs = _fl.org_names_from_entries(
                    _lentries, enrollment_only=True)
                if _lorgs:
                    _lextra = "; ".join(dict.fromkeys(_lorgs))
                    for k in kids:
                        k["camp"] = (k["camp"] + "; " + _lextra) \
                            if k.get("camp") else _lextra
    except Exception as _fle:  # noqa: BLE001
        print(f"[judge] ledger-orgs context skipped: {_fle}")
    return kids


def _ledger_judge_orgs_enabled() -> bool:
    """Consumer-1 gate: BOTH the ledger master (LEDGER_ENABLED) and
    LEDGER_JUDGE_ORGS must be on (mirrors the /admin/flags chain, so the
    registry's 'effective' readout is the truth). Read at call time; fail-open
    False (= today's context, byte-identical)."""
    try:
        def _on(name):
            return (os.environ.get(name, "") or "").strip().lower() \
                in ("1", "true", "yes", "on")
        return _on("LEDGER_ENABLED") and _on("LEDGER_JUDGE_ORGS")
    except Exception:  # noqa: BLE001 — fail-open
        return False


def render_enabled() -> bool:
    return (os.environ.get("JUDGE_RENDER_ENABLED", "") or "").strip().lower() \
        in ("1", "true", "yes", "on")


def render_reconcile_enabled() -> bool:
    """Default-OFF flag (JUDGE_RENDER_RECONCILE). On = the consumer's applied
    drops (the pids it hid this send) are surfaced to the caller so the render
    input can be re-filtered against them before generate_and_send — closing the
    render/hide ordering leak where a judge-dropped row removed from the in-memory
    parsed_data was pulled back out of the DB by the today-safety-net (which only
    honors DB hide-state when the SEPARATE HIDE_AUTHORITY_ENABLED flag is on).

    OFF = byte-identical to today: the consumer still returns dropped_event_ids /
    dropped_action_ids on its summary (cheap, always), but main.py only folds them
    into the dropped-set when this flag is on. Read at call time; fail-open False."""
    try:
        return (os.environ.get("JUDGE_RENDER_RECONCILE", "") or "").strip().lower() \
            in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open
        return False


def shadow_mode() -> bool:
    """True (default) = shadow (log only). Set JUDGE_RENDER_SHADOW to an off-value
    to APPLY. Default-ON so a consumer that is enabled but not explicitly flipped to
    apply can only ever log."""
    return (os.environ.get("JUDGE_RENDER_SHADOW", "1") or "1").strip().lower() \
        not in ("0", "false", "no", "off")


_LISTS = (
    ("events", "event", True),
    ("coming_up", "event", True),
    ("action_items", "action", False),
    ("items_to_bring", "action", False),
)


def _entity_in(item: dict, is_event: bool) -> dict:
    title = (item.get("title") or item.get("task") or "")
    desc = (item.get("description") or item.get("task") or item.get("title") or "")
    date = (item.get("start_time") or item.get("date") or item.get("deadline") or "")
    return {
        "title": title,
        "sender": item.get("source_sender") or item.get("sender") or "",
        "subject": item.get("source_subject") or "",
        "excerpt": (desc or "")[:1000],
        "date": (date or "")[:10],
    }, desc


def _confident_prior_kid(item: dict) -> str:
    k = (item.get("child_name") or item.get("child") or "").strip()
    if k and k.lower() not in ("family", "both", "unknown", ""):
        return k
    return ""


def _evidence_of(item: dict) -> str:
    """Attribution evidence for a row. Fresh parsed items carry
    '_attribution_evidence'; DB-loaded rows carry 'attribution_evidence'.
    Same dual read digest_sender._v2_resolve_pill uses. '' = unknown/legacy,
    which is GRANDFATHERED (treated as grounded) exactly like the pill bar."""
    try:
        return str(item.get("_attribution_evidence")
                   or item.get("attribution_evidence") or "").strip()
    except Exception:  # noqa: BLE001 — fail-open: grandfathered
        return ""


def _render_priority_key(item):
    """Sort key approximating digest RENDER order: dated items first, soonest
    date first; undated items after. Lets the consumer judge the items most
    likely to actually render before hitting the per-list cap."""
    import datetime
    raw = (item.get("start_time") or item.get("date")
           or item.get("deadline") or "")
    s = str(raw)[:10]
    try:
        return (0, datetime.date.fromisoformat(s).toordinal())
    except Exception:
        return (1, 0)  # undated -> sorts after every dated item


def _select_judge_ids(parsed_data, per_list):
    """Return the set of id()s the consumer will judge: per LIST, the top
    `per_list` items by render priority. This SCOPES the judge to roughly the
    rendered set (~20-40 items) instead of the customer's ENTIRE merged
    backlog (300-500+ for heavy inboxes), which made each live send minutes of
    sequential AI calls and pinned the worker (2026-06-26 incident). Items
    beyond the cap pass through unjudged (fail-open: shown)."""
    chosen = set()
    for key, _kind, _is_event in _LISTS:
        lst = parsed_data.get(key)
        if not (isinstance(lst, list) and lst):
            continue
        items = [it for it in lst if isinstance(it, dict)]
        items.sort(key=_render_priority_key)
        for it in items[:per_list]:
            chosen.add(id(it))
    return chosen


def apply_judge(db, user_id, parsed_data, kids, client, model, shadow=True):
    """Run the judge over the assembled parsed_data and apply the safe contract.
    Returns a summary dict (counts + a per-item would-do list for the report).
    Mutates parsed_data (hides drops, additive attribution) ONLY when shadow=False.
    Fully fail-open: any per-item error keeps the item (show).

    SCOPED (2026-06-26): only the top render-priority items per list are judged
    (JUDGE_MAX_PER_LIST, default 20 -> <=~80 calls/send worst case), NOT the
    whole backlog. The cap must stay >= the items a digest actually RENDERS per
    section, or junk in the overflow ships unjudged. Empirically the heaviest
    real inbox (Frances ~520 backlog) renders ~21 items total (~10/section), so
    20/list keeps ~2x headroom over the render while still bounding a heavy send
    far below the 300-500 backlog that pinned the worker. Everything past the cap
    passes through untouched (shown)."""
    import judgment_layer as jl

    # HAIKU-SHADOW per-run budget marker (2026-07-30): the shadow's cap is
    # per digest run; this reset is what defines the run boundary. No-op when
    # the shadow flag is off; fail-open — never blocks a send.
    try:
        jl.shadow_begin_run()
    except Exception:  # noqa: BLE001
        pass

    summary = {"judged": 0, "show": 0, "compress": 0, "drop": 0,
               "hidden": 0, "kept_no_id": 0, "blank_kept_prior": 0,
               "attr_added": 0, "attr_corrected": 0, "errors": 0, "skipped_over_cap": 0,
               "fulfill_floor_kept": 0, "actionable_floor_kept": 0,
               "participant_floor_kept": 0,
               "guess_only_protected": 0, "adult_unlabeled": 0,
               "reviewed_stamped": 0,
               "dropped_event_ids": [], "dropped_action_ids": [],
               "shadow": bool(shadow), "items": []}

    fulfill_floor_on = _judge_fulfill_floor_enabled()
    actionable_floor_on = _judge_actionable_floor_enabled()
    participant_floor_on = _judge_participant_floor_enabled()
    # Registered kid first names — one of the fulfill-floor CONTEXT co-signals.
    _kid_first_names = []
    for _k in (kids or []):
        _nm = (_k.get("name") if isinstance(_k, dict) else "") or ""
        _nm = str(_nm).strip().split()[0] if _nm.strip() else ""
        if _nm:
            _kid_first_names.append(_nm)
    # Orgs the family is KNOWN to be in (roster school/camp + detected camps) —
    # the participant floor's enrolled_org signal. Computed once per run.
    _org_names = family_org_names(kids) if participant_floor_on else []

    try:
        per_list = max(1, int(os.environ.get("JUDGE_MAX_PER_LIST", "20")))
    except (TypeError, ValueError):
        per_list = 20
    judge_ids = _select_judge_ids(parsed_data, per_list)

    # ---- PHASE 1: judge the in-cap items IN PARALLEL (2026-06-27) ----
    # The model calls are network-bound, so a bounded thread pool gives
    # near-linear speedup despite the GIL. ONLY the scheduling of the calls is
    # parallel — Phase 2 below applies the verdicts SEQUENTIALLY in original
    # order, so every mutation (hide / additive attribution) stays deterministic
    # and the summary counts are identical to the old sequential path. Each call
    # fail-opens independently (an exception -> keep/show, never raised).
    import concurrent.futures as _cf
    _tasks, _seen = [], set()
    for key, kind, is_event in _LISTS:
        lst = parsed_data.get(key)
        if not (isinstance(lst, list) and lst):
            continue
        for item in lst:
            if isinstance(item, dict) and id(item) in judge_ids and id(item) not in _seen:
                _seen.add(id(item))
                ent_i, full_i = _entity_in(item, is_event)
                _tasks.append((id(item), ent_i, full_i))

    verdicts = {}  # id(item) -> (verdict | None, error | None)

    def _judge_one(task):
        iid, ent_i, full_i = task
        try:
            def _fetch(_e, _full=full_i):
                return _full
            v = jl.judge_entity_enriched(
                ent_i, kids, client, model, source_fetcher=_fetch, user_id=user_id)
            return iid, v, None
        except Exception as e:  # noqa: BLE001
            return iid, None, e

    if _tasks:
        try:
            _workers = int(os.environ.get("JUDGE_PARALLELISM", "6"))
        except (TypeError, ValueError):
            _workers = 6
        _workers = max(1, min(_workers, 12, len(_tasks)))
        with _cf.ThreadPoolExecutor(max_workers=_workers) as _ex:
            for _fut in _cf.as_completed([_ex.submit(_judge_one, t) for t in _tasks]):
                _iid, _v, _err = _fut.result()
                verdicts[_iid] = (_v, _err)

    # ---- PHASE 2: apply verdicts SEQUENTIALLY in original order ----
    for key, kind, is_event in _LISTS:
        lst = parsed_data.get(key)
        if not (isinstance(lst, list) and lst):
            continue
        kept = []
        for item in lst:
            if not isinstance(item, dict):
                kept.append(item)
                continue
            # USER-SUBMITTED CONTENT IS NEVER RELEVANCE-JUDGED.
            # She photographed a camp newsletter and texted it in; the act of
            # sending IS the relevance signal. The judge hid "Last Day of
            # Camp - Riverside Day Camp" (Aug 14) with reason
            # judge_relevance, so a date she had personally handed us never
            # reached her digest — the worst mistake this product can make
            # (founder, 2026-07-30). This is the same exemption already
            # applied at the parser layer (camp narrowing, grade guards) and
            # the render layer (LUP); the judge was the one relevance filter
            # still missing it. CORRECTNESS checks are untouched — only this
            # is-it-worth-showing verdict is skipped.
            if _is_user_submitted(item):
                summary["skipped_user_submitted"] = summary.get(
                    "skipped_user_submitted", 0) + 1
                kept.append(item)
                continue
            # SCOPE: only judge the render-priority head of each list; the rest
            # pass through untouched (fail-open shown). This is the hard cap that
            # keeps a heavy-inbox send at ~20-40 judge calls, not 300+.
            if id(item) not in judge_ids:
                summary["skipped_over_cap"] += 1
                kept.append(item)
                continue
            ent, full = _entity_in(item, is_event)
            verdict, _jerr = verdicts.get(id(item), (None, None))
            if verdict is None:
                # FAIL-OPEN: judge error / missing verdict -> keep (show).
                summary["errors"] += 1
                kept.append(item)
                if _jerr is not None:
                    if "sample_error" not in summary:
                        summary["sample_error"] = repr(_jerr)[:300]
                    print(f"[judge-consumer] judge failed (FAIL-OPEN keep): {_jerr}")
                continue

            rel = verdict.get("relevance", "show")
            summary["judged"] += 1
            summary[rel] = summary.get(rel, 0) + 1
            pid = (item.get("event_id") or item.get("_action_id")
                   or item.get("item_id") or "")
            prior_kid = _confident_prior_kid(item)

            # COVERAGE STAMP (2026-07-07): in APPLY mode, stamp judge_reviewed_at
            # on every row the consumer actually judged (show OR drop). This makes
            # in-digest coverage auditable and lets ops distinguish a cap-overflow
            # (never reached here -> never stamped) from a genuine judge 'show'
            # miss. Cheap idempotent UPDATE; a drop that goes on to hide re-stamps
            # harmlessly via mark_*_hidden's own reviewed stamp. Shadow mode never
            # stamps (changes nothing). Fail-open: any error leaves the row
            # unstamped and never raises.
            if (not shadow) and pid:
                try:
                    _st = (db.mark_event_judge_reviewed(user_id, pid) if is_event
                           else db.mark_action_judge_reviewed(user_id, pid))
                    if _st:
                        summary["reviewed_stamped"] += 1
                except Exception as _se:  # noqa: BLE001 — fail-open
                    print(f"[judge-consumer] reviewed-stamp failed {pid}: {_se}")

            would = {
                "list": key, "title": (ent["title"] or "")[:70],
                "relevance": rel, "prior_kid": prior_kid,
                "judge_kids": verdict.get("attribution_kids") or [],
                "sensitive": verdict.get("privacy_sensitive", False),
                "action": None,
            }

            # ---- RELEVANCE: only 'drop' hides; everything else shows ----
            if rel == "drop":
                # FULFILL-SIGNAL FLOOR (default-OFF JUDGE_FULFILL_FLOOR): the judge
                # said 'drop' but the item carries an UNAMBIGUOUS fulfill signal its
                # OWN prompt classifies as SHOW (a form due, a closure, a costume/
                # spirit day, packing/bus logistics, a performance/trip, an RSVP).
                # Camp items whose enrollment isn't in children.camp resolve to
                # Family/Unknown and the judge leans drop, mislabeling genuine
                # fulfill items. This floor ONLY downgrades a drop to a keep; it
                # NEVER creates a drop. Bare 'register/enroll' join solicitations +
                # bare week/session markers carry NO fulfill signal -> not floored
                # (the judge's correct drop stands). Fail-open: any error -> normal
                # judge behavior (the hide path below).
                _floored = False
                if fulfill_floor_on:
                    try:
                        _floored = _has_fulfill_signal(
                            ent.get("title") or "",
                            description=full or "",
                            sender=ent.get("sender") or "",
                            kid_names=_kid_first_names)
                    except Exception:  # noqa: BLE001 — fail-open: don't floor
                        _floored = False
                # ACTIONABLE FLOOR (default-OFF JUDGE_ACTIONABLE_FLOOR): a drop
                # on an ACTION the parser tagged parent_actionable==1 is refused
                # — that tag is the exact membership test of the TODO_SURFACE
                # 'Ongoing' section, so a judge drop here silently deletes the
                # to-do list the feature exists to show. Keep-only, fail-open.
                _actionable_kept = False
                if (not _floored) and actionable_floor_on and not is_event:
                    try:
                        _actionable_kept = (
                            isinstance(item, dict)
                            and str(item.get("parent_actionable")).strip() == "1")
                    except Exception:  # noqa: BLE001 — fail-open: don't floor
                        _actionable_kept = False
                # PARTICIPANT FLOOR (default-OFF JUDGE_PARTICIPANT_FLOOR): the
                # judge said 'drop' but a CHILD OF THIS FAMILY is the
                # participant/subject — the row is attributed to a registered
                # kid, names one, names an org the family is enrolled in, names
                # a kid program, or is a week-marker WITH a named activity.
                # These are addressed to the parent because the parent is the
                # registrant; that is not a reason to hide them. Keep-only,
                # fail-open (see _judge_participant_floor_enabled).
                _participant_reason = ""
                if (not _floored) and (not _actionable_kept) \
                        and participant_floor_on:
                    try:
                        _row_child = (item.get("child_name")
                                      or item.get("child") or "")
                        _row_ev = _evidence_of(item)
                        # The credential is NOT narrowed: the default evidence
                        # keeps a guessed label protecting the row (the
                        # GUESS_NOT_A_CREDENTIAL behavior was killed — see the
                        # block comment above adult_guess_unlabel_enabled).
                        _participant_reason = participation_reason(
                            ent.get("title") or "",
                            description=full or "",
                            sender=ent.get("sender") or "",
                            kid_names=_kid_first_names,
                            child_name=_row_child,
                            org_names=_org_names)
                        # OBSERVATION ONLY (no behavior in either direction):
                        # count the rows whose ONLY protection is a guessed
                        # label. This is the instrument that measured the
                        # kill's cost, and the population the real fix (the
                        # description/'details' + title-only-program_context
                        # bug) has to move. Never gates anything.
                        try:
                            if _row_ev.lower() == "inferred" \
                                    and _participant_reason == "attributed_kid":
                                _sans_cred = participation_reason(
                                    ent.get("title") or "",
                                    description=full or "",
                                    sender=ent.get("sender") or "",
                                    kid_names=_kid_first_names,
                                    child_name=_row_child,
                                    org_names=_org_names,
                                    evidence="inferred")
                                if not _sans_cred:
                                    summary["guess_only_protected"] += 1
                                    would["guess_only_protected"] = True
                                    print(
                                        f"[guess-credential] guess-only-"
                                        f"protected child={_row_child!r} "
                                        f"evidence=inferred (kept) "
                                        f"{(ent.get('title') or '')[:70]}")
                                    if hasattr(db, "log_quality_event"):
                                        db.log_quality_event(
                                            user_id=user_id,
                                            kind="pill_decision",
                                            detail="guess-only-protected")
                        except Exception:  # noqa: BLE001 — telemetry only
                            pass
                    except Exception:  # noqa: BLE001 — fail-open: don't floor
                        _participant_reason = ""
                if _floored:
                    would["action"] = "fulfill_floor_kept"
                    summary["fulfill_floor_kept"] += 1
                    kept.append(item)
                    print(f"[fulfill-floor] kept judge_relevance "
                          f"{(ent.get('title') or '')[:70]}")
                elif _actionable_kept:
                    would["action"] = "actionable_floor_kept"
                    summary["actionable_floor_kept"] += 1
                    kept.append(item)
                    print(f"[actionable-floor] kept judge_relevance "
                          f"{(ent.get('title') or '')[:70]}")
                elif _participant_reason:
                    would["action"] = "participant_floor_kept"
                    would["participant_reason"] = _participant_reason
                    summary["participant_floor_kept"] += 1
                    kept.append(item)
                    print(f"[participant-floor] kept judge_relevance "
                          f"({_participant_reason}) "
                          f"{(ent.get('title') or '')[:70]}")
                elif not pid:
                    would["action"] = "would_hide_but_no_id_keep"
                    summary["kept_no_id"] += 1
                    kept.append(item)
                elif shadow:
                    would["action"] = "would_hide"
                    kept.append(item)
                else:
                    try:
                        ok = (db.mark_event_hidden(user_id, pid, "judge_relevance")
                              if is_event else
                              db.mark_action_hidden(user_id, pid, "judge_relevance"))
                        if ok:
                            would["action"] = "hidden"
                            summary["hidden"] += 1
                            # RECONCILE (JUDGE_RENDER_RECONCILE): surface the pid we
                            # actually hid so the caller can re-filter every render
                            # list against it (the safety-net can otherwise pull the
                            # DB row back on its today-date). Recorded regardless of
                            # the flag — cheap; main.py decides whether to fold it in.
                            (summary["dropped_event_ids"] if is_event
                             else summary["dropped_action_ids"]).append(str(pid))
                            # dropped -> NOT appended to kept (recoverable in footer)
                        else:
                            would["action"] = "user_recovered_keep"
                            kept.append(item)
                    except Exception as mh:
                        would["action"] = "hide_failed_keep"
                        kept.append(item)
                        print(f"[judge-consumer] mark_hidden failed {pid}: {mh}")
            else:
                # show or compress -> keep (compress one-line render is v1.1).
                if rel == "compress":
                    would["action"] = "would_compress_kept"
                else:
                    would["action"] = "show"
                # ---- ATTRIBUTION: additive + CORRECTION, OVER-BLANK guarded ----
                jk = verdict.get("attribution_kids") or []
                if verdict.get("attribution_blank") and prior_kid:
                    # OVER-BLANK guard (kept): judge would BLANK a confident prior
                    # kid -> KEEP the prior attribution. The judge may correct a kid
                    # or fill a blank, but may NEVER erase a confident prior kid.
                    #
                    # A2 narrowing (ADULT_GUESS_UNLABEL, default OFF): the judge
                    # MAY suppress the PILL on a GUESSED prior when its
                    # adult-subject verdict contradicts it — audience in
                    # ('parent','adult') (Rail 3's audience dimension is the
                    # ONLY adultness definition) AND the row's evidence is
                    # 'inferred'. ''/NULL evidence stays grandfathered.
                    # The stored label is NOT touched: we set the render-only
                    # marker _attribution_unlabeled, which keeps the blank out
                    # of save_history_items (permanent timeline corruption) and
                    # out of _v2_effective_kid's 'family' dedup bucket (silent
                    # unrecoverable row drop). See the flag's docstring for the
                    # two measured failures this shape exists to prevent.
                    _a2_unlabel = False
                    try:
                        _a2_unlabel = (
                            verdict.get("audience") in ("parent", "adult")
                            and _evidence_of(item).lower() == "inferred"
                            and adult_guess_unlabel_enabled())
                    except Exception:  # noqa: BLE001 — fail-open: keep prior
                        _a2_unlabel = False
                    if _a2_unlabel:
                        summary["adult_unlabeled"] += 1
                        would["attr"] = f"adult_unlabel:{prior_kid}(inferred)"
                        if not shadow:
                            # RENDER-ONLY marker. child / child_name keep the
                            # real label on purpose (persistence + dedup read
                            # those); only _v2_resolve_pill honors this.
                            item["_attribution_unlabeled"] = True
                    else:
                        # OFF-state shadow counter (evidence-bar idiom): what
                        # a flip would unlabel, measurable from a day of live
                        # traffic before any flip.
                        try:
                            if (verdict.get("audience") in ("parent", "adult")
                                    and _evidence_of(item).lower() == "inferred"
                                    and not adult_guess_unlabel_enabled()):
                                print(f"[adult-unlabel] would-unlabel "
                                      f"child={prior_kid!r} evidence=inferred "
                                      f"audience={verdict.get('audience')} "
                                      f"{(ent.get('title') or '')[:70]}")
                                if hasattr(db, "log_quality_event"):
                                    db.log_quality_event(
                                        user_id=user_id, kind="pill_decision",
                                        detail="would-unlabel:adult")
                        except Exception:  # noqa: BLE001 — telemetry only
                            pass
                        summary["blank_kept_prior"] += 1
                        would["attr"] = f"kept_prior:{prior_kid}(judge_blanked)"
                elif jk and len(jk) == 1:
                    if not prior_kid:
                        # ADD a confident single kid to a blank/Family item.
                        summary["attr_added"] += 1
                        would["attr"] = f"add:{jk[0]}"
                        if not shadow:
                            item["child_name"] = jk[0]
                            item["child"] = jk[0]
                    elif jk[0] != prior_kid:
                        # CORRECT a WRONG kid (pattern 4, 2026-06-27): the judge
                        # confidently names a DIFFERENT single kid -> replace the
                        # prior. named->named only; the over-blank guard above still
                        # protects the blank direction (named->blank never happens).
                        summary["attr_corrected"] += 1
                        would["attr"] = f"correct:{prior_kid}->{jk[0]}"
                        if not shadow:
                            item["child_name"] = jk[0]
                            item["child"] = jk[0]
                    # else jk[0] == prior_kid: judge agrees -> no change.
                # multi-kid or no single confident kid -> leave as-is (logged).
                kept.append(item)

            summary["items"].append(would)
        if not shadow:
            parsed_data[key] = kept

    print(f"[judge-consumer] user={(user_id or '')[:8]} shadow={shadow} "
          f"judged={summary['judged']} (cap/list={per_list}) "
          f"skipped_over_cap={summary['skipped_over_cap']} "
          f"show={summary['show']} compress={summary['compress']} "
          f"drop={summary['drop']} hidden={summary['hidden']} "
          f"fulfill_floor_kept={summary['fulfill_floor_kept']} "
          f"participant_floor_kept={summary['participant_floor_kept']} "
          f"guess_only_protected={summary['guess_only_protected']} "
          f"adult_unlabeled={summary['adult_unlabeled']} "
          f"reviewed_stamped={summary['reviewed_stamped']} "
          f"blank_kept_prior={summary['blank_kept_prior']} "
          f"attr_added={summary['attr_added']} attr_corrected={summary['attr_corrected']} "
          f"errors={summary['errors']}")
    return summary


def maybe_run_consumer(db, user_id, parsed_data, user_email=None):
    """Entry point for main.run_digest_for_user. No-op unless JUDGE_RENDER_ENABLED.
    Builds the kids context + Anthropic client, then runs apply_judge in shadow or
    apply mode. Fully fail-open — never raises into the digest pipeline. In shadow
    mode it changes nothing; in apply mode it mutates parsed_data (recoverable
    hides + additive attribution)."""
    if not render_enabled():
        return None
    try:
        import yaml
        import anthropic
        import judgment_layer  # noqa: F401 (ensure importable before the LLM call)
        model = (yaml.safe_load(open("config.yaml")).get("claude", {}).get("model")) \
            or "claude-sonnet-4-6"
        client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"),
                                     timeout=60.0)
        # Shared roster+detected-camps context so the sweep judges with the SAME
        # context as this consumer (red-team F4a).
        kids = build_kids_context(db, user_id)
        _summary = apply_judge(db, user_id, parsed_data, kids, client, model,
                               shadow=shadow_mode())
        globals()["LAST_CONSUMER_RUN"] = {
            "ok": True, "user": (user_email or str(user_id))[:40],
            "shadow": _summary.get("shadow"), "judged": _summary.get("judged"),
            "drop": _summary.get("drop"), "hidden": _summary.get("hidden"),
            "errors": _summary.get("errors"),
            "kept_no_id": _summary.get("kept_no_id"),
            "skipped_over_cap": _summary.get("skipped_over_cap"),
            "sample_error": _summary.get("sample_error"),
        }
        return _summary
    except Exception as e:
        import traceback as _tb
        globals()["LAST_CONSUMER_RUN"] = {
            "ok": False, "user": (user_email or str(user_id))[:40],
            "error": repr(e)[:300], "tb": _tb.format_exc()[-700:]}
        print(f"[judge-consumer] skipped (non-fatal, FAIL-OPEN): {e}")
        return None
