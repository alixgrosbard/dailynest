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


def _soften_dashes_text(s):
    """Mirror of digest_sender._soften_dashes on a text node: em-dash / AI '--'
    -> ', '; a digit em-dash range -> hyphen; leading/trailing dashes stripped.
    A bare en-dash range ('3–5 PM') is a range and is LEFT ALONE (the gate only
    flags '—')."""
    s = _LEAD_DASH_RE.sub('', s)
    s = _TRAIL_DASH_RE.sub('', s)
    s = _DIGIT_EMDASH_RE.sub('-', s)
    s = _MID_EMDASH_RE.sub(HOUSE_SEPARATOR, s)
    s = _MID_AIDASH_RE.sub(HOUSE_SEPARATOR, s)
    return s


# --------------------------------------------------------------- 2. entities

# The double-escape defect: an '&amp;' that directly precedes ANOTHER entity
# ('&amp;amp;', '&amp;#x27;', '&amp;rarr;') renders the inner entity LITERALLY
# to the reader. Decode the leading '&amp;' once. A legitimate single '&amp;'
# (renders as '&') is NOT followed by an entity, so it is never touched.
_DOUBLE_ESCAPE_RE = re.compile(
    r'&amp;(?=(?:#x?[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);)')


def _fix_entities_text(s):
    return _DOUBLE_ESCAPE_RE.sub('&', s)


# --------------------------------------------------------------- 3. truncation

_TRIM_TAIL_RE = re.compile(r'[\s,;:.\-—–]+$')
# Conservative floor: only repair a node long enough to be a real title/sentence.
_TRUNC_MIN_CHARS = 15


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
    body = _TRIM_TAIL_RE.sub('', core)
    words = body.split()
    if len(words) <= 1:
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
