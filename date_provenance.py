"""Date provenance guard.

Enforce "never show a guessed date": an extracted event's date is only trusted
when it's actually grounded in the source email — either an explicit date appears
in the text, or a relative/weekday reference appears AND the event is close enough
to the email's own date that such a reference could resolve to it (a relative term
like "tomorrow"/"this Saturday" only reaches a few days out).

Anchor failure (2026-06-06): a Ramapo "Transportation Information" email with NO
date produced a fabricated June 22 (Lucie) / June 29 (Jack). Those dates are 18-25
days from the email date, so stray "today"/"yesterday" can't explain them — they
get stripped to undated rather than shown as guessed.

Design bias: err toward NOT stripping. When we can't reason (no email date, no
event date), return True so a legitimate date is never lost.
"""
import os
import re
from datetime import datetime

PROXIMITY_DAYS = 10

# Rollout gate: behind an env flag (DATE_PROVENANCE_ENABLED, default = allowlist
# on). COHORT step (2026-06-22): widened from founder-only to the established
# friendly cohort after the audit confirmed the skip-list + body-folding + the new
# subject-grounding fix cover every out-of-body date class. Watch the
# "[Digest] date-provenance stripped N guessed date(s) for <email>" log for any
# REAL date going undated; ramp to the fleet only if clean. A wrong strip is
# bounded — the event becomes undated (recoverable), never wrong-dated.
DATE_PROVENANCE_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
    'allisonrothbart@gmail.com',
})

_RELATIVE_TOKENS = (
    'today', 'tonight', 'tomorrow', 'yesterday',
    'this week', 'next week', 'this morning', 'this afternoon', 'this evening',
)
_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday',
             'saturday', 'sunday')


