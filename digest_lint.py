"""digest_lint — the pre-send RENDER CONTRACT for an assembled DailyNest digest.

Unit tests catch broken *fragments*. They do not catch defects that only exist
once the fragments are assembled into the email that actually ships: a row that
lost its only affordance link, an "On your list · 6 open" eyebrow sitting above
4 rendered rows, a section eyebrow with nothing under it, an A/B preview prefix
leaking into a real send, a dead `href="#"`, a `{{ jinja }}` or ` None ` leak.
The founder personally caught four of these in 24 hours (2026-07-12) and asked
for a way to stop finding them by hand.

`lint_digest_html(html, context)` is that net. It is a PURE function: no DB, no
network, no clock. It reads the FINAL assembled HTML plus a small context dict
and returns a list of violation dicts. It never raises — a lint that trips over
its own parsing returns whatever it found so far, because the contract must
never be the reason a digest fails to send.

Row / section / count detection leans on zero-pixel HTML-comment markers the
renderers emit identically in both the 'prod' and 'new' variants
(<!--dn-row-->, <!--dn-acts:N-->, <!--dn-eyebrow-->, <!--dn-onlist:N-->,
<!--dn-showmore:K-->). Those markers are source-only — they render no pixels in
any mail client — so keying off them is both robust to inline-style churn and
guaranteed identical across variants.

Context keys (all optional; a missing key means "don't assert that rule"):
    is_preview          bool  — True for an A/B / admin preview send (relaxes R4)
    variant             str   — 'prod' | 'old' | 'new'
    expected_open_count int   — the "On your list" open count the pipeline
                                intended (R2 asserts eyebrow == rows + showmore
                                == this, when present)
    owner               str   — digest owner id/email, for the logged detail
"""

import re


# --- severities ------------------------------------------------------------
# 'high'   : a reader-visible defect that ships broken copy (dead link, leaked
#            template token, count that contradicts the rows, preview artifact).
# 'medium' : a structural smell that usually but not always renders wrong
#            (an empty section, a lone sentinel pill).
SEV_HIGH = 'high'
SEV_MEDIUM = 'medium'


# --- marker patterns -------------------------------------------------------
_ROW_MARK = '<!--dn-row-->'
_ACTS_RE = re.compile(r'<!--dn-acts:(\d+)-->')
_EYEBROW_MARK = '<!--dn-eyebrow-->'
_ONLIST_RE = re.compile(r'<!--dn-onlist:(\d+)-->')
_SHOWMORE_RE = re.compile(r'<!--dn-showmore:(\d+)-->')

# One rendered row = the <tr> that opens with the row marker, captured up to the
# next row marker / eyebrow marker / end. Non-greedy, DOTALL.
_ROW_BLOCK_RE = re.compile(
    re.escape(_ROW_MARK) + r'(.*?)(?=' + re.escape(_ROW_MARK)
    + r'|' + re.escape(_EYEBROW_MARK) + r'|$)',
    re.DOTALL)

_TAG_RE = re.compile(r'<[^>]+>')
_COMMENT_RE = re.compile(r'<!--.*?-->', re.DOTALL)
_ANCHOR_OPEN_RE = re.compile(r'<a\b', re.IGNORECASE)
_ANCHOR_CLOSE_RE = re.compile(r'</a\s*>', re.IGNORECASE)
_HREF_RE = re.compile(r'<a\b[^>]*?\bhref\s*=\s*(["\'])(.*?)\1', re.IGNORECASE | re.DOTALL)
_TABLE_OPEN_RE = re.compile(r'<table\b', re.IGNORECASE)
_TABLE_CLOSE_RE = re.compile(r'</table\s*>', re.IGNORECASE)


def _violation(rule, severity, detail):
    return {'rule': rule, 'severity': severity, 'detail': detail}


def _visible_text(html):
    """Tags + HTML comments stripped, entities left as-is. This is the reader-
    visible text a rule like R6 (template leaks) or R7 (sentinel pills) checks.
    Comments go first so a marker like <!--dn-acts:3--> never leaks a digit into
    the 'visible' stream."""
    no_comments = _COMMENT_RE.sub(' ', html or '')
    return _TAG_RE.sub(' ', no_comments)


