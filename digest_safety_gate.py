"""Pre-send digest safety gate — graduation of the Digest Spot-Check
deterministic checks from post-send reporter to pre-send gate.

Founder-authorized 2026-06-11 after customers saw broken digests. The
"reporter now, gate later" seam in digest_qa_checks (pure check fns,
severity + can_pre_send) is what this module cashes in.

House rules, enforced by construction:
  - DETERMINISTIC ONLY. Strict firewall: nothing here calls Anthropic, ever.
    The single gunicorn worker can't afford it and a flaky AI verdict must
    never decide whether a parent gets her digest.
  - MILLISECONDS. Pure regex/string work over ~100KB of HTML, with a soft
    200ms deadline — if the budget is blown, remaining checks are skipped
    and the digest sends (fail-open).
  - FAIL-OPEN EVERYWHERE. Any exception in any check, or in the gate
    itself, resolves to "send". A held digest is a big deal; a crashed
    gate must cost nothing.
  - CATASTROPHIC is deliberately NARROW (delivery > delivery-perfect).
    Only the render-defect classes that are strictly worse than no digest
    hold: visible raw entities across rows, the unfolded row explosion,
    a Gmail-clipped email, a hero cut mid-word, a render that swallowed
    all content. Everything else sends + alerts.
  - The founder's own + PREVIEW_ALLOWLIST accounts are the TEST BED.
    They are never held — they get send + alert so testing keeps flowing.

Kill switch: DIGEST_SAFETY_GATE_ENABLED, read at CALL time so a Render
env-var flip takes effect on the next digest run, no redeploy. Values
0/false/no/off disable the gate entirely (checks still run for logging).
Default ON when unset.

Greppable logs: every verdict prints a '[safety-gate]' line.
"""

from __future__ import annotations

import hashlib
import hmac
import html as html_mod
import json
import os
import re
import threading
import time

from digest_qa_checks import (   # the graduation seam's shared shape
    FINAL_BYTE_BUDGET,
    GMAIL_CLIP_HTML_BYTES,
    HARD_FIT_CEILING,
    Finding,
    check_camp_coverage,
)

# ---------------------------------------------------------------- thresholds

# What these two tiers actually measure: the RENDERER's own contract, not
# Gmail. MAJOR = the final byte-budget pass didn't land the render under its
# own budget. CATASTROPHIC = tier-5 hard-fit didn't land it under its own
# ceiling either, i.e. the whole never-clip ladder ran out of moves.
#
# Repointed to the shared constants 2026-08-04 (they were hardcoded 102_000 /
# 95_000 here). Measured-zero behavioral delta: across 283 real digests the
# largest observed render is 94,518 bytes, under every threshold on both sides
# of the change.
CATASTROPHIC_BYTES = HARD_FIT_CEILING
MAJOR_BYTES = FINAL_BYTE_BUDGET

# Same normalized title, same date, same section:
TITLE_EXPLOSION_MIN = 3     # catastrophic (the unfolded-explosion class)
TITLE_REPEAT_MIN = 2        # major

# Structured rows from one source email on one day that didn't fold:
UNFOLDED_SOURCE_MIN = 6     # major

# The render-swallowed check needs at least this many structured items
# before "none of them rendered" is meaningful.
SWALLOWED_MIN_ITEMS = 3

# Soft wall-clock budget for the whole check run.
CHECK_DEADLINE_SECONDS = 0.2

# Stale-hold sweep: one fresh re-render attempt after this age; a hold this
# old that survived its re-run attempt is expired (the digest day has
# passed — tomorrow's run gets a clean slate).
HOLD_RERUN_AFTER_HOURS = 2
HOLD_EXPIRE_AFTER_HOURS = 48
# A rerun attempted within this window may still be finishing (threaded), so the
# STILL-HELD reminder is DEFERRED to the next pass — it must not lose a race with
# its own fix (heather.n.soffer hold 91: reminder 14:02, auto-released 14:06).
HOLD_RERUN_INFLIGHT_MIN = 10
# A hold that releases within this window AFTER its reminder gets one short
# 'Resolved itself' founder follow-up.
HOLD_RESOLVED_FOLLOWUP_MIN = 30

FOUNDER_EMAIL = 'alixgrosbard@gmail.com'


def _exempt_emails() -> frozenset:
    """Accounts that are never held: the founder + the preview test bed.

    radar_preview.PREVIEW_ALLOWLIST is the live definition of "friendly
    test-bed account"; import is guarded so a refactor there can't break
    the gate (worst case the exemption shrinks to the founder, which only
    risks holding a friendly — never a customer send).
    """
    emails = {FOUNDER_EMAIL}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        emails |= set(PREVIEW_ALLOWLIST)
    except Exception:
        pass
    return frozenset(e.lower().strip() for e in emails)


def is_exempt(user_email) -> bool:
    return (user_email or '').lower().strip() in _exempt_emails()


# Wall-of-rows hold (2026-06-15). A same-source over-extraction pile
# (unfolded_source: many rows from ONE email that failed to fold — the
# mark.anfang / jen.k.himmel / jfasbender camp-season incidents) must NEVER
# SEND. Founder directive ("test then expand to all users"): HOLD it for ALL
# non-exempt accounts (held + founder-alerted + releasable), even in the
# loosened win-back window where a MAJOR normally sends. is_exempt
# (founder/preview) still never holds. Kill switch UNFOLDED_SOURCE_HOLD=0
# reverts to send+alert fleet-wide.
#
# BANDAID — REMOVE_WHEN_PARSER_NESTS_CONTEXT. This hold is a backstop for the
# parser shredding one email into many rows, not the cure. When the parser /
# Understand emits one thing with its context nested as details, there are no
# walls to hold and this escalation should be deleted (the kill switch can stay
# as generic insurance). Same removal discipline as the FOLD_PATCH markers in
# digest_sender.py — grep REMOVE_WHEN_PARSER_NESTS_CONTEXT for every band-aid.
_WALL_HOLD_CHECKS = frozenset({'unfolded_source'})


