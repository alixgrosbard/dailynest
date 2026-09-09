"""Small, unrelated-to-each-other utility pieces shared between the 2.0
digest pipeline (oneshot_digest.py, digest_sender.py) and the legacy 1.0
pipeline (claude_parser.py, smart_scanner.py).

Pure code-movement, no behavior change. Each piece below was extracted
verbatim from its original home in claude_parser.py / smart_scanner.py so
that 2.0 no longer has to import those 12,000+ / 3,000+ line files just to
reach a small, genuinely-shared utility. claude_parser.py and
smart_scanner.py import these symbols BACK (same names) so their own
internal callers -- staticmethods/classmethods on ClaudeParser and
SmartScanner that other code calls by that path -- keep working unchanged,
and there is exactly one source of truth for each piece. See each piece's
comment for where it used to live.
"""
import re


# ---------------------------------------------------------------------------
# 1. Grade-veto flag reader.
# Originally claude_parser.py:_grade_level_attribution_veto_enabled (a
# module-level function there already). Read by claude_parser.py (via a
# re-import) and by oneshot_digest.py:_apply_oneshot_attribution_fixes.
# ---------------------------------------------------------------------------

def _grade_level_attribution_veto_enabled() -> bool:
    """Default-OFF flag (GRADE_LEVEL_ATTRIBUTION_VETO). On = a post-extraction
    pass reattributes an item whose content names a program LEVEL (3K / 4K / UPK
    / Pre-K / Kindergarten / 'Nth grade') to the ONE registered kid of that level
    when the currently-tagged kid's grade CONTRADICTS the level AND the tagged
    kid's name is absent from the SOURCE email (invented personalization).
    Anchor: jpkafenbaum's "3K registration" items tagged to non-3K-age siblings
    (Spencer/Mason) when they belong to Julian, the only 3K-age kid. Wrong-kid is
    the cardinal sin so this ships dark and only ever routes to the SINGLE
    unambiguous kid of the named level. Read at call time so a Render env flip
    takes effect on the next parse with no redeploy. OFF = byte-identical to
    today."""
    from user_config import env_flag
    return env_flag('GRADE_LEVEL_ATTRIBUTION_VETO', default_on=False)


# ---------------------------------------------------------------------------
# 2. Theme-day occasion regex.
# Originally claude_parser.py:_THEME_OCCASION_RE (a module-level constant
# there already). Read by claude_parser.py:synthesize_theme_events (via a
# re-import) and by digest_sender.py's linked-attach nesting pass.
# ---------------------------------------------------------------------------

# Camp/school theme-day occasions. CONTENT-keyed on purpose: every prior fix
# for this class keyed on the CAMP'S sender (camp folds, camp-prep subject),
# so the same instruction arriving via a teacher-messaging app (Remini,
# ClassDojo) was invisible to all of them -- the founder's 2026-07-18 anchor.
_THEME_OCCASION_RE = re.compile(
    r'\b('
    r'tie[\s-]?dye(?:ing)?|spirit\s+day|wacky|crazy\s+(?:hair|hat|sock)|pajama|pj\b|'
    r'twin\s+day|colou?r\s+war|costume|dress[\s-]?up|super\s*hero|jersey\s+day|'
    r'beach\s+day|neon|hawaiian|camouflage|camp\s+olympics|olympics|'
    r'green\s*[\s-]out|team\s+colou?r|favou?rite\s+team|field\s+day'
    r')\b', re.I)


# ---------------------------------------------------------------------------
# 3. Gmail scan-query builder (Social-tab school/invite carve-out).
# Originally smart_scanner.py SmartScanner._INVITE_FETCH_DOMAINS /
# _SCHOOL_SOCIAL_FETCH_DOMAINS / _social_fetch_carveout_domains /
# _build_scan_query (classmethods + class-attribute tuples there). Read by
# smart_scanner.py (via a re-import, kept as classmethods so
# `SmartScanner._build_scan_query(...)` and `self._build_scan_query(...)`
# keep working) and by oneshot_digest.py:_fetch_window_emails, which reuses
# the scanner's query so the 2.0 fetch window matches the 1.0 pipeline's.
# ---------------------------------------------------------------------------

