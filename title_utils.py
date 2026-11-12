"""title_utils.py

Pure helpers for cleaning event titles. Used by:
  - database.add_pending_event (write-time): strips a redundant
    "Name -- " prefix from titles before INSERT, and exposes which
    name matched so the caller can reconcile kid attribution.
  - digest_sender._v2_strip_kid_prefix (render-time backstop): same
    logic for legacy rows that pre-date the write-time strip.

Keeping the regex in ONE place means the two call sites can't drift.
No DB access, no Flask, no side effects — just string in, string out.
"""

from __future__ import annotations

import os
import re
from typing import Iterable, Optional, Tuple

GENERIC_LABELS = ('family', 'unknown', 'both')


def strip_title_html(text):
    """Remove markup bytes, including a clipped opening tag, without editing prose."""
    import html
    text = html.unescape(str(text or ''))
    text = re.sub(r'(?is)<(script|style)\b[^>]*>.*?</\1>', ' ', text)
    text = re.sub(r'</?[A-Za-z][A-Za-z0-9:-]*(?:\s+[^<>]*)?/?>', ' ', text)
    # Require an attribute assignment AND the tag terminator. Ordinary quoted
    # words or comparisons such as "6 > 8 pm" are not markup.
    text = re.sub(
        r'''(?ix)(?<!\S)(?:(?:target|href|class|style|rel|id|title)\s*=\s*
            (?:"[^"]*"|'[^']*')\s*)+>''', ' ', text)
    # A tag cut off before its closing ">" (a "<" then a letter, "/", "!" or
    # "?" and no ">" afterwards). "K<3" and "5 < 8" are not touched.
    text = re.sub(r'<[A-Za-z/!?][^>]*$', ' ', text)
    return ' '.join(text.split())


def _build_name_pattern(name: str) -> re.Pattern:
    """Build the leading-prefix regex for a single candidate name.

    Anchored at start of title. Allows:
      - optional possessive ("Emmie's --")
      - up to 4 extra capital-leading name tokens between the candidate
        and the separator ("Emmie Senio --", "Mary Jane Watson Jr. --")
      - any of -, –, —, : as the separator, with optional surrounding
        whitespace

    Word-boundary after the optional possessive prevents "Emmietta"
    from being mis-stripped as if it started with "Emmie".

    The inline (?-i:[A-Z]) is critical: without case-sensitive matching
    on intermediate name tokens, the IGNORECASE flag lets lowercase
    content words match too, which causes "Emmie -- Pre-K Picnic" to
    wrongly strip down to "K Picnic" via hyphen-backtracking inside
    "Pre-K". See tests/test_title_utils.py for the regression case.
    """
    esc = re.escape(name)
    return re.compile(
        r'^' + esc + r"(?:['’]?s)?\b(?:\s+(?-i:[A-Z])\S*){0,4}\s*[-–—:]+\s*",
        re.IGNORECASE,
    )


def strip_known_name_prefix(
    title: str,
    candidates: Iterable[str],
) -> Tuple[str, Optional[str]]:
    """Strip a leading "Name -- " prefix from `title` when Name (or its
    multi-word extended form) matches one of the candidates.

    Args:
        title: the raw title, e.g. "Emmie Senio -- Field Day Dismissal"
        candidates: known names to try (registered kid full names + first
            tokens). Order matters: try the most-likely candidate first.
            Generic labels (Family/Unknown/Both) are handled separately
            by strip_generic_label_prefix — pass them in too if you want
            both passes from one call.

    Returns:
        (stripped_title, matched_candidate) — if no candidate matched,
        returns (title_unchanged, None).
    """
    if not title or not candidates:
        return title, None
    for candidate in candidates:
        name = (candidate or '').strip()
        if not name:
            continue
        pattern = _build_name_pattern(name)
        stripped = pattern.sub('', title, count=1)
        if stripped != title and stripped.strip():
            return stripped.strip(), candidate
    return title, None


