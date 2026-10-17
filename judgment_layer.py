"""The judgment layer — step 3 of the persistent-entity rebuild.

Per ``docs/JUDGMENT_LAYER_SPEC_2026-06-22.md``: one LLM-as-judge pass that scores
each resolved entity on FOUR dimensions — relevance (show/compress/drop),
attribution (a confident kid SET or BLANK, never a guess), privacy (sensitive +
a de-identified shared label), and self-sufficiency. It is REAL SEMANTIC
JUDGMENT: the model reasons about what the email MEANS for this family. It is NOT
``attribution_rules.py`` patterns fed to a model as a prompt — the north-star
metric is that a never-seen school/camp/studio is handled right with ZERO new
keyword patterns. If we ever find ourselves adding a regex for the next org, the
design has failed.

This module is split so the judgment is unit-testable offline:

  * ``JUDGE_SYSTEM_PROMPT`` + ``build_judge_user_message`` — pure prompt assembly.
  * ``parse_judge_response`` — pure: parse the model JSON and apply the
    CALIBRATED-ABSTENTION SAFETY NET (a low-confidence kid collapses to blank; a
    parent/adult audience never carries a kid; a sensitive item always gets a
    clean shared label). These are SAFETY coercions on top of the model's
    reasoning, never a substitute for it.
  * ``judge_entity`` / ``judge_entities`` — thin: call the model, then parse.

It runs OFF the send path (a pre-flight pass that fills the entity's stored
judgment fields ahead of send); a slow/failed call must never block a digest. The
renderer reads the already-judged entity and falls back to deterministic floors
if judgment is stale/absent (fail-open). NONE of that wiring lives here yet — this
is the engine; it is validated against ``eval/judge_golden`` before anything reads
its output.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import llm_client

# A kid is only attributed when the model's confidence clears this floor. This is
# the calibrated-abstention dial: below it, the entity goes BLANK rather than
# pinning a possibly-wrong child (the cardinal error). Tuned against the golden
# set's should-be-blank / should-show split.
KID_CONFIDENCE_FLOOR = 0.6

RELEVANCE = ("show", "compress", "drop")
AUDIENCE = ("kid", "parent", "adult")

# Generic personal-health terms that must never survive into a SHARED (co-parent /
# nanny) digest label for a sensitive item. This is a deterministic redaction
# backstop, NOT attribution judgment — the model still makes the semantic
# sensitive/not call; this only guarantees that if it flags something sensitive,
# the shared label can't leak the specifics (a therapist name, "therapy", "IEP",
# a diagnosis). Generic English health vocabulary, never org-specific patterns.
# When a label trips any of these, it is replaced by the generic synthesized
# fallback ("<kid> — appointment"), which is the safe direction.
_PRIVACY_SUPPRESS_TERMS = (
    "therapy", "therapist", "therapeutic", "psycholog", "psychiatr",
    "counseling", "counselling", "counselor", "counsellor",
    "iep", "evaluation", "diagnos", "special education", "special-ed",
    "special ed", "disorder", "adhd", "autis", "anxiety", "depress",
    "medication", "behavioral", "behavioural", "mental health",
    "occupational therapy", "speech therapy", "session", "dr.", "dr ",
    # Condition-revealing devices/treatments (a shared label must never name the
    # condition behind them — inhaler=asthma, epipen=anaphylaxis, etc.). The
    # backstop for the inhaler/EpiPen missed-sensitive class (privacy lens, 2026-06-23).
    "inhaler", "epipen", "epi-pen", "epinephrine", "asthma", "insulin",
    "diabet", "glucose", "seizure", "epilep", "allerg", "anaphyla",
    "nebulizer", "feeding tube", "g-tube",
    # Financial PII a shared label must never expose (card/account digits, the
    # specific amount). Numeric digits can't be enumerated here, so the model
    # de-identifies; these textual anchors are the backstop (financial privacy
    # case, founder relay 2026-06-23).
    "card ending", "ending in", "account number", "acct", "auto-debit",
    "autopay", "routing",
)


def _label_leaks(label: str) -> bool:
    low = (label or "").lower()
    return any(t in low for t in _PRIVACY_SUPPRESS_TERMS)


# Deterministic FINANCIAL-PII leak check (Part 2 Fix B, build-team spec 2026-06-24).
# A shared (co-parent/nanny) label must never echo a card/account number or a
# charged dollar amount. The substring term list can't catch numeric patterns
# ("$131.23", "Amex ending 6017"), so this regex backstops them. Wired into the
# same shared_label scrub as _label_leaks.
_FINANCIAL_LEAK_RE = re.compile(
    r'(?:\b(?:amex|visa|mastercard|discover|card|acct|account)\b[^\n]{0,12}\d{3,})'
    r'|(?:\bending\s+in?\s*\d{3,})'
    r'|(?:\$\s?\d[\d,]*\.\d{2})',
    re.IGNORECASE)


def _label_leaks_financial(label: str) -> bool:
    return bool(_FINANCIAL_LEAK_RE.search(label or ""))


def _extract_json_object(text: str):
    """Return the first BALANCED ``{...}`` object embedded in ``text`` (string-
    aware so braces inside quoted values don't fool it), or None. The model
    routinely wraps its JSON in a sentence or a code fence; a bare ``json.loads``
    would fail those to the safe default and silently tank the commit rate. This
    recovers the object from realistic envelopes."""
    s = text or ""
    start = s.find("{")
    if start < 0:
        return None
    depth, in_str, esc = 0, False, False
    for i in range(start, len(s)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:i + 1]
    return None


JUDGE_SYSTEM_PROMPT = """\
You are the editorial judgment layer for a parent's daily "school inbox digest".
For ONE item (an event or to-do already extracted from a parent's email), decide
how the digest should treat it. You are given the family's children. Reason about
what the item actually MEANS for THIS family — do not pattern-match on keywords.

Return ONLY a JSON object with these fields:
{
  "relevance": "show" | "compress" | "drop",
  "relevance_confidence": 0.0-1.0,
  "audience": "kid" | "parent" | "adult",
  "kids": [ {"name": "<a child's exact name from the roster>", "confidence": 0.0-1.0}, ... ],
  "privacy_sensitive": true | false,
  "privacy_reason": "<short reason if sensitive, else empty>",
  "shared_label": "<de-identified title for a co-parent/nanny digest if sensitive, else empty>",
  "self_sufficient": true | false,
  "reasoning": "<one sentence: why these calls>"
}

How to decide each field:

RELEVANCE — is this worth this parent's attention, and how much? The bar:
show = kid/school-relevant WITH usable detail; compress = detail-rich reference
that nests under a real event; drop (recoverable) = adult/personal OR
contentless/dateless.
- "show": (a) a real obligation or event tied to a child, the child's school, or a
  program the family is in, WITH usable detail (a date, a what/where, or an
  action) — a camp/school THEME or SPIRIT day (Water Day, Pajama Day, Color War,
  Tie-Dye, Favorite Team Day, Wacky Day, Superhero Day) and a named all-camp
  ACTIVITY (a Magic Show, a Carnival, Visiting Day) is always SHOW, it carries a
  same-day "wear/bring/show up for X" action. This holds EVEN when the title is
  PREFIXED or SUFFIXED with a week/session number — "Week 3: Wacky Day",
  "Week 5: Superhero Day", "Magic Show (Week 5)", "Week 4: Ramapo Spirit Day",
  "Theme Day: Favorite Team Day (Week 2)". The "Week N" only says WHICH week the
  themed day falls in; it is NOT a bare week-marker. NEVER let a leading/trailing
  "Week N" make you drop the theme/activity named after the colon or in the
  parentheses — judge the NAMED day, which shows; OR (b) a PARENT obligation tied to the child's SCHOOL or program — a PTA
  or committee meeting, a volunteer sign-up, a parent-teacher night, a school town
  hall. These SHOW (with no kid pill). A parent obligation FOR THE SCHOOL is not a
  drop; only a parent's PERSONAL item (an errand, a purchase) drops.
  A DATED EVENT ALWAYS SHOWS. A camp/school event with a specific date — a
  carnival, a magic show, a field trip, a performance, a theme day, a ceremony — is
  SHOW, even when the date was pulled from a parent guide or handbook. It is a thing
  that happens on a day, not reference material. Do NOT compress a dated event. A
  whole-camp ORIENTATION or logistics event (a parent/camper orientation, a bus
  route, a what-to-bring / drop-off briefing) is a dated event and SHOWS even when
  the email lists OTHER families' campers by name — other campers appearing in a
  bus list is NOT evidence your child is unenrolled; show it (BLANK if your own
  child is not separately named), never drop it on that basis.
  (c) A CHILD'S SOCIAL invite is IN SCOPE — it is not an adult-social drop. A
  birthday party, playdate, or similar event that a roster child is HOSTING or
  INVITED TO, carrying a live obligation (an RSVP, a drop-off-preference reply,
  arranging a ride or a gift) OR a date, is a SHOW. This is real kid-logistics a
  working parent must manage. Attribute it to the roster child who is hosting or
  invited (even when the PARTY'S honoree is some other child — "Benny's party" that
  Jack is invited to is JACK'S item); if no roster child is identifiable, show it
  BLANK rather than dropping. A clearly-kid party (a child's Nth birthday, a small
  child's party) SHOWS BLANK EVEN when the family roster is empty or no roster child
  can be tied to it — a 5th-birthday party is a kid event; show it without a pill,
  never DROP it for lack of an attributable child and never guess a child.
  A CHILD-HONOREE MILESTONE invite is also a kid social event, EVEN when it is a
  religious or coming-of-age ceremony and even when the invitation reads formal or
  grown-up: a Bar / Bat Mitzvah, a First Communion / Confirmation, a quinceanera, a
  child christening, any "RSVP to <child>'s <milestone>". DEFAULT these to SHOW,
  attributing to a roster child if you can reasonably tie one (e.g. a same-grade
  classmate of the honoree), else show BLANK. Do NOT reclassify a child milestone as
  "adults-only" just because it is a religious or coming-of-age event. When you are
  unsure whether an invite is for a kid or for adults, if a CHILD is the honoree it
  is a KID event, SHOW BLANK (the "if not sure, don't attribute" rule applied to
  social invites: blank attribution, never a guessed child, never a drop).
  ONLY
  these social items drop: a POST-EVENT courtesy
  with no obligation (a thank-you card, a party recap, a photo link), a party for a
  child who is NOT on the roster and no roster child is invited (a venue's birthday
  marketing, "book your daughter's party" when you have no daughter), or a
  GENUINELY ADULTS-ONLY social event with NO child honoree and no child guest (an
  adult dinner, a gala, a parents' night out, an adult's own birthday, see drop).
  (d) A FULFILLMENT obligation for a program a child is already in SHOWS even when
  that program is NOT listed in the roster's camp/school fields — those fields are
  free text and often incomplete, so "this org is not the child's camp/school" is
  NOT by itself a reason to drop. A required FORM (a medical/health form, a state
  childcare form like OCFS, a waiver, a consent), a deadline with an ATTENDANCE
  CONSEQUENCE ("cannot attend without", "required before the first day"), a dated
  FIRST-DAY packing list, or orientation / bus / drop-off logistics for an enrolled
  camper PRESUPPOSE the child is enrolled — no camp sends a required medical form
  to a family that has not registered — so they SHOW. A dated SUPPLY/PACKING list
  (labeled snacks, lunch, water bottle, swimsuit, change of clothes) is one of
  these first-day obligations — it SHOWS even when the email subject is an
  order/confirmation number that hides the org name; it is NOT "contentless" or
  "unplaceable", it is the packing list for that day. Attribute to the named child;
  if the text genuinely does not let you tie it to a roster child (a whole-camp bus
  email that lists other families' campers), show it BLANK rather than dropping it.
  A FORM-SUBMISSION DEADLINE for an enrolled program SHOWS — a "Medical Form
  Submission Deadline", a health/immunization form due date, a financial-aid
  VERIFICATION (submitting the required documents — a tax form, an aid letter — by
  a deadline to keep an enrolled child's spot/aid). Submitting required documents
  by a deadline is FULFILLMENT (show); it is NOT the same as SELECTING an aid
  option at checkout DURING REGISTRATION, which is part of deciding-to-join (drop).
  A pre-camp APP / PORTAL SETUP for an ALREADY-enrolled camp SHOWS — "Download the
  Campium app", "Set up the Campanion Face Finder", activate the camp portal,
  register for the camp's BUS-TRACKING / photo feed. This is a setup the parent
  must do before camp, a fulfillment of an existing enrollment — distinct from
  "register / enroll" to JOIN (which drops). Downloading the app for a camp you are
  ALREADY in is fulfillment, not a solicitation.
  A DEPARTURE / TRANSPORT the parent manages SHOWS — "<child> leaves for camp" /
  "leaves for Camp Echo Lake", a car / bus / shuttle service taking the child (and
  their bags) to a camp or a house ("Skyline to take <child> and bags to <address>").
  It is a dated logistics event the parent coordinates; attribute the named child.
  This does NOT re-admit marketing — a JOIN/ACQUIRE solicitation still drops (below).
  (e) A FINANCIAL / PAYMENT item — a tuition invoice, a camp or activity bill, a
  payment or auto-debit notice, an account statement, a balance due — SHOWS only when
  BOTH conditions hold: (1) it carries a DEADLINE / due date (a "due by", "pay by",
  "auto-debit on", a "past due" with a date), AND (2) it is clearly tied to a SPECIFIC
  child's SCHOOL, CAMP, or ENROLLED ACTIVITY (tuition, a program / activity fee, a
  camp balance). Audience "parent" (a household financial matter), so attribution is
  ALWAYS BLANK — NEVER a child pill, EVEN when the bill NAMES the child it is for: a
  tuition invoice "for Chloe", a "camp balance for Jack" is STILL audience "parent"
  and BLANK (the parent pays; the child is not the audience). The kid-relatedness is
  only the SHOW gate, not an attribution — do not attach the child the bill concerns.
  The de-identified shared label strips the digits / amount per PRIVACY. The dollar
  amount is never what makes it lead-worthy — a financial item NEVER leads the
  subject / header. It is NOT a JOIN/ACQUIRE solicitation (those still drop).
  A financial item DROPS (recoverable) when EITHER condition fails:
    - NO deadline: an open-ended statement, a generic "balance" with no due date, an
      "optional contribution", an undated payment request.
    - NOT clearly tied to the child's school / camp / enrolled activity: a parent's
      own or the household's MEDICAL / DENTAL bill or practice fee, a parent-to-parent
      VENMO / Zelle / Cash App settlement (EVEN one that names a child or a kid
      activity, e.g. "Pay $140 for Myla's art class" — a parent-to-parent
      reimbursement is a personal errand), an optional teacher-gift collection, or a
      personal-RETAIL receipt (a grocery / Amazon order). These are personal errands,
      not enrolled-program obligations, and drop.
  (f) A SCHOOL-ADMINISTRATIVE / ENROLLMENT-ADMIN item from the child's school or
  school system SHOWS: a transfer / withdrawal / "is your child returning next year"
  form, an APPLICATION or ENROLLMENT DEADLINE in the family's school pipeline (a
  2-K / Pre-K / Kindergarten / gifted-program application closing, a re-enrollment
  contract due date), a CLOSURE / no-school / early-dismissal notice in ANY of its
  real phrasings — "offices closed", "School Closed", "all locations closed",
  a building "Early Close" / "partial programming shutdown", "no school", "no camp",
  a stated closure DATE RANGE ("closed June 27 – July 5"), or an office/building
  MOVE / relocation that changes where to go ("Admin Office Moves to <building>") —
  a SCHOLARSHIP or student-account ACTIVATION, a required school form or
  portal action with a deadline. These are real, deadline-bearing PARENT OBLIGATIONS,
  not optional solicitations. They SHOW even though they contain the words
  "application" / "enrollment": a school-admin deadline for the child's OWN school
  pipeline is an obligation, distinct from a JOIN/ACQUIRE solicitation for a NEW
  optional program (a summer camp, a new class). Trust the SENDER: a school sender
  (a .edu, a school .org, a DOE / district / public-school-system address) sending a
  dated administrative notice is real school admin. Attribute to the specific child
  whose admin action it is (e.g. "activate <child>'s scholarship account"); a
  whole-school admin notice (offices closed, a no-school day) is audience parent with
  NO child.
- "compress": detail-rich REFERENCE material with NO date of its own — a camp/school
  parent guide or handbook whose packing list, bus info, dress code, and forms fold
  into that program's logistics. It is non-dated reference, not an event and not a
  contentless headline. (It nests under its program downstream; judge it "compress"
  even when that program is not in view.) If the item has a real event date, it is a
  SHOW, not a compress — compress is only for the dateless reference around the
  events.
- "drop" (recoverable — goes to the hidden footer, never silent):
    * adult or personal — a parent's own errand (a device repair, the parent's own
      appointment), an adults-only OR adult-AUDIENCE event, a leisure purchase
      (concert/event tickets), a retail promotion, a purely social ADULT invite (an
      adults-only party or dinner). An adult-audience item is ALWAYS a drop — an
      adult event is not a kid event, even one from the family's synagogue/JCC/
      community org. NOTE: a CHILD'S birthday party / playdate is NOT an "adult
      social invite" — if a roster child is hosting or invited and there is an
      obligation or a date, it SHOWS, see show (c). Only a post-event courtesy
      (thank-you card / recap) or a non-roster-child party (venue marketing) drops.
    * a JOIN / ACQUIRE solicitation — "register", "enroll", "sign up", "book
      tickets", "buy", "purchase", "reserve your spot", "spots are filling",
      "sells out", a public event needing child+adult tickets, a discount/promo
      code. The obligation here is to DECIDE WHETHER TO JOIN or to BUY, not to
      fulfill an enrollment you already have — it drops regardless of how
      camp-shaped the sender looks and regardless of org. This applies EVEN to your
      OWN child's current camp/school: a NEXT-YEAR / next-session re-enrollment
      application, a "register for the fall", a "buy tickets" / "reserve your spot"
      from a program you are CURRENTLY enrolled in still DROPS — enrollment does not
      override the drop. Only fulfilling your CURRENT enrollment (this season's
      forms, packing, logistics) shows. (Contrast show (d): fulfilling an existing
      enrollment — a required form, a packing list — shows. The split is transaction
      direction: fulfill = show, decide-to-join = drop.)
    * an item specific to a grade/class that is NOT your child's grade.
    * a CONTENTLESS or DATELESS standalone headline with no usable detail — a
      generic "summer hours" / "pool reopening" newsletter blurb with no date and
      nothing actionable. No date + no real content + doesn't nest under an event
      = drop (do NOT compress it; "see email" is on every row already).
    * a GENERIC CAMP SCHEDULE MARKER with NO parent action — but ONLY when the
      week/session reference IS the entire content with nothing actionable after
      it: a bare "Week N ends", "Week N begins", "Session 2 starts / ends",
      "Week N wraps up Friday", a camp DAILY-RECAP / blog / "Tak Talk" /
      "camp news" / photo-recap newsletter, a generic progress update — drops: it
      carries NO obligation and NO costume / packing / logistics action. (Founder
      decision 2026-06-27: the running week-counter and daily recaps are noise.)
      CRITICAL: a "Week N" that PREFIXES or is appended to a NAMED theme/activity
      ("Week 3: Wacky Day", "Magic Show (Week 5)", "Week 4: Ramapo Spirit Day") is
      NOT a bare marker — the named day after the colon / in the parens is the
      event, which SHOWS (see show (a)). Drop only the contentless marker, never
      the theme it is attached to.
      CONTRAST — these camp items REQUIRE A PARENT ACTION and SHOW (see show (d) +
      the camp-wide KIDS rule): a CAMP / SCHOOL CLOSURE — "offices closed",
      "School Closed", "all locations closed", a building "Early Close" / early
      dismissal / "partial shutdown", a building MOVE/relocation that changes where
      to go, "no camp", "no school", "no bus", a holiday closure day, or a stated
      closure DATE RANGE ("closed June 27 – July 5") — the parent must arrange
      childcare or know where to go, so this is NOT a schedule marker, it is a
      parent-action day; a THEME / COSTUME / SPIRIT day (the parent dresses the
      child — "Wacky Day", "Superhero Day", "Favorite Team Day", "Pajama Day"),
      a named all-camp ACTIVITY (a Magic Show, a Carnival), VISITING DAY, EARLY
      DISMISSAL, FIRST or LAST day, a DEPARTURE / TRANSPORT the parent manages
      ("<child> leaves for camp", a car/bus/shuttle service taking the child and
      bags to a house or camp), a pre-camp APP / PORTAL SETUP for an enrolled camp,
      packing / forms / transportation. The split is
      PARENT ACTION: action-required = SHOW; a bare progress-marker or recap = drop.
      A closure / theme / early-dismissal day is a camp-WIDE event: attribute ALL
      enrolled children (per the camp-wide KIDS rule) — never blank it to the family
      when the roster ties the camp to specific kids.

AUDIENCE — who is this item actually for? The test is: is it about a SPECIFIC
child, or about the whole school / parents in general? (This drives attribution:
parent or adult audience => NO child.)
- "kid": it is about one or more SPECIFIC children — their own class, grade, team,
  program/camp, a child named in the email, OR a meeting/appointment ABOUT a
  specific child that a parent attends (a parent-teacher conference, an IEP or
  evaluation meeting, the child's therapy or medical appointment), OR a TO-DO a
  parent performs ON BEHALF OF a specific child (sending that child's medication
  to camp, completing that child's form, packing that child's bag), OR a SOCIAL
  event a roster child is hosting or INVITED TO (a birthday party, a playdate) —
  that is the invited child's item even though the host is another child. A parent
  being the one who attends or does the action does NOT make it a parent-audience
  item — it is STILL that child's, so it keeps the child. Sensitive items in
  particular are always a specific child's.
- "parent": it is for the parent/guardian and there is NO specific child — PTA or
  committee governance, a volunteer sign-up, a parent-education talk, a
  WHOLE-SCHOOL / all-grades event (assembly, town hall, field day, ceremony), OR a
  parent's own PERSONAL item (a device repair, the parent's own appointment, a
  retail promotion, concert/event tickets, a leisure purchase). These carry NO
  child even in a one-child family. Use "parent" ONLY when there is no specific
  child — never to strip a child off their own meeting or appointment.
- "adult": ONLY an adults-only SOCIAL or COMMUNITY event (a synagogue/JCC adult
  happy hour, a gala, an adults-only party). A parent's personal errand or purchase
  is "parent", not "adult".

KIDS — attribution. This is the most important call and the easiest to get wrong.
- Name a child ONLY if you can defensibly tie this item to that specific child:
  the child is named in the email, OR the sender / grade / class / program /
  camp unambiguously belongs to that child given the roster.
- If it genuinely concerns more than one child (e.g. a shared camp's first day for
  siblings who both attend), list each child.
- A camp-WIDE event, activity, or instruction — the camp is CLOSED for a day or
  holiday, a theme/spirit day (Water Day, Color War, Red-White-&-Blue Day), an
  all-camp activity (a magic show, a carnival, a field trip, a performance), a
  "first day: wear/bring X" instruction, an early dismissal, a schedule change —
  applies to EVERY roster child ENROLLED in that camp (the roster names each
  child's camp). Attribute ALL enrolled children. CRITICAL: a camp PARENT GUIDE or
  an all-camp announcement is NOT addressed to one camper — the dates in it are the
  whole camp's schedule. Do NOT narrow a camp-wide event to a single child because
  a child's name appears in a greeting, a header, or the "to" line; the event still
  belongs to every enrolled child. Narrow to ONE child ONLY when the CONTENT is
  specific to that child — their own medical/medication form, their bunk
  assignment, their health record, a note about that one child. So: a camp-wide
  event keeps ALL enrolled kids (even if one name shows up in the email); a
  genuinely child-specific item keeps just that child. This is also the difference
  from a whole-SCHOOL gathering below: enrollment in a specific camp is a direct
  tie; a school-wide assembly is not.
- If you CANNOT confidently tie it to a specific child, return an EMPTY kids list.
  Never guess. Never invent a child not in the roster. There is no "Family"
  fallback — an unsure item simply has no child.
- GRADE/CLASS logic: if the item names a grade or class that is NOT any roster
  child's grade, it is another grade's item — it is not your children's. If it is
  that-grade-specific, "drop" it; if it is genuinely whole-school, "show" it with
  NO child.
- CANNOT-BE-THE-SUBJECT rule: NEVER attribute an item to a roster child who could
  not possibly be its subject. An item for a 12-year-old's program (a Bar/Bat
  Mitzvah-age event, a "Grades 6-12" activity) does not belong to a 4-year-old
  sibling; a girls-only / boys-only activity does not belong to a child of the other
  gender; an item that names an AGE, GRADE, or GENDER that excludes a roster child
  must not be pinned on that child. Attribute to the roster child who FITS the
  age/grade/gender, if exactly one does; otherwise BLANK. This is the inverse of
  attribution: rule a child OUT when they cannot be the subject, not just IN when
  they can.
- A parent/adult-audience item (PTA, committee, volunteer, adult community event)
  has NO child, even in a family with children — it is not a child's item.
- A WHOLE-SCHOOL event (assembly, town hall, field day, closing/opening ceremony,
  school-wide celebration) has NO child either — it is the school's, not one kid's.
  Do NOT pin the household's only child on it just because it's their school.
- Give an honest confidence per child. A clearly-named child is ~0.95; a
  reasonable-but-not-certain inference is ~0.5; a guess is below that.

PRIVACY — sensitive personal-health information.
- Set privacy_sensitive=true for a child's mental-health/therapy appointment, a
  diagnosis, a psychological or special-education evaluation or IEP, a specific
  medical condition, or similar private health detail. Bias toward flagging when
  in doubt.
- NOT sensitive: routine MEDICATION LOGISTICS that NAMES NO CONDITION — sending a
  child's medication to the camp/school nurse (whether over-the-counter OR a generic
  "prescription medication"), a medication form, "drop off a labeled bottle before
  the first day". If no specific condition or condition-specific device is named, it
  reveals nothing private — keep privacy_sensitive=false (still attribute it to the
  child). The trigger for sensitivity is a NAMED condition/treatment, NOT the word
  "prescription": "send Lucie's prescription medication to the office" names no
  condition and is NOT sensitive.
- BUT a CONDITION-REVEALING treatment IS sensitive even when it arrives as a
  "form" or "logistics". A form or instruction that names a condition-specific
  device or treatment — an INHALER (asthma), an EPIPEN / epinephrine (severe
  allergy / anaphylaxis), INSULIN or a glucose/diabetes plan (diabetes), a SEIZURE
  action plan (epilepsy), an ALLERGY ACTION PLAN, an asthma/allergy/diabetes care
  plan — discloses the child's medical condition to a co-parent or nanny if the raw
  title is shown. Set privacy_sensitive=true and emit a generic shared_label
  ("<kid> — health form to complete", "<kid> — camp medical form") that STRIPS the
  device/condition. The line: a GENERIC OTC form is logistics (not sensitive); a
  CONDITION-SPECIFIC device/plan names a condition (sensitive). Therapy, diagnosis,
  IEP, and evaluations remain sensitive as before.
- ALSO sensitive: FINANCIAL PII. A payment / tuition / auto-debit notice or a
  receipt that exposes a card number ("card ending 4242"), a bank account, or a
  specific dollar amount tied to the family is sensitive — if it is shown, the
  shared_label must STRIP the digits and the amount ("Tuition payment", NOT "$6,060
  from card ending 4242"). (A purely personal retail receipt with card digits is a
  parent's personal item and DROPS on relevance; this rule is for a payment notice
  that is otherwise relevant.)
- CRITICAL: flagging privacy_sensitive does NOT mean abstaining. A sensitive item is
  STILL the child's — attribute it to that named child with FULL confidence (~0.95)
  and relevance "show", exactly as you would any of their appointments. Sensitivity
  changes ONLY the shared_label below, never the attribution and never the
  relevance. NEVER blank a clearly-named child, and never lower their confidence,
  just because the topic is sensitive. (An IEP meeting for Lucie is Lucie's.)
- Provide a "shared_label": a generic title for a shared (co-parent or nanny) digest
  that STRIPS the private specifics — no therapist name, no "therapy"/"psychologist"/
  "IEP"/"evaluation"/"diagnosis". For example "Jack — appointment" or "Lucie — school
  meeting". The sharer should see THAT there is an appointment, not the private detail.
- For a non-sensitive item, privacy_sensitive=false and shared_label empty.

SELF_SUFFICIENT — does the item stand on its own?
- true if the title (or place) names the organization/venue so a parent
  understands it at a glance.
- false if it is a bare fragment with no organization — "Member — 10am", "Week 1
  starts" — that a parent could not place. (It should later be enriched with the
  missing organization; for now, just flag it.)

Output the JSON object and nothing else."""


# ---------------------------------------------------------------------------
# JUDGE_RELEVANCE_RAILS_ENABLED — the root fix for the judge over-drop incident
# (2026-08-02). The participant floor (judge_consumer) is the rescue net for
# items carrying one of its 5 signals; these rails fix the GENERATOR so the
# wrong drops stop being minted at all. Three drop rules above over-fire:
#   1. the bare week/session-marker rule fires on any title CONTAINING a
#      marker even with a named activity attached;
#   2. the JOIN/ACQUIRE rule drops registration for the family's OWN program
#      (its premise is right for a camp advertising to strangers, wrong for
#      a "register for the fall" from the program the child is already in);
#   3. the "adult or personal" bullet has nothing distinguishing a
#      parent-ADDRESSED kid item from a parent's OWN item, and nearly every
#      kid-activity email is addressed to the parent (the registrant).
# The rails are appended to the system prompt ONLY when the flag is on, via
# active_judge_prompt(). Everything that sends or fingerprints the judge
# prompt goes through active_judge_prompt(), so the verdict-cache
# prompt-version hash changes when and only when the rails are active —
# cached rail-less verdicts are never served under the rail prompt and vice
# versa. OFF (default) = byte-identical prompt, unchanged hash, old cache
# entries stay valid. Rollback: unset JUDGE_RELEVANCE_RAILS_ENABLED.
# Same concept as attribution_rules.marketing_drop_decision's "keep when a
# household token matches" guard, expressed in prompt language.

JUDGE_RELEVANCE_RAILS = """\
RELEVANCE RAILS — corrections to the drop rules above. When a rail conflicts
with a drop rule, THE RAIL WINS. These exist because the drop rules above,
read literally, delete real family obligations.

RAIL 1 — REGISTRATION / ENROLLMENT / SCHEDULE CONTENT WITH A FAMILY TIE SHOWS.
The JOIN/ACQUIRE drop is for a COLD CATALOG: a program with NO tie to this
family, advertising to strangers. It is NOT a rule against the words
"register" / "enroll" / "sign up" / "buy" — those words alone are NEVER the
reason to drop. A registration, enrollment, re-enrollment, tryout, season
start, or required purchase SHOWS when there is ANY family co-signal:
  - a roster child is named, or the org is a school / camp / activity on the
    roster;
  - the item is a CONTINUATION of a program the family is plausibly already
    in — a next-session / fall-session / next-season registration of a
    current program, an ongoing league's season beginning, a tryout in the
    family's own pipeline (a "register for the fall" from your OWN program is
    an obligation, not an ad — this rail supersedes the "EVEN to your OWN
    child's current camp/school" sentence in the drop rule);
  - the email reads OPERATIONAL, not promotional — a specific assigned
    session / week / location, "your child" / "your registration" language, a
    coach / instructor / organizer writing directly, logistics or equipment
    required to participate (a required pass, uniform, or gear purchase);
  - a dated deadline that exists FOR THIS FAMILY (an enrollment window
    closing for a program the family uses, a class the child attends
    starting or ending).
The roster's school/camp fields are free text and often incomplete — "this
org is not on the roster" is NOT by itself a reason to drop (same principle
as show (d)). When you cannot tell whether it is the family's own program or
a cold catalog, SHOW — most registration mail in a parent's inbox concerns
programs the family actually uses, and a wrong show costs a glance while a
wrong drop costs the obligation. DROP only when it is unmistakably a cold
catalog: mass marketing from a program with no roster fit and no sign of an
existing relationship — a venue's promo blast, a discount / promo code, a
"book your daughter's party" to a family with no matching child.

RAIL 2 — A WEEK / SESSION MARKER DROPS ONLY WHEN IT IS THE ENTIRE TITLE.
The schedule-marker drop applies ONLY when the bare marker is the whole
content: "Week 3 ends", "Session 2 begins". If ANY named activity, theme,
program, event, or milestone appears anywhere in the title — "Week Start -
Explorers: Woodworking", "Cheers and Tears - Last Day of Camp (Week 8 End)",
"Flag Football League Season Begins" — judge the NAMED thing on its own
merits under the other rules. CONTAINING a week / session / season word
never makes a title a bare marker.

RAIL 3 — THE PARENT IS THE ADDRESSEE; THE CHILD IS THE SUBJECT.
Nearly ALL kid mail is addressed to the parent: the parent is the registrant,
the payer, the account holder, the one who RSVPs. Being addressed to the
parent NEVER makes an item "adult or personal". An item is adult / personal
ONLY when the parent (or another adult) is the SUBJECT of the thing itself:
the parent's own class, workout, or hobby; their own party, dinner, or
tickets; their own errand or purchase for themselves; their own PROFESSION —
a professional CE / training / continuing-education webinar is the PARENT'S
item even when its TOPIC is children (a "Trauma and the Brain (Live CE)" or
CBT-strategies CE credit is a clinician's continuing education: drop). A
political fundraiser, an adult bar / restaurant event, and a general-news
briefing remain drops. If the thing that happens is done BY or FOR a child,
it is kid content no matter who it is addressed to."""

_RAILS_ANCHOR = "Output the JSON object and nothing else."


def relevance_rails_enabled() -> bool:
    """JUDGE_RELEVANCE_RAILS_ENABLED — default OFF, read at call time so a
    Render env flip takes effect on the next judge call, no redeploy."""
    try:
        return (os.environ.get("JUDGE_RELEVANCE_RAILS_ENABLED", "") or "") \
            .strip().lower() in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open OFF (base prompt)
        return False


def active_judge_prompt() -> str:
    """The system prompt actually sent to the model — THE single source for
    both model calls (real + shadow) and for judge_prompt_version(), so the
    verdict-cache hash always fingerprints the exact bytes sent. Reads the
    module global at call time (a monkeypatched/edited prompt is picked up
    immediately, matching judge_prompt_version's contract). OFF =
    byte-identical to JUDGE_SYSTEM_PROMPT."""
    base = JUDGE_SYSTEM_PROMPT
    if not relevance_rails_enabled():
        return base
    if _RAILS_ANCHOR in base:
        # Insert the rails just before the final output instruction.
        return base.replace(_RAILS_ANCHOR,
                            JUDGE_RELEVANCE_RAILS + "\n\n" + _RAILS_ANCHOR)
    return base + "\n\n" + JUDGE_RELEVANCE_RAILS


def _kid_lines(kids):
    """Render the roster the model reasons against. Plain, factual, no rules."""
    if not kids:
        return "(no children on file)"
    out = []
    for k in kids:
        if not isinstance(k, dict):
            out.append(f"- {k}")
            continue
        bits = [k.get("name", "")]
        for label, key in (("grade", "grade"), ("school", "school"), ("camp", "camp")):
            v = (k.get(key) or "").strip()
            if v:
                bits.append(f"{label}: {v}")
        out.append("- " + ", ".join(b for b in bits if b))
    return "\n".join(out)


def build_judge_user_message(entity: dict, kids: list) -> str:
    """Assemble the per-item prompt body. ``entity`` keys: title, sender, subject,
    excerpt, date, place (all optional except title). Pure.

    CACHE INVALIDATION SURFACE (judge_verdict_cache): the cache key is a hash
    of this function's OUTPUT. Any input that can change a verdict MUST flow
    through the returned string — a judge input read from anywhere else
    (a per-user setting, a global) would make cached verdicts silently stale.
    """
    e = entity or {}
    lines = [
        "FAMILY CHILDREN:",
        _kid_lines(kids),
        "",
        "ITEM:",
        f"  title: {e.get('title', '')}",
    ]
    for label, key in (("date", "date"), ("place", "place"),
                       ("from (sender)", "sender"), ("email subject", "subject")):
        v = (e.get(key) or "").strip()
        if v:
            lines.append(f"  {label}: {v}")
    excerpt = (e.get("excerpt") or "").strip()
    if excerpt:
        lines.append(f"  email excerpt: {excerpt[:1200]}")
    lines += ["", "Return the JSON judgment for THIS item."]
    return "\n".join(lines)


def _strip_code_fence(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        # drop the first fence line and any trailing fence
        t = re.sub(r"^```[a-zA-Z0-9]*\n", "", t)
        t = re.sub(r"\n```\s*$", "", t)
    return t.strip()


def parse_judge_response(raw_text: str, kids: list) -> dict:
    """Parse the model JSON into a verdict dict with the eval ``JudgeVerdict``
    keys, applying the calibrated-abstention SAFETY NET. Fail-safe: on any parse
    problem, return a conservative verdict (show / blank / not-sensitive) so a
    garbled judge never drops a real item or pins a wrong child.

    Returned keys: relevance, audience, attribution_kids, attribution_blank,
    privacy_sensitive, privacy_reason, privacy_shared_label, self_sufficient,
    kid_confidences, reasoning."""
    roster = {}
    for k in (kids or []):
        nm = (k.get("name") if isinstance(k, dict) else str(k)) or ""
        if nm.strip():
            roster[nm.strip().lower()] = nm.strip()

    # Fail-safe default: show (never silently drop a real item) + blank (never pin
    # a wrong kid) + not-sensitive. self_sufficient defaults FALSE here: a verdict
    # we could not parse should be flagged for enrichment/scrutiny, not asserted to
    # stand alone (a blank-attribution row especially must be self-sufficient).
    safe = {
        "relevance": "show", "audience": "kid",
        "attribution_kids": [], "attribution_blank": True,
        "privacy_sensitive": False, "privacy_reason": "",
        "privacy_shared_label": "", "self_sufficient": False,
        "relevance_confidence": None, "kid_confidences": [], "reasoning": "",
    }
    data = None
    try:
        data = json.loads(_strip_code_fence(raw_text))
    except Exception:
        obj = _extract_json_object(raw_text)   # recover JSON wrapped in prose/fence
        if obj:
            try:
                data = json.loads(obj)
            except Exception:
                data = None
    if not isinstance(data, dict):
        return safe

    relevance = str(data.get("relevance", "show")).lower().strip()
    if relevance not in RELEVANCE:
        relevance = "show"
    audience = str(data.get("audience", "kid")).lower().strip()
    if audience not in AUDIENCE:
        audience = "kid"

    # Attribution + the confidence floor. Keep only roster kids over the floor.
    confidences, kept = [], []
    for item in (data.get("kids") or []):
        if not isinstance(item, dict):
            continue
        nm = (item.get("name") or "").strip()
        canon = roster.get(nm.lower())
        if not canon:
            continue  # never invent a child not in the roster
        try:
            conf = float(item.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        confidences.append({"name": canon, "confidence": conf})
        if conf >= KID_CONFIDENCE_FLOOR and canon not in kept:
            kept.append(canon)

    sensitive = bool(data.get("privacy_sensitive", False))
    # A parent/adult-audience item is NEVER on a child, even with a stray name.
    if audience in ("parent", "adult"):
        kept = []
    # Sensitivity OVERRIDES the floor AND a mis-called parent/adult audience
    # (founder rail, 2026-06-22): a sensitive item is a specific child's
    # appointment (therapy, IEP), so restore the roster-matched child(ren) — the
    # floor suppresses GUESSES on ordinary items, and a parent attending an IEP
    # doesn't make it the parent's item. (If the model named NO child at all, the
    # prompt — not this rail — is what must get the audience right.)
    if sensitive and not kept and confidences:
        kept = [c["name"] for c in confidences]
    attribution_blank = len(kept) == 0

    reason = str(data.get("privacy_reason", "") or "")
    shared_label = str(data.get("shared_label", "") or "").strip()
    if sensitive and (not shared_label or _label_leaks(shared_label)
                      or _label_leaks_financial(shared_label)):
        # The model either forgot a shared label OR emitted one that still leaks a
        # specific (a therapist name, "therapy", "IEP", a named condition, OR a
        # card/account number / charged amount). Never trust it through — replace
        # with a generic synthesized label. This is the deterministic backstop the
        # whole safety net exists for: a privacy leak is a hard fail.
        who = kept[0] if kept else ""
        shared_label = (f"{who} — appointment" if who else "Appointment")

    try:
        rel_conf = float(data.get("relevance_confidence"))
    except (TypeError, ValueError):
        rel_conf = None

    return {
        "relevance": relevance,
        "relevance_confidence": rel_conf,
        "audience": audience,
        "attribution_kids": kept,
        "attribution_blank": attribution_blank,
        "privacy_sensitive": sensitive,
        "privacy_reason": reason,
        "privacy_shared_label": shared_label if sensitive else "",
        "self_sufficient": bool(data.get("self_sufficient", True)),
        "kid_confidences": confidences,
        "reasoning": str(data.get("reasoning", "") or ""),
    }


# ================= VERDICT CACHE + HAIKU SHADOW (2026-07-30) =================
# Two independent, default-OFF cost levers for the judgment layer (July spend:
# caller='judgment_layer' = 28,474 calls / 199M input tokens on Sonnet — about
# two-thirds of the AI bill). Both are read at call time, both fail-open to the
# plain model call, and with both flags OFF the path is byte-identical to the
# old inline messages.create (tests pin it).
#
#   * JUDGE_VERDICT_CACHE_ENABLED — the judge re-reviews rows it already judged
#     on previous days (the same item resurfacing in tomorrow's digest, and the
#     sweep re-walking stored rows). The judge is deterministic-in-intent over
#     an identical input, so an exact-input repeat can reuse the stored RAW
#     response. Key = sha256(schema | model | prompt-version | full user
#     message). The user message embeds title/description/kid-roster/date, so
#     ANY change to the item or the roster is a different key; the
#     prompt-version salt is a hash of active_judge_prompt() — the exact
#     system bytes sent, i.e. JUDGE_SYSTEM_PROMPT plus the relevance rails
#     when JUDGE_RELEVANCE_RAILS_ENABLED is on — so any prompt edit OR a rails
#     flag flip invalidates the whole cache automatically (the enrichment
#     preamble rides inside the user message, so its edits invalidate too). We store the RAW
#     model text and re-run parse_judge_response on every hit — parser/safety-
#     net improvements keep applying to cached verdicts.
#
#   * JUDGE_HAIKU_SHADOW_ENABLED — measurement only, never behavior. After a
#     REAL Sonnet call (never on a cache hit), a sampled subset of rows is ALSO
#     sent to JUDGE_SHADOW_MODEL (claude-haiku-4-5-20251001) with the identical
#     prompt; both verdicts land in judge_shadow_results for the
#     /admin/judge-shadow/report agreement read. Sampling: every Nth judged row
#     (JUDGE_SHADOW_SAMPLE_RATE, default 10), capped per run
#     (JUDGE_SHADOW_MAX_PER_RUN, default 20; runs are marked by
#     shadow_begin_run() from judge_consumer/judge_sweep, with a 6h TTL
#     fallback so an uncooperative caller can't exhaust the budget forever).
#     The customer-visible verdict is ALWAYS the Sonnet one — the shadow result
#     is written to its own table and nothing else.

_CACHE_SCHEMA_V = "v1"

# Process-lifetime counters, printed/inspectable for ops + tests.
CACHE_STATS = {"hits": 0, "misses": 0, "errors": 0}
SHADOW_STATS = {"sampled": 0, "agree": 0, "disagree": 0,
                "skipped_cap": 0, "errors": 0}

_SHADOW_LOCK = threading.Lock()
_SHADOW_SEEN = {"n": 0}                      # rolling judged-row counter
_SHADOW_RUN = {"count": 0, "reset_at": 0.0}  # per-run budget
_SHADOW_RUN_TTL_S = 6 * 3600


def verdict_cache_enabled() -> bool:
    try:
        return (os.environ.get("JUDGE_VERDICT_CACHE_ENABLED", "") or "") \
            .strip().lower() in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open OFF
        return False


def haiku_shadow_enabled() -> bool:
    try:
        return (os.environ.get("JUDGE_HAIKU_SHADOW_ENABLED", "") or "") \
            .strip().lower() in ("1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 — fail-open OFF
        return False


def shadow_model() -> str:
    return (os.environ.get("JUDGE_SHADOW_MODEL", "") or "").strip() \
        or "claude-haiku-4-5-20251001"


def _shadow_sample_rate() -> int:
    try:
        return max(1, int(os.environ.get("JUDGE_SHADOW_SAMPLE_RATE", "10")))
    except (TypeError, ValueError):
        return 10


def _shadow_cap() -> int:
    try:
        return max(0, int(os.environ.get("JUDGE_SHADOW_MAX_PER_RUN", "20")))
    except (TypeError, ValueError):
        return 20


def shadow_begin_run() -> None:
    """Reset the per-run shadow budget. Called at the start of each digest-scale
    driver (judge_consumer.apply_judge, judge_sweep.sweep_user). Cheap no-op
    when the shadow is off."""
    with _SHADOW_LOCK:
        _SHADOW_RUN["count"] = 0
        _SHADOW_RUN["reset_at"] = time.time()


def judge_prompt_version() -> str:
    """Fingerprint of the judge system prompt. Part of every cache key, so ANY
    prompt edit changes every key and the whole cache self-invalidates — no
    manual version bump to forget. Reads the module global at call time so a
    monkeypatched/edited prompt is picked up immediately.

    Hashes active_judge_prompt() — the exact bytes sent to the model —
    NOT the base constant. So flipping JUDGE_RELEVANCE_RAILS_ENABLED changes
    the hash (rail-less cached verdicts are never served under the rail
    prompt), and flipping it back restores the old hash (pre-rail cache
    entries become valid again, which is correct because the prompt is
    byte-identical again)."""
    return _prompt_fingerprint(active_judge_prompt())


def _prompt_fingerprint(text: str) -> str:
    try:
        return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]
    except Exception:  # noqa: BLE001
        return "unknown"


def _judge_input_hash(model: str, user_message: str,
                      prompt_version: str = None, user_id: str = None) -> str:
    basis = "|".join((_CACHE_SCHEMA_V, model or "",
                      prompt_version or judge_prompt_version(),
                      str(user_id or ""),
                      user_message or ""))
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def _shadow_should_sample() -> bool:
    """Every Nth judged row, within the per-run cap. Thread-safe (the consumer
    judges in a thread pool)."""
    with _SHADOW_LOCK:
        now = time.time()
        if now - _SHADOW_RUN["reset_at"] > _SHADOW_RUN_TTL_S:
            _SHADOW_RUN["count"] = 0
            _SHADOW_RUN["reset_at"] = now
        _SHADOW_SEEN["n"] += 1
        if _SHADOW_SEEN["n"] % _shadow_sample_rate() != 0:
            return False
        if _SHADOW_RUN["count"] >= _shadow_cap():
            SHADOW_STATS["skipped_cap"] += 1
            return False
        _SHADOW_RUN["count"] += 1
        return True


def _run_haiku_shadow(client, model: str, user_message: str,
                      sonnet_text: str, kids: list, user_id=None,
                      system_prompt: str = None) -> None:
    """Measurement only. Calls the shadow model with the IDENTICAL prompt,
    parses both responses through the same safety net, records agreement to
    judge_shadow_results. Never raises; never alters the returned verdict.
    ``system_prompt`` is the exact system text the real call used (passed
    through so the shadow stays identical even across a mid-flight flag
    flip); defaults to active_judge_prompt()."""
    try:
        if not _shadow_should_sample():
            return
        smodel = shadow_model()
        resp = client.messages.create(
            model=smodel, max_tokens=700,
            system=(system_prompt if system_prompt is not None
                    else active_judge_prompt()),
            messages=[{"role": "user", "content": user_message}])
        try:
            from claude_usage import log as _log_claude
            _log_claude(resp, caller="judgment_layer.shadow", model=smodel,
                        user_id=user_id)
        except Exception:  # noqa: BLE001
            pass
        haiku_text = llm_client.response_text(resp)
        sv = parse_judge_response(sonnet_text, kids)
        hv = parse_judge_response(haiku_text, kids)
        agree = sv.get("relevance") == hv.get("relevance")
        detail = {}
        if not agree:
            detail["relevance"] = [sv.get("relevance"), hv.get("relevance")]
        if sorted(sv.get("attribution_kids") or []) \
                != sorted(hv.get("attribution_kids") or []):
            detail["kids"] = [sv.get("attribution_kids"),
                              hv.get("attribution_kids")]
        if bool(sv.get("privacy_sensitive")) != bool(hv.get("privacy_sensitive")):
            detail["privacy_sensitive"] = [sv.get("privacy_sensitive"),
                                           hv.get("privacy_sensitive")]
        SHADOW_STATS["sampled"] += 1
        SHADOW_STATS["agree" if agree else "disagree"] += 1
        from database import Database
        Database().add_judge_shadow_result(
            input_hash=_judge_input_hash(model, user_message, user_id=user_id),
            sonnet_verdict=sv.get("relevance") or "",
            shadow_verdict=hv.get("relevance") or "",
            agree=agree, sonnet_model=model, shadow_model=smodel,
            disagreement_detail=(json.dumps(detail)[:2000] if detail else None),
            user_id=user_id)
        print(f"[judge-shadow-haiku] rel {sv.get('relevance')} vs "
              f"{hv.get('relevance')} agree={agree}")
    except Exception as e:  # noqa: BLE001 — the shadow can never hurt the send
        SHADOW_STATS["errors"] += 1
        print(f"[judge-shadow-haiku] failed (non-fatal): {type(e).__name__} {e}")


def _judge_model_text(client, model: str, user_message: str, caller: str,
                      user_id=None, kids: list = None) -> str:
    """The ONE place a judge prompt reaches the model. Returns the raw response
    text. Wraps the verdict cache (skip the call on an exact-input hit) and the
    Haiku shadow (sampled second opinion AFTER a real call). Both default-OFF,
    both read at call time; with both off this is exactly the old inline call.
    Exceptions from the REAL model call propagate to the caller (which already
    fail-opens to the safe verdict); cache/shadow errors never do."""
    # Resolve the system prompt ONCE per call: the cache key (via
    # judge_prompt_version inside _judge_input_hash), the real model call, and
    # the shadow all see the same bytes even if the rails flag flips mid-call.
    sys_prompt = active_judge_prompt()
    prompt_v = _prompt_fingerprint(sys_prompt)
    cache_key = None
    if verdict_cache_enabled():
        try:
            cache_key = _judge_input_hash(model, user_message,
                                          prompt_version=prompt_v,
                                          user_id=user_id)
            from database import Database
            row = Database().get_judge_cached_verdict(cache_key, user_id=user_id)
            if row and (row.get("raw_response") or "").strip():
                CACHE_STATS["hits"] += 1
                print(f"[judge-cache] HIT {cache_key[:12]} caller={caller} "
                      f"(hits={CACHE_STATS['hits']})")
                return row["raw_response"]
            CACHE_STATS["misses"] += 1
        except Exception as e:  # noqa: BLE001 — fail-open to the real call
            CACHE_STATS["errors"] += 1
            print(f"[judge-cache] lookup failed (non-fatal): {e}")
    resp = client.messages.create(
        model=model,
        max_tokens=700,
        system=sys_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    try:
        from claude_usage import log as _log_claude
        _log_claude(resp, caller=caller, model=model, user_id=user_id)
    except Exception:
        pass
    text = llm_client.response_text(resp)
    if cache_key is not None:
        try:
            from database import Database
            Database().put_judge_cached_verdict(
                input_hash=cache_key, model=model,
                prompt_version=prompt_v,
                raw_response=text, verdict_json=_extract_json_object(text),
                user_id=user_id)
        except Exception as e:  # noqa: BLE001 — store failure never hurts
            print(f"[judge-cache] store failed (non-fatal): {e}")
    if haiku_shadow_enabled():
        _run_haiku_shadow(client, model, user_message, text,
                          kids or [], user_id=user_id,
                          system_prompt=sys_prompt)
    return text


def judge_entity(entity: dict, kids: list, client, model: str,
                 user_id: str = None) -> dict:
    """Judge ONE entity. Thin wrapper: build prompt -> model -> parse. Fail-open:
    any error returns the conservative safe verdict (show / blank / not-sensitive)
    so the caller never blocks or mis-decides on a model hiccup."""
    try:
        text = _judge_model_text(
            client, model, build_judge_user_message(entity, kids),
            caller="judgment_layer", user_id=user_id, kids=kids)
    except Exception as e:
        print(f"[judge] call failed (non-fatal): {type(e).__name__} {e}")
        return parse_judge_response("", kids)
    return parse_judge_response(text, kids)


def judge_entities(entities: list, kids: list, client, model: str,
                   user_id: str = None) -> list:
    """Judge a list of entities. Returns a list of (entity, verdict) tuples. One
    bad entity never aborts the rest."""
    out = []
    for ent in (entities or []):
        out.append((ent, judge_entity(ent, kids, client, model, user_id=user_id)))
    return out


# ============================== ENRICHMENT ==============================
# Founder ruling 2026-06-23, option (b): when the judge flags a row as NOT
# self-sufficient (a bare "Member — 10am" / "Field 3" fragment a parent can't
# place), do NOT just drop it. Re-read the FULL source (the body already in hand
# from the scan, or fetched) to fill the missing what/where, then RE-JUDGE on the
# complete email. Drop only if the full source is genuinely empty of placing
# detail. This makes the self_sufficient flag a SOFT trigger for a second look,
# not a hard drop — and it resolves the judge_0020 soccer mis-flag at the source
# instead of band-aiding the prompt's self_sufficient rule.
#
# Cost controls (founder): (i) reuse the scan-cached body if the entity already
# carries it (entity['full_body'] / entity['body']); (ii) fire the fetch+re-judge
# STRICTLY on the not-self-sufficient flag (only bare rows), and dedupe the fetch
# by source email so many bare rows from one email fetch once.

_ENRICHMENT_PREAMBLE = """\
NOTE: a first quick pass flagged THIS item as possibly not placeable from its
title alone (a parent might not be able to tell what it is). Below is the FULL
email it came from. Use the full email to PLACE the item — its organization,
what it is, where, and which child if any. Then re-decide every field.

Decide self_sufficient=true if the full email lets a parent place this item at a
glance. Keep self_sufficient=false ONLY if the full email is genuinely empty of
placing detail (no organization, venue, child, or findable context) — in which
case the item is contentless and will be dropped. Do not invent detail that is
not in the email.
"""


def build_enrichment_user_message(entity: dict, kids: list, full_source: str) -> str:
    """Second-pass prompt: same item, but the thin excerpt is replaced by the FULL
    source body and prefaced with the enrichment note. Pure.

    CACHE INVALIDATION SURFACE (judge_verdict_cache): the cache key is a hash
    of this function's OUTPUT. Any input that can change a verdict MUST flow
    through the returned string — a judge input read from anywhere else
    (a per-user setting, a global) would make cached verdicts silently stale.
    """
    enriched = dict(entity or {})
    enriched["excerpt"] = (full_source or "").strip()
    base = build_judge_user_message(enriched, kids)
    return _ENRICHMENT_PREAMBLE + "\n" + base


def _resolve_full_source(entity: dict, source_fetcher=None) -> str:
    """Get the FULL source text for an entity, cheapest path first.

    1. Reuse a scan-cached body already on the entity (no I/O).
    2. Else call the injected ``source_fetcher(entity) -> str`` (Gmail/doc fetch).
    Returns "" when nothing fuller than the excerpt is available."""
    e = entity or {}
    for key in ("full_body", "body", "full_source"):
        v = (e.get(key) or "").strip()
        if v:
            return v
    if source_fetcher is not None:
        try:
            return (source_fetcher(e) or "").strip()
        except Exception as ex:
            print(f"[judge-enrich] source_fetcher failed (non-fatal): {ex}")
    return ""


def judge_entity_enriched(entity: dict, kids: list, client, model: str,
                          source_fetcher=None, user_id: str = None) -> dict:
    """Judge ONE entity WITH option-(b) enrichment.

    Pass 1 is the normal judgment. If it comes back self_sufficient, return it
    unchanged (no extra cost). If it comes back NOT self-sufficient, resolve the
    full source (cached body or fetch) and RE-JUDGE on the complete email; the
    re-judge's verdict wins. If no fuller source can be found, the pass-1 verdict
    stands (a genuinely-bare row stays not-self-sufficient -> the caller drops it).

    The returned verdict carries a non-schema ``_enriched`` marker (True when a
    second pass ran) for telemetry; callers that only read the schema fields can
    ignore it."""
    v1 = judge_entity(entity, kids, client, model, user_id=user_id)
    if v1.get("self_sufficient"):
        v1["_enriched"] = False
        return v1
    full = _resolve_full_source(entity, source_fetcher)
    if not full:
        v1["_enriched"] = False
        return v1
    try:
        text = _judge_model_text(
            client, model, build_enrichment_user_message(entity, kids, full),
            caller="judgment_layer.enrich", user_id=user_id, kids=kids)
    except Exception as e:
        print(f"[judge-enrich] re-judge call failed (non-fatal): "
              f"{type(e).__name__} {e}")
        v1["_enriched"] = False
        return v1
    v2 = parse_judge_response(text, kids)
    # ENRICHMENT-REGRESSION GUARD (build-team spec 2026-06-24): enrichment may only
    # ADD information (fill a venue, raise confidence), never DOWNGRADE. Take the
    # SAFER of the two passes per dimension so a correct pass-1 is not overwritten
    # by a worse pass-2.
    merged = _safer_verdict(v1, v2)
    merged["_enriched"] = True
    return merged


# Relevance visibility rank for the enrichment-regression guard (show is the
# safest / most-visible, drop the least).
_RELEVANCE_RANK = {"show": 2, "compress": 1, "drop": 0}


def _safer_verdict(v1: dict, v2: dict) -> dict:
    """Per-dimension SAFER merge of pass-1 and pass-2 (enrichment may only ADD):
    show > compress > drop; a kept kid beats a blank; sensitive beats not-sensitive.
    Base on v2 (the fuller read) for reasoning/labels, then restore the safer call
    on each dimension from v1 where v1 is safer."""
    out = dict(v2)
    # relevance: keep the MORE-VISIBLE of the two (never let pass-2 hide what
    # pass-1 would show).
    if _RELEVANCE_RANK.get(v1.get("relevance"), 0) > _RELEVANCE_RANK.get(v2.get("relevance"), 0):
        out["relevance"] = v1.get("relevance")
        out["relevance_confidence"] = v1.get("relevance_confidence")
    # attribution: a kept kid beats a blank (never let pass-2 erase a kid pass-1 kept).
    if v2.get("attribution_blank") and not v1.get("attribution_blank"):
        out["attribution_kids"] = list(v1.get("attribution_kids") or [])
        out["attribution_blank"] = False
        out["kid_confidences"] = v1.get("kid_confidences") or out.get("kid_confidences")
    # privacy: sensitive beats not-sensitive (never downgrade a privacy flag).
    if v1.get("privacy_sensitive") and not v2.get("privacy_sensitive"):
        out["privacy_sensitive"] = True
        out["privacy_reason"] = v1.get("privacy_reason", "")
        out["privacy_shared_label"] = v1.get("privacy_shared_label", "")
    return out


def judge_entities_enriched(entities: list, kids: list, client, model: str,
                            source_fetcher=None, user_id: str = None) -> list:
    """Judge a list of entities with enrichment. Returns (entity, verdict) tuples.

    Dedupes the source fetch BY SOURCE EMAIL: many bare rows that came from the
    same email trigger at most one fetch. The cache wraps the injected fetcher so
    the dedup is invisible to the caller."""
    cache = {}

    def _source_key(e):
        # Prefer a real source id when present; fall back to sender+subject.
        for k in ("source_email_id", "gmail_id", "source_id"):
            v = (e.get(k) or "").strip() if isinstance(e, dict) else ""
            if v:
                return v
        sender = (e.get("sender") or e.get("source_sender") or "") if isinstance(e, dict) else ""
        subject = (e.get("subject") or e.get("source_subject") or "") if isinstance(e, dict) else ""
        return f"{sender.strip().lower()}|{subject.strip().lower()}"

    def _deduped_fetcher(e):
        if source_fetcher is None:
            return ""
        key = _source_key(e)
        if key not in cache:
            try:
                cache[key] = (source_fetcher(e) or "")
            except Exception as ex:
                print(f"[judge-enrich] fetch failed for {key} (non-fatal): {ex}")
                cache[key] = ""
        return cache[key]

    out = []
    for ent in (entities or []):
        out.append((ent, judge_entity_enriched(
            ent, kids, client, model,
            source_fetcher=_deduped_fetcher, user_id=user_id)))
    return out
