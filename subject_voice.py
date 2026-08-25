"""subject_voice.py — the "assistant voice" subject-line lever.

Founder-approved 2026-07-06 for a 4-account test cohort. Instead of the
mechanical open-rate lead subject ("Today: <title truncated...> + N more"),
this composes a hand-written SENTENCE from a fixed template set, filling slots
ONLY from verified fields of an item that actually renders in the body.

Pure + deterministic. The single public entry point,
``compose_subject_voice``, takes normalized candidate item dicts (built by the
caller from the body-truth survivor set), the registered kids, and the user's
local ``now``. It returns a finished subject string or ``None`` — and ``None``
means "no confident match", so the caller falls back to the CURRENT subject
lever unchanged. This module never truncates a subject with an ellipsis and
never emits a dollar amount, an em-dash, or an exclamation mark.

Candidate item schema (what the caller passes in each dict):
    kind        'event' | 'action' | 'schedule_change'
    text        the display text (event title / action task / change text)
    child_name  raw attribution string ('Benji', 'Jack, Lucie', 'Family', '')
    date        'YYYY-MM-DD' (event date, action deadline, or change date)
    item_type   optional secondary hint (may be '')

Template set (customer copy — verbatim except slot syntax; sentence case; no
exclamation marks; no dollar amounts ever):
    first_day_camp  "First day of camp today"
                    "{kid}'s first day of camp is {when}"
    theme_day       "{kid} has {theme} {when}"
                    "{kid1} & {kid2} have {theme} {when}"
    form_due        "{kid}'s {thing} {due_phrase}"
    payment_due     "{org} payment due {when}"   (NEVER an amount)
    party_invite    "{kid} is invited to {honoree}'s party {when}"
    rsvp_due        "RSVP for {honoree}'s party by {when}"
    closure         "No camp {when}" / "School closed {when}"
    appointment     "{kid}'s {appt} {when}"
    multi_today     "{n} things need you today"   (n>=2 actionable today)

The quiet "All clear today. Next up: {thing}" template was deleted
2026-08-14 (founder: no more those headlines). An empty today now
returns None so the mechanical lever leads with "Coming up:".
"""

from __future__ import annotations

import os
import re
from datetime import datetime, date
from typing import Optional, List, Dict, Tuple

# The composed subject (BEFORE the per-day " · <Mon D>" thread stamp the caller
# appends) may not exceed this. A longer candidate is NOT truncated — the
# composer returns None and the caller falls back. A subject must never carry an
# ellipsis.
MAX_LEN = 65

_KIDLESS_NAMES = frozenset({
    'family', 'unknown', 'both', 'all', 'kids', 'children', 'everyone', '',
})

# ---------------------------------------------------------------------------
# Slot sanitation
# ---------------------------------------------------------------------------

# Any dollar figure — a payment/appointment/theme slot must never carry one.
_DOLLAR_RE = re.compile(r'(?:usd\s*)?\$\s*\d[\d,]*(?:\.\d+)?|\b\d[\d,]*\.\d{2}\b',
                        re.IGNORECASE)
# Trailing time/date noise the parser sometimes leaves on a title.
_TRAILING_DATE_RE = re.compile(
    r'[\s,\-–—]+(?:on\s+)?(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*'
    r'(?:\s+\w+\s+\d{1,2})?\s*$', re.IGNORECASE)


def _sanitize_slot(s: str) -> str:
    """Strip dollar amounts + em/en-dashes from an extracted slot value.

    A slot is free text pulled from a title/task, so it can contain a stray
    amount or dash that the templates must never surface. Never raises."""
    if not s:
        return ''
    s = _DOLLAR_RE.sub('', s)
    s = s.replace('—', ' ').replace('–', ' ').replace('&mdash;', ' ')
    s = re.sub(r'\s+', ' ', s).strip(' .,:;-')
    return s


# --- title normalization (real production titles) --------------------------
# Real stored titles are org-stuffed: "Ramapo Country Day Camp: Favorite Team
# Day (Theme Day Week 2)", "First day of camp at Mohawk Day Camp via CampSite".
# We classify + fill slots from the CLEANED CORE, not the raw string.
_ORG_PREFIX_RE = re.compile(
    r"^([A-Z][A-Za-z0-9&'.\-]*(?:\s+[A-Z][A-Za-z0-9&'.\-]*){0,5}):\s+(?=\S)")
_VIA_SUFFIX_RE = re.compile(r'\s+via\s+\S.*$', re.I)
_PAREN_RE = re.compile(r'\s*\([^)]*\)')
_INVOICE_RE = re.compile(r'\s*#\s*\d[\d\-]*', re.I)


def _normalize_title(text: str):
    """Strip a leading 'Org Name: ' prefix, a trailing ' via <Platform>'
    suffix, parenthetical qualifiers, and invoice numbers. Returns
    (core, org_prefix). The org prefix is required to be all-Title-case words
    so a meaningful clause prefix ('RSVP for ...', 'Reminder to ...') is left
    intact. Never raises."""
    t = (text or '').strip()
    org_prefix = ''
    try:
        m = _ORG_PREFIX_RE.match(t)
        if m:
            org_prefix = m.group(1).strip()
            t = t[m.end():].strip()
        t = _VIA_SUFFIX_RE.sub('', t)
        t = _PAREN_RE.sub(' ', t)
        t = _INVOICE_RE.sub(' ', t)
        t = re.sub(r'\s+', ' ', t).strip()
    except Exception:
        return ((text or '').strip(), '')
    return (t or (text or '').strip(), org_prefix)


