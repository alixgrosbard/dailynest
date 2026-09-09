"""Render-time description hygiene for digest item bodies.

dedup_repeated_sentences (FIX 4, PURE-ADDITIVE SAFE, no flag) collapses an EXACT
(normalized) repeated sentence in one description to a single occurrence. The
audiology case shipped "Bring necessary documents if new patient or have
updates" twice in one line. Can ONLY remove an exact repeat — never rewords,
never drops a distinct sentence — so it is safe to run fleet-wide with no env
flag.

Operates on plain text (the description is verbatim extracted email copy,
already unescaped) and returns plain text. Never raises: the caller keeps the
original string on any exception.
"""

import os
import re

__all__ = ['dedup_repeated_sentences', 'suppress_sentences_present_in',
           'title_restatement_norm', 'restates_title',
           'contradicts_on_time',
           'split_sentences', 'is_sentence_shaped']


def _sentence_fidelity_enabled() -> bool:
    """Same flag as digest_sender._desc_sentence_fidelity_enabled (read here
    directly so this module keeps importing nothing from digest_sender).
    Gates the abbreviation-awareness added to `dedup_repeated_sentences` —
    see that function. Read at call time; OFF = byte-identical."""
    v = (os.environ.get('DESC_SENTENCE_FIDELITY') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# A sentence splitter that keeps the terminator with the sentence so we can
# re-join without inventing punctuation. Splits on sentence-final .!? followed
# by whitespace, and on hard newlines.
_SENT_SPLIT_RE = re.compile(r'(?<=[.!?])\s+|\n+')


# ---- THE sentence splitter (DESC_SENTENCE_FIDELITY) ------------------------
# One implementation, shared by every render-time caller that needs to know
# where one sentence ends and the next begins. Two boundary conditions, both
# structural:
#
#   1. A terminal stop (. ! ? ...) followed by whitespace and a SENTENCE
#      OPENER: a capital, a digit, a currency symbol, or an opening quote or
#      bracket. The opener class is the guard that already lived in
#      digest_sender._split_camp_logistics ("79th St. & Columbus" — the '&'
#      after 'St.' is not an opener, so no split); currency is in the class
#      because "Check in 30 min before start. $1,269 total." is two sentences
#      and gluing them makes the $ amount look like part of the check-in line.
#   2. ...UNLESS the period belongs to an abbreviation. That lookahead alone
#      cannot save "Ms. Alvarez", because the following word IS capitalised.
#      An abbreviation-period is not a sentence boundary, so chunks whose last
#      word is a title/street abbreviation or a single-letter initial are
#      re-joined with the chunk that follows.
#
# The abbreviation set is deliberately structural, not a content vocabulary:
# personal titles, street-type abbreviations, and (by SHAPE, no list) any
# single capital letter used as an initial ("J. Kaplan").
_SENTENCE_BOUNDARY_RE = re.compile(r'(?<=[.!?…])\s+(?=[A-Z0-9$£€"“\'(])')

_NON_TERMINAL_ABBREV = frozenset("""
mr mrs ms mx dr prof fr rev sr jr
st ave rd blvd
""".split())

_TRAILING_ABBREV_RE = re.compile(r'([A-Za-z]+)\.["\')\]]?\s*$')

# A sentence CLOSES. Anything that does not close is a trailing fragment
# (the tail the splitter could not terminate: "... this Saturday. RSVP").
_SENTENCE_CLOSE_RE = re.compile(r'[.!?…]["\')\]]?\s*$')

# A URL is also a terminator. Writers deliberately omit the period after a
# link so the link stays clean, and link-final sentences are among the most
# actionable in school mail ("Register at https://…", "Sign up at
# example.com/classes/…"). Without this, every such sentence reads as a
# fragment and can never lead — measured on the prod corpus: 6 of the 8 rows
# where the first composition lost a sentence OFF displayed were exactly this
# shape. Structural test, no TLD vocabulary: an explicit scheme/www, or a
# domain-with-path (dot followed later by a slash) in the final token.
_URL_TAIL_RE = re.compile(
    r'(?:https?://\S+|www\.\S+|[^\s/]+\.[^\s/]+/\S*)$')


def _ends_with_abbreviation(chunk) -> bool:
    """True when `chunk`'s final period is an abbreviation period rather than a
    sentence terminator — a personal/street title, or a single-letter initial."""
    m = _TRAILING_ABBREV_RE.search(chunk or '')
    if not m:
        return False
    w = m.group(1)
    if len(w) == 1 and w.isupper():
        return True          # "J. Kaplan" — shape, not vocabulary
    return w.lower() in _NON_TERMINAL_ABBREV


def split_sentences(text):
    """Split `text` into sentences and (at most one) trailing fragment.

    Never drops anything: every non-empty chunk of the input comes back, in
    order, so joining the result loses no content. Whitespace between chunks is
    normalised to a single space. Fail-open: returns the whole input as one
    chunk on any error.
    """
    try:
        parts: list = []
        for raw in _SENTENCE_BOUNDARY_RE.split((text or '').strip()):
            s = (raw or '').strip()
            if not s:
                continue
            if parts and _ends_with_abbreviation(parts[-1]):
                parts[-1] = parts[-1] + ' ' + s
            else:
                parts.append(s)
        return parts
    except Exception:
        t = (text or '').strip()
        return [t] if t else []


def is_sentence_shaped(s) -> bool:
    """True when `s` is a SENTENCE rather than a trailing fragment.

    The test is SHAPE, never length. "Wear cleats." / "Cash only." /
    "No nut products." close with a terminal stop and are real, load-bearing
    school-email content; "RSVP" (the tail the splitter could not terminate)
    does not close and is a fragment. A trailing URL also closes ("Register at
    https://…" — see _URL_TAIL_RE). Callers use this to decide what may LEAD
    a rendered line — a fragment is never chosen as the lead, and is never
    deleted either.
    """
    t = (s or '').strip()
    return bool(_SENTENCE_CLOSE_RE.search(t) or _URL_TAIL_RE.search(t))


def _normalize_sentence(s: str) -> str:
    """Whitespace/case/terminal-punctuation-insensitive key for equality. Used
    ONLY to decide whether two sentences are the same repeated sentence — the
    text actually rendered is always the original, never this normalized form."""
    n = ' '.join((s or '').lower().split())
    return n.rstrip('.!?').strip()


def dedup_repeated_sentences(text):
    """Collapse EXACT repeated sentences within one description to a single
    occurrence, preserving first-seen order and the original casing/punctuation
    of the first occurrence.

    PURE-ADDITIVE SAFE: two sentences are "the same" only when their normalized
    forms (whitespace/case/trailing-.!? folded) are byte-equal. Distinct
    sentences are always kept. Never rewrites a kept sentence. Fail-open.

    DESC_SENTENCE_FIDELITY (default OFF): this function's own splitter breaks
    after EVERY period, so "Ms. Alvarez will cover math... Ms. Chen will cover
    science" splits into chunks including two bare "Ms." chunks — the second
    keys as a DUPLICATE of the first and is deleted, rendering "...Chen will
    cover science" with the second honorific gone. (This runs unflagged,
    fleet-wide, AFTER the flagged composition pass, so without this gate the
    honorific fix upstream only protected the FIRST honorific per
    description.) When the flag is ON, a chunk whose final period is an
    abbreviation period is never given a dedup key — it can neither be
    removed as a repeat nor swallow a later chunk. OFF = byte-identical.
    """
    try:
        if not text or not isinstance(text, str):
            return text
        fidelity = _sentence_fidelity_enabled()
        parts = [p for p in _SENT_SPLIT_RE.split(text) if p is not None]
        # Rebuild only when there is an actual repeat, so the no-repeat case is
        # byte-identical to the input (no re-spacing, no punctuation shuffle).
        seen = set()
        kept = []
        removed = False
        for p in parts:
            stripped = p.strip()
            if not stripped:
                continue
            if fidelity and _ends_with_abbreviation(stripped):
                # An abbreviation chunk ("Ms.", "...79th St.") is not a
                # sentence; it is half of one. It gets no dedup key.
                kept.append(stripped)
                continue
            key = _normalize_sentence(stripped)
            if not key:
                kept.append(stripped)
                continue
            if key in seen:
                removed = True
                continue
            seen.add(key)
            kept.append(stripped)
        if not removed:
            return text
        return ' '.join(kept)
    except Exception:
        return text


def _token_set(key: str) -> frozenset:
    return frozenset(key.split())


def _high_similarity(a_key: str, b_key: str, threshold: float = 0.85) -> bool:
    """Is `a_key` the SAME sentence as `b_key` up to a trivial trailing variant?
    Used ONLY for cross-field repeat detection ('...or have updates.' vs '...or
    have updated info.'), never to merge two genuinely different sentences.

    Two guards, BOTH required, keep it conservative:
      1. Overlap coefficient (intersection / smaller token set) >= threshold —
         nearly every token of the shorter sentence is in the longer one.
      2. A shared LEADING run of >=3 word tokens — the sentences start the same,
         which is the signature of a truncation/reword variant, not two
         unrelated sentences that happen to share vocabulary.
    Short sentences (<=3 tokens either side) require exact set equality so a
    generic fragment can't clear the bar."""
    ta, tb = _token_set(a_key), _token_set(b_key)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    if len(ta) <= 3 or len(tb) <= 3:
        return False
    inter = len(ta & tb)
    smaller = min(len(ta), len(tb))
    if smaller == 0 or (inter / smaller) < threshold:
        return False
    # Shared leading run — compares ORDER, so token sets that overlap by
    # coincidence (same words, different sentence) don't clear this.
    wa, wb = a_key.split(), b_key.split()
    lead = 0
    for x, y in zip(wa, wb):
        if x == y:
            lead += 1
        else:
            break
    return lead >= 3


# ---- M2: a detail line that only restates the row's OWN title ---------------
# The single comparator for "does this line say anything the title didn't?".
# `title_restatement_norm` is lifted VERBATIM from the guard commit 0b9de31
# added inline inside digest_sender._v2_why_subtitle, so that guard keeps its
# exact behaviour when it calls in here (case / punctuation / whitespace
# insensitive). `restates_title` adds the two shapes 0b9de31 could not see:
# a line that is a SUBSET of the title, and a near-duplicate of it.
#
# Function words only. A new token that is >=3 chars and not in this set, or
# that contains a digit, counts as NEW INFORMATION and keeps the line. That
# asymmetry is deliberate: the cost of keeping a redundant line is one muted
# row of noise, the cost of dropping an informative one is a parent missing
# a bus time.
_TITLE_ECHO_STOPWORDS = frozenset("""
a an the and or nor but at on in into for of to with without from by via
is are was were be been being am
this that these those it its
your our my their his her ours yours
will would shall should can could may might must do does did done
there here as if then than so such about after before during
""".split())


def title_restatement_norm(s: str) -> str:
    """Case / punctuation / whitespace-insensitive key for "is this the title
    again?". Byte-identical to the inline normalizer commit 0b9de31 put in
    digest_sender._v2_why_subtitle — that guard now calls this so there is
    exactly ONE comparator for this class."""
    return re.sub(r'\s+', ' ', re.sub(
        r'[^a-z0-9 ]', '', (s or '').lower())).strip()


def _is_informative_token(w: str) -> bool:
    """A token that carries a fact: any digit (times, dates, amounts, bus
    numbers) or a >=3-char word that isn't a function word."""
    if any(c.isdigit() for c in w):
        return True
    return len(w) >= 3 and w not in _TITLE_ECHO_STOPWORDS


def _echo_token_key(w: str) -> str:
    """Fold a trailing plural/possessive 's' so "Stevie's" (normalized to
    `stevies`) and a bare `stevie` are the same token. Applied to BOTH sides,
    so equality still holds; the only effect of a collision is that the
    comparator is marginally more willing to call a line an echo, and an echo
    still has to add no informative token to be dropped."""
    return w[:-1] if len(w) > 3 and w.endswith('s') else w


def restates_title(line, title) -> bool:
    """True when `line` tells the reader nothing `title` didn't already say.

    Three shapes, cheapest first:
      1. normalized-equal (the 0b9de31 rule);
      2. the normalized line is a substring of the normalized title;
      3. every token the line adds over the title is a function word — no new
         fact, just a reworded echo ("Birthday party at Mohawk" under
         "Stevie's 4th Birthday Party at Mohawk Day Camp"). This is the
         near-duplicate test: it ignores word order, punctuation, casing and
         function words, so it catches rewordings the exact rule cannot.

    ONE-DIRECTIONAL on purpose. A line that CONTAINS the title plus something
    else ("Playdate at the Kaplans, 3-5 pm" under "Playdate") carries new
    information and always renders. That is also why this does NOT reuse
    `_high_similarity`: that comparator is symmetric and scores a superstring
    as a near-duplicate, which would delete the extra fact.

    Fail-open: returns False (keep the line) on anything unexpected.
    """
    try:
        ln = title_restatement_norm(line)
        tn = title_restatement_norm(title)
        if not ln or not tn:
            return False
        if ln == tn:
            return True
        if ln in tn:
            return True
        t_toks = {_echo_token_key(w) for w in tn.split()}
        new_toks = [w for w in (_echo_token_key(x) for x in ln.split())
                    if w not in t_toks]
        return not any(_is_informative_token(w) for w in new_toks)
    except Exception:
        return False


_CLOCK_RE = re.compile(
    r'\b\d{1,2}:\d{2}\s*(?:[ap]\.?m\.?)?|\b\d{1,2}\s*[ap]\.?m\.?', re.I)
_DASHES_RE = re.compile(r'[‐-―−]')


def _clock_skeleton(line: str) -> str:
    """The sentence with every clock time replaced by a placeholder.

    ONLY clock times — never bare integers. "Session 1" and "Session 2" are
    two real sessions and must keep their own lines; "Practice 4:00-6:00 PM"
    and "Practice 4:00-5:30 PM" are one practice described twice.
    """
    s = _DASHES_RE.sub('-', (line or ''))
    s = _CLOCK_RE.sub(' <t> ', s)
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9<>\- ]', '', s.lower())).strip()