# Invite platforms Gmail tends to file under the Social tab. Carved OUT of
# the -category:social exclusion so a kids'-party invite is still fetched
# (audit Finding #5: Evite/Paperless Post/etc. were dropped at the query).
_INVITE_FETCH_DOMAINS = (
    'paperlesspost.com', 'evite.com', 'partiful.com', 'punchbowl.com',
    'greenvelope.com', 'rsvpify.com',
)

# School-community / class-communication platforms Gmail also files under
# Social (they look like social-network notifications to Gmail's classifier:
# "Ms. Rivera posted...", "You have a new message in Band"). September is
# exactly when parents get onboarded onto these, so their welcome/class-list
# mail was fetched by NOTHING -- no capture_log row, invisible to every net
# (September audit, "Social-category exclusion" pair). Carved OUT so the
# cascade + AI can filter them instead of the query silently dropping them.
# We do NOT drop -category:social wholesale: retail Social-tab volume would
# swamp the AI tier. Kept consistent with the school-platform domains the
# cascade already recognizes (sender_utils.ACTIVITY_PLATFORM_DOMAINS +
# the school-comm platforms in _keyword_pre_filter); plus a few that are
# Social-filed but weren't in those lists (band.us, classtag, talkingpoints,
# parentsquare, konstella, bloomz). from: matches subdomains in Gmail search.
_SCHOOL_SOCIAL_FETCH_DOMAINS = (
    'parentsquare.com', 'classdojo.com', 'classtag.com',
    'talkingpoints.org', 'band.us', 'remind.com', 'seesaw.me',
    'konstella.com', 'bloomz.net', 'brightwheel.com', 'membershiptoolkit.com',
)


def _social_fetch_carveout_domains() -> tuple:
    """The full set of domains carved out of the -category:social exclusion:
    party-invite platforms + school-community platforms. Deduped, stable
    order. Kept as its own function so the visibility count query and the
    fetch query stay in lockstep."""
    seen = []
    for d in (*_INVITE_FETCH_DOMAINS, *_SCHOOL_SOCIAL_FETCH_DOMAINS):
        if d not in seen:
            seen.append(d)
    return tuple(seen)


def _build_scan_query(after_timestamp) -> str:
    """Gmail query: in-window AND (not Social OR from a carved-out platform).
    Keeps Social-tab social-media noise out while still fetching party
    invites AND school-community-platform mail Gmail filed under Social."""
    carve_from = ' OR '.join(
        f'from:{d}' for d in _social_fetch_carveout_domains())
    return f"after:{after_timestamp} (-category:social OR {carve_from})"


# ---------------------------------------------------------------------------
# 4. Quoted-reply stripper.
# Originally claude_parser.py ClaudeParser._quote_strip_date_guard_enabled /
# _has_date_signal / _REPLY_MARKERS / _quoted_block_decision /
# _strip_quoted_reply (staticmethods + a class-level constant there). Read
# by claude_parser.py (via a re-import, kept as staticmethods so
# `ClaudeParser._strip_quoted_reply(...)`, `self._quote_strip_date_guard_enabled()`
# etc. keep working) and by oneshot_digest.py:_strip_quoted_tail, which
# prefers this battle-tested stripper over its own local fallback regex.
# ---------------------------------------------------------------------------

