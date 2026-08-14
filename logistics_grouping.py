"""Group same-email, same-event logistics to-dos into ONE display cluster.

Short-term fix for the "Benny's birthday party split into 4 rows" duplication
(Alix's digest, 2026-06-08): four to-dos ("arrive 10:30", "wear Knicks gear", "no
siblings", "drop-off optional") all from one invitation email, all naming the same
party, shown as four separate rows. This folds them into one.

SAFE by construction:
  * Groups for DISPLAY only — never drops or merges away an item (the renderer shows
    the headline + every logistics line beneath). No silent loss.
  * Strict trigger: items must share BOTH the same source email AND the same honoree
    (a possessive-name + party phrase). So it CANNOT reproduce the over-merge traps —
    distinct parties live in different emails (different source ids), and camp theme
    days / weekly rows carry no possessive-party phrase, so they're never grouped.
"""

from __future__ import annotations

import re

# "<Name>'s [Nth] birthday/party/celebration/bar|bat mitzvah" -> the honoree name.
_EVENT_PHRASE = re.compile(
    r"\b([A-Za-z][A-Za-z]+)(?:'s|s')\s+(?:\d+\w*\s+)?"
    r"((?:birthday|bday)(?:\s+(?:party|bash|celebration))?"
    r"|party|celebration|bar\s*mitzvah|bat\s*mitzvah)\b",
    re.I,
)

# Generic reference to THE event ("the party", "his birthday", ...) — used to
# absorb a same-email logistics line that never names the honoree (the
# 2026-06-10 "Note: siblings cannot be accommodated at the party..." row).
_GENERIC_EVENT_REF = re.compile(
    r"\b(?:party|birthday|bday|celebration|bar\s*mitzvah|bat\s*mitzvah)\b",
    re.I,
)


def _normalize_quotes(text: str) -> str:
    """ASCII-fy curly/typographic/HTML-entity apostrophes so the possessive
    regex matches parser-extracted email text verbatim. "Benny’s" (U+2019)
    defeated the whole fold in the 2026-06-10 production digest — none of the
    three rows got a key, so nothing grouped. Entity forms ("Benny&#x27;s")
    are the same defeat class: stored rows sometimes carry them (see
    digest_sender._unescape_entities)."""
    s = text or ""
    if "&" in s:
        import html as _html
        s = _html.unescape(_html.unescape(s))
    return s.replace("’", "'").replace("‘", "'").replace("`", "'")


def event_key(title: str):
    """The honoree name a logistics line is about, or None. Lowercased."""
    m = _EVENT_PHRASE.search(_normalize_quotes(title))
    return m.group(1).lower() if m else None


def event_headline(title: str):
    """The full event phrase to use as the folded row's headline, or None.
    e.g. "Arrive at Benny's birthday party promptly..." -> "Benny's birthday party"."""
    m = _EVENT_PHRASE.search(_normalize_quotes(title))
    if not m:
        return None
    phrase = m.group(0).strip()
    return phrase[:1].upper() + phrase[1:]


def clean_subline(task: str, headline: str) -> str:
    """Strip the (redundant) event phrase + a leading preposition from a logistics
    line so the fold reads cleanly: "Arrive at Benny's birthday party promptly at
    10:30am" -> "Arrive promptly at 10:30am". Falls back to the original if the
    strip would empty it."""
    s = _normalize_quotes((task or "").strip())
    if not headline:
        return s
    pat = re.compile(r"\s*\b(?:to|at|for|of)?\s*" + re.escape(headline) + r"\b", re.I)
    stripped = re.sub(r"\s{2,}", " ", pat.sub(" ", s)).strip(" .,;:")
    return stripped or s


def _field(it, name):
    return it.get(name) if isinstance(it, dict) else getattr(it, name, None)


# ---- Camp first-day prep fold (2026-06-10) -------------------------------
# Ramapo's packing email exploded into 6+ near-identical same-day rows
# ("Label ALL of your child's belongings...", "Pack 2 towels...", "Send child
# to camp on first day wearing..."). Fold task-shaped camp-prep items into one
# display group. Strict trigger: >=3 items sharing the SAME date AND kid AND
# source (email id / sender), each matching a prep verb + prep context. The
# distinctive-token lesson applies: different dates (theme days!), kids, or
# senders never fold.

_CAMP_PREP_VERB = re.compile(
    r"^\s*(?:please\s+)?(?:pack|label|send|bring|wear|have|ensure|apply|put)\b",
    re.I,
)
_CAMP_PREP_CONTEXT = re.compile(
    r"\b(?:camp|camper|belongings|backpacks?|bags?|towels?|sunscreen"
    r"|bathing\s*suits?|swimsuits?|pool\s*shoes|water\s*bottles?"
    r"|wear(?:ing)?|label(?:ed|ing)?|change\s+of\s+clothes|lunch(?:es)?"
    r"|socks|sneakers|goggles|sweatshirts?|sweatpants?)\b",
    re.I,
)


def is_camp_prep_task(title: str) -> bool:
    """Task-shaped camp-prep line: leads with a prep verb (pack/label/send/
    wear/bring/ensure/...) AND mentions a camp/packing context token."""
    t = _normalize_quotes(title or "")
    return bool(_CAMP_PREP_VERB.search(t) and _CAMP_PREP_CONTEXT.search(t))


def group_camp_prep(items: list) -> list:
    """Cluster same-day, same-kid, same-source camp-prep tasks. Items are
    shaped {'title', 'date', 'kid', 'source'}. Returns groups (lists of the
    original items, input order); a bucket only folds when it holds >= 3 prep
    items; everything else passes through as singletons. Never drops.
    Undated or source-less items never fold (can't prove same event)."""
    buckets = {}      # (date, kid, source) -> [items]
    order = []
    singles = []
    for it in items:
        date = (_field(it, "date") or "")[:10]
        kid = (_field(it, "kid") or "").strip().lower()
        source = (_field(it, "source") or "").strip()
        if (date and kid and source
                and is_camp_prep_task(_field(it, "title") or "")):
            key = (date, kid, source)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(it)
        else:
            singles.append([it])
    groups = []
    for k in order:
        grp = buckets[k]
        if len(grp) >= 3:
            groups.append(grp)
        else:
            groups.extend([m] for m in grp)
    return groups + singles