def _wall_hold_enabled() -> bool:
    """Hold (don't send) a same-source over-extraction wall for every
    non-exempt account. Default ON (founder directive 2026-06-15, after three
    camp-season incidents shipped walls to customers). Kill switch:
    UNFOLDED_SOURCE_HOLD=0/false/no/off reverts to send+alert. Read at call
    time so a Render flip takes effect on the next digest with no redeploy."""
    v = (os.environ.get('UNFOLDED_SOURCE_HOLD') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _alerts_to_trend_enabled() -> bool:
    """Alert redesign (presend-quality system, 2026-06-19): fold the per-incident
    SEND+ALERT founder emails into the daily 'digest health' trend instead of
    paging on every flagged-but-sent digest. Default OFF (keeps the existing
    per-incident emails until the founder turns it on — founder-facing, no
    cohort). The real-time founder PAGE on a real-customer catastrophic HOLD is
    unaffected. Read at call time. PRESEND_ALERTS_TO_TREND=1/true/on."""
    return (os.environ.get('PRESEND_ALERTS_TO_TREND') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def running_commit() -> str:
    """The running build's commit, read the same way /health surfaces it
    (Render injects RENDER_GIT_COMMIT; 'unknown' locally). Stored on a hold
    when its auto-rerun is attempted, so the sweep can re-arm ONE more
    rerun after a new deploy — loop-safe per commit."""
    return (os.environ.get('RENDER_GIT_COMMIT') or 'unknown')[:12]


def gate_enabled() -> bool:
    """Kill switch, read at call time. Default ON when unset."""
    v = (os.environ.get('DIGEST_SAFETY_GATE_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    return True


def strict_mode_enabled() -> bool:
    """STRICT GATE MODE (founder directive 2026-06-12: "pause all the emails
    until we are 100% sure of the quality"). Read at call time; default ON
    when unset. In strict mode ANY finding — MAJOR or CATASTROPHIC — on a
    non-test-bed account HOLDS the digest (same held_digests flow: founder
    alert with signed release link, 2h auto-rerun, deploy re-arm, 48h
    expiry). Test-bed accounts keep send+alert; digests passing ALL checks
    send normally.

    WIN-BACK WINDOW (founder directive 2026-06-13: open rate down 15%,
    "loosen to send-with-flag" so delivery stays high while we re-engage):
    DEFAULT FLIPPED to OFF (catastrophic-only). Minor (MAJOR) flaws now SEND
    with a founder alert instead of being held; only CATASTROPHIC issues are
    held. Set DIGEST_GATE_STRICT=1 (or true/yes/on) to restore full strict
    mode when the win-back window closes."""
    v = (os.environ.get('DIGEST_GATE_STRICT') or '').strip().lower()
    if v in ('1', 'true', 'yes', 'on'):
        return True
    return False


def first_digest_coverage_gate_enabled() -> bool:
    """Kill switch for the first-digest camp/school coverage check (founder
    directive 2026-08-03, after a hand audit caught real attribution bugs
    on two brand-new signups: a wrong-kid theater performance + an
    unattributed camp on andrea.mana2, and beckygorlin under audit the same
    night). Default OFF (ships dark, per this project's convention for
    anything that can change send timing/behavior for a real customer).
    Read at call time so a Render flip takes effect on the next first
    digest, no redeploy. FIRST_DIGEST_COVERAGE_GATE_ENABLED=1/true/yes/on."""
    v = (os.environ.get('FIRST_DIGEST_COVERAGE_GATE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# Trigger sources that represent a brand-new customer's FIRST digest (the
# _fire_first_digest_async call sites in web_server.py, plus initial_scan —
# the same 30-day-backfill pipeline all four run). Mirrors database.py's
# SLOW_TRIGGERS list (expire_stale_digest_jobs), which groups these exact
# five sources for the same reason: they're the "first send" pipeline, not
# a regular daily digest. Kept as its own constant here (not imported —
# that list is a local var inside a method) so this module has no new
# coupling to database.py's internals.
FIRST_DIGEST_TRIGGER_SOURCES = frozenset({
    'onboarding', 'connect_attach', 'billing_success', 'onboarding_no_card',
    'initial_scan',
})


def check_first_digest_camp_coverage(db, user_id, parsed_data):
    """MAJOR: on a user's FIRST digest ONLY, a kid who HAS a camp/school on
    file but shows ZERO matching ingested content this run.

    Graduates digest_qa_checks.check_camp_coverage — the check itself is not
    reinvented here, only wired into the pre-send gate for the one scenario
    this directive is scoped to. check_camp_coverage already:
      - filters ingested items down to camp-candidate events internally, so
        an unrelated event can't falsely "cover" a real gap;
      - matches on token overlap, so word-order variants match ("Camp
        Ramapo" vs "Ramapo Country Day Camp");
      - skips any kid with NO camp/school on file entirely (nothing to
        check coverage against) — count_kids_without_camp is the separate,
        non-blocking signal for that case, and is not used here.

    GATING bias is the opposite of the check's own ("when unsure, flag
    missing"): fail OPEN. Any error reading children, calling
    check_camp_coverage, or reading parsed_data returns [] so a bug in this
    new check can never cost a real customer her first digest.
    """
    try:
        children = db.get_user_children(user_id) or []
        if not children:
            return []
        pd = parsed_data or {}
        events = list(pd.get('events') or []) + list(pd.get('action_items') or [])
        raw = check_camp_coverage(children, events)
        findings = []
        for f in raw:
            if f.check_id not in ('camp_coverage_missing', 'camp_extraction_gap'):
                continue
            findings.append(Finding(
                check_id='first_digest_' + f.check_id, layer='pre_send',
                severity='major', message=f.message, can_pre_send=True))
        return findings
    except Exception as e:
        print(f'[safety-gate] first-digest coverage check failed open: {e}')
        return []


def digests_paused() -> bool:
    """Literal full-pause switch (same 2026-06-12 directive). Read at call
    time; default OFF when unset. When on, main.run_digest_for_user returns
    early BEFORE scanning/sending for every non-test-bed account (job marked
    'paused'); founder/test-bed accounts keep running so the quality loop
    stays observable. Digests ONLY — drips and transactional email are
    untouched."""
    v = (os.environ.get('DIGESTS_PAUSED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ============================================================ HTML utilities

_COMMENT_RE = re.compile(r'<!--.*?-->', re.S)
_STYLE_RE = re.compile(r'<style\b.*?</style>', re.S | re.I)
_SCRIPT_RE = re.compile(r'<script\b.*?</script>', re.S | re.I)
_TAG_RE = re.compile(r'<[^>]+>')

# An entity-looking token in DECODED text = the reader literally sees it.
_ENTITY_RE = re.compile(r'&(?:#\d{2,7}|#x[0-9a-fA-F]{2,6}|[a-zA-Z][a-zA-Z0-9]{1,30});')

# The section eyebrow div (Nunito 12/800/uppercase/2.4px tracking) — the
# stable marker between digest sections (Today / This Week / Coming Up...).
_EYEBROW_SPLIT_RE = re.compile(
    r'<div[^>]*letter-spacing:2\.4px;text-transform:uppercase[^>]*>', re.I)

# A row's date label ("SAT, JUN 13") — scopes title-repeat keys so a
# recurring weekly class on three different dates never reads as an
# explosion.
#
# Two live shapes: the prod variant's standalone <div> (_v2_date_eyebrow) and
# the new variant's <span> inside the date+chip top line (_v2_new_item_top).
# Only the div carries the `margin:0 0 6px 0` clause, so anchoring on that
# clause — as this did until 2026-08-04 — saw nothing at all under
# DIGEST_NEW_LAYOUT. `letter-spacing:1.6px` is what both shapes share and is
# what distinguishes them from the 2.4px section eyebrow (_EYEBROW_SPLIT_RE).
_DATE_LABEL_RE = re.compile(
    r"<(?:div|span)[^>]*letter-spacing:1\.6px;text-transform:uppercase[^>]*>"
    r"([^<]*)</(?:div|span)>",
    re.I)

# A row title: the Fraunces row-title div (kid pill spans stripped before
# normalizing). The hero subtitle is a <p> at the same size, so <div anchors
# keep this row-specific.
#
# Three live row-title treatments, all of which this must see:
#   prod variant                           17px / 1.4  / weight 400 / ls -0.1px
#   new variant, DIGEST_LAYOUT_REFRESH off 18px / 1.3  / weight 400 / ls 0
#   new variant, DIGEST_LAYOUT_REFRESH on  17px / 1.35 / weight 500 / ls 0
#
# BOTH sizes are live at once and neither is retiring: 17px is prod TODAY, and
# 17px is also where the refresh lands. So `1[78]px` is not transitional
# scaffolding to be tidied away when the refresh ramps — narrowing it to 18px
# blinds the selector on prod, narrowing it to 17px blinds it on the current
# fleet default. Pinning 17px alone is exactly how it went blind on every
# new-variant render for three weeks (repinned 2026-08-04, a19980f).
#
# Deliberately NOT also pinning font-weight. The refresh renders rows at
# weight 500, which is also what the notable-announcements markup uses, so a
# weight clause can neither include all three treatments nor exclude that
# block; it was measured to change nothing anyway, since that block
# hard-returns empty and has been paused since 2026-05-13. Every extra
# ordered token in this pattern is another thing a style-attribute reshuffle
# can silently break, which is the failure this repin exists to undo.
_ROW_TITLE_RE = re.compile(
    r"<div style=\"font-family:'Fraunces[^\"]*font-size:1[78]px[^\"]*\">(.*?)</div>",
    re.S)

_HERO_RE = re.compile(
    r'<h1 class="dn-headline"[^>]*>(.*?)</h1>(?:\s*<p[^>]*>(.*?)</p>)?', re.S)

# The schedule-change red-flag banner row (_v2_render_schedule_changes_block).
# Distinct markup from _ROW_TITLE_RE (16px + font-weight:500, not 17px) — QA
# anchor 2026-07-16: 4 users' banners shipped cut mid-sentence ("...make sure
# you", "...camp today due") and NEITHER _HERO_RE nor _ROW_TITLE_RE could see
# this render path at all.
_SCHEDULE_CHANGE_RE = re.compile(
    r"<div style=\"font-family:'Fraunces[^\"]*font-size:16px[^\"]*"
    r"font-weight:500;\">(.*?)</div>", re.S)

# A comma directly joining two name-shaped words with NO space
# ("Charlie,louie") — the multi-kid name-jam render failure. Constrained to a
# Capitalized first word + comma + an immediate letter so it never fires on
# "Cambridge, MA" (space after the comma) or "1,000" (digits). Both sides need
# >=2 letters; the second side's tail must be lowercase, so all-caps date
# labels ("MON,JUN") and initialisms don't match.
_NAME_JAM_RE = re.compile(r'\b[A-Z][a-z]+,[A-Za-z][a-z]+\b')

# The subject's "+N more" claim. Compared to the body-true operational row
# count so a future cache-coherence regression in the subject is caught.
_SUBJECT_MORE_RE = re.compile(r'\+\s*(\d+)\s+more\b')


def _strip_invisible(html: str) -> str:
    """Drop the parts the reader never sees: comments (incl. the founder-only
    coherence comment), <style>, <script>."""
    s = _COMMENT_RE.sub(' ', html or '')
    s = _STYLE_RE.sub(' ', s)
    return _SCRIPT_RE.sub(' ', s)


def _visible_text(html: str) -> str:
    """What the reader sees: tags stripped, entities decoded once (the email
    client's single decode)."""
    return html_mod.unescape(_TAG_RE.sub(' ', _strip_invisible(html)))


def _has_visible_entity(text: str) -> bool:
    """True when decoded text still carries something entity-shaped that
    would decode further — i.e. the reader sees '&rarr;' / '&#x27;' as
    literal characters (the double-escape defect class)."""
    for m in _ENTITY_RE.finditer(text):
        token = m.group(0)
        if html_mod.unescape(token) != token:
            return True
    return False


def _normalize_title(inner_html: str) -> str:
    """Row-title inner HTML -> comparable key. Kid pills (spans) stripped so
    'Jack Soccer Practice' and 'Maya Soccer Practice' don't false-collide on
    pill text, then lowercase alphanumerics only."""
    no_spans = re.sub(r'<span\b[^>]*>.*?</span>', ' ', inner_html or '', flags=re.S)
    text = html_mod.unescape(_TAG_RE.sub(' ', no_spans))
    return ' '.join(re.sub(r'[^a-z0-9 ]+', ' ', text.lower()).split())


# ================================================================== checks
# Every check is a pure function (html, parsed_data) -> list[Finding] and is
# individually wrapped in try/except by run_checks (fail-open per check).

def check_visible_entities(html, parsed_data=None):
    """(a) CATASTROPHIC: raw HTML entities visible as text in >=2 distinct
    rows. One row could be a one-off in source copy; two means a systemic
    escaping bug across the digest."""
    cleaned = _strip_invisible(html)
    rows_hit = 0
    for chunk in re.split(r'<tr\b', cleaned):
        if _has_visible_entity(html_mod.unescape(_TAG_RE.sub(' ', chunk))):
            rows_hit += 1
            if rows_hit >= 2:
                return [Finding(
                    check_id='visible_entities', layer='pre_send',
                    severity='catastrophic',
                    message=('Raw HTML entities (like &rarr; or &#x27;) are '
                             'visible as text in 2+ rows — the reader sees '
                             'markup instead of words.'),
                    can_pre_send=True)]
    return []


def _section_title_counts(html):
    """{(section_idx, date_label, normalized_title): count} over the render."""
    cleaned = _strip_invisible(html)
    counts = {}
    for sec_idx, section in enumerate(_EYEBROW_SPLIT_RE.split(cleaned)):
        # Walk date labels + titles in document order so each title keys on
        # the nearest preceding date label inside its section.
        events = []
        for m in _DATE_LABEL_RE.finditer(section):
            events.append((m.start(), 'date', m.group(1).strip().lower()))
        for m in _ROW_TITLE_RE.finditer(section):
            events.append((m.start(), 'title', m.group(1)))
        events.sort(key=lambda t: t[0])
        current_date = ''
        for _pos, kind, payload in events:
            if kind == 'date':
                current_date = payload
                continue
            norm = _normalize_title(payload)
            if not norm:
                continue
            key = (sec_idx, current_date, norm)
            counts[key] = counts.get(key, 0) + 1
    return counts


def check_title_repeats(html, parsed_data=None):
    """(b) CATASTROPHIC at >=3, MAJOR at 2: the same normalized row title on
    the same date within one section — the unfolded-explosion class (Benny's
    party rendered five Today rows). Keys include the row's date label so a
    recurring weekly class on different dates never fires.

    KNOWN LIMITATION — SIBLING SHARED TASKS FALSE-POSITIVE. This check CANNOT
    distinguish "one item duplicated" from "one item legitimately rendered
    once per kid." A household with two kids and a shared task ("Complete
    Imagine Swimming registration" for Sam and for Caroline) renders two rows
    with identical titles on the same date in the same section, and this fires
    `title_repeat` on it. Measured 2026-08-04 against 283 real digests once
    _ROW_TITLE_RE was repinned to see both render variants: 8 hits (2.8%), all
    8 of them this false positive, zero true duplicates.

    Why it can't see the difference: the kid-attribution chip lives in a
    SEPARATE <td> outside the title div _ROW_TITLE_RE captures, and
    _normalize_title strips span markup anyway (deliberately — so an inline
    pill can't make two genuinely identical rows look distinct). The kid
    context is discarded before the comparison ever happens.

    Consequence, and the reason this is written out at length rather than left
    as a TODO: today DIGEST_GATE_STRICT is OFF, so those 8 are 8 harmless
    alerts. Flipping DIGEST_GATE_STRICT ON without first teaching this check to
    read kid attribution would HOLD every multi-kid household's digest with a
    shared-task item, indefinitely and silently — PREVIEW_ALLOWLIST is empty,
    so the founder is the only exemption. DO NOT flip that flag until this is
    fixed. The fix is to give the check the kid context, NOT to weaken the
    duplicate detection; test_title_repeat_sibling_false_positive pins the
    current behavior so a weakening "fix" fails loudly.
    """
    findings = []
    worst = 0
    worst_title = ''
    for (_sec, _date, title), n in _section_title_counts(html).items():
        if n > worst:
            worst, worst_title = n, title
    if worst >= TITLE_EXPLOSION_MIN:
        findings.append(Finding(
            check_id='title_explosion', layer='pre_send',
            severity='catastrophic',
            message=(f'The row "{worst_title[:80]}" appears {worst} times in '
                     'one section on the same date — an unfolded duplicate '
                     'explosion.'),
            can_pre_send=True))
    elif worst >= TITLE_REPEAT_MIN:
        findings.append(Finding(
            check_id='title_repeat', layer='pre_send', severity='major',
            message=(f'The row "{worst_title[:80]}" appears twice in one '
                     'section on the same date — a duplicate slipped through '
                     'the folds.'),
            can_pre_send=True))
    return findings


def check_size(html, parsed_data=None):
    """(c) The renderer's never-clip ladder failed to hit its own targets.

    CATASTROPHIC past HARD_FIT_CEILING: tier-5 hard-fit is supposed to
    GUARANTEE a render under that ceiling, so past it the whole ladder ran out
    of moves. MAJOR past FINAL_BYTE_BUDGET: the final byte-budget trim pass
    didn't land.

    NOT a Gmail-clip test, despite what these messages said until 2026-08-04.
    Both tiers compare RAW HTML bytes, while Gmail's ~102KB limit applies to
    the ENCODED message — raw HTML clips for the reader around
    GMAIL_CLIP_HTML_BYTES (~74KB), well below either tier here. A digest can
    pass this check cleanly and still arrive cut off. Sizing the reader's
    actual experience is check_clip_size's job, in digest_qa_checks.
    """
    size = len((html or '').encode('utf-8'))
    if size > CATASTROPHIC_BYTES:
        return [Finding(
            check_id='gmail_clip', layer='pre_send', severity='catastrophic',
            message=(f'Final HTML is {size:,} bytes — past the hard-fit '
                     f'ceiling of {CATASTROPHIC_BYTES:,} that the re-render '
                     'is supposed to guarantee. The never-clip ladder failed.'),
            can_pre_send=True)]
    if size > MAJOR_BYTES:
        return [Finding(
            check_id='size_warn', layer='pre_send', severity='major',
            message=(f'Final HTML is {size:,} bytes — past the renderer\'s '
                     f'own {MAJOR_BYTES:,}-byte budget, so the final trim '
                     'pass did not land.'),
            can_pre_send=True)]
    return []


def check_hero_truncation(html, parsed_data=None):
    """(d) CATASTROPHIC: the opening hero/summary ends mid-word. Reuses the
    Spot-Check truncation detector (eval/text_quality.looks_truncated)."""
    try:
        from eval.text_quality import looks_truncated
    except Exception:
        return []
    m = _HERO_RE.search(_strip_invisible(html))
    if not m:
        return []
    for part in (m.group(1), m.group(2)):
        if not part:
            continue
        text = ' '.join(html_mod.unescape(_TAG_RE.sub(' ', part)).split())
        if text and looks_truncated(text):
            return [Finding(
                check_id='hero_truncated', layer='pre_send',
                severity='catastrophic',
                message=(f'The opening line ends mid-thought: "{text[-80:]}" '
                         '— reads as a broken email.'),
                can_pre_send=True)]
    return []


def _structured_items(parsed_data):
    pd = parsed_data or {}
    items = []
    for key, field in (('events', 'title'), ('action_items', 'task'),
                       ('schedule_changes', 'change')):
        for it in (pd.get(key) or []):
            if not isinstance(it, dict):
                continue
            text = it.get(field) or it.get('title') or it.get('task') or ''
            if str(text).strip():
                items.append(str(text))
    return items


def check_render_swallowed(html, parsed_data=None):
    """(e) CATASTROPHIC: the structured data carried >=3 items but NONE of
    their titles appear in the visible text — the render swallowed the
    content. Token match is generous (any 4+ letter word from the title)
    so title massaging (kid-prefix strip, camp-name prefix, trailing-date
    strip) can't false-fire; the check only catches total loss."""
    titles = _structured_items(parsed_data)
    countable = []
    for t in titles:
        tokens = re.findall(r'[a-z]{4,}', t.lower())
        if tokens:
            countable.append(tokens)
    if len(countable) < SWALLOWED_MIN_ITEMS:
        return []
    # Exact-word matching (not substring): 'sign' must not count as rendered
    # because the footer says 'signed up'. Word-level is still generous —
    # one surviving word from a title marks the whole item as rendered.
    words = set(re.findall(r'[a-z]{4,}', _visible_text(html).lower()))
    matched = sum(1 for tokens in countable if any(tok in words for tok in tokens))
    if matched == 0:
        return [Finding(
            check_id='render_swallowed', layer='pre_send',
            severity='catastrophic',
            message=(f'{len(countable)} structured items went into the render '
                     'but none of them appear in the output — the renderer '
                     'swallowed the content.'),
            can_pre_send=True)]
    return []


def check_em_dash(html, parsed_data=None):
    """MAJOR: an em-dash reached customer-visible copy (house rule: the
    audience reads them as AI; _soften_dashes should have rewritten it,
    including digit ranges which become plain hyphens)."""
    if '—' in _visible_text(html):
        return [Finding(
            check_id='em_dash', layer='pre_send', severity='major',
            message='Em-dash reached customer-visible copy (house rule: none, ever).',
            can_pre_send=True)]
    return []


def _fold_marker(src, date) -> str:
    """Import-free mirror of digest_sender.fold_source_marker (the gate stays
    dependency-light). The render-time folds stamp this token as a
    data-dn-fold attribute on a folded parent's sub-line block; finding it in
    the HTML proves the same-source same-day pile rendered FOLDED. Drift is
    guarded by tests/test_same_source_day_fold.py."""
    return ('dn-fold:'
            + hashlib.sha1(str(src or '').encode('utf-8')).hexdigest()[:12]
            + ':' + str(date or '')[:10])


def _row_src_token(src, date) -> str:
    """Import-free mirror of digest_sender.row_src_token — the per-ROW
    ``data-dn-src`` tag every rendered row carries (leak path c). Counting these
    in the HTML tells us how many rows of a pile ACTUALLY rendered, vs how many
    were in the data. A pile that consolidated into one row (e.g. 13 Magnus
    health forms folded into one "Forms Due" row with the rest in its
    description) without stamping a fold MARKER must not be mistaken for a wall
    (the alixgrosbard false-positive, 2026-06-16). DISTINCT 'dn-src:' namespace
    from the 'dn-fold:' marker on purpose."""
    return ('dn-src:'
            + hashlib.sha1(str(src or '').encode('utf-8')).hexdigest()[:12]
            + ':' + str(date or '')[:10])


def source_identity(item) -> str:
    """THE source-identity keyer — ONE function, shared by this gate's
    check_unfolded_source AND digest_sender's same-source fold + General
    School pile grouping (imported from here, so the two sides can never
    disagree about which rows came from one email). 2026-06-12: the gate
    and the fold each carried their own keying; jpkafenbaum's 17-row pile
    was keyed by the gate but rendered through a path the fold never saw.
    Returns the id string (gmail_id / source_email_id), the exact
    subject|sender fallback when ids are missing, or '' when the row has
    no provable source (never fold / never count)."""
    if not isinstance(item, dict):
        return ''
    src = item.get('gmail_id') or item.get('source_email_id') or ''
    if src:
        return str(src)
    subj = (item.get('source_subject_full')
            or item.get('source_subject') or '').strip().lower()
    sender = (item.get('source_sender') or '').strip().lower()
    if subj and sender:
        return subj + '|' + sender
    return ''


def source_day(item, kind) -> str:
    """The day a row buckets on — events read `date` OR the durable store's
    `start_time`; actions read `deadline`. Shared by the gate's keying and
    digest_sender's fold bucketing (same drift guarantee as
    source_identity)."""
    if not isinstance(item, dict):
        return ''
    val = ((item.get('date') or item.get('start_time'))
           if kind == 'event' else item.get('deadline'))
    return str(val or '')[:10]


def check_unfolded_source(html, parsed_data=None, render_horizon_date=None):
    """MAJOR: >=6 rows from the SAME source email on the SAME day that didn't
    fold — the scheduling-thread / camp-guide over-extraction signature.
    A group whose fold marker appears in the rendered HTML DID fold/group
    (the general same-source fold rendered it either as one collapsed
    parent + sub-lines, OR as a source banner with N full member rows
    under it — the banner carries the same marker; the honoree/camp folds
    and the General School pile grouping stamp it too) and is exempt.
    Keying is shared with the fold via source_identity/source_day.

    The rendered==0 fallback has FOUR exemptions before a zero-rendered pile
    counts as an un-instrumented explosion (each is a legitimate reason the
    rows left no rendered trace for THIS (src, date), so the raw data count
    would be a false wall):
      (a) the same source's rows carry a data-dn-src tag under some OTHER date
          — consolidation-into-span keyed them elsewhere (heather's hold 91);
      (b) the pile rendered FOLDED under some date (fold marker present);
      (c) the pipeline HID the rows (an hidden_at record explains the empty
          render);
      (d) the group's DATE is BEYOND render_horizon_date — the digest's
          Coming-Up cutoff (DIGEST_RENDER_HORIZON_DAYS out). Rows dated past
          the horizon are NEVER candidates to render, so zero rendered is
          EXPECTED, not a wall (hold 92, beckykatzdavis 2026-07-09: a new
          welcome-packet minted 7 rows dated ~5 weeks out; the whole pile is
          beyond horizon so NOTHING of that source rendered under any date,
          and exemptions (a)/(b)/(c) found no trace). A genuine explosion
          beyond horizon becomes holdable when its date enters the horizon AND
          it actually renders a wall — the visible-wall path (rendered >=
          threshold) still guards that day."""
    pd = parsed_data or {}
    groups = {}
    for key, kind in (('events', 'event'), ('action_items', 'action')):
        for it in (pd.get(key) or []):
            if not isinstance(it, dict):
                continue
            src = source_identity(it)
            date = source_day(it, kind)
            if not src or not date:
                continue
            groups.setdefault((src, date), []).append(it)
    worst = 0
    for (src, date), rows in groups.items():
        n = len(rows)
        if n < UNFOLDED_SOURCE_MIN:
            continue
        if html and _fold_marker(src, date) in html:
            continue                      # rendered folded (marked) — exempt
        # Count what ACTUALLY rendered for this pile. Every rendered row carries
        # a data-dn-src tag; if FEWER than the threshold rendered, the pile was
        # consolidated into one/few rows (e.g. 13 forms folded into one "Forms
        # Due" row with the rest in its description) even though no fold MARKER
        # was stamped — that is NOT a wall. Only a render where the rows ARE a
        # wall (>= threshold actually rendered) flags.
        if html:
            rendered = html.count(f'data-dn-src="{_row_src_token(src, date)}"')
            if rendered:
                if rendered < UNFOLDED_SOURCE_MIN:
                    continue              # consolidated into few rows — not a wall
                worst = max(worst, rendered)
                continue
            # rendered == 0 for THIS (src,date). Before treating it as an
            # un-instrumented explosion, look for evidence the source
            # legitimately went through the render under a DIFFERENT shape:
            #   (a) consolidation-into-span keyed the rows under OTHER dates, so
            #       the SAME src's rows carry a data-dn-src tag for some other
            #       date (heather's hold 91: 12 same-day rows became one row each
            #       for Jul 6/7/8/10 — a perfect render the old fallback held);
            #   (b) the pile rendered FOLDED under some date (fold marker present).
            # Both are keyed by the src hash alone (date-independent) so any date
            # of that src counts.
            _sh = hashlib.sha1(str(src or '').encode('utf-8')).hexdigest()[:12]
            if f'dn-src:{_sh}:' in html or f'dn-fold:{_sh}:' in html:
                continue                  # legit render/fold under other dates
        # Exemption (d) — BEYOND RENDER HORIZON (hold 92, beckykatzdavis
        # 2026-07-09). Rows whose date is past the digest's Coming-Up cutoff
        # (render_horizon_date = today + DIGEST_RENDER_HORIZON_DAYS) are dropped
        # by the renderer before they can render, so zero rendered rows is
        # EXPECTED for this group, not a wall — the raw data count would be a
        # false hold. `date` is the group's day (source_day). Guard: only when a
        # horizon was supplied; a well-formed date strictly greater than the
        # cutoff is exempt. A date == cutoff (boundary day) still renders, so it
        # is NOT exempt here and stays subject to the fallback below.
        if render_horizon_date and date and date > render_horizon_date:
            continue
        # No rendered trace at all (or no html). A pile the pipeline HID leaves a
        # hide record on its rows (hidden_at) — that explains the empty render and
        # is not a wall either. Only a source with NO rendered/fold trace, no hide
        # record, AND a date within the render horizon is the genuine
        # un-instrumented explosion the fallback exists for.
        if any(isinstance(r, dict) and r.get('hidden_at') for r in rows):
            continue
        worst = max(worst, n)
    if worst:
        return [Finding(
            check_id='unfolded_source', layer='pre_send', severity='major',
            message=(f'{worst} same-day rows from one source email did not '
                     'fold — likely an over-extraction or failed consolidation.'),
            can_pre_send=True)]
    return []


# =================================================== embarrassment-net checks
# ALERT tier (2026-06-14, harm-reduction soak): high-precision, deterministic,
# sub-millisecond checks that catch the long tail of render garble + future
# regressions. ALERT severity NEVER holds (not even in strict mode) — it is
# send + one throttled founder alert. A net, not a point fix: it can only make
# the digest's monitoring better, never the digest worse.

def check_row_truncation(html, parsed_data=None):
    """ALERT: a rendered ROW TITLE ends mid-thought. Reuses the SAME
    conservative looks_truncated detector the hero check uses (trailing dash,
    dangling function word, unresolved '-- frag' tail), now applied per row —
    so "class for Fi -" garble is caught in any row, not just the hero. The
    kid-pill span is stripped first (it leads the title; truncation is a tail
    signal). Alert-only: the row is still readable enough to deliver."""
    try:
        from eval.text_quality import looks_truncated
    except Exception:
        return []
    cleaned = _strip_invisible(html)
    for m in _ROW_TITLE_RE.finditer(cleaned):
        inner = re.sub(r'<span\b[^>]*>.*?</span>', ' ', m.group(1), flags=re.S)
        text = ' '.join(html_mod.unescape(_TAG_RE.sub(' ', inner)).split())
        if text and looks_truncated(text):
            return [Finding(
                check_id='row_truncated', layer='pre_send', severity='alert',
                message=(f'A row title ends mid-thought: "{text[-80:]}" — '
                         'reads as a cut-off row.'),
                can_pre_send=True)]
    return []


def check_schedule_change_truncation(html, parsed_data=None):
    """ALERT: the schedule-change red-flag banner ends mid-sentence. Uses
    looks_truncated_narrative (wider than the row/hero looks_truncated —
    this banner is LLM-written prose expected to read as a complete
    sentence, not a short title) so QA visibility isn't blind to this
    render path the way it was before 2026-07-16. Alert-only: never holds,
    matches the embarrassment-net convention above."""
    try:
        from eval.text_quality import looks_truncated_narrative
    except Exception:
        return []
    cleaned = _strip_invisible(html)
    for m in _SCHEDULE_CHANGE_RE.finditer(cleaned):
        inner = re.sub(r'<span\b[^>]*>.*?</span>', ' ', m.group(1), flags=re.S)
        text = ' '.join(html_mod.unescape(_TAG_RE.sub(' ', inner)).split())
        text = text.replace('\xa0', ' ').strip()
        if text and looks_truncated_narrative(text):
            return [Finding(
                check_id='schedule_change_truncated', layer='pre_send',
                severity='alert',
                message=(f'The schedule-change banner ends mid-thought: '
                         f'"{text[-80:]}" — reads as a cut-off alert.'),
                can_pre_send=True)]
    return []


def check_comma_jammed_names(html, parsed_data=None):
    """ALERT: a comma directly joining two name-shaped words with no space
    ("Charlie,louie") in visible text — the multi-kid name-jam render failure.
    Constrained (see _NAME_JAM_RE) so "Cambridge, MA" and "1,000" never fire."""
    m = _NAME_JAM_RE.search(_visible_text(html))
    if m:
        return [Finding(
            check_id='comma_jammed_names', layer='pre_send', severity='alert',
            message=(f'Visible text contains a comma-jammed name "{m.group(0)}"'
                     ' — likely a multi-kid name failed to render with a space.'),
            can_pre_send=True)]
    return []


def check_subject_count_mismatch(subject, rendered_count, rendered_available):
    """ALERT: the subject's "+N more" claim disagrees with the body-true
    operational row count. Both are derived from the SAME recorded count
    (digest_sender records it post-fold/post-trim and the subject consumes it),
    so this can only fire on a future cache-coherence regression — e.g. a
    revert to bucket-derived subject counts. Deterministic integers on both
    sides, so it cannot false-fire. No-op when the count wasn't recorded
    (rendered_available False) or the subject carries no "+N more". Not in
    _ALL_CHECKS (which is html/parsed only) — evaluate_and_act calls it with
    the subject + recorded count it already holds."""
    if not rendered_available or not subject:
        return []
    m = _SUBJECT_MORE_RE.search(subject)
    if not m:
        return []                       # no claim to reconcile
    claimed = int(m.group(1))
    expected = max(0, int(rendered_count or 0) - 1)
    if claimed != expected:
        return [Finding(
            check_id='subject_count_mismatch', layer='pre_send',
            severity='alert',
            message=(f'Subject claims "+{claimed} more" but the body has '
                     f'{expected} more than the lead — a subject/body count '
                     'mismatch (cache-coherence regression).'),
            can_pre_send=True)]
    return []


_ALL_CHECKS = (
    check_size,                # cheapest first
    check_visible_entities,
    check_title_repeats,
    check_hero_truncation,
    check_render_swallowed,
    check_em_dash,
    check_unfolded_source,
    check_row_truncation,      # embarrassment-net ALERT tier
    check_schedule_change_truncation,  # embarrassment-net ALERT tier
    check_comma_jammed_names,
)


def run_checks(html, parsed_data, render_horizon_date=None):
    """Run every deterministic check against the final rendered HTML + the
    structured row data. Each check fails open individually; the whole run
    is timeboxed to ~200ms (remaining checks skipped past the deadline).

    render_horizon_date (today + DIGEST_RENDER_HORIZON_DAYS, from the caller)
    is forwarded only to check_unfolded_source, which needs it for exemption
    (d) — a beyond-horizon pile renders zero rows by design."""
    findings = []
    t0 = time.monotonic()
    for check in _ALL_CHECKS:
        if time.monotonic() - t0 > CHECK_DEADLINE_SECONDS:
            print(f'[safety-gate] deadline hit after {check.__name__ } — '
                  'remaining checks skipped (fail-open)')
            break
        try:
            if check is check_unfolded_source:
                findings.extend(check(
                    html, parsed_data,
                    render_horizon_date=render_horizon_date) or [])
            else:
                findings.extend(check(html, parsed_data) or [])
        except Exception as e:
            print(f'[safety-gate] check {check.__name__} failed open: {e}')
    return findings


# ============================================================ alert plumbing

def signed_release_url(base_url: str, hold_id, user_id: str) -> str:
    """Build a tamper-proof one-click RELEASE link for the founder alert
    email. Same HMAC idiom as digest_sender.signed_email_url (SECRET_KEY,
    sha256 hexdigest[:32]) — the email must carry NO credential: the
    ADMIN_KEY was previously compromised via chat exposure and an inbox is
    not a safe place for it. The token binds (hold_id, user_id) so a leaked
    link can only release THIS hold; no expiry needed beyond the hold's own
    48h lifecycle (expired holds refuse release anyway)."""
    if not hold_id or not user_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"gate_release:{hold_id}:{user_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/digest-gate/release/{hold_id}?t={sig}"


def verify_release_token(hold_id, user_id: str, token: str) -> bool:
    """Counterpart used by GET /digest-gate/release/<hold_id>. Constant-time
    compare; False on any missing piece (fail closed)."""
    if not hold_id or not user_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"gate_release:{hold_id}:{user_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def _reason_lines(findings):
    return [f'- [{f.severity.upper()}] {f.check_id}: {f.message}' for f in findings]


def _send_founder_alert(subject, body):
    """Via notifications.send_alert_email (Resend lives on the web service).
    Import inside the fn so tests can patch notifications.send_alert_email
    and so an import problem can't take the gate down."""
    try:
        import notifications
        notifications.send_alert_email(subject, body)
        return True
    except Exception as e:
        print(f'[safety-gate] founder alert failed (non-fatal): {e}')
        return False


def _is_first_digest_hold(findings) -> bool:
    """True iff any of these findings came from
    check_first_digest_camp_coverage (its check_ids are prefixed
    'first_digest_' — a namespace no other check in this module uses).
    Drives the alert wording branch below: a first-digest hold reads as
    "review this new signup," never as "something broke.\""""
    return any((f.check_id or '').startswith('first_digest_')
               for f in (findings or []))


def _hold_alert_body(user_email, findings, hold_id, user_id, base_url,
                     is_first_digest=False):
    # Deliberately credential-free: the RELEASE link is HMAC-signed (binds
    # this hold only) and the RE-RUN path is described in words. The
    # ADMIN_KEY must never sit in an inbox.
    release = signed_release_url(base_url, hold_id, user_id)
    if is_first_digest:
        opening = [
            f'This is a brand-new customer\'s FIRST digest for {user_email}, '
            'and it looks like something is missing:',
            '',
            *_reason_lines(findings),
            '',
            'This is a new-signup quality check, not a system failure — '
            'take a look before it goes out.',
        ]
    else:
        opening = [
            f'DailyNest held a digest for {user_email} instead of sending it.',
            '',
            'Why:',
            *_reason_lines(findings),
        ]
    lines = opening + [
        '',
        f'RELEASE (send the held email as-is): {release}',
        f'RE-RUN (fresh scan + render): trigger a send for {user_email} '
        'from /admin.',
        '',
        f'If nothing happens, the gate retries one fresh render automatically '
        f'after {HOLD_RERUN_AFTER_HOURS} hours.',
        '',
        'All holds: see /admin/digest-gate/held (open it from /admin).',
    ]
    return '\n'.join(lines)


def record_pause_skip(db, user_id, user_email):
    """Called by main.run_digest_for_user AFTER it marks a job 'paused'
    under DIGESTS_PAUSED. Sends ONE founder alert the FIRST time the pause
    skips anyone in a day ("DailyNest digests are PAUSED — N skipped
    today"), never per-user spam. The daily marker is a lightweight
    held_digests row (status='pause_alert', no html) so it survives worker
    restarts. Never raises."""
    try:
        if db.pause_alert_sent_today():
            return
        try:
            n = db.count_paused_digest_jobs_today()
        except Exception:
            n = 1
        db.record_pause_alert()
        _send_founder_alert(
            f'DailyNest digests are PAUSED — {n} skipped today',
            '\n'.join([
                'DIGESTS_PAUSED is on: scheduled digests are being skipped '
                'for every non-test-bed account.',
                '',
                f'First skip today: {user_email or user_id}. '
                f'{n} skipped so far; every further skip today is logged '
                "('[digests-paused]' lines) but not emailed.",
                '',
                'Founder/test-bed digests still send so quality can be '
                'verified. To resume everyone: unset DIGESTS_PAUSED in the '
                'Render env vars (read at call time, no redeploy needed).',
            ]))
    except Exception as e:
        print(f'[digests-paused] pause alert failed (non-fatal): {e}')


# ========================================================== the gate itself

def evaluate_and_act(db=None, user_id=None, html=None, text_body=None,
                     subject=None, parsed_data=None, recipients=None,
                     base_url='https://dailynest.io',
                     rendered_op_row_count=None, rendered_count_available=False,
                     render_horizon_date=None, trigger_source=None):
    """Single entry point, called by digest_sender.generate_and_send right
    before the send loop. Returns {'action': 'send'|'hold', ...}. NEVER
    raises — any internal failure resolves to {'action': 'send'}.

    trigger_source (e.g. 'onboarding', 'scheduled', 'catch_up' — the same
    values digest_jobs.trigger_source carries): used ONLY to scope the
    first-digest camp/school coverage check (see
    check_first_digest_camp_coverage) to a user's actual first digest —
    every other check/severity/hold path in this function is unaffected by
    it and unchanged for a regular daily send. None (the default, and what
    every other existing caller passes) never runs that check.

    Verdicts (all logged with the greppable '[safety-gate]' prefix):
      - PASS            -> send; auto-release any stale open hold (a fresh
                           good render supersedes it: released_auto).
      - MAJOR only      -> STRICT MODE (default, see strict_mode_enabled):
                           hold, exactly like a catastrophic.
                           Non-strict (DIGEST_GATE_STRICT=0): send + one
                           batched founder alert, <=1 alert/user/day.
      - CATASTROPHIC    -> hold: persist held_digests row, alert the founder
                           with one-click RELEASE + RE-RUN links. Never for
                           founder/preview accounts (they get send + alert).
      - gate disabled   -> send (checks still run, log-only).
    """
    result = {'action': 'send', 'findings': []}
    try:
        user_email = ''
        try:
            user = db.get_user(user_id) if (db and user_id) else None
            user_email = ((user or {}).get('email') or '').lower().strip()
        except Exception:
            pass

        # Call run_checks with the horizon kwarg; tolerate a stubbed/older
        # 2-arg run_checks (tests monkeypatch it with `lambda html, pd`) by
        # falling back to the positional form — the horizon only feeds
        # check_unfolded_source's exemption (d), never a hold decision.
        try:
            findings = run_checks(html, parsed_data,
                                  render_horizon_date=render_horizon_date)
        except TypeError:
            findings = run_checks(html, parsed_data)
        # Subject-aware ALERT check (the subject + body-true count live here,
        # not in run_checks' html/parsed-only signature). Fail-open.
        try:
            findings.extend(check_subject_count_mismatch(
                subject, rendered_op_row_count, rendered_count_available) or [])
        except Exception as e:
            print(f'[safety-gate] check check_subject_count_mismatch '
                  f'failed open: {e}')
        # FIRST-DIGEST CAMP/SCHOOL COVERAGE (founder directive 2026-08-03).
        # Scoped narrowly to a user's actual FIRST digest — never a nightly
        # gate on a regular send. See FIRST_DIGEST_TRIGGER_SOURCES +
        # check_first_digest_camp_coverage. Fail-open: any error here never
        # blocks a send.
        try:
            if (first_digest_coverage_gate_enabled()
                    and trigger_source in FIRST_DIGEST_TRIGGER_SOURCES):
                findings.extend(
                    check_first_digest_camp_coverage(db, user_id, parsed_data))
        except Exception as e:
            print(f'[safety-gate] first-digest coverage wiring failed open: {e}')
        result['findings'] = findings
        catastrophic = [f for f in findings if f.severity == 'catastrophic']
        major = [f for f in findings if f.severity == 'major']
        # ALERT tier: send + throttled alert, NEVER held (not even in strict
        # mode). Kept out of hold_findings below by construction.
        alerts = [f for f in findings if f.severity == 'alert']

        if not gate_enabled():
            print(f'[safety-gate] DISABLED — bypassed for {user_email or user_id} '
                  f'({len(catastrophic)} catastrophic, {len(major)} major, '
                  f'{len(alerts)} alert)')
            return result

        # Opportunistic stale-hold sweep — piggybacks on every digest run.
        # Cheap when there are no holds (one indexed SELECT).
        try:
            process_stale_holds(db)
        except Exception as e:
            print(f'[safety-gate] stale-hold sweep skipped (non-fatal): {e}')

        # In STRICT mode any finding is hold-worthy; otherwise only the
        # narrow catastrophic tier holds. Test-bed accounts are never held.
        hold_findings = list(catastrophic + major if strict_mode_enabled()
                             else catastrophic)
        # Wall-of-rows hold (2026-06-15): a same-source over-extraction pile
        # (unfolded_source) must never SEND — for ANY account, even in the
        # win-back window where a MAJOR normally sends. HOLD it (founder-
        # alerted + releasable). is_exempt (founder/preview) still bypasses the
        # hold below. Kill switch UNFOLDED_SOURCE_HOLD=0. Fail-open: any error
        # here leaves the prior send+alert path.
        try:
            if _wall_hold_enabled():
                for f in findings:
                    if (f.check_id in _WALL_HOLD_CHECKS
                            and f not in hold_findings):
                        hold_findings.append(f)
                        print('[safety-gate] WALL HOLD escalation '
                              f'({f.check_id}) user={user_email or user_id}')
        except Exception as e:
            print(f'[safety-gate] wall-hold escalation failed open: {e}')
        if hold_findings and not is_exempt(user_email):
            # Trend data (always-on, append-only, founder-invisible): a real-
            # customer HOLD is a 'held' event. The real-time founder PAGE is in
            # _hold (unchanged) — the one alert we keep.
            try:
                for f in hold_findings:
                    db.log_quality_event(user_id=user_id, user_email=user_email,
                                         kind='held', detail=f.check_id,
                                         severity=f.severity)
            except Exception:
                pass
            return _hold(db, user_id, user_email, findings, hold_findings,
                         html, text_body, subject, recipients, base_url,
                         result, strict_major=not catastrophic)

        if catastrophic or major or alerts:
            # Send + alert (exempt-account catastrophics land here too; ALERT
            # tier always lands here — it never holds).
            tag = ('EXEMPT-CATASTROPHIC' if catastrophic
                   else 'MAJOR' if major else 'ALERT')
            print(f'[safety-gate] SEND+ALERT ({tag}) user={user_email or user_id} '
                  f'checks={[f.check_id for f in findings]}')
            # Trend data (always-on): every flagged-but-sent finding is logged
            # for the daily 'digest health' section, by type.
            try:
                for f in findings:
                    db.log_quality_event(user_id=user_id, user_email=user_email,
                                         kind='flagged', detail=f.check_id,
                                         severity=f.severity)
            except Exception:
                pass
            # Alert redesign (flag-gated, default OFF): fold the per-incident
            # founder email into the daily trend instead of paging. Still SENDS.
            if _alerts_to_trend_enabled():
                return result
            try:
                if not db.gate_alert_sent_today(user_id):
                    db.record_gate_alert(
                        user_id, user_email,
                        json.dumps([f.message for f in findings]))
                    subj = (f'DailyNest digest sent with issues: {user_email}'
                            + (' (test-bed account, not held)' if catastrophic else ''))
                    body = '\n'.join([
                        f'The digest for {user_email} was SENT, but the '
                        'pre-send gate flagged:',
                        '',
                        *_reason_lines(findings),
                    ])
                    _send_founder_alert(subj, body)
                else:
                    print(f'[safety-gate] alert throttled (already alerted '
                          f'today) user={user_email or user_id}')
            except Exception as e:
                print(f'[safety-gate] alert path failed (non-fatal): {e}')
            return result

        # Clean pass — a fresh good render supersedes any open hold.
        try:
            open_hold = db.get_open_hold_for_user(user_id)
            if open_hold:
                db.update_held_digest_status(open_hold['id'], 'released_auto')
                print(f"[safety-gate] hold_id={open_hold['id']} released_auto "
                      f'(fresh render passed) user={user_email or user_id}')
        except Exception as e:
            print(f'[safety-gate] auto-release failed (non-fatal): {e}')
        print(f'[safety-gate] PASS user={user_email or user_id}')
        return result
    except Exception as e:
        print(f'[safety-gate] error (fail-open, sending): {e}')
        result['error'] = str(e)
        return result


def _hold(db, user_id, user_email, findings, hold_findings, html, text_body,
          subject, recipients, base_url, result, strict_major=False):
    """Persist the hold + alert the founder. Deduped: while an open hold
    exists for this user, re-runs don't stack rows — they send at most ONE
    reminder, then stay quiet (the per-user-per-day throttle).

    strict_major: this hold exists ONLY because strict mode promoted MAJOR
    findings (no catastrophic present) — the alert subject says so, so the
    founder can tell a would-have-sent-anyway hold from a true catastrophe.
    """
    open_hold = db.get_open_hold_for_user(user_id)
    if open_hold:
        hold_id = open_hold['id']
        # Keep the hold's reasons current with the LATEST failed attempt so
        # the sweep's reminder reports what's wrong NOW (non-fatal).
        try:
            db.update_held_digest_reasons(
                hold_id, json.dumps([f.message for f in hold_findings]))
        except Exception as e:
            print(f'[safety-gate] reasons refresh failed (non-fatal): {e}')
        if not open_hold.get('reminder_sent_at'):
            db.mark_hold_reminder_sent(hold_id)
            _rendered_bytes = len((html or '').encode('utf-8'))
            _send_founder_alert(
                f'DailyNest digest STILL HELD: {user_email} (hold {hold_id})',
                '\n'.join([
                    f'A fresh render for {user_email} failed the gate again — '
                    f'the digest is still held.',
                    '',
                    f'Rendered size of this attempt: {_rendered_bytes:,} bytes '
                    f'(the [digest-bytes] figure; raw HTML over '
                    f'{GMAIL_CLIP_HTML_BYTES:,} arrives clipped).',
                    '',
                    'Why (latest attempt):',
                    *_reason_lines(hold_findings),
                    '',
                    f'RELEASE: {signed_release_url(base_url, hold_id, user_id)}',
                ]))
        print(f'[safety-gate] HOLD (deduped into hold_id={hold_id}) '
              f'user={user_email}')
        result.update(action='hold', hold_id=hold_id)
        return result

    hold_id = db.create_held_digest(
        user_id=user_id, user_email=user_email,
        reasons=json.dumps([f.message for f in hold_findings]),
        html=html, subject=subject, text_body=text_body,
        recipients=json.dumps(list(recipients or [])))
    is_first_digest = _is_first_digest_hold(hold_findings)
    if is_first_digest:
        alert_subject = (f"DailyNest held a NEW CUSTOMER'S FIRST digest: "
                         f'{user_email} — review needed')
    elif strict_major:
        checks = ', '.join(f.check_id for f in hold_findings)
        alert_subject = (f'DailyNest held a digest (strict mode): '
                         f'{user_email} — {checks}')
    else:
        alert_subject = (f'DailyNest HELD a digest: {user_email} — '
                         f'{hold_findings[0].check_id}')
    _send_founder_alert(
        alert_subject,
        _hold_alert_body(user_email, findings, hold_id, user_id, base_url,
                         is_first_digest=is_first_digest))
    print(f'[safety-gate] HOLD{" (strict)" if strict_major else ""} '
          f'user={user_email} hold_id={hold_id} '
          f'checks={[f.check_id for f in hold_findings]}')
    result.update(action='hold', hold_id=hold_id)
    return result


# ======================================================= stale-hold recovery

def _default_rerun(user_id):
    """One fresh scan + render through the normal pipeline. The re-run goes
    through the gate again: pass -> it sends and the open hold is marked
    released_auto by the pass path; fail -> deduped reminder, stays held."""
    from main import run_digest_for_user
    run_digest_for_user(user_id)


def _still_held_reminder_body(h) -> str:
    """STILL-HELD reminder with everything triage needs WITHOUT log access:
    the held render's byte size (the [digest-bytes] figure) and the reasons
    of the last failed attempt (the dedup path refreshes them)."""
    lines = [
        f"The automatic re-render for {h.get('user_email')} did not produce "
        f"a passing digest. Hold {h['id']} needs a manual look.",
        '',
    ]
    try:
        hb = int(h.get('html_bytes') or 0)
        if hb:
            lines.append(f'Held render size: {hb:,} bytes (the [digest-bytes] '
                         f'figure; raw HTML over {GMAIL_CLIP_HTML_BYTES:,} '
                         'arrives clipped).')
            lines.append('')
    except Exception:
        pass
    try:
        reasons = json.loads(h.get('reasons') or '[]')
    except Exception:
        reasons = [str(h.get('reasons') or '')]
    if reasons:
        lines.append("Last attempt's reasons:")
        lines.extend(f'- {r}' for r in reasons if r)
    return '\n'.join(lines)


def _ts_within_minutes(ts, minutes: float) -> bool:
    """True iff the stored UTC timestamp `ts` (CURRENT_TIMESTAMP shape) is within
    the last `minutes`. Fail-safe False (a parse error never DEFERS a reminder,
    so we don't accidentally suppress it forever)."""
    if not ts:
        return False
    try:
        from datetime import datetime as _dt, timedelta as _td
        s = str(ts).strip().replace('T', ' ')
        parsed = None
        for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S',
                    '%Y-%m-%d %H:%M'):
            try:
                parsed = _dt.strptime(s[:26] if '.' in s else s, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return False
        return (_dt.utcnow() - parsed) <= _td(minutes=minutes)
    except Exception:
        return False


def _resolved_followup_body(h) -> str:
    """One-line 'resolved itself' follow-up (no em-dashes)."""
    when = str(h.get('released_at') or '').strip() + ' UTC'
    return (f"The held digest for {h.get('user_email')} re-rendered clean and "
            f"was sent at {when}. No action needed.")


def _process_resolved_followups(db):
    """Send the ONE 'Resolved itself' founder follow-up for each hold that
    released within HOLD_RESOLVED_FOLLOWUP_MIN after its reminder. The stamp is
    claimed atomically so concurrent sweeps never double-send. Never raises."""
    try:
        due = db.get_holds_needing_resolved_followup(
            within_minutes=HOLD_RESOLVED_FOLLOWUP_MIN)
    except Exception as e:
        print(f'[safety-gate] resolved-followup query failed (non-fatal): {e}')
        return
    for h in due or []:
        try:
            if db.mark_hold_resolved_followup_sent(h['id']):
                _send_founder_alert(
                    f"Resolved itself: {h.get('user_email')} (hold {h['id']})",
                    _resolved_followup_body(h))
                print(f"[safety-gate] hold_id={h['id']} resolved-followup sent "
                      f"user={h.get('user_email')}")
        except Exception as e:
            print(f"[safety-gate] resolved-followup failed for "
                  f"hold_id={h.get('id')} (non-fatal): {e}")


def process_stale_holds(db, rerun_fn=None, threaded=True,
                        min_age_hours=HOLD_RERUN_AFTER_HOURS):
    """Auto-expiry: for each hold older than `min_age_hours` still in status
    'held', attempt ONE fresh re-render (marked first, so a crash can't
    loop). The attempt records the running commit; when a NEW build is live
    (commit differs from the last attempted one — including holds whose
    attempt predates commit tracking), the sweep may attempt ONE more rerun,
    still loop-safe per commit (2026-06-11: 3 held digests sat dead until
    48h expiry even after the fix deployed). Holds whose re-run is spent on
    the current build get one deduped reminder; holds older than
    HOLD_EXPIRE_AFTER_HOURS are marked expired so tomorrow starts clean.
    Called opportunistically from evaluate_and_act on every digest run.
    Never raises."""
    try:
        holds = db.get_stale_holds(min_age_hours=min_age_hours)
    except Exception as e:
        print(f'[safety-gate] stale-hold query failed (non-fatal): {e}')
        return
    for h in holds or []:
        try:
            if (h.get('age_hours') or 0) >= HOLD_EXPIRE_AFTER_HOURS:
                db.update_held_digest_status(h['id'], 'expired')
                print(f"[safety-gate] hold_id={h['id']} expired "
                      f"(>{HOLD_EXPIRE_AFTER_HOURS}h) user={h.get('user_email')}")
                continue
            commit = running_commit()
            if h.get('rerun_attempted_at'):
                last_commit = (h.get('rerun_attempted_commit') or '').strip()
                if last_commit != commit:
                    # New code is live since the last attempt (an empty
                    # last_commit means the attempt predates commit
                    # tracking) — the held failure may be fixed. ONE more
                    # rerun; marked first, so a crash or another re-fail
                    # can't loop until the commit changes again.
                    db.mark_hold_rerun_attempted(h['id'], commit=commit)
                    print(f"[safety-gate] hold_id={h['id']} re-armed: live "
                          f"commit {commit} != last attempted "
                          f"{last_commit or '(none)'}; one fresh re-render "
                          f"user={h.get('user_email')}")
                    fn = rerun_fn or _default_rerun
                    if threaded:
                        threading.Thread(target=_safe_rerun,
                                         args=(fn, h['user_id']),
                                         daemon=True).start()
                    else:
                        _safe_rerun(fn, h['user_id'])
                    continue
                # Re-run spent on this build; make sure exactly one reminder
                # went out — but NOT if it would lose a race with its own fix.
                if not h.get('reminder_sent_at'):
                    # RACE GUARD (heather.n.soffer hold 91, 2026-07-07): re-read
                    # the hold fresh; a retry may have released it between the
                    # sweep's batch query and now.
                    fresh = db.get_held_digest(h['id']) or {}
                    if (fresh.get('status') or 'held') != 'held':
                        print(f"[safety-gate] hold_id={h['id']} no longer held "
                              f"(status={fresh.get('status')}) — STILL-HELD "
                              f"reminder skipped (race avoided)")
                        continue
                    # A rerun attempted within the in-flight window may still be
                    # finishing (threaded) — defer the reminder to the NEXT pass,
                    # which only reminds if it's STILL held by then.
                    if _ts_within_minutes(fresh.get('rerun_attempted_at'),
                                          HOLD_RERUN_INFLIGHT_MIN):
                        print(f"[safety-gate] hold_id={h['id']} rerun recent/"
                              f"in-flight (<{HOLD_RERUN_INFLIGHT_MIN}m) — "
                              f"STILL-HELD reminder deferred to next pass")
                        continue
                    db.mark_hold_reminder_sent(h['id'])
                    _send_founder_alert(
                        f"DailyNest digest STILL HELD: {h.get('user_email')} "
                        f"(hold {h['id']})",
                        _still_held_reminder_body(h))
                continue
            db.mark_hold_rerun_attempted(h['id'], commit=commit)
            print(f"[safety-gate] hold_id={h['id']} attempting one fresh "
                  f"re-render user={h.get('user_email')}")
            fn = rerun_fn or _default_rerun
            if threaded:
                threading.Thread(target=_safe_rerun, args=(fn, h['user_id']),
                                 daemon=True).start()
            else:
                _safe_rerun(fn, h['user_id'])
        except Exception as e:
            print(f"[safety-gate] stale-hold handling failed for "
                  f"hold_id={h.get('id')} (non-fatal): {e}")

    # RESOLVED FOLLOW-UP: independent of the held set above — a hold that just
    # released after its reminder gets one short 'resolved itself' note so the
    # founder isn't left thinking a STILL-HELD alert is still open.
    _process_resolved_followups(db)


def _safe_rerun(fn, user_id):
    try:
        fn(user_id)
    except Exception as e:
        print(f'[safety-gate] re-render attempt failed (non-fatal) '
              f'user={user_id}: {e}')
