"""Event consolidation (2026-06-05).

The same real-world event explodes into multiple ``pending_events`` rows that the
current dedup misses (camp is exempt from collapse; re-scans drift the date). This
module is the pure, unit-tested core of a same-event consolidation pass.

Step 1 — reschedule-aware date resolution
-----------------------------------------
When a group of rows describes ONE event with conflicting dates, the earliest
(first-seen) date wins: the first extraction is closest to the source, and later
re-scans of reminder emails drift the parsed date later. Russell's birthday was
re-scanned 3x on 6/4 with the date drifting 6/4 -> 6/6 -> 6/7; earliest (6/4) is
the truth.

EXCEPTION (founder's caveat) — a genuine reschedule. If a LATER-arriving row's
subject/body carries a high-precision date-change signal ("rescheduled", "new
date", "moved to", "postponed", ...), we trust that newer email's date instead.
Precision over recall: a bare "Re:" or "Reminder" is NOT a reschedule.
"""
import os
import re

from reconcile_guard import distinctive_conflict


def _overmerge_guard_enabled():
    """Default-OFF flag for the camp over-merge guard (port #1). Off = legacy
    behavior (same camp + same date -> merge). On = also require no
    distinctive_conflict. Read at call time so a Render flip / a per-render
    override takes effect immediately; lets us vet before/after via
    /admin/render-digest before flipping fleet-wide."""
    return os.environ.get('CONSOLIDATION_OVERMERGE_GUARD', '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def _camp_prep_fold_enabled():
    """Default-OFF flag (Track C, 2026-06-23). On = fold a camp's same-source,
    same-day prep instructions into ONE checklist item (Neha's Camp Walden bus
    email exploded into ~6 'Jun 25' Bodie rows). Read at call time so a Render flip
    / per-render override takes effect immediately; vet before/after first."""
    return os.environ.get('CAMP_PREP_FOLD', '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def _camp_series_fold_enabled():
    """Default-OFF flag (2026-07-28). On = fold a recurring camp SERIES: two
    same-camp rows with byte-identical kid-stripped titles, attributed to the
    SAME single registered kid, on different dates within a 10-day gap
    (Caroline's swim class arriving across daily Ramapo emails, rendered
    6-7x). The survivor keeps EVERY date visible: soonest session as the
    display date plus a 'Runs daily through / Also ...' sub-line — display
    consolidation only, nothing dropped. Also implies the 1-day drift
    collapse below. Deliberately does NOT read the legacy
    CAMP_THEME_DAY_COLLAPSE name: a stale prod value of the old flag must
    not silently activate this wider, unvalidated fold (red-team
    2026-07-28). Render-time; read at call time."""
    return os.environ.get('CAMP_SERIES_FOLD', '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def _camp_drift_collapse_enabled():
    """The former CAMP_THEME_DAY_COLLAPSE (2026-06-28), unchanged semantics:
    collapse a whole-camp theme day parsed into TWO rows on ADJACENT dates
    (per-kid drifted relative dates: 'Water Day (Week 3)' -> Lucie 7/15 AND
    Jack 7/16) into ONE row with one resolved date. The legacy env name keeps
    exactly this behavior; CAMP_SERIES_FOLD implies it, so one new-flag flip
    covers both. Once the old flag's Render value is confirmed unset, retire
    the legacy name here. Read at call time."""
    return _camp_series_fold_enabled() or (
        os.environ.get('CAMP_THEME_DAY_COLLAPSE', '').strip().lower()
        in ('1', 'true', 'yes', 'on'))


def _closure_day_merge_abstain_enabled():
    """CLOSURE_DAY_MERGE_ABSTAIN — DEFAULT OFF, read at call time.

    Independent of CLOSURE_SCHEDULE_CHANGE_ROUTING on purpose (R6): that flag
    routes closures to `schedule_changes`; this one stops the FINAL
    consolidate_event_lists pass from re-collapsing the two days that flag's
    own dedup protection deliberately kept apart (digest_sender
    `_v2_dedup_events`, closure branch). Either can be rolled back alone.

    ON = two closure-class rows on DIFFERENT calendar days are never the same
    event. OFF = byte-identical to today.
    """
    return os.environ.get('CLOSURE_DAY_MERGE_ABSTAIN', '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def _is_closure_row(row):
    """True iff the row's TITLE says school is not in session that day.

    Deliberately reuses digest_sender's `_is_closure_text` (the same
    high-precision vocabulary rule 7c and the closure twin-dedup already use)
    rather than minting a second regex that can drift out of step. Imported
    lazily — event_consolidation is only ever called from the render path, so
    digest_sender is already loaded, and the module stays importable on its own.
    Fail-open: any error returns False, which means "not closure-class", which
    means the merge rules behave exactly as they do today.
    """
    try:
        from digest_sender import _is_closure_text
        return bool(_is_closure_text(row.get('title') or ''))
    except Exception:
        return False


def _is_phase_in_row(row):
    """True iff the row is a staggered-start / Pre-K transition day.
    Lazy import of digest_sender._is_phase_in_grid_title so the regex
    cannot drift from the 3-day dedup abstain. Fail-open: False."""
    try:
        from digest_sender import _is_phase_in_grid_title
        return bool(_is_phase_in_grid_title(row.get('title') or ''))
    except Exception:
        return False


def _closure_days_differ(a, b):
    """True iff BOTH rows carry a real calendar day and those days differ.

    Both-dated is load-bearing: a DATELESS prep/logistics row must keep folding
    into its dated parent (the camp cross-bin same-source path), and '' != a real
    date would otherwise read as "different days".
    """
    da, db = _get_date(a)[:10], _get_date(b)[:10]
    return bool(da) and bool(db) and da != db


def _norm_ws(s):
    """Whitespace + case normalized text for byte-identity comparison."""
    return ' '.join((s or '').split()).lower()


def _camp_dates_within(a, b, n):
    """True iff both rows carry a parseable date and they are <= n days apart."""
    from datetime import datetime as _dtm
    try:
        da = _dtm.strptime(_get_date(a)[:10], '%Y-%m-%d').date()
        db = _dtm.strptime(_get_date(b)[:10], '%Y-%m-%d').date()
        return abs((da - db).days) <= n
    except Exception:
        return False

# High-precision date-change signal. Word-boundaried, case-insensitive. Matches a
# genuine reschedule ("Rescheduled to...", "New date:", "Date changed", "moved to
# Saturday", "Postponed", "Updated date", "new time") but NOT "Reminder" / "Re:".
_RESCHEDULE_RE = re.compile(
    r'(?i)('
    r'reschedul'                       # reschedule / rescheduled / rescheduling
    r'|new\s+date'                     # new date
    r'|date\s+(?:has\s+)?changed?'     # date changed / date has changed / date change
    r'|moved\s+to'                     # moved to <when>
    r'|now\s+(?:on|being\s+held)'      # now on <day> / now being held
    r'|postponed?'                     # postpone / postponed
    r'|updated?\s+(?:the\s+)?date'     # updated date / update the date
    r'|new\s+time'                     # new time
    r')'
)


def looks_like_reschedule(text):
    """True iff ``text`` carries a high-precision date/time-change signal."""
    return bool(_RESCHEDULE_RE.search(text or ''))


def resolve_event_date(rows):
    """Resolve the true date for a group of rows describing the SAME event.

    Each row is a dict with ``start_time`` (the parsed event date), ``created_at``
    (when we extracted it), and ``source_subject`` (the email subject/snippet).

    Default: earliest ``start_time`` wins (kills re-scan drift). Exception: if any
    row whose subject looks like a genuine reschedule arrived, the latest-created
    such reschedule row's date wins.
    """
    if not rows:
        return None

    reschedules = [r for r in rows if looks_like_reschedule(r.get('source_subject'))]
    if reschedules:
        # The most recently extracted reschedule is the latest word on the date.
        latest = max(reschedules, key=lambda r: r.get('created_at') or '')
        return _get_date(latest)[:10] or None

    # No reschedule signal: trust the FIRST extraction. The earliest-created row
    # is closest to the source; later re-scans of reminder emails drift the parsed
    # date (Russell: 6/4 -> 6/6 -> 6/7 across three 6/4 re-scans).
    # Tie-break on date so this stays deterministic (and picks the earliest date)
    # when created_at is missing on real rows.
    # Prefer rows that actually carry a date: a dateless prep/logistics row folded
    # into a dated event (the cross-bin camp fold) must not null out the event's
    # real date. When every row is dated this is identical to the old behavior.
    dated = [r for r in rows if _get_date(r)[:10]]
    pool = dated or rows
    first_seen = min(pool, key=lambda r: (r.get('created_at') or '',
                                          _get_date(r)[:10]))
    return _get_date(first_seen)[:10] or None


# --- Step 2: grouping + survivor selection -------------------------------------

# Title tokens that carry no event identity -- re-scan / forwarding noise. Dropped
# before computing title overlap so "Birthday Party" and "Birthday Party Reminder"
# read as the same event.
_TITLE_STOPWORDS = frozenset({
    'reminder', 'invite', 'invitation', 'rsvp', 're', 'fwd', 'fw', 'reply',
    'the', 'a', 'an', 'to', 'for', 'of', 'and', 'your', 'you', 'is', 'are',
    'with', 'from', 'this', 'starts', 'start',
})

_TITLE_OVERLAP_MIN = 0.6

# Generic event words that carry NO identity on their own. Two titles that share
# only these (e.g. "Celina's 4th Birthday Party" vs "Charlie's 4th Birthday Party")
# describe DIFFERENT events -- the identity lives in the distinctive tokens (the
# kid's name). Dropped when computing the distinctive-token disjointness guard.
_GENERIC_EVENT_TOKENS = frozenset({
    'birthday', 'party', 'celebration', 'celebrate', 'bday', 'bash',
    'event', 'gathering', 'get', 'together', 'playdate', 'play', 'date',
    'school', 'day', 'night', 'morning', 'afternoon', 'evening', 'weekend',
    'meeting', 'class', 'session', 'practice', 'game', 'concert', 'show',
    'annual', 'spring', 'summer', 'fall', 'winter',
})

# An ordinal token like "4th" / "7th" / "1st" -- a generic age/sequence marker, not
# an identity. "4th Birthday" and "4th Birthday" matching means nothing.
_ORDINAL_RE = re.compile(r'^\d+(?:st|nd|rd|th)$')


def _distinctive_tokens(title):
    """Identity-bearing tokens: title tokens minus generic event words + ordinals."""
    return {t for t in _title_tokens(title)
            if t not in _GENERIC_EVENT_TOKENS and not _ORDINAL_RE.match(t)}


# A "placeholder" title names no specific event -- it's the under-specified twin a
# back-and-forth scheduling thread leaves behind ("Appointment at Upper East Side
# office", "Reminder", "Confirmation"). Anchored at the start of the title.
_PLACEHOLDER_TITLE_RE = re.compile(
    r'^\s*(appointment|appt|reminder|confirmation|confirmed|rsvp|update'
    r'|follow[\s-]?up|booking|visit)\b', re.I)


def _is_placeholder_title(title):
    """True iff the title is a generic appointment/reminder placeholder, not a
    specifically-named event. Used only to fold a vague twin into its specific
    sibling WITHIN one Gmail thread on one day -- never on its own."""
    return bool(_PLACEHOLDER_TITLE_RE.match(title or ''))


def _thread_id(row):
    """Gmail conversation id, tolerant of the field name."""
    return (row.get('thread_id') or row.get('threadId') or '').strip()


def _sender_domain(sender):
    """Full domain after @ (lowercased), or '' -- 'ramapo.campminder.com'."""
    m = re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
    return m.group(1).rstrip('.>') if m else ''


def _get_sender(row):
    """Sender, tolerant of the parsed_data field name (`source_sender`)."""
    return row.get('sender') or row.get('source_sender') or ''


def _get_child(row):
    """Kid label, tolerant of the parsed_data field name (`child_name`)."""
    return row.get('child') or row.get('child_name') or ''


def _strip_kids_for_conflict(title, names):
    """Remove the given kid first-names (and possessives) from a title before the
    over-merge distinctive-conflict check, so two per-kid rows of the SAME event
    ("Jack's first day" / "Lucie's first day") are not read as a honoree
    conflict. Generic 'Family'/'Both'/'Unknown' labels are ignored."""
    s = title or ''
    for n in names:
        n = (n or '').strip()
        if not n or n.lower() in ('family', 'both', 'unknown'):
            continue
        first = n.split()[0]
        s = re.sub(r"\b" + re.escape(first) + r"(?:'s|’s)?\b", ' ', s, flags=re.I)
    return re.sub(r'\s+', ' ', s).strip()


def _get_date(row):
    """Event date, tolerant of the field name. Freshly-parsed `events` rows store
    it in `date`; DB `coming_up` rows use `start_time`. Reading only one of them
    made same-day cross-list camp rows look like different dates and never merge."""
    return row.get('start_time') or row.get('date') or ''


def _is_camp(row):
    """Camp via sender-domain OR camp-shaped title -- mirrors the shipped readers.

    Also honors the parser's `_camp_tier_source` stamp: the scanner force-includes
    a family's camp mail even on an unlisted domain whose title isn't camp-shaped
    (Horace Mann), and the parser stamps events minted from such an email so this
    content-based test doesn't miss them. Belt & suspenders, OR'd in."""
    if row.get('_camp_tier_source'):
        return True
    sender = _get_sender(row)
    title = row.get('title') or ''
    if (row.get('activity_type') or '').lower() == 'camp':
        return True
    try:
        from link_fetcher import _looks_like_camp
        if _looks_like_camp(sender, '', ''):
            return True
    except Exception:
        pass
    try:
        from activity_normalize import is_camp_title
        if is_camp_title(title):
            return True
    except Exception:
        pass
    return False


def _camp_identity(row):
    """A stable key for WHICH camp a row belongs to: the sender DOMAIN.

    Keying on the domain (not the From display-name) is deliberate: one camp often
    sends from several From-names on a single domain -- Ramapo sends "Ramapo Country
    Day Camp" AND "Ramapo Camp Office" from office@ramapocamp.com. The display-name
    label diverged and split one camp into two, so the first-day rows never merged.
    The full domain is stable, and for a shared booking platform the subdomain still
    distinguishes camps (ramapo.campminder.com vs hampton.campminder.com)."""
    return ('domain', _sender_domain(_get_sender(row)))


def _same_source_email(a, b):
    """True iff both rows were extracted from the SAME Gmail message."""
    ga = (a.get('source_email_id') or a.get('gmail_id') or '').strip()
    gb = (b.get('source_email_id') or b.get('gmail_id') or '').strip()
    return bool(ga) and ga == gb


# Imperative prep-instruction phrasing. A camp's bus/welcome/packing email turns
# into to-do rows that LEAD with an action verb ("Hand EpiPen to...", "Send
# nut-free snacks", "Pack the Montreal passport"). A genuine distinct event is
# noun-led ("Visiting Day", "Talent Show", "Carnival") and is NOT matched here, so
# it stays separate. Deterministic + structural (Track C is the fold layer, not the
# judge) — this is the camp-prep wording the founder named, never an org keyword.
_PREP_VERB_RE = re.compile(
    r"^\s*(?:please\s+|remember\s+to\s+|don.?t\s+forget\s+to\s+|be\s+sure\s+to\s+|"
    r"make\s+sure\s+to\s+)?"
    r"(plan|pack|send|bring|check|hand|complete|fill|label|drop|submit|confirm|"
    r"verify|arrange|remember|return|sign|wear|prepare|prep|review|watch|ensure|"
    r"apply|register|download|print|save|add|schedule|call|email|notify|grab|buy|"
    r"purchase|gather|organize|update|upload|attach|provide|mail|deliver|order|"
    r"read|charge|load|bring)\b",
    re.IGNORECASE)


def _is_prep_instruction(title):
    """True iff the title is an imperative prep-instruction (verb-led to-do)."""
    return bool(_PREP_VERB_RE.match(title or ''))


def _title_tokens(title):
    toks = re.findall(r'[a-z0-9]+', (title or '').lower())
    return {t for t in toks if len(t) > 1 and t not in _TITLE_STOPWORDS}


def _title_overlap(a, b):
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _registered_first_lowers(known_children):
    """Set of registered first-name lowers from the roster, for the cross-kid
    fold guard. Empty when no roster is available."""
    out = set()
    for c in (known_children or []):
        full = str((c.get('name') if isinstance(c, dict) else c) or '').strip()
        if full:
            out.add(full.split()[0].lower())
    return out


def _single_registered_kid(row, reg_lowers):
    """The row's registered-kid first-name lower IF the row is attributed to
    EXACTLY ONE registered kid; else ''. Family/Unknown/blank/multi-kid and
    labels that aren't on the roster all return '' (out of scope for the
    cross-kid guard). Compares on the first token so a stored 'Etta Marciniak'
    still resolves. `reg_lowers` empty -> '' (guard disabled, no roster)."""
    if not reg_lowers:
        return ''
    cur = (_get_child(row) or '').strip()
    labels = [k.strip() for k in cur.split(',') if k.strip()]
    if len(labels) != 1:
        return ''
    first = labels[0].split()[0].lower()
    if first in ('family', 'both', 'unknown', ''):
        return ''
    return first if first in reg_lowers else ''


def _titles_near_identical(a, b):
    """True iff two event titles describe the genuinely-SAME event once the kids'
    names are removed: after stripping the two rows' kid labels, the remaining
    distinctive tokens are equal (and non-empty). 'Jack's first day of camp' vs
    'Lucie's first day of camp' -> near-identical (folds, kid-union). 'Private
    swim lesson with Emily K., little pool' vs '...with Brandon, big pool' ->
    distinctive tokens differ (emily/k/little vs brandon/big) -> NOT identical."""
    names = [_get_child(a), _get_child(b)]
    ta = _distinctive_tokens(_strip_kids_for_conflict(a.get('title'), names))
    tb = _distinctive_tokens(_strip_kids_for_conflict(b.get('title'), names))
    return bool(ta) and ta == tb


def _cross_kid_fold_blocked(a, b, reg_lowers):
    """CROSS-KID FOLD GUARD (2026-07-10, karyn.marciniak spot-check). Two rows
    attributed to DIFFERENT single registered kids must NOT fold into one card
    unless their titles are near-identical (the genuinely-shared-event case the
    kid-UNION fix 807f1df handles). Anchor: Hazel's 'Private swim lesson with
    Brandon, big pool' got folded as a sub-line UNDER Etta's 'Private swim lesson
    with Emily K., little pool' — same day+time+activity, but a DISTINCT event
    (different teacher, pool, kid). A distinct-titled distinct-kid row always
    stands alone. Returns True to BLOCK the fold. Pure/deterministic; when no
    roster is available (reg_lowers empty) it never blocks (byte-identical)."""
    ka = _single_registered_kid(a, reg_lowers)
    kb = _single_registered_kid(b, reg_lowers)
    if not ka or not kb or ka == kb:
        return False  # not two DISTINCT registered kids -> guard doesn't apply
    return not _titles_near_identical(a, b)


def _same_event(a, b, reg_lowers=frozenset()):
    """Do two rows describe the SAME real-world event?

    `reg_lowers`: set of registered first-name lowers (from the caller's roster)
    for the cross-kid fold guard. Empty -> guard disabled (byte-identical to the
    pre-guard behavior)."""
    # CROSS-KID FOLD GUARD (runs FIRST). Two rows tagged to DIFFERENT single
    # registered kids never fold unless their titles are near-identical — a
    # distinct-titled distinct-kid pair (Hazel's swim vs Etta's swim) always
    # stands alone. See _cross_kid_fold_blocked for the anchor.
    if _cross_kid_fold_blocked(a, b, reg_lowers):
        return False
    # CLOSURE DAY ABSTAIN (CLOSURE_DAY_MERGE_ABSTAIN, default OFF). Two rows
    # that BOTH say school is not in session, on DIFFERENT calendar days, are
    # two days off — two separate childcare decisions — not one fact in two
    # shapes. Without this, the non-camp branch below (which has no date gate at
    # all, by design, so a re-scanned invite with a drifted date still folds)
    # merged "No school" Sep 23 with "No school" Sep 24 into ONE row, undoing
    # the protection CLOSURE_SCHEDULE_CHANGE_ROUTING had already built into
    # _v2_dedup_events. Back-to-school calendars are full of two-day closures,
    # conference-day pairs and staggered starts.
    #
    # Deliberately narrow — the ONLY merge paths this can change an answer on:
    #   * the non-camp title-overlap branch (the reproduced defect), and
    #   * the camp _cross_date_fold branch (same class, same harm: an
    #     after-school program's own "No school" notices on adjacent days).
    # It CANNOT touch: the camp-prep fold or the thread+placeholder fold (both
    # require the SAME day), the camp cross-bin same-source fold (requires one
    # DATELESS row), same-day closure twin dedup (same day), or any pair where
    # either side is not closure-class — an early dismissal beside a closure,
    # a spirit day, a camp first-day, a drifted birthday invite. Those all stay
    # byte-identical.
    if (_closure_day_merge_abstain_enabled()
            and _closure_days_differ(a, b)
            and _is_closure_row(a) and _is_closure_row(b)):
        return False
    # PHASE-IN DAY GRID (2026-08-15). The non-camp branch has no date gate,
    # so Lucie's Pre-K Transition days (Sep 10, 11, 14…) collapsed into
    # ONE HTML row on Alix's 2.0 shadow even though plaintext listed
    # every day. Staggered-start / phase-in / Pre-K transition on
    # DIFFERENT dates are distinct childcare mornings, same harm class
    # as the two-day closure above. Unconditional: losing a phase-in
    # day is the cardinal miss; a leftover duplicate is recoverable.
    if (_is_phase_in_row(a) and _is_phase_in_row(b)
            and _get_date(a)[:10] and _get_date(b)[:10]
            and _get_date(a)[:10] != _get_date(b)[:10]):
        return False
    # CAMP-PREP FOLD (Track C, founder 2026-06-23). Prep instructions in a camp's
    # bus/welcome/packing email are often extracted WITHOUT the camp sender, so
    # _is_camp is False for them; they then neither merge with the camp's first-day
    # row (camp-vs-non-camp gate) nor with each other (disjoint distinctive tokens)
    # -> Neha's Camp Walden email exploded into ~6 'Jun 25' rows. When two rows
    # share the SAME source email + SAME day, the cluster is camp-related (one side
    # is camp), and at least one side is a prep-instruction to-do, they are the prep
    # checklist for ONE camp event -> fold (one named item + a _folded_lines
    # checklist). Noun-led distinct events ('Visiting Day', 'Talent Show') are not
    # prep -> stay separate. Default-OFF; recoverable (fold only, nothing dropped).
    if _camp_prep_fold_enabled() and _same_source_email(a, b) \
            and _get_date(a)[:10] and _get_date(a)[:10] == _get_date(b)[:10] \
            and (_is_camp(a) or _is_camp(b)) \
            and (_is_prep_instruction(a.get('title'))
                 or _is_prep_instruction(b.get('title'))):
        return True
    a_camp, b_camp = _is_camp(a), _is_camp(b)
    if a_camp != b_camp:
        return False  # never merge a camp row with a non-camp row

    if a_camp:  # both camp
        # Same camp AND same date. The date gate is the whole point: different-date
        # camp rows are theme days / sessions / closures and must stay separate.
        if _camp_identity(a) != _camp_identity(b):
            return False
        _dates_differ = _get_date(a)[:10] != _get_date(b)[:10]
        # CROSS-BIN SAME-SOURCE MERGE (FIX A, Track C, CAMP_PREP_FOLD). One camp
        # email whose content spans today+tomorrow gets parsed into rows in
        # DIFFERENT date bins, so the same-DATE gate below splits it and the camp
        # shows twice (Today AND Tomorrow). Relax the date requirement ONLY when
        # the two rows came from the SAME source email (same gmail_id = one thing).
        # Different-email different-date camp rows (theme days / sessions) are NOT
        # same-source, so they still split. The distinctive_conflict guard below
        # still applies to this path, so genuinely different events threaded into
        # one email also stay separate. Default-OFF; recoverable (display merge).
        # NARROWED (red-team 2026-06-27): only fold a DATELESS prep/logistics
        # row (no real date of its own) into a dated same-source parent. NEVER
        # merge two rows that BOTH carry distinct real event dates — three dated
        # events in one camp newsletter (Visiting Day 7/10, Color War 7/15,
        # Talent Show 7/17) are distinct rows and must each keep their date and
        # standalone slot. distinctive_conflict returns False for noun-led camp
        # titles, so it can't guard this — the dateless requirement does.
        _one_dateless = (not _get_date(a)[:10]) or (not _get_date(b)[:10])
        _cross_bin_same_source = (_camp_prep_fold_enabled() and _dates_differ
                                  and _one_dateless and _same_source_email(a, b))
        # CROSS-DATE FOLD. Two same-camp rows with BYTE-IDENTICAL kid-stripped
        # titles on DIFFERENT dates are one thing in two shapes:
        #   - within 1 day, ANY kids (CAMP_THEME_DAY_COLLAPSE or
        #     CAMP_SERIES_FOLD): a whole-camp theme day whose per-kid
        #     relative dates drifted -> one event, one resolved date.
        #   - within a 10-day gap, SAME single REGISTERED kid
        #     (CAMP_SERIES_FOLD only): a recurring series (Caroline's swim
        #     class across daily Ramapo emails) -> one row that keeps every
        #     date visible (select_survivor's series semantics).
        # The registered-kid gate on the wider window is load-bearing twice
        # over: "Jack's first day" vs "Lucie's first day" a week apart are
        # two real calendar entries, AND whole-camp 'Family'/'Unknown' rows
        # ('Early Dismissal', 'Camp Closed') repeat verbatim across weeks as
        # genuinely DISTINCT notices — _single_registered_kid returns '' for
        # all of those, so they can never satisfy the gate (red-team
        # 2026-07-28). The distinctive_conflict guard below still blocks
        # '(Week 3)' vs '(Week 4)' (different titles). 10 days is a max GAP
        # between sessions, not a span cap — a weekly class chains across
        # the whole coming_up horizon into one group, which is the intended
        # reading for a genuine series.
        _kid_names = [_get_child(a), _get_child(b)]
        _sa_td = _norm_ws(_strip_kids_for_conflict(a.get('title'), _kid_names))
        _identical_stripped = (
            bool(_sa_td)
            and _sa_td == _norm_ws(
                _strip_kids_for_conflict(b.get('title'), _kid_names)))
        _ka = _single_registered_kid(a, reg_lowers)
        _kb = _single_registered_kid(b, reg_lowers)
        _same_single_kid = bool(_ka) and _ka == _kb
        _cross_date_fold = (
            _dates_differ and _identical_stripped
            and ((_camp_drift_collapse_enabled()
                  and _camp_dates_within(a, b, 1))
                 or (_camp_series_fold_enabled() and _same_single_kid
                     and _camp_dates_within(a, b, 10))))
        if (_dates_differ and not _cross_bin_same_source
                and not _cross_date_fold):
            return False
        if not _overmerge_guard_enabled() and not _cross_bin_same_source:
            return True   # flag OFF: legacy behavior (same camp + same date)
        # OVER-MERGE GUARD (ported from Radar, 2026-06-21): same-camp same-day
        # rows are normally one first-day/event split across per-kid emails ->
        # merge. But if, after removing the kid names, the titles carry a
        # distinctive conflict (different week/session number, begins-vs-ends,
        # different activity/honoree), they are DIFFERENT events and must NOT
        # merge. Kid-stripped so "Jack's first day" vs "Lucie's first day" still
        # merges, while "first day" vs "parent orientation, week 1" does not.
        names = [_get_child(a), _get_child(b)]
        sa = _strip_kids_for_conflict(a.get('title'), names)
        sb = _strip_kids_for_conflict(b.get('title'), names)
        return not distinctive_conflict(sa, sb)

    # Same Gmail thread + same calendar day + one side is a vague placeholder = the
    # SAME event. A scheduling back-and-forth ("here are times" -> "confirmed 1pm")
    # leaves an under-specified twin ("Appointment at the office") beside its real
    # row ("Dr. Goldman, 1pm"); they share a thread and a day but barely a title.
    # GATES that keep this safe: the SAME-DAY gate keeps a subject-threaded
    # newsletter from collapsing distinct days (and keeps 3 appts in one thread as
    # 3 rows); the PLACEHOLDER gate keeps two *specific* same-day events in one
    # threaded email (Field Day + PTA) apart -- only a generic placeholder folds.
    ta_id, tb_id = _thread_id(a), _thread_id(b)
    if ta_id and ta_id == tb_id and _get_date(a)[:10] and _get_date(a)[:10] == _get_date(b)[:10]:
        if _is_placeholder_title(a.get('title')) or _is_placeholder_title(b.get('title')):
            return True

    # Neither camp: same sender (when both known) AND a high title overlap. Dates
    # may differ -- a re-scanned invite drifts; resolve_event_date sorts it out.
    da, db = _sender_domain(_get_sender(a)), _sender_domain(_get_sender(b))
    if da and db and da != db:
        return False
    # Distinctive-token guard: if BOTH titles carry identity-bearing tokens (after
    # dropping generic event words + ordinals) and those sets are DISJOINT, they are
    # different events -- even if the generic words give a high overlap. This is what
    # keeps "Celina's 4th Birthday Party" from swallowing "Charlie's 4th Birthday
    # Party" (Allison Rothbart P0, 2026-06-06). Mirrors _v2_dedup_actions' guard.
    dist_a, dist_b = _distinctive_tokens(a.get('title')), _distinctive_tokens(b.get('title'))
    if dist_a and dist_b and not (dist_a & dist_b):
        return False
    return _title_overlap(a.get('title'), b.get('title')) >= _TITLE_OVERLAP_MIN


def group_events(rows, reg_lowers=frozenset()):
    """Partition rows into connected components under :func:`_same_event`.

    Pure + order-stable: returns a list of groups (each a list of the original row
    dicts) in first-appearance order. Singletons are returned as 1-element groups.
    `reg_lowers` is forwarded to _same_event for the cross-kid fold guard.
    """
    n = len(rows)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if find(i) != find(j) and _same_event(rows[i], rows[j], reg_lowers):
                parent[find(j)] = find(i)

    groups = {}
    order = []
    for i in range(n):
        root = find(i)
        if root not in groups:
            groups[root] = []
            order.append(root)
        groups[root].append(rows[i])
    return [groups[r] for r in order]


def _merge_kids(group):
    """Union the kid-set: one named kid -> that kid; many (or mixed) -> 'Family'."""
    kids = set()
    for r in group:
        k = (_get_child(r) or '').strip()
        if k and k.lower() != 'family':
            kids.add(k)
    if not kids:
        return 'Family'
    if len(kids) == 1:
        return next(iter(kids))
    return 'Family'


def _series_dates_line(dates):
    """One display line for a recurring series' later session dates.

    ``dates`` is the sorted distinct ISO days; ``dates[0]`` is already the
    survivor's visible date. A contiguous daily run reads as one phrase
    ('Runs daily through Thu Jul 31'); a sparse series names the later dates
    ('Also Jul 30, Aug 1'), capped at 4 named dates with '+N more' beyond —
    a transitively-chained weekly class can span the whole coming_up horizon
    and the line must stay inside the byte-clip budget."""
    from datetime import datetime as _dtm
    try:
        ds = [_dtm.strptime(d, '%Y-%m-%d').date() for d in dates]
    except Exception:
        return ''
    if len(ds) < 2:
        return ''

    def _fmt(d, weekday=False):
        s = f'{d.strftime("%b")} {d.day}'
        return f'{d.strftime("%a")} {s}' if weekday else s

    if all((ds[i + 1] - ds[i]).days == 1 for i in range(len(ds) - 1)):
        return f'Runs daily through {_fmt(ds[-1], weekday=True)}'
    later = ds[1:]
    named = ', '.join(_fmt(d) for d in later[:4])
    extra = len(later) - 4
    return f'Also {named}' + (f' +{extra} more' if extra > 0 else '')


def select_survivor(group, allow_series=False, reg_lowers=frozenset(),
                    today_iso=None):
    """Collapse a group to ONE rich survivor row.

    Base = the richest row (longest description, then longest title). Kid-set is
    unioned, the date is resolved (earliest / reschedule-aware), and
    ``activity_type='camp'`` is preserved if any row in the group is a camp row.
    The non-survivor rows are attached as ``_folded`` for Step 3 (description fold);
    nothing is dropped.

    ``allow_series``: only the deterministic grouper (consolidate_event_lists)
    passes True. The CAMP_SERIES_FOLD series semantics (soonest date + visible
    dates line) must never apply to groups formed elsewhere — the Tier B
    semantic pass merges DRIFTED duplicates of one event, and rendering a
    drifted wrong date as 'Also <date>' would republish the drift as fact.

    ``reg_lowers`` / ``today_iso``: prerequisites for series semantics. The
    kid gate is enforced HERE, at the group level, not only in the pairwise
    predicate — consecutive-day chains reach this function through the
    any-kid 1-day drift branch, so a pair-only gate lets three 'Family'
    "Early Dismissal" days chain into a fake series (principal 2026-07-28).
    Without a roster or a reference date, series semantics stay off.
    """
    if not group:
        return None
    # SERIES DETECTION (CAMP_SERIES_FOLD). An all-camp group whose distinct
    # dates span MORE than 1 day, where EVERY row resolves to the SAME single
    # registered kid, is a recurring series: every date is a real session.
    # Detected FIRST because it changes which row may be the base (below).
    # Abstains when ANY row carries a reschedule signal — a reschedule inside
    # the window means the dates are one event's old and new date, not two
    # sessions, and resolve_event_date already handles that correctly
    # (red-team 2026-07-28). A <=1-day span keeps drift semantics.
    # Display dates are floored at ``today_iso``: a past-dated member must
    # not become the survivor's visible date, or the renderer's fully-past
    # skip silently drops the whole series (principal blocker 1). Past
    # sessions are simply not advertised; if no session is today-or-later,
    # series semantics abstain and the group falls back to drift semantics.
    _series_dates: list = []
    if allow_series and today_iso and _camp_series_fold_enabled():
        _ds = sorted({_get_date(r)[:10] for r in group if _get_date(r)[:10]})
        _future = [d for d in _ds if d >= today_iso]
        _group_kids = {_single_registered_kid(r, reg_lowers) for r in group}
        if (len(_ds) >= 2 and _future
                and len(_group_kids) == 1 and '' not in _group_kids
                and all(_is_camp(r) for r in group)
                and not any(looks_like_reschedule(r.get('source_subject'))
                            for r in group)):
            try:
                from datetime import datetime as _sdt
                _span = (_sdt.strptime(_ds[-1], '%Y-%m-%d')
                         - _sdt.strptime(_ds[0], '%Y-%m-%d')).days
            except Exception:
                _span = 0
            if _span > 1:
                _series_dates = _future
    # CAMP_PREP_FOLD cross-bin fold (red-team polish 2026-06-27): when the group
    # MIXES a dated event with dateless prep rows, the dated event's title is the
    # real headline ("First day of camp"), so a longer dateless prep row ("Pack a
    # nut-free lunch") must not win the visible base just by being longer. Prefer a
    # row that carries a date as the base. Scoped to the mixed dated+dateless case
    # only (all-dated or all-dateless groups score 0 here -> unchanged), and flag-
    # gated. Date resolution is untouched; this only picks the visible title row.
    _dated_flags = [bool(_get_date(r)[:10]) for r in group]
    _prefer_dated = (_camp_prep_fold_enabled()
                     and any(_dated_flags) and not all(_dated_flags))
    # Prefer a SPECIFIC title over a placeholder ("Dr. Goldman, 1pm" beats
    # "Appointment at the office"), then the richest row. With no placeholders (and
    # the dated-preference off) this is identical to the old richest-row pick.
    _base_key = lambda r: (
        1 if (_prefer_dated and _get_date(r)[:10]) else 0,
        0 if _is_placeholder_title(r.get('title')) else 1,
        len(r.get('description') or ''),
        len(r.get('title') or ''))
    # For a series the visible title/description MUST come from a row on the
    # headline (soonest) date — a richer later-session row winning the base
    # would pair the soonest date with another session's description ("Field
    # Trip, Jul 8 — Liberty Science Center" when Jul 8 is the Bronx Zoo trip).
    if _series_dates:
        _headline_rows = [r for r in group
                          if _get_date(r)[:10] == _series_dates[0]]
        base = max(_headline_rows or group, key=_base_key)
    else:
        base = max(group, key=_base_key)
    survivor = dict(base)
    merged_kid = _merge_kids(group)
    survivor['child'] = survivor['child_name'] = merged_kid
    # When the kid-set merged (pill now says Family), a leftover "<Kid> -- " prefix
    # in the base title is redundant and confusing ("Lucie -- Ramapo Camp starts"
    # under a Family pill). Strip a leading prefix that names a kid actually in this
    # group -- safe because we only strip names we know belong here.
    _kids_in_group = {(_get_child(r) or '').strip() for r in group}
    _kids_in_group.discard('')
    _t = survivor.get('title') or ''
    for _k in _kids_in_group:
        if _k and _k.lower() != 'family':
            _m = re.match(r'^\s*' + re.escape(_k) + r"(?:'s)?\s*(?:--|—|-|:)\s+",
                          _t, re.IGNORECASE)
            if _m:
                _t = _t[_m.end():].strip()
                break
    survivor['title'] = _t or survivor.get('title')
    # Series display date = the soonest session; later dates stay visible via
    # the prepended sub-line below. Bypasses resolve_event_date — its
    # earliest-created / reschedule logic answers "which single date is
    # true", a question a series doesn't have (and reschedule-carrying
    # groups already abstained from series semantics above).
    if _series_dates:
        _resolved = _series_dates[0]
    else:
        _resolved = resolve_event_date(group)
    # resolve_event_date returns a DAY ('YYYY-MM-DD'). If a row in the group carries
    # an explicit clock time on that same day, keep the fuller timestamp -- folding a
    # vague all-day twin into a timed row must not drop the time (orthodontist: the
    # all-day "Appointment" + the 1pm row -> keep 1pm).
    if _resolved:
        for r in group:
            rd = _get_date(r)
            if rd[:10] == _resolved and re.search(r'\d{1,2}:\d{2}', rd):
                _resolved = rd
                break
    # Write the resolved date into BOTH field names so whichever the survivor's
    # render path reads ('events' rows read `date`, 'coming_up' rows read
    # `start_time`) gets the right day.
    survivor['start_time'] = _resolved
    survivor['date'] = _resolved
    if any(_is_camp(r) for r in group):
        survivor['activity_type'] = 'camp'
    folded = [r for r in group if r is not base]
    # Union folded rows: the non-base members PLUS any rows already folded inside a
    # member that was itself a prior survivor (a SECOND merge over merged survivors
    # must not lose the first pass's folded members).
    all_folded = list(folded)
    for r in group:
        for fr in (r.get('_folded') or []):
            if fr is not base and all(fr is not x for x in all_folded):
                all_folded.append(fr)
    survivor['_folded'] = all_folded
    # Series dismiss propagation: a series survivor's Dismiss/Hide must kill
    # EVERY session row, not just the base — otherwise dismissing today's card
    # resurrects the series tomorrow dated with the next session, daily, for
    # the length of the series. The renderer passes these ids through the
    # existing signed `&also=` cluster-dismiss plumbing.
    if _series_dates:
        _base_eid = (base.get('id') or base.get('_event_id')
                     or base.get('event_id'))
        _member_eids: list = []
        for _r in all_folded:
            _eid = (_r.get('id') or _r.get('_event_id') or _r.get('event_id'))
            if _eid and _eid != _base_eid and _eid not in _member_eids:
                _member_eids.append(_eid)
        if _member_eids:
            survivor['_series_member_event_ids'] = _member_eids
    # B1 PROVENANCE (2026-08-07). A fold keeps ONE row's source_email_id — the
    # base's — so every other member's source email becomes untraceable the
    # moment the group collapses. The render manifest needs the whole set or a
    # demand item that arrived behind a fold can never be matched back to the
    # email it came from (census matching stage 1 is provenance, not title).
    # Internal underscore field, read only by render_manifest.item_attrs;
    # nothing renders it, so this is output-neutral. Same shape and same site
    # as _series_member_event_ids above. Fail-open.
    try:
        _src_ids = []
        for _r in [base] + list(all_folded):
            for _f in ('source_email_id', 'gmail_id'):
                _sv = (_r or {}).get(_f)
                if _sv and str(_sv) not in _src_ids:
                    _src_ids.append(str(_sv))
            for _sv in ((_r or {}).get('_source_email_ids') or []):
                if _sv and str(_sv) not in _src_ids:
                    _src_ids.append(str(_sv))
        if _src_ids:
            survivor['_source_email_ids'] = _src_ids
    except Exception:
        pass
    # Folded facets (bus / packing) go ONLY into _folded_lines, which the renderer
    # shows as a discrete visible sub-line. We deliberately do NOT append them to
    # `description`: the why-subtitle renders one "actionable" sentence and would
    # pull a "Bring: ..." facet, double-rendering it. description stays the base's.
    lines = list(_folded_facet_lines(base.get('description') or '', folded))
    for r in group:
        for ln in (r.get('_folded_lines') or []):
            if ln and ln not in lines:
                lines.append(ln)
    # Honoree-mismatch guard (2026-06-11, beckykatzdavis): never fold a facet
    # line that names a DIFFERENT party honoree than the survivor's title —
    # that's a wrong-merge in disguise ("Ainsley's 6th Birthday Party" row
    # carrying "Bowling party for Max's 6th birthday" as a sub-line). Refusing
    # the line only loses a facet of an already-wrong grouping; showing it
    # asserts a falsehood about whose party this is. Fail-open.
    try:
        from reconcile_guard import description_honoree_conflict
        kept_lines = []
        for ln in lines:
            if description_honoree_conflict(survivor.get('title') or '', ln):
                print(
                    f"[honoree-mismatch] select_survivor refused folded line "
                    f"under {survivor.get('title')!r}: {str(ln)[:100]!r}"
                )
            else:
                kept_lines.append(ln)
        lines = kept_lines
    except Exception:
        pass
    # Series dates line goes FIRST: Tier-4 compact mode keeps only the first
    # folded line, and on the camp-heavy inboxes this fold targets, the
    # session dates must survive compaction ahead of packing/bus facets.
    # Folded lines that merely echo the survivor's title are dropped for a
    # series — every member shares the title, so _folded_facet_lines'
    # title-fallback would render the card as title / dates / title again.
    if _series_dates:
        _title_norm = _norm_ws(survivor.get('title'))
        lines = [ln for ln in lines if _norm_ws(ln) != _title_norm]
        _dates_line = _series_dates_line(_series_dates)
        if _dates_line:
            lines = [_dates_line] + [ln for ln in lines if ln != _dates_line]
    survivor['_folded_lines'] = lines
    # Attached to-dos follow their parent into the survivor: a to-do nested under a
    # member event (Tier B) must not vanish when that event folds into a merge.
    attached = []
    for r in group:
        for a in (r.get('_attached_actions') or []):
            if all(a is not x for x in attached):
                attached.append(a)
    if attached:
        survivor['_attached_actions'] = attached
    return survivor


def consolidate_event_lists(parsed_data, list_keys=('events', 'coming_up'),
                            known_children=None, today_iso=None):
    """Consolidate same-event rows across the parsed_data event lists in place.

    Pure side effect on ``parsed_data``: multi-row same-event groups collapse to ONE
    survivor (richest base, kid-set unioned, date resolved, facets folded into the
    description). The survivor takes the slot of the group's first-scanned member;
    the other members are removed from their list. Singleton groups are untouched.

    `known_children`: the family roster, forwarded to the cross-kid fold guard so
    two DISTINCT registered kids' distinct-titled rows never fold. When omitted,
    the guard is disabled and behavior is byte-identical to the pre-guard pass.

    `today_iso`: the user's current date ('YYYY-MM-DD', user timezone). A hard
    prerequisite for CAMP_SERIES_FOLD series semantics — without it, series
    display stays off (drift semantics only), because flooring the visible
    date at today is what keeps a past-dated member from sinking the whole
    series in the renderer's fully-past skip.

    Returns the number of rows removed (folded duplicates). Never raises on a single
    bad row -- grouping is best-effort and any failure leaves the lists unchanged.
    """
    # Flatten, preserving each row's identity so we can rebuild the exact lists.
    rows = []
    for key in list_keys:
        for r in (parsed_data.get(key) or []):
            if isinstance(r, dict):
                rows.append(r)
    if len(rows) < 2:
        return 0

    reg_lowers = _registered_first_lowers(known_children)
    groups = group_events(rows, reg_lowers)
    return apply_groups(parsed_data, groups, list_keys, allow_series=True,
                        reg_lowers=reg_lowers, today_iso=today_iso)


def apply_groups(parsed_data, groups, list_keys=('events', 'coming_up'),
                 allow_series=False, reg_lowers=frozenset(), today_iso=None):
    """Apply already-decided ``groups`` (lists of the ACTUAL dict objects in
    ``parsed_data``'s lists) to ``parsed_data`` in place: each multi-member group
    collapses to ONE survivor in the anchor's (group[0]'s) slot; the other members
    are removed. Splices on ``id(obj)`` and spans every list in ``list_keys`` (a
    group's anchor can be in `events` while a member is in `coming_up`).

    This is the shared apply step for BOTH the deterministic grouper
    (consolidate_event_lists) and the Tier B semantic pass, which resolves its
    AI-proposed string ids back to the real dict objects before calling here.

    Returns the number of rows removed (folded duplicates).
    """
    anchor_to_survivor = {}   # id(anchor row) -> survivor dict
    drop_ids = set()          # id() of folded (non-anchor) members
    removed = 0
    for g in groups:
        if not g or len(g) < 2:
            continue
        anchor = g[0]
        anchor_to_survivor[id(anchor)] = select_survivor(
            g, allow_series=allow_series, reg_lowers=reg_lowers,
            today_iso=today_iso)
        for member in g[1:]:
            drop_ids.add(id(member))
            removed += 1

    if not removed:
        return 0

    for key in list_keys:
        lst = parsed_data.get(key)
        if not isinstance(lst, list):
            continue
        rebuilt = []
        for r in lst:
            if not isinstance(r, dict):
                rebuilt.append(r)
                continue
            if id(r) in anchor_to_survivor:
                rebuilt.append(anchor_to_survivor[id(r)])
            elif id(r) in drop_ids:
                continue  # folded into a survivor; its content is preserved there
            else:
                rebuilt.append(r)
        parsed_data[key] = rebuilt
    return removed


def _facet_text(row):
    """The single most informative line for a folded row: its description when it
    adds detail over the title, else the title."""
    title = (row.get('title') or '').strip()
    desc = (row.get('description') or '').strip()
    if desc and len(desc) > len(title):
        return desc
    return title


def _norm_facet(s):
    return re.sub(r'\s+', ' ', (s or '').lower()).strip()


def _folded_facet_lines(base_desc, folded_rows):
    """The dedup-aware facet lines from the folded rows (each row's single most
    informative line), skipping any already present in the base description."""
    lines = []
    seen = _norm_facet(base_desc)
    for r in folded_rows:
        facet = _facet_text(r)
        nf = _norm_facet(facet)
        if not nf or nf in seen:
            continue
        lines.append(facet)
        seen = seen + ' ' + nf
    return lines


def _fold_description(base_desc, folded_rows):
    """Append each folded row's facet line to the base description, skipping any
    facet whose text is already present (dedup-aware, order-stable)."""
    extra = _folded_facet_lines(base_desc, folded_rows)
    lines = ([base_desc] if base_desc.strip() else []) + extra
    return '\n'.join(lines)


# ---- CAMP WEEKLY-RECAP CONSOLIDATION (FIX B, 2026-07-08) --------------------
# A camp weekly recap ("Week 2 Recap and Week 3 Special Events") shreds into a
# wall of standalone dated events — Land & Sea Day, Picture Day, Pony Rides, a
# Dorney Park trip, etc. — that trip a false hold and render as camper events
# with +Calendar buttons even when the parent takes no action. This pass runs at
# PARSE time (before storage), so the STORED rows are already sane: the per-date
# rows a parent must ACT on stay standalone; the rest collapse into ONE
# 'This week at <Camp>' container carrying the remaining names as bounded
# description lines (no per-line affordances). Deliberately camp-recap-specific,
# NOT a general resolver.
#
# It reuses judge_consumer._has_fulfill_signal to decide which rows carry a real
# parent action (spirit/theme day needing gear, a form, a closure, a
# visiting/travel/phone-call day). Everything else is recap noise the parent
# reads, not acts on.

_CAMP_RECAP_MIN_EVENTS = 4      # >= this many DATED camp events from ONE email
_CAMP_RECAP_MAX_LINES = 6       # description lines carried on the container


def _recap_camp_name(rows):
    """A short display camp name for the container title. Prefer a camp-shaped
    prefix that recurs across the group's titles (e.g. 'Spring Lake Day Camp'
    from 'Spring Lake Day Camp — Week 3 Special Events'); fall back to the
    sender domain's leading label. Never invents — returns '' if nothing clean."""
    # 1) A '<Name> — ...' / '<Name>: ...' prefix shared by a row's title.
    for r in rows:
        title = (r.get('title') or '').strip()
        m = re.match(r'^\s*(.{3,60}?)\s*(?:—|--|:)\s+', title)
        if m:
            cand = m.group(1).strip()
            if re.search(r'\bcamp\b', cand, re.I):
                return cand
    # 2) Sender domain leading label, title-cased ('sldc.com' -> 'Sldc' is weak,
    #    so only use a clearly camp-ish domain label).
    for r in rows:
        dom = _sender_domain(_get_sender(r))
        if dom:
            label = dom.split('.')[0]
            if len(label) >= 4 and re.search(r'camp', label, re.I):
                return label.replace('camp', ' Camp').strip().title()
    return ''


# Attendance/milestone shapes the judge's fulfill floor doesn't currently list
# (visiting/parents day, travel/first/last day) but which ARE attendance-relevant
# dated logistics a parent plans around — so a camp recap keeps them as their own
# row rather than folding them into the container. Kept narrow + title-anchored.
_CAMP_ATTENDANCE_KEEP_RE = re.compile(
    r"\bvisiting day\b|\bvisitor'?s day\b|\bparents?\s+day\b|\bfamily day\b|"
    r"\btravel day\b|\bfirst day\b|\blast day\b|\bpickup day\b|\bpick[- ]?up day\b|"
    r"\bearly (?:pickup|dismissal|release)\b|\bno camp\b|\bcamp closed\b",
    re.IGNORECASE)


def _row_has_parent_action(row):
    """True iff the row carries a real parent-action / attendance signal that
    should keep it a STANDALONE row (not folded into the recap container).

    Two keep-sides: (1) the judge's fulfill floor (a form, closure, spirit/theme
    day, packing/bus, performance, phone-call/travel logistics); (2) an
    attendance-milestone supplement the floor doesn't yet list (visiting day,
    first/last/travel day). Fail-open FALSE (fold it) so a recap wall still
    collapses when the check is unavailable — the container preserves the name,
    so nothing is lost."""
    title = row.get('title') or ''
    desc = row.get('description') or ''
    if _CAMP_ATTENDANCE_KEEP_RE.search(title):
        return True
    try:
        from judge_consumer import _has_fulfill_signal
        sender = _get_sender(row)
        return bool(_has_fulfill_signal(title, desc, sender, None))
    except Exception:
        return False


# Named theme days (founder decision A, 2026-07-13): these NEVER fold into
# the week container, action or not. Mirrors subject_voice's theme vocabulary.
_THEME_DAY_TITLE_RE = re.compile(
    r'\b('
    r'(?:favou?rite team|spirit|wacky|crazy hair|crazy hat|crazy sock|'
    r'pajama|pj|twin|tie-?dye|colou?r war|colou?r|costume|dress-?up|'
    r'super\s*hero|jersey|team|beach|water|neon|hawaiian|t-?shirt|'
    r'pride|western|backwards|mismatch|holiday|theme|hat|green|blue|red|'
    r'orange|purple|yellow|pink|rainbow|carnival|olympics|field)'
    r')[\s-]*day\b', re.IGNORECASE)


def fold_camp_recap_events(parsed_data):
    """Fold a camp weekly-recap's non-actionable dated events into ONE container.

    For each SOURCE email that produced >= ``_CAMP_RECAP_MIN_EVENTS`` DATED,
    camp-tier events: keep every row that carries a real parent action as a
    standalone row; collapse the REST into one 'This week at <Camp>' container
    event (dated to the earliest folded date, child 'Family', activity_type
    'camp', ``_camp_recap_container`` marker, remaining names carried as up to
    ``_CAMP_RECAP_MAX_LINES`` description lines with NO per-line affordances).

    Mutates ``parsed_data['events']`` in place. Returns the number of rows
    removed (folded into a container). Fail-open: any error leaves the list
    unchanged. Non-camp senders + emails under the threshold are untouched.
    """
    try:
        events = parsed_data.get('events')
        if not isinstance(events, list) or len(events) < _CAMP_RECAP_MIN_EVENTS:
            return 0

        # Group DATED camp events by their source email. A row with no date is
        # not part of the "wall of dated special events" this pass targets and is
        # left alone (it never counts toward the threshold and never folds).
        by_src = {}
        for idx, ev in enumerate(events):
            if not isinstance(ev, dict):
                continue
            if not (_get_date(ev) or '')[:10]:
                continue
            if not _is_camp(ev):
                continue
            src = (ev.get('source_email_id') or ev.get('gmail_id') or '').strip()
            if not src:
                continue
            by_src.setdefault(src, []).append(idx)

        # Decide, per source, which indices fold into a container.
        fold_idx = set()          # index -> removed (folded into container)
        containers = {}           # anchor_index -> container dict
        removed = 0
        for src, idxs in by_src.items():
            if len(idxs) < _CAMP_RECAP_MIN_EVENTS:
                continue
            group = [events[i] for i in idxs]
            action_idxs = [i for i in idxs if _row_has_parent_action(events[i])]
            noaction_idxs = [i for i in idxs if i not in set(action_idxs)]
            # FOUNDER DECISION A (2026-07-13): a NAMED theme day always stands
            # alone, parent action or not - a parent scanning for 'what's
            # special Wednesday' shouldn't have to open the week card. Only
            # non-theme filler (menus, generic notes, performances-of-others)
            # still folds.
            noaction_idxs = [i for i in noaction_idxs
                             if not _THEME_DAY_TITLE_RE.search(
                                 (events[i].get('title') or ''))]
            # Nothing to fold if fewer than 2 non-action rows — a single stray
            # recap row is not a wall worth a container.
            if len(noaction_idxs) < 2:
                continue
            noaction_rows = [events[i] for i in noaction_idxs]
            # Container anchor = the first non-action row (stable slot).
            anchor = noaction_idxs[0]
            camp_name = _recap_camp_name(group)
            title = f"This week at {camp_name}".strip() if camp_name \
                else "This week at camp"
            # Earliest folded date drives the container's date (all_day).
            dates = sorted(d for d in
                           ((_get_date(r) or '')[:10] for r in noaction_rows) if d)
            container_date = dates[0] if dates else ''
            # Bounded name lines (dedup-aware), NO per-line affordances.
            seen = set()
            lines = []
            for r in noaction_rows:
                nm = (r.get('title') or '').strip()
                key = _norm_facet(nm)
                if not nm or key in seen:
                    continue
                seen.add(key)
                lines.append(nm)
                if len(lines) >= _CAMP_RECAP_MAX_LINES:
                    break
            anchor_ev = events[anchor]
            container = {
                'title': title,
                'date': container_date,
                'start_time': container_date,
                'all_day': True,
                'child': 'Family',
                'child_name': 'Family',
                'activity_type': 'camp',
                'source_email_id': src,
                'gmail_id': anchor_ev.get('gmail_id') or src,
                'source_sender': _get_sender(anchor_ev),
                'source_subject': anchor_ev.get('source_subject') or '',
                'source_subject_full': anchor_ev.get('source_subject_full') or '',
                'memory_type': anchor_ev.get('memory_type') or 'transactional',
                'description': '\n'.join(lines),
                '_camp_recap_container': True,
                '_folded_lines': list(lines),
            }
            containers[anchor] = container
            for i in noaction_idxs:
                fold_idx.add(i)
            # The anchor slot is reused for the container, so only the OTHER
            # folded rows are "removed".
            removed += len(noaction_idxs) - 1

        if not removed and not containers:
            return 0

        rebuilt = []
        for i, ev in enumerate(events):
            if i in containers:
                rebuilt.append(containers[i])
            elif i in fold_idx:
                continue
            else:
                rebuilt.append(ev)
        parsed_data['events'] = rebuilt
        return removed
    except Exception:
        return 0