def strip_generic_label_prefix(title: str) -> Tuple[str, Optional[str]]:
    """Strip a leading "Family -- " / "Unknown -- " / "Both -- " token.

    Runs independently of any roster — these are parser-emitted generic
    labels we want gone regardless of who the row was attributed to.

    A leading "Family BBQ" / "Family Friday" title passes through
    unchanged because the pattern requires a separator after the
    leading word.

    Returns (stripped_title, matched_label) where matched_label is
    the lowercase generic label, or None when no match.
    """
    if not title:
        return title, None
    pattern = re.compile(
        r'^(family|unknown|both)\s*[-–—:]+\s*',
        re.IGNORECASE,
    )
    m = pattern.match(title)
    if not m:
        return title, None
    stripped = title[m.end():].strip()
    if not stripped:
        return title, None
    return stripped, m.group(1).lower()


def strip_trailing_time_ref(title: str) -> str:
    """Strip a trailing time reference from a title — the date already
    lives in its own field, so a title that ends with "this Friday" /
    "tomorrow" / "on May 5" / etc. is redundant AND collides with the
    subject composer when it goes to append its own date qualifier
    ("Give cards this Friday" + " tomorrow" = "Give cards this Friday
    tomorrow." — Alix's 2026-05-28 digest).

    End-anchored patterns stripped:
      ' on <weekday>'                       'on Tuesday'
      ' on <month> <day>'                   'on May 5', 'on Sept 3rd'
      ' this/next/last <weekday>'           'this Friday', 'next Monday'
      ' this/next/last week'                'next week'
      ' today' / ' tomorrow' / ' tonight'
      ' <weekday>'                          'Practice Tuesday'

    The bare-weekday pattern is guarded — it does NOT strip when the
    preceding word is a relational preposition like 'by/at/until/etc'
    so 'RSVP by Tuesday' keeps its grammar. 'Picture Day' is also safe
    because 'Day' isn't a weekday.

    Idempotent. Returns the input unchanged when nothing matches.
    """
    if not title:
        return title
    s = title.rstrip()
    had_trailing_period = s.endswith('.')
    if had_trailing_period:
        s = s[:-1].rstrip()
    WEEKDAY = r'(?:Mon|Tue|Tues|Wed|Thu|Thur|Thurs|Fri|Sat|Sun)(?:day|sday|nesday|rsday|urday)?'
    MONTH = (r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)'
             r'(?:[a-z]*)')
    RELATIVE = r'(?:today|tomorrow|tonight)'
    DEMONSTRATIVE = r'(?:this|next|last)'

    def _maybe_restore_period(out: str) -> str:
        out = out.rstrip()
        return (out + '.') if had_trailing_period and out and not out.endswith('.') else out

    patterns = (
        r'\s+on\s+' + WEEKDAY + r'\s*$',
        r'\s+on\s+' + MONTH + r'\s+\d{1,2}(?:st|nd|rd|th)?\s*$',
        r'\s+' + DEMONSTRATIVE + r'\s+' + WEEKDAY + r'\s*$',
        r'\s+' + DEMONSTRATIVE + r'\s+week\s*$',
        r'\s+' + RELATIVE + r'\s*$',
    )
    for pat in patterns:
        s2 = re.sub(pat, '', s, count=1, flags=re.IGNORECASE)
        if s2 != s:
            return _maybe_restore_period(s2)

    # Bare trailing weekday with the relational-preposition guard
    m = re.search(r'\s+' + WEEKDAY + r'\s*$', s, flags=re.IGNORECASE)
    if m:
        prefix = s[:m.start()].rstrip()
        last_word = (prefix.rsplit(' ', 1)[-1] if prefix else '').lower()
        if last_word not in ('by', 'at', 'from', 'until', 'after', 'before', 'on'):
            return _maybe_restore_period(prefix)
    return title