# ---- Camp first-day cross-bin fold helpers (2026-06-11 pm) -----------------
# The founder's 2026-06-11 digest showed the SAME Ramapo first-day-of-camp
# content THREE times for Mon Jun 29: the action-bin camp-prep fold row plus
# TWO event-bin umbrella rows ("...label belongings before first day",
# "Prepare first-day camp packing...") that the action-side folds could never
# see. These pure helpers let digest assembly bucket BOTH bins by (camp, date)
# and nest everything under one "First day of camp" parent.

_FIRST_DAY_RE = re.compile(r"\bfirst[\s-]?day\b", re.I)
# Word-boundary 'camp'/'camper(s)' with the campaign/campus negative lookahead
# (mirrors link_fetcher's domain rule).
_CAMP_WORD_RE = re.compile(r"\bcamp(?!aign|us)\w*\b", re.I)
# The synthetic headline shape _v2_fold_camp_prep emits ("...prep list",
# "packing list", "packing checklist").
_PREP_LIST_RE = re.compile(
    r"\b(?:prep|packing)\s+(?:list|checklist)\b|\bpacking\b|\bchecklist\b",
    re.I)

# Proper camp NAMES. Suffix form ("Ramapo Country Day Camp") and prefix form
# ("Camp Vega"). Capitalized so prose "summer camp" never reads as a name.
_CAMP_SUFFIX_NAME = re.compile(r"\b((?:[A-Z][A-Za-z'&.\-]*\s+){1,4}Camp)\b")
_CAMP_PREFIX_NAME = re.compile(r"\bCamp\s+([A-Z][A-Za-z'&.\-]*)")
# Tokens that can't identify WHICH camp ("Summer Camp", "Day Camp").
_CAMP_NAME_GENERIC = {
    "camp", "camps", "day", "country", "summer", "the", "a", "an", "at",
    "of", "and", "for", "sleepaway", "overnight", "our", "your",
}


def _phrase_tokens(phrase: str) -> set:
    return {w.lower() for w in re.split(r"[^A-Za-z]+", phrase or "")
            if w and w.lower() not in _CAMP_NAME_GENERIC}


def camp_name_tokens(*texts) -> set:
    """Distinctive lowercase tokens of every proper camp name found in the
    given texts ("Ramapo Country Day Camp summer session" -> {'ramapo'}).
    Token-based on purpose — the _match_camp lesson: "Camp Ramapo" and
    "Ramapo Country Day Camp" must read as the same camp regardless of
    word order."""
    toks: set = set()
    for t in texts:
        t = _normalize_quotes(t or "")
        for m in _CAMP_SUFFIX_NAME.finditer(t):
            toks |= _phrase_tokens(m.group(1))
        for m in _CAMP_PREFIX_NAME.finditer(t):
            toks |= _phrase_tokens(m.group(1))
    return toks


# Leading instruction/verb words that must be stripped from a camp DISPLAY
# name, or rejected as a camp-name candidate's first token (CHANGE 4,
# 2026-06-29). The classic over-greedy match is "Contact Southampton Camp" —
# _CAMP_SUFFIX_NAME swallows the leading "Contact" because it's capitalized,
# and longest-wins keeps it. These are the contact/instruction verbs that lead
# such a title; reuse mirrors _INSTRUCTION_LEAD_RE plus the contact verbs
# (Contact/Call/Email/Visit/See) that don't appear there.
_CAMP_NAME_LEADING_VERBS = frozenset({
    'contact', 'call', 'email', 'visit', 'see', 'review', 'complete', 'send',
    'pack', 'bring', 'wear', 'arrive', 'label', 'rsvp', 'reply', 'respond',
    'sign', 'return', 'submit', 'decide', 'choose', 'confirm', 'register',
    'pay', 'order', 'buy', 'read', 'check', 'remember', 'note', 'mail',
    'watch', 'make', 'reschedule', 'explain', 'provide', 'inform', 'purchase',
    'set', 'store', 'escort', 'practice', 'learn', 'dress', 'plan', 'prepare',
    'organize', 'avoid', 'come', 'use',
})


def clean_camp_display_name(name: str) -> str:
    """Clean a camp DISPLAY name (CHANGE 4, 2026-06-29): drop a leading
    instruction/verb word ("Contact Southampton Camp" -> "Southampton Camp")
    and a trailing "office" ("Camp Ramaquois office" -> "Camp Ramaquois").
    Returns the cleaned name, or '' when nothing usable remains."""
    s = _normalize_quotes(name or "").strip().strip('"').strip()
    toks = s.split()
    while toks and toks[0].lower().strip(".,:;") in _CAMP_NAME_LEADING_VERBS:
        toks = toks[1:]
    while toks and toks[-1].lower().strip(".,:;") == 'office':
        toks = toks[:-1]
    return " ".join(toks).strip()


def camp_display_name(*texts, domain=None):
    """The proper camp name across the texts ("Ramapo Country Day Camp"), or
    None when no text names a specific camp.

    Hardened (CHANGE 4, 2026-06-29): a candidate whose FIRST token is a
    leading instruction/verb word ("Contact Southampton Camp") has that verb
    stripped ("Southampton Camp") rather than winning by length. When a sender
    `domain` is given, a candidate whose distinctive tokens are a SUBSET of the
    domain ("Southampton Camp" tokens {southampton} ⊆ southamptoncamp.com) is
    preferred over a merely longer one — the _CAMP_SUFFIX_NAME greedy +
    longest-wins bug. With no domain (radar_brief + the camp-prep banner) and
    no subset match, falls back to the longest, the historical behavior."""
    cands: list = []
    for t in texts:
        t = _normalize_quotes(t or "")
        cands += [m.group(1).strip() for m in _CAMP_SUFFIX_NAME.finditer(t)]
        cands += [f"Camp {m.group(1).strip()}"
                  for m in _CAMP_PREFIX_NAME.finditer(t)]
    valid: list = []
    for c in cands:
        first = c.split()[0].lower().strip(".,:;") if c.split() else ""
        if first in _CAMP_NAME_LEADING_VERBS:
            c = clean_camp_display_name(c)
        if c and _phrase_tokens(c):
            valid.append(c)
    if not valid:
        return None
    dom = (domain or "").lower()
    if dom:
        subset = [c for c in valid
                  if all(t in dom for t in _phrase_tokens(c))]
        if subset:
            return min(subset, key=len)   # shortest clean subset name
    return max(valid, key=len)            # historical: longest