def contradicts_on_time(line, other) -> bool:
    """True when two sub-lines of ONE row say the same thing with DIFFERENT
    clock times — the row that shipped "Practice 4:00-6:00 PM in Boyd." and
    "Practice 4:00-5:30 PM in Boyd." stacked under one heading, leaving a
    parent unable to tell when to collect their kid.

    These arise from a fold: `event_consolidation` merges twins of one event
    and exposes the loser's text as a folded line, so an email and its later
    correction both render. Two contradicting times are strictly worse than
    one possibly-stale time, which is still one tap from "See email" — so the
    caller keeps the FIRST (survivor / why-subtitle) line and drops the twin.

    Deliberately narrow, because dropping a line is deleting information:
      * both sides must actually contain a clock time;
      * the non-time remainder must match exactly once times are folded out;
      * that remainder must carry real words, so two bare times never collapse;
      * identical strings are NOT a contradiction (the caller's exact-dupe
        pass owns those, and this must not change what it does).

    Fail-open: returns False (keep both lines) on anything unexpected.
    """
    try:
        a, b = (line or '').strip(), (other or '').strip()
        if not a or not b or a.lower() == b.lower():
            return False
        if not (_CLOCK_RE.search(a) and _CLOCK_RE.search(b)):
            return False
        ska, skb = _clock_skeleton(a), _clock_skeleton(b)
        if not ska or ska != skb:
            return False
        # Real words either side of the times, not just "<t> - <t>".
        words = [w for w in ska.split() if w not in ('<t>', '-')
                 and any(c.isalpha() for c in w)]
        return len(words) >= 2
    except Exception:
        return False


