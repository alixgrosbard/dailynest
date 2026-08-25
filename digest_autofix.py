"""Deterministic pre-send digest auto-fix — the safe, can't-make-it-worse class.

Part of the pre-send quality system (build directive 2026-06-18, §2). PURE,
deterministic repairs to a rendered digest's HTML. NEVER semantic, never an AI
rewrite. The four safe classes:

  1. em-dash         -> house separator (', '), digit ranges -> hyphen
  2. visible entity  -> the double-escape ('&amp;amp;' -> '&amp;') decoded once
  3. mid-word truncation -> trim to the last full word + an ellipsis
  4. exact-duplicate row -> drop the byte-identical repeat

Every repair edits only TEXT NODES (the text between tags), skipping <style> /
<script>, so it can never break HTML structure. Every repair is idempotent
(running it twice is a no-op). The duplicate-row repair drops only a
byte-identical contiguous repeat of a row block.

Public API:
    apply_autofixes(html) -> (fixed_html, applied)
        applied = [{'fix': <name>, 'before': <quote>, 'after': <quote>}, ...]

The caller (the gate, pre-send) re-runs the deterministic checks on the FIXED
html; any finding the fix did not clear falls through to routing (§4). The
`applied` list feeds the daily 'digest health' counts (§5) — a rising auto-fix
count is a signal to fix the root cause upstream, never a thing to hide.
"""

from __future__ import annotations

import html as _html
import os
import re

# Per-user ramp flag (default OFF until the founder ramps Stage 1). Parked
# frozenset for the founder cohort; an env allowlist can add emails without a
# deploy. The global kill switch is PRESEND_AUTOFIX_ENABLED.
_AUTOFIX_ALLOWLIST = frozenset()


def enabled(user_email) -> bool:
    """True when pre-send auto-fix is on for this user. Default OFF: returns
    False unless PRESEND_AUTOFIX_ENABLED is set AND the email is in the
    PRESEND_AUTOFIX_ALLOWLIST env (comma-separated) or the parked frozenset.
    The single value '*' enables ALL users (fleet-wide) — the deterministic
    fixers are can't-make-it-worse, so a wildcard is safe once the founder
    chooses to skip the cohort ramp. An empty allowlist still means nobody
    (the safe default). Read at call time, so a Render env flip takes effect
    with no redeploy."""
    if os.environ.get('PRESEND_AUTOFIX_ENABLED', '').strip().lower() not in (
            '1', 'true', 'yes', 'on'):
        return False
    raw_allowlist = os.environ.get('PRESEND_AUTOFIX_ALLOWLIST', '').strip()
    if raw_allowlist == '*':
        return True
    email = (user_email or '').strip().lower()
    if not email:
        return False
    env_list = {e.strip().lower()
                for e in raw_allowlist.split(',')
                if e.strip()}
    return email in env_list or email in _AUTOFIX_ALLOWLIST

# The house separator an em-dash collapses to (mirrors digest_sender._soften_dashes).
HOUSE_SEPARATOR = ', '

# "Never grows MEANINGFULLY" tolerance for the orchestrator's safety check: the
# em-dash separator swap can add up to one char per occurrence, so allow a small
# bounded growth (max of GROWTH_FLOOR chars or 1/GROWTH_DIVISOR of the visible
# length); reject only a runaway expansion (a fix gone wrong).
GROWTH_FLOOR = 8
GROWTH_DIVISOR = 200

# Only edit text OUTSIDE these tags.
_SKIP_TAGS = ('style', 'script')
_SPLIT_RE = re.compile(r'(<[^>]+>)')
_TAGNAME_RE = re.compile(r'</?\s*([a-zA-Z0-9]+)')