def is_first_day_text(*texts) -> bool:
    """True when any of the texts carries a first-day token."""
    return any(_FIRST_DAY_RE.search(_normalize_quotes(t or "")) for t in texts)


# CHANGE C (2026-06-29): the TITLE-CLAIM predicate for the structural camp
# fold. Narrowly wider than is_first_day_text — also accepts "opening day"
# (and the explicit "first day of camp", already covered). Kept SEPARATE from
# _FIRST_DAY_RE on purpose: _FIRST_DAY_RE gates is_camp_firstday_prep (the
# gate-OFF entry predicate) and _shape['first_day'], so widening it would move
# the byte-identical gate-OFF path. This predicate is consulted ONLY on the
# gate-ON title-claim + parent-election sites. Deliberately does NOT accept
# "begins/start/season" — those re-open false mid-season anchors.
_FIRST_DAY_CLAIM_RE = re.compile(
    r"\bfirst[\s-]?day\b|\bopening\s+day\b", re.I)


def is_first_day_claim(*texts) -> bool:
    """True when any text carries an explicit first-day CLAIM ("first day",
    "first day of camp", "opening day"). The honesty gate for promoting a
    folded camp card's title to "First day of camp ..." (CHANGE C)."""
    return any(_FIRST_DAY_CLAIM_RE.search(_normalize_quotes(t or ""))
               for t in texts)


def is_camp_firstday_prep(title: str, description: str = "") -> bool:
    """First-day-of-camp prep shape — the bucket predicate for the camp
    cross-bin fold. Requires a camp token, plus EITHER a first-day token
    ("belongings before first day", "first-day camp packing"), a prep-list
    headline ("First day of camp prep list", "packing checklist"), or a
    task-shaped camp-prep line (pack/label/send/wear + packing context)."""
    text = _normalize_quotes(f"{title or ''} {description or ''}")
    if not _CAMP_WORD_RE.search(text):
        return False
    return bool(_FIRST_DAY_RE.search(text) or _PREP_LIST_RE.search(text)
                or is_camp_prep_task(title or ""))


# Near-identical instruction dedupe (render literal restatements ONCE).
_NON_ALNUM_RE = re.compile(r"[^a-z0-9 ]+")


def normalize_instruction(text: str) -> str:
    """Lowercase, punctuation-stripped, whitespace-collapsed form of an
    instruction line, for restatement detection."""
    s = _normalize_quotes(text or "").lower()
    s = _NON_ALNUM_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def instructions_near_identical(a: str, b: str, threshold: float = 0.85) -> bool:
    """True when two instruction lines are literal restatements of each other:
    normalized containment (one inside the other, >= 3 tokens so a tiny
    fragment can't swallow a real line) or >= `threshold` token overlap
    relative to the SHORTER line. Distinct items ("Pack 2 towels" vs "Pack 2
    bathing suits") stay distinct."""
    na, nb = normalize_instruction(a), normalize_instruction(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = set(na.split()), set(nb.split())
    if min(len(ta), len(tb)) >= 3 and (na in nb or nb in na):
        return True
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= threshold


# ---- Party-first RSVP title promotion (2026-06-11 founder feedback) -------
# The founder's digest led a party EVENT row with the chore: "RSVP for
# Daniel's 4th Birthday Party if you haven't done so yet" (Tomorrow, 2pm,
# +Calendar). The row IS the party — it should read "Daniel's 4th Birthday
# Party" with time+location as details and the RSVP nag demoted to a
# sub-line. These pure helpers detect the imperative-RSVP shape and extract
# the party phrase; the rewrite itself happens at render time in
# digest_sender._v2_render_event_row, EVENT rows only (a standalone RSVP
# TO-DO keeps its task phrasing).

# Imperative-RSVP lead: "RSVP for/to X [if you haven't ...]", "Reply to X
# invitation", "Don't forget to RSVP ...", "Please respond ...".
_RSVP_IMPERATIVE_LEAD = re.compile(
    r"^\s*(?:please\s+|kindly\s+|don'?t\s+forget\s+(?:to\s+)?|"
    r"remember\s+to\s+)?(?:rsvp|reply|respond)\b", re.I)

# The demoted nag sub-line shown under a promoted party title.
RSVP_NAG_TEXT = "RSVP if you haven't yet"


def rsvp_promoted_party_title(title):
    """The party phrase to LEAD with when an event title is an imperative
    RSVP nag naming an honoree party ("RSVP for Daniel's 4th Birthday Party
    if you haven't done so yet" -> "Daniel's 4th Birthday Party"); None when
    the title isn't RSVP-imperative-shaped or names no honoree party (so
    "RSVP for the field trip" and a plain party title are never touched)."""
    t = _normalize_quotes(title or "")
    if not _RSVP_IMPERATIVE_LEAD.match(t):
        return None
    return event_headline(t)


# "at <Proper Location>" in prose/description ("party at Little Shop of
# Crafts" -> "Little Shop of Crafts"). First token must be capitalized so
# "at the party" / "at 2:00pm" never read as a location; lowercase
# connectives (of/the/and/&) are allowed mid-name.
_AT_LOCATION = re.compile(
    r"\bat\s+([A-Z][\w'&.\-]*(?:\s+(?:[A-Z][\w'&.\-]*|of|the|and|&))*)")
_LOC_TRAIL_CONNECTIVE = re.compile(r"\s+(?:of|the|and|&)$", re.I)


def party_location(location_field, description=""):
    """The event's location for the promoted-title subtitle: the stored
    location field verbatim when present, else a conservative "at <Proper
    Name>" extraction from the description. '' when neither yields one."""
    loc = (location_field or "").strip()
    if loc:
        return loc
    m = _AT_LOCATION.search(_normalize_quotes(description or ""))
    if not m:
        return ""
    cand = m.group(1).strip(" .,;:")
    # A dangling connective means the regex ran past the name's end.
    while True:
        trimmed = _LOC_TRAIL_CONNECTIVE.sub("", cand)
        if trimmed == cand:
            break
        cand = trimmed
    return cand


# ---- Cross-bin honoree fold helpers (2026-06-11) --------------------------
# The founder's morning digest showed Benny's party as FIVE rows because the
# action-side fold never saw the EVENT bin: party-event synthesis + stored
# pending_events put logistics-shaped EVENTS next to the real party event,
# whose generic title ("Event at The Dalton School - ...") only names the
# honoree in its DESCRIPTION. These pure helpers let digest assembly bucket
# BOTH bins by honoree and pick the true party event as the parent row.

# Clock-time tokens ("10:30am", "12 pm", "10:30"). Stripped before the
# distinctive_conflict number check so a party time can't read as a
# week/session number and spuriously block a same-honoree fold.
_CLOCK_TIME = re.compile(
    r"\b\d{1,2}:\d{2}\s*(?:am|pm)?\b|\b\d{1,2}\s*(?:am|pm)\b", re.I)

# A time RANGE in prose ("10:30am-12pm", "1 pm – 3 pm") — the duration signal
# that marks a description as describing the party itself.
_TIME_RANGE = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*[-–—]\s*"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", re.I)