def suppress_sentences_present_in(text, others, threshold: float = 0.85):
    """Drop from `text` every sentence that is normalized-equal OR high-similar
    (>= threshold token overlap) to a sentence already present in any string in
    `others`. Purpose: kill a CROSS-FIELD repeat — a sentence rendered once in a
    row's why-subtitle must not render again inside that same row's folded
    description line (the audiology 'Bring necessary documents...' shipped in
    both, differing only by 'updates' vs 'updated info').

    Conservative: only removes a sentence that already appears elsewhere on the
    SAME row, so nothing net-new is lost. Preserves first-seen order and the
    original casing/punctuation of the sentences it keeps. Fail-open: returns the
    original text on any error or if it would remove everything.

    DESC_SENTENCE_FIDELITY (default OFF): same abbreviation guard as
    `dedup_repeated_sentences`, same reason — when both fields carry an
    honorific, the bare "Ms." chunk in `text` keys equal to the bare "Ms."
    chunk from `others` and is deleted, beheading the second name. ON, an
    abbreviation chunk gets no key on either side. OFF = byte-identical.
    """
    try:
        if not text or not isinstance(text, str):
            return text
        fidelity = _sentence_fidelity_enabled()
        other_keys = []
        for o in (others or []):
            if not isinstance(o, str):
                continue
            for part in _SENT_SPLIT_RE.split(o):
                stripped_o = (part or '').strip()
                if fidelity and _ends_with_abbreviation(stripped_o):
                    continue
                k = _normalize_sentence(stripped_o)
                if k:
                    other_keys.append(k)
        if not other_keys:
            return text
        parts = [p for p in _SENT_SPLIT_RE.split(text) if p is not None]
        kept = []
        removed = False
        for p in parts:
            stripped = p.strip()
            if not stripped:
                continue
            if fidelity and _ends_with_abbreviation(stripped):
                kept.append(stripped)
                continue
            key = _normalize_sentence(stripped)
            if key and any(_high_similarity(key, ok) for ok in other_keys):
                removed = True
                continue
            kept.append(stripped)
        if not removed:
            return text
        if not kept:
            # Would empty the field — keep the original rather than blank a row.
            return text
        return ' '.join(kept)
    except Exception:
        return text