def _edit_text_nodes(html, fn):
    """Apply ``fn(text) -> text`` to every visible TEXT node (between tags,
    outside <style>/<script>). Returns (new_html, n_nodes_changed). Tags are
    never touched, so HTML structure is preserved."""
    if not html:
        return html, 0
    parts = _SPLIT_RE.split(html)
    out = []
    changed = 0
    skip_depth = 0
    for p in parts:
        if p.startswith('<'):
            m = _TAGNAME_RE.match(p)
            name = (m.group(1).lower() if m else '')
            if name in _SKIP_TAGS:
                if p.lstrip('<').lstrip().startswith('/'):
                    skip_depth = max(0, skip_depth - 1)
                elif not p.rstrip().endswith('/>'):
                    skip_depth += 1
            out.append(p)
        elif not p or skip_depth:
            out.append(p)
        else:
            new = fn(p)
            if new != p:
                changed += 1
            out.append(new)
    return ''.join(out), changed


# --------------------------------------------------------------- 1. em-dash

# digit em-dash digit ('3—5 PM') is a RANGE -> plain hyphen, never a comma.
_DIGIT_EMDASH_RE = re.compile(r'(?<=\d)\s*—\s*(?=\d)')
_LEAD_DASH_RE = re.compile(r'^[ \t]*(?:—|–|--)[ \t]*')
_TRAIL_DASH_RE = re.compile(r'[ \t]*(?:—|–|--)[ \t]*$')
_MID_EMDASH_RE = re.compile(r'\s*—\s*')
_MID_AIDASH_RE = re.compile(r'\s+--\s+')
# Spaced em-dash / '--' between two date/time-ish sides is a RANGE and the
# comma swap misreads it ('September 12 — November 1' -> 'September 12,
# November 1'). Mirrors digest_sender._DASH_RANGE_TO_RE, restricted to the
# dash forms this fixer touches (en-dash is left alone here).
_DASH_RANGE_TO_RE = re.compile(
    r'((?:\d(?:st|nd|rd|th)?)|(?<![a-z0-9])[ap]\.?m\.?)\s+(?:—|--+)\s+'
    r'(?=\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)'
    r'[a-z]*\.?\s+\d)',
    re.IGNORECASE)