def _mid_case(s: str) -> str:
    """Lowercase for mid-sentence use, preserving ALL-CAPS acronyms (WDS, JCC).

    "Camp health forms" -> "camp health forms"; "WDS forms" -> "WDS forms"."""
    out = []
    for w in (s or '').split():
        if len(w) > 1 and w.isupper():
            out.append(w)
        else:
            out.append(w.lower())
    return ' '.join(out)


# ---------------------------------------------------------------------------
# Kid-name extraction
# ---------------------------------------------------------------------------

def _kids_from(child_name: str) -> List[str]:
    """First name(s) from an item's child_name.

    Comma/&/and separated -> a list. >2 names, or a Family/unknown/blank
    value -> [] (the caller uses a kid-less template variant). First names
    only. De-duped, order preserved."""
    raw = (child_name or '').strip()
    if raw.lower() in _KIDLESS_NAMES:
        return []
    parts = [p.strip() for p in re.split(r',|&|\band\b', raw) if p.strip()]
    firsts: List[str] = []
    for p in parts:
        toks = p.split()
        if not toks:
            continue
        first = toks[0]
        if first.lower() in _KIDLESS_NAMES:
            continue
        if first not in firsts:
            firsts.append(first)
    if len(firsts) > 2:
        return []
    return firsts


def _kid_join(kids: List[str]) -> str:
    """'Evie' | 'Jack & Lucie'. Caller guarantees len in (1, 2)."""
    if len(kids) == 1:
        return kids[0]
    return f"{kids[0]} & {kids[1]}"


# ---------------------------------------------------------------------------
# When / weekday phrasing
# ---------------------------------------------------------------------------