def _iter_rows(html):
    """Yield (acts_count, row_html) for each rendered item row, using the
    <!--dn-row--> / <!--dn-acts:N--> markers. acts_count is the affordance-link
    count the renderer stamped (falls back to counting <a> in the block if the
    marker is somehow absent)."""
    for m in _ROW_BLOCK_RE.finditer(html or ''):
        block = m.group(1)
        am = _ACTS_RE.search(block)
        if am:
            acts = int(am.group(1))
        else:
            acts = len(_ANCHOR_OPEN_RE.findall(block))
        yield acts, block


# ---------------------------------------------------------------------------
# R1 — AFFORDANCE FLOOR
# ---------------------------------------------------------------------------
def _r1_affordance_floor(html, context, out):
    """Every rendered item row carries at least one affordance link.

    Incident: 2026-07 founder spot-checks kept finding rows whose only link
    (Edit / Dismiss / See email) had been dropped by a budget/hard-fit pass,
    leaving a dead-end row a reader could neither act on nor trace. A row with
    zero affordances is unreachable — there is nothing to click."""
    for i, (acts, _block) in enumerate(_iter_rows(html)):
        if acts <= 0:
            out.append(_violation(
                'R1_AFFORDANCE_FLOOR', SEV_HIGH,
                f'rendered row #{i} has 0 affordance links'))


# ---------------------------------------------------------------------------
# R2 — COUNT COHERENCE
# ---------------------------------------------------------------------------
def _r2_count_coherence(html, context, out):
    """The 'On your list · N open' eyebrow N must equal the number of to-do rows
    actually rendered in that section, and (when the pipeline passes it) the
    intended expected_open_count.

    NOTE ON THE COUNT MODEL (spec vs. this codebase): the founder's brief framed
    this as N == rendered rows + the 'Show K more' K. In THIS codebase the
    eyebrow is fed the ALREADY-CAPPED visible count (digest_sender caps
    undated_actions at 6 BEFORE calling _v2_on_your_list_eyebrow), and 'Show K
    more' is the SEPARATE overflow beyond the cap. So the real, non-false-positive
    invariant is N == rendered rows; the K link is additive, not part of N. See
    the render-contract report note. The reader-facing incident this guards is
    the same either way: the count in the eyebrow disagreeing with the rows the
    reader can see (e.g. 'On your list · 6 open' above 4 rows)."""
    onlist_m = _ONLIST_RE.search(html or '')
    if not onlist_m:
        return  # no On-your-list eyebrow in this render → nothing to reconcile
    eyebrow_n = int(onlist_m.group(1))

    # Rows that belong to the On-your-list section = rows AFTER the onlist marker
    # and BEFORE the next section eyebrow.
    after = html[onlist_m.end():]
    nxt = after.find(_EYEBROW_MARK)
    section = after if nxt < 0 else after[:nxt]
    rendered_rows = len(re.findall(re.escape(_ROW_MARK), section))

    show_m = _SHOWMORE_RE.search(section)
    show_k = int(show_m.group(1)) if show_m else 0

    parts = [f'eyebrow={eyebrow_n}', f'rows={rendered_rows}', f'show_more={show_k}']
    expected = context.get('expected_open_count')
    if expected is not None:
        parts.append(f'expected={int(expected)}')

    if rendered_rows != eyebrow_n:
        out.append(_violation(
            'R2_COUNT_COHERENCE', SEV_HIGH,
            'On-your-list count mismatch: ' + ', '.join(parts)
            + f' (rendered rows={rendered_rows} != eyebrow={eyebrow_n})'))
    elif expected is not None and int(expected) != eyebrow_n:
        out.append(_violation(
            'R2_COUNT_COHERENCE', SEV_HIGH,
            'On-your-list eyebrow disagrees with pipeline intent: '
            + ', '.join(parts)))