# A title that is a logistic ABOUT the event, not the event itself. Mirrors
# claude_parser._LOGISTIC_LEAD_RE (party recovery, 48bed2d) plus the prep
# verbs this module already treats as task-shaped.
_LOGISTIC_LEAD = re.compile(
    r"^\s*(?:please\s+)?(?:decide|choose|arrive|wear|bring|pack|have|ensure|"
    r"drop[-\s]?off|pick[-\s]?up|rsvp|reply|respond|confirm|register|"
    r"sign[\s-]?up|submit|pay|complete|order|buy|send|review|read|check|"
    r"remember|note|reminder|do\s*not|don'?t|no\b)", re.I)

# The "Event at <location>" placeholder-title shape the parser emits when an
# invite's subject never names the party.
_GENERIC_EVENT_AT = re.compile(r"^\s*event\s+(?:at|@|in)\b[\s:]*", re.I)


def is_logistic_lead(title: str) -> bool:
    """True when the title leads with a logistic verb (decide/arrive/wear/
    bring/reply/...) — the row is an instruction ABOUT an event, not the
    event itself. Public wrapper over _LOGISTIC_LEAD for callers (radar
    resolver) that must never let an instruction-shaped re-extraction
    clobber a real event title."""
    return bool(_LOGISTIC_LEAD.match(_normalize_quotes(title or "")))


def cross_bin_event_key(title: str, description: str = None):
    """Honoree key from the title OR (fallback) the description — the real
    party event often only names the honoree in its description."""
    return event_key(title or "") or (
        event_key(description) if description else None)


def is_party_parent(title: str, description: str = "",
                    date_str: str = "") -> bool:
    """True when a row IS the party itself (the fold's parent candidate):
    a party phrase in title or description, a time/duration signal (a clock
    time on the row's date OR in the text), and a NON-logistic title."""
    t = _normalize_quotes(title or "")
    d = _normalize_quotes(description or "")
    if _LOGISTIC_LEAD.match(t):
        return False
    if not (_EVENT_PHRASE.search(t) or _EVENT_PHRASE.search(d)):
        return False
    s = (date_str or "").strip()
    if len(s) > 10 and ":" in s[10:]:
        return True                       # dated with a clock time
    return bool(_CLOCK_TIME.search(d) or _CLOCK_TIME.search(t))


def promoted_party_title(description: str):
    """The clean party phrase from a description ("This is Benny's 7th
    Birthday Party, running 10:30am-12pm." -> "Benny's 7th Birthday Party"),
    or None."""
    m = _EVENT_PHRASE.search(_normalize_quotes(description or ""))
    if not m:
        return None
    phrase = m.group(0).strip()
    return phrase[:1].upper() + phrase[1:]


def party_time_range(description: str) -> str:
    """The literal time range from a description ("10:30am-12pm"), or ''."""
    m = _TIME_RANGE.search(_normalize_quotes(description or ""))
    return m.group(0).strip() if m else ""


def is_generic_event_title(title: str) -> bool:
    """True when the title doesn't name the party: the "Event at <location>"
    placeholder shape, or simply no honoree phrase in the title."""
    t = _normalize_quotes(title or "")
    return bool(_GENERIC_EVENT_AT.match(t)) or event_key(t) is None


def generic_title_location(title: str) -> str:
    """The location part of an "Event at <location>" placeholder title
    ("Event at The Dalton School - PE Center" -> "The Dalton School - PE
    Center"). Falls back to the full title."""
    t = (title or "").strip()
    stripped = _GENERIC_EVENT_AT.sub("", t).strip(" .,;:")
    return stripped or t


def strip_clock_times(text: str) -> str:
    """Remove clock-time tokens so reconcile_guard's week/session-number check
    isn't tripped by '10:30am' vs the party's '7th'."""
    return _CLOCK_TIME.sub(" ", _normalize_quotes(text or ""))