def _quote_strip_date_guard_enabled() -> bool:
    """QUOTE_STRIP_DATE_GUARD, default OFF, read at CALL TIME (house idiom,
    same as forward_in.forward_in_enabled). When ON, _strip_quoted_reply keeps
    the quoted block for a reply/thread whose TOP (new) text carries no date
    signal but whose quoted tail does -- so real trip dates that live only in
    the quoted school email (the "Re: Central Park Chaperones" miss class, and
    the >-quoted forwarded-newsletter class that defeats forward-in) reach the
    prompt. OFF = byte-identical to the historical strip."""
    import os
    v = (os.environ.get('QUOTE_STRIP_DATE_GUARD') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _has_date_signal(text: str) -> bool:
    """Light date-presence probe reused for the quote-strip guard. Consistent
    with date_resolver's ladder patterns (month-name / numeric m-d / ISO), so
    the guard and the resolver agree on what a 'date' is. Deliberately does NOT
    count a bare weekday word alone (too weak on its own -- 'see you Friday' in
    a chatty top line would defeat the guard); it counts an explicit calendar
    date. Fail-open: any error -> False (guard stays inert, historical strip
    behavior)."""
    try:
        if not text or not text.strip():
            return False
        import date_resolver as _drx
        for rx in (_drx._ISO_RE, _drx._MD_NUM_RE, _drx._MD_NAME_RE):
            if rx.search(text):
                return True
        return False
    except Exception:
        return False


# Reply-attribution markers: the boundary between a message's NEW top content
# and the quoted reply-history below it. Module-level so the strip + the
# provenance detector share one definition.
_REPLY_MARKERS = (
    re.compile(r'(?im)^[ \t]*On\b.{1,200}?\bwrote:[ \t]*$'),
    re.compile(r'(?im)^[ \t]*-{2,}[ \t]*Original Message[ \t]*-{2,}'),
)


def _quoted_block_decision(body: str):
    """Single source of truth for the quote-strip guard. Returns
    (kept, quoted_portion, retained_top):
      kept           True when the guard KEEPS the quoted block (flag ON,
                     dateless top, dated quote); False otherwise.
      quoted_portion the discarded reply-history + trailing '>' block, with the
                     attribution marker line removed (the QUOTED CONTENT only) --
                     used by containment to check for a kid name in the quote.
      retained_top   the top (new) content that a normal strip would keep.
    Deterministic; the caller owns fail-open. When the flag is OFF, kept is
    always False so behavior is byte-identical to the historical strip."""
    cut = len(body)
    for rx in _REPLY_MARKERS:
        m = rx.search(body)
        if m and m.start() < cut:
            cut = m.start()
    s = body[:cut]
    lines = s.split('\n')
    while lines and not lines[-1].strip():          # trailing blanks
        lines.pop()
    quoted = []
    while lines and lines[-1].lstrip().startswith('>'):  # trailing quote block
        quoted.append(lines.pop())
    retained = '\n'.join(lines)

    # The discarded/quoted portion, with the attribution MARKER line
    # ("On Jun 1, 2026 ... wrote:") removed -- that header always carries a
    # date, so leaving it in would fire the guard on dateless quotes and would
    # pollute the kid-name check with the replier's own attribution line.
    discarded = body[cut:] + '\n' + '\n'.join(quoted)
    for rx in _REPLY_MARKERS:
        discarded = rx.sub(' ', discarded)

    kept = False
    if _quote_strip_date_guard_enabled():
        if not _has_date_signal(retained) \
                and _has_date_signal(discarded):
            kept = True
    return kept, discarded, retained


def _strip_quoted_reply(body: str) -> str:
    """Cut quoted REPLY history so only a message's NEW content is parsed.

    A reply that quotes a school newsletter must not have the newsletter's
    events re-extracted and mis-attributed to the replier. (2026-06-02 bug:
    Alix replied to a Dalton newsletter Samantha had forwarded; in Samantha's
    mailbox the reply -- From: Alix -- quoted the whole newsletter, and we
    mined ~16 phantom events out of it into a mislabeled "Schoolwide at Alix
    Anfang" block.) We truncate at the first REPLY-attribution marker and
    drop a trailing run of '>'-quoted lines. We deliberately do NOT cut on
    "Forwarded message" / "Begin forwarded message:" so a parent who FORWARDS
    a school email to capture it still gets parsed. Fail-open: returns the
    input unchanged on any error or when no reply marker is present.

    QUOTE_STRIP_DATE_GUARD (default OFF): BEFORE discarding the quoted block,
    if the retained TOP portion has no date signal but the discarded portion
    does, KEEP the full body (skip the strip for this email). Fixes the miss
    class where the only real dates live in the quoted school email (reply
    threads, and >-quoted forwarded newsletters that the trailing-quote strip
    silently guts). When the top text itself carries dates, we strip exactly
    as before -- preserving the 2026-06-02 anti-phantom behavior.

    The keep-decision + the discarded (quoted) portion are computed by the
    shared helper _quoted_block_decision so the parse-time provenance marker
    (email['_kept_quoted_block'], stamped in parse_emails) never drifts from
    what this function actually did."""
    try:
        if not body:
            return body
        kept, _quoted_portion, retained = _quoted_block_decision(body)
        if kept:
            print("[quote-strip-guard] kept quoted block: top has no date "
                  "signal, quoted portion does")
            return body
        return retained
    except Exception:
        return body