def _parse(iso):
    try:
        return datetime.strptime((iso or '')[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def user_in_date_allowlist(user_email):
    """Membership-only check against the 5-friendly cohort, ignoring the
    DATE_PROVENANCE_ENABLED fleet flag. Used by date_resolver's shadow wiring to
    scope its shadow logging to exactly the same cohort, independent of the
    incumbent guard's fleet ramp state."""
    return (user_email or '').lower().strip() in DATE_PROVENANCE_ALLOWLIST


# Public alias — date_resolver depends on this ISO-date parse (the live date
# authority must not reach into another module's private API).
parse_dt = _parse


def _explicit_date_present(d, text):
    """Does an explicit representation of date `d` appear in lowercased `text`?"""
    full = d.strftime('%B').lower()        # june
    abbr = d.strftime('%b').lower()        # jun
    day = d.day
    m, dd, y4, y2 = d.month, d.day, d.year, d.year % 100
    ordinal = r'(?:st|nd|rd|th)?'
    pats = [
        rf'\b{full}\s+0?{day}{ordinal}\b',
        rf'\b{abbr}\.?\s+0?{day}{ordinal}\b',
        rf'\b0?{day}{ordinal}\s+{full}\b',
        rf'\b0?{day}{ordinal}\s+{abbr}\.?\b',
        # numeric m/d with optional year, separators / - .
        rf'\b0?{m}[/.\-]0?{dd}(?:[/.\-](?:{y4}|{y2}))?\b',
        # iso
        rf'\b{y4}-0?{m:02d}-0?{dd:02d}\b',
        rf'\b{d.strftime("%Y-%m-%d")}\b',
    ]
    return any(re.search(p, text) for p in pats)


def states_date_explicitly(event_iso, text):
    """Does `text` spell this date out — no proximity, no weekday guess?

    Public because a second caller needs the strict half of
    date_in_source and must not reach into a private API (same reason
    `parse_dt` exists). roundup_source uses it to ask whether an
    ORIGINAL email states a date a derivative round-up claimed: a
    proximity or weekday inference is what produced the wrong date in
    the first place, so it may not be what vouches for it.

    False when there is no date or nothing to read — the caller is
    looking for positive evidence, so absence is not support.
    """
    d = _parse(event_iso)
    if d is None or not text:
        return False
    return _explicit_date_present(d, str(text).lower())


def date_in_source(event_iso, email_iso, text, proximity_days=PROXIMITY_DAYS):
    """True iff the event's date is plausibly grounded in the source email text.

    Returns True (don't strip) when there's nothing to check or we can't reason —
    legitimate dates are never lost; only clearly-fabricated dates return False.
    """
    ed = _parse(event_iso)
    if ed is None:
        return True                         # no date to validate
    t = (text or '').lower()
    if _explicit_date_present(ed, t):
        return True
    md = _parse(email_iso)
    if md is None:
        return True                         # can't gauge proximity -> don't strip
    if abs((ed - md).days) <= proximity_days:
        # A relative/weekday reference near the email date could resolve to it.
        weekday = ed.strftime('%A').lower()
        if re.search(r'\b' + weekday + r'\b', t):
            return True
        if any(tok in t for tok in _RELATIVE_TOKENS):
            return True
    return False


def provenance_enabled(user_email):
    """Gate: ON for allowlisted users (the founder), with `DATE_PROVENANCE_ENABLED`
    as an explicit kill switch. Fails closed for non-allowlisted users.

    Re-enabled 2026-06-07 (S5) on the belief that the prerequisite was built: the
    digest renders a stripped event in a visible "Date to confirm" section
    (_v2_render_undated_block). Set DATE_PROVENANCE_ENABLED=off in Render to kill
    it instantly without a deploy.

    THAT PREREQUISITE WAS ONLY HALF BUILT (corrected 2026-08-03). Rendering is not
    survival. main.py's persist loop (main.py:2318-2320, and the identical gate on
    the hidden-events loop at main.py:2379-2381) skipped any event with an empty
    date, so a stripped event NEVER got a pending_events row. No row means no
    event_id, no Hidden-footer entry, no un-hide, and no way back into a later
    digest — the source email is already in processed_emails and is never
    re-parsed. The guarantee this flag actually bought was ONE digest: a parent who
    didn't open that particular email never saw the item again. forward_in.py:575-586
    got the storage half right for the forward/SMS path; the digest path did not.

    UNDATED_EVENT_PERSIST (default OFF, database.undated_event_persist_enabled) is
    the port of that shape into the digest path. **Until that flag is ON, do not
    read a strip here as "recoverable" — read it as "rendered once."** With it ON,
    the row persists with start_time='' + date_stripped=1, resurfaces under "Date
    to confirm" for 21 days, and is tombstoned into the recoverable Hidden footer
    rather than hard-deleted.

    FLEET RAMP (env, no deploy): set DATE_PROVENANCE_ENABLED to a truthy value
    ('1'/'true'/'yes'/'on') to enable for EVERY user, not just the allowlist. This
    turns the fleet ramp into a single Render env flip. Unset (the default) keeps
    the established friendly-cohort behavior; 'off' is the kill switch. Read at call
    time. Only flip to fleet after the "[Digest] date-provenance stripped …" log
    shows the cohort lost no REAL dates — and note that a wrong strip is bounded
    only in the sense that the date is never WRONG; the item itself is at risk
    until UNDATED_EVENT_PERSIST is on."""
    v = (os.environ.get('DATE_PROVENANCE_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False                            # explicit kill switch
    if v in ('1', 'true', 'yes', 'on'):
        return True                             # fleet ramp (all users)
    return (user_email or '').lower().strip() in DATE_PROVENANCE_ALLOWLIST


def provenance_scope() -> str:
    """READ-ONLY reporting helper for /admin/flags (2026-08-02). Names the
    cohort DATE_PROVENANCE_ENABLED currently selects: 'off' (killed for
    everyone), 'fleet' (every user), or 'allowlist' (unset/other — the
    DATE_PROVENANCE_ALLOWLIST cohort). Same three branches provenance_enabled()
    takes, so the flag registry never re-implements them; the flag was
    registered 'bool' until now, which reported OFF while the strip was live
    for the cohort. Changes nothing — no caller of the gate uses this."""
    v = (os.environ.get('DATE_PROVENANCE_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return 'off'
    if v in ('1', 'true', 'yes', 'on'):
        return 'fleet'
    return 'allowlist'


def _event_date(ev):
    return ev.get('date') or ev.get('start_time') or ''


def _end_date_grounding_enabled():
    """Sub-flag (task #30) for the end_date grounding, INDEPENDENTLY reversible
    from the task #15 start-date phantom guard. Default ON (the whole end-date
    check still only runs when provenance_enabled at the call site). Set
    CAMP_END_DATE_GROUNDING to an off-value ('0'/'false'/'no'/'off') to disable
    ONLY the end_date grounding — the start-date strip stays fully intact. Read
    at call time so a Render env flip takes effect on the next parse."""
    v = (os.environ.get('CAMP_END_DATE_GROUNDING') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def strip_guessed_dates(parsed_data, emails, list_keys=('events',)):
    """Strip the date from any freshly-parsed event whose date isn't grounded in
    its source email (per date_in_source). The event becomes undated rather than
    showing a fabricated date. Mutates parsed_data in place; returns the count
    stripped. Best-effort: a missing source email leaves the event untouched (we
    only strip when we can prove the date is absent). Fail-safe on any error.

    Also grounds end_date for the CROSS-MONTH invented-end class only (task #30),
    gated by its own kill switch _end_date_grounding_enabled()
    (CAMP_END_DATE_GROUNDING). A same-month compact range tail ("April 6-10", end
    "10") is NEVER stripped — only an end in a different month/year than the start
    (or an end before the start) that isn't explicitly present in the source.
    """
    try:
        by_id = {}
        for em in (emails or []):
            gid = em.get('id') or em.get('gmail_id') or em.get('source_email_id')
            if gid:
                by_id[gid] = em
        stripped = 0
        for key in list_keys:
            for ev in (parsed_data.get(key) or []):
                if not isinstance(ev, dict):
                    continue
                # Skip events that carry their OWN provenance: the completeness /
                # newsletter pass RESOLVES relative dates ("Monday" -> 2026-06-08)
                # that aren't literally in the body. Those are trusted; the guard
                # only polices the main parser's fabrication risk.
                #
                # `_promoted_from_todo` is DELIBERATELY NOT exempt (fixed
                # 2026-08-04, WRONG_DATE anchor). The prior assumption -- "a
                # to-do promoted to an event takes its date from a real
                # deadline, so it's trusted" -- was true for the live-parse
                # promotion (todo_promotion.promote_dated_todos_to_events,
                # called from claude_parser BEFORE this guard runs) in the
                # narrow sense that the minted event's gmail_id points at a
                # real email in the SAME batch, so removing the exemption just
                # means that event is now checked against its true source
                # instead of waved through — a genuinely-grounded deadline
                # still passes date_in_source. It was never true for
                # scripts/backfill_pending_events_from_child_history.py, which
                # stamps the same `_promoted_from_todo` marker on events it
                # mints straight from a child_history row with NO source email
                # to check (that script writes directly to pending_events via
                # add_pending_event and never runs through this module at
                # all, so this exemption did nothing to protect it — see
                # orphan_event_kwargs' own to-do/event routing fix for the
                # backfill half of this bug).
                #
                # Also skip every deterministic RECOVERY pass — any event
                # carrying a truthy `_recovered_from` — and a theme-day date
                # correction (`_theme_day_date_recovered`). Corrected 2026-08-04:
                # this used to be documented as just the three camp-guide values
                # (camp_guide / camp_transportation / camp_dates), which
                # understated what the code actually exempts. `_recovered_from`
                # is checked for TRUTHINESS, not membership in that list, so it
                # also covers `first_session` (claude_parser.py ~2864) and
                # `party_invite` (~2070), both minted onto EVENTS by
                # deterministically reading the email's own body via
                # date_reader — bypassing the same truncated-LLM re-check the
                # camp-guide values bypass, for the same reason: their date is
                # already grounded in that email, re-checking it would only risk
                # wrongly re-dropping a real date. (`camp_milestone`, ~4045, is
                # the same shape but not currently reachable here in practice —
                # camp-milestone events are minted only when
                # date_provenance.provenance_enabled() is already True, i.e.
                # after this guard's gate has already been checked for the
                # digest run.) `pdf_no_text_pointer` / `portal_post_pointer`
                # also set `_recovered_from` but are appended to `actions`, not
                # `events` — this list only ever walks `events` (see
                # `list_keys`), so those two never reach this check either way.
                # Grounded in FETCHED guide content or the email's own body, NOT
                # something this guard can independently verify — stripping any
                # of them would discard a real, already-grounded date. Required
                # before widening this guard past the founder.
                if ev.get('_extracted_via') in ('completeness_pass', 'newsletter_pass') \
                        or ev.get('_recovered_from') \
                        or ev.get('_theme_day_date_recovered'):
                    continue
                d = _event_date(ev)
                if not d:
                    continue
                gid = ev.get('source_email_id') or ev.get('gmail_id')
                em = by_id.get(gid)
                if not em:
                    continue   # no source text to check -> don't strip
                # Fold the SUBJECT into the grounding haystack. The general parser
                # legitimately anchors a date stated only in the subject line
                # ("Field Day — June 20") with no body mention; a body-only check
                # can't see it and would falsely strip a real date. The recovery
                # passes (recover_camp_dates / recover_party_invite_events) already
                # treat subject+body as one haystack — match that here. This is the
                # second out-of-body grounding class found in the 2026-06-22 audit
                # (camp-guide was the first); closing it makes fleet-widening safe.
                subject = em.get('subject') or ''
                body = subject + '\n' + (em.get('body') or em.get('snippet') or '')
                email_date = em.get('date') or ''
                if not date_in_source(d, _email_iso(email_date), body):
                    ev['date'] = ''
                    ev['start_time'] = ''
                    ev['all_day'] = True
                    ev['_date_stripped'] = True   # breadcrumb for logging/debug
                    # Producer breadcrumb read by main._log_date_stripped_events
                    # so the ONE quality-event write point can name which of the
                    # four guards stripped this date. Transient; never rendered.
                    ev['_date_stripped_by'] = 'date_provenance.strip_guessed_dates'
                    stripped += 1
                # Defense-in-depth for multi-month camp ranges (task #30):
                # strip_guessed_dates historically grounded only the START, so a
                # fabricated cross-month END ("June 25 - August" -> invented
                # Aug 31) sailed through. Ground end_date too — but NARROWLY, to
                # the actual fabrication class only:
                #   - end in a DIFFERENT month/year than the start (cross-month
                #     invented end), OR
                #   - end BEFORE the start (reversed),
                # AND the end is not explicitly present in subject+body.
                # A plain SAME-MONTH compact range tail ("April 6-10", end day
                # "10") is legitimate even though "April 10" never appears
                # literally in the text — it must be KEPT, never stripped. The
                # bare-day-implying-next-month case ("June 25 - 14") is handled
                # upstream by rule-2h abstention (start-only, no end emitted), so
                # it never reaches here. Explicit-only check (no relative path):
                # camp ends are far out, a stray "today" can't resolve to them.
                if _end_date_grounding_enabled():
                    end_parsed = _parse(ev.get('end_date') or '')
                    start_parsed = _parse(d)
                    if end_parsed is not None and start_parsed is not None:
                        cross_month = (end_parsed.year, end_parsed.month) \
                            != (start_parsed.year, start_parsed.month)
                        reversed_end = end_parsed < start_parsed
                        if (cross_month or reversed_end) and \
                                not _explicit_date_present(end_parsed, body.lower()):
                            ev['end_date'] = ''
                            ev['_end_date_stripped'] = True   # breadcrumb
                            stripped += 1
        return stripped
    except Exception:
        return 0


def _far_future_year_guard_enabled():
    """FAR-FUTURE YEAR GUARD (2026-08-10, default OFF). Set
    FAR_FUTURE_YEAR_GUARD to a truthy string to enable. Read at call time."""
    v = (os.environ.get('FAR_FUTURE_YEAR_GUARD') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# How far out a date has to be before it must PROVE its year. Six months is
# past every normal school/camp planning horizon (fall registration in
# August, a June end-of-year date sent in September) but short of the
# next-summer rollforward this guard exists to catch.
FAR_FUTURE_DAYS = 180

_TBD_MARKERS = ('tbd', 'tba', 'to be determined', 'to be announced',
                'date tbd', 'date tba')


def _says_tbd(text) -> bool:
    """True when an item's OWN text admits the date is not yet known. A row
    titled 'Fishing (TBD - July/Aug)' that also carries a hard date of
    2027-07-01 is contradicting itself in a single string."""
    t = (text or '').lower()
    return any(m in t for m in _TBD_MARKERS)


def demote_far_future_unyeared_dates(parsed_data, emails,
                                     list_keys=('events',), today=None):
    """Strip the date from an event placed MORE THAN `FAR_FUTURE_DAYS` out
    whose YEAR is nowhere in its source email, or whose own text says the
    date is TBD. The event becomes UNDATED (recoverable, same direction as
    strip_guessed_dates) instead of asserting a confident far-future day.
    Mutates in place; returns the count demoted. Fail-safe to 0.

    THE DEFECT (measured in prod 2026-08-10, 9 accounts): an undated
    recurring reference ("Camp Closed - July 5", "Firefly Walk (TBD -
    Summer)") whose month has already passed this year gets resolved
    FORWARD to the next occurrence, minting a confident event ~11 months
    out. Those rows never age out of "Coming Up" (the date is always in the
    future), so nothing sweeps them, and no past-date check can see them.
    Real examples found: 'Camp Closed (no camp)' 2027-07-05 in nine
    different accounts, three Cub Scout rows literally titled '(TBD -
    Summer)' dated 2027-07-01, and a NORY camp series pushed to Aug 2027
    from a subject reading '5/25, 27 Memorial Day' (the '27' is May 27, not
    a year).

    THE DISCRIMINATOR, and why it is precise: every LEGITIMATE far-future
    row measured in the same corpus carries its year explicitly in the
    source -- subjects like '2027 DATES APEX 60 ANNOUNCED', 'Journey to
    Poland in July 2027', 'Summer 2027 Early Bird Registration Now Open'.
    Every WRONG one does not. So "if you are placing something more than
    six months out, the source must actually say that year" separates the
    two classes without a heuristic about content.

    Deliberately NOT applied to: end_date (handled by the cross-month rule
    above), anything inside `FAR_FUTURE_DAYS`, and any item whose source
    email cannot be found (unprovable -> untouched, matching this module's
    standing "err toward NOT stripping" bias)."""
    if not _far_future_year_guard_enabled():
        return 0
    try:
        base = today or datetime.now().date()
        by_id = {}
        for em in (emails or []):
            gid = em.get('id') or em.get('gmail_id') or em.get('source_email_id')
            if gid:
                by_id[gid] = em
        demoted = 0
        for key in list_keys:
            for ev in (parsed_data.get(key) or []):
                if not isinstance(ev, dict):
                    continue
                raw = _event_date(ev)
                d = _parse(raw)
                if d is None:
                    continue
                if (d - base).days <= FAR_FUTURE_DAYS:
                    continue
                own_text = ' '.join(str(ev.get(f) or '') for f in
                                    ('title', 'task', 'description', 'change'))
                gid = ev.get('gmail_id') or ev.get('source_email_id')
                em = by_id.get(gid)
                # Self-contradiction ('(TBD - Summer)' + a hard date) is
                # decidable from the item alone, so it does not need the
                # source email and fires even when that lookup fails.
                if _says_tbd(own_text):
                    reason = 'tbd'
                elif em is None:
                    continue                      # unprovable -> leave alone
                else:
                    body = (str(em.get('subject') or '') + ' '
                            + str(em.get('body') or em.get('snippet') or ''))
                    if str(d.year) in body:
                        continue                  # source names the year: trust
                    reason = 'year_absent'
                for f in ('date', 'start_time'):
                    if ev.get(f):
                        ev[f] = ''
                ev['_far_future_demoted'] = reason
                demoted += 1
        return demoted
    except Exception:
        return 0


def _session_weekend_abstain_enabled():
    """CLASS 8 (2026-07-10, default OFF) — plausibility tripwire for a session /
    camp-START event dated on a WEEKEND. Camp sessions don't start Sat/Sun; a
    weekend start-date on a session row is almost always a mis-bound date (a
    different event's real Saturday date sewn onto a vague 'late July' session).
    Set SESSION_START_WEEKEND_ABSTAIN to a truthy string ('1'/'true'/'yes'/'on')
    to enable. Read at call time so a Render env flip takes effect on the next
    parse with no redeploy. OFF = byte-identical."""
    v = (os.environ.get('SESSION_START_WEEKEND_ABSTAIN') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# A title that names a session / camp START (the row-type this tripwire polices).
# 'first day', 'session start(s)', 'camp begins', '... session' (the neha anchor).
# Principal night-4 fix: a bare 'starts/begins' only counts WITH a session/camp
# noun in the title — 'Birthday party starts at 2pm' on a Saturday must keep
# its date. Party/celebration titles are excluded outright.
_PARTY_TITLE_RE = re.compile(
    r'\b(?:party|parties|birthday|celebration|playdate|play\s+date)\b',
    re.IGNORECASE,
)
_SESSION_NOUN_RE = re.compile(
    r'\b(?:session|camp|semester|term|program|classes)\b', re.IGNORECASE)
_SESSION_START_TITLE_RE = re.compile(
    r'\b(?:session\s+start|first\s+day|opening\s+day|'
    r'camp\s+(?:starts?|begins?|opens?))\b'
    r'|\bsession\b',
    re.IGNORECASE,
)
_BARE_START_RE = re.compile(r'\bstarts?\b|\bbegins?\b', re.IGNORECASE)


def _is_session_start_title(title: str) -> bool:
    """True only for genuine session/camp-start shapes. A bare start verb
    needs a session noun beside it; party-ish titles never qualify."""
    t = title or ''
    if _PARTY_TITLE_RE.search(t):
        return False
    if _SESSION_START_TITLE_RE.search(t):
        return True
    return bool(_BARE_START_RE.search(t) and _SESSION_NOUN_RE.search(t))
# The source explicitly places the start on this weekend day: 'starts Saturday',
# 'first day is Sunday', 'session begins Sat'. Built per-weekday at call time.
_START_CUE_RE = re.compile(
    r'\b(?:start|starts|starting|begin|begins|beginning|first\s+day|opens?)\b',
    re.IGNORECASE,
)


def demote_implausible_session_dates(parsed_data, emails, list_keys=('events',)):
    """CLASS 8 tripwire (caller owns SESSION_START_WEEKEND_ABSTAIN). A session /
    camp-START event dated on a WEEKEND (Sat/Sun) has its date DEMOTED to undated
    UNLESS the SOURCE email explicitly puts the start on that weekend day (an
    explicit 'starts Saturday' / 'first day is Sat' cue, or the explicit calendar
    date sitting next to a start cue). The event surfaces as an undated 'Date to
    confirm' row, never a wrong Saturday.

    "RECOVERABLE" IS CONDITIONAL (corrected 2026-08-03): the demoted event is only
    durably recoverable when UNDATED_EVENT_PERSIST is ON. With it OFF, main.py's
    persist loop (main.py:2318-2320 / :2379-2381) drops the row for having an
    empty date, so it renders in exactly ONE digest and then cannot be reached
    again — no event_id, no Hidden footer, no un-hide, no re-parse. The correct
    storage shape is forward_in.py:575-586. See provenance_enabled above.

    Anchor (nehaleelaruch): 'Camp Southampton late July/August session' dated
    Saturday Jul 25 — a mis-bound date (plausibly Bodie's Camp-Walden return),
    since a session's title says 'late July/August', not a specific Saturday.

    Mutates parsed_data in place; returns the count demoted. Deterministic +
    fail-open (any error leaves parsed_data untouched)."""
    try:
        by_id = {}
        for em in (emails or []):
            gid = em.get('id') or em.get('gmail_id') or em.get('source_email_id')
            if gid:
                by_id[gid] = em
        demoted = 0
        for key in list_keys:
            for ev in (parsed_data.get(key) or []):
                if not isinstance(ev, dict):
                    continue
                title = ev.get('title') or ''
                if not _is_session_start_title(title):
                    continue
                d = _parse(_event_date(ev))
                if d is None:
                    continue
                if d.weekday() < 5:
                    continue  # Mon-Fri -> plausible session start, leave alone
                # It's a WEEKEND-dated session row. Keep ONLY if the source
                # explicitly places the START on this weekend day.
                gid = ev.get('source_email_id') or ev.get('gmail_id')
                em = by_id.get(gid) or {}
                subject = em.get('subject') or ''
                body = (subject + '\n'
                        + (em.get('body') or em.get('snippet') or '')).lower()
                weekday = d.strftime('%A').lower()          # 'saturday'
                wabbr = d.strftime('%a').lower()            # 'sat'
                explicit_start = False
                if body:
                    # 'starts Saturday' / 'first day ... Saturday' within ~40 chars
                    near = rf'{_START_CUE_RE.pattern}.{{0,40}}\b(?:{weekday}|{wabbr})\b'
                    if re.search(near, body, re.IGNORECASE) \
                            or re.search(rf'\b(?:{weekday}|{wabbr})\b.{{0,40}}{_START_CUE_RE.pattern}',
                                         body, re.IGNORECASE):
                        explicit_start = True
                    # Or the explicit calendar date sits right next to a start cue.
                    elif _explicit_date_present(d, body) and _START_CUE_RE.search(body):
                        explicit_start = True
                if explicit_start:
                    continue  # source honored the weekend start -> keep the date
                ev['date'] = ''
                ev['start_time'] = ''
                ev['all_day'] = True
                ev['_date_stripped'] = True
                ev['_session_weekend_demoted'] = True
                # Producer breadcrumb (see strip_guessed_dates above).
                ev['_date_stripped_by'] = \
                    'date_provenance.demote_implausible_session_dates'
                demoted += 1
        return demoted
    except Exception:
        return 0


def _email_iso(raw):
    """Best-effort RFC2822/Gmail date -> 'YYYY-MM-DD'. Empty on failure (which makes
    date_in_source conservative — it won't strip without an email date)."""
    if not raw:
        return ''
    raw = raw.strip()
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        if dt:
            return dt.date().isoformat()
    except Exception:
        pass
    m = re.search(r'(\d{4})-(\d{2})-(\d{2})', raw)
    return f'{m.group(1)}-{m.group(2)}-{m.group(3)}' if m else ''


# Public alias — date_resolver depends on this RFC2822/Gmail date normalizer (the
# live date authority must not reach into another module's private API).
email_iso = _email_iso