# ---- Same-source bucket "one-thing" classification (2026-06-12) -----------
# The founder's correction to the first cut of the general same-source
# same-day fold: "what if it's a school email with 10 different events?"
# Collapsing DISTINCT events into one subject-titled row hides information.
# The rule, per bucket of same-source same-day rows:
#   * ONE-THING cluster (at most one "anchor" row; every other member is
#     restatement/logistics-shaped) -> collapse to one row (the Benny /
#     camp-prep shape, generalized).
#   * DISTINCT-EVENTS pile (>= 2 anchors carrying their own distinctive
#     tokens / own clock times) -> GROUP under a source banner; every member
#     stays a FULL row. Nothing demoted, nothing hidden.
#   * Mixed -> logistics members that match a specific anchor attach to it
#     as sub-lines; the remaining distinct rows get the banner.
# Pure + dependency-light so production render (digest_sender) and the new
# engine (radar_brief) share ONE classifier — never forked.

# Imperative instruction lead: the row is an instruction ABOUT something,
# not a thing itself. The spec's verb list (pack/bring/wear/arrive/send/
# label/rsvp/reply/complete/sign/return/submit) plus the proven
# _LOGISTIC_LEAD verbs this module already treats as logistics-shaped.
_INSTRUCTION_LEAD_RE = re.compile(
    r"^\s*(?:please\s+|kindly\s+|don'?t\s+forget\s+(?:to\s+)?|"
    r"remember\s+to\s+)?"
    r"(?:pack|bring|wear|arrive|send|label|rsvp|reply|respond|complete|"
    r"sign|return|submit|decide|choose|have|ensure|apply|put|"
    r"drop[-\s]?off|pick[-\s]?up|confirm|register|pay|order|buy|review|"
    # take/mail/watch/make-sure added 2026-06-12 (defect 3+4): "Take no
    # action...", "Mail a check...", "Watch the TRP video", "Make sure the
    # Knicks gear is ready" are instructions ABOUT a thing, never anchors.
    r"take|mail|watch|make(?:\s+sure)?|"
    # camp-prep shapes added 2026-06-13 (laurajill PPAC "Final Camp Info":
    # one orientation email exploded into ~30 dated "events" — "If student
    # uses an Epi-pen: provide...", "Explain to Sawyer...", "Set aside
    # time...", "Reschedule...", "Personally review...", "Inform guests...",
    # "Purchase tickets..." were each counted as a DISTINCT event because
    # they don't lead with a known instruction verb). These are prep
    # instructions ABOUT the camp, never separate events. Conditional "if"
    # leads ("If X: do Y") are instruction-shaped by construction. Real
    # events are NAMED ("Spring Concert", "Field Day"), never verb-led, so
    # these additions can't over-collapse a distinct-events pile.
    r"reschedule|explain|provide|inform|purchase|personally|set|store|"
    r"escort|practice|learn|dress|plan|prepare|organize|avoid|come|use|if|"
    r"read|check|remember|note|park|do\s*not|don'?t|no)\b",
    re.I,
)

# Words that can't distinguish one event from another. Members whose title
# is ONLY made of these carry "no distinctive tokens of their own". The
# instruction verbs are here too: "Arrive early for the Spring Concert"
# is about the CONCERT — "arrive" identifies no event of its own.
_COMMON_TITLE_WORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "for", "to", "in", "on", "at",
    "by", "with", "from", "is", "are", "be", "will", "this", "that",
    "your", "our", "you", "all", "s", "it", "its", "his", "her", "their",
    "my", "more", "new", "please", "note", "important", "details",
    "info", "information", "reminder", "reminders", "update", "updates",
    "today", "tomorrow", "day", "week", "weekend", "am", "pm",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    # instruction verbs (mirrors _INSTRUCTION_LEAD_RE)
    "pack", "bring", "wear", "arrive", "send", "label", "rsvp", "reply",
    "respond", "complete", "sign", "return", "submit", "decide", "choose",
    "have", "ensure", "apply", "put", "drop", "off", "pick", "up",
    "confirm", "register", "pay", "order", "buy", "review", "read",
    "check", "remember", "park", "dont", "don't",
    "take", "mail", "watch", "make", "sure",
    # camp-prep instruction verbs (mirrors _INSTRUCTION_LEAD_RE, 2026-06-13)
    "reschedule", "explain", "provide", "inform", "purchase", "personally",
    "set", "store", "escort", "practice", "learn", "dress", "plan",
    "prepare", "organize", "avoid", "come", "use", "if",
})


def is_instruction_lead(text) -> bool:
    """True when the text leads with an imperative instruction verb
    (pack/bring/wear/arrive/send/label/rsvp/...): restatement/logistics-
    shaped by construction, never an anchor."""
    return bool(_INSTRUCTION_LEAD_RE.match(_normalize_quotes(text or "")))


# Detail-marker lead (anchor hardening, 2026-06-12): a line that ANNOUNCES
# itself as a side-note about something else. Observed inversions: "Note:
# siblings cannot be accommodated..." rendered as the ITEM with the party
# venue as its sub-line; "Alternatively, mail a check..." anchored a tuition
# row. These shapes can NEVER anchor a fold, in any engine.
_DETAIL_MARKER_LEAD_RE = re.compile(
    r"^\s*(?:note\s*:|alternatively\b|if\s+you\b|otherwise\b|"
    r"reminder\s*:|p\.?\s?s\.?(?:\s|:|$)|also\s*,|fyi\b)",
    re.I,
)

# Actionable imperative that names real work with stakes: Pay/Submit/Complete
# leading a title that carries a dollar amount or a deadline. The one
# instruction shape that may anchor ABOVE "anything else" when a bucket has
# no event-shaped row ("Pay the Tuition Refund Plan charge of $640 by
# June 15" anchors the TRP pile; "Alternatively, mail a check" never does).
_ACTIONABLE_IMPERATIVE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:pay|submit|complete)\b", re.I)
_AMOUNT_OR_DEADLINE_RE = re.compile(
    r"\$\s?\d|\bdue\b|\bdeadline\b|"
    r"\bby\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|"
    r"mon|tue|wed|thu|fri|sat|sun|\d)",
    re.I,
)


def is_detail_marker_lead(text) -> bool:
    """True when the title leads with a detail marker (Note:/Alternatively,/
    If you/Otherwise/Reminder:/P.S./Also,/FYI): a side-note about a thing,
    never the thing itself. Such a row can NEVER anchor a fold."""
    return bool(_DETAIL_MARKER_LEAD_RE.match(_normalize_quotes(text or "")))