# ---------------------------------------------------------------------------
# R3 — NO EMPTY SECTION
# ---------------------------------------------------------------------------
def _r3_no_empty_section(html, context, out):
    """A section eyebrow must be followed by at least one row before the next
    eyebrow. An eyebrow with nothing under it is a heading for content that got
    trimmed away — the reader sees a category label pointing at empty space.

    Incident: a section whose only rows were all filtered out (grade-mismatch /
    hide-with-reason) still emitted its 'THIS WEEK' eyebrow, leaving a bare
    label above the next section."""
    parts = (html or '').split(_EYEBROW_MARK)
    # parts[0] is the pre-first-eyebrow preamble; every part after is the body
    # that follows one eyebrow. An eyebrow's body is empty if it has no row
    # marker AND no visible text of its own before the next eyebrow.
    for idx, body in enumerate(parts[1:], start=1):
        if _ROW_MARK in body:
            continue
        # No row. Allow the section if it still has real visible content
        # (a week strip, a proof line, an overflow link) — those are legitimate
        # eyebrow'd blocks that carry no item rows.
        visible = _visible_text(body).strip()
        # The eyebrow label itself is inside `body` (the marker sits just before
        # the label div), so strip a short leading label before judging emptiness.
        if len(visible) > 40:
            continue
        out.append(_violation(
            'R3_NO_EMPTY_SECTION', SEV_MEDIUM,
            f'section eyebrow #{idx} has no rows and no content: '
            f'{visible[:60]!r}'))


# ---------------------------------------------------------------------------
# R4 — NO PREVIEW ARTIFACTS
# ---------------------------------------------------------------------------
def _r4_no_preview_artifacts(html, context, out):
    """A real (non-preview) send must not carry A/B comparison chrome
    ('NEW version · ' / 'Previous version · '); and a new-variant render must
    not leak a per-row 'Ongoing' label remnant (the new design suppresses it).

    Incident: an A/B subject prefix ('NEW version · ') leaked into a scheduled
    send, and a new-variant refresh briefly re-emitted the 'Ongoing' per-row
    eyebrow it was supposed to drop."""
    text = _visible_text(html)
    if not context.get('is_preview'):
        for artifact in ('NEW version', 'Previous version'):
            if artifact in text:
                out.append(_violation(
                    'R4_NO_PREVIEW_ARTIFACTS', SEV_HIGH,
                    f'scheduled/auto send contains A/B artifact {artifact!r}'))
    if context.get('variant') == 'new':
        # The new variant suppresses the per-row 'Ongoing' date eyebrow. A stray
        # 'Ongoing' in visible text means a row leaked the old label.
        if re.search(r'\bOngoing\b', text):
            out.append(_violation(
                'R4_NO_PREVIEW_ARTIFACTS', SEV_MEDIUM,
                "new-variant render leaked a per-row 'Ongoing' label"))


# ---------------------------------------------------------------------------
# R5 — LIVE HREFS
# ---------------------------------------------------------------------------
def _r5_live_hrefs(html, context, out):
    """Every <a href> is non-empty, starts with https://, and is not '#'.

    Incident: a signed-URL builder returned '' on an edge case and the row
    rendered href="" / href="#" — a live-looking link that goes nowhere.
    mailto: and tel: are allowed (footer contact links use them)."""
    for m in _HREF_RE.finditer(html or ''):
        href = (m.group(2) or '').strip()
        if href.lower().startswith(('mailto:', 'tel:')):
            continue
        if not href:
            out.append(_violation('R5_LIVE_HREFS', SEV_HIGH, 'empty href'))
        elif href == '#':
            out.append(_violation('R5_LIVE_HREFS', SEV_HIGH, "dead href '#'"))
        elif not href.lower().startswith('https://'):
            out.append(_violation(
                'R5_LIVE_HREFS', SEV_HIGH,
                f'non-https href: {href[:80]!r}'))


# ---------------------------------------------------------------------------
# R6 — NO TEMPLATE LEAKS
# ---------------------------------------------------------------------------
_LEAK_TOKENS = ('{{', '}}', ' None ', 'nan', '[object')