# --------------------------------------------------------------------------
# A detail line never restates the row's own date and time.
#
# Founder, 2026-09-09, reading Emily Arsenault's first letter: "You repeat
# date and time in some of the other events. You don't need to be the
# date/time in the context if you already have it in the event header."
# The one-brain row prints the date above the title and the clock time
# beside it; the writer's one context bullet then often opens with the
# same "Wednesday, September 10 at 6:00 PM". Presentation, not editorial:
# nothing is removed unless every word of it is already in the header.
#
# Kill switch ONE_BRAIN_WHEN_ECHO_STRIP, unset = ON. Set 0 for the old bytes.
# --------------------------------------------------------------------------
WHEN_ECHO_FLAG = 'ONE_BRAIN_WHEN_ECHO_STRIP'

_WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday',
             'saturday', 'sunday']
_WEEKDAY_ABBR = {'monday': ['mon'], 'tuesday': ['tue', 'tues'],
                 'wednesday': ['wed', 'weds'], 'thursday': ['thu', 'thur', 'thurs'],
                 'friday': ['fri'], 'saturday': ['sat'], 'sunday': ['sun']}
_MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july',
           'august', 'september', 'october', 'november', 'december']
_MONTH_ABBR = {'january': ['jan'], 'february': ['feb'], 'march': ['mar'],
               'april': ['apr'], 'may': [], 'june': ['jun'], 'july': ['jul'],
               'august': ['aug'], 'september': ['sep', 'sept'],
               'october': ['oct'], 'november': ['nov'], 'december': ['dec']}