def is_calendar_boilerplate_title(text) -> bool:
    """True when the ENTIRE title is calendar-invite chrome ("Add the June 12
    event to your calendar", "Going? Yes/No/Maybe") — stripping the chrome
    (title_utils.strip_calendar_boilerplate, the shared production stripper)
    leaves fewer than 4 characters. Such a row never anchors; in the
    resolver it nests or is dismissed recoverably."""
    s = _normalize_quotes(str(text or "")).strip()
    if not s:
        return False
    try:
        from title_utils import strip_calendar_boilerplate
    except Exception:                       # noqa: BLE001 — fail-open
        return False
    return len(strip_calendar_boilerplate(s).strip()) < 4


def _never_anchors(text) -> bool:
    """Detail-marker lead or whole-title calendar boilerplate: ineligible to
    anchor under ALL circumstances (a placeholder at least names a venue;
    these name nothing)."""
    return is_detail_marker_lead(text) or is_calendar_boilerplate_title(text)


def elect_fallback_anchor(texts):
    """Anchor election for a bucket with NO phase-1 (event-shaped) anchor.
    Preference order (anchor hardening, 2026-06-12):
      1. actionable imperative with an amount/deadline (Pay/Submit/Complete);
      2. anything else that is not a detail marker / calendar boilerplate /
         venue placeholder;
      3. a venue placeholder ("Event at ...") as last resort — downstream
         promotes it via its description's honoree;
      4. None: no valid anchor — the caller must NOT collapse the bucket.
    """
    eligible, placeholders = [], []
    for i, raw in enumerate(texts):
        t = _normalize_quotes(str(raw or ""))
        if _never_anchors(t):
            continue
        if _GENERIC_EVENT_AT.match(t):
            placeholders.append(i)
            continue
        eligible.append(i)
    for i in eligible:
        t = _normalize_quotes(str(texts[i] or ""))
        if _ACTIONABLE_IMPERATIVE_RE.match(t) and \
                _AMOUNT_OR_DEADLINE_RE.search(t):
            return i
    if eligible:
        return eligible[0]
    if placeholders:
        return placeholders[0]
    return None


def title_distinctive_tokens(text) -> set:
    """The tokens that distinguish a title from boilerplate: lowercased,
    clock times stripped, common words and bare numbers dropped."""
    s = strip_clock_times(text or "").lower()
    return {w for w in re.findall(r"[a-z0-9']+", s)
            if w not in _COMMON_TITLE_WORDS and not w.isdigit()}


def title_containment(text, anchor_text) -> float:
    """How much of `text`'s distinctive vocabulary lives inside the
    anchor's (0..1). A title with no distinctive tokens is fully
    contained by definition."""
    d = title_distinctive_tokens(text)
    if not d:
        return 1.0
    a = title_distinctive_tokens(anchor_text)
    if not a:
        return 0.0
    return len(d & a) / len(d)


# reconcile_guard imports from THIS module at load time, so we import its
# distinctive_conflict lazily (cycle avoidance) — but ONCE and LOUDLY. That
# guard is the rail that stops a wrong merge across both tracks; if it ever
# fails to import we must SEE it (a one-time CRITICAL log), never lose
# merge-safety silently the way the old `try/except: pass` did (2026-06-13
# shared-seam hardening). Behavior on failure is unchanged (fall through to
# the conservative containment check) — only the silence is fixed.
_distinctive_conflict_fn = None
_distinctive_conflict_import_failed = False


def _get_distinctive_conflict():
    global _distinctive_conflict_fn, _distinctive_conflict_import_failed
    if _distinctive_conflict_fn is not None:
        return _distinctive_conflict_fn
    if _distinctive_conflict_import_failed:
        return None
    try:
        from reconcile_guard import distinctive_conflict
        _distinctive_conflict_fn = distinctive_conflict
        return _distinctive_conflict_fn
    except Exception as e:                   # noqa: BLE001
        _distinctive_conflict_import_failed = True
        print("[logistics_grouping] CRITICAL: reconcile_guard.distinctive_conflict "
              f"import FAILED — cross-track merge-safety guard is OFF: {e}")
        return None


def _is_bucket_restatement(text, clock, anchor_text, anchor_clock) -> bool:
    """Is this member a restatement of (or logistics about) the anchor?
    Imperative-led -> yes. Its OWN clock time differing from the anchor's
    -> no (a real separate event). A distinctive-marker conflict (different
    honoree / week number / begins-vs-ends, clock times stripped first) ->
    no. Otherwise >= 0.6 title containment with the anchor, or no
    distinctive tokens of its own."""
    if is_instruction_lead(text):
        return True
    if clock and clock != (anchor_clock or ""):
        return False                  # carries its own clock time
    toks = title_distinctive_tokens(text)
    if not toks:
        return True                   # nothing of its own — boilerplate
    _dc = _get_distinctive_conflict()
    if _dc is not None and _dc(strip_clock_times(anchor_text),
                               strip_clock_times(text)):
        return False                  # markers of a DIFFERENT instance
    return title_containment(text, anchor_text) >= 0.6