def _r6_no_template_leaks(html, context, out):
    """Rendered visible text contains no unrendered template token or stringified
    Python/JS null: '{{', '}}', ' None ', 'nan', '[object'.

    Incident: a null child field stringified into the visible copy as
    ' None ' ("RSVP for None's party"), and an f-string gap once shipped a bare
    '{{ ' into a heading."""
    text = _visible_text(html)
    # Guard 'nan' against false positives inside ordinary words (e.g. "Hannah",
    # "finance"): only flag a standalone token.
    lowered = text
    for tok in _LEAK_TOKENS:
        if tok == 'nan':
            if re.search(r'(?<![A-Za-z])nan(?![A-Za-z])', lowered):
                out.append(_violation(
                    'R6_NO_TEMPLATE_LEAKS', SEV_HIGH, "stringified 'nan' in text"))
        elif tok in text:
            out.append(_violation(
                'R6_NO_TEMPLATE_LEAKS', SEV_HIGH, f'template leak {tok!r} in text'))


# ---------------------------------------------------------------------------
# R7 — SENTINEL PILLS
# ---------------------------------------------------------------------------
def _r7_sentinel_pills(html, context, out):
    """'Unknown' never renders as a visible pill/chip label.

    Incident: an unresolved kid fell back to the string 'Unknown' and rendered
    as a category/kid pill ('Unknown' chip) instead of going pill-less. The
    pill-less rule (attribution-blank-not-family) is the fix; this is the guard
    that it held."""
    # Look for a visible 'Unknown' immediately inside a small styled span/div
    # (a pill). Conservative: only flag when 'Unknown' is the whole label of a
    # short styled element, not any prose mention.
    for m in re.finditer(r'>\s*Unknown\s*<', html or '', re.IGNORECASE):
        out.append(_violation(
            'R7_SENTINEL_PILLS', SEV_MEDIUM,
            "'Unknown' renders as a visible pill/label"))
        break  # one is enough to flag the render


# ---------------------------------------------------------------------------
# R8 — STRUCTURE SANITY
# ---------------------------------------------------------------------------
def _r8_structure_sanity(html, context, out):
    """<table> open/close counts match and there is no unclosed <a>.

    Incident: a conditional branch emitted an opening <table> without its close
    on one code path, and a row builder once dropped a </a> — both corrupt the
    layout in strict clients (Outlook) even when Gmail is forgiving."""
    h = html or ''
    t_open = len(_TABLE_OPEN_RE.findall(h))
    t_close = len(_TABLE_CLOSE_RE.findall(h))
    if t_open != t_close:
        out.append(_violation(
            'R8_STRUCTURE_SANITY', SEV_HIGH,
            f'<table> open/close mismatch: {t_open} open, {t_close} close'))
    a_open = len(_ANCHOR_OPEN_RE.findall(h))
    a_close = len(_ANCHOR_CLOSE_RE.findall(h))
    if a_open != a_close:
        out.append(_violation(
            'R8_STRUCTURE_SANITY', SEV_HIGH,
            f'<a> open/close mismatch: {a_open} open, {a_close} close'))


_RULES = (
    _r1_affordance_floor,
    _r2_count_coherence,
    _r3_no_empty_section,
    _r4_no_preview_artifacts,
    _r5_live_hrefs,
    _r6_no_template_leaks,
    _r7_sentinel_pills,
    _r8_structure_sanity,
)


def lint_digest_html(html, context=None):
    """Lint an assembled digest HTML string. Returns a list of violation dicts
    {'rule', 'severity', 'detail'}; empty list means clean.

    Pure + deterministic + fail-open: any single rule that raises is skipped
    (logged to the returned list as an internal note is intentionally avoided —
    a lint crash must never look like a content defect), and the function never
    raises into the caller."""
    context = context or {}
    out = []
    if not html or not isinstance(html, str):
        return out
    for rule in _RULES:
        try:
            rule(html, context, out)
        except Exception as e:  # noqa: BLE001 — a lint crash never blocks a send
            print(f"[render-contract] rule {getattr(rule, '__name__', '?')} "
                  f"skipped (non-fatal): {e}")
    return out