def clean_event_title(
    title: str,
    roster_names: Iterable[str],
) -> Tuple[str, Optional[str], Optional[str]]:
    """Convenience wrapper: run the name-prefix strip, generic-label
    strip, AND trailing-time-ref strip in sequence. Returns
    (cleaned_title, matched_name, matched_generic_label).

    `matched_name` is the registered-roster candidate that stripped the
    prefix (or None). `matched_generic_label` is 'family' / 'unknown' /
    'both' if the generic-label pass also stripped something.

    Three passes in order:
      1. Name prefix strip ("Charles -- " → "")
      2. Generic label strip ("Family -- " → "")
      3. Trailing time ref strip ("Give cards this Friday" → "Give cards")

    Pass-through if none fire.
    """
    name_stripped, matched_name = strip_known_name_prefix(title, roster_names)
    label_stripped, matched_generic = strip_generic_label_prefix(name_stripped)
    final = strip_trailing_time_ref(label_stripped)
    return final, matched_name, matched_generic


def truncate_at_word(text: Optional[str], limit: int, ellipsis: str = '…') -> str:
    """Cut customer-visible text to at most `limit` chars at a WORD boundary,
    appending an ellipsis when anything was cut.

    Replaces the bare ``text[:N]`` slices that shipped dangling mid-word
    fragments into digests ("...before tonight's ex", "...NYC Blue & Oran",
    "...the arts and re" — 2026-06-10 QA spot-check). Guarantees:
      - returns the text unchanged when it already fits
      - the result is never longer than `limit`
      - the result never ends mid-word: it backs off to the last space and
        strips dangling separators before appending the ellipsis
      - a single word longer than the limit is hard-cut + ellipsed (no way
        to keep a word boundary, but the ellipsis still signals the cut)
    """
    if text is None:
        return ''
    t = str(text)
    if limit <= 0:
        return ''
    if len(t) <= limit:
        return t
    cut = t[:max(0, limit - len(ellipsis))]
    if ' ' in cut.strip():
        cut = cut[:cut.rfind(' ')]
    cut = cut.rstrip(' \t,;:&·–—-')
    if not cut:
        cut = t[:max(0, limit - len(ellipsis))]
    return cut + ellipsis


# ---- Fact-preserving truncation (FIX 3, 2026-07-05) ------------------------
# The digest description "why" line picks the ACTIONABLE sentence (a $ amount,
# a due date, an RSVP deadline) then truncate_at_word(text, 180). A real digest
# rendered "...before 11:00 a.m. Central on…" — the 180-char cut amputated the
# very date the sentence was selected FOR. This helper extends the cut just far
# enough to keep the last actionable fact, capped, and otherwise behaves exactly
# like truncate_at_word so it can never render a WORSE result than today.
_ACTIONABLE_FACT_RE = re.compile(
    r'\$\s?\d[\d,]*(?:\.\d{2})?'                          # $ amounts
    r'|\b\d{1,2}:\d{2}(?:\s?[ap]\.?m\.?)?'                # 11:00, 11:00 a.m.
    r'|\b\d{1,2}\s?[ap]\.?m\.?\b'                         # 11 a.m., 5pm
    r'|\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b'
    r'|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?'
    r'\s+\d{1,2}(?:st|nd|rd|th)?'                         # July 11, Jul. 11th
    r'|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b',                 # 7/11, 07/11/26
    re.I)


def truncate_preserving_fact(text: Optional[str], limit: int,
                             hard_cap: int = 260,
                             ellipsis: str = '…') -> str:
    """Like ``truncate_at_word(text, limit)`` but never amputates the LAST
    actionable fact (a date/time/$ amount) the sentence carries.

    Behavior:
      - text fits within ``limit`` → returned unchanged (same as truncate_at_word)
      - no actionable fact present → identical to truncate_at_word(text, limit)
      - the plain cut already keeps the last fact → identical to truncate_at_word
      - the plain cut drops the last fact AND the fact ends within ``hard_cap``
        → the cut is extended to a word boundary just past that fact
      - the last fact ends beyond ``hard_cap`` → falls back to truncate_at_word
        (current behavior — never worse)

    Pure string in / string out. Never raises on malformed input.
    """
    base = truncate_at_word(text, limit, ellipsis)
    if text is None:
        return base
    t = str(text)
    if limit <= 0 or len(t) <= limit:
        return base
    try:
        matches = list(_ACTIONABLE_FACT_RE.finditer(t))
    except Exception:
        return base
    if not matches:
        return base
    m = matches[-1]
    end = m.end()
    # The last actionable fact lies beyond the hard cap: never worse, fall back.
    if end > hard_cap:
        return base
    # Did the plain cut already keep the fact? Compare against base's content.
    base_content = base[:-len(ellipsis)] if ellipsis and base.endswith(ellipsis) else base
    if end <= len(base_content):
        return base
    cut = t[:end].rstrip(' \t,;:')
    if not cut:
        return base
    # Fact sat at the very end of the text: nothing was dropped after it.
    if end >= len(t.rstrip()):
        return cut
    return cut + ellipsis