def classify_same_source_bucket(members):
    """The one-thing test for a same-source same-day bucket.

    `members`: list of {'text': str, 'clock': 'HH:MM' or '', 'kind':
    'event'|'action'} in bucket order. Returns a dict:

      one_thing  True -> collapse the WHOLE bucket to one row (the
                 Benny / camp-prep shape). 'anchor' is the member index
                 the collapsed parent should be seated on.
      one_thing  False -> a DISTINCT-EVENTS pile: render as a source
                 group (banner + full rows). 'anchors' are the indexes
                 that stay full rows; 'attach' maps each anchor to the
                 member indexes that fold under it as sub-lines
                 (restatements + matching logistics); 'loose' are
                 logistics that matched no anchor — they stay full rows
                 under the banner too (never dropped).

    Safety carried over from the honoree lesson (Gabe/Celina): >= 2
    distinct party honorees anywhere in the bucket force the grouped
    (never-collapsed) shape, and an honoree-keyed logistics line only
    ever attaches to an anchor naming the SAME honoree."""
    texts = [str((m or {}).get("text") or "") for m in members]
    clocks = [str((m or {}).get("clock") or "").strip() for m in members]
    kinds = [str((m or {}).get("kind") or "") for m in members]
    n = len(members)

    # Logistics-shaped members can never anchor in phase 1: imperative
    # instructions, detail-marker leads (Note:/Alternatively,/... — anchor
    # hardening 2026-06-12), whole-title calendar boilerplate, and the
    # generic "Event at <location>" venue placeholder (defect 4,
    # 2026-06-12) — it names no event of its own, only where one happens
    # (the Dalton row in the Benny five-row scatter).
    logistics = [i for i in range(n)
                 if is_instruction_lead(texts[i])
                 or _never_anchors(texts[i])
                 or _GENERIC_EVENT_AT.match(_normalize_quotes(texts[i]))]
    logistics_set = set(logistics)
    nonlog = [i for i in range(n) if i not in logistics_set]
    # Events make better anchors than to-dos, and a TIMED event beats an
    # untimed one (anchor preference order, 2026-06-12).
    # Event-like kind: accept BOTH the digest_sender shape ('event') and the
    # radar shape ('dated') so the seam is robust, not dependent on every
    # caller remembering to convert dated->event (2026-06-13 shared-seam
    # hardening). Anything else (action / deadline / dateless) ranks last.
    cand_order = sorted(
        nonlog,
        key=lambda i: ((0 if clocks[i] else 1)
                       if kinds[i] in ("event", "dated") else 2, i))

    anchors: list = []
    attach: dict = {}
    for i in cand_order:
        target = None
        for a in anchors:
            if _is_bucket_restatement(texts[i], clocks[i],
                                      texts[a], clocks[a]):
                target = a
                break
        if target is None:
            anchors.append(i)
            attach[i] = []
        else:
            attach[target].append(i)

    honorees = {h for h in (event_key(t) for t in texts) if h}
    if len(anchors) <= 1 and len(honorees) < 2:
        # Anchor hardening (2026-06-12): a phase-1 anchor wins; otherwise
        # the preference-ordered fallback election (actionable imperative
        # with stakes > anything else > venue placeholder). If NO valid
        # anchor exists (every row a detail marker / calendar boilerplate),
        # the bucket does NOT collapse — rows stay loose, never inverted.
        anchor = anchors[0] if anchors else elect_fallback_anchor(texts)
        if anchor is None:
            return {"one_thing": False, "anchor": None,
                    "anchors": [], "attach": {}, "loose": list(range(n))}
        return {"one_thing": True, "anchor": anchor,
                "anchors": anchors, "attach": attach, "loose": []}

    loose = []
    for i in logistics:
        hk = event_key(texts[i])
        target, best = None, 0.0
        for a in anchors:
            if hk:
                # Honoree-keyed logistics only ride with the SAME honoree.
                if event_key(texts[a]) == hk:
                    target = a
                    break
                continue
            score = title_containment(texts[i], texts[a])
            if score > best:
                target, best = a, score
        if target is not None and (hk or best >= 0.6):
            attach[target].append(i)
        else:
            loose.append(i)
    return {"one_thing": False, "anchor": None,
            "anchors": anchors, "attach": attach, "loose": loose}


# ---- Program-setup fold (2026-08-14, founder ask) --------------------------
# One digest listed essentially the same TeamSideline instruction three times
# ("Download the TeamSideline app", "Sign in using the registration email",
# "Use TeamSideline for team communication") as three separate rows. The same
# scatter shape covers several forms from one school and several registration
# steps for one camp. Package the steps into ONE card. The founder's rule is
# the trigger, verbatim: combine ONLY when the items concern the same child,
# the same program and the same deadline. Separate events remain separate.
#
# Program identity must be PROVABLE, never guessed:
#   * Trigger A — a CamelCase product/program token ("TeamSideline",
#     "ClassDojo", "SignUpGenius") present in EVERY member's title. Real
#     events are named ("Championship Game"), not step-led, so the
#     step-shape requirement keeps two genuine events that happen to name
#     the same platform from folding.
#   * Trigger B — the same SOURCE EMAIL, for steps that carry no deadline
#     at all (the registration-confirmation email whose instructions are
#     undated; the existing same-source-day fold requires a dated bucket,
#     which is exactly why this shape escaped it).

# Setup/instruction verbs that lead a program step. Deliberately SEPARATE
# from _INSTRUCTION_LEAD_RE: that regex feeds classify_same_source_bucket
# (gate-ON behavior of the same-source fold), so widening it would move
# existing folds. This one is consulted only by the program-setup fold.
_PROGRAM_STEP_LEAD_RE = re.compile(
    r"^\s*(?:please\s+|kindly\s+|don'?t\s+forget\s+(?:to\s+)?|"
    r"remember\s+to\s+)?"
    r"(?:download|install|log\s*in(?:to)?|login|sign(?:\s*(?:in|up|into))?|"
    r"create|register|activate|set\s*up|use|join|add|open|complete|"
    r"submit|upload|verify|update|enable|confirm|fill\s*(?:in|out)|"
    r"return|pay|review|choose|select|check|visit|go\s+to|bookmark)\b",
    re.I,
)

