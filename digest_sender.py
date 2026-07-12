"""
Digest email generator and sender.
Simple, scannable daily email grouped by child with emoji markers.
"""

import hashlib
import hmac
import html
import os
import re
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
from collections import defaultdict
from urllib.parse import quote as url_quote


# LLM-generated summary text often includes a salutation prefix
# ("Hi Alix!", "Good morning, Alix.", "Hey Alix,") with the account
# holder's first name baked in at parse time. When the same digest
# renders for a recipient (co-parent, sitter), the headline name is
# overridden but the summary salutation stays wrong ("Hi Alix" shows
# above a "Good morning, Aaron" headline). Plus the salutation duplicates
# the headline greeting even when correct. Strip it at render time.
_SALUTATION_RE = re.compile(
    r'^\s*'
    r'(?:hi|hey|hello|good\s+(?:morning|afternoon|evening))'
    r'[,\s]+'
    r'[A-Z][\w\']*'
    r'[!.,\s]+',
    re.IGNORECASE,
)


def _strip_salutation(text: str) -> str:
    """Remove a leading 'Hi NAME!' / 'Good morning, NAME.' style salutation
    from an LLM-generated summary string. Idempotent. No-op if there's
    no recognizable salutation."""
    if not text:
        return text
    return _SALUTATION_RE.sub('', text, count=1).lstrip()


# A subtitle that LEADS with "<Name>'s [Nth] birthday/party/..." is describing
# a specific person's party. The AI batch parser (10 emails/call) occasionally
# cross-wires one email's party description onto a different event in the same
# batch (spot-check: "Birthday party for Maude" rendered Myla's party text).
# Mirrors claude_parser._PARTY_NAME_RE. Used to veto a foreign-party subtitle:
# if the named honoree isn't anywhere in the row's own title, drop the subtitle
# (no-context beats wrong-context). Deliberately requires the possessive +
# party word, so it never fires on normal descriptions ("Mom's note", a generic
# sentence) — only on "<Name>'s ... party"-style leads.
_SUBTITLE_PARTY_HONOREE_RE = re.compile(
    r"^\s*([A-Z][\w']+(?:\s*(?:and|&)\s*[A-Z][\w']+)?)'s\s+"
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s+)?(?:birthday|party|celebration|bash)",
    re.IGNORECASE,
)


def _subtitle_is_foreign_party(subtitle: str, title: str) -> bool:
    """True when the subtitle leads with '<Name>'s party' but <Name> does NOT
    appear in the row's own title — i.e. it's describing a different party than
    the one this row is about. Guards against the cross-wired-description bug
    without touching normal subtitles (returns False unless the possessive +
    party-word lead matches AND the honoree is absent from the title)."""
    m = _SUBTITLE_PARTY_HONOREE_RE.match(subtitle or '')
    if not m:
        return False
    # The capture may be "Lexie and Trevor" — split on and/& and require EACH
    # named honoree to be present in the title; a single missing name is enough
    # to call it foreign (the description is about someone this row doesn't name).
    title_low = (title or '').lower()
    honorees = re.split(r"\s*(?:and|&)\s*", m.group(1).strip(), flags=re.IGNORECASE)
    return any(h and h.lower() not in title_low for h in honorees)


def _subtitle_honoree_mismatch(subtitle: str, title: str) -> bool:
    """Render belt-and-suspenders for the title/description honoree MISMATCH
    (2026-06-11, beckykatzdavis: row titled "Ainsley's 6th Birthday Party"
    whose subtitle read "Bowling party for Max's 6th birthday"). The storage
    chokepoints now refuse the adoption, but already-stored mismatched rows
    still exist — when the TITLE and the subtitle BOTH carry a party-honoree
    phrase and the honorees differ, suppress the subtitle (title stands alone;
    nothing is dropped from storage). Complements _subtitle_is_foreign_party,
    which only catches a LEADING "<Name>'s party" subtitle — here the phrase
    can sit anywhere ("Bowling party for Max's 6th birthday")."""
    try:
        from logistics_grouping import event_key
    except Exception:
        return False
    ht = event_key(title or '')
    hd = event_key(subtitle or '')
    if ht and hd and ht != hd:
        print(
            f"[honoree-mismatch] render suppressed description subtitle "
            f"under title={title!r}: {str(subtitle)[:100]!r}"
        )
        return True
    return False


def _unescape_entities(value) -> str:
    """Decode HTML entities ON TEXT ENTERING from emails/AI, exactly once
    before render (the render layer re-escapes via _esc).

    Parser output and stored rows sometimes carry entities ('&#x27;',
    '&rsquo;', '→') from the source email's HTML. Rendering them through
    _esc double-escapes ('&amp;#x27;') and the reader sees the literal entity
    (2026-06-10 QA spot-check: "Central&#x27;s" in an item title). Two passes
    so an already-double-escaped stored value ('&amp;#x27;') heals too.
    """
    if value is None:
        return ''
    s = str(value)
    if '&' not in s:
        return s
    return html.unescape(html.unescape(s))


def _near_identical_text(a, b, min_len: int = 20) -> bool:
    """Defect 6 (2026-06-11): is `a` the same line as `b` for render-dedup
    purposes? Normalized equality, or containment when the contained text is
    substantial (>= min_len chars — 'gear' inside 'wear Knicks gear' is not a
    duplicate; a full RSVP nag inside a longer description is)."""
    an = ' '.join(str(a or '').lower().split())
    bn = ' '.join(str(b or '').lower().split())
    if not an or not bn:
        return False
    if an == bn:
        return True
    if len(an) >= min_len and an in bn:
        return True
    if len(bn) >= min_len and bn in an:
        return True
    return False


def _soften_dashes(value) -> str:
    """Replace mid-sentence em/en-dashes (and AI '--') in CUSTOMER-VISIBLE
    text with ', ' — house rule: no em-dashes in customer-facing copy, the
    audience reads them as AI (2026-06-10: 'class size constraints — do not
    bring siblings' shipped verbatim from extracted email text; the hero said
    'Today is a big one -- ...'). Deterministic, conservative:
      ' — ' / '—' / ' – ' / ' -- ' -> ', '
    A bare en-dash with no spaces ('3–5 PM') is a range and is left alone.
    A bare em-dash directly between digits ('3—5 PM') is also a range and
    becomes a plain hyphen, never a comma (pre-ship fix 2026-06-10:
    '3—5 PM' shipped as '3, 5 PM').
    Leading/trailing dashes are stripped rather than turned into commas."""
    if not value:
        return value
    s = str(value)
    if '—' not in s and '–' not in s and '--' not in s:
        return s
    # Strip dashes that LEAD or TRAIL the text (no sentence to join).
    s = re.sub(r'^[\s]*(?:—|–|--)[\s]*', '', s)
    s = re.sub(r'[\s]*(?:—|–|--)[\s]*$', '', s)
    # Digit—digit em-dash is a time/number range: keep the range form.
    # (Runs FIRST so the comma rule below never sees it.)
    s = re.sub(r'(?<=\d)—(?=\d)', '-', s)
    # Mid-sentence: em-dash (spaced or not), spaced en-dash, double-hyphen.
    s = re.sub(r'\s*—\s*', ', ', s)
    s = re.sub(r'\s+–\s+', ', ', s)
    s = re.sub(r'\s*--+\s*', ', ', s)
    return re.sub(r'\s{2,}', ' ', s)


# Tag-vs-text splitter for the final-pass dash chokepoint. HTML comments
# (<!--...-->) match as "tags" too, so a trim placeholder or conditional
# comment is never treated as customer text.
_TAG_TEXT_SPLIT_RE = re.compile(r'(<[^>]*>)')
# Entity-encoded dash variants the email client would decode into a visible
# dash character — normalized to the real character BEFORE softening so
# '&mdash;' in a text node can't sneak past the house rule.
_DASH_ENTITY_RE = re.compile(r'&(?:mdash|ndash|#8212|#8211|#x2014|#x2013);',
                             re.IGNORECASE)


def _soften_dashes_in_text_nodes(html_out: str) -> str:
    """FINAL-PASS dash chokepoint (2026-06-12). _soften_dashes covers
    titles / why-subtitles / sub-lines / narrative at their assembly sites,
    yet 5 accounts shipped an em_dash MAJOR this morning: text that reaches
    the HTML outside those helpers (preheader snippet, schedule-change
    block text, hero parts, any future block) had no dash pass. Rather than
    whack-a-mole every new render site, this applies the softener once to
    the assembled email's TEXT NODES ONLY:

      - attribute values (hrefs, signed tokens, gcal URLs) are inside tags
        and are NEVER touched — the split keeps tags byte-identical;
      - <style> content is skipped (CSS is not customer copy and may
        legitimately carry double-hyphens);
      - HTML comments match as tags, so trim placeholders survive;
      - entity-encoded dashes (&mdash; / &#8212; ...) decode to the visible
        character first, so they soften like the literal character.

    Idempotent and fail-open at the call site. Dash-free HTML returns the
    exact same string (zero-cost for the common case)."""
    if not html_out:
        return html_out
    if ('—' not in html_out and '–' not in html_out and '--' not in html_out
            and not _DASH_ENTITY_RE.search(html_out)):
        return html_out
    parts = _TAG_TEXT_SPLIT_RE.split(html_out)
    out = []
    in_style = False
    for part in parts:
        if part.startswith('<'):
            low = part[:8].lower()
            if low.startswith('<style'):
                in_style = True
            elif low.startswith('</style'):
                in_style = False
            out.append(part)
            continue
        if in_style or not part:
            out.append(part)
            continue
        text = _DASH_ENTITY_RE.sub(lambda m: html.unescape(m.group(0)), part)
        if '—' in text or '–' in text or '--' in text:
            text = _soften_dashes(text)
        out.append(text)
    return ''.join(out)


def _esc(value) -> str:
    """HTML-escape a value for safe interpolation into digest HTML.

    User-controlled content (kid names, email subjects, parsed event titles,
    teacher-written text) reaches the digest via parsed_data and must be
    escaped before insertion into HTML email templates. Anything from a
    school/camp email is effectively attacker-controlled — a compromised
    teacher account could inject <script> tags, or a malicious sender name
    could break the digest layout.

    Escapes <, >, &, " and ' (quote=True). Returns empty string for None.
    """
    if value is None:
        return ''
    return html.escape(str(value), quote=True)


def _cap_first_name(name) -> str:
    """Upper-case only the FIRST letter of a first name, leaving the rest
    untouched. A stored display_name of "laura" (2026-07-04 real digest:
    hero read "Tomorrow's clear, laura.") must render "Laura", but names
    with intentional interior capitals ("MacKenzie", "DeShawn") must NOT be
    mangled the way ``str.capitalize()`` would ("Mackenzie"). Strips
    surrounding whitespace; returns '' for falsy input.
    """
    s = ('' if name is None else str(name)).strip()
    if not s:
        return ''
    return s[:1].upper() + s[1:]


from database import Database
from title_utils import (truncate_at_word, truncate_preserving_fact,
                          preheader_clean)


# === V2 layout ==============================================================
# The structural digest layout (Action Needed / This week / Coming up /
# Reminders + Fraunces brand chrome) is live for every user (see
# _use_v2_layout, hardcoded True below).

# The digest render horizon: events dated more than this many days past
# "today" NEVER render (dropped in _v2_bucket_items so a season email can't
# trail concerts into next quarter and the email stays under Gmail's clip).
# Named here as the single source of truth so the pre-send safety gate can
# derive the SAME cutoff (digest_safety_gate imports it) — a same-source pile
# dated beyond this horizon renders zero rows by design, which the gate must
# not mistake for an un-instrumented wall (hold 92, beckykatzdavis 2026-07-09).
DIGEST_RENDER_HORIZON_DAYS = 30

# Kid pills — subtle editorial palette. Each registered kid gets a
# stable color from the cycle (assigned by registration order in
# children table). Family / unknown attribution gets the warm-neutral
# cream pill. Palette is intentionally NOT gendered — sage/rose/sand/mist
# are magazine-editorial colors, not pink/blue. Family is the warm
# neutral that anchors when there's no kid-specific match.
#
# Typography is sentence-case (Jack, Lucie, Family — never JACK, LUCIE,
# FAMILY) which reads as a name, not a category tag. No border, lighter
# font weight (600 not 800), zero letter-spacing.
KID_PILL_FAMILY = {'bg': '#DCE7FB', 'fg': '#3565C7'}    # blue-soft / blue-deep
                                                         # (was cream-deep, blended into the
                                                         # cream email background; soft blue
                                                         # signals "household-wide" distinct
                                                         # from per-kid pills)
KID_PILL_PALETTE = (
    {'bg': '#E8EFDF', 'fg': '#506342'},                  # sage
    {'bg': '#F4E1E1', 'fg': '#8A4848'},                  # rose
    {'bg': '#F2E8D6', 'fg': '#7A6438'},                  # sand
    {'bg': '#E5EBEF', 'fg': '#465B6A'},                  # mist
)

# Italic-blue closer phrase libraries — the brand's signature headline
# pattern is "coral regular + italic blue closer." Phrases are picked
# deterministically by (user_id, send_date) so the same digest always
# shows the same closer (re-fires don't flicker), but two adjacent
# sends never repeat the same phrase. Saturday and daily libraries are
# voiced differently — Saturday is calmer/magazine, daily is calm-friend
# operational. Sub-libraries kick in when content tone diverges from
# baseline (very quiet day or very heavy day).
SATURDAY_RECAP_CLOSERS = (
    "This is what the week looked like.",
    "Here's how it went.",
    "The moments worth remembering.",
    "Quietly captured for you.",
    "Worth holding onto.",
    "Saved to the timeline.",
    "Their week, in their teachers' words.",
    "A small chapter, kept.",
)
DAILY_DIGEST_CLOSERS = (
    "We've got you covered.",
    "Nothing urgent.",
    "One quick task today.",
    "All easy.",
    "Already handled.",
    "Just a heads-up.",
    "Light on the calendar.",
    "We'll keep watching.",
    "Nothing falling through.",
    "All accounted for.",
    "Sorted before coffee.",
    "Quick scan, nothing more.",
)
DAILY_QUIET_CLOSERS = (
    "A quiet one.",
    "Nothing pulling at you.",
    "Easy morning ahead.",
    "Breathe easy.",
)
DAILY_HEAVY_CLOSERS = (
    "Big day, all sorted.",
    "Lots happening. Easy to skim.",
    "Full plate, organized.",
    "Busy, but covered.",
)

# ============================================================================
# Two-state digest framing (Grace fix, May 2026).
#
# State-aware v3 rendering is live for all users (see _v2_is_v3_user, hardcoded
# True). Section rendering is wrapped in try/except so a v3 bug on any single
# state falls back to legacy for that send.

# LUP Phase D.1 — silent-hide pattern-filtered items in the digest
# body. Three layers of safety:
#
#   1. ACTIVE_ALLOWLIST below — the per-user gate. Currently EMPTY
#      (safety pause) while D.2/D.3/D.4 + the priority-floor fix +
#      the coming-up filter scope decision land. INTENDED_ALLOWLIST
#      is the 3-user set we'll restore once those land AND Becky +
#      Jordan have been told.
#
#   2. LUP_FILTERING_ENABLED env var — the global circuit breaker.
#      Set to 'false'/'0'/'off' in Render env to stop ALL filtering
#      regardless of allowlist. Defense-in-depth on top of the
#      per-user gate. Default is enabled.
#
#   3. _lup_filter_for_render is wrapped in try/except — any
#      unexpected failure degrades to pass-through (existing).
#
# Why both 1 and 2: allowlist mistakes happen (typos, copy-paste
# refactors). Env var kill is an independent gate the founder can
# flip from the Render dashboard without a redeploy.
# See memory/lup_allowlist_phase_d.md.
LUP_DIGEST_ALLOWLIST_INTENDED = frozenset({
    # Phase D friendlies (original 5, hand-picked 2026-05-17)
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
    'allisonrothbart@gmail.com',
    # 2026-05-23 expansion — all paying customers with ≥1 dismiss
    # click in the last 7 days, sourced from the /admin Top Dismissers
    # table. Adds 9 users (alixgrosbard already present above).
    'samanthasrappaport@gmail.com',
    'lcfreeman@gmail.com',
    'emily.silnicki@gmail.com',
    'courtney.glickman@gmail.com',
    'grace.b.ormond@gmail.com',
    'skreismann@gmail.com',
    'mark.anfang@gmail.com',
    'boyoung.kim@gmail.com',
    'sbradshaw8@gmail.com',
})
LUP_DIGEST_ALLOWLIST = LUP_DIGEST_ALLOWLIST_INTENDED  # dead-but-parked 2026-05-24 — universal rollout via _lup_user_in_allowlist(). Frozenset kept as rollback artifact.


# Bug 2 — event clustering allowlist. First-ship was Rachel (the
# triggering customer report) + Alix (founder eat-the-dog-food).
# Middle-ring rollout 2026-05-17 added Becky + JP (other engaged
# customers, already on LUP_DIGEST_ALLOWLIST_INTENDED) so we can
# watch 4 distinct kid rosters and sender-domain shapes before going
# universal. When clustering proves stable across all four, widen by
# replacing this frozenset with the universal `True` gate inside
# _v2_clustering_enabled. The behavior change is renderer-visible:
# 2+ same-day events matching the same theme phrase at the same
# school collapse into one row with multiple kid pills + a "from N
# source emails" badge.
EVENT_CLUSTER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'rachel.senio@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
})


def _event_clustering_globally_enabled() -> bool:
    """Returns False if EVENT_CLUSTERING_ENABLED env var is set to a
    falsy string. Independent kill switch — flip from Render dashboard
    without a redeploy if clustering produces a false-merge in the
    wild. Default is True (clustering enabled when on allowlist)."""
    v = (os.environ.get('EVENT_CLUSTERING_ENABLED') or '').strip().lower()
    return v not in ('false', '0', 'no', 'off')


def _lup_filtering_globally_enabled() -> bool:
    """Returns False if LUP_FILTERING_ENABLED env var is set to a
    falsy string. Used by _lup_filter_for_render as the global
    circuit breaker. Default is True (filtering enabled when on
    allowlist)."""
    v = (os.environ.get('LUP_FILTERING_ENABLED') or '').strip().lower()
    return v not in ('false', '0', 'no', 'off')


def _lup_user_in_allowlist(email: str) -> bool:
    """Universal rollout 2026-05-24 — LUP applies to every user.

    Returns True for all callers. The frozenset
    LUP_DIGEST_ALLOWLIST_INTENDED is kept above as a dead-but-parked
    rollback artifact (per the project convention documented in
    CLAUDE.md "Dead-but-parked allowlists").

    To contract back to a specific cohort: replace the body of this
    function with `return (email or '').lower().strip() in LUP_DIGEST_ALLOWLIST_INTENDED`.
    To contract back to nothing (full halt): replace with `return False`,
    or use the LUP_FILTERING_ENABLED env-var kill switch in Render
    instead (no redeploy required).

    Email arg is unused in the current universal-rollout state but
    kept in the signature so the rollback path is a one-line body
    swap without changing call sites.
    """
    return True

# 7 state values that get persisted to digest_history.digest_state for
# later open-rate slicing. NULL means rendered before the feature flag
# landed (legacy single-state path).
DIGEST_STATE_TODAY_POPULATED = 'today_populated'
DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW = 'today_empty_with_tomorrow'
DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW = 'today_empty_no_tomorrow'
DIGEST_STATE_TOMORROW_POPULATED = 'tomorrow_populated'
DIGEST_STATE_TOMORROW_POPULATED_WITH_LATER_TONIGHT = 'tomorrow_populated_with_later_tonight'
DIGEST_STATE_TOMORROW_EMPTY = 'tomorrow_empty'
DIGEST_STATE_LEGACY = 'legacy'
# ============================================================================


def _camp_sender_key(event) -> 'str | None':
    """Trustworthy camp signal for render-stage carve-outs (Fix #1, 2026-06-04).

    Returns a per-camp key (the registrable sender domain) when the row's SENDER
    is a camp platform / camp-domain sender, else None.

    Deliberately keys on the SENDER, never on the activity_type column: live data
    showed that column is bidirectionally corrupted — real camp rows get stored
    activity_type=NULL while non-camp rows ('Community Conversation about AI',
    'All School Shabbat Dinner') get stored 'camp'. The sender domain
    (office@ramapocamp.com, mayu@campvega.com, shipcamps@notify.shipcamps.com)
    is the registration-independent, corruption-resistant signal. Reuses
    link_fetcher._looks_like_camp as the single source of camp-sender truth, with
    empty subject/body so ONLY the sender domain is consulted (a bare subject
    would false-positive on generic 'pick-up'/'drop-off' logistics)."""
    try:
        sender = (event.get('source_sender') or '').strip()
        if not sender:
            return None
        from link_fetcher import _looks_like_camp
        if not _looks_like_camp(sender, '', ''):
            return None
        m = re.search(r'@([a-z0-9.\-]+)', sender.lower())
        if not m:
            return 'camp'
        domain = m.group(1).rstrip('.>')
        return '.'.join(domain.split('.')[-2:])
    except Exception:
        return None


def _is_camp_row(event) -> bool:
    """Trustworthy camp test for render-stage carve-outs: TRUE if the row is from a
    camp/activity-platform SENDER (_camp_sender_key) OR its TITLE unambiguously
    names a camp (activity_normalize.is_camp_title). Covers camps relayed through
    generic platforms (Fastbreak/dashplatform, Veracross, NORY) whose sender domain
    doesn't say 'camp'. Never trusts the corrupted activity_type column."""
    try:
        if _camp_sender_key(event) is not None:
            return True
        from activity_normalize import is_camp_title
        return is_camp_title(event.get('title'))
    except Exception:
        return False


def _camp_logistics_bullets_enabled() -> bool:
    """Kill switch for the consolidated-camp-row bullet render (default OFF).

    When a camp first-day row folds many distinct logistics sentences
    (bus pickup, packing list, app setup, office number...) into ONE row,
    its description renders as a run-on wall. With this flag ON, that body
    is rendered as a scannable bullet list instead of a paragraph. Read at
    call time so a Render env flip takes effect on the next send with no
    redeploy. Set CAMP_LOGISTICS_BULLETS to 1/true/yes/on to enable."""
    try:
        return (os.environ.get('CAMP_LOGISTICS_BULLETS') or '').strip().lower() \
            in ('1', 'true', 'yes', 'on')
    except Exception:
        return False


# First-day camp SENDER-BUCKET fold gate (2026-06-29). The camp first-day
# cross-bin fold (_v2_fold_camp_firstday_cross_bin) historically gated ENTRY on
# a lexical prep-shape (logistics_grouping.is_camp_firstday_prep). The founder's
# 10 first-day Ramapo rows mostly FAIL that keyword gate (bus pickup, "store
# office number", "set up Portal app", "call about group leader", the backpack
# row, and the real "Ramapo Country Day Camp — Lucie" event), so they render as
# scattered standalone rows while a random subset folds — a split mess on the
# first day of camp. This gate switches ENTRY to CAMP IDENTITY (sender domain
# via _camp_sender_key) on first-day-anchored dates. Mirrors the LUP
# allowlist+flag pattern: the founder is active on deploy WITHOUT any env flip;
# the env var is the later fleet-ramp lever. When the gate is False the fold is
# byte-identical to today.
# Founder-active on deploy; the env var CAMP_FIRSTDAY_SENDER_BUCKET is the
# fleet-ramp lever. The 2026-06-29 cross-inbox cohort (grace.b.ormond,
# carraway.heather, nehaleelaruch, joshmohrer) drove the generalization work in
# this fold: the original lexical "first day" TRIGGER never fired for Camp
# Ramaquois (its first-day email carried no literal "first day" phrase — camp
# DETECTION on campramaquois.com works fine; the missing first-day ANCHOR was
# the real cause, not a detection gap) so its logistics wall persisted, and the
# camp name garbled for Southampton ("Contact Southampton Camp"). The structural
# same-camp same-date cluster trigger (CHANGE A) + honest title (CHANGE C) +
# camp-name precedence (CHANGE 4) below address all three. All still under
# gate_on; gate-OFF stays byte-identical.
CAMP_FIRSTDAY_SENDER_BUCKET_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    # Re-added 2026-06-29 to validate the generalized fold (structural cluster +
    # honest title + camp-name precedence) on the real cohort via /admin/render-digest
    # before the fleet env-flip. carraway.heather is the over-fold gate case.
    'grace.b.ormond@gmail.com',
    'carraway.heather@gmail.com',
    'nehaleelaruch@gmail.com',
    'joshmohrer@gmail.com',
})
# Local bare-digit-run stripper for the in-fold member-vs-parent number-guard
# relaxation (same-camp same-date pairs only). Never applied to
# reconcile_guard.distinctive_conflict itself.
_CAMP_FIRSTDAY_BARE_DIGITS_RE = re.compile(r'\d+')
# CHANGE B (2026-06-29) parent-election helper: a title that is start/season-
# shaped — the event that most naturally seats a structurally-admitted camp
# card when no row carries an explicit first-day claim. Used ONLY for WHICH
# row anchors the card, never for CLAIMING "first day" in the title (that stays
# is_first_day_claim). "{Camp} 2026" matches via the bare-year token.
_CAMP_SEASON_SHAPED_RE = re.compile(
    r'\bopening\s+day\b|\bseason\b|\bsession\s+begins\b|\bcamp\s+begins\b'
    r'|\b20\d{2}\b', re.I)


def _camp_firstday_sender_bucket_enabled(user_email) -> bool:
    """True when the camp first-day SENDER-bucket fold is active for this
    recipient. FLEET-DEFAULT-ON as of 2026-06-29 (cross-inbox validated, no
    regressions, over-fold guard confirmed): active for EVERYONE unless the env
    var CAMP_FIRSTDAY_SENDER_BUCKET is set to an OFF value (0/false/no/off) —
    that is now the KILL SWITCH. Read at call time so a Render flip disables it
    fleet-wide on the next send with no redeploy. The allowlist + the prior
    truthy-opt-in semantics are retired (allowlist kept only for reference).
    Fail-open to False (the byte-identical pre-fold path) on any error."""
    try:
        _env = (os.environ.get('CAMP_FIRSTDAY_SENDER_BUCKET') or '').strip().lower()
        if _env in ('0', 'false', 'no', 'off'):
            return False
        return True
    except Exception:
        return False


def _split_camp_logistics(text: str) -> 'list[str]':
    """Split a folded camp description body into its distinct logistics lines.

    Boundaries, most-reliable first:
      1. Newlines — event_consolidation._fold_description joins folded facet
         lines with '\\n', so a newline is the cleanest, most trustworthy
         subline boundary when it survives to the render point.
      2. Sentence terminals ('.', '!', '?', or an ellipsis) followed by
         whitespace and a capital letter / digit. The capital/digit lookahead
         avoids over-splitting common abbreviations ('79th St. & Columbus' ->
         the '&' after 'St.' is not a capital, so no split).

    Returns a de-duplicated, stripped list of non-empty lines. Callers decide
    whether >= 2 lines warrants a bullet render."""
    out: list = []
    seen: set = set()
    for chunk in re.split(r'\n+', text or ''):
        chunk = chunk.strip()
        if not chunk:
            continue
        for sent in re.split(r'(?<=[.!?…])\s+(?=[A-Z0-9])', chunk):
            sent = sent.strip()
            if not sent:
                continue
            key = sent.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(sent)
    return out


def _v2_why_body_html(why: str, item: dict) -> str:
    """Render the event-row 'why'/description body.

    Default (flag OFF, non-camp, or single-line): the existing one-paragraph
    <div>, byte-identical to prior prod. When CAMP_LOGISTICS_BULLETS is ON
    AND the row is a camp row AND the body splits into >= 2 distinct logistics
    lines, render an email-safe bullet list instead. Fully fail-open: any
    exception falls back to the paragraph render, never raises."""
    paragraph = (
        f'<div style="font-family:Nunito,-apple-system,sans-serif;'
        f'font-size:13px;line-height:1.45;color:#6b6b73;'
        f'margin:5px 0 0 0;">{_esc(why)}</div>'
    )
    try:
        if not _camp_logistics_bullets_enabled():
            return paragraph
        if not _is_camp_row(item):
            return paragraph
        lines = _split_camp_logistics(why)
        if len(lines) < 2:
            return paragraph
        lis = ''.join(f'<li style="margin:0 0 3px 0;">{_esc(ln)}</li>'
                      for ln in lines)
        return (
            f'<ul style="font-family:Nunito,-apple-system,sans-serif;'
            f'font-size:13px;line-height:1.45;color:#6b6b73;'
            f'margin:5px 0 0 0;padding-left:18px;">{lis}</ul>'
        )
    except Exception:
        return paragraph


def _camp_group_key(event) -> 'str | None':
    """Per-camp grouping key for the byte-cap reservation: the row's sender address
    (so one camp's many far-future theme days share a bucket and a day-camp flood is
    capped per camp). Only meaningful for camp rows; returns None for non-camp.

    A pre-stamped `_camp_group_key` wins (2026-06-15, fold+reserve stack-safety):
    when the same-source fold collapses a camp pile into a SYNTHETIC parent, the
    parent's title becomes the cleaned subject and its `_is_camp_row` signal can be
    lost (title-detected camps relayed through a generic-platform sender). The fold
    stamps the members' camp key onto the parent so the reserve still recognizes it
    after collapse."""
    if isinstance(event, dict):
        stamped = (event.get('_camp_group_key') or '').strip()
        if stamped:
            return stamped
    if not _is_camp_row(event):
        return None
    sender = (event.get('source_sender') or '').strip().lower()
    m = re.search(r'@([a-z0-9.\-]+)', sender)
    return (m.group(1).rstrip('.>') if m else sender) or 'camp'


def signed_email_url(base_url: str, user_id: str, gmail_id: str) -> str:
    """
    Build a tamper-proof View-Source-Email URL that works on any device,
    no session login required.

    URL format: {base_url}/email/{gmail_id}?u={user_id}&t={hmac}

    The HMAC ties (user_id, gmail_id) to the server's SECRET_KEY so a
    stolen link can't be used to view OTHER emails for that user, and
    can't be forged for users you don't own.
    """
    if not user_id or not gmail_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"{user_id}:{gmail_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/email/{gmail_id}?u={user_id}&t={sig}"


def verify_email_token(user_id: str, gmail_id: str, token: str) -> bool:
    """Counterpart used by the /email/<gmail_id> route on the server side."""
    if not user_id or not gmail_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"{user_id}:{gmail_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_picker_url(base_url: str, user_id: str, item_kind: str, item_id: str) -> str:
    """Build a tamper-proof URL to the On Deck picker page for an item.

    URL: {base_url}/on-deck/{item_kind}/{item_id}?u={user_id}&t={hmac}

    Token binds (user_id, kind, item_id) so a leaked link only opens
    the picker for THIS one item for THIS user. The picker page itself
    server-renders signed assign URLs for each parent option."""
    if not user_id or not item_id or item_kind not in ('action', 'event'):
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"picker:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/on-deck/{item_kind}/{item_id}?u={user_id}&t={sig}"


def verify_picker_token(user_id: str, item_kind: str, item_id: str, token: str) -> bool:
    """Counterpart for /on-deck/<kind>/<id>."""
    if not all([user_id, item_id, token]) or item_kind not in ('action', 'event'):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"picker:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_nudge_dismiss_url(base_url: str, user_id: str, nudge: str) -> str:
    """Build a tamper-proof one-click dismiss link for an in-digest nudge.

    URL: {base_url}/digest/nudge/{nudge}/dismiss?u={user_id}&t={hmac}

    Works from the email with no session login. The HMAC ties
    (user_id, nudge) to SECRET_KEY so a leaked link can only dismiss THIS
    nudge for THIS user and can't be forged for others. Used by the
    "add your kids" zero-kids callout."""
    if not user_id or not nudge:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"nudge:{user_id}:{nudge}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/digest/nudge/{nudge}/dismiss?u={user_id}&t={sig}"


def verify_nudge_dismiss_token(user_id: str, nudge: str, token: str) -> bool:
    """Counterpart for /digest/nudge/<nudge>/dismiss."""
    if not user_id or not nudge or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"nudge:{user_id}:{nudge}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def _normalize_also_list(also_event_ids) -> str:
    """Return a deterministic, comma-joined, sorted, de-duped string
    for the also-event-ids list — used inside the signed payload for
    Bug 2 cluster propagation. Empty string when None/empty/all
    duplicates of primary. Sorted so input order doesn't affect the
    signature; de-duped so a caller passing the same ID twice can't
    forge two valid signatures.

    Raises ValueError if any event_id contains a comma — the URL
    uses comma as the also-list separator, so a comma inside an
    individual ID would silently corrupt parsing at click time.
    UUID v4 (current ID shape) has no commas; this is fail-loud
    insurance against a future ID-format change.
    """
    if not also_event_ids:
        return ''
    cleaned: set = set()
    for eid in also_event_ids:
        s = (eid or '').strip()
        if not s:
            continue
        if ',' in s:
            raise ValueError(
                f"event_id contains a comma which would corrupt "
                f"the also-list URL separator: {s!r}"
            )
        cleaned.add(s)
    return ','.join(sorted(cleaned))


def signed_dismiss_url(base_url: str, user_id: str, event_id: str,
                       also_event_ids=None) -> str:
    """Build a tamper-proof URL to dismiss an event.

    Single-event (legacy):
      {base_url}/event/{event_id}/dismiss?u={user_id}&t={hmac}
      Token binds (user_id, event_id).

    Cluster (Bug 2 step 3): when `also_event_ids` is a non-empty list
    of additional event_ids to dismiss alongside the primary, the URL
    grows an `&also=eid1,eid2,...` query param AND the signed token
    binds (user_id, event_id, also_event_ids_sorted) so a leaked link
    can't be tampered to dismiss arbitrary other events.

    Backwards compat: when also_event_ids is None/empty, the signed
    payload is byte-identical to the legacy 'dismiss:{user}:{event}'
    form — in-flight digest links signed before step 3 still verify.
    """
    if not user_id or not event_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    also_str = _normalize_also_list(also_event_ids)
    suffix = f":{also_str}" if also_str else ""
    payload = f"dismiss:{user_id}:{event_id}{suffix}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    url = f"{base_url.rstrip('/')}/event/{event_id}/dismiss?u={user_id}&t={sig}"
    if also_str:
        url += f"&also={also_str}"
    return url


def verify_dismiss_token(user_id: str, event_id: str, token: str,
                         also_event_ids=None) -> bool:
    """Counterpart for /event/<id>/dismiss. Pass also_event_ids when
    the handler received an &also= query param so the signature check
    binds the full set; legacy single-event links still verify when
    also_event_ids is None/empty."""
    if not all([user_id, event_id, token]):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    also_str = _normalize_also_list(also_event_ids)
    suffix = f":{also_str}" if also_str else ""
    payload = f"dismiss:{user_id}:{event_id}{suffix}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_undismiss_url(base_url: str, user_id: str, event_id: str,
                         also_event_ids=None) -> str:
    """Counterpart Undo URL rendered on the dismiss confirmation page.
    Mirrors signed_dismiss_url's cluster-aware shape so the Undo link
    propagates across all originally-dismissed event_ids when the
    user clicks Undo on a cluster dismissal."""
    if not user_id or not event_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    also_str = _normalize_also_list(also_event_ids)
    suffix = f":{also_str}" if also_str else ""
    payload = f"undismiss:{user_id}:{event_id}{suffix}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    url = f"{base_url.rstrip('/')}/event/{event_id}/undismiss?u={user_id}&t={sig}"
    if also_str:
        url += f"&also={also_str}"
    return url


def verify_undismiss_token(user_id: str, event_id: str, token: str,
                           also_event_ids=None) -> bool:
    if not all([user_id, event_id, token]):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    also_str = _normalize_also_list(also_event_ids)
    suffix = f":{also_str}" if also_str else ""
    payload = f"undismiss:{user_id}:{event_id}{suffix}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


# Action-item Dismiss URLs — semantic distinction: Mark done = "I did
# it" (existing /done/<id> route + UI), Dismiss = "I don't care"
# (this new /action/<id>/dismiss route). Both suppress the row from
# future digests, but only the dismiss creates a learning signal that
# the user finds this kind of action irrelevant.
def signed_action_dismiss_url(base_url: str, user_id: str, action_id: str) -> str:
    if not user_id or not action_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"action_dismiss:{user_id}:{action_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/action/{action_id}/dismiss?u={user_id}&t={sig}"


def verify_action_dismiss_token(user_id: str, action_id: str, token: str) -> bool:
    if not all([user_id, action_id, token]):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"action_dismiss:{user_id}:{action_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_action_undismiss_url(base_url: str, user_id: str, action_id: str) -> str:
    if not user_id or not action_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"action_undismiss:{user_id}:{action_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/action/{action_id}/undismiss?u={user_id}&t={sig}"


def verify_action_undismiss_token(user_id: str, action_id: str, token: str) -> bool:
    if not all([user_id, action_id, token]):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"action_undismiss:{user_id}:{action_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def _gcal_url_for_event(event: dict) -> str:
    """Rebuild a Google Calendar 'new event' URL from a stored pending_events row.

    Used by /track to reconstruct the +Calendar destination server-side, so the
    digest email no longer has to embed the full (long) calendar URL in every
    +Calendar link. Returns '' for a missing/empty row."""
    if not event:
        return ''
    start = event.get('start_time') or ''
    if not start:
        return ''
    return _gcal_url(
        title=event.get('title') or '',
        start=start,
        end=event.get('end_time'),
        description=event.get('description') or '',
        all_day=bool(event.get('all_day', True)),
        child_name=event.get('child_name'),
    )


def signed_track_url(base_url: str, user_id: str, item_kind: str,
                      item_id: str, affordance: str, dest_url: str,
                      source: str = 'digest', embed_dest: bool = True) -> str:
    """Wrap dest_url so a click first hits /track which logs the click
    to affordance_clicks and 302-redirects to dest_url. Returns the
    wrapped URL.

    Click telemetry pattern (May 2026): every Dismiss / Edit / Who's
    got it? / See email / Mark done in the digest email + dashboard +
    kid timeline funnels through this. The token binds the click
    metadata so a leaked tracking link can only count ONE specific
    click for ONE specific user/item/affordance (same HMAC pattern as
    every other signed URL in this file).

    + Calendar (affordance 'add_to_calendar') wraps through here too
    so the click is logged before we 302 the user to calendar.google.com.

    Falls back to dest_url unchanged if any required arg is missing
    so a render-time bug never breaks the underlying link.
    """
    if not all([user_id, item_kind, item_id, affordance, dest_url]):
        return dest_url
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"track:{user_id}:{item_kind}:{item_id}:{affordance}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    from urllib.parse import urlencode
    params = {
        'u': user_id, 'kind': item_kind, 'id': item_id,
        'aff': affordance, 'src': source or 'digest', 't': sig,
    }
    # embed_dest=False drops the (often huge) destination URL from the link; the
    # endpoint reconstructs it server-side. Used for +Calendar, whose dest_url is a
    # ~700-char Google Calendar template URL repeated on every event row. The token
    # never signed `next`, so verification is unaffected. dest_url is still required
    # above so the missing-arg fallback (return dest_url) stays intact.
    if embed_dest:
        params['next'] = dest_url
    return f"{base_url.rstrip('/')}/track?{urlencode(params)}"


def verify_track_token(user_id: str, item_kind: str, item_id: str,
                         affordance: str, token: str) -> bool:
    """Counterpart for /track."""
    if not all([user_id, item_kind, item_id, affordance, token]):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"track:{user_id}:{item_kind}:{item_id}:{affordance}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_fix_url(base_url: str, user_id: str, item_kind: str, item_id: str) -> str:
    """Build a tamper-proof URL to open the Fix It picker for an item.

    URL: {base_url}/fix-item/{item_kind}/{item_id}?u={user_id}&t={hmac}

    Token binds (user_id, item_kind, item_id) so a leaked link only
    edits THIS one item for THIS user. Same HMAC pattern as the On
    Deck picker token (signed_assign_url et al)."""
    if not user_id or not item_id or item_kind not in ('event', 'action'):
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"fix:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/fix-item/{item_kind}/{item_id}?u={user_id}&t={sig}"


def signed_unhide_url(base_url: str, user_id: str, item_kind: str, item_id: str) -> str:
    """Tamper-proof URL to clear an item's hidden_at flag — the "Add"
    button in the B-10 'We hid the following items...' footer."""
    if not user_id or not item_id or item_kind not in ('event', 'action'):
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unhide:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/digest/unhide/{item_kind}/{item_id}?u={user_id}&t={sig}"


def verify_unhide_token(user_id: str, item_kind: str, item_id: str, token: str) -> bool:
    """Counterpart for /digest/unhide/<kind>/<id>."""
    if not all([user_id, item_kind, item_id, token]):
        return False
    if item_kind not in ('event', 'action'):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unhide:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_hidden_review_url(base_url: str, user_id: str) -> str:
    """Tamper-proof URL to the collapsed Hidden box's 'Review' page, which
    lists every currently-hidden item with one-tap Add buttons. The token
    ties the page to this one user so a guessed URL can't enumerate
    someone else's hidden items. Same HMAC-over-SECRET_KEY threat model as
    signed_unhide_url."""
    if not user_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"hidden_review:{user_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/digest/hidden?u={user_id}&t={sig}"


def verify_hidden_review_token(user_id: str, token: str) -> bool:
    """Counterpart for GET /digest/hidden."""
    if not user_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"hidden_review:{user_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def verify_fix_token(user_id: str, item_kind: str, item_id: str, token: str) -> bool:
    """Counterpart for /fix-item/<kind>/<id>."""
    if not all([user_id, item_kind, item_id, token]):
        return False
    if item_kind not in ('event', 'action'):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"fix:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_assign_url(base_url: str, user_id: str, item_kind: str, item_id: str,
                       parent_id: str) -> str:
    """Build a tamper-proof one-tap URL to assign an item to a parent.

    URL format: {base_url}/assign/{item_kind}/{item_id}/{parent_id}?u={user_id}&t={hmac}

    HMAC ties (user_id, item_kind, item_id, parent_id) to SECRET_KEY so
    a leaked link can only flip THIS one item to THIS one parent for THIS
    user — no privilege escalation, no replay against other items, no
    cross-account leakage. Same threat model as signed_email_url. GET-only,
    idempotent (re-tapping is a no-op state-wise).
    """
    if not user_id or not item_id or not parent_id or item_kind not in ('action', 'event'):
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"assign:{user_id}:{item_kind}:{item_id}:{parent_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/assign/{item_kind}/{item_id}/{parent_id}?u={user_id}&t={sig}"


def verify_assign_token(user_id: str, item_kind: str, item_id: str,
                         parent_id: str, token: str) -> bool:
    """Counterpart used by /assign/<item_kind>/<item_id>/<parent_id>."""
    if not all([user_id, item_id, parent_id, token]) or item_kind not in ('action', 'event'):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"assign:{user_id}:{item_kind}:{item_id}:{parent_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_unassign_url(base_url: str, user_id: str, item_kind: str, item_id: str) -> str:
    """One-tap unassign URL. Separate signature from assign so a leaked
    assign-token can't be used to unassign and vice-versa."""
    if not user_id or not item_id or item_kind not in ('action', 'event'):
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unassign:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/unassign/{item_kind}/{item_id}?u={user_id}&t={sig}"


def verify_unassign_token(user_id: str, item_kind: str, item_id: str, token: str) -> bool:
    """Counterpart used by /unassign/<item_kind>/<item_id>."""
    if not all([user_id, item_id, token]) or item_kind not in ('action', 'event'):
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unassign:{user_id}:{item_kind}:{item_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def signed_survey_url(base_url: str, user_id: str, path: str = '/survey/recap-cadence') -> str:
    """Build a tamper-proof URL into the survey landing page or skip
    endpoint. Same HMAC pattern as signed_email_url, but the payload is
    just the user_id + path so the same token is reused for any survey
    surface that signs against (user_id, path).
    """
    if not user_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"survey:{user_id}:{path}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}{path}?u={user_id}&t={sig}"


def verify_survey_token(user_id: str, token: str, path: str = '/survey/recap-cadence') -> bool:
    """Verify a token produced by signed_survey_url for the given path."""
    if not user_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"survey:{user_id}:{path}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def _gcal_url(title: str, start: str, end: str = None, description: str = None,
              all_day: bool = True, child_name: str = None) -> str:
    """Build a Google Calendar 'new event' URL with pre-filled fields.

    Opens the event creation form so the user can review, edit, set reminders,
    invite guests, then hit Save.
    """
    # Defensive coercion (2026-06-10 QA defect 4): a non-string optional field
    # (end_date stored as an int, description as a dict) used to raise
    # AttributeError here, the row renderer swallowed it, and the + Calendar
    # button silently vanished from that row. The URL mostly needs title+date —
    # garbage in an OPTIONAL field must degrade, never kill the link.
    title = '' if title is None else str(title)
    start = '' if start is None else str(start)
    end = None if end is None else (end if isinstance(end, str) else str(end))
    # Coercion alone isn't enough for end (2026-06-10 follow-up): end=123
    # coerced to '123' yields dates=20260621/123 — a MALFORMED range Google
    # rejects, while the primary build "succeeds" so the row renderer's clean
    # minimal retry never fires. Only use end if its date prefix parses as a
    # real YYYY-MM-DD; otherwise treat as absent (single-day / +1h fallbacks).
    if end is not None:
        try:
            datetime.strptime(end.strip()[:10], '%Y-%m-%d')
        except Exception:
            end = None
    if description is not None and not isinstance(description, str):
        try:
            description = str(description)
        except Exception:
            description = None
    child_name = None if child_name is None else str(child_name)

    # Prepend child name to title. A comma in child_name means a multi-kid
    # value ("Jack,Lucie") reached this build — the cluster call site sets
    # child_name=None for merged rows, but a fanout multi-kid value is NOT a
    # cluster, so guard here too: skip the bracket prefix entirely and let it
    # be a family-level calendar entry rather than leak "[Jack,Lucie] ..."
    # into the prefill. Mirrors the cluster intent at the gcal call site.
    display_title = title
    if (child_name and ',' not in child_name
            and child_name.lower() not in ('family', 'both', 'unknown', '')):
        if child_name not in title:
            display_title = f"[{child_name}] {title}"

    params = {
        'action': 'TEMPLATE',
        'text': display_title,
    }

    # Format dates — Google expects YYYYMMDD for all-day, YYYYMMDDTHHmmSS for timed
    try:
        start_clean = start.strip()[:10]  # "2026-04-24"
        if all_day or ':' not in start:
            # All-day: dates=YYYYMMDD/YYYYMMDD (end is exclusive, so +1 day)
            s = start_clean.replace('-', '')
            if end:
                e = end.strip()[:10].replace('-', '')
            else:
                # Single-day: end = start + 1 day
                dt = datetime.strptime(start_clean, '%Y-%m-%d')
                e = (dt + timedelta(days=1)).strftime('%Y%m%d')
            params['dates'] = f"{s}/{e}"
        else:
            # Timed event
            dt_start = datetime.strptime(start.strip()[:16], '%Y-%m-%d %H:%M')
            s = dt_start.strftime('%Y%m%dT%H%M%S')
            if end and ':' in end:
                dt_end = datetime.strptime(end.strip()[:16], '%Y-%m-%d %H:%M')
            else:
                dt_end = dt_start + timedelta(hours=1)
            e = dt_end.strftime('%Y%m%dT%H%M%S')
            params['dates'] = f"{s}/{e}"
    except Exception:
        # If we can't parse dates, still generate a link without them.
        # Broadened from (ValueError, IndexError) — see coercion note above:
        # a malformed date field must never cost the row its button.
        pass

    if description:
        params['details'] = description

    from urllib.parse import urlencode
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


# Brand
BLUE = '#4A7AE5'
CORAL = '#E8726A'
CORAL_LIGHT = '#FBE6E1'

# Child colors (assigned in order)
CHILD_COLORS = [
    {'emoji': '&#x1F535;', 'color': '#4A7AE5', 'bg': '#EBF2FF'},   # blue
    {'emoji': '&#x1F7E0;', 'color': '#F5A623', 'bg': '#FFF8E6'},   # orange
    {'emoji': '&#x1F7E2;', 'color': '#27AE60', 'bg': '#EAFAF1'},   # green
    {'emoji': '&#x1F7E3;', 'color': '#8E44AD', 'bg': '#F4ECF7'},   # purple
]

# Emoji markers for item types
EMOJI = {
    'urgent': '&#x26A1;',      # lightning
    'event': '&#x1F4C5;',      # calendar
    'action': '&#x1F4DD;',     # memo
    'change': '&#x1F6A8;',     # alert
    'bring': '&#x1F392;',      # backpack
}

# Rotating closers
CLOSERS_MORNING = [
    "Nothing missed. You're doing great.",
    "All caught up. You make it look easy.",
    "That's everything. Go crush the day.",
    "All clear. You're already ahead.",
    "Done before coffee cools. You're a great parent.",
    "Everything's covered. Now go be present.",
    "All sorted. The day is yours.",
    "Zero loose ends. Not on your watch.",
    "Everything handled. Kids are lucky to have you.",
    "Checked, sorted, done. You're that parent.",
    "Your family is in good hands. Yours.",
    "Nothing falling through the cracks. As usual.",
    "All set. Go make today count.",
    "Covered on all fronts. Way to go.",
    "Nothing slipped. Nothing will.",
    "All wrapped up. You're doing better than you think.",
    "You're on top of it. Have a great day.",
]

CLOSERS_EVENING = [
    "Nothing missed. You're doing great.",
    "You're on top of it. Go enjoy your evening.",
    "All caught up. You make it look easy.",
    "Inbox handled. The rest of the night is yours.",
    "That's everything. You're crushing it.",
    "All clear. Go be present.",
    "Done for today. You're a great parent.",
    "Everything's covered. Breathe easy tonight.",
    "Nailed it. Tomorrow can wait.",
    "All sorted. The couch is calling.",
    "Zero loose ends. You've earned the downtime.",
    "Everything handled. Kids are lucky to have you.",
    "That's a wrap. Nicely done.",
    "All good here. Go make some memories.",
    "Nothing falling through the cracks. Not on your watch.",
    "All squared away. Pour yourself something nice.",
    "Nothing left to do but relax.",
    "Checked, sorted, done. You're that parent.",
    "Your family is in good hands. Yours.",
    "Everything accounted for. Enjoy the quiet.",
    "No loose threads. Sleep well tonight.",
    "All set. Tomorrow's a fresh start.",
    "You didn't miss a thing. As usual.",
    "Covered on all fronts. Way to go.",
    "All wrapped up. You're doing better than you think.",
    "End of briefing. Beginning of downtime.",
]


# "Needs you" pinned open-decisions block.
#
# DISABLED 2026-05-30 (NEEDS_YOU_ENABLED=False) after the first-on-self test.
# Feeding the block raw open action_items surfaced items we can't confirm are
# still open: "Open Paperless Post invitation to RSVP" and "Sign up for ..."
# have NO completion signal, so they nagged about things already done (Mia's
# party was that same morning). It also pulled vague parser titles + dupes of
# the dated list to the top. Re-enable only after the redesign narrows the
# signal to dated, high-value decision types (and ideally a real completion
# signal). The allowlist + render code are preserved for that rebuild.
NEEDS_YOU_ENABLED = False
NEEDS_YOU_ALLOWLIST = {
    'alixgrosbard@gmail.com',
}

# "Flagged for you to confirm" box DISABLED 2026-06-05 (founder): it surfaced
# low-confidence validator overrides but had NO confirm action, so the heading
# promised something the box couldn't do — and the items were usually already
# correct. Off -> those items render normally in their own sections (never
# partitioned out), so nothing is hidden. Flip True to restore (only worthwhile
# alongside a real confirm/undo affordance).
FLAGGED_BOX_ENABLED = False

# Compact "Schoolwide" block (founder test, 2026-06-02). A high-volume school
# newsletter's GENERAL events (no explicit grade, not an alert) render as a small
# header + "Title · date · time" lines instead of full rows or a hidden link.
# Gated to one account for a morning review; everyone else is byte-identical.
# Emptied 2026-06-05: Samantha moved off this older sender-pile-based compact path
# onto the (better, content/title-based) General School section — her schoolwide
# items came from varied senders so the >=6-same-sender compact path never fired,
# leaving her ECFS schoolwide events (All School Shabbat, Tech Working Group AI) as
# full rows. With this empty, the compact-schoolwide gate is off for everyone and
# General School is on for everyone. Path kept dead-but-parked for rollback.
COMPACT_SCHOOLWIDE_ALLOWLIST = frozenset()

# A "Schoolwide at X" group must come from an actual SCHOOL, never a person. A
# consumer-domain sender (or the user's own address, i.e. a reply thread where
# the user forwarded school events to a friend) must not seed a schoolwide pile
# — that's how "Schoolwide at Alix Anfang" appeared after the user replied to a
# personal contact with Dalton events.
_PERSONAL_EMAIL_DOMAINS = frozenset({
    'gmail.com', 'googlemail.com', 'me.com', 'icloud.com', 'yahoo.com',
    'outlook.com', 'hotmail.com', 'aol.com', 'live.com', 'msn.com', 'comcast.net',
})

# Visible "General School" section (founder test, gated). School-wide items that
# name no specific kid — either tagged 'Family', or tagged to the SOLE enrollee
# at their school by single_kid_school_keep (claude_parser _KID_KEEP_ALL_USERS)
# — are pulled out of This Week / Coming Up (and actions) and rendered in an
# OPEN, un-boxed "General School" section under a forced Family pill, just above
# the Hidden box. Render-layer only; stored attribution untouched. Partition
# runs AFTER the completeness floor (no double-render). Reconciled with
# COMPACT_SCHOOLWIDE_ALLOWLIST so a user never double-partitions.
GENERAL_SCHOOL_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

# Time-aware MARQUEE selection (founder-gated). The hero headline + subject must
# not LEAD with a today item whose time has already passed — including a
# date-only / all-day event late in the day, which the time-of-day filter can't
# catch (the 2026-05-30 5:03pm "Lucie: Ramapo PLAY Date" regression: a date-only
# event led the digest hours after it happened). Demotes such items from the
# single most-prominent slot ONLY — they still render in the Today section.
_MARQUEE_TIME_AWARE_EMAILS = frozenset({'alixgrosbard@gmail.com'})
# Ramped to ALL users 2026-05-31 (time-aware headline + evening 'Earlier today'
# relocation are selection-only / relocate-not-drop — no item loss, proven in
# review). Frozenset PARKED for one-line rollback: set this flag False to
# re-gate. NOTE: the coherence reviewer is gated SEPARATELY (below) and stays
# founder-only — it is advisory and must not run for all users.
_MARQUEE_TIME_AWARE_ALL_USERS = True
# Local hour after which a DATE-ONLY (all-day) today item no longer leads the
# digest. Matches the brand 'evening' boundary used elsewhere in this file.
_MARQUEE_DATE_ONLY_STALE_HOUR = 17
# Coherence reviewer (#31) stays FOUNDER-ONLY — advisory-only (logs + an
# invisible QA comment), so widening it would just burn model calls and put a
# QA comment in every customer's HTML for zero reader benefit. Kept on its own
# gate so the marquee ramp above does not switch it on.
_COHERENCE_REVIEW_EMAILS = frozenset({'alixgrosbard@gmail.com'})

# Open-rate subject-line lever (#open-rate, 2026-06-13). The legacy v3 subject
# is a constant ("Today from DailyNest"); Gmail threads by subject so a per-day
# date stamp keeps each day in its own thread, but the lead text never names
# what is actually inside. Open rate dropped ~15% and the generic subject is a
# prime suspect. This lever rewrites the subject to LEAD with the single
# highest-priority item plus a count of the rest ("Benny's party today + 1 more
# · Jun 13"). The "+ N more" count is BODY-TRUE — derived from the rows that
# actually survive into the final HTML (post-fold, post-byte-budget-trim), not
# from raw pre-fold buckets — because a specific-but-wrong count is the worst
# possible subject error. When the body truth isn't available the count is
# dropped, never guessed.
#
# RAMPED TO ALL USERS 2026-06-13. SUBJECT_LEAD_ENABLED is the Render-flippable
# fleet kill switch (default ON); flip it to an off-value to disable for everyone
# instantly with no redeploy.
def _subject_lead_enabled(email: str) -> bool:
    """True for ALL users (ramped 2026-06-13) UNLESS the kill switch is flipped
    off. SUBJECT_LEAD_ENABLED is read at call time so a Render env-var flip
    takes effect on the next send with no redeploy. Set it to a falsy string
    ('0'/'false'/'no'/'off') to disable fleet-wide instantly.
    """
    v = (os.environ.get('SUBJECT_LEAD_ENABLED') or '').strip().lower()
    return v not in ('false', '0', 'no', 'off')


# SUBJECT_VOICE (2026-07-06). The "assistant voice" subject-line lever: instead
# of the mechanical "Today: <title> + N more" lead, compose a hand-written
# SENTENCE from a fixed template set (see subject_voice.py), filling slots ONLY
# from a body-truth survivor item. Founder-named 4-account test cohort. Non-
# cohort users are byte-identical to today regardless of the flag.
SUBJECT_VOICE_COHORT = frozenset({
    'alixgrosbard@gmail.com',
    'jpkafenbaum@gmail.com',
    'allisonrothbart@gmail.com',
    'beckykatzdavis@gmail.com',
})


def _subject_voice_enabled(email: str) -> bool:
    """True only for the 4-account cohort AND when the kill switch is not off.

    SUBJECT_VOICE_ENABLED defaults ON for the cohort (founder-approved test);
    set it to an off-value ('0'/'false'/'no'/'off') to disable instantly, read
    at call time so a Render env-var flip takes effect on the next send with no
    redeploy. A non-cohort address always returns False, so those users are
    byte-identical to today no matter the flag."""
    # FLEET as of 2026-07-06 (founder: "voice fleet"). The cohort frozenset is
    # dead-but-parked for rollback; to re-gate, restore the membership check
    # (see git history). Kill switch unchanged.
    v = (os.environ.get('SUBJECT_VOICE_ENABLED') or '').strip().lower()
    return v not in ('false', '0', 'no', 'off')


HERO_HORIZON_COHORT = frozenset({
    'alixgrosbard@gmail.com',
    'jpkafenbaum@gmail.com',
    'allisonrothbart@gmail.com',
    'beckykatzdavis@gmail.com',
})


def _hero_horizon_enabled(email: str) -> bool:
    """COUNTDOWN HERO gate. True only for the 4-account cohort AND when the kill
    switch is not off. HERO_HORIZON_ENABLED defaults ON for the cohort; set it to
    an off-value ('0'/'false'/'no'/'off') to disable instantly, read at call time
    so a Render env-var flip takes effect on the next send with no redeploy. A
    non-cohort address always returns False, so those users are byte-identical to
    today no matter the flag. Same pattern as SUBJECT_VOICE_ENABLED."""
    # FLEET as of 2026-07-06 (founder: "voice fleet"). Cohort frozenset parked
    # for rollback, same convention as SUBJECT_VOICE above.
    v = (os.environ.get('HERO_HORIZON_ENABLED') or '').strip().lower()
    return v not in ('false', '0', 'no', 'off')


def _instruction_cross_dedup_enabled() -> bool:
    """FIX 1 (event<->action instruction dedup). DEFAULT OFF — it can remove
    visible rows, so it validates dark first. Read at call time so a Render
    env-var flip takes effect on the next send with no redeploy. Truthy =
    ('1'/'true'/'yes'/'on'); anything else OFF (byte-identical)."""
    v = (os.environ.get('INSTRUCTION_CROSS_DEDUP') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _cancellation_companion_fold_enabled() -> bool:
    """CLASS 5 (2026-07-10) — fold a companion ACTION into a same-source,
    same/adjacent-day CANCELLATION / schedule-change EVENT so a 'Lesson
    cancelled' event and its 'Confirm attendance...' action render as ONE card
    (the cancellation leads, the action folds as the card's action line, keeping
    its affordances). DEFAULT OFF (it collapses two visible rows to one — vet
    dark), read at call time. Truthy = ('1'/'true'/'yes'/'on'); else OFF
    (byte-identical). This is the SAME-source SAME-kid companion case — distinct
    from the CLASS-3 cross-kid fold guard, which BLOCKS folding two different
    kids' distinct events.

    Anchor: anne.s.bruder's Story Time Chess thread — 'Lesson cancelled' (event,
    Sun Jul 12) + 'Confirm attendance for Sunday July 12th at 10:15' (action)
    rendered as two disconnected same-day rows."""
    v = (os.environ.get('CANCELLATION_COMPANION_FOLD') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# CLASS 5: an event title that is a cancellation / schedule change. Broader than
# the CLASS-4 generic pattern (this one also matches specific-titled changes like
# 'Chess lesson cancelled') — it only needs to CONTAIN a change verb, because the
# fold is gated further by same-source + same-kid + same/adjacent date.
_CANCELLATION_EVENT_RE = re.compile(
    r'\b(?:cancel+ed|cancell+ed|cancell?ing|cancellation|'
    r'rescheduled|reschedul|postponed|moved|relocated|'
    r'schedule\s+change|time\s+change)\b',
    re.IGNORECASE,
)

# CLASS 5 (general): an action task that GENERICALLY references its companion
# event — 'the party', 'the event', 'before class', 'for the lesson', 'the
# game/recital/trip/show'. When the action carries only a generic reference (no
# distinctive token overlap with any candidate event), it may attach ONLY when
# there is a SINGLE event from that source (no ambiguity). With 2+ candidate
# events the distinctive-token match must decide, so a generic-only reference in
# a multi-event newsletter never mis-attaches.
_ACTION_GENERIC_EVENT_REF_RE = re.compile(
    r'\b(?:the|this|that|your|for)\s+'
    r'(?:party|event|celebration|birthday|lesson|class|game|match|'
    r'recital|show|performance|trip|outing|meeting|practice|rehearsal|'
    r'session|tournament|playdate|gathering)\b'
    r'|\bbefore\s+(?:the\s+)?(?:party|event|class|lesson|game|trip|show)\b',
    re.IGNORECASE,
)


def _narrative_grounding_enabled() -> bool:
    """FIX 2 — grounding guard for the AI narrative opening line. DEFAULT OFF.

    The narrative comes from parsed_data['summary'] (parse-time LLM text). A real
    Jul-2026 digest opened "...book Mermaid Inna on GigSalad" while the rendered
    item said "Mermaid Entertainment" (quote from "Sultana Taj") — the opening
    named an entity that contradicts the body. When ON, we veto the summary when
    a multi-word proper noun in it does not appear anywhere in the rendered items.

    Read at call time so a Render env-var flip takes effect on the next send with
    no redeploy. Truthy = ('1'/'true'/'yes'/'on'); anything else = OFF (the guard
    never runs, summary rendered exactly as before). Fail-open at the call site.
    """
    v = (os.environ.get('NARRATIVE_GROUNDING_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _summary_truncation_guard_enabled() -> bool:
    """When ON, strips trailing incomplete sentences from parsed_data['summary']
    before it reaches the preheader and plaintext body. The HTML body already
    guards itself (first-sentence split + terminal-punct check at ~line 14590);
    this covers the two unprotected paths. Root incident: 'making sure Oliver
    has a REAL' visible in Becky's inbox preview (2026-07-11 spot-check).
    DEFAULT OFF. Fail-open: off = byte-identical to before. Read at call time."""
    v = (os.environ.get('SUMMARY_TRUNCATION_GUARD_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _idempotency_key_full_payload_enabled() -> bool:
    """When ON, the Resend idempotency key seed includes hashes of subject_to_send
    and text_to_send in addition to html_to_send. Without this, a non-deterministic
    LLM subject review can produce a different subject while HTML stays identical,
    giving the same key but a different Resend payload — triggering a 409.
    Root incident: meg.murphy07 2026-07-10 (postmortem item d).
    DEFAULT OFF. Fail-open: off = old html-only hash. Read at call time."""
    v = (os.environ.get('IDEMPOTENCY_KEY_FULL_PAYLOAD_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _drop_trailing_incomplete_sentence(text: str) -> str:
    """Return text with any trailing fragment that lacks terminal punctuation removed.

    'Sentence A. Sentence B. Truncated frag' -> 'Sentence A. Sentence B.'
    'Only one truncated fragment'             -> '' (caller should fall back to original)

    A terminator (. ! ? ellipsis) counts only when at end-of-string or followed
    by whitespace — avoids splitting 'Mrs. Smith' or decimal numbers mid-word.
    """
    if not text:
        return ''
    last_end = -1
    for i, ch in enumerate(text):
        if ch in ('.', '!', '?', '…'):
            if i == len(text) - 1 or text[i + 1] in (' ', '\n', '\r', '\t'):
                last_end = i
    if last_end == -1:
        return ''
    return text[:last_end + 1]



def _quiet_summary_coherence_enabled() -> bool:
    """QUIET_SUMMARY_COHERENCE (default OFF). The AI summary is written BEFORE
    the digest-time hide guards run, so on a day where every item ends up
    hidden it narrates things the body just hid (2026-07-11: an 'All quiet'
    digest whose preheader + text part pitched a hidden Vrbo promo as 'one
    low-priority item to keep on your radar'). When ON and the post-filter
    digest is EMPTY, the preheader and the text/plain intro use the quiet line
    instead of the stale summary. Non-empty digests are untouched. Read at
    call time; fail-open at call sites."""
    v = (os.environ.get('QUIET_SUMMARY_COHERENCE') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _narrative_post_filter_grounding_enabled() -> bool:
    """NARRATIVE_POST_FILTER_GROUNDING (default OFF). The NON-empty sibling of
    QUIET_SUMMARY_COHERENCE. The AI summary is written and grounding-checked
    BEFORE the digest-time hide guards run, so on a day where the item the
    summary sold as the highlight gets hidden (judge relevance / family-noise /
    marketing), the intro pitches something the body no longer contains
    (2026-07-11: jpkafenbaum's intro sold 'Bug Safari Week ... on Monday' while
    the body carried no such item — the judge had hidden it after the summary
    was grounded). When ON and the post-filter digest is NON-empty, the pipeline
    clears parsed_data['summary'] whenever a multi-word proper noun in the
    summary survives only in a hidden/dropped item (not in any rendered survivor)
    so the renderer's deterministic fallback takes over. Read at call time;
    fail-open at the call site."""
    v = (os.environ.get('NARRATIVE_POST_FILTER_GROUNDING') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _post_filter_grounding_should_clear(summary, survivor_texts, hidden_texts,
                                        exclude=()) -> bool:
    """Pure decision for NARRATIVE_POST_FILTER_GROUNDING. Return True when the
    summary names a multi-word proper noun that survives ONLY in a hidden item.

    A True result means: some multi-word proper noun in `summary` (kid/parent
    names excluded) appears as a case-insensitive substring of the concatenated
    `hidden_texts` but NOT of the concatenated `survivor_texts` — i.e. the intro
    is selling something the body hid. Text-in / bool-out; the caller decides
    what to do (clear the summary). Fail-open by construction: no proper nouns,
    or an all-grounded summary, returns False. Raises only if a caller passes a
    non-iterable, which the call site wraps in try/except."""
    nouns = _extract_multiword_proper_nouns(summary or '', exclude=exclude)
    if not nouns:
        return False
    surv_hay = ' '.join(survivor_texts or []).lower()
    hidden_hay = ' '.join(hidden_texts or []).lower()
    for n in nouns:
        nl = n.lower()
        if nl in hidden_hay and nl not in surv_hay:
            return True
    return False


QUIET_SUMMARY_LINE = ("All quiet today. We're watching the inbox. You'll "
                      "know the moment something needs you.")


def _digest_is_empty(parsed_data) -> bool:
    """True when the post-filter digest carries no renderable items (the four
    lists the 'found N things' counter uses). Fail-closed to False so an
    error never swaps a real summary for the quiet line."""
    try:
        return not any(parsed_data.get(k) for k in
                       ('events', 'action_items', 'schedule_changes',
                        'items_to_bring'))
    except Exception:
        return False


def _hide_authority_enabled() -> bool:
    """DB hide-state is authoritative at render. DEFAULT OFF.

    When ON, three render paths honor the recoverable-hidden state stored on a
    row (hidden_at set, user_unhidden_at NULL) so an item the Judge/marketing
    filters intentionally hid can never resurface in a rendered digest:
      1. The today-safety-net re-injection SQL adds a hide predicate (a row the
         filters hid is not pulled back in on its event/deadline day).
      2. A defense-in-depth render screen in _v2_render_sorted_rows drops any
         still-hidden item dict that leaked into a bucket (render-skip + log
         only; the row stays recoverable via the Hidden-items footer).
      3. The preheader + subject-lead derive from the POST-filter body-truth
         (survivor set), never a raw pre-filter list, so a body-filtered item
         can't headline the email.

    A row the user explicitly recovered (user_unhidden_at NOT NULL) is always
    kept — the same "user's explicit recovery wins" semantics the durable
    fetches use. Read at call time so a Render env-var flip takes effect on the
    next send with no redeploy. Truthy = ('1'/'true'/'yes'/'on'); anything else
    = OFF, in which case every path is byte-identical to today. Fail-open at
    every call site (an error keeps/shows the item, never raises)."""
    v = (os.environ.get('HIDE_AUTHORITY_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


ASSEMBLY_CONTRACT_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})


def _assembly_contract_mode(email: str = '') -> str:
    """Tri-state gate for the FOUR-SET assembly contract check: 'off' (default,
    byte-identical no-op) | 'observe' (compute + log + alert, never change
    output) | 'enforce' (safe SUBTRACTION on a violation, send always proceeds).

    ASSEMBLY_CONTRACT env is read at call time. DEFAULT (unset / anything not
    'observe'/'enforce') is 'off' for EVERYONE — a true byte-identical no-op, so
    the fleet is untouched until someone deliberately flips the env.
      * 'observe' -> founder-FIRST: 'observe' only for an allowlisted email,
        'off' for everyone else (so flipping observe watches the founder before
        the fleet). Mirrors the CAP_PRIORITY founder-first scoping.
      * 'enforce' -> 'enforce' fleet-wide (an explicit, deliberate opt-in).
    Fail-open to 'off' on any error."""
    try:
        v = (os.environ.get('ASSEMBLY_CONTRACT') or '').strip().lower()
        if v == 'enforce':
            return 'enforce'
        if v == 'observe':
            return ('observe'
                    if (email or '').strip().lower() in ASSEMBLY_CONTRACT_ALLOWLIST
                    else 'off')
        return 'off'
    except Exception:
        return 'off'


def _assembly_item_key(kind: str, item: dict) -> str:
    """Stable identity key for an item across the assembly pipeline. Prefers a
    durable id (matches the durable-judgment identity concept); else a sha1 of
    kind|normalized-title|date10|source_email_id so a rebuilt dict (e.g. the
    today-net re-injection) keys the SAME as its original. Pure; fail-open to ''."""
    try:
        for k in ('_action_id', 'item_id', 'event_id', '_event_id', 'id'):
            v = item.get(k)
            if v:
                return str(v)
        import hashlib as _hl
        title = (item.get('title') or item.get('task') or item.get('item')
                 or item.get('change') or '')
        try:
            from title_utils import strip_trailing_time_ref as _stt  # noqa: F401
            norm = _normalize_contract_title(title)
        except Exception:
            norm = (title or '').strip().lower()
        date = (item.get('date') or item.get('start_time')
                or item.get('deadline') or '')[:10]
        src = (item.get('source_email_id') or item.get('gmail_id') or '')
        raw = f"{kind}|{norm}|{date}|{src}"
        return _hl.sha1(raw.encode('utf-8', 'ignore')).hexdigest()[:12]
    except Exception:
        return ''


def _normalize_contract_title(title: str) -> str:
    """Lowercased, whitespace-collapsed, punctuation-light title for the contract
    key hash. Deterministic + pure."""
    import re as _re_ct
    t = (title or '').strip().lower()
    t = _re_ct.sub(r"[^a-z0-9 ]+", '', t)
    t = _re_ct.sub(r"\s+", ' ', t).strip()
    return t


def _fact_preserving_truncation_enabled() -> bool:
    """FIX 3 — keep the deadline/amount when the actionable-lead description is
    truncated. DEFAULT OFF. A real digest cut "...before 11:00 a.m. Central on…"
    — the 180-char cut amputated the very date the sentence was selected for.
    When ON, the actionable-lead path uses truncate_preserving_fact instead of a
    plain truncate_at_word. Read at call time. OFF = byte-identical to today.
    """
    v = (os.environ.get('FACT_PRESERVING_TRUNCATION') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# Words that are Capitalized in prose but are NOT proper-noun content: calendar
# words + articles. A multi-word run made only of these is not gated.
_GROUNDING_COMMON_WORDS = frozenset({
    'today', 'tomorrow', 'tonight', 'yesterday', 'morning', 'afternoon',
    'evening', 'weekend', 'week', 'monday', 'tuesday', 'wednesday', 'thursday',
    'friday', 'saturday', 'sunday', 'january', 'february', 'march', 'april',
    'may', 'june', 'july', 'august', 'september', 'october', 'november',
    'december', 'the', 'a', 'an', 'this', 'next',
})


def _extract_multiword_proper_nouns(sentence: str, exclude=()) -> list:
    """Return the multi-word (2+) proper nouns in `sentence`.

    A proper noun here is a maximal run of consecutive Capitalized words with
    the calendar/common words (see _GROUNDING_COMMON_WORDS) and any `exclude`
    entries (kid names, the recipient first name) removed. Single-word runs are
    dropped — they are too false-positive-prone to gate on. The sentence-leading
    word is kept only when it sits inside a surviving multi-word run (which is
    exactly "part of a multi-word proper noun"). Pure text-in/list-out.

    Examples:
      "Sultana Taj booked Mermaid Inna on GigSalad." -> ["Sultana Taj",
        "Mermaid Inna"]   (GigSalad is single-word, dropped)
      "Camp Yavneh starts Monday." -> ["Camp Yavneh"]
      "Today is quiet." -> []
    """
    import re as _re_pn
    exclude_lower = {(e or '').strip().lower() for e in exclude if (e or '').strip()}
    words = _re_pn.findall(r"[A-Za-z][A-Za-z'&.\-]*", sentence or '')
    out = []

    def _flush(run):
        sub = []
        for w in run:
            wl = w.lower()
            if wl in _GROUNDING_COMMON_WORDS or wl in exclude_lower:
                if len(sub) >= 2:
                    out.append(' '.join(sub))
                sub = []
            else:
                sub.append(w)
        if len(sub) >= 2:
            out.append(' '.join(sub))

    run = []
    for w in words:
        if w[:1].isupper():
            run.append(w)
        else:
            _flush(run)
            run = []
    _flush(run)
    return out


CAP_PRIORITY_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})


def _cap_priority_enabled(email: str) -> bool:
    """Task #4 (cap-coverage on heavy inboxes) gate. DEFAULT-OFF, founder-first.

    Enabled when EITHER the env var CAP_PRIORITY_ENABLED is a truthy string
    ('1'/'true'/'yes'/'on') OR the user is in CAP_PRIORITY_ALLOWLIST — UNLESS
    CAP_PRIORITY_ENABLED is explicitly a falsy string ('0'/'false'/'no'/'off'),
    which is a hard fleet kill switch that overrides the allowlist. Read at call
    time so a Render env-var flip takes effect on the next send with no redeploy.
    Fail-open to OFF.

    When OFF, all three gated behaviors are byte-identical to today: (1) the
    rest_actions cap stays a plain chronological [:8] slice, (2) the byte-ladder
    keeps its farthest-date-first trim + camp reserve, (3) _v2_overflow_link
    stays '' (the 2026-06-05 retire). The undated 'Ongoing' priority ordering is
    NOT gated by this flag — it uses the generalized key unconditionally because
    it is already live for the founder under todo_surface."""
    v = (os.environ.get('CAP_PRIORITY_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    if v in ('1', 'true', 'yes', 'on'):
        return True
    return (email or '').strip().lower() in CAP_PRIORITY_ALLOWLIST


def _content_quality_fixes_enabled() -> bool:
    """Batch flag for the 2026-07-08 spot-check content-quality fixes. In this
    renderer it gates FIX 3 (org-name prefix canonicalization to the user's
    detected-camp name). DEFAULT OFF, read at call time so a Render env-var flip
    takes effect on the next render with no redeploy. ON only when
    CONTENT_QUALITY_FIXES is a truthy string ('1'/'true'/'yes'/'on'). OFF =
    byte-identical to prior render.

    Note: the duplicate-sentence dedup (FIX 4) is pure-additive-safe (can only
    remove an EXACT repeated sentence) and is NOT gated on this flag."""
    v = (os.environ.get('CONTENT_QUALITY_FIXES') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _generic_title_org_enabled() -> bool:
    """CLASS 4 (2026-07-10) — force the sender/subject org name into a GENERIC
    title (a bare 'Lesson cancelled') EVEN when a kid pill exists, so the row
    tells the parent WHICH program. DEFAULT OFF, read at call time so a Render
    env-var flip takes effect on the next render with no redeploy. ON only when
    GENERIC_TITLE_ORG is a truthy string ('1'/'true'/'yes'/'on'). OFF =
    byte-identical render.

    Anchor: anne.s.bruder's 'Lesson cancelled' (Caroline pill, Sun Jul 12) from a
    Story Time Chess thread — the title gave no WHAT, and the ordinary org-prefix
    path skips a kid-specific row, so the row read as a bare 'Lesson cancelled'."""
    v = (os.environ.get('GENERIC_TITLE_ORG') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# CLASS 4: a title generic enough to carry NO 'what' — a bare status change on an
# unnamed program. Narrow on purpose: a status verb (cancelled/moved/...) applied
# to a generic activity noun (lesson/class/practice/...), <= 4 words, nothing
# else. 'Piano recital cancelled at Carnegie' does NOT match (has 'piano',
# 'recital', 'carnegie' -> specific). Anchored whole-string, case-insensitive.
_GENERIC_STATUS_TITLE_RE = re.compile(
    r'^\s*(?:lesson|class|practice|session|rehearsal|meeting|game|activity)s?\s+'
    r'(?:is\s+|has\s+been\s+|was\s+|are\s+|have\s+been\s+)?'
    r'(?:cancelled|canceled|moved|changed|rescheduled|postponed|'
    r'relocated|updated)\s*$',
    re.IGNORECASE,
)


def _program_prefix_enabled() -> bool:
    """CHANGE 1 — program name in the headline. DEFAULT OFF. Read at call time
    so a Render env-var flip takes effect on the next render with no redeploy.
    ON only when PROGRAM_PREFIX_ENABLED is a truthy string
    ('1'/'true'/'yes'/'on'). When OFF, _v2_prefix_program reproduces the legacy
    camp + promo prefix helpers at the event-row site, so the rollback is a
    byte-identical no-op."""
    v = (os.environ.get('PROGRAM_PREFIX_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _program_prefix_domain_guess_enabled() -> bool:
    """Approach 3 of the program-prefix domain derivation — the HEURISTIC
    single-clean-token fallback (e.g. 'ramaquois.com' -> 'Ramaquois'). DEFAULT
    OFF and gated behind CHANGE 1. This is the only tier that can theoretically
    mangle a run-together multiword domain it fails to recognize, so it ships
    dark: registered-name match (Approach 1) + the curated map (Approach 2) are
    the only domain sources that derive a prefix LIVE. Flip
    PROGRAM_PREFIX_DOMAIN_GUESS_ENABLED on only after reviewing telemetry. Read
    at call time. ON only when BOTH flags are truthy."""
    if not _program_prefix_enabled():
        return False
    v = (os.environ.get('PROGRAM_PREFIX_DOMAIN_GUESS_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _blank_attribution_enabled() -> bool:
    """CHANGE 2 — blank attribution when the kid is unclear. DEFAULT OFF, and
    GATED BEHIND CHANGE 1: the pill-less path needs the program name to be in
    the title, so this is a no-op unless PROGRAM_PREFIX_ENABLED is also on.
    Read at call time. ON only when BOTH flags are truthy."""
    if not _program_prefix_enabled():
        return False
    v = (os.environ.get('BLANK_ATTRIBUTION_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _unknown_pillless_enforced(force: bool = False) -> bool:
    """CHANGE 2b — FINISH THE RULE. When an Unknown/blank item's org is NOT
    already in the title, FORCE the org into the title and render pill-less
    instead of falling back to a 'Family' pill. A pill is a claim: a defensible
    kid name, or nothing. 'Family' survives ONLY for parser-asserted
    family/both, and as the narrow residual when NO org is extractable at all.

    DEFAULT OFF, and GATED BEHIND CHANGE 2 (which is itself behind CHANGE 1):
    this only changes the Unknown/no-program branch of _v2_resolve_pill, which
    only runs when BLANK_ATTRIBUTION is on. Read at call time.

    `force=True` (admin preview only — &force_unknown_pillless=1 on the
    key-gated send-digest route) turns it ON for one render without a prod
    env-var flip; it still requires BLANK_ATTRIBUTION to be on to have any
    effect. ON only when both prerequisite flags are on AND (force OR the env
    var is truthy)."""
    if not _blank_attribution_enabled():
        return False
    if force:
        return True
    v = (os.environ.get('UNKNOWN_PILLLESS_ENFORCED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _pill_evidence_bar_enabled() -> bool:
    """PILL_EVIDENCE_BAR — a pill is a claim requiring evidence (founder policy
    2026-07-08). When ON, an item whose attribution_evidence is 'inferred' (a
    guess: sender/keyword/grade prior, or a name the email never states) is
    demoted to the SAME pill-less + org-forced-title path the Unknown branch
    uses. Items with grounded evidence (named_in_source / single_kid_household /
    enrolled_program / user_binding) keep their pill. Rows with NULL evidence
    (legacy, parsed before this shipped) are grandfathered — rendered unchanged —
    so the bar only reshapes NEWLY-parsed items and quality converges as mail
    flows.

    DEFAULT OFF, and GATED BEHIND CHANGE 2b (UNKNOWN_PILLLESS_ENFORCED): the
    demotion reuses that branch's org-force machinery, so it's a no-op unless
    the finish-the-rule path is also live. Read at call time — a Render env flip
    needs no redeploy. ON only when the prerequisite is on AND the env var is
    truthy. When OFF, the resolver still SHADOW-COUNTS would-be demotions so the
    flip's blast radius is measurable from a day of data before flipping."""
    if not _unknown_pillless_enforced():
        return False
    v = (os.environ.get('PILL_EVIDENCE_BAR') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# Deterministic title cleanup, applied at render time by
# DigestSender._v2_sanitize_title to event titles + action tasks. Fixes
# mechanical garbage that the parser passes through verbatim.
_TITLE_ADDRESS_RE = re.compile(
    r',\s*\d{1,6}\s+[A-Za-z0-9.\'\- ]+?,\s*[A-Za-z.\'\- ]+,\s*(?:[A-Z]{2}|[A-Z][a-z]+)\s+\d{5}(?:-\d{4})?'
)
_TITLE_MARKETING_SUFFIX_RE = re.compile(r'\s+(?:EVENT|PERK|SALE|OFFER|DEAL)\s*$')
# Trailing reschedule / meta-date noise the parser bakes into a title when it
# extracts from a follow-up email (e.g. "Give cards to teachers (1J) - alternate
# date"). The real date renders in its own row, so this suffix is pure noise.
# Anchored to the END only; conservative; never strips event content.
_TITLE_RESCHEDULE_SUFFIX_RE = re.compile(
    r'\s*[\-–(]\s*'
    r'(?:(?:alternate|alt|new|revised|updated|changed|moved|rescheduled)\s+date'
    r'|date\s+(?:change|changed|update|updated|tbd)'
    r'|rescheduled)'
    r'\)?\s*$',
    re.IGNORECASE,
)
# House rule: no emojis in customer-facing body copy. Subject-line emoji
# ("Classes for 9 Months & Up This Summer! 😎") flow into titles verbatim;
# stripped inside _v2_sanitize_title so every rendered title is covered.
# Ranges: pictographs/emoticons/transport (U+1F000-1FAFF), misc symbols +
# dingbats (U+2600-27BF), supplemental arrows/stars (U+2B00-2BFF), regional
# indicator flags, variation selector-16 + ZWJ joiners.
_EMOJI_RE = re.compile(
    '[\U0001F000-\U0001FAFF'
    '\u2600-\u27BF'
    '\u2B00-\u2BFF'
    '\U0001F1E6-\U0001F1FF'
    '\uFE0F\u200D]'
)
# CLASS 6 (2026-07-10): raw URLs baked into a title/task by the parser render
# clipped mid-URL ("Fill out waiver form before the party at https://roller.app/
# s/..."). The link is preserved in the source ("See email" carries it), so a
# title never needs the URL. Two-stage strip at the sanitize chokepoint:
#   (1) a trailing " at/via/here[:] <url>" fragment (the connective + the URL),
#   (2) any residual bare http(s)/www token anywhere.
# Rides CONTENT_QUALITY_FIXES. Conservative: only strips when a URL token is
# present; a title with no URL is byte-identical.
_TITLE_URL_TRAILING_RE = re.compile(
    r'\s+(?:at|via|here|link|url|register|rsvp|sign\s*up|details?)\s*[:\-]?\s*'
    r'(?:https?:\S*|www\.\S*|\S*//\S*)\s*$',
    re.IGNORECASE,
)
_TITLE_BARE_URL_RE = re.compile(
    r'\s*(?:\(\s*)?(?:https?://\S+|www\.\S+|\b\S+://\S+)\s*\)?',
    re.IGNORECASE,
)


def _strip_urls_from_title(title: str) -> str:
    """Remove raw URLs (and their leading 'at/via/here:' connective) from a
    title/task. Two passes: the trailing connective+URL fragment first, then any
    residual bare URL token. If stripping would empty the title, the pre-URL
    clause is kept (never returns ''). No URL present -> unchanged. Deterministic
    + fail-open (returns the original on any error)."""
    try:
        t = title or ''
        if not t:
            return title
        # Fast path: nothing that looks like a URL -> unchanged (byte-identical).
        low = t.lower()
        if ('http' not in low and 'www.' not in low and '://' not in low):
            return title
        stripped = _TITLE_URL_TRAILING_RE.sub('', t)
        stripped = _TITLE_BARE_URL_RE.sub(' ', stripped)
        # Tidy dangling connectives/punct left behind ("... party at" -> "... party").
        stripped = re.sub(
            r'\s+(?:at|via|here|link|url|to|from|on|:|-|\u2013)\s*$', '',
            stripped, flags=re.IGNORECASE)
        stripped = re.sub(r'\s{2,}', ' ', stripped).strip(' :;,-\u2013').strip()
        return stripped or title  # never empty a title
    except Exception:
        return title
# Promo-cue tokens for the org-prefix rule (_v2_org_prefix_promo_title):
# a generic promotional subject line pitching a program/offer. Deliberately
# narrow — school operational titles ("Field day", "Early dismissal") must
# never match.
_TITLE_PROMO_CUE_RE = re.compile(
    r'\b(?:class(?:es)?|enroll(?:ment)?|registration|register'
    r'|sign[\s-]?up|sale|%\s*off|free\s+(?:trial|class|week)'
    r'|open\s+house|now\s+open|spots?\s+(?:open|available|left)'
    r'|months?\s*&\s*up|ages?\s+\d)\b',
    re.IGNORECASE,
)

# ---- General same-source same-day fold (2026-06-12) -------------------------
# ONE email that yields a pile of same-day rows renders as ONE parent row.
# Threshold: below this, rows are fine standing alone. The safety gate's
# unfolded_source MAJOR fires at 6 — 3 here keeps every foldable bucket well
# under it.
# 2026-06-14 (harm-reduction soak): lowered 4 -> 3. A 2-3 row pile from one
# email was skipping the fold and rendering as separate rows — the most common
# visible eyesore — yet sat below the gate's 6-row alert, so it was invisible.
# The fold never drops data (one-thing collapses to a parent + sub-lines;
# distinct events GROUP under a banner with every full row preserved), so a
# lower floor only tightens the "one email = one visual unit" guarantee.
SAME_SOURCE_FOLD_MIN = 3

# "Re:/Fwd:" reply prefixes on a subject reused as a fold-parent title.
_FOLD_SUBJECT_PREFIX_RE = re.compile(r'^\s*(?:(?:re|fwd?|fw)\s*:\s*)+', re.I)
_FOLD_SUBJECT_MAX_LEN = 70

# Subjects made ONLY of these words say nothing about WHAT the email is
# ("Weekly Update", "Reminder", "This Week's News") — the sender org's name
# gets prefixed so the fold-parent row still tells the parent who it's from.
_FOLD_GENERIC_SUBJECT_WORDS = frozenset({
    'reminder', 'reminders', 'update', 'updates', 'updated', 'newsletter',
    'newsletters', 'news', 'notes', 'note', 'announcement', 'announcements',
    'important', 'info', 'information', 'weekly', 'daily', 'monthly',
    'this', 'week', 'weeks', 'weekend', 'today', 'tomorrow', 'upcoming',
    'the', 'a', 'an', 'for', 'of', 'and', 'in', 'on', 'at', 'to', 'from',
    'your', 'our', 'you', 'all', 's', 'happening', 'whats', 'what',
    'hello', 'hi', 'hey', 'digest', 'bulletin', 'recap', 'edition',
    'issue', 'vol', 'volume', 'events', 'event', 'calendar', 'schedule',
    'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday',
    'sunday', 'january', 'february', 'march', 'april', 'may', 'june',
    'july', 'august', 'september', 'october', 'november', 'december',
    'families', 'family', 'parents', 'parent', '2025', '2026', '2027',
})


def _clean_fold_subject(subject, max_len: int = _FOLD_SUBJECT_MAX_LEN) -> str:
    """An email subject -> a presentable fold-parent row title: entities
    decoded, emoji stripped (house rule), dashes softened (house rule),
    Re:/Fwd: prefixes dropped, whitespace collapsed, word-boundary
    truncated around `max_len`."""
    s = _unescape_entities(subject)
    s = _EMOJI_RE.sub('', s)
    s = _soften_dashes(s) or ''
    s = _FOLD_SUBJECT_PREFIX_RE.sub('', s)
    s = re.sub(r'\s{2,}', ' ', s).strip().strip(' .,;:-')
    if len(s) > max_len:
        cut = s[:max_len + 1]
        sp = cut.rfind(' ')
        s = (cut[:sp] if sp > 0 else s[:max_len]).rstrip(' .,;:-') + '...'
    return s


def _fold_subject_is_generic(subject) -> bool:
    """True when a (cleaned) subject carries no distinctive word — every
    token is boilerplate ('Weekly Update', 'Reminder'). Empty counts as
    generic so callers fall through to the org/count title."""
    words = re.findall(r'[a-z0-9]+', (subject or '').lower())
    if not words:
        return True
    return all(w in _FOLD_GENERIC_SUBJECT_WORDS for w in words)


def fold_source_marker(source_id, date) -> str:
    """Deterministic per-(source email, day) token stamped as a data
    attribute on a folded parent row's sub-line block. The pre-send safety
    gate's `unfolded_source` check recomputes it from parsed_data and treats
    its presence in the rendered HTML as proof the same-source same-day pile
    rendered FOLDED (one parent + sub-lines), not as an explosion.
    Mirrored import-free in digest_safety_gate._fold_marker (the gate stays
    dependency-light); drift is guarded by
    tests/test_same_source_day_fold.py::test_fold_marker_matches_gate_mirror."""
    import hashlib as _hl
    return ('dn-fold:'
            + _hl.sha1(str(source_id or '').encode('utf-8')).hexdigest()[:12]
            + ':' + str(date or '')[:10])


def row_src_token(source_id, date) -> str:
    """Per-(source email, day) token for the PER-ROW `data-dn-src` tag the
    residual fold-net reads (leak path c, 2026-06-16). DISTINCT prefix from
    fold_source_marker on purpose: the safety gate substring-matches the
    'dn-fold:' marker to decide a pile rendered folded, so a per-row tag must
    NOT carry that token or every tagged row would falsely satisfy the gate.
    Same hash+day as the fold marker so the net can pair a pile's row tags with
    its fold marker, just under a different ('dn-src:') namespace."""
    import hashlib as _hl
    return ('dn-src:'
            + _hl.sha1(str(source_id or '').encode('utf-8')).hexdigest()[:12]
            + ':' + str(date or '')[:10])


class DigestSender:
    def __init__(self, gmail_client, base_url: str, database: Database, user_id: str = None):
        self.gmail = gmail_client  # Still used for calendar events, not for sending
        self.base_url = base_url.rstrip('/')
        self.db = database
        self.user_id = user_id
        # Cache user email + Fix-It allowlist membership once at init so
        # the per-row affordance render doesn't have to round-trip the DB
        # for every event/action.
        self._cached_user_email = None
        self._fix_it_enabled = self._compute_fix_it_enabled()
        # "Needs you" block gate. _compute_fix_it_enabled (above) already
        # populated self._cached_user_email, so reuse it — no extra DB hit.
        self._needs_you_enabled = (
            NEEDS_YOU_ENABLED
            and (self._cached_user_email or '') in NEEDS_YOU_ALLOWLIST
        )
        # Survey card paused 2026-05-06. The 'recap cadence' question
        # was sizing demand for a Saturday-only recap that has since
        # been renamed to a content-triggered magazine block — the
        # original premise no longer maps to a live product decision.
        # Mock/preview endpoints in web_server.py still set this to
        # True explicitly; that's redundant now but harmless. Flip
        # back to False (or remove) when there's a new question to ask.
        self._v2_skip_survey_card = True
        # A/B render variant. 'prod' (default) = exactly the deployed
        # behavior (byte-identical — the scheduler and every normal caller
        # leave this unset). 'new' = adds the This Week / Coming Up section
        # rename. 'old' = the pre-overhaul baseline (no grounded context
        # subtitle, no completeness floor, old section labels). Only the
        # /admin/send-digest A/B path ever sets this to 'new' or 'old'.
        self._render_variant = 'prod'
        # Optional subject prefix for A/B sends ("NEW version · " etc).
        # Empty by default so prod subjects stay unchanged.
        self._subject_prefix = ''
        # Tier-4 emergency COMPACT render flag (2026-06-12). False for every
        # normal render — set ONLY by _v2_compact_rerender_if_needed for the
        # one extra assembly pass when tiers 1-3 of the byte budget couldn't
        # get a near-term whale under 95KB. Row renderers consult it to drop
        # why/description lines and cap fold sub-lines; nothing else changes,
        # and no row is ever removed.
        self._v2_compact_mode = False
        # Tier-5 emergency HARD-FIT render flag (2026-06-13). False for every
        # normal render — set ONLY by _v2_hard_fit_rerender_if_needed for the
        # one extra assembly pass when tier 4 (compact) STILL ships a
        # near-term whale past Gmail's clip (the jessanfang 110,919-byte
        # shape: ~30 today/tomorrow rows whose 5-link affordance cluster
        # floors compact at ~3KB/row). When set, the row renderers DROP the
        # inline +Calendar/Edit/Dismiss/Who's-got-it cluster and keep ONLY
        # the single signed See email link per row (~3KB/row saved). Hard-fit
        # implies compact (descriptions + sub-line stacks already dropped).
        # No row is ever removed by the affordance strip; if even that isn't
        # enough, the recursive render's own tiers 1-3 collapse far-future
        # rows under a signpost (today/tomorrow always kept).
        self._v2_hard_fit_mode = False

    def _compute_fix_it_enabled(self) -> bool:
        """Edit affordance is now live for every user (the 3-account
        allowlist test was retired 2026-05-07). We still cache user_email
        here for downstream paths that consult it. Always returns True if
        we have a user context."""
        if not self.user_id or not self.db:
            return False
        try:
            user = self.db.get_user(self.user_id) or {}
            email = (user.get('email') or '').strip().lower()
            self._cached_user_email = email
            return True
        except Exception:
            return True

    def generate_and_send(self, to_emails, parsed_data: Dict[str, Any],
                          email_count: int, dry_run: bool = False):
        if isinstance(to_emails, str):
            to_emails = [to_emails]

        # JUDGE SHADOW (Track A4, default-OFF). Logs what the judge WOULD
        # show/hide/relabel for this digest, in a daemon thread, without touching
        # the customer's output. Staged integration seam for the eventual flip; the
        # reviewable evidence comes from /admin/judge/dry-run-live. Fail-open.
        try:
            from judge_shadow import maybe_run_judge_shadow
            maybe_run_judge_shadow(self.db, self.user_id, parsed_data)
        except Exception as _js_e:
            print(f"[judge-shadow] hook skipped (non-fatal): {_js_e}")

        # V2 layout — rolled out to all customers on May 1, 2026 after the
        # founder's morning digest validation. Fall-through inside
        # _generate_html still safely reverts to v1 if v2 raises.
        self._use_v2_layout = True

        # SUNDAY LOOKAHEAD is now a SUBTLE LAYER on top of the normal
        # daily digest, not a separate renderer. Same v2 daily layout,
        # same affordances (kid pills, Dismiss, Who's got it?, source
        # links). Sunday-specific touches: an eyebrow modifier showing
        # "WEEK AHEAD", a Sunday-flavored subject, and (one-shot today)
        # an apology block for users who got the retired 6 PM Week Ahead.
        # The flag is read by _generate_html_v2 + _generate_subject_v2.
        self._is_sunday_send = self._should_render_sunday_lookahead(parsed_data)

        # Base render — uses the account holder's first name. Sent to the
        # account holder, used as fallback for recipients without a saved
        # name, and logged to digest_history (the founder dashboard view).
        self._recipient_first_name_override = None
        base_html = self._generate_html(parsed_data, email_count)
        base_text = self._generate_text(parsed_data, email_count)
        base_subject = self._generate_subject(parsed_data)

        # Advisory coherence review (founder-gated, fail-open, no-op otherwise).
        # Logs '[coherence] WARN ...' and appends a founder-only HTML COMMENT
        # (invisible to readers; visible in 'view source' / via
        # /admin/last-digest-html) so we can observe what it flags during
        # validation. Never mutates the digest content.
        try:
            _coherence_comment = self._v2_coherence_review(base_subject)
            if _coherence_comment and isinstance(base_html, str):
                base_html = base_html + _coherence_comment
        except Exception as _ce:
            print(f"[coherence] wiring skipped (non-fatal): {_ce}")

        # DIGEST EDITOR — SURFACE application point (the second of the editor's
        # two application points; the row verdicts already applied inside
        # _generate_html_v2). The editor's ONE model call earlier returned surface
        # verdicts (subject/opener ok|rewrite_fallback, preheader ok|replace)
        # stashed on self; apply them now that the subject + HTML are composed.
        # The replacement copy is deterministic (never model-authored). Runs
        # BEFORE the assembly contract check so the contract still validates the
        # FINAL, post-editor surfaces. Shadow mode never mutates here. Fail-open.
        try:
            base_subject, base_html = self._apply_editor_surface_verdicts(
                base_subject, base_html)
        except Exception as _esv_err:
            print(f"[editor] surface wiring skipped (non-fatal): {_esv_err}")

        # Map recipient email → first name for per-recipient personalization.
        # The account holder is NOT in digest_recipients (they're in users),
        # so they always fall through to the base render with their own name.
        recipient_name_by_email = {}
        # Map recipient email → digest_recipients row id, so the per-recipient
        # send below can hand a co-parent a WORKING self-serve unsubscribe. The
        # List-Unsubscribe header used to point at /settings for everyone —
        # useless to a recipient with no account. The account holder is never in
        # this map (they're in users), so they keep the /settings unsubscribe.
        recipient_id_by_email = {}
        try:
            for r in (self.db.get_user_recipients(self.user_id) or []):
                em = (r.get('email') or '').strip().lower()
                nm = (r.get('name') or '').strip()
                if em and nm:
                    recipient_name_by_email[em] = nm.split()[0]
                if em and r.get('id'):
                    recipient_id_by_email[em] = r['id']
        except Exception as e:
            print(f"[digest] Could not load recipient name map: {e}")

        # DRY-RUN: render-only inspection (admin /render-digest). Returns the
        # assembled HTML with NO send, NO digest_history write, NO other
        # side-effect — so we can see a user's CURRENT digest without emailing
        # them. Comes after base_html is fully built (incl. the coherence
        # comment) but before the send loop.
        if dry_run:
            return {'html': base_html, 'text': base_text,
                    'subject': base_subject, 'bytes': len(base_html or '')}

        # PRE-SEND SUBJECT + HEADLINE REVIEW (radar_critic, 2026-06-13).
        # Founder directive: "ensure review of subject line and headline for
        # now." A SHORT AI call checks the two most-visible strings against
        # the real top items (accuracy, stale relative words, garble, em-dash,
        # misleading). Founder/preview-gated (CRITIC_SUBJECT_REVIEW_ENABLED
        # kill switch). Consistent with the loosened win-back gate: a flagged
        # subject/headline SENDS but alerts the founder; when a high-confidence
        # corrected SUBJECT exists it is applied before send (a bad subject
        # kills opens). Fully fail-open: any error ships the original.
        try:
            base_subject = self._review_subject_headline(base_subject, base_html,
                                                         parsed_data)
        except Exception as _shr_err:
            print(f"[subject-review] wiring skipped (non-fatal): {_shr_err}")

        # PRE-SEND DETERMINISTIC AUTO-FIX (presend-quality system, 2026-06-19).
        # Repair the safe, can't-make-it-worse class (em-dash -> house separator,
        # double-escaped entity, mid-word truncation, exact dup row) on the FINAL
        # render BEFORE the gate re-checks it, so a fixable finding never holds or
        # alerts. Deterministic only (never semantic/AI). Per-user flag (default
        # OFF; PRESEND_AUTOFIX_ENABLED + allowlist). Fully fail-open. Each fix is
        # logged as a quality event for the daily 'digest health' trend.
        try:
            import digest_autofix as _af
            _uemail = getattr(self, '_cached_user_email', '') or ''
            if not _uemail and self.db:
                _uemail = (self.db.get_user(self.user_id) or {}).get('email') or ''
            if _af.enabled(_uemail):
                _fixed_html, _applied = _af.apply_autofixes(base_html)
                if _applied:
                    base_html = _fixed_html
                    for _fx in _applied:
                        self.db.log_quality_event(
                            user_id=self.user_id, user_email=_uemail,
                            kind='auto_fixed', detail=_fx.get('fix'))
                    print(f"[autofix] user {self.user_id}: "
                          + ', '.join(_fx['fix'] for _fx in _applied))
        except Exception as _af_err:
            print(f"[autofix] skipped (non-fatal): {_af_err}")

        # FOUR-SET ASSEMBLY CONTRACT (ASSEMBLY_CONTRACT, default OFF). Cross-check
        # the four sets recorded during assembly and, in enforce mode, safely
        # SUBTRACT a contract-violating row / swap a violating surface BEFORE the
        # gate re-checks. observe logs + alerts only. off = byte-identical no-op.
        # Fully fail-open: any error ships the original html + subject.
        try:
            base_html, base_subject = self._assembly_contract_check(
                base_html, base_subject, base_text, parsed_data)
        except Exception as _contract_err:
            print(f"[contract] check skipped (non-fatal): {_contract_err}")

        # PRE-SEND SAFETY GATE (digest_safety_gate.py, 2026-06-11).
        # Deterministic-only checks on the final base render; on a narrow
        # CATASTROPHIC verdict the digest is HELD (persisted + founder
        # alerted with one-click release) instead of sent. Founder/preview
        # accounts are never held. Fail-open: any gate crash logs
        # '[safety-gate] skipped (non-fatal)' and the send proceeds.
        # Kill switch: DIGEST_SAFETY_GATE_ENABLED=0 (read at call time).
        try:
            import digest_safety_gate as _dsg
            # The render horizon date (today + DIGEST_RENDER_HORIZON_DAYS in the
            # recipient's local TZ) — derived the SAME way _v2_bucket_items
            # computes _horizon_30 so the gate and the renderer agree on which
            # dates were never candidates to render. A pile dated beyond this
            # renders zero rows by design; the gate skips it instead of falling
            # back to the raw data count (hold 92). Fail-soft to None.
            try:
                from datetime import timedelta as _gh_td
                _gate_horizon_date = (
                    self._v2_now_local()
                    + _gh_td(days=DIGEST_RENDER_HORIZON_DAYS)
                ).strftime('%Y-%m-%d')
            except Exception:
                _gate_horizon_date = None
            _gate_verdict = _dsg.evaluate_and_act(
                db=self.db,
                user_id=self.user_id,
                html=base_html,
                text_body=base_text,
                # Stamp the subject here so a released hold threads like a
                # normal day's digest.
                subject=self._thread_unique_subject(base_subject),
                parsed_data=parsed_data,
                recipients=list(to_emails),
                base_url=self.base_url,
                render_horizon_date=_gate_horizon_date,
                # Body-true operational row count (post-fold, post-trim) so the
                # gate's subject_count_mismatch ALERT can reconcile the
                # subject's "+N more" against the body it was derived from.
                rendered_op_row_count=getattr(
                    self, '_v2_rendered_op_row_count', 0),
                rendered_count_available=bool(getattr(
                    self, '_v2_rendered_count_available', False)),
            )
            if (_gate_verdict or {}).get('action') == 'hold':
                print(f"[safety-gate] digest HELD for user {self.user_id} "
                      f"(hold_id={(_gate_verdict or {}).get('hold_id')}) — "
                      "send skipped, founder alerted")
                # True (not an error): the pipeline treats this run as
                # complete so catch-up logic doesn't re-fire; the hold record
                # + founder alert + 2h auto-rerun are the recovery surface.
                return True
        except Exception as _gate_err:
            print(f"[safety-gate] skipped (non-fatal): {_gate_err}")

        from email_service import send_email as sendgrid_send

        send_count = 0
        last_error = None
        # Per-recipient outcome tracking. A household digest fans out to every
        # member + co-parent; before this, a single recipient's send failure
        # was swallowed by `continue` below and — as long as the PRIMARY got
        # the email — the whole job still reported success, so a paid partner
        # could go dark for days invisibly (the karina.rousou 2026-06-23 P0).
        # The caller (run_digest_for_household) reads these to alert on a
        # member whose send failed while others succeeded.
        sent_recipients = []
        failed_recipients = []
        for recipient_email in to_emails:
            override = recipient_name_by_email.get(
                (recipient_email or '').strip().lower()
            )
            if override:
                # Re-render this recipient's view with their own name.
                # Caches that are tied to user (TZ, daily-headline closer
                # rotation) are NOT invalidated — those should stay
                # consistent across all recipients of the same digest.
                self._recipient_first_name_override = override
                try:
                    html_to_send = self._generate_html(parsed_data, email_count)
                    text_to_send = self._generate_text(parsed_data, email_count)
                    subject_to_send = self._generate_subject(parsed_data)
                except Exception as render_err:
                    # Per-recipient render failure should not block the
                    # send. Fall back to the base render so this recipient
                    # at least gets the digest with the account holder's
                    # name (current behavior pre-personalization).
                    print(
                        f"[digest] Per-recipient render failed for "
                        f"{recipient_email} (override={override!r}): "
                        f"{render_err} — falling back to base render"
                    )
                    html_to_send = base_html
                    text_to_send = base_text
                    subject_to_send = base_subject
                finally:
                    self._recipient_first_name_override = None
            else:
                html_to_send = base_html
                text_to_send = base_text
                subject_to_send = base_subject

            # Per-day date stamp so each digest starts its OWN Gmail thread
            # instead of piling into one ever-growing conversation. Covers
            # every subject path (v3 states, Saturday recap, Sunday, legacy).
            subject_to_send = self._thread_unique_subject(subject_to_send)
            # A/B label prefix (empty for prod → unchanged). Sits at the front
            # of the subject so the recipient can tell the two comparison
            # emails apart, and Gmail keeps them in separate threads.
            _ab_prefix = getattr(self, '_subject_prefix', '') or ''
            if _ab_prefix:
                subject_to_send = _ab_prefix + subject_to_send

            # One-off exact subject override (e.g. a correction re-send). Applied
            # LAST and bypasses the thread-unique date stamp so the recipient sees
            # the precise wording. Founder-triggered only.
            _subj_override = getattr(self, '_subject_override', None)
            if _subj_override:
                subject_to_send = _subj_override

            # Idempotency key: deterministic hash of user + day + recipient
            # + trigger_source + BODY HASH. The body hash is critical —
            # without it, two concurrent paths (e.g. billing_success'
            # send_first thread racing with the scheduled cron job) would
            # build the same seed but render different Claude-generated
            # bodies, and Resend rejects the second with HTTP 409
            # invalid_idempotent_request. With the body hash included, true
            # network-level retries (same rendered body, same key) still
            # dedupe correctly, but rerenders with new content get a fresh
            # key and proceed. Backstory: May 7 2026, Blake Z + Jenna W's
            # first digests both triggered 409s when send_first raced
            # with the scheduler.
            try:
                import hashlib as _hashlib
                trigger_source = getattr(self, '_trigger_source', None) or 'scheduled'
                ymd_local = self._v2_now_local().strftime('%Y-%m-%d')  # user-tz anchor (defect 1)
                body_hash = _hashlib.sha256(
                    (html_to_send or '').encode('utf-8', errors='ignore')
                ).hexdigest()[:16]
                if _idempotency_key_full_payload_enabled():
                    subj_hash = _hashlib.sha256(
                        (subject_to_send or '').encode('utf-8', errors='ignore')
                    ).hexdigest()[:8]
                    text_hash = _hashlib.sha256(
                        (text_to_send or '').encode('utf-8', errors='ignore')
                    ).hexdigest()[:8]
                    idem_seed = (
                        f"{self.user_id or 'unknown'}|{ymd_local}|"
                        f"{recipient_email.lower()}|{trigger_source}|"
                        f"{body_hash}|{subj_hash}|{text_hash}"
                    )
                else:
                    idem_seed = f"{self.user_id or 'unknown'}|{ymd_local}|{recipient_email.lower()}|{trigger_source}|{body_hash}"
                idem_key = 'dn-' + _hashlib.sha256(idem_seed.encode('utf-8')).hexdigest()[:32]
            except Exception:
                idem_key = None

            # Greppable prod truth for the Gmail-clip self-check: the EXACT
            # byte size of the HTML handed to email_service, per recipient.
            # 'over_clip=1' marks a send the final byte budget could not get
            # under Gmail's ~102KB threshold (or a path that bypassed it,
            # e.g. the v1 fallback render).
            try:
                _sent_bytes = len((html_to_send or '').encode('utf-8'))
                print(f"[digest-bytes] "
                      f"user={self._cached_user_email or self.user_id} "
                      f"bytes={_sent_bytes} to={recipient_email}"
                      f"{' over_clip=1' if _sent_bytes > 102000 else ''}")
            except Exception:
                pass

            # Per-recipient List-Unsubscribe: a co-parent/nanny (in
            # recipient_id_by_email) gets a WORKING token link that deactivates
            # their own recipient row; the account holder keeps /settings. This
            # is what makes Gmail's native "Unsubscribe" button actually work
            # for a recipient — before, it pointed at a login page they can't use.
            _unsub_target = 'https://dailynest.io/settings'
            try:
                _rid = recipient_id_by_email.get(
                    (recipient_email or '').strip().lower())
                if _rid:
                    from email_service import signed_recipient_unsubscribe_url
                    _ru = signed_recipient_unsubscribe_url(_rid, self.base_url)
                    if _ru:
                        _unsub_target = _ru
            except Exception as _unsub_err:
                print(f"[digest] recipient unsub-url skipped (non-fatal): "
                      f"{_unsub_err}")
            try:
                resend_response = sendgrid_send(
                    to=recipient_email,
                    subject=subject_to_send,
                    html_body=html_to_send,
                    text_body=text_to_send,
                    extra_headers={
                        'List-Unsubscribe': f'<{_unsub_target}>',
                        'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                    },
                    idempotency_key=idem_key,
                )
                # Capture the Resend message_id for the FIRST recipient
                # (account holder) — that's the one we link to the
                # digest_history row for open-rate webhook reconciliation.
                # Co-recipients (co-parents, sitters) can get their own
                # opens tracked via recipient_email matching when the
                # webhook fires; precise message_id linking only matters
                # for the primary digest.
                if send_count == 0 and isinstance(resend_response, dict):
                    primary_resend_id = resend_response.get('id') or None
                    if primary_resend_id:
                        # Stash for log_digest below.
                        primary_resend_id_to_log = primary_resend_id
                send_count += 1
                sent_recipients.append(recipient_email)
            except Exception as e:
                last_error = e
                failed_recipients.append(recipient_email)
                # Greppable prod truth: a SPECIFIC recipient's send failed even
                # though the job may still succeed overall (another recipient
                # got it). run_digest_for_household reads failed_recipients and
                # alerts the founder when the failed one is a paying member.
                print(f"[digest-recipient-fail] user={self.user_id} "
                      f"to={recipient_email} err={e}")
                import traceback
                traceback.print_exc()
                continue

        # Expose per-recipient outcomes for the household runner's member-dark
        # detector. Set even on the all-failed path below (caller may inspect
        # before the raise propagates).
        self._recipient_send_ok = sent_recipients
        self._recipient_send_failures = failed_recipients

        if send_count == 0:
            error_detail = f": {last_error}" if last_error else ""
            raise RuntimeError(f"Failed to send digest email to any recipient ({to_emails}){error_detail}")

        items_count = (
            len(parsed_data.get('events', [])) +
            len(parsed_data.get('action_items', [])) +
            len(parsed_data.get('schedule_changes', [])) +
            len(parsed_data.get('items_to_bring', []))
        )
        # Log the base (account-holder) render — that's what the founder
        # dashboard shows when the user clicks into a past digest.
        # digest_state is captured for open-rate slicing (v3+ users
        # carry a label; legacy users get NULL).
        # resend_message_id threads webhook events (opens/bounces/
        # complaints) back to this row — best-effort, NULL when the
        # send response didn't include an id.
        self.db.log_digest(
            email_count, items_count, base_html,
            user_id=self.user_id,
            digest_state=getattr(self, '_v2_digest_state', None),
            resend_message_id=locals().get('primary_resend_id_to_log'),
        )
        return True


    def _generate_subject(self, parsed_data: Dict) -> str:
        if getattr(self, '_use_v2_layout', False):
            try:
                return self._generate_subject_v2(parsed_data)
            except Exception as e:
                print(f"[digest v2] Subject error, falling back to v1: {e}")
        today = self._v2_now_local().strftime('%b %-d')  # user-tz anchor (defect 1)
        schedule_changes = len(parsed_data.get('schedule_changes', []))
        high_urgency = sum(
            1 for item in parsed_data.get('action_items', [])
            if item.get('urgency') == 'high'
        )

        if schedule_changes > 0:
            return f"DailyNest | {today} | {schedule_changes} Schedule Change(s)"
        elif high_urgency > 0:
            return f"DailyNest | {today} | {high_urgency} Urgent Action(s)"
        else:
            events = len(parsed_data.get('events', []))
            actions = len(parsed_data.get('action_items', []))
            if events or actions:
                parts = []
                if events:
                    parts.append(f"{events} event{'s' if events != 1 else ''}")
                if actions:
                    parts.append(f"{actions} action{'s' if actions != 1 else ''}")
                return f"DailyNest | {today} | {', '.join(parts)}"
            else:
                return f"DailyNest | {today} | All quiet"

    def _thread_unique_subject(self, subject: str, stamp: str = None) -> str:
        """Keep each day's digest in its OWN email thread.

        Gmail threads messages by SUBJECT (not just References/In-Reply-To
        headers), so a constant subject collapses every daily digest into one
        ever-growing conversation. The v3 subjects are constant day-to-day
        ("Today from DailyNest", "Tomorrow from DailyNest"), which is exactly
        why digests kept landing in an old thread. Appending a per-day date
        token makes each day's subject unique, so Gmail starts a fresh thread.
        Idempotent: never double-stamps a subject that already carries the date
        (the empty-state subjects already end in '· May 9')."""
        if not subject:
            return subject
        if stamp is None:
            try:
                stamp = self._v2_now_local().strftime('%b %-d')
            except Exception:
                stamp = datetime.now().strftime('%b %-d')
        return subject if stamp in subject else f"{subject} · {stamp}"

    def _get_child_style(self, child_name: str, child_map: Dict) -> Dict:
        """Get consistent color for a child name."""
        if not child_name or child_name.lower() in ('family', 'both', 'unknown', ''):
            return {'emoji': '&#x1F3E0;', 'color': '#8E8E93', 'bg': '#F2F2F7'}
        name = child_name.strip()
        if name not in child_map:
            idx = len(child_map) % len(CHILD_COLORS)
            child_map[name] = CHILD_COLORS[idx]
        return child_map[name]

    def _generate_html(self, parsed_data: Dict, email_count: int) -> str:
        if getattr(self, '_use_v2_layout', False):
            try:
                return self._generate_html_v2(parsed_data, email_count)
            except Exception as e:
                import traceback
                print(f"[digest v2] HTML render error, falling back to v1: {e}")
                traceback.print_exc()
        _now_v1 = self._v2_now_local()  # user-tz anchor (defect 1)
        day = _now_v1.day
        if 4 <= day <= 20 or 24 <= day <= 30:
            suffix = "th"
        else:
            suffix = ["st", "nd", "rd"][day % 10 - 1]
        today_pretty = _now_v1.strftime('%A, %B %-d') + suffix

        summary_text = parsed_data.get('summary') or 'No updates today.'

        # Collect all children mentioned, assign colors
        child_map = {}
        all_items = (
            parsed_data.get('events', []) +
            parsed_data.get('action_items', []) +
            parsed_data.get('schedule_changes', []) +
            parsed_data.get('items_to_bring', [])
        )
        for item in all_items:
            child = item.get('child', '')
            if child and child.lower() not in ('family', 'both', 'unknown', ''):
                self._get_child_style(child, child_map)

        # Group items by child, then by section (urgent, action, events)
        # Structure: {child_name: {urgent: [...], action: [...], events: [...]}}
        by_child = defaultdict(lambda: {'urgent': [], 'action': [], 'events': []})

        # Schedule changes: urgent only if within 7 days, otherwise regular event
        for change in parsed_data.get('schedule_changes', []):
            try:
                child = change.get('child') or 'Family'
                text = (change.get('change') or '').strip()
                if not text:
                    continue
                # Determine if this is soon enough to be urgent
                change_date_str = (change.get('date') or '').strip()[:10]
                is_soon = False
                if change_date_str:
                    try:
                        change_date = datetime.strptime(change_date_str, '%Y-%m-%d')
                        is_soon = (change_date - self._v2_now_local().replace(tzinfo=None)).days <= 7  # user-tz anchor (defect 1)
                    except ValueError:
                        is_soon = True  # Can't parse date, err on the side of urgent
                else:
                    is_soon = True  # No date, treat as urgent
                entry = {
                    'emoji': EMOJI['change'] if is_soon else EMOJI['event'],
                    'text': text,
                    'meta': self._format_date(change.get('date') or ''),
                    'detail': f"New time: {change.get('new_time')}" if change.get('new_time') else None,
                    'gmail_id': change.get('gmail_id') or '',
                    'source_subject_full': change.get('source_subject_full') or '',
                    'sort_date': change_date_str,
                }
                if is_soon:
                    by_child[child]['urgent'].append(entry)
                else:
                    by_child[child]['events'].append(entry)
            except Exception as e:
                print(f"[digest] Skipping schedule change due to error: {e} | change={change}")
                continue

        # High-urgency action items go into urgent, rest into action
        for item in parsed_data.get('action_items', []):
            try:
                urgency = item.get('urgency') or 'low'
                text = (item.get('task') or '').strip()
                if not text:
                    continue
                child = item.get('child') or 'Family'
                meta_parts = []
                if item.get('deadline'):
                    meta_parts.append(f"Due {self._format_date(item['deadline'])}")
                entry = {
                    'emoji': EMOJI['urgent'] if urgency == 'high' else EMOJI['action'],
                    'text': text,
                    'meta': ' &middot; '.join(meta_parts) if meta_parts else '',
                    'gmail_id': item.get('gmail_id') or '',
                    'source_subject_full': item.get('source_subject_full') or '',
                    'done_url': item.get('_done_url') or '',
                }
                if urgency == 'high':
                    by_child[child]['urgent'].append(entry)
                else:
                    by_child[child]['action'].append(entry)
            except Exception as e:
                print(f"[digest] Skipping action item due to error: {e} | item={item}")
                continue

        # Items to bring go into action/to-do
        for item in parsed_data.get('items_to_bring', []):
            try:
                text = (item.get('item') or '').strip()
                if not text:
                    continue
                child = item.get('child') or 'Family'
                meta = f"Needed {self._format_date(item['date_needed'])}" if item.get('date_needed') else ''
                by_child[child]['action'].append({
                    'emoji': EMOJI['bring'],
                    'text': text,
                    'meta': meta,
                    'gmail_id': item.get('gmail_id') or '',
                    'source_subject_full': item.get('source_subject_full') or '',
                    'done_url': item.get('_done_url') or '',
                })
            except Exception as e:
                print(f"[digest] Skipping bring item due to error: {e} | item={item}")
                continue

        # Events go into events
        for event in parsed_data.get('events', []):
            try:
                event_date = (event.get('date') or '').strip()
                location = event.get('location') or ''
                title = (event.get('title') or '').strip() or 'Event'
                child = event.get('child') or 'Family'
                confirm_url = None

                if event_date:
                    # Has a date — save to pending_events for tracking.
                    # Also persist source_subject + source_sender so the
                    # school-routing validator can re-check this event the
                    # next time it appears in the Coming Up section, even
                    # if the original source email is no longer in the scan
                    # window.
                    memory_type = (event.get('memory_type') or 'durable').strip().lower()
                    if memory_type not in ('durable', 'milestone', 'transactional'):
                        memory_type = 'durable'
                    # activity_type passes through from the parser dict.
                    # Already normalized upstream by main.py's
                    # _normalize_activity_type, but we guard against
                    # off-list values here too with a lightweight check.
                    _at = event.get('activity_type')
                    if _at and not isinstance(_at, str):
                        _at = None
                    elif _at:
                        _at = _at.strip().lower() or None
                    self.db.add_pending_event(
                        event_id=str(uuid.uuid4()),
                        title=title,
                        start_time=event_date,
                        end_time=event.get('end_date'),
                        description=event.get('description') or '',
                        all_day=event.get('all_day', True),
                        child_name=event.get('child'),
                        source_email_id=event.get('gmail_id') or '',
                        source_subject=event.get('source_subject_full') or event.get('source_subject') or '',
                        source_sender=event.get('source_sender') or '',
                        user_id=self.user_id,
                        memory_type=memory_type,
                        activity_type=_at,
                    )
                    # Direct Google Calendar link — opens pre-filled event form
                    confirm_url = _gcal_url(
                        title=title,
                        start=event_date,
                        end=event.get('end_date'),
                        description=event.get('description'),
                        all_day=event.get('all_day', True),
                        child_name=event.get('child'),
                    )
                    meta = self._format_date(event_date)
                else:
                    # No date — still include the event, but no calendar button
                    meta = 'Date TBD'

                if location:
                    meta += f' &middot; {location}'

                by_child[child]['events'].append({
                    'emoji': EMOJI['event'],
                    'text': title,
                    'meta': meta,
                    'confirm_url': confirm_url,
                    'gmail_id': event.get('gmail_id') or '',
                    'source_subject_full': event.get('source_subject_full') or '',
                    'sort_date': event_date[:10] if event_date else '',
                })
            except Exception as e:
                # Don't let one bad event crash the whole digest
                print(f"[digest] Skipping event due to error: {e} | event={event}")
                continue

        # Build HTML
        html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {BLUE};">Daily</span><span style="color: {CORAL};">Nest</span></span>
</td></tr>
"""

        # In-digest survey card. Same helper used by the v2 layout — the
        # card itself is layout-agnostic. Renders only when the user has
        # neither answered nor dismissed; suppressed forever after either.
        # Wrapped in a v1-style table row so it slots into the existing
        # 560px inner table layout.
        _survey_card_inner = self._render_survey_card()
        if _survey_card_inner:
            html += (
                f'<tr><td style="padding: 0 16px 16px 16px;">{_survey_card_inner}</td></tr>\n'
            )

        html += f"""
<!-- Summary -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid #E4DCD0; border-radius: 14px; padding: 20px 22px;">
        <div style="font-size: 15px; font-weight: 600; color: {BLUE}; margin-bottom: 8px;">{today_pretty}</div>
        <div style="font-size: 14px; line-height: 1.6; color: #3A3A3C;">{summary_text}</div>
    </td></tr>
    </table>
</td></tr>
"""

        # Discovery card placed at the TOP — high-priority CTA the parent
        # needs to act on shouldn't be buried at the bottom of the digest.
        html += self._render_discovered_kids_section()

        # Sort events within each child section chronologically by date in meta
        for child_name, sections in by_child.items():
            sections['events'].sort(key=lambda item: item.get('sort_date') or '')

        # Render each child's section with sub-sections
        for child_name, sections in by_child.items():
            style = self._get_child_style(child_name, child_map)

            # Skip empty children
            if not sections['urgent'] and not sections['action'] and not sections['events']:
                continue

            html += f"""
<tr><td style="padding: 0 16px 4px 20px;">
    <div style="font-size: 15px; font-weight: 700; color: {style['color']};">{style['emoji']} {child_name}</div>
</td></tr>
<tr><td style="padding: 0 16px 20px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 12px;">
"""
            row_idx = 0

            # Sub-section: Urgent
            if sections['urgent']:
                html += self._sub_section_header('Urgent', CORAL, row_idx > 0)
                row_idx += 1
                for item in sections['urgent']:
                    html += self._render_item(item, CORAL, '600', row_idx > 1)
                    row_idx += 1

            # Sub-section: Action Items / To Do
            if sections['action']:
                html += self._sub_section_header('To Do', '#F5A623', row_idx > 0)
                row_idx += 1
                for item in sections['action']:
                    html += self._render_item(item, '#1C1C1E', '400', True)
                    row_idx += 1

            # Sub-section: Upcoming Events
            if sections['events']:
                html += self._sub_section_header('Upcoming Events', BLUE, row_idx > 0)
                row_idx += 1
                for item in sections['events']:
                    html += self._render_item(item, '#1C1C1E', '400', True)
                    row_idx += 1

            html += '</table></td></tr>'

        # "Coming Up" section — upcoming events from previous digests
        coming_up = parsed_data.get('coming_up', [])
        if coming_up:
            html += f"""
<tr><td style="padding: 0 16px 4px 20px;">
    <div style="font-size: 15px; font-weight: 700; color: {BLUE};">&#x1F4C5; Coming Up</div>
</td></tr>
<tr><td style="padding: 0 16px 20px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 12px;">
"""
            for i, event in enumerate(coming_up):
                title = (event.get('title') or 'Event').strip()
                meta = self._format_date(event.get('start_time', ''))
                child_name = event.get('child_name') or ''
                if child_name and child_name.lower() not in ('family', 'both', 'unknown', ''):
                    meta += f' &middot; {child_name}'
                confirmed = event.get('confirmed', 0)
                confirm_url = None
                if not confirmed:
                    confirm_url = _gcal_url(
                        title=title,
                        start=event.get('start_time', ''),
                        end=event.get('end_time'),
                        description=event.get('description'),
                        all_day=event.get('all_day', True),
                        child_name=event.get('child_name'),
                    )
                item = {
                    'emoji': EMOJI['event'],
                    'text': title,
                    'meta': meta,
                    'confirm_url': confirm_url,
                    'gmail_id': event.get('source_email_id', ''),
                    'source_subject_full': '',
                }
                html += self._render_item(item, '#1C1C1E', '400', i > 0)
            html += '</table></td></tr>'

        # Empty state
        if not by_child and not coming_up:
            html += """
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="padding: 32px; text-align: center;">
        <div style="font-size: 14px; color: #8E8E93;">No action items or events found today. Enjoy the quiet.</div>
    </td></tr>
    </table>
</td></tr>
"""

        # Footer
        now = self._v2_now_local()  # user-tz anchor (defect 1)
        day_of_year = now.timetuple().tm_yday
        closers = CLOSERS_MORNING if now.hour < 17 else CLOSERS_EVENING
        closer = closers[day_of_year % len(closers)]

        # Count total digest items for referral line
        total_items = (
            len(parsed_data.get('events', [])) +
            len(parsed_data.get('action_items', [])) +
            len(parsed_data.get('schedule_changes', [])) +
            len(parsed_data.get('items_to_bring', []))
        )
        referral_url = f"https://dailynest.io/?ref={self.user_id}" if self.user_id else "https://dailynest.io/"

        html += f"""
<tr><td style="padding: 16px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 16px 20px 8px 20px;">
    <div style="font-size: 14px; color: #3A3A3C; line-height: 1.5;">{closer} &#x1F49B;</div>
</td></tr>

<tr><td style="padding: 12px 20px 16px 20px;">
    <div style="font-size: 12px; color: #AEAEB2; line-height: 1.6;">DailyNest found {total_items} thing{'s' if total_items != 1 else ''} for you today. Know a parent who needs this? <a href="{referral_url}" style="color: {CORAL}; text-decoration: underline;">Give them a free month</a></div>
</td></tr>

<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {CORAL};">Nest</span>
    <span style="font-size: 12px; color: #AEAEB2;"> &middot; Your daily parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;"><a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences or unsubscribe</a></div>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 4px;">Forward-proof your family: <a href="https://dailynest.io/settings/recipients" style="color: {CORAL}; text-decoration: underline;">Add your co-parent</a></div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""

        return html

    def _render_discovered_kids_section(self) -> str:
        """
        Render a "Heads up — new names in your inbox" section.

        Pulls pending discovered_kids for this user and shows up to 3, each
        with one-click "That's my kid" / "Not my kid" buttons that hit the
        unauthenticated /discovered/<id>/yes /no routes.

        Returns empty string if no user_id, no DB, or no pending suggestions.

        Roster-confirmation gate (Commit D, 2026-05-18): when the parent has
        ticked "I've added all my kids" in onboarding (which stamps
        users.roster_confirmed_at), this loud digest banner stays silent.
        A periodic drip email re-ask is planned (Notion roadmap P0, not yet
        shipped) and will become the customer-side path to update the roster.
        The Settings page surface (templates/settings_children.html, calls
        list_pending_discovered_kids directly with apply_threshold=False) is
        intentionally left intact as a safety valve, with copy that adapts
        to the confirmed state via the `roster_confirmed` template flag.
        """
        if not self.user_id or not self.db:
            return ''
        try:
            user = self.db.get_user(self.user_id)
            if user and user.get('roster_confirmed_at'):
                return ''
        except Exception as e:
            # Fail-safe: on uncertainty, suppress the banner. The banner
            # has low cost of being skipped (Settings list is the backup)
            # and high cost of false-firing for a user who explicitly
            # opted out. Bias toward respecting the confirmation.
            print(f"[digest] roster_confirmed_at gate check failed (defaulting to suppress): {e}")
            return ''
        try:
            # Surface A applies the hybrid threshold (mention_count >= 5
            # OR >= 20% of the user's total non-Family pending mentions)
            # to keep the loud "Is this your kid?" card from getting
            # noisy with one-off cousin / classmate mentions.
            suggestions = self.db.list_pending_discovered_kids(
                self.user_id, apply_threshold=True
            )
        except Exception as e:
            print(f"[digest] Failed to fetch discovered kids: {e}")
            return ''
        if not suggestions:
            return ''

        # Cap at 3 most-mentioned to keep the email scannable
        top = suggestions[:3]
        more_count = max(0, len(suggestions) - 3)

        # Phrasing depends on how many we're showing
        if len(top) == 1:
            heading = "Heads up: a name we don't recognize"
            intro = "We noticed this name in your school or activity emails. Is this one of your kids?"
        else:
            heading = "Heads up: new names in your inbox"
            intro = (
                f"We noticed {len(top)} names in your school and activity emails. "
                f"Which (if any) are your kids? Tap one to add them. "
                f"Future emails will route to the right kid automatically."
            )

        rows_html = ''
        for s in top:
            name = (s.get('name') or '').strip()
            school = (s.get('inferred_school') or '').strip()
            mentions = s.get('mention_count') or 1
            sub = ''
            if school:
                sub = f"from {school}"
            if mentions and mentions > 1:
                sub = (sub + f" &middot; {mentions} mentions").strip(' &middot;')

            yes_url = f"{self.base_url}/discovered/{s['id']}/yes"
            no_url = f"{self.base_url}/discovered/{s['id']}/no"
            rows_html += f"""
    <tr><td style="padding: 14px 18px; border-top: 1px solid #F0F0F0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr>
            <td style="vertical-align: middle;">
                <div style="font-size: 16px; font-weight: 700; color: #2A2A33;">{name}</div>
                {f'<div style="font-size: 13px; color: #7C7C8A; margin-top: 2px;">{sub}</div>' if sub else ''}
            </td>
            <td width="220" style="vertical-align: middle; text-align: right; white-space: nowrap;">
                <a href="{yes_url}" style="display: inline-block; background-color: #4A7AE5; color: #FFFFFF; font-size: 12px; font-weight: 600; padding: 8px 12px; border-radius: 8px; text-decoration: none; margin-left: 6px;">That's my kid</a>
                <a href="{no_url}" style="display: inline-block; background-color: #F2F2F7; color: #7C7C8A; font-size: 12px; font-weight: 600; padding: 8px 12px; border-radius: 8px; text-decoration: none; margin-left: 6px;">Not my kid</a>
            </td>
        </tr>
        </table>
    </td></tr>
"""

        more_html = ''
        if more_count > 0:
            more_html = f"""
    <tr><td style="padding: 10px 18px 14px 18px; border-top: 1px solid #F0F0F0;">
        <a href="{self.base_url}/settings/children" style="font-size: 13px; color: #4A7AE5; text-decoration: underline;">{more_count} more in settings →</a>
    </td></tr>
"""

        return f"""
<tr><td style="padding: 0 16px 16px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px; border: 1px solid #D6DFFF;">
    <tr><td style="padding: 16px 18px 6px 18px;">
        <div style="font-size: 11px; font-weight: 700; letter-spacing: 0.6px; text-transform: uppercase; color: #E8726A;">{heading}</div>
        <div style="font-size: 14px; color: #3A3A3C; line-height: 1.5; margin-top: 6px;">{intro}</div>
    </td></tr>
    {rows_html}
    {more_html}
    </table>
</td></tr>
"""

    def _sub_section_header(self, title: str, color: str, has_border: bool) -> str:
        border = 'border-top: 1px solid #F0F0F0;' if has_border else ''
        return f"""
    <tr><td style="padding: 10px 18px 2px 18px; {border}">
        <div style="font-size: 11px; font-weight: 700; letter-spacing: 0.6px; text-transform: uppercase; color: {color};">{title}</div>
    </td></tr>
"""

    def _render_item(self, item: Dict, color: str, weight: str, has_border: bool) -> str:
        divider = 'border-top: 1px solid #F7F7F7;' if has_border else ''
        confirm_html = ''
        if item.get('confirm_url'):
            confirm_html = f'<td width="90" style="vertical-align: middle; text-align: right; padding-left: 8px;"><a href="{item["confirm_url"]}" style="display: inline-block; background-color: {CORAL_LIGHT}; color: {CORAL}; font-size: 11px; font-weight: 600; padding: 6px 10px; border-radius: 6px; text-decoration: none; white-space: nowrap;">+ Calendar</a></td>'
        elif item.get('done_url'):
            confirm_html = f'<td width="90" style="vertical-align: middle; text-align: right; padding-left: 8px;"><a href="{item["done_url"]}" style="display: inline-block; background-color: {CORAL_LIGHT}; color: {CORAL}; font-size: 11px; font-weight: 600; padding: 6px 10px; border-radius: 6px; text-decoration: none; white-space: nowrap;">Mark done</a></td>'

        # Link to original email
        gmail_id = item.get('gmail_id', '')
        source_subject = item.get('source_subject_full', '')
        # Escape user-controlled fields. emoji is system-derived (small dict
        # of constants in EMOJI[]), so safe to interpolate raw. text/meta/detail
        # come from email content and need escaping to prevent XSS.
        text_content = f'{item["emoji"]} {_esc(item["text"])}'

        if gmail_id and self.user_id:
            # Mobile-safe: link to our own /email/<gmail_id> route with a
            # signed token. Renders the email content on dailynest.io
            # consistently across desktop, iOS, and Android — instead of
            # Gmail's hash-fragment URL which doesn't deep-link reliably
            # on mobile devices.
            source_url = signed_email_url(self.base_url, self.user_id, gmail_id)
            source_link = f'<a href="{source_url}" style="color: #AEAEB2; font-size: 11px; text-decoration: underline;">See email</a>'
        elif source_subject:
            # Fallback: Gmail search by subject (when no gmail_id was captured)
            from urllib.parse import quote
            search_query = quote(f'subject:({source_subject})')
            gmail_search = f'https://mail.google.com/mail/u/0/#search/{search_query}'
            source_link = f'<a href="{gmail_search}" style="color: #AEAEB2; font-size: 11px; text-decoration: underline;">Search in Gmail</a>'
        else:
            source_link = ''

        # "Report issue" mailto link
        encoded_item_text = url_quote(item.get('text', ''))
        report_mailto = f'mailto:hi@dailynest.io?subject=Issue%20with%20digest%20item&body=Item:%20{encoded_item_text}%0A%0AWhat%27s%20wrong:%0A'
        report_link = f'<a href="{report_mailto}" style="color: #AEAEB2; font-size: 11px; text-decoration: underline;">Report issue</a>'

        # Combine source link and report link with separator
        if source_link:
            links_html = f'<div style="margin-top: 4px;">{source_link} <span style="color: #AEAEB2; font-size: 11px;">&middot;</span> {report_link}</div>'
        else:
            links_html = f'<div style="margin-top: 4px;">{report_link}</div>'

        text_html = text_content

        return f"""
    <tr><td style="padding: 10px 18px; {divider}">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr>
            <td style="vertical-align: top;">
                <div style="font-size: 14px; font-weight: {weight}; line-height: 1.4;">{text_html}</div>
                {f'<div style="font-size: 12px; color: #8E8E93; margin-top: 3px;">{_esc(item["meta"])}</div>' if item.get('meta') else ''}
                {f'<div style="font-size: 12px; color: {CORAL}; font-weight: 500; margin-top: 2px;">{_esc(item["detail"])}</div>' if item.get('detail') else ''}
                {links_html}
            </td>
            {confirm_html}
        </tr>
        </table>
    </td></tr>
"""

    def _format_date(self, date_str: str) -> str:
        if not date_str:
            return 'Date TBD'
        try:
            if ' ' in date_str and ':' in date_str:
                dt = datetime.strptime(date_str.strip(), '%Y-%m-%d %H:%M')
                return dt.strftime('%A, %B %-d') + ' \u00b7 ' + dt.strftime('%-I:%M %p')
            dt = datetime.strptime(date_str.strip()[:10], '%Y-%m-%d')
            return dt.strftime('%A, %B %-d')
        except (ValueError, IndexError):
            return date_str

    @staticmethod
    def _text_kid_label(child) -> str:
        """The kid name to prefix a plaintext line with, or '' when the item is
        not tied to a specific kid. Drops the internal Family/Both/Unknown/None
        sentinels (and a missing value) so a kid-less item never renders a raw
        'Unknown | ...' prefix in the text/plain part (verified in tonight's
        sends). Mirrors the coming-up section's existing convention. A comma
        multi-kid value is joined with ' & ' (P-4) so adjacent kids read as two
        names, not one, in the text/plain part."""
        c = (child or '').strip()
        if not c or c.lower() in ('family', 'both', 'unknown', 'none', '?'):
            return ''
        parts = [p.strip() for p in c.split(',')
                 if p.strip() and p.strip().lower()
                 not in ('family', 'both', 'unknown', 'none', '?')]
        return ' & '.join(parts)

    def _generate_text(self, parsed_data: Dict, email_count: int) -> str:
        # Defect 1 (2026-06-11): the text-part header read "Friday, June 12,
        # 2026" off the server-UTC clock at a 22:04 ET Thursday send while
        # the HTML narrative anchored Thursday. One user-tz anchor.
        today = self._v2_now_local().strftime('%A, %B %d, %Y')
        _text_intro = parsed_data.get('summary', 'No updates today.')
        if _summary_truncation_guard_enabled() and _text_intro:
            try:
                _txt_clean = _drop_trailing_incomplete_sentence(_text_intro)
                if _txt_clean:
                    _text_intro = _txt_clean
            except Exception:
                pass
        try:
            if (_quiet_summary_coherence_enabled()
                    and _digest_is_empty(parsed_data)):
                _text_intro = QUIET_SUMMARY_LINE
        except Exception as _qs_e:
            print(f"[quiet-summary] text-part guard skipped (non-fatal): {_qs_e}")
        lines = [
            "DAILYNEST",
            today,
            "",
            _text_intro,
            "",
        ]

        # Item ordering mirrors the HTML body: schedule changes lead (the
        # alert block), then events, then action items, then bring items.
        # A kid-less item drops the prefix (no 'Unknown | '); a missing/None
        # date renders nothing rather than the literal 'None'.
        def _pfx(child):
            lbl = self._text_kid_label(child)
            return f"{lbl} | " if lbl else ""

        _changes = parsed_data.get('schedule_changes', [])
        if _changes:
            # Highest-priority block gets a section header in the text part too,
            # mirroring the HTML alert block + the COMING UP header below. The
            # header carries the label, so the per-line 'SCHEDULE CHANGE:' tag is
            # dropped as redundant.
            lines.append("SCHEDULE CHANGES")
            for change in _changes:
                lines.append(f"  {_pfx(change.get('child'))}{change.get('change') or ''}")
                if change.get('new_time'):
                    lines.append(f"    New time: {change.get('new_time')}")
            lines.append("")

        for event in parsed_data.get('events', []):
            lines.append(f"  {_pfx(event.get('child'))}EVENT: {event.get('title') or 'Event'}")
            _raw_d = (event.get('date') or '').strip()
            if _raw_d:
                lines.append(f"    {self._format_date(_raw_d)}")

        for item in parsed_data.get('action_items', []):
            urgency = '[!] ' if item.get('urgency') == 'high' else ''
            lines.append(f"  {_pfx(item.get('child'))}{urgency}{item.get('task') or ''}")

        for item in parsed_data.get('items_to_bring', []):
            lines.append(f"  {_pfx(item.get('child'))}BRING: {item.get('item') or ''}")

        for reminder in parsed_data.get('reminders', []):
            lines.append(f"  STILL PENDING: {reminder.get('title')} (not added to calendar)")

        coming_up = parsed_data.get('coming_up', [])
        if coming_up:
            lines.append("")
            lines.append("COMING UP")
            for event in coming_up:
                title = (event.get('title') or 'Event').strip()
                date = self._format_date(event.get('start_time', ''))
                child = event.get('child_name') or ''
                child_str = f" ({child})" if child and child.lower() not in ('family', 'both', 'unknown', '') else ''
                lines.append(f"  {title}: {date}{child_str}")

        # Surface discovered kid suggestions in plain text too. Same
        # hybrid threshold as the HTML render: Surface A only.
        # Same roster-confirmation gate as _render_discovered_kids_section —
        # confirmed users see no in-digest discovery in plain text either.
        # Fail-safe: on uncertainty, default to suppressed (same bias as
        # the HTML banner — respect the confirmation when we can't read it).
        if self.user_id and self.db:
            try:
                _u = self.db.get_user(self.user_id)
                _confirmed = bool(_u and _u.get('roster_confirmed_at'))
            except Exception:
                _confirmed = True  # fail-safe: assume confirmed, suppress
            try:
                suggestions = [] if _confirmed else self.db.list_pending_discovered_kids(
                    self.user_id, apply_threshold=True
                )
            except Exception:
                suggestions = []
            if suggestions:
                top = suggestions[:3]
                lines.append("")
                if len(top) == 1:
                    lines.append("HEADS UP: a name we don't recognize")
                    lines.append("Is this one of your kids?")
                else:
                    lines.append("HEADS UP: new names in your inbox")
                    lines.append(f"We noticed {len(top)} names. Which (if any) are your kids?")
                for s in top:
                    name = s.get('name', '')
                    school = s.get('inferred_school') or ''
                    line = f"  {name}"
                    if school:
                        line += f" (from {school})"
                    lines.append(line)
                    lines.append(f"    Yes, that's my kid: {self.base_url}/discovered/{s['id']}/yes")
                    lines.append(f"    Not my kid:        {self.base_url}/discovered/{s['id']}/no")

        total_items = (
            len(parsed_data.get('events', [])) +
            len(parsed_data.get('action_items', [])) +
            len(parsed_data.get('schedule_changes', [])) +
            len(parsed_data.get('items_to_bring', []))
        )
        referral_url = f"https://dailynest.io/?ref={self.user_id}" if self.user_id else "https://dailynest.io/"
        lines.append("")
        lines.append(f"DailyNest found {total_items} thing{'s' if total_items != 1 else ''} for you today. Know a parent who needs this?")
        lines.append(f"Give them a free month: {referral_url}")
        lines.append("")
        lines.append("Forward-proof your family. Add your co-parent: https://dailynest.io/settings/recipients")
        lines.append("")
        lines.append("See something wrong? Just reply to this email and let us know.")
        lines.append("")
        lines.append("--")
        lines.append("DailyNest")
        return '\n'.join(lines)

    # ------------------------------------------------------------------ #
    #  Week Ahead email
    # ------------------------------------------------------------------ #

    def send_week_ahead(self, to_emails, events: list, action_items: list,
                        test_mode: bool = False) -> bool:
        """Generate and send the Week Ahead digest email."""
        if isinstance(to_emails, str):
            to_emails = [to_emails]

        html_content = self.generate_week_ahead_html(events, action_items)
        text_content = self._generate_week_ahead_text(events, action_items)

        today = self._v2_now_local()  # user-tz anchor (defect 1)
        end_date = today + timedelta(days=6)
        date_range = f"{today.strftime('%b %-d')} - {end_date.strftime('%b %-d')}"
        subject = f"DailyNest | Week Ahead | {date_range}"
        if test_mode:
            subject = "TEST " + subject

        from email_service import send_email as sendgrid_send

        # Same per-recipient unsubscribe map as the daily digest, so a co-parent
        # gets a working List-Unsubscribe on the weekly recap too. Deactivating
        # via either email stops both (both send lists come from is_active=1).
        recipient_id_by_email = {}
        try:
            for r in (self.db.get_user_recipients(self.user_id) or []):
                em = (r.get('email') or '').strip().lower()
                if em and r.get('id'):
                    recipient_id_by_email[em] = r['id']
        except Exception as e:
            print(f"[week-ahead] recipient id map skipped (non-fatal): {e}")

        send_count = 0
        last_error = None
        for recipient_email in to_emails:
            try:
                _unsub_target = 'https://dailynest.io/settings'
                _rid = recipient_id_by_email.get(
                    (recipient_email or '').strip().lower())
                if _rid:
                    from email_service import signed_recipient_unsubscribe_url
                    _ru = signed_recipient_unsubscribe_url(_rid, self.base_url)
                    if _ru:
                        _unsub_target = _ru
                sendgrid_send(
                    to=recipient_email,
                    subject=subject,
                    html_body=html_content,
                    text_body=text_content,
                    extra_headers={
                        'List-Unsubscribe': f'<{_unsub_target}>',
                        'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                    }
                )
                send_count += 1
            except Exception as e:
                last_error = e
                print(f"Failed to send week ahead to {recipient_email}: {e}")
                import traceback
                traceback.print_exc()
                continue

        if send_count == 0:
            error_detail = f": {last_error}" if last_error else ""
            raise RuntimeError(f"Failed to send week ahead email to any recipient ({to_emails}){error_detail}")

        return True

    def generate_week_ahead_html(self, events: list, action_items: list) -> str:
        """Generate the HTML for the Week Ahead email."""
        from collections import defaultdict

        today = self._v2_now_local()  # user-tz anchor (defect 1)
        end_date = today + timedelta(days=6)
        date_range = f"{today.strftime('%B %-d')} - {end_date.strftime('%B %-d')}"

        # Assign child colors
        child_map = {}
        for item in events + action_items:
            child = item.get('child_name') or item.get('child') or ''
            if child and child.lower() not in ('family', 'both', 'unknown', ''):
                self._get_child_style(child, child_map)

        # Group events by day
        events_by_day = defaultdict(list)
        for event in events:
            start = event.get('start_time', '')
            try:
                if ' ' in start and ':' in start:
                    dt = datetime.strptime(start.strip(), '%Y-%m-%d %H:%M')
                else:
                    dt = datetime.strptime(start.strip()[:10], '%Y-%m-%d')
                day_label = dt.strftime('%A, %B %-d')
                events_by_day[day_label].append({
                    'event': event,
                    'dt': dt,
                })
            except (ValueError, IndexError):
                events_by_day['Date TBD'].append({
                    'event': event,
                    'dt': None,
                })

        # Sort days chronologically
        def day_sort_key(day_label):
            items = events_by_day[day_label]
            first_dt = next((i['dt'] for i in items if i['dt']), None)
            return first_dt or datetime.max
        sorted_days = sorted(events_by_day.keys(), key=day_sort_key)

        # Build HTML
        html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {BLUE};">Daily</span><span style="color: {CORAL};">Nest</span></span>
</td></tr>

<!-- Week Ahead title -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {BLUE}; border-radius: 14px; padding: 20px 22px;">
        <div style="font-size: 18px; font-weight: 700; color: {BLUE}; margin-bottom: 4px;">&#x1F4C6; Your Week Ahead</div>
        <div style="font-size: 14px; color: #8E8E93;">{date_range}</div>
    </td></tr>
    </table>
</td></tr>
"""

        # Render events grouped by day
        if sorted_days:
            for day_label in sorted_days:
                day_events = events_by_day[day_label]

                html += f"""
<tr><td style="padding: 0 16px 4px 20px;">
    <div style="font-size: 13px; font-weight: 700; letter-spacing: 0.4px; text-transform: uppercase; color: {BLUE};">{day_label}</div>
</td></tr>
<tr><td style="padding: 0 16px 16px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 12px;">
"""
                for idx, entry in enumerate(day_events):
                    event = entry['event']
                    dt = entry['dt']
                    child = event.get('child_name') or 'Family'
                    style = self._get_child_style(child, child_map)
                    title = event.get('title') or 'Event'
                    divider = 'border-top: 1px solid #F7F7F7;' if idx > 0 else ''

                    # Time display
                    time_str = ''
                    if dt and dt.hour != 0:
                        time_str = dt.strftime('%-I:%M %p')
                    elif event.get('all_day'):
                        time_str = 'All day'

                    # Calendar button — direct Google Calendar link
                    confirm_html = ''
                    if not event.get('confirmed'):
                        gcal_link = _gcal_url(
                            title=title,
                            start=event.get('start_time', ''),
                            end=event.get('end_time'),
                            description=event.get('description'),
                            all_day=event.get('all_day', True),
                            child_name=child,
                        )
                        confirm_html = f'<td width="90" style="vertical-align: middle; text-align: right; padding-left: 8px;"><a href="{gcal_link}" style="display: inline-block; background-color: {CORAL_LIGHT}; color: {CORAL}; font-size: 11px; font-weight: 600; padding: 6px 10px; border-radius: 6px; text-decoration: none; white-space: nowrap;">+ Calendar</a></td>'

                    html += f"""
    <tr><td style="padding: 10px 18px; {divider}">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr>
            <td style="vertical-align: top;">
                <div style="font-size: 14px; font-weight: 500; line-height: 1.4;">{EMOJI['event']} {title}</div>
                <div style="font-size: 12px; color: #8E8E93; margin-top: 3px;">
                    <span style="color: {style['color']}; font-weight: 600;">{child}</span>
                    {f' &middot; {time_str}' if time_str else ''}
                    {f" &middot; {event.get('description')}" if event.get('description') else ''}
                </div>
            </td>
            {confirm_html}
        </tr>
        </table>
    </td></tr>
"""
                html += '</table></td></tr>'
        else:
            html += """
<tr><td style="padding: 0 16px 16px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="padding: 24px; text-align: center;">
        <div style="font-size: 14px; color: #8E8E93;">No upcoming events this week. Enjoy the downtime!</div>
    </td></tr>
    </table>
</td></tr>
"""

        # Action items section
        if action_items:
            html += f"""
<tr><td style="padding: 12px 16px 4px 20px;">
    <div style="font-size: 13px; font-weight: 700; letter-spacing: 0.4px; text-transform: uppercase; color: {CORAL};">Pending Action Items</div>
</td></tr>
<tr><td style="padding: 0 16px 16px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 12px;">
"""
            for idx, item in enumerate(action_items):
                child = item.get('child') or 'Family'
                style = self._get_child_style(child, child_map)
                task = item.get('task') or ''
                deadline = item.get('deadline') or ''
                urgency = item.get('urgency', 'low')
                divider = 'border-top: 1px solid #F7F7F7;' if idx > 0 else ''
                emoji = EMOJI['urgent'] if urgency == 'high' else EMOJI['action']
                weight = '600' if urgency == 'high' else '400'

                meta_parts = []
                if deadline:
                    meta_parts.append(f"Due {self._format_date(deadline)}")

                done_url = item.get('_done_url') or ''
                done_btn = ''
                if done_url:
                    done_btn = f'<td width="90" style="vertical-align: middle; text-align: right; padding-left: 8px;"><a href="{done_url}" style="display: inline-block; background-color: {CORAL_LIGHT}; color: {CORAL}; font-size: 11px; font-weight: 600; padding: 6px 10px; border-radius: 6px; text-decoration: none; white-space: nowrap;">Mark done</a></td>'

                html += f"""
    <tr><td style="padding: 10px 18px; {divider}">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr>
            <td style="vertical-align: top;">
                <div style="font-size: 14px; font-weight: {weight}; line-height: 1.4;">{emoji} {task}</div>
                <div style="font-size: 12px; color: #8E8E93; margin-top: 3px;">
                    <span style="color: {style['color']}; font-weight: 600;">{child}</span>
                    {f" &middot; {' &middot; '.join(meta_parts)}" if meta_parts else ''}
                </div>
            </td>
            {done_btn}
        </tr>
        </table>
    </td></tr>
"""
            html += '</table></td></tr>'

        # Footer
        referral_url = f"https://dailynest.io/?ref={self.user_id}" if self.user_id else "https://dailynest.io/"
        total_items = len(events) + len(action_items)

        html += f"""
<tr><td style="padding: 16px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 16px 20px 8px 20px;">
    <div style="font-size: 14px; color: #3A3A3C; line-height: 1.5;">You've got {total_items} thing{'s' if total_items != 1 else ''} on the radar this week. You're ahead of the game. &#x1F49B;</div>
</td></tr>

<tr><td style="padding: 12px 20px 16px 20px;">
    <div style="font-size: 12px; color: #AEAEB2; line-height: 1.6;">Know a parent who needs this? <a href="{referral_url}" style="color: {CORAL}; text-decoration: underline;">Give them a free month</a></div>
</td></tr>

<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {CORAL};">Nest</span>
    <span style="font-size: 12px; color: #AEAEB2;"> &middot; Your weekly parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;"><a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences or unsubscribe</a></div>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 4px;">Forward-proof your family: <a href="https://dailynest.io/settings/recipients" style="color: {CORAL}; text-decoration: underline;">Add your co-parent</a></div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""

        return html

    def _generate_week_ahead_text(self, events: list, action_items: list) -> str:
        """Generate plain text version of the Week Ahead email."""
        today = self._v2_now_local()  # user-tz anchor (defect 1)
        end_date = today + timedelta(days=6)
        date_range = f"{today.strftime('%B %-d')} - {end_date.strftime('%B %-d')}"

        lines = [
            "DAILYNEST - WEEK AHEAD",
            date_range,
            "",
        ]

        if events:
            lines.append("UPCOMING EVENTS")
            lines.append("-" * 30)
            for event in events:
                child = event.get('child_name') or 'Family'
                title = event.get('title') or 'Event'
                start = event.get('start_time', 'TBD')
                lines.append(f"  {child} | {title}")
                lines.append(f"    {start}")
            lines.append("")

        if action_items:
            lines.append("PENDING ACTION ITEMS")
            lines.append("-" * 30)
            for item in action_items:
                child = item.get('child') or 'Family'
                task = item.get('task') or ''
                urgency = '[!]' if item.get('urgency') == 'high' else ''
                lines.append(f"  {child} | {urgency} {task}")
                if item.get('deadline'):
                    lines.append(f"    Due: {item['deadline']}")
            lines.append("")

        if not events and not action_items:
            lines.append("No upcoming events or action items this week. Enjoy the downtime!")
            lines.append("")

        referral_url = f"https://dailynest.io/?ref={self.user_id}" if self.user_id else "https://dailynest.io/"
        total_items = len(events) + len(action_items)
        lines.append(f"You've got {total_items} thing{'s' if total_items != 1 else ''} on the radar this week.")
        lines.append(f"Know a parent who needs this? Give them a free month: {referral_url}")
        lines.append("")
        lines.append("Forward-proof your family. Add your co-parent: https://dailynest.io/settings/recipients")
        lines.append("")
        lines.append("--")
        lines.append("DailyNest")
        return '\n'.join(lines)

    # === V2 layout methods =====================================================
    # Live for all users. Wraps the existing parsed_data
    # in a new structural layout: Action Needed / This week / Coming up + brand
    # chrome (cream bg, Fraunces, neutral kid pills). All affordance URLs
    # (calendar, source email, mark done) reuse the existing helpers.

    def _generate_subject_v2(self, parsed_data: Dict) -> str:
        """Subject leads with the most specific upcoming item, never a count.

        Reuses the bucket result the HTML generator already computed (cached
        on self._v2_last_buckets) so we don't re-run the parser. Falls back
        to recomputing if that cache isn't present (subject called before
        HTML, or in a unit test).
        """
        # OPEN-RATE LEAD LEVER (#open-rate, 2026-06-13). Founder-gated +
        # kill-switchable. When on, the subject LEADS with the single
        # highest-priority item + a count of the rest, instead of the generic
        # constant "Today from DailyNest". Skipped for the A/B 'old' variant so
        # side-by-side comparison sends keep the legacy subject. The per-day
        # date token is NOT included here — _thread_unique_subject appends it at
        # send time, which is what preserves Gmail one-thread-per-day. Fail-open:
        # any error falls through to the legacy logic below.
        # SUBJECT_VOICE (2026-07-06). For the 4-account cohort (kill switch
        # SUBJECT_VOICE_ENABLED, default ON), try the assistant-voice sentence
        # FIRST — it supersedes the mechanical lead. It's computed during the
        # prior HTML render (where the survivor set is known) and cached on
        # self._v2_voice_subject so subject + preheader companion agree; we
        # reuse that cache here and only recompute if it's absent (subject
        # built without a prior render). A None result falls through to the
        # existing lever below, byte-identical to today. Fail-open.
        if (getattr(self, '_render_variant', 'prod') != 'old'
                and _subject_voice_enabled(self._cached_user_email or '')):
            try:
                voice = getattr(self, '_v2_voice_subject', None)
                if voice is None and not getattr(
                        self, '_v2_voice_computed', False):
                    voice, _ph = self._v2_compose_voice(parsed_data)
                if voice:
                    return voice
            except Exception as _sve:
                print(f"[subject voice] failed, using lead lever: {_sve}")

        if (getattr(self, '_render_variant', 'prod') != 'old'
                and _subject_lead_enabled(self._cached_user_email or '')):
            try:
                lead = self._v2_subject_lead(parsed_data)
                if lead:
                    return lead
            except Exception as _sle:
                print(f"[subject lead] failed, using legacy subject: {_sle}")

        # Saturday recap subject — kid-name ladder. We check the cached
        # render-time decision first (set by _generate_html_v2) so subject
        # and body never disagree about whether this is a Saturday recap.
        if getattr(self, '_v2_is_sat_recap', False):
            sat_class_life = getattr(self, '_v2_sat_class_life', None) or []
            return self._v2_subject_for_saturday_recap(sat_class_life)

        # v3 two-state framing — state-driven subject (gated by _v2_is_v3_user,
        # now True for all users).
        if self._v2_is_v3_user():
            v3_state = getattr(self, '_v2_digest_state', None)
            if v3_state == DIGEST_STATE_TODAY_POPULATED:
                return "Today from DailyNest"
            if v3_state in (
                DIGEST_STATE_TOMORROW_POPULATED,
                DIGEST_STATE_TOMORROW_POPULATED_WITH_LATER_TONIGHT,
            ):
                return "Tomorrow from DailyNest"
            if v3_state in (
                DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
                DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
                DIGEST_STATE_TOMORROW_EMPTY,
            ):
                try:
                    return self._v2_subject_for_v3_empty(v3_state)
                except Exception as _e:
                    print(f"[v3 empty subject] failed, using date stamp: {_e}")
                    return f"DailyNest · {self._v2_now_local().strftime('%b %-d')}"
            # else: state is None or 'legacy' — fall through to legacy logic

        # Sunday subtle layer — forward-looking subject. Set by the
        # generate_and_send wrapper before subject/body render.
        if getattr(self, '_is_sunday_send', False):
            _first = self._v2_first_name() or 'there'
            cached = getattr(self, '_v2_last_buckets', None)
            if cached and len(cached) == 4:
                _sc, _ac, _tw, _cu = cached
            else:
                _sc, _ac, _tw, _cu = self._v2_bucket_items(parsed_data)
            if not _tw and not _cu and not _ac:
                return f"The week ahead, {_first}. (A quiet one.)"
            return f"The week ahead, {_first}."

        cached = getattr(self, '_v2_last_buckets', None)
        if cached and len(cached) == 4:
            schedule_changes, actions, this_week, coming_up = cached
        else:
            schedule_changes, actions, this_week, coming_up = self._v2_bucket_items(parsed_data)
        return self._v2_subject_for_combined(
            schedule_changes, actions, this_week, coming_up,
        )

    # Inbox-preview budget for the lead subject, BEFORE _thread_unique_subject
    # appends the per-day " · Jun 13" stamp (which is the threading token and
    # must always survive in full). Keeps the visible lead+suffix scannable.
    _SUBJECT_LEAD_MAX = 60

    # SUBJECT-LINE GUARD (2026-06-21). Self-contained leading-$amount regex —
    # a subject/headline must never LEAD with a payment/dollar figure (the
    # "Artkive promo became the subject" failure mode + a $ amount reads as a
    # bill, not a kid event). Matches a leading "$12", "$1,250.00", "USD 40".
    # Deliberately ANCHORED to the start so "Field Day ($5 fee)" mid-title is
    # fine — only a $-LED subject is blocked. No import outside main (pure regex).
    _LEADING_DOLLAR_RE = re.compile(
        r'^\s*(?:usd\s*)?\$?\s*\d[\d,]*(?:\.\d{2})?\s*(?:usd|dollars?)?\b',
        re.IGNORECASE)

    # A MONEY/PAYMENT item (tuition, bill, invoice, receipt, statement, payment,
    # auto-debit, balance due, a $ amount anywhere) must never LEAD the subject or
    # the body, even when the title doesn't start with "$" (founder ruling
    # 2026-06-24: financial items SHOW in the body but are never the subject/lead).
    # Anywhere-in-title match (not anchored). Gated on the same DOLLAR_GUARD flag.
    _MONEY_ITEM_RE = re.compile(
        r'\b(tuition|invoice|billing\s+statement|account\s+statement|amount\s+due|'
        r'balance\s+due|past\s+due|auto-?debit|autopay|payment\s+(?:due|reminder|'
        r'confirmation|received|scheduled)|pay\s+(?:the\s+|your\s+|now)|bill\b|'
        r'\breceipt\b|charged?\b|deposit\s+due|owe[sd]?\b)'
        r'|\$\s?\d', re.IGNORECASE)

    # A FINANCIAL/BILL title — the payment-KEYWORD subset of _MONEY_ITEM_RE,
    # WITHOUT the bare "$\d" clause, so an incidental fee in a kid-event title
    # ("Field Day ($5 fee)") is NOT treated as a bill and keeps its figure. Used
    # only to decide whether to amount-strip a SHOWN financial title (founder
    # FINAL rule 2026-06-25: a shown bill's title drops the dollar amount ->
    # "Pay Dr. X bill by [date]"; the amount stays in the email body only).
    _FINANCIAL_TITLE_RE = re.compile(
        r'\b(tuition|invoice|billing\s+statement|account\s+statement|amount\s+due|'
        r'balance\s+due|balance|past\s+due|auto-?debit|autopay|payment\s+(?:due|'
        r'reminder|confirmation|received|scheduled)|pay\s+(?:the\s+|your\s+|now|\$)|'
        r'\bbill\b|deposit\s+due|owe[sd]?\b)', re.IGNORECASE)
    # FIX 2a (founder 2026-07-06: "rain jacket led the subject"). A
    # PACKING / GEAR / CLOTHING-PREP instruction is body content, never a
    # headline — even when the parser typed it as an event. Vetoes it as a
    # subject/preheader lead so the picker skips to the next candidate. Pure
    # veto (no flag): worst case a more generic but still-true lead.
    _GEAR_LEAD_RE = re.compile(
        r'send (?:your )?child\b.*\bwearing\b'
        r'|\bwear(?:s|ing)?\b'
        r'|\bdress(?:ed|es)?\b.*\bin\b'
        r'|\bpack\b'
        r'|\bbring\b'
        r'|\blabel(?:led|ed)?\b'
        r'|\bname[\s-]?tags?\b'
        r'|\brain\s+jacket\b'
        r'|\bwater\s+bottle\b'
        r'|\bsunscreen\b'
        r'|\btowels?\b', re.IGNORECASE)
    # A $-amount token to excise from a financial title. Optionally eats a
    # preceding connective ("of $6,060" / "for $40") so the strip doesn't leave
    # a dangling preposition ("Tuition payment of due Aug 1").
    _DOLLAR_AMOUNT_RE = re.compile(
        r'(?:\b(?:of|for|is|:)\s+)?'
        r'(?:\$\s?\d[\d,]*(?:\.\d{1,2})?|\b(?:usd|US\$)\s?\d[\d,]*(?:\.\d{1,2})?)',
        re.IGNORECASE)

    @classmethod
    def _v2_strip_financial_amount(cls, title: str) -> str:
        """If `title` is a BILL/payment title, remove the dollar amount from it
        (the amount stays in the body). Tight bill-keyword gate so kid-event
        titles with an incidental fee are untouched. Idempotent, fail-open.
        Gated on the MONEY_LEAD_GUARD kill switch (default-ON) so one flag
        reverts the whole render-side money rule."""
        try:
            t = title or ''
            if not t.strip():
                return t
            import os as _osm
            if _osm.environ.get('MONEY_LEAD_GUARD', '1').strip().lower() in (
                    '0', 'false', 'no', 'off'):
                return t
            if not cls._FINANCIAL_TITLE_RE.search(t):
                return t
            stripped = cls._DOLLAR_AMOUNT_RE.sub('', t)
            if stripped == t:
                return t
            # tidy doubled spaces + dangling connective punctuation left behind
            stripped = re.sub(r'\(\s*\)', '', stripped)
            stripped = re.sub(r'\s{2,}', ' ', stripped)
            stripped = re.sub(r'\s+([,.;:)])', r'\1', stripped)
            stripped = re.sub(r'(\bof|\bfor|\bis|:|-|–|—)\s*$', '',
                              stripped.strip()).strip(' -–—:,')
            return stripped.strip() or t
        except Exception:
            return title or ''

    def _is_money_item(self, raw_text, item=None) -> bool:
        """True iff this candidate is a money/payment item (for the subject + body
        lead deprioritization). Title + a short description, mirroring the promo
        check. Fail-open (False on any error)."""
        try:
            t = (raw_text or '')
            if isinstance(item, dict):
                t = t + '  ' + str(item.get('description') or item.get('task') or '')[:200]
            return bool(self._MONEY_ITEM_RE.search(t))
        except Exception:
            return False

    def _subject_lead_blocked(self, raw_text, item) -> bool:
        """True when this candidate must NOT lead the subject/headline:
          (a) MARKETING content (reuses the content promo classifier),
          (b) a leading $/payment amount (self-contained regex, no import),
          (c) a LOW-CONFIDENCE item (parser/validator flagged it).
        Pure safety: a blocked lead just falls through to the next eligible
        item, worst case a more generic subject. Fail-open: any error returns
        False (don't block) so the guard can never crash a send."""
        try:
            t = (raw_text or '').strip()
            if not t:
                return True  # nothing to lead with
            # $-lead block is gated on DOLLAR_GUARD_ENABLED, the promo-lead block
            # on MARKETING_CONTENT_GUARD — the SAME flags as the body filters, so
            # a rollback of either rolls back the subject behavior too (founder
            # 2026-06-22). low_confidence stays always-on (pure safety).
            if self._LEADING_DOLLAR_RE.match(t):
                try:
                    from dollar_guard import enabled as _dollar_on
                    if _dollar_on():
                        return True
                except Exception:
                    pass
            # MONEY/PAYMENT item anywhere in the title -> never lead the subject
            # (founder FINAL rule 2026-06-25: a financial item NEVER leads the
            # subject/header). DEFAULT-ON now — NON-destructive (the item still
            # shows in the body; only the subject PICK changes). The MONEY_LEAD_GUARD
            # env var is the kill switch: set it to an off-value (0/false/no/off) to
            # restore money items as eligible subject leads. Read at call time.
            try:
                import os as _osm
                # Use the tight BILL-keyword gate (not the broad $-anywhere
                # _MONEY_ITEM_RE) so a kid event with an incidental fee
                # ("Field Day ($5 fee)") still leads, but an actual bill
                # (tuition / invoice / balance due / payment due) never does.
                if _osm.environ.get('MONEY_LEAD_GUARD', '1').strip().lower() not in (
                        '0', 'false', 'no', 'off') \
                        and bool(self._FINANCIAL_TITLE_RE.search(t)):
                    return True
            except Exception:
                pass
            if isinstance(item, dict) and item.get('low_confidence'):
                return True
            # PACKING/GEAR/CLOTHING-PREP never leads (FIX 2a). Always-on veto —
            # pure safety, no flag: the item still renders in the body, only the
            # subject/preheader PICK skips it for the next eligible candidate.
            try:
                if self._GEAR_LEAD_RE.search(t):
                    return True
            except Exception:
                pass
            try:
                import os as _os
                if _os.environ.get('MARKETING_CONTENT_GUARD', '1').strip().lower() \
                        in ('1', 'true', 'yes', 'on'):
                    from family_filters import is_promotional_content
                    # Judge title + (short) description, same surface the body
                    # guard uses, so a promo whose tell is in the body is blocked.
                    desc = item.get('description') if isinstance(item, dict) else ''
                    desc = str(desc) if isinstance(desc, (str, int, float)) else ''
                    if is_promotional_content((t + '  ' + desc[:300])):
                        return True
            except Exception:
                pass
        except Exception:
            return False
        return False

    def _review_subject_headline(self, base_subject, base_html, parsed_data):
        """Pre-send AI sanity check on the SUBJECT + HEADLINE (founder-first,
        2026-06-13). Returns the subject to send: the original, OR a
        high-confidence corrected subject when the review flags it and
        proposes one. Headline correction is NOT auto-applied (it lives inside
        the assembled HTML); a flagged headline only alerts. Fully fail-open:
        any error returns base_subject unchanged."""
        try:
            import radar_critic
        except Exception:
            return base_subject
        # Resolve the user's email for gating.
        user_email = ''
        try:
            u = self.db.get_user(self.user_id) if self.user_id else None
            user_email = ((u or {}).get('email') or '').strip().lower()
        except Exception:
            pass
        if not radar_critic.subject_review_enabled(user_email):
            return base_subject

        # Extract the hero headline text from the rendered HTML (same anchor
        # the safety gate uses).
        headline = ''
        try:
            m = re.search(r'<h1 class="dn-headline"[^>]*>(.*?)</h1>',
                          base_html or '', re.S)
            if m:
                headline = ' '.join(re.sub(r'<[^>]+>', ' ', m.group(1)).split())
                import html as _html_mod
                headline = _html_mod.unescape(headline)
        except Exception:
            headline = ''

        # Build the top-items list from the buckets the renderer computed.
        top_items = []
        try:
            cached = getattr(self, '_v2_last_buckets', None)
            if cached and len(cached) == 4:
                schedule_changes, actions, this_week, coming_up = cached
                for it in (list(schedule_changes or []) + list(this_week or [])
                           + list(coming_up or []) + list(actions or []))[:12]:
                    if isinstance(it, dict):
                        top_items.append({
                            'title': (it.get('title') or it.get('task')
                                      or it.get('change') or ''),
                            'date': (it.get('date') or it.get('start_time')
                                     or it.get('deadline')),
                        })
        except Exception:
            top_items = []

        try:
            llm_call = radar_critic.build_subject_review_llm_call()
        except Exception:
            llm_call = None
        review = radar_critic.review_subject_headline(
            base_subject, headline, top_items, llm_call=llm_call)

        if review.get('subject_ok') and review.get('headline_ok'):
            return base_subject

        # Flagged: SEND with a founder alert (loosened win-back gate). Apply a
        # corrected SUBJECT when one was proposed (subject drives opens).
        issues = review.get('issues') or []
        new_subject = base_subject
        sub_sugg = review.get('suggested_subject')
        applied = ''
        if (not review.get('subject_ok')) and sub_sugg:
            new_subject = sub_sugg
            applied = (f'\nApplied corrected subject: "{sub_sugg}" '
                       f'(was "{base_subject}").')
        try:
            import notifications
            notifications.send_alert_email(
                f'DailyNest subject/headline review flagged: {user_email}',
                '\n'.join([
                    f'The pre-send review flagged the digest for {user_email} '
                    '(sent anyway, win-back gate):',
                    '',
                    f'SUBJECT: {base_subject}',
                    f'HEADLINE: {headline}',
                    '',
                    'Issues:',
                    *[f'- {i}' for i in issues],
                    (review.get('suggested_headline')
                     and f'\nSuggested headline: {review["suggested_headline"]}'
                     or ''),
                    applied,
                ]))
        except Exception as _ae:
            print(f"[subject-review] founder alert failed (non-fatal): {_ae}")
        print(f"[subject-review] FLAGGED user={user_email} "
              f"subject_ok={review.get('subject_ok')} "
              f"headline_ok={review.get('headline_ok')} "
              f"issues={issues} applied_subject={bool(applied)}")
        return new_subject

    def _v2_subject_voice_candidates(self, parsed_data: Dict) -> list:
        """Normalized candidate dicts for subject_voice, drawn from the SAME
        body-truth survivor set the current subject lever uses.

        Source of truth = self._v2_rendered_op_items (the (kind, item) list of
        every operational row that actually rendered into the body this render,
        post-fold), plus the day's schedule changes (which render in their own
        always-shown block and are not tracked as op rows). An item that did
        not render is never a candidate, so the voice subject can never name
        something absent from the email.

        When the survivor set isn't populated (subject built without a prior
        HTML render — e.g. an isolated unit test), we fall back to the cached
        buckets so the function still works; production always renders HTML
        first, so the survivor path is what ships. Fail-open to [] on error."""
        out: list = []
        try:
            rendered = getattr(self, '_v2_rendered_op_items', None)
            if rendered:
                for kind, it in rendered:
                    if not isinstance(it, dict):
                        continue
                    if kind == 'event':
                        out.append({
                            'kind': 'event',
                            'text': it.get('title') or '',
                            'child_name': (it.get('child')
                                           or it.get('child_name') or ''),
                            'date': it.get('date') or it.get('start_time') or '',
                            'item_type': (it.get('event_type')
                                          or it.get('item_type') or ''),
                        })
                    elif kind == 'action':
                        out.append({
                            'kind': 'action',
                            'text': it.get('task') or it.get('title') or '',
                            'child_name': (it.get('child')
                                           or it.get('child_name') or ''),
                            'date': it.get('deadline') or it.get('date') or '',
                            'item_type': (it.get('item_type')
                                          or it.get('action_type') or ''),
                        })
            else:
                # No survivor set — recompute from cached buckets (unit-test /
                # reordered-pipeline path). No survivor guard here, but the
                # composer still only leads with a clean, confident match.
                cached = getattr(self, '_v2_last_buckets', None)
                if cached and len(cached) == 4:
                    _sc, _acts, _tw, _cu = cached
                else:
                    _sc, _acts, _tw, _cu = self._v2_bucket_items(parsed_data)
                for e in list(_tw or []) + list(_cu or []):
                    out.append({
                        'kind': 'event', 'text': e.get('title') or '',
                        'child_name': (e.get('child')
                                       or e.get('child_name') or ''),
                        'date': e.get('date') or e.get('start_time') or '',
                        'item_type': e.get('event_type') or '',
                    })
                for a in list(_acts or []):
                    out.append({
                        'kind': 'action', 'text': a.get('task') or '',
                        'child_name': (a.get('child')
                                       or a.get('child_name') or ''),
                        'date': a.get('deadline') or a.get('date') or '',
                        'item_type': (a.get('item_type')
                                      or a.get('action_type') or ''),
                    })
            # Schedule changes render in their own block (not op-row tracked);
            # add them so a closure can lead the voice subject.
            cached = getattr(self, '_v2_last_buckets', None)
            _sc = cached[0] if (cached and len(cached) == 4) else None
            if _sc is None:
                _sc, _a2, _t2, _c2 = self._v2_bucket_items(parsed_data)
            for s in list(_sc or []):
                out.append({
                    'kind': 'schedule_change',
                    'text': s.get('change') or s.get('title') or '',
                    'child_name': (s.get('child')
                                   or s.get('child_name') or ''),
                    'date': s.get('date') or '',
                    'item_type': 'schedule_change',
                })
        except Exception as _cand_err:
            print(f"[subject-voice] candidate build skipped "
                  f"(non-fatal): {_cand_err}")
            return []
        return out

    def _v2_registered_kid_first_names(self) -> list:
        """First names of the user's registered kids (for the voice signature).
        Fail-open to []."""
        try:
            children = (self.db.get_user_children(self.user_id)
                        if (self.db and self.user_id) else []) or []
            names = []
            for c in children:
                nm = ((c.get('name') or '').strip().split() or [''])[0]
                if nm and nm not in names:
                    names.append(nm)
            return names
        except Exception:
            return []

    def _v2_compose_voice(self, parsed_data: Dict):
        """Compute the assistant-voice subject + preheader companion.

        Returns (subject_or_None, preheader_or_None). Pure-ish: reads the
        survivor candidates + registered kids, delegates the wording to the
        deterministic subject_voice module, and derives the "Also: ..."
        preheader from the next 1-2 survivors after the chosen lead. Fully
        fail-open — any error returns (None, None) so the caller keeps the
        current subject lever + preheader unchanged."""
        try:
            import subject_voice as _sv
            candidates = self._v2_subject_voice_candidates(parsed_data)
            if not candidates:
                return (None, None)
            kids = self._v2_registered_kid_first_names()
            now_local = self._v2_now_local()
            subject = _sv.compose_subject_voice(candidates, kids, now_local)
            if not subject:
                return (None, None)
            # Preheader companion: the next survivors, excluding the one whose
            # text seeded the subject (best-effort by substring), in the order
            # they'd appear. Fall back to (subject, None) — the caller keeps
            # its existing preheader — if nothing usable remains.
            try:
                lead_low = subject.lower()
                rest = [c for c in candidates
                        if (c.get('text') or '').strip()
                        and (c.get('text') or '').strip().lower()[:18]
                        not in lead_low]
                preheader = _sv.compose_preheader_companion(rest)
            except Exception:
                preheader = None
            return (subject, preheader)
        except Exception as _voice_err:
            print(f"[subject-voice] compose skipped (non-fatal): {_voice_err}")
            return (None, None)

    def _v2_subject_lead(self, parsed_data: Dict) -> str:
        """Open-rate lever: subject LEADS with the soonest EVENT, framed by
        when, plus a count of the rest.

        Shape: "<When>: <clean event title>[ <weekday>] + N more"  e.g.
          "Today: Picture day + 3 more"
          "Tomorrow: Dance with Miss Rachel + 11 more"
          "Coming up: Field Day Fri + 3 more"

        Founder spec (2026-06-13):
          - Lead with EVENTS ONLY. Payment/deadline to-dos never lead the
            subject (they still count toward "+ N more").
          - Soonest first: today -> tomorrow -> nearest future event. A
            same-day schedule change (closure/early dismissal) leads ahead of
            a regular event.
          - Open with a time word: "Today:" / "Tomorrow:" / "Coming up:". The
            last carries the event's weekday since the prefix isn't specific.
          - "+ N more" is the body-true count of everything else; it is
            DROPPED, never guessed, when body truth isn't available.

        The per-day " · <Mon D>" thread stamp is added later by
        _thread_unique_subject (Gmail one-thread-per-day), not here. The title
        is truncated at a WORD boundary so the whole subject stays under
        _SUBJECT_LEAD_MAX while the prefix + suffix survive intact. Falls back
        to the empty-day voice when there is no leadable event.
        """
        # FOUR-SET CONTRACT: reset the chosen-lead identity each render so the
        # enforce path can tell whether the subject's LEAD row was later
        # subtracted. Set to the chosen item's key at the pick below; stays None
        # when no event leads. Output-neutral; read only by the contract check.
        self._v2_subject_lead_key = None
        # Reuse the buckets the HTML generator already computed.
        cached = getattr(self, '_v2_last_buckets', None)
        if cached and len(cached) == 4:
            schedule_changes, actions, this_week, coming_up = cached
        else:
            schedule_changes, actions, this_week, coming_up = \
                self._v2_bucket_items(parsed_data)

        _now = self._v2_now_local()
        today_str = _now.strftime('%Y-%m-%d')
        tomorrow_str = (_now + timedelta(days=1)).strftime('%Y-%m-%d')
        time_aware = self._v2_marquee_time_aware()

        # "+ N more" = the BODY-TRUE rest, after the lead item.
        #
        # VERIFIED RISK (founder): the raw bucket lengths OVERSTATE — the
        # render-stage folds (honoree / camp / same-source) and the final
        # byte-budget trim collapse or remove rows AFTER the buckets are
        # cached, so a bucket-derived count can claim "+12 more" while the body
        # shows ~4 folded rows. A specific-but-wrong count is the exact error
        # we cannot ship.
        #
        # _generate_html_v2 runs BEFORE _generate_subject in generate_and_send
        # and records the count of operational rows that actually survive into
        # the FINAL html (post-fold, post-trim). We consume that body truth
        # here. If it isn't available (subject built without a prior HTML
        # render — e.g. an isolated unit test, or a future caller that reorders
        # the pipeline), we DROP the count entirely rather than risk a wrong
        # one: a subject with no count is fine; a wrong count is not.
        rendered_available = bool(getattr(
            self, '_v2_rendered_count_available', False))
        rendered_count = int(getattr(self, '_v2_rendered_op_row_count', 0) or 0)

        def _clean(text: str, kid: str, item=None) -> str:
            t = self._v2_strip_trailing_date((text or '').strip())
            # Strip ONLY a leading "<Name> <separator> " prefix that is pure
            # render noise (e.g. "Benny -- Crazy Hat Day", "Family: Closing
            # Assembly"). Unlike the body's _v2_strip_kid_prefix, we do NOT
            # touch a possessive ("Benny's party" stays — there is no kid pill
            # in a subject line, so the name is meaningful content there).
            try:
                m = re.match(r'^\s*[A-Za-z][\w.\'-]*\s+(?:--|—|–)\s+(\S.*)$', t)
                if m:
                    t = m.group(1).strip()
            except Exception:
                pass
            # Emoji / em-dash / SHOUT / address garbage at the single chokepoint.
            t = self._v2_sanitize_title(t)
            # CHANGE 1 (PROGRAM_PREFIX_ENABLED): apply the SAME program-name
            # prefix as the body rows so the subject lead / preheader read
            # identically. Runs AFTER sanitize so the "Org: title" colon prefix
            # is applied last. off_passthrough=True: the subject applied no
            # prefix before this change, so a dark flag is a true no-op.
            t = self._v2_prefix_program(t, text, item or {}, kid=kid,
                                        off_passthrough=True)
            return (t or '').strip()

        def _is_real_kid(kid: str) -> bool:
            k = (kid or '').strip().lower()
            return bool(k) and k not in ('family', 'unknown', 'both', '')

        lead_text = None
        when = None  # 'today' | 'tomorrow' | 'Mon Jun 16' style label

        def _day_label(iso: str) -> str:
            try:
                dt = datetime.strptime((iso or '')[:10], '%Y-%m-%d')
            except Exception:
                return ''
            if dt.strftime('%Y-%m-%d') == today_str:
                return 'today'
            if dt.strftime('%Y-%m-%d') == tomorrow_str:
                return 'tomorrow'
            return dt.strftime('%a %b %-d')

        # EVENT-LED, SOONEST-FIRST (founder spec 2026-06-13).
        # The subject leads with the soonest EVENT only. Payment/deadline
        # to-dos NEVER lead the subject (they still count toward "+ N more").
        # Candidates: schedule changes (day-of disruptions, event-like) and
        # real events (today still-live, tomorrow, future). We pick the
        # nearest, frame it with a WHEN prefix (Today: / Tomorrow: / Coming
        # up:), and append the body-true rest count.
        def _days_away(iso: str):
            try:
                dt = datetime.strptime((iso or '')[:10], '%Y-%m-%d')
            except Exception:
                return None
            return (dt.date() - _now.date()).days

        candidates = []  # (days_away, type_rank, order, raw, kid, iso, src_item)
        _order = 0
        # Schedule changes — today + future (a closure/early dismissal is a
        # real day-of event, not a to-do, so it may lead).
        for s in (schedule_changes or []):
            iso = (s.get('date') or '')
            da = _days_away(iso)
            if da is None or da < 0:
                continue
            candidates.append((da, 0, _order,
                               s.get('change') or s.get('title') or '',
                               s.get('child'), iso, s))
            _order += 1
        # Events — today (time-aware live filter), tomorrow, future.
        for e in (this_week or []):
            iso = (e.get('date') or '')
            da = _days_away(iso)
            if da is None or da < 0:
                continue
            if da == 0 and time_aware and not self._v2_marquee_still_live(
                    e, True, _now):
                continue
            candidates.append((da, 1, _order, e.get('title') or '',
                               e.get('child') or e.get('child_name'), iso, e))
            _order += 1
        # Far-future events that bucketed into Coming Up.
        for e in (coming_up or []):
            iso = (e.get('date') or e.get('start_time') or '')
            da = _days_away(iso)
            if da is None or da < 0:
                continue
            candidates.append((da, 1, _order, e.get('title') or '',
                               e.get('child') or e.get('child_name'), iso, e))
            _order += 1

        # Soonest first; same-day -> schedule change before event; then stable.
        candidates.sort(key=lambda c: (c[0], c[1], c[2]))

        # SUBJECT-LINE GUARD: never LEAD with a marketing item, a leading
        # $/payment amount, or a low-confidence item. Skip a blocked candidate
        # and fall through to the next eligible event; if every candidate is
        # blocked, lead_text stays None and we use the clean generic voice.
        # HIDE_AUTHORITY_ENABLED (default OFF): don't LEAD the subject with an
        # EVENT that did not survive into the rendered body (dropped by LUP /
        # render-sanity / the hide-screen). Same availability fallback as the
        # "+ N more" count: only apply when the body-truth survivor set is
        # available (rendered_available) — otherwise skip the screen so the
        # subject is never wrongly suppressed. Schedule-change candidates
        # (type_rank 0) render in their own always-shown block and are NOT
        # tracked as op rows, so they are EXEMPT from this event-row screen.
        try:
            _ha_subject = _hide_authority_enabled() and rendered_available
        except Exception:
            _ha_subject = False
        _rendered_event_ids = (
            self._v2_rendered_event_ids() if _ha_subject else None)

        chosen_iso = None
        for da, _rank, _o, raw, kid, iso, src in candidates:
            if self._subject_lead_blocked(raw, src):
                continue
            if _rendered_event_ids is not None and _rank == 1:
                _eid = ''
                for _k in ('event_id', '_event_id', 'id'):
                    _v = (src or {}).get(_k)
                    if _v:
                        _eid = str(_v)
                        break
                # Only suppress when we can positively identify the event AND it
                # is absent from the rendered set. An event with no id can't be
                # proven non-rendered, so we allow it (never over-suppress).
                if _eid and _eid not in _rendered_event_ids:
                    print(f"[hide-authority] subject-lead skip non-rendered "
                          f"event id={_eid[:8]} title={(raw or '')[:60]!r}")
                    continue
            cleaned = self._v2_strip_session_qualifier(_clean(raw, kid, src))
            if not cleaned:
                continue
            # DOLLAR SANITY GUARD (Class I incident: a garbled "$35,771.09"
            # led a digest subject; real amount was $326.09). The subject is
            # the one place a wrong number is catastrophic, so we never LEAD
            # with a figure that is implausibly large or shows a
            # digit-concatenation signature. Safe-degrade: strip the bad
            # figure from the lead rather than skip the event entirely, so the
            # parent still sees the event -- just without the wrong number.
            try:
                from dollar_guard import (headline_amount_verdict,
                                          strip_suspicious_amount, enabled)
                verdict = headline_amount_verdict(cleaned) if enabled() \
                    else {'ok': True}
                if not verdict.get('ok'):
                    print(f"[dollar-guard] subject lead flagged "
                          f"({verdict.get('reason')}, amount="
                          f"{verdict.get('amount')}): {cleaned!r}")
                    cleaned, _stripped = strip_suspicious_amount(cleaned)
                    cleaned = (cleaned or '').strip()
                    if not cleaned:
                        continue
            except Exception as _dg_err:
                print(f"[dollar-guard] subject check skipped "
                      f"(non-fatal): {_dg_err}")
            lead_text = cleaned
            chosen_iso = iso
            # FOUR-SET CONTRACT: remember which item the subject leads with, so
            # an enforce subtraction of that exact row swaps the subject to the
            # fallback rather than leaving it naming a row the reader can't find.
            try:
                self._v2_subject_lead_key = _assembly_item_key('event', src)
            except Exception:
                self._v2_subject_lead_key = None
            break

        # No leadable EVENT. Founder rule: the subject leads with events only,
        # so we do NOT fall back to a to-do here. Clean empty-day voice instead.
        if not lead_text:
            return "Your day's clear"

        # WHEN prefix from the chosen event's distance.
        chosen_da = _days_away(chosen_iso)
        if chosen_da == 0:
            prefix = "Today: "
            when_suffix = ""
        elif chosen_da == 1:
            prefix = "Tomorrow: "
            when_suffix = ""
        else:
            prefix = "Coming up: "
            # The "Coming up:" prefix isn't date-specific, so name the weekday.
            try:
                when_suffix = " " + datetime.strptime(
                    (chosen_iso or '')[:10], '%Y-%m-%d').strftime('%a')
            except Exception:
                when_suffix = ""

        # "+ N more" = the BODY-TRUE rest (rendered rows minus the lead). When
        # the body truth isn't available we OMIT the count — never guess it
        # from raw buckets. Clamp >=0 so a single-row body never makes "+0".
        if rendered_available:
            rest = max(0, rendered_count - 1)
            count_part = f" + {rest} more" if rest >= 1 else ""
        else:
            count_part = ""
        suffix = f"{when_suffix}{count_part}"

        # Truncate the TITLE at a word boundary so the WHOLE subject (prefix +
        # title + suffix) stays under budget while prefix + suffix survive whole.
        #
        # SUBJECT COMPLETENESS (CONTENT_QUALITY_FIXES, 2026-07-10). A real
        # subject shipped "Louie: Dress camper in pajamas (and optionally...."
        # — an ellipsis inside an unclosed parenthetical. The mechanical subject
        # path must obey the SAME completeness rules the preheader got: no
        # ellipsis, no dangling connector, drop an unclosed '(' aside, retreat to
        # a clause boundary. preheader_clean does all four. Flag OFF =
        # byte-identical to the old truncate_at_word (with its trailing ellipsis).
        # The voice subject path is unaffected (no-ellipsis by contract already).
        budget = max(8, self._SUBJECT_LEAD_MAX - len(prefix) - len(suffix))
        if _content_quality_fixes_enabled():
            lead = preheader_clean(lead_text, budget)
        else:
            lead = truncate_at_word(lead_text, max(8, budget))
        return f"{prefix}{lead}{suffix}".strip()

    def _v2_subject_for_v3_empty(self, state: str) -> str:
        """Forward-looking subject for the three v3 empty states.

        Names the next upcoming item from the appropriate forward stash:
          today_empty_with_tomorrow -> tomorrow's items
          today_empty_no_tomorrow   -> day-after-tomorrow onward
          tomorrow_empty            -> later-tonight (if any) + day-after onward

        Events preferred over actions when both exist (events are the more
        salient subject anchor for parents). Falls back to a "DailyNest ·
        May 9" date stamp when every forward stash is empty.
        """
        events: list = []
        actions: list = []
        date_word = None  # 'tomorrow' for the with_tomorrow state, else None

        if state == DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW:
            events = list(getattr(self, '_v2_tomorrow_events', []) or [])
            actions = list(getattr(self, '_v2_tomorrow_actions', []) or [])
            date_word = 'tomorrow'
        elif state == DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW:
            events = list(getattr(self, '_v2_after_tomorrow_events', []) or [])
            actions = list(getattr(self, '_v2_after_tomorrow_actions', []) or [])
        elif state == DIGEST_STATE_TOMORROW_EMPTY:
            events = (
                list(getattr(self, '_v2_later_tonight_events', []) or [])
                + list(getattr(self, '_v2_after_tomorrow_events', []) or [])
            )
            actions = list(getattr(self, '_v2_after_tomorrow_actions', []) or [])

        events.sort(key=lambda e: (e.get('date') or ''))
        actions.sort(key=lambda a: (a.get('deadline') or ''))

        def _kid_suffix(item: Dict) -> str:
            kid = (item.get('child') or '').strip()
            if kid and kid.lower() not in ('family', 'unknown', 'both', ''):
                return f" for {kid}"
            return ''

        def _date_suffix(iso: str) -> str:
            if date_word:
                return f" {date_word}"
            try:
                ev_dt = datetime.strptime((iso or '')[:10], '%Y-%m-%d')
                return f" on {ev_dt.strftime('%a %b %-d')}"
            except Exception:
                return ''

        if events:
            ev = events[0]
            raw_title = (ev.get('title') or '').strip()
            title = truncate_at_word(self._v2_strip_trailing_date(raw_title), 80) or 'Today'
            return f"DailyNest: {title}{_kid_suffix(ev)}{_date_suffix(ev.get('date'))}."
        if actions:
            a = actions[0]
            raw_task = (a.get('task') or '').strip()
            task = truncate_at_word(self._v2_strip_trailing_date(raw_task), 80) or 'On deck'
            kid = _kid_suffix(a)
            if date_word:
                return f"DailyNest: {task}{kid} by {date_word}."
            try:
                d_dt = datetime.strptime((a.get('deadline') or '')[:10], '%Y-%m-%d')
                return f"DailyNest: {task}{kid} by {d_dt.strftime('%a %b %-d')}."
            except Exception:
                return f"DailyNest: {task}{kid}."

        # Truly nothing upcoming anywhere in the user's data.
        return f"DailyNest · {self._v2_now_local().strftime('%b %-d')}"

    @staticmethod
    def _v2_strip_trailing_date(title: str) -> str:
        """Delegate to title_utils.strip_trailing_time_ref — single
        source of truth for the cleaning regex. Kept as a method for
        backwards-compat with existing call sites; new code can import
        directly from title_utils.

        Also applies the financial amount-strip (founder FINAL rule
        2026-06-25): a shown BILL title drops its dollar figure. Tight
        bill-keyword gate + MONEY_LEAD_GUARD kill switch — a non-bill
        title is returned untouched."""
        from title_utils import strip_trailing_time_ref
        res = strip_trailing_time_ref(title)
        if not res:
            return res  # preserve None / '' passthrough
        return DigestSender._v2_strip_financial_amount(res)

    @staticmethod
    def _v2_strip_session_qualifier(title: str) -> str:
        """Drop a trailing season/session qualifier that reads as noise in a
        subject line. "Dance with Miss Rachel Winter/Spring Session" ->
        "Dance with Miss Rachel".

        Conservative on purpose (subject lines are zero-error): only strips a
        trailing season PAIR (e.g. "Winter/Spring", optionally + a session
        word), OR a single season followed by an EXPLICIT session word
        (e.g. "Spring Session"). A lone season that is meaningful content is
        left intact — "Spring Concert" and a bare trailing "Spring" both
        survive untouched.
        """
        if not title:
            return title or ''
        seasons = r'(?:winter|spring|summer|fall|autumn)'
        sess = (r'(?:session|sessions|term|semester|'
                r'program|programs|series|registration)')
        t = title.rstrip()
        # season PAIR (+ optional session word): "Winter/Spring", "Fall & Winter Term"
        t2 = re.sub(rf'\s+{seasons}\s*[/&]\s*{seasons}(?:\s+{sess})?\s*$',
                    '', t, flags=re.IGNORECASE)
        if t2 != t:
            return t2.rstrip(' -–—/&,').strip()
        # single season + EXPLICIT session word: "Spring Session"
        t3 = re.sub(rf'\s+{seasons}\s+{sess}\s*$', '', t, flags=re.IGNORECASE)
        if t3 != t:
            return t3.rstrip(' -–—/&,').strip()
        return t

    def _roster_prefix_cache(self) -> list:
        """Return all registered kid name variants for this user
        (full name + first token) as a flat list. Cached on the
        renderer instance — called once per render's first strip,
        re-used on every subsequent strip. Used by
        _v2_strip_kid_prefix to clean a leading "Name -- " prefix
        even when the row is wrongly attributed to a different kid
        (kid pill carries the row's stored attribution; the prefix
        is always render noise regardless).
        """
        if hasattr(self, '_roster_prefix_list'):
            return self._roster_prefix_list
        out: list = []
        seen: set = set()
        try:
            children = (self.db.get_user_children(self.user_id)
                        if (self.db and self.user_id) else []) or []
            for c in children:
                cname = (c.get('name') or '').strip()
                if not cname:
                    continue
                if cname.lower() not in seen:
                    seen.add(cname.lower())
                    out.append(cname)
                first = cname.split()[0]
                if first and first.lower() not in seen:
                    seen.add(first.lower())
                    out.append(first)
        except Exception as e:
            print(f"[_roster_prefix_cache] lookup failed: {e}")
        self._roster_prefix_list = out
        return out

    def _v2_strip_kid_prefix(self, title: str, kid_name: str) -> str:
        """Strip a redundant leading kid-name prefix from an event title.

        The parser sometimes produces titles like "Lucie -- Pre-K Rooftop
        Welcome" where the kid name appears in the title AND will appear
        in the kid pill rendered next to it. The duplication reads as
        sloppy and the double dashes read as typo. Stripped at render
        time only — parser output is preserved for /k/<name> and the
        Saturday recap, which read titles directly.

        Defensive against several separator variants the parser has
        produced: ' -- ', ' - ', ' — ' (em-dash), ' – ' (en-dash), ': '.
        Case-insensitive on the kid name. Falls back to first-token
        match (e.g. parser produced "Jack S." but registered as "Jack").

        Generic-label backstop (Family / Unknown / Both): the parser
        prompt at claude_parser.py:975 used to instruct the model to
        prepend the child label to every title, which produced
        polluted titles like "Family -- Closing Assembly" for
        Family-attributed events. The prompt was fixed, but rows
        already in pending_events still carry the prefix. The
        generic-label pass (pass 3 below) strips a leading
        "Family --" / "Unknown --" / "Both --" token regardless of
        the kid attribution. Running it unconditionally also catches
        the case where parser output had child='Family',
        title='Family -- X' and a downstream validator re-attributed
        the row to a specific kid without touching the title (e.g.
        _enforce_title_name_routing promoting Family to Bodie because
        'Bodie' appeared as a whole-word match elsewhere in the
        title). We do NOT mangle a legitimate "Family BBQ" title
        because the strip pattern requires the leading
        "Family"/"Unknown"/"Both" word to be followed by a
        dash/colon separator — "Family BBQ" has no separator, so it
        passes through unchanged.
        """
        if not title or not kid_name:
            return title
        kid = (kid_name or '').strip()
        import re as _re
        result = title
        is_generic = (not kid) or kid.lower() in ('family', 'unknown', 'both')

        # Pass 1 + 3 — delegate the leading prefix strip to the shared
        # helper in title_utils. Single source of truth: write-time
        # (database.add_pending_event) and this render-time backstop
        # call the same code so the two paths can't drift. Candidates
        # are the row's kid first (most common case), then every other
        # registered kid in the user's roster (covers wrongly-attributed
        # rows). Generic labels (Family/Unknown/Both) are handled by
        # the helper's strip_generic_label_prefix path inside
        # clean_event_title — runs regardless of named-kid match.
        from title_utils import clean_event_title
        candidates: list = []
        seen: set = set()
        def _add(name: str):
            n = (name or '').strip()
            if not n:
                return
            low = n.lower()
            if low in seen or low in ('family', 'unknown', 'both'):
                return
            seen.add(low)
            candidates.append(n)
        if not is_generic:
            _add(kid)
            _add(kid.split()[0])
        for known in self._roster_prefix_cache():
            _add(known)

        cleaned, _matched_name, _matched_generic = clean_event_title(
            result, candidates
        )
        if cleaned != result and cleaned.strip():
            result = cleaned.strip()

        # Pass 2 — named-kid mid-string possessive. Catches action-item
        # phrasings like "RSVP for Jack's After School Practice" where
        # the kid name sits inside a verb construction. Strip "Jack's "
        # to get "RSVP for After School Practice." The kid pill carries
        # the ownership signal already. Only runs for named kids. Kept
        # local to the renderer because it's display-only (an action
        # item's task field shouldn't change in storage just because
        # the renderer wants the kid name out of the sentence).
        if not is_generic:
            for candidate in (kid, kid.split()[0]):
                esc = _re.escape(candidate)
                # \b<name>['’]s\s+  — possessive form followed by whitespace.
                # Only one substitution per pass to avoid over-stripping.
                pattern = r'\b' + esc + r"['’]s\s+"
                stripped = _re.sub(pattern, '', result, count=1, flags=_re.IGNORECASE)
                if stripped != result and stripped.strip():
                    result = stripped.strip()
                    break

        # Pass 3 (generic-label backstop) was inlined into the
        # clean_event_title call above — strip_generic_label_prefix runs
        # there as part of the same helper, so a polluted title like
        # "Family -- Grassroots Grocery volunteer" gets cleaned in the
        # Pass 1+3 delegation without needing a separate pass here.

        return result

    # Words dropped before the action-vs-event token-overlap test. Generic
    # connective/stopwords + theme-day noise ("themed outfit", "wear your
    # color", "Theme Day") so a to-do that only RESTATES a theme-day event
    # collapses to the same significant tokens the event carries. Action
    # verbs (bring/pay/send) are deliberately NOT here — they carry the
    # distinguishing ask that keeps "Bring $5 for the bake sale" alive.
    _RESTATE_NOISE_WORDS = frozenset({
        'the', 'a', 'an', 'and', 'or', 'for', 'to', 'of', 'in', 'on', 'at',
        'with', 'your', 'their', 'his', 'her', 'please', 'is',
        'day', 'theme', 'themed', 'outfit', 'outfits', 'wear', 'wearing',
        'dress', 'dressed', 'color', 'colors', 'colour', 'colours', 'spirit',
    })

    @staticmethod
    def _restate_kid_set(v):
        """Name tokens for kid attribution, dropping generic labels."""
        return {t for t in re.split(r'[^a-z0-9]+', (v or '').lower())
                if t and t not in ('family', 'both', 'unknown')}

    def _restate_sig_tokens(self, text):
        """Significant tokens of a title/task after stripping the kid prefix,
        lowercasing, and removing connective + theme-noise words."""
        cleaned = self._v2_strip_kid_prefix((text or '').strip(), 'Family')
        toks = [t for t in re.split(r'[^a-z0-9$]+', cleaned.lower()) if t]
        return {t for t in toks if t not in self._RESTATE_NOISE_WORDS}

    @staticmethod
    def _restate_is_salient_token(t):
        """A SALIENT token carries recoverable information a parent would lose
        if we dropped the action: money ($30), a bare quantity/number (30), or
        a time (8am, 3:00pm, 15:00). Used to make the restate-suppressor
        information-lossless: an action whose residual-over-the-event tokens
        include any salient token is KEPT, never suppressed."""
        if not t:
            return False
        if t.startswith('$'):                                  # money: $30, $5
            return True
        if re.fullmatch(r'\d+', t):                            # quantity/number
            return True
        if re.fullmatch(r'\d{1,2}(:\d{2})?(am|pm)', t):        # time: 8am, 3:00pm
            return True
        if re.fullmatch(r'\d{1,2}:\d{2}', t):                  # time: 15:00
            return True
        return False

    def _v2_suppress_action_restating_event(self, actions, events):
        """Render-only dedupe: drop a DATED action when a same-date event
        with overlapping kid attribution already says everything the action
        says. Event wins (the action adds nothing).

        INFORMATION-LOSSLESS BY CONSTRUCTION. Suppress ONLY when (a) the
        action's significant tokens are a HIGH-overlap subset of the event's
        (>= 0.8 present, >= 2 shared) AND (b) the action's residual tokens
        (its significant tokens NOT in the event) contain NO salient token
        (money / quantity / time). If the action carries a unique salient
        detail the event lacks, it is KEPT — a parent never loses "$30" or
        "9am". Examples:
          - KEEP "Bring $5 for the bake sale" under event "Bake Sale"
            (0.66 overlap AND residual has '$5').
          - KEEP "Fifth grade moving up ceremony $30" under "Fifth Grade
            Moving Up Ceremony" (0.83 overlap but residual '$30' is salient).
          - SUPPRESS "Red, white, and blue themed outfit" (Lucie, 7/2) under
            "Ramapo Red, White & Blue Day" — residual empty, pure restatement.
        Gated by the caller under todo_surface_enabled; the stored row is
        untouched. Fail-open: any error returns actions unchanged."""
        try:
            if not actions or not events:
                return actions
            # Pre-index events by date for a cheap same-date lookup.
            ev_by_date = {}
            for e in events:
                if not isinstance(e, dict):
                    continue
                d = (e.get('date') or '')[:10]
                if d:
                    ev_by_date.setdefault(d, []).append(e)
            if not ev_by_date:
                return actions
            kept = []
            dropped = 0
            for a in actions:
                if not isinstance(a, dict):
                    kept.append(a)
                    continue
                d = (a.get('deadline') or '')[:10]
                same_day = ev_by_date.get(d) if d else None
                if not same_day:
                    kept.append(a)
                    continue
                a_toks = self._restate_sig_tokens(a.get('task') or '')
                if len(a_toks) < 2:
                    kept.append(a)                     # too little signal to judge
                    continue
                a_kids = self._restate_kid_set(
                    a.get('child') or a.get('child_name') or '')
                suppress = False
                for e in same_day:
                    e_kids = self._restate_kid_set(
                        e.get('child') or e.get('child_name') or '')
                    kid_ok = (not a_kids) or (not e_kids) or bool(a_kids & e_kids)
                    if not kid_ok:
                        continue
                    e_toks = self._restate_sig_tokens(e.get('title') or '')
                    if not e_toks:
                        continue
                    shared = a_toks & e_toks
                    if len(shared) >= 2 and (len(shared) / len(a_toks)) >= 0.8:
                        # Lossless guard: never drop an action whose residual
                        # (tokens the event doesn't already carry) holds a
                        # salient detail (money / quantity / time).
                        residual = a_toks - e_toks
                        if any(self._restate_is_salient_token(t) for t in residual):
                            continue                   # keep — action adds info
                        suppress = True
                        break
                if suppress:
                    dropped += 1
                    continue
                kept.append(a)
            if dropped:
                print(f"[v2 action-restates-event] suppressed {dropped} dated "
                      f"to-do(s) already covered by a same-date event")
            return kept
        except Exception as _e:
            print(f"[v2 action-restates-event] skipped (non-fatal): {_e}")
            return actions

    def _cap_priority_on(self) -> bool:
        """Instance shim for _cap_priority_enabled — reads the render's cached
        user email (falls back to '' → allowlist miss → OFF). Fail-open OFF."""
        try:
            return _cap_priority_enabled(getattr(self, '_cached_user_email', '') or '')
        except Exception:
            return False

    def _v2_item_priority(self, item):
        """General importance sort key for a digest row — event OR to-do.
        LOWER tuple sorts FIRST (most important). Tiers, highest first:
        money > medical > registration/deadline > forms/setup > RSVP >
        camp-start(first-day/milestone cue) > other. Date-proximity is the
        first tiebreak (sooner survives), then urgency (high>med>low), then
        the priority flag. Content match is case-insensitive over the row's
        text — a to-do's 'task' or an event's 'title'. Fail-open: any error
        returns the lowest tier + farthest date so the row keeps a stable
        low rank (never crashes a render).

        This is a KEEP-SET selector (WHICH rows survive a cap), NOT a display
        order — callers render survivors chronologically (mirror
        _v2_promote_near_term_kids). One key shared by: the undated 'Ongoing'
        section (always), the rest_actions cap, and the byte-ladder trim order
        (the last two gated by CAP_PRIORITY_ENABLED). Generalizes the retired
        _v2_undated_priority; the caller appends the original index for a
        stable/deterministic sort."""
        try:
            text = (item.get('task') or item.get('title') or '').lower()
            tier = 10
            if re.search(r'\bpay\b|\$\s?\d|balance|payment (due|owed)|invoice|amount due|tuition|deposit', text):
                tier = 100                                 # MONEY
            elif re.search(r'medical|health form|immuniz|medication|vaccine|physical form', text):
                tier = 90                                  # MEDICAL/HEALTH
            elif re.search(r'\bregister\b|\benroll\b|spots? left|first-come|deadline|sign[ -]?up|registration', text):
                tier = 80                                  # REGISTRATION/DEADLINE
            elif re.search(r'\bform\b|\bsubmit\b|set ?up|portal|return the|permission', text):
                tier = 60                                  # FORMS/SETUP
            elif re.search(r'\brsvp\b|birthday party|invitation', text):
                tier = 50                                  # RSVP/PARTY
            elif re.search(r'\bcamp\b', text) and re.search(
                    r'first day|opening day|orientation|day one|first bus|'
                    r'starts?\b|begins?\b', text):
                tier = 40                                  # CAMP-START milestone
            date_key = (item.get('deadline') or item.get('date')
                        or item.get('start_time') or '')[:16] or '9999-99-99'
            urg = (item.get('urgency') or '').strip().lower()
            urg_rank = {'high': 0, 'medium': 1, 'low': 2}.get(urg, 2)
            prio = 0 if item.get('priority') else 1        # priority=True first
            return (-tier, date_key, urg_rank, prio)
        except Exception:
            return (-10, '9999-99-99', 2, 1)

    def _v2_keep_by_priority(self, items, cap):
        """Keep the top-`cap` rows by _v2_item_priority (most important first),
        then return them in CHRONOLOGICAL display order. Mirrors
        _v2_promote_near_term_kids (keep-set by rank, display by date). Callers
        gate on CAP_PRIORITY_ENABLED; the plain [:cap] slice is the OFF path.
        Fail-open: any error -> plain chronological cap (today's behavior)."""
        try:
            if len(items) <= cap:
                return list(items)
            ranked = sorted(enumerate(items),
                            key=lambda ix: (self._v2_item_priority(ix[1]), ix[0]))
            keep = [it for _, it in ranked[:cap]]
            return sorted(keep, key=lambda a: (
                (a.get('deadline') or a.get('date') or a.get('start_time') or '9999')[:16]))
        except Exception as _e:
            print(f"[v2 keep-by-priority] failed, plain cap: {_e}")
            return list(items)[:cap]

    def _v2_kid_pill_colors(self, kid_name: str) -> dict:
        """Resolve a kid name to {bg, fg} colors. Family / unknown gets
        the neutral cream pill. Registered kids get a stable color from
        KID_PILL_PALETTE based on registration order in the children
        table — same kid always renders in the same color across
        digests. Builds the lookup map lazily and caches it on self.
        """
        name_clean = (kid_name or '').strip()
        if not name_clean or name_clean.lower() in ('family', 'unknown', 'both'):
            return KID_PILL_FAMILY

        if not hasattr(self, '_kid_color_idx_cache'):
            self._kid_color_idx_cache = {}
            try:
                children = self.db.get_user_children(self.user_id) if (self.db and self.user_id) else []
                for i, c in enumerate(children):
                    cname = (c.get('name') or '').strip()
                    if not cname:
                        continue
                    self._kid_color_idx_cache[cname.lower()] = i
                    first = cname.split()[0].lower()
                    if first not in self._kid_color_idx_cache:
                        self._kid_color_idx_cache[first] = i
            except Exception:
                pass

        idx = self._kid_color_idx_cache.get(name_clean.lower())
        if idx is None:
            # Try first-token fallback (e.g. parser produced "Jack S." → match "Jack")
            first = name_clean.split()[0].lower()
            idx = self._kid_color_idx_cache.get(first)
        if idx is None:
            return KID_PILL_FAMILY
        return KID_PILL_PALETTE[idx % len(KID_PILL_PALETTE)]

    def _v2_kid_pill(self, kid_name: str) -> str:
        """Render a kid attribution pill — sentence case, soft tinted bg
        from the editorial palette, no border. Reads as a name, not a
        category label (compare to the eyebrow style, which is uppercase
        + letter-spaced for category use).

        Comma-separated values render as MULTIPLE pills, side by side
        with a 4px gap. Used for multi-kid same-school events (May 8
        2026 — Neha's Bodie + Lyla both at ECFS): a school-wide notice
        gets tagged 'Bodie,Lyla' by the routing pass and surfaces
        here as two adjacent pills. Single-value calls behave exactly
        as before — back-compat preserved.
        """
        name = (kid_name or 'Family').strip()
        if ',' in name:
            parts = [p.strip() for p in name.split(',') if p.strip()]
            parts = [p for p in parts if p.lower() not in ('', 'unknown')]
            if len(parts) >= 2:
                # P-6 (design review): a hairline mute dot separates adjacent
                # pills. Visible + text-extractable, so it also fixes the P-4
                # problem — extraction reads "Chloe · Daniel" (two names), not
                # "Chloe Daniel" (one). The spaces around the dot keep the two
                # names as separate tokens for the spot-check AI. Supersedes the
                # P-4 hidden separator; the P-4 plaintext ' & ' join stands.
                _sep = ('<span style="color:#C9C2B5;padding:0 2px;"> · </span>')
                return _sep.join(self._v2_kid_pill(p) for p in parts)
            if len(parts) == 1:
                name = parts[0]
            else:
                name = 'Family'
        if name.lower() in ('', 'unknown', 'both'):
            name = 'Family'
        colors = self._v2_kid_pill_colors(name)
        return (
            f'<span style="display:inline-block;background:{colors["bg"]};'
            f'color:{colors["fg"]};'
            f'font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
            f'font-size:11px;font-weight:600;letter-spacing:0;'
            f'padding:3px 11px;border-radius:100px;margin-right:6px;'
            f'vertical-align:1px;">{_esc(name)}</span>'
        )

    def _v2_eyebrow(self, label: str) -> str:
        return (
            f'<div style="font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
            f'font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;'
            f'text-transform:uppercase;margin:34px 0 14px 0;">{_esc(label)}</div>'
        )

    @staticmethod
    def _v2_date_eyebrow(date_label: str) -> str:
        """The small uppercase date eyebrow above an event/action row title.
        Returns '' when there is no date label (Today/Tomorrow rows) so an EMPTY
        eyebrow div never emits a dead ~6px gap that reads as uneven spacing
        against dated rows (P-7)."""
        label = (date_label or '').strip()
        if not label:
            return ''
        return (
            '<div style="font-family:Nunito,sans-serif;font-size:11px;'
            'font-weight:800;color:#8a8a94;letter-spacing:1.6px;'
            'text-transform:uppercase;margin:0 0 6px 0;">'
            f'{_esc(label)}</div>'
        )

    def _v2_render_undated_block(self, parsed_data: Dict) -> str:
        """S5: the date-provenance guard strips a GUESSED date (_date_stripped)
        rather than show a fabricated day. This renders those items in a visible
        'Date to confirm' section so they never silently vanish. Returns '' when
        there are none — dormant unless the guard is active (founder-gated)."""
        try:
            items = [e for e in (parsed_data.get('events') or [])
                     if isinstance(e, dict) and e.get('_date_stripped')
                     and not e.get('dismissed_at') and not e.get('hidden_at')]
            if not items:
                return ''
            rows = []
            for e in items:
                title = self._v2_sanitize_title(
                    self._v2_strip_trailing_date(e.get('title') or 'Event')) or 'Event'
                kid = (e.get('child') or e.get('child_name') or '').strip()
                kid_tag = ''
                if kid and kid.lower() not in ('family', 'both', 'unknown'):
                    kid_tag = (f' <span style="color:#8E8E93;font-size:12px;">· '
                               f'{_esc(kid)}</span>')
                gid = e.get('source_email_id') or e.get('gmail_id') or ''
                link = ''
                if gid and getattr(self, 'user_id', None):
                    url = signed_email_url(self.base_url, self.user_id, gid)
                    link = (f' &nbsp;<a href="{url}" style="color:#AEAEB2;font-size:11px;'
                            f'text-decoration:underline;letter-spacing:0.3px;">See email</a>')
                rows.append(
                    '<div style="font-family:Nunito,-apple-system,BlinkMacSystemFont,'
                    'Helvetica,Arial,sans-serif;font-size:14px;color:#3A3A3C;'
                    'line-height:1.5;padding:7px 0;border-bottom:1px solid #E4DCD0;">'
                    f'{_esc(title)}{kid_tag}{link}</div>')
            intro = (
                '<div style="font-family:Nunito,-apple-system,BlinkMacSystemFont,'
                'Helvetica,Arial,sans-serif;font-size:13px;color:#8E8E93;'
                'margin:0 0 8px 0;">We couldn\'t confirm a date for these from the '
                'email, so we didn\'t guess one. Open the email to check.</div>')
            return self._v2_eyebrow('Date to confirm') + intro + ''.join(rows)
        except Exception as exc:
            print(f"[v2] undated block skipped (non-fatal): {exc}")
            return ''

    def _v2_section_label(self, which: str) -> str:
        """Section eyebrow label. The founder's taxonomy ('This Week' /
        'Coming Up') is the default for everyone as of 2026-06-01; only the
        'old' A/B baseline keeps the legacy labels for the side-by-side.
        """
        old = getattr(self, '_render_variant', 'prod') == 'old'
        if which == 'this_week':
            return 'Coming up this week' if old else 'This Week'
        return 'Looking ahead' if old else 'Coming Up'

    def _v2_blue_link(self, href: str, label: str) -> str:
        return (
            f'<a href="{href}" style="display:inline-block;'
            f'font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
            f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
            f'letter-spacing:0.3px;margin-right:14px;">{label}</a>'
        )

    def _v2_coral_link(self, href: str, label: str) -> str:
        return (
            f'<a href="{href}" style="display:inline-block;'
            f'font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
            f'font-size:11px;font-weight:700;color:#E8726A;text-decoration:none;'
            f'letter-spacing:0.3px;margin-right:14px;">{label}</a>'
        )

    # Bare URL inside a task text — http(s) or a www. link.
    _RENDER_SANITY_URL_RE = re.compile(r'https?://\S+|\bwww\.\S+', re.IGNORECASE)

    def _v2_action_render_sanity_reason(self, action_dict) -> str:
        """Row sanity check (2026-06-11 QA, beckykatzdavis): a Today row
        rendered as nothing but a Stripe payment link and instructions
        starting mid-sentence — no kid, no event context. Returns a reason
        string when the row should be routed to the recoverable Hidden
        mechanism instead of rendering raw, '' when the row is fine.

          'empty_title'          — display title empty after the render strips
          'orphan_link_fragment' — starts lowercase mid-sentence AND carries a
                                   bare URL AND has no specific kid AND no
                                   event linkage (ALL four required)

        Deliberately conservative: a terse task ("Bring snacks"), a proper
        sentence with a URL, a kid-attributed row, or an event-linked row are
        never touched."""
        raw = (action_dict.get('task') or '').strip()
        kid_raw = (action_dict.get('child')
                   or action_dict.get('child_name') or '').strip()
        # Whole-title calendar boilerplate ("Add the June 12 event to your
        # calendar") is machine chrome, never a task (2026-06-12 rebuild,
        # task 3). Routed to the recoverable Hidden path.
        try:
            from logistics_grouping import is_calendar_boilerplate_title
            if is_calendar_boilerplate_title(raw):
                return 'calendar_boilerplate'
        except Exception:
            pass
        try:
            disp = self._v2_sanitize_title(self._v2_strip_trailing_date(
                self._v2_strip_kid_prefix(raw, kid_raw or 'Family')))
        except Exception:
            disp = raw
        if not (disp or '').strip():
            return 'empty_title'
        # Orphan person-name row (2026-06-12 spot-check, karina.rousou): a
        # row rendering just "Carolyn Capizzi" + Edit/Dismiss — a staff name
        # the parser stored as a task. When the WHOLE display title is a bare
        # person-name shape and the row has no deadline and no description,
        # there's nothing actionable to show: route it to the recoverable
        # Hidden mechanism. Conservative: event-noun titles ("Field Day",
        # "Picture Day") can never match — see title_utils.is_person_name_only.
        try:
            from title_utils import is_person_name_only
            if (is_person_name_only(disp)
                    and not (action_dict.get('deadline') or '').strip()
                    and not (action_dict.get('description') or '').strip()):
                return 'person_name_only'
        except Exception:
            pass
        first_alpha = next((c for c in disp if c.isalpha()), '')
        no_kid = kid_raw.lower() in ('', 'family', 'unknown', 'both')
        no_event_link = not (action_dict.get('related_event_title') or '').strip()
        if (first_alpha and first_alpha.islower()
                and self._RENDER_SANITY_URL_RE.search(raw)
                and no_kid and no_event_link):
            return 'orphan_link_fragment'
        return ''

    def _v2_render_sanity_filter(self, actions: list) -> list:
        """Route sanity-failing action rows to the existing Hidden mechanism
        instead of rendering them raw. NEVER a silent drop: the row is marked
        hidden in the DB (hidden_reason='render_sanity'), so it appears in the
        Hidden footer count and on the /digest/hidden one-tap-recovery page;
        when the DB mark isn't possible (no db / no item id) the row is folded
        into self._qc_hidden, which the Hidden footer already renders.
        Greppable: [render-sanity]."""
        kept = []
        for a in actions or []:
            if not isinstance(a, dict):
                kept.append(a)
                continue
            try:
                reason = self._v2_action_render_sanity_reason(a)
            except Exception:
                reason = ''
            if not reason:
                kept.append(a)
                continue
            aid = str(a.get('_action_id') or a.get('item_id') or '').strip()
            marked = False
            if self.db and self.user_id and aid:
                try:
                    marked = bool(self.db.mark_action_hidden(
                        self.user_id, aid, 'render_sanity'))
                except Exception as e:
                    print(f"[render-sanity] mark_action_hidden failed "
                          f"for {aid}: {e}")
            print(f"[render-sanity] hid action row ({reason}) "
                  f"id={aid or 'none'} marked_in_db={marked} "
                  f"task={str(a.get('task') or '')[:100]!r}")
            if not marked:
                # Fold into the in-memory hidden list (rendered by the Hidden
                # footer) — dedup so the layout fallback paths, which can
                # render a section twice, never double-count one row.
                qc = getattr(self, '_qc_hidden', None)
                if qc is None:
                    qc = []
                    self._qc_hidden = qc
                already = any(
                    (aid and str(x.get('_action_id') or x.get('item_id') or '') == aid)
                    or (not aid and (x.get('task') or '') == (a.get('task') or ''))
                    for x in qc if isinstance(x, dict))
                if not already:
                    qc.append(dict(a))
        return kept

    def _v2_event_render_sanity_filter(self, events: list) -> list:
        """Event-side render sanity (2026-06-12 rebuild, task 3): a pending
        event whose ENTIRE title is calendar-invite chrome ("Add the June 12
        event to your calendar") is routed to the recoverable Hidden
        mechanism instead of rendering as a row. NEVER a silent drop: marked
        hidden in the DB (hidden_reason='render_sanity') when possible, else
        folded into self._qc_hidden which the Hidden footer renders.
        Greppable: [render-sanity]."""
        kept = []
        for e in events or []:
            if not isinstance(e, dict):
                kept.append(e)
                continue
            try:
                from logistics_grouping import is_calendar_boilerplate_title
                boiler = is_calendar_boilerplate_title(
                    (e.get('title') or '').strip())
            except Exception:
                boiler = False
            if not boiler:
                kept.append(e)
                continue
            eid = str(e.get('id') or e.get('_event_id')
                      or e.get('event_id') or '').strip()
            marked = False
            if self.db and self.user_id and eid:
                try:
                    marked = bool(self.db.mark_event_hidden(
                        self.user_id, eid, 'render_sanity'))
                except Exception as ex:
                    print(f"[render-sanity] mark_event_hidden failed "
                          f"for {eid}: {ex}")
            print(f"[render-sanity] hid event row (calendar_boilerplate) "
                  f"id={eid or 'none'} marked_in_db={marked} "
                  f"title={str(e.get('title') or '')[:100]!r}")
            if not marked:
                qc = getattr(self, '_qc_hidden', None)
                if qc is None:
                    qc = []
                    self._qc_hidden = qc
                already = any(
                    (eid and str(x.get('id') or x.get('_event_id')
                                 or x.get('event_id') or '') == eid)
                    or (not eid
                        and (x.get('title') or '') == (e.get('title') or ''))
                    for x in qc if isinstance(x, dict))
                if not already:
                    qc.append(dict(e))
        return kept

    def _v2_hide_authority_screen(self, actions: list, events: list) -> tuple:
        """HIDE_AUTHORITY_ENABLED defense-in-depth (default OFF). Drop any item
        dict already marked recoverable-hidden in the DB (hidden_at set,
        user_unhidden_at NULL) so a hidden row that leaked into a render bucket
        (e.g. the today-safety re-injection) never renders. Render-skip + log
        ONLY — the row stays in the DB (recoverable via the Hidden-items
        footer), so this must NOT write to or double-log the DB. Flag OFF or any
        error = pass-through (fail-open)."""
        try:
            if not _hide_authority_enabled():
                return actions, events
        except Exception:
            return actions, events

        def _is_hidden(it) -> bool:
            try:
                return bool(it.get('hidden_at')) and not it.get('user_unhidden_at')
            except Exception:
                return False

        def _record_removed(kind, it):
            # FOUR-SET CONTRACT: an authority (hide-state) removal.
            try:
                _led = getattr(self, '_assembly_ledger', None)
                if _led is not None:
                    _k = _assembly_item_key(kind, it)
                    if _k:
                        _led['authority_removed'].add(_k)
            except Exception:
                pass

        kept_a = []
        for a in actions or []:
            if _is_hidden(a):
                _record_removed('action', a)
                print(f"[hide-authority] render-skip hidden ACTION "
                      f"id={str(a.get('_action_id') or '')[:8]} "
                      f"task={(a.get('task') or '')[:60]!r}")
                continue
            kept_a.append(a)
        kept_e = []
        for e in events or []:
            if _is_hidden(e):
                _record_removed('event', e)
                print(f"[hide-authority] render-skip hidden EVENT "
                      f"id={str(e.get('event_id') or e.get('_event_id') or e.get('id') or '')[:8]} "
                      f"title={(e.get('title') or '')[:60]!r}")
                continue
            kept_e.append(e)
        return kept_a, kept_e

    # ============ FOUR-SET ASSEMBLY CONTRACT (ASSEMBLY_CONTRACT) ============
    # A thin, fail-open cross-check run at the END of assembly (before the safety
    # gate) over four sets recorded at existing sink points: arrived (GATHER),
    # authority_removed (hide/dismiss/judge-drop), final_surface (emitted rows),
    # surface_tokens (subject/preheader/narrative). Three invariants:
    #   (b) final ∩ hidden        — a hidden row leaked to the rendered body.
    #   (f) final ∩ authority_removed — an authority-removed row rendered anyway.
    #   (d) surface proper-noun    — a subject/preheader/narrative names a
    #       multi-word proper noun grounded in NO final-rendered item.
    # observe: log + founder alert, output unchanged. enforce: safe SUBTRACTION
    # only (drop the offending row html; swap the offending surface to a
    # deterministic fallback). Send ALWAYS proceeds. OFF = byte-identical no-op.

    def _contract_final_corpus(self) -> str:
        """Lowercased text of every FINAL-rendered operational item — the
        grounding corpus for invariant (d). Built from _v2_rendered_op_items
        (the emitted rows); a byte-trimmed far-future row lingering here only
        makes (d) MORE lenient (never a false surface-drop), the safe bias."""
        parts = []
        try:
            for _kind, it in (getattr(self, '_v2_rendered_op_items', None) or []):
                if isinstance(it, dict):
                    for k in ('title', 'task', 'item', 'change', 'description'):
                        v = it.get(k)
                        if isinstance(v, str) and v:
                            parts.append(v)
        except Exception:
            pass
        return ' '.join(parts).lower()

    def _contract_key_is_hidden(self, key: str) -> bool:
        """Re-check the DB hide-state for a durable id (cheap, invariant (b)). A
        sha-hash key (no durable id) simply matches no row -> False. A row hidden
        (hidden_at set) AND not user-recovered (user_unhidden_at NULL) is hidden.
        Fail-open False (never assert a hide on error)."""
        if not key or not self.db or not self.user_id:
            return False
        try:
            import sqlite3 as _sq
            with self.db._connection() as conn:
                conn.row_factory = _sq.Row
                cur = conn.cursor()
                for tbl, idcol in (('pending_events', 'event_id'),
                                   ('action_items', 'item_id')):
                    cur.execute(
                        f"SELECT hidden_at, user_unhidden_at FROM {tbl} "
                        f"WHERE {idcol} = ? AND user_id = ?",
                        (key, self.user_id))
                    r = cur.fetchone()
                    if r and r['hidden_at'] and not r['user_unhidden_at']:
                        return True
        except Exception:
            return False
        return False

    def _contract_fallback_subject(self) -> str:
        """Deterministic, proper-noun-free subject for an enforce (d) swap."""
        try:
            return f"DailyNest · {self._v2_now_local().strftime('%b %-d')}"
        except Exception:
            return "DailyNest"

    def _contract_fallback_hero_html(self) -> str:
        """Deterministic, proper-noun-free hero <h1> for an enforce (d) swap.
        Uses the time-of-day greeting (kid/recipient names are grounded by
        definition and excluded from the (d) gate), so the swap is never blank
        and never re-introduces an ungrounded proper noun. Chrome mirrors the
        composed hero so the replace-in-place stays visually seamless."""
        try:
            greet = self._v2_greeting() or 'Good morning'
        except Exception:
            greet = 'Good morning'
        return (
            '<h1 class="dn-headline" style="font-family:\'Fraunces\',Georgia,serif;'
            'font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;'
            'margin:0 0 14px 0;letter-spacing:-0.5px;">'
            f'{greet}.</h1>'
        )

    def _contract_surviving_op_row_count(self, html: str) -> int:
        """DISTINCT operational rows that still survive into `html` — the
        body-truth count after an enforce subtraction. Mirrors the finalize-time
        survivor scan (dedup, then presence-in-html) so the recomputed "+ N more"
        agrees with what the reader sees. Fail-open to 0."""
        n = 0
        try:
            seen = set()
            for r in (getattr(self, '_v2_rendered_op_rows', None) or []):
                if not r or r in seen:
                    continue
                seen.add(r)
                if r in (html or ''):
                    n += 1
        except Exception:
            return 0
        return n

    def _contract_dropped_tokens(self, subtracted_keys) -> set:
        """Distinctive lowercased title tokens (>=4 chars, non-calendar) of the
        SUBTRACTED rows. Used to tell whether a surface (e.g. the "Also:" voice
        preheader) still names a row that no longer renders. Fail-open to
        empty."""
        toks: set = set()
        try:
            for kind, it in (getattr(self, '_v2_rendered_op_items', None) or []):
                if not isinstance(it, dict):
                    continue
                if _assembly_item_key(kind, it) not in subtracted_keys:
                    continue
                title = (it.get('title') or it.get('task') or it.get('item')
                         or it.get('change') or '')
                for w in re.findall(r"[A-Za-z][A-Za-z'&.\-]{3,}", title):
                    wl = w.lower()
                    if wl not in _GROUNDING_COMMON_WORDS:
                        toks.add(wl)
        except Exception:
            pass
        return toks

    def _contract_reconcile_after_subtraction(self, subject, html,
                                               subtracted, surfaces):
        """After an enforce row SUBTRACTION, reconcile the composed surfaces
        with the surviving body:
          1. LEAD row dropped   -> swap the subject to the deterministic
             (count-free) fallback (its named item is gone from the body).
          2. otherwise          -> recompute the subject's "+ N more" from the
             surviving operational-row count. rest = surviving - 1 (the lead).
          3. preheader names a dropped row's tokens -> drop it.
        Never emits a count that disagrees with the final body. Fail-open: any
        error returns (subject, html) unchanged."""
        try:
            lead_key = getattr(self, '_v2_subject_lead_key', None)
            if lead_key and lead_key in subtracted:
                print("[contract] enforce: subject lead row dropped -> fallback")
                subject = self._contract_fallback_subject()
            elif re.search(r'\+\s*\d+\s+more', subject or ''):
                surviving = self._contract_surviving_op_row_count(html)
                rest = max(0, surviving - 1)
                if rest >= 1:
                    subject = re.sub(r'\s*\+\s*\d+\s+more',
                                     f" + {rest} more", subject)
                else:
                    subject = re.sub(r'\s*\+\s*\d+\s+more', '', subject)
                print(f"[contract] enforce: subject count recomputed "
                      f"(+{rest} more)")

            pre = surfaces.get('preheader') or ''
            if pre:
                toks = self._contract_dropped_tokens(subtracted)
                pre_l = pre.lower()
                if toks and any(t in pre_l for t in toks):
                    for cand in (_esc(pre), pre):
                        if cand and cand in html:
                            html = html.replace(cand, '')
                            print("[contract] enforce: preheader dropped "
                                  "(named a subtracted row)")
                            break
        except Exception as _rc_e:
            print(f"[contract] reconcile skipped (non-fatal): {_rc_e}")
        return subject, html

    def _contract_exclude_names(self, parsed_data) -> list:
        """Kid first names + recipient first name — excluded from (d) proper-noun
        gating (a kid's name is grounded by definition, not an ungrounded claim)."""
        names = set()
        try:
            for key in ('events', 'coming_up', 'action_items', 'items_to_bring',
                        'schedule_changes'):
                for it in (parsed_data.get(key) or []):
                    if isinstance(it, dict):
                        c = (it.get('child') or it.get('child_name') or '').strip()
                        if c:
                            for part in c.split(','):
                                p = part.strip()
                                if p:
                                    names.add(p)
        except Exception:
            pass
        try:
            fn = self._v2_first_name()
            if fn:
                names.add(fn)
        except Exception:
            pass
        return list(names)

    def _contract_alert(self, email, mode, violations):
        """Founder alert for a contract violation (observe + enforce). Uses the
        same notifications.send_alert_email path the pre-send review uses.

        FLEET-WIDE DAILY THROTTLE: a systemic contract bug could fire on every
        send, so the alert EMAIL is capped at <=1 per calendar day fleet-wide.
        A later violation the same day is RECORDED (contract_alert_suppressed
        marker) but not emailed; its count is batched into the next sent alert
        so nothing is lost, only the email volume. Fully fail-open — any error
        (throttle check, send, or marker write) never affects the send."""
        try:
            # Throttle: if today's alert already went out, record the occurrence
            # for the next batch and stop (no second email today).
            if self.db is not None:
                try:
                    if self.db.contract_alert_sent_today():
                        self.db.record_contract_alert_suppressed(
                            f"{mode} {email or self.user_id}")
                        print("[contract] alert throttled (already alerted "
                              "today; occurrence batched into next alert)")
                        return
                except Exception as _te:
                    print(f"[contract] alert throttle check skipped "
                          f"(non-fatal): {_te}")
            import notifications
            lines = [f"ASSEMBLY_CONTRACT {mode} flagged the digest for "
                     f"{email or self.user_id}:", '']
            for code, detail in violations:
                lines.append(f"- ({code}) {detail}")
            # Batch: report any occurrences suppressed since the last sent alert.
            suppressed = 0
            if self.db is not None:
                try:
                    suppressed = \
                        self.db.count_contract_alerts_suppressed_since_last()
                except Exception:
                    suppressed = 0
            if suppressed:
                lines.append('')
                lines.append(f"(+{suppressed} earlier contract violation(s) "
                             f"suppressed by the daily throttle since the last "
                             f"alert)")
            notifications.send_alert_email(
                f"DailyNest assembly-contract {mode} violation: {email or self.user_id}",
                '\n'.join(lines))
            # Mark today's alert as sent ONLY after a successful send, so a send
            # failure doesn't throttle tomorrow's genuine alert.
            if self.db is not None:
                try:
                    self.db.record_contract_alert(f"{mode} {email or self.user_id}")
                except Exception as _re:
                    print(f"[contract] alert marker write skipped "
                          f"(non-fatal): {_re}")
        except Exception as _ae:
            print(f"[contract] alert failed (non-fatal): {_ae}")

    def _assembly_contract_check(self, base_html, base_subject, base_text,
                                 parsed_data):
        """Run the four-set contract. Returns (html, subject) — unchanged in
        'off'/'observe', with safe SUBTRACTIONS applied in 'enforce'. Never
        raises (the caller also wraps this)."""
        email = getattr(self, '_cached_user_email', '') or ''
        if not email and self.db and self.user_id:
            try:
                email = (self.db.get_user(self.user_id) or {}).get('email') or ''
            except Exception:
                email = ''
        mode = _assembly_contract_mode(email)
        if mode == 'off':
            return base_html, base_subject
        led = getattr(self, '_assembly_ledger', None)
        if not isinstance(led, dict):
            return base_html, base_subject
        try:
            return self._assembly_contract_run(
                led, mode, email, base_html, base_subject, parsed_data)
        except Exception as _ce:
            print(f"[contract] run failed (non-fatal, output unchanged): {_ce}")
            return base_html, base_subject

    def _assembly_contract_run(self, led, mode, email, base_html, base_subject,
                               parsed_data):
        """Inner body of the contract check (wrapped by _assembly_contract_check
        so any error ships the original html + subject)."""
        html = base_html or ''
        subject = base_subject or ''

        # FINAL surface = rows whose exact html actually survived into the email.
        key_html = {}
        for k, h in (led.get('final_keyed') or []):
            if k and h and h in html:
                key_html.setdefault(k, h)
        final_keys = set(key_html.keys())

        # authority_removed = hide-authority screen drops + canonical collapses.
        authority_removed = set(led.get('authority_removed') or set())
        for _attr in ('_v2_canonical_dropped_event_ids',
                      '_v2_canonical_dropped_action_ids'):
            try:
                authority_removed |= {str(x) for x
                                      in (getattr(self, _attr, set()) or set()) if x}
            except Exception:
                pass

        violations = []
        f_hits = final_keys & authority_removed
        if f_hits:
            violations.append(('f', f"{len(f_hits)} authority-removed row(s) "
                                    f"rendered: {sorted(list(f_hits))[:5]}"))
        b_hits = set()
        for k in final_keys:
            if self._contract_key_is_hidden(k):
                b_hits.add(k)
        if b_hits:
            violations.append(('b', f"{len(b_hits)} hidden row(s) rendered: "
                                    f"{sorted(list(b_hits))[:5]}"))

        # (d) surface proper-noun grounding.
        corpus = self._contract_final_corpus()
        exclude = self._contract_exclude_names(parsed_data)
        surfaces = dict(led.get('surfaces') or {})
        surfaces['subject'] = subject
        d_bad = {}   # surface_name -> the ungrounded noun
        for sname, sval in surfaces.items():
            if not sval or not isinstance(sval, str):
                continue
            try:
                for n in _extract_multiword_proper_nouns(sval, exclude=exclude):
                    if n.lower() not in corpus:
                        d_bad[sname] = n
                        violations.append(('d', f"{sname} names '{n}' "
                                                f"grounded in no rendered item"))
                        break
            except Exception:
                continue

        if not violations:
            return base_html, base_subject

        for code, detail in violations:
            print(f"[contract] VIOLATION ({code}): {detail}")
        self._contract_alert(email, mode, violations)

        if mode != 'enforce':
            return base_html, base_subject   # observe: never change output

        # ENFORCE — safe SUBTRACTION only. Rows are DB-recoverable; surfaces swap
        # to a deterministic fallback. The send always proceeds.
        subtracted = set()
        for k in (f_hits | b_hits):
            h = key_html.get(k)
            if h and h in html:
                html = html.replace(h, '')
                subtracted.add(k)
                print(f"[contract] enforce: subtracted row key={str(k)[:8]}")

        # COUNT RECOMPUTE AFTER SUBTRACTION. Dropping a row from base_html can
        # leave the already-composed subject carrying a stale "+ N more" count,
        # leading with a row that no longer renders, or a preheader that names a
        # dropped row. Reconcile all three against the surviving body so a
        # surface never disagrees with what the reader actually sees.
        if subtracted:
            subject, html = self._contract_reconcile_after_subtraction(
                subject, html, subtracted, surfaces)

        if 'subject' in d_bad:
            subject = self._contract_fallback_subject()
            print("[contract] enforce: subject swapped to fallback")
        if 'hero' in d_bad:
            hero_html = getattr(self, '_contract_hero_html', '') or ''
            if hero_html and hero_html in html:
                html = html.replace(
                    hero_html, self._contract_fallback_hero_html())
                print("[contract] enforce: hero surface swapped to fallback")
            else:
                print("[contract] enforce: hero surface not cleanly "
                      "swappable (left as-is)")
        for sname in ('narrative', 'preheader'):
            if sname in d_bad:
                sval = surfaces.get(sname) or ''
                # The preheader renders HTML-escaped in the hidden preview span,
                # so try the escaped form too before giving up.
                repl = ('' if sname == 'preheader'
                        else self._v2_greeting())
                swapped = False
                for cand in (sval, _esc(sval) if sname == 'preheader' else None):
                    if cand and cand in html:
                        html = html.replace(cand, repl)
                        swapped = True
                        break
                if swapped:
                    print(f"[contract] enforce: {sname} surface swapped")
                else:
                    print(f"[contract] enforce: {sname} surface not cleanly "
                          f"swappable (left as-is)")
        return html, subject

    def _v2_rendered_event_ids(self) -> set:
        """HIDE_AUTHORITY_ENABLED helper: the id set of EVENT rows that actually
        survived into the rendered body this render (post-fold, post-filter).
        Used by _v2_subject_lead to skip a lead candidate that never rendered.
        Fail-open to an empty set."""
        ids: set = set()
        try:
            for kind, it in (getattr(self, '_v2_rendered_op_items', None) or []):
                if kind != 'event' or not isinstance(it, dict):
                    continue
                for k in ('event_id', '_event_id', 'id'):
                    v = it.get(k)
                    if v:
                        ids.add(str(v))
        except Exception:
            pass
        return ids

    def _v2_rendered_today_actions(self, today_str: str) -> list:
        """HIDE_AUTHORITY_ENABLED helper: the ACTION dicts whose deadline is
        today AND whose row survived into the rendered body this render. Used by
        the preheader so it leads from the body truth, never a raw pre-filter
        action. Fail-open to an empty list."""
        out: list = []
        try:
            for kind, it in (getattr(self, '_v2_rendered_op_items', None) or []):
                if kind != 'action' or not isinstance(it, dict):
                    continue
                if (it.get('deadline') or '')[:10] == today_str:
                    out.append(it)
        except Exception:
            pass
        return out

    def _v2_dedup_cross_bin_instructions(self, actions, events):
        """FIX 1 (INSTRUCTION_CROSS_DEDUP, default OFF): a single instruction
        extracted as BOTH a pending_event AND an action_item (the rain-jacket-4x
        / Mohawk-app-2x class) renders as an event row + a fold sub-line + a
        To-do, because no dedup crosses the event/action split. Render-time,
        in-memory pass — the DB rows stay untouched.

        Two shapes, both near-identical normalized text (_near_identical_text):
          A) SAME source email -> the same instruction extracted twice. Keep the
             EVENT (its date header carries the when; the action's affordances
             ride the event row anyway); drop the action. Event+event / act+act
             collisions keep the first.
          B) SIBLING camp email -> DIFFERENT source email of the SAME sender
             domain within 1 day (Mohawk-app with different date + kid-scope).
             Keep the MORE kid-attributed copy; drop the other.

        Returns (actions, events) filtered. Fail-open: any error returns the
        inputs unchanged."""
        if not _instruction_cross_dedup_enabled():
            return actions, events
        try:
            import re as _re_ci
            evs = list(events or [])
            acts = list(actions or [])

            def _txt(it, is_ev):
                return (it.get('title') if is_ev else it.get('task')) or ''

            def _src(it):
                return (it.get('source_email_id') or it.get('gmail_id') or '').strip()

            def _dom(it):
                m = _re_ci.search(r'@([\w.-]+)', it.get('source_sender') or '')
                return m.group(1).lower() if m else ''

            def _date(it, is_ev):
                return ((it.get('date') if is_ev else it.get('deadline')) or '')[:10]

            def _kidscore(it):
                k = (it.get('child') or it.get('child_name') or '').strip().lower()
                if not k or k in ('family', 'both', 'unknown', 'none', '?'):
                    return 0
                return 1 + k.count(',')

            def _within_1_day(d1, d2):
                if not d1 or not d2:
                    return False
                try:
                    from datetime import datetime as _dt_ci
                    a = _dt_ci.strptime(d1, '%Y-%m-%d').date()
                    b = _dt_ci.strptime(d2, '%Y-%m-%d').date()
                    return abs((a - b).days) <= 1
                except Exception:
                    return False

            pool = ([(e, True, i) for i, e in enumerate(evs)]
                    + [(a, False, j) for j, a in enumerate(acts)])
            drop_ev, drop_act = set(), set()

            def _dropped(is_ev, idx):
                return idx in (drop_ev if is_ev else drop_act)

            def _mark(is_ev, idx):
                (drop_ev if is_ev else drop_act).add(idx)

            for x in range(len(pool)):
                it_x, ev_x, ix = pool[x]
                if _dropped(ev_x, ix):
                    continue
                tx = _txt(it_x, ev_x)
                if not tx.strip():
                    continue
                for y in range(x + 1, len(pool)):
                    it_y, ev_y, iy = pool[y]
                    if _dropped(ev_y, iy):
                        continue
                    ty = _txt(it_y, ev_y)
                    if not _near_identical_text(tx, ty):
                        continue
                    same_email = _src(it_x) and _src(it_x) == _src(it_y)
                    sibling = (not same_email and _dom(it_x)
                               and _dom(it_x) == _dom(it_y)
                               and _within_1_day(_date(it_x, ev_x),
                                                 _date(it_y, ev_y)))
                    if not (same_email or sibling):
                        continue
                    if same_email:
                        # Keep the dated EVENT; drop the action. Same-bin -> drop y.
                        if ev_x and not ev_y:
                            lose_ev, lose_idx = False, iy
                        elif ev_y and not ev_x:
                            lose_ev, lose_idx = False, ix
                        else:
                            lose_ev, lose_idx = ev_y, iy
                    else:
                        # Sibling: keep the more kid-attributed; tie -> drop the
                        # action, else drop y.
                        sx, sy = _kidscore(it_x), _kidscore(it_y)
                        if sy < sx:
                            lose_ev, lose_idx = ev_y, iy
                        elif sx < sy:
                            lose_ev, lose_idx = ev_x, ix
                        elif ev_x and not ev_y:
                            lose_ev, lose_idx = False, iy
                        elif ev_y and not ev_x:
                            lose_ev, lose_idx = False, ix
                        else:
                            lose_ev, lose_idx = ev_y, iy
                    _mark(lose_ev, lose_idx)
                    print(f"[instruction-dedup] dropped "
                          f"{'event' if lose_ev else 'action'} "
                          f"{(_txt(it_y, ev_y) if (lose_ev==ev_y and lose_idx==iy) else _txt(it_x, ev_x))[:50]!r} "
                          f"({'same-email' if same_email else 'sibling-camp'})")
                    if lose_ev == ev_x and lose_idx == ix:
                        break  # x is gone; stop pairing it

            evs_out = [e for i, e in enumerate(evs) if i not in drop_ev]
            acts_out = [a for j, a in enumerate(acts) if j not in drop_act]
            return acts_out, evs_out
        except Exception as _ci_e:
            print(f"[instruction-dedup] skipped (non-fatal): {_ci_e}")
            return actions, events

    def _v2_render_sorted_rows(self, actions: list, events: list,
                               row_sink: list = None) -> str:
        """Merge actions + events into a single date-sorted stream and
        render each row via the appropriate renderer. Fixes the bug
        where May 15 actions could appear above May 8 events because
        the previous code concatenated ALL actions then ALL events
        instead of interleaving by date.

        Phase D.1: for users on LUP_DIGEST_ALLOWLIST, items whose
        learned_score falls below the hide threshold get silently
        dropped here + logged to filtered_items for the Settings
        audit surface. Math-protected items (priority=True,
        kid_match=registered) are floored above the threshold by
        construction in score_item() — they can never be silently
        hidden regardless of which patterns are active."""
        # HIDE_AUTHORITY_ENABLED (default OFF) defense-in-depth. Drop any item
        # dict already marked recoverable-hidden in the DB (hidden_at set,
        # user_unhidden_at NULL) that leaked into a bucket — e.g. via the
        # today-safety re-injection. Render-skip + log ONLY; the row stays in
        # the DB and surfaces via the existing Hidden-items footer, so this
        # never re-hides or double-logs to the DB. No-op when the flag is OFF.
        actions, events = self._v2_hide_authority_screen(actions or [], events or [])
        actions, events = self._lup_filter_for_render(actions, events)
        # Render sanity gate (2026-06-11 QA): a garbage action row (empty
        # display title, or a lowercase mid-sentence fragment with a bare URL
        # and no kid/event context) is routed to the recoverable Hidden box
        # instead of rendering raw. This is the single chokepoint every digest
        # action row flows through; the /digest/hidden recovery page calls
        # _v2_render_action_row directly and stays un-gated so a hidden row
        # can always be reviewed + recovered.
        actions = self._v2_render_sanity_filter(actions)
        # Event-side render sanity (2026-06-12): whole-title calendar
        # boilerplate never ships as an event row — recoverable Hidden.
        events = self._v2_event_render_sanity_filter(events)
        # Cross-table nesting: a "Bring: ..." action whose normalized
        # text overlaps with a same-date same-kid event is ATTACHED to
        # that event (rendered as a "Bring: ..." subtitle beneath the
        # event title) rather than rendered as its own date-headered
        # sibling card. The earlier shape of this fix dropped the bring
        # entirely, which lost real information the parent needs ("what
        # do I bring?"). Attaching preserves the info AND removes the
        # duplicate row. Triggered by Rachel Senio's 2026-05-17 digest.
        actions, events = self._v2_attach_brings_to_events(actions, events)
        # B-7/B-8: same idea but uses the parser-emitted
        # related_event_title field instead of word-overlap. Runs after
        # brings so a "Bring: X" action with related_event_title can't
        # be claimed twice — brings get nested via the bring helper
        # first, only non-bring linked actions reach this pass.
        actions, events = self._v2_attach_linked_actions_to_events(actions, events)
        # Fold an RSVP/sign/register action into its matching event so a party
        # doesn't render as two near-identical rows (e.g. "RSVP for Charlie's
        # 4th Birthday Party" action + the "Charlie's 4th Birthday" event —
        # which Gmail then collapses to a "•••" trimmed-content row). Conservative
        # match: same date + same effective kid + title-core word overlap.
        actions, events = self._v2_attach_rsvp_actions_to_events(actions, events)
        # CLASS 5 (CANCELLATION_COMPANION_FOLD, default OFF): fold a companion
        # action into a same-source, same/adjacent-day, same-kid CANCELLATION /
        # schedule-change event so 'Lesson cancelled' + 'Confirm attendance...'
        # render as ONE card (cancellation leads, action folds as the action
        # line). Runs after the RSVP attach so a genuine RSVP-to-event pairing is
        # claimed first. Flag OFF -> no-op.
        actions, events = self._v2_fold_cancellation_companion(actions, events)
        # Event clustering (Bug 2). For users on
        # EVENT_CLUSTER_ALLOWLIST, collapse 2+ same-day same-theme
        # same-school events into a single virtual event with a "from
        # N source emails" badge. The cluster only runs WITHIN this
        # section's events (today / rest-of-week / coming-up), not
        # across sections — different action contexts.
        events = self._v2_apply_event_clustering(events or [])
        # CROSS-BIN INSTRUCTION DEDUP (FIX 1, INSTRUCTION_CROSS_DEDUP default
        # OFF): a single instruction extracted as BOTH an event and an action
        # (rain jacket 4x) would render as an event row + fold sub-line + To-do.
        # Runs FIRST — before the folds — so the duplicate is removed in-memory
        # once and can't be re-surfaced as a fold sub-line. DB rows untouched.
        actions, events = self._v2_dedup_cross_bin_instructions(actions, events)
        # CROSS-BIN HONOREE FOLD (2026-06-11): same-day rows about one party
        # from BOTH bins nest under the true party event. Runs HERE — at
        # section render, after every bucket-time filter, dedup, and the
        # today-safety re-injection — because the action-side fold in
        # _v2_bucket_items runs too early to see re-injected store rows and
        # never sees the events bin at all (the five-row Benny digest).
        actions, events = self._v2_fold_honoree_cross_bin(actions, events)
        # CAMP FIRST-DAY CROSS-BIN FOLD (2026-06-11 pm): same-date, same-camp
        # first-day-prep rows from BOTH bins nest under one "First day of
        # camp" event parent with restatement-deduped sub-lines (the triple
        # Ramapo Jun-29 digest). Runs AFTER the honoree fold so party rows
        # are already claimed — the camp bucket can never eat them.
        actions, events = self._v2_fold_camp_firstday_cross_bin(
            actions, events, getattr(self, '_cached_user_email', '') or '')
        # GENERAL SAME-SOURCE SAME-DAY FOLD (2026-06-12): the step-back that
        # replaces shape-specific whack-a-mole. Runs LAST so the two specific
        # folds above take precedence (their parents are exempt); any
        # remaining pile of >= 4 same-day rows from ONE source email renders
        # as one parent row with full-text sub-lines.
        actions, events = self._v2_fold_same_source_day(actions, events)
        items = []
        for a in actions or []:
            key = ((a.get('deadline') or '')[:16]) or '9999'
            items.append((key, 'action', a))
        for e in events or []:
            # date OR start_time: Coming Up store rows sort by start_time
            key = ((e.get('date') or e.get('start_time') or '')[:16]) or '9999'
            items.append((key, 'event', e))
        items.sort(key=lambda x: x[0])
        # Source-group banner pass (2026-06-12): members of a DISTINCT-EVENTS
        # pile (stamped `_source_group` by _v2_fold_same_source_day) render
        # CONTIGUOUSLY — one muted "From {Org}: {subject}" banner line at the
        # earliest member's sort position, then every member as its own full
        # row. The banner carries the data-dn-fold marker for the gate.
        grouped: Dict = {}
        for entry in items:
            gid = (entry[2].get('_source_group') or {}).get('gid')
            if gid:
                grouped.setdefault(gid, []).append(entry)
        emitted_gids: set = set()
        out = []

        def _emit(key, kind, it):
            row_html = (self._v2_render_action_row(it) if kind == 'action'
                        else self._v2_render_event_row(it))
            out.append(row_html)
            # Count-accuracy: record the EXACT row HTML so the subject's
            # "+ N more" can be derived from rows that actually survive into
            # the final body (post-fold, post-trim), not from raw buckets.
            # One _emit == one full operational row the reader sees; a folded
            # pile is a single parent _emit, so this naturally tracks folds.
            try:
                _tracker = getattr(self, '_v2_rendered_op_rows', None)
                if _tracker is not None and row_html:
                    _tracker.append(row_html)
                # Parallel (kind, item) record so HIDE_AUTHORITY_ENABLED can
                # derive the preheader (survivor today-actions) + subject-lead
                # (survivor events) from the POST-filter body truth rather than
                # a raw pre-filter bucket. Populated regardless of the flag
                # (cheap, output-neutral); only READ when the flag is ON.
                _itracker = getattr(self, '_v2_rendered_op_items', None)
                if _itracker is not None and row_html:
                    _itracker.append((kind, it))
                # FOUR-SET CONTRACT: record (key, row_html) for this emitted row
                # so the contract check can (a) treat it as final-surface and
                # (b) SUBTRACT its exact HTML from the assembled email on a
                # violation. Output-neutral; only read by the check.
                _led = getattr(self, '_assembly_ledger', None)
                if _led is not None and row_html:
                    _led['final_keyed'].append(
                        (_assembly_item_key(kind, it), row_html))
            except Exception:
                pass
            # row_sink: the final-byte-budget pass (2026-06-10 QA defect 5)
            # needs the EXACT rendered row strings for the Looking Ahead
            # section so it can trim far-future rows out of the assembled
            # email when the FINAL size is over Gmail's clip threshold.
            # Third element (2026-06-14): the camp group key (None for
            # non-camp), so the byte-budget pass can keep the soonest 1-2
            # far-future rows per camp visible instead of trimming a camp
            # start date like any generic far-future row.
            if row_sink is not None:
                try:
                    _camp_key = _camp_group_key(it)
                except Exception:
                    _camp_key = None
                # Fourth element (task #4): the row's _v2_item_priority key so
                # the byte-ladder can trim LOWEST-priority-first when
                # CAP_PRIORITY_ENABLED. Computed unconditionally (pure, cheap,
                # fail-open) but IGNORED by the flag-OFF trim path, so the sink
                # gaining a 4th slot is output-neutral when the flag is off.
                try:
                    _prio_key = self._v2_item_priority(it)
                except Exception:
                    _prio_key = None
                row_sink.append((key, row_html, _camp_key, _prio_key))

        for key, kind, it in items:
            sg = it.get('_source_group') or {}
            gid = sg.get('gid')
            if gid:
                if gid in emitted_gids:
                    continue
                emitted_gids.add(gid)
                out.append(self._v2_source_group_banner_html(sg))
                for m_key, m_kind, m_it in grouped[gid]:
                    _emit(m_key, m_kind, m_it)
                continue
            _emit(key, kind, it)
        return ''.join(out)

    def _lup_filter_for_render(self, actions: list, events: list) -> tuple:
        """Phase D.1 — silent-hide pattern-filtered items. Returns
        (filtered_actions, filtered_events). For users NOT on the
        LUP_DIGEST_ALLOWLIST this is a no-op pass-through. For
        users ON the allowlist:
          1. Load active patterns + user context once.
          2. For each item, call learned_patterns.should_hide_item.
          3. Items with score < HIDE_THRESHOLD are dropped from the
             returned lists AND logged to filtered_items so the
             Settings audit surface can show what got hidden.
          4. Failures must NOT block the digest — degrade to
             pass-through.
        """
        if not self.db or not self.user_id:
            return actions, events
        # Global circuit breaker — env-var kill switch. Lets the
        # founder pause all LUP filtering from the Render dashboard
        # without a redeploy. Checked BEFORE the allowlist so an
        # allowlist mistake can't override the kill.
        if not _lup_filtering_globally_enabled():
            return actions, events
        try:
            user = self.db.get_user(self.user_id) or {}
            email = (user.get('email') or '').lower().strip()
            if not _lup_user_in_allowlist(email):
                return actions, events
        except Exception as e:
            print(f"[LUP filter] user-lookup failed (passthrough): {e}")
            return actions, events
        try:
            import learned_patterns as _lp
            import json as _json
            active_patterns = self.db.get_active_patterns(self.user_id) or []
            if not active_patterns:
                # Nothing to filter against — fast path.
                return actions, events
            children = self.db.get_user_children(self.user_id) or []
            user_context = {'user_id': self.user_id, 'children': children}

            kept_actions, kept_events = [], []
            for it in actions:
                hide, score, matched = _lp.should_hide_item(it, user_context, active_patterns)
                if hide:
                    self._lup_log_filtered_item(
                        'action', it, score, matched,
                    )
                else:
                    kept_actions.append(it)
            for it in events:
                hide, score, matched = _lp.should_hide_item(it, user_context, active_patterns)
                if hide:
                    self._lup_log_filtered_item(
                        'event', it, score, matched,
                    )
                else:
                    kept_events.append(it)
            return kept_actions, kept_events
        except Exception as e:
            print(f"[LUP filter] failed (passthrough): {e}")
            return actions, events

    def _lup_render_activation_footer(self) -> str:
        """Phase D.4 — one-time activation footer per pattern.

        Returns HTML for ANY patterns this user has that just went
        Active but haven't had their footer fired yet (state='active'
        AND activation_footer_sent_at IS NULL). One line per pattern.
        Marks each pattern as footer-sent so this never re-fires.

        Allowlist-gated + kill-switch-gated like the filter pass.
        Returns empty string for non-allowlisted users, when the
        kill switch is off, or when no eligible patterns exist."""
        if not self.db or not self.user_id:
            return ''
        if not _lup_filtering_globally_enabled():
            return ''
        try:
            user = self.db.get_user(self.user_id) or {}
            email = (user.get('email') or '').lower().strip()
            if not _lup_user_in_allowlist(email):
                return ''
        except Exception as e:
            print(f"[LUP footer] user-lookup failed: {e}")
            return ''

        try:
            import sqlite3 as _sqlite3
            with self.db._connection() as conn:
                conn.row_factory = _sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    """SELECT id, display_label, became_active_at
                       FROM learned_patterns
                       WHERE user_id = ?
                         AND state = 'active'
                         AND activation_footer_sent_at IS NULL
                       ORDER BY became_active_at ASC""",
                    (self.user_id,),
                )
                pending = [dict(r) for r in cur.fetchall()]
        except Exception as e:
            print(f"[LUP footer] load failed: {e}")
            return ''

        if not pending:
            return ''

        # Render one line per pattern. Multiple-pattern case is uncommon
        # but possible: Active promotion requires a multi-day cool-down
        # plus the math floor (see COOLDOWN_DAYS_OBSERVED_TO_ACTIVE in
        # lup_aggregator), so two patterns flipping the same week happens
        # when several Observed buckets all mature together. Multiple
        # footers is honest about what changed (per designer panel:
        # "one line per pattern, ever").
        lines = []
        settings_url = f"{self.base_url}/settings/learning"
        for p in pending:
            label = (p.get('display_label') or 'something').strip()
            lines.append(
                '<tr><td style="font-family:Nunito,sans-serif;font-size:13.5px;'
                'color:#4A4A52;line-height:1.6;padding-top:18px;">\n'
                '  <span style="color:#E8726A;font-weight:700;">Heads up —</span> '
                f"we noticed you skip {self._html_escape(label)}. Starting today, "
                f"we'll leave those out of your morning. "
                f'<a href="{settings_url}" style="color:#4A7AE5;font-weight:600;'
                'text-decoration:none;">Undo anytime in Settings</a>.\n'
                '</td></tr>'
            )
            # Best-effort mark — if the mark fails, the footer might
            # re-fire on retry. Acceptable: better to repeat a footer
            # once than to suppress it forever on a transient error.
            try:
                self.db.mark_activation_footer_sent(p['id'])
            except Exception as e:
                print(f"[LUP footer] mark_sent failed for pattern {p['id']}: {e}")

        return (
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            'style="width:100%;margin-top:24px;background:linear-gradient(135deg, #EEF2FF 0%, #FFF1F0 100%);'
            'border:1px solid #D6DFFF;border-radius:12px;padding:6px 18px 14px;">\n'
            + ''.join(lines) +
            '\n</table>'
        )

    @staticmethod
    def _html_escape(s: str) -> str:
        """Minimal HTML escape for the LUP footer label (the only
        free-form data we render unescaped). Pattern display_labels
        are author-controlled today but defense-in-depth never hurts."""
        if not s:
            return ''
        return (
            s.replace('&', '&amp;')
             .replace('<', '&lt;')
             .replace('>', '&gt;')
             .replace('"', '&quot;')
             .replace("'", '&#39;')
        )

    def _lup_log_filtered_item(self, item_kind: str, item: dict,
                                score: float, matched: list) -> None:
        """Audit-log one filtered item to filtered_items. Snapshots
        the item's title + source sender at filter time so the
        Settings audit surface (Phase D.2) can render what was hidden
        even if the underlying pending_events/action_items row gets
        edited or deleted later. Best-effort — failure must not block
        the digest."""
        try:
            import json as _json
            item_id = (
                item.get('event_id') or item.get('item_id')
                or item.get('_action_id') or ''
            )
            if not item_id:
                return
            matched_json = _json.dumps([
                {'feature_type': ft, 'feature_value': fv} for (ft, fv) in matched
            ])
            # Snapshot: title for events lives in 'title'; for
            # action_items in 'task'. Source lives in 'source_sender'
            # (DB column) or 'source_subject' as a fallback.
            title_snap = (
                item.get('title') or item.get('task') or ''
            ).strip()[:500]
            source_snap = (
                item.get('source_sender') or item.get('source_subject') or ''
            ).strip()[:500]
            self.db.log_filtered_item(
                user_id=self.user_id,
                item_kind=item_kind,
                item_id=item_id,
                matched_patterns=matched_json,
                final_score=score,
                item_title_snapshot=title_snap or None,
                source_sender_snapshot=source_snap or None,
            )
        except Exception as e:
            print(f"[LUP filter] log_filtered_item failed: {e}")

    def _v2_format_date(self, iso_date: str) -> str:
        """Format a deadline/date string for display.

        Accepts both date-only ('YYYY-MM-DD') and datetime
        ('YYYY-MM-DD HH:MM' or 'YYYY-MM-DDTHH:MM') strings. When a
        time-of-day is present, the rendered label shows it as a
        soft adjective ("Mon, May 5 morning", "Today afternoon")
        rather than a precise clock time — matches BRAND.md voice
        and avoids implying clock-precision the parser may not have.
        """
        if not iso_date:
            return 'Ongoing'
        try:
            dt = datetime.strptime(iso_date[:10], '%Y-%m-%d')
            # Defect 1 (2026-06-11): user-tz anchor, NEVER bare datetime.now()
            # — server UTC rolled to Friday at a 22:04 ET Thursday send, so a
            # Jun-12 row under the TOMORROW section carried a "TODAY" eyebrow.
            today = self._v2_now_local()

            # Detect time-of-day from the datetime portion
            time_of_day_word = ''
            try:
                time_part = iso_date[11:16] if len(iso_date) >= 16 else ''
                if time_part and ':' in time_part:
                    hh = int(time_part.split(':')[0])
                    if 5 <= hh < 12:
                        time_of_day_word = 'morning'
                    elif 12 <= hh < 13:
                        time_of_day_word = 'midday'
                    elif 13 <= hh < 17:
                        time_of_day_word = 'afternoon'
                    elif 17 <= hh < 21:
                        time_of_day_word = 'evening'
                    else:
                        time_of_day_word = 'night'
            except Exception:
                time_of_day_word = ''

            if dt.date() == today.date():
                base = 'Today'
            elif dt.date() == (today + timedelta(days=1)).date():
                base = 'Tomorrow'
            else:
                base = dt.strftime('%a, %b %-d')

            # Suppress redundant section-prefix: when this row is being
            # rendered inside a section header that ALREADY says
            # "TOMORROW" (or "TODAY"), don't repeat it on every row.
            # Just show the time-of-day word (or empty for all-day).
            # See _v2_active_section_label set by the body builder.
            active = getattr(self, '_v2_active_section_label', None)
            if active and base.lower() == active.lower():
                if time_of_day_word:
                    return time_of_day_word.capitalize()
                return ''

            if time_of_day_word:
                return f"{base} {time_of_day_word}"
            return base
        except Exception:
            return iso_date[:10]

    def _v2_source_url(self, gmail_id: str) -> str:
        if gmail_id and self.user_id:
            try:
                return signed_email_url(self.base_url, self.user_id, gmail_id)
            except Exception:
                pass
        return ''

    # ============ ON DECK render helpers ============

    # On Deck is now generally available (rolled out 2026-05-03 alongside
    # the new landing page that promotes the feature).

    def _v2_on_deck_enabled(self) -> bool:
        """On Deck is enabled for all users."""
        return True

    # ============ Smart Dismiss helpers ============
    #
    # Adds a small "Dismiss" link on event rows that the parser flagged as
    # low-confidence or that came from a soft routing/extraction path. Each
    # click marks the pending_event row as dismissed_at = now() AND drops a
    # row in dismiss_signals so we can mine "what does this user not care
    # about" later (sender domain, normalized title hash). Reversible via Undo.
    SMART_DISMISS_SOFT_ROUTING_SOURCES = {
        'school_promotion',
        'activity',
        'activity_ambiguous',
        'weekday_sanity',
        'newsletter_pass',
    }

    def _dismiss_enabled(self) -> bool:
        """Smart Dismiss is now live for every user (the 3-account
        allowlist test was retired 2026-05-07). Returns True for any
        signed-in user with a DB context."""
        if not self.user_id or not self.db:
            return False
        return True

    def _dismiss_eligible(self, event_dict: Dict) -> bool:
        """During the 3-account allowlist test, show Dismiss on EVERY
        event so we collect broad signal on what each user considers
        noise. The learning loop logs sender domain + title hash on
        each click, which is what we mine — eligibility heuristics
        come later, after we see what people actually dismiss.

        Caveat: parser-side flags like low_confidence / _routing_source
        / _extracted_via don't persist to pending_events, so a row-by-row
        eligibility filter only works on Today's events (rendered from
        the parsed_data dict). Coming Up rows come straight from the DB
        and have lost those flags. Keeping it simple wins."""
        return bool(event_dict)

    def _v2_has_recipient_co_parent(self) -> bool:
        """True if the user has at least one digest_recipients row that's
        active (i.e. a co-parent already on the briefing). Used to gate the
        partner-add nudges so they don't show to users who already share."""
        parents = self._v2_load_parents()
        return any(p.get('kind') == 'recipient' for p in parents)

    def _v2_load_parents(self) -> List[Dict]:
        """Load digest_parents once per render, cache on self. Used by
        the assignment picker to render avatars + pills."""
        if hasattr(self, '_v2_parents_cache'):
            return self._v2_parents_cache
        if not self.user_id or not self.db:
            self._v2_parents_cache = []
            return self._v2_parents_cache
        try:
            self._v2_parents_cache = self.db.get_digest_parents(self.user_id)
        except Exception as e:
            print(f"[v2 OnDeck] failed to load parents: {e}")
            self._v2_parents_cache = []
        return self._v2_parents_cache

    def _v2_avatar(self, parent: Dict, size: int = 18) -> str:
        """Render a small initial-circle avatar for a digest_parent.
        Color is determined by kind + position: owner=blue, first
        recipient=coral, others=sand."""
        if not parent:
            return ''
        name = parent.get('display_name') or '?'
        initial = (name[:1] or '?').upper()
        kind = parent.get('kind') or 'recipient'
        # Color: owner=blue, first non-owner recipient=coral, rest=sand
        bg = '#E8E4DC'
        fg = '#5A4A3A'
        if kind == 'owner':
            bg = '#4A7AE5'
            fg = 'white'
        else:
            parents = self._v2_load_parents()
            non_owner_recipients = [p for p in parents if p.get('kind') == 'recipient']
            if non_owner_recipients and parent.get('parent_id') == non_owner_recipients[0].get('parent_id'):
                bg = '#E8726A'
                fg = 'white'
        font_size = max(9, size - 8)
        return (
            f'<span style="display:inline-flex;align-items:center;justify-content:center;'
            f'width:{size}px;height:{size}px;border-radius:100px;background:{bg};color:{fg};'
            f'font-family:Nunito,sans-serif;font-size:{font_size}px;font-weight:800;'
            f'letter-spacing:-0.3px;vertical-align:middle;">{_esc(initial)}</span>'
        )

    def _v2_render_assignment_block(self, item_kind: str, item_id: str,
                                     existing_assignment: Optional[Dict],
                                     inline: bool = False) -> str:
        """Render the assignment affordance for a row — a single inline
        link, alongside the existing affordances (Mark done / Source email).

        - If existing_assignment: avatar + name link → picker page (where
          the user can change or unassign)
        - Else: a small "Who's got it? →" link → picker page

        The actual picker UI (parents grid, "+ Add someone", nudges) lives
        on the web at /on-deck/<kind>/<id>, not inline in the email. This
        keeps the digest body clean and gives the picker room to do it right.
        """
        if not self.user_id or not self.db or item_kind not in ('action', 'event'):
            return ''
        # Soft-rollout gate: only render for allowlisted users
        if not self._v2_on_deck_enabled():
            return ''

        picker_url = signed_picker_url(self.base_url, self.user_id, item_kind, item_id)
        if not picker_url:
            return ''

        # Wrap with click telemetry. Records which user clicked
        # "Who's got it?" on which item, before redirecting to the
        # actual picker page. Same wrapping pattern Edit / Dismiss /
        # See email use.
        picker_url = signed_track_url(
            self.base_url, self.user_id, item_kind, item_id,
            'whos_got_it', picker_url, source='digest',
        )

        # Spacing: action rows depend on the built-in margin-right to
        # space the chip from neighbouring affordances. Event rows
        # render the chip inside a primary-tier group with explicit
        # middot separators, so they pass inline=True to suppress the
        # margin and let the row-side spacing system handle it.
        margin_style = '' if inline else 'margin-right:14px;'

        # ASSIGNED — soft-tinted pill matching the kid-pill visual
        # treatment. Was previously a saturated coral circle + name
        # floating beside it as two disconnected elements; the
        # saturation pulled more attention than the event title and
        # broke the row's hierarchy. Now it's a single contained pill
        # with a soft background — quiet metadata that visually
        # rhymes with the kid pills (same shape / padding / font /
        # border-radius) but uses a unified soft-coral or soft-blue
        # treatment to differentiate "person assigned" from "kid this
        # event belongs to."
        if existing_assignment:
            assigned_parent = {
                'parent_id': existing_assignment.get('parent_id'),
                'display_name': existing_assignment.get('display_name'),
                'kind': existing_assignment.get('kind'),
            }
            kind = (assigned_parent.get('kind') or '').strip().lower()
            raw_name = (assigned_parent.get('display_name') or '').strip()
            if kind == 'owner':
                # Current user — render as "You" in soft blue
                chip_text = 'You'
                bg = '#DCE7FB'  # blue-soft
                fg = '#3565C7'  # blue-deep
            else:
                chip_text = raw_name
                bg = '#FBE6E1'  # coral-soft
                fg = '#D55A53'  # coral-deep
            return (
                f'<a href="{picker_url}" '
                f'style="display:inline-block;background:{bg};color:{fg};'
                f'font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
                f'font-size:11px;font-weight:600;letter-spacing:0;'
                f'padding:3px 11px;border-radius:100px;'
                f'text-decoration:none;vertical-align:1px;'
                f'{margin_style}">{_esc(chip_text)}</a>'
            )

        # UNASSIGNED — single brand-voice prompt link. Arrow removed;
        # link styling alone signals affordance per Apr 2026 design.
        return (
            f'<a href="{picker_url}" '
            f'style="font-family:Nunito,sans-serif;font-size:11px;font-weight:700;'
            f'color:#4A7AE5;text-decoration:none;letter-spacing:0.2px;{margin_style}">'
            f"Who's got it?</a>"
        )

    def _v2_render_share_load_top_callout(self) -> str:
        """Compact 'Share the load' callout for users with zero
        recipients. Sits at the top of the daily digest body, above the
        "Today / Coming up / Looking ahead" sections, so the share-the-
        load prompt isn't buried under the schedule.

        Gates (returns '' if any fires):
          - Account age >= 3 days. New-user activation surface only;
            re-nudging users who never added a recipient is handled
            via a separate out-of-band re-engagement process (per
            the May 13 product call), not by spamming the digest
            indefinitely.
          - partner_nudge_dismissed_at set within the last 14 days.
            Kept for belt-and-suspenders even though the 3-day age
            gate makes it mostly redundant — gives users immediate
            stop-it control if they dismiss on day 1.
        """
        if not self.user_id or not self.db:
            return ''
        try:
            u = self.db.get_user(self.user_id) or {}
            # Age gate: 3 days from account creation. Same created_at
            # parsing pattern as the onboarding tip banner at ~line 5836.
            _created_at = u.get('created_at')
            if _created_at:
                try:
                    _created_dt = datetime.strptime(
                        str(_created_at)[:19], '%Y-%m-%d %H:%M:%S'
                    )
                    _age_days = (datetime.utcnow() - _created_dt).total_seconds() / 86400.0
                    if _age_days >= 3:
                        return ''
                except Exception:
                    pass  # Can't compute age — fall through and let dismiss check handle it
            dismissed = u.get('partner_nudge_dismissed_at')
            if dismissed:
                from datetime import datetime as _dt
                try:
                    dt = _dt.fromisoformat(str(dismissed)) if isinstance(dismissed, str) else dismissed
                    if (_dt.now() - dt).days < 14:
                        return ''
                except Exception:
                    pass
        except Exception:
            pass
        add_recipient_url = f'{self.base_url.rstrip("/")}/settings/recipients'
        # New design (May 13): coral 16px Fraunces headline as the
        # banner identifier. SHARE THE LOAD eyebrow + 19px headline
        # both dropped — section-level TIPS label (rendered by caller)
        # now does the categorization work. Body tightened: "— no app."
        # removed, closing clause rewritten around the Who's got it?
        # affordance. Bottom margin 24px -> 16px because this banner
        # is now adjacent to the tip banner above.
        return (
            f'<div style="margin:0 0 16px 0;background:#FFFFFF;border:1px solid #E4DCD0;'
            f'border-left:3px solid #E8726A;border-radius:0 12px 12px 0;padding:16px 20px;">'
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-weight:500;font-size:16px;'
            f'line-height:1.3;color:#E8726A;margin:0 0 6px 0;">'
            f'Share the load.</div>'
            f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:14px;line-height:1.55;'
            f'color:#2A2A33;margin:0 0 12px 0;">Co-parent, sitter, grandparent. They get the same '
            f'briefing in their inbox. Tap <strong>Who\'s got it?</strong> '
            f'to assign events or tasks, and everyone stays on the same page.</p>'
            f'<a href="{add_recipient_url}" style="display:inline-block;background:#4A7AE5;'
            f'color:#FFFFFF;text-decoration:none;font-family:Nunito,sans-serif;font-size:13px;'
            f'font-weight:700;padding:9px 18px;border-radius:100px;letter-spacing:0.2px;">'
            f'Add a recipient →</a>'
            f'</div>'
        )

    def _v2_render_add_kids_top_callout(self) -> str:
        """Compact 'Add your kids' callout for households with ZERO
        registered kids. Sits in the TIPS block at the top of the digest.

        A digest for a parent who never told us who's in their family is a
        generic everything-summary — it can't zero in. Rather than silently
        send lower-quality digests forever, we nudge them to add kids (which
        instantly sharpens every future digest), with a one-click dismiss.

        Gates (returns '' if any fires):
          - At least one registered child  -> nothing to nudge; vanishes
            permanently the moment they add a kid.
          - kids_nudge_dismissed_at within the last 14 days -> snoozed.
        """
        if not self.user_id or not self.db:
            return ''
        try:
            children = self.db.get_user_children(self.user_id) or []
            if children:
                return ''  # they have kids — no nudge
            u = self.db.get_user(self.user_id) or {}
            dismissed = u.get('kids_nudge_dismissed_at')
            if dismissed:
                from datetime import datetime as _dt
                try:
                    dt = _dt.fromisoformat(str(dismissed)) if isinstance(dismissed, str) else dismissed
                    if (_dt.now() - dt).days < 14:
                        return ''
                except Exception:
                    pass
        except Exception:
            return ''
        add_kids_url = f'{self.base_url.rstrip("/")}/settings/children'
        dismiss_url = signed_nudge_dismiss_url(self.base_url, self.user_id, 'kids')
        dismiss_link = (
            f'<a href="{dismiss_url}" style="font-family:Nunito,sans-serif;'
            f'font-size:12px;color:#9A958C;text-decoration:underline;'
            f'margin-left:14px;">Dismiss</a>' if dismiss_url else ''
        )
        return (
            f'<div style="margin:0 0 16px 0;background:#FFFFFF;border:1px solid #E4DCD0;'
            f'border-left:3px solid #E8726A;border-radius:0 12px 12px 0;padding:16px 20px;">'
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-weight:500;font-size:16px;'
            f'line-height:1.3;color:#E8726A;margin:0 0 6px 0;">'
            f'Add your kids’ names and your digests get sharper.</div>'
            f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:14px;line-height:1.55;'
            f'color:#2A2A33;margin:0 0 12px 0;">Right now we’re summarizing everything. Tell us '
            f'who’s in your family and we’ll zero in on what actually matters for them.</p>'
            f'<a href="{add_kids_url}" style="display:inline-block;background:#4A7AE5;'
            f'color:#FFFFFF;text-decoration:none;font-family:Nunito,sans-serif;font-size:13px;'
            f'font-weight:700;padding:9px 18px;border-radius:100px;letter-spacing:0.2px;">'
            f'Add your kids →</a>{dismiss_link}'
            f'</div>'
        )

    def _v2_render_camp_top_callout(self) -> str:
        """Compact 'add your camps' callout for households that HAVE kids but
        no camp/program logged yet. Sits in the TIPS block at the top of the
        digest, just below the zero-kids callout (mutually exclusive with it).

        Self-gating, so it never nags someone who's done:
          - No registered kids -> the 'add your kids' callout owns that case.
          - Any kid already has a camp/program -> vanishes (covers self-serve
            AND a reply the founder enters; both write a program row).
          - camp_nudge_dismissed_at within the last 14 days -> snoozed.

        RETIRED 2026-06-26 (founder: "remove the top tip banners — they've all
        seen them long enough"). The persistent top-of-digest nudges are turned
        off. To restore the camp nudge, delete the early return below.
        NOTE: this nudge is what drives parents to log their camps, which feeds
        camp recognition — restoring it is a one-line change.
        """
        return ''
        if not self.user_id or not self.db:
            return ''
        try:
            children = self.db.get_user_children(self.user_id) or []
            if not children:
                return ''  # zero-kids case is the other callout's job
            if any((c.get('programs') or c.get('camp')) for c in children):
                return ''  # already has a camp/program — nothing to nudge
            u = self.db.get_user(self.user_id) or {}
            dismissed = u.get('camp_nudge_dismissed_at')
            if dismissed:
                from datetime import datetime as _dt
                try:
                    dt = _dt.fromisoformat(str(dismissed)) if isinstance(dismissed, str) else dismissed
                    if (_dt.now() - dt).days < 14:
                        return ''
                except Exception:
                    pass
        except Exception:
            return ''
        add_camps_url = f'{self.base_url.rstrip("/")}/settings/children'
        reply_url = ("mailto:hi@dailynest.io?subject=My%20kids%27%20camps"
                     "&body=Here%20are%20my%20kids%27%20camps%20%28and%20which%20kid%29%3A%0A%0A")
        dismiss_url = signed_nudge_dismiss_url(self.base_url, self.user_id, 'camp')
        dismiss_link = (
            f'<a href="{dismiss_url}" style="font-family:Nunito,sans-serif;'
            f'font-size:12px;color:#9A958C;text-decoration:underline;'
            f'margin-left:14px;">Dismiss</a>' if dismiss_url else ''
        )
        return (
            f'<div style="margin:0 0 16px 0;background:#FFFFFF;border:1px solid #E4DCD0;'
            f'border-left:3px solid #E8726A;border-radius:0 12px 12px 0;padding:16px 20px;">'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
            f'letter-spacing:2.4px;text-transform:uppercase;color:#E8726A;margin:0 0 7px 0;">'
            f'Summer prep</div>'
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-weight:500;font-size:16px;'
            f'line-height:1.3;color:#1A1A1F;margin:0 0 6px 0;">'
            f'Camp season’s here. <em style="font-style:italic;color:#4A7AE5;">'
            f'Tell us what your kids are doing.</em></div>'
            f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:14px;line-height:1.55;'
            f'color:#2A2A33;margin:0 0 12px 0;">Add each kid’s camps and programs, and we’ll '
            f'flag the important dates &amp; reminders.</p>'
            f'<a href="{add_camps_url}" style="display:inline-block;background:#4A7AE5;'
            f'color:#FFFFFF;text-decoration:none;font-family:Nunito,sans-serif;font-size:13px;'
            f'font-weight:700;padding:9px 18px;border-radius:100px;letter-spacing:0.2px;">'
            f'Add your camps →</a>'
            f'<a href="{reply_url}" style="font-family:Nunito,sans-serif;font-size:13px;'
            f'color:#4A7AE5;text-decoration:none;margin-left:13px;">or just reply to this email</a>'
            f'{dismiss_link}'
            f'</div>'
        )

    def _v2_render_top_strip(self, actions: List[Dict], today_events: List[Dict]) -> str:
        """Top-of-digest "Who's got what" strip. Renders ONLY when at
        least one of today's items has an assignment. Empty/no-data state
        suppresses the strip entirely so solo-recipient digests stay clean.

        Layout:
          eyebrow: WHO'S GOT WHAT
          rows: [assignee pill] [time] [item title]

        Strip shows ASSIGNED items only. Open items render in their
        normal place further down in the digest and are intentionally
        excluded here so the strip stays a tight "who's got what today"
        glance instead of restating the full day.
        """
        if not self._v2_on_deck_enabled() or not self.user_id or not self.db:
            return ''
        # Build the list of (item_kind, item_id, item_label, time_label) for today's items
        item_specs = []
        labels = {}
        for a in (actions or []):
            aid = a.get('_action_id')
            if not aid:
                continue
            item_specs.append((aid, 'action'))
            labels[(aid, 'action')] = {
                'title': (a.get('task') or '').strip(),
                'time': '',
            }
        for e in (today_events or []):
            eid = e.get('id') or e.get('_event_id') or e.get('event_id')
            if not eid:
                continue
            item_specs.append((eid, 'event'))
            time_lbl = ''
            full_date = e.get('date') or e.get('start_time') or ''
            if not e.get('all_day') and len(full_date) > 10 and ':' in full_date:
                try:
                    dt = datetime.strptime(full_date[:16], '%Y-%m-%d %H:%M')
                    time_lbl = dt.strftime('%-I:%M %p').lower().replace(':00', '')
                except Exception:
                    pass
            labels[(eid, 'event')] = {
                'title': (e.get('title') or '').strip(),
                'time': time_lbl,
            }
        if not item_specs:
            return ''
        try:
            assignments = self.db.get_assignments_for_items(self.user_id, item_specs)
        except Exception as e:
            print(f"[v2 OnDeck] top strip batch fetch failed: {e}")
            return ''
        if not assignments:
            # User-spec'd: only show the strip when at least one item is assigned
            return ''

        # Render rows: assigned items only. Unassigned ("open") items
        # are intentionally skipped — they render in their natural place
        # further down in the digest, and surfacing them up here was
        # restating the full day instead of focusing the eye on the
        # actually-claimed items.
        assigned_rows = []
        parents = self._v2_load_parents()
        parent_by_id = {p['parent_id']: p for p in parents}
        for spec in item_specs:
            ass = assignments.get(spec)
            label = labels.get(spec, {})
            title = label.get('title') or ''
            time_lbl = label.get('time') or ''
            time_html = (
                f'<span style="font-family:Nunito,sans-serif;font-size:10px;font-weight:700;'
                f'color:#8a8a94;letter-spacing:0.4px;text-transform:uppercase;">{_esc(time_lbl)}</span>'
            ) if time_lbl else (
                f'<span style="font-family:Nunito,sans-serif;font-size:10px;font-weight:700;'
                f'color:#8a8a94;letter-spacing:0.4px;text-transform:uppercase;">today</span>'
            )
            if ass:
                p = parent_by_id.get(ass['parent_id']) or {
                    'parent_id': ass['parent_id'],
                    'display_name': ass.get('display_name'),
                    'kind': ass.get('kind'),
                }
                # Soft-tinted pill, matching _v2_render_assignment_block.
                # Replaces the avatar-circle + name combo that regressed
                # when 2ccaa93 redesigned the event-row chip but missed
                # this top-strip caller.
                kind = (p.get('kind') or '').strip().lower()
                raw_name = (p.get('display_name') or '').strip()
                if kind == 'owner':
                    chip_text = 'You'
                    chip_bg = '#DCE7FB'
                    chip_fg = '#3565C7'
                else:
                    chip_text = raw_name
                    chip_bg = '#FBE6E1'
                    chip_fg = '#D55A53'
                assignee_pill = (
                    f'<span style="display:inline-block;background:{chip_bg};color:{chip_fg};'
                    f'font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
                    f'font-size:11px;font-weight:600;letter-spacing:0;'
                    f'padding:3px 11px;border-radius:100px;white-space:nowrap;">'
                    f'{_esc(chip_text)}</span>'
                )
                # Column widths intentionally omitted — auto-sizing keeps
                # the pill + time columns just wide enough for their
                # content and gives long titles ("RSVP to Incoming Pre-K
                # Roof Welcome Event") the room they need on narrow
                # phone widths. Fixed 90px / 60px caused 5-line wraps
                # on 375px screens before May 13.
                assigned_rows.append(
                    f'<tr><td style="padding:5px 14px 5px 0;vertical-align:middle;white-space:nowrap;">{assignee_pill}</td>'
                    f'<td style="padding:5px 10px 5px 0;vertical-align:middle;white-space:nowrap;">{time_html}</td>'
                    f'<td style="padding:5px 0;vertical-align:middle;">'
                    f'<span style="font-family:\'Fraunces\',Georgia,serif;font-size:13px;'
                    f'color:#1a1a1f;line-height:1.4;">{_esc(title)}</span></td></tr>'
                )
            # No else: unassigned items are skipped from the top strip
            # so it stays focused on "who's got what today" only.

        # Top-strip partner nudge: if no co-parent recipient AND nudge wasn't
        # dismissed in the last 14 days, append a small line. Otherwise skip.
        # RETIRED 2026-06-26 (founder: "remove the top tip banners — they've all
        # seen them long enough"). Forced off; to restore, drop the `and False`.
        nudge_html = ''
        if (not self._v2_has_recipient_co_parent()) and False:
            should_nudge = True
            try:
                u = self.db.get_user(self.user_id) or {}
                dismissed = u.get('partner_nudge_dismissed_at')
                if dismissed:
                    from datetime import datetime as _dt
                    try:
                        dt = _dt.fromisoformat(str(dismissed)) if isinstance(dismissed, str) else dismissed
                        days_since = (_dt.now() - dt).days
                        if days_since < 14:
                            should_nudge = False
                    except Exception:
                        pass
            except Exception:
                pass
            if should_nudge:
                nudge_html = (
                    f'<tr><td colspan="3" style="padding:10px 0 2px 0;border-top:1px solid #E4DCD0;">'
                    f'<span style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
                    f'font-size:12px;color:#4a4a52;">Sharing next week with someone?</span> '
                    f'<a href="{self.base_url}/settings/recipients" '
                    f'style="font-family:Nunito,sans-serif;font-size:11px;font-weight:700;'
                    f'color:#4A7AE5;text-decoration:none;letter-spacing:0.2px;margin-left:6px;">'
                    f'→ Add a partner</a></td></tr>'
                )

        eyebrow = (
            f'<div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;'
            f'color:#E8726A;letter-spacing:1.8px;text-transform:uppercase;margin:0 0 8px 0;">'
            f'Today &middot; Who\'s got what</div>'
        )
        return (
            f'<div style="background:#FFFFFF;border:1px solid #E4DCD0;border-top:3px solid #E8726A;'
            f'border-radius:10px;padding:14px 16px;margin:6px 0 22px 0;">'
            f'{eyebrow}'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;border-collapse:collapse;">'
            f'{"".join(assigned_rows)}{nudge_html}</table></div>'
        )

    # Positive evidence that a sender display name is an ORGANIZATION, not a
    # person. A program/camp/school name almost always carries one of these
    # tokens; a human's name ("David Cohen", "Becky Davis") carries none. We
    # require this evidence before treating a display name as an org so we never
    # label a row with the name of the person who happened to sign the email.
    _ORG_NAME_TOKENS = frozenset({
        'camp', 'school', 'academy', 'preschool', 'nursery', 'daycare',
        'kindergarten', 'montessori', 'university', 'college', 'institute',
        'temple', 'synagogue', 'church', 'parish', 'ministry', 'congregation',
        'center', 'centre', 'club', 'studio', 'gym', 'gymnastics', 'dance',
        'sports', 'league', 'soccer', 'baseball', 'basketball', 'tennis',
        'swim', 'swimming', 'martial', 'karate', 'taekwondo', 'fitness',
        'foundation', 'association', 'society', 'council', 'committee', 'pta',
        'pto', 'ptsa', 'troop', 'scouts', 'ymca', 'ywca', 'jcc', 'museum',
        'library', 'theater', 'theatre', 'orchestra', 'choir', 'conservatory',
        'music', 'arts', 'education', 'learning', 'tutoring', 'enrichment',
        'program', 'programs', 'summer', 'recreation', 'parks', 'district',
        'department', 'office', 'team', 'group', 'studios', 'inc', 'llc',
        'co', 'corp', 'company', 'services', 'clinic', 'dentistry', 'medical',
        'pediatrics', 'pediatric', 'health', 'hospital', 'collective',
        'cooperative', 'coop', 'gan', 'yeshiva', 'hebrew', 'sunday',
    })

    def _v2_display_name_is_org(self, name: str) -> bool:
        """True only when a sender display name carries positive ORG evidence
        (an _ORG_NAME_TOKENS word). A person's name or a bare brand has none, so
        we err toward 'not an org' -> the caller skips labeling rather than
        printing a human's name as the program. Conservative by design: a real
        org with no generic token (e.g. 'Sacred Heart') is missed, which only
        costs a prefix, never a wrong one."""
        words = {w for w in re.split(r'[^a-z0-9]+', (name or '').lower()) if w}
        # match a word or its singular form (Schools -> school, Academies ->
        # academy) so plural org words still register.
        for w in words:
            if (w in self._ORG_NAME_TOKENS
                    or w.rstrip('s') in self._ORG_NAME_TOKENS
                    or (w.endswith('ies') and w[:-3] + 'y' in self._ORG_NAME_TOKENS)):
                return True
        return False

    # Subdomain labels that are bulk-mail/transactional noise, stripped before
    # reading the registrable domain so a school on news.ecfs.org reads as
    # 'ecfs'. Mirrors attribution_rules._MARKETING_SUBDOMAIN_PREFIXES plus the
    # common ESP relay labels.
    _DOMAIN_NOISE_LABELS = frozenset({
        'mg', 'marketing', 'promo', 'promotion', 'promotions', 'newsletter',
        'news', 'mail', 'email', 'plans', 'updates', 'offers', 'deals', 'shop',
        'store', 'transactional', 'campaigns', 'campaign', 'offer', 'specials',
        'sale', 'rewards', 'loyalty', 'members', 'discount', 'mailer',
        'broadcast', 'www', 'em', 'e', 'send', 'sends', 'go', 'links', 'link',
        'click', 'track', 'smtp', 'comms', 'cmail', 'list', 'lists', 'reply',
        'in', 'out', 'noreply', 't', 'm', 'web',
    })

    # Approach 2: curated, hand-verified domain -> clean org name. SMALL and
    # high-confidence by policy — only national orgs/platforms with a stable
    # registrable domain and an unambiguous name. A wrong KEY just fails to
    # match (safe); only wrong VALUES are dangerous, so values are verified.
    # Extend from telemetry, not from guesses. Keyed on the registrable domain
    # (last two labels), lowercased.
    _CURATED_DOMAIN_ORG = {
        'girlscouts.org': 'Girl Scouts',
        'littleleague.org': 'Little League',
        'ayso.org': 'AYSO',
    }

    # Tokens whose mere presence as a SUBSTRING of a run-together domain label
    # is evidence the label is multiword (so Approach 3 must NOT title-case it
    # whole). Org-type words + a few very common place/qualifier words. Hitting
    # any of these biases the heuristic tier hard toward '' (no mangled prefix).
    _DERIV_MULTIWORD_MARKERS = frozenset({
        'temple', 'synagogue', 'church', 'chapel', 'parish', 'school',
        'schools', 'academy', 'preschool', 'nursery', 'daycare', 'camp',
        'center', 'centre', 'club', 'gym', 'gymnastics', 'dance', 'music',
        'arts', 'sports', 'soccer', 'baseball', 'basketball', 'swim',
        'league', 'scouts', 'troop', 'jcc', 'ymca', 'ywca', 'learning',
        'education', 'tutoring', 'enrichment', 'montessori', 'kids', 'kid',
        'children', 'youth', 'family', 'community', 'green', 'blue', 'north',
        'south', 'east', 'west', 'valley', 'hill', 'hills', 'lake', 'park',
        'parks', 'day', 'the', 'and', 'for', 'university', 'college', 'fitness',
        'studio', 'studios', 'foundation', 'association', 'recreation', 'town',
        'city', 'county', 'district', 'hebrew', 'jewish', 'catholic',
        'christian',
    })

    @staticmethod
    def _v2_squash(s: str) -> str:
        """Lowercase alnum-only squash for fuzzy org<->domain matching."""
        import re as _re_sq
        return _re_sq.sub(r'[^a-z0-9]', '', (s or '').lower())

    def _v2_sender_domain(self, source_sender: str) -> str:
        """The email domain from a sender string, lowercased; '' if none."""
        import re as _re_d
        m = _re_d.search(r'@([a-z0-9.\-]+)', (source_sender or '').lower())
        return m.group(1).strip('.') if m else ''

    def _v2_registered_org_names(self) -> list:
        """Cached list of the org/program names this family ACTUALLY entered:
        each kid's school, camp, and typed program names. These are clean,
        human-typed strings — the high-precision source for deriving a real
        program name from a person-signed sender's domain (Approach 1)."""
        if getattr(self, '_registered_orgs_cache', None) is None:
            names = []
            seen = set()
            try:
                for c in (self.db.get_user_children(self.user_id) or []):
                    cands = []
                    for f in ('school', 'camp'):
                        v = c.get(f)
                        if isinstance(v, str):
                            # camp may be a comma-joined multi-camp string.
                            cands.extend(p.strip() for p in v.split(','))
                    for prog in (c.get('programs') or []):
                        if isinstance(prog, dict):
                            cands.append((prog.get('name') or '').strip())
                    for nm in cands:
                        # Need >= 4 squashed chars to match a domain meaningfully
                        # without spurious short-token collisions.
                        if nm and len(self._v2_squash(nm)) >= 4:
                            key = nm.lower()
                            if key not in seen:
                                seen.add(key)
                                names.append(nm)
            except Exception:
                pass
            self._registered_orgs_cache = names
        return self._registered_orgs_cache

    def _v2_domain_tokens(self, domain: str):
        """(registrable_domain, [signal tokens]) from a domain. Drops the final
        TLD label + bulk-mail noise labels; returns the squashed non-noise
        labels plus their concatenation as candidate match tokens."""
        labels = [l for l in (domain or '').split('.') if l]
        if len(labels) < 2:
            return '', []
        registrable = '.'.join(labels[-2:])
        body = labels[:-1]   # drop TLD label
        body = [l for l in body if l not in self._DOMAIN_NOISE_LABELS]
        sq = [self._v2_squash(l) for l in body]
        sq = [s for s in sq if s]
        tokens = set(sq)
        if sq:
            tokens.add(''.join(sq))
        return registrable, [t for t in tokens if len(t) >= 3]

    def _v2_match_registered_org(self, domain: str) -> str:
        """Approach 1: return the family's REGISTERED org name whose squashed
        form matches the sender domain (exact, length-guarded containment, or
        a >=3-char acronym of a multi-word registered name equal to a domain
        label). Empty when nothing matches. High precision: it only ever emits
        a name the family typed, keyed on their own org's domain."""
        registrable, tokens = self._v2_domain_tokens(domain)
        if not tokens:
            return ''
        token_set = set(tokens)
        for name in self._v2_registered_org_names():
            nsq = self._v2_squash(name)
            if not nsq:
                continue
            for tok in token_set:
                if tok == nsq:
                    return name
                if len(nsq) >= 6 and nsq in tok:
                    return name
                if len(tok) >= 6 and tok in nsq:
                    return name
            # Acronym: "Greenwich Country Day School" -> "gcds" vs a domain
            # label. >= 3 letters, exact label match only.
            words = [w for w in re.split(r'[^a-z0-9]+', name.lower()) if w]
            if len(words) >= 3:
                acro = ''.join(w[0] for w in words)
                if len(acro) >= 3 and acro in token_set:
                    return name
        return ''

    def _v2_derive_single_token(self, domain: str) -> str:
        """Approach 3 (HEURISTIC, gated dark by default): title-case a domain
        whose registrable form is a SINGLE opaque, pronounceable proper-noun
        word ('ramaquois.com' -> 'Ramaquois'). Returns '' for anything that
        smells multiword/acronym/ambiguous — biased hard toward '' so it never
        mangles ('templesholom', 'greenwichschools', 'cshnyc' all -> '')."""
        labels = [l for l in (domain or '').split('.') if l]
        if len(labels) != 2:
            return ''                       # only simple name.tld
        sld, tld = labels
        if tld not in ('com', 'org', 'net', 'io', 'co', 'edu'):
            return ''
        if not sld.isalpha():               # no digits/hyphens
            return ''
        if not (5 <= len(sld) <= 14):
            return ''
        vowels = sum(1 for ch in sld if ch in 'aeiou')
        if vowels / len(sld) < 0.30:        # acronym guard ('cshnyc' -> 0.0)
            return ''
        # Multiword evidence: any marker word appears but isn't the whole
        # label -> treat as run-together and bail rather than mangle.
        for mk in self._DERIV_MULTIWORD_MARKERS:
            if mk in sld and mk != sld:
                return ''
        return sld.capitalize()

    def _v2_org_from_domain(self, source_sender: str) -> str:
        """Domain-derived program name for person-signed / bare-address mail
        that carries no org-token display name. Priority: (1) the family's
        REGISTERED org names, (2) a curated high-confidence domain map, (3) the
        gated heuristic single-token fallback. Returns '' (today's behavior)
        unless one of these yields a clean, confident org name. Pure +
        fail-open: any error -> ''.

        Gated on _program_prefix_enabled() so the whole feature reverts with the
        one PROGRAM_PREFIX_ENABLED switch and the flag-OFF legacy path stays
        byte-identical (person/bare senders -> '', exactly as before)."""
        try:
            if not _program_prefix_enabled():
                return ''
            domain = self._v2_sender_domain(source_sender)
            if not domain:
                return ''
            # Approach 1 — registered match (LIVE, high precision).
            name = self._v2_match_registered_org(domain)
            if name:
                return name
            # Approach 2 — curated map (LIVE, hand-verified values).
            labels = [l for l in domain.split('.') if l]
            if len(labels) >= 2:
                registrable = '.'.join(labels[-2:])
                curated = self._CURATED_DOMAIN_ORG.get(registrable)
                if curated:
                    return curated
            # Approach 3 — heuristic single token (DARK unless opted in).
            if _program_prefix_domain_guess_enabled():
                return self._v2_derive_single_token(domain)
            return ''
        except Exception as e:
            print(f"[v2 org-from-domain] skipped (non-fatal): {e}")
            return ''

    def _v2_extract_org_name(self, source_sender: str) -> str:
        """Clean org/camp name from a sender, for labeling a standalone bring
        item or prefixing a title. Returns the DISPLAY name
        ("Packer Summer Camp <camp@...>" -> "Packer Summer Camp") when it
        looks like an organization. For a personal-name display
        ("David Cohen <...>"), a lone brand ("Tordre <...>"), OR a bare email
        address it then tries to derive the program from the DOMAIN
        (registered-org match / curated map / gated heuristic) — returning that
        clean name, or '' if none is confident. Empty for generic/automated
        senders. We never surface a raw email or a human's name as a label."""
        s = (source_sender or '').strip()
        if not s:
            return ''
        low = s.lower()
        _GENERIC = ('noreply', 'no-reply', 'do-not-reply', 'donotreply',
                    'notifications@', 'mailer', 'info@', 'admin@', 'support@',
                    'automated', 'bounce')
        if any(g in low for g in _GENERIC):
            return ''
        import re as _re_org
        m = _re_org.match(r'^"?([^"<]+?)"?\s*<', s)
        if m:
            name = m.group(1).strip()
            if name and '@' not in name and self._v2_display_name_is_org(name):
                # Org-token display name wins first (unchanged behavior).
                return name
            # Personal name / lone brand: derive from the domain instead.
            return self._v2_org_from_domain(s)
        return self._v2_org_from_domain(s)   # bare email -> try the domain

    # CLASS 4: subject connectives that trail the program name ("Story Time Chess
    # Lessons FOR Caroline!" -> "Story Time Chess"). We cut the subject at the
    # first of these to isolate the leading program phrase.
    _SUBJECT_ORG_TAIL_RE = re.compile(
        r'\s+(?:for|with|at|update|updates|reminder|reminders|news|'
        r'newsletter|schedule|registration|lessons?|classes?|class|'
        r'sessions?|info|information|details?|re|fwd?)\b',
        re.IGNORECASE,
    )
    # Generic head words that never stand alone as a program name — if the subject
    # collapses to only these, we have no org.
    _SUBJECT_ORG_GENERIC = frozenset({
        'the', 'a', 'an', 'your', 'our', 'my', 'this', 'that', 'new',
        'important', 'update', 'reminder', 'hello', 'hi', 'hey', 'welcome',
        'lessons', 'lesson', 'class', 'classes', 'session', 'sessions',
        'registration', 'schedule', 'news', 'newsletter', 'info',
    })

    def _v2_org_from_subject(self, source_subject: str) -> str:
        """CLASS 4 — derive a program/org name from a SUBJECT line when the sender
        yields none (a person-signed gmail thread: 'Story Time Chess Lessons for
        Caroline!' -> 'Story Time Chess'). Strips Re:/Fwd:, cuts at the first
        connective ('for'/'with'/'lessons'/...), title-cases the surviving lead
        phrase, and returns '' when the residue is generic/empty or a single
        generic word. Conservative + fail-open — the point is a HIGH-CONFIDENCE
        multi-word program name, never a guess.

        A subject with the kid's own name at the head ('Caroline's chess') is NOT
        an org and self-excludes because the residue would be a personal name; we
        also require >= 2 surviving words so a bare 'Chess' doesn't over-prefix."""
        try:
            s = (source_subject or '').strip()
            if not s:
                return ''
            s = _FOLD_SUBJECT_PREFIX_RE.sub('', s)  # drop Re:/Fwd:
            s = re.sub(r'[!?.]+\s*$', '', s).strip()
            # Drop a leading possessive ("Caroline's Chess" -> "Chess") so a
            # kid-headed subject can't masquerade as an org name.
            s = re.sub(r"^\s*[A-Za-z][\w-]*['’]s\s+", '', s).strip()
            m = self._SUBJECT_ORG_TAIL_RE.search(s)
            head = (s[:m.start()] if m else s).strip()
            words = [w for w in re.split(r'\s+', head) if w]
            if len(words) < 2:
                return ''  # need a distinctive multi-word program name
            low = [w.lower().strip(".,':;") for w in words]
            if all(w in self._SUBJECT_ORG_GENERIC for w in low):
                return ''
            # Title-case for display; keep short words lowercase mid-phrase only
            # if they're already lowercase connectives (rare after the cut).
            disp = ' '.join(w if w.isupper() else w.capitalize() for w in words)
            return disp
        except Exception:
            return ''

    def _v2_generic_title_org_prefix(self, title: str, item: dict,
                                     kid: str = None) -> str:
        """CLASS 4 — when a title is GENERIC ('Lesson cancelled') and an org name
        is extractable from the sender OR the subject, force 'Org: title' EVEN
        when a kid pill exists (the ordinary org-prefix path skips kid-specific
        rows). Anchor: 'Lesson cancelled' (Caroline) from a Story Time Chess
        thread -> 'Story Time Chess: Lesson cancelled'.

        Narrow trigger: the title must match _GENERIC_STATUS_TITLE_RE (a status
        verb on a generic activity noun, <= 4 words). A specific title ('Piano
        recital cancelled at Carnegie') never matches. When no org is extractable
        the title is unchanged. Gated by _generic_title_org_enabled at the call
        site. Deterministic + fail-open."""
        try:
            t = (title or '').strip()
            if not t or not _GENERIC_STATUS_TITLE_RE.match(t):
                return title
            it = item or {}
            org = self._v2_extract_org_name(it.get('source_sender') or '')
            if not org:
                org = self._v2_org_from_subject(it.get('source_subject') or '')
            if not org:
                return title  # no org from sender or subject -> leave generic
            if self._v2_org_in_title(org, t):
                return title  # already named (shouldn't happen for a generic t)
            return f"{org}: {t}"
        except Exception as e:
            print(f"[v2 generic-title-org] skipped (non-fatal): {e}")
            return title

    # Org-name tokens too generic to prove the org already appears in a title.
    _ORG_PREFIX_STOPWORDS = frozenset({
        'the', 'and', 'for', 'inc', 'llc', 'co', 'of', 'at', 'a', 'an',
        'team', 'club', 'studio', 'center', 'centre', 'school',
    })

    def _v2_org_prefix_promo_title(self, title: str, raw_title: str,
                                   source_sender: str, kid: str = None) -> str:
        """Prefix the sender org's display name onto a generic promo-shaped
        title (2026-06-11 founder feedback): "Classes for 9 Months & Up This
        Summer! 😎" from Elite Gymnastics says nothing about WHO — render it
        as "Elite Gymnastics: Classes for 9 Months & Up This Summer".

        Conservative by construction; ALL of these must hold:
          - the sender has a clean non-generic display name
            (_v2_extract_org_name; noreply/info@/bare addresses yield '')
          - the RAW title carried a subject-line artifact (trailing "!"
            or an emoji)
          - the title matches a promo cue (_TITLE_PROMO_CUE_RE)
          - the title names no honoree party and no specific kid
          - no distinctive org-name token already appears in the title
            (the no-double-prefix guard)
        The trailing "!" is dropped when prefixing (it's a subject-line
        artifact, and the prefixed form reads as an announcement). Fail-open
        to the unchanged title."""
        try:
            t = (title or '').strip()
            if not t:
                return title
            org = self._v2_extract_org_name(source_sender or '')
            if not org:
                return title
            raw = (raw_title or t)
            artifact = bool(_EMOJI_RE.search(raw)) or raw.rstrip().endswith('!')
            if not artifact:
                return title
            if not _TITLE_PROMO_CUE_RE.search(t):
                return title
            import logistics_grouping as _lg_org
            if _lg_org.event_key(t):
                return title         # names someone's party — not a promo
            k = (kid or '').strip()
            if (k and k.lower() not in ('family', 'unknown', 'both')
                    and re.search(rf'\b{re.escape(k)}\b', t, re.I)):
                return title         # kid-specific — not a generic promo
            org_words = [w for w in re.split(r'[^A-Za-z0-9]+', org)
                         if len(w) >= 3
                         and w.lower() not in self._ORG_PREFIX_STOPWORDS]
            t_norm = ' ' + re.sub(r'[^a-z0-9]+', ' ', t.lower()).strip() + ' '
            if not org_words or any(f' {w.lower()} ' in t_norm
                                    for w in org_words):
                return title         # org already present (or unprovable)
            return f"{org}: {t.rstrip(' !')}"
        except Exception as e:
            print(f"[v2 org-prefix] skipped (non-fatal): {e}")
            return title

    def _v2_org_in_title(self, org: str, title: str) -> bool:
        """Shared no-double-prefix / program-present check used by BOTH CHANGE 1
        (skip prefixing when the org already appears in the title) and CHANGE 2
        (a row may go pill-less only when the program name carries the 'who').
        Mirrors the token-overlap test inside _v2_org_prefix_promo_title:
        distinctive org tokens (>= 3 chars, not a stopword) matched whole-word
        against the normalized title. Fail-safe to False (= 'not present')."""
        try:
            t = (title or '').strip()
            if not org or not t:
                return False
            # Only DISTINCTIVE tokens prove the org is already named. Generic
            # org-type / qualifier words ('Camp', 'Day', 'Country', 'School',
            # 'Summer', ...) appear in countless titles ('Water Day', 'first day
            # of camp'), so counting them made the no-double-prefix guard
            # suppress the prefix on nearly every camp row (2026-06-28: 'Ramapo
            # Country Day Camp' never prefixed because 'Camp'/'Day' are in the
            # titles). Exclude them so only 'Ramapo' decides.
            _generic = (self._ORG_PREFIX_STOPWORDS | self._ORG_NAME_TOKENS
                        | {'country', 'day', 'summer', 'winter', 'spring',
                           'fall', 'new', 'old', 'greater'})
            org_words = [w for w in re.split(r'[^A-Za-z0-9]+', org)
                         if len(w) >= 3 and w.lower() not in _generic]
            if not org_words:
                return False
            t_norm = ' ' + re.sub(r'[^a-z0-9]+', ' ', t.lower()).strip() + ' '
            return any(f' {w.lower()} ' in t_norm for w in org_words)
        except Exception:
            return False

    def _detected_camp_names(self) -> list:
        """The user's active (non-dismissed) detected-camp canonical names, for
        FIX 3 org-name canonicalization. Cached per DigestSender so a digest with
        many camp rows hits the DB once. Fail-safe to [] (no DB / no user_id /
        query error) — canonicalize_org treats [] as a no-op, so the prefix is
        the raw extracted org exactly as before."""
        cached = getattr(self, '_detected_camp_names_cache', None)
        if cached is not None:
            return cached
        names = []
        try:
            if self.db and self.user_id and hasattr(self.db, 'get_detected_camps'):
                for row in (self.db.get_detected_camps(self.user_id) or []):
                    nm = (row.get('camp_name') or '').strip()
                    if nm and nm not in names:
                        names.append(nm)
        except Exception as e:
            print(f"[v2 program-prefix] detected-camp load skipped (non-fatal): {e}")
            names = []
        self._detected_camp_names_cache = names
        return names

    def _v2_prefix_program(self, title: str, raw_title: str, item: dict,
                           kid: str = None,
                           off_passthrough: bool = False) -> str:
        """CHANGE 1 — prefix the sender's org/program name onto a title so a
        parent whose kids span multiple programs can tell rows apart at a glance
        ("order duffel bag" -> "Camp Wildwood: order duffel bag").

        SUBSUMES the two older prefix helpers (activity_normalize.enrich_camp_title
        + self._v2_org_prefix_promo_title): when PROGRAM_PREFIX_ENABLED is ON this
        is the ONLY title-prefix applied — it is NOT stacked on the legacy two.

        Flag default OFF, read at call time. When OFF the change is invisible:
          - event-row site (off_passthrough=False): reproduce the legacy
            two-helper pipeline exactly, so the rollback is byte-identical.
          - action-row + subject-lead sites (off_passthrough=True): return the
            title unchanged — those sites applied no prefix before this change.

        Org name comes from _v2_extract_org_name, which returns '' for
        generic/automated/bulk/bare senders, so forwarded + bulk senders
        self-exclude (no prefix). Fail-open to the unchanged title."""
        item = item or {}
        if not _program_prefix_enabled():
            if off_passthrough:
                return title
            # Legacy event-row pipeline, preserved verbatim for a dark rollback.
            try:
                from activity_normalize import enrich_camp_title
                title = enrich_camp_title(title, item.get('source_sender'))
            except Exception:
                pass
            try:
                title = self._v2_org_prefix_promo_title(
                    title, raw_title, item.get('source_sender') or '', kid=kid)
            except Exception:
                pass
            return title
        # Flag ON: single uniform "Org: title" prefix. Colon separator, never an
        # em-dash (universal no-em-dash rule — em-dashes read as AI-generated).
        try:
            t = (title or '').strip()
            if not t:
                return title
            org = self._v2_extract_org_name(item.get('source_sender') or '')
            if not org:
                return title          # generic/bulk/bare sender self-excludes
            # FIX 3 (CONTENT_QUALITY_FIXES, default OFF): if this org name is a
            # fuzzy variant of exactly one of the user's detected-camp canonical
            # names ('Ramapo Camp' -> 'Ramapo Country Day Camp'), normalize the
            # prefix so every row from one program reads identically. Only when
            # exactly one detected camp matches; two-camp ambiguity + non-camp
            # orgs pass through untouched. Fail-open to the extracted org.
            if _content_quality_fixes_enabled():
                try:
                    from org_canonical import canonicalize_org
                    # SOURCE VERIFICATION (org-label fabrication fix): pass THIS
                    # email's sender so a stored canonical naming a person the
                    # sender never carries ('Erik Landgren at ECFS' on a
                    # 'Summer at ECFS <summercamp@ecfs.org>' mail) can't win —
                    # it falls back to the cleaned sender org instead.
                    org = canonicalize_org(
                        org, self._detected_camp_names(),
                        source_sender=item.get('source_sender') or '')
                except Exception:
                    pass
            if self._v2_org_in_title(org, t):
                return title          # no-double-prefix guard
            return f"{org}: {t}"
        except Exception as e:
            print(f"[v2 program-prefix] skipped (non-fatal): {e}")
            return title

    def _v2_log_pill_decision(self, item: dict, decision, reason: str) -> None:
        """Shadow telemetry for CHANGE 2 — one line per resolver decision so the
        kid / Family / pill-less split can be audited on real inboxes before the
        suppression is trusted. Fail-silent; no PII beyond what is already
        printed by adjacent render-time logs (sender/title).

        Also mirrored into digest_quality_events (best-effort) so the flip's
        effect is measurable in the DB, not just stdout — the new CHANGE-2b
        outcomes ('pill-less:org-forced-into-title', 'family:no-org-residual')
        are what the founder watches during the shadow week."""
        try:
            it = item or {}
            print(f"[blank-attr] decision={decision!r} reason={reason} "
                  f"child={(it.get('child') or '')!r} "
                  f"sender={(it.get('source_sender') or '')!r}")
        except Exception:
            pass
        # DB telemetry — fail-silent, never raise into the render. `detail`
        # carries the reason so the flip's kid / Family / pill-less / org-forced
        # split is a GROUP BY detail away in digest_quality_events.
        try:
            if self.db and self.user_id and hasattr(self.db, 'log_quality_event'):
                self.db.log_quality_event(
                    user_id=self.user_id, kind='pill_decision', detail=reason)
        except Exception:
            pass

    def _v2_resolve_pill(self, item: dict, title: str = None):
        """CHANGE 2 — resolve the attribution pill for a row. Returns a
        (pill, title) tuple:
            pill  = a kid name (confident attribution),
                    'Family'   (genuine whole-family content / safe fallback), or
                    None       (render NO pill).
            title = the (possibly org-forced) title the caller should render.

        The tuple return exists for CHANGE 2b (UNKNOWN_PILLLESS_ENFORCED): the
        Unknown-no-program branch FORCES the org into the title and returns
        pill-less, so the resolver has to hand the rewritten title back to the
        row renderer. When 2b is OFF the returned title is the caller's title
        unchanged, so the tuple is a transparent no-op.

        Replaces the scattered `item.get('child') or 'Family'` fallbacks and the
        forced Unknown->Family coercion. When BLANK_ATTRIBUTION_ENABLED is OFF
        (the default — and whenever CHANGE 1 is off) it returns
        (child or 'Family', title), byte-identical to the prior render.

        When BLANK_ATTRIBUTION is ON, an Unknown/blank attribution renders
        PILL-LESS when the program/org name is already in the (post-CHANGE-1)
        title. When it is NOT, behavior depends on CHANGE 2b:
          * 2b OFF (default): fall back to a 'Family' pill (never an orphan) —
            byte-identical to the prior CHANGE-2 render.
          * 2b ON: FORCE the org into the title (reusing the CHANGE-1
            program-prefix machinery) and render pill-less. 'Family' is returned
            ONLY for parser-asserted family/both, plus the narrow residual where
            NO org is extractable at all (personal-gmail forwards etc.), which is
            shadow-logged 'family:no-org-residual' so that bucket is measurable.
        CHANGE 1 must run BEFORE this. Shadow-logs each decision."""
        item = item or {}
        # Read child OR child_name — action rows loaded from action_items carry
        # the kid in child_name, and only some upstream passes copy it into
        # child. Reading only `child` treated a KNOWN, registered kid as Unknown
        # (heather.n.soffer 2026-07-08: 'Charles' dropped, the org 'New York
        # Empire Baseball' promoted into the title + shown as the attribution).
        # This is the same `child or child_name` fallback used throughout the
        # renderer. Byte-identical when `child` is set.
        raw = (item.get('child') or item.get('child_name') or '').strip()
        # SHADOW TELEMETRY (log-only, no flag): count what the evidence bar WOULD
        # demote — an item that currently renders a kid pill whose stamped
        # evidence is 'inferred'. Fires regardless of any flag (even in full
        # production dark) so we can report "flipping demotes N% of pills" from a
        # day of data before the flip. The DB-mirrored 'would-demote:inferred'
        # decision is a GROUP BY away in digest_quality_events. Fail-silent.
        try:
            _sh_raw = raw.lower()
            _sh_ev = (item.get('_attribution_evidence')
                      or item.get('attribution_evidence') or '')
            if (_sh_ev == 'inferred' and _sh_raw
                    and _sh_raw not in ('family', 'unknown', 'both')
                    and not _pill_evidence_bar_enabled()
                    and not getattr(self, '_force_pill_evidence_bar', False)):
                print(f"[evidence-bar] would-demote inferred pill "
                      f"child={raw!r} sender={(item.get('source_sender') or '')!r}")
                if self.db and self.user_id and hasattr(self.db, 'log_quality_event'):
                    self.db.log_quality_event(
                        user_id=self.user_id, kind='pill_decision',
                        detail='would-demote:inferred')
        except Exception:
            pass
        if not _blank_attribution_enabled():
            return (raw or 'Family', title)
        low = raw.lower()
        if low and low not in ('family', 'unknown', 'both'):
            # A named kid pill. PILL_EVIDENCE_BAR: a pill is a claim requiring
            # evidence. When the item's stamped evidence is 'inferred' (a guess),
            # demote it to the SAME pill-less + org-forced-title path the Unknown
            # branch uses — the org carries the 'who', we don't guess a kid.
            # Grounded evidence (named_in_source / single_kid_household /
            # enrolled_program / user_binding) and NULL/legacy evidence keep the
            # pill. Read _attribution_evidence (fresh parsed item) OR
            # attribution_evidence (DB-loaded coming_up row) — one key covers both.
            evidence = (item.get('_attribution_evidence')
                        or item.get('attribution_evidence') or '')
            if evidence == 'inferred':
                # Env flag OR a dedicated bar-preview force (distinct from the 2b
                # _force_unknown_pillless preview, so previewing plain 2b never
                # accidentally demotes inferred kid pills). The force attribute
                # is inert until an admin preview sets it.
                bar_force = getattr(self, '_force_pill_evidence_bar', False)
                if _pill_evidence_bar_enabled() or (
                        bar_force and _unknown_pillless_enforced(force=True)):
                    demoted = self._v2_demote_inferred_pillless(item, title)
                    if demoted is not None:
                        return demoted
                    # Could not extract an org to carry the who — keep the pill
                    # rather than orphan the row (fail toward showing).
                    self._v2_log_pill_decision(item, raw, 'kid:inferred-kept-no-org')
                    return (raw, title)
                # Flag OFF: the pre-gate shadow counter above already logged the
                # would-demote; render today's pill unchanged.
                return (raw, title)
            self._v2_log_pill_decision(item, raw, 'kid')
            return (raw, title)
        if low in ('family', 'both'):
            self._v2_log_pill_decision(item, 'Family', 'family:genuine')
            return ('Family', title)
        # Unknown / blank attribution.
        org = self._v2_extract_org_name(item.get('source_sender') or '')
        if org and self._v2_org_in_title(org, title):
            self._v2_log_pill_decision(item, None, 'pill-less:program-in-title')
            return (None, title)
        # No program in the title. CHANGE 2b decides whether we force the org in
        # + go pill-less, or fall back to a Family pill.
        force = getattr(self, '_force_unknown_pillless', False)
        if org and _unknown_pillless_enforced(force=force):
            demoted = self._v2_demote_inferred_pillless(
                item, title, reason='pill-less:org-forced-into-title')
            if demoted is not None:
                return demoted
            self._v2_log_pill_decision(item, 'Family', 'family:no-program-fallback')
            return ('Family', title)
        if not org and _unknown_pillless_enforced(force=force):
            # RESIDUAL: no org extractable from the sender (bare personal
            # forward). A row with neither a kid NOR an org is a true orphan —
            # keep the Family fallback for this narrow bucket, but tag it so we
            # can measure whether it needs its own answer later.
            self._v2_log_pill_decision(item, 'Family', 'family:no-org-residual')
            return ('Family', title)
        self._v2_log_pill_decision(item, 'Family', 'family:no-program-fallback')
        return ('Family', title)

    def _v2_demote_inferred_pillless(self, item: dict, title: str,
                                     reason: str = 'pill-less:inferred-demoted'):
        """Force the org into the title via the SAME CHANGE-1 machinery
        (_v2_prefix_program → canonicalization + double-prefix guard) and return
        (None, forced_title) so the row renders pill-less with the org carrying
        the 'who'. Shared by the Unknown-no-program branch (CHANGE 2b, which
        passes reason='pill-less:org-forced-into-title' so its existing telemetry
        is preserved) and the PILL_EVIDENCE_BAR inferred-kid demotion (default
        reason 'pill-less:inferred-demoted'), so a forced prefix reads
        identically whichever path demoted it.

        Returns None when no org is extractable OR the prefix machinery raises —
        the caller decides the fallback (Family for the Unknown branch; keep the
        pill for the inferred-kid branch, so a grounded-enough row is never
        orphaned). off_passthrough=True: only the uniform 'Org: title' prefix,
        never the legacy camp/promo helpers."""
        org = self._v2_extract_org_name(item.get('source_sender') or '')
        if not org:
            return None
        try:
            forced = self._v2_prefix_program(
                title, title, item, kid=None, off_passthrough=True)
            if forced and forced != title:
                self._v2_log_pill_decision(item, None, reason)
                return (None, forced)
            # Guard already had the org in the title (or prefix declined): still
            # pill-less — the org already carries the 'who'.
            self._v2_log_pill_decision(item, None, reason)
            return (None, title)
        except Exception as e:
            print(f"[evidence-bar] org-force skipped (non-fatal): {e}")
            return None

    @staticmethod
    def _v2_why_subtitle(item: dict, source_org: str = '',
                         suppress_texts=None, send_date_str: str = '') -> str:
        """One-line grounded 'why' subtitle, set by the synthesis pass
        (item['_why']). Empty when absent — so it only renders for
        synthesis-enabled users, and is byte-identical to today otherwise.

        Also renders a small coral flag when an imminent item was RESURFACED
        from a past dismiss (the imminence override) so the parent knows they'd
        hidden it — we surface it anyway because it's happening now."""
        out = ''
        if item.get('_resurfaced_dismissed'):
            out += (
                '<div style="font-family:Nunito,-apple-system,sans-serif;'
                'font-size:12px;line-height:1.4;color:#E8726A;font-weight:700;'
                'margin:5px 0 0 0;">You’d hidden this. Showing it because '
                'it’s coming up.</div>'
            )
        # Prefer the synthesized grounded why; otherwise fall back to the
        # parser's stored description ("1-2 concrete sentences pulled from the
        # email explaining what this is and what action it enables" —
        # claude_parser:1566). It's extracted from the source email, so it can't
        # hallucinate, and it's what makes an opaque title like "Summer Loan
        # Program" self-explanatory. Trimmed to one tidy line, and skipped when
        # it's just the title restated.
        # Defect 6 (2026-06-11): calendar-invite chrome ("Add event on Fri.
        # Jun. 12 ... to your calendar", "Going? Yes/No/Maybe", "view on
        # Google Calendar") is machine boilerplate, never content. Stripped
        # here — the same sanitize chokepoint as entities/dashes — so it
        # can't become the description line.
        from title_utils import strip_calendar_boilerplate as _strip_cal
        _why_raw = item.get('_why')
        why = _strip_cal(_unescape_entities(
            (_why_raw if isinstance(_why_raw, str) else '').strip())).strip()
        # FIX B — cap the wall. The synthesized _why renders here UNCAPPED while the
        # description fallback below is capped (truncate_at_word 180). A multi-sentence
        # synth blob (e.g. a cross-bin-merged camp event under FIX A) renders as a wall
        # of prose. Cap _why to ONE sentence (or first line) + the same 180 backstop so
        # an unfolded camp event can't render a wall. Render-only, fail-open. Dark by
        # default: gated on CAMP_WHY_CAP_ENABLED (default-OFF; read at call time). OFF =
        # byte-identical to current prod (uncapped _why).
        if why:
            import os as _os
            if (_os.environ.get('CAMP_WHY_CAP_ENABLED') or '').strip().lower() \
                    in ('1', 'true', 'yes', 'on'):
                try:
                    import re as _re
                    _wsents = [s.strip() for s
                               in _re.split(r'(?<=[.!?])\s+|\n+', why) if s.strip()]
                    if _wsents:
                        why = truncate_at_word(_wsents[0], 180)
                except Exception:
                    pass  # fail-open: keep the uncapped why rather than drop the row
        if not why:
            import re as _re
            # Non-string description (malformed parser output) renders nothing
            # rather than raising and taking the whole row's affordances down.
            _desc_raw = item.get('description')
            desc = _re.sub(r'\s+', ' ', _strip_cal(_unescape_entities(
                (_desc_raw if isinstance(_desc_raw, str) else '').strip())))
            title_norm = _re.sub(r'[^a-z0-9 ]', '', (item.get('title') or item.get('task') or '').lower()).strip()
            if desc and _re.sub(r'[^a-z0-9 ]', '', desc.lower()).strip() != title_norm:
                # Lead with the ACTIONABLE sentence — a $ amount, a deadline, an
                # RSVP/register link, or "bring ..." — when the email has one.
                # That's the detail a parent would otherwise open Gmail to find
                # ("See email" is the #1 click). Still pulled verbatim from the
                # email's own description, so it asserts nothing new and can't
                # hallucinate. Falls back to the first sentence when no actionable
                # marker exists, so non-actionable items render exactly as before.
                _sents = [s.strip() for s in _re.split(r'(?<=[.!?])\s+', desc) if len(s.strip()) >= 25]
                _act = _re.compile(
                    r'\$\s?\d|\bdue\b|\bdeadline\b|\brsvp\b|\bregister\b|\bsign[\s-]?up\b'
                    r'|\bbring\b|\bpermission slip\b|\bdeposit\b|\bpay(?:ment)?\b'
                    r'|\bby (?:mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d)'
                    r'|https?://', _re.I)
                _lead = next((s for s in _sents if _act.search(s)), None)
                # Word-boundary cut + ellipsis — the flat [:180] slice shipped
                # dangling fragments like "...the arts and re" (2026-06-10 QA).
                _lead_text = (_lead or (_sents[0] if _sents else desc)).strip()
                # FIX 3 (default OFF): on the actionable-lead path, keep the
                # deadline/amount the sentence was selected FOR instead of
                # amputating it at 180 chars. Fail-open to the plain cut.
                if _lead and _fact_preserving_truncation_enabled():
                    try:
                        why = truncate_preserving_fact(_lead_text, 180)
                    except Exception:
                        why = truncate_at_word(_lead_text, 180)
                else:
                    why = truncate_at_word(_lead_text, 180)
        # Veto a foreign-party subtitle: if the text leads with "<Name>'s party"
        # and that name isn't in this row's title, it was cross-wired from a
        # different event's email (AI batch contamination). Drop it — render
        # title-only — rather than show a confidently-wrong description. Applies
        # to both the synthesized _why and the parser description paths.
        _row_title = item.get('title') or item.get('task') or ''
        if why and (_subtitle_is_foreign_party(why, _row_title)
                    or _subtitle_honoree_mismatch(why, _row_title)):
            why = ''
        # No em-dashes in customer-visible text — the why/description is
        # verbatim extracted email copy and must pass the same dash rule
        # as titles (2026-06-10).
        why = _soften_dashes(why)
        # FIX 4 (2026-07-08 spot check, PURE-ADDITIVE): collapse an EXACT
        # repeated sentence within one description to a single occurrence (the
        # audiology "Bring necessary documents..." shipped twice). Can only
        # remove an exact normalized repeat, so it runs fleet-wide with no flag.
        # Fail-open inside the helper.
        if why:
            try:
                from description_hygiene import dedup_repeated_sentences
                why = dedup_repeated_sentences(why)
            except Exception:
                pass
        # STALE_DATE_TEXT_STRIP (default OFF, read at call time, fail-open). A
        # future event's description can reference a deadline that already
        # passed ("RSVP by June 28" on a July 26 event) — the parent reads a
        # dead deadline as if actionable. Drop ONLY the stale deadline-flavored
        # sentence; the full text stays via "See email" (recoverable). Non-
        # deadline past dates ("sent June 28") are untouched. If the strip
        # empties the description, the row renders title-only. Flag OFF ->
        # byte-identical.
        if why and send_date_str:
            try:
                from stale_date_strip import (
                    stale_date_strip_enabled as _sds_on,
                    strip_stale_deadline_sentences as _sds_strip)
                if _sds_on():
                    why = _sds_strip(why, send_date_str)
            except Exception:
                pass
        # Defect 6 (b): when this row's SUB-LINES already carry this text
        # (near-identical), render it once — the sub-line wins, it has its
        # own signed affordances. The founder screenshot showed the RSVP
        # nag as a description line AND a sub-line on one row.
        if why and suppress_texts:
            if any(_near_identical_text(why, t) for t in suppress_texts):
                why = ''
        if why:
            # Camp first-day rows fold many distinct logistics sentences into
            # one body; CAMP_LOGISTICS_BULLETS (default OFF) renders that body
            # as a scannable bullet list. Off / non-camp / single-line =
            # byte-identical paragraph. Fail-open inside the helper.
            out += _v2_why_body_html(why, item)
        # Fallback: ANY standalone action with no why/description shows WHERE
        # it's from (e.g. "Packer Summer Camp") — a bring materials list, an
        # orphan RSVP, a form/payment/sign-up — so a context-poor row isn't
        # left unanchored. Only fires when there's no richer context above AND
        # a clean, non-generic source org (generic senders already filtered out
        # by _v2_extract_org_name).
        elif source_org:
            out += (
                f'<div style="font-family:Nunito,-apple-system,sans-serif;'
                f'font-size:13px;line-height:1.45;color:#6b6b73;'
                f'margin:5px 0 0 0;">{_esc(source_org)}</div>'
            )
        return out

    def _v2_fold_kid_union(self, rows) -> str:
        """The kid pill for a merged/folded card = the UNION of every member
        row's kids, in roster order, never a Family fallback unless ALL members
        are generic.

        Reads BOTH `child` AND `child_name` on each member (store/DB-loaded rows
        carry the kid in `child_name` and only some paths copy it to `child`, so
        a member can arrive `child='Family'` + `child_name='Jack,Lucie'`). Splits
        comma lists, drops generics ({Family, Both, Unknown, '', None}) whenever
        ANY specific kid is present, de-dupes in roster (else first-seen) order,
        joins with commas so the pill renderer fans them into side-by-side pills.

        Replaces the old per-fold "one specific kid, else Family" rule that
        collapsed a two-kid card to Family (alixgrosbard 2026-07-09 'Favorite
        Team Day': member A child=Jack,Lucie ∪ member B child=Lucie rendered a
        FAMILY pill because len(distinct)>1 fell to Family instead of unioning).
        Returns the joined union string, or '' when every member is generic (the
        caller then leaves the existing attribution untouched)."""
        _generic = ('family', 'unknown', 'both', '')
        ordered: list = []
        for x in (rows or []):
            for _fld in (x.get('child'), x.get('child_name')):
                for part in str(_fld or '').split(','):
                    name = part.strip()
                    if (name and name.lower() not in _generic
                            and name not in ordered):
                        ordered.append(name)
        if not ordered:
            return ''
        try:
            _roster = [r.lower() for r in self._roster_prefix_cache()]
            ordered.sort(
                key=lambda n: _roster.index(n.lower())
                if n.lower() in _roster
                else len(_roster) + ordered.index(n))
        except Exception:
            pass
        return ','.join(ordered)

    def _v2_fold_logistics(self, actions):
        """Fold same-email/same-party logistics to-dos into ONE row + sub-lines.
        Targets the "Benny's birthday party split into 4 rows" duplication. SAFE:
        display grouping only — never drops an item (the headline row carries every
        logistics line as a sub-bullet). Strict trigger (logistics_grouping: shared
        source email AND same honoree) so it can't over-merge distinct events.
        Env kill switch LOGISTICS_FOLD_DISABLED (read at call time)."""
        import os as _os
        if (_os.environ.get('LOGISTICS_FOLD_DISABLED') or '').strip().lower() in ('1', 'true', 'yes', 'on'):
            return actions
        try:
            import logistics_grouping as _lg
            shaped = [{'_a': a, 'title': a.get('task') or '',
                       'date': a.get('deadline') or '',
                       'source_email_id': a.get('gmail_id') or a.get('source_email_id')}
                      for a in (actions or [])]
            out = []
            for g in _lg.group_logistics(shaped):
                if len(g) <= 1:
                    out.append(g[0]['_a'])
                    continue
                members = [s['_a'] for s in g]
                # Headline from an honoree-NAMED member — a keyless member
                # ("Note: siblings cannot be accommodated at the party...")
                # may sit first after the same-email absorption pass, and its
                # full text must not become the fold's title.
                head_member = next(
                    (m for m in members if _lg.event_headline(m.get('task') or '')),
                    members[0])
                headline = (_lg.event_headline(head_member.get('task') or '')
                            or (head_member.get('task') or ''))
                deadlines = sorted(d for d in (m.get('deadline') for m in members) if d)
                rep = dict(head_member)
                rep['task'] = headline
                if deadlines:
                    rep['deadline'] = deadlines[0]
                # Kid pill = the UNION of every member's kids (roster order),
                # never a Family fallback while any specific kid is present.
                # Two different specific kids used to collapse to Family, hiding
                # a real co-attendee; the union keeps both pills.
                _u = self._v2_fold_kid_union(members)
                if _u:
                    rep['child'] = _u
                    rep['child_name'] = _u
                rep['_sublines'] = [
                    {'text': _lg.clean_subline(m.get('task') or '', headline),
                     'action': m}
                    for m in members]
                out.append(rep)
            return out
        except Exception as _fe:
            print(f"[Digest] logistics-fold skipped (non-fatal): {_fe}")
            return actions

    def _v2_fold_camp_prep(self, actions):
        """Fold a camp first-day packing list (>=3 same-day, same-kid,
        same-source task-shaped prep rows) into ONE display row + full-text
        sub-lines, each keeping its own Edit/Dismiss links. Tonight's
        (2026-06-10) Ramapo packing email rendered as 6+ near-identical
        MON JUN 29 [Lucie] rows. Display grouping only — never drops a task.
        Shares the LOGISTICS_FOLD_DISABLED kill switch with the party fold so
        one env flip rolls back all display folding."""
        import os as _os
        if (_os.environ.get('LOGISTICS_FOLD_DISABLED') or '').strip().lower() in ('1', 'true', 'yes', 'on'):
            return actions
        try:
            import logistics_grouping as _lg
            shaped = [{'_a': a,
                       'title': a.get('task') or '',
                       'date': a.get('deadline') or '',
                       'kid': a.get('child') or '',
                       'source': (a.get('gmail_id') or a.get('source_email_id')
                                  or (a.get('source_sender') or '').strip().lower())}
                      for a in (actions or [])]
            out = []
            for g in _lg.group_camp_prep(shaped):
                if len(g) <= 1:
                    out.append(g[0]['_a'])
                    continue
                members = [s['_a'] for s in g]
                rep = dict(members[0])
                base = ('First day of camp prep list'
                        if any('first day' in (m.get('task') or '').lower()
                               for m in members)
                        else 'Camp prep list')
                sender = next((m.get('source_sender') for m in members
                               if m.get('source_sender')), '') or ''
                org = self._v2_extract_org_name(sender)
                # Defect 4 (2026-06-12 spot-check, karina.rousou): the
                # sender's display name can be a PERSON ("Carolyn Capizzi
                # <cc@school.org>") — a staff member, never the camp. The
                # parenthetical must be an org/camp name: refuse a bare
                # person-name shape and fall back to a proper camp name
                # found in the member texts, else the plain headline.
                try:
                    from title_utils import is_person_name_only
                    if org and is_person_name_only(org):
                        print(f"[camp-prep-fold] refused person-name org "
                              f"label {org!r} from sender {sender!r}")
                        org = ''
                except Exception:
                    pass
                if not org:
                    org = _lg.camp_display_name(
                        *[m.get('task') or '' for m in members]) or ''
                rep['task'] = f'{base} ({org})' if org else base
                # Sub-lines keep the FULL task text (they're short) — the
                # headline is synthetic, so nothing may be paraphrased away.
                rep['_sublines'] = [{'text': (m.get('task') or '').strip(),
                                     'action': m} for m in members]
                out.append(rep)
            return out
        except Exception as _fe:
            print(f"[Digest] camp-prep-fold skipped (non-fatal): {_fe}")
            return actions

    def _v2_fold_honoree_cross_bin(self, actions: list, events: list) -> tuple:
        """CROSS-BIN HONOREE FOLD (2026-06-11). The founder's morning digest
        showed Benny's party as FIVE Today rows despite the action-side fold:

          * `_v2_fold_logistics` only consumes the ACTIONS bin, and it runs in
            `_v2_bucket_items` BEFORE the today-safety re-injection — so
            logistics-shaped EVENT rows (party synthesis 48bed2d, stored
            pending_events) and store-re-injected actions both bypassed it.
          * The real party event carried the generic "Event at <location>"
            title; the honoree only appears in its DESCRIPTION.

        This pass runs at SECTION RENDER time (so it sees the final contents
        of both bins) and folds same-day, same-honoree rows from BOTH bins
        under the one TRUE party event (party phrase + time/duration). Members
        nest as full-text `_sublines` with their own signed Edit/Dismiss
        (+ Calendar for event members) — display-only and recoverable, the
        same safety class as logistics_grouping. Guards (the Gabe/Celina
        lesson): strict same honoree key + same date; reconcile_guard's
        distinctive_conflict (clock-times stripped) must be False between the
        parent and every keyed member; keyless rows absorb only per the
        477ad57 same-source-email rule; two different honorees can never share
        a bucket by construction; no text is ever dropped or capped.

        Shares the LOGISTICS_FOLD_DISABLED kill switch. Fail-open with a
        greppable [v2 honoree-fold] log."""
        import os as _os
        if (_os.environ.get('LOGISTICS_FOLD_DISABLED') or '').strip().lower() in (
                '1', 'true', 'yes', 'on'):
            return actions, events
        try:
            import logistics_grouping as _lg
            from reconcile_guard import distinctive_conflict as _dconf

            actions = list(actions or [])
            events = list(events or [])
            if not events:
                return actions, events

            # Shape every row from both bins.
            recs = []
            for i, e in enumerate(events):
                title = e.get('title') or ''
                desc = e.get('description') if isinstance(e.get('description'), str) else ''
                recs.append({
                    'kind': 'event', 'idx': i, 'row': e, 'text': title,
                    'desc': desc,
                    'key': _lg.cross_bin_event_key(title, desc),
                    'date': (e.get('date') or '')[:10],
                    'src': e.get('gmail_id') or e.get('source_email_id') or '',
                    'is_parent': _lg.is_party_parent(title, desc, e.get('date') or ''),
                })
            for i, a in enumerate(actions):
                task = a.get('task') or ''
                recs.append({
                    'kind': 'action', 'idx': i, 'row': a, 'text': task,
                    'desc': '',
                    'key': _lg.event_key(task),
                    'date': (a.get('deadline') or '')[:10],
                    'src': a.get('gmail_id') or a.get('source_email_id') or '',
                    'is_parent': False,
                })

            # Which honoree buckets exist per source email (477ad57 absorption
            # rule needs "exactly ONE honoree key seen in that email").
            src_to_keys: dict = {}
            for r in recs:
                if r['key'] and r['src']:
                    src_to_keys.setdefault(r['src'], set()).add(r['key'])

            # Parents: true party EVENTS, bucketed by (honoree, date). Both
            # are required — same-day-only fold, and different honorees can
            # never land in one bucket.
            parents: dict = {}
            for r in recs:
                if r['kind'] == 'event' and r['is_parent'] and r['key'] and r['date']:
                    parents.setdefault((r['key'], r['date']), r)
            if not parents:
                return actions, events

            drop_event_idx: set = set()
            drop_action_idx: set = set()

            for (h_key, h_date), parent in parents.items():
                p_row = parent['row']
                p_title = p_row.get('title') or ''
                p_desc = parent['desc']
                # The parent's honoree-bearing identity for the conflict
                # guard: the title itself when it names the honoree,
                # otherwise the party phrase from the description.
                p_identity = (p_title if _lg.event_key(p_title)
                              else (_lg.promoted_party_title(p_desc) or p_title))

                members = []
                for r in recs:
                    if r is parent:
                        continue
                    if r['kind'] == 'event' and (r['idx'] in drop_event_idx
                                                 or r['is_parent']):
                        continue
                    if r['kind'] == 'action' and r['idx'] in drop_action_idx:
                        continue
                    if r['key']:
                        # Keyed member: strict same honoree + same date, and
                        # the reconcile guard must clear it (clock-times
                        # stripped so '10:30am' can't read as a session
                        # number vs the party's '7th').
                        if r['key'] != h_key:
                            continue
                        if r['date'] != h_date:
                            # Defect 4 (2026-06-11 pm): an UNDATED to-do
                            # naming the same honoree from the SAME email
                            # (the Benny RSVP / Knicks-gear rows carried no
                            # deadline) is the same party — absorb it. A
                            # dated MISMATCH still never folds.
                            if r['date'] or not r['src'] \
                                    or r['src'] != parent['src']:
                                continue
                        if _dconf(_lg.strip_clock_times(p_identity),
                                  _lg.strip_clock_times(r['text'])):
                            print(f"[v2 honoree-fold] guard blocked member "
                                  f"{r['text'][:60]!r} vs {p_identity!r}")
                            continue
                    else:
                        # Keyless member: 477ad57 absorption rule — same
                        # source email as exactly ONE honoree bucket, a
                        # generic event reference in the text, and (here)
                        # the same day as the party. The "Event at
                        # <location>" venue placeholder (defect 4: the
                        # Dalton row carried no honoree anywhere) counts
                        # as a generic event reference too.
                        if not r['src'] or src_to_keys.get(r['src']) != {h_key}:
                            continue
                        if r['date'] and r['date'] != h_date:
                            continue
                        _r_norm = _lg._normalize_quotes(r['text'])
                        if not (_lg._GENERIC_EVENT_REF.search(_r_norm)
                                or _lg._GENERIC_EVENT_AT.match(_r_norm)):
                            continue
                    members.append(r)

                if not members:
                    continue

                # ---- Build the parent display row ----
                new_parent = dict(p_row)

                # TITLE PROMOTION: generic title + a named party phrase in the
                # description -> the phrase becomes the title and the location
                # (+ literal time range) becomes the subtitle.
                promoted = None
                if _lg.is_generic_event_title(p_title):
                    promoted = _lg.promoted_party_title(p_desc)
                if promoted:
                    new_parent['title'] = promoted
                    sub_bits = [_lg.generic_title_location(p_title)]
                    t_range = _lg.party_time_range(p_desc)
                    if t_range:
                        sub_bits.append(t_range)
                    new_parent['_honoree_subtitle'] = ' · '.join(
                        b for b in sub_bits if b)
                    new_parent['_honoree_promoted'] = True

                # Sub-lines: FULL original text per member, each carrying the
                # member row + kind so the renderer emits its own signed
                # links. A bucket-time action-fold rep expands member-by-
                # member (its headline is synthetic; the members hold the
                # real text).
                sublines = list(new_parent.get('_sublines') or [])
                for m in members:
                    if m['kind'] == 'action' and m['row'].get('_sublines'):
                        for s in m['row']['_sublines']:
                            inner = s.get('action') if isinstance(s, dict) else None
                            if inner is not None:
                                sublines.append({
                                    'text': (inner.get('task') or '').strip(),
                                    'action': inner, 'kind': 'action'})
                            elif isinstance(s, dict) and (s.get('text') or '').strip():
                                sublines.append({'text': s['text'].strip(),
                                                 'action': None,
                                                 'kind': 'action'})
                    else:
                        sublines.append({
                            'text': (m['text'] or '').strip(),
                            'action': m['row'], 'kind': m['kind']})
                new_parent['_sublines'] = sublines

                # Kid pill = the UNION of every member's kids (roster order),
                # never a Family fallback while any specific kid is present. Two
                # distinct kids on the folded rows used to collapse to Family and
                # drop a real co-attendee's pill.
                _u = self._v2_fold_kid_union([p_row] + [m['row'] for m in members])
                if _u:
                    new_parent['child'] = _u
                    new_parent['child_name'] = _u

                # Fold markers for the gate's unfolded_source check: every
                # (member source email, day) this parent absorbed.
                _mk = {fold_source_marker(r['src'], r['date'])
                       for r in ([parent] + members)
                       if r.get('src') and r.get('date')}
                if _mk:
                    new_parent['_fold_markers'] = sorted(
                        set(new_parent.get('_fold_markers') or []) | _mk)

                events[parent['idx']] = new_parent
                for m in members:
                    (drop_event_idx if m['kind'] == 'event'
                     else drop_action_idx).add(m['idx'])
                print(f"[v2 honoree-fold] folded {len(members)} row(s) under "
                      f"{new_parent.get('title', '')[:60]!r} "
                      f"(honoree={h_key} date={h_date})")

            if drop_event_idx or drop_action_idx:
                events = [e for i, e in enumerate(events)
                          if i not in drop_event_idx]
                actions = [a for i, a in enumerate(actions)
                           if i not in drop_action_idx]
            return actions, events
        except Exception as _fe:
            print(f"[v2 honoree-fold] skipped (non-fatal): {_fe}")
            return actions, events

    def _v2_camp_cluster_display_name(self, cluster):
        """CHANGE 4 (2026-06-29): camp-name precedence for the structural camp
        fold (gate-ON only). Returns a clean camp name, or None — NEVER an
        invented name. Fail-open to None so the title falls back to the
        nameless "camp prep". Precedence:

          1. Registered children.camp for the cluster's kid (clean), when a
             single unambiguous registered camp resolves.
          2. The dominant camp-sender DISPLAY name (the part before '<' of the
             cluster's most common camp_sender_key), validated to carry a camp
             token via link_fetcher._SENDER_DISPLAY_CAMP_RE, then cleaned
             (drop a leading instruction verb + a trailing "office"). Skips
             person-named senders (no camp token -> fall through).
          3. Hardened logistics_grouping.camp_display_name over the titles
             (verb-led candidates stripped; on tie prefer a sender-domain
             subset, not the longest).
          4. None.
        """
        import logistics_grouping as _lg
        rows = [r['row'] for r in cluster]
        # ---- 1) registered children.camp for the cluster's kid ----
        try:
            db = getattr(self, 'db', None)
            uid = getattr(self, 'user_id', None)
            if db and uid:
                _generic = ('family', 'unknown', 'both', '')
                kids = set()
                for x in rows:
                    for fld in (x.get('child'), x.get('child_name')):
                        for part in str(fld or '').split(','):
                            nm = part.strip().lower()
                            if nm and nm not in _generic:
                                kids.add(nm)
                if kids:
                    camps = set()
                    for c in (db.get_user_children(uid) or []):
                        cn = (c.get('name') or '').strip().lower()
                        first = cn.split()[0] if cn else ''
                        if cn and (cn in kids or first in kids):
                            cv = (c.get('camp') or '').split(',')[0].strip()
                            if cv:
                                camps.add(cv)
                    if len(camps) == 1:
                        return next(iter(camps))
        except Exception:
            pass
        # ---- 2) dominant camp-sender display name ----
        try:
            from collections import Counter as _C
            from link_fetcher import _SENDER_DISPLAY_CAMP_RE
            key_counts = _C()
            senders_by_key: dict = {}
            for r in cluster:
                ck = r.get('domain')
                sender = (r['row'].get('source_sender') or '').strip()
                if ck and sender:
                    key_counts[ck] += 1
                    senders_by_key.setdefault(ck, _C())[sender] += 1
            if key_counts:
                dom_key = key_counts.most_common(1)[0][0]
                sender = senders_by_key[dom_key].most_common(1)[0][0]
                display = sender.split('<', 1)[0].strip().strip('"').strip()
                if display and _SENDER_DISPLAY_CAMP_RE.search(display):
                    cleaned = _lg.clean_camp_display_name(display)
                    if cleaned:
                        return cleaned
        except Exception:
            pass
        # ---- 3) hardened camp_display_name over titles ----
        try:
            dom = next((r['domain'] for r in cluster if r.get('domain')), None)
            name = _lg.camp_display_name(
                *([r['text'] for r in cluster]
                  + [r['desc'] for r in cluster if r['desc']]),
                domain=dom)
            if name:
                return name
        except Exception:
            pass
        # ---- 4) none -> nameless "camp prep" ----
        return None

    def _v2_fold_camp_firstday_cross_bin(self, actions: list, events: list,
                                         user_email: str = None) -> tuple:
        """CAMP FIRST-DAY CROSS-BIN FOLD (2026-06-11 pm). The founder's
        morning digest showed the SAME Ramapo first-day-of-camp content THREE
        times for Mon Jun 29: the action-bin camp-prep fold row ("First day of
        camp prep list (...)", 6 sub-lines) plus TWO event-bin umbrella rows
        ("...label belongings before first day", "Prepare first-day camp
        packing: 2 towels, ...") that no action-side fold could ever see —
        with the bathing-suit instruction rendered verbatim in two of them.

        Sibling of `_v2_fold_honoree_cross_bin`, runs immediately AFTER it so
        the party fold takes precedence: honoree-keyed rows are additionally
        skipped here by construction and can never be eaten by a camp bucket.

        Bucket: same DATE + same camp (token-matched proper camp names from
        title/desc/sender display name, OR the `_camp_sender_key` sender
        domain — the word-order-proof reuse of the camp-prep fold's source
        logic) + first-day-prep shape (`logistics_grouping.is_camp_firstday_prep`).
        Parent: the RICHEST first-day EVENT-bin row (longest combined
        title/description/folded-lines/attached-to-dos); its title promotes to
        "First day of camp – {Camp Name}" and its original umbrella text
        survives as the first sub-line. Everything else nests as full-text
        sub-lines with their own signed links; a bucket-time fold rep (camp
        prep / logistics) expands member-by-member.

        SUB-LINE DEDUPE: near-identical restatements (normalized >=0.85 token
        overlap or containment — `instructions_near_identical`) render ONCE,
        keeping the longer text and TRANSFERRING the linked member's signed
        Edit/Dismiss onto the kept line. Two linked members never dedupe each
        other (a Dismiss must never silently vanish); distinct items (Bus 13,
        sunscreen, Ziploc) all render.

        Guards (the Gabe/Celina lesson): strict same date; same camp by
        token/domain; `reconcile_guard.distinctive_conflict` with clock-times
        stripped (so "8:00 AM" can't read as a session number) must clear
        every member vs the parent; keyless rows absorb only when their source
        email/sender belongs to exactly ONE bucket. Display-only and
        recoverable, shares the LOGISTICS_FOLD_DISABLED kill switch, fail-open
        with a greppable [v2 camp-fold] log."""
        import os as _os
        if (_os.environ.get('LOGISTICS_FOLD_DISABLED') or '').strip().lower() in (
                '1', 'true', 'yes', 'on'):
            return actions, events
        try:
            import logistics_grouping as _lg
            from reconcile_guard import distinctive_conflict as _dconf
            from collections import defaultdict as _dd

            actions = list(actions or [])
            events = list(events or [])

            # Sender-bucket gate. When False, every gate_on branch below is
            # skipped and the fold is byte-identical to the historical lexical
            # path (prep-shape entry only). Founder is active on deploy; the env
            # var is the fleet-ramp lever. Fail-open to False.
            _email = (user_email if user_email is not None
                      else getattr(self, '_cached_user_email', '') or '')
            gate_on = _camp_firstday_sender_bucket_enabled(_email)

            # Short-circuit when there is no EVENT row to anchor a fold — UNLESS
            # JOB 1 (2026-06-29 pm) applies: a TO-DO-heavy camp wall (grace/josh)
            # forms a cluster with NO event rows. We only widen past the historic
            # event-required guard for an action that NAMES a camp (camp_name_
            # tokens) and is NOT already prep-shaped. PREP-shaped action piles
            # stay the bucket-time camp-prep fold's domain (it runs first and
            # collapses them), so the cross-bin pass keeps leaving those alone --
            # preserving test_no_event_bin_umbrella_means_no_fold. Gate-OFF never
            # widens, so it stays byte-identical.
            if not events:
                _job1_actions_only = bool(gate_on and any(
                    _lg.camp_name_tokens(_a.get('task') or '')
                    and not _lg.is_camp_firstday_prep(_a.get('task') or '')
                    for _a in actions))
                if not _job1_actions_only:
                    return actions, events

            def _shape(kind, idx, row, text, desc):
                sender = (row.get('source_sender') or '').strip()
                return {
                    'kind': kind, 'idx': idx, 'row': row,
                    'text': text, 'desc': desc,
                    'date': ((row.get('date') if kind == 'event'
                              else row.get('deadline')) or '')[:10],
                    'src': row.get('gmail_id') or row.get('source_email_id') or '',
                    'sender': sender.lower(),
                    'tokens': _lg.camp_name_tokens(text, desc, sender),
                    'domain': _camp_sender_key(row),
                    'first_day': _lg.is_first_day_text(text, desc),
                }

            # ENTRY WIDENING (gate_on): the lexical prep-shape gate
            # (is_camp_firstday_prep) misses most of the founder's first-day
            # Ramapo rows. When the gate is ON we ALSO admit camp-IDENTITY rows
            # — any row whose _camp_sender_key resolves a camp domain — but ONLY
            # on dates that carry a first-day anchor (some row that day passes
            # is_first_day_text), so random mid-summer camp items never fold.
            # A keyless camp row (NULL sender) that came from the SAME source
            # email as an admitted camp-sender row on a first-day date is also
            # admitted, so the source_sender-less "Belongings in a disposable
            # bag" ACTION (same Ramapo email as the office-number/portal rows)
            # can reach the keyless rescue below. Honoree precedence is
            # untouched: cross_bin_event_key rows are still skipped at entry.
            firstday_dates: set = set()
            camp_email_srcs: set = set()
            # CHANGE A (2026-06-29): structural same-camp same-date cluster
            # entry anchor. {(camp_key, date)} -> dates admitted purely on a
            # >= 3-row same-camp cluster (no literal "first day" required). Only
            # the EARLIEST qualifying cluster per camp_key folds, so mid-season
            # daily-update noise (1-2 rows/day, below N) is excluded.
            camp_cluster_admit: set = set()
            if gate_on:
                for _e in events:
                    _t = _e.get('title') or ''
                    _d = (_e.get('description')
                          if isinstance(_e.get('description'), str) else '')
                    if _lg.is_first_day_text(_t, _d):
                        firstday_dates.add((_e.get('date') or '')[:10])
                for _a in actions:
                    if _lg.is_first_day_text(_a.get('task') or ''):
                        firstday_dates.add((_a.get('deadline') or '')[:10])
                firstday_dates.discard('')

                # CHANGE A: count same-camp rows per date; >= 3 (the
                # group_camp_prep N>=3 threshold, logistics_grouping.py:~139,
                # not a new constant) marks a cluster date; admit only the
                # earliest cluster date per camp key.
                #
                # JOB 1 (2026-06-29 pm): the original CHANGE A counted ONLY rows
                # with a camp SENDER (_camp_sender_key). grace's & josh's Camp
                # Ramaquois logistics arrive as ACTIONS with no source_sender, so
                # they never counted, the cluster never reached >= 3, and the
                # wall persisted row-per-item. We now ALSO count a keyless action
                # toward a SPECIFIC camp's same-date cluster when it DEMONSTRABLY
                # belongs to that camp, by EITHER
                #   (a) its source email is one a camp-SENDER row came from
                #       (same camp email), OR
                #   (b) its text carries that camp's DISTINCTIVE token (the
                #       camp-name token, e.g. campramaquois.com / "Camp Ramaquois"
                #       -> 'ramaquois').
                # An action that matches NO camp, or AMBIGUOUSLY matches >1, is
                # NEVER counted (the carraway over-fold guard: school worksheet,
                # retail coupon, tennis stay separate top-level rows).
                from collections import defaultdict as _dd2

                def _domain_tokens(_dom):
                    # campramaquois.com -> {'ramaquois'}; ramapocamp.com ->
                    # {'ramapo'}. Strip a leading/trailing 'camp' from each
                    # non-TLD label, drop short (< 4) tokens.
                    _out = set()
                    for _lab in (_dom or '').split('.')[:-1]:
                        _w = _lab
                        if _w.startswith('camp') and len(_w) > 4:
                            _w = _w[4:]
                        if _w.endswith('camp') and len(_w) > 4:
                            _w = _w[:-4]
                        if len(_w) >= 4 and _w not in ('camp', 'camps', 'club'):
                            _out.add(_w)
                    return _out

                # Identity built from EVERY camp-IDENTITY row. A token resolves
                # to a real sender domain when a camp-sender row established one
                # for it (so "Camp Ramaquois" to-dos and office@campramaquois.com
                # events count toward ONE camp); otherwise the token itself is
                # the canonical key, so a pure to-do wall with no camp-sender
                # event still clusters.
                _camp_srcs_by_key = _dd2(set)   # canonical key -> camp src ids
                _token_to_key: dict = {}        # distinctive token -> camp key
                # Pass 1: camp-SENDER rows establish domain keys + tokens + srcs.
                for _row in list(events) + list(actions):
                    _ck = _camp_sender_key(_row)
                    if _ck is None:
                        continue
                    _src0 = _row.get('gmail_id') or _row.get('source_email_id') or ''
                    if _src0:
                        _camp_srcs_by_key[_ck].add(_src0)
                    _txt0 = _row.get('title') or _row.get('task') or ''
                    _dsc0 = (_row.get('description')
                             if isinstance(_row.get('description'), str) else '')
                    for _t in (_lg.camp_name_tokens(
                            _txt0, _dsc0, _row.get('source_sender') or '')
                            | _domain_tokens(_ck)):
                        _token_to_key.setdefault(_t, _ck)
                # Pass 2: proper camp NAMES in keyless rows register token-keyed
                # identity (covers a to-do-only camp wall with no camp-sender
                # event); a domain key registered in Pass 1 always wins.
                for _row in list(events) + list(actions):
                    if _camp_sender_key(_row) is not None:
                        continue
                    for _t in _lg.camp_name_tokens(
                            _row.get('title') or _row.get('task') or ''):
                        _token_to_key.setdefault(_t, _t)

                def _row_camp_key(_row, _is_action):
                    """Canonical camp key a row demonstrably belongs to, or None
                    (None when it matches no camp, or AMBIGUOUSLY matches >1 --
                    the over-fold guard). A camp-sender row keys by its domain. A
                    keyless ACTION matches via (a) a camp source email it shares
                    or (b) a distinctive camp token in its text."""
                    _ck = _camp_sender_key(_row)
                    if _ck is not None:
                        return _ck
                    _matched = set()
                    _src1 = _row.get('gmail_id') or _row.get('source_email_id') or ''
                    if _src1:
                        for _k, _ss in _camp_srcs_by_key.items():   # (a)
                            if _src1 in _ss:
                                _matched.add(_k)
                    _txt1 = (_row.get('task') if _is_action
                             else _row.get('title')) or ''
                    for _t in _lg.camp_name_tokens(                 # (b)
                            _txt1, _row.get('source_subject') or ''):
                        if _t in _token_to_key:
                            _matched.add(_token_to_key[_t])
                    return next(iter(_matched)) if len(_matched) == 1 else None

                _camp_date_counts = _dd2(lambda: _dd2(int))
                _matched_action_src_dates: list = []   # (src, date) to seed below
                for _e in events:
                    _k = _row_camp_key(_e, False)
                    if _k is None:
                        continue
                    _rd = (_e.get('date') or '')[:10]
                    if _rd:
                        _camp_date_counts[_k][_rd] += 1
                for _a in actions:
                    _k = _row_camp_key(_a, True)
                    if _k is None:
                        continue
                    _rd = (_a.get('deadline') or _a.get('date') or '')[:10]
                    if not _rd:
                        continue
                    _camp_date_counts[_k][_rd] += 1
                    if _camp_sender_key(_a) is None:
                        _asrc0 = (_a.get('gmail_id')
                                  or _a.get('source_email_id') or '')
                        if _asrc0:
                            _matched_action_src_dates.append((_asrc0, _rd))
                for _ck, _dc in _camp_date_counts.items():
                    _cluster_ds = sorted(d for d, n in _dc.items() if n >= 3)
                    if _cluster_ds:
                        camp_cluster_admit.add((_ck, _cluster_ds[0]))

                # Seed camp_email_srcs for keyless absorption. ADMIT dates =
                # first-day dates UNION structural cluster dates. Seed from
                # camp-SENDER rows (events) AND lexically-admitted camp-prep
                # rows (events + actions) on those dates.
                # FIX B (2026-06-13): a keyless logistics line that fails
                # is_camp_firstday_prep ("Belongings in a disposable bag (backpack
                # will be provided at camp)" lacks a pack/label/send/wear verb)
                # can only reach the cluster through _gate_admit's src match; when
                # a Ramapo email's first-day rows are ACTIONS (no sender), seeding
                # from camp-prep ACTIONS keeps the sibling 'bring' line from
                # leaking standalone. Seeding camp-prep EVENTS (added 2026-06-29)
                # keeps the founder's NULL-sender "Prepare first-day camp packing"
                # event's src in the set, so the tightened keyless-rescue (guard
                # below) still admits it.
                _admit_dates = firstday_dates | {d for (_k, d) in camp_cluster_admit}
                for _e in events:
                    _ed = (_e.get('date') or '')[:10]
                    if not (_ed and _ed in _admit_dates):
                        continue
                    _edesc = (_e.get('description')
                              if isinstance(_e.get('description'), str) else '')
                    if (_camp_sender_key(_e) is not None
                            or _lg.is_camp_firstday_prep(_e.get('title') or '', _edesc)):
                        _esrc = (_e.get('gmail_id')
                                 or _e.get('source_email_id') or '')
                        if _esrc:
                            camp_email_srcs.add(_esrc)
                for _a in actions:
                    _ad = (_a.get('deadline') or '')[:10]
                    if (_ad and _ad in _admit_dates
                            and (_camp_sender_key(_a) is not None
                                 or _lg.is_camp_firstday_prep(_a.get('task') or ''))):
                        _asrc = (_a.get('gmail_id')
                                 or _a.get('source_email_id') or '')
                        if _asrc:
                            camp_email_srcs.add(_asrc)
                # JOB 1: seed the demonstrably-camp keyless actions (matched via
                # (a) shared camp email or (b) distinctive camp token, counted
                # above) whose date is an admit date, so _gate_admit lets them in
                # via its src branch. (a)-matched srcs are already a camp email's
                # src; (b)-matched actions also carry camp-name tokens so they
                # shape as KEYED rows and cluster by token, but they still need
                # their own src admitted here.
                for _msrc, _mrd in _matched_action_src_dates:
                    if _mrd in _admit_dates:
                        camp_email_srcs.add(_msrc)

            def _gate_admit(row, date, src):
                # Camp-IDENTITY row (has a camp_sender_key) admitted on a
                # first-day date OR on its camp's earliest structural cluster
                # date; OR a keyless row from the same source email as an
                # admitted camp-sender row (camp_email_srcs).
                if not (gate_on and date):
                    return False
                _ck = _camp_sender_key(row)
                if date in firstday_dates:
                    if _ck is not None:
                        return True
                    return bool(src and src in camp_email_srcs)
                if _ck is not None and (_ck, date) in camp_cluster_admit:
                    return True
                return bool(src and src in camp_email_srcs
                            and date in {d for (_k, d) in camp_cluster_admit})

            recs = []
            for i, e in enumerate(events):
                title = e.get('title') or ''
                desc = e.get('description') if isinstance(e.get('description'), str) else ''
                # Party precedence: honoree-keyed rows belong to the honoree
                # fold (which already ran) — never to a camp bucket.
                if _lg.cross_bin_event_key(title, desc):
                    continue
                if not _lg.is_camp_firstday_prep(title, desc):
                    if not _gate_admit(
                            e, (e.get('date') or '')[:10],
                            e.get('gmail_id') or e.get('source_email_id') or ''):
                        continue
                recs.append(_shape('event', i, e, title, desc))
            for i, a in enumerate(actions):
                task = a.get('task') or ''
                if _lg.event_key(task):
                    continue
                if not _lg.is_camp_firstday_prep(task):
                    if not _gate_admit(
                            a, (a.get('deadline') or '')[:10],
                            a.get('gmail_id') or a.get('source_email_id') or ''):
                        continue
                recs.append(_shape('action', i, a, task, ''))

            dated = [r for r in recs if r['date']]
            if not dated:
                return actions, events

            def _same_camp(r1, r2):
                if r1['tokens'] & r2['tokens']:
                    return True
                if r1['domain'] and r1['domain'] == r2['domain']:
                    return True
                for toks, dom in ((r1['tokens'], r2['domain']),
                                  (r2['tokens'], r1['domain'])):
                    if dom and any(t in dom for t in toks):
                        return True
                return False

            by_date = _dd(list)
            for r in dated:
                by_date[r['date']].append(r)

            drop_event_idx: set = set()
            drop_action_idx: set = set()

            for date in sorted(by_date):
                rows = by_date[date]
                keyed = [r for r in rows if r['tokens'] or r['domain']]
                keyless = [r for r in rows if not (r['tokens'] or r['domain'])]
                clusters: list = []
                for r in keyed:
                    hits = [c for c in clusters
                            if any(_same_camp(r, m) for m in c)]
                    if hits:
                        hits[0].append(r)
                        for extra in hits[1:]:
                            hits[0].extend(extra)
                            clusters.remove(extra)
                    else:
                        clusters.append([r])
                # Keyless absorption (the 477ad57 rule's camp analogue): the
                # row's source email or sender must belong to exactly ONE
                # camp bucket on this date.
                for r in keyless:
                    owners = [c for c in clusters if
                              (r['src'] and any(m['src'] == r['src'] for m in c))
                              or (r['sender'] and any(m['sender'] == r['sender']
                                                      for m in c))]
                    if len(owners) == 1:
                        owners[0].append(r)
                    elif (gate_on and not owners and len(clusters) == 1
                          and r['src'] and r['src'] in camp_email_srcs):
                        # KEYLESS RESCUE (gate_on): when the date carries exactly
                        # ONE camp cluster, a keyless camp-first-day row whose
                        # src/sender matches no member (the NULL-sender "Prepare
                        # first-day camp packing" event; source_sender-less
                        # "Label all camp belongings" / "Belongings in a
                        # disposable bag" ACTIONs) still belongs to that lone
                        # cluster. GUARD (2026-06-29): absorb ONLY when the row's
                        # source email is a known camp email (camp_email_srcs) —
                        # never an arbitrary same-date keyless row (keeps the
                        # carraway Fulton-school/coupon/tennis rows OUT). Display-
                        # only + recoverable; the per-member distinctive_conflict
                        # guard still vets each one.
                        clusters[0].append(r)

                for cluster in clusters:
                    if len(cluster) < 2:
                        continue

                    def _richness(r):
                        row = r['row']
                        fl = row.get('_folded_lines') or []
                        aa = [x for x in (row.get('_attached_actions') or [])
                              if isinstance(x, dict)]
                        return (len(r['text']) + len(r['desc'])
                                + sum(len(x or '') for x in fl)
                                + sum(len(x.get('task') or '') for x in aa))

                    if gate_on:
                        # CHANGE B (2026-06-29): the cluster may have been
                        # admitted STRUCTURALLY (no first-day text), so do not
                        # require r['first_day']. Election order: (1) event with
                        # an explicit first-day claim; (2) event whose title is
                        # start/season-shaped (Opening Day / Season / Session
                        # Begins / Camp begins / a year); (3) richest event;
                        # (4) richest action (seat the card on something — the
                        # wall is the disease).
                        _evs = [r for r in cluster if r['kind'] == 'event']
                        _acts = [r for r in cluster if r['kind'] == 'action']
                        _fd = [r for r in _evs
                               if _lg.is_first_day_claim(r['text'], r['desc'])]
                        _season = [r for r in _evs
                                   if _CAMP_SEASON_SHAPED_RE.search(r['text'] or '')]
                        if _fd:
                            parent = max(_fd, key=_richness)
                        elif _season:
                            parent = max(_season, key=_richness)
                        elif _evs:
                            parent = max(_evs, key=_richness)
                        elif _acts:
                            parent = max(_acts, key=_richness)
                        else:
                            continue
                    else:
                        parent_cands = [r for r in cluster
                                        if r['kind'] == 'event' and r['first_day']]
                        if not parent_cands:
                            continue
                        parent = max(parent_cands, key=_richness)
                    p_row = parent['row']
                    # JOB 1: an ACTION parent (a to-do-only camp wall) carries
                    # its content in `task`, not `title`. Use it for the
                    # distinctive_conflict guard and the orig-umbrella coverage
                    # check so the parent's own to-do text is never lost when its
                    # title is promoted to "{Camp}: camp prep".
                    p_title = (p_row.get('title')
                               or (p_row.get('task') if parent['kind'] == 'action'
                                   else '') or '')

                    members = []
                    for r in cluster:
                        if r is parent:
                            continue
                        # Session/week-number + begins-vs-ends guard, clock
                        # times stripped (as the honoree fold does). When the
                        # sender-bucket gate is ON, every member in this loop is
                        # in the SAME camp cluster on the SAME date as the parent
                        # (same camp by domain/token, or a keyless camp row
                        # absorbed into the lone cluster). For those same-camp
                        # same-date pairs we ALSO strip bare digit-runs so "79th
                        # St", "8:00", "845-356-6440", "1 large bag" can't read as
                        # conflicting week/session numbers. Done LOCALLY only —
                        # never in reconcile_guard.distinctive_conflict itself
                        # (the honoree + same-source folds also call it, fleet
                        # blast radius). Only the bare-number arm is neutralized;
                        # the honoree arm and the begins/ends arm stay fully
                        # intact (a same-date birthday or a "last day" still
                        # blocks the merge).
                        _pg = _lg.strip_clock_times(p_title)
                        _mg = _lg.strip_clock_times(r['text'])
                        if gate_on:
                            _pg = _CAMP_FIRSTDAY_BARE_DIGITS_RE.sub(' ', _pg)
                            _mg = _CAMP_FIRSTDAY_BARE_DIGITS_RE.sub(' ', _mg)
                        if _dconf(_pg, _mg):
                            print(f"[v2 camp-fold] guard blocked member "
                                  f"{r['text'][:60]!r} vs {p_title!r}")
                            continue
                        members.append(r)
                    if not members:
                        continue

                    # ---- Build the parent display row ----
                    new_parent = dict(p_row)
                    if gate_on:
                        # CHANGE 4 (2026-06-29): camp-name precedence —
                        # registered children.camp > dominant camp-sender
                        # display name > hardened camp_display_name > None.
                        camp_name = self._v2_camp_cluster_display_name(cluster)
                        # CHANGE C (2026-06-29): claim "First day of camp" ONLY
                        # when the cluster carries an explicit first-day claim
                        # ("first day"/"opening day"); otherwise title it
                        # "{Camp} — camp prep" (true regardless of the real
                        # start date — never assert a date we can't know).
                        _has_fd = _lg.is_first_day_claim(
                            *([m['text'] for m in cluster]
                              + [m['desc'] for m in cluster if m['desc']]))
                        if _has_fd:
                            promoted_title = (f'First day of camp at {camp_name}'
                                              if camp_name else 'First day of camp')
                        else:
                            # Brand rule: NO em-dashes in customer copy. Use a colon.
                            promoted_title = (f'{camp_name}: camp prep'
                                              if camp_name else 'camp prep')
                    else:
                        camp_name = _lg.camp_display_name(
                            *([m['text'] for m in cluster]
                              + [m['desc'] for m in cluster if m['desc']]
                              + [p_row.get('source_sender') or '']))
                        promoted_title = (f'First day of camp at {camp_name}'
                                          if camp_name else 'First day of camp')

                    # Sub-line assembly with restatement dedupe. Anchors =
                    # text already rendered on the parent row (description
                    # subtitle + its own To-do line); a LINKLESS candidate
                    # matching an anchor is a pure restatement and is skipped,
                    # but a LINKED candidate is always kept (its Edit/Dismiss
                    # must never silently vanish).
                    anchors = [parent['desc']] if parent['desc'] else []
                    anchors += [x.get('task') or '' for x in
                                (p_row.get('_attached_actions') or [])
                                if isinstance(x, dict)]
                    sub: list = []

                    def _add(text, member=None, kind='action'):
                        text = (text or '').strip()
                        if not _lg.normalize_instruction(text):
                            return
                        if member is None and any(
                                _lg.instructions_near_identical(text, an)
                                for an in anchors):
                            return
                        for k in sub:
                            if not _lg.instructions_near_identical(text, k['text']):
                                continue
                            if member is not None and k.get('action') is not None:
                                break    # two linked members never dedupe
                            if len(text) > len(k['text']):
                                k['text'] = text
                            if k.get('action') is None and member is not None:
                                k['action'] = member
                                k['kind'] = kind
                            return
                        sub.append({'text': text, 'action': member, 'kind': kind})

                    for fl in (p_row.get('_folded_lines') or []):
                        _add(fl if isinstance(fl, str) else str(fl or ''))
                    for m in members:
                        row = m['row']
                        if m['kind'] == 'action' and row.get('_sublines'):
                            # A bucket-time fold rep (camp-prep / logistics):
                            # expand member-by-member, never its synthetic
                            # headline.
                            for s in row['_sublines']:
                                inner = s.get('action') if isinstance(s, dict) else None
                                if inner is not None:
                                    _add(inner.get('task') or '', inner, 'action')
                                elif isinstance(s, dict):
                                    _add(s.get('text') or '')
                                else:
                                    _add(s)
                        elif m['kind'] == 'action':
                            _add(m['text'], row, 'action')
                        else:
                            # CAMP FIRST-DAY GATE ONLY: a folded DISTINCT dated
                            # event sub-line (e.g. the 8:00 AM bus pickup at
                            # 79th & Columbus, Bus #13) keeps its OWN + Calendar
                            # pointing at THAT event. The parent's + Calendar
                            # adds the umbrella first-day row, not this timed
                            # pickup — the single most calendar-worthy first-day
                            # item must not lose its one-click add. The marker
                            # rides the member dict; _v2_event_subline_affordances
                            # re-checks the gate + a usable date before emitting
                            # the button. Set ONLY under gate_on AND when the row
                            # carries a real date/start_time, so an undated event
                            # sub-line never gets a button that resolves to
                            # nothing, and honoree / same-source folds (which
                            # share the affordance fn, fleet blast radius) plus
                            # any gate-off render stay byte-identical. Fail-open.
                            if gate_on and (row.get('date') or row.get('start_time')):
                                try:
                                    row['_camp_firstday_cal'] = True
                                except Exception:
                                    pass
                            _add(m['text'], row, 'event')
                            if m['desc']:
                                _add(m['desc'])
                            for fl in (row.get('_folded_lines') or []):
                                _add(fl if isinstance(fl, str) else str(fl or ''))
                            for aa in (row.get('_attached_actions') or []):
                                if isinstance(aa, dict):
                                    _add(aa.get('task') or '', aa, 'action')
                    if not sub:
                        continue

                    # The original umbrella title survives the title
                    # promotion UNLESS every distinctive token of it already
                    # renders somewhere on the folded row (promoted title +
                    # description + sub-lines). Token-coverage, not fuzzy
                    # overlap: the promoted title is BUILT from the camp-name
                    # tokens, so an overlap-vs-shorter test would always read
                    # ~1.0 and could silently drop unique instruction text.
                    covered = set(_lg.normalize_instruction(' '.join(
                        [promoted_title, parent['desc'] or '']
                        + [k['text'] for k in sub])).split())
                    orig_toks = {w for w in
                                 _lg.normalize_instruction(p_title).split()
                                 if len(w) > 2}
                    if orig_toks - covered:
                        # JOB 1: an ACTION parent's restated to-do keeps its OWN
                        # affordance (link the parent row) so a Dismiss never
                        # silently vanishes. An EVENT parent's umbrella title is
                        # already the card's own row, so it stays linkless.
                        sub.insert(0, {
                            'text': p_title,
                            'action': (p_row if parent['kind'] == 'action'
                                       else None),
                            'kind': 'action'})

                    # P-2 (2026-07): a sub-line that merely restates the card's
                    # OWN promoted title is noise — the parent row already shows
                    # it. The _add() restatement dedupe only anchors on the
                    # parent description + attached actions, so a MEMBER whose
                    # text equals the promoted title slipped through (Becky's
                    # 'First day of camp at Mohawk Day Camp via CampSite' rendered
                    # again as a sub-line under the identical title). Drop any
                    # sub-line whose normalized text equals the normalized
                    # promoted title. Exact-title match only, so no unique
                    # instruction text is ever lost. Render-only.
                    _ptitle_norm = _lg.normalize_instruction(promoted_title)
                    if _ptitle_norm:
                        sub = [k for k in sub
                               if _lg.normalize_instruction(k.get('text') or '')
                               != _ptitle_norm]

                    new_parent['title'] = promoted_title
                    # Folded lines moved into the (deduped) sub-lines — a
                    # single dedupe surface, nothing renders twice.
                    new_parent['_folded_lines'] = []
                    new_parent['_sublines'] = (
                        list(new_parent.get('_sublines') or []) + sub)

                    # Kid pill. OFF-gate keeps the honoree-fold rule exactly
                    # (one specific kid, else Family) — byte-identical. ON-gate
                    # (FIX A): the card is the WHOLE-camp first day and both
                    # kids attend, so its pill is the UNION of every member's
                    # kids — comma lists split, generics ({Family, Both,
                    # Unknown, '', None}) dropped when ANY specific kid is
                    # present, de-duped in first-seen (roster) order, joined
                    # with commas so the renderer fans them into side-by-side
                    # pills (proven by the theme-day fanout). No specific kid on
                    # ANY member -> keep Family (never invent a kid). The union
                    # is over the folded members only; it can't pull in a kid
                    # who isn't on one of them.
                    #
                    # PROD FIX (2026-06-29): read BOTH `child` AND `child_name`
                    # per member. The v2 pill renderer resolves off `child`, but
                    # store/DB-loaded rows carry the kid in `child_name` and only
                    # SOME paths copy it to `child` — a member can arrive with
                    # child='Family' + child_name='Jack,Lucie'. The first cut
                    # read `child` only, saw all-generic on those rows, and the
                    # card kept "Family" in prod despite passing a `child`-only
                    # fixture. `or` can't choose between the fields (the generic
                    # 'Family' is truthy and would win), so scan BOTH and let the
                    # generic filter drop 'Family'. Write the union to BOTH fields
                    # so every downstream reader (resolver + any child_name path)
                    # agrees.
                    # Kid pill = the UNION of every member's kids (roster
                    # order), never a Family fallback while any specific kid is
                    # present. Same rule regardless of the camp flag — a folded
                    # card that mixes two kids must show both pills, not collapse
                    # to Family. '' union -> every member generic -> leave the
                    # existing attribution untouched.
                    _u = self._v2_fold_kid_union(
                        [p_row] + [m['row'] for m in members])
                    if _u:
                        new_parent['child'] = _u
                        new_parent['child_name'] = _u

                    # Fold markers for the gate's unfolded_source check.
                    _mk = {fold_source_marker(r['src'], r['date'])
                           for r in ([parent] + members)
                           if r.get('src') and r.get('date')}
                    if _mk:
                        new_parent['_fold_markers'] = sorted(
                            set(new_parent.get('_fold_markers') or []) | _mk)

                    # JOB 1: the cluster may be seated on an ACTION (a to-do-only
                    # camp wall with no event row to anchor — parent-election arm
                    # 4). Emit the card as an EVENT row (it renders as a single
                    # dated card with sub-lines) and drop the source action, so we
                    # never index it into the wrong bin. An EVENT parent keeps the
                    # in-place replace it always had.
                    if parent['kind'] == 'event':
                        events[parent['idx']] = new_parent
                    else:
                        if not new_parent.get('date'):
                            new_parent['date'] = (parent['date']
                                                  or (p_row.get('deadline')
                                                      or '')[:10])
                        events.append(new_parent)
                        drop_action_idx.add(parent['idx'])
                    for m in members:
                        (drop_event_idx if m['kind'] == 'event'
                         else drop_action_idx).add(m['idx'])
                    print(f"[v2 camp-fold] folded {len(members)} row(s) under "
                          f"{promoted_title[:60]!r} (camp={camp_name} date={date})")

            if drop_event_idx or drop_action_idx:
                events = [e for i, e in enumerate(events)
                          if i not in drop_event_idx]
                actions = [a for i, a in enumerate(actions)
                           if i not in drop_action_idx]
            return actions, events
        except Exception as _fe:
            print(f"[v2 camp-fold] skipped (non-fatal): {_fe}")
            return actions, events

    def _v2_fold_same_source_day(self, actions: list, events: list) -> tuple:
        """GENERAL SAME-SOURCE SAME-DAY FOLD (2026-06-12). The founder-mandated
        step-back: the safety gate's `unfolded_source` MAJOR check flagged 5+
        customer digests in one night carrying 6-16 same-day rows exploded
        from ONE source email (nehaleelaruch 6, rachel.senio 6, anne.s.bruder
        16, samanthasrappaport 13). The specific folds (honoree party, camp
        first-day prep) each cover one shape; this is the general rule that
        replaces the whack-a-mole: ONE email that yields a pile of same-day
        rows renders as ONE row.

        Runs at section render, AFTER the honoree + camp cross-bin folds —
        they take precedence, and any row they parented (carries `_sublines`)
        is exempt here, both as a parent candidate and as an absorbable
        member. Bucketing: same DAY (strictly) + same source email id
        (gmail_id/source_email_id; exact source_subject+sender fallback when
        ids are missing — never across sources). A bucket folds at
        >= SAME_SOURCE_FOLD_MIN rows.

        FOUNDER CORRECTION (2026-06-12): "what if it's a school email with
        10 different events?" Collapsing DISTINCT events into one
        subject-titled row hides information. Each bucket now runs the
        one-thing test (logistics_grouping.classify_same_source_bucket,
        shared with radar_brief — never forked):

          * ONE-THING cluster (at most one anchor; the rest restatement/
            logistics-shaped) -> collapse to ONE SYNTHETIC parent row:
            title from the source subject (cleaned via _clean_fold_subject;
            org-prefixed when generic), else "{Org}: {N} items for {date}".
            Every member — anchor included — becomes a full-text sub-line
            with its own signed affordances; descriptions / folded lines /
            attached to-dos ride along. (The Benny / camp-prep shape.)
          * DISTINCT-EVENTS pile (members carrying their own distinctive
            tokens / own clock times) -> GROUP, don't collapse: every
            member keeps its FULL row + affordances, stamped with a
            `_source_group` ({gid, banner}) that _v2_render_sorted_rows
            renders as one muted "From {Org}: {cleaned subject}" banner
            line above the contiguous member rows. The banner carries the
            data-dn-fold marker, so the gate's unfolded_source check
            passes on the grouped render too.
          * MIXED -> logistics members that match a specific anchor attach
            to it as sub-lines; the rest render under the banner.

        Folding/grouping is presentation only: nothing is ever dropped.
        >= 2 distinct party honorees force the grouped (never-collapsed)
        shape — the Gabe/Celina lesson, now inside the classifier. Kid
        pill on a collapsed parent: the single non-Family kid when exactly
        one, else Family. The collapsed parent carries `_fold_markers` so
        the gate recognizes that render as folded. Shares the
        LOGISTICS_FOLD_DISABLED kill switch; fail-open with a greppable
        [v2 source-fold] log."""
        import os as _os
        if (_os.environ.get('LOGISTICS_FOLD_DISABLED') or '').strip().lower() in (
                '1', 'true', 'yes', 'on'):
            return actions, events
        try:
            import logistics_grouping as _lg
            from collections import defaultdict as _dd

            actions = list(actions or [])
            events = list(events or [])
            if len(actions) + len(events) < SAME_SOURCE_FOLD_MIN:
                return actions, events

            # SHARED KEYER (2026-06-12, jpkafenbaum defect): identity + day
            # derivation lives in digest_safety_gate.source_identity /
            # source_day — ONE function each, called by both the gate's
            # unfolded_source check and this fold, so the two sides can
            # never disagree about what constitutes one source's pile.
            from digest_safety_gate import (source_identity as _shared_sid,
                                            source_day as _shared_day)

            def _src_key(row):
                # '' -> None: no provable source — never fold.
                return _shared_sid(row) or None

            def _row_day(row, kind):
                # Events read date OR the durable store's start_time —
                # Coming Up rows arrive in the pending_events shape and
                # used to fall out of the fold entirely (defect 3).
                return _shared_day(row, kind)

            def _bucket_key(row, kind):
                date = _row_day(row, kind)
                if not date:
                    return None
                sk = _src_key(row)
                return (sk, date) if sk else None

            def _rec_clock(row, kind):
                val = (((row.get('date') or row.get('start_time'))
                        if kind == 'event'
                        else row.get('deadline')) or '')
                if len(val) > 10 and ':' in val[10:]:
                    return val[11:16]
                return ''

            recs = []
            undated_by_src = _dd(list)
            for i, e in enumerate(events):
                if e.get('_sublines'):
                    continue             # already a fold parent — exempt
                key = _bucket_key(e, 'event')
                title = e.get('title') or ''
                desc = (e.get('description')
                        if isinstance(e.get('description'), str) else '')
                rec = {'kind': 'event', 'idx': i, 'row': e,
                       'text': title, 'desc': desc, 'bucket': key,
                       'clock': _rec_clock(e, 'event')}
                if key:
                    recs.append(rec)
                elif not _row_day(e, 'event') and _src_key(e):
                    undated_by_src[_src_key(e)].append(rec)
            for i, a in enumerate(actions):
                if a.get('_sublines'):
                    continue             # bucket-time fold rep — exempt
                key = _bucket_key(a, 'action')
                task = a.get('task') or ''
                rec = {'kind': 'action', 'idx': i, 'row': a,
                       'text': task, 'desc': '', 'bucket': key,
                       'clock': _rec_clock(a, 'action')}
                if key:
                    recs.append(rec)
                elif not _row_day(a, 'action') and _src_key(a):
                    undated_by_src[_src_key(a)].append(rec)

            buckets = _dd(list)
            order = []
            for r in recs:
                if r['bucket'] not in buckets:
                    order.append(r['bucket'])
                buckets[r['bucket']].append(r)

            # UNDATED-member absorption (defect 4, 2026-06-11 pm): an email's
            # undated companion rows (RSVPs / prep to-dos with no deadline)
            # fell out of the strictly-by-day buckets, leaving the dated
            # remainder under the fold threshold — the Benny scatter. When a
            # source email has EXACTLY ONE dated bucket, its undated rows
            # belong to that day's pile. Two dated days from one email stay
            # ambiguous — the undated rows are left alone (never guessed).
            if undated_by_src:
                days_per_src = _dd(set)
                for (sk, day) in buckets.keys():
                    days_per_src[sk].add(day)
                for sk, u_recs in undated_by_src.items():
                    days = days_per_src.get(sk) or set()
                    if len(days) != 1:
                        continue
                    bkey = (sk, next(iter(days)))
                    for rec in u_recs:
                        rec['bucket'] = bkey
                        buckets[bkey].append(rec)

            drop_event_idx: set = set()
            drop_action_idx: set = set()

            for bkey in order:
                members = buckets[bkey]
                if len(members) < SAME_SOURCE_FOLD_MIN:
                    continue
                src_val, date = bkey

                # The one-thing test (shared classifier — never forked).
                cls = _lg.classify_same_source_bucket(
                    [{'text': m['text'], 'clock': m['clock'],
                      'kind': m['kind']} for m in members])

                marker = fold_source_marker(src_val, date)

                # ---- Shared title/banner ingredients: cleaned subject +
                # sender org + day label.
                subj = next(
                    ((m['row'].get('source_subject_full')
                      or m['row'].get('source_subject') or '').strip()
                     for m in members
                     if (m['row'].get('source_subject_full')
                         or m['row'].get('source_subject') or '').strip()),
                    '')
                sender = next(
                    ((m['row'].get('source_sender') or '').strip()
                     for m in members
                     if (m['row'].get('source_sender') or '').strip()), '')
                org = self._v2_extract_org_name(sender)
                cleaned = _clean_fold_subject(subj)
                try:
                    _d = datetime.strptime(date, '%Y-%m-%d')
                    date_label = f"{_d.strftime('%b')} {_d.day}"
                except Exception:
                    date_label = date

                if not cls.get('one_thing'):
                    # DISTINCT-EVENTS pile -> SOURCE GROUP. Logistics that
                    # match an anchor attach to it as sub-lines; everything
                    # else keeps its FULL row, stamped with the banner group.
                    for a_i, att in (cls.get('attach') or {}).items():
                        if not att:
                            continue
                        a_m = members[a_i]
                        a_row = dict(a_m['row'])
                        sub = list(a_row.get('_sublines') or [])
                        for j in att:
                            sub.extend(self._v2_fold_subline_entries(
                                members[j]))
                            (drop_event_idx if members[j]['kind'] == 'event'
                             else drop_action_idx).add(members[j]['idx'])
                        a_row['_sublines'] = sub
                        a_m['row'] = a_row
                        if a_m['kind'] == 'event':
                            events[a_m['idx']] = a_row
                        else:
                            actions[a_m['idx']] = a_row
                    kept = sorted((cls.get('anchors') or [])
                                  + (cls.get('loose') or []))
                    n = len(kept)
                    if cleaned and org:
                        banner = f'From {org}: {cleaned}'
                    elif org:
                        banner = f'From {org}: {n} items'
                    elif cleaned:
                        banner = cleaned
                    else:
                        banner = f'{n} items from one email'
                    sg = {'gid': marker, 'banner': banner}
                    for i in kept:
                        m = members[i]
                        row = dict(m['row'])
                        row['_source_group'] = sg
                        m['row'] = row
                        if m['kind'] == 'event':
                            events[m['idx']] = row
                        else:
                            actions[m['idx']] = row
                    print(f"[v2 source-fold] grouped {n} distinct same-day "
                          f"row(s) from one source under banner "
                          f"{banner[:60]!r} (src={str(src_val)[:24]!r} "
                          f"date={date})")
                    continue

                # ---- ONE-THING cluster -> collapse to one synthetic parent.
                # Seat the parent on the CLASSIFIER-ELECTED anchor (anchor
                # hardening 2026-06-12): a detail-marker / boilerplate /
                # placeholder row never becomes the seat. The classifier
                # guarantees a valid index whenever one_thing is True.
                foldable = list(members)
                _a_idx = cls.get('anchor')
                if isinstance(_a_idx, int) and 0 <= _a_idx < len(foldable):
                    anchor = foldable[_a_idx]
                else:
                    anchor = next(
                        (m for m in foldable if m['kind'] == 'event'),
                        foldable[0])
                parent = dict(anchor['row'])
                # The parent is synthetic: the anchor itself renders as a
                # sub-line with its own identity/affordances, so the parent
                # must not duplicate them or restate the anchor's text.
                for f in ('id', '_event_id', 'event_id', '_action_id',
                          'item_id', 'description', 'location',
                          '_folded_lines', '_attached_actions',
                          '_attached_brings', '_honoree_subtitle',
                          '_honoree_promoted'):
                    parent.pop(f, None)

                # Title: cleaned subject > org-prefixed generic subject
                # > "{Org}: {N} items for {date}" > "{N} items for {date}".
                n = len(foldable)
                if cleaned and not _fold_subject_is_generic(cleaned):
                    title = cleaned
                elif cleaned and org:
                    title = f'{org}: {cleaned}'
                elif org:
                    title = f'{org}: {n} items for {date_label}'
                else:
                    title = f'{n} items for {date_label}'

                # Sub-lines: every member's FULL text with its own signed
                # links; descriptions / folded lines / attached to-dos ride
                # along so no text is lost.
                sub = []
                for m in foldable:
                    sub.extend(self._v2_fold_subline_entries(m))
                parent['_sublines'] = sub
                parent['_fold_markers'] = [marker]

                # Kid pill = the UNION of every member's kids (roster order),
                # never a Family fallback while any specific kid is present. A
                # bucket mixing two kids used to collapse to Family, hiding a
                # real co-attendee.
                _u = self._v2_fold_kid_union([m['row'] for m in foldable])
                if _u:
                    parent['child'] = _u
                    parent['child_name'] = _u

                # Stack-safety (fold + camp reserve): carry camp identity onto
                # the synthetic parent. The parent's title is now the cleaned
                # subject, so _is_camp_row(parent) can read False even when its
                # members were camp rows (title-detected camps via a generic
                # relay sender). Stamp the members' camp key so the byte-budget
                # per-camp reserve still protects this folded camp row.
                _ck = next((_camp_group_key(m['row']) for m in foldable
                            if _camp_group_key(m['row'])), None)
                if _ck:
                    parent['_camp_group_key'] = _ck

                if anchor['kind'] == 'event':
                    parent['title'] = title
                    events[anchor['idx']] = parent
                else:
                    parent['task'] = title
                    parent['deadline'] = parent.get('deadline') or date
                    actions[anchor['idx']] = parent
                for m in foldable:
                    if m is anchor:
                        continue
                    (drop_event_idx if m['kind'] == 'event'
                     else drop_action_idx).add(m['idx'])
                print(f"[v2 source-fold] folded {n} same-day row(s) from one "
                      f"source under {title[:60]!r} "
                      f"(src={str(src_val)[:24]!r} date={date})")

            if drop_event_idx or drop_action_idx:
                events = [e for i, e in enumerate(events)
                          if i not in drop_event_idx]
                actions = [a for i, a in enumerate(actions)
                           if i not in drop_action_idx]
            return actions, events
        except Exception as _fe:
            print(f"[v2 source-fold] skipped (non-fatal): {_fe}")
            return actions, events

    def _v2_fold_subline_entries(self, m: Dict) -> list:
        """ONE fold member -> its sub-line dicts: the member's full text with
        its own signed affordances, plus its description / folded lines /
        attached to-dos so no text is ever lost. Shared by the one-thing
        collapse and the mixed-bucket attach paths."""
        sub = [{'text': (m.get('text') or '').strip(),
                'action': m['row'], 'kind': m['kind']}]
        if (m.get('desc') or '').strip():
            sub.append({'text': m['desc'].strip(),
                        'action': None, 'kind': m['kind']})
        for fl in (m['row'].get('_folded_lines') or []):
            fl = (fl if isinstance(fl, str) else str(fl or '')).strip()
            if fl:
                sub.append({'text': fl, 'action': None, 'kind': 'action'})
        for aa in (m['row'].get('_attached_actions') or []):
            if isinstance(aa, dict) and (aa.get('task') or '').strip():
                sub.append({'text': aa['task'].strip(),
                            'action': aa, 'kind': 'action'})
        return sub

    def _v2_source_group_banner_html(self, sg: Dict) -> str:
        """The muted source-banner line above a DISTINCT-EVENTS pile from one
        email ("From {Org}: {cleaned subject}"). Eyebrow-styled, NOT a row:
        no kid pill, no affordances. Carries the data-dn-fold marker the
        safety gate's unfolded_source check recognizes — a banner with N
        full rows under it counts as folded."""
        label = _soften_dashes((sg.get('banner') or '').strip()) or ''
        marker = (sg.get('gid') or '').strip()
        attr = f' data-dn-fold="{_esc(marker)}"' if marker else ''
        return (
            f'<tr><td{attr} style="padding:18px 0 0 0;vertical-align:top;">'
            f'<div style="font-family:Nunito,-apple-system,BlinkMacSystemFont,'
            f'Helvetica,Arial,sans-serif;font-size:11px;font-weight:800;'
            f'color:#8a8a94;letter-spacing:1.8px;text-transform:uppercase;">'
            f'{_esc(label)}</div></td></tr>'
        )

    @staticmethod
    def _v2_compact_more_suffix(n: int) -> str:
        """Tier-4 compact mode's honest signpost for capped detail lines:
        '+N more details · See email'. Plain muted text — the row's standard
        affordance row already carries the SIGNED See email link, so the
        suffix points at it without duplicating a tracked URL."""
        if n <= 0:
            return ''
        return (
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
            f'font-weight:600;color:#8a8a94;margin:5px 0 0 2px;">'
            f'+{n} more detail{"s" if n != 1 else ""} &middot; See email</div>'
        )

    def _v2_sublines_html(self, action_dict: Dict) -> str:
        """Muted bullet list of a folded row's logistics sub-lines (Benny grouping).
        Display-only; empty string when the row isn't a fold. Sub-lines are
        either plain strings (legacy) or {'text': ..., 'action': <member dict>}
        — when the member action is present, its own Dismiss/Edit links render
        inline at the end of the sub-line so no per-item affordance is lost.
        Cross-bin honoree-fold sub-lines additionally carry kind='event'
        (folded event-bin members keep + Calendar/Edit/Dismiss). A single
        sub-line renders too — a cross-bin parent with one absorbed logistic
        must never silently drop its text (the action-side fold always
        produces >= 2, so its semantics are unchanged)."""
        sublines = action_dict.get('_sublines') or []
        if not sublines:
            return ''
        if len(sublines) <= 1 and not any(
                isinstance(s, dict) and s.get('kind') for s in sublines):
            return ''
        bullet_list = []
        _subline_seen = set()  # exact-twin belt (2026-06-12 spot-check)
        _subline_seen_texts = []  # near-identical belt (2026-06-28 spot-check)
        for s in sublines:
            if isinstance(s, dict):
                text = (s.get('text') or '').strip()
                member = s.get('action')
                kind = s.get('kind') or 'action'
            else:
                text = (s or '').strip()
                member = None
                kind = 'action'
            if not text:
                continue
            text = _soften_dashes(text)   # no em-dashes reach a customer
            # Defect 6: calendar-invite chrome never ships as a sub-line.
            try:
                from title_utils import strip_calendar_boilerplate as _scb
                text = _scb(text).strip()
            except Exception:
                pass
            if not text:
                continue
            # Stale relative day-words ("...for school tomorrow" on the
            # day-of) resolved against the member's own date — sub-lines
            # keep full task text and bypass the row-title chokepoint, so
            # they need their own pass (defect 1, 2026-06-12 spot-check).
            _sub_date = ''
            if isinstance(member, dict):
                _sub_date = (member.get('deadline') or member.get('date')
                             or '')
            if not _sub_date:
                _sub_date = (action_dict.get('deadline')
                             or action_dict.get('date') or '')
            text = self._v2_resolve_relative_daywords(text, _sub_date)
            # Twin sub-lines (reminder-spam rows folded under one parent)
            # render ONCE. Exact-normalized match catches verbatim twins;
            # near-identical match catches restatements (2026-06-28 jen.k.himmel:
            # "download the Mohawk360 app" printed twice in one item with
            # slightly different wording). Display-only: only collapses a
            # repeated bullet, never drops a row.
            _sub_key = self._v2_normalize_text(text)
            if _sub_key and (_sub_key in _subline_seen
                             or any(_near_identical_text(text, prev)
                                    for prev in _subline_seen_texts)):
                continue
            if _sub_key:
                _subline_seen.add(_sub_key)
                _subline_seen_texts.append(text)
            links = self._v2_subline_affordances(member, kind) if member else ''
            bullet_list.append(
                f'<div style="font-family:Nunito,sans-serif;font-size:14px;'
                f'line-height:1.5;color:#5a5a64;margin:5px 0 0 2px;">'
                f'&middot;&nbsp;{_esc(text)}{links}</div>'
            )
        # Tier-4 COMPACT mode (2026-06-12): the digest is a near-term whale
        # the byte budget couldn't trim — keep the FIRST sub-line only and
        # signpost the rest. The full texts stay one tap away behind the
        # row's signed See email link; nothing is removed from the digest.
        if getattr(self, '_v2_compact_mode', False) and len(bullet_list) > 1:
            dropped = len(bullet_list) - 1
            bullet_list = bullet_list[:1]
            bullet_list.append(self._v2_compact_more_suffix(dropped))
        bullets = ''.join(bullet_list)
        if not bullets:
            return ''
        # Fold marker (2026-06-12): a deterministic per-(source email, day)
        # token consumed by the safety gate's unfolded_source check — its
        # presence in the rendered HTML proves the same-source pile rendered
        # FOLDED. Email clients ignore data attributes.
        attr = ''
        markers = action_dict.get('_fold_markers') or []
        if markers:
            attr = (' data-dn-fold="'
                    + _esc(' '.join(str(m) for m in markers)) + '"')
        # Hairline divider between the last sub-line and the parent
        # affordance row (2026-06-12 founder screenshot fix): without it the
        # sub-line links and the parent's + Calendar/Edit/Dismiss read as one
        # doubled button row. --line token #E4DCD0, inline for email clients.
        divider = ('<div style="height:1px;line-height:1px;font-size:0;'
                   'background:#E4DCD0;margin:10px 0 0 0;">&nbsp;</div>')
        return f'<div{attr} style="margin-top:8px;">{bullets}{divider}</div>'

    def _v2_subline_affordances(self, member: Dict, kind: str = 'action') -> str:
        """Small inline Edit/Dismiss links for ONE folded sub-line's underlying
        item, so folding never costs a per-row affordance. Mirrors the
        gating of the full-row links (fix-it + smart dismiss). Cross-bin
        honoree-fold event members (kind='event') get + Cal/Edit/Dismiss via
        the event-side signers. Fail-open to ''."""
        if kind == 'event':
            return self._v2_event_subline_affordances(member)
        try:
            action_id = (member or {}).get('_action_id') or ''
            if not action_id:
                return ''
            parts = []
            if self._fix_it_enabled:
                try:
                    fix_url = signed_fix_url(self.base_url, self.user_id, 'action', action_id)
                    if fix_url:
                        tracked_fix = signed_track_url(
                            self.base_url, self.user_id, 'action', action_id,
                            'edit', fix_url, source='digest')
                        parts.append(
                            f'<a href="{tracked_fix}" style="font-family:Nunito,sans-serif;'
                            f'font-size:10px;font-weight:700;color:#4A7AE5;'
                            f'text-decoration:none;">Edit</a>')
                except Exception:
                    pass
            if self._dismiss_enabled() and self._dismiss_eligible(member):
                try:
                    dismiss_url = signed_action_dismiss_url(self.base_url, self.user_id, action_id)
                    if dismiss_url:
                        tracked_dismiss = signed_track_url(
                            self.base_url, self.user_id, 'action', action_id,
                            'dismiss', dismiss_url, source='digest')
                        parts.append(
                            f'<a href="{tracked_dismiss}" style="font-family:Nunito,sans-serif;'
                            f'font-size:10px;font-weight:700;color:#4A7AE5;'
                            f'text-decoration:none;">Dismiss</a>')
                except Exception:
                    pass
            if not parts:
                return ''
            sep = ('<span style="color:#C9C2B5;font-family:Nunito,sans-serif;'
                   'font-size:10px;margin:0 4px;">&middot;</span>')
            return ('&nbsp;&nbsp;<span style="white-space:nowrap;">'
                    + sep.join(parts) + '</span>')
        except Exception:
            return ''

    def _v2_event_subline_affordances(self, member: Dict) -> str:
        """Inline Edit/Dismiss links for a folded EVENT-bin sub-line
        (cross-bin honoree fold) so nesting an event under the party parent
        never costs its affordances. Same gating as the full event row.
        Sub-lines carry ONLY the compact Edit · Dismiss pair (2026-06-12
        founder screenshot fix): the per-sub-line '+ Cal' stacked against
        the parent's '+ Calendar' read as doubled buttons — the parent's
        + Calendar covers the thing. Fail-open to ''."""
        try:
            member = member or {}
            event_id = (member.get('id') or member.get('_event_id')
                        or member.get('event_id') or '')
            parts = []
            _style = ('font-family:Nunito,sans-serif;font-size:10px;'
                      'font-weight:700;color:#4A7AE5;text-decoration:none;')
            if event_id and self._fix_it_enabled:
                try:
                    fix_url = signed_fix_url(self.base_url, self.user_id,
                                             'event', event_id)
                    if fix_url:
                        tracked_fix = signed_track_url(
                            self.base_url, self.user_id, 'event', event_id,
                            'edit', fix_url, source='digest')
                        parts.append(f'<a href="{tracked_fix}" '
                                     f'style="{_style}">Edit</a>')
                except Exception:
                    pass
            if event_id and self._dismiss_enabled() and self._dismiss_eligible(member):
                try:
                    dismiss_url = signed_dismiss_url(
                        self.base_url, self.user_id, event_id)
                    if dismiss_url:
                        tracked_dismiss = signed_track_url(
                            self.base_url, self.user_id, 'event', event_id,
                            'dismiss', dismiss_url, source='digest')
                        parts.append(f'<a href="{tracked_dismiss}" '
                                     f'style="{_style}">Dismiss</a>')
                except Exception:
                    pass
            # CAMP FIRST-DAY FOLD ONLY: a folded DISTINCT dated event sub-line
            # retains its OWN + Calendar (the parent's + Calendar adds the
            # umbrella first-day row, not this timed item). Gated by BOTH the
            # per-member marker the camp fold set (_camp_firstday_cal) AND a
            # live re-check of _camp_firstday_sender_bucket_enabled, so honoree
            # / same-source folds (which share this function, fleet blast
            # radius) and any gate-off render stay byte-identical. Emitted only
            # when the member carries a usable date, so the add never resolves
            # to nothing. Prepended so it leads, matching the full event row's
            # + Calendar · Edit · Dismiss order. Fail-open: any error leaves the
            # historical Edit/Dismiss-only behavior.
            try:
                if (event_id and member.get('_camp_firstday_cal')
                        and _camp_firstday_sender_bucket_enabled(
                            getattr(self, '_cached_user_email', '') or '')):
                    _cf_start = (member.get('date')
                                 or member.get('start_time') or '')
                    if _cf_start:
                        _cf_kid = member.get('child') or member.get('child_name')
                        _cf_kid = (_cf_kid if _cf_kid not in
                                   ('Family', '', 'Unknown', None) else None)
                        _cf_cal = _gcal_url(
                            title=(member.get('title')
                                   or member.get('task') or 'Event'),
                            start=_cf_start,
                            end=member.get('end_date') or member.get('end_time'),
                            description=member.get('description') or '',
                            all_day=bool(member.get('all_day', False)),
                            child_name=_cf_kid,
                        )
                        if not _cf_cal:
                            _cf_cal = _gcal_url(
                                title=str(member.get('title') or 'Event'),
                                start=str(_cf_start), all_day=True)
                        if _cf_cal:
                            _cf_tracked = signed_track_url(
                                self.base_url, self.user_id, 'event', event_id,
                                'add_to_calendar', _cf_cal, source='digest',
                                embed_dest=True)
                            parts.insert(0, f'<a href="{_cf_tracked}" '
                                            f'style="{_style}">+ Calendar</a>')
            except Exception:
                pass
            if not parts:
                return ''
            sep = ('<span style="color:#C9C2B5;font-family:Nunito,sans-serif;'
                   'font-size:10px;margin:0 4px;">&middot;</span>')
            return ('&nbsp;&nbsp;<span style="white-space:nowrap;">'
                    + sep.join(parts) + '</span>')
        except Exception:
            return ''

    def _v2_attached_actions_html(self, item_dict: Dict) -> str:
        """Render nested to-dos (stored on an item's `_attached_actions` by the
        semantic-reconcile NEST step or the parser's related_event linking) as a
        tinted 'To do: …' line. Used by BOTH the event-row and action-row renderers
        so a nested logistic is never hidden — the 2026-06-09 Benny regression, where
        a to-do nested under an action-row parent vanished because only the event row
        rendered these. Format: 'To do: <task> by <deadline> · <task> …'."""
        attached_actions = item_dict.get('_attached_actions') or []
        if not attached_actions:
            return ''
        action_phrases: list = []
        seen_tasks: set = set()
        for a in attached_actions:
            task_text = self._v2_strip_trailing_date((a.get('task') or '').strip())
            # CLASS 6 order-of-ops: a companion action attached under an event
            # (CLASS 5) still gets its raw URL stripped on the attached line
            # ('Fill out the waiver form before the party' under Ada's card).
            # Same helper + flag as the sanitize chokepoint.
            if _content_quality_fixes_enabled():
                task_text = _strip_urls_from_title(task_text)
            if not task_text:
                continue
            key = task_text.lower()
            if key in seen_tasks:
                continue
            seen_tasks.add(key)
            deadline = (a.get('deadline') or '').strip()
            if deadline:
                date_label = self._v2_format_date(deadline)
                phrase = f'{task_text} by {date_label}' if date_label else task_text
            else:
                phrase = task_text
            action_phrases.append(phrase)
        if not action_phrases:
            return ''
        joined = ' &middot; '.join(_esc(p) for p in action_phrases)
        return (
            f'<div style="color:#4A7AE5;font-family:Nunito,sans-serif;'
            f'font-size:12px;font-weight:700;margin-top:4px;">'
            f'<span style="color:#8a8a94;font-weight:600;">To do:</span> '
            f'{joined}</div>'
        )

    def _v2_src_day_tag(self, item, kind) -> str:
        """A stable ` data-dn-src="<marker>"` attribute for a rendered row so the
        residual fold-net (_v2_stamp_residual_fold_markers) can locate a
        same-source same-day pile's EXACT rows — by attribute, never by fragile
        title-substring guessing. The marker is the shared fold_source_marker
        (the same token the data-dn-fold fold marker uses), so a pile's row tags
        and its fold marker live in one key space. '' when the row has no
        provable source/day (those rows are never a pile member). Render-only,
        invisible (the gate reads data-dn-fold, not data-dn-src)."""
        try:
            from digest_safety_gate import (source_identity as _sid,
                                            source_day as _sday)
            src = _sid(item)
            day = _sday(item, kind)
            if src and day:
                return f' data-dn-src="{_esc(row_src_token(src, day))}"'
        except Exception:
            pass
        return ''

    def _v2_render_action_row(self, action_dict: Dict) -> str:
        """Render an action item (RSVP, signup, permission slip, etc).

        Affordances split into two tiers:
          Primary (blue 700, 11px): Edit, Dismiss, Who's got it? assignee chip.
          Secondary (mute 600, 10px): See email.
        """
        # child OR child_name: action_items rows carry the kid in child_name and
        # not every upstream pass mirrors it into `child`. Reading only `child`
        # let a registered kid fall through to 'Family', which then (a) dropped
        # the pill and (b) let the org-prefix promotion fire (kid=='Family' is
        # not kid-specific), stamping the org into the title. Same fallback the
        # rest of the renderer uses; byte-identical when `child` is populated.
        kid = action_dict.get('child') or action_dict.get('child_name') or 'Family'
        raw_task = (action_dict.get('task') or '').strip()
        # Strip the kid-name prefix and the trailing-date redundancy
        # at render time. The kid pill already attributes ownership;
        # the date eyebrow already shows the deadline. So "RSVP for
        # Jack's After School Practice on Tuesday" becomes
        # "RSVP for After School Practice."
        task = self._v2_strip_kid_prefix(raw_task, kid)
        task = self._v2_strip_trailing_date(task)
        task = self._v2_sanitize_title(task)
        deadline = action_dict.get('deadline') or ''
        # Stale relative day-words ("...for school tomorrow" rendering ON the
        # deadline day) rewritten to agree with the render date. Defect 1,
        # 2026-06-12 spot-check.
        task = self._v2_resolve_relative_daywords(task, deadline)
        # CHANGE 1 (PROGRAM_PREFIX_ENABLED): action rows get NO program name
        # today — this closes that gap. off_passthrough=True, so a dark flag is
        # a true no-op here (the legacy helpers never ran on action tasks).
        task = self._v2_prefix_program(
            task, raw_task, action_dict, kid=kid, off_passthrough=True)
        date_label = self._v2_format_date(deadline) if deadline else 'Ongoing'
        gmail_id = action_dict.get('gmail_id', '')
        source_url = self._v2_source_url(gmail_id)
        action_id = action_dict.get('_action_id') or ''

        # Primary tier (blue 700, 11px): Edit, Dismiss, assignee chip.
        # Secondary tier (mute 600, 10px): See email.
        # Mark done removed 2026-05-12 (zero clicks across all users in 30d).
        primary_links = []
        secondary_links = []

        if action_id and self._fix_it_enabled:
            try:
                fix_url = signed_fix_url(self.base_url, self.user_id, 'action', action_id)
                if fix_url:
                    tracked_fix = signed_track_url(
                        self.base_url, self.user_id, 'action', action_id,
                        'edit', fix_url, source='digest',
                    )
                    primary_links.append(
                        f'<a href="{tracked_fix}" style="font-family:Nunito,sans-serif;'
                        f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
                        f'letter-spacing:0.3px;">Edit</a>'
                    )
            except Exception as e:
                print(f"[Edit] action row render failed for {action_id}: {e}")

        if action_id and self._dismiss_enabled() and self._dismiss_eligible(action_dict):
            try:
                dismiss_url = signed_action_dismiss_url(self.base_url, self.user_id, action_id)
                if dismiss_url:
                    tracked_dismiss = signed_track_url(
                        self.base_url, self.user_id, 'action', action_id,
                        'dismiss', dismiss_url, source='digest',
                    )
                    primary_links.append(
                        f'<a href="{tracked_dismiss}" style="font-family:Nunito,sans-serif;'
                        f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
                        f'letter-spacing:0.3px;">Dismiss</a>'
                    )
            except Exception as e:
                print(f"[Smart Dismiss] action row render failed for {action_id}: {e}")

        if action_id:
            try:
                existing = self.db.get_item_assignment(self.user_id, 'action', action_id) if self.db and self.user_id else None
                assign_link = self._v2_render_assignment_block('action', action_id, existing, inline=True)
                if assign_link:
                    primary_links.append(assign_link)
            except Exception as e:
                print(f"[v2 OnDeck] action row assignment render failed: {e}")

        if source_url:
            tracked_src = signed_track_url(
                self.base_url, self.user_id, 'action', action_id,
                'see_email', source_url, source='digest',
            ) if action_id else source_url
            secondary_links.append(
                f'<a href="{tracked_src}" style="font-family:Nunito,sans-serif;'
                f'font-size:10px;font-weight:600;color:#8a8a94;text-decoration:none;'
                f'letter-spacing:0.3px;">See email</a>'
            )

        sep = (
            '<span style="color:#C9C2B5;font-family:Nunito,sans-serif;'
            'font-size:11px;margin:0 6px;">&middot;</span>'
        )
        tier_gap = '<span style="display:inline-block;width:18px;"></span>'

        # Tier-5 HARD-FIT: drop the inline primary affordance cluster
        # (Edit/Dismiss/Who's-got-it), keep ONLY the single signed See email
        # link. This is the ~3KB/row byte hog that floors compact mode; the
        # dropped actions remain reachable from the dashboard. Only fires
        # when the digest is already catastrophic (tier 4 still > Gmail clip).
        if getattr(self, '_v2_hard_fit_mode', False):
            primary_links = []
        affordance_parts = []
        if primary_links:
            affordance_parts.append(
                '<span style="white-space:nowrap;">'
                + sep.join(primary_links)
                + '</span>'
            )
        if secondary_links:
            if affordance_parts:
                affordance_parts.append(tier_gap)
            affordance_parts.append(
                '<span style="white-space:nowrap;">'
                + sep.join(secondary_links)
                + '</span>'
            )
        affordances_html = ''.join(affordance_parts)

        # ============ Row layout ============
        # Single-column always. Date renders as an eyebrow div above
        # the title for every viewport — same layout on iOS Gmail /
        # Apple Mail / desktop / Outlook. The earlier two-column
        # desktop pattern with `@media` collapsing TDs to block did
        # not reliably fire in Gmail iOS (display:none on a <td>
        # is not consistently honored by table-rendering engines).
        # Trade-off accepted: minor desktop-aesthetic loss for fully
        # reliable mobile rendering across all clients.
        # CHANGE 2 (BLANK_ATTRIBUTION_ENABLED): resolve the pill AFTER CHANGE 1.
        # None -> no pill. Flag OFF -> `child or 'Family'`, byte-identical.
        # CHANGE 2b (UNKNOWN_PILLLESS_ENFORCED) may rewrite `task` with a forced
        # org prefix; the returned title is `task` unchanged when 2b is OFF.
        _pill, task = self._v2_resolve_pill(action_dict, task)
        _pill_html = self._v2_kid_pill(_pill) if _pill else ''
        return (
            f'<tr{self._v2_src_day_tag(action_dict, "action")}>'
            f'<td style="padding:18px 0;border-bottom:1px solid #E4DCD0;'
            f'vertical-align:top;">'
            f'{self._v2_date_eyebrow(date_label)}'
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
            f'line-height:1.4;color:#1a1a1f;font-weight:400;letter-spacing:-0.1px;">'
            f'{_pill_html}{_esc(task)}</div>'
            f'{self._v2_sublines_html(action_dict)}'
            f'{self._v2_attached_actions_html(action_dict)}'
            f'{"" if (getattr(self, "_render_variant", "prod") == "old" or getattr(self, "_v2_compact_mode", False)) else self._v2_why_subtitle(action_dict, source_org=self._v2_extract_org_name(action_dict.get("source_sender") or ""), suppress_texts=[((sl.get("text") if isinstance(sl, dict) else sl) or "") for sl in (action_dict.get("_sublines") or [])], send_date_str=self._v2_now_local().strftime("%Y-%m-%d"))}'
            f'<div style="margin-top:10px;">{affordances_html}</div></td></tr>'
        )

    # Standalone relative day-words the parser copies verbatim from email
    # prose ("Apply sunblock ... before they leave home tomorrow"). Word-
    # boundary so "Tomorrowland" never matches.
    _RELATIVE_DAYWORD_RE = re.compile(r'\b(tomorrow|today|tonight)\b',
                                      re.IGNORECASE)
    # Double-quoted spans (straight + curly). Words inside a quoted name or
    # title ("Tomorrow Land") are content, never a date reference we resolve.
    _QUOTED_SPAN_RE = re.compile(r'["“][^"“”]*["”]')

    def _v2_resolve_relative_daywords(self, text: str, row_date_iso: str) -> str:
        """Defect 1 (2026-06-12 spot-check, karina.rousou): a task written in
        a Jun-11 email said "tomorrow", was stored with deadline Jun 12, and
        rendered ON Jun 12 still saying "tomorrow" — wrong by a day for the
        reader. Render-time fix at the title chokepoint: when the text carries
        a bare relative day-word (tomorrow/today/tonight) AND the row has a
        resolved date, rewrite the word to agree with the RENDER day:

          * consistent with the row date as of today -> kept as-is
          * row date == render-today                 -> "today"
          * row date == render-tomorrow              -> "tomorrow"
          * within the next 6 days                   -> "on <Dayname>"
          * anything else (incl. past)               -> "on <Mon D>"

        Conservative: standalone words only (case-insensitive, word-bounded),
        matches inside double-quoted names are never touched, and rows
        without a parseable date are returned unchanged. Fail-open."""
        try:
            if not text or not row_date_iso:
                return text
            if not self._RELATIVE_DAYWORD_RE.search(text):
                return text
            row_date = datetime.strptime(
                (row_date_iso or '').strip()[:10], '%Y-%m-%d').date()
            today = self._v2_now_local().date()
            delta = (row_date - today).days

            quoted_spans = [(m.start(), m.end())
                            for m in self._QUOTED_SPAN_RE.finditer(text)]

            def _consistent(word_lower: str) -> bool:
                if word_lower == 'tomorrow':
                    return delta == 1
                return delta == 0  # today / tonight

            def _replacement() -> str:
                if delta == 0:
                    return 'today'
                if delta == 1:
                    return 'tomorrow'
                if 1 < delta <= 6:
                    return 'on ' + row_date.strftime('%A')
                return 'on ' + row_date.strftime('%b ') + str(row_date.day)

            def _sub(m):
                if any(s <= m.start() < e for s, e in quoted_spans):
                    return m.group(0)
                word = m.group(0)
                if _consistent(word.lower()):
                    return word
                rep = _replacement()
                if word[0].isupper():
                    rep = rep[0].upper() + rep[1:]
                return rep

            return self._RELATIVE_DAYWORD_RE.sub(_sub, text)
        except Exception as exc:
            print(f"[v2 dayword-resolve] skipped (non-fatal): {exc}")
            return text

    @staticmethod
    def _v2_sanitize_title(title: str) -> str:
        """Deterministic, conservative title cleanup applied at render time
        to event titles and action tasks. Fixes mechanical garbage that the
        parser passes through verbatim, without touching well-formed titles:
          - strips embedded US mailing addresses (they belong in `location`)
          - strips trailing marketing suffixes (... EVENT / PERK / SALE / ...)
          - de-SHOUTS: title-cases runs of 2+ consecutive all-caps words and
            lone all-caps words >= 6 chars, while leaving short acronyms
            (RSVP, PTA, ECFS, STEM) intact
          - tidies whitespace + dangling separators
        Never returns empty (falls back to the original)."""
        if not title:
            return title
        original = title
        # Bound the work: real event titles are short (<150 chars). Capping
        # before the suffix regexes removes any chance of O(n^2) backtracking on
        # a pathological long-whitespace title (defensive; titles are parser-
        # sourced and effectively bounded, but this is free insurance for the
        # all-users path).
        t = title.strip()[:500]
        # Decode HTML entities the parser passed through from the source
        # email ("Central&#x27;s" -> "Central's") so the render-time _esc
        # can't double-escape them into reader-visible literals.
        t = _unescape_entities(t)
        # House rule: no emojis in customer-facing body copy. Subject-line
        # pictographs ("... This Summer! 😎") are stripped from every rendered
        # title here at the single chokepoint (2026-06-11).
        t = _EMOJI_RE.sub('', t)
        # CLASS 6 (CONTENT_QUALITY_FIXES, default OFF): strip raw URLs the parser
        # baked into a title/task (the link is preserved in the source; "See
        # email" carries it). Runs at the universal chokepoint so it covers both
        # event titles and action tasks. Flag OFF -> byte-identical.
        if _content_quality_fixes_enabled():
            t = _strip_urls_from_title(t)
        t = _TITLE_ADDRESS_RE.sub('', t)
        t = _TITLE_MARKETING_SUFFIX_RE.sub('', t)
        t = _TITLE_RESCHEDULE_SUFFIX_RE.sub('', t)
        # House rule: no em-dashes in customer-facing copy. Extracted email
        # text flows through here verbatim ('class size constraints — do not
        # bring siblings', 2026-06-10) — soften mid-sentence dashes to ', '.
        # Runs AFTER the suffix strips above, which key on dash separators
        # ('Picnic – updated date').
        t = _soften_dashes(t)

        tokens = t.split(' ')

        def _core(w):
            return re.sub(r'[^A-Za-z]', '', w)

        def _is_caps(w):
            c = _core(w)
            return len(c) >= 2 and c.isupper()

        lower_idx = set()
        j, n = 0, len(tokens)
        while j < n:
            if _is_caps(tokens[j]):
                k = j
                while k < n and _is_caps(tokens[k]):
                    k += 1
                if k - j >= 2:               # a SHOUTING run of 2+ words
                    lower_idx.update(range(j, k))
                elif len(_core(tokens[j])) >= 6:  # lone long all-caps word
                    lower_idx.add(j)
                j = k
            else:
                j += 1
        if lower_idx:
            tokens = [
                (re.sub(r'[A-Za-z]+', lambda m: m.group(0).capitalize(), w)
                 if i in lower_idx else w)
                for i, w in enumerate(tokens)
            ]
            t = ' '.join(tokens)

        # DOLLAR SANITY GUARD at the universal title/task chokepoint. Strips a
        # dollar figure that is implausibly large for a school/camp/activity
        # context (the garbled-concatenation archetype: "$35,771.09" where the
        # real line item was "$326.09"). Recoverable: only the bad number is
        # removed; the rest of the title survives, and the true figure stays in
        # the item body / source email. Source text isn't available at this
        # render site, so this catches the magnitude-implausible case; the
        # source-grounded concatenation check runs in the parser-side hook.
        try:
            from dollar_guard import strip_suspicious_amount, enabled
            if enabled():
                t2, _stripped = strip_suspicious_amount(t)
                if _stripped and t2.strip():
                    t = t2
        except Exception:
            pass  # fail-open: a sanitize failure must never drop a title

        t = re.sub(r'\s{2,}', ' ', t).strip()
        t = re.sub(r'^[\s,;:.\-–]+', '', t)
        t = re.sub(r'[\s,;:\-–]+$', '', t).strip()
        return t or original

    def _v2_render_needs_you_block(self) -> str:
        """Pinned 'Needs you' block: standing open decisions (RSVPs, forms,
        permission slips, deadlines) read from the DB so they persist across
        days until handled — closing the orphan gap where an un-acted RSVP
        silently stopped rendering once it left a run's parse.

        Gated by self._needs_you_enabled. Reuses _v2_render_action_row for
        per-item styling + affordances. Returns '' when nothing is open."""
        if not (self.db and self.user_id):
            return ''
        try:
            rows = self.db.get_open_decisions(self.user_id)
        except Exception as e:
            print(f"[Needs you] get_open_decisions failed: {e}")
            return ''
        if not rows:
            return ''
        item_html = []
        for r in rows:
            action_dict = {
                'child': r.get('child_name') or 'Family',
                'task': r.get('task') or '',
                'deadline': r.get('deadline') or '',
                'gmail_id': r.get('source_email_id') or '',
                '_action_id': r.get('item_id') or '',
            }
            try:
                row_html = self._v2_render_action_row(action_dict)
                if row_html:
                    item_html.append(row_html)
            except Exception as e:
                print(f"[Needs you] row render failed: {e}")
        if not item_html:
            return ''
        return (
            self._v2_eyebrow('Needs you')
            + '<table role="presentation" cellpadding="0" cellspacing="0" '
              'border="0" style="width:100%;border-collapse:collapse;">'
            + ''.join(item_html)
            + '</table>'
        )

    def _v2_overflow_link(self, count: int) -> str:
        """Overflow signpost for the count-caps (rest_actions / undated /
        coming-up). Retired to '' on 2026-06-05, which left the count-caps
        silently dropping their trimmed tail with NO signpost — while the byte
        ladder kept its own honest '+N more ... See your full week' signpost
        (shipped since 2026-06-11). The count-caps never caught up. Task #4
        closes that gap behind CAP_PRIORITY_ENABLED (default-OFF): a POSITIVE
        overflow count re-emits the SAME markup the byte ladder's tier-3
        signpost ships (one surface, /history). This is NOT reviving the
        retired-link debate — it is bringing the count-caps to parity with the
        signpost the byte ladder already ships.

        Zero/negative count is always '' (nothing was cut → no signpost). Flag
        OFF is always '' too (byte-identical to the 2026-06-05 retire). Fail-open
        to ''."""
        try:
            if count <= 0:
                return ''
            if not self._cap_priority_on():
                return ''
            return (
                '<div style="font-family:Nunito,sans-serif;font-size:13px;'
                'font-weight:600;color:#8a8a94;margin:12px 0 4px 0;">'
                f'+{count} more this week. '
                f'<a href="{self.base_url}/history" '
                'style="color:#4A7AE5;font-weight:700;text-decoration:none;">'
                'See your full week</a></div>'
            )
        except Exception:
            return ''

    def _v2_render_event_row(self, event_dict: Dict) -> str:
        # child OR child_name (parity with the action row + pill resolver): a
        # known kid stored only in child_name must not read as 'Family'.
        kid = event_dict.get('child') or event_dict.get('child_name') or 'Family'
        # Strip a redundant kid-name prefix from the title at render
        # time so e.g. "Lucie -- Pre-K Welcome" becomes "Pre-K Welcome"
        # (the kid pill already attributes ownership). Render-layer only
        # so the parser output remains untouched for /k/<name> + recap.
        raw_title = (event_dict.get('title') or '').strip()
        title = self._v2_strip_kid_prefix(raw_title, kid)
        # Also strip a trailing date phrase. Same call the action row
        # already uses (digest_sender.py:3127). Without this, Coming Up
        # rows like "Give cards this Friday" render with the redundant
        # date qualifier baked into the title even though the row's
        # eyebrow already shows the date. Alix's 2026-05-29 digest had
        # "Give cards this Friday: Friday, May 29" in Coming Up. The
        # strip is end-anchored and guarded against grammar-breaking
        # cases (RSVP by Tuesday stays intact).
        title = self._v2_strip_trailing_date(title)
        title = self._v2_sanitize_title(title)
        # Stale relative day-words rewritten to agree with the render date
        # (defect 1, 2026-06-12 spot-check) — same chokepoint as action rows.
        title = self._v2_resolve_relative_daywords(
            title, event_dict.get('date') or '')
        # Party-first RSVP promotion (2026-06-11 founder feedback): an EVENT
        # row whose title is an imperative RSVP nag naming an honoree party
        # ("RSVP for Daniel's 4th Birthday Party if you haven't done so yet")
        # must LEAD with the party itself. The display title becomes the
        # party phrase; time+location lead the subtitle (built below, once
        # time_label exists); the nag survives as a nested sub-line so it's
        # never lost. EVENT rows only — a standalone RSVP TO-DO renders via
        # _v2_render_action_row and keeps its task phrasing. Render-only and
        # fail-open; pure helpers live in logistics_grouping.
        _rsvp_promoted = False
        _rsvp_location = ''
        try:
            import logistics_grouping as _lg_rsvp
            _party_title = _lg_rsvp.rsvp_promoted_party_title(title)
            if _party_title:
                title = _party_title
                _rsvp_promoted = True
                _desc_for_loc = event_dict.get('description')
                _rsvp_location = _lg_rsvp.party_location(
                    event_dict.get('location'),
                    _desc_for_loc if isinstance(_desc_for_loc, str) else '')
        except Exception as _rsvp_e:
            print(f"[v2 rsvp-promote] skipped (non-fatal): {_rsvp_e}")
        # CHANGE 1 (PROGRAM_PREFIX_ENABLED): single program-name prefix at the
        # END of the title pipeline. Subsumes the legacy camp + promo prefix
        # helpers — when the flag is OFF this call reproduces them exactly
        # (off_passthrough=False), so the rollback is byte-identical here.
        title = self._v2_prefix_program(
            title, raw_title, event_dict, kid=kid, off_passthrough=False)
        # CLASS 4 (GENERIC_TITLE_ORG, default OFF): a GENERIC status title
        # ('Lesson cancelled') gets the sender/subject org forced in EVEN with a
        # kid pill, since _v2_prefix_program skips kid-specific rows. Runs after
        # it so a specific title already prefixed is left alone. Flag OFF -> no-op.
        if _generic_title_org_enabled():
            title = self._v2_generic_title_org_prefix(title, event_dict, kid=kid)
        date_iso = (event_dict.get('date') or '')[:10]
        full_date = event_dict.get('date') or ''
        all_day = bool(event_dict.get('all_day', False))

        time_label = ''
        if not all_day and len(full_date) > 10 and ':' in full_date:
            try:
                dt = datetime.strptime(full_date[:16], '%Y-%m-%d %H:%M')
                time_label = dt.strftime('%-I:%M %p').lower().replace(':00', '')
            except Exception:
                pass

        date_label = self._v2_format_date(date_iso)
        # IN-PROGRESS multi-day range (founder digest 2026-06-12, twice):
        # the 2843030 change correctly buckets a range whose start has
        # passed but whose end_date hasn't (Awards Week Jun 10-14, today
        # Jun 12) into Today — but this renderer kept the START-date
        # eyebrow, so a "WED, JUN 10" row sat under TODAY two days later.
        # Render the THROUGH eyebrow instead (matches the new engine's
        # radar_brief treatment) and drop the start-day clock time — it
        # belongs to a day that already passed. Fail-open.
        try:
            _ip_end = str(event_dict.get('end_date') or '')[:10]
            _ip_today = self._v2_now_local().strftime('%Y-%m-%d')
            if date_iso and _ip_end and date_iso < _ip_today <= _ip_end:
                _ip_end_dt = datetime.strptime(_ip_end, '%Y-%m-%d')
                date_label = f"Through {_ip_end_dt.strftime('%b %-d')}"
                time_label = ''
        except Exception as _ip_e:
            print(f"[v2 through-eyebrow] skipped (non-fatal): {_ip_e}")
        # Bug 2 — detect synthetic cluster rows EARLY so we can avoid
        # leaking the internal comma-joined kid string ("Emmie,Myla")
        # into the gcal payload below. Cluster events get child_name=
        # None on the calendar add, which surfaces as a family-level
        # cal entry — accurate for a multi-kid same-household event.
        is_cluster = bool(event_dict.get('_cluster_member_count') and
                          int(event_dict.get('_cluster_member_count') or 0) > 1)
        cal_url = ''
        try:
            cal_kid = None if is_cluster else (
                kid if kid not in ('Family', '', 'Unknown') else None
            )
            cal_url = _gcal_url(
                title=title,
                start=full_date,
                end=event_dict.get('end_date'),
                description=event_dict.get('description', ''),
                all_day=all_day,
                child_name=cal_kid,
            )
        except Exception as e:
            print(f"[v2] gcal URL error for {title!r}: {e}")
        # Fallback (2026-06-10 QA defect 4): the full build above can fail on
        # a malformed optional field, which used to silently drop the
        # + Calendar button from just this row. Retry with the minimum the
        # URL actually needs — title + date — before giving up, and leave a
        # greppable trace if the affordance is genuinely lost.
        if not cal_url:
            try:
                cal_url = _gcal_url(title=str(title or 'Event'),
                                    start=str(full_date or date_iso or ''),
                                    all_day=True)
            except Exception as e2:
                print(f"[v2 affordance-drop] +Calendar missing for "
                      f"{str(title)[:60]!r} date={date_iso!r}: {e2}")

        gmail_id = event_dict.get('gmail_id', '')
        source_url = self._v2_source_url(gmail_id)
        # Bug 2 — event clustering. When the event is a synthetic
        # canonical row produced by _v2_apply_event_clustering,
        # _cluster_member_count > 1 means we collapsed N source emails
        # about the same happening into one row. Append a small badge
        # below the time so the parent sees the merge happened (calm
        # confirmation, not loud) and the kid pills above already show
        # the multi-kid union. Step 3 will wire Dismiss to propagate
        # across all member event_ids; step 2 leaves Dismiss operating
        # on the canonical row only (logged as a known limitation).
        cluster_count = int(event_dict.get('_cluster_member_count') or 0)
        cluster_badge_html = ''
        if cluster_count > 1:
            # Cap the displayed count at 9. If the clustering algorithm
            # ever degenerates and groups 40+ events together, "from 47
            # source emails" is a UX cliff that would scream bug at the
            # parent before we'd catch it in telemetry. 9+ is a quiet
            # ceiling that still tells the truth.
            badge_count_label = (
                str(cluster_count) if cluster_count <= 9 else '9+'
            )
            # Fold markers (2026-06-12): the badge carries the cluster's
            # data-dn-fold tokens so the safety gate's unfolded_source check
            # (and the render probe) can SEE that this same-source same-day
            # pile rendered compacted. Email clients ignore data attributes.
            _cl_markers = event_dict.get('_fold_markers') or []
            _cl_fold_attr = ''
            if _cl_markers:
                _cl_fold_attr = (' data-dn-fold="'
                                 + _esc(' '.join(str(m) for m in _cl_markers))
                                 + '"')
            cluster_badge_html = (
                f'<div{_cl_fold_attr} style="color:#8a8a94;font-family:Nunito,sans-serif;'
                f'font-size:11px;font-weight:600;margin-top:4px;'
                f'letter-spacing:0.2px;">'
                f'from {badge_count_label} source emails</div>'
            )

        # Bug 1 v2 — nested bring items. _v2_attach_brings_to_events
        # pre-render appended any "Bring: ..." actions that cover this
        # event to event_dict['_attached_brings'] (list of raw item
        # texts, no prefix). Render them as a tinted subtitle row
        # beneath the event title so the parent sees what to pack
        # without the bring rendering as a sibling card. Multiple
        # brings get joined into ONE row with " · " separator — most
        # cases have 1-2 brings per event and this keeps the row tight.
        attached_brings_html = ''
        attached_brings = event_dict.get('_attached_brings') or []
        if attached_brings:
            # Two-stage de-dupe to handle the realistic case where 3
            # P+T emails about the same picnic each surface a slightly
            # different version of the bring text ("blanket/mat",
            # "Blanket/mat and snacks", "Blanket/mat and snacks for the
            # picnic"). Stage 1: exact-lowercase dedupe. Stage 2:
            # subset collapse — drop any entry whose lowercased form
            # is a substring of a longer kept entry. Result: keep the
            # longest, most informative version. Cheap O(n^2) on n=1-5.
            stage1_seen: set = set()
            stage1: list = []
            for item in attached_brings:
                cleaned = (item or '').strip()
                if not cleaned:
                    continue
                key = cleaned.lower()
                if key in stage1_seen:
                    continue
                stage1_seen.add(key)
                stage1.append(cleaned)

            ordered_brings: list = []
            for candidate in stage1:
                cand_low = candidate.lower()
                # Skip if some other entry already kept is a SUPERSTRING
                # of this candidate (the longer form covers it).
                if any(
                    cand_low in other.lower() and cand_low != other.lower()
                    for other in stage1
                    if other != candidate
                ):
                    continue
                ordered_brings.append(candidate)

            if ordered_brings:
                joined = ' &middot; '.join(_esc(b) for b in ordered_brings)
                attached_brings_html = (
                    f'<div style="color:#4A7AE5;font-family:Nunito,sans-serif;'
                    f'font-size:12px;font-weight:700;margin-top:4px;">'
                    f'<span style="color:#8a8a94;font-weight:600;">Bring:</span> '
                    f'{joined}</div>'
                )

        # Folded camp logistics (2026-06-05). event_consolidation merges a camp
        # first-day's bus/packing facets into one survivor and exposes their lines
        # in `_folded_lines`. Render them as a tinted sub-line so the pickup time /
        # packing list stay VISIBLE (the why-subtitle only shows one sentence, so
        # the folded lines in the description alone would be invisible).
        folded_lines_html = ''
        _fl_clean: list = []
        _fl_suffix = ''
        _folded_lines = event_dict.get('_folded_lines') or []
        if _folded_lines:
            _seen_fl: set = set()
            try:
                from title_utils import strip_calendar_boilerplate as _scb_fl
            except Exception:
                _scb_fl = lambda x: x
            for _ln in _folded_lines:
                # Defect 6: calendar-invite chrome never ships as a folded line.
                _t = _scb_fl((_ln or '').strip()).strip()
                if not _t or _t.lower() in _seen_fl:
                    continue
                _seen_fl.add(_t.lower())
                _fl_clean.append(_t)
            # Tier-4 COMPACT mode: keep the FIRST folded logistics line,
            # signpost the rest behind the row's See email link.
            _fl_suffix = ''
            if getattr(self, '_v2_compact_mode', False) and len(_fl_clean) > 1:
                _fl_suffix = self._v2_compact_more_suffix(len(_fl_clean) - 1)
                _fl_clean = _fl_clean[:1]
            # The folded-lines HTML is assembled AFTER the why-subtitle is
            # computed (below), so a sentence already shown in the why-subtitle
            # can be stripped from these lines — a CROSS-FIELD repeat kill. See
            # the assembly block after why_subtitle_html.

        # B-7/B-8: nested linked actions. _v2_attach_linked_actions_to_events
        # populates _attached_actions when the parser emitted an action
        # whose related_event_title matches this event's title. Render
        # them as a tinted subtitle row beneath the title (parallel to
        # the brings row). Format: "To do: <task> by <deadline>".
        attached_actions_html = self._v2_attached_actions_html(event_dict)

        # Cross-bin honoree fold (2026-06-11): when this row is the party
        # PARENT, render (a) the location/time subtitle set by the title
        # promotion ("The Dalton School - PE Center · 10:30am-12pm") and
        # (b) every folded member as a full-text sub-line with its own
        # signed links. The why-subtitle is suppressed on a promoted row —
        # the promoted title came FROM the description, so the why would
        # just restate it.
        honoree_subtitle_html = ''
        _hsub = (event_dict.get('_honoree_subtitle') or '').strip()
        if _hsub:
            honoree_subtitle_html = (
                f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
                f'line-height:1.45;color:#6b6b73;font-weight:600;'
                f'margin:5px 0 0 0;">{_esc(_soften_dashes(_hsub))}</div>'
            )
        # RSVP-promoted party row: the subtitle leads with time + location
        # ("2 pm at Little Shop of Crafts"). The time moves INTO the subtitle
        # so it doesn't render twice (time_html below keys off time_label).
        if _rsvp_promoted and _rsvp_location and not honoree_subtitle_html:
            _rsvp_sub = (f'{time_label} at {_rsvp_location}' if time_label
                         else f'at {_rsvp_location}')
            honoree_subtitle_html = (
                f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
                f'line-height:1.45;color:#6b6b73;font-weight:600;'
                f'margin:5px 0 0 0;">{_esc(_soften_dashes(_rsvp_sub))}</div>'
            )
            time_label = ''
        fold_sublines_html = self._v2_sublines_html(event_dict)
        # Defect 6 (b): texts already rendering as sub-lines on this row —
        # the why/description line dedups against them (sub-line wins, it
        # carries affordances).
        _subline_texts = [
            ((sl.get('text') if isinstance(sl, dict) else sl) or '')
            for sl in (event_dict.get('_sublines') or [])
        ]
        if _rsvp_promoted:
            try:
                _subline_texts.append(_lg_rsvp.RSVP_NAG_TEXT)
            except Exception:
                pass
        why_subtitle_html = (
            '' if (event_dict.get('_honoree_promoted') or _rsvp_promoted
                   or getattr(self, '_render_variant', 'prod') == 'old'
                   # Tier-4 COMPACT mode: the why/description line is the
                   # droppable detail tier — the source email is one tap
                   # away via See email.
                   or getattr(self, '_v2_compact_mode', False))
            else self._v2_why_subtitle(
                event_dict, suppress_texts=_subline_texts,
                send_date_str=self._v2_now_local().strftime('%Y-%m-%d')))
        # CROSS-FIELD dedup (2026-07-08 spot check, PURE-ADDITIVE): a folded
        # description line can restate a sentence already shown in the why-
        # subtitle. anne.s.bruder's audiology row rendered "Bring necessary
        # documents..." in the why AND again inside the folded location block,
        # differing only by "updates"/"updated info" — a NEAR repeat, so the
        # within-field exact dedup couldn't see it and the two fields were never
        # compared. Strip from each folded line any sentence >=0.9 token-overlap
        # with a sentence already in the why-subtitle. Only removes text shown
        # elsewhere on THIS row, so nothing is lost. Fail-open.
        if _fl_clean and why_subtitle_html:
            try:
                from description_hygiene import suppress_sentences_present_in
                _why_plain = re.sub(r'<[^>]+>', ' ', why_subtitle_html)
                _why_plain = _unescape_entities(
                    re.sub(r'\s+', ' ', _why_plain)).strip()
                if _why_plain:
                    _deduped = []
                    for _ln in _fl_clean:
                        _new = suppress_sentences_present_in(_ln, [_why_plain])
                        if (_new or '').strip():
                            _deduped.append(_new)
                    _fl_clean = _deduped
            except Exception:
                pass  # fail-open: keep the folded lines as-is
        if _fl_clean:
            _joined_fl = '<br>'.join(_esc(_ln) for _ln in _fl_clean)
            folded_lines_html = (
                f'<div style="font-family:Nunito,sans-serif;font-size:12px;'
                f'line-height:1.5;color:#6b6b73;font-weight:600;margin-top:4px;">'
                f'{_joined_fl}</div>'
                f'{_fl_suffix}'
            )
        # RSVP-promoted party row: the demoted nag renders as a sub-line so
        # the chore is secondary but never lost.
        if _rsvp_promoted:
            fold_sublines_html += (
                f'<div style="margin-top:8px;">'
                f'<div style="font-family:Nunito,sans-serif;font-size:14px;'
                f'line-height:1.5;color:#5a5a64;margin:5px 0 0 2px;">'
                f'&middot;&nbsp;{_esc(_lg_rsvp.RSVP_NAG_TEXT)}</div></div>'
            )
        # Time string placement depends on title length. With time inline
        # (`Title · 7 pm`), long titles wrap awkwardly because the time
        # eats horizontal space — "Pre-K Rooftop Welcome · 5:30 pm" had
        # "Welcome · 5:30 pm" orphaned to line 2 in iOS Gmail. For titles
        # 20+ chars, drop the time onto its own line below the title so
        # the title gets full available width and wraps where it wants
        # (or fits on one line for medium titles like 21-30 chars).
        # Short titles (<20 chars) keep the inline middot rhythm.
        TITLE_INLINE_TIME_MAX = 20
        if time_label and len(title) >= TITLE_INLINE_TIME_MAX:
            time_html = (
                f'<div style="color:#8a8a94;font-family:Nunito,sans-serif;'
                f'font-size:13px;font-weight:600;margin-top:4px;">'
                f'{_esc(time_label)}</div>'
            )
        elif time_label:
            time_html = (
                f'<span style="color:#8a8a94;font-family:Nunito,sans-serif;'
                f'font-size:13px;font-weight:600;white-space:nowrap;margin-left:4px;">'
                f'&middot; {_esc(time_label)}</span>'
            )
        else:
            time_html = ''

        # Primary tier (blue 700, 11px): + Calendar, Edit, Dismiss, assignee chip.
        # Secondary tier (mute 600, 10px): See email.
        # Within-tier separator: small middot, ~12px gap. Between-tier
        # gap: 18px transparent spacer (the only legal wrap point on the line).
        primary_links = []
        secondary_links = []

        # Resolve event_id first. Edit, Dismiss, and Who's got it? all
        # need it; without an id their links can't be signed and the
        # affordance silently drops. Fallback path covers Family /
        # freshly-parsed events that didn't get an id attached upstream.
        event_id = event_dict.get('id') or event_dict.get('_event_id') or event_dict.get('event_id') or ''
        if not event_id and self.db and self.user_id:
            try:
                event_id = self.db.find_pending_event_id(
                    self.user_id, title, date_iso
                ) or ''
            except Exception as e:
                print(f"[v2] event_id fallback lookup failed: {e}")

        if cal_url:
            # embed_dest=False: ship a SHORT tracked link and let /track rebuild the
            # (long) Google Calendar URL server-side from the event id. Saves ~700
            # chars per +Calendar link x every event row. Falls back to the inline
            # cal_url only when we have no event_id to rebuild from.
            tracked_cal = signed_track_url(
                self.base_url, self.user_id, 'event', event_id,
                'add_to_calendar', cal_url, source='digest', embed_dest=False,
            ) if event_id else cal_url
            primary_links.append(
                f'<a href="{tracked_cal}" style="font-family:Nunito,sans-serif;'
                f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
                f'letter-spacing:0.3px;">+ Calendar</a>'
            )

        if event_id and self._fix_it_enabled:
            try:
                fix_url = signed_fix_url(self.base_url, self.user_id, 'event', event_id)
                if fix_url:
                    tracked_fix = signed_track_url(
                        self.base_url, self.user_id, 'event', event_id,
                        'edit', fix_url, source='digest',
                    )
                    primary_links.append(
                        f'<a href="{tracked_fix}" style="font-family:Nunito,sans-serif;'
                        f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
                        f'letter-spacing:0.3px;">Edit</a>'
                    )
            except Exception as e:
                print(f"[Edit] event row render failed for {event_id}: {e}")

        if event_id and self._dismiss_enabled() and self._dismiss_eligible(event_dict):
            try:
                # Bug 2 step 3 — cluster dismiss propagation. When this
                # is a synthetic cluster row, pass the OTHER member
                # event_ids (everything except the canonical) so the
                # dismiss handler propagates across all rows in the
                # cluster. The signed token binds the also-list so a
                # leaked link can't be tampered to dismiss arbitrary
                # other events. Non-cluster rows pass also=None and
                # hit the legacy single-event path byte-for-byte.
                also_ids = None
                if is_cluster:
                    member_ids = event_dict.get('_cluster_member_event_ids') or []
                    also_ids = [eid for eid in member_ids if eid and eid != event_id]
                dismiss_url = signed_dismiss_url(
                    self.base_url, self.user_id, event_id,
                    also_event_ids=also_ids,
                )
                if dismiss_url:
                    tracked_dismiss = signed_track_url(
                        self.base_url, self.user_id, 'event', event_id,
                        'dismiss', dismiss_url, source='digest',
                    )
                    primary_links.append(
                        f'<a href="{tracked_dismiss}" style="font-family:Nunito,sans-serif;'
                        f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
                        f'letter-spacing:0.3px;">Dismiss</a>'
                    )
            except Exception as e:
                print(f"[Smart Dismiss] render failed for event {event_id}: {e}")

        if event_id:
            try:
                existing = self.db.get_item_assignment(self.user_id, 'event', event_id) if self.db and self.user_id else None
                assign_link = self._v2_render_assignment_block('event', event_id, existing, inline=True)
                if assign_link:
                    primary_links.append(assign_link)
            except Exception as e:
                print(f"[v2 OnDeck] event row assignment render failed: {e}")

        if source_url:
            tracked_src = signed_track_url(
                self.base_url, self.user_id, 'event', event_id,
                'see_email', source_url, source='digest',
            ) if event_id else source_url
            secondary_links.append(
                f'<a href="{tracked_src}" style="font-family:Nunito,sans-serif;'
                f'font-size:10px;font-weight:600;color:#8a8a94;text-decoration:none;'
                f'letter-spacing:0.3px;">See email</a>'
            )

        sep = (
            '<span style="color:#C9C2B5;font-family:Nunito,sans-serif;'
            'font-size:11px;margin:0 6px;">&middot;</span>'
        )
        tier_gap = '<span style="display:inline-block;width:18px;"></span>'

        # Tier-5 HARD-FIT: drop the inline primary affordance cluster
        # (+ Calendar/Edit/Dismiss/Who's-got-it), keep ONLY the single signed
        # See email link. This is the ~3KB/row byte hog that floors compact
        # mode; the dropped actions remain reachable from the dashboard. Only
        # fires when the digest is already catastrophic (tier 4 still >
        # Gmail clip).
        if getattr(self, '_v2_hard_fit_mode', False):
            primary_links = []
        affordance_parts = []
        if primary_links:
            affordance_parts.append(
                '<span style="white-space:nowrap;">'
                + sep.join(primary_links)
                + '</span>'
            )
        if secondary_links:
            if affordance_parts:
                affordance_parts.append(tier_gap)
            affordance_parts.append(
                '<span style="white-space:nowrap;">'
                + sep.join(secondary_links)
                + '</span>'
            )
        affordances_html = ''.join(affordance_parts)

        # ============ Row layout ============
        # Single-column always. Date renders as an eyebrow div above
        # the title for every viewport — iOS Gmail / Apple Mail /
        # desktop / Outlook all render identically. The earlier
        # two-column desktop pattern with @media collapsing TDs to
        # block did NOT fire reliably in Gmail iOS (display:none on
        # a <td> is not consistently honored by table-rendering
        # engines). Trade-off accepted: minor desktop-aesthetic loss
        # for full mobile-render reliability across clients.
        # Sender-cluster grouping retired 2026-06-05 (founder: "No one will click
        # on that, we need to retire it"). The "+N more like this -> See all" line
        # is gone; the upstream grouping pass in main.py that set _group_more_count
        # and DROPPED the run is also removed, so those events now just show (bounded
        # by time-distance clipping). Always '' even if a stale tag survives.
        group_more_html = ''
        # CHANGE 2 (BLANK_ATTRIBUTION_ENABLED): resolve the pill AFTER CHANGE 1
        # has finalized the title. None -> render no pill. Flag OFF -> returns
        # `child or 'Family'`, byte-identical to the prior `_v2_kid_pill(kid)`.
        # CHANGE 2b (UNKNOWN_PILLLESS_ENFORCED) may rewrite `title` with a forced
        # org prefix; the returned title is `title` unchanged when 2b is OFF.
        _pill, title = self._v2_resolve_pill(event_dict, title)
        _pill_html = self._v2_kid_pill(_pill) if _pill else ''
        return (
            f'<tr{self._v2_src_day_tag(event_dict, "event")}>'
            f'<td style="padding:18px 0;border-bottom:1px solid #E4DCD0;'
            f'vertical-align:top;">'
            f'{self._v2_date_eyebrow(date_label)}'
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
            f'line-height:1.4;color:#1a1a1f;font-weight:400;letter-spacing:-0.1px;">'
            f'{_pill_html}{_esc(title)}{time_html}</div>'
            f'{honoree_subtitle_html}'
            f'{why_subtitle_html}'
            f'{folded_lines_html}'
            f'{attached_brings_html}'
            f'{attached_actions_html}'
            f'{fold_sublines_html}'
            f'{cluster_badge_html}'
            f'{group_more_html}'
            f'<div style="margin-top:10px;">{affordances_html}</div></td></tr>'
        )

    def _v2_partition_low_confidence(self, *lists):
        """Pull items with low_confidence == True out of each list and
        return (cleaned_lists..., flagged_items). Items move from their
        original section into the 'Flagged for you to confirm' bucket
        rendered at the bottom of the digest.

        Validators set low_confidence when they had to override (e.g.
        weekday-sanity moved a date, activity-routing was ambiguous,
        user-name guard fired). Surfacing those rows separately gives
        the parent a clear "we second-guessed this — please verify"
        affordance instead of dropping them silently or showing them as
        if they were confident.
        """
        flagged = []
        cleaned = []
        for lst in lists:
            keep = []
            for it in (lst or []):
                if it.get('low_confidence'):
                    flagged.append(it)
                else:
                    keep.append(it)
            cleaned.append(keep)
        return (*cleaned, flagged)

    def _v2_render_flagged_block(self, flagged_items: list) -> str:
        """Render the 'Flagged for you to confirm' bucket. Empty string
        when nothing's flagged. Each row shows the title, what was
        adjusted, and a Source email link so the parent can verify
        against the source in one tap."""
        if not flagged_items:
            return ''

        REASON_TEXT = {
            'weekday_sanity': 'Day of week didn\'t match the email — we adjusted the date.',
            'activity_ambiguous': 'Could be more than one kid — we left it as Family.',
            'user_name_guard': 'Was attributed to you (the parent) — we left it as Family.',
            'school_promotion': 'Routed by school name.',
            'title_name': 'Routed by name in the title.',
            'activity': 'Routed by activity match.',
        }

        rows = []
        for it in flagged_items:
            title = (it.get('title') or it.get('task') or it.get('item')
                     or it.get('change') or '').strip()
            if not title:
                continue
            kid = (it.get('child') or it.get('child_name') or 'Family').strip() or 'Family'
            date_raw = (it.get('date') or it.get('start_time') or it.get('deadline') or '')
            date_lbl = ''
            if date_raw:
                try:
                    date_lbl = self._v2_format_date(date_raw)
                except Exception:
                    date_lbl = date_raw[:10]
            reason_key = it.get('_routing_source') or ''
            reason = REASON_TEXT.get(reason_key, 'We adjusted this.')
            gmail_id = it.get('gmail_id') or it.get('source_email_id') or ''
            source_url = self._v2_source_url(gmail_id) if gmail_id else ''
            source_link = (
                f' &middot; <a href="{source_url}" '
                f'style="color:#4A7AE5;text-decoration:none;font-weight:700;">'
                f'See email</a>'
            ) if source_url else ''
            rows.append(
                f'<tr><td style="padding:10px 0;border-bottom:1px solid #E4DCD0;">'
                f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:15px;'
                f'line-height:1.4;color:#1A1A1F;">{self._v2_kid_pill(kid)} '
                f'&nbsp;{_esc(title)}'
                + (f'<span style="color:#8A8A94;font-size:13px;font-family:Nunito,sans-serif;'
                   f'font-weight:600;margin-left:8px;">{_esc(date_lbl)}</span>'
                   if date_lbl else '')
                + f'</div>'
                f'<div style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
                f'font-size:13px;color:#4A4A52;margin-top:4px;">{_esc(reason)}{source_link}</div>'
                f'</td></tr>'
            )

        if not rows:
            return ''
        return (
            f'<div style="margin:32px 0 8px 0;background:#FFFFFF;border:1px solid #E4DCD0;'
            f'border-left:3px solid #C58B2A;border-radius:0 12px 12px 0;padding:16px 20px;">'
            f'<div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;'
            f'color:#C58B2A;letter-spacing:2px;text-transform:uppercase;margin:0 0 6px 0;">'
            f'Flagged for you to confirm</div>'
            f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:14px;line-height:1.55;'
            f'color:#4A4A52;margin:0 0 8px 0;">A few items where we made a judgment call. '
            f'Tap the source link if any look wrong.</p>'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;border-collapse:collapse;">{"".join(rows)}</table>'
            f'</div>'
        )

    def _v2_render_hidden_items_block(self, hidden_items: dict) -> str:
        """B-10: collapsed 'Hidden' footer.

        hidden_items is the dict returned by
        database.get_hidden_items_for_user_since:
          {'events': [...], 'actions': [...]}

        Renders a single muted summary line with the COUNT of items the
        filters hid this cycle plus a 'Review' link to the signed
        /digest/hidden page, where each item can be added back one-tap.

        Collapsed on 2026-06-04 (founder call) so the digest body stays
        clean while keeping the recovery path intact. Deleting the section
        outright would strand any wrongly-hidden real item with no way back
        — that breaks the 'never silently drop a real item' bar. The count
        is the transparency signal; the link is the recovery. Sits at the
        very end of the body, after the General School / Schoolwide blocks.

        Empty dict / no hidden items -> empty string (no section at all).
        """
        events = (hidden_items or {}).get('events') or []
        actions = (hidden_items or {}).get('actions') or []

        # Count only renderable rows (valid id + non-empty title/task),
        # mirroring the review page's row guards so the headline number
        # matches exactly what the user sees when they click through.
        n = 0
        for ev in events:
            if (ev.get('event_id') or ev.get('_event_id')) and (ev.get('title') or '').strip():
                n += 1
        for ac in actions:
            if (ac.get('item_id') or ac.get('_action_id')) and (ac.get('task') or '').strip():
                n += 1
        if n <= 0:
            return ''

        review_url = (
            signed_hidden_review_url(self.base_url, self.user_id)
            or f'{self.base_url}/digest/hidden'
        )
        noun = 'item' if n == 1 else 'items'
        return (
            f'<div style="margin:28px 0 8px 0;">'
            f'<p style="font-family:Nunito,sans-serif;font-size:13px;line-height:1.55;'
            f'color:#8A8A94;margin:0;">'
            f'We hid {n} {noun} we didn\'t think belonged in your digest. '
            f'<a href="{review_url}" style="color:#4A7AE5;text-decoration:none;'
            f'font-weight:700;">Review →</a>'
            f'</p></div>'
        )

    def _v2_render_time_dedup_one_off(self, items: list,
                                        date_field: str = 'date') -> list:
        """Render-time companion to claude_parser._dedupe_one_off_events_across_emails.

        The parser-level dedup runs only on items extracted in a single
        batch. Items already sitting in pending_events from prior
        digests are never re-deduped by the parser — so two
        parent-teacher-conference rows from two different newsletters
        for the same kid + same date persist forever. This pass uses
        the same one-off-pattern signatures (parent-teacher conference,
        end-of-year party, last-day-of-school, etc.) and collapses
        any pair that hits a signature with same (kid, date).

        Operates on whatever date field the items use — 'date' for
        parsed events, 'start_time' for pending_events rows.
        """
        if not items:
            return items
        import re

        def normalize(title):
            t = (title or '').strip().lower()
            t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
            t = re.sub(r"['']s\b", '', t)
            t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
            t = re.sub(r'[^\w\s]', ' ', t)
            t = re.sub(r'\s+', ' ', t).strip()
            return t

        one_off_patterns = (
            'birthday party', 'bday party', 'birthday', 'bday',
            'parent teacher conference', 'parent-teacher conference',
            'parent guardian teacher', 'guardian-teacher',
            'parent teacher conferences', 'parent-teacher conferences',
            'end of year party', 'last day of school',
            'graduation party', 'recital',
        )
        def is_one_off(norm_title):
            return any(p in norm_title for p in one_off_patterns)

        kept = []
        for it in items:
            d = (it.get(date_field) or '')[:10]
            kid = (it.get('child') or it.get('child_name') or 'Family').strip().lower()
            norm = normalize(it.get('title') or '')
            if not is_one_off(norm):
                kept.append(it)
                continue
            replaced = False
            for i, prev in enumerate(kept):
                p_d = (prev.get(date_field) or '')[:10]
                p_kid = (prev.get('child') or prev.get('child_name') or 'Family').strip().lower()
                p_norm = normalize(prev.get('title') or '')
                if d == p_d and kid == p_kid and is_one_off(p_norm):
                    # Same kid + same date + both one-off → collapse.
                    # Keep the row with the longer description (more
                    # detail) or longer title as a tiebreak.
                    prev_detail = len((prev.get('description') or '')) * 10 + len((prev.get('title') or ''))
                    new_detail = len((it.get('description') or '')) * 10 + len((it.get('title') or ''))
                    if new_detail > prev_detail:
                        kept[i] = it
                    replaced = True
                    break
            if not replaced:
                kept.append(it)
        return kept

    def _v2_render_time_route(self, items: list) -> list:
        """Re-route an event/action list at render time using the same
        title-name + school-promotion logic the parser applies to fresh
        extractions. Necessary because items pulled from `pending_events`
        for "Coming up" / "Looking ahead" sections may have been stored
        with stale child_name attributions BEFORE the parser-level
        validators existed. Without this pass, those rows render forever
        as "Family" even when the title literally says "Lucie -- ...".

        Idempotent: items already correctly attributed pass through
        unchanged. Safe to run repeatedly.
        """
        if not items or not self.user_id or not self.db:
            return items
        try:
            children = self.db.get_user_children(self.user_id) or []
        except Exception:
            return items
        kid_names = [(c.get('name') or '').strip() for c in children if c.get('name')]
        if not kid_names:
            return items
        registered_lower = {n.lower() for n in kid_names}

        # Build per-kid school tokens (mirrors the parser's algorithm)
        kid_schools = {}
        for c in children:
            name = (c.get('name') or '').strip()
            school = (c.get('school') or '').strip()
            if name and school:
                kid_schools[name] = school

        # Per-kid grade map (ORIGINAL-CASE key — `chosen` below is original-case).
        # current_grade (Settings UI) first, then legacy `grade` INTEGER — same
        # precedence as claude_parser. Powers the render-time grade gate (Area 3)
        # so a grade-named event only pills kids actually in that grade.
        kid_grades_oc = {}
        for c in children:
            _nm = (c.get('name') or '').strip()
            if not _nm:
                continue
            _g = (c.get('current_grade') or '').strip()
            if not _g and c.get('grade') not in (None, ''):
                _g = str(c.get('grade')).strip()
            if _g:
                kid_grades_oc[_nm] = _g

        def school_tokens(school_name: str) -> set:
            tokens = set()
            words = [w.strip().lower() for w in school_name.replace('-', ' ').split()]
            for w in words:
                if w in ('school', 'academy', 'elementary', 'middle', 'high'):
                    continue
                if len(w) >= 4 or w.isdigit() or (len(w) >= 2 and any(ch.isdigit() for ch in w)):
                    tokens.add(w)
            significant = [w for w in words if w and w not in (
                'school', 'academy', 'elementary', 'middle', 'high', 'the', 'of', 'and'
            )]
            if len(significant) >= 2:
                acronym = ''.join(w[0] for w in significant if w)
                if len(acronym) >= 2:
                    tokens.add(acronym)
            if not tokens:
                whole = school_name.lower().strip()
                if whole:
                    tokens.add(whole)
            return tokens

        per_kid_tokens = {kid: school_tokens(s) for kid, s in kid_schools.items()}

        import re
        kid_word_patterns = {n: re.compile(r'\b' + re.escape(n.lower()) + r'\b')
                              for n in kid_names}

        from grade_utils import (
            _all_grades_in_title, _normalize_grade_token, _grade_token_level,
            title_school_level, _rising_grade_exception, _ALL_SCHOOL_KEEP,
        )

        def _kid_passes_grade_gate(kid_name, gate_title, description, allow_division=True):
            """True if this kid may keep a grade-named / division event. Fails
            OPEN when the kid's grade is unknown/unparseable (never drops a kid
            we can't judge). allow_division=False for free-text schedule_changes
            so an incidental 'MS lobby' / 'HS gym' token can't demote a kid."""
            raw = kid_grades_oc.get(kid_name)
            tok = _normalize_grade_token(raw) if raw else None
            if not tok:
                return True  # unknown/unparseable grade -> fail OPEN
            if gate_title and _ALL_SCHOOL_KEEP.search(gate_title):
                return True  # closures / all-division apply to every grade
            grades_named = _all_grades_in_title(gate_title)
            if grades_named:
                if tok in grades_named:
                    return True
                if _rising_grade_exception(gate_title, description, {tok}, grades_named):
                    return True
                return False
            if not allow_division:
                return True  # only EVENTS get division-gated (not free-text
                #              actions/brings/schedule_changes with stray MS/HS)
            lvl = title_school_level(gate_title)
            kid_lvl = _grade_token_level(tok)
            if lvl and kid_lvl and lvl != kid_lvl:
                # Rising/transition exception: keep a NEXT-division orientation/
                # welcome event for a kid one band below (incoming families),
                # mirroring the grade-named arm's rising exception.
                _order = {'lower': 0, 'middle': 1, 'high': 2}
                _rising = re.search(
                    r'\b(rising|incoming|welcome|orientation|new\s+famil|'
                    r'transition|moving\s+up|step\s*up)\b',
                    (gate_title + ' ' + (description or '')), re.IGNORECASE)
                if _rising and _order.get(kid_lvl, 9) + 1 == _order.get(lvl, -9):
                    return True
                return False
            return True

        for it in items:
            # Items from parsed_data use 'child', items from pending_events
            # rows use 'child_name'. Read whichever is present.
            current_raw = it.get('child') or it.get('child_name') or ''
            current = current_raw.strip().lower()
            if current and current not in ('family', 'unknown', ''):
                continue

            haystack_title = ' '.join([
                str(it.get('title') or ''),
                str(it.get('task') or ''),
                str(it.get('item') or ''),
                str(it.get('change') or ''),
            ]).lower()
            haystack_full = ' '.join([
                haystack_title,
                str(it.get('source_subject') or ''),
                str(it.get('source_subject_full') or ''),
                str(it.get('source_sender') or ''),
                str(it.get('description') or ''),
            ]).lower()

            chosen = None
            chosen_from_explicit_name = False
            # 1. Title-name routing (highest confidence)
            name_matches = [n for n, pat in kid_word_patterns.items()
                            if pat.search(haystack_title)]
            if len(name_matches) == 1:
                chosen = name_matches[0]
                chosen_from_explicit_name = True
            # 2. School promotion. Single match → that kid. Multiple
            # matches AND no specific kid named anywhere → tag ALL
            # the matching kids as comma-separated. This fixes the
            # multi-kid same-school problem (May 8 2026 — Neha's
            # Bodie + Lyla both at ECFS): a school-wide notice that
            # previously got tagged to just one kid (or fell to Family)
            # now produces an event the renderer can show with TWO
            # kid pills, one per affected kid. Renderer downstream
            # splits on comma.
            #
            # Guard against false positives — when only ONE kid is
            # named in the FULL haystack (subject + body + description),
            # the email is likely about that kid specifically (e.g.
            # "Bodie's class is hosting a fundraiser"). Keep them solo
            # even when both kids' schools match. Multi-kid tag is
            # reserved for emails with no single-kid signal anywhere.
            elif per_kid_tokens:
                school_matches = [
                    kid for kid, tokens in per_kid_tokens.items()
                    if any(t in haystack_full for t in tokens)
                ]
                if len(school_matches) == 1:
                    chosen = school_matches[0]
                elif len(school_matches) > 1:
                    full_name_matches = [
                        n for n, pat in kid_word_patterns.items()
                        if pat.search(haystack_full)
                    ]
                    if len(full_name_matches) == 1:
                        chosen = full_name_matches[0]
                        chosen_from_explicit_name = True
                    else:
                        chosen = ','.join(sorted(school_matches))

            # Grade gate (Area 3, 2026-06-04): a grade-named / division event may
            # only pill kids actually in that grade. Skipped when a kid is
            # explicitly NAMED (a named kid outranks a generic grade label) and
            # for the division arm on free-text schedule_changes. Fails open per
            # kid on unparseable grade; collapses to 'Family' (never dropped)
            # when no resolved kid is in-grade.
            # A single kid literally named in the BODY is explicit too (even via
            # the single-school-match branch) — a named kid outranks a grade
            # label, so exempt it from the gate.
            if (chosen and ',' not in chosen and not chosen_from_explicit_name
                    and kid_word_patterns.get(chosen)
                    and kid_word_patterns[chosen].search(haystack_full)):
                chosen_from_explicit_name = True

            if chosen and not chosen_from_explicit_name:
                try:
                    _gate_title = str(it.get('title') or it.get('task')
                                      or it.get('item') or it.get('change') or '')
                    _gate_desc = str(it.get('description') or '')
                    # Division-level gating applies ONLY to events (title-based).
                    # Free-text actions/brings/schedule_changes (task/item/change)
                    # must not be demoted by a stray 'MS'/'HS' building token;
                    # they still get explicit-grade gating.
                    _allow_div = bool(it.get('title'))
                    _parts = [p for p in chosen.split(',') if p]
                    _passing = [p for p in _parts
                                if _kid_passes_grade_gate(p, _gate_title, _gate_desc, _allow_div)]
                    chosen = ','.join(sorted(_passing)) if _passing else 'Family'
                except Exception as _e:
                    print(f"[v2 render-time grade-gate] no-op: {_e}")

            if chosen:
                # Write to whichever field this item uses (and to both
                # if both are present, so downstream code consuming
                # either gets the corrected value).
                if 'child' in it:
                    it['child'] = chosen
                if 'child_name' in it:
                    it['child_name'] = chosen
                if 'child' not in it and 'child_name' not in it:
                    it['child'] = chosen
        return items

    @staticmethod
    def _event_is_fully_past(ev, today_str):
        """True only when an event is over: its start date is before today
        AND it has no end_date still today/future. An in-progress
        multi-day range (start < today <= end_date) is NOT fully past, so
        it survives the render filter and a 'June 25 - Aug 14' camp keeps
        showing all the days it's in session."""
        d = (ev.get('date') or '')[:10]
        if not d or d >= today_str:
            return False
        e = (ev.get('end_date') or '')[:10]
        return not (e and e >= today_str)

    @staticmethod
    def _v2_compute_week_boundary(today, is_sunday_week_ahead):
        """Return (start_of_week, end_of_week) for the section split.

        Calendar-week framing — matches how parents talk about "this week."

        Mon-Sat digests:
          "Coming up this week" = today through upcoming Sunday inclusive.
          "Looking ahead"       = next Monday onward.

        Sunday "Week ahead" digests:
          The digest is forecasting the upcoming week, but a same-day
          (Sunday) event still needs to surface for the user reading at
          8 AM with a 5 PM recital. So today through following Sunday
          inclusive (today + 7 days). The "Mon-Sun" framing in the hero
          copy is the section label, not the date filter.
          "Looking ahead" = the Monday after that onward.

        weekday(): Mon=0, Tue=1, Wed=2, Thu=3, Fri=4, Sat=5, Sun=6.
        """
        if is_sunday_week_ahead:
            return today, today + timedelta(days=7)
        days_until_sunday = (6 - today.weekday()) % 7
        return today, today + timedelta(days=days_until_sunday)

    def _v2_build_camp_types_dict(self) -> dict:
        """{lowercased camp name: 'day_camp'|'sleepaway'} from the user's
        children.programs (get_user_children parses programs to a list).
        Fail-soft: any error -> {} (no-op deferral)."""
        try:
            if not (self.user_id and self.db):
                return {}
            out = {}
            for child in (self.db.get_user_children(self.user_id) or []):
                programs = child.get('programs') or []
                if not isinstance(programs, list):
                    continue
                for prog in programs:
                    if not isinstance(prog, dict):
                        continue
                    name = (prog.get('name') or '').strip()
                    typ = (prog.get('type') or '').strip()
                    if name and len(name) >= 3 and typ in ('day_camp', 'sleepaway'):
                        out[name.lower()] = typ
            return out
        except Exception as e:
            print(f"[v2 camp-types build] failed (no-op): {e}")
            return {}

    @staticmethod
    def _v2_defer_day_camp_flood(events, camp_types, today_str,
                                 per_camp_keep=2, far_days=21):
        """Keep a DAY camp's many dates from flooding the digest, while letting
        a SLEEPAWAY camp's few-but-spread dates through.

        For events from a kid's DAY camp dated more than `far_days` out, show
        only the nearest `per_camp_keep` per camp and DEFER the rest (returned
        separately so the caller folds them into the recoverable "+N more on
        your family timeline" link — never dropped, they resurface as they
        approach). SLEEPAWAY camp events are never capped (few milestones over a
        long span; parents need the lead time). Non-camp events and near-term
        events (<= far_days out, or undated) are always kept untouched.

        camp_types: {lowercased camp name: 'day_camp' | 'sleepaway'} for this
        user's kids. Matching is substring on the event's title/source. Returns
        (kept_events, deferred_events). Fail-soft: on any error, keep everything.
        """
        try:
            if not events or not camp_types:
                return (list(events or []), [])

            from datetime import datetime as _dt, timedelta as _td
            try:
                _cutoff = (_dt.strptime(today_str[:10], '%Y-%m-%d')
                           + _td(days=far_days)).strftime('%Y-%m-%d')
            except Exception:
                return (list(events or []), [])

            def _far(ev):
                d = ((ev.get('date') or ev.get('start_time') or '')[:10]).strip()
                return bool(d) and d > _cutoff

            def _camp_type(ev):
                hay = ' '.join([
                    str(ev.get('title') or ''), str(ev.get('source_subject') or ''),
                    str(ev.get('source_subject_full') or ''), str(ev.get('source_sender') or ''),
                ]).lower()
                for name, typ in camp_types.items():
                    if name and len(name) >= 3 and name in hay:
                        return typ
                return None

            kept, deferred = [], []
            day_camp_far = {}   # camp name -> list of far day-camp events
            for ev in events:
                typ = _camp_type(ev) if _far(ev) else None
                if typ == 'day_camp':
                    # group by which camp matched (first matching name)
                    hay = ' '.join([str(ev.get('title') or ''), str(ev.get('source_subject') or ''),
                                    str(ev.get('source_sender') or '')]).lower()
                    key = next((n for n in camp_types if n and len(n) >= 3 and n in hay), 'day_camp')
                    day_camp_far.setdefault(key, []).append(ev)
                else:
                    kept.append(ev)   # near-term, sleepaway, or non-camp — always keep
            for _camp, evs in day_camp_far.items():
                evs.sort(key=lambda e: (e.get('date') or e.get('start_time') or '')[:10])
                kept.extend(evs[:per_camp_keep])
                deferred.extend(evs[per_camp_keep:])
            return (kept, deferred)
        except Exception as e:
            print(f"[v2] day-camp flood deferral failed (non-fatal): {e}")
            return (list(events or []), [])

    def _v2_bucket_items(self, parsed_data: Dict):
        """Bucket parsed_data into four lists for the combined format:
          schedule_changes — today + future, rendered as a red-flag block
          actions — action_items + items_to_bring, deduped, sorted by deadline
          this_week_events — events today→end of week (excluding past)
          coming_up_events — events after this week

        Schedule changes are intentionally kept separate from events
        (different visual treatment in the digest) so the renderer can
        give them top placement and red-flag styling.
        """
        # Use the recipient's local TZ — datetime.now() returns server UTC
        # on Render, which mis-buckets "Today" items for evening sends in
        # earlier TZs (a 7 PM PT send fires at 02:00 UTC the next day, so
        # server "today" was already tomorrow in user terms).
        today = self._v2_now_local()
        today_str = today.strftime('%Y-%m-%d')

        def _has_passed_today(date_field: str) -> bool:
            """True if the item is dated today AND has a specific time
            component that has already elapsed in the user's local TZ.

            Used to drop "stuff that already happened today" from evening
            digests. A 9 AM soccer game shouldn't show up in the 7 PM
            briefing — Grace's feedback 2026-05-05.

            All-day events on today (date string with no time component)
            return False — they're still relevant for the rest of the
            day. Items dated tomorrow+ also return False; only today's
            timed items get this treatment.
            """
            s = (date_field or '').strip()
            if not s or len(s) < 10:
                return False
            if s[:10] != today_str:
                return False  # not today; bucket logic handles it
            time_part = s[10:].strip().lstrip('T').strip()
            if not time_part or len(time_part) < 4:
                return False  # no time → all-day → keep
            try:
                # Tolerate 'YYYY-MM-DD HH:MM[:SS]' and 'YYYY-MM-DDTHH:MM'.
                hh_mm = time_part.split(':')
                hh = int(hh_mm[0])
                mm = int(hh_mm[1][:2]) if len(hh_mm) > 1 else 0
                ev_local = today.replace(hour=hh, minute=mm, second=0, microsecond=0)
                # Subtract a 15-min grace window so an event "starting now"
                # or "5 minutes ago" still shows up — it's still relevant
                # to the recipient even if technically past.
                from datetime import timedelta as _td
                return ev_local + _td(minutes=15) < today
            except Exception:
                return False
        # Calendar-week framing for the section split. Boundary depends
        # on whether this is the Sunday "Week ahead" digest or a normal
        # Mon-Sat daily digest. See _v2_compute_week_boundary for the
        # full rule + reasoning.
        is_sunday_week_ahead = bool(getattr(self, '_is_sunday_send', False))
        _, end_of_week_dt = self._v2_compute_week_boundary(today, is_sunday_week_ahead)
        end_of_week = end_of_week_dt.strftime('%Y-%m-%d')

        try:
            from family_filters import is_package_pickup_noise as _is_pkg_noise
        except Exception:
            _is_pkg_noise = lambda _t: False
        actions = []
        for a in parsed_data.get('action_items', []) or []:
            if not (a.get('task') or '').strip():
                continue
            # Drop today's actions whose deadline TIME has already passed.
            # The date filter alone keeps "submit form by 3 PM today"
            # in the 7 PM digest — useless to the parent at that point.
            if _has_passed_today(a.get('deadline')):
                continue
            # Building/mailroom package-pickup notice (BuildingLink) — household
            # logistics, not a kid to-do. Drop at render so already-committed
            # ones disappear too (the family-noise guard only hides them on a
            # fresh parse). High-precision: see is_package_pickup_noise.
            if _is_pkg_noise(a.get('task') or ''):
                continue
            aa = dict(a)
            # Durable action_items rows carry child_name (the DB column), not
            # the render-shape 'child' field — same mismatch the coming_up
            # normalization below fixes for events. Without this, every
            # downstream consumer (_v2_effective_kid, _v2_dedup_actions, the
            # kid pill) read a durable to-do as 'Family' even when
            # child_name='Julian' — which is how the jpkafenbaum SchoolDoc
            # to-do rendered TWICE (its event twin was kid-attributed, so the
            # cross-bin same-email dedup refused the 'family' vs 'julian'
            # merge). 2026-06-12.
            if not (aa.get('child') or '').strip():
                aa['child'] = (aa.get('child_name') or '').strip() or 'Family'
            actions.append(aa)
        for b in parsed_data.get('items_to_bring', []) or []:
            if not (b.get('item') or '').strip():
                continue
            if _has_passed_today(b.get('date_needed')):
                continue
            ba = dict(b)
            ba['task'] = f"Bring: {b.get('item').strip()}"
            ba['deadline'] = b.get('date_needed') or ''
            actions.append(ba)

        # Cross-table fuzzy dedup: drop items_to_bring whose text overlaps
        # heavily with an existing action_item for the same kid. Catches
        # parser over-extraction like:
        #   action_items: "Send Lucie to school with a dollar or two..."
        #   items_to_bring: "A dollar or two for bracelet purchase"
        actions = self._v2_dedup_actions(actions)
        actions = self._v2_fold_logistics(actions)
        actions = self._v2_fold_camp_prep(actions)

        def action_sort_key(a):
            d = a.get('deadline') or ''
            return (1, '') if not d else (0, d[:10])
        actions.sort(key=action_sort_key)

        # Schedule changes — today + future only. Kept separate from events
        # because they get red-flag styling in the digest.
        schedule_changes = []
        for sc in parsed_data.get('schedule_changes', []) or []:
            change_text = (sc.get('change') or sc.get('title') or '').strip()
            if not change_text:
                continue
            sc_date = (sc.get('date') or '')[:10]
            if sc_date and sc_date < today_str:
                continue
            row = dict(sc)
            row['change'] = change_text
            schedule_changes.append(row)
        schedule_changes.sort(key=lambda s: (s.get('date') or ''))
        # Collapse EXACT-duplicate changes (issue #4: DOE bus rows where two shared
        # one event_id). Only exact dupes — a schedule change is the highest-stakes
        # row in the digest, so distinct changes are never hidden.
        schedule_changes = self._v2_dedup_schedule_changes(schedule_changes)

        all_events = list(parsed_data.get('events', []) or [])

        # Cross-array dedup: drop any event whose (date, normalized
        # title) matches a schedule_change in the same digest. Alix's
        # 2026-05-29 digest had "Early dismissal at 12:00pm for all
        # grades on last day of school" appear in BOTH the red-flag
        # Schedule Change block and the Coming Up section. Root cause:
        # the parser emitted the same content in both schedule_changes
        # AND events arrays, and the existing memory_type filter only
        # catches DB-loaded coming_up rows (fresh events don't carry
        # memory_type). Same-date + 50% word overlap is the same
        # signal _v2_attach_brings_to_events uses.
        if schedule_changes:
            STOP = {
                'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to',
                'of', 'in', 'is', 'on', 'at', 'be', 'this', 'that',
                # Generic CALENDAR words — too weak to prove two same-day items
                # are the SAME thing. Without these, "Last Day of School Picnic"
                # collapsed into "Early dismissal ... last day of school" on the
                # shared {last, day, school} and the picnic was hidden (audit
                # #10). Distinctive words (picnic vs dismissal) must carry it.
                'last', 'day', 'days', 'school', 'week', 'year', 'end',
                'all', 'grade', 'grades',
            }
            def _word_set(text):
                return set(self._v2_normalize_text(text or '').split()) - STOP

            sc_index = []  # list of (date_iso, word_set)
            for sc in schedule_changes:
                d = (sc.get('date') or '')[:10]
                if not d:
                    continue
                ws = _word_set(sc.get('change') or sc.get('title') or '')
                if ws:
                    sc_index.append((d, ws))

            if sc_index:
                kept = []
                for ev in all_events:
                    ev_date = (ev.get('date') or '')[:10]
                    ev_words = _word_set(ev.get('title') or '')
                    if not ev_date or not ev_words:
                        kept.append(ev)
                        continue
                    is_dup = False
                    for sc_date, sc_words in sc_index:
                        if sc_date != ev_date:
                            continue
                        shorter = min(len(ev_words), len(sc_words))
                        if shorter < 2:
                            continue
                        overlap = len(ev_words & sc_words)
                        if overlap >= max(2, int(shorter * 0.5)):
                            is_dup = True
                            break
                    if not is_dup:
                        kept.append(ev)
                all_events = kept

            # Same-SOURCE banner-vs-row dedup (defect 5, 2026-06-12
            # spot-check, allisonrothbart): a photo-permission notice
            # rendered TWICE — once as the red-flag schedule-change banner
            # at the top, once as a Today/Family row from the SAME email.
            # The date-keyed pass above misses the pair when the banner row
            # carries no date or the word overlap dips below its bar, and it
            # never looks at ACTIONS at all. This pass keys on the shared
            # source email id + >= 0.7 token containment (overlap relative
            # to the shorter side) and suppresses the ROW — the banner is
            # the more prominent surface, and the same-digest content still
            # ships. Same suppression class as the date-keyed pass above.
            # Actions are filtered here; events are filtered AFTER the
            # DB-loaded coming_up rows join all_events below, so a stored
            # same-email twin is covered too.
            sc_by_src = {}
            for sc in schedule_changes:
                src = (sc.get('gmail_id') or sc.get('source_email_id')
                       or '').strip()
                if not src:
                    continue
                ws = _word_set(sc.get('change') or sc.get('title') or '')
                if ws:
                    sc_by_src.setdefault(src, []).append(ws)

            if sc_by_src:
                def _banner_covers(text, src):
                    if not src or src not in sc_by_src:
                        return False
                    ws = _word_set(text or '')
                    if len(ws) < 2:
                        return False
                    for sc_words in sc_by_src[src]:
                        shorter = min(len(ws), len(sc_words))
                        if shorter < 2:
                            continue
                        if len(ws & sc_words) / shorter >= 0.7:
                            return True
                    return False

                def _src_of(item):
                    return (item.get('gmail_id')
                            or item.get('source_email_id') or '').strip()

                _banner_covers_fn = _banner_covers
                _banner_src_fn = _src_of

                # Record suppressed ids so the today_safety re-injection
                # below treats these as deliberate drops, not silent ones —
                # otherwise a today-dated suppressed row comes right back.
                _banner_dropped_actions = getattr(
                    self, '_v2_canonical_dropped_action_ids', None)
                if _banner_dropped_actions is None:
                    _banner_dropped_actions = set()
                    self._v2_canonical_dropped_action_ids = _banner_dropped_actions

                kept_actions = []
                for a in actions:
                    if _banner_covers(a.get('task'), _src_of(a)):
                        aid = str(a.get('_action_id')
                                  or a.get('item_id') or '').strip()
                        if aid:
                            _banner_dropped_actions.add(aid)
                        print(f"[v2 banner/row dedup] suppressed ACTION row "
                              f"duplicating a schedule-change banner from "
                              f"the same email: "
                              f"{str(a.get('task') or '')[:80]!r}")
                        continue
                    kept_actions.append(a)
                actions = kept_actions
            else:
                _banner_covers_fn = None
                _banner_src_fn = None
        else:
            _banner_covers_fn = None
            _banner_src_fn = None

        # Persisted historical events from pending_events. main.py loads these
        # into parsed_data['coming_up'] using the pending_events table schema:
        # start_time, child_name, end_time, source_email_id (different field
        # names than the freshly-parsed events). Normalize so the renderer
        # uses one shape.
        for cu in parsed_data.get('coming_up', []) or []:
            if not (cu.get('title') or '').strip():
                continue
            # Schedule-change rows live in their own dedicated red-flag
            # block at the top of the digest. Skip them here so they
            # don't double-render in the regular event list.
            if (cu.get('memory_type') or '') == 'schedule_change':
                continue
            ev = dict(cu)
            if 'date' not in ev or not ev.get('date'):
                ev['date'] = cu.get('start_time') or ''
            if 'child' not in ev or not ev.get('child'):
                ev['child'] = cu.get('child_name') or 'Family'
            if 'gmail_id' not in ev or not ev.get('gmail_id'):
                ev['gmail_id'] = cu.get('source_email_id') or ''
            if 'end_date' not in ev:
                ev['end_date'] = cu.get('end_time') or None
            all_events.append(ev)

        # Same-SOURCE banner-vs-row dedup, EVENT side (defect 5 continued):
        # runs after the DB-loaded coming_up rows joined all_events so a
        # stored same-email twin of a banner is suppressed too.
        if _banner_covers_fn is not None:
            _banner_dropped_events = getattr(
                self, '_v2_canonical_dropped_event_ids', None)
            if _banner_dropped_events is None:
                _banner_dropped_events = set()
                self._v2_canonical_dropped_event_ids = _banner_dropped_events
            kept_events = []
            for ev in all_events:
                if _banner_covers_fn(ev.get('title'), _banner_src_fn(ev)):
                    eid = str(ev.get('event_id') or ev.get('_event_id')
                              or ev.get('id') or '').strip()
                    if eid:
                        _banner_dropped_events.add(eid)
                    print(f"[v2 banner/row dedup] suppressed EVENT row "
                          f"duplicating a schedule-change banner from "
                          f"the same email: "
                          f"{str(ev.get('title') or '')[:80]!r}")
                    continue
                kept_events.append(ev)
            all_events = kept_events

        # STEP 1 — collect events that have a renderable date. Empty-date
        # events can't surface anywhere, drop them now.
        events_for_render = [
            ev for ev in all_events
            if (ev.get('date') or '')[:10]
        ]

        # STEP 2 — fuzzy dedup across the FULL pool (past + present +
        # future). Same kid + similar title within ±3 days → keep the
        # earliest. Reordered May 9 2026 to run BEFORE the past-event
        # filter so a correctly-dated past event can shadow a today
        # duplicate that the parser non-deterministically mis-dated.
        # Backstory: Alix's "Parent/Guardian-Teacher Conferences" was
        # extracted today (May 9) by a fresh parser run when the actual
        # conference was yesterday (May 8). Old correct rows in
        # pending_events held date=May 8 but were being dropped by the
        # past filter before dedup ran, so dedup never saw them and the
        # wrong May 9 row survived to render in TODAY. With dedup
        # running first, the May 8 row wins on earliest-date and the
        # May 9 dup is discarded; STEP 3 then drops the May 8 row by
        # past filter. Net: nothing renders, stale event suppressed.
        # Also still catches the original parser-hallucination case
        # (baseball Apr 28 + phantom Apr 29) — dedup logic itself
        # unchanged, only its position in the pipeline.
        events_for_render = self._v2_dedup_events(events_for_render)

        # GAP B — drop an action that merely RESTATES a same-email event (the
        # parser split one email into both). Strict set-equality match; can only
        # remove a true restatement, never merge two distinct items. Gated so the
        # 'old' A/B control render stays byte-identical.
        if getattr(self, '_render_variant', 'prod') != 'old':
            actions = self._v2_dedup_action_event_same_email(actions, events_for_render, today_str)

        # STEP 2.5 — stale-today filter (Option B, May 9 2026). Catches
        # mis-extracted today events that survived STEP 2's dedup
        # because the past anchor row was filtered out at the DB load
        # step (db.get_week_ahead_events keeps start_time >= today
        # only). Queries pending_events directly for the past 7 days
        # and compares each today-dated event in events_for_render
        # against those anchors using a looser fuzzy match (Family/
        # empty as wildcard kid, 40% word-overlap threshold). Drops
        # any today event that matches a past anchor and records the
        # title in self._v2_shadowed_titles so the hero composer can
        # suppress a parser-supplied hero referencing the same event.
        # Backstory in the comment block above the helper methods.
        shadowed_titles: list = []
        intentionally_dropped_ids: set = set()
        try:
            today_str_check = today.strftime('%Y-%m-%d')
            today_events_in_pool = [
                ev for ev in events_for_render
                if (ev.get('date') or '')[:10] == today_str_check
            ]
            if today_events_in_pool and self.user_id and self.db:
                past_anchors = self._v2_load_past_event_anchors(days=7)
                if past_anchors:
                    surviving = []
                    for ev in events_for_render:
                        ev_date = (ev.get('date') or '')[:10]
                        if ev_date != today_str_check:
                            surviving.append(ev)
                            continue
                        # This is a today event — check anchors.
                        stale_match = None
                        for anchor in past_anchors:
                            if self._v2_today_event_is_stale(ev, anchor):
                                stale_match = anchor
                                break
                        if stale_match:
                            ev_title = ev.get('title') or ''
                            anchor_title = stale_match.get('title') or ''
                            anchor_date = (stale_match.get('start_time') or '')[:10]
                            print(
                                f"[v2 stale-today] dropping {ev_title!r} "
                                f"(date={ev_date}) shadowed by past row "
                                f"{anchor_title!r} (date={anchor_date})"
                            )
                            shadowed_titles.append(ev_title)
                            # Record the event_id so the TODAY SAFETY
                            # NET below doesn't re-inject it. Without
                            # this, the safety net queries pending_events
                            # directly for today rows, doesn't see this
                            # one in this_week_events (we just dropped
                            # it), and treats the absence as a "silent
                            # upstream drop" worth restoring. With this
                            # set, the safety net knows the drop was
                            # intentional and skips re-injection.
                            eid = (
                                ev.get('event_id')
                                or ev.get('_event_id')
                                or ev.get('id')
                                or ''
                            )
                            if eid:
                                intentionally_dropped_ids.add(eid)
                        else:
                            surviving.append(ev)
                    events_for_render = surviving
        except Exception as e:
            print(f"[v2 stale-today] non-fatal error: {e}")

        # Cache on self so the hero composer (shadowed_titles) and the
        # TODAY SAFETY NET (intentionally_dropped_ids) can read them.
        # Always set, even when empty, so downstream code can rely on
        # the attributes existing.
        self._v2_shadowed_titles = shadowed_titles
        self._v2_intentionally_dropped_event_ids = intentionally_dropped_ids

        # WHOLE-DIGEST FOLD (2026-06-16, leak path a).
        #
        # REMOVAL MARKER (founder, 2026-06-16): this is a BAND-AID on an
        # upstream defect — the parser/extractor shreds ONE email into many
        # rows when it should emit ONE thing with the rest nested as details.
        # Fold-on-fold-on-net-on-gate is the render-layer patch treadmill this
        # rebuild exists to END. DELETE this whole-digest pass (and leak path
        # c's net collapse) when the parser / Understand step nests an email's
        # context as details natively — the new model does this. Greppable:
        # FOLD_PATCH_REMOVE_WHEN_PARSER_NESTS_CONTEXT. Mirrored as Radar golden
        # cases (eval/golden case_0031 + case_0032) so the new engine inherits
        # the behavior before these passes come out. Do NOT extend this; a new
        # wall goes UPSTREAM (parser / golden case), never a new render filter.
        #
        # The root cause of the
        # same-source "wall" in customer inboxes: the cross-bin folds run at
        # SECTION render, but date-banding (below) first splits ONE email's
        # same-day rows across Today / This week / Coming up, so the per-section
        # fold only ever sees a slice and a scattered pile never folds. Run the
        # three folds HERE — over the ENTIRE population, before any banding —
        # in the SAME precedence order as the per-section pass (honoree + camp
        # title/nesting win before the generic same-source collapse, so a party
        # keeps "Daniel's party", not the email subject). After this, one email
        # is one visual unit regardless of how its rows date-band: a collapsed
        # parent is a single row that bands by its anchor's date; a grouped
        # distinct-events pile is same-day so it bands into one section intact.
        # The per-section folds in _v2_render_sorted_rows still run — idempotent
        # on these results (parents carry _sublines and are exempt; grouped
        # members re-group to the same marker) — to catch rows re-injected AFTER
        # bucketing (today-safety net, completeness floor). This is the same
        # (source, day) population the safety gate's unfolded_source check sees,
        # so the fold and the gate can no longer disagree. Fail-open.
        try:
            actions, events_for_render = self._v2_fold_honoree_cross_bin(
                actions, events_for_render)
            actions, events_for_render = self._v2_fold_camp_firstday_cross_bin(
                actions, events_for_render,
                getattr(self, '_cached_user_email', '') or '')
            actions, events_for_render = self._v2_fold_same_source_day(
                actions, events_for_render)
        except Exception as _wdf_e:
            print(f"[v2 whole-digest fold] skipped (non-fatal): {_wdf_e}")

        # STEP 3 — apply past-event filter and bucket into this_week
        # vs coming_up.
        this_week_events = []
        coming_up_events = []
        # The digest render horizon (DIGEST_RENDER_HORIZON_DAYS, 30 days).
        # Nothing further out than ~a month renders, so a Lincoln-Center-style
        # "season" email can't trail concerts into July/Aug, and the email stays
        # under Gmail's ~102KB clip threshold. Items beyond still live in the
        # store + the /history timeline. The pre-send gate derives the SAME
        # cutoff from the shared constant.
        from datetime import datetime as _dt30, timedelta as _td30
        try:
            _horizon_30 = (_dt30.strptime(today_str, '%Y-%m-%d')
                           + _td30(days=DIGEST_RENDER_HORIZON_DAYS)
                           ).strftime('%Y-%m-%d')
        except Exception:
            _horizon_30 = '9999-12-31'
        for ev in events_for_render:
            ev_date = (ev.get('date') or '')[:10]
            if self._event_is_fully_past(ev, today_str):
                continue
            if ev_date and ev_date > _horizon_30:
                continue
            # Drop today's events whose start TIME has already passed.
            # All-day events on today (no time component) survive; timed
            # events that have already elapsed do not. Grace's "stuff
            # that already happened today is not great" feedback
            # 2026-05-05.
            if _has_passed_today(ev.get('date')):
                continue
            if ev_date <= end_of_week:
                this_week_events.append(ev)
            else:
                coming_up_events.append(ev)

        # S3: chronological by DAY, then important-first within the day, then by
        # time. Days never reorder; we just lead each day with the priority /
        # must-do item and sink generic placeholder-titled rows. Fail-safe to a
        # plain date sort if the quality module is unavailable.
        try:
            from item_quality import day_importance_sort_key
            this_week_events.sort(key=day_importance_sort_key)
            coming_up_events.sort(key=day_importance_sort_key)
        except Exception as _iq_e:
            print(f"[v2] importance sort skipped (non-fatal): {_iq_e}")
            this_week_events.sort(key=lambda e: (e.get('date') or ''))
            coming_up_events.sort(key=lambda e: (e.get('date') or ''))

        # DAY-CAMP FLOOD CONTROL: a day camp's many far-future theme days get
        # capped per camp (nearest few shown, the rest DEFERRED to the
        # recoverable "+N more on your family timeline" link — never dropped);
        # sleepaway's few-but-spread dates pass through untouched. Keyed on the
        # user's children.programs type. Fail-soft + no-op when no camp programs.
        deferred_camp_count = 0
        try:
            camp_types = self._v2_build_camp_types_dict()
            if camp_types:
                coming_up_events, _deferred = self._v2_defer_day_camp_flood(
                    coming_up_events, camp_types, today_str)
                deferred_camp_count = len(_deferred)
                if deferred_camp_count:
                    print(f"[v2 camp-deferral] deferred {deferred_camp_count} "
                          f"far-future day-camp event(s) to the timeline link")
        except Exception as e:
            print(f"[v2 camp-deferral] failed (no-op): {e}")
        self._v2_deferred_camp_event_count = deferred_camp_count

        # Render-time routing pass — heals stale child_name attributions
        # on items that came from pending_events (extracted before the
        # parser-side routing validators existed). Idempotent.
        try:
            actions = self._v2_render_time_route(actions)
            this_week_events = self._v2_render_time_route(this_week_events)
            coming_up_events = self._v2_render_time_route(coming_up_events)
            schedule_changes = self._v2_render_time_route(schedule_changes)
        except Exception as e:
            print(f"[v2 render-time routing] failed: {e}")

        # Render-time one-off dedup — collapses parent-teacher
        # conferences and similar one-off events that survive
        # the parser-level dedup because they live in pending_events
        # from prior parses with divergent wording.
        try:
            this_week_events = self._v2_render_time_dedup_one_off(this_week_events, date_field='date')
            coming_up_events = self._v2_render_time_dedup_one_off(coming_up_events, date_field='date')
        except Exception as e:
            print(f"[v2 render-time one-off dedup] failed: {e}")

        # ============================================================
        # TODAY SAFETY NET (May 8 2026 — Lucie Oak Room incident).
        # The single most important guarantee of this product is "don't
        # miss something happening today." If anywhere in the filter +
        # dedup pipeline above silently dropped a pending_events row
        # dated today (or an action_items row whose deadline is today),
        # we re-inject it here. This is a backstop, not a substitute
        # for finding the underlying dropper — but it's the difference
        # between a bug that costs the customer real life and a bug
        # that just leaves us a trace to fix later.
        #
        # Re-queries pending_events + action_items for today only.
        # Skips schedule_change rows (they render in their own block).
        # Skips dismissed/done rows. Skips already-passed-time rows.
        # Logs every re-injection so the trace surfaces in Render logs.
        # ============================================================
        try:
            if self.user_id and self.db:
                import sqlite3 as _sq_safety
                existing_event_ids = {
                    (ev.get('event_id') or ev.get('_event_id') or ev.get('id') or '')
                    for ev in this_week_events
                    if (ev.get('date') or '')[:10] == today_str
                }
                existing_action_ids = {
                    (a.get('_action_id') or '')
                    for a in actions
                    if (a.get('deadline') or '')[:10] == today_str
                }

                # HIDE_AUTHORITY_ENABLED (default OFF): when ON, the safety net
                # must NOT re-inject a row the Judge/marketing filters
                # intentionally hid (hidden_at set) unless the user explicitly
                # recovered it (user_unhidden_at NOT NULL) — the same "user's
                # explicit recovery wins" predicate the durable fetches use
                # (database.py get_pending_events / get_open_action_items).
                # Flag OFF keeps today's SQL byte-for-byte.
                try:
                    _hide_auth = _hide_authority_enabled()
                except Exception:
                    _hide_auth = False
                _hide_pred = (
                    " AND (hidden_at IS NULL OR user_unhidden_at IS NOT NULL)"
                    if _hide_auth else ""
                )

                with self.db._connection() as _safety_conn:
                    _safety_conn.row_factory = _sq_safety.Row
                    _safety_cur = _safety_conn.cursor()

                    if _hide_auth:
                        _safety_cur.execute(
                            """SELECT count(*) FROM pending_events
                               WHERE user_id = ?
                                 AND substr(start_time, 1, 10) = ?
                                 AND dismissed_at IS NULL
                                 AND (memory_type IS NULL OR memory_type != 'schedule_change')
                                 AND hidden_at IS NOT NULL
                                 AND user_unhidden_at IS NULL""",
                            (self.user_id, today_str),
                        )
                        _n_hidden_ev = (_safety_cur.fetchone() or [0])[0] or 0
                        if _n_hidden_ev:
                            print(f"[today_safety] hide-authority: "
                                  f"{_n_hidden_ev} hidden row(s) NOT re-injected")

                    _safety_cur.execute(
                        """SELECT * FROM pending_events
                           WHERE user_id = ?
                             AND substr(start_time, 1, 10) = ?
                             AND dismissed_at IS NULL
                             AND (memory_type IS NULL OR memory_type != 'schedule_change')"""
                        + _hide_pred,
                        (self.user_id, today_str),
                    )
                    _injected = 0
                    # Respect intentional drops from STEP 2.5 stale-
                    # today filter. Without this, the safety net would
                    # treat any pending_events row not in
                    # this_week_events as "silently dropped upstream"
                    # and restore it — including rows STEP 2.5
                    # intentionally dropped because they're stale
                    # duplicates of past events. May 9 2026 fix.
                    # Honor BOTH the stale-today drops AND the canonical layer's
                    # collapsed/suppressed event ids — otherwise the safety net
                    # would re-inject (un-collapse / un-dismiss) a today row the
                    # canonical pass deliberately removed.
                    intentional_drops = (
                        getattr(self, '_v2_intentionally_dropped_event_ids', set())
                        | getattr(self, '_v2_canonical_dropped_event_ids', set())
                    )
                    for _row in _safety_cur.fetchall():
                        _row = dict(_row)
                        eid = _row.get('event_id') or ''
                        if eid in existing_event_ids:
                            continue
                        if eid and eid in intentional_drops:
                            print(
                                f"[today_safety] skipping re-injection of "
                                f"{eid[:8]} — intentionally dropped "
                                f"(stale-today or canonical collapse)"
                            )
                            continue
                        ev = dict(_row)
                        ev['date'] = _row.get('start_time') or today_str
                        ev['child'] = _row.get('child_name') or 'Family'
                        ev['gmail_id'] = _row.get('source_email_id') or ''
                        ev['end_date'] = _row.get('end_time')
                        if _has_passed_today(ev.get('date')):
                            continue
                        this_week_events.append(ev)
                        _injected += 1
                        print(
                            f"[today_safety] re-injected EVENT "
                            f"{eid[:8]} "
                            f"kid={_row.get('child_name')!r} "
                            f"title={(_row.get('title') or '')[:60]!r}"
                        )

                    if _hide_auth:
                        _safety_cur.execute(
                            """SELECT count(*) FROM action_items
                               WHERE user_id = ?
                                 AND substr(deadline, 1, 10) = ?
                                 AND (done IS NULL OR done = 0)
                                 AND dismissed_at IS NULL
                                 AND hidden_at IS NOT NULL
                                 AND user_unhidden_at IS NULL""",
                            (self.user_id, today_str),
                        )
                        _n_hidden_act = (_safety_cur.fetchone() or [0])[0] or 0
                        if _n_hidden_act:
                            print(f"[today_safety] hide-authority: "
                                  f"{_n_hidden_act} hidden row(s) NOT re-injected")

                    _safety_cur.execute(
                        """SELECT * FROM action_items
                           WHERE user_id = ?
                             AND substr(deadline, 1, 10) = ?
                             AND (done IS NULL OR done = 0)
                             AND dismissed_at IS NULL"""
                        + _hide_pred,
                        (self.user_id, today_str),
                    )
                    _canon_dropped_actions = getattr(
                        self, '_v2_canonical_dropped_action_ids', set())
                    for _row in _safety_cur.fetchall():
                        _row = dict(_row)
                        aid = _row.get('item_id') or ''
                        if aid in existing_action_ids:
                            continue
                        if aid and aid in _canon_dropped_actions:
                            print(
                                f"[today_safety] skipping re-injection of action "
                                f"{aid[:8]} — dropped by canonical collapse"
                            )
                            continue
                        a = {
                            'task': _row.get('task') or '',
                            'deadline': _row.get('deadline') or '',
                            'urgency': _row.get('urgency') or 'low',
                            'child': _row.get('child_name') or 'Family',
                            'gmail_id': _row.get('source_email_id') or '',
                            'source_subject_full': _row.get('source_subject') or '',
                            '_action_id': aid,
                            '_done_url': f"{self.base_url}/done/{aid}" if aid else '',
                            # Carry hide-state so the defense-in-depth render
                            # screen in _v2_render_sorted_rows can drop a still-
                            # hidden row that leaks past this query (harmless
                            # extra keys when HIDE_AUTHORITY_ENABLED is OFF).
                            'hidden_at': _row.get('hidden_at'),
                            'user_unhidden_at': _row.get('user_unhidden_at'),
                        }
                        if _has_passed_today(a.get('deadline')):
                            continue
                        actions.append(a)
                        _injected += 1
                        print(
                            f"[today_safety] re-injected ACTION {aid[:8]} "
                            f"kid={_row.get('child_name')!r} "
                            f"task={(_row.get('task') or '')[:60]!r}"
                        )
                    if _injected:
                        print(
                            f"[today_safety] {_injected} today item(s) re-injected for user {self.user_id} "
                            f"(date={today_str}). Check upstream filter pipeline for the dropper."
                        )
        except Exception as e:
            print(f"[today_safety] re-injection failed: {e}")

        # Re-run action dedup AFTER the today_safety re-injection.
        # The first pass at line ~3406 only saw items extracted in
        # this morning's parse. Anything pulled in by the safety net
        # from the action_items table bypassed that pass, so two
        # similar tasks (one fresh, one from a prior day's parse)
        # would both render. This second pass closes the gap.
        _before_pass2 = len(actions)
        actions = self._v2_dedup_actions(actions)
        _pass2_dropped = _before_pass2 - len(actions)
        if _pass2_dropped:
            print(f"[v2 dedup pass 2] dropped {_pass2_dropped} dup action(s) "
                  f"for user {self.user_id} after today_safety re-injection")

        # ============================================================
        # Two-state framing (Grace fix). Compute strict sub-buckets +
        # state name and stash on self for the renderer + subject builder
        # to consume. The legacy 4-tuple return shape is preserved so
        # non-allowlist users render through the unchanged path.
        # ============================================================
        try:
            from datetime import timedelta as _td
            tomorrow_str = (today + _td(days=1)).strftime('%Y-%m-%d')

            # today_strict: today's events whose start time is still in
            # the future (past-time filter already ran above; this is
            # the same set, just labeled clearly).
            # An IN-PROGRESS multi-day range (start < today <= end_date)
            # counts as today — it's happening today. Without this the
            # state machine read a digest holding only an in-progress
            # range as "empty" and rendered nothing (defect 5 follow-on).
            today_strict_events = [
                e for e in this_week_events
                if (e.get('date') or '')[:10] == today_str
                or ((e.get('date') or '')[:10] < today_str
                    and ((e.get('end_date') or '')[:10] or '') >= today_str)
            ]
            today_strict_actions = [
                a for a in actions
                if (a.get('deadline') or '')[:10] == today_str
            ]
            tomorrow_events_v3 = [
                e for e in this_week_events
                if (e.get('date') or '')[:10] == tomorrow_str
            ]
            tomorrow_actions_v3 = [
                a for a in actions
                if (a.get('deadline') or '')[:10] == tomorrow_str
            ]
            after_tomorrow_events = [
                e for e in this_week_events
                if (e.get('date') or '')[:10] > tomorrow_str
            ]
            after_tomorrow_actions = [
                a for a in actions
                if (a.get('deadline') or '')[:10] > tomorrow_str
            ]
            # later_tonight = today_strict events (already past-filtered),
            # only used in tomorrow_focused state. In today_focused state
            # these stay in the Today section.
            later_tonight_events = today_strict_events

            # today_populated definition — events OR actions OR items_to_bring
            # with timestamp/deadline > now+15min. Schedule changes don't
            # gate framing (they're informational). Items_to_bring with
            # date_needed=today are already merged into actions above.
            today_populated = bool(today_strict_events or today_strict_actions)
            tomorrow_populated = bool(tomorrow_events_v3 or tomorrow_actions_v3)

            # Determine state band by user's local digest_time hour.
            # Spec: 5-17 = today_focused (incl. catch-up intent 14-17),
            # 18-23 = tomorrow_focused. 0-4 default to today_focused.
            user_obj = self.db.get_user(self.user_id) if self.user_id else None
            digest_time_str = (user_obj or {}).get('digest_time') or '07:00'
            digest_hour = int(digest_time_str.split(':')[0].split(',')[0])
            if 18 <= digest_hour <= 23:
                state_band = 'tomorrow_focused'
            else:
                state_band = 'today_focused'

            # Resolve the 7-value state label.
            if state_band == 'today_focused':
                if today_populated:
                    state = DIGEST_STATE_TODAY_POPULATED
                elif tomorrow_populated:
                    state = DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW
                else:
                    state = DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW
            else:
                if tomorrow_populated:
                    if later_tonight_events:
                        state = DIGEST_STATE_TOMORROW_POPULATED_WITH_LATER_TONIGHT
                    else:
                        state = DIGEST_STATE_TOMORROW_POPULATED
                else:
                    state = DIGEST_STATE_TOMORROW_EMPTY

            self._v2_digest_state = state
            self._v2_state_band = state_band
            self._v2_today_strict_events = today_strict_events
            self._v2_today_strict_actions = today_strict_actions
            self._v2_tomorrow_events = tomorrow_events_v3
            self._v2_tomorrow_actions = tomorrow_actions_v3
            self._v2_after_tomorrow_events = after_tomorrow_events
            self._v2_after_tomorrow_actions = after_tomorrow_actions
            self._v2_later_tonight_events = later_tonight_events
            self._v2_digest_hour = digest_hour
        except Exception as e:
            # State detection failure is non-fatal — falls back to legacy
            # rendering for this user on this digest only.
            print(f"[v3 state detection] failed: {e}")
            self._v2_digest_state = DIGEST_STATE_LEGACY

        # NEAR-TERM SCHEDULE-CHANGE GATE (2026-06-28). Only IMMINENT changes
        # should drive ANY 'schedule change' surface — the red-flag box, the hero
        # subtitle ('Schedule change to flag at the top'), and the subject count.
        # A cancellation weeks out is noise, not an alert: Frances's tutor
        # pre-cancelled Jul/Aug sessions, producing far-future schedule_changes
        # that boxed at the top AND made the hero promise an alert that wasn't
        # imminent. Keep undated changes or those within the next 2 days; the
        # far-future ones still render as ordinary rows via their dated event
        # copy. Filtering HERE (the single shared source) keeps box, subtitle,
        # and subject consistent. Fail-open.
        try:
            _sc_today = self._v2_now_local().date()

            def _sc_near_term(sc):
                _d = (sc.get('date') or '')[:10]
                if not _d:
                    return True
                try:
                    return (datetime.strptime(_d, '%Y-%m-%d').date()
                            - _sc_today).days <= 2
                except Exception:
                    return True
            schedule_changes = [s for s in (schedule_changes or [])
                                if _sc_near_term(s)]
        except Exception as _scg_e:
            print(f"[v2 SC near-term gate] skipped (non-fatal): {_scg_e}")

        return schedule_changes, actions, this_week_events, coming_up_events

    @staticmethod
    def _v2_normalize_text(text: str) -> str:
        """Lowercase, strip 'bring:' prefixes, collapse to alpha-numeric words."""
        import re
        t = (text or '').lower()
        t = re.sub(r'^\s*bring:\s*', '', t)
        t = re.sub(r'[^a-z0-9 ]', ' ', t)
        t = re.sub(r'\s+', ' ', t).strip()
        return t

    def _v2_attach_brings_to_events(self, actions: list, events: list) -> tuple:
        """Nest "Bring: ..." actions under a covering same-date same-kid
        event instead of rendering them as their own date-headered sibling
        card. Returns (remaining_actions, annotated_events).

        Side effect: mutates the input event dicts in-place by setting an
        `_attached_brings` list. Acceptable here because events are
        freshly built from DB rows each digest render and aren't shared
        across users / passes. Don't refactor to clone events unless a
        downstream consumer starts caring about the field.

        Match rule (same as before): shared word count >= max(2, 50% of
        shorter set) after stripping stop words AND a small list of generic
        "bring" nouns (blanket, snacks, water, etc.) that would otherwise
        false-match across unrelated events. A Family-tagged bring may
        match a kid-specific event on the same date — the bring belongs
        with any of that day's events for the household.

        On match: the bring item text gets appended to the event's
        `_attached_brings` list (consumed by _v2_render_event_row), and
        the bring is removed from the actions stream. Non-matching brings
        and all non-bring actions pass through to the actions stream
        unchanged so they still render as their own rows.

        Triggered by Rachel Senio's 2026-05-17 digest where the picnic's
        "Bring: blanket/mat and snacks" rendered as a separate card next
        to the event. Earlier version of this helper dropped the bring
        entirely — but the bring info ("what do I need to pack?") is
        what the parent actually needed. Attaching preserves the info
        AND removes the duplicate row.
        """
        if not actions or not events:
            return actions, events
        STOP = {
            'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to',
            'of', 'in', 'is', 'on', 'at', 'be', 'this', 'that',
            # Generic "what to bring" nouns: too common to drive a
            # match on their own. Real signal comes from the event-
            # specific words (picnic, field, trip, etc.).
            'blanket', 'mat', 'snacks', 'snack', 'lunch', 'water',
            'bottle', 'cup', 'bag', 'jacket',
        }
        # Map each (date, effective_kid) to a list of (event_index,
        # event_word_set) so we can attach the bring to a SPECIFIC event
        # object — multiple events on the same date for the same kid
        # all become candidates; first qualifying match wins (earliest
        # in the events list).
        by_date_kid: dict = {}
        for idx, e in enumerate(events):
            date = (e.get('date') or '')[:10]
            if not date:
                continue
            kid = self._v2_effective_kid(e)
            words = set(self._v2_normalize_text(e.get('title') or '').split()) - STOP
            if not words:
                continue
            by_date_kid.setdefault((date, kid), []).append((idx, words))
        if not by_date_kid:
            return actions, events

        def _distinct_words(text):
            """Distinctive (>=4-char, non-stopword) words, singular-normalized so
            'pajamas' and 'pajama' match. Used by the description-aware fallback."""
            out = set()
            for w in self._v2_normalize_text(text or '').split():
                if len(w) >= 4 and w not in STOP:
                    out.add(w[:-1] if w.endswith('s') and not w.endswith('ss') else w)
            return out

        remaining_actions: list = []
        for a in actions:
            task = (a.get('task') or '').strip()
            if not task.lower().startswith('bring:'):
                remaining_actions.append(a)
                continue
            date = (a.get('deadline') or '')[:10]
            if not date:
                remaining_actions.append(a)
                continue
            kid = ((a.get('child') or '') or 'family').lower()
            # Normalize the generic sentinels to 'family' so the broadening
            # gate below fires for an "Unknown"-attributed bring exactly as it
            # did for the old 'Family' default. Mirrors _v2_effective_kid
            # (line ~10114), which keys every can't-attribute EVENT under
            # 'family'; without this, a bring stamped child='Unknown' (the new
            # parser default) would never match any event key and would render
            # as a duplicate card — the exact regression this helper kills.
            if kid in ('unknown', 'both'):
                kid = 'family'
            candidate_keys = [(date, kid)]
            if kid == 'family':
                for d_kid in by_date_kid.keys():
                    if d_kid[0] == date and d_kid not in candidate_keys:
                        candidate_keys.append(d_kid)
            words = set(self._v2_normalize_text(task).split()) - STOP
            if not words:
                remaining_actions.append(a)
                continue
            attached_idx = None
            for key in candidate_keys:
                for ev_idx, ev_words in by_date_kid.get(key, []):
                    shorter = min(len(words), len(ev_words))
                    if shorter < 2:
                        continue
                    overlap = len(words & ev_words)
                    if overlap >= max(2, int(shorter * 0.5)):
                        attached_idx = ev_idx
                        break
                if attached_idx is not None:
                    break
            # Description-aware fallback (2026-06-02 "Coziest pajamas" fix).
            # The title-only match above misses a bring whose words live in the
            # event DESCRIPTION, not its title, and is defeated by singular/
            # plural drift ("Coziest pajamas" vs "Pajama Party"). When the title
            # path misses, fold the bring iff it shares >=2 distinctive (>=4-char,
            # singular-normalized) words with the event's title + description.
            # Same day + same kid still gate it; the 2-distinctive-word floor
            # keeps a generic bring or a single incidental overlap from
            # wrong-merging two unrelated items (the #1 fear).
            if attached_idx is None:
                bring_dw = _distinct_words(task)
                if len(bring_dw) >= 2:
                    for key in candidate_keys:
                        for ev_idx, _ev_words in by_date_kid.get(key, []):
                            ev = events[ev_idx]
                            ev_dw = _distinct_words(
                                f"{ev.get('title') or ''} {ev.get('description') or ''}")
                            if len(bring_dw & ev_dw) >= 2:
                                attached_idx = ev_idx
                                print(
                                    f"[v2 cross-attach desc] folding bring "
                                    f"{task!r} into event idx={ev_idx} via "
                                    f"description on {date} kid={kid!r}")
                                break
                        if attached_idx is not None:
                            break
            if attached_idx is None:
                # No covering event — keep bring as its own row.
                remaining_actions.append(a)
                continue
            # Attach the bring's display text to the matched event. Use
            # the raw item text (without the synthetic "Bring: " prefix
            # the actions pipeline prepends) so the renderer can render
            # its own "Bring:" label consistently. Fall back to the
            # prefixed task if the original item field isn't present
            # (e.g. action_items rows that already store "Bring: X" as
            # the canonical task text).
            raw_item = (a.get('item') or '').strip()
            if not raw_item:
                # Strip the synthetic "Bring: " prefix added in the
                # actions-build loop so the renderer's label doesn't
                # double up to "Bring: Bring: blanket".
                raw_item = task[len('Bring:'):].strip() if task.lower().startswith('bring:') else task

            # Trim a trailing "for <event-title-words>" clause when
            # the suffix substring-matches the event title (case-
            # insensitive). The bring is now rendered ONE LINE under
            # the event title, so "Bring: Blanket/mat and snacks for
            # Pre-K Picnic" stacked under "Pre-K Picnic in Sheep Meadow"
            # reads as redundant noise. Trimming gives the parent
            # "Bring: Blanket/mat and snacks" instead. Falls back to
            # the full text when no match.
            ev_dict = events[attached_idx]
            ev_title_lower = (ev_dict.get('title') or '').lower()
            import re as _re_bring
            m_for = _re_bring.search(r'\s+for\s+(.+?)\s*$', raw_item, _re_bring.IGNORECASE)
            if m_for and ev_title_lower:
                suffix = m_for.group(1).strip().lower()
                if suffix and suffix in ev_title_lower:
                    trimmed = raw_item[: m_for.start()].rstrip()
                    if trimmed:
                        raw_item = trimmed

            attached_list = ev_dict.setdefault('_attached_brings', [])
            attached_list.append(raw_item)
            print(
                f"[v2 cross-attach] nesting bring {raw_item!r} under "
                f"event idx={attached_idx} on {date} kid={kid!r}"
            )
        return remaining_actions, events

    def _v2_attach_rsvp_actions_to_events(self, actions: list, events: list) -> tuple:
        """Fold an RSVP/sign/register/return action into its matching event so
        they don't render as two near-identical rows (the founder's "Charlie's
        4th Birthday" event + "RSVP for Charlie's 4th Birthday Party" action,
        which Gmail then trims to a "•••"). Match is conservative: same date,
        same effective kid, and the action's core (minus a leading
        rsvp/sign/register/return/confirm verb) shares >=2 words AND >=60% of
        the shorter title with the event. Nested under the event via
        _attached_actions (info preserved as a sub-line), not rendered as a
        sibling. Returns (remaining_actions, events)."""
        if not actions or not events:
            return list(actions), events
        import re as _re_rsvp
        _VERB = _re_rsvp.compile(
            r"^(?:please\s+)?(?:rsvp(?:\s+(?:for|to|by))?|sign[\s-]?up(?:\s+for)?"
            r"|register\s+for|complete|submit|return|confirm|reply\s+to)\b", _re_rsvp.I)
        _STOP = {'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to', 'of', 'in',
                 'is', 'on', 'at', 'be', 'this', 'that', 'party', 'family',
                 'jack', 'lucie'}

        def _core_words(t):
            core = _VERB.sub('', (t or '')).strip()
            return set(self._v2_normalize_text(core).split()) - _STOP

        remaining = []
        for a in actions:
            aw = _core_words(a.get('task') or '')
            adate = (a.get('deadline') or '')[:10]
            akid = self._v2_effective_kid({'child': a.get('child'),
                                           'title': a.get('task')})
            matched = None
            if aw and adate:
                for e in events:
                    if (e.get('date') or '')[:10] != adate:
                        continue
                    if self._v2_effective_kid(e) != akid:
                        continue
                    ew = set(self._v2_normalize_text(e.get('title') or '').split()) - _STOP
                    shorter = min(len(aw), len(ew))
                    if shorter >= 2 and len(aw & ew) >= max(2, int(shorter * 0.6)):
                        matched = e
                        break
            if matched is not None:
                matched.setdefault('_attached_actions', []).append(a)
                print(f"[v2] folded RSVP action {a.get('task')!r} into event "
                      f"{matched.get('title')!r}")
            else:
                remaining.append(a)
        return remaining, events

    # CLASS 5: title tokens that carry no event identity — dropped before the
    # distinctive-token overlap test so a shared 'the'/'party'/'for' can't decide
    # an attachment.
    _COMPANION_STOP = frozenset({
        'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to', 'of', 'in', 'is',
        'on', 'at', 'be', 'this', 'that', 'your', 'our', 'my', 'party', 'event',
        'family', 'before', 'after', 'please', 'fill', 'out', 'form', 'complete',
        'confirm', 'rsvp', 'reply', 'sign', 'register', 'submit', 'return',
        'birthday', 'celebration', 'lesson', 'class', 'day', 'big',
    })

    def _v2_companion_tokens(self, text: str) -> set:
        """Distinctive lowercase word-set of a title/task, generic stopwords +
        the CLASS-5 companion stopwords removed. Used for the token-overlap test
        that decides which event an action attaches to."""
        toks = set(self._v2_normalize_text(text or '').split())
        return {t for t in toks if len(t) > 2 and t not in self._COMPANION_STOP}

    def _v2_fold_cancellation_companion(self, actions: list, events: list) -> tuple:
        """CLASS 5 (CANCELLATION_COMPANION_FOLD, default OFF) — GENERAL same-source
        companion attach. When an ACTION and an EVENT come from the SAME source
        email and the action is that event's companion to-do, the action ATTACHES
        to the event's card as its action line (via _attached_actions, keeping its
        own affordances incl. the future 'Did it') instead of rendering as a
        standalone row. Two founder anchors, ONE rule:
          - party+waiver: 'Ada's Big Day! (Birthday Party ...)' event + 'Fill out
            the venue waiver for the party ...' action, same source email.
          - cancellation+confirm: 'Lesson cancelled' event + 'Confirm attendance
            ...' action, same Story Time Chess thread.

        An action attaches to a same-source event (same/adjacent day, same
        effective kid) when ANY of:
          (1) the action shares a DISTINCTIVE token with the event title, OR
          (2) the action GENERICALLY references the event ('the party', 'before
              class', ...) — this alone attaches ONLY when the source has exactly
              ONE candidate event (no ambiguity), OR
          (3) the event is a cancellation/schedule-change (_CANCELLATION_EVENT_RE)
              and the action names a change/confirm companion.

        MULTI-EVENT GUARD: when the source email has 2+ candidate events, only the
        DISTINCTIVE-token match (1) decides — a generic-only reference does NOT
        mis-attach to the wrong event in a multi-event newsletter.

        Never attaches across two different kids (that's CLASS-3 territory; here
        the source + kid must agree). Standalone actions (no same-source event)
        are unchanged. Returns (remaining_actions, events). Fail-open."""
        if not _cancellation_companion_fold_enabled():
            return list(actions), events
        if not actions or not events:
            return list(actions), events
        try:
            def _sid(it):
                return (it.get('source_email_id') or it.get('gmail_id')
                        or '').strip()

            def _thread(it):
                return (it.get('thread_id') or it.get('threadId') or '').strip()

            def _adjacent(d1, d2):
                d1, d2 = (d1 or '')[:10], (d2 or '')[:10]
                if not d1 or not d2:
                    return False
                if d1 == d2:
                    return True
                try:
                    from datetime import datetime as _dt
                    a = _dt.strptime(d1, '%Y-%m-%d').date()
                    b = _dt.strptime(d2, '%Y-%m-%d').date()
                    return abs((a - b).days) <= 1
                except Exception:
                    return False

            remaining = []
            for a in actions:
                a_sid, a_th = _sid(a), _thread(a)
                a_date = (a.get('deadline') or a.get('date') or '')
                a_task = a.get('task') or ''
                a_kid = self._v2_effective_kid(
                    {'child': a.get('child') or a.get('child_name'),
                     'title': a_task})
                a_toks = self._v2_companion_tokens(a_task)
                a_generic_ref = bool(_ACTION_GENERIC_EVENT_REF_RE.search(a_task))

                # Candidate events: SAME source email (or thread), same/adjacent
                # day, same effective kid.
                cands = []
                for e in events:
                    same_source = bool(
                        (a_sid and a_sid == _sid(e))
                        or (a_th and a_th == _thread(e)))
                    if not same_source:
                        continue
                    if not _adjacent(a_date, e.get('date') or e.get('start_time')):
                        continue
                    if self._v2_effective_kid(e) != a_kid:
                        continue
                    cands.append(e)
                if not cands:
                    remaining.append(a)
                    continue

                # Score each candidate: distinctive-token overlap count.
                scored = []
                for e in cands:
                    overlap = len(a_toks & self._v2_companion_tokens(e.get('title') or ''))
                    is_cancel = bool(_CANCELLATION_EVENT_RE.search(e.get('title') or ''))
                    scored.append((overlap, is_cancel, e))
                scored.sort(key=lambda s: s[0], reverse=True)
                best_overlap, best_cancel, best = scored[0]

                match = None
                if best_overlap >= 1:
                    # (1) distinctive-token match wins, even with multiple events.
                    match = best
                elif len(cands) == 1:
                    # Single candidate: a generic reference (2) or a cancellation
                    # companion (3) attaches; otherwise leave it standalone.
                    only = cands[0]
                    if a_generic_ref or _CANCELLATION_EVENT_RE.search(only.get('title') or ''):
                        match = only
                # 2+ candidates with NO distinctive overlap -> ambiguous ->
                # never mis-attach (multi-event newsletter guard).

                if match is not None:
                    match.setdefault('_attached_actions', []).append(a)
                    print(f"[v2 companion-attach] folded action "
                          f"{a_task[:60]!r} under event {match.get('title')!r}")
                else:
                    remaining.append(a)
            return remaining, events
        except Exception as e:
            print(f"[v2 companion-attach] skipped (non-fatal): {e}")
            return list(actions), events

    def _v2_attach_linked_actions_to_events(self, actions: list, events: list) -> tuple:
        """B-7 render-side adoption. When the parser populated an
        action's related_event_title field, find the matching event in
        the current batch and attach the action to it instead of
        rendering it as a separate sibling card.

        Differs from _v2_attach_brings_to_events in match strategy:
          - brings: word-overlap heuristic on title text (same-date,
            same-kid, >= 50% shared word overlap)
          - linked actions: explicit string match on related_event_title
            -> event.title (case-insensitive, whitespace-trimmed)

        The explicit link is more reliable because it comes from the
        LLM that saw both items in the same email. We don't need to
        infer the relationship from text overlap.

        Returns (remaining_actions, annotated_events).

        Side effect: mutates input event dicts in-place by setting an
        `_attached_actions` list. Same justification as the bring
        helper: events are freshly built from DB rows each render and
        aren't shared across users/passes.

        Match rule: action.related_event_title.strip().lower() ==
        event.title.strip().lower(). When more than one event in the
        batch has that title (rare), pick the FIRST event by index.
        When the link names an event NOT present in the batch (e.g.
        the event got filtered out post-extract), the action falls
        through to the remaining_actions stream unchanged — the parent
        still sees the action, just not paired.
        """
        if not actions:
            return list(actions), events
        if not events:
            return list(actions), events

        # Build title -> first event index map (case-insensitive) and an
        # event_id -> index map (the stable Tier B link, preferred over title).
        title_to_event_idx: dict = {}
        id_to_event_idx: dict = {}
        for idx, e in enumerate(events):
            title = (e.get('title') or '').strip().lower()
            if title:
                title_to_event_idx.setdefault(title, idx)
            eid = (e.get('event_id') or '').strip()
            if eid:
                id_to_event_idx.setdefault(eid, idx)

        remaining_actions: list = []
        for a in actions:
            # Tier B stable link first: related_event_id -> event_id. Falls back to
            # the original related_event_title string match when no id link is set.
            ev_idx = None
            linked_id = (a.get('related_event_id') or '').strip()
            if linked_id:
                ev_idx = id_to_event_idx.get(linked_id)
            if ev_idx is None:
                linked_title = (a.get('related_event_title') or '').strip().lower()
                if not linked_title:
                    remaining_actions.append(a)
                    continue
                ev_idx = title_to_event_idx.get(linked_title)
            if ev_idx is None:
                remaining_actions.append(a)
                continue
            ev_dict = events[ev_idx]
            attached_list = ev_dict.setdefault('_attached_actions', [])
            attached_list.append(a)
            print(
                f"[v2 cross-attach] nesting linked action "
                f"task={(a.get('task') or '')[:60]!r} under event "
                f"idx={ev_idx} title={ev_dict.get('title')!r} "
                f"(LLM link)"
            )
        return remaining_actions, events

    def _v2_clustering_enabled(self) -> bool:
        """Bug 2 — event clustering allowlist gate. Returns True only
        when the user is on EVENT_CLUSTER_ALLOWLIST AND the global
        env-var kill switch is not flipped. Two independent gates
        because allowlist mistakes happen and the env var lets the
        founder pause clustering from the Render dashboard without a
        redeploy. Same shape as the LUP gate."""
        if not self.user_id or not self.db:
            return False
        if not _event_clustering_globally_enabled():
            return False
        try:
            user = self.db.get_user(self.user_id) or {}
            email = (user.get('email') or '').lower().strip()
            return email in EVENT_CLUSTER_ALLOWLIST
        except Exception as e:
            print(f"[event-clustering gate] user lookup failed: {e}")
            return False

    def _v2_build_kid_sender_cohort(self, events: list) -> dict:
        """Build per-kid sender cohort sets for this digest's clustering
        pass. Returns dict mapping lowercased kid first-token to set
        of normalized sender addresses (output of event_clustering.
        _normalize_sender) we've previously seen email about that kid.

        The cohort signal works because school/activity emails about a
        kid are typically authored by a recurring set of teachers, room
        parents, and P+T volunteers. Two events on the same date from
        senders we've seen email about the SAME kid before are almost
        certainly the same happening regardless of title wording.

        Source: pending_events table. We pull every row for this user
        in the past COHORT_LOOKBACK_DAYS (90), group by child_name,
        collect source_sender values. The pool naturally includes the
        sender of every event in `events` (because main.py wrote them
        through add_pending_event already), so a digest never has to
        rely on its own first-week-of-signup data to bootstrap.

        Skipped: generic-kid rows (Family / Unknown / Both) — cohort
        signal is per-kid, not household-level. Personal-host senders
        (gmail / yahoo / etc) ARE included; the cohort still tells us
        "Aunt Sarah at gmail has emailed about Jack 12 times in 90
        days" which is a strong same-kid signal.

        Failure mode: any DB exception → empty dict → cohort pass
        does nothing (clustering falls back to title-only).
        """
        if not self.db or not self.user_id:
            return {}
        try:
            from event_clustering import (
                _normalize_sender, COHORT_LOOKBACK_DAYS
            )
        except Exception as e:
            print(f"[cohort] import failed: {e}")
            return {}
        # Heads-up for future debuggers: pending_events rows are already
        # post-fuzzy-dedup (see add_pending_event). If two senders sent
        # the SAME-titled email about the same kid on the same date, they
        # collapse to ONE row with whichever sender add_pending_event
        # saw first. That makes the cohort appear smaller than the raw
        # email-history would suggest. Acceptable for v1; revisit if
        # cohort signal looks weaker than expected in prod telemetry.
        out: dict = {}
        try:
            import sqlite3 as _sqlite3
            with self.db._connection() as conn:
                conn.row_factory = _sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    """SELECT child_name, source_sender
                       FROM pending_events
                       WHERE user_id = ?
                         AND COALESCE(source_sender, '') != ''
                         AND COALESCE(child_name, '') != ''
                         AND created_at >= date('now', ?)""",
                    (self.user_id, f'-{COHORT_LOOKBACK_DAYS} days')
                )
                for row in cur.fetchall():
                    kid_raw = (row['child_name'] or '').strip().lower()
                    if not kid_raw or kid_raw in ('family', 'unknown', 'both'):
                        continue
                    kid_first = kid_raw.split()[0]
                    sender_key = _normalize_sender(row['source_sender'])
                    if not sender_key:
                        continue
                    out.setdefault(kid_first, set()).add(sender_key)
        except Exception as e:
            print(
                f"[cohort] kid-cohort lookup failed (passthrough): "
                f"exc_type={type(e).__name__} exc={e!r}"
            )
            return {}
        if out:
            total_senders = sum(len(v) for v in out.values())
            print(
                f"[cohort] built per-kid cohort for user={self.user_id[:8]}: "
                f"{len(out)} kids, {total_senders} senders total"
            )
        return out

    def _v2_apply_event_clustering(self, events: list) -> list:
        """Cluster same-day same-theme same-school events into one
        synthetic event with a 'from N source emails' badge. Returns
        a new events list of the same shape as the input. When
        clustering is disabled or no merges happen, returns events
        unchanged.

        The synthetic event picks:
          - title: the LONGEST title in the cluster (most descriptive)
          - date / start_time / end_date: from the canonical event
          - child: comma-separated union of all distinct child names
            in the cluster (renders as multiple kid pills via the
            existing _v2_kid_pill comma-split behavior)
          - gmail_id / source_subject / source_sender: from the
            canonical event (longest-title proxy; step 3 will switch
            to most-recent-received_at when we wire dismiss)
          - _cluster_member_count: len(cluster) — read by
            _v2_render_event_row to append the source-count badge
          - _cluster_member_titles: list of all titles (one per
            source) — kept for step 3's dismiss-propagation work and
            optional future expander UI

        Singletons pass through with _cluster_member_count == 1
        (renderer treats this identically to a non-clustered row).

        Failure mode: any exception falls back to the unclustered
        events list. Logged so we can spot persistent failures.
        """
        if not events or not self._v2_clustering_enabled():
            return events
        try:
            from event_clustering import (
                cluster_events, apply_sender_cohort_clusters
            )
            clusters = cluster_events(events)
            # Step 5 — sender-cohort signal. Build the per-kid cohort
            # from this user's historical pending_events, then apply
            # the cohort signal as a SECOND merge pass on top of the
            # theme-anchor clusters. Catches Alix's "Field Day and
            # Picnics" / "Grade-Level Picnics in Central Park" pair
            # and Rachel's Pre-K cafeteria trio where titles don't
            # share a multi-word theme phrase but the senders all
            # belong to the kid's school community. Failures here are
            # non-fatal — fall through to title-only clustering.
            try:
                cohort_by_kid = self._v2_build_kid_sender_cohort(events)
                if cohort_by_kid:
                    clusters = apply_sender_cohort_clusters(
                        clusters, cohort_by_kid
                    )
            except Exception as e:
                print(
                    f"[event-clustering cohort] passthrough on cohort-cluster "
                    f"failure: exc_type={type(e).__name__} exc={e!r}"
                )
        except Exception as e:
            print(
                f"[event-clustering] cluster_events failed (passthrough): "
                f"exc_type={type(e).__name__} exc={e!r}"
            )
            return events

        if not clusters:
            return events

        out: list = []
        for cluster in clusters:
            if len(cluster) <= 1:
                # Singleton — pass through untouched. Don't add
                # _cluster_member_count so existing renderer logic
                # behaves identically for non-clustered rows.
                out.extend(cluster)
                continue
            # Multi-event cluster — build the synthetic canonical event.
            canonical = max(
                cluster,
                key=lambda e: len((e.get('title') or '').strip()),
            )
            # TODO (Bug 2 step 3): the synthetic event reuses the
            # canonical's event_id, which means Edit / Dismiss / Who's
            # got it? affordances only act on that single row. Other
            # cluster members survive until step 3 extends the signed
            # dismiss URL to carry a list of event_ids and propagate.
            # If a parent dismisses the cluster row before step 3
            # ships, the non-canonical members remain in pending_events
            # and re-render solo on the next digest. Track failures via
            # the print log in cluster_events; do not let step 3 slip
            # past one digest cycle.
            # Union of distinct, non-empty kid names. Preserve first-
            # seen order so pill ordering is deterministic across
            # renders (the kid_pill renderer reads comma-split values).
            kids_seen: set = set()
            kids_order: list = []
            for ev in cluster:
                kid = (ev.get('child') or '').strip()
                if not kid or kid.lower() in kids_seen:
                    continue
                kids_seen.add(kid.lower())
                kids_order.append(kid)
            kids_joined = ','.join(kids_order) if kids_order else (
                canonical.get('child') or 'Family'
            )
            synthetic = dict(canonical)
            synthetic['child'] = kids_joined
            synthetic['_cluster_member_count'] = len(cluster)
            synthetic['_cluster_member_titles'] = [
                (ev.get('title') or '').strip() for ev in cluster
            ]
            # Preserve the underlying event_ids so step 3 (dismiss
            # propagation) can resolve every row in the cluster from
            # the signed-link payload alone — no new DB table needed.
            synthetic['_cluster_member_event_ids'] = [
                ev.get('event_id') or ev.get('id') or ''
                for ev in cluster
            ]
            # Telemetry: which signal caused this merge?
            # cluster_events tags theme merges; apply_sender_cohort_
            # clusters tags cohort merges. Both stamp the first event
            # of the cluster. Default to 'theme' when unset (legacy /
            # cohort-pass-skipped multi-event clusters).
            merge_source = cluster[0].get('_merge_source') or 'theme'
            synthetic['_merge_source'] = merge_source
            # Fold markers (2026-06-12, jpkafenbaum SchoolDoc defect): a
            # cluster that absorbs a same-source same-day pile IS the
            # compaction — but it ran BEFORE _v2_fold_same_source_day (which
            # then sees too few residual rows to fold), so the render carried
            # NO data-dn-fold marker and the safety gate's unfolded_source
            # check fired on a pile the cluster had actually compacted.
            # Stamp the marker for every (source, day) among the members,
            # using THE shared keyer (digest_safety_gate.source_identity /
            # source_day) so cluster, fold and gate can never disagree.
            # _v2_render_event_row emits them on the cluster badge.
            try:
                from digest_safety_gate import (source_identity as _cl_sid,
                                                source_day as _cl_day)
                _cl_marks = set()
                for ev in cluster:
                    _src = _cl_sid(ev)
                    _day = _cl_day(ev, 'event')
                    if _src and _day:
                        _cl_marks.add(fold_source_marker(_src, _day))
                if _cl_marks:
                    synthetic['_fold_markers'] = sorted(
                        set(synthetic.get('_fold_markers') or []) | _cl_marks)
            except Exception as _cl_e:
                print(f"[event-clustering] fold-marker stamp skipped "
                      f"(non-fatal): {_cl_e}")
            print(
                f"[event-clustering] cluster size={len(cluster)} "
                f"source={merge_source} kids={kids_joined!r} "
                f"date={(canonical.get('date') or '')[:10]!r} "
                f"canonical_title={(canonical.get('title') or '')[:50]!r}"
            )
            out.append(synthetic)
        return out

    def _v2_dedup_exact_datetime(self, events: list) -> list:
        """Collapse events that are the SAME kid + SAME date + SAME explicit TIME --
        the same real event captured several times with different titles (e.g. an
        orthodontist's scheduling thread: one good title, one vague). Keeps the
        richest title, drops the rest. Order-preserving. High-confidence: a kid
        can't be in two places at the same minute.

        ALL-DAY rows are NOT merged here. Without a shared clock time two same-day
        same-kid rows could be two genuinely different events (two birthday parties,
        two field trips) -- merging them silently drops one (Allison Rothbart P0,
        2026-06-06). Same-event all-day rows are handled upstream by
        event_consolidation, which is sender- and title-aware. Dateless events and
        singletons are never merged; a timed event never merges with an all-day one
        (different buckets)."""
        if not events:
            return events
        import re as _re
        from collections import OrderedDict as _OD

        def _kid(e):
            return (e.get('child') or e.get('child_name') or 'family').strip().lower()

        def _bucket(e):
            s = (e.get('date') or e.get('start_time') or '')
            date = s[:10]
            m = _re.search(r'\b(\d{1,2}):(\d{2})', s)
            return (date, f'{m.group(1)}:{m.group(2)}' if m else 'allday')

        def _score(e):
            t = (e.get('title') or '').strip()
            sc = len(t)
            if t.lower().startswith('appointment'):
                sc -= 40   # a bare "Appointment ..." title is the vague one
            return sc

        groups = _OD()
        for e in events:
            groups.setdefault((_kid(e), _bucket(e)), []).append(e)
        survivors = set()
        for (kid, bucket), g in groups.items():
            # Keep all when: singleton, no date, OR all-day (no explicit clock time
            # -> can't be confident it's the same event; never silently drop one).
            if len(g) == 1 or not bucket[0] or bucket[1] == 'allday':
                for e in g:
                    survivors.add(id(e))
            else:
                survivors.add(id(max(g, key=_score)))
        return [e for e in events if id(e) in survivors]

    def _v2_dedup_schedule_changes(self, schedule_changes: list) -> list:
        """Collapse EXACT-duplicate schedule changes, nothing more. Issue #4: a
        digest showed three DOE-bus rows where two were the same change (shared
        event_id) re-rendered. A schedule change is the highest-stakes row in the
        digest, so we ONLY merge true duplicates and NEVER hide a distinct change:
          - same non-empty event_id  -> same persisted change, or
          - identical change-text on the same date (catches dupes with no id).
        When duplicates collide, the RICHER row wins (one carrying a new_time beats
        one without). Order-preserving."""
        if not schedule_changes:
            return schedule_changes

        def _norm(s):
            return ' '.join((s or '').lower().split())

        def _richness(r):
            # Only a corrected new_time earns a swap; otherwise first-seen wins so
            # a noisier "(reminder)" variant never displaces the clean original.
            return 1 if (r.get('new_time') or '').strip() else 0

        keep_by_key = {}   # dedup key -> index into `out`
        out = []
        for sc in schedule_changes:
            eid = (sc.get('event_id') or '').strip()
            date = (sc.get('date') or '')[:10]
            key = ('id', eid) if eid else ('txt', date, _norm(sc.get('change')))
            if key in keep_by_key:
                idx = keep_by_key[key]
                # Keep whichever row is richer (prefer the one with a new_time).
                if _richness(sc) > _richness(out[idx]):
                    out[idx] = sc
                continue
            keep_by_key[key] = len(out)
            out.append(sc)
        return out

    def _v2_dedup_actions(self, actions: list) -> list:
        """Drop later actions whose word-set overlaps ≥60% with an earlier
        action for the same kid. Order-preserving: action_items come first,
        items_to_bring second, so action_items always 'win'.

        GUARD (2026-06-03): generic event words ('rsvp', 'birthday', 'party',
        'form', 'sign'...) alone are enough to clear 60% overlap, which
        collapsed DIFFERENT parties — "RSVP to Mia's party" and "RSVP to Jack's
        party" share {rsvp, birthday, party} and only the NAME differs. So when
        both actions carry DISTINCTIVE (non-generic) tokens that do NOT overlap,
        they're different subjects and are never collapsed. Caught by the noise
        harness hiding 6 of 7 distinct RSVPs."""
        STOP = {
            'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to',
            'of', 'in', 'is', 'on', 'at', 'be', 'this', 'that',
        }
        GENERIC = {
            'rsvp', 'birthday', 'party', 'invitation', 'invite', 'invited',
            'open', 'reply', 'respond', 'sign', 'signup', 'register', 'form',
            'celebration', 'bring', 'send', 'return', 'complete', 'submit',
            'pay', 'confirm', 'fill', 'out', 'your', 'please',
        }
        seen = []  # (kid_lower, word_set, distinctive_set)
        deduped = []
        # EXACT-text belt (2026-06-12 spot-check, karina.rousou x5 reminder
        # spam): five daily reminder emails stored the same task verbatim,
        # and when their kid attribution drifted (some rows 'Elias', some
        # 'Family') the same-kid fuzzy pass below kept every copy. Two rows
        # whose FULL normalized text + deadline date are identical are the
        # same to-do when their kids match OR one side is generic
        # (Family/empty/unknown) — collapse, keeping the specific kid on the
        # survivor. Two DIFFERENT specific kids with the same text stay
        # separate (a per-kid task is per-kid).
        _GENERIC_KIDS = ('', 'family', 'unknown', 'both')
        exact_seen = {}  # (norm_text, deadline_date) -> list of kept dicts
        def _exact_dup(a, kid):
            key = (self._v2_normalize_text(a.get('task') or ''),
                   (a.get('deadline') or '')[:10])
            if not key[0]:
                return False
            for prev in exact_seen.get(key, []):
                prev_kid = ((prev.get('child') or '') or 'family').lower()
                if prev_kid == kid:
                    return True
                if kid in _GENERIC_KIDS:
                    return True
                if prev_kid in _GENERIC_KIDS:
                    # survivor inherits the specific kid attribution
                    prev['child'] = a.get('child')
                    return True
            exact_seen.setdefault(key, []).append(a)
            return False
        for a in actions:
            kid = ((a.get('child') or '') or 'family').lower()
            if _exact_dup(a, kid):
                continue
            # Drop single-char LETTER tokens: a possessive ("Mia's") normalizes
            # to "mia s", and the orphan "s" is a shared distinctive token that
            # defeats the different-subject guard below. KEEP single DIGITS —
            # they discriminate a series ("Slot 1" vs "Slot 2", "Week 3" vs
            # "Week 4", "Grade 5"); dropping them would collapse the series.
            words = {t for t in self._v2_normalize_text(a.get('task')).split()
                     if len(t) > 1 or t.isdigit()} - STOP
            if not words:
                deduped.append(a)
                continue
            distinctive = words - GENERIC
            is_dup = False
            for prev_kid, prev_words, prev_distinct in seen:
                if prev_kid != kid:
                    continue
                # Different distinctive subjects (Mia's party vs Jack's party)
                # are never the same to-do, however much generic overlap.
                if distinctive and prev_distinct and not (distinctive & prev_distinct):
                    continue
                # A DIFFERING NUMBER is a series discriminator ("Slot 1" vs
                # "Slot 2", "Camp Week 3" vs "Week 4") — never collapse across
                # it even when the rest of the words match.
                if any(t.isdigit() for t in (words ^ prev_words)):
                    continue
                shorter = min(len(words), len(prev_words))
                if shorter < 2:
                    continue
                overlap = len(words & prev_words)
                if overlap >= max(2, int(shorter * 0.6)):
                    is_dup = True
                    break
            if not is_dup:
                deduped.append(a)
                seen.append((kid, words, distinctive))
        return deduped

    def _v2_promote_near_term_kids(self, coming_up, cap, kid_names=None, today_str=None):
        """Cap 'Looking ahead' WITHOUT dropping near-term kid events. The plain
        chronological [:cap] cut real upcoming kid events when earlier-dated
        family items filled the slots. Guarantee every near-term (<=14d)
        kid-attributed event is kept (up to the cap), fill remaining slots
        chronologically, then return in chronological order. kid_names/today_str
        are injectable for tests; in prod they come from the roster + local
        clock. Fail-safe: any error -> plain chronological cap."""
        try:
            if len(coming_up) <= cap:
                return list(coming_up)
            if kid_names is None:
                kid_names = {(c.get('name') or '').strip().lower()
                             for c in (self.db.get_user_children(self.user_id) or [])
                             if c.get('name')}
            if today_str is None:
                today_str = self._v2_now_local().strftime('%Y-%m-%d')
            from datetime import datetime as _dt, timedelta as _td
            horizon = (_dt.strptime(today_str, '%Y-%m-%d') + _td(days=14)).strftime('%Y-%m-%d')

            def _near_term_kid(e):
                d = (e.get('date') or '')[:10]
                if not d or d > horizon:
                    return False
                return self._v2_effective_kid(e) in kid_names

            def _is_camp(e):
                # Camp events are the value prop — never let a flood of near-term
                # Family/school items (end-of-year newsletters, registration
                # blasts) crowd the camp first day / bus / theme days out of the
                # cap. Protect them like near-term kid events. (Already in the
                # 30-day horizon here; day-camp floods are pre-deferred upstream
                # by _v2_defer_day_camp_flood for registered camps.)
                # Honor the trustworthy camp signal (sender OR high-precision title)
                # too: real camp rows are sometimes stored activity_type=NULL (the
                # bidirectional tag defect) or relayed via a non-camp platform sender
                # — they must still be protected from the cap (Fix #2, 2026-06-04).
                return ((e.get('activity_type') or '').strip().lower() == 'camp'
                        or _is_camp_row(e))

            def _protected(e):
                return _near_term_kid(e) or _is_camp(e)

            must = [e for e in coming_up if _protected(e)]
            rest = [e for e in coming_up if not _protected(e)]
            kept = must[:cap]
            for e in rest:
                if len(kept) >= cap:
                    break
                kept.append(e)
            return sorted(kept, key=lambda e: (e.get('date') or ''))
        except Exception as _e:
            print(f"[v2 coming-up promote] failed, plain cap: {_e}")
            return list(coming_up)[:cap]

    def _v2_byte_cap_coming_up(self, coming_up_capped, used_bytes, budget=72000):
        """NEVER-CLIP: trim far-future Coming Up rows so the rendered email stays
        under Gmail's ~102KB clip threshold.

        The fixed per-section caps (REST_EVENTS_CAP/COMING_UP_CAP=30) can sum
        past 102KB on high-volume households — Becky's 29-row digest hit ~120KB
        because context-subtitle rows run ~3-4KB each, so a row COUNT cap can't
        guarantee the byte ceiling. coming_up_capped is chronological (soonest
        first), so trimming from the END drops the farthest-future, lowest-value
        "nice to know" rows first. Always keeps at least one row. Returns
        (kept_list, trimmed_count); trimmed_count feeds the "+N more on your
        family timeline" overflow link, and near-term (<=14d) items are re-added
        by the completeness floor regardless, so this never costs a real
        near-term event. Fail-open: any error returns the input unchanged.

        NEUTRALIZED 2026-06-10 — superseded by the final byte-budget pass
        (_v2_enforce_final_byte_budget) after a reviewer caught this soft cap
        trimming NEAR-TERM (~5 days out) coming-up rows with NO signpost: when
        today+rest bytes alone exceeded the 72KB budget it trimmed all but the
        first coming-up row, the "+N more" overflow link had been retired
        (_v2_overflow_link returns ''), and the completeness floor only rescues
        items mirrored in parsed_data['coming_up']. The docstring's promises
        above were no longer true. The final pass measures the REAL shipped
        bytes, protects everything <=14d, trims farthest-first with an accurate
        signpost, and fails open — making this earlier guess-based pass
        redundant and unsafe. Kept as a no-op (function + call sites intact)
        for one release as the rollback seam; the legacy body is preserved
        unreachable below. Retire fully next release."""
        return (list(coming_up_capped) if coming_up_capped else []), 0
        try:
            if not coming_up_capped:
                return list(coming_up_capped), 0
            used = used_bytes
            kept = []
            # Camp protection (Fix #1, confirmed live 2026-06-04): a camp's soonest
            # dates (start date, first bus) must survive even when they fall in the
            # far-future tail that this cap trims and the <=14d completeness floor
            # below cannot recover. Reserve up to PER_CAMP_RESERVE rows per camp,
            # keyed on the trustworthy camp-SENDER signal (never activity_type).
            # Bounded by HARD_CEIL so the reservation can NEVER push the body past
            # Gmail's ~102KB clip (which would silently truncate the bottom — a new
            # drop). The list is chronological, so "soonest per camp" falls out
            # naturally, and a day-camp's far-future theme-day flood still overflows
            # to the "+N more" link.
            PER_CAMP_RESERVE = 3
            HARD_CEIL = 98000
            camp_kept = {}
            for e in coming_up_capped:
                row_bytes = len(self._v2_render_event_row(e))
                key = _camp_group_key(e)
                if kept and used + row_bytes > budget:
                    # Over the soft budget: keep ONLY the soonest reservable camp
                    # rows (under the per-camp cap and the hard byte ceiling); all
                    # other far-future rows overflow. Keep scanning — do not break —
                    # so a camp row sitting behind trimmed non-camp rows survives.
                    if (key and camp_kept.get(key, 0) < PER_CAMP_RESERVE
                            and used + row_bytes <= HARD_CEIL):
                        used += row_bytes
                        kept.append(e)
                        camp_kept[key] = camp_kept.get(key, 0) + 1
                    continue
                used += row_bytes
                kept.append(e)
                if key:
                    camp_kept[key] = camp_kept.get(key, 0) + 1
            return kept, max(0, len(coming_up_capped) - len(kept))
        except Exception as _e:
            print(f"[v2 never-clip byte cap] failed, no trim: {_e}")
            return list(coming_up_capped), 0

    # Final hard target for the fully-assembled email. Gmail clips at ~102KB
    # including headers; 95KB of body leaves real headroom.
    FINAL_BYTE_BUDGET = 95000

    def _v2_enforce_final_byte_budget(self, html_out, la_rows, budget=None,
                                      tw_rows=None, gs_rows=None):
        """NEVER-CLIP, final pass (2026-06-10 QA defect 5): measure the FINAL
        assembled email and trim only far-future Looking Ahead rows until it
        fits under the budget.

        The earlier _v2_byte_cap_coming_up is a soft first pass: it measures
        only today + rest-of-week row bytes, so the shell, tips, schoolwide
        block, hidden footer, completeness-floor re-adds and — critically —
        far-future to-dos (late_actions, which it neither counts nor caps)
        could still push the FINAL render past Gmail's ~102KB clip (3 accounts
        clipped on 2026-06-10). This pass closes that gap: it operates on the
        real output bytes.

        la_rows is the list of (date_key, exact_rendered_row_html) captured at
        Looking Ahead render time. Trim ladder (2026-06-11, after 3 accounts
        STILL shipped >102KB with the original single-tier pass):

          Tier 1: rows dated beyond today+14d, farthest-future first
                  (the original pass).
          Tier 2: only if tier 1 wasn't enough — the REMAINING dated Looking
                  Ahead rows (within 14d but, by section construction, beyond
                  this calendar week), again farthest-first. Camp season puts
                  the whole flood inside 14 days, so a pass that refuses to
                  touch those rows ships a clipped email — and Gmail's clip
                  silently cuts the BOTTOM (hidden-items footer, unsubscribe),
                  which is strictly worse than a signposted trim.
          Tier 3 (2026-06-11 pm, after 3 customer digests were HELD at
                  107/121/133KB and the auto-rerun re-failed): only if tiers
                  1-2 weren't enough — This-Week rows (tw_rows) and dated
                  General-School/Schoolwide lines (gs_rows), farthest date
                  first, NEVER rows dated today or tomorrow. During camp
                  season the bulk of a whale digest sits inside this calendar
                  week, so a ladder that stops at Looking Ahead has nothing
                  left to trim and the safety gate (correctly) holds the
                  digest. Trimmed rows are replaced by ONE honest signpost
                  ("+N more this week" linking to the family timeline at
                  /history — the same surface the old never-clip cap pointed
                  at), so the content stays reachable, not lost.

        Today and Tomorrow rows are never trimmed by ANY tier (tier 3 filters
        them out by date); undated ('9999') rows stay protected too. If
        today+tomorrow alone exceed the budget, the digest ships oversized
        with a loud log — unchanged last resort. Trimmed rows are signposted,
        never silently dropped: the items live in the durable store and
        re-enter as their dates approach or volume drops. Fail-open on any
        error.

        CAMP RESERVE (2026-06-14, harm-reduction soak): a far-future *camp
        start date* is higher-value than a generic far-future row, but tier 1
        trimmed it farthest-first like any other. Within the FAR group only,
        the soonest CAMP_RESERVE_PER_GROUP rows per camp (keyed on the row's
        camp group key, captured in the row_sink) are reordered to trim LAST —
        after every generic far row, but still before the within-14d `nearer`
        rows. This is a trim-ORDER change, not a hard exclusion: reserved camp
        rows stay in the candidate list, so if trimming literally everything
        else still isn't enough they too get trimmed. The reserve therefore
        can never block the email from fitting (the never-clip guarantee +
        tiers 2-5 are untouched); it just sacrifices generic far-future rows
        before camp start dates. la_rows entries may be (key, html) or
        (key, html, camp_key); the camp key is None for non-camp rows and for
        the older 2-tuple callers.
        """
        if budget is None:
            budget = self.FINAL_BYTE_BUDGET
        size = len(html_out.encode('utf-8'))
        if size <= budget:
            return html_out
        from datetime import datetime as _dt, timedelta as _td
        today_str = self._v2_now_local().strftime('%Y-%m-%d')
        try:
            near_cut = (_dt.strptime(today_str, '%Y-%m-%d')
                        + _td(days=14)).strftime('%Y-%m-%d')
        except Exception:
            near_cut = today_str
        def _unpack(entry):
            # Tolerate (key, html), (key, html, camp_key) and
            # (key, html, camp_key, prio_key) sink shapes.
            k = entry[0]
            row = entry[1]
            camp = entry[2] if len(entry) >= 3 else None
            prio = entry[3] if len(entry) >= 4 else None
            return k, row, camp, prio

        dated = [_unpack(e) for e in (la_rows or [])]
        dated = [c for c in dated if c[0] and c[0] != '9999' and c[1]]
        # Tier 1 candidates first (beyond 14d), then tier 2 (the remaining
        # dated Looking Ahead rows). The loop walks them in order, so near-cut
        # rows are only touched when trimming every far-future row still wasn't
        # enough.
        far = [c for c in dated if (c[0] or '')[:10] > near_cut]
        nearer = [c for c in dated if (c[0] or '')[:10] <= near_cut]
        if self._cap_priority_on():
            # PRIORITY TRIM ORDER (task #4): drop LOWEST priority first, then
            # farthest date. The _v2_item_priority key (c[3]) is a tuple where
            # LOWER == more important AND its 2nd element is the row's date
            # ascending, so a plain DESCENDING sort of that tuple yields
            # exactly "least-important, farthest-date first" — a generic far
            # row is sacrificed before a far money / medical / camp-START row.
            # This SUBSUMES the CAMP_RESERVE_PER_GROUP block (camp-start rows
            # carry a dedicated priority tier). far is still trimmed fully
            # before nearer, preserving the near-term protection.
            def _prio_of(c):
                return c[3] if c[3] is not None else (0, '9999-99-99', 2, 1)
            far.sort(key=_prio_of, reverse=True)
            nearer.sort(key=_prio_of, reverse=True)
            cands = far + nearer
        else:
            # Legacy farthest-date-first order + camp reserve (byte-identical
            # to today when CAP_PRIORITY_ENABLED is off).
            far_sorted = sorted(far, key=lambda x: x[0], reverse=True)
            nearer = sorted(nearer, key=lambda x: x[0], reverse=True)
            # Camp reserve: among FAR rows, keep the soonest N per camp out of
            # the generic farthest-first trim — they go to the END of the far
            # group (trimmed only if every generic far row wasn't enough), so a
            # camp start date survives in the body while generic far rows are
            # sacrificed first. Walk far rows soonest-first to pick the soonest
            # per camp; still bounded — reserved rows stay trimmable as the last
            # far-tier step, so the reserve never blocks fit.
            CAMP_RESERVE_PER_GROUP = 2
            _camp_seen: dict = {}
            far_trimmable, far_reserved = [], []
            for c in sorted(far, key=lambda x: x[0]):       # soonest-first
                ck = c[2]
                if ck and _camp_seen.get(ck, 0) < CAMP_RESERVE_PER_GROUP:
                    _camp_seen[ck] = _camp_seen.get(ck, 0) + 1
                    far_reserved.append(c)
                else:
                    far_trimmable.append(c)
            far_trimmable.sort(key=lambda x: x[0], reverse=True)   # farthest-first
            far_reserved.sort(key=lambda x: x[0], reverse=True)
            cands = far_trimmable + far_reserved + nearer
        placeholder = '<!--dn-final-trim-signpost-->'
        # Once anything is trimmed, the "+N more" signpost is inserted — leave
        # headroom for it so the FINAL size (signpost included) fits the budget.
        SIGNPOST_RESERVE = 250
        trimmed = 0
        for _entry in cands:
            row = _entry[1]
            if size <= budget - (SIGNPOST_RESERVE if trimmed else 0):
                break
            if row not in html_out:
                continue
            html_out = html_out.replace(row, placeholder if trimmed == 0 else '', 1)
            trimmed += 1
            size = len(html_out.encode('utf-8'))
        if trimmed:
            # The farthest-future row is positionally LAST in the section, so
            # the signpost lands at the bottom of Looking Ahead.
            signpost = (
                '<tr><td style="font-family:Nunito,sans-serif;font-size:13px;'
                'font-weight:600;color:#8a8a94;padding:12px 0 4px 0;">'
                f'+{trimmed} more coming up. They\'ll appear here as the '
                'dates get closer.</td></tr>'
            )
            html_out = html_out.replace(placeholder, signpost, 1)
            size = len(html_out.encode('utf-8'))
            print(f"[v2 final byte budget] trimmed {trimmed} far-future "
                  f"Looking Ahead row(s); final {size} bytes (budget {budget})")
        # Tier 3: This-Week + dated General-School rows, farthest-first,
        # never today/tomorrow. See the trim-ladder docstring above.
        if size > budget:
            try:
                tomorrow_str = (_dt.strptime(today_str, '%Y-%m-%d')
                                + _td(days=1)).strftime('%Y-%m-%d')
            except Exception:
                tomorrow_str = today_str
            cand3 = [(c[0], c[1]) for c in
                     (list(tw_rows or []) + list(gs_rows or []))
                     if c[0] and c[0] != '9999' and c[1]
                     and (c[0] or '')[:10] > tomorrow_str]
            cand3.sort(key=lambda x: x[0], reverse=True)
            placeholder3 = '<!--dn-final-trim-week-signpost-->'
            WEEK_SIGNPOST_RESERVE = 450
            trimmed3 = 0
            first3_is_tr = False
            for _k, row in cand3:
                if size <= budget - (WEEK_SIGNPOST_RESERVE if trimmed3 else 0):
                    break
                if row not in html_out:
                    continue
                if trimmed3 == 0:
                    first3_is_tr = row.lstrip().lower().startswith('<tr')
                html_out = html_out.replace(
                    row, placeholder3 if trimmed3 == 0 else '', 1)
                trimmed3 += 1
                size = len(html_out.encode('utf-8'))
            if trimmed3:
                # The farthest-future row sits positionally LAST in its
                # section, so the signpost lands at the section's bottom.
                # Shape matches the first trimmed row's context: a <tr>
                # inside the This-Week table, a <div> inside the compact
                # General School block. No em-dash (house rule).
                inner3 = (
                    f'+{trimmed3} more this week. '
                    f'<a href="{self.base_url}/history" '
                    f'style="color:#4A7AE5;font-weight:700;'
                    f'text-decoration:none;">See your full week</a>'
                )
                style3 = ('font-family:Nunito,sans-serif;font-size:13px;'
                          'font-weight:600;color:#8a8a94;')
                if first3_is_tr:
                    signpost3 = (f'<tr><td style="{style3}'
                                 f'padding:12px 0 4px 0;">{inner3}</td></tr>')
                else:
                    signpost3 = (f'<div style="{style3}'
                                 f'margin:12px 0 4px 0;">{inner3}</div>')
                html_out = html_out.replace(placeholder3, signpost3, 1)
                size = len(html_out.encode('utf-8'))
                print(f"[v2 final byte budget] tier 3 trimmed {trimmed3} "
                      f"this-week/schoolwide row(s) behind the full-week "
                      f"link; final {size} bytes (budget {budget})")
        if size > budget:
            print(f"[v2 final byte budget] still {size} bytes after trimming "
                  f"(budget {budget}) — Today/Tomorrow and undated rows are "
                  f"never trimmed")
        return html_out

    def _v2_compact_rerender_if_needed(self, html_out, parsed_data,
                                       email_count):
        """Tier 4 of the never-clip ladder (2026-06-12): emergency COMPACT
        re-render. Never hide — densify.

        Trigger: the byte-budget pass (tiers 1-3) is STILL over
        FINAL_BYTE_BUDGET, which means the near-term content alone (Today +
        Tomorrow + protected rows the ladder rightly refuses to trim)
        exceeds the budget — the exact shape that HELD three customer
        digests on 2026-06-12 (113/145/154KB of today+tomorrow camp rows).

        Action: re-run _generate_html_v2's assembly ONCE with
        self._v2_compact_mode set. Compact rows keep the date eyebrow,
        title, kid pill, cluster badge and the full affordance row; the
        why/description line is dropped and fold sub-line stacks cap at the
        FIRST line + a '+N more details · See email' signpost. Every item
        that rendered as a row still renders as a row — nothing is removed.
        The recursive pass runs the same tiers 1-3 budget on its own output
        and can NOT re-enter tier 4 (the flag is the recursion guard), so
        this is exactly one extra render.

        If even the compact render exceeds the budget, the smaller render
        ships oversized with a loud log — the unchanged last resort.
        Fail-open: any error returns the original render."""
        try:
            size = len((html_out or '').encode('utf-8'))
            if size <= self.FINAL_BYTE_BUDGET:
                return html_out
            if getattr(self, '_v2_compact_mode', False):
                # Already the compact pass — the caller logs the last resort.
                return html_out
            print(f"[v2 compact-mode] {size} bytes after byte-budget tiers "
                  f"1-3 (budget {self.FINAL_BYTE_BUDGET}) — emergency "
                  f"compact re-render")
            self._v2_compact_mode = True
            try:
                compact_html = self._generate_html_v2(parsed_data, email_count)
            finally:
                self._v2_compact_mode = False
            csize = len((compact_html or '').encode('utf-8'))
            print(f"[v2 compact-mode] re-render done: before={size} "
                  f"after={csize} bytes (budget {self.FINAL_BYTE_BUDGET})")
            if not compact_html or csize >= size:
                print("[v2 compact-mode] compact pass did not shrink the "
                      "email — keeping the original render")
                return html_out
            if csize > self.FINAL_BYTE_BUDGET:
                print(f"[v2 compact-mode] still {csize} bytes in compact "
                      f"mode — shipping oversized (last resort, loud)")
            return compact_html
        except Exception as _cm_e:
            self._v2_compact_mode = False
            print(f"[v2 compact-mode] re-render failed (non-fatal, keeping "
                  f"original): {_cm_e}")
            return html_out

    # Hard-fit ships strictly under Gmail's ~102KB clip with a comfortable
    # margin so the safety gate's gmail_clip (catastrophic at 102,000 bytes)
    # can never fire on a hard-fit render.
    HARD_FIT_CEILING = 100_000

    def _v2_hard_fit_rerender_if_needed(self, html_out, parsed_data,
                                        email_count):
        """Tier 5 of the never-clip ladder (2026-06-13): HARD-FIT re-render.
        The content-preserving guarantee that EVERY digest clears Gmail.

        Trigger: tier 4 (compact) STILL shipped a render over Gmail's clip.
        That's the jessanfang shape (110,919 bytes): ~30 NEAR-TERM
        (today/tomorrow) rows that tiers 1-3 are not allowed to trim, whose
        per-row floor in compact mode is ~3.7KB because the 5 signed tracked
        affordance links (+ Calendar / Edit / Dismiss / Who's got it / See
        email) survive on every row. With that many near-term rows the floor
        alone can't get under 102KB, so the digest is HELD catastrophic every
        morning.

        Action, in two steps (the second only if the first isn't enough):

          Step A — re-render ONCE with BOTH the compact flag (drops
            why/description lines + caps fold sub-line stacks) AND the
            hard-fit flag (the row renderers DROP the inline primary
            affordance cluster, keeping ONLY the single signed See email link
            the row already carries). This removes ~3KB/row. Every item still
            renders as a FULL row: date + title + kid pill + See email.
            Nothing is hidden; the dropped actions stay reachable from the
            dashboard.

          Step B (extreme, last resort) — the recursive render's OWN
            byte-budget pass (tiers 1-3, which run at the tail of
            _generate_html_v2) collapses far-future / lowest-priority rows
            beyond a generous near-term keep-set under a single signposted
            "+N more ... see all" link. Today/Tomorrow rows are NEVER
            collapsed by those tiers. This only fires when even the
            affordance-stripped render is over budget (extreme volume).

        Recursion-guarded by the hard-fit flag: the recursive render's tail
        calls tier 4 (returns early — compact flag set) and tier 5 (returns
        early — hard-fit flag set), so this is exactly one extra assembly
        pass. Loud-logged with before/after bytes + what was dropped. The
        result is asserted <= HARD_FIT_CEILING (margin under Gmail's 102KB);
        if the assert can't hold (pathological), the smaller render still
        ships with a loud log rather than the bigger one. Fail-open: any
        error returns the original render."""
        try:
            size = len((html_out or '').encode('utf-8'))
            # Only intervene when tier 4 left us over the hard ceiling. A
            # render that already fits (the overwhelming majority) is
            # returned untouched — byte-identical, tier 5 never fires.
            if size <= self.HARD_FIT_CEILING:
                return html_out
            if getattr(self, '_v2_hard_fit_mode', False):
                # Already the hard-fit pass — caller logs the last resort.
                return html_out
            print(f"[v2 hard-fit] {size} bytes after compact tier 4 "
                  f"(ceiling {self.HARD_FIT_CEILING}) — re-rendering with "
                  f"inline affordances stripped (keep See email per row)")
            # Hard-fit implies compact: set BOTH so the recursive tail skips
            # tier 4 AND tier 5 (recursion guards), and rows render compact
            # (no descriptions, capped sub-lines) + affordance-stripped.
            prior_compact = getattr(self, '_v2_compact_mode', False)
            self._v2_compact_mode = True
            self._v2_hard_fit_mode = True
            try:
                hf_html = self._generate_html_v2(parsed_data, email_count)
            finally:
                self._v2_hard_fit_mode = False
                self._v2_compact_mode = prior_compact
            hsize = len((hf_html or '').encode('utf-8'))
            # Did the recursive render's tiers 1-3 have to collapse far-future
            # rows (step B)? The trim signposts are the tell.
            collapsed = ('dn-final-trim' in (hf_html or '')
                         or 'more this week' in (hf_html or '')
                         or 'more coming up' in (hf_html or ''))
            dropped = ('affordances + far-future rows' if collapsed
                       else 'affordances')
            print(f"[v2 hard-fit] re-render done: before={size} "
                  f"after={hsize} bytes (ceiling {self.HARD_FIT_CEILING}); "
                  f"dropped={dropped}")
            if not hf_html or hsize >= size:
                print("[v2 hard-fit] hard-fit pass did not shrink the email "
                      "— keeping the original render")
                return html_out
            if hsize > self.HARD_FIT_CEILING:
                # Pathological: today/tomorrow rows alone, affordance-free,
                # exceed the ceiling. The smaller render still ships (better
                # than the bigger one) with a loud last-resort log.
                print(f"[v2 hard-fit] still {hsize} bytes after stripping "
                      f"affordances AND collapsing far-future rows — shipping "
                      f"the smaller render (last resort, loud)")
            else:
                assert hsize <= self.HARD_FIT_CEILING
            return hf_html
        except Exception as _hf_e:
            self._v2_hard_fit_mode = False
            print(f"[v2 hard-fit] re-render failed (non-fatal, keeping "
                  f"original): {_hf_e}")
            return html_out

    def _v2_dedup_action_event_same_email(self, actions, events, today_str):
        """GAP B: the parser sometimes splits ONE email into BOTH an event AND a
        redundant action that just RESTATES it (e.g. event 'Selby bus contract'
        + action 'Complete Selby bus contract by Jun 1'). Drop the redundant
        action — the event is the dated canonical row and (with the actionable
        context line) already conveys it.

        STRICT BY DESIGN so it can NEVER merge two genuinely distinct items that
        merely share a source email (a newsletter email carries one gmail_id
        across many items; 'sign up to bring snacks for Spring Concert' shares
        words with a 'Spring Concert' event but is a different task). Requires
        ALL of: same source email (gmail_id), same kid, a compatible date (the
        action's deadline equals the event's date, or the action has none), and
        the action's noun-core EQUALS the event's core after stripping stop
        words, pure date tokens, and a small set of admin verbs (complete/submit/
        finish/return/fill/file). Set EQUALITY (not overlap) means a distinct
        sub-task — which always carries extra core words — never matches; the
        worst case is MISSING a dup, never creating a wrong merge. Render-only,
        no DB mutation, fail-open."""
        try:
            import re as _re
            STOP = {'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to', 'of', 'in',
                    'is', 'on', 'at', 'be', 'this', 'that', 'your', 'you', 'please',
                    'by', 'due', 'before', 'school', 'class'}
            LEAD_VERB = {'complete', 'submit', 'finish', 'return', 'fill', 'file'}
            # Actionable instruction verbs — a "bring/send/pack/wear X" to-do is
            # something the parent must DO, not a restatement of the event, so it
            # must NOT be dropped just because its words sit in the event's
            # DESCRIPTION (audit #24: "bring water bottles" under a field day).
            BRING_VERB = {'bring', 'send', 'pack', 'wear', 'buy', 'label', 'dress'}
            _DATE_TOK = _re.compile(
                r'^(mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)',
                _re.I)

            def core(text, strip_lead_verb=False):
                toks = [t for t in self._v2_normalize_text(text or '').split()
                        if t and t not in STOP and not t.isdigit() and not _DATE_TOK.match(t)]
                if strip_lead_verb and toks and toks[0] in LEAD_VERB:
                    toks = toks[1:]
                return set(toks)

            def _sing(s):
                # Singular-normalize a token set so 'pajamas' matches 'pajama'.
                return {(w[:-1] if len(w) > 3 and w.endswith('s')
                         and not w.endswith('ss') else w) for w in s}

            ev_index = {}
            for e in events:
                d = (e.get('date') or '')[:10]
                if d and d < today_str:
                    continue  # only dedup against events that actually render
                gid = (e.get('gmail_id') or e.get('source_email_id') or '').strip()
                if not gid:
                    continue
                c = core(e.get('title'))
                if c:
                    # full = title + description core, singular-normalized, for the
                    # SUBSET match below (the event's description often carries the
                    # words a restated action duplicates).
                    full = _sing(core(f"{e.get('title') or ''} "
                                      f"{e.get('description') or ''}"))
                    ev_index.setdefault(gid, []).append(
                        (c, full, d, self._v2_effective_kid(e)))

            kept = []
            for a in actions:
                task = a.get('task') or ''
                if task.startswith('Bring:'):
                    kept.append(a)  # items_to_bring have their own attach path
                    continue
                gid = (a.get('gmail_id') or a.get('source_email_id') or '').strip()
                a_core = core(task, strip_lead_verb=True)
                a_norm = _sing(a_core)
                a_is_instruction = bool(core(task) & BRING_VERB)
                a_date = (a.get('deadline') or '')[:10]
                a_kid = self._v2_effective_kid(a)
                is_dup = False
                if gid and a_core and gid in ev_index:
                    a_norm_kid = (a_kid or '').strip().lower()
                    for e_core, e_full, e_date, e_kid in ev_index[gid]:
                        # Never merge across two NAMED kids. A Family/unknown-
                        # attributed copy may merge with a named-kid twin ONLY
                        # on an EXACT title-core restatement (2026-06-12
                        # jpkafenbaum: the same SchoolDoc "complete Julian's
                        # incomplete profile" was stored as a Julian EVENT and
                        # a Family-attributed ACTION; the kid gate alone made
                        # the same email's identical text render twice).
                        e_norm_kid = (e_kid or '').strip().lower()
                        if a_norm_kid != e_norm_kid:
                            _family_side = ('family' in (a_norm_kid, e_norm_kid)
                                            or '' in (a_norm_kid, e_norm_kid)
                                            or 'unknown' in (a_norm_kid, e_norm_kid))
                            if not (_family_side and a_core == e_core):
                                continue
                        if a_date and e_date and a_date != e_date:
                            continue                # different date -> keep both
                        # (1) exact title-core restatement (original behavior), OR
                        # (2) the action's words are a SUBSET of the event's
                        #     title+description core (singular-normalized) -- a pure
                        #     restatement of something the event already conveys
                        #     ("Coziest pajamas" under a pajama-party event whose
                        #     description says "send children in their coziest
                        #     pajamas"). >=2 words so a single word can't be
                        #     swallowed. The same-gmail_id gate (above) makes this
                        #     safe: a real task from a DIFFERENT email is never
                        #     dropped, and SUBSET means the action adds nothing new.
                        if a_core == e_core or (
                                not a_is_instruction and len(a_norm) >= 2 and a_norm <= e_full):
                            is_dup = True
                            break
                if not is_dup:
                    kept.append(a)
            return kept
        except Exception as _e:
            print(f"[v2 action/event same-email dedup] failed, no drop: {_e}")
            return actions

    @staticmethod
    def _v2_effective_kid(event_dict: Dict) -> str:
        """Derive a stable kid identifier for dedup. The parser is
        unreliable about the 'child' field — sometimes it stores 'Family'
        when the title clearly says 'Jack -- ...'. We trust the title
        prefix when the child field is generic."""
        kid = ((event_dict.get('child') or '') or '').strip().lower()
        if kid and kid not in ('family', 'unknown', 'both'):
            return kid
        title = event_dict.get('title', '') or ''
        # Pattern: "Jack -- Event Title" → effective kid is "Jack"
        if '--' in title:
            prefix = title.split('--', 1)[0].strip().lower()
            # Drop bracketed family tag if present: "[Family] Jack" → "jack"
            import re as _re
            prefix = _re.sub(r'\[family\]\s*', '', prefix).strip()
            if prefix and prefix not in ('family', 'unknown', 'both'):
                return prefix
        return 'family'

    def _v2_drop_dup_family(self, events: list) -> list:
        """Collapse kid/Family duplicate copies: when the SAME event (same
        core title + same date) appears both attributed to a named kid AND as
        'Family', drop the Family copy and keep the named-kid one. All-school
        events (Shabbat dinner, last day of classes, enrichment fair) routinely
        get stored twice — once via a kid's school binding, once as Family —
        and render as two near-identical rows the same-kid dedup can't catch
        (different effective_kid). Render-layer only; stored rows untouched.
        Conservative: requires identical normalized core title + identical date,
        so two genuinely different same-day items never collapse.
        """
        # Match on a fuzzy word-set, not an exact normalized string: the same
        # event is often phrased slightly differently across its kid copy and
        # its Family copy ("End of Year Class Picnic - Class (2B)" vs
        # "...- Addie's Class (2B)"), which an exact-core match missed. Drop the
        # Family copy only when a NAMED-kid copy shares the SAME date AND >=70%
        # of the shorter title's words — conservative enough that two genuinely
        # different same-day items never collapse, and it only ever removes a
        # Family DUPLICATE (never a named-kid row).
        _STOP = {'a', 'an', 'the', 'of', 'for', 'and', 'or', 'to', 'in', 'on',
                 'at', 'with', 'this', 'that', 'by', 'is'}

        def wordset(ev):
            t = ev.get('title') or ''
            if '--' in t:                       # strip a leading "Name -- " prefix
                t = t.split('--', 1)[1]
            return set(self._v2_normalize_text(t).split()) - _STOP

        named = []  # (wordset, date) for every named-kid event
        for ev in events:
            if self._v2_effective_kid(ev) not in ('family', 'unknown', 'both'):
                ws = wordset(ev); d = (ev.get('date') or '')[:10]
                if ws and d:
                    named.append((ws, d))
        if not named:
            return events
        out = []
        for ev in events:
            if self._v2_effective_kid(ev) in ('family', 'unknown', 'both'):
                ws = wordset(ev); d = (ev.get('date') or '')[:10]
                if ws and d:
                    import math as _math
                    is_dup = False
                    for nws, nd in named:
                        if nd != d:
                            continue
                        inter = len(ws & nws)
                        shorter = min(len(ws), len(nws))
                        # identical word-sets (same title), OR a high-overlap
                        # variation: >=75% of the shorter title AND at least 3
                        # shared words. The 3-word floor stops two different
                        # same-day items that merely share a couple of words
                        # (e.g. "Class 2B Pizza Party" vs "Class 2B Science Fair")
                        # from ever collapsing.
                        if ws == nws or (shorter >= 3 and inter >= max(3, _math.ceil(0.75 * shorter))):
                            is_dup = True
                            break
                    if is_dup:
                        print(f"[v2 dedup] dropping Family copy of kid event {ev.get('title')!r} on {d}")
                        continue
            out.append(ev)
        return out

    # Single-token generic titles carry no information ("Class", "Camp").
    _GENERIC_TITLE_TOKENS = {
        'class', 'camp', 'event', 'activity', 'meeting', 'practice', 'game',
        'lesson', 'session', 'program', 'club', 'rehearsal',
    }
    # Low-signal words ignored when deciding if a title is "just generic", and
    # stripped from a candidate phrase so we don't enrich into noise.
    _WEAK_TITLE_TOKENS = {
        'june', 'july', 'may', 'april', 'august', 'september', 'october',
        'november', 'december', 'january', 'february', 'march',
        'spring', 'summer', 'fall', 'winter', 'update', 'updates', 'reminder',
        'info', 'the', 'a', 'an', 'weekly',
    }

    def _v2_kid_camp_map(self) -> dict:
        """Cached {lowercased kid name -> registered camp name}. Used to give a
        bare 'Camp' row a real name from what we already KNOW about the kid,
        rather than guessing from the email subject."""
        if getattr(self, '_kid_camp_cache', None) is None:
            m = {}
            try:
                for c in (self.db.get_user_children(self.user_id) or []):
                    nm = (c.get('name') or '').strip().lower()
                    camp = (c.get('camp') or '').strip()
                    if nm and camp:
                        m[nm] = camp
            except Exception:
                pass
            self._kid_camp_cache = m
        return self._kid_camp_cache

    def _v2_enrich_generic_title(self, ev: dict) -> str:
        """ENRICH-ONLY: when a title reduces to a single generic token ("Class",
        "Camp"), give it a better name. Never drops and never touches a
        well-formed title. 'Looks around' rather than blindly trusting the
        subject:
          1. a bare 'Camp' row for a kid with a REGISTERED camp -> that camp
             name (what we already know beats guessing);
          2. otherwise a subject phrase, but ONLY when it's genuinely
             descriptive (>=2 meaningful words after dropping cruft) — a weak
             subject ("Updates", "Reminder", "MDH 26") is rejected and the bare
             title is kept, because a misleading title is worse than a plain one.
        """
        import re as _re
        title = (ev.get('title') or '').strip()
        if not title:
            return title
        base = title.split('--')[-1]
        sig = [w for w in _re.sub(r'[^a-z0-9 ]', ' ', base.lower()).split()
               if w not in self._WEAK_TITLE_TOKENS]
        if not (len(sig) == 1 and sig[0] in self._GENERIC_TITLE_TOKENS):
            return title
        # 1. Look around: the kid's own registered camp (highest confidence).
        if sig[0] == 'camp':
            kid = self._v2_effective_kid(ev)
            camp = self._v2_kid_camp_map().get(kid)
            if camp:
                return camp
        # 2. A genuinely descriptive subject phrase.
        subj = ev.get('source_subject_full') or ev.get('source_subject') or ''
        subj = _re.sub(r'^\s*(?:re|fwd|fw)\s*:\s*', '', subj, flags=_re.I)
        subj = _re.sub(r"\b(?:spr|spring|fall|summer|sum|winter|win)['’]?\s*\d{2,4}\b",
                       '', subj, flags=_re.I)
        # Split ONLY on spaced separators so "(3-4yo)" and "1:00pm" stay intact.
        segs = [s.strip() for s in _re.split(r'\s+[-–|]\s+', subj) if s.strip()]
        _daytime = _re.compile(
            r'^(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\b'
            r'|\b\d{1,2}:\d{2}\s*(?:am|pm)?\b|\b\d{1,2}\s*(?:am|pm)\b', _re.I)
        cand = []
        for seg in segs:
            if _daytime.search(seg):
                continue
            # "Meaningful" words: alpha, >=3 chars, not weak, not generic. A
            # descriptive phrase needs >=2 of them ("Multi Sport"), so a bare
            # "Updates" / "MDH 26" is rejected and we keep the plain title.
            meaningful = [w for w in _re.sub(r'[^a-z ]', ' ', seg.lower()).split()
                          if len(w) >= 3 and w not in self._WEAK_TITLE_TOKENS
                          and w not in self._GENERIC_TITLE_TOKENS]
            if len(meaningful) >= 2:
                cand.append(seg)
        if not cand:
            return title
        best = max(cand, key=len)
        return best if 3 <= len(best) <= 60 else title

    def _v2_collapse_dup_slots(self, events: list) -> list:
        """Collapse duplicate copies of ONE recurring-class thread that the
        date+kid+fuzzy-title passes miss. A single weekly class (e.g. a Multi-
        Sport thread) arrives as several emails/replies and gets re-extracted
        with drifting vague titles ("Class", "Class - June", "Multi-Sport
        Class") and inconsistent kid attribution (Family vs the kid), so the
        same-kid + >=3-shared-word passes never collapse them.

        Tight, structural key so genuinely different events never merge:
          - SAME calendar date AND SAME concrete start time (HH:MM) AND SAME
            normalized source subject (the thread). All-day rows are skipped
            (no concrete time), which excludes week-ahead newsletters that
            list several distinct all-day events under one subject.
          - within that slot, only merge when one title's significant words
            are a STRICT SUBSET of another's ("class" ⊆ "class june"), so
            "Field Day" and "Assembly" (no subset) never collapse.
        Survivor keeps a named-kid attribution over Family and the most
        specific title in the cluster. Render-layer only; stored rows
        untouched; dismissed rows aren't in this list, so no dismiss-state is
        merged (a dismissed week never silently hides a live one)."""
        import re as _re
        _STOP = {'a', 'an', 'the', 'of', 'for', 'and', 'or', 'to', 'in', 'on',
                 'at', 'with', 'this', 'that', 'by', 'is', 'family'}

        def _sig(ev):
            t = ev.get('title') or ''
            if '--' in t:
                t = t.split('--', 1)[1]
            return set(self._v2_normalize_text(t).split()) - _STOP

        def _slot(ev):
            raw = str(ev.get('date') or ev.get('start_time') or '')
            d = raw[:10]
            m = _re.search(r'\b(\d{1,2}):(\d{2})\b', raw)
            tm = f"{int(m.group(1)):02d}:{m.group(2)}" if m else ''
            subj = ev.get('source_subject_full') or ev.get('source_subject') or ''
            subj = _re.sub(r'^\s*(?:re|fwd|fw)\s*:\s*', '', subj, flags=_re.I)
            subj = self._v2_normalize_text(subj)
            # Eligible only with date + concrete time + subject all present.
            if not (d and tm and subj):
                return None
            return (d, tm, subj)

        # Bucket eligible rows by slot, preserving first-seen order.
        slots = {}
        order = []
        for idx, ev in enumerate(events):
            k = _slot(ev)
            if k is None:
                continue
            if k not in slots:
                slots[k] = []
                order.append(k)
            slots[k].append(idx)

        drop = set()       # indices removed (merged away)
        for k in order:
            members = slots[k]
            if len(members) < 2:
                continue
            # Anchor on the most specific title (largest sig set, then longest
            # string); attach any member whose sig set is a strict subset.
            members_sorted = sorted(
                members,
                key=lambda i: (len(_sig(events[i])), len(events[i].get('title') or '')),
                reverse=True,
            )
            used = set()
            for ai in members_sorted:
                if ai in used:
                    continue
                a_sig = _sig(events[ai])
                cluster = [ai]
                for bi in members_sorted:
                    if bi == ai or bi in used:
                        continue
                    b_sig = _sig(events[bi])
                    if not b_sig:
                        continue
                    # strict subset either way (b ⊆ a is the common case since a
                    # is the most specific; a ⊆ b can happen on ties)
                    if b_sig <= a_sig or a_sig <= b_sig:
                        cluster.append(bi)
                if len(cluster) < 2:
                    continue
                used.update(cluster)
                # Survivor = a named-kid member if any, else the anchor. Adopt
                # the most specific title across the whole cluster.
                survivor = next(
                    (i for i in cluster
                     if self._v2_effective_kid(events[i]) not in ('family', 'unknown', 'both')),
                    ai,
                )
                best_title_i = max(
                    cluster,
                    key=lambda i: (len(_sig(events[i])), len(events[i].get('title') or '')),
                )
                events[survivor]['title'] = events[best_title_i].get('title') or events[survivor].get('title')
                for i in cluster:
                    if i != survivor:
                        drop.add(i)
                print(f"[v2 dedup] collapsed {len(cluster)} same-slot copies "
                      f"-> {events[survivor].get('title')!r} ({k[0]} {k[1]})")

        return [ev for i, ev in enumerate(events) if i not in drop]

    def _v2_dedup_events(self, events: list) -> list:
        """Same effective-kid + fuzzy-similar title within 3 days → keep
        earliest. Catches parser hallucinations that invent neighboring
        dates with slightly different titles or inconsistent kid
        attribution. First collapses same-slot recurring-class copies
        (_v2_collapse_dup_slots) then kid/Family duplicate copies of the
        same all-school event (_v2_drop_dup_family)."""
        events = self._v2_collapse_dup_slots(events)
        events = self._v2_drop_dup_family(events)
        STOP = {
            'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to',
            'of', 'in', 'is', 'on', 'at', 'be', 'this', 'that',
            'family', 'jack', 'lucie',  # already matched via effective_kid
        }
        events_sorted = sorted(events, key=lambda e: (e.get('date') or ''))
        kept = []  # list of (effective_kid, word_set, date_iso, title)
        deduped = []
        seen_exact = set()
        for ev in events_sorted:
            kid = self._v2_effective_kid(ev)
            norm_full = self._v2_normalize_text(ev.get('title') or '')
            words = set(norm_full.split()) - STOP
            date_iso = (ev.get('date') or '')[:10]
            # Literal-duplicate guard: identical (kid, full normalized title,
            # date). Catches exact dups the word-overlap rule misses when the
            # title reduces to one meaningful word after stopwords (e.g. two
            # "Final Family" rows -> {final} only, below the 2-word floor).
            if norm_full and date_iso:
                _ek = (kid, norm_full, date_iso)
                if _ek in seen_exact:
                    print(f"[v2 dedup] dropping literal dup {ev.get('title')!r} on {date_iso}")
                    continue
                seen_exact.add(_ek)
            if not words or not date_iso:
                deduped.append(ev)
                continue
            is_dup = False
            import re as _re_dd
            def _poss(t):
                # Find the honoree possessive ANYWHERE — titles often carry a
                # "Kid -- " prefix (e.g. "Lucie -- Charlie's 4th Birthday"), so a
                # leading-only match would miss "Charlie's" and wrongly merge it
                # with "Celina's 4th Birthday".
                m = _re_dd.search(r"\b([A-Za-z]+)'s\b", t or '')
                return m.group(1).lower() if m else ''
            ev_poss = _poss(ev.get('title'))
            for kk, kw, kd, kt in kept:
                if kk != kid:
                    continue
                # Name-aware guard: two "X's ..." titles with DIFFERENT leading
                # possessors are different real things, even with high word
                # overlap on adjacent days. "Charlie's 4th Birthday" and
                # "Celina's 4th Birthday Party" must NOT merge (the honoree name
                # is the discriminator). Without this, the 60%-overlap rule
                # collapsed two kids' parties into one and lost an item.
                kt_poss = _poss(kt)
                if ev_poss and kt_poss and ev_poss != kt_poss:
                    continue
                shorter = min(len(words), len(kw))
                if shorter < 2:
                    continue
                overlap = len(words & kw)
                if overlap < max(2, int(shorter * 0.5)):
                    continue
                try:
                    d1 = datetime.strptime(date_iso, '%Y-%m-%d').date()
                    d2 = datetime.strptime(kd, '%Y-%m-%d').date()
                    if abs((d1 - d2).days) <= 3:
                        is_dup = True
                        print(f"[v2 dedup] dropping {ev.get('title')!r} on {date_iso} (duplicate of {kt!r} on {kd})")
                        break
                except Exception:
                    continue
            if not is_dup:
                deduped.append(ev)
                kept.append((kid, words, date_iso, ev.get('title') or ''))
        # Last: enrich any title that's still a bare generic token ("Class",
        # "Camp") from its source subject. ENRICH-ONLY — never drops a row.
        for ev in deduped:
            enriched = self._v2_enrich_generic_title(ev)
            if enriched and enriched != (ev.get('title') or ''):
                ev['title'] = enriched
        return deduped

    # ============================================================
    # Stale-today event filter (Option B, May 9 2026).
    #
    # When the parser non-deterministically extracts a past event with
    # date=today, the bucket dedup at _v2_dedup_events can't catch it
    # because past pending_events rows are filtered out at the DB load
    # step (db.get_week_ahead_events keeps start_time >= today only).
    # The two helpers below pull past pending_events directly from the
    # DB at render time and compare them to today-dated events using
    # a slightly looser fuzzy match than _v2_dedup_events. The third
    # helper checks if a parser-supplied hero text refers to an event
    # that was just dropped, so the hero falls through to rule-based.
    #
    # Backstory: Alix's "Parent/Guardian-Teacher Conferences" was
    # extracted today (May 9) when the conference was actually Friday
    # May 8. Two correctly-dated May 8 anchor rows existed in
    # pending_events but were excluded from the bucket pool by the DB
    # filter. With this filter querying pending_events directly, both
    # anchors are visible and either suffices to drop the May 9 dup.
    # ============================================================

    def _v2_load_past_event_anchors(self, days: int = 7) -> list:
        """Return pending_events rows for this user with start_time
        in the past `days` days (exclusive of today). Used by the
        stale-today filter to detect when a freshly-parsed event with
        date=today is actually a re-extraction of a past event the
        parser previously persisted with the correct earlier date.

        Returns a list of dicts (title, child_name, start_time,
        source_email_id). Empty list when no user_id, no DB, or
        the query fails. Failure is non-fatal — the caller falls back
        to letting the today event render as-is.
        """
        if not self.user_id or not self.db:
            return []
        try:
            from datetime import timedelta as _td_anchor
            today_local = self._v2_now_local()
            today_str_anchor = today_local.strftime('%Y-%m-%d')
            cutoff_str = (today_local - _td_anchor(days=days)).strftime('%Y-%m-%d')
            import sqlite3 as _sq_anchor
            with self.db._connection() as conn:
                conn.row_factory = _sq_anchor.Row
                cur = conn.cursor()
                cur.execute(
                    """SELECT title, child_name, start_time, source_email_id
                       FROM pending_events
                       WHERE user_id = ?
                         AND substr(start_time, 1, 10) >= ?
                         AND substr(start_time, 1, 10) < ?
                         AND dismissed_at IS NULL""",
                    (self.user_id, cutoff_str, today_str_anchor),
                )
                return [dict(r) for r in cur.fetchall()]
        except Exception as e:
            print(f"[v2 stale-today] anchor load failed (non-fatal): {e}")
            return []

    def _v2_today_event_is_stale(self, today_ev: dict, past_anchor: dict) -> bool:
        """Looser fuzzy match for the stale-today filter. Returns True
        if past_anchor should shadow today_ev. More aggressive than
        _v2_dedup_events:
          - Family / empty / unknown is a wildcard kid match
          - 40% word-set overlap (down from 50%)

        Date check is implicit — caller already loaded only past
        anchors. Stop word list mirrors _v2_dedup_events for parity.
        """
        # Effective kid recovery on both sides — past_anchor's
        # child_name field maps to 'child' for _v2_effective_kid.
        today_kid = self._v2_effective_kid(today_ev)
        past_kid = self._v2_effective_kid({
            'child': past_anchor.get('child_name'),
            'title': past_anchor.get('title'),
        })
        GENERIC = ('family', 'unknown', 'both', '')
        kids_compatible = (
            today_kid == past_kid
            or today_kid in GENERIC
            or past_kid in GENERIC
        )
        if not kids_compatible:
            return False

        STOP = {
            'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to',
            'of', 'in', 'is', 'on', 'at', 'be', 'this', 'that',
            'family', 'jack', 'lucie',
        }
        today_words = set(self._v2_normalize_text(today_ev.get('title') or '').split()) - STOP
        past_words = set(self._v2_normalize_text(past_anchor.get('title') or '').split()) - STOP
        if not today_words or not past_words:
            return False
        shared = today_words & past_words
        shorter = min(len(today_words), len(past_words))
        threshold = max(2, int(shorter * 0.4))
        if len(shared) < threshold:
            return False
        # Distinctive-token guard (P0 2026-06-07: Gabe/Celina vanished). Two events
        # that share only GENERIC event words (birthday/party/celebration + ordinals)
        # but have DISJOINT distinctive tokens (the host's name) are DIFFERENT events
        # — a recent past "Russell's 7th Birthday Party" must NOT shadow today's
        # "Celina's 4th Birthday Party". Mirrors event_consolidation._same_event.
        import re as _re_stale
        _GENERIC = {
            'birthday', 'party', 'celebration', 'celebrate', 'bday', 'bash',
            'event', 'gathering', 'playdate', 'get', 'together', 'drop', 'off',
            'pick', 'up', 'dropoff', 'pickup', 'rsvp', 'invite', 'invitation',
            'day', 'night', 'morning', 'afternoon', 'evening',
        }
        _ord = _re_stale.compile(r'^\d+(?:st|nd|rd|th)$')

        def _distinct(words):
            return {w for w in words
                    if len(w) > 1 and w not in _GENERIC and not _ord.match(w)}
        t_distinct, p_distinct = _distinct(today_words), _distinct(past_words)
        if t_distinct and p_distinct and not (t_distinct & p_distinct):
            return False
        return True

    def _v2_hero_overlaps_shadowed_title(self, hero_text: str) -> bool:
        """True if a parser-supplied hero coral text overlaps with any
        title that the stale-today filter just dropped from the bucket.
        Used by _v2_compose_daily_headline to suppress hero text that
        points at an event the body no longer renders. Returns False
        when no shadowed titles were recorded (the common case)."""
        shadowed = getattr(self, '_v2_shadowed_titles', None) or []
        if not shadowed or not hero_text:
            return False
        STOP = {
            'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to',
            'of', 'in', 'is', 'on', 'at', 'be', 'this', 'that',
            'family', 'jack', 'lucie', 'today', 'tomorrow',
        }
        hero_words = set(self._v2_normalize_text(hero_text).split()) - STOP
        if not hero_words:
            return False
        for st in shadowed:
            st_words = set(self._v2_normalize_text(st).split()) - STOP
            if not st_words:
                continue
            shared = hero_words & st_words
            shorter = min(len(hero_words), len(st_words))
            if len(shared) >= max(2, int(shorter * 0.4)):
                return True
        return False

    def _v2_first_name(self) -> str:
        """Look up the recipient's first name. Falls back to '' if we
        don't have one. Used by both greeting and hero composer.

        Per-recipient override: when the digest is being rendered for a
        non-account-holder recipient (a co-parent, nanny, grandparent who
        was added on /settings/recipients with an explicit name), the
        send loop sets self._recipient_first_name_override so the body
        addresses them by their own name instead of the account holder's.
        """
        override = getattr(self, '_recipient_first_name_override', None)
        if override:
            return override
        try:
            user = self.db.get_user(self.user_id) if self.user_id else None
            if user:
                disp = (user.get('display_name') or '').strip()
                if disp:
                    return disp.split()[0]
                em = (user.get('email') or '').split('@')[0]
                if em:
                    return em.split('.')[0].capitalize()
        except Exception:
            pass
        return ''

    def _v2_now_local(self):
        """datetime.now() in the recipient's timezone — falls back to
        America/New_York. Cached on self for the lifetime of the render
        so repeated greeting/headline lookups don't hit the DB twice.

        Critical for the greeting word: a 10:15 AM ET digest was rendering
        as "Good afternoon" because datetime.now() returned UTC (14:15)
        on the Render host.
        """
        if hasattr(self, '_v2_local_now_cache'):
            return self._v2_local_now_cache
        tz_name = 'America/New_York'
        try:
            if self.user_id and self.db:
                u = self.db.get_user(self.user_id)
                if u and (u.get('timezone') or '').strip():
                    tz_name = u['timezone'].strip()
        except Exception:
            pass
        try:
            import pytz
            self._v2_local_now_cache = datetime.now(pytz.timezone(tz_name))
        except Exception:
            # Defect 1 (2026-06-11 22:04 ET test send): an unparseable stored
            # timezone used to drop the anchor all the way to bare
            # datetime.now() — server UTC on Render — so one email carried a
            # header dated "Friday, June 12" while the narrative anchored
            # Thursday June 11. The audience is US parents: fall back to
            # Eastern, never the server clock.
            try:
                import pytz
                self._v2_local_now_cache = datetime.now(
                    pytz.timezone('America/New_York'))
            except Exception:
                self._v2_local_now_cache = datetime.now()
        return self._v2_local_now_cache

    def _v2_greeting(self) -> str:
        """Time-of-day greeting fallback in the recipient's local TZ."""
        hour = self._v2_now_local().hour
        if hour < 12:
            tod = 'morning'
        elif hour < 17:
            tod = 'afternoon'
        else:
            tod = 'evening'
        first_name = _cap_first_name(self._v2_first_name())
        if first_name:
            return f"Good {tod}, {_esc(first_name)}"
        return f"Good {tod}"

    def _v2_is_v3_user(self) -> bool:
        """True when this digest should render through the two-state
        v3 path. Wide rollout 2026-05-06: returns True for all users
        after Alix confirmed her empty-state digest rendered correctly
        ("Good morning, Alix. Today's clear. Here's what's coming.").

        Section rendering is wrapped in try/except below so a v3 bug
        on any single state falls back to legacy for that send.
        """
        return True

    @staticmethod
    def _v2_validate_parsed_hero(coral: str, closer: str,
                                  has_pending_actions: bool,
                                  today_item_count: int = None) -> bool:
        """Sanity-check a parser-supplied hero pair before using it.
        Returns True only if both parts pass every check. Failure routes
        the renderer to the rule-based fallback.

        Rules (the safety net behind the prompt's 'play it safe' framing):
          - coral 5-90 chars, ≤9 words; closer 3-40 chars, ≤6 words
          - no em-dashes (brand voice rule)
          - 'Already handled.' / 'Sorted before coffee.' closers are
            forbidden when there are still pending actions to handle
            (Jenny saw 'Already handled.' next to an upcoming event;
            this guard prevents that pattern)
          - no obvious template-failure markers (e.g. unfilled brackets)
          - numeric count consistency (May 8 2026 fix): if coral mentions
            a literal count of "things" / "items" / "events" / "tasks",
            it must match today_item_count. Caught Claude writing
            "Two things on the radar today" while the deterministic
            subhead said "1 thing on your radar today" — same paragraph,
            two different counts, embarrassingly visible to the reader.
        """
        if not coral or not closer:
            return False
        if not (5 <= len(coral) <= 90):
            return False
        if not (3 <= len(closer) <= 40):
            return False
        if len(coral.split()) > 9 or len(closer.split()) > 6:
            return False
        bad_markers = ('—', '–', '[', ']', '{', '}', 'undefined', 'null')
        for m in bad_markers:
            if m in coral or m in closer:
                return False
        if has_pending_actions:
            closer_lc = closer.lower().rstrip('. ')
            if closer_lc in ('already handled', 'sorted before coffee',
                             'all squared away', 'already on top of it'):
                return False
        # Numeric count consistency check
        if today_item_count is not None:
            import re as _re_count
            _NUM_WORDS = {
                'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5,
                'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
            }
            coral_lc = (coral or '').lower()
            # Match "<number> thing(s) / item(s) / event(s) / task(s)"
            m = _re_count.search(
                r'\b(one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+'
                r'(thing|item|event|task|reminder)s?\b',
                coral_lc,
            )
            if m:
                claimed = m.group(1)
                claimed_n = _NUM_WORDS.get(claimed, None)
                if claimed_n is None:
                    try:
                        claimed_n = int(claimed)
                    except Exception:
                        claimed_n = None
                if claimed_n is not None and claimed_n != today_item_count:
                    print(
                        f"[hero validator] count mismatch — coral claims "
                        f"{claimed_n!r} but today_item_count={today_item_count}; "
                        f"falling through to rule-based hero. coral={coral!r}"
                    )
                    return False
        return True

    def _v2_marquee_time_aware(self) -> bool:
        """Whether this send gets the time-aware marquee + evening framing.
        Ramped to all users 2026-05-31 (_MARQUEE_TIME_AWARE_ALL_USERS); the
        parked frozenset is the rollback dial."""
        return (_MARQUEE_TIME_AWARE_ALL_USERS
                or (self._cached_user_email or '') in _MARQUEE_TIME_AWARE_EMAILS)

    def _v2_evening_actual(self) -> bool:
        """Founder-gated, fail-open. True only when the ACTUAL local send time is
        at/after the evening cutoff — i.e. a digest generated/delivered in the
        evening (a late or catch-up send of a morning-scheduled digest). Reuses
        the SAME founder gate + cutoff as the marquee fix so a single rollback
        covers both, and so hero/body/copy all flip at the same moment. Any
        error -> False -> existing (morning) behavior."""
        try:
            if not self._v2_marquee_time_aware():
                return False
            return self._v2_now_local().hour >= _MARQUEE_DATE_ONLY_STALE_HOUR
        except Exception:
            return False

    def _v2_coherence_review(self, base_subject) -> str:
        """ADVISORY 'does this make sense?' pass (founder-gated, fail-open).
        After the digest is assembled, ask a cheap model whether anything is
        incoherent given the REAL local time — morning copy at night, an item
        listed under 'today' whose time has already passed, a count that
        contradicts the items, an obvious mislabel. v1 LOGS issues as
        '[coherence] WARN ...' and returns a founder-only HTML COMMENT (visible
        only in 'view source' / via /admin/last-digest-html, never to a reader)
        for observability. It NEVER mutates the digest — it cannot drop or
        corrupt an item (the #1 fear). Bounded: one Haiku call, titles+dates
        only (never email bodies), hard input cap, max_tokens small. Any error
        is a no-op. Returns '' when gated off / on any failure."""
        try:
            if (self._cached_user_email or '') not in _COHERENCE_REVIEW_EMAILS:
                return ''
            api_key = os.environ.get('ANTHROPIC_API_KEY')
            if not api_key:
                return ''
            now = self._v2_now_local()
            sc, actions, this_week, coming_up = getattr(
                self, '_v2_last_buckets', ([], [], [], []))
            lines = []

            def _add(kind, title, when, kid):
                t = (title or '').strip()
                if t:
                    lines.append(
                        f"- [{kind}] {(kid or 'Family')}: {t[:80]} @ {(when or '')[:16]}")
            for s in (sc or [])[:6]:
                _add('change', s.get('change') or s.get('title'), s.get('date'), s.get('child'))
            for a in (actions or [])[:10]:
                _add('todo', a.get('task'), a.get('deadline'), a.get('child'))
            for e in (this_week or [])[:10]:
                _add('event', e.get('title'), e.get('date'), e.get('child'))
            for c in (coming_up or [])[:6]:
                _add('coming', c.get('title'), c.get('start_time') or c.get('date'), c.get('child'))
            lines = lines[:20]
            summary = (
                f"LOCAL TIME NOW: {now.strftime('%A %Y-%m-%d %H:%M')}\n"
                f"TODAY: {now.strftime('%Y-%m-%d')}\n"
                f"SUBJECT: {(base_subject or '')[:120]}\n"
                f"ITEMS:\n" + "\n".join(lines)
            )[:4000]
            prompt = (
                "You are reviewing an already-assembled parenting digest email. "
                "Given the CURRENT LOCAL TIME and the content below, flag ONLY "
                "clear incoherences a careful human would notice — e.g. an item "
                "listed under today whose time has already passed relative to "
                "LOCAL TIME NOW; a subject that contradicts the items; an item "
                "whose title labels it one thing but plainly describes another. "
                "Do NOT rewrite anything, do NOT invent facts, do NOT flag "
                "anything ambiguous. If everything is coherent, return an empty "
                "array.\n\n"
                f"DIGEST:\n{summary}\n\n"
                'Return ONLY JSON: {"issues":[{"severity":"warn|info",'
                '"where":"subject|today|item|other","what":"...","suggestion":"..."}]}'
            )
            from anthropic import Anthropic
            client = Anthropic(api_key=api_key)
            resp = client.messages.create(
                model='claude-haiku-4-5-20251001',  # cheap verifier model
                max_tokens=400,
                messages=[{'role': 'user', 'content': prompt}],
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(resp, caller='coherence_review',
                            model='claude-haiku-4-5-20251001',
                            user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            raw = ''.join(getattr(b, 'text', '') or '' for b in (resp.content or []))
            import json as _json
            import re as _re_co
            m = _re_co.search(r'\{.*\}', raw, _re_co.S)
            issues = []
            if m:
                try:
                    issues = (_json.loads(m.group(0)).get('issues') or [])
                except Exception:
                    issues = []
            issues = [i for i in issues if isinstance(i, dict)][:10]
            for iss in issues:
                print(f"[coherence] {str(iss.get('severity', 'warn')).upper()} "
                      f"where={iss.get('where')} :: {iss.get('what')} "
                      f"-> {iss.get('suggestion', '')}")
            if issues:
                import html as _html_co
                body = '; '.join(
                    f"{i.get('where')}:{i.get('what')}" for i in issues)
                return f"<!-- coherence: {_html_co.escape(body)[:1000]} -->"
            return "<!-- coherence: ok -->"
        except Exception as e:
            print(f"[coherence] review skipped (non-fatal): {e}")
            return ''

    def _v2_marquee_still_live(self, item, is_event, now_local) -> bool:
        """Should this TODAY item still be allowed to LEAD the digest (hero +
        subject marquee)?
          - timed + future-or-within-15min-grace -> True
          - timed + already past                 -> False
          - GENUINELY date-only / all-day today  -> True only before the local
            evening cutoff
          - present-but-ambiguous time ('7pm', '7:00 PM', junk, out-of-range)
            -> True (FAIL OPEN — never blank a real event's lead on a sloppy
            time string)
        Selection-only — the item still renders in the Today section regardless.
        """
        from datetime import timedelta as _td_live
        try:
            raw = ((item.get('date') if is_event
                    else item.get('deadline')) or '').strip()
            # In-progress multi-day span (start < today <= end_date): it's in
            # SESSION today, so it's live regardless of the past start date.
            # Without this the evening 'Later tonight' / 'Today' split reads the
            # span's PAST start date (all-day, no time), the date-only-stale
            # branch below returns False past the 17:00 cutoff, and the span is
            # evicted to _lt_earlier and DROPPED — the exact reason heather's
            # in-progress camp week vanished from her 2026-07-08 evening send.
            # The morning path never hits this filter, so mornings were fine.
            if is_event:
                _today_ml = self._v2_now_local().strftime('%Y-%m-%d')
                _start_ml = raw[:10]
                _end_ml = (item.get('end_date') or '')[:10]
                if _start_ml and _start_ml < _today_ml and _end_ml >= _today_ml:
                    return True
            if len(raw) < 10:
                return True
            time_part = raw[10:].strip().lstrip('Tt').strip()
            if not time_part:
                # GENUINELY no time -> date-only / all-day today: leads only
                # before the local evening cutoff.
                return now_local.hour < _MARQUEE_DATE_ONLY_STALE_HOUR
            # A time IS present. Only judge "past" when we can read it
            # CONFIDENTLY as 24h HH:MM. Anything ambiguous (bare '7pm', '9',
            # garbage, out-of-range) fails OPEN so the lead is never wrongly
            # blanked. 12-hour am/pm is normalized before the compare.
            m = re.match(r'^(\d{1,2}):(\d{2})\b', time_part)
            if not m:
                return True
            hh, mm = int(m.group(1)), int(m.group(2))
            low = time_part.lower()
            if 'pm' in low and hh < 12:
                hh += 12
            elif 'am' in low and hh == 12:
                hh = 0
            if hh > 23 or mm > 59:
                return True
            ev_local = now_local.replace(hour=hh, minute=mm,
                                         second=0, microsecond=0)
            return ev_local + _td_live(minutes=15) >= now_local
        except Exception:
            return True

    @staticmethod
    def _v2_horizon_kid_possessive(child) -> str:
        """Possessive kid label for the countdown narrative, or '' when the item
        is not tied to a specific kid. 'Jack' -> "Jack's ", 'Jack,Lucie' ->
        "Jack & Lucie's " (with a trailing space). Generics/blank -> ''."""
        raw = (child or '').strip()
        if not raw or raw.lower() in ('family', 'both', 'unknown', 'none', '?'):
            return ''
        parts = []
        for p in raw.split(','):
            toks = p.strip().split()
            if not toks:
                continue
            first = toks[0]
            if first.lower() in ('family', 'both', 'unknown', 'none', '?'):
                continue
            if first not in parts:
                parts.append(first)
        if not parts:
            return ''
        if len(parts) == 1:
            name = parts[0]
        elif len(parts) == 2:
            name = f"{parts[0]} & {parts[1]}"
        else:
            name = ', '.join(parts[:-1]) + f" & {parts[-1]}"
        return f"{name}'s "

    def _v2_soonest_future_item(self, this_week, actions, coming_up, today_str):
        """The soonest RENDERED item strictly after today, across This Week +
        dated actions + Coming Up (the same survivor lists the body renders).
        Returns (date_iso, item_dict) or None. Pure; no side effects."""
        cands = []
        for e in (this_week or []):
            d = (e.get('date') or '')[:10]
            if d and d > today_str:
                cands.append((d, e))
        for a in (actions or []):
            d = (a.get('deadline') or '')[:10]
            if d and d > today_str:
                cands.append((d, a))
        for e in (coming_up or []):
            d = (e.get('date') or e.get('start_time') or '')[:10]
            if d and d > today_str:
                cands.append((d, e))
        if not cands:
            return None
        cands.sort(key=lambda x: x[0])
        return cands[0]

    def _v2_hero_horizon(self, state, this_week, actions, coming_up,
                         first_name, today):
        """COUNTDOWN HERO (HERO_HORIZON_ENABLED, cohort-gated). Returns
        (hero, narrative) or None.

        The fixed 'All clear' / 'Nothing on the radar' empty copy only considers
        today+tomorrow, so it CONTRADICTS a populated This Week / Coming Up list
        below (founder 2026-07-05: "All clear, Alix." + "Nothing on the radar."
        above a Thursday Favorite Team Day). This is the coherence guard, in the
        composer: for the today+tomorrow-empty states, if any future rendered
        item exists we count down to the soonest one; if the inbox is TRULY empty
        we say so plainly. Non-cohort / kill-switch / any error -> None -> the
        caller keeps the existing copy byte-identical.
        """
        if state not in (DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
                         DIGEST_STATE_TOMORROW_EMPTY):
            return None
        if not _hero_horizon_enabled(getattr(self, '_cached_user_email', '') or ''):
            return None
        try:
            today_str = today.strftime('%Y-%m-%d')
            soonest = self._v2_soonest_future_item(
                this_week, actions, coming_up, today_str)
            if soonest is None:
                # Truly empty — nothing today, tomorrow, or ahead.
                hero = f"All quiet, {first_name}" if first_name else "All quiet"
                return (hero,
                        "We're watching the inbox. You'll know the moment "
                        "something needs you.")
            date_iso, item = soonest
            from datetime import datetime as _dt_hz
            d = _dt_hz.strptime(date_iso, '%Y-%m-%d').date()
            delta = (d - today.date()).days
            import subject_voice as _sv_hz
            raw_title = (item.get('title') or item.get('task') or '').strip()
            core = _sv_hz._short_thing(raw_title) or 'something'
            poss = self._v2_horizon_kid_possessive(
                item.get('child') or item.get('child_name'))
            if 0 < delta <= 6:
                hero = f"Clear until {d.strftime('%A')}"
                narrative = (f"Next up: {poss}{core}. "
                             f"Nothing needs you before then.")
            else:
                # Beyond this week (or unparseable delta): a weekday is
                # ambiguous, so name the date in the narrative instead.
                hero = "Clear this week"
                _md = d.strftime('%B ') + str(d.day)
                narrative = (f"Next up: {poss}{core} on {_md}. "
                             f"Nothing needs you before then.")
            return (hero, narrative)
        except Exception as _hz_e:
            print(f"[hero-horizon] compute skipped (non-fatal): {_hz_e}")
            return None

    def _v2_compose_daily_headline(self, schedule_changes: list,
                                    actions: list, this_week: list,
                                    state: str = None,
                                    parsed_data: dict = None,
                                    coming_up: list = None) -> tuple:
        """Deterministic state-driven hero composer. Returns
        (coral_part, '') — the second slot is preserved for caller
        compatibility but is now ALWAYS empty. The italic-blue closer
        slot was retired May 9 2026 in favor of a two-slot design
        (hero + narrative) with no closer rendered at all.

        Each digest state maps to a single deterministic coral
        template. No LLM, no validator, no fallback ladder.
        Personalization uses _v2_first_name(); when that returns an
        empty string (no display name, no email-derived name), the
        templates fall back to name-less variants like "Today's clear"
        rather than rendering a dangling comma.

        Coral leads schedule_changes when present today. Otherwise
        count-based templates by today item count. Empty + tomorrow
        states have their own copy. parsed_data is accepted for
        backward compat but ignored — hero_coral / hero_blue from the
        parser are no longer read.

        Two render slots remain after this composer:
          coral     — subject of attention (kid + event, or count phrase)
          narrative — count + week framing (in _v2_narrative_html)
        """
        from datetime import timedelta as _td_compose

        today = self._v2_now_local()
        today_str = today.strftime('%Y-%m-%d')
        tomorrow_str = (today + _td_compose(days=1)).strftime('%Y-%m-%d')

        # _v2_first_name returns '' when no usable name source exists.
        # Templates check for empty and fall back to name-less variants.
        # Capitalize the leading letter so a lowercase stored display_name
        # ("laura") doesn't render "Tomorrow's clear, laura." (2026-07-04).
        first_name = _cap_first_name(self._v2_first_name())

        # Today bucket counts. Match _v2_narrative_html semantics:
        # actions + events count; schedule_changes are tracked in their
        # own block above the body and don't get added to "things
        # today" wording.
        sc_today = [s for s in (schedule_changes or [])
                    if (s.get('date') or '')[:10] == today_str]
        actions_today = [a for a in (actions or [])
                         if (a.get('deadline') or '')[:10] == today_str]
        events_today = [e for e in (this_week or [])
                        if (e.get('date') or '')[:10] == today_str]
        today_count = len(actions_today) + len(events_today)

        # Time-aware MARQUEE re-rank (founder-gated, fail-open). today_count is
        # left untouched so the narrative's "things today" wording is unchanged;
        # only the single most-prominent slot (hero + subject) stops promoting a
        # today item whose time has already passed. For everyone else
        # marquee_* == *_today, so the count branches below are byte-identical.
        marquee_events_today = events_today
        marquee_actions_today = actions_today
        if self._v2_marquee_time_aware():
            marquee_events_today = sorted(
                [e for e in events_today
                 if self._v2_marquee_still_live(e, True, today)],
                key=lambda e: (e.get('date') or ''))
            marquee_actions_today = sorted(
                [a for a in actions_today
                 if self._v2_marquee_still_live(a, False, today)],
                key=lambda a: (a.get('deadline') or ''))
        marquee_today = marquee_events_today + marquee_actions_today
        marquee_count = len(marquee_today)

        # ===== State-specific empty + tomorrow templates =====
        # COUNTDOWN HERO coherence guard (HERO_HORIZON_ENABLED, cohort-gated,
        # fail-open): for the today+tomorrow-empty states, never ship the fixed
        # 'All clear' copy while a future rendered item exists — count down to it.
        # Returns None (byte-identical) for non-cohort / kill-switch / any error.
        _hz = self._v2_hero_horizon(
            state, this_week, actions, coming_up, first_name, today)
        if _hz is not None:
            return (_hz[0], "")
        if state == DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW:
            coral = f"Today's clear, {first_name}" if first_name else "Today's clear"
            return (coral, "")
        if state == DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW:
            coral = f"All clear, {first_name}" if first_name else "All clear"
            return (coral, "")
        if state == DIGEST_STATE_TOMORROW_EMPTY:
            coral = f"Tomorrow's clear, {first_name}" if first_name else "Tomorrow's clear"
            return (coral, "")

        if state in (DIGEST_STATE_TOMORROW_POPULATED,
                     DIGEST_STATE_TOMORROW_POPULATED_WITH_LATER_TONIGHT):
            tomorrow_events = [e for e in (this_week or [])
                               if (e.get('date') or '')[:10] == tomorrow_str]
            tomorrow_actions = [a for a in (actions or [])
                                if (a.get('deadline') or '')[:10] == tomorrow_str]
            tomorrow_total = len(tomorrow_events) + len(tomorrow_actions)
            if tomorrow_total == 1:
                item = (tomorrow_events + tomorrow_actions)[0]
                kid = (item.get('child') or '').strip()
                # Lead with the EVENT, not the bare kid name. The old code did
                # f"Tomorrow: {kid}" -> "Tomorrow: Sam." which says nothing about
                # WHAT (Anne Bruder, 2026-06-02). Mirror the single-item TODAY
                # path: surface the title; fall back to "{kid}'s day" / "1 item".
                title = (item.get('title') or item.get('task') or '').strip()
                title = self._v2_strip_kid_prefix(title, kid)
                title = self._v2_strip_trailing_date(title)
                title = self._v2_sanitize_title(title).rstrip('.!?,').strip()
                if title:
                    title = truncate_at_word(title, 50)
                    coral = f"Tomorrow: {title}"
                elif kid and kid.lower() not in ('family', 'unknown', 'both'):
                    coral = f"Tomorrow: {kid}'s day"
                else:
                    coral = "Tomorrow: 1 item"
            else:
                coral = f"Tomorrow: {tomorrow_total} items"
            return (coral, "")

        # ===== Schedule change today is the highest-priority hero =====
        # User already gets the schedule_changes red-flag block at the
        # top of the body, but the hero leading with the change sets
        # the right tone (changes are more actionable than events).
        if sc_today:
            sc = sc_today[0]
            sc_kid = (sc.get('child') or 'Family').strip()
            change = (sc.get('change') or '').strip().rstrip('.!?,')
            change = self._v2_strip_kid_prefix(change, sc_kid)
            change = truncate_at_word(change, 60)
            coral = f"{change}, today" if change else f"Schedule change for {sc_kid}"
            return (coral, "")

        # ===== Today populated: count-based templates (time-aware marquee) =====
        # Uses marquee_count/marquee_today so the founder's hero never leads with
        # a today item whose time has passed. marquee_count == today_count for
        # all other users. When marquee_count == 0 (founder: every today item is
        # already past) we fall THROUGH to the greeting below instead of leading
        # with a stale event — the items still render in the body.
        if marquee_count >= 6:
            return ("Big day for the family", "")
        if marquee_count >= 2:
            return (f"{marquee_count} on the calendar today", "")
        if marquee_count == 1:
            item = marquee_today[0]
            kid = (item.get('child') or '').strip()
            title = (item.get('title') or item.get('task') or '').strip()
            title = self._v2_strip_kid_prefix(title, kid)
            title = self._v2_strip_trailing_date(title)
            title = title.rstrip('.!?,').strip()
            if kid and kid.lower() not in ('family', 'unknown', 'both'):
                # Truncate so "Kid: Title" stays around 50 chars total.
                max_title_len = max(8, 50 - len(kid) - 2)
                title = truncate_at_word(title, max_title_len)
                coral = f"{kid}: {title}" if title else f"{kid}'s day"
            else:
                title = truncate_at_word(title, 50)
                coral = title or "One on the calendar"
            return (coral, "")

        # ===== state == LEGACY or None, today_count == 0, no SC =====
        # No today, no scheduled change. Fall back to a time-of-day
        # greeting. Used when state detection failed upstream or the
        # caller didn't pass state.
        local_hour = today.hour
        tod = ('morning' if local_hour < 12
               else 'afternoon' if local_hour < 17
               else 'evening')
        coral = f"Good {tod}, {first_name}" if first_name else f"Good {tod}"
        return (coral, "")

    def _v2_narrative_html(self, parsed_data: Dict, schedule_changes: list,
                           actions: list, this_week: list, coming_up: list,
                           state: str = None) -> str:
        """Render the warm narrative paragraph (Fraunces, 2-3 sentences).

        State-driven for empty digest states (May 9 2026 update). Each
        empty state has a single deterministic narrative that pairs
        cleanly with the deterministic hero composer above:

          TODAY_EMPTY_WITH_TOMORROW → "Quiet morning. Here's what's coming up."
          TODAY_EMPTY_NO_TOMORROW   → "Nothing on the radar."
          TOMORROW_EMPTY            → "Tomorrow's clear."

        For populated states (TODAY_POPULATED, TOMORROW_POPULATED,
        LEGACY), prefer parsed_data['summary'] (warm conversational
        narrative from claude_parser). Falls back to a rule-based
        one-liner if summary is missing OR outside the 20-110 char
        window.

        The salutation strip + first-sentence extraction protects
        against historical multi-sentence summaries that baked in the
        account holder's first name (wrong when sent to a non-account
        recipient) and repeated the structured rows below. Founder
        feedback 2026-05-06: 'long, wrong, and repetitive.'
        """
        # State-driven empty branches override parser summary entirely.
        # Empty digests should read with calm static copy, not LLM
        # variations.
        _eve = self._v2_evening_actual()
        # COUNTDOWN NARRATIVE (HERO_HORIZON_ENABLED, cohort-gated, fail-open):
        # pair with the countdown hero, computed from the SAME survivor items, so
        # 'Nothing on the radar' never sits above a populated This Week list.
        _hz_nar = self._v2_hero_horizon(
            state, this_week, actions, coming_up,
            _cap_first_name(self._v2_first_name()), self._v2_now_local())
        if _hz_nar is not None:
            text = _hz_nar[1]
        elif state == DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW:
            text = ("Here's what's coming up." if _eve
                    else "Quiet morning. Here's what's coming up.")
        elif state == DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW:
            text = "Nothing on the radar."
        elif state == DIGEST_STATE_TOMORROW_EMPTY:
            # The coral hero already reads "Tomorrow's clear, {name}", so the
            # narrative must NOT repeat it. A real Jul-4 digest rendered
            # "Tomorrow's clear, laura." then "Tomorrow's clear." back to back.
            # Pair the hero with a complementary calm line instead.
            text = "Enjoy the evening." if _eve else "A quiet day ahead."
        else:
            raw_summary = (parsed_data.get('summary') or '').strip()
            # Strip "Hi NAME," / "Good morning, NAME." prefix if present.
            cleaned = _strip_salutation(raw_summary)
            # Take only the first sentence so we don't render a paragraph
            # that duplicates the rows below.
            first_sentence = cleaned
            for terminator in ('. ', '! ', '? '):
                idx = cleaned.find(terminator)
                if idx != -1:
                    first_sentence = cleaned[:idx + 1]
                    break
            first_sentence = first_sentence.strip()
            SUMMARY_LEN_CAP = 110
            # Mid-sentence truncation guard (2026-06-10 QA: an opening that
            # ended "before tonight's ex"). A summary fragment with no
            # terminal punctuation was cut upstream (model output hit its
            # token ceiling, or a storage slice) — never render it. Empty it
            # so the deterministic fallback copy below takes over, which is
            # the "drop the trailing incomplete sentence" behavior: with no
            # complete sentence available, nothing of the fragment ships.
            if first_sentence and not first_sentence.rstrip('"\')').endswith(
                    ('.', '!', '?', '…')):
                first_sentence = ''
            # Guard against a false-"quiet" summary. The LLM summary reflects
            # THIS run's parse (often "nothing new came through" on an evening
            # with no fresh mail), but the digest below can be full of upcoming
            # items pulled from the durable store. Don't let the intro claim
            # quiet when the week clearly isn't — fall through to the
            # radar-framing fallback ("Here's what's still on the radar this
            # week") instead.
            import re as _re_nar
            _false_quiet = (
                bool(_re_nar.search(
                    r'(?i)(quiet|nothing (new|came|much|else)|no (new|updates)'
                    r'|came through|slow day)', first_sentence))
                and bool(this_week or coming_up)
            )
            # Evening stale-today guard (2026-06-10): the 9:15 PM digest hero
            # said "Today is a big one -- make sure you're at 79th St." about
            # bus pickups that ended hours earlier. On an evening send where
            # today's items have ALL elapsed, the AI summary described a day
            # that's over — never ship it; the deterministic forward-looking
            # fallback below takes over. Same _v2_marquee_still_live predicate
            # as the hero/subject/rows, so every surface agrees.
            if first_sentence and self._v2_evening_actual():
                try:
                    _now_nar = self._v2_now_local()
                    _today_nar = _now_nar.strftime('%Y-%m-%d')
                    _today_items = (
                        [(a, False) for a in (actions or [])
                         if (a.get('deadline') or '')[:10] == _today_nar]
                        + [(e, True) for e in (this_week or [])
                           if (e.get('date') or '')[:10] == _today_nar])
                    if _today_items and not any(
                            self._v2_marquee_still_live(it, is_ev, _now_nar)
                            for it, is_ev in _today_items):
                        print("[narrative] evening veto: all today items "
                              "elapsed; dropping AI summary for the fallback")
                        first_sentence = ''
                except Exception as _nv_e:
                    print(f"[narrative] evening stale-today guard skipped: {_nv_e}")
            # Grounding guard (FIX 2, default OFF): a real Jul-2026 opener named
            # "Mermaid Inna on GigSalad" while the rendered item said "Mermaid
            # Entertainment". If any MULTI-word proper noun in the summary is
            # absent from the rendered items' text, drop the summary so the
            # deterministic fallback takes over. Single-word nouns are too
            # false-positive-prone to gate on. Fail-open: any error keeps it.
            if first_sentence and _narrative_grounding_enabled():
                try:
                    _kid_names = set()
                    for _lst in (schedule_changes or [], actions or [],
                                 this_week or [], coming_up or []):
                        for _it in _lst:
                            _c = (_it.get('child') or '').strip()
                            if _c:
                                _kid_names.add(_c)
                    _exclude = list(_kid_names)
                    try:
                        _exclude.append(self._v2_first_name() or '')
                    except Exception:
                        pass
                    _nouns = _extract_multiword_proper_nouns(
                        first_sentence, exclude=_exclude)
                    if _nouns:
                        _hay_parts = []
                        for _lst in (schedule_changes or [], actions or [],
                                     this_week or [], coming_up or []):
                            for _it in _lst:
                                for _k in ('title', 'task', 'description',
                                           'change'):
                                    _v = _it.get(_k)
                                    if isinstance(_v, str) and _v:
                                        _hay_parts.append(_v)
                        _hay = ' '.join(_hay_parts).lower()
                        for _n in _nouns:
                            if _n.lower() not in _hay:
                                print(f"[narrative] grounding veto: '{_n}' "
                                      f"not found in rendered items")
                                first_sentence = ''
                                break
                except Exception as _gg_e:
                    print(f"[narrative] grounding guard skipped: {_gg_e}")
            if (first_sentence and 20 <= len(first_sentence) <= SUMMARY_LEN_CAP
                    and not _false_quiet):
                text = first_sentence
                # FOUR-SET CONTRACT: the AI-summary narrative is the one narrative
                # that can name an ungrounded proper noun (the deterministic
                # fallback below is built from rendered items, so it is grounded
                # by construction). Record it as the 'narrative' surface.
                try:
                    _led = getattr(self, '_assembly_ledger', None)
                    if _led is not None:
                        _led['surfaces']['narrative'] = text
                except Exception:
                    pass
            else:
                today = self._v2_now_local()
                today_str = today.strftime('%Y-%m-%d')
                actions_today = [a for a in actions if (a.get('deadline') or '')[:10] == today_str]
                events_today = [e for e in this_week if (e.get('date') or '')[:10] == today_str]
                # Brand-voice rule: never imply we only watch the last 24
                # hours. When the inbox is quiet, pivot to what's still
                # on the radar from earlier emails — that's the actual
                # product promise.
                if schedule_changes:
                    text = ("Schedule change to flag at the top. Worth a look before tomorrow."
                            if _eve else
                            "Schedule change to flag at the top. Skim the alert below before the day gets going.")
                elif actions_today or events_today:
                    # Shortened May 9 2026 to remove count-word
                    # duplication with the coral hero, which already
                    # states the count (e.g. "3 on the calendar today"
                    # or "Jack: Soccer practice").
                    text = ("Here's everything coming up."
                            if getattr(self, '_is_sunday_send', False)
                            else "Plus a quick look at the rest of your week.")
                elif this_week:
                    text = ("Here's what's still on the radar this week." if _eve
                            else "Quiet morning. Here's what's still on the radar this week.")
                elif coming_up:
                    text = ("Here's what's still ahead from earlier emails." if _eve
                            else "Quiet morning. Here's what's still ahead from earlier emails.")
                else:
                    text = "All clear. Nothing new, nothing on the calendar."
        # AI narrative sometimes ships '--' or an em-dash despite the prompt
        # rules (2026-06-10: "Today is a big one -- ..."). Sanitize at the
        # render chokepoint so no dash variant ever reaches a customer.
        text = _soften_dashes(text)
        return (
            f'<p style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;'
            f'font-size:17px;line-height:1.6;color:#4a4a52;margin:0 0 6px 0;">'
            f'{_esc(text)}</p>'
        )

    def _v2_render_new_names_block(self, parsed_data: Dict) -> str:
        """Heads-up block for new senders or first-time-mentioned people.

        parsed_data['new_names'] is populated by main.py with a list of dicts:
          [{'name': 'Coach Mike', 'kid': 'Jack', 'kind': 'sender'|'person'},
           ...]
        Rendered above the schedule-changes / events sections. Only shows
        when there's at least one entry.
        """
        items = parsed_data.get('new_names') or []
        if not items:
            return ''
        # Cap at 4 to avoid overwhelming the digest
        items = items[:4]
        parts = []
        for it in items:
            name = (it.get('name') or '').strip()
            if not name:
                continue
            kid = (it.get('kid') or '').strip()
            if kid and kid.lower() not in ('family', 'unknown', 'both', ''):
                parts.append(f'<strong style="color:#1a1a1f;">{_esc(name)}</strong> ({_esc(kid)})')
            else:
                parts.append(f'<strong style="color:#1a1a1f;">{_esc(name)}</strong>')
        if not parts:
            return ''
        if len(parts) == 1:
            joined = parts[0]
        elif len(parts) == 2:
            joined = parts[0] + ' and ' + parts[1]
        else:
            joined = ', '.join(parts[:-1]) + ' and ' + parts[-1]
        copy = (
            f"First time we've seen {joined}. "
            f"<a href=\"{self.base_url}/settings\" style=\"color:#4A7AE5;text-decoration:none;\">Flag if these aren't real</a>."
        )
        return (
            f'<div style="background:#FDF8F3;border:1px solid #E4DCD0;border-radius:10px;'
            f'padding:14px 16px;margin:24px 0 0 0;">'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
            f'color:#8a8a94;letter-spacing:2.4px;text-transform:uppercase;margin-bottom:6px;">New names</div>'
            f'<div style="font-family:Nunito,sans-serif;font-size:14px;line-height:1.55;color:#4a4a52;">'
            f'{copy}</div></div>'
        )

    # Generic verbs that, when present in a headline phrase without a
    # specific noun, signal the phrase is emotionally flat ("Jack went
    # to school and did activities"). The renderer suppresses the
    # magazine headline if any kid's phrase looks like this — better to
    # have no big headline than a fake-warm one.
    _FLAT_PHRASE_VERBS = {
        'went', 'did', 'had', 'got', 'learned', 'made', 'worked',
        'practiced', 'continued',
    }
    _FLAT_PHRASE_GENERICS = {
        'fun', 'great', 'nice', 'good', 'busy', 'productive',
        'stuff', 'things', 'activities', 'lessons',
    }

    @classmethod
    def _phrase_looks_flat(cls, phrase: str) -> bool:
        """Heuristic: would this headline phrase make the digest read as
        emotionally flat? True if the phrase is too short, contains only
        generic verbs/nouns with no specific named place or activity,
        or is one of the obvious fake-warm constructions.

        We err toward suppression — better to have no magazine headline
        than a hollow one. Real-data tuning will refine this list.
        """
        p = (phrase or '').strip().lower()
        if not p or len(p) < 12:
            return True
        words = [w.strip(",.;:'\"!?") for w in p.split()]
        if len(words) < 4:
            return True
        # Pure generic constructions: every word is either a stopword,
        # a generic verb, or a generic adjective/noun.
        STOP = {
            'a', 'an', 'the', 'and', 'or', 'of', 'in', 'on', 'at', 'to',
            'for', 'with', 'by', 'as', 'at', 'their', 'her', 'his', 'its',
        }
        non_generic = [
            w for w in words
            if w and w not in STOP
            and w not in cls._FLAT_PHRASE_VERBS
            and w not in cls._FLAT_PHRASE_GENERICS
        ]
        if len(non_generic) < 2:
            return True
        return False

    def _v2_pick_closer(self, library: tuple, content_tone: str = 'baseline',
                        salt: str = '') -> str:
        """Pick an italic-blue closer phrase deterministically by
        (user_id, send_date, salt). 'salt' lets the recap and the
        non-recap path on the same day pick different phrases — the
        recap path passes salt='recap', the non-recap path passes
        salt='daily'.

        content_tone is one of 'baseline', 'quiet', 'heavy'. When
        'quiet' or 'heavy', a sub-library override applies for daily
        (the Saturday recap stays in its single library — the magazine
        voice is the constant brand thing).
        """
        if content_tone == 'quiet' and library is DAILY_DIGEST_CLOSERS:
            library = DAILY_QUIET_CLOSERS
        elif content_tone == 'heavy' and library is DAILY_DIGEST_CLOSERS:
            library = DAILY_HEAVY_CLOSERS
        if not library:
            return ''
        send_date = self._v2_now_local().strftime('%Y-%m-%d')  # user-tz anchor (defect 1)
        seed = f"{self.user_id or 'anon'}:{send_date}:{salt}"
        # 32-bit fold of an md5 — deterministic, no PRNG state needed.
        idx = int(hashlib.md5(seed.encode('utf-8')).hexdigest()[:8], 16) % len(library)
        return library[idx]

    def _v2_compose_recap_headline(self, class_life: list,
                                    magazine_headline: str = '') -> tuple:
        """Compose the brand's signature two-part headline:

          (coral_part, italic_blue_part)

        coral_part is the magazine hook — preferred from the parser's
        `recap_magazine_headline` field (4-7 words, abstracted, no kid
        names). Falls back to a kid-phrase concatenation when the parser
        didn't emit a magazine headline.

        italic_blue_part is a rotated closer phrase from
        SATURDAY_RECAP_CLOSERS, deterministic by (user_id, send_date).

        Returns ('', '') when content is too thin to compose a clean
        headline. The renderer then drops the H1 entirely and shows
        just the FROM THIS WEEK eyebrow + per-kid narratives.
        """
        coral_part = (magazine_headline or '').strip()

        # Length check on the parser-supplied magazine headline. Cap is
        # 7 words per the prompt; if the parser blew past that, fall
        # through to the kid-phrase concatenation path so the headline
        # stays readable. End punctuation removed (we add it back).
        if coral_part:
            coral_part = coral_part.rstrip('.!?,;:').strip()
            word_count = len(coral_part.split())
            if word_count < 3 or word_count > 9 or self._phrase_looks_flat(coral_part):
                coral_part = ''

        # Fallback: stitch kid phrases. Drop the second clause if the
        # combined headline would exceed ~12 words (lets the closer fit).
        if not coral_part:
            parts = []
            for cl in class_life:
                kid = (cl.get('child') or '').strip()
                if not kid:
                    continue
                phrase = (cl.get('headline_phrase') or '').strip()
                if not phrase or self._phrase_looks_flat(phrase):
                    return ('', '')   # all-or-nothing — better no headline than flat
                parts.append((kid, phrase))
            if not parts:
                return ('', '')

            def _stitch(items):
                if len(items) == 1:
                    return f"{items[0][0]} {items[0][1]}"
                if len(items) == 2:
                    return f"{items[0][0]} {items[0][1]} and {items[1][0]} {items[1][1]}"
                joined = ', '.join(f"{k} {p}" for k, p in items[:-1])
                lk, lp = items[-1]
                return f"{joined}, and {lk} {lp}"

            stitched = _stitch(parts)
            # If the parser's per-kid phrases combine to something tight
            # enough (≤9 words) we use them. Otherwise drop the second
            # clause and use just the first kid — keeps the closer in
            # scope. Approved tradeoff per "long parser headline failure
            # mode" decision: drop a clause to keep the brand pattern.
            if len(stitched.split()) > 9 and len(parts) >= 2:
                stitched = _stitch(parts[:1])
            coral_part = stitched

        # Pick the italic-blue closer — Saturday recap library, no
        # tone override (the magazine voice IS the tone).
        closer = self._v2_pick_closer(SATURDAY_RECAP_CLOSERS, salt='recap')

        # Final length cap — if combined > 12 words, drop the closer.
        # Content wins over brand pattern at the extreme.
        coral_word_count = len(coral_part.split())
        closer_word_count = len(closer.split())
        if coral_word_count + closer_word_count > 12:
            closer = ''

        return (coral_part, closer)

    def _render_survey_card(self) -> str:
        """One-shot in-digest survey card: 'Do you receive a weekly recap
        email from your kid's school?' Renders only when the user has
        neither answered nor dismissed. Lives at the very top of the
        digest body — above the hero — so it's the first thing the
        parent sees and a single click resolves it.

        Once survey_answered_at OR survey_dismissed_at is set, this
        returns '' and never appears in the user's digests again.

        Suppressed entirely when self._v2_skip_survey_card is True —
        used by marketing mock-up endpoints so the survey doesn't
        appear in screenshots / ads.

        RETIRED 2026-05-13. Survey card is no longer shown in any
        digest. Function preserved as dead-but-parked (same pattern as
        the *_ALLOWLIST constants documented in CLAUDE.md) so the
        survey can be revived later by removing the early return below
        and restoring the call sites' behavior. The two call sites
        (v1 layout at line ~1029 and v2 layout at line ~5763) still
        invoke this function; they just get '' and skip rendering.
        """
        return ''
        if getattr(self, '_v2_skip_survey_card', False):
            return ''
        if not self.user_id or not self.db:
            return ''
        try:
            state = self.db.get_survey_state(self.user_id)
        except Exception as e:
            print(f"[digest survey] get_survey_state failed: {e}")
            return ''
        if state.get('answered_at') or state.get('dismissed_at'):
            return ''

        try:
            answer_url = signed_survey_url(self.base_url, self.user_id, '/survey/recap-cadence')
            skip_url = signed_survey_url(self.base_url, self.user_id, '/survey/recap-cadence')
            # Skip lives at /survey/skip but uses the SAME signing payload
            # (path='/survey/recap-cadence') so the token round-trips.
            skip_url = skip_url.replace('/survey/recap-cadence?', '/survey/skip?')
        except Exception as e:
            print(f"[digest survey] URL signing failed: {e}")
            return ''

        return (
            '<div style="background:#F8F0E6;border:1px solid #E4DCD0;border-radius:14px;'
            'padding:18px 22px;margin:0 0 24px 0;">'
            '<div style="font-family:Nunito,-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif;'
            'font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;'
            'text-transform:uppercase;margin-bottom:8px;">DailyNest is asking</div>'
            '<p style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;font-size:17px;'
            'line-height:1.5;color:#1a1a1f;margin:0 0 14px 0;">'
            'Quick question. We\'re building something new and your answer will help shape it. '
            'Takes 10 seconds.</p>'
            f'<a href="{answer_url}" style="display:inline-block;background:#4A7AE5;color:white;'
            'font-family:Nunito,sans-serif;font-size:13px;font-weight:700;padding:9px 18px;'
            'border-radius:100px;text-decoration:none;margin-right:10px;">'
            'Answer in 10 seconds →</a>'
            f'<a href="{skip_url}" style="display:inline-block;'
            'font-family:Nunito,sans-serif;font-size:13px;font-weight:600;color:#8a8a94;'
            'text-decoration:none;padding:9px 6px;">Skip</a>'
            '</div>'
        )

    def _v2_render_recap_block(self, class_life: list, media_links: list,
                                magazine_headline: str = '') -> str:
        """Magazine-style 'From this week' hero block. Replaces the
        greeting+narrative at the top of the digest body when class_life
        is non-empty. Each kid gets:
          - kid pill
          - 2-3 sentence narrative in the teacher's voice (preserved)
          - 'See photos →' link if a media_link is attributed to this kid
          - 'Read the full update →' link to the source email (signed)

        Behavior when only some kids have class_life this week (e.g.,
        Sarah sent the 1S Update but Lucie's teacher is silent): the
        recap renders with whichever kids have data. We do NOT suppress
        the recap just because one kid is missing — the wow moment of
        seeing Jack's week in the teacher's voice is still load-bearing
        even when Lucie's class is quiet. The other kid's absence is
        intentional silence, not a bug.

        Headline degrades gracefully when content is thin — see
        _v2_compose_recap_headline.
        """
        if not class_life:
            return ''

        # Sort: Jack first, then alphabetical by kid name. Preserves a
        # stable ordering across digests so the user always sees their
        # kids in the same sequence.
        kid_order = sorted({(cl.get('child') or '').strip() for cl in class_life if cl.get('child')})
        cl_by_kid = {(cl.get('child') or '').strip(): cl for cl in class_life}

        # Group media links by kid for easy lookup
        from collections import defaultdict
        ml_by_kid = defaultdict(list)
        for ml in (media_links or []):
            kid = (ml.get('child') or '').strip() or 'Family'
            # Generic sentinels all key under 'Family' so the get('Family')
            # fallback below catches them (the parser may now stamp 'Unknown').
            if kid.lower() in ('unknown', 'both'):
                kid = 'Family'
            ml_by_kid[kid].append(ml)

        # Photo-album callout — render the most recent album (last item
        # in the media_links list) as a prominent link above the photos
        # grid. Album URLs are tagged with kind='album' by the parser
        # post-processor (see claude_parser.py). When multiple albums
        # are present, the most recent one wins; multiple albums in
        # one digest is rare and a single callout reads cleaner.
        album_links = [ml for ml in (media_links or []) if (ml.get('kind') or '').lower() == 'album']
        album_callout_html = ''
        if album_links:
            album = album_links[-1]
            album_url = (album.get('url') or '').strip()
            if album_url:
                album_callout_html = (
                    f'<div style="margin:0 0 22px 0;padding:14px 18px;background:#FFFFFF;'
                    f'border:1px solid #E4DCD0;border-left:3px solid #E8726A;border-radius:0 12px 12px 0;">'
                    f'<div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;'
                    f'color:#E8726A;letter-spacing:2px;text-transform:uppercase;margin:0 0 4px 0;">'
                    f'Photo album</div>'
                    f'<a href="{album_url}" style="display:inline-block;'
                    f'font-family:Nunito,sans-serif;font-size:13px;font-weight:700;'
                    f'color:#4A7AE5;text-decoration:none;letter-spacing:0.3px;">'
                    f'View the full album →</a></div>'
                )

        # Magazine headline — brand signature: coral regular + italic blue closer.
        coral_part, closer_part = self._v2_compose_recap_headline(
            class_life, magazine_headline=magazine_headline,
        )
        if coral_part:
            # Trailing period only if no closer (closer carries its own).
            coral_with_period = _esc(coral_part) + ('.' if not closer_part else '.')
            closer_html = (
                f' <em style="font-style:italic;font-weight:400;color:#4A7AE5;">{_esc(closer_part)}</em>'
            ) if closer_part else ''
            headline_html = (
                f'<h1 class="dn-recap-headline" style="font-family:\'Fraunces\',Georgia,serif;'
                f'font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;'
                f'margin:0 0 28px 0;letter-spacing:-0.5px;">'
                f'{coral_with_period}{closer_html}</h1>'
            )
        else:
            headline_html = ''

        # Per-kid sections
        kid_blocks = []
        for kid in kid_order:
            cl = cl_by_kid[kid]
            narrative = (cl.get('narrative') or '').strip()
            if not narrative:
                continue
            gmail_id = cl.get('gmail_id', '')
            source_url = self._v2_source_url(gmail_id)

            # Link hierarchy: "Read the full update" is the PRIMARY visual
            # link (heavier weight, underlined, blue). "Photos" is the
            # SECONDARY (lighter pill, smaller). Reasoning: the meaningful
            # action on a recap is reading the source — the photo album
            # is a nice-to-have side door. Both render inline in a single
            # row so the secondary doesn't visually outweigh the primary.
            photo_links = ml_by_kid.get(kid) or []
            if not photo_links:
                photo_links = ml_by_kid.get('Family') or []

            primary_link_html = ''
            if source_url:
                primary_link_html = (
                    f'<a href="{source_url}" '
                    f'style="font-family:Nunito,sans-serif;font-size:14px;font-weight:700;'
                    f'color:#4A7AE5;text-decoration:none;border-bottom:1px solid #4A7AE5;'
                    f'padding-bottom:2px;margin-right:18px;">'
                    f'Read the full update →</a>'
                )

            secondary_link_html = ''
            if photo_links:
                ml = photo_links[0]
                url = (ml.get('url') or '').strip()
                label = (ml.get('label') or 'See photos').strip()
                if url:
                    secondary_link_html = (
                        f'<a href="{url}" style="display:inline-block;'
                        f'background:#FBE6E1;color:#1a1a1f;'
                        f'font-family:Nunito,sans-serif;font-size:12px;font-weight:500;'
                        f'padding:4px 12px;border-radius:100px;text-decoration:none;'
                        f'border:1px solid #E4DCD0;">'
                        f'&#x1F4F7; &nbsp;{_esc(label)}</a>'
                    )

            links_html = ''
            if primary_link_html or secondary_link_html:
                links_html = (
                    f'<div style="margin-top:14px;display:block;line-height:1.8;">'
                    f'{primary_link_html}{secondary_link_html}</div>'
                )

            kid_blocks.append(
                f'<div style="margin-bottom:28px;">'
                f'{self._v2_kid_pill(kid)}'
                f'<p style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;'
                f'font-size:16px;line-height:1.65;color:#2a2a33;margin:10px 0 0 0;">'
                f'{_esc(narrative)}</p>'
                f'{links_html}'
                f'</div>'
            )

        kids_html = ''.join(kid_blocks)
        if not kids_html and not album_callout_html:
            return ''

        # Eyebrow + headline + album callout (if any) + per-kid blocks
        return (
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
            f'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 16px 0;">'
            f'From this week</div>'
            f'{headline_html}'
            f'{album_callout_html}'
            f'{kids_html}'
        )

    def _v2_render_notable_announcements_block(self, announcements: list) -> str:
        """Year-shaping school broadcasts that don't fit events/actions —
        calendar releases, registration windows, major policy changes,
        archive links. Renders above the schedule changes block.

        Visual treatment: cream-deep card, coral 'Heads up' eyebrow,
        Fraunces title, italic Fraunces description, blue primary CTA.
        Same chrome family as the schedule-changes block but a softer
        accent (the urgency is informational, not red-flag).
        """
        # ============================================================
        # PAUSED 2026-05-13 — block suppressed for ALL users.
        #
        # Why: only 2 of 31 sampled users produced notable_announcements
        # data; the one render we could confirm (alixgrosbard@gmail.com,
        # 2026-05-13 7am digest) classified a Fieldston Fashion Show
        # livestream as type=archive_link and surfaced it after the
        # event was over. Two structural problems behind that single
        # bad render:
        #   (1) the schema has no `livestream` type, so the parser
        #       stretches `archive_link` to cover live broadcasts.
        #   (2) the data model has no date field on a notable_announcement,
        #       so the renderer can't suppress past-event entries.
        # Continuing to ship potentially-wrong cards while the proper
        # fix is in flight is the wrong call.
        #
        # Unpause condition: livestream type + past-event suppression
        # both shipped. Tracked at:
        #   https://www.notion.so/35f4f2f99ec581598ae2d20561302683
        #
        # Parser is intentionally NOT paused. claude_parser.py continues
        # tagging notable_announcements into parsed_data so the data
        # keeps flowing; only the renderer is dark. When the proper fix
        # ships, no backfill gap.
        # ============================================================
        return ''

        if not announcements:
            return ''
        rows = []
        for na in announcements:
            title = (na.get('title') or '').strip()
            if not title:
                continue
            desc = (na.get('description') or '').strip()
            url = (na.get('url') or '').strip()
            cta_label = (na.get('cta_label') or 'Open link').strip()
            kid = na.get('child') or 'Family'

            cta_html = ''
            if url:
                cta_html = (
                    f'<a href="{url}" style="display:inline-block;background:#4A7AE5;color:white;'
                    f'font-family:Nunito,sans-serif;font-size:13px;font-weight:700;'
                    f'padding:9px 18px;border-radius:100px;text-decoration:none;'
                    f'margin-top:14px;">{_esc(cta_label)} →</a>'
                )
            desc_html = (
                f'<p style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
                f'font-weight:400;font-size:15px;line-height:1.55;color:#4a4a52;'
                f'margin:8px 0 0 0;">{_esc(desc)}</p>'
            ) if desc else ''
            rows.append(
                f'<div style="margin-bottom:14px;">'
                f'<div style="margin-bottom:4px;">{self._v2_kid_pill(kid)}</div>'
                f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:18px;'
                f'line-height:1.35;color:#1a1a1f;font-weight:500;">{_esc(title)}</div>'
                f'{desc_html}'
                f'{cta_html}'
                f'</div>'
            )
        rows_html = ''.join(rows)
        return (
            f'<div style="background:#F8F0E6;border:1px solid #E4DCD0;border-radius:10px;'
            f'padding:18px 22px;margin:24px 0 0 0;">'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
            f'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin-bottom:12px;">'
            f'Heads up</div>'
            f'{rows_html}</div>'
        )

    def _v2_render_schedule_changes_block(self, schedule_changes: list) -> str:
        """Red-flag schedule-change block. Rendered at the top of the body
        when there's at least one change. 3px coral left rule + bold copy.

        Carries the same affordance row as regular event/action rows so
        the parent can act on a schedule change just like any other item:
          + Calendar → grab the corrected time into their calendar
          Who's got it? → assign the change to a co-parent
          Edit → fix kid attribution if we routed it wrong (feeds the
                 same learning loop we run on regular events)
          See email → verify the source
          Dismiss → tell us this one isn't relevant (signal we mine)
        Each row needs a stable event_id (set by main.py's
        schedule_change persistence loop into pending_events with
        memory_type='schedule_change'). When event_id isn't on the
        dict yet, falls back to find_pending_event_id by (user, title,
        date) — same fallback the regular event row uses.
        """
        if not schedule_changes:
            return ''
        # NEAR-TERM GATE (2026-06-28): the red-flag box is a "skim this before
        # your day" alert, so it must carry only IMMINENT changes. A cancellation
        # weeks out (e.g. a tutor pre-cancelling Jul/Aug sessions) is noise here,
        # not an alert — it turned Frances's digest into a top-of-page eyesore
        # (her changes were all 11+ days out). Keep only undated changes or those
        # within the next 2 days; far-future ones drop OUT of the box (they still
        # render as ordinary rows if a dated event version exists). Fail-open.
        try:
            _today = self._v2_now_local().date()

            def _near_term(sc):
                d = (sc.get('date') or '')[:10]
                if not d:
                    return True
                try:
                    return (datetime.strptime(d, '%Y-%m-%d').date()
                            - _today).days <= 2
                except Exception:
                    return True
            schedule_changes = [s for s in schedule_changes if _near_term(s)]
            if not schedule_changes:
                return ''
        except Exception as _ng_e:
            print(f"[v2 SC] near-term gate skipped (non-fatal): {_ng_e}")
        rows = []
        for sc in schedule_changes:
            change = (sc.get('change') or '').strip()
            date_iso = (sc.get('date') or '')[:10]
            date_label = self._v2_format_date(date_iso) if date_iso else ''
            kid = sc.get('child') or 'Family'
            new_time = (sc.get('new_time') or '').strip()
            extra = f' &middot; new time: <strong>{_esc(new_time)}</strong>' if new_time else ''
            date_html = (
                f'<span style="color:#8a8a94;font-family:Nunito,sans-serif;font-size:13px;font-weight:600;">'
                f'{_esc(date_label)}{extra}</span>'
            ) if date_label else ''

            # Resolve event_id: prefer the in-place stamp from main.py's
            # schedule_change persistence loop; fall back to a DB lookup
            # by (user, title, date) when the stamp is missing.
            event_id = sc.get('event_id') or ''
            if not event_id and self.db and self.user_id:
                try:
                    event_id = self.db.find_pending_event_id(
                        self.user_id, change, date_iso
                    ) or ''
                except Exception as e:
                    print(f"[v2 SC] event_id fallback lookup failed: {e}")

            primary_links = []
            secondary_links = []

            # + Calendar — needs date, no event_id required. Stitches
            # new_time into start so the calendar event reflects the
            # corrected time when one was given.
            try:
                full_date = sc.get('date') or ''
                if new_time and full_date and 'T' not in full_date and ' ' not in full_date:
                    import re as _re_t
                    m = _re_t.match(r'^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$',
                                     new_time, _re_t.IGNORECASE)
                    if m:
                        hh = int(m.group(1))
                        mm = int(m.group(2) or 0)
                        mer = (m.group(3) or '').lower()
                        if mer == 'pm' and hh < 12:
                            hh += 12
                        elif mer == 'am' and hh == 12:
                            hh = 0
                        full_date = f"{full_date[:10]} {hh:02d}:{mm:02d}"
                cal_url = _gcal_url(
                    title=change,
                    start=full_date,
                    end=None,
                    description=change,
                    all_day=(' ' not in full_date and 'T' not in full_date),
                    child_name=kid if kid not in ('Family', '', 'Unknown') else None,
                )
                if cal_url:
                    tracked_cal = signed_track_url(
                        self.base_url, self.user_id, 'event', event_id,
                        'add_to_calendar', cal_url, source='digest',
                    ) if event_id else cal_url
                    primary_links.append(
                        f'<a href="{tracked_cal}" style="font-family:Nunito,sans-serif;'
                        f'font-size:11px;font-weight:700;color:#4A7AE5;text-decoration:none;'
                        f'letter-spacing:0.3px;">+ Calendar</a>'
                    )
            except Exception as e:
                print(f"[v2 SC] gcal URL error: {e}")

            # Who's got it? — needs event_id.
            if event_id:
                try:
                    existing = self.db.get_item_assignment(self.user_id, 'event', event_id) if self.db and self.user_id else None
                    assign_link = self._v2_render_assignment_block('event', event_id, existing, inline=True)
                    if assign_link:
                        primary_links.append(assign_link)
                except Exception as e:
                    print(f"[v2 SC] assignment render failed: {e}")

            # Edit — needs event_id + global enable.
            if event_id and self._fix_it_enabled:
                try:
                    fix_url = signed_fix_url(self.base_url, self.user_id, 'event', event_id)
                    if fix_url:
                        tracked_fix = signed_track_url(
                            self.base_url, self.user_id, 'event', event_id,
                            'edit', fix_url, source='digest',
                        )
                        secondary_links.append(
                            f'<a href="{tracked_fix}" style="font-family:Nunito,sans-serif;'
                            f'font-size:10px;font-weight:600;color:#8a8a94;text-decoration:none;'
                            f'letter-spacing:0.3px;">Edit</a>'
                        )
                except Exception as e:
                    print(f"[Edit] schedule_change row render failed: {e}")

            # See email — needs gmail_id.
            gmail_id = sc.get('gmail_id') or sc.get('source_email_id') or ''
            source_url = self._v2_source_url(gmail_id)
            if source_url:
                tracked_src = signed_track_url(
                    self.base_url, self.user_id, 'event', event_id,
                    'see_email', source_url, source='digest',
                ) if event_id else source_url
                secondary_links.append(
                    f'<a href="{tracked_src}" style="font-family:Nunito,sans-serif;'
                    f'font-size:10px;font-weight:600;color:#8a8a94;text-decoration:none;'
                    f'letter-spacing:0.3px;">See email</a>'
                )

            # Dismiss — needs event_id + global enable + eligibility.
            if event_id and self._dismiss_enabled() and self._dismiss_eligible(sc):
                try:
                    dismiss_url = signed_dismiss_url(self.base_url, self.user_id, event_id)
                    if dismiss_url:
                        tracked_dismiss = signed_track_url(
                            self.base_url, self.user_id, 'event', event_id,
                            'dismiss', dismiss_url, source='digest',
                        )
                        secondary_links.append(
                            f'<a href="{tracked_dismiss}" style="font-family:Nunito,sans-serif;'
                            f'font-size:10px;font-weight:600;color:#8a8a94;text-decoration:none;'
                            f'letter-spacing:0.3px;">Dismiss</a>'
                        )
                except Exception as e:
                    print(f"[Smart Dismiss] schedule_change row render failed: {e}")

            sep = (
                '<span style="color:#C9C2B5;font-family:Nunito,sans-serif;'
                'font-size:11px;margin:0 6px;">&middot;</span>'
            )
            tier_gap = '<span style="display:inline-block;width:18px;"></span>'
            affordance_parts = []
            if primary_links:
                affordance_parts.append(
                    '<span style="white-space:nowrap;">' + sep.join(primary_links) + '</span>'
                )
            if secondary_links:
                affordance_parts.append(
                    '<span style="white-space:nowrap;">' + sep.join(secondary_links) + '</span>'
                )
            affordance_html = ''
            if affordance_parts:
                affordance_html = (
                    f'<div style="margin-top:8px;line-height:1.6;">'
                    + tier_gap.join(affordance_parts)
                    + '</div>'
                )

            _sc_row_html = (
                f'<div style="margin-bottom:14px;">'
                f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:16px;line-height:1.45;'
                f'color:#1a1a1f;font-weight:500;">{self._v2_kid_pill(kid)} &nbsp;{_esc(change)}</div>'
                f'<div style="margin-top:4px;">{date_html}</div>'
                f'{affordance_html}</div>'
            )
            rows.append(_sc_row_html)
            # Count-accuracy: a schedule-change row is a full operational row a
            # schedule-change lead is drawn from, but it renders OUTSIDE
            # _v2_render_sorted_rows, so record it here too (folds never touch
            # this block, so its rows always survive into the body).
            try:
                _tracker = getattr(self, '_v2_rendered_op_rows', None)
                if _tracker is not None and _sc_row_html:
                    _tracker.append(_sc_row_html)
            except Exception:
                pass
        rows_html = ''.join(rows)
        return (
            f'<div style="background:#FBE6E1;border-left:3px solid #E8726A;border-radius:6px;'
            f'padding:16px 18px;margin:24px 0 0 0;">'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
            f'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin-bottom:8px;">Schedule change</div>'
            f'{rows_html}</div>'
        )

    def _v2_render_memory_hook_footer(self, this_week: list, coming_up: list) -> str:
        """Memory hook footer: per-kid CTA linking to their timeline page.

        Counts 'durable' items per kid for today's digest. For now (Phase A),
        durable means events (not actions/brings). Phase B's memory_type
        field will let us be more precise. Items with kid='Family' are
        excluded — Family-tagged items don't belong to any one kid timeline.
        """
        from collections import Counter
        counts = Counter()
        for ev in (this_week or []) + (coming_up or []):
            kid = self._v2_effective_kid(ev)
            # A school-wide notice can carry a comma-joined multi-kid value
            # ("charlie,louie"). Split it so each kid is counted on their own
            # timeline instead of a fabricated "Charlie,louie" pseudo-child.
            for part in str(kid or '').split(','):
                kl = part.strip().lower()
                if not kl or kl in ('family', 'unknown', 'both'):
                    continue
                counts[kl] += 1
        if not counts:
            return ''
        rows = []
        for kid_lower, count in counts.most_common():
            # Title-case each word so "louie" -> "Louie" and "mary jane" ->
            # "Mary Jane" (str.capitalize would lowercase the rest).
            kid_display = ' '.join(w.capitalize() for w in kid_lower.split())
            # Slug is first-token-only, lowercased, alphanumeric. The
            # /k/<name> route resolver also matches on first-token, so the
            # link works for "Mary Jane" → /k/mary as well as single-name
            # kids like "Jack" → /k/jack.
            first_token = kid_lower.split()[0] if kid_lower.split() else kid_lower
            slug = ''.join(c for c in first_token if c.isalnum() or c == '-')
            if not slug:
                continue
            href = f"{self.base_url}/k/{slug}"
            label = f"{count} moment{'s' if count != 1 else ''}"
            rows.append(
                f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:15px;'
                f'line-height:1.55;color:#4a4a52;margin-bottom:6px;">'
                f'We added <strong style="color:#1a1a1f;">{label}</strong> to '
                f'<strong style="color:#1a1a1f;">{_esc(kid_display)}</strong>\'s timeline today. &nbsp;'
                f'<a href="{href}" style="color:#E8726A;text-decoration:none;font-weight:700;'
                f'font-family:Nunito,sans-serif;font-size:13px;">View timeline →</a></div>'
            )
        rows_html = ''.join(rows)
        return (
            f'<div style="margin:36px 0 0 0;padding:20px 22px;background:#FDF8F3;'
            f'border:1px solid #E4DCD0;border-radius:10px;">'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
            f'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin-bottom:10px;">'
            f'Memory kept</div>{rows_html}</div>'
        )

    # ===== Saturday recap helpers ==========================================
    # The Saturday weekly recap is a different product than the daily
    # digest. Same template, different render path:
    #   - Triggers only on Saturday in the user's TZ, when class_life
    #     narratives exist for the past 7 days.
    #   - Strips Today / Coming up / Looking ahead — those are Mon-Fri's
    #     operational job, the recap is editorial.
    #   - Magazine hero per kid (already shipped) + a Claude-generated
    #     closing paragraph below a coral 3px rule.
    #   - First-recap banner at the top, one time per user.
    #   - Subject leads with kid names, not items.
    #
    # All five helpers below short-circuit safely when self.user_id or
    # self.db is missing (preview mode, ad-hoc test renders) so the
    # daily path is never blocked.

    def _should_render_sunday_lookahead(self, parsed_data: Dict) -> bool:
        """True when the user's local time-of-day is Sunday and we should
        render the forward-looking weekly format. Saturday recap takes
        precedence on Saturdays. Force-overridable via
        self._v2_force_sunday for admin previews.
        """
        if getattr(self, '_v2_force_sunday', False):
            return True
        # If Saturday recap is active, that wins
        try:
            if self._v2_is_saturday_recap(parsed_data):
                return False
        except Exception:
            pass
        if not self.user_id or not self.db:
            return False
        try:
            user = self.db.get_user(self.user_id) or {}
            tz_name = user.get('timezone') or 'America/New_York'
            try:
                import pytz
                tz = pytz.timezone(tz_name)
            except Exception:
                import pytz
                tz = pytz.timezone('America/New_York')
            return datetime.now(tz).weekday() == 6  # 6 = Sunday
        except Exception:
            return False

    def _v2_is_saturday_recap(self, parsed_data: Dict) -> bool:
        """LEGACY — Saturday-only recap was retired May 2026. Magazine
        recap is now content-triggered (any day with class_life material)
        rather than gated on weekday. Returns False unconditionally so
        the legacy strip-and-replace branch in _generate_html_v2 stays
        dormant. Callers reading self._v2_is_sat_recap will see False
        and fall through to the normal operational-sections render.

        The actual content-trigger lives at the recap_html composition
        site in _generate_html_v2 — class_life from this batch OR a
        3-day class_life_history lookback drives whether the magazine
        renders alongside Today / Coming up / Looking ahead.
        """
        return False

    def _v2_hydrate_saturday_class_life(self, parsed_data: Dict) -> list:
        """Merge this run's class_life with the 7-day lookback from
        class_life_history. One narrative per (kid, source_email) —
        prefer the freshly-parsed entry when there's a collision so
        in-flight prompt improvements aren't shadowed by an older
        cached row.

        Returns the merged list in the same shape parsed_data['class_life']
        has — child / narrative / headline_phrase / gmail_id / source_subject.
        """
        fresh = list(parsed_data.get('class_life') or [])
        seen = set()
        for cl in fresh:
            key = ((cl.get('child') or '').strip(),
                   (cl.get('gmail_id') or '').strip())
            seen.add(key)
        if not self.user_id or not self.db:
            return fresh
        try:
            history = self.db.get_class_life_for_week(self.user_id, days=7)
        except Exception as e:
            print(f"[saturday recap] history fetch failed: {e}")
            return fresh
        for row in history:
            kid = (row.get('child_name') or '').strip()
            gid = (row.get('source_email_id') or '').strip()
            key = (kid, gid)
            if key in seen:
                continue
            fresh.append({
                'child': kid,
                'narrative': row.get('narrative') or '',
                'headline_phrase': row.get('headline_phrase') or '',
                'gmail_id': gid,
                'source_subject': row.get('source_subject') or '',
            })
            seen.add(key)
        return fresh

    def _v2_subject_for_saturday_recap(self, class_life: list) -> str:
        """Subject ladder for the Saturday weekly recap. Leads with kid
        names whenever possible — the kid's name is the most opened-on
        signal a parent has. Ladder:

          1. Two+ kids with narratives: 'Saturday from DailyNest: <Kid> and <Kid>'s week'
          2. One kid: 'Saturday from DailyNest: <Kid>'s week'
          3. No kid attribution at all (only Family-level): 'Saturday from DailyNest: This week, kept'

        Apostrophe handling: when a kid's name ends in 's' we use the
        bare apostrophe (Lucas' week) per AP style; otherwise 's.
        """
        kids = []
        for cl in class_life or []:
            kid = (cl.get('child') or '').strip()
            if kid and kid.lower() not in ('family', 'unknown', 'both', '') and kid not in kids:
                kids.append(kid)

        def _possessive(name: str) -> str:
            if not name:
                return name
            return f"{name}'" if name[-1].lower() == 's' else f"{name}'s"

        if len(kids) >= 2:
            # Cap at two surfaced names so the subject doesn't blow past
            # ~70 chars on three- and four-kid families. Third+ kid is
            # implicit in the body.
            return f"Saturday from DailyNest: {kids[0]} and {_possessive(kids[1])} week"
        if len(kids) == 1:
            return f"Saturday from DailyNest: {_possessive(kids[0])} week"
        return "Saturday from DailyNest: This week, kept"

    def _v2_compose_saturday_closing(self, class_life: list) -> str:
        """Generate a 1-2 sentence calm, capable-friend closing paragraph
        for the Saturday recap. Lives below the magazine + a coral 3px
        rule, replaces the operational sections.

        Uses Claude (Sonnet) when ANTHROPIC_API_KEY is set; falls back to
        a deterministic library when it isn't or the call fails. The
        result is cached on self._saturday_closing_cache for the lifetime
        of this DigestSender instance so the subject + HTML render share
        the same paragraph.
        """
        cached = getattr(self, '_saturday_closing_cache', None)
        if cached:
            return cached

        # Stable deterministic fallbacks. Small library so two adjacent
        # Saturdays don't repeat. Picked by salt of (user_id, today's
        # ISO date) in _v2_pick_closer style.
        FALLBACKS = (
            "Filed away for the family record. See you Monday.",
            "Quietly captured. Have a slow weekend.",
            "Saved to your timeline. Until next week.",
            "Their week, kept. Enjoy the quiet.",
        )

        narratives = [
            (cl.get('narrative') or '').strip()
            for cl in (class_life or [])
            if (cl.get('narrative') or '').strip()
        ]
        if not narratives:
            # Nothing to riff on — pick a fallback deterministically.
            import hashlib as _hashlib
            seed = f"{self.user_id or 'anon'}:{self._v2_now_local().strftime('%Y-%m-%d')}"  # user-tz anchor (defect 1)
            idx = int(_hashlib.sha256(seed.encode('utf-8')).hexdigest(), 16) % len(FALLBACKS)
            self._saturday_closing_cache = FALLBACKS[idx]
            return self._saturday_closing_cache

        api_key = os.environ.get('ANTHROPIC_API_KEY')
        if not api_key:
            import hashlib as _hashlib
            seed = f"{self.user_id or 'anon'}:{self._v2_now_local().strftime('%Y-%m-%d')}"  # user-tz anchor (defect 1)
            idx = int(_hashlib.sha256(seed.encode('utf-8')).hexdigest(), 16) % len(FALLBACKS)
            self._saturday_closing_cache = FALLBACKS[idx]
            return self._saturday_closing_cache

        # Claude call. Sonnet 4.0 — same model as the parser. Short
        # output, low temperature for tone consistency. Anthropic
        # SDK already a dependency of the project (claude_parser.py).
        try:
            from anthropic import Anthropic
            client = Anthropic(api_key=api_key)
            joined_narratives = "\n\n".join(narratives[:6])  # cap on prompt size
            prompt = (
                "You are writing the closing paragraph of a calm, weekly "
                "family-life recap email. Below are 1-6 narrative paragraphs "
                "from this family's school newsletters from the past week. "
                "Write a single closing paragraph (1-2 short sentences, max 35 "
                "words total) that:\n"
                "- gently acknowledges the texture of the week without naming "
                "specific kids or specific events\n"
                "- ends with a soft sign-off appropriate for Saturday morning "
                "(e.g., 'Have a slow weekend.', 'See you Monday.')\n"
                "- avoids exclamation points, emojis, corporate phrases, "
                "and 'AI' buzzwords\n"
                "- uses contractions, plain language\n"
                "- never refers to itself as 'we' or 'DailyNest'\n\n"
                "Output ONLY the paragraph itself — no preface, no quotes, "
                "no labels.\n\n"
                "Narratives from this week:\n\n"
                f"{joined_narratives}"
            )
            resp = client.messages.create(
                model='claude-sonnet-4-6',
                max_tokens=120,
                temperature=0.4,
                messages=[{'role': 'user', 'content': prompt}],
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(resp, caller='recap_headline',
                             model='claude-sonnet-4-6',
                             user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            text = ''
            for block in resp.content:
                if hasattr(block, 'text'):
                    text += block.text
            text = text.strip().strip('"').strip()
            # Sanity-check: under 50 words, single paragraph.
            if not text or len(text.split()) > 60:
                raise ValueError(f"Saturday closing failed sanity check: {text!r}")
            self._saturday_closing_cache = text
            return text
        except Exception as e:
            print(f"[saturday recap] Claude closing failed, using fallback: {e}")
            import hashlib as _hashlib
            seed = f"{self.user_id or 'anon'}:{self._v2_now_local().strftime('%Y-%m-%d')}"  # user-tz anchor (defect 1)
            idx = int(_hashlib.sha256(seed.encode('utf-8')).hexdigest(), 16) % len(FALLBACKS)
            self._saturday_closing_cache = FALLBACKS[idx]
            return self._saturday_closing_cache

    def _v2_render_saturday_closing_html(self, paragraph: str) -> str:
        """Coral 3px left rule + Fraunces italic, the project's standard
        pullquote pattern. Lives below the magazine, above the footer.
        """
        if not paragraph:
            return ''
        return (
            '<div style="margin:36px 0 0 0;padding:6px 0 6px 18px;'
            'border-left:3px solid #E8726A;">'
            '<p style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
            'font-weight:400;font-size:18px;line-height:1.55;color:#1a1a1f;'
            f'margin:0;">{_esc(paragraph)}</p>'
            '</div>'
        )

    def _v2_render_first_recap_banner(self) -> str:
        """One-time intro banner the first Saturday a user receives the
        recap. Sets seen_first_saturday_recap=1 immediately so a re-fire
        of the same digest doesn't show it twice. Returns '' on every
        Saturday after the first.
        """
        if not self.user_id or not self.db:
            return ''
        try:
            user = self.db.get_user(self.user_id)
            if not user:
                return ''
            if int(user.get('seen_first_saturday_recap') or 0) == 1:
                return ''
            # Mark it seen now (before send completes) so a partial
            # delivery + retry doesn't double-banner. Failure to write
            # is non-fatal — we'd just show the banner one extra time.
            try:
                self.db.update_user(self.user_id, seen_first_saturday_recap=1)
            except Exception as e:
                print(f"[saturday recap] couldn't mark banner seen: {e}")
        except Exception as e:
            print(f"[saturday recap] first-recap banner check failed: {e}")
            return ''
        return (
            '<div style="background:#F8F0E6;border:1px solid #E4DCD0;'
            'border-radius:14px;padding:18px 22px;margin:0 0 24px 0;">'
            '<div style="font-family:Nunito,sans-serif;font-size:12px;'
            'font-weight:800;color:#E8726A;letter-spacing:2.4px;'
            'text-transform:uppercase;margin-bottom:8px;">New on Saturdays</div>'
            '<p style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;'
            'font-size:17px;line-height:1.5;color:#1a1a1f;margin:0;">'
            "Each Saturday, your kids' week, kept in your family's record. "
            "Nothing to do, just to read. "
            '<a href="' + self.base_url + '/settings" '
            'style="color:#4A7AE5;font-family:Nunito,sans-serif;font-size:13px;'
            'font-weight:600;text-decoration:none;">'
            'Turn off →</a></p>'
            '</div>'
        )
    # ===== End Saturday recap helpers ======================================

    def _v2_subject_for_combined(self, schedule_changes: list, actions: list,
                                  this_week: list, coming_up: list) -> str:
        """Subject line that leads with the most specific upcoming item,
        not a count. Falls back through schedule changes → today's most
        urgent action → next event → quiet day."""
        _now_local = self._v2_now_local()
        today_str = _now_local.strftime('%Y-%m-%d')
        _time_aware = self._v2_marquee_time_aware()

        # SUBJECT-LINE GUARD (2026-06-21): never LEAD the subject with a
        # marketing item, a leading $/payment amount, or a low-confidence
        # item. Filter each candidate pool through it before picking a lead;
        # an empty pool falls through to the next clause, worst case the
        # generic "Quiet day." voice. Pure safety.
        def _eligible(items, text_key):
            return [it for it in (items or [])
                    if not self._subject_lead_blocked(it.get(text_key) or '', it)]

        # 1. Schedule change today wins — highest signal.
        sc_today = [s for s in schedule_changes if (s.get('date') or '')[:10] == today_str]
        sc_today = _eligible(sc_today, 'change')
        if sc_today:
            text = (sc_today[0].get('change') or '').strip()
            return f"DailyNest: {truncate_at_word(text, 90)}"

        # 2. Today's most urgent action. Time-aware filter (founder) so the
        # subject agrees with the hero: a today action whose time has passed
        # (incl. a date-only one in the evening) drops here and we fall through.
        actions_today = [a for a in actions if (a.get('deadline') or '')[:10] == today_str]
        if actions_today and _time_aware:
            actions_today = [a for a in actions_today
                             if self._v2_marquee_still_live(a, False, _now_local)]
        actions_today = _eligible(actions_today, 'task')
        if actions_today:
            high = [a for a in actions_today if (a.get('urgency') or '').lower() == 'high']
            pick = (high or actions_today)[0]
            raw_task = (pick.get('task') or '').strip()
            task = self._v2_sanitize_title(self._v2_strip_trailing_date(raw_task))
            kid = pick.get('child') or ''
            if kid and kid.lower() not in ('family', 'unknown', 'both', ''):
                return f"DailyNest: {truncate_at_word(task, 80)} for {kid} today."
            return f"DailyNest: {truncate_at_word(task, 80)} today."

        # 3. Today's events. Founder-gated time-aware filter so the subject
        # marquee agrees with the body hero: a today event whose time has passed
        # (incl. a date-only event in the evening) is dropped here and we fall
        # through to step 4 (next upcoming event), preserving the empty-state
        # subject fix that names the next item rather than a stale one.
        events_today = [e for e in this_week if (e.get('date') or '')[:10] == today_str]
        if events_today and _time_aware:
            events_today = [e for e in events_today
                            if self._v2_marquee_still_live(e, True, _now_local)]
        events_today = _eligible(events_today, 'title')
        if events_today:
            ev = events_today[0]
            raw_title = (ev.get('title') or '').strip()
            title = self._v2_sanitize_title(self._v2_strip_trailing_date(raw_title))
            return f"DailyNest: {truncate_at_word(title, 90)} today."

        # 4. Next upcoming event (this week then beyond). For the founder, a
        # today-dated event whose time has passed (incl. a date-only event in
        # the evening) is NOT "upcoming" — drop it so the subject names the next
        # genuinely-ahead item instead of re-surfacing the stale one.
        upcoming = list(this_week) + list(coming_up)
        if _time_aware:
            upcoming = [
                e for e in upcoming
                if (e.get('date') or '')[:10] != today_str
                or self._v2_marquee_still_live(e, True, _now_local)
            ]
        upcoming = _eligible(upcoming, 'title')
        upcoming.sort(key=lambda e: (e.get('date') or ''))
        if upcoming:
            ev = upcoming[0]
            raw_title = (ev.get('title') or '').strip()
            title = self._v2_strip_trailing_date(raw_title)
            iso = (ev.get('date') or '')[:10]
            try:
                ev_dt = datetime.strptime(iso, '%Y-%m-%d')
                return f"DailyNest: {truncate_at_word(title, 80)} on {ev_dt.strftime('%b %-d')}."
            except Exception:
                return f"DailyNest: {truncate_at_word(title, 90)} is coming up."

        # 5. Pending action with no deadline.
        actions_nodl = _eligible(actions, 'task')
        if actions_nodl:
            raw_task = (actions_nodl[0].get('task') or '').strip()
            task = self._v2_strip_trailing_date(raw_task)
            return f"DailyNest: {truncate_at_word(task, 90)}"

        return "DailyNest: Quiet day."

    def _v2_school_short(self, sender_display: str) -> str:
        """Short school label from a sender's display name:
        'Dalton Communications Office' -> 'Dalton'; 'Joe McCauley at ECFS' -> 'ECFS'."""
        s = (sender_display or '').split('<')[0].strip().strip('"').strip()
        if not s:
            return ''
        import re as _re
        m = _re.search(r'\bat\s+([A-Za-z][A-Za-z&.\- ]{1,24})$', s)
        if m:
            return m.group(1).strip()
        _STOP = {'communications', 'office', 'school', 'newsletter', 'pa',
                 'association', 'parents', 'admin', 'administration', 'team',
                 'department', 'dept', 'announcements', 'community'}
        cut = []
        for w in s.split():
            if w.lower().strip('.,') in _STOP:
                break
            cut.append(w)
        return ' '.join(cut[:2]) if cut else s.split()[0]

    def _v2_today_safety_net(self, today_str, today_events, today_actions,
                             rendered_lists):
        """Guarantee any ACTIVE, today-dated stored event/action appears in
        Today (the day-of value prop). Pulls today's items straight from the
        durable store (get_week_ahead_events + get_open_action_items, both of
        which already exclude hidden/dismissed/done), re-applies the grade guard
        (its render-only drops aren't persisted), and force-adds any item not
        already present in rendered_lists. Returns
        (today_events, today_actions, added_count). Fail-open: returns the inputs
        unchanged on any error."""
        if not (self.db and self.user_id):
            return today_events, today_actions, 0
        try:
            def _key(it):
                t = it.get('title') or it.get('task') or it.get('item') or ''
                d = (it.get('date') or it.get('start_time')
                     or it.get('deadline') or '')[:10]
                return (self._v2_effective_kid(it), self._v2_normalize_text(t), d)

            seen = set()
            for lst in rendered_lists:
                for it in (lst or []):
                    try:
                        seen.add(_key(it))
                    except Exception:
                        pass
                    # Tier B: a to-do nested under an event (in _attached_actions)
                    # is already rendering under that event. Add its key so the
                    # safety net below doesn't re-add it as a standalone Today row
                    # (double-render). Same _key fn -> one source of truth.
                    if isinstance(it, dict):
                        for _att in (it.get('_attached_actions') or []):
                            try:
                                seen.add(_key(_att))
                            except Exception:
                                pass

            ev = [e for e in (self.db.get_week_ahead_events(self.user_id) or [])
                  if (e.get('start_time') or '')[:10] == today_str]
            ac = [a for a in (self.db.get_open_action_items(self.user_id) or [])
                  if (a.get('deadline') or '')[:10] == today_str]

            # Respect EXPLICIT sender blocks (a user choice that is filtered at
            # render, not persisted as hidden_at — so the durable queries above
            # still return those rows). Don't re-surface a blocked sender.
            try:
                blk_e = {(b.get('sender_email') or '').lower()
                         for b in (self.db.get_blocked_senders(self.user_id) or [])}
                blk_d = {(b.get('domain') or '').lower()
                         for b in (self.db.get_blocked_domains(self.user_id) or [])}
                if blk_e or blk_d:
                    def _blocked(it):
                        snd = (it.get('source_sender') or '').lower()
                        if not snd:
                            return False
                        if any(e and e in snd for e in blk_e):
                            return True
                        dom = snd.split('@')[-1].strip(' >') if '@' in snd else ''
                        return any(d and d in dom for d in blk_d)
                    ev = [e for e in ev if not _blocked(e)]
                    ac = [a for a in ac if not _blocked(a)]
            except Exception:
                pass

            try:
                from grade_utils import apply_grade_mismatch_guard
                rg, kg = [], {}
                for c in (self.db.get_user_children(self.user_id) or []):
                    g = (c.get('current_grade') or '').strip()
                    if not g and c.get('grade') not in (None, ''):
                        g = str(c.get('grade')).strip()
                    nm = (c.get('name') or '').strip()
                    if g:
                        rg.append(g)
                        if nm:
                            kg[nm] = g
                if rg:
                    ev, _ = apply_grade_mismatch_guard(ev, rg, item_kind='event', kid_grades=kg)
                    ac, _ = apply_grade_mismatch_guard(ac, rg, item_kind='action', kid_grades=kg)
            except Exception as _ge:
                print(f"[today safety-net] grade guard skipped: {_ge}")

            added = 0
            for e in ev:
                x = dict(e)
                x.setdefault('date', e.get('start_time') or '')
                x.setdefault('child', e.get('child_name') or 'Family')
                x.setdefault('gmail_id', e.get('source_email_id') or '')
                if _key(x) in seen:
                    continue
                seen.add(_key(x))
                today_events.append(x)
                added += 1
            for a in ac:
                x = dict(a)
                x.setdefault('deadline', a.get('deadline') or '')
                x.setdefault('child', a.get('child_name') or 'Family')
                x.setdefault('task', a.get('task') or a.get('item') or '')
                x.setdefault('_action_id', a.get('item_id') or '')
                x.setdefault('gmail_id', a.get('source_email_id') or '')
                if _key(x) in seen:
                    continue
                seen.add(_key(x))
                today_actions.append(x)
                added += 1
            return today_events, today_actions, added
        except Exception as e:
            print(f"[today safety-net] helper skipped (non-fatal): {e}")
            return today_events, today_actions, 0

    def _general_school_children(self):
        if hasattr(self, '_gs_children_cache'):
            return self._gs_children_cache
        try:
            self._gs_children_cache = self.db.get_user_children(self.user_id) or []
        except Exception:
            self._gs_children_cache = []
        return self._gs_children_cache

    def _general_school_kid_names(self):
        """Lowercased registered first names for the kid-name guard. Cached."""
        if hasattr(self, '_gs_kid_names_cache'):
            return self._gs_kid_names_cache
        names = set()
        for c in self._general_school_children():
            n = (c.get('name') or '').strip().lower()
            if n:
                names.add(n.split()[0])
        self._gs_kid_names_cache = names
        return names

    # Items that must STAY prominent (full timed row), never demoted into the
    # compact schoolwide block. Includes EARLY DISMISSAL in every form — a parent
    # picking their kid up early is the single most actionable item in the digest.
    # `dismiss\w*` covers dismiss / dismissal / dismissed / dismisses (the school
    # writes "all students dismissed", which the old `dismissal`-only regex missed
    # — Rachel Senio's Jun 9 dismissal got compacted and lost its 11:30/12pm time).
    _GS_ALERT_RE = re.compile(
        r'\b(closure|closed|cancel|postpon|emergenc|strike|snow\s*day|lockdown'
        r'|dismiss\w*|early\s+release|evacuat|shelter|delay)\b', re.IGNORECASE)

    # High-precision SCHOOL-WIDE / school-community title markers. Robust to the
    # bidirectionally-corrupted activity_type column (live: 'Community Conversation
    # about AI' stored 'camp', 'All School Shabbat Dinner' stored 'religious').
    # Grounded in Rachel's real digest. Deliberately specific so a kid's own item
    # never matches.
    _GS_SCHOOLWIDE_RE = re.compile(
        r'\ball[\s-]?school\b|\bschool[\s-]?wide\b|\bcommunity\s+conversation\b'
        r'|\bto\s+school\s+for\b|\benrichment\s+fair\b|\bschool\s+assembly\b'
        r'|\bclosing\s+(?:of\s+school|assembly)\b|\bclosing\s+assembly\b'
        r'|\bsummer\s+(?:library|loan)\b|\blibrary\s+(?:closes?|loans?|books?)\b'
        r'|\bpride\s+march\b|\bcommunity\s+group\b|\bshabbat\b|\bpa:\s'
        r'|\bparent\s+association\b|\bsemester\s+wraps\b'
        r'|p\s*\+\s*t\b|\blost\s*(?:&|and)\s*found\b'
        r'|\bteacher\s+appreciation\b'
        # ECFS + Dalton schoolwide info/program items (Samantha review 2026-06-05)
        r'|\bpeer\s+(?:tutoring|leadership)\b|\bgym\s+lockers?\b|\bannual\s+fund\b'
        r'|\barch\s+day\b|\bhuman\s+rights\b|\bgreek\s+festival\b|\bpost\s+office\b'
        r'|\bbreakout\s+space\b|\bextended\s+afternoon\b|\bchess\s+friendly\b'
        r'|\bdrop[\s-]?in\s+(?:service|sign|session)', re.IGNORECASE)

    def _v2_is_general_school(self, item) -> bool:
        """True when an item is a school-WIDE notice not tied to a kid's own
        schedule. NOT grade-specific; NOT a closure/safety alert; NOT a 'Family
        Friday/Night/...' kid-participation event; NOT naming a registered kid;
        AND a school-wide SIGNAL is present (activity_type school/religious, an
        all-school title, OR a high-precision school-community marker — robust to
        the corrupt activity_type tag). Effective-kid Family/'' qualifies; a
        specific resolved kid only qualifies for an all-school title where the kid
        is the SOLE enrollee at their school. Compact-not-hidden: never a drop."""
        from grade_utils import title_explicit_grade
        from attribution_rules import is_all_school_title, _is_only_kid_at_their_school
        import re as _re
        title = (item.get('title') or item.get('task') or '').strip()
        if not title or title_explicit_grade(title) or self._GS_ALERT_RE.search(title):
            return False
        # STRUCTURAL guard: a schedule disruption (early dismissal, early release,
        # half day, delayed opening, no school, closure) is the most actionable
        # item in the digest — NEVER demote it into the compact block, no matter how
        # the school worded it. Checks the description too, so a bland "Closing
        # Assembly" title with the dismissal time only in the body is still kept
        # prominent. (Replaces the brittle dismiss-keyword-in-title approach.)
        try:
            from schedule_disruption import is_schedule_disruption
            if is_schedule_disruption(title, item.get('description'), item.get('task')):
                return False
        except Exception:
            pass
        # "Family Friday / Night / Day" etc. are kid-participation CLASS events
        # (you attend WITH your child), even when mis-tagged 'Family' and even when
        # the title has a class prefix ("1C Family Friday"). SEARCH, not match.
        if _re.search(r'\bfamily\s+(friday|night|day|event|breakfast|lunch|dinner|share)\b',
                      title, _re.I):
            return False
        for nm in self._general_school_kid_names():
            if nm and _re.search(r'\b' + _re.escape(nm) + r'\b', title, _re.I):
                return False
        at = (item.get('activity_type') or '').strip().lower()
        explicit_schoolwide = bool(self._GS_SCHOOLWIDE_RE.search(title))
        school_signal = (at in ('school', 'religious')
                         or is_all_school_title(title)
                         or explicit_schoolwide)
        if not school_signal:
            return False
        # An EXPLICIT school-wide marker (all-school / community conversation / PA /
        # enrichment fair / shabbat ...) is school-wide no matter which kids it
        # resolves to — e.g. 'All School Shabbat Dinner' tagged to BOTH same-school
        # siblings. (The weaker is_all_school_title / activity_type signals still
        # defer to the sole-enrollee guard below to keep a real kid item on the kid.)
        if explicit_schoolwide:
            return True
        eff = (self._v2_effective_kid(item) or '').strip().lower()
        if eff in ('family', 'unknown', 'both', ''):
            return True
        raw_child = (item.get('child') or item.get('child_name') or '').strip()
        return bool(is_all_school_title(title) and raw_child
                    and _is_only_kid_at_their_school(raw_child,
                                                     self._general_school_children()))

    def _v2_partition_general_school(self, *lists):
        """Pull general-school items out of each list. Returns
        (cleaned_lists..., general_items). FAIL-OPEN at the call site: the
        caller commits the cleaned lists only if the block actually renders."""
        general, cleaned = [], []
        for lst in lists:
            keep = []
            for it in (lst or []):
                if isinstance(it, dict) and self._v2_is_general_school(it):
                    general.append(it)
                else:
                    keep.append(it)
            cleaned.append(keep)
        return (*cleaned, general)

    def _v2_is_hidden_or_marketing(self, item) -> bool:
        """True when this in-memory render item must surface NOWHERE — not the
        General School section, not a normal row. Two signals:
          - it's been MARKED HIDDEN (a recoverable guard set hidden_at, or a
            _hidden flag, on the in-memory dict this run) — mirror the row
            renderers' hidden detection (`not it.get('hidden_at')`).
          - its sender is a known retail/promo leak per attribution_rules.
            marketing_leak_drop — sender-DOMAIN only (.edu/.org + camp
            platforms exempt), so it can NEVER catch a real school/camp item.
        Pure + fail-open: any error returns False (keep the item)."""
        try:
            if not isinstance(item, dict):
                return False
            if item.get('hidden_at') or item.get('_hidden'):
                return True
            from attribution_rules import marketing_leak_drop
            sender = (item.get('source_sender') or item.get('sender') or '')
            subject = (item.get('source_subject_full')
                       or item.get('source_subject') or '')
            if sender and marketing_leak_drop(sender, subject):
                return True
        except Exception:
            return False
        return False

    def _v2_strip_hidden_marketing(self, *lists):
        """Drop every hidden / retail-promo-leak item from each list entirely
        (it must render NOWHERE — General School OR a normal row). The
        General-School partition runs AFTER this, so a leak can't be pulled
        into the school-wide bucket; the normal-row HTML is re-rendered by the
        caller from the cleaned lists. Exclude-only (never adds): the worst it
        can do is remove a marketing/hidden row. Returns the cleaned lists in
        order. Fail-open per item."""
        out = []
        for lst in lists:
            keep = []
            for it in (lst or []):
                try:
                    if self._v2_is_hidden_or_marketing(it):
                        continue
                except Exception:
                    pass
                keep.append(it)
            out.append(keep)
        return out

    def _v2_school_short_label(self, school: str) -> str:
        """A short, recognizable section label from a full school name:
        'The Dalton School' -> 'Dalton'; 'Ethical Culture Fieldston School' ->
        'Fieldston' (the distinctive last word before 'School')."""
        import re as _re
        s = _re.sub(r'\bschool\b', '', school or '', flags=_re.I).strip()
        s = _re.sub(r'^the\s+', '', s, flags=_re.I).strip()
        words = s.split()
        return words[-1] if words else (school or '')

    def _v2_general_school_for_item(self, item) -> str:
        """Which school a General School item belongs to (full school name) or ''.
        Resolved via the item's kid -> that kid's school; for a Family/ambiguous
        item, inferred from a school's short label appearing in the title."""
        children = self._general_school_children() or []
        by_kid = {}
        for c in children:
            n = (c.get('name') or '').strip()
            s = (c.get('school') or '').strip()
            if n and s:
                by_kid[n.lower()] = s
                by_kid[n.split()[0].lower()] = s
        eff = (self._v2_effective_kid(item) or '').strip().lower()
        if eff in by_kid:
            return by_kid[eff]
        if eff and eff.split() and eff.split()[0] in by_kid:
            return by_kid[eff.split()[0]]
        title = ((item.get('title') or item.get('task') or '') or '').lower()
        for c in children:
            s = (c.get('school') or '').strip()
            if not s:
                continue
            short = self._v2_school_short_label(s).lower()
            if short and short in title:
                return s
        return ''

    def _v2_render_general_school_block(self, items, row_sink=None) -> str:
        """Compact, SMALL-FONT "General School" section (2026-06-05). School-wide
        items not tied to a kid's own schedule render as one-line "Title · date ·
        time" entries instead of full cards -- declutter + shrink under the clip.
        For a MULTI-school household, splits into one labeled section per school
        (founder 2026-06-05: Dalton vs Fieldston as TWO sections). Read-only."""
        if not items:
            return ''
        # Final belt-and-suspenders: never render a hidden or retail/promo-leak
        # item here even if it reached this list by a path the upstream strip
        # didn't cover (2026-06-28: a hidden Dick's golf-ball clearance blast was
        # still surfacing in this section). Exclude-only, fail-open.
        try:
            items = [it for it in items if not self._v2_is_hidden_or_marketing(it)]
        except Exception:
            pass
        if not items:
            return ''
        from collections import OrderedDict as _OD
        # Dedupe by normalized title BEFORE grouping. All-school items are often
        # dual-attributed (a 'Family' copy AND a kid copy), which otherwise renders
        # the same item in BOTH a generic section and the kid's school section.
        # Keep the copy that resolves to a school over a school-less (Family) copy.
        _by_title = _OD()
        for it in items:
            k = self._v2_normalize_text((it.get('title') or it.get('task') or ''))
            if not k:
                _by_title[id(it)] = it
                continue
            prev = _by_title.get(k)
            if prev is None or (self._v2_general_school_for_item(it)
                                and not self._v2_general_school_for_item(prev)):
                _by_title[k] = it
        items = list(_by_title.values())
        # Seed sender-domain -> school from kid-resolvable items, so a Family-tagged
        # schoolwide item (e.g. "All School Shabbat" from the ECFS domain, with no
        # kid copy) lands in the right school section instead of a generic one.
        import re as _re_d
        def _dom(it):
            m = _re_d.search(r'@([\w.\-]+)', (it.get('source_sender')
                                              or it.get('sender') or '').lower())
            return m.group(1).rstrip('>').strip() if m else ''
        dom_school = {}
        for it in items:
            sch = self._v2_general_school_for_item(it)
            d = _dom(it)
            if sch and d:
                dom_school.setdefault(d, sch)

        def _assign(it):
            return self._v2_general_school_for_item(it) or dom_school.get(_dom(it), '')

        groups = _OD()
        for it in items:
            groups.setdefault(_assign(it), []).append(it)
        known = [s for s in groups if s]
        if len(known) > 1:
            out = []
            for sch, its in groups.items():
                label = self._v2_school_short_label(sch) if sch else None
                out.append(self._v2_render_one_gs_block(its, label, row_sink))
            return ''.join(o for o in out if o)
        return self._v2_render_one_gs_block(items, None, row_sink)

    def _v2_render_one_gs_block(self, items, school_label, row_sink=None) -> str:
        """Render a single General School block (one school, or the whole pile when
        not split). `school_label` None -> generic 'General School' + intro line;
        a label -> 'General School · <label>' eyebrow, intro omitted."""
        if not items:
            return ''
        import re as _re

        # Best available date for a row: events carry `date`/`start_time`,
        # ACTION rows carry `deadline` (items_to_bring: `date_needed`).
        # Reading only date/start_time gave actions an EMPTY sort key — they
        # floated to the TOP regardless of urgency and rendered with no date
        # at all, while a tomorrow item could sit below a Sunday item
        # (karina.rousou, 2026-06-11). Chronological, undated LAST.
        def _gs_when(x):
            return (x.get('date') or x.get('start_time')
                    or x.get('deadline') or x.get('date_needed') or '')

        ordered = sorted(
            items,
            key=lambda x: (0, _gs_when(x)[:16]) if _gs_when(x) else (1, ''))

        # SAME-SOURCE SAME-DAY PILES (2026-06-12, jpkafenbaum 17-row defect):
        # the GS partition runs AFTER the general same-source fold (which
        # lives inside _v2_render_sorted_rows), so a school newsletter's
        # same-day pile used to land here as N unattributed one-liners with
        # no data-dn-fold marker — the safety gate's unfolded_source check
        # flagged a render this block had actually compacted. Group such a
        # pile under ONE muted "From {Org}: {subject}" line carrying the
        # fold marker (same keyer as the gate — digest_safety_gate.
        # source_identity — one function, two callers). Presentation only:
        # every member line still renders beneath the source line.
        try:
            from digest_safety_gate import source_identity as _gs_sid
        except Exception:
            def _gs_sid(it):
                return str(it.get('gmail_id')
                           or it.get('source_email_id') or '')

        def _gs_pile_key(it):
            sid = _gs_sid(it) if isinstance(it, dict) else ''
            d = (_gs_when(it) or '')[:10]
            return (sid, d) if sid and d else None

        _pile_members: dict = {}
        for it in ordered:
            k = _gs_pile_key(it)
            if k:
                _pile_members.setdefault(k, []).append(it)
        _piles = {k for k, v in _pile_members.items()
                  if len(v) >= SAME_SOURCE_FOLD_MIN}

        def _gs_source_line(key, members) -> str:
            src_val, day = key
            subj = next(((m.get('source_subject_full')
                          or m.get('source_subject') or '').strip()
                         for m in members
                         if (m.get('source_subject_full')
                             or m.get('source_subject') or '').strip()), '')
            sender = next(((m.get('source_sender') or '').strip()
                           for m in members
                           if (m.get('source_sender') or '').strip()), '')
            org = self._v2_extract_org_name(sender)
            cleaned = _clean_fold_subject(subj)
            if cleaned and org:
                label = f'From {org}: {cleaned}'
            elif org:
                label = f'From {org}: {len(members)} items'
            elif cleaned:
                label = cleaned
            else:
                label = f'{len(members)} items from one email'
            marker = fold_source_marker(src_val, day)
            return (
                f'<div data-dn-fold="{_esc(marker)}" '
                f'style="font-family:Nunito,sans-serif;font-size:11px;'
                f'font-weight:800;color:#8a8a94;letter-spacing:1.2px;'
                f'text-transform:uppercase;margin:10px 0 2px 0;">'
                f'{_esc(_soften_dashes(label))}</div>')

        lines = []

        def _emit_line(it):
            t = truncate_at_word(self._v2_sanitize_title((it.get('title') or it.get('task') or '').strip()), 90)
            if not t:
                return
            d = _gs_when(it)
            when = self._v2_format_date(d) if d else ''
            tm = ''
            mt = _re.search(r'\b(\d{1,2}):(\d{2})', d or '')
            if mt:
                h = int(mt.group(1)); mm = mt.group(2)
                ap = 'pm' if h >= 12 else 'am'
                h = h - 12 if h > 12 else (12 if h == 0 else h)
                tm = f"{h}:{mm}{ap}" if mm != '00' else f"{h}{ap}"
            parts = [p for p in (_esc(t), _esc(when), _esc(tm)) if p]
            # Inline "Details" link (founder 2026-06-06): opens the source email,
            # same as the "See email" affordance everywhere else (the #1 click).
            # Read-only, so the compact block stays compact. Omitted when no source
            # email was captured for the row.
            details_html = ''
            gid = (it.get('gmail_id') or it.get('source_email_id') or '').strip()
            if gid and self.user_id:
                durl = signed_email_url(self.base_url, self.user_id, gid)
                if durl:
                    details_html = (
                        f' &middot; <a href="{_esc(durl)}" '
                        f'style="color:#4A7AE5;font-weight:700;'
                        f'text-decoration:none;">Details</a>')
            _gs_line_html = (
                f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
                f'line-height:1.7;color:#6a6a73;margin:0;">'
                f'{" &middot; ".join(parts)}{details_html}</div>')
            lines.append(_gs_line_html)
            # Count-accuracy: a General-School line is a compact 1:1 row for a
            # real item; record it so the subject's "+N more" counts it. The
            # survivor check at the end of _generate_html_v2 drops any line the
            # tier-3 byte trim removes, so the count stays body-true.
            try:
                _tracker = getattr(self, '_v2_rendered_op_rows', None)
                if _tracker is not None and _gs_line_html:
                    _tracker.append(_gs_line_html)
                # Parallel item record (see _emit) so a schoolwide-compacted
                # event still counts as a survivor for the subject-lead screen.
                _itracker = getattr(self, '_v2_rendered_op_items', None)
                if _itracker is not None and _gs_line_html:
                    _itracker.append(('event', it))
            except Exception:
                pass
            # row_sink: exact rendered line + date key for the final byte
            # budget's tier-3 trim (dated GS lines beyond tomorrow are
            # trimmable behind the "+N more this week" link). Undated lines
            # carry no key and are never candidates. Pile source lines stay
            # out of the sink — never trimmed independently of members.
            if row_sink is not None and d:
                row_sink.append(((d or '')[:16], _gs_line_html))

        _emitted_piles: set = set()
        for it in ordered:
            k = _gs_pile_key(it)
            if k in _piles:
                if k in _emitted_piles:
                    continue
                _emitted_piles.add(k)
                lines.append(_gs_source_line(k, _pile_members[k]))
                for m in _pile_members[k]:
                    _emit_line(m)
                continue
            _emit_line(it)
        if not lines:
            return ''
        eyebrow = ('General School' if not school_label
                   else f'General School · {school_label}')
        # The explainer is its OWN muted line, and its copy is a
        # self-delimiting sentence. The old fragment ("Happening at the
        # school, ...") chained onto the adjacent label when a client /
        # forwarder / text extraction flattened the block elements, shipping
        # the run-on "General School Happening at the school, not tied to one
        # of your kids" as one string (karina.rousou, 2026-06-11).
        intro = '' if school_label else (
            '<p style="font-family:Nunito,sans-serif;font-size:12px;line-height:1.5;'
            'color:#8a8a93;margin:0 0 8px 0;">These items are happening at the '
            'school, not tied to one of your kids.</p>')
        return self._v2_eyebrow(eyebrow) + intro + ''.join(lines)

    def _v2_partition_schoolwide(self, events, bulk_senders):
        """Split events into (schoolwide, regular). Schoolwide = a GENERAL
        newsletter event: from a high-volume sender (in bulk_senders), with NO
        explicit grade in the title (grade-specific stays a full row), and NOT a
        safety/logistics alert (closure/cancel/dismissal/etc. stay full rows)."""
        from grade_utils import title_explicit_grade
        import re as _re
        _ALERT = _re.compile(
            r'\b(closure|closed|cancel|postpon|emergenc|strike|urgent|snow\s*day'
            r'|lockdown|dismissal|early\s+release|evacuat|shelter)\b', _re.I)
        sw, reg = [], []
        for e in (events or []):
            snd = (e.get('source_sender') or '').strip().lower()
            title = e.get('title') or ''
            if snd and snd in bulk_senders and not title_explicit_grade(title) and not _ALERT.search(title):
                sw.append(e)
            else:
                reg.append(e)
        return sw, reg

    def _v2_stamp_residual_fold_markers(self, html, parsed_data) -> str:
        """FINAL same-source-fold NET (2026-06-13). The LAST common assembly
        point: after every section's HTML is joined, this runs over the whole
        body and closes any render path the per-section folds never saw.

        Why a net AND per-path folds: the same-source fold lives inside
        _v2_render_sorted_rows and the GS + compact-schoolwide blocks each
        stamp the data-dn-fold marker; but a pile can still reach a section
        that renders rows outside those paths (a future block, or one not yet
        instrumented), landing as N visible rows with no marker — and the
        safety gate's unfolded_source check then flags a render that actually
        SHIPPED the content. This pass, per same-source same-day pile in
        parsed_data (>= SAME_SOURCE_FOLD_MIN, using THE shared keyer —
        digest_safety_gate.source_identity / source_day, one function the gate
        and every fold already call), checks the assembled HTML:

          * marker already present  -> a fold/group rendered it; leave it.
          * marker absent BUT the pile's member titles are visibly present in
            the body (>= SAME_SOURCE_FOLD_MIN of them rendered) -> the rows
            shipped through an un-marked path; stamp a hidden marker span so
            the gate recognizes the render as accounted-for, and log it so the
            escaping path can be folded properly later.
          * marker absent AND the members did NOT render -> a genuine drop;
            leave it un-stamped so the gate still fires (never mask a silent
            drop — the whole point of the gate).

        Presentation-only, fail-open: any error returns the html unchanged."""
        try:
            if not html:
                return html
            # Respect the fold kill switch: LOGISTICS_FOLD_DISABLED rolls back
            # ALL same-source folding, including this net's collapse/stamp, so a
            # clean rollback leaves piles unfolded and lets the safety gate catch
            # them (its intended last-resort role when folding is off).
            import os as _os_net
            if (_os_net.environ.get('LOGISTICS_FOLD_DISABLED') or '').strip().lower() in (
                    '1', 'true', 'yes', 'on'):
                return html
            from digest_safety_gate import (source_identity as _sid,
                                            source_day as _sday)
            pd = parsed_data or {}
            import re as _re_net

            def _norm(t):
                return _re_net.sub(r'\s+', ' ', (t or '')).strip()

            # Strip tags so a title split across inline spans still matches.
            text_only = _re_net.sub(r'<[^>]+>', ' ', html)
            text_only = _re_net.sub(r'\s+', ' ', text_only)

            groups = {}
            for key, kind in (('events', 'event'), ('action_items', 'action')):
                for it in (pd.get(key) or []):
                    if not isinstance(it, dict):
                        continue
                    src = _sid(it)
                    day = _sday(it, kind)
                    if not src or not day:
                        continue
                    groups.setdefault((src, day), []).append(it)

            # REMOVAL MARKER (founder, 2026-06-16): this net + its collapse is a
            # BAND-AID on the same upstream defect as the whole-digest fold —
            # the parser shredding one email into many rows. DELETE the collapse
            # (and the whole-digest fold) when the parser / Understand nests an
            # email's context as details natively. Greppable:
            # FOLD_PATCH_REMOVE_WHEN_PARSER_NESTS_CONTEXT. The net FEEDS UPSTREAM
            # (see digest_safety_gate DIRECTION RULE): if a wall escapes, the fix
            # goes into the parser or a Radar golden case — NEVER a new
            # render-time filter here.
            stamp_spans = []
            for (src, day), items in groups.items():
                if len(items) < SAME_SOURCE_FOLD_MIN:
                    continue
                marker = fold_source_marker(src, day)
                if f'data-dn-fold="{_esc(marker)}"' in html:
                    continue                       # a fold/banner already grouped it

                # EXACT detection (leak path c, 2026-06-16): every rendered row
                # carries data-dn-src="<marker>" (_v2_src_day_tag). Count THIS
                # pile's tagged rows directly — no title-substring guessing,
                # which mis-counted when a title was sanitized / truncated /
                # camp-enriched between the data and the render.
                tag = f'data-dn-src="{_esc(row_src_token(src, day))}"'
                tag_count = html.count(tag)
                if tag_count >= SAME_SOURCE_FOLD_MIN:
                    # ACTUALLY COLLAPSE the pile: insert a visible source banner
                    # (carrying data-dn-fold so the gate passes) immediately
                    # before the pile's FIRST tagged row, so N flat rows read as
                    # ONE grouped unit — not a hidden marker that silences the
                    # alarm while the reader still sees a wall.
                    idx = html.find(f'<tr {tag}')
                    if idx == -1:
                        _p = html.find(tag)
                        idx = html.rfind('<tr', 0, _p) if _p != -1 else -1
                    if idx != -1:
                        subj = next(((it.get('source_subject_full')
                                      or it.get('source_subject') or '').strip()
                                     for it in items
                                     if (it.get('source_subject_full')
                                         or it.get('source_subject') or '').strip()), '')
                        sender = next(((it.get('source_sender') or '').strip()
                                       for it in items
                                       if (it.get('source_sender') or '').strip()), '')
                        org = self._v2_extract_org_name(sender)
                        cleaned = _clean_fold_subject(subj)
                        if cleaned and org:
                            label = f'From {org}: {cleaned}'
                        elif org:
                            label = f'From {org}: {tag_count} items'
                        elif cleaned:
                            label = cleaned
                        else:
                            label = f'{tag_count} items from one email'
                        banner = self._v2_source_group_banner_html(
                            {'gid': marker, 'banner': label})
                        if banner:
                            html = html[:idx] + banner + html[idx:]
                            print(f"[fold-net] collapsed residual same-source "
                                  f"pile under a source banner (src={src!r} "
                                  f"date={day} rows={tag_count}).")
                            continue

                # FALLBACK — an untagged render path (no data-dn-src on the
                # rows). Use the old title-substring present-check: if the rows
                # visibly rendered, stamp a hidden marker so the gate passes,
                # and log LOUDLY because that path should be tagged + collapsed
                # like everything else. A pile whose members did NOT render is
                # a genuine drop -> leave unstamped so the gate fires.
                present = 0
                for it in items:
                    probe = _norm(it.get('title') or it.get('task') or '')[:40].strip()
                    if probe and probe in text_only:
                        present += 1
                if present < SAME_SOURCE_FOLD_MIN:
                    continue                       # genuine drop — let gate fire
                print(f"[fold-net] residual same-source pile rendered through an "
                      f"UNTAGGED path — stamping hidden marker (src={src!r} "
                      f"date={day} members={len(items)} rendered={present}). "
                      f"That render path should carry data-dn-src + fold.")
                stamp_spans.append(
                    f'<span data-dn-fold="{_esc(marker)}" '
                    f'style="display:none;"></span>')
            if stamp_spans:
                html = html + ''.join(stamp_spans)
            return html
        except Exception as _net_err:
            print(f"[fold-net] skipped (non-fatal): {_net_err}")
            return html

    def _v2_render_schoolwide_block(self, events) -> str:
        """Compact block: a per-school header + small 'Title · date · time' lines.
        Time is included whenever the event has one, so a parent never misses a
        timed event. Collapses a newsletter's general schoolwide pile.

        SAME-SOURCE SAME-DAY PILES (2026-06-13): this compact block pulls a
        school newsletter's GENERAL events OUT of the week lists BEFORE the
        general same-source fold (which lives inside _v2_render_sorted_rows)
        ever runs, so a same-day pile from one email used to land here as N
        flat lines with NO data-dn-fold marker — the safety gate's
        unfolded_source check then flagged a render this block had actually
        compacted. Mirror _v2_render_one_gs_block: group such a pile under a
        muted "From {Org}: {subject}" source line carrying the fold marker
        (same keyer as the gate — digest_safety_gate.source_identity — one
        function, two callers). Presentation only: every member line still
        renders beneath its source line."""
        if not events:
            return ''
        import re as _re
        from collections import OrderedDict
        try:
            from digest_safety_gate import source_identity as _sw_sid
        except Exception:
            def _sw_sid(it):
                return str((it.get('gmail_id') if isinstance(it, dict) else '')
                           or (it.get('source_email_id')
                               if isinstance(it, dict) else '') or '')

        def _sw_when(e):
            return (e.get('date') or e.get('start_time') or '')

        def _sw_pile_key(e):
            sid = _sw_sid(e) if isinstance(e, dict) else ''
            d = (_sw_when(e) or '')[:10]
            return (sid, d) if sid and d else None

        def _sw_line(e):
            t = truncate_at_word(self._v2_sanitize_title((e.get('title') or '').strip()), 90)
            d = _sw_when(e)
            when = self._v2_format_date(d) if d else ''
            tm = ''
            mt = _re.search(r'\b(\d{1,2}):(\d{2})', d or '')
            if mt:
                h = int(mt.group(1)); mm = mt.group(2)
                ap = 'pm' if h >= 12 else 'am'
                h = h - 12 if h > 12 else (12 if h == 0 else h)
                tm = (f"{h}:{mm}{ap}" if mm != '00' else f"{h}{ap}")
            parts = [p for p in (_esc(t), _esc(when), _esc(tm)) if p]
            return (
                f'<div style="font-family:Nunito,sans-serif;font-size:13px;'
                f'line-height:1.65;color:#4a4a52;margin:0;">'
                f'{" &middot; ".join(parts)}</div>')

        def _sw_source_line(key, members):
            src_val, day = key
            subj = next(((m.get('source_subject_full')
                          or m.get('source_subject') or '').strip()
                         for m in members
                         if (m.get('source_subject_full')
                             or m.get('source_subject') or '').strip()), '')
            sender = next(((m.get('source_sender') or '').strip()
                           for m in members
                           if (m.get('source_sender') or '').strip()), '')
            org = self._v2_extract_org_name(sender)
            cleaned = _clean_fold_subject(subj)
            if cleaned and org:
                label = f'From {org}: {cleaned}'
            elif org:
                label = f'From {org}: {len(members)} items'
            elif cleaned:
                label = cleaned
            else:
                label = f'{len(members)} items from one email'
            marker = fold_source_marker(src_val, day)
            return (
                f'<div data-dn-fold="{_esc(marker)}" '
                f'style="font-family:Nunito,sans-serif;font-size:11px;'
                f'font-weight:800;color:#8a8a94;letter-spacing:1.2px;'
                f'text-transform:uppercase;margin:8px 0 2px 0;">'
                f'{_esc(_soften_dashes(label))}</div>')

        groups = OrderedDict()
        for e in sorted(events, key=lambda x: _sw_when(x)):
            school = self._v2_school_short((e.get('source_sender') or ''))
            groups.setdefault(school, []).append(e)
        out = []
        for school, evs in groups.items():
            # Which (source, day) keys form a foldable pile within THIS school.
            pile_members = {}
            for e in evs:
                k = _sw_pile_key(e)
                if k:
                    pile_members.setdefault(k, []).append(e)
            piles = {k for k, v in pile_members.items()
                     if len(v) >= SAME_SOURCE_FOLD_MIN}
            lines = []
            emitted_piles = set()
            for e in evs:
                k = _sw_pile_key(e)
                if k in piles:
                    if k not in emitted_piles:
                        emitted_piles.add(k)
                        lines.append(_sw_source_line(k, pile_members[k]))
                    lines.append(_sw_line(e))
                    continue
                lines.append(_sw_line(e))
            header = (f"Schoolwide at {school}" if school else "Schoolwide")
            out.append(
                f'<div style="margin:20px 0;border:1px solid #E4DCD0;border-radius:10px;'
                f'padding:14px 16px;background:#FBF9F6;">'
                f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;'
                f'color:#6a6a73;letter-spacing:1.2px;text-transform:uppercase;margin:0 0 10px 0;">'
                f'{_esc(header)}</div>{"".join(lines)}</div>')
        return ''.join(out)

    @staticmethod
    def _onboarding_tip_active(age_days, has_edited):
        """The 'Make DailyNest smarter' onboarding tip shows ONLY during a
        user's first 3 days, then is gone for good — and is suppressed early
        once the user has ever used Edit (habit formed).

        New rule 2026-06-02 (per founder): replaces the old ladder that hid the
        tip days 4-7 and then resurfaced it on EVERY digest forever until Edit
        was tapped. Because this is purely age-based, it applies uniformly to
        new AND existing users: any user already past day 3 stops seeing it on
        their next digest, with no backfill.
        """
        return (age_days is not None and 0 <= age_days < 3 and not has_edited)

    @staticmethod
    def _v2_action_bucket(deadline, today_str, tomorrow_str, eow_str):
        """Which section a to-do belongs in, by deadline:
        'today' | 'tomorrow' | 'this_week' | 'later' | 'undated'.

        Far-future to-dos return 'later' so they route into Coming Up (sorted
        with the events) instead of piling into "This Week" above nearer items.
        Fixes the 2026-06-02 inversion where a Jun-30 "Complete Magnus Health
        forms" to-do rendered above the Jun-8 Coming Up events. end-of-week
        (eow_str) is INCLUSIVE. Undated to-dos return 'undated' (callers keep
        whatever they did before for those)."""
        d = (deadline or '')[:10]
        if not d:
            return 'undated'
        if d == today_str:
            return 'today'
        if d == tomorrow_str:
            return 'tomorrow'
        if d <= eow_str:
            return 'this_week'
        return 'later'

    def _qc_family_context(self) -> Dict:
        """Kids + grade + school + activities for the QC prompt's attribution."""
        kids = []
        try:
            for c in (self.db.get_user_children(self.user_id) or []):
                acts = c.get('activities')
                kids.append({
                    'name': c.get('name'),
                    'grade': c.get('current_grade') or c.get('grade') or '',
                    'school': c.get('school') or '',
                    'activities': acts if isinstance(acts, list) else [],
                })
        except Exception as e:
            print(f"[QC] family context failed: {e}")
        return {'kids': kids}

    def _qc_dismissed_titles(self) -> list:
        try:
            return self.db.get_dismissed_titles(self.user_id) or []
        except Exception:
            return []

    def _editor_surface_snapshot(self, parsed_data, schedule_changes, actions,
                                 this_week, coming_up) -> Dict:
        """A lightweight text snapshot of the surfaces the editor reviews for
        surface-vs-body truth. The real subject/opener/hero are composed later in
        this same render; here we hand the model a faithful preview built from
        the SAME buckets it edits, so a temporal/naming untruth is detectable.
        Fail-open to {} (the editor then reviews rows only)."""
        surfaces = {}
        try:
            subj = self._generate_subject_v2(parsed_data)
            if subj:
                surfaces['subject'] = subj
        except Exception:
            pass
        try:
            coral, closer = self._v2_compose_daily_headline(
                schedule_changes, actions, this_week,
                state=None, parsed_data=parsed_data, coming_up=coming_up)
            hero = ((coral or '') + ('. ' + closer if closer else '')).strip()
            if hero:
                surfaces['hero'] = hero
        except Exception:
            pass
        try:
            summ = (parsed_data.get('summary') or '').strip()
            if summ:
                surfaces['opener'] = summ[:300]
        except Exception:
            pass
        return surfaces

    def _apply_editor_surface_verdicts(self, base_subject, base_html):
        """SECOND application point (one model call, two application points):
        apply the SURFACE verdicts the editor returned during the row pass, now
        that the subject + HTML are composed. The model only chose a fixed enum;
        the replacement copy is deterministic here (never model-authored):
          subject:  rewrite_fallback -> _contract_fallback_subject()
          opener:   rewrite_fallback -> deterministic greeting hero swap
          preheader: replace          -> removed from the preview span
        Shadow mode never reaches here (verdicts logged, not applied). Fail-open:
        any error returns (base_subject, base_html) unchanged."""
        try:
            verdicts = getattr(self, '_editor_surface_verdicts', None) or {}
            if not verdicts or getattr(self, '_editor_shadow', False):
                return base_subject, base_html
            subject, html = base_subject, base_html
            if verdicts.get('subject') == 'rewrite_fallback':
                subject = self._contract_fallback_subject()
                print("[editor] subject swapped to fallback")
            if verdicts.get('opener') == 'rewrite_fallback':
                hero_html = getattr(self, '_contract_hero_html', '') or ''
                if hero_html and hero_html in html:
                    html = html.replace(
                        hero_html, self._contract_fallback_hero_html())
                    print("[editor] opener/hero swapped to fallback")
            if verdicts.get('preheader') == 'replace':
                pre = getattr(self, '_v2_voice_preheader', None) or ''
                if pre:
                    for cand in (_esc(pre), pre):
                        if cand and cand in html:
                            html = html.replace(cand, '')
                            print("[editor] preheader replaced (removed)")
                            break
            return subject, html
        except Exception as _sv:
            print(f"[editor] surface verdict apply skipped (non-fatal): {_sv}")
            return base_subject, base_html

    def _editor_log_shadow(self, audit, surface_verdicts, apply_mode):
        """Persist compact, joinable telemetry for every editor would-decision.
        Reuses the digest_quality_events store the digest-health section reads
        (kind='editor_shadow' in shadow, 'editor_apply' when live), so the
        agreement join against the next-day spot-check is buildable later. Also
        writes a per-run summary line. Fail-soft: never raises into the send."""
        try:
            kind = 'editor_apply' if apply_mode else 'editor_shadow'
            n = 0
            for line in (audit or []):
                if not line or line.startswith('CIRCUIT BREAKER'):
                    if line:
                        try:
                            self.db.log_quality_event(
                                user_id=self.user_id,
                                user_email=self._cached_user_email,
                                kind=kind, detail='circuit_breaker',
                                severity='high')
                        except Exception:
                            pass
                    continue
                detail = line.split(':', 1)[0].strip()[:60]
                try:
                    self.db.log_quality_event(
                        user_id=self.user_id, user_email=self._cached_user_email,
                        kind=kind, detail=detail)
                    n += 1
                except Exception:
                    pass
            for sname, verdict in (surface_verdicts or {}).items():
                if verdict and verdict != 'ok':
                    try:
                        self.db.log_quality_event(
                            user_id=self.user_id,
                            user_email=self._cached_user_email,
                            kind=kind, detail=f'surface_{sname}_{verdict}')
                    except Exception:
                        pass
            # Per-run heartbeat, PERSISTED. Without this, a send where the
            # editor ran clean (0 proposals) and a send where it never ran are
            # indistinguishable in the DB — the shadow-week validation needs
            # "ran, N proposals" per send, not just per-proposal rows
            # (2026-07-08: 12 of 13 evening sends were ambiguous).
            try:
                self.db.log_quality_event(
                    user_id=self.user_id, user_email=self._cached_user_email,
                    kind=kind,
                    detail=f'run_summary rows={n} surfaces={len(surface_verdicts or {})}')
            except Exception:
                pass
            _pfx = (self._cached_user_email or self.user_id or '')[:12]
            print(f"[editor-{'shadow' if not apply_mode else 'apply'}] "
                  f"{_pfx} {n} row would-decisions, "
                  f"{len(surface_verdicts or {})} surface verdicts logged")
        except Exception as _le:
            print(f"[editor] shadow log skipped (non-fatal): {_le}")

    def _generate_html_v2(self, parsed_data: Dict, email_count: int) -> str:
        # User-local time. datetime.now() returns server UTC on Render,
        # which mis-labels the eyebrow date for evening sends in earlier
        # timezones (e.g., a 7 PM PT send rendered "MONDAY · MAY 4" when
        # in PT it was still Sunday May 3).
        today = self._v2_now_local()
        date_label = today.strftime('%A %B %-d').upper().replace(' ', ' &middot; ', 1)
        # Sunday subtle layer: append "WEEK AHEAD" to the eyebrow when
        # this send is the Sunday digest. Daily v2 layout otherwise
        # unchanged so Dismiss / Who's got it? / pills all still render.
        # (Sunday no longer appends "&middot; WEEK AHEAD" to the eyebrow — the
        # hero headline already says "The week ahead", so the eyebrow tag was
        # redundant. Founder flagged "week ahead" landing 3x. 2026-05-31.)

        # COUNT-ACCURACY TRACKING (#open-rate, 2026-06-13). The subject's
        # "+ N more" MUST reflect the rows the BODY actually renders, never the
        # raw pre-fold buckets. The render-stage folds (honoree / camp / same-
        # source) and the final byte-budget trim BOTH collapse or remove rows
        # AFTER the buckets are cached, so a bucket-derived count overstates —
        # the exact specific-but-wrong error we cannot ship. We record the
        # exact HTML of every full operational row emitted, then (after all
        # folds + trims + any re-render) count how many of those row strings
        # still survive in the final HTML. That survivor count is the body
        # truth the subject builder consumes. Reset every render so a re-render
        # (compact / hard-fit) recomputes from its OWN rows. `_available` flips
        # True only after the count is computed, so a subject built without a
        # prior HTML render falls back to DROPPING the count (never guessing).
        self._v2_rendered_op_rows = []
        # Parallel to _v2_rendered_op_rows: the (kind, item_dict) of every
        # operational row emitted this render. Feeds the HIDE_AUTHORITY_ENABLED
        # preheader + subject-lead survivor screens (read only when that flag is
        # ON). Reset each render so a compact/hard-fit re-render recomputes.
        self._v2_rendered_op_items = []
        self._v2_rendered_count_available = False
        self._v2_rendered_op_row_count = 0
        # SUBJECT_VOICE cache — computed at the preheader step below (survivor
        # set known), consumed by _generate_subject_v2. Reset each render so a
        # compact/hard-fit re-render recomputes and stale values never leak.
        self._v2_voice_subject = None
        self._v2_voice_preheader = None
        self._v2_voice_computed = False

        # FOUR-SET CONTRACT: reset the hero-surface capture + subject-lead
        # identity each render so a prior render's value never leaks when the
        # composing helper doesn't run this pass. Set at their compose sites.
        self._contract_hero_html = ''
        self._v2_subject_lead_key = None

        # FOUR-SET ASSEMBLY CONTRACT ledger (ASSEMBLY_CONTRACT). Reset every
        # render. Populated at existing sink points (fail-open); read once by
        # _assembly_contract_check before the safety gate. Recording never
        # changes output, so a flag-OFF render is byte-identical.
        #   arrived           — GATHER: every item that entered assembly.
        #   authority_removed — hide/dismiss/judge-drop decisions (canonical
        #                       collapses + hide-authority render-screen drops).
        #   final_keyed       — (key, row_html) of every operational row emitted.
        #   surfaces          — the composed subject/hero/preheader/narrative.
        self._assembly_ledger = {
            'arrived': set(), 'authority_removed': set(),
            'final_keyed': [], 'surfaces': {},
        }

        schedule_changes, actions, this_week, coming_up = self._v2_bucket_items(parsed_data)

        # GATHER: record the arrived item-keys from the four assembled buckets.
        try:
            _led = self._assembly_ledger
            for _lst, _knd in ((schedule_changes, 'event'), (actions, 'action'),
                               (this_week, 'event'), (coming_up, 'event')):
                for _it in (_lst or []):
                    if isinstance(_it, dict):
                        _k = _assembly_item_key(_knd, _it)
                        if _k:
                            _led['arrived'].add(_k)
        except Exception as _le:
            print(f"[contract] arrived record skipped (non-fatal): {_le}")

        # Render-layer early-childhood correction: a color-room / nursery item
        # on a STORED row goes to the single nursery kid (fixes a wrong-sibling
        # tag like "Moving Up Day (Red Room)" -> Julian, not Mason) across every
        # section, not just on the next scan. No-op unless exactly one nursery
        # kid. Safe/idempotent — same guarded function used at parse time.
        try:
            from attribution_rules import route_early_childhood as _route_ec
            _ec_kids = [c for c in (self.db.get_user_children(self.user_id) or [])
                        if c.get('name')] if (self.db and self.user_id) else []
            if _ec_kids:
                _route_ec(this_week, _ec_kids, item_kind='event')
                _route_ec(coming_up, _ec_kids, item_kind='event')
                _route_ec(actions, _ec_kids, item_kind='action')
        except Exception as _e:
            print(f"[v2] early-childhood render routing skipped: {_e}")

        # Stash the bucket on self so _generate_subject_v2 can reuse it
        # without re-running the bucketing pipeline.
        self._v2_last_buckets = (schedule_changes, actions, this_week, coming_up)

        # DIGEST EDITOR (gated + DEFAULT OFF). One Sonnet pass reviews the
        # assembled buckets + the family ROSTER (identical to the judge) + a
        # snapshot of the surfaces and returns STRUCTURED decisions: rows
        # keep|hide|reattribute|merge_into|edit_description (the model never
        # authors free text); surfaces subject/opener ok|rewrite_fallback,
        # preheader ok|replace. Row verdicts apply HERE (post-assembly, pre-
        # contract, on the section lists); the SURFACE verdicts are stashed on
        # self and applied in a second micro-application after the surfaces are
        # composed (one model call, two application points). Hides go through
        # mark_*_hidden (reason 'editor:<class>', recoverable footer) with the
        # named-kid + fulfill floors + circuit breaker. No-op unless
        # DIGEST_EDITOR_MODE is set. Fail-open. See qc_quality_review.
        self._qc_hidden = []
        self._editor_surface_verdicts = {}
        self._editor_shadow = False
        try:
            import qc_quality_review as _editor
            _ed_mode = _editor.editor_mode(self._cached_user_email or '')
            if _ed_mode != 'off':
                self._editor_shadow = (_ed_mode == 'shadow')
                _apply = _editor.editor_should_apply(self._cached_user_email or '')
                _ed_secs = {'actions': actions, 'this_week': this_week,
                            'coming_up': coming_up}
                try:
                    from judge_consumer import build_kids_context as _bkc
                    _ed_kids = _bkc(self.db, self.user_id)
                except Exception as _bke:
                    print(f"[editor] roster context failed: {_bke}")
                    _ed_kids = self._qc_family_context().get('kids', [])
                _ed_rows, _ed_surfaces = _editor.ai_editor_review(
                    now=today,
                    timezone=getattr(self, '_user_tz', None) or 'America/New_York',
                    kids=_ed_kids,
                    sections=_ed_secs,
                    surfaces=self._editor_surface_snapshot(
                        parsed_data, schedule_changes, actions, this_week, coming_up),
                    dismissed_titles=self._qc_dismissed_titles(),
                )
                self._editor_surface_verdicts = _ed_surfaces or {}
                _roster_names = [k.get('name') for k in (_ed_kids or [])
                                 if k.get('name')]
                _ed_children = self.db.get_user_children(self.user_id) or []
                _kid_first = [(_c.get('name') or '').split()[0]
                              for _c in _ed_children if _c.get('name')]
                _ed_new, self._qc_hidden, _ed_audit = _editor.apply_qc_decisions(
                    _ed_secs, _ed_rows, db=self.db, user_id=self.user_id,
                    user_email=self._cached_user_email,
                    children=_ed_children, roster_first_names=_roster_names,
                    kid_names=_kid_first, apply_mode=_apply,
                    edit_descriptions_active=False)
                if _apply:
                    actions = _ed_new.get('actions', actions)
                    this_week = _ed_new.get('this_week', this_week)
                    coming_up = _ed_new.get('coming_up', coming_up)
                    self._v2_last_buckets = (schedule_changes, actions,
                                             this_week, coming_up)
                self._editor_log_shadow(_ed_audit, _ed_surfaces, apply_mode=_apply)
                for _a in (_ed_audit or []):
                    print(f"[editor] {_a}")
        except Exception as _ede:
            print(f"[editor] pass skipped (no-op): {_ede}")
            try:
                self.db.log_quality_event(
                    user_id=self.user_id, user_email=self._cached_user_email,
                    kind='editor_shadow', detail=f'run_error {str(_ede)[:48]}',
                    severity='high')
            except Exception:
                pass

        # Compact SCHOOLWIDE block (founder test, gated). Pull a school
        # newsletter's GENERAL events (same-sender pile >=6, no explicit grade,
        # not an alert) out of the week lists so they render as a small
        # "Schoolwide at X" block instead of full rows. FAIL-OPEN: events are
        # removed from the full sections ONLY if the block actually renders them,
        # so nothing can vanish. schoolwide_html is appended near the bottom.
        schoolwide_html = ''
        if (self._cached_user_email or '') in COMPACT_SCHOOLWIDE_ALLOWLIST:
            try:
                from collections import Counter as _SWCtr
                _combined = list(this_week or []) + list(coming_up or [])
                _sc = _SWCtr((e.get('source_sender') or '').strip().lower()
                             for e in _combined if (e.get('source_sender') or '').strip())
                _self_email = (self._cached_user_email or '').strip().lower()

                def _is_person_sender(sender_l):
                    # consumer-domain or the user's own address (a reply thread) ->
                    # not a school; never seed a "Schoolwide at X" pile.
                    _m = re.search(r'@([\w.-]+)', sender_l)
                    _dom = (_m.group(1).strip('>').strip() if _m else '')
                    if _dom in _PERSONAL_EMAIL_DOMAINS:
                        return True
                    return bool(_self_email) and _self_email in sender_l

                _bulk = {s for s, c in _sc.items() if c >= 6 and not _is_person_sender(s)}
                if _bulk:
                    _sw_tw, _reg_tw = self._v2_partition_schoolwide(this_week, _bulk)
                    _sw_cu, _reg_cu = self._v2_partition_schoolwide(coming_up, _bulk)
                    _sw = _sw_tw + _sw_cu
                    if len(_sw) >= 4:
                        _block = self._v2_render_schoolwide_block(_sw)
                        if _block:                       # only remove if it rendered
                            schoolwide_html = _block
                            this_week, coming_up = _reg_tw, _reg_cu
                            self._v2_last_buckets = (schedule_changes, actions, this_week, coming_up)
            except Exception as _e:
                print(f"[v2 schoolwide] failed (no compaction): {_e}")
                schoolwide_html = ''

        # Saturday weekly recap detection. When True, the body strips
        # operational sections (Today / Coming up / Looking ahead) and
        # the daily fallback hero, replacing them with: first-recap
        # banner (one time) + magazine + coral rule + closing paragraph.
        # The flag + merged class_life are stashed on self so the subject
        # generator picks the kid-name ladder instead of the operational
        # subject. Decided render-time so subject and body never disagree.
        is_sat_recap = self._v2_is_saturday_recap(parsed_data)
        self._v2_is_sat_recap = is_sat_recap
        if is_sat_recap:
            self._v2_sat_class_life = self._v2_hydrate_saturday_class_life(parsed_data)
        else:
            self._v2_sat_class_life = None

        # Cap today's items at 15 (5-10 ideal). Coming-up has no hard cap
        # because school newsletters legitimately list 10+ upcoming dates.
        today_str = today.strftime('%Y-%m-%d')
        # End-of-week boundary (INCLUSIVE) for routing far-future to-dos out of
        # "This Week" into Coming Up — fixes the Jun-30-above-Jun-8 inversion.
        try:
            _, _eow_dt = self._v2_compute_week_boundary(
                today, bool(getattr(self, '_is_sunday_send', False)))
            eow_str = _eow_dt.strftime('%Y-%m-%d')
        except Exception:
            from datetime import timedelta as _td_eow
            eow_str = (today + _td_eow(days=6)).strftime('%Y-%m-%d')
        # Render-side dedupe (TODO_SURFACE): drop a DATED to-do when a same-date
        # event with overlapping kid attribution already restates it (event
        # wins). Gated so gate-OFF renders are byte-identical. Anchor: to-do
        # "Red, white, and blue themed outfit" under event "Ramapo Red, White
        # & Blue Day". Stored rows untouched; guarded against false positives.
        try:
            from todo_promotion import todo_surface_enabled as _tse_restate
            if _tse_restate(self._cached_user_email or ''):
                actions = self._v2_suppress_action_restating_event(
                    actions, list(this_week or []) + list(coming_up or []))
        except Exception as _rse:
            print(f"[v2 action-restates-event] gate skipped (non-fatal): {_rse}")
        today_actions = [a for a in actions if (a.get('deadline') or '')[:10] == today_str]
        today_events = [e for e in this_week if (e.get('date') or '')[:10] == today_str]
        rest_actions = [a for a in actions if (a.get('deadline') or '')[:10] != today_str]
        rest_this_week = [e for e in this_week if (e.get('date') or '')[:10] != today_str]
        # Defect 5 (2026-06-11 founder test send): a PAST-dated to-do must
        # never render in the forward-looking sections. The durable store
        # already refuses past deadlines (get_open_action_items, no grace) —
        # this guards the fresh-parse path that bypasses it ("NYC Elite June
        # Awards Week: Wednesday, June 10" rendered the day after). Render
        # filter only: the stored row is untouched. Anchored on the same
        # user-tz today as everything else (defect 1).
        _past_a = [a for a in rest_actions
                   if (a.get('deadline') or '')[:10]
                   and (a.get('deadline') or '')[:10] < today_str]
        if _past_a:
            _past_ids = {id(a) for a in _past_a}
            rest_actions = [a for a in rest_actions if id(a) not in _past_ids]
            print(f"[v2 past-filter] excluded {len(_past_a)} past-dated "
                  f"to-do(s) from render (today={today_str})")
        # An IN-PROGRESS multi-day range (start < today <= end_date) survived
        # _v2_bucket_items by design, but matched none of the v3 sub-buckets
        # (not today / not tomorrow / not after-tomorrow) and rendered
        # NOWHERE. It's happening today — route it to the Today bucket, same
        # call radar_brief makes for in-progress camp weeks.
        _in_progress = [e for e in rest_this_week
                        if (e.get('date') or '')[:10]
                        and (e.get('date') or '')[:10] < today_str
                        and (e.get('end_date') or '')[:10] >= today_str]
        if _in_progress:
            _ip_ids = {id(e) for e in _in_progress}
            rest_this_week = [e for e in rest_this_week if id(e) not in _ip_ids]
            today_events = today_events + _in_progress
        # Far-future to-dos (deadline BEYOND end-of-week) are pulled OUT of the
        # week buckets here and rendered in Coming Up, sorted with the events,
        # so a Jun-30 form never sits above a Jun-8 item (the 2026-06-02
        # inversion across Samantha + Charlie/Eddie). Both the v3 and legacy
        # section paths consume `late_actions`. Undated to-dos stay in the week
        # buckets (unchanged behavior). eow_str is inclusive.
        late_actions = [a for a in rest_actions
                        if (a.get('deadline') or '')[:10] and (a.get('deadline') or '')[:10] > eow_str]
        if late_actions:
            _late_ids = {id(a) for a in late_actions}
            rest_actions = [a for a in rest_actions if id(a) not in _late_ids]
        # 30-day render horizon for far-future to-dos (2026-06-10 QA: a Disney
        # Cruise item dated Jan 3 — 7 months out — rendered in Looking Ahead
        # next to June items). EVENTS have had this horizon in _v2_bucket_items
        # STEP 3 since 2026-06-01; far-future ACTIONS bypassed it because they
        # are bucketed here, not there. Beyond-horizon to-dos are HELD, never
        # dropped: they live in the durable action_items store and re-enter the
        # digest once their deadline crosses into the 30-day window.
        try:
            from datetime import timedelta as _td_lah
            _la_horizon = (today + _td_lah(days=30)).strftime('%Y-%m-%d')
            _beyond = [a for a in late_actions
                       if (a.get('deadline') or '')[:10] > _la_horizon]
            if _beyond:
                _beyond_ids = {id(a) for a in _beyond}
                late_actions = [a for a in late_actions if id(a) not in _beyond_ids]
                print(f"[v2 looking-ahead horizon] held {len(_beyond)} far-future "
                      f"to-do(s) beyond {_la_horizon} until they enter the window")
        except Exception as _lah_e:
            print(f"[v2 looking-ahead horizon] skipped (non-fatal): {_lah_e}")
        # Undated standing to-dos (party RSVPs, forms/sign-ups with no due date)
        # — pull OUT before the dated cap so they never lose a slot to dated
        # items, and render in their own 'Ongoing' section below. Without this
        # they match no dated v3 sub-bucket and render NOWHERE (the core
        # "important things filed as undated to-dos are hidden" bug).
        undated_actions = [a for a in rest_actions if not (a.get('deadline') or '').strip()]
        if undated_actions:
            _und_ids = {id(a) for a in undated_actions}
            rest_actions = [a for a in rest_actions if id(a) not in _und_ids]
        # Undated to-do surface (2026-07-01, TODO_SURFACE). Two paths:
        #  1. When todo_surface_enabled(user) is ON (founder-scoped, env
        #     TODO_SURFACE), the "Ongoing" section shows undated to-dos, but
        #     STRICTLY only the ones the parser tagged parent_actionable==1
        #     (the recipient parent is the actor + a concrete task). NULL
        #     (untagged/unknown) and 0 (FYI/note/shopping/someone-else's) are
        #     NOT shown — fail toward quiet. The surviving rows flow into the
        #     existing "Ongoing" render + caps below.
        #  2. Gate OFF (default fleet): byte-identical to the prior behavior —
        #     the section stays HELD behind TODO_LIST_ENABLED and undated
        #     to-dos are discarded unless that legacy flag is set.
        try:
            from todo_promotion import todo_surface_enabled as _todo_surface_enabled
            _todo_surface_on = (_todo_surface_enabled(self._cached_user_email or '')
                                or getattr(self, '_force_todo_surface', False))
        except Exception:
            # fail toward today's behavior (preview force still honored)
            _todo_surface_on = getattr(self, '_force_todo_surface', False)
        if _todo_surface_on:
            undated_actions = [
                a for a in undated_actions
                if str(a.get('parent_actionable')).strip() == '1'
            ]
            # PRIORITY-SORT before the byte cap so the most important undated
            # to-dos (money / medical / registration / forms / RSVPs) LEAD and
            # the softer ones overflow to the timeline link instead of being
            # dropped in arbitrary DB order. Content-based, stable (original
            # index is the final tiebreak). Ordering only — the overflow link
            # below still surfaces everything past the cap. Gate-OFF path is
            # left untouched (byte-identical to today).
            undated_actions = [
                a for _, a in sorted(
                    enumerate(undated_actions),
                    key=lambda ia: (self._v2_item_priority(ia[1]), ia[0]))
            ]
        elif os.environ.get('TODO_LIST_ENABLED', '').strip().lower() not in (
                '1', 'true', 'yes', 'on'):
            undated_actions = []
        today_combined = today_actions + today_events
        if len(today_combined) > 15:
            today_combined = today_combined[:15]
            today_actions = [x for x in today_combined if 'task' in x]
            today_events = [x for x in today_combined if x not in today_actions]

        # Section caps — Gmail clips messages over ~102KB, and per-row
        # cost is ~1.4KB. Hard caps prevent that, plus an overflow link
        # to the family timeline (/history) so power users don't lose
        # access to the full set.
        REST_ACTIONS_CAP = 8
        # Raised 2026-05-31: the old 12/8 caps cut near-term items, forcing the
        # completeness floor to rescue them into the wrong section (same-date
        # Gabe/Celina split). With near-term items bounded upstream (main.py
        # keeps <=14d + a 30 ceiling), these higher caps let everything render
        # in its correct section. Far-future overflow still links to /history.
        REST_EVENTS_CAP = 30
        COMING_UP_CAP = 30
        # Dedicated cap for the opt-in "Ongoing" undated section — SEPARATE from
        # REST_ACTIONS_CAP (=8, dated rest_actions). Undated rows are compact
        # one-liners, so 12 fits the founder's full important set (payment,
        # medical, registrations, all party RSVPs, forms) while the softer rows
        # overflow to the timeline link. 12 compact rows stays comfortably under
        # Gmail's ~102KB clip; the overflow link holds the remainder.
        UNDATED_ACTIONS_CAP = 12

        rest_actions_overflow = max(0, len(rest_actions) - REST_ACTIONS_CAP)
        rest_events_overflow = max(0, len(rest_this_week) - REST_EVENTS_CAP)
        coming_up_overflow = max(0, len(coming_up) - COMING_UP_CAP)
        # Fold deferred day-camp events into the overflow so the "+N more on your
        # family timeline" link shows + counts them (they're in pending_events,
        # recoverable via /history — never silently dropped).
        coming_up_overflow += getattr(self, '_v2_deferred_camp_event_count', 0)
        undated_overflow = max(0, len(undated_actions) - UNDATED_ACTIONS_CAP)
        undated_actions = undated_actions[:UNDATED_ACTIONS_CAP]
        # rest_actions cap. CAP_PRIORITY_ENABLED (default-OFF) changes only WHICH
        # 8 survive when there are more than 8: keep the highest-priority (money/
        # medical/registration/forms/RSVP/camp-start over a trivial theme-day),
        # then render them chronologically. The overflow COUNT is unchanged
        # (computed above), so the restored '+N more' signpost is accurate. Flag
        # OFF = the plain chronological [:8] slice, byte-identical to today.
        if self._cap_priority_on():
            rest_actions = self._v2_keep_by_priority(rest_actions, REST_ACTIONS_CAP)
        else:
            rest_actions = rest_actions[:REST_ACTIONS_CAP]
        rest_this_week = rest_this_week[:REST_EVENTS_CAP]
        # Win 2 (completeness): the plain chronological [:cap] silently dropped
        # real near-term kid events (e.g. Gabe's birthday Jun 7, child=Jack) when
        # earlier-dated family items filled the 8 slots. Rescue near-term kid
        # events into the kept set, then display chronologically.
        coming_up_capped = self._v2_promote_near_term_kids(coming_up, COMING_UP_CAP)
        # Defect 5 belt (2026-06-11): whatever path injected it, a fully-past
        # event never renders under Coming Up. Reads date OR the store's
        # start_time; in-progress ranges (end >= today) keep rendering.
        # Render filter only — never destructive.
        coming_up_capped = [
            e for e in coming_up_capped
            if not self._event_is_fully_past(
                {'date': (e.get('date') or e.get('start_time') or ''),
                 'end_date': (e.get('end_date') or e.get('end_time') or '')},
                today_str)
        ]

        # Retired 2026-06-05 (founder: "No one will click on that"). The "+N more
        # on your family timeline" overflow link is gone; items are either shown or
        # clipped by time-distance (caps + byte-cap, furthest-future first). The
        # caps still run so the digest stays bounded -- we just don't render a dead
        # link for the trimmed tail. Delegates to the method so it's unit-testable.
        _overflow_link = self._v2_overflow_link

        # Section: today (sorted by time, action+event interleaved).
        # Section flag suppresses the redundant "Today" prefix on
        # per-row eyebrows when the section header already says it.
        self._v2_active_section_label = 'today'
        today_rows_html = self._v2_render_sorted_rows(today_actions, today_events)
        self._v2_active_section_label = None

        # Section: rest of week (sorted, actions + events interleaved)
        rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week)
        rest_overflow_count = rest_actions_overflow + rest_events_overflow

        # NEVER-CLIP byte cap. The per-section caps above can sum past Gmail's
        # ~102KB clip on high-volume households, silently dropping the BOTTOM
        # items of a long digest. Measure the already-rendered near-term content
        # (today + rest-of-week, which we never trim) and trim only far-future
        # Coming Up rows to stay under budget — those are the lowest-priority
        # "nice to know" items and route to the "+N more" timeline link. Near-
        # term (<=14d) items are re-added by the completeness floor below, so
        # this never costs a real near-term event. Gated: the 'old' A/B baseline
        # keeps the pre-cap (clip-prone) behavior visible next to 'new'.
        if getattr(self, '_render_variant', 'prod') != 'old':
            coming_up_capped, _cu_clip_trim = self._v2_byte_cap_coming_up(
                coming_up_capped, len(today_rows_html) + len(rest_html))
            coming_up_overflow += _cu_clip_trim

        # Section: looking ahead (events beyond this week).
        # Critically: route coming_up through _lup_filter_for_render
        # so the same hide-rules apply across every section of the
        # digest. Without this, an item filtered from the today/rest
        # sections would still leak through coming_up — inconsistent
        # state that reads as a bug. Panel review caught this at
        # 2026-05-16. Items below HIDE_THRESHOLD with no math
        # protection get dropped + logged to filtered_items.
        _, filtered_coming_up = self._lup_filter_for_render([], coming_up_capped)
        coming_up_html = ''.join(
            self._v2_render_event_row(e) for e in filtered_coming_up
        )

        # Pull low-confidence items out of the regular sections so they
        # render in their own "Flagged for you to confirm" bucket at
        # the bottom. Validators (weekday_sanity, activity_ambiguous,
        # user_name_guard) set low_confidence on items they had to
        # override; surfacing them separately is the trust signal.
        try:
            if FLAGGED_BOX_ENABLED:
                today_actions, today_events, rest_actions, rest_this_week, \
                    coming_up_capped, flagged_items = self._v2_partition_low_confidence(
                        today_actions, today_events, rest_actions, rest_this_week, coming_up_capped
                    )
                # Recompute downstream HTML strings to reflect the partition.
                # Re-apply section-flag + sorted render for today / rest.
                today_combined = today_actions + today_events
                self._v2_active_section_label = 'today'
                today_rows_html = self._v2_render_sorted_rows(today_actions, today_events)
                self._v2_active_section_label = None
                rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week)
                coming_up_html = ''.join(self._v2_render_event_row(e) for e in coming_up_capped)
            else:
                flagged_items = []  # box disabled: items stay in their normal sections
        except Exception as e:
            print(f"[v2 flagged partition] failed: {e}")
            flagged_items = []

        # COMPLETENESS FLOOR — a near-term (<=14d) item that came from the
        # durable store must NEVER be silently dropped by the upstream caps,
        # the LUP hide-pass, or dedup. Re-add any future <=14d coming_up row
        # that isn't already rendered somewhere, so nothing in the next two
        # weeks vanishes. Filter-agnostic safety net (founder mandate
        # 2026-05-31: missing Jun 5-9 items). Dismissed items are already
        # excluded upstream (get_week_ahead_events filters dismissed_at), so
        # this still honors "dismiss means dismiss". Runs AFTER the cap, so it
        # intentionally bypasses the cap for genuinely near-term items only.
        try:
            if getattr(self, '_render_variant', 'prod') == 'old':
                # A/B 'old' baseline: omit the completeness floor so the
                # pre-overhaul "near-term items could silently fall off"
                # behavior is visible next to the fixed 'new' render.
                raise RuntimeError('ab-old-variant: completeness floor disabled')
            import re as _cf_re
            from datetime import datetime as _cf_dt, timedelta as _cf_td
            _cf_today = self._v2_now_local().strftime('%Y-%m-%d')
            _cf_horizon = (_cf_dt.strptime(_cf_today, '%Y-%m-%d') + _cf_td(days=14)).strftime('%Y-%m-%d')
            try:
                _, _cf_eow_dt = self._v2_compute_week_boundary(
                    self._v2_now_local(), bool(getattr(self, '_is_sunday_send', False)))
                _cf_eow = _cf_eow_dt.strftime('%Y-%m-%d')
            except Exception:
                _cf_eow = _cf_today
            # Words too generic to prove two items are the SAME thing.
            _CF_GEN = {'school', 'party', 'birthday', 'class', 'event', 'night',
                       'program', 'meeting', 'dinner', 'lunch', 'celebration',
                       'practice', 'penultimate', 'final', 'family', 'spring',
                       'summer', 'fall', 'winter', 'playground', 'share', 'after',
                       'before', 'morning', 'day', 'club'}
            _CF_STOP = {'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to', 'of',
                        'in', 'is', 'on', 'at', 'be', 'this', 'that', 'family',
                        'jack', 'lucie'}

            def _cf_poss(t):
                m = _cf_re.search(r"\b([A-Za-z]+)'s\b", t or '')
                return m.group(1).lower() if m else ''

            def _cf_key(e):
                t = e.get('title') or e.get('task') or ''
                full = self._v2_normalize_text(t)
                words = set(full.split()) - _CF_STOP
                d = (e.get('start_time') or e.get('date') or e.get('deadline') or '')[:10]
                return (self._v2_effective_kid(e), words, _cf_poss(t), full, d)

            _cf_rendered = [_cf_key(e) for e in
                            (today_events + today_actions + rest_this_week
                             + rest_actions + undated_actions + coming_up_capped)]

            def _cf_already(k, w, p, full, d):
                # Exact duplicate: same kid + identical normalized title + same
                # date. Catches "Final Family" x2, which the fuzzy rule below
                # misses because only the generic word "final" survives stopwords.
                if full:
                    for rk, rw, rp, rfull, rd in _cf_rendered:
                        if rk == k and rfull == full and rd == d:
                            return True
                # Near-duplicate: shared kid + >=2 words OR one distinctive
                # (>=5-char, non-generic) word — UNLESS different honorees
                # (Charlie's vs Celina's). Catches the "Pajama Party" / "Oak Room
                # pajama party" twin without merging two real different parties.
                if not w:
                    return True
                for rk, rw, rp, rfull, rd in _cf_rendered:
                    if rk != k or not rw:
                        continue
                    if p and rp and p != rp:
                        continue
                    ov = w & rw
                    if len(ov) >= 2 or any(len(x) >= 5 and x not in _CF_GEN for x in ov):
                        return True
                return False

            _cf_tw, _cf_ca = [], []
            for _cu in (parsed_data.get('coming_up') or []):
                _cf_d = (_cu.get('start_time') or _cu.get('date') or '')[:10]
                if not _cf_d or _cf_d < _cf_today or _cf_d > _cf_horizon:
                    continue
                _cf_ev = dict(_cu)
                _cf_ev.setdefault('date', _cu.get('start_time') or '')
                _cf_ev.setdefault('child', _cu.get('child_name') or 'Family')
                _cf_ev.setdefault('gmail_id', _cu.get('source_email_id') or '')
                _key = _cf_key(_cf_ev)
                if _cf_already(*_key):
                    continue
                _cf_rendered.append(_key)             # block this item's own near-dups
                (_cf_tw if _cf_d <= _cf_eow else _cf_ca).append(_cf_ev)
            # Route re-added items into the CORRECT section by date, and rebuild
            # only the section(s) that changed.
            if _cf_tw:
                rest_this_week = sorted(list(rest_this_week) + _cf_tw,
                                        key=lambda e: (e.get('date') or ''))
                rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week)
            if _cf_ca:
                coming_up_capped = sorted(list(coming_up_capped) + _cf_ca,
                                          key=lambda e: (e.get('date') or e.get('start_time') or ''))
                coming_up_html = ''.join(self._v2_render_event_row(e) for e in coming_up_capped)
            if _cf_tw or _cf_ca:
                print(f"[v2 completeness floor] re-added {len(_cf_tw)} to this-week, "
                      f"{len(_cf_ca)} to looking-ahead")
        except Exception as e:
            print(f"[v2 completeness floor] skipped (non-fatal): {e}")

        # TODAY SAFETY-NET (2026-06-04). The single most important guarantee:
        # a stored, ACTIVE, today-dated reminder must NEVER be missing from the
        # Today section. The completeness floor above re-adds near-term items
        # from the already-filtered coming_up list — but a day-of event can be
        # dropped UPSTREAM of that (the P.E. Water Activities regression), and
        # durable action items were never wired to resurface at all (task #43).
        # So pull TODAY's items straight from the durable store and force-add any
        # that aren't already rendered anywhere. Respects hidden/dismissed (the
        # queries exclude them) and the grade guard (re-applied so a genuinely
        # wrong-grade item isn't re-introduced). Dedups against every section.
        # Kill switch: TODAY_SAFETY_NET=0.
        try:
            import os as _tsn_os
            _tsn_on = (_tsn_os.environ.get('TODAY_SAFETY_NET', '1').strip().lower()
                       in ('1', 'true', 'yes', 'on'))
            if _tsn_on:
                _tsn_today = self._v2_now_local().strftime('%Y-%m-%d')
                today_events, today_actions, _tsn_added = self._v2_today_safety_net(
                    _tsn_today, today_events, today_actions,
                    (today_events, today_actions, rest_this_week, rest_actions,
                     coming_up_capped, undated_actions, flagged_items))
                if _tsn_added:
                    print(f"[today safety-net] force-added {_tsn_added} today item(s) "
                          f"for {self._cached_user_email}")
                    # Rebuild now so additions show even if the final-collapse
                    # below is skipped (it re-renders again; idempotent).
                    self._v2_active_section_label = 'today'
                    today_rows_html = self._v2_render_sorted_rows(today_actions, today_events)
                    self._v2_active_section_label = None
        except Exception as _tsn_e:
            print(f"[today safety-net] skipped (non-fatal): {_tsn_e}")

        # FINAL kid/Family collapse. The completeness floor (or a render-time
        # re-attribution that promotes an all-school event onto a school's kids)
        # can leave a Family twin of an event ALREADY shown under a kid — Meg
        # Vlasto's "Coffee with the Principals" rendered as BOTH "Charlie, Louie"
        # AND "Family". The earlier dedup pass ran before that re-add, so re-run
        # the proven, idempotent _v2_drop_dup_family on each FINAL section list
        # and rebuild the HTML the legacy path uses. Only ever drops a Family
        # duplicate of a same-date kid event — never a kid row, never a distinct
        # item. Fail-open.
        try:
            today_events = self._v2_drop_dup_family(today_events)
            rest_this_week = self._v2_drop_dup_family(rest_this_week)
            coming_up_capped = self._v2_drop_dup_family(coming_up_capped)
            # Re-apply the fuzzy action dedup on the FINAL lists. The today-safety-net
            # + completeness floor re-query the durable store and force-add actions
            # using an exact-key check, which can re-introduce a re-worded duplicate
            # the bucket-stage dedup had already collapsed (founder 2026-06-05: two
            # "Call Ramapo Camp ... Aussie Paul ... transportation" to-dos). Idempotent
            # + order-preserving, so it only removes genuine re-worded duplicates.
            today_actions = self._v2_dedup_actions(today_actions)
            rest_actions = self._v2_dedup_actions(rest_actions)
            # Re-merge same-event camp/re-scan EVENT duplicates the today-safety-net
            # or completeness floor may have re-added (Samantha 2026-06-05: the same
            # ShipCamps pickup rendered twice on one day). consolidate_event_lists is
            # idempotent for already-merged rows and only collapses genuine same-event
            # facets (same camp + same date, or same-email re-scan drift).
            try:
                from event_consolidation import consolidate_event_lists as _cel
                try:
                    _cel_kids = [c for c in (self.db.get_user_children(self.user_id) or [])
                                 if c.get('name')] if (self.db and self.user_id) else None
                except Exception:
                    _cel_kids = None
                _te = {'events': today_events, 'coming_up': []}
                _cel(_te, known_children=_cel_kids)
                today_events = _te['events']
                _rf = {'events': rest_this_week, 'coming_up': coming_up_capped}
                _cel(_rf, known_children=_cel_kids)
                rest_this_week, coming_up_capped = _rf['events'], _rf['coming_up']
            except Exception as _ce2:
                print(f"[v2 final event-consolidation] skipped (non-fatal): {_ce2}")
            # Collapse same-kid + same-datetime duplicates (a scheduling thread that
            # produced several rows for one appointment, one good title + vague ones).
            today_events = self._v2_dedup_exact_datetime(today_events)
            rest_this_week = self._v2_dedup_exact_datetime(rest_this_week)
            coming_up_capped = self._v2_dedup_exact_datetime(coming_up_capped)
            self._v2_active_section_label = 'today'
            today_rows_html = self._v2_render_sorted_rows(today_actions, today_events)
            self._v2_active_section_label = None
            rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week)
            coming_up_html = ''.join(self._v2_render_event_row(e) for e in coming_up_capped)
        except Exception as _fc_e:
            print(f"[v2 final family-collapse] skipped (non-fatal): {_fc_e}")

        # Hidden + retail/promo-leak exclusion (2026-06-28). A guard may have
        # marked a row hidden (hidden_at) without it being dropped from the
        # in-memory render lists, and a retail-domain leak (a Dick's golf-ball
        # clearance blast) can otherwise be pulled into the General School
        # bucket even though its DB row is hidden. Strip both from EVERY render
        # surface below — General School AND the normal rows — BEFORE the
        # General-School partition runs, then rebuild the normal-row HTML from
        # the cleaned lists so a stripped item leaves no trace anywhere.
        # marketing_leak_drop is sender-domain only (.edu/.org + camp exempt),
        # so it can never remove a real school/camp item. Exclude-only,
        # fail-open: any error leaves the lists (and their HTML) untouched.
        try:
            today_actions, today_events, rest_actions, rest_this_week, \
                coming_up_capped = self._v2_strip_hidden_marketing(
                    today_actions, today_events, rest_actions,
                    rest_this_week, coming_up_capped)
            today_rows_html = self._v2_render_sorted_rows(today_actions, today_events)
            rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week)
            coming_up_html = ''.join(
                self._v2_render_event_row(e) for e in coming_up_capped)
        except Exception as _hm_e:
            print(f"[v2 hidden/marketing strip] skipped (non-fatal): {_hm_e}")

        # VISIBLE "General School" section (founder-gated). Pull school-wide
        # items naming no specific kid out of the FINAL post-floor lists (so the
        # completeness floor can't re-add them -> no double-render), covering
        # This Week, Coming Up AND actions, and render them in an OPEN section
        # above the Hidden box. Removing from the lists here means both the
        # legacy and v3 section paths exclude them. Skip COMPACT_SCHOOLWIDE
        # users. FAIL-OPEN: only strip if the block actually renders.
        general_school_html = ''
        # Exact rendered General School line strings (date-keyed), captured
        # at render time for the final-byte-budget tier-3 trim.
        _gs_row_sink = []
        _gs_email = (self._cached_user_email or '')
        # Ramped to ALL users 2026-06-05: the compact General School section
        # declutters AND shrinks heavy digests under Gmail's clip. GENERAL_SCHOOL_
        # ALLOWLIST is now dead-but-parked (one-line rollback: re-add the
        # `_gs_email in GENERAL_SCHOOL_ALLOWLIST and` guard). COMPACT_SCHOOLWIDE
        # users keep their own compact path — never double-partition.
        if _gs_email not in COMPACT_SCHOOLWIDE_ALLOWLIST:
            try:
                # Cover TODAY too (2026-06-05): a school-wide notice dated today
                # (All School Shabbat tonight, a P+T survey deadline) was rendering
                # as a full Today card and bloating the clip. The classifier is
                # high-precision — a kid's own item, a grade item, and any
                # closure/early-dismissal SAFETY alert stay full Today rows — so
                # collapsing today's school-wide items is consistent with how the
                # rest of the digest already treats them. v3's Today bucket re-reads
                # today_actions/today_events below, so reassigning them here flows
                # through; today_rows_html (legacy fallback) is re-rendered too.
                _gs_ta, _gs_te, _gs_ra, _gs_tw, _gs_cu, _gs_items = \
                    self._v2_partition_general_school(
                        today_actions, today_events,
                        rest_actions, rest_this_week, coming_up_capped)
                _gs_block = self._v2_render_general_school_block(
                    _gs_items, row_sink=_gs_row_sink)
                if _gs_block:
                    general_school_html = _gs_block
                    today_actions, today_events = _gs_ta, _gs_te
                    rest_actions, rest_this_week, coming_up_capped = _gs_ra, _gs_tw, _gs_cu
                    today_rows_html = self._v2_render_sorted_rows(today_actions, today_events)
                    rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week)
                    coming_up_html = ''.join(
                        self._v2_render_event_row(e) for e in coming_up_capped)
            except Exception as _gs_e:
                print(f"[v2 general-school] failed (no partition): {_gs_e}")
                general_school_html = ''
                _gs_row_sink = []  # a failed render may have part-filled it

        sections = []
        # Exact rendered Looking Ahead row strings, captured at render time for
        # the final-byte-budget pass (QA defect 5). Filled by whichever section
        # path (v3 or legacy) actually renders the section.
        _la_row_sink = []
        # Same idea for the This-Week section (tier 3, 2026-06-11): the
        # camp-season whale digests carry their bulk INSIDE this calendar
        # week, so the budget pass needs these rows as last-ladder trim
        # candidates (today/tomorrow rows are filtered out by date there).
        _tw_row_sink = []

        # Share the load callout used to be appended here (inside the
        # operational sections list). As of May 13 it moved to a
        # TIPS block at the very top of the body — assembled alongside
        # the onboarding "Make DailyNest smarter" banner under a
        # shared TIPS section header. See tips_block_html assembly
        # later in this function (near the onboarding_tip_html block).
        # Intentionally left as a comment, not deleted, so a future
        # search for "share-load" inside the On Deck section lands
        # here and the move is traceable.

        # On Deck top strip — only renders when at least one of today's
        # items is already assigned. Self-suppresses when there are no
        # assignments. Sits below the share-load callout (when present).
        try:
            top_strip_html = self._v2_render_top_strip(today_actions, today_events)
            if top_strip_html:
                sections.append(top_strip_html)
        except Exception as e:
            print(f"[v2 OnDeck] top strip render failed: {e}")

        # "Needs you" — standing open decisions (RSVPs, forms, deadlines)
        # pinned above the dated sections so they persist across days until
        # handled, instead of silently vanishing once they leave a run's
        # parse. Gated to NEEDS_YOU_ALLOWLIST; wrapped so a failure can
        # never break the digest. Appended before the pre-v3 snapshot below
        # so it survives the v3 -> legacy fallback.
        try:
            if getattr(self, '_needs_you_enabled', False):
                needs_you_html = self._v2_render_needs_you_block()
                if needs_you_html:
                    sections.append(needs_you_html)
        except Exception as e:
            print(f"[Needs you] block render failed for user_id={self.user_id}: {e}")

        # v3 two-state framing — gate on allowlist + non-legacy state.
        # Splits the legacy "Today / Coming up this week / Looking ahead"
        # into "Today / [Later tonight] / Tomorrow / Coming up this week
        # / Looking ahead" with state-driven section visibility.
        #
        # Wide rollout safety net: the entire v3 branch is wrapped in
        # try/except. If any state-specific render raises, we set
        # v3_active=False and fall through to the legacy branch for
        # this send. Logged so we can mine the failure later. Means a
        # bug in one of the seven state paths can only break ONE
        # digest's section render, not crash the worker.
        v3_state = getattr(self, '_v2_digest_state', None)
        v3_active = (
            self._v2_is_v3_user()
            and v3_state not in (None, DIGEST_STATE_LEGACY)
        )

        # Snapshot the section list so we can restore it cleanly if the
        # v3 branch raises mid-render (avoids double-rendering when the
        # legacy fallback runs after a partial v3 attempt).
        sections_before_v3 = list(sections)

        if v3_active:
          try:
            from datetime import timedelta as _td_v3
            tomorrow_v3 = (today + _td_v3(days=1)).strftime('%Y-%m-%d')

            # Re-derive sub-buckets from post-partition data so
            # low-confidence items already moved to flagged are
            # excluded from the v3 sections.
            v3_today_a = [a for a in today_actions]
            v3_today_e = [e for e in today_events]
            v3_tomorrow_a = [a for a in rest_actions
                              if (a.get('deadline') or '')[:10] == tomorrow_v3]
            v3_tomorrow_e = [e for e in rest_this_week
                              if (e.get('date') or '')[:10] == tomorrow_v3]
            v3_after_a = [a for a in rest_actions
                           if self._v2_action_bucket(a.get('deadline'), today_str, tomorrow_v3, eow_str) == 'this_week']
            # Far-future to-dos were already pulled into `late_actions` above;
            # they render in Coming Up (Looking ahead) sorted with the events.
            v3_late_a = late_actions
            v3_after_e = [e for e in rest_this_week
                           if (e.get('date') or '')[:10] > tomorrow_v3]
            # SECTION_DATE_COHERENCE (default OFF, read at call time, fail-open).
            # Class-level backstop: a row must render in the section its
            # effective date belongs to. A tomorrow-dated row that leaked into
            # the today sub-bucket via a fold/injection path (the GYFL "Tomorrow
            # Oliver" under TODAY, beckykatzdavis 2026-07-06) is RELOCATED to
            # the correct section here — never dropped. Reconciles both the
            # event and action sub-buckets against today / tomorrow / this-week
            # / later; a past row in a forward bucket folds to today (surface,
            # never remove). Flag OFF -> this pass is skipped -> byte-identical.
            try:
                from section_coherence import (
                    section_coherence_enabled as _sce_on,
                    reconcile_sections as _sce_reconcile)
                if _sce_on():
                    _ev_fixed = _sce_reconcile(
                        {'today': v3_today_e, 'tomorrow': v3_tomorrow_e,
                         'this_week': v3_after_e},
                        {'today': 'date', 'tomorrow': 'date',
                         'this_week': 'date'},
                        today_str, tomorrow_v3, eow_str)
                    _act_fixed = _sce_reconcile(
                        {'today': v3_today_a, 'tomorrow': v3_tomorrow_a,
                         'this_week': v3_after_a},
                        {'today': 'deadline', 'tomorrow': 'deadline',
                         'this_week': 'deadline'},
                        today_str, tomorrow_v3, eow_str)
                    _moved = (
                        len(_ev_fixed['today']) != len(v3_today_e)
                        or len(_ev_fixed['tomorrow']) != len(v3_tomorrow_e)
                        or len(_act_fixed['today']) != len(v3_today_a)
                        or len(_act_fixed['tomorrow']) != len(v3_tomorrow_a))
                    v3_today_e, v3_tomorrow_e, v3_after_e = (
                        _ev_fixed['today'], _ev_fixed['tomorrow'],
                        _ev_fixed['this_week'])
                    v3_today_a, v3_tomorrow_a, v3_after_a = (
                        _act_fixed['today'], _act_fixed['tomorrow'],
                        _act_fixed['this_week'])
                    if _moved:
                        print("[section-coherence] relocated mismatched row(s) "
                              "to the section their date belongs to")
            except Exception as _sce_e:
                print(f"[section-coherence] skipped (non-fatal): {_sce_e}")
            # Later tonight = today's events whose start time is still
            # in the future. Past-time filter already ran upstream.
            v3_later_tonight = [e for e in v3_today_e]
            # Evening actual-time guard (#30 gap fix 2026-05-31): an
            # evening-SCHEDULED user (7pm) is in tomorrow_focused state, so
            # today's events route HERE, to 'Later tonight'. But a passed /
            # date-only-stale event (e.g. a daytime party with no time) is NOT
            # "still upcoming tonight" — it must not sit under 'Later tonight'.
            # Use the SAME _v2_marquee_still_live predicate as the hero + the
            # TODAY split, and RELOCATE the stale ones to an 'Earlier today'
            # recap (relocate-not-drop, disjoint by object id). Morning /
            # not-evening: predicate keeps everything -> _lt_earlier empty ->
            # byte-identical.
            _lt_earlier = []
            if self._v2_evening_actual():
                _now_lt = self._v2_now_local()
                _live_lt = [e for e in v3_later_tonight
                            if self._v2_marquee_still_live(e, True, _now_lt)]
                _live_lt_ids = {id(e) for e in _live_lt}
                _lt_earlier = [e for e in v3_later_tonight
                               if id(e) not in _live_lt_ids]
                v3_later_tonight = _live_lt

            # Today section — only fires in today_focused state with
            # today populated. In tomorrow_focused state, today's events
            # go to "Later tonight" instead. Section flag suppresses the
            # redundant "Today" prefix on per-row eyebrows; sorted
            # render interleaves actions + events by date.
            if v3_state == DIGEST_STATE_TODAY_POPULATED:
                # Evening actual-time split (founder-gated, fail-open): on a
                # late/evening send, today items whose time has already passed
                # (incl. date-only items past the evening cutoff) move OUT of the
                # 'Today' lead into an 'Earlier today' recap. RELOCATE-not-drop:
                # the live/earlier sets are disjoint by object identity, so
                # nothing is lost and nothing double-renders. Reuses the exact
                # _v2_marquee_still_live predicate the hero/subject already use,
                # so all surfaces agree. Non-founder + morning: _earlier stays
                # empty -> byte-identical (no 'Earlier today' section emitted).
                _live_a, _live_e = v3_today_a, v3_today_e
                _earlier_a, _earlier_e = [], []
                if self._v2_evening_actual():
                    _now_l = self._v2_now_local()
                    _live_a = [a for a in v3_today_a
                               if self._v2_marquee_still_live(a, False, _now_l)]
                    _live_e = [e for e in v3_today_e
                               if self._v2_marquee_still_live(e, True, _now_l)]
                    _live_ids = {id(x) for x in _live_a} | {id(x) for x in _live_e}
                    _earlier_a = [a for a in v3_today_a if id(a) not in _live_ids]
                    _earlier_e = [e for e in v3_today_e if id(e) not in _live_ids]
                self._v2_active_section_label = 'today'
                v3_today_rows = self._v2_render_sorted_rows(_live_a, _live_e)
                self._v2_active_section_label = None
                if v3_today_rows:
                    sections.append(self._v2_eyebrow('Today'))
                    sections.append(
                        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                        f'style="width:100%;border-collapse:collapse;">{v3_today_rows}</table>'
                    )
                # 'Earlier today' removed 2026-05-31 (founder): a forward-looking
                # digest never recaps the past. Passed-today items
                # (_earlier_a/_earlier_e) are dropped, not relocated.

            # Later tonight — only fires in tomorrow_focused with future
            # tonight events. Renders chronologically before Tomorrow.
            # No section-flag suppress (eyebrow says "Later tonight",
            # per-row says "Today evening" — different words, no
            # redundancy). Events are sorted by start time.
            # Renders whenever there are still-live "tonight" rows in an evening
            # (tomorrow_focused) send — not only in the WITH_LATER_TONIGHT state.
            # An in-progress multi-day span (or any live today row) also lands in
            # v3_later_tonight when tomorrow is EMPTY (state TOMORROW_EMPTY) or
            # merely populated; before this, those rows rendered NOWHERE — the
            # second half of the heather 2026-07-08 vanished-camp-span bug (an
            # in-progress camp week + no tomorrow items = TOMORROW_EMPTY, so the
            # span had no home). Additive: only rows that were previously stranded
            # now render; the morning/today path is a TODAY_* state and never
            # enters this branch.
            if (getattr(self, '_v2_state_band', None) == 'tomorrow_focused'
                    and v3_later_tonight):
                v3_lt_rows = self._v2_render_sorted_rows([], v3_later_tonight)
                if v3_lt_rows:
                    sections.append(self._v2_eyebrow('Later tonight'))
                    sections.append(
                        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                        f'style="width:100%;border-collapse:collapse;">{v3_lt_rows}</table>'
                    )
            # 'Earlier today' recap removed 2026-05-31 (founder): passed-today
            # items relocated out of 'Later tonight' are dropped, not recapped.
            # (_lt_earlier intentionally unused — the split still keeps 'Later
            # tonight' clean of stale items.)

            # Tomorrow — fires whenever populated, in either state band.
            # Section flag suppresses the redundant "Tomorrow" prefix
            # on per-row eyebrows.
            self._v2_active_section_label = 'tomorrow'
            v3_tomorrow_rows = self._v2_render_sorted_rows(v3_tomorrow_a, v3_tomorrow_e)
            self._v2_active_section_label = None
            if v3_tomorrow_rows:
                sections.append(self._v2_eyebrow('Tomorrow'))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{v3_tomorrow_rows}</table>'
                )

            # Coming up this week — ALWAYS means day-after-tomorrow
            # through end of week. No more triple meaning. Per-row
            # eyebrows say "Mon, May 8" etc — distinct from section
            # header so no flag suppression needed; just date-sort.
            _tw_row_sink.clear()
            v3_after_rows = self._v2_render_sorted_rows(v3_after_a, v3_after_e,
                                                        row_sink=_tw_row_sink)
            if v3_after_rows:
                sections.append(self._v2_eyebrow(self._v2_section_label('this_week')))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{v3_after_rows}</table>'
                )
                # "+N more" signpost — the v3 path capped rest_actions/events at
                # 8/30 but (unlike legacy) rendered no overflow link, so a busy
                # household silently lost the 9th+ item (audit #11). Link to the
                # full timeline instead of dropping it unseen.
                sections.append(_overflow_link(rest_actions_overflow + rest_events_overflow))

            # Ongoing — standing to-dos with no due date (party RSVPs, forms,
            # sign-ups). Previously rendered nowhere in v3; each row shows an
            # 'Ongoing' date label. Surfaced inside the email (no separate
            # to-do list), so an undated RSVP/form is never silently hidden.
            v3_undated_rows = self._v2_render_sorted_rows(undated_actions, [])
            if v3_undated_rows:
                sections.append(self._v2_eyebrow('On your list'))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{v3_undated_rows}</table>'
                )
                sections.append(_overflow_link(undated_overflow))

            # Looking ahead — events beyond this calendar week, INTERLEAVED with
            # far-future to-dos (v3_late_a) and sorted by date, so chronology
            # holds across the whole digest (no Jun-30 to-do above a Jun-8 item).
            _la_row_sink.clear()
            v3_la_rows = self._v2_render_sorted_rows(v3_late_a, coming_up_capped,
                                                     row_sink=_la_row_sink)
            if v3_la_rows:
                sections.append(self._v2_eyebrow(self._v2_section_label('looking_ahead')))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{v3_la_rows}</table>'
                )
                sections.append(_overflow_link(coming_up_overflow))
          except Exception as _v3_err:
            # v3 render raised — fall back to legacy for this send.
            # Restore section list to its pre-v3 state so the legacy
            # branch starts clean and doesn't double-render.
            print(
                f"[v3 section render] failed for user_id={self.user_id} "
                f"state={v3_state!r}: {_v3_err}. Falling back to legacy."
            )
            import traceback as _v3_tb
            _v3_tb.print_exc()
            v3_active = False
            sections = list(sections_before_v3)

        if not v3_active:
            # Legacy single-state rendering — unchanged path for users
            # not in the v3 rollout AND for v3 users when the v3
            # render raised an exception.
            if today_combined:
                sections.append(self._v2_eyebrow('Today'))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{today_rows_html}</table>'
                )
            if rest_html:
                # Re-render with the tier-3 sink so the budget pass holds the
                # EXACT row strings that ship (a failed v3 attempt may have
                # part-filled the sink — cleared first). The render passes are
                # idempotent; this mirrors the existing re-render sites above.
                _tw_row_sink.clear()
                rest_html = self._v2_render_sorted_rows(rest_actions, rest_this_week,
                                                        row_sink=_tw_row_sink)
            if rest_html:
                sections.append(self._v2_eyebrow(self._v2_section_label('this_week')))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{rest_html}</table>'
                )
                sections.append(_overflow_link(rest_overflow_count))
            # Ongoing — undated standing to-dos (mirror of the v3 'Ongoing'
            # section) so the legacy fallback also surfaces them.
            if undated_actions:
                _legacy_und_rows = self._v2_render_sorted_rows(undated_actions, [])
                if _legacy_und_rows:
                    sections.append(self._v2_eyebrow('On your list'))
                    sections.append(
                        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                        f'style="width:100%;border-collapse:collapse;">{_legacy_und_rows}</table>'
                    )
                    sections.append(_overflow_link(undated_overflow))
            # Looking ahead — events beyond this week, interleaved with far-future
            # to-dos (late_actions) and date-sorted, matching the v3 path.
            _la_row_sink.clear()  # a failed v3 attempt may have part-filled it
            _legacy_la_rows = self._v2_render_sorted_rows(late_actions, coming_up_capped,
                                                          row_sink=_la_row_sink)
            if _legacy_la_rows:
                sections.append(self._v2_eyebrow(self._v2_section_label('looking_ahead')))
                sections.append(
                    f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                    f'style="width:100%;border-collapse:collapse;">{_legacy_la_rows}</table>'
                )
                sections.append(_overflow_link(coming_up_overflow))

        # Flagged-for-review bucket — items where validators second-
        # guessed the parser. Renders at the very bottom of the body so
        # it doesn't compete with the actual day's items, but is
        # always visible. PM ask: "Don't drop silently."
        try:
            flagged_html = self._v2_render_flagged_block(flagged_items)
            if flagged_html:
                sections.append(flagged_html)
        except Exception as e:
            print(f"[v2 flagged render] failed: {e}")

        # S5: events whose GUESSED date was stripped by the date-provenance guard
        # surface here ("Date to confirm") instead of vanishing — the prerequisite
        # that lets the guard be re-enabled. Dormant (renders nothing) unless the
        # guard is active for this user, so it's harmless fleet-wide.
        try:
            undated_html = self._v2_render_undated_block(parsed_data)
            if undated_html:
                sections.append(undated_html)
        except Exception as e:
            print(f"[v2 undated render] failed: {e}")

        # VISIBLE "General School" section (founder-gated) — sits just ABOVE the
        # Hidden box. Items were already removed from the week lists upstream
        # (after the completeness floor), so nothing double-renders.
        if general_school_html:
            sections.append(general_school_html)

        # Compact schoolwide block sits near the bottom (low-priority
        # background), after the dated sections. Only present for the gated
        # test user.
        if schoolwide_html:
            sections.append(schoolwide_html)

        # B-10 Hidden-items footer (collapsed). Renders LAST — after the
        # General School and Schoolwide blocks — per founder call 2026-06-04,
        # so genuine school-wide content is never pushed below the hidden-
        # noise summary. The block itself is now a single muted line with a
        # count + Review link (see _v2_render_hidden_items_block).
        try:
            if self.db and self.user_id:
                # 25-hour window covers the current digest cycle even
                # when the cron fires a few minutes later than usual.
                from datetime import datetime as _dt, timedelta as _td
                since_iso = (_dt.now() - _td(hours=25)).strftime('%Y-%m-%d %H:%M:%S')
                hidden = self.db.get_hidden_items_for_user_since(
                    self.user_id, since_iso
                )
                # Fold any QC-dropped items into the recoverable footer so a
                # quality-check drop is never a silent delete.
                for _qh in getattr(self, '_qc_hidden', None) or []:
                    hidden.setdefault('actions' if 'task' in _qh else 'events', []).append(_qh)
                hidden_html = self._v2_render_hidden_items_block(hidden)
                if hidden_html:
                    sections.append(hidden_html)
        except Exception as e:
            print(f"[v2 hidden render] failed: {e}")

        sections_html = ''.join(sections) or (
            '<p style="font-family:\'Fraunces\',Georgia,serif;font-size:16px;'
            'color:#4a4a52;margin:24px 0;">Nothing on the radar. Enjoy the quiet.</p>'
        )
        # FINAL same-source-fold NET — the last common assembly point. Closes
        # any render path the per-section folds never saw: stamps the fold
        # marker for a same-source same-day pile that rendered visibly but
        # un-marked, while LEAVING a genuine silent drop un-stamped so the
        # gate still fires. Presentation-only, fail-open. See the method
        # docstring for the full contract.
        sections_html = self._v2_stamp_residual_fold_markers(
            sections_html, parsed_data)

        # "From this week" recap block — magazine-style hero. When a school
        # weekly/biweekly/monthly newsletter is in this batch, the recap
        # REPLACES the greeting + narrative paragraph (the recap is the
        # warmth, in the teacher's voice). When no recap is present, fall
        # back to greeting + narrative.
        #
        # Content-trigger (May 2026): the magazine fires whenever class_life
        # material exists — fresh in this batch OR persisted from earlier
        # in the week (3-day lookback). Day-of-week no longer matters; if
        # a Monday newsletter arrived, the parent sees the magazine in
        # whatever digest follows. Operational sections (Today / Coming up /
        # Looking ahead) ALWAYS render below the magazine — the recap and
        # the calendar are complementary surfaces, not competing ones.
        class_life = parsed_data.get('class_life') or []
        if not class_life:
            try:
                # Lookback window for the weekly recap. Widened 3 -> 7 (2026-06-05,
                # founder): a 3-day window meant a newsletter from earlier in the
                # week silently dropped out of later digests (Samantha's Field Days
                # recap vanished). A full week ensures the recap reliably surfaces
                # at least once. (If it reads as repetitive across the week, the next
                # tuning is to stamp "last shown" per narrative and show it once.)
                hist = self.db.get_class_life_for_week(self.user_id, days=7)
                class_life = hist or []
            except Exception as e:
                print(f"[recap] class_life history hydration failed: {e}")
                class_life = []
        media_links = parsed_data.get('media_links') or []
        magazine_headline = parsed_data.get('recap_magazine_headline') or ''
        recap_html = self._v2_render_recap_block(
            class_life, media_links, magazine_headline=magazine_headline,
        )
        if recap_html:
            greeting_html = ''
            narrative_html = ''
            top_block_html = recap_html
        else:
            # Daily hero — brand signature pattern: coral lead + italic
            # blue closer. Replaces the previous static "Good morning, X"
            # greeting with a content-led hero that adapts to today's
            # workload (single specific item / count / quiet day).
            #
            # v3: pass state name so empty states render their own
            # state-specific copy ("Today's clear. Here's what's coming.")
            # instead of falling through the priority ladder. Populated
            # states pass through to existing logic unchanged.
            v3_state_for_hero = (
                getattr(self, '_v2_digest_state', None)
                if v3_active else None
            )
            coral_part, closer_part = self._v2_compose_daily_headline(
                schedule_changes, actions, this_week,
                state=v3_state_for_hero,
                parsed_data=parsed_data,
                coming_up=coming_up,
            )
            if coral_part:
                coral_with_period = _esc(coral_part) + '.'
                closer_html = (
                    f' <em style="font-style:italic;font-weight:400;color:#4A7AE5;">{_esc(closer_part)}</em>'
                ) if closer_part else ''
                greeting_html = (
                    f'<h1 class="dn-headline" style="font-family:\'Fraunces\',Georgia,serif;'
                    f'font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;'
                    f'margin:0 0 14px 0;letter-spacing:-0.5px;">'
                    f'{coral_with_period}{closer_html}</h1>'
                )
            else:
                greeting_html = ''
            narrative_html = self._v2_narrative_html(
                parsed_data, schedule_changes, actions, this_week, coming_up,
                state=v3_state_for_hero,
            )
            top_block_html = ''

            # Sunday subtle layer — override the hero with forward-
            # looking framing while keeping the warm parser-generated
            # narrative below. The four canned narrative phrases that
            # used to render here ("Here's the week ahead.", etc.) were
            # generic and undercut the brand voice; the warm summary
            # from claude_parser is the more on-brand body copy.
            if getattr(self, '_is_sunday_send', False):
                _first = self._v2_first_name() or 'there'
                greeting_html = (
                    f'<h1 class="dn-headline" style="font-family:\'Fraunces\',Georgia,serif;'
                    f'font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;'
                    f'margin:0 0 14px 0;letter-spacing:-0.5px;">'
                    f'The week '
                    f'<em style="font-style:italic;font-weight:400;color:#4A7AE5;">'
                    f'ahead, {_esc(_first)}.</em></h1>'
                )

        # FOUR-SET CONTRACT: capture the HERO headline surface. The hero string
        # is composed inline here (an f-string, unlike narrative/preheader which
        # have their own helper), so this is the one place to stash it. We record
        # the raw TEXT (tags stripped, entities unescaped) for the (d) grounding
        # check and the exact greeting_html for a clean enforce swap. Recap sends
        # (greeting_html == '') carry no hero surface — their headline lives in
        # top_block_html and is grounded by construction. Output-neutral; fail-open.
        self._contract_hero_html = greeting_html or ''
        try:
            if greeting_html:
                _hero_txt = html.unescape(
                    ' '.join(re.sub(r'<[^>]+>', ' ', greeting_html).split()))
                _led = getattr(self, '_assembly_ledger', None)
                if _led is not None and _hero_txt:
                    _led['surfaces']['hero'] = _hero_txt
        except Exception:
            pass

        # In-digest survey card: 'Do you receive a weekly recap email
        # from your kid's school?' Renders at the very top of the digest
        # body (above hero/recap) for users who haven't answered or
        # dismissed. Suppressed forever once they do either.
        survey_card_html = self._render_survey_card()

        # ONE-SHOT APOLOGY (May 3, 2026 only). Renders only on tonight's
        # Sunday send for users who actually received the retired 6 PM
        # Week Ahead duplicate. Skip-listed accounts (whose 6 PM 429'd
        # and never delivered) get a clean send. Auto-deactivates.
        apology_html_v2 = ''
        try:
            APOLOGY_SKIP_EMAILS = {
                'alixgrosbard@gmail.com',
                'anne.s.bruder@gmail.com',
                'nehaleelaruch@gmail.com',
            }
            if (getattr(self, '_is_sunday_send', False)
                    and self.user_id and self.db):
                _u = self.db.get_user(self.user_id) or {}
                _email = (_u.get('email') or '').strip().lower()
                try:
                    import pytz as _pytz
                    _tz = _pytz.timezone(_u.get('timezone') or 'America/New_York')
                except Exception:
                    import pytz as _pytz
                    _tz = _pytz.timezone('America/New_York')
                _now_user = datetime.now(_tz)
                if (_now_user.strftime('%Y-%m-%d') == '2026-05-03'
                        and _email not in APOLOGY_SKIP_EMAILS):
                    settings_url = f'{self.base_url.rstrip("/")}/settings'
                    apology_html_v2 = (
                        f'<div style="margin:0 0 24px 0;background:#FFFFFF;'
                        f'border:1px solid #E4DCD0;border-left:3px solid #E8726A;'
                        f'border-radius:0 12px 12px 0;padding:14px 18px;">'
                        f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
                        f'font-weight:800;color:#E8726A;letter-spacing:2px;'
                        f'text-transform:uppercase;margin:0 0 6px 0;">A quick apology</div>'
                        f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:14px;'
                        f'line-height:1.55;color:#2A2A33;margin:0;">'
                        f'You may have received an extra email from us earlier today. '
                        f'That was a mistake on our end. Your briefings will arrive at '
                        f'the time you scheduled going forward. You can change your delivery '
                        f'time anytime in your '
                        f'<a href="{settings_url}" style="color:#4A7AE5;font-weight:700;'
                        f'text-decoration:none;">settings</a>.</p></div>'
                    )
        except Exception as e:
            print(f"[v2 apology] render failed (non-fatal): {e}")

        # Phase 1 classification overhaul — announcement banner (May 9-11
        # 2026 only). Tells users about the Dismiss + Edit affordances now
        # that classification is more inclusive, so they have a clear path
        # to prune false positives and correct kid attribution. Auto-expires
        # after May 11 — the conditional returns empty string everywhere
        # outside the window. Five calendar days gives daily users about
        # 5 exposures and weekday-only users about 3. Same render-slot
        # pattern as the May 3 apology block. Visually: cream-deep
        # background sitting one tone darker than the page, soft coral
        # left rule, "WHAT'S NEW" eyebrow, Fraunces body. Bolded
        # "Dismiss" and "Edit" so the eye lands on the affordance names
        # that match the per-row labels.
        # Onboarding tip banner. Trigger ladder, top-down (first match wins):
        #   1. Has ever clicked Edit             -> hide forever (habit formed)
        #   2. Age < 3 days                      -> default copy
        #   3. Age < 4 days                      -> Edit-only if Dismiss clicked, else default
        #   4. Age < 7 days                      -> hide (rest period)
        #   5. Age >= 7 days, never clicked Edit -> Edit-only if Dismiss clicked, else default
        # users.created_at is UTC (SQLite CURRENT_TIMESTAMP).
        onboarding_tip_html = ''
        try:
            if self.user_id and self.db:
                _user = self.db.get_user(self.user_id) or {}
                _created_at = _user.get('created_at')
                _age_days = None
                if _created_at:
                    try:
                        _created_dt = datetime.strptime(
                            str(_created_at)[:19], '%Y-%m-%d %H:%M:%S'
                        )
                        _age_days = (
                            datetime.utcnow() - _created_dt
                        ).total_seconds() / 86400.0
                    except Exception:
                        _age_days = None

                _clicks = self.db.get_affordance_click_counts(self.user_id) or {}
                _has_edited = (_clicks.get('edit') or 0) > 0

                # First-3-days-only rule (see _onboarding_tip_active). After
                # day 3 (or once the user has used Edit) the tip is gone.
                _body_html = ''
                if self._onboarding_tip_active(_age_days, _has_edited):
                    _body_html = (
                        f'Wrong kid or wrong date/time? Tap '
                        f'<strong style="font-weight:600;color:#1A1A1F;">Edit</strong>. '
                        f'Not relevant? Tap '
                        f'<strong style="font-weight:600;color:#1A1A1F;">Dismiss</strong>. '
                        f'DailyNest will learn and improve.'
                    )

                if _body_html:
                    # New design (May 13): coral 16px Fraunces headline
                    # "Make DailyNest smarter." replaces the TIP eyebrow.
                    # Same chrome (white bg, coral left rule, asymmetric
                    # radius) as the Share the Load callout below.
                    # Bottom margin 24px -> 16px because this banner is
                    # now adjacent to share_load_html (when present),
                    # both grouped under a TIPS section label.
                    onboarding_tip_html = (
                        f'<div style="margin:0 0 16px 0;background:#FFFFFF;'
                        f'border:1px solid #E4DCD0;border-left:3px solid #E8726A;'
                        f'border-radius:0 12px 12px 0;padding:16px 20px;">'
                        f'<div style="font-family:\'Fraunces\',Georgia,serif;'
                        f'font-weight:500;font-size:16px;line-height:1.3;'
                        f'color:#E8726A;margin:0 0 6px 0;">Make DailyNest smarter.</div>'
                        f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:14px;'
                        f'line-height:1.55;color:#2A2A33;margin:0;">'
                        f'{_body_html}'
                        f'</p></div>'
                    )
        except Exception as e:
            print(f"[v2 onboarding tip banner] render failed (non-fatal): {e}")

        # Compute share_load_html here (moved up from inside the On
        # Deck sections list) so it can be grouped with the onboarding
        # tip banner under a shared TIPS section label at the very top
        # of the digest body. Same gates as before — 3-day age + zero
        # recipients + 14-day dismiss silence.
        share_load_html = ''
        try:
            if not self._v2_has_recipient_co_parent():
                share_load_html = self._v2_render_share_load_top_callout()
        except Exception as e:
            print(f"[v2 tips block] share-load callout failed: {e}")

        # Zero-kids callout — nudge parents who never registered a child to
        # add them (every future digest gets sharper). Self-gating: empty
        # once they have a kid, or while snoozed via the 14-day dismiss.
        add_kids_html = ''
        try:
            add_kids_html = self._v2_render_add_kids_top_callout()
        except Exception as e:
            print(f"[v2 tips block] add-kids callout failed: {e}")

        # 'Add your camps' callout — for households WITH kids but no camp logged.
        # Self-gating: empty once any kid has a camp/program, or while snoozed.
        camp_html = ''
        try:
            camp_html = self._v2_render_camp_top_callout()
        except Exception as e:
            print(f"[v2 tips block] camp callout failed: {e}")

        # Assemble the TIPS block. Renders ONLY when at least one banner
        # has content. Order: Make DailyNest smarter (tip), Add your kids,
        # then Share the load. TIPS section label is blue Nunito 12px 800
        # uppercase letter-spacing 2.4px — differentiates from the coral
        # accent inside each banner.
        tips_block_html = ''
        if onboarding_tip_html or add_kids_html or camp_html or share_load_html:
            tips_block_html = (
                f'<div style="margin:0 0 14px 0;font-family:Nunito,sans-serif;'
                f'font-size:12px;font-weight:800;color:#4A7AE5;'
                f'letter-spacing:2.4px;text-transform:uppercase;">Tips</div>\n'
                f'{onboarding_tip_html}\n'
                f'{add_kids_html}\n'
                f'{camp_html}\n'
                f'{share_load_html}\n'
            )

        # Above-the-fold conditional blocks
        new_names_html = self._v2_render_new_names_block(parsed_data)
        notable_announcements_html = self._v2_render_notable_announcements_block(
            parsed_data.get('notable_announcements') or []
        )
        schedule_changes_html = self._v2_render_schedule_changes_block(schedule_changes)

        # Memory hook footer (per-kid timeline links)
        memory_hook_html = self._v2_render_memory_hook_footer(this_week, coming_up)

        # LUP activation footer — fires ONCE per pattern, ever, on the
        # next digest after Candidate→Active promotion. Allowlist-gated.
        # Returns empty string for non-allowlisted users + when no
        # patterns are pending. See Phase D.4.
        activation_footer_html = self._lup_render_activation_footer()

        # The magazine recap (when present) renders inline above the
        # operational sections, not in place of them. Saturday-only
        # extras (first-recap banner, closing paragraph, kid-name
        # subject ladder) were retired with the day-of-week gate —
        # the magazine is now a content-triggered block, not its own
        # email mode. Variables kept as empty strings so downstream
        # template f-strings still resolve cleanly.
        sat_first_banner_html = ''
        sat_closing_html = ''

        # Preheader: prefer the schedule change or first today-action;
        # fall back to the narrative summary. Saturday recap uses the
        # closing paragraph (or a calm default) since there's no schedule
        # change to lean on.
        # HIDE_AUTHORITY_ENABLED (default OFF): the preheader leads from the
        # SURVIVOR set — the today-actions whose row actually rendered into the
        # body — never a raw pre-filter action, so an item the body filters
        # (LUP / render-sanity / hide-screen) removed can't headline the email.
        # Flag OFF: _ph_today_actions is the raw list, byte-identical to today.
        # Fail-open. If the survivor tracker was never populated (a subject/
        # preheader built without a prior op-row render), fall back to raw.
        _ph_today_actions = today_actions
        try:
            if (_hide_authority_enabled()
                    and getattr(self, '_v2_rendered_op_items', None) is not None):
                _ph_today_actions = self._v2_rendered_today_actions(today_str)
        except Exception as _hae:
            print(f"[hide-authority] preheader survivor filter skipped "
                  f"(non-fatal): {_hae}")
            _ph_today_actions = today_actions

        # FIX 2a/2c (2026-07-08): the preheader is the inbox-preview snippet.
        # It must never trail off with an ellipsis or a dangling connector, and
        # the AI-summary list must not clip an item mid-phrase (a real digest
        # shipped "Complete Jack's Over the Counter, Contact Ramapo..."). Use
        # preheader_clean instead of truncate_at_word: it fits the budget at a
        # word boundary with NO ellipsis, drops a dangling tail word, and
        # retreats to the last WHOLE clause rather than surface a half-named
        # item. A pick/complete-only change, so no flag — it can only improve.
        preheader = ''
        if is_sat_recap:
            cached_closing = getattr(self, '_saturday_closing_cache', '') or ''
            preheader = preheader_clean(cached_closing, 120) or "This week, kept."
        elif schedule_changes:
            preheader = preheader_clean((schedule_changes[0].get('change') or ''), 120)
        elif _ph_today_actions:
            _ph_task = (_ph_today_actions[0].get('task') or '')
            # RSVP-promotion parity (2026-06-12): the row renderer leads
            # with the party itself via rsvp_promoted_party_title; the
            # preheader must lead with the SAME party phrase, not the raw
            # imperative nag ("RSVP for Daniel's 4th Birthday Party if you
            # haven't done so yet"). Same helper, fail-open.
            try:
                import logistics_grouping as _lg_ph
                _ph_task = (_lg_ph.rsvp_promoted_party_title(_ph_task)
                            or _ph_task)
            except Exception as _ph_e:
                print(f"[v2 preheader rsvp-promote] skipped (non-fatal): {_ph_e}")
            preheader = preheader_clean(_ph_task, 120)
        elif parsed_data.get('summary'):
            _ph_summary = parsed_data.get('summary') or ''
            try:
                if (_quiet_summary_coherence_enabled()
                        and _digest_is_empty(parsed_data)):
                    _ph_summary = QUIET_SUMMARY_LINE
            except Exception as _qs_e:
                print(f"[quiet-summary] preheader guard skipped "
                      f"(non-fatal): {_qs_e}")
            if _summary_truncation_guard_enabled():
                try:
                    _ph_clean = _drop_trailing_incomplete_sentence(_ph_summary)
                    if _ph_clean:
                        _ph_summary = _ph_clean
                except Exception:
                    pass
            preheader = preheader_clean(_ph_summary, 120)
        else:
            preheader = self._v2_greeting()

        # SUBJECT_VOICE (2026-07-06). Compute the assistant-voice subject HERE —
        # the operational survivor set (_v2_rendered_op_items) is fully
        # populated at this point (every section rendered above) but before the
        # dash chokepoint, so the candidates are the true body-truth rows.
        # Cache the result for _generate_subject_v2 (so subject + preheader
        # never disagree) and, when a voice subject is used, replace the
        # preheader with its "Also: ..." companion. Cohort + kill switch only;
        # non-cohort = untouched. Fully fail-open: any error leaves the existing
        # subject lever + preheader exactly as they are.
        try:
            if (getattr(self, '_render_variant', 'prod') != 'old'
                    and _subject_voice_enabled(self._cached_user_email or '')):
                _voice_subj, _voice_pre = self._v2_compose_voice(parsed_data)
                self._v2_voice_subject = _voice_subj
                self._v2_voice_preheader = _voice_pre
                self._v2_voice_computed = True
                if _voice_subj and _voice_pre:
                    preheader = preheader_clean(_voice_pre, 120) or preheader
        except Exception as _voice_e:
            print(f"[subject-voice] preheader-step compose skipped "
                  f"(non-fatal): {_voice_e}")

        # FOUR-SET CONTRACT: record the final preheader surface (the string the
        # inbox preview shows). Output-neutral; read only by the contract check.
        try:
            _led = getattr(self, '_assembly_ledger', None)
            if _led is not None and preheader:
                _led['surfaces']['preheader'] = preheader
        except Exception:
            pass

        html_out = (
            '<!doctype html>\n<html lang="en"><head>\n'
            '<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<meta name="x-apple-disable-message-reformatting"><meta name="color-scheme" content="light only">\n'
            '<meta name="supported-color-schemes" content="light only">\n'
            '<title>DailyNest</title>\n'
            '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
            '<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;0,700;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">\n'
            '<style>\n'
            '  body, table, td, a { -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }\n'
            '  table, td { mso-table-lspace: 0pt; mso-table-rspace: 0pt; }\n'
            '  body { margin: 0 !important; padding: 0 !important; width: 100% !important; }\n'
            '  @media only screen and (max-width: 600px) {\n'
            '    .dn-container { width: 100% !important; }\n'
            '    .dn-pad { padding-left: 24px !important; padding-right: 24px !important; }\n'
            '    .dn-headline { font-size: 24px !important; }\n'
            '  }\n'
            # NOTE: event/action row layout used to rely on a
            # @media (max-width:480px) rule that flipped <td> display
            # from inline-table to block to stack a 2-column desktop
            # layout into 1-column on mobile. Gmail iOS does NOT
            # reliably honor display:none/block on <td>, so the rule
            # never fired in production iOS Gmail and rows rendered
            # squished. Removed in favor of a single-column-always
            # layout that works identically on all clients (see
            # _v2_render_event_row + _v2_render_action_row). No event
            # row classes need responsive flipping anymore.\n
            '</style></head>\n'
            '<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,\'Segoe UI\',Helvetica,Arial,sans-serif;">\n'
            f'<div style="display:none;overflow:hidden;line-height:1;max-height:0;max-width:0;opacity:0;font-size:1px;color:#FDF8F3;">{_esc(preheader)}&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</div>\n'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;"><tr><td align="center" style="padding:40px 16px;">\n'
            '<table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">\n'
            '<tr><td class="dn-pad" style="padding:0 28px;">\n'
            # Brand-kit Default horizontal lockup (logo-horizontal.svg).
            # See static/brand/BRAND.md — labeled "Default. Web, email,
            # nav bars." Width sized to 168px (~aspect 3.8:1 = 44px tall).
            # SVG renders cleanly in Gmail, Apple Mail, and most modern
            # email clients. Alt text falls back gracefully on Outlook
            # desktop where SVG isn't supported.
            '<div style="margin:0 0 36px 0;line-height:0;">\n'
            '  <img src="https://dailynest.io/static/brand/logo-horizontal.svg" '
            'alt="DailyNest" width="168" height="44" '
            'style="display:block;width:168px;height:auto;max-width:168px;" />\n'
            '</div>\n'
            f'<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#8a8a94;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 16px 0;">{date_label}</div>\n'
            f'{apology_html_v2}\n'
            f'{tips_block_html}\n'
            f'{survey_card_html}\n'
            f'{sat_first_banner_html}\n'
            f'{top_block_html}\n'
            f'{greeting_html}\n'
            f'{narrative_html}\n'
            f'{new_names_html}\n'
            f'{notable_announcements_html}\n'
            f'{schedule_changes_html}\n'
            # Pre-sections divider only renders when there ARE operational
            # sections to introduce. Saturday recap suppresses it (sections
            # are stripped) so we don't get a stray rule under the magazine.
            + ('<div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 0;">&nbsp;</div>\n' if sections_html else '') +
            f'{sections_html}\n'
            f'{sat_closing_html}\n'
            f'{memory_hook_html}\n'
            f'{activation_footer_html}\n'
            '<div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:40px 0 22px;">&nbsp;</div>\n'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">\n'
            '  <tr><td style="font-family:Nunito,sans-serif;font-size:13px;font-weight:600;color:#4A7AE5;line-height:1.5;">\n'
            f'    <a href="{self.base_url}/dashboard" style="color:#4A7AE5;text-decoration:none;">Open Dashboard</a>\n'
            '    <span style="color:#8a8a94;font-weight:400;">&nbsp; &middot; &nbsp;</span>\n'
            f'    <a href="{self.base_url}/settings" style="color:#4A7AE5;text-decoration:none;">Digest Settings</a></td></tr>\n'
            # Brand-promise footer: instructional first line + brand-
            # signature second line. The first line tells first-time
            # users where to find Edit and what it does (matches the
            # row affordance label exactly so there's no vocabulary
            # mismatch). The second line is the moat copy in the same
            # ink + italic blue treatment as the marketing pages and
            # the Edit page subtitle. One brand voice across surfaces.
            #
            # Reframed 2026-05-06 from "Fix anything DailyNest got wrong"
            # to drop the apologetic framing — most routing imperfections
            # are about ambiguous emails, not parser errors.
            '  <tr><td style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;font-weight:400;color:#1a1a1f;padding-top:24px;line-height:1.45;letter-spacing:-0.1px;">\n'
            '    Tap <strong style="font-weight:600;">Edit</strong> on any event or task to change the kid or date.</td></tr>\n'
            '  <tr><td style="font-family:\'Fraunces\',Georgia,serif;font-size:22px;font-weight:400;font-style:italic;color:#4A7AE5;padding-top:8px;line-height:1.3;letter-spacing:-0.2px;">\n'
            '    We’ll learn from it.</td></tr>\n'
            # Reply-to-us feedback line (founder ask 2026-06-01) for anything
            # Edit can't fix — a missing item, a wrong day, general feedback.
            # Replies route to the Reply-To set in email_service (hi@dailynest.io).
            # Muted Nunito so it sits with the utility footer, not competing with
            # the Fraunces brand line above.
            '  <tr><td style="font-family:Nunito,sans-serif;font-size:12px;font-weight:600;color:#8a8a94;padding-top:18px;line-height:1.5;">\n'
            '    See something wrong? Just reply to this email and let us know.</td></tr>\n'
            # Unsubscribe sits on its own quieter line below the primary
            # footer links — smaller, mute color — so it never wraps
            # awkwardly off the end of "Open Dashboard · Settings ·" on
            # mobile. (List-Unsubscribe header still works for Gmail's
            # native unsubscribe button; this link is the in-body
            # backup for clients that don't surface the header button.)
            '  <tr><td style="font-family:Nunito,sans-serif;font-size:11px;font-weight:600;color:#8a8a94;padding-top:14px;letter-spacing:0.3px;">\n'
            f'    <a href="{self.base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a></td></tr>\n'
            '  <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;padding-top:10px;">\n'
            '    <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a></td></tr>\n'
            '</table>\n'
            '</td></tr></table></td></tr></table>\n'
            '</body></html>'
        )

        # FINAL never-clip enforcement (QA defect 5): the budget is checked
        # against the bytes that actually ship — and because this runs at the
        # end of EVERY render, a per-recipient re-render is enforced too.
        # The 'old' A/B baseline keeps the legacy clip-prone behavior visible.
        try:
            if getattr(self, '_render_variant', 'prod') != 'old':
                html_out = self._v2_enforce_final_byte_budget(
                    html_out, _la_row_sink,
                    tw_rows=_tw_row_sink, gs_rows=_gs_row_sink)
                # Tier 4 (2026-06-12): when tiers 1-3 couldn't get a
                # near-term whale under budget (today+tomorrow alone over
                # 95KB — the held-three shape), re-render ONCE in compact
                # mode instead of shipping oversized. One extra pass,
                # recursion-guarded by the compact flag.
                html_out = self._v2_compact_rerender_if_needed(
                    html_out, parsed_data, email_count)
                # Tier 5 (2026-06-13): when compact STILL ships past Gmail's
                # clip (the jessanfang near-term whale — ~30 today/tomorrow
                # rows whose 5-link affordance cluster floors compact at
                # ~3KB/row), HARD-FIT re-renders once with the inline
                # affordance cluster stripped (keep See email per row) and,
                # if still over, collapses far-future rows under a signpost.
                # Guarantees the digest fits Gmail, content-preserving.
                html_out = self._v2_hard_fit_rerender_if_needed(
                    html_out, parsed_data, email_count)
        except Exception as _fbb_e:
            print(f"[v2 final byte budget] skipped (non-fatal): {_fbb_e}")
        # COUNT-ACCURACY: derive the body-true operational row count NOW —
        # after every fold AND every byte-budget trim/re-render have settled,
        # but BEFORE the dash chokepoint mutates text nodes (so the recorded
        # row strings still match html_out byte-for-byte). A compact / hard-fit
        # re-render replaces html_out with its inner render AND overwrites
        # self._v2_rendered_op_rows with that render's rows (the inner
        # _generate_html_v2 reset them), so counting survivors of the CURRENT
        # rows in the CURRENT html_out is correct in the no-rerender and the
        # rerender cases alike. A row trimmed by the byte budget is absent from
        # html_out and is correctly NOT counted. Fail-open: any error leaves
        # _available False so the subject simply drops the count.
        # Recorded rows are DEDUPED before the survivor scan: the assembler
        # renders some sections more than once across exploratory branches
        # (e.g. a v3 path vs the legacy fallback), so the same row HTML can be
        # recorded several times though it appears in the FINAL html exactly
        # once. We count DISTINCT row strings that survive into html_out — the
        # true number of rows the reader sees. (Each distinct row string is
        # unique enough — kid pill + title + time + signed affordances — that
        # two genuinely different items never collide.)
        try:
            _rows = getattr(self, '_v2_rendered_op_rows', None) or []
            _final = html_out or ''
            _seen = set()
            _count = 0
            for r in _rows:
                if not r or r in _seen:
                    continue
                _seen.add(r)
                if r in _final:
                    _count += 1
            self._v2_rendered_op_row_count = _count
            self._v2_rendered_count_available = True
        except Exception as _rc_e:
            self._v2_rendered_count_available = False
            print(f"[v2 rendered-count] skipped (non-fatal): {_rc_e}")
        # House-rule dash chokepoint (2026-06-12): no em-dash may reach
        # customer-visible copy from ANY block. Text nodes only — tags,
        # hrefs and signed links are untouched. Runs LAST so the byte-budget
        # row matching above operated on unmodified row strings.
        try:
            html_out = _soften_dashes_in_text_nodes(html_out)
        except Exception as _sd_e:
            print(f"[v2 dash chokepoint] skipped (non-fatal): {_sd_e}")
        return html_out