def ends_with_actionable_fact(text) -> bool:
    """True when `text`, ignoring trailing whitespace / closing quotes / periods,
    ENDS with a date / time / $ amount.

    Guards the pre-send auto-fix's "looks truncated -> drop the last word" repair
    from AMPUTATING a trailing fact. A complete title like
    "...before 11:00 a.m. Central on 7/14/2026" is NOT truncated even though its
    last ALPHABETIC word is the preposition "on" — the real last token is the
    date. Pure; never raises.
    """
    try:
        t = ('' if text is None else str(text)).rstrip()
        # Peel trailing sentence punctuation / closing quotes so "...on 7/14."
        # still counts as ending on the date.
        t = t.rstrip('.!?)"\'…').rstrip()
        if not t:
            return False
        last = None
        for last in _ACTIONABLE_FACT_RE.finditer(t):
            pass
        return bool(last) and last.end() >= len(t)
    except Exception:
        return False


# ---- Preheader completeness (FIX 2a, 2026-07-08) ---------------------------
# The inbox-preview preheader was cut with truncate_at_word(text, 120), which
# appends an ellipsis. A real digest shipped a preheader that "trails off with
# '…' mid-sentence", and a founder opener clipped mid-list ("Complete Jack's
# Over the Counter, Contact ..."). A preheader must never end on an ellipsis or
# a dangling connector — the reader sees only this snippet, so a complete-but-
# shorter clause reads far better than a longer clipped one.

# Words that must never be the last word of a preheader (dangling connectors /
# prepositions / articles that promise more text the reader can't see).
_DANGLING_TAIL_WORDS = frozenset({
    'and', 'or', 'but', 'so', 'for', 'nor', 'yet', 'to', 'of', 'in', 'on',
    'at', 'by', 'with', 'from', 'the', 'a', 'an', 'as', 'if', 'that', 'this',
    'your', 'our', 'their', 'his', 'her', 'its', 'my', 'contact', 'complete',
    'plus', 'also', 'via', 'per', 'about', 'into', 'onto', 'over', 'before',
    'after', 'up', 'out', 'off', 'is', 'are', 'was', 'were', 'be', 'will',
    'has', 'have', 'regarding', 're', 'concerning', 'including', 'without',
    'within', 'toward', 'towards', 'because', 'while', 'when', 'where',
})

# Clause boundaries we can fall back to (a comma / semicolon / dash / colon),
# so a mid-list cut retreats to the last WHOLE item.
_CLAUSE_SEP_RE = re.compile(r'[;,:]|\s[-–—]\s')


def _drop_unclosed_parenthetical(text: str) -> str:
    """If `text` opens a parenthetical '(' that is never closed within it, drop
    from that '(' onward — the aside was truncated. A parenthetical is always
    supplementary, so removing an unclosed one reads clean:
    'Dress camper in pajamas (and optionally' -> 'Dress camper in pajamas'.
    Balanced parens are left untouched. Also drops a dangling trailing '('."""
    t = text or ''
    depth = 0
    last_open = -1
    for i, ch in enumerate(t):
        if ch == '(':
            if depth == 0:
                last_open = i
            depth += 1
        elif ch == ')':
            if depth > 0:
                depth -= 1
    if depth > 0 and last_open >= 0:
        t = t[:last_open]
    return t.rstrip(' \t,;:&·–—-(')


# " & " / " and " joiners for the truncated-twin retreat below.
_TWIN_JOINER_RE = re.compile(r'\s(?:&|and)\s', re.IGNORECASE)