def _dash_range_to_word_enabled():
    """DASH_RANGE_TO_WORD (unset = ON) — same switch as digest_sender."""
    raw = (os.environ.get('DASH_RANGE_TO_WORD') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def _soften_dashes_text(s):
    """Mirror of digest_sender._soften_dashes on a text node: em-dash / AI '--'
    -> ', '; a digit em-dash range -> hyphen; a spaced dash between two
    date/time-ish sides -> ' to '; leading/trailing dashes stripped.
    A bare en-dash range ('3–5 PM') is a range and is LEFT ALONE (the gate only
    flags '—')."""
    s = _LEAD_DASH_RE.sub('', s)
    s = _TRAIL_DASH_RE.sub('', s)
    if _dash_range_to_word_enabled():
        s = _DASH_RANGE_TO_RE.sub(r'\1 to ', s)
    s = _DIGIT_EMDASH_RE.sub('-', s)
    s = _MID_EMDASH_RE.sub(HOUSE_SEPARATOR, s)
    s = _MID_AIDASH_RE.sub(HOUSE_SEPARATOR, s)
    return s


# --------------------------------------------------------------- 2. entities
#
# Two defects reach inboxes, both showing the reader a literal 6-char code
# instead of the glyph:
#
#   (a) DOUBLE-ESCAPE — source text already held an entity ('Jack&rarr;') and the
#       template escaped the '&' again on the way in, producing '&amp;rarr;'. The
#       reader sees the literal text '&rarr;'. Worse, it can stack
#       ('&amp;amp;rarr;'), so one decode is not enough — we must collapse to the
#       actual character.
#   (b) BARE VISIBLE ENTITY — a literal '&rarr;' / '&#x27;' / '&hellip;' sits in a
#       text node. It is valid HTML, but many email clients (and the spot-check
#       Class E reports) render the named-entity family inconsistently, so the
#       reader can see the raw code. Decoding to the glyph is the safe fix.
#
# Both repairs only ever SHRINK the text (a 6-char code -> a 1-char glyph), so the
# module's "never meaningfully grows" guard is automatically satisfied.
#
# EXCLUDED on purpose: the markup-essential entities '&amp;' (a single, legitimate
# ampersand), '&lt;', '&gt;', '&quot;'. Decoding those could turn display text into
# something the client reads as structure (a stray '<' / '>') or collapse a real
# '&' the author intended. They are left exactly as-is.

# The decodable "visible glyph" family: arrows, the quote/apostrophe set, the
# ellipsis — punctuation that should always be a glyph, never a code. NOTE: the
# dash entities ('&ndash;' / '&mdash;') are deliberately NOT here. Decoding them
# to a raw glyph would re-introduce an em-dash AFTER the dash-softener already ran
# (the orchestrator runs softening first), tripping the house no-em-dash rule and
# the gate. They are handled separately below, mapped to the HOUSE form.
_DECODE_NAMED = (
    'rarr', 'larr', 'harr',
    'lsquo', 'rsquo', 'ldquo', 'rdquo', 'sbquo', 'bdquo',
    'hellip',
    'apos', 'nbsp', 'middot', 'bull', 'times',
)

# Dash entities (named OR numeric) mapped to the HOUSE replacement instead of the
# raw glyph: em-dash family -> ', ' (the house separator), en-dash -> hyphen.
# Covers the bare form ('&mdash;'), the double-escape ('&amp;mdash;', where the
# leading '&' is itself escaped to '&amp;'), and any surrounding spaces (so we get
# 'Camp, theme', never 'Camp ,  theme'). A digit en-dash range ('3&ndash;5')
# collapses to a tight hyphen, matching _soften_dashes_text.
_EMDASH_ENTITY_RE = re.compile(
    r'\s*(?:&amp;mdash;|&mdash;|&#8212;|&#x2014;)\s*')
_ENDASH_DIGIT_RE = re.compile(
    r'(?<=\d)\s*(?:&amp;ndash;|&ndash;|&#8211;|&#x2013;)\s*(?=\d)')
_ENDASH_ENTITY_RE = re.compile(
    r'\s*(?:&amp;ndash;|&ndash;|&#8211;|&#x2013;)\s*')
# Named entities only from the allow-list above (so &amp;/&lt;/&gt;/&quot; are
# never matched), OR any NUMERIC reference (&#x27; / &#8217;) — numeric refs are
# always safe-to-glyph and never one of the four structural entities by spelling.
_BARE_ENTITY_RE = re.compile(
    r'&(?:#x[0-9a-fA-F]+|#[0-9]+|(?:' + '|'.join(_DECODE_NAMED) + r'));')

# A leading '&amp;' that escapes ANOTHER entity (the double-escape, possibly
# stacked: '&amp;amp;rarr;'). Stripping it one level at a time and looping lets
# html.unescape finish the job down to the real glyph. A legitimate lone '&amp;'
# (renders '&') is NOT followed by an entity, so it is never matched.
_DOUBLE_ESCAPE_RE = re.compile(
    r'&amp;(?=(?:#x?[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);)')

# The four structural/legit entities we must NEVER decode. We protect them by
# masking before unescape and restoring after, so html.unescape (which would
# happily turn '&amp;'->'&', '&lt;'->'<') leaves them intact.
_PROTECTED = ('&amp;', '&lt;', '&gt;', '&quot;')


def _fix_entities_text(s):
    """Collapse double-escaped entities to their glyph and decode the bare
    visible-glyph family (arrows, smart quotes, dashes, ellipsis, numeric refs),
    while leaving the markup-essential entities ('&amp;', '&lt;', '&gt;',
    '&quot;') untouched. Pure + idempotent: a glyph has nothing left to decode,
    and the protected four are restored verbatim. Only ever shrinks the text."""
    if '&' not in s:
        return s

    # (a) Collapse the double-escape: peel leading '&amp;' layers that wrap
    # another entity until stable ('&amp;amp;rarr;' -> '&amp;rarr;' -> '&rarr;'),
    # so the bare-entity passes below see a single-level entity regardless of how
    # deep the escape was stacked.
    prev = None
    while prev != s:
        prev = s
        s = _DOUBLE_ESCAPE_RE.sub('&', s)

    # Dash entities -> HOUSE form (not the raw glyph), so we never hand a literal
    # em-dash to the gate after the softener has already run. Comes AFTER the
    # collapse (so any stack depth is already reduced to a bare '&mdash;') and
    # BEFORE the generic decode (so it can't re-glyph them). A digit en-dash range
    # collapses to a tight hyphen; any other en-dash -> hyphen; em-dash -> ', '.
    s = _ENDASH_DIGIT_RE.sub('-', s)
    s = _EMDASH_ENTITY_RE.sub(HOUSE_SEPARATOR, s)
    s = _ENDASH_ENTITY_RE.sub('-', s)

    # (b) Decode the bare visible-entity family to the real character. We mask the
    # protected four first so html.unescape can't touch them, decode, then
    # restore. Run repeatedly until stable so any residual layer resolves.
    prev = None
    while prev != s:
        prev = s

        def _decode(m):
            tok = m.group(0)
            dec = _html.unescape(tok)
            # Defensive: only accept a real collapse to a shorter glyph; if
            # unescape returned the token unchanged (unknown ref), leave it.
            return dec if dec != tok else tok

        masked = s
        for i, ent in enumerate(_PROTECTED):
            masked = masked.replace(ent, f'\x00{i}\x00')
        masked = _BARE_ENTITY_RE.sub(_decode, masked)
        for i, ent in enumerate(_PROTECTED):
            masked = masked.replace(f'\x00{i}\x00', ent)
        s = masked

    return s


# --------------------------------------------------------------- 3. truncation

_TRIM_TAIL_RE = re.compile(r'[\s,;:.\-—–]+$')
# Conservative floor: only repair a node long enough to be a real title/sentence.
_TRUNC_MIN_CHARS = 15


def _fact_preserving_truncation_enabled() -> bool:
    """Shared FACT_PRESERVING_TRUNCATION gate (default OFF; read at call time so a
    Render env flip is live on the next send). Mirrors the reader in digest_sender
    — the mid-word-truncation auto-fix must never sever a trailing date/time/amount.
    Truthy = 1/true/yes/on; anything else OFF (byte-identical to today)."""
    v = (os.environ.get('FACT_PRESERVING_TRUNCATION') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _hard_truncation_only_enabled() -> bool:
    """AUTOFIX_TRUNCATION_HARD_ONLY gate (default OFF; read at call time so a
    Render env flip is live on the next send). ON, the truncation auto-fix only
    DELETES a word when the text carries hard evidence of a cut (a trailing dash,
    or an unresolved '-- frag' tail). The dangling-function-word rule stays a
    DETECTION signal everywhere it is used and stops being an ACTION signal here.
    Truthy = 1/true/yes/on; anything else OFF (byte-identical to today)."""
    v = (os.environ.get('AUTOFIX_TRUNCATION_HARD_ONLY') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _trim_truncated_text(s):
    """If a text node looks cut off mid-thought (the SAME detector the gate
    flags with), trim to the last full word + an ellipsis. Leading/trailing
    layout whitespace is preserved; a one-word node is left alone."""
    try:
        from eval.text_quality import looks_truncated
    except Exception:                       # fail-open: don't touch it
        return s
    lead = s[:len(s) - len(s.lstrip())]
    trail = s[len(s.rstrip()):]
    core = s.strip()
    if len(core) < _TRUNC_MIN_CHARS or core.endswith('…'):
        return s
    try:
        if not looks_truncated(core):
            return s
    except Exception:
        return s
    # AUTOFIX_TRUNCATION_HARD_ONLY (default OFF, read at call time). looks_truncated
    # also fires on rule 2, the _DANGLING function-word list, which contains real
    # title words ("class", "bring", "wearing"). That rule is a SUSPICION, and this
    # pass acts on it by deleting the last word — so a complete title is amputated
    # into the exact defect this pass exists to repair ("First art class" ->
    # "First art…", 93 live firings in 30 days). ON, we act only on the rules that
    # are evidence of a cut. Fail-open to no-trim (never delete on an error).
    if _hard_truncation_only_enabled():
        try:
            from eval.text_quality import has_hard_truncation_evidence
            if not has_hard_truncation_evidence(core):
                return s
        except Exception:
            return s
    body = _TRIM_TAIL_RE.sub('', core)
    words = body.split()
    if len(words) <= 1:
        return s
    # FACT_PRESERVING_TRUNCATION (default OFF, read at call time). looks_truncated
    # false-flags a COMPLETE title that ends in a date/time/amount whose preceding
    # ALPHABETIC word is a preposition — "...Central on 7/14/2026" (last _WORD is
    # "on"). Dropping words[-1] here would AMPUTATE that trailing fact ("...on…"),
    # manufacturing the very truncation this pass exists to repair (real prod row
    # d0efca19). If the node actually ends on an actionable fact, it is not
    # truncated: leave it untouched. Fail-open to no-trim (the safe direction).
    if _fact_preserving_truncation_enabled():
        try:
            from title_utils import ends_with_actionable_fact
            if ends_with_actionable_fact(core):
                return s
        except Exception:
            return s
    fixed = _TRIM_TAIL_RE.sub('', ' '.join(words[:-1])) + '…'
    return f'{lead}{fixed}{trail}'


# --------------------------------------------------------------- 4. duplicate row

# A rendered row block. The digest stamps each row with a per-row source tag
# (data-dn-src); an EXACT byte-identical repeat of a row <div>...</div> is a
# safe drop (no content can be lost — it's the same bytes).
_ROW_BLOCK_RE = re.compile(
    r'<div[^>]*data-dn-src="[^"]*"[^>]*>.*?</div>', re.S)


def _drop_exact_duplicate_rows(html):
    """Drop a row block that is byte-for-byte identical to one already seen.
    Returns (new_html, dropped_quotes). Only EXACT duplicates — never a
    near-duplicate (that's a semantic call the AI flags, not a fix)."""
    if not html:
        return html, []
    seen = set()
    dropped = []

    def repl(m):
        block = m.group(0)
        key = block.strip()
        if key in seen:
            dropped.append(_quote(block))
            return ''
        seen.add(key)
        return block

    new = _ROW_BLOCK_RE.sub(repl, html)
    return new, dropped


# --------------------------------------------------------------- orchestrator

def _quote(s, n=80):
    """A short, tag-stripped quote of the offending/affected text for the log."""
    txt = _html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))
    txt = re.sub(r'\s+', ' ', txt).strip()
    return txt[:n]


def apply_autofixes(html):
    """Run every deterministic repair on the rendered digest HTML.

    Returns (fixed_html, applied) where applied is a list of
    {'fix', 'before', 'after'} records for the daily health log. Pure +
    idempotent: apply_autofixes(apply_autofixes(h)[0])[0] == apply_autofixes(h)[0]."""
    applied = []
    if not html:
        return html, applied

    before_vis = _quote(html, 9999)

    fixed, n_em = _edit_text_nodes(html, _soften_dashes_text)
    fixed, n_ent = _edit_text_nodes(fixed, _fix_entities_text)
    fixed, n_trunc = _edit_text_nodes(fixed, _trim_truncated_text)
    fixed, dup_quotes = _drop_exact_duplicate_rows(fixed)

    after_vis = _quote(fixed, 9999)
    if n_em:
        applied.append({'fix': 'em_dash', 'before': '—', 'after': HOUSE_SEPARATOR})
    if n_ent:
        applied.append({'fix': 'visible_entity', 'before': '&amp;<entity>',
                        'after': 'decoded'})
    if n_trunc:
        applied.append({'fix': 'truncation', 'before': 'mid-word cut',
                        'after': 'trimmed + …'})
    for q in dup_quotes:
        applied.append({'fix': 'duplicate_row', 'before': q, 'after': 'dropped'})

    # Belt-and-suspenders: a repair must never MEANINGFULLY grow the visible
    # text — a fix gone wrong (duplicating or expanding content) is refused. The
    # em-dash -> ', ' swap legitimately adds at most ONE char per em-dash
    # ('Camp—theme' -> 'Camp, theme'), so a small bounded growth is allowed;
    # only a runaway expansion (a broken fix) is rejected.
    grow_budget = max(GROWTH_FLOOR, len(before_vis) // GROWTH_DIVISOR)
    if applied and len(after_vis) > len(before_vis) + grow_budget:
        return html, []
    return fixed, applied