def _parse_date(iso: str) -> Optional[date]:
    try:
        return datetime.strptime((iso or '')[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def _rel_of(iso: str, today: date) -> Optional[Tuple[str, str]]:
    """('today'|'tomorrow'|'future', when_phrase) or None for past/unparseable.

    when_phrase is only meaningful for the 'future' bucket. Within the next
    6 days it is the bare weekday ("Thursday") — unambiguous, there is only
    one such Thursday ahead. Beyond that the weekday alone is a LIE by
    implication ("on Thursday" reads as this week), so the explicit date is
    appended ("Thursday, Jul 30"). Founder anchor (2026-07-17): "Jack &
    Lucie have Superhero Day on Thursday" for an event 13 days out, made
    worse by the Gmail-threading date stamp landing right after it — the
    sent subject read "…on Thursday · Jul 17" for a July 30 event (and Jul
    17 wasn't even a Thursday)."""
    d = _parse_date(iso)
    if d is None:
        return None
    delta = (d - today).days
    if delta < 0:
        return None
    if delta == 0:
        return ('today', '')
    if delta == 1:
        return ('tomorrow', '')
    if delta <= 6:
        return ('future', d.strftime('%A'))
    return ('future', f"{d.strftime('%A')}, {d.strftime('%b')} {d.day}")


def _when_word(rel: Tuple[str, str]) -> str:
    """Bare word for a {when} slot: 'today' | 'tomorrow' | 'Friday'."""
    kind, weekday = rel
    if kind == 'future':
        return weekday
    return kind


def _on_when(rel: Tuple[str, str]) -> str:
    """{when} for templates that read 'on <weekday>' in the future but a bare
    'today'/'tomorrow' up close: 'today' | 'tomorrow' | 'on Friday'."""
    kind, weekday = rel
    if kind == 'future':
        return f"on {weekday}"
    return kind


# ---------------------------------------------------------------------------
# Type detection + slot extraction (conservative regexes)
# ---------------------------------------------------------------------------

_FIRST_DAY_RE = re.compile(
    r'\b(first day (?:of |at |back )?|camp (?:starts|begins)|opening day)', re.I)

_THEME_DAY_RE = re.compile(
    r'\b('
    r'(?:favou?rite team|spirit|wacky|crazy hair|crazy hat|crazy sock|'
    r'pajama|pj|twin|tie-?dye|colou?r war|colou?r|costume|dress-?up|'
    r'super\s*hero|jersey|team|beach|water|neon|hawaiian|t-?shirt|'
    r'pride|western|backwards|mismatch|holiday|theme|hat)'
    r'\s+day)\b', re.I)

_FORM_WORD_RE = re.compile(
    r'\b(permission (?:slip|form)s?|health forms?|medical forms?|'
    r'consent forms?|waivers?|forms?|paperwork|registration forms?)\b', re.I)
_DUE_RE = re.compile(
    r'\b(due|deadline|submit|complete|sign|return|turn in|fill out|send in)\b',
    re.I)

_PAYMENT_RE = re.compile(
    r'\b(payment|tuition|invoice|balance|deposit|amount due|autopay|'
    r'auto-?debit)\b', re.I)

_PARTY_RE = re.compile(r'\b(birthday party|birthday|party|invitation|invited)\b',
                       re.I)
_RSVP_RE = re.compile(r'\b(rsvp|respond|reply|please let|kindly let)\b', re.I)
_HONOREE_RE = re.compile(
    r"\b([A-Z][a-z]+)(?:'s|’s)\s+(?:\d+(?:st|nd|rd|th)\s+)?"
    r"(?:birthday|party)", )

_CLOSURE_RE = re.compile(
    r'\b(no (?:camp|school|session|classes)|(?:camp|school)s?\s+(?:is\s+|will\s+be\s+)?closed|'
    r'day off|not in session|closed for)\b', re.I)

# "First day of school" (not camp). Used so a Wednesday letter cannot
# render a guessed "school is closed today" when first day is tomorrow.
_FIRST_DAY_SCHOOL_RE = re.compile(
    r'\bfirst day\b(?:\s+\w+){0,8}\s+\bschool\b|'
    r'\bschool\b(?:\s+\w+){0,8}\s+\bfirst day\b',
    re.I)

# Published school-calendar rows that mean the child does not go.
_HARD_SCHOOL_CLOSED_KINDS = frozenset({'no_school', 'pd_day'})


def looks_like_school_closure(text: str) -> bool:
    """True when the words would support a 'school is closed' claim.

    Camp-only closures are excluded so 'No camp today' stays its own
    template. 'Early dismissal' does not match.
    """
    core = (text or '').strip()
    if not core or not _CLOSURE_RE.search(core):
        return False
    low = core.lower()
    if 'school' not in low:
        return False
    return True


def _stamped_from_school_calendar(item: Dict) -> bool:
    if item.get('_school_calendar') or item.get('published_closure'):
        return True
    src = (item.get('source') or '').strip().lower()
    if src == 'school_calendar':
        return True
    subj = (item.get('source_subject') or '').strip().lower()
    return subj == 'published school calendar'


def is_hard_school_closure(item: Optional[Dict]) -> bool:
    """True when a published calendar marked a day the child does not go.

    Newsletter / parser 'no school' text is not enough. A published
    half-day, conference, or first day is still a school day — stamping
    it from the calendar must not become 'School closed today'.
    """
    if not isinstance(item, dict):
        return False
    kind = (item.get('_school_calendar_kind') or '').strip().lower()
    if kind:
        return kind in _HARD_SCHOOL_CLOSED_KINDS
    # Legacy stamp with no kind: still a published closed day.
    return _stamped_from_school_calendar(item)


def should_block_school_closed_lead(text: str, item: Optional[Dict] = None) -> bool:
    """True when this must not lead the inbox as school-closed."""
    if not looks_like_school_closure(text):
        return False
    return not is_hard_school_closure(item)


def has_upcoming_first_day_of_school(items, today_iso: str) -> bool:
    """True when this letter already has first day of school after today."""
    today = (today_iso or '')[:10]
    if not today:
        return False
    for it in items or []:
        if not isinstance(it, dict):
            continue
        title = (it.get('title') or it.get('text') or it.get('change')
                 or it.get('task') or '')
        if not _FIRST_DAY_SCHOOL_RE.search(title):
            continue
        if re.search(r'\bcamp\b', title, re.I):
            continue
        date = (it.get('date') or it.get('deadline')
                or it.get('start_time') or '')[:10]
        if date and date > today:
            return True
    return False


def should_hide_guessed_today_school_closed(item, today_iso: str,
                                           first_day_coming: bool) -> bool:
    """Hide a guessed 'no school today' row when first day is still ahead.

    Does not hide a published calendar day. Does not hide a first-day row.
    Future 'No School' dates still render in Coming Up.
    """
    if not first_day_coming or not isinstance(item, dict):
        return False
    date = (item.get('date') or '')[:10]
    today = (today_iso or '')[:10]
    # Undated "No School" banners still sit in the near-term box. Treat
    # them like today when first day is still ahead.
    if date and date != today:
        return False
    text = (item.get('title') or item.get('change') or item.get('text')
            or item.get('task') or '')
    if not looks_like_school_closure(text):
        return False
    if is_hard_school_closure(item):
        return False
    return True


_APPT_RE = re.compile(
    r'\b(parent-?teacher conference|conference|appointment|dentist|dental|'
    r'doctor|pediatrician|orthodontist|check-?up|checkup|physical|'
    r'well[- ]?(?:child|visit)|eye exam|vision (?:screening|exam)|'
    r'evaluation|assessment)\b', re.I)


def _strip_lead_verb(t: str) -> str:
    return re.sub(
        r'^(?:please\s+)?(complete|submit|sign|return|fill out|finish|'
        r'send in|turn in|pay|rsvp to|rsvp for|review|confirm|update|check|'
        r'read|verify|approve|renew|register for|register|write|put|mark|'
        r'label|order|purchase|buy|schedule|book|make sure to|remember to)\s+',
        '', t, flags=re.I).strip()


def _strip_kid_possessive(t: str, kids: List[str]) -> str:
    for k in kids:
        t = re.sub(rf"^{re.escape(k)}(?:'s|’s)?\s+", '', t, flags=re.I)
    return t.strip()


def _extract_form_thing(text: str, kids: List[str]) -> Optional[str]:
    t = _strip_lead_verb(text or '')
    t = _strip_kid_possessive(t, kids)
    # Drop a trailing due/deadline clause.
    t = re.sub(r'\s*(?:is|are)?\s*(?:due|deadline).*$', '', t, flags=re.I)
    t = _sanitize_slot(t)
    if not t or not _FORM_WORD_RE.search(t):
        return None
    if len(t) > 32:
        return None
    return _mid_case(t)


def _due_phrase(thing: str, rel: Tuple[str, str]) -> str:
    last = thing.split()[-1] if thing else ''
    verb = 'are' if last.lower().endswith('s') else 'is'
    return f"{verb} due {_when_word(rel)}"


def _extract_org(core: str, org_prefix: str = '') -> Optional[str]:
    """A clean org name for a payment subject, e.g.
      'Review Hannah Senesh TADS invoice #... payment settings' -> 'Hannah Senesh'
      'Camp Walden tuition payment due'                         -> 'Camp Walden'
    Strategy 1: the leading run of Title-case words (initial cap + lowercase
    body, so an ALL-CAPS platform acronym like 'TADS' terminates the run) after
    the imperative verb. Strategy 2: the stripped 'Org Name:' prefix, minus any
    trailing acronym. None when neither is clean (the caller then says just
    'Payment due <when>'). Never carries a dollar amount."""
    t = _sanitize_slot(_strip_lead_verb(core or ''))
    words = t.split()
    run: List[str] = []
    for w in words:
        wc = w.strip("'.,:;")
        if re.match(r"^[A-Z][a-z][A-Za-z'&.\-]*$", wc) and wc.lower() not in (
                'the', 'your', 'this', 'please', 'review', 'confirm'):
            run.append(wc)
            if len(run) == 3:
                break
        else:
            break
    org = ' '.join(run).strip()
    if len(org) >= 3:
        return org
    if org_prefix:
        pw = org_prefix.split()
        while len(pw) > 1 and pw[-1].isupper():
            pw.pop()
        cand = ' '.join(pw).strip()
        if len(cand) >= 3:
            return cand
    return None


_APPT_LABELS = [
    (re.compile(r'parent-?teacher conference|conference', re.I),
     'parent-teacher conference'),
    (re.compile(r'\b(dentist|dental)\b', re.I), 'dentist appointment'),
    (re.compile(r'\borthodontist\b', re.I), 'orthodontist appointment'),
    (re.compile(r'\b(pediatrician|doctor|well[- ]?(?:child|visit)|physical)\b',
                re.I), "doctor's appointment"),
    (re.compile(r'\beye exam|vision (?:screening|exam)\b', re.I), 'eye exam'),
    (re.compile(r'\bcheck-?up|checkup\b', re.I), 'checkup'),
    # Echo the row's OWN word (Sat 2026-08-22 QA): a "letter study
    # assessment" row worded as "evaluation" in the subject made the parent
    # search the body for an evaluation that is not there. The subject must
    # use a word findable in the row it names.
    (re.compile(r'\bevaluation\b', re.I), 'evaluation'),
    (re.compile(r'\bassessment\b', re.I), 'assessment'),
]

# "Fall Conference sign-ups open" is not the conference. Danielle
# 2026-08-25: subject said Mila's parent-teacher conference on Sep 22;
# the row was sign-ups opening that day. Same class as "before first day"
# is not first day today.
_APPT_SIGNUP_RE = re.compile(
    r'\b(sign[- ]?ups?|sign up|register|registration|opens?|opening)\b', re.I)


def _appt_label(text: str) -> Optional[str]:
    if _APPT_SIGNUP_RE.search(text or ''):
        return None
    for rx, label in _APPT_LABELS:
        if rx.search(text or ''):
            return label
    if _APPT_RE.search(text or ''):
        return 'appointment'
    return None


# Camp-gear labeling to-do ("Write your camper's name in their camp t-shirt",
# "Label all clothing"). A real, recurring pre-camp action.
_GEAR_RE = re.compile(
    r'\b((?:camp\s+)?(?:t-?shirts?|shirts?|uniforms?|towels?|'
    r'water\s?bottles?|lunch\s?box(?:es)?|backpacks?|caps?|hats?|clothing|'
    r'clothes|belongings|gear|sneakers?|swimsuits?|bathing\s?suits?|'
    r'blankets?|sleeping\s?bags?|linens?))\b', re.I)
_LABEL_RE = re.compile(
    r'(\b(?:write|put|mark|iron|sew|print|stitch)\b.*\b'
    r'(?:name|initials)\b)|\blabel\b', re.I)


def _extract_gear(core: str) -> Optional[str]:
    m = _GEAR_RE.search(core or '')
    if not m:
        return None
    return _mid_case(_sanitize_slot(m.group(1)))


# Trailing connectors/prepositions that must never END a preheader label. A
# label is joined into "Also: A, B", so a label ending on one of these fuses
# into the next label ("...documents for, Charlotte's party" — jpkafenbaum
# 2026-07-08). Kept in sync with title_utils._DANGLING_TAIL_WORDS conceptually;
# a small local copy avoids an import cycle and is used only as a fallback.
_LABEL_DANGLING_TAIL_WORDS = frozenset({
    'and', 'or', 'but', 'so', 'for', 'nor', 'yet', 'to', 'of', 'in', 'on',
    'at', 'by', 'with', 'from', 'the', 'a', 'an', 'as', 'if', 'that', 'this',
    'your', 'our', 'their', 'his', 'her', 'its', 'my', 'plus', 'via', 'per',
    'about', 'into', 'onto', 'over', 'before', 'after', 'up', 'out', 'off',
    'without', 'within', 'toward', 'towards', 'regarding', 're',
})


def _strip_dangling_tail(t: str) -> str:
    """Retreat over any trailing connector/preposition so a truncated label
    doesn't end mid-phrase ('Gather required documents for' -> 'Gather required
    documents'). Prefers title_utils' canonical word set; falls back to the
    local copy. Fail-open: returns the input on any error."""
    try:
        try:
            from title_utils import _DANGLING_TAIL_WORDS as _tail
        except Exception:
            _tail = _LABEL_DANGLING_TAIL_WORDS
        words = t.split()
        while words and words[-1].strip(".,;:&'\"").lower() in _tail:
            words.pop()
        return ' '.join(words).strip(' .,:;-') or t
    except Exception:
        return t


def _short_thing(text: str) -> str:
    """A short, clean label for the quiet / preheader 'next up' slot."""
    core, _ = _normalize_title(text or '')
    t = _sanitize_slot(core)
    t = _TRAILING_DATE_RE.sub('', t).strip(' .,:;-')
    if not t:
        return ''
    if len(t) <= 34:
        # Even an untruncated label can end on a connector when the source title
        # itself does; strip it so the join never fuses ("... for, Charlotte's").
        return _strip_dangling_tail(t)
    cut = t[:34].rsplit(' ', 1)[0].strip(' .,:;-')
    cut = cut or t[:34].strip()
    return _strip_dangling_tail(cut)


def short_thing_was_cut(text: str) -> bool:
    """True when _short_thing() DROPPED words from `text`.

    THE TRUNCATION DISCRIMINATOR HAS A THIRD CASE (#267). The digest row title
    is cut by digest_sender._v2_new_title_cap, which ALWAYS appends "..." — so
    "ends in an ellipsis = the renderer cut it" holds there. _short_thing's
    34-char label cut appends NOTHING, so its output ("Confirm which weeks
    Riley", "Complete the Over the Counter") reads exactly like a title the
    PARSER stored incomplete. That is a renderer cut wearing the parser class's
    clothes, and it is why this predicate exists: it lets a caller mark the cut
    instead of guessing which layer produced the fragment.

    Reports the sanitize/normalize pipeline's own answer (it calls _short_thing)
    rather than re-deriving the cut, so it can never disagree with what was
    actually rendered. The dangling-tail retreat counts as a cut too — a word
    was dropped either way. Pure; never raises (False on any error, which is the
    fail-open direction: the caller then leaves the label exactly as today)."""
    try:
        core, _ = _normalize_title(text or '')
        t = _sanitize_slot(core)
        t = _TRAILING_DATE_RE.sub('', t).strip(' .,:;-')
        out = _short_thing(text)
        return bool(t) and bool(out) and len(out) < len(t)
    except Exception:
        return False


# "...before first day", "by the first day", "prior to first day": the row
# is a deadline RELATIVE to the first day, not the first day itself.
_FIRST_DAY_REL_PREFIX_RE = re.compile(
    r'\b(?:before|by|until|prior\s+to|ahead\s+of)\s*(?:the\s+)?$', re.I)


def _firstday_guard_enabled() -> bool:
    """SUBJECT_VOICE_FIRSTDAY_GUARD (unset = ON). Heather's live subject
    2026-08-24 read "Charles's first day of camp is today" off a forms
    to-do that said "Complete camper's medical/health forms ... BEFORE
    first day" — camp had not started; the claim was false on its face.
    Set 0 to restore the previous template match. SUNSET: retire (make
    unconditional) once ON two clean weeks with no first-day subject
    regressions — it is a precision rule on one template."""
    raw = (os.environ.get('SUBJECT_VOICE_FIRSTDAY_GUARD') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def _first_day_is_relative(core: str, start: int) -> bool:
    """True when the "first day" phrase at `start` is preceded by a
    relative preposition — the sentence is about something due before
    the first day, so the first-day template must not fire. The item
    falls through to the other templates (form_due is usually the true
    one). Fail-open to the old behavior when the guard is off."""
    if not _firstday_guard_enabled():
        return False
    return bool(_FIRST_DAY_REL_PREFIX_RE.search(core[:start]))


# ---------------------------------------------------------------------------
# Single-item composer
# ---------------------------------------------------------------------------

def _compose_one(item: Dict, rel: Tuple[str, str],
                 max_len: int) -> Optional[Tuple[str, str]]:
    """Classify one candidate + render its sentence. Returns (type, sentence)
    or None. The sentence is guaranteed <= max_len; a longer one returns None
    (the composer never truncates)."""
    raw = (item.get('text') or '').strip()
    if not raw:
        return None
    # Classify + fill slots from the CLEANED CORE (org prefix / via-suffix /
    # parentheticals stripped), never the org-stuffed raw title.
    core, org_prefix = _normalize_title(raw)
    if not core:
        return None
    kids = _kids_from(item.get('child_name'))
    kind = (item.get('kind') or '').strip().lower()
    item_type = (item.get('item_type') or '').strip().lower()
    when = _when_word(rel)

    # --- closure (schedule change or explicit closure text) --------------
    # Camp closures may still lead from newsletter text. School-closed
    # NEVER leads unless a published school calendar marked that day
    # closed. A schedule change that merely contains the word "school"
    # (early dismissal, first-day hours) is not a closure.
    _closure_hit = _CLOSURE_RE.search(core)
    if _closure_hit or kind == 'schedule_change':
        low = core.lower()
        sent = None
        if _closure_hit and 'camp' in low:
            sent = f"No camp {when}"
        elif looks_like_school_closure(core):
            if not is_hard_school_closure(item):
                return None
            sent = f"School closed {when}"
        if sent and len(sent) <= max_len:
            return ('closure', sent)
        # A schedule change that isn't a camp/school closure isn't a
        # confident voice match — fall through to None (caller falls back).
        if kind == 'schedule_change':
            return None

    # --- first day of camp ----------------------------------------------
    _first_m = _FIRST_DAY_RE.search(core)
    if (_first_m and re.search(r'\bcamp\b', core, re.I)
            and not _first_day_is_relative(core, _first_m.start())):
        if kids and len(kids) <= 2:
            sent = f"{_kid_join(kids)}'s first day of camp is {when}"
        else:
            sent = f"First day of camp {when}"
        if len(sent) <= max_len:
            return ('first_day_camp', sent)
        return None

    # --- theme / spirit day ---------------------------------------------
    m = _THEME_DAY_RE.search(core)
    if m and kids:
        theme = _sanitize_slot(core[m.start(1):m.end(1)])
        theme = ' '.join(w if (w.isupper() and len(w) > 1) else w.capitalize()
                         for w in theme.split())
        if theme:
            verb = 'has' if len(kids) == 1 else 'have'
            sent = f"{_kid_join(kids)} {verb} {theme} {_on_when(rel)}"
            if len(sent) <= max_len:
                return ('theme_day', sent)
        return None

    # --- appointment / conference ---------------------------------------
    appt = _appt_label(core)
    if appt and kids:
        sent = f"{_kid_join(kids)}'s {appt} {_on_when(rel)}"
        if len(sent) <= max_len:
            return ('appointment', sent)
        return None

    # --- party invite / RSVP --------------------------------------------
    # Only a genuine INVITE to another child's party — never the kid's OWN
    # birthday (an event, handled by the mechanical lever). Requires an
    # honoree who is not the item's own child, or an explicit RSVP signal.
    if _PARTY_RE.search(core):
        hm = _HONOREE_RE.search(core)
        honoree = _sanitize_slot(hm.group(1)) if hm else ''
        rsvp_signal = bool(_RSVP_RE.search(core)) or item_type in (
            'rsvp', 'rsvp_due')
        own_party = bool(honoree) and honoree.lower() in {
            k.lower() for k in kids}
        if honoree and not own_party:
            if rsvp_signal:
                sent = f"RSVP for {honoree}'s party by {when}"
                if len(sent) <= max_len:
                    return ('rsvp_due', sent)
                return None
            if kids:
                sent = (f"{_kid_join(kids)} is invited to "
                        f"{honoree}'s party {_on_when(rel)}")
                if len(sent) <= max_len:
                    return ('party_invite', sent)
                return None
        return None

    # --- payment due -----------------------------------------------------
    # Fires on a real payment/invoice/tuition task even without an explicit
    # "due" word when the item_type marks it financial. Never carries an
    # amount or invoice number (the template has neither slot).
    if _PAYMENT_RE.search(core) and (
            _DUE_RE.search(core) or item_type in (
                'payment', 'invoice', 'tuition', 'bill', 'autopay', 'billing')):
        org = _extract_org(core, org_prefix)
        if org:
            sent = f"{org} payment due {when}"
        else:
            sent = f"Payment due {when}"
        if len(sent) <= max_len:
            return ('payment_due', sent)
        return None

    # --- form / permission slip due -------------------------------------
    if _FORM_WORD_RE.search(core) and (
            _DUE_RE.search(core)
            or item_type in (
                'form', 'permission_slip', 'permission', 'health_form')):
        if not kids:
            return None
        thing = _extract_form_thing(core, kids)
        if not thing:
            return None
        sent = f"{_kid_join(kids)}'s {thing} {_due_phrase(thing, rel)}"
        if len(sent) <= max_len:
            return ('form_due', sent)
        return None

    # --- label the camp gear (name-in-shirt to-do) ----------------------
    if _LABEL_RE.search(core) and kids:
        gear = _extract_gear(core)
        if gear:
            sent = f"Label {_kid_join(kids)}'s {gear} by {when}"
            if len(sent) <= max_len:
                return ('label_gear', sent)
        return None

    return None


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

_EVENT_TYPES = frozenset({'first_day_camp', 'theme_day', 'appointment',
                          'closure'})
_DEADLINE_TYPES = frozenset({'form_due', 'payment_due', 'rsvp_due',
                             'party_invite', 'label_gear'})

# FIX 2b — a packing / gear / clothing-prep instruction. Used to headline a
# camp day as "camp prep" rather than itemize gear in the subject.
_PREP_RE = re.compile(
    r'\b(?:wear(?:s|ing)?|dress(?:ed|es)?|pack(?:ed|ing)?|bring'
    r'|label(?:led|ed)?|name[\s-]?tags?|rain\s+jacket|water\s+bottle'
    r'|sunscreen|towels?|belongings|bathing\s+suit|backpack|sneakers'
    r'|pool\s+shoes)\b', re.IGNORECASE)


def _camp_prep_subject(annotated_seq, when_word: str,
                       max_len: int = MAX_LEN) -> Optional[str]:
    """FIX 2b: when >= 2 camp prep items share the today/tomorrow bucket,
    headline the DAY ("Camp prep {when}: {n} things to pack", or
    "{kid}'s camp prep {when}" when they all belong to one kid) instead of
    itemizing gear in the subject. Counts events AND actions (a prep
    instruction is often mis-typed as an event). Requires at least one item to
    name a camp, so a generic packing day never mislabels as 'camp'. Returns
    the sentence or None. Never raises."""
    try:
        preps = []
        for _rel, it in annotated_seq:
            text = it.get('text') or ''
            itype = (it.get('item_type') or '').lower()
            if _PREP_RE.search(text) or 'prep' in itype or 'pack' in itype:
                preps.append(it)
        if len(preps) < 2:
            return None
        camp = any('camp' in (p.get('text') or '').lower()
                   or 'camp' in (p.get('item_type') or '').lower()
                   for p in preps)
        if not camp:
            return None
        kidsets = [_kids_from(p.get('child_name')) for p in preps]
        single = None
        if (all(len(ks) == 1 for ks in kidsets)
                and len({ks[0].lower() for ks in kidsets}) == 1):
            single = kidsets[0][0]
        if single:
            s = f"{single}'s camp prep {when_word}"
        else:
            s = f"Camp prep {when_word}: {len(preps)} things to pack"
        return s if len(s) <= max_len else None
    except Exception:
        return None


def compose_subject_voice(candidate_items: List[Dict], kids: List[str],
                          now_local, max_len: int = MAX_LEN) -> Optional[str]:
    """Compose an assistant-voice subject from body-truth survivor candidates.

    Priority (founder spec 2026-07-06):
      1. A today EVENT (first day / theme / appointment / closure) leads.
      2. Else today DEADLINES: >=2 actionable -> "N things need you today";
         exactly 1 -> its specific sentence. (The founder amendment: a
         deadline due TODAY may lead when there is no today event.)
      3. Else a tomorrow item (event, then deadline).
      4. Else None — never "All clear today" (founder 2026-08-14). The
         mechanical lever names the next event with "Coming up:".
    Returns None when nothing classifies confidently — the caller falls back
    to the current subject lever unchanged. ``kids`` is the registered-kid
    list (accepted for the stable signature / future validation); slot values
    come from each item's own child_name.

    Deterministic + pure. Never truncates with an ellipsis; never emits a
    dollar amount, em-dash, or exclamation mark."""
    if not candidate_items:
        return None
    try:
        today = now_local.date()
    except Exception:
        return None

    annotated: List[Tuple[Tuple[str, str], Dict]] = []
    has_today_raw = False
    for it in candidate_items:
        rel = _rel_of(it.get('date'), today)
        if rel is None:
            continue
        if rel[0] == 'today':
            has_today_raw = True
        annotated.append((rel, it))

    def _compose_list(seq):
        out = []
        for rel, it in seq:
            r = _compose_one(it, rel, max_len)
            if r:
                out.append((r[0], r[1]))
        return out

    today_ann = [a for a in annotated if a[0][0] == 'today']
    tomorrow_ann = [a for a in annotated if a[0][0] == 'tomorrow']
    future_ann = [a for a in annotated if a[0][0] == 'future']
    # SOONEST-FIRST (founder anchor 2026-07-18): future candidates arrived in
    # BODY order, so the first COMPOSABLE event won even when a nearer one
    # existed — her subject sold "Theme Day on Thursday, Aug 13" (26 days
    # out) while the body's own narrative said "Next up: Magic Show on July
    # 29". The subject must agree with the body: compose the soonest date
    # first. Stable sort keeps body order within one day.
    future_ann.sort(key=lambda a: ((a[1].get('date') or '')[:10]))

    # --- TODAY -----------------------------------------------------------
    # When today has any item, the voice must lead with a TODAY item (or bow
    # out to the mechanical lever) — it never headlines a future item while
    # burying today. Events-first; the founder amendment lets a deadline lead
    # only when there is no today event.
    if has_today_raw:
        today_results = _compose_list(today_ann)
        for typ, sent in today_results:
            if typ in _EVENT_TYPES:
                return sent
        # FIX 2b: a camp-prep day headlines the prep, never itemizes gear.
        _cp = _camp_prep_subject(today_ann, 'today', max_len)
        if _cp:
            return _cp
        today_deadlines = [(typ, sent) for typ, sent in today_results
                           if typ in _DEADLINE_TYPES]
        if len(today_deadlines) >= 2:
            s = f"{len(today_deadlines)} things need you today"
            if len(s) <= max_len:
                return s
        if today_deadlines:
            return today_deadlines[0][1]
        # Today has items but none composed a confident sentence — fall back
        # to the mechanical lever rather than skip today.
        return None

    # --- TODAY EMPTY: name the soonest composable item -------------------
    # Soonest first (tomorrow before future); within a day, events before
    # deadlines. A future theme/first-day/appointment still gets its own
    # sentence ("Jack & Lucie have Favorite Team Day on Friday").
    # SOONEST-DATE ONLY (founder anchor 2026-07-18): the future bucket is
    # restricted to items on the EARLIEST upcoming date. Before this, the
    # first COMPOSABLE item won — a theme day 26 days out beat a Magic Show
    # 11 days out (which fits no template), so the subject sold Aug 13 while
    # the body narrative said "Next up: ... July 29". If the soonest date's
    # items don't compose, bow out (None) — the mechanical lever names the
    # soonest item, agreeing with the body. Never "All clear today".
    if future_ann:
        _first_d = (future_ann[0][1].get('date') or '')[:10]
        future_compose = [a for a in future_ann
                          if (a[1].get('date') or '')[:10] == _first_d]
    else:
        future_compose = future_ann
    for seq, _when in ((tomorrow_ann, 'tomorrow'), (future_compose, None)):
        results = _compose_list(seq)
        for typ, sent in results:
            if typ in _EVENT_TYPES:
                return sent
        # FIX 2b: a tomorrow camp-prep day headlines the prep (future items keep
        # their specific per-item voice, so only the tomorrow bucket applies).
        if _when:
            _cp = _camp_prep_subject(seq, _when, max_len)
            if _cp:
                return _cp
        for typ, sent in results:
            if typ in _DEADLINE_TYPES:
                return sent

    # --- empty today: never "All clear today" ----------------------------
    # Founder 2026-08-14: that headline is done. Bow out so the mechanical
    # lever leads with "Coming up: {thing}" (or "Tomorrow:") instead of
    # claiming the day is clear. Item 4b already forbade it when a today
    # item existed; this forbids the phrase even on a genuinely empty today.
    return None


def looks_like_canceled_lead(text: str) -> bool:
    return bool(re.search(
        r'\b(canceled|cancelled|called off)\b', text or '', re.I))


def looks_like_first_day_today_claim(text: str) -> bool:
    return bool(re.search(
        r'first day .{0,40}\btoday\b|\btoday\b.{0,20}first day',
        text or '', re.I))


def claim_item_for_subject(text: str,
                           candidates: Optional[List[Dict]] = None
                           ) -> Optional[Dict]:
    """The candidate that makes a hard claim honest, or None.

    A published closed day, a dated first-day row, or a canceled row
    with a date / source email can keep the claim. A snack sitting
    next to an unsourced 'canceled today' does not. Unsure → None,
    and the caller uses the neutral briefing subject.
    """
    if not should_use_neutral_subject(text):
        return None
    for it in candidates or []:
        if isinstance(it, dict) and not should_use_neutral_subject(text, it):
            return it
    return None


def should_use_neutral_subject(text: str, item: Optional[Dict] = None) -> bool:
    """True when the subject asserts closed / first-day-today / canceled
    without a source. The caller then uses `neutral_briefing_subject`.

    School-closed needs the published calendar. First-day-today that is
    really "before first day" (Charles 2026-08-24) is a lie. Canceled
    needs a dated row or the source email. Unsure → do not claim.
    """
    t = (text or '').strip()
    if not t:
        return False
    if looks_like_school_closure(t) and not is_hard_school_closure(item):
        return True
    if looks_like_first_day_today_claim(t):
        if not isinstance(item, dict):
            return True
        raw = (item.get('text') or item.get('title') or '')
        m = _FIRST_DAY_RE.search(raw or '')
        if not m:
            return True
        if _first_day_is_relative(raw, m.start()):
            return True
        date = (item.get('date') or item.get('deadline') or '')[:10]
        if not date:
            # Composed "first day ... today" with no dated row is a lie.
            return True
    if looks_like_canceled_lead(t):
        if not isinstance(item, dict):
            return True
        raw = (item.get('text') or item.get('title') or '')
        if not looks_like_canceled_lead(raw):
            return True
        has_date = bool((item.get('date') or item.get('deadline') or '')[:10])
        has_src = bool(item.get('gmail_id') or item.get('source_email_id'))
        if not has_date and not has_src:
            return True
    return False


item_that_sources_subject = claim_item_for_subject


def neutral_briefing_subject(now_local, n_things: int = 0) -> str:
    """When a hard claim has no source: Your Tuesday briefing: 3 things."""
    try:
        weekday = now_local.strftime('%A')
    except Exception:
        weekday = 'daily'
    try:
        n = int(n_things or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return f'Your {weekday} briefing'
    thing = 'thing' if n == 1 else 'things'
    return f'Your {weekday} briefing: {n} {thing}'


def compose_preheader_companion(next_items: List[Dict],
                                max_len: int = 120) -> Optional[str]:
    """"Also: {next item}, {next item}" from the next 1-2 rendered survivors.

    ``next_items`` are the survivors AFTER the one the subject led with. Each
    is a dict with a 'text' field. Returns None when nothing usable is left,
    so the caller keeps its existing preheader. No em-dash / dollar / bang."""
    if not next_items:
        return None
    labels: List[str] = []
    for it in next_items[:2]:
        lbl = _short_thing(it.get('text'))
        if lbl and lbl not in labels:
            labels.append(lbl)
    if not labels:
        return None
    s = "Also: " + ", ".join(labels)
    if len(s) > max_len:
        s = "Also: " + labels[0]
    if len(s) > max_len:
        return None
    return s