def _trunc_twin_fix_enabled() -> bool:
    """TRUNC_TWIN_FIX (unset = ON). A truncation that ends "A & A" reads
    as a glitchy duplicate: Betty's live subject 2026-08-24 was
    "Today: Wildlands: Zip 'n' Trek & Zip 'n' Trek + 25 more" — the real
    title ended "... & Zip 'n' Trek Junior" and the budget cut exactly
    the word that made the second half different. Set 0 to restore the
    previous truncation. SUNSET: retire (make unconditional) once ON two
    clean weeks with no subject regressions; it is a completeness rule,
    same family as the dangling-connector retreat."""
    raw = (os.environ.get('TRUNC_TWIN_FIX') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def _drop_truncated_twin(cut: str) -> str:
    """If the text after the LAST " & "/" and " joiner also appears
    before the joiner, the distinguishing tail was amputated by the cut
    — retreat to the left half ("Wildlands: Zip 'n' Trek & Zip 'n' Trek"
    -> "Wildlands: Zip 'n' Trek"). A genuinely different right half
    ("Picnic & Potluck") is kept. Only ever called on a TRUNCATED cut,
    so a full title that really repeats is never touched."""
    if not _trunc_twin_fix_enabled():
        return cut
    joiners = list(_TWIN_JOINER_RE.finditer(cut))
    if not joiners:
        return cut
    m = joiners[-1]
    left, right = cut[:m.start()], cut[m.end():].strip()
    if right and right.lower() in left.lower():
        return left.rstrip(' \t,;:&·–—-')
    return cut


def preheader_clean(text, limit: int = 120) -> str:
    """Fit `text` into `limit` chars WITHOUT an ellipsis and WITHOUT a dangling
    connector/preposition tail.

    Strategy:
      1. Fits already -> returned stripped of any trailing separator.
      2. Otherwise cut at a word boundary within the limit (no ellipsis), then
         retreat over any trailing dangling word (a/the/to/and/contact/...).
      3. If a clause separator (comma/semicolon/dash/colon) sits inside the cut,
         prefer the text up to the LAST such separator — a whole clause beats a
         clipped one ("Complete Jack's form, Contact Ramapo" over
         "Complete Jack's form, Contact Ram").
    The result never ends mid-word, never ends on a connector, never carries an
    ellipsis. Pure; never raises. Returns '' only for empty input."""
    try:
        t = ('' if text is None else str(text)).strip()
        if not t or limit <= 0:
            return ''
        if len(t) <= limit:
            return t.rstrip(' \t,;:&·–—-')
        # Word-boundary cut, no ellipsis.
        cut = t[:limit]
        if ' ' in cut.strip():
            cut = cut[:cut.rfind(' ')]
        cut = cut.rstrip(' \t,;:&·–—-')
        # Unclosed parenthetical: an '(' with no matching ')' in the cut means
        # the aside was amputated ("Dress camper in pajamas (and optionally" ->
        # drop the whole "(and optionally"). The parenthetical is supplementary,
        # so dropping it always reads clean. Done BEFORE the dangling-tail
        # retreat so a word newly exposed at the end is also checked.
        cut = _drop_unclosed_parenthetical(cut)
        # Retreat over dangling tail words.
        words = cut.split()
        while words and words[-1].strip(".,;:&'\"").lower() in \
                _DANGLING_TAIL_WORDS:
            words.pop()
        cut = ' '.join(words).rstrip(' \t,;:&·–—-')
        # If a clause boundary sits inside the cut, prefer the last WHOLE clause
        # so we never surface a half-named item after a comma.
        seps = list(_CLAUSE_SEP_RE.finditer(cut))
        if seps:
            head = cut[:seps[-1].start()].rstrip(' \t,;:&·–—-')
            # Only retreat to the clause boundary when what follows it looks
            # incomplete (ends on a dangling word or is very short).
            tail = cut[seps[-1].end():].strip()
            tail_last = (tail.split()[-1].strip(".,;:&'\"").lower()
                         if tail else '')
            if head and (not tail or len(tail.split()) < 2
                         or tail_last in _DANGLING_TAIL_WORDS):
                cut = head
        # A cut ending "A & A" means the second half's distinguisher was
        # amputated — retreat to the left half (TRUNC_TWIN_FIX).
        cut = _drop_truncated_twin(cut)
        return cut.strip()
    except Exception:
        # Never worse than the old behavior on error.
        try:
            return truncate_at_word(text, limit)
        except Exception:
            return ''


def truncate_clean(text, limit: int, ellipsis: str = '…') -> str:
    """truncate_at_word, but never ending on a dangling connector.

    Founder spot-check 2026-07-25 (joshgold): a digest description read
    "...Tuesday 7/28 was unavailable due to campers being at a…". The cut
    landed on a word boundary, so truncate_at_word was satisfied, but "at a…"
    promises a noun the reader will never see. The preheader has retreated
    over these tails since June (preheader_clean); descriptions never did.

    Same retreat, with the ellipsis kept — a description IS truncated and the
    reader should know there is more in the source email. Pure; never raises;
    falls back to truncate_at_word on any surprise."""
    try:
        t = ('' if text is None else str(text)).strip()
        if not t or limit <= 0:
            return ''
        if len(t) <= limit:
            return t
        body = preheader_clean(t, limit)
        if not body:
            return truncate_at_word(text, limit, ellipsis)
        return body + ellipsis
    except Exception:
        try:
            return truncate_at_word(text, limit, ellipsis)
        except Exception:
            return ''


# ---- Calendar-invite boilerplate (defect 6, 2026-06-11 founder screenshot) --
# Google-Calendar/.ics invite emails carry machine chrome that is NOT content:
# "Add event on Fri. Jun. 12 at 2:00pm EDT to your calendar",
# "Going? Yes/No/Maybe", "view on Google Calendar". The parser sometimes
# stores these verbatim in descriptions; they then render as detail lines.
# Stripped at the same sanitize chokepoints as entities/dashes (digest why-
# subtitle / sub-lines / folded lines, radar_brief._clean_item_text) so no
# renderer ships them. Pure text-in/text-out; conservative patterns only.
_CAL_BOILERPLATE_RES = (
    # "Add event on Fri. Jun. 12 at 2:00pm EDT to your calendar" — the date
    # portion carries dots ("Fri. Jun. 12"), so the span may cross periods
    # but never ?/!/newline, and is bounded at 80 chars. The lead also
    # tolerates a short qualifier between "add" and "event" ("Add the
    # June 12 event to your calendar" — observed as a whole stored TITLE,
    # 2026-06-12); the mandatory trailing "to your calendar" keeps real
    # sentences ("Add Lucie to the carpool list ...") untouched.
    re.compile(r'add\s+(?:[^!?\n]{0,40}?\s+)?event'
               r'(?:\s+on\b[^!?\n]{0,80}?)?\s+to\s+'
               r'your\s+calendar[.!]?', re.I),
    # "Going? Yes/No/Maybe" (any subset/order, any of / , - separators)
    re.compile(r'going\s*\?\s*(?:(?:yes|no|maybe)\s*(?:[/,·–—-]\s*)?){1,3}'
               r'[?.!]?', re.I),
    # "view on Google Calendar" / "view it on Google Calendar"
    re.compile(r'view\s+(?:it\s+|this\s+event\s+)?on\s+google\s+calendar'
               r'[.!]?', re.I),
    # bare "more details »" link text that rides along with invite chrome
    re.compile(r'\bmore\s+details\s*(?:»|>>)', re.I),
)


# ---- Bare person-name detector (defects 3+4, 2026-06-12 spot-check) --------
# karina.rousou's digest shipped (a) an orphan row whose ENTIRE title was
# "Carolyn Capizzi" (a staff name with Edit/Dismiss affordances and no task)
# and (b) a camp-prep fold titled "Camp prep list (Carolyn Capizzi)" because
# the org-label extractor took the sender DISPLAY name, which was a person.
# This detector answers "is this text NOTHING BUT a person's name?" — used by
# the digest render-sanity filter (hide the orphan row recoverably) and the
# camp-prep fold's org-label guard (never parenthesize a bare person name).
#
# Conservative by construction: 2-3 capitalized name-shaped words, < 30 chars,
# and NO word from the task/event vocabulary below. "Field Day" and "Picture
# Day" carry event nouns, so they can never read as a person.

# Words that prove the text is a task/event, not a bare person name. Lowercase.
_NON_NAME_TOKENS = frozenset({
    # event nouns
    'day', 'days', 'night', 'week', 'morning', 'afternoon', 'evening',
    'party', 'picnic', 'field', 'picture', 'photo', 'photos', 'spirit',
    'pajama', 'crazy', 'hat', 'fair', 'show', 'showcase', 'camp', 'camps',
    'trip', 'concert', 'recital', 'play', 'performance', 'assembly',
    'celebration', 'ceremony', 'graduation', 'fundraiser', 'drive', 'sale',
    'social', 'dance', 'gala', 'breakfast', 'lunch', 'dinner', 'snack',
    'meeting', 'conference', 'conferences', 'orientation', 'registration',
    'game', 'games', 'practice', 'rehearsal', 'meet', 'match', 'tournament',
    'playdate', 'birthday', 'holiday', 'vacation', 'break', 'visit',
    'session', 'class', 'classes', 'club', 'team', 'lesson', 'lessons',
    'school', 'preschool', 'kindergarten', 'grade', 'pta', 'bus',
    'yearbook', 'library', 'book', 'books', 'event', 'carnival', 'parade',
    'festival', 'bake', 'swim', 'soccer', 'baseball', 'basketball',
    'tennis', 'dismissal', 'pickup', 'dropoff', 'curriculum', 'science',
    'art', 'music', 'gym', 'recess', 'closed', 'closure', 'reminder',
    'update', 'news', 'newsletter', 'deadline', 'due', 'final', 'last',
    'first', 'early', 'late', 'spring', 'summer', 'fall', 'winter',
    # task verbs
    'bring', 'send', 'sign', 'pay', 'wear', 'pack', 'return', 'submit',
    'register', 'signup', 'buy', 'order', 'complete', 'apply', 'dress',
    'donate', 'volunteer', 'read', 'rsvp', 'confirm', 'fill', 'pick',
    'drop', 'label', 'review', 'schedule', 'reply', 'respond',
})

# One name-shaped word: capitalized, then lowercase letters (apostrophes /
# hyphens allowed: O'Brien, Smith-Jones via the hyphen split below).
_NAME_WORD_RE = re.compile(r"^[A-Z][a-z'’]+(?:-[A-Z][a-z'’]+)?\.?$")


def is_person_name_only(text: Optional[str]) -> bool:
    """True when `text` is nothing but a bare person-name shape: 2-3
    capitalized name-shaped words, under 30 chars, none of them task/event
    vocabulary. Single words are deliberately NOT matched (any capitalized
    noun would over-fire); real orphan rows ship first+last names."""
    t = (text or '').strip().rstrip('.').strip()
    if not t or len(t) >= 30:
        return False
    words = t.split()
    if not 2 <= len(words) <= 3:
        return False
    for w in words:
        if not _NAME_WORD_RE.match(w):
            return False
        if w.rstrip('.').lower() in _NON_NAME_TOKENS:
            return False
    return True


def strip_calendar_boilerplate(text: Optional[str]) -> str:
    """Remove calendar-invite chrome from customer-visible text. Returns ''
    when nothing but boilerplate remains. Real sentences around the chrome
    survive untouched (whitespace re-collapsed, orphan separators trimmed)."""
    if not text:
        return '' if text is None else text
    s = str(text)
    low = s.lower()
    if ('calendar' not in low and 'going' not in low
            and 'more details' not in low):
        return s
    for rx in _CAL_BOILERPLATE_RES:
        s = rx.sub(' ', s)
    s = re.sub(r'\s{2,}', ' ', s).strip()
    # Orphan separators the removal left behind ("· ·", leading "- ")
    s = re.sub(r'^[\s·•,;:/–—-]+|[\s·•,;:/–—-]+$', '', s)
    return s