# CamelCase product token: two+ internal capitalized runs ("TeamSideline",
# "GoHealth"). Surname shapes (McKenna, MacAllister) are people, never
# programs — a kid named McKenna must not mint a "McKenna setup" card.
_CAMEL_TOKEN_RE = re.compile(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b")
_SURNAME_CAMEL_RE = re.compile(r"^(?:Mc|Mac)[A-Z]")


def is_program_step(title: str) -> bool:
    """True when the title is a setup/instruction step (download/sign in/
    register/upload/...) — an instruction ABOUT a program, never an event."""
    return bool(_PROGRAM_STEP_LEAD_RE.match(_normalize_quotes(title or "")))


def program_tokens(title: str) -> dict:
    """CamelCase program tokens in the title, keyed lowercase ->
    display-case ("teamsideline" -> "TeamSideline"). Surname shapes
    (Mc*/Mac*) excluded."""
    out: dict = {}
    for m in _CAMEL_TOKEN_RE.finditer(_normalize_quotes(title or "")):
        tok = m.group(1)
        if _SURNAME_CAMEL_RE.match(tok):
            continue
        out.setdefault(tok.lower(), tok)
    return out


def group_program_steps(items: list) -> list:
    """Cluster program-setup steps per the founder's rule: same child, same
    program, same deadline. Items are shaped {'title', 'date', 'kid',
    'source'}. Returns a list of dicts, input order preserved:

        {'items': [original items], 'program': 'TeamSideline' or ''}

    A group folds at >= 2 members; everything else passes through as a
    1-item group. Never drops.

      * Trigger A: step-shaped items sharing a CamelCase program token,
        the same kid label AND the same deadline day (undated '' is its
        own day — a dated and an undated step never fold).
      * Trigger B: UNDATED step-shaped items sharing the same source email
        and kid ('program' is '' — the caller labels the card from the
        sender org instead).

    Different kids never fold (the key carries the kid), different
    deadline days never fold, and non-step titles never participate — so
    two distinct events naming the same platform stay separate rows."""
    n = len(items or [])
    stepish = []
    for it in (items or []):
        title = _field(it, "title") or ""
        stepish.append(is_program_step(title))

    def _kid(it):
        return (_field(it, "kid") or "").strip().lower()

    def _day(it):
        return (_field(it, "date") or "")[:10]

    # ---- Trigger A: shared CamelCase program token.
    token_buckets = {}      # (kid, day, token_lower) -> [indexes]
    for i, it in enumerate(items or []):
        if not stepish[i]:
            continue
        for low, disp in program_tokens(_field(it, "title") or "").items():
            token_buckets.setdefault(
                (_kid(it), _day(it), low), {"disp": disp, "idx": []}
            )["idx"].append(i)
    assigned = {}           # index -> group id
    groups = {}             # group id -> {'items': [...], 'program': str}
    # Biggest bucket wins when an item names two programs; each item folds
    # at most once.
    for key, b in sorted(token_buckets.items(),
                         key=lambda kv: -len(kv[1]["idx"])):
        free = [i for i in b["idx"] if i not in assigned]
        if len(free) < 2:
            continue
        gid = ("token",) + key
        groups[gid] = {"items": [], "program": b["disp"]}
        for i in free:
            assigned[i] = gid

    # ---- Trigger B: same source email, all members undated.
    src_buckets = {}        # (kid, source) -> [indexes]
    for i, it in enumerate(items or []):
        if i in assigned or not stepish[i] or _day(it):
            continue
        src = (_field(it, "source") or "").strip()
        if not src:
            continue
        src_buckets.setdefault((_kid(it), src), []).append(i)
    for key, idxs in src_buckets.items():
        if len(idxs) < 2:
            continue
        gid = ("source",) + key
        groups[gid] = {"items": [], "program": ""}
        for i in idxs:
            assigned[i] = gid

    # ---- Emit, input order preserved; a group sits at its first member.
    out = []
    emitted = set()
    for i in range(n):
        gid = assigned.get(i)
        if gid is None:
            out.append({"items": [items[i]], "program": ""})
        elif gid not in emitted:
            emitted.add(gid)
            g = groups[gid]
            g["items"] = [items[j] for j in range(n)
                          if assigned.get(j) == gid]
            out.append(g)
    return out


def group_logistics(items: list) -> list:
    """Cluster logistics lines about the same party (same honoree), with a date
    guard so two different same-honoree events on different dates don't fold.
    Returns a list of groups (each a list of original items, input order);
    ungroupable items are singletons. Never drops.

    Keyed by HONOREE (not source email) so a party whose logistics span several
    emails still folds into one row. Distinct parties (different honoree) and
    camp/newsletter rows (no possessive-party phrase) are never grouped, so this
    can't reproduce the 11-RSVP / camp-theme-day over-merges.

    Same-email fallback (2026-06-10): a logistics line that references the
    event only GENERICALLY ("Note: siblings cannot be accommodated at the
    party...") gets no honoree key, but when it comes from the SAME source
    email as exactly ONE honoree bucket, it's the same invite — absorb it.
    Strict: requires a generic party/birthday reference in the text AND an
    unambiguous (single-honoree) source email, so an unrelated to-do in the
    same email, or a two-party email, never folds."""
    buckets = {}      # honoree -> [items]
    order = []
    keyless = []
    singles = []
    for it in items:
        key = event_key(_field(it, "title"))
        if key:
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(it)
        else:
            keyless.append(it)
    # Same-source-email absorption pass for keyless logistics lines.
    src_to_keys = {}  # source_email_id -> set of honoree keys seen in that email
    for k in order:
        for member in buckets[k]:
            src = _field(member, "source_email_id")
            if src:
                src_to_keys.setdefault(src, set()).add(k)
    for it in keyless:
        src = _field(it, "source_email_id")
        candidate_keys = src_to_keys.get(src) if src else None
        if (candidate_keys and len(candidate_keys) == 1
                and _GENERIC_EVENT_REF.search(_normalize_quotes(_field(it, "title") or ""))):
            buckets[next(iter(candidate_keys))].append(it)
        else:
            singles.append([it])
    groups = []
    for k in order:
        grp = buckets[k]
        dates = {(_field(it, "date") or "")[:10] for it in grp if _field(it, "date")}
        if len(dates) <= 1:
            groups.append(grp)                     # one party (allow undated members)
        else:
            by_date = {}                            # conflicting dates -> split per date
            for it in grp:
                by_date.setdefault((_field(it, "date") or "")[:10] or "_undated", []).append(it)
            groups.extend(by_date.values())
    return groups + singles