# Words that carry no fact of their own inside a when-phrase.
_WHEN_FILLER = frozenset({
    'on', 'at', 'from', 'to', 'until', 'till', 'the', 'of', 'a', 'an', 'is',
    'be', 'will', 'held', 'takes', 'take', 'place', 'this', 'next', 'starts',
    'begins', 'begin', 'start', 'time', 'date', 'pm', 'am', 'p', 'm',
    'oclock', 'and', 'in', 'it', 'its', 'that', 'day', 'happens', 'scheduled',
    'for', 'set', 'runs', 'occurs', 'when', 'evening', 'morning',
    'afternoon', 'night', 'tonight', 'today', 'tomorrow',
})
_WHEN_PREFIX_SPLIT_RE = re.compile(r'^(.{3,80}?)(?:\s*[:\u2013\u2014-]\s+|:\s*)(.+)$')


def when_echo_enabled() -> bool:
    return (os.environ.get(WHEN_ECHO_FLAG, '') or '').strip().lower() \
        not in ('0', 'false', 'no', 'off')


def _row_date_words(date_iso):
    """Every spelling of the row's own date: weekday, month, day, year."""
    from datetime import datetime as _dt
    words = set()
    try:
        d = _dt.strptime(str(date_iso or '')[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return words
    wd = _WEEKDAYS[d.weekday()]
    words.add(wd)
    words.update(_WEEKDAY_ABBR[wd])
    mo = _MONTHS[d.month - 1]
    words.add(mo)
    words.update(_MONTH_ABBR[mo])
    day = str(d.day)
    words.update({day, f'{d.day:02d}', day + 'st', day + 'nd', day + 'rd',
                  day + 'th'})
    words.add(str(d.year))
    words.add(f'{d.month}/{d.day}')
    words.add(f'{d.month}/{d.day}/{d.year}')
    words.add(f'{d.month}/{d.day}/{str(d.year)[2:]}')
    words.add(f'{d.month:02d}/{d.day:02d}')
    return words


def _clock_keys(text):
    """Clock times in `text` as comparable keys: '6:00 PM' -> '6', '6:30pm'
    -> '6:30', '18:00' -> '18'. am/pm is dropped on purpose so a bullet's
    '6 pm' matches a header's '6:00 PM'."""
    out = []
    for m in _CLOCK_RE.finditer(text or ''):
        raw = m.group(0).lower()
        digits = re.sub(r'[^0-9:]', '', raw)
        if ':' in digits:
            h, mnt = digits.split(':', 1)
            key = h.lstrip('0') or '0'
            if mnt and mnt.strip('0'):
                key += ':' + mnt[:2]
        else:
            key = digits.lstrip('0') or '0'
        out.append(key)
    return out


def _is_when_echo(sentence, date_words, time_keys) -> bool:
    """True when every word of `sentence` is the row's own date, the row's
    own time, or filler. A different date or a different clock time is
    information and keeps the sentence."""
    s = _DASHES_RE.sub('-', sentence or '')
    for key in _clock_keys(s):
        if key not in time_keys:
            return False
    s = _CLOCK_RE.sub(' ', s)
    tokens = re.findall(r"[a-z0-9/']+", s.lower())
    for tok in tokens:
        t = tok.strip("'")
        if not t:
            continue
        if t in date_words or t in _WHEN_FILLER:
            continue
        if t.isdigit() and t in date_words:
            continue
        return False
    return bool(tokens)


def strip_when_echo(description, date_iso, time_value):
    """Drop the part of a detail line that only repeats the row's own date
    and/or time. Sentence by sentence; a leading when-prefix ("Wed, Sep 10
    at 6 PM: bring cleats") is trimmed and the rest kept. Anything that
    names a different day, a different clock time, or any other fact is
    left exactly as written. Fail-open: the original text on any error."""
    text = (description or '').strip()
    if not text or not when_echo_enabled():
        return text
    try:
        date_words = _row_date_words(date_iso)
        time_keys = set(_clock_keys(str(time_value or '')))
        if not date_words and not time_keys:
            return text
        kept = []
        for sentence in split_sentences(text):
            if _is_when_echo(sentence, date_words, time_keys):
                continue
            m = _WHEN_PREFIX_SPLIT_RE.match(sentence)
            if m and _is_when_echo(m.group(1), date_words, time_keys):
                rest = m.group(2).strip()
                if rest:
                    sentence = rest[0].upper() + rest[1:]
            kept.append(sentence)
        return ' '.join(kept).strip()
    except Exception:
        return text
